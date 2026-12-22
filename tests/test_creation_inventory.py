import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/bin"))

from PySide6.QtWidgets import QApplication
from kim_create_dialog import OrderedImages


class CreationInventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_membership_and_order_retain_qualification(self):
        widget = OrderedImages(mode="animation")
        self.addCleanup(widget.stop)
        paths = [f"/synthetic/{i:05}.ppm" for i in range(10001)]
        for start in range(0, len(paths), 128):
            widget._admit_batch(paths[start:start + 128])
        widget.states[paths[0]] = ("Blocked", "unsupported", None)
        widget.refresh_item(paths[0])
        widget.images.select_path(paths[-1])
        with patch.object(widget, "refresh_item", wraps=widget.refresh_item) as refresh:
            widget.move_image(-1)
            self.assertEqual(widget.images.paths()[-2:], (paths[-1], paths[-2]))
            widget.remove_images()
            self.assertEqual(widget.images.paths(), tuple(paths[:-1]))
            self.assertEqual(widget.counts(), (0, 1, 9999))
            self.assertEqual(refresh.call_count, 0)

    def test_completed_inspection_keeps_filename_presentation(self):
        from unittest.mock import Mock

        widget = OrderedImages(mode="animation")
        self.addCleanup(widget.stop)
        paths = ("/synthetic/z", "/synthetic/a")
        widget._admit_batch(paths)
        widget.images.sort_column(0)
        for path in paths:
            widget.states[path] = ("Blocked", "Unreadable", None)
            widget.refresh_item(path)
        widget.worker = Mock()
        with patch.object(widget.images, "paths", wraps=widget.images.paths) as scan:
            with patch.object(widget.images, "sort_current", wraps=widget.images.sort_current) as sort:
                widget.inspection_finished()
        self.assertEqual((scan.call_count, sort.call_count), (0, 0))
        self.assertEqual(widget.images.model().index(0, 0).data(), "2. a")

    def test_sorted_filtered_presentation_keeps_composition_and_selection(self):
        from PySide6.QtCore import Qt, QModelIndex

        widget = OrderedImages(mode="animation")
        self.addCleanup(widget.stop)
        paths = ("/synthetic/b/a.png", "/synthetic/雪.png", "/synthetic/a/A.png")
        widget._admit_batch(paths)
        view = widget.images
        view.select_path(paths[1])
        view.sort_column(0)
        model = view.model()
        displayed = [model.index(i, 0).data(Qt.UserRole) for i in range(3)]
        self.assertEqual(displayed, [paths[2], paths[0], paths[1]])
        self.assertEqual(view.selected_paths(), [paths[1]])
        self.assertFalse(model.moveRows(QModelIndex(), 1, 1, QModelIndex(), 0))
        self.assertEqual(view.paths(), paths)

        widget.states[paths[1]] = ("Blocked", "unsupported", None)
        widget.refresh_item(paths[1])
        view.status_filter.setCurrentIndex(view.status_filter.findData("Blocked"))
        self.assertEqual(model.rowCount(), 1)
        self.assertEqual(model.index(0, 0).data(), "2. 雪.png")
        self.assertIn("unsupported", model.index(0, 1).data(Qt.ToolTipRole))
        widget.states[paths[2]] = ("Blocked", "unreadable", None)
        widget.refresh_item(paths[2])
        self.assertEqual(model.rowCount(), 2)
        view.select_path(paths[0])
        self.assertEqual(model.rowCount(), 3)
        self.assertEqual(view.paths(), paths)

    def test_disjoint_drop_preserves_membership_and_selection(self):
        from PySide6.QtCore import QPointF, QItemSelectionModel, Qt
        from unittest.mock import Mock

        w = OrderedImages(mode="animation")
        self.addCleanup(w.close)
        self.addCleanup(w.stop)
        paths = tuple("/synthetic/" + name for name in "abcde")
        w._admit_batch(paths)
        w.show()
        self.app.processEvents()
        view = w.images
        for i in (0, 2):
            view.selectionModel().select(
                view.index_for_path(paths[i]),
                QItemSelectionModel.Select | QItemSelectionModel.Rows,
            )
        view.scrollTo(view.index_for_path(paths[4]))
        rect = view.visualRect(view.index_for_path(paths[4]))
        event = Mock()
        event.source.return_value = view
        event.position.return_value = QPointF(rect.center().x(), rect.bottom() - 1)
        view.dropEvent(event)
        event.setDropAction.assert_called_once_with(Qt.MoveAction)
        event.accept.assert_called_once()
        self.assertEqual(view.paths(), tuple(paths[i] for i in (1, 3, 4, 0, 2)))
        self.assertEqual(set(view.selected_paths()), {paths[0], paths[2]})
        self.assertEqual(w.counts(), (0, 0, 5))

    def test_large_preview_populates_missing_inventory_thumbnail(self):
        import tempfile
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QImage
        from kim_process import identity

        with tempfile.TemporaryDirectory() as directory:
            source = str(Path(directory) / "photo.png")
            image = QImage(400, 300, QImage.Format_RGB32)
            image.fill(0xff336699)
            self.assertTrue(image.save(source))
            stamp = identity(source)
            widget = OrderedImages(mode="animation")
            try:
                widget._admit_batch([source])
                widget.states[source] = ("Ready", "", {"stamp": stamp, "frames": 1})
                widget.refresh_item(source)
                widget.preview_requests = (source,)
                widget.active_preview_size = widget.preview_request_size = QSize(400, 300)
                widget.preview_items = {source: widget.admission_tokens[source]}
                widget.receive_large_preview(source, image, stamp)
                self.assertIn(source, widget.thumbnails)
                self.assertEqual(widget.thumbnails[source].size(), QSize(186, 140))
                self.assertEqual(widget.thumbnails[source].pixelColor(0, 0),
                                 image.pixelColor(0, 0))
            finally:
                widget.stop()
