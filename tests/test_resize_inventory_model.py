"""Resize Settings inventory and observable review eligibility."""
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QTableView, QTableWidget

from kim_action_dialog import ActionDialog, SourceHeaders, resize_output_review
from kim_review_ui import DestinationControls
from kim_preview import build_resize_records


class ResizeInventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, done):
        deadline = time.monotonic() + 10
        while not done() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(done(), "Resize inventory did not settle")

    def close_dialog(self, dialog):
        dialog.reject()
        self.wait_for(lambda: dialog.worker is None)
        dialog.close()
        self.app.processEvents()

    def test_mixed_inventory_preserves_columns_paths_and_updates_geometry(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("one", "two"):
                (root / name).mkdir()
            first = root / "one" / "same.png"
            second = root / "two" / "same.png"
            broken = root / "two" / "broken.png"
            for path, width, height in ((first, 100, 80), (second, 40, 30)):
                image = QImage(width, height, QImage.Format_RGB32)
                image.fill(0xff556677)
                self.assertTrue(image.save(str(path)))
            broken.write_bytes(b"not an image")

            dialog = ActionDialog("resize", list(map(str, (first, second, broken))))
            try:
                dialog.show()
                self.wait_for(lambda: dialog.worker is None)
                table = dialog.resize_table
                self.assertIsInstance(table, QTableView)
                self.assertNotIsInstance(table, QTableWidget)
                model = table.model()
                self.assertEqual([model.headerData(i, Qt.Horizontal) for i in range(4)],
                                 ["Image", "Original", "Planned", "State"])
                self.assertEqual([model.index(row, 0).data(Qt.UserRole) for row in range(3)],
                                 list(map(str, (first, second, broken))))
                self.assertEqual(model.index(2, 3).data(), "Blocked")
                self.assertTrue(model.index(2, 3).data(Qt.ToolTipRole))
                self.assertFalse(table.selectionModel().hasSelection())
                self.wait_for(lambda: model.index(0, 0).data(Qt.DecorationRole) is not None)
                self.assertEqual(model.index(0, 0).data(Qt.UserRole), str(first))

                dialog.fields["method"].setCurrentIndex(dialog.fields["method"].findData("percent"))
                dialog.fields["percent"].setValue(50)
                self.assertFalse(dialog.apply.isEnabled())
                self.assertEqual(model.index(0, 2).data(), "Pending")
                self.wait_for(lambda: model.index(0, 2).data() == "50 × 40")
                self.assertEqual(model.index(1, 2).data(), "20 × 15")
                self.assertEqual(model.index(2, 2).data(), "No output")
                self.assertTrue(dialog.apply.isEnabled())
                self.assertIn("2 Ready", dialog.resize_summary.text())
                self.assertIn("1 Blocked", dialog.resize_summary.text())
            finally:
                self.close_dialog(dialog)

    def test_inspection_rows_update_immediately_and_progress_uses_latest_result(self):
        paths = ["/synthetic/first.png", "/synthetic/second.png"]
        with patch.object(SourceHeaders, "start"):
            dialog = ActionDialog("resize", paths)
        try:
            dialog.update_resize_inspection(1, 2, paths[0], (100, 80), "")
            dialog.update_resize_inspection(2, 2, paths[1], None, "Unreadable")
            self.assertEqual(dialog.resize_model.index(0, 1).data(), "100 × 80")
            self.assertEqual(dialog.resize_model.index(1, 3).data(), "Blocked")
            self.assertEqual(dialog.resize_progress.value(), 0)
            self.app.processEvents()
            self.assertEqual(dialog.resize_progress.value(), 2)
            self.assertEqual(dialog.resize_summary.text(), "Inspecting images: 2 of 2")
        finally:
            dialog.worker = None
            self.close_dialog(dialog)

    def test_review_replan_collision_preserves_mixed_targets_until_recovery(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "KIM_FILENAME_COLLISION_POLICY": "block",
            "KIM_DESTINATION_SUBFOLDER_MODE": "none",
        }):
            root = Path(tmp)
            one, two, occupied, approved = (root / name for name in ("one", "two", "occupied", "approved"))
            for directory in (one, two, occupied, approved):
                directory.mkdir()
            alias = root / "approved alias"
            alias.symlink_to(approved, target_is_directory=True)
            paths = (one / "a.png", two / "b.png")
            for path in paths:
                image = QImage(100, 80, QImage.Format_RGB32)
                image.fill(0xff556677)
                self.assertTrue(image.save(str(path)))
            records, seeds = build_resize_records(
                [(str(path), "", "Ready", "") for path in paths], "", "resized", "suffix",
            )
            original_targets = [target for _, target, _, _ in records]
            self.assertEqual([Path(target).parent for target in original_targets], [one, two])
            contender = occupied / Path(original_targets[0]).name
            contender.write_bytes(b"keep")
            seen = {}
            errors = []
            timer = QTimer()
            timeout = QTimer()
            timeout.setSingleShot(True)

            def cancel():
                dialog = self.app.activeModalWidget()
                if isinstance(dialog, QDialog):
                    dialog.reject()

            def interact():
                dialog = self.app.activeModalWidget()
                if not isinstance(dialog, QDialog):
                    return
                controls = dialog.findChild(DestinationControls)
                box = dialog.findChild(QDialogButtonBox)
                if controls is None or box is None:
                    return
                apply = box.button(QDialogButtonBox.Ok)
                if not apply.isEnabled():
                    return
                timer.stop()
                try:
                    table = dialog.findChild(QTableWidget)
                    controls.entry.setText(str(occupied))
                    controls.submit()
                    self.assertFalse(apply.isEnabled())
                    self.assertIn("collision", controls.feedback.text().lower())
                    self.assertEqual([table.item(i, 1).text() for i in range(2)],
                                     [Path(target).name for target in original_targets])
                    controls.reset_directory()
                    self.assertTrue(apply.isEnabled())
                    controls.entry.setText(str(alias))
                    controls.submit()
                    self.assertTrue(apply.isEnabled())
                    seen["directory"] = controls.entry.text()
                    apply.click()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.reject()

            timer.timeout.connect(interact)
            timeout.timeout.connect(cancel)
            timer.start(10)
            timeout.start(10000)
            try:
                outcome = resize_output_review(records, seeds, None, "", "50%", "auto")
            finally:
                timeout.stop()
                timer.stop()

            if errors:
                raise errors[0]
            self.assertEqual(seen["directory"], str(alias))
            self.assertEqual(outcome["status"], "approved")
            self.assertEqual(outcome["destination"], str(alias))
            self.assertEqual([item["target"] for item in outcome["plan"]["entries"]],
                             [str(alias / Path(target).name) for target in original_targets])
            self.assertEqual(contender.read_bytes(), b"keep")
            self.assertEqual(list(approved.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
