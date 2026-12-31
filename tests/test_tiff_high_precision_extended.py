"""Focused Assignment 81 regression tests for extended 32-bit TIFF layouts."""

import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from kim_image_encoding import (
    _encode_high_precision_tiff,
    qualify_tiff_recompression,
    tiff_predictor_options,
)
from kim_process import source_token
from kim_tiff_verify import UnsupportedTIFF, recompression_pages


def _write_32bit_tiff(path, width, height, channels, sample_fmt, payload,
                      *, photometric, orientation=1, extra_samples=None):
    entries = [
        (256, 4, 1, width),
        (257, 4, 1, height),
        (258, 3, channels, 32 if channels == 1 else "BITS"),
        (259, 3, 1, 1),  # Uncompressed
        (262, 3, 1, photometric),
        (273, 4, 1, "STRIP"),
        (274, 3, 1, orientation),
        (277, 3, 1, channels),
        (278, 4, 1, height),
        (279, 4, 1, len(payload)),
        (339, 3, channels, sample_fmt if channels == 1 else "SFMT"),
    ]
    if extra_samples is not None:
        entries.append((338, 3, 1, extra_samples))
    entries.sort(key=lambda item: item[0])

    ifd_offset = 8
    ifd_size = 2 + 12 * len(entries) + 4
    extra_offset = ifd_offset + ifd_size
    extra = bytearray()
    bits_offset = sfmt_offset = None
    if channels > 1:
        bits_offset = extra_offset + len(extra)
        extra.extend(struct.pack("<" + "H" * channels, *([32] * channels)))
        sfmt_offset = extra_offset + len(extra)
        extra.extend(struct.pack("<" + "H" * channels, *([sample_fmt] * channels)))
    strip_offset = extra_offset + len(extra)

    ifd = bytearray(struct.pack("<H", len(entries)))
    for tag, typ, cnt, val in entries:
        if val == "STRIP":
            val = strip_offset
        elif val == "BITS":
            val = bits_offset
        elif val == "SFMT":
            val = sfmt_offset
        ifd.extend(struct.pack("<HHII", tag, typ, cnt, val))
    ifd.extend(struct.pack("<I", 0))

    path.write_bytes(
        b"II*\x00" + struct.pack("<I", ifd_offset) + bytes(ifd) + bytes(extra) + payload
    )


@unittest.skipUnless(
    shutil.which("vips") and shutil.which("tiffinfo"),
    "libvips and tiffinfo are required",
)
class HighPrecisionTIFFExtendedTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="kimng-tiff32-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def _raw_samples(self, sample_fmt, channels):
        if sample_fmt == 1:
            base = [0, 65536, 2**31, 2**32 - 1, 1, 100000, 999999, 123456789]
            fmt = "<I"
        elif sample_fmt == 2:
            base = [-(2**31), -1, 0, 2**31 - 1, -100000, 42, -999999, 123456789]
            fmt = "<i"
        else:
            base = [-2.5, 0.0, 1.5, 100.25, 0.12345679, -1000.0, 3.1415927, 42.0]
            fmt = "<f"
        values = []
        for idx, val in enumerate(base):
            for ch in range(channels):
                values.append(val if sample_fmt != 3 else val * (1.0 + 0.1 * ch))
        return struct.pack(fmt[0] + fmt[1] * len(values), *values)

    def test_rgb_rgba_and_oriented_32bit_roundtrip(self):
        cases = (
            ("rgb_u32", 3, 1, 2, 1, None, "zip"),
            ("rgba_u32", 4, 1, 2, 6, 2, "lzw"),
            ("rgb_i32", 3, 2, 2, 3, None, "zip"),
            ("rgba_i32", 4, 2, 2, 6, 2, "none"),
            ("rgb_f32", 3, 3, 2, 6, None, "zip"),
            ("rgba_f32", 4, 3, 2, 8, 2, "lzw"),
            ("gray_f32_rot", 1, 3, 1, 6, None, "zip"),
        )
        for name, channels, sfmt, photometric, orient, extra, mode in cases:
            with self.subTest(case=name, mode=mode):
                src = self.root / f"{name}.tiff"
                dst = self.root / f"{name}_{mode}.tiff"
                payload = self._raw_samples(sfmt, channels)
                _write_32bit_tiff(
                    src, 4, 2, channels, sfmt, payload,
                    photometric=photometric, orientation=orient, extra_samples=extra,
                )
                src_id = source_token(src.lstat())
                config = {"format": "tiff", "tiff_compression": mode, "tiff_predictor": "auto"}
                pages = qualify_tiff_recompression(src, src_id, 1, (4, 2), config=config)
                _encode_high_precision_tiff(src, src_id, dst, pages, config, timeout=30)

                # Source stays unchanged.
                self.assertEqual(src_id, source_token(src.lstat()))

                # Verify independent tiffinfo tags.
                info = subprocess.run(
                    ["tiffinfo", str(dst)], check=True, capture_output=True, text=True, timeout=15,
                ).stdout
                self.assertIn("Bits/Sample: 32", info)
                self.assertIn(f"Samples/Pixel: {channels}", info)
                if extra == 2:
                    self.assertIn("unassoc-alpha", info)
                expected_sfmt = {
                    1: "unsigned integer",
                    2: "signed integer",
                    3: "IEEE floating point",
                }[sfmt]
                self.assertIn(expected_sfmt, info)
                expected_comp = {"none": "None", "lzw": "LZW", "zip": "AdobeDeflate"}[mode]
                self.assertIn(f"Compression Scheme: {expected_comp}", info)

    def test_fail_closed_cases(self):
        # Associated alpha (extra=1) must be rejected.
        src_assoc = self.root / "assoc.tiff"
        payload = self._raw_samples(3, 4)
        _write_32bit_tiff(src_assoc, 4, 2, 4, 3, payload, photometric=2, extra_samples=1)
        with self.assertRaises(UnsupportedTIFF):
            recompression_pages(
                src_assoc, source_token(src_assoc.lstat()), allow_high_precision=True,
            )

        # Predictor=2 on Zstd/LZMA and predictor=3 on ImageMagick Q16 remain rejected.
        for comp in ("zstd", "lzma"):
            with self.assertRaises(ValueError):
                tiff_predictor_options(comp, "2")
        with self.assertRaises(ValueError):
            tiff_predictor_options("lzw", "3")


if __name__ == "__main__":
    unittest.main()
