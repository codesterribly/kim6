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


    def test_frame_timestamp_is_bounded_by_video_duration(self):
        from PySide6.QtWidgets import QDoubleSpinBox
        from kim_video_dialog import frame_options

        short = str(self.root / "dji_short.mp4")
        Path(short).write_bytes(b"")
        inspected = [{
            "source": short,
            "info": {
                "duration": 7.975,
                "width": 320,
                "height": 180,
            },
        }]
        observed = {}

        def drive():
            dialog = next(
                w for w in self.app.topLevelWidgets()
                if w.isVisible()
            )
            try:
                editor = dialog.findChild(
                    QDoubleSpinBox, "frameTimestampEditor"
                )
                observed["initial"] = editor.value()
                observed["maximum"] = editor.maximum()
                observed["apply_all_visible"] = self._button(
                    dialog, "Apply to all"
                ).isVisible()

                editor.setValue(45.0)
                observed["bounded"] = editor.value()
                observed["review"] = self._button(
                    dialog, "Review"
                ).isEnabled()
            finally:
                dialog.reject()

        QTimer.singleShot(0, drive)
        result = frame_options(
            "single", "00:00:45", "png",
            [short], inspected=inspected
        )

        self.assertIsNone(result)
        self.assertEqual(observed["initial"], 1.0)
        self.assertAlmostEqual(observed["maximum"], 7.974)
        self.assertAlmostEqual(observed["bounded"], 7.974)
        self.assertFalse(observed["apply_all_visible"])
        self.assertTrue(observed["review"])

    def test_apply_all_requires_timestamp_valid_for_every_video(self):
        from PySide6.QtWidgets import QDoubleSpinBox, QTableWidget
        from kim_video_dialog import frame_options

        short = str(self.root / "short.mp4")
        longer = str(self.root / "longer.mp4")

        for source in (short, longer):
            Path(source).write_bytes(b"")

        inspected = [
            {
                "source": short,
                "info": {
                    "duration": 8.2,
                    "width": 320,
                    "height": 180,
                },
            },
            {
                "source": longer,
                "info": {
                    "duration": 60.0,
                    "width": 320,
                    "height": 180,
                },
            },
        ]
        observed = {}

        def drive():
            dialog = next(
                w for w in self.app.topLevelWidgets()
                if w.isVisible()
            )
            try:
                editor = dialog.findChild(
                    QDoubleSpinBox, "frameTimestampEditor"
                )
                table = dialog.findChild(QTableWidget)
                button = self._button(dialog, "Apply to all")

                table.setCurrentCell(1, 0)
                observed["long_max"] = editor.maximum()

                editor.setValue(45.0)
                observed["invalid_batch"] = button.isEnabled()

                table.setCurrentCell(0, 0)
                observed["short_max"] = editor.maximum()
                observed["short_value"] = editor.value()

                table.setCurrentCell(1, 0)
                observed["retained_long"] = editor.value()

                editor.setValue(5.0)
                observed["valid_batch"] = button.isEnabled()
                button.click()

                table.setCurrentCell(0, 0)
                observed["applied_short"] = editor.value()

                table.setCurrentCell(1, 0)
                observed["applied_long"] = editor.value()
            finally:
                dialog.reject()

        QTimer.singleShot(0, drive)
        result = frame_options(
            "single", "00:00:01", "png",
            [short, longer], inspected=inspected
        )

        self.assertIsNone(result)
        self.assertAlmostEqual(observed["long_max"], 59.999)
        self.assertAlmostEqual(observed["short_max"], 8.199)
        self.assertFalse(observed["invalid_batch"])
        self.assertEqual(observed["short_value"], 1.0)
        self.assertEqual(observed["retained_long"], 45.0)
        self.assertTrue(observed["valid_batch"])
        self.assertEqual(observed["applied_short"], 5.0)
        self.assertEqual(observed["applied_long"], 5.0)



if __name__ == "__main__":
    unittest.main()
