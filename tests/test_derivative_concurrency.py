"""Concurrent reviewed derivatives: equivalence and publication safety."""

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "src/bin")
)

import kim_image_encoding as encoding
import kim_preview as preview
import kim_process as process


TOOLS_AVAILABLE = all(
    shutil.which(name)
    for name in ("magick", "cjxl", "djxl", "jxlinfo", "exiftool")
)


def digest(path):
    result = hashlib.sha256()

    with os.fdopen(
        process.open_inspection_fd(path), "rb"
    ) as stream:
        while chunk := stream.read(1024 * 1024):
            result.update(chunk)

    return result.hexdigest()


def snapshot(path):
    info = path.lstat()

    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_atime_ns,
        info.st_mtime_ns,
        info.st_ctime_ns,
        info.st_mode,
        digest(path),
    )


def fixture_command(*arguments):
    subprocess.run(
        [str(arg) for arg in arguments],
        capture_output=True,
        check=True,
        timeout=60,
    )


class OrderedExecutionTests(unittest.TestCase):

    def test_bounded_overlap_and_order(self):
        lock = threading.Lock()
        barrier = threading.Barrier(3)
        active = 0
        peak = 0

        def task(item):
            nonlocal active, peak

            with lock:
                active += 1
                peak = max(active, peak)

            try:
                if item < 3:
                    barrier.wait(timeout=5)

                return item

            finally:
                with lock:
                    active -= 1

        with process.ordered_inspections(
            task,
            range(100),
            workers=3,
            settle_started=True,
        ) as results:
            self.assertEqual(
                list(results),
                list(range(100)),
            )

        self.assertEqual(peak, 3)
        self.assertEqual(active, 0)

    def test_completion_order_replenishes_available_workers(self):
        release_first = threading.Event()
        third_started = threading.Event()

        def task(item):
            if item == 0:
                if not release_first.wait(timeout=5):
                    raise AssertionError(
                        "Slow first task was not released"
                    )

            elif item == 2:
                third_started.set()

            return item

        try:
            with process.ordered_inspections(
                task,
                range(3),
                workers=2,
                settle_started=True,
                completion_order=True,
            ) as outcomes:
                self.assertEqual(next(outcomes), 1)
                self.assertEqual(next(outcomes), 2)
                self.assertTrue(third_started.is_set())

                release_first.set()

                self.assertEqual(list(outcomes), [0])

        finally:
            release_first.set()

    def test_completion_order_cancellation_settles_admitted_work(self):
        stop = threading.Event()
        barrier = threading.Barrier(2)
        admitted = []
        lock = threading.Lock()

        def task(item):
            with lock:
                admitted.append(item)

            barrier.wait(timeout=5)

            if item == 0:
                if not stop.wait(timeout=5):
                    raise AssertionError(
                        "Cancellation not received"
                    )

                return item, "cancelled"

            stop.set()
            return item, "published"

        with process.inspection_context(
            cancelled=stop.is_set
        ):
            with process.ordered_inspections(
                task,
                range(100),
                workers=2,
                settle_started=True,
                completion_order=True,
            ) as outcomes:
                results = list(outcomes)

        self.assertCountEqual(
            results,
            [(0, "cancelled"), (1, "published")],
        )

        self.assertCountEqual(admitted, [0, 1])

    def test_cancel_preserves_terminal_results(self):
        stop = threading.Event()
        barrier = threading.Barrier(3)

        def task(item):
            barrier.wait(timeout=5)

            if item == 0:
                stop.set()
                return {"ok": True}

            if not stop.wait(timeout=5):
                raise AssertionError("Cancellation not delivered")

            return {"cancelled": process.cancelled()}

        with process.inspection_context(
            cancelled=stop.is_set
        ):
            with process.ordered_inspections(
                task,
                range(100),
                workers=3,
                settle_started=True,
            ) as results:
                observed = list(results)

        self.assertEqual(
            observed,
            [
                {"ok": True},
                {"cancelled": True},
                {"cancelled": True},
            ],
        )

    def test_read_only_inspection_contract(self):
        with process.ordered_inspections(
            lambda item: item * 2,
            range(10),
            workers=2,
        ) as results:
            self.assertEqual(
                list(results),
                [item * 2 for item in range(10)],
            )


@unittest.skipUnless(
    TOOLS_AVAILABLE,
    "Reference JPEG XL, ImageMagick and ExifTool required",
)
class ReviewedConcurrencyTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(
            prefix="kimng-concurrency-test-"
        )

        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.inputs = self.root / "inputs"
        self.outputs = self.root / "outputs"

        self.inputs.mkdir()
        self.outputs.mkdir()

        self.base = self.root / "base.png"

        fixture_command(
            "magick",
            "-size", "640x480",
            "gradient:navy-orange",
            "-fill", "white",
            "-draw", "rectangle 40,30 130,100",
            self.base,
        )

        self.sources = []

    def prepare(self, formats):
        for index, fmt in enumerate(formats):
            source = self.inputs / f"image-{index:02d}.{fmt}"

            if fmt == "jxl":
                fixture_command(
                    "cjxl",
                    self.base,
                    source,
                    "-d", "1",
                    "-e", "3",
                )
            else:
                fixture_command(
                    "magick",
                    self.base,
                    source,
                )

            old = time.time() - 48 * 3600
            os.utime(source, (old, old))

            self.sources.append(str(source))

        self.authority = {
            Path(source): snapshot(Path(source))
            for source in self.sources
        }

    def plan(self, output_format):
        config = {
            "format": output_format,
            "jpeg_scan": "",
            "jpeg_optimize": "false",
            "jp2_mode": "",
            "jp2_quality": "75",
            "bmp5": "false",
            "strip_metadata": "false",
            "background": "#FFFFFF",
            "directory": str(self.outputs),
        }

        targets = [
            str(self.outputs / (
                Path(source).stem + "." + output_format
            ))
            for source in self.sources
        ]

        review = preview.build_plan(
            "convert",
            "create",
            self.sources,
            config=config,
            seeds=targets,
        )

        self.assertEqual(
            len(review["entries"]),
            len(self.sources),
        )

        self.assertTrue(
            all(
                entry["status"] == "change"
                for entry in review["entries"]
            ),
            review["entries"],
        )

        approved = preview.convert_approval_plan(review)

        self.assertEqual(
            [entry["target"] for entry in approved["entries"]],
            targets,
        )

        request = {
            "operation": "convert",
            "policy": "create",
            "sources": list(self.sources),
            "destination": str(self.outputs),
            "config": dict(config),
        }

        return approved, request

    def execute(
        self, plan, request, workers=2, **kwargs
    ):
        capture = io.StringIO()

        # Force the experimental worker count for
        # deterministic safety qualification. Resource
        # policy is tested separately below.
        budget = {
            "requested_workers": workers,
            "workers": workers,
            "entries": len(plan["entries"]),
            "reason": "Regression qualification",
        }

        with (
            patch.dict(
                os.environ,
                {
                    "KIMNG_BATCH_WORKERS": str(workers),
                    "KIMNG_BATCH_TIMING": "1",
                },
            ),
            patch(
                "kim_process.derivative_worker_budget",
                return_value=budget,
            ) as admission,
            contextlib.redirect_stderr(capture),
        ):
            results = encoding.execute_reviewed_image_batch(
                plan,
                expected_request=request,
                **kwargs,
            )

        admission.assert_called_once()

        reports = [
            json.loads(line.split(" ", 1)[1])
            for line in capture.getvalue().splitlines()
            if line.startswith("KIMNG_BATCH_TIMING ")
        ]

        self.assertEqual(len(reports), 1)
        self.assertEqual(
            reports[0]["resource_admission"]["workers"],
            workers,
        )

        self.assertEqual(
            admission.call_args.args[1],
            workers,
        )

        self.assertEqual(
            reports[0]["completed"],
            len(results),
        )

        return results

    def assert_sources_unchanged(self):
        for path, expected in self.authority.items():
            self.assertEqual(
                snapshot(path), expected, str(path)
            )

    def assert_staging_clean(self):
        self.assertFalse(
            list(self.outputs.glob(".kimng-stage.*"))
        )

    def test_mixed_still_conversion_equivalence(self):
        self.prepare(["jpg", "png", "jxl", "jpg"])

        reference = None

        for workers in (1, 2, 4):
            with self.subTest(workers=workers):
                plan, request = self.plan("webp")
                completed = []

                results = self.execute(
                    plan,
                    request,
                    workers,
                    item_finished=completed.append,
                )

                self.assertCountEqual(completed, results)

                self.assertEqual(
                    [result["source"] for result in results],
                    self.sources,
                )

                self.assertTrue(
                    all(result.get("ok") for result in results),
                    results,
                )

                hashes = [
                    digest(Path(result["output"]))
                    for result in results
                ]

                if reference is None:
                    reference = hashes
                else:
                    self.assertEqual(hashes, reference)

                self.assert_sources_unchanged()
                self.assert_staging_clean()

                for result in results:
                    Path(result["output"]).unlink()

    def test_webp_and_jxl_to_png(self):
        self.prepare(["webp", "jxl", "webp", "jpg"])

        plan, request = self.plan("png")
        results = self.execute(plan, request)

        self.assertTrue(
            all(result.get("ok") for result in results),
            results,
        )

        self.assertEqual(len(results), 4)

        self.assert_sources_unchanged()
        self.assert_staging_clean()

    def test_png_webp_jxl_to_jpeg(self):
        self.prepare(["png", "webp", "jxl"])

        plan, request = self.plan("jpg")
        results = self.execute(plan, request)

        self.assertTrue(
            all(result.get("ok") for result in results),
            results,
        )

        self.assertEqual(len(results), 3)

        self.assert_sources_unchanged()
        self.assert_staging_clean()

    def test_late_collision_isolated_at_real_publisher(self):
        self.prepare(["png", "jpg", "jxl", "png"])

        plan, request = self.plan("webp")

        target = Path(plan["entries"][1]["target"])
        sentinel = b"UNRELATED OCCUPIED DESTINATION"

        real_publish = preview.publish_reviewed_derivative

        def collide(entry, stage, **kwargs):
            if Path(entry["target"]) == target:
                # Introduce the collision only after
                # encoding and verification have succeeded.
                with target.open("xb") as stream:
                    stream.write(sentinel)

            return real_publish(
                entry, stage, **kwargs
            )

        with patch(
            "kim_preview.publish_reviewed_derivative",
            side_effect=collide,
        ):
            results = self.execute(plan, request)

        self.assertEqual(len(results), 4)
        self.assertFalse(results[1]["ok"])
        self.assertTrue(results[1].get("error"))

        self.assertEqual(
            target.read_bytes(), sentinel
        )

        self.assertEqual(
            sum(bool(result["ok"]) for result in results),
            3,
        )

        self.assertEqual(
            sorted(path.name for path in self.outputs.iterdir()),
            sorted(
                Path(entry["target"]).name
                for entry in plan["entries"]
            ),
        )

        self.assert_sources_unchanged()
        self.assert_staging_clean()

    def test_cancellation_after_real_publication(self):
        self.prepare(["png", "jpg", "jxl", "png"])

        plan, request = self.plan("webp")

        stop = threading.Event()
        published = []

        real_publish = preview.publish_reviewed_derivative

        def publish_and_cancel(entry, stage, **kwargs):
            real_publish(entry, stage, **kwargs)

            published.append(entry["target"])
            stop.set()

        with patch(
            "kim_preview.publish_reviewed_derivative",
            side_effect=publish_and_cancel,
        ):
            results = self.execute(
                plan,
                request,
                cancelled=stop.is_set,
            )

        self.assertEqual(len(published), 1)

        successes = [
            result["output"]
            for result in results
            if result.get("ok")
        ]

        self.assertEqual(successes, published)

        self.assertTrue(
            Path(published[0]).is_file()
        )

        self.assertEqual(
            len(list(self.outputs.iterdir())), 1
        )

        self.assertLessEqual(len(results), 2)

        self.assert_sources_unchanged()
        self.assert_staging_clean()

    def test_cancellation_reaps_real_encoder_process(self):
        self.prepare(["jxl", "jxl", "jxl", "jxl"])

        plan, request = self.plan("webp")

        stop = threading.Event()
        observed_pids = []
        lock = threading.Lock()

        real_popen = subprocess.Popen

        def observe_popen(arguments, *args, **kwargs):
            child = real_popen(arguments, *args, **kwargs)

            executable = Path(
                str(arguments[0])
            ).name

            if executable == "djxl":
                with lock:
                    observed_pids.append(child.pid)

                    # Cancellation occurs after the real
                    # encoder process has been launched.
                    stop.set()

            return child

        with patch(
            "kim_process.subprocess.Popen",
            side_effect=observe_popen,
        ):
            results = self.execute(
                plan,
                request,
                cancelled=stop.is_set,
            )

        self.assertTrue(observed_pids)

        self.assertTrue(results)

        self.assertTrue(
            all(
                result.get("cancelled")
                for result in results
            ),
            results,
        )

        self.assertFalse(
            list(self.outputs.iterdir())
        )

        for pid in observed_pids:
            self.assertFalse(
                Path(f"/proc/{pid}").exists(),
                f"Encoder process {pid} was not reaped",
            )

        self.assert_sources_unchanged()
        self.assert_staging_clean()

    def test_default_concurrent_policy(self):
        self.prepare(["png", "jpg", "jxl", "png"])

        plan, request = self.plan("webp")

        environment = {
            key: value
            for key, value in os.environ.items()
            if key not in (
                "KIMNG_BATCH_WORKERS",
                "KIMNG_ENCODER_THREADS",
                "KIMNG_BATCH_TIMING",
            )
        }

        environment["KIMNG_BATCH_TIMING"] = "1"

        capture = io.StringIO()

        budget = {
            "requested_workers": 4,
            "workers": 4,
            "entries": 4,
            "reason": "Default policy regression",
        }

        with (
            patch.dict(os.environ, environment, clear=True),
            patch(
                "kim_process.derivative_worker_budget",
                return_value=budget,
            ) as admission,
            contextlib.redirect_stderr(capture),
        ):
            results = encoding.execute_reviewed_image_batch(
                plan,
                expected_request=request,
            )

        self.assertEqual(admission.call_args.args[1], 4)

        reports = [
            json.loads(line.split(" ", 1)[1])
            for line in capture.getvalue().splitlines()
            if line.startswith("KIMNG_BATCH_TIMING ")
        ]

        self.assertEqual(len(reports), 1)

        self.assertEqual(
            reports[0]["encoder_thread_limit"], 2
        )

        self.assertEqual(
            reports[0]["resource_admission"]["workers"], 4
        )

        self.assertEqual(len(results), 4)

        self.assertTrue(
            all(result.get("ok") for result in results),
            results,
        )

        self.assert_sources_unchanged()
        self.assert_staging_clean()

    def test_default_sequential_resource_fallback(self):
        self.prepare(["png", "jpg", "jxl"])

        plan, request = self.plan("webp")

        environment = {
            key: value
            for key, value in os.environ.items()
            if key not in (
                "KIMNG_BATCH_WORKERS",
                "KIMNG_ENCODER_THREADS",
                "KIMNG_BATCH_TIMING",
            )
        }

        environment["KIMNG_BATCH_TIMING"] = "1"

        budget = {
            "requested_workers": 4,
            "workers": 1,
            "entries": 3,
            "reason": "Resource-limited regression",
        }

        capture = io.StringIO()

        with (
            patch.dict(os.environ, environment, clear=True),
            patch(
                "kim_process.derivative_worker_budget",
                return_value=budget,
            ),
            contextlib.redirect_stderr(capture),
        ):
            results = encoding.execute_reviewed_image_batch(
                plan,
                expected_request=request,
            )

        reports = [
            json.loads(line.split(" ", 1)[1])
            for line in capture.getvalue().splitlines()
            if line.startswith("KIMNG_BATCH_TIMING ")
        ]

        self.assertEqual(len(reports), 1)

        self.assertIsNone(
            reports[0]["encoder_thread_limit"]
        )

        self.assertEqual(
            reports[0]["resource_admission"]["workers"], 1
        )

        self.assertEqual(len(results), 3)

        self.assertTrue(
            all(result.get("ok") for result in results),
            results,
        )

        self.assert_sources_unchanged()
        self.assert_staging_clean()

    def test_concurrent_progress_before_first_result(self):
        self.prepare(["png", "jpg", "jxl"])

        plan, request = self.plan("webp")

        events = []

        def progress(index, total, source, stage):
            events.append(
                ("progress", index, total, source, stage)
            )

        def finished(result):
            events.append(("finished", result))

        results = self.execute(
            plan,
            request,
            workers=2,
            progress=progress,
            item_finished=finished,
        )

        self.assertTrue(events)

        self.assertEqual(
            events[0][:4],
            ("progress", 0, 3, ""),
        )

        self.assertIn(
            "concurrently", events[0][4]
        )

        self.assertCountEqual(
            [
                event[1]
                for event in events
                if event[0] == "finished"
            ],
            results,
        )

        self.assertTrue(
            all(result.get("ok") for result in results),
            results,
        )

        self.assert_sources_unchanged()
        self.assert_staging_clean()

    def test_real_execution_delivers_fast_images_before_slow_first(self):
        self.prepare(["png", "jpg", "jxl"])

        plan, request = self.plan("webp")

        first_source = self.sources[0]
        release_first = threading.Event()
        completed = []

        real_encode = encoding.encode_reviewed_conversion_entry

        def controlled_encode(entry, *args, **kwargs):
            if entry["source"] == first_source:
                if not release_first.wait(timeout=15):
                    raise AssertionError(
                        "First encoder was not released by completion callback"
                    )

            return real_encode(entry, *args, **kwargs)

        def finished(result):
            completed.append(result)

            if result["source"] != first_source:
                release_first.set()

        try:
            with patch.object(
                encoding,
                "encode_reviewed_conversion_entry",
                side_effect=controlled_encode,
            ):
                results = self.execute(
                    plan,
                    request,
                    workers=2,
                    item_finished=finished,
                )

        finally:
            release_first.set()

        self.assertTrue(
            all(result.get("ok") for result in results),
            results,
        )

        self.assertNotEqual(
            completed[0]["source"], first_source
        )

        self.assertEqual(
            [result["source"] for result in results],
            self.sources,
        )

        self.assertCountEqual(completed, results)
        self.assert_sources_unchanged()
        self.assert_staging_clean()

    def test_resource_budget_respects_requested_limit(self):
        self.prepare(["png", "jpg", "jxl"])

        plan, _ = self.plan("webp")

        for requested in (1, 2, 4):
            with self.subTest(requested=requested):
                budget = process.derivative_worker_budget(
                    plan["entries"],
                    requested,
                )

                self.assertGreaterEqual(
                    budget["workers"], 1
                )

                self.assertLessEqual(
                    budget["workers"],
                    min(requested, len(plan["entries"])),
                )


if __name__ == "__main__":
    unittest.main()
