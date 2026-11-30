"""Size, destination, and navigation contracts for shared review controls."""
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QPoint, QSettings, QSize, Qt
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QHBoxLayout, QSplitter, QWidget

from kim_review_ui import restore_review_geometry, restore_splitter


class SharedReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.settings = QSettings(str(self.root / 'review.ini'), QSettings.IniFormat)

    def test_legacy_geometry_restores_size_only_and_bounds_oversized_window(self):
        saved = QDialog()
        saved.setGeometry(6500, -950, 720, 510)
        self.settings.setValue('geometry', saved.saveGeometry())
        review = QDialog()
        review.move(24, 55)
        restore_review_geometry(review, self.settings, (640, 400))
        self.assertEqual(review.pos(), QPoint(24, 55))
        available = review.screen().availableGeometry()
        self.assertEqual(review.size(), QSize(min(720, available.width() - 24),
                                               min(510, available.height() - 40)))
        self.settings.setValue('geometry', QSize(6400, 5100))
        restore_review_geometry(review, self.settings, (640, 400))
        self.assertEqual(review.pos(), QPoint(24, 55))
        self.assertLess(review.width(), available.width())
        self.assertLess(review.height(), available.height())

    def test_splitter_restores_valid_proportions_and_rejects_invalid_values(self):
        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(QWidget())
        splitter.addWidget(QWidget())
        splitter.resize(600, 100)
        self.settings.setValue('splitter', [25, 75])
        restore_splitter(splitter, self.settings, 'splitter', [40, 60])
        first, second = splitter.sizes()
        self.assertAlmostEqual(first / (first + second), .25, delta=.02)
        self.settings.setValue('splitter', [0, 75])
        restore_splitter(splitter, self.settings, 'splitter', [40, 60])
        first, second = splitter.sizes()
        self.assertAlmostEqual(first / (first + second), .40, delta=.02)

    def test_shared_destination_rejects_invalid_and_symlink_keeps_blank_separate(self):
        from kim_destination import validate_shared_directory

        directory = self.root / 'working'
        directory.mkdir()
        alias = self.root / 'alias'
        alias.symlink_to(directory)
        child = directory / 'child'
        child.mkdir()
        self.assertEqual(validate_shared_directory(''), '')
        self.assertEqual(validate_shared_directory(str(alias / 'child')), str(child))
        for forbidden in ('relative', str(alias), str(self.root / 'missing')):
            with self.subTest(forbidden=forbidden), self.assertRaises(ValueError):
                validate_shared_directory(forbidden)

    def test_destination_controls_signal_valid_directory_then_beside(self):
        from kim_review_ui import DestinationControls

        control = DestinationControls('', str(self.root), 'Choose destination')
        changes = []
        control.submitted.connect(changes.append)
        self.assertEqual(control.entry.text(), '')
        self.assertEqual(control.entry.placeholderText(), '')
        control.entry.setText(str(self.root / 'missing'))
        control.submit()
        self.assertEqual(changes, [])
        self.assertIn('existing writable', control.feedback.text())
        control.entry.setText(str(self.root))
        control.submit()
        self.assertEqual(changes, [str(self.root)])
        control.set_current(str(self.root))
        control.beside.click()
        self.assertEqual(changes, [str(self.root), ''])

    def test_destination_controls_keep_compact_two_row_layout(self):
        from kim_review_ui import DestinationControls

        control = DestinationControls('', str(self.root), 'Choose destination')
        layout = control.layout()

        self.assertEqual(layout.count(), 2)

        summary_row = layout.itemAt(0).layout()
        path_row = layout.itemAt(1).layout()

        self.assertIs(summary_row.itemAt(0).widget(), control.feedback)
        self.assertIs(summary_row.itemAt(1).widget(), control.beside)
        self.assertIs(path_row.itemAt(0).widget(), control.entry)
        self.assertIs(path_row.itemAt(1).widget(), control.choose)

        self.assertEqual(control.feedback.text(), 'Destination: Beside each source')
        self.assertEqual(control.entry.text(), '')
        self.assertTrue(control.beside.isHidden())
        self.assertTrue(control.beside.sizePolicy().retainSizeWhenHidden())

        control.set_current(str(self.root))

        self.assertEqual(control.feedback.text(), 'Destination: Shared folder')
        self.assertEqual(control.entry.text(), str(self.root))
        self.assertFalse(control.beside.isHidden())

        control.set_current('')

        self.assertEqual(control.feedback.text(), 'Destination: Beside each source')
        self.assertEqual(control.entry.text(), '')
        self.assertTrue(control.beside.isHidden())

    def test_review_buttons_use_native_roles_and_distinct_callbacks(self):
        from kim_review_ui import review_buttons

        dialog = QDialog()
        layout = QHBoxLayout(dialog)
        triggered = []
        apply, box, back = review_buttons(layout, lambda: triggered.append('apply'),
                                          lambda: triggered.append('cancel'),
                                          back=lambda: triggered.append('back'))
        self.assertEqual(apply.text(), 'Apply Changes')
        self.assertEqual(box.buttonRole(apply), QDialogButtonBox.AcceptRole)
        self.assertEqual(box.buttonRole(box.button(QDialogButtonBox.Cancel)), QDialogButtonBox.RejectRole)
        self.assertEqual(layout.itemAt(0).widget(), back)
        self.assertFalse(back.autoDefault())
        for button in (back, box.button(QDialogButtonBox.Cancel), apply):
            self.assertFalse(button.icon().isNull())
            button.click()
        self.assertEqual(triggered, ['back', 'cancel', 'apply'])

    def test_workflow_icons_recognize_native_mnemonics(self):
        from kim_dialog_buttons import button_kind, style_button, style_button_box
        from PySide6.QtWidgets import QPushButton

        self.assertEqual(button_kind('&Cancel'), 'cancel')
        self.assertEqual(button_kind('&Apply Changes'), 'apply')
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        cancel = box.button(QDialogButtonBox.Cancel)
        cancel.setText('&Cancel')
        style_button_box(box, workflow_colors=True)
        reference = QPushButton()
        style_button(reference, 'cancel', workflow_colors=True)
        self.assertEqual(cancel.icon().pixmap(16, 16).toImage(),
                         reference.icon().pixmap(16, 16).toImage())
