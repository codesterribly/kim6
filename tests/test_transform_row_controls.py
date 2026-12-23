import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QWidget

from kim_action_dialog import RotateBatchDialog, FlipBatchDialog
import kim_transform_inventory as inventory


class TransformRowControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_visible_previews_and_individual_buttons(self):
        image = QImage(80, 60, QImage.Format_RGB32)
        image.fill(0xff336699)

        with patch.object(
            inventory, "render_transform_row", return_value=(image, image)
        ), patch.object(
            inventory, "inspect_transform_inventory",
            side_effect=ValueError("Inspection deferred in test"),
        ):
            for cls, preset in ((RotateBatchDialog, "90"),
                                (FlipBatchDialog, "flip")):
                dialog = cls(
                    [f"/unused/{i}.jpg" for i in range(10000)],
                    preset, naming={},
                )
                try:
                    dialog.set_all("SKIP")
                    dialog.show()

                    deadline = time.monotonic() + 5
                    while (len(dialog.row_previews.cache) < 3
                           and time.monotonic() < deadline):
                        self.app.processEvents()
                        time.sleep(0.01)

                    self.assertGreaterEqual(len(dialog.row_previews.cache), 3)
                    self.assertLess(len(dialog.findChildren(QWidget)), 150)
                    self.assertEqual(dialog.model.columnCount(), 5)
                    self.assertLessEqual(len(dialog.row_previews.tasks), 3)

                    rect = dialog.table.visualRect(dialog.model.index(1, 2))
                    _, mode, button = next(dialog.row_delegate.buttons(rect))
                    QTest.mouseClick(
                        dialog.table.viewport(), Qt.LeftButton,
                        pos=button.center(),
                    )
                    self.assertEqual(dialog.rows[1]["mode"], mode)
                    self.assertEqual(dialog.rows[0]["mode"], "SKIP")

                    if cls is RotateBatchDialog:
                        rect = dialog.table.visualRect(dialog.model.index(1, 2))
                        _, _, button = next(
                            entry for entry in dialog.row_delegate.buttons(rect)
                            if entry[1] == "custom"
                        )
                        with patch.object(
                            QInputDialog, "getDouble",
                            return_value=(37.5, True),
                        ):
                            QTest.mouseClick(
                                dialog.table.viewport(), Qt.LeftButton,
                                pos=button.center(),
                            )
                        self.assertEqual(dialog.action(dialog.rows[1]), "37.5")
                finally:
                    dialog.reject()
                    self.app.processEvents()

                self.assertFalse(dialog.row_previews.tasks)
                self.assertFalse(dialog.tasks)

    def test_transform_action_changes_reuse_protected_original_thumbnail(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from kim_photo_selection import read_thumbnail
        from kim_process import identity

        with TemporaryDirectory() as directory:
            source = Path(directory) / "photo.png"
            image = QImage(120, 80, QImage.Format_RGB32)
            image.fill(0xff336699)
            self.assertTrue(image.save(str(source)))
            before = identity(source)
            atime = source.stat().st_atime_ns
            dialog = RotateBatchDialog([str(source)], "90", naming={})
            try:
                with patch("kim_photo_selection.read_thumbnail", wraps=read_thumbnail) as reads:
                    dialog.show()
                    def wait_preview(angle):
                        deadline = time.monotonic() + 8
                        while time.monotonic() < deadline:
                            self.app.processEvents()
                            key = dialog.row_previews.key(dialog.rows[0])
                            if key is not None and key[2] == angle:
                                pair = dialog.row_previews.cache.get(key)
                                if pair and pair[1] is not None:
                                    return pair
                            time.sleep(0.01)
                        self.fail("Timed out waiting for transformative preview")
                    first = wait_preview("90")
                    dialog.set_row_action(0, "180")
                    second = wait_preview("180")
                    dialog.set_row_action(0, "270")
                    third = wait_preview("270")
                    self.assertEqual(first[0], second[0])
                    self.assertEqual(first[0], third[0])
                    self.assertEqual(second[1].size(), first[0].size())
                    self.assertEqual(third[1].width(), first[0].height())
                    self.assertEqual(reads.call_count, 1)
            finally:
                dialog.reject()
                self.app.processEvents()
            self.assertEqual(identity(source), before)
            self.assertEqual(source.stat().st_atime_ns, atime)

            # A retained original can never satisfy a different source identity.
            image.fill(0xffaa6633)
            self.assertTrue(image.save(str(source)))
            with self.assertRaisesRegex(ValueError, "changed"):
                inventory.render_transform_row(
                    str(source), tuple(before), "180", True, False, first[0]
                )


if __name__ == "__main__":
    unittest.main()
