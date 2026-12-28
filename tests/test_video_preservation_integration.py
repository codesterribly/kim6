"""Real protected video conversion and color-signaling qualification."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "src/bin"),
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from kim_process import open_inspection_fd

from kim_video_audio import inspect_audio

from kim_video_convert import (
    build_conversion_plan,
    conversion_preferences,
    encoder_capabilities,
    render_conversion,
    resolve_settings,
)

from kim_video_process import (
    ffmpeg_encoder_pixel_formats,
    protected_video_command,
)

from kim_video_workflow import (
    execute_reviewed_entry,
    inspect_sources,
    selected_sources,
)


COLOR_FIELDS = (
    "color_range",
    "color_space",
    "color_transfer",
    "color_primaries",
    "chroma_location",
)


def signature(path):
    with os.fdopen(open_inspection_fd(path), "rb") as stream:
        stat = os.fstat(stream.fileno())

        return (
            stat.st_dev,
            stat.st_ino,
            stat.st_size,
            stat.st_atime_ns,
            stat.st_mtime_ns,
            stat.st_ctime_ns,
            hashlib.file_digest(stream, "sha256").hexdigest(),
        )


def frame_metadata(path):
    result = protected_video_command(
        str(path),
        [
            "ffprobe",
            "-v", "error",
            "-select_streams", "v:0",
            "-read_intervals", "%+#1",
            "-show_frames",
            "-of", "json",
            "-i", str(path),
        ],
    )

    if result.returncode:
        raise ValueError(
            result.stderr.decode("utf-8", "replace")
        )

    data = json.loads(result.stdout)

    return [
        item
        for frame in data.get("frames", [])
        for item in frame.get("side_data_list", [])
        if item.get("side_data_type") in (
            "Mastering display metadata",
            "Content light level metadata",
        )
    ]


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "FFmpeg and FFprobe required",
)
class VideoPreservationIntegrationTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

        cls.temporary = tempfile.TemporaryDirectory(
            prefix="kimng-video-preservation-"
        )

        cls.addClassCleanup(cls.temporary.cleanup)

        cls.root = Path(cls.temporary.name)
        cls.capabilities = encoder_capabilities()
        cls.fixtures = {}

        if "libx265" not in cls.capabilities:
            raise unittest.SkipTest(
                "HEVC source fixture encoder unavailable"
            )

        # Explicit VUI tags and container color information.
        # Source qualification below independently checks them.

        variants = (
            (
                "sdr8",
                "yuv420p",
                "bt709",
                "bt709",
                "bt709",
                "tv",
                False,
            ),
            (
                "sdr10",
                "yuv420p10le",
                "bt709",
                "bt709",
                "bt709",
                "tv",
                False,
            ),
            (
                "pq10",
                "yuv420p10le",
                "bt2020",
                "smpte2084",
                "bt2020nc",
                "tv",
                True,
            ),
            (
                "hlg10",
                "yuv420p10le",
                "bt2020",
                "arib-std-b67",
                "bt2020nc",
                "tv",
                False,
            ),
            (
                "chroma422",
                "yuv422p10le",
                "bt709",
                "bt709",
                "bt709",
                "tv",
                False,
            ),
            (
                "fullrange10",
                "yuv420p10le",
                "bt709",
                "bt709",
                "bt709",
                "pc",
                False,
            ),
        )

        for (
            name, pixel_format, primaries,
            transfer, matrix, color_range, hdr
        ) in variants:

            source = cls.root / f"{name}.mp4"

            x265_parameters = [
                "pools=2",
                "frame-threads=2",
                "log-level=error",
                f"colorprim={primaries}",
                f"transfer={transfer}",
                f"colormatrix={matrix}",
                "range=" + (
                    "full" if color_range == "pc"
                    else "limited"
                ),
            ]

            if hdr:
                x265_parameters.extend([
                    "hdr10=1",
                    "master-display="
                    "G(13250,34500)B(7500,3000)"
                    "R(34000,16000)WP(15635,16450)"
                    "L(10000000,50)",
                    "max-cll=1000,400",
                ])

            subprocess.run([
                "ffmpeg",
                "-hide_banner",
                "-v", "error",
                "-f", "lavfi",
                "-i", "testsrc2=size=1600x900:rate=12",
                "-f", "lavfi",
                "-i", "sine=frequency=440:sample_rate=48000",
                "-t", "1",
                "-vf", (
                    f"format={pixel_format},"
                    f"setparams=range={color_range}:"
                    f"color_primaries={primaries}:"
                    f"color_trc={transfer}:"
                    f"colorspace={matrix}"
                ),
                "-c:v", "libx265",
                "-preset", "ultrafast",
                "-pix_fmt", pixel_format,
                "-color_primaries", primaries,
                "-color_trc", transfer,
                "-colorspace", matrix,
                "-color_range", color_range,
                "-x265-params", ":".join(x265_parameters),
                "-c:a", "aac",
                "-movflags", "+write_colr",
                str(source),
            ], check=True, timeout=120)

            cls.fixtures[name] = {
                "path": source,
                "expected": {
                    "pix_fmt": pixel_format,
                    "color_primaries": primaries,
                    "color_transfer": transfer,
                    "color_space": matrix,
                    "color_range": color_range,
                },
            }

        cls.records = inspect_sources(
            selected_sources([
                str(fixture["path"])
                for fixture in cls.fixtures.values()
            ]),
            inspect_audio,
        )

        cls.by_source = {
            record["source"]: record
            for record in cls.records
        }

    def test_generated_sources_have_explicit_color_signaling(self):
        for name, fixture in self.fixtures.items():
            with self.subTest(source=name):
                record = self.by_source[
                    str(fixture["path"])
                ]

                self.assertFalse(record.get("error"), record)

                stream = record["info"]["video"][0]

                for field, expected in fixture["expected"].items():
                    self.assertEqual(
                        stream.get(field),
                        expected,
                        (name, field, stream),
                    )

    def test_real_reviewed_downscaling_preserves_representation(self):
        successful = 0

        for codec in ("libx264", "libx265", "av1"):
            candidates = (
                ("libsvtav1", "libaom-av1")
                if codec == "av1"
                else (codec,)
            )

            formats = {
                encoder: ffmpeg_encoder_pixel_formats(encoder)
                for encoder in candidates
                if encoder in self.capabilities
            }

            if not formats:
                print("UNAVAILABLE ENCODER:", codec)
                continue

            destination = self.root / codec
            destination.mkdir()

            config = {
                "mode": "convert",
                "codec": codec,
                "size": "hd720",
                "container": "mp4",
                "crf": None if codec == "av1" else "23",
                "av1_quality": (
                    "balanced" if codec == "av1" else None
                ),
                "custom_crf": "30",
                "custom_speed": "7",
                "capabilities": self.capabilities,
                "naming": conversion_preferences(),
                "filenames": {},
            }

            resolve_settings(config, self.capabilities)

            entries = build_conversion_plan(
                self.records,
                config,
                str(destination),
            )

            for entry in entries:
                with self.subTest(
                    codec=codec,
                    source=Path(entry["source"]).name,
                ):
                    source = Path(entry["source"])

                    original = entry["info"]["video"][0]

                    pixel_format = original["pix_fmt"]

                    supported = any(
                        pixel_format in available
                        for available in formats.values()
                    )

                    if not supported:
                        self.assertEqual(
                            entry["status"], "error"
                        )

                        self.assertIn(
                            "No available encoder can preserve",
                            entry["detail"],
                        )

                        print(
                            "QUALIFIED BLOCK:",
                            codec,
                            source.name,
                            pixel_format,
                        )
                        continue

                    self.assertEqual(
                        entry["status"], "change", entry
                    )

                    before = signature(source)

                    execute_reviewed_entry(
                        entry,
                        config,
                        lambda: False,
                        lambda *_: None,
                        render_conversion,
                    )

                    output = Path(entry["target"])

                    self.assertTrue(output.is_file())

                    actual = inspect_audio(
                        str(output)
                    )["video"][0]

                    self.assertEqual(
                        (actual["width"], actual["height"]),
                        (1280, 720),
                    )

                    self.assertEqual(
                        actual["pix_fmt"],
                        pixel_format,
                    )

                    for field in COLOR_FIELDS:
                        expected = original.get(field)

                        if expected in (
                            None, "", "unknown", "unspecified"
                        ):
                            continue

                        if (
                            field == "chroma_location"
                            and entry["settings"][
                                "optional_chroma_location"
                            ]
                            and actual.get(field) in (
                                None, "", "unknown", "unspecified"
                            )
                        ):
                            continue

                        self.assertEqual(
                            actual.get(field),
                            expected,
                            (codec, source.name, field),
                        )

                    self.assertEqual(
                        signature(source), before
                    )

                    successful += 1

                    print(
                        "PASS:",
                        codec,
                        source.name,
                        entry["settings"]["encoder"],
                        pixel_format,
                        "1280x720",
                        flush=True,
                    )

                    if source.stem == "pq10":
                        print(
                            "HDR MASTERING OBSERVATION:",
                            json.dumps({
                                "encoder": entry["settings"]["encoder"],
                                "source": frame_metadata(source),
                                "output": frame_metadata(output),
                            }),
                            flush=True,
                        )

        self.assertGreater(successful, 0)

        print("Successful reviewed downscales:", successful)


class VideoSignalingAndTimecodeRegressionTests(unittest.TestCase):
    """Permanent regressions for frame-level color signaling and MP4 tmcd synthesis."""

    def setUp(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg and FFprobe are required")
        self.tmpdir = tempfile.TemporaryDirectory(prefix="kimng-video-reg-")
        self.addCleanup(self.tmpdir.cleanup)
        self.root = Path(self.tmpdir.name)
        (self.root / "out").mkdir()
        self.capabilities = encoder_capabilities()

    def _make_record(self, source: Path) -> dict:
        return inspect_sources(selected_sources([str(source)]), inspect_audio)[0]

    def _probe_streams(self, path: Path) -> list[dict]:
        completed = subprocess.run(
            [
                "ffprobe", "-v", "error", "-print_format", "json",
                "-show_streams", str(path),
            ],
            check=True, capture_output=True, text=True,
        )
        return json.loads(completed.stdout)["streams"]

    def _probe_first_frame(self, path: Path) -> dict:
        completed = subprocess.run(
            [
                "ffprobe", "-v", "error", "-print_format", "json",
                "-select_streams", "v:0", "-read_intervals", "%+#1",
                "-show_frames", str(path),
            ],
            check=True, capture_output=True, text=True,
        )
        frames = json.loads(completed.stdout)["frames"]
        self.assertTrue(frames, f"No video frames in {path}")
        return frames[0]

    def test_frame_level_color_signaling_setparams_and_output_frame_tags(self):
        source = self.root / "dji_color.mp4"
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=0.2",
                "-vf", "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-color_primaries", "bt709", "-color_trc", "bt709",
                "-colorspace", "bt709", "-color_range", "tv",
                str(source),
            ],
            check=True, capture_output=True, text=True,
        )
        record = self._make_record(source)
        config = {
            "mode": "convert", "codec": "libx264", "size": "hd720",
            "container": "mp4", "crf": "23", "av1_quality": None,
            "custom_crf": "23", "custom_speed": "7",
            "capabilities": self.capabilities,
            "naming": conversion_preferences(), "filenames": {},
        }
        resolve_settings(config, self.capabilities)
        entry = build_conversion_plan([record], config, str(self.root / "out"))[0]
        self.assertEqual(entry["status"], "change", entry)
        Path(entry["target"]).parent.mkdir(parents=True, exist_ok=True)

        captured_args = []
        from unittest.mock import patch
        import kim_video_convert as vc
        orig_encode = vc.encode_with_progress

        def spy_encode(src, argv, *a, **kw):
            captured_args.append(list(argv))
            return orig_encode(src, argv, *a, **kw)

        with patch.object(vc, "encode_with_progress", side_effect=spy_encode):
            render_conversion(entry, config, Path(entry["target"]), lambda: False, lambda *_: None)

        self.assertEqual(len(captured_args), 1)
        argv = captured_args[0]
        vf_index = argv.index("-vf")
        vf_value = argv[vf_index + 1]
        self.assertIn("setparams=", vf_value)
        for token in ("range=tv", "colorspace=bt709", "color_trc=bt709", "color_primaries=bt709"):
            self.assertIn(token, vf_value)

        frame = self._probe_first_frame(Path(entry["target"]))
        self.assertEqual(frame.get("color_range"), "tv")
        self.assertEqual(frame.get("color_space"), "bt709")
        self.assertEqual(frame.get("color_transfer"), "bt709")
        self.assertEqual(frame.get("color_primaries"), "bt709")

    def test_mp4_conversion_disables_tmcd_stream_synthesis(self):
        source = self.root / "timecode_source.mp4"
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=0.2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-metadata", "timecode=01:02:03:04",
                str(source),
            ],
            check=True, capture_output=True, text=True,
        )
        # Prove the underlying defect: without -write_tmcd 0, FFmpeg may synthesize a tmcd stream
        raw_out = self.root / "raw_with_tmcd.mp4"
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-v", "error", "-y",
                "-i", str(source), "-map", "0:v:0", "-map_metadata", "0",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(raw_out),
            ],
            check=True, capture_output=True, text=True,
        )
        raw_tmcd = [
            s for s in self._probe_streams(raw_out)
            if s.get("codec_type") == "data" and s.get("codec_tag_string") == "tmcd"
        ]
        self.assertTrue(raw_tmcd, "Expected raw FFmpeg MP4 mux to synthesize tmcd without -write_tmcd 0")

        record = self._make_record(source)
        config = {
            "mode": "convert", "codec": "libx264", "size": "hd720",
            "container": "mp4", "crf": "23", "av1_quality": None,
            "custom_crf": "23", "custom_speed": "7",
            "capabilities": self.capabilities,
            "naming": conversion_preferences(), "filenames": {},
        }
        resolve_settings(config, self.capabilities)
        entry = build_conversion_plan([record], config, str(self.root / "out"))[0]
        self.assertEqual(entry["status"], "change", entry)
        Path(entry["target"]).parent.mkdir(parents=True, exist_ok=True)

        captured_args = []
        from unittest.mock import patch
        import kim_video_convert as vc
        orig_encode = vc.encode_with_progress

        def spy_encode(src, argv, *a, **kw):
            captured_args.append(list(argv))
            return orig_encode(src, argv, *a, **kw)

        with patch.object(vc, "encode_with_progress", side_effect=spy_encode):
            render_conversion(entry, config, Path(entry["target"]), lambda: False, lambda *_: None)

        argv = captured_args[0]
        self.assertIn("-write_tmcd", argv)
        self.assertEqual(argv[argv.index("-write_tmcd") + 1], "0")

        out_streams = self._probe_streams(Path(entry["target"]))
        out_tmcd = [
            s for s in out_streams
            if s.get("codec_type") == "data" or s.get("codec_tag_string") == "tmcd"
        ]
        self.assertEqual(out_tmcd, [], f"Unexpected data/tmcd streams: {out_tmcd}")


if __name__ == "__main__":
    unittest.main()
