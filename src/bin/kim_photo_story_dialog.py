#!/usr/bin/env python3
"""In-memory chronological Photo Story editor."""

from kim_review_ui import remember_dialog_size, restore_splitter
from kim_ui import information_heading, information_caption
from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()


from collections import OrderedDict
from dataclasses import dataclass, field, replace
from math import ceil
import os
from pathlib import Path
import sys
import uuid

from PySide6.QtCore import Qt, QSize, QTimer, Signal, QUrl, QEvent, QRect
from PySide6.QtGui import QDesktopServices, QFont, QIcon, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QComboBox,
    QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QFileDialog, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStyledItemDelegate, QStyle, QStyleOptionViewItem, QVBoxLayout, QWidget, QToolButton,
)

from kim_dialog_buttons import (
    configure_review_button,
    style_button,
    style_button_box,
)
from kim_photo_selection import CREATE_IMAGE_EXTENSIONS, ThumbnailWorker, choose_images
from kim_photo_selection import start_thumbnail_worker
from kim_process import identity


KIND_ROLE = Qt.UserRole + 1
ID_ROLE = Qt.UserRole + 2
SOURCE_ROLE = Qt.UserRole + 3


@dataclass
class StoryElement:
    """One stable entry in the chronological story."""

    kind: str
    source: str = ""
    heading: str = ""
    caption: str = ""
    text: str = ""
    description: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def title_or_text(self):
        if self.kind == "heading":
            return self.heading
        if self.kind == "text":
            return self.text
        return ""


class StorySequence:
    """Small in-memory model for ordered image, heading, and text elements."""

    KINDS = frozenset(("image", "heading", "text"))

    def __init__(self, paths=()):
        self.elements = []
        for path in paths:
            self.add_image(path)

    def get(self, element_id):
        return next(item for item in self.elements if item.id == element_id)

    def index_of(self, element_id):
        return next(i for i, item in enumerate(self.elements) if item.id == element_id)

    def insert(self, element, *, after_id=None, index=None):
        if element.kind not in self.KINDS:
            raise ValueError("Unknown story element type")
        if any(item.id == element.id for item in self.elements):
            raise ValueError("Story element IDs must be unique")
        if index is None:
            index = self.index_of(after_id) + 1 if after_id is not None else len(self.elements)
        if index < 0 or index > len(self.elements):
            raise IndexError("Story insertion position is outside the sequence")
        self.elements.insert(index, element)
        return element

    def add_image(self, path, *, index=None):
        source = os.fspath(path)
        if any(item.kind == "image" and item.source == source for item in self.elements):
            return None
        return self.insert(StoryElement("image", source=source), index=index)

    def add_heading(self, text="", *, after_id=None, index=None):
        return self.insert(StoryElement("heading", heading=text), after_id=after_id, index=index)

    def add_text(self, text="", *, after_id=None, index=None):
        return self.insert(StoryElement("text", text=text), after_id=after_id, index=index)

    def remove(self, element_id):
        return self.elements.pop(self.index_of(element_id))

    def move(self, element_id, destination):
        old = self.index_of(element_id)
        if destination < 0 or destination >= len(self.elements):
            raise IndexError("Story destination is outside the sequence")
        element = self.elements.pop(old)
        self.elements.insert(destination, element)

    def reorder(self, element_ids):
        by_id = {item.id: item for item in self.elements}
        if len(element_ids) != len(by_id) or set(element_ids) != set(by_id):
            raise ValueError("Reordering must retain every story element exactly once")
        self.elements[:] = [by_id[element_id] for element_id in element_ids]


class StoryRowDelegate(QStyledItemDelegate):
    """Paint compact editorial rows without creating one widget per element."""

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(max(
            option.fontMetrics.lineSpacing() * 3 + 16,
            option.decorationSize.height() + 16,
            78,
        ))
        return size

    def paint(self, painter, option, index):
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        styled.text = ""
        style = option.widget.style() if option.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, styled, painter, option.widget)

        rect = option.rect.adjusted(8, 4, -8, -4)
        selected = bool(option.state & QStyle.State_Selected)
        palette = option.palette
        primary = palette.color(QPalette.HighlightedText if selected else QPalette.Text)
        secondary = primary if selected else palette.color(QPalette.Text)
        if not selected:
            secondary.setAlpha(190)
        kind = index.data(KIND_ROLE)
        icon_rect = rect.adjusted(0, 4, 0, -4)
        icon_rect.setWidth(38)
        icon_rect.setHeight(min(38, icon_rect.height()))
        icon_rect.moveCenter(type(icon_rect.center())(rect.left() + 23, rect.center().y()))

        icon = index.data(Qt.DecorationRole)
        if icon and not icon.isNull():
            icon.paint(painter, icon_rect, Qt.AlignCenter)

        text_left = rect.left() + 52
        tag_font = QFont(option.font)
        if tag_font.pointSizeF() > 0:
            tag_font.setPointSizeF(max(7, tag_font.pointSizeF() - 1))
        tag_font.setBold(True)
        painter.save()
        painter.setFont(tag_font)
        painter.setPen(secondary)
        kind_label = {"image": "IMAGE", "heading": "HEADING", "text": "TEXT"}.get(kind, "")
        line = max(1, rect.height() // 3)
        tag_rect = QRect(text_left, rect.top(),
                         max(1, rect.right() - text_left), line)
        painter.drawText(tag_rect, Qt.AlignLeft | Qt.AlignVCenter, kind_label)

        primary_font = QFont(option.font)
        primary_font.setBold(True)
        painter.setFont(primary_font)
        painter.setPen(primary)
        title = index.data(Qt.DisplayRole) or ""
        primary_rect = tag_rect.translated(0, line)
        painter.drawText(primary_rect, Qt.AlignLeft | Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(
                             title, Qt.ElideRight, primary_rect.width()))

        secondary_font = QFont(option.font)
        if secondary_font.pointSizeF() > 0:
            secondary_font.setPointSizeF(max(8, secondary_font.pointSizeF() - 1))
        painter.setFont(secondary_font)
        painter.setPen(secondary)
        detail = index.data(Qt.UserRole) or ""
        detail_rect = tag_rect.translated(0, 2 * line)
        painter.drawText(detail_rect, Qt.AlignLeft | Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(
                             detail, Qt.ElideMiddle if kind == "image" else Qt.ElideRight,
                             detail_rect.width()))
        painter.restore()


class StorySequenceView(QWidget):
    """Photo Story list adapter and bounded thumbnail owner."""

    selection_changed = Signal(str)
    sequence_changed = Signal()
    idle = Signal()

    def __init__(self, parent=None, paths=()):
        super().__init__(parent)
        self.dialog = parent
        self.sequence = StorySequence()
        self.source_stamps = {}
        self.thumbnails = OrderedDict()
        self.unavailable = set()
        self.thumbnail_worker = None
        self.thumbnail_items = {}
        self.preview_path = ""
        self.stopped = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(7)

        primary_actions = QHBoxLayout()
        self.add_images_button = QPushButton("Add images…")
        self.add_heading_button = QPushButton("Add heading")
        self.add_text_button = QPushButton("Add text")
        self.add_images_button.setIcon(QIcon.fromTheme("image-x-generic"))
        self.add_heading_button.setIcon(self._icon("format-text-bold", QStyle.SP_FileDialogDetailedView))
        self.add_text_button.setIcon(self._icon("insert-text", QStyle.SP_FileDialogContentsView))
        primary_actions.addWidget(self.add_images_button)
        outer.addLayout(primary_actions)
        narrative_actions = QHBoxLayout()
        narrative_actions.addWidget(self.add_heading_button)
        narrative_actions.addWidget(self.add_text_button)
        outer.addLayout(narrative_actions)

        self.remove_button = QPushButton("Remove selected")
        self.up_button = QPushButton("Move up")
        self.down_button = QPushButton("Move down")
        self.remove_button.setIcon(self._icon("edit-delete", QStyle.SP_TrashIcon))
        self.up_button.setIcon(self._icon("go-up", QStyle.SP_ArrowUp))
        self.down_button.setIcon(self._icon("go-down", QStyle.SP_ArrowDown))
        remove_actions = QHBoxLayout()
        remove_actions.addWidget(self.remove_button)
        remove_actions.addStretch(1)
        outer.addLayout(remove_actions)
        edit_actions = QHBoxLayout()
        for button in (self.up_button, self.down_button):
            button.setMinimumWidth(0)
            edit_actions.addWidget(button, 1)
        outer.addLayout(edit_actions)

        self.list = QListWidget()
        self.list.setObjectName("storySequence")
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setDefaultDropAction(Qt.MoveAction)
        self.list.setDropIndicatorShown(True)
        self.list.setIconSize(QSize(54, 44))
        self.list.setItemDelegate(StoryRowDelegate(self.list))
        self.list.setUniformItemSizes(True)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setAccessibleName("Chronological story order")
        self.list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.list.setMinimumHeight(180)
        outer.addWidget(self.list, 1)

        self.thumbnail_timer = QTimer(self)
        self.thumbnail_timer.setSingleShot(True)
        self.thumbnail_timer.setInterval(35)
        self.thumbnail_timer.timeout.connect(self.load_thumbnails)
        self.add_images_button.clicked.connect(self.choose_images)
        self.add_heading_button.clicked.connect(self.add_heading)
        self.add_text_button.clicked.connect(self.add_text)
        self.remove_button.clicked.connect(self.remove_selected)
        self.up_button.clicked.connect(lambda: self.move_selected(-1))
        self.down_button.clicked.connect(lambda: self.move_selected(1))
        self.list.currentItemChanged.connect(self._selection_changed)
        self.list.model().rowsMoved.connect(self.sync_order)
        self.list.verticalScrollBar().valueChanged.connect(self.queue_thumbnails)
        self._update_controls()
        self.add_paths(paths)

    def _icon(self, name, fallback):
        icon = QIcon.fromTheme(name)
        return icon if not icon.isNull() else self.style().standardIcon(fallback)

    def ordered_ids(self):
        return [self.list.item(i).data(ID_ROLE) for i in range(self.list.count())]

    def selected_id(self):
        item = self.list.currentItem()
        return item.data(ID_ROLE) if item is not None else ""

    def item_for_id(self, element_id):
        return next((self.list.item(i) for i in range(self.list.count())
                     if self.list.item(i).data(ID_ROLE) == element_id), None)

    def add_paths(self, paths):
        added = []
        for raw_path in paths:
            candidate = Path(os.path.abspath(os.fspath(raw_path)))
            path = str(candidate.parent.resolve() / candidate.name)
            try:
                stamp = identity(path)
            except (OSError, ValueError):
                stamp = None
            element = self.sequence.add_image(path)
            if element is None:
                continue
            self.source_stamps[path] = stamp
            self.unavailable.discard(path)
            item = QListWidgetItem()
            item.setData(ID_ROLE, element.id)
            item.setData(KIND_ROLE, "image")
            item.setData(SOURCE_ROLE, path)
            item.setData(Qt.UserRole, Path(path).name)
            item.setIcon(self._icon("image-x-generic", QStyle.SP_FileIcon))
            self.list.addItem(item)
            added.append(element.id)
        if added:
            self._refresh_all()
            self._select_id(added[0])
            self.sequence_changed.emit()
        return added

    def choose_images(self):
        paths = [item.source for item in self.sequence.elements if item.kind == "image"]
        start = str(Path(paths[-1]).parent) if paths else str(Path.home())
        additions = choose_images(self, start, title="Add images for Photo Story",
                                  extensions=CREATE_IMAGE_EXTENSIONS)
        if additions:
            self.add_paths(additions)

    def add_heading(self, after_id=None):
        after_id = self.selected_id() if after_id is None else after_id
        element = self.sequence.add_heading(after_id=after_id or None)
        item = QListWidgetItem()
        item.setData(ID_ROLE, element.id)
        item.setData(KIND_ROLE, "heading")
        item.setData(Qt.UserRole, "Use a short section title")
        item.setIcon(self._icon("format-text-bold", QStyle.SP_FileDialogDetailedView))
        row = self.sequence.index_of(element.id)
        self.list.insertItem(row, item)
        self._refresh_item(element.id)
        self._select_id(element.id)
        self._update_controls()
        self.sequence_changed.emit()
        return element

    def add_text(self, after_id=None):
        after_id = self.selected_id() if after_id is None else after_id
        element = self.sequence.add_text(after_id=after_id or None)
        item = QListWidgetItem()
        item.setData(ID_ROLE, element.id)
        item.setData(KIND_ROLE, "text")
        item.setData(Qt.UserRole, "Add a narrative passage")
        item.setIcon(self._icon("insert-text", QStyle.SP_FileDialogContentsView))
        self.list.insertItem(self.sequence.index_of(element.id), item)
        self._refresh_item(element.id)
        self._select_id(element.id)
        self._update_controls()
        self.sequence_changed.emit()
        return element

    def remove_selected(self):
        element_id = self.selected_id()
        if element_id:
            self.remove(element_id)

    def remove(self, element_id):
        row = self.sequence.index_of(element_id)
        element = self.sequence.remove(element_id)
        if element.kind == "image":
            self.source_stamps.pop(element.source, None)
            self.thumbnails.pop(element.source, None)
            self.unavailable.discard(element.source)
        self.list.takeItem(row)
        target = min(row, self.list.count() - 1)
        self._refresh_all()
        if target >= 0:
            self.list.setCurrentRow(target)
        else:
            self._selection_changed(None, None)
        self.sequence_changed.emit()
        return element

    def move_selected(self, direction):
        element_id = self.selected_id()
        if element_id:
            self.move(element_id, self.sequence.index_of(element_id) + direction)

    def move(self, element_id, destination):
        if destination < 0 or destination >= len(self.sequence.elements):
            return False
        self.sequence.move(element_id, destination)
        item = self.item_for_id(element_id)
        self.list.takeItem(self.list.row(item))
        self.list.insertItem(destination, item)
        self._select_id(element_id)
        self._refresh_all()
        self.sequence_changed.emit()
        return True

    def update_element(self, element_id, **values):
        element = self.sequence.get(element_id)
        for key, value in values.items():
            if key not in ("heading", "caption", "text", "description"):
                raise ValueError("Unsupported story content field")
            setattr(element, key, value)
        self._refresh_item(element_id)
        self.sequence_changed.emit()

    def _select_id(self, element_id, *, scroll=True):
        item = self.item_for_id(element_id)
        if item is not None:
            self.list.setCurrentItem(item)
            if scroll:
                self.list.scrollToItem(item)
        else:
            self.list.setCurrentRow(-1)

    def _selection_changed(self, current, previous):
        del previous
        self._update_controls()
        self.selection_changed.emit(current.data(ID_ROLE) if current else "")
        self.queue_thumbnails()

    def sync_order(self, *_):
        self.sequence.reorder(self.ordered_ids())
        self._refresh_all()
        self.sequence_changed.emit()
        self._update_controls()

    def _refresh_all(self):
        self.list.blockSignals(True)
        for element in self.sequence.elements:
            self._refresh_item(element.id)
        self.list.blockSignals(False)
        self._update_controls()
        self.queue_thumbnails()

    def _refresh_item(self, element_id):
        item = self.item_for_id(element_id)
        if item is None:
            return
        element = self.sequence.get(element_id)
        if element.kind == "image":
            filename = Path(element.source).name
            item.setText(element.heading or filename)
            item.setData(Qt.UserRole, filename if element.heading else "")
            cached = self.thumbnails.get(element.source)
            if cached is not None:
                item.setIcon(QIcon(QPixmap.fromImage(cached)))
            else:
                item.setIcon(self._icon("image-x-generic", QStyle.SP_FileIcon))
            item.setToolTip(element.source)
        elif element.kind == "heading":
            item.setText(element.heading or "Untitled heading")
            item.setData(Qt.UserRole, "Section heading")
            item.setIcon(self._icon("format-text-bold", QStyle.SP_FileDialogDetailedView))
            item.setToolTip("Section heading")
        else:
            excerpt = " ".join(element.text.split())[:100] or "Empty text passage"
            item.setText(excerpt)
            item.setData(Qt.UserRole, "")
            item.setIcon(self._icon("insert-text", QStyle.SP_FileDialogContentsView))
            item.setToolTip(element.text or "Empty text passage")
        item.setData(KIND_ROLE, element.kind)

    def _update_controls(self):
        count = len(self.sequence.elements)
        row = self.list.currentRow()
        self.remove_button.setEnabled(row >= 0)
        self.up_button.setEnabled(row > 0)
        self.down_button.setEnabled(0 <= row < count - 1)

    def queue_thumbnails(self, *_):
        if not self.stopped:
            self.thumbnail_timer.start()

    def get_thumbnail(self, path):
        image = self.thumbnails.get(path)
        if image is not None:
            self.thumbnails.move_to_end(path)
        return image

    def request_preview(self, path):
        self.preview_path = path
        self.queue_thumbnails()

    def load_thumbnails(self):
        if self.stopped or self.thumbnail_worker is not None:
            return
        viewport = self.list.viewport().rect()
        visible = []
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.data(KIND_ROLE) == "image" and self.list.visualItemRect(item).intersects(viewport):
                visible.append(item.data(SOURCE_ROLE))
        canvas_visible = []
        dialog = self.dialog
        if dialog is not None and hasattr(dialog, "visible_canvas_image_sources"):
            canvas_visible = dialog.visible_canvas_image_sources()
        candidates = []
        manager_visible = ()
        if dialog is not None and dialog.collection_dialog is not None:
            manager_visible = dialog.collection_dialog.visible_image_sources()
        for path in dict.fromkeys([*manager_visible, *canvas_visible, self.preview_path, *visible]):
            if not path or path in self.unavailable or path in self.thumbnails:
                continue
            if any(item.kind == "image" and item.source == path for item in self.sequence.elements):
                candidates.append(path)
        if not candidates:
            return
        paths = candidates[:8]
        self.thumbnail_items = {path: self._image_element_id(path) for path in paths}
        self.thumbnail_worker = ThumbnailWorker(paths, QSize(480, 340), self)
        start_thumbnail_worker(self.thumbnail_worker, self._receive_thumbnail, self._thumbnails_finished)

    def _image_element_id(self, path):
        return next((item.id for item in self.sequence.elements
                     if item.kind == "image" and item.source == path), "")

    def _receive_thumbnail(self, path, image, stamp):
        if (self.stopped or self.sender() is not self.thumbnail_worker
                or self.thumbnail_items.get(path) != self._image_element_id(path)):
            return
        expected = self.source_stamps.get(path)
        try:
            valid = stamp is not None and expected is not None and stamp == expected and identity(path) == expected
        except (OSError, ValueError):
            valid = False
        if image.isNull() or not valid:
            self.unavailable.add(path)
            dialog = self.dialog
            if dialog is not None and hasattr(dialog, "_clear_canvas_thumbnail"):
                dialog._clear_canvas_thumbnail(path)
            item_id = self.thumbnail_items.get(path)
            item = self.item_for_id(item_id)
            if item is not None:
                item.setToolTip(path + "\nPreview unavailable")
        else:
            self.thumbnails[path] = image
            self.thumbnails.move_to_end(path)
            dialog = self.dialog
            if dialog is not None and hasattr(dialog, "_update_canvas_thumbnail"):
                dialog._update_canvas_thumbnail(path)
            while len(self.thumbnails) > 64:
                expired, _ = self.thumbnails.popitem(last=False)
                item = self.item_for_id(self._image_element_id(expired))
                if item is not None:
                    item.setIcon(self._icon("image-x-generic", QStyle.SP_FileIcon))
                if dialog is not None and hasattr(dialog, "_clear_canvas_thumbnail"):
                    dialog._clear_canvas_thumbnail(expired)
            self._refresh_item(self.thumbnail_items[path])
        self.sequence_changed.emit()

    def _thumbnails_finished(self):
        worker, self.thumbnail_worker = self.thumbnail_worker, None
        worker.wait()
        worker.deleteLater()
        if self.stopped:
            self.idle.emit()
        else:
            self.queue_thumbnails()

    def stop(self):
        self.stopped = True
        self.thumbnail_timer.stop()
        if self.thumbnail_worker is not None:
            self.thumbnail_worker.requestInterruption()


class StoryTextEdit(QPlainTextEdit):
    focus_entered = Signal()

    def __init__(self, placeholder="", *, minimum=96, parent=None):
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setMinimumHeight(minimum)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(8)
        self.textChanged.connect(self.fit_content)
        self.fit_content()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.focus_entered.emit()

    def fit_content(self):
        document_height = self.document().documentLayout().documentSize().height()
        metrics = self.fontMetrics()
        width = max(80, self.viewport().width() - 12)
        wrapped_lines = 0
        for paragraph in (self.toPlainText() or "").split("\n"):
            height = metrics.boundingRect(
                QRect(0, 0, width, 100000), Qt.TextWordWrap, paragraph).height()
            wrapped_lines += max(1, ceil(height / max(1, metrics.lineSpacing())))
        document_height = max(
            document_height, metrics.lineSpacing() * max(1, wrapped_lines))
        margins = self.contentsMargins()
        wanted = int(document_height + margins.top() + margins.bottom() + 36)
        self.setFixedHeight(max(self.minimumHeight(), min(560, wanted)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            QTimer.singleShot(0, self.fit_content)


class StoryCanvasBlock(QFrame):
    """Persistent editor widgets for one stable story element."""

    content_changed = Signal(str, str, str)
    focused = Signal(str)

    def __init__(self, element, parent=None, thumbnail_lookup=None):
        super().__init__(parent)
        self.element_id = element.id
        self.kind = element.kind
        self.source = element.source
        self.thumbnail_lookup = thumbnail_lookup
        self._last_preview_size = QSize()
        self.setObjectName("storyCanvasBlock")
        self.setFrameShape(QFrame.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 18)
        layout.setSpacing(10)
        header = QHBoxLayout()
        kind_label = QLabel({"image": "IMAGE", "heading": "SECTION", "text": "PASSAGE"}[element.kind])
        information_heading(kind_label, increase=0)
        header.addWidget(kind_label)
        header.addStretch(1)
        self.source_label = None
        if element.kind == "image":
            self.source_label = QLabel(Path(element.source).name)
            self.source_label.setToolTip(element.source)
            self.source_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            information_caption(self.source_label)
            header.addWidget(self.source_label)
        layout.addLayout(header)

        self.image_preview = None
        self.image_heading = None
        self.description_editor = None
        self.caption_editor = None
        self.caption_toggle = None
        self.heading_editor = None
        self.passage_editor = None
        self.caption_container = None
        if element.kind == "image":
            self.image_preview = QLabel("Image preview loads as you scroll")
            self.image_preview.setObjectName("storyCanvasImage")
            self.image_preview.setAlignment(Qt.AlignCenter)
            self.image_preview.setMinimumHeight(148)
            self.image_preview.setMaximumHeight(380)
            self.image_preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            self.image_preview.setAccessibleName("Image in story: " + Path(element.source).name)
            self.image_preview.setStyleSheet("background: palette(alternate-base); border-radius: 5px;")
            self.image_preview.installEventFilter(self)
            # Place the photograph after the optional top caption.

            self.image_heading = QLineEdit(element.heading)
            self.image_heading.setPlaceholderText("Optional caption above image")
            self.image_heading.setAccessibleName(
                "Top caption for " + Path(element.source).name)

            # Preserve existing heading data without an extra editor control.
            self.image_heading.hide()
            self.image_heading.setFocusPolicy(Qt.NoFocus)
            layout.addWidget(self.image_preview)


            description_label = QLabel("Description")
            information_heading(description_label, increase=0)
            layout.addWidget(description_label)
            self.description_editor = StoryTextEdit(
                "Write the story behind this image. Add paragraphs as needed.", minimum=96)
            self.description_editor.setAccessibleName("Description for " + Path(element.source).name)
            self.description_editor.setPlainText(element.description)
            layout.addWidget(self.description_editor)

            self.caption_toggle = QToolButton()
            self.caption_toggle.setText("Edit caption" if element.caption else "Add caption")
            self.caption_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            self.caption_toggle.setArrowType(Qt.DownArrow)
            self.caption_toggle.setCheckable(True)
            self.caption_toggle.setChecked(False)
            self.caption_toggle.setToolTip(element.caption or "Optional short caption, hidden in the gallery by default")
            self.caption_container = QWidget()
            caption_layout = QVBoxLayout(self.caption_container)
            caption_layout.setContentsMargins(0, 0, 0, 0)
            self.caption_editor = StoryTextEdit("Optional short caption", minimum=74)
            self.caption_editor.setMaximumHeight(190)
            self.caption_editor.setAccessibleName("Caption for " + Path(element.source).name)
            self.caption_editor.setPlainText(element.caption)
            caption_layout.addWidget(self.caption_editor)
            self.caption_container.setVisible(False)
            self.caption_toggle.toggled.connect(self.caption_container.setVisible)
            self.caption_toggle.toggled.connect(
                lambda checked: self.caption_toggle.setArrowType(Qt.UpArrow if checked else Qt.DownArrow))
            # Preserve legacy caption data without displaying a second
            # competing caption field in the editor.
            self.caption_toggle.hide()
            self.caption_container.hide()

            self.image_heading.textChanged.connect(
                lambda value: self.content_changed.emit(self.element_id, "heading", value))
            self.description_editor.textChanged.connect(
                lambda: self.content_changed.emit(
                    self.element_id, "description", self.description_editor.toPlainText()))
            self.caption_editor.textChanged.connect(
                lambda: self.content_changed.emit(
                    self.element_id, "caption", self.caption_editor.toPlainText()))
            self.caption_editor.textChanged.connect(self._update_caption_action)
            for control in (self.image_heading, self.description_editor, self.caption_editor):
                if isinstance(control, StoryTextEdit):
                    control.focus_entered.connect(lambda eid=self.element_id: self.focused.emit(eid))
                else:
                    control.installEventFilter(self)
        elif element.kind == "heading":
            self.heading_editor = QLineEdit(element.heading)
            self.heading_editor.setPlaceholderText("Untitled section heading")
            self.heading_editor.setAccessibleName("Section heading")
            information_heading(self.heading_editor, increase=3)
            layout.addWidget(self.heading_editor)
            self.heading_editor.textChanged.connect(
                lambda value: self.content_changed.emit(self.element_id, "heading", value))
            self.heading_editor.installEventFilter(self)
        else:
            self.passage_editor = StoryTextEdit(
                "Write a narrative passage…", minimum=136)
            self.passage_editor.setAccessibleName("Narrative passage")
            self.passage_editor.setPlainText(element.text)
            layout.addWidget(self.passage_editor)
            self.passage_editor.textChanged.connect(
                lambda: self.content_changed.emit(
                    self.element_id, "text", self.passage_editor.toPlainText()))
            self.passage_editor.focus_entered.connect(
                lambda eid=self.element_id: self.focused.emit(eid))

    def eventFilter(self, watched, event):
        if (watched is self.image_preview and event.type() == QEvent.Resize
                and self.image_preview is not None):
            QTimer.singleShot(0, self._render_image_preview)
        if event.type() == QEvent.FocusIn:
            self.focused.emit(self.element_id)
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        self.focused.emit(self.element_id)
        super().mousePressEvent(event)

    def set_image(self, image):
        if image is None or image.isNull() or self.image_preview is None:
            return
        self._render_image_preview(image)

    def _render_image_preview(self, image=None):
        if self.image_preview is None:
            return
        if image is None and self.thumbnail_lookup is not None:
            image = self.thumbnail_lookup(self.source)
        if image is None or image.isNull():
            return
        width = max(0, self.image_preview.width() - 16)
        if width <= 0:
            return
        desired_height = min(380, max(180, int(width * image.height() / max(1, image.width()))))
        if self.image_preview.height() != desired_height:
            self.image_preview.setMinimumHeight(desired_height)
            self.image_preview.setMaximumHeight(desired_height)
        available = QSize(width, max(0, self.image_preview.height() - 16))
        if available.width() <= 0 or available.height() <= 0:
            return
        if available != self._last_preview_size:
            self.image_preview.setPixmap(
                QPixmap.fromImage(image).scaled(available, Qt.KeepAspectRatio,
                                                Qt.SmoothTransformation))
            self.image_preview.setText("")
            self._last_preview_size = available

    def _update_caption_action(self):
        if self.caption_toggle is not None and self.caption_editor is not None:
            self.caption_toggle.setText(
                "Edit caption" if self.caption_editor.toPlainText() else "Add caption")

    def clear_image(self, unavailable=False):
        if self.image_preview is None:
            return
        self.image_preview.setPixmap(QPixmap())
        self._last_preview_size = QSize()
        self.image_preview.setText(
            "Image preview unavailable" if unavailable else "Image preview loads as you scroll")


class CollectionManagerDialog(QDialog):
    """Edit the owning story dialog's publication sections in place."""

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setWindowTitle("KIMng - Manage sections")
        self.setWindowModality(Qt.WindowModal)
        remember_dialog_size(
            self, "StoryCollectionManager", QSize(850, 600)
        )

        outer = QVBoxLayout(self)
        self.sections_explanation = QLabel()
        self.sections_explanation.setTextFormat(Qt.PlainText)
        self.sections_explanation.setWordWrap(True)
        outer.addWidget(self.sections_explanation)
        body = QHBoxLayout()
        outer.addLayout(body, 1)

        list_side = QVBoxLayout()
        list_side.addWidget(QLabel("Sections"))
        self.collection_list = QListWidget()
        self.collection_list.setAccessibleName("Sections")
        self.collection_list.currentRowChanged.connect(self._selection_changed)
        list_side.addWidget(self.collection_list, 1)
        list_actions = QHBoxLayout()
        self.add_button = QPushButton("Add section")
        self.remove_button = QPushButton("Remove")
        self.up_button = QPushButton("Up")
        self.up_button.setToolTip("Move section up")
        self.down_button = QPushButton("Down")
        self.down_button.setToolTip("Move section down")
        for button in (self.add_button, self.remove_button, self.up_button, self.down_button):
            list_actions.addWidget(button)
        list_side.addLayout(list_actions)
        body.addLayout(list_side, 1)

        details = QVBoxLayout()
        details.addWidget(QLabel("Section title"))
        self.title_edit = QLineEdit()
        self.title_edit.setAccessibleName("Section title")
        details.addWidget(self.title_edit)
        details.addWidget(QLabel("Description (optional)"))
        self.description_edit = QPlainTextEdit()
        self.description_edit.setAccessibleName("Section description")
        self.description_edit.setMaximumHeight(76)
        details.addWidget(self.description_edit)
        details.addWidget(QLabel("Section cover"))
        self.cover_selector = QComboBox()
        self.cover_selector.setAccessibleName("Section cover")
        details.addWidget(self.cover_selector)
        self.assignment_status = QLabel()
        self.assignment_status.setWordWrap(True)
        details.addWidget(self.assignment_status)
        details.addWidget(QLabel("Images in this publication"))
        self.image_list = QListWidget()
        self.image_list.setObjectName("sectionImageAssignments")
        self.image_list.setAccessibleName("Assign images to the selected section")
        self.image_list.setIconSize(QSize(64, 48))
        self.image_list.setUniformItemSizes(True)
        self.image_list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.image_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        details.addWidget(self.image_list, 1)
        self.narrative_toggle = QToolButton()
        self.narrative_toggle.setText("Story text")
        self.narrative_toggle.setToolTip(
            "Assign existing headings and text passages to this section.")
        self.narrative_toggle.setCheckable(True)
        details.addWidget(self.narrative_toggle)

        self.story_text_help = QLabel(
            "Choose which headings and paragraphs appear in this section.")
        self.story_text_help.setWordWrap(True)
        self.story_text_help.setVisible(False)
        details.addWidget(self.story_text_help)

        self.story_text_empty = QLabel(
            "No story text has been added.")
        self.story_text_empty.setWordWrap(True)
        self.story_text_empty.setVisible(False)
        details.addWidget(self.story_text_empty)

        self.narrative_list = QListWidget()
        self.narrative_list.setAccessibleName(
            "Assign story text to the selected section")
        self.narrative_list.setMaximumHeight(112)
        self.narrative_list.setVisible(False)
        details.addWidget(self.narrative_list)
        body.addLayout(details, 2)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        style_button_box(buttons)
        buttons.rejected.connect(self.close)
        outer.addWidget(buttons)

        self.add_button.clicked.connect(self._add)
        self.remove_button.clicked.connect(self._remove)
        self.up_button.clicked.connect(lambda: self._move(-1))
        self.down_button.clicked.connect(lambda: self._move(1))
        self.title_edit.textChanged.connect(self._details_changed)
        self.description_edit.textChanged.connect(self._details_changed)
        self.cover_selector.currentIndexChanged.connect(self._cover_changed)
        self.image_list.itemChanged.connect(self._image_assignment_changed)
        self.narrative_list.itemChanged.connect(self._narrative_assignment_changed)
        self.narrative_toggle.toggled.connect(self.narrative_list.setVisible)
        self.image_list.verticalScrollBar().valueChanged.connect(
            self.editor.sequence_view.queue_thumbnails)
        self.refresh()

    def selected_collection_id(self):
        item = self.collection_list.currentItem()
        return item.data(ID_ROLE) if item is not None else ""

    def refresh(self, selected_id=""):
        self.sections_explanation.setText({
            "travelogue": "Divide your travelogue into places, days, or stops. Select a section and choose the images that belong to it.",
            "photo-essay": "Select a section and choose its images. Headings and text can be assigned below.",
            "illustrated-story": "Divide your story into chapters or sections, then choose each section's images and text.",
            "simple-gallery": "Group related images into sections. Check an image to add it to the selected section.",
        }[self.editor.gallery_type_selector.currentData()])
        selected_id = selected_id or self.selected_collection_id() or self.editor._active_collection_id
        self.collection_list.blockSignals(True)
        self.collection_list.clear()
        selected_row = -1
        for index, collection in enumerate(self.editor.collections):
            item = QListWidgetItem(collection.title)
            item.setData(ID_ROLE, collection.id)
            self.collection_list.addItem(item)
            if collection.id == selected_id:
                selected_row = index
        self.collection_list.setCurrentRow(selected_row if selected_row >= 0 else
                                           (0 if self.editor.collections else -1))
        self.collection_list.blockSignals(False)
        self._selection_changed()
        self.editor.sequence_view.queue_thumbnails()

    def _selection_changed(self, *_):
        collection_id = self.selected_collection_id()
        self.editor._active_collection_id = collection_id
        collection = next((item for item in self.editor.collections if item.id == collection_id), None)
        self.title_edit.blockSignals(True)
        self.description_edit.blockSignals(True)
        self.cover_selector.blockSignals(True)
        self.title_edit.setText(collection.title if collection else "")
        self.description_edit.setPlainText(collection.description if collection else "")
        self.cover_selector.clear()
        if collection:
            self.cover_selector.addItem("Automatic: first image", "")
            for element_id in collection.element_ids:
                element = self.editor.sequence.get(element_id)
                if element.kind == "image":
                    self.cover_selector.addItem(element.heading or Path(element.source).name, element.id)
            cover_index = self.cover_selector.findData(collection.cover_image_id)
            if collection.cover_image_id and cover_index < 0:
                self.cover_selector.addItem("Selected section cover is unavailable", collection.cover_image_id)
                cover_index = self.cover_selector.count() - 1
            self.cover_selector.setCurrentIndex(max(0, cover_index))
        self.title_edit.blockSignals(False)
        self.description_edit.blockSignals(False)
        self.cover_selector.blockSignals(False)
        enabled = collection is not None
        for widget in (self.title_edit, self.description_edit, self.cover_selector, self.remove_button):
            widget.setEnabled(enabled)
        row = self.collection_list.currentRow()
        self.up_button.setEnabled(row > 0)
        self.down_button.setEnabled(0 <= row < len(self.editor.collections) - 1)
        self.assignment_status.setText(
            f"{len(collection.element_ids)} items in this section. Check images to move them here; uncheck to leave them unassigned."
            if collection else "Add a section, then check images to assign them.")
        self._populate_assignments()

    def _assignment_section(self, element_id):
        return next((item for item in self.editor.collections
                     if element_id in item.element_ids), None)

    def _populate_assignments(self):
        image_scroll = self.image_list.verticalScrollBar().value()
        self.image_list.blockSignals(True)
        self.narrative_list.blockSignals(True)
        self.image_list.clear()
        self.narrative_list.clear()
        selected_id = self.selected_collection_id()
        image_ids = []
        story_ids = []
        for element in self.editor.sequence.elements:
            owner = self._assignment_section(element.id)
            owner_name = owner.title if owner else "Unassigned"
            if element.kind == "image":
                label = element.heading or Path(element.source).name
                item = QListWidgetItem(f"{label}  ·  {owner_name}")
                item.setToolTip(element.source)
                item.setData(ID_ROLE, element.id)
                item.setData(SOURCE_ROLE, element.source)
                image_ids.append(element.id)
                cached = self.editor.sequence_view.get_thumbnail(element.source)
                if cached is not None:
                    item.setIcon(QIcon(QPixmap.fromImage(cached)))
                elif element.source in self.editor.sequence_view.unavailable:
                    item.setIcon(QIcon.fromTheme("image-missing"))
                else:
                    item.setIcon(QIcon.fromTheme("image-x-generic"))
                target = self.image_list
            else:
                label = element.heading if element.kind == "heading" else (
                    " ".join(element.text.split())[:80] or "Empty text passage")
                item = QListWidgetItem(f"{label}  ·  {owner_name}")
                item.setData(ID_ROLE, element.id)
                item.setIcon(QIcon.fromTheme(
                    "format-text-heading" if element.kind == "heading" else "insert-text"))
                story_ids.append(element.id)
                target = self.narrative_list
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if owner and owner.id == selected_id else Qt.Unchecked)
            if not selected_id:
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
            target.addItem(item)
        self._listed_image_ids = tuple(image_ids)
        self._listed_story_ids = tuple(story_ids)

        has_story_text = bool(story_ids)
        self.narrative_toggle.setVisible(has_story_text)
        self.story_text_help.setVisible(has_story_text)
        self.story_text_empty.setVisible(not has_story_text)

        if not has_story_text:
            self.narrative_toggle.setChecked(False)
            self.narrative_list.setVisible(False)
        else:
            self.narrative_list.setVisible(
                self.narrative_toggle.isChecked())

        self.image_list.blockSignals(False)
        self.narrative_list.blockSignals(False)
        self.image_list.verticalScrollBar().setValue(image_scroll)

    def refresh_for_story_change(self):
        images = tuple(item.id for item in self.editor.sequence.elements if item.kind == "image")
        story = tuple(item.id for item in self.editor.sequence.elements if item.kind != "image")
        if images != getattr(self, "_listed_image_ids", ()) or story != getattr(self, "_listed_story_ids", ()):
            self._populate_assignments()
        else:
            self.refresh_thumbnails()

    def refresh_thumbnails(self):
        for row in range(self.image_list.count()):
            item = self.image_list.item(row)
            source = item.data(SOURCE_ROLE)
            cached = self.editor.sequence_view.get_thumbnail(source)
            if cached is not None:
                item.setIcon(QIcon(QPixmap.fromImage(cached)))
            elif source in self.editor.sequence_view.unavailable:
                item.setIcon(QIcon.fromTheme("image-missing"))

    def visible_image_sources(self):
        if not self.isVisible():
            return ()
        viewport = self.image_list.viewport().rect()
        return tuple(self.image_list.item(row).data(SOURCE_ROLE)
                     for row in range(self.image_list.count())
                     if self.image_list.visualItemRect(self.image_list.item(row)).intersects(viewport))

    def _image_assignment_changed(self, item):
        self._assignment_changed(item)

    def _narrative_assignment_changed(self, item):
        self._assignment_changed(item)

    def _assignment_changed(self, item):
        self.editor.set_element_assignment(
            item.data(ID_ROLE), self.selected_collection_id(), item.checkState() == Qt.Checked)

    def _details_changed(self):
        title = self.title_edit.text().strip()
        if not title or not self.selected_collection_id():
            return
        previous = self.collection_list.currentItem().text()
        self.editor.edit_collection(title, self.description_edit.toPlainText())
        item = self.collection_list.currentItem()
        if item is not None:
            item.setText(title)
        if title != previous:
            self._populate_assignments()

    def _cover_changed(self, *_):
        self.editor.set_collection_cover(self.cover_selector.currentData() or "")

    def _add(self):
        used = {item.title.casefold() for item in self.editor.collections}
        number = 1
        while f"Section {number}".casefold() in used:
            number += 1
        self.editor.add_collection(f"Section {number}")
        self.title_edit.setFocus()
        self.title_edit.selectAll()

    def _remove(self):
        self.editor.remove_collection()

    def _move(self, direction):
        self.editor.move_collection(direction)

class GalleryBrandingDialog(QDialog):
    """Modal configuration dialog for gallery cover, branding, website URL, and logo."""

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setWindowTitle("KIMng - Gallery branding")
        self.setWindowModality(Qt.WindowModal)
        remember_dialog_size(
            self, "GalleryBranding", QSize(560, 440)
        )

        self._logo_source = editor._logo_source
        self._logo_source_identity = editor._logo_source_identity

        outer = QVBoxLayout(self)
        outer.setSpacing(10)

        intro = QLabel(
            "Configure an optional gallery cover image, photographer or studio branding, "
            "website URL, and raster logo. Leave fields blank to keep the default presentation."
        )
        intro.setWordWrap(True)
        outer.addWidget(intro)

        form = QFormLayout()
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)

        # Gallery cover image + thumbnail preview
        cover_box = QVBoxLayout()
        cover_box.setSpacing(6)
        self.cover_selector = QComboBox()
        self.cover_selector.setObjectName("galleryCoverSelector")
        self.cover_selector.setAccessibleName("Gallery cover image")
        default_cover_label = (
            "No cover image"
            if (editor.collections
                or editor.website_structure_selector.currentData() == "multiple-pages"
                or editor.gallery_type_selector.currentData() == "simple-gallery")
            else "Automatic (first image)"
        )
        self.cover_selector.addItem(default_cover_label, "")
        for index, element in enumerate(editor.sequence.elements, 1):
            if element.kind != "image":
                continue
            label = (element.heading or element.caption or Path(element.source).name).strip()
            self.cover_selector.addItem(f"{index}. {label}", element.id)
        current_idx = self.cover_selector.findData(editor._portfolio_cover_image_id)
        self.cover_selector.setCurrentIndex(max(0, current_idx))
        cover_box.addWidget(self.cover_selector)

        self.cover_preview = QLabel("No cover preview")
        self.cover_preview.setObjectName("galleryCoverPreview")
        self.cover_preview.setFixedSize(128, 84)
        self.cover_preview.setAlignment(Qt.AlignCenter)
        self.cover_preview.setFrameShape(QFrame.StyledPanel)
        self.cover_preview.setWordWrap(True)
        cover_box.addWidget(self.cover_preview, 0, Qt.AlignLeft)
        self.cover_selector.currentIndexChanged.connect(self._update_cover_preview)
        form.addRow("Gallery cover image", cover_box)

        self.photographer_name_edit = QLineEdit(editor._photographer_name)
        self.photographer_name_edit.setObjectName("photographerNameEdit")
        self.photographer_name_edit.setAccessibleName("Photographer or studio")
        self.photographer_name_edit.setPlaceholderText("Optional photographer or studio name")
        form.addRow("Photographer or studio", self.photographer_name_edit)

        self.copyright_notice_edit = QLineEdit(editor._copyright_notice)
        self.copyright_notice_edit.setObjectName("copyrightNoticeEdit")
        self.copyright_notice_edit.setAccessibleName("Copyright notice")
        self.copyright_notice_edit.setPlaceholderText("Optional copyright notice")
        form.addRow("Copyright notice", self.copyright_notice_edit)

        website_box = QVBoxLayout()
        website_box.setSpacing(4)
        self.website_url_edit = QLineEdit(editor._website_url)
        self.website_url_edit.setObjectName("websiteUrlEdit")
        self.website_url_edit.setAccessibleName("Website URL")
        self.website_url_edit.setPlaceholderText("Optional https://example.com")
        self.website_url_feedback = QLabel()
        self.website_url_feedback.setObjectName("websiteUrlFeedback")
        self.website_url_feedback.setWordWrap(True)
        self.website_url_feedback.hide()
        website_box.addWidget(self.website_url_edit)
        website_box.addWidget(self.website_url_feedback)
        form.addRow("Website URL", website_box)

        logo_box = QVBoxLayout()
        logo_box.setSpacing(6)
        logo_row = QHBoxLayout()
        logo_row.setSpacing(6)
        self.select_logo_button = QPushButton("Select logo…")
        self.select_logo_button.setObjectName("selectLogoButton")
        self.select_logo_button.clicked.connect(self.choose_logo)
        self.clear_logo_button = QPushButton("Clear")
        self.clear_logo_button.setObjectName("clearLogoButton")
        self.clear_logo_button.clicked.connect(self.clear_logo)
        logo_row.addWidget(self.select_logo_button)
        logo_row.addWidget(self.clear_logo_button)
        logo_row.addStretch(1)
        logo_box.addLayout(logo_row)

        self.logo_status_label = QLabel()
        self.logo_status_label.setObjectName("logoStatusLabel")
        self.logo_status_label.setWordWrap(True)
        logo_box.addWidget(self.logo_status_label)

        self.logo_preview = QLabel("No logo")
        self.logo_preview.setObjectName("galleryLogoPreview")
        self.logo_preview.setFixedSize(128, 64)
        self.logo_preview.setAlignment(Qt.AlignCenter)
        self.logo_preview.setFrameShape(QFrame.StyledPanel)
        self.logo_preview.setWordWrap(True)
        logo_box.addWidget(self.logo_preview, 0, Qt.AlignLeft)
        form.addRow("Logo", logo_box)

        outer.addLayout(form, 1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        style_button_box(self.buttons)
        self.ok_button = self.buttons.button(QDialogButtonBox.Ok)
        self.buttons.accepted.connect(self._accept_if_valid)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)

        self.website_url_edit.textChanged.connect(self._validate_url)
        self._update_cover_preview()
        self._update_logo_display()
        self._validate_url()

    def _load_preview_pixmap(self, path, target_size):
        cached = self.editor.sequence_view.thumbnails.get(path)
        if cached is not None and not cached.isNull():
            return QPixmap.fromImage(cached).scaled(
                target_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        from kim_photo_selection import read_thumbnail
        try:
            image, _ = read_thumbnail(path, target_size, allow_upscale=False)
            if not image.isNull():
                return QPixmap.fromImage(image).scaled(
                    target_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        except Exception:
            pass
        return QPixmap()

    def _update_cover_preview(self):
        cover_id = self.cover_selector.currentData() or ""
        if not cover_id:
            self.cover_preview.setPixmap(QPixmap())
            self.cover_preview.setText("No cover selected")
            return
        element = self.editor.sequence.get(cover_id)
        if element is None or not element.source:
            self.cover_preview.setPixmap(QPixmap())
            self.cover_preview.setText("Preview unavailable")
            return
        pix = self._load_preview_pixmap(element.source, QSize(120, 76))
        if not pix.isNull():
            self.cover_preview.setText("")
            self.cover_preview.setPixmap(pix)
        else:
            self.cover_preview.setPixmap(QPixmap())
            self.cover_preview.setText(Path(element.source).name)

    def _update_logo_display(self):
        if not self._logo_source:
            self.logo_status_label.setText("No logo selected")
            self.logo_status_label.setToolTip("")
            self.clear_logo_button.setEnabled(False)
            self.logo_preview.setPixmap(QPixmap())
            self.logo_preview.setText("No logo")
            return
        self.logo_status_label.setText(Path(self._logo_source).name)
        self.logo_status_label.setToolTip(self._logo_source)
        self.clear_logo_button.setEnabled(True)
        pix = self._load_preview_pixmap(self._logo_source, QSize(120, 56))
        if not pix.isNull():
            self.logo_preview.setText("")
            self.logo_preview.setPixmap(pix)
        else:
            self.logo_preview.setPixmap(QPixmap())
            self.logo_preview.setText(Path(self._logo_source).name)

    def set_logo_path(self, path):
        raw = str(path or "").strip()
        if not raw:
            self.clear_logo()
            return True
        if Path(raw).suffix.casefold() in (".svg", ".svgz"):
            QMessageBox.warning(
                self, "Unsupported logo format",
                "SVG logos are not supported. Choose a raster image such as PNG, JPEG, or WebP.",
            )
            return False
        try:
            stamp = tuple(identity(raw))
        except Exception as exc:
            QMessageBox.warning(self, "Logo unavailable", str(exc))
            return False
        self._logo_source = raw
        self._logo_source_identity = stamp
        self._update_logo_display()
        return True

    def choose_logo(self):
        selected, _ = QFileDialog.getOpenFileName(
            self, "Select logo image", self.editor.destination_parent or str(Path.home()),
            "Raster images (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff)",
        )
        if selected:
            self.set_logo_path(selected)

    def clear_logo(self):
        self._logo_source = ""
        self._logo_source_identity = None
        self._update_logo_display()

    def _validate_url(self, *_):
        from kim_story_publication import validate_website_url
        text = self.website_url_edit.text().strip()
        if not text:
            self.website_url_feedback.clear()
            self.website_url_feedback.hide()
            self.ok_button.setEnabled(True)
            return True
        try:
            validate_website_url(text)
            self.website_url_feedback.clear()
            self.website_url_feedback.hide()
            self.ok_button.setEnabled(True)
            return True
        except ValueError as exc:
            self.website_url_feedback.setText(str(exc))
            self.website_url_feedback.show()
            self.ok_button.setEnabled(False)
            return False

    def _accept_if_valid(self):
        if self._validate_url():
            self.accept()

    def values(self):
        return {
            "portfolio_cover_image_id": self.cover_selector.currentData() or "",
            "photographer_name": self.photographer_name_edit.text().strip(),
            "copyright_notice": self.copyright_notice_edit.text().strip(),
            "website_url": self.website_url_edit.text().strip(),
            "logo_source": self._logo_source,
            "logo_source_identity": self._logo_source_identity,
        }


class PhotoStoryDialog(QDialog):
    """Three-panel native editor for a single chronological photo story."""

    THEMES = {
        "editorial": ("#ffffff", "#20242a", "#68717a", "#b7bec6", "#f0f2f4", "Noto Serif", 24, "THE STORY", "Bright, elegant editorial presentation.", 1, 3, 8),
        "cinematic": ("#111318", "#f6f1e9", "#b8b4ad", "#d1a56a", "#090b0e", "Noto Serif", 28, "CINEMA JOURNAL", "Dramatic photographs and warm gold accents.", 1, 2, 4),
        "journal": ("#f5ead4", "#463729", "#75644e", "#b38b59", "#e3d2b3", "DejaVu Serif", 25, "FIELD NOTES", "Paper tones and a personal travel-journal feel.", 1, 4, 3),
        "essay": ("#edf1f3", "#182532", "#596874", "#527e94", "#dce3e7", "Noto Sans", 23, "PHOTO ESSAY", "Clean documentary presentation.", 1, 2, 2),
        "monochrome": ("#f3f3f1", "#171717", "#555555", "#222222", "#dadad8", "DejaVu Serif", 27, "BLACK / WHITE", "Monochrome photography and strong typography.", 2, 0, 0),
        "museum": ("#f6f4ee", "#292b2d", "#65635e", "#a68a59", "#e7e3d8", "DejaVu Serif", 27, "THE COLLECTION", "Quiet gallery walls and exhibition-style labels.", 1, 1, 0),
        "postcard": ("#f3dfc5", "#5a352c", "#89624f", "#bd6954", "#ead0ab", "DejaVu Serif", 26, "POSTCARDS", "Vintage warmth and nostalgic framing.", 3, 4, 9),
        "bold": ("#f7f6f1", "#10151e", "#424b58", "#ed613b", "#e1e4e8", "Noto Sans", 29, "THE BIG PICTURE", "Large typography and energetic contrast.", 3, 2, 2),
        "midnight": ("#101f35", "#f0f5ff", "#b2c6dd", "#6ebedb", "#0b182a", "Noto Serif", 27, "AFTER DARK", "Deep blue, luminous accents, and atmosphere.", 1, 2, 5),
        "golden": ("#fff3df", "#4a3324", "#8a6247", "#d99045", "#ead4b3", "DejaVu Serif", 26, "GOLDEN HOUR", "Soft cream, amber highlights, and warmth.", 1, 3, 7),
    }

    def __init__(self, paths=()):
        super().__init__()
        self.setWindowTitle("KIMng - Create a gallery")
        from PySide6.QtCore import QSettings

        self._story_geometry = QSettings("KIMng", "PhotoStoryEditor")
        available = self.screen().availableGeometry().size()
        self.setMinimumSize(
            min(820, available.width() * 8 // 10),
            min(520, available.height() * 8 // 10),
        )
        remember_dialog_size(
            self, "PhotoStoryEditor", QSize(1460, 900)
        )
        self._closing = False
        self._initial_canvas_selection = True
        self._layout_user_override = False
        self._setting_layout_from_type = False
        self.active_element_id = ""
        self._canvas_driving_selection = False
        self.canvas_blocks = {}
        self._full_story_preview_window = None
        self.destination_parent = self._initial_destination_parent(paths)
        self.destination_parent_explicit = False
        self._destination_sources = tuple(paths)
        self.collections = []
        self._active_collection_id = ""
        self.collection_dialog = None
        self.branding_dialog = None
        self._portfolio_cover_image_id = ""
        self._photographer_name = ""
        self._copyright_notice = ""
        self._website_url = ""
        self._logo_source = ""
        self._logo_source_identity = None
        self._destination_manual = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 12)
        outer.setSpacing(10)
        heading = QLabel("Create a gallery")
        information_heading(heading, increase=3)
        outer.addWidget(heading)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        outer.addWidget(self.splitter, 1)
        self._build_sequence_panel(paths)
        self._build_editor_panel()
        self._build_settings_panel()
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.setStretchFactor(2, 2)

        self.status = QLabel("Add images or story elements to begin.")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)

        self.destination_bar = QFrame()
        self.destination_bar.setObjectName("galleryDestinationBar")
        self.destination_bar.setFrameShape(QFrame.StyledPanel)
        dest_bar_layout = QVBoxLayout(self.destination_bar)
        dest_bar_layout.setContentsMargins(10, 7, 10, 7)
        dest_bar_layout.setSpacing(4)

        dest_top = QHBoxLayout()
        dest_top.setSpacing(8)
        self.destination_label = QLabel("Destination:")
        information_heading(self.destination_label, increase=0)
        dest_top.addWidget(self.destination_label)

        # Permit explicit editing of the complete output path.
        # Retain the wrapping display for long destination paths.
        self.destination_edit = QLineEdit()
        self.destination_edit.setObjectName("galleryDestinationPath")
        self.destination_edit.setAccessibleName("Gallery output path")
        self.destination_edit.setPlaceholderText(
            "Enter the complete gallery output path")
        self.destination_edit.textEdited.connect(self._destination_edited)
        self.destination_edit.textChanged.connect(self._validate_editor_destination)

        dest_top.addStretch(1)

        self.destination_button = QPushButton("Change Destination…")
        self.destination_button.setIcon(QIcon.fromTheme("folder-open"))
        self.destination_button.clicked.connect(self.change_destination)
        dest_top.addWidget(self.destination_button, 0, Qt.AlignRight)
        dest_bar_layout.addLayout(dest_top)
        dest_bar_layout.addWidget(self.destination_edit)

        self.destination_feedback = QLabel()
        self.destination_feedback.setObjectName("galleryDestinationFeedback")
        self.destination_feedback.setWordWrap(True)
        information_heading(self.destination_feedback, increase=0)
        self.destination_feedback.hide()
        dest_bar_layout.addWidget(self.destination_feedback)
        outer.addWidget(self.destination_bar)

        footer = QHBoxLayout()
        self.preview_button = QPushButton("Preview in browser")
        self.preview_button.setObjectName("previewGalleryInBrowser")
        self.preview_button.setIcon(QIcon.fromTheme(
            "internet-web-browser",
            self.style().standardIcon(QStyle.SP_BrowserReload)))
        self.preview_button.clicked.connect(self.preview_in_browser)
        self.preview_button.setIconSize(QSize(16, 16))
        self.preview_button.setMaximumWidth(170)
        self.preview_button.setAutoDefault(False)
        self.preview_button.setDefault(False)
        self.preview_button.setToolTip(
            "Open a temporary gallery preview in your browser")
        self.preview_button.setSizePolicy(
            QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.full_preview_button = self.preview_button
        footer.addWidget(self.preview_button)
        footer.addStretch(1)

        self.buttons = QDialogButtonBox()
        self.review_button = QPushButton("Review Changes…")
        self.review_button.setObjectName("primaryAction")
        configure_review_button(self.review_button)
        self.review_button.clicked.connect(self.review_publication)
        self.buttons.addButton(
            self.review_button, QDialogButtonBox.AcceptRole)

        self.cancel_button = QPushButton("Cancel")
        style_button(self.cancel_button, "cancel", workflow_colors=True)
        self.cancel_button.clicked.connect(self.reject)
        self.buttons.addButton(
            self.cancel_button, QDialogButtonBox.RejectRole)

        self.close_button = self.cancel_button
        footer.addWidget(self.buttons)
        outer.addLayout(footer)
        self._update_destination_label()
        QTimer.singleShot(0, self._validate_editor_destination)

        self.sequence_view.selection_changed.connect(self._selection_changed)
        self.sequence_view.list.itemClicked.connect(
            lambda item: self._scroll_canvas_to(item.data(ID_ROLE)))
        self.sequence_view.sequence_changed.connect(self._sequence_changed)
        self.sequence_view.idle.connect(self._finish_close_if_ready)
        self.story_title.textChanged.connect(self._update_status)
        self.story_title.textChanged.connect(self._update_destination_label)
        self.introduction.textChanged.connect(self._update_status)
        self.sequence_view.list.verticalScrollBar().valueChanged.connect(
            self.sequence_view.queue_thumbnails)
        self.canvas_scroll.verticalScrollBar().valueChanged.connect(self._canvas_scrolled)
        self._scroll_debounce = QTimer(self)
        self._scroll_debounce.setSingleShot(True)
        self._scroll_debounce.setInterval(45)
        self._scroll_debounce.timeout.connect(self._update_active_from_canvas)
        self._selection_changed(self.sequence_view.selected_id())
        self._initial_canvas_selection = False
        self._update_status()
        QTimer.singleShot(0, self._set_initial_splitter_sizes)
        self.finished.connect(self._save_story_splitter)

    def _set_initial_splitter_sizes(self):
        restore_splitter(
            self.splitter, self._story_geometry,
            "editorSplitter", [260, 520, 520]
        )

    def _save_story_splitter(self, *_):
        sizes = self.splitter.sizes()
        if sizes and all(size > 0 for size in sizes):
            self._story_geometry.setValue("editorSplitter", sizes)

    @property
    def sequence(self):
        return self.sequence_view.sequence

    def _build_sequence_panel(self, paths):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 8, 0)
        label = QLabel("Story order")
        information_heading(label, increase=1)
        layout.addWidget(label)
        self.sequence_view = StorySequenceView(self, paths)
        layout.addWidget(self.sequence_view, 1)
        self.story_list = self.sequence_view.list
        self.splitter.addWidget(panel)

    def _build_editor_panel(self):
        shell = QWidget()
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(8, 0, 8, 0)
        self.canvas_scroll = QScrollArea()
        self.canvas_scroll.setObjectName("continuousStoryCanvas")
        self.canvas_scroll.setWidgetResizable(True)
        self.canvas_scroll.setFrameShape(QFrame.NoFrame)
        self.canvas_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.canvas_scroll.setAccessibleName("Continuous story editor")
        self.canvas_content = QWidget()
        self.canvas_content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.editor_layout = QVBoxLayout(self.canvas_content)
        self.editor_layout.setContentsMargins(4, 4, 10, 26)
        self.editor_layout.setSpacing(18)

        self.story_header = QFrame()
        self.story_header.setObjectName("storyDetails")
        self.story_header.setFrameShape(QFrame.StyledPanel)
        header_layout = QVBoxLayout(self.story_header)
        header_layout.setContentsMargins(18, 16, 18, 18)
        header_layout.setSpacing(9)
        title_label = QLabel("Story title")
        information_heading(title_label, increase=0)
        self.story_title = QLineEdit()
        self.story_title.setPlaceholderText("Give your story a title")
        self.story_title.setAccessibleName("Story title")
        intro_label = QLabel("Introduction")
        information_heading(intro_label, increase=0)
        self.introduction = StoryTextEdit("Set the scene before the first image.", minimum=92)
        self.introduction.setAccessibleName("Story introduction")
        header_layout.addWidget(title_label)
        header_layout.addWidget(self.story_title)
        header_layout.addWidget(intro_label)
        header_layout.addWidget(self.introduction)
        self.editor_layout.addWidget(self.story_header)
        for element in self.sequence.elements:
            self._create_canvas_block(element)
        self.editor_layout.addStretch(1)
        self._wire_description_tab_order()
        self.canvas_scroll.setWidget(self.canvas_content)
        self.editor_scroll = self.canvas_scroll
        layout.addWidget(self.canvas_scroll, 1)
        self.splitter.addWidget(shell)

    def _build_settings_panel(self):
        panel = QWidget()
        panel.setMinimumWidth(300)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 0, 0, 0)
        layout.setSpacing(10)
        def setting_group():
            group = QVBoxLayout()
            group.setContentsMargins(0, 0, 0, 0)
            group.setSpacing(4)
            layout.addLayout(group)
            return group
        heading = QLabel("Gallery settings")
        information_heading(heading, increase=1)
        layout.addWidget(heading)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        form.setVerticalSpacing(4)
        form.setHorizontalSpacing(12)
        self.gallery_type_selector = QComboBox()
        self.gallery_type_selector.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.gallery_type_selector.setAccessibleName("Gallery type")
        for label, key in (("Travelogue", "travelogue"), ("Photo essay", "photo-essay"),
                           ("Illustrated story", "illustrated-story"),
                           ("Simple gallery", "simple-gallery")):
            self.gallery_type_selector.addItem(label, key)
        self.gallery_type_selector.setCurrentIndex(1)
        form.addRow("Gallery type", self.gallery_type_selector)

        self.visual_style_selector = QComboBox()
        self.visual_style_selector.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.visual_style_selector.setAccessibleName("Visual style")
        for label, key in (("Classic", "classic"), ("Modern", "modern"),
                           ("Dramatic", "dramatic"),
                           ("Light", "simple-light"),
                           ("Dark", "simple-dark")):
            self.visual_style_selector.addItem(label, key)
        self.visual_style_selector.setCurrentIndex(1)
        form.addRow("Visual style", self.visual_style_selector)

        self.layout_selector = QComboBox()
        self.layout_selector.setAccessibleName("Image arrangement")
        for label, key in (("One image", "one-per-section"),
                           ("Up to two images", "two-per-section"),
                           ("Adaptive", "adaptive"),
                           ("Justified", "justified"), ("Masonry", "masonry")):
            self.layout_selector.addItem(label, key)
        self.layout_selector.setItemData(0, "One image per story section", Qt.ToolTipRole)
        self.layout_selector.setItemData(1, "Up to two images per story section", Qt.ToolTipRole)
        self.layout_selector.setItemData(2, "Adaptive photographic layout", Qt.ToolTipRole)
        self.layout_selector.setItemData(3, "Images in proportional horizontal rows", Qt.ToolTipRole)
        self.layout_selector.setItemData(4, "Images in staggered columns", Qt.ToolTipRole)
        self.layout_selector.setCurrentIndex(2)
        self.layout_reset_button = QPushButton("Reset to type default")
        self.layout_reset_button.setVisible(False)
        self.layout_reset_button.clicked.connect(self._reset_layout_to_type_default)
        layout.addLayout(form)
        arrangement_group = setting_group()
        arrangement_label = QLabel("Image arrangement")
        information_heading(arrangement_label, increase=0)
        arrangement_group.addWidget(arrangement_label)
        arrangement_group.addWidget(self.layout_selector)
        arrangement_group.addWidget(self.layout_reset_button, alignment=Qt.AlignRight)

        self.style_preview_card = QFrame()
        self.style_preview_card.setObjectName("galleryStylePreview")
        self.style_preview_card.setFrameShape(QFrame.StyledPanel)
        preview_layout = QVBoxLayout(self.style_preview_card)
        preview_layout.setContentsMargins(8, 8, 8, 8)
        preview_layout.setSpacing(4)
        self.style_preview_title = QLabel("Photo essay · Modern")
        self.style_preview_title.setStyleSheet("font-weight: 700; font-size: 12px;")
        self.style_preview_image = QLabel("Selected image preview")
        self.style_preview_image.setAlignment(Qt.AlignCenter)
        self.style_preview_image.setMinimumHeight(54)
        self.style_preview_image.setMaximumHeight(92)
        self.style_preview_image.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.style_preview_image.setAccessibleName("Compact gallery appearance preview")
        self.style_preview_image.setStyleSheet("background: palette(alternate-base); border-radius: 4px;")
        self.style_preview_note = QLabel("Photography leads the sequence")
        self.style_preview_note.setWordWrap(True)
        preview_layout.addWidget(self.style_preview_title)
        preview_layout.addWidget(self.style_preview_image)
        preview_layout.addWidget(self.style_preview_note)
        arrangement_group.addWidget(self.style_preview_card)

        visibility_group = setting_group()
        self.show_captions = QCheckBox("Show captions in gallery")
        self.show_captions.setChecked(False)
        self.show_filenames = QCheckBox("Show filenames in gallery")
        self.show_filenames.setChecked(False)
        visibility_group.addWidget(self.show_captions)
        visibility_group.addWidget(self.show_filenames)
        self.show_photo_metadata = QCheckBox("Display photographic metadata")
        self.show_photo_metadata.setObjectName("showPhotoMetadataCheck")
        self.show_photo_metadata.setChecked(False)
        self.show_photo_metadata.setToolTip(
            "Include allowlisted camera, lens, focal length, aperture, shutter speed, and ISO "
            "values on gallery pages. GPS and private tags are never included.")
        visibility_group.addWidget(self.show_photo_metadata)

        self.journey_privacy = None
        self.journey_options = {}
        self.journey_observations = {}

        self.geographic_content_button = QPushButton(
            "Geographic content…"
        )

        self.geographic_content_button.clicked.connect(
            self.configure_geographic_content
        )

        visibility_group.addWidget(
            self.geographic_content_button
        )
        self.allow_downloads = QCheckBox("Show visitor download controls")
        self.allow_downloads.setObjectName("allowDownloadsCheck")
        self.allow_downloads.setChecked(False)
        self.allow_downloads.setToolTip(
            "Show download links referencing the generated full-view JPEG derivatives only.")
        visibility_group.addWidget(self.allow_downloads)
        self.allow_theme_toggle = QCheckBox("Allow visitor light/dark theme switching")
        self.allow_theme_toggle.setObjectName("allowThemeToggleCheck")
        self.allow_theme_toggle.setChecked(False)
        self.allow_theme_toggle.setToolTip(
            "Add an offline light/dark appearance toggle to generated gallery pages.")
        visibility_group.addWidget(self.allow_theme_toggle)

        quality_group = setting_group()
        quality_label = QLabel("Image quality")
        information_heading(quality_label, increase=0)
        self.image_quality_selector = QComboBox()
        self.image_quality_selector.setAccessibleName("Image quality")
        self.image_quality_selector.addItem("Compact (1600 px, quality 85)", "compact")
        self.image_quality_selector.addItem("Standard (2048 px, quality 90)", "standard")
        self.image_quality_selector.addItem("High quality (3000 px, quality 95)", "high")
        self.image_quality_selector.addItem("Custom…", "custom")
        self.image_quality_selector.setCurrentIndex(1)
        quality_group.addWidget(quality_label)
        quality_group.addWidget(self.image_quality_selector)

        self.custom_quality_panel = QWidget()
        custom_form = QFormLayout(self.custom_quality_panel)
        custom_form.setContentsMargins(0, 4, 0, 0)
        custom_form.setSpacing(6)
        self.custom_max_dim_spin = QSpinBox()
        self.custom_max_dim_spin.setRange(320, 8000)
        self.custom_max_dim_spin.setValue(2048)
        self.custom_max_dim_spin.setSuffix(" px")
        self.custom_max_dim_spin.setAccessibleName("Custom maximum dimension")
        self.custom_jpeg_quality_spin = QSpinBox()
        self.custom_jpeg_quality_spin.setRange(50, 100)
        self.custom_jpeg_quality_spin.setValue(90)
        self.custom_jpeg_quality_spin.setAccessibleName("Custom JPEG quality")
        custom_form.addRow("Max dimension:", self.custom_max_dim_spin)
        custom_form.addRow("JPEG quality:", self.custom_jpeg_quality_spin)
        self.custom_quality_panel.hide()
        quality_group.addWidget(self.custom_quality_panel)

        self.image_quality_explanation = QLabel()
        self.image_quality_explanation.setWordWrap(True)
        self.image_quality_explanation.setObjectName("imageQualityExplanation")
        quality_group.addWidget(self.image_quality_explanation)

        output_group = setting_group()
        self.output_format_selector = QComboBox()
        self.output_format_selector.setAccessibleName("Output format")
        self.output_format_selector.addItem("Gallery folder (recommended)", "folder")
        self.output_format_selector.addItem("ZIP archive", "zip")
        output_format_label = QLabel("Output format")
        information_heading(output_format_label, increase=0)
        output_group.addWidget(output_format_label)
        output_group.addWidget(self.output_format_selector)
        self.output_format_explanation = QLabel()
        self.output_format_explanation.setWordWrap(True)
        self.output_format_explanation.setObjectName("outputFormatExplanation")
        output_group.addWidget(self.output_format_explanation)

        website_group = setting_group()
        website_structure_label = QLabel("Website structure")
        information_heading(website_structure_label, increase=0)
        self.website_structure_selector = QComboBox()
        self.website_structure_selector.setAccessibleName("Website structure")
        self.website_structure_selector.addItem("Single page", "single-page")
        self.website_structure_selector.addItem("Multiple pages", "multiple-pages")
        website_group.addWidget(website_structure_label)
        website_group.addWidget(self.website_structure_selector)
        self.website_structure_explanation = QLabel()
        self.website_structure_explanation.setObjectName("websiteStructureExplanation")
        self.website_structure_explanation.setWordWrap(True)
        website_group.addWidget(self.website_structure_explanation)
        sections_group = setting_group()
        self.sections_button = QPushButton("Sections…")
        self.sections_button.setIcon(QIcon.fromTheme("folder-pictures"))
        self.sections_button.setToolTip(
            "Organize images and story content into named website sections")
        self.sections_button.clicked.connect(self.open_collections)
        sections_group.addWidget(self.sections_button, alignment=Qt.AlignLeft)
        self.sections_explanation = QLabel()
        self.sections_explanation.setWordWrap(True)
        sections_group.addWidget(self.sections_explanation)

        branding_group = setting_group()
        self.branding_button = QPushButton("Gallery branding…")
        self.branding_button.setObjectName("galleryBrandingButton")
        self.branding_button.setIcon(QIcon.fromTheme("preferences-desktop-theme"))
        self.branding_button.setToolTip(
            "Configure gallery cover image, photographer or studio name, copyright, website URL, and logo")
        self.branding_button.clicked.connect(self.open_branding_dialog)
        branding_group.addWidget(self.branding_button, alignment=Qt.AlignLeft)
        self.branding_summary = QLabel()
        self.branding_summary.setObjectName("galleryBrandingSummary")
        self.branding_summary.setWordWrap(True)
        branding_group.addWidget(self.branding_summary)

        # Retain the legacy Qt preview's theme data without exposing its old
        # ten-theme selector as if those were complete HTML visual styles.
        self.theme_selector = QComboBox(self)
        for name, key in (("Clean editorial", "editorial"), ("Cinematic dark", "cinematic"),
                          ("Travel journal", "journal"), ("Photo essay", "essay"),
                          ("Black and white", "monochrome"), ("Museum exhibit", "museum"),
                          ("Vintage postcard", "postcard"), ("Modern bold", "bold"),
                          ("Midnight blue", "midnight"), ("Golden hour", "golden")):
            self.theme_selector.addItem(name, key)
        self.theme_selector.hide()
        self.gallery_type_selector.currentIndexChanged.connect(self._gallery_type_changed)
        self.visual_style_selector.currentIndexChanged.connect(self._update_style_preview)
        self.layout_selector.currentIndexChanged.connect(self._layout_changed)
        self.output_format_selector.currentIndexChanged.connect(self._update_output_format)
        self.image_quality_selector.currentIndexChanged.connect(self._update_image_quality)
        self.website_structure_selector.currentIndexChanged.connect(
            self._update_website_structure_explanation)
        self.gallery_type_selector.currentIndexChanged.connect(
            self._update_sections_explanation)
        layout.addStretch(1)
        self._update_output_format()
        self._update_image_quality()
        self._update_website_structure_explanation()
        self._update_sections_explanation()
        self._refresh_portfolio_cover_choices()
        self._update_style_preview()
        self._update_destination_label()
        self.settings_scroll = QScrollArea()
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setFrameShape(QFrame.NoFrame)
        self.settings_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.settings_scroll.setMinimumWidth(310)
        self.settings_scroll.setAccessibleName("Gallery settings")
        self.settings_scroll.setWidget(panel)
        self.splitter.addWidget(self.settings_scroll)

    def _gallery_type_changed(self, *_):
        if not self._layout_user_override:
            from kim_story_publication import default_layout_for_type
            self._setting_layout_from_type = True
            try:
                default = default_layout_for_type(self.gallery_type_selector.currentData())
                self.layout_selector.setCurrentIndex(self.layout_selector.findData(default))
            finally:
                self._setting_layout_from_type = False
        self.layout_reset_button.setVisible(self._layout_user_override)
        self._update_style_preview()

    def _layout_changed(self, *_):
        if not self._setting_layout_from_type:
            self._layout_user_override = True
        self.layout_reset_button.setVisible(self._layout_user_override)
        self._update_style_preview()

    def _reset_layout_to_type_default(self):
        from kim_story_publication import default_layout_for_type
        self._layout_user_override = False
        self._setting_layout_from_type = True
        try:
            default = default_layout_for_type(self.gallery_type_selector.currentData())
            self.layout_selector.setCurrentIndex(self.layout_selector.findData(default))
        finally:
            self._setting_layout_from_type = False
        self.layout_reset_button.setVisible(False)
        self._update_style_preview()

    def _update_style_preview(self, *_):
        gallery_type = self.gallery_type_selector.currentData()
        visual_style = self.visual_style_selector.currentData()
        labels = {"travelogue": "Travelogue", "photo-essay": "Photo essay",
                  "illustrated-story": "Illustrated story",
                  "simple-gallery": "Simple gallery"}
        style_names = {"classic": "Classic", "modern": "Modern", "dramatic": "Dramatic",
                       "simple-light": "Light",
                       "simple-dark": "Dark"}
        notes = {
            "travelogue": "One image at a time, with generous room for the journey.",
            "photo-essay": "Photography leads, with a deliberate mix of singles and pairs.",
            "illustrated-story": "Long-form prose leads, with images supporting the story.",
            "simple-gallery": "Images in order, with descriptions directly underneath.",
        }
        self.style_preview_title.setText(
            f"{labels[gallery_type]} · {style_names[visual_style]}")
        arrangement = self.layout_selector.currentData()
        arrangement_note = {
            "one-per-section": "Displays images one at a time, with plenty of room for descriptions and storytelling.",
            "two-per-section": "Places compatible images side by side, creating balanced photographic spreads.",
            "adaptive": "Automatically combines individual images and pairs for a varied, editorial presentation.",
            "justified": "Arranges images in neat horizontal rows of equal height. Image widths adjust to fill each row without cropping. Ideal for traditional photography galleries.",
            "masonry": "Arranges images in staggered columns with different heights. Portraits and landscapes retain their proportions. Ideal for visual portfolios.",
        }[arrangement]
        self.style_preview_note.setText(f"{notes[gallery_type]}\n{arrangement_note}")
        palettes = {
            "classic": ("#edf2f7", "#152336", "#2476b3"),
            "modern": ("#f8f8f6", "#17232d", "#39718e"),
            "dramatic": ("#101114", "#f4f0e9", "#c6a979"),
            "simple-light": ("#ffffff", "#17212b", "#216c9c"),
            "simple-dark": ("#12161c", "#f1f4f7", "#7ac4f4"),
        }
        background, foreground, accent = palettes[visual_style]
        typeface = "Georgia, 'Times New Roman', serif" if visual_style != "modern" else "system-ui, sans-serif"
        ink = self.palette().windowText().color().name()
        muted = self.palette().mid().color().name()
        self.style_preview_card.setStyleSheet(
            "QFrame#galleryStylePreview { "
            "background: palette(window); "
            "border: 1px solid palette(mid); "
            "border-radius: 6px; }")
        self.style_preview_title.setStyleSheet(
            f"color: {ink}; font-size: 13px; font-weight: 700;")
        self.style_preview_note.setStyleSheet(
            f"color: {ink}; font-size: 12px;")
        self.style_preview_note.setVisible(True)
        self.style_preview_image.hide()

    def _update_style_preview_image(self):
        self.style_preview_image.hide()

    def _update_website_structure_explanation(self, *_):
        if self.website_structure_selector.currentData() == "multiple-pages":
            self.website_structure_explanation.setText(
                "Create a home page with section covers. Each section opens on its own page.")
        else:
            self.website_structure_explanation.setText(
                "Create one scrolling website. Sections appear in order, with links to jump between them.")

    def _update_sections_explanation(self, *_):
        self.sections_explanation.setText({
            "travelogue": "Organize your journey into sections for different places, days, or stops.",
            "photo-essay": "Organize your story into sections, each with its own images and text.",
            "illustrated-story": "Divide your story into chapters or sections.",
            "simple-gallery": "Group related images into named sections.",
        }[self.gallery_type_selector.currentData()])

    def _update_image_quality(self, *_):
        preset = self.image_quality_selector.currentData()
        self.custom_quality_panel.setVisible(preset == "custom")
        notes = {
            "compact": "Smaller full-view images (1600 px max, JPEG quality 85). Smaller images are never enlarged; grid thumbnails stay 640 px.",
            "standard": "Balanced full-view images (2048 px max, JPEG quality 90). Smaller images are never enlarged; grid thumbnails stay 640 px.",
            "high": "High-detail full-view images (3000 px max, JPEG quality 95). Smaller images are never enlarged; grid thumbnails stay 640 px.",
            "custom": "Custom full-view size (320–8000 px) and JPEG quality (50–100). Smaller images are never enlarged; grid thumbnails stay 640 px.",
        }
        self.image_quality_explanation.setText(notes.get(preset, ""))

    def _update_output_format(self, *_):
        if self.output_format_selector.currentData() == "zip":
            self.output_format_explanation.setText(
                "Creates one portable ZIP for transfer or archiving. Extract it to view the gallery, or upload its contents to a web host.")
        else:
            self.output_format_explanation.setText(
                "Creates a complete local gallery folder. Open index.html in a browser or upload its contents to a web host.")
        self._update_destination_label()

    def _create_canvas_block(self, element):
        block = StoryCanvasBlock(element, self.canvas_content,
                                 thumbnail_lookup=self.sequence_view.get_thumbnail)
        block.content_changed.connect(self._canvas_content_changed)
        block.focused.connect(self._canvas_field_focused)
        self.canvas_blocks[element.id] = block
        self.editor_layout.insertWidget(self.sequence.index_of(element.id) + 1, block)
        if element.kind == "image":
            block.clear_image(element.source in self.sequence_view.unavailable)
            cached = self.sequence_view.thumbnails.get(element.source)
            if cached is not None:
                block.set_image(cached)
        return block

    def _wire_description_tab_order(self):
        """Keep Tab navigation between image descriptions in story order."""
        previous = self.introduction
        for element in self.sequence.elements:
            if element.kind != "image":
                continue
            block = self.canvas_blocks.get(element.id)
            if block is None or block.description_editor is None:
                continue
            QWidget.setTabOrder(previous, block.description_editor)
            previous = block.description_editor

    def _sync_canvas_structure(self):
        wanted = [element.id for element in self.sequence.elements]
        original = set(self.canvas_blocks)
        for element_id in tuple(self.canvas_blocks):
            if element_id not in wanted:
                block = self.canvas_blocks.pop(element_id)
                self.editor_layout.removeWidget(block)
                block.deleteLater()
        for element in self.sequence.elements:
            if element.id not in self.canvas_blocks:
                self._create_canvas_block(element)
        actual = [self.editor_layout.itemAt(index).widget().element_id
                  for index in range(1, self.editor_layout.count() - 1)
                  if self.editor_layout.itemAt(index).widget() is not None
                  and hasattr(self.editor_layout.itemAt(index).widget(), "element_id")]
        if actual != wanted:
            for block in self.canvas_blocks.values():
                self.editor_layout.removeWidget(block)
            for index, element in enumerate(self.sequence.elements, 1):
                self.editor_layout.insertWidget(index, self.canvas_blocks[element.id])
        self._wire_description_tab_order()
        return any(element_id not in original for element_id in wanted)

    def canvas_element_order(self):
        return [self.editor_layout.itemAt(index).widget().element_id
                for index in range(1, self.editor_layout.count())
                if self.editor_layout.itemAt(index).widget() is not None
                and hasattr(self.editor_layout.itemAt(index).widget(), "element_id")]

    def _sequence_changed(self):
        if self.collections:
            current_ids = [element.id for element in self.sequence.elements]
            for index, collection in enumerate(self.collections):
                ids = tuple(element_id for element_id in current_ids
                            if element_id in collection.element_ids)
                self.collections[index] = replace(collection, element_ids=ids)
        if self.collection_dialog is not None:
            self.collection_dialog.refresh_for_story_change()
        self._refresh_portfolio_cover_choices()
        added = self._sync_canvas_structure()
        self._update_status()
        image_sources = tuple(
            item.source for item in self.sequence.elements if item.kind == "image")
        if image_sources != self._destination_sources:
            self._destination_sources = image_sources
            self._update_destination_label()
        if added and self.active_element_id in self.canvas_blocks:
            self._selection_changed(self.active_element_id)
        self.sequence_view.queue_thumbnails()

    def refresh_canvas_element(self, element_id):
        """Refresh a persistent block after a deliberate external model edit."""
        element = self.sequence.get(element_id)
        block = self.canvas_blocks[element_id]
        if element.kind == "image":
            for widget, value in ((block.image_heading, element.heading),
                                  (block.description_editor, element.description),
                                  (block.caption_editor, element.caption)):
                widget.blockSignals(True)
                if isinstance(widget, QLineEdit):
                    widget.setText(value)
                else:
                    widget.setPlainText(value)
                widget.blockSignals(False)
            block.caption_toggle.setText("Edit caption" if element.caption else "Add caption")
            block.caption_toggle.setToolTip(element.caption or "Optional short caption")

    def _canvas_content_changed(self, element_id, field, value):
        self.sequence_view.update_element(element_id, **{field: value})

    def _canvas_field_focused(self, element_id):
        if element_id != self.active_element_id:
            self._canvas_driving_selection = True
            self.sequence_view._select_id(element_id, scroll=False)
            self._canvas_driving_selection = False

    def _selection_changed(self, element_id):
        self.active_element_id = element_id
        element = self.sequence.get(element_id) if element_id else None
        block = self.canvas_blocks.get(element_id)
        self.image_heading = block.image_heading if block and element.kind == "image" else None
        self.image_caption = block.caption_editor if block and element.kind == "image" else None
        self.heading_editor = block.heading_editor if block and element.kind == "heading" else None
        self.text_editor = block.passage_editor if block and element.kind == "text" else None
        if (not self._initial_canvas_selection and not self._canvas_driving_selection
                and element is not None):
            QTimer.singleShot(0, lambda eid=element_id: self._scroll_canvas_to(eid))
        self._update_status()

    def _scroll_canvas_to(self, element_id):
        block = self.canvas_blocks.get(element_id)
        if block is None:
            return
        top = block.mapTo(self.canvas_scroll.viewport(), block.rect().topLeft()).y()
        bar = self.canvas_scroll.verticalScrollBar()
        target = max(0, min(bar.maximum(), bar.value() + top - 14))
        bar.setValue(target)

    def _canvas_scrolled(self, *_):
        self._scroll_debounce.start()
        self.sequence_view.queue_thumbnails()

    def _update_active_from_canvas(self):
        elements = self.sequence.elements
        if not elements:
            return
        bar = self.canvas_scroll.verticalScrollBar()
        anchor = bar.value() + 42
        selected = elements[0]
        for element in elements:
            block = self.canvas_blocks.get(element.id)
            if block is None:
                continue
            top = block.mapTo(self.canvas_content, block.rect().topLeft()).y()
            if top <= anchor:
                selected = element
            else:
                break
        if selected.id != self.active_element_id:
            self._canvas_driving_selection = True
            self.sequence_view._select_id(selected.id, scroll=False)
            self._canvas_driving_selection = False

    def visible_canvas_image_sources(self):
        bar = self.canvas_scroll.verticalScrollBar()
        top = bar.value() - 420
        bottom = bar.value() + self.canvas_scroll.viewport().height() + 420
        sources = []
        for element in self.sequence.elements:
            if element.kind != "image":
                continue
            block = self.canvas_blocks.get(element.id)
            if block is None:
                continue
            block_top = block.mapTo(self.canvas_content, block.rect().topLeft()).y()
            if top <= block_top + block.height() and block_top <= bottom:
                sources.append(element.source)
        return sources

    def _update_canvas_thumbnail(self, path):
        image = self.sequence_view.thumbnails.get(path)
        if image is None:
            return
        for element in self.sequence.elements:
            if element.kind == "image" and element.source == path:
                self.canvas_blocks[element.id].set_image(image)
        self._update_style_preview_image()

    def _clear_canvas_thumbnail(self, path):
        unavailable = path in self.sequence_view.unavailable
        for element in self.sequence.elements:
            if element.kind == "image" and element.source == path:
                self.canvas_blocks[element.id].clear_image(unavailable)
        self._update_style_preview_image()

    def _update_status(self, *_):
        elements = self.sequence.elements if hasattr(self, "sequence_view") else []
        counts = {kind: sum(item.kind == kind for item in elements)
                  for kind in ("image", "heading", "text")}
        self.status.setText(
            f"{counts['image']} images, {counts['heading']} heading{'s' if counts['heading'] != 1 else ''}, "
            f"{counts['text']} text passage{'s' if counts['text'] != 1 else ''}."
            if elements else "Add images or story elements to begin.")

    def _field_label(self, value):
        label = QLabel(value)
        information_heading(label, increase=0)
        return label

    def add_heading(self, after_id=None):
        element = self.sequence_view.add_heading(after_id)
        block = self.canvas_blocks.get(element.id)
        if block is not None and block.heading_editor is not None:
            block.heading_editor.setFocus(Qt.OtherFocusReason)
            block.heading_editor.selectAll()
        return element

    def add_text(self, after_id=None):
        element = self.sequence_view.add_text(after_id)
        block = self.canvas_blocks.get(element.id)
        if block is not None and block.passage_editor is not None:
            block.passage_editor.setFocus(Qt.OtherFocusReason)
        return element

    def add_paths(self, paths):
        return self.sequence_view.add_paths(paths)

    def move_element(self, element_id, destination):
        return self.sequence_view.move(element_id, destination)

    def remove_element(self, element_id):
        return self.sequence_view.remove(element_id)

    def open_full_story_preview(self):
        from kim_photo_story_preview import StoryPreviewWindow

        window = StoryPreviewWindow(
            self,
            title=self.story_title.text(),
            introduction=self.introduction.toPlainText(),
            elements=self.sequence.elements,
            theme_key=self.theme_selector.currentData(),
            hide_filenames=not self.show_filenames.isChecked(),
            source_stamps=self.sequence_view.source_stamps,
            source_aspects={
                path: image.width() / image.height()
                for path, image in self.sequence_view.thumbnails.items()
                if image.height() > 0
            },
        )
        self._full_story_preview_window = window
        try:
            return window.exec()
        finally:
            self._full_story_preview_window = None
            window.deleteLater()

    @staticmethod
    def _initial_destination_parent(paths):
        parents = set()
        for path in paths:
            try:
                parents.add(str(Path(path).resolve(strict=True).parent))
            except OSError:
                continue
        return next(iter(parents)) if len(parents) == 1 else ""

    def _update_destination_label(self):
        if not self.destination_parent_explicit and hasattr(
                self, "sequence_view"):
            parents = set()
            for element in self.sequence.elements:
                if element.kind != "image":
                    continue
                try:
                    parents.add(str(
                        Path(element.source).resolve(strict=True).parent))
                except OSError:
                    pass
            self.destination_parent = (
                next(iter(parents)) if len(parents) == 1 else "")

        from kim_story_publication import publication_slug
        if not getattr(self, "_destination_manual", False):
            if self.destination_parent:
                name = publication_slug(self.story_title.text())
                if (hasattr(self, "output_format_selector")
                        and self.output_format_selector.currentData()
                        == "zip"):
                    name += ".zip"
                value = str(Path(self.destination_parent) / name)
            else:
                value = ""
            if hasattr(self, "destination_edit"):
                self.destination_edit.setText(value)
        if hasattr(self, "destination_edit"):
            self.destination_label.setText(
                "Destination" if self.destination_parent
                else "Destination: choose a shared destination.")
            self._validate_editor_destination()

    def _destination_edited(self, value):
        self._destination_manual = True

    def _validate_editor_destination(self, *_):
        if not hasattr(self, "destination_edit"):
            return
        value = self.destination_edit.text().strip()
        self.destination_edit.setToolTip(value)
        problem = ""
        if not value:
            problem = "Choose a shared destination directory."
        elif not Path(value).is_absolute():
            problem = "Enter an absolute destination path."
        elif os.path.lexists(value):
            problem = (
                "The destination path already exists. "
                "Choose another output name or location."
            )
        else:
            parent = Path(value).parent
            if not parent.is_dir():
                problem = "The destination directory does not exist."
            elif not os.access(parent, os.W_OK | os.X_OK):
                problem = "The destination directory is not writable."
            elif (hasattr(self, "output_format_selector")
                  and self.output_format_selector.currentData() == "zip"
                  and Path(value).suffix.casefold() != ".zip"):
                problem = "ZIP gallery output must end in .zip."

        self.destination_feedback.setText(problem)
        self.destination_feedback.setVisible(bool(problem))
        if hasattr(self, "review_button"):
            self.review_button.setEnabled(not problem)
            self.review_button.setToolTip(
                problem if problem else "Review planned gallery output before publishing"
            )
        return not problem

    def change_destination(self):
        current = self.destination_edit.text().strip()
        start = str(Path(current).parent) if current else (
            self.destination_parent or str(Path.home()))
        selected = QFileDialog.getExistingDirectory(
            self, "Choose gallery destination directory", start,
            QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks)
        if selected:
            self.destination_parent = str(Path(selected).absolute())
            self.destination_parent_explicit = True

            if self._destination_manual and current:
                self.destination_edit.setText(
                    str(Path(self.destination_parent) / Path(current).name))
            else:
                self._update_destination_label()

    def open_collections(self):
        if self.collection_dialog is None:
            self.collection_dialog = CollectionManagerDialog(self)
        self.collection_dialog.refresh()
        self.collection_dialog.show()

    def _refresh_collection_controls(self, selected_id=""):
        if selected_id:
            self._active_collection_id = selected_id
        if self.collection_dialog is not None:
            self.collection_dialog.refresh(selected_id)

    def _selected_collection_index(self):
        return next((index for index, item in enumerate(self.collections)
                     if item.id == self._active_collection_id), -1)

    def add_collection(self, title):
        from kim_story_publication import StoryCollection
        if not title.strip():
            return
        collection = StoryCollection(uuid.uuid4().hex, title.strip(), ())
        self.collections.append(collection)
        self._refresh_collection_controls(collection.id)

    def edit_collection(self, title, description):
        index = self._selected_collection_index()
        if index < 0 or not title.strip():
            return
        self.collections[index] = replace(self.collections[index], title=title.strip(),
                                          description=description)

    def set_collection_cover(self, cover_id):
        index = self._selected_collection_index()
        if index >= 0:
            self.collections[index] = replace(self.collections[index], cover_image_id=cover_id)

    def move_collection(self, direction):
        index = self._selected_collection_index()
        destination = index + direction
        if index < 0 or destination < 0 or destination >= len(self.collections):
            return
        collection = self.collections.pop(index)
        self.collections.insert(destination, collection)
        self._refresh_collection_controls(collection.id)

    def remove_collection(self):
        index = self._selected_collection_index()
        if index < 0:
            return
        collection = self.collections[index]
        answer = QMessageBox.question(self.collection_dialog or self, "Remove section",
                                      f'Remove the "{collection.title}" section?\n'
                                      f'Its {len(collection.element_ids)} items will remain in the gallery as unassigned content.',
                                      QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if answer != QMessageBox.Yes:
            return
        self.collections.pop(index)
        self._refresh_collection_controls()

    def set_element_assignment(self, element_id, destination_id, checked):
        """Move an existing story element into or out of one section."""
        if not any(element.id == element_id for element in self.sequence.elements):
            return
        if checked and not any(item.id == destination_id for item in self.collections):
            return
        order = [item.id for item in self.sequence.elements]
        for index, section in enumerate(self.collections):
            members = set(section.element_ids)
            members.discard(element_id)
            if checked and section.id == destination_id:
                members.add(element_id)
            self.collections[index] = replace(section, element_ids=tuple(
                item_id for item_id in order if item_id in members))
        self._refresh_collection_controls(destination_id)

    def _refresh_portfolio_cover_choices(self):
        if self._portfolio_cover_image_id:
            valid_ids = {el.id for el in self.sequence.elements if el.kind == "image"}
            if self._portfolio_cover_image_id not in valid_ids:
                self._portfolio_cover_image_id = ""
        self._update_branding_summary()

    def _update_branding_summary(self):
        if not hasattr(self, "branding_summary"):
            return
        parts = []
        if self._portfolio_cover_image_id:
            el = self.sequence.get(self._portfolio_cover_image_id)
            if el is not None:
                cover_name = (el.heading or el.caption or Path(el.source).name).strip()
                parts.append(f"Cover: {cover_name}")
        if self._photographer_name:
            parts.append(f"Name: {self._photographer_name}")
        if self._copyright_notice:
            parts.append("Copyright set")
        if self._website_url:
            parts.append("Website set")
        if self._logo_source:
            parts.append(f"Logo: {Path(self._logo_source).name}")
        self.branding_summary.setText(
            " · ".join(parts) if parts else "No branding configured."
        )

    def open_branding_dialog(self):
        dialog = GalleryBrandingDialog(self)
        self.branding_dialog = dialog
        try:
            if dialog.exec() == QDialog.Accepted:
                vals = dialog.values()
                self._portfolio_cover_image_id = vals["portfolio_cover_image_id"]
                self._photographer_name = vals["photographer_name"]
                self._copyright_notice = vals["copyright_notice"]
                self._website_url = vals["website_url"]
                self._logo_source = vals["logo_source"]
                self._logo_source_identity = vals["logo_source_identity"]
                self._update_branding_summary()
                return True
            return False
        finally:
            self.branding_dialog = None
            dialog.deleteLater()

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

            if self.journey_privacy is not None:
                self.show_filenames.setChecked(
                    self.journey_privacy.filenames
                )

        finally:
            dialog.deleteLater()

    def _geographic_document(self, document):
        if self.journey_privacy is None:
            return document

        from dataclasses import replace
        from kim_collection_ui import run_collection_preparation
        from kim_journey_html import prepare_geographic_presentation

        identifiers = {
            item.source: item.id
            for item in document.elements
            if item.kind == "image"
        }

        if not identifiers:
            return document

        presentation, current = run_collection_preparation(
            self,
            len(identifiers),
            lambda progress: prepare_geographic_presentation(
                tuple(identifiers),
                self.journey_privacy,
                self.journey_options,
                known=self.journey_observations,
                identifiers=identifiers,
                progress=progress,
            ),
        )

        self.journey_observations = current

        return replace(
            document,
            journey_presentation=presentation,
            hide_filenames=not self.journey_privacy.filenames,
        )

    def _publication_document(self):
        from kim_story_publication import make_document
        document = make_document(
            self.story_title.text(), self.introduction.toPlainText(),
            self.sequence.elements,
            style=self.visual_style_selector.currentData(),
            publication_type=self.gallery_type_selector.currentData(),
            hide_filenames=not self.show_filenames.isChecked(),
            source_identities=self.sequence_view.source_stamps,
            show_captions=self.show_captions.isChecked(),
            layout=self.layout_selector.currentData(),
            output_format=self.output_format_selector.currentData(),
            website_structure=self.website_structure_selector.currentData(),
            collections=self.collections,
            image_quality_preset=self.image_quality_selector.currentData(),
            custom_max_dimension=self.custom_max_dim_spin.value(),
            custom_jpeg_quality=self.custom_jpeg_quality_spin.value(),
            portfolio_cover_image_id=self._portfolio_cover_image_id,
            photographer_name=self._photographer_name,
            copyright_notice=self._copyright_notice,
            website_url=self._website_url,
            logo_source=self._logo_source,
            logo_source_identity=self._logo_source_identity,
            show_photo_metadata=self.show_photo_metadata.isChecked(),
            allow_downloads=self.allow_downloads.isChecked(),
            allow_theme_toggle=self.allow_theme_toggle.isChecked(),
        )
        return self._geographic_document(document)

    def preview_in_browser(self):
        from kim_story_publish import prepare_for_browser
        try:
            document = self._publication_document()
            prepared = prepare_for_browser(self, document)
        except Exception as exc:
            QMessageBox.warning(self, "Gallery preview unavailable", str(exc))
            return
        if prepared is None:
            return
        index = Path(prepared.workspace) / "index.html"
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(index))):
            QMessageBox.warning(self, "Browser unavailable", "KDE could not open the local gallery preview.")

    def review_publication(self):
        from kim_story_publish import StoryReviewDialog
        if not self._validate_editor_destination():
            self.destination_edit.setFocus()
            return

        destination = self.destination_edit.text().strip()

        try:
            document = self._publication_document()
            review = StoryReviewDialog(document, destination, self)
        except Exception as exc:
            QMessageBox.warning(
                self, "Gallery plan unavailable", str(exc))
            return

        try:
            result = review.exec()
            output = (
                review.publication_path
                if result == QDialog.Accepted else "")
            cancel_story = review.cancel_requested
            reviewed_destination = review.destination
        finally:
            review.deleteLater()

        if output:
            self._destination_manual = True
            self.destination_edit.setText(output)
            self.review_button.setEnabled(False)
            self.review_button.setToolTip(
                "Choose another output name to publish again.")
            self.destination_feedback.setText(
                "Gallery created successfully: " + output)
            self.destination_feedback.show()
            return

        if reviewed_destination != destination:
            self._destination_manual = True
            self.destination_edit.setText(reviewed_destination)
            self._validate_editor_destination()

        if cancel_story:
            return

    def _finish_close_if_ready(self):
        if self._closing and self.sequence_view.thumbnail_worker is None:
            QDialog.done(self, QDialog.Rejected)

    def closeEvent(self, event):
        if self.sequence_view.thumbnail_worker is not None:
            self._closing = True
            self.sequence_view.stop()
            event.ignore()
            return
        self.sequence_view.stop()
        self._save_story_splitter()
        if not self.isMaximized() and not self.isFullScreen():
            self._story_geometry.setValue("size", self.size())
        event.accept()

    def reject(self):
        if self.sequence_view.thumbnail_worker is not None:
            self._closing = True
            self.sequence_view.stop()
            return
        self.sequence_view.stop()
        super().reject()


def main(argv=None):
    os.environ.pop("KIM_PSD_CACHE", None)

    from kim_selection import qualify_arguments

    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        paths = qualify_arguments("photo-story", arguments)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if paths is None:
        return 0

    if paths[:1] == ["--"]:
        paths = paths[1:]

    app = QApplication.instance() or QApplication(sys.argv[:1])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)
    app.setApplicationName("KIMng Photo Story")
    app.setOrganizationName("KIMng")
    dialog = PhotoStoryDialog(paths)
    return dialog.exec()


if __name__ == "__main__":
    raise SystemExit(main())
