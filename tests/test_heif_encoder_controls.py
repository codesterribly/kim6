"""Explicit AV1 and HEVC still controls, including reviewed publication."""
import copy
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import kim_convert
import kim_image_encoding as enc
import kim_preview as preview
from kim_process import source_token
from test_png_encoder_depth import magick
from test_tiff_encoder_controls import snapshot


class HeifControls(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source.png"
        magick("-size", "73x55", "gradient:red-blue", "PNG48:" + str(self.source))

    def plan(self, source, fmt, depth="10", quality="85", speed=None):
        speed = speed or ("6" if fmt == "avif" else "medium")
        req = kim_convert.parse_convert_args([
            "--format", fmt, "--heif-depth", depth, "--heif-quality", quality,
            "--heif-speed", speed, "--", str(source)])
        config = kim_convert._build_convert_config(fmt, req)
        plan = preview.build_plan("convert", "create", [str(source)], config,
                                  [str(source.with_suffix("." + fmt))])
        entry = plan["entries"][0]
        self.assertEqual(entry["status"], "change", entry)
        self.assertIn(depth + "-bit", entry["rows"][0][3])
        self.assertIn("quality " + quality, entry["rows"][0][3])
        self.assertIn(speed, entry["rows"][0][3])
        if source == self.source:
            self.assertIn("Precision will be reduced", str(entry["warnings"]))
        request = dict(operation="convert", policy="create", sources=[str(source)],
                       config=copy.deepcopy(config), destination="")
        return preview.convert_approval_plan(plan), request, Path(entry["target"])

    def execute(self, source, fmt, depth="10", quality="85", speed=None):
        before = snapshot(source)
        plan, req, target = self.plan(source, fmt, depth, quality, speed)
        self.assertNotEqual(source, target)
        result = enc.execute_reviewed_image_batch(plan, expected_request=req)
        self.assertTrue(result[0]["ok"], result)
        enc.verify_heif_depth(target, fmt.upper(), depth)
        self.assertEqual(snapshot(source), before)
        return target

    def test_depth_quality_speed_same_format(self):
        for fmt in ("avif", "heic"):
            for depth, quality, speed in (("8", "1", "0" if fmt == "avif" else "ultrafast"),
                                          ("10", "85", None),
                                          ("12", "100", "9" if fmt == "avif" else "veryslow")):
                with self.subTest(fmt=fmt, depth=depth):
                    target = self.execute(self.source, fmt, depth, quality, speed)
                    if depth == "8":
                        self.execute(target, fmt, "12")
                    with self.assertRaises(ValueError):
                        enc.verify_heif_depth(target, "HEIC" if fmt == "avif" else "AVIF", depth)

    def test_profile_and_gray(self):
        gray = self.root / "gray.png"
        rgb = self.root / "rgb.png"
        magick("-size", "67x59", "gradient:", "-depth", "8", gray)
        magick("-size", "71x53", "gradient:red-blue", "-profile", enc.find_srgb_profile(),
               "PNG24:" + str(rgb))
        profile = enc.inspect_protected_icc(rgb, source_token(rgb.lstat()))
        self.assertTrue(profile)
        for fmt in ("avif", "heic"):
            self.execute(gray, fmt)
            target = self.execute(rgb, fmt)
            self.assertEqual(enc.inspect_protected_icc(target, source_token(target.lstat())), profile)

    def test_invalid_automatic_and_alpha(self):
        alpha = self.root / "alpha.png"
        magick("-size", "63x45", "xc:#ff004480", "PNG32:" + str(alpha))
        for fmt in ("avif", "heic"):
            self.assertIsNone(enc.conversion_heif_settings(dict(format=fmt)))
            self.assertEqual(preview.conversion_rules(fmt.upper(), 1, False, False,
                                                      dict(format=fmt), fmt), "skip")
            cfg = dict(format=fmt, heif_depth="8", heif_speed="5" if fmt == "avif" else "slow",
                       heif_quality="85")
            for invalid in (dict(heif_depth="16"), dict(heif_speed="10"), dict(heif_quality="101"),
                            dict(heif_quality="0"), dict(format="png")):
                with self.assertRaises(ValueError):
                    enc.conversion_heif_settings(cfg | invalid)
            for source in ("HDR", "EXR", "SVG"):
                with self.assertRaises(ValueError):
                    preview.conversion_rules(source, 1, False, False, cfg, source.lower())
            with self.assertRaises(ValueError):
                preview.conversion_rules("PNG", 2, True, False, cfg, "png")
            before = snapshot(alpha)
            plan = preview.build_plan("convert", "create", [str(alpha)], cfg,
                                      [str(alpha.with_suffix("." + fmt))])
            if fmt == "avif":
                self.assertEqual(plan["entries"][0]["status"], "change", plan)
                self.assertIn("exact 8-bit alpha preservation", str(plan))
            else:
                self.assertNotEqual(plan["entries"][0]["status"], "change")
                self.assertIn("Alpha", str(plan))
            self.assertEqual(before, snapshot(alpha))

    def test_avif_exact_alpha_and_metadata(self):
        import subprocess
        from kim_heic_native import inspect
        from kim_isobmff_verify import qualified_avif_alpha
        from kim_metadata_reader import embedded_fields

        for quality in ("1", "85", "100"):
            with self.subTest(quality=quality):
                source = self.root / ("alpha-" + quality + ".png")

                raw = bytes(
                    channel
                    for i in range(256 * 32)
                    for channel in (
                        (i * 17) % 256,
                        (i * 31) % 256,
                        (i * 73) % 256,
                        i % 256,
                    )
                )

                subprocess.run([
                    "magick", "-size", "256x32", "-depth", "8",
                    "rgba:-", "PNG32:" + str(source),
                ], input=raw, check=True, capture_output=True)

                subprocess.run([
                    "exiftool", "-overwrite_original",
                    "-XMP-dc:Title=Transparent image",
                    str(source),
                ], check=True, capture_output=True)

                before = snapshot(source)

                expected = enc.avif_alpha_digest(
                    source, source_token(source.lstat()), 120,
                    normalize=True)

                target = self.execute(source, "avif", "8", quality)

                self.assertIsNotNone(qualified_avif_alpha(inspect(target)))

                self.assertEqual(expected, enc.avif_alpha_digest(
                    target, source_token(target.lstat()), 120))

                self.assertEqual(
                    enc.heif_portable_metadata(embedded_fields(
                        target, ("-EXIF:all", "-XMP:all", "-n")
                    )).get("XMP-dc:Title"),
                    ["Transparent image"],
                )

                self.assertEqual(before, snapshot(source))

                for fmt, depth in (
                    ("avif", "10"), ("avif", "12"),
                    ("heic", "8"), ("heic", "10"), ("heic", "12"),
                ):
                    req = kim_convert.parse_convert_args([
                        "--format", fmt, "--heif-depth", depth,
                        "--heif-quality", "85", "--", str(source)])

                    cfg = kim_convert._build_convert_config(fmt, req)

                    plan = preview.build_plan(
                        "convert", "create", [str(source)], cfg,
                        [str(source.with_suffix("." + fmt))])

                    self.assertNotEqual(plan["entries"][0]["status"], "change")
                    self.assertIn("Alpha", str(plan))

    def test_avif_higher_depth_alpha_and_blocks(self):
        import struct
        import subprocess
        from kim_heic_native import inspect
        from kim_isobmff_verify import qualified_avif_alpha
        from kim_metadata_reader import embedded_fields

        w, h = 128, 32
        raw16 = bytearray()
        for y in range(h):
            for x in range(w):
                i = y * w + x
                r = (i * 257) % 65536
                g = (i * 521) % 65536
                b = (i * 997) % 65536
                if i == 0:
                    a = 0
                elif i == 1:
                    a = 65535
                else:
                    a = round(i * 65535 / (w * h - 1))
                raw16.extend(struct.pack("<HHHH", r, g, b, a))

        src16 = self.root / "alpha16.png"
        subprocess.run([
            "magick", "-size", f"{w}x{h}", "-depth", "16",
            "rgba:-", "PNG64:" + str(src16),
        ], input=bytes(raw16), check=True, capture_output=True)

        profile_path = enc.find_srgb_profile()
        src16_icc = self.root / "alpha16_icc.png"
        subprocess.run([
            "magick", str(src16), "-profile", profile_path, "PNG64:" + str(src16_icc),
        ], check=True, capture_output=True)

        # 16-bit RGBA source with full 16-bit precision must stay blocked for 8/10/12-bit AVIF alpha.
        for depth in ("8", "10", "12"):
            req = kim_convert.parse_convert_args([
                "--format", "avif", "--heif-depth", depth,
                "--heif-quality", "85", "--", str(src16_icc),
            ])
            cfg = kim_convert._build_convert_config("avif", req)
            plan = preview.build_plan(
                "convert", "create", [str(src16_icc)], cfg,
                [str(src16_icc.with_name(f"blocked-16-{depth}.avif"))],
            )
            self.assertNotEqual(plan["entries"][0]["status"], "change", (depth, plan))
            self.assertIn("16-bit", str(plan))

        # Produce genuine 10-bit and 12-bit AVIF alpha fixtures with ICC and XMP.
        sources = {}
        for sdepth in ("10", "12"):
            fixture = self.root / f"source-{sdepth}.avif"
            subprocess.run([
                "heif-enc", "-A", "-e", "aom", "-q", "85", "-p", "speed=6",
                "-p", "lossless-alpha=true", "-b", sdepth,
                "-o", str(fixture), str(src16_icc),
            ], check=True, capture_output=True)
            subprocess.run([
                "exiftool", "-overwrite_original",
                f"-XMP-dc:Title=Alpha {sdepth}-bit",
                str(fixture),
            ], check=True, capture_output=True)
            sources[sdepth] = fixture

        profile = enc.inspect_protected_icc(sources["10"], source_token(sources["10"].lstat()))
        self.assertTrue(profile)

        # Qualified: 10->10, 10->12, 12->12 across qualities 1, 85, 100.
        for sdepth, tdepth in (("10", "10"), ("10", "12"), ("12", "12")):
            source = sources[sdepth]
            expected = enc.avif_alpha_digest(
                source, source_token(source.lstat()), 120,
                normalize=True, depth=int(tdepth),
            )
            for quality in ("1", "85", "100"):
                with self.subTest(source_depth=sdepth, target_depth=tdepth, quality=quality):
                    before = snapshot(source)
                    target_path = self.root / f"out-{sdepth}-to-{tdepth}-q{quality}.avif"
                    req = kim_convert.parse_convert_args([
                        "--format", "avif", "--heif-depth", tdepth,
                        "--heif-quality", quality, "--heif-speed", "6",
                        "--", str(source),
                    ])
                    config = kim_convert._build_convert_config("avif", req)
                    plan = preview.build_plan(
                        "convert", "create", [str(source)], config, [str(target_path)],
                    )
                    entry = plan["entries"][0]
                    self.assertEqual(entry["status"], "change", entry)
                    self.assertIn(f"exact {tdepth}-bit alpha preservation", str(entry["warnings"]))
                    approval = preview.convert_approval_plan(plan)
                    request = dict(
                        operation="convert", policy="create", sources=[str(source)],
                        config=copy.deepcopy(config), destination="",
                        reviewed_targets={str(source): str(target_path)},
                    )
                    result = enc.execute_reviewed_image_batch(approval, expected_request=request)
                    self.assertTrue(result[0]["ok"], result)
                    enc.verify_heif_depth(target_path, "AVIF", tdepth)
                    self.assertIsNotNone(qualified_avif_alpha(inspect(target_path)))
                    self.assertEqual(
                        expected,
                        enc.avif_alpha_digest(
                            target_path, source_token(target_path.lstat()), 120,
                            depth=int(tdepth),
                        ),
                    )
                    self.assertEqual(
                        enc.inspect_protected_icc(target_path, source_token(target_path.lstat())),
                        profile,
                    )
                    self.assertEqual(
                        enc.heif_portable_metadata(embedded_fields(
                            target_path, ("-EXIF:all", "-XMP:all", "-n"),
                        )).get("XMP-dc:Title"),
                        [f"Alpha {sdepth}-bit"],
                    )
                    self.assertEqual(before, snapshot(source))

        # Blocked down-conversions and HEIC alpha.
        for sdepth, fmt, tdepth in (
            ("10", "avif", "8"),
            ("12", "avif", "8"),
            ("12", "avif", "10"),
            ("10", "heic", "10"),
            ("12", "heic", "12"),
        ):
            with self.subTest(blocked_from=sdepth, fmt=fmt, target_depth=tdepth):
                source = sources[sdepth]
                req = kim_convert.parse_convert_args([
                    "--format", fmt, "--heif-depth", tdepth,
                    "--heif-quality", "85", "--", str(source),
                ])
                cfg = kim_convert._build_convert_config(fmt, req)
                plan = preview.build_plan(
                    "convert", "create", [str(source)], cfg,
                    [str(self.root / f"blocked-{sdepth}-{fmt}-{tdepth}.{fmt}")],
                )
                self.assertNotEqual(plan["entries"][0]["status"], "change", plan)
                if fmt == "avif":
                    self.assertIn("Alpha", str(plan))
                else:
                    self.assertTrue(
                        "Alpha" in str(plan) or "linked images" in str(plan),
                        plan,
                    )

    def test_heic_alpha_remains_blocked_without_independent_lossless_alpha(self):
        import subprocess

        # Confirm installed x265 backend still lacks independent lossless-alpha.
        probe = subprocess.run(
            ["heif-enc", "--hevc", "-e", "x265", "-P"],
            capture_output=True, text=True, check=True,
        )
        self.assertNotIn("lossless-alpha", probe.stdout + probe.stderr)

        # Deterministic high-frequency RGBA noise (worst case for lossy alpha).
        w, h = 64, 32
        x = 42
        raw = bytearray()
        for _ in range(w * h * 4):
            x = (1103515245 * x + 12345) & 0x7FFFFFFF
            raw.append((x >> 16) & 0xFF)
        noise = self.root / "heic-noise.png"
        subprocess.run([
            "magick", "-size", f"{w}x{h}", "-depth", "8",
            "rgba:-", "PNG32:" + str(noise),
        ], input=bytes(raw), check=True, capture_output=True)

        # Confirm -p lossless-alpha=true is rejected by x265.
        unsupported = subprocess.run([
            "heif-enc", "--hevc", "-e", "x265", "-q", "85",
            "-p", "preset=medium", "-p", "lossless-alpha=true",
            "-o", str(self.root / "unsupported.heic"), str(noise),
        ], capture_output=True)
        self.assertNotEqual(unsupported.returncode, 0)

        # Confirm preview keeps Custom lossy HEIC blocked with the specific reason.
        for depth in ("8", "10", "12"):
            with self.subTest(depth=depth):
                req = kim_convert.parse_convert_args([
                    "--format", "heic", "--heif-depth", depth,
                    "--heif-quality", "100", "--", str(noise),
                ])
                cfg = kim_convert._build_convert_config("heic", req)
                plan = preview.build_plan(
                    "convert", "create", [str(noise)], cfg,
                    [str(self.root / f"blocked-{depth}.heic")],
                )
                entry = plan["entries"][0]
                self.assertNotEqual(entry["status"], "change", entry)
                self.assertIn("lossless-alpha", entry["skip_reason"])
                self.assertIn("x265", entry["skip_reason"])

        # Direct source qualification also fails closed with the same explanation.
        with self.assertRaisesRegex(ValueError, "x265.*lossless-alpha"):
            enc.qualify_heif_source(
                noise, source_token(noise.lstat()), "PNG", "HEIC", b"", "8",
            )

    def test_profiled_grayscale_avif_and_heic(self):
        import subprocess
        from kim_heic_native import inspect
        from kim_metadata_reader import embedded_fields

        profile_path = Path("/usr/share/color/icc/sGrey-v4.icc")
        if not profile_path.is_file():
            self.skipTest("sGrey-v4.icc not available")
        expected_icc = profile_path.read_bytes()
        self.assertEqual(enc._validate_icc_profile_header(expected_icc), b"GRAY")

        gray8 = self.root / "gray8_icc.png"
        gray16 = self.root / "gray16_icc.png"
        subprocess.run([
            "magick", "-size", "64x48", "gradient:black-white",
            "-colorspace", "Gray", "-profile", str(profile_path),
            "-depth", "8", "-define", "png:color-type=0",
            "-define", "png:bit-depth=8", "PNG:" + str(gray8),
        ], check=True, capture_output=True)
        subprocess.run([
            "magick", "-size", "64x48", "gradient:black-white",
            "-colorspace", "Gray", "-profile", str(profile_path),
            "-depth", "16", "-define", "png:color-type=0",
            "-define", "png:bit-depth=16", "PNG:" + str(gray16),
        ], check=True, capture_output=True)
        subprocess.run([
            "exiftool", "-overwrite_original",
            "-XMP-dc:Title=Profiled Gray", str(gray16),
        ], check=True, capture_output=True)

        for fmt in ("avif", "heic"):
            for src, depth in ((gray8, "8"), (gray16, "10"), (gray16, "12")):
                with self.subTest(fmt=fmt, depth=depth):
                    before = snapshot(src)
                    target = self.root / f"mono-{fmt}-{depth}.{fmt}"
                    req = kim_convert.parse_convert_args([
                        "--format", fmt, "--heif-depth", depth,
                        "--heif-quality", "85", "--", str(src),
                    ])
                    config = kim_convert._build_convert_config(fmt, req)
                    plan = preview.build_plan(
                        "convert", "create", [str(src)], config, [str(target)],
                    )
                    entry = plan["entries"][0]
                    self.assertEqual(entry["status"], "change", entry)
                    self.assertIn("grayscale profiles", str(entry["warnings"]))
                    approval = preview.convert_approval_plan(plan)
                    request = dict(
                        operation="convert", policy="create", sources=[str(src)],
                        config=copy.deepcopy(config), destination="",
                        reviewed_targets={str(src): str(target)},
                    )
                    result = enc.execute_reviewed_image_batch(
                        approval, expected_request=request,
                    )
                    self.assertTrue(result[0]["ok"], result)
                    enc.verify_heif_depth(target, fmt.upper(), depth, monochrome=True)
                    inv = inspect(target)
                    item = next(i for i in inv.items if i.item_id == inv.primary)
                    props = {inv.properties[n - 1][0]: inv.properties[n - 1][1] for n, _ in item.properties}
                    self.assertEqual(props[b"pixi"], bytes([0, 0, 0, 0, 1, int(depth)]))
                    self.assertEqual(
                        enc.inspect_protected_icc(target, source_token(target.lstat())),
                        expected_icc,
                    )
                    if fmt == "avif":
                        self.assertTrue(bool(props[b"av1C"][2] & 16))
                    if src == gray16:
                        self.assertEqual(
                            enc.heif_portable_metadata(embedded_fields(
                                target, ("-EXIF:all", "-XMP:all", "-n"),
                            )).get("XMP-dc:Title"),
                            ["Profiled Gray"],
                        )
                    self.assertEqual(before, snapshot(src))

        # Profiled grayscale WITH alpha must remain fail-closed.
        gray_alpha = self.root / "graya_icc.png"
        subprocess.run([
            "magick", "-size", "32x32", "gradient:black-white",
            "-colorspace", "Gray", "-alpha", "set", "-channel", "A",
            "-evaluate", "set", "50%", "+channel", "-profile", str(profile_path),
            "-depth", "8", "-define", "png:color-type=4", "PNG:" + str(gray_alpha),
        ], check=True, capture_output=True)
        req = kim_convert.parse_convert_args([
            "--format", "avif", "--heif-depth", "8", "--heif-quality", "85",
            "--", str(gray_alpha),
        ])
        cfg = kim_convert._build_convert_config("avif", req)
        plan = preview.build_plan(
            "convert", "create", [str(gray_alpha)], cfg,
            [str(self.root / "blocked-graya.avif")],
        )
        self.assertNotEqual(plan["entries"][0]["status"], "change", plan)
        self.assertIn("grayscale ICC", str(plan))

    def test_approval_collision_and_incorrect_output(self):
        before = snapshot(self.source)
        for fmt in ("avif", "heic"):
            for key, value in zip(enc.HEIF_KEYS, ("55", "2" if fmt == "avif" else "fast", "12")):
                plan, req, target = self.plan(self.source, fmt)
                plan["config"][key] = value
                with self.assertRaisesRegex(ValueError, "Approved AVIF/HEIC"):
                    enc.verify_image_approval_against_request(plan, req)
            plan, req, target = self.plan(self.source, fmt)
            original = enc.encode_heif

            def wrong(src, identity, dst, coder, settings, timeout, *, alpha=False):
                original(src, identity, dst, coder, (*settings[:2], "8"), timeout)

            with patch.object(enc, "encode_heif", side_effect=wrong):
                result = enc.execute_reviewed_image_batch(plan, expected_request=req)
            self.assertFalse(result[0]["ok"], result)
            self.assertIn("depth differs", str(result))
            self.assertFalse(target.exists())
            plan, req, target = self.plan(self.source, fmt)
            target.write_bytes(b"occupied")
            with self.assertRaisesRegex(ValueError, "Destination changed"):
                enc.execute_reviewed_image_batch(plan, expected_request=req)
            self.assertEqual(target.read_bytes(), b"occupied")
            self.assertEqual(before, snapshot(self.source))

    def test_preset_review_and_back(self):
        from PySide6.QtWidgets import QApplication, QDialog
        from kim_action_dialog import ActionDialog, run_convert_workflow
        app = QApplication.instance() or QApplication([])
        for fmt, speed in (("avif", "4"), ("heic", "slow")):
            req = kim_convert.parse_convert_args([
                "--format", fmt, "--heif-quality", "71", "--heif-speed", speed,
                "--heif-depth", "12", "--", str(self.source)])
            dialogs = []

            def settings_exec(dialog):
                dialog.show()
                deadline = time.monotonic() + 15
                while dialog.worker is not None and time.monotonic() < deadline:
                    app.processEvents()
                    time.sleep(.01)
                dialog.refresh()
                dialogs.append(dialog)
                self.assertEqual(enc.conversion_heif_settings(dict(format=fmt, **dialog.heif_options)),
                                 ("71", speed, "12"))
                dialog.hide()
                return QDialog.Accepted if len(dialogs) == 1 else QDialog.Rejected

            reviews = []

            class Review:
                destination_controls = None

                def __init__(self, spec):
                    reviews.append(enc.conversion_heif_settings(spec["config"]))

                def exec(self):
                    return 131

                def deleteLater(self):
                    pass

            with patch.object(ActionDialog, "exec", settings_exec), patch.object(
                    preview, "qt_classes", return_value=(None, None, Review)):
                result = run_convert_workflow("", [str(self.source)], preset_request=req)
            self.assertEqual(result["status"], "cancelled")
            self.assertEqual(reviews, [("71", speed, "12")])
            self.assertIs(dialogs[0], dialogs[1])
            dialogs[0].deleteLater()
            app.processEvents()

    def test_dialog(self):
        from PySide6.QtWidgets import QApplication
        from kim_action_dialog import ActionDialog
        app = QApplication.instance() or QApplication([])
        dialog = ActionDialog("convert", [str(self.source)])
        try:
            dialog.show()
            deadline = time.monotonic() + 15
            while dialog.worker is not None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(.01)
            self.assertIsNone(dialog.worker)
            fields = dialog.fields
            for fmt in ("avif", "heic", "png", "avif"):
                fields["format"].setCurrentIndex(fields["format"].findData(fmt))
                fields["heif_mode"].setCurrentIndex(1)
                fields["heif_quality"].setValue(73)
                dialog.refresh()
                self.assertEqual(dialog.form.isRowVisible(fields["av1_speed"]), fmt == "avif")
                self.assertEqual(dialog.form.isRowVisible(fields["hevc_preset"]), fmt == "heic")
                self.assertEqual(dialog.heif_options.get("heif_quality"), None if fmt == "png" else "73")
            fields["heif_mode"].setCurrentIndex(0)
            dialog.refresh()
            self.assertFalse(dialog.heif_options)
        finally:
            dialog.reject()
            dialog.deleteLater()
            app.processEvents()
