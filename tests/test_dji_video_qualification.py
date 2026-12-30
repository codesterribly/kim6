"""Focused regression tests for DJI Osmo Action 6 video telemetry handling."""

import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "bin"))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from kim_video_audio import (
    audio_review_values,
    build_audio_plan,
    render_audio,
    unsupported_mute_data_streams,
    validated_mute_omission_indices,
)
from kim_video_convert import build_conversion_plan
from kim_video_workflow import selected_sources


def _make_source_record(path, streams):
    record = selected_sources([str(path)])[0]
    video = [s for s in streams if s.get("codec_type") == "video"]
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    record["info"] = {
        "identity": record["identity"],
        "streams": streams,
        "video": video,
        "audio": audio,
        "chapters": [],
        "container": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "7.978667"},
        "duration": 7.978667,
    }
    return record


def _dji_action6_streams():
    return [
        {
            "index": 0,
            "codec_type": "video",
            "codec_name": "hevc",
            "codec_tag_string": "hvc1",
            "width": 1920,
            "height": 1080,
            "pix_fmt": "yuv420p10le",
            "color_range": "tv",
            "color_space": "bt709",
            "color_transfer": "bt709",
            "color_primaries": "bt709",
            "chroma_location": "left",
            "disposition": {"attached_pic": 0},
        },
        {
            "index": 1,
            "codec_type": "audio",
            "codec_name": "aac",
            "codec_tag_string": "mp4a",
        },
        {
            "index": 2,
            "codec_type": "data",
            "codec_name": None,
            "codec_tag_string": "djmd",
            "tags": {"handler_name": "CAM meta"},
        },
        {
            "index": 3,
            "codec_type": "data",
            "codec_name": None,
            "codec_tag_string": "dbgi",
            "tags": {"handler_name": "CAM dbgi"},
        },
        {
            "index": 4,
            "codec_type": "data",
            "codec_name": None,
            "codec_tag_string": "tmcd",
            "tags": {"handler_name": "TimeCodeHandler"},
        },
        {
            "index": 5,
            "codec_type": "video",
            "codec_name": "mjpeg",
            "codec_tag_string": "[0][0][0][0]",
            "width": 1280,
            "height": 720,
            "pix_fmt": "yuvj420p",
            "disposition": {"attached_pic": 1},
        },
    ]


class DjiVideoQualificationTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="kimng-dji-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "clip.mp4"
        self.source.write_bytes(b"placeholder")
        self.dest = self.root / "out"
        self.dest.mkdir()

    def test_unsupported_mute_data_streams_detects_dji_and_tmcd_tracks(self):
        info = {"streams": _dji_action6_streams()}
        for muxer in ("mp4", "mov", "3gp", "3g2"):
            self.assertEqual(
                unsupported_mute_data_streams(info, muxer),
                ["djmd", "dbgi", "tmcd"],
            )
        self.assertEqual(unsupported_mute_data_streams(info, "matroska"), [])

    def test_mute_plan_allows_reviewed_omission_of_dji_data_streams(self):
        record = _make_source_record(self.source, _dji_action6_streams())
        config = {
            "mode": "mute",
            "format": "m4a",
            "naming": {"position": "suffix", "extract": "audio", "mute": "muted"},
        }
        entry = build_audio_plan([record], config, str(self.dest))[0]
        self.assertEqual(entry["status"], "change", entry)
        self.assertTrue(entry["omit_unsupported_data"])
        self.assertEqual(
            [s.get("codec_tag_string") for s in entry["omitted_streams"]],
            ["djmd", "dbgi", "tmcd"],
        )
        for tag in ("data (dbgi)", "data (djmd)", "data (tmcd)"):
            self.assertIn(tag, entry["detail"])
        self.assertEqual(
            entry["warning"],
            "Warning: 3 auxiliary data streams will be omitted. "
            "Video quality will remain unchanged.",
        )
        self.assertIn("Retained attached picture(s): 1.", entry["detail"])
        values = audio_review_values(entry, config)
        self.assertEqual(values[1], "1 → 0")
        self.assertEqual(values[2], "HEVC")
        self.assertEqual(values[5], "Remove audio")
        self.assertEqual(values[6], "Ready")

    def test_mute_plan_allows_standard_mp4_without_data_streams(self):
        streams = [s for s in _dji_action6_streams() if s["codec_type"] != "data"]
        record = _make_source_record(self.source, streams)
        config = {
            "mode": "mute",
            "format": "m4a",
            "naming": {"position": "suffix", "extract": "audio", "mute": "muted"},
        }
        entry = build_audio_plan([record], config, str(self.dest))[0]
        self.assertEqual(entry["status"], "change", entry)

    def test_convert_plan_discloses_specific_omitted_streams_and_10bit_color(self):
        record = _make_source_record(self.source, _dji_action6_streams())
        config = {
            "mode": "convert",
            "codec": "libx265",
            "size": "hd720",
            "container": "orig",
            "crf": "23",
            "av1_quality": None,
            "custom_crf": "30",
            "custom_speed": "7",
            "capabilities": frozenset({"libx265"}),
            "naming": {"position": "suffix", "affix": "transcoded"},
        }
        entry = build_conversion_plan([record], config, str(self.dest))[0]
        self.assertEqual(entry["status"], "change", entry)
        self.assertEqual(entry["settings"]["pixel_format"], "yuv420p10le")
        self.assertEqual(
            entry["settings"]["color"],
            {
                "color_range": "tv",
                "color_space": "bt709",
                "color_transfer": "bt709",
                "color_primaries": "bt709",
                "chroma_location": "left",
            },
        )
        self.assertIn("data (dbgi)", entry["detail"])
        self.assertIn("data (djmd)", entry["detail"])
        self.assertIn("data (tmcd)", entry["detail"])
        self.assertIn("video (attached picture)", entry["detail"])

    def test_validated_mute_omission_indices_rejects_tampering(self):
        record = _make_source_record(self.source, _dji_action6_streams())
        config = {
            "mode": "mute",
            "format": "m4a",
            "naming": {"position": "suffix", "extract": "audio", "mute": "muted"},
        }
        base = build_audio_plan([record], config, str(self.dest))[0]
        self.assertEqual(validated_mute_omission_indices(base), [2, 3, 4])

        # Inconsistent flag
        bad_flag = dict(base, omit_unsupported_data=False)
        with self.assertRaises(ValueError):
            validated_mute_omission_indices(bad_flag)

        # Missing required unsupported stream
        missing = dict(base, omitted_streams=base["omitted_streams"][:-1])
        with self.assertRaises(ValueError):
            validated_mute_omission_indices(missing)

        # Duplicate index
        dup = dict(base, omitted_streams=[*base["omitted_streams"], base["omitted_streams"][0]])
        with self.assertRaises(ValueError):
            validated_mute_omission_indices(dup)

        # Unauthorized compatible stream (attached picture index 5)
        unauth = dict(
            base,
            omitted_streams=[*base["omitted_streams"], _dji_action6_streams()[5]],
        )
        with self.assertRaises(ValueError):
            validated_mute_omission_indices(unauth)

        # Boolean/invalid index
        bad_idx = dict(base, omitted_streams=[dict(base["omitted_streams"][0], index=True)])
        with self.assertRaises(ValueError):
            validated_mute_omission_indices(bad_idx)

        # Tampered codec tag
        bad_tag = dict(base, omitted_streams=[dict(base["omitted_streams"][0], codec_tag_string="evil")])
        with self.assertRaises(ValueError):
            validated_mute_omission_indices(bad_tag)

    def test_render_audio_maps_exact_exclusions_not_video_only(self):
        from unittest.mock import patch
        import kim_video_audio as va

        record = _make_source_record(self.source, _dji_action6_streams())
        config = {
            "mode": "mute",
            "format": "m4a",
            "naming": {"position": "suffix", "extract": "audio", "mute": "muted"},
        }
        entry = build_audio_plan([record], config, str(self.dest))[0]
        captured = []

        def fake_encode(src, arguments, **kwargs):
            captured.append(list(arguments))
            raise RuntimeError("stop-before-exec")

        with patch.object(va, "encode_with_progress", side_effect=fake_encode):
            with self.assertRaisesRegex(RuntimeError, "stop-before-exec"):
                render_audio(entry, config, self.dest / "out.mp4", lambda: False, lambda *_: None)

        argv = captured[0]
        self.assertIn("-map", argv)
        # Ensure we map all streams minus audio and exact approved indices, never 0:v.
        self.assertNotIn("0:v", argv)
        pairs = [(argv[i], argv[i + 1]) for i in range(len(argv) - 1) if argv[i] == "-map"]
        self.assertEqual(
            pairs,
            [("-map", "0"), ("-map", "-0:a"), ("-map", "-0:2"), ("-map", "-0:3"), ("-map", "-0:4")],
        )
        self.assertIn("-write_tmcd", argv)
        self.assertIn("+faststart+write_colr", argv)

        # Non-MP4 muxer must not blindly receive MP4-only flags.
        captured.clear()
        mov_entry = dict(entry, muxer="mov")
        with patch.object(va, "encode_with_progress", side_effect=fake_encode):
            with self.assertRaisesRegex(RuntimeError, "stop-before-exec"):
                render_audio(mov_entry, config, self.dest / "out.mov", lambda: False, lambda *_: None)
        self.assertNotIn("-write_tmcd", captured[0])
        self.assertNotIn("+faststart+write_colr", captured[0])


if __name__ == "__main__":
    unittest.main()
