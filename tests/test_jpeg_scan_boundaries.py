"""Exact single-scan JPEG boundary rules used by metadata stripping and verification."""

import unittest

from kim_jpeg_webp_metadata import (
    UnsafeImage, jpeg, selective_jpeg_core, validate_jpeg_scan,
)


def image(entropy):
    return b'\xff\xd8\xff\xda\x00\x02' + entropy


class JpegScanBoundariesTests(unittest.TestCase):
    def test_stuffing_repeated_prefixes_and_restarts_remain_in_scan(self):
        entropy = (
            b'\x11\xff\x00\x22\xff\xff\x00\x33'
            b'\xff\xd0\x44\xff\xff\xd7\x55\xff\xff\xd9'
        )
        source = image(entropy)

        validate_jpeg_scan(source, 6)
        self.assertEqual(jpeg(source), (source, 0))
        self.assertEqual(selective_jpeg_core(source), (source[2:],))

    def test_repeated_prefix_reports_first_marker_byte(self):
        source = image(b'\x11\xff\xff\xda\x00\x02\xff\xd9')

        with self.assertRaisesRegex(
            UnsafeImage, 'unsupported marker in JPEG scan at byte 7$'
        ):
            validate_jpeg_scan(source, 6)

    def test_truncated_prefix_missing_eoi_and_trailing_data(self):
        cases = (
            (b'\x11\xff\xff', 'truncated JPEG scan marker'),
            (b'\x11\x22', 'JPEG EOI missing'),
            (b'\x11\xff\xd9private', 'trailing bytes after JPEG EOI'),
        )
        for entropy, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(UnsafeImage, message):
                    validate_jpeg_scan(image(entropy), 6)

    def test_later_scan_and_metadata_marker_are_rejected(self):
        for marker in (b'\xda', b'\xc4', b'\xe1', b'\xfe'):
            with self.subTest(marker=marker):
                source = image(b'\x11\xff' + marker + b'\x00\x02\xff\xd9')
                with self.assertRaisesRegex(UnsafeImage, 'unsupported marker'):
                    jpeg(source)
                with self.assertRaisesRegex(UnsafeImage, 'unsupported marker'):
                    selective_jpeg_core(source)


if __name__ == '__main__':
    unittest.main()
