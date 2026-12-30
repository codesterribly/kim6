"""Focused regressions for container compatibility and HDR chroma/mastering metadata."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "src" / "bin"
if str(BIN) not in sys.path:
    sys.path.insert(0, str(BIN))

from kim_video_audio import inspect_audio
from kim_video_convert import (
    build_conversion_plan,
    conversion_container,
    conversion_preferences,
    encoder_capabilities,
    render_conversion,
    resolve_settings,
)
from kim_video_workflow import inspect_sources, selected_sources


class VideoContainerHdrChromaTests(unittest.TestCase):

    def test_conversion_container_rejects_av1_in_mov(self):
        info = {"container": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2"}}
        with self.assertRaises(ValueError) as ctx:
            conversion_container(
                "clip.mov",
                info,
                {"container": "orig", "codec": "av1"},
            )
        self.assertIn("incompatible", str(ctx.exception))

        self.assertEqual(
            conversion_container(
                "clip.mov",
                info,
                {"container": "orig", "codec": "libx265"},
            ),
            ("mov", "mov"),
        )
        self.assertEqual(
            conversion_container(
                "clip.mp4",
                info,
                {"container": "orig", "codec": "av1"},
            ),
            ("mp4", "mp4"),
        )

    def test_mkv_hdr10_topleft_chroma_and_mastering_preserved(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg and FFprobe required")
        caps = encoder_capabilities()
        if "libx265" not in caps:
            self.skipTest("libx265 required")

        with tempfile.TemporaryDirectory(prefix="kimng-hdr-mkv-") as td:
            root = Path(td)
            src = root / "pq10_topleft.mkv"
            out_dir = root / "out"
            out_dir.mkdir()
            x265p = (
                "pools=2:frame-threads=2:log-level=error:"
                "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:"
                "range=limited:hdr10=1:"
                "master-display=G(13250,34500)B(7500,3000)R(34000,16000)"
                "WP(15635,16450)L(10000000,50):max-cll=1000,400:chromaloc=2"
            )
            subprocess.run([
                "ffmpeg", "-hide_banner", "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=12",
                "-t", "0.5",
                "-vf", (
                    "format=yuv420p10le,"
                    "setparams=range=tv:color_primaries=bt2020:"
                    "color_trc=smpte2084:colorspace=bt2020nc"
                ),
                "-c:v", "libx265", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p10le",
                "-color_primaries", "bt2020", "-color_trc", "smpte2084",
                "-colorspace", "bt2020nc", "-color_range", "tv",
                "-chroma_sample_location", "topleft",
                "-x265-params", x265p,
                str(src),
            ], check=True)

            rec = inspect_sources(selected_sources([str(src)]), inspect_audio)
            cfg = {
                "mode": "convert", "codec": "libx265", "size": "hd720",
                "container": "orig", "crf": "23", "av1_quality": None,
                "custom_crf": "30", "custom_speed": "7",
                "capabilities": caps,
                "naming": conversion_preferences(),
                "filenames": {},
            }
            resolve_settings(cfg, caps)
            entry = build_conversion_plan(rec, cfg, str(out_dir))[0]
            self.assertEqual(entry["status"], "change", entry)
            out = Path(entry["target"])
            render_conversion(entry, cfg, out, lambda: False, lambda *_: None)

            probe = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-read_intervals", "%+#1", "-show_frames", "-show_streams",
                "-of", "json", str(out),
            ]))
            stream = probe["streams"][0]
            frame = probe["frames"][0]
            self.assertEqual(stream.get("chroma_location"), "topleft")
            self.assertEqual(frame.get("chroma_location"), "topleft")
            sd_types = {
                item.get("side_data_type")
                for item in frame.get("side_data_list", [])
            }
            self.assertIn("Mastering display metadata", sd_types)
            self.assertIn("Content light level metadata", sd_types)


if __name__ == "__main__":
    unittest.main()
