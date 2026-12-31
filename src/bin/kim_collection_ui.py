"""Shared read-only image collection inspection and Qt inventory tools."""

from pathlib import Path
import threading

from PySide6.QtCore import (
    Qt, QThread, Signal,
    QModelIndex, QAbstractTableModel,
    QSortFilterProxyModel,
)

from PySide6.QtWidgets import (
    QTableView, QHeaderView, QAbstractItemView,
)

from kim_translation import format_duration, format_number, tr, trn
from kim_selection import selected_sources
from kim_process import ProcessCancelled, inspection_context
from kim_statistics import (
    inspect_images,
    summarize,
    geographic_statistics,
    chronological_statistics,
)


IMAGE_SUFFIXES = frozenset((
    ".jpg", ".jpeg", ".jpe", ".jfif", ".jps",
    ".png", ".apng", ".webp", ".avif",
    ".heic", ".heif", ".gif", ".tif", ".tiff",
    ".bmp", ".dib", ".psd", ".jp2", ".jpc",
    ".j2c", ".j2k", ".jxl", ".ico", ".cur",
    ".dds", ".exr", ".hdr", ".xcf", ".dng",
    ".cr2", ".cr3", ".nef", ".nrw", ".arw",
    ".raf", ".rw2", ".orf", ".pef", ".srw",
))


def camera_text(values):
    make = str(values.get("make") or "").strip()
    model = str(values.get("model") or "").strip()

    if (
        make and model
        and (
            model.casefold() == make.casefold()
            or model.casefold().startswith(make.casefold() + " ")
        )
    ):
        return model

    return " ".join(part for part in (make, model) if part)


def storage_text(size, *, locale=None):
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{format_number(value, 1, locale=locale)} {unit}"
        value /= 1024


def qualify_sources(inputs):
    paths = []
    for path, directory_member in selected_sources(inputs):
        if directory_member and Path(path).suffix.casefold() not in IMAGE_SUFFIXES:
            continue
        if Path(path).suffix.casefold() in (".pdf", ".xmp"):
            continue
        paths.append(path)
    return paths


def collection_progress_rate(completed, total, elapsed):
    """Return collection throughput and estimated remaining seconds."""
    if completed <= 0 or elapsed <= 0:
        return 0.0, None

    rate = completed / elapsed
    remaining = max(0, int((total - completed) / rate))
    return rate, remaining


def inspect_collection_observations(
    inputs, priority, progress=None, *, snapshot=None,
):
    """Inspect a collection once, retaining unsupported observations."""
    paths = qualify_sources(inputs)

    if progress:
        progress(0, len(paths), "Inspecting image metadata")

    from time import monotonic

    completed = admitted_count = failed = warnings = 0
    excluded_count = 0
    started = monotonic()
    next_update = started
    admitted_partial = []
    excluded_partial = []
    next_snapshot = started

    def observation_ready(observation):
        nonlocal completed, admitted_count, failed, warnings
        nonlocal excluded_count, next_update, next_snapshot

        completed += 1
        if not observation.error and not observation.values.get(
            "recognized_image_format"
        ):
            excluded_count += 1
            if snapshot is not None:
                excluded_partial.append(observation)
        else:
            if snapshot is not None:
                admitted_partial.append(observation)
            admitted_count += 1
            failed += bool(observation.error)
            warnings += bool(observation.warnings)

        now = monotonic()
        if progress and (now >= next_update or completed == len(paths)):
            elapsed = max(now - started, 0.001)
            rate, remaining = collection_progress_rate(
                completed, len(paths), elapsed,
            )
            minutes, seconds = divmod(remaining, 60)
            eta = f"{minutes} min {seconds} s" if minutes else f"{seconds} s"
            progress(
                completed, len(paths),
                f"{admitted_count:,} images | "
                f"{failed:,} failed | {warnings:,} with warnings | "
                f"{excluded_count:,} excluded\n"
                f"{rate:.1f} images/s | Remaining: approximately {eta}",
            )
            next_update = now + 0.25

        if (
            snapshot is not None
            and now >= next_snapshot
            and completed < len(paths)
        ):
            snapshot(
                tuple(admitted_partial),
                tuple(excluded_partial),
            )
            # Bound repeated reconstruction as the collection grows.
            next_snapshot = monotonic() + max(1.0, completed / 1000)

    observations = inspect_images(
        paths,
        priority=priority,
        observation_ready=observation_ready,
    )

    excluded = [
        observation
        for observation in observations
        if not observation.error
        and not observation.values.get("recognized_image_format")
    ]

    excluded_paths = {
        observation.path for observation in excluded
    }

    admitted = [
        observation
        for observation in observations
        if observation.path not in excluded_paths
    ]

    return admitted, excluded


def collection_statistics_result(observations, excluded):
    statistics = summarize(observations)
    return (
        statistics,
        geographic_statistics(statistics.observations.values()),
        chronological_statistics(statistics.observations.values()),
        excluded,
    )


def inspect_collection(
    inputs, priority, progress=None, *, partial=None,
):
    """Inspect once and optionally publish provisional statistics."""
    observations, excluded = inspect_collection_observations(
        inputs, priority, progress,
        snapshot=(
            lambda admitted, skipped: partial(
                collection_statistics_result(admitted, skipped)
            )
        ) if partial is not None else None,
    )

    if progress:
        progress(0, 0, "Calculating collection statistics")

    return collection_statistics_result(observations, excluded)



class AnalysisWorker(QThread):
    partial = Signal(object)
    ready = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int, str)

    def __init__(self, function, parent=None):
        super().__init__(parent)
        self.function = function
        self.cancelled = threading.Event()
        self.partial_pending = threading.Event()

    def publish_partial(self, result):
        if self.cancelled.is_set() or self.partial_pending.is_set():
            return

        self.partial_pending.set()
        self.partial.emit(result)

    def acknowledge_partial(self):
        self.partial_pending.clear()

    def run(self):
        try:
            with inspection_context(cancelled=self.cancelled.is_set):
                result = self.function()
            self.ready.emit(result)
        except ProcessCancelled:
            pass
        except Exception as exc:
            self.failed.emit(str(exc))


class TableModel(QAbstractTableModel):
    def __init__(self, headers, parent=None):
        super().__init__(parent)
        self.headers = tuple(headers)
        self.rows = []
        self._inventory_sort_column = -1
        self._inventory_sort_order = Qt.AscendingOrder

    @staticmethod
    def inventory_sort_key(row, column):
        value = row[column]
        return (
            not bool(value),
            str(value).casefold(),
            str(row[-1]).casefold(),
        )

    def inventory_rows_reordered(self):
        """Allow consumers to reconcile row-dependent state."""

    def replace(self, rows):
        replacement = list(rows)

        if 0 <= self._inventory_sort_column < len(self.headers):
            replacement.sort(
                key=lambda row: self.inventory_sort_key(
                    row, self._inventory_sort_column
                ),
                reverse=self._inventory_sort_order == Qt.DescendingOrder,
            )

        self.beginResetModel()
        self.rows = replacement
        self.inventory_rows_reordered()
        self.endResetModel()

    def sort(self, column, order=Qt.AscendingOrder):
        if not 0 <= column < len(self.headers):
            return

        self._inventory_sort_column = column
        self._inventory_sort_order = order

        indices = sorted(
            range(len(self.rows)),
            key=lambda index: self.inventory_sort_key(
                self.rows[index], column
            ),
            reverse=order == Qt.DescendingOrder,
        )

        if indices == list(range(len(self.rows))):
            return

        positions = {
            old: new for new, old in enumerate(indices)
        }

        self.layoutAboutToBeChanged.emit()

        old_indexes = self.persistentIndexList()
        self.rows = [self.rows[index] for index in indices]
        self.inventory_rows_reordered()

        new_indexes = [
            self.index(positions[index.row()], index.column())
            for index in old_indexes
        ]

        self.changePersistentIndexList(old_indexes, new_indexes)
        self.layoutChanged.emit()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.headers[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None

        row = self.rows[index.row()]
        value = row[index.column()]

        if role == Qt.DisplayRole:
            return str(value)

        if role == Qt.UserRole:
            return value

        if role == Qt.ToolTipRole:
            if (
                len(row) > len(self.headers)
                and index.column() in (0, 3)
            ):
                return str(row[-1])
            return str(value)

        if role == Qt.TextAlignmentRole:
            if self.headers[index.column()] in (
                "Images", "Count", "Share (%)",
            ):
                return Qt.AlignRight | Qt.AlignVCenter

        return None


class InventoryProxy(QSortFilterProxyModel):
    """Search and sort source rows without changing image identities."""

    def __init__(self, parent=None):
        super().__init__(parent)

        self.terms = ()
        self.setDynamicSortFilter(True)
        self.setSortCaseSensitivity(Qt.CaseInsensitive)

    def set_query(self, text):
        terms = tuple(text.casefold().split())

        if terms == self.terms:
            return

        self.terms = terms
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row, source_parent):
        if not self.terms:
            return True

        row = self.sourceModel().rows[source_row]

        searchable = " ".join(
            str(value) for value in row
        ).casefold()

        return all(term in searchable for term in self.terms)

    def sort(self, column, order=Qt.AscendingOrder):
        model = self.sourceModel()
        if model is not None:
            model.sort(column, order)



def make_table(model, parent):
    view = QTableView(parent)
    view.setModel(model)
    view.setAlternatingRowColors(True)
    view.setSelectionBehavior(QAbstractItemView.SelectRows)
    view.setSelectionMode(QAbstractItemView.SingleSelection)
    view.setEditTriggers(QAbstractItemView.NoEditTriggers)
    view.verticalHeader().hide()
    header = view.horizontalHeader()
    header.setStretchLastSection(False)
    header.setMinimumSectionSize(
        view.fontMetrics().horizontalAdvance("000000") + 20
    )
    header.setSectionResizeMode(QHeaderView.Interactive)
    view.setWordWrap(False)
    view.setTextElideMode(Qt.ElideMiddle)
    return view


from time import monotonic
from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QProgressBar,
)


def build_inspection_page(
    self, layout, *,
    icon_name="view-statistics",
    description=(
        "Reading image properties, camera settings, "
        "capture dates and location metadata.\n"
        "Original images will not be modified."
    ),
):
    """Build the shared collection application's inspection page."""
    self.progress = QProgressBar()
    self.progress.setRange(0, 0)

    self.startup_page = QWidget()
    startup_layout = QVBoxLayout(self.startup_page)
    startup_layout.setContentsMargins(8, 6, 8, 6)
    startup_layout.setSpacing(4)

    self.startup_title = QLabel(tr("Analyzing image collection"))
    font = self.startup_title.font()
    font.setBold(True)
    self.startup_title.setFont(font)
    startup_layout.addWidget(self.startup_title)

    self.startup_description = QLabel(description)
    self.startup_description.setWordWrap(True)
    startup_layout.addWidget(self.startup_description)

    self.startup_count = QLabel(
        trn(
            "{count:,} selected source",
            "{count:,} selected sources",
            len(self.inputs),
        ).format(count=len(self.inputs))
    )
    startup_layout.addWidget(self.startup_count)
    startup_layout.addWidget(self.progress)

    self.summary.setAlignment(Qt.AlignLeft)
    self.summary.setWordWrap(True)
    startup_layout.addWidget(self.summary)

    self.startup_elapsed = QLabel(tr("Elapsed: {duration}").format(duration="0 s"))
    startup_layout.addWidget(self.startup_elapsed)

    layout.addWidget(self.startup_page, 0)

    self.started_at = monotonic()
    self.elapsed_timer = QTimer(self)
    self.elapsed_timer.setInterval(1000)
    self.elapsed_timer.timeout.connect(self.update_elapsed)
    self.elapsed_timer.start()


def update_elapsed(self):
    seconds = int(monotonic() - self.started_at)
    self.startup_elapsed.setText(
        tr("Elapsed: {duration}").format(duration=format_duration(seconds))
    )


def inspection_progress(self, completed, total, detail):
    if self.closing:
        return

    if total:
        self.progress.setRange(0, total)
        self.progress.setValue(completed)
        self.startup_count.setText(
            trn(
                "{completed:,} of {total:,} image inspected",
                "{completed:,} of {total:,} images inspected",
                total,
            ).format(completed=completed, total=total)
        )
    else:
        self.progress.setRange(0, 0)

    message = detail
    self.summary.setText(message)



def launch_collection_application(
    parent, script, arguments, paths, title,
):
    """Launch an existing image application with exact selected identities."""
    import sys
    from PySide6.QtCore import QProcess
    from PySide6.QtWidgets import QMessageBox
    from kim_selection import (
        prepare_selection_arguments,
        remove_selection_file,
    )

    paths = tuple(paths)

    if not paths:
        return False

    launcher = Path(__file__).with_name(script)

    if isinstance(arguments, str):
        arguments = (arguments,)

    command_args, selection_file = prepare_selection_arguments(
        ["-B", str(launcher), *arguments],
        paths,
    )

    started = False
    try:
        started, _ = QProcess.startDetached(
            sys.executable,
            command_args,
        )
    finally:
        if not started and selection_file is not None:
            remove_selection_file(selection_file)

    if not started:
        QMessageBox.warning(
            parent, title, tr("Could not open {title}.").format(title=title)
        )

    return started


def prepare_collection_inspection(window):
    """Reset the common collection inspection presentation."""
    from time import monotonic

    window.inspection_complete = False
    window.started_at = monotonic()
    window.elapsed_timer.start()

    window.startup_title.setText(tr("Analyzing image collection"))
    window.summary.setText(tr("Preparing image inspection…"))
    window.summary.show()

    window.startup_count.setText(
        trn(
            "{count:,} selected source",
            "{count:,} selected sources",
            len(window.inputs),
        ).format(count=len(window.inputs))
    )

    window.progress.setRange(0, 0)
    window.progress.show()
    window.startup_page.show()
    window.workspace.show()
    window.workspace.setEnabled(False)

    window.preview.set_path("")


def start_collection_worker(
    window, function, *,
    ready=None,
    report_progress=True,
    partial=None,
):
    """Start an owned, cancellable collection analysis worker."""
    worker = AnalysisWorker(None, window)

    if partial is not None:
        worker.partial.connect(partial)

    if report_progress:
        worker.function = lambda: function(
            worker.progress.emit,
            **({"partial": worker.publish_partial}
               if partial is not None else {}),
        )
        worker.progress.connect(window.inspection_progress)
    else:
        worker.function = function

    window.worker = worker

    worker.ready.connect(
        window.inspected if ready is None else ready
    )
    worker.failed.connect(window.failed)
    worker.finished.connect(window.worker_finished)

    window.set_busy(True)
    worker.start()


def release_collection_worker(window):
    """Release a completed collection worker before closing or reuse."""
    worker = window.worker
    window.worker = None

    if worker is not None:
        worker.wait()
        worker.deleteLater()

    window.elapsed_timer.stop()


def finish_collection_worker(window):
    """Release completed work and handle deferred window closing."""
    from PySide6.QtCore import QTimer

    release_collection_worker(window)
    window.workspace.setEnabled(True)
    window.elapsed_timer.stop()

    if window.closing:
        QTimer.singleShot(0, window.close)
        return False

    return True


def preview_idle(self):
    if self.closing and self.worker is None:
        QTimer.singleShot(0, self.close)


def run_collection_preparation(parent, count, function):
    """Run cancellable collection preparation using the shared worker."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QProgressDialog

    dialog = QProgressDialog(
        tr("Preparing geographic content…"),
        tr("Cancel"), 0, count, parent,
    )

    dialog.setWindowTitle(tr("Preparing geographic content"))
    dialog.setWindowModality(Qt.WindowModal)
    dialog.setMinimumDuration(0)
    dialog.setAutoClose(False)
    dialog.setAutoReset(False)

    result = {}
    worker = AnalysisWorker(
        lambda: function(worker.progress.emit),
        parent,
    )

    def completed(value):
        result["value"] = value

    def failed(message):
        result["error"] = str(message)

    def update(done, total, detail):
        dialog.setMaximum(total)
        dialog.setValue(done)
        dialog.setLabelText(detail)

    worker.ready.connect(completed)
    worker.failed.connect(failed)
    worker.progress.connect(update)
    worker.finished.connect(dialog.accept)
    dialog.canceled.connect(worker.cancelled.set)

    try:
        worker.start()
        dialog.exec()

        if worker.isRunning():
            worker.cancelled.set()
            worker.wait()

        if "error" in result:
            raise ValueError(result["error"])

        if "value" not in result:
            raise InterruptedError(
                "Geographic preparation cancelled."
            )

        return result["value"]

    finally:
        if worker.isRunning():
            worker.cancelled.set()
            worker.wait()

        worker.deleteLater()
        dialog.deleteLater()


class DistributionModel(TableModel):
    """Sort displayed statistics with their authoritative memberships."""

    def __init__(self, headers, parent=None):
        super().__init__(headers, parent)
        self.sort_values = []
        self.members = []
        self.sortable = False
        self.numeric_columns = frozenset()
        self.percentage_columns = frozenset()

    def data(self, index, role=Qt.DisplayRole):
        if index.isValid():
            column = index.column()
            if (
                role == Qt.TextAlignmentRole
                and column in self.numeric_columns
            ):
                return Qt.AlignRight | Qt.AlignVCenter

            if (
                role == Qt.UserRole
                and column in self.percentage_columns
                and index.row() < len(self.sort_values)
            ):
                return self.sort_values[index.row()][column]

        return super().data(index, role)

    def replace_analysis(
        self, headers, rows, members, sort_values,
        *, numeric_columns=(), percentage_columns=(),
    ):
        assert len(rows) == len(members) == len(sort_values)

        self.beginResetModel()
        self.headers = tuple(headers)
        self.rows = list(rows)
        self.members = list(members)
        self.sort_values = list(sort_values)
        self.sortable = bool(sort_values)
        self.numeric_columns = frozenset(numeric_columns)
        self.percentage_columns = frozenset(percentage_columns)
        self.endResetModel()

    def replace_distribution(self, rows, members, sort_values=()):
        assert len(rows) == len(members)

        self.beginResetModel()

        self.rows = list(rows)
        self.members = list(members)
        self.sort_values = list(sort_values)
        self.sortable = bool(sort_values)

        self.endResetModel()

    def sort(self, column, order=Qt.AscendingOrder):
        if not self.sortable:
            return

        if not 0 <= column < len(self.headers):
            return

        known = []
        missing = []

        for index, values in enumerate(self.sort_values):
            value = values[column]

            if value is None:
                missing.append(index)
            else:
                known.append(index)

        known.sort(
            key=lambda index: self.sort_values[index][column],
            reverse=order == Qt.DescendingOrder,
        )

        indices = known + missing

        if indices == list(range(len(self.rows))):
            return

        old_indexes = self.persistentIndexList()
        positions = {
            old: new
            for new, old in enumerate(indices)
        }

        self.layoutAboutToBeChanged.emit()

        self.rows = [self.rows[index] for index in indices]
        self.members = [self.members[index] for index in indices]
        self.sort_values = [
            self.sort_values[index] for index in indices
        ]

        new_indexes = [
            self.index(positions[index.row()], index.column())
            for index in old_indexes
        ]

        self.changePersistentIndexList(old_indexes, new_indexes)
        self.layoutChanged.emit()

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QApplication, QStyle, QStyledItemDelegate,
    QStyleOptionViewItem,
)

class ShareDelegate(QStyledItemDelegate):
    """Native distribution bars without an additional chart dependency."""

    def paint(self, painter, option, index):
        value = index.data(Qt.UserRole)

        if not isinstance(value, (int, float)):
            return super().paint(painter, option, index)

        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""

        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)

        rect = option.rect.adjusted(5, 4, -5, -4)
        bar = rect.adjusted(0, 0, 0, 0)
        bar.setWidth(round(rect.width() * max(0, min(100, value)) / 100))

        painter.save()
        painter.setOpacity(.35)
        painter.fillRect(bar, option.palette.brush(QPalette.Highlight))
        painter.restore()

        painter.save()
        role = (
            QPalette.HighlightedText
            if option.state & QStyle.State_Selected
            else QPalette.Text
        )
        painter.setPen(option.palette.color(role))
        painter.drawText(rect, Qt.AlignCenter, f"{value:.2f}%")
        painter.restore()
