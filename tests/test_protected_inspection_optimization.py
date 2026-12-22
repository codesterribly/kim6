"""Focused regression tests for GM-03 protected inspection and decoder optimization.

Covers:
- PY-INSPECT-01: JPEG EXIF orientation observation reuse & fallback semantics
- PY-INSPECT-02: Protected PNG/JPEG/WebP metadata-absence & ICC fast paths
- Protected JXL observation reuse & HEIC Resize preservation brand recognition
- PY-SAFETY-01: Protected O_NOATIME snapshot & owned-process cancellation cleanup
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC_BIN = ROOT / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))

import kim_jpeg_lossless as jl
import kim_process as kp


def _sha256_noatime(path: Path) -> str:
    fd = kp.open_inspection_fd(path)
    try:
        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            digest.update(chunk)
        return digest.hexdigest()
    finally:
        os.close(fd)


def _stat_snapshot(path: Path) -> tuple:
    st = os.lstat(path)
    return (
        _sha256_noatime(path),
        st.st_size,
        st.st_atime_ns,
        st.st_mtime_ns,
        st.st_ctime_ns,
    )


def _build_tiff_exif(
    byte_order: bytes,
    ifd0_entries: list[tuple[int, int, int, bytes]],
    ifd1_entries: list[tuple[int, int, int, bytes]] | None = None,
) -> bytes:
    endian = "<" if byte_order == b"II" else ">"
    header = byte_order + struct.pack(endian + "HI", 42, 8)
    ifd0_size = 2 + 12 * len(ifd0_entries) + 4
    next_ifd = (8 + ifd0_size) if ifd1_entries is not None else 0
    buf = bytearray(header)
    buf += struct.pack(endian + "H", len(ifd0_entries))
    for tag, kind, count, val4 in ifd0_entries:
        buf += struct.pack(endian + "HHI", tag, kind, count) + val4
    buf += struct.pack(endian + "I", next_ifd)
    if ifd1_entries is not None:
        buf += struct.pack(endian + "H", len(ifd1_entries))
        for tag, kind, count, val4 in ifd1_entries:
            buf += struct.pack(endian + "HHI", tag, kind, count) + val4
        buf += struct.pack(endian + "I", 0)
    return b"Exif\x00\x00" + bytes(buf)


def _inject_app1(jpeg_bytes: bytes, app1_payload: bytes) -> bytes:
    assert jpeg_bytes[:2] == b"\xff\xd8"
    seg = b"\xff\xe1" + struct.pack(">H", len(app1_payload) + 2) + app1_payload
    return jpeg_bytes[:2] + seg + jpeg_bytes[2:]


class PyInspect01JpegOrientationReuseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("magick") or not shutil.which("exiftool"):
            raise unittest.SkipTest("magick and exiftool required")
        cls._td = tempfile.TemporaryDirectory(prefix="kimng-gm03-p1-")
        cls.root = Path(cls._td.name)
        base = cls.root / "base.jpg"
        subprocess.run(
            ["magick", "-size", "32x16", "xc:red", "-strip", f"JPEG:{base}"],
            check=True,
            capture_output=True,
        )
        cls.base_bytes = base.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def _write_backdated(self, name: str, data: bytes) -> Path:
        path = self.root / name
        path.write_bytes(data)
        past = time.time() - 48 * 3600
        os.utime(path, (past, past))
        return path

    def test_all_8_orientations_both_byte_orders_without_exiftool_subprocess(self):
        for byte_order in (b"II", b"MM"):
            endian = "<" if byte_order == b"II" else ">"
            for orient in range(1, 9):
                val4 = struct.pack(endian + "H", orient) + b"\x00\x00"
                exif = _build_tiff_exif(byte_order, [(274, 3, 1, val4)])
                jpg = self._write_backdated(
                    f"orient_{byte_order.decode()}_{orient}.jpg",
                    _inject_app1(self.base_bytes, exif),
                )
                before = _stat_snapshot(jpg)
                with self.subTest(byte_order=byte_order, orient=orient):
                    with patch(
                        "kim_jpeg_lossless.run_process",
                        side_effect=AssertionError("Unexpected ExifTool subprocess"),
                    ):
                        self.assertEqual(jl.read_exif_orientation(jpg), (orient, True))
                    self.assertEqual(_stat_snapshot(jpg), before)

    def test_missing_exif_and_empty_ifd0_without_ifd1_avoid_exiftool(self):
        clean = self._write_backdated("clean.jpg", self.base_bytes)
        exif_no_orient = _build_tiff_exif(
            b"II", [(271, 2, 2, b"A\x00\x00\x00")], ifd1_entries=None
        )
        no_orient = self._write_backdated(
            "no_orient_no_ifd1.jpg", _inject_app1(self.base_bytes, exif_no_orient)
        )
        for path in (clean, no_orient):
            before = _stat_snapshot(path)
            with patch(
                "kim_jpeg_lossless.run_process",
                side_effect=AssertionError("Unexpected ExifTool subprocess"),
            ):
                self.assertEqual(jl.read_exif_orientation(path), (1, False))
            self.assertEqual(_stat_snapshot(path), before)

    def test_ifd0_wins_over_ifd1_without_exiftool_while_ifd1_only_falls_back(self):
        exif_both = _build_tiff_exif(
            b"II",
            [(274, 3, 1, struct.pack("<H", 3) + b"\x00\x00")],
            [(274, 3, 1, struct.pack("<H", 6) + b"\x00\x00")],
        )
        both = self._write_backdated("both_ifd.jpg", _inject_app1(self.base_bytes, exif_both))
        with patch(
            "kim_jpeg_lossless.run_process",
            side_effect=AssertionError("Unexpected ExifTool subprocess"),
        ):
            self.assertEqual(jl.read_exif_orientation(both), (3, True))

        exif_ifd1_only = _build_tiff_exif(
            b"II",
            [(271, 2, 2, b"A\x00\x00\x00")],
            [(274, 3, 1, struct.pack("<H", 6) + b"\x00\x00")],
        )
        ifd1_only = self._write_backdated(
            "ifd1_only.jpg", _inject_app1(self.base_bytes, exif_ifd1_only)
        )
        before = _stat_snapshot(ifd1_only)
        with patch("kim_jpeg_lossless.run_process", wraps=jl.run_process) as spy:
            self.assertEqual(jl.read_exif_orientation(ifd1_only), (6, True))
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(_stat_snapshot(ifd1_only), before)

    def test_duplicate_malformed_and_invalid_exif_fall_back_to_exiftool(self):
        e6 = _build_tiff_exif(b"II", [(274, 3, 1, struct.pack("<H", 6) + b"\x00\x00")])
        e8 = _build_tiff_exif(b"II", [(274, 3, 1, struct.pack("<H", 8) + b"\x00\x00")])
        dup_app1 = self._write_backdated(
            "dup_app1.jpg", _inject_app1(_inject_app1(self.base_bytes, e8), e6)
        )
        dup_tag = self._write_backdated(
            "dup_tag.jpg",
            _inject_app1(
                self.base_bytes,
                _build_tiff_exif(
                    b"II",
                    [
                        (274, 3, 1, struct.pack("<H", 6) + b"\x00\x00"),
                        (274, 3, 1, struct.pack("<H", 3) + b"\x00\x00"),
                    ],
                ),
            ),
        )
        bad_val = self._write_backdated(
            "bad_val.jpg",
            _inject_app1(
                self.base_bytes,
                _build_tiff_exif(b"II", [(274, 3, 1, struct.pack("<H", 9) + b"\x00\x00")]),
            ),
        )
        malformed = self._write_backdated(
            "malformed.jpg", _inject_app1(self.base_bytes, b"Exif\x00\x00CORRUPT")
        )

        for path, expected in (
            (dup_app1, (6, True)),
            (dup_tag, (6, True)),
            (bad_val, (1, False)),
            (malformed, (1, False)),
        ):
            with self.subTest(path=path.name):
                before = _stat_snapshot(path)
                with patch("kim_jpeg_lossless.run_process", wraps=jl.run_process) as spy:
                    self.assertEqual(jl.read_exif_orientation(path), expected)
                self.assertEqual(spy.call_count, 1)
                self.assertEqual(_stat_snapshot(path), before)

    def test_trailing_auxiliary_jpeg_preserves_semantics(self):
        e6 = _build_tiff_exif(b"II", [(274, 3, 1, struct.pack("<H", 6) + b"\x00\x00")])
        e3 = _build_tiff_exif(b"II", [(274, 3, 1, struct.pack("<H", 3) + b"\x00\x00")])
        trailer = _inject_app1(self.base_bytes, e6)

        with_primary_exif = self._write_backdated(
            "trailer_primary_o3.jpg", _inject_app1(self.base_bytes, e3) + trailer
        )
        with patch(
            "kim_jpeg_lossless.run_process",
            side_effect=AssertionError("Unexpected ExifTool subprocess"),
        ):
            self.assertEqual(jl.read_exif_orientation(with_primary_exif), (3, True))

        no_primary_exif = self._write_backdated(
            "trailer_no_primary_exif.jpg", self.base_bytes + trailer
        )
        with patch("kim_jpeg_lossless.run_process", wraps=jl.run_process) as spy:
            self.assertEqual(jl.read_exif_orientation(no_primary_exif), (1, False))
        self.assertEqual(spy.call_count, 1)

    def test_plan_lossless_transform_avoids_exiftool_for_standard_jpegs(self):
        e6 = _build_tiff_exif(b"MM", [(274, 3, 1, struct.pack(">H", 6) + b"\x00\x00")])
        jpg = self._write_backdated("plan_mm_o6.jpg", _inject_app1(self.base_bytes, e6))
        before = _stat_snapshot(jpg)
        with patch(
            "kim_jpeg_lossless.run_process",
            side_effect=AssertionError("Unexpected ExifTool subprocess"),
        ):
            plan = jl.plan_lossless_transform(jpg, "-rotate", "90")
        self.assertTrue(plan.is_jpeg)
        self.assertTrue(plan.eligible)
        self.assertEqual(plan.method, "lossless")
        self.assertEqual(plan.exif_orientation, 6)
        self.assertEqual(plan.jpegtran_op, "rotate_180")
        self.assertEqual(_stat_snapshot(jpg), before)


if __name__ == "__main__":
    unittest.main()


CONVERT_METADATA_TAGS = [
    "-ICC_Profile:ProfileDescription",
    "-ICC_Profile:ProfileFileSignature",
    "-EXIF:all",
    "-IPTC:all",
    "-XMP:all",
    "-MakerNotes:all",
    "-JUMBF:all",
]

ICC_PROFILE_PATH = Path("/usr/share/color/icc/colord/AdobeRGB1998.icc")


class PyInspect02MetadataAndIccTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("magick") or not shutil.which("exiftool"):
            raise unittest.SkipTest("magick and exiftool required")
        cls._td = tempfile.TemporaryDirectory(prefix="kimng-gm03-p2-")
        cls.root = Path(cls._td.name)

        def make(name: str, args: list[str]) -> Path:
            out = cls.root / name
            subprocess.run(["magick", *args, str(out)], check=True, capture_output=True)
            past = time.time() - 48 * 3600
            os.utime(out, (past, past))
            return out

        cls.clean_png = make("clean.png", ["-size", "32x24", "xc:blue", "-strip"])
        cls.clean_jpg = make("clean.jpg", ["-size", "32x24", "xc:red", "-strip"])
        cls.cmyk_jpg = make("cmyk_clean.jpg", ["-size", "32x24", "xc:red", "-colorspace", "CMYK", "-strip"])
        cls.clean_webp = make("clean.webp", ["-size", "32x24", "xc:green", "-strip"])
        cls.lossless_webp = make("lossless.webp", ["-size", "32x24", "xc:rgba(10,20,30,0.5)", "-define", "webp:lossless=true", "-strip"])
        cls.comment_png = make("comment.png", ["-size", "32x24", "xc:red", "-set", "comment", "note"])

        cls.icc_bytes = ICC_PROFILE_PATH.read_bytes() if ICC_PROFILE_PATH.is_file() else b""
        if cls.icc_bytes:
            import zlib
            from kim_png_metadata import make_chunk

            raw_png = cls.clean_png.read_bytes()
            iccp_chunk = make_chunk(b"iCCP", b"AdobeRGB\x00\x00" + zlib.compress(cls.icc_bytes))
            cls.icc_png = cls.root / "icc.png"
            cls.icc_png.write_bytes(raw_png[:33] + iccp_chunk + raw_png[33:])
            past = time.time() - 48 * 3600
            os.utime(cls.icc_png, (past, past))
            cls.icc_jpg = make("icc.jpg", ["-size", "32x24", "xc:red", "-strip", "-profile", str(ICC_PROFILE_PATH)])
            cls.icc_webp = make("icc.webp", ["-size", "32x24", "xc:green", "-strip", "-profile", str(ICC_PROFILE_PATH)])
            cls.icc_png_with_ztxt = make(
                "icc_with_ztxt.png",
                ["-size", "32x24", "xc:blue", "-profile", str(ICC_PROFILE_PATH)],
            )
        else:
            cls.icc_png = cls.icc_jpg = cls.icc_webp = cls.icc_png_with_ztxt = None

        cls.exif_jpg = cls.root / "exif.jpg"
        shutil.copyfile(cls.clean_jpg, cls.exif_jpg)
        subprocess.run(
            ["exiftool", "-overwrite_original", "-Artist=Tester", str(cls.exif_jpg)],
            check=True,
            capture_output=True,
        )
        past = time.time() - 48 * 3600
        os.utime(cls.exif_jpg, (past, past))

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def test_clean_png_jpeg_webp_prove_no_embedded_metadata_without_exiftool(self):
        import kim_metadata_reader as mr

        for path in (
            self.clean_png,
            self.clean_jpg,
            self.cmyk_jpg,
            self.clean_webp,
            self.lossless_webp,
        ):
            with self.subTest(path=path.name):
                before = _stat_snapshot(path)
                warnings = []
                with patch(
                    "kim_metadata_reader.run_process",
                    side_effect=AssertionError("Unexpected ExifTool subprocess"),
                ):
                    fields = mr.embedded_fields(
                        path, CONVERT_METADATA_TAGS, warnings=warnings
                    )
                self.assertEqual(fields, [])
                self.assertEqual(warnings, [])
                self.assertEqual(_stat_snapshot(path), before)

    def test_metadata_bearing_and_uncertain_files_retain_exiftool_inspection(self):
        import kim_metadata_reader as mr

        # EXIF-bearing JPEG must invoke ExifTool and return Artist
        with patch("kim_metadata_reader.run_process", wraps=mr.run_process) as spy:
            fields = mr.embedded_fields(self.exif_jpg, CONVERT_METADATA_TAGS, warnings=[])
        self.assertEqual(spy.call_count, 1)
        self.assertTrue(any(k.endswith(":Artist") and v == "Tester" for k, v in fields))

        # PNG with tEXt chunk must fall back to ExifTool
        with patch("kim_metadata_reader.run_process", wraps=mr.run_process) as spy:
            mr.embedded_fields(self.comment_png, CONVERT_METADATA_TAGS, warnings=[])
        self.assertEqual(spy.call_count, 1)

        # PNG with trailing bytes after IEND must fall back to ExifTool
        trailing_png = self.root / "trailing.png"
        trailing_png.write_bytes(self.clean_png.read_bytes() + b"TRAIL")
        with patch("kim_metadata_reader.run_process", wraps=mr.run_process) as spy:
            mr.embedded_fields(trailing_png, CONVERT_METADATA_TAGS, warnings=[])
        self.assertEqual(spy.call_count, 1)

        # JPEG with trailing bytes after EOI must fall back to ExifTool
        trailing_jpg = self.root / "trailing.jpg"
        trailing_jpg.write_bytes(self.clean_jpg.read_bytes() + b"TRAIL")
        with patch("kim_metadata_reader.run_process", wraps=mr.run_process) as spy:
            mr.embedded_fields(trailing_jpg, CONVERT_METADATA_TAGS, warnings=[])
        self.assertEqual(spy.call_count, 1)

        # Non-embedded tag request (-File:FileType) must always invoke ExifTool
        with patch("kim_metadata_reader.run_process", wraps=mr.run_process) as spy:
            fields = mr.embedded_fields(self.clean_png, ["-File:FileType"])
        self.assertEqual(spy.call_count, 1)
        self.assertTrue(any(k.endswith(":FileType") and v == "PNG" for k, v in fields))

    def test_protected_icc_extracts_clean_and_profiled_png_jpeg_webp_without_exiftool(self):
        import kim_image_encoding as ie

        if not self.icc_bytes:
            self.skipTest("System ICC fixture unavailable")

        for path, expected in (
            (self.clean_png, b""),
            (self.clean_jpg, b""),
            (self.clean_webp, b""),
            (self.icc_png, self.icc_bytes),
            (self.icc_jpg, self.icc_bytes),
            (self.icc_webp, self.icc_bytes),
        ):
            with self.subTest(path=path.name):
                before = _stat_snapshot(path)
                with patch(
                    "kim_image_encoding.run_protected_image_encoder",
                    side_effect=AssertionError("Unexpected ExifTool subprocess"),
                ):
                    got = ie.inspect_protected_icc(path, kp.source_token(path.lstat()))
                self.assertEqual(got, expected)
                self.assertEqual(_stat_snapshot(path), before)

    def test_protected_icc_multi_segment_jpeg_and_corrupt_crc_fallback(self):
        import kim_image_encoding as ie

        if not self.icc_bytes:
            self.skipTest("System ICC fixture unavailable")

        # Build a valid 2-segment APP2 ICC_PROFILE JPEG
        half = len(self.icc_bytes) // 2
        part1 = b"ICC_PROFILE\x00" + bytes([1, 2]) + self.icc_bytes[:half]
        part2 = b"ICC_PROFILE\x00" + bytes([2, 2]) + self.icc_bytes[half:]
        seg1 = b"\xff\xe2" + struct.pack(">H", len(part1) + 2) + part1
        seg2 = b"\xff\xe2" + struct.pack(">H", len(part2) + 2) + part2
        raw = self.clean_jpg.read_bytes()
        multi_jpg = self.root / "multi_icc.jpg"
        multi_jpg.write_bytes(raw[:2] + seg1 + seg2 + raw[2:])

        with patch(
            "kim_image_encoding.run_protected_image_encoder",
            side_effect=AssertionError("Unexpected ExifTool subprocess"),
        ):
            got = ie.inspect_protected_icc(multi_jpg, kp.source_token(multi_jpg.lstat()))
        self.assertEqual(got, self.icc_bytes)

        # PNG with tEXt chunk or zTXt Raw profile type icc falls back to ExifTool
        for path, expected in (
            (self.comment_png, b""),
            (self.icc_png_with_ztxt, self.icc_bytes),
        ):
            with self.subTest(path=path.name):
                with patch(
                    "kim_image_encoding.run_protected_image_encoder",
                    wraps=ie.run_protected_image_encoder,
                ) as spy:
                    got_profile = ie.inspect_protected_icc(
                        path, kp.source_token(path.lstat())
                    )
                self.assertEqual(got_profile, expected)
                self.assertLessEqual(spy.call_count, 1)


class ProtectedJxlAndHeicOptimizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("magick"):
            raise unittest.SkipTest("magick required")
        cls._td = tempfile.TemporaryDirectory(prefix="kimng-gm03-jxl-")
        cls.root = Path(cls._td.name)

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()


    def test_resize_preservation_identifies_heic_brands_without_exiftool(self):
        import kim_image_encoding as ie

        heic = self.root / "clean.heic"
        res = subprocess.run(
            ["magick", "-size", "32x24", "xc:teal", "-strip", f"HEIC:{heic}"],
            capture_output=True,
        )
        if res.returncode != 0:
            self.skipTest("HEIC encoding unavailable")
        past = time.time() - 48 * 3600
        os.utime(heic, (past, past))
        before = _stat_snapshot(heic)

        with patch("kim_process.run_process", side_effect=AssertionError("Unexpected ExifTool subprocess")):
            ie.inspect_resize_preservation(heic, kp.source_token(heic.lstat()))
        self.assertEqual(_stat_snapshot(heic), before)

    def test_observation_cache_limit_supports_10000_selections(self):
        import kim_image_encoding as ie

        self.assertGreaterEqual(ie._IMAGE_OBSERVATION_LIMIT, 10000)


class PySafety01ProtectedPrimitiveAdoptionTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="kimng-gm03-s1-")
        self.root = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()


    def test_jpeg_thumbnail_and_source_read_honor_owned_process_cancellation(self):
        if not shutil.which("magick"):
            self.skipTest("magick required")

        thumb = self.root / "thumb.jpg"
        subprocess.run(
            ["magick", "-size", "32x16", "xc:navy", f"JPEG:{thumb}"],
            check=True,
            capture_output=True,
        )
        thumb_bytes = thumb.read_bytes()
        past = time.time() - 48 * 3600
        os.utime(thumb, (past, past))
        before = _stat_snapshot(thumb)

        # Normal path works through run_process
        transformed = jl._transform_embedded_thumbnail(thumb_bytes, "rotate_90")
        self.assertIsNotNone(transformed)
        hdr = jl._parse_jpeg_header_bytes(transformed)
        self.assertEqual((hdr.width, hdr.height), (16, 32))

        # Cancellation stops _transform_embedded_thumbnail via kim_process
        with kp.inspection_context(cancelled=lambda: True):
            with self.assertRaises(kp.ProcessCancelled):
                jl._transform_embedded_thumbnail(thumb_bytes, "rotate_90")

        # run_source_read preserves O_NOATIME and honors cancellation
        rc = jl.run_source_read(thumb, [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"])
        self.assertEqual(rc, 0)
        self.assertEqual(_stat_snapshot(thumb), before)

        with kp.inspection_context(cancelled=lambda: True):
            with self.assertRaises(kp.ProcessCancelled):
                jl.run_source_read(thumb, [sys.executable, "-c", "import time; time.sleep(5)"])
        self.assertEqual(_stat_snapshot(thumb), before)
