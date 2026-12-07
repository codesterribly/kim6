"""Small real FFmpeg slideshow integration tests."""
import shutil
import hashlib
import sys
from unittest.mock import patch
import os
import subprocess
import unittest
from support import Workspace


def protected_signature(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOATIME | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        return (
            hashlib.file_digest(stream, "sha256").hexdigest(),
            info.st_size,
            info.st_atime_ns,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )


class SlideshowTests(unittest.TestCase):
    def setUp(self):
        if not all(shutil.which(x) for x in ('ffmpeg', 'ffprobe', 'magick', 'identify', 'exiftool')):
            self.skipTest('FFmpeg, ffprobe and ImageMagick required')
        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.w.approve_overwrite()
        # The composition controller uses real private input and
        # output files, not the retired Bash streaming adapter.
        for name in ("magick", "identify", "exiftool", "ffmpeg", "ffprobe"):
            executable = shutil.which(name)
            link = self.w.bin / name
            link.unlink()
            link.symlink_to(executable)

        self.w.env["MAGICK_THREAD_LIMIT"] = "1"
        self.w.env["MAGICK_TEMPORARY_PATH"] = str(
            self.w.control / "tmp"
        )
        self.images = [self.w.png('input/slide 2 [test].png'), self.w.png("input/slide 10 O'Neil 雪.png")]
        subprocess.run([shutil.which('magick'), '-size', '8x8', 'xc:red', str(self.images[0])], check=True)
        subprocess.run([shutil.which('magick'), '-size', '8x8', 'xc:blue', str(self.images[1])], check=True)
        self.originals = [
            protected_signature(path) for path in self.images
        ]

    def assert_originals(self):
        self.assertEqual(
            self.originals,
            [protected_signature(path) for path in self.images],
        )
        self.assertFalse(list(self.w.root.rglob(".kimng-stage.*")))

    def test_missing_h264_encoder_is_reported_before_photo_processing(self):
        # Reinstall only the encoder adapter for this controlled
        # dependency-failure test. Image tools must not be invoked.
        link = self.w.bin / "ffmpeg"
        link.unlink()
        link.symlink_to(self.w.control / "adapter.py")
        self.w.respond_to("ffmpeg", "-encoders", {"stdout": "", "status": 0})

        for name in ("identify", "magick", "exiftool"):
            link = self.w.bin / name
            link.unlink()
            link.symlink_to(self.w.control / "adapter.py")
            self.w.respond(name, status=91)
        result = self.w.dispatch('slideshow', '--seconds-per-photo', '1', '--size', '160x120',
                                 '--fps', '1', '--', *self.images)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("libx264", result.stderr)
        self.assertTrue(any(
            call["tool"] == "ffmpeg" and "-encoders" in call["argv"]
            for call in result.calls
        ))
        self.assertFalse(any(
            call["tool"] in ("identify", "magick", "exiftool")
            for call in result.calls
        ))
        self.assert_originals()
        self.assertFalse(self.images[0].with_name('slide 2 [test]_slideshow.mp4').exists())

    def test_creates_h264_mp4_in_natural_name_order_even_when_policy_is_overwrite(self):
        result = self.w.dispatch('slideshow', '--seconds-per-photo', '1', '--size', '160x120',
                                 '--fps', '2', '--', *reversed(self.images))
        self.assertEqual(0, result.returncode, result.stderr)
        output = self.images[0].with_name('slide 2 [test]_slideshow.mp4')
        self.assertTrue(output.is_file())
        probe = subprocess.run([shutil.which('ffprobe'), '-v', 'error', '-show_entries',
                                'format=format_name,duration:stream=codec_name,width,height,r_frame_rate,nb_frames,codec_type',
                                '-of', 'default=noprint_wrappers=1', str(output)],
                               check=True, capture_output=True, text=True).stdout
        self.assertIn('codec_name=h264', probe)
        self.assertIn('width=160', probe)
        self.assertIn('height=120', probe)
        self.assertIn('nb_frames=4', probe)
        self.assertNotIn('codec_type=audio', probe)
        self.assert_originals()
        colors = subprocess.run([shutil.which('ffprobe'), '-v', 'error', '-select_streams', 'v:0',
                                 '-show_entries', 'stream=color_primaries,color_transfer,color_space',
                                 '-of', 'default=noprint_wrappers=1', str(output)],
                                check=True, capture_output=True, text=True).stdout
        self.assertIn('color_primaries=bt709', colors)
        self.assertIn('color_transfer=bt709', colors)
        self.assertIn('color_space=bt709', colors)
        decoded_samples = []
        for timestamp in ('0.2', '1.2'):
            sample = subprocess.run([shutil.which('ffmpeg'), '-v', 'error', '-ss', timestamp, '-i', str(output),
                                     '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                                    check=True, capture_output=True, timeout=10).stdout
            center = (60 * 160 + 80) * 3
            decoded_samples.append(sample[center:center + 3])
        self.assertGreater(decoded_samples[0][0], decoded_samples[0][2])
        self.assertGreater(decoded_samples[1][2], decoded_samples[1][0])
        self.assertEqual(0, subprocess.run([shutil.which('ffmpeg'), '-v', 'error', '-xerror', '-i',
                                            str(output), '-f', 'null', '-'], capture_output=True).returncode)

    def test_single_image_still_produces_one_derived_slideshow(self):
        self.w.approve_overwrite()
        result = self.w.dispatch('slideshow', '--seconds-per-photo', '1', '--size', '160x120',
                                 '--fps', '1', '--', str(self.images[0]))
        self.assertEqual(0, result.returncode, result.stderr)
        output = self.images[0].with_name('slide 2 [test]_slideshow.mp4')
        self.assertTrue(output.is_file())
        self.assert_originals()
        self.assertEqual(1, int(subprocess.run([shutil.which('ffprobe'), '-v', 'error', '-select_streams', 'v:0',
                                               '-count_frames', '-show_entries', 'stream=nb_read_frames',
                                               '-of', 'csv=p=0', str(output)], check=True,
                                              capture_output=True, text=True).stdout.strip().rstrip(',').split(',')[0]))

    def test_native_cancellation_during_frame_preparation_stops_owned_process(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        import kim_composition as composition
        import kim_job

        app = QApplication.instance() or QApplication([])
        target = self.w.path("input/cancelled.mp4")
        plan = composition.freeze_composition(
            [str(path) for path in self.images],
            str(target),
        )
        plan["settings"] = {
            "seconds": 1,
            "size": "160x120",
            "fps": 1,
            "background": "black",
        }

        marker = self.w.control / "frame-process.pid"
        reports = []
        cancelled = []
        workers = []
        errors = []

        real_tool = composition.checked_tool
        real_factory = kim_job.create_job_progress_dialog
        real_worker = kim_job.run_progress_worker

        def controlled_tool(arguments, **kwargs):
            if arguments[0] == "magick" and "-auto-orient" in arguments:
                # Start an actual owned subprocess at the frame-preparation
                # boundary. Hold it after starting so cancellation is
                # deterministic rather than dependent on encoder speed.
                program = (
                    "import os, pathlib, sys, time;"
                    "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()));"
                    "time.sleep(10)"
                )
                return real_tool(
                    [sys.executable, "-c", program, str(marker)],
                    timeout=15,
                )

            return real_tool(arguments, **kwargs)

        def factory(*args, **kwargs):
            dialog = real_factory(*args, **kwargs)
            timer = QTimer(dialog)
            timer.setInterval(10)

            def cancel_when_running():
                if not marker.exists():
                    return

                timer.stop()

                try:
                    self.assertFalse(dialog.finished_job)
                    self.assertTrue(dialog.cancel_button.isEnabled())
                    dialog.cancel_button.click()
                    self.assertTrue(dialog.cancelling)
                    self.assertFalse(dialog.cancel_button.isEnabled())
                    cancelled.append(True)
                except BaseException as exc:
                    errors.append(exc)
                    dialog.cancel()

            timer.timeout.connect(cancel_when_running)
            timer.start()
            return dialog

        def run_worker(dialog, worker, **kwargs):
            real_worker(dialog, worker, **kwargs)
            self.assertFalse(worker.isRunning())
            self.assertTrue(dialog.finished_job)
            self.assertFalse(dialog.isVisible())
            workers.append(worker.result)

        def render(inputs, output, progress):
            composition.render_slideshow(inputs, output, plan, progress)

        with (
            patch.object(composition, "checked_tool", side_effect=controlled_tool),
            patch.object(kim_job, "create_job_progress_dialog", side_effect=factory),
            patch.object(kim_job, "run_progress_worker", side_effect=run_worker),
            patch.object(
                kim_job,
                "present_batch_completion",
                side_effect=lambda report, **kw: reports.append(report),
            ),
        ):
            result = composition.run_composition_job(
                plan,
                render,
                "Slideshow",
                graphical=True,
                determinate_encoding=True,
            )

        self.assertFalse(errors, errors)
        self.assertEqual(result, 130)
        self.assertEqual(cancelled, [True])
        self.assertEqual(len(workers), 1)
        self.assertTrue(workers[0]["cancelled"])
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]["cancelled"], 1)
        self.assertEqual(reports[0]["succeeded"], 0)
        self.assertTrue(marker.exists())

        with self.assertRaises(ProcessLookupError):
            os.kill(int(marker.read_text()), 0)

        self.assertFalse(target.exists())
        self.assert_originals()
