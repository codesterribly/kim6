"""Custom HEIF Convert must follow reviewed JPEG auxiliary-loss policy."""

import copy
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

import kim_convert
import kim_image_encoding as enc
import kim_preview as preview

from kim_process import source_token
from test_png_encoder_depth import magick
from test_tiff_encoder_controls import protected_bytes, snapshot


class HeifJpegAuxiliaryTests(unittest.TestCase):

    def test_reviewed_jpeg_auxiliary_derivative(self):
        with tempfile.TemporaryDirectory(
            prefix="kimng-heif-jpeg-auxiliary-"
        ) as directory:

            root = Path(directory)
            base = root / "base.jpg"

            magick(
                "-size", "74x56",
                "gradient:red-blue",
                "-quality", "92",
                base,
            )

            subprocess.run([
                "exiftool", "-overwrite_original",
                "-EXIF:DateTimeOriginal=2026:10:08 13:03:01",
                "-EXIF:Copyright=Regression fixture",
                str(base),
            ], check=True, capture_output=True)

            profile = enc.find_srgb_profile()

            if profile:
                subprocess.run([
                    "exiftool", "-overwrite_original",
                    "-ICC_Profile<=" + profile,
                    str(base),
                ], check=True, capture_output=True)

            original = protected_bytes(base)

            def app(marker, payload):
                return (
                    bytes([255, marker])
                    + struct.pack(">H", len(payload) + 2)
                    + payload
                )

            iso = b"urn:iso:std:iso:ts:21496:-1\x00\x00\x00\x00\x00"
            mpf = b"MPF\x00MM\x00*\x00\x00\x00\x08\x00\x00\x00\x00\x00\x00"

            source = root / "camera.jpg"

            source.write_bytes(
                original[:2]
                + app(226, iso)
                + app(226, mpf)
                + original[2:]
            )

            before = snapshot(source)

            expected_icc = enc.inspect_protected_icc(
                source, source_token(source.lstat())
            )

            # The existing transform safeguard must remain intact.
            with self.assertRaisesRegex(ValueError, "auxiliary"):
                enc.verify_raster_transform_input(source, "JPEG")

            for fmt in ("avif", "heic"):
                with self.subTest(format=fmt):

                    req = kim_convert.parse_convert_args([
                        "--format", fmt,
                        "--heif-quality", "85",
                        "--heif-depth", "10",
                        "--", str(source),
                    ])

                    config = kim_convert._build_convert_config(fmt, req)

                    plan = preview.build_plan(
                        "convert", "create",
                        [str(source)],
                        config,
                        [str(source.with_suffix("." + fmt))],
                    )

                    entry = plan["entries"][0]

                    self.assertEqual(entry["status"], "change", entry)

                    warnings = " ".join(entry["warnings"])

                    self.assertIn("Ultra HDR gain map", warnings)
                    self.assertIn("MPF auxiliary JPEG", warnings)

                    approved = preview.convert_approval_plan(plan)

                    request = dict(
                        operation="convert",
                        policy="create",
                        sources=[str(source)],
                        config=copy.deepcopy(config),
                        destination="",
                    )

                    result = enc.execute_reviewed_image_batch(
                        approved, expected_request=request
                    )

                    self.assertTrue(result[0]["ok"], result)

                    target = Path(approved["entries"][0]["target"])

                    self.assertNotEqual(target, source)
                    self.assertTrue(target.is_file())

                    enc.verify_heif_depth(target, fmt.upper(), "10")

                    self.assertEqual(
                        enc.inspect_protected_icc(
                            target, source_token(target.lstat())
                        ),
                        expected_icc,
                    )

                    from kim_metadata_reader import embedded_fields

                    metadata = enc.heif_portable_metadata(
                        embedded_fields(
                            target, ("-EXIF:all", "-XMP:all", "-n")
                        )
                    )

                    self.assertEqual(
                        metadata.get("ExifIFD:DateTimeOriginal"),
                        ["2026:10:08 13:03:01"],
                    )

                    self.assertEqual(
                        metadata.get("IFD0:Copyright"),
                        ["Regression fixture"],
                    )

                    self.assertEqual(snapshot(source), before)


if __name__ == "__main__":
    unittest.main()
