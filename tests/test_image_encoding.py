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
    def test_dispatcher_and_planner_use_the_same_encoded_format_families(self):
        from kim_image_encoding import format_class, output_coder

        names = {
            'jFiF': 'JPEG', 'tj': 'TJ', 'tiff64': 'TIFF', 'apng': 'PNG',
            'png32': 'PNG', 'png7fixture': 'PNG', 'pngx': 'PNGX',
            'dib': 'BMP', 'gif87': 'GIF', 'jpc': 'JP2', 'heif': 'HEIC', '': '',
        }
        root = Path(__file__).resolve().parents[1]
        dispatcher = (root / 'src/bin/kim_all').read_text()
        start = dispatcher.index('load_image_encoding_data() {')
        end = dispatcher.index('image_format_extension() {', start)
        command = (dispatcher[start:end] + '\nDISPATCHER_DIR="$1"; shift\n'
                   'load_image_encoding_data\nfor format in "$@"; do image_format_class "$format"; done')
        kinds = subprocess.run(['bash', '-eu', '-c', command, 'bash', root / 'src/bin', *names],
                               text=True, capture_output=True, check=True).stdout.splitlines()
        self.assertEqual(kinds, list(names.values()))
        self.assertEqual([format_class(name) for name in names], kinds)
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
                for leaf in ('kim_all', 'kim_image_encoding.py'):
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
        with patch('shutil.which', return_value='/test/identify'), patch(
                'subprocess.run', return_value=CompletedProcess([], 0, listing, '')) as probe:
            self.assertTrue(ActionDialog.configure_convert_formats(settings))
        self.assertEqual(probe.call_args.args[0], ['/test/identify', '-list', 'format'])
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
            with self.assertRaisesRegex(ValueError, 'Requested encoder is unavailable'):
                conversion_plan(entry, {'format': fmt}, listing)

    def test_optional_encoder_registry_probe_is_once_per_dispatcher_batch(self):
        import base64
        from support import Workspace

        work = Workspace()
        self.addCleanup(work.close)
        work.env['KIM_POLICY'] = 'create'
        first = work.ppm('input/first.ppm')
        second = work.ppm('input/second.ppm')
        bogus_output = base64.b64encode(first.read_bytes()).decode('ascii')
        work.sequence('magick', [
            {'stdout': 'JP2* JP2 rw+ JPEG 2000\n'},
            {'output_base64': bogus_output},
            {'output_base64': bogus_output},
        ])
        result = work.python_action('kim_convert.py', '--format', 'jp2', '--jp2-mode', 'lossless',
                                    '--', first, second)
        magick = [call['argv'] for call in result.calls if call['tool'] == 'magick']
        self.assertEqual(magick.count(['-list', 'format']), 1)
        self.assertEqual(sum('jp2:rate=1' in argv for argv in magick), 2)
        self.assertFalse(first.with_suffix('.jp2').exists())
        self.assertFalse(second.with_suffix('.jp2').exists())
