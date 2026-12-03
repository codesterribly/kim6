#!/usr/bin/env python3
"""Standalone Crop review and execution interface."""
from kim_dialog_buttons import style_button, style_button_box

import copy
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal, QSettings
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from kim_recipe_core import preview, execute, approve_rows, RecipeError
from kim_review_ui import (
    DestinationControls,
    configure_image_review_table,
    fit_review_rows,
    compact_review_dialog,
    save_review_columns,
    restore_review_geometry,
    clamp_review_geometry,
    save_review_size,
    review_buttons,
    review_title,
)


class CropPreflight(QThread):
    """Inspect every selected image without publishing outputs."""

    def __init__(self, recipe, files, parent=None):
        super().__init__(parent)
        self.recipe = copy.deepcopy(recipe)
        self.files = list(files)
        self.rows = []
        self.error = ""

    def run(self):
        try:
            import contextvars
            from concurrent.futures import ThreadPoolExecutor

            from kim_process import inspection_context, checkpoint
            from kim_recipe_core import (
                number_review_outputs,
                block_output_collisions,
            )

            with inspection_context(
                cancelled=self.isInterruptionRequested
            ):
                # One-image reviews retain the established code path.
                if len(self.files) <= 1:
                    self.rows = preview(
                        self.recipe,
                        self.files,
                        number_collisions=True,
                    )
                    return

                rows = [None] * len(self.files)

                def inspect_one(position, source):
                    checkpoint()
                    result = preview(
                        self.recipe,
                        [source],
                        start_index=position + 1,
                    )
                    checkpoint()

                    if len(result) != 1:
                        raise RecipeError(
                            "Crop inspection returned an invalid row count"
                        )

                    return position, result[0]

                # Each task receives its own contextvars context.
                # No mutable inspection context is shared between tasks.
                with ThreadPoolExecutor(
                    max_workers=min(3, len(self.files)),
                    thread_name_prefix="kimng-crop-review",
                ) as pool:
                    futures = []

                    for position, source in enumerate(self.files):
                        checkpoint()
                        context = contextvars.copy_context()
                        futures.append(
                            pool.submit(
                                context.run,
                                inspect_one,
                                position,
                                source,
                            )
                        )

                    for future in futures:
                        checkpoint()
                        position, row = future.result()
                        rows[position] = row

                checkpoint()

                if any(row is None for row in rows):
                    raise RecipeError(
                        "Crop review did not inspect every selected image"
                    )

                # Resolve numbering in original selection order.
                # The displayed filename becomes the approved filename.
                number_review_outputs(rows)

                # Retain existing duplicate-target safety checks.
                block_output_collisions(rows)

                self.rows = rows

        except Exception as exc:
            self.error = str(exc)


class CropReview(QDialog):
    """Standalone Crop review, separate from RunRecipeDialog."""

    def __init__(self, recipe, files):
        super().__init__()

        self.recipe = copy.deepcopy(recipe)
        self.files = list(files)
        self.worker = None
        self.closing = False
        self.approved = None
        self.approved_plan = None
        self.review_rows = []

        self.setWindowTitle(review_title("Crop"))
        self.resize(
            970,
            min(590, 305 + 34 * max(1, len(files)))
        )

        layout = QVBoxLayout(self)

        count = len(files)
        heading = QLabel(
            f"Crop {count} selected image"
            + ("s" if count != 1 else "")
        )
        layout.addWidget(heading)

        output_policy = QLabel(
            "Create new files (originals untouched)"
        )
        layout.addWidget(output_policy)

        initial_directory = (
            self.recipe["destination"].get("path", "")
            if self.recipe["destination"]["mode"] == "directory"
            else ""
        )

        initial_folder = (
            str(Path(self.files[0]).parent)
            if self.files else str(Path.home())
        )

        self.destination_controls = DestinationControls(
            initial_directory,
            initial_folder,
            "Choose Crop destination",
            preserve_alias=True,
            validator=self.validate_destination,
            parent=self,
        )

        self.destination_entry = self.destination_controls.entry
        self.destination_button = self.destination_controls.choose
        self.destination = self.destination_controls.feedback

        self.table = QTableWidget(len(files), 5)
        self.table.setHorizontalHeaderLabels([
            "Image", "Original", "Planned", "Output", "Status",
        ])
        self.settings = QSettings("KIMng", "CropReviewV2")

        configure_image_review_table(
            self.table,
            "CropReviewColumnsV4",
            [360, 100, 100, 360, 80],
            compact_columns=(1, 2, 4),
        )

        layout.addWidget(self.table)


        self.status = QLabel(
            "Checking selected images…"
        )
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)

        self.details_button = QPushButton("Show details")
        self.details_button.setVisible(False)
        self.details_button.clicked.connect(self.toggle_details)
        layout.addWidget(
            self.details_button, 0, Qt.AlignLeft
        )
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        metrics = self.details.fontMetrics()
        self.details.setMinimumHeight(
            metrics.lineSpacing() * 3 + 16
        )
        self.details.setMaximumHeight(
            metrics.lineSpacing() * 7 + 24
        )
        self.details.setVisible(False)
        layout.addWidget(self.details)

        layout.addWidget(self.destination_controls)

        button_row = QHBoxLayout()

        (
            self.apply_button,
            self.buttons,
            self.back_button,
        ) = review_buttons(
            button_row,
            self.approve,
            self.reject,
            back=lambda: self.done(131),
        )

        self.apply_button.setEnabled(False)
        layout.addLayout(button_row)

        self.destination_controls.edited.connect(
            self.invalidate_destination
        )

        self.destination_controls.submitted.connect(
            self.apply_destination
        )

        self.destination_entry.editingFinished.connect(
            self.submit_destination
        )

        self.refresh_destination()
        restore_review_geometry(
            self, self.settings, (950, 360)
        )
        self._initial_compact_layout = True
        self.finished.connect(self.save_display_preferences)

        QTimer.singleShot(0, self.recheck)

    def showEvent(self, event):
        super().showEvent(event)
        clamp_review_geometry(self)

    def save_display_preferences(self, *_):
        save_review_size(self, self.settings)
        save_review_columns(self.table, "CropReviewColumnsV4")

    def fit_review_rows(self):
        fit_review_rows(self.table)
        self.table._adaptive_columns.fit()

    def compact_review(self):
        if not self.closing and self.isVisible():
            compact_review_dialog(self)

    def invalidate_destination(self):
        self.approved_plan = None
        self.apply_button.setEnabled(False)

    def toggle_details(self):
        visible = not self.details.isVisible()
        self.details.setVisible(visible)
        self.details_button.setText(
            "Hide details" if visible else "Show details"
        )
        QTimer.singleShot(0, self.compact_review)

    def refresh_destination(self):
        dest = self.recipe["destination"]

        directory = (
            dest.get("path", "")
            if dest["mode"] == "directory"
            else ""
        )

        self.destination_controls.set_current(directory)

        if dest["mode"] == "subfolder":
            self.destination.setText(
                "Destination: Subfolder beside each source: "
                + dest["folder"]
            )

    def validate_destination(self, directory):
        import os
        from kim_destination import validate_shared_directory

        if not directory:
            return ""

        folder = Path(directory)

        if (
            not folder.is_absolute()
            or any(c in directory for c in ("\\n", "\\r"))
        ):
            raise ValueError(
                "Choose an absolute destination directory."
            )

        if os.path.lexists(folder):
            return validate_shared_directory(
                directory, preserve_alias=True
            )

        validate_shared_directory(
            str(folder.parent), preserve_alias=True
        )

        return directory

    def change_destination(self):
        if self.worker is None:
            self.destination_controls.choose_directory()

    def submit_destination(self):
        if self.worker is not None or self.closing:
            return

        if self.apply_button.isEnabled() and self.review_rows:
            return

        self.destination_controls.submit()

    def apply_destination(self, directory):
        if self.worker is not None or self.closing:
            return

        if directory:
            self.recipe["destination"] = {
                "mode": "directory",
                "path": directory,
                "ask": False,
            }
        else:
            self.recipe["destination"] = {
                "mode": "beside"
            }

        self.refresh_destination()
        self.recheck()

    def recheck(self):
        if self.worker is not None or self.closing:
            return

        self.apply_button.setEnabled(False)
        self.approved_plan = None
        self.review_rows = []
        self.table.clearContents()
        self.destination_controls.setEnabled(False)
        self.details.hide()
        self.details_button.hide()
        self.back_button.setEnabled(False)

        self.status.setText(
            "Checking each image and output destination…"
        )

        self.table.setRowCount(len(self.files))

        self.worker = CropPreflight(
            self.recipe,
            self.files,
            self,
        )

        self.worker.finished.connect(
            self.checked
        )
        self.worker.start()

    def checked(self):
        worker = self.worker
        self.worker = None

        if self.closing:
            worker.deleteLater()
            super().reject()
            return

        self.destination_controls.setEnabled(True)
        self.back_button.setEnabled(True)

        if worker.error:
            self.status.setText(worker.error)
            worker.deleteLater()
            return

        self.review_rows = worker.rows
        diagnostic_lines = []
        existing_count = 0
        duplicate_count = 0
        validation_count = 0
        ready_count = 0

        for index, (source, row) in enumerate(
            zip(self.files, worker.rows)
        ):
            errors = list(row.problems)

            if not errors and not row.output:
                errors.append(
                    "No planned output"
                )

            if errors:
                planned = row.output or "Blocked"
                text = "; ".join(errors)
                diagnostic_lines.append(f"{Path(source).name}: {text}")
                if any("already exists" in issue.lower() for issue in errors):
                    existing_count += 1
                if any("multiple selected sources" in issue.lower() for issue in errors):
                    duplicate_count += 1
                if not any("output collision:" in issue.lower() for issue in errors):
                    validation_count += 1

            else:
                planned = row.output
                ready_count += 1

            properties = row.properties

            dimensions = (
                f"{properties.get('original_display_width', '?')}"
                " × "
                f"{properties.get('original_display_height', '?')}"
                " → "
                f"{properties.get('display_width', '?')}"
                " × "
                f"{properties.get('display_height', '?')}"
            )

            original_size, planned_size = (
                dimensions.split(" → ", 1)
                if " → " in dimensions
                else (dimensions, "Unavailable")
            )
            if '?' in original_size:
                original_size = 'Unavailable'

            if '?' in planned_size:
                planned_size = 'Unavailable'

            output_path = (
                Path(planned)
                if planned != "Blocked" else None
            )
            values = (
                Path(source).name,
                original_size,
                planned_size,
                output_path.name if output_path else "No output",
                "Blocked" if errors else "Ready",
            )

            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setToolTip(str(source))
                elif column == 3 and output_path:
                    item.setToolTip(str(output_path))
                elif column == 4 and errors:
                    item.setToolTip("; ".join(errors))
                else:
                    item.setToolTip(value)
                self.table.setItem(
                    index, column, item
                )

        if self.files and self.table.currentRow() < 0:
            self.table.setCurrentCell(0, 3)
        self.fit_review_rows()

        if len(worker.rows) != len(self.files):
            diagnostic_lines.append("Review: Not all selected images were inspected.")

        blocked_count = len(self.files) - ready_count
        summary = f"{ready_count} Ready; {blocked_count} Blocked."

        # Only blocking diagnostics affect Apply. Informational
        # warnings and full paths remain available in details.
        blocking = bool(diagnostic_lines)

        details = list(diagnostic_lines)

        for row in self.review_rows:
            if row.output:
                details.append("Output: " + str(row.output))

            for warning in getattr(row, "warnings", []):
                details.append(str(warning))

        if any(
            Path(source).suffix.lower() in (".jpg", ".jpeg")
            for source in self.files
        ):
            details.append(
                "Metadata notice: JPEG metadata will be preserved "
                "where possible. If source metadata is malformed, "
                "KIMng may omit it from a cropped copy. "
                "Original images remain unchanged."
            )

        self.status.setText(summary)
        self.details.setPlainText("\\n".join(details))
        self.details_button.setVisible(bool(details))

        show_errors = (
            ready_count == 0
            and blocked_count > 0
            and bool(details)
        )

        self.details_button.setText(
            "Hide details" if show_errors else "Show details"
        )
        self.details.setVisible(show_errors)

        if show_errors:
            QTimer.singleShot(0, self.compact_review)

        self.apply_button.setEnabled(
            not blocking
            and bool(self.files)
            and ready_count == len(self.files)
        )

        if self._initial_compact_layout:
            self._initial_compact_layout = False
            QTimer.singleShot(0, self.compact_review)

        worker.deleteLater()

    def approve(self):
        if (
            self.worker is not None
            or not self.apply_button.isEnabled()
        ):
            return

        try:
            self.approved_plan = approve_rows(self.recipe, self.files, self.review_rows)
        except (OSError, RecipeError) as exc:
            self.status.setText(str(exc))
            self.apply_button.setEnabled(False)
            return
        self.approved = copy.deepcopy(self.recipe)
        super().accept()

    def reject(self):
        if self.worker is not None:
            self.closing = True
            self.worker.requestInterruption()
            self.status.setText(
                "Cancelling review…"
            )
            self.apply_button.setEnabled(False)
            return

        super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)


class CropExecution(QThread):
    """Process the approved batch without a Recipe UI."""

    started_file = Signal(str, int)
    finished_file = Signal(dict, int)
    stage_changed = Signal(str)

    def __init__(self, recipe, files, approved_plan=None):
        super().__init__()

        self.recipe = copy.deepcopy(recipe)
        self.approved_plan = approved_plan
        self.files = list(files)
        self.results = []
        self.error = ""
        self.cancelled = False

    def run(self):
        try:
            from kim_process import inspection_context
            from kim_recipe_image import standalone_crop_metadata_fallback
            if self.approved_plan is None:
                raise RecipeError('Missing approved publication plan; review again')
            def completed(result, index, total):
                self.results.append(result)
                self.finished_file.emit(result, index)
            with inspection_context(
                progress=self.stage_changed.emit,
                cancelled=self.isInterruptionRequested
            ), standalone_crop_metadata_fallback():
                execute(self.recipe, self.files, progress=completed,
                        approved_plan=self.approved_plan,
                        started=self.started_file.emit, stop_on_error=True)
            self.cancelled = self.isInterruptionRequested() or any(r.get('cancelled') for r in self.results)

        except Exception as exc:
            self.cancelled = (
                self.isInterruptionRequested()
            )
            if not self.cancelled:
                self.error = str(exc)


class CropProgress(QDialog):
    """Progress only. No persistent review or results window."""

    def __init__(self, total, worker):
        super().__init__()

        self.worker = worker
        self.completed = False

        self.setWindowTitle(
            "KIMng - Crop - Progress"
        )
        self.resize(640, 175)

        layout = QVBoxLayout(self)

        self.label = QLabel(
            f"Cropping {total} images…"
        )
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.PlainText)
        layout.addWidget(self.label)

        self.stage_label = QLabel("Preparing image…")
        self.stage_label.setWordWrap(True)
        self.stage_label.setTextFormat(Qt.PlainText)
        self.stage_label.setAccessibleName("Current processing stage")
        layout.addWidget(self.stage_label)

        self.bar = QProgressBar()
        self.bar.setRange(0, total)
        layout.addWidget(self.bar)

        self.cancel_button = QPushButton(
            "Cancel all"
        )
        self.cancel_button.clicked.connect(
            self.cancel
        )
        layout.addWidget(
            self.cancel_button
        )

        worker.started_file.connect(
            self.file_started
        )
        worker.finished_file.connect(
            self.file_finished
        )
        worker.stage_changed.connect(self.stage_changed)
        worker.finished.connect(
            self.execution_finished
        )

        QTimer.singleShot(
            0, worker.start
        )

    def stage_changed(self, message):
        if not self.completed:
            self.stage_label.setText(str(message))

    def file_started(self, source, index):
        self.stage_label.setText("Preparing image…")
        self.label.setText(
            f"Cropping {index} of "
            f"{self.bar.maximum()}: "
            f"{Path(source).name}"
        )
        self.bar.setValue(index - 1)

    def file_finished(self, result, index):
        self.bar.setValue(index)

        if not result.get("ok"):
            self.label.setText(
                result.get(
                    "error", "Crop failed"
                )
            )

    def cancel(self):
        self.cancel_button.setEnabled(False)
        self.stage_label.setText("Cancellation requested")
        self.label.setText(
            "Cancelling after the current operation…"
        )
        self.worker.requestInterruption()

    def execution_finished(self):
        self.completed = True
        self.accept()

    def closeEvent(self, event):
        if not self.completed:
            self.cancel()
            event.ignore()
        else:
            event.accept()

    def reject(self):
        if self.completed:
            super().reject()
        else:
            self.cancel()


def run_standalone_crop(recipe, files):
    review = CropReview(recipe, files)

    review_result = review.exec()
    # Dismissing review returns to the existing Crop settings.
    # No execution is permitted without an accepted review.
    if review_result != QDialog.Accepted:
        return 131

    if review.approved is None or review.approved_plan is None:
        return 1

    # Review has closed before progress begins.
    worker = CropExecution(
        review.approved,
        files,
        approved_plan=review.approved_plan,
    )

    progress = CropProgress(
        len(files),
        worker,
    )

    progress.exec()
    worker.wait()

    success = (
        not worker.cancelled
        and not worker.error
        and len(worker.results) == len(files)
        and all(
            result.get("ok")
            for result in worker.results
        )
    )

    if not success:
        if worker.error:
            print(
                "Crop failed: " + worker.error,
                file=sys.stderr,
            )

        for result in worker.results:
            if not result.get("ok"):
                print(
                    "Crop failed: "
                    + str(result.get("source"))
                    + ": "
                    + str(result.get("error")),
                    file=sys.stderr,
                )

    from PySide6.QtWidgets import QMessageBox

    succeeded = [
        result for result in worker.results
        if result.get("ok")
    ]
    failures = [
        result for result in worker.results
        if not result.get("ok")
    ]
    if not success and not worker.cancelled:
        details = [
            Path(str(result.get("source", ""))).name + ": "
            + str(result.get("error", "Unknown error"))
            for result in failures
        ]

        if worker.error:
            details.insert(0, worker.error)

        QMessageBox.critical(
            None,
            "KIMng - Crop - Failed",
            f"{len(succeeded)} of {len(files)} images created.\\n"
            "Original images were not overwritten.\\n\\n"
            + "\\n\\n".join(
                details or ["Processing stopped unexpectedly."]
            )
        )

    return 0 if success else 1
