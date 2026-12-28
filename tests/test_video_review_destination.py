import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog
from kim_review_ui import DestinationControls
from kim_video_workflow_ui import video_review


class VideoReviewDestinationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_frame_review_destination_columns_and_details(self):
        from PySide6.QtWidgets import QLabel, QPushButton, QTableWidget
        from kim_video_dialog import frame_review

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first"
            second = root / "second"
            first.mkdir()
            second.mkdir()

            for mixed in (False, True):
                with self.subTest(mixed=mixed):
                    records = [
                        [
                            str(root / "video1.mp4"), "00:00:01",
                            "1920x1080", "png",
                            str(first / "video1.png"),
                            "Ready", "Source-resolution frame.", "single",
                        ],
                        [
                            str(root / "video2.mp4"), "00:00:01",
                            "1920x1080", "png",
                            str((second if mixed else first) / "video2.png"),
                            "Ready", "Source-resolution frame.", "single",
                        ],
                    ]

                    observed = []
                    test = self

                    class TestDialog(QDialog):
                        def exec(self):
                            table = self.findChild(QTableWidget)
                            headers = [
                                table.horizontalHeaderItem(i).text()
                                for i in range(table.columnCount())
                            ]
                            test.assertEqual(headers[-1], "Status")
                            test.assertEqual("Destination" in headers, mixed)

                            details = self.findChild(
                                QLabel, "videoFrameReviewDetails"
                            )
                            toggle = self.findChild(
                                QPushButton, "videoFrameReviewDetailsToggle"
                            )

                            test.assertTrue(details.isHidden())
                            toggle.click()
                            test.assertFalse(details.isHidden())
                            test.assertIn(records[0][0], details.text())
                            test.assertIn(records[0][4], details.text())
                            toggle.click()
                            test.assertTrue(details.isHidden())

                            observed.append(headers)
                            return QDialog.Rejected

                    with patch("kim_video_dialog.QDialog", TestDialog):
                        frame_review(
                            records, "" if mixed else str(first)
                        )

                    self.assertEqual(len(observed), 1)

    def test_cached_contact_preview_enables_apply(self):
        from PySide6.QtCore import Signal
        from PySide6.QtWidgets import QWidget, QDialogButtonBox
        from kim_video_dialog import frame_review
        from kim_video_contactsheet import ContactPreview, ContactPreviewPrefetch

        test = self

        class CachedPreview(QWidget):
            changed = Signal(bool)

            def request(self, source, config):
                self.changed.emit(True)

            def invalidate(self, message):
                self.changed.emit(False)

            def shutdown(self):
                pass

        class TestDialog(QDialog):
            def exec(self):
                preview = self.findChild(CachedPreview)
                box = self.findChild(QDialogButtonBox)
                button = box.button(QDialogButtonBox.Ok)

                test.assertTrue(
                    button.isEnabled(),
                    "Cached preview must enable Apply",
                )

                preview.changed.emit(False)
                test.assertFalse(button.isEnabled())

                preview.changed.emit(True)
                test.assertTrue(button.isEnabled())

                controls = self.findChild(DestinationControls)
                original = controls.entry.text()
                missing = str(Path(records[0][0]).parent / "missing")

                # An invalid destination must remain unapproved.
                controls.entry.setText(missing)
                controls.submit()
                test.assertFalse(button.isEnabled())

                # Returning to the original text is not validation.
                controls.entry.setText(original)
                preview.changed.emit(True)
                test.assertFalse(
                    button.isEnabled(),
                    "Preview completion bypassed destination validation",
                )

                # Successful validation must restore approval.
                controls.submit()
                test.assertTrue(button.isEnabled())

                # Destination validation can succeed before preview delivery.
                preview.changed.emit(False)
                controls.entry.setText(missing)
                controls.entry.setText(original)
                controls.submit()
                test.assertFalse(button.isEnabled())

                preview.changed.emit(True)
                test.assertTrue(
                    button.isEnabled(),
                    "Validated destination remained blocked after preview",
                )

                button.click()
                return self.result()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            records = [[
                str(root / "video.mp4"),
                "00:00:00 to 00:00:15",
                "1480x1003",
                "jpg",
                str(root / "video_contact-sheet.jpg"),
                "Ready",
                "9 frames",
                "contact",
            ]]

            with (
                patch("kim_video_dialog.QDialog", TestDialog),
                patch(
                    "kim_video_contactsheet.ContactPreview",
                    CachedPreview,
                ),
                patch("kim_video_contactsheet.ContactPreviewPrefetch"),
            ):
                result = frame_review(
                    records, "", {"columns": 3, "rows": 3}
                )

            self.assertEqual(result, ("apply", ""))

    def test_invalid_then_changed_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            original = Path(directory) / "original"
            changed = Path(directory) / "changed"
            original.mkdir()
            changed.mkdir()
            errors = []
            observed = []

            class TestDialog(QDialog):
                def exec(self):
                    def interact():
                        try:
                            controls = self.findChild(DestinationControls)
                            controls.entry.setText(str(original / "missing"))
                            controls.submit()
                            observed.append(controls.feedback.text())

                            controls.entry.setText(str(changed))
                            controls.submit()
                        except Exception as exc:
                            errors.append(exc)
                        finally:
                            if self.isVisible():
                                self.reject()

                    QTimer.singleShot(0, interact)
                    return super().exec()

            entries = [{
                "source": str(Path(directory) / "video.mp4"),
                "target": str(original / "video.mp4"),
                "status": "change",
                "detail": "",
            }]

            with patch("PySide6.QtWidgets.QDialog", TestDialog):
                result = video_review(
                    entries, {}, str(original), entries,
                    action_name="Test",
                    columns=("Source",),
                    widths=(200,),
                    describe=lambda entry, config: ("video.mp4",),
                    plan=lambda *args: None,
                )

            self.assertFalse(errors)
            self.assertTrue(observed)
            self.assertTrue(observed[0])
            self.assertEqual(result, ("destination", str(changed)))
