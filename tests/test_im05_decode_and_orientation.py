"""Portable qualification and regression tests for IM05:
- Part A: Qualified Resize pre-encode full-decode elimination (JPEG, PNG, WebP)
- Part B: Convert AVIF, HEIC, and direct JPEG-to-JXL orientation consolidation
"""

from __future__ import annotations

from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_BIN = REPO_ROOT / "src" / "bin"
TESTS_DIR = REPO_ROOT / "tests"
for _p in (str(SRC_BIN), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import kim_image_encoding as encoding
import kim_jpeg_gainmap as gainmap
import kim_preview as preview
from kim_jpeg_gainmap import GainMapError
from kim_process import ProcessCancelled, identity, inspection_context, source_token


def _magick():
    exe = shutil.which("magick")
    if not exe:
        raise unittest.SkipTest("ImageMagick 'magick' is required")
    return exe


def _find_icc_profile() -> Path:
    for candidate in (
        Path("/usr/share/color/icc/Rec2020-g24-v4.icc"),
        Path("/usr/share/color/icc/sRGB_v4_ICC_preference.icc"),
    ):
        if candidate.is_file():
            return candidate
    for p in Path("/usr/share/color").rglob("*.icc"):
        if p.is_file():
            return p
    raise unittest.SkipTest("No system ICC profile available under /usr/share/color")


def _make_image(path: Path, *args: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [_magick(), *args, str(path)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return path


def _make_sef_suffix() -> bytes:
    records = (
        (0x0A01, b"Image_UTC_Data", b"1752340967000"),
        (0x0AA1, b"MCC_Data", b"310"),
        (0x0C61, b"Camera_Capture_Mode_Info", b"1"),
    )
    body = bytearray()
    entries = []
    for tag, name, value in records:
        offset = len(body)
        body.extend(struct.pack("<HHI", 0, tag, len(name)))
        body.extend(name)
        body.extend(value)
        entries.append((tag, offset, len(body) - offset))
    directory_start = len(body)
    directory = bytearray(b"SEFH")
    directory.extend(struct.pack("<II", 107, len(entries)))
    for tag, offset, length in entries:
        directory.extend(struct.pack("<HHII", 0, tag, directory_start - offset, length))
    body.extend(directory)
    body.extend(struct.pack("<I", len(directory)))
    body.extend(b"SEFT")
    return bytes(body)


def _pixel_signature(path: Path) -> str:
    res = subprocess.run(
        [_magick(), "identify", "-regard-warnings", "+ping", "-format", "%m %w %h %#", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def _observe_stat(path: Path):
    st = path.lstat()
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_atime_ns)


def _run_forced_full_decode_resize(src: Path, dst: Path, cfg: dict) -> None:
    """Execute encode_resized_image forcing the pre-encode full_decode=True path."""
    real_inspect = encoding.inspect_image_source

    def force_full(*args, **kwargs):
        if not kwargs.get("full_decode"):
            return subprocess.CompletedProcess(["magick"], 1, b"", b"forced-full")
        return real_inspect(*args, **kwargs)

    with patch.object(encoding, "inspect_image_source", side_effect=force_full):
        encoding.encode_resized_image(src, source_token(src.lstat()), dst, cfg)


class IM05ResizeDecodeEliminationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kim-im05-resize-")
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        with encoding._IMAGE_OBSERVATION_LOCK:
            encoding._IMAGE_OBSERVATIONS.clear()

    def test_full_decode_vs_optimized_differential_equivalence_and_icc_preservation(self):
        icc_path = _find_icc_profile()
        expected_icc = icc_path.read_bytes()
        cfg = {"geometry": "50%", "resize_filter": "Lanczos", "auto_orient": False}

        for ext, coder in (("jpg", "JPEG"), ("png", "PNG"), ("webp", "WEBP")):
            with self.subTest(format=coder):
                src = _make_image(
                    self.root / f"icc_src.{ext}",
                    "-size", "160x120", "plasma:fractal",
                    "-profile", str(icc_path),
                )
                tok = source_token(src.lstat())
                src_icc = encoding.inspect_protected_icc(src, tok)
                self.assertEqual(src_icc, expected_icc)

                # Populate header cache as Review does.
                encoding.inspect_protected_image(src, tok, include_orientation=True)
                before = _observe_stat(src)

                cmds = []
                real_run = encoding._run_raster_process

                def spy_raster(args, *a, **kw):
                    cmds.append(list(args))
                    return real_run(args, *a, **kw)

                out_opt = self.root / f"out_opt.{ext}"
                with patch.object(encoding, "_run_raster_process", side_effect=spy_raster):
                    encoding.encode_resized_image(src, tok, out_opt, cfg)

                # Exactly 2 magick subprocesses: 1 resize encode + 1 post-encode +ping.
                magick_cmds = [c for c in cmds if c and c[0] == "magick"]
                self.assertEqual(len(magick_cmds), 2, magick_cmds)
                self.assertEqual(magick_cmds[0][1], f"{coder}:fd:0")
                self.assertEqual(magick_cmds[1][1], "identify")
                self.assertIn("+ping", magick_cmds[1])
                self.assertEqual(_observe_stat(src), before)

                # Exact ICC preservation via qualified inspect_protected_icc.
                out_icc = encoding.inspect_protected_icc(out_opt, source_token(out_opt.lstat()))
                self.assertEqual(out_icc, expected_icc)

                # Differential equivalence against the forced pre-encode full_decode=True path.
                out_full = self.root / f"out_full.{ext}"
                _run_forced_full_decode_resize(src, out_full, cfg)
                self.assertEqual(_pixel_signature(out_opt), _pixel_signature(out_full))
                self.assertEqual(
                    encoding.inspect_protected_icc(out_full, source_token(out_full.lstat())),
                    out_icc,
                )

    def test_orientation_and_icc_preserved_on_qualified_jpeg(self):
        exiftool = shutil.which("exiftool")
        if not exiftool:
            self.skipTest("exiftool required for orientation fixture")
        icc_path = _find_icc_profile()
        expected_icc = icc_path.read_bytes()

        src = _make_image(
            self.root / "orient.jpg",
            "-size", "120x80", "plasma:fractal",
            "-profile", str(icc_path),
        )
        subprocess.run(
            [exiftool, "-overwrite_original", "-Orientation#=6", str(src)],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        before = _observe_stat(src)
        tok = source_token(src.lstat())

        for auto_orient, expected_dims in ((True, "40 60"), (False, "60 40")):
            with self.subTest(auto_orient=auto_orient):
                cfg = {"geometry": "50%", "resize_filter": "Lanczos", "auto_orient": auto_orient}
                out_opt = self.root / f"orient_opt_{auto_orient}.jpg"
                out_full = self.root / f"orient_full_{auto_orient}.jpg"

                encoding.encode_resized_image(src, tok, out_opt, cfg)
                self.assertEqual(_observe_stat(src), before)
                self.assertTrue(_pixel_signature(out_opt).startswith(f"JPEG {expected_dims} "))
                self.assertEqual(
                    encoding.inspect_protected_icc(out_opt, source_token(out_opt.lstat())),
                    expected_icc,
                )

                _run_forced_full_decode_resize(src, out_full, cfg)
                self.assertEqual(_pixel_signature(out_opt), _pixel_signature(out_full))

    def test_corrupt_and_truncated_jpeg_png_webp_rejected_and_never_published(self):
        valid_jpg = _make_image(self.root / "v.jpg", "-size", "128x96", "plasma:fractal").read_bytes()
        valid_png = _make_image(self.root / "v.png", "-size", "128x96", "plasma:fractal").read_bytes()
        valid_webp = _make_image(self.root / "v.webp", "-size", "128x96", "plasma:fractal").read_bytes()

        sos = valid_jpg.find(b"\xff\xda")
        corrupt_huff = valid_jpg[: sos + 30] + b"\xff\xd0\xff\xd1\x00\x00\xff\xd2" + valid_jpg[sos + 38 :]

        png_bad_crc = bytearray(valid_png)
        png_bad_crc[-13] ^= 0x01
        png_corrupt_idat = bytearray(valid_png)
        idat = valid_png.find(b"IDAT")
        png_corrupt_idat[idat + 10] ^= 0xFF

        webp_corrupt = bytearray(valid_webp)
        for i in range(20, min(60, len(webp_corrupt))):
            webp_corrupt[i] = 0xFF

        cases = [
            ("trunc_mid.jpg", valid_jpg[: len(valid_jpg) // 2], (ValueError, GainMapError)),
            ("trunc_eoi.jpg", valid_jpg[:-2], (ValueError, GainMapError)),
            ("corrupt_huff.jpg", corrupt_huff, (ValueError,)),
            ("trunc_mid.png", valid_png[: len(valid_png) // 2], (ValueError,)),
            ("trunc_iend.png", valid_png[:-12], (ValueError,)),
            ("bad_crc.png", bytes(png_bad_crc), (ValueError,)),
            ("corrupt_idat.png", bytes(png_corrupt_idat), (ValueError,)),
            ("trunc_mid.webp", valid_webp[: len(valid_webp) // 2], (ValueError,)),
            ("trunc_tail.webp", valid_webp[:-10], (ValueError,)),
            ("corrupt_payload.webp", bytes(webp_corrupt), (ValueError,)),
        ]
        cfg = {"geometry": "50%", "resize_filter": "Lanczos", "auto_orient": False}

        for name, data, expected_exc in cases:
            with self.subTest(case=name):
                src = self.root / name
                src.write_bytes(data)
                before = _observe_stat(src)
                tok = source_token(src.lstat())
                stage_dir = self.root / f"stage_{name}"
                stage_dir.mkdir()
                out = stage_dir / f"out_{name}"

                with self.assertRaises(expected_exc):
                    encoding.encode_resized_image(src, tok, out, cfg)
                self.assertEqual(_observe_stat(src), before)
                self.assertEqual([x for x in stage_dir.iterdir() if x.name.startswith(".kimng-stage.")], [])

                # Forced full_decode=True path rejects the exact same fixture.
                with self.assertRaises(expected_exc):
                    _run_forced_full_decode_resize(src, stage_dir / f"full_{name}", cfg)

        # Verify through the actual reviewed execution & publication boundary that
        # a corrupt-Huffman JPEG (valid header, corrupt scan) cannot publish a derivative.
        corrupt_src = self.root / "batch_corrupt.jpg"
        corrupt_src.write_bytes(corrupt_huff)
        before_corrupt = _observe_stat(corrupt_src)
        pub_dir = self.root / "pub_corrupt"
        pub_dir.mkdir()
        target = str(pub_dir / "batch_corrupt_resized.jpg")
        plan = preview.classified_approval_plan(
            "resize",
            "create",
            cfg,
            [(str(corrupt_src), target, "Ready", "Will create a resized copy.")],
            {str(corrupt_src): identity(corrupt_src)},
            {str(corrupt_src): preview.target_snapshot(target)},
        )
        plan["entries"][0]["preview_source"] = {
            "format": "JPEG", "width": 128, "height": 96,
            "frames": 1, "animated": False,
            "output_width": 64, "output_height": 48,
        }
        expected_req = {
            "operation": "resize",
            "policy": "create",
            "sources": [str(corrupt_src)],
            "destination": str(pub_dir),
            "config": cfg,
        }
        results = encoding.execute_reviewed_image_batch(plan, expected_request=expected_req)
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]["ok"])
        self.assertFalse(Path(target).exists())
        self.assertEqual(list(pub_dir.iterdir()), [])
        self.assertEqual(_observe_stat(corrupt_src), before_corrupt)

    def test_specialized_sef_and_real_dependent_mpf_trigger_full_decode_and_consistency_check(self):
        from test_camera_jpeg_preservation import _build_dji_jpeg

        # 1. Real Samsung descriptive SEF JPEG falls back to full_decode=True and preserves SEF suffix.
        sef_suffix = _make_sef_suffix()
        sef_src = _make_image(self.root / "sef.jpg", "-size", "64x48", "plasma:fractal")
        sef_src.write_bytes(sef_src.read_bytes() + sef_suffix)
        tok = source_token(sef_src.lstat())
        cfg = {"geometry": "50%", "resize_filter": "Lanczos", "auto_orient": False}

        full_calls = []
        real_inspect = encoding.inspect_image_source

        def spy_inspect(*args, **kwargs):
            if kwargs.get("full_decode"):
                full_calls.append(args[0])
            return real_inspect(*args, **kwargs)

        out_sef = self.root / "out_sef.jpg"
        with patch.object(encoding, "inspect_image_source", side_effect=spy_inspect):
            encoding.encode_resized_image(sef_src, tok, out_sef, cfg)
        self.assertGreaterEqual(len(full_calls), 1)
        self.assertTrue(out_sef.read_bytes().endswith(sef_suffix))

        # 2. Real qualified DJI dependent-thumbnail MPF JPEG triggers full_decode=True
        #    and preserves the dependent-thumbnail MPF container without mocks.
        mpf_src = self.root / "dji_mpf.jpg"
        mpf_src.write_bytes(_build_dji_jpeg())
        mpf_tok = source_token(mpf_src.lstat())
        mpf_full_calls = []

        def spy_mpf_inspect(*args, **kwargs):
            if kwargs.get("full_decode"):
                mpf_full_calls.append(args[0])
            return real_inspect(*args, **kwargs)

        out_mpf = self.root / "out_dji_mpf.jpg"
        with patch.object(encoding, "inspect_image_source", side_effect=spy_mpf_inspect):
            encoding.encode_resized_image(mpf_src, mpf_tok, out_mpf, cfg)
        self.assertGreaterEqual(len(mpf_full_calls), 1)
        obs_out = gainmap.inspect_dependent_thumbnail_mpf(out_mpf.read_bytes())
        self.assertIsNotNone(obs_out)

        # 3. Consistency check fails closed if fallback full_decode disagrees with header observation.
        def mismatch_inspect(*args, **kwargs):
            if kwargs.get("full_decode"):
                return subprocess.CompletedProcess(["magick"], 0, b"JPEG 32 24\n", b"")
            return real_inspect(*args, **kwargs)

        with patch.object(encoding, "inspect_image_source", side_effect=mismatch_inspect):
            with self.assertRaisesRegex(ValueError, "Full source decode differs from header observation"):
                encoding.encode_resized_image(sef_src, tok, self.root / "bad_sef.jpg", cfg)

    def test_multiframe_gif_tiff_webp_retain_full_decode(self):
        anim_gif = _make_image(
            self.root / "anim.gif", "-delay", "10",
            "-size", "32x32", "xc:red", "-size", "32x32", "xc:blue",
        )
        anim_webp = _make_image(
            self.root / "anim.webp", "-delay", "10",
            "-size", "32x32", "xc:red", "-size", "32x32", "xc:blue",
        )
        multi_tif = _make_image(
            self.root / "multi.tif",
            "-size", "32x32", "xc:red", "-size", "32x32", "xc:blue",
        )
        cfg = {"geometry": "50%", "resize_filter": "Lanczos", "auto_orient": False}

        for src in (anim_gif, anim_webp, multi_tif):
            with self.subTest(source=src.name):
                tok = source_token(src.lstat())
                full_decode_calls = []
                real_inspect = encoding.inspect_image_source

                def spy_inspect(*args, **kwargs):
                    if kwargs.get("full_decode"):
                        full_decode_calls.append(args[0])
                    return real_inspect(*args, **kwargs)

                out = self.root / f"out_{src.name}"
                with patch.object(encoding, "inspect_image_source", side_effect=spy_inspect):
                    encoding.encode_resized_image(src, tok, out, cfg)

                self.assertGreaterEqual(len(full_decode_calls), 1)
                self.assertTrue(out.is_file())

    def test_cancellation_propagates_cleanly(self):
        src = _make_image(self.root / "cancel.png", "-size", "64x64", "plasma:fractal")
        tok = source_token(src.lstat())
        out = self.root / "cancel_out.png"
        cfg = {"geometry": "50%", "resize_filter": "Lanczos", "auto_orient": False}

        with inspection_context(cancelled=lambda: True):
            with self.assertRaises(ProcessCancelled):
                encoding.encode_resized_image(src, tok, out, cfg)
        self.assertFalse(out.exists())


class IM05OrientationConsolidationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kim-im05-orient-")
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        with encoding._IMAGE_OBSERVATION_LOCK:
            encoding._IMAGE_OBSERVATIONS.clear()

    def _require_coder(self, coder: str):
        probe = subprocess.run(
            [_magick(), "-list", "format"],
            capture_output=True,
            text=True,
            check=True,
        )
        if not any(
            line.strip().startswith(coder) and "rw" in line
            for line in probe.stdout.splitlines()
        ):
            self.skipTest(f"{coder} encoding unavailable in ImageMagick")

    def test_ordinary_convert_to_avif_and_heic_inspect_once_and_preserve_orientation_and_icc(self):
        exiftool = shutil.which("exiftool")
        icc_path = _find_icc_profile()
        expected_icc = icc_path.read_bytes()

        for coder, ext in (("AVIF", "avif"), ("HEIC", "heic")):
            with self.subTest(target=coder):
                self._require_coder(coder)
                src = _make_image(
                    self.root / f"portrait_{ext}.jpg",
                    "-size", "100x60", "plasma:fractal",
                    "-profile", str(icc_path),
                )
                if exiftool:
                    subprocess.run(
                        [exiftool, "-overwrite_original", "-Orientation#=6", str(src)],
                        check=True,
                        stdout=subprocess.DEVNULL,
                    )
                    expected_out = (60, 100)
                else:
                    expected_out = (100, 60)

                before = _observe_stat(src)
                tok = source_token(src.lstat())
                out = self.root / f"portrait.{ext}"

                inspect_calls = []
                real_inspect = encoding.inspect_protected_image

                def spy_inspect(*args, **kwargs):
                    inspect_calls.append(dict(kwargs))
                    return real_inspect(*args, **kwargs)

                with patch.object(encoding, "inspect_protected_image", side_effect=spy_inspect):
                    encoding.encode_verified_conversion(
                        src,
                        out,
                        coder=coder,
                        expected_identity=tok,
                        expected_dimensions=(100, 60),
                        reviewed_output_dimensions=expected_out,
                    )

                self.assertEqual(len(inspect_calls), 1, inspect_calls)
                self.assertTrue(inspect_calls[0].get("include_orientation"))
                self.assertTrue(
                    _pixel_signature(out).startswith(f"{coder} {expected_out[0]} {expected_out[1]} ")
                )
                self.assertEqual(
                    encoding.inspect_protected_icc(out, source_token(out.lstat())),
                    expected_icc,
                )
                self.assertEqual(_observe_stat(src), before)

    def test_direct_jpeg_to_jxl_inspects_once_and_preserves_orientation(self):
        if not (shutil.which("cjxl") and shutil.which("djxl") and shutil.which("jxlinfo")):
            self.skipTest("Reference JPEG XL tools (cjxl/djxl/jxlinfo) unavailable")

        exiftool = shutil.which("exiftool")
        src = _make_image(self.root / "direct.jpg", "-size", "96x64", "plasma:fractal")
        if exiftool:
            subprocess.run(
                [exiftool, "-overwrite_original", "-Orientation#=6", str(src)],
                check=True,
                stdout=subprocess.DEVNULL,
            )

        before = _observe_stat(src)
        tok = source_token(src.lstat())
        out = self.root / "direct.jxl"

        inspect_calls = []
        real_inspect = encoding.inspect_protected_image

        def spy_inspect(*args, **kwargs):
            inspect_calls.append(dict(kwargs))
            return real_inspect(*args, **kwargs)

        with patch.object(encoding, "inspect_protected_image", side_effect=spy_inspect):
            encoding.encode_verified_conversion(
                src,
                out,
                coder="JXL",
                expected_identity=tok,
                expected_dimensions=(96, 64),
            )

        self.assertEqual(len(inspect_calls), 1, inspect_calls)
        self.assertTrue(inspect_calls[0].get("include_orientation"))
        self.assertTrue(out.is_file())
        info = subprocess.run(["jxlinfo", str(out)], capture_output=True, text=True, check=True).stdout
        self.assertIn("96x64", info)
        self.assertEqual(_observe_stat(src), before)

    def test_specialized_still_convert_to_avif_and_heic_inspect_once(self):
        for coder, ext in (("AVIF", "avif"), ("HEIC", "heic")):
            with self.subTest(target=coder):
                self._require_coder(coder)
                src = _make_image(self.root / f"spec_{ext}.bmp", "-size", "64x48", "plasma:fractal")
                before = _observe_stat(src)
                ident = identity(src)
                out = self.root / f"spec.{ext}"
                entry = {
                    "source": str(src),
                    "identity": ident,
                    "preview_source": {
                        "format": "BMP",
                        "width": 64,
                        "height": 48,
                        "frames": 1,
                        "animated": False,
                    },
                    "output_dimensions": (64, 48),
                }
                config = {
                    "format": ext,
                    "bmp5": False,
                    "strip_metadata": False,
                    "jpeg_scan": "",
                    "jpeg_optimize": False,
                    "jp2_mode": "",
                    "jp2_quality": 90,
                    "opaque_background": "white",
                }

                inspect_calls = []
                real_inspect = encoding.inspect_protected_image

                def spy_inspect(*args, **kwargs):
                    inspect_calls.append(dict(kwargs))
                    return real_inspect(*args, **kwargs)

                with patch.object(encoding, "inspect_protected_image", side_effect=spy_inspect):
                    encoding._encode_specialized_still(entry, out, config)

                self.assertEqual(len(inspect_calls), 1, inspect_calls)
                self.assertTrue(inspect_calls[0].get("include_orientation"))
                self.assertTrue(_pixel_signature(out).startswith(f"{coder} 64 48 "))
                self.assertEqual(_observe_stat(src), before)


if __name__ == "__main__":
    unittest.main()
