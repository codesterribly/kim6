"""Focused layout regression tests for Image Statistics Overview labels."""

import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_BIN = Path(__file__).resolve().parents[1] / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QGridLayout, QGroupBox, QLabel, QSizePolicy, QToolButton, QWidget
from kim_statistics_dialog import StatisticsWindow


class StatisticsOverviewLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_overview_values_not_clipped_and_empty_member_rows_included(self):
        fake = type("FakeStats", (), {})()
        container = QWidget()
        fake.overview_layout = QGridLayout(container)
        fake.group_members = [
            ("/tmp/a.jpg",),
            ("/tmp/b.jpg",),
            ("/tmp/c.jpg",),
            (),  # e.g. "Not recorded" or "Shooting sessions"
        ]
        rows = [
            ("Manufacturer", "samsung (172 images)"),
            ("Camera model", "SM-S901W with very long camera description (172 images)"),
            ("Lens", "Standard 24-70mm f/2.8 DG DN Art (53 images)"),
            ("Shooting sessions", "4"),
        ]
        sections = [
            ("Most-used equipment", (0, 1, 2)),
            ("Capture dates", (3,)),
        ]
        StatisticsWindow.show_overview(fake, sections, rows)

        groups = container.findChildren(QGroupBox)
        self.assertEqual(len(groups), 2)
        labels = [lbl.text() for lbl in container.findChildren(QLabel)]
        for _, value in rows:
            self.assertIn(value, labels)

        for lbl in container.findChildren(QLabel):
            if "(" in lbl.text() and "images)" in lbl.text():
                policy = lbl.sizePolicy()
                self.assertEqual(policy.horizontalPolicy(), QSizePolicy.Expanding)
                self.assertNotEqual(policy.horizontalPolicy(), QSizePolicy.Maximum)
                self.assertTrue(lbl.wordWrap())
                self.assertTrue(bool(lbl.alignment() & Qt.AlignVCenter))

        for group in groups:
            form = group.layout()
            for r in range(form.rowCount()):
                label_item = form.itemAt(r, form.ItemRole.LabelRole)
                field_item = form.itemAt(r, form.ItemRole.FieldRole)
                if label_item is not None and label_item.widget() is not None:
                    self.assertTrue(bool(label_item.widget().alignment() & Qt.AlignVCenter))
                if field_item is not None and field_item.layout() is not None:
                    hl = field_item.layout()
                    for i in range(hl.count()):
                        it = hl.itemAt(i)
                        if it.widget() is not None:
                            self.assertTrue(bool(it.alignment() & Qt.AlignVCenter))

        for width in (520, 820, 1280):
            container.resize(width, 600)
            container.layout().activate()
            for lbl in container.findChildren(QLabel):
                if "images)" in lbl.text():
                    self.assertGreaterEqual(lbl.sizeHint().height(), lbl.fontMetrics().height())


if __name__ == "__main__":
    unittest.main()
