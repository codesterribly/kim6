"""Regression coverage for proportional JPEG preservation authority."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from kim_jpeg_gainmap import (
    GainMapError,
    hdr_resize_gain_dimensions,
    require_proportional_thumbnail_resize,
)

from kim_recipe_image import planned_geometry


class TestResizePreservationAuthority(unittest.TestCase):
    def test_proportional_geometry_accepts_normal_rounding(self):
        cases = (
            ((5568, 4872), (2784, 2436)),
            ((7808, 4416), (3904, 2208)),
            ((4080, 3072), (1200, 904)),
            ((3072, 4080), (614, 816)),
        )

        for original, target in cases:
            with self.subTest(
                original=original,
                target=target,
            ):
                require_proportional_thumbnail_resize(
                    original, target
                )

    def test_proportional_geometry_refuses_distortion(self):
        with self.assertRaises(GainMapError):
            require_proportional_thumbnail_resize(
                (5568, 4872),
                (1000, 1000),
            )

    def test_proportional_geometry_refuses_empty_dimensions(self):
        with self.assertRaises(GainMapError):
            require_proportional_thumbnail_resize(
                (4080, 3072),
                (0, 100),
            )

    def test_gain_map_preserves_sampling_density(self):
        observed = SimpleNamespace(
            base_header=SimpleNamespace(
                width=3072,
                height=4080,
            ),
            gain_header=SimpleNamespace(
                width=767,
                height=1019,
            ),
        )

        self.assertEqual(
            hdr_resize_gain_dimensions(
                observed, (1536, 2040)
            ),
            (384, 510),
        )

        self.assertEqual(
            hdr_resize_gain_dimensions(
                observed, (614, 816)
            ),
            (153, 204),
        )

    def test_ordinary_jpeg_classification_reuses_observation(self):
        from kim_image_encoding import (
            inspect_jpeg_resize_auxiliary,
        )

        data = b"\xff\xd8\xff\xd9"

        with (
            patch(
                "kim_jpeg_gainmap.protected_read",
                return_value=data,
            ) as reader,
            patch(
                "kim_jpeg_gainmap.scan",
                return_value=(len(data), []),
            ) as scanner,
            patch(
                "kim_samsung_sef.qualify_descriptive_sef_data",
                return_value=b"",
            ) as qualify,
        ):
            result = inspect_jpeg_resize_auxiliary(
                "unused.jpg",
                "50%",
            )

        self.assertEqual(
            result,
            ("ordinary", None, b""),
        )

        reader.assert_called_once()
        scanner.assert_called_once_with(data)

        qualify.assert_called_once_with(
            data,
            end=len(data),
            segments=[],
        )

    def test_authoritative_resize_geometry(self):
        self.assertEqual(
            tuple(planned_geometry(
                3072, 4080, "50%"
            )),
            (1536, 2040),
        )

        self.assertEqual(
            tuple(planned_geometry(
                4080, 3072, "1200x1200"
            )),
            (1200, 904),
        )


if __name__ == "__main__":
    unittest.main()
