"""Focused regression tests for qualified DJI MakerNote GPS Remove handling."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "src" / "bin"
if str(BIN) not in sys.path:
    sys.path.insert(0, str(BIN))

import kim_metadata_execution as exec_mod
import kim_preview as preview


class _FakeVerification:
    def __init__(self, *, gps=True):
        self.gps = gps
        self.original = b"orig"
        self.updated = b"upd"

    def verify_encoded(self):
        return None


class DjiGpsMakerNoteRemoveTests(unittest.TestCase):

    def test_padding_and_offset_warning_requires_verified_dji_relocation(self):
        warnings = [
            "[minor] Possibly incorrect maker notes offsets (fix by -456?)",
            "[minor] Unknown APP8 'PADDING' segment",
        ]
        ver = _FakeVerification(gps=True)

        with patch(
            "kim_jpeg_gainmap.inspect_dependent_thumbnail_mpf",
            return_value={"camera": "dji"},
        ):
            with patch.object(
                exec_mod,
                "verified_dji_gps_makernote_relocation",
                return_value=False,
            ):
                self.assertFalse(
                    exec_mod.qualified_dji_gps_padding_warning(warnings, ver)
                )

            with patch.object(
                exec_mod,
                "verified_dji_gps_makernote_relocation",
                return_value=True,
            ):
                self.assertTrue(
                    exec_mod.qualified_dji_gps_padding_warning(warnings, ver)
                )
                self.assertFalse(
                    exec_mod.qualified_dji_gps_padding_warning(
                        [*warnings, "[minor] Some unrelated warning"], ver
                    )
                )

    def test_padding_and_offset_warning_rejects_non_dji_camera(self):
        warnings = ["[minor] Possibly incorrect maker notes offsets (fix by -12?)"]
        ver = _FakeVerification(gps=True)
        with patch(
            "kim_jpeg_gainmap.inspect_dependent_thumbnail_mpf",
            return_value={"camera": "gopro"},
        ):
            self.assertFalse(
                exec_mod.qualified_dji_gps_padding_warning(warnings, ver)
            )

    def test_removal_plan_rejects_makernote_offset_warning_on_non_dji(self):
        if not shutil.which("magick"):
            self.skipTest("magick required")

        with tempfile.TemporaryDirectory(prefix="kimng-dji-mn-") as td:
            img = Path(td) / "plain.jpg"
            subprocess.run(
                ["magick", "-size", "64x48", "xc:#224466", str(img)],
                check=True,
            )

            def fake_embedded(path, tags, warnings=None, structured=True):
                self.assertFalse(structured)
                if warnings is not None:
                    warnings.append(
                        "[minor] Possibly incorrect maker notes offsets (fix by -456?)"
                    )
                return [("File:FileType", "JPEG"), ("GPS:GPSLatitude", 1.0)]

            entry = preview.base_entry(img)
            with patch(
                "kim_metadata_reader.embedded_fields",
                side_effect=fake_embedded,
            ), patch(
                "kim_jpeg_gainmap.inspect_dependent_thumbnail_mpf",
                return_value={},
            ):
                with self.assertRaises(ValueError) as ctx:
                    preview.removal_plan(
                        entry,
                        {"mode": "gps", "remove_ai": "false"},
                    )
            self.assertIn("Possibly incorrect maker notes offsets", str(ctx.exception))

    def test_write_exiftool_rejects_offset_allowance_on_non_dji_jpeg(self):
        if not shutil.which("magick"):
            self.skipTest("magick required")

        with tempfile.TemporaryDirectory(prefix="kimng-dji-mn-") as td:
            root = Path(td)
            src = root / "plain.jpg"
            out = root / "out.jpg"
            subprocess.run(
                ["magick", "-size", "64x48", "xc:#224466", str(src)],
                check=True,
            )
            with self.assertRaises(ValueError) as ctx:
                exec_mod.write_exiftool(
                    src,
                    out,
                    ["-GPS:all="],
                    removal=True,
                    allow_dji_gps_makernote_offset=True,
                )
            self.assertIn("qualified DJI MPF JPEG", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
