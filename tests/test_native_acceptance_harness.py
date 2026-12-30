"""Unit qualification tests for qa/native_acceptance_harness.py."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import qa.native_acceptance_harness as harness


class NativeAcceptanceHarnessTests(unittest.TestCase):
    def test_discover_target_actions_finds_all_nine_contracts(self):
        actions = harness.discover_target_actions(ROOT)
        self.assertEqual(len(actions), 9)
        failed = [a for a in actions if a["status"] != "passed"]
        self.assertEqual(failed, [])

    def test_owned_workspace_cleanup_refuses_unmarked_directory_and_symlink(self):
        with tempfile.TemporaryDirectory() as raw:
            self.assertFalse(harness.cleanup_owned_workspace(Path(raw)))
            self.assertTrue(Path(raw).is_dir())

        owned = harness.create_owned_workspace()
        self.assertTrue(owned.is_dir())
        with tempfile.TemporaryDirectory() as link_parent:
            alias = Path(link_parent) / "alias"
            alias.symlink_to(owned)
            self.assertFalse(harness.cleanup_owned_workspace(alias))
            self.assertTrue(owned.is_dir())
        self.assertTrue(harness.cleanup_owned_workspace(owned))
        self.assertFalse(owned.exists())

    def test_protected_snapshot_detects_content_mutation(self):
        owned = harness.create_owned_workspace()
        self.addCleanup(harness.cleanup_owned_workspace, owned)
        sample = owned / "sample.bin"
        sample.write_bytes(b"original-bytes")
        before = harness.capture_protected_snapshot(sample)
        ok, _ = harness.verify_source_preserved(before)
        self.assertTrue(ok)
        sample.write_bytes(b"modified-bytes")
        ok, reason = harness.verify_source_preserved(before)
        self.assertFalse(ok)
        self.assertIn("changed", reason)

    def test_verify_output_image_detects_missing_wrong_dimensions_and_wrong_format(self):
        owned = harness.create_owned_workspace()
        self.addCleanup(harness.cleanup_owned_workspace, owned)

        ok, msg = harness.verify_output_image(owned / "missing.jpg")
        self.assertFalse(ok)
        self.assertIn("Missing", msg)

        if not shutil.which("magick"):
            self.skipTest("magick required")
        img = owned / "sample.png"
        subprocess.run(["magick", "-size", "64x48", "xc:white", str(img)], check=True)
        ok, _ = harness.verify_output_image(img, expected_format="PNG", expected_dims=(64, 48))
        self.assertTrue(ok)
        ok, msg = harness.verify_output_image(img, expected_format="PNG", expected_dims=(32, 24))
        self.assertFalse(ok)
        self.assertIn("expected dims", msg)
        ok, msg = harness.verify_output_image(img, expected_format="JPEG", expected_dims=(64, 48))
        self.assertFalse(ok)
        self.assertIn("expected format", msg)

    def test_verify_workflow_executed_detects_unexecuted_workflow(self):
        owned = harness.create_owned_workspace()
        self.addCleanup(harness.cleanup_owned_workspace, owned)

        missing = owned / "never_created.jpg"
        ok, msg = harness.verify_workflow_executed(
            returncode=0, expected_outputs=[missing], trace_summary={"report_count": 1},
        )
        self.assertFalse(ok)
        self.assertIn("did not produce", msg)

        created = owned / "created.jpg"
        created.write_bytes(b"data")
        ok, msg = harness.verify_workflow_executed(
            returncode=0,
            expected_outputs=[created],
            trace_summary={"report_count": 0},
            require_trace=True,
        )
        self.assertFalse(ok)
        self.assertIn("trace report", msg)

    def test_verify_no_publication_after_cancel_detects_unexpected_output(self):
        owned = harness.create_owned_workspace()
        self.addCleanup(harness.cleanup_owned_workspace, owned)

        target_dir = owned / "cancelled_out"
        target_dir.mkdir()
        ok, _ = harness.verify_no_publication_after_cancel(target_dir)
        self.assertTrue(ok)

        (target_dir / "leaked.pdf").write_bytes(b"%PDF-1.4")
        ok, msg = harness.verify_no_publication_after_cancel(target_dir)
        self.assertFalse(ok)
        self.assertIn("Unexpected publication", msg)
        self.assertIn("leaked.pdf", msg)

    def test_protected_snapshot_detects_source_replacement_identity(self):
        owned = harness.create_owned_workspace()
        self.addCleanup(harness.cleanup_owned_workspace, owned)
        sample = owned / "sample.bin"
        sample.write_bytes(b"identical-bytes")
        before = harness.capture_protected_snapshot(sample)
        replacement = owned / "replacement.bin"
        replacement.write_bytes(b"identical-bytes")
        replacement.replace(sample)
        ok, reason = harness.verify_source_preserved(before)
        self.assertFalse(ok)
        self.assertIn("identity", reason)

    def test_main_exits_nonzero_when_automated_check_is_blocked(self):
        from unittest.mock import patch

        fake_report = {
            "harness": "kimng-native-acceptance-v3",
            "elapsed_seconds": 0.01,
            "workspace": "/tmp/fake",
            "totals": {"passed": 0, "failed": 0, "blocked": 1, "manual_unverified": 0},
            "checks": [{
                "id": "blocked-check",
                "tier": "automated_backend",
                "status": "blocked",
                "detail": "missing tool",
            }],
        }
        with patch.object(harness, "run_automated_checks", return_value=fake_report):
            self.assertEqual(harness.main(["--json"]), 1)

    def test_discover_target_actions_detects_exec_mismatch(self):
        owned = harness.create_owned_workspace()
        self.addCleanup(harness.cleanup_owned_workspace, owned)
        src = owned / "src"
        bin_dir = src / "bin"
        bin_dir.mkdir(parents=True)
        for spec in harness.TARGET_ACTIONS:
            (bin_dir / spec["entry"]).write_text("#!/usr/bin/env python3\n", encoding="utf-8")
        grouped = {}
        for spec in harness.TARGET_ACTIONS:
            grouped.setdefault(spec["desktop"], []).append(spec)
        for desktop_name, specs in grouped.items():
            lines = ["[Desktop Entry]", "Type=Service", f"Actions={';'.join(s['action'] for s in specs)};", ""]
            for idx, s in enumerate(specs):
                exec_target = "wrong_entry.py" if idx == 0 and desktop_name == "kim_convertcompress.desktop.in" else s["entry"]
                lines += [f"[Desktop Action {s['action']}]", f"Name={s['id']}", f"Exec=python3 {exec_target} %F", ""]
            (src / desktop_name).write_text("\n".join(lines), encoding="utf-8")
        results = harness.discover_target_actions(owned)
        self.assertTrue(any(r["status"] == "failed" and "does not dispatch" in r["detail"] for r in results))

    def test_interactive_workflow_detects_a_crash_in_staged_launcher(self):
        owned = harness.create_owned_workspace()
        self.addCleanup(harness.cleanup_owned_workspace, owned)
        launcher = owned / "kim_resize.py"
        launcher.write_text("raise RuntimeError('deliberate launcher fault')\n")
        fixture = owned / "fixture.jpg"
        fixture.write_bytes(b"launcher fails before opening the fixture")
        result = harness.run_interactive_workflow(
            owned, "resize-custom", ["python3", str(launcher), "--custom", "--", "%F"],
            fixture, cancel=False,
        )
        self.assertEqual(result["status"], "failed")
        self.assertIn("rc=1", result["detail"])
        self.assertIn("deliberate launcher fault", result["stderr_tail"])
        self.assertEqual(result["publications"], [])

    def test_interactive_evidence_rejects_crash_empty_inventory_and_unusable_review(self):
        from qa.native_acceptance_harness import verify_interactive_evidence

        target = "/fixture/out/approved.jpg"
        ready = {
            "settings": "KIMng - Resize images",
            "inventory": ["source.jpg"],
            "settings_preview": True,
            "review": "KIMng – Resize – Review Changes",
            "review_targets": [target],
            "review_actionable": True,
            "action": "apply",
        }
        self.assertTrue(verify_interactive_evidence(0, ready, [target], cancel=False)[0])
        for code, updates, reason in (
            (1, {}, "rc=1"),
            (0, {"inventory": []}, "inventory"),
            (0, {"action": None}, "actionable"),
            (0, {"review_targets": ["/different.jpg"]}, "target"),
        ):
            with self.subTest(reason=reason):
                ok, detail = verify_interactive_evidence(
                    code, ready | updates, [target], cancel=False,
                )
                self.assertFalse(ok)
                self.assertIn(reason, detail)

    def test_verify_trace_report_detects_missing_and_dropped_events(self):
        ok, msg = harness.verify_trace_report({"report_count": 0, "reports": []}, require_report=True)
        self.assertFalse(ok)
        self.assertIn("No completed", msg)

        ok, msg = harness.verify_trace_report({
            "report_count": 1,
            "reports": [{"dropped_detail_events": 2, "subprocess_launches": 4}],
        }, require_report=True, max_dropped=0)
        self.assertFalse(ok)
        self.assertIn("Dropped", msg)

        ok, msg = harness.verify_trace_report({
            "report_count": 1,
            "reports": [{"dropped_detail_events": 0, "subprocess_launches": 1}],
        }, require_report=True, max_dropped=0, min_subprocesses=3)
        self.assertFalse(ok)
        self.assertIn("subprocess", msg)

        ok, msg = harness.verify_trace_report({
            "report_count": 2,
            "reports": [
                {"dropped_detail_events": 0, "subprocess_launches": 3},
                {"dropped_detail_events": 0, "subprocess_launches": 2},
            ],
        }, require_report=True, max_dropped=0, min_subprocesses=5)
        self.assertTrue(ok)
        self.assertIn("reports=2", msg)

    def test_verify_approved_output_path_and_collision_detection(self):
        owned = harness.create_owned_workspace()
        self.addCleanup(harness.cleanup_owned_workspace, owned)
        out_dir = owned / "dest"
        out_dir.mkdir()
        target = out_dir / "approved.jpg"
        target.write_bytes(b"sentinel")

        ok, _ = harness.verify_approved_output_path(target, expected_dir=out_dir, expected_name="approved.jpg")
        self.assertTrue(ok)
        ok, _ = harness.verify_approved_output_path(target, expected_dir=out_dir, expected_name="wrong.jpg")
        self.assertFalse(ok)
        ok, _ = harness.verify_collision_preserved(target, b"sentinel")
        self.assertTrue(ok)
        ok, msg = harness.verify_collision_preserved(target, b"different")
        self.assertFalse(ok)
        self.assertIn("modified", msg)

        alias = out_dir / "link.jpg"
        alias.symlink_to(target)
        ok, msg = harness.verify_approved_output_path(alias, expected_dir=out_dir, expected_name="link.jpg")
        self.assertFalse(ok)
        self.assertIn("symlink", msg)

    def test_main_exit_codes_for_pass_with_manual_and_failure(self):
        from unittest.mock import patch

        pass_report = {
            "harness": "kimng-native-acceptance-v3",
            "elapsed_seconds": 0.01,
            "workspace": "/tmp/fake",
            "totals": {"passed": 2, "failed": 0, "blocked": 0, "manual_unverified": 4},
            "checks": [],
        }
        fail_report = {
            "harness": "kimng-native-acceptance-v3",
            "elapsed_seconds": 0.01,
            "workspace": "/tmp/fake",
            "totals": {"passed": 1, "failed": 1, "blocked": 0, "manual_unverified": 4},
            "checks": [],
        }
        with patch.object(harness, "run_automated_checks", return_value=pass_report):
            self.assertEqual(harness.main(["--json"]), 0)
        with patch.object(harness, "run_automated_checks", return_value=fail_report):
            self.assertEqual(harness.main(["--json"]), 1)


if __name__ == "__main__":
    unittest.main()
