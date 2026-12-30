#!/usr/bin/env python3
"""KIMng compression review with private preview encoding."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

from dataclasses import dataclass
import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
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
    QWidget,
)

from kim_compress_artifact import (
    CompressionOptions,
)
from kim_process import check_source, trace_milestone
from kim_preview import compression_review_records
from kim_plan_validation import verify_plan
from kim_review_classification import FULL, PARTIAL
from kim_review_ui import (
    DestinationControls,
    ReviewPreviewTask,
    configure_image_review_table,
    fit_review_rows,
    review_buttons,
    review_title,
    save_review_columns,
    set_review_actionable,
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


class CompressionReview(QDialog):
    def __init__(self):
        super().__init__()
        self.pending_result = None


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

    from kim_translation import tr, trn

    dialog = CompressionReview()
    dialog.setWindowTitle(review_title(tr("Compress")))
    layout = QVBoxLayout(dialog)

    eligible_count = sum(record[2] != "Excluded" for record in records)
    excluded_count = sum(record[2] == "Excluded" for record in records)
    heading_text = trn(
        "{count} eligible image",
        "{count} eligible images",
        eligible_count,
    ).format(count=eligible_count)
    if excluded_count:
        heading_text += " " + tr("({count} excluded)").format(count=excluded_count)
    heading_label = QLabel(heading_text)
    heading_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    layout.addWidget(heading_label)

    create = QRadioButton(
        tr("Create new files (originals untouched)")
    )
    overwrite = QRadioButton(
        tr("Overwrite originals (confirmation required)")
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


    inventory_host = QWidget(dialog)
    inventory_layout = QVBoxLayout(inventory_host)
    inventory_layout.setContentsMargins(0, 0, 0, 0)
    inventory_layout.setSpacing(6)
    inventory_layout.addWidget(table, 1)

    layout.addWidget(inventory_host, 1)


    from kim_review_ui import InventoryThumbnailScheduler

    record_index_by_source = {
        record[0]: idx for idx, record in enumerate(records)
    }

    def _thumb_is_busy(source, _item):
        idx = record_index_by_source.get(source)
        if idx is None:
            return False
        _, _, status, _, expected = records[idx]
        if status not in (FULL, PARTIAL, "Excluded") or len(expected or ()) != 5:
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
        if status not in (FULL, PARTIAL, "Excluded") or len(expected or ()) != 5:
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
                    and current[2] in (FULL, PARTIAL, "Excluded")
                    and tuple(current[4] or ()) == tuple(expected)
                ):
                    try:
                        check_source(Path(source), expected)
                        if image is not None and not image.isNull():
                            item.setIcon(_inventory_icon(image))
                            trace_milestone("gui.first_preview_ready")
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

    blocked = sum(record[2] == "Blocked" for record in records)
    errors = {}
    destination_dirty = False

    plan_error = None
    try:
        verify_review(plan, destination)
    except (OSError, ValueError) as error:
        plan_error = str(error)

    summary = QLabel()
    summary.setWordWrap(True)
    summary.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    layout.addWidget(summary)

    dialog.table = table
    dialog.details_button = details_button
    dialog.details = details

    def update_details():
        index = table.currentRow()
        if index < 0:
            details.clear()
            return
        source, target, status, note, _ = records[index]
        details.setText(
            f"{Path(source).name}: {status}. {errors.get(index, note)}"
            + ("\nOutput: " + target if target else "")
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
            record[2] == FULL and index not in errors
            for index, record in enumerate(records)
        )
        partial = sum(
            record[2] == PARTIAL and index not in errors
            for index, record in enumerate(records)
        )

        message = f"{ready} Ready"

        if partial:
            message += f"; {partial} Partial"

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

        set_review_actionable(
            apply,
            ready + partial > 0
            and not blocked
            and not errors
            and not destination_dirty
            and plan_error is None
        )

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

        if changed:
            thumbnail_scheduler.invalidate([records[i][0] for i in changed])

        for index in changed:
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

        from kim_plan_validation import (
            approved_targets_digest,
            preservation_approval_digest,
        )

        approved_plan = dict(
            plan,
            preservation_digest=preservation_approval_digest(plan),
            approved_targets_digest=approved_targets_digest(plan),
        )
        outcome_holder[0] = ReviewOutcome(
            "apply",
            destination,
            approved_plan=approved_plan,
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
    def selection_changed():
        update_details()

    table.itemSelectionChanged.connect(selection_changed)

    if records:
        table.selectRow(0)

    QTimer.singleShot(0, schedule_visible_thumbnails)

    try:
        result = dialog.exec()
    finally:
        stop_inventory_thumbnails()

    if result == QDialog.Accepted:
        return outcome_holder[0]
    if result == 131:
        return outcome_holder[0]
    return ReviewOutcome("cancel")
