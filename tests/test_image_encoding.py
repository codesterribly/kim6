"""Contracts for ImageMagick capability interpretation and encoder flags."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/bin'))

from kim_image_encoding import FormatRegistry


class IdentifyAdapterTests(unittest.TestCase):
    def test_scripted_logical_identify_format_list_takes_precedence(self):
        from support import Workspace

        workspace = Workspace()
        self.addCleanup(workspace.close)
        workspace.respond('identify', stdout='injected format failure\n', status=37)

        result = subprocess.run(
            [str(workspace.bin / 'magick'), 'identify', '-list', 'format'],
            env=workspace.env, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 37)
        self.assertEqual(result.stdout, 'injected format failure\n')

    def test_routed_logical_identify_format_list_overrides_default(self):
        from support import Workspace

        workspace = Workspace()
        self.addCleanup(workspace.close)
        workspace.respond('identify', stdout='default response\n', status=37)
        workspace.respond_to('identify', '-list',
                             {'stdout': 'routed response\n', 'status': 38})

        result = subprocess.run(
            [str(workspace.bin / 'magick'), 'identify', '-list', 'format'],
            env=workspace.env, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 38)
        self.assertEqual(result.stdout, 'routed response\n')

    @unittest.skipUnless(shutil.which('magick'), 'ImageMagick 7 is required')
    def test_unconfigured_logical_identify_uses_real_format_list(self):
        from support import Workspace

        workspace = Workspace()
        self.addCleanup(workspace.close)
        result = subprocess.run(
            [str(workspace.bin / 'magick'), 'identify', '-list', 'format'],
            env=workspace.env, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('JPEG', result.stdout)


class RegistryTests(unittest.TestCase):
    def test_layouts_coder_markers_read_write_and_malformed_rows(self):
        registry = FormatRegistry.parse(
            ' JXL* JXL rw+ JPEG XL\n'
            '             JXL may contain multiple frames.\n'
            ' JXL rw+ same permissions in the other layout\n'
            ' WEBP r-- WebP\n'
            ' AVIF -w+ AV1\n'
            ' PNG PNG --+ unavailable\n'
            ' HEIC HEIC bogus Ignore this\n'
            ' BMP BMP rww Invalid mode\n'
            ' JPEG JPEG r-- conflicting rows\n'
            ' JPEG JPEG rw- conflicting rows\n'
            ' JPEG rw- matching the second row\n'
            ' JPEG* JPEG r-- matching the first row\n'
        )
        self.assertTrue(registry.supports('jxl', 'read'))
        self.assertTrue(registry.supports('JXL', 'write'))
        self.assertTrue(registry.supports('WEBP', 'read'))
        self.assertFalse(registry.supports('WEBP', 'write'))
        self.assertTrue(registry.supports('AVIF', 'write'))
        self.assertFalse(registry.supports('AVIF', 'read'))
        for coder in ('PNG', 'HEIC', 'BMP', 'JPEG', 'MISSING'):
            with self.subTest(coder=coder):
                self.assertFalse(registry.supports(coder, 'read'))
                self.assertFalse(registry.supports(coder, 'write'))
        self.assertFalse(registry.supports('JXL', 'decode'))


class FormatClassificationTests(unittest.TestCase):
    def test_canonical_encoded_format_families(self):
        from kim_image_encoding import format_class, output_coder

        names = {
            'jFiF': 'JPEG', 'tj': 'TJ', 'tiff64': 'TIFF', 'apng': 'PNG',
            'png32': 'PNG', 'png7fixture': 'PNG', 'pngx': 'PNGX',
            'dib': 'BMP', 'gif87': 'GIF', 'jpc': 'JP2', 'heif': 'HEIC', '': '',
        }
        self.assertEqual(
            [format_class(name) for name in names],
            list(names.values()),
        )
        self.assertEqual(output_coder('jpc'), 'JPC')
        self.assertEqual(output_coder('jfif'), 'JPEG')
        self.assertEqual(output_coder('heif'), 'HEIC')


class EncodingOptionsTests(unittest.TestCase):
    def test_jpeg_flags_preserve_caller_selected_defaults(self):
        from kim_image_encoding import jpeg_options

        self.assertEqual(jpeg_options(), [])
        self.assertEqual(jpeg_options('Plane', quality=85, optimize=True), [
            '-interlace', 'Plane', '-quality', '85', '-define', 'jpeg:optimize-coding=true',
        ])
        self.assertEqual(jpeg_options('None', depth=8), ['-depth', '8', '-interlace', 'None'])

    def test_equivalent_png_and_jp2_definitions(self):
        from kim_image_encoding import encoder_definition

        self.assertEqual(encoder_definition('png-compression', 9), ['-define', 'png:compression-level=9'])
        self.assertEqual(encoder_definition('jp2-lossless'), ['-define', 'jp2:rate=1'])


class EncodingDataTests(unittest.TestCase):
    def test_python_and_dispatcher_reject_unusable_encoding_data(self):
        runtime = Path(__file__).resolve().parents[1] / 'src/bin'
        name = 'kim_image_encoding.tsv'
        original = (runtime / name).read_text(encoding='ascii')
        unusable = {
            'missing': (None, 'cannot read'),
            'not a file': (None, 'regular file'),
            'empty': ('', 'missing required entry'),
            'missing alias': (original.replace('alias\tJPE\tJPEG\n', ''), 'alias/JPE'),
            'missing fallback': (original.rsplit('web-profile', 1)[0], 'web-profile/micro'),
            'malformed': (original.replace('alias\tJPE\tJPEG', 'alias\tJPE'), 'line 3'),
            'blank value': (original.replace('alias\tJPE\tJPEG', 'alias\tJPE\t '), 'line 3'),
            'duplicate': (original + 'alias\tJPE\tJPEG\n', 'duplicate entry'),
            'invalid encoding': ('José', 'cannot read'),
        }
        if os.geteuid() != 0:
            unusable['permission denied'] = (original, 'cannot read')
        commands = (
            [sys.executable, '-B', '-c', 'from kim_image_encoding import format_class; format_class("JPE")'],
            [sys.executable, '-B', 'kim_image_encoding.py', 'encoding-data'],
        )
        for label, (contents, message) in unusable.items():
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                target = Path(directory)
                for leaf in ('kim_all', 'kim_image_encoding.py', 'kim_settings_file.py'):
                    shutil.copy2(runtime / leaf, target / leaf)
                if label == 'not a file':
                    (target / name).mkdir()
                elif contents is not None:
                    (target / name).write_text(contents, encoding='utf-8')
                    if label == 'permission denied':
                        (target / name).chmod(0)
                env = {**os.environ, 'DISPLAY': '', 'WAYLAND_DISPLAY': '', 'PYTHONPATH': directory}
                for command in commands:
                    with self.subTest(command=command[0]):
                        result = subprocess.run(command, cwd=directory, env=env, text=True,
                                                capture_output=True, timeout=5)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(name, result.stderr)
                        self.assertIn(message, result.stderr)


class ProfileLookupTests(unittest.TestCase):
    def test_python_shared_candidates_keep_order_and_scope(self):
        from unittest.mock import patch

        from kim_image_encoding import find_srgb_profile

        paths = [
            '/usr/share/color/icc/sRGB.icc',
            '/usr/share/color/icc/ghostscript/srgb.icc',
            '/usr/share/color/icc/colord/sRGB.icc',
        ]
        visited = []

        def is_file(path):
            visited.append(str(path))
            return str(path) == paths[-1]

        with patch.object(Path, 'is_file', is_file):
            self.assertEqual(find_srgb_profile(), paths[-1])
        self.assertEqual(visited, paths)


class ConsumerIntegrationTests(unittest.TestCase):
    def test_convert_settings_and_review_agree_on_encoder_permissions(self):
        from subprocess import CompletedProcess
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from kim_action_dialog import ActionDialog
        from kim_preview import conversion_plan

        items = [Mock() for _ in range(3)]
        combo = Mock()
        combo.count.return_value = len(items)
        combo.itemData.side_effect = ('jpeg', 'jxl', 'png').__getitem__
        combo.model.return_value.item.side_effect = items.__getitem__
        settings = SimpleNamespace(fields={'format': combo}, apply=Mock(), message=Mock())
        listing = 'JPEG* rw- JPEG\nJXL* JXL r-- JPEG XL\nPNG PNG bad invalid entry\n'
        import kim_image_encoding as encoding
        import kim_process as process
        process._MAGICK_FORMAT_CACHE.clear()
        self.addCleanup(process._MAGICK_FORMAT_CACHE.clear)
        fake_backend = ('/test/magick', '/test/magick', 1, 1, 100, 1, 1, ())
        with patch.object(encoding, 'magick_backend_identity', return_value=fake_backend), \
                patch.object(encoding, 'reference_jxl_available', return_value=False), \
                patch.object(process, 'run_process', return_value=CompletedProcess([], 0, listing, '')) as probe:
            self.assertTrue(ActionDialog.configure_convert_formats(settings))
        self.assertEqual(probe.call_args.args[0], ['/test/magick', '-list', 'format'])
        self.assertEqual(probe.call_args.kwargs['timeout'], 12)
        combo.setCurrentIndex.assert_called_once_with(0)
        items[0].setEnabled.assert_not_called()
        for item in items[1:]:
            item.setEnabled.assert_called_once_with(False)
        # Encoder rejection precedes any attempt to open the selected source.
        entry = {'source': '/test/missing-source.ppm'}
        with self.assertRaises(FileNotFoundError):
            conversion_plan(entry, {'format': 'jpeg'}, listing)
        for fmt in ('jxl', 'png'):
            with patch('kim_image_encoding.reference_jxl_available', return_value=False), \
                    self.assertRaisesRegex(ValueError, 'Requested encoder is unavailable'):
                conversion_plan(entry, {'format': fmt}, listing)

    def test_optional_encoder_registry_probe_is_once_per_reviewed_batch(self):
        import subprocess
        from unittest.mock import patch
        import kim_convert
        import kim_image_encoding as encoding
        import kim_preview as preview

        with tempfile.TemporaryDirectory() as folder:
            sources = [Path(folder) / name for name in ('first.png', 'second.png')]
            for source in sources:
                subprocess.run(['magick', '-size', '32x32', 'xc:red', str(source)], check=True)
            files = list(map(str, sources))
            args = ['--format', 'jp2', '--jp2-mode', 'lossless', '--', *files]
            config = kim_convert._build_convert_config('jp2', kim_convert.parse_convert_args(args))
            seeds = [str(source.with_suffix('.jp2')) for source in sources]
            import kim_process as process
            process._MAGICK_FORMAT_CACHE.clear()
            self.addCleanup(process._MAGICK_FORMAT_CACHE.clear)
            with patch.object(process, 'run_process', wraps=process.run_process) as probe:
                plan = preview.build_plan('convert', 'create', files, config, seeds)
            self.assertEqual(sum(len(call.args[0]) == 3 and call.args[0][1:] == ['-list', 'format']
                                 for call in probe.call_args_list), 1)
            approved = preview.convert_approval_plan(plan)
            expected = dict(operation='convert', policy='create', sources=files,
                            config=config, destination='')

            def invalid(source, destination, **options):
                destination.write_bytes(source.read_bytes())

            with patch.object(encoding, 'encode_staged_conversion', side_effect=invalid) as encode:
                result = encoding.execute_reviewed_image_batch(approved, expected_request=expected)
            self.assertEqual([row['ok'] for row in result], [False, False], result)
            self.assertEqual(encode.call_count, 2)
            for call in encode.call_args_list:
                self.assertIn('jp2:rate=1', call.kwargs['jpeg_flags'])
            for target in seeds:
                self.assertFalse(Path(target).exists())
