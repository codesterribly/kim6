"""Focused tests for shared startup diagnostics consolidation (ARCH-10)."""

import io
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "bin"))

import kim_convert
import kim_diagnostics
import kim_resize
import kim_transform


class StartupDiagnosticsTests(unittest.TestCase):
    def test_kim_diagnostics_imports_without_qt(self):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "import sys; sys.path.insert(0, sys.argv[1]); "
                "import kim_diagnostics; "
                "assert not any(m.startswith('PySide6') for m in sys.modules)",
                str(ROOT / "src" / "bin"),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_has_display_detects_x11_and_wayland(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(kim_diagnostics.has_display())
        with patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True):
            self.assertTrue(kim_diagnostics.has_display())
        with patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}, clear=True):
            self.assertTrue(kim_diagnostics.has_display())

    def test_show_action_error_headless_uses_stderr_without_qt(self):
        buf = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), patch("sys.stderr", buf):
            kim_diagnostics.show_action_error("KIMng - Test", "Something failed")
        self.assertEqual(buf.getvalue(), "KIMng - Test: Something failed\n")

    def test_show_action_error_passes_parent_to_qmessagebox(self):
        fake_parent = object()
        fake_qmb = MagicMock()
        fake_qapp = MagicMock()
        fake_qapp.instance.return_value = object()
        fake_widgets = MagicMock(QApplication=fake_qapp, QMessageBox=fake_qmb)
        with (
            patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True),
            patch.dict(sys.modules, {"PySide6.QtWidgets": fake_widgets}),
            patch.object(kim_diagnostics, "_kimng_gui_trace_started", None),
        ):
            kim_diagnostics.show_action_error(
                "KIMng - Test", "Boom", parent=fake_parent
            )
        fake_qmb.critical.assert_called_once_with(fake_parent, "KIMng - Test", "Boom")

    def test_action_specific_dependency_checks_and_exit_status(self):
        # Resize requires only magick (succeeds even when exiftool is absent)
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("kim_diagnostics.shutil.which", side_effect=lambda c: "/usr/bin/magick" if c == "magick" else None),
        ):
            self.assertEqual(kim_diagnostics.missing_action_dependencies(("magick",)), [])
            self.assertEqual(
                kim_diagnostics.missing_action_dependencies(("magick", "exiftool")),
                ["ExifTool (exiftool)"],
            )

        # Missing magick returns exit status 1 and reports error on stderr
        for name, runner, argv in (
            ("convert", kim_convert.run_convert_controller, ["--format", "png", "--", "/nonexistent.jpg"]),
            ("resize", kim_resize.run_resize_controller, ["--size", "100x100", "--", "/nonexistent.jpg"]),
            ("transform", kim_transform.run_transform_controller, ["flipflop", "flip", "--", "/nonexistent.jpg"]),
        ):
            with self.subTest(controller=name):
                buf = io.StringIO()
                with (
                    patch.dict(os.environ, {}, clear=True),
                    patch("kim_diagnostics.shutil.which", return_value=None),
                    patch("sys.stderr", buf),
                ):
                    code = runner(argv)
                self.assertEqual(code, 1)
                self.assertIn("Required dependency is unavailable", buf.getvalue())

    def test_superseded_helpers_removed_from_controllers(self):
        for mod in (kim_convert, kim_resize, kim_transform):
            for helper in ("_has_display", "_show_error", "_require_tools"):
                self.assertFalse(hasattr(mod, helper), f"{mod.__name__}.{helper}")

    def test_video_main_cancellation_psd_cache_and_shared_error_routing(self):
        from kim_process import ProcessCancelled
        import kim_video_workflow

        with patch.dict(os.environ, {"KIM_PSD_CACHE": "1"}, clear=True):
            code = kim_video_workflow.video_main(
                lambda: (_ for _ in ()).throw(ProcessCancelled()),
                "KIMng - Video Test",
            )
            self.assertEqual(code, 130)
            self.assertNotIn("KIM_PSD_CACHE", os.environ)

        buf = io.StringIO()
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("sys.stderr", buf),
        ):
            code = kim_video_workflow.video_main(
                lambda: (_ for _ in ()).throw(RuntimeError("Headless fail")),
                "KIMng - Video Test",
            )
        self.assertEqual(code, 1)
        self.assertEqual(buf.getvalue(), "Headless fail\n")

        with (
            patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True),
            patch("kim_diagnostics.show_action_error") as show_err,
        ):
            code = kim_video_workflow.video_main(
                lambda: (_ for _ in ()).throw(RuntimeError("Graphical fail")),
                "KIMng - Video Test",
            )
        self.assertEqual(code, 1)
        show_err.assert_called_once_with("KIMng - Video Test", "Graphical fail")

    def test_video_launchers_fail_missing_ffmpeg_before_qt_app_init(self):
        cases = (
            ("kim_video_audio", ["--mode", "mute", "/nonexistent.mp4"]),
            ("kim_video_frames", ["--mode", "single", "/nonexistent.mp4"]),
            ("kim_video_gif", ["/nonexistent.mp4"]),
            (
                "kim_video_convert",
                [
                    "--codec", "libx264",
                    "--size", "hd1080",
                    "--container", "mp4",
                    "/nonexistent.mp4",
                ],
            ),
        )
        script = (
            "import os, sys, unittest.mock as mock\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "mod = __import__(sys.argv[2])\n"
            "sys.argv = [sys.argv[2], *sys.argv[3:]]\n"
            "os.environ.pop('DISPLAY', None)\n"
            "os.environ.pop('WAYLAND_DISPLAY', None)\n"
            "with mock.patch('kim_diagnostics.shutil.which', return_value=None):\n"
            "    code = mod.main()\n"
            "assert code == 1, f'unexpected exit {code}'\n"
            "from PySide6.QtWidgets import QApplication\n"
            "assert QApplication.instance() is None, "
            "'QApplication initialized before dependency qualification'\n"
        )
        for module_name, argv in cases:
            with self.subTest(launcher=module_name):
                result = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-c",
                        script,
                        str(ROOT / "src" / "bin"),
                        module_name,
                        *argv,
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Required dependency is unavailable", result.stderr)


if __name__ == "__main__":
    unittest.main()
