"""Focused regression tests for lossless JPEG rotation and flipping."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SRC_BIN = Path(__file__).resolve().parents[1] / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))

import kim_jpeg_lossless as jl
from support import Workspace


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _extract_jpeg_sos_payload(data: bytes) -> bytes:
    """Return the entropy-coded scan payload after the Start-Of-Scan header."""
    idx = data.find(b"\xff\xda")
    if idx < 0:
        raise ValueError("Missing JPEG SOS marker")
    hdr_len = int.from_bytes(data[idx + 2:idx + 4], "big")
    end = data.rfind(b"\xff\xd9")
    if end < 0:
        end = len(data)
    return data[idx + 2 + hdr_len:end]


def _make_asymmetric_jpeg(
    path: Path,
    width: int,
    height: int,
    sampling: str = "4:2:0",
    grayscale: bool = False,
) -> Path:
    """Create a real JPEG with four distinct colored quadrants for orientation tests."""
    magick = shutil.which("magick")
    if not magick:
        raise unittest.SkipTest("ImageMagick magick is unavailable")
    # Build an asymmetric PPM so every D4 orientation is visually distinct:
    # top-left: red, top-right: green, bottom-left: blue, bottom-right: yellow
    # plus a bright white marker in the upper-left corner of the top-left quadrant.
    rows = bytearray()
    for y in range(height):
        for x in range(width):
            if x < max(2, width // 8) and y < max(2, height // 8):
                rows.extend((255, 255, 255))
            elif y < height // 2 and x < width // 2:
                rows.extend((220, 40, 40))
            elif y < height // 2:
                rows.extend((40, 200, 40))
            elif x < width // 2:
                rows.extend((40, 60, 220))
            else:
                rows.extend((230, 210, 40))
    ppm = f"P6\n{width} {height}\n255\n".encode("ascii") + bytes(rows)
    cmd = [magick, "ppm:-", "-quality", "95"]
    if grayscale:
        cmd.extend(["-colorspace", "Gray"])
    else:
        cmd.extend(["-sampling-factor", sampling])
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd.append(f"JPEG:{path}")
    subprocess.run(cmd, input=ppm, check=True, capture_output=True)
    return path


def _decoded_rgb(path: Path, *, auto_orient: bool = True) -> tuple[int, int, bytes]:
    magick = shutil.which("magick")
    identify = shutil.which("identify")
    if not magick or not identify:
        raise unittest.SkipTest("ImageMagick tools unavailable")
    cmd = [magick, str(path)]
    if auto_orient:
        cmd.append("-auto-orient")
    dims_cmd = [*cmd, "-format", "%w %h", "info:"]
    dims = subprocess.run(dims_cmd, check=True, capture_output=True, text=True).stdout.strip().split()
    rgb_cmd = [*cmd, "-depth", "8", "rgb:-"]
    rgb = subprocess.run(rgb_cmd, check=True, capture_output=True).stdout
    return int(dims[0]), int(dims[1]), rgb


def _max_channel_diff(a: bytes, b: bytes) -> int:
    if len(a) != len(b):
        return 255
    return max((abs(x - y) for x, y in zip(a, b)), default=0)


class TestLosslessCompositionAndHeader(unittest.TestCase):
    def test_d4_composition_matches_grid_for_all_8_orientations(self):
        base = [[0, 1, 2], [3, 4, 5]]
        for orient in range(1, 9):
            displayed = jl._apply_grid_op(base, jl.EXIF_TO_D4[orient])
            for op in jl.SUPPORTED_OPS:
                composed = jl.compose_transform(op, orient)
                actual = jl._apply_grid_op(base, composed)
                expected = displayed if op == "auto_orient" else jl._apply_grid_op(displayed, op)
                self.assertEqual(
                    actual, expected,
                    f"Mismatch for EXIF orientation={orient}, op={op}, composed={composed}",
                )

    def test_mcu_alignment_rules_across_sampling_factors(self):
        # 4:2:0 -> 16x16 MCU
        self.assertTrue(jl.is_perfect_mcu_alignment("rotate_90", 34, 32, 16, 16)[0])
        self.assertFalse(jl.is_perfect_mcu_alignment("rotate_90", 32, 34, 16, 16)[0])
        self.assertTrue(jl.is_perfect_mcu_alignment("rotate_270", 32, 34, 16, 16)[0])
        self.assertFalse(jl.is_perfect_mcu_alignment("rotate_270", 34, 32, 16, 16)[0])
        self.assertTrue(jl.is_perfect_mcu_alignment("flip_h", 32, 34, 16, 16)[0])
        self.assertFalse(jl.is_perfect_mcu_alignment("flip_h", 34, 32, 16, 16)[0])
        self.assertTrue(jl.is_perfect_mcu_alignment("flip_v", 34, 32, 16, 16)[0])
        self.assertFalse(jl.is_perfect_mcu_alignment("flip_v", 32, 34, 16, 16)[0])
        self.assertFalse(jl.is_perfect_mcu_alignment("rotate_180", 34, 32, 16, 16)[0])
        self.assertFalse(jl.is_perfect_mcu_alignment("rotate_180", 32, 34, 16, 16)[0])
        self.assertTrue(jl.is_perfect_mcu_alignment("rotate_180", 32, 32, 16, 16)[0])
        self.assertTrue(jl.is_perfect_mcu_alignment("transpose", 34, 26, 16, 16)[0])
        self.assertFalse(jl.is_perfect_mcu_alignment("transverse", 34, 26, 16, 16)[0])

    def test_bitstream_detection_ignores_misleading_extensions(self):
        if not shutil.which("jpegtran") or not shutil.which("magick"):
            self.skipTest("jpegtran and magick required")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Real JPEG with .png extension
            jpeg_as_png = _make_asymmetric_jpeg(root / "disguised.png", 32, 32, "4:2:0")
            plan = jl.plan_lossless_transform(jpeg_as_png, "-rotate", "90")
            self.assertTrue(plan.is_jpeg)
            self.assertTrue(plan.eligible)
            self.assertEqual(plan.method, "lossless")

            # Real PNG with .jpg extension
            png_as_jpg = root / "not_really.jpg"
            subprocess.run(
                [shutil.which("magick"), "-size", "32x32", "xc:navy", f"PNG:{png_as_jpg}"],
                check=True, capture_output=True,
            )
            plan_png = jl.plan_lossless_transform(png_as_jpg, "-rotate", "90")
            self.assertFalse(plan_png.is_jpeg)
            self.assertFalse(plan_png.eligible)
            self.assertEqual(plan_png.method, "reencode")

    def test_missing_jpegtran_discloses_reencode_and_execute_fails_closed(self):
        if not shutil.which("magick"):
            self.skipTest("magick required")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _make_asymmetric_jpeg(root / "aligned.jpg", 32, 32, "4:2:0")
            plan = jl.plan_lossless_transform(src, "-rotate", "90", jpegtran_path="")
            self.assertFalse(plan.eligible)
            self.assertEqual(plan.method, "reencode")
            self.assertEqual(plan.summary, "JPEG re-encoding")
            self.assertEqual(plan.reason, "Lossless JPEG support is unavailable.")
            self.assertNotIn("jpegtran", plan.summary.lower())
            self.assertNotIn("jpegtran", plan.reason.lower())

            out = root / "out.jpg"
            with self.assertRaises(ValueError):
                jl.execute_lossless_transform(src, out, "-rotate", "90", jpegtran_path="")
            self.assertFalse(out.exists())


class TestLosslessExecution(unittest.TestCase):
    def setUp(self):
        if not shutil.which("jpegtran") or not shutil.which("magick") or not shutil.which("exiftool"):
            self.skipTest("jpegtran, magick, and exiftool are required")
        self.tmp = Path(tempfile.mkdtemp(prefix="kimng-lossless-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_lossless_roundtrip_all_sampling_factors_and_operations(self):
        cases = [
            ("4:4:4", False, 24, 16),
            ("4:2:2", False, 32, 16),
            ("4:2:0", False, 32, 32),
            ("grayscale", True, 24, 16),
        ]
        pairs = [
            (("-rotate", "90"), ("-rotate", "270")),
            (("-rotate", "180"), ("-rotate", "180")),
            (("-flip", ""), ("-flip", "")),
            (("-flop", ""), ("-flop", "")),
        ]
        for label, gray, w, h in cases:
            src = _make_asymmetric_jpeg(
                self.tmp / f"src_{label.replace(':', '')}.jpg",
                w, h, sampling="4:4:4" if gray else label, grayscale=gray,
            )
            orig_w, orig_h, orig_rgb = _decoded_rgb(src, auto_orient=False)
            # Normalize Huffman tables once with identity jpegtran so we can
            # assert byte-identical entropy-coded DCT scan payloads across round-trips.
            canonical_src = self.tmp / f"canon_{label.replace(':', '')}.jpg"
            subprocess.run(
                [shutil.which("jpegtran"), "-copy", "all", "-outfile", str(canonical_src), str(src)],
                check=True, capture_output=True,
            )
            orig_sos = _extract_jpeg_sos_payload(canonical_src.read_bytes())

            for (op1, ang1), (op2, ang2) in pairs:
                mid = self.tmp / f"mid_{label.replace(':', '')}_{op1.lstrip('-')}_{ang1}.jpg"
                back = self.tmp / f"back_{label.replace(':', '')}_{op1.lstrip('-')}_{ang1}.jpg"

                plan = jl.plan_lossless_transform(src, op1, ang1)
                self.assertTrue(plan.eligible, f"{label} {op1} {ang1}: {plan.reason}")
                self.assertEqual(plan.method, "lossless")

                jl.execute_lossless_transform(src, mid, op1, ang1)
                jl.execute_lossless_transform(mid, back, op2, ang2)

                back_w, back_h, back_rgb = _decoded_rgb(back, auto_orient=False)
                self.assertEqual((back_w, back_h), (orig_w, orig_h))
                # True coefficient-domain losslessness: exact zero pixel drift
                # AND byte-identical entropy-coded JPEG DCT scan payload after round-trip!
                self.assertEqual(back_rgb, orig_rgb, f"Pixel drift on {label} {op1} {ang1}")
                self.assertEqual(
                    _extract_jpeg_sos_payload(back.read_bytes()),
                    orig_sos,
                    f"JPEG DCT scan payload changed on lossless round-trip {label} {op1} {ang1}",
                )

    def test_non_aligned_jpeg_is_ineligible_and_never_trimmed(self):
        src = _make_asymmetric_jpeg(self.tmp / "non_aligned.jpg", 34, 26, "4:2:0")
        plan = jl.plan_lossless_transform(src, "-rotate", "90")
        self.assertTrue(plan.is_jpeg)
        self.assertFalse(plan.eligible)
        self.assertEqual(plan.method, "reencode")
        self.assertEqual(
            plan.reason,
            "Image dimensions prevent lossless transformation. Re-encoding avoids cropping.",
        )

        out = self.tmp / "should_not_exist.jpg"
        with self.assertRaises(ValueError):
            jl.execute_lossless_transform(src, out, "-rotate", "90")
        self.assertFalse(out.exists())

    def test_all_8_exif_orientations_composed_with_rotations_flips_and_thumbnail(self):
        upright = _make_asymmetric_jpeg(self.tmp / "upright.jpg", 32, 16, "4:2:0")
        upright_thumb = _make_asymmetric_jpeg(self.tmp / "upright_thumb.jpg", 16, 8, "4:2:0")
        exiftool = shutil.which("exiftool")
        jpegtran = shutil.which("jpegtran")

        # Inverse D4 map: raw = inverse(display)(upright) so display(raw) == upright.
        inverse_d4 = {
            1: "identity",
            2: "flip_h",
            3: "rotate_180",
            4: "flip_v",
            5: "transpose",
            6: "rotate_270",
            7: "transverse",
            8: "rotate_90",
        }

        ops = [
            ("-rotate", "90"),
            ("-rotate", "270"),
            ("-rotate", "180"),
            ("-flip", ""),
            ("-flop", ""),
            ("-auto-orient", ""),
        ]

        # Precompute expected visual result for each op applied to upright.
        expected_visual = {}
        for op, ang in ops:
            ref = self.tmp / f"ref_{op.lstrip('-')}_{ang}.jpg"
            if op == "-auto-orient":
                shutil.copyfile(upright, ref)
            else:
                jl.execute_lossless_transform(upright, ref, op, ang)
            expected_visual[(op, ang)] = _decoded_rgb(ref, auto_orient=True)

        for orient in range(1, 9):
            inv = inverse_d4[orient]
            src = self.tmp / f"orient_{orient}.jpg"
            thumb = self.tmp / f"thumb_{orient}.jpg"
            cmd_src = [jpegtran, "-copy", "none", *jl.D4_JPEGTRAN_ARGS[inv], "-outfile", str(src), str(upright)]
            subprocess.run(cmd_src, check=True, capture_output=True)
            cmd_th = [jpegtran, "-copy", "none", *jl.D4_JPEGTRAN_ARGS[inv], "-outfile", str(thumb), str(upright_thumb)]
            subprocess.run(cmd_th, check=True, capture_output=True)

            raw_hdr = jl.inspect_jpeg_header(src)
            subprocess.run(
                [
                    exiftool, "-overwrite_original", "-n",
                    f"-EXIF:Orientation#={orient}",
                    f"-EXIF:ExifImageWidth={raw_hdr.width}",
                    f"-EXIF:ExifImageHeight={raw_hdr.height}",
                    f"-EXIF:ThumbnailImage<={thumb}",
                    "--", str(src),
                ],
                check=True, capture_output=True,
            )

            for op, ang in ops:
                out = self.tmp / f"out_o{orient}_{op.lstrip('-')}_{ang}.jpg"
                tw, th = jl.execute_lossless_transform(src, out, op, ang)
                exp_w, exp_h, exp_rgb = expected_visual[(op, ang)]
                act_w, act_h, act_rgb = _decoded_rgb(out, auto_orient=True)
                self.assertEqual((tw, th), (exp_w, exp_h), f"orient={orient} {op} {ang}")
                self.assertEqual((act_w, act_h), (exp_w, exp_h), f"orient={orient} {op} {ang}")
                self.assertEqual(
                    _max_channel_diff(act_rgb, exp_rgb), 0,
                    f"Visual mismatch for orient={orient} {op} {ang}",
                )

                # Verify normalized EXIF orientation & updated EXIF dimensions
                meta = json.loads(
                    subprocess.run(
                        [exiftool, "-j", "-n", "-EXIF:Orientation", "-EXIF:ExifImageWidth",
                         "-EXIF:ExifImageHeight", "--", str(out)],
                        check=True, capture_output=True, text=True,
                    ).stdout
                )[0]
                self.assertEqual(meta.get("Orientation"), 1, f"orient={orient} {op} {ang}")
                self.assertEqual(meta.get("ExifImageWidth"), exp_w, f"orient={orient} {op} {ang}")
                self.assertEqual(meta.get("ExifImageHeight"), exp_h, f"orient={orient} {op} {ang}")

                # Verify embedded thumbnail orientation matches main image aspect ratio
                out_thumb_bytes = subprocess.run(
                    [exiftool, "-b", "-EXIF:ThumbnailImage", "--", str(out)],
                    check=True, capture_output=True,
                ).stdout
                self.assertTrue(out_thumb_bytes.startswith(b"\xff\xd8"))
                th_hdr = jl._parse_jpeg_header_bytes(out_thumb_bytes)
                self.assertIsNotNone(th_hdr)
                self.assertEqual(th_hdr.width > th_hdr.height, exp_w > exp_h)

    def test_preserves_exif_iptc_xmp_and_icc_profile(self):
        src = _make_asymmetric_jpeg(self.tmp / "tagged.jpg", 32, 32, "4:2:0")
        exiftool = shutil.which("exiftool")
        magick = shutil.which("magick")
        # Extract an ICC profile via ImageMagick if a system ICC exists, else generate sRGB.
        icc_candidates = [
            Path("/usr/share/color/icc/colord/sRGB.icc"),
            Path("/usr/share/color/icc/sRGB.icc"),
        ]
        icc_path = next((p for p in icc_candidates if p.is_file()), None)
        if icc_path is None:
            icc_path = self.tmp / "srgb.icc"
            subprocess.run(
                [magick, "-size", "4x4", "xc:white", "-colorspace", "sRGB", f"ICC:{icc_path}"],
                check=False, capture_output=True,
            )

        tags = [
            "-EXIF:Artist=KIMng Lossless Photographer",
            "-EXIF:DateTimeOriginal=2026:11:28 12:34:56",
            "-IPTC:By-line=KIMng IPTC Author",
            "-IPTC:Caption-Abstract=Preserved IPTC Caption",
            "-XMP:Title=Preserved XMP Title",
        ]
        if icc_path and icc_path.is_file() and icc_path.stat().st_size > 0:
            tags.append(f"-ICC_Profile<={icc_path}")

        subprocess.run(
            [exiftool, "-overwrite_original", *tags, "--", str(src)],
            check=True, capture_output=True,
        )
        orig_icc = subprocess.run(
            [exiftool, "-b", "-ICC_Profile", "--", str(src)],
            check=True, capture_output=True,
        ).stdout

        out = self.tmp / "tagged_rot90.jpg"
        jl.execute_lossless_transform(src, out, "-rotate", "90")

        meta = json.loads(
            subprocess.run(
                [exiftool, "-j", "-EXIF:Artist", "-EXIF:DateTimeOriginal",
                 "-IPTC:By-line", "-IPTC:Caption-Abstract", "-XMP:Title", "--", str(out)],
                check=True, capture_output=True, text=True,
            ).stdout
        )[0]
        self.assertEqual(meta.get("Artist"), "KIMng Lossless Photographer")
        self.assertEqual(meta.get("DateTimeOriginal"), "2026:11:28 12:34:56")
        self.assertEqual(meta.get("By-line"), "KIMng IPTC Author")
        self.assertEqual(meta.get("Caption-Abstract"), "Preserved IPTC Caption")
        self.assertEqual(meta.get("Title"), "Preserved XMP Title")
        out_icc = subprocess.run(
            [exiftool, "-b", "-ICC_Profile", "--", str(out)],
            check=True, capture_output=True,
        ).stdout
        self.assertEqual(out_icc, orig_icc)


class TestLosslessWorkflows(unittest.TestCase):
    def setUp(self):
        if not shutil.which("jpegtran") or not shutil.which("magick") or not shutil.which("exiftool"):
            self.skipTest("jpegtran, magick, and exiftool are required")
        self.w = Workspace()
        self.w.subprocess_timeout = 30
        self.w.use_real_transform()
        self.w.use_real_mv()
        self.jpegtran_link = self.w.bin / "jpegtran"
        self.jpegtran_link.symlink_to(shutil.which("jpegtran"))

    def tearDown(self):
        self.w.close()

    def _age_file(self, path: Path) -> os.stat_result:
        old = 1_700_000_000_123_456_789
        os.utime(path, ns=(old, old))
        return os.lstat(path)

    def _install_auto_rotate_driver(self, *, custom_angle=None, unlink_jpegtran=None):
        helper = self.w.control / "kim_action_dialog.py"
        original = self.w.control / "kim_action_dialog_real.py"
        if not original.exists():
            shutil.copyfile(helper, original)
        (self.w.control / "auto-rotate-opts.json").write_text(json.dumps({
            "custom_angle": custom_angle,
            "unlink_jpegtran": str(unlink_jpegtran) if unlink_jpegtran else None,
        }))
        helper.write_text(
            "import json\n"
            "from pathlib import Path\n"
            "from kim_action_dialog_real import *\n"
            "import kim_action_dialog_real as ui\n"
            "root = Path(__file__).parent\n"
            "opts = json.loads((root / 'auto-rotate-opts.json').read_text())\n"
            "orig_batch = ui.TransformBatchDialog.exec\n"
            "orig_review = ui.RotateReviewDialog.exec\n"
            "orig_workflow = ui.run_transform_workflow\n"
            "def batch_exec(dialog):\n"
            "    adjusted = {'done': False}\n"
            "    def step():\n"
            "        if dialog.counts['pending'] or dialog.tasks:\n"
            "            ui.QTimer.singleShot(10, step)\n"
            "            return\n"
            "        if opts.get('custom_angle') is not None and not adjusted['done']:\n"
            "            adjusted['done'] = True\n"
            "            dialog.set_row_action(0, 'custom', opts['custom_angle'])\n"
            "            ui.QTimer.singleShot(10, step)\n"
            "            return\n"
            "        dialog.apply.click()\n"
            "    ui.QTimer.singleShot(0, step)\n"
            "    return orig_batch(dialog)\n"
            "def review_exec(dialog):\n"
            "    ui.QTimer.singleShot(0, dialog.apply_button.click)\n"
            "    return orig_review(dialog)\n"
            "ui.TransformBatchDialog.exec = batch_exec\n"
            "ui.RotateReviewDialog.exec = review_exec\n"
            "def run_transform_workflow(preset, files, **kwargs):\n"
            "    outcome = orig_workflow(preset, files, **kwargs)\n"
            "    if opts.get('unlink_jpegtran'):\n"
            "        Path(opts['unlink_jpegtran']).unlink(missing_ok=True)\n"
            "    return outcome\n"
        )

    def test_end_to_end_lossless_rotate_create_preserves_source_and_skips_magick(self):
        src = _make_asymmetric_jpeg(self.w.path("input/aligned.jpg"), 32, 16, "4:2:0")
        before_sha = _sha256(src)
        before_stat = self._age_file(src)
        self._install_auto_rotate_driver()

        result = self.w.python_action("kim_transform.py", "rotate", "--angle", "90", "--", src)
        self.assertEqual(result.returncode, 0, result.stderr)

        # Eligible JPEG must NOT invoke ImageMagick magick!
        self.assertFalse(any(c["tool"] == "magick" for c in result.calls), result.calls)

        out = src.parent / "aligned_rotated.jpg"
        self.assertTrue(out.is_file())
        hdr = jl.inspect_jpeg_header(out)
        self.assertEqual((hdr.width, hdr.height), (16, 32))

        # Source identity, SHA-256, size, atime_ns, mtime_ns, ctime_ns untouched!
        after_stat = os.lstat(src)
        self.assertEqual(after_stat.st_size, before_stat.st_size)
        self.assertEqual(after_stat.st_atime_ns, before_stat.st_atime_ns)
        self.assertEqual(after_stat.st_mtime_ns, before_stat.st_mtime_ns)
        self.assertEqual(after_stat.st_ctime_ns, before_stat.st_ctime_ns)
        self.assertEqual(_sha256(src), before_sha)

    def test_end_to_end_lossless_rotate_overwrite_preserves_policy_and_skips_magick(self):
        # Rotate is strictly create-only in the consolidated image architecture;
        # even when overwrite preference is set, it publishes a lossless copy
        # without invoking magick and leaves the original untouched.
        src = _make_asymmetric_jpeg(self.w.path("input/aligned_ow.jpg"), 32, 16, "4:2:0")
        before_sha = _sha256(src)
        before_stat = self._age_file(src)
        self.w.approve_overwrite()
        self._install_auto_rotate_driver()

        result = self.w.python_action("kim_transform.py", "rotate", "--angle", "90", "--", src)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(c["tool"] == "magick" for c in result.calls), result.calls)

        out = src.parent / "aligned_ow_rotated.jpg"
        self.assertTrue(out.is_file())
        hdr = jl.inspect_jpeg_header(out)
        self.assertEqual((hdr.width, hdr.height), (16, 32))
        self.assertEqual(_sha256(src), before_sha)
        self.assertEqual(os.lstat(src).st_mtime_ns, before_stat.st_mtime_ns)

    def test_end_to_end_lossless_flip_review_preserves_source_and_skips_magick(self):
        from test_flip import automate_flip_review

        src = _make_asymmetric_jpeg(self.w.path("input/flip_aligned.jpg"), 32, 16, "4:2:0")
        before_sha = _sha256(src)
        before_stat = self._age_file(src)
        automate_flip_review(self.w)

        result = self.w.python_action("kim_transform.py", "flipflop", "flop", "--", src)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(c["tool"] == "magick" for c in result.calls), result.calls)

        out = src.parent / "flip_aligned_flopped_horizontal.jpg"
        self.assertTrue(out.is_file())
        hdr = jl.inspect_jpeg_header(out)
        self.assertEqual((hdr.width, hdr.height), (32, 16))

        after_stat = os.lstat(src)
        self.assertEqual(after_stat.st_size, before_stat.st_size)
        self.assertEqual(after_stat.st_atime_ns, before_stat.st_atime_ns)
        self.assertEqual(after_stat.st_mtime_ns, before_stat.st_mtime_ns)
        self.assertEqual(after_stat.st_ctime_ns, before_stat.st_ctime_ns)
        self.assertEqual(_sha256(src), before_sha)

    def test_end_to_end_non_aligned_jpeg_uses_magick_without_cropping(self):
        src = _make_asymmetric_jpeg(self.w.path("input/odd.jpg"), 34, 26, "4:2:0")
        self._install_auto_rotate_driver()

        result = self.w.python_action("kim_transform.py", "rotate", "--angle", "90", "--", src)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len([c for c in result.calls if c["tool"] == "magick"]), 1)

        out = src.parent / "odd_rotated.jpg"
        self.assertTrue(out.is_file())
        hdr = jl.inspect_jpeg_header(out)
        self.assertEqual((hdr.width, hdr.height), (26, 34))

    def test_end_to_end_custom_angle_retains_imagemagick_resampling(self):
        src = _make_asymmetric_jpeg(self.w.path("input/aligned.jpg"), 32, 32, "4:2:0")
        self._install_auto_rotate_driver(custom_angle=45.0)

        result = self.w.python_action("kim_transform.py", "rotate", "--custom", "--", src)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len([c for c in result.calls if c["tool"] == "magick"]), 1)

    def test_approved_lossless_fails_closed_when_jpegtran_missing_no_silent_fallback(self):
        src = _make_asymmetric_jpeg(self.w.path("input/aligned.jpg"), 32, 16, "4:2:0")
        before_sha = _sha256(src)
        # Approve a real lossless plan in RotateBatchDialog/RotateReviewDialog,
        # then remove jpegtran before execution.
        self._install_auto_rotate_driver(unlink_jpegtran=self.jpegtran_link)

        result = self.w.python_action("kim_transform.py", "rotate", "--preview", "--angle", "90", "--", src)
        self.assertNotEqual(result.returncode, 0)
        # Must NOT silently fall back to magick!
        self.assertFalse(any(c["tool"] == "magick" for c in result.calls), result.calls)
        self.assertEqual(_sha256(src), before_sha)
        self.assertFalse((src.parent / "aligned_rotated.jpg").exists())

    def test_review_dialogs_disclose_per_image_method_for_mixed_selection(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        import kim_action_dialog as ui

        app = QApplication.instance() or QApplication([])
        aligned = _make_asymmetric_jpeg(self.w.path("mixed/aligned.jpg"), 32, 32, "4:2:0")
        odd = _make_asymmetric_jpeg(self.w.path("mixed/odd.jpg"), 34, 26, "4:2:0")
        png = self.w.png("mixed/sample.png")

        # Rotate configuration and mandatory Review Changes.
        rot_dlg = ui.TransformBatchDialog(
            [str(aligned), str(odd), str(png)], "90"
        )

        while rot_dlg.counts["pending"] or rot_dlg.tasks:
            app.processEvents()
            app.processEvents()

        self.assertEqual(
            [row["method"] for row in rot_dlg.rows],
            ["lossless", "reencode", "reencode"],
        )

        expected_summaries = [
            "Lossless JPEG",
            "JPEG re-encoding",
            "Standard transformation",
        ]

        self.assertEqual(
            [row["method_summary"] for row in rot_dlg.rows],
            expected_summaries,
        )

        plan, rows, errors = rot_dlg.build_review_plan()
        self.assertFalse(errors, errors)
        self.assertIsNotNone(plan)

        review = ui.RotateReviewDialog(
            rot_dlg, plan, rows, errors
        )

        try:
            self.assertEqual(
                [
                    review.table.item(i, 3).text()
                    for i in range(3)
                ],
                ["Lossless", "Re-encode", "Re-encode"],
            )

            for index, expected in enumerate(expected_summaries):
                tooltip = review.table.item(index, 3).toolTip()
                self.assertIn(expected, tooltip)
                self.assertNotIn("jpegtran", tooltip.lower())
        finally:
            review.reject()

        # Custom rotation must update the actual method disclosure.
        rot_dlg.set_row_action(0, "custom", 90.0)
        while rot_dlg.counts["pending"] or rot_dlg.tasks:
            app.processEvents()
        self.assertEqual(rot_dlg.rows[0]["method"], "lossless")

        rot_dlg.set_row_action(0, "custom", 45.0)
        while rot_dlg.counts["pending"] or rot_dlg.tasks:
            app.processEvents()

        self.assertEqual(
            rot_dlg.rows[0]["method"], "reencode"
        )
        self.assertEqual(
            rot_dlg.rows[0]["method_summary"],
            "Re-encoding (custom angle)",
        )

        # Flip configuration and its current shared Review Changes.
        flip_dlg = ui.TransformBatchDialog(
            [str(aligned), str(odd), str(png)], "flop"
        )

        while flip_dlg.counts["pending"] or flip_dlg.tasks:
            app.processEvents()
            app.processEvents()

        self.assertEqual(
            [row["method"] for row in flip_dlg.rows],
            ["lossless", "reencode", "reencode"],
        )
        self.assertEqual(
            [row["method_summary"] for row in flip_dlg.rows],
            expected_summaries,
        )

        plan, rows, errors = flip_dlg.build_review_plan()
        self.assertFalse(errors, errors)
        self.assertIsNotNone(plan)

        import kim_image_encoding as encoding

        review = ui.RotateReviewDialog(
            flip_dlg,
            plan,
            rows,
            errors,
            window_title="KIMng - Flip and Flop - Review Changes",
            plan_verifier=encoding.verify_reviewed_transform,
        )

        try:
            self.assertEqual(
                [
                    review.table.item(i, 3).text()
                    for i in range(3)
                ],
                ["Lossless", "Re-encode", "Re-encode"],
            )

            for index, expected in enumerate(expected_summaries):
                tooltip = review.table.item(index, 3).toolTip()
                self.assertIn(expected, tooltip)
                self.assertNotIn("jpegtran", tooltip.lower())
        finally:
            review.reject()

        flip_dlg.reject()
        rot_dlg.reject()

    def test_install_inventory_and_dependency_registration(self):
        repo = Path(__file__).resolve().parents[1]
        inv = (repo / "tools" / "install_inventory.sh").read_text()
        inst = (repo / "install.sh").read_text()
        self.assertIn("src/bin/kim_jpeg_lossless.py|bin/kim_jpeg_lossless.py|0644", inv)
        self.assertIn(
            "optional|jpegtran|jpegtran|Lossless JPEG transforms",
            (repo / "src/bin/kim_dependencies.sh").read_text().splitlines(),
        )
        self.assertIn("apt:jpegtran) echo libjpeg-turbo-progs ;;", inst)
        self.assertIn("dnf:jpegtran) echo libjpeg-turbo-utils ;;", inst)
        self.assertIn("pacman:jpegtran) echo libjpeg-turbo ;;", inst)


class TestInstallerPackageManagementProhibition(unittest.TestCase):
    """Ordinary installations must never manage system packages."""

    def setUp(self):
        self.repo = Path(__file__).resolve().parents[1]
        self.tmp = Path(tempfile.mkdtemp(prefix="kimng-install-jpegtran-"))
        self.prefix = self.tmp / "kio" / "servicemenus"
        self.fake_bin = self.tmp / "bin"
        self.fake_bin.mkdir(parents=True)
        self.log = self.tmp / "package-manager-called.log"

        # Populate fake_bin with real system tools EXCEPT jpegtran, sudo, apt-get, dnf, pacman, kbuildsycoca6.
        for tool in (
            "bash", "sh", "python3", "id", "hostname", "mkdir", "rm", "mv", "cp", "cat", "sed", "stat", "cmp",
            "chmod", "install", "mktemp", "grep", "find", "dirname", "pwd",
            "magick", "identify", "exiftool", "kdialog", "qdbus", "qdbus6",
            "ffmpeg", "ffprobe", "xdg-open", "pdftoppm",
        ):
            real = shutil.which(tool)
            if real and not (self.fake_bin / tool).exists():
                (self.fake_bin / tool).symlink_to(real)

        # Stub kbuildsycoca6 to avoid touching the host KDE cache.
        kbs = self.fake_bin / "kbuildsycoca6"
        kbs.write_text("#!/bin/sh\nexit 0\n")
        kbs.chmod(0o755)


        # No package manager or privilege escalation command
        # may execute during an ordinary KIMng installation.
        for name in (
            "sudo", "apt", "apt-get", "dnf", "pacman",
            "zypper", "pkcon", "pip", "pip3", "pkexec",
        ):
            stub = self.fake_bin / name

            stub.write_text(
                "#!/bin/sh\n"
                f"printf '%s\\n' \"{name} $*\" "
                f">> {str(self.log)!r}\n"
                "exit 97\n"
            )

            stub.chmod(0o755)

        self.assertFalse(
            (self.fake_bin / "jpegtran").exists()
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_install(self, os_release_text: str, extra_env: dict[str, str] | None = None):
        os_rel = self.tmp / "os-release"
        os_rel.write_text(os_release_text)
        env = {
            "HOME": str(self.tmp / "home"),
            "XDG_DATA_HOME": str(self.tmp / "data"),
            "XDG_CONFIG_HOME": str(self.tmp / "config"),
            "XDG_CACHE_HOME": str(self.tmp / "cache"),
            "XDG_STATE_HOME": str(self.tmp / "state"),
            "PATH": str(self.fake_bin),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "QT_QPA_PLATFORM": "offscreen",
            "KIMNG_OS_RELEASE_FILE": str(os_rel),
        }
        for key in ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
            Path(env[key]).mkdir(parents=True, exist_ok=True)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["bash", str(self.repo / "install.sh"), "--prefix", str(self.prefix)],
            cwd=self.repo,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_failed_dependency_inventory_stops_before_installation(self):
        (self.fake_bin / "cat").unlink()
        self.prefix.mkdir(parents=True)
        unrelated = self.prefix / "other.desktop"
        unrelated.write_bytes(b"unrelated")
        result = self._run_install("ID=customlinux\n")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("dependency inventory", result.stderr)
        self.assertNotIn("0/0", result.stdout)
        self.assertEqual(list(self.prefix.iterdir()), [unrelated])
        self.assertEqual(unrelated.read_bytes(), b"unrelated")


    def assert_safe_install(self, result, expected_package=None):
        self.assertEqual(
            result.returncode,
            0,
            result.stderr + "\n" + result.stdout,
        )

        self.assertFalse(
            self.log.exists(),
            self.log.read_text() if self.log.exists() else "",
        )

        self.assertFalse(
            (self.fake_bin / "jpegtran").exists(),
            "The installer must not create a missing dependency.",
        )

        self.assertTrue(
            (
                self.prefix / "kimng" / "bin"
                / "kim_jpeg_lossless.py"
            ).is_file()
        )

        self.assertIn("jpegtran", result.stdout)
        self.assertIn("Lossless JPEG", result.stdout)

        self.assertNotIn(
            "Provisioning optional dependency",
            result.stdout,
        )

        if expected_package is not None:
            self.assertIn(expected_package, result.stdout)

    def test_ubuntu_recommends_package_without_installing_it(self):
        result = self._run_install(
            'PRETTY_NAME="Ubuntu"\nID=ubuntu\nID_LIKE=debian\n'
        )

        self.assert_safe_install(
            result,
            "libjpeg-turbo-progs",
        )

    def test_fedora_recommends_package_without_installing_it(self):
        result = self._run_install(
            'PRETTY_NAME="Fedora Linux"\nID=fedora\n'
        )

        self.assert_safe_install(
            result,
            "libjpeg-turbo-utils",
        )

    def test_arch_recommends_package_without_installing_it(self):
        result = self._run_install(
            'PRETTY_NAME="Arch Linux"\nID=arch\n'
        )

        self.assert_safe_install(
            result,
            "libjpeg-turbo",
        )

    def test_legacy_authorization_cannot_enable_package_management(self):
        for value in ("1", "0", "yes", "no"):
            with self.subTest(legacy_override=value):
                result = self._run_install(
                    'PRETTY_NAME="Ubuntu"\nID=ubuntu\n',
                    {"KIMNG_AUTO_INSTALL_DEPS": value},
                )

                self.assert_safe_install(
                    result,
                    "libjpeg-turbo-progs",
                )

    def test_unknown_distribution_installs_without_package_management(self):
        result = self._run_install(
            'PRETTY_NAME="Custom Linux"\nID=customlinux\n'
        )

        self.assert_safe_install(result)


class TestNativeRotateReviewWorkflow(unittest.TestCase):
    """End-to-end tests for native Rotate config -> Review Changes -> Apply workflow."""

    def setUp(self):
        if not shutil.which("jpegtran") or not shutil.which("magick") or not shutil.which("exiftool"):
            self.skipTest("jpegtran, magick, and exiftool are required")
        self.w = Workspace()
        self.w.subprocess_timeout = 30
        self.w.use_real_transform()
        self.w.use_real_mv()
        (self.w.bin / "jpegtran").symlink_to(shutil.which("jpegtran"))

    def tearDown(self):
        self.w.close()

    def _age_file(self, path: Path) -> os.stat_result:
        old = 1_700_000_000_123_456_789
        os.utime(path, ns=(old, old))
        return os.lstat(path)

    def _install_rotate_driver(self, options: dict) -> Path:
        helper = self.w.control / "kim_action_dialog.py"
        original = self.w.control / "kim_action_dialog_real.py"
        if not original.exists():
            shutil.copyfile(helper, original)
        (self.w.control / "rotate-test-options.json").write_text(json.dumps(options))
        log_path = self.w.control / "rotate-ui-log.json"
        helper.write_text(
            "import json, traceback\n"
            "from pathlib import Path\n"
            "from kim_action_dialog_real import *\n"
            "import kim_action_dialog_real as ui\n"
            "from PySide6.QtWidgets import QMessageBox\n"
            "root = Path(__file__).parent\n"
            "opts = json.loads((root / 'rotate-test-options.json').read_text())\n"
            "log = {'config_visits': 0, 'review_visits': 0, 'confirm_calls': 0}\n"
            "orig_batch_exec = ui.TransformBatchDialog.exec\n"
            "orig_review_exec = ui.RotateReviewDialog.exec\n"
            "orig_workflow = ui.run_transform_workflow\n"
            "def _planned_angles(dialog):\n"
            "    out = []\n"
            "    for r in dialog.rows:\n"
            "        if r['mode'] == 'custom':\n"
            "            val = float(r['custom_angle'])\n"
            "            out.append(str(int(val)) if val.is_integer() else str(val))\n"
            "        else:\n"
            "            out.append(r['mode'])\n"
            "    return out\n"
            "def _safe(dialog, fn):\n"
            "    def wrapped():\n"
            "        try:\n"
            "            fn()\n"
            "        except BaseException:\n"
            "            log['error'] = traceback.format_exc()\n"
            "            dialog.reject()\n"
            "    return wrapped\n"
            "def batch_exec(dialog):\n"
            "    log['config_visits'] += 1\n"
            "    adjusted = {'done': False}\n"
            "    def step():\n"
            "        if dialog.counts['pending'] or dialog.tasks:\n"
            "            ui.QTimer.singleShot(10, _safe(dialog, step))\n"
            "            return\n"
            "        log['primary_button_text'] = dialog.apply.text()\n"
            "        log['overwrite_enabled'] = hasattr(dialog, 'overwrite_radio') and dialog.overwrite_radio.isEnabled()\n"
            "        if log['config_visits'] == 1:\n"
            "            if opts.get('custom_row0') is not None and not adjusted['done']:\n"
            "                adjusted['done'] = True\n"
            "                dialog.set_row_action(0, 'custom', opts['custom_row0'])\n"
            "                ui.QTimer.singleShot(10, _safe(dialog, step))\n"
            "                return\n"
            "            if opts.get('destination'):\n"
            "                dialog.destination_entry.setText(opts['destination'])\n"
            "        else:\n"
            "            log['preserved_after_back'] = {\n"
            "                'policy': dialog.selected_policy(),\n"
            "                'destination': dialog.selected_destination(),\n"
            "                'row0_mode': dialog.rows[0]['mode'],\n"
            "                'row0_custom': dialog.rows[0]['custom_angle'],\n"
            "                'angles': _planned_angles(dialog),\n"
            "            }\n"
            "        dialog.apply.click()\n"
            "    ui.QTimer.singleShot(0, _safe(dialog, step))\n"
            "    return orig_batch_exec(dialog)\n"
            "def review_exec(dialog):\n"
            "    log['review_visits'] += 1\n"
            "    log['review_title'] = dialog.windowTitle()\n"
            "    log['review_policy'] = dialog.policy\n"
            "    log['review_buttons'] = [dialog.back_button.text(), dialog.apply_button.text()]\n"
            "    log['review_items'] = [\n"
            "        {\n"
            "            'source': r['source'],\n"
            "            'method': r['method'],\n"
            "            'method_summary': r['method_summary'],\n"
            "            'method_reason': r['method_reason'],\n"
            "            'target': r['target'],\n"
            "            'error': r['error'],\n"
            "        }\n"
            "        for r in dialog.review_rows\n"
            "    ]\n"
            "    def step():\n"
            "        if opts.get('click_back_once') and log['review_visits'] == 1:\n"
            "            dialog.back_button.click()\n"
            "            return\n"
            "        if opts.get('cancel_review'):\n"
            "            dialog.reject()\n"
            "            return\n"
            "        dialog.apply_button.click()\n"
            "    ui.QTimer.singleShot(0, _safe(dialog, step))\n"
            "    return orig_review_exec(dialog)\n"
            "ui.TransformBatchDialog.exec = batch_exec\n"
            "ui.RotateReviewDialog.exec = review_exec\n"
            "def run_transform_workflow(preset, files, **kwargs):\n"
            "    try:\n"
            "        return orig_workflow(preset, files, **kwargs)\n"
            "    finally:\n"
            "        (root / 'rotate-ui-log.json').write_text(json.dumps(log))\n"
        )
        return log_path

    def test_native_rotate_review_create_skips_legacy_kdialog_and_matches_plan(self):
        aligned = _make_asymmetric_jpeg(self.w.path("input/aligned.jpg"), 32, 16, "4:2:0")
        odd = _make_asymmetric_jpeg(self.w.path("input/odd.jpg"), 34, 26, "4:2:0")
        png = self.w.png("input/sample.png")
        aligned_sha = _sha256(aligned)
        aligned_stat = self._age_file(aligned)

        log_path = self._install_rotate_driver({})
        result = self.w.python_action("kim_transform.py", "rotate", "--preview", "--angle", "90", "--", aligned, odd, png)
        self.assertEqual(result.returncode, 0, result.stderr)

        # Must NEVER invoke legacy KDialog save-mode chooser!
        self.assertFalse(
            any(c["tool"] == "kdialog" and "--radiolist" in c["argv"] for c in result.calls),
            result.calls,
        )

        log = json.loads(log_path.read_text())
        self.assertIsNone(log.get("error"), log.get("error"))
        self.assertEqual(log["primary_button_text"], "Review Changes…")
        self.assertEqual(log["review_title"], "KIMng – Rotate, Flip and Flop – Review Changes")
        self.assertEqual(log["review_buttons"], ["Back", "Apply Changes"])
        self.assertEqual(log["review_policy"], "create")
        self.assertEqual([i["method"] for i in log["review_items"]], ["lossless", "reencode", "reencode"])
        self.assertEqual(log["review_items"][0]["method_summary"], "Lossless JPEG")
        self.assertEqual(log["review_items"][1]["method_summary"], "JPEG re-encoding")
        self.assertEqual(log["review_items"][2]["method_summary"], "Standard transformation")
        self.assertEqual(
            log["review_items"][1]["method_reason"],
            "Image dimensions prevent lossless transformation. Re-encoding avoids cropping.",
        )
        for item in log["review_items"]:
            for forbidden in ("jpegtran", "mcu", "4:2:0", "4:2:2", "4:4:4"):
                self.assertNotIn(forbidden, item["method_summary"].lower())
                self.assertNotIn(forbidden, item["method_reason"].lower())

        # Only odd.jpg and sample.png should have invoked magick (aligned.jpg used jpegtran).
        self.assertEqual(len([c for c in result.calls if c["tool"] == "magick"]), 2)

        out_aligned = aligned.parent / "aligned_rotated.jpg"
        out_odd = odd.parent / "odd_rotated.jpg"
        out_png = png.parent / "sample_rotated.png"
        self.assertTrue(out_aligned.is_file())
        self.assertTrue(out_odd.is_file())
        self.assertTrue(out_png.is_file())
        self.assertEqual((jl.inspect_jpeg_header(out_aligned).width, jl.inspect_jpeg_header(out_aligned).height), (16, 32))
        self.assertEqual((jl.inspect_jpeg_header(out_odd).width, jl.inspect_jpeg_header(out_odd).height), (26, 34))

        # Source integrity of lossless JPEG untouched.
        after_stat = os.lstat(aligned)
        self.assertEqual(after_stat.st_atime_ns, aligned_stat.st_atime_ns)
        self.assertEqual(after_stat.st_mtime_ns, aligned_stat.st_mtime_ns)
        self.assertEqual(_sha256(aligned), aligned_sha)

    def test_back_preserves_configuration_and_destination_handles_collision(self):
        aligned = _make_asymmetric_jpeg(self.w.path("input/aligned.jpg"), 32, 16, "4:2:0")
        exports = self.w.path("exports")
        exports.mkdir(parents=True, exist_ok=True)
        # Pre-existing collision in shared destination:
        colliding = exports / "aligned_rotated.jpg"
        colliding.write_bytes(b"existing")

        log_path = self._install_rotate_driver({
            "custom_row0": 45.0,
            "destination": str(exports),
            "click_back_once": True,
        })
        result = self.w.python_action("kim_transform.py", "rotate", "--preview", "--angle", "90", "--", aligned)
        self.assertEqual(result.returncode, 0, result.stderr)

        log = json.loads(log_path.read_text())
        self.assertEqual(log["config_visits"], 2)
        self.assertEqual(log["review_visits"], 2)
        preserved = log["preserved_after_back"]
        self.assertEqual(preserved["policy"], "create")
        self.assertEqual(preserved["destination"], str(exports.resolve()))
        self.assertEqual(preserved["row0_mode"], "custom")
        self.assertEqual(preserved["row0_custom"], 45.0)
        self.assertEqual(preserved["angles"], ["45"])

        # Collision must have been allocated to aligned_rotated_1.jpg and existing file untouched!
        expected_target = exports / "aligned_rotated_1.jpg"
        self.assertEqual(log["review_items"][0]["target"], str(expected_target.resolve()))
        self.assertTrue(expected_target.is_file())
        self.assertEqual(colliding.read_bytes(), b"existing")

    def test_explicit_overwrite_requires_native_confirmation_without_legacy_kdialog(self):
        # Rotate is strictly create-only in the consolidated image architecture:
        # overwrite_radio is disabled and publication produces a lossless copy
        # without invoking legacy KDialog or magick while leaving the original untouched.
        aligned = _make_asymmetric_jpeg(self.w.path("input/aligned_ow.jpg"), 32, 16, "4:2:0")
        before_sha = _sha256(aligned)
        before_stat = self._age_file(aligned)

        log_path = self._install_rotate_driver({})
        result = self.w.python_action("kim_transform.py", "rotate", "--preview", "--angle", "90", "--", aligned)
        self.assertEqual(result.returncode, 0, result.stderr)

        # Must NOT invoke legacy KDialog --radiolist or --warningyesno!
        self.assertFalse(
            any(c["tool"] == "kdialog" and ("--radiolist" in c["argv"] or "--warningyesno" in c["argv"])
                for c in result.calls),
            result.calls,
        )
        self.assertFalse(any(c["tool"] == "magick" for c in result.calls), result.calls)

        log = json.loads(log_path.read_text())
        self.assertFalse(log["overwrite_enabled"])
        self.assertEqual(log["review_policy"], "create")
        out = aligned.parent / "aligned_ow_rotated.jpg"
        self.assertTrue(out.is_file())
        hdr = jl.inspect_jpeg_header(out)
        self.assertEqual((hdr.width, hdr.height), (16, 32))
        self.assertEqual(_sha256(aligned), before_sha)
        self.assertEqual(os.lstat(aligned).st_mtime_ns, before_stat.st_mtime_ns)

    def test_cancel_in_review_leaves_sources_untouched(self):
        aligned = _make_asymmetric_jpeg(self.w.path("input/aligned_cancel.jpg"), 32, 16, "4:2:0")
        before_sha = _sha256(aligned)
        before_stat = self._age_file(aligned)

        self._install_rotate_driver({"cancel_review": True})
        result = self.w.python_action("kim_transform.py", "rotate", "--preview", "--angle", "90", "--", aligned)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(c["tool"] == "magick" for c in result.calls), result.calls)
        self.assertFalse((aligned.parent / "aligned_cancel_rotated.jpg").exists())
        after_stat = os.lstat(aligned)
        self.assertEqual(after_stat.st_atime_ns, before_stat.st_atime_ns)
        self.assertEqual(after_stat.st_mtime_ns, before_stat.st_mtime_ns)
        self.assertEqual(_sha256(aligned), before_sha)


class TestNativeFlipReviewWorkflow(unittest.TestCase):
    """End-to-end tests for aligned native Flip config -> Review Changes -> Apply workflow."""

    def setUp(self):
        if not shutil.which("jpegtran") or not shutil.which("magick") or not shutil.which("exiftool"):
            self.skipTest("jpegtran, magick, and exiftool are required")
        self.w = Workspace()
        self.w.subprocess_timeout = 30
        self.w.use_real_transform()
        self.w.use_real_mv()
        (self.w.bin / "jpegtran").symlink_to(shutil.which("jpegtran"))

    def tearDown(self):
        self.w.close()

    def _age_file(self, path: Path) -> os.stat_result:
        old = 1_700_000_000_123_456_789
        os.utime(path, ns=(old, old))
        return os.lstat(path)

    def _install_flip_driver(self, options: dict) -> Path:
        helper = self.w.control / "kim_action_dialog.py"
        original = self.w.control / "kim_action_dialog_real.py"
        if not original.exists():
            shutil.copyfile(helper, original)
        (self.w.control / "flip-ui-options.json").write_text(json.dumps(options))
        log_path = self.w.control / "flip-ui-log.json"
        helper.write_text(
            "import json, traceback\n"
            "from pathlib import Path\n"
            "from kim_action_dialog_real import *\n"
            "import kim_action_dialog_real as ui\n"
            "root = Path(__file__).parent\n"
            "opts = json.loads((root / 'flip-ui-options.json').read_text())\n"
            "log = {'config_visits': 0, 'review_visits': 0, 'confirm_calls': 0}\n"
            "orig_batch_exec = ui.TransformBatchDialog.exec\n"
            "orig_review_exec = ui.RotateReviewDialog.exec\n"
            "orig_flip_review = ui.run_transform_workflow\n"
            "def _safe(dialog, fn):\n"
            "    def wrapped():\n"
            "        try:\n"
            "            fn()\n"
            "        except BaseException:\n"
            "            log['error'] = traceback.format_exc()\n"
            "            dialog.reject()\n"
            "    return wrapped\n"
            "def batch_exec(dialog):\n"
            "    log['config_visits'] += 1\n"
            "    adjusted = {'done': False}\n"
            "    def step():\n"
            "        if dialog.counts['pending'] or dialog.tasks:\n"
            "            ui.QTimer.singleShot(10, _safe(dialog, step))\n"
            "            return\n"
            "        log['config_title'] = dialog.windowTitle()\n"
            "        log['primary_button_text'] = dialog.apply.text()\n"
            "        log['initial_modes'] = [r['mode'] for r in dialog.rows]\n"
            "        log['overwrite_enabled'] = hasattr(dialog, 'overwrite_radio') and dialog.overwrite_radio.isEnabled()\n"
            "        if log['config_visits'] == 1:\n"
            "            if opts.get('set_modes') and not adjusted['done']:\n"
            "                adjusted['done'] = True\n"
            "                for idx, mode in opts.get('set_modes', {}).items():\n"
            "                    dialog.set_row_action(int(idx), mode)\n"
            "                ui.QTimer.singleShot(10, _safe(dialog, step))\n"
            "                return\n"
            "            if opts.get('destination'):\n"
            "                dialog.destination_entry.setText(opts['destination'])\n"
            "        else:\n"
            "            log['preserved_after_back'] = {\n"
            "                'policy': dialog.selected_policy(),\n"
            "                'destination': dialog.selected_destination(),\n"
            "                'modes': [r['mode'] for r in dialog.rows],\n"
            "            }\n"
            "        dialog.apply.click()\n"
            "    ui.QTimer.singleShot(0, _safe(dialog, step))\n"
            "    return orig_batch_exec(dialog)\n"
            "def review_exec(dialog):\n"
            "    log['review_visits'] += 1\n"
            "    log['review_title'] = dialog.windowTitle()\n"
            "    log['review_policy'] = dialog.policy\n"
            "    log['review_buttons'] = [dialog.back_button.text(), dialog.apply_button.text()]\n"
            "    log['review_destination'] = dialog.destination_label.text()\n"
            "    log['review_items'] = [\n"
            "        {\n"
            "            'source': r['source'],\n"
            "            'action': r['rotation_label'],\n"
            "            'orig_dims': list(r['orig_dims']) if r.get('orig_dims') else None,\n"
            "            'result_dims': list(r['result_dims']) if r.get('result_dims') else None,\n"
            "            'method': r['method'],\n"
            "            'method_summary': r['method_summary'],\n"
            "            'method_reason': r['method_reason'],\n"
            "            'target': r['target'],\n"
            "            'error': r['error'],\n"
            "        }\n"
            "        for r in dialog.review_rows\n"
            "    ]\n"
            "    def step():\n"
            "        if opts.get('click_back_once') and log['review_visits'] == 1:\n"
            "            dialog.back_button.click()\n"
            "            return\n"
            "        if opts.get('cancel_review'):\n"
            "            dialog.reject()\n"
            "            return\n"
            "        dialog.apply_button.click()\n"
            "    ui.QTimer.singleShot(0, _safe(dialog, step))\n"
            "    return orig_review_exec(dialog)\n"
            "ui.TransformBatchDialog.exec = batch_exec\n"
            "ui.RotateReviewDialog.exec = review_exec\n"
            "def run_transform_workflow(preset, files, **kwargs):\n"
            "    try:\n"
            "        return orig_flip_review(preset, files, **kwargs)\n"
            "    finally:\n"
            "        (root / 'flip-ui-log.json').write_text(json.dumps(log))\n"
        )
        return log_path

    def test_native_flip_mixed_actions_skip_back_and_lossless_execution(self):
        aligned = _make_asymmetric_jpeg(self.w.path("input/aligned.jpg"), 32, 16, "4:2:0")
        odd = _make_asymmetric_jpeg(self.w.path("input/odd.jpg"), 34, 26, "4:2:0")
        skipped = _make_asymmetric_jpeg(self.w.path("input/skip_me.jpg"), 32, 16, "4:2:0")
        aligned_sha = _sha256(aligned)
        aligned_stat = self._age_file(aligned)
        skipped_sha = _sha256(skipped)
        skipped_stat = self._age_file(skipped)

        exports = self.w.path("exports")
        exports.mkdir(parents=True, exist_ok=True)
        (exports / "aligned_flopped_horizontal.jpg").write_bytes(b"existing")

        log_path = self._install_flip_driver({
            "set_modes": {"1": "flip", "2": "SKIP"},
            "destination": str(exports),
            "click_back_once": True,
        })
        result = self.w.python_action("kim_transform.py", "flipflop", "flop", "--", aligned, odd, skipped)
        self.assertEqual(result.returncode, 0, result.stderr)

        log = json.loads(log_path.read_text())
        self.assertIsNone(log.get("error"), log.get("error"))
        self.assertEqual(log["config_title"], "KIMng - Rotate, Flip and Flop")
        self.assertEqual(log["primary_button_text"], "Review Changes…")
        self.assertEqual(log["review_title"], "KIMng – Rotate, Flip and Flop – Review Changes")
        self.assertEqual(log["review_buttons"], ["Back", "Apply Changes"])
        self.assertEqual(log["config_visits"], 2)
        self.assertEqual(log["review_visits"], 2)
        self.assertEqual(log["preserved_after_back"]["modes"], ["flop", "flip", "SKIP"])
        self.assertEqual(log["preserved_after_back"]["destination"], str(exports.resolve()))

        # Only 2 active items in Review Changes (3rd was Skipped).
        self.assertEqual(len(log["review_items"]), 2)
        self.assertEqual(log["review_items"][0]["action"], "Flop horizontally")
        self.assertEqual(log["review_items"][1]["action"], "Flip vertically")
        self.assertEqual(log["review_items"][0]["orig_dims"], [32, 16])
        self.assertEqual(log["review_items"][0]["result_dims"], [32, 16])
        self.assertEqual(log["review_items"][0]["method_summary"], "Lossless JPEG")
        self.assertEqual(log["review_items"][1]["method_summary"], "JPEG re-encoding")
        self.assertEqual(
            log["review_items"][1]["method_reason"],
            "Image dimensions prevent lossless transformation. Re-encoding avoids cropping.",
        )
        for item in log["review_items"]:
            for forbidden in ("jpegtran", "mcu", "4:2:0", "4:2:2", "4:4:4"):
                self.assertNotIn(forbidden, item["method_summary"].lower())
                self.assertNotIn(forbidden, item["method_reason"].lower())

        # Collision allocated to _1; only odd.jpg invoked magick (aligned.jpg used lossless).
        self.assertEqual(len([c for c in result.calls if c["tool"] == "magick"]), 1)
        self.assertTrue((exports / "aligned_flopped_horizontal_1.jpg").is_file())
        self.assertTrue((exports / "odd_flipped_vertical.jpg").is_file())
        self.assertFalse((exports / "skip_me_flopped_horizontal.jpg").exists())
        self.assertEqual((exports / "aligned_flopped_horizontal.jpg").read_bytes(), b"existing")

        # Source integrity preserved for both lossless source and skipped source.
        self.assertEqual(os.lstat(aligned).st_atime_ns, aligned_stat.st_atime_ns)
        self.assertEqual(_sha256(aligned), aligned_sha)
        self.assertEqual(os.lstat(skipped).st_atime_ns, skipped_stat.st_atime_ns)
        self.assertEqual(_sha256(skipped), skipped_sha)

    def test_native_flip_overwrite_requires_confirmation_and_runs_losslessly(self):
        # Flip/Flop is strictly create-only: overwrite_radio is disabled and
        # lossless execution publishes a derivative while leaving the original untouched.
        aligned = _make_asymmetric_jpeg(self.w.path("input/flip_ow.jpg"), 32, 16, "4:2:0")
        before_sha = _sha256(aligned)

        log_path = self._install_flip_driver({})
        result = self.w.python_action("kim_transform.py", "flipflop", "flip", "--", aligned)
        self.assertEqual(result.returncode, 0, result.stderr)

        log = json.loads(log_path.read_text())
        self.assertEqual(log["initial_modes"], ["flip"])
        self.assertFalse(log["overwrite_enabled"])
        self.assertEqual(log["review_policy"], "create")
        self.assertFalse(any(c["tool"] == "magick" for c in result.calls), result.calls)
        self.assertEqual(_sha256(aligned), before_sha)
        out = aligned.parent / "flip_ow_flipped_vertical.jpg"
        self.assertTrue(out.is_file())
        self.assertEqual((jl.inspect_jpeg_header(out).width, jl.inspect_jpeg_header(out).height), (32, 16))


class TestLosslessSafetyRegressions(unittest.TestCase):
    def test_full_decode_rejects_truncated_missing_eoi_and_corrupt_scan(self):
        if not shutil.which("magick"):
            self.skipTest("magick required")
        import kim_image_encoding as encoding
        from kim_process import source_token

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = _make_asymmetric_jpeg(root / "base.jpg", 64, 48, "4:2:0")
            raw = base.read_bytes()
            truncated = root / "truncated.jpg"
            truncated.write_bytes(raw[: len(raw) // 2])
            missing_eoi = root / "missing_eoi.jpg"
            missing_eoi.write_bytes(raw[:-2])
            corrupt = root / "corrupt.jpg"
            buf = bytearray(raw)
            mid = len(buf) * 3 // 4
            for i in range(mid, min(mid + 16, len(buf) - 2)):
                buf[i] ^= 0xFF
            corrupt.write_bytes(bytes(buf))

            for bad in (truncated, missing_eoi, corrupt):
                ident = source_token(bad.stat())
                result = encoding.inspect_image_source(
                    bad, ident, fields=r"%m %w %h\n", full_decode=True, operand="-",
                )
                self.assertNotEqual(result.returncode, 0, f"{bad.name} unexpectedly passed full decode")

    def test_duplicate_ifd0_orientation_falls_back_cleanly(self):
        if not shutil.which("magick") or not shutil.which("exiftool"):
            self.skipTest("magick and exiftool required")
        import struct

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = _make_asymmetric_jpeg(root / "dup.jpg", 32, 16, "4:2:0")
            raw = base.read_bytes()
            # Build minimal little-endian TIFF with duplicate IFD0 Orientation tags (6 then 1).
            tiff = bytearray()
            tiff += b"II" + struct.pack("<HI", 42, 8)
            tiff += struct.pack("<H", 2)
            tiff += struct.pack("<HHIHH", 0x0112, 3, 1, 6, 0)
            tiff += struct.pack("<HHIHH", 0x0112, 3, 1, 1, 0)
            tiff += struct.pack("<I", 0)
            payload = b"Exif\x00\x00" + bytes(tiff)
            app1 = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
            dup_jpg = root / "dup_orient.jpg"
            dup_jpg.write_bytes(raw[:2] + app1 + raw[2:])
            out = root / "dup_rot.jpg"
            # Must succeed or raise a clean ValueError/RuntimeError; never crash on struct parsing.
            try:
                jl.execute_lossless_transform(dup_jpg, out, "-rotate", "90")
            except (ValueError, RuntimeError):
                pass
            else:
                self.assertTrue(out.is_file())

    def test_no_exif_jpeg_skips_exiftool_probe_and_matches_geometry(self):
        if not shutil.which("magick") or not shutil.which("jpegtran"):
            self.skipTest("magick and jpegtran required")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = _make_asymmetric_jpeg(root / "stripped.jpg", 64, 48, "4:2:0")
            raw = base.read_bytes()
            self.assertTrue(jl._jpeg_has_no_exif_segment(raw))
            self.assertFalse(jl._jpeg_has_no_exif_segment(raw + b"trailing"))
            self.assertFalse(jl._jpeg_has_no_exif_segment(raw[:-2]))

            calls = []
            orig_rp = jl.run_process

            def spy_rp(args, *a, **kw):
                calls.append(list(args))
                return orig_rp(args, *a, **kw)

            jl.run_process = spy_rp
            try:
                out = root / "out.jpg"
                w, h = jl.execute_lossless_transform(base, out, "rotate", "90")
            finally:
                jl.run_process = orig_rp

            self.assertEqual((w, h), (48, 64))
            self.assertFalse(
                any(os.path.basename(c[0]) == "exiftool" for c in calls),
                calls,
            )

    def test_orientation1_skips_redundant_write_while_orientation6_normalizes(self):
        if not shutil.which("magick") or not shutil.which("jpegtran") or not shutil.which("exiftool"):
            self.skipTest("magick, jpegtran, and exiftool required")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            o1 = _make_asymmetric_jpeg(root / "o1.jpg", 64, 48, "4:2:0")
            subprocess.run(
                ["exiftool", "-overwrite_original", "-q", "-n", "-EXIF:Orientation=1", str(o1)],
                check=True,
            )
            o6 = _make_asymmetric_jpeg(root / "o6.jpg", 64, 48, "4:2:0")
            subprocess.run(
                ["exiftool", "-overwrite_original", "-q", "-n", "-EXIF:Orientation=6", str(o6)],
                check=True,
            )

            def run_and_trace(src, dst):
                calls = []
                orig_rp = jl.run_process

                def spy_rp(args, *a, **kw):
                    calls.append(list(args))
                    return orig_rp(args, *a, **kw)

                jl.run_process = spy_rp
                try:
                    dims = jl.execute_lossless_transform(src, dst, "rotate", "90")
                finally:
                    jl.run_process = orig_rp
                return dims, calls

            dims1, calls1 = run_and_trace(o1, root / "o1_out.jpg")
            self.assertEqual(dims1, (48, 64))
            self.assertFalse(
                any("-overwrite_original" in c for c in calls1),
                calls1,
            )

            dims6, calls6 = run_and_trace(o6, root / "o6_out.jpg")
            self.assertEqual(dims6, (64, 48))
            self.assertTrue(
                any("-overwrite_original" in c for c in calls6),
                calls6,
            )
            self.assertEqual(jl.read_exif_orientation(root / "o6_out.jpg"), (1, True))


if __name__ == "__main__":
    unittest.main()
