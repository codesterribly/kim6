"""Shared table and geographic thumbnail scheduling qualification."""

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
    QVBoxLayout,
)

from kim_review_ui import InventoryThumbnailScheduler


class InventoryThumbnailSchedulerTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.parent = QWidget()
        self.table = QTableWidget(3, 1, self.parent)

        layout = QVBoxLayout(self.parent)
        layout.addWidget(self.table)

        for row in range(3):
            item = QTableWidgetItem(f"Image {row}")
            item.setData(Qt.UserRole, f"image-{row}")
            self.table.setItem(row, 0, item)

        self.parent.resize(640, 480)
        self.parent.show()
        self.table.setCurrentCell(0, 0)

        self.app.processEvents()

        self.results = []
        self.deliveries = []
        self.scheduler = None

    def tearDown(self):
        if self.scheduler is not None:
            self.scheduler.shutdown()

        self.parent.close()
        self.parent.deleteLater()
        self.app.processEvents()

    def wait_until(self, predicate):
        deadline = time.monotonic() + 10

        while time.monotonic() < deadline:
            self.app.processEvents()

            for key, value, error in self.deliveries:
                self.assertEqual(
                    error, "",
                    f"Thumbnail operation failed: {key}",
                )
                self.assertEqual(value, key)

            if predicate():
                return

            time.sleep(.005)

        self.fail("Thumbnail scheduling timed out")

    def render(self, key, payload):
        return key

    def apply(self, key, item, value, error):
        self.deliveries.append((key, value, error))
        self.results.append((key, item is not None))

        return True

    def test_existing_table_consumer(self):
        self.scheduler = InventoryThumbnailScheduler(
            self.table,
            self.parent,
            render_fn=self.render,
            apply_fn=self.apply,
        )

        self.scheduler.schedule()

        self.wait_until(lambda: len(self.results) == 3)

        self.assertEqual(
            {key for key, _ in self.results},
            {"image-0", "image-1", "image-2"},
        )

        self.assertTrue(
            all(has_item for _, has_item in self.results)
        )

        self.scheduler.schedule()

        self.wait_until(self.scheduler.is_idle)

        self.assertEqual(len(self.results), 3)

    def test_table_and_map_share_stable_identity(self):
        self.scheduler = InventoryThumbnailScheduler(
            self.table,
            self.parent,
            render_fn=self.render,
            apply_fn=self.apply,
            extra_apply_fn=self.apply,
            extra_keys_fn=lambda: (
                "image-0",
                "map-only",
                "map-only",
            ),
        )

        self.scheduler.schedule()

        self.wait_until(lambda: len(self.results) == 4)

        self.assertEqual(
            sorted(key for key, _ in self.results),
            [
                "image-0",
                "image-1",
                "image-2",
                "map-only",
            ],
        )

        self.assertIn(("map-only", False), self.results)

    def test_map_only_candidates(self):
        self.scheduler = InventoryThumbnailScheduler(
            self.table,
            self.parent,
            render_fn=self.render,
            apply_fn=self.apply,
            extra_apply_fn=self.apply,
            extra_keys_fn=lambda: ("map-only",),
            table_enabled_fn=lambda: False,
        )

        self.scheduler.schedule()

        self.wait_until(lambda: len(self.results) == 1)

        self.assertEqual(
            self.results,
            [("map-only", False)],
        )

    def test_reset_discards_previous_inventory(self):
        candidates = ["previous-location"]

        self.scheduler = InventoryThumbnailScheduler(
            self.table,
            self.parent,
            render_fn=self.render,
            apply_fn=self.apply,
            extra_apply_fn=self.apply,
            extra_keys_fn=lambda: tuple(candidates),
            table_enabled_fn=lambda: False,
        )

        self.scheduler.schedule()
        self.scheduler.reset_inventory()

        candidates[:] = ["current-location"]

        self.scheduler.schedule()

        self.wait_until(lambda: len(self.results) == 1)

        self.assertEqual(
            self.results,
            [("current-location", False)],
        )

        self.scheduler.stop()

        self.wait_until(self.scheduler.is_idle)


if __name__ == "__main__":
    unittest.main()
