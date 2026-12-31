"""Native read-only Image Journey Map application."""

from kim_translation import tr, trn
from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()


from pathlib import Path
from collections import OrderedDict
import sys
from time import monotonic

from PySide6.QtCore import (
    Qt,
    QTimer,
    QSettings,
    QSize,
    QModelIndex,
    QItemSelectionModel,
    QDate,
)
from PySide6.QtGui import (
    QIcon,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QComboBox,
    QCheckBox,
    QLineEdit,
    QSlider,
    QSplitter,
    QHeaderView,
    QAbstractItemView,
    QDialogButtonBox,
    QMenu,
    QFrame,
    QToolButton,
    QPlainTextEdit,
    QDateEdit,
    QFileDialog,
)

from kim_collection_ui import (
    launch_collection_application,
    prepare_collection_inspection,
    start_collection_worker,
    finish_collection_worker,
    preview_idle,
    AnalysisWorker,
    TableModel,
    InventoryProxy,
    make_table,
    camera_text,
    inspect_collection_observations,
    build_inspection_page,
    update_elapsed,
    inspection_progress,
)
from kim_dialog_buttons import style_button
from kim_review_ui import restore_review_geometry, restore_splitter
from kim_metadata_sources import MetadataSourcePreferences
from kim_photo_selection import PhotoPreview, read_thumbnail
from kim_review_ui import InventoryThumbnailScheduler
from kim_process import identity
from kim_statistics import chronological_statistics
from kim_location_ui import (
    preferred_units, position_text, height, distance,
    LocationInspector, ElidedImageLabel, open_camera_map,
)
from kim_journey import (
    JourneyCollection,
    timeline_coordinates,
    inspect_journey_track,
    qualified_camera_direction,
    elevation_display_bins,
)
from kim_journey_map import JourneyMap, ProjectedRoute
from kim_journey_widgets import ElevationProfile, CaptureTimeline


def inspect_journey(
    inputs, priority, progress=None, *, partial=None, observations=None,
):
    reusable = []
    excluded = []
    targets = inputs

    if observations is not None:
        from kim_statistics import partition_reusable_observations

        reusable, targets = partition_reusable_observations(
            inputs, observations, priority=priority, progress=progress,
        )
        if not targets:
            if progress:
                progress(0, 0, "Preparing image journey")
            return JourneyCollection(reusable)

    inspected_obs, inspected_excluded = inspect_collection_observations(
        targets, priority, progress,
        snapshot=(
            lambda admitted, skipped: partial(
                JourneyCollection([*reusable, *admitted], skipped)
            )
        ) if partial is not None else None,
    )

    if progress:
        progress(0, 0, "Preparing image journey")

    return JourneyCollection([*reusable, *inspected_obs], [*excluded, *inspected_excluded])



def prepare_journey_track(path):
    """Prepare GPX inspection and display geometry in one worker."""
    result = inspect_journey_track(path)

    result["projected"] = ProjectedRoute.from_segments(
        result["segments"]
    )

    result["elevation_display"] = elevation_display_bins(
        result["elevation"], 1024
    )

    return result








from PySide6.QtWidgets import QSpinBox
from kim_journey import match_capture_to_track


class JourneyInventoryModel(TableModel):
    def inventory_rows_reordered(self):
        self.source_rows = {
            row[-1]: index
            for index, row in enumerate(self.rows)
        }


    def __init__(self, headers, parent=None):
        self.source_rows = {}
        super().__init__(headers, parent)

        self.thumbnails = OrderedDict()
        self.thumbnail_mode = False
        self.thumbnail_limit = 256

    def data(self, index, role=Qt.DisplayRole):
        if (
            role == Qt.DecorationRole
            and index.isValid()
            and index.column() == 0
            and self.thumbnail_mode
        ):
            path = self.rows[index.row()][-1]
            pixmap = self.thumbnails.get(path)

            if pixmap is not None:
                self.thumbnails.move_to_end(path)
                return QIcon(pixmap)

            return QIcon.fromTheme("image-x-generic")

        return super().data(index, role)


class JourneyWindow(QMainWindow):
    update_elapsed = update_elapsed
    inspection_progress = inspection_progress

    def __init__(self, inputs, *, observations=None):
        super().__init__()

        self.inputs = tuple(inputs)
        self.journey = None
        self.worker = None
        self.closing = False
        self.updating = False
        self.filtered = ()
        self.marker_paths = None
        self.timeline_paths = ()
        self.timeline_indexes = {}
        self.camera_keys = [None]
        self.area_filter = None
        self.gpx_data = None
        self.gpx_worker = None
        self.track_match_cache = {}

        self.settings = QSettings("KIMng", "ImageJourneyMap")
        self.setWindowTitle(tr("KIMng - Image journey map"))

        central = QWidget(self)
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setSpacing(8)

        self.summary = QLabel(tr("Preparing image inspection…"))
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.PlainText)

        build_inspection_page(
            self, layout,
            icon_name="globe",
            description=(
                "Reading capture dates and image locations.\n"
                "Original images will not be modified."
            ),
        )

        self.workspace = QWidget()
        workspace_layout = QVBoxLayout(self.workspace)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.workspace, 1)
        self.workspace.hide()

        self.metrics = {}
        self.metric_panels = []

        metric_layout = QHBoxLayout()
        metric_layout.setSpacing(8)

        for key, label in (
            ("images", "Images"),
            ("mapped", "Mapped"),
            ("unmapped", "Without coordinates"),
            ("outside", "Outside map coverage"),
            ("failed", "Inspection failures"),
            ("excluded", "Excluded"),
        ):
            from kim_ui import MetricTile

            icons = {
                "images": "view-list-images",
                "mapped": "mark-location",
                "unmapped": "globe",
                "outside": "map-globe",
                "failed": "dialog-warning",
                "excluded": "list-remove",
            }

            panel = MetricTile(label, icons[key])
            panel.set_value("0")

            self.metrics[key] = panel.value
            self.metric_panels.append(panel)
            metric_layout.addWidget(panel, 1)

        workspace_layout.addLayout(metric_layout)

        self.build_filters(workspace_layout)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        workspace_layout.addWidget(self.splitter, 1)

        map_panel = QWidget()
        map_panel.setMinimumWidth(0)

        map_layout = QVBoxLayout(map_panel)
        map_layout.setContentsMargins(0, 0, 0, 0)

        map_heading = QLabel(tr("Journey map"))
        heading_font = map_heading.font()
        heading_font.setBold(True)
        map_heading.setFont(heading_font)
        map_layout.addWidget(map_heading)

        self.map = JourneyMap(
            map_panel,
            units=preferred_units(),
        )

        self.map.images_selected.connect(self.marker_selected)
        marker_row = QHBoxLayout()
        marker_row.addWidget(QLabel(tr("Map markers:")))

        self.marker_style = QComboBox()

        for label, value in (
            (tr("Image previews"), "previews"),
            (tr("Numbered locations"), "numbered"),
            (tr("Simple markers"), "simple"),
        ):
            self.marker_style.addItem(label, value)

        style = self.settings.value(
            "markerStyle", "previews", type=str
        )

        index = self.marker_style.findData(style)

        self.marker_style.setCurrentIndex(
            index if index >= 0 else 0
        )

        self.map.canvas.set_marker_style(
            self.marker_style.currentData()
        )

        marker_row.addWidget(self.marker_style, 1)
        map_layout.addLayout(marker_row)

        self.marker_style.currentIndexChanged.connect(
            self.change_marker_style
        )

        map_layout.addWidget(self.map, 1)

        self.build_timeline(map_layout)
        self.build_track_panel(map_layout)

        self.inventory_panel = self.build_inventory()
        self.inventory_panel.setMinimumWidth(0)

        self.preview_panel = QWidget()
        self.preview_panel.setMinimumWidth(0)

        preview_layout = QVBoxLayout(self.preview_panel)
        preview_layout.setContentsMargins(0, 0, 0, 0)

        preview_layout.addWidget(self.build_preview(), 1)

        self.map_panel = map_panel

        self.splitter.addWidget(self.inventory_panel)
        self.splitter.addWidget(self.preview_panel)
        self.splitter.addWidget(self.map_panel)

        for index in range(3):
            self.splitter.setStretchFactor(index, 1)

        self.splitter.setHandleWidth(7)

        footer = QHBoxLayout()

        self.refresh_button = QPushButton(
            QIcon.fromTheme("view-refresh"),
            tr("Refresh journey"),
        )

        self.refresh_button.clicked.connect(self.begin_inspection)
        footer.addWidget(self.refresh_button)

        self.export_geography_button = QPushButton(
            QIcon.fromTheme("document-export"),
            tr("Export geographic data…"),
        )

        self.export_geography_button.clicked.connect(
            self.export_geographic_data
        )

        footer.addWidget(self.export_geography_button)

        self.journey_report_button = QPushButton(
            QIcon.fromTheme("document-export"),
            tr("Create journey report…"),
        )

        self.journey_report_button.clicked.connect(
            lambda: self.export_geographic_data(website=True)
        )

        footer.addWidget(self.journey_report_button)

        self.photo_story_button = QPushButton(
            QIcon.fromTheme("document-new"),
            tr("Create Photo Story…"),
        )

        self.photo_story_button.clicked.connect(
            self.create_photo_story
        )

        footer.addWidget(self.photo_story_button)




        footer.addStretch()

        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.buttons.rejected.connect(self.close)
        footer.addWidget(self.buttons)
        layout.addLayout(footer)

        available = self.screen().availableGeometry()

        self.setMinimumSize(
            min(1100, available.width() - 32),
            min(720, available.height() - 64),
        )

        restore_review_geometry(
            self,
            self.settings,
            (
                min(1700, round(available.width() * .88)),
                min(1100, round(available.height() * .88)),
            ),
        )

        restore_splitter(
            self.splitter, self.settings,
            "workspaceV3", [230, 370, 400],
        )

        if observations is None:
            self.begin_inspection()
        else:
            snapshot = tuple(observations)
            QTimer.singleShot(
                0,
                lambda: self.begin_inspection(observations=snapshot),
            )

    def build_filters(self, layout):
        row = QHBoxLayout()

        row.addWidget(QLabel(tr("Camera:")))
        self.camera_filter = QComboBox()
        self.camera_filter.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.camera_filter.setMinimumContentsLength(18)
        self.camera_filter.setMaximumWidth(360)
        row.addWidget(self.camera_filter)

        row.addWidget(QLabel(tr("Capture date:")))
        self.date_filter = QComboBox()
        self.date_filter.setMinimumContentsLength(12)
        self.date_filter.setMaximumWidth(190)
        row.addWidget(self.date_filter)

        self.location_filter = QComboBox()

        for label, key in (
            (tr("All images"), "all"),
            (tr("Mapped images"), "mapped"),
            (tr("Without GPS coordinates"), "unmapped"),
            (tr("Outside map coverage"), "outside"),
        ):
            self.location_filter.addItem(label, key)

        row.addWidget(self.location_filter)

        row.addStretch()

        for control in (
            self.camera_filter,
            self.date_filter,
            self.location_filter,
        ):
            control.currentIndexChanged.connect(self.apply_filters)

        layout.addLayout(row)

        dates = QHBoxLayout()

        self.limit_dates = QCheckBox(tr("Date range"))
        dates.addWidget(self.limit_dates)

        self.first_date = QDateEdit()
        self.last_date = QDateEdit()

        for control in (self.first_date, self.last_date):
            control.setCalendarPopup(True)
            control.setDisplayFormat("yyyy-MM-dd")
            control.setEnabled(False)

        self.first_date.setAccessibleName(tr("First capture date"))
        self.last_date.setAccessibleName(tr("Last capture date"))

        dates.addWidget(self.first_date)
        dates.addWidget(QLabel(tr("to")))
        dates.addWidget(self.last_date)

        self.limit_dates.toggled.connect(self.date_range_changed)
        self.first_date.dateChanged.connect(self.date_range_changed)
        self.last_date.dateChanged.connect(self.date_range_changed)

        dates.addSpacing(12)

        self.filter_area = QPushButton(
            QIcon.fromTheme("globe"),
            tr("Filter to visible map area"),
        )
        self.filter_area.setToolTip(
            tr(
                "Filter to the current geographic extent. "
                "Panning the map will not change this filter."
            )
        )
        self.filter_area.clicked.connect(self.filter_visible_area)
        dates.addWidget(self.filter_area)

        self.clear_area = QPushButton(tr("Clear area filter"))
        self.clear_area.clicked.connect(self.clear_area_filter)
        self.clear_area.hide()
        dates.addWidget(self.clear_area)

        dates.addStretch()
        layout.addLayout(dates)

    def date_range_changed(self, *_):
        enabled = self.limit_dates.isChecked()

        self.first_date.setEnabled(enabled)
        self.last_date.setEnabled(enabled)
        self.date_filter.setEnabled(not enabled)

        if self.first_date.date() > self.last_date.date():
            self.first_date.blockSignals(True)
            self.first_date.setDate(self.last_date.date())
            self.first_date.blockSignals(False)

        self.apply_filters()

    def filter_visible_area(self):
        if self.journey is None:
            return

        if not self.map.canvas.has_map_content():
            return

        self.area_filter = self.map.canvas.geographic_viewport()
        self.clear_area.show()
        self.apply_filters(fit=False)

    def clear_area_filter(self):
        self.area_filter = None
        self.clear_area.hide()
        self.apply_filters()

    def build_timeline(self, layout):
        title = QLabel(tr("Capture timeline"))
        font = title.font()
        font.setBold(True)
        title.setFont(font)
        layout.addWidget(title)

        self.activity = CaptureTimeline(self)
        self.activity.capture_selected.connect(
            self.choose_timeline_capture
        )
        layout.addWidget(self.activity)

        row = QHBoxLayout()

        self.first_button = QPushButton(
            QIcon.fromTheme("go-first"), ""
        )
        self.first_button.setToolTip(tr("First capture"))
        self.first_button.clicked.connect(
            lambda: self.choose_timeline_capture(0)
        )
        row.addWidget(self.first_button)

        self.previous_button = QPushButton(
            QIcon.fromTheme("go-previous"), ""
        )
        self.previous_button.setToolTip(tr("Previous capture"))
        self.previous_button.clicked.connect(
            lambda: self.choose_timeline_capture(max(0, self.timeline.value() - 1))
        )
        row.addWidget(self.previous_button)

        self.timeline = QSlider(Qt.Horizontal)
        self.timeline.setAccessibleName(tr("Capture timeline"))
        self.timeline.setRange(0, 0)
        self.timeline.valueChanged.connect(self.timeline_changed)
        self.timeline.hide()
        row.addStretch(1)

        self.next_button = QPushButton(
            QIcon.fromTheme("go-next"), ""
        )
        self.next_button.setToolTip(tr("Next capture"))
        self.next_button.clicked.connect(
            lambda: self.choose_timeline_capture(min(self.timeline.maximum(), self.timeline.value() + 1))
        )
        row.addWidget(self.next_button)

        self.last_button = QPushButton(
            QIcon.fromTheme("go-last"), ""
        )
        self.last_button.setToolTip(tr("Last capture"))
        self.last_button.clicked.connect(
            lambda: self.choose_timeline_capture(
                self.timeline.maximum()
            )
        )
        row.addWidget(self.last_button)

        self.clock_filter = QComboBox()
        self.clock_filter.addItem(tr("UTC timeline"), True)
        self.clock_filter.addItem(tr("Camera timeline"), False)
        self.clock_filter.currentIndexChanged.connect(
            self.rebuild_timeline
        )
        row.addWidget(self.clock_filter)

        layout.addLayout(row)

        self.timeline_label = QLabel(tr("No qualified capture dates"))
        self.timeline_label.setWordWrap(True)
        self.timeline_label.setTextFormat(Qt.PlainText)
        layout.addWidget(self.timeline_label)

    def build_track_panel(self, layout):
        row = QHBoxLayout()

        self.load_track_button = QPushButton(
            QIcon.fromTheme("document-open"),
            tr("Open GPX track…"),
        )
        self.load_track_button.clicked.connect(
            self.choose_gpx_track
        )
        row.addWidget(self.load_track_button)

        self.remove_track_button = QPushButton(tr("Remove track"))
        self.remove_track_button.clicked.connect(
            self.remove_gpx_track
        )
        self.remove_track_button.setEnabled(False)
        row.addWidget(self.remove_track_button)

        self.track_visible = QCheckBox(tr("Show GPX track"))
        self.track_visible.setChecked(True)
        self.track_visible.setEnabled(False)
        self.track_visible.toggled.connect(
            self.map.canvas.set_track_visible
        )
        row.addWidget(self.track_visible)

        self.direction_visible = QCheckBox(tr("Camera direction"))
        self.direction_visible.setToolTip(
            tr(
                "Show recorded true-north camera bearings on individual "
                "markers. Magnetic bearings appear in image details only."
            )
        )
        self.direction_visible.toggled.connect(
            self.map.canvas.set_directions_visible
        )
        row.addWidget(self.direction_visible)

        row.addStretch()
        layout.addLayout(row)

        self.track_summary = QLabel()
        self.track_summary.setWordWrap(True)
        self.track_summary.setTextFormat(Qt.PlainText)
        self.track_summary.hide()
        layout.addWidget(self.track_summary)

        self.elevation_toggle = QToolButton()
        self.elevation_toggle.setText(tr("Elevation profile"))
        self.elevation_toggle.setCheckable(True)
        self.elevation_toggle.setArrowType(Qt.RightArrow)
        self.elevation_toggle.setToolButtonStyle(
            Qt.ToolButtonTextBesideIcon
        )
        self.elevation_toggle.hide()
        layout.addWidget(self.elevation_toggle)

        self.elevation = ElevationProfile(self)
        self.elevation.hide()
        layout.addWidget(self.elevation)

        self.elevation_toggle.toggled.connect(
            self.toggle_elevation
        )

        sync_row = QHBoxLayout()

        self.track_sync = QCheckBox(tr("Match capture to track"))
        self.track_sync.setEnabled(False)
        self.track_sync.setToolTip(
            tr(
                "Compare qualified capture time with the GPX track. "
                "This does not assign or modify GPS metadata."
            )
        )
        self.track_sync.toggled.connect(
            self.update_track_match
        )
        sync_row.addWidget(self.track_sync)

        self.track_gap = QSpinBox()
        self.track_gap.setRange(0, 86400)
        self.track_gap.setValue(300)
        self.track_gap.setSuffix(" s")
        self.track_gap.setAccessibleName(
            tr("Maximum GPX interpolation gap")
        )
        self.track_gap.setToolTip(
            tr(
                "Maximum permitted interval between recorded fixes. "
                "Zero permits exact timestamps only."
            )
        )
        self.track_gap.valueChanged.connect(
            self.update_track_match
        )

        sync_row.addWidget(QLabel(tr("Maximum gap:")))
        sync_row.addWidget(self.track_gap)

        self.center_track_match = QPushButton(
            QIcon.fromTheme("mark-location"),
            tr("Center on track match"),
        )
        self.center_track_match.setEnabled(False)
        self.center_track_match.clicked.connect(
            self.map.canvas.focus_track_match
        )

        sync_row.addWidget(self.center_track_match)
        sync_row.addStretch()

        layout.addLayout(sync_row)

        self.track_match_label = QLabel()
        self.track_match_label.setWordWrap(True)
        self.track_match_label.setTextFormat(Qt.PlainText)
        self.track_match_label.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )
        self.track_match_label.hide()

        layout.addWidget(self.track_match_label)

    def update_track_match(self, *_):
        if not hasattr(self, "track_sync"):
            return

        self.map.canvas.set_track_match(None)
        self.center_track_match.setEnabled(False)
        self.track_match_label.clear()

        if (
            self.gpx_data is None
            or not self.track_sync.isChecked()
            or self.journey is None
            or self.closing
        ):
            self.track_match_label.hide()
            return

        path = self.path_at(
            self.images.currentIndex()
        )

        if not path:
            self.track_match_label.hide()
            return

        observation = self.journey.observations.get(path)
        gap = self.track_gap.value()

        key = (path, gap)

        if key not in self.track_match_cache:
            if len(self.track_match_cache) >= 512:
                self.track_match_cache.clear()

            self.track_match_cache[key] = match_capture_to_track(
                observation,
                self.gpx_data["track"],
                gap,
            )

        match, problem = self.track_match_cache[key]

        self.track_match_label.show()

        if match is None:
            self.track_match_label.setText(
                "Track match unavailable: " + problem
            )
            return

        self.map.canvas.set_track_match(
            match["position"]
        )

        self.center_track_match.setEnabled(True)

        text = (
            "Matched track position: "
            + position_text(match["position"])
            + "  |  "
            + match["gap"]
        )

        self.track_match_label.setText(text)

        self.track_match_label.setToolTip(
            text
            + "\nTrack segment: "
            + match["segment"]
            + "\nRecorded fixes: "
            + match["fixes"]
            + "\nStored image coordinates remain unchanged."
        )

    def toggle_elevation(self, expanded):
        self.elevation_toggle.setArrowType(
            Qt.DownArrow if expanded else Qt.RightArrow
        )
        self.elevation.setVisible(
            expanded and self.gpx_data is not None
        )

    def choose_gpx_track(self):
        if self.gpx_worker is not None or self.closing:
            return

        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open GPX track",
            "",
            "GPX tracks (*.gpx);;All files (*)",
        )

        if path:
            self.load_gpx_track(path)

    def load_gpx_track(self, path):
        if self.gpx_worker is not None or self.closing:
            return

        self.load_track_button.setEnabled(False)
        self.remove_track_button.setEnabled(False)
        self.track_summary.setText(tr("Reading GPX track…"))
        self.track_summary.show()

        worker = AnalysisWorker(
            lambda: prepare_journey_track(path),
            self,
        )

        self.gpx_worker = worker
        worker.ready.connect(self.gpx_track_ready)
        worker.failed.connect(self.gpx_track_failed)
        worker.finished.connect(self.gpx_track_finished)
        worker.start()

    def gpx_track_ready(self, result):
        if self.closing:
            return

        self.gpx_data = result
        self.track_match_cache.clear()
        self.track_sync.setEnabled(True)
        statistics = result["statistics"]

        self.map.canvas.set_track(
            result["segments"],
            projected=result["projected"],
        )

        self.track_visible.setEnabled(True)
        self.track_visible.setChecked(True)
        self.map.canvas.set_track_visible(True)

        self.track_summary.setText(
            f"{Path(statistics['path']).name}  |  "
            f"{statistics['points']:,} points  |  "
            f"{statistics['segments']:,} segments  |  "
            + distance(
                statistics["distance_metres"],
                self.map.canvas.units,
            )
            + (
                f"  |  {statistics['invalid_points']:,} invalid fixes excluded"
                if statistics["invalid_points"] else ""
            )
        )

        self.track_summary.setToolTip(
            str(statistics["path"])
        )

        self.elevation.set_track(
            result["elevation"],
            self.map.canvas.units,
            prepared=result["elevation_display"],
        )

        self.elevation_toggle.setVisible(
            bool(statistics["altitude_count"])
        )

        self.toggle_elevation(
            self.elevation_toggle.isChecked()
            and bool(statistics["altitude_count"])
        )
        self.map.update_status()
        self.update_track_match()

    def gpx_track_failed(self, message):
        if not self.closing:
            self.track_summary.setText(
                "Could not read GPX track: " + message
            )

    def gpx_track_finished(self):
        worker = self.gpx_worker
        self.gpx_worker = None

        if worker is not None:
            worker.wait()
            worker.deleteLater()

        if self.closing:
            QTimer.singleShot(0, self.close)
            return

        self.load_track_button.setEnabled(True)
        self.remove_track_button.setEnabled(
            self.gpx_data is not None
        )

    def remove_gpx_track(self):
        if self.gpx_worker is not None:
            return

        self.gpx_data = None
        self.track_match_cache.clear()
        self.track_sync.setChecked(False)
        self.track_sync.setEnabled(False)
        self.map.canvas.set_track(())
        self.update_track_match()
        self.map.update_status()
        self.track_visible.setEnabled(False)
        self.remove_track_button.setEnabled(False)
        self.track_summary.hide()
        self.elevation_toggle.hide()
        self.elevation_toggle.setChecked(False)
        self.elevation.set_track(
            (), self.map.canvas.units
        )
        self.elevation.hide()

    def build_inventory(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)

        heading = QHBoxLayout()

        self.inventory_heading = QLabel(tr("Images"))
        heading.addWidget(self.inventory_heading, 1)

        self.clear_marker = QPushButton(tr("Show all images"))
        self.clear_marker.setToolTip(
            tr("Clear marker selection while retaining active filters")
        )
        self.clear_marker.clicked.connect(self.clear_marker_selection)
        self.clear_marker.hide()
        heading.addWidget(self.clear_marker)

        layout.addLayout(heading)

        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search images…"))
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName(tr("Search image inventory"))
        layout.addWidget(self.search)

        self.thumbnail_toggle = QCheckBox(tr("Show thumbnails"))
        self.thumbnail_toggle.setToolTip(
            tr("Show image thumbnails beside filenames")
        )
        layout.addWidget(self.thumbnail_toggle)

        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(120)
        self.search_timer.timeout.connect(self.apply_search)

        self.search.textChanged.connect(
            lambda _: self.search_timer.start()
        )

        self.model = JourneyInventoryModel((
            "Image", "Camera", "Capture date", "Location",
        ), self)

        self.proxy = InventoryProxy(self)
        self.proxy.setSourceModel(self.model)

        self.images = make_table(self.model, self)
        self.images.setModel(self.proxy)

        self.images.setSelectionMode(
            QAbstractItemView.ExtendedSelection
        )
        self.images.setSortingEnabled(True)
        self.images.sortByColumn(2, Qt.AscendingOrder)

        header = self.images.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)

        em = self.images.fontMetrics().horizontalAdvance("M")

        self.images.setColumnWidth(1, 12 * em)
        self.images.setColumnWidth(2, 15 * em)
        self.images.setColumnWidth(3, 14 * em)

        self.images.selectionModel().currentChanged.connect(
            self.image_selected
        )

        self.images.selectionModel().selectionChanged.connect(
            self.selection_changed
        )

        self.images.setContextMenuPolicy(Qt.CustomContextMenu)
        self.images.customContextMenuRequested.connect(
            self.image_context_menu
        )

        layout.addWidget(self.images, 1)

        self.compact_row_height = (
            self.images.verticalHeader().defaultSectionSize()
        )

        self.map_thumbnail_timer = QTimer(self)
        self.map_thumbnail_timer.setSingleShot(True)
        self.map_thumbnail_timer.setInterval(100)

        self.thumbnail_scheduler = InventoryThumbnailScheduler(
            self.images,
            self,
            key_fn=self.thumbnail_key,
            render_fn=self.render_thumbnail,
            apply_fn=self.apply_thumbnail,
            extra_apply_fn=self.apply_thumbnail,
            extra_keys_fn=self.map_thumbnail_candidates,
            table_enabled_fn=lambda: (
                self.thumbnail_toggle.isChecked()
                and self.images.isVisible()
            ),
            is_eligible_fn=lambda: (
                not self.closing
                and self.worker is None
                and (
                    self.thumbnail_toggle.isChecked()
                    or (
                        self.map.canvas.marker_style == "previews"
                        and self.map.isVisible()
                    )
                )
            ),
        )

        self.map_thumbnail_timer.timeout.connect(
            self.thumbnail_scheduler.resume
        )

        self.map.canvas.thumbnail_schedule = (
            self.map_thumbnail_timer.start
        )

        self.map.canvas.thumbnail_lookup = (
            self.model.thumbnails.get
        )

        self.thumbnail_toggle.toggled.connect(
            self.set_thumbnail_mode
        )

        self.proxy.layoutChanged.connect(
            self.thumbnail_scheduler.schedule
        )
        self.proxy.rowsInserted.connect(
            self.thumbnail_scheduler.schedule
        )
        self.proxy.rowsRemoved.connect(
            self.thumbnail_scheduler.schedule
        )

        self.inventory_count = QLabel()
        layout.addWidget(self.inventory_count)

        self.directory_label = QLabel()
        self.directory_label.setTextFormat(Qt.PlainText)
        self.directory_label.setWordWrap(True)
        self.directory_label.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )
        layout.addWidget(self.directory_label)

        actions = QHBoxLayout()

        self.browser_actions = []

        for label, icon, script, mode in (
            (
                "Metadata Browser…", "document-preview",
                "kim_metadata_launch.py", "browser",
            ),
            (
                "GPS Browser…", "globe",
                "kim_location_dialog.py", "report",
            ),
            (
                "Image statistics…", "view-statistics",
                "kim_metadata_launch.py", "statistics",
            ),
            (
                "Check image health…", "document-properties",
                "kim_extensions_dialog.py", "--integrity",
            ),
        ):
            button = QPushButton(QIcon.fromTheme(icon), label)

            button.clicked.connect(
                lambda checked=False, s=script, m=mode, t=label:
                    self.launch_browser(s, m, t)
            )

            button.setEnabled(False)
            self.browser_actions.append((button, script, mode, label))
            actions.addWidget(button)

        actions.addStretch()
        layout.addLayout(actions)

        self.center_image = QPushButton(
            QIcon.fromTheme("mark-location"),
            tr("Center on selected image"),
        )
        self.center_image.hide()
        self.center_image.setEnabled(False)
        self.center_image.clicked.connect(
            lambda: self.map.focus_image(
                self.path_at(self.images.currentIndex())
            )
        )
        layout.addWidget(self.center_image)

        self.images.clicked.connect(self.focus_inventory_image)
        return panel

    def change_marker_style(self, *_):
        style = self.marker_style.currentData()
        self.settings.setValue("markerStyle", style)
        self.map.canvas.set_marker_style(style)

        if hasattr(self, "thumbnail_scheduler"):
            self.thumbnail_scheduler.resume()

    def map_thumbnail_candidates(self):
        if (
            self.closing
            or self.worker is not None
            or not self.map.isVisible()
            or self.map.canvas.marker_style != "previews"
        ):
            return ()

        return self.map.canvas.thumbnail_paths

    def thumbnail_key(self, index):
        if not index.isValid():
            return None

        return self.path_at(
            self.proxy.index(index.row(), 0)
        )

    @staticmethod
    def render_thumbnail(path, _payload):
        return read_thumbnail(
            path, QSize(128, 96), allow_upscale=False
        )

    def apply_thumbnail(self, path, index, result, error):
        if error or not result:
            return True

        if self.closing or self.worker is not None:
            return False

        image, stamp = result

        try:
            valid = stamp is not None and identity(path) == stamp
        except (OSError, ValueError):
            valid = False

        if not valid or image.isNull():
            return True

        if (
            self.journey is None
            or path not in self.journey.observations
        ):
            return False

        cache = self.model.thumbnails
        cache[path] = QPixmap.fromImage(image)
        cache.move_to_end(path)

        evicted = []

        while len(cache) > self.model.thumbnail_limit:
            old, _ = cache.popitem(last=False)
            evicted.append(old)

        if evicted:
            self.thumbnail_scheduler.invalidate(evicted)

        row = self.model.source_rows.get(path)

        if row is not None:
            source = self.model.index(row, 0)

            if source.isValid():
                self.model.dataChanged.emit(
                    source, source, [Qt.DecorationRole]
                )

        if path in self.map.canvas.thumbnail_path_set:
            self.map.canvas.update()

        return True

    def set_thumbnail_mode(self, enabled):
        self.model.thumbnail_mode = enabled

        self.images.setIconSize(
            QSize(128, 96) if enabled else QSize(16, 16)
        )

        self.images.verticalHeader().setDefaultSectionSize(
            104 if enabled else self.compact_row_height
        )

        if enabled:
            self.thumbnail_scheduler.resume()
        else:
            self.thumbnail_scheduler.suspend()

        self.images.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)

        if hasattr(self, "thumbnail_scheduler"):
            self.thumbnail_scheduler.schedule()

    def build_preview(self):
        from PySide6.QtGui import QAction
        from kim_metadata_gps_actions import (
            configure_gps_location_button,
            configure_gps_privacy_button,
            gps_report_action_grid,
        )

        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)

        splitter = QSplitter(Qt.Vertical)
        splitter.setChildrenCollapsible(False)

        photo_panel = QWidget()
        photo_layout = QVBoxLayout(photo_panel)
        photo_layout.setContentsMargins(0, 0, 0, 0)

        self.preview = PhotoPreview(self)
        self.preview.idle.connect(self.preview_idle)
        photo_layout.addWidget(self.preview, 1)

        self.selected_path = ElidedImageLabel()
        font = self.selected_path.font()
        font.setBold(True)
        self.selected_path.setFont(font)
        photo_layout.addWidget(self.selected_path)

        self.gps_map_button = QPushButton(
            QIcon.fromTheme("globe"), tr("Open in Browser")
        )
        self.gps_map_button.clicked.connect(self.open_journey_coordinates)

        self.gps_copy_button = QPushButton(
            QIcon.fromTheme("edit-copy"), tr("Copy Coordinates")
        )
        self.gps_copy_button.clicked.connect(self.copy_journey_coordinates)

        self.gps_edit_button = QPushButton()
        configure_gps_location_button(self.gps_edit_button, False)
        self.gps_edit_button.clicked.connect(
            lambda: self.run_journey_gps("apply")
        )

        self.gps_reduce_action = QAction(
            QIcon.fromTheme("mark-location"),
            "Reduce GPS accuracy…", self,
        )
        self.gps_reduce_action.triggered.connect(
            lambda: self.run_journey_gps("reduce")
        )

        self.gps_remove_action = QAction(
            QIcon.fromTheme("edit-clear"),
            "Remove GPS metadata…", self,
        )
        self.gps_remove_action.triggered.connect(
            lambda: self.run_journey_gps("remove-gps")
        )

        self.gps_privacy_button = QPushButton()

        configure_gps_privacy_button(
            self.gps_privacy_button,
            self.gps_reduce_action,
            self.gps_remove_action,
        )

        action_group = gps_report_action_grid(
            photo_panel,
            self.gps_map_button,
            self.gps_copy_button,
            self.gps_edit_button,
            self.gps_privacy_button,
        )

        photo_layout.addWidget(
            action_group, 0, Qt.AlignHCenter
        )

        for control in (
            self.gps_map_button,
            self.gps_copy_button,
            self.gps_edit_button,
            self.gps_privacy_button,
            self.gps_reduce_action,
            self.gps_remove_action,
        ):
            control.setEnabled(False)

        splitter.addWidget(photo_panel)

        information = QWidget()
        information_layout = QVBoxLayout(information)
        information_layout.setContentsMargins(0, 0, 0, 0)

        self.location_inspector = LocationInspector(
            "Location information", self, visual_metrics=True
        )

        # Journey retains its existing inspection diagnostics, rather than
        # introducing another full-metadata inspection.
        self.location_inspector.metadata_button.hide()

        information_layout.addWidget(self.location_inspector, 1)

        self.diagnostics_toggle = QToolButton()
        self.diagnostics_toggle.setCheckable(True)
        self.diagnostics_toggle.setArrowType(Qt.RightArrow)
        self.diagnostics_toggle.setToolButtonStyle(
            Qt.ToolButtonTextBesideIcon
        )
        self.diagnostics_toggle.hide()

        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setReadOnly(True)
        self.diagnostics.setMaximumHeight(
            self.fontMetrics().lineSpacing() * 6 + 16
        )
        self.diagnostics.hide()

        self.diagnostics_toggle.toggled.connect(
            self.toggle_diagnostics
        )

        information_layout.addWidget(self.diagnostics_toggle)
        information_layout.addWidget(self.diagnostics)

        splitter.addWidget(information)
        splitter.setSizes([360, 240])
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)

        layout.addWidget(splitter, 1)

        return panel

    def set_busy(self, busy):
        self.refresh_button.setEnabled(not busy)

        standard = (
            QDialogButtonBox.Cancel
            if busy else QDialogButtonBox.Close
        )

        self.buttons.setStandardButtons(standard)
        self.close_button = self.buttons.button(standard)

        style_button(
            self.close_button,
            "cancel",
            workflow_colors=True,
        )

        self.selection_changed()

    def begin_inspection(self, *, observations=None):
        if self.worker is not None or self.closing:
            return

        self.map_thumbnail_timer.stop()
        self.thumbnail_scheduler.suspend()
        self.thumbnail_scheduler.reset_inventory()
        self.model.thumbnails.clear()

        self._progressive_journey_presented = False
        prepare_collection_inspection(self)

        priority = MetadataSourcePreferences().priority

        start_collection_worker(
            self,
            lambda progress, partial: inspect_journey(
                self.inputs, priority, progress,
                partial=partial,
                observations=observations,
            ),
            partial=self.partial_inspected,
        )

    def partial_inspected(self, journey):
        worker = self.worker
        try:
            self.inspected(journey, provisional=True)
        finally:
            if worker is not None:
                worker.acknowledge_partial()

    def inspected(self, journey, *, provisional=False):
        if self.closing:
            return

        self.inspection_complete = not provisional

        continuing = self.journey is not None and getattr(
            self, "_progressive_journey_presented", False
        )

        previous_camera = None
        previous_day = None
        previous_location = None
        previous_range = False
        previous_area = None
        previous_markers = None
        previous_selected = ()
        previous_current = ""

        if continuing:
            camera_id = self.camera_filter.currentData()
            if (
                type(camera_id) is int
                and 0 <= camera_id < len(self.camera_keys)
            ):
                previous_camera = self.camera_keys[camera_id]

            previous_day = self.date_filter.currentData()
            previous_location = self.location_filter.currentData()
            previous_range = self.limit_dates.isChecked()
            previous_first = self.first_date.date()
            previous_last = self.last_date.date()
            previous_area = self.area_filter
            previous_markers = self.marker_paths
            previous_selected = self.selected_paths()
            previous_current = self.path_at(self.images.currentIndex())

        self.journey = journey
        self.track_match_cache.clear()

        self.updating = True

        try:
            self.camera_filter.clear()
            self.camera_keys = [None]
            self.camera_filter.addItem(tr("All cameras"), 0)

            for camera, count in sorted(
                journey.cameras.items(),
                key=lambda item: str(item[0]).casefold(),
            ):
                name = camera_text({
                    "make": camera[0],
                    "model": camera[1],
                }) or tr("Unknown camera")

                camera_id = len(self.camera_keys)
                self.camera_keys.append(camera)

                self.camera_filter.addItem(
                    f"{name} ({count:,})", camera_id
                )

            self.date_filter.clear()
            self.date_filter.addItem(tr("All dates"), None)

            for day in sorted(
                day for day in journey.capture_days
                if day is not None
            ):
                self.date_filter.addItem(day, day)

            self.location_filter.setCurrentIndex(
                self.location_filter.findData(
                    "mapped" if journey.points else "all"
                )
            )

            self.limit_dates.setChecked(False)
            self.area_filter = None
            self.clear_area.hide()

            days = sorted(
                day for day in journey.capture_days
                if day is not None
            )

            if days:
                first = QDate.fromString(days[0], "yyyy-MM-dd")
                last = QDate.fromString(days[-1], "yyyy-MM-dd")

                for control in (self.first_date, self.last_date):
                    control.blockSignals(True)
                    control.setDateRange(first, last)

                self.first_date.setDate(first)
                self.last_date.setDate(last)

                for control in (self.first_date, self.last_date):
                    control.blockSignals(False)

            self.limit_dates.setEnabled(bool(days))
            self.first_date.setEnabled(False)
            self.last_date.setEnabled(False)
            self.date_filter.setEnabled(True)

            if continuing:
                if previous_camera in self.camera_keys:
                    self.camera_filter.setCurrentIndex(
                        self.camera_keys.index(previous_camera)
                    )

                day_index = self.date_filter.findData(previous_day)
                if day_index >= 0:
                    self.date_filter.setCurrentIndex(day_index)

                location_index = self.location_filter.findData(
                    previous_location
                )
                if location_index >= 0:
                    self.location_filter.setCurrentIndex(location_index)

                self.area_filter = previous_area
                self.clear_area.setVisible(previous_area is not None)

                if previous_range and days:
                    self.first_date.setDate(previous_first)
                    self.last_date.setDate(previous_last)
                    self.limit_dates.setChecked(True)
                    self.first_date.setEnabled(True)
                    self.last_date.setEnabled(True)

        finally:
            self.updating = False

        for key, value in (
            ("images", journey.total),
            ("mapped", len(journey.points)),
            ("unmapped", len(journey.unmapped)),
            ("outside", len(journey.outside_coverage)),
            ("failed", sum(
                bool(observation.error)
                for observation in journey.observations.values()
            )),
            ("excluded", len(journey.excluded)),
        ):
            self.metrics[key].setText(f"{value:,}")

        if not provisional:
            self.startup_page.hide()
        self.workspace.show()
        self.workspace.setEnabled(True)
        self._snapshot_selection = (
            previous_selected, previous_current
        ) if continuing else None
        self._snapshot_markers = previous_markers

        try:
            self.apply_filters(fit=not continuing)
        finally:
            self._snapshot_selection = None
            self._snapshot_markers = None

        self._progressive_journey_presented = provisional

    def failed(self, message):
        if self.closing:
            return

        self.startup_title.setText(tr("Inspection could not be completed"))
        self.summary.setText(message)
        self.progress.hide()

    def worker_finished(self):
        if not finish_collection_worker(self):
            return

        self.set_busy(False)

        if (
            self.thumbnail_toggle.isChecked()
            or self.map.canvas.marker_style == "previews"
        ):
            self.thumbnail_scheduler.resume()

    def apply_filters(self, *_, fit=True):
        if self.journey is None or self.updating or self.closing:
            return

        day = self.date_filter.currentData()
        camera_id = self.camera_filter.currentData()

        if type(camera_id) is not int:
            return

        if not 0 <= camera_id < len(self.camera_keys):
            return

        if self.limit_dates.isChecked():
            first_day = self.first_date.date().toString(
                "yyyy-MM-dd"
            )
            last_day = self.last_date.date().toString(
                "yyyy-MM-dd"
            )
        else:
            first_day = last_day = day

        paths = self.journey.filtered_paths(
            camera=self.camera_keys[camera_id],
            first_day=first_day,
            last_day=last_day,
            location=self.area_filter,
        )

        mode = self.location_filter.currentData()

        locations = {
            "mapped": self.journey.points,
            "unmapped": self.journey.unmapped,
            "outside": self.journey.outside_coverage,
        }

        if mode in locations:
            paths = tuple(
                path for path in paths
                if path in locations[mode]
            )

        self.filtered = paths
        previous_markers = getattr(self, "_snapshot_markers", None)

        if previous_markers is None:
            self.marker_paths = None
        else:
            available = set(paths)
            self.marker_paths = tuple(
                path for path in previous_markers
                if path in available
            ) or None

        self.map.set_collection(self.journey, paths, fit=fit)
        self.rebuild_inventory()
        self.rebuild_timeline()

    def marker_selected(self, paths):
        if self.updating or self.closing:
            return

        self.marker_paths = tuple(paths)
        self.rebuild_inventory()
        self.rebuild_timeline()

    def clear_marker_selection(self):
        self.marker_paths = None
        self.map.set_highlighted(())
        self.rebuild_inventory()
        self.rebuild_timeline()

    def inventory_paths(self):
        return (
            self.filtered
            if self.marker_paths is None
            else self.marker_paths
        )

    def rebuild_inventory(self):
        paths = self.inventory_paths()
        rows = []

        self.updating = True

        try:
            for path in paths:
                observation = self.journey.observations[path]
                values = observation.values

                if path in self.journey.points:
                    place = ", ".join(
                        str(value)
                        for value in (
                            values.get("city"),
                            values.get("country_name")
                            or values.get("country"),
                        )
                        if value
                    )

                    if values.get("gps_state") == "generalized":
                        location = (
                            f"{place} (reduced precision)"
                            if place else "Reduced GPS precision"
                        )
                    else:
                        location = place or "Mapped"
                elif path in self.journey.outside_coverage:
                    location = "Outside coverage"
                elif observation.error:
                    location = "Inspection failed"
                else:
                    location = {
                        "missing": "No GPS coordinates",
                        "conflict": "Conflicting coordinates",
                        "place-only": "Place information only",
                        "unavailable": "Inspection unavailable",
                    }.get(
                        values.get("gps_state"),
                        "No qualified GPS coordinates",
                    )

                rows.append((
                    Path(path).name,
                    camera_text(values),
                    values.get("capture_date", ""),
                    location,
                    path,
                ))

            self.thumbnail_scheduler.reset_inventory()

            for path in self.model.thumbnails:
                self.thumbnail_scheduler.mark_loaded(path)

            self.model.replace(rows)

            directories = {
                str(Path(path).parent) for path in paths
            }

            self.directory_label.setText(
                "Source: " + next(iter(directories))
                if len(directories) == 1
                else (
                    f"{len(directories):,} source directories"
                    if directories else ""
                )
            )

            self.directory_label.setVisible(bool(directories))

            self.clear_marker.setVisible(
                self.marker_paths is not None
            )

            self.inventory_heading.setText(
                "Images at selected marker"
                if self.marker_paths is not None
                else "Images"
            )

            preserved = getattr(self, "_snapshot_selection", None)

            if preserved is None:
                self.select_first_visible()
            else:
                selected, current = preserved
                selection = self.images.selectionModel()
                selection.clearSelection()

                for path in selected:
                    row = self.model.source_rows.get(path)
                    if row is None:
                        continue

                    index = self.proxy.mapFromSource(
                        self.model.index(row, 0)
                    )

                    if index.isValid():
                        selection.select(
                            index,
                            QItemSelectionModel.Select
                            | QItemSelectionModel.Rows,
                        )

                row = self.model.source_rows.get(current)
                index = (
                    self.proxy.mapFromSource(self.model.index(row, 0))
                    if row is not None else QModelIndex()
                )

                if index.isValid():
                    selection.setCurrentIndex(
                        index, QItemSelectionModel.NoUpdate
                    )
                elif not selection.selectedRows():
                    self.select_first_visible()
                else:
                    selection.setCurrentIndex(
                        selection.selectedRows()[0],
                        QItemSelectionModel.NoUpdate,
                    )

        finally:
            self.updating = False

        current = self.images.currentIndex()
        preserved = getattr(self, "_snapshot_selection", None)

        if preserved is None or self.path_at(current) != preserved[1]:
            self.image_selected(current)
        self.selection_changed()
        self.thumbnail_scheduler.schedule()

    def select_first_visible(self):
        self.images.clearSelection()

        if self.proxy.rowCount():
            index = self.proxy.index(0, 0)
            self.images.setCurrentIndex(index)
            self.images.selectRow(0)
        else:
            self.images.setCurrentIndex(QModelIndex())

    def apply_search(self):
        self.updating = True

        try:
            self.proxy.set_query(self.search.text())

            current = self.images.currentIndex()
            selection = self.images.selectionModel()

            if not current.isValid():
                self.select_first_visible()

            elif not selection.selectedRows():
                selection.setCurrentIndex(
                    current,
                    QItemSelectionModel.ClearAndSelect
                    | QItemSelectionModel.Rows,
                )

        finally:
            self.updating = False

        self.image_selected(self.images.currentIndex())
        self.selection_changed()
        self.rebuild_timeline()
        self.thumbnail_scheduler.schedule()

    def path_at(self, index):
        if not index.isValid():
            return ""

        source = self.proxy.mapToSource(index)

        if not source.isValid():
            return ""

        return self.model.rows[source.row()][-1]

    def selected_paths(self):
        return tuple(
            path
            for index in self.images.selectionModel().selectedRows()
            if (path := self.path_at(index))
        )

    def selection_changed(self, *_):
        if (
            not hasattr(self, "browser_actions")
            or not hasattr(self, "center_image")
        ):
            return

        selected = self.selected_paths()

        self.inventory_count.setText(
            f"{self.proxy.rowCount():,} of "
            f"{len(self.inventory_paths()):,} shown  |  "
            f"{len(selected):,} selected"
        )

        enabled = (
            bool(selected)
            and self.worker is None
            and not self.closing
        )

        for button, _, _, _ in self.browser_actions:
            button.setEnabled(enabled)

        self.center_image.setEnabled(
            enabled and len(selected) == 1
            and self.journey is not None
            and selected[0] in self.journey.points
        )

        self.update_journey_gps_actions()

        if not self.updating:
            self.map.set_highlighted(selected)

    def current_journey_observation(self):
        if self.journey is None or self.closing:
            return None

        path = self.path_at(self.images.currentIndex())
        return self.journey.observations.get(path)

    def update_journey_gps_actions(self):
        if not hasattr(self, "gps_edit_button"):
            return

        from kim_metadata_gps_actions import configure_gps_location_button

        available = (
            self.journey is not None
            and self.worker is None
            and not self.closing
            and not getattr(self, "_gps_action_busy", False)
        )

        selected = self.selected_paths() if available else []

        observations = [
            self.journey.observations[path]
            for path in selected
            if path in self.journey.observations
        ]

        current = self.current_journey_observation()

        has_position = bool(
            available and current and not current.error
            and current.values.get("position") is not None
        )

        editable = any(not item.error for item in observations)

        has_selected_position = any(
            not item.error
            and item.values.get("position") is not None
            for item in observations
        )

        configure_gps_location_button(
            self.gps_edit_button, has_position
        )

        if len(selected) > 1:
            self.gps_edit_button.setText(tr("Add/Edit GPS locations…"))

        self.gps_edit_button.setEnabled(editable)
        self.gps_map_button.setEnabled(has_position)
        self.gps_copy_button.setEnabled(has_position)
        self.gps_reduce_action.setEnabled(has_selected_position)
        self.gps_remove_action.setEnabled(has_selected_position)
        self.gps_privacy_button.setEnabled(has_selected_position)

    def qualified_journey_position(self):
        observation = self.current_journey_observation()

        if (
            observation is None
            or observation.error
            or not observation.is_current()
        ):
            return None

        return observation.values.get("position")

    def copy_journey_coordinates(self):
        position = self.qualified_journey_position()

        if position is not None:
            QApplication.clipboard().setText(
                ", ".join(repr(value) for value in position)
            )

    def open_journey_coordinates(self):
        position = self.qualified_journey_position()

        if position is not None:
            open_camera_map(self, {
                "position": position,
                "categories": {"camera": {"issues": []}},
            })

    def run_journey_gps(self, operation):
        from PySide6.QtWidgets import QMessageBox
        from kim_location_dialog import run_location

        paths = self.selected_paths()

        if (
            not paths or self.closing or self.worker is not None
            or getattr(self, "_gps_action_busy", False)
        ):
            return

        self._gps_action_busy = True
        self.update_journey_gps_actions()

        try:
            if operation == "remove-gps":
                from kim_metadata_workflow import remove_gps_from_images
                remove_gps_from_images(paths)
            else:
                run_location(operation, ["--", *paths])

        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, tr("GPS location tools"), str(exc))

        finally:
            self._gps_action_busy = False

            if not self.closing:
                self.update_journey_gps_actions()

                if self.journey is not None and any(
                    not self.journey.observations[path].is_current()
                    for path in paths
                    if path in self.journey.observations
                ):
                    self.begin_inspection()

    def focus_inventory_image(self, index):
        if (
            self.journey is None
            or self.closing
            or self.updating
        ):
            return

        path = self.path_at(index)

        if path in self.journey.points:
            self.map.canvas.focus_image(path, zoom=13)

    def image_selected(self, index, *_):
        if self.updating or self.journey is None:
            return

        path = self.path_at(index)

        self.preview.set_path(path)
        self.selected_path.set_value(
            Path(path).name if path else "", path
        )
        self.location_inspector.set_summary([])
        self.diagnostics.clear()
        self.diagnostics_toggle.hide()
        self.diagnostics.hide()

        if not path:
            self.update_timeline_label()
            self.update_track_match()
            return

        observation = self.journey.observations[path]
        values = observation.values

        rows = [
            ("GPS location", position_text(values.get("position"))),
        ]

        if camera_text(values):
            rows.append(("Camera", camera_text(values)))

        if values.get("capture_date"):
            rows.append(("Capture date", values["capture_date"]))

        place = ", ".join(
            str(values[key])
            for key in ("city", "state")
            if values.get(key)
        )

        country = values.get("country_name") or values.get("country")

        if country:
            place = ", ".join(filter(None, (place, str(country))))

        if place:
            rows.append(("Recorded location", place))

        if "altitude" in values:
            rows.append((
                "Altitude",
                height(values["altitude"], self.map.canvas.units),
            ))

        bearing = qualified_camera_direction(observation)

        if bearing is not None:
            angle, reference = bearing
            rows.append((
                "Image direction",
                f"{angle:.1f}° {reference} north",
            ))

        state = values.get("gps_state")

        if state == "generalized":
            rows.append(("GPS precision", "Reduced"))

        # Use the already-qualified observation, without another image
        # metadata read or invention of missing location fields.
        summary = {
            "source": path,
            "error": observation.error,
            "location_before": {
                "position": values.get("position"),
                "categories": {
                    "camera": {
                        "issues": ["Conflicting coordinates"]
                            if state == "conflict" else [],
                    },
                },
            } if state != "unavailable" else None,
        }

        self.location_inspector.set_summary(rows, summary)

        messages = list(observation.warnings)

        if observation.error:
            messages.insert(0, observation.error)

        if messages:
            self.diagnostics.setPlainText("\n".join(messages))
            self.diagnostics_toggle.setText(
                f"Inspection details ({len(messages)})"
            )
            self.diagnostics_toggle.show()
            self.toggle_diagnostics(
                self.diagnostics_toggle.isChecked()
            )


        if path in self.timeline_indexes:
            self.timeline.blockSignals(True)
            self.timeline.setValue(self.timeline_indexes[path])
            self.timeline.blockSignals(False)

        self.update_timeline_label()

        # Highlight without unexpectedly changing zoom or viewport.
        self.map.set_highlighted(self.selected_paths())
        self.update_track_match()

    def toggle_diagnostics(self, expanded):
        self.diagnostics_toggle.setArrowType(
            Qt.DownArrow if expanded else Qt.RightArrow
        )
        self.diagnostics.setVisible(
            expanded and bool(self.diagnostics.toPlainText())
        )

    def rebuild_timeline(self, *_):
        if self.journey is None:
            return

        visible_paths = tuple(
            self.path_at(self.proxy.index(row, 0))
            for row in range(self.proxy.rowCount())
        )

        paths = self.journey.chronological_paths(
            visible_paths,
            utc=bool(self.clock_filter.currentData()),
        )

        coordinates = timeline_coordinates(
            self.journey, paths,
            utc=bool(self.clock_filter.currentData()),
        )

        ordered = sorted(
            zip(coordinates, paths),
            key=lambda item: (item[0], item[1]),
        )

        paths = tuple(path for _, path in ordered)

        session_starts = ()

        if self.clock_filter.currentData() and ordered:
            chronology = chronological_statistics(
                [
                    self.journey.observations[path]
                    for path in paths
                ]
            )

            starts = []

            for session in chronology["sessions"]:
                members = session["paths"]

                if members:
                    values = self.journey.observations[
                        members[0]
                    ].values

                    if "capture_utc" in values:
                        starts.append(float(values["capture_utc"]))

            session_starts = tuple(starts)

        self.activity.set_captures(
            tuple(seconds for seconds, _ in ordered),
            session_starts,
        )

        self.timeline_paths = paths
        self.timeline_indexes = {
            path: index for index, path in enumerate(paths)
        }

        self.timeline.blockSignals(True)
        self.timeline.setRange(0, max(0, len(paths) - 1))

        current = self.path_at(self.images.currentIndex())

        self.timeline.setValue(
            self.timeline_indexes.get(current, 0)
        )

        self.timeline.setEnabled(bool(paths))
        self.previous_button.setEnabled(len(paths) > 1)
        self.next_button.setEnabled(len(paths) > 1)
        self.first_button.setEnabled(len(paths) > 1)
        self.last_button.setEnabled(len(paths) > 1)
        self.timeline.blockSignals(False)

        self.update_timeline_label()

    def update_timeline_label(self):
        if not self.timeline_paths:
            self.activity.set_selected(None)
            self.timeline_label.setText(tr("No qualified capture dates"))
            return

        current = self.path_at(self.images.currentIndex())

        if current not in self.timeline_indexes:
            self.activity.set_selected(None)
            self.first_button.setEnabled(True)
            self.last_button.setEnabled(True)
            self.timeline_label.setText(
                f"{len(self.timeline_paths):,} captures available. "
                "Selected image is not in this timeline."
            )
            return

        index = self.timeline_indexes[current]
        self.activity.set_selected(index)
        path = self.timeline_paths[index]
        values = self.journey.observations[path].values

        qualification = (
            "UTC-qualified ordering"
            if self.clock_filter.currentData()
            else "Camera dates, not a verified global chronology"
        )

        self.previous_button.setEnabled(index > 0)
        self.first_button.setEnabled(index > 0)
        self.next_button.setEnabled(
            index < len(self.timeline_paths) - 1
        )
        self.last_button.setEnabled(
            index < len(self.timeline_paths) - 1
        )

        self.timeline_label.setText(
            f"{index + 1:,} of {len(self.timeline_paths):,}  |  "
            f"{values.get('capture_date', Path(path).name)}  |  "
            f"{qualification}"
        )

    def choose_timeline_capture(self, index):
        if self.timeline.value() == index:
            self.timeline_changed(index)
        else:
            self.timeline.setValue(index)

    def timeline_changed(self, index):
        if not 0 <= index < len(self.timeline_paths):
            return

        path = self.timeline_paths[index]
        source_row = self.model.source_rows.get(path)

        if source_row is None:
            return

        proxy_index = self.proxy.mapFromSource(
            self.model.index(source_row, 0)
        )

        if proxy_index.isValid():
            self.images.setCurrentIndex(proxy_index)
            self.images.selectRow(proxy_index.row())
            self.images.scrollTo(proxy_index)

        if proxy_index.isValid():
            self.map.focus_image(path)

        self.update_timeline_label()

    def create_photo_story(self):
        if not getattr(self, "inspection_complete", True):
            return

        if (
            self.journey is None
            or self.worker is not None
            or self.closing
        ):
            return

        from kim_photo_story_dialog import PhotoStoryDialog

        paths = self.selected_paths()

        if not paths:
            paths = self.filtered

        if not paths:
            return

        dialog = PhotoStoryDialog(paths)

        dialog.journey_observations = {
            path: self.journey.observations[path]
            for path in paths
            if path in self.journey.observations
        }

        dialog.journey_options = {
            "show_map": True,
            "show_timeline": True,
            "show_itinerary": True,
            "show_location_captions": True,
        }

        # Reuse inspected observations without implicitly
        # authorizing geographic disclosure.
        dialog.geographic_content_button.setToolTip(
            tr(
                "Journey observations are already available. "
                "Choose which geographic information to publish."
            )
        )

        dialog.exec()
        dialog.deleteLater()

    def export_geographic_data(self, *, website=False):
        if not getattr(self, "inspection_complete", True):
            return

        if (
            self.journey is None
            or self.worker is not None
            or self.gpx_worker is not None
            or self.closing
        ):
            return

        from PySide6.QtWidgets import QDialog
        from kim_journey_export_dialog import GeographicExportDialog

        observations = tuple(
            self.journey.observations[path]
            for path in self.filtered
        )

        track = (
            self.gpx_data["track"]
            if self.gpx_data is not None else None
        )

        dialog = GeographicExportDialog(
            observations,
            self.selected_paths(),
            track,
            self,
            website=website,
        )

        if dialog.exec() == QDialog.DialogCode.Accepted:
            target = dialog.published_path

            if target:
                self.statusBar().showMessage(
                    "Geographic data exported: " + target,
                    12000,
                )

        dialog.deleteLater()

    def launch_browser(self, script, mode, title):
        paths = self.selected_paths()

        if not paths or self.closing or self.worker is not None:
            return

        launch_collection_application(
            self, script, mode, paths, title
        )

    def image_context_menu(self, point):
        index = self.images.indexAt(point)

        if not index.isValid():
            return

        if not self.images.selectionModel().isSelected(index):
            self.images.setCurrentIndex(index)
            self.images.selectRow(index.row())

        menu = QMenu(self)

        focus = menu.addAction("Center map on image")

        path = self.path_at(index)

        focus.setEnabled(
            self.journey is not None
            and path in self.journey.points
        )

        focus.triggered.connect(
            lambda: self.map.focus_image(path)
        )

        menu.addSeparator()

        for button, script, mode, label in self.browser_actions:
            action = menu.addAction(button.icon(), label)
            action.setEnabled(button.isEnabled())

            action.triggered.connect(
                lambda checked=False, s=script, m=mode, t=label:
                    self.launch_browser(s, m, t)
            )

        menu.exec(
            self.images.viewport().mapToGlobal(point)
        )

    preview_idle = preview_idle

    def closeEvent(self, event):
        self.closing = True
        self.map.stop_requests()
        self.search_timer.stop()
        self.elapsed_timer.stop()
        if self.gpx_worker is not None:
            self.gpx_worker.cancelled.set()

        self.map_thumbnail_timer.stop()
        self.thumbnail_scheduler.stop()
        self.preview.stop()

        if self.worker is not None:
            self.worker.cancelled.set()

        if (
            self.worker is not None
            or self.gpx_worker is not None
            or self.preview.worker is not None
            or not self.thumbnail_scheduler.is_idle()
        ):
            QTimer.singleShot(50, self.close)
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
            self.settings.setValue("geometry", size)

        self.settings.setValue(
            "workspaceV3", self.splitter.sizes()
        )

        super().closeEvent(event)


def main(argv=None):
    from kim_selection import expand_selection_arguments, qualify_arguments

    args = expand_selection_arguments(
        sys.argv[1:] if argv is None else argv
    )

    if args[:1] == ["--"]:
        args = args[1:]

    qualified = qualify_arguments(
        "checkextensions", ["--", *args]
    )

    if qualified is None:
        return 0

    app = QApplication.instance()
    owns_app = app is None

    if owns_app:
        app = QApplication(sys.argv[:1])
        if _kimng_gui_trace_started is not None:
            from kim_trace_qt import install_gui_trace
            install_gui_trace(app, _kimng_gui_trace_started)

    app.setApplicationName("KIMng Image Journey Map")
    app.setOrganizationName("KIMng")

    window = JourneyWindow(qualified[1:])
    window.show()

    return app.exec() if owns_app else 0


if __name__ == "__main__":
    raise SystemExit(main())
