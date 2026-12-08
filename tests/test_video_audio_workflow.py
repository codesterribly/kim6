"""Audio-specific verification of shared publication boundaries."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT / "src" / "bin"))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from kim_process import ProcessCancelled

from kim_video_workflow import (
    selected_sources,
    inspect_sources,
    execute_reviewed_entry,
)

import kim_video_audio as audio
import kim_video_process


@unittest.skipUnless(
    shutil.which("ffmpeg")
    and shutil.which("ffprobe"),
    "FFmpeg and FFprobe required",
)
class VideoAudioWorkflowTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = (
            QApplication.instance()
            or QApplication([])
        )

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(
            prefix="kimng-audio-test-"
        )

        self.addCleanup(self.temporary.cleanup)

        self.root = Path(self.temporary.name)

        self.source = self.root / "source.mp4"

        self.destination = self.root / "destination"
        self.destination.mkdir()

        subprocess.run([
            "ffmpeg", "-hide_banner", "-v", "error",
            "-f", "lavfi",
            "-i", "testsrc2=size=96x64:rate=10",
            "-f", "lavfi",
            "-i", "sine=frequency=440:sample_rate=48000",
            "-t", "1.2",
            "-c:v", "libx264",
            "-threads", "1",
            "-c:a", "aac",
            str(self.source),
        ], check=True, timeout=30)

        self.inspected = inspect_sources(
            selected_sources([self.source]),
            audio.inspect_audio,
        )

        self.assertIn("info", self.inspected[0])

    def plan(self, mode):
        config = {
            "mode": mode,
            "format": "mp3",
            "naming": {
                "position": "suffix",
                "extract": "audio",
                "mute": "muted",
            },
        }

        entry = audio.build_audio_plan(
            self.inspected,
            config,
            str(self.destination),
        )[0]

        self.assertEqual(
            entry["status"], "change", entry
        )

        return config, entry

    def test_late_audio_collision_preserves_exact_target(self):
        for mode in ("extract", "mute"):
            with self.subTest(mode=mode):
                config, entry = self.plan(mode)

                target = Path(entry["target"])
                original = kim_video_process.protected_video_command
                stages = []

                def compete(*args, **kwargs):
                    result = original(*args, **kwargs)

                    self.assertEqual(
                        result.returncode, 0
                    )

                    stage = Path(args[1][-1])

                    self.assertTrue(stage.is_file())
                    stages.append(stage)

                    with target.open("xb") as stream:
                        stream.write(b"competing output")

                    return result

                with patch.object(
                    kim_video_process,
                    "protected_video_command",
                    side_effect=compete,
                ):
                    with self.assertRaises(
                        (OSError, ValueError)
                    ):
                        execute_reviewed_entry(
                            entry,
                            config,
                            lambda: False,
                            lambda _: None,
                            audio.render_audio,
                        )

                self.assertEqual(len(stages), 1)
                self.assertFalse(stages[0].exists())

                self.assertEqual(
                    target.read_bytes(),
                    b"competing output",
                )

                target.unlink()

                self.assertEqual(
                    list(self.destination.iterdir()),
                    [],
                )

    def test_cancel_during_output_inspection_prevents_publication(self):
        for mode in ("extract", "mute"):
            with self.subTest(mode=mode):
                config, entry = self.plan(mode)

                cancelled = False
                original = audio.probe_media
                inspected = []

                def cancel_probe(path, **kwargs):
                    nonlocal cancelled

                    result = original(path, **kwargs)

                    if not kwargs.get("source", True):
                        self.assertTrue(
                            Path(path).is_file()
                        )

                        inspected.append(Path(path))
                        cancelled = True

                    return result

                with patch.object(
                    audio,
                    "probe_media",
                    side_effect=cancel_probe,
                ):
                    with self.assertRaises(ProcessCancelled):
                        execute_reviewed_entry(
                            entry,
                            config,
                            lambda: cancelled,
                            lambda _: None,
                            audio.render_audio,
                        )

                self.assertEqual(len(inspected), 1)

                self.assertFalse(
                    inspected[0].exists()
                )

                self.assertFalse(
                    Path(entry["target"]).exists()
                )

                self.assertEqual(
                    list(self.destination.iterdir()),
                    [],
                )


if __name__ == "__main__":
    unittest.main()
