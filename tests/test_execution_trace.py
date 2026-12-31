"""Shared trace coverage and privacy regression tests."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ExecutionTraceTests(unittest.TestCase):

    def run_python(self, code, directory, enabled=True):
        env = dict(
            os.environ,
            XDG_STATE_HOME=str(directory),
            KIMNG_TRACE="1" if enabled else "0",
        )

        return subprocess.run(
            [sys.executable, "-c", code],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )

    def test_trace_routes_dedicated_image_actions_without_rewriting_argv(self):
        dispatcher = Path(__file__).resolve().parents[1] / "src/bin/kim_all"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "kim_all"
            script.write_bytes(dispatcher.read_bytes())
            for action in ("convert", "compress"):
                (root / f"kim_{action}.py").write_text(
                    "import json, os, sys\n"
                    "print(json.dumps([os.environ.get('KIMNG_TRACE'), sys.argv]))\n"
                    "sys.exit(23)\n"
                )
                with self.subTest(action=action):
                    argv = ["--", "/private/test selection.jpg", "-literal"]
                    env = dict(os.environ, KIMNG_TRACE="0")
                    result = subprocess.run(
                        ["bash", str(script), "trace", action, *argv],
                        env=env, capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(result.returncode, 23, result.stderr)
                    enabled, forwarded = json.loads(result.stdout)
                    self.assertEqual(enabled, "1")
                    self.assertEqual(Path(forwarded[0]).name, f"kim_{action}.py")
                    self.assertEqual(forwarded[1:], argv)

    def test_dispatcher_records_handoff_and_preview_readiness_separately(self):
        dispatcher = Path(__file__).resolve().parents[1] / "src/bin/kim_all"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "kim_all"
            script.write_bytes(dispatcher.read_bytes())
            (root / "kim_convert.py").write_text(
                "from kim_process import trace_milestone\n"
                "trace_milestone('gui.first_preview_ready')\n"
                "trace_milestone('gui.first_preview_ready')\n"
            )
            subprocess.run(
                ["bash", str(script), "trace", "convert", "--", "private-name.jpg"],
                env=dict(os.environ, XDG_STATE_HOME=directory, KIMNG_TRACE="0"),
                check=True, capture_output=True, text=True, timeout=10,
            )
            report, = root.rglob("report.json")
            text = report.read_text()
            names = {row["name"]: row["count"] for row in json.loads(text)["internal_spans"]}
            self.assertEqual(names["startup.dispatch_to_handoff"], 1)
            self.assertEqual(names["startup.handoff_to_activation"], 1)
            self.assertEqual(names["gui.first_preview_ready"], 1)
            self.assertNotIn("gui.first_window_paint", names)
            self.assertNotIn("private-name.jpg", text)

    def test_launch_conversion_pairs_wall_and_monotonic_clocks(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
from unittest.mock import patch
from kim_settings_file import execution_trace_launch, execution_trace_origin

wall_at_activation = 1_700_000_000_000_000_000
with (
    patch.dict("os.environ", {
        "KIMNG_TRACE_DISPATCH_US": str((wall_at_activation - 40_000_000) // 1000),
        "KIMNG_TRACE_HANDOFF_US": str((wall_at_activation - 10_000_000) // 1000),
    }),
    patch("time.perf_counter_ns", side_effect=[1_000_000_000, 1_120_000_000]),
    patch("time.time_ns", return_value=wall_at_activation + 120_000_000),
):
    assert execution_trace_launch() == (960_000_000, 990_000_000)
    assert execution_trace_origin() == 1_000_000_000
""", directory)

    def test_disabled_tracing_preserves_original_functions(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import kim_process
import sys

assert "kim_trace" not in sys.modules
assert not hasattr(kim_process.run_process, "__wrapped__")
assert not hasattr(
    kim_process.run_bounded_process, "__wrapped__"
)
""", directory, enabled=False)

            self.assertFalse(list(Path(directory).rglob("*")))

    def test_creation_progress_keeps_stage_and_metadata_span_is_aggregate_only(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import sys
from pathlib import Path
from kim_metadata_reader import embedded_fields
from kim_process import composition_stage, inspection_context, run_process
from kim_trace import snapshot

with inspection_context(progress=lambda *_: None):
    composition_stage("Rendering private thumbnail.jpg", 1, 2)
    run_process([sys.executable, "-c", "pass"])
try:
    embedded_fields(Path("/private/nonexistent.jpg"), ["-EXIF:all"])
except FileNotFoundError:
    pass
report = snapshot()
assert report["aggregates"][0]["stage"] == "Rendering", report
assert any(row["name"] == "metadata.embedded_fields" and row["outcome"] == "failed"
           for row in report["internal_spans"]), report
assert all(row["name"] != "metadata.embedded_fields" for row in report["traceEvents"])
""", directory)

    def test_counts_and_privacy(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import sys
from kim_process import (
    run_process, run_bounded_process, stage,
)

stage("Encoding /private/secret-image.jpg")

assert run_process(
    [sys.executable, "-c", "print('private-token')"]
).returncode == 0

stage("Verifying output")

assert run_bounded_process(
    [sys.executable, "-c", "print('verified')"],
    limit=4096,
).returncode == 0
""", directory)

            reports = list(Path(directory).rglob("report.json"))

            self.assertEqual(len(reports), 1)

            report = reports[0]
            content = report.read_text()
            data = json.loads(content)

            self.assertEqual(data["subprocess_count"], 2)
            startup_events = [
                event for event in data["traceEvents"]
                if event["name"].startswith("startup.")
            ]
            process_events = [
                event for event in data["traceEvents"]
                if not event["name"].startswith("startup.")
            ]
            self.assertEqual(len(process_events), 2)
            self.assertEqual(
                {event["name"] for event in startup_events},
                {
                    "startup.dispatch_to_handoff",
                    "startup.handoff_to_activation",
                },
            )
            self.assertNotIn("private-token", content)
            self.assertNotIn("secret-image.jpg", content)
            self.assertNotIn("print(", content)

            self.assertEqual(
                report.stat().st_mode & 0o777, 0o600
            )
            self.assertEqual(
                report.parent.stat().st_mode & 0o777, 0o700
            )

            self.assertTrue(
                (report.parent / "timeline.json").is_file()
            )

    def test_bounded_events_keep_complete_aggregates(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import kim_trace as trace

before = trace.snapshot()
initial_events = len(before["traceEvents"])
initial_dropped = before["dropped_detail_events"]

assert initial_events <= 3
trace.MAX_EVENTS = 3

for _ in range(100):
    trace.end_process(trace.begin_process(["magick"]))

data = trace.snapshot()

assert data["subprocess_count"] == 100
assert len(data["traceEvents"]) == 3
assert (
    data["dropped_detail_events"] - initial_dropped
    == 100 - (3 - initial_events)
)
""", directory)

    def test_interval_union_large_and_out_of_order(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import random
import kim_trace as trace

intervals = trace._IntervalUnion()
for index in range(10000):
    intervals.append((index * 20, index * 20 + 10))

assert len(intervals) == 10000
assert trace._merged_duration_ns(intervals) == 100000
assert intervals.dropped == 0

# A late enclosing operation must merge all prior intervals.
intervals.append((0, 200000))
assert list(intervals) == [(0, 200000)]

# Compare against the independent existing batch merge algorithm.
rng = random.Random(147)
raw = []
for index in range(10000):
    start = rng.randrange(200000)
    raw.append((start, start + rng.randrange(1, 200)))

rng.shuffle(raw)
intervals = trace._IntervalUnion()
for interval in raw:
    intervals.append(interval)

assert list(intervals) == trace._merge_intervals(raw)
assert intervals.dropped == 0

# Adjacent, nested and reverse-order intervals.
intervals = trace._IntervalUnion()
for interval in [(20, 30), (0, 10), (10, 20), (5, 25), (8, 9)]:
    intervals.append(interval)
assert list(intervals) == [(0, 30)]
""", directory)

    def test_interval_accounting_independent_of_detail_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
from unittest.mock import patch
import kim_trace as trace

trace.MAX_EVENTS = 3
base = trace._activation_ns
unit = 1000000

for index in range(10000):
    start = base + index * 2 * unit
    end = start + unit
    token = (
        start, "execution", "execution", "magick",
        "unknown", 1,
    )
    with patch.object(trace.time, "perf_counter_ns", return_value=end):
        trace.end_process(token)
    trace.record_dialog_interval(start, end)

report = trace.snapshot()
assert report["subprocess_count"] == 10000
assert report["subprocess_wall_seconds"] == 10.0
assert abs(report["subprocess_cumulative_seconds"] - 10.0) < 1e-9
assert report["subprocess_overlapped"] is False
assert report["interval_accounting"]["complete"]
assert len(report["traceEvents"]) <= 3

phase = next(p for p in report["phases"] if p["phase"] == "execution")
assert phase["wall_seconds"] == 10.0
assert phase["interval_accounting_complete"]

dialog = report["dialog_activity"]
assert dialog["dialog_lifetime_seconds"] == 10.0
assert dialog["active_work_during_dialogs_seconds"] == 10.0
assert dialog["idle_wait_seconds"] == 0
assert dialog["interval_accounting_complete"]

trace._milestone_times["gui.first_review_actionable"] = base + 20000 * unit
review = trace.snapshot()["review_timing"]
assert review["active_work_before_actionable_seconds"] == 10.0
assert review["pre_review_dialog_seconds"] == 10.0
assert review["interval_accounting_complete"]
""", directory)

    def test_interval_accounting_capacity_disclosed(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
from unittest.mock import patch
import kim_trace as trace

trace.MAX_ACCOUNTING_INTERVALS = 3
trace.MAX_EVENTS = 2048

base = trace._activation_ns
unit = 1000000

for index in range(5):
    start = base + index * 2 * unit
    end = start + unit
    token = (
        start, "execution", "execution", "magick",
        "unknown", 1,
    )
    with patch.object(trace.time, "perf_counter_ns", return_value=end):
        trace.end_process(token)
    trace.record_dialog_interval(start, end)

report = trace.snapshot()
assert report["subprocess_count"] == 5
assert report["subprocess_wall_seconds"] == 0.003
assert abs(report["subprocess_cumulative_seconds"] - 0.005) < 1e-9
assert report["subprocess_overlapped"] is None

accounting = report["interval_accounting"]
assert not accounting["complete"]
assert accounting["dropped_intervals"]["subprocess"] == 2
assert accounting["dropped_intervals"]["dialog"] == 2
assert accounting["dropped_intervals"]["work"] == 2
assert accounting["dropped_intervals"]["phases"]["execution"] == 2
assert not report["dialog_activity"]["interval_accounting_complete"]

phase = next(p for p in report["phases"] if p["phase"] == "execution")
assert not phase["interval_accounting_complete"]
assert phase["overlapped"] is None

assert "WARNING: Interval accounting incomplete" in trace.summary(report)

# Capacity exhaustion must not prevent merging retained intervals.
intervals = trace._IntervalUnion()
for interval in [(0, 10), (20, 30), (40, 50), (60, 70)]:
    intervals.append(interval)
assert len(intervals) == 3
assert intervals.dropped == 1
intervals.append((0, 100))
assert list(intervals) == [(0, 100)]
assert intervals.dropped == 1
""", directory)

    def test_launch_accounting_and_detail_sampling(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import sys
from kim_process import ProcessCancelled, inspection_context, run_bounded_process, run_process
from kim_trace import begin_process, end_process, snapshot

with inspection_context(cancelled=lambda: True):
    try:
        run_bounded_process([sys.executable, "-c", "pass"], limit=64)
    except ProcessCancelled:
        pass
assert snapshot()["subprocess_launches"] == 0

try:
    run_process(["/private/never-exists"])
except FileNotFoundError:
    pass
assert run_process([sys.executable, "-c", "pass"]).returncode == 0
for _ in range(10000):
    end_process(begin_process(["magick"]))
report = snapshot()
assert report["subprocess_attempts"] == 10003, report
assert report["subprocess_launches"] == 1, report
assert len(report["traceEvents"]) < 200, report
assert report["dropped_detail_events"] > 9800
""", directory)

    def test_failed_and_timed_out_subprocesses(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import subprocess
import sys
from kim_process import run_process
import kim_trace

result = run_process(
    [sys.executable, "-c", "raise SystemExit(7)"]
)

assert result.returncode == 7

try:
    run_process(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        timeout=0.1,
    )
except subprocess.TimeoutExpired:
    pass
else:
    raise AssertionError("Timeout did not propagate")

data = kim_trace.snapshot()

assert data["subprocess_count"] == 2
assert {
    row["outcome"] for row in data["aggregates"]
} == {"failed", "timeout"}
""", directory)


    def test_internal_spans_counters_and_resources(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import concurrent.futures
import time
import kim_trace as trace

@trace.timed_span("inspection.worker")
def inspect_fixture():
    trace.count_event("cache.original.hit")
    time.sleep(0.001)

with concurrent.futures.ThreadPoolExecutor(
    max_workers=4
) as executor:
    list(executor.map(
        lambda _: inspect_fixture(),
        range(100),
    ))

trace.count_event("private/unapproved/filename")
trace.set_stage("Encoding /private/fixture.jpg")
trace.set_stage("Verifying /private/fixture.jpg")

data = trace.snapshot()

assert data["counters"] == {"cache.original.hit": 100}
assert data["internal_spans"][0]["count"] == 100
assert data["internal_spans"][0]["name"] == "inspection.worker"
assert data["subprocess_count"] == 0
assert data["stage_intervals"][0]["stage"] == "Encoding"
assert data["resources"]["process_peak_rss_kib"] > 0
""", directory)

            report = next(Path(directory).rglob("report.json"))
            data = json.loads(report.read_text())

            self.assertEqual(
                data["counters"]["cache.original.hit"], 100
            )
            self.assertNotIn("fixture.jpg", report.read_text())
            self.assertNotIn("/private/", report.read_text())

    def test_disabled_spans_preserve_original_callable(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import sys
from kim_process import trace_span, trace_count

def fixture():
    return 42

assert trace_span("inspection.worker")(fixture) is fixture
assert "kim_trace" not in sys.modules

trace_count("cache.original.hit")
assert fixture() == 42
""", directory, enabled=False)

            self.assertFalse(list(Path(directory).rglob("*")))


    def test_persistent_activation_and_environment_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config" / "kimng"
            config.mkdir(parents=True)

            settings = config / "settings.conf"

            env = dict(
                os.environ,
                XDG_CONFIG_HOME=str(root / "config"),
                XDG_STATE_HOME=str(root / "state"),
            )

            env.pop("KIMNG_TRACE", None)
            env.pop("KIM_EXECUTION_TRACE", None)

            cases = (
                ("no", None, False),
                ("yes", None, True),
                ("yes", "0", False),
                ("no", "1", True),
                ("invalid", None, False),
            )

            for saved, override, expected in cases:
                with self.subTest(saved=saved, override=override):
                    settings.write_text(
                        f"KIM_EXECUTION_TRACE={saved}\n"
                    )

                    current = dict(env)

                    if override is not None:
                        current["KIMNG_TRACE"] = override

                    subprocess.run(
                        [
                            sys.executable,
                            "-c",
                            "import kim_process, sys; "
                            f"assert kim_process._TRACE_ENABLED is {expected!r}; "
                            f"assert ('kim_trace' in sys.modules) is {expected!r}",
                        ],
                        env=current,
                        check=True,
                        capture_output=True,
                    )

    def test_persistent_activation_generates_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config" / "kimng"
            config.mkdir(parents=True)

            (config / "settings.conf").write_text(
                "KIM_EXECUTION_TRACE=yes\n"
            )

            env = dict(
                os.environ,
                XDG_CONFIG_HOME=str(root / "config"),
                XDG_STATE_HOME=str(root / "state"),
            )

            env.pop("KIMNG_TRACE", None)
            env.pop("KIM_EXECUTION_TRACE", None)

            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from kim_process import run_process; "
                    "import sys; "
                    "assert run_process([sys.executable, '-c', "
                    "'pass']).returncode == 0",
                ],
                env=env,
                check=True,
                capture_output=True,
            )

            reports = list(
                (root / "state").rglob("report.json")
            )

            self.assertEqual(len(reports), 1)

            self.assertEqual(
                json.loads(
                    reports[0].read_text()
                )["subprocess_count"],
                1,
            )


    def test_report_retention_and_safe_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import os
from pathlib import Path
import kim_trace as trace

root = trace.report_directory()

def fixture(name, completed=True):
    path = root / name
    path.mkdir(mode=0o700)

    names = {
        "report.txt", "report.json", "timeline.json"
    }

    if completed:
        names.add("complete")

    for name in names:
        fd = os.open(
            path / name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        os.close(fd)

    return path

old = fixture("trace-old")
new = fixture("trace-new")
incomplete = fixture("trace-incomplete", False)
unexpected = fixture("trace-unexpected")

(unexpected / "unrelated.txt").write_text("preserve")

external = root / "unrelated"
external.mkdir()

linked = root / "trace-symlink"
linked.symlink_to(external, target_is_directory=True)

os.utime(old / "complete", ns=(1, 1))
os.utime(new / "complete", ns=(2, 2))

assert trace.latest_report() == new / "report.txt"
assert trace.prune_reports(keep=1) == 1
assert not old.exists()
assert new.exists()

assert trace.prune_reports(keep=0) == 1
assert not new.exists()

assert incomplete.exists()
assert unexpected.exists()
assert external.exists()
assert linked.is_symlink()
assert (unexpected / "unrelated.txt").read_text() == "preserve"
""", directory)

    def test_report_application_privacy(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import sys
import kim_trace as trace

sys.argv[0] = "/private/location/kim_recipe_run.py"
assert trace.application_name() == "kim_recipe_run"

sys.argv[0] = "/private/location/private_filename.py"
assert trace.application_name() == "unknown"

trace.end_process(trace.begin_process(["magick"]))
""", directory)

            report = next(
                Path(directory).rglob("report.json")
            )

            content = report.read_text()

            self.assertNotIn("private_filename", content)
            self.assertNotIn("/private/location", content)

            self.assertEqual(
                json.loads(content)["application"],
                "unknown",
            )

            self.assertTrue(
                (report.parent / "complete").is_file()
            )


    def test_activation_snapshot_is_shared(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import os
import kim_settings_file as settings

assert settings.execution_tracing_enabled()

origin = settings.execution_trace_origin()
assert origin is not None

os.environ["KIMNG_TRACE"] = "0"

assert settings.execution_tracing_enabled()
assert settings.execution_trace_origin() == origin

import kim_process
import kim_trace

assert kim_process._TRACE_ENABLED
assert kim_trace.ENABLED

kim_trace.record_interval(
    "gui.application_ready",
    origin,
)

assert all(
    event["ts"] >= 0
    for event in kim_trace.snapshot()["traceEvents"]
)
""", directory)

    def test_startup_failure_keeps_its_report(self):
        import time

        composition = Path(__file__).resolve().parents[1] / "src/bin/kim_composition.py"
        with tempfile.TemporaryDirectory() as directory:
            now = time.time_ns() // 1000
            result = subprocess.run(
                [sys.executable, "-B", str(composition), "slideshow"],
                capture_output=True, timeout=10,
                env=dict(
                    os.environ, KIMNG_TRACE="1", XDG_STATE_HOME=directory,
                    KIMNG_TRACE_DISPATCH_US=str(now - 1000),
                    KIMNG_TRACE_HANDOFF_US=str(now),
                ),
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            report, = Path(directory).rglob("report.json")
            self.assertIn(
                "startup.handoff_to_activation",
                {span["name"] for span in json.loads(report.read_text())["internal_spans"]},
            )

    def test_cancel_and_readiness_points_do_not_count_as_work(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import time
import kim_trace as trace

time.sleep(0.04)
trace.milestone("cancel.requested")
trace.milestone("gui.first_review_actionable")
report = trace.snapshot()
assert report["review_timing"]["activation_to_first_actionable_seconds"] >= 0.04
assert report["review_timing"]["active_work_before_actionable_seconds"] == 0
assert all(p["phase"] != "cleanup" for p in report["phases"])
assert not any(op["label"] in ("cancel.requested", "gui.first_review_actionable")
               for op in report["bottlenecks"]["top_operations"])
""", directory)

    def test_settings_dwell_is_separate_from_review_preparation(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import time
import kim_trace as trace

settings_start = time.perf_counter_ns()
time.sleep(0.12)
trace.record_dialog_interval(settings_start)

with trace.phase_scope("review_readiness"):
    prep_start = time.perf_counter_ns()
    time.sleep(0.02)
    trace.record_interval("review.compression.prepare", prep_start)

trace.milestone("gui.first_review_actionable")
report = trace.snapshot()
rt = report["review_timing"]
assert rt is not None, report
assert rt["activation_to_first_actionable_seconds"] >= 0.12, rt
assert rt["pre_review_dialog_seconds"] >= 0.10, rt
assert rt["review_preparation_work_seconds"] < 0.09, rt
assert rt["review_preparation_work_seconds"] >= 0.015, rt
assert rt["uninstrumented_pre_review_seconds"] >= 0.08, rt

# Point milestone must NOT inflate review_readiness phase duration.
review_phase = next(p for p in report["phases"] if p["phase"] == "review_readiness")
assert review_phase["wall_seconds"] < 0.09, review_phase

# Dialog lifetime must NOT be classified as exclusively user decision time.
assert all(p["phase"] != "user_decision" for p in report["phases"]), report
assert report["dialog_activity"]["uninstrumented_dialog_seconds"] == report["dialog_activity"]["idle_wait_seconds"]
text = trace.summary(report)
assert "not exclusively user decision time" in text, text
assert "Review readiness timing:" in text, text
""", directory)

    def test_overlapping_dialogs_merge_without_double_counting(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import time
import kim_trace as trace

t0 = time.perf_counter_ns()
# Two overlapping dialogs spanning [t0, t0+0.20s] total, not 0.30s.
trace.record_dialog_interval(t0, t0 + 150_000_000)
trace.record_dialog_interval(t0 + 50_000_000, t0 + 200_000_000)
# Active work overlapping [t0+0.08s, t0+0.12s] = 0.04s.
trace.record_interval("review.plan", t0 + 80_000_000)
report = trace.snapshot()
da = report["dialog_activity"]
assert abs(da["dialog_lifetime_seconds"] - 0.20) < 0.02, da
assert da["uninstrumented_dialog_seconds"] <= da["dialog_lifetime_seconds"], da
""", directory)

    def test_default_only_phase_scope_preserves_explicit_phase(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import sys
from kim_process import run_process, trace_phase_scope
import kim_trace as trace

# Unclassified caller gets default_only phase.
with trace_phase_scope("inspection", default_only=True):
    run_process([sys.executable, "-c", "pass"])

# Explicit caller phase is NOT overridden by default_only.
with trace_phase_scope("verification"):
    with trace_phase_scope("inspection", default_only=True):
        run_process([sys.executable, "-c", "pass"])

phases = {row["phase"] for row in trace.snapshot()["aggregates"]}
assert phases == {"inspection", "verification"}, phases
""", directory)

    def test_disabled_trace_phase_scope_has_no_trace_import(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import sys
from kim_process import trace_phase_scope

with trace_phase_scope("inspection", default_only=True):
    pass
assert "kim_trace" not in sys.modules
""", directory, enabled=False)

    def test_kim_cli_application_attribution(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_python("""
import sys
import kim_trace

sys.argv = ["/opt/kimng/bin/kim_cli.py", "--json", "doctor"]
assert kim_trace.application_name() == "kim_cli"
""", directory)


if __name__ == "__main__":
    unittest.main()
