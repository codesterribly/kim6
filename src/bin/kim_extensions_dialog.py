"""Dolphin-selected extension inspection and reviewed copy planning."""
from kim_dialog_buttons import style_button, style_button_box
import os
from pathlib import Path
import stat
import sys

from kim_annotations import identity, read_tags
from kim_process import inspection_context
from kim_ui import tr

# Deliberately distinguish JPEG 2000 containers from raw codestreams. Generic
# HEIF content is accepted under either established HEIF/HEIC image suffix.
FORMATS = {
    'JPEG': ('JPEG', ('jpg', 'jpeg', 'jpe', 'jfif')),
    'PNG': ('PNG', ('png', 'apng')),
    'WEBP': ('WebP', ('webp',)), 'Extended WEBP': ('WebP', ('webp',)),
    'AVIF': ('AVIF', ('avif',)),
    'HEIC': ('HEIC/HEIF', ('heic', 'heif')), 'HEIF': ('HEIC/HEIF', ('heif', 'heic')),
    'GIF': ('GIF', ('gif',)), 'TIFF': ('TIFF', ('tif', 'tiff')),
    'BMP': ('BMP', ('bmp', 'dib')), 'PSD': ('PSD', ('psd',)),
    'JP2': ('JPEG 2000', ('jp2',)), 'JPC': ('JPEG 2000 codestream', ('j2k', 'j2c', 'jpc')),
    'J2C': ('JPEG 2000 codestream', ('j2k', 'j2c', 'jpc')),
    'J2K': ('JPEG 2000 codestream', ('j2k', 'j2c', 'jpc')),
    'JXL': ('JPEG XL', ('jxl',)),
}
IMAGE_SUFFIXES = {ext for _, extensions in FORMATS.values() for ext in extensions}


def source_stamp(path):
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(tr('Select an ordinary file with no symlinks or hardlink aliases'))
    return ':'.join(map(str, identity(info)))


def inspect_file(path):
    suffix = Path(path).suffix.lstrip('.').lower()
    row = dict(path=path, format='', extension=suffix, suggested='', status='', stamp='')
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode): raise ValueError(tr('Select a regular file without a symlink'))
        stamp = ':'.join(map(str, identity(info)))
        data, inspected, rc = read_tags(path, ('FileType', 'MajorBrand', 'CompatibleBrands'), numeric=True)
        if stamp != ':'.join(map(str, inspected)): raise ValueError(tr('Source changed during inspection'))
        kind = data.get('File:FileType', '')
        brands = {str(data.get('QuickTime:MajorBrand', ''))}
        compatible = data.get('QuickTime:CompatibleBrands', [])
        brands.update(compatible if isinstance(compatible, list) else str(compatible).split())
        if kind in ('HEIF', 'HEIC') and brands.intersection(('avif', 'avis')): kind = 'AVIF'
        recognized = FORMATS.get(kind)
        # Generic HEIF brands establish the container, but not its codec. Do
        # not recommend HEVC suffixes for an ambiguous AV1/generic container.
        if kind == 'HEIF' and not brands.intersection(('heic', 'heix', 'hevc', 'hevx')):
            recognized = None
        error = str(data.get('ExifTool:Error', ''))
        if rc and not kind and error and 'Unknown file type' not in error and 'File is empty' not in error:
            raise ValueError(error)
        if recognized:
            row['format'], extensions = recognized
            row['suggested'] = extensions[0] if suffix not in extensions else suffix
            row['status'] = tr('Correct') if suffix in extensions else tr('Extension mismatch')
            row['stamp'] = stamp
            row['mismatch'] = suffix not in extensions
        elif rc and not kind:
            # ExifTool uses an error for unrecognized content too. That is an
            # unknown format, not proof that an image is damaged.
            row['status'] = tr('Unknown or unsupported format')
        else:
            row['format'] = str(kind)
            row['status'] = tr('Unknown or unsupported format')
    except Exception as exc:
        row['status'] = tr('Inspection failure')
        row['detail'] = str(exc)
    return row




def build_extension_plan(rows, directory=""):
    """Create an exact, collision-safe plan from inspected sources."""
    from kim_destination import (
        DestinationReservations,
        validate_shared_directory,
        reserve_numbered_destination,
    )
    from kim_preview import (
        logical_absolute,
        identity as reviewed_identity,
        physical_target_key,
        target_snapshot,
        verify_plan,
    )
    from kim_process import (
        checkpoint,
        validate_workflow_component,
    )

    directory = validate_shared_directory(
        directory, preserve_alias=True
    )

    entries = []
    identities = set()
    reserved = DestinationReservations()

    allowed = {
        "jpg", "png", "webp", "avif", "heic", "heif",
        "gif", "tif", "bmp", "psd", "jp2", "j2k", "jxl",
    }

    for row in rows:
        checkpoint()

        source = Path(logical_absolute(row["path"]))

        extension = row["suggested"]
        expected = row["stamp"]

        if extension not in allowed:
            raise ValueError("Unsupported proposed extension")

        if source_stamp(source) != expected:
            raise ValueError(
                "An inspected source changed. Inspect it again."
            )

        reviewed = reviewed_identity(source)

        key = tuple(reviewed[:2])

        if key in identities:
            raise ValueError("Duplicate selected source")

        identities.add(key)

        base = source.name

        if "." in base and not (
            base.startswith(".") and base.count(".") == 1
        ):
            stem = base.rsplit(".", 1)[0]
        else:
            stem = base

        correct_suffix = "." + extension

        if (
            stem.casefold().endswith(correct_suffix.casefold())
            and len(stem) > len(correct_suffix)
        ):
            stem = stem[:-len(correct_suffix)]

        parent = Path(directory) if directory else source.parent

        def candidate_for(number):
            suffix = "" if number == 0 else "_" + str(number)

            return parent / (
                stem + suffix + "." + extension
            )

        planned_parent = physical_target_key(
            parent / (stem + "." + extension)
        )[:2]
        parent_dev, parent_ino = planned_parent

        target, _ = reserve_numbered_destination(
            candidate_for,
            lambda candidate: (parent_dev, parent_ino, candidate.name),
            reserved,
            maximum=100000,
            family=(parent_dev, parent_ino, stem, "_", "." + extension),
        )

        validate_workflow_component(target.name)

        destination = target_snapshot(target)

        if tuple(destination["parent"]) != tuple(planned_parent):
            raise ValueError(
                "Destination directory changed during planning"
            )

        if destination["entry"] is not None:
            raise ValueError(
                "Destination changed during planning"
            )

        if source_stamp(source) != expected:
            raise ValueError(
                "Inspected source changed during planning"
            )

        if reviewed_identity(source) != reviewed:
            raise ValueError(
                "Source identity changed during planning"
            )

        entries.append({
            "source": str(source),
            "target": str(target),
            "identity": reviewed,
            "destination": destination,
            "status": "change",
            "publication": "create",
            "warnings": [],
            "rows": [],
            "args": [],
        })

    plan = {
        "operation": "checkextensions",
        "policy": "create",
        "config": {
            "directory": directory,
        },
        "entries": entries,
        "total": len(entries),
    }

    verify_plan(plan)

    return plan


def selected_sources(inputs):
    """Resolve only the selection supplied by Dolphin.

    Explicitly selected directories may be inspected nonrecursively.
    No internal source selection or directory navigation is provided.
    """
    seen = set()

    for raw in inputs:
        path = Path(os.path.abspath(raw))

        if path.is_symlink():
            continue

        if path.is_dir():
            with os.scandir(path) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        continue

                    if not entry.is_file(follow_symlinks=False):
                        continue

                    candidate = entry.path

                    if candidate not in seen:
                        seen.add(candidate)
                        yield candidate, True

        elif str(path) not in seen:
            seen.add(str(path))
            yield str(path), False


def review_extensions(parent, rows, directory=""):
    """Use shared destination controls and review button conventions."""
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import (
        QDialog,
        QVBoxLayout,
        QHBoxLayout,
        QLabel,
        QTableWidget,
        QTableWidgetItem,
        QAbstractItemView,
        QMessageBox,
    )

    from kim_review_ui import (
        DestinationControls,
        DestinationReviewLifecycle,
        review_title,
        review_buttons,
        remember_dialog_size,
        configure_review_columns,
        save_review_columns,
    )

    from kim_preview import verify_plan

    plan = build_extension_plan(rows, directory)

    dialog = QDialog(parent)

    dialog.setWindowTitle(
        review_title("Check extensions")
    )

    layout = QVBoxLayout(dialog)

    summary = QLabel()
    layout.addWidget(summary)

    note = QLabel(
        tr("Originals will be kept.")
    )

    note.setWordWrap(True)

    layout.addWidget(note)

    table = QTableWidget(0, 4)

    table.setHorizontalHeaderLabels([
        tr("Current"),
        tr("Proposed"),
        tr("Source directory"),
        tr("Status"),
    ])

    table.setEditTriggers(
        QAbstractItemView.NoEditTriggers
    )

    table.setSelectionBehavior(
        QAbstractItemView.SelectRows
    )

    from PySide6.QtCore import Qt
    table.setTextElideMode(Qt.ElideMiddle)
    table.verticalHeader().hide()

    layout.addWidget(table, 1)

    settings_name = "ExtensionCorrectionReview"

    configure_review_columns(
        table,
        settings_name,
        [260, 260, 280, 90],
        adaptive=True,
        compact_columns=(3,),
    )

    destination = DestinationControls(
        directory,
        str(Path(rows[0]["path"]).parent),
        tr("Change destination"),
        editable=True,
        preserve_alias=True,
        parent=dialog,
    )

    layout.addSpacing(8)
    layout.addWidget(destination)

    button_row = QHBoxLayout()
    layout.addLayout(button_row)

    approved = None

    def approve():
        nonlocal approved

        if not apply_button.isEnabled():
            return

        try:
            verify_plan(plan)

        except (OSError, ValueError, RuntimeError) as exc:
            apply_button.setEnabled(False)

            QMessageBox.warning(
                dialog,
                tr("Review Changes"),
                str(exc),
            )

            return

        approved = plan
        dialog.accept()

    apply_button, _, _ = review_buttons(
        button_row,
        approve,
        dialog.reject,
        back=lambda: dialog.done(2),
    )

    def refresh():
        table.setSortingEnabled(False)

        entries = plan["entries"]

        table.setRowCount(len(entries))

        for row_number, entry in enumerate(entries):
            source = Path(entry["source"])
            target = Path(entry["target"])

            values = (
                source.name,
                target.name,
                str(source.parent),
                tr("Ready"),
            )

            tooltips = (
                str(source),
                str(target),
                str(source.parent),
                tr("Ready"),
            )

            for column, value in enumerate(values):
                item = QTableWidgetItem(value)

                item.setToolTip(tooltips[column])

                table.setItem(
                    row_number,
                    column,
                    item,
                )

        table.setSortingEnabled(True)

        summary.setText(
            tr("{count:,} extension corrections ready").format(count=len(entries))
        )

        apply_button.setEnabled(bool(entries))

    def invalidate():
        apply_button.setEnabled(False)

    def replan(new_directory):
        nonlocal plan

        apply_button.setEnabled(False)

        try:
            replacement = build_extension_plan(
                rows,
                new_directory,
            )

        except (OSError, ValueError, RuntimeError) as exc:
            destination.feedback.setText(str(exc))

            # Do not allow an old plan to be applied while
            # the destination control displays a new path.

            return False

        plan = replacement

        refresh()
        return True

    def unchanged():
        return replan(destination.entry.text())

    lifecycle = DestinationReviewLifecycle(
        destination,
        dialog,
        invalidate=invalidate,
        replan=replan,
        unchanged=unchanged,
    )

    # Retain the lifecycle throughout the modal review.
    dialog._destination_lifecycle = lifecycle

    remember_dialog_size(
        dialog,
        settings_name,
        QSize(1000, 440),
    )

    dialog.finished.connect(
        lambda *_: save_review_columns(
            table,
            settings_name,
        )
    )

    refresh()

    import shiboken6

    try:
        result = dialog.exec()

        return (
            result,
            approved,
            plan["config"]["directory"],
        )

    finally:
        lifecycle.close()
        shiboken6.delete(dialog)


def run_selection(inputs):
    """Inspect the Dolphin selection and review corrections in one process."""

    from collections import Counter
    from PySide6.QtCore import (
        QAbstractTableModel, QModelIndex,
        QSortFilterProxyModel, QSettings,
    )
    from PySide6.QtWidgets import (
        QTableView, QLineEdit, QComboBox, QProgressBar,
    )
    from kim_ui import HelpButton
    from PySide6.QtCore import Qt, QThread, Signal, QSize, QTimer

    from PySide6.QtWidgets import (
        QApplication,
        QDialog,
        QVBoxLayout,
        QHBoxLayout,
        QLabel,
        QHeaderView,
        QAbstractItemView,
        QDialogButtonBox,
        QMessageBox,
    )

    from kim_review_ui import remember_dialog_size

    from kim_filename_execution import run_interactive_copies
    from kim_process import (
        ordered_inspections,
        inspection_worker_count,
        ProcessCancelled,
    )
    from queue import Queue, Empty, Full

    # Bound results waiting for GUI admission independently
    # of the number of selected sources.
    batch_size = 128
    queue_capacity = 256

    if not inputs:
        raise ValueError(
            "Select images or a folder in Dolphin."
        )

    class Scan(QThread):
        failed = Signal(str)
        discovered = Signal(int)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.error = ""
            self.results = Queue(maxsize=queue_capacity)
            self.total = None

        def inspect(self, candidate):
            path, folder = candidate
            row = inspect_file(path)

            if (
                not folder
                or row["stamp"]
                or row["extension"] in IMAGE_SUFFIXES
            ):
                return row

            return None

        def enqueue(self, row):
            while not self.isInterruptionRequested():
                try:
                    self.results.put(row, timeout=0.05)
                    return True
                except Full:
                    continue

            return False

        def run(self):
            try:
                workers = min(
                    6, inspection_worker_count(6)
                )

                from kim_process import checkpoint

                with inspection_context(
                    cancelled=self.isInterruptionRequested
                ):
                    candidates = []

                    for candidate in selected_sources(inputs):
                        checkpoint()
                        candidates.append(candidate)

                    checkpoint()

                    self.total = len(candidates)
                    self.discovered.emit(self.total)

                    with ordered_inspections(
                        self.inspect,
                        candidates,
                        workers=workers,
                    ) as inspected:
                        for row in inspected:
                            if self.isInterruptionRequested():
                                break

                            # Excluded directory candidates also
                            # count toward inspection progress.
                            if not self.enqueue(row):
                                break

            except ProcessCancelled:
                if not self.isInterruptionRequested():
                    self.error = tr("Inspection interrupted.")
                    self.failed.emit(self.error)

            except Exception as exc:
                if not self.isInterruptionRequested():
                    self.error = str(exc)
                    self.failed.emit(self.error)

    categories = (
        ("", tr("All statuses")),
        ("correct", tr("Correct")),
        ("mismatch", tr("Extension mismatch")),
        ("unknown", tr("Unknown or unsupported format")),
        ("failure", tr("Inspection failure")),
    )

    def status_key(row):
        if row.get("mismatch"):
            return "mismatch"
        if row.get("stamp"):
            return "correct"
        if row.get("detail") or row["status"] == tr("Inspection failure"):
            return "failure"
        return "unknown"

    class InspectionModel(QAbstractTableModel):
        headers = (
            tr("Filename"),
            tr("Detected format"),
            tr("Current suffix"),
            tr("Suggested suffix"),
            tr("Status"),
        )

        def __init__(self, parent):
            super().__init__(parent)
            self.records = []
            self.display_values = []
            self.search_values = []
            self.status_values = []

        def rowCount(self, parent=QModelIndex()):
            return 0 if parent.isValid() else len(self.records)

        def columnCount(self, parent=QModelIndex()):
            return 0 if parent.isValid() else len(self.headers)

        def headerData(self, section, orientation, role=Qt.DisplayRole):
            if (
                orientation == Qt.Horizontal
                and role == Qt.DisplayRole
                and 0 <= section < len(self.headers)
            ):
                return self.headers[section]
            return None

        def data(self, index, role=Qt.DisplayRole):
            if not index.isValid():
                return None

            number = index.row()

            if role == Qt.DisplayRole:
                return self.display_values[number][index.column()]

            if role == Qt.ToolTipRole:
                row = self.records[number]
                return row["path"] + (
                    chr(10) + row["detail"]
                    if row.get("detail") else ""
                )

            return None

        def append_records(self, records):
            if not records:
                return

            values = [
                (
                    Path(row["path"]).name,
                    row["format"],
                    "." + row["extension"] if row["extension"] else "",
                    "." + row["suggested"] if row["suggested"] else "",
                    row["status"],
                )
                for row in records
            ]

            start = len(self.records)

            self.beginInsertRows(
                QModelIndex(),
                start,
                start + len(records) - 1,
            )

            self.records.extend(records)
            self.display_values.extend(values)
            self.search_values.extend(
                row["path"].casefold() for row in records
            )
            self.status_values.extend(
                status_key(row) for row in records
            )

            self.endInsertRows()

    class InspectionFilter(QSortFilterProxyModel):
        def __init__(self, parent):
            super().__init__(parent)
            self.wanted = ""
            self.term = ""
            self.setDynamicSortFilter(True)
            self.setSortCaseSensitivity(Qt.CaseInsensitive)

        def filterAcceptsRow(self, source_row, source_parent):
            model = self.sourceModel()

            return (
                (
                    not self.wanted
                    or model.status_values[source_row] == self.wanted
                )
                and (
                    not self.term
                    or self.term in model.search_values[source_row]
                )
            )

        def update_filter(self, wanted, term):
            wanted = wanted or ""
            term = term.strip().casefold()

            if self.wanted == wanted and self.term == term:
                return

            self.wanted = wanted
            self.term = term
            self.invalidateFilter()

    class Inspector(QDialog):
        def __init__(self):
            super().__init__()

            self.mismatch_count = 0
            self.inspected_count = 0
            self.total_count = None
            self.status_counts = Counter()

            self.worker = None
            self.scan_done = False
            self.closing = False
            self.approved = None
            self.directory = ""

            self.admission_timer = QTimer(self)
            self.admission_timer.setInterval(40)
            self.admission_timer.timeout.connect(
                self.drain_results
            )

            self.setWindowTitle(
                tr("KIMng - Check extensions")
            )

            layout = QVBoxLayout(self)

            self.summary = QLabel(
                tr("Discovering selected files…")
            )
            self.summary.setWordWrap(True)
            layout.addWidget(self.summary)

            self.progress = QProgressBar()
            self.progress.setRange(0, 0)
            self.progress.setAccessibleName(
                tr("Inspection progress")
            )
            layout.addWidget(self.progress)

            filters = QHBoxLayout()

            self.search = QLineEdit()
            self.search.setPlaceholderText(
                tr("Search filenames or paths…")
            )
            self.search.setClearButtonEnabled(True)
            self.search.setAccessibleName(
                tr("Search images")
            )
            filters.addWidget(self.search, 1)

            label = QLabel(tr("Show:"))
            filters.addWidget(label)

            self.status_filter = QComboBox()
            self.status_filter.setAccessibleName(
                tr("Filter inspection status")
            )
            label.setBuddy(self.status_filter)

            for key, text in categories:
                self.status_filter.addItem(
                    text + " (0)", key
                )

            filters.addWidget(self.status_filter)
            filters.addWidget(HelpButton("extensions"))

            layout.addLayout(filters)

            self.model = InspectionModel(self)
            self.rows = self.model.records

            self.proxy = InspectionFilter(self)
            self.proxy.setSourceModel(self.model)

            self.table = QTableView()
            self.table.setModel(self.proxy)

            self.table.setEditTriggers(
                QAbstractItemView.NoEditTriggers
            )
            self.table.setSelectionBehavior(
                QAbstractItemView.SelectRows
            )
            self.table.setTextElideMode(Qt.ElideMiddle)
            self.table.verticalHeader().hide()

            header = self.table.horizontalHeader()
            header.setSectionResizeMode(
                QHeaderView.Interactive
            )
            header.setMinimumSectionSize(60)
            header.setStretchLastSection(False)

            from PySide6.QtWidgets import QStyle

            metrics = header.fontMetrics()
            cell_metrics = self.table.fontMetrics()

            margin = header.style().pixelMetric(
                QStyle.PM_HeaderMargin, None, header
            )

            arrow = header.style().pixelMetric(
                QStyle.PM_HeaderMarkSize, None, header
            )

            padding = max(16, 2 * margin + arrow + 8)

            samples = (
                (),
                ("JPEG", "HEIC/HEIF", "JPEG XL"),
                tuple("." + ext for ext in IMAGE_SUFFIXES),
                tuple("." + ext for ext in IMAGE_SUFFIXES),
                (tr("Correct"), tr("Extension mismatch")),
            )

            minimum_widths = []

            for column, title in enumerate(self.model.headers):
                heading_width = (
                    metrics.horizontalAdvance(title)
                    + padding
                )

                value_width = max(
                    (
                        cell_metrics.horizontalAdvance(value) + 12
                        for value in samples[column]
                    ),
                    default=60,
                )

                minimum = max(60, heading_width, value_width)
                minimum_widths.append(minimum)

                self.table.setColumnWidth(
                    column,
                    max(220, minimum) if column == 0 else minimum,
                )

            settings = QSettings(
                "KIMng", "ExtensionInspectionModelV2"
            )

            state = settings.value("headerState")

            if state:
                header.restoreState(state)

            for column, minimum in enumerate(minimum_widths):
                if self.table.columnWidth(column) < minimum:
                    self.table.setColumnWidth(column, minimum)

            header.setStretchLastSection(False)
            header.setSectionResizeMode(
                0, QHeaderView.Stretch
            )

            self.table.setSortingEnabled(True)
            self.table.sortByColumn(-1, Qt.AscendingOrder)
            header.setSortIndicatorShown(False)

            header.sortIndicatorChanged.connect(
                lambda column, order:
                    header.setSortIndicatorShown(column >= 0)
            )

            self.filter_timer = QTimer(self)
            self.filter_timer.setSingleShot(True)
            self.filter_timer.setInterval(120)
            self.filter_timer.timeout.connect(
                self.apply_filter
            )

            self.search.textChanged.connect(
                lambda *_: self.filter_timer.start()
            )
            self.status_filter.currentIndexChanged.connect(
                self.apply_filter
            )

            layout.addWidget(self.table, 1)

            self.note = QLabel(
                tr(
                    "Inspection uses file content. "
                    "Unknown formats are not necessarily corrupt."
                )
            )
            self.note.setWordWrap(True)
            layout.addWidget(self.note)

            self.buttons = QDialogButtonBox(
                QDialogButtonBox.Ok
                | QDialogButtonBox.Cancel
            )

            style_button_box(
                self.buttons,
                workflow_colors=True,
            )

            self.review = self.buttons.button(
                QDialogButtonBox.Ok
            )
            self.review.setText(tr("Review Changes…"))
            self.review.setEnabled(False)

            style_button(
                self.review,
                "apply",
                workflow_colors=True,
            )

            self.buttons.accepted.connect(
                self.open_review
            )
            self.buttons.rejected.connect(
                self.reject
            )

            layout.addWidget(self.buttons)

            remember_dialog_size(
                self,
                "ExtensionInspectionV2",
                QSize(1160, 620),
            )

            self.finished.connect(
                lambda *_: settings.setValue(
                    "headerState", header.saveState()
                )
            )

            QTimer.singleShot(0, self.start_scan)

        def start_scan(self):
            self.worker = Scan(self)

            self.worker.failed.connect(
                self.note.setText
            )

            self.worker.discovered.connect(
                self.discovery_finished
            )

            self.worker.finished.connect(
                self.scan_finished
            )

            self.admission_timer.start()
            self.worker.start()

        def drain_results(self):
            worker = self.worker

            if worker is None or self.closing:
                return

            batch = []

            for _ in range(batch_size):
                try:
                    batch.append(worker.results.get_nowait())
                except Empty:
                    break

            if batch:
                self.add_rows(batch)

            if self.scan_done and worker.results.empty():
                self.finish_inventory()

        def add_rows(self, results):
            self.inspected_count += len(results)

            records = [
                row for row in results
                if row is not None
            ]

            self.model.append_records(records)

            self.status_counts.update(
                status_key(row) for row in records
            )

            self.mismatch_count = self.status_counts["mismatch"]

            for index, (key, label) in enumerate(categories):
                count = (
                    self.status_counts[key]
                    if key else len(self.rows)
                )

                self.status_filter.setItemText(
                    index, f"{label} ({count:,})"
                )

            self.update_summary(inspecting=True)

        def discovery_finished(self, total):
            self.total_count = total
            self.progress.setRange(0, max(1, total))
            self.update_summary(inspecting=True)

        def apply_filter(self, *_):
            self.filter_timer.stop()

            self.proxy.update_filter(
                self.status_filter.currentData(),
                self.search.text(),
            )

        def update_summary(self, *, inspecting=False):
            total = self.total_count
            inspected = self.inspected_count

            if total is None:
                self.summary.setText(
                    tr("Discovering selected files…")
                    if inspecting
                    else tr("Inspection could not be completed.")
                )
                return

            self.progress.setValue(
                inspected if total else 1
            )

            message = tr(
                "{inspected:,} of {total:,} files inspected; "
                "{mismatches:,} extension mismatches"
            ).format(
                inspected=inspected,
                total=total,
                mismatches=self.mismatch_count,
            )

            excluded = inspected - len(self.rows)

            if excluded:
                message += "; " + tr(
                    "{count:,} excluded"
                ).format(count=excluded)

            if inspecting:
                message = tr("Inspecting: ") + message

            self.summary.setText(message)

        def scan_finished(self):
            self.scan_done = True

            if self.closing:
                self.finish_inventory()
                return

            # The worker may have completed before its final
            # results have been admitted to the table.
            # Keep Review disabled until admission is complete.
            self.drain_results()

        def finish_inventory(self):
            worker = self.worker

            if worker is None:
                return

            self.admission_timer.stop()
            worker.wait()

            error = worker.error

            if self.total_count is None and worker.total is not None:
                self.total_count = worker.total
                self.progress.setRange(
                    0, max(1, self.total_count)
                )

            self.worker = None
            worker.deleteLater()

            if self.closing:
                super().reject()
                return

            complete = (
                not error
                and self.total_count is not None
                and self.inspected_count == self.total_count
            )

            self.update_summary()

            if not complete:
                self.progress.hide()
                self.note.setText(
                    error or tr("Inspection could not be completed.")
                )

            self.review.setEnabled(
                complete and self.mismatch_count > 0
            )

        def open_review(self):
            if (
                self.worker is not None
                or not self.review.isEnabled()
            ):
                return

            rows = [
                row.copy()
                for row in self.rows
                if row.get("mismatch")
            ]

            if not rows:
                return

            try:
                result, plan, directory = review_extensions(
                    self, rows, self.directory
                )

            except (OSError, ValueError, RuntimeError) as exc:
                QMessageBox.warning(
                    self, tr("Review Changes"), str(exc)
                )
                return

            self.directory = directory

            # Every non-approval returns to the same inspector.
            if result != QDialog.Accepted:
                return

            if plan is None:
                return

            self.approved = plan
            self.accept()

        def reject(self):
            if self.worker is not None:
                self.closing = True
                self.admission_timer.stop()

                self.review.setEnabled(False)

                self.summary.setText(
                    tr("Cancelling inspection…")
                )

                self.worker.requestInterruption()

                if self.scan_done:
                    self.finish_inventory()

                return

            super().reject()

        def closeEvent(self, event):
            if self.worker is not None:
                self.reject()
                event.ignore()
                return

            event.accept()

    app = (
        QApplication.instance()
        or QApplication(sys.argv[:1])
    )

    import shiboken6

    previous_quit_policy = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)

    try:
        dialog = Inspector()
        approved = None

        try:
            if dialog.exec() == QDialog.Accepted:
                approved = dialog.approved

        finally:
            dialog.admission_timer.stop()

            if dialog.worker is not None:
                dialog.worker.requestInterruption()
                dialog.worker.wait()

            shiboken6.delete(dialog)

        if approved is None:
            return 1

        return run_interactive_copies(approved)

    except Exception as exc:
        import traceback
        traceback.print_exc()

        QMessageBox.critical(
            None,
            tr("KIMng - Check extensions"),
            str(exc),
        )

        return 1

    finally:
        app.setQuitOnLastWindowClosed(previous_quit_policy)


def main():
    os.environ.pop("KIM_PSD_CACHE", None)

    from kim_diagnostics import require_action_dependencies
    from kim_selection import qualify_arguments

    require_action_dependencies(("exiftool",))

    arguments = iter(sys.argv[1:])
    inputs = []

    for argument in arguments:
        if argument == "--":
            inputs.extend(arguments)
            break

        if argument == "--directory":
            value = next(arguments, None)
            if value is None:
                raise ValueError(
                    "--directory needs a value"
                )

            directory = Path(value)

            if not directory.is_dir() or directory.is_symlink():
                raise ValueError(
                    "Select a real directory, not a symlink"
                )

            inputs.append(str(directory))

        elif argument.startswith("-"):
            raise ValueError(
                "Unknown option: " + argument
            )

        else:
            inputs.append(argument)

    if not inputs:
        raise ValueError(
            "Select images or a folder in Dolphin."
        )

    qualified = qualify_arguments(
        "checkextensions", ["--", *inputs]
    )

    if qualified is None:
        return 0

    import tempfile

    previous = os.environ.get("KIM_SOURCE_ADVISORY_DIR")

    with tempfile.TemporaryDirectory(
        prefix="kimng-extensions-"
    ) as workspace:
        os.environ["KIM_SOURCE_ADVISORY_DIR"] = str(
            Path(workspace) / "psd"
        )

        try:
            return run_selection(qualified[1:])
        finally:
            if previous is None:
                os.environ.pop("KIM_SOURCE_ADVISORY_DIR", None)
            else:
                os.environ["KIM_SOURCE_ADVISORY_DIR"] = previous


if __name__ == "__main__":
    try:
        raise SystemExit(main())

    except (OSError, ValueError, RuntimeError) as exc:
        from kim_selection import notify_selection
        notify_selection(
            str(exc), modal=True, error=True
        )
        raise SystemExit(1)
