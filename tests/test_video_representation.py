"""Regression coverage for reviewed video representation preservation."""

import copy
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "src/bin"),
)

import kim_video_convert as convert


class VideoRepresentationTests(unittest.TestCase):

    def setUp(self):
        self.formats = {
            "libsvtav1": {
                "yuv420p",
                "yuv420p10le",
            },
            "libaom-av1": {
                "yuv420p",
                "yuv420p10le",
                "yuv422p10le",
                "yuv444p12le",
            },
            "libx264": {
                "yuv420p",
                "yuv420p10le",
                "yuv422p10le",
            },
            "libx265": {
                "yuv420p",
                "yuv420p10le",
                "yuv422p10le",
                "yuv444p12le",
            },
        }

        self.settings = {
            "codec": "av1",
            "encoder": "libsvtav1",
            "speed": 8,
            "crf": 35,
        }

        self.config = {
            "av1_quality": "balanced",
        }

    def resolve(self, pixel_format, **color):
        return convert.resolve_source_representation(
            dict(pix_fmt=pixel_format, **color),
            self.settings,
            self.config,
            self.formats,
        )

    def test_source_compatible_av1_encoder(self):
        for pixel_format, encoder in (
            ("yuv420p", "libsvtav1"),
            ("yuv420p10le", "libsvtav1"),
            ("yuv422p10le", "libaom-av1"),
            ("yuv444p12le", "libaom-av1"),
        ):
            with self.subTest(pixel_format=pixel_format):
                result = self.resolve(pixel_format)

                self.assertEqual(result["encoder"], encoder)
                self.assertEqual(result["pixel_format"], pixel_format)

    def test_h264_and_hevc_preserve_representation(self):
        for codec in ("libx264", "libx265"):
            with self.subTest(codec=codec):
                self.settings["codec"] = codec
                self.settings["encoder"] = codec

                result = self.resolve("yuv422p10le")

                self.assertEqual(result["encoder"], codec)
                self.assertEqual(
                    result["pixel_format"], "yuv422p10le"
                )

    def test_unavailable_representation_is_blocked(self):
        del self.formats["libaom-av1"]

        with self.assertRaisesRegex(
            ValueError, "No available encoder can preserve"
        ):
            self.resolve("yuv422p10le")

    def test_unknown_representation_is_blocked(self):
        for value in (None, "", "unknown", "none"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(
                    ValueError, "pixel format is unavailable"
                ):
                    self.resolve(value)

    def test_incompatible_custom_speed_is_blocked(self):
        self.config["av1_quality"] = "custom"
        self.settings["speed"] = 12

        with self.assertRaisesRegex(
            ValueError, "AV1 speed for libaom-av1"
        ):
            self.resolve("yuv422p10le")

    def test_unknown_color_signaling_is_not_invented(self):
        result = self.resolve(
            "yuv420p10le",
            color_range="tv",
            color_primaries="unknown",
            color_transfer=None,
        )

        self.assertEqual(
            result["color"],
            {"color_range": "tv"},
        )

    def test_optional_chroma_exception_is_narrow(self):
        del self.formats["libsvtav1"]

        result = self.resolve(
            "yuv420p10le",
            chroma_location="left",
        )

        self.assertTrue(result["optional_chroma_location"])

        for pixel_format, location in (
            ("yuv422p10le", "left"),
            ("yuv420p10le", "center"),
        ):
            with self.subTest(
                pixel_format=pixel_format,
                location=location,
            ):
                result = self.resolve(
                    pixel_format,
                    chroma_location=location,
                )
                self.assertFalse(
                    result["optional_chroma_location"]
                )

    def verification_fixture(self):
        color = {
            "color_range": "pc",
            "color_space": "bt2020nc",
            "color_transfer": "smpte2084",
            "color_primaries": "bt2020",
            "chroma_location": "left",
        }

        settings = self.resolve("yuv420p10le", **color)

        video = {
            "codec_type": "video",
            "codec_name": "av1",
            "pix_fmt": "yuv420p10le",
            "width": 640,
            "height": 360,
            "sample_aspect_ratio": "1:1",
            "display_aspect_ratio": "16:9",
            "nb_frames": "24",
            **color,
        }

        entry = {
            "settings": settings,
            "info": {
                "video": [dict(video)],
                "audio": [],
                "chapters": [],
            },
            "muxer": "mp4",
            "geometry": {
                "output": (640, 360),
                "dar": Fraction(16, 9),
            },
            "duration": 1.0,
        }

        observation = {
            "streams": [video],
            "format": {
                "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
                "duration": "1.0",
            },
            "chapters": [],
        }

        return entry, observation

    def verify(self, entry, observation):
        with (
            patch.object(
                convert, "probe_media",
                return_value=observation,
            ),
            patch.object(
                convert, "run_bounded_process",
                return_value=SimpleNamespace(
                    returncode=0, stderr=b"",
                ),
            ) as decode,
        ):
            convert.verify_conversion(
                entry, Path("test.mp4"), lambda *_: None
            )

            decode.assert_called_once()

    def test_matching_representation_passes(self):
        entry, observation = self.verification_fixture()

        self.verify(entry, observation)

    def test_unapproved_output_changes_are_rejected(self):
        entry, observation = self.verification_fixture()

        changes = (
            ("pix_fmt", "yuv420p"),
            ("pix_fmt", "yuv422p10le"),
            ("color_range", "tv"),
            ("color_space", "bt709"),
            ("color_primaries", "bt709"),
            ("color_transfer", None),
            ("color_transfer", "bt709"),
            ("chroma_location", "center"),
            ("chroma_location", None),
        )

        for field, value in changes:
            with self.subTest(field=field, value=value):
                modified = copy.deepcopy(observation)

                modified["streams"][0][field] = value

                expected = (
                    "pixel format" if field == "pix_fmt"
                    else field.replace("_", " ")
                )

                with (
                    patch.object(
                        convert,
                        "probe_media",
                        return_value=modified,
                    ),
                    patch.object(
                        convert, "run_bounded_process"
                    ) as decode,
                ):
                    with self.assertRaisesRegex(
                        ValueError, expected + " differs"
                    ):
                        convert.verify_conversion(
                            entry,
                            Path("test.mp4"),
                            lambda *_: None,
                        )

                    decode.assert_not_called()

    def test_only_disclosed_chroma_omission_passes(self):
        entry, observation = self.verification_fixture()

        entry["settings"]["encoder"] = "libaom-av1"
        entry["settings"]["optional_chroma_location"] = True

        del observation["streams"][0]["chroma_location"]

        self.verify(entry, observation)

        observation["streams"][0]["chroma_location"] = "center"

        with self.assertRaisesRegex(
            ValueError, "chroma location differs"
        ):
            self.verify(entry, observation)


if __name__ == "__main__":
    unittest.main()
