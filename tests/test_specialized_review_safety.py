"""REVIEW-01 publication safety qualification for Video Frames, Video Conversion, and Story."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_BIN = Path(__file__).resolve().parents[1] / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))

from PIL import Image
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from kim_story_publication import (
    StoryElement,
    identity as story_identity,
    make_document,
    prepare_publication,
    publish_prepared,
    publish_prepared_zip,
)
from kim_video_convert import build_conversion_plan, encoder_capabilities, resolve_settings
from kim_video_frames import build_plan as build_frame_plan, render_frame
from kim_video_process import contact_probe
from kim_video_workflow import execute_reviewed_entry, inspect_sources, selected_sources
from kim_video_workflow_ui import video_review


def _make_sample_video(path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=160x120:r=10:d=2",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest",
            str(path),
        ],
        check=True,
        timeout=30,
    )


def _make_sample_image(path: Path, color=(40, 120, 200)) -> None:
    Image.new("RGB", (64, 48), color).save(path, format="PNG")


def _stage_entries(directory: Path) -> list[str]:
    if not directory.exists():
        return []
    return [
        p.name for p in directory.iterdir()
        if "kimng-stage" in p.name
    ]


class VideoFramesSafetyQualificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._shared_tmp = tempfile.TemporaryDirectory()
        cls.sample_video = Path(cls._shared_tmp.name) / "sample.mp4"
        _make_sample_video(cls.sample_video)

    @classmethod
    def tearDownClass(cls):
        cls._shared_tmp.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "clip.mp4"
        shutil.copy2(self.sample_video, self.source)
        self.dest = self.root / "out"
        self.dest.mkdir()
        self.existing = self.dest / "keep.txt"
        self.existing.write_text("preserve-me", encoding="utf-8")
        self.config = {"mode": "single", "format": "png", "at": "00:00:01", "times": {}}

    def _plan_entry(self):
        inspected = inspect_sources(selected_sources([str(self.source)]), contact_probe, {})
        entries = build_frame_plan(inspected, self.config, str(self.dest))
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["status"], "change")
        return entries[0]

    def test_source_modification_after_review_blocks_publication(self):
        entry = self._plan_entry()
        with self.source.open("ab") as handle:
            handle.write(b"\x00")
        with self.assertRaisesRegex(ValueError, "changed since inspection"):
            execute_reviewed_entry(entry, self.config, lambda: False, lambda *_: None, render_frame)
        self.assertFalse(Path(entry["target"]).exists())
        self.assertEqual(_stage_entries(self.dest), [])
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "preserve-me")

    def test_source_replacement_after_review_blocks_publication(self):
        entry = self._plan_entry()
        replacement = self.root / "replacement.mp4"
        shutil.copy2(self.source, replacement)
        os.replace(replacement, self.source)
        with self.assertRaisesRegex(ValueError, "changed since inspection"):
            execute_reviewed_entry(entry, self.config, lambda: False, lambda *_: None, render_frame)
        self.assertFalse(Path(entry["target"]).exists())
        self.assertEqual(_stage_entries(self.dest), [])
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "preserve-me")

    def test_destination_disappearance_blocks_publication(self):
        entry = self._plan_entry()
        shutil.rmtree(self.dest)
        with self.assertRaisesRegex(ValueError, "Destination directory is unavailable"):
            execute_reviewed_entry(entry, self.config, lambda: False, lambda *_: None, render_frame)
        self.assertFalse(self.dest.exists())

    @unittest.skipIf(os.geteuid() == 0, "Root bypasses POSIX directory permissions")
    def test_destination_permission_failure_blocks_publication(self):
        entry = self._plan_entry()
        os.chmod(self.dest, 0o500)
        self.addCleanup(lambda: os.chmod(self.dest, 0o700))
        with self.assertRaisesRegex(ValueError, "Destination directory is unavailable"):
            execute_reviewed_entry(entry, self.config, lambda: False, lambda *_: None, render_frame)
        self.assertFalse(Path(entry["target"]).exists())
        self.assertEqual(_stage_entries(self.dest), [])
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "preserve-me")

    def test_failure_after_partial_staging_cleans_stage_and_preserves_dest(self):
        entry = self._plan_entry()

        def partial_fail(_entry, _config, output, _cancelled, _progress):
            Path(output).write_bytes(b"partial-frame-bytes")
            raise RuntimeError("Injected failure after partial staging")

        with self.assertRaisesRegex(RuntimeError, "Injected failure"):
            execute_reviewed_entry(entry, self.config, lambda: False, lambda *_: None, partial_fail)
        self.assertFalse(Path(entry["target"]).exists())
        self.assertEqual(_stage_entries(self.dest), [])
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "preserve-me")


class VideoConversionSafetyQualificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls._shared_tmp = tempfile.TemporaryDirectory()
        cls.sample_video = Path(cls._shared_tmp.name) / "sample.mp4"
        _make_sample_video(cls.sample_video)

    @classmethod
    def tearDownClass(cls):
        cls._shared_tmp.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "clip.mp4"
        shutil.copy2(self.sample_video, self.source)
        self.dest = self.root / "out"
        self.dest.mkdir()
        self.other = self.root / "other"
        self.other.mkdir()
        self.existing = self.dest / "keep.txt"
        self.existing.write_text("preserve-me", encoding="utf-8")
        self.config = {
            "mode": "convert",
            "codec": "libx264",
            "size": "hd720",
            "container": "mp4",
            "crf": "23",
            "av1_quality": None,
            "custom_crf": "30",
            "custom_speed": "7",
            "capabilities": encoder_capabilities(),
            "naming": {"position": "suffix", "affix": "converted"},
        }
        resolve_settings(self.config, self.config["capabilities"])

    def _plan_entry(self):
        from kim_video_audio import inspect_audio
        inspected = inspect_sources(selected_sources([str(self.source)]), inspect_audio, {})
        entries = build_conversion_plan(inspected, self.config, str(self.dest))
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["status"], "change", entries[0])
        return entries[0]

    def test_source_modification_after_review_blocks_conversion(self):
        entry = self._plan_entry()
        with self.source.open("ab") as handle:
            handle.write(b"\x00")
        with self.assertRaisesRegex(ValueError, "changed since inspection"):
            execute_reviewed_entry(entry, self.config, lambda: False, lambda *_: None, lambda *_: None)
        self.assertFalse(Path(entry["target"]).exists())
        self.assertEqual(_stage_entries(self.dest), [])
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "preserve-me")

    def test_source_replacement_after_review_blocks_conversion(self):
        entry = self._plan_entry()
        replacement = self.root / "replacement.mp4"
        shutil.copy2(self.source, replacement)
        os.replace(replacement, self.source)
        with self.assertRaisesRegex(ValueError, "changed since inspection"):
            execute_reviewed_entry(entry, self.config, lambda: False, lambda *_: None, lambda *_: None)
        self.assertFalse(Path(entry["target"]).exists())
        self.assertEqual(_stage_entries(self.dest), [])
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "preserve-me")

    def test_destination_disappearance_blocks_conversion(self):
        entry = self._plan_entry()
        shutil.rmtree(self.dest)
        with self.assertRaisesRegex(ValueError, "Destination directory is unavailable"):
            execute_reviewed_entry(entry, self.config, lambda: False, lambda *_: None, lambda *_: None)
        self.assertFalse(self.dest.exists())

    @unittest.skipIf(os.geteuid() == 0, "Root bypasses POSIX directory permissions")
    def test_destination_permission_failure_blocks_conversion(self):
        entry = self._plan_entry()
        os.chmod(self.dest, 0o500)
        self.addCleanup(lambda: os.chmod(self.dest, 0o700))
        with self.assertRaisesRegex(ValueError, "Destination directory is unavailable"):
            execute_reviewed_entry(entry, self.config, lambda: False, lambda *_: None, lambda *_: None)
        self.assertFalse(Path(entry["target"]).exists())
        self.assertEqual(_stage_entries(self.dest), [])
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "preserve-me")

    def test_video_review_back_cancel_and_apply_contracts(self):
        entry = self._plan_entry()

        def run(action_label):
            errors = []
            clicked = []

            def reject_modal():
                dialog = self.app.activeModalWidget()
                if isinstance(dialog, QDialog):
                    dialog.reject()

            def expired():
                errors.append(
                    AssertionError(
                        f"Timed out driving video review: {action_label}"
                    )
                )
                reject_modal()

            def drive():
                try:
                    dialog = self.app.activeModalWidget()
                    if dialog is None:
                        return

                    self.assertIsInstance(dialog, QDialog)
                    buttons = [
                        button
                        for button in dialog.findChildren(QPushButton)
                        if action_label in button.text()
                        and button.isVisible()
                        and button.isEnabled()
                    ]
                    self.assertEqual(
                        len(buttons), 1,
                        f"Expected one actionable {action_label} button",
                    )
                    driver.stop()
                    clicked.append(action_label)
                    buttons[0].click()
                except Exception as exc:
                    errors.append(exc)
                    driver.stop()
                    reject_modal()

            driver = QTimer()
            driver.setInterval(10)
            driver.timeout.connect(drive)

            watchdog = QTimer()
            watchdog.setSingleShot(True)
            watchdog.timeout.connect(expired)

            driver.start()
            watchdog.start(5000)

            try:
                result = video_review(
                    [entry], dict(self.config), str(self.dest), [entry],
                    action_name="Convert Video",
                    columns=("Source",),
                    widths=(200,),
                    describe=lambda item, _cfg: (
                        Path(item["source"]).name,
                    ),
                    plan=build_conversion_plan,
                )
            finally:
                driver.stop()
                watchdog.stop()

            if errors:
                raise errors[0]

            self.assertEqual(clicked, [action_label])
            return result

        self.assertEqual(run("Back"), ("back", None))
        self.assertIsNone(run("Cancel"))
        self.assertEqual(run("Apply"), ("apply", None))

    def test_late_destination_collision_blocks_conversion_without_overwrite(self):
        entry = self._plan_entry()
        target = Path(entry["target"])
        from kim_process import full_stat_identity
        source_before = full_stat_identity(self.source.stat())
        target.write_bytes(b"late-occupant")

        def fake_render(_entry, _config, output, _cancelled, _progress):
            self.fail("Renderer entered after destination collision")

        with self.assertRaisesRegex(
            ValueError, "Destination changed after preview"
        ):
            execute_reviewed_entry(
                entry, self.config, lambda: False, lambda *_: None, fake_render
            )

        self.assertEqual(target.read_bytes(), b"late-occupant")
        self.assertEqual(
            full_stat_identity(self.source.stat()), source_before
        )
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "preserve-me")
        self.assertEqual(_stage_entries(self.dest), [])

    def test_cancellation_after_staging_cleans_stage_and_preserves_target(self):
        from kim_process import ProcessCancelled

        entry = self._plan_entry()
        target = Path(entry["target"])
        from kim_process import full_stat_identity
        source_before = full_stat_identity(self.source.stat())
        cancelled = {"flag": False}

        def cancel_after_write(_entry, _config, output, _cancelled, _progress):
            Path(output).write_bytes(b"partial-converted-video")
            cancelled["flag"] = True

        with self.assertRaises(ProcessCancelled):
            execute_reviewed_entry(
                entry, self.config, lambda: cancelled["flag"], lambda *_: None, cancel_after_write
            )
        self.assertTrue(cancelled["flag"])
        self.assertFalse(target.exists())
        self.assertEqual(
            full_stat_identity(self.source.stat()), source_before
        )
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "preserve-me")
        self.assertEqual(_stage_entries(self.dest), [])


class StoryPublicationSafetyQualificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.img = self.root / "photo.png"
        _make_sample_image(self.img)
        self.parent = self.root / "out"
        self.parent.mkdir()
        self.existing = self.parent / "keep.txt"
        self.existing.write_text("preserve-me", encoding="utf-8")
        self.workspace = self.root / "stage"
        self.workspace.mkdir()

    def _prepare(self, output_format="folder"):
        doc = make_document(
            "Safety Check",
            "",
            (
                StoryElement(
                    "image", "one", "", "", "",
                    "images/001-one.jpg", str(self.img),
                ),
            ),
            style="editorial",
            hide_filenames=True,
            source_identities={str(self.img): story_identity(str(self.img))},
            output_format=output_format,
        )
        ws = self.workspace / output_format
        ws.mkdir(parents=True, exist_ok=True)
        return prepare_publication(doc, str(ws))

    def test_folder_destination_disappearance_blocks_publication(self):
        prepared = self._prepare("folder")
        target = self.parent / "story"
        parent_st = self.parent.stat()
        shutil.rmtree(self.parent)
        with self.assertRaises(OSError):
            publish_prepared(
                prepared, str(target),
                approved_parent_identity=(parent_st.st_dev, parent_st.st_ino),
            )
        self.assertFalse(target.exists())

    @unittest.skipIf(os.geteuid() == 0, "Root bypasses POSIX directory permissions")
    def test_folder_and_zip_permission_failure_block_publication(self):
        folder_prepared = self._prepare("folder")
        zip_prepared = self._prepare("zip")
        parent_st = self.parent.stat()
        os.chmod(self.parent, 0o500)
        self.addCleanup(lambda: os.chmod(self.parent, 0o700))

        with self.assertRaises(PermissionError):
            publish_prepared(
                folder_prepared, str(self.parent / "story"),
                approved_parent_identity=(parent_st.st_dev, parent_st.st_ino),
            )
        with self.assertRaises(PermissionError):
            publish_prepared_zip(
                zip_prepared, str(self.parent / "story.zip"),
                gallery_name="story",
                approved_parent_identity=(parent_st.st_dev, parent_st.st_ino),
            )
        self.assertEqual(_stage_entries(self.parent), [])
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "preserve-me")

    def test_folder_partial_staging_failure_cleans_stage_and_preserves_dest(self):
        prepared = self._prepare("folder")
        target = self.parent / "story"
        parent_st = self.parent.stat()

        with patch("kim_story_publication._verify_site", side_effect=RuntimeError("Injected verify failure")):
            with self.assertRaisesRegex(RuntimeError, "Injected verify failure"):
                publish_prepared(
                    prepared, str(target),
                    approved_parent_identity=(parent_st.st_dev, parent_st.st_ino),
                )
        self.assertFalse(target.exists())
        self.assertEqual(_stage_entries(self.parent), [])
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "preserve-me")

    def test_zip_partial_staging_failure_cleans_stage_and_preserves_dest(self):
        prepared = self._prepare("zip")
        target = self.parent / "story.zip"
        parent_st = self.parent.stat()

        with patch("kim_story_publication.rename_no_replace", side_effect=RuntimeError("Injected rename failure")):
            with self.assertRaisesRegex(RuntimeError, "Injected rename failure"):
                publish_prepared_zip(
                    prepared, str(target),
                    gallery_name="story",
                    approved_parent_identity=(parent_st.st_dev, parent_st.st_ino),
                )
        self.assertFalse(target.exists())
        self.assertEqual(_stage_entries(self.parent), [])
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "preserve-me")


if __name__ == "__main__":
    unittest.main()
