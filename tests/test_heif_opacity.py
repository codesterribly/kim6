import shutil
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from kim_image_encoding import qualify_heif_source
from kim_process import source_token


def png(path, depth, alpha):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))
    row = (bytes((20, 40, 60, 255, 70, 90, 110, alpha)) if depth == 8
           else struct.pack(">8H", 0x1234, 0x5678, 0xabcd, 65535,
                            0x4321, 0x9876, 0x2345, alpha))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, depth, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\0" + row)) + chunk(b"IEND", b"")
    )


@unittest.skipUnless(shutil.which("magick"), "ImageMagick required")
class HeifOpacityTests(unittest.TestCase):
    def test_opaque_alpha(self):
        with tempfile.TemporaryDirectory() as tmp, patch("kim_image_encoding.heif_backend"):
            for depth in (8, 16):
                path = Path(tmp) / f"opaque{depth}.png"
                png(path, depth, (1 << depth) - 1)
                self.assertEqual(
                    qualify_heif_source(path, source_token(path.lstat()),
                                        "PNG", "HEIC", b"", "10"),
                    (depth, False),
                )

    def test_real_transparency(self):
        with tempfile.TemporaryDirectory() as tmp, patch("kim_image_encoding.heif_backend"):
            path = Path(tmp) / "transparent.png"
            png(path, 8, 128)
            token = source_token(path.lstat())
            self.assertEqual(qualify_heif_source(path, token, "PNG", "AVIF", b"", "8"),
                             (8, True))
            with self.assertRaisesRegex(ValueError, "Alpha preservation"):
                qualify_heif_source(path, token, "PNG", "HEIC", b"", "8")
