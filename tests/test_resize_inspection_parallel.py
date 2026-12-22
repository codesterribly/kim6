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
from kim_action_dialog import SourceHeaders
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


if __name__ == "__main__":
    unittest.main()
