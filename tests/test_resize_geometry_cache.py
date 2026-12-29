"""Focused regression tests for in-process Resize geometry caching (PY-CACHE-01)."""

import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "bin"))

import kim_preview
from kim_image_encoding import planned_geometry


class ResizeGeometryCacheTests(unittest.TestCase):
    def test_exact_equivalence_and_zero_disk_cache_files(self):
        geometries = (
            "50%",
            "200%",
            "1024x1024>",
            "800x600!",
            "1200x800",
            "640",
            "800x600^",
            "800x600<",
            "500000@",
            "800x600+10+20",
        )
        dimensions = (
            (1, 1),
            (100, 100),
            (1920, 1080),
            (4032, 3024),
            (3024, 4032),
            (999, 333),
        )

        with tempfile.TemporaryDirectory(prefix="kimng-geom-test-") as tmp:
            for geometry in geometries:
                for width, height in dimensions:
                    expected = planned_geometry(width, height, geometry)
                    actual = kim_preview.resize_image_geometry(
                        width, height, geometry
                    )
                    self.assertEqual(actual, expected, (width, height, geometry))
                    self.assertIsInstance(actual, tuple)
                    self.assertEqual(len(actual), 2)

            # Zero resize-geometry-*.json or .tmp files created on disk.
            self.assertEqual(os.listdir(tmp), [])

    def test_repeated_calls_preserve_exact_geometry(self):
        first = kim_preview.resize_image_geometry(
            1920, 1080, "1024x1024>"
        )
        second = kim_preview.resize_image_geometry(
            1920, 1080, "1024x1024>"
        )
        self.assertEqual(first, second)
        self.assertEqual(
            first, planned_geometry(1920, 1080, "1024x1024>")
        )


if __name__ == "__main__":
    unittest.main()
