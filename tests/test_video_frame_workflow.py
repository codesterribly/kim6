"""Regression coverage for protected, reviewed video frame derivatives."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "bin"))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from kim_process import (
    ProcessCancelled,
    inspection_context,
    open_inspection_fd,
)
from kim_video_contactsheet import (
    CONTACT_DEFAULTS,
    contact_probe,
)
from kim_video_frames import (
    build_plan,
    filename_seed,
    render_frame,
    video_naming_preferences,
)
from kim_video_workflow import (
    execute_reviewed_entry,
    inspect_sources,
    selected_sources,
)
from kim_destination import preferred_destination_from_settings


def source_signature(path):
    """Inspect content without changing access timestamps."""
    with os.fdopen(open_inspection_fd(path), "rb") as stream:
        info = os.fstat(stream.fileno())
        return (
            hashlib.file_digest(stream, "sha256").hexdigest(),
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_atime_ns,
            info.st_mtime_ns,
            info.st_ctime_ns,
            info.st_mode,
            info.st_uid,
            info.st_gid,
        )


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "FFmpeg and FFprobe are required",
)
class VideoFrameWorkflowTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

        cls.fixture_directory = tempfile.TemporaryDirectory(
            prefix="kimng-video-frame-fixtures-"
        )

        cls.addClassCleanup(cls.fixture_directory.cleanup)

        cls.fixtures = Path(cls.fixture_directory.name)
        cls.original = cls.fixtures / "original.mp4"

        subprocess.run([
            "ffmpeg", "-hide_banner", "-v", "error",
            "-f", "lavfi",
            "-i", "testsrc2=size=320x240:rate=12",
            "-t", "4",
            "-c:v", "libx264",
            "-threads", "1",
            "-pix_fmt", "yuv420p",
            str(cls.original),
        ], check=True, timeout=30)

        cls.rotated = cls.fixtures / "rotated.mp4"

        subprocess.run([
            "ffmpeg", "-hide_banner", "-v", "error",
            "-display_rotation:v:0", "90",
            "-i", str(cls.original),
            "-c", "copy",
            str(cls.rotated),
        ], check=True, timeout=30)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(
            prefix="kimng-video-frame-test-"
        )

        self.addCleanup(self.temporary.cleanup)

        self.root = Path(self.temporary.name)

        self.destination = self.root / "destination"
        self.destination.mkdir()

        self.source = self.root / "Test video.mp4"

        shutil.copyfile(self.original, self.source)

        now = time.time_ns()

        # Deliberately stale atime on a disposable fixture.
        # Never restore timestamps after inspection.
        os.utime(
            self.source,
            ns=(now - 172800 * 10**9, now),
        )

        self.before = source_signature(self.source)

        self.inspected = inspect_sources(selected_sources([self.source]), contact_probe)

        self.assertIn("info", self.inspected[0])

    def config(self, mode="single", fmt="png"):
        config = dict(CONTACT_DEFAULTS)

        config.update(
            mode=mode,
            format=fmt,
            at="00:00:01.500",
            times={},
            columns=3,
            rows=3,
            width=320,
            height=240,
        )

        return config

    def plan(self, config, destination=None):
        if destination is None:
            destination = self.destination

        entries = build_plan(
            self.inspected,
            config,
            str(destination),
        )

        self.assertEqual(
            entries[0]["status"],
            "change",
            entries[0],
        )

        return entries[0]

    def execute(self, entry, config):
        execute_reviewed_entry(
            entry,
            config,
            lambda: False,
            lambda _: None, render_frame)

    def assertSourcePreserved(self):
        self.assertEqual(
            source_signature(self.source),
            self.before,
        )

    def test_all_frame_modes_preserve_source_and_publish(self):
        for mode in ("single", "thumbnail", "contact"):
            for fmt in ("png", "jpg"):
                with self.subTest(mode=mode, format=fmt):
                    config = self.config(mode, fmt)
                    entry = self.plan(config)

                    self.execute(entry, config)

                    self.assertTrue(
                        Path(entry["target"]).is_file()
                    )

                    self.assertSourcePreserved()

        self.assertEqual(
            len(list(self.destination.iterdir())),
            6,
        )

    def test_invalid_video_is_blocked_without_excluding_valid_video(self):
        invalid = self.root / "invalid.mp4"
        invalid.write_bytes(b"Not a video")

        inspected = inspect_sources(selected_sources([self.source, invalid]), contact_probe)

        entries = build_plan(
            inspected,
            self.config(),
            str(self.destination),
        )

        self.assertEqual(
            [entry["status"] for entry in entries],
            ["change", "error"],
        )

        self.execute(entries[0], self.config())

        self.assertTrue(
            Path(entries[0]["target"]).is_file()
        )

        self.assertSourcePreserved()

    def test_custom_filename_published_exactly(self):
        config = self.config("contact", "jpg")

        config["filenames"] = {
            str(self.source): "Custom contact sheet.jpg"
        }

        entry = self.plan(config)

        self.assertEqual(
            Path(entry["target"]).name,
            "Custom contact sheet.jpg",
        )

        self.execute(entry, config)

        self.assertTrue(
            (self.destination / "Custom contact sheet.jpg").is_file()
        )

        repeated = build_plan(
            self.inspected,
            config,
            str(self.destination),
        )

        self.assertEqual(repeated[0]["status"], "error")

        self.assertSourcePreserved()

    def test_late_collision_never_renames_or_overwrites(self):
        config = self.config()

        entry = self.plan(config)
        target = Path(entry["target"])

        target.write_bytes(b"Existing output")

        with self.assertRaises((ValueError, OSError)):
            self.execute(entry, config)

        self.assertEqual(
            target.read_bytes(),
            b"Existing output",
        )

        self.assertEqual(
            list(self.destination.iterdir()),
            [target],
        )

        self.assertSourcePreserved()

    def test_new_review_can_allocate_numbered_filename(self):
        config = self.config()

        first = self.plan(config)

        Path(first["target"]).write_bytes(b"Existing output")

        second = self.plan(config)

        self.assertNotEqual(
            first["target"],
            second["target"],
        )

        self.execute(second, config)

        self.assertTrue(
            Path(second["target"]).is_file()
        )

        self.assertEqual(
            Path(first["target"]).read_bytes(),
            b"Existing output",
        )

    def test_destination_alias_is_preserved_and_bound(self):
        alias = self.root / "logical destination"

        alias.symlink_to(
            self.destination,
            target_is_directory=True,
        )

        config = self.config()
        entry = self.plan(config, alias)

        self.assertEqual(
            Path(entry["target"]).parent,
            alias,
        )

        alternate = self.root / "alternate"
        alternate.mkdir()

        alias.unlink()
        alias.symlink_to(
            alternate,
            target_is_directory=True,
        )

        with self.assertRaises((ValueError, OSError)):
            self.execute(entry, config)

        self.assertEqual(list(alternate.iterdir()), [])
        self.assertEqual(list(self.destination.iterdir()), [])

        self.assertSourcePreserved()

    def test_inherited_cancellation_is_not_masked(self):
        with inspection_context(cancelled=lambda: True):
            with self.assertRaises(ProcessCancelled):
                contact_probe(self.source)

        sources = selected_sources([self.source])

        with inspection_context(cancelled=lambda: True):
            with self.assertRaises(ProcessCancelled):
                inspect_sources(sources, contact_probe)

        self.assertSourcePreserved()

    def test_cancelled_execution_publishes_nothing(self):
        config = self.config("contact")
        entry = self.plan(config)

        with self.assertRaises(ProcessCancelled):
            execute_reviewed_entry(
                entry,
                config,
                lambda: True,
                lambda _: None, render_frame)

        self.assertEqual(
            list(self.destination.iterdir()),
            [],
        )

        self.assertSourcePreserved()

    def test_rotated_frame_matches_reviewed_dimensions(self):
        source = self.root / "rotated.mp4"

        shutil.copyfile(self.rotated, source)

        before = source_signature(source)

        inspected = inspect_sources(selected_sources([source]), contact_probe)

        config = self.config("thumbnail")

        entries = build_plan(
            inspected,
            config,
            str(self.destination),
        )

        entry = entries[0]

        self.assertEqual(entry["status"], "change", entry)
        self.assertEqual(entry["size"], "240x320")

        self.execute(entry, config)

        self.assertTrue(
            Path(entry["target"]).is_file()
        )

        self.assertEqual(
            source_signature(source),
            before,
        )

    def test_naming_and_timestamp_placement_are_independent(self):
        config = self.config("contact")

        config["position"] = "below"
        config["naming_position"] = "prefix"

        entry = self.plan(config)

        self.assertEqual(
            Path(entry["target"]).name,
            "contact-sheet_Test video.png",
        )

    def test_settings_and_environment_naming_preferences(self):
        config_home = self.root / "config"

        settings = config_home / "kimng" / "settings.conf"

        settings.parent.mkdir(parents=True)

        settings.write_text(
            "KIM_NAME_AFFIX_POSITION=prefix\n"
            "KIM_AFFIX_FRAME=still\n"
            "KIM_AFFIX_THUMBNAIL=thumb\n"
            "KIM_DESTINATION_MODE=preferred\n"
            f"KIM_DESTINATION_FOLDER={self.destination}\n"
        )

        with patch.dict(
            os.environ,
            {"XDG_CONFIG_HOME": str(config_home)},
            clear=True,
        ):
            preferences = video_naming_preferences()

            self.assertEqual(
                preferences["naming_position"],
                "prefix",
            )

            self.assertEqual(
                preferences["affixes"]["frame"],
                "still",
            )

            self.assertEqual(
                preferences["affixes"]["thumbnail"],
                "thumb",
            )

            self.assertEqual(
                filename_seed(
                    self.source,
                    "thumbnail",
                    "png",
                    "",
                    preferences["naming_position"],
                    preferences["affixes"],
                ),
                "thumb_Test video.png",
            )

            self.assertEqual(
                preferred_destination_from_settings(
                    validate=False
                ),
                str(self.destination),
            )

            with patch.dict(
                os.environ,
                {
                    "KIM_NAME_AFFIX_POSITION": "suffix",
                    "KIM_AFFIX_THUMBNAIL": "override",
                },
            ):
                overridden = video_naming_preferences()

                self.assertEqual(
                    overridden["naming_position"],
                    "suffix",
                )

                self.assertEqual(
                    overridden["affixes"]["thumbnail"],
                    "override",
                )


    def test_contact_sheet_renders_source_and_timestamp_labels(self):
        from PySide6.QtGui import QPainter, QImage, QColor
        import kim_video_contactsheet as renderer

        config = self.config("contact")
        info = self.inspected[0]["info"]

        frames = []

        for timestamp in (0.1, 0.5, 1.0):
            image = QImage(
                320, 240, QImage.Format_RGB32
            )
            image.fill(QColor("#224466"))
            frames.append((timestamp, image))

        frames *= 3

        labels = []

        class RecordingPainter:
            def __init__(self, canvas):
                self.painter = QPainter(canvas)

            def __getattr__(self, name):
                return getattr(self.painter, name)

            def drawText(self, rect, flags, value):
                labels.append(str(value))
                return self.painter.drawText(
                    rect, flags, value
                )

        with patch.object(
            renderer, "QPainter", RecordingPainter
        ):
            RecordingPainter.Antialiasing = (
                QPainter.Antialiasing
            )
            RecordingPainter.SmoothPixmapTransform = (
                QPainter.SmoothPixmapTransform
            )

            labeled = renderer.contact_compose(
                config, info, frames
            )

        self.assertFalse(labeled.isNull())

        self.assertIn(self.source.name, labels)

        for timestamp in (0.1, 0.5, 1.0):
            self.assertIn(
                renderer.contact_time_label(timestamp),
                labels,
            )

        # Verify that enabling the labels actually changes
        # the rendered artifact, not merely recorded calls.

        unlabelled_config = dict(
            config, header=False,
            technical=False, timestamps=False
        )

        unlabelled = renderer.contact_compose(
            unlabelled_config, info, frames
        )

        self.assertFalse(unlabelled.isNull())
        self.assertNotEqual(labeled, unlabelled)
        self.assertGreater(
            labeled.height(), unlabelled.height()
        )

        self.assertSourcePreserved()

    def test_cancellation_after_encoding_prevents_publication(self):
        import kim_video_frames as workflow

        config = self.config("thumbnail")
        entry = self.plan(config)

        original = workflow.protected_video_command
        cancelled = False
        encoded = []

        def cancel_after_encode(*args, **kwargs):
            nonlocal cancelled

            result = original(*args, **kwargs)

            self.assertEqual(result.returncode, 0)

            output = Path(args[1][-1])

            self.assertTrue(output.is_file())
            self.assertGreater(output.stat().st_size, 0)

            encoded.append(output)
            cancelled = True

            return result

        with patch.object(
            workflow,
            "protected_video_command",
            side_effect=cancel_after_encode,
        ):
            with self.assertRaises(ProcessCancelled):
                execute_reviewed_entry(
                    entry, config,
                    lambda: cancelled,
                    lambda _: None, render_frame)

        self.assertEqual(len(encoded), 1)
        self.assertFalse(encoded[0].exists())
        self.assertEqual(
            list(self.destination.iterdir()), []
        )

        self.assertSourcePreserved()

    def test_owned_producer_and_child_are_stopped_on_cancellation(self):
        import kim_video_frames as workflow

        config = self.config("thumbnail")
        entry = self.plan(config)

        producer = self.root / "producer.py"
        ready = self.root / "producer-ready.txt"

        producer.write_text(
            "import os, signal, subprocess, sys, time\n"
            "from pathlib import Path\n"
            "child = subprocess.Popen([sys.executable, "
            "'-c', 'import time; time.sleep(60)'])\n"
            "def stop(*_):\n"
            "    child.terminate()\n"
            "    child.wait(timeout=2)\n"
            "    raise SystemExit(143)\n"
            "signal.signal(signal.SIGTERM, stop)\n"
            "Path(sys.argv[1]).write_text("
            "f'{os.getpid()} {child.pid}')\n"
            "while True: time.sleep(0.1)\n"
        )

        original = workflow.protected_video_command
        started = time.monotonic()

        def cancelled():
            return ready.is_file()

        def held_producer(source, arguments, **kwargs):
            # Retain the actual protected descriptor transport
            # and owned-process runner. Replace only the encoder
            # executable with an owned synthetic test producer.
            command = [
                sys.executable, str(producer), str(ready),
                "-i", str(source),
            ]

            kwargs["timeout"] = 8

            return original(source, command, **kwargs)

        with patch.object(
            workflow,
            "protected_video_command",
            side_effect=held_producer,
        ):
            with self.assertRaises(ProcessCancelled):
                execute_reviewed_entry(
                    entry, config, cancelled,
                    lambda _: None, render_frame)

        self.assertTrue(ready.is_file())
        self.assertLess(time.monotonic() - started, 8)

        pids = [
            int(value)
            for value in ready.read_text().split()
        ]

        self.assertEqual(len(pids), 2)

        for pid in pids:
            self.assertFalse(
                Path(f"/proc/{pid}").exists(),
                f"Owned process survived cancellation: {pid}",
            )

        self.assertEqual(
            list(self.destination.iterdir()), []
        )

        self.assertSourcePreserved()

    def test_collision_after_encoding_preserves_contender(self):
        import kim_video_frames as workflow

        config = self.config("thumbnail")
        entry = self.plan(config)

        target = Path(entry["target"])
        contender = b"Created after successful encoding"

        original = workflow.protected_video_command
        encoded = []

        def create_collision(*args, **kwargs):
            result = original(*args, **kwargs)

            self.assertEqual(result.returncode, 0)

            output = Path(args[1][-1])

            self.assertTrue(output.is_file())
            self.assertGreater(output.stat().st_size, 0)

            encoded.append(output)

            # Inject a genuine destination collision after
            # the producer has successfully created its stage.
            with target.open("xb") as stream:
                stream.write(contender)

            return result

        with patch.object(
            workflow,
            "protected_video_command",
            side_effect=create_collision,
        ):
            with self.assertRaises((ValueError, OSError)):
                self.execute(entry, config)

        self.assertEqual(len(encoded), 1)
        self.assertFalse(encoded[0].exists())

        self.assertEqual(
            target.read_bytes(), contender
        )

        self.assertEqual(
            list(self.destination.iterdir()), [target]
        )

        self.assertSourcePreserved()


if __name__ == "__main__":
    unittest.main()
