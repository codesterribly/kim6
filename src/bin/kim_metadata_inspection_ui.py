"""Shared Qt inspection and read-only metadata presentation for Browser and Editor."""
from __future__ import annotations

import json
import re
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QAbstractItemModel, QEvent, QLocale, QModelIndex, QPersistentModelIndex,
    QRect, QSize, Qt, QThread, QTimer, Signal,
)
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
    QSizePolicy, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QToolButton, QToolTip, QTreeView,
    QVBoxLayout, QWidget,
)

from kim_dialog_buttons import style_button_box
from kim_metadata_compare import _entry_display
from kim_metadata_gps_actions import action_owner, add_field_controls, entry_key, gps_field, is_gps_entry
from kim_metadata_reader import (
    MetadataEntry, MetadataRecord, _select_fields, associated_xmp_sidecars, read_metadata, value_text,
)
from kim_metadata_sources import (
    OVERVIEW_CATALOG, OVERVIEW_DEFAULTS, PINNED_DEFAULTS, OverviewField,
    _file_stamp, _record_bytes, _record_stamp, kimng_simple_field_label, preferred_entry, source_name,
)
from kim_photo_selection import read_thumbnail
from kim_process import identity, inspection_context
from kim_translation import tr, trc, trn


DISPLAY_LIMIT = 240
TAG_FLAGS = Qt.ItemIsEnabled | Qt.ItemIsSelectable


METADATA_FAMILY_ORDER = (
    "EXIF", "MakerNotes", "IPTC-IIM", "XMP", "File information",
    "Other", "ExifTool diagnostics",
)


# ExifTool's group 1 identifies the location or namespace of a tag. These
# values are manufacturer-specific MakerNotes groups, unlike standard EXIF
# locations such as IFD0, ExifIFD and GPS.
MAKERNOTE_GROUPS = {
    "canon", "canoncustom", "canondr4", "canonraw", "casio", "dji",
    "fujifilm", "garmin", "gopro", "htc", "infiray", "insta360",
    "kodak", "leica", "minolta", "nikon", "nikoncapture", "nikoncustom",
    "nikonscan", "nikonsettings", "olympus", "oneplus", "panasonic",
    "pentax", "phaseone", "qualcomm", "ricoh", "samsung", "sanyo",
    "sigma", "sony", "sonyiDC".casefold(), "vivo",
}


def _metadata_family(entry):
    groups = [str(value).strip() for value in (entry.groups or ())]
    group0 = groups[0].casefold() if groups else ""
    group1 = groups[1].casefold() if len(groups) > 1 else ""
    if group0 == "exiftool":
        return "ExifTool diagnostics"
    if group0 == "file":
        return "File information"
    if group0 == "iptc":
        return "IPTC-IIM"
    if group0 == "xmp":
        return "XMP"
    if group0 == "makernotes" or group1 == "makernotes" or group1 in MAKERNOTE_GROUPS:
        return "MakerNotes"
    if group0 in MAKERNOTE_GROUPS:
        return "MakerNotes"
    if group0 == "exif":
        return "EXIF"
    return "Other"


def _grouped_field_name(entry):
    name = entry.name
    if not entry.language:
        return name
    language = entry.language
    if language.casefold() == "x-default":
        label = tr("default")
    else:
        language_names = {
            "de": tr("German"), "en": tr("English"), "es": tr("Spanish"),
            "fr": tr("French"), "it": tr("Italian"), "ja": tr("Japanese"),
            "ko": tr("Korean"), "pt": tr("Portuguese"), "ru": tr("Russian"),
            "zh": tr("Chinese"),
        }
        primary_language = language.split("-", 1)[0].casefold()
        label = language_names.get(primary_language, language)
        if "-" in language and primary_language in language_names:
            label += f" ({language.split('-', 1)[1]})"
    return f"{name} ({label})"


def raw_metadata_value(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)


def _text(value):
    return value_text(value)


def _compact(value):
    if isinstance(value, (dict, list)):
        parts = []
        remaining = DISPLAY_LIMIT
        for chunk in json.JSONEncoder(ensure_ascii=False).iterencode(value):
            parts.append(chunk[:remaining])
            remaining -= len(chunk)
            if remaining <= 0:
                return ''.join(parts)[:DISPLAY_LIMIT - 1] + '…'
        text = ''.join(parts)
    else:
        text = _text(value)[:DISPLAY_LIMIT + 1].replace("\r\n", "\n")
    text = text.replace("\n", " ↵ ")
    if len(text) <= DISPLAY_LIMIT:
        return text
    return text[:DISPLAY_LIMIT - 1] + "…"


def _overview_value(value):
    if isinstance(value, dict) and "x-default" in value:
        value = value["x-default"]
    if isinstance(value, list):
        return " · ".join(_text(item) for item in value)
    return _text(value)


def _format_camera_value(label, value):
    """Format common camera values for people while leaving raw tags untouched."""
    text = _overview_value(value).strip()
    if label == "Capture date":
        try:
            captured = datetime.strptime(text, "%Y:%m:%d %H:%M:%S")
            return f"{captured.strftime('%b %d, %Y').replace(' 0', ' ')} · {captured.strftime('%H:%M:%S')}"
        except ValueError:
            return text
    if label == "Image dimensions":
        match = re.fullmatch(r"\s*(\d+)\s*[x×]\s*(\d+)\s*(?:pixels?)?\s*", text, re.I)
        if match:
            return tr("{width} × {height} pixels").format(width=match.group(1), height=match.group(2))
    elif label == "ISO" and not text.casefold().startswith("iso "):
        return f"ISO {text}"
    elif label == "Exposure" and not any(text.endswith(unit) for unit in (" s", " sec", " seconds")):
        return tr("{value} s").format(value=text)
    elif label == "Aperture" and not text.casefold().startswith("f/"):
        return f"f/{text}"
    elif label == "Focal length":
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:mm)?\s*", text, re.I)
        if match:
            number = float(match.group(1))
            text = str(int(number)) if number.is_integer() else str(number)
            return tr("{value} mm").format(value=text)
    return text


def _family_display_name(family):
    return {
        "EXIF": "EXIF",
        "MakerNotes": tr("MakerNotes"),
        "IPTC-IIM": "IPTC-IIM",
        "XMP": "XMP",
        "File information": tr("File information"),
        "Other": tr("Other"),
        "ExifTool diagnostics": tr("ExifTool diagnostics"),
    }.get(family, family)


def _section_display_title(title):
    return {
        "Description": tr("Description"),
        "Creator & rights": tr("Creator & rights"),
        "Camera & capture": tr("Camera & capture"),
        "Location": tr("Location"),
        "Camera GPS location": tr("Camera GPS location"),
    }.get(title, title)


class OverviewSection(QWidget):
    """A native grid whose columns follow the available width and font size."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.fields = []
        self.columns = 0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 6, 0, 8)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(10)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def add_field(self, widget, wide=False):
        self.fields.append((widget, wide))
        self.columns = 0
        self._reflow(self.width())

    def _reflow(self, width):
        minimum = self.fontMetrics().horizontalAdvance(tr('Camera capture information')) + 24
        columns = max(1, min(3, (width + 18) // (minimum + 18)))
        if columns == self.columns:
            return
        self.columns = columns
        while self.grid.count():
            self.grid.takeAt(0)
        for column in range(3):
            self.grid.setColumnStretch(column, 1 if column < columns else 0)
        row = column = 0
        for widget, wide in self.fields:
            span = columns if wide else 1
            if column + span > columns:
                row += 1
                column = 0
            self.grid.addWidget(widget, row, column, 1, span, Qt.AlignTop)
            column += span
            if column == columns:
                row += 1
                column = 0
        self.grid.invalidate()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        self._reflow(width)
        return self.grid.totalHeightForWidth(width)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def resizeEvent(self, event):
        self._reflow(event.size().width())
        self.updateGeometry()
        super().resizeEvent(event)


@dataclass(eq=False)
class ValueNode:
    name: str
    value: object
    parent: object = None
    children: object = None
    iterator: object = None


class StructureModel(QAbstractItemModel):
    """Inspect original typed values, fetching only expanded children."""
    def __init__(self, value, parent=None):
        super().__init__(parent)
        self.root = ValueNode(tr('Value'), value, children=[])

    def columnCount(self, parent=QModelIndex()):
        return 3

    def rowCount(self, parent=QModelIndex()):
        return len(parent.internalPointer().children) if parent.isValid() and parent.column() == 0 else 0 if parent.isValid() else 1

    def index(self, row, column, parent=QModelIndex()):
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        node = parent.internalPointer().children[row] if parent.isValid() else self.root
        return self.createIndex(row, column, node)

    def parent(self, index):
        if not index.isValid() or index.internalPointer().parent is None:
            return QModelIndex()
        parent = index.internalPointer().parent
        row = parent.parent.children.index(parent) if parent.parent else 0
        return self.createIndex(row, 0, parent)

    def hasChildren(self, parent=QModelIndex()):
        if not parent.isValid():
            return True
        return parent.column() == 0 and isinstance(parent.internalPointer().value, (dict, list)) and bool(parent.internalPointer().value)

    def canFetchMore(self, parent):
        return parent.isValid() and parent.column() == 0 and self.hasChildren(parent) and len(parent.internalPointer().children) < len(parent.internalPointer().value)

    def fetchMore(self, parent):
        if not self.canFetchMore(parent):
            return
        from itertools import islice
        node = parent.internalPointer()
        if node.iterator is None:
            node.iterator = iter(node.value.items()) if isinstance(node.value, dict) else enumerate(node.value)
        children = [ValueNode(str(key), value, node, []) for key, value in islice(node.iterator, 128)]
        first = len(node.children)
        self.beginInsertRows(parent, first, first + len(children) - 1)
        node.children.extend(children)
        self.endInsertRows()

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return (
                trc('Structure column', 'Member'),
                trc('Structure column', 'Value'),
                trc('Structure column', 'Type'),
            )[section]

    def data(self, index, role=Qt.DisplayRole):
        if index.isValid() and role == Qt.DisplayRole:
            node = index.internalPointer()
            value = node.value
            if isinstance(value, (dict, list)):
                summary = trn('{count} element', '{count} elements', len(value)).format(count=len(value))
            elif value in ('', None):
                summary = tr('Explicitly empty')
            else:
                summary = _compact(value)
            return (node.name, summary, type(value).__name__)[index.column()]


class MetadataDetailsDialog(QDialog):
    """Readable provenance and lazy typed inspection shared by metadata views."""
    def __init__(self, entries, parent=None, field_name=None):
        super().__init__(parent)
        self.entries = list(entries) or [None]
        self.setWindowTitle(tr('Metadata details'))
        self.resize(740, 540)
        layout = QVBoxLayout(self)
        self.alternatives = QComboBox()
        for index, entry in enumerate(self.entries):
            if entry:
                text = tr('{name} · {group} · {source}').format(
                    name=entry.name, group=entry.group, source=Path(entry.source).name
                )
                if entry.language:
                    text += tr(' · {language}').format(language=entry.language)
            else:
                text = tr('Not present')
            self.alternatives.addItem(tr('{index}: {text}').format(index=index + 1, text=text))
        self.alternatives.setAccessibleName(tr('Available representations'))
        layout.addWidget(QLabel(tr('Available representations')))
        layout.addWidget(self.alternatives)
        form = QFormLayout()
        self.properties = {}
        for name, row_label in (
            ('Name', tr('Name')),
            ('State', tr('State')),
            ('Metadata family', tr('Metadata family')),
            ('Group', tr('Group')),
            ('Qualified identifier', tr('Qualified identifier')),
            ('Source', tr('Source')),
            ('Language', tr('Language')),
        ):
            label = QLabel()
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            self.properties[name] = label
            form.addRow(row_label, label)
        layout.addLayout(form)
        self.scalar = QPlainTextEdit()
        self.scalar.setReadOnly(True)
        layout.addWidget(self.scalar, 1)
        self.structure = QTreeView()
        self.structure.setUniformRowHeights(True)
        self.structure.header().setSectionResizeMode(QHeaderView.Stretch)
        self.expanded_structures = set()
        self.structure.expanded.connect(lambda index: self.expanded_structures.add(QPersistentModelIndex(index)))
        self.structure.collapsed.connect(lambda index: self.expanded_structures.discard(QPersistentModelIndex(index)))
        self.structure_timer = QTimer(self)
        self.structure_timer.setSingleShot(True)
        self.structure_timer.timeout.connect(self.fetch_structure_rows)
        self.structure.verticalScrollBar().valueChanged.connect(lambda value:
            self.structure_timer.start(0) if value >= self.structure.verticalScrollBar().maximum() > 0 else None)
        layout.addWidget(self.structure, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        style_button_box(buttons)
        buttons.rejected.connect(self.reject)
        self.raw_copy = buttons.addButton(tr('Copy raw value'), QDialogButtonBox.ActionRole)
        self.raw_copy.setIcon(QIcon.fromTheme('edit-copy'))
        self.raw_copy.clicked.connect(self.copy_raw)
        layout.addWidget(buttons)
        self.field_name = field_name
        self.alternatives.currentIndexChanged.connect(self.show_representation)
        self.show_representation(0)

    def show_representation(self, index):
        entry = self.entries[index]
        values = (entry.name if entry else self.field_name or tr('Field'),
                  tr('Not present') if entry is None else tr('Explicitly empty') if entry.value in ('', None, [], {}) else tr('Present'),
                  _family_display_name(_metadata_family(entry)) if entry else '', entry.group if entry else '',
                  entry.qualified_name if entry else '', entry.source if entry else '', entry.language or tr('Not specified') if entry else '')
        for label, value in zip(self.properties.values(), values):
            label.setText(value)
        structured = entry is not None and isinstance(entry.value, (dict, list))
        self.scalar.setVisible(not structured)
        self.structure.setVisible(structured)
        self.raw_copy.setEnabled(entry is not None)
        if structured:
            self.expanded_structures.clear()
            old = self.structure.model()
            self.structure.setModel(StructureModel(entry.value, self.structure))
            if old:
                old.deleteLater()
        else:
            self.scalar.setPlainText(value_text(entry.value) if entry else tr('Not present'))

    def fetch_structure_rows(self):
        scroll = self.structure.verticalScrollBar()
        if not self.isVisible() or scroll.value() < scroll.maximum():
            return
        model = self.structure.model()
        for parent in tuple(self.expanded_structures):
            if parent.isValid() and self.structure.isExpanded(parent) and model.canFetchMore(parent):
                model.fetchMore(parent)

    def copy_raw(self):
        entry = self.entries[self.alternatives.currentIndex()]
        if entry is not None:
            QApplication.clipboard().setText(raw_metadata_value(entry.value))


class PinDelegate(QStyledItemDelegate):
    """One delegate per view, with no button widgets allocated for rows."""
    toggled = Signal(object)

    def __init__(self, view, preferences, destination='overview'):
        super().__init__(view)
        self.view, self.preferences, self.destination = view, preferences, destination
        self.pressed = None
        view.setItemDelegateForColumn(0, self)
        view.viewport().installEventFilter(self)
        view.installEventFilter(self)
        view.setContextMenuPolicy(Qt.CustomContextMenu)
        view.customContextMenuRequested.connect(self.context_menu)

    def pin_rect(self, rect):
        extent = self.view.style().pixelMetric(QStyle.PM_SmallIconSize)
        return QRect(rect.left() + 4, rect.center().y() - extent // 2, extent, extent)

    def pinned(self, index):
        entry = index.data(Qt.UserRole)
        return isinstance(entry, MetadataEntry) and self.preferences.is_pinned(entry, index.model().record)

    def action_text(self, index):
        if self.destination == 'overview':
            return tr('Remove from overview') if self.pinned(index) else tr('Show in overview')
        template = tr('Remove from {destination}') if self.pinned(index) else tr('Show in {destination}')
        return template.format(destination=self.destination)

    def paint(self, painter, option, index):
        if not isinstance(index.data(Qt.UserRole), MetadataEntry):
            return super().paint(painter, option, index)

        cell = QStyleOptionViewItem(option)
        cell.rect.setLeft(
            self.pin_rect(option.rect).right() + 6
        )

        super().paint(painter, cell, index)

        rect = self.pin_rect(option.rect)

        if self.pinned(index):
            icon = QIcon.fromTheme(
                'pin',
                self.view.style().standardIcon(
                    QStyle.SP_DialogApplyButton
                ),
            )
            icon.paint(painter, rect)
            return

        # A small green plus provides an immediately
        # recognizable affordance for adding a field.
        painter.save()

        try:
            painter.setRenderHint(
                QPainter.Antialiasing, True
            )

            pen = QPen(QColor("#32a852"))
            pen.setWidthF(1.8)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)

            center = rect.center()
            half = max(3, min(rect.width(), rect.height()) // 4)

            painter.drawLine(
                center.x() - half,
                center.y(),
                center.x() + half,
                center.y(),
            )

            painter.drawLine(
                center.x(),
                center.y() - half,
                center.x(),
                center.y() + half,
            )
        finally:
            painter.restore()

    def helpEvent(self, event, view, option, index):
        if isinstance(index.data(Qt.UserRole), MetadataEntry) and self.pin_rect(option.rect).contains(event.pos()):
            QToolTip.showText(event.globalPos(), self.action_text(index), view)
            return True
        return super().helpEvent(event, view, option, index)

    def eventFilter(self, watched, event):
        if watched is self.view and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Space:
            index = self.view.currentIndex().siblingAtColumn(0)
            if isinstance(index.data(Qt.UserRole), MetadataEntry):
                self.toggled.emit(index)
                return True
        if event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease) and watched is self.view.viewport():
            index = self.view.indexAt(event.position().toPoint())
            hit = index.column() == 0 and isinstance(index.data(Qt.UserRole), MetadataEntry) and self.pin_rect(self.view.visualRect(index)).contains(event.position().toPoint())
            if event.button() == Qt.LeftButton and event.type() == QEvent.MouseButtonPress:
                self.pressed = QPersistentModelIndex(index) if hit else None
                return bool(hit)
            if self.pressed is not None:
                pressed, self.pressed = self.pressed, None
                if hit and pressed == index:
                    self.toggled.emit(index)
                return True
        return super().eventFilter(watched, event)

    def context_menu(self, point):
        index = self.view.indexAt(point)
        if not index.isValid():
            index = self.view.currentIndex()
        index = index.siblingAtColumn(0)
        if not isinstance(index.data(Qt.UserRole), MetadataEntry):
            return
        menu = QMenu(self.view)
        action = menu.addAction(self.action_text(index))
        target = QPersistentModelIndex(index)
        action.triggered.connect(lambda: self.toggled.emit(QModelIndex(target)) if target.isValid() else None)
        menu.exec(self.view.viewport().mapToGlobal(point if point.x() >= 0 else self.view.visualRect(index).center()))


class PreviewLabel(QLabel):
    """Keep the bounded decoded preview crisp and fitted after window resizing."""
    painted = Signal()
    def __init__(self, parent=None, *, responsive=False):
        super().__init__(parent)
        self.image = QImage()
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(40, 90)
        self.responsive = responsive
        self.setMaximumHeight(
            16777215 if responsive else 200
        )
        self.setSizePolicy(
            QSizePolicy.Ignored,
            QSizePolicy.Expanding
            if responsive else QSizePolicy.Preferred,
        )
        self.setWordWrap(True)

    def set_image(self, image):
        if self.image.cacheKey() == image.cacheKey() and not image.isNull():
            return
        self.image = image
        if image.isNull():
            self.setPixmap(QPixmap())
        else:
            self._fit_image()

    def _fit_image(self):
        if self.image.isNull():
            return

        available = self.contentsRect().size()

        width = min(
            available.width(),
            self.image.width(),
        )

        height = min(
            available.height(),
            self.image.height(),
        )

        if not self.responsive:
            height = min(height, 200)

        if width <= 0 or height <= 0:
            return

        pixmap = QPixmap.fromImage(self.image)

        if pixmap.isNull():
            return

        self.setPixmap(
            pixmap.scaled(
                QSize(width, height),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_image()

    def paintEvent(self, event):
        super().paintEvent(event)
        self.painted.emit()


class _DraggablePins(QListWidget):
    reordered = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setDragDropMode(QAbstractItemView.InternalMove)

    def dropEvent(self, event):
        super().dropEvent(event)
        if event.isAccepted():
            self.reordered.emit()


class OverviewFieldsDialog(QDialog):
    """Edit the shared, ordered selection without extracting metadata."""
    def __init__(self, preferences, parent=None):
        super().__init__(parent)
        self.preferences = preferences
        self.fields = list(preferences.reload().fields)
        self.baseline_fields = list(self.fields)
        self.baseline_stored = preferences.stored_fields
        self.setWindowTitle(tr('Configure pinned fields'))
        self.resize(680, 540)
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr('Search fields or enter a technical tag name'))
        layout.addWidget(self.search)
        explanation = QLabel(
            tr("Pin a field to show it in the Browser and Editor. "
               "Drag to reorder, or use Move up and Move down. "
               "Pinning does not change image metadata.")
        )
        explanation.setTextFormat(Qt.PlainText)
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        self.catalog = QListWidget()
        layout.addWidget(self.catalog)
        add = QPushButton(tr('Add field'))
        add.setIcon(QIcon.fromTheme('list-add'))
        layout.addWidget(add)
        self.selected = _DraggablePins()
        self.selected.reordered.connect(self._sync_drag_order)
        layout.addWidget(QLabel(tr('Pinned in Browser and Editor, in this order:')))
        layout.addWidget(self.selected)
        actions = QHBoxLayout()
        for text, icon, action in (
                (tr('Move up'), 'go-up', lambda: self.move(-1)),
                (tr('Move down'), 'go-down', lambda: self.move(1)),
                (tr('Unpin field'), 'list-remove', self.remove),
                (tr('Restore defaults'), 'edit-undo', self.defaults)):
            button = QPushButton(text)
            button.setIcon(QIcon.fromTheme(icon))
            button.clicked.connect(action)
            actions.addWidget(button)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        style_button_box(buttons)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search.textChanged.connect(self.refresh_catalog)
        add.clicked.connect(self.add)
        self.catalog.itemDoubleClicked.connect(lambda _item: self.add())
        self.refresh()

    def refresh_catalog(self):
        self.catalog.clear()
        needle = self.search.text().casefold()
        for field in OVERVIEW_CATALOG:
            if needle not in ' '.join((field.label, field.selector, *field.aliases)).casefold():
                continue
            pinned = any(item.key == field.key for item in self.fields)
            label = tr('{label} ({selector})').format(label=field.label, selector=field.selector)
            if pinned:
                label += tr(' · Already shown')
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, field)
            self.catalog.addItem(item)

    def refresh(self):
        row = self.selected.currentRow()
        self.selected.clear()
        for field in self.fields:
            item = QListWidgetItem("⋮⋮  " + field.label)
            item.setData(Qt.UserRole, field)
            tooltip = tr("Drag to reorder. {selector}").format(selector=field.selector)
            if field.source:
                tooltip += f" · {field.source}"
            if field.language:
                tooltip += f" · {field.language}"
            item.setToolTip(tooltip)
            self.selected.addItem(item)
        self.selected.setCurrentRow(min(max(row, 0), len(self.fields) - 1))
        self.refresh_catalog()

    def _sync_drag_order(self):
        ordered = [
            self.selected.item(i).data(Qt.UserRole)
            for i in range(self.selected.count())
        ]
        if len(ordered) == len(self.fields) and {
                field.key for field in ordered
        } == {field.key for field in self.fields}:
            self.fields = ordered
            self.refresh_catalog()

    def add(self):
        item = self.catalog.currentItem()
        text = self.search.text().strip()
        field = item.data(Qt.UserRole) if item else next((field for field in OVERVIEW_CATALOG
            if text.casefold() in (field.selector.casefold(), field.label.casefold())), OverviewField(text, text))
        try:
            if any(existing.key == field.key for existing in self.fields):
                return
            self.preferences.validate([*self.fields, field])
            self.fields.append(field)
            self.refresh()
        except ValueError as exc:
            QMessageBox.warning(self, tr('Cannot add field'), str(exc))

    def remove(self):
        row = self.selected.currentRow()
        if row >= 0:
            self.fields.pop(row)
            self.refresh()

    def move(self, delta):
        row = self.selected.currentRow()
        if 0 <= row + delta < len(self.fields):
            self.fields.insert(row + delta, self.fields.pop(row))
            self.refresh()
            self.selected.setCurrentRow(row + delta)

    def defaults(self):
        self.fields = list(PINNED_DEFAULTS)
        self.refresh()

    def save(self):
        try:
            self._sync_drag_order()
            if self.fields != self.baseline_fields:
                self.preferences.save(self.fields, expected=self.baseline_stored)
            self.accept()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr('Cannot save fields'), str(exc))


class PreviewWorker(QThread):
    completed = Signal(object, object, object)

    def __init__(self, path, parent, size=None):
        super().__init__(parent)
        self.path = path
        self.size = size or QSize(1280, 960)

    def run(self):
        stamp = _file_stamp(self.path)
        try:
            with inspection_context(cancelled=self.isInterruptionRequested):
                image, _identity = read_thumbnail(self.path, self.size)
            if _file_stamp(self.path) != stamp:
                raise ValueError(tr('Image changed while decoding its preview.'))
            preview = (image, '')
        except Exception as exc:
            preview = (QImage(), str(exc))
        if not self.isInterruptionRequested():
            self.completed.emit(self.path, preview, stamp)


class MetadataWorker(QThread):
    completed = Signal(object, object, object)

    def __init__(self, paths, parent=None, fields=None):
        super().__init__(parent)
        self.paths = list(paths)
        self.fields = fields
        self.stamps = {}
        self.weights = {}
        self.derived_fields = None
        self.derived_records = {}
        self.derived_weights = {}

    def run(self):
        if getattr(self, "_kim_parallel_prefetch", False):
            self._run_parallel_prefetch()
            return
        for path in self.paths:
            if self.isInterruptionRequested():
                break
            try:
                identity(path)
                stamp = _record_stamp(path, associated_xmp_sidecars(path))
                with inspection_context(cancelled=self.isInterruptionRequested):
                    records = read_metadata([path], fields=self.fields)
                record = records[path]
                if not record.error and _record_stamp(path, record.sidecars) != stamp:
                    raise ValueError(tr('Source or sidecars changed while reading metadata. Select the image again to retry.'))
            except Exception as exc:
                record = MetadataRecord(path, error=str(exc))
                stamp = None
            if self.isInterruptionRequested():
                break
            self.stamps[path] = stamp
            self.weights[path] = _record_bytes(record)
            if self.isInterruptionRequested():
                break
            if self.fields is None and self.derived_fields is not None and not record.error:
                selection = _select_fields(self.derived_fields)
                derived = MetadataRecord(path, [entry for entry in record.entries if selection.includes(entry)],
                                         record.sidecars, record.error, record.warnings)
                self.derived_records[path] = derived
                self.derived_weights[path] = _record_bytes(derived)
            if not self.isInterruptionRequested():
                self.completed.emit({path: record}, {}, None)

    def _run_parallel_prefetch(self):
        stamps = {}
        delivered = set()

        def deliver(record):
            if self.isInterruptionRequested():
                return

            path = record.path
            if path in delivered:
                return

            stamp = stamps.get(path)

            try:
                if not record.error and (
                    _record_stamp(path, record.sidecars) != stamp
                ):
                    raise ValueError(tr(
                        'Source or sidecars changed while reading metadata. '
                        'Select the image again to retry.'
                    ))
            except Exception as exc:
                record = MetadataRecord(path, error=str(exc))
                stamp = None

            self.stamps[path] = stamp
            self.weights[path] = _record_bytes(record)
            delivered.add(path)

            if not self.isInterruptionRequested():
                self.completed.emit({path: record}, {}, None)

        pending = []

        for path in self.paths:
            if self.isInterruptionRequested():
                return

            try:
                identity(path)
                stamps[path] = _record_stamp(
                    path, associated_xmp_sidecars(path)
                )
                pending.append(path)
            except Exception as exc:
                deliver(MetadataRecord(path, error=str(exc)))

        if not pending:
            return

        try:
            with inspection_context(
                cancelled=self.isInterruptionRequested
            ):
                records = read_metadata(
                    pending,
                    fields=self.fields,
                    image_ready=deliver,
                )

            for path in pending:
                if self.isInterruptionRequested():
                    return
                if path not in delivered:
                    deliver(records[path])

        except Exception:
            if self.isInterruptionRequested():
                return

            # Preserve per-image error isolation if a batch-level
            # reader failure prevents completion of remaining inputs.
            for path in pending:
                if self.isInterruptionRequested():
                    return
                if path in delivered:
                    continue

                try:
                    with inspection_context(
                        cancelled=self.isInterruptionRequested
                    ):
                        record = read_metadata(
                            [path], fields=self.fields
                        )[path]
                except Exception as exc:
                    record = MetadataRecord(path, error=str(exc))

                deliver(record)


class TagFilterWorker(QThread):
    completed = Signal(object, object)

    def __init__(self, record, needle, column, descending, parent):
        super().__init__(parent)
        self.record = record
        self.needle = needle.casefold().strip()
        self.column = column
        self.descending = descending

    def run(self):
        matches = []
        for row, entry in enumerate(self.record.entries):
            if self.isInterruptionRequested():
                return
            if self.needle:
                text = ' '.join((entry.name, entry.qualified_name, entry.group, entry.source,
                                 str(entry.tag_id or ''), entry.language or '', _text(entry.value)))
                if self.needle not in text.casefold():
                    continue
            matches.append(row)
        if self.column is not None:
            def key(row):
                entry = self.record.entries[row]
                return (entry.name, _compact(entry.value), entry.group, str(entry.tag_id or ''))[self.column].casefold()
            matches.sort(key=key, reverse=self.descending)
        if not self.isInterruptionRequested():
            self.completed.emit(self.record, matches)


class TagModel(QAbstractItemModel):
    """Reference the complete record; format only cells requested by Qt."""
    BATCH_SIZE = 256

    def __init__(self, grouped, parent):
        super().__init__(parent)
        self.grouped = grouped
        self.record = None
        self.rows = []
        self.families = []
        self.available = []
        self.values = OrderedDict()
        self.pin_preferences = None
        self.pin_destination = 'overview'

    def set_record(self, record, rows=None):
        self.beginResetModel()
        self.record = record
        self.values.clear()
        self.rows = list(range(len(record.entries))) if record and rows is None else list(rows or ())
        self.families = []
        if self.grouped and record:
            groups = {}
            for row in self.rows:
                groups.setdefault(_metadata_family(record.entries[row]), []).append(row)
            self.families = [(family, groups[family]) for family in METADATA_FAMILY_ORDER if family in groups]
        lengths = [len(rows) for _family, rows in self.families] if self.grouped else [len(self.rows)]
        self.available = [min(self.BATCH_SIZE, length) for length in lengths]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid():
            if not self.grouped or parent.internalId() or parent.column():
                return 0
            return self.available[parent.row()]
        return len(self.families) if self.grouped else self.available[0] if self.available else 0

    def canFetchMore(self, parent=QModelIndex()):
        if self.grouped:
            return (parent.isValid() and not parent.internalId() and parent.column() == 0 and
                    self.available[parent.row()] < len(self.families[parent.row()][1]))
        return not parent.isValid() and bool(self.available) and self.available[0] < len(self.rows)

    def fetchMore(self, parent=QModelIndex()):
        if not self.canFetchMore(parent):
            return
        group = parent.row() if self.grouped else 0
        total = len(self.families[group][1]) if self.grouped else len(self.rows)
        start = self.available[group]
        end = min(start + self.BATCH_SIZE, total)
        self.beginInsertRows(parent, start, end - 1)
        self.available[group] = end
        self.endInsertRows()

    def columnCount(self, parent=QModelIndex()):
        return 2 if self.grouped else 4

    def index(self, row, column, parent=QModelIndex()):
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        return self.createIndex(row, column, parent.row() + 1 if parent.isValid() else 0)

    def parent(self, index):
        if self.grouped and index.isValid() and index.internalId():
            return self.createIndex(index.internalId() - 1, 0, 0)
        return QModelIndex()

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return (
                (trc('Tag column', 'Field'), trc('Tag column', 'Value'))[section]
                if self.grouped
                else (
                    trc('Tag column', 'Tag'),
                    trc('Tag column', 'Value'),
                    trc('Tag column', 'Group'),
                    trc('Tag column', 'Identifier'),
                )[section]
            )
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        return Qt.ItemIsEnabled if self.grouped and not index.internalId() else TAG_FLAGS

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or self.record is None:
            return None
        if self.grouped and not index.internalId():
            family, rows = self.families[index.row()]
            if role == Qt.DisplayRole and index.column() == 0:
                return tr('{family} ({count})').format(family=_family_display_name(family), count=len(rows))
            if role == Qt.UserRole + 1:
                return family
            if role == Qt.FontRole:
                font = QFont()
                font.setBold(True)
                return font
            return None
        row = (self.families[index.internalId() - 1][1][index.row()]
               if self.grouped else self.rows[index.row()])
        entry = self.record.entries[row]
        if role == Qt.UserRole:
            return entry
        if role == Qt.AccessibleDescriptionRole and self.pin_preferences is not None:
            pinned = self.pin_preferences.is_pinned(entry, self.record)
            if self.pin_destination == 'overview':
                return (
                    tr('Remove from overview. Press Space or open the context menu.')
                    if pinned
                    else tr('Show in overview. Press Space or open the context menu.')
                )
            template = (
                tr('Remove from {destination}. Press Space or open the context menu.')
                if pinned
                else tr('Show in {destination}. Press Space or open the context menu.')
            )
            return template.format(destination=self.pin_destination)
        if role == Qt.ToolTipRole:
            return tr('{qualified}\n{source}\nSelect this tag for its complete value.').format(
                qualified=entry.qualified_name, source=entry.source
            )
        if role != Qt.DisplayRole:
            return None
        if index.column() == 0:
            return _grouped_field_name(entry)
        if index.column() == 1:
            if row not in self.values:
                self.values[row] = _entry_display(entry) if isinstance(entry.value, (dict, list)) else _compact(entry.value)
                if len(self.values) > 512:
                    self.values.popitem(last=False)
            return self.values[row]
        if index.column() == 2:
            return entry.group
        parts = []
        if entry.tag_id is not None:
            parts.append(tr('ID {tag_id}').format(tag_id=entry.tag_id))
        if entry.language:
            parts.append(tr('language {language}').format(language=entry.language))
        if entry.source != self.record.path:
            parts.append(Path(entry.source).name)
        return '; '.join(parts)


class OverviewPresentation:
    """Shared read-only field presentation; extraction remains owned by each window."""

    def _entries(self, record, names):
        if not record:
            return []
        wanted = {name.casefold() for name in names}
        return [entry for entry in record.entries if entry.name.casefold() in wanted]


    @staticmethod
    def _subdued_label(text, parent=None):
        label = QLabel(text, parent)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        label.setForegroundRole(QPalette.PlaceholderText)
        return label


    @staticmethod
    def _content_label(text, parent=None, prominent=False):
        label = QLabel(text, parent)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        from kim_ui import information_value
        information_value(label, increase=3 if prominent else 2)
        label.setMinimumWidth(0)
        return label


    def _section_heading(self, title, first=False):
        if not first:
            self.overview_layout.addSpacing(13)
            separator = QFrame()
            separator.setFrameShape(QFrame.HLine)
            separator.setFrameShadow(QFrame.Plain)
            separator.setStyleSheet("color: palette(midlight)")
            self.overview_layout.addWidget(separator)
            self.overview_layout.addSpacing(10)
        if title not in self.section_expanded:
            self.section_expanded[title] = self.settings.value(f'overview/expanded/{title}', True, type=bool)
        expanded = self.section_expanded[title]
        display_title = _section_display_title(title)
        heading = QToolButton()
        heading.setText(display_title.replace("&", "&&"))
        heading.setAccessibleName(display_title)
        heading.setCheckable(True)
        heading.setChecked(expanded)
        heading.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        heading.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        heading.setAutoRaise(True)
        font = heading.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 1)
        heading.setFont(font)
        body = OverviewSection()
        body.setVisible(expanded)
        heading.toggled.connect(lambda value, name=title, content=body, button=heading:
                                self._set_section_expanded(name, value, content, button))
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(6)
        header_row.addWidget(heading)

        if title == 'Location':
            open_map = getattr(self, 'view_gps_on_map', None)
            if open_map is None and self.parent() is not None:
                open_map = getattr(self.parent(), 'view_gps_on_map', None)
            if callable(open_map):
                globe = QToolButton()
                globe.setObjectName('viewGpsOnMap')
                globe_image = QPixmap(24, 24)
                globe_image.fill(Qt.transparent)
                painter = QPainter(globe_image)
                painter.setRenderHint(QPainter.Antialiasing)
                pen = QPen(self.palette().color(QPalette.WindowText))
                pen.setWidthF(1.6)
                painter.setPen(pen)
                painter.drawEllipse(2, 2, 20, 20)
                painter.drawEllipse(8, 2, 8, 20)
                painter.drawLine(2, 12, 22, 12)
                painter.drawLine(4, 7, 20, 7)
                painter.drawLine(4, 17, 20, 17)
                painter.end()
                globe.setIcon(QIcon(globe_image))
                globe.setIconSize(QSize(24, 24))
                globe.setMinimumSize(30, 30)
                globe.setAutoRaise(True)
                globe.setToolTip(tr('View the selected image GPS location on the map'))
                globe.setAccessibleName(tr('View on map'))
                globe.setFocusPolicy(Qt.StrongFocus)
                globe.clicked.connect(lambda _checked=False, action=open_map: action())
                header_row.addWidget(globe)

            self._location_header = header_row

        header_row.addStretch(1)
        self.overview_layout.addLayout(header_row)
        self.overview_layout.addWidget(body)
        self._overview_section = body


    def _set_section_expanded(self, section, expanded, body, button):
        if self.settings is self.overview_preferences.settings:
            try:
                self.overview_preferences.save_section_expanded(section, expanded)
            except (OSError, ValueError) as exc:
                button.blockSignals(True)
                button.setChecked(self.section_expanded[section])
                button.blockSignals(False)
                QMessageBox.warning(self, tr('Cannot save overview preferences'), str(exc))
                return
        else:
            self.settings.setValue(f"overview/expanded/{section}", expanded)
        self.section_expanded[section] = expanded
        body.setVisible(expanded)
        button.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        body.updateGeometry()
        self.overview_layout.invalidate()
        self.overview_body.updateGeometry()


    def _add_missing_field(self, label):
        if not self.show_empty.isChecked():
            return
        row = QHBoxLayout()
        row.setSpacing(8)
        value = self._subdued_label(tr("Not present"))
        font = value.font()
        if font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF() + 1)
        font.setItalic(True)
        value.setFont(font)
        row.addWidget(value)
        row.addStretch(1)
        self.section_layout.addLayout(row)
        self.section_layout.addSpacing(4)


    def _preferred(self, record, aliases):
        entries = self._entries(record, aliases)
        chosen = preferred_entry(entries, record, self.metadata_preferences.priority,
                                 language_alt=True, locale=QLocale().name()) if entries else None
        if chosen is None and entries:
            priority = self.metadata_preferences.priority
            names = [name.casefold() for name in aliases]
            chosen = min(entries, key=lambda entry: (
                priority.index(source_name(entry, record)) if source_name(entry, record) in priority else len(priority),
                names.index(entry.name.casefold())))
        return chosen


    def _add_description_field(self, label, entries, record):
        if not entries:
            self._add_missing_field(label)
            return
        chosen = self._preferred(record, tuple(dict.fromkeys(entry.name for entry in entries)))
        if isinstance(chosen.value, dict) or (isinstance(chosen.value, list) and
                (len(chosen.value) > 12 or any(isinstance(item, (dict, list)) for item in chosen.value) or
                 sum(len(str(item)) for item in chosen.value) > 1000)):
            text = trn('Structured value ({count} element)', 'Structured value ({count} elements)', len(chosen.value)).format(
                count=len(chosen.value)
            )
        elif isinstance(chosen.value, str) and len(chosen.value) > 2000:
            text = trn('Long text ({count} character)', 'Long text ({count} characters)', len(chosen.value)).format(
                count=len(chosen.value)
            )
        else:
            text = _overview_value(chosen.value) if chosen.value not in ('', None, [], {}) else tr('Explicitly empty')
        value = self._content_label(text, prominent=label == 'Title')
        value.setToolTip('\n'.join(f'{entry.qualified_name}: {_compact(entry.value)}' for entry in entries))
        self.section_layout.addWidget(value)


    def _camera_values(self, label, aliases, record):
        def value(names):
            entry = self._preferred(record, names)
            return entry.value if entry is not None else None
        if label == 'Camera':
            text = ' '.join(_overview_value(value((name,))) for name in ('Make', 'Model') if value((name,)) is not None)
            return [text] if text else []
        if label == 'Image dimensions':
            width, height = value(('ImageWidth',)), value(('ImageHeight',))
            if width is not None and height is not None:
                return [tr('{width} × {height} pixels').format(width=width, height=height)]
            aliases = ('ImageSize',)
        if label == 'GPS position':
            from kim_location import coordinate
            from kim_location_ui import position_text
            def degrees(entry, name, latitude):
                match = re.fullmatch(r'''\s*(\d+) deg (\d+)' ([\d.]+)" ([NSEW])\s*''', str(entry.value))
                if match:
                    degree, minute, second, hemisphere = match.groups()
                    if float(minute) >= 60 or float(second) >= 60:
                        raise ValueError('Invalid coordinate')
                    return coordinate(float(degree) + float(minute) / 60 + float(second) / 3600, hemisphere, latitude)
                refs = [ref for ref in self._entries(record, (name,))
                        if ref.source == entry.source and ref.groups[:2] == entry.groups[:2]]
                ref = str(refs[0].value) if refs else None
                ref = {'North': 'N', 'South': 'S', 'East': 'E', 'West': 'W'}.get(ref, ref)
                return coordinate(entry.value, ref, latitude)
            latitudes = self._entries(record, ('GPSLatitude',))
            longitude = self._entries(record, ('GPSLongitude',))
            first = self._preferred(record, ('GPSLatitude',))
            latitudes = ([first] + [entry for entry in latitudes if entry is not first]) if first else latitudes
            for lat in latitudes:
                lon = next((entry for entry in longitude if entry.source == lat.source and entry.groups[:2] == lat.groups[:2]), None)
                if lon is not None:
                    try:
                        return [position_text((degrees(lat, 'GPSLatitudeRef', True),
                                               degrees(lon, 'GPSLongitudeRef', False)))]
                    except ValueError:
                        continue
            aliases = ('GPSPosition', 'GPSCoordinates')
        if label == 'GPS altitude':
            aliases = ('GPSAltitude',)
        selected = value(aliases)
        if selected is None:
            return []
        if label == 'GPS altitude':
            from kim_location_ui import height, preferred_units
            from kim_settings_file import read_setting
            match = re.match(r'^\s*([-+]?\d+(?:\.\d+)?)\s*(?:m(?:eters)?(?:\s|$)|$)', str(selected))
            if match:
                metres = float(match.group(1))
                altitude = self._preferred(record, aliases)
                references = [entry for entry in self._entries(record, ('GPSAltitudeRef',))
                              if entry.source == altitude.source and entry.groups[:2] == altitude.groups[:2]]
                reference = str(references[0].value).casefold() if references else ''
                if reference in ('1', '3', 'below sea level') or 'below sea level' in str(selected).casefold():
                    metres = -abs(metres)
                return [height(metres, preferred_units(read_setting('KIM_LOCATION_UNITS', 'system')))]
        return [_format_camera_value(label, selected) if selected not in ('', [], {}) else tr('Explicitly empty')]


    @staticmethod
    def _clear_layout(layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
            elif item.layout():
                OverviewPresentation._clear_layout(item.layout())
                item.layout().deleteLater()


    def show_metadata_details(self, entries, field_name=None):
        MetadataDetailsDialog(entries, self, field_name).exec()


    def render_overview(self, record):
        self.metadata_preferences.reload()
        self._clear_layout(self.overview_layout)
        self.overview_loading.setVisible(record is None)
        self.overview_retry.hide()
        self.overview_scroll.setVisible(record is not None)
        if record is None:
            return
        if record.error:
            self.overview_loading.setText(record.error)
            self.overview_loading.show()
            self.overview_retry.show()
            self.overview_scroll.hide()
            return
        self.overview_loading.setText(tr('Loading metadata…'))
        section = None
        owner = action_owner(self)
        privacy_button = getattr(owner, "gps_privacy_button", None)
        fields = list(self.overview_preferences.display_fields)
        profile_view = self.overview_preferences.displaying_profile
        # Preserve the normal Overview's camera location behavior.
        gps_default = next(field for field in OVERVIEW_DEFAULTS if field.label == 'GPS position')
        if not profile_view and gps_default not in fields:
            fields.append(gps_default)
        camera_location_shown = False
        self._location_header = None
        gps_cards = {}
        for field in fields:
            entries = field.entries(record)
            camera = field in OVERVIEW_DEFAULTS and field.section in ('Camera & capture', 'Location')
            values = self._camera_values(field.label, field.selectors, record) if camera else []
            subset = MetadataRecord(record.path, entries, record.sidecars)
            preferred = self._preferred(subset, tuple(dict.fromkeys(entry.name for entry in entries))) if entries else None
            visible_value = bool(values and values != [tr('Explicitly empty')]) if camera else bool(
                preferred and preferred.value not in ('', None, [], {}))
            if not visible_value and not self.show_empty.isChecked() and field != gps_default:
                continue
            if field.section != section:
                self._section_heading(field.section, first=section is None)
                section = field.section
            card = QWidget()
            card.setObjectName('overviewField')
            from kim_ui import information_panel
            information_panel(card)

            self.section_layout = QVBoxLayout(card)
            self.section_layout.setContentsMargins(12, 9, 12, 10)
            self.section_layout.setSpacing(6)
            heading = QHBoxLayout()
            heading.setSpacing(6)
            field_heading = QLabel(kimng_simple_field_label(field.label))
            field_heading.setTextFormat(Qt.PlainText)
            field_heading.setWordWrap(True)
            from kim_ui import information_caption
            information_caption(field_heading)
            heading.addWidget(field_heading)
            details = QToolButton()
            details.setIcon(QIcon.fromTheme('dialog-information', self.style().standardIcon(QStyle.SP_MessageBoxInformation)))
            details.setToolTip(tr('View field details'))
            details.setAccessibleName(tr('View {field} details').format(field=field.label))
            details.setFocusPolicy(Qt.StrongFocus)
            details.setAutoRaise(True)
            details.setIconSize(QSize(16, 16))
            details.clicked.connect(lambda _checked=False, values=entries, name=field.label: self.show_metadata_details(values, name))
            heading.addWidget(details)
            gps_entry = preferred
            if field in OVERVIEW_DEFAULTS and field.label == 'GPS altitude':
                gps_entry = self._preferred(record, ('GPSAltitude',))
            if field == gps_default:
                gps_entry = self._preferred(record, ('GPSLatitude',)) or self._preferred(record, ('GPSPosition', 'GPSCoordinates'))
                context = gps_field(record, gps_entry)
                if gps_entry is not None and context.position is not None:
                    from kim_location_ui import position_text
                    values = [position_text(context.position)]
                elif gps_entry is not None:
                    values = [value_text(gps_entry.value)]
                else:
                    values = [tr('No embedded camera GPS coordinates')]
            else:
                context = gps_field(record, gps_entry) if (is_gps_entry(gps_entry) or
                    field in OVERVIEW_DEFAULTS and field.label == 'GPS altitude') else None
            shared_card = False
            if context is not None:
                # Position and altitude in the same storage record share a
                # card and one action cluster. Distinct sources/records keep
                # their own controls and provenance.
                representation = (gps_entry.source, entry_key(gps_entry).rsplit(':', 1)[0],
                                  context.provenance.rsplit(' · ', 1)[-1], repr(context.position)) if gps_entry else ('missing-camera',)
                if representation in gps_cards:
                    card.deleteLater()
                    card, self.section_layout = gps_cards[representation]
                    shared_card = True
                else:
                    gps_cards[representation] = (card, self.section_layout)
                    if not (context.camera and field.section == 'Location'):
                        add_field_controls(heading, action_owner(self), context)
                camera_location_shown |= context.camera
            heading.addStretch(1)
            self.section_layout.addLayout(heading)
            if camera:
                if not values:
                    self._add_missing_field(field.label)
                else:
                    for value in values:
                        self.section_layout.addWidget(self._content_label(value))
            else:
                self._add_description_field(field.label, entries, subset)
            # Keep provenance in field details, All tags,
            # and Sources & Targets, not below Overview values.
            shown = ' '.join(values) if camera else _compact(preferred.value) if preferred else ''
            wide = len(shown) > 90 or len(field.label) > 45 or '\n' in shown
            if not shared_card:
                self._overview_section.add_field(card, wide or context is not None)
        if self._location_header is not None:
            from kim_metadata_gps_actions import (
                configure_gps_location_button, field_actions, dispatch
            )
            camera_context = gps_field(record)
            available_actions = field_actions(owner, camera_context)
            if len(available_actions) > 1:
                action = available_actions[1]
                button = QToolButton()
                button.setObjectName("editGpsLocation")
                configure_gps_location_button(
                    button, action[0] == "Edit GPS"
                )
                button.setAutoRaise(False)
                button.setEnabled(action[2])
                button.setToolTip(action[3])
                button.clicked.connect(
                    lambda checked=False, target=camera_context, selected=action:
                    dispatch(owner, target, selected)
                )
                self._location_header.insertWidget(
                    self._location_header.count() - 1, button
                )

                for pending_action in available_actions[2:]:
                    if pending_action[0] != "Discard change":
                        continue

                    discard = QToolButton()
                    discard.setObjectName("discardGpsLocation")
                    discard.setText(tr("Discard change"))
                    discard.setAccessibleName(tr("Discard GPS change"))
                    discard.setIcon(QIcon.fromTheme("edit-undo"))
                    discard.setToolButtonStyle(
                        Qt.ToolButtonTextBesideIcon
                    )
                    discard.setAutoRaise(False)
                    discard.setEnabled(pending_action[2])
                    discard.setToolTip(pending_action[3])
                    discard.clicked.connect(
                        lambda checked=False,
                        target=camera_context,
                        selected=pending_action:
                        dispatch(owner, target, selected)
                    )
                    self._location_header.insertWidget(
                        self._location_header.count() - 1,
                        discard
                    )

                camera_location_shown = True

            remove_button = privacy_button(camera_context) if privacy_button else None

            if remove_button is not None:
                self._location_header.insertWidget(
                    self._location_header.count() - 1,
                    remove_button,
                )

        if not profile_view and not camera_location_shown:
            self._section_heading('Camera GPS location', first=section is None)
            card = QWidget()
            row = QHBoxLayout(card)
            context = gps_field(record)
            from kim_location_ui import position_text
            text = position_text(context.position) if context.position is not None else tr('No verified embedded camera coordinates in this view.')
            row.addWidget(self._content_label(tr('GPS location · {text}').format(text=text)), 1)
            add_field_controls(row, owner, context)

            remove_button = privacy_button(context) if privacy_button else None

            if remove_button is not None:
                row.addWidget(remove_button)

            self._overview_section.add_field(card, True)
        if section is None:
            self.overview_layout.addWidget(self._subdued_label(tr('No configured metadata values are present.')))
        self.overview_layout.addStretch(1)


class MetadataOverview(QWidget, OverviewPresentation):
    """A read-only Overview using the same preferences and rendering as Browser."""
    retry = Signal()
    configuration_changed = Signal()

    def __init__(self, preferences, overview_preferences, parent=None):
        super().__init__(parent)
        self.metadata_preferences = preferences
        self.overview_preferences = overview_preferences
        self.settings = preferences.settings
        self.section_expanded = {}
        self.record = None
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.show_empty = QCheckBox(tr("Show empty fields"))
        self.show_empty.toggled.connect(lambda: self.render_overview(self.record))
        controls.addWidget(self.show_empty)
        configure = QPushButton(tr("Configure fields…"))
        configure.setIcon(QIcon.fromTheme("configure"))
        configure.clicked.connect(self.configure_fields)
        controls.addWidget(configure)
        controls.addStretch(1)
        layout.addLayout(controls)
        self.overview_loading = QLabel(tr("Loading metadata…"))
        self.overview_loading.setTextFormat(Qt.PlainText)
        layout.addWidget(self.overview_loading)
        self.overview_retry = QPushButton(tr("Retry metadata"))
        self.overview_retry.clicked.connect(self.retry.emit)
        layout.addWidget(self.overview_retry, 0, Qt.AlignLeft)
        self.overview_scroll = QScrollArea()
        self.overview_scroll.setWidgetResizable(True)
        self.overview_body = QWidget()
        self.overview_layout = QVBoxLayout(self.overview_body)
        self.overview_layout.setContentsMargins(0, 0, 0, 0)
        self.overview_layout.setSpacing(0)
        self.overview_scroll.setWidget(self.overview_body)
        layout.addWidget(self.overview_scroll, 1)
        self.set_record(None)

    def set_record(self, record):
        self.record = record
        self.render_overview(record)

    def configure_fields(self):
        if OverviewFieldsDialog(self.overview_preferences, self).exec() == QDialog.Accepted:
            self.configuration_changed.emit()


class ListThumbnails:
    """One low-priority list decode, shared by Browser and Editor."""

    def _store_thumbnail(self, path, image, stamp):
        image = image.scaled(QSize(96, 72), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if image.sizeInBytes() > self.thumbnails.budget:
            self._thumbnail_seen[path] = ('failed', stamp)
            return
        self.thumbnails.store(path, (image, ''), stamp, image.sizeInBytes())
        self._thumbnail_seen[path] = stamp
        self.image_list.item(self._path_rows[path]).setIcon(QIcon(QPixmap.fromImage(image).scaled(
            QSize(48, 36), Qt.KeepAspectRatio, Qt.SmoothTransformation)))
        self._icon_paths.add(path)
        for old in tuple(self._icon_paths):
            if old not in self.thumbnails and old not in self.previews:
                self.image_list.item(self._path_rows[old]).setIcon(QIcon())
                self._icon_paths.discard(old)

    def _pump_thumbnails(self):
        """Fill at most four low-priority thumbnail decoder slots."""
        if (
            self._closing
            or not self.paths
            or len(self.thumbnail_workers) >= 4
        ):
            return

        # Never start background decoding ahead of selected-image
        # or comparison preview work.
        if any(
            self._preview_for(path) is None
            and not self._preview_failure(path)
            for path in self._wanted_previews()
        ):
            return

        visible = [
            self.image_list.row(
                self.image_list.itemAt(0, y)
            )
            for y in range(
                0,
                self.image_list.viewport().height(),
                max(1, self.image_list.sizeHintForRow(0)),
            )
        ]

        candidates = [
            self.paths[row]
            for row in dict.fromkeys(visible)
            if 0 <= row < len(self.paths)
        ]

        active = {
            worker.path for worker in self.thumbnail_workers
        }

        while len(self.thumbnail_workers) < 4:
            path = next(
                (
                    candidate
                    for candidate in candidates
                    if candidate not in active
                    and self.thumbnails.get(candidate) is None
                    and self._thumbnail_seen.get(candidate)
                    != ('failed', _file_stamp(candidate))
                ),
                None,
            )

            while (
                path is None
                and self._thumbnail_cursor < len(self.paths)
            ):
                candidate = self.paths[self._thumbnail_cursor]
                self._thumbnail_cursor += 1

                if (
                    candidate in active
                    or self.thumbnails.get(candidate) is not None
                ):
                    continue

                seen = self._thumbnail_seen.get(candidate)

                if (
                    isinstance(seen, tuple)
                    and len(seen) == 2
                    and seen[0] == 'failed'
                ):
                    seen = seen[1]

                if seen != _file_stamp(candidate):
                    path = candidate

            if path is None:
                return

            cached = self._preview_for(path)

            if cached is not None:
                self._store_thumbnail(
                    path, cached[0], _file_stamp(path)
                )
                active.add(path)
                continue

            worker = PreviewWorker(
                path, self, QSize(96, 72)
            )
            self.thumbnail_workers.add(worker)
            active.add(path)

            worker.completed.connect(
                self._thumbnail_ready,
                Qt.QueuedConnection,
            )
            worker.finished.connect(
                lambda job=worker:
                self._thumbnail_finished(job),
                Qt.QueuedConnection,
            )

            worker.start(QThread.LowPriority)

    def _thumbnail_ready(self, path, value, stamp):
        if self._closing or path not in self._path_rows or stamp != _file_stamp(path):
            return
        if value[0].isNull():
            self._thumbnail_seen[path] = ('failed', stamp)
        else:
            self._store_thumbnail(path, value[0], stamp)

    def _thumbnail_finished(self, worker):
        self.thumbnail_workers.discard(worker)
        worker.deleteLater()
        if self._closing:
            self._finish_close()
        else:
            QTimer.singleShot(0, self._pump_thumbnails)
