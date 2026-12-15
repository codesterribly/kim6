"""Reviewed JPEG XL encoder controls and preservation contracts."""

import copy
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import kim_convert
import kim_image_encoding as encoding
import kim_preview as preview
from test_png_encoder_depth import magick, pixels
from test_tiff_encoder_controls import protected_bytes, snapshot


class JxlOptions(unittest.TestCase):
    def test_cli_settings_and_bounds(self):
        self.assertEqual(encoding.jxl_options(), ['-d', '0', '-e', '3'])
        for mode, quality, effort in [
            ('lossless', '', '1'),
            ('lossless', '', '9'),
            ('lossy', '1', '3'),
            ('lossy', '99', '5'),
        ]:
            args = ['--format', 'jxl', '--jxl-mode', mode, '--jxl-effort', effort]
            if quality:
                args += ['--jxl-quality', quality]
            req = kim_convert.parse_convert_args(args + ['--', 'input.png'])
            config = kim_convert._build_convert_config('jxl', req)
            self.assertEqual(
                encoding.conversion_jxl_settings(config),
                (mode, quality, effort),
            )

        req = kim_convert.parse_convert_args([
            '--format', 'jxl', '--jxl-mode', 'lossy', '--', 'input.png'
        ])
        self.assertEqual(
            encoding.conversion_jxl_settings(
                kim_convert._build_convert_config('jxl', req)
            ), ('lossy', '90', '3')
        )

        for fmt, mode, quality, effort in [
            ('png', 'lossless', '', '3'),
            ('jxl', 'auto', '', '3'),
            ('jxl', 'lossless', '90', '3'),
            ('jxl', 'lossy', '100', '3'),
            ('jxl', 'lossy', '0', '3'),
            ('jxl', 'lossy', '90', '10'),
            ('jxl', 'lossless', '', '0'),
            ('jxl', 'invalid', '', '3'),
        ]:
            with self.subTest(mode=mode, quality=quality, effort=effort):
                with self.assertRaises(ValueError):
                    encoding.conversion_jxl_settings(dict(
                        format=fmt, jxl_mode=mode,
                        jxl_quality=quality, jxl_effort=effort,
                    ))

    def test_same_format_and_animation(self):
        self.assertEqual(
            preview.conversion_rules(
                'JXL', 1, False, False, {'format': 'jxl'}, 'jxl'
            ), 'skip'
        )
        cfg = dict(format='jxl', jxl_mode='lossless', jxl_effort='3')
        self.assertEqual(
            preview.conversion_rules('JXL', 1, False, False, cfg, 'jxl'),
            'change',
        )
        for fmt, count, apng, webp in [
            ('PNG', 1, True, False),
            ('WEBP', 1, False, True),
            ('TIFF', 2, False, False),
        ]:
            with self.subTest(fmt=fmt), self.assertRaisesRegex(
                ValueError, 'one still image'
            ):
                preview.conversion_rules(
                    fmt, count, apng, webp, cfg, fmt.lower()
                )


@unittest.skipUnless(
    encoding.reference_jxl_available()
    and shutil.which('magick')
    and shutil.which('exiftool'),
    'Native JPEG XL dependencies required',
)
class JxlNative(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='kimng-jxl-controls-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'rgba.png'
        magick(
            '-size', '37x23',
            'gradient:#123456789abcdef0-#fedcba9876543210',
            '-depth', '16', 'PNG64:' + str(self.source),
        )

    def plan(self, source, mode, quality='', effort='3'):
        args = ['--format', 'jxl', '--jxl-mode', mode]
        if effort:
            args += ['--jxl-effort', effort]
        if quality:
            args += ['--jxl-quality', quality]

        req = kim_convert.parse_convert_args(args + ['--', str(source)])
        cfg = kim_convert._build_convert_config('jxl', req)
        plan = preview.build_plan(
            'convert', 'create', [str(source)],
            cfg, [str(source.with_suffix('.jxl'))],
        )
        return plan, cfg

    def approve(self, source, mode, quality='', effort='3'):
        plan, cfg = self.plan(source, mode, quality, effort)
        self.assertEqual(plan['entries'][0]['status'], 'change', plan)
        approved = preview.convert_approval_plan(plan)
        request = dict(
            operation='convert', policy='create',
            sources=[str(source)],
            config=copy.deepcopy(cfg), destination='',
        )
        return approved, request, Path(approved['entries'][0]['target'])

    def execute(self, source, mode, quality='', effort='3'):
        before = snapshot(source)
        approved, request, target = self.approve(
            source, mode, quality, effort
        )
        label = (
            f'Lossless, effort {effort}' if mode == 'lossless'
            else f'Lossy, quality {quality}, effort {effort}'
        )
        self.assertIn(label, approved['entries'][0]['rows'][0][3])
        result = encoding.execute_reviewed_image_batch(
            approved, expected_request=request
        )
        self.assertTrue(result[0]['ok'], result)
        self.assertNotEqual(source, target)
        self.assertEqual(snapshot(source), before)
        return target

    def decode(self, target):
        raster = self.root / (target.stem + '.decoded.pam')
        subprocess.run(
            ['djxl', str(target), str(raster)],
            check=True, capture_output=True,
        )
        return raster

    def test_lossy_quality_endpoints_exact_16bit_alpha(self):
        expected = pixels(self.source, '16')
        for quality, effort in [('1', '1'), ('90', '3'), ('99', '9')]:
            with self.subTest(quality=quality, effort=effort):
                target = self.execute(
                    self.source, 'lossy', quality, effort
                )
                info = encoding._inspect_reference_jxl_info(target, 60)
                self.assertEqual(
                    (info.coding_mode, info.depth, info.channels),
                    ('lossy', 16, 'RGB+Alpha'),
                )
                actual = pixels(self.decode(target), '16')
                self.assertEqual(len(actual), len(expected))
                self.assertEqual(
                    [actual[i:i+2] for i in range(6, len(actual), 8)],
                    [expected[i:i+2] for i in range(6, len(expected), 8)],
                )
                self.assertNotEqual(actual, expected)

    def test_lossless_effort_and_same_format(self):
        expected = pixels(self.source, '16')
        original = self.execute(self.source, 'lossless', effort='1')
        self.assertEqual(pixels(self.decode(original), '16'), expected)
        new = self.execute(original, 'lossless', effort='5')
        self.assertEqual(pixels(self.decode(new), '16'), expected)
        lossy = self.execute(original, 'lossy', '90', '3')
        self.assertEqual(
            encoding._inspect_reference_jxl_info(lossy, 60).coding_mode,
            'lossy',
        )

    def test_direct_jpeg_reconstruction_only_in_lossless_mode(self):
        source = self.root / 'input.jpg'
        magick(
            '-size', '47x31', 'gradient:red-blue',
            '-quality', '91', source,
        )
        original = protected_bytes(source)
        target = self.execute(source, 'lossless', effort='3')
        self.assertTrue(
            encoding._inspect_reference_jxl_info(target, 60).has_jbrd
        )
        rebuilt = self.root / 'rebuilt.jpg'
        subprocess.run(
            ['djxl', str(target), str(rebuilt)],
            capture_output=True, check=True,
        )
        self.assertEqual(protected_bytes(rebuilt), original)
        target = self.execute(source, 'lossy', '85', '3')
        self.assertFalse(
            encoding._inspect_reference_jxl_info(target, 60).has_jbrd
        )

    def test_profiled_lossy_and_lossless_retain_display_icc(self):
        profile = encoding.find_srgb_profile()
        if not profile:
            self.skipTest('No sRGB ICC profile installed')
        from kim_process import source_token
        for extension in ('png', 'jpg'):
            source = self.root / ('profiled.' + extension)
            if extension == 'png':
                shutil.copyfile(self.source, source)
            else:
                magick('-size', '47x31', 'gradient:red-blue', '-quality', '91', source)
            subprocess.run(['exiftool', '-overwrite_original', '-ICC_Profile<=' + profile,
                            str(source)], capture_output=True, check=True)
            expected = encoding.inspect_protected_icc(source, source_token(source.lstat()))
            self.assertTrue(expected)
            before = snapshot(source)
            depth = '16' if extension == 'png' else '8'
            original = pixels(source, depth)
            for mode, quality in [('lossy', '1'), ('lossy', '90'), ('lossy', '99'), ('lossless', '')]:
                with self.subTest(extension=extension, mode=mode, quality=quality):
                    approved, _, _ = self.approve(source, mode, quality)
                    if mode == 'lossy':
                        self.assertIn('profile-preserving lossy encoding', ' '.join(approved['entries'][0]['warnings']))
                    target = self.execute(source, mode, quality)
                    actual = pixels(self.decode(target), depth)
                    self.assertEqual(encoding.inspect_protected_icc(target, source_token(target.lstat())), expected)
                    if mode == 'lossy':
                        self.assertNotEqual(actual, original)
                        stride = 8 if depth == '16' else 4
                        alpha_offset = 6 if depth == '16' else 3
                        self.assertEqual([actual[i+alpha_offset:i+stride] for i in range(0,len(actual),stride)],
                                         [original[i+alpha_offset:i+stride] for i in range(0,len(original),stride)])
                        self.assertFalse(encoding._inspect_reference_jxl_info(target, 60).has_jbrd)
                    elif extension == 'jpg':
                        # Reversible JPEG recompression is verified by the original
                        # JPEG bytes, not differences between independent JPEG decoders.
                        rebuilt = self.root / 'profiled-rebuilt.jpg'
                        subprocess.run(['djxl', str(target), str(rebuilt)],
                                       capture_output=True, check=True)
                        self.assertEqual(protected_bytes(rebuilt), protected_bytes(source))
                    else:
                        self.assertEqual(actual, original)
                    self.assertEqual(snapshot(source), before)

    def test_profiled_lossy_rejects_changed_display_profile(self):
        profile = encoding.find_srgb_profile()
        if not profile:
            self.skipTest('No sRGB ICC profile installed')
        source = self.root / 'profiled.png'
        shutil.copyfile(self.source, source)
        subprocess.run(['exiftool', '-overwrite_original', '-ICC_Profile<=' + profile,
                        str(source)], capture_output=True, check=True)
        before = snapshot(source)
        approved, request, target = self.approve(source, 'lossy', '90')
        real = encoding.reference_jxl_run
        def drop_profile_preserving_mode(args, timeout):
            if args[0] == 'cjxl':
                args = [arg for arg in args if arg != '--disable_perceptual_optimizations']
            return real(args, timeout)
        with patch.object(encoding, 'reference_jxl_run', side_effect=drop_profile_preserving_mode):
            result = encoding.execute_reviewed_image_batch(approved, expected_request=request)
        self.assertFalse(result[0]['ok'], result)
        self.assertIn('ICC profile retention', str(result[0]))
        self.assertFalse(target.exists())
        self.assertEqual(snapshot(source), before)

    def test_profiled_camera_jpeg_retains_primary_color_and_original(self):
        import struct
        from kim_process import source_token
        profile = encoding.find_srgb_profile()
        if not profile:
            self.skipTest('No sRGB ICC profile installed')
        base = self.root / 'base.jpg'
        magick('-size', '47x31', 'gradient:red-blue', '-quality', '91', base)
        subprocess.run(['exiftool', '-overwrite_original', '-ICC_Profile<=' + profile,
                        str(base)], capture_output=True, check=True)
        original = protected_bytes(base)
        expected_icc = encoding.inspect_protected_icc(base, source_token(base.lstat()))
        # Synthetic auxiliary markers exercise the same primary-image path and
        # disclosures as camera JPEGs, without pretending to be a genuine Pixel file.
        def app(marker, payload):
            return bytes([0xff, marker]) + struct.pack('>H', len(payload) + 2) + payload
        iso = b'urn:iso:std:iso:ts:21496:-1\x00\x00\x00\x00\x00'
        mpf = b'MPF\x00MM\x00*\x00\x00\x00\x08\x00\x00\x00\x00\x00\x00'
        video = b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom'
        source = self.root / 'camera.MP.jpg'
        source.write_bytes(original[:2] + app(0xe2, iso) + app(0xe2, mpf) + original[2:] + video)
        before = snapshot(source)
        approved, _, _ = self.approve(source, 'lossy', '90')
        notes = ' '.join(approved['entries'][0]['warnings'])
        for warning in ('Ultra HDR gain map', 'MPF auxiliary JPEG', 'Motion Photo embedded video'):
            self.assertIn(warning, notes)
        target = self.execute(source, 'lossy', '90')
        self.assertEqual(encoding.inspect_protected_icc(target, source_token(target.lstat())), expected_icc)
        self.assertFalse(encoding._inspect_reference_jxl_info(target, 60).has_jbrd)
        self.assertEqual(snapshot(source), before)

    def test_wide_rgb_profile_and_subsequent_jxl_derivative(self):
        from kim_process import source_token
        profile = next((p for p in (
            Path('/usr/share/color/icc/colord/AdobeRGB1998.icc'),
            Path('/usr/share/color/icc/compatibleWithAdobeRGB1998.icc'),
        ) if p.is_file()), None)
        if profile is None:
            self.skipTest('No Adobe RGB ICC profile installed')
        source = self.root / 'wide.jpg'
        magick('-size', '47x31', 'gradient:red-blue', '-quality', '91', source)
        subprocess.run(['exiftool', '-overwrite_original', '-ICC_Profile<=' + str(profile),
                        str(source)], capture_output=True, check=True)
        expected = encoding.inspect_protected_icc(source, source_token(source.lstat()))
        before = snapshot(source)
        target = self.execute(source, 'lossy', '90')
        self.assertEqual(encoding.inspect_protected_icc(target, source_token(target.lstat())), expected)
        second = self.execute(target, 'lossy', '85')
        self.assertEqual(encoding.inspect_protected_icc(second, source_token(second.lstat())), expected)
        self.assertEqual(snapshot(source), before)

    def test_skipped_review_has_no_output_or_inapplicable_loss_disclosure(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        view = preview.qt_classes()[0]()
        try:
            plan = dict(operation='convert', policy='create', total=1,
                        config={'format': 'jxl'}, entries=[{
                            'source': str(self.source), 'target': str(self.source),
                            'status': 'skip', 'publication': 'create', 'input_format': 'PNG',
                            'skip_reason': 'Unsupported color encoding.',
                            'warnings': ['Auxiliary content will not be retained.'],
                            'rows': [[self.source.name, '(no output)', '', 'PNG to JXL', 'Skipped']],
                        }])
            view.show_plan(plan)
            view.table.selectRow(0)
            app.processEvents()
            text = view.impact_details.toPlainText()
            self.assertIn('Planned output: No output', text)
            self.assertIn('Skipped: Unsupported color encoding.', text)
            self.assertNotIn('Planned output: ' + str(self.source), text)
            self.assertNotIn('Auxiliary content will not be retained.', text)
        finally:
            view.cancel_thumbnails()
            view.close()
            view.deleteLater()
            app.processEvents()

    def test_non_srgb_sources_blocked_during_review(self):
        ppm = self.root / 'wide.ppm'
        magick('-size', '17x13', 'gradient:red-blue', '-depth', '8', ppm)
        wide = self.root / 'wide.jxl'
        subprocess.run(
            ['cjxl', str(ppm), str(wide), '-d', '0', '-e', '3',
             '-x', 'color_space=DisplayP3'],
            check=True, capture_output=True,
        )
        self.assertIn(
            'P3 primaries,',
            encoding._inspect_reference_jxl_info(wide, 60).color_description,
        )

        cmyk = self.root / 'cmyk.jpg'
        magick(
            '-size', '17x13', 'gradient:red-blue',
            '-colorspace', 'CMYK', '-strip', cmyk,
        )

        for source in (wide, cmyk):
            with self.subTest(source=source.name):
                before = snapshot(source)
                plan, _ = self.plan(source, 'lossy', '90')
                self.assertNotEqual(
                    plan['entries'][0]['status'], 'change', plan
                )
                self.assertIn(
                    'qualified sRGB or grayscale', str(plan['entries'][0])
                )
                self.assertEqual(snapshot(source), before)

    def test_lossy_grayscale(self):
        source = self.root / 'gray.png'
        magick(
            '-size', '31x19', 'gradient:black-white',
            '-colorspace', 'Gray', '-depth', '16',
            '-define', 'png:bit-depth=16', source,
        )
        output = self.execute(source, 'lossy', '90')
        info = encoding._inspect_reference_jxl_info(output, 60)
        self.assertEqual(
            (info.coding_mode, info.depth, info.channels),
            ('lossy', 16, 'Grayscale'),
        )

    def test_wrong_mode_rejected_before_publication(self):
        before = snapshot(self.source)
        approved, request, target = self.approve(
            self.source, 'lossy', '90'
        )
        real = encoding.reference_jxl_run

        def substitute_lossless(args, timeout):
            if args[0] == 'cjxl':
                args = [*args[:3], '-d', '0', '-e', '3']
            return real(args, timeout)

        with patch.object(
            encoding, 'reference_jxl_run', side_effect=substitute_lossless
        ):
            result = encoding.execute_reviewed_image_batch(
                approved, expected_request=request
            )
        self.assertFalse(result[0]['ok'], result)
        self.assertIn('mode or color encoding differs', str(result[0]))
        self.assertFalse(target.exists())
        self.assertEqual(snapshot(self.source), before)

    def test_lost_alpha_rejected(self):
        before = snapshot(self.source)
        approved, request, target = self.approve(
            self.source, 'lossy', '1'
        )
        real = encoding.reference_jxl_run

        def corrupt_alpha(args, timeout):
            if args[0] == 'cjxl':
                args = [a for a in args if a != '--resampling=1']
            return real(args, timeout)

        with patch.object(
            encoding, 'reference_jxl_run', side_effect=corrupt_alpha
        ):
            result = encoding.execute_reviewed_image_batch(
                approved, expected_request=request
            )
        self.assertFalse(result[0]['ok'], result)
        self.assertFalse(target.exists())
        self.assertEqual(snapshot(self.source), before)

    def test_tampered_settings_and_late_collision(self):
        for key, value in [('jxl_quality', '30'), ('jxl_effort', '9')]:
            approved, request, target = self.approve(
                self.source, 'lossy', '90'
            )
            approved['config'][key] = value
            with self.assertRaisesRegex(
                ValueError, 'Approved JPEG XL settings'
            ):
                encoding.verify_image_approval_against_request(
                    approved, request
                )
            self.assertFalse(target.exists())

        approved, request, target = self.approve(
            self.source, 'lossy', '90'
        )
        before = snapshot(self.source)
        target.write_bytes(b'occupied')

        with self.assertRaisesRegex(ValueError, 'Destination changed'):
            encoding.execute_reviewed_image_batch(
                approved, expected_request=request
            )

        self.assertEqual(target.read_bytes(), b'occupied')
        self.assertEqual(snapshot(self.source), before)

    def test_qt_controls(self):
        from PySide6.QtWidgets import QApplication
        from kim_action_dialog import ActionDialog

        app = QApplication.instance() or QApplication([])
        dialog = ActionDialog('convert', [str(self.source)])
        try:
            dialog.show()
            deadline = time.monotonic() + 15
            while dialog.worker is not None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(.01)

            self.assertIsNone(dialog.worker)

            fmt = dialog.fields['format']
            mode = dialog.fields['jxl_mode']
            quality = dialog.fields['jxl_quality']
            effort = dialog.fields['jxl_effort']

            fmt.setCurrentIndex(fmt.findData('jxl'))

            for value in ('auto', 'lossless', 'lossy'):
                mode.setCurrentIndex(mode.findData(value))
                dialog.refresh()
                self.assertTrue(dialog.form.isRowVisible(mode))
                self.assertEqual(
                    dialog.form.isRowVisible(quality), value == 'lossy'
                )
                self.assertEqual(
                    dialog.form.isRowVisible(effort), value != 'auto'
                )

            quality.setValue(73)
            effort.setValue(5)
            dialog.refresh()
            self.assertEqual(dialog.values[-5:-2], ['lossy', '73', '5'])

            fmt.setCurrentIndex(fmt.findData('webp'))
            dialog.refresh()
            for field in (mode, quality, effort):
                self.assertFalse(dialog.form.isRowVisible(field))

            fmt.setCurrentIndex(fmt.findData('jxl'))
            dialog.refresh()
            self.assertEqual(dialog.values[-5:-2], ['lossy', '73', '5'])

        finally:
            dialog.reject()
            dialog.deleteLater()
            app.processEvents()


if __name__ == '__main__':
    unittest.main()
