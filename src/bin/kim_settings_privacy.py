"""Metadata privacy field catalog, filter model, and picker dialog.

Extracted from kim_settings_dialog.py so privacy field discovery and
selection stay independently testable without constructing the full
Settings dialog.
"""

from __future__ import annotations

import queue
import shutil
import subprocess
import threading

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QSettings,
    QSortFilterProxyModel,
    QTimer,
    Qt,
)
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableView,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kim_dialog_buttons import style_button_box
from kim_metadata_profiles import (
    PRIVACY_ADDITIONAL_FIELD_LIMIT,
    valid_privacy_selector,
)
from kim_translation import tr, trc, trn


def _settings_page_heading(title, description=""):
    from kim_settings_dialog import settings_page_heading
    return settings_page_heading(title, description)


_PRIVACY_FIELD_CATALOG = None
_PRIVACY_CATALOG_LOCK = threading.Lock()

PRIVACY_PROTECTED_TAGS = frozenset({
    "orientation",
    "imagewidth",
    "imageheight",
    "exifimagewidth",
    "exifimageheight",
    "compression",
    "bitspersample",
    "samplesperpixel",
    "photometricinterpretation",
    "planarconfiguration",
    "stripoffsets",
    "stripbytecounts",
    "tileoffsets",
    "tilebytecounts",
    "jpeginterchangeformat",
    "jpeginterchangeformatlength",
    "icc_profile",
    "iccprofile",
    "all",
})


def privacy_selectable_field(selector):
    if not valid_privacy_selector(selector):
        return False

    tag = selector.split(":", 1)[1].casefold()

    return tag not in PRIVACY_PROTECTED_TAGS


def privacy_field_catalog():
    """Discover metadata definitions without inspecting image files."""
    global _PRIVACY_FIELD_CATALOG

    with _PRIVACY_CATALOG_LOCK:
        if _PRIVACY_FIELD_CATALOG is not None:
            return _PRIVACY_FIELD_CATALOG

        result = build_privacy_field_catalog()

        # Cache successful inventories, but allow a failed
        # discovery to be retried on the next opening.
        if not result[1]:
            _PRIVACY_FIELD_CATALOG = result

        return result


def build_privacy_field_catalog():
    import xml.etree.ElementTree as ET

    from kim_metadata_sources import OVERVIEW_CATALOG

    friendly = {}

    for field in OVERVIEW_CATALOG:
        friendly[field.selector.casefold()] = field.label

        for alias in field.aliases:
            friendly.setdefault(
                alias.casefold(),
                field.label,
            )

    fallback = (
        ("EXIF:Artist", tr("Artist")),
        ("EXIF:Copyright", tr("Copyright")),
        ("EXIF:DateTimeOriginal", tr("Original capture date")),
        ("EXIF:ExposureTime", tr("Exposure time")),
        ("EXIF:FNumber", tr("Aperture")),
        ("EXIF:ISO", tr("ISO")),
        ("EXIF:FocalLength", tr("Focal length")),
        ("EXIF:BodySerialNumber", tr("Camera body serial number")),
        ("EXIF:LensSerialNumber", tr("Lens serial number")),
        ("EXIF:ImageUniqueID", tr("Unique image identifier")),
        ("EXIF:Software", tr("Processing software")),
        ("EXIF:UserComment", tr("User comment")),
        ("EXIF:WhiteBalance", tr("White balance")),
        ("EXIF:Flash", tr("Flash")),
        ("IPTC:By-line", tr("Creator")),
        ("IPTC:Credit", tr("Credit")),
        ("IPTC:Source", tr("Source")),
        ("IPTC:City", tr("City")),
        ("IPTC:Country-PrimaryLocationName", tr("Country")),
        ("IPTC:Keywords", tr("Keywords")),
        ("IPTC:Caption-Abstract", tr("Caption")),
        ("XMP-dc:Title", tr("Image title")),
        ("XMP-dc:Creator", tr("Creator")),
        ("XMP-dc:Rights", tr("Copyright and rights")),
        ("XMP-dc:Description", tr("Description")),
        ("XMP-dc:Subject", tr("Keywords")),
        ("XMP-xmp:Rating", tr("Image rating")),
        ("XMP-xmp:CreatorTool", tr("Creator tool")),
        ("XMP-photoshop:Instructions", tr("Special instructions")),
        ("XMP-iptcCore:CreatorContactInfo", tr("Creator contact information")),
        ("XMP-xmpRights:WebStatement", tr("Rights information URL")),
        ("XMP-xmpRights:UsageTerms", tr("Usage terms")),
    )

    entries = {
        selector.casefold(): (selector, label)
        for selector, label in fallback
    }

    errors = []
    counts = {}

    executable = shutil.which("exiftool")

    if executable is None:
        return (
            fallback,
            (tr("ExifTool executable not found."),),
            counts,
        )

    def local_name(element):
        return element.tag.rsplit("}", 1)[-1]

    for family in ("EXIF", "IPTC", "XMP"):
        discovered = {}

        try:
            result = subprocess.run(
                [
                    executable,
                    "-lang", "en",
                    "-listx",
                    "-" + family + ":All",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )

            if result.returncode:
                reason = result.stderr.decode(
                    "utf-8", errors="replace"
                ).strip()

                raise ValueError(
                    reason[:300]
                    or tr("ExifTool exit status {code}").format(code=result.returncode)
                )

            if not result.stdout:
                raise ValueError(tr("Empty tag inventory."))

            if len(result.stdout) > 64 * 1024 * 1024:
                raise ValueError(tr("Tag inventory exceeds size limit."))

            root = ET.fromstring(result.stdout)

            for table in root.iter():
                if local_name(table) != "table":
                    continue

                table_group = (
                    table.get("g1")
                    or table.get("g0")
                    or family
                )

                for tag in table:
                    if local_name(tag) != "tag":
                        continue

                    name = tag.get("name", "")

                    group = (
                        tag.get("g1")
                        or table_group
                    )

                    selector = group + ":" + name

                    if not privacy_selectable_field(selector):
                        continue

                    writable = tag.get(
                        "writable", ""
                    ).casefold()

                    if writable in {"false", "no", "0"}:
                        continue

                    description = next(
                        (
                            item.text
                            for item in tag
                            if local_name(item) == "desc"
                            and item.get("lang", "en") == "en"
                            and item.text
                        ),
                        None,
                    )

                    label = (
                        friendly.get(name.casefold())
                        or description
                        or name
                    )

                    label = " ".join(
                        label.split()
                    )[:160]

                    if not label:
                        continue

                    discovered.setdefault(
                        selector.casefold(),
                        (selector, label),
                    )

            if not discovered:
                raise ValueError(
                    tr("No eligible qualified fields were found.")
                )

            entries.update(discovered)
            counts[family] = len(discovered)

        except (
            OSError,
            ValueError,
            ET.ParseError,
            subprocess.SubprocessError,
        ) as error:
            errors.append(
                family + ": " + str(error)
            )

    return (
        tuple(sorted(
            entries.values(),
            key=lambda item: (
                item[1].casefold(),
                item[0].casefold(),
            ),
        )),
        tuple(errors),
        counts,
    )


class PrivacyCatalogModel(QAbstractTableModel):
    """Virtualized checkable field catalog."""

    def __init__(self, selected, callback, parent=None):
        super().__init__(parent)

        self.rows = ()
        self.selected = selected
        self.callback = callback

    def replace_rows(self, rows):
        self.beginResetModel()
        self.rows = tuple(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 3

    def headerData(self, section, orientation, role):
        if (
            orientation == Qt.Horizontal
            and role == Qt.DisplayRole
        ):
            return (tr("Field"), tr("Group"), tr("Tag"))[section]

        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None

        selector, label = self.rows[index.row()]
        group, tag = selector.split(":", 1)

        if role == Qt.DisplayRole:
            return (label, group, tag)[index.column()]

        if role == Qt.ToolTipRole:
            return selector

        if (
            role == Qt.CheckStateRole
            and index.column() == 0
        ):
            return (
                Qt.Checked
                if selector.casefold() in self.selected
                else Qt.Unchecked
            )

        if role == Qt.UserRole:
            return selector

        return None

    def flags(self, index):
        flags = super().flags(index)

        if index.isValid() and index.column() == 0:
            flags |= Qt.ItemIsUserCheckable

        return flags

    def setData(self, index, value, role=Qt.EditRole):
        if (
            not index.isValid()
            or index.column() != 0
            or role != Qt.CheckStateRole
        ):
            return False

        selector, label = self.rows[index.row()]

        self.callback(
            selector,
            label,
            value == Qt.Checked
            or value == Qt.Checked.value,
        )

        self.dataChanged.emit(
            index,
            index,
            [Qt.CheckStateRole],
        )

        return True

    def refresh_checks(self):
        if self.rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self.rows) - 1, 0),
                [Qt.CheckStateRole],
            )


class PrivacyCatalogFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)

        self.terms = ()
        self.group = ""

        self.setSortCaseSensitivity(
            Qt.CaseInsensitive
        )

    def set_filters(self, text, group):
        self.terms = tuple(
            text.casefold().split()
        )
        self.group = group.casefold()

        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        selector, label = self.sourceModel().rows[row]

        group = selector.split(
            ":", 1
        )[0].casefold()

        if self.group:
            if self.group == "family:exif":
                if group not in {
                    "exif",
                    "ifd0",
                    "ifd1",
                    "exififd",
                    "gps",
                }:
                    return False

            elif self.group == "family:xmp":
                if not group.startswith("xmp"):
                    return False

            elif group != self.group:
                return False

        searchable = (
            label + " " + selector
        ).casefold()

        return all(
            term in searchable
            for term in self.terms
        )


class PrivacyFieldPicker(QDialog):
    """Select additional metadata fields without reading images."""

    def __init__(self, existing, parent=None):
        super().__init__(parent)

        self.setWindowTitle(
            tr("KIMng - Add metadata fields")
        )

        self.resize(880, 650)
        self.setMinimumSize(560, 420)

        self.existing = {
            selector.casefold()
            for selector in existing
        }

        self.remaining = max(
            0,
            PRIVACY_ADDITIONAL_FIELD_LIMIT
            - len(self.existing),
        )

        self.selected = {}
        self.catalog = ()
        self.catalog_errors = ()

        # The worker communicates through a plain Python queue.
        # No Qt widget is accessed from the worker thread.
        self.catalog_results = queue.Queue(maxsize=1)

        layout = QVBoxLayout(self)

        layout.addWidget(_settings_page_heading(
            tr("Add metadata fields"),
            tr("Choose metadata fields to include in the profile."),
        ))

        filters = QHBoxLayout()

        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(
            tr("Search field names, groups and tags…")
        )

        self.group = QComboBox()
        self.group.addItem(tr("All groups"), "")

        filters.addWidget(self.search, 1)
        filters.addWidget(self.group)

        layout.addLayout(filters)

        self.catalog_status = QLabel(
            tr("Loading metadata field catalog…")
        )

        self.catalog_status.setWordWrap(True)

        layout.addWidget(self.catalog_status)

        self.details_button = QToolButton()
        self.details_button.setText(tr("Catalog details"))
        self.details_button.setToolButtonStyle(
            Qt.ToolButtonTextBesideIcon
        )
        self.details_button.setIcon(
            QIcon.fromTheme("dialog-information")
        )
        self.details_button.hide()

        self.details_button.clicked.connect(
            self.show_catalog_details
        )

        layout.addWidget(
            self.details_button,
            0,
            Qt.AlignLeft,
        )

        self.splitter = QSplitter(Qt.Vertical)

        self.model = PrivacyCatalogModel(
            self.selected,
            self.set_field_selected,
            self,
        )

        self.proxy = PrivacyCatalogFilter(self)
        self.proxy.setSourceModel(self.model)

        self.results = QTableView()
        self.results.setModel(self.proxy)
        self.results.setAlternatingRowColors(True)
        self.results.setSortingEnabled(True)
        self.results.setSelectionBehavior(
            QAbstractItemView.SelectRows
        )
        self.results.setSelectionMode(
            QAbstractItemView.SingleSelection
        )
        self.results.setEditTriggers(
            QAbstractItemView.NoEditTriggers
        )

        self.results.verticalHeader().hide()

        self.results.verticalHeader().setDefaultSectionSize(
            self.fontMetrics().height() + 10
        )

        header = self.results.horizontalHeader()

        header.setSectionResizeMode(
            0, QHeaderView.Stretch
        )

        header.setSectionResizeMode(
            1, QHeaderView.Interactive
        )

        header.setSectionResizeMode(
            2, QHeaderView.Interactive
        )

        self.results.setColumnWidth(1, 160)
        self.results.setColumnWidth(2, 240)

        self.results.sortByColumn(
            0, Qt.AscendingOrder
        )

        self.splitter.addWidget(self.results)

        selected_group = QGroupBox(
            tr("Selected fields")
        )

        selected_layout = QVBoxLayout(
            selected_group
        )

        self.selected_list = QTreeWidget()

        self.selected_list.setHeaderLabels(
            [tr("Field"), tr("Qualified tag")]
        )

        self.selected_list.setRootIsDecorated(False)
        self.selected_list.setAlternatingRowColors(True)

        self.selected_list.setSelectionMode(
            QAbstractItemView.ExtendedSelection
        )

        self.selected_list.header().setSectionResizeMode(
            0, QHeaderView.Stretch
        )

        self.selected_list.header().setSectionResizeMode(
            1, QHeaderView.ResizeToContents
        )

        selected_layout.addWidget(
            self.selected_list
        )

        selected_buttons = QHBoxLayout()

        remove_button = QPushButton(
            QIcon.fromTheme("list-remove"),
            tr("Remove selected"),
        )

        clear_button = QPushButton(tr("Clear all"))

        remove_button.clicked.connect(
            self.remove_selected
        )

        clear_button.clicked.connect(
            self.clear_selected
        )

        selected_buttons.addWidget(remove_button)
        selected_buttons.addWidget(clear_button)
        selected_buttons.addStretch()

        selected_layout.addLayout(
            selected_buttons
        )

        self.splitter.addWidget(selected_group)

        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 1)

        layout.addWidget(self.splitter, 1)

        self.advanced_button = QToolButton()

        self.advanced_button.setText(
            tr("Advanced: enter a qualified tag")
        )

        self.advanced_button.setCheckable(True)
        self.advanced_button.setChecked(False)

        self.advanced_button.setArrowType(
            Qt.RightArrow
        )

        self.advanced_button.setToolButtonStyle(
            Qt.ToolButtonTextBesideIcon
        )

        layout.addWidget(
            self.advanced_button,
            0,
            Qt.AlignLeft,
        )

        self.manual_widget = QWidget()

        manual_layout = QHBoxLayout(
            self.manual_widget
        )

        manual_layout.setContentsMargins(
            0, 0, 0, 0
        )

        self.manual = QLineEdit()

        self.manual.setPlaceholderText(
            tr("For example: XMP-xmp:Rating")
        )

        self.manual.setMaxLength(192)

        manual_add = QPushButton(
            QIcon.fromTheme("list-add"),
            trc("metadata field", "Add"),
        )

        manual_add.clicked.connect(
            self.add_manual
        )

        manual_layout.addWidget(self.manual, 1)
        manual_layout.addWidget(manual_add)

        layout.addWidget(self.manual_widget)

        self.manual_widget.hide()

        self.advanced_button.toggled.connect(
            self.toggle_advanced
        )

        self.summary = QLabel()
        self.summary.setWordWrap(True)

        layout.addWidget(self.summary)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.Ok
            | QDialogButtonBox.Cancel
        )

        style_button_box(self.buttons)
        add_button = self.buttons.button(
            QDialogButtonBox.Ok
        )

        add_button.setText(tr("Add fields"))
        add_button.setIcon(
            QIcon.fromTheme("dialog-ok")
        )

        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout.addWidget(self.buttons)

        self.search.textChanged.connect(
            self.update_filter
        )

        self.group.currentIndexChanged.connect(
            self.update_filter
        )

        # Persist benign geometry only.
        self.ui_settings = QSettings(
            "KIMng", "Settings"
        )

        prefix = "privacyFieldPicker/"

        geometry = self.ui_settings.value(
            prefix + "geometry"
        )

        columns = self.ui_settings.value(
            prefix + "columns"
        )

        splitter = self.ui_settings.value(
            prefix + "splitter"
        )

        if geometry:
            self.restoreGeometry(geometry)

        if columns:
            header.restoreState(columns)

        if splitter:
            self.splitter.restoreState(splitter)

        self.finished.connect(
            self.save_ui_state
        )

        self.catalog_timer = QTimer(self)

        self.catalog_timer.setInterval(100)

        self.catalog_timer.timeout.connect(
            self.poll_catalog
        )

        self.finished.connect(
            self.catalog_timer.stop
        )

        self.catalog_timer.start()

        result_queue = self.catalog_results

        def load_catalog():
            try:
                result = privacy_field_catalog()
            except Exception as error:
                result = (
                    (),
                    (str(error),),
                    {},
                )

            result_queue.put(result)

        threading.Thread(
            target=load_catalog,
            daemon=True,
        ).start()

        self.update_summary()

    def save_ui_state(self, *_unused):
        prefix = "privacyFieldPicker/"

        self.ui_settings.setValue(
            prefix + "geometry",
            self.saveGeometry(),
        )

        self.ui_settings.setValue(
            prefix + "columns",
            self.results.horizontalHeader().saveState(),
        )

        self.ui_settings.setValue(
            prefix + "splitter",
            self.splitter.saveState(),
        )

    def poll_catalog(self):
        try:
            catalog, errors, counts = (
                self.catalog_results.get_nowait()
            )
        except queue.Empty:
            return

        self.catalog_timer.stop()

        self.catalog_errors = errors

        self.catalog = tuple(
            (selector, label)
            for selector, label in catalog
            if selector.casefold() not in self.existing
        )

        self.model.replace_rows(self.catalog)

        groups = sorted({
            selector.split(":", 1)[0]
            for selector, label in self.catalog
        }, key=str.casefold)

        previous = self.group.blockSignals(True)

        try:
            self.group.clear()
            self.group.addItem(tr("All groups"), "")
            self.group.addItem(tr("EXIF family"), "family:exif")
            self.group.addItem(tr("XMP family"), "family:xmp")

            for group in groups:
                self.group.addItem(group, group)

        finally:
            self.group.blockSignals(previous)

        if errors:
            self.catalog_status.setText(
                trn(
                    "{count:,} field available. "
                    "Some metadata catalogs could not be loaded.",
                    "{count:,} fields available. "
                    "Some metadata catalogs could not be loaded.",
                    len(self.catalog),
                ).format(count=len(self.catalog))
            )
            self.details_button.show()

        else:
            self.catalog_status.setText(
                trn(
                    "{count:,} metadata field available.",
                    "{count:,} metadata fields available.",
                    len(self.catalog),
                ).format(count=len(self.catalog))
            )

        self.details_button.setToolTip(
            "\n".join(
                trn(
                    "{family}: {count:,} field",
                    "{family}: {count:,} fields",
                    count,
                ).format(family=family, count=count)
                for family, count in counts.items()
            )
        )

        self.update_filter()

    def show_catalog_details(self):
        QMessageBox.information(
            self,
            tr("Metadata catalog details"),
            "\n\n".join(
                self.catalog_errors
            ) or tr("Catalog loaded successfully."),
        )

    def update_filter(self, *_unused):
        self.proxy.set_filters(
            self.search.text(),
            self.group.currentData() or "",
        )

        self.update_summary()

    def toggle_advanced(self, checked):
        self.advanced_button.setArrowType(
            Qt.DownArrow
            if checked
            else Qt.RightArrow
        )

        self.manual_widget.setVisible(checked)

    def set_field_selected(
        self,
        selector,
        label,
        checked,
    ):
        key = selector.casefold()

        if checked:
            if key in self.existing:
                return

            if (
                key not in self.selected
                and len(self.selected) >= self.remaining
            ):
                QMessageBox.information(
                    self,
                    tr("Additional field limit"),
                    trn(
                        "You may add {count} more field.",
                        "You may add {count} more fields.",
                        self.remaining,
                    ).format(count=self.remaining),
                )
                return

            self.selected[key] = (
                selector, label
            )

        else:
            self.selected.pop(key, None)

        self.refresh_selected()

    def refresh_selected(self):
        self.selected_list.clear()

        for selector, label in self.selected.values():
            item = QTreeWidgetItem([
                label,
                selector,
            ])

            item.setData(
                0, Qt.UserRole, selector.casefold()
            )

            self.selected_list.addTopLevelItem(item)

        self.model.refresh_checks()
        self.update_summary()

    def remove_selected(self):
        for item in self.selected_list.selectedItems():
            self.selected.pop(
                item.data(0, Qt.UserRole),
                None,
            )

        self.refresh_selected()

    def clear_selected(self):
        self.selected.clear()
        self.refresh_selected()

    def update_summary(self):
        matching = self.proxy.rowCount()
        matching_text = trn(
            "{count:,} matching field",
            "{count:,} matching fields",
            matching,
        ).format(count=matching)
        selected_text = tr("{count} selected").format(count=len(self.selected))
        slots_text = trn(
            "{count} available slot",
            "{count} available slots",
            self.remaining,
        ).format(count=self.remaining)
        self.summary.setText(
            f"{matching_text}  ·  {selected_text}  ·  {slots_text}"
        )

        self.buttons.button(
            QDialogButtonBox.Ok
        ).setEnabled(bool(self.selected))

    def add_manual(self):
        selector = self.manual.text().strip()

        if not privacy_selectable_field(selector):
            QMessageBox.warning(
                self,
                tr("Invalid or protected metadata field"),
                tr(
                    "Enter an individual qualified metadata "
                    "tag that is not a protected image field."
                ),
            )
            return

        key = selector.casefold()

        if key in self.existing:
            QMessageBox.information(
                self,
                tr("Field already included"),
                tr("This field is already in the profile."),
            )
            return

        entry = next(
            (
                entry
                for entry in self.catalog
                if entry[0].casefold() == key
            ),
            None,
        )

        if entry is None:
            entry = (
                selector,
                selector.split(":", 1)[1],
            )

        self.set_field_selected(
            entry[0],
            entry[1],
            True,
        )

        self.manual.clear()

    def selected_fields(self):
        return [
            {
                "selector": selector,
                "label": label,
                "selected": True,
            }
            for selector, label in self.selected.values()
        ]
