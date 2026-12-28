"""Focused tests for DestinationReviewLifecycle in kim_video_dialog.frame_review()."""

import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QPushButton

from kim_review_ui import DestinationControls
from kim_video_dialog import frame_review


class FrameReviewLifecycleTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.dest = self.root / "out"
        self.dest.mkdir()
        self.other = self.root / "other"
        self.other.mkdir()
        self.video = self.root / "clip.mp4"
        self.video.write_bytes(b"")
        self.records = [(
            str(self.video),
            "00:00:01.000",
            "320 × 180",
            "png",
            str(self.dest / "clip.png"),
            "Ready",
            "Ready to extract",
            "single",
        )]

    def _run_review(self, callback, **kwargs):
        def drive():
            dialog = next(
                w for w in self.app.topLevelWidgets()
                if w.isVisible()
            )
            callback(dialog)

        QTimer.singleShot(0, drive)
        return frame_review(self.records, str(self.dest), **kwargs)

    def _apply_button(self, dialog):
        return next(
            b for b in dialog.findChildren(QPushButton)
            if "Apply" in b.text()
        )

    def _button(self, dialog, label):
        return next(
            b for b in dialog.findChildren(QPushButton)
            if label in b.text()
        )

    def test_edit_invalidates_and_same_directory_restores_apply(self):
        def drive(dialog):
            controls = dialog.findChild(DestinationControls)
            apply_btn = self._apply_button(dialog)
            self.assertTrue(apply_btn.isEnabled())
            controls.entry.setText(str(self.other))
            controls.edited.emit()
            self.assertFalse(apply_btn.isEnabled())
            controls.entry.setText(str(self.dest))
            controls.submitted.emit(str(self.dest))
            self.assertTrue(apply_btn.isEnabled())
            apply_btn.click()

        outcome = self._run_review(drive)
        self.assertEqual(outcome, ("apply", str(self.dest)))

    def test_new_destination_requests_replan(self):
        def drive(dialog):
            controls = dialog.findChild(DestinationControls)
            controls.entry.setText(str(self.other))
            controls.submitted.emit(str(self.other))

        outcome = self._run_review(drive)
        self.assertEqual(outcome, ("destination", str(self.other)))

    def test_back_and_cancel_outcomes(self):
        back_outcome = self._run_review(
            lambda d: self._button(d, "Back").click(),
            allow_back=True,
        )
        self.assertEqual(back_outcome, ("back", ""))

        cancel_outcome = self._run_review(
            lambda d: self._button(d, "Cancel").click(),
            allow_back=True,
        )
        self.assertIsNone(cancel_outcome)


if __name__ == "__main__":
    unittest.main()
