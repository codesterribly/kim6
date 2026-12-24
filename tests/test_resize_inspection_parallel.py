import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication
from kim_action_dialog import GeometryPlan, SourceHeaders
from kim_process import source_token


class ResizeInspectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_bounded_ordered_and_independent_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            files = []
            for i in range(12):
                path = Path(directory) / f"{i}.png"
                path.write_bytes(b"fixture")
                files.append(str(path))

            lock = threading.Lock()
            active = 0
            peak = 0

            def inspect(path, cache, *, include_records):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                try:
                    time.sleep(0.025)
                    if Path(path).name == "4.png":
                        raise ValueError("fixture failure")
                    return source_token(Path(path).stat()), (
                        ("PNG", 640, 480, "Undefined"),
                    )
                finally:
                    with lock:
                        active -= 1

            parent = QObject()
            parent.kind = "resize"
            parent.frame_cache = object()
            worker = SourceHeaders(files, parent)
            delivered = []
            worker.header_progress.connect(
                lambda n, total, path, record, problem:
                    delivered.append((path, problem))
            )

            with patch.dict(os.environ, {"KIMNG_REVIEW_WORKERS": "3"}), \
                 patch("os.cpu_count", return_value=4), \
                 patch("kim_selection.require_raster_action_source"), \
                 patch("kim_action_dialog.resize_frame_inspection",
                       side_effect=inspect):
                worker.run()

            self.assertGreater(peak, 1)
            self.assertLessEqual(peak, 3)
            self.assertEqual([p for p, _ in delivered], files)
            self.assertEqual(worker.problems, {files[4]: "fixture failure"})
            self.assertEqual(len(worker.headers), 11)
            self.assertEqual(active, 0)


    def test_cancelled_serial_header_is_not_delivered(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "one.png"
            source.write_bytes(b"fixture")
            parent = QObject()
            parent.kind = "resize"
            parent.frame_cache = object()
            worker = SourceHeaders([str(source)], parent)
            cancelled = threading.Event()
            delivered = []
            worker.header_progress.connect(lambda *args: delivered.append(args))

            def inspect(path, cache, *, include_records):
                cancelled.set()
                return source_token(Path(path).stat()), (
                    ("PNG", 640, 480, "Undefined"),
                )

            with patch.object(worker, "isInterruptionRequested", side_effect=cancelled.is_set), \
                 patch("kim_selection.require_raster_action_source"), \
                 patch("kim_action_dialog.resize_frame_inspection", side_effect=inspect):
                worker.run()

            self.assertEqual(delivered, [])
            self.assertEqual(worker.headers, {})
            self.assertEqual(worker.stamps, {})


    def test_cancelled_compression_header_is_not_retained(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "one.png"
            source.write_bytes(b"fixture")
            parent = QObject()
            parent.kind = "compress"
            worker = SourceHeaders([str(source)], parent)
            cancelled = threading.Event()
            delivered = []
            worker.compression_progress.connect(lambda *args: delivered.append(args))

            def inspect(path, token, *, timeout, observed_format, observe_auxiliary):
                observed_format("PNG")
                observe_auxiliary(False)
                cancelled.set()
                return "PNG", 640, 480

            with patch.object(worker, "isInterruptionRequested", side_effect=cancelled.is_set), \
                 patch("kim_compress_core.check_compression_eligibility", side_effect=inspect):
                worker.run()

            self.assertEqual(delivered, [])
            self.assertEqual(worker.headers, {})
            self.assertEqual(worker.stamps, {})
            self.assertEqual(worker.auxiliary, {})


    def test_geometry_cancellation_is_not_an_inspection_failure(self):
        parent = QObject()
        source = "/synthetic/image.png"
        worker = GeometryPlan([source], {source: (640, 480, "PNG", None)}, "50%", parent)
        cancelled = threading.Event()

        def calculate(*args):
            cancelled.set()
            return 320, 240

        with patch.object(worker, "isInterruptionRequested", side_effect=cancelled.is_set), \
             patch("kim_action_dialog.resize_image_geometry", side_effect=calculate):
            worker.run()

        self.assertEqual(worker.rows, [])
        self.assertEqual(worker.lines, [])
        self.assertIsNone(worker.error)


    def test_compression_reports_mixed_eligibility_and_changed_source_in_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            good, blocked, changed, pdf = [root / name for name in
                                            ("good.png", "blocked.jpg", "changed.png", "document.pdf")]
            for path in (good, blocked, changed):
                path.write_bytes(b"fixture")
            pdf.write_bytes(b"%PDF-1.4\n")
            files = [str(path) for path in (good, blocked, changed, pdf)]
            parent = QObject()
            parent.kind = "compress"
            worker = SourceHeaders(files, parent)
            delivered = []
            worker.compression_progress.connect(
                lambda index, total, path, record, problem: delivered.append((path, record, problem))
            )

            def inspect(path, token, *, timeout, observed_format, observe_auxiliary):
                if path == blocked:
                    observed_format("JPEG")
                    raise ValueError("unsupported auxiliary data")
                observed_format("PNG")
                observe_auxiliary(False)
                if path == changed:
                    path.write_bytes(b"changed source")
                return "PNG", 640, 480

            with patch("kim_compress_core.check_compression_eligibility", side_effect=inspect):
                worker.run()

            self.assertIsNone(worker.error)
            self.assertEqual([row[0] for row in delivered], files)
            self.assertEqual(worker.headers[str(good)], (640, 480, "PNG", None))
            self.assertEqual(worker.headers[str(blocked)], (None, None, "JPEG", None))
            self.assertEqual(worker.stamps[str(blocked)], source_token(blocked.stat()))
            self.assertIn("unsupported auxiliary data", worker.problems[str(blocked)])
            self.assertNotIn(str(changed), worker.headers)
            self.assertNotIn(str(changed), worker.stamps)
            self.assertIn("Source changed", worker.problems[str(changed)])
            self.assertEqual(worker.headers[str(pdf)], (None, None, "PDF", None))
            self.assertNotIn(str(pdf), worker.stamps)
            self.assertEqual(worker.auxiliary, {str(good): False})

    def test_geometry_keeps_order_and_memoizes_compatible_dimensions(self):
        with tempfile.TemporaryDirectory() as directory:
            files = [str(Path(directory) / f"{i}.png") for i in range(3)]
            for name in files:
                Path(name).write_bytes(b"fixture")
            parent = QObject()
            parent.header_errors = {files[1]: "blocked header"}
            headers = {name: (640, 480, "PNG", None) for name in files}
            worker = GeometryPlan(files, headers, "50%", parent)

            def preservation(source, token, **kwargs):
                if str(source) == files[2]:
                    raise ValueError("blocked preservation")
                return "preservation note"

            with patch("kim_action_dialog.resize_image_geometry", return_value=(320, 240)) as geometry, \
                 patch("kim_image_encoding.inspect_resize_preservation", side_effect=preservation):
                worker.run()

            geometry.assert_called_once_with(640, 480, "50%")
            self.assertIsNone(worker.error)
            self.assertEqual(worker.rows, [
                (files[0], 640, 480, 320, 240, "Ready", "preservation note"),
                (files[1], 640, 480, 0, 0, "Blocked", "blocked header"),
                (files[2], 640, 480, 320, 240, "Blocked", "blocked preservation"),
            ])
            self.assertEqual(len(worker.lines), 2)


    def test_conversion_review_preserves_order_and_worker_ceiling(self):
        from kim_preview import ConversionInspectionPool, base_entry

        with tempfile.TemporaryDirectory() as directory:
            sites = []
            for i in range(12):
                path = Path(directory) / f"{i}.png"
                path.write_bytes(b"fixture")
                sites.append(str(path))
            lock = threading.Lock()
            active = 0
            peak = 0
            context = ("fixture",)
            config = {"policy": "create"}

            def inspect(entry, _config, _registry):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(active, peak)
                try:
                    time.sleep(.025)
                    entry["input_format"] = "PNG"
                finally:
                    with lock:
                        active -= 1

            with patch.dict(os.environ, {"KIMNG_REVIEW_WORKERS": "99"}), \
                 patch("os.cpu_count", return_value=3), \
                 patch("kim_preview.conversion_plan", side_effect=inspect):
                pool = ConversionInspectionPool(sites, config, None, context, {}, lambda: False)
                try:
                    observed = []
                    for path in sites:
                        entry = base_entry(path, preserve_alias=True)
                        key = (entry["source"], tuple(entry["identity"]), context)
                        observed.append(pool.observation(key)["source"])
                    self.assertEqual(observed, sites)
                finally:
                    pool.close()

            self.assertEqual(peak, 3)
            self.assertEqual(active, 0)


if __name__ == "__main__":
    unittest.main()
