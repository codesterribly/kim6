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


def storage_text(size):
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:,.1f} {unit}"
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


def inspect_collection_observations(inputs, priority, progress=None):
    """Inspect a collection once, retaining unsupported observations."""
    paths = qualify_sources(inputs)

    if progress:
        progress(0, len(paths), "Inspecting image metadata")

    observations = inspect_images(
        paths,
        priority=priority,
        progress=progress,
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


def inspect_collection(inputs, priority, progress=None):
    """Existing Image Statistics inspection contract."""
    observations, excluded = inspect_collection_observations(
        inputs, priority, progress
    )

    if progress:
        progress(0, 0, "Calculating collection statistics")

    statistics = summarize(observations)

    return (
        statistics,
        geographic_statistics(statistics.observations.values()),
        chronological_statistics(statistics.observations.values()),
        excluded,
    )



class AnalysisWorker(QThread):
    ready = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int, str)

    def __init__(self, function, parent=None):
        super().__init__(parent)
        self.function = function
        self.cancelled = threading.Event()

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

    def replace(self, rows):
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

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

    def lessThan(self, left, right):
        model = self.sourceModel()

        left_row = model.rows[left.row()]
        right_row = model.rows[right.row()]
        column = left.column()

        def key(row):
            value = row[column]

            return (
                not bool(value),
                str(value).casefold(),
                str(row[-1]).casefold(),
            )

        return key(left_row) < key(right_row)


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
    startup_layout.addStretch(1)

    startup_icon = QLabel()
    startup_icon.setAlignment(Qt.AlignCenter)

    icon = QIcon.fromTheme(icon_name)
    if not icon.isNull():
        startup_icon.setPixmap(icon.pixmap(64, 64))

    startup_layout.addWidget(startup_icon)

    self.startup_title = QLabel("Analyzing image collection")
    self.startup_title.setAlignment(Qt.AlignCenter)

    font = self.startup_title.font()
    font.setBold(True)
    font.setPointSizeF(font.pointSizeF() * 1.5)
    self.startup_title.setFont(font)

    startup_layout.addWidget(self.startup_title)

    self.startup_description = QLabel(description)
    self.startup_description.setWordWrap(True)
    self.startup_description.setAlignment(Qt.AlignCenter)
    startup_layout.addWidget(self.startup_description)

    progress_panel = QWidget()
    progress_layout = QVBoxLayout(progress_panel)
    progress_layout.setContentsMargins(12, 12, 12, 12)
    progress_layout.setSpacing(8)

    self.startup_count = QLabel(
        f"{len(self.inputs):,} selected sources"
    )
    self.startup_count.setAlignment(Qt.AlignCenter)
    progress_layout.addWidget(self.startup_count)

    progress_layout.addWidget(self.progress)

    self.summary.setAlignment(Qt.AlignCenter)
    progress_layout.addWidget(self.summary)

    self.startup_elapsed = QLabel("Elapsed: 0 s")
    self.startup_elapsed.setAlignment(Qt.AlignCenter)
    progress_layout.addWidget(self.startup_elapsed)

    progress_panel.setMaximumWidth(720)

    startup_layout.addWidget(
        progress_panel, 0, Qt.AlignHCenter
    )

    startup_layout.addStretch(2)

    layout.addWidget(self.startup_page, 1)

    self.started_at = monotonic()
    self.elapsed_timer = QTimer(self)
    self.elapsed_timer.setInterval(1000)
    self.elapsed_timer.timeout.connect(self.update_elapsed)
    self.elapsed_timer.start()


def update_elapsed(self):
    seconds = int(monotonic() - self.started_at)
    minutes, seconds = divmod(seconds, 60)

    elapsed = (
        f"{minutes} min {seconds} s"
        if minutes else f"{seconds} s"
    )

    self.startup_elapsed.setText("Elapsed: " + elapsed)


def inspection_progress(self, completed, total, detail):
    if self.closing:
        return

    if total:
        self.progress.setRange(0, total)
        self.progress.setValue(completed)
        self.startup_count.setText(
            f"{completed:,} of {total:,} inspection inputs"
        )
    else:
        self.progress.setRange(0, 0)

    message = Path(detail).name if completed else detail
    self.summary.setText(message)



def launch_collection_application(
    parent, script, arguments, paths, title,
):
    """Launch an existing image application with exact selected identities."""
    import sys
    from PySide6.QtCore import QProcess
    from PySide6.QtWidgets import QMessageBox

    paths = tuple(paths)

    if not paths:
        return False

    launcher = Path(__file__).with_name(script)

    if isinstance(arguments, str):
        arguments = (arguments,)

    started, _ = QProcess.startDetached(
        sys.executable,
        ["-B", str(launcher), *arguments, "--", *paths],
    )

    if not started:
        QMessageBox.warning(
            parent, title, "Could not open " + title + "."
        )

    return started


def prepare_collection_inspection(window):
    """Reset the common collection inspection presentation."""
    from time import monotonic

    window.started_at = monotonic()
    window.elapsed_timer.start()

    window.startup_title.setText("Analyzing image collection")
    window.summary.setText("Preparing image inspection…")
    window.summary.show()

    window.startup_count.setText(
        f"{len(window.inputs):,} selected sources"
    )

    window.progress.setRange(0, 0)
    window.progress.show()
    window.startup_page.show()
    window.workspace.hide()

    window.preview.set_path("")


def start_collection_worker(
    window, function, *,
    ready=None,
    report_progress=True,
):
    """Start an owned, cancellable collection analysis worker."""
    worker = AnalysisWorker(None, window)

    if report_progress:
        worker.function = lambda: function(
            worker.progress.emit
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
        "Preparing geographic content…",
        "Cancel", 0, count, parent,
    )

    dialog.setWindowTitle("Preparing geographic content")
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
