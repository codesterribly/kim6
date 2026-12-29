#!/usr/bin/env python3
"""KIMng graphical creation settings and shared ordered image selection.

The dialogs qualify selections and collect reviewed source order, settings and
destinations. The composition controller verifies and executes approved plans.
"""
from kim_dialog_buttons import style_button_box, configure_review_button

import os
from pathlib import Path
import re
import struct
from collections import OrderedDict

from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, QSize, QRectF,
    QThread, Signal, QTimer,
)
from PySide6.QtGui import QIcon, QPixmap, QPalette, QBrush, QImage, QPainter, QColor
from kim_photo_selection import (
    choose_images, CREATE_IMAGE_EXTENSIONS, ThumbnailWorker, ImageCanvas,
)
from kim_photo_selection import start_thumbnail_worker
from kim_destination import logical_absolute, physical_target_key
from kim_process import descriptor_identity, identity, inspection_path, trace_milestone, trace_span

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QDoubleSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QPlainTextEdit,
    QHeaderView,
    QAbstractItemView,
)



SLIDESHOW_EXTENSIONS = {
    'jpg', 'jpeg', 'jpe', 'png', 'webp', 'avif',
    'heic', 'heif', 'hif', 'tif', 'tiff',
    'bmp', 'gif', 'jp2', 'j2k', 'jpf', 'jxl',
}

SLIDESHOW_CODERS = {
    'JPEG', 'PNG', 'WEBP', 'AVIF', 'HEIC',
    'HEIF', 'TIFF', 'BMP', 'GIF', 'JP2', 'JXL',
}


class _AcknowledgedInventoryWorker(QThread):
    """Deliver one batch at a time and release a paused producer on cancellation."""

    batch_ready = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)

        from threading import Event

        self._batch_consumed = Event()

    def acknowledge_batch(self):
        self._batch_consumed.set()

    def emit_batch(self, batch):
        if self.isInterruptionRequested():
            return False

        self._batch_consumed.clear()
        self.batch_ready.emit(tuple(batch))

        while not self._batch_consumed.wait(0.025):
            if self.isInterruptionRequested():
                return False

        return not self.isInterruptionRequested()

class ImageSourceInspector(_AcknowledgedInventoryWorker):
    """Read source headers off the GUI thread; publication revalidates them."""

    def __init__(self, paths, parent, mode):
        super().__init__(parent)
        self.paths = list(paths)
        self.mode = mode

    def inspect_one(self, path):
        from kim_process import ProcessCancelled

        try:
            if '\n' in path or '\r' in path:
                raise ValueError('KIMng publication does not support paths containing line breaks')
            if (self.mode == 'slideshow'
                    and Path(path).suffix.lower().lstrip('.') not in SLIDESHOW_EXTENSIONS):
                raise ValueError('Unsupported format; remove this image')
            before = identity(path)
            from kim_image_encoding import (
                inspect_image_descriptor,
            )
            from kim_process import (
                has_apng_control_chunk,
            )

            with inspection_path(path) as (_, fd):
                if descriptor_identity(fd) != before:
                    raise ValueError(
                        'Source changed while opening inspection'
                    )

                signature = os.pread(fd, 8, 0)

                gif_canvas = None

                if (
                    self.mode == 'animation'
                    and signature[:6] in (
                        b'GIF87a', b'GIF89a'
                    )
                ):
                    import struct

                    header = os.pread(fd, 13, 0)

                    if len(header) != 13:
                        raise ValueError(
                            'Truncated GIF logical canvas'
                        )

                    gif_canvas = struct.unpack_from(
                        '<HH', header, 6
                    )

                    if not all(gif_canvas):
                        raise ValueError(
                            'Invalid GIF logical canvas'
                        )

                psd_composite = (
                    self.mode == 'animation'
                    and signature.startswith(b'8BPS')
                )

                animated_png = (
                    has_apng_control_chunk(os.dup(fd))
                    if signature == b'\x89PNG\r\n\x1a\n'
                    else False
                )

                result = inspect_image_descriptor(
                    fd,
                    fields='%m|%w|%h|%n|%[orientation]\\n',
                    operand=(
                        'psd:-[0]'
                        if psd_composite
                        else '-'
                    ),
                    # Configuration requires observations.
                    # Slideshow rendering independently
                    # performs complete source decoding.
                    full_decode=False,
                    timeout=30,
                )

                if descriptor_identity(fd) != before:
                    raise ValueError(
                        'Source changed during inspection'
                    )

            if result.returncode:
                raise ValueError(
                    'ImageMagick could not inspect this image'
                )

            records = [line.split('|') for line in result.stdout.decode("ascii").splitlines()]
            if not records or any(
                len(row) != 5 or not re.fullmatch(r'[A-Za-z0-9]+', row[0])
                or any(not value.isdigit() or int(value) < 1 for value in row[1:4])
                for row in records
            ):
                raise ValueError('Invalid image dimensions or frame headers')
            if self.mode == 'slideshow' and (
                len(records) != 1 or records[0][3] != '1'
                or records[0][0] not in SLIDESHOW_CODERS
            ):
                raise ValueError('Unsupported encoding or multiple frames')
            if identity(path) != before:
                raise ValueError('Source changed during inspection')
            geometry = [(int(row[2]), int(row[1]))
                        if row[4] in ('LeftTop', 'RightTop', 'RightBottom', 'LeftBottom')
                        else (int(row[1]), int(row[2])) for row in records]
            if gif_canvas is not None:
                geometry = [gif_canvas] * len(records)

            details = dict(stamp=before, frames=len(records),
                           format=records[0][0],
                           width=max(w for w, _ in geometry),
                           height=max(h for _, h in geometry),
                           animated_png=animated_png)
            note = 'Ready for rendering validation'
            if len(records) > 1 or animated_png:
                note += '; multi-frame source: preview unavailable'
            return path, 'Ready', note, details
        except ProcessCancelled:
            raise
        except Exception as exc:
            return path, 'Blocked', str(exc), None

    def run(self):
        from kim_process import (
            inspection_context, inspection_worker_count,
            ordered_inspections, ProcessCancelled,
        )

        from time import monotonic

        workers = min(3, inspection_worker_count(len(self.paths)))
        batch = []
        deadline = 0
        try:
            with inspection_context(cancelled=self.isInterruptionRequested):
                with ordered_inspections(
                    self.inspect_one, self.paths, workers=workers
                ) as inspected:
                    for result in inspected:
                        if self.isInterruptionRequested():
                            break
                        batch.append(result)
                        if len(batch) >= 16 or monotonic() >= deadline:
                            if not self.emit_batch(batch):
                                return
                            batch.clear()
                            deadline = monotonic() + 0.025
                    if batch:
                        self.emit_batch(batch)
        except ProcessCancelled:
            return


class SourceAdvisoryNotice(QLabel):
    """Compact shared preflight notice; filenames are available by hover or focus."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.records = []
        self.cache = {}
        self.setWordWrap(True)
        self.setTextFormat(Qt.PlainText)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName('Source compatibility notice')
        self.hide()

    def set_sources(self, paths):
        from kim_source_advisories import source_advisories
        self.show_records(source_advisories(paths, self.cache))

    def show_records(self, records):
        from kim_psd_source import WARNING as PSD_WARNING

        self.records = records
        psd = 0
        auxiliary = 0
        limited = 0
        other = 0
        details = []

        for record in records:
            warning = record["warning"]
            details.append(
                f"{Path(record['source']).name}: {warning}"
            )
            if warning == PSD_WARNING:
                psd += 1
            elif "could not be checked" in warning:
                limited += 1
            elif Path(record["source"]).suffix.lower() in (
                ".jpg", ".jpeg", ".jpe",
            ):
                auxiliary += 1
            else:
                other += 1

        lines = []

        if psd:
            label = "Photoshop image (PSD)" if psd == 1 else f"{psd} Photoshop files"
            lines.append(
                f"{label}: Saved composites or flattened reconstructions "
                "will be used. Layers and effects may differ."
            )

        if auxiliary:
            label = "1 JPEG image" if auxiliary == 1 else f"{auxiliary} JPEG images"
            lines.append(
                f"{label}: Auxiliary content will not be retained."
            )

        if limited:
            label = "1 image" if limited == 1 else f"{limited} images"
            lines.append(
                f"{label}: Auxiliary content could not be fully inspected."
            )

        if other:
            label = "1 image" if other == 1 else f"{other} images"
            lines.append(f"{label}: Additional preservation limitations.")

        detail_text = "\n\n".join(details)
        self.setText("\n".join(lines))
        self.setToolTip(detail_text)
        self.setAccessibleDescription(detail_text)
        self.setVisible(bool(records))

    def approve(self, paths):
        from kim_source_advisories import acknowledge_advisories
        disclosed = self.records
        self.set_sources(paths)
        if self.records != disclosed:
            # A new identity must be shown before it can be approved.
            return False
        acknowledge_advisories(self.records)
        return True


class CompositionPreviewStream:
    """Bounded incremental raster inventory for static compositions.

    Images are reduced to the actual preview tile size before storage.
    The total inventory remains limited by the canvas pixel budget.
    """

    MAX_PIXELS = 8 * 1024 * 1024
    BATCH_SIZE = 16

    def __init__(self, ordered):
        self.ordered = ordered
        self.key = None
        self.paths = ()
        self.images = {}
        self.qualified_sizes = {}
        self.failed_sizes = {}
        self.completed = set()
        self.batch = ()
        self.size = QSize()
        self.cursor = 0

    def reset(self):
        self.key = None
        self.paths = ()
        self.images.clear()
        self.qualified_sizes.clear()
        self.failed_sizes.clear()
        self.completed.clear()
        self.batch = ()
        self.cursor = 0

    def configure(self, paths, width, height, key=None):
        """Preserve qualified pixels across presentation changes.

        Geometry changes repaint existing pixels rather than
        restarting source decoding. Inventory changes retain
        pixels for sources that remain selected.
        """
        import math

        paths = tuple(paths)

        width = max(1, min(1280, int(width)))
        height = max(1, min(1280, int(height)))

        factor = min(
            1.0,
            math.sqrt(
                self.MAX_PIXELS
                / max(1, len(paths) * width * height)
            ),
        )

        width = max(1, int(width * factor))
        height = max(1, int(height * factor))

        size = QSize(width, height)

        signature = (paths, width, height, key)

        if signature == self.key:
            return

        active = set(paths)

        for path in tuple(self.images):
            if path not in active:
                self.images.pop(path, None)

        self.completed.intersection_update(active)

        for inventory in (
            self.qualified_sizes,
            self.failed_sizes,
        ):
            for path in tuple(inventory):
                if path not in active:
                    inventory.pop(path, None)

        self.batch = tuple(
            path for path in self.batch
            if path in active
        )

        self.paths = paths
        self.size = size
        self.key = signature

        self.enforce_pixel_budget()

    def sufficient(self, path):
        """Avoid upgrading for minor presentation changes."""
        image = self.images.get(path)
        qualified = self.qualified_sizes.get(path)

        if image is None or qualified is None:
            return False

        # A 25 percent tolerance prevents resize churn.
        return (
            qualified.width() * 1.25 >= self.size.width()
            and qualified.height() * 1.25 >= self.size.height()
        )

    def enforce_pixel_budget(self):
        import math

        pixels = sum(
            image.width() * image.height()
            for image in self.images.values()
        )

        if pixels <= self.MAX_PIXELS:
            return

        factor = math.sqrt(
            self.MAX_PIXELS / pixels
        )

        for path, image in tuple(self.images.items()):
            reduced_size = QSize(
                max(1, int(image.width() * factor)),
                max(1, int(image.height() * factor)),
            )

            self.images[path] = image.scaled(
                reduced_size,
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )

            qualified = self.qualified_sizes.get(path)

            if qualified is not None:
                self.qualified_sizes[path] = QSize(
                    max(1, int(qualified.width() * factor)),
                    max(1, int(qualified.height() * factor)),
                )

    def advance(self):
        if not self.paths:
            return

        # Finish the current qualified decode batch before
        # scheduling another. Old pixels remain visible.
        waiting = False

        for path in self.batch:
            state = self.ordered.states.get(path)

            if state is None or state[0] == "Blocked":
                self.images.pop(path, None)
                self.qualified_sizes.pop(path, None)
                self.completed.add(path)
                continue

            requested = self.ordered.preview_request_size
            qualified = self.ordered.preview_cache_sizes.get(path)
            image = self.ordered.preview_images.get(path)

            if (
                image is not None
                and not image.isNull()
                and qualified is not None
                and qualified.width() >= requested.width()
                and qualified.height() >= requested.height()
            ):
                previous = self.images.get(path)

                reduced = image.scaled(
                    self.size,
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation,
                )

                if (
                    previous is None
                    or reduced.width() * reduced.height()
                        >= previous.width() * previous.height()
                ):
                    self.images[path] = reduced

                    self.qualified_sizes[path] = QSize(
                        min(
                            qualified.width(),
                            self.size.width(),
                        ),
                        min(
                            qualified.height(),
                            self.size.height(),
                        ),
                    )

                self.completed.add(path)
                self.failed_sizes.pop(path, None)

            elif (
                self.ordered.preview_failure_sizes.get(path)
                == requested
            ):
                self.failed_sizes[path] = QSize(self.size)
                self.completed.add(path)

            else:
                waiting = True

        if waiting:
            return

        self.enforce_pixel_budget()

        # Prioritize sources with no pixels over optional
        # quality upgrades to an already-visible composition.
        missing = []
        upgrades = []

        for path in self.paths:
            state = self.ordered.states.get(path)

            if state is None or state[0] != "Ready":
                continue

            if self.failed_sizes.get(path) == self.size:
                continue

            if path not in self.images:
                missing.append(path)

            elif not self.sufficient(path):
                upgrades.append(path)

        self.batch = tuple(
            (missing or upgrades)[:self.BATCH_SIZE]
        )

        if not self.batch:
            return

        self.ordered.request_preview_images(
            self.batch,
            self.size,
        )

    def image(self, path):
        state = self.ordered.states.get(path)

        if state is None or state[0] != "Ready":
            return None

        image = self.images.get(path)

        if image is not None:
            return image

        return self.ordered.preview_image(path)


class CreationInventoryModel(QAbstractTableModel):
    """Present qualified observations lazily in composition or display order."""

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.display = view.order
        self.rows = view.rank

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.display)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 2

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return ("Filename", "Status")[section]
        return None

    def supportedDropActions(self):
        return Qt.MoveAction

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemIsDropEnabled
        return super().flags(index) | Qt.ItemIsDragEnabled

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        path = self.display[index.row()]
        owner = self.view.owner
        if role == Qt.UserRole:
            if index.column() == 0:
                return path
            return owner.preservation_state(path)[0]
        if role == Qt.DecorationRole and index.column() == 0:
            return owner.thumbnail_icon(path)
        if role == Qt.DisplayRole and index.column() == 0:
            return f"{self.view.rank[path] + 1}. {os.path.basename(path)}"
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            pclass, warnings = owner.preservation_state(path)
            if role == Qt.ToolTipRole:
                if warnings:
                    detail = "; ".join(warnings)
                else:
                    _, detail, _ = owner.state(path)
                return f"{path}\n{pclass}: {detail}"
            return pclass
        return None

    def append(self, paths):
        if not paths:
            return
        view = self.view
        start = len(view.order)
        self.beginInsertRows(QModelIndex(), start, start + len(paths) - 1)
        for row, path in enumerate(paths, start):
            view.rank[path] = row
            view.order.append(path)
            if self.display is not view.order:
                self.rows[path] = row
                self.display.append(path)
        view._paths = None
        self.endInsertRows()

    def set_display(self):
        view = self.view
        if view.sort_kind == "composition":
            self.display = view.order
            self.rows = view.rank
            return
        if view.sort_kind == "filename":
            def key(path):
                return os.path.basename(path).casefold(), path
        else:
            def key(path):
                return view.owner._effective_states[path], view.rank[path]
        self.display = sorted(view.order, key=key,
                              reverse=view.sort_direction == Qt.DescendingOrder)
        self.rows = {path: row for row, path in enumerate(self.display)}

    def arrange(self, order=None):
        view = self.view
        if order is None and self.display is view.order and view.sort_kind == "composition":
            return
        self.layoutAboutToBeChanged.emit()
        indexes = self.persistentIndexList()
        paths = [self.display[index.row()] for index in indexes]
        if order is not None:
            view.order = order
            view.reindex()
        self.set_display()
        self.changePersistentIndexList(indexes, [
            self.index(self.rows[path], index.column())
            for path, index in zip(paths, indexes)
        ])
        self.layoutChanged.emit()

    def remove(self, paths):
        view = self.view
        self.beginResetModel()
        view.order = [path for path in view.order if path not in paths]
        view.reindex()
        self.set_display()
        self.endResetModel()

    def moveRows(self, source, row, count, dest, destination):
        view = self.view
        if (not view.can_reorder() or source.isValid() or dest.isValid()
                or count < 1 or row < 0 or row + count > len(view.order)
                or not 0 <= destination <= len(view.order)
                or row <= destination <= row + count):
            return False
        if not self.beginMoveRows(source, row, row + count - 1, dest, destination):
            return False
        moving = view.order[row:row + count]
        del view.order[row:row + count]
        insert = destination if destination < row else destination - count
        view.order[insert:insert] = moving
        for i in range(min(row, insert), max(row, insert) + count):
            view.rank[view.order[i]] = i
        view._paths = None
        self.endMoveRows()
        view.order_changed.emit()
        return True


class CreationStatusFilter(QSortFilterProxyModel):
    def moveRows(self, source, row, count, dest, destination):
        # Moving is permitted only in the unfiltered composition order.
        return self.sourceModel().moveRows(source, row, count, dest, destination)


class CreationInventory(QTableView):
    """Native shared creation inventory with independent output order."""

    order_changed = Signal()

    def __init__(self, owner, parent=None, *, editable=True):
        super().__init__(parent)

        self.owner = owner
        self.editable = editable
        self.order = []
        self.rank = {}
        self._paths = ()
        self.sort_kind = "composition"
        self.sort_direction = Qt.AscendingOrder

        self.inventory_model = CreationInventoryModel(self)
        self.presentation = CreationStatusFilter(self)
        self.presentation.setSourceModel(self.inventory_model)
        self.presentation.setFilterRole(Qt.UserRole)
        self.presentation.setFilterKeyColumn(1)
        self.setModel(self.presentation)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(77)
        self.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.setDragDropOverwriteMode(False)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setAlternatingRowColors(True)
        self.setIconSize(QSize(96, 70))
        self.setSelectionMode(
            QAbstractItemView.ExtendedSelection
            if editable
            else QAbstractItemView.SingleSelection
        )
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setVerticalScrollMode(
            QAbstractItemView.ScrollPerPixel
        )

        header = self.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(70)
        header.resizeSection(1, 90)
        header.setSortIndicatorShown(False)
        header.setToolTip(
            "Click to sort ascending or descending. "
            "Click a third time to restore composition order."
        )
        header.sectionClicked.connect(self.sort_column)

        self.filter_widget = QWidget(parent)
        controls = QHBoxLayout(self.filter_widget)
        controls.setContentsMargins(0, 0, 0, 0)

        label = QLabel("Show:")
        self.status_filter = QComboBox()
        self.status_filter.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.status_filter.setMinimumContentsLength(20)
        self.status_filter.setAccessibleName(
            "Filter images by state"
        )
        label.setBuddy(self.status_filter)

        for text, value in (
            ("All images", ""),
            ("Ready", "Ready"),
            ("Partial", "Partial"),
            ("Blocked", "Blocked"),
            ("Inspecting", "Inspecting"),
        ):
            self.status_filter.addItem(text, value)

        controls.addWidget(label)
        controls.addWidget(self.status_filter)
        controls.addStretch()

        self.status_filter.currentIndexChanged.connect(
            self.apply_filter
        )
        self.verticalScrollBar().valueChanged.connect(
            self.queue_visible
        )
        owner.changed.connect(self.sync_counts)

        self.configure_reordering()

    def queue_visible(self, *_):
        if hasattr(self.owner, "thumbnail_timer"):
            self.owner.queue_thumbnails()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.queue_visible()

    def paths(self):
        if self._paths is None:
            self._paths = tuple(self.order)
        return self._paths

    def reindex(self):
        self.rank = {
            path: index
            for index, path in enumerate(self.order)
        }
        self._paths = None

    def current_path(self):
        index = self.currentIndex()
        if index.isValid():
            return index.siblingAtColumn(0).data(Qt.UserRole)
        return None

    def index_for_path(self, path):
        row = self.inventory_model.rows.get(path)
        if row is None:
            return QModelIndex()
        return self.presentation.mapFromSource(self.inventory_model.index(row, 0))

    def select_path(self, path):
        if path not in self.rank:
            return
        index = self.index_for_path(path)
        if not index.isValid():
            self.status_filter.setCurrentIndex(0)
            index = self.index_for_path(path)
        self.setCurrentIndex(index)
        self.scrollTo(index)

    def selected_paths(self):
        return [index.data(Qt.UserRole) for index in self.selectionModel().selectedRows()]

    def can_reorder(self):
        return (
            self.editable
            and not getattr(self.owner, "_initial_admission", False)
            and self.sort_kind == "composition"
            and not self.status_filter.currentData()
        )

    def configure_reordering(self):
        self.setDragDropMode(
            QAbstractItemView.InternalMove
            if self.can_reorder()
            else QAbstractItemView.NoDragDrop
        )
        self.setDefaultDropAction(Qt.MoveAction)

    def reorder(self, paths):
        paths = list(paths)

        if (
            len(paths) != len(self.order)
            or set(paths) != set(self.order)
        ):
            raise ValueError("Invalid composition order")

        self.sort_kind = "composition"
        self.sort_direction = Qt.AscendingOrder
        self.inventory_model.arrange(paths)
        self.update_sort_indicator()
        self.configure_reordering()
        self.order_changed.emit()


    def startDrag(self, supported_actions):
        """The inventory owns the move; Qt must not delete source rows."""
        from PySide6.QtGui import QDrag

        if not self.can_reorder() or not self.selected_paths():
            return

        indexes = self.selectedIndexes()

        if not indexes:
            return

        mime = self.model().mimeData(indexes)

        if mime is None:
            return

        drag = QDrag(self)
        drag.setMimeData(mime)

        # The custom dropEvent updates composition order directly.
        # Do not invoke QAbstractItemView.startDrag, whose successful
        # MoveAction cleanup can remove the already-reordered rows.
        drag.exec(Qt.MoveAction, Qt.MoveAction)

    def dropEvent(self, event):
        if (
            not self.can_reorder()
            or event.source() is not self
        ):
            event.ignore()
            return

        selected = set(self.selected_paths())

        if not selected:
            event.ignore()
            return

        moving = [
            path for path in self.order
            if path in selected
        ]
        remaining = [
            path for path in self.order
            if path not in selected
        ]

        point = event.position().toPoint()
        target = self.indexAt(point)

        if not target.isValid():
            index = len(remaining)
        else:
            path = target.siblingAtColumn(0).data(Qt.UserRole)

            if path in selected:
                event.ignore()
                return

            index = remaining.index(path)

            if point.y() > self.visualRect(target).center().y():
                index += 1

        self.reorder(
            remaining[:index] + moving + remaining[index:]
        )

        event.setDropAction(Qt.MoveAction)
        event.accept()

    def sort_column(self, column):
        kind = "filename" if column == 0 else "state"

        if self.sort_kind != kind:
            self.sort_kind = kind
            self.sort_direction = Qt.AscendingOrder
        elif self.sort_direction == Qt.AscendingOrder:
            self.sort_direction = Qt.DescendingOrder
        else:
            self.sort_kind = "composition"
            self.sort_direction = Qt.AscendingOrder

        self.sort_current()
        self.configure_reordering()

        if self.editable:
            self.owner.update_controls()

        self.queue_visible()

    def sort_current(self):
        self.inventory_model.arrange()
        self.update_sort_indicator()

    def update_sort_indicator(self):
        column = 1 if self.sort_kind == "state" else 0

        self.horizontalHeader().setSortIndicator(
            column, self.sort_direction
        )
        self.horizontalHeader().setSortIndicatorShown(
            self.sort_kind != "composition"
        )

    def refresh_row(self, path):
        model = self.inventory_model
        row = model.rows.get(path)
        if row is not None:
            model.dataChanged.emit(model.index(row, 0), model.index(row, 1))

    def sync_counts(self):
        ready, partial, blocked, pending = self.owner.preservation_counts()

        for index, label in enumerate((
            f"All images ({ready + partial + blocked + pending})",
            f"Ready ({ready})",
            f"Partial ({partial})",
            f"Blocked ({blocked})",
            f"Inspecting ({pending})",
        )):
            if self.status_filter.itemText(index) != label:
                self.status_filter.setItemText(index, label)

    def apply_filter(self, *_):
        self.presentation.setFilterFixedString(self.status_filter.currentData() or "")
        self.configure_reordering()

        if self.editable:
            self.owner.update_controls()

        self.queue_visible()

    def visible_paths(self):
        """Viewport-bounded traversal, including filtered inventories."""
        from kim_review_ui import visible_inventory_rows

        if not self.isVisible():
            return []
        return [
            self.presentation.index(row, 0).data(Qt.UserRole)
            for row in visible_inventory_rows(self, require_visible=True)
        ]


class InventoryAdmissionWorker(_AcknowledgedInventoryWorker):
    """Resolve admission identities with one outstanding GUI batch."""

    failed = Signal(str)

    def __init__(
        self, paths, existing_paths, *,
        limit=None, batch_size=128, collect_advisories=False, parent=None,
    ):
        super().__init__(parent)

        self.paths = tuple(paths)
        self.existing_paths = set(existing_paths)
        self.limit = limit
        self.batch_size = max(1, int(batch_size))
        self.advisory_observations = {} if collect_advisories else None

    @trace_span("admission.selection")
    def run(self):
        def source_key(path):
            info = os.stat(path)
            return info.st_dev, info.st_ino

        known_keys = None
        admitted = 0
        batch = []

        try:
            for input_path in self.paths:
                if self.isInterruptionRequested():
                    return

                if (
                    self.limit is not None
                    and admitted >= self.limit
                ):
                    break

                path = logical_absolute(input_path)

                if path in self.existing_paths:
                    continue

                if known_keys is None:
                    # A new spelling needs fresh physical identities. Exact
                    # logical duplicates never enter the selection again.
                    known_keys = set()
                    for existing in self.existing_paths:
                        if self.isInterruptionRequested():
                            return
                        try:
                            known_keys.add(source_key(existing))
                        except (OSError, ValueError):
                            continue

                try:
                    key = source_key(path)
                except (OSError, ValueError):
                    key = None

                if key is not None and key in known_keys:
                    continue

                self.existing_paths.add(path)

                if key is not None:
                    known_keys.add(key)

                if self.advisory_observations is not None:
                    from kim_source_advisories import source_advisories

                    cache = {}
                    source_advisories([path], cache)
                    if cache:
                        self.advisory_observations[path] = cache.popitem()

                batch.append(path)
                admitted += 1

                if len(batch) >= self.batch_size:
                    if not self.emit_batch(batch):
                        return

                    batch.clear()

            if batch:
                self.emit_batch(batch)

        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc))


class OrderedImages(QWidget):
    """One ordered selection with inspection and bounded asynchronous thumbnails.

    ordered_paths() is always display order. Pixel storage is capped at 64 small
    images; only visible rows and the requested preview source are decoded.
    """

    changed = Signal()
    inventory_changed = Signal()
    resized = Signal()
    idle = Signal()
    thumbnail_changed = Signal(str)

    def __init__(self, parent=None, *, mode='slideshow'):
        super().__init__(parent)
        self.mode = mode
        self.max_images = 200 if mode == 'slideshow' else None
        self.states = {}
        self.admission_tokens = {}
        self.advisories = None
        self.advisory_observations = {}
        self._effective_states = {}
        self._status_counts = {
            "Ready": 0, "Blocked": 0, "Inspecting": 0
        }
        self._eligible_paths = None
        self._preview_paths = None
        self.source_policy = None
        self.thumbnails = OrderedDict()
        self.thumbnail_placeholder = QIcon.fromTheme(
            "image-x-generic"
        )
        self.review_thumbnail_list = None
        self.preview_images = OrderedDict()
        self.composition_stream = CompositionPreviewStream(self)
        self.preview_requests = ()
        self.preview_request_size = QSize(1280, 720)
        self.preview_cache_sizes = {}
        self.preview_failure_sizes = {}
        self.active_preview_size = QSize()
        self.preview_items = {}
        self.loading_large_preview = False
        self.unavailable = set()
        self.admission_worker = None
        self._initial_admission = False
        self.admission_error = None
        self.worker = None
        self.thumbnail_worker = None
        self.stopped = False
        self.preview_path = ''
        self.animation_format = 'gif'
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        controls = QHBoxLayout()
        self.add_button = QPushButton('Add images…')
        self.remove_button = QPushButton('Remove from list')
        self.up_button = QPushButton('Move up')
        self.down_button = QPushButton('Move down')
        for button in (self.add_button, self.remove_button, self.up_button, self.down_button):
            controls.addWidget(button)
        controls.addStretch(1)
        layout.addLayout(controls)
        self.images = CreationInventory(self, self)
        self.images.setAccessibleName("Images in composition order")
        layout.addWidget(self.images.filter_widget)
        layout.addWidget(self.images)
        self.add_button.clicked.connect(self.choose_images)
        self.remove_button.clicked.connect(self.remove_images)
        self.up_button.clicked.connect(lambda: self.move_image(-1))
        self.down_button.clicked.connect(lambda: self.move_image(1))
        self.images.selectionModel().selectionChanged.connect(self.update_controls)
        self.images.order_changed.connect(self.order_updated)
        self.thumbnail_timer = QTimer(self)
        self.thumbnail_timer.setSingleShot(True)
        self.thumbnail_timer.setInterval(30)
        self.thumbnail_timer.timeout.connect(self.load_thumbnails)

        self.inspection_notify_timer = QTimer(self)
        self.inspection_notify_timer.setSingleShot(True)
        self.inspection_notify_timer.setInterval(60)
        self.inspection_notify_timer.timeout.connect(
            self.changed.emit
        )
        self.resize_image_list()
        self.update_controls()

    def ordered_paths(self):
        """Complete selected inventory in composition order."""
        return list(self.images.paths())

    def eligible_paths(self):
        """Only qualified sources, in composition order."""
        if self._eligible_paths is None:
            self._eligible_paths = tuple(
                path for path in self.images.paths()
                if self._effective_states.get(path) == "Ready"
            )
        return self._eligible_paths

    def preview_paths(self):
        """Illustrative inventory, excluding known blocked sources."""
        if self._preview_paths is None:
            self._preview_paths = tuple(
                path for path in self.images.paths()
                if self._effective_states.get(path) != "Blocked"
            )
        return self._preview_paths

    def exclusion_message(self):
        blocked = self.counts()[1]

        return (
            f"{blocked} blocked "
            f"{'image' if blocked == 1 else 'images'} "
            "will not be included in the output."
        ) if blocked else ""

    def _admit_batch(self, batch):
        worker = self.admission_worker

        try:
            if self.stopped or not batch:
                return

            added = []
            for path in batch:
                if path in self.admission_tokens:
                    continue
                if self.max_images is not None and len(self.admission_tokens) >= self.max_images:
                    break
                # Unique per admission so a late worker cannot update a re-added path.
                self.admission_tokens[path] = object()
                self.states[path] = ("Inspecting", "Checking image format", None)
                self._effective_states[path] = "Inspecting"
                added.append(path)

            if added:
                self._status_counts["Inspecting"] += len(added)
                self._eligible_paths = None
                self._preview_paths = None
                self.images.inventory_model.append(added)
                self.resize_image_list()
                self.update_controls()
                self.changed.emit()

        finally:
            if worker is not None:
                worker.acknowledge_batch()

    def _admission_finished(self):
        worker, self.admission_worker = (
            self.admission_worker, None
        )

        if worker is not None:
            worker.wait()
            worker.deleteLater()

        self._initial_admission = False

        if self.stopped:
            self.notify_idle()
            return

        membership_changed = (
            len(self.admission_tokens) != self._admission_initial_count
        )

        if membership_changed:
            if self.advisories is not None:
                for path, observation in worker.advisory_observations.items():
                    if path in self.admission_tokens:
                        self.advisory_observations[path] = observation
                        _, (_, record) = observation
                        if record is not None:
                            self.advisories[path] = record
            self.resize_image_list()
            self.images.sort_current()

        self.images.configure_reordering()
        self.update_controls()

        if membership_changed:
            self.inventory_changed.emit()
            self.queue_thumbnails()
            self.start_inspection()

        self.changed.emit()

        if self.admission_error:
            QMessageBox.warning(
                self,
                "Image admission",
                self.admission_error,
            )

    def add_initial_paths(self, paths):
        """Use the same asynchronous admission route as Add images."""
        self.add_paths(paths)

    def add_paths(self, paths):
        """Admit an ordered selection using one owned worker."""
        if (
            self.stopped
            or self._initial_admission
            or self.admission_worker is not None
        ):
            return

        pending = tuple(paths)

        if not pending:
            return

        self._initial_admission = True
        self.admission_error = None
        self._admission_initial_count = len(self.admission_tokens)
        self.images.configure_reordering()
        self.update_controls()
        self.changed.emit()

        def start_worker():
            if self.stopped:
                self._initial_admission = False
                self.notify_idle()
                return

            remaining = (
                max(0, self.max_images - len(self.admission_tokens))
                if self.max_images is not None
                else None
            )

            worker = InventoryAdmissionWorker(
                pending,
                self.admission_tokens.keys(),
                limit=remaining,
                collect_advisories=self.advisories is not None,
                parent=self,
            )

            self.admission_worker = worker

            worker.batch_ready.connect(self._admit_batch)
            worker.failed.connect(self._admission_failed)
            worker.finished.connect(self._admission_finished)
            worker.start()

        QTimer.singleShot(0, self, start_worker)

    def _admission_failed(self, message):
        self.admission_error = message

    def choose_images(self):
        paths = self.ordered_paths()
        initial = str(Path(paths[0]).parent) if paths else str(Path.home())
        paths = choose_images(
            self, initial,
            title='Add images for ' + ('video slideshow' if self.mode == 'slideshow' else 'animated image'),
            extensions=SLIDESHOW_EXTENSIONS if self.mode == 'slideshow' else CREATE_IMAGE_EXTENSIONS,
        )
        if paths:
            self.add_paths(paths)

    def remove_images(self):
        if self._initial_admission or self.stopped:
            return

        paths = self.images.selected_paths()
        if not paths:
            return
        self.images.inventory_model.remove(set(paths))

        for path in paths:
            if self.advisories is not None:
                self.advisories.pop(path, None)
                self.advisory_observations.pop(path, None)
            self._status_counts[self._effective_states.pop(path)] -= 1
            self.admission_tokens.pop(path, None)
            self.states.pop(path, None)
            self.thumbnails.pop(path, None)
            self.preview_images.pop(path, None)
            self.composition_stream.images.pop(path, None)
            self.composition_stream.completed.discard(path)
            self.composition_stream.qualified_sizes.pop(path, None)
            self.composition_stream.failed_sizes.pop(path, None)
            self.preview_cache_sizes.pop(path, None)
            self.preview_failure_sizes.pop(path, None)
            self.unavailable.discard(path)

        self.resize_image_list()
        self.order_updated(membership=True)

    def move_image(self, direction):
        selected = self.images.selected_paths()

        if len(selected) != 1 or not self.images.can_reorder():
            return

        path = selected[0]
        row = self.images.rank[path]
        destination = row + direction
        if 0 <= destination < len(self.admission_tokens):
            self.images.model().moveRows(
                QModelIndex(), row, 1, QModelIndex(),
                destination + 1 if direction > 0 else destination,
            )
            self.images.select_path(path)

    def use_expanding_image_list(self):
        """Fill an ordered-image pane without stretching its toolbar."""
        from PySide6.QtWidgets import QSizePolicy

        self._expand_image_list = True

        self.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Expanding,
        )

        self.images.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Expanding,
        )

        layout = self.layout()

        for index in range(layout.count()):
            item = layout.itemAt(index)

            layout.setStretch(
                index,
                1 if item.widget() is self.images else 0,
            )

        self.resize_image_list()

    def resize_image_list(self):
        if (
            self.mode == 'slideshow'
            or getattr(self, '_expand_image_list', False)
        ):
            self.images.setMaximumHeight(16777215)
            self.images.setMinimumHeight(180)
        else:
            self.images.setFixedHeight(
                12 + self.images.horizontalHeader().height()
                + min(4, max(1, len(self.admission_tokens))) * 79
            )
        self.resized.emit()

    def state(self, path):
        status, reason, details = self.states[path]

        if (
            status == "Ready"
            and self.mode == "animation"
            and self.animation_format == "apng"
        ):
            if details["frames"] != 1 or details["animated_png"]:
                return (
                    "Blocked",
                    "APNG needs single-frame sources",
                    details,
                )

        if status == "Ready" and self.source_policy is not None:
            problem = self.source_policy(path, details)

            if problem:
                return "Blocked", problem, details

        return status, reason, details

    def counts(self):
        return tuple(
            self._status_counts[status]
            for status in ("Ready", "Blocked", "Inspecting")
        )

    def preservation_state(self, path):
        """Return (classification, warnings) using shared kim_review_classification."""
        from kim_review_classification import BLOCKED, classify_preservation

        status, reason, _details = self.state(path)
        if status == "Blocked":
            return BLOCKED, (reason,) if reason else ()
        if status != "Ready":
            return status, ()
        record = (getattr(self, "advisories", None) or {}).get(path)
        warnings = (
            (record["warning"],)
            if isinstance(record, dict) and record.get("warning")
            else ()
        )
        return classify_preservation(blocked=False, warnings=warnings), warnings

    def preservation_counts(self):
        """Return independent (ready_full, partial, blocked, inspecting) counts."""
        ready, blocked, inspecting = self.counts()
        advisories = getattr(self, "advisories", None) or {}
        partial = sum(
            1
            for path, record in advisories.items()
            if isinstance(record, dict)
            and record.get("warning")
            and self._effective_states.get(path) == "Ready"
        )
        return max(0, ready - partial), partial, blocked, inspecting

    def thumbnail_status(self, path):
        status, reason, _ = self.state(path)

        if status == "Inspecting":
            return "Inspecting"

        if status == "Ready":
            if path in self.thumbnails:
                return "Ready"
            if path in self.unavailable:
                return "Ready · Preview unavailable"
            return "Inspecting"

        return status

    def thumbnail_icon(self, path):
        image = self.thumbnails.get(path)

        if image is not None and not image.isNull():
            return QIcon(QPixmap.fromImage(image))

        return self.thumbnail_placeholder

    def refresh_item(self, path):
        status, _, _ = self.state(path)
        previous = self._effective_states.get(path)

        if previous != status:
            if previous is not None:
                self._status_counts[previous] -= 1

            self._effective_states[path] = status
            self._status_counts[status] += 1
            self._eligible_paths = None

            if previous is None or "Blocked" in (previous, status):
                self._preview_paths = None

        self.images.refresh_row(path)

    def refresh_items(self):
        """Reclassify every source after an operation policy change."""
        self._effective_states.clear()
        self._status_counts = {
            "Ready": 0, "Blocked": 0, "Inspecting": 0
        }
        self._eligible_paths = None
        self._preview_paths = None

        self.images.setUpdatesEnabled(False)
        try:
            for path in self.admission_tokens:
                self.refresh_item(path)

            if self.images.sort_kind == "state":
                self.images.sort_current()
        finally:
            self.images.setUpdatesEnabled(True)

        self.order_updated()

    def order_updated(self, *, membership=False):
        self._eligible_paths = None
        self._preview_paths = None
        self.update_controls()
        self.queue_thumbnails()

        if membership:
            self.inventory_changed.emit()

        self.changed.emit()

    def update_controls(self):
        selected = self.images.selected_paths()
        count = len(self.admission_tokens)

        admitting = self._initial_admission
        self.remove_button.setEnabled(
            bool(selected) and not admitting
        )
        reorder = (
            len(selected) == 1 and self.images.can_reorder()
        )

        row = self.images.rank[selected[0]] if reorder else -1

        self.up_button.setEnabled(reorder and row > 0)
        self.down_button.setEnabled(
            reorder and row < count - 1
        )
        self.add_button.setEnabled(
            not admitting
            and not self.stopped
            and (
                self.max_images is None
                or count < self.max_images
            )
        )

    def start_inspection(self):
        if self.stopped or self.worker is not None or not self.counts()[2]:
            return
        paths = [p for p in self.images.paths() if self.states[p][0] == 'Inspecting']
        if not paths:
            return
        self.inspection_items = {path: self.admission_tokens[path] for path in paths}
        self.worker = ImageSourceInspector(paths, self, self.mode)
        self.worker.batch_ready.connect(self._admit_inspection_batch)
        self.worker.finished.connect(self.inspection_finished)
        self.worker.start()

    def _admit_inspection_batch(self, batch):
        worker = self.worker
        if worker is None or self.sender() is not worker:
            return
        try:
            for result in batch:
                self.inspection_result(*result)
        finally:
            worker.acknowledge_batch()

    def inspection_result(self, path, status, reason, details):
        if (self.stopped or path not in self.states or self.states[path][0] != 'Inspecting'
                or self.admission_tokens[path] is not self.inspection_items.get(path)):
            return
        self.states[path] = (status, reason, details)
        self.refresh_item(path)

        if not self.inspection_notify_timer.isActive():
            self.inspection_notify_timer.start()

        self.queue_thumbnails()

    def inspection_finished(self):
        worker, self.worker = self.worker, None
        worker.wait()
        worker.deleteLater()
        if self.stopped:
            self.notify_idle()
        else:
            self.start_inspection()
            self.inspection_notify_timer.stop()

            if self.worker is None and self.images.sort_kind == "state":
                self.images.sort_current()

            self.changed.emit()

    def validate_sources(self):
        """Requalify ready sources without silently changing a plan."""
        if (
            self.admission_worker is not None
            or self._initial_admission
            or self.worker is not None
            or self.counts()[2]
        ):
            return False

        eligible = self.eligible_paths()

        if not eligible:
            return False

        unchanged = True

        for path in eligible:
            details = self.states[path][2]

            try:
                if details is None or identity(path) != details["stamp"]:
                    raise ValueError(
                        "Source changed; return to settings"
                    )
            except (OSError, ValueError) as exc:
                self.states[path] = ("Blocked", str(exc), None)
                self.refresh_item(path)
                self.thumbnail_changed.emit(path)
                unchanged = False

        if not unchanged:
            self.changed.emit()

        return unchanged

    def queue_thumbnails(self, *_):
        if (
            not self.stopped
            and not self.thumbnail_timer.isActive()
        ):
            self.thumbnail_timer.start()

    def visible_thumbnail_paths(self):
        inventory = self.review_thumbnail_list

        if inventory is None:
            inventory = self.images

        visible = inventory.visible_paths()

        if self.review_thumbnail_list is None:
            provider = getattr(
                self, "additional_visible_paths", None
            )

            if provider is not None:
                visible = list(dict.fromkeys(
                    [*provider(), *visible]
                ))

        return visible

    def request_preview(self, path):
        self.preview_path = path

        self.request_preview_images(
            [path] if path else [],
            QSize(1280, 720),
        )

    def request_preview_images(self, paths, size):
        """Request protected preview pixels within a shared budget."""
        import math

        requested = tuple(
            path for path in dict.fromkeys(paths)
            if path in self.admission_tokens
        )[:40]

        def resolution_bucket(value, minimum):
            return min(
                1280,
                ((max(minimum, value) + 63) // 64) * 64,
            )

        width = resolution_bucket(size.width(), 192)
        height = resolution_bucket(size.height(), 140)

        maximum_pixels = 8 * 1024 * 1024

        factor = min(
            1.0,
            math.sqrt(
                maximum_pixels
                / max(1, len(requested) * width * height)
            ),
        )

        size = QSize(
            max(1, int(width * factor)),
            max(1, int(height * factor)),
        )

        if (
            requested == self.preview_requests
            and size == self.preview_request_size
        ):
            return

        self.preview_requests = requested
        self.preview_request_size = size

        active = set(requested)

        for path in tuple(self.preview_images):
            if path not in active:
                self.preview_images.pop(path, None)
                self.preview_cache_sizes.pop(path, None)

        for path in tuple(self.preview_failure_sizes):
            if path not in active:
                self.preview_failure_sizes.pop(path, None)

        self.queue_thumbnails()

    def preview_image(self, path):
        image = self.preview_images.get(path)

        if image is not None and not image.isNull():
            return image

        return self.thumbnails.get(path)

    def preview_is_unavailable(self, path):
        if self.preview_image(path) is not None:
            return False

        return (
            path in self.unavailable
            and self.preview_failure_sizes.get(path)
                == self.preview_request_size
        )

    def needs_large_preview(self, path):
        if (
            path not in self.admission_tokens
            or self.state(path)[0] != "Ready"
        ):
            return False

        size = self.preview_request_size

        if self.preview_failure_sizes.get(path) == size:
            return False

        cached = self.preview_cache_sizes.get(path)

        return not (
            path in self.preview_images
            and cached is not None
            and cached.width() >= size.width()
            and cached.height() >= size.height()
        )

    def load_thumbnails(self):
        if self.stopped or self.thumbnail_worker is not None:
            return

        self.loading_large_preview = False
        visible = self.visible_thumbnail_paths()

        # Keep currently visible cached entries recent.
        for path in visible:
            if path in self.thumbnails:
                self.thumbnails.move_to_end(path)
        paths = []
        for path in dict.fromkeys([self.preview_path, *visible]):
            if path not in self.admission_tokens or path in self.unavailable or path in self.thumbnails:
                continue
            if self.state(path)[0] == 'Ready':
                paths.append(path)
        if paths:
            self.thumbnail_items = {path: self.admission_tokens[path] for path in paths[:8]}
            self.thumbnail_worker = ThumbnailWorker(paths[:8], QSize(192, 140), self)
            start_thumbnail_worker(self.thumbnail_worker, self.receive_thumbnail, self.thumbnails_finished)
            return

        requested = [
            path for path in self.preview_requests
            if self.needs_large_preview(path)
        ][:4]

        if requested:
            self.loading_large_preview = True

            self.active_preview_size = QSize(
                self.preview_request_size
            )

            self.preview_items = {
                path: self.admission_tokens[path]
                for path in requested
            }

            self.thumbnail_worker = ThumbnailWorker(
                requested,
                self.active_preview_size,
                self,
            )

            start_thumbnail_worker(
                self.thumbnail_worker,
                self.receive_large_preview,
                self.thumbnails_finished,
            )

            return


    @trace_span("preview.creation.deliver", detail=False)
    def receive_large_preview(self, path, image, stamp):
        if (
            self.stopped
            or path not in self.admission_tokens
            or self.states[path][0] != 'Ready'
            or self.admission_tokens[path] is not self.preview_items.get(path)
        ):
            return

        if (
            path not in self.preview_requests
            or self.active_preview_size != self.preview_request_size
        ):
            return

        details = self.states[path][2]

        try:
            unchanged = (
                details is not None
                and identity(path) == details['stamp']
            )
        except (OSError, ValueError):
            unchanged = False

        if not unchanged:
            self.states[path] = (
                'Blocked',
                'Source changed; remove and add it again',
                None
            )
            self.preview_images.pop(path, None)
            self.preview_cache_sizes.pop(path, None)
            self.preview_failure_sizes[path] = QSize(
                self.active_preview_size
            )
            self.refresh_item(path)
            self.changed.emit()
        elif image.isNull() or stamp != details['stamp']:
            self.preview_failure_sizes[path] = QSize(
                self.active_preview_size
            )
        else:
            self.preview_images[path] = image
            trace_milestone("gui.first_preview_ready")
            self.preview_images.move_to_end(path)

            self.preview_cache_sizes[path] = QSize(
                self.active_preview_size
            )

            self.preview_failure_sizes.pop(path, None)

            # The same protected, auto-oriented pixels qualify for the
            # inventory when the preview was requested at sufficient size.
            if (path not in self.thumbnails
                    and self.active_preview_size.width() >= 192
                    and self.active_preview_size.height() >= 140):
                thumbnail = image.scaled(
                    QSize(192, 140), Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
                self.unavailable.discard(path)
                self.cache_thumbnail(path, thumbnail)

        self.thumbnail_changed.emit(path)

    def receive_thumbnail(self, path, image, stamp):
        if (self.stopped or path not in self.admission_tokens or self.states[path][0] != 'Ready'
                or self.admission_tokens[path] is not self.thumbnail_items.get(path)):
            return
        details = self.states[path][2]
        try:
            unchanged = details is not None and identity(path) == details['stamp']
        except (OSError, ValueError):
            unchanged = False
        if not unchanged:
            self.states[path] = ('Blocked', 'Source changed; remove and add it again', None)
            self.unavailable.add(path)
            self.refresh_item(path)
            self.changed.emit()
        elif image.isNull() or stamp != details['stamp']:
            self.unavailable.add(path)
            self.refresh_item(path)
        else:
            self.cache_thumbnail(path, image)

        self.thumbnail_changed.emit(path)

    def cache_thumbnail(self, path, image):
        self.thumbnails[path] = image
        self.thumbnails.move_to_end(path)
        self.refresh_item(path)

        while len(self.thumbnails) > 64:
            old_path, _ = self.thumbnails.popitem(last=False)

            if old_path in self.admission_tokens:
                self.refresh_item(old_path)
                self.thumbnail_changed.emit(old_path)

    def thumbnails_finished(self):
        worker, self.thumbnail_worker = self.thumbnail_worker, None
        worker.wait()
        worker.deleteLater()
        if self.stopped:
            self.notify_idle()
        else:
            self.queue_thumbnails()

    def stop(self):
        self.stopped = True
        self.thumbnail_timer.stop()
        self.inspection_notify_timer.stop()
        for worker in (self.admission_worker, self.worker, self.thumbnail_worker):
            if worker is not None:
                worker.requestInterruption()
        self.notify_idle()

    def notify_idle(self):
        if (
            not self._initial_admission
            and self.admission_worker is None
            and self.worker is None
            and self.thumbnail_worker is None
        ):
            self.idle.emit()


from PySide6.QtWidgets import (
    QStyledItemDelegate, QPlainTextEdit,
)


class CreationCaptionModel(QAbstractTableModel):
    """Shared ordered caption inventory without per-row widgets."""

    def __init__(self, owner, default_caption, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.default_caption = default_caption
        self.paths = ()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.paths)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 2

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None

        if orientation == Qt.Horizontal:
            return ("Image", "Caption")[section]

        return section + 1

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None

        path = self.paths[index.row()]

        if index.column() == 0:
            if role == Qt.ToolTipRole:
                return path
            if role in (Qt.DisplayRole, Qt.EditRole):
                return Path(path).name

        if index.column() == 1:
            if role in (
                Qt.DisplayRole,
                Qt.EditRole,
                Qt.ToolTipRole,
            ):
                return self.owner.captions_by_path.get(
                    path,
                    self.default_caption(path),
                )

        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags

        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable

        if index.column() == 1:
            flags |= Qt.ItemIsEditable

        return flags

    def setData(self, index, value, role=Qt.EditRole):
        if (
            role != Qt.EditRole
            or not index.isValid()
            or index.column() != 1
        ):
            return False

        path = self.paths[index.row()]

        self.owner.caption_changed(path, str(value))

        self.dataChanged.emit(
            index,
            index,
            [
                Qt.DisplayRole,
                Qt.EditRole,
                Qt.ToolTipRole,
            ],
        )

        return True

    def set_paths(self, paths):
        paths = tuple(paths)

        if paths == self.paths:
            return False

        self.beginResetModel()
        self.paths = paths
        self.endResetModel()

        return True


class CreationCaptionDelegate(QStyledItemDelegate):
    """Create a multiline editor only during active editing."""

    def createEditor(self, parent, option, index):
        editor = QPlainTextEdit(parent)
        editor.setTabChangesFocus(True)
        return editor

    def setEditorData(self, editor, index):
        editor.setPlainText(
            index.data(Qt.EditRole) or ""
        )

    def setModelData(self, editor, model, index):
        model.setData(
            index,
            editor.toPlainText(),
            Qt.EditRole,
        )


class CreationCaptionView(QTableView):
    """Shared Album/Gallery caption editing interface."""

    def __init__(self, owner, *, filename_default=False):
        super().__init__(owner)

        self.caption_model = CreationCaptionModel(
            owner,
            (lambda path: Path(path).name)
            if filename_default
            else (lambda path: ""),
            self,
        )

        self.setModel(self.caption_model)

        self.setItemDelegateForColumn(
            1,
            CreationCaptionDelegate(self),
        )

        self.horizontalHeader().setSectionResizeMode(
            QHeaderView.Stretch
        )

        self.verticalHeader().setDefaultSectionSize(36)
        self.setAlternatingRowColors(True)
        self.setMinimumHeight(100)
        self.setWordWrap(False)

        self.setAccessibleName(
            "Per-image captions"
        )

    def set_paths(self, paths):
        return self.caption_model.set_paths(paths)


class OrderedImageDialog(QDialog):
    """Delay closing until the owned inspection/thumbnail threads have stopped."""

    finish_result = None

    def add_source_notice(self, layout):
        self.source_notice = SourceAdvisoryNotice(self)
        layout.addWidget(self.source_notice)
        self.ordered.advisories = {}

        def show_admitted_advisories():
            records = self.ordered.advisories
            paths = sorted(records, key=self.ordered.images.rank.__getitem__)
            self.source_notice.show_records([records[path] for path in paths])

        self.ordered.inventory_changed.connect(show_admitted_advisories)
        self.ordered.images.order_changed.connect(show_admitted_advisories)

    def bind_creation_updates(self, update):
        """Coalesce inspection notifications into bounded UI updates."""
        from PySide6.QtCore import QTimer

        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(35)
        timer.timeout.connect(update)

        self._creation_update_timer = timer

        def schedule(*_):
            if getattr(self, "finish_result", None) is not None:
                return

            if hasattr(self, "create"):
                self.create.setEnabled(False)

            if not timer.isActive():
                timer.start()

        self.ordered.changed.connect(schedule)

    def creation_selection_status(self):
        """Return the common inventory and readiness observations."""
        paths = self.ordered.images.paths()
        ready, blocked, pending = self.ordered.counts()

        if (
            self.ordered.worker is not None
            or getattr(self.ordered, "admission_worker", None) is not None
            or getattr(self.ordered, "_initial_admission", False)
        ) and not pending:
            pending = 1

        return paths, ready, blocked, pending

    def set_creation_review_preview(self, widget):
        self._creation_review_preview = widget

    def creation_review_pixmap(self):
        from PySide6.QtGui import QPixmap

        widget = getattr(
            self, "_creation_review_preview", None
        )

        if widget is None:
            widget = getattr(self, "preview", None)

        if widget is None:
            return QPixmap()

        getter = getattr(widget, "pixmap", None)

        if callable(getter):
            pixmap = getter()

            if pixmap is not None and not pixmap.isNull():
                return QPixmap(pixmap)

        # ImageCanvas owns its painted image rather than
        # exposing QLabel.pixmap().
        if widget.isVisible():
            return widget.grab()

        return QPixmap()

    def configure_creation_renderer(self, renderer):
        """Register the operation-specific reusable renderer."""
        self._creation_renderer = renderer

    def render_creation_preview(self, target):
        renderer = getattr(self, "_creation_renderer", None)

        if renderer is None:
            return False

        renderer(target)
        return True

    def render_preview_method(self, target):
        """Render a QLabel-based operation directly at target size.

        Existing renderers retain their specialized geometry,
        settings and shared preview requests.
        """
        original = self.preview

        try:
            self.preview = target
            self.update_preview()
        finally:
            self.preview = original

    def creation_stream(self, paths, width, height, key=None):
        stream = self.ordered.composition_stream

        stream.configure(
            paths,
            width,
            height,
            key,
        )

        stream.advance()
        return stream

    def configure_responsive_preview(self, widget, update):
        """Schedule bounded rendering when a creation preview resizes."""
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QSizePolicy

        self._responsive_preview = widget
        self.set_creation_review_preview(widget)

        if (
            widget is getattr(self, "preview", None)
            and callable(getattr(self, "update_preview", None))
        ):
            self.configure_creation_renderer(
                self.render_preview_method
            )

        widget.setMinimumWidth(0)
        widget.setSizePolicy(
            QSizePolicy.Ignored,
            QSizePolicy.Ignored,
        )

        self._creation_preview_timer = QTimer(self)
        self._creation_preview_timer.setSingleShot(True)
        self._creation_preview_timer.timeout.connect(update)

        widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent

        if (
            watched is getattr(self, "_responsive_preview", None)
            and event.type() == QEvent.Resize
        ):
            self._creation_preview_timer.start(80)

        return super().eventFilter(watched, event)

    def prepare_composition_preview(self, paths, width, height):
        self.ordered.request_preview_images(
            paths,
            QSize(
                max(192, int(width)),
                max(140, int(height)),
            ),
        )

    def schedule_creation_preview(self, *_):
        """Coalesce thumbnail completion and preview repaint requests."""
        if getattr(self, "_creation_review_active", False):
            return

        timer = getattr(
            self,
            "_creation_preview_timer",
            None,
        )

        if timer is not None and not timer.isActive():
            timer.start(35)

    @staticmethod
    def preview_page_geometry(widget, page_width, page_height):
        """Fit a real page aspect ratio into the available preview."""
        width, height = OrderedImageDialog.preview_canvas_size(
            widget
        )

        aspect = page_width / page_height

        fitted_width = min(
            width,
            max(1, int(height * aspect)),
        )

        fitted_height = max(
            1,
            int(fitted_width / aspect),
        )

        return fitted_width, fitted_height

    @staticmethod
    def preview_canvas_size(widget):
        """Return a bounded canvas that fits its actual widget."""
        rect = widget.contentsRect()

        return (
            min(1600, max(1, rect.width() - 8)),
            min(1200, max(1, rect.height() - 8)),
        )

    @staticmethod
    def paint_fitted_thumbnail(painter, thumbnail, cell):
        """Paint a cached image without distorting its aspect ratio."""
        if thumbnail is None or thumbnail.isNull():
            return False

        if cell.width() <= 0 or cell.height() <= 0:
            return False

        scale = min(
            cell.width() / thumbnail.width(),
            cell.height() / thumbnail.height(),
        )

        width = thumbnail.width() * scale
        height = thumbnail.height() * scale

        target = QRectF(
            cell.center().x() - width / 2,
            cell.center().y() - height / 2,
            width,
            height,
        )

        painter.drawImage(target, thumbnail)

        return True

    def creation_splitter_layout(self):
        """Create the common ordered-images and settings panes."""
        from PySide6.QtWidgets import QSplitter

        outer = QVBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        outer.addWidget(splitter, 1)

        panes = []
        for index in range(2):
            pane = QWidget()
            layout = QVBoxLayout(pane)

            layout.setContentsMargins(
                0 if index == 0 else 8,
                0,
                8 if index == 0 else 0,
                0,
            )

            layout.setSpacing(8)
            splitter.addWidget(pane)
            panes.append(layout)

        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([440, 660])
        return outer, splitter, panes[0], panes[1]

    def update_creation_readiness(
        self,
        extensions=(),
        validate_settings=None,
        *,
        directory_target=None,
    ):
        paths, ready, blocked, pending = (
            self.creation_selection_status()
        )

        count = len(paths)
        noun = "image" if count == 1 else "images"

        count_widget = getattr(self, "count", None)

        if count_widget is None:
            count_widget = self.selection_status

        count_widget.setText(
            f"{count} selected {noun}"
            + (
                f" · {ready} ready · "
                f"{blocked} blocked · {pending} inspecting"
                if blocked or pending
                else ""
            )
        )

        problem = ""
        valid = True
        self.displayed_target = None

        if pending:
            self.status.setText("Inspecting selected images…")
            self.status.setVisible(True)
            self.create.setEnabled(False)
            return

        try:
            if directory_target is not None:
                candidate, collision = directory_target()

                if collision:
                    problem = (
                        "Folder already exists. Proposed name: "
                        + candidate.name
                    )

            else:
                requested, candidate = creation_output(
                    self.output.text(),
                    extensions,
                    paths,
                )

                if requested != candidate:
                    problem = (
                        "Output exists. Proposed filename: "
                        + str(candidate)
                    )

            if validate_settings is not None:
                validate_settings()

            self.displayed_target = str(candidate)

        except (OSError, ValueError) as exc:
            problem = str(exc)
            valid = False

        if not ready:
            problem = "No eligible images."
        elif blocked:
            problem = "\n".join(filter(None, (
                problem, self.ordered.exclusion_message()
            )))

        self.status.setText(problem)
        self.status.setVisible(bool(problem))

        self.create.setEnabled(
            valid
            and bool(ready)
            and not pending
        )

    def approve_creation_target(self):
        previous_target = getattr(self, 'displayed_target', None)
        self.update_controls()

        if not self.create.isEnabled() or not self.ordered.validate_sources():
            return None

        current_target = getattr(self, 'displayed_target', None)

        if not current_target:
            return None

        if current_target != previous_target:
            self.status.setText(
                f'Destination changed. Review the new filename, then Create: '
                f'{current_target}'
            )
            return None

        return current_target

    def review_creation_file(
        self, action, target, extensions, details=(),
        *, directory_output=False, frozen_settings=None
    ):
        from PySide6.QtWidgets import (
            QDialog,
            QFormLayout,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QSizePolicy,
            QSplitter,
            QVBoxLayout,
            QWidget,
        )
        from PySide6.QtGui import QIcon, QPixmap
        from kim_review_ui import (
            DestinationControls, DestinationReviewLifecycle,
            review_title, review_buttons,
        )

        selected_paths = self.ordered.images.paths()
        paths = self.ordered.eligible_paths()

        if not paths or not self.ordered.validate_sources():
            return None

        dialog = QDialog(self)
        dialog.setWindowTitle(review_title(action))
        dialog.resize(1100, 720)
        layout = QVBoxLayout(dialog)

        layout.addWidget(QLabel(
            'Review the image order and planned output.'
        ))

        excluded = QLabel(self.ordered.exclusion_message())
        excluded.setWordWrap(True)
        excluded.setVisible(bool(excluded.text()))
        layout.addWidget(excluded)

        images = CreationInventory(
            self.ordered, dialog, editable=False
        )
        images.setAccessibleName(
            "Reviewed images and excluded sources"
        )

        images.inventory_model.append(selected_paths)

        images.sync_counts()

        def refresh_review_thumbnail(path):
            images.refresh_row(path)


        review_splitter = QSplitter(Qt.Horizontal, dialog)
        review_splitter.setChildrenCollapsible(False)

        images.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Expanding,
        )

        images.setMinimumHeight(220)
        images.setMaximumHeight(16777215)

        inventory_panel = QWidget(dialog)
        inventory_layout = QVBoxLayout(inventory_panel)
        inventory_layout.setContentsMargins(0, 0, 0, 0)
        inventory_layout.addWidget(images.filter_widget)
        inventory_layout.addWidget(images, 1)
        review_splitter.addWidget(inventory_panel)

        from PySide6.QtCore import QEvent, QTimer, QObject

        right_panel = QWidget(dialog)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(8, 0, 0, 0)

        summary_form = QFormLayout()

        gallery_mode = hasattr(
            self, "gallery_scroll"
        )

        if gallery_mode:
            summary_form.setFieldGrowthPolicy(
                QFormLayout.AllNonFixedFieldsGrow
            )

        for label, value in details:
            field = QLabel(str(value))
            field.setWordWrap(True)
            field.setTextInteractionFlags(
                Qt.TextSelectableByMouse
            )
            if gallery_mode:
                field.setTextFormat(Qt.PlainText)
                field.setSizePolicy(
                    QSizePolicy.Expanding,
                    QSizePolicy.Preferred,
                )
                field.setMinimumWidth(
                    field.fontMetrics().horizontalAdvance(
                        str(value)
                    ) + 8
                ) if label == "Resolution:" else None

            summary_form.addRow(label, field)

        right_layout.addLayout(summary_form)

        preview_heading = QLabel("Output preview")
        right_layout.addWidget(preview_heading)

        review_preview = QLabel(right_panel)

        review_preview.setAlignment(Qt.AlignCenter)
        review_preview.setMinimumSize(180, 180)
        review_preview.setSizePolicy(
            QSizePolicy.Ignored,
            QSizePolicy.Ignored,
        )

        review_preview.setAccessibleName(
            "Configured output preview"
        )

        if gallery_mode:
            from PySide6.QtWidgets import QScrollBar

            self._gallery_review_status = QLabel(
                right_panel
            )

            right_layout.addWidget(
                self._gallery_review_status
            )

            gallery_review_row = QHBoxLayout()
            gallery_review_row.setSpacing(2)

            review_preview.setAlignment(
                Qt.AlignTop | Qt.AlignLeft
            )

            gallery_review_row.addWidget(
                review_preview, 1
            )

            self._gallery_review_scroll = QScrollBar(
                Qt.Vertical, right_panel
            )

            self._gallery_review_scroll.setAccessibleName(
                "Review gallery preview position"
            )

            gallery_review_row.addWidget(
                self._gallery_review_scroll
            )

            right_layout.addLayout(
                gallery_review_row, 1
            )

        else:
            right_layout.addWidget(review_preview, 1)

        review_timer = QTimer(dialog)
        review_timer.setSingleShot(True)
        review_timer.setInterval(60)

        selected_source_mode = bool(
            getattr(self, "tiff", False)
        )

        class ReviewResizeFilter(QObject):
            def eventFilter(filter_self, watched, event):
                if event.type() == QEvent.Resize:
                    review_timer.start()
                    self.ordered.queue_thumbnails()

                elif (
                    gallery_mode
                    and watched is review_preview
                    and event.type() == QEvent.Wheel
                ):
                    scroll = self._gallery_review_scroll
                    delta = event.angleDelta().y()

                    if delta:
                        steps = max(
                            1, abs(delta) // 120
                        )

                        scroll.setValue(
                            scroll.value()
                            + (
                                -steps
                                if delta > 0
                                else steps
                            ) * scroll.singleStep()
                        )

                        event.accept()
                        return True

                return False

        resize_filter = ReviewResizeFilter(dialog)
        review_preview.installEventFilter(resize_filter)
        images.viewport().installEventFilter(resize_filter)

        def render_review(*_):
            if selected_source_mode:
                path = images.current_path() or paths[0]

                if path not in paths:
                    review_preview.setText(
                        "Blocked: " + self.ordered.state(path)[1]
                    )
                    return

                row = paths.index(path)
                width, height = self.preview_canvas_size(
                    review_preview
                )

                self.prepare_composition_preview(
                    [path], width * 2, height * 2
                )

                details = self.ordered.states[path][2]

                description = (
                    f"Source {row + 1} of {len(paths)}"
                    f" · {Path(path).name}"
                )

                if details:
                    description += (
                        f" · {details['width']} × "
                        f"{details['height']} px"
                    )

                if row == 0:
                    description += " · First source"

                preview_heading.setText(description)

                image = self.ordered.preview_image(path)

                if image is None or image.isNull():
                    review_preview.setText(
                        "Preview unavailable"
                        if self.ordered.preview_is_unavailable(path)
                        else "Loading preview…"
                    )
                    return

                review_preview.setPixmap(
                    QPixmap.fromImage(image).scaled(
                        QSize(width, height),
                        Qt.KeepAspectRatio,
                        Qt.SmoothTransformation,
                    )
                )

            elif self.render_creation_preview(review_preview):
                preview_heading.setText(
                    getattr(
                        self,
                        "_creation_preview_heading",
                        "Output layout preview",
                    )
                )

            else:
                # Playback-specific consumers retain their
                # qualified source pixels and frame geometry.
                pixmap = self.creation_review_pixmap()

                if not pixmap.isNull():
                    review_preview.setPixmap(
                        pixmap.scaled(
                            review_preview.contentsRect().size(),
                            Qt.KeepAspectRatio,
                            Qt.SmoothTransformation,
                        )
                    )
                else:
                    review_preview.setText(
                        "Preview unavailable"
                    )

        review_timer.timeout.connect(render_review)

        def schedule_review(*_):
            if not review_timer.isActive():
                review_timer.start()

        self.ordered.thumbnail_changed.connect(
            schedule_review
        )

        images.selectionModel().currentChanged.connect(schedule_review)
        images.selectionModel().currentChanged.connect(
            self.ordered.queue_thumbnails
        )

        if gallery_mode:
            self._gallery_review_scroll.valueChanged.connect(
                schedule_review
            )

        images.select_path(paths[0])

        review_timer.start()

        review_splitter.addWidget(right_panel)
        review_splitter.setStretchFactor(0, 2)
        review_splitter.setStretchFactor(1, 3)
        review_splitter.setSizes([420, 630])

        layout.addWidget(review_splitter, 1)

        review_notice = SourceAdvisoryNotice(dialog)
        review_notice.show_records([
            self.ordered.advisories[path]
            for path in paths
            if path in self.ordered.advisories
        ])
        layout.addWidget(review_notice)


        form = QFormLayout()

        filename = QLineEdit(Path(target).name)
        from kim_review_ui import style_read_only_field

        if directory_output:
            filename.setAccessibleName("Output folder name")
            filename.setPlaceholderText("Enter an output folder name")
        else:
            style_read_only_field(filename)
        filename.setToolTip(filename.text())
        form.addRow(
            'Folder name:' if directory_output else 'Filename:',
            filename,
        )
        layout.addLayout(form)

        layout.addWidget(QLabel('Originals are not being changed.'))
        destination_controls = DestinationControls(
            str(Path(target).parent),
            str(Path(target).parent),
            'Choose output directory',
            editable=False,
            allow_beside=False,
            parent=dialog,
            preserve_alias=True,
        )
        directory = destination_controls.entry
        layout.addWidget(destination_controls)

        status = QLabel()
        status.setWordWrap(True)
        status.setTextFormat(Qt.PlainText)
        layout.addWidget(status)

        approved = None
        reviewed_plan = None

        def validate():
            nonlocal reviewed_plan

            if (
                self.ordered.images.paths() != selected_paths
                or self.ordered.eligible_paths() != paths
            ):
                status.setText(
                    "Source eligibility changed. Return to settings."
                )
                apply.setEnabled(False)
                return None

            try:
                if directory_output:
                    from kim_process import validate_publication_component

                    validate_publication_component(
                        filename.text(), error_type=ValueError
                    )

                    from kim_destination import validate_shared_directory

                    parent = Path(
                        validate_shared_directory(
                            directory.text(),
                            preserve_alias=True,
                        )
                    )

                    if (
                        not parent.is_dir()
                        or not os.access(parent, os.W_OK | os.X_OK)
                    ):
                        raise ValueError(
                            'Choose an existing writable parent directory.'
                        )

                    candidate = parent / filename.text()
                    requested = candidate

                    if os.path.lexists(candidate):
                        raise ValueError(
                            'The destination path already exists. '
                            'Choose another folder name or location.'
                        )
                else:
                    requested, candidate = creation_output(
                        str(Path(directory.text()) / filename.text()),
                        extensions, selected_paths,
                    )
                if requested != candidate:
                    raise ValueError(
                        'Output already exists. Change the destination '
                        'or return to settings.'
                    )
                from kim_composition import (
                    freeze_composition,
                    verify_composition,
                )

                if (
                    reviewed_plan is None
                    or reviewed_plan["target"] != str(candidate)
                ):
                    observations = {
                        path: self.ordered.states[path][2]["stamp"]
                        for path in paths
                    }
                    geometry_observations = {
                        path: self.ordered.states[path][2]
                        for path in paths
                    }
                    from kim_source_advisories import advisory_warnings_by_source
                    advisories = advisory_warnings_by_source(
                        getattr(getattr(self, "source_notice", None), "records", ())
                    )

                    reviewed_plan = freeze_composition(
                        paths,
                        candidate,
                        observations=observations,
                        geometry_observations=geometry_observations,
                        advisories=advisories,
                    )

                    if directory_output:
                        reviewed_plan["output_kind"] = "directory"

                    if frozen_settings is not None:
                        from copy import deepcopy

                        reviewed_plan["settings"] = deepcopy(
                            frozen_settings
                        )
                else:
                    verify_composition(reviewed_plan)

                status.clear()
                from kim_review_ui import set_review_actionable

                set_review_actionable(apply, True)
                return str(candidate)
            except (OSError, ValueError) as exc:
                status.setText(str(exc))
                apply.setEnabled(False)
                return None

        def approve():
            nonlocal approved
            if destination_lifecycle.dirty:
                return
            candidate = validate()
            if candidate is None:
                return
            if (
                self.ordered.images.paths() != selected_paths
                or self.ordered.eligible_paths() != paths
                or not self.ordered.validate_sources()
                or self.ordered.eligible_paths() != paths
            ):
                status.setText(
                    'Source images changed. Return to settings.'
                )
                apply.setEnabled(False)
                return
            approved = (
                reviewed_plan
            )
            dialog.accept()


        footer = QHBoxLayout()
        apply, _, _ = review_buttons(
            footer, approve, dialog.reject,
            back=lambda: dialog.done(131),
        )
        layout.addLayout(footer)
        def destination_failed(message):
            status.setText(message)
            apply.setEnabled(False)

        def invalidate_destination():
            apply.setEnabled(False)

        def replan_destination(*_):
            return validate() is not None

        destination_lifecycle = DestinationReviewLifecycle(
            destination_controls,
            dialog,
            invalidate=invalidate_destination,
            replan=replan_destination,
            unchanged=replan_destination,
        )
        destination_controls.validation_failed.connect(
            destination_failed
        )

        if directory_output:
            filename.textChanged.connect(
                lambda value: filename.setToolTip(value)
            )
            filename.textChanged.connect(
                lambda *_: validate()
                if not destination_lifecycle.dirty else None
            )

        validate()
        configuration_timer = getattr(
            self, "_creation_preview_timer", None
        )

        if configuration_timer is not None:
            configuration_timer.stop()

        self._creation_review_active = True

        self.ordered.review_thumbnail_list = images

        self.ordered.thumbnail_changed.connect(
            refresh_review_thumbnail
        )

        self.ordered.queue_thumbnails()

        try:
            result = dialog.exec()
        finally:
            self._creation_review_active = False
            review_timer.stop()

            self.ordered.review_thumbnail_list = None

            self.ordered.thumbnail_changed.disconnect(
                refresh_review_thumbnail
            )

            self.ordered.queue_thumbnails()

            if gallery_mode:
                del self._gallery_review_scroll
                del self._gallery_review_status

            self.ordered.thumbnail_changed.disconnect(
                schedule_review
            )

            self.schedule_creation_preview()
        dialog.deleteLater()
        return approved if result == QDialog.Accepted else None


    def done(self, result):
        if self.finish_result is not None:
            return
        if result == QDialog.Accepted:
            try:
                # The reader rechecks every current identity before reusing a header.
                self.source_notice.cache.update(self.ordered.advisory_observations.values())
                if not self.source_notice.approve(self.ordered.ordered_paths()):
                    return
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, 'Cannot approve source advisories', str(exc))
                return
        self.finish_result = result
        self.create.setEnabled(False)
        self.ordered.setEnabled(False)
        self.ordered.idle.connect(self.finish_close)
        self.ordered.stop()

    def finish_close(self):
        QDialog.done(self, self.finish_result)

    def reject(self):
        self.done(QDialog.Rejected)

    def closeEvent(self, event):
        self.reject()
        if (
            self.ordered._initial_admission
            or self.ordered.admission_worker is not None
            or self.ordered.worker is not None
            or self.ordered.thumbnail_worker is not None
        ):
            event.ignore()
        else:
            event.accept()


class SlideshowDialog(OrderedImageDialog):
    """Ordered image selection for the existing MP4 renderer."""

    def __init__(
        self, seconds, frame_size,
        fps, background, output, paths
    ):
        super().__init__()

        self.max_images = 200

        from PySide6.QtWidgets import (
            QSplitter, QSizePolicy, QWidget
        )
        from PySide6.QtCore import QTimer

        self.setWindowTitle(
            'KIMng - Create Video Slideshow - Settings'
        )
        self.resize(1080, 690)
        self.setMinimumWidth(820)

        layout = QVBoxLayout(self)

        instruction = QLabel(
            'Images play from top to bottom. '
            'Drag rows or use Up/Down to change the order.'
        )
        instruction.setWordWrap(True)
        layout.addWidget(instruction)

        self.ordered = OrderedImages(self)

        self.slideshow_splitter = QSplitter(Qt.Horizontal)
        self.slideshow_splitter.setChildrenCollapsible(False)
        self.slideshow_splitter.setHandleWidth(8)
        self.slideshow_splitter.addWidget(self.ordered)

        preview_panel = QWidget()
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(4, 0, 0, 0)
        self.slideshow_splitter.addWidget(preview_panel)
        self.slideshow_splitter.setStretchFactor(0, 1)
        self.slideshow_splitter.setStretchFactor(1, 2)
        self.slideshow_splitter.setSizes([390, 650])
        layout.addWidget(self.slideshow_splitter, 1)

        # Static preview using the existing thumbnail cache.
        preview_row = QVBoxLayout()

        self.slide_preview = QLabel('Select an image')

        self.set_creation_review_preview(
            self.slide_preview
        )
        self.slide_preview.setObjectName('slideshowSelectedPreview')
        self.slide_preview.setAccessibleName(
            'Selected slideshow image preview'
        )
        self.slide_preview.setAlignment(Qt.AlignCenter)
        self.slide_preview.setFrameShape(QFrame.StyledPanel)
        self.slide_preview.setMinimumSize(300, 170)
        self.slide_preview.setSizePolicy(
            QSizePolicy.Ignored, QSizePolicy.Expanding
        )
        self.slide_preview.setStyleSheet(
            'background-color: #25282b; color: white;'
        )
        self.slide_preview.installEventFilter(self)

        preview_row.addWidget(self.slide_preview, 1)

        self.slide_details = QLabel()
        self.slide_details.setObjectName('slideshowSlideDetails')
        self.slide_details.setWordWrap(True)
        self.slide_details.setAlignment(
            Qt.AlignLeft | Qt.AlignVCenter
        )

        preview_row.addWidget(self.slide_details)
        preview_layout.addLayout(preview_row, 1)

        self.playback_timer = QTimer(self)
        self.playback_timer.timeout.connect(
            self.advance_slideshow_preview
        )

        playback_row = QHBoxLayout()

        self.previous_slide = QPushButton('Previous')
        self.play_slideshow = QPushButton('Play')
        self.next_slide = QPushButton('Next')
        self.restart_slideshow = QPushButton('Restart')

        for button, theme_icon in (
            (self.previous_slide, 'media-skip-backward'),
            (self.play_slideshow, 'media-playback-start'),
            (self.next_slide, 'media-skip-forward'),
            (self.restart_slideshow, 'media-seek-backward'),
        ):
            button.setIcon(QIcon.fromTheme(theme_icon))
            playback_row.addWidget(button)

        playback_row.addStretch(1)
        preview_layout.addLayout(playback_row)

        self.previous_slide.clicked.connect(
            lambda: self.select_slideshow_offset(-1)
        )
        self.next_slide.clicked.connect(
            lambda: self.select_slideshow_offset(1)
        )
        self.play_slideshow.clicked.connect(
            self.toggle_slideshow_preview
        )
        self.restart_slideshow.clicked.connect(
            self.restart_slideshow_preview
        )

        self.finished.connect(
            lambda *_: self.stop_slideshow_preview()
        )

        form = QFormLayout()

        self.seconds = QSpinBox()
        self.seconds.setRange(1, 30)
        self.seconds.setValue(int(seconds))
        self.seconds.setSuffix(' seconds')
        form.addRow('Slide duration:', self.seconds)

        self.size = QComboBox()

        for label, value in (
            ('854 × 480 (SD)', '854x480'),
            ('1280 × 720 (HD)', '1280x720'),
            ('1920 × 1080 (Full HD)', '1920x1080'),
        ):
            self.size.addItem(label, value)

        size_index = self.size.findData(frame_size)

        if size_index < 0:
            self.size.addItem(frame_size, frame_size)
            size_index = self.size.count() - 1

        self.size.setCurrentIndex(size_index)
        form.addRow('Video size:', self.size)

        self.fps = QSpinBox()
        self.fps.setRange(1, 30)
        self.fps.setValue(int(fps))
        self.fps.setSuffix(' FPS')
        form.addRow('Frame rate:', self.fps)

        self.background = QComboBox()

        for color in (
            'black', 'white', 'gray', 'grey',
            'navy', 'red', 'green', 'blue',
            'yellow', 'orange', 'purple',
        ):
            self.background.addItem(
                color.capitalize(),
                color,
            )

        self.background.addItem(
            'Custom color (#RRGGBB)',
            'custom',
        )

        bg_index = self.background.findData(
            'custom'
            if background.startswith('#')
            else background
        )

        self.background.setCurrentIndex(
            max(0, bg_index)
        )

        form.addRow('Background:', self.background)

        self.custom_color = QLineEdit(
            background
            if background.startswith('#')
            else '#202020'
        )

        form.addRow(
            'Custom color',
            self.custom_color,
        )

        def show_custom_color():
            form.setRowVisible(
                self.custom_color,
                self.background.currentData() == 'custom'
            )
            self.update_controls()

        self.background.currentIndexChanged.connect(
            show_custom_color
        )
        self.custom_color.textChanged.connect(
            self.update_controls
        )

        form.setRowVisible(
            self.custom_color,
            self.background.currentData() == 'custom',
        )

        preview_layout.addLayout(form)

        from kim_review_ui import DestinationControls

        self.output = QLineEdit(self)
        self.output.hide()

        self.output_filename = QLineEdit()
        self.output_filename.setAccessibleName(
            "Slideshow output filename"
        )

        initial_folder = (
            str(Path(output).parent) if output
            else str(Path(paths[0]).parent) if paths
            else str(Path.home())
        )

        self.destination_controls = DestinationControls(
            initial_folder,
            initial_folder,
            "Choose slideshow destination",
            allow_beside=False,
            parent=self,
            preserve_alias=True,
        )

        self._syncing_output = False

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok
            | QDialogButtonBox.Cancel
        )
        style_button_box(buttons)

        self.create = buttons.button(
            QDialogButtonBox.Ok
        )
        configure_review_button(self.create)
        self.create.setEnabled(False)

        self.add_source_notice(layout)

        separator = QFrame()
        separator.setFrameShape(QFrame.HLine)
        layout.addWidget(separator)

        output_form = QFormLayout()
        output_form.addRow(
            "Filename:", self.output_filename
        )
        layout.addLayout(output_form)
        layout.addWidget(self.destination_controls)

        layout.addWidget(buttons)

        self.output_filename.textChanged.connect(
            self.sync_output_path
        )
        self.destination_controls.edited.connect(
            self.sync_output_path
        )
        self.destination_controls.submitted.connect(
            self.set_output_directory
        )
        self.destination_controls.entry.editingFinished.connect(
            self.destination_controls.submit
        )
        self.output.textChanged.connect(
            self.sync_output_fields
        )

        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        self.bind_creation_updates(self.update_controls)
        self.ordered.changed.connect(self.refresh_slide_preview)
        self.ordered.thumbnail_changed.connect(self.refresh_slide_preview)
        self.ordered.images.selectionModel().currentChanged.connect(
            self.refresh_slide_preview
        )
        # The slideshow splitter owns list geometry.
        # Retain fixed-height fitting for animation only.
        self.seconds.valueChanged.connect(
            self.refresh_slide_preview
        )
        self.seconds.valueChanged.connect(
            self.update_slideshow_interval
        )
        self.size.currentIndexChanged.connect(
            self.refresh_slide_preview
        )
        self.background.currentIndexChanged.connect(
            self.refresh_slide_preview
        )
        self.custom_color.textChanged.connect(
            self.refresh_slide_preview
        )

        for control in (
            self.seconds,
            self.fps,
        ):
            control.valueChanged.connect(
                self.update_controls
            )

        self.output.textChanged.connect(
            self.update_controls
        )

        from kim_selection import natural_path_key

        self.ordered.add_initial_paths(sorted(paths, key=natural_path_key))

        if output:
            self.output.setText(output)

        elif paths:
            initial = (
                Path(paths[0]).parent
                / 'slideshow.mp4'
            )

            number = 1

            while (
                initial.exists()
                or initial.is_symlink()
            ):
                initial = (
                    Path(paths[0]).parent
                    / f'slideshow_{number}.mp4'
                )
                number += 1

            self.output.setText(str(initial))

        self.sync_output_path()
        self.update_controls()
        self.refresh_slide_preview()


    def refresh_slide_preview(self, *_):
        from PySide6.QtGui import QColor, QPainter
        from PySide6.QtCore import QRect

        paths = self.ordered.preview_paths()
        count = len(paths)

        if not count:
            self.stop_slideshow_preview()
            self.slide_preview.setPixmap(QPixmap())
            self.slide_preview.setText('No images selected')
            self.slide_details.setText(
                'Add images to build your slideshow.'
            )
            return

        selected = self.ordered.images.current_path()
        index = paths.index(selected) if selected in paths else 0

        path = paths[index]
        seconds = self.seconds.value()

        def timestamp(value):
            return f'{value // 60:02d}:{value % 60:02d}'

        self.slide_details.setText(
            f'Slide {index + 1} of {count}: '
            f'{Path(path).name}\n'
            f'Playback: {timestamp(index * seconds)} to '
            f'{timestamp((index + 1) * seconds)}'
            f' | Total: {timestamp(count * seconds)}'
        )

        self.ordered.request_preview(path)

        thumbnail = self.ordered.preview_image(path)

        if thumbnail is None or thumbnail.isNull():
            self.slide_preview.setPixmap(QPixmap())
            status = self.ordered.states.get(
                path, ('Inspecting', '', None)
            )[0]

            if status == 'Blocked':
                message = 'Image unavailable'
            elif self.ordered.preview_is_unavailable(path):
                message = 'Preview unavailable'
            else:
                message = 'Loading preview…'
                self.ordered.request_preview(path)

            self.slide_preview.setText(message)
            return

        video_width, video_height = map(
            int, self.size.currentData().split('x')
        )

        available_width = max(
            1, self.slide_preview.width() - 12
        )
        available_height = max(
            1, self.slide_preview.height() - 12
        )

        scale = min(
            available_width / video_width,
            available_height / video_height
        )

        frame_width = max(1, round(video_width * scale))
        frame_height = max(1, round(video_height * scale))

        color_name = (
            self.custom_color.text().strip()
            if self.background.currentData() == 'custom'
            else self.background.currentData()
        )

        background = QColor(color_name)
        if not background.isValid():
            background = QColor('black')

        frame = QPixmap(frame_width, frame_height)
        frame.fill(background)

        details = self.ordered.states.get(
            path, ('', '', None)
        )[2] or {}

        # Use inspected dimensions when available. Qt
        # thumbnails themselves may have been downscaled.
        width = details.get('display_width') or details.get('width')
        height = details.get('display_height') or details.get('height')

        try:
            width, height = int(width), int(height)
            if width <= 0 or height <= 0:
                raise ValueError

            # Match orientation to the decoded thumbnail.
            if (
                (width > height)
                != (thumbnail.width() > thumbnail.height())
                and width != height
            ):
                width, height = height, width

            image_scale = min(
                1.0,
                video_width / width,
                video_height / height
            )

            draw_width = max(
                1, round(width * image_scale * scale)
            )
            draw_height = max(
                1, round(height * image_scale * scale)
            )
        except (ValueError, TypeError):
            # An unavailable dimension record still
            # permits a fitted composition preview.
            fitted = thumbnail.size().scaled(
                frame_width, frame_height,
                Qt.KeepAspectRatio
            )
            draw_width = fitted.width()
            draw_height = fitted.height()

        painter = QPainter(frame)
        painter.setRenderHint(
            QPainter.SmoothPixmapTransform, True
        )
        painter.drawImage(
            QRect(
                (frame_width - draw_width) // 2,
                (frame_height - draw_height) // 2,
                draw_width,
                draw_height
            ),
            thumbnail
        )
        painter.end()

        self.slide_preview.setPixmap(frame)

    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent, QTimer

        if (
            watched is getattr(self, 'slide_preview', None)
            and event.type() == QEvent.Resize
            and hasattr(self, 'size')
        ):
            QTimer.singleShot(
                0, self.refresh_slide_preview
            )
        return super().eventFilter(watched, event)

    def update_slideshow_interval(self, *_):
        if self.playback_timer.isActive():
            self.playback_timer.start(
                self.seconds.value() * 1000
            )

    def stop_slideshow_preview(self):
        self.playback_timer.stop()
        self.play_slideshow.setText('Play')
        self.play_slideshow.setIcon(
            QIcon.fromTheme('media-playback-start')
        )

    def toggle_slideshow_preview(self):
        if self.playback_timer.isActive():
            self.stop_slideshow_preview()
            return

        paths = self.ordered.preview_paths()

        if not paths:
            return

        selected = self.ordered.images.current_path()

        if selected not in paths or selected == paths[-1]:
            self.ordered.images.select_path(paths[0])

        self.play_slideshow.setText("Pause")
        self.play_slideshow.setIcon(
            QIcon.fromTheme("media-playback-pause")
        )
        self.playback_timer.start(self.seconds.value() * 1000)

    def select_slideshow_offset(self, offset):
        self.stop_slideshow_preview()
        paths = self.ordered.preview_paths()

        if paths:
            selected = self.ordered.images.current_path()
            row = paths.index(selected) if selected in paths else 0
            self.ordered.images.select_path(
                paths[max(0, min(len(paths) - 1, row + offset))]
            )

    def restart_slideshow_preview(self):
        self.stop_slideshow_preview()
        paths = self.ordered.preview_paths()

        if paths:
            self.ordered.images.select_path(paths[0])
            self.refresh_slide_preview()

    def advance_slideshow_preview(self):
        paths = self.ordered.preview_paths()
        selected = self.ordered.images.current_path()

        if not paths or selected not in paths or selected == paths[-1]:
            self.stop_slideshow_preview()
            return

        self.ordered.images.select_path(
            paths[paths.index(selected) + 1]
        )

    def ordered_paths(self):
        return self.ordered.ordered_paths()

    def sync_output_fields(self, value):
        if self._syncing_output or not value:
            return

        self._syncing_output = True

        try:
            path = Path(value)

            self.output_filename.setText(path.name)
            self.destination_controls.set_current(
                str(path.parent)
            )
        finally:
            self._syncing_output = False

    def sync_output_path(self, *_):
        if self._syncing_output:
            return

        from kim_destination import (
            has_path_control_chars,
            validate_shared_directory,
        )

        self._syncing_output = True

        try:
            filename = self.output_filename.text()

            try:
                directory = validate_shared_directory(
                    self.destination_controls.entry.text(),
                    preserve_alias=True,
                )

                if (
                    not directory or not filename
                    or filename in (".", "..")
                    or "/" in filename
                    or has_path_control_chars(filename)
                ):
                    raise ValueError("Invalid output filename")

                target = str(Path(directory) / filename)

            except ValueError:
                target = ""

            self.output.setText(target)

        finally:
            self._syncing_output = False

        self.update_controls()

    def set_output_directory(self, directory):
        self.destination_controls.set_current(directory)
        self.sync_output_path()

    def update_controls(self, *_):
        paths = self.ordered.eligible_paths()
        ready, blocked, pending = self.ordered.counts()
        count = ready

        duration = (
            count * self.seconds.value()
        )

        frames = (
            duration * self.fps.value()
        )

        target = self.output.text().strip()
        problem = ''

        if pending or self.ordered.worker is not None:
            problem = 'Inspecting selected images…'

        elif count < 1:
            problem = 'No eligible images.'

        elif count > self.max_images:
            problem = (
                'A slideshow can contain at most 200 images.'
            )

        elif (
            duration > 600
            or frames > 18000
        ):
            problem = (
                'Limit: 600 seconds or 18,000 frames. '
                'Reduce the duration or frame rate.'
            )

        elif (
            not target
            or not Path(target).is_absolute()
            or Path(target).suffix.lower() != '.mp4'
        ):
            problem = (
                'Choose a writable destination and an MP4 filename.'
            )

        elif (
            '\n' in target
            or '\r' in target
        ):
            problem = (
                'Output filenames cannot contain line breaks.'
            )

        elif (
            Path(target).exists()
            or Path(target).is_symlink()
        ):
            problem = (
                'Output exists. Choose a different filename.'
            )

        elif not Path(target).parent.is_dir():
            problem = (
                'The output directory does not exist.'
            )

        elif target in self.ordered.ordered_paths():
            problem = (
                'Output cannot replace a selected image.'
            )

        elif (
            self.background.currentData() == 'custom'
            and not re.fullmatch(
                r'#[0-9A-Fa-f]{6}',
                self.custom_color.text().strip(),
            )
        ):
            problem = (
                'Custom background color must be #RRGGBB.'
            )

        self.create.setEnabled(
            not problem and ready == count
        )

        self.summary.setText(
            f'{ready + blocked + pending} selected · '
            f'{ready} ready · '
            + (f'{blocked} blocked · ' if blocked else '')
            + (f'{pending} inspecting · ' if pending else '')
            + f'Duration: {duration} seconds'
            + (
                '\n' + self.ordered.exclusion_message()
                if blocked else ''
            )
            + (
                '\n' + problem
                if problem
                else ''
            )
        )



    def accept(self):
        self.update_controls()
        if not self.create.isEnabled() or not self.ordered.validate_sources():
            return
        self.update_controls()

        if not self.create.isEnabled():
            return


        color = (
            self.custom_color.text().strip()
            if self.background.currentData() == 'custom'
            else self.background.currentData()
        )

        from kim_composition import validate_slideshow_settings

        paths = self.ordered.eligible_paths()

        settings = {
            "seconds": self.seconds.value(),
            "size": self.size.currentData(),
            "fps": self.fps.value(),
            "background": color,
        }

        try:
            width, height, duration = validate_slideshow_settings(
                settings, len(paths)
            )
        except ValueError as exc:
            self.summary.setText(str(exc))
            return

        self.stop_slideshow_preview()

        plan = self.review_creation_file(
            'Create Video Slideshow',
            self.output.text().strip(),
            ('mp4',),
            (
                ('Images:', len(paths)),
                ('Slide duration:', f'{settings["seconds"]} seconds'),
                ('Video size:', f'{width} × {height}'),
                ('Frame rate:', f'{settings["fps"]} FPS'),
                ('Background:', color),
                ('Duration:', f'{duration} seconds'),
                ('Encoding:', 'H.264 / Rec. 709'),
            ),
        )

        if plan is None:
            return

        plan["settings"] = settings
        self.approved_composition = plan
        self.done(QDialog.Accepted)
        return


class AnimatedImageDialog(OrderedImageDialog):
    """Approve source order and settings; preview never encodes or publishes."""

    def __init__(self, starting_dir, paths, *, output='', delay=100,
                 loops=0, animation_format='gif', canvas_mode='fit'):
        super().__init__()
        self.frame_index = 0
        self.completed_cycles = 0
        self.sequence = ()
        self.setWindowTitle('KIMng - Create animated image')
        self.setMinimumWidth(880)
        self.resize(1120, 740)
        outer, splitter, left, layout = (
            self.creation_splitter_layout()
        )

        self.ordered = OrderedImages(
            self, mode='animation'
        )

        self.ordered.use_expanding_image_list()
        left.addWidget(self.ordered, 1)

        form = QFormLayout()
        self.format = QComboBox()
        self.format.addItem('Animated GIF', 'gif')
        self.format.addItem('Animated PNG (APNG)', 'apng')
        self.format.setCurrentIndex(max(0, self.format.findData(animation_format)))
        form.addRow('Output format:', self.format)
        self.canvas_mode = QComboBox()
        self.canvas_mode.addItem('Fit entire image', 'fit')
        self.canvas_mode.addItem('Fill canvas (center crop)', 'fill')
        self.canvas_mode.addItem('Preserve original pixels (pad)', 'preserve')
        self.canvas_mode.setCurrentIndex(max(0, self.canvas_mode.findData(canvas_mode)))
        self.canvas_mode.setToolTip('Fit and Fill use the first image’s oriented size. '
                                   'Preserve uses the largest required canvas without resizing.')
        self.canvas_mode_label = QLabel('Canvas:')
        form.addRow(self.canvas_mode_label, self.canvas_mode)
        self.delay = QSpinBox()
        self.delay.setRange(0, 65535)
        self.delay.setValue(int(delay))
        self.delay.setToolTip(
            'Exact encoded frame delay in 1/100-second units.'
        )
        self.timing_units = QComboBox()
        self.timing_units.addItem(
            'Seconds per frame', 'seconds'
        )
        self.timing_units.addItem(
            'Centiseconds per frame', 'centiseconds'
        )
        self.timing_units.addItem(
            'Frames per second (FPS)', 'fps'
        )
        form.addRow('Timing units:', self.timing_units)

        self.timing_inputs = QStackedWidget()

        self.seconds_per_frame = QDoubleSpinBox()
        self.seconds_per_frame.setRange(0, 655.35)
        self.seconds_per_frame.setDecimals(2)
        self.seconds_per_frame.setSingleStep(0.1)
        self.seconds_per_frame.setSuffix(' s')

        self.frames_per_second = QDoubleSpinBox()
        self.frames_per_second.setRange(0, 100)
        self.frames_per_second.setDecimals(2)
        self.frames_per_second.setSingleStep(1)
        self.frames_per_second.setSuffix(' FPS')

        for field in (
            self.seconds_per_frame,
            self.delay,
            self.frames_per_second,
        ):
            self.timing_inputs.addWidget(field)

        form.addRow('Frame timing:', self.timing_inputs)

        self.timing_summary = QLabel()
        self.timing_summary.setWordWrap(True)
        form.addRow(self.timing_summary)
        self.loops = QSpinBox()
        self.loops.setRange(0, 65535)
        self.loops.setValue(int(loops))
        form.addRow('Loop count (0 = infinite):', self.loops)
        self.output = QLineEdit(output or str(Path(starting_dir) / (
            'animated.gif' if animation_format == 'gif' else 'animated.png')))
        self.output.setCursorPosition(0)
        self.browse = QPushButton('Browse…')
        output_row = QHBoxLayout()
        output_row.addWidget(self.output, 1)
        output_row.addWidget(self.browse)
        form.addRow('Save animation as:', output_row)
        layout.addLayout(form)
        explanation = QLabel('GIF uses indexed color; APNG supports full-color RGBA. '
                             'Existing outputs are numbered when needed.')
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        left.addWidget(self.summary)

        preview_row = QVBoxLayout()
        self.canvas = ImageCanvas(self)
        self.canvas.setAccessibleName('Animated Image sequence preview')
        from PySide6.QtWidgets import QSizePolicy

        self.canvas.setMinimumSize(240, 180)

        self.canvas.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Expanding,
        )

        self.set_creation_review_preview(self.canvas)
        preview_row.addWidget(self.canvas, 1)
        preview_controls = QVBoxLayout()
        note = QLabel('Sequence and timing preview. Final encoding may differ.')
        note.setWordWrap(True)
        preview_controls.addWidget(note)
        self.frame_position = QLabel()
        preview_controls.addWidget(self.frame_position)
        playback = QHBoxLayout()
        self.play = QPushButton('Play')
        self.pause = QPushButton('Pause')
        self.restart = QPushButton('Restart')
        for button in (self.play, self.pause, self.restart):
            playback.addWidget(button)
        preview_controls.addLayout(playback)
        preview_row.addLayout(preview_controls)
        layout.addLayout(preview_row, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        style_button_box(buttons)
        self.create = buttons.button(QDialogButtonBox.Ok)
        configure_review_button(self.create)
        self.add_source_notice(outer)
        outer.addWidget(buttons)

        self.preview_timer = QTimer(self)
        self.preview_timer.timeout.connect(self.advance_preview)
        self.delay.valueChanged.connect(self.update_interval)
        self.delay.valueChanged.connect(self.sync_timing)

        self.seconds_per_frame.valueChanged.connect(
            lambda seconds: self.delay.setValue(
                round(seconds * 100)
            )
        )
        self.frames_per_second.valueChanged.connect(
            lambda fps: self.delay.setValue(
                round(100 / fps) if fps else 0
            )
        )
        self.timing_units.currentIndexChanged.connect(
            self.change_timing_units
        )

        self.loops.valueChanged.connect(self.reset_cycles)
        self.play.clicked.connect(self.play_preview)
        self.pause.clicked.connect(self.pause_preview)
        self.restart.clicked.connect(self.restart_preview)
        self.browse.clicked.connect(self.choose_output)
        self.format.currentIndexChanged.connect(self.change_format)
        self.canvas_mode.currentIndexChanged.connect(self.change_canvas_mode)
        self.output.textChanged.connect(self.update_controls)
        self.bind_creation_updates(self.sequence_changed)
        self.ordered.inventory_changed.connect(self.sequence_changed)
        self.ordered.images.order_changed.connect(self.sequence_changed)
        self.ordered.thumbnail_changed.connect(self.thumbnail_ready)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.ordered.animation_format = self.format.currentData()
        self.change_timing_units()
        self.update_interval()
        self.ordered.add_initial_paths(paths)
        self.sequence_changed()

    def ordered_paths(self):
        return self.ordered.preview_paths()

    def change_timing_units(self, *_):
        self.timing_inputs.setCurrentIndex(
            self.timing_units.currentIndex()
        )
        self.sync_timing()

    def sync_timing(self, *_):
        delay = self.delay.value()

        for widget, value in (
            (self.seconds_per_frame, delay / 100),
            (
                self.frames_per_second,
                100 / delay if delay else 0
            ),
        ):
            blocked = widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(blocked)

        if delay:
            self.timing_summary.setText(
                f'Actual frame delay: {delay / 100:.2f} s '
                f'({delay} centiseconds, '
                f'{100 / delay:.2f} FPS). '
                'GIF timing is quantized to centiseconds.'
            )
        else:
            self.timing_summary.setText(
                'Zero-delay frames have no specified playback '
                'rate. Players may apply their own minimum delay.'
            )

    def update_interval(self, *_):
        # A zero-delay GIF is legal. Limit preview to 50 FPS to avoid a busy loop.
        self.preview_timer.setInterval(max(20, self.delay.value() * 10))
        self.update_controls()

    def reset_cycles(self, *_):
        self.completed_cycles = 0

    def sequence_changed(self):
        paths = tuple(self.ordered_paths())
        if paths != self.sequence:
            self.sequence = paths
            self.frame_index = 0
            self.completed_cycles = 0
            if self.preview_timer.isActive():
                self.preview_timer.start()
        if not paths:
            self.preview_timer.stop()
        self.show_frame()
        self.update_controls()

    def thumbnail_ready(self, path):
        if self.sequence and path == self.sequence[self.frame_index]:
            self.show_frame()

    def show_frame(self):
        self.canvas.image = QImage()
        if not self.sequence:
            self.frame_position.setText('Frame 0 of 0')
            self.canvas.message = 'Add images to preview'
        else:
            path = self.sequence[self.frame_index]
            status, reason, details = self.ordered.state(path)
            multi = details and (details['frames'] > 1 or details['animated_png'])
            any_multi = any(d and (d['frames'] > 1 or d['animated_png'])
                            for _, _, d in self.ordered.states.values())
            unit = 'Source' if any_multi else 'Frame'
            self.frame_position.setText(f'{unit} {self.frame_index + 1} of {len(self.sequence)}')
            self.canvas.setToolTip(path)
            thumbnail = self.ordered.preview_image(path)

            if multi:
                count = str(details['frames']) if not details['animated_png'] else 'multiple'
                self.canvas.message = f'Multi-frame source ({count} frames).\nSequence preview unavailable for this source.'
            elif status == 'Blocked':
                self.canvas.message = reason
            elif thumbnail is not None and not thumbnail.isNull():
                self.canvas.image = thumbnail
                self.canvas.image = self.animation_canvas_preview(
                    self.canvas.image, details
                )
            elif self.ordered.preview_is_unavailable(path):
                self.canvas.message = 'Preview unavailable.\nNo safe thumbnail decoder; export validation is independent.'
            else:
                self.canvas.message = 'Loading frame preview…'
            count = len(self.sequence)

            requested = [
                self.sequence[
                    (self.frame_index + offset) % count
                ]
                for offset in range(min(4, count))
            ]

            self.ordered.preview_path = path

            self.ordered.request_preview_images(
                requested,
                QSize(
                    min(960, max(192, self.canvas.width())),
                    min(720, max(140, self.canvas.height())),
                ),
            )
        self.canvas.update()

    def animation_canvas_size(self):
        """One oriented output canvas, shared by preview and approval limits."""
        details = [self.ordered.states[p][2] for p in self.sequence]
        if not details or any(d is None for d in details):
            return QSize()
        from kim_composition import animation_canvas_geometry

        width, height = animation_canvas_geometry(
            [(d['width'], d['height']) for d in details],
            self.canvas_mode.currentData(),
        )

        return QSize(width, height)

    def animation_canvas_preview(self, thumbnail, details):
        # Only transform the cached, asynchronously decoded thumbnail. Header
        # geometry avoids accumulating rounding errors from thumbnail dimensions.
        canvas = self.animation_canvas_size()
        if not canvas.isValid() or details is None:
            return QImage()
        size = canvas.scaled(self.canvas.size(), Qt.KeepAspectRatio)
        image = QImage(size, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        width, height = details['width'], details['height']
        mode = self.canvas_mode.currentData()
        scale = (max if mode == 'fill' else min)(canvas.width() / width, canvas.height() / height)
        if mode == 'preserve':
            scale = 1
        # Painting clips Fill at the canvas edges; Fit/Preserve leave alpha padding.
        xscale, yscale = size.width() / canvas.width(), size.height() / canvas.height()
        rect = QRectF((canvas.width() - width * scale) / 2 * xscale,
                      (canvas.height() - height * scale) / 2 * yscale,
                      width * scale * xscale, height * scale * yscale)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(rect, thumbnail)
        painter.end()
        return image

    def change_canvas_mode(self, *_):
        self.show_frame()
        self.update_controls()

    def play_preview(self):
        if not self.sequence or self.finish_result is not None:
            return
        if self.loops.value() and self.completed_cycles >= self.loops.value():
            self.frame_index = 0
            self.completed_cycles = 0
        self.show_frame()
        self.preview_timer.start()
        self.update_controls()

    def pause_preview(self):
        self.preview_timer.stop()
        self.update_controls()

    def restart_preview(self):
        self.frame_index = 0
        self.completed_cycles = 0
        self.play_preview()

    def advance_preview(self):
        if not self.sequence or not self.preview_timer.isActive():
            return
        if self.frame_index == len(self.sequence) - 1:
            self.completed_cycles += 1
            if self.loops.value() and self.completed_cycles >= self.loops.value():
                self.pause_preview()
                return
            self.frame_index = 0
        else:
            self.frame_index += 1
        self.show_frame()

    def change_format(self):
        name, extension = os.path.splitext(self.output.text())
        if extension.lower() in ('.gif', '.png'):
            self.output.setText(name + ('.gif' if self.format.currentData() == 'gif' else '.png'))
        self.ordered.animation_format = self.format.currentData()
        self.ordered.refresh_items()

    def choose_output(self):
        is_gif = self.format.currentData() == 'gif'
        value, _ = QFileDialog.getSaveFileName(
            self, 'Save Animated GIF' if is_gif else 'Save Animated PNG',
            self.output.text(), 'Animated GIF (*.gif)' if is_gif else 'Animated PNG (*.png)',
        )
        if value:
            self.output.setText(value)

    def approved_target(self):
        target = os.path.abspath(os.path.expanduser(self.output.text().strip()))
        name, extension = os.path.splitext(target)
        suffix = '.gif' if self.format.currentData() == 'gif' else '.png'
        if extension.lower() not in ('', '.gif', '.png'):
            return '', 'Choose a ' + suffix + ' output filename.'
        target = name + suffix if extension else target + suffix
        if not self.output.text().strip() or '\n' in target or '\r' in target:
            return '', 'Choose an output filename without line breaks.'
        if not Path(target).parent.is_dir():
            return '', 'The destination directory does not exist.'
        if target in self.ordered.images.paths():
            return '', 'Output cannot replace a selected image.'
        try:
            _, candidate = creation_output(
                target, (suffix.lstrip('.'),),
                self.ordered.images.paths()
            )
        except (OSError, ValueError) as exc:
            return '', str(exc)
        return str(candidate), ''

    def update_controls(self, *_):
        if not hasattr(self, 'preview_timer'):
            return
        count = len(self.sequence)
        ready, blocked, pending = self.ordered.counts()
        if pending or self.ordered.worker is not None:
            target = ""
            problem = "Inspecting selected images…"
        else:
            target, problem = self.approved_target()

        self.displayed_target = target if not problem else None

        if pending or self.ordered.worker is not None:
            problem = 'Inspecting selected images…'
        elif count < 1:
            problem = 'No eligible images.'
        elif self.format.currentData() == 'apng':
            if not 2 <= count <= 360 or self.delay.value() < 1:
                problem = 'APNG needs 2–360 single-frame images and a nonzero frame delay.'
            else:
                canvas = self.animation_canvas_size()
                if max(canvas.width(), canvas.height()) > 4096:
                    problem = 'APNG canvas dimensions cannot exceed 4096 pixels.'
                elif canvas.width() * canvas.height() * count > 200000000:
                    problem = 'APNG exceeds the 200-million pixel-frame limit.'
        frame_count = sum(
            self.ordered.state(path)[2]['frames']
            for path in self.sequence
            if self.ordered.state(path)[2] is not None
        )

        canvas = self.animation_canvas_size()

        if not problem and self.format.currentData() == 'gif':
            from kim_composition import gif_canvas_problem

            problem = gif_canvas_problem(
                (canvas.width(), canvas.height()),
                frame_count,
            )

        admitting = (
            self.ordered._initial_admission
            or self.ordered.admission_worker is not None
        )

        self.create.setEnabled(
            not problem
            and not admitting
            and ready == count
            and self.finish_result is None
        )

        duration = frame_count * self.delay.value() / 100
        self.summary.setText(
            f'{frame_count} frames · {duration:.2f} s per loop · '
            f'{canvas.width()} × {canvas.height()} canvas · '
            f'{ready} ready · {blocked} blocked · '
            f'{pending} inspecting'
            + (
                '\n' + self.ordered.exclusion_message()
                if blocked else ''
            )
            + ('\n' + problem if problem else
               '\nPlanned output: ' + target)
        )
        playing = self.preview_timer.isActive()
        self.play.setEnabled(bool(count) and not playing)
        self.pause.setEnabled(playing)
        self.restart.setEnabled(bool(count))

    def accept(self):
        previous_target = getattr(self, 'displayed_target', None)
        self.update_controls()
        if not self.create.isEnabled() or not self.ordered.validate_sources():
            return
        self.update_controls()
        if not self.create.isEnabled():
            return
        target = self.displayed_target
        if not target:
            return
        if target != previous_target:
            self.summary.setText(
                'Destination changed. Review the new filename, then Review Changes:\n'
                + target
            )
            return
        self.preview_timer.stop()
        extension = 'gif' if self.format.currentData() == 'gif' else 'png'

        settings = {
            "format": self.format.currentData(),
            "delay": self.delay.value(),
            "loops": self.loops.value(),
            "canvas_mode": self.canvas_mode.currentData(),
        }

        from kim_composition import validate_animation_settings

        try:
            validate_animation_settings(settings)
        except ValueError as exc:
            self.summary.setText(str(exc))
            return

        target = self.review_creation_file(
            'Animated image', target, (extension,),
            (
                ('Format:', self.format.currentText()),
                ('Images:', len(self.sequence)),
                ('Frame delay:', f'{self.delay.value() / 100:.2f} seconds'),
                ('Loops:', self.loops.value() or 'Infinite'),
                ('Canvas:', self.canvas_mode.currentText()),
                (
                    'Canvas size:',
                    f'{self.animation_canvas_size().width()} × '
                    f'{self.animation_canvas_size().height()}',
                ),
                (
                    'Frames:',
                    sum(
                        self.ordered.state(path)[2]['frames']
                        for path in self.sequence
                    ),
                ),
            ),
        )
        if target is None:
            self.update_controls()
            return
        target["settings"] = settings
        self.approved_composition = target
        self.done(QDialog.Accepted)
        return

    def done(self, result):
        self.preview_timer.stop()
        super().done(result)






class CreationImages(OrderedImages):
    """Small action adapter; selection, ordering and worker ownership stay shared."""

    def __init__(self, parent, title, *, single_frame=False):
        # Animation inspection supports the existing PSD composite adapter and
        # multi-frame sources without imposing slideshow eligibility or limits.
        super().__init__(parent, mode='animation')
        self.action_title = title
        self.single_frame = single_frame
        self.images.setAccessibleName('Images in output order')

    def choose_images(self):
        paths = self.ordered_paths()
        additions = choose_images(
            self, str(Path(paths[0]).parent) if paths else str(Path.home()),
            title='Add images for ' + self.action_title,
            extensions=CREATE_IMAGE_EXTENSIONS,
        )
        if additions:
            self.add_paths(additions)

    def state(self, path):
        status, reason, details = super().state(path)
        if status == 'Ready' and self.single_frame and details['frames'] != 1:
            return 'Blocked', 'Contact Sheet requires single-frame images', details
        return status, reason, details


def creation_output(text, extensions, paths):
    """Validate a requested create-only derivative destination.

    Plan the exact destination before approval; exclusive publication remains with the action. Return both the
    requested path and an advisory numbered path for display before approval.
    """
    if not text.strip():
        raise ValueError('Choose an output filename.')
    if any(char in text for char in ('\0', '\n', '\r')):
        raise ValueError('Output filenames cannot contain line breaks or NUL.')
    requested = Path(os.path.abspath(os.path.expanduser(text.strip())))
    if not text.strip().endswith('/') and requested.name not in ('', '.', '..'):
        if requested.suffix.lower().lstrip('.') not in extensions:
            requested = requested.with_name(requested.name + '.' + extensions[0])
    else:
        raise ValueError('Choose an output filename.')

    requested = Path(logical_absolute(requested))
    parent = requested.parent
    if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
        raise ValueError('Choose an existing, writable output directory.')
    if any(char in str(requested) for char in ('\n', '\r', '\0')):
        raise ValueError('Output filenames cannot contain line breaks or NUL.')
    if requested.exists():
        stamp = requested.stat()
        for path in paths:
            source = os.stat(path, follow_symlinks=False)
            if (source.st_dev, source.st_ino) == (stamp.st_dev, stamp.st_ino):
                raise ValueError('Output cannot replace a selected image.')
    from kim_destination import reserve_numbered_destination
    parent_dev, parent_ino = physical_target_key(requested)[:2]
    candidate, _ = reserve_numbered_destination(
        lambda number: requested if number == 0 else requested.with_name(
            f'{requested.stem}_{number}{requested.suffix.lower()}'),
        lambda path: (parent_dev, parent_ino, path.name),
        set(),
    )
    return requested, candidate




class GalleryDialog(OrderedImageDialog):
    def __init__(self, starting_dir, paths):
        super().__init__()
        # KIMNG_GALLERY_CAPTIONS_PREVIEW_V1
        self.captions_by_path = {}
        self.journey_privacy = None
        self.journey_options = {}
        self.journey_observations = {}
        self.setWindowTitle('KIMng - Create an image gallery')
        from PySide6.QtWidgets import QSizePolicy
        self.setMinimumWidth(800)
        self.resize(1120, 740)
        outer, splitter, left_layout, layout = (
            self.creation_splitter_layout()
        )

        self.ordered = CreationImages(self, 'Image Gallery')
        from kim_composition import gallery_source_problem

        self.ordered.source_policy = gallery_source_problem
        self.ordered.use_expanding_image_list()

        left_layout.addWidget(self.ordered, 1)
        self.count = QLabel()
        left_layout.addWidget(self.count)
        form = QFormLayout()
        layout.addLayout(form)
        self.title = QLineEdit('My Gallery')
        self.author = QLineEdit(os.environ.get('USER', ''))
        self.columns = QSpinBox()
        self.columns.setRange(1, 100)
        self.columns.setValue(4)
        self.theme = QComboBox()
        self.theme.addItem('Dark Portfolio', 'dark')
        self.theme.addItem('Clean Light', 'light')
        self.resolution = QComboBox()
        self.resolution.addItem('Standard (up to 1920 px)', '1920')
        self.resolution.addItem('High (up to 3840 px)', '3840')
        for caption, widget in (('Gallery title:', self.title), ('Author:', self.author),
                                ('Columns:', self.columns), ('Appearance:', self.theme),
                                ('Image resolution:', self.resolution)):
            form.addRow(caption, widget)

        self.geographic_content_button = QPushButton(
            "Geographic content…"
        )

        self.geographic_content_button.clicked.connect(
            self.configure_geographic_content
        )

        form.addRow("", self.geographic_content_button)

        self.parent_directory = QLineEdit(starting_dir)
        self.parent_directory.setCursorPosition(0)
        browse = QPushButton('Browse…')
        row = QHBoxLayout()
        row.addWidget(self.parent_directory, 1)
        row.addWidget(browse)
        form.addRow('Save in:', row)
        self.folder_name = QLineEdit(self.safe_folder_name(self.title.text()))
        form.addRow('Folder name:', self.folder_name)
        self.displayed_target = None
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)

        from PySide6.QtWidgets import (
            QTabWidget, QScrollBar,
        )

        self.gallery_tabs = QTabWidget()
        self.gallery_tabs.setDocumentMode(True)

        layout.addWidget(self.gallery_tabs, 1)

        # Preview uses a bounded viewport rather than a
        # pixmap representing the entire gallery.
        preview_panel = QWidget()
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(0, 4, 0, 0)

        self.gallery_preview_status = QLabel()
        self.gallery_preview_status.setWordWrap(True)

        preview_layout.addWidget(
            self.gallery_preview_status
        )

        preview_row = QHBoxLayout()
        preview_row.setContentsMargins(0, 0, 0, 0)
        preview_row.setSpacing(2)

        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.preview.setMinimumSize(160, 220)
        self.preview.setAccessibleName(
            "Scrollable gallery layout preview"
        )

        preview_row.addWidget(self.preview, 1)

        self.gallery_scroll = QScrollBar(Qt.Vertical)
        self.gallery_scroll.setAccessibleName(
            "Gallery preview rows"
        )

        preview_row.addWidget(self.gallery_scroll)
        preview_layout.addLayout(preview_row, 1)

        self.gallery_tabs.addTab(
            preview_panel,
            "Gallery preview",
        )

        self.caption_table = CreationCaptionView(
            self,
            filename_default=True,
        )

        self.caption_table.setMaximumHeight(16777215)

        caption_panel = QWidget()
        caption_layout = QVBoxLayout(caption_panel)
        caption_layout.setContentsMargins(0, 4, 0, 0)

        instruction = QLabel(
            "Double-click a caption to edit it."
        )
        caption_layout.addWidget(instruction)
        caption_layout.addWidget(self.caption_table, 1)

        self.gallery_tabs.addTab(
            caption_panel,
            "Edit captions",
        )

        self.configure_responsive_preview(
            self.preview,
            self.update_preview,
        )

        self.gallery_scroll.valueChanged.connect(
            self.schedule_creation_preview
        )

        self.gallery_tabs.currentChanged.connect(
            self.schedule_creation_preview
        )

        self.author.textChanged.connect(
            self.schedule_creation_preview
        )

        self.gallery_tabs.setCurrentIndex(0)

        self.configure_caption_thumbnails()

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        style_button_box(buttons)
        self.create = buttons.button(QDialogButtonBox.Ok)
        configure_review_button(self.create)
        self.add_source_notice(outer)
        outer.addWidget(buttons)
        self.folder_edited = False
        self.folder_name.textEdited.connect(self.folder_was_edited)
        self.title.textChanged.connect(self.title_changed)
        self.parent_directory.textChanged.connect(self.update_controls)
        self.folder_name.textChanged.connect(self.update_controls)
        browse.clicked.connect(self.choose_parent)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.bind_creation_updates(self.selection_changed)
        self.ordered.thumbnail_changed.connect(self.schedule_creation_preview)
        self.theme.currentIndexChanged.connect(self.update_preview)
        self.columns.valueChanged.connect(self.update_preview)
        self.title.textChanged.connect(self.update_preview)
        self.ordered.add_initial_paths(paths)
        self.selection_changed()


    def selection_changed(self, *_):
        paths = tuple(self.ordered.ordered_paths())

        if paths != getattr(self, "_caption_inventory", None):
            self._caption_inventory = paths
            active = set(paths)

            for path in tuple(self.captions_by_path):
                if path not in active:
                    del self.captions_by_path[path]

            self.caption_table.set_paths(paths)
            self.update_preview()

        self.update_controls()

    def caption_changed(self, path, text):
        if path in self.ordered.ordered_paths():
            self.captions_by_path[path] = text
            self.update_preview()

    def update_preview(self, *_):
        """Render a bounded, scrollable representative gallery."""
        from PySide6.QtCore import QSignalBlocker
        import math

        reviewing = getattr(
            self, "_creation_review_active", False
        )

        if (
            not reviewing
            and self.gallery_tabs.currentIndex() != 0
        ):
            return

        paths = self.ordered.preview_paths()

        scroll = (
            self._gallery_review_scroll
            if reviewing
            and hasattr(self, "_gallery_review_scroll")
            else self.gallery_scroll
        )

        width, height = self.preview_canvas_size(
            self.preview
        )

        dark = self.theme.currentData() == "dark"

        background = QColor(
            "#121417" if dark else "#f6f7f8"
        )
        foreground = QColor(
            "#f0f2f3" if dark else "#242932"
        )
        secondary = QColor(
            "#aab0b8" if dark else "#626971"
        )
        placeholder = QColor(
            "#292e34" if dark else "#e2e5e8"
        )

        image = QImage(
            width,
            height,
            QImage.Format_ARGB32_Premultiplied,
        )

        image.fill(background)

        painter = QPainter(image)

        try:
            painter.setRenderHint(
                QPainter.SmoothPixmapTransform,
                True,
            )

            margin = min(10, max(3, width // 32))
            gap = min(8, max(1, width // 100))
            header_height = 44

            columns = max(1, self.columns.value())

            gap = min(
                gap,
                max(
                    0,
                    (width - 2 * margin - columns)
                    // max(1, columns - 1),
                ),
            )

            cell_width = max(
                1.0,
                (
                    width - 2 * margin
                    - gap * (columns - 1)
                ) / columns,
            )

            available_height = max(
                1, height - header_height - margin
            )

            caption_height = 20

            # Fit two rows where the viewport permits.
            # Larger displays retain proportional images.
            preferred_height = (
                available_height
                - 2 * caption_height
                - gap
            ) / 2

            picture_height = min(
                240.0,
                max(32.0, cell_width * 0.75),
                max(32.0, preferred_height),
            )

            row_height = (
                picture_height + caption_height + gap
            )

            total_rows = (
                (len(paths) + columns - 1) // columns
            )

            maximum_offset = max(
                0,
                math.ceil(
                    total_rows * row_height
                    - available_height
                ),
            )

            with QSignalBlocker(scroll):
                scroll.setRange(0, maximum_offset)
                scroll.setPageStep(
                    max(1, int(available_height))
                )
                scroll.setSingleStep(
                    max(8, int(row_height / 4))
                )

            offset = scroll.value()

            first_row = int(offset / row_height)

            last_row = min(
                total_rows,
                math.ceil(
                    (offset + available_height)
                    / row_height
                ),
            )

            first = first_row * columns

            last = min(
                len(paths),
                last_row * columns,
            )

            visible = paths[first:last]

            # The same shared incremental preview stream
            # used by Collage supports large visible grids
            # without exceeding its retained-pixel budget.
            stream = self.creation_stream(
                visible,
                max(64, int(cell_width * 2)),
                max(64, int(picture_height * 2)),
                key=("gallery", columns),
            )

            # Header and author.
            font = painter.font()
            font.setPixelSize(16)
            font.setBold(True)

            painter.setFont(font)
            painter.setPen(foreground)

            painter.drawText(
                QRectF(
                    margin,
                    2,
                    width - margin * 2,
                    22,
                ),
                Qt.AlignCenter,
                painter.fontMetrics().elidedText(
                    self.title.text(),
                    Qt.ElideRight,
                    max(1, width - margin * 2),
                ),
            )

            font.setBold(False)
            font.setPixelSize(12)
            painter.setFont(font)
            painter.setPen(secondary)

            painter.drawText(
                QRectF(
                    margin,
                    24,
                    width - margin * 2,
                    17,
                ),
                Qt.AlignCenter,
                painter.fontMetrics().elidedText(
                    self.author.text(),
                    Qt.ElideRight,
                    max(1, width - margin * 2),
                ),
            )

            font.setPixelSize(11)
            painter.setFont(font)

            painter.save()
            painter.setClipRect(
                QRectF(
                    0,
                    header_height,
                    width,
                    max(0, height - header_height),
                )
            )

            for index, path in enumerate(visible):
                row, column = divmod(index, columns)

                x = margin + column * (
                    cell_width + gap
                )
                y = (
                    header_height
                    + (first_row + row) * row_height
                    - offset
                )

                cell = QRectF(
                    x,
                    y,
                    cell_width,
                    picture_height,
                )

                thumb = stream.image(path)

                if thumb is None or thumb.isNull():
                    painter.fillRect(cell, placeholder)
                else:
                    self.paint_fitted_thumbnail(
                        painter, thumb, cell
                    )

                caption = self.captions_by_path.get(
                    path,
                    Path(path).name,
                )

                caption = " ".join(
                    caption.splitlines()
                )

                caption = painter.fontMetrics().elidedText(
                    caption,
                    Qt.ElideRight,
                    max(1, int(cell_width)),
                )

                painter.setPen(foreground)

                painter.drawText(
                    QRectF(
                        x,
                        cell.bottom() + 3,
                        cell_width,
                        caption_height - 3,
                    ),
                    Qt.AlignHCenter
                    | Qt.AlignTop,
                    caption,
                )

            painter.restore()

        finally:
            painter.end()

        self.preview.setPixmap(
            QPixmap.fromImage(image)
        )

        description = (
            f"Layout preview: images {first + 1}–{last} "
            f"of {len(paths)}"
            if visible
            else "Add images to preview the gallery"
        )

        if reviewing:
            status = getattr(
                self, "_gallery_review_status", None
            )

            if status is not None:
                status.setText(description)
        else:
            self.gallery_preview_status.setText(
                description
            )

        self.preview.setToolTip(
            description
            + ". Approximate HTML layout and appearance."
        )

    @staticmethod
    def safe_folder_name(title):
        name = re.sub(r'[^\w .-]+', '-', title, flags=re.UNICODE).strip(' .-')
        while len(os.fsencode(name)) > 120:
            name = name[:-1]
        return name.rstrip(' .') or 'Gallery'

    def folder_was_edited(self):
        self.folder_edited = True

    def title_changed(self):
        if not self.folder_edited:
            self.folder_name.setText(self.safe_folder_name(self.title.text()))

    def choose_parent(self):
        parent = QFileDialog.getExistingDirectory(self, 'Choose Parent Directory for Image Gallery',
                                                   self.parent_directory.text())
        if parent:
            self.parent_directory.setText(parent)

    def gallery_target(self):
        raw_parent = self.parent_directory.text()
        name = self.folder_name.text()
        if (not raw_parent.strip() or any(c in raw_parent + name for c in ('\0', '\n', '\r'))
                or not name.strip() or name in ('.', '..') or '/' in name):
            raise ValueError('Choose a parent directory and a single gallery folder name.')
        from kim_destination import validate_shared_directory

        logical_parent = os.path.abspath(
            os.path.expanduser(raw_parent.strip())
        )

        parent = Path(
            validate_shared_directory(
                logical_parent,
                preserve_alias=True,
            )
        )
        if any(c in str(parent) for c in ('\0', '\n', '\r')):
            raise ValueError('Directory paths cannot contain line breaks or NUL.')
        if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
            raise ValueError('Choose an existing, writable parent directory.')
        from kim_destination import reserve_numbered_destination

        parent_dev, parent_ino = physical_target_key(parent / name)[:2]
        candidate, _ = reserve_numbered_destination(
            lambda number: (
                parent / name if number == 0
                else parent / f"{name}_{number}"
            ),
            lambda path: (parent_dev, parent_ino, path.name),
            set(),
        )

        return candidate, candidate.name != name

    def update_controls(self, *_):
        self.update_creation_readiness(
            directory_target=self.gallery_target,
        )

    def configure_geographic_content(self):
        from kim_journey_export_dialog import GeographicExportDialog

        dialog = GeographicExportDialog(
            (), (), parent=self,
            website=True,
            configuration_only=True,
        )

        dialog.restore_geographic_configuration(
            self.journey_privacy,
            self.journey_options,
        )

        try:
            if dialog.exec() != QDialog.Accepted:
                return

            (
                self.journey_privacy,
                self.journey_options,
            ) = dialog.geographic_configuration()

            self.geographic_content_button.setText(
                "Geographic content: configured…"
                if self.journey_privacy is not None
                else "Geographic content…"
            )

        finally:
            dialog.deleteLater()

    def prepare_gallery_geography(self, paths):
        if self.journey_privacy is None:
            return None

        from kim_collection_ui import run_collection_preparation
        from kim_journey_html import prepare_geographic_presentation

        paths = tuple(paths)

        presentation, current = run_collection_preparation(
            self,
            len(paths),
            lambda progress: prepare_geographic_presentation(
                paths,
                self.journey_privacy,
                self.journey_options,
                known=self.journey_observations,
                progress=progress,
            ),
        )

        self.journey_observations = current
        return presentation

    def accept(self):
        if self.finish_result is not None:
            return
        approved = self.approve_creation_target()
        if approved is None:
            return
        target = Path(approved)
        paths = self.ordered.eligible_paths()

        from kim_composition import validate_gallery_settings

        settings = {
            "title": self.title.text(),
            "author": self.author.text(),
            "columns": self.columns.value(),
            "theme": self.theme.currentData(),
            "resolution": int(self.resolution.currentData()),
            "captions": tuple(
                self.captions_by_path.get(path, Path(path).name)
                for path in paths
            ),
        }

        try:
            validate_gallery_settings(settings, len(paths))
        except ValueError as exc:
            self.status.setText(str(exc))
            return

        try:
            presentation = self.prepare_gallery_geography(paths)
        except (ValueError, OSError, InterruptedError) as exc:
            self.status.setText(str(exc))
            return

        geographic_review = ()

        if presentation is not None:
            from kim_journey_html import journey_disclosure_summary

            geographic_review = (
                (
                    "Geographic content:",
                    journey_disclosure_summary(presentation),
                ),
            )

            # An explicit privacy setting suppresses automatic
            # source-filename captions. User-authored text is retained.
            if not presentation.dataset.privacy.filenames:
                settings["captions"] = tuple(
                    self.captions_by_path.get(path, "")
                    for path in paths
                )

            settings["journey_presentation"] = presentation

        plan = self.review_creation_file(
            'Image Gallery',
            target,
            (),
            (
                ('Gallery title:', settings["title"]),
                ('Author:', settings["author"]),
                ('Columns:', settings["columns"]),
                ('Appearance:', self.theme.currentText()),
                ('Resolution:', self.resolution.currentText()),
                ('Images:', len(paths)),
                ('Output:', 'Offline HTML gallery'),
            ) + geographic_review,
            directory_output=True,
        )

        if plan is None:
            return

        plan["settings"] = settings
        self.approved_composition = plan
        self.done(QDialog.Accepted)
        return


    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent

        if (
            watched is getattr(self, "preview", None)
            and event.type() == QEvent.Wheel
            and hasattr(self, "gallery_scroll")
        ):
            delta = event.angleDelta().y()

            if delta:
                steps = max(1, abs(delta) // 120)

                self.gallery_scroll.setValue(
                    self.gallery_scroll.value()
                    + (
                        -steps if delta > 0 else steps
                    ) * self.gallery_scroll.singleStep()
                )

                event.accept()
                return True

        return super().eventFilter(watched, event)


    def caption_source_path(self, index):
        """Map a caption row to its corresponding ordered source."""
        paths = self.ordered.images.paths()
        row = index.row()

        if not 0 <= row < len(paths):
            return None

        path = paths[row]

        # Do not associate an unrelated image with a caption
        # if the model order and source order ever disagree.
        filename = index.siblingAtColumn(0).data(
            Qt.DisplayRole
        )

        if str(filename) not in (
            Path(path).name, str(path)
        ):
            return None

        return path

    def visible_caption_paths(self):
        """Return only the caption rows currently on screen."""
        if (
            getattr(self, "_creation_review_active", False)
            or self.gallery_tabs.currentIndex() != 1
            or not self.caption_table.isVisible()
        ):
            return ()

        table = self.caption_table
        model = table.model()

        if model is None or not model.rowCount():
            return ()

        first = max(0, table.rowAt(0))
        last = table.rowAt(
            max(0, table.viewport().height() - 1)
        )

        if last < 0:
            last = model.rowCount() - 1

        paths = []

        for row in range(
            first,
            min(last + 1, model.rowCount(), first + 32),
        ):
            path = self.caption_source_path(
                model.index(row, 0)
            )

            if path is not None:
                paths.append(path)

        return tuple(paths)

    def configure_caption_thumbnails(self):
        from PySide6.QtCore import QObject, QEvent
        from PySide6.QtWidgets import (
            QStyledItemDelegate,
            QStyleOptionViewItem,
            QStyle,
            QHeaderView,
        )

        dialog = self
        table = self.caption_table

        class CaptionImageDelegate(QStyledItemDelegate):
            def initStyleOption(delegate, option, index):
                super().initStyleOption(option, index)

                path = dialog.caption_source_path(index)

                if path is None:
                    return

                state = dialog.ordered.states.get(path)

                if state is None or state[0] != "Ready":
                    return

                icon = dialog.ordered.thumbnail_icon(path)

                if icon.isNull():
                    return

                option.icon = icon
                option.decorationSize = QSize(88, 64)
                option.decorationPosition = (
                    QStyleOptionViewItem.Left
                )

                option.features |= (
                    QStyleOptionViewItem.HasDecoration
                )

        class CaptionViewportFilter(QObject):
            def eventFilter(filter_self, watched, event):
                if event.type() in (
                    QEvent.Resize,
                    QEvent.Show,
                ):
                    dialog.ordered.queue_thumbnails()

                return False

        self.caption_image_delegate = (
            CaptionImageDelegate(table)
        )

        table.setItemDelegateForColumn(
            0, self.caption_image_delegate
        )

        table.setIconSize(QSize(88, 64))

        header = table.verticalHeader()

        header.setSectionResizeMode(QHeaderView.Fixed)
        header.setDefaultSectionSize(74)
        header.setMinimumSectionSize(74)

        self.caption_viewport_filter = (
            CaptionViewportFilter(table)
        )

        table.viewport().installEventFilter(
            self.caption_viewport_filter
        )

        # The ordered inventory remains the sole owner of
        # thumbnail decoding and caching.
        self.ordered.additional_visible_paths = (
            self.visible_caption_paths
        )

        table.verticalScrollBar().valueChanged.connect(
            self.ordered.queue_thumbnails
        )

        self.gallery_tabs.currentChanged.connect(
            self.ordered.queue_thumbnails
        )

        self.ordered.changed.connect(
            self.ordered.queue_thumbnails
        )

        # Repaint the table when shared thumbnails arrive.
        # No model reset, caption replacement or lost edits.
        self.ordered.thumbnail_changed.connect(
            lambda *_: table.viewport().update()
            if table.isVisible() else None
        )



PRINT_LAYOUT_PRESETS = (
    ('9x13 cm: 2x2 images, landscape', '1'),
    ('10x15 cm: 1x2 images, portrait', '2'),
    ('11.5x15 cm: 1x2 images, portrait', '3'),
    ('13x18 cm: 1x2 images, portrait', '4'),
    ('20x25 cm: 1 image, landscape', '5'),
    ('3x2 portrait album', '6'),
    ('Thumbnails: 4x5 images, portrait', '7'),
)


def print_layout_presets(units):
    """Display dimensions in the preferred units without changing layout IDs."""
    inches = {
        "1": "3.54x5.12 in",
        "2": "3.94x5.91 in",
        "3": "4.53x5.91 in",
        "4": "5.12x7.09 in",
        "5": "7.87x9.84 in",
    }

    result = []
    for caption, value in PRINT_LAYOUT_PRESETS:
        if units == "imperial" and value in inches:
            caption = inches[value] + ": " + caption.split(": ", 1)[1]
        result.append((caption, value))

    return result


class PrintLayoutDialog(OrderedImageDialog):
    """Output approval for the existing print and multi-page TIFF renderers."""

    def __init__(self, starting_dir, paths, *, tiff=False):
        super().__init__()
        self.tiff = tiff
        self.extensions = ('tiff', 'tif') if tiff else ('pdf',)
        title = 'Multi-page TIFF' if tiff else 'Print Layout PDF'
        self.setWindowTitle('KIMng - Create ' + title)
        self.setMinimumWidth(880)
        self.resize(1120, 740)
        outer, splitter, left, layout = (
            self.creation_splitter_layout()
        )
        self.ordered = CreationImages(self, title)
        self.ordered.use_expanding_image_list()
        left.addWidget(self.ordered, 1)
        self.count = QLabel()
        left.addWidget(self.count)
        if tiff:
            notice = QLabel(
                'Images are combined into one multi-page TIFF '
                'in the order shown. Originals are not changed.'
            )
            notice.setWordWrap(True)
            layout.addWidget(notice)
        form = QFormLayout()
        layout.addLayout(form)
        if not tiff:
            self.preset = QComboBox()
            from kim_location_ui import preferred_units

            for caption, value in print_layout_presets(preferred_units()):
                self.preset.addItem(caption, value)
            self.preset.setCurrentIndex(2)
            form.addRow('Print layout:', self.preset)
        self.output = QLineEdit(str(Path(starting_dir) / ('multipage.tiff' if tiff else 'printlayout.pdf')))
        self.output.setCursorPosition(0)
        browse = QPushButton('Browse…')
        row = QHBoxLayout()
        row.addWidget(self.output, 1)
        row.addWidget(browse)
        form.addRow('Save TIFF as:' if tiff else 'Save PDF as:', row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)

        layout.addWidget(QLabel(
            "Selected page preview"
            if self.tiff
            else "Page layout preview"
        ))

        if self.tiff:
            self.page_details = QLabel()
            self.page_details.setWordWrap(True)
            self.page_details.setTextInteractionFlags(
                Qt.TextSelectableByMouse
            )
            layout.addWidget(self.page_details)

        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumHeight(220)
        self.preview.setAccessibleName(
            "Selected TIFF page preview"
            if self.tiff
            else "Approximate print-layout page preview"
        )

        layout.addWidget(self.preview, 1)

        self.configure_responsive_preview(
            self.preview,
            self.update_preview,
        )

        if not self.tiff:
            self.preset.currentIndexChanged.connect(
                self.schedule_creation_preview
            )
        else:
            self.ordered.images.selectionModel().currentChanged.connect(
                self.schedule_creation_preview
            )

        self.ordered.thumbnail_changed.connect(
            self.schedule_creation_preview
        )

        self.ordered.changed.connect(
            self.schedule_creation_preview
        )

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        style_button_box(buttons)
        self.create = buttons.button(QDialogButtonBox.Ok)
        configure_review_button(self.create)
        self.add_source_notice(outer)
        outer.addWidget(buttons)
        browse.clicked.connect(self.choose_output)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.output.textChanged.connect(self.update_controls)
        self.bind_creation_updates(self.update_controls)
        self.ordered.add_initial_paths(paths)

        if self.tiff and self.ordered.images.paths():
            self.ordered.images.select_path(
                self.ordered.images.paths()[0]
            )
        self.update_controls()
        self.update_preview()


    def update_tiff_preview(self):
        paths = self.ordered.preview_paths()

        if not paths:
            self.page_details.clear()
            self.preview.clear()
            self.preview.setText("Add images to preview")
            return

        selected = self.ordered.images.current_path()

        if selected is not None and selected not in paths:
            self.page_details.setText(Path(selected).name)
            self.preview.setText(
                "Blocked: " + self.ordered.state(selected)[1]
            )
            return

        row = paths.index(selected) if selected in paths else 0
        path = paths[row]

        details = self.ordered.states[path][2]

        description = (
            f"Source {row + 1} of {len(paths)}"
            f" · {Path(path).name}"
        )

        if details is not None:
            description += (
                f"\n{details['width']} × "
                f"{details['height']} px"
            )

            if details["frames"] > 1:
                description += (
                    f" · {details['frames']} frames"
                )

        if row == 0:
            description += "\nFirst source in output order"

        self.page_details.setText(description)

        width, height = self.preview_canvas_size(
            self.preview
        )

        self.prepare_composition_preview(
            [path],
            width * 2,
            height * 2,
        )

        image = self.ordered.preview_image(path)

        if image is None or image.isNull():
            self.preview.clear()
            self.preview.setText(
                "Preview unavailable"
                if self.ordered.preview_is_unavailable(path)
                else "Loading preview…"
            )
            return

        pixmap = QPixmap.fromImage(image)

        self.preview.setPixmap(
            pixmap.scaled(
                QSize(width, height),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
        )

        self.preview.setToolTip(
            f"Selected source {row + 1} of "
            f"{len(paths)}: {Path(path).name}"
        )

    def update_preview(self, *_):
        """Approximate first page using existing cached thumbnails."""
        if self.tiff:
            self.update_tiff_preview()
            return

        # Match the seven existing kim_all print presets.
        specs = {
            '1': (2, 2, 842, 595),
            '2': (1, 2, 842, 1191),
            '3': (1, 2, 842, 1191),
            '4': (1, 2, 842, 1191),
            '5': (1, 1, 842, 595),
            '6': (3, 2, 595, 842),
            '7': (4, 5, 595, 842),
        }

        columns, rows, pw, ph = specs[self.preset.currentData()]
        paths = self.ordered.preview_paths()

        width, height = self.preview_page_geometry(
            self.preview, pw, ph
        )

        image = QImage(
            width,
            height,
            QImage.Format_ARGB32_Premultiplied,
        )

        image.fill(QColor("white"))

        painter = QPainter(image)
        painter.setRenderHint(
            QPainter.SmoothPixmapTransform,
            True,
        )

        page = QRectF(
            1,
            1,
            width - 2,
            height - 2,
        )

        painter.fillRect(page, QColor('white'))
        painter.setPen(QColor('#999999'))
        painter.drawRect(page)

        margin = max(4.0, min(width, height) * 0.045)
        gap = max(2.0, min(width, height) * 0.018)

        cell_width = (
            width - 2 * margin - (columns - 1) * gap
        ) / columns
        cell_height = (
            height - 2 * margin - (rows - 1) * gap
        ) / rows

        self.prepare_composition_preview(
            paths[:columns * rows],
            cell_width * 2,
            cell_height * 2,
        )

        for index, path in enumerate(paths[:columns * rows]):
            column = index % columns
            row = index // columns

            cell = QRectF(
                page.x() + margin + column * (cell_width + gap),
                page.y() + margin + row * (cell_height + gap),
                max(1, cell_width),
                max(1, cell_height),
            )

            painter.fillRect(cell, QColor('#cccccc'))
            self.paint_fitted_thumbnail(
                painter,
                self.ordered.preview_image(path),
                cell,
            )

        painter.end()

        self.preview.setPixmap(QPixmap.fromImage(image))
        self.preview.setToolTip(
            'Approximate first page. '
            'Final print geometry is determined by the PDF renderer.'
        )

    def choose_output(self):
        filename, _ = QFileDialog.getSaveFileName(
            self, 'Save Multi-page TIFF' if self.tiff else 'Save Print Layout PDF',
            self.output.text(), 'TIFF (*.tiff *.tif)' if self.tiff else 'PDF (*.pdf)',
            options=QFileDialog.DontConfirmOverwrite)
        if filename:
            self.output.setText(filename)

    def update_controls(self, *_):
        self.update_creation_readiness(self.extensions)

    def accept(self):
        if self.finish_result is not None:
            return
        target = self.approve_creation_target()
        if target is None:
            return
        if self.tiff:
            target = self.review_creation_file(
                'Multi-page TIFF', target, self.extensions,
                (
                    ('Format:', 'Multi-page TIFF'),
                    ('Selected images:', len(self.ordered.eligible_paths())),
                    ('Order:', 'Composition order'),
                ),
            )
            if target is None:
                return

            self.approved_composition = target
            self.done(QDialog.Accepted)
            return

        if not self.tiff:
            from kim_composition import validate_pdf_settings

            settings = {
                'layout': self.preset.currentData(),
            }

            validate_pdf_settings(
                'print',
                settings,
                len(self.ordered.eligible_paths()),
            )

            plan = self.review_creation_file(
                'Print PDF',
                target,
                self.extensions,
                (
                    ('Layout:', self.preset.currentText()),
                    ('Selected images:', len(self.ordered.eligible_paths())),
                    ('Order:', 'Composition order'),
                ),
            )

            if plan is None:
                return

            plan['settings'] = settings
            self.approved_composition = plan
            self.done(QDialog.Accepted)
            return


class TiffJoinDialog(PrintLayoutDialog):
    def __init__(self, starting_dir, paths):
        super().__init__(starting_dir, paths, tiff=True)
