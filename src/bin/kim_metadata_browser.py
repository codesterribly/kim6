#!/usr/bin/env python3
"""Standalone, read-only KIMng Metadata Browser."""
from __future__ import annotations

from kim_ui import information_heading, information_caption
from kim_settings_file import execution_trace_origin
from kim_translation import tr, trn, trc
_kimng_gui_trace_started = execution_trace_origin()

from kim_dialog_buttons import style_button, style_button_box
from kim_process import trace_milestone

import json
import os
from collections import OrderedDict
from collections.abc import MutableMapping
from dataclasses import dataclass, is_dataclass
from collections import Counter
import time
from pathlib import Path
import signal
import sys

try:
    from PySide6.QtCore import QSettings, Qt, QThread, Signal, QAbstractTableModel, QSize, QRect, QModelIndex, QTimer, QItemSelectionModel, QLocale, QMimeData, QUrl, QEvent
    from PySide6.QtGui import QIcon, QImage, QPalette, QPixmap, QDrag, QColor, QAction, QPainter
    from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QHBoxLayout,
        QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QScrollArea,
        QPlainTextEdit, QPushButton, QSplitter, QTabWidget, QTableView, QVBoxLayout,
        QWidget, QHeaderView, QAbstractItemView, QFrame, QGridLayout,
        QTreeView, QProgressBar, QStackedWidget, QComboBox, QToolButton, QStyle,
        QDialog, QDialogButtonBox, QMessageBox, QSizePolicy,
        QTableWidget, QTableWidgetItem,
        QStyledItemDelegate, QStyleOptionViewItem)
except ModuleNotFoundError as exc:
    if exc.name and exc.name.startswith("PySide6"):
        print(tr("KIMng Metadata Browser requires PySide6. Install the KIMng Qt runtime and try again."), file=sys.stderr)
        raise SystemExit(2) from exc
    raise

from kim_metadata_reader import MetadataEntry, _source_path
from kim_metadata_sources import (
    InspectionCache, MetadataSourcePreferences, OVERVIEW_DEFAULTS, OverviewPreferences,
    _file_stamp, _record_bytes, _record_stamp, metadata_alternatives,
)
from kim_metadata_compare import compare_records, compare_overview_records, _entry_display, is_difference
from kim_metadata_inspection_ui import (
    METADATA_FAMILY_ORDER, ListThumbnails, MetadataDetailsDialog, MetadataWorker,
    OverviewFieldsDialog, OverviewPresentation, PinDelegate, PreviewLabel, PreviewWorker,
    TagFilterWorker, TagModel, _family_display_name, _metadata_family, _overview_value,
    raw_metadata_value,
)
from kim_process import inspection_context
from kim_metadata_gps_actions import gps_field, is_gps_entry, GPSActionDelegate, GPSField


CURRENT_RECORD = object()


METADATA_STATUS_ROLE = Qt.UserRole + 1
_INVENTORY_STATUSES = ("Inspecting", "Inspected", "Pending", "Failed")


def _inventory_status_label(status):
    return {
        "Inspecting": trc("Inventory status", "Inspecting"),
        "Inspected": trc("Inventory status", "Inspected"),
        "Pending": trc("Inventory status", "Pending"),
        "Failed": trc("Inventory status", "Failed"),
    }.get(status, status)


def _camera_field_label(label):
    return {
        "Camera": tr("Camera"),
        "Lens": tr("Lens"),
        "Capture date": tr("Capture date"),
        "Image dimensions": tr("Image dimensions"),
        "ISO": tr("ISO"),
        "Exposure": tr("Exposure"),
        "Aperture": tr("Aperture"),
        "Focal length": tr("Focal length"),
        "GPS position": tr("GPS position"),
        "GPS altitude": tr("GPS altitude"),
        "Location": tr("Location"),
    }.get(label, label)


def _inventory_column_layout(view_width, font_metrics, icon_width=0, left_pad=4, gap=8):
    """Shared column geometry for both the inventory header and item delegate."""
    status_width = max(
        font_metrics.horizontalAdvance(_inventory_status_label(text)) for text in _INVENTORY_STATUSES
    ) + 12
    status_width = min(status_width, max(0, view_width // 2))
    right_pad = 6
    status_x = max(0, view_width - status_width - right_pad)
    filename_x = min(status_x, left_pad + (icon_width + 6 if icon_width > 0 else 0))
    text_right = max(0, status_x - gap)
    return filename_x, text_right, status_x, status_width


class _InventoryHeader(QWidget):
    """Paint Filename and Status headings aligned with the list delegate."""

    def __init__(self, image_list, parent=None):
        super().__init__(parent)
        self.setObjectName("inventoryHeader")
        self._list = image_list
        self.setFixedHeight(image_list.fontMetrics().height() + 8)
        image_list.installEventFilter(self)
        image_list.verticalScrollBar().installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Show, QEvent.Hide):
            self.update()
        return super().eventFilter(obj, event)

    def column_positions(self):
        viewport = self._list.viewport()
        frame = self._list.frameWidth()
        vp_x = frame + viewport.x()
        icon_w = self._list.iconSize().width()
        fn_x, text_right, st_x, st_w = _inventory_column_layout(
            viewport.width(), self._list.fontMetrics(), icon_width=icon_w,
        )
        return vp_x + fn_x, vp_x + text_right, vp_x + st_x, st_w

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        font = self.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(self.palette().color(QPalette.Text))
        fn_x, text_right, st_x, st_w = self.column_positions()
        height = self.height()
        painter.drawText(
            QRect(fn_x, 0, max(0, text_right - fn_x), height),
            Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine,
            tr("Filename"),
        )
        painter.drawText(
            QRect(st_x, 0, st_w, height),
            Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine,
            tr("Status"),
        )
        painter.end()


class _InventoryStatusDelegate(QStyledItemDelegate):
    """Render compact left-aligned inspection status beside each filename."""

    def paint(self, painter, option, index):
        status = index.data(METADATA_STATUS_ROLE) or "Pending"
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()

        # Paint full-row selection/hover background first.
        bg_opt = QStyleOptionViewItem(opt)
        bg_opt.text = ""
        bg_opt.icon = QIcon()
        style.drawControl(QStyle.CE_ItemViewItem, bg_opt, painter, widget)

        icon_w = opt.decorationSize.width() if not opt.icon.isNull() else 0
        _, text_right, status_x, status_width = _inventory_column_layout(
            opt.rect.width(), opt.fontMetrics, icon_width=icon_w,
        )
        text_rect = QRect(
            opt.rect.left(),
            opt.rect.top(),
            max(0, text_right),
            opt.rect.height(),
        )
        status_rect = QRect(
            opt.rect.left() + status_x,
            opt.rect.top(),
            status_width,
            opt.rect.height(),
        )

        # Draw icon + elided filename in the expanding left region.
        fg_opt = QStyleOptionViewItem(opt)
        fg_opt.rect = text_rect
        fg_opt.backgroundBrush = Qt.NoBrush
        fg_opt.state &= ~(QStyle.State_Selected | QStyle.State_MouseOver | QStyle.State_HasFocus)
        if opt.state & QStyle.State_Selected:
            fg_opt.palette.setColor(
                QPalette.Text, opt.palette.color(QPalette.HighlightedText)
            )
        style.drawControl(QStyle.CE_ItemViewItem, fg_opt, painter, widget)

        # Draw compact left-aligned status text using native palette roles only.
        painter.save()
        if opt.state & QStyle.State_Selected:
            color = opt.palette.color(QPalette.HighlightedText)
        elif status == "Pending":
            color = opt.palette.color(QPalette.PlaceholderText)
        else:
            color = opt.palette.color(QPalette.Text)
        if status == "Failed":
            font = painter.font()
            font.setBold(True)
            painter.setFont(font)
        painter.setPen(color)
        painter.drawText(
            status_rect,
            Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine,
            _inventory_status_label(status),
        )
        painter.restore()


class LoadedImageList(QListWidget):
    def startDrag(self, _actions):
        if self.currentItem() is None:
            return
        drag = QDrag(self)
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(self.currentItem().data(Qt.UserRole))])
        drag.setMimeData(data)
        drag.exec(Qt.CopyAction)


class ComparisonPreview(PreviewLabel):
    assigned = Signal(str)
    swapped = Signal()

    def __init__(self, side, parent):
        super().__init__(parent, responsive=True)
        self.side = side
        self.path = None
        self.setAcceptDrops(True)
        self.setAccessibleName(tr('Left image') if side == 0 else tr('Right image'))
        self.setMinimumSize(100, 140)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)

    def resizeEvent(self, event):
        QLabel.resizeEvent(self, event)
        self._fit_image()

    def dragEnterEvent(self, event):
        data = event.mimeData()
        if data.hasFormat('application/x-kimng-slot') or (data.hasUrls() and len(data.urls()) == 1 and data.urls()[0].isLocalFile()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        data = event.mimeData()
        if data.hasFormat('application/x-kimng-slot'):
            if bytes(data.data('application/x-kimng-slot')) != str(self.side).encode():
                self.swapped.emit()
        elif data.hasUrls() and len(data.urls()) == 1 and data.urls()[0].isLocalFile():
            self.assigned.emit(data.urls()[0].toLocalFile())
        else:
            return
        event.acceptProposedAction()

    def mouseMoveEvent(self, event):
        if self.path and event.buttons() & Qt.LeftButton:
            drag = QDrag(self)
            data = QMimeData()
            data.setData('application/x-kimng-slot', str(self.side).encode())
            data.setUrls([QUrl.fromLocalFile(self.path)])
            drag.setMimeData(data)
            drag.exec(Qt.MoveAction)
        else:
            super().mouseMoveEvent(event)


def _entry_sources(entry, record):
    """Return concise, readable provenance labels for an overview value."""
    source_path = Path(entry.source).resolve(strict=False)
    image_path = Path(record.path).resolve(strict=False)
    if source_path != image_path:
        return [f"XMP sidecar ({source_path.name})"]
    groups = [entry.group, *(entry.groups or [])]
    labels = []
    for group in groups:
        folded = str(group).casefold()
        if folded.startswith("iptc"):
            label = "IPTC-IIM"
        elif folded.startswith("xmp"):
            label = "XMP"
        elif folded.startswith("exif"):
            label = "EXIF"
        else:
            continue
        if label not in labels:
            labels.append(label)
    return labels or ["Metadata"]


@dataclass
class ComparisonData:
    rows: tuple
    all_rows: tuple
    differences: tuple
    counts: dict
    conflicts: int
    seconds: float
    bytes: int


class ComparisonWorker(QThread):
    completed = Signal(object, object)

    def __init__(self, left, right, full, key, parent):
        super().__init__(parent)
        self.left, self.right, self.full, self.key = left, right, full, key
        self.overview_fields = OVERVIEW_DEFAULTS
        self.priority = ('Embedded XMP', 'XMP sidecar', 'IPTC-IIM', 'EXIF')
        self.locale = ''

    def run(self):
        try:
            started = time.perf_counter()
            with inspection_context(cancelled=self.isInterruptionRequested):
                rows = tuple(compare_records(self.left, self.right, include_technical=True) if self.full else
                             compare_overview_records(self.left, self.right, self.overview_fields, self.priority, self.locale))
                differences = tuple(index for index, row in enumerate(rows) if is_difference(row))
                counts = dict(Counter(row.state for row in rows))
                conflicts = MetadataBrowser._source_conflict_count(self.left, self.right)
            result = ComparisonData(rows, tuple(range(len(rows))), differences, counts, conflicts,
                                    0, 0)
            result.bytes = _record_bytes(result)
            result.seconds = time.perf_counter() - started
            if not self.isInterruptionRequested():
                self.completed.emit(result, None)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.completed.emit(None, str(exc))


class ComparisonModel(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.result = None
        self.rows = ()

    def set_result(self, result, differences=True):
        self.beginResetModel()
        self.result = result
        self.rows = (result.differences if differences else result.all_rows) if result else ()
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 3

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return (trc('Comparison column', 'Field'), tr('Left image'), tr('Right image'))[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or self.result is None:
            return None
        row = self.result.rows[self.rows[index.row()]]
        if role == Qt.UserRole:
            return row
        if role == Qt.ToolTipRole:
            state_label = {
                'identical': tr('Matching'),
                'different': tr('Different'),
                'missing': tr('Missing'),
                'empty': tr('Empty'),
            }.get(row.state, row.state)
            return tr('{section}\n{identity}\nState: {state}. Open Details for complete values and provenance.').format(
                section=row.section, identity=row.identity, state=state_label
            )
        if role == Qt.BackgroundRole and index.column() and is_difference(row):
            base = QApplication.palette().color(QPalette.Base)
            rose = QColor.fromHslF(0.96, 0.45, 0.45 if base.lightnessF() > 0.5 else 0.65)
            return QColor.fromRgbF(*(base_component * 0.86 + rose_component * 0.14 for base_component, rose_component in
                                     zip(base.getRgbF()[:3], rose.getRgbF()[:3])))
        if role == Qt.DisplayRole:
            if index.column() == 0:
                state = tr('Matching') if not is_difference(row) else {
                    'different': tr('Different'),
                    'missing': tr('Missing'),
                    'empty': tr('Empty'),
                }.get(row.state, row.state)
                return tr('{label} · {state}').format(label=row.label, state=state)
            return _entry_display(row.reference if index.column() == 1 else row.comparison)
        return None


DESCRIPTION_FIELDS = [
    ("Title", ("Title", "ObjectName")),
    ("Caption / Description", ("Description", "Caption-Abstract", "ImageDescription")),
    ("Keywords", ("Subject", "Keywords")),
]
RIGHTS_FIELDS = [
    ("Creator", ("Creator", "By-line", "Artist")),
    ("Copyright Notice", ("Rights", "CopyrightNotice", "Copyright")),
    ("Rights Usage Terms", ("UsageTerms", "RightsUsageTerms")),
]
CAMERA_FIELDS = [
    ("Camera", ("Make", "Model")),
    ("Lens", ("LensModel", "LensID")),
    ("Capture date", ("DateTimeOriginal", "CreateDate")),
    ("Image dimensions", ("ImageSize",)),
    ("ISO", ("ISO", "PhotographicSensitivity")),
    ("Exposure", ("ExposureTime",)),
    ("Aperture", ("FNumber", "Aperture")),
    ("Focal length", ("FocalLength",)),
    ("GPS position", ("GPSPosition", "GPSCoordinates", "GPSLatitude", "GPSLongitude")),
    ("GPS altitude", ("GPSAltitude",)),
    ("Location", ("Location", "City", "State", "Country", "CountryName")),
]
OVERVIEW_FIELDS = OverviewPreferences.validate(OVERVIEW_DEFAULTS)
ALWAYS_SHOW = {label for label, _aliases in DESCRIPTION_FIELDS + RIGHTS_FIELDS}


def gps_removal_button(owner, context):
    """Create the shared reviewed GPS privacy menu."""
    from PySide6.QtGui import QAction
    from kim_metadata_gps_actions import configure_gps_privacy_button

    remove = getattr(owner, "remove_gps_from_browser", None)
    reduce = getattr(owner, "reduce_gps_from_browser", None)

    if not callable(remove) or context.position is None:
        return None

    button = QToolButton()
    button.setObjectName("metadataGpsPrivacy")
    button.setAutoRaise(False)

    reduce_action = QAction(
        QIcon.fromTheme("mark-location"),
        tr("Reduce GPS accuracy…"),
        button,
    )

    reduce_action.setEnabled(callable(reduce))

    if callable(reduce):
        reduce_action.triggered.connect(
            lambda checked=False: reduce(context.path)
        )

    remove_action = QAction(
        QIcon.fromTheme("edit-clear"),
        tr("Remove GPS metadata…"),
        button,
    )

    remove_action.triggered.connect(
        lambda checked=False: remove(context.path)
    )

    return configure_gps_privacy_button(
        button, reduce_action, remove_action
    )


class _ElidedMetadataPathLabel(QLabel):
    """Display one line without forcing the parent splitter to widen."""

    def __init__(self, text="", parent=None):
        super().__init__("", parent)
        self._full_text = ""
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(False)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.set_full_text(text)

    def set_full_text(self, text):
        self._full_text = str(text)
        self.setToolTip(self._full_text)
        self._update_elision()

    def _update_elision(self):
        width = max(0, self.contentsRect().width())
        displayed = self.fontMetrics().elidedText(
            self._full_text, Qt.ElideMiddle, width
        )
        if displayed != self.text():
            self.setText(displayed)

    def sizeHint(self):
        hint = super().sizeHint()
        hint.setWidth(0)
        return hint

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(0)
        return hint

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_elision()


class MetadataBrowser(QMainWindow, OverviewPresentation, ListThumbnails):
    gps_privacy_button = gps_removal_button

    def __init__(self, paths, *, start_compare=False):
        super().__init__()
        initial_paths = [_source_path(Path(path).expanduser()) for path in paths]
        self.paths = []
        self.records = InspectionCache(4, 64 * 1024 * 1024)
        self.overview_records = InspectionCache(32, 16 * 1024 * 1024)
        self.previews = InspectionCache(16, 16 * 1024 * 1024, preview=True)
        self.thumbnails = InspectionCache(128, 4 * 1024 * 1024, preview=True)
        self.thumbnail_workers = set()
        self._thumbnail_seen = {}
        self.preview_workers = set()
        self._icon_paths = set()
        self.preview_generation = 0
        self._preview_error = None
        self._preview_failures = {}
        self._gif_preview_retries = set()
        self._active_preview = None
        self._active_overview = None
        self._selection_path = None
        self._selection_stamp = None
        self._pending_overview = None
        self._metadata_errors = {}
        self._active_full = None
        self._all_requested_path = None
        self._comparison_records = {}
        self._comparison_stamps = {}
        self._comparison_previews = {}
        self._comparison_overviews = {}
        self._comparison_overview_stamps = {}
        self._comparison_cache = OrderedDict()
        self.comparison_cache_budget = 64 * 1024 * 1024
        self._comparison_worker = None
        self._comparison_generation = 0
        self._comparison_cancelled = False
        self.comparison_data = None
        self._comparison_data_key = None
        self.comparison_slots = [None, None]
        self._single_splitter_sizes = None
        self._tag_record = None
        self._tag_rows = None
        self._tag_filter_worker = None
        self._tag_filter_pending = False
        self._tag_fetch_pending = False
        self._tag_sort_column = None
        self._tag_sort_descending = False
        self._closing = False
        self.worker = None
        self.worker_generation = 0
        self._activity_hide_timer = QTimer(self)
        self._activity_hide_timer.setSingleShot(True)
        self._activity_hide_timer.timeout.connect(
            self._hide_metadata_activity
        )
        self._metadata_prefetch_ready = False
        self._metadata_prefetch_attempted = set()
        self._metadata_scan_completed = set()
        self._metadata_scan_finished_announced = False
        self._metadata_prefetch_timer = QTimer(self)
        self._metadata_prefetch_timer.setSingleShot(True)
        self._metadata_prefetch_timer.setInterval(1000)
        self._metadata_prefetch_timer.timeout.connect(
            self._start_metadata_prefetch
        )
        self.close_after_worker = False
        self.add_button = None
        self.setWindowTitle(tr("KIMng Metadata Browser"))
        available = QApplication.primaryScreen().availableGeometry()
        minimum_width = min(900, max(620, available.width() - 24))
        minimum_height = min(560, max(480, available.height() - 48))
        self.setMinimumSize(minimum_width, minimum_height)
        self.resize(min(1160, max(minimum_width, available.width() - 24)),
                    min(740, max(minimum_height, available.height() - 60)))
        self.settings = QSettings("KIMng", "MetadataBrowser")
        self.metadata_preferences = MetadataSourcePreferences()
        self.overview_preferences = OverviewPreferences(self.metadata_preferences.settings)
        self.section_expanded = {
            name: self.settings.value(f"overview/expanded/{name}", True, type=bool)
            for name in ("Description", "Creator & rights", "Camera & capture")
        }
        self.group_expanded = {
            family: self.settings.value(f"tags/expanded/{family}", True, type=bool)
            for family in METADATA_FAMILY_ORDER
        }
        self.selected_entry = None
        self.compared_paths = None
        self.pending_comparison_paths = None

        central = QWidget(self)
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        central_layout.addWidget(self.splitter, 1)

        footer = QWidget(central)
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(10, 6, 10, 8)

        self.close_buttons = QDialogButtonBox(
            QDialogButtonBox.Close
        )

        style_button_box(self.close_buttons)

        self.close_button = self.close_buttons.button(
            QDialogButtonBox.Close
        )

        self.close_buttons.rejected.connect(self.close)

        footer_layout.addStretch(1)
        footer_layout.addWidget(self.close_buttons)

        central_layout.addWidget(footer)
        self.setCentralWidget(central)

        self._build_left()
        self._build_right()
        self.splitter.addWidget(self.left_panel)
        self.splitter.addWidget(self.right_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 4)
        sizes = self.settings.value(
            "splitterV4", [276, 874]
        )
        self.splitter.setSizes([int(size) for size in sizes])
        geometry = self.settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)

        self._initialize_metadata_sidebar()

        if not initial_paths:
            self.choose_files()
        else:
            self.set_images(initial_paths)
        if start_compare:
            if len(self.paths) == 2:
                self._begin_comparison(list(self.paths))
            else:
                self.tabs.setCurrentIndex(2)
                self.comparison_empty.setText(
                    tr("Select exactly two images to compare their metadata. "
                       "Use Ctrl+click in the list and choose Compare images.")
                )
                self.comparison_empty.show()
                self.comparison_content.hide()

    def open_metadata_audit(self):
        from kim_metadata_audit import MetadataAuditDialog

        paths = [
            item.data(Qt.UserRole)
            for item in self.image_list.selectedItems()
        ]
        paths = [
            path for path in paths
            if isinstance(path, str) and path in self.paths
        ]

        if not paths:
            QMessageBox.information(
                self,
                tr("Metadata compliance"),
                tr("Select one or more loaded images to audit."),
            )
            return

        dialog = MetadataAuditDialog(paths, self)
        dialog.exec()

    def _build_left(self):
        self.left_panel = QWidget()
        layout = QVBoxLayout(self.left_panel)
        layout.setContentsMargins(12, 12, 10, 12)
        layout.setSpacing(6)
        self.image_list = LoadedImageList()
        self.image_list.setMouseTracking(True)
        self.image_list.itemEntered.connect(
            self._metadata_item_hovered
        )
        self.image_list.setDragEnabled(True)
        self.image_list.currentRowChanged.connect(self.select_image)
        self.image_list.itemSelectionChanged.connect(self._selection_changed)
        self.image_list.setMinimumHeight(120)
        self.image_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.image_list.setIconSize(QSize(48, 36))
        self.image_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarAsNeeded
        )
        self.image_list.setUniformItemSizes(True)
        self.image_list.verticalScrollBar().valueChanged.connect(lambda _value: self._pump_thumbnails())
        self.preview = PreviewLabel(responsive=True)
        self.preview.painted.connect(self._preview_painted)
        self.preview.setText(tr("Choose one or more images to inspect"))
        self.preview.setFrameShape(QFrame.StyledPanel)
        self.preview.setFrameShadow(QFrame.Sunken)
        self.preview.setAutoFillBackground(True)
        palette = self.preview.palette()
        palette.setColor(self.preview.backgroundRole(), self.palette().color(self.backgroundRole()))
        self.preview.setPalette(palette)
        layout.addWidget(self.preview, 3)
        self.filename = _ElidedMetadataPathLabel("")
        self.filename.setStyleSheet("font-weight: 600")
        self.filename.setTextFormat(Qt.PlainText)
        self.filename.setWordWrap(False)
        self.filename.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.filename.setToolTip("")
        self.filename.setMinimumWidth(0)
        self.filename.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.format_label = QLabel("")
        self.format_label.setTextFormat(Qt.PlainText)
        self.format_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.format_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.position_label = QLabel(tr("{current} of {total}").format(current=0, total=0))
        self.position_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.position_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.filename)

        details = QHBoxLayout()
        details.setSpacing(8)
        details.addWidget(self.format_label, 1)
        details.addWidget(self.position_label)
        layout.addLayout(details)

        directory_row = QHBoxLayout()
        directory_row.setSpacing(8)
        directory_row.addWidget(QLabel(tr("Directory:")))
        self.directory_label = _ElidedMetadataPathLabel("")
        self.directory_label.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )
        directory_row.addWidget(self.directory_label, 1)
        layout.addLayout(directory_row)

        navigation = QHBoxLayout()
        navigation.setSpacing(6)
        self.previous_button = QPushButton(tr("Previous"))
        self.next_button = QPushButton(tr("Next"))
        self.previous_button.clicked.connect(lambda: self._navigate_image(-1))
        self.next_button.clicked.connect(lambda: self._navigate_image(1))
        navigation.addWidget(self.previous_button, 1)
        navigation.addWidget(self.next_button, 1)
        layout.addLayout(navigation)
        selection_row = QHBoxLayout()
        selection_heading = QLabel(tr("Loaded images"))
        self.selection_heading = selection_heading
        selection_heading.setStyleSheet("font-weight: 600")
        selection_row.addWidget(selection_heading)
        self.selection_count = QLabel(trn("{count} image", "{count} images", 0).format(count=0))
        information_caption(self.selection_count)
        selection_row.addWidget(self.selection_count)
        selection_row.addStretch(1)
        self.compare_images_button = QPushButton(tr("Compare images"))
        self.compare_images_button.setToolTip(tr("Select exactly two images to compare their metadata"))
        self.compare_images_button.setEnabled(False)
        self.compare_images_button.clicked.connect(self.compare_images)
        sidebar_actions = QVBoxLayout()
        sidebar_actions.setSpacing(3)

        sidebar_actions.addWidget(
            self.compare_images_button
        )
        self.edit_metadata_button = QPushButton(tr("Edit metadata…"))
        self.edit_metadata_button.setIcon(QIcon.fromTheme("document-edit"))
        self.edit_metadata_button.setToolTip(tr("Open the loaded images in the read-only Metadata Editor"))
        self.edit_metadata_button.setEnabled(False)
        self.edit_metadata_button.clicked.connect(self.open_in_editor)
        sidebar_actions.addWidget(self.edit_metadata_button)

        self.image_health_button = QPushButton(
            tr("Check image health…")
        )
        self.image_health_button.setIcon(
            QIcon.fromTheme("document-properties")
        )
        self.image_health_button.setToolTip(
            tr("Select images to check their health")
        )
        self.image_health_button.setEnabled(False)
        self.image_health_button.clicked.connect(
            self.open_image_health
        )
        sidebar_actions.addWidget(self.image_health_button)

        self.statistics_button = QPushButton(tr("Image statistics…"))
        self.statistics_button.setIcon(QIcon.fromTheme("view-statistics"))
        self.statistics_button.setEnabled(False)
        self.statistics_button.clicked.connect(self.open_statistics)
        sidebar_actions.addWidget(self.statistics_button)

        self.audit_button = QPushButton(tr("Metadata compliance…"))
        self.audit_button.setIcon(
            QIcon.fromTheme("document-properties")
        )
        self.audit_button.clicked.connect(self.open_metadata_audit)
        sidebar_actions.addWidget(self.audit_button)

        self.add_button = QPushButton(tr("Add images…"))
        self.add_button.clicked.connect(self.choose_files)
        sidebar_actions.addWidget(self.add_button)
        layout.addLayout(selection_row)
        layout.addLayout(sidebar_actions)
        self.metadata_activity = QLabel("")
        self.metadata_activity.setObjectName("metadataActivity")
        self.metadata_activity.setTextFormat(Qt.PlainText)
        self.metadata_activity.hide()
        layout.addWidget(self.metadata_activity)

        self.metadata_progress = QProgressBar()
        self.metadata_progress.setObjectName("metadataProgress")
        self.metadata_progress.setTextVisible(False)
        self.metadata_progress.setMinimumHeight(
            max(6, self.fontMetrics().height() // 2)
        )
        self.metadata_progress.hide()
        layout.addWidget(self.metadata_progress)

        self.image_list.setItemDelegate(_InventoryStatusDelegate(self.image_list))
        self.inventory_header = _InventoryHeader(self.image_list)
        layout.addWidget(self.inventory_header)
        layout.addWidget(self.image_list, 2)

        self.metadata_diagnostics = ()

        self.metadata_diagnostics_button = QPushButton(
            tr("Technical details…")
        )

        self.metadata_diagnostics_button.setIcon(
            QIcon.fromTheme("dialog-information")
        )

        self.metadata_diagnostics_button.setToolTip(
            tr("View metadata reader warnings and errors "
               "for the current image")
        )

        self.metadata_diagnostics_button.setEnabled(False)

        self.metadata_diagnostics_button.clicked.connect(
            self.show_metadata_diagnostics
        )

        layout.addWidget(
            self.metadata_diagnostics_button, 0, Qt.AlignLeft
        )

    def _build_right(self):
        self.right_panel = QWidget()
        layout = QVBoxLayout(self.right_panel)
        layout.setContentsMargins(10, 10, 10, 10)
        self.status_summary = QLabel(tr("Select images to inspect metadata"))
        self.status_summary.setTextFormat(Qt.PlainText)
        information_caption(self.status_summary)
        self.status_summary.setWordWrap(True)

        layout.addWidget(self.status_summary)
        self.tabs = QTabWidget()
        from kim_metadata_gps_actions import metadata_sources_button
        self.metadata_sources_button = metadata_sources_button(
            self.tabs, self.open_metadata_settings
        )
        self.tabs.setCornerWidget(
            self.metadata_sources_button, Qt.TopRightCorner
        )
        layout.addWidget(self.tabs, 1)
        self.overview = QWidget()
        overview_layout = QVBoxLayout(self.overview)
        overview_layout.setContentsMargins(10, 10, 10, 10)
        overview_layout.setSpacing(8)
        self.show_empty = QCheckBox(tr("Show empty fields"))
        self.show_empty.toggled.connect(lambda _checked: self.update_overview())
        self.configure_overview = QPushButton(tr('Configure fields…'))
        self.configure_overview.setIcon(QIcon.fromTheme('configure'))
        self.configure_overview.clicked.connect(
            self.configure_overview_fields
        )
        profile_row = QHBoxLayout()
        profile_row.addWidget(QLabel(tr("Display profile:")))

        self.display_profile = QComboBox()
        self.display_profile.setAccessibleName(tr("Metadata display profile"))
        self.display_profile.setMaximumWidth(480)
        profile_row.addWidget(self.display_profile, 1)

        self.display_profile_details = QPushButton(
            QIcon.fromTheme("document-edit"),
            tr("Edit profile…"),
        )

        self.display_profile_details.clicked.connect(
            self.show_display_profile_details
        )

        profile_row.addWidget(self.display_profile_details)
        profile_row.addWidget(self.configure_overview)
        profile_row.addSpacing(8)
        profile_row.addWidget(self.show_empty)
        profile_row.addStretch(1)

        overview_layout.addLayout(profile_row)

        self.display_profile_summary = QLabel()
        self.display_profile_summary.setTextFormat(Qt.PlainText)
        self.display_profile_summary.setWordWrap(True)
        information_caption(self.display_profile_summary)
        self.display_profile_summary.hide()

        overview_layout.addWidget(self.display_profile_summary)

        self.display_profile_notice = QLabel()
        self.display_profile_notice.setTextFormat(Qt.PlainText)
        self.display_profile_notice.setWordWrap(True)
        self.display_profile_notice.hide()
        overview_layout.addWidget(self.display_profile_notice)

        self._refresh_display_profiles()

        self.display_profile.currentIndexChanged.connect(
            self._display_profile_changed
        )
        self.overview_loading = QLabel(tr('Loading metadata…'))
        self.overview_loading.setTextFormat(Qt.PlainText)
        overview_layout.addWidget(self.overview_loading)
        self.overview_retry = QPushButton(tr('Retry metadata'))
        self.overview_retry.setIcon(QIcon.fromTheme('view-refresh'))
        self.overview_retry.clicked.connect(self.retry_overview)
        self.overview_retry.hide()
        overview_layout.addWidget(self.overview_retry, 0, Qt.AlignLeft)
        self.overview_scroll = QScrollArea()
        self.overview_scroll.setWidgetResizable(True)
        self.overview_body = QWidget()
        self.overview_layout = QVBoxLayout(self.overview_body)
        self.overview_layout.setContentsMargins(0, 0, 0, 0)
        self.overview_layout.setSpacing(0)
        self.overview_scroll.setWidget(self.overview_body)
        self.overview_scroll.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        overview_layout.addWidget(self.overview_scroll, 1)
        self.tabs.addTab(self.overview, tr("Overview"))

        tags = QWidget()
        tags_layout = QVBoxLayout(tags)
        tags_layout.setContentsMargins(10, 10, 10, 10)
        tags_layout.setSpacing(8)
        search_row = QHBoxLayout()
        search_row.addWidget(QLabel(tr("Search")))
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr("Search tag names, values, groups or identifiers"))
        search_row.addWidget(self.search, 1)
        search_row.addWidget(QLabel(tr("View:")))
        self.tag_view_mode = QComboBox()
        self.tag_view_mode.addItems([tr("Grouped"), tr("Flat")])
        self.tag_view_mode.setToolTip(tr("Choose grouped or flat metadata inspection"))
        search_row.addWidget(self.tag_view_mode)
        tags_layout.addLayout(search_row)
        load_row = QHBoxLayout()
        self.all_tags_status = QLabel(tr('Open All tags to read complete metadata.'))
        self.all_tags_status.setTextFormat(Qt.PlainText)
        load_row.addWidget(self.all_tags_status, 1)
        self.all_tags_progress = QProgressBar()
        self.all_tags_progress.setRange(0, 0)
        self.all_tags_progress.setMaximumWidth(140)
        self.all_tags_progress.hide()
        load_row.addWidget(self.all_tags_progress)
        self.all_tags_cancel = QPushButton(tr('Cancel'))
        style_button(self.all_tags_cancel)
        self.all_tags_cancel.clicked.connect(self.cancel_all_tags)
        self.all_tags_cancel.hide()
        load_row.addWidget(self.all_tags_cancel)
        self.all_tags_retry = QPushButton(tr('Load all metadata'))
        self.all_tags_retry.clicked.connect(self._request_all_tags)
        self.all_tags_retry.hide()
        load_row.addWidget(self.all_tags_retry)
        tags_layout.addLayout(load_row)
        self.model = TagModel(False, self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.horizontalHeader().sectionClicked.connect(self._sort_tags)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 150)
        self.table.setColumnWidth(2, 118)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.selectionModel().currentChanged.connect(self.show_entry_value)
        self.grouped_tree = QTreeView()
        self.grouped_model = TagModel(True, self)
        self.grouped_tree.setModel(self.grouped_model)
        self.grouped_tree.setRootIsDecorated(True)
        self.grouped_tree.setAlternatingRowColors(True)
        self.grouped_tree.setUniformRowHeights(True)
        self.grouped_tree.setWordWrap(False)
        self.grouped_tree.setTextElideMode(Qt.ElideRight)
        self.grouped_tree.header().setSectionResizeMode(0, QHeaderView.Interactive)
        self.grouped_tree.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.grouped_tree.setColumnWidth(0, 235)
        self.grouped_tree.selectionModel().currentChanged.connect(self.show_grouped_entry)
        self.grouped_tree.expanded.connect(self._group_expanded)
        self.grouped_tree.collapsed.connect(self._group_collapsed)
        self.grouped_tree.verticalScrollBar().valueChanged.connect(self._tag_scroll_changed)
        self.tags_stack = QStackedWidget()
        self.tags_stack.addWidget(self.grouped_tree)
        self.tags_stack.addWidget(self.table)
        self.tag_details = QWidget()
        details_layout = QVBoxLayout(self.tag_details)
        details_layout.setContentsMargins(0, 3, 0, 0)
        details_layout.setSpacing(4)
        self.entry_identity = QLabel("")
        self.entry_identity.setTextFormat(Qt.PlainText)
        self.entry_identity.setWordWrap(True)
        self.entry_identity.setTextInteractionFlags(Qt.TextSelectableByMouse)
        details_layout.addWidget(self.entry_identity)
        self.value_detail = QPlainTextEdit()
        self.value_detail.setReadOnly(True)
        self.value_detail.setMinimumHeight(54)
        self.value_detail.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        details_layout.addWidget(self.value_detail, 1)
        self.details_placeholder = QLabel(tr("Select a tag to inspect its details"))
        self.details_placeholder.setTextFormat(Qt.PlainText)
        information_caption(self.details_placeholder)
        self.details_placeholder.setMinimumHeight(22)
        details_layout.addWidget(self.details_placeholder)
        self.entry_identity.hide()
        self.value_detail.hide()
        self.tags_splitter = QSplitter(Qt.Vertical)
        self.tags_splitter.addWidget(self.tags_stack)
        self.tags_splitter.addWidget(self.tag_details)
        self.tags_splitter.setStretchFactor(0, 4)
        self.tags_splitter.setStretchFactor(1, 1)
        self.tags_splitter.setCollapsible(0, False)
        self.tags_splitter.setCollapsible(1, False)
        self.tags_splitter.setSizes([420, 90])
        pin_hint = QLabel(
            tr('<span style="color: #32a852; font-weight: bold;">+</span>'
               ' Click a plus to show that field in Overview. '
               'Click its pin to remove it.')
        )
        pin_hint.setTextFormat(Qt.RichText)
        pin_hint.setWordWrap(True)
        information_caption(pin_hint)
        tags_layout.addWidget(pin_hint)

        tags_layout.addWidget(self.tags_splitter, 1)
        copy_row = QHBoxLayout()
        self.copy_button = QPushButton(tr("Copy raw value"))
        self.pin_button = QAction(tr('Show in overview'), self)
        self.pin_button.setIcon(QIcon.fromTheme('list-add'))
        self.pin_button.setEnabled(False)
        self.pin_button.triggered.connect(self.toggle_overview_entry)
        for view, model in ((self.table, self.model), (self.grouped_tree, self.grouped_model)):
            model.pin_preferences = self.overview_preferences
            delegate = PinDelegate(view, self.overview_preferences)
            delegate.toggled.connect(lambda index: self.toggle_overview_entry(index.data(Qt.UserRole)))
            GPSActionDelegate(view, self, lambda index: gps_field(index.model().record, index.data(Qt.UserRole))
                              if isinstance(index.data(Qt.UserRole), MetadataEntry) else None)
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self.copy_value)
        copy_row.addWidget(self.copy_button)
        inspect = QPushButton(tr('Details'))
        inspect.setIcon(QIcon.fromTheme('dialog-information'))
        inspect.clicked.connect(lambda: self.show_metadata_details(metadata_alternatives(self.selected_entry, self._tag_record)) if self.selected_entry else None)
        copy_row.addWidget(inspect)
        copy_row.addStretch(1)
        tags_layout.addLayout(copy_row)
        self.tabs.addTab(tags, tr("All tags"))
        self.search.textChanged.connect(self._filter_tags)
        self.tag_view_mode.currentTextChanged.connect(self._set_tag_view_mode)

        compare = QWidget()
        compare_layout = QVBoxLayout(compare)
        compare_layout.setContentsMargins(10, 8, 10, 8)
        compare_layout.setSpacing(7)
        compare_controls = QHBoxLayout()
        compare_controls.addWidget(QLabel(tr("View:")))
        self.compare_scope = QComboBox()
        self.compare_scope.addItems([tr('Overview fields'), tr('All fields')])
        self.compare_scope.currentTextChanged.connect(self._compare_scope_changed)
        compare_controls.addWidget(self.compare_scope)
        self.compare_mode = QComboBox()
        self.compare_mode.addItems([tr('Differences only'), tr('All values')])
        self.compare_mode.currentTextChanged.connect(self._populate_comparison)
        compare_controls.addWidget(self.compare_mode)
        self.swap_button = QPushButton(tr('Swap'))
        self.swap_button.setIcon(QIcon.fromTheme('object-flip-horizontal'))
        self.swap_button.clicked.connect(self.swap_comparison)
        compare_controls.addWidget(self.swap_button)
        self.compare_progress = QProgressBar()
        self.compare_progress.setRange(0, 0)
        self.compare_progress.setMaximumWidth(100)
        self.compare_progress.hide()
        compare_controls.addWidget(self.compare_progress)
        self.compare_cancel = QPushButton(tr('Cancel'))
        style_button(self.compare_cancel)
        self.compare_cancel.clicked.connect(self.cancel_comparison)
        self.compare_cancel.hide()
        compare_controls.addWidget(self.compare_cancel)
        self.compare_retry = QPushButton(tr('Load comparison'))
        self.compare_retry.clicked.connect(self._compare_scope_changed)
        self.compare_retry.hide()
        compare_controls.addWidget(self.compare_retry)
        compare_controls.addStretch(1)
        compare_layout.addLayout(compare_controls)
        self.comparison_empty = QLabel(
            tr("Select two images in the list to compare their metadata. Use Ctrl+click to select the second image."))
        self.comparison_empty.setTextFormat(Qt.PlainText)
        self.comparison_empty.setWordWrap(True)
        self.comparison_empty.setAlignment(Qt.AlignCenter)
        information_caption(self.comparison_empty)
        compare_layout.addWidget(self.comparison_empty, 1)
        self.comparison_content = QWidget()
        content_layout = QVBoxLayout(self.comparison_content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(6)
        preview_host = QWidget()
        image_header = QHBoxLayout(preview_host)
        image_header.setContentsMargins(0, 0, 0, 0)
        image_header.setSpacing(14)
        self.comparison_image_1_header = self._comparison_image_header(tr("Left image"), 0)
        self.comparison_image_2_header = self._comparison_image_header(tr("Right image"), 1)
        image_header.addWidget(self.comparison_image_1_header, 1)
        image_header.addWidget(self.comparison_image_2_header, 1)
        self.comparison_summary = QLabel("")
        self.comparison_summary.setTextFormat(Qt.PlainText)
        self.comparison_summary.setWordWrap(True)
        content_layout.addWidget(self.comparison_summary)
        self.comparison_model = ComparisonModel(self)
        self.comparison_tree = QTableView()
        self.comparison_tree.setModel(self.comparison_model)
        GPSActionDelegate(self.comparison_tree, self, self._comparison_gps_field, (1, 2))
        self.comparison_tree.setAlternatingRowColors(True)
        self.comparison_tree.setWordWrap(False)
        self.comparison_tree.setTextElideMode(Qt.ElideRight)
        self.comparison_tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.comparison_tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.comparison_tree.verticalHeader().hide()
        self.comparison_tree.verticalHeader().setDefaultSectionSize(28)
        header = self.comparison_tree.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        field_width = self.fontMetrics().horizontalAdvance(
            tr("Camera manufacturer")
        ) + 32
        self.comparison_tree.setColumnWidth(0, field_width)
        self.comparison_field_space = QWidget()
        self.comparison_field_space.setFixedWidth(field_width)
        image_header.insertWidget(0, self.comparison_field_space)
        image_header.setSpacing(0)
        image_header.addStretch(1)
        header.sectionResized.connect(lambda *_args: self._align_comparison_columns())
        header.geometriesChanged.connect(self._align_comparison_columns)
        self.comparison_splitter = QSplitter(Qt.Vertical)
        self.comparison_splitter.setChildrenCollapsible(False)
        self.comparison_splitter.addWidget(preview_host)
        self.comparison_splitter.addWidget(self.comparison_tree)
        self.comparison_splitter.setStretchFactor(0, 3)
        self.comparison_splitter.setStretchFactor(1, 2)
        self.comparison_splitter.setSizes([340, 240])
        content_layout.addWidget(self.comparison_splitter, 1)
        details = QPushButton(tr('Details…'))
        details.setIcon(QIcon.fromTheme('dialog-information'))
        details.clicked.connect(self.show_comparison_details)
        details.setEnabled(self.comparison_model.rowCount() > 0)

        def update_details_enabled(*_args):
            details.setEnabled(
                self.comparison_model.rowCount() > 0
            )

        self.comparison_model.modelReset.connect(
            update_details_enabled
        )
        self.comparison_model.rowsInserted.connect(
            update_details_enabled
        )
        self.comparison_model.rowsRemoved.connect(
            update_details_enabled
        )
        content_layout.addWidget(details, 0, Qt.AlignRight)
        self.comparison_tree.doubleClicked.connect(lambda _index: self.show_comparison_details())
        self.comparison_content.hide()
        compare_layout.addWidget(self.comparison_content, 1)
        self.tabs.addTab(compare, tr("Compare"))

        sources_panel = QWidget()
        sources_layout = QVBoxLayout(sources_panel)
        sources_layout.setContentsMargins(8, 8, 8, 8)

        self.sources_scroll = QScrollArea()
        self.sources_scroll.setWidgetResizable(True)
        self.sources_scroll.setFrameShape(QFrame.NoFrame)

        sources_body = QWidget()
        sources_content = QVBoxLayout(sources_body)
        sources_content.setContentsMargins(5, 5, 5, 5)
        sources_content.setSpacing(11)

        def section_heading(caption):
            label = QLabel(caption)
            label.setTextFormat(Qt.PlainText)
            font = label.font()
            font.setBold(True)
            label.setFont(font)
            sources_content.addWidget(label)

        def section_value():
            label = QLabel()
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(
                Qt.TextSelectableByMouse
            )
            sources_content.addWidget(label)
            return label

        self.sources_status = section_value()

        section_heading(tr('Metadata reading priority'))
        self.sources_priority = section_value()

        section_heading(tr('Common metadata fields'))
        self.sources_common = section_value()

        section_heading(tr('Camera and GPS'))
        self.sources_gps = section_value()

        section_heading(tr('Associated sidecars'))
        self.sources_sidecars = section_value()

        section_heading(tr('Metadata representations'))
        self.sources_representations = section_value()

        section_heading(tr('Storage targets'))
        self.sources_target_note = section_value()
        self.sources_target_note.setText(
            tr('Browser is read-only. No storage targets or '
               'metadata changes are proposed. Use the Editor '
               'to prepare changes and review their targets.')
        )

        sources_content.addStretch(1)

        self.sources_scroll.setWidget(sources_body)
        sources_layout.addWidget(self.sources_scroll, 1)

        self.tabs.addTab(
            sources_panel, tr('Sources && Targets')
        )
        self.tabs.currentChanged.connect(self._tab_changed)

    def _comparison_image_header(self, role, side):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(role))
        panel.selector = QComboBox()
        panel.selector.setAccessibleName(role)
        panel.selector.addItem(tr('Choose image…'), None)
        panel.selector.currentIndexChanged.connect(lambda _row: self.assign_comparison(side, panel.selector.currentData()))
        layout.addWidget(panel.selector)
        panel.preview = ComparisonPreview(side, panel)
        panel.preview.assigned.connect(lambda path: self.assign_comparison(side, path))
        panel.preview.swapped.connect(self.swap_comparison)
        panel.preview.setText(tr('Drop a loaded image here'))
        layout.addWidget(panel.preview, 1)
        panel.filename = QLabel('')
        panel.filename.setTextFormat(Qt.PlainText)
        panel.filename.setWordWrap(True)
        layout.addWidget(panel.filename)
        panel.info = QLabel('')
        panel.info.setTextFormat(Qt.PlainText)
        layout.addWidget(panel.info)
        return panel

    def assign_comparison(self, side, path):
        if side not in (0, 1) or (path is not None and path not in self.paths):
            return
        opposite = 1 - side
        if path is not None and path == self.comparison_slots[opposite]:
            previous = self.comparison_slots[side]
            if previous is None or previous == path:
                self._update_slot_headers()
                self.comparison_summary.setText(tr('Choose a different image for the other comparison slot.'))
                return
            self.comparison_slots[opposite] = previous
        self._comparison_cancelled = False
        self.compare_retry.hide()
        self.comparison_model.set_result(None)
        self.comparison_slots[side] = path
        self.compared_paths = tuple(self.comparison_slots) if all(self.comparison_slots) else None
        self.pending_comparison_paths = self.compared_paths
        self._comparison_records.clear()
        self._comparison_stamps.clear()
        self._comparison_overviews.clear()
        self._comparison_overview_stamps.clear()
        self._comparison_previews = {key: value for key, value in self._comparison_previews.items() if key in self.comparison_slots}
        self._cancel_metadata()
        if self._comparison_worker is not None:
            self._comparison_worker.requestInterruption()
        self._update_slot_headers()
        self.comparison_content.show()
        self.comparison_empty.hide()
        self.comparison_summary.setText(tr('Preparing metadata comparison…') if self.compared_paths else tr('Assign a left image and a right image.'))
        for worker in self.preview_workers:
            if worker.path not in self._wanted_previews():
                worker.requestInterruption()
        self._ensure_preview()
        self._comparison_ready()
        self._pump_metadata()

    def swap_comparison(self):
        if all(self.comparison_slots):
            left, right = self.comparison_slots
            self.comparison_slots[:] = [right, left]
            self.assign_comparison(0, right)

    def _update_slot_headers(self):
        for side, panel in enumerate((self.comparison_image_1_header, self.comparison_image_2_header)):
            path = self.comparison_slots[side]
            panel.selector.blockSignals(True)
            panel.selector.setCurrentIndex(max(0, panel.selector.findData(path)))
            panel.selector.blockSignals(False)
            panel.preview.path = path
            if path:
                self._update_comparison_header(panel, path)
            else:
                panel.filename.clear()
                panel.info.clear()
                panel.preview.set_image(QImage())
                panel.preview.setText(tr('Drop a loaded image here'))

    def choose_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, tr("Open images"), str(Path.home()), tr("Images and XMP sidecars (*)"))
        if files:
            self.set_images([*self.paths, *files])

    def _selected_image_paths(self):
        rows = sorted(self.image_list.row(item) for item in self.image_list.selectedItems())
        return tuple(self.paths[row] for row in rows if 0 <= row < len(self.paths))

    def _eligible_editor_paths(self):
        return [path for path in self.paths if Path(path).suffix.lower() != ".pdf"]

    def _update_compare_button(self):
        self._update_health_button()
        selected = self._selected_image_paths()
        enabled = len(selected) == 2
        self.compare_images_button.setEnabled(enabled)
        if enabled:
            self.compare_images_button.setToolTip(tr("Compare the two selected images"))
        else:
            self.compare_images_button.setToolTip(tr("Select exactly two images to compare their metadata"))
        if hasattr(self, "edit_metadata_button"):
            eligible = self._eligible_editor_paths()
            self.edit_metadata_button.setEnabled(bool(eligible))
            if eligible:
                excluded = len(self.paths) - len(eligible)
                if excluded:
                    self.edit_metadata_button.setToolTip(
                        tr("Open {eligible} in the read-only Metadata Editor "
                           "({excluded} will be excluded)").format(
                            eligible=trn("{count} eligible image", "{count} eligible images", len(eligible)).format(
                                count=len(eligible)
                            ),
                            excluded=trn("{count} PDF document", "{count} PDF documents", excluded).format(
                                count=excluded
                            ),
                        )
                    )
                else:
                    self.edit_metadata_button.setToolTip(
                        tr("Open the loaded images in the read-only Metadata Editor")
                    )
            elif self.paths:
                self.edit_metadata_button.setToolTip(
                    tr("Edit metadata is unavailable: PDF documents are not editable.")
                )
            else:
                self.edit_metadata_button.setToolTip(
                    tr("Load at least one image to open the Metadata Editor")
                )

    def reusable_editor_for_path(self, path):
        """Return an open, idle MetadataEditor that already contains path, or None."""
        target = _source_path(Path(path).expanduser())
        candidates = list(getattr(self, "_editors", ())) + list(getattr(self, "_gps_editors", ()))
        for editor in reversed(candidates):
            if getattr(editor, "_closing", False):
                continue
            if getattr(editor, "_gps_dialog", None) is not None:
                continue
            if target in getattr(editor, "_path_rows", {}):
                return editor
        return None

    def open_in_editor(self):
        """Launch the existing read-only Metadata Editor with eligible loaded images."""
        eligible = self._eligible_editor_paths()
        if not eligible:
            message = (
                tr("No eligible images are loaded. PDF documents are not editable in Metadata Editor.")
                if self.paths else
                tr("Select at least one image first.")
            )
            QMessageBox.information(self, tr("Edit metadata"), message)
            return None
        current = self._current_path()
        active = current if current in eligible else eligible[0]
        excluded = len(self.paths) - len(eligible)
        if excluded:
            self.statusBar().showMessage(
                tr("Excluded {excluded}; opening {eligible} in Metadata Editor.").format(
                    excluded=trn("{count} PDF document", "{count} PDF documents", excluded).format(count=excluded),
                    eligible=trn("{count} image", "{count} images", len(eligible)).format(count=len(eligible)),
                ),
                5000,
            )
        from kim_metadata_editor import MetadataEditor
        editors = getattr(self, "_editors", None)
        if editors is None:
            editors = self._editors = []
        editor = MetadataEditor(eligible, current_path=active)
        editor.setAttribute(Qt.WA_DeleteOnClose)
        editors.append(editor)
        editor.destroyed.connect(lambda: editors.remove(editor) if editor in editors else None)
        editor.show()
        return editor

    def open_metadata_settings(self):
        """Open shared Metadata preferences using the central MetadataSettingsTab."""
        from kim_settings_dialog import MetadataSettingsTab
        self.metadata_preferences.reload()
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("KIMng - Metadata sources"))
        dialog.resize(460, 340)
        layout = QVBoxLayout(dialog)
        tab = MetadataSettingsTab(self.metadata_preferences, dialog, sources_only=True)
        layout.addWidget(tab, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults
        )
        style_button_box(buttons)
        buttons.button(QDialogButtonBox.RestoreDefaults).clicked.connect(tab.restore_defaults)

        baseline = tab.snapshot()

        def save_settings():
            try:
                self.metadata_preferences.save(priority=tab.snapshot()[0], expected=baseline)
            except (OSError, ValueError) as error:
                QMessageBox.warning(dialog, tr("Cannot save metadata preferences"), str(error))
                return
            dialog.accept()

        buttons.accepted.connect(save_settings)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.Accepted:
            self._reload_overview_preferences()

    def _selection_changed(self):
        self._update_compare_button()

    def _tab_changed(self, index):
        self.status_summary.setVisible(index != 2)
        if index != 0:
            self._metadata_prefetch_timer.stop()
            self._metadata_prefetch_ready = False
            if (
                self.worker is not None
                and getattr(self.worker, '_kim_prefetch', False)
            ):
                self._cancel_metadata()
        self._reload_overview_preferences()
        if index == 2 and self._single_splitter_sizes is None:
            self._single_splitter_sizes = self.splitter.sizes()
            self.selection_heading.hide()
            self.selection_count.hide()
            self._limit_metadata_sidebar()
        elif index != 2 and self._single_splitter_sizes is not None:
            self._limit_metadata_sidebar()
            self.selection_heading.show()
            self.selection_count.show()
            self._single_splitter_sizes = None
        self._cancel_tag_filter()
        if index != 1:
            self._all_requested_path = None
            if self.worker is not None and self.worker.fields is None:
                self._cancel_metadata()
        for widget in (self.preview, self.filename, self.format_label, self.position_label,
                       self.previous_button, self.next_button):
            widget.setVisible(index != 2)
        self._ensure_preview()
        if index == 1:
            self._request_all_tags()
        elif index == 2:
            if self.compared_paths:
                self.pending_comparison_paths = self.compared_paths
                self._comparison_ready()
                self._pump_metadata()
            elif len(self._selected_image_paths()) == 2:
                self._begin_comparison(self._selected_image_paths())
            else:
                self.comparison_content.show()
                self.comparison_empty.hide()
                self.comparison_summary.setText(tr('Assign a left image and a right image. You can also Ctrl+click two images and choose Compare images.'))
        elif index == 3:
            self._all_requested_path = self._current_path()
            self.update_current()
        else:
            self.update_current()

    def _refresh_display_profiles(self):
        """Reload saved collections without altering the current Overview."""
        from kim_metadata_profiles import available_metadata_profiles
        from kim_settings_file import read_metadata_profile_document

        selected = self.display_profile.currentData()
        selected_name = selected["name"] if selected else None

        error = ""

        try:
            profiles = available_metadata_profiles(
                read_metadata_profile_document()
            )
        except (OSError, ValueError) as exc:
            profiles = []
            error = tr("Unable to load metadata profiles: {error}").format(error=exc)

        previous = self.display_profile.blockSignals(True)

        try:
            self.display_profile.clear()
            self.display_profile.addItem(tr("Default Overview"), None)

            selected_index = 0

            for profile in profiles:
                self.display_profile.addItem(
                    profile["name"], profile
                )

                if profile["name"] == selected_name:
                    selected_index = self.display_profile.count() - 1

            metrics = self.display_profile.fontMetrics()

            self.display_profile.view().setMinimumWidth(
                max(
                    metrics.horizontalAdvance(
                        self.display_profile.itemText(index)
                    )
                    for index in range(self.display_profile.count())
                ) + 48
            )

            self.display_profile.setCurrentIndex(selected_index)

        finally:
            self.display_profile.blockSignals(previous)

        self._apply_display_profile(error)

    def show_display_profile_details(self):
        from kim_ui import edit_metadata_profile
        edit_metadata_profile(self.display_profile, self)

    def _apply_display_profile(self, error=""):
        profile = self.display_profile.currentData()

        try:
            self.overview_preferences.set_display_profile(profile)
        except ValueError as exc:
            error = str(exc)

            previous = self.display_profile.blockSignals(True)
            self.display_profile.setCurrentIndex(0)
            self.display_profile.blockSignals(previous)

            self.overview_preferences.set_display_profile(None)

        active = self.overview_preferences.displaying_profile
        was_active = getattr(self, "_was_displaying_profile", False)

        if active != was_active:
            previous = self.show_empty.blockSignals(True)

            try:
                if active:
                    self._default_overview_show_empty = (
                        self.show_empty.isChecked()
                    )
                    self.show_empty.setChecked(True)
                else:
                    self.show_empty.setChecked(
                        getattr(
                            self, "_default_overview_show_empty", False
                        )
                    )
            finally:
                self.show_empty.blockSignals(previous)

        self._was_displaying_profile = active

        self.configure_overview.setVisible(not active)
        self.display_profile_details.setVisible(active)

        profile = self.display_profile.currentData()

        if active and profile:
            fields = profile["fields"]

            count = sum(
                field["value"] is not None for field in fields
            )

            count_text = (
                trn("{count} specified value", "{count} specified values", count).format(count=count)
                if count else tr("No specified values")
            )

            self.display_profile_summary.setText(
                " · ".join(filter(None, (
                    profile["description"],
                    trn("{count} field", "{count} fields", len(fields)).format(count=len(fields)),
                    count_text,
                )))
            )
            self.display_profile_summary.show()

        else:
            self.display_profile_summary.clear()
            self.display_profile_summary.hide()

        self.display_profile_notice.setText(error)
        self.display_profile_notice.setVisible(bool(error))

    def _display_profile_changed(self, *_):
        previous = tuple(self.overview_preferences.display_fields)

        self._apply_display_profile()

        if previous != tuple(self.overview_preferences.display_fields):
            self.overview_configuration_changed()

    def _reload_overview_preferences(self):
        if self._closing:
            return
        previous = list(self.overview_preferences.display_fields)
        priority = self.metadata_preferences.priority
        self.metadata_preferences.reload()
        self.overview_preferences.reload()
        self._refresh_display_profiles()
        if previous != self.overview_preferences.display_fields:
            self.overview_configuration_changed()
        elif priority != self.metadata_preferences.priority:
            self._displayed_overview = None
            if self.tabs.currentIndex() == 2:
                self._populate_comparison()
            else:
                self.update_current()
        self._update_pin_button()
        self.table.viewport().update()
        self.grouped_tree.viewport().update()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow() and hasattr(self, 'overview_preferences'):
            QTimer.singleShot(0, self._reload_overview_preferences)

    def _navigate_image(self, offset):
        target_row = self.image_list.currentRow() + offset
        if not 0 <= target_row < self.image_list.count():
            return
        item = self.image_list.item(target_row)
        if len(self._selected_image_paths()) > 1:
            self.image_list.setCurrentItem(item, QItemSelectionModel.NoUpdate)
        else:
            self.image_list.setCurrentRow(target_row)

    def compare_images(self):
        selected = self._selected_image_paths()
        if len(selected) != 2:
            self.comparison_empty.setText(
                tr("Select two images in the list to compare their metadata. Use Ctrl+click to select the second image."))
            self.comparison_empty.show()
            self.comparison_content.hide()
            self.tabs.setCurrentIndex(2)
            return
        self._begin_comparison(selected)

    def _begin_comparison(self, selected):
        if len(selected) != 2:
            return
        self.comparison_slots[:] = list(selected)
        self.tabs.setCurrentIndex(2)
        self.assign_comparison(0, selected[0])

    def _compare_scope_changed(self, *_args):
        self._clear_metadata_errors(self.compared_paths or ())
        self._comparison_cancelled = False
        self.compare_retry.hide()
        self._cancel_metadata()
        self.pending_comparison_paths = self.compared_paths
        self._populate_comparison()
        self._pump_metadata()

    def cancel_comparison(self):
        self._comparison_cancelled = True
        self._cancel_metadata()
        if self._comparison_worker:
            self._comparison_worker.requestInterruption()
        self.comparison_summary.setText(tr('Comparison loading canceled.'))
        self.compare_progress.hide()
        self.compare_cancel.hide()
        self.compare_retry.show()

    def _comparison_ready(self):
        self._populate_comparison()

    def _comparison_record(self, path):
        if self.compare_scope.currentIndex() == 1:
            return self._full_record(path)
        record = self._overview_record(path)
        return self.overview_preferences.select_record(record) if record is not None and not record.error else record

    def _comparison_key(self, records):
        return (self.compared_paths, self.compare_scope.currentIndex(), self.overview_preferences.selectors,
                tuple(field.key for field in self.overview_preferences.display_fields),
                tuple((_record_stamp(record.path, record.sidecars), id(record) if record.error else 0) for record in records),
                self.metadata_preferences.priority if self.compare_scope.currentIndex() != 1 else ())

    def _populate_comparison(self, *_args):
        if not hasattr(self, 'comparison_model') or self.tabs.currentIndex() != 2 or self._closing or self._comparison_cancelled:
            return
        if not self.compared_paths:
            return
        self._update_slot_headers()
        self.comparison_content.show()
        self.comparison_empty.hide()
        self.pending_comparison_paths = self.compared_paths
        records = tuple(self._comparison_record(path) for path in self.compared_paths)
        self._comparison_gps_records = records
        if any(record is None for record in records):
            self.comparison_model.set_result(None)
            scope = tr('full metadata') if self.compare_scope.currentIndex() == 1 else tr('overview fields')
            ready = sum(record is not None for record in records)
            names = tr('{first} and {second}').format(
                first=Path(self.compared_paths[0]).name,
                second=Path(self.compared_paths[1]).name,
            )
            self.comparison_summary.setText(
                tr('Reading {scope}: {ready} of 2 images ready ({names})…').format(
                    scope=scope, ready=ready, names=names
                )
            )
            self.compare_progress.show()
            self.compare_cancel.show()
            self._pump_metadata()
            return
        key = self._comparison_key(records)
        result = self.comparison_data if self._comparison_data_key == key else self._comparison_cache.get(key)
        if result is not None:
            self.comparison_data = result
            self._comparison_data_key = key
            if key in self._comparison_cache:
                self._comparison_cache.move_to_end(key)
            self.comparison_model.set_result(result, self.compare_mode.currentIndex() == 0)
            counts = result.counts
            summary_parts = [
                tr("{count} matching").format(count=counts.get('identical', 0)),
                trn("{count} difference", "{count} differences", len(result.differences)).format(
                    count=len(result.differences)
                ),
                trn("{count} field shown", "{count} fields shown", self.comparison_model.rowCount()).format(
                    count=self.comparison_model.rowCount()
                ),
            ]
            if result.conflicts:
                summary_parts.append(
                    trn(
                        "{count} IPTC/XMP source conflict",
                        "{count} IPTC/XMP source conflicts",
                        result.conflicts,
                    ).format(count=result.conflicts)
                )
            self.comparison_summary.setText(
                ' · '.join(summary_parts) + ''.join('\n' + record.error for record in records if record.error)
            )
            self.compare_progress.hide()
            self.compare_cancel.hide()
            self.pending_comparison_paths = None
            return
        self.comparison_model.set_result(None)
        scope = tr('full metadata') if self.compare_scope.currentIndex() == 1 else tr('overview fields')
        names = tr('{first} and {second}').format(
            first=Path(self.compared_paths[0]).name,
            second=Path(self.compared_paths[1]).name,
        )
        self.comparison_summary.setText(tr('Comparing {scope} for {names}…').format(scope=scope, names=names))
        self.compare_progress.show()
        self.compare_cancel.show()
        if self._comparison_worker is not None:
            if self._comparison_worker.key != key:
                self._comparison_worker.requestInterruption()
            return
        worker = ComparisonWorker(*records, self.compare_scope.currentIndex() == 1, key, self)
        worker.overview_fields = tuple(self.overview_preferences.display_fields)
        worker.priority = self.metadata_preferences.priority
        worker.locale = QLocale().name()
        self._comparison_worker = worker
        worker.completed.connect(lambda data, error: self._comparison_result(worker, data, error), Qt.QueuedConnection)
        worker.finished.connect(lambda: self._comparison_finished(worker), Qt.QueuedConnection)
        worker.start()

    def _comparison_result(self, worker, result, error):
        if self._closing or worker.isInterruptionRequested() or self._comparison_cancelled or not self.compared_paths:
            return
        records = tuple(self._comparison_record(path) for path in self.compared_paths)
        self._comparison_gps_records = records
        if any(record is None for record in records) or worker.key != self._comparison_key(records):
            return
        if error:
            self.comparison_summary.setText(error)
            self._comparison_cancelled = True
            self.compare_progress.hide()
            self.compare_cancel.hide()
            self.compare_retry.show()
            return
        self.comparison_data, self._comparison_data_key = result, worker.key
        if result.bytes <= self.comparison_cache_budget:
            self._comparison_cache[worker.key] = result
            while len(self._comparison_cache) > 4 or sum(value.bytes for value in self._comparison_cache.values()) > self.comparison_cache_budget:
                self._comparison_cache.popitem(last=False)
        self._populate_comparison()

    def _comparison_finished(self, worker):
        self._comparison_worker = None
        worker.deleteLater()
        if self._closing:
            self._finish_close()
        elif not self._comparison_cancelled:
            self._populate_comparison()

    def show_comparison_details(self):
        index = self.comparison_tree.currentIndex()
        if not index.isValid():
            index = self.comparison_model.index(0, 0)
            if not index.isValid():
                return
            self.comparison_tree.selectRow(0)
            self.comparison_tree.setCurrentIndex(index)
        row = index.siblingAtColumn(0).data(Qt.UserRole)
        if row:
            entries = [row.reference, row.comparison]
            if row.identity.startswith('Overview field '):
                selector = row.identity.removeprefix('Overview field ')
                field = next((field for field in self.overview_preferences.display_fields if field.selector == selector), None)
                if field:
                    for path in self.compared_paths:
                        record = self._comparison_record(path)
                        for entry in field.entries(record):
                            if not any(entry is existing for existing in entries):
                                entries.append(entry)
            self.show_metadata_details(entries, row.label)

    def _align_comparison_columns(self):
        if not hasattr(self, 'comparison_field_space'):
            return
        self.comparison_field_space.setFixedWidth(self.comparison_tree.columnWidth(0) + self.comparison_tree.frameWidth())
        self.comparison_image_1_header.setFixedWidth(self.comparison_tree.columnWidth(1))
        self.comparison_image_2_header.setFixedWidth(self.comparison_tree.columnWidth(2))

    @staticmethod
    def _source_conflict_count(reference, comparison):
        aliases = {
            "description": "description", "caption-abstract": "description",
            "imagedescription": "description", "title": "title", "objectname": "title",
            "subject": "keywords", "keywords": "keywords", "creator": "creator",
            "by-line": "creator", "rights": "rights", "copyright": "rights",
            "copyrightnotice": "rights",
        }
        conflicts = set()
        for record in (reference, comparison):
            values = {}
            for entry in record.entries:
                concept = aliases.get(entry.name.casefold())
                if not concept:
                    continue
                groups = {str(group).casefold() for group in entry.groups}
                family = ("IPTC-IIM" if any(group.startswith("iptc") for group in groups) else
                          "XMP" if any(group.startswith("xmp") for group in groups) else None)
                if family:
                    values.setdefault(concept, {}).setdefault(family, set()).add(json.dumps(
                        entry.value, ensure_ascii=False, sort_keys=True, default=str))
            for concept, families in values.items():
                if "IPTC-IIM" in families and "XMP" in families and families["IPTC-IIM"] != families["XMP"]:
                    conflicts.add(concept)
        return len(conflicts)

    def _update_comparison_header(self, panel, path, record=None):
        panel.filename.setText(Path(path).name)
        panel.filename.setToolTip(path)
        full_preview = self._preview_for(path)
        preview = full_preview or self.thumbnails.get(path)
        panel.preview.set_image(preview[0] if preview else QImage())
        if full_preview is not None:
            trace_milestone("gui.first_preview_ready")
        if preview is None:
            panel.preview.setText(self._preview_failure(path) or tr('Loading preview…'))
        record = record or self._overview_record(path)
        width = next((entry.value for entry in record.entries if entry.name == 'ImageWidth'), None) if record else None
        height = next((entry.value for entry in record.entries if entry.name == 'ImageHeight'), None) if record else None
        panel.info.setText(
            tr('Source: {width} × {height} px').format(width=width, height=height)
            if width and height
            else tr('Source dimensions pending')
        )

    def set_images(self, paths):
        self._gif_preview_retries.clear()
        self._metadata_prefetch_timer.stop()
        self._metadata_prefetch_ready = False
        self._metadata_prefetch_attempted.clear()
        self._metadata_scan_completed.clear()
        self._metadata_traversal_key = None
        self._metadata_scan_finished_announced = False
        current = self._current_path()
        self.paths = list(dict.fromkeys(_source_path(Path(path).expanduser()) for path in paths))
        self.image_list.blockSignals(True)
        self.image_list.clear()
        self._icon_paths.clear()
        self._path_rows = {path: row for row, path in enumerate(self.paths)}
        for path in self.paths:
            item = QListWidgetItem(Path(path).name)
            item.setSizeHint(QSize(0, max(self.image_list.iconSize().height() + 4, self.image_list.fontMetrics().height() + 6)))
            item.setToolTip(path)
            item.setData(Qt.UserRole, path)
            item.setData(METADATA_STATUS_ROLE, self._metadata_item_status(path))
            self.image_list.addItem(item)
            cached = self.thumbnails.get(path) or self.previews.get(path)
            if cached is not None:
                item.setIcon(QIcon(QPixmap.fromImage(cached[0]).scaled(QSize(48, 36), Qt.KeepAspectRatio, Qt.SmoothTransformation)))
        self._thumbnail_seen = {path: stamp for path, stamp in self._thumbnail_seen.items() if path in self._path_rows}
        for worker in tuple(self.thumbnail_workers):
            if worker.path not in self._path_rows:
                worker.requestInterruption()
        self.selection_count.setText(trn('{count} image', '{count} images', len(self.paths)).format(count=len(self.paths)))
        if self.paths:
            self.image_list.setCurrentRow(self.paths.index(current) if current in self.paths else 0)
        self.image_list.blockSignals(False)
        for panel in (self.comparison_image_1_header, self.comparison_image_2_header):
            panel.selector.blockSignals(True)
            panel.selector.clear()
            panel.selector.addItem(tr('Choose image…'), None)
            for path in self.paths:
                panel.selector.addItem(Path(path).name, path)
                panel.selector.setItemData(panel.selector.count() - 1, path, Qt.ToolTipRole)
            panel.selector.blockSignals(False)
        self._update_slot_headers()
        self.update_current()
        self._update_compare_button()
        QTimer.singleShot(0, self._pump_thumbnails)

    def _comparison_gps_field(self, index):
        row = index.data(Qt.UserRole)
        if row is None or not self.compared_paths or index.column() not in (1, 2):
            return None
        entry = row.reference if index.column() == 1 else row.comparison
        path = self.compared_paths[index.column() - 1]
        records = getattr(self, '_comparison_gps_records', ())
        record = records[index.column() - 1] if len(records) == 2 else None
        if record is None or record.path != path:
            return None
        if entry is not None:
            return gps_field(record, entry) if is_gps_entry(entry) else None
        exemplar = row.comparison if index.column() == 1 else row.reference
        if not is_gps_entry(exemplar):
            return None
        other = records[2 - index.column()]
        origin = gps_field(other, exemplar)
        current = gps_field(record)
        if origin and origin.camera and current.camera and current.position is None:
            return current  # Missing camera GPS: Add opens this column's image.
        return GPSField(
            path,
            None,
            False,
            tr('Not present · {group}').format(group=exemplar.group),
            tr('This representation is absent or incomplete. Inspect camera GPS in Overview; another location record will not be edited here.'),
        )

    def edit_gps_from_report(self, path, position):
        """Reuse Browser GPS proposal handling for the report's image."""
        if getattr(self, '_closing', False):
            return

        if path != self._current_path():
            return

        from kim_metadata_gps_actions import (
            GPSField, field_actions, dispatch
        )

        context = GPSField(
            path, position, True, 'Embedded camera GPS'
        )

        actions = field_actions(self, context)

        if len(actions) > 1:
            dispatch(self, context, actions[1])

    def reduce_gps_from_browser(self, path):
        """Open the existing reviewed GPS accuracy reduction action."""
        if getattr(self, "_closing", False):
            return

        if not path or path != self._current_path():
            return

        from kim_location_dialog import run_location

        try:
            run_location("reduce", ["--", *(self._selected_image_paths() or (path,))])
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(
                self, tr("Reduce GPS accuracy"), str(exc)
            )

    def remove_gps_from_browser(self, path):
        """Run reviewed removal for the currently inspected image."""
        if getattr(self, '_closing', False):
            return

        if not path or path != self._current_path():
            return

        try:
            from kim_metadata_workflow import remove_gps_from_images

            remove_gps_from_images([path])

        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(
                self, tr("Remove GPS metadata"), str(exc)
            )

    def view_gps_on_map(self):
        """Open the existing read-only GPS report for the current image."""
        path = self._current_path()
        if not path:
            QMessageBox.information(
                self, tr("View on map"), tr("Select an image first.")
            )
            return

        try:
            from kim_location_dialog import LocationDialog
            dialog = LocationDialog("report", [path], "create", None)
            dialog.set_report_edit_handler(
                self.edit_gps_from_report,
                allow_reduction=True,
            )
            dialog.exec()
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(
                self, tr("View on map"),
                tr("Could not open the GPS viewer: {error}").format(error=exc)
            )

    def _update_sources_targets(self):
        """Read-only summary using existing inspected metadata."""
        if self.tabs.currentIndex() != 3:
            return

        path = self._current_path()

        for widget in (
            self.sources_status,
            self.sources_priority,
            self.sources_common,
            self.sources_gps,
            self.sources_sidecars,
            self.sources_representations,
        ):
            widget.clear()

        if not path:
            self.sources_status.setText(
                tr('Select an image to inspect its metadata.')
            )
            return

        record = self._full_record(path)

        if record is None:
            self.sources_status.setText(
                tr('Loading metadata for {name}…').format(name=Path(path).name)
            )
            return

        if record.error:
            self.sources_status.setText(
                tr('Metadata unavailable: {error}').format(error=record.error)
            )
            return

        from collections import Counter

        self.sources_status.setText(
            Path(path).name + '\n' +
            trn('{count} metadata entry', '{count} metadata entries', len(record.entries)).format(
                count=len(record.entries)
            )
        )

        priority = self.metadata_preferences.priority

        self.sources_priority.setText(
            ' > '.join(str(item) for item in priority)
            if isinstance(priority, (tuple, list))
            else str(priority)
        )

        common_fields = (
            (tr('Title'), ('Title', 'ObjectName')),
            (tr('Description'), (
                'Description', 'Caption-Abstract',
                'ImageDescription',
            )),
            (tr('Keywords'), ('Subject', 'Keywords')),
            (tr('Creator'), ('Creator', 'Artist', 'By-line')),
            (tr('Copyright'), (
                'Rights', 'Copyright', 'CopyrightNotice',
            )),
            (tr('Usage terms'), ('UsageTerms',)),
        )

        descriptions = []

        for label, aliases in common_fields:
            entries = self._entries(record, aliases)

            chosen = (
                self._preferred(record, aliases)
                if entries else None
            )

            if chosen is None:
                descriptions.append(tr('{label}: Not present').format(label=label))
                continue

            value = _overview_value(chosen.value)
            text = str(value)

            if len(text) > 180:
                text = text[:177] + '…'

            alternate_count = len(entries) - 1

            if alternate_count:
                text += ' (' + trn(
                    '{count} alternate representation',
                    '{count} alternate representations',
                    alternate_count,
                ).format(count=alternate_count) + ')'

            descriptions.append(tr('{label}: {value}').format(label=label, value=text))

        self.sources_common.setText(
            '\n'.join(descriptions)
        )

        camera = self._camera_values(
            'Camera', ('Make', 'Model'), record
        )

        from kim_location_ui import position_text

        gps = gps_field(record)

        if gps is not None and gps.position is not None:
            location = position_text(gps.position)
            location_source = gps.provenance.replace(
                'Embedded image · ', ''
            ).replace('Embedded image', '').strip()
        else:
            location = tr('No verified embedded camera GPS location')
            location_source = ''

        camera_text = (
            ' | '.join(camera)
            if camera
            else tr('Not present')
        )

        gps_lines = [
            tr('Camera: {camera}').format(camera=camera_text),
            tr('GPS location: {location}').format(location=location),
        ]

        if location_source:
            gps_lines.append(
                tr('Representation: {source}').format(source=location_source)
            )

        gps_lines.append(
            tr('Additional camera and GPS metadata is available '
               'in Overview and All tags.')
        )

        self.sources_gps.setText(
            '\n'.join(gps_lines)
        )

        sidecars = record.sidecars or ()

        if sidecars:
            self.sources_sidecars.setText(
                '\n'.join(str(item) for item in sidecars)
                + '\n' + tr('Associated sidecars are not modified.')
            )
        else:
            self.sources_sidecars.setText(
                tr('No associated sidecars.')
            )

        by_source = {}

        for entry in record.entries:
            by_source.setdefault(
                str(entry.source), []
            ).append(entry)

        summaries = []

        for source in sorted(
            by_source, key=str.casefold
        ):
            entries = by_source[source]

            source_name = (
                tr('Image metadata')
                if source == record.path
                else tr('Sidecar: {name}').format(name=Path(source).name)
            )

            summaries.append(
                tr('{source}: {tags}').format(
                    source=source_name,
                    tags=trn('{count} tag', '{count} tags', len(entries)).format(count=len(entries)),
                )
            )

            groups = Counter(
                str(entry.group).split(':', 1)[0]
                for entry in entries
            )

            if groups:
                summaries.append(
                    tr('Groups: {groups}').format(
                        groups=', '.join(
                            group + ' (' + str(count) + ')'
                            for group, count in sorted(
                                groups.items(),
                                key=lambda item: item[0].casefold(),
                            )
                        )
                    )
                )

            languages = Counter(
                str(entry.language)
                for entry in entries
                if entry.language
            )

            if languages:
                summaries.append(
                    tr('Languages: {languages}').format(
                        languages=', '.join(
                            language + ' (' + str(count) + ')'
                            for language, count in sorted(
                                languages.items()
                            )
                        )
                    )
                )

            summaries.append('')

        self.sources_representations.setText(
            '\n'.join(summaries).strip()
            if summaries else
            tr('No metadata representations found.')
        )

    def open_image_health(self):
        """Inspect the selected images using the existing inspector."""
        from PySide6.QtCore import QProcess

        if self._closing:
            return

        paths = self._health_selection_paths()

        if not paths:
            return

        launcher = Path(__file__).with_name(
            "kim_extensions_dialog.py"
        )

        started, _ = QProcess.startDetached(
            sys.executable,
            [
                "-B", str(launcher),
                "--integrity", "--", *paths,
            ],
        )

        if not started:
            QMessageBox.warning(
                self,
                tr("Check image health"),
                tr("Could not start the Image Health inspector."),
            )

    def open_statistics(self):
        from PySide6.QtCore import QProcess

        if self._closing:
            return

        paths = self._health_selection_paths()
        if not paths:
            return

        launcher = Path(__file__).with_name("kim_metadata_launch.py")
        started, _ = QProcess.startDetached(
            sys.executable,
            ["-B", str(launcher), "statistics", "--", *paths],
        )

        if not started:
            QMessageBox.warning(
                self,
                tr("Image statistics"),
                tr("Could not open Image Statistics."),
            )

    def _health_selection_paths(self):
        return tuple(
            dict.fromkeys(
                str(path)
                for path in self._selected_image_paths()
                if Path(path).suffix.casefold()
                    not in (".pdf", ".xmp")
            )
        )

    def _update_health_button(self):
        if not hasattr(self, "image_health_button"):
            return

        paths = self._health_selection_paths()
        count = len(paths)

        self.image_health_button.setEnabled(
            bool(count) and not self._closing
        )
        if hasattr(self, "statistics_button"):
            self.statistics_button.setEnabled(
                bool(count) and not self._closing
            )

        if count == 1:
            self.image_health_button.setToolTip(
                tr("Check the selected image for integrity "
                   "and metadata problems")
            )

        elif count > 1:
            self.image_health_button.setToolTip(
                trn(
                    "Check {count:,} selected image for integrity and metadata problems",
                    "Check {count:,} selected images for integrity and metadata problems",
                    count,
                ).format(count=count)
            )

        else:
            self.image_health_button.setToolTip(
                tr("Select images to check their health")
            )

    def _current_path(self):
        row = self.image_list.currentRow() if hasattr(self, 'image_list') else -1
        return self.paths[row] if 0 <= row < len(self.paths) else None

    def _full_record(self, path):
        record = self.records.get(path)
        if record is not None:
            return record
        if self._active_full and self._active_full[1].path == path:
            stamp, record = self._active_full
            if _record_stamp(path, record.sidecars) == stamp:
                return record
            self._active_full = None
        record = self._comparison_records.get(path)
        if record is not None and _record_stamp(path, record.sidecars) == self._comparison_stamps.get(path):
            return record
        return self._metadata_errors.get(('full', path))

    def _overview_record(self, path):
        record = self.overview_records.get(path)
        if record is not None:
            return record
        if self._active_overview and self._active_overview[1].path == path:
            stamp, record = self._active_overview
            if _record_stamp(path, record.sidecars) == stamp:
                return record
            self._active_overview = None
        record = self._comparison_overviews.get(path)
        if record is not None and _record_stamp(path, record.sidecars) == self._comparison_overview_stamps.get(path):
            return record
        full = self._full_record(path)
        if full is not None:
            if full.error:
                return full
            record = self.overview_preferences.select_record(full)
            if not record.error:
                # The full graph is a conservative bound when this scope was
                # configured after extraction. Never weigh large values here.
                weight = self.records._items[path][2] if isinstance(self.records, InspectionCache) and path in self.records._items else getattr(self.overview_records, 'budget', 0) + 1
                if isinstance(self.overview_records, InspectionCache):
                    self.overview_records.store(path, record, _record_stamp(path, record.sidecars), weight)
                else:
                    self.overview_records[path] = record
                if path == self._current_path():
                    self._active_overview = (_record_stamp(path, record.sidecars), record)
                if path in self.comparison_slots:
                    self._comparison_overviews[path] = record
                    self._comparison_overview_stamps[path] = _record_stamp(path, record.sidecars)
            return record
        return self._metadata_errors.get(('overview', path))

    def _preview_for(self, path):
        value = self.previews.get(path)
        if value is not None:
            return value
        if self._active_preview and self._active_preview[0] == path:
            _path, stamp, value = self._active_preview
            if stamp == _file_stamp(path):
                return value
            self._active_preview = None
        if path in self._comparison_previews:
            stamp, value = self._comparison_previews[path]
            if stamp == _file_stamp(path):
                return value
            del self._comparison_previews[path]
        return None

    def _wanted_previews(self):
        if self.tabs.currentIndex() == 2:
            return tuple(dict.fromkeys(path for path in self.comparison_slots if path))
        return (self._current_path(),) if self._current_path() else ()

    def _preview_failure(self, path):
        failure = self._preview_failures.get(path)
        if failure is not None and failure[0] == _file_stamp(path):
            return failure[1]
        self._preview_failures.pop(path, None)
        return None

    def _ensure_preview(self):
        if self._closing:
            return
        wanted = self._wanted_previews()
        self._preview_failures = {path: failure for path, failure in self._preview_failures.items() if path in wanted}
        for path in wanted:
            if self._preview_for(path) is not None or self._preview_failure(path):
                continue
            if any(worker.path == path and not worker.isInterruptionRequested() for worker in self.preview_workers):
                continue
            if len(self.preview_workers) >= 2:
                return
            generation = self.preview_generation
            worker = PreviewWorker(path, self)
            self.preview_workers.add(worker)
            worker.completed.connect(lambda p, value, stamp, token=generation: self._preview_ready(token, p, value, stamp), Qt.QueuedConnection)
            worker.finished.connect(lambda job=worker: self._preview_finished(job), Qt.QueuedConnection)
            worker.start()

    def _preview_ready(self, generation, path, value, stamp):
        if self._closing or path not in self._wanted_previews():
            return
        if stamp != _file_stamp(path):
            return
        if value[0].isNull():
            # A single transient GIF decoder error must not become a
            # permanent failure for the current image.
            retry_key = (path, stamp)
            if (
                Path(path).suffix.casefold() == '.gif'
                and value[1] == 'No thumbnail decoder for this image'
                and retry_key not in self._gif_preview_retries
            ):
                self._gif_preview_retries.add(retry_key)
                # _preview_finished will start the one permitted retry.
                return

            self._preview_failures[path] = (stamp, value[1])
            if self.thumbnails.get(path) is None:
                self._thumbnail_seen[path] = ('failed', stamp)
        else:
            self.previews.store(path, value, stamp, value[0].sizeInBytes())
            self._store_thumbnail(path, value[0], stamp)
            self._active_preview = (path, stamp, value)
            if path in self.comparison_slots:
                self._comparison_previews[path] = (stamp, value)
            self.image_list.item(self._path_rows[path]).setIcon(QIcon(QPixmap.fromImage(value[0]).scaled(
                QSize(48, 36), Qt.KeepAspectRatio, Qt.SmoothTransformation)))
            self._icon_paths.add(path)
            for old_path in tuple(self._icon_paths):
                if old_path != path and old_path not in self.previews and old_path not in self.thumbnails:
                    self.image_list.item(self._path_rows[old_path]).setIcon(QIcon())
                    self._icon_paths.remove(old_path)
        if self.tabs.currentIndex() == 2:
            self._update_slot_headers()
        else:
            self.update_current()
        self._pump_thumbnails()

    def _preview_finished(self, worker):
        self.preview_workers.discard(worker)
        worker.deleteLater()
        if self._closing:
            self._finish_close()
        else:
            self._ensure_preview()
            self._pump_thumbnails()

    def _start_metadata_prefetch(self):
        """Begin low-priority metadata work after an idle interval."""
        if self._closing or self.tabs.currentIndex() != 0:
            return
        self._metadata_prefetch_ready = True
        self._pump_metadata()

    def _nearby_metadata_path(self):
        """Choose the next uninspected image, nearest first."""
        if self.tabs.currentIndex() != 0 or not self.paths:
            return None

        row = self.image_list.currentRow()
        if not 0 <= row < len(self.paths):
            return None

        key = (id(self.paths), len(self.paths), row)

        if getattr(self, "_metadata_traversal_key", None) != key:
            self._metadata_traversal_key = key

            def candidates():
                for distance in range(1, len(self.paths)):
                    for index in (row + distance, row - distance):
                        if 0 <= index < len(self.paths):
                            yield self.paths[index]

            self._metadata_traversal = candidates()

        for path in self._metadata_traversal:
            if path in self._metadata_scan_completed:
                continue

            if path in self._metadata_prefetch_attempted:
                continue

            record = self._overview_record(path)
            if record is not None:
                self._metadata_scan_completed.add(path)
                continue

            return path

        return None

    def _activity_neighbors(self):
        row = self.image_list.currentRow()
        if row < 0 or row >= len(self.paths):
            return ()
        return tuple(
            self.paths[index]
            for offset in (1, 2, -1)
            for index in (row + offset,)
            if 0 <= index < len(self.paths)
        )

    def _metadata_item_status(self, path):
        worker = self.worker
        if (
            worker is not None
            and path in worker.paths
            and not worker.isInterruptionRequested()
        ):
            return "Inspecting"
        err = self._metadata_errors.get(('overview', path)) or self._metadata_errors.get(('full', path))
        if err is not None:
            return "Failed"
        record = self._overview_record(path)
        if record is not None:
            return "Failed" if record.error else "Inspected"
        if path in self._metadata_scan_completed:
            return "Inspected"
        return "Pending"

    def _metadata_item_tooltip(self, path):
        status = self._metadata_item_status(path)
        detail = {
            "Inspecting": tr("Reading metadata"),
            "Failed": tr("Metadata unavailable"),
            "Inspected": (
                tr("Metadata cached")
                if self._overview_record(path) is not None
                else tr("Previously inspected; not cached")
            ),
            "Pending": tr("Metadata not loaded"),
        }[status]
        return f"{path}\n{detail}"

    def _update_inventory_row(self, path):
        row = self._path_rows.get(path) if path else None
        if row is None:
            return
        item = self.image_list.item(row)
        if item is None:
            return
        status = self._metadata_item_status(path)
        if item.data(METADATA_STATUS_ROLE) != status:
            item.setData(METADATA_STATUS_ROLE, status)
        item.setToolTip(self._metadata_item_tooltip(path))

    def _metadata_item_hovered(self, item):
        path = item.data(Qt.UserRole)
        if path in self._path_rows:
            self._update_inventory_row(path)

    def _hide_metadata_activity(self):
        self.metadata_activity.hide()
        self.metadata_progress.hide()

    def _update_metadata_activity(self):
        """Display actual progress for the complete image list."""
        if self._closing:
            return

        worker = self.worker
        active = (
            worker is not None
            and not worker.isInterruptionRequested()
        )

        neighbors = self._activity_neighbors()
        paths = (
            self._current_path(),
            *neighbors,
            *(worker.paths if worker else ()),
        )

        for path in dict.fromkeys(paths):
            self._update_inventory_row(path)

        if self.tabs.currentIndex() != 0:
            self._activity_hide_timer.stop()
            self._hide_metadata_activity()
            return

        total = len(self.paths)
        completed = len(self._metadata_scan_completed)

        running = active
        waiting = (
            self._metadata_prefetch_timer.isActive()
        )

        finished = (
            total > 0
            and completed >= total
            and self._metadata_prefetch_ready
            and not running
        )

        if finished:
            if (
                self._metadata_scan_finished_announced
                and not self.metadata_activity.isVisible()
            ):
                return

            message = (
                tr("Metadata inspected: {completed} of {total}").format(
                    completed=completed, total=total
                )
            )

        elif running or waiting or (
            self._metadata_prefetch_ready
            and completed < total
        ):
            message = (
                tr("Inspecting metadata: {completed} of {total}").format(
                    completed=completed, total=total
                )
            )

        else:
            self._activity_hide_timer.stop()
            self._hide_metadata_activity()
            return

        self.metadata_activity.setText(message)

        if running and worker.paths:
            kind = (
                tr("Background")
                if getattr(worker, "_kim_prefetch", False)
                else tr("Selected image")
            )
            self.metadata_activity.setToolTip(
                tr("{kind}: {name}").format(kind=kind, name=Path(worker.paths[0]).name)
            )
        else:
            self.metadata_activity.setToolTip("")

        self.metadata_activity.show()

        self.metadata_progress.setRange(
            0, max(1, total)
        )
        self.metadata_progress.setValue(completed)
        self.metadata_progress.show()

        if finished:
            if not self._metadata_scan_finished_announced:
                self._metadata_scan_finished_announced = True
                self._activity_hide_timer.start(2500)
        else:
            self._activity_hide_timer.stop()

    def _desired_metadata(self):
        path = self._current_path()
        if self._closing or not path:
            return None
        if self.tabs.currentIndex() == 2:
            if self._comparison_cancelled:
                return None
            for candidate in self.pending_comparison_paths or ():
                if self._comparison_record(candidate) is None:
                    return ('full' if self.compare_scope.currentIndex() == 1 else 'overview', candidate)
            return None
        if self.tabs.currentIndex() in (1, 3) and self._all_requested_path == path and self._full_record(path) is None:
            return ('full', path)
        selected_record = self._overview_record(path)

        if selected_record is None:
            if path in self._metadata_scan_completed:
                self._metadata_scan_completed.discard(path)
                self._metadata_scan_finished_announced = False
            self._metadata_prefetch_attempted.discard(path)
            return ('overview', path)

        self._metadata_scan_completed.add(path)

        if (
            self.tabs.currentIndex() == 0
            and self._metadata_prefetch_ready
        ):
            candidate = self._nearby_metadata_path()
            if candidate is not None:
                return ('prefetch', candidate)

        return None

    def _pump_metadata(self):
        if self.worker is not None or self._closing:
            if not self._closing:
                self._update_metadata_activity()
            return
        desired = self._desired_metadata()
        if desired is None:
            if (
                self.tabs.currentIndex() == 0
                and not self._metadata_prefetch_ready
                and not self._metadata_prefetch_timer.isActive()
                and len(self._metadata_scan_completed) < len(self.paths)
            ):
                current = self._current_path()
                selected = (
                    self._overview_record(current)
                    if current else None
                )
                if selected is not None and not selected.error:
                    self._metadata_prefetch_timer.start()

            self._comparison_ready()
            self._update_metadata_activity()
            return

        mode, path = desired
        fields = self.overview_preferences.selectors if mode in ('overview', 'prefetch') else None
        self.worker_generation += 1
        generation = self.worker_generation
        paths = [path]
        if mode == 'prefetch':
            self._metadata_prefetch_attempted.add(path)

            while len(paths) < 8:
                candidate = self._nearby_metadata_path()
                if candidate is None:
                    break
                self._metadata_prefetch_attempted.add(candidate)
                paths.append(candidate)

        worker = MetadataWorker(paths, self, fields=fields)
        worker._kim_prefetch = mode == 'prefetch'
        worker._kim_parallel_prefetch = (
            worker._kim_prefetch and len(paths) > 1
        )

        if fields is None:
            worker.derived_fields = self.overview_preferences.selectors
        self.worker = worker
        worker.completed.connect(lambda records, previews, error: self.receive_results(
            records, previews, error, generation, fields=fields,
            stamps=worker.stamps, weights=worker.weights,
            derived=worker.derived_records if worker.derived_fields == self.overview_preferences.selectors else {},
            derived_weights=worker.derived_weights), Qt.QueuedConnection)
        worker.finished.connect(lambda: self.worker_finished(worker, generation), Qt.QueuedConnection)
        if worker._kim_prefetch:
            worker.start(QThread.LowPriority)
        else:
            worker.start()
        self._update_metadata_activity()

    def _cancel_metadata(self):
        self._metadata_traversal_key = None
        if self.worker is not None:
            self.worker.requestInterruption()
            self.worker_generation += 1

    def receive_results(self, records, previews, _error, generation=None, *, fields=None, stamps=None, weights=None,
                        derived=None, derived_weights=None):
        if self._closing or (generation is not None and generation != self.worker_generation):
            return
        mode = 'full' if fields is None else 'overview'
        cache = self.records if fields is None else self.overview_records
        for path, record in records.items():
            stamp = (
                stamps[path]
                if stamps is not None and path in stamps
                else _record_stamp(path, record.sidecars)
            )
            if stamps is not None and not record.error and stamp != _record_stamp(path, record.sidecars):
                continue
            if path in self._path_rows:
                self._metadata_scan_completed.add(path)
            if record.error:
                self._metadata_errors[(mode, path)] = record
            else:
                self._metadata_errors.pop((mode, path), None)
                if isinstance(cache, InspectionCache):
                    weight = weights[path] if weights is not None else _record_bytes(record)
                    cache.store(path, record, stamp, weight)
                else:
                    cache[path] = record
                if fields is not None and path == self._current_path():
                    self._active_overview = (stamp, record)
                if fields is not None and path in self.comparison_slots:
                    self._comparison_overviews[path] = record
                    self._comparison_overview_stamps[path] = stamp
                if derived and path in derived:
                    subset = derived[path]
                    self.overview_records.store(path, subset, stamp, derived_weights[path])
                    if path == self._current_path():
                        self._active_overview = (stamp, subset)
                    if path in self.comparison_slots:
                        self._comparison_overviews[path] = subset
                        self._comparison_overview_stamps[path] = stamp
            if fields is None:
                if path == self._current_path() and self._all_requested_path == path:
                    self._active_full = (stamp, record)
                if self.pending_comparison_paths and path in self.pending_comparison_paths:
                    self._comparison_records[path] = record
                    self._comparison_stamps[path] = stamp
            self._update_inventory_row(path)
        if (
            not getattr(self.worker, "_kim_prefetch", False)
            or self._current_path() in records
            or any(path in self.comparison_slots for path in records)
        ):
            self.update_current()
        self._update_metadata_activity()
        self._comparison_ready()

    def worker_finished(self, worker=None, generation=None):
        worker = worker or self.worker
        if worker is not self.worker:
            return

        if getattr(worker, "_kim_prefetch", False):
            for path in worker.paths:
                if path not in self._metadata_scan_completed:
                    self._metadata_prefetch_attempted.discard(path)
                    self._metadata_traversal_key = None

        self.worker = None
        worker.deleteLater()
        if self._closing:
            self._finish_close()
        else:
            self._pump_metadata()

    def _request_all_tags(self):
        self._all_requested_path = self._current_path()
        self._clear_metadata_errors((self._all_requested_path,))
        if self.worker is not None and (self.worker.fields is not None or self.worker.paths != [self._all_requested_path]):
            self._cancel_metadata()
        self._update_all_tags()
        self._pump_metadata()

    def cancel_all_tags(self):
        self._all_requested_path = None
        if self.worker is not None and self.worker.fields is None:
            self._cancel_metadata()
        self.all_tags_status.setText(tr('Complete metadata loading canceled.'))
        self.all_tags_progress.hide()
        self.all_tags_cancel.hide()
        self.all_tags_retry.show()

    def _update_all_tags(self):
        if self.tabs.currentIndex() != 1:
            return
        path = self._current_path()
        record = self._full_record(path)
        if record is not None:
            if self._preview_for(path) is None and not self._preview_error:
                self.all_tags_status.setText(tr('Loading preview…'))
                self.all_tags_progress.hide()
                self.all_tags_cancel.hide()
                return
            self.all_tags_progress.hide()
            self.all_tags_cancel.hide()
            self.all_tags_retry.setVisible(bool(record.error))
            self.all_tags_status.setText(
                record.error or trn('{count} metadata entry', '{count} metadata entries', len(record.entries)).format(
                    count=len(record.entries)
                )
            )
            if record is not self._tag_record:
                self._tag_record = record
                self._tag_rows = None
                self._populate_tags(record)
            return
        if self._tag_record is not None:
            self._tag_record = None
            self.model.set_record(None)
            self.grouped_model.set_record(None)
        if self._all_requested_path == path:
            self.all_tags_status.setText(tr('Loading all metadata…'))
            self.all_tags_progress.show()
            self.all_tags_cancel.show()
            self.all_tags_retry.hide()

    def select_image(self, _row):
        self.update_current()

    def update_current(self):
        path = self._current_path()

        self._update_health_button()

        if path is None or self._closing:
            self.metadata_diagnostics_button.setEnabled(False)
            self.metadata_diagnostics = ()
            return
        row = self.image_list.currentRow()
        stamp = _file_stamp(path)
        if path != self._selection_path or stamp != self._selection_stamp:
            self._metadata_prefetch_timer.stop()
            self._metadata_prefetch_ready = False
            self._selection_path = path
            self._selection_stamp = stamp
            self.preview_generation += 1
            self._preview_error = None
            self._active_preview = None
            self._gif_preview_retries.clear()
            self._active_overview = None
            if self.tabs.currentIndex() != 2:
                for worker in self.preview_workers:
                    worker.requestInterruption()
                self._cancel_metadata()
            self._metadata_errors.clear()
            self._active_full = None
            self._tag_record = None
            self._tag_rows = None
            self.model.set_record(None)
            self.grouped_model.set_record(None)
            self._cancel_tag_filter()
            self._all_requested_path = path if self.tabs.currentIndex() in (1, 3) else None
        self.filename.set_full_text(Path(path).name)
        self.filename.setToolTip(path)
        self.directory_label.set_full_text(str(Path(path).parent))
        self.previous_button.setEnabled(row > 0)
        self.next_button.setEnabled(row + 1 < len(self.paths))
        self.position_label.setText(tr('{current} of {total}').format(current=row + 1, total=len(self.paths)))
        preview = self._preview_for(path)
        failure = self._preview_failure(path)
        self._preview_error = (path, failure) if failure else None
        if preview is not None:
            self.preview.set_image(preview[0])
            self.preview.setToolTip('')
            trace_milestone("gui.first_preview_ready")
        elif self._preview_error:
            thumbnail = self.thumbnails.get(path)
            if thumbnail is not None:
                self.preview.set_image(thumbnail[0])
                self.preview.setToolTip(
                    tr('Full preview unavailable: {error}').format(error=self._preview_error[1])
                )
            else:
                self.preview.set_image(QImage())
                self.preview.setText(self._preview_error[1])
                self.preview.setToolTip('')
        else:
            self.preview.set_image(QImage())
            self.preview.setText(tr('Loading preview…'))
            self.preview.setToolTip('')
            thumbnail = self.thumbnails.get(path)
            if thumbnail is not None:
                self.preview.set_image(thumbnail[0])
        record = self._overview_record(path) if preview is not None or self._preview_error else None
        fmt = next(
            (
                entry.value
                for entry in (record.entries if record else [])
                if entry.name.casefold() == 'filetype'
            ),
            None,
        )
        if not fmt:
            # Filename hint only, never treated as verified metadata.
            extension = Path(path).suffix.lstrip('.').upper()
            extension = {
                'JPG': 'JPEG',
                'TIF': 'TIFF',
            }.get(extension, extension)
            fmt = (
                tr('{ext} (unverified)').format(ext=extension)
                if extension else tr('Reading format…')
            )
        self.format_label.setText(str(fmt))
        self.update_metadata_diagnostics(record)
        if record is not None:
            self._update_status_summary(record)
        else:
            self.status_summary.setText(tr('Loading metadata…'))
        if getattr(self, '_displayed_overview', None) != (path, id(record)):
            if record is None:
                self._displayed_overview = (path, id(None))
                self._pending_overview = None
                self.update_overview(None)
            elif self.tabs.currentIndex() == 0:
                self.overview_scroll.hide()
                self.overview_loading.setText(tr('Loading metadata…'))
                self.overview_loading.show()
                self.overview_retry.hide()
                self._pending_overview = (path, record, _record_stamp(path, record.sidecars),
                                          self.overview_preferences.selectors)
                self.preview.update()
        self._update_all_tags()
        if self.tabs.currentIndex() == 3:
            self._update_sources_targets()
        self._ensure_preview()
        self._pump_metadata()

    def _preview_painted(self):
        pending = self._pending_overview
        if pending is not None:
            self._pending_overview = None
            QTimer.singleShot(0, lambda: self._show_pending_overview(pending))

    def _show_pending_overview(self, pending):
        path, record, stamp, selectors = pending
        if self._closing or self.tabs.currentIndex() != 0 or path != self._current_path():
            return
        if selectors != self.overview_preferences.selectors:
            return
        if stamp != _record_stamp(path, record.sidecars):
            self.update_current()
            return
        self._displayed_overview = (path, id(record))
        self.update_overview(record)


    def _populate_grouped_tree(self, record):
        self.grouped_model.set_record(record, self._tag_rows)
        for row, (family, _indices) in enumerate(self.grouped_model.families):
            self.grouped_tree.setExpanded(self.grouped_model.index(row, 0), self.group_expanded.get(family, True))

    def _group_expanded(self, index):
        family = index.data(Qt.UserRole + 1)
        if family in self.group_expanded:
            self.group_expanded[family] = True
            self.settings.setValue(f'tags/expanded/{family}', True)

    def _group_collapsed(self, index):
        family = index.data(Qt.UserRole + 1)
        if family in self.group_expanded:
            self.group_expanded[family] = False
            self.settings.setValue(f'tags/expanded/{family}', False)

    def _tag_scroll_changed(self, value):
        scroll = self.grouped_tree.verticalScrollBar()
        if value >= scroll.maximum() > 0 and not self._tag_fetch_pending:
            self._tag_fetch_pending = True
            QTimer.singleShot(0, self._fetch_tag_rows)

    def _fetch_tag_rows(self):
        self._tag_fetch_pending = False
        if self._closing or self.tabs.currentIndex() != 1 or self.tag_view_mode.currentIndex() != 0:
            return
        scroll = self.grouped_tree.verticalScrollBar()
        if scroll.value() < scroll.maximum():
            return
        # Keep expanded non-root groups growing in bounded batches as the
        # user scrolls; expansion alone does not fetch every subsequent batch.
        for row in range(self.grouped_model.rowCount()):
            parent = self.grouped_model.index(row, 0)
            if self.grouped_tree.isExpanded(parent) and self.grouped_model.canFetchMore(parent):
                self.grouped_model.fetchMore(parent)

    def _cancel_tag_filter(self):
        self._tag_filter_pending = False
        if self._tag_filter_worker:
            self._tag_filter_worker.requestInterruption()

    def _filter_tags(self, _text):
        self._tag_filter_pending = True
        if self._tag_filter_worker is not None:
            self._tag_filter_worker.requestInterruption()
        else:
            self._start_tag_filter()

    def _sort_tags(self, column):
        self._tag_sort_descending = not self._tag_sort_descending if column == self._tag_sort_column else False
        self._tag_sort_column = column
        self.table.horizontalHeader().setSortIndicatorShown(True)
        self.table.horizontalHeader().setSortIndicator(column, Qt.DescendingOrder if self._tag_sort_descending else Qt.AscendingOrder)
        self._filter_tags(self.search.text())

    def _start_tag_filter(self):
        if self._closing or self._tag_record is None or self.tabs.currentIndex() != 1:
            return
        self._tag_filter_pending = False
        worker = TagFilterWorker(self._tag_record, self.search.text(), self._tag_sort_column,
                                 self._tag_sort_descending, self)
        self._tag_filter_worker = worker
        worker.completed.connect(lambda record, rows: self._tag_filter_ready(worker, record, rows), Qt.QueuedConnection)
        worker.finished.connect(lambda: self._tag_filter_finished(worker), Qt.QueuedConnection)
        worker.start()

    def _tag_filter_ready(self, worker, record, rows):
        if (not self._closing and not worker.isInterruptionRequested() and
                self._tag_record is record and self.tabs.currentIndex() == 1):
            self._tag_rows = rows
            self._render_tag_model()
            self.all_tags_status.setText(
                trn('{shown} of {total} metadata entry', '{shown} of {total} metadata entries', len(record.entries)).format(
                    shown=len(rows), total=len(record.entries)
                )
            )

    def _tag_filter_finished(self, worker):
        self._tag_filter_worker = None
        worker.deleteLater()
        if self._closing:
            self._finish_close()
        elif self._tag_filter_pending:
            self._start_tag_filter()

    def _render_tag_model(self):
        self._show_entry(None)
        if self.tag_view_mode.currentIndex() == 0:
            self.model.set_record(None)
            self._populate_grouped_tree(self._tag_record)
        else:
            self.grouped_model.set_record(None)
            self.model.set_record(self._tag_record, self._tag_rows)

    def _set_tag_view_mode(self, _mode):
        self.tags_stack.setCurrentIndex(0 if self.tag_view_mode.currentIndex() == 0 else 1)
        self._render_tag_model()


    def _conflicting_field_count(self, record):
        if not record:
            return 0
        fields = DESCRIPTION_FIELDS + RIGHTS_FIELDS
        count = 0
        for label, aliases in fields:
            entries = self._entries(record, aliases)
            groups = self._overview_groups(entries, record, title=label in {"Title", "Caption / Description"})
            by_language = {}
            for language, shown, _sources in groups:
                by_language.setdefault(language, set()).add(shown)
            count += int(any(len(values) > 1 for values in by_language.values()))
        return count

    def update_metadata_diagnostics(self, record):
        diagnostics = []

        if record is not None:
            if record.error:
                diagnostics.append(
                    ("Error", str(record.error))
                )

            diagnostics.extend(
                ("Warning", str(message))
                for message in record.warnings
            )

        self.metadata_diagnostics = tuple(diagnostics)

        button = self.metadata_diagnostics_button

        button.setEnabled(bool(diagnostics))

        button.setToolTip(
            trn(
                "View {count:,} metadata diagnostic for the current image",
                "View {count:,} metadata diagnostics for the current image",
                len(diagnostics),
            ).format(count=len(diagnostics))
            if diagnostics else
            tr("No metadata diagnostics for the current image")
        )

    def show_metadata_diagnostics(self):
        """Present original diagnostics without obscuring the Browser."""
        if not self.metadata_diagnostics:
            return

        dialog = QDialog(self)
        dialog.setWindowTitle(
            tr("KIMng - Technical details")
        )

        layout = QVBoxLayout(dialog)

        path = self._current_path()

        heading = QLabel(
            Path(path).name if path else tr("Metadata diagnostics")
        )

        heading.setTextFormat(Qt.PlainText)
        heading.setWordWrap(True)
        heading.setStyleSheet("font-weight: 600")

        if path:
            heading.setToolTip(str(path))

        layout.addWidget(heading)

        explanation = QLabel(
            tr("Metadata reader diagnostics do not necessarily "
               "indicate damaged image data. Use Check image health "
               "for a broader inspection.")
        )
        explanation.setWordWrap(True)

        layout.addWidget(explanation)

        severity_labels = {
            "Error": tr("Error"),
            "Warning": tr("Warning"),
        }
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText(
            (chr(10) * 2).join(
                tr("{severity}: {message}").format(
                    severity=severity_labels.get(severity, severity),
                    message=message,
                )
                for severity, message
                in self.metadata_diagnostics
            )
        )

        layout.addWidget(details, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Close
        )
        style_button_box(buttons)

        copy = buttons.addButton(
            tr("Copy diagnostics"),
            QDialogButtonBox.ActionRole,
        )
        copy.setIcon(
            QIcon.fromTheme("edit-copy")
        )
        copy.clicked.connect(
            lambda: QApplication.clipboard().setText(
                details.toPlainText()
            )
        )

        buttons.rejected.connect(dialog.reject)

        layout.addWidget(buttons)

        from kim_review_ui import remember_dialog_size

        remember_dialog_size(
            dialog, "MetadataDiagnostics", QSize(720, 420)
        )

        dialog.exec()

    def _update_status_summary(self, record):
        if not record:
            self.status_summary.setText(tr("Metadata is not available"))
            return
        parts = [
            trn(
                "{count} loaded Overview entry",
                "{count} loaded Overview entries",
                len(record.entries),
            ).format(count=len(record.entries))
        ]
        conflicts = self._conflicting_field_count(record)
        if conflicts:
            parts.append(
                trn(
                    "{count} conflict in Overview",
                    "{count} conflicts in Overview",
                    conflicts,
                ).format(count=conflicts)
            )
        if record.sidecars:
            parts.append(tr("XMP sidecar present"))
        if record.error:
            parts.append(tr("Metadata read error"))
        self.status_summary.setText(" · ".join(parts))

    def _populate_tags(self, record):
        self._tag_record = record
        self._render_tag_model()
        if self.search.text() or self._tag_sort_column is not None:
            self._filter_tags(self.search.text())


    def _overview_groups(self, entries, record, title=False):
        has_default = title and any(entry.language == "x-default" for entry in entries)
        grouped = {}
        for entry in entries:
            language = entry.language or ""
            if title and has_default and not language:
                language = "x-default"
            shown = _overview_value(entry.value)
            key = (language, shown)
            sources = grouped.setdefault(key, set())
            sources.update(source for source in _entry_sources(entry, record) if source != "Metadata")
        return [(language, shown, sources) for (language, shown), sources in grouped.items()]





    def _add_conflict_indicator(self):
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(5)
        icon = QLabel()
        icon.setPixmap(self.style().standardIcon(QStyle.SP_MessageBoxWarning).pixmap(16, 16))
        icon.setToolTip(tr("Different values are present in multiple metadata representations"))
        row_layout.addWidget(icon)
        row_layout.addWidget(self._subdued_label(tr("Conflicting values")))
        row_layout.addStretch(1)
        self.section_layout.addWidget(row)




    def _add_rights_field(self, label, entries, record):
        self._add_description_field(label, entries, record)


    def _add_camera_section(self, record):
        available = [(label, self._camera_values(label, aliases, record))
                     for label, aliases in CAMERA_FIELDS]
        show_all = self.show_empty.isChecked()
        visible = [(label, values) for label, values in available if values or show_all]
        if not visible:
            self.section_layout.addWidget(self._subdued_label(tr("No camera or capture details are present.")))
            return
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(14)
        for index, (label, values) in enumerate(visible):
            item = QWidget()
            item_layout = QVBoxLayout(item)
            item_layout.setContentsMargins(0, 0, 0, 0)
            item_layout.setSpacing(2)
            item_layout.addWidget(self._subdued_label(_camera_field_label(label)))
            if values:
                for value in values:
                    item_layout.addWidget(self._content_label(value))
            else:
                item_layout.addWidget(self._subdued_label(tr("Not present")))
            grid.addWidget(item, index // 3, index % 3, Qt.AlignTop)
        for column in range(3):
            grid.setColumnStretch(column, 1)
        self.section_layout.addWidget(grid_host)


    def update_overview(self, record=CURRENT_RECORD):
        if record is CURRENT_RECORD:
            row = self.image_list.currentRow()
            record = (self._overview_record(self.paths[row]) if 0 <= row < len(self.paths) and
                      (self._preview_for(self.paths[row]) is not None or self._preview_error) else None)
        self.render_overview(record)

    def configure_overview_fields(self):
        dialog = OverviewFieldsDialog(self.overview_preferences, self)
        if dialog.exec() == QDialog.Accepted:
            self.overview_configuration_changed()

    def _clear_metadata_errors(self, paths):
        for path in paths:
            removed = False
            for mode in ('overview', 'full'):
                removed = self._metadata_errors.pop((mode, path), None) is not None or removed
            for mapping, stamps in ((self._comparison_records, self._comparison_stamps),
                                    (self._comparison_overviews, self._comparison_overview_stamps)):
                record = mapping.get(path)
                if record is not None and record.error:
                    mapping.pop(path, None)
                    stamps.pop(path, None)
                    removed = True
            for attribute in ('_active_overview', '_active_full'):
                active = getattr(self, attribute)
                if active and active[1].path == path and active[1].error:
                    setattr(self, attribute, None)
                    removed = True
            if removed:
                self._comparison_data_key = None
                self.comparison_data = None
                self._comparison_cache.clear()

    def retry_overview(self):
        self._clear_metadata_errors((self._current_path(),))
        self._displayed_overview = None
        self._cancel_metadata()
        self.update_current()

    def show_metadata_details(self, entries, field_name=None):
        MetadataDetailsDialog(entries, self, field_name).exec()

    def overview_configuration_changed(self):
        self._metadata_prefetch_timer.stop()
        self._metadata_prefetch_ready = False
        self._metadata_prefetch_attempted.clear()
        self._metadata_scan_completed.clear()
        self._metadata_traversal_key = None
        self._metadata_scan_finished_announced = False
        for path in self.paths:
            self._metadata_errors.pop(('overview', path), None)
        self.overview_records.clear()
        self._active_overview = None
        self._comparison_overviews.clear()
        self._comparison_overview_stamps.clear()
        self._comparison_cache.clear()
        self._comparison_data_key = None
        self._displayed_overview = None
        if self.worker is not None and self.worker.fields is not None:
            self._cancel_metadata()
        self.update_current()

    def toggle_overview_entry(self, entry=None):
        entry = entry if isinstance(entry, MetadataEntry) else self.selected_entry
        if entry is None or self._tag_record is None:
            return
        try:
            self.overview_preferences.toggle_entry(entry, self._tag_record)

            if self.overview_preferences.displaying_profile:
                previous = self.display_profile.blockSignals(True)
                self.display_profile.setCurrentIndex(0)
                self.display_profile.blockSignals(previous)
                self._apply_display_profile()

            self.overview_configuration_changed()
            self._update_pin_button()
            self.table.viewport().update()
            self.grouped_tree.viewport().update()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr('Cannot change overview fields'), str(exc))

    def _update_pin_button(self):
        entry = self.selected_entry
        self.pin_button.setEnabled(entry is not None)
        pinned = entry is not None and self.overview_preferences.is_pinned(entry, self._tag_record)
        self.pin_button.setText(tr('Remove from overview') if pinned else tr('Show in overview'))

    def show_entry_value(self, current, _previous):
        self._show_entry(current.data(Qt.UserRole) if current.isValid() else None)

    def show_grouped_entry(self, current, _previous):
        self._show_entry(current.data(Qt.UserRole) if current.isValid() else None)

    def _show_entry(self, entry):
        had_entry = isinstance(self.selected_entry, MetadataEntry)
        if not isinstance(entry, MetadataEntry):
            self.selected_entry = None
            self._update_pin_button()
            self.entry_identity.clear()
            self.value_detail.clear()
            self.entry_identity.hide()
            self.value_detail.hide()
            self.details_placeholder.show()
            self.tag_details.setMinimumHeight(22)
            self.copy_button.setEnabled(False)
            details_size = 28
            self.tags_splitter.setSizes([max(1, self.tags_splitter.height() - details_size), details_size])
            return
        self.selected_entry = entry
        self._update_pin_button()
        family = _metadata_family(entry)
        namespace = next((group for group in entry.groups or ()
                          if str(group).casefold().startswith("xmp-")), None)
        details = [
            tr("Family: {family}").format(family=_family_display_name(family)),
            tr("ExifTool group: {group}").format(group=entry.group),
        ]
        if namespace:
            details[0] += tr(" · Namespace: {namespace}").format(namespace=namespace)
        if entry.tag_id is not None:
            details.append(tr("Tag ID: {tag_id}").format(tag_id=entry.tag_id))
        if entry.language:
            details.append(tr("Language: {language}").format(language=entry.language))
        details.append(tr("Qualified tag: {name}").format(name=entry.qualified_name))
        details.append(tr("Source: {source}").format(source=entry.source))
        identity_lines = [details[0]]
        technical = " · ".join(details[1:-2])
        if technical:
            identity_lines.append(technical)
        identity_lines.extend(details[-2:])
        self.entry_identity.setText("\n".join(identity_lines))
        self.entry_identity.show()
        self.value_detail.show()
        self.details_placeholder.hide()
        self.tag_details.setMinimumHeight(124)
        self.value_detail.setPlainText(_entry_display(entry))
        self.copy_button.setEnabled(True)
        if not had_entry:
            details_size = min(190, max(145, int(self.tags_splitter.height() * 0.28)))
            self.tags_splitter.setSizes([max(1, self.tags_splitter.height() - details_size), details_size])

    def copy_value(self):
        if isinstance(self.selected_entry, MetadataEntry):
            QApplication.clipboard().setText(raw_metadata_value(self.selected_entry.value))

    def _finish_close(self):
        if getattr(self, '_gps_dialog', None) is None and self.worker is None and not self.preview_workers and self._tag_filter_worker is None and self._comparison_worker is None and not self.thumbnail_workers:
            self.close()

    def closeEvent(self, event):
        self._closing = True
        if getattr(self, '_gps_dialog', None) is not None:
            self._gps_dialog.reject()
        self._activity_hide_timer.stop()
        self._metadata_prefetch_timer.stop()
        for worker in tuple(self.thumbnail_workers):
            worker.requestInterruption()
        self._cancel_tag_filter()
        if self._comparison_worker is not None:
            self._comparison_worker.requestInterruption()
        for worker in self.preview_workers:
            worker.requestInterruption()
        if self.worker is not None:
            self.worker.requestInterruption()
        if getattr(self, '_gps_dialog', None) is not None or self.worker is not None or self.preview_workers or self._tag_filter_worker is not None or self._comparison_worker is not None or self.thumbnail_workers:
            self.close_after_worker = True
            event.ignore()
            return
        self.settings.setValue('geometry', self.saveGeometry())
        self.settings.setValue('splitterV4', self.splitter.sizes())
        for section, expanded in self.section_expanded.items():
            self.settings.setValue(f'overview/expanded/{section}', expanded)
        super().closeEvent(event)


    def _limit_metadata_sidebar(self, *_):
        if not hasattr(self, "splitter"):
            return

        if not hasattr(self, "left_panel"):
            return

        splitter = self.splitter

        if splitter.count() != 2:
            return

        available = (
            splitter.contentsRect().width()
            - splitter.handleWidth()
        )

        if available <= 0:
            return

        minimum = min(220, max(1, available // 5))

        maximum = max(
            minimum,
            min(available // 2, available - 480),
        )

        self.left_panel.setMinimumWidth(0)
        self.left_panel.setMaximumWidth(maximum)
        self.left_panel.setMinimumWidth(minimum)

        if not getattr(self, "_preview_sidebar_initialized", False):
            if not self.isVisible():
                return

            self._preview_sidebar_initialized = True

            target = max(
                minimum,
                min(maximum, round(available * 0.30)),
            )

            splitter.setSizes([
                target,
                available - target,
            ])

    def _initialize_metadata_sidebar(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QSizePolicy

        self.left_panel.setMinimumWidth(0)

        self.left_panel.setSizePolicy(
            QSizePolicy.Ignored,
            QSizePolicy.Expanding,
        )

        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)

        self.splitter.splitterMoved.connect(
            self._limit_metadata_sidebar
        )

        QTimer.singleShot(
            0, self._limit_metadata_sidebar
        )


    def resizeEvent(self, event):
        super().resizeEvent(event)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(
            0, self._limit_metadata_sidebar
        )


def main(argv=None):
    from kim_selection import expand_selection_arguments

    argv = expand_selection_arguments(sys.argv[1:] if argv is None else argv)
    start_compare = False
    paths = []
    after_separator = False
    for arg in argv:
        if not after_separator and arg == "--":
            after_separator = True
            continue
        if not after_separator and arg == "--compare":
            start_compare = True
            continue
        paths.append(arg)

    if start_compare:
        from kim_selection import qualify_arguments
        try:
            qualified = qualify_arguments(
                "metadata-compare", ["--", *paths]
            )
        except (OSError, ValueError):
            raise

        if qualified is None:
            return 0

        paths = qualified[1:]
        if len(paths) != 2:
            raise ValueError(
                tr("Select exactly two images to compare their metadata.")
            )

    shutdown_requested = False

    def request_shutdown(_signum, _frame):
        nonlocal shutdown_requested
        shutdown_requested = True

    # Keep SIGINT out of Qt virtual methods: Python's default handler raises
    # KeyboardInterrupt at whichever Python callback is active when Ctrl+C
    # arrives, including closeEvent. The Qt timer performs shutdown on the UI
    # thread and allows the worker's normal cancellation path to finish.
    signal.signal(signal.SIGINT, request_shutdown)
    app = QApplication(sys.argv[:1])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)
    app.setApplicationName("KIMng Metadata Browser")
    app.setOrganizationName("KIMng")
    window = MetadataBrowser(paths, start_compare=start_compare)
    window.show()
    shutdown_timer = QTimer()
    shutdown_timer.setInterval(100)

    def process_shutdown_request():
        if shutdown_requested:
            shutdown_timer.stop()
            window.close()

    shutdown_timer.timeout.connect(process_shutdown_request)
    shutdown_timer.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
