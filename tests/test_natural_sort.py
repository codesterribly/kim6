"""Focused regression tests for consolidated natural filename sorting."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/bin"))

import kim_composition
import kim_selection


class NaturalSortTests(unittest.TestCase):

    def test_basic_numeric_ordering(self):
        paths = ["/a/IMG_10.jpg", "/a/IMG_2.jpg", "/a/IMG_1.jpg"]
        self.assertEqual(
            sorted(paths, key=kim_selection.natural_path_key),
            ["/a/IMG_1.jpg", "/a/IMG_2.jpg", "/a/IMG_10.jpg"],
        )

    def test_leading_zeros_are_deterministic(self):
        a = ["/a/IMG_001.jpg", "/a/IMG_01.jpg", "/a/IMG_1.jpg"]
        b = ["/a/IMG_1.jpg", "/a/IMG_001.jpg", "/a/IMG_01.jpg"]
        expected = ["/a/IMG_1.jpg", "/a/IMG_01.jpg", "/a/IMG_001.jpg"]
        self.assertEqual(sorted(a, key=kim_selection.natural_path_key), expected)
        self.assertEqual(sorted(b, key=kim_selection.natural_path_key), expected)

    def test_mixed_case_grouping_and_tie_break(self):
        paths = ["/a/img_1.jpg", "/a/Img_2.jpg", "/a/IMG_1.jpg", "/a/alpha.jpg", "/a/Beta.jpg"]
        self.assertEqual(
            sorted(paths, key=kim_selection.natural_path_key),
            ["/a/alpha.jpg", "/a/Beta.jpg", "/a/IMG_1.jpg", "/a/img_1.jpg", "/a/Img_2.jpg"],
        )

    def test_multiple_numeric_components_and_extensions(self):
        paths = [
            "/a/trip_10_img_1.jpg",
            "/a/trip_2_img_10.avif",
            "/a/trip_2_img_2.png",
            "/a/trip_2_img_2.jpg",
        ]
        self.assertEqual(
            sorted(paths, key=kim_selection.natural_path_key),
            [
                "/a/trip_2_img_2.jpg",
                "/a/trip_2_img_2.png",
                "/a/trip_2_img_10.avif",
                "/a/trip_10_img_1.jpg",
            ],
        )

    def test_unicode_and_superscript_digits_do_not_crash(self):
        paths = ["/a/café_10.jpg", "/a/café_2.jpg", "/a/photo_².jpg", "/a/photo_1.jpg"]
        ordered = sorted(paths, key=kim_selection.natural_path_key)
        self.assertEqual(ordered[:2], ["/a/café_2.jpg", "/a/café_10.jpg"])
        self.assertEqual(set(ordered[2:]), {"/a/photo_1.jpg", "/a/photo_².jpg"})

    def test_identical_basenames_in_different_directories(self):
        paths = ["/dir10/IMG_1.jpg", "/dir2/IMG_1.jpg", "/dir1/IMG_1.jpg"]
        self.assertEqual(
            sorted(paths, key=kim_selection.natural_path_key),
            ["/dir1/IMG_1.jpg", "/dir2/IMG_1.jpg", "/dir10/IMG_1.jpg"],
        )

    def test_large_inventory_no_subprocess(self):
        paths = [f"/set/IMG_{i}.jpg" for i in range(10000, 0, -1)]
        with patch.object(kim_composition, "run_observed", side_effect=AssertionError("subprocess forbidden")):
            ordered = kim_composition._slideshow_order(paths)
        self.assertEqual(ordered[0], "/set/IMG_1.jpg")
        self.assertEqual(ordered[9], "/set/IMG_10.jpg")
        self.assertEqual(ordered[-1], "/set/IMG_10000.jpg")

    def test_slideshow_order_matches_shared_helper(self):
        paths = [
            "/dir10/slide 2.jpg",
            "/dir2/slide 2.jpg",
            "/dir2/slide 10.jpg",
            "/dir2/Slide 1.jpg",
        ]
        self.assertEqual(
            kim_composition._slideshow_order(paths),
            sorted(paths, key=kim_selection.natural_path_key),
        )


if __name__ == "__main__":
    unittest.main()
