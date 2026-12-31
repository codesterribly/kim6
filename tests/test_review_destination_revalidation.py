"""Regression tests for unchanged-destination revalidation (REVIEW-01)."""

import inspect
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_BIN = Path(__file__).resolve().parents[1] / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))


class ReviewDestinationRevalidationTests(unittest.TestCase):
    def test_pdf_extract_clears_signature_and_replans_on_unchanged_submit(self):
        from kim_pdf_extract import ExtractDialog

        fake = types.SimpleNamespace(
            stack=MagicMock(currentIndex=MagicMock(return_value=1)),
            signature=("orig", "/tmp/out"),
            plan=[("entry",)],
            primary=MagicMock(),
            settings_destination_controls=MagicMock(),
            populate_review=MagicMock(),
        )

        ExtractDialog.invalidate_review_destination(fake)
        self.assertIsNone(fake.signature)
        fake.primary.setEnabled.assert_called_with(False)

        fake.signature = ("orig", "/tmp/out")
        self.assertIsNone(ExtractDialog.restore_review_destination(fake))
        self.assertEqual(fake.populate_review.call_count, 1)
        self.assertNotIn(
            (True,),
            [call.args for call in fake.primary.setEnabled.call_args_list],
        )

        self.assertIsNone(
            ExtractDialog.submit_review_destination(fake, "/tmp/out")
        )
        self.assertEqual(fake.populate_review.call_count, 2)
        fake.settings_destination_controls.set_current.assert_called_with(
            "/tmp/out"
        )

    def test_convert_restore_destination_delegates_to_replan(self):
        import kim_preview_ui

        source = inspect.getsource(kim_preview_ui)
        block = source.split("def restore_convert_destination", 1)[1].split(
            "def apply_convert_destination", 1
        )[0]
        self.assertIn("self.apply_convert_destination(", block)
        self.assertNotIn("self.refresh_approval()", block)

    def test_frame_review_blocks_late_collision_and_replans_on_revalidate_false(self):
        import tempfile
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QPushButton
        from kim_review_ui import DestinationControls
        from kim_video_dialog import frame_review

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / "out"
            other = root / "other"
            dest.mkdir()
            other.mkdir()
            video = root / "clip.mp4"
            video.write_bytes(b"")
            target = dest / "clip.png"
            records = [(
                str(video), "00:00:01.000", "320 × 180", "png",
                str(target), "Ready", "Ready to extract", "single",
            )]

            # Case 1: Late collision blocks Apply on unchanged submit.
            observed = {}

            def drive_collision():
                dialog = next(
                    w for w in app.topLevelWidgets() if w.isVisible()
                )
                controls = dialog.findChild(DestinationControls)
                apply_btn = next(
                    b for b in dialog.findChildren(QPushButton)
                    if "Apply" in b.text()
                )
                controls.entry.setText(str(other))
                controls.edited.emit()
                self.assertFalse(apply_btn.isEnabled())
                target.write_bytes(b"collision")
                controls.entry.setText(str(dest))
                controls.submitted.emit(str(dest))
                observed["enabled"] = apply_btn.isEnabled()
                observed["feedback"] = controls.feedback.text()
                dialog.reject()

            QTimer.singleShot(0, drive_collision)
            self.assertIsNone(frame_review(records, str(dest)))
            self.assertFalse(observed["enabled"])
            self.assertIn("already exists", observed["feedback"])

            # Case 2: Caller revalidate returning False requests replan.
            target.unlink()

            def drive_replan():
                dialog = next(
                    w for w in app.topLevelWidgets() if w.isVisible()
                )
                try:
                    controls = dialog.findChild(DestinationControls)
                    controls.entry.setText(str(other))
                    controls.edited.emit()
                    controls.entry.setText(str(dest))
                    controls.submitted.emit(str(dest))
                finally:
                    if dialog.isVisible():
                        dialog.reject()

            QTimer.singleShot(0, drive_replan)
            outcome = frame_review(
                records, str(dest), revalidate=lambda: False
            )
            self.assertEqual(outcome, ("destination", str(dest)))

    def test_video_review_unchanged_submit_replans_when_plan_changes(self):
        import tempfile
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from kim_review_ui import DestinationControls
        from kim_video_workflow_ui import video_review

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / "out"
            other = root / "other"
            dest.mkdir()
            other.mkdir()
            video = root / "video.mp4"
            video.write_bytes(b"")
            entries = [{
                "source": str(video),
                "target": str(dest / "video.mp4"),
                "status": "change",
                "detail": "Ready",
            }]
            calls = []

            def changed_plan(*_args):
                calls.append(True)
                return [{
                    "source": str(video),
                    "target": str(dest / "video_2.mp4"),
                    "status": "change",
                    "detail": "Renamed after collision",
                }]

            def drive():
                dialog = next(
                    w for w in app.topLevelWidgets() if w.isVisible()
                )
                try:
                    controls = dialog.findChild(DestinationControls)
                    controls.entry.setText(str(other))
                    controls.edited.emit()
                    controls.entry.setText(str(dest))
                    controls.submitted.emit(str(dest))
                finally:
                    if dialog.isVisible():
                        dialog.reject()

            QTimer.singleShot(0, drive)
            result = video_review(
                entries, {}, str(dest), entries,
                action_name="Test",
                columns=("Source",),
                widths=(200,),
                describe=lambda entry, config: ("video.mp4",),
                plan=changed_plan,
            )
            self.assertTrue(calls)
            self.assertEqual(result, ("destination", str(dest)))

    def test_crop_restore_destination_always_rechecks(self):
        from kim_crop_standalone import CropReview

        fake = types.SimpleNamespace(
            worker=None,
            closing=False,
            review_rows=["r1"],
            files=["f1"],
            ready_indices=(0,),
            recheck=MagicMock(),
            refresh_destination=MagicMock(),
            apply_button=MagicMock(),
        )
        self.assertIsNone(CropReview.restore_destination(fake))
        fake.recheck.assert_called_once()
        fake.apply_button.setEnabled.assert_not_called()

    def test_story_review_cancel_revalidates_and_same_dir_revalidates(self):
        import kim_story_publish

        source = inspect.getsource(kim_story_publish.StoryReviewDialog)
        failed_block = source.split("def _publication_failed", 1)[1].split(
            "def _finish_cancel_if_ready", 1
        )[0]
        self.assertIn("self._validate_destination()", failed_block)
        self.assertNotIn("self.apply_button.setEnabled(True)", failed_block)

        change_block = source.split("def change_review_destination", 1)[1].split(
            "def _render_story_rows", 1
        )[0]
        self.assertIn("self._validate_destination()", change_block)

        dates_source = inspect.getsource(
            __import__("kim_dates_unified").SetDatesDialog
        )
        self.assertIn("self.destination_lifecycle.submitted(directory)", dates_source)


if __name__ == "__main__":
    unittest.main()
