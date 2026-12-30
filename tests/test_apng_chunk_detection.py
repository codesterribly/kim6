"""APNG control must be a PNG chunk type, not incidental metadata bytes."""

import struct
import unittest
import zlib

from support import Workspace


def png_chunk(kind, data):
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    )


def insert_after_ihdr(path, *chunks):
    image = path.read_bytes()
    if (
        not image.startswith(b"\x89PNG\r\n\x1a\n")
        or image[12:16] != b"IHDR"
    ):
        raise ValueError("not a PNG fixture with IHDR first")

    end = 8 + 12 + int.from_bytes(image[8:12], "big")
    path.write_bytes(image[:end] + b"".join(chunks) + image[end:])


class ApngChunkDetectionTests(unittest.TestCase):

    def setUp(self):
        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.source = self.w.png("input/still.png")

    def probe(self, mode):
        import os
        from kim_process import (
            open_inspection_fd,
            _apng_result,
        )

        fd = open_inspection_fd(self.source)

        try:
            return _apng_result(fd, mode)
        finally:
            os.close(fd)

    def test_owning_apng_probe_closes_descriptors_on_success_and_failure(self):
        import errno
        import os
        from unittest.mock import patch

        from kim_process import (
            PNGInspectionError, ProcessCancelled, has_apng_control_chunk,
            open_inspection_fd,
        )

        broken = self.source.with_name("truncated.png")
        broken.write_bytes(b"\x89PNG\r\n\x1a\n")
        os.utime(self.source, ns=(1_000_000_000, 2_000_000_000))
        before = self.source.stat()
        for _ in range(64):
            fd = open_inspection_fd(self.source)
            self.assertFalse(has_apng_control_chunk(fd))
            with self.assertRaises(OSError) as closed:
                os.fstat(fd)
            self.assertEqual(closed.exception.errno, errno.EBADF)

        for path, error in ((broken, PNGInspectionError), (self.source, ProcessCancelled)):
            fd = open_inspection_fd(path)
            if error is ProcessCancelled:
                with patch("kim_process._apng_control", side_effect=ProcessCancelled("cancelled")):
                    with self.assertRaises(error):
                        has_apng_control_chunk(fd)
            else:
                with self.assertRaises(error):
                    has_apng_control_chunk(fd)
            with self.assertRaises(OSError) as closed:
                os.fstat(fd)
            self.assertEqual(closed.exception.errno, errno.EBADF)
        after = self.source.stat()
        self.assertEqual((after.st_atime_ns, after.st_mtime_ns, after.st_ctime_ns),
                         (before.st_atime_ns, before.st_mtime_ns, before.st_ctime_ns))

    def test_png_text_value_containing_acTL_is_not_animation(self):
        insert_after_ihdr(
            self.source,
            png_chunk(
                b"tEXt",
                b"Description\x00not an animation; acTL is in metadata",
            ),
        )

        result = self.probe("has-apng")

        self.assertIsNone(result)

    def test_real_chunk_type_is_found_after_text_with_same_marker(self):
        insert_after_ihdr(
            self.source,
            png_chunk(
                b"tEXt",
                b"Comment\x00acTL appears before the true chunk",
            ),
            png_chunk(b"acTL", struct.pack(">II", 2, 3)),
        )

        result = self.probe("apng-plays")

        self.assertEqual(result, 3)

    def test_control_chunk_after_image_data_is_not_apng(self):
        image = self.source.read_bytes()
        iend = image.rfind(b"\x00\x00\x00\x00IEND")

        self.assertGreater(iend, 0)

        self.source.write_bytes(
            image[:iend]
            + png_chunk(b"acTL", struct.pack(">II", 2, 3))
            + image[iend:]
        )

        result = self.probe("has-apng")

        self.assertIsNone(result)


    def test_actl_after_large_metadata_chunk_is_detected(self):
        # A valid ancillary PNG chunk may exceed one megabyte.
        insert_after_ihdr(
            self.source,
            png_chunk(b"tEXt", b"Comment\\x00" + b"x" * 1_100_000),
            png_chunk(b"acTL", struct.pack(">II", 2, 3)),
        )

        result = self.probe("apng-offset")
        self.assertGreater(result, 1_048_576)

        result = self.probe("apng-plays")
        self.assertEqual(result, 3)

    def test_large_metadata_text_containing_actl_stays_still(self):
        insert_after_ihdr(
            self.source,
            png_chunk(
                b"tEXt",
                b"Comment\\x00" + b"x" * 1_100_000 + b"acTL",
            ),
        )

        result = self.probe("has-apng")

        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
