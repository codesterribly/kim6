"""Native read-only Image Statistics application."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()


import os
from pathlib import Path
import sys
from time import monotonic

from PySide6.QtCore import (
    Qt, QTimer, QSettings,
    QModelIndex, QSize,
)
from PySide6.QtGui import QIcon, QPainter, QPalette, QFont
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget,
    QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QComboBox, QSplitter,
    QTableView, QHeaderView, QAbstractItemView,
    QProgressBar, QMessageBox, QFileDialog,
    QStyledItemDelegate, QStyleOptionViewItem,
    QStyle, QDoubleSpinBox,
    QTreeWidget, QTreeWidgetItem, QFrame,
    QDialogButtonBox, QGridLayout, QSizePolicy,
    QGroupBox, QFormLayout, QScrollArea, QStackedWidget,
    QPlainTextEdit, QMenu, QToolButton,
    QLineEdit,
)
from kim_translation import tr, trn
from kim_destination import physical_target_key
from kim_dialog_buttons import style_button_box, style_button
from kim_review_ui import restore_review_geometry, restore_splitter

from kim_metadata_sources import MetadataSourcePreferences
from kim_statistics import (
    GROUP_FIELDS,
    chronological_statistics,
    gpx_statistics, report_document, write_statistics_report,
    EXPOSURE_RANGES, grouped_distribution, storage_distribution,
)
from kim_photo_selection import PhotoPreview
from kim_collection_ui import (
    launch_collection_application,
    prepare_collection_inspection,
    start_collection_worker,
    finish_collection_worker,
    preview_idle,
    build_inspection_page,
    update_elapsed,
    inspection_progress,
    camera_text,
    storage_text,
    qualify_sources,
    inspect_collection,
    TableModel,
    InventoryProxy,
    make_table,
)


FIELDS = {
    "make": "Camera manufacturer",
    "model": "Camera model",
    "lens": "Lens",
    "equipment": "Equipment combination",
    "focal_length": "Focal length",
    "equivalent_focal_length": "35mm-equivalent focal length",
    "aperture": "Aperture",
    "shutter_speed": "Shutter speed",
    "iso": "ISO",
    "exposure_compensation": "Exposure compensation",
    "capture_day": "Capture date",
    "format": "Detected format",
    "dimensions": "Image dimensions",
    "sample_depth": "Sample depth",
    "gps_state": "GPS availability",
    "city": "City",
    "state": "State or region",
    "country": "Country code",
    "country_name": "Country",
}


CONTEXT_ACTIONS = {
    "dates": (
        "Set dates…",
        "view-calendar-day",
        "kim_date_dialog.py",
        ("capturedate", "--mode", "unified", "--interactive"),
    ),
    "gps": (
        "Edit GPS metadata…",
        "document-edit",
        "kim_location_dialog.py",
        ("apply",),
    ),
    "convert": (
        "Convert custom…",
        "document-save-as",
        "kim_convert.py",
        ("--preview", "--custom-format"),
    ),
    "resize": (
        "Resize with custom settings…",
        "transform-scale",
        "kim_resize.py",
        ("--custom",),
    ),
    "compress": (
        "Compress with custom settings…",
        "archive-insert",
        "kim_compress.py",
        ("--custom",),
    ),
    "health": (
        "Check image health…",
        "document-properties",
        "kim_extensions_dialog.py",
        ("--integrity",),
    ),
}

FIELD_ACTIONS = {
    **dict.fromkeys((
        "capture_day", "sessions",
    ), ("dates",)),
    **dict.fromkeys((
        "gps_state", "city", "state", "country",
        "country_name", "geography",
    ), ("gps",)),
    "format": ("convert",),
    "storage": ("compress",),
    "dimensions": ("resize",),
    "sample_depth": ("convert",),
    "diagnostics": ("health",),
}


def format_value(field, value):
    if value is None:
        return "Not recorded or unavailable"

    if field == "gps_state":
        return {
            "coordinates": "Coordinates available",
            "generalized": "Reduced coordinate precision",
            "missing": "No camera coordinates",
            "conflict": "Conflicting coordinates",
            "place-only": "Recorded place only",
            "unavailable": "Inspection unavailable",
        }.get(value, str(value))

    if field == "equipment":
        return " / ".join(part or "Unknown" for part in value)

    if field == "dimensions":
        return f"{value[0]:,} × {value[1]:,}"

    if field in ("focal_length", "equivalent_focal_length"):
        return f"{value:g} mm"

    if field == "aperture":
        return f"f/{value:g}"

    if field == "shutter_speed":
        if value < 1:
            reciprocal = 1 / value
            denominator = round(reciprocal)
            if denominator > 0:
                prefix = (
                    "" if abs(reciprocal - denominator) < .01
                    else "≈ "
                )
                return f"{prefix}1/{denominator:,} s"
        return f"{value:g} s"

    if field == "exposure_compensation":
        return "0 EV" if value == 0 else f"{value:+.4g} EV"

    if field == "sample_depth":
        return (
            " / ".join(map(str, value)) + " bits"
            if isinstance(value, tuple)
            else f"{value} bits"
        )

    if isinstance(value, float):
        return f"{value:g}"

    return str(value)


def range_text(field, value):
    if value is None:
        return format_value(field, None)

    lower, upper = value

    if lower is None:
        return "Below " + format_value(field, upper)

    if upper is None:
        return format_value(field, lower) + " and above"

    return (
        format_value(field, lower)
        + " to < "
        + format_value(field, upper)
    )


from kim_collection_ui import DistributionModel


from kim_collection_ui import ShareDelegate


class StatisticsWindow(QMainWindow):
    def __init__(self, inputs):
        super().__init__()

        self.setWindowTitle(tr("KIMng - Image statistics"))
        self.settings = QSettings("KIMng", "ImageStatistics")
        self.inputs = tuple(inputs)
        self.statistics = None
        self.geography = None
        self.chronology = None
        self.excluded = []
        self.gpx = None
        self.worker = None
        self.closing = False
        self.group_members = []
        self.current_paths = ()
        self.current_group_label = ""

        central = QWidget(self)
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setSpacing(10)

        self.summary = QLabel(tr("Preparing image inspection…"))
        self.summary.setWordWrap(True)

        self.metrics = {}
        self.metrics_layout = QGridLayout()
        self.metrics_layout.setHorizontalSpacing(8)
        self.metrics_layout.setVerticalSpacing(6)
        self.metric_panels = []
        self.metric_columns = 0

        for index, (key, label) in enumerate((
            ("images", tr("Images")),
            ("storage", tr("Storage")),
            ("geotagged", tr("Geotagged")),
            ("warnings", tr("With warnings")),
            ("failed", tr("Inspection failures")),
            ("excluded", tr("Excluded")),
        )):
            from kim_ui import MetricTile

            icons = {
                "images": "view-list-images",
                "storage": "drive-harddisk",
                "geotagged": "mark-location",
                "warnings": "dialog-warning",
                "failed": "dialog-error",
                "excluded": "list-remove",
            }

            action = (
                lambda category=key: self.open_diagnostics(category)
            ) if key in (
                "geotagged", "warnings", "failed", "excluded"
            ) else None

            panel = MetricTile(
                label, icons[key], action=action
            )
            panel.set_value("…")
            value = panel.value

            if action is not None:
                panel.caption.setToolTip(
                    tr("Show the corresponding inspection results")
                )

            self.metric_panels.append(panel)
            self.metrics[key] = value

        layout.addLayout(self.metrics_layout)
        self.reflow_metrics()

        build_inspection_page(self, layout)

        self.workspace = QSplitter(Qt.Horizontal)
        layout.addWidget(self.workspace, 1)
        self.workspace.hide()

        for panel in self.metric_panels:
            panel.hide()

        self.navigation = QTreeWidget()
        self.navigation.setHeaderHidden(True)
        self.navigation.setRootIsDecorated(True)
        self.navigation.setUniformRowHeights(True)
        self.navigation.setAccessibleName(tr("Statistics categories"))
        self.navigation.setHorizontalScrollBarPolicy(
            Qt.ScrollBarAlwaysOff
        )
        self.workspace.addWidget(self.navigation)

        # Retain one authoritative statistic selector so the existing
        # analysis callbacks continue to use the same field identities.
        self.field = QComboBox(self)
        self.field.hide()

        self.navigation_items = {}

        def add_view(key, label, parent=None, icon=None):
            self.field.addItem(label, key)
            item = QTreeWidgetItem([label])

            if parent is None:
                self.navigation.addTopLevelItem(item)
            else:
                parent.addChild(item)

            item.setData(0, Qt.UserRole, key)

            if icon:
                item.setIcon(0, QIcon.fromTheme(icon))

            self.navigation_items[key] = item

        def add_category(label, icon, fields):
            item = QTreeWidgetItem([label])
            item.setIcon(0, QIcon.fromTheme(icon))
            item.setFlags(item.flags() & ~Qt.ItemIsSelectable)

            font = item.font(0)
            font.setBold(True)
            item.setFont(0, font)

            self.navigation.addTopLevelItem(item)

            for key in fields:
                add_view(key, FIELDS[key], item)

            item.setExpanded(True)

        add_view("overview", "Overview", icon="view-statistics")

        add_category("Equipment", "camera-photo", (
            "make", "model", "lens", "equipment",
        ))

        add_category("Exposure", "image-adjust", (
            "focal_length", "equivalent_focal_length",
            "aperture", "shutter_speed", "iso",
            "exposure_compensation",
        ))

        add_category("Technical properties", "document-properties", (
            "format", "dimensions", "sample_depth",
        ))

        technical = self.navigation.topLevelItem(
            self.navigation.topLevelItemCount() - 1
        )

        add_view("storage", "Storage by format", technical)

        add_category("Capture", "view-calendar-day", (
            "capture_day",
        ))

        capture = self.navigation.topLevelItem(
            self.navigation.topLevelItemCount() - 1
        )

        add_view("sessions", "Shooting sessions", capture)

        add_category("Location", "globe", (
            "gps_state", "city", "state", "country", "country_name",
        ))

        location = self.navigation.topLevelItem(
            self.navigation.topLevelItemCount() - 1
        )

        add_view("geography", "Geographic coverage", location)
        add_view("gpx", "GPX track statistics", location)

        add_view(
            "diagnostics", "Inspection diagnostics",
            icon="document-properties",
        )
        add_view(
            "excluded", "Excluded files",
            icon="dialog-warning",
        )

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(4, 0, 0, 0)
        content_layout.setSpacing(8)
        self.workspace.addWidget(content)

        self.heading = QLabel(tr("Overview"))
        heading_font = self.heading.font()
        heading_font.setPointSizeF(heading_font.pointSizeF() * 1.3)
        heading_font.setBold(True)
        self.heading.setFont(heading_font)
        content_layout.addWidget(self.heading)

        self.description = QLabel()
        self.description.setWordWrap(True)
        content_layout.addWidget(self.description)

        self.grouping_panel = QWidget()
        grouping_layout = QHBoxLayout(self.grouping_panel)
        grouping_layout.setContentsMargins(0, 0, 0, 0)

        grouping_label = QLabel(tr("Group by:"))
        grouping_layout.addWidget(grouping_label)

        self.grouping = QComboBox()
        grouping_label.setBuddy(self.grouping)

        self.grouping.setAccessibleName(tr("Statistical grouping"))
        self.grouping.currentIndexChanged.connect(
            self.grouping_changed
        )

        grouping_layout.addWidget(self.grouping)
        grouping_layout.addStretch()

        self.grouping_choices = {
            "capture_day": "day",
        }

        content_layout.addWidget(self.grouping_panel)
        self.grouping_panel.hide()

        self.session_panel = QWidget()
        session_controls = QHBoxLayout(self.session_panel)
        session_controls.setContentsMargins(0, 0, 0, 0)

        session_controls.addWidget(QLabel(tr("Time gap:")))

        self.time_gap = QDoubleSpinBox()
        self.time_gap.setRange(1, 1440)
        self.time_gap.setDecimals(0)
        self.time_gap.setValue(30)
        self.time_gap.setSuffix(" min")
        session_controls.addWidget(self.time_gap)

        session_controls.addWidget(QLabel(tr("Location gap:")))

        self.location_gap = QDoubleSpinBox()
        self.location_gap.setRange(.1, 1000)
        self.location_gap.setDecimals(1)
        self.location_gap.setValue(1)
        self.location_gap.setSuffix(" km")
        session_controls.addWidget(self.location_gap)

        self.recalculate = QPushButton(tr("Recalculate sessions"))
        self.recalculate.clicked.connect(self.recalculate_sessions)
        session_controls.addWidget(self.recalculate)
        session_controls.addStretch()

        content_layout.addWidget(self.session_panel)
        self.session_panel.hide()

        self.gpx_panel = QWidget()
        gpx_layout = QHBoxLayout(self.gpx_panel)
        gpx_layout.setContentsMargins(0, 0, 0, 0)

        self.gpx_button = QPushButton(tr("Add GPX track…"))
        self.gpx_button.setIcon(QIcon.fromTheme("document-open"))
        self.gpx_button.clicked.connect(self.choose_gpx)
        gpx_layout.addWidget(self.gpx_button)
        gpx_layout.addStretch()
        content_layout.addWidget(self.gpx_panel)
        self.gpx_panel.hide()

        self.splitter = QSplitter(Qt.Vertical)
        content_layout.addWidget(self.splitter, 1)

        self.analysis_stack = QStackedWidget()

        self.overview_scroll = QScrollArea()
        self.overview_scroll.setWidgetResizable(True)
        self.overview_scroll.setFrameShape(QFrame.NoFrame)
        self.overview_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarAlwaysOff
        )

        self.overview_body = QWidget()
        self.overview_layout = QGridLayout(self.overview_body)
        self.overview_layout.setContentsMargins(0, 0, 4, 0)
        self.overview_layout.setSpacing(10)
        self.overview_scroll.setWidget(self.overview_body)
        self.analysis_stack.addWidget(self.overview_scroll)

        self.distribution_model = DistributionModel(
            ("Value", "Images", "Share (%)", "Distribution"), self
        )
        self.distribution = make_table(self.distribution_model, self)
        self.share_delegate = ShareDelegate(self.distribution)

        self.distribution.setItemDelegateForColumn(
            3, self.share_delegate
        )

        self.distribution.setItemDelegateForColumn(
            5, self.share_delegate
        )

        distribution_header = self.distribution.horizontalHeader()
        distribution_header.setSectionResizeMode(0, QHeaderView.Stretch)
        distribution_header.setSectionResizeMode(1, QHeaderView.Interactive)
        distribution_header.setSectionResizeMode(2, QHeaderView.Interactive)
        distribution_header.setSectionResizeMode(3, QHeaderView.Interactive)

        em = self.fontMetrics().horizontalAdvance("M")

        self.distribution.setColumnWidth(1, max(85, 10 * em))
        self.distribution.setColumnWidth(2, max(85, 10 * em))
        self.distribution.setColumnWidth(3, max(150, 20 * em))
        self.analysis_stack.addWidget(self.distribution)
        self.splitter.addWidget(self.analysis_stack)

        images = QWidget()
        image_layout = QVBoxLayout(images)
        image_layout.setContentsMargins(0, 0, 0, 0)

        self.image_summary = QLabel(tr("Images in selected group"))
        summary_font = self.image_summary.font()
        summary_font.setBold(True)
        self.image_summary.setFont(summary_font)
        group_bar = QHBoxLayout()
        group_bar.addWidget(self.image_summary, 1)
        self.clear_group = QPushButton(QIcon.fromTheme("edit-clear"), tr("Clear filter"))
        self.clear_group.clicked.connect(lambda: self.distribution.selectRow(0))
        self.clear_group.hide()
        group_bar.addWidget(self.clear_group)
        image_layout.addLayout(group_bar)

        self.image_model = TableModel(
            (tr("Image"), tr("Camera"), tr("Capture date"), tr("Directory")), self
        )
        self.images = make_table(self.image_model, self)

        self.inventory_proxy = InventoryProxy(self)
        self.inventory_proxy.setSourceModel(self.image_model)
        self.images.setModel(self.inventory_proxy)

        self.images.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.images.setSortingEnabled(True)
        self.images.sortByColumn(0, Qt.AscendingOrder)

        header = self.images.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        header.setSectionResizeMode(3, QHeaderView.Interactive)

        self.images.setColumnWidth(1, max(
            15 * em,
            self.images.fontMetrics().horizontalAdvance(
                "Canon EOS R5 Mark II"
            ) + 24,
        ))
        self.images.setColumnWidth(2, max(
            18 * em,
            self.images.fontMetrics().horizontalAdvance(
                "2026-12-15 18:40:00"
            ) + 24,
        ))
        self.images.setColumnWidth(3, 18 * em)

        inventory_panel = QWidget()
        inventory_layout = QVBoxLayout(inventory_panel)
        inventory_layout.setContentsMargins(0, 0, 0, 0)
        inventory_layout.setSpacing(6)
        search_layout = QHBoxLayout()

        self.inventory_search = QLineEdit()
        self.inventory_search.setPlaceholderText(tr("Search images…"))
        self.inventory_search.setClearButtonEnabled(True)
        self.inventory_search.setAccessibleName(tr("Search image inventory"))
        self.inventory_search.setToolTip(
            tr("Search filenames, cameras, capture dates and directories")
        )

        search_layout.addWidget(self.inventory_search, 1)

        self.inventory_count = QLabel()
        self.inventory_count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        search_layout.addWidget(self.inventory_count)

        inventory_layout.addLayout(search_layout)
        inventory_layout.addWidget(self.images, 1)

        self.inventory_search_timer = QTimer(self)
        self.inventory_search_timer.setSingleShot(True)
        self.inventory_search_timer.setInterval(120)
        self.inventory_search_timer.timeout.connect(
            self.apply_inventory_search
        )

        self.inventory_search.textChanged.connect(
            lambda _text: self.inventory_search_timer.start()
        )

        image_actions = QHBoxLayout()

        self.open_browser = QPushButton(tr("Metadata Browser…"))
        self.open_browser.setIcon(
            QIcon.fromTheme("document-preview")
        )
        self.open_browser.setToolTip(
            tr("Open metadata for the selected images")
        )
        self.open_browser.clicked.connect(self.open_metadata)
        image_actions.addWidget(self.open_browser)

        self.open_gps_button = QPushButton(tr("GPS Browser…"))
        self.open_gps_button.setIcon(QIcon.fromTheme("globe"))
        self.open_gps_button.setToolTip(
            tr("Open GPS metadata and the map for the selected images")
        )
        self.open_gps_button.clicked.connect(self.open_gps)
        image_actions.addWidget(self.open_gps_button)

        self.open_journey_button = QPushButton(tr("Image Journey…"))
        self.open_journey_button.setIcon(QIcon.fromTheme("globe"))
        self.open_journey_button.clicked.connect(self.open_journey_map)
        image_actions.addWidget(self.open_journey_button)

        label, icon, script, arguments = CONTEXT_ACTIONS["health"]
        self.open_health_button = QPushButton(label)
        self.open_health_button.setIcon(QIcon.fromTheme(icon))
        self.open_health_button.clicked.connect(
            lambda: self.launch_related_action("health")
        )
        image_actions.addWidget(self.open_health_button)

        self.context_buttons = {}

        for key, (label, icon, script, arguments) in CONTEXT_ACTIONS.items():
            if key == "health":
                continue
            button = QPushButton(label)
            button.setIcon(QIcon.fromTheme(icon))
            button.clicked.connect(
                lambda checked=False, action=key:
                    self.launch_related_action(action)
            )
            button.hide()

            image_actions.addWidget(button)
            self.context_buttons[key] = button

        image_actions.addStretch()
        inventory_layout.addLayout(image_actions)

        self.images.setContextMenuPolicy(Qt.CustomContextMenu)
        self.images.customContextMenuRequested.connect(
            self.image_context_menu
        )

        self.image_splitter = QSplitter(Qt.Horizontal)
        self.image_splitter.addWidget(inventory_panel)

        preview_panel = QWidget()
        preview_panel.setMinimumWidth(max(280, 30 * em))
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(6)

        self.preview = PhotoPreview(self)
        self.preview.idle.connect(self.preview_idle)
        preview_layout.addWidget(self.preview, 1)

        self.preview_info = QLabel()
        self.preview_info.setTextFormat(Qt.PlainText)
        self.preview_info.setWordWrap(True)
        self.preview_info.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )
        from kim_ui import information_summary
        information_summary(self.preview_info, increase=0)
        preview_layout.addWidget(self.preview_info)

        self.diagnostics_toggle = QToolButton()
        self.diagnostics_toggle.setCheckable(True)
        self.diagnostics_toggle.setToolButtonStyle(
            Qt.ToolButtonTextBesideIcon
        )
        self.diagnostics_toggle.setArrowType(Qt.RightArrow)
        self.diagnostics_toggle.setAutoRaise(True)
        self.diagnostics_toggle.hide()
        preview_layout.addWidget(self.diagnostics_toggle)

        self.preview_diagnostics = QPlainTextEdit()
        self.preview_diagnostics.setReadOnly(True)
        self.preview_diagnostics.setAccessibleName(
            tr("Selected image inspection diagnostics")
        )
        self.preview_diagnostics.setMaximumHeight(
            self.fontMetrics().lineSpacing() * 6
        )
        self.preview_diagnostics.hide()
        preview_layout.addWidget(self.preview_diagnostics)

        self.diagnostics_toggle.toggled.connect(
            self.toggle_diagnostics
        )

        self.image_splitter.addWidget(preview_panel)

        self.image_splitter.setStretchFactor(0, 1)
        self.image_splitter.setStretchFactor(1, 1)
        self.image_splitter.setChildrenCollapsible(False)

        image_layout.addWidget(self.image_splitter, 1)

        self.selected_path = QLabel()
        self.selected_path.setTextFormat(Qt.PlainText)
        self.selected_path.setWordWrap(True)
        self.selected_path.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )
        image_layout.addWidget(self.selected_path)

        self.splitter.addWidget(images)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setStretchFactor(0, 2)
        self.splitter.setStretchFactor(1, 3)

        self.note = QLabel()
        self.note.setWordWrap(True)
        content_layout.addWidget(self.note)

        self.workspace.setStretchFactor(0, 0)
        self.workspace.setStretchFactor(1, 1)
        self.workspace.setChildrenCollapsible(False)

        longest_label = max(
            self.navigation.fontMetrics().horizontalAdvance(item.text(0))
            for item in self.navigation_items.values()
        )

        self.navigation.setMinimumWidth(
            max(24 * em, longest_label + 7 * em)
        )
        self.navigation.setIndentation(max(12, 2 * em))
        self.navigation.setToolTip(
            tr("Choose an overview or a statistical category")
        )

        separator = QFrame()
        separator.setFrameShape(QFrame.HLine)
        layout.addWidget(separator)

        actions = QHBoxLayout()

        self.export_button = QPushButton(tr("Export report…"))
        self.export_button.setIcon(QIcon.fromTheme("document-export"))
        self.export_button.clicked.connect(self.export_report)
        actions.addWidget(self.export_button)

        self.refresh_button = QPushButton(tr("Refresh statistics"))
        self.refresh_button.setIcon(QIcon.fromTheme("view-refresh"))
        self.refresh_button.setToolTip(
            tr("Inspect the original selection again after making changes")
        )
        self.refresh_button.clicked.connect(self.refresh_collection)
        actions.addWidget(self.refresh_button)

        actions.addStretch()

        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.buttons.rejected.connect(self.close)
        self.close_button = self.buttons.button(QDialogButtonBox.Cancel)
        style_button_box(self.buttons)
        actions.addWidget(self.buttons)

        layout.addLayout(actions)

        self.field.currentIndexChanged.connect(self.refresh)
        self.navigation.currentItemChanged.connect(
            self.navigation_changed
        )
        self.distribution.selectionModel().selectionChanged.connect(
            self.group_changed
        )
        self.distribution_model.layoutChanged.connect(
            self.group_changed
        )
        self.images.selectionModel().selectionChanged.connect(
            self.update_browser_button
        )
        self.images.selectionModel().currentChanged.connect(
            self.preview_selected
        )

        self.navigation.setCurrentItem(
            self.navigation_items["overview"]
        )

        available = self.screen().availableGeometry()

        default_width = min(
            1600, round(available.width() * .85)
        )
        default_height = min(
            1050, round(available.height() * .88)
        )

        minimum = QSize(
            min(1150, available.width() - 32),
            min(760, available.height() - 64),
        )

        self.setMinimumSize(minimum)

        self.settings.beginGroup("windowV3")
        try:
            restore_review_geometry(
                self,
                self.settings,
                (default_width, default_height),
            )
        finally:
            self.settings.endGroup()

        for widget, key, defaults in (
            (self.workspace, "workspaceV4", [280, 1050]),
            (self.splitter, "analysisV5", [380, 440]),
            (self.image_splitter, "imagesV5", [650, 450]),
        ):
            restore_splitter(
                widget, self.settings, key, defaults
            )

        self.begin_inspection()

    update_elapsed = update_elapsed

    def begin_inspection(self):
        if self.worker is not None:
            return

        prepare_collection_inspection(self)

        for panel in self.metric_panels:
            panel.hide()

        priority = MetadataSourcePreferences().priority

        start_collection_worker(
            self,
            lambda progress, partial: inspect_collection(
                self.inputs, priority, progress, partial=partial,
            ),
            partial=self.partial_inspected,
        )

    inspection_progress = inspection_progress

    def refresh_collection(self):
        self.begin_inspection()

    def set_busy(self, busy):
        self.progress.setVisible(busy)
        self.refresh_button.setEnabled(not busy)
        self.field.setEnabled(not busy)
        self.navigation.setEnabled(not busy)
        self.inventory_search.setEnabled(not busy)
        self.grouping.setEnabled(not busy)
        self.gpx_button.setEnabled(not busy)
        self.recalculate.setEnabled(not busy)
        standard = (
            QDialogButtonBox.Cancel if busy else QDialogButtonBox.Close
        )
        if self.buttons.button(standard) is None:
            self.buttons.setStandardButtons(standard)
            self.close_button = self.buttons.button(standard)
            style_button_box(self.buttons)
            style_button(
                self.close_button,
                "cancel",
                workflow_colors=True,
            )
        self.open_browser.setEnabled(False)
        self.open_gps_button.setEnabled(False)
        for button in self.context_buttons.values():
            button.setEnabled(False)
        self.export_button.setEnabled(
            not busy and self.statistics is not None
            and getattr(self, "inspection_complete", True)
        )

        if not busy:
            self.update_browser_button()

    def partial_inspected(self, result):
        worker = self.worker
        try:
            self.inspected(result, provisional=True)
        finally:
            if worker is not None:
                worker.acknowledge_partial()

    def inspected(self, result, *, provisional=False):
        if self.closing:
            return

        self.inspection_complete = not provisional

        (
            self.statistics, self.geography,
            self.chronology, self.excluded,
        ) = result

        stats = self.statistics
        for key, value in (
            ("images", f"{stats.total:,}"),
            ("storage", storage_text(stats.storage)),
            ("geotagged", f"{self.geography['geotagged']:,}"),
            ("warnings", f"{stats.with_warnings:,}"),
            ("failed", f"{stats.failed:,}"),
            ("excluded", f"{len(self.excluded):,}"),
        ):
            self.metrics[key].setText(value)

        if not provisional:
            self.summary.hide()
            self.elapsed_timer.stop()
            self.startup_page.hide()

        for panel in self.metric_panels:
            panel.show()

        self.workspace.show()
        self.workspace.setEnabled(True)
        self.reflow_metrics()

        previous_path = self.selected_path.text()
        previous_group = self.current_group_label
        self._refreshing_snapshot = bool(previous_path)

        try:
            self.refresh()

            if previous_group:
                for row, values in enumerate(self.distribution_model.rows):
                    if str(values[0]) == previous_group:
                        self.distribution.selectRow(row)
                        break

            if previous_path:
                for row, values in enumerate(self.image_model.rows):
                    if values[-1] == previous_path:
                        index = self.inventory_proxy.mapFromSource(
                            self.image_model.index(row, 0)
                        )
                        if index.isValid():
                            self.images.setCurrentIndex(index)
                            self.images.selectRow(index.row())
                        break
        finally:
            self._refreshing_snapshot = False

        current = self.images.currentIndex()
        if self.source_image_path(current) != previous_path:
            self.preview_selected(current, QModelIndex())

        if provisional:
            self.note.setText(
                tr("Inspection in progress. Results are provisional.")
            )
            self.note.show()
            self.field.setEnabled(True)
            self.navigation.setEnabled(True)
            self.inventory_search.setEnabled(True)
            self.grouping.setEnabled(True)
            self.export_button.setEnabled(False)

    def failed(self, message):
        self.elapsed_timer.stop()

        if not self.closing:
            if self.startup_page.isVisible():
                self.startup_title.setText(tr("Inspection could not be completed"))
                self.summary.setText(message)
                self.summary.show()
                self.startup_count.clear()
            QMessageBox.warning(self, tr("Image statistics"), message)

    def worker_finished(self):
        if not finish_collection_worker(self):
            return

        self.statusBar().clearMessage()
        self.set_busy(False)

    def start_analysis(self, function, ready):
        if self.worker is not None:
            return

        self.statusBar().showMessage("Working…")
        start_collection_worker(
            self, function,
            ready=ready,
            report_progress=False,
        )

    def choose_gpx(self):
        if self.statistics is None:
            return

        filename, _ = QFileDialog.getOpenFileName(
            self, "Select GPX track", "", "GPX tracks (*.gpx)"
        )
        if filename:
            self.start_analysis(
                lambda: gpx_statistics(filename),
                self.gpx_ready,
            )

    def gpx_ready(self, result):
        self.gpx = result
        index = self.field.findData("gpx")
        if self.field.currentIndex() == index:
            self.refresh()
        else:
            self.field.setCurrentIndex(index)

    def recalculate_sessions(self):
        if self.statistics is None:
            return

        observations = tuple(self.statistics.observations.values())
        seconds = self.time_gap.value() * 60
        metres = self.location_gap.value() * 1000

        self.start_analysis(
            lambda: chronological_statistics(
                observations,
                gap_seconds=seconds,
                gap_metres=metres,
            ),
            self.sessions_ready,
        )

    def sessions_ready(self, result):
        self.chronology = result
        index = self.field.findData("sessions")
        if self.field.currentIndex() == index:
            self.refresh()
        else:
            self.field.setCurrentIndex(index)

    def reflow_metrics(self):
        if not hasattr(self, "metric_panels"):
            return

        required = max(
            panel.sizeHint().width()
            for panel in self.metric_panels
        ) if self.metric_panels else 160

        columns = (
            6 if self.width() >= required * 6 + 70
            else 3
        )

        if columns == self.metric_columns:
            return

        self.metric_columns = columns

        for index, panel in enumerate(self.metric_panels):
            self.metrics_layout.removeWidget(panel)
            self.metrics_layout.addWidget(
                panel,
                index // columns,
                index % columns,
            )

        for column in range(6):
            self.metrics_layout.setColumnStretch(
                column, 1 if column < columns else 0
            )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow_metrics()

    def open_diagnostics(self, category):
        if self.statistics is None or self.closing:
            return

        if category == "geotagged":
            self.navigation.setCurrentItem(
                self.navigation_items["geography"]
            )
            self.distribution.selectRow(0)
            return

        field = "excluded" if category == "excluded" else "diagnostics"

        self.navigation.setCurrentItem(
            self.navigation_items[field]
        )

        if field == "diagnostics":
            row = 1 if category == "warnings" else 2

            if row < self.distribution_model.rowCount():
                self.distribution.selectRow(row)

    def show_overview(self, sections, rows):
        while self.overview_layout.count():
            item = self.overview_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        for index, (title, indices) in enumerate(sections):
            group = QGroupBox(title)
            group.setAlignment(Qt.AlignLeft)
            form = QFormLayout(group)
            form.setRowWrapPolicy(QFormLayout.WrapLongRows)
            form.setFieldGrowthPolicy(
                QFormLayout.AllNonFixedFieldsGrow
            )
            form.setHorizontalSpacing(16)
            form.setVerticalSpacing(7)
            form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            form.setFormAlignment(Qt.AlignLeft | Qt.AlignTop)

            for row_index in indices:
                label, value = rows[row_index][:2]

                from kim_ui import information_caption, information_value

                name = QLabel(str(label))
                name.setTextFormat(Qt.PlainText)
                name.setWordWrap(True)
                name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                information_caption(name)

                entry = QLabel()
                entry.setWordWrap(True)
                entry.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                information_value(entry, increase=1)

                entry.setTextFormat(Qt.PlainText)
                entry.setText(str(value))
                entry.setTextInteractionFlags(
                    Qt.TextSelectableByMouse
                    | Qt.TextSelectableByKeyboard
                )

                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(6)
                entry.setMinimumWidth(0)
                entry.setSizePolicy(
                    QSizePolicy.Expanding, QSizePolicy.Minimum
                )
                row.addWidget(entry, 1, Qt.AlignVCenter)

                if self.group_members[row_index]:
                    from kim_ui import group_filter_button

                    button = group_filter_button(
                        f"Show images matching {label}: {value}",
                        lambda index=row_index:
                            self.distribution.selectRow(index),
                    )
                    row.addWidget(button, 0, Qt.AlignVCenter)

                form.addRow(name, row)

            self.overview_layout.addWidget(
                group, index // 2, index % 2
            )

        self.overview_layout.setColumnStretch(0, 1)
        self.overview_layout.setColumnStretch(1, 1)


    def grouping_changed(self, *_):
        if self.statistics is None:
            return

        field = self.field.currentData()
        grouping = self.grouping.currentData()

        if grouping:
            self.grouping_choices[field] = grouping
            self.refresh()

    def configure_grouping(self, field):
        self.grouping.blockSignals(True)

        try:
            self.grouping.clear()

            if field == "capture_day":
                for label, value in (
                    ("Year", "year"),
                    ("Month", "month"),
                    ("Day", "day"),
                ):
                    self.grouping.addItem(label, value)

                default = "day"

            elif field in EXPOSURE_RANGES:
                self.grouping.addItem("Exact values", "exact")
                self.grouping.addItem("Ranges", "ranges")
                default = "exact"

            else:
                self.grouping_panel.hide()
                return

            choice = self.grouping_choices.get(field, default)
            index = self.grouping.findData(choice)
            self.grouping.setCurrentIndex(max(0, index))
            self.grouping_panel.show()

        finally:
            self.grouping.blockSignals(False)

    def navigation_changed(self, current, _previous):
        if current is None:
            return

        field = current.data(0, Qt.UserRole)
        if field:
            self.field.setCurrentIndex(self.field.findData(field))

    def refresh(self, *_):
        if self.statistics is None:
            return

        field = self.field.currentData()
        stats = self.statistics

        item = self.navigation_items.get(field)
        if item is not None:
            self.navigation.setCurrentItem(item)
            self.heading.setText(item.text(0))

        self.session_panel.setVisible(field == "sessions")
        self.gpx_panel.setVisible(field == "gpx")
        self.update_related_actions(field)
        self.configure_grouping(field)

        self.description.setText("")
        self.note.setText("")

        headers = ("Value", "Images", "Share (%)")

        if field in GROUP_FIELDS:
            known = stats.total - stats.missing(field)
            self.description.setText(
                f"{known:,} of {stats.total:,} images "
                "have usable recorded values."
            )
            if field == "gps_state":
                self.description.setText(
                    f"{self.geography['geotagged']:,} of "
                    f"{stats.total:,} images have qualified "
                    "camera coordinates."
                )

            headers = (FIELDS[field], tr("Images"), tr("Share (%)"))
            self.note.setText(
                tr("Percentages refer to the complete image collection.")
            )

        elif field == "sessions":
            self.note.setText(
                tr(
                    "Offsetless timestamps use recorded camera clocks. "
                    "Images from different physical cameras of the same model "
                    "may be grouped together."
                )
            )

        elif field == "gpx":
            self.note.setText(
                tr(
                    "Distances are estimates between recorded track points. "
                    "Disconnected track segments are not joined."
                )
            )

        self.description.setVisible(bool(self.description.text()))
        self.note.setVisible(bool(self.note.text()))

        rows = []
        members = []
        sort_values = []
        overview_sections = []

        def add(label, count, paths=(), denominator=None):
            share = (
                100 * count / denominator
                if denominator and isinstance(count, int)
                else None
            )

            rows.append((
                label,
                count,
                f"{share:.1f}%" if share is not None else "",
                share if share is not None else "",
            ))
            members.append(paths)

        if field == "overview":
            headers = (tr("Collection property"), tr("Value"), "")
            self.description.setText(
                tr("Use the filter buttons to show matching images.")
            )
            self.description.show()

            all_paths = tuple(stats.observations)
            add(tr("All images"), stats.total, all_paths)

            def popular(key, label):
                known = next((
                    (value, count)
                    for value, count in stats.distribution(key)
                    if value is not None
                ), None)

                if known is None:
                    add(label, "Not recorded")
                    return

                value, count = known

                add(
                    label,
                    f"{format_value(key, value)} ({count:,} images)",
                    stats.members[key][value],
                )

            def section(title, function):
                first = len(rows)
                function()
                overview_sections.append(
                    (title, tuple(range(first, len(rows))))
                )

            def equipment():
                popular("make", "Manufacturer")
                popular("model", "Camera model")
                popular("lens", "Lens")

            def exposure():
                popular("focal_length", "Focal length")
                popular("aperture", "Aperture")
                popular("shutter_speed", "Shutter speed")
                popular("iso", "ISO")

            def technical():
                popular("format", "Format")
                popular("dimensions", "Dimensions")
                popular("sample_depth", "Sample depth")

            def capture():
                days = sorted(
                    value for value in stats.counts["capture_day"]
                    if value is not None
                )

                known = stats.total - stats.missing("capture_day")

                add(
                    "Capture dates",
                    f"{known:,} of {stats.total:,} images",
                    tuple(
                        path for path, observation in stats.observations.items()
                        if "capture_day" in observation.values
                    ),
                )

                add(
                    "Earliest",
                    days[0] if days else "Not recorded",
                    stats.members["capture_day"].get(days[0], ())
                    if days else (),
                )

                add(
                    "Latest",
                    days[-1] if days else "Not recorded",
                    stats.members["capture_day"].get(days[-1], ())
                    if days else (),
                )

                add(
                    "Shooting sessions",
                    len(self.chronology["sessions"]),
                )

            section("Most-used equipment", equipment)
            section("Most common exposure settings", exposure)
            section("Technical properties", technical)
            section("Capture coverage", capture)

        elif field == "diagnostics":
            headers = ("Inspection status", "Images", "Share (%)")

            for label, predicate in (
                ("No reported inspection problems",
                 lambda observation: not observation.error and not observation.warnings),
                ("Inspection warnings",
                 lambda observation: bool(observation.warnings)),
                ("Inspection failures",
                 lambda observation: bool(observation.error)),
            ):
                paths = tuple(
                    path for path, observation in stats.observations.items()
                    if predicate(observation)
                )
                add(label, len(paths), paths, stats.total)

        elif field in GROUP_FIELDS:
            grouping = self.grouping.currentData()

            if field == "capture_day":
                distribution = grouped_distribution(
                    stats, field, grouping or "day"
                )

            elif field in EXPOSURE_RANGES and grouping == "ranges":
                distribution = grouped_distribution(
                    stats, field, "ranges"
                )

                self.note.setText(
                    tr(
                        "Ranges include their lower boundary and exclude "
                        "their upper boundary. Shares refer to the "
                        "complete image collection."
                    )
                )

            else:
                distribution = [
                    (value, count, stats.members[field][value])
                    for value, count in stats.distribution(field)
                ]

            known = [
                row for row in distribution if row[0] is not None
            ]

            missing = [
                row for row in distribution if row[0] is None
            ]

            if field in EXPOSURE_RANGES and grouping == "ranges":
                known.sort(
                    key=lambda row: (
                        float("-inf")
                        if row[0][0] is None
                        else row[0][0]
                    )
                )

            elif field in (
                "capture_day", "focal_length",
                "equivalent_focal_length", "aperture",
                "shutter_speed", "iso", "exposure_compensation",
            ):
                known.sort(key=lambda row: row[0])

            elif field in ("dimensions", "sample_depth"):
                known.sort(
                    key=lambda row: (
                        row[0] if isinstance(row[0], tuple)
                        else (row[0],)
                    )
                )

            for value, count, paths in known + missing:
                label = (
                    range_text(field, value)
                    if field in EXPOSURE_RANGES
                    and grouping == "ranges"
                    else format_value(field, value)
                )

                add(label, count, paths, stats.total)

        elif field == "storage":
            self.description.setText(
                tr("Storage usage and average file size by detected format.")
            )
            self.description.show()

            self.note.setText(
                tr(
                    "Storage shares and averages use successfully measured "
                    "file sizes. Unavailable sizes are not counted as zero."
                )
            )
            self.note.show()

            headers = (
                "Format", "Images", "Measured", "Total size",
                "Average size", "Storage share",
            )

            for row in storage_distribution(stats):
                rows.append((
                    format_value("format", row["format"]),
                    row["images"],
                    row["measured"],
                    storage_text(row["bytes"])
                    if row["measured"] else "Unavailable",
                    storage_text(row["average"])
                    if row["average"] is not None
                    else "Unavailable",
                    f"{row['share']:.1f}%"
                    if row["share"] is not None else "Unavailable",
                ))

                members.append(row["paths"])

                sort_values.append((
                    str(row["format"]).casefold()
                    if row["format"] is not None else None,
                    row["images"],
                    row["measured"],
                    row["bytes"] if row["measured"] else None,
                    row["average"],
                    row["share"],
                ))

        elif field == "sessions":
            for number, session in enumerate(
                self.chronology["sessions"], 1
            ):
                clock = " / ".join(session["clock"])
                label = (
                    f"Session {number}: {clock}, "
                    f"{session['duration_seconds']:g} s, "
                    f"{session['geotagged']} geotagged"
                )
                add(label, session["images"], session["paths"], stats.total)

            add(
                "Unqualified capture timestamps",
                self.chronology["unqualified_timestamps"],
                denominator=stats.total,
            )

        elif field == "geography":
            headers = ("Geographic property", "Value", "")
            geo = self.geography

            geotagged_paths = tuple(
                observation.path
                for observation in stats.observations.values()
                if "position" in observation.values
            )
            add(
                "Geotagged", geo["geotagged"],
                geotagged_paths, stats.total,
            )

            for state, count in geo["states"].items():
                paths = stats.members["gps_state"].get(
                    None if state == "unavailable" else state, ()
                )
                add(state, count, paths, stats.total)

            add("Distinct positions", geo["distinct_positions"])
            add("Altitude observations", geo["altitude_count"])

            if geo["altitude_range"] is not None:
                low, high = geo["altitude_range"]
                add("Minimum altitude (m)", f"{low:g}")
                add("Maximum altitude (m)", f"{high:g}")

        elif field == "gpx":
            headers = ("Track property", "Value", "")
            if self.gpx is None:
                add("No GPX track selected", "")
            else:
                for key, value in self.gpx.items():
                    if key != "identity":
                        add(key.replace("_", " ").capitalize(), value)

        elif field == "excluded":
            headers = ("Excluded file and format", "Count", "")
            for observation in self.excluded:
                add(
                    f"{Path(observation.path).name}: "
                    f"{observation.values.get('format', 'Unknown')}",
                    1,
                )

        self.distribution.selectionModel().blockSignals(True)
        try:
            self.group_members = members
            storage_view = field == "storage"
            show_share = not storage_view and bool(headers[2])

            self.distribution_model.headers = (
                headers if storage_view
                else (*headers, headers[2] if show_share else "")
            )

            self.distribution.setSortingEnabled(False)

            self.distribution_model.replace_distribution(
                rows, members, sort_values
            )

            if storage_view:
                self.distribution.horizontalHeader().setSortIndicator(
                    3, Qt.DescendingOrder
                )
                self.distribution.setSortingEnabled(True)

            if storage_view:
                self.distribution.setItemDelegateForColumn(
                    3, None
                )
                self.distribution.setItemDelegateForColumn(
                    5, None
                )

                for column in range(6):
                    self.distribution.setColumnHidden(column, False)

            else:
                self.distribution.setItemDelegateForColumn(
                    3, self.share_delegate
                )

                self.distribution.setColumnHidden(2, True)
                self.distribution.setColumnHidden(3, not show_share)

            em = self.fontMetrics().horizontalAdvance("M")

            if storage_view:
                for column, width in (
                    (1, 10), (2, 11), (3, 16),
                    (4, 16), (5, 15),
                ):
                    self.distribution.setColumnWidth(
                        column, max(80, width * em)
                    )

            elif show_share:
                self.distribution.setColumnWidth(1, max(90, 11 * em))
                self.distribution.setColumnWidth(2, max(90, 11 * em))
                self.distribution.setColumnWidth(3, max(140, 25 * em))

            else:
                self.distribution.setColumnWidth(
                    1, max(180, min(420, 40 * em))
                )

        finally:
            self.distribution.selectionModel().blockSignals(False)

        if field == "overview":
            self.show_overview(overview_sections, rows)
            self.analysis_stack.setCurrentWidget(self.overview_scroll)
            self.analysis_stack.setMaximumHeight(16777215)
        else:
            self.analysis_stack.setCurrentWidget(self.distribution)

            if len(rows) <= 10:
                row_height = (
                    self.distribution.verticalHeader()
                    .defaultSectionSize()
                )

                header_height = (
                    self.distribution.horizontalHeader().height()
                )

                height = (
                    header_height
                    + max(1, len(rows)) * row_height
                    + 2 * self.distribution.frameWidth()
                    + 12
                )

                self.analysis_stack.setMaximumHeight(height)

            else:
                self.analysis_stack.setMaximumHeight(16777215)

        if field in ("overview", "gpx") and not self.settings.contains("analysisV5"):
            sizes = self.splitter.sizes()
            available = sum(sizes)

            if available > 0:
                if field == "overview":
                    desired = min(
                        self.overview_body.sizeHint().height() + 16,
                        int(available * 0.50),
                    )
                elif self.gpx is not None:
                    desired = min(
                        self.distribution.horizontalHeader().height()
                        + len(rows)
                        * self.distribution.verticalHeader().defaultSectionSize()
                        + 16,
                        int(available * 0.65),
                    )
                else:
                    desired = 0

                if sizes[0] < desired:
                    self.splitter.setSizes([
                        desired,
                        available - desired,
                    ])

        self.current_paths = ()
        self.current_group_label = ""
        if not getattr(self, "_refreshing_snapshot", False):
            self.preview.set_path("")
        if not getattr(self, "_refreshing_snapshot", False):
            self.preview_info.clear()
            self.preview_diagnostics.clear()
            self.diagnostics_toggle.setChecked(False)
            self.diagnostics_toggle.hide()
            self.preview_diagnostics.hide()
            self.selected_path.clear()
        self.image_model.replace([])
        self.image_summary.setText(tr("Images in selected group"))
        self.update_inventory_count()

        if rows:
            self.distribution.selectRow(0)

        self.update_browser_button()

    def group_changed(self, *_):
        self.clear_group.setVisible(
            self.analysis_stack.currentWidget() == self.overview_scroll
            and self.distribution.currentIndex().row() > 0
        )
        selected = self.distribution.selectionModel().selectedRows()

        if not selected or self.statistics is None:
            self.current_paths = ()
            self.current_group_label = ""
        else:
            index = selected[0].row()
            self.current_group_label = str(
                self.distribution_model.rows[index][0]
            )
            self.current_paths = (
                self.distribution_model.members[index]
                if index < len(self.distribution_model.members)
                else ()
            )

        def image_rows():
            for path in self.current_paths:
                observation = self.statistics.observations[path]
                values = observation.values
                yield (
                    Path(path).name,
                    camera_text(values),
                    values.get("capture_date", ""),
                    str(Path(path).parent),
                    path,
                )

        if not getattr(self, "_refreshing_snapshot", False):
            self.preview.set_path("")
        if not getattr(self, "_refreshing_snapshot", False):
            self.selected_path.clear()
        self.image_model.replace(image_rows())

        if self.inventory_proxy.rowCount():
            first = self.inventory_proxy.index(0, 0)
            self.images.setCurrentIndex(first)
            self.images.selectRow(0)

        directories = {
            str(Path(path).parent)
            for path in self.current_paths
        }

        self.images.setColumnHidden(3, len(directories) <= 1)

        group = getattr(self, "current_group_label", "")
        count = len(self.current_paths)

        label = (
            f"{group}  |  {count:,} images"
            if group else f"{count:,} images in selected group"
        )

        if len(directories) == 1:
            directory = next(iter(directories))
            label += f"  |  {Path(directory).name or directory}"
            self.image_summary.setToolTip(directory)
        else:
            self.image_summary.setToolTip(
                f"{len(directories):,} source directories"
            )

        self.image_summary.setText(label)
        self.update_inventory_count()
        self.update_browser_button()

    def source_image_path(self, index):
        if not index.isValid():
            return ""

        source = self.inventory_proxy.mapToSource(index)

        if not source.isValid():
            return ""

        row = source.row()

        if not 0 <= row < len(self.image_model.rows):
            return ""

        return self.image_model.rows[row][-1]

    def apply_inventory_search(self):
        self.inventory_proxy.set_query(
            self.inventory_search.text()
        )

        current = self.images.currentIndex()

        if not current.isValid():
            self.preview_selected(
                QModelIndex(), QModelIndex()
            )

        self.update_inventory_count()
        self.update_browser_button()

    def update_inventory_count(self):
        if not hasattr(self, "inventory_proxy"):
            return

        total = len(self.current_paths)
        visible = self.inventory_proxy.rowCount()
        selected = len(
            self.images.selectionModel().selectedRows()
        )

        self.inventory_count.setText(
            f"{visible:,} of {total:,} shown"
            f"  |  {selected:,} selected"
        )

    def preview_selected(self, current, _previous):
        if getattr(self, "_refreshing_snapshot", False):
            return

        path = self.source_image_path(current)

        self.preview.set_path(path)
        self.selected_path.setText(path)
        self.selected_path.setToolTip(path)

        self.preview_info.clear()
        self.preview_diagnostics.clear()
        self.diagnostics_toggle.setChecked(False)
        self.diagnostics_toggle.hide()
        self.preview_diagnostics.hide()

        if not path or self.statistics is None:
            return

        observation = self.statistics.observations[path]
        values = observation.values

        technical = []

        if values.get("format"):
            technical.append(str(values["format"]))

        if "dimensions" in values:
            technical.append(
                format_value("dimensions", values["dimensions"])
            )

        if "bytes" in values:
            technical.append(storage_text(values["bytes"]))

        camera = camera_text(values)

        exposure = []

        for key in ("focal_length", "aperture", "shutter_speed"):
            if key in values:
                exposure.append(format_value(key, values[key]))

        if "iso" in values:
            exposure.append(f"ISO {values['iso']:g}")

        lines = [
            "  |  ".join(technical),
            camera,
            "  |  ".join(exposure),
        ]

        if values.get("capture_date"):
            lines.append(values["capture_date"])

        self.preview_info.setText(
            "\n".join(line for line in lines if line)
        )

        details = []

        if observation.error:
            details.append("Error: " + str(observation.error))

        details.extend(str(warning) for warning in observation.warnings)

        if details:
            text = "\n".join(details)
            self.preview_diagnostics.setPlainText(text)

            label = (
                "Inspection error"
                if observation.error
                else f"{len(observation.warnings)} inspection warning"
                     + ("s" if len(observation.warnings) != 1 else "")
            )

            self.diagnostics_toggle.setText(label)
            self.diagnostics_toggle.show()
            self.diagnostics_toggle.setChecked(
                self.field.currentData() == "diagnostics"
            )

            self.selected_path.setToolTip(path + "\n\n" + text)

    def toggle_diagnostics(self, expanded):
        self.diagnostics_toggle.setArrowType(
            Qt.DownArrow if expanded else Qt.RightArrow
        )
        self.preview_diagnostics.setVisible(expanded)

    def export_report(self):
        if (
            self.statistics is None or self.worker is not None
            or not getattr(self, "inspection_complete", True)
        ):
            return

        filename, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export Image Statistics report",
            str(Path.home() / "image-statistics.html"),
            "HTML report (*.html);;JSON report (*.json)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )

        if not filename:
            return

        target = Path(filename)

        if not target.suffix:
            target = target.with_suffix(
                ".json" if "JSON" in selected_filter else ".html"
            )

        if target.suffix.casefold() not in (".json", ".html"):
            QMessageBox.warning(
                self, tr("Export report"), tr("Choose an HTML or JSON report.")
            )
            return

        if os.path.lexists(target):
            QMessageBox.warning(
                self, tr("Export report"),
                tr(
                    "A file already exists at this destination. "
                    "Choose another filename."
                )
            )
            return

        try:
            approved_target = physical_target_key(target)
        except OSError as exc:
            QMessageBox.warning(self, tr("Export report"), str(exc))
            return

        answer = QMessageBox.question(
            self,
            tr("Export report"),
            tr(
                "The report includes image paths, recorded locations, "
                "and camera metadata. Export to the following file?\n\n{target}"
            ).format(target=target),
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )

        if answer != QMessageBox.Yes:
            return

        statistics = self.statistics
        geography = self.geography
        chronology = self.chronology
        gpx = self.gpx
        excluded = tuple(self.excluded)

        def export():
            document = report_document(
                statistics, geography, chronology, gpx, excluded
            )
            return write_statistics_report(target, document, approved_target=approved_target)

        self.start_analysis(export, self.report_saved)

    def report_saved(self, target):
        if not self.closing:
            QMessageBox.information(
                self, tr("Export report"),
                tr("Report saved:\n{target}").format(target=target)
            )

    def update_related_actions(self, field):
        keys = FIELD_ACTIONS.get(field, ())

        for key, button in self.context_buttons.items():
            button.setVisible(key in keys)

    def launch_related_action(self, key):
        label, icon, script, arguments = CONTEXT_ACTIONS[key]

        self.launch_image_browser(
            script,
            arguments,
            label.rstrip("…"),
        )

    def selected_image_paths(self):
        rows = self.images.selectionModel().selectedRows()

        return tuple(
            path
            for index in rows
            if (path := self.source_image_path(index))
        )

    def update_browser_button(self, *_):
        self.update_inventory_count()

        available = (
            bool(self.selected_image_paths())
            and self.worker is None
            and not self.closing
        )

        self.open_browser.setEnabled(available)
        self.open_gps_button.setEnabled(available)
        self.open_journey_button.setEnabled(available)
        self.open_health_button.setEnabled(available)
        for button in self.context_buttons.values():
            button.setEnabled(available)

    def image_context_menu(self, point):
        index = self.images.indexAt(point)

        if not index.isValid():
            return

        selection = self.images.selectionModel()

        if not selection.isRowSelected(index.row(), QModelIndex()):
            self.images.setCurrentIndex(index)
            self.images.selectRow(index.row())

        menu = QMenu(self)

        metadata = menu.addAction(
            self.open_browser.icon(),
            self.open_browser.text(),
        )

        gps = menu.addAction(
            self.open_gps_button.icon(),
            self.open_gps_button.text(),
        )

        metadata.setEnabled(self.open_browser.isEnabled())
        gps.setEnabled(self.open_gps_button.isEnabled())

        metadata.triggered.connect(self.open_metadata)
        gps.triggered.connect(self.open_gps)

        journey = menu.addAction(
            QIcon.fromTheme("globe"),
            "Image journey map…",
        )

        journey.setEnabled(self.open_journey_button.isEnabled())
        journey.triggered.connect(self.open_journey_map)

        health = menu.addAction(
            self.open_health_button.icon(),
            self.open_health_button.text(),
        )
        health.setEnabled(self.open_health_button.isEnabled())
        health.triggered.connect(
            lambda: self.launch_related_action("health")
        )


        related = FIELD_ACTIONS.get(
            self.field.currentData(), ()
        )

        if related:
            menu.addSeparator()

            for key in related:
                label, icon, script, arguments = CONTEXT_ACTIONS[key]

                action = menu.addAction(
                    QIcon.fromTheme(icon),
                    label,
                )

                action.setEnabled(
                    self.context_buttons[key].isEnabled()
                )

                action.triggered.connect(
                    lambda checked=False, selected=key:
                        self.launch_related_action(selected)
                )

        menu.exec(self.images.viewport().mapToGlobal(point))

    def launch_image_browser(self, script, mode, title):
        paths = self.selected_image_paths()

        if not paths or self.worker is not None or self.closing:
            return

        launch_collection_application(
            self, script, mode, paths, title
        )

    def open_metadata(self):
        self.launch_image_browser(
            "kim_metadata_launch.py",
            "browser",
            "Metadata Browser",
        )

    def open_journey_map(self):
        if (
            self.statistics is None
            or self.worker is not None
            or self.closing
        ):
            return

        from kim_journey_dialog import JourneyWindow

        paths = self.selected_image_paths()

        if not paths:
            return

        observations = tuple(
            self.statistics.observations[path]
            for path in paths
            if path in self.statistics.observations
        )

        window = JourneyWindow(
            paths,
            observations=observations,
        )

        self.journey_windows = [
            item
            for item in getattr(self, "journey_windows", ())
            if item.isVisible()
        ]

        self.journey_windows.append(window)

        window.show()

    def open_gps(self):
        self.launch_image_browser(
            "kim_location_dialog.py",
            "report",
            "GPS Browser",
        )

    preview_idle = preview_idle

    def closeEvent(self, event):
        self.closing = True
        self.preview.stop()

        if self.worker is not None:
            self.worker.cancelled.set()

        if self.worker is not None or self.preview.worker is not None:
            self.summary.setText(tr("Cancelling background work…"))
            self.close_button.setEnabled(False)
            event.ignore()
            return

        size = (
            self.normalGeometry().size()
            if self.isMaximized()
            else self.size()
        )

        if size.isValid():
            self.settings.setValue("windowV3/geometry", size)

        self.settings.setValue("workspaceV4", self.workspace.sizes())
        self.settings.setValue("analysisV5", self.splitter.sizes())
        self.settings.setValue("imagesV5", self.image_splitter.sizes())
        super().closeEvent(event)


def main(argv=None):
    from kim_selection import expand_selection_arguments, qualify_arguments

    args = expand_selection_arguments(sys.argv[1:] if argv is None else argv)

    if args[:1] == ["--"]:
        args = args[1:]

    qualified = qualify_arguments("checkextensions", ["--", *args])

    if qualified is None:
        return 0

    app = QApplication.instance()
    owns_app = app is None

    if owns_app:
        app = QApplication(sys.argv[:1])
        if _kimng_gui_trace_started is not None:
            from kim_trace_qt import install_gui_trace
            install_gui_trace(app, _kimng_gui_trace_started)

    app.setApplicationName("KIMng Image Statistics")
    app.setOrganizationName("KIMng")

    window = StatisticsWindow(qualified[1:])
    window.show()

    return app.exec() if owns_app else 0


if __name__ == "__main__":
    raise SystemExit(main())
