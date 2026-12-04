#!/usr/bin/env python3
"""KIMng compression review with private preview encoding."""
from dataclasses import dataclass
import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap, QIcon

from kim_image_cache import OriginalImageCache
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QSplitter,
    QWidget,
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
    ReviewPreviewTask,
    configure_image_review_table,
    fit_review_rows,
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
        self, records, options, preview_cache, parent, index
    ):
        super().__init__(parent)
        self.records = records
        self.options = options
        self.preview_cache = preview_cache
        self.index = index

    def run(self):
        with inspection_context(cancelled=self.isInterruptionRequested):
            cache = self.preview_cache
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



@dataclass(frozen=True)
class ReviewOutcome:
    """Structured in-process outcome from Compression Review Changes."""
    action: str  # 'apply', 'back', 'cancel'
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
    preview_cache=None,
    replan_destination=None,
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

    # The inventory must remain scrollable when the comparison
    # panes and other controls consume the available height.
    table.setMinimumHeight(
        table.horizontalHeader().height()
        + min(2, table.rowCount()) * 56
        + 4
    )

    from PySide6.QtCore import QSettings

    split_settings = QSettings(
        "KIMng", "CompressReviewLayout"
    )

    inventory_host = QWidget(dialog)
    inventory_layout = QVBoxLayout(inventory_host)
    inventory_layout.setContentsMargins(0, 0, 0, 0)
    inventory_layout.setSpacing(6)
    inventory_layout.addWidget(table, 1)

    review_splitter = QSplitter(Qt.Vertical, dialog)
    review_splitter.setChildrenCollapsible(False)
    review_splitter.addWidget(inventory_host)

    layout.addWidget(review_splitter, 1)


    thumbnail_rows = set()
    thumbnail_pending = []
    thumbnail_task = None
    thumbnail_closed = False

    thumbnail_timer = QTimer(dialog)
    thumbnail_timer.setSingleShot(True)
    thumbnail_timer.setInterval(20)

    def thumbnail_completed(
        task, value, error, cancelled
    ):
        nonlocal thumbnail_task

        if thumbnail_task is not task:
            return

        thumbnail_task = None

        if (
            thumbnail_closed
            or dialog.pending_result is not None
        ):
            return

        if not cancelled and value is not None:
            index, source, expected, image = value

            current = records[index]

            if (
                current[0] == source
                and current[2] == "Ready"
                and tuple(current[4] or ())
                    == tuple(expected)
            ):
                try:
                    check_source(
                        Path(source), expected
                    )

                    if not image.isNull():
                        table.item(index, 0).setIcon(
                            _inventory_icon(image)
                        )

                    thumbnail_rows.add(index)

                except (OSError, ValueError):
                    pass

        elif not cancelled:
            index, source, expected = task.inventory

            current = records[index]

            if (
                current[0] == source
                and tuple(current[4] or ())
                    == tuple(expected)
            ):
                # A failed thumbnail is advisory. It
                # must not change approval eligibility.
                thumbnail_rows.add(index)

        if thumbnail_pending:
            thumbnail_timer.start()

    def load_visible_thumbnail():
        nonlocal thumbnail_task

        if (
            thumbnail_closed
            or dialog.pending_result is not None
            or thumbnail_task is not None
        ):
            return

        while thumbnail_pending:
            index = thumbnail_pending.pop(0)

            if index in thumbnail_rows:
                continue

            source, _, status, _, expected = records[index]

            if status != "Ready" or not expected:
                thumbnail_rows.add(index)
                continue

            expected = tuple(expected)

            # Avoid contending with the selected-image
            # preview for an already active source decode.
            if original_cache.decoding(source, expected):
                try:
                    check_source(Path(source), expected)
                except (OSError, ValueError):
                    thumbnail_rows.add(index)
                    continue

                thumbnail_pending.append(index)
                # Do not repeatedly wake the GUI at the
                # normal thumbnail dispatch frequency
                # while a selected-image decode is active.
                thumbnail_timer.start(100)
                return

            def render(
                index=index,
                source=source,
                expected=expected,
            ):
                image = original_cache.thumbnail(
                    source,
                    expected,
                    QSize(72, 54),
                )

                return (
                    index, source, expected, image
                )

            task = ReviewPreviewTask(
                render,
                thumbnail_completed,
                dialog,
            )

            task.inventory = (
                index, source, expected
            )

            thumbnail_task = task
            task.start()
            return

    def schedule_visible_thumbnails(*_):
        if (
            thumbnail_closed
            or dialog.pending_result is not None
        ):
            return

        from kim_review_ui import visible_inventory_rows

        active_index = (
            thumbnail_task.inventory[0]
            if thumbnail_task is not None
            else None
        )

        thumbnail_pending[:] = [
            index for index in visible_inventory_rows(
                table,
                buffer=1,
                fallback_rows=6,
                count=len(records),
            )
            if index not in thumbnail_rows
            and index != active_index
        ]

        if (
            thumbnail_pending
            and thumbnail_task is None
        ):
            thumbnail_timer.start()

    def stop_inventory_thumbnails(*_):
        nonlocal thumbnail_closed, thumbnail_task

        thumbnail_closed = True
        thumbnail_timer.stop()
        thumbnail_pending.clear()

        if thumbnail_task is not None:
            task = thumbnail_task
            thumbnail_task = None

            task.discard(wait=True)

    thumbnail_timer.timeout.connect(
        load_visible_thumbnail
    )

    table.verticalScrollBar().valueChanged.connect(
        schedule_visible_thumbnails
    )

    dialog.finished.connect(
        stop_inventory_thumbnails
    )

    dialog.finished.connect(
        lambda _: save_review_columns(
            table, "CompressReviewColumnsV2"
        )
    )

    details_button = QPushButton("Show details")
    details_button.setAutoDefault(False)
    details_button.setMinimumHeight(
        details_button.sizeHint().height()
    )
    inventory_layout.addWidget(details_button, 0, Qt.AlignLeft)

    details = QLabel()
    details.setWordWrap(True)
    details.setTextFormat(Qt.PlainText)
    details.setTextInteractionFlags(
        Qt.TextSelectableByMouse
    )
    details.hide()
    inventory_layout.addWidget(details)

    def toggle_details():
        visible = not details.isVisible()
        details.setVisible(visible)
        details_button.setText(
            "Hide details" if visible else "Show details"
        )
        layout.invalidate()
        layout.activate()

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
    comparison_host = QWidget(dialog)
    comparison_layout = QVBoxLayout(comparison_host)
    comparison_layout.setContentsMargins(0, 0, 0, 0)
    comparison_layout.addLayout(comparison, 1)

    review_splitter.addWidget(comparison_host)
    review_splitter.setStretchFactor(0, 3)
    review_splitter.setStretchFactor(1, 2)

    saved_sizes = split_settings.value(
        "sizes", [340, 220]
    )

    try:
        sizes = [int(value) for value in saved_sizes]
    except (TypeError, ValueError):
        sizes = [340, 220]

    if len(sizes) != 2 or min(sizes) <= 0:
        sizes = [340, 220]

    review_splitter.setSizes(sizes)

    dialog.finished.connect(
        lambda _: split_settings.setValue(
            "sizes", review_splitter.sizes()
        )
    )

    statistics = QLabel("Estimated size change: calculating…")
    statistics.setWordWrap(True)
    layout.addWidget(statistics)

    preview_note = QLabel(
        "Selected-image preview. Final size may vary."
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
            f"Original: {original_text}  |  "
            f"Estimated: {planned_text}  |  "
            f"Change: {change}"
        )

    def update_summary():
        blocked_total = blocked + len(errors)
        ready = len(records) - blocked_total

        message = f"{ready} Ready"

        if blocked_total:
            message += f"; {blocked_total} Blocked"

        message += "."

        if destination_dirty:
            message += " Updating destination."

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

    def edit_destination():
        nonlocal destination_dirty
        destination_dirty = True
        update_summary()

    def submit_destination(selected):
        nonlocal destination_dirty
        nonlocal destination
        nonlocal plan
        nonlocal records
        nonlocal blocked
        nonlocal plan_error

        destination_dirty = True
        update_summary()

        if replan_destination is None:
            plan_error = (
                "Destination replanning is unavailable."
            )
            update_summary()
            return

        try:
            updated_plan = replan_destination(
                selected,
                plan,
            )

            updated_records = compression_review_records(
                updated_plan
            )

            if len(updated_records) != len(records):
                raise ValueError(
                    "Source inventory changed. "
                    "Return to Settings and review again."
                )

            if [
                record[0] for record in updated_records
            ] != [
                record[0] for record in records
            ]:
                raise ValueError(
                    "Source order changed during replanning."
                )

            verify_plan(updated_plan)

        except (OSError, ValueError) as error:
            plan_error = str(error)
            destination_lifecycle.dirty = True
            destination_lifecycle.directory = destination
            update_summary()
            return

        # Existing preview workers were constructed
        # with the previous record list. They remain
        # safe only if the source identities and
        # encoding eligibility are unchanged.
        changed = [
            index
            for index, (old, new) in enumerate(
                zip(records, updated_records)
            )
            if old[4] != new[4]
            or old[2] != new[2]
        ]

        worker = dialog.preview_worker

        if (
            worker is not None
            and worker.index in changed
        ):
            worker.requestInterruption()
            worker.wait()

            # Discard queued results from the old
            # source identity before replacing records.
            worker.original_ready.disconnect(
                receive_original
            )
            worker.preview_unavailable.disconnect(
                receive_unavailable
            )
            worker.pair_ready.disconnect(
                receive_preview
            )

        if (
            thumbnail_task is not None
            and thumbnail_task.inventory[0] in changed
        ):
            thumbnail_task.requestInterruption()

        for index in changed:
            results.pop(index, None)
            unavailable.pop(index, None)
            originals.pop(index, None)
            errors.pop(index, None)

            thumbnail_rows.discard(index)

            table.item(index, 0).setIcon(QIcon())

        records = updated_records
        plan = updated_plan
        destination = selected

        blocked = sum(
            record[2] != "Ready"
            for record in records
        )

        plan_error = None

        # Preserve actual QTableWidgetItems and their
        # thumbnails instead of clearing the table.
        table.setUpdatesEnabled(False)

        try:
            for index, record in enumerate(records):
                source, target, status, note, _ = record

                for column, value in enumerate((
                    Path(source).name,
                    Path(target).name if target else "No output",
                    status,
                )):
                    item = table.item(index, column)

                    item.setText(
                        "Blocked"
                        if column == 2 and index in errors
                        else value
                    )

                    full_path = (
                        source, target, ""
                    )[column]

                    diagnostic = errors.get(index, note)

                    item.setToolTip(
                        full_path + chr(10) + diagnostic
                        if full_path
                        else diagnostic
                    )
        finally:
            table.setUpdatesEnabled(True)

        destination_controls.set_current(destination)

        destination_dirty = False

        update_details()
        update_summary()
        schedule_visible_thumbnails()
        start_selected_preview()

    def restore_destination():
        # Even when the user returns to the previous
        # directory, validate identities and collisions
        # instead of restoring a stale approval.
        submit_destination(destination)

    from kim_review_ui import DestinationReviewLifecycle

    destination_lifecycle = DestinationReviewLifecycle(
        destination_controls,
        dialog,
        invalidate=edit_destination,
        replan=submit_destination,
        unchanged=restore_destination,
    )

    destination_controls.entry.editingFinished.connect(
        destination_lifecycle.submit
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

        outcome_holder[0] = ReviewOutcome(
            "apply",
            destination,
            approved_plan=plan,
        )
        dialog.accept()

    row = QHBoxLayout()
    apply, _, _ = review_buttons(
        row, approve, dialog.reject,
        back=(lambda: (
            outcome_holder.__setitem__(
                0,
                ReviewOutcome(
                    "back",
                    destination,
                    approved_plan=plan,
                ),
            ),
            dialog.done(131),
        )) if interactive else None,
    )
    layout.addLayout(row)
    update_summary()

    from kim_review_ui import remember_image_review_size

    remember_image_review_size(
        dialog,
        "CompressReviewAdaptive",
        table,
    )
    resolved_artifacts = (
        artifact_dir if artifact_dir is not None
        else cache_dir.parent / "compress-artifacts"
    )
    if preview_cache is None:
        preview_cache = PreviewCache(
            cache_dir,
            artifact_directory=resolved_artifacts,
            original_cache=original_cache,
        )
    elif preview_cache.original_cache is None:
        preview_cache.original_cache = original_cache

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

        if current is not None:
            if (
                current.isRunning()
                and current.index != index
            ):
                current.requestInterruption()
            return

        worker = PreviewWorker(
            records, options, preview_cache, dialog, index
        )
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
        stop_inventory_thumbnails()
        worker = dialog.preview_worker
        if worker is not None:
            worker.requestInterruption()
            worker.wait()

    if result == QDialog.Accepted:
        return outcome_holder[0]
    if result == 131:
        return outcome_holder[0]
    return ReviewOutcome("cancel")
