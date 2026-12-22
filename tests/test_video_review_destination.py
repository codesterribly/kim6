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
