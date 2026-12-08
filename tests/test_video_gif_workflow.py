"""Reviewed GIF publication and resource-limit regression coverage."""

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

from kim_composition import gif_loop_iterations
from kim_process import ProcessCancelled, open_inspection_fd
from kim_video_contactsheet import contact_probe

from kim_video_workflow import (
    selected_sources,
    inspect_sources,
    execute_reviewed_entry,
)

import kim_video_gif as gif
import kim_video_process


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "FFmpeg and FFprobe required",
)
class VideoGifWorkflowTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(
            prefix="kimng-video-gif-test-"
        )

        self.addCleanup(self.temporary.cleanup)

        self.root = Path(self.temporary.name)
        self.source = self.root / "Source.mp4"

        self.destination = self.root / "destination"
        self.destination.mkdir()

        subprocess.run([
            "ffmpeg", "-hide_banner", "-v", "error",
            "-f", "lavfi",
            "-i", "testsrc2=size=96x64:rate=24",
            "-t", "2",
            "-c:v", "libx264",
            "-threads", "1",
            str(self.source),
        ], check=True, timeout=30)

        now = time.time_ns()

        os.utime(
            self.source,
            ns=(now - 172800 * 10**9, now),
        )

        self.before = self.signature()

        self.sources = inspect_sources(
            selected_sources([self.source]),
            contact_probe,
        )

        self.assertIn("info", self.sources[0])

        self.config = dict(
            gif.GIF_DEFAULTS,
            start="00:00:00",
            duration="0.6",
            naming={
                "position": "suffix",
                "affix": "animated",
            },
        )

    def signature(self):
        with os.fdopen(
            open_inspection_fd(self.source), "rb"
        ) as stream:
            info = os.fstat(stream.fileno())

            return (
                hashlib.file_digest(
                    stream, "sha256"
                ).hexdigest(),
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

    def plan(self):
        return gif.build_gif_plan(
            self.sources,
            self.config,
            str(self.destination),
        )[0]

    def execute(self, entry, cancelled=lambda: False):
        execute_reviewed_entry(
            entry,
            self.config,
            cancelled,
            lambda _: None,
            gif.render_gif,
        )

    def test_loop_modes_and_exact_custom_publication(self):
        for loop, count in (
            ("infinite", 0),
            ("once", 1),
        ):
            with self.subTest(loop=loop):
                self.config["loop"] = loop

                name = f"Custom {loop}.gif"

                self.config["filenames"] = {
                    str(self.source): name
                }

                entry = self.plan()

                self.assertEqual(
                    entry["status"], "change", entry
                )

                self.execute(entry)

                target = self.destination / name

                self.assertTrue(target.is_file())

                self.assertEqual(
                    gif_loop_iterations(target, 6),
                    count,
                )

                self.assertEqual(
                    self.signature(), self.before
                )

    def test_real_pixel_frame_limit(self):
        record = dict(self.sources[0])

        record["info"] = dict(
            record["info"],
            duration=20.0,
            display_width=480,
            display_height=1920,
        )

        self.sources = [record]

        self.config.update(
            duration="15",
            fps="24",
            width="800",
        )

        entry = self.plan()

        self.assertEqual(entry["status"], "error")
        self.assertIn("pixel-frame", entry["detail"])
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_late_collision_after_encoding(self):
        entry = self.plan()

        self.assertEqual(entry["status"], "change", entry)

        target = Path(entry["target"])
        original = kim_video_process.protected_video_command

        stages = []

        def compete(*args, **kwargs):
            result = original(*args, **kwargs)

            self.assertEqual(result.returncode, 0)

            stage = Path(args[1][-1])

            self.assertTrue(stage.is_file())

            stages.append(stage)

            with target.open("xb") as stream:
                stream.write(b"Competing output")

            return result

        with patch.object(
            kim_video_process,
            "protected_video_command",
            side_effect=compete,
        ):
            with self.assertRaises((OSError, ValueError)):
                self.execute(entry)

        self.assertEqual(len(stages), 1)
        self.assertFalse(stages[0].exists())
        self.assertEqual(target.read_bytes(), b"Competing output")
        self.assertEqual(list(self.destination.iterdir()), [target])
        self.assertEqual(self.signature(), self.before)

    def test_cancellation_after_encoding(self):
        entry = self.plan()

        original = kim_video_process.protected_video_command
        cancelled = False

        def cancel(*args, **kwargs):
            nonlocal cancelled

            result = original(*args, **kwargs)

            self.assertEqual(result.returncode, 0)
            self.assertTrue(Path(args[1][-1]).is_file())

            cancelled = True

            return result

        with patch.object(
            kim_video_process,
            "protected_video_command",
            side_effect=cancel,
        ):
            with self.assertRaises(ProcessCancelled):
                self.execute(entry, lambda: cancelled)

        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertEqual(self.signature(), self.before)


if __name__ == "__main__":
    unittest.main()
