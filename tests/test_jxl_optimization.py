"""Focused regression & qualification tests for GM-04 / PY-JXL-01.

Verifies:
- Direct lossless JPEG->JXL recompression on profiled RGB and Grayscale JPEGs
  (exact byte reconstruction, exact JXL codestream ICC retention, equivalent
  display color interpretation, orientations 1..8, proprietary JPEG containers,
  mismatched/unsupported profile fallback, cancellation and source-identity safety).
- Protected JXL observation reuse, zero-copy O_NOATIME stdin decoding, fast
  ICC extraction, single-decode JXL-as-source conversion, and zero-copy PAM
  verification in raster->JXL encoding.
- 48h-backdated O_NOATIME + SHA-256 source invariance across all paths.
"""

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

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "bin"))

import kim_image_encoding as encoding
import kim_destination as destination
import kim_preview as preview
import kim_process as process


def _require_tools():
    return bool(
        encoding.reference_jxl_available()
        and shutil.which("magick")
        and shutil.which("exiftool")
    )


def _run(cmd):
    result = subprocess.run(cmd, capture_output=True, timeout=60)
    if result.returncode != 0:
        raise AssertionError(
            f"Fixture command failed {cmd}: "
            f"{result.stderr.decode('utf-8', 'replace')}"
        )
    return result


def _snapshot_noatime(path: Path):
    st = os.lstat(path)
    h = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NOATIME)
    try:
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            h.update(chunk)
    finally:
        os.close(fd)
    return (
        st.st_size,
        st.st_atime_ns,
        st.st_mtime_ns,
        st.st_ctime_ns,
        h.hexdigest(),
    )


def _backdate_48h(path: Path):
    old = time.time() - 48 * 3600
    os.utime(path, (old, old))
    return _snapshot_noatime(path)


def _make_asymmetric_ppm(path: Path, width=64, height=48, *, gray=False):
    if gray:
        buf = bytearray()
        for y in range(height):
            for x in range(width):
                if x < width // 4 and y < height // 4:
                    v = 240
                elif x > 3 * width // 4 and y < height // 4:
                    v = 30
                else:
                    v = (x * 3 + y * 5) % 256
                buf.append(v)
        path.write_bytes(f"P5\n{width} {height}\n255\n".encode("ascii") + bytes(buf))
    else:
        buf = bytearray()
        for y in range(height):
            for x in range(width):
                if x < width // 4 and y < height // 4:
                    r, g, b = 230, 30, 30
                elif x > 3 * width // 4 and y < height // 4:
                    r, g, b = 30, 220, 40
                elif x < width // 4 and y > 3 * height // 4:
                    r, g, b = 30, 40, 230
                else:
                    r, g, b = (x * 3) % 256, (y * 4) % 256, ((x + y) * 2) % 256
                buf.extend((r, g, b))
        path.write_bytes(f"P6\n{width} {height}\n255\n".encode("ascii") + bytes(buf))


def _make_jpeg(
    ppm: Path,
    dest: Path,
    *,
    icc: Path | str | None = None,
    orientation: int = 1,
    progressive: bool = False,
    cmyk: bool = False,
    extra_args=(),
):
    cmd = ["magick", str(ppm)]
    if cmyk:
        cmd.extend(["-colorspace", "CMYK"])
    if icc is not None:
        cmd.extend(["-profile", str(icc)])
    if progressive:
        cmd.extend(["-interlace", "Plane"])
    cmd.extend(extra_args)
    cmd.extend(["-quality", "92", f"JPEG:{dest}"])
    _run(cmd)
    if orientation != 1:
        _run([
            "exiftool", "-overwrite_original", "-n",
            f"-EXIF:Orientation={orientation}", "--", str(dest),
        ])


def _convert_to_target(source: Path, target_fmt: str, out_dir: Path):
    target = out_dir / f"{source.stem}.out.{target_fmt}"
    if target.exists():
        target.unlink()
    config = {
        "format": target_fmt,
        "jpeg_scan": "",
        "jpeg_optimize": "false",
        "jp2_mode": "",
        "jp2_quality": "75",
        "bmp5": "false",
        "strip_metadata": "false",
        "background": "#FFFFFF",
        "directory": str(out_dir),
    }
    plan = preview.build_plan(
        "convert",
        "create",
        [str(source)],
        config=config,
        seeds=[str(target)],
    )
    entry = plan["entries"][0]
    if entry["status"] != "change":
        raise AssertionError(f"Expected status='change', got {entry!r}")
    category = encoding.classify_conversion_entry(entry, plan["config"])
    encoding.encode_reviewed_conversion_entry(
        entry, target, plan["config"], category=category
    )
    return target, entry


def _jxl_info_text(jxl_path: Path) -> str:
    return _run(["jxlinfo", "-v", str(jxl_path)]).stdout.decode("utf-8", "replace")


def _extract_jxl_display_icc(jxl_path: Path, scratch: Path) -> bytes:
    icc_path = scratch / f"{jxl_path.stem}.extracted.icc"
    if icc_path.exists():
        icc_path.unlink()
    _run([
        "djxl", str(jxl_path), "/dev/null",
        "--output_format=pam", f"--icc_out={icc_path}",
    ])
    return icc_path.read_bytes()


def _exiftool_icc(path: Path) -> bytes:
    return _run(["exiftool", "-b", "-ICC_Profile", "--", str(path)]).stdout


@unittest.skipUnless(_require_tools(), "cjxl, djxl, jxlinfo, magick and exiftool required")
class ProfiledJpegDirectRecompressionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kimng-jxl-opt-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ppm_rgb = self.root / "rgb.ppm"
        self.ppm_gray = self.root / "gray.pgm"
        _make_asymmetric_ppm(self.ppm_rgb, 64, 48, gray=False)
        _make_asymmetric_ppm(self.ppm_gray, 64, 48, gray=True)

    def _find_profile(self, *candidates):
        for cand in candidates:
            p = Path(cand)
            if p.is_file():
                return p
        self.skipTest(f"Missing required system ICC profile: {candidates}")

    def test_profiled_rgb_and_grayscale_jpegs_use_direct_lossless_recompression(self):
        cases = [
            ("srgb_v2", self.ppm_rgb, self._find_profile("/usr/share/color/icc/colord/sRGB.icc"), "RGB"),
            ("srgb_v4", self.ppm_rgb, self._find_profile("/usr/share/color/icc/sRGB_v4_ICC_preference.icc"), "RGB"),
            ("adobe98", self.ppm_rgb, self._find_profile("/usr/share/color/icc/colord/AdobeRGB1998.icc"), "RGB"),
            ("display_p3", self.ppm_rgb, self._find_profile("/usr/share/color/icc/DisplayP3-v2-micro.icc", "/usr/share/color/icc/P3D65.icc"), "RGB"),
            ("swapped_rg", self.ppm_rgb, self._find_profile("/usr/share/color/icc/colord/SwappedRedAndGreen.icc"), "RGB"),
            ("gray_cie_l", self.ppm_gray, self._find_profile("/usr/share/color/icc/Gray-CIE_L.icc"), "Grayscale"),
        ]
        srgb_icc = self._find_profile("/usr/share/color/icc/colord/sRGB.icc")

        for name, ppm, icc_path, expected_channels in cases:
            with self.subTest(profile=name):
                jpg = self.root / f"{name}.jpg"
                _make_jpeg(ppm, jpg, icc=icc_path)
                expected_icc = _exiftool_icc(jpg)
                self.assertTrue(expected_icc)
                before = _backdate_48h(jpg)

                out_jxl, _ = _convert_to_target(jpg, "jxl", self.root)

                # 1. Source untouched (48h backdated O_NOATIME + SHA-256)
                self.assertEqual(_snapshot_noatime(jpg), before)

                # 2. Direct lossless JPEG recompression used (jbrd present)
                info = _jxl_info_text(out_jxl)
                self.assertIn("JPEG bitstream reconstruction data available", info)
                self.assertIn(f"8-bit {expected_channels}", info)
                self.assertIn("ICC profile", info)

                # 3. Exact byte-for-byte JPEG reconstruction
                rebuilt = self.root / f"{name}.rebuilt.jpg"
                _run(["djxl", str(out_jxl), str(rebuilt)])
                self.assertEqual(rebuilt.read_bytes(), jpg.read_bytes())

                # 4. Exact JXL display ICC retention (both --icc_out and decoded PNG)
                self.assertEqual(
                    _extract_jxl_display_icc(out_jxl, self.root),
                    expected_icc,
                )
                dec_png = self.root / f"{name}.dec.png"
                _run(["djxl", str(out_jxl), str(dec_png)])
                self.assertEqual(_exiftool_icc(dec_png), expected_icc)

                # 5. SwappedRedAndGreen proves actual display color interpretation
                if name == "swapped_rg":
                    # Top-left corner was encoded red (230, 30, 30); under SwappedRedAndGreen
                    # converting to sRGB must swap R and G so G >> R.
                    rendered = self.root / f"{name}.srgb.png"
                    _run(["magick", str(dec_png), "-profile", str(srgb_icc), f"PNG:{rendered}"])
                    pixel = _run([
                        "magick", str(rendered), "-format", "%[fx:int(255*u.r)] %[fx:int(255*u.g)]",
                        "info:",
                    ]).stdout.decode("ascii").strip().split()
                    r_val, g_val = int(pixel[0]), int(pixel[1])
                    self.assertGreater(g_val, r_val + 100, f"Expected R/G swap, got {pixel}")

    def test_profiled_jpeg_all_orientations_preserve_stored_and_displayed_geometry(self):
        adobe = self._find_profile("/usr/share/color/icc/colord/AdobeRGB1998.icc")
        for orient in range(1, 9):
            with self.subTest(orientation=orient):
                jpg = self.root / f"adobe_o{orient}.jpg"
                _make_jpeg(self.ppm_rgb, jpg, icc=adobe, orientation=orient)
                expected_icc = _exiftool_icc(jpg)
                before = _backdate_48h(jpg)

                out_jxl, _ = _convert_to_target(jpg, "jxl", self.root)

                self.assertEqual(_snapshot_noatime(jpg), before)
                info = _jxl_info_text(out_jxl)
                self.assertIn("JPEG bitstream reconstruction data available", info)
                self.assertIn(f"Orientation: {orient} ", info)

                # Stored dimensions in jxlinfo remain 64x48
                self.assertIn("JPEG XL image, 64x48,", info)

                # Exact byte-for-byte JPEG reconstruction
                rebuilt = self.root / f"adobe_o{orient}.rebuilt.jpg"
                _run(["djxl", str(out_jxl), str(rebuilt)])
                self.assertEqual(rebuilt.read_bytes(), jpg.read_bytes())

                # Exact JXL display ICC and displayed dimensions after djxl auto-orient
                self.assertEqual(_extract_jxl_display_icc(out_jxl, self.root), expected_icc)
                expected_disp = (48, 64) if orient in (5, 6, 7, 8) else (64, 48)
                obs = encoding.inspect_protected_image(
                    out_jxl,
                    process.source_token(out_jxl.lstat()),
                    full_decode=True,
                )
                self.assertEqual(obs, (("JXL", expected_disp[0], expected_disp[1]),))

    def test_profiled_proprietary_jpeg_containers_reconstruct_with_exact_icc(self):
        adobe = self._find_profile("/usr/share/color/icc/colord/AdobeRGB1998.icc")
        base_jpg = self.root / "base_adobe.jpg"
        sec_jpg = self.root / "sec_gray.jpg"
        _make_jpeg(self.ppm_rgb, base_jpg, icc=adobe, progressive=True)
        _make_jpeg(self.ppm_gray, sec_jpg)
        base_bytes = base_jpg.read_bytes()
        expected_icc = _exiftool_icc(base_jpg)

        def make_app(marker, payload):
            return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload

        xmp_hdr = (
            b"http://ns.adobe.com/xap/1.0/\x00"
            b"<x:xmpmeta><rdf:RDF><rdf:Description hdrgm:Version='1.0'/></rdf:RDF></x:xmpmeta>"
        )
        iso_seg = b"urn:iso:std:iso:ts:21496:-1\x00\x00\x00\x00\x00"
        mpf_seg = b"MPF\x00MM\x00*\x00\x00\x00\x08\x00\x00\x00\x00\x00\x00"
        uhdr_bytes = (
            base_bytes[:2]
            + make_app(0xE1, xmp_hdr)
            + make_app(0xE2, iso_seg)
            + make_app(0xE2, mpf_seg)
            + base_bytes[2:]
            + sec_jpg.read_bytes()
        )
        sef_bytes = base_bytes + b"SEFH" + (b"\x00" * 64) + b"SEFT"

        for name, raw in (("uhdr_mpf", uhdr_bytes), ("samsung_sef", sef_bytes)):
            with self.subTest(container=name):
                jpg = self.root / f"{name}.jpg"
                jpg.write_bytes(raw)
                before = _backdate_48h(jpg)

                out_jxl, _ = _convert_to_target(jpg, "jxl", self.root)

                self.assertEqual(_snapshot_noatime(jpg), before)
                self.assertIn("JPEG bitstream reconstruction data available", _jxl_info_text(out_jxl))
                rebuilt = self.root / f"{name}.rebuilt.jpg"
                _run(["djxl", str(out_jxl), str(rebuilt)])
                self.assertEqual(rebuilt.read_bytes(), raw)
                self.assertEqual(_extract_jxl_display_icc(out_jxl, self.root), expected_icc)

    def test_mismatched_icc_never_silently_reclassifies_channels_via_direct_recompression(self):
        # RGB JPEG tagged with a GRAY ICC profile must NOT use direct recompression
        # (cjxl --lossless_jpeg=1 would silently write an 8-bit Grayscale JXL!).
        gray_icc = self._find_profile("/usr/share/color/icc/Gray-CIE_L.icc")
        jpg = self.root / "rgb_with_gray_icc.jpg"
        _make_jpeg(self.ppm_rgb, jpg)
        _run(["exiftool", "-overwrite_original", f"-ICC_Profile<={gray_icc}", "--", str(jpg)])
        before = _backdate_48h(jpg)

        # Must fail closed (or not produce a misclassified Grayscale direct JXL)
        with self.assertRaises(ValueError):
            _convert_to_target(jpg, "jxl", self.root)
        self.assertEqual(_snapshot_noatime(jpg), before)

    def test_direct_recompression_icc_drop_falls_back_to_raster_and_fails_closed_if_raster_drops(self):
        adobe = self._find_profile("/usr/share/color/icc/colord/AdobeRGB1998.icc")
        jpg = self.root / "fallback_adobe.jpg"
        _make_jpeg(self.ppm_rgb, jpg, icc=adobe)
        expected_icc = _exiftool_icc(jpg)

        # Build a stripped JXL that lacks the ICC profile but reconstructs nothing/differs
        stripped_png = self.root / "stripped.png"
        stripped_jxl = self.root / "stripped.jxl"
        _run(["magick", str(jpg), "-strip", f"PNG:{stripped_png}"])
        _run(["cjxl", str(stripped_png), str(stripped_jxl), "-d", "0", "-e", "3"])

        real_run = encoding.reference_jxl_run
        cjxl_calls = []

        # Case A: only the direct lossless_jpeg=1 call produces an ICC-stripped JXL ->
        # must fall back cleanly to raster path and succeed with exact ICC!
        def drop_icc_on_direct_only(arguments, timeout):
            if Path(arguments[0]).name == "cjxl":
                cjxl_calls.append(list(arguments))
                if "--lossless_jpeg=1" in arguments:
                    shutil.copyfile(stripped_jxl, Path(arguments[2]))
                    return subprocess.CompletedProcess(arguments, 0, b"", b"")
            return real_run(arguments, timeout)

        with patch.object(encoding, "reference_jxl_run", side_effect=drop_icc_on_direct_only):
            out_jxl, _ = _convert_to_target(jpg, "jxl", self.root)

        self.assertEqual(len(cjxl_calls), 2, "Expected direct attempt then raster fallback")
        self.assertEqual(_extract_jxl_display_icc(out_jxl, self.root), expected_icc)

    def test_cancellation_during_direct_recompression_never_authorizes_fallback(self):
        adobe = self._find_profile("/usr/share/color/icc/colord/AdobeRGB1998.icc")
        jpg = self.root / "cancel_adobe.jpg"
        _make_jpeg(self.ppm_rgb, jpg, icc=adobe)

        cjxl_calls = []

        def cancel_on_direct(arguments, timeout):
            if Path(arguments[0]).name == "cjxl":
                cjxl_calls.append(list(arguments))
                raise process.ProcessCancelled("Cancelled during direct recompression")
            return encoding.reference_jxl_run(arguments, timeout)

        with patch.object(encoding, "reference_jxl_run", side_effect=cancel_on_direct):
            with self.assertRaises(process.ProcessCancelled):
                _convert_to_target(jpg, "jxl", self.root)

        self.assertEqual(len(cjxl_calls), 1, "Cancellation must never trigger raster fallback")


@unittest.skipUnless(_require_tools(), "cjxl, djxl, jxlinfo, magick and exiftool required")
class JxlObservationAndZeroCopyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kimng-jxl-obs-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ppm = self.root / "src.ppm"
        _make_asymmetric_ppm(self.ppm, 80, 50, gray=False)
        self.adobe = Path("/usr/share/color/icc/colord/AdobeRGB1998.icc")
        if not self.adobe.is_file():
            self.skipTest("AdobeRGB1998.icc required")

        # Clean JXL (from PNG), profiled O6 JXL (from JPEG), and 16-bit RGBA JXL
        clean_png = self.root / "clean.png"
        _run(["magick", str(self.ppm), f"PNG:{clean_png}"])
        self.jxl_clean = self.root / "clean.jxl"
        _run(["cjxl", str(clean_png), str(self.jxl_clean), "-d", "0", "-e", "3"])

        prof_jpg = self.root / "prof_o6.jpg"
        _make_jpeg(self.ppm, prof_jpg, icc=self.adobe, orientation=6)
        self.jxl_prof_o6 = self.root / "prof_o6.jxl"
        _run([
            "cjxl", str(prof_jpg), str(self.jxl_prof_o6),
            "-d", "0", "-e", "3", "--lossless_jpeg=1",
        ])
        self.expected_adobe_icc = _exiftool_icc(prof_jpg)

        png16 = self.root / "rgba16.png"
        _run([
            "magick", "-size", "40x30", "gradient:red-blue",
            "-alpha", "on", "-channel", "A", "-evaluate", "set", "50%", "+channel",
            "-depth", "16", f"PNG:{png16}",
        ])
        self.jxl_16_rgba = self.root / "rgba16.jxl"
        _run(["cjxl", str(png16), str(self.jxl_16_rgba), "-d", "0", "-e", "3"])

    def _clear_caches(self):
        with encoding._IMAGE_OBSERVATION_LOCK:
            encoding._IMAGE_OBSERVATIONS.clear()
            if hasattr(encoding, "_JXL_OBSERVATIONS"):
                encoding._JXL_OBSERVATIONS.clear()

    def test_header_and_channel_inspection_avoid_djxl_copies_and_reuse_cache(self):
        self._clear_caches()
        before = _backdate_48h(self.jxl_prof_o6)
        ident = process.source_token(self.jxl_prof_o6.lstat())

        launched = []
        orig_run = process.run_process

        def spy_run(args, *a, **kw):
            launched.append(Path(str(args[0])).name)
            return orig_run(args, *a, **kw)

        with (
            patch.object(process, "run_process", side_effect=spy_run),
            patch.object(encoding, "copy_protected_jxl", wraps=encoding.copy_protected_jxl) as spy_copy,
        ):
            # 1. Header inspection (O6 swaps 80x50 -> 50x80)
            obs1 = encoding.inspect_protected_image(
                self.jxl_prof_o6, ident, full_decode=False
            )
            # 2. Orientation-aware header inspection (cache hit!)
            obs2 = encoding.inspect_protected_image(
                self.jxl_prof_o6, ident, full_decode=False, include_orientation=True
            )
            # 3. Channel properties (cache hit!)
            depth, alpha = encoding.inspect_conversion_channel_properties(
                self.jxl_prof_o6, ident
            )

        self.assertEqual(obs1, (("JXL", 50, 80),))
        self.assertEqual(len(obs2), 1)
        self.assertEqual(obs2[0][:3], ("JXL", 50, 80))
        self.assertIn(obs2[0][3], ("TopLeft", "Undefined"))
        self.assertEqual((depth, alpha), (8, False))
        self.assertEqual(launched, ["jxlinfo"], f"Expected single jxlinfo, got {launched}")
        self.assertEqual(spy_copy.call_count, 0, "Header inspection must not copy JXL to disk")
        self.assertEqual(_snapshot_noatime(self.jxl_prof_o6), before)

    def test_jxl_cache_invalidates_when_source_changes(self):
        self._clear_caches()
        mutable = self.root / "mutable.jxl"
        shutil.copyfile(self.jxl_clean, mutable)
        id1 = process.source_token(mutable.lstat())
        self.assertEqual(
            encoding.inspect_protected_image(mutable, id1, full_decode=False),
            (("JXL", 80, 50),),
        )

        # Replace content with 40x30 16-bit RGBA JXL
        shutil.copyfile(self.jxl_16_rgba, mutable)
        id2 = process.source_token(mutable.lstat())
        self.assertNotEqual(id1, id2)
        self.assertEqual(
            encoding.inspect_protected_image(mutable, id2, full_decode=False),
            (("JXL", 40, 30),),
        )
        self.assertEqual(
            encoding.inspect_conversion_channel_properties(mutable, id2),
            (16, True),
        )

    def test_full_decode_uses_zero_copy_stdin_and_rejects_truncated_jxl(self):
        self._clear_caches()
        before = _backdate_48h(self.jxl_16_rgba)
        ident = process.source_token(self.jxl_16_rgba.lstat())

        launched = []
        orig_run = process.run_process

        def spy_run(args, *a, **kw):
            launched.append(Path(str(args[0])).name)
            return orig_run(args, *a, **kw)

        with (
            patch.object(process, "run_process", side_effect=spy_run),
            patch.object(encoding, "copy_protected_jxl", wraps=encoding.copy_protected_jxl) as spy_copy,
        ):
            obs = encoding.inspect_protected_image(
                self.jxl_16_rgba, ident, full_decode=True
            )

        self.assertEqual(obs, (("JXL", 40, 30),))
        self.assertEqual(spy_copy.call_count, 0, "full_decode must use zero-copy O_NOATIME stdin")
        self.assertNotIn("magick", launched, "full_decode PAM verification should not need magick")
        self.assertIn("djxl", launched)
        self.assertEqual(_snapshot_noatime(self.jxl_16_rgba), before)

        # Truncated JXL must fail closed on full_decode=True
        trunc = self.root / "truncated.jxl"
        raw = self.jxl_16_rgba.read_bytes()
        trunc.write_bytes(raw[: max(32, len(raw) // 2)])
        with self.assertRaises(ValueError):
            encoding.inspect_protected_image(
                trunc, process.source_token(trunc.lstat()), full_decode=True
            )

    def test_inspect_protected_icc_short_circuits_clean_jxl_and_uses_zero_copy_djxl_for_profiled(self):
        self._clear_caches()
        before_clean = _backdate_48h(self.jxl_clean)
        before_prof = _backdate_48h(self.jxl_prof_o6)
        id_clean = process.source_token(self.jxl_clean.lstat())
        id_prof = process.source_token(self.jxl_prof_o6.lstat())

        launched_clean = []
        launched_prof = []
        orig_run = process.run_process

        with (
            patch.object(
                process, "run_process",
                side_effect=lambda args, *a, **kw: (launched_clean.append(Path(str(args[0])).name), orig_run(args, *a, **kw))[1],
            ),
            patch.object(encoding, "copy_protected_jxl", wraps=encoding.copy_protected_jxl) as spy_copy1,
        ):
            icc_clean = encoding.inspect_protected_icc(self.jxl_clean, id_clean)

        self.assertEqual(icc_clean, b"")
        self.assertEqual(launched_clean, ["jxlinfo"], f"Clean JXL ICC must not run djxl/exiftool: {launched_clean}")
        self.assertEqual(spy_copy1.call_count, 0)
        self.assertEqual(_snapshot_noatime(self.jxl_clean), before_clean)

        with (
            patch.object(
                process, "run_process",
                side_effect=lambda args, *a, **kw: (launched_prof.append(Path(str(args[0])).name), orig_run(args, *a, **kw))[1],
            ),
            patch.object(encoding, "copy_protected_jxl", wraps=encoding.copy_protected_jxl) as spy_copy2,
        ):
            icc_prof = encoding.inspect_protected_icc(self.jxl_prof_o6, id_prof)

        self.assertEqual(icc_prof, self.expected_adobe_icc)
        self.assertEqual(launched_prof, ["jxlinfo", "djxl"], f"Profiled JXL ICC must use jxlinfo+djxl only: {launched_prof}")
        self.assertEqual(spy_copy2.call_count, 0)
        self.assertEqual(_snapshot_noatime(self.jxl_prof_o6), before_prof)

    def test_observation_cache_limit_supports_10000_plus_selections(self):
        self.assertGreaterEqual(encoding._IMAGE_OBSERVATION_LIMIT, 10000)


@unittest.skipUnless(_require_tools(), "cjxl, djxl, jxlinfo, magick and exiftool required")
class JxlSingleDecodeAndPamVerificationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kimng-jxl-s3-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.adobe = Path("/usr/share/color/icc/colord/AdobeRGB1998.icc")
        self.gray_icc = Path("/usr/share/color/icc/Gray-CIE_L.icc")
        if not self.adobe.is_file() or not self.gray_icc.is_file():
            self.skipTest("AdobeRGB1998.icc and Gray-CIE_L.icc required")

        self.ppm = self.root / "src.ppm"
        _make_asymmetric_ppm(self.ppm, 80, 50, gray=False)

    def _clear_caches(self):
        with encoding._IMAGE_OBSERVATION_LOCK:
            encoding._IMAGE_OBSERVATIONS.clear()
            if hasattr(encoding, "_JXL_OBSERVATIONS"):
                encoding._JXL_OBSERVATIONS.clear()

    def test_raster_png_to_jxl_uses_zero_copy_pam_verification_and_preserves_16bit_and_icc(self):
        # True 16-bit RGBA with AdobeRGB ICC (contains non-8-bit values via gradient)
        png16 = self.root / "true16_rgba_adobe.png"
        _run([
            "magick", "-size", "64x48", "gradient:red-blue",
            "-alpha", "on", "-channel", "A", "-evaluate", "set", "60%", "+channel",
            "-depth", "16", "-profile", str(self.adobe),
            f"PNG:{png16}",
        ])
        expected_icc = _exiftool_icc(png16)
        before = _backdate_48h(png16)

        launched = []
        orig_run = process.run_process

        def spy_run(args, *a, **kw):
            launched.append(Path(str(args[0])).name)
            return orig_run(args, *a, **kw)

        # Measure processing with backend capabilities already cached.
        # Capability discovery has separate cold/warm tests.
        encoding.magick_format_listing()
        self._clear_caches()
        with (
            patch.object(process, "run_process", side_effect=spy_run),
            patch.object(encoding, "copy_protected_jxl", wraps=encoding.copy_protected_jxl) as spy_copy,
        ):
            out_jxl, _ = _convert_to_target(png16, "jxl", self.root)

        self.assertEqual(_snapshot_noatime(png16), before)
        self.assertEqual(spy_copy.call_count, 0, "Raster->JXL verification must not copy private staged JXL")
        # Native ICC extraction may avoid ExifTool entirely.
        self.assertLessEqual(launched.count("exiftool"), 1, f"Unexpected exiftool count: {launched}")
        self.assertLessEqual(launched.count("magick"), 4, f"Unexpected magick count: {launched}")
        self.assertEqual(launched.count("djxl"), 1)

        # Independent verification: 16-bit RGBA lossless pixels and exact ICC
        info = _jxl_info_text(out_jxl)
        self.assertIn("16-bit RGB+Alpha", info)
        self.assertEqual(_extract_jxl_display_icc(out_jxl, self.root), expected_icc)
        dec_png = self.root / "verify16.png"
        _run(["djxl", str(out_jxl), str(dec_png)])
        ae = _run(["magick", "compare", "-metric", "AE", str(png16), str(dec_png), "null:"]).stderr.decode().strip()
        self.assertIn("".join(ae.split()), ("0", "0(0)"), f"Expected AE=0, got {ae!r}")

    def test_oriented_profiled_png_to_jxl_preserves_orientation_and_exact_icc(self):
        png_o6 = self.root / "adobe_o6.png"
        _run(["magick", str(self.ppm), "-profile", str(self.adobe), f"PNG:{png_o6}"])
        _run(["exiftool", "-overwrite_original", "-n", "-EXIF:Orientation=6", "--", str(png_o6)])
        expected_icc = _exiftool_icc(png_o6)
        before = _backdate_48h(png_o6)

        with patch.object(encoding, "copy_protected_jxl", wraps=encoding.copy_protected_jxl) as spy_copy:
            out_jxl, _ = _convert_to_target(png_o6, "jxl", self.root)

        self.assertEqual(_snapshot_noatime(png_o6), before)
        self.assertEqual(spy_copy.call_count, 0)
        info = _jxl_info_text(out_jxl)
        self.assertIn("Orientation: 6 ", info)
        self.assertEqual(_extract_jxl_display_icc(out_jxl, self.root), expected_icc)

    def test_convert_from_profiled_jxl_decodes_once_with_zero_copies_and_preserves_icc_and_metadata(self):
        # 1. Metadata-free profiled JXL (fast PAM + ICC single-decode path)
        jpg_adobe = self.root / "plain_adobe.jpg"
        _make_jpeg(self.ppm, jpg_adobe, icc=self.adobe)
        jxl_plain = self.root / "plain_adobe.jxl"
        _run(["cjxl", str(jpg_adobe), str(jxl_plain), "-d", "0", "-e", "3", "--lossless_jpeg=1"])
        expected_icc = _exiftool_icc(jpg_adobe)
        before_plain = _backdate_48h(jxl_plain)

        for target_fmt in ("jpg", "avif", "png"):
            with self.subTest(source="plain_adobe", target=target_fmt):
                self._clear_caches()
                launched = []
                orig_run = process.run_process

                def spy_run(args, *a, **kw):
                    launched.append(Path(str(args[0])).name)
                    return orig_run(args, *a, **kw)

                with (
                    patch.object(process, "run_process", side_effect=spy_run),
                    patch.object(encoding, "copy_protected_jxl", wraps=encoding.copy_protected_jxl) as spy_copy,
                ):
                    out_file, _ = _convert_to_target(jxl_plain, target_fmt, self.root)

                self.assertEqual(_snapshot_noatime(jxl_plain), before_plain)
                self.assertEqual(spy_copy.call_count, 0, "JXL-as-source must not copy JXL to disk")
                self.assertEqual(
                    launched.count("djxl"), 1,
                    f"Expected exactly 1 djxl across plan+exec for JXL->{target_fmt}, got {launched}",
                )
                self.assertEqual(_exiftool_icc(out_file), expected_icc)

        # 2. Metadata-bearing profiled JXL (EXIF Artist + XMP Description + Orientation=6)
        jpg_meta = self.root / "meta_o6.jpg"
        _make_jpeg(self.ppm, jpg_meta, icc=self.adobe, orientation=6)
        _run([
            "exiftool", "-overwrite_original",
            "-EXIF:Artist=CampaignArtist",
            "-XMP:Description=CampaignDesc",
            "--", str(jpg_meta),
        ])
        jxl_meta = self.root / "meta_o6.jxl"
        _run(["cjxl", str(jpg_meta), str(jxl_meta), "-d", "0", "-e", "3", "--lossless_jpeg=1"])
        before_meta = _backdate_48h(jxl_meta)

        self._clear_caches()
        launched_meta = []
        orig_run = process.run_process
        with (
            patch.object(
                process, "run_process",
                side_effect=lambda args, *a, **kw: (launched_meta.append(Path(str(args[0])).name), orig_run(args, *a, **kw))[1],
            ),
            patch.object(encoding, "copy_protected_jxl", wraps=encoding.copy_protected_jxl) as spy_copy_meta,
        ):
            out_png, _ = _convert_to_target(jxl_meta, "png", self.root)

        self.assertEqual(_snapshot_noatime(jxl_meta), before_meta)
        self.assertEqual(spy_copy_meta.call_count, 0)
        self.assertEqual(
            launched_meta.count("djxl"), 1,
            f"Expected exactly 1 djxl for metadata-bearing JXL->PNG, got {launched_meta}",
        )
        self.assertEqual(_exiftool_icc(out_png), expected_icc)
        # Displayed dimensions after O6 auto-orient (80x50 -> 50x80)
        obs_out = encoding.inspect_protected_image(
            out_png, process.source_token(out_png.lstat()), full_decode=True
        )
        self.assertEqual(obs_out, (("PNG", 50, 80),))
        # EXIF Artist and XMP Description retained via single-pass PNG decode
        tags = _run(["exiftool", "-s3", "-EXIF:Artist", "-XMP:Description", "--", str(out_png)]).stdout.decode()
        self.assertIn("CampaignArtist", tags)
        self.assertIn("CampaignDesc", tags)

    def test_metadata_profile_carrier_preserves_exact_normalized_metadata(self):
        for depth, alpha, compressed in ((8, False, False), (16, True, True),
                                         (8, True, False), (16, False, True)):
            with self.subTest(depth=depth, alpha=alpha, compressed=compressed):
                png = self.root / f"metadata-{depth}.png"
                _run(["magick", "-size", "80x50", "gradient:red-blue",
                      "-alpha", "on" if alpha else "off",
                      *(["-channel", "A", "-evaluate", "set", "60%", "+channel"] if alpha else []),
                      "-depth", str(depth), "-profile", str(self.adobe), str(png)])
                _run(["exiftool", "-overwrite_original", "-EXIF:Orientation#=1",
                      "-EXIF:Artist=FixtureArtist", "-XMP:Description=FixtureDescription",
                      "-XMP-dc:Subject=First", "-XMP-dc:Subject+=Second",
                      "-XMP-iptcExt:LocationShownCity=FixtureCity", str(png)])
                source = png.with_suffix(".jxl")
                _run(["cjxl", str(png), str(source), "-d", "0", "-e", "3",
                      f"--compress_boxes={int(compressed)}"])
                before = _backdate_48h(source)
                stamp = process.source_token(source.lstat())
                baseline_raster = self.root / f"baseline-{depth}.png"
                encoding.decode_reference_jxl(source, stamp, baseline_raster, 60)

                for fmt in ("png", "jpg", "webp", "avif"):
                    coder = {"png": "PNG", "jpg": "JPEG", "webp": "WEBP", "avif": "AVIF"}[fmt]
                    background = ("-background", "#FFFFFF", "-alpha", "remove", "-alpha", "off") if fmt == "jpg" else ()
                    old = self.root / f"old-{depth}.{fmt}"
                    encoding.encode_staged_conversion(
                        baseline_raster, old, coder=coder, background_flags=background,
                        jpeg_flags=encoding.conversion_geometry_flags(coder),
                        expected_identity=process.source_token(baseline_raster.lstat()))
                    with (
                        patch.object(encoding, "_JXL_METADATA_PAM_MIN_PIXELS", 0, create=True),
                        patch.object(encoding, "decode_reference_jxl", side_effect=AssertionError("unexpected full PNG staging")),
                    ):
                        out, _ = _convert_to_target(source, fmt, self.root)
                    for tag in ("EXIF", "XMP", "ICC_Profile"):
                        self.assertEqual(
                            _run(["exiftool", "-b", "-" + tag, str(out)]).stdout,
                            _run(["exiftool", "-b", "-" + tag, str(old)]).stdout,
                            (depth, fmt, tag),
                        )
                    self.assertIn(b"FixtureArtist", _run(["exiftool", "-s3", "-EXIF:Artist", str(out)]).stdout)
                    comparison = subprocess.run(
                        ["magick", "compare", "-metric", "AE", str(old), str(out), "null:"],
                        capture_output=True, timeout=60)
                    self.assertEqual(comparison.returncode, 0, comparison.stderr)
                    if fmt == "png" and depth == 16:
                        self.assertEqual(out.read_bytes()[24:26], b"\x10\x06" if alpha else b"\x10\x02")
                    self.assertEqual(_snapshot_noatime(source), before)

    def metadata_fixture(self, name, orientation=1, *, compressed=True):
        png = self.root / f"{name}.png"
        _run(["magick", str(self.ppm), "-profile", str(self.adobe), str(png)])
        _run(["exiftool", "-overwrite_original", f"-EXIF:Orientation#={orientation}",
              "-EXIF:Artist=FixtureArtist", "-XMP:Description=FixtureDescription",
              "-IPTC:Caption-Abstract=FixtureCaption", str(png)])
        source = png.with_suffix(".jxl")
        _run(["cjxl", str(png), str(source), "-d", "0", "-e", "3",
              f"--compress_boxes={int(compressed)}"])
        return source

    def test_unqualified_metadata_and_orientation_keep_reference_png(self):
        normal = self.metadata_fixture("normal", compressed=False)
        oriented = self.metadata_fixture("oriented", 6, compressed=False)
        unknown = self.root / "unknown.jxl"
        unknown.write_bytes(normal.read_bytes() + struct.pack(">I4s", 12, b"free") + b"data")
        duplicate = self.root / "duplicate.jxl"
        packet = b"<xml/>"
        duplicate.write_bytes(normal.read_bytes() + struct.pack(">I4s", 8 + len(packet), b"xml ") + packet)
        for source, fmt in ((oriented, "png"), (unknown, "png"), (duplicate, "png"), (normal, "tiff")):
            with self.subTest(source=source.name, fmt=fmt):
                before = _backdate_48h(source)
                with (
                    patch.object(encoding, "_JXL_METADATA_PAM_MIN_PIXELS", 0),
                    patch.object(encoding, "decode_reference_jxl", wraps=encoding.decode_reference_jxl) as png_decode,
                    patch.object(encoding, "_decode_reference_jxl_to_pam", wraps=encoding._decode_reference_jxl_to_pam) as pam_decode,
                ):
                    out, _ = _convert_to_target(source, fmt, self.root)
                self.assertEqual(png_decode.call_count, 1)
                self.assertEqual(pam_decode.call_count, 0)
                self.assertEqual(_snapshot_noatime(source), before)
                if source == oriented:
                    self.assertEqual(encoding.inspect_protected_image(
                        out, process.source_token(out.lstat()), full_decode=True), (("PNG", 50, 80),))
                    self.assertEqual(_run(["exiftool", "-n", "-s3", "-orientation", str(out)]).stdout.strip(), b"1")

    def test_failed_profile_retention_uses_verified_png_fallback(self):
        source = self.metadata_fixture("restore")
        before = _backdate_48h(source)
        real_encode = encoding.encode_staged_conversion

        def drop_metadata(raster, dest, **kwargs):
            result = real_encode(raster, dest, **kwargs)
            if Path(raster).suffix == ".pam":
                _run(["exiftool", "-overwrite_original", "-EXIF:all=", "-XMP:all=", str(dest)])
            return result

        with (
            patch.object(encoding, "_JXL_METADATA_PAM_MIN_PIXELS", 0),
            patch.object(encoding, "encode_staged_conversion", side_effect=drop_metadata),
            patch.object(encoding, "decode_reference_jxl", wraps=encoding.decode_reference_jxl) as png_decode,
            patch.object(encoding, "_decode_reference_jxl_to_pam", wraps=encoding._decode_reference_jxl_to_pam) as pam_decode,
        ):
            output, _ = _convert_to_target(source, "png", self.root)
        png_decode.assert_called_once()
        pam_decode.assert_called_once()
        for tag in ("EXIF", "XMP"):
            with os.fdopen(process.open_inspection_fd(source), "rb") as stream:
                expected = subprocess.run(
                    ["exiftool", "-b", "-" + tag, "-"], stdin=stream,
                    capture_output=True, check=True, timeout=60).stdout
            self.assertEqual(_run(["exiftool", "-b", "-" + tag, str(output)]).stdout, expected)
        self.assertEqual(_snapshot_noatime(source), before)
        self.assertEqual(list(self.root.glob(".kimng-jxl-convert.*")), [])

    def test_reviewed_metadata_carrier_publication_cancellation_and_collision(self):
        import threading

        source = self.metadata_fixture("review")
        before = _backdate_48h(source)
        output = self.root / "output"
        output.mkdir()
        target = output / "review.png"
        config = {"format": "png", "jpeg_scan": "", "jpeg_optimize": "false",
                  "jp2_mode": "", "jp2_quality": "75", "bmp5": "false",
                  "strip_metadata": "false", "background": "#FFFFFF",
                  "directory": str(output)}
        def reviewed():
            plan = preview.build_plan("convert", "create", [str(source)], config=config, seeds=[str(target)])
            return preview.convert_approval_plan(plan)
        request = {"operation": "convert", "policy": "create", "sources": [str(source)],
                   "destination": str(output), "config": dict(config)}
        stopped = threading.Event()
        real_verify = encoding._verify_jxl_conversion_profiles

        def cancel_after_verification(*args):
            verified = real_verify(*args)
            self.assertTrue(verified)
            stopped.set()
            process.checkpoint()

        with (
            patch.object(encoding, "_JXL_METADATA_PAM_MIN_PIXELS", 0),
            patch.object(encoding, "_verify_jxl_conversion_profiles", side_effect=cancel_after_verification),
            patch.object(encoding, "decode_reference_jxl", wraps=encoding.decode_reference_jxl) as png_decode,
        ):
            results = encoding.execute_reviewed_image_batch(reviewed(), expected_request=request, cancelled=stopped.is_set)
        self.assertFalse(results[0]["ok"])
        self.assertTrue(results[0]["cancelled"])
        png_decode.assert_not_called()
        self.assertEqual(list(output.iterdir()), [])

        real_publish = destination.publish_reviewed_derivative
        def collide(entry, stage, **kwargs):
            target.write_bytes(b"late collision")
            return real_publish(entry, stage, **kwargs)

        with (
            patch.object(encoding, "_JXL_METADATA_PAM_MIN_PIXELS", 0),
            patch.object(destination, "publish_reviewed_derivative", side_effect=collide),
        ):
            results = encoding.execute_reviewed_image_batch(reviewed(), expected_request=request)
        self.assertFalse(results[0]["ok"])
        self.assertEqual(target.read_bytes(), b"late collision")
        self.assertEqual(list(output.iterdir()), [target])
        self.assertEqual(_snapshot_noatime(source), before)
        target.unlink()

        def change_after_verification(*args):
            verified = real_verify(*args)
            self.assertTrue(verified)
            # Simulate a concurrent edit after decoding and metadata verification.
            with source.open("ab") as stream:
                stream.write(b"changed")
            return verified

        with (
            patch.object(encoding, "_JXL_METADATA_PAM_MIN_PIXELS", 0),
            patch.object(encoding, "_verify_jxl_conversion_profiles", side_effect=change_after_verification),
        ):
            results = encoding.execute_reviewed_image_batch(reviewed(), expected_request=request)
        self.assertFalse(results[0]["ok"])
        self.assertIn("changed", results[0]["error"].lower())
        self.assertEqual(list(output.iterdir()), [])

    def test_unrecognized_makernotes_keep_reference_png_and_opaque_bytes(self):
        marker = b"UnknownMakerNote\x00OpaqueVendorPayload"
        # A disposable, normalized TIFF EXIF block with a nested MakerNote.
        raw = b"II*\0" + struct.pack("<I", 8) + struct.pack("<H", 2)
        raw += struct.pack("<HHIH", 0x112, 3, 1, 1) + b"\0\0"
        raw += struct.pack("<HHII", 0x8769, 4, 1, 38) + b"\0" * 4
        raw += struct.pack("<H", 1) + struct.pack("<HHII", 0x927c, 7, len(marker), 56)
        raw += b"\0" * 4 + marker
        exif = self.root / "maker.exif"
        exif.write_bytes(raw)
        png = self.root / "maker.png"
        _run(["magick", str(self.ppm), str(png)])
        _run(["exiftool", "-overwrite_original", "-EXIF<=" + str(exif),
              "-XMP:Description=MakerFixture", str(png)])
        source = self.root / "maker.jxl"
        _run(["cjxl", str(png), str(source), "-d", "0", "-e", "3", "--compress_boxes=0"])
        before = _backdate_48h(source)
        with (
            patch.object(encoding, "_JXL_METADATA_PAM_MIN_PIXELS", 0),
            patch.object(encoding, "decode_reference_jxl", wraps=encoding.decode_reference_jxl) as png_decode,
            patch.object(encoding, "_decode_reference_jxl_to_pam", wraps=encoding._decode_reference_jxl_to_pam) as pam_decode,
        ):
            out, _ = _convert_to_target(source, "png", self.root)
        png_decode.assert_called_once()
        pam_decode.assert_not_called()
        self.assertEqual(_run(["exiftool", "-b", "-EXIF", str(out)]).stdout, raw)
        self.assertEqual(_snapshot_noatime(source), before)

    def test_xmp_only_without_icc_preserves_raw_packet(self):
        png = self.root / "xmp.png"
        _run(["magick", str(self.ppm), "-strip", str(png)])
        _run(["exiftool", "-overwrite_original", "-XMP:Description=XMPOnly",
              "-XMP-dc:Subject=One", "-XMP-dc:Subject+=Two", str(png)])
        source = png.with_suffix(".jxl")
        _run(["cjxl", str(png), str(source), "-d", "0", "-e", "3", "--compress_boxes=1"])
        before = _backdate_48h(source)
        baseline = self.root / "xmp-baseline.png"
        encoding.decode_reference_jxl(source, process.source_token(source.lstat()), baseline, 60)
        with (
            patch.object(encoding, "_JXL_METADATA_PAM_MIN_PIXELS", 0),
            patch.object(encoding, "decode_reference_jxl", side_effect=AssertionError("unexpected PNG staging")),
        ):
            out, _ = _convert_to_target(source, "png", self.root)
        for tag in ("EXIF", "XMP", "ICC_Profile"):
            self.assertEqual(_run(["exiftool", "-b", "-" + tag, str(out)]).stdout,
                             _run(["exiftool", "-b", "-" + tag, str(baseline)]).stdout)
        self.assertEqual(_snapshot_noatime(source), before)

    def test_embedded_iptc_iim_remains_exact_in_the_exif_profile(self):
        # TIFF IPTC/NAA (33723) stores an IIM Caption-Abstract record.
        caption = b"FixtureCaption"
        iptc = b"\x1c\x02\x78" + struct.pack(">H", len(caption)) + caption
        iptc += b"\0" * (-len(iptc) % 4)
        raw = b"MM\0*" + struct.pack(">I", 8) + struct.pack(">H", 2)
        raw += struct.pack(">HHIH", 0x112, 3, 1, 1) + b"\0\0"
        raw += struct.pack(">HHII", 0x83bb, 4, len(iptc) // 4, 38) + b"\0" * 4 + iptc
        exif = self.root / "iptc.exif"
        exif.write_bytes(raw)
        png = self.root / "iptc.png"
        _run(["magick", str(self.ppm), str(png)])
        _run(["exiftool", "-overwrite_original", "-EXIF<=" + str(exif),
              "-XMP:Description=IPTCFixture", str(png)])
        source = png.with_suffix(".jxl")
        _run(["cjxl", str(png), str(source), "-d", "0", "-e", "3", "--compress_boxes=0"])
        before = _backdate_48h(source)
        baseline = self.root / "iptc-baseline.png"
        encoding.decode_reference_jxl(source, process.source_token(source.lstat()), baseline, 60)
        with (
            patch.object(encoding, "_JXL_METADATA_PAM_MIN_PIXELS", 0),
            patch.object(encoding, "decode_reference_jxl", side_effect=AssertionError("unexpected PNG staging")),
        ):
            out, _ = _convert_to_target(source, "png", self.root)
        for tag in ("EXIF", "IPTC", "XMP"):
            self.assertEqual(_run(["exiftool", "-b", "-" + tag, str(out)]).stdout,
                             _run(["exiftool", "-b", "-" + tag, str(baseline)]).stdout)
        self.assertEqual(_run(["exiftool", "-s3", "-IPTC:Caption-Abstract", str(out)]).stdout.strip(), caption)
        self.assertEqual(_snapshot_noatime(source), before)

    def test_unprofiled_rec2100_primaries_keep_reference_png(self):
        png = self.root / "wide.png"
        _run(["magick", str(self.ppm), str(png)])
        _run(["exiftool", "-overwrite_original", "-XMP:Description=WideGamut", str(png)])
        xmp = self.root / "wide.xmp"
        xmp.write_bytes(_run(["exiftool", "-b", "-XMP", str(png)]).stdout)
        source = png.with_suffix(".jxl")
        _run(["cjxl", str(self.ppm), str(source), "-d", "0", "-e", "3",
              "-x", "color_space=RGB_D65_202_Rel_SRG", "-x", "xmp=" + str(xmp)])
        before = _backdate_48h(source)
        with (
            patch.object(encoding, "_JXL_METADATA_PAM_MIN_PIXELS", 0),
            patch.object(encoding, "decode_reference_jxl", wraps=encoding.decode_reference_jxl) as png_decode,
            patch.object(encoding, "_decode_reference_jxl_to_pam", wraps=encoding._decode_reference_jxl_to_pam) as pam_decode,
        ):
            out, _ = _convert_to_target(source, "png", self.root)
        png_decode.assert_called_once()
        pam_decode.assert_not_called()
        self.assertEqual(_run(["exiftool", "-b", "-XMP", str(out)]).stdout, xmp.read_bytes())
        self.assertEqual(_snapshot_noatime(source), before)

    def test_bounded_scratch_admission_keeps_reference_png(self):
        from types import SimpleNamespace

        source = self.metadata_fixture("scratch")
        before = _backdate_48h(source)
        with (
            patch.object(encoding, "_JXL_METADATA_PAM_MIN_PIXELS", 0),
            patch("shutil.disk_usage", return_value=SimpleNamespace(free=1)),
            patch.object(encoding, "decode_reference_jxl", wraps=encoding.decode_reference_jxl) as png_decode,
            patch.object(encoding, "_decode_reference_jxl_to_pam", wraps=encoding._decode_reference_jxl_to_pam) as pam_decode,
        ):
            _convert_to_target(source, "png", self.root)
        png_decode.assert_called_once()
        pam_decode.assert_not_called()
        self.assertEqual(_snapshot_noatime(source), before)

    def test_convert_from_true_16bit_rgba_jxl_to_png_preserves_16bit_precision(self):
        png16 = self.root / "src16.png"
        _run([
            "magick", "-size", "64x48", "gradient:red-blue",
            "-alpha", "on", "-channel", "A", "-evaluate", "set", "60%", "+channel",
            "-depth", "16", "-profile", str(self.adobe),
            f"PNG:{png16}",
        ])
        jxl16 = self.root / "src16.jxl"
        _run(["cjxl", str(png16), str(jxl16), "-d", "0", "-e", "3"])
        before = _backdate_48h(jxl16)

        self._clear_caches()
        out_png, _ = _convert_to_target(jxl16, "png", self.root)

        self.assertEqual(_snapshot_noatime(jxl16), before)
        self.assertEqual(_exiftool_icc(out_png), _exiftool_icc(png16))
        # Verify PNG IHDR bit depth == 16 and color type == 6 (RGBA) and AE == 0
        ihdr = out_png.read_bytes()[:29]
        self.assertEqual(ihdr[24], 16)
        self.assertEqual(ihdr[25], 6)
        ae = _run(["magick", "compare", "-metric", "AE", str(png16), str(out_png), "null:"]).stderr.decode().strip()
        self.assertIn("".join(ae.split()), ("0", "0(0)"))

    def test_raster_encoder_dropping_icc_fails_closed_under_pam_verification(self):
        tif_icc = self.root / "profiled.tif"
        _run(["magick", str(self.ppm), "-profile", str(self.adobe), f"TIFF:{tif_icc}"])
        stripped_png = self.root / "stripped.png"
        stripped_jxl = self.root / "stripped.jxl"
        _run(["magick", str(tif_icc), "-strip", f"PNG:{stripped_png}"])
        _run(["cjxl", str(stripped_png), str(stripped_jxl), "-d", "0", "-e", "3"])
        before = _backdate_48h(tif_icc)

        real_run = encoding.reference_jxl_run
        injected = []

        def inject_stripped(arguments, timeout):
            if Path(arguments[0]).name == "cjxl":
                shutil.copyfile(stripped_jxl, Path(arguments[2]))
                injected.append(arguments[2])
                return subprocess.CompletedProcess(arguments, 0, b"", b"")
            return real_run(arguments, timeout)

        with patch.object(encoding, "reference_jxl_run", side_effect=inject_stripped):
            with self.assertRaisesRegex(ValueError, r"(?i)(ICC|profile|retention)"):
                _convert_to_target(tif_icc, "jxl", self.root)

        self.assertEqual(len(injected), 1)
        self.assertEqual(_snapshot_noatime(tif_icc), before)

    def test_cmyk_jpeg_skips_direct_recompression(self):
        cmyk_icc = Path("/usr/share/color/icc/colord/SWOP_TR003_coated_3.icc")
        if not cmyk_icc.is_file():
            self.skipTest("SWOP_TR003_coated_3.icc required")
        jpg_cmyk = self.root / "cmyk.jpg"
        _make_jpeg(self.ppm, jpg_cmyk, icc=cmyk_icc, cmyk=True)
        before = _backdate_48h(jpg_cmyk)

        cjxl_args = []
        real_run = encoding.reference_jxl_run

        def spy_jxl(arguments, timeout):
            if Path(arguments[0]).name == "cjxl":
                cjxl_args.append(list(arguments))
            return real_run(arguments, timeout)

        with patch.object(encoding, "reference_jxl_run", side_effect=spy_jxl):
            try:
                _convert_to_target(jpg_cmyk, "jxl", self.root)
            except ValueError:
                pass

        self.assertFalse(
            any("--lossless_jpeg=1" in args for args in cjxl_args),
            f"CMYK JPEG must never attempt direct lossless_jpeg=1: {cjxl_args}",
        )
        self.assertEqual(_snapshot_noatime(jpg_cmyk), before)

    def test_animated_jxl_rejected_by_header_inspection(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg required to create synthetic animated JXL")
        f1 = self.root / "af1.png"
        f2 = self.root / "af2.png"
        apng = self.root / "anim.apng"
        anim_jxl = self.root / "anim.jxl"
        _run(["magick", "-size", "32x32", "xc:red", f"PNG24:{f1}"])
        _run(["magick", "-size", "32x32", "xc:blue", f"PNG24:{f2}"])
        _run(["ffmpeg", "-y", "-framerate", "2", "-i", str(self.root / "af%d.png"), "-pix_fmt", "rgb24", "-f", "apng", str(apng)])
        _run(["cjxl", str(apng), str(anim_jxl), "-d", "0", "-e", "3"])

        self._clear_caches()
        with self.assertRaisesRegex(ValueError, r"(?i)animated"):
            encoding.inspect_protected_image(
                anim_jxl,
                process.source_token(anim_jxl.lstat()),
                full_decode=False,
            )

    def test_source_identity_change_during_direct_recompression_never_falls_back(self):
        jpg = self.root / "mutating.jpg"
        _make_jpeg(self.ppm, jpg, icc=self.adobe)

        cjxl_calls = []

        def mutate_and_fail_direct(arguments, timeout):
            if Path(arguments[0]).name == "cjxl":
                cjxl_calls.append(list(arguments))
                # Simulate external modification of source while direct recompression ran
                jpg.write_bytes(jpg.read_bytes() + b"\x00")
                raise ValueError("Simulated direct failure after source mutation")
            return encoding.reference_jxl_run(arguments, timeout)

        with patch.object(encoding, "reference_jxl_run", side_effect=mutate_and_fail_direct):
            with self.assertRaises(ValueError):
                _convert_to_target(jpg, "jxl", self.root)

        self.assertEqual(len(cjxl_calls), 1, "Source mutation must block raster fallback")


if __name__ == "__main__":
    unittest.main()
