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
        import tempfile
        directory = type(directory)(tempfile.mkdtemp(
            prefix=f"{directory.name}-",
            dir=directory.parent,
        ))
        target = directory / 'input.tiff'
        req = kim_convert.parse_convert_args([
            '--format', 'tiff', '--tiff-compression', mode, '--output-dir',
            str(directory), '--', str(self.source)])
        config = kim_convert._build_convert_config('tiff', req)
        plan = preview.build_plan('convert', 'create', [str(self.source)],
                                  config, [str(target)])
        self.assertEqual(plan['entries'][0]['status'], 'change', plan)
        approved = preview.convert_approval_plan(plan)
        from kim_destination import logical_absolute

        request = dict(
            operation='convert',
            policy='create',
            sources=[str(self.source)],
            config=copy.deepcopy(config),
            destination=str(directory),
            reviewed_targets={
                logical_absolute(str(self.source)): str(target),
            },
        )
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


        for mode in ("lzw", "zip"):
            for predictor in ("1", "2"):
                with self.subTest(mode=mode, predictor=predictor):
                    steps = [
                        {
                            "op": "image.convert",
                            "format": "tiff",
                            "quality": 81,
                            "tiff_compression": mode,
                            "tiff_predictor": predictor,
                        },
                        {
                            "op": "file.rename_output",
                            "pattern": (
                                "{stem}_" + mode + "_predictor_" + predictor
                            ),
                        },
                    ]

                    result = core.execute(recipe(steps), [source])[0]
                    self.assertTrue(result["ok"], result)

                    output = Path(result["output"])

                    encoding.verify_tiff_compression(output, mode)
                    encoding.verify_tiff_predictor(output, predictor)

                    self.assertEqual(
                        encoding.read_tiff_predictor_tag(output),
                        int(predictor),
                    )

                    expected = subprocess.run(
                        ["magick", "-", "-depth", "8", "RGB:-"],
                        input=protected_bytes(source),
                        capture_output=True,
                        check=True,
                    ).stdout

                    actual = subprocess.run(
                        ["magick", "-", "-depth", "8", "RGB:-"],
                        input=protected_bytes(output),
                        capture_output=True,
                        check=True,
                    ).stdout

                    self.assertEqual(actual, expected)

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

    def test_native_32bit_tiff_reviewed_publication(self):
        import shutil
        import struct

        if not shutil.which("vips"):
            self.skipTest("Optional libvips unavailable")

        representations = (
            ("uint", "I", [0, 1, 65537, 4294967295], 1),
            ("int", "i", [-2147483648, -1, 0, 2147483647], 2),
            ("float", "f", [-0.5, 0, 0.1, 0.25, 0.5, 1, 2.5, 1000], 3),
        )

        profile = Path("/usr/share/color/icc/ghostscript/sgray.icc")
        self.assertTrue(profile.is_file(), "Grayscale ICC fixture unavailable")

        def run(*args):
            return subprocess.run(
                list(map(str, args)), capture_output=True, check=True
            ).stdout

        for kind, code, values, sample_format in representations:
            expected = struct.pack("=" + code * len(values), *values)
            raw = self.root / (kind + ".raw")
            native = self.root / (kind + ".v")
            self.source = self.root / (kind + ".tiff")
            raw.write_bytes(expected)

            run(
                "vips", "rawload", raw, native,
                len(values), 1, 1, "--format", kind,
            )
            run(
                "vips", "tiffsave", native, self.source,
                "--compression", "none", "--profile", profile,
            )

            before = snapshot(self.source)

            for mode, compression in (("none", 1), ("lzw", 5), ("zip", 8)):
                with self.subTest(kind=kind, mode=mode):
                    approved, request, target = self.plan(mode)

                    results = encoding.execute_reviewed_image_batch(
                        approved, expected_request=request,
                    )
                    self.assertTrue(results[0]["ok"], results)

                    decoded = self.root / (kind + "-" + mode + ".raw")
                    run("vips", "rawsave", target, decoded)
                    self.assertEqual(decoded.read_bytes(), expected)

                    observed = run(
                        "exiftool", "-s3", "-n",
                        "-BitsPerSample", "-SampleFormat",
                        "-Compression", "-Orientation",
                        "-PhotometricInterpretation", target,
                    ).decode().splitlines()

                    self.assertEqual(
                        observed,
                        ["32", str(sample_format), str(compression), "1", "1"],
                    )
                    self.assertEqual(
                        run("exiftool", "-b", "-ICC_Profile", target),
                        profile.read_bytes(),
                    )
                    self.assertEqual(snapshot(self.source), before)

                    target.unlink()
                    target.parent.rmdir()

            for config in (
                {"format": "tiff", "tiff_compression": "zstd"},
                {"format": "tiff", "tiff_compression": "lzma"},
                {"format": "tiff", "tiff_compression": "lzw",
                 "tiff_predictor": "2"},
            ):
                with self.subTest(kind=kind, rejected=config):
                    target = self.root / "unsupported.tiff"
                    plan = preview.build_plan(
                        "convert", "create", [str(self.source)],
                        config, [str(target)],
                    )
                    self.assertNotEqual(plan["entries"][0]["status"], "change", plan)
                    self.assertFalse(target.exists())
                    self.assertEqual(snapshot(self.source), before)

    def test_unqualified_tiff_precision_blocked(self):
        self.source = self.root / 'float64.tiff'
        subprocess.run(['magick', '-size', '19x13', 'gradient:red-blue', '-depth', '64',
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

        for unsupported in ('bzip', 'jpeg2000', 'webp'):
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

    def test_group4_bilevel_qualification_and_rejection(self):
        from kim_process import source_token
        import shutil
        # CLI and option contract.
        req = kim_convert.parse_convert_args([
            '--format', 'tiff', '--tiff-compression', 'group4', '--', str(self.source),
        ])
        self.assertEqual(kim_convert._build_convert_config('tiff', req)['tiff_compression'], 'group4')
        self.assertEqual(encoding.tiff_options('group4'), ['-compress', 'Group4'])
        self.assertNotIn('-threshold', encoding.tiff_options('group4'))
        with self.assertRaises(ValueError):
            encoding.conversion_tiff_mode({'format': 'png', 'tiff_compression': 'group4'})
        with self.assertRaises(ValueError):
            encoding.tiff_recompression_requested(
                {'format': 'tiff', 'tiff_compression': 'group4'}, 'TIFF', 2, False
            )
        with self.assertRaises(ValueError):
            encoding.tiff_recompression_requested(
                {'format': 'tiff', 'tiff_compression': 'group4'}, 'BMP', 1, False
            )

        with tempfile.TemporaryDirectory(prefix='kimng-group4-') as td:
            root = Path(td)
            bi_tif = root / 'bilevel.tif'
            subprocess.run([
                'magick', '-size', '64x48', 'xc:white',
                '-fill', 'black', '-draw', 'rectangle 8,8 32,32',
                '-colorspace', 'Gray', '-threshold', '50%', '-type', 'Bilevel',
                '-depth', '1', '-compress', 'None', str(bi_tif),
            ], check=True)
            bi_png = root / 'bilevel.png'
            subprocess.run([
                'magick', str(bi_tif), '-depth', '1', '-define', 'png:bit-depth=1', str(bi_png),
            ], check=True)

            # Qualified 1-bit bilevel TIFF and PNG encode losslessly as CCITT Group4.
            for src in (bi_tif, bi_png):
                with self.subTest(source=src.name):
                    before = snapshot(src)
                    src_id = source_token(src.lstat())
                    encoding.qualify_tiff_group4(src, src_id)
                    out_dir = root / ('out_' + src.name.replace('.', '_'))
                    out_dir.mkdir()
                    target = out_dir / (src.stem + '.tif')
                    encoding.encode_verified_conversion(
                        src, target, coder='TIFF',
                        expected_identity=src_id,
                        expected_dimensions=(64, 48),
                        tiff_compression='group4',
                    )
                    encoding.verify_tiff_compression(target, 'group4')
                    src_sig = subprocess.run(
                        ['magick', 'identify', '-format', '%#\\n', '-'],
                        input=protected_bytes(src), capture_output=True, check=True,
                    ).stdout.decode().strip()
                    out_sig = subprocess.run(
                        ['magick', 'identify', '-format', '%#\\n', '-'],
                        input=protected_bytes(target), capture_output=True, check=True,
                    ).stdout.decode().strip()
                    self.assertEqual(out_sig, src_sig)
                    if shutil.which('tiffinfo'):
                        tinfo = subprocess.check_output(['tiffinfo', str(target)], text=True)
                        self.assertIn('Compression Scheme: CCITT Group 4', tinfo)
                        self.assertIn('Bits/Sample: 1', tinfo)
                        self.assertIn('Samples/Pixel: 1', tinfo)
                    self.assertEqual(snapshot(src), before)

            # Incompatible sources must be rejected without silent thresholding.
            gray8 = root / 'gray8.tif'
            subprocess.run([
                'magick', '-size', '32x24', 'gradient:black-white',
                '-colorspace', 'Gray', '-depth', '8', str(gray8),
            ], check=True)
            bi_alpha = root / 'bilevel_alpha.png'
            subprocess.run([
                'magick', str(bi_tif), '-alpha', 'set', '-channel', 'A',
                '-evaluate', 'set', '50%', '+channel', str(bi_alpha),
            ], check=True)
            bi_bmp = root / 'bilevel.bmp'
            subprocess.run([
                'magick', str(bi_tif), '-depth', '1', '-type', 'Bilevel', str(bi_bmp),
            ], check=True)
            for bad in (self.source, gray8, bi_alpha, bi_bmp):
                with self.subTest(rejected=bad.name):
                    with self.assertRaises(ValueError):
                        encoding.qualify_tiff_group4(bad, source_token(bad.lstat()))

    def test_tiff_predictor_qualification_and_rejection(self):
        # Only proven predictor combinations are exposed.
        self.assertEqual(
            [value for _, value in encoding.TIFF_PREDICTOR_CHOICES],
            ['auto', '1', '2'],
        )
        for comp in ('lzw', 'zip'):
            for pred in ('1', '2'):
                self.assertEqual(
                    encoding.tiff_predictor_options(comp, pred),
                    ['-define', f'tiff:predictor={pred}'],
                )
        for bad_comp in ('auto', 'none', 'zstd', 'lzma', 'rle', 'jpeg', 'group4'):
            with self.subTest(rejected_comp=bad_comp), self.assertRaises(ValueError):
                encoding.tiff_predictor_options(bad_comp, '2')
        with self.assertRaises(ValueError):
            encoding.tiff_predictor_options('lzw', '3')
        with self.assertRaises(ValueError):
            encoding.conversion_tiff_predictor(
                {'format': 'tiff', 'tiff_compression': 'zstd', 'tiff_predictor': '2'}
            )

        import shutil

        with tempfile.TemporaryDirectory(prefix='kimng-pred-') as td:
            root = Path(td)
            rgb8 = root / 'rgb8.tif'
            subprocess.run([
                'magick', '-size', '48x32', 'gradient:#224466-#ccddee',
                '-depth', '8', '-compress', 'None', str(rgb8),
            ], check=True)
            before = snapshot(rgb8)
            src_sig = subprocess.run(
                ['magick', 'identify', '-format', '%#\\n', '-'],
                input=protected_bytes(rgb8), capture_output=True, check=True,
            ).stdout.decode().strip()

            for comp, flag in (('lzw', 'LZW'), ('zip', 'Zip')):
                for pred, label in (('1', 'none 1 (0x1)'), ('2', 'horizontal differencing 2 (0x2)')):
                    with self.subTest(comp=comp, pred=pred):
                        out = root / f'out_{comp}_p{pred}.tif'
                        subprocess.run([
                            'magick', '-', '-compress', flag,
                            *encoding.tiff_predictor_options(comp, pred),
                            str(out),
                        ], input=protected_bytes(rgb8), check=True)
                        encoding.verify_tiff_predictor(out, pred)
                        self.assertEqual(encoding.read_tiff_predictor_tag(out), int(pred))
                        out_sig = subprocess.run(
                            ['magick', 'identify', '-format', '%#\\n', '-'],
                            input=protected_bytes(out), capture_output=True, check=True,
                        ).stdout.decode().strip()
                        self.assertEqual(out_sig, src_sig)
                        if shutil.which('tiffinfo'):
                            tinfo = subprocess.check_output(['tiffinfo', str(out)], text=True)
                            self.assertIn(f'Predictor: {label}', tinfo)
                        # Wrong expected predictor must fail closed.
                        other = '1' if pred == '2' else '2'
                        with self.assertRaises(ValueError):
                            encoding.verify_tiff_predictor(out, other)

            self.assertEqual(snapshot(rgb8), before)

    def test_recipe_tiff_strip_metadata_retain_icc(self):
        import kim_recipe_core as core
        from test_recipes import recipe
        import json
        import kim_recipe_image as image

        source = self.root / "profiled-source.jpg"
        profile = image.srgb_profile()

        subprocess.run([
            "magick", "-size", "37x29", "gradient:red-blue",
            "-depth", "8", "-profile", str(profile), str(source),
        ], check=True)

        subprocess.run([
            "exiftool", "-overwrite_original",
            "-Artist=Remove this artist",
            "-Copyright=Remove this copyright",
            "-ImageDescription=Remove this description",
            "-DateTimeOriginal=2025:07:12 16:22:47",
            "-XMP-dc:Description=Remove this XMP",
            "-IPTC:Caption-Abstract=Remove this IPTC",
            "-GPSLatitude=42.5", "-GPSLatitudeRef=N",
            "-GPSLongitude=71.5", "-GPSLongitudeRef=W",
            str(source),
        ], check=True, capture_output=True)

        before = snapshot(source)
        original = protected_bytes(source)

        def pixels(payload):
            return subprocess.run([
                "magick", "-", "-depth", "8", "RGB:-",
            ], input=payload, capture_output=True, check=True).stdout

        def icc(payload):
            return subprocess.run([
                "exiftool", "-b", "-ICC_Profile", "-",
            ], input=payload, capture_output=True, check=True).stdout

        expected_pixels = pixels(original)
        expected_icc = icc(original)
        self.assertTrue(expected_icc)

        configurations = [
            ("none", "auto"),
            ("lzw", "auto"),
            ("lzw", "1"),
            ("lzw", "2"),
            ("zip", "auto"),
            ("zip", "1"),
            ("zip", "2"),
            ("zstd", "auto"),
            ("lzma", "auto"),
            ("rle", "auto"),
        ]

        for mode, predictor in configurations:
            with self.subTest(mode=mode, predictor=predictor):
                steps = [
                    {
                        "op": "image.convert",
                        "format": "tiff",
                        "quality": 81,
                        "tiff_compression": mode,
                        "tiff_predictor": predictor,
                    },
                    {
                        "op": "metadata.strip_all",
                        "retain_icc": True,
                    },
                    {
                        "op": "file.rename_output",
                        "pattern": "{stem}_clean_" + mode + "_" + predictor,
                    },
                ]

                result = core.execute(recipe(steps), [source])[0]
                self.assertTrue(result["ok"], result)

                output = Path(result["output"])
                payload = protected_bytes(output)

                self.assertEqual(pixels(payload), expected_pixels)
                self.assertEqual(icc(payload), expected_icc)

                encoding.verify_tiff_compression(output, mode)
                encoding.verify_tiff_predictor(output, predictor)

                remaining = image.remaining_stripped_metadata(
                    output,
                    {"format": "tiff", "retain_icc": True},
                )
                self.assertEqual(remaining, [])

                # Independently verify removal of the deliberately
                # embedded descriptive, capture and location metadata.
                fields = json.loads(subprocess.run([
                    "exiftool", "-json", "-G1", "-a",
                    "-Artist", "-Copyright", "-ImageDescription",
                    "-DateTimeOriginal", "-GPS:all",
                    "-XMP:all", "-IPTC:all", "-",
                ], input=payload, capture_output=True,
                   check=True).stdout)[0]

                self.assertEqual(set(fields), {"SourceFile"})
                self.assertEqual(snapshot(source), before)


if __name__ == '__main__':
    unittest.main()


def test_tiff_predictor_malformed_directories(tmp_path):
    import struct
    import pytest
    from kim_image_encoding import read_tiff_predictor_tag

    fixtures = {
        "short-header": b"II",
        "invalid-classic-offset": (
            b"II" + struct.pack("<HI", 42, 0)
        ),
        "truncated-classic-directory": (
            b"II" + struct.pack("<HIH", 42, 8, 100)
        ),
        "invalid-bigtiff-header": (
            b"II" + struct.pack("<HHHQ", 43, 4, 0, 16)
        ),
        "oversized-bigtiff-directory": (
            b"II" + struct.pack("<HHHQQ", 43, 8, 0, 16, 2**63)
        ),
        "truncated-bigtiff-directory": (
            b"II" + struct.pack("<HHHQQ", 43, 8, 0, 16, 2)
        ),
        "duplicate-predictor": (
            b"II"
            + struct.pack("<HIH", 42, 8, 2)
            + struct.pack("<HHIHH", 317, 3, 1, 1, 0)
            + struct.pack("<HHIHH", 317, 3, 1, 2, 0)
            + struct.pack("<I", 0)
        ),
    }

    for name, payload in fixtures.items():
        path = tmp_path / (name + ".tiff")
        path.write_bytes(payload)
        before = path.stat()

        with pytest.raises(ValueError):
            read_tiff_predictor_tag(path)

        after = path.stat()
        assert (
            before.st_size,
            before.st_atime_ns,
            before.st_mtime_ns,
            before.st_ctime_ns,
        ) == (
            after.st_size,
            after.st_atime_ns,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ), name


def test_tiff_predictor_valid_directory_variants(tmp_path):
    import struct
    from kim_image_encoding import read_tiff_predictor_tag

    for endian, marker in (("<", b"II"), (">", b"MM")):
        classic = (
            marker
            + struct.pack(endian + "HIH", 42, 8, 1)
            + struct.pack(endian + "HHIHH", 317, 3, 1, 2, 0)
            + struct.pack(endian + "I", 0)
        )

        big = (
            marker
            + struct.pack(endian + "HHHQQ", 43, 8, 0, 16, 1)
            + struct.pack(endian + "HHQH", 317, 3, 1, 2)
            + bytes(6)
            + struct.pack(endian + "Q", 0)
        )

        for name, payload in (("classic", classic), ("big", big)):
            path = tmp_path / (
                marker.decode("ascii") + "-" + name + ".tiff"
            )
            path.write_bytes(payload)
            assert read_tiff_predictor_tag(path) == 2
