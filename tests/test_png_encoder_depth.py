"""Explicit PNG depth, protected conversion, and shared Recipe encoding."""
import copy
import struct
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import kim_convert
import kim_image_encoding as encoding
import kim_preview as preview
from test_tiff_encoder_controls import protected_bytes, snapshot


def magick(*args, data=None):
    return subprocess.run(['magick', *map(str, args)], input=data,
                          capture_output=True, check=True).stdout


def pixels(path, depth):
    return magick('-', '-alpha', 'on', '-depth', depth, '-endian', 'MSB',
                  'rgba:-', data=protected_bytes(path))


class PngDepthOptions(unittest.TestCase):
    def test_options_and_cli(self):
        self.assertEqual(encoding.png_depth_options(), [])
        for depth in ('8', '16'):
            self.assertEqual(encoding.png_depth_options(depth),
                             ['-depth', depth, '-define', 'png:bit-depth=' + depth])
            req = kim_convert.parse_convert_args([
                '--format', 'png', '--png-depth', depth, '--', 'image.tiff'])
            self.assertEqual(kim_convert._build_convert_config('png', req)['png_depth'], depth)
        for fmt, depth in [('png', '4'), ('tiff', '16'), ('png8', '16')]:
            with self.subTest(fmt=fmt, depth=depth), self.assertRaises(ValueError):
                kim_convert.parse_convert_args([
                    '--format', fmt, '--png-depth', depth, '--', 'image.tiff'])
        self.assertEqual(encoding.conversion_png_depth({'format': 'png'}), 'auto')

    def test_same_format_and_animation_eligibility(self):
        self.assertEqual(preview.conversion_rules('PNG', 1, False, False,
                         {'format': 'png'}, 'png'), 'skip')
        for depth in ('8', '16'):
            config = {'format': 'png', 'png_depth': depth}
            self.assertEqual(preview.conversion_rules('PNG', 1, False, False,
                             config, 'png'), 'change')
            for fmt, count, apng, webp in [('PNG', 1, True, False),
                                            ('WEBP', 1, False, True),
                                            ('TIFF', 2, False, False)]:
                with self.subTest(fmt=fmt, depth=depth), self.assertRaisesRegex(ValueError, 'one still image'):
                    preview.conversion_rules(fmt, count, apng, webp, config, fmt.lower())


@unittest.skipUnless(shutil.which('magick') and shutil.which('exiftool'),
                     'Native Convert dependencies required')
class PngDepthNative(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='kimng-png-depth-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'rgba.tiff'
        # More than 256 distinct colors and partial alpha; no palette shortcut.
        rgba = b''.join(struct.pack('>4H', (i * 173) % 65536, (i * 211) % 65536,
                                    (i * 347) % 65536, 1000 + (i * 109) % 63500)
                        for i in range(31 * 19))
        magick('-size', '31x19', '-depth', '16', '-endian', 'MSB', 'rgba:-',
               '-compress', 'None', self.source, data=rgba)

    def plan(self, source, depth, destination=None):
        req = kim_convert.parse_convert_args([
            '--format', 'png', '--png-depth', depth, '--', str(source)])
        config = kim_convert._build_convert_config('png', req)
        seed = (destination or source.parent) / (source.stem + '.png')
        plan = preview.build_plan('convert', 'create', [str(source)], config, [str(seed)])
        self.assertEqual(plan['entries'][0]['status'], 'change', plan)
        approved = preview.convert_approval_plan(plan)
        request = dict(operation='convert', policy='create', sources=[str(source)],
                       config=copy.deepcopy(config), destination=str(destination or ''))
        target = Path(approved['entries'][0]['target'])
        self.assertNotEqual(target, source)
        return approved, request, target

    def execute(self, source, depth, destination=None):
        before = snapshot(source)
        expected = pixels(source, depth)
        approved, request, target = self.plan(source, depth, destination)
        self.assertIn('(' + depth + '-bit)', approved['entries'][0]['rows'][0][3])
        results = encoding.execute_reviewed_image_batch(approved, expected_request=request)
        self.assertTrue(results[0]['ok'], results)
        self.assertEqual(protected_bytes(target)[24], int(depth))
        self.assertEqual(pixels(target, depth), expected)
        self.assertEqual(snapshot(source), before)
        return approved, target

    def test_native_rgba_and_review_disclosures(self):
        for depth in ('8', '16'):
            with self.subTest(depth=depth):
                approved, target = self.execute(self.source, depth)
                warnings = ' '.join(approved['entries'][0]['warnings'])
                self.assertIn('Color precision: ' + depth + '-bit PNG output', warnings)

    def test_embedded_profile_preserved(self):
        profile = encoding.find_srgb_profile()
        if not profile:
            self.skipTest('No sRGB ICC profile installed')
        source = self.root / 'profiled.tiff'
        magick('-size', '11x13', 'gradient:red-blue', '-depth', '8', source)
        subprocess.run(['exiftool', '-overwrite_original', '-ICC_Profile<=' + profile,
                        str(source)], check=True, capture_output=True)
        from kim_process import source_token
        original = encoding.inspect_protected_icc(source, source_token(source.lstat()))
        self.assertTrue(original)
        for depth in ('8', '16'):
            with self.subTest(depth=depth):
                _, target = self.execute(source, depth)
                self.assertEqual(encoding.inspect_protected_icc(target, source_token(target.lstat())), original)

    def test_same_format_and_numbered_publication(self):
        source = self.root / 'same.png'
        magick('-size', '23x19', 'gradient:#123456789abcdef0-#fedcba9876543210',
               '-depth', '16', 'PNG64:' + str(source))
        occupied = self.root / 'same_1.png'
        occupied.write_bytes(b'existing')
        for depth in ('8', '16'):
            with self.subTest(depth=depth):
                approved, target = self.execute(source, depth)
                self.assertNotEqual(target, occupied)
                self.assertIn('PNG → PNG', approved['entries'][0]['rows'][0][3])
                self.assertEqual(occupied.read_bytes(), b'existing')

    def test_grayscale_and_low_color_specialized_input(self):
        gray = self.root / 'gray.tiff'
        magick('-size', '19x21', 'gradient:black-white', '-colorspace', 'gray',
               '-depth', '16', gray)
        gif = self.root / 'palette.gif'
        magick('-size', '19x21', 'xc:red', '-fill', 'blue', '-draw', 'rectangle 0,0 5,5',
               '-transparent', 'blue', gif)
        for source in (gray, gif):
            for depth in ('8', '16'):
                with self.subTest(source=source.name, depth=depth):
                    self.execute(source, depth)

    def test_approval_tampering_rejected(self):
        approved, request, target = self.plan(self.source, '16')
        approved['config']['png_depth'] = '8'
        with self.assertRaisesRegex(ValueError, 'Approved PNG bit depth'):
            encoding.verify_image_approval_against_request(approved, request)
        self.assertFalse(target.exists())

    def test_wrong_output_depth_blocks_publication(self):
        before = snapshot(self.source)
        approved, request, target = self.plan(self.source, '16')
        real = encoding.encode_staged_conversion
        def wrong_encoder(*args, **kwargs):
            kwargs['jpeg_flags'] = encoding.png_depth_options('8')
            return real(*args, **kwargs)
        with patch.object(encoding, 'encode_staged_conversion', side_effect=wrong_encoder):
            results = encoding.execute_reviewed_image_batch(approved, expected_request=request)
        self.assertFalse(results[0]['ok'], results)
        self.assertIn('bit depth differs', str(results[0]))
        self.assertFalse(target.exists())
        self.assertEqual(snapshot(self.source), before)

    def test_late_collision_blocks_publication(self):
        before = snapshot(self.source)
        approved, request, target = self.plan(self.source, '8')
        target.write_bytes(b'occupied after review')
        with self.assertRaisesRegex(ValueError, 'Destination changed'):
            encoding.execute_reviewed_image_batch(approved, expected_request=request)
        self.assertEqual(target.read_bytes(), b'occupied after review')
        self.assertEqual(snapshot(self.source), before)

    def test_recipes_use_exact_depth(self):
        import kim_recipe_core as core
        from test_recipes import recipe
        source = self.root / 'recipe.tiff'
        magick('-size', '17x13', 'gradient:#123456789abcdef0-#fedcba9876543210',
               '-depth', '16', '-strip', source)
        before = snapshot(source)
        for depth in ('8', '16'):
            with self.subTest(depth=depth):
                expected = pixels(source, depth)
                result = core.execute(recipe([
                    {'op': 'image.convert', 'format': 'png', 'quality': 81, 'depth': depth},
                    {'op': 'image.compress', 'preset': 'custom', 'quality': 81,
                     'png_level': 3, 'jpeg_progressive': False, 'jpeg_optimize': False},
                    {'op': 'metadata.strip_all'},
                    {'op': 'file.rename_output', 'pattern': '{stem}_' + depth},
                ]), [source])[0]
                self.assertTrue(result['ok'], result)
                output = Path(result['output'])
                self.assertEqual(protected_bytes(output)[24], int(depth))
                self.assertEqual(pixels(output, depth), expected)
        self.assertEqual(snapshot(source), before)


if __name__ == '__main__':
    unittest.main()
