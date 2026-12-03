#!/usr/bin/env python3
"""KIMng compression review with private preview encoding."""
from dataclasses import dataclass
import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap, QIcon

from kim_image_cache import OriginalImageCache
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QButtonGroup,
    QDialog,
    QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QPushButton, QRadioButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from kim_compress_artifact import (
    CompressionOptions,
)
from kim_process import check_source
from kim_compress_preview import PreviewCache, PreviewUnavailable
from kim_photo_selection import ImageCanvas
from kim_preview import compression_review_records, verify_plan
from kim_process import inspection_context, ProcessCancelled
from kim_review_ui import (
    DestinationControls,
    configure_image_review_table,
    fit_review_rows,
    remember_dialog_size,
    review_buttons,
    review_title,
    save_review_columns,
)


def _inventory_icon(image):
    """Fixed-size source thumbnail canvas for aligned filenames."""
    canvas = QPixmap(72, 48)
    canvas.fill(Qt.transparent)

    scaled = image.scaled(
        QSize(72, 48),
        Qt.KeepAspectRatio,
        Qt.SmoothTransformation,
    )

    painter = QPainter(canvas)
    try:
        painter.drawImage(
            (72 - scaled.width()) // 2,
            (48 - scaled.height()) // 2,
            scaled,
        )
    finally:
        painter.end()

    return QIcon(canvas)


class PreviewWorker(QThread):
    original_ready = Signal(int, object)
    preview_unavailable = Signal(int, str)
    pair_ready = Signal(int, object, str)

    def __init__(
        self, records, options, cache_path, parent, index
    ):
        super().__init__(parent)
        self.records = records
        self.options = options
        self.cache_path = cache_path
        self.index = index

    def run(self):
        with inspection_context(cancelled=self.isInterruptionRequested):
            try:
                cache = PreviewCache(
                    self.cache_path,
                    artifact_directory=getattr(
                        self, 'artifact_dir',
                        self.cache_path.parent / 'compress-artifacts',
                    ),
                    original_cache=self.original_cache,
                )
            except OSError as error:
                self.pair_ready.emit(
                    self.index, None, str(error)
                )
                return
            for index in (self.index,):
                source, _, status, _, source_identity = self.records[index]
                if self.isInterruptionRequested():
                    return
                if status != "Ready":
                    continue
                try:
                    result = cache.pair_info(
                        source, source_identity, self.options,
                        original_ready=lambda image, row=index:
                            self.original_ready.emit(row, image),
                    )
                except PreviewUnavailable as reason:
                    try:
                        check_source(Path(source), source_identity)
                    except (OSError, ValueError) as error:
                        self.pair_ready.emit(index, None, str(error))
                    else:
                        self.preview_unavailable.emit(index, str(reason))
                except ProcessCancelled:
                    return
                except Exception as error:
                    if self.isInterruptionRequested():
                        return
                    self.pair_ready.emit(index, None, str(error))
                else:
                    self.pair_ready.emit(index, result, "")


class CompressionReview(QDialog):
    """Wait for the owned preview worker before ending the review process."""

    def __init__(self):
        super().__init__()
        self.preview_worker = None
        self.pending_result = None

    def done(self, result):
        if self.preview_worker is not None and self.preview_worker.isRunning():
            if self.pending_result is None:
                self.pending_result = result
                self.setEnabled(False)
                self.preview_worker.requestInterruption()
            return
        super().done(result)

    def closeEvent(self, event):
        if self.preview_worker is not None and self.preview_worker.isRunning():
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)

    def preview_finished(self):
        if self.preview_worker is not None:
            self.preview_worker.wait()
        if self.pending_result is not None:
            self.done(self.pending_result)


@dataclass(frozen=True)
class ReviewOutcome:
    """Structured in-process outcome from Compression Review Changes."""
    action: str  # 'apply', 'back', 'directory', 'cancel'
    value: str = ""
    approved_plan: dict | None = None


def run_compression_review(
    plan: dict,
    *,
    policy: str,
    destination: str,
    interactive: bool,
    options: CompressionOptions,
    cache_dir: Path,
    artifact_dir: Path | None = None,
    original_cache=None,
) -> ReviewOutcome:
    """Run native Compression Review Changes in-process and return a structured outcome."""
    if policy not in ("create", "overwrite"):
        raise ValueError("Invalid compression policy")

    if policy != 'create':
        raise ValueError(
            'Overwrite publication is temporarily unavailable pending safe overwrite publication support.'
        )

    if (
        plan.get('operation') != 'compress'
        or plan.get('policy') != policy
        or not plan.get('entries')
    ):
        raise ValueError('Compression review plan does not match policy.')

    if CompressionOptions.from_args(*plan['config']['options']) != options:
        raise ValueError('Compression review settings do not match plan.')

    records = compression_review_records(plan)

    if original_cache is None:
        original_cache = OriginalImageCache()
    _app = QApplication.instance() or QApplication(sys.argv[:1])

    dialog = CompressionReview()
    dialog.setWindowTitle(review_title("Compress"))
    layout = QVBoxLayout(dialog)

    count = len(records)
    noun = "image" if count == 1 else "images"
    layout.addWidget(QLabel(f"{count} eligible {noun}"))
    layout.addWidget(QLabel("Save compressed images:"))

    create = QRadioButton(
        "Create new files (originals untouched)"
    )
    overwrite = QRadioButton(
        "Overwrite originals (confirmation required)"
    )
    overwrite.setEnabled(False)
    overwrite.setToolTip(
        "Temporarily unavailable pending safe overwrite publication support."
    )
    group = QButtonGroup(dialog)
    group.addButton(create)
    group.addButton(overwrite)

    policy_row = QHBoxLayout()
    policy_row.addWidget(create)
    policy_row.addWidget(overwrite)
    policy_row.addStretch()
    layout.addLayout(policy_row)

    create.setChecked(True)
    overwrite.setChecked(False)

    table = QTableWidget(len(records), 3)
    table.setHorizontalHeaderLabels([
        "Original", "Planned", "Status",
    ])

    configure_image_review_table(
        table,
        "CompressReviewColumnsV2",
        [360, 360, 100],
        compact_columns=(2,),
    )

    for index, (source, target, status, note, _) in enumerate(records):
        values = (
            Path(source).name,
            Path(target).name if target else "No output",
            status,
        )

        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            full_path = (source, target, "")[column]

            item.setToolTip(
                f"{full_path}\n{note}" if full_path else note
            )
            table.setItem(index, column, item)

    table.setIconSize(QSize(72, 48))

    vertical = table.verticalHeader()
    vertical.setSectionResizeMode(QHeaderView.Fixed)
    vertical.setDefaultSectionSize(60)

    fit_review_rows(table)

    # Shared row fitting may choose text-only row heights.
    # Compression has original thumbnails in its inventory.
    vertical.setMinimumSectionSize(56)
    vertical.setDefaultSectionSize(56)

    for index in range(table.rowCount()):
        table.setRowHeight(index, 56)

    table.setMinimumHeight(
        table.horizontalHeader().height()
        + min(4, table.rowCount()) * 56
        + 4
    )

    layout.addWidget(table)

    thumbnail_rows = set()
    thumbnail_pending = []

    thumbnail_timer = QTimer(dialog)
    thumbnail_timer.setSingleShot(True)
    thumbnail_timer.setInterval(20)

    def load_visible_thumbnail():
        if dialog.pending_result is not None:
            return

        if not thumbnail_pending:
            return

        index = thumbnail_pending.pop(0)

        if index in thumbnail_rows:
            if thumbnail_pending:
                thumbnail_timer.start()
            return

        source, _, status, _, expected = records[index]

        try:
            if status == "Ready" and expected:
                image = original_cache.thumbnail(
                    source, expected, QSize(72, 54)
                )

                if not image.isNull():
                    table.item(index, 0).setIcon(
                        _inventory_icon(image)
                    )
        except (OSError, ValueError):
            pass

        thumbnail_rows.add(index)

        if thumbnail_pending:
            thumbnail_timer.start()

    def schedule_visible_thumbnails(*_):
        if dialog.pending_result is not None:
            return

        first = max(0, table.rowAt(0))

        last = table.rowAt(
            max(0, table.viewport().height() - 1)
        )

        if last < 0:
            last = min(len(records) - 1, first + 5)

        thumbnail_pending[:] = [
            index
            for index in range(
                max(0, first - 1),
                min(len(records), last + 2),
            )
            if index not in thumbnail_rows
        ]

        if thumbnail_pending:
            thumbnail_timer.start()

    thumbnail_timer.timeout.connect(load_visible_thumbnail)
    table.verticalScrollBar().valueChanged.connect(
        schedule_visible_thumbnails
    )

    dialog.finished.connect(
        lambda _: thumbnail_timer.stop()
    )

    dialog.finished.connect(
        lambda _: save_review_columns(
            table, "CompressReviewColumnsV2"
        )
    )

    details_button = QPushButton("Show details")
    details_button.setAutoDefault(False)
    layout.addWidget(details_button, 0, Qt.AlignLeft)

    details = QLabel()
    details.setWordWrap(True)
    details.setTextFormat(Qt.PlainText)
    details.setTextInteractionFlags(
        Qt.TextSelectableByMouse
    )
    details.hide()
    layout.addWidget(details)

    def toggle_details():
        visible = not details.isVisible()
        details.setVisible(visible)
        details_button.setText(
            "Hide details" if visible else "Show details"
        )

    details_button.clicked.connect(toggle_details)

    comparison = QHBoxLayout()
    canvases = []
    for name in ("Original", "Planned"):
        pane = QVBoxLayout()
        pane.addWidget(QLabel(name))
        canvas = ImageCanvas(dialog)
        canvas.setAccessibleName(f"{name} compression preview")
        canvas.setMinimumHeight(145)
        pane.addWidget(canvas, 1)
        comparison.addLayout(pane, 1)
        canvases.append(canvas)
    layout.addLayout(comparison, 3)

    statistics = QLabel("Estimated size change: calculating…")
    statistics.setWordWrap(True)
    layout.addWidget(statistics)

    preview_note = QLabel(
        "Previews are generated for the selected image. "
        "Final size may vary with metadata."
    )
    preview_note.setWordWrap(True)
    layout.addWidget(preview_note)

    blocked = sum(record[2] != "Ready" for record in records)
    results = {}
    unavailable = {}
    originals = {}
    errors = {}
    destination_dirty = False

    plan_error = None
    try:
        verify_plan(plan)
    except (OSError, ValueError) as error:
        plan_error = str(error)

    preview_request = [None]
    summary = QLabel()
    summary.setWordWrap(True)
    layout.addWidget(summary)

    def display_size(value):
        if value >= 1024**2:
            return f"{value / 1024**2:.2f} MiB"
        if value >= 1024:
            return f"{value / 1024:.1f} KiB"
        return f"{value:,} bytes"

    def update_details():
        index = table.currentRow()
        if index < 0:
            return
        source, target, status, note, _ = records[index]
        error = errors.get(index)
        limitation = unavailable.get(index)
        result = results.get(index)

        state = (
            "Blocked" if error else
            status
        )

        details.setText(
            f"{Path(source).name}: {state}. "
            f"{error or limitation or note}"
            + ("\nOutput: " + target if target else "")
        )

        pair, encoded_bytes = (
            result if result is not None else ((), None)
        )

        for column, canvas in enumerate(canvases):
            if pair:
                canvas.image = QImage(pair[column])
            elif column == 0 and index in originals and not error:
                canvas.image = originals[index]
            else:
                canvas.image = QImage()

            if error or status != "Ready":
                canvas.message = "Preview unavailable"
            elif limitation:
                canvas.message = (
                    "Original preview unavailable" if column == 0
                    else limitation
                )
            elif column == 0:
                canvas.message = "Loading original…"
            else:
                canvas.message = "Generating compression preview…"

            canvas.update()

        try:
            original_bytes = records[index][4][2]
        except (ValueError, IndexError):
            original_bytes = None

        original_text = (
            display_size(original_bytes)
            if original_bytes is not None else "Unavailable"
        )

        planned_text = (
            display_size(encoded_bytes)
            if encoded_bytes is not None else
            "Unavailable" if limitation or error or status != "Ready"
            else "Calculating…"
        )

        if original_bytes and encoded_bytes is not None:
            difference = original_bytes - encoded_bytes
            percent = 100 * abs(difference) / original_bytes

            if difference > 0:
                change = (
                    f"Reduction: {display_size(difference)} "
                    f"({percent:.1f}%)"
                )
            elif difference < 0:
                change = (
                    f"Increase: {display_size(-difference)} "
                    f"({percent:.1f}%)"
                )
            else:
                change = "No size change"
        else:
            change = (
                "Unavailable" if limitation or error or status != "Ready"
                else "Calculating…"
            )

        statistics.setText(
            f"Original size: {original_text}  |  "
            f"Estimated output: {planned_text}  |  "
            f"Estimated change: {change}"
        )

    def update_summary():
        blocked_total = blocked + len(errors)
        ready = len(records) - blocked_total

        message = f"{ready} Ready"

        if blocked_total:
            message += f"; {blocked_total} Blocked"

        message += "."

        if plan_error:
            message += " " + plan_error

        summary.setText(message)

        apply.setEnabled(
            bool(records)
            and not blocked
            and not errors
            and not destination_dirty
            and plan_error is None
        )

    def receive_original(index, image):
        if dialog.pending_result is not None:
            return

        if not image.isNull():
            thumbnail = image.scaled(
                QSize(72, 54),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )

            table.item(index, 0).setIcon(
                _inventory_icon(thumbnail)
            )
            thumbnail_rows.add(index)

        if table.currentRow() == index:
            originals.clear()
            originals[index] = image
            update_details()

    def receive_unavailable(index, message):
        if dialog.pending_result is not None:
            return

        unavailable[index] = message
        item = table.item(index, 2)
        item.setText("Ready")
        item.setToolTip(message)

        if table.currentRow() == index:
            update_details()

        update_summary()

    def receive_preview(index, pair, error):
        if dialog.pending_result is not None:
            return
        unavailable.pop(index, None)
        originals.pop(index, None)

        if error:
            results.pop(index, None)
            errors[index] = error
            item = table.item(index, 2)
            item.setText("Blocked")
            item.setToolTip(error)
        else:
            results[index] = pair
            table.item(index, 2).setText("Ready")
        if table.currentRow() == index:
            update_details()
        update_summary()

    destination_controls = DestinationControls(
        destination,
        str(Path(records[0][0]).parent),
        "Choose compression destination",
        preserve_alias=True,
        parent=dialog,
    )
    layout.addWidget(destination_controls)

    outcome_holder = [ReviewOutcome("cancel")]

    def request_change(action, value, code):
        outcome_holder[0] = ReviewOutcome(action, value)
        dialog.done(code)

    def edit_destination():
        nonlocal destination_dirty
        destination_dirty = True
        update_summary()

    def submit_destination(selected):
        nonlocal destination_dirty
        if selected != destination:
            request_change("directory", selected, 130)
        else:
            destination_controls.set_current(destination)
            destination_dirty = False
            update_summary()

    destination_controls.edited.connect(edit_destination)
    destination_controls.submitted.connect(submit_destination)
    destination_controls.entry.editingFinished.connect(
        destination_controls.submit
    )

    def approve():
        if not apply.isEnabled():
            return
        for index, (source, _, _, _, source_identity) in enumerate(records):
            try:
                check_source(Path(source), source_identity)
            except (OSError, ValueError) as error:
                results.pop(index, None)
                receive_preview(index, None, str(error))
        if not apply.isEnabled():
            return
        try:
            verify_plan(plan)
        except (OSError, ValueError) as error:
            apply.setEnabled(False)
            QMessageBox.critical(
                dialog,
                'Compression approval is no longer valid',
                str(error) + '\n\nReopen Review Changes.',
            )
            return

        outcome_holder[0] = ReviewOutcome("apply", approved_plan=plan)
        dialog.accept()

    row = QHBoxLayout()
    apply, _, _ = review_buttons(
        row, approve, dialog.reject,
        back=(lambda: (
            outcome_holder.__setitem__(0, ReviewOutcome("back")),
            dialog.done(131),
        )) if interactive else None,
    )
    layout.addLayout(row)
    update_summary()

    height = dialog.minimumSizeHint().height()
    remember_dialog_size(
        dialog, "CompressReviewV2", QSize(950, height)
    )
    resolved_artifacts = (
        artifact_dir if artifact_dir is not None
        else cache_dir.parent / "compress-artifacts"
    )
    def start_selected_preview():
        if dialog.pending_result is not None:
            return

        index = preview_request[0]

        if index is None or index < 0:
            return

        if (
            index in results
            or index in unavailable
            or index in errors
            or records[index][2] != "Ready"
        ):
            return

        current = dialog.preview_worker

        if current is not None and current.isRunning():
            if current.index != index:
                current.requestInterruption()
            return

        worker = PreviewWorker(
            records, options, cache_dir, dialog, index
        )
        worker.artifact_dir = resolved_artifacts
        worker.original_cache = original_cache
        dialog.preview_worker = worker

        worker.original_ready.connect(receive_original)
        worker.preview_unavailable.connect(receive_unavailable)
        worker.pair_ready.connect(receive_preview)

        def finished():
            worker.wait()

            if dialog.preview_worker is worker:
                dialog.preview_worker = None

            worker.deleteLater()

            if dialog.pending_result is not None:
                dialog.done(dialog.pending_result)
                return

            start_selected_preview()

        worker.finished.connect(finished)
        worker.start()

    def selection_changed():
        preview_request[0] = table.currentRow()
        index = preview_request[0]

        if index is not None and index >= 0:
            source, _, status, _, expected = records[index]

            if status == "Ready" and expected:
                try:
                    cached = original_cache.peek(
                        source, expected
                    )

                    if cached is not None:
                        originals.clear()
                        originals[index] = cached
                except (OSError, ValueError):
                    pass

        update_details()
        start_selected_preview()

    table.itemSelectionChanged.connect(selection_changed)

    if records:
        table.selectRow(0)

    QTimer.singleShot(0, schedule_visible_thumbnails)

    try:
        result = dialog.exec()
    finally:
        thumbnail_timer.stop()
        worker = dialog.preview_worker
        if worker is not None:
            worker.requestInterruption()
            worker.wait()

    if result == QDialog.Accepted:
        return outcome_holder[0]
    if result in (130, 131):
        return outcome_holder[0]
    return ReviewOutcome("cancel")
