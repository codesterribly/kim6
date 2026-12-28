"""Focused regression tests for kim_video_contactsheet.contact_extract()."""

import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QGuiApplication, QImage

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/bin"))

import kim_process
import kim_video_contactsheet as vcs


def _png_bytes(width=16, height=12, color="#2266aa"):
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(QColor(color))
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    image.save(buf, "PNG")
    return bytes(buf.data())


def _base_config(columns=4, rows=2):
    cfg = dict(vcs.CONTACT_DEFAULTS)
    cfg.update(columns=columns, rows=rows, width=160, height=90)
    return cfg


def _base_info():
    return {
        "duration": 80.0,
        "fps": 25.0,
        "width": 1280,
        "height": 720,
        "codec": "h264",
        "size": 1024 * 1024,
        "name": "sample.mp4",
        "identity": (1, 2, 3),
    }


class VideoContactSheetSchedulerTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_parallel_ordering_max_three_workers_and_edge_count(self):
        png = _png_bytes()
        cfg = _base_config(columns=4, rows=2)  # 8 frames
        info = _base_info()
        expected_times = vcs.contact_times(cfg, info)

        lock = threading.Lock()
        active = 0
        max_active = 0
        invocations = 0
        seen_edges = set()

        def fake_command(args, cancel_fn, own_group, *, source, expected):
            nonlocal active, max_active, invocations
            self.assertEqual(expected, info["identity"])
            vf = args[args.index("-vf") + 1]
            seen_edges.add(vf)
            pos = float(args[args.index("-ss") + 1])
            with lock:
                active += 1
                invocations += 1
                max_active = max(max_active, active)
            try:
                # Reverse duration to prove requested frame order is preserved.
                time.sleep(max(0.002, (80.0 - pos) * 0.0005))
                return png
            finally:
                with lock:
                    active -= 1

        with (
            patch.object(vcs, "contact_command", fake_command),
            patch.object(vcs, "contact_stamp", return_value=info["identity"]),
        ):
            frames = vcs.contact_extract("/tmp/v.mp4", cfg, info, 640, parallel=True)

        self.assertEqual(len(frames), 8)
        self.assertEqual(invocations, 8)
        self.assertLessEqual(max_active, 3)
        self.assertEqual(active, 0)
        self.assertEqual(seen_edges, {"scale=640:640:force_original_aspect_ratio=decrease"})
        for (actual_pos, image), expected_pos in zip(frames, expected_times):
            self.assertAlmostEqual(actual_pos, expected_pos, places=5)
            self.assertFalse(image.isNull())

    def test_seek_fallback_for_sparse_video(self):
        png = _png_bytes()
        cfg = _base_config(columns=2, rows=1)  # 2 frames
        info = _base_info()
        expected_times = vcs.contact_times(cfg, info)
        calls = []

        def fake_command(args, cancel_fn, own_group, *, source, expected):
            pos = float(args[args.index("-ss") + 1])
            calls.append(pos)
            # First frame succeeds only on 0.0 fallback; second succeeds immediately.
            if pos == 0.0 or abs(pos - expected_times[1]) < 1e-4:
                return png
            return b""

        with (
            patch.object(vcs, "contact_command", fake_command),
            patch.object(vcs, "contact_stamp", return_value=info["identity"]),
        ):
            frames = vcs.contact_extract("/tmp/sparse.mp4", cfg, info, 320, parallel=True)

        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0][0], 0.0)
        self.assertAlmostEqual(frames[1][0], expected_times[1], places=5)
        self.assertEqual(len(calls), 4)  # 3 attempts for frame 0 + 1 for frame 1

    def test_cancellation_stops_pending_and_settles(self):
        png = _png_bytes()
        cfg = _base_config(columns=3, rows=2)  # 6 frames
        info = _base_info()
        cancel_flag = threading.Event()
        entered = []
        lock = threading.Lock()
        all_initial = threading.Event()

        def fake_command(args, cancel_fn, own_group, *, source, expected):
            pos = float(args[args.index("-ss") + 1])
            with lock:
                entered.append(pos)
                if len(entered) >= 3:
                    all_initial.set()
            all_initial.wait(timeout=0.5)
            cancel_flag.set()
            if cancel_fn():
                raise kim_process.ProcessCancelled("cancelled")
            return png

        with (
            patch.object(vcs, "contact_command", fake_command),
            patch.object(vcs, "contact_stamp", return_value=info["identity"]),
        ):
            with self.assertRaises(kim_process.ProcessCancelled):
                vcs.contact_extract(
                    "/tmp/v.mp4",
                    cfg,
                    info,
                    640,
                    cancelled=cancel_flag.is_set,
                    parallel=True,
                )

        self.assertLessEqual(len(entered), 3)

    def test_source_identity_change_raises(self):
        png = _png_bytes()
        cfg = _base_config(columns=2, rows=1)
        info = _base_info()

        with (
            patch.object(vcs, "contact_command", return_value=png),
            patch.object(vcs, "contact_stamp", return_value=(9, 9, 9)),
        ):
            with self.assertRaisesRegex(ValueError, "changed"):
                vcs.contact_extract("/tmp/v.mp4", cfg, info, 480, parallel=True)

    def test_serial_path_and_frame_assembly(self):
        png = _png_bytes(width=160, height=90)
        cfg = _base_config(columns=2, rows=1)
        info = _base_info()

        with (
            patch.object(vcs, "contact_command", return_value=png),
            patch.object(vcs, "contact_stamp", return_value=info["identity"]),
        ):
            frames = vcs.contact_extract("/tmp/v.mp4", cfg, info, 480, parallel=False)

        self.assertEqual(len(frames), 2)
        sheet = vcs.contact_compose(cfg, info, frames, preview=False)
        self.assertFalse(sheet.isNull())
        self.assertEqual((sheet.width(), sheet.height()), vcs.contact_dimensions(cfg))

    def test_outer_inspection_context_cancellation_and_progress_preserved(self):
        png = _png_bytes()
        cfg = _base_config(columns=3, rows=2)
        info = _base_info()
        outer_cancel = threading.Event()
        progress_messages = []
        entered = []
        lock = threading.Lock()
        initial_started = threading.Event()

        def outer_progress(message):
            with lock:
                progress_messages.append(message)

        def fake_command(args, cancel_fn, own_group, *, source, expected):
            kim_process.stage("Inspecting frame")
            with lock:
                entered.append(float(args[args.index("-ss") + 1]))
                if len(entered) >= 3:
                    initial_started.set()
            initial_started.wait(timeout=0.5)
            outer_cancel.set()
            if cancel_fn():
                raise kim_process.ProcessCancelled("outer cancelled")
            return png

        with (
            patch.object(vcs, "contact_command", fake_command),
            patch.object(vcs, "contact_stamp", return_value=info["identity"]),
            kim_process.inspection_context(
                progress=outer_progress,
                cancelled=outer_cancel.is_set,
            ),
        ):
            # Uses default cancelled=lambda: False; outer context must still cancel & receive progress.
            with self.assertRaises(kim_process.ProcessCancelled):
                vcs.contact_extract("/tmp/v.mp4", cfg, info, 640, parallel=True)

        self.assertTrue(progress_messages)
        self.assertTrue(all(msg == "Inspecting frame" for msg in progress_messages))
        self.assertLessEqual(len(entered), 3)

    def test_outer_context_progress_and_cancel_restored_after_contact_extract(self):
        png = _png_bytes()
        cfg = _base_config(columns=2, rows=1)
        info = _base_info()
        seen_progress = []
        outer_cancel_fn = lambda: False

        def outer_progress(message):
            seen_progress.append(message)

        def fake_command(args, cancel_fn, own_group, *, source, expected):
            kim_process.stage("Extracting frame")
            return png

        with (
            patch.object(vcs, "contact_command", fake_command),
            patch.object(vcs, "contact_stamp", return_value=info["identity"]),
            kim_process.inspection_context(
                progress=outer_progress,
                cancelled=outer_cancel_fn,
            ),
        ):
            frames = vcs.contact_extract("/tmp/v.mp4", cfg, info, 480, parallel=True)
            self.assertEqual(kim_process._PROGRESS.get(), outer_progress)
            self.assertEqual(kim_process._CANCELLED.get(), outer_cancel_fn)

        self.assertEqual(len(frames), 2)
        self.assertEqual(seen_progress, ["Extracting frame", "Extracting frame"])


if __name__ == "__main__":
    unittest.main()
