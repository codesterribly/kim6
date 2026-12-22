import os
from pathlib import Path
import tempfile
import unittest

from kim_selection import (
    require_raster_action_header,
    require_raster_action_source,
)
from kim_recipe_core import RecipeError, require_recipe_raster_source


class LayeredActionBoundaryTests(unittest.TestCase):
    def test_layered_signatures_are_blocked(self):
        for header in (b"8BPS\\x00\\x01", b"8BPS\\x00\\x02",
                       b"gimp xcf v001\\x00"):
            with self.subTest(header=header):
                with self.assertRaisesRegex(ValueError, "Convert"):
                    require_raster_action_header(header)

    def test_raster_signatures_are_allowed(self):
        for header in (b"\\xff\\xd8\\xff", b"\\x89PNG\\r\\n\\x1a\\n",
                       b"RIFFxxxxWEBP"):
            require_raster_action_header(header)

    def test_content_controls_eligibility(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "misleading.jpg"
            path.write_bytes(b"8BPS\\x00\\x01" + bytes(32))
            before = path.stat()
            with self.assertRaisesRegex(ValueError, "Convert"):
                require_raster_action_source(path)
            after = path.stat()
            self.assertEqual(before.st_atime_ns, after.st_atime_ns)
            self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)
            self.assertEqual(before.st_ctime_ns, after.st_ctime_ns)

            path = Path(directory) / "misleading.psd"
            path.write_bytes(b"\\xff\\xd8\\xff" + bytes(32))
            require_raster_action_source(path)

    def test_recipe_conversion_remains_available(self):
        recipe = {"steps": [{"op": "image.convert"}]}
        require_recipe_raster_source(recipe, "/nonexistent")

    def test_recipe_pixel_edits_are_blocked(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source"
            path.write_bytes(b"gimp xcf v001\\x00" + bytes(32))
            for op in ("image.resize", "image.crop", "image.rotate",
                       "image.flip", "image.compress", "image.overlay"):
                with self.subTest(op=op):
                    recipe = {"steps": [{"op": op}]}
                    with self.assertRaisesRegex(RecipeError, "Convert"):
                        require_recipe_raster_source(recipe, path)

    def test_disabled_recipe_step_does_not_block(self):
        recipe = {"steps": [
            {"op": "image.resize", "enabled": False},
            {"op": "image.convert"},
        ]}
        require_recipe_raster_source(recipe, "/nonexistent")


if __name__ == "__main__":
    unittest.main()
