"""Focused Assignment 82 regression tests for DDS integration in authored Recipes."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from kim_image_encoding import DDS_COMPRESSION_CHOICES, verify_dds_output
from kim_process import source_token
from kim_recipe_image import CONVERT_OPTIONS, FORMATS, ImageHandler, PIXEL_EXPORTS
from kim_recipe_core import RecipeError


@unittest.skipUnless(
    shutil.which("magick"),
    "ImageMagick is required",
)
class DDSRecipeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="kimng-dds-recipe-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.handler = ImageHandler()

    def make_png(self, name, size="16x12", alpha=False):
        path = self.root / name
        args = ["magick", "-size", size, "gradient:red-blue"]
        if alpha:
            args += ["-alpha", "set", "-channel", "A", "-evaluate", "set", "75%", "+channel"]
        args += ["-depth", "8", f"PNG{'32' if alpha else '24'}:{path}"]
        subprocess.run(args, check=True, capture_output=True, timeout=15)
        return path

    def dds_recipe_step(self, mode="dxt"):
        return {
            "op": "image.convert",
            "format": "dds",
            "quality": None,
            "jp2_mode": "lossless",
            "tiff_compression": "zip",
            "tiff_predictor": "auto",
            "dds_compression": mode,
            "depth": "preserve",
            "jpeg_progressive": False,
            "jpeg_optimize": False,
            "webp_mode": "auto",
            "jxl_mode": "auto",
            "jxl_effort": 7,
        }

    def test_schema_choices_summary_and_validation(self):
        self.assertIn("dds", FORMATS)
        self.assertIn("dds", PIXEL_EXPORTS)
        self.assertEqual(CONVERT_OPTIONS["dds_compression"], "dxt")

        defs = self.handler.operation_definitions()["image.convert"]["parameters"]["dds_compression"]
        expected = tuple(value for _, value in DDS_COMPRESSION_CHOICES)
        self.assertEqual(defs["choices"], expected)

        # Valid modes pass validation and produce accurate summaries.
        for mode, label in (("dxt", "DXT1/DXT5"), ("none", "uncompressed")):
            step = self.dds_recipe_step(mode)
            self.handler.validate_step(step)
            summary = self.handler.step_label(step)
            self.assertIn("DDS", summary)
            self.assertIn(label, summary)

        # Unqualified / invalid DDS modes must be rejected.
        for bad_mode in ("dxt3", "bc4", "bc5", "bc7", "unknown", ""):
            with self.subTest(bad_mode=bad_mode):
                with self.assertRaises(RecipeError):
                    self.handler.validate_step(self.dds_recipe_step(bad_mode))

    def test_opaque_and_alpha_dds_recipe_roundtrip(self):
        cases = (
            ("opaque_dxt.png", "16x12", False, "dxt"),
            ("opaque_none.png", "15x11", False, "none"),
            ("alpha_dxt.png", "16x12", True, "dxt"),
            ("alpha_none.png", "15x11", True, "none"),
        )
        for name, size, alpha, mode in cases:
            with self.subTest(case=name):
                src = self.make_png(name, size=size, alpha=alpha)
                before = source_token(src.lstat())
                steps = [self.dds_recipe_step(mode)]
                state = self.handler.plan(src, steps, 1)
                self.assertEqual(state["format"], "dds")
                self.assertEqual(state["dds_settings"], (mode, alpha))
                self.assertEqual(state["extension"], "dds")

                out = self.root / f"{src.stem}.dds"
                self.handler.execute(src, out, steps, state)
                self.handler.verify(out, state)

                # Independent DDS header & payload verification.
                w, h = map(int, size.split("x"))
                verify_dds_output(out, (w, h), alpha=alpha, compression=mode)

                # Derivative-only: source remains unchanged.
                self.assertEqual(before, source_token(src.lstat()))

    def test_non_preserve_depth_rejected(self):
        src = self.make_png("depth.png", "16x12", alpha=False)
        step = self.dds_recipe_step("dxt")
        step["depth"] = "16"
        with self.assertRaisesRegex(RecipeError, "preserved input depth"):
            self.handler.plan(src, [step], 1)


if __name__ == "__main__":
    unittest.main()
