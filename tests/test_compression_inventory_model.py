"""Compression Settings model behavior at the existing view and worker seams."""
import time
import unittest
from threading import Event
from unittest.mock import patch

from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kim_action_dialog import ActionDialog, SourceHeaders


class CompressionInventoryModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def settings(self, paths):
        # Leave admission connected. Supply deterministic observations in place
        # of the external decoder for these presentation tests.
        with patch.object(ActionDialog, 'start_compression_inspection', lambda self: None):
            dialog = ActionDialog('compress', files=paths)
            dialog.show()
            self.app.processEvents()
        self.addCleanup(self.close_dialog, dialog)
        return dialog

    def close_dialog(self, dialog):
        dialog.reject()
        dialog.deleteLater()
        self.app.processEvents()

    def settle(self, dialog, records, errors=None, warnings=None):
        dialog.worker.headers = records
        dialog.worker.problems = errors or {}
        dialog.worker.fallback_warnings = warnings or {}
        dialog.headers_finished()

    def wait_for(self, predicate):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.fail('Timed out waiting for Settings thumbnail')

    def test_mixed_status_rows_filter_and_keep_their_source_paths(self):
        jpg, hdr, png, bmp, bad = [
            '/inventory/' + name for name in ('a.jpg', 'b.jpg', 'c.png', 'd.bmp', 'e.jpg')
        ]
        dialog = self.settings([jpg, hdr, png, bmp, bad])
        self.settle(
            dialog,
            {jpg: (1, 1, 'JPEG'), hdr: (1, 1, 'JPEG'), png: (1, 1, 'PNG'), bmp: (1, 1, 'BMP')},
            {bad: 'Malformed image'},
            {hdr: 'HDR gain map removed from the output'},
        )
        view = dialog.compress_table
        model = view.model()

        def shown():
            return [
                (model.index(i, 0).data(Qt.UserRole), model.index(i, 2).data())
                for i in range(model.rowCount()) if not view.isRowHidden(i)
            ]

        self.assertEqual(shown(), [
            (jpg, 'Ready'), (hdr, 'Partial'), (png, 'Ready'),
            (bmp, 'Skipped'), (bad, 'Blocked'),
        ])
        self.assertIn('HDR gain map removed', model.index(1, 2).data(Qt.ToolTipRole))
        self.assertIn('Malformed image', model.index(4, 0).data(Qt.ToolTipRole))
        view.selectionModel().setCurrentIndex(
            model.index(1, 0), QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows
        )
        dialog.compression_type.setCurrentIndex(dialog.compression_type.findData('JPEG'))
        self.assertEqual(shown(), [(jpg, 'Ready'), (hdr, 'Partial')])
        self.assertEqual(view.currentIndex().data(Qt.UserRole), hdr)
        self.assertEqual(dialog.preview.text(), '2 Ready; 1 Partial; 1 skipped; 1 blocked.')
        dialog.compression_type.setCurrentIndex(dialog.compression_type.findData('PNG'))
        self.assertEqual(shown(), [(png, 'Ready')])
        self.assertEqual(view.currentIndex().data(Qt.UserRole), hdr)
        view.sortByColumn(0, Qt.DescendingOrder)
        self.assertEqual(shown(), [(png, 'Ready')])
        dialog.compression_type.setCurrentIndex(dialog.compression_type.findData('ALL'))
        self.assertEqual(len(shown()), 5)
        self.assertEqual([index.data(Qt.UserRole) for index in view.selectionModel().selectedRows()], [hdr])
        self.assertEqual(dialog.compress_eligible, [jpg, hdr, png])

        dialog.compression_type.setCurrentIndex(dialog.compression_type.findData('JPEG'))
        view.setFocus()
        QTest.keyClick(view, Qt.Key_Down)
        self.assertEqual(view.currentIndex().data(Qt.UserRole), jpg)

    def test_single_inspection_progress_preserves_selection_and_rejects_old_sender(self):
        paths = ['/inventory/a.jpg', '/inventory/b.png']
        dialog = self.settings(paths)
        view = dialog.compress_table
        model = view.model()
        view.setCurrentIndex(model.index(1, 0))
        reset_count = []
        model.modelReset.connect(lambda: reset_count.append(True))
        dialog.worker.compression_progress.emit(1, 2, paths[0], (1, 1, 'JPEG'), '')
        self.assertEqual(model.index(0, 2).data(), 'Ready')
        self.assertEqual(model.index(1, 2).data(), 'Inspecting…')
        self.assertEqual(view.currentIndex().data(Qt.UserRole), paths[1])
        self.assertFalse(dialog.apply.isEnabled())
        stale = SourceHeaders(paths, dialog)
        stale.compression_progress.connect(dialog.update_compression_inspection)
        stale.compression_progress.emit(2, 2, paths[1], (1, 1, 'PNG'), '')
        self.assertEqual(model.index(1, 2).data(), 'Inspecting…')
        self.assertFalse(reset_count)

    def test_scrolling_keeps_thumbnails_bounded_and_refresh_discards_old_result(self):
        paths = [f'/inventory/{i:03}.jpg' for i in range(25)]
        dialog = self.settings(paths)
        scheduler = dialog._compression_thumbnail_scheduler
        rendered = []
        release = Event()

        def render(path, payload):
            rendered.append(path)
            if len(rendered) == 1:
                release.wait(timeout=2)
            image = QImage(16, 12, QImage.Format_RGB32)
            image.fill(Qt.red if len(rendered) == 1 else Qt.green)
            return image, None

        scheduler.render_fn = render
        # Small capacity exercises eviction with a short, deterministic run.
        dialog.compression_model.thumbnail_limit = 8
        dialog.resize(700, 490)
        self.settle(dialog, {
            path: (1, 1, 'JPEG' if i == 0 else 'PNG')
            for i, path in enumerate(paths)
        })
        self.wait_for(lambda: bool(rendered))
        first = rendered[0]
        dialog.populate_compression_table()
        release.set()
        model = dialog.compress_table.model()
        first_index = model.index(paths.index(first), 0)
        dialog.compress_table.setCurrentIndex(first_index)
        self.wait_for(lambda: first_index.data(Qt.DecorationRole) is not None)
        self.assertGreaterEqual(rendered.count(first), 2)
        icon = first_index.data(Qt.DecorationRole)
        color = icon.pixmap(16, 12).toImage().pixelColor(8, 6)
        self.assertGreater(color.green(), color.red())

        dialog.compress_table.scrollToBottom()
        self.wait_for(lambda: model.index(len(paths) - 1, 0).data(Qt.DecorationRole) is not None)
        self.assertLessEqual(len(dialog.compression_model.thumbnails), 8)
        self.assertLessEqual(len(scheduler._pending), 10)
        self.assertLessEqual(len(scheduler._items_by_key), 11)
        dialog.reject()
        self.assertTrue(scheduler.is_idle())
