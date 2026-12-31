"""Shared video inventory and specialized settings regression coverage."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "src/bin"),
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QPushButton,
    QTableWidget,
)

from kim_video_audio import inspect_audio

from kim_video_contactsheet import (
    CONTACT_DEFAULTS,
    ContactPreview,
    VideoContactDesigner,
    contact_probe,
)

from kim_video_dialog import frame_options

from kim_video_frames import (
    build_plan,
    video_naming_preferences,
)

from kim_video_workflow import (
    selected_sources,
    inspect_sources,
)

from kim_video_workflow_ui import sample_video_preview


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "FFmpeg and FFprobe required",
)
class VideoInventoryIntegrationTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

        cls.temporary = tempfile.TemporaryDirectory(
            prefix="kimng-video-inventory-test-"
        )

        cls.addClassCleanup(cls.temporary.cleanup)

        cls.root = Path(cls.temporary.name)
        cls.paths = []

        for index, color in enumerate(("red", "blue")):
            source = cls.root / f"{color}.mp4"

            subprocess.run([
                "ffmpeg", "-hide_banner", "-v", "error",
                "-f", "lavfi",
                "-i", f"color={color}:size=320x240:rate=12",
                "-t", "4",
                "-c:v", "libx264",
                "-threads", "1",
                "-pix_fmt", "yuv420p",
                str(source),
            ], check=True, timeout=30)

            cls.paths.append(str(source))

        cls.sources = selected_sources(cls.paths)

        cls.records = inspect_sources(
            cls.sources, contact_probe
        )

        assert all(
            record.get("info") for record in cls.records
        )

    def pump_until(self, predicate, timeout=30):
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            self.app.processEvents()

            if predicate():
                return

            time.sleep(0.01)

        self.fail("Timed out waiting for preview")

    def test_shared_preview_consumes_both_observation_types(self):
        ordinary = inspect_sources(
            self.sources, inspect_audio
        )

        for records in (ordinary, self.records):
            with patch(
                "kim_video_contactsheet.contact_probe",
                side_effect=AssertionError(
                    "Redundant video inspection"
                ),
            ):
                frames = sample_video_preview(records[0])

                self.assertEqual(len(frames), 6)

                self.assertTrue(all(
                    not image.isNull()
                    for _, image in frames
                ))

    def test_contact_preview_reuses_existing_observation(self):
        dialog = QDialog()
        preview = ContactPreview(dialog)

        config = dict(
            CONTACT_DEFAULTS,
            columns=2,
            rows=2,
        )

        try:
            with patch(
                "kim_video_contactsheet.contact_probe",
                side_effect=AssertionError(
                    "Redundant video inspection"
                ),
            ):
                preview.request(
                    self.paths[0],
                    config,
                    info=self.records[0]["info"],
                )

                self.pump_until(
                    lambda: preview.pixmap is not None
                )

                self.assertEqual(
                    len(preview.cache[2]), 4
                )

                previous_frames = preview.cache[2]

                preview.request(
                    self.paths[0],
                    dict(config, margin=24),
                    info=self.records[0]["info"],
                )

                self.assertIs(
                    preview.cache[2], previous_frames
                )

        finally:
            preview.shutdown()
            dialog.reject()

    def test_individual_frame_timestamp_and_batch_override(self):
        from PySide6.QtWidgets import QDoubleSpinBox

        failures = []

        def exercise():
            dialog = next(
                (
                    widget
                    for widget in self.app.topLevelWidgets()
                    if isinstance(widget, QDialog)
                    and widget.isVisible()
                    and "Extract Video Frame" in widget.windowTitle()
                ),
                None,
            )

            if dialog is None:
                QTimer.singleShot(50, exercise)
                return

            try:
                table = dialog.findChild(QTableWidget)

                editor = dialog.findChild(
                    QDoubleSpinBox, "frameTimestampEditor"
                )
                self.assertIsNotNone(editor)

                frame_buttons = [
                    widget
                    for widget in dialog.findChildren(QPushButton)
                    if widget.accessibleName().startswith(
                        "Select preview frame"
                    )
                ]

                self.assertEqual(len(frame_buttons), 6)

                if not all(
                    button.isEnabled()
                    for button in frame_buttons
                ):
                    QTimer.singleShot(50, exercise)
                    return

                frame_buttons[2].click()
                first = editor.value()

                self.assertNotEqual(first, 1.0)

                table.setCurrentCell(1, 0)

                self.assertEqual(
                    editor.value(), 1.0
                )

                table.setCurrentCell(0, 0)

                self.assertEqual(editor.value(), first)

                editor.setValue(2.0)
                self.assertEqual(editor.value(), 2.0)

                apply_all = next(
                    widget
                    for widget in dialog.findChildren(QPushButton)
                    if widget.text() == "Apply to all"
                )

                self.assertTrue(apply_all.isEnabled())
                apply_all.click()

                table.setCurrentCell(1, 0)

                self.assertEqual(
                    editor.value(), 2.0
                )

                buttons = dialog.findChild(QDialogButtonBox)
                buttons.button(QDialogButtonBox.Ok).click()

            except BaseException as error:
                failures.append(error)
                dialog.reject()

        watchdog = QTimer()
        watchdog.setSingleShot(True)

        def cancel():
            failures.append(
                AssertionError("Frame dialog timed out")
            )

            for widget in self.app.topLevelWidgets():
                if isinstance(widget, QDialog):
                    if widget.isVisible():
                        widget.reject()

        watchdog.timeout.connect(cancel)
        watchdog.start(30000)

        QTimer.singleShot(50, exercise)

        try:
            result = frame_options(
                "single",
                "00:00:01",
                "png",
                self.paths,
                inspected=self.records,
            )
        finally:
            watchdog.stop()

        if failures:
            raise failures[0]

        self.assertIsNotNone(result)

        self.assertEqual(
            result["times"],
            {
                source: "00:00:02.000"
                for source in self.paths
            },
        )

        config = dict(
            result,
            mode="single",
            **video_naming_preferences(),
        )

        destination = self.root / "frame-output"
        destination.mkdir(exist_ok=True)

        entries = build_plan(
            self.records, config, str(destination)
        )

        self.assertTrue(all(
            entry["status"] == "change"
            and entry["sample"] == 2
            for entry in entries
        ))

    def test_designer_inventory_and_composed_preview(self):
        destination = self.root / "contact-output"
        destination.mkdir(exist_ok=True)

        designer = VideoContactDesigner(
            "2x2",
            "png",
            self.paths,
            previous=dict(
                CONTACT_DEFAULTS,
                columns=2,
                rows=2,
                format="png",
            ),
            inspected=self.records,
            destination=str(destination),
            naming=video_naming_preferences(),
        )

        try:
            designer.show()

            table = designer.findChild(QTableWidget)

            self.assertEqual(table.rowCount(), 2)

            self.pump_until(
                lambda: designer.preview_ready
            )

            table.setCurrentCell(1, 0)

            self.pump_until(
                lambda: (
                    designer.preview_ready
                    and designer.preview.cache is not None
                    and designer.preview.cache[0][0]
                    == self.paths[1]
                )
            )

            self.assertEqual(
                designer.preview_source,
                self.paths[1],
            )

            self.assertTrue(
                designer.review_button.isEnabled()
            )

            designer.accept_settings()

            self.assertIsNotNone(
                designer.approved_settings
            )

            self.assertIn(
                self.paths[1],
                designer.approved_observations,
            )

        finally:
            designer.reject()


if __name__ == "__main__":
    unittest.main()
