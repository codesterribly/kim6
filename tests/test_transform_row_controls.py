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


if __name__ == "__main__":
    unittest.main()
