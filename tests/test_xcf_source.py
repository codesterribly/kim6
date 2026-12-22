"""Qualified XCF header and protected-rendering contracts."""

import hashlib
import os
from pathlib import Path
import struct
import tempfile
import unittest

from kim_process import open_inspection_fd
from kim_xcf_source import (
    XCFError,
    inspect,
    normalize,
    parse_header,
)


def header(
    width=2048,
    height=2048,
    base_type=0,
    precision=150,
    version=11,
):
    return (
        b"gimp xcf "
        + f"v{version:03d}".encode()
        + b"\x00"
        + struct.pack(
            ">IIII",
            width,
            height,
            base_type,
            precision,
        )
    )


def signature(path):
    with os.fdopen(open_inspection_fd(path), "rb") as stream:
        info = os.fstat(stream.fileno())
        return (
            info.st_size,
            info.st_atime_ns,
            info.st_mtime_ns,
            info.st_ctime_ns,
            hashlib.file_digest(stream, "sha256").hexdigest(),
        )


class XCFHeaderTests(unittest.TestCase):

    def test_content_based_recognition(self):
        self.assertEqual(
            parse_header(header()),
            (2048, 2048, 11, 150),
        )

        self.assertIsNone(parse_header(b"8BPS" + bytes(30)))

    def test_truncated_header_rejected(self):
        with self.assertRaises(XCFError):
            parse_header(b"gimp xcf v011\x00")

    def test_version_is_delegated_to_native_renderer(self):
        for version in (0, 1, 2, 3, 4, 5, 6, 11, 12, 22, 26, 99):
            with self.subTest(version=version):
                data = header(version=version)
                if version == 0:
                    data = b"gimp xcf file\x00" + data[14:]
                elif version == 4:
                    data = data[:26] + struct.pack(">I", 0)

                self.assertEqual(
                    parse_header(data), (2048, 2048, version, 150)
                )

    def test_legacy_header_needs_no_precision_field(self):
        data = b"gimp xcf file\x00" + struct.pack(">III", 20, 30, 0)
        self.assertEqual(parse_header(data), (20, 30, 0, 150))

    def test_invalid_version_header_rejected(self):
        with self.assertRaises(XCFError):
            parse_header(b"gimp xcf nope\x00" + bytes(16))

    def test_modern_precision_header_required(self):
        with self.assertRaises(XCFError):
            parse_header(header(version=22)[:26])

    def test_unqualified_precision_rejected(self):
        with self.assertRaises(XCFError):
            parse_header(header(precision=999))

    def test_unqualified_color_model_rejected(self):
        with self.assertRaises(XCFError):
            parse_header(header(base_type=3))

    def test_resource_limits(self):
        for dimensions in (
            (0, 100),
            (100, 0),
            (16001, 100),
            (10000, 10000),
        ):
            with self.subTest(dimensions=dimensions):
                with self.assertRaises(XCFError):
                    parse_header(header(*dimensions))

    def test_protected_inspection(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "document.bin"
            source.write_bytes(header())

            os.utime(source, ns=(10**18, 15 * 10**17))
            before = signature(source)

            self.assertEqual(
                inspect(source), (2048, 2048, 11, 150)
            )
            self.assertEqual(signature(source), before)


class XCFNativeTests(unittest.TestCase):

    def test_real_native_render_preserves_source(self):
        fixture = os.environ.get("KIMNG_XCF_TEST_FIXTURE")

        if not fixture:
            self.skipTest("Real XCF fixture not configured")

        source = Path(fixture)
        before = signature(source)

        with tempfile.TemporaryDirectory() as directory:
            output = Path(normalize(source, directory))

            self.assertTrue(output.is_file())
            self.assertEqual(output.suffix, ".png")

            self.assertEqual(signature(source), before)

            self.assertFalse(
                list(Path(directory).glob(".xcf-render-*"))
            )


if __name__ == "__main__":
    unittest.main()
