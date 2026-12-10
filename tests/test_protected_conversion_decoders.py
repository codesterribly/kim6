"""Regression coverage for protected conversion decoder selection."""

import unittest

from kim_image_encoding import (
    RAW_INPUT_CODERS,
    protected_decoder_operand,
)


class ProtectedConversionDecoderTests(unittest.TestCase):
    def test_mainstream_raw_inputs_use_explicit_decoders(self):
        for coder in sorted(RAW_INPUT_CODERS):
            for suffix in (coder.lower(), coder.upper()):
                with self.subTest(coder=coder, suffix=suffix):
                    self.assertEqual(
                        protected_decoder_operand(
                            "camera." + suffix
                        ),
                        coder + ":-",
                    )

    def test_normal_raster_detection_remains_automatic(self):
        for suffix in (
            "jpg", "jpeg", "png", "webp", "tiff",
            "bmp", "heic", "avif", "jxl", "gif",
        ):
            with self.subTest(suffix=suffix):
                self.assertEqual(
                    protected_decoder_operand(
                        "image." + suffix
                    ),
                    "-",
                )

    def test_ambiguous_raster_inputs_use_explicit_decoders(self):
        for suffix, coder in (
            ("tga", "TGA"),
            ("icb", "TGA"),
            ("vda", "TGA"),
            ("vst", "TGA"),
            ("ico", "ICO"),
            ("cur", "CUR"),
            ("xwd", "XWD"),
        ):
            with self.subTest(suffix=suffix):
                self.assertEqual(
                    protected_decoder_operand(
                        "image." + suffix
                    ),
                    coder + ":-",
                )

    def test_unrecognized_suffix_does_not_select_arbitrary_decoder(self):
        self.assertEqual(
            protected_decoder_operand("image.unknown"),
            "-",
        )


class ConversionGeometryRegressionTests(unittest.TestCase):
    def test_rotated_heic_and_avif_geometry(self):
        from kim_image_encoding import conversion_output_geometry

        for fmt in ("HEIC", "AVIF"):
            for orientation in (
                "LeftTop", "RightTop",
                "RightBottom", "LeftBottom",
            ):
                with self.subTest(
                    format=fmt,
                    orientation=orientation,
                ):
                    self.assertEqual(
                        conversion_output_geometry(
                            6984, 4660, fmt, orientation
                        ),
                        (4660, 6984),
                    )

    def test_ordinary_geometry_is_not_swapped(self):
        from kim_image_encoding import conversion_output_geometry

        self.assertEqual(
            conversion_output_geometry(
                6984, 4660, "PNG", "LeftBottom"
            ),
            (6984, 4660),
        )

    def test_icon_dimensions(self):
        from kim_image_encoding import conversion_output_geometry

        self.assertEqual(
            conversion_output_geometry(
                8160, 6120, "ICO"
            ),
            (256, 192),
        )

        self.assertEqual(
            conversion_output_geometry(
                64, 48, "ICO"
            ),
            (64, 48),
        )

    def test_pdf_page_normalization(self):
        from kim_image_encoding import conversion_geometry_flags

        flags = conversion_geometry_flags("PDF")

        self.assertIn("+repage", flags)
        self.assertIn("-density", flags)
        self.assertIn("72", flags)


class ConversionDisclosureRegressionTests(unittest.TestCase):
    def test_jpeg_transparency_disclosure(self):
        from kim_preview import conversion_impact_warnings

        warnings = conversion_impact_warnings(
            "JPEG",
            {
                "format": "jpg",
                "background": "#FFFFFF",
            },
            {},
            True,
            8,
        )

        self.assertTrue(
            any(
                warning.startswith("Transparency:")
                for warning in warnings
            )
        )

    def test_optional_exif_disclosure(self):
        from kim_preview import conversion_impact_warnings

        warnings = conversion_impact_warnings(
            "JXL",
            {"format": "jxl"},
            {"ExifIFD:DateTimeOriginal": "2026:12:09"},
            False,
            8,
        )

        self.assertTrue(
            any("EXIF" in warning for warning in warnings)
        )

    def test_high_precision_webp_disclosure(self):
        from kim_preview import conversion_impact_warnings

        warnings = conversion_impact_warnings(
            "WEBP",
            {"format": "webp"},
            {},
            True,
            10,
        )

        self.assertTrue(
            any(
                warning.startswith("Color precision:")
                for warning in warnings
            )
        )


class IconContainerRegressionTests(unittest.TestCase):
    def test_icon_container_type_is_verified(self):
        import subprocess
        import tempfile

        from pathlib import Path
        from kim_image_encoding import _verify_encoded_frames

        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "test.ico"

            subprocess.run(
                [
                    "magick",
                    "-size", "64x48",
                    "xc:blue",
                    "ICO:" + str(target),
                ],
                capture_output=True,
                check=True,
                timeout=30,
            )

            _verify_encoded_frames(
                target, "ICO", [(64, 48)]
            )

            with self.assertRaisesRegex(
                ValueError,
                "container type mismatch",
            ):
                _verify_encoded_frames(
                    target, "CUR", [(64, 48)]
                )


class ConversionEncoderAliasTests(unittest.TestCase):
    def test_tif_uses_canonical_tiff_encoder(self):
        from kim_image_encoding import output_coder

        self.assertEqual(output_coder("tif"), "TIFF")
        self.assertEqual(output_coder("tiff"), "TIFF")
        self.assertEqual(output_coder("tiff64"), "TIFF64")


class OptionalConversionMetadataTests(unittest.TestCase):
    def test_explicit_unsupported_metadata_response(self):
        import subprocess
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from kim_metadata_reader import embedded_fields

        unsupported = (
            b'[{"SourceFile":"-",'
            b'"ExifTool:Error":"Unknown file type"}]'
        )

        cases = (
            (1, unsupported, b"", True),
            (2, unsupported, b"", False),
            (1, unsupported, b"Read failure", False),
            (1, b"invalid JSON", b"", False),
            (
                1,
                b'[{"SourceFile":"-","ExifTool:Error":"Corrupt image"}]',
                b"",
                False,
            ),
            (
                1,
                b'[{"SourceFile":"other","ExifTool:Error":"Unknown file type"}]',
                b"",
                False,
            ),
        )

        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "fixture.pam"
            source.write_bytes(b"synthetic fixture")

            for status, stdout, stderr, advisory in cases:
                with self.subTest(
                    status=status,
                    stdout=stdout,
                    stderr=stderr,
                ):
                    result = subprocess.CompletedProcess(
                        [], status, stdout=stdout, stderr=stderr
                    )

                    with patch(
                        "kim_metadata_reader.run_process",
                        return_value=result,
                    ):
                        with self.assertRaises(ValueError):
                            embedded_fields(
                                source, ["-EXIF:all"]
                            )

                        warnings = []

                        if advisory:
                            self.assertEqual(
                                embedded_fields(
                                    source,
                                    ["-EXIF:all"],
                                    warnings=warnings,
                                ),
                                [],
                            )

                            self.assertEqual(
                                warnings,
                                [
                                    "Embedded metadata format is not supported by ExifTool"
                                ],
                            )
                        else:
                            with self.assertRaises(ValueError):
                                embedded_fields(
                                    source,
                                    ["-EXIF:all"],
                                    warnings=warnings,
                                )

                            self.assertEqual(warnings, [])


if __name__ == "__main__":
    unittest.main()
