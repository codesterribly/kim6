"""Reject conversion outputs that silently discard an embedded ICC profile."""

import base64
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from support import Workspace


class ConversionICCLossTests(unittest.TestCase):
    def setUp(self):
        self.magick = shutil.which("magick")
        self.exiftool = shutil.which("exiftool")
        self.adobe = Path("/usr/share/color/icc/colord/AdobeRGB1998.icc")
        if not self.magick or not self.exiftool or not self.adobe.is_file():
            self.skipTest("ImageMagick, ExifTool, and Adobe RGB ICC profile required")

        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.w.env["KIM_POLICY"] = "create"
        self.w.use_real_conversion()
        self.w.use_headless_image_reviews()

        self.ppm = self.w.ppm("input/colors.ppm")
        self.source = self.w.path("input/colors-source.tif")
        subprocess.run(
            [self.magick, str(self.ppm), "-profile", str(self.adobe), str(self.source)],
            check=True, capture_output=True, timeout=20,
        )
        self.assertTrue(self.icc(self.source), "source must have an embedded ICC profile")
        self.before = self.w.observe(self.source)

        self.formats = subprocess.run(
            [self.magick, "-list", "format"],
            check=True, capture_output=True, text=True, timeout=20,
        ).stdout

    def icc(self, path):
        return subprocess.run(
            [self.exiftool, "-b", "-ICC_Profile", str(path)],
            check=True, capture_output=True, timeout=20,
        ).stdout

    def verify_rejection(self, extension, coder):
        if extension == "tiff":
            source = self.w.path("input/colors-source.png")

            subprocess.run(
                [
                    self.magick,
                    str(self.source),
                    "PNG:" + str(source),
                ],
                check=True,
                capture_output=True,
                timeout=20,
            )

            self.assertEqual(
                self.icc(source),
                self.icc(self.source),
            )

            self.source = source
            self.before = self.w.observe(source)
        if not any(
            re.search(r"^\s*" + coder + r"\*?\s", line)
            and len(line.split()) > 2
            and "w" in line.split()[2]
            for line in self.formats.splitlines()
        ):
            self.skipTest(f"ImageMagick {coder} encoder unavailable")

        # Produce valid encoded bytes from the same pixels, but without the
        # Adobe RGB profile. Inject them as a successful encoder result.
        fake_output = self.w.path(f"input/encoder-without-icc.{extension}")
        subprocess.run(
            [self.magick, str(self.ppm), "-strip", str(fake_output)],
            check=True, capture_output=True, timeout=30,
        )
        self.assertFalse(self.icc(fake_output), "injected output must lack ICC")

        self.w.inject_conversion_encoder(
            self.source,
            output_base64=base64.b64encode(
                fake_output.read_bytes()
            ).decode("ascii"),
        )
        destination = self.source.with_suffix(f".{extension}")
        result = self.w.python_action("kim_convert.py", "--format", extension, "--", self.source)

        faults = self.w.conversion_encoder_faults()

        self.assertEqual(len(faults), 1, result.events)

        self.assertEqual(
            Path(faults[0]["source"]),
            self.source,
        )

        self.assertEqual(faults[0]["status"], 0)

        if extension in ("jpg", "png"):
            # These qualified paths can restore a missing
            # compatible profile before publication.
            self.assertEqual(
                result.returncode, 0,
                (result.stderr, result.events),
            )

            self.assertTrue(destination.is_file())

            self.assertEqual(
                self.icc(destination),
                self.icc(self.source),
                "Restored ICC must exactly match the source profile",
            )
        else:
            self.assertNotEqual(
                result.returncode, 0,
                "Silent ICC loss must fail conversion",
            )

            self.assertFalse(
                destination.exists(),
                "ICC-less conversion must not be published",
            )
        self.assertEqual(self.w.observe(self.source), self.before)
        self.assertFalse(list(self.w.root.rglob(".kimng-stage.*")))

    def test_avif_encoder_dropping_icc_fails_closed(self):
        self.verify_rejection("avif", "AVIF")

    def test_heic_encoder_dropping_icc_fails_closed(self):
        self.verify_rejection("heic", "HEIC")

    def test_heif_encoder_dropping_icc_fails_closed(self):
        self.verify_rejection("heif", "HEIC")


    def test_png_encoder_dropping_icc_restores_exact_profile(self):
        self.verify_rejection("png", "PNG")

    def test_webp_encoder_dropping_icc_fails_closed(self):
        self.verify_rejection("webp", "WEBP")


    def test_jpeg_encoder_dropping_icc_restores_exact_profile(self):
        self.verify_rejection("jpg", "JPEG")

    def test_jxl_encoder_dropping_icc_fails_closed(self):
        from unittest.mock import patch
        import kim_image_encoding as encoding
        from kim_preview import build_plan

        if not encoding.reference_jxl_available():
            self.skipTest(
                "Reference JPEG XL utilities unavailable"
            )

        original_profile = self.icc(self.source)

        self.assertTrue(original_profile)

        stage_directory = (
            self.source.parent / ".kimng-stage.jxl-icc"
        )

        stage_directory.mkdir(mode=0o700)

        try:
            stripped = stage_directory / "stripped.png"
            fake_jxl = stage_directory / "stripped.jxl"
            decoded = stage_directory / "decoded.png"
            target = stage_directory / "output.jxl"

            subprocess.run(
                [
                    self.magick,
                    str(self.source),
                    "-strip",
                    str(stripped),
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )

            subprocess.run(
                [
                    shutil.which("cjxl"),
                    str(stripped),
                    str(fake_jxl),
                    "-d", "0",
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )

            subprocess.run(
                [
                    shutil.which("djxl"),
                    str(fake_jxl),
                    str(decoded),
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )

            self.assertNotEqual(
                self.icc(decoded),
                original_profile,
            )

            config = {
                "format": "jxl",
                "jpeg_scan": "",
                "jpeg_optimize": "false",
                "bmp5": "false",
                "strip_metadata": "false",
                "background": "#FFFFFF",
                "directory": str(self.source.parent),
            }

            plan = build_plan(
                "convert",
                "create",
                [str(self.source)],
                config=config,
                seeds=[
                    str(self.source.with_suffix(".jxl"))
                ],
            )

            entry = plan["entries"][0]

            self.assertEqual(
                entry["status"], "change", entry
            )

            category = encoding.classify_conversion_entry(
                entry, plan["config"]
            )

            real_run = encoding.reference_jxl_run
            injected = []

            def reference_run(arguments, timeout):
                if Path(arguments[0]).name == "cjxl":
                    output = Path(arguments[2])

                    self.assertFalse(output.exists())

                    shutil.copyfile(fake_jxl, output)
                    injected.append(output)

                    return subprocess.CompletedProcess(
                        arguments,
                        0,
                        stdout=b"",
                        stderr=b"",
                    )

                return real_run(arguments, timeout)

            with patch.object(
                encoding,
                "reference_jxl_run",
                side_effect=reference_run,
            ):
                with self.assertRaisesRegex(
                    ValueError,
                    r"(?i)(ICC|profile|color|pixel|lossless)",
                ):
                    encoding.encode_reviewed_conversion_entry(
                        entry,
                        target,
                        plan["config"],
                        category=category,
                    )

            self.assertEqual(
                len(injected), 1,
                "The reference encoder fault must be exercised",
            )

            self.assertFalse(
                self.source.with_suffix(".jxl").exists()
            )

            self.assertEqual(
                self.w.observe(self.source),
                self.before,
            )

        finally:
            shutil.rmtree(stage_directory)

    def test_gif_encoder_dropping_icc_fails_closed(self):
        self.verify_rejection("gif", "GIF")

    def test_tiff_encoder_dropping_icc_fails_closed(self):
        self.verify_rejection("tiff", "TIFF")


if __name__ == "__main__":
    unittest.main()
