"""Reviewed conversion and shared protected process safety."""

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

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from kim_process import ProcessCancelled, open_inspection_fd

import kim_video_convert as convert
import kim_video_process as process
import kim_video_workflow as workflow

from kim_video_workflow_ui import video_review


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "FFmpeg and FFprobe required",
)
class ConversionWorkflowTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(
            prefix="kimng-conversion-test-"
        )

        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)
        self.destination = self.root / "destination"
        self.destination.mkdir()

        self.source = self.root / "source.mp4"

        subprocess.run([
            "ffmpeg", "-hide_banner", "-v", "error",
            "-f", "lavfi",
            "-i", "testsrc2=size=96x64:rate=12",
            "-f", "lavfi",
            "-i", "sine=frequency=440:sample_rate=48000",
            "-t", "1.5",
            "-c:v", "libx264",
            "-threads", "1",
            "-c:a", "aac",
            str(self.source),
        ], check=True, timeout=30)

        self.second = self.root / "second.mp4"
        shutil.copyfile(self.source, self.second)

        now = time.time_ns()

        for path in (self.source, self.second):
            os.utime(
                path,
                ns=(now - 172800 * 10**9, now),
            )

        self.before = {
            str(path): self.signature(path)
            for path in (self.source, self.second)
        }

        self.sources = workflow.inspect_sources(
            workflow.selected_sources(
                [self.source, self.second]
            ),
            convert.inspect_audio,
        )

        self.assertTrue(
            all("info" in row for row in self.sources)
        )

        self.config = {
            "mode": "convert",
            "codec": "libx264",
            "size": "hd720",
            "container": "mp4",
            "crf": "23",
            "av1_quality": None,
            "capabilities": convert.encoder_capabilities(),
            "naming": {
                "position": "suffix",
                "affix": "transcoded",
            },
        }

    def signature(self, path):
        with os.fdopen(
            open_inspection_fd(path), "rb"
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

    def assert_preserved(self):
        for path in (self.source, self.second):
            self.assertEqual(
                self.signature(path),
                self.before[str(path)],
            )

    def plans(self):
        result = convert.build_conversion_plan(
            self.sources,
            self.config,
            str(self.destination),
        )

        self.assertTrue(
            all(row["status"] == "change" for row in result),
            result,
        )

        return result

    def execute(self, entry, cancelled=lambda: False):
        return workflow.execute_reviewed_entry(
            entry,
            self.config,
            cancelled,
            lambda _: None,
            convert.render_conversion,
        )

    def test_cancel_review_never_starts_encoder(self):
        entries = self.plans()

        def reject():
            dialog = QApplication.activeModalWidget()

            if isinstance(dialog, QDialog):
                dialog.reject()

        with patch.object(
            convert, "render_conversion"
        ) as render:
            QTimer.singleShot(0, reject)

            result = video_review(
                entries,
                self.config,
                str(self.destination),
                self.sources,
                action_name=convert.ACTION_NAME,
                columns=convert.CONVERSION_COLUMNS,
                widths=convert.CONVERSION_WIDTHS,
                describe=convert.conversion_review_values,
                plan=convert.build_conversion_plan,
            )

            self.assertIsNone(result)
            render.assert_not_called()

        self.assertEqual(list(self.destination.iterdir()), [])
        self.assert_preserved()

    def test_cancel_before_encoding(self):
        entry = self.plans()[0]

        with patch.object(
            process, "protected_video_command"
        ) as encoder:
            with self.assertRaises(ProcessCancelled):
                self.execute(entry, lambda: True)

            encoder.assert_not_called()

        self.assertEqual(list(self.destination.iterdir()), [])
        self.assert_preserved()

    def test_cancel_after_successful_encoding(self):
        entry = self.plans()[0]

        original = process.protected_video_command
        cancelled = False
        encoded = []

        def cancel(*args, **kwargs):
            nonlocal cancelled

            result = original(*args, **kwargs)

            self.assertEqual(result.returncode, 0)

            stage = Path(args[1][-1])

            self.assertTrue(stage.is_file())
            encoded.append(stage)

            cancelled = True

            return result

        with patch.object(
            process,
            "protected_video_command",
            side_effect=cancel,
        ):
            with self.assertRaises(ProcessCancelled):
                self.execute(entry, lambda: cancelled)

        self.assertEqual(len(encoded), 1)
        self.assertFalse(encoded[0].exists())
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assert_preserved()

    def test_publication_failure_cleans_validated_stage(self):
        entry = self.plans()[0]
        observed = []

        def refuse(plan, stage, **kwargs):
            stage = Path(stage)

            self.assertTrue(stage.is_file())
            self.assertGreater(stage.stat().st_size, 0)

            observed.append(stage)

            raise OSError("Injected publication failure")

        with patch.object(
            workflow,
            "publish_reviewed_derivative",
            side_effect=refuse,
        ):
            with self.assertRaises(OSError):
                self.execute(entry)

        self.assertEqual(len(observed), 1)
        self.assertFalse(observed[0].exists())
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assert_preserved()

    def test_late_collision_after_encoding(self):
        entry = self.plans()[0]

        target = Path(entry["target"])
        original = process.protected_video_command

        def compete(*args, **kwargs):
            result = original(*args, **kwargs)

            self.assertEqual(result.returncode, 0)

            stage = Path(args[1][-1])

            self.assertTrue(stage.is_file())

            with target.open("xb") as stream:
                stream.write(b"Competing destination")

            return result

        with patch.object(
            process,
            "protected_video_command",
            side_effect=compete,
        ):
            with self.assertRaises((ValueError, OSError)):
                self.execute(entry)

        self.assertEqual(
            target.read_bytes(),
            b"Competing destination",
        )

        self.assertEqual(
            list(self.destination.iterdir()),
            [target],
        )

        self.assert_preserved()

    def test_completed_item_survives_later_cancellation(self):
        first, second = self.plans()

        self.execute(first)

        target = Path(first["target"])

        self.assertTrue(target.is_file())

        previous = target.read_bytes()

        with self.assertRaises(ProcessCancelled):
            self.execute(second, lambda: True)

        self.assertEqual(target.read_bytes(), previous)
        self.assertFalse(Path(second["target"]).exists())
        self.assertEqual(list(self.destination.iterdir()), [target])
        self.assert_preserved()

    def test_active_encoder_and_child_cancelled(self):
        entry = self.plans()[0]

        script = self.root / "producer.py"
        ready = self.root / "ready"

        script.write_text(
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

        compile(script.read_text(), str(script), "exec")

        original = process.protected_video_command

        def held(source, arguments, **kwargs):
            kwargs["timeout"] = 10

            return original(
                source,
                [
                    sys.executable,
                    str(script),
                    str(ready),
                    "-i",
                    str(source),
                ],
                **kwargs,
            )

        with patch.object(
            process,
            "protected_video_command",
            side_effect=held,
        ):
            with self.assertRaises(ProcessCancelled):
                self.execute(entry, ready.is_file)

        self.assertTrue(ready.is_file())

        pids = [
            int(value)
            for value in ready.read_text().split()
        ]

        self.assertEqual(len(pids), 2)

        for pid in pids:
            self.assertFalse(
                Path(f"/proc/{pid}").exists()
            )

        self.assertEqual(list(self.destination.iterdir()), [])
        self.assert_preserved()


if __name__ == "__main__":
    unittest.main()


def test_conversion_review_column_contract():
    import kim_video_convert as convert

    assert convert.CONVERSION_COLUMNS == (
        "Source video",
        "Original size",
        "Output size",
        "Codec",
        "Audio streams",
        "Output filename",
        "Destination",
        "Status",
    )

    assert len(convert.CONVERSION_WIDTHS) == 8
