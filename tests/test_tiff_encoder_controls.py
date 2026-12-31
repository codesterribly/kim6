"""TIFF Convert settings, review, native output, and publication regressions."""
import copy
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import kim_convert
import kim_image_encoding as encoding
import kim_preview as preview
from kim_process import open_inspection_fd


def protected_bytes(path):
    with os.fdopen(open_inspection_fd(path), 'rb') as stream:
        return stream.read()


def snapshot(path):
    st = path.stat()
    return (hashlib.sha256(protected_bytes(path)).hexdigest(), st.st_size,
            st.st_atime_ns, st.st_mtime_ns, st.st_ctime_ns)


def pixels(path):
    return subprocess.run(
        ['magick', '-', '-alpha', 'on', '-depth', '16', '-endian', 'MSB', 'rgba:-'],
        input=protected_bytes(path), capture_output=True, check=True,
    ).stdout


class TiffOptionTests(unittest.TestCase):
    def test_shared_options_and_cli_validation(self):
        self.assertEqual(encoding.tiff_options(), [])
        for mode, flag in [('none', 'None'), ('lzw', 'LZW'), ('zip', 'Zip'), ('jpeg', 'JPEG')]:
            expected = ['-compress', flag] if mode != 'jpeg' else [
                '-depth', '8', '-compress', 'JPEG', '-quality', '90']
            self.assertEqual(encoding.tiff_options(mode), expected)
            req = kim_convert.parse_convert_args([
                '--format', 'tiff', '--tiff-compression', mode, '--', 'input.png'])
            self.assertEqual(kim_convert._build_convert_config('tiff', req)['tiff_compression'], mode)
        for fmt, mode in [('png', 'lzw'), ('png', 'jpeg'), ('tiff', 'unknown')]:
            with self.subTest(format=fmt, mode=mode), self.assertRaises(ValueError):
                kim_convert.parse_convert_args([
                    '--format', fmt, '--tiff-compression', mode, '--', 'input.png'])
        self.assertEqual(encoding.conversion_tiff_mode({'format': 'tiff'}), 'auto')

    def test_explicit_compression_admission(self):
        config = {'format': 'tiff', 'tiff_compression': 'zip'}
        for frames in (1, 2):
            self.assertEqual(preview.conversion_rules('TIFF', frames, False, False, config, 'tiff'), 'change')
            self.assertEqual(preview.conversion_rules('TIFF', frames, False, False,
                             {'format': 'tiff'}, 'tiff'), 'skip')
        for fmt, frames, apng, webp in [('GIF', 2, False, False),
                                        ('PNG', 2, True, False), ('WEBP', 2, False, True),
                                        ('PSD', 2, False, False)]:
            with self.subTest(format=fmt), self.assertRaisesRegex(ValueError, 'qualified TIFF pages'):
                preview.conversion_rules(fmt, frames, apng, webp, config, fmt.lower())


@unittest.skipUnless(shutil.which('magick') and shutil.which('exiftool'),
                     'Native Convert dependencies required')
class TiffNativeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='kimng-tiff-options-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'input.png'
        subprocess.run(['magick', '-size', '17x13',
                        'gradient:#123456789abcdef0-#fedcba9876543210',
                        '-depth', '16', 'PNG64:' + str(self.source)], check=True)

    def plan(self, mode):
        directory = self.root / mode
        directory.mkdir()
        target = directory / 'input.tiff'
        req = kim_convert.parse_convert_args([
            '--format', 'tiff', '--tiff-compression', mode, '--output-dir',
            str(directory), '--', str(self.source)])
        config = kim_convert._build_convert_config('tiff', req)
        plan = preview.build_plan('convert', 'create', [str(self.source)],
                                  config, [str(target)])
        self.assertEqual(plan['entries'][0]['status'], 'change', plan)
        approved = preview.convert_approval_plan(plan)
        request = dict(operation='convert', policy='create',
                       sources=[str(self.source)], config=copy.deepcopy(config),
                       destination=str(directory))
        return approved, request, target

    def test_real_review_and_publication_preserve_16bit_rgba(self):
        before = snapshot(self.source)
        original_pixels = pixels(self.source)
        self.assertEqual(len(original_pixels), 17 * 13 * 8)
        for mode, flag, label in [('none', 'None', 'Uncompressed'),
                                  ('lzw', 'LZW', 'LZW'), ('zip', 'Zip', 'ZIP')]:
            with self.subTest(mode=mode):
                approved, request, target = self.plan(mode)
                self.assertIn('(' + label + ')', approved['entries'][0]['rows'][0][3])
                results = encoding.execute_reviewed_image_batch(approved, expected_request=request)
                self.assertTrue(results[0]['ok'], results)
                self.assertEqual(snapshot(self.source), before)
                facts = subprocess.run(['magick', 'identify', '+ping', '-format',
                                        '%m|%C|%z|%A', '-'], input=protected_bytes(target),
                                       capture_output=True, check=True).stdout.decode()
                self.assertEqual(facts, f'TIFF|{flag}|16|Blend')
                self.assertEqual(pixels(target), original_pixels)
        self.assertEqual(snapshot(self.source), before)

    def test_recipes_retain_existing_tiff_modes(self):
        import kim_recipe_core as core
        from test_recipes import recipe

        source = self.root / 'recipe.png'
        subprocess.run(['magick', '-size', '17x13', 'gradient:red-blue',
                        '-strip', '-define', 'png:exclude-chunks=all', str(source)],
                       check=True)
        before = snapshot(source)
        for mode, flag in [('none', 'None'), ('lzw', 'LZW'), ('zip', 'Zip'),
                           ('zstd', 'Zstd'), ('lzma', 'LZMA'), ('rle', 'RLE')]:
            with self.subTest(mode=mode):
                steps = [
                    {'op': 'image.convert', 'format': 'tiff', 'quality': 81,
                     'tiff_compression': mode},
                    {'op': 'file.rename_output', 'pattern': '{stem}_' + mode},
                ]
                result = core.execute(recipe(steps), [source])[0]
                self.assertTrue(result['ok'], result)
                facts = subprocess.run(['magick', 'identify', '-format', '%C', '-'],
                                       input=protected_bytes(Path(result['output'])),
                                       capture_output=True, check=True).stdout.decode()
                self.assertEqual(facts, flag)
        self.assertEqual(snapshot(source), before)

    def tiff_source(self, pages):
        first = self.root / 'first.tiff'
        second = self.root / 'second.tiff'
        subprocess.run(['magick', '-size', '19x13', 'gradient:red-blue', '-depth', '8',
                        '-compress', 'None', str(first)], check=True)
        subprocess.run(['magick', '-size', '23x17', 'gradient:#123456789abcdef0-#fedcba9876543210',
                        '-alpha', 'on', '-depth', '16', '-compress', 'None', str(second)], check=True)
        profile = encoding.find_srgb_profile()
        if profile:
            subprocess.run(['exiftool', '-overwrite_original', '-ICC_Profile<=' + profile, str(second)],
                           check=True, capture_output=True)
        source = self.root / 'source.tiff'
        subprocess.run(['magick', *map(str, [first] if pages == 1 else [first, second]),
                        '-compress', 'None', str(source)], check=True)
        self.source = source
        return source

    def test_same_format_and_multipage_lossless_recompression(self):
        from kim_process import source_token
        from kim_tiff_verify import recompression_pages

        for count in (1, 2):
            with self.subTest(pages=count):
                source = self.tiff_source(count)
                before = snapshot(source)
                identity = source_token(source.lstat())
                expected = recompression_pages(source, identity)
                self.assertEqual(len(expected), count)
                self.assertEqual([page[2] for page in expected], [8, 16][:count])
                expected_signatures = encoding.tiff_page_signatures(source, identity, expected)
                for mode in ('none', 'lzw', 'zip'):
                    with self.subTest(mode=mode):
                        approved, request, target = self.plan(mode)
                        self.assertEqual(encoding.classify_conversion_entry(
                            approved['entries'][0], approved['config']), 'tiff_recompression')
                        self.assertIn('TIFF recompression:', str(approved['entries'][0]['warnings']))
                        results = encoding.execute_reviewed_image_batch(approved, expected_request=request)
                        self.assertTrue(results[0]['ok'], results)
                        observed = recompression_pages(target, source_token(target.lstat()))
                        self.assertEqual(observed, expected)
                        self.assertEqual(encoding.tiff_page_signatures(
                            target, source_token(target.lstat()), observed, mode=mode), expected_signatures)
                        self.assertEqual(snapshot(source), before)
                        target.unlink()
                        target.parent.rmdir()

    def test_multipage_wrong_compression_or_changed_samples_not_published(self):
        source = self.tiff_source(2)
        before = snapshot(source)
        real = encoding.run_protected_image_encoder
        for fault in ('compression', 'samples'):
            with self.subTest(fault=fault):
                approved, request, target = self.plan('zip')

                def wrong(*args, **kwargs):
                    command = list(args[2])
                    if command[0] == 'magick' and '-compress' in command:
                        if fault == 'compression':
                            command[command.index('-compress') + 1] = 'None'
                        else:
                            command[-1:-1] = ['-channel', 'R', '-evaluate', 'add', '10%', '+channel']
                        args = (*args[:2], command, *args[3:])
                    return real(*args, **kwargs)

                with patch.object(encoding, 'run_protected_image_encoder', side_effect=wrong):
                    result = encoding.execute_reviewed_image_batch(approved, expected_request=request)
                self.assertFalse(result[0]['ok'], result)
                self.assertIn('compression differs' if fault == 'compression' else 'page samples changed', str(result))
                self.assertFalse(target.exists())
                self.assertEqual(snapshot(source), before)
                target.parent.rmdir()

    def test_unqualified_tiff_precision_blocked(self):
        self.source = self.root / 'float.tiff'
        subprocess.run(['magick', '-size', '19x13', 'gradient:red-blue', '-depth', '32',
                        '-define', 'quantum:format=floating-point', str(self.source)], check=True)
        before = snapshot(self.source)
        target = self.root / 'converted.tiff'
        config = {'format': 'tiff', 'tiff_compression': 'zip'}
        plan = preview.build_plan('convert', 'create', [str(self.source)], config, [str(target)])
        self.assertNotEqual(plan['entries'][0]['status'], 'change', plan)
        self.assertIn('unsigned 8/16-bit', str(plan))
        self.assertEqual(snapshot(self.source), before)

    def test_jpeg_tiff_native_publication(self):
        for suffix in ("png", "tiff"):
            with self.subTest(source=suffix):
                self.source = self.root / ("opaque." + suffix)
                subprocess.run([
                    "magick", "-size", "128x96", "gradient:red-blue",
                    "-alpha", "off", "-depth", "8",
                    ("PNG24:" if suffix == "png" else "TIFF:") + str(self.source)
                ], check=True)
                before = snapshot(self.source)
                approved, request, target = self.plan("jpeg")
                self.assertIn("lossy encoding at quality 90", str(approved))
                result = encoding.execute_reviewed_image_batch(
                    approved, expected_request=request)
                self.assertTrue(result[0]["ok"], result)
                facts = subprocess.run([
                    "magick", "identify", "+ping", "-format", "%m|%C|%z|%wx%h", "-"
                ], input=protected_bytes(target), capture_output=True,
                    check=True).stdout.decode()
                self.assertEqual(facts, "TIFF|JPEG|8|128x96")
                self.assertEqual(snapshot(self.source), before)
                target.unlink()
                target.parent.rmdir()

    def test_jpeg_tiff_blocks_alpha_high_depth_and_multiple_pages(self):
        for name, args in (
            ("alpha.png", ["-alpha", "set", "-channel", "A", "-evaluate", "set", "50%", "+channel", "-depth", "8"]),
            ("high.png", ["-alpha", "off", "-depth", "16"]),
        ):
            source = self.root / name
            subprocess.run([
                "magick", "-size", "32x32",
                "gradient:#123456789abcdef0-#fedcba9876543210",
                *args, str(source)
            ], check=True)
            before = snapshot(source)
            config = {"format": "tiff", "tiff_compression": "jpeg"}
            plan = preview.build_plan(
                "convert", "create", [str(source)], config,
                [str(source.with_suffix(".tiff"))])
            self.assertNotEqual(plan["entries"][0]["status"], "change", plan)
            self.assertIn("opaque 8-bit", str(plan))
            self.assertEqual(snapshot(source), before)

        with self.assertRaisesRegex(ValueError, "one opaque 8-bit"):
            preview.conversion_rules(
                "TIFF", 2, False, False,
                {"format": "tiff", "tiff_compression": "jpeg"}, "tiff")

    def test_changed_approval_rejected(self):
        approved, request, target = self.plan('lzw')
        approved['config']['tiff_compression'] = 'zip'
        with self.assertRaisesRegex(ValueError, 'Approved TIFF compression'):
            encoding.verify_image_approval_against_request(approved, request)
        self.assertFalse(target.exists())

    def test_wrong_native_compression_not_published(self):
        before = snapshot(self.source)
        approved, request, target = self.plan('lzw')
        real = encoding.encode_staged_conversion

        def wrong_encoder(*args, **kwargs):
            kwargs['jpeg_flags'] = ['-compress', 'None']
            return real(*args, **kwargs)

        with patch.object(encoding, 'encode_staged_conversion', side_effect=wrong_encoder):
            results = encoding.execute_reviewed_image_batch(approved, expected_request=request)
        self.assertFalse(results[0]['ok'], results)
        self.assertIn('compression differs', str(results[0]))
        self.assertFalse(target.exists())
        self.assertEqual(snapshot(self.source), before)

    def test_zstd_lzma_rle_lossless_and_multipage(self):
        from kim_process import source_token
        from kim_tiff_verify import recompression_pages

        for unsupported in ('bzip', 'jpeg2000', 'webp', 'group4'):
            with self.subTest(unsupported=unsupported), self.assertRaises(ValueError):
                encoding.tiff_options(unsupported)

        for mode, flag, label in [
            ('zstd', 'Zstd', 'Zstd'),
            ('lzma', 'LZMA', 'LZMA'),
            ('rle', 'RLE', 'RLE (PackBits)'),
        ]:
            with self.subTest(mode=mode):
                self.assertEqual(encoding.tiff_options(mode), ['-compress', flag])
                req = kim_convert.parse_convert_args([
                    '--format', 'tiff', '--tiff-compression', mode, '--', str(self.source),
                ])
                self.assertEqual(kim_convert._build_convert_config('tiff', req)['tiff_compression'], mode)

        # Cross-format 16-bit RGBA conversion preserves exact samples.
        original_pixels = pixels(self.source)
        before = snapshot(self.source)
        for mode, flag, label in [
            ('zstd', 'Zstd', 'Zstd'),
            ('lzma', 'LZMA', 'LZMA'),
            ('rle', 'RLE', 'RLE (PackBits)'),
        ]:
            with self.subTest(rgba16_mode=mode):
                approved, request, target = self.plan(mode)
                request['reviewed_targets'] = {str(self.source): str(target)}
                self.assertIn('(' + label + ')', approved['entries'][0]['rows'][0][3])
                results = encoding.execute_reviewed_image_batch(approved, expected_request=request)
                self.assertTrue(results[0]['ok'], results)
                facts = subprocess.run(
                    ['magick', 'identify', '+ping', '-format', '%m|%C|%z|%A', '-'],
                    input=protected_bytes(target), capture_output=True, check=True,
                ).stdout.decode()
                self.assertEqual(facts, f'TIFF|{flag}|16|Blend')
                self.assertEqual(pixels(target), original_pixels)
                self.assertEqual(snapshot(self.source), before)
                target.unlink()
                target.parent.rmdir()

        # Multipage lossless recompression (8-bit RGB + 16-bit RGBA with sRGB ICC).
        source = self.tiff_source(2)
        before = snapshot(source)
        identity = source_token(source.lstat())
        expected = recompression_pages(source, identity)
        expected_signatures = encoding.tiff_page_signatures(source, identity, expected)
        for mode in ('zstd', 'lzma', 'rle'):
            with self.subTest(multipage_mode=mode):
                approved, request, target = self.plan(mode)
                request['reviewed_targets'] = {str(source): str(target)}
                self.assertEqual(
                    encoding.classify_conversion_entry(approved['entries'][0], approved['config']),
                    'tiff_recompression',
                )
                results = encoding.execute_reviewed_image_batch(approved, expected_request=request)
                self.assertTrue(results[0]['ok'], results)
                observed = recompression_pages(target, source_token(target.lstat()))
                self.assertEqual(observed, expected)
                self.assertEqual(
                    encoding.tiff_page_signatures(
                        target, source_token(target.lstat()), observed, mode=mode,
                    ),
                    expected_signatures,
                )
                self.assertEqual(snapshot(source), before)
                target.unlink()
                target.parent.rmdir()


if __name__ == '__main__':
    unittest.main()
