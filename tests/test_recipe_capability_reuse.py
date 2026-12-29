"""Recipe capability observations stay scoped and serve both permissions."""
import subprocess
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/bin'))

import kim_image_encoding as encoding
import kim_process as process
import kim_recipe_image as image
from kim_process import ProcessCancelled, inspection_context
from kim_recipe_core import RecipeError


def _ok_result(stdout):
    return subprocess.CompletedProcess(['magick', '-list', 'format'], 0, stdout, '')


class RecipeCapabilityReuseTests(unittest.TestCase):
    def setUp(self):
        # ImageMagick capability tests must not depend on optional
        # native JPEG XL utilities installed on the test host.
        native_jxl = patch.object(
            encoding, 'reference_jxl_available', return_value=False
        )
        self.native_jxl = native_jxl.start()
        self.addCleanup(native_jxl.stop)
        image._input_name_filters.cache_clear()

    def tearDown(self):
        image._input_name_filters.cache_clear()

    def test_one_scope_probe_serves_writer_and_reader_views(self):
        listing = (
            'JPEG* JPEG rw- JPEG\n'
            'PNG* PNG r-- PNG\n'
            'JXL* JXL -w- JPEG XL\n'
        )
        image._input_name_filters.cache_clear()

        with patch.object(process, 'run_process', return_value=_ok_result(listing)) as command:
            with image.checked_input_headers({}):
                registry = image.encoder_capabilities()
                filters = image.input_name_filters()

        self.assertEqual(command.call_count, 1)
        self.assertTrue(registry.supports('JPEG', 'write'))
        self.assertFalse(registry.supports('PNG', 'write'))
        self.assertIn('PNG Images (*.png)', filters)
        self.assertFalse(any('*.jxl' in row for row in filters))

    def test_picker_first_reuses_backend_then_backend_change_reprobes(self):
        first = 'JPEG* JPEG rw- JPEG\n'
        second = 'JPEG* JPEG r-- JPEG\n'
        image._input_name_filters.cache_clear()
        backend_a = ('/usr/bin/magick', '/usr/bin/magick', 1, 1, 100, 1, 1, ())
        backend_b = ('/usr/bin/magick', '/usr/bin/magick', 1, 2, 200, 2, 2, ())
        active = [backend_a]

        with patch.object(encoding, 'magick_backend_identity', side_effect=lambda: active[0]), \
             patch.object(process, 'run_process', side_effect=[_ok_result(first), _ok_result(second)]) as command:
            with image.checked_input_headers({}):
                filters = image.input_name_filters()
                self.assertTrue(image.encoder_capabilities().supports('JPEG', 'write'))
            active[0] = backend_b
            with image.checked_input_headers({}):
                self.assertFalse(image.encoder_capabilities().supports('JPEG', 'write'))
                self.assertEqual(image.input_name_filters(), filters)

        self.assertEqual(command.call_count, 2)
        self.assertIn('JPEG Images (*.jpg *.jpeg *.jpe *.jfif)', filters)

    def test_failed_picker_probe_keeps_fallback_and_does_not_poison_scope(self):
        image._input_name_filters.cache_clear()
        failed = subprocess.CompletedProcess(['magick', '-list', 'format'], 1, '', 'failed')
        with patch.object(process, 'run_process', side_effect=[
            failed,
            _ok_result('JPEG* JPEG rw- JPEG\n'),
        ]) as command:
            with image.checked_input_headers({}):
                self.assertEqual(image.input_name_filters(),
                                 ['All Supported Images ()', 'All Files (*)'])
                self.assertTrue(image.encoder_capabilities().supports('JPEG', 'write'))

        self.assertEqual(command.call_count, 2)

    def test_native_jxl_capability_is_independent_of_magick(self):
        listing = (
            'JPEG* JPEG rw- JPEG\\n'
            'JXL* JXL --- JPEG XL\\n'
        )

        with patch.object(
            process, 'run_process', return_value=_ok_result(listing)
        ) as command:
            with image.checked_input_headers({}):
                registry = image.encoder_capabilities()

                self.assertFalse(
                    encoding.conversion_coder_supported(
                        registry, 'JXL', 'read'
                    )
                )
                self.assertFalse(
                    encoding.conversion_coder_supported(
                        registry, 'JXL', 'write'
                    )
                )
                self.assertFalse(
                    any('*.jxl' in row for row in image.input_name_filters())
                )

                self.native_jxl.return_value = True

                self.assertTrue(
                    encoding.conversion_coder_supported(
                        registry, 'JXL', 'read'
                    )
                )
                self.assertTrue(
                    encoding.conversion_coder_supported(
                        registry, 'JXL', 'write'
                    )
                )
                self.assertIn(
                    'JPEG XL Images (*.jxl)', image.input_name_filters()
                )

        self.assertEqual(command.call_count, 1)

    def test_failed_magick_probe_retains_native_jxl_reader(self):
        self.native_jxl.return_value = True

        failed = subprocess.CompletedProcess(
            ['magick', '-list', 'format'], 1, '', 'failed'
        )

        with patch.object(
            process, 'run_process',
            side_effect=[failed, _ok_result('JPEG* JPEG rw- JPEG\\n')],
        ) as command:
            with image.checked_input_headers({}):
                self.assertEqual(
                    image.input_name_filters(),
                    [
                        'All Supported Images (*.jxl)',
                        'JPEG XL Images (*.jxl)',
                        'All Files (*)',
                    ],
                )
                self.assertTrue(
                    image.encoder_capabilities().supports('JPEG', 'write')
                )

        self.assertEqual(command.call_count, 2)

    def test_cancelled_probe_does_not_cache_picker_fallback(self):
        image._input_name_filters.cache_clear()
        cancelled = False

        def fail(*_args, **_kwargs):
            nonlocal cancelled
            cancelled = True
            raise ProcessCancelled('synthetic interrupted probe')

        with patch.object(process, 'run_process', side_effect=fail), \
                inspection_context(cancelled=lambda: cancelled), \
                self.assertRaises(ProcessCancelled):
            image.input_name_filters()

        self.assertEqual(image._input_name_filters.cache_info().currsize, 0)


if __name__ == '__main__':
    unittest.main()
