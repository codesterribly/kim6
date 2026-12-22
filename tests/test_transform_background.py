import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QWidget
from kim_action_dialog import RotateBatchDialog, FlipBatchDialog
from kim_review_ui import TransformReviewPreview
from kim_process import identity
import kim_transform_inventory as inventory


class TransformBackgroundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_large_inventory_has_bounded_widgets(self):
        paths = [f"/unused/{i}.jpg" for i in range(10000)]
        for cls, mode in ((RotateBatchDialog, "90"), (FlipBatchDialog, "flip")):
            dialog = cls(paths, mode, naming={})
            try:
                self.assertEqual(dialog.model.rowCount(), 10000)
                self.assertLess(len(dialog.findChildren(QWidget)), 150)
                dialog.set_all("SKIP")
                self.assertEqual(dialog.counts["skipped"], 10000)
                self.assertFalse(dialog.apply.isEnabled())
            finally:
                dialog.reject()

    def test_workers_stale_results_and_back_navigation(self):
        lock = threading.Lock()
        counts = {"active": 0, "peak": 0}

        def inspect(path, mode, angle, rotating, dimensions):
            with lock:
                counts["active"] += 1
                counts["peak"] = max(counts["peak"], counts["active"])
            try:
                time.sleep(0.08)
                token = identity(path)
                plan = SimpleNamespace(
                    method="reencode", preservation_class="Ready",
                    summary="Re-encode", reason="",
                    target_width=10, target_height=20,
                )
                return {
                    "stamp": token, "orig_dims": (10, 20),
                    "loss_plan": plan, "loss_plan_key": (tuple(token), angle),
                }
            finally:
                with lock:
                    counts["active"] -= 1

        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for i in range(8):
                path = Path(directory) / f"{i}.png"
                path.write_bytes(b"test")
                paths.append(str(path))

            with patch.object(inventory, "inspect_transform_inventory", inspect), \
                 patch.object(inventory, "render_transform_row", return_value=(None, None)):
                for cls, mode in ((RotateBatchDialog, "90"), (FlipBatchDialog, "flip")):
                    dialog = cls(paths, mode, naming={})
                    try:
                        dialog.show()
                        dialog._pump()
                        dialog._change(0, "SKIP")

                        deadline = time.monotonic() + 15
                        while (dialog.tasks or dialog.queue) and time.monotonic() < deadline:
                            self.app.processEvents()
                            time.sleep(0.01)

                        self.assertFalse(dialog.tasks)
                        self.assertFalse(dialog.queue)
                        self.assertEqual(dialog.counts["ready"], 7)
                        self.assertEqual(dialog.counts["skipped"], 1)
                        self.assertIsNone(dialog.rows[0]["loss_plan"])
                        self.assertTrue(dialog.apply.isEnabled())

                        dialog.accept()
                        self.app.processEvents()
                        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                        dialog.show()
                        self.app.processEvents()
                        self.assertFalse(dialog.row_previews.closed)
                    finally:
                        dialog.reject()
                        self.app.processEvents()

        self.assertEqual(counts["peak"], 3)


if __name__ == "__main__":
    unittest.main()
