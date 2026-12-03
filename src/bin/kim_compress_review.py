#!/usr/bin/env python3
"""KIMng compression review with private preview encoding."""
from dataclasses import dataclass
import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QButtonGroup,
    QDialog,
    QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QPushButton, QRadioButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from kim_compress_preview import (
    CompressionOptions, PreviewCache, PreviewUnavailable,
    check_source, planned_token,
)
from kim_photo_selection import ImageCanvas
from kim_preview import compression_review_records, save_plan, verify_plan
from kim_process import inspection_context
from kim_review_ui import (
    DestinationControls,
    configure_image_review_table,
    fit_review_rows,
    remember_dialog_size,
    review_buttons,
    review_title,
    save_review_columns,
)



def load_plan(filename):
    plan = json.loads(Path(filename).read_text())

    if (
        plan.get('operation') != 'compress'
        or plan.get('policy') not in ('create', 'overwrite')
        or not plan.get('entries')
    ):
        raise ValueError('Invalid compression review plan.')

    return plan



class PreviewWorker(QThread):
    original_ready = Signal(int, object)
    preview_unavailable = Signal(int, str)
    pair_ready = Signal(int, object, str)

    def __init__(self, records, options, cache_path, parent):
        super().__init__(parent)
        self.records = records
        self.options = options
        self.cache_path = cache_path

    def run(self):
        with inspection_context(cancelled=self.isInterruptionRequested):
            try:
                cache = PreviewCache(
                    self.cache_path,
                    artifact_directory=getattr(
                        self, 'artifact_dir',
                        self.cache_path.parent / 'compress-artifacts',
                    ),
                )
            except OSError as error:
                for index, record in enumerate(self.records):
                    if record[2] == "Ready":
                        self.pair_ready.emit(index, None, str(error))
                return
            for index, (source, _, status, _, stamp) in enumerate(self.records):
                if self.isInterruptionRequested():
                    return
                if status != "Ready":
                    continue
                try:
                    result = cache.pair_info(
                        source, planned_token(stamp), self.options,
                        original_ready=lambda image, row=index:
                            self.original_ready.emit(row, image),
                    )
                except PreviewUnavailable as reason:
                    try:
                        check_source(Path(source), planned_token(stamp))
                    except (OSError, ValueError) as error:
                        self.pair_ready.emit(index, None, str(error))
                    else:
                        self.preview_unavailable.emit(index, str(reason))
                except Exception as error:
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
    action: str  # 'apply', 'back', 'policy', 'directory', 'cancel'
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
    save_approved_path: Path | None = None,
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
    _app = QApplication.instance() or QApplication(sys.argv[:1])

    dialog = CompressionReview()
    dialog.setWindowTitle(review_title("Compress"))
    layout = QVBoxLayout(dialog)

    count = len(records)
    noun = "image" if count == 1 else "images"
    layout.addWidget(QLabel(f"{count} selected {noun}"))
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
            "Pending" if status == "Ready" else status,
        )

        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            full_path = (source, target, "")[column]

            item.setToolTip(
                f"{full_path}\n{note}" if full_path else note
            )
            table.setItem(index, column, item)

    fit_review_rows(table)
    layout.addWidget(table)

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
        "Previews are scaled to fit. Final size may vary with metadata."
    )
    preview_note.setWordWrap(True)
    layout.addWidget(preview_note)

    blocked = sum(record[2] != "Ready" for record in records)
    results = {}
    unavailable = {}
    originals = {}
    errors = {}
    destination_dirty = False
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
            "Pending" if status == "Ready" and result is None and not limitation
            else status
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
            original_bytes = planned_token(records[index][4])[2]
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
        ready = len(results) + len(unavailable)
        blocked_total = blocked + len(errors)
        pending = len(records) - ready - blocked_total

        if pending > 0:
            message = (
                f"Checking previews: {ready + len(errors)} "
                f"of {len(records) - blocked}."
            )
        else:
            message = f"{ready} Ready; {blocked_total} Blocked."

        if pending > 0 and blocked_total:
            message += f" {blocked_total} blocked."

        if unavailable:
            message += f" {len(unavailable)} without preview."

        summary.setText(message)

        apply.setEnabled(
            bool(records) and ready == len(records)
            and not blocked and not errors and not destination_dirty
        )

    def receive_original(index, image):
        if dialog.pending_result is not None:
            return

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

    table.itemSelectionChanged.connect(update_details)
    if records:
        table.selectRow(0)

    if policy == "create":
        destination_controls = DestinationControls(
            destination,
            str(Path(records[0][0]).parent),
            "Choose compression destination",
            preserve_alias=True,
            parent=dialog,
        )
        layout.addWidget(destination_controls)
    else:
        layout.addWidget(QLabel("Destination: Replace selected originals"))

    outcome_holder = [ReviewOutcome("cancel")]

    def request_change(action, value, code):
        outcome_holder[0] = ReviewOutcome(action, value)
        dialog.done(code)

    create.toggled.connect(
        lambda checked: (
            request_change("policy", "create", 132)
            if checked and policy != "create" else None
        )
    )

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

    if policy == "create":
        destination_controls.edited.connect(edit_destination)
        destination_controls.submitted.connect(submit_destination)
        destination_controls.entry.editingFinished.connect(
            destination_controls.submit
        )

    def approve():
        if not apply.isEnabled():
            return
        for index, (source, _, _, _, stamp) in enumerate(records):
            try:
                check_source(Path(source), planned_token(stamp))
            except (OSError, ValueError) as error:
                results.pop(index, None)
                receive_preview(index, None, str(error))
        if not apply.isEnabled():
            return
        if policy == "overwrite":
            answer = QMessageBox.warning(
                dialog,
                "Confirm overwriting originals",
                "Replace the selected original images?\n\n"
                "This cannot be undone.",
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if answer != QMessageBox.Yes:
                return

        try:
            verify_plan(plan)
            if save_approved_path is not None:
                save_plan(save_approved_path, plan)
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
    worker = PreviewWorker(records, options, cache_dir, dialog)
    worker.artifact_dir = resolved_artifacts
    dialog.preview_worker = worker
    worker.original_ready.connect(receive_original)
    worker.preview_unavailable.connect(receive_unavailable)
    worker.pair_ready.connect(receive_preview)
    worker.finished.connect(dialog.preview_finished)
    worker.start()
    try:
        result = dialog.exec()
    finally:
        worker.requestInterruption()
        worker.wait()

    if result == QDialog.Accepted:
        return outcome_holder[0]
    if result in (130, 131, 132):
        return outcome_holder[0]
    return ReviewOutcome("cancel")


def review(plan_path, request_path, policy, destination, interactive, options):
    plan = load_plan(plan_path)
    outcome = run_compression_review(
        plan,
        policy=policy,
        destination=destination,
        interactive=interactive,
        options=options,
        cache_dir=Path(plan_path).parent / "compress-previews",
        save_approved_path=Path(plan_path).with_name('preview.approved'),
    )
    if outcome.action == "apply":
        return 0
    if outcome.action == "back":
        return 131
    if outcome.action in ("policy", "directory"):
        prefix = "policy:" if outcome.action == "policy" else "directory:"
        Path(request_path).write_bytes(os.fsencode(prefix + outcome.value) + b"\0")
        return 132 if outcome.action == "policy" else 130
    return 129


def main():
    if (len(sys.argv) != 13 or sys.argv[1] != "review"
            or sys.argv[6] not in ("true", "false")):
        raise ValueError("Invalid compression review arguments")
    return review(*sys.argv[2:6], interactive=sys.argv[6] == "true",
                  options=CompressionOptions.from_args(*sys.argv[7:]))


if __name__ == "__main__":
    raise SystemExit(main())
