#!/usr/bin/env python3
"""KIMng compression review with private preview encoding."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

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
    QSizePolicy,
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
    if image is None or image.isNull():
        return QIcon()

    scaled = image.scaled(
        QSize(72, 48),
        Qt.KeepAspectRatio,
        Qt.SmoothTransformation,
    )
    if scaled.isNull():
        return QIcon()

    canvas = QPixmap(72, 48)
    if canvas.isNull():
        return QIcon()
    canvas.fill(Qt.transparent)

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
                if status == "Excluded":
                    if (
                        len(source_identity or ()) != 5
                        or cache.original_cache is None
                    ):
                        continue
                    try:
                        image = cache.original_cache.get(
                            source, source_identity
                        )
                    except ProcessCancelled:
                        return
                    except Exception:
                        if self.isInterruptionRequested():
                            return
                        self.original_ready.emit(index, QImage())
                    else:
                        self.original_ready.emit(index, image)
                    continue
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
    draft_plan: dict | None = None


def run_compression_review(
    plan: dict,
    *,
    sources, affix, position, option_args,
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

    selected = tuple(sources)

    collision_policy = plan['config']['collision_policy']

    if collision_policy not in ('number', 'skip', 'block'):
        raise ValueError('Invalid Compression collision policy.')

    review_config = {
        'options': list(option_args),
        'collision_policy': collision_policy,
    }

    def verify_review(current, directory):
        from kim_destination import (
            CollisionSkippedError,
            DestinationReservations,
        )
        from kim_preview import (
            allocate_derivative,
            derivative_filename_seed,
            reviewed_inventory,
        )

        entries = current['entries']

        if reviewed_inventory(
            current, 'compress', policy, review_config, selected
        ):
            raise ValueError('The compression review contains blocked images.')

        verify_plan(current)

        reserved = DestinationReservations()

        for entry in entries:
            source = entry['source']
            seed = derivative_filename_seed(source, affix, position)

            try:
                target, snapshot = allocate_derivative(
                    source, seed, directory, reserved,
                    collision_policy=collision_policy,
                )
            except CollisionSkippedError:
                if entry['status'] != 'skip' or entry.get('target'):
                    raise ValueError(
                        'Compression collision changed after review.'
                    )
                continue

            if (
                entry['status'] != 'change'
                or entry.get('publication') != 'create'
                or target != entry.get('target')
                or snapshot != entry.get('destination')
            ):
                raise ValueError(
                    'Compression output changed after review.'
                )

    records = compression_review_records(plan)

    if original_cache is None and preview_cache is not None:
        original_cache = getattr(preview_cache, "original_cache", None)
    if original_cache is None:
        original_cache = OriginalImageCache()
    _app = QApplication.instance() or QApplication(sys.argv[:1])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(_app, _kimng_gui_trace_started)

    dialog = CompressionReview()
    dialog.setWindowTitle(review_title("Compress"))
    layout = QVBoxLayout(dialog)

    eligible_count = sum(record[2] != "Excluded" for record in records)
    excluded_count = sum(record[2] == "Excluded" for record in records)
    noun = "image" if eligible_count == 1 else "images"
    heading_text = f"{eligible_count} eligible {noun}"
    if excluded_count:
        heading_text += f" ({excluded_count} excluded)"
    heading_label = QLabel(heading_text)
    heading_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    layout.addWidget(heading_label)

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

    fit_review_rows(table, expandable=True, resize_rows=False)

    # Shared row fitting may choose text-only row heights.
    # Compression has original thumbnails in its inventory; QHeaderView.Fixed
    # applies defaultSectionSize(56) to all rows without an O(N) Python loop.
    vertical.setMinimumSectionSize(56)
    vertical.setDefaultSectionSize(56)

    # Allow the inventory to absorb available vertical space when the dialog is
    # enlarged or maximized while keeping a compact minimum for splitter drags.
    table.setMaximumHeight(16777215)
    table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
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


    from kim_review_ui import InventoryThumbnailScheduler

    record_index_by_source = {
        record[0]: idx for idx, record in enumerate(records)
    }

    def _thumb_is_busy(source, _item):
        idx = record_index_by_source.get(source)
        if idx is None:
            return False
        _, _, status, _, expected = records[idx]
        if status not in ("Ready", "Excluded") or len(expected or ()) != 5:
            return False
        expected_tuple = tuple(expected)
        if original_cache.decoding(source, expected_tuple):
            try:
                check_source(Path(source), expected_tuple)
            except (OSError, ValueError):
                thumbnail_scheduler.mark_loaded(source)
                return False
            return True
        return False

    def _thumb_prepare(source, _item):
        idx = record_index_by_source.get(source)
        if idx is None:
            return None
        _, _, status, _, expected = records[idx]
        if status not in ("Ready", "Excluded") or len(expected or ()) != 5:
            thumbnail_scheduler.mark_loaded(source)
            return None
        return tuple(expected)

    def _thumb_render(source, expected_tuple):
        image = original_cache.thumbnail(
            source,
            expected_tuple,
            QSize(72, 54),
        )
        return (expected_tuple, image)

    def _thumb_apply(source, item, value, error):
        if value is not None:
            expected, image = value
            idx = record_index_by_source.get(source)
            if idx is not None:
                current = records[idx]
                if (
                    current[0] == source
                    and current[2] in ("Ready", "Excluded")
                    and tuple(current[4] or ()) == tuple(expected)
                ):
                    try:
                        check_source(Path(source), expected)
                        if image is not None and not image.isNull():
                            item.setIcon(_inventory_icon(image))
                    except (OSError, ValueError):
                        pass
        return True

    thumbnail_scheduler = InventoryThumbnailScheduler(
        table,
        dialog,
        render_fn=_thumb_render,
        apply_fn=_thumb_apply,
        key_fn=lambda item: item.data(Qt.UserRole),
        prepare_fn=_thumb_prepare,
        is_eligible_fn=lambda: dialog.pending_result is None,
        is_busy_fn=_thumb_is_busy,
        buffer=1,
        fallback_rows=6,
        interval_ms=20,
        busy_interval_ms=100,
    )
    for index, record in enumerate(records):
        col0 = table.item(index, 0)
        if col0 is not None:
            col0.setData(Qt.UserRole, record[0])
            thumbnail_scheduler.bind_item(record[0], col0)

    schedule_visible_thumbnails = thumbnail_scheduler.schedule
    stop_inventory_thumbnails = thumbnail_scheduler.shutdown

    dialog.finished.connect(
        lambda _: save_review_columns(
            table, "CompressReviewColumnsV2"
        )
    )

    details_button = QPushButton("Show details")
    details_button.setAutoDefault(False)
    details_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    details_button.setMinimumHeight(
        details_button.sizeHint().height()
    )
    inventory_layout.addWidget(details_button, 0, Qt.AlignLeft)

    details = QLabel()
    details.setWordWrap(True)
    details.setTextFormat(Qt.PlainText)
    details.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
    details.setTextInteractionFlags(
        Qt.TextSelectableByMouse
    )
    details.hide()
    inventory_layout.addWidget(details, 0)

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
        from kim_ui import information_summary

        heading = QLabel(name)
        information_summary(heading)
        pane.addWidget(heading)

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
    from kim_ui import information_summary
    information_summary(statistics)
    statistics.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    layout.addWidget(statistics)

    preview_note = QLabel(
        "Selected-image preview. Final size may vary."
    )
    preview_note.setWordWrap(True)
    preview_note.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    layout.addWidget(preview_note)

    blocked = sum(record[2] == "Blocked" for record in records)
    results = {}
    unavailable = {}
    originals = {}
    excluded_original_unavailable = set()
    errors = {}
    destination_dirty = False

    plan_error = None
    try:
        verify_review(plan, destination)
    except (OSError, ValueError) as error:
        plan_error = str(error)

    preview_request = [None]
    summary = QLabel()
    summary.setWordWrap(True)
    summary.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    layout.addWidget(summary)

    dialog.table = table
    dialog.details_button = details_button
    dialog.details = details
    dialog.review_splitter = review_splitter
    dialog.canvases = tuple(canvases)
    dialog._originals_ref = originals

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
            if pair and status == "Ready":
                canvas.image = QImage(pair[column])
            elif column == 0 and index in originals and not error:
                canvas.image = originals[index]
            else:
                canvas.image = QImage()

            if status == "Excluded":
                if column == 0:
                    has_id = len(records[index][4] or ()) == 5
                    canvas.message = (
                        "Loading original…"
                        if has_id and index not in excluded_original_unavailable
                        else "Original preview unavailable"
                    )
                else:
                    canvas.message = "No output planned"
            elif error or status != "Ready":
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
        excluded_total = sum(
            record[2] == "Excluded" for record in records
        )
        skipped = sum(
            record[2] == "Skipped" and index not in errors
            for index, record in enumerate(records)
        )
        ready = sum(
            record[2] == "Ready" and index not in errors
            for index, record in enumerate(records)
        )

        message = f"{ready} Ready"

        if skipped:
            message += f"; {skipped} Skipped"

        if excluded_total:
            message += f"; {excluded_total} Excluded"

        if blocked_total:
            message += f"; {blocked_total} Blocked"

        message += "."

        if destination_dirty:
            message += " Updating destination."

        if plan_error:
            message += " " + plan_error

        summary.setText(message)

        apply.setEnabled(
            ready > 0
            and not blocked
            and not errors
            and not destination_dirty
            and plan_error is None
        )

    def receive_original(index, image):
        if (
            dialog.pending_result is not None
            or records[index][2] not in ("Ready", "Excluded")
        ):
            return

        source, _, status, _, expected = records[index]
        if len(expected or ()) != 5:
            if status == "Excluded":
                excluded_original_unavailable.add(index)
                if table.currentRow() == index:
                    originals.clear()
                    update_details()
            return

        try:
            check_source(Path(source), tuple(expected))
        except (OSError, ValueError):
            if status == "Excluded":
                excluded_original_unavailable.add(index)
                if table.currentRow() == index:
                    originals.clear()
                    update_details()
            return

        if image is not None and not image.isNull():
            thumbnail = image.scaled(
                QSize(72, 54),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )

            table.item(index, 0).setIcon(
                _inventory_icon(thumbnail)
            )
            thumbnail_scheduler.mark_loaded(source)
        elif status == "Excluded":
            excluded_original_unavailable.add(index)

        if table.currentRow() == index:
            originals.clear()
            if image is not None and not image.isNull():
                originals[index] = image
            update_details()

    def receive_unavailable(index, message):
        if (
            dialog.pending_result is not None
            or records[index][2] != "Ready"
        ):
            return

        unavailable[index] = message
        item = table.item(index, 2)
        item.setText("Ready")
        item.setToolTip(message)

        if table.currentRow() == index:
            update_details()

        update_summary()

    def receive_preview(index, pair, error):
        if (
            dialog.pending_result is not None
            or records[index][2] != "Ready"
        ):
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
            return False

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

            verify_review(updated_plan, selected)

        except (OSError, ValueError) as error:
            plan_error = str(error)
            update_summary()
            return False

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

        if changed:
            thumbnail_scheduler.invalidate([records[i][0] for i in changed])

        for index in changed:
            results.pop(index, None)
            unavailable.pop(index, None)
            originals.pop(index, None)
            errors.pop(index, None)

            table.item(index, 0).setIcon(QIcon())

        records = updated_records
        plan = updated_plan
        destination = selected

        blocked = sum(
            record[2] == "Blocked"
            for record in records
        )

        plan_error = None

        # Preserve actual QTableWidgetItems and their
        # thumbnails instead of clearing the table; update only changed cells.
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
                    text = (
                        "Blocked"
                        if column == 2 and index in errors
                        else value
                    )
                    if item.text() != text:
                        item.setText(text)

                    full_path = (
                        source, target, ""
                    )[column]

                    diagnostic = errors.get(index, note)
                    tip = (
                        full_path + chr(10) + diagnostic
                        if full_path
                        else diagnostic
                    )
                    if item.toolTip() != tip:
                        item.setToolTip(tip)
        finally:
            table.setUpdatesEnabled(True)

        destination_controls.set_current(destination)

        destination_dirty = False

        update_details()
        update_summary()
        schedule_visible_thumbnails()
        start_selected_preview()
        return True

    def restore_destination():
        # Even when the user returns to the previous
        # directory, validate identities and collisions
        # instead of restoring a stale approval.
        return submit_destination(destination)

    from kim_review_ui import DestinationReviewLifecycle

    destination_lifecycle = DestinationReviewLifecycle(
        destination_controls,
        dialog,
        invalidate=edit_destination,
        replan=submit_destination,
        unchanged=restore_destination,
    )

    destination_controls.chooser_opened.connect(thumbnail_scheduler.pause)
    destination_controls.chooser_closed.connect(thumbnail_scheduler.resume)

    destination_controls.entry.editingFinished.connect(
        destination_lifecycle.submit
    )

    def approve():
        nonlocal plan_error
        if not apply.isEnabled():
            return
        for index, (source, _, status, _, source_identity) in enumerate(records):
            if status == "Excluded":
                continue
            try:
                check_source(Path(source), source_identity)
            except (OSError, ValueError) as error:
                results.pop(index, None)
                errors[index] = str(error)
                table.item(index, 2).setText("Blocked")
                table.item(index, 2).setToolTip(str(error))

        update_summary()

        if not apply.isEnabled():
            return
        try:
            verify_review(plan, destination)
        except (OSError, ValueError) as error:
            plan_error = str(error)
            update_summary()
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
                    draft_plan=plan,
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

        status = records[index][2]
        if status == "Ready":
            if (
                index in results
                or index in unavailable
                or index in errors
            ):
                return
        elif status == "Excluded":
            if (
                len(records[index][4] or ()) != 5
                or index in originals
                or index in excluded_original_unavailable
            ):
                return
        else:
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
        originals.clear()

        if index is not None and index >= 0:
            source, _, status, _, expected = records[index]

            if status in ("Ready", "Excluded") and len(expected or ()) == 5:
                try:
                    cached = original_cache.peek(
                        source, expected
                    )

                    if cached is not None:
                        originals[index] = cached
                except (OSError, ValueError):
                    if status == "Excluded":
                        excluded_original_unavailable.add(index)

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
