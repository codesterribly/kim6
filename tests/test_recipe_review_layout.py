"""Focused regression tests for shared Recipe/Web Export review table layout."""

import unittest

from PySide6.QtWidgets import QApplication, QTableWidget

from kim_review_ui import configure_review_columns


class RecipeReviewLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_hidden_destination_column_gives_full_width_to_visible_columns(self):
        table = QTableWidget(1, 5)
        table.setHorizontalHeaderLabels(
            ("Original", "Planned", "Destination", "Action", "Status")
        )
        table.resize(960, 300)
        configure_review_columns(
            table,
            "TestWebExportLayout",
            [340, 300, 180, 175, 100],
            adaptive=True,
            compact_columns=(3, 4),
        )
        table.setColumnHidden(2, True)
        table.show()
        self.app.processEvents()
        table._adaptive_columns.fit()
        self.app.processEvents()

        viewport_w = table.viewport().width()
        visible_sum = sum(
            table.columnWidth(c) for c in (0, 1, 3, 4)
        )
        self.assertEqual(visible_sum, viewport_w)
        # Original and Planned should receive the vast majority of space.
        self.assertGreater(table.columnWidth(0), 250)
        self.assertGreater(table.columnWidth(1), 220)
        table.deleteLater()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
