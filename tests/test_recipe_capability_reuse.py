"""Recipe capability observations stay scoped and serve both permissions."""
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/bin'))

import kim_recipe_image as image
from kim_process import ProcessCancelled, inspection_context
from kim_recipe_core import RecipeError


class RecipeCapabilityReuseTests(unittest.TestCase):
    def tearDown(self):
        image._input_name_filters.cache_clear()

    def test_one_scope_probe_serves_writer_and_reader_views(self):
        listing = (
            'JPEG* JPEG rw- JPEG\n'
            'PNG* PNG r-- PNG\n'
            'JXL* JXL -w- JPEG XL\n'
        )
        image._input_name_filters.cache_clear()

        with patch.object(image, 'run', return_value=listing) as command:
            with image.checked_input_headers({}):
                registry = image.encoder_capabilities()
                filters = image.input_name_filters()

        self.assertEqual(command.call_count, 1)
        self.assertTrue(registry.supports('JPEG', 'write'))
        self.assertFalse(registry.supports('PNG', 'write'))
        self.assertIn('PNG Images (*.png)', filters)
        self.assertFalse(any('*.jxl' in row for row in filters))

    def test_picker_first_reuses_scope_then_new_scope_reprobes(self):
        first = 'JPEG* JPEG rw- JPEG\n'
        second = 'JPEG* JPEG r-- JPEG\n'
        image._input_name_filters.cache_clear()

        with patch.object(image, 'run', side_effect=[first, second]) as command:
            with image.checked_input_headers({}):
                filters = image.input_name_filters()
                self.assertTrue(image.encoder_capabilities().supports('JPEG', 'write'))
            with image.checked_input_headers({}):
                self.assertFalse(image.encoder_capabilities().supports('JPEG', 'write'))
                self.assertEqual(image.input_name_filters(), filters)

        self.assertEqual(command.call_count, 2)
        self.assertIn('JPEG Images (*.jpg *.jpeg *.jpe *.jfif)', filters)

    def test_failed_picker_probe_keeps_fallback_and_does_not_poison_scope(self):
        image._input_name_filters.cache_clear()
        with patch.object(image, 'run', side_effect=[
            RecipeError('synthetic probe failure'),
            'JPEG* JPEG rw- JPEG\n',
        ]) as command:
            with image.checked_input_headers({}):
                self.assertEqual(image.input_name_filters(),
                                 ['All Supported Images ()', 'All Files (*)'])
                self.assertTrue(image.encoder_capabilities().supports('JPEG', 'write'))

        self.assertEqual(command.call_count, 2)

    def test_cancelled_probe_does_not_cache_picker_fallback(self):
        image._input_name_filters.cache_clear()
        cancelled = False

        def fail(_command):
            nonlocal cancelled
            cancelled = True
            raise RecipeError('synthetic interrupted probe')

        with patch.object(image, 'run', side_effect=fail), \
                inspection_context(cancelled=lambda: cancelled), \
                self.assertRaises(ProcessCancelled):
            image.input_name_filters()

        self.assertEqual(image._input_name_filters.cache_info().currsize, 0)


if __name__ == '__main__':
    unittest.main()
