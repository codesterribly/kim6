import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from kim_action_dialog import grouped_resize_details


class SharedResizeDetailsTests(unittest.TestCase):
    def test_groups_reasons_and_preserves_paths(self):
        text = grouped_resize_details([
            ("/one/image.jpg", "", "Blocked", "Unsupported metadata"),
            ("/two/image.jpg", "", "Blocked", "Unsupported metadata"),
            ("/three/image.jpg", "/output/image.jpg", "Ready", ""),
            ("/four/image.jpg", "", "Skipped", "Unchanged"),
        ])

        self.assertIn("BLOCKED (2)", text)
        self.assertEqual(text.count("Unsupported metadata"), 1)

        for path in (
            "/one/image.jpg",
            "/two/image.jpg",
            "/three/image.jpg",
            "/four/image.jpg",
            "/output/image.jpg",
        ):
            self.assertIn(path, text)

    def test_empty_inventory(self):
        self.assertEqual(grouped_resize_details([]), "")
