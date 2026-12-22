import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/bin"))

from kim_create_dialog import PRINT_LAYOUT_PRESETS, print_layout_presets


class PrintLayoutUnitsTests(unittest.TestCase):
    def test_imperial_labels_preserve_layout_ids(self):
        presets = print_layout_presets("imperial")
        self.assertEqual(
            [value for _, value in presets],
            [value for _, value in PRINT_LAYOUT_PRESETS],
        )
        for caption, value in presets:
            self.assertNotIn(" cm", caption)
            if value in {"1", "2", "3", "4", "5"}:
                self.assertIn(" in:", caption)

    def test_metric_labels_unchanged(self):
        self.assertEqual(
            print_layout_presets("metric"),
            list(PRINT_LAYOUT_PRESETS),
        )


if __name__ == "__main__":
    unittest.main()
