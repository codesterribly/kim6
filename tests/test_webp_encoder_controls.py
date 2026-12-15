"""Reviewed still WebP encoding modes and protected publication."""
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
from kim_process import source_token
from test_png_encoder_depth import magick, pixels
from test_tiff_encoder_controls import snapshot


class WebpOptions(unittest.TestCase):
    def test_options_and_cli(self):
        self.assertEqual(encoding.webp_options(), [])
        self.assertEqual(encoding.conversion_webp_settings({'format': 'webp'}), ('auto', ''))
        for mode, quality in [('lossless', ''), ('lossy', '1'), ('lossy', '85'), ('lossy', '100')]:
            args = ['--format', 'webp', '--webp-mode', mode]
            if quality:
                args += ['--webp-quality', quality]
            req = kim_convert.parse_convert_args(args + ['--', 'input.png'])
            self.assertEqual(encoding.conversion_webp_settings(kim_convert._build_convert_config('webp', req)), (mode, quality))
        for fmt, mode, quality in [('webp', 'invalid', ''), ('png', 'lossless', ''),
                                   ('webp', 'lossy', '0'), ('webp', 'lossy', '101'),
                                   ('webp', 'lossless', '85'), ('webp', 'auto', '85')]:
            with self.subTest(fmt=fmt, mode=mode, quality=quality), self.assertRaises(ValueError):
                encoding.conversion_webp_settings(dict(format=fmt, webp_mode=mode, webp_quality=quality))

    def test_animation_and_same_format(self):
        self.assertEqual(preview.conversion_rules('WEBP', 1, False, False, {'format': 'webp'}, 'webp'), 'skip')
        cfg = dict(format='webp', webp_mode='lossless')
        self.assertEqual(preview.conversion_rules('WEBP', 1, False, False, cfg, 'webp'), 'change')
        for fmt, count, apng, webp in [('PNG', 1, True, False), ('WEBP', 1, False, True), ('TIFF', 2, False, False)]:
            with self.subTest(fmt=fmt), self.assertRaisesRegex(ValueError, 'one still image'):
                preview.conversion_rules(fmt, count, apng, webp, cfg, fmt.lower())


@unittest.skipUnless(shutil.which('magick') and shutil.which('exiftool'), 'Native Convert dependencies required')
class WebpNative(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='kimng-webp-options-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'rgba.png'
        rgba = bytes(channel for i in range(37 * 23) for channel in
                     ((i * 17) % 256, (i * 31) % 256, (i * 73) % 256, 0 if i % 13 == 0 else i % 255 + 1))
        magick('-size', '37x23', '-depth', '8', 'rgba:-', 'PNG32:' + str(self.source), data=rgba)

    def plan(self, source, mode, quality=''):
        args = ['--format', 'webp', '--webp-mode', mode]
        if quality:
            args += ['--webp-quality', quality]
        req = kim_convert.parse_convert_args(args + ['--', str(source)])
        config = kim_convert._build_convert_config('webp', req)
        plan = preview.build_plan('convert', 'create', [str(source)], config, [str(source.with_suffix('.webp'))])
        self.assertEqual(plan['entries'][0]['status'], 'change', plan)
        approved = preview.convert_approval_plan(plan)
        request = dict(operation='convert', policy='create', sources=[str(source)], config=copy.deepcopy(config), destination='')
        return approved, request, Path(approved['entries'][0]['target'])

    def execute(self, source, mode, quality=''):
        before = snapshot(source)
        approved, request, target = self.plan(source, mode, quality)
        label = 'Lossless' if mode == 'lossless' else 'Lossy, quality ' + quality
        self.assertIn('(' + label + ')', approved['entries'][0]['rows'][0][3])
        self.assertNotEqual(source, target)
        result = encoding.execute_reviewed_image_batch(approved, expected_request=request)
        self.assertTrue(result[0]['ok'], result)
        encoding.verify_still_container(target, source_token(target.lstat()), 'WEBP', webp_mode=mode)
        self.assertEqual(snapshot(source), before)
        return target

    def test_lossless_exact_rgba_and_same_format(self):
        expected = pixels(self.source, '8')
        target = self.execute(self.source, 'lossless')
        self.assertEqual(pixels(target, '8'), expected)
        second = self.execute(target, 'lossless')
        self.assertEqual(pixels(second, '8'), expected)

    def test_lossy_quality_endpoints_and_alpha(self):
        expected = pixels(self.source, '8')
        for quality in ('1', '85', '100'):
            with self.subTest(quality=quality):
                target = self.execute(self.source, 'lossy', quality)
                output = pixels(target, '8')
                self.assertEqual(output[3::4], expected[3::4])
                self.assertNotEqual(output, expected)

    def test_specialized_palette_and_icc(self):
        gif = self.root / 'palette.gif'
        magick('-size', '17x19', 'xc:red', '-fill', 'blue', '-draw', 'rectangle 0,0 5,5', gif)
        target = self.execute(gif, 'lossless')
        self.assertEqual(pixels(gif, '8'), pixels(target, '8'))
        profile = encoding.find_srgb_profile()
        if not profile:
            self.skipTest('No sRGB ICC profile installed')
        source = self.root / 'icc.png'
        magick('-size', '19x23', 'gradient:red-blue', '-depth', '8', source)
        subprocess.run(['exiftool', '-overwrite_original', '-ICC_Profile<=' + profile, str(source)], check=True, capture_output=True)
        before = encoding.inspect_protected_icc(source, source_token(source.lstat()))
        self.assertTrue(before)
        for mode, quality in [('lossless', ''), ('lossy', '85')]:
            target = self.execute(source, mode, quality)
            self.assertEqual(encoding.inspect_protected_icc(target, source_token(target.lstat())), before)

    def test_qt_mode_quality_visibility_and_retention(self):
        from PySide6.QtWidgets import QApplication
        from kim_action_dialog import ActionDialog

        app = QApplication.instance() or QApplication([])
        dialog = ActionDialog('convert', [str(self.source)])
        try:
            dialog.show()
            deadline = time.monotonic() + 15
            while dialog.worker is not None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            self.assertIsNone(dialog.worker)
            fmt = dialog.fields['format']
            mode = dialog.fields['webp_mode']
            quality = dialog.fields['webp_quality']
            fmt.setCurrentIndex(fmt.findData('webp'))
            for value, visible in [('auto', False), ('lossless', False), ('lossy', True)]:
                mode.setCurrentIndex(mode.findData(value))
                dialog.refresh()
                self.assertTrue(dialog.form.isRowVisible(mode))
                self.assertEqual(dialog.form.isRowVisible(quality), visible)
            quality.setValue(67)
            dialog.refresh()
            self.assertEqual(dialog.values[-2:], ['lossy', '67'])
            fmt.setCurrentIndex(fmt.findData('png'))
            dialog.refresh()
            self.assertFalse(dialog.form.isRowVisible(mode))
            self.assertFalse(dialog.form.isRowVisible(quality))
            self.assertTrue(dialog.form.isRowVisible(dialog.fields['png_depth']))
            fmt.setCurrentIndex(fmt.findData('tiff'))
            dialog.refresh()
            self.assertTrue(dialog.form.isRowVisible(dialog.fields['tiff_compression']))
            fmt.setCurrentIndex(fmt.findData('webp'))
            dialog.refresh()
            self.assertTrue(dialog.form.isRowVisible(quality))
            self.assertEqual(dialog.values[-2:], ['lossy', '67'])
        finally:
            dialog.reject()
            dialog.deleteLater()
            app.processEvents()

    def test_approval_tampering_rejected(self):
        for mode, quality, changed in [('lossless', '', {'webp_mode': 'lossy', 'webp_quality': '85'}), ('lossy', '85', {'webp_quality': '20'})]:
            approved, request, target = self.plan(self.source, mode, quality)
            approved['config'].update(changed)
            with self.assertRaisesRegex(ValueError, 'Approved WebP settings'):
                encoding.verify_image_approval_against_request(approved, request)
            self.assertFalse(target.exists())

    def test_wrong_mode_blocks_publication(self):
        before = snapshot(self.source)
        approved, request, target = self.plan(self.source, 'lossless')
        real = encoding.encode_staged_conversion
        def wrong_encoder(*args, **kwargs):
            kwargs['jpeg_flags'] = encoding.webp_options('lossy', '85')
            return real(*args, **kwargs)
        with patch.object(encoding, 'encode_staged_conversion', side_effect=wrong_encoder):
            result = encoding.execute_reviewed_image_batch(approved, expected_request=request)
        self.assertFalse(result[0]['ok'], result)
        self.assertIn('mode differs', str(result[0]))
        self.assertFalse(target.exists())
        self.assertEqual(snapshot(self.source), before)

    def test_late_collision(self):
        approved, request, target = self.plan(self.source, 'lossless')
        before = snapshot(self.source)
        target.write_bytes(b'occupied')
        with self.assertRaisesRegex(ValueError, 'Destination changed'):
            encoding.execute_reviewed_image_batch(approved, expected_request=request)
        self.assertEqual(target.read_bytes(), b'occupied')
        self.assertEqual(snapshot(self.source), before)


if __name__ == '__main__':
    unittest.main()
