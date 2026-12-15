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
