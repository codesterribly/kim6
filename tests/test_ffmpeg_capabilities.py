"""Focused regression tests for shared FFmpeg encoder discovery (PY-CAP-02)."""

import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "bin"))

import kim_composition
import kim_video_convert
import kim_video_process
from kim_process import ProcessCancelled, inspection_context


def _write_stub_ffmpeg(path: Path, body: str):
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    path.chmod(0o755)


class FFmpegCapabilityDiscoveryTests(unittest.TestCase):
    def setUp(self):
        kim_video_process._FFMPEG_ENCODER_CACHE.clear()
        self.addCleanup(kim_video_process._FFMPEG_ENCODER_CACHE.clear)

    def test_shared_probe_reused_across_composition_and_video_convert(self):
        calls = []
        orig_run = kim_video_process.run_bounded_process

        def counted_run(args, *a, **kw):
            if args and Path(args[0]).name == "ffmpeg" and "-encoders" in args:
                calls.append(list(args))
            return orig_run(args, *a, **kw)

        with patch.object(kim_video_process, "run_bounded_process", side_effect=counted_run):
            kim_composition.slideshow_dependencies()
            kim_composition.slideshow_dependencies()
            enc1 = kim_video_convert.encoder_capabilities()
            enc2 = kim_video_convert.encoder_capabilities()

        self.assertEqual(len(calls), 1)
        self.assertEqual(
            calls[0][0],
            kim_video_process.ffmpeg_backend_identity()[1],
        )
        self.assertIs(enc1, enc2)
        self.assertIn("libx264", enc1)

    def test_backend_identity_invalidates_on_path_switch_and_in_place_replacement(self):
        with tempfile.TemporaryDirectory(prefix="kimng-pycap02-") as tmp:
            root = Path(tmp)
            bin_a = root / "bin_a"
            bin_b = root / "bin_b"
            bin_a.mkdir()
            bin_b.mkdir()

            ffmpeg_a = bin_a / "ffmpeg"
            ffmpeg_b = bin_b / "ffmpeg"

            _write_stub_ffmpeg(
                ffmpeg_a,
                "printf ' V....D libx264  H.264\\n A..... aac  AAC (mentions libsvtav1)\\n'",
            )
            _write_stub_ffmpeg(
                ffmpeg_b,
                "printf ' V..... libsvtav1  AV1\\n V....D libaom-av1  AV1\\n'",
            )

            with patch.dict(os.environ, {"PATH": str(bin_a)}):
                caps_a = kim_video_process.ffmpeg_video_encoders()
                self.assertEqual(caps_a, frozenset({"libx264"}))
                # Audio line mentioning libsvtav1 must not be parsed as a video encoder.
                self.assertNotIn("libsvtav1", caps_a)

            # Switching PATH to bin_b invalidates cache and queries bin_b.
            with patch.dict(os.environ, {"PATH": str(bin_b)}):
                caps_b = kim_video_process.ffmpeg_video_encoders()
                self.assertEqual(caps_b, frozenset({"libsvtav1", "libaom-av1"}))

                # Encoder selection prefers libsvtav1 over libaom-av1.
                resolved = kim_video_convert.resolve_settings(
                    {
                        "codec": "av1",
                        "size": "hd720",
                        "container": "mp4",
                        "av1_quality": "balanced",
                    },
                    caps_b,
                )
                self.assertEqual(resolved["encoder"], "libsvtav1")

                # Replacing ffmpeg_b in place invalidates cache.
                _write_stub_ffmpeg(
                    ffmpeg_b,
                    "printf ' V....D libaom-av1  AV1 only\\n'",
                )
                st = ffmpeg_b.stat()
                os.utime(ffmpeg_b, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
                caps_b2 = kim_video_process.ffmpeg_video_encoders()
                self.assertEqual(caps_b2, frozenset({"libaom-av1"}))

                resolved2 = kim_video_convert.resolve_settings(
                    {
                        "codec": "av1",
                        "size": "hd720",
                        "container": "mp4",
                        "av1_quality": "balanced",
                    },
                    caps_b2,
                )
                self.assertEqual(resolved2["encoder"], "libaom-av1")

    def test_failed_and_missing_probes_raise_and_are_not_cached(self):
        with tempfile.TemporaryDirectory(prefix="kimng-pycap02-err-") as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            bin_dir.mkdir()

            # Missing ffmpeg on PATH
            with patch.dict(os.environ, {"PATH": str(bin_dir)}):
                with self.assertRaises(ValueError):
                    kim_video_process.ffmpeg_video_encoders()
                self.assertEqual(len(kim_video_process._FFMPEG_ENCODER_CACHE), 0)

            # Failing ffmpeg probe (exit code 1) must not be cached
            ffmpeg = bin_dir / "ffmpeg"
            _write_stub_ffmpeg(ffmpeg, "exit 1")
            with patch.dict(os.environ, {"PATH": str(bin_dir)}):
                with self.assertRaises(ValueError):
                    kim_video_process.ffmpeg_video_encoders()
                self.assertEqual(len(kim_video_process._FFMPEG_ENCODER_CACHE), 0)

                # Fixing the binary immediately succeeds
                _write_stub_ffmpeg(ffmpeg, "printf ' V....D libx264  H.264\\n'")
                st = ffmpeg.stat()
                os.utime(ffmpeg, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
                self.assertEqual(
                    kim_video_process.ffmpeg_video_encoders(),
                    frozenset({"libx264"}),
                )

    def test_backend_changed_during_probe_is_not_cached(self):
        from types import SimpleNamespace

        first = ("/one/ffmpeg", "/one/ffmpeg", 1, 2, 3, 4, 5)
        second = ("/two/ffmpeg", "/two/ffmpeg", 1, 3, 3, 4, 5)

        result = SimpleNamespace(
            returncode=0,
            stdout=b" V....D libx264 H.264\\n",
        )

        with patch.object(
            kim_video_process,
            "ffmpeg_backend_identity",
            side_effect=[first, second],
        ), patch.object(
            kim_video_process,
            "run_bounded_process",
            return_value=result,
        ) as probe:
            with self.assertRaises(ValueError):
                kim_video_process.ffmpeg_video_encoders()

        self.assertEqual(probe.call_args.args[0][0], first[1])
        self.assertEqual(
            len(kim_video_process._FFMPEG_ENCODER_CACHE), 0
        )

    def test_cancellation_checkpoint_respected(self):
        with inspection_context(cancelled=lambda: True):
            with self.assertRaises(ProcessCancelled):
                kim_video_process.ffmpeg_video_encoders()


if __name__ == "__main__":
    unittest.main()
