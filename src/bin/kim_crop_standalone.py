#!/usr/bin/env python3
"""Standalone Crop review and execution interface."""
from kim_dialog_buttons import style_button, style_button_box

import copy
from pathlib import Path

from PySide6.QtCore import (
    Qt, QThread, QTimer, QSettings, QSize, QRect, Signal,
)
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QPen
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
    QPushButton,
    QStyle,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from kim_recipe_core import (
    inspect_review_source, approve_rows, RecipeError,
)
from kim_recipe_image import standalone_crop_metadata_fallback
from kim_recipe_execution import RecipeWorker
from kim_review_ui import (
    DestinationControls,
    configure_image_review_table,
    fit_review_rows,
    save_review_columns,
    remember_image_review_size,
    clamp_review_geometry,
    review_buttons,
    review_title,
    ImageReviewComparison,
    ReviewPreviewTask,
    InventoryThumbnailScheduler,
    style_skipped_values,
)


class CropPreflight(QThread):
    """Bounded inspection with detached incremental observations."""

    def __init__(self, recipe, files, parent=None, previous=None):
        super().__init__(parent)
        from queue import Queue

        self.recipe = copy.deepcopy(recipe)
        self.files = list(files)
        self.previous = list(previous or ())
        self.rows = []
        self.error = ""
        self.reused = 0
        self.completed_count = 0
        self.results = Queue(maxsize=128)

    def run(self):
        from queue import Full
        from kim_process import (
            inspection_context, checkpoint, ordered_inspections,
        )
        from kim_recipe_core import (
            number_review_outputs, block_output_collisions,
        )

        try:
            with (
                inspection_context(
                    cancelled=self.isInterruptionRequested
                ),
                standalone_crop_metadata_fallback(),
            ):
                def inspect_one(item):
                    position, source = item

                    previous = (
                        self.previous[position]
                        if position < len(self.previous)
                        else None
                    )

                    checkpoint()

                    row, reused = inspect_review_source(
                        self.recipe,
                        source,
                        index=position + 1,
                        previous=previous,
                    )

                    checkpoint()

                    return position, row, reused

                rows = [None] * len(self.files)

                with ordered_inspections(
                    inspect_one,
                    enumerate(self.files),
                    workers=max(1, min(3, len(self.files))),
                ) as inspected:
                    for position, row, reused in inspected:
                        rows[position] = row
                        self.reused += int(reused)
                        self.completed_count += 1

                        # Never share a mutable approval row
                        # with the GUI before output allocation.
                        observation = (
                            position,
                            copy.deepcopy(row.properties),
                            tuple(row.problems),
                            bool(row.approved),
                        )

                        # Direct synchronous tests have no GUI
                        # consumer. Production execution always
                        # has a parent and a bounded queue.
                        if self.parent() is not None:
                            while True:
                                checkpoint()

                                try:
                                    self.results.put(
                                        observation,
                                        timeout=.05,
                                    )
                                    break
                                except Full:
                                    continue

                checkpoint()

                if any(row is None for row in rows):
                    raise RecipeError(
                        "Crop review did not inspect every selected image"
                    )

                # Only this final complete inventory has
                # authoritative output allocation.
                number_review_outputs(rows)
                block_output_collisions(rows)

                checkpoint()

                self.rows = rows

        except Exception as exc:
            self.error = str(exc)


def crop_review_images(source, approved, edge):
    """Produce bounded visual previews of one reviewed Crop."""
    import json
    import os
    import re

    from kim_photo_selection import read_thumbnail
    from kim_process import source_token, checkpoint

    def verify_source():
        if source_token(os.lstat(source)) != approved.identity:
            raise ValueError("Image changed since review")

    verify_source()

    state = json.loads(approved.state_json)
    properties = state["properties"]

    original_dimensions = (
        properties["original_display_width"],
        properties["original_display_height"],
    )

    planned_dimensions = (
        properties["display_width"],
        properties["display_height"],
    )

    arguments = state["pixel_args"]

    crops = [
        arguments[index + 1]
        for index, argument in enumerate(arguments[:-1])
        if argument == "-crop"
    ]

    if len(crops) != 1:
        raise ValueError("Reviewed Crop geometry unavailable")

    match = re.fullmatch(
        r"(\d+)x(\d+)\+(\d+)\+(\d+)",
        crops[0],
    )

    if not match:
        raise ValueError("Reviewed Crop rectangle unavailable")

    width, height, x, y = map(int, match.groups())

    ow, oh = original_dimensions

    if (
        min(width, height, ow, oh) < 1
        or x + width > ow
        or y + height > oh
    ):
        raise ValueError("Invalid reviewed Crop rectangle")

    original, _ = read_thumbnail(
        source,
        QSize(edge, edge),
        auto_orient=True,
        allow_upscale=False,
    )

    checkpoint()
    verify_source()

    sx = original.width() / ow
    sy = original.height() / oh

    left = min(original.width() - 1, round(x * sx))
    top = min(original.height() - 1, round(y * sy))

    right = min(
        original.width(),
        max(left + 1, round((x + width) * sx)),
    )

    bottom = min(
        original.height(),
        max(top + 1, round((y + height) * sy)),
    )

    rectangle = QRect(
        left, top,
        right - left,
        bottom - top,
    )

    planned = original.copy(rectangle)

    target = QSize(*planned_dimensions).scaled(
        QSize(edge, edge),
        Qt.KeepAspectRatio,
    )

    # A preview must not invent detail by enlarging its
    # source thumbnail. Display dimensions remain exact.
    if (
        planned.width() > target.width()
        or planned.height() > target.height()
    ):
        planned = planned.scaled(
            target,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )

    marked = original.copy()

    painter = QPainter(marked)

    try:
        dark = QColor(0, 0, 0, 110)

        for outside in (
            QRect(0, 0, marked.width(), top),
            QRect(
                0, bottom, marked.width(),
                marked.height() - bottom,
            ),
            QRect(0, top, left, bottom - top),
            QRect(
                right, top, marked.width() - right,
                bottom - top,
            ),
        ):
            painter.fillRect(outside, dark)

        pen = QPen(QColor(255, 255, 255, 235))
        pen.setWidth(max(1, edge // 700))
        painter.setPen(pen)
        painter.drawRect(rectangle.adjusted(0, 0, -1, -1))

    finally:
        painter.end()

    checkpoint()
    verify_source()

    return marked, planned, original_dimensions, planned_dimensions


def crop_inventory_thumbnail(source):
    from kim_photo_selection import read_thumbnail

    image, _ = read_thumbnail(
        source,
        QSize(72, 54),
        auto_orient=True,
        allow_upscale=False,
    )

    return image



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
        self.approved_indices = ()
        self.ready_indices = ()
        self.review_rows = []
        self.inspection_count = 0
        self.preview_generation = 0
        self.preview_task = None
        self.preview_pending = False

        self.setWindowTitle(review_title("Crop"))
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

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

        configure_image_review_table(
            self.table,
            "CropReviewColumnsV5",
            [460, 110, 110, 460, 90],
            compact_columns=(1, 2, 4),
        )

        # Preserve the filename ending, including the operation
        # suffix and output extension, when space is limited.
        self.table.setTextElideMode(Qt.ElideMiddle)

        self.table.setIconSize(QSize(72, 54))
        self.table.verticalHeader().setSectionResizeMode(
            QHeaderView.Fixed
        )
        self.table.verticalHeader().setDefaultSectionSize(60)
        self.table.verticalHeader().setMinimumSectionSize(60)

        self.comparison = ImageReviewComparison(self)

        splitter = QSplitter(Qt.Vertical, self)
        splitter.addWidget(self.table)
        splitter.addWidget(self.comparison)
        splitter.setChildrenCollapsible(False)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([540, 300])
        splitter.setHandleWidth(8)
        splitter.handle(1).setToolTip(
            "Drag to resize the inventory and comparison previews"
        )

        layout.addWidget(splitter, 1)

        self.review_splitter = splitter

        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(100)
        self.preview_timer.timeout.connect(self.start_preview)

        self.admission_timer = QTimer(self)
        self.admission_timer.setInterval(35)
        self.admission_timer.timeout.connect(
            self.admit_inspections
        )

        self.thumbnail_scheduler = InventoryThumbnailScheduler(
            self.table,
            self,
            key_fn=lambda item: item.data(Qt.UserRole),
            prepare_fn=lambda key, item: self.files[key],
            render_fn=lambda key, source:
                crop_inventory_thumbnail(source),
            apply_fn=self.apply_thumbnail,
            is_eligible_fn=lambda: (
                self.worker is None and not self.closing
            ),
        )

        self.table.currentCellChanged.connect(
            self.request_preview
        )

        self.finished.connect(self.shutdown_previews)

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

        for widget in (
            heading,
            output_policy,
            self.status,
            self.details_button,
            self.details,
            self.destination_controls,
        ):
            policy = widget.sizePolicy()
            policy.setVerticalPolicy(QSizePolicy.Maximum)
            widget.setSizePolicy(policy)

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
        remember_image_review_size(
            self, "CropReviewV3", self.table
        )
        self._initial_compact_layout = True

        sizes = QSettings(
            "KIMng", "KIMng"
        ).value("CropReviewSplitterV1")

        if sizes:
            try:
                self.review_splitter.restoreState(sizes)
            except (TypeError, ValueError):
                pass

        self.finished.connect(self.save_display_preferences)

        QTimer.singleShot(0, self.recheck)

    def showEvent(self, event):
        super().showEvent(event)
        clamp_review_geometry(self)

    def save_display_preferences(self, *_):
        save_review_columns(self.table, "CropReviewColumnsV5")
        QSettings("KIMng", "KIMng").setValue(
            "CropReviewSplitterV1",
            self.review_splitter.saveState(),
        )

    def fit_review_rows(self):
        fit_review_rows(
            self.table,
            maximum_rows=4,
            expandable=True,
            resize_rows=False,
        )
        self.table._adaptive_columns.fit()

    def compact_review(self):
        if (
            not self.closing
            and self.isVisible()
            and not self.isMaximized()
            and not self.isFullScreen()
        ):
            minimum = self.minimumSizeHint()

            if self.height() < minimum.height():
                self.resize(
                    self.width(), minimum.height()
                )

    def invalidate_destination(self):
        self.approved_plan = None
        self.approved_indices = ()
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
        from kim_destination import (
            has_path_control_chars,
            validate_shared_directory,
        )

        if not directory:
            return ""

        folder = Path(directory)

        if (
            not folder.is_absolute()
            or has_path_control_chars(directory)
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

        destination = self.recipe["destination"]

        current = (
            destination.get("path", "")
            if destination["mode"] == "directory"
            else ""
        )

        if (
            self.destination_entry.text() == current
            and self.apply_button.isEnabled()
            and self.review_rows
        ):
            return

        self.destination_controls.submit()

    def apply_destination(self, directory):
        if self.worker is not None or self.closing:
            return

        previous = self.recipe["destination"]

        current = (
            previous.get("path", "")
            if previous["mode"] == "directory"
            else ""
        )

        if directory == current and self.review_rows:
            self.refresh_destination()
            self.apply_button.setEnabled(
                bool(self.ready_indices)
            )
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
        self.approved_indices = ()
        self.ready_indices = ()
        previous = self.review_rows
        self.review_rows = []
        self.inspection_count = 0

        self.invalidate_preview()
        self.thumbnail_scheduler.reset_inventory()

        self.table.clearContents()
        self.destination_controls.setEnabled(False)
        self.details.hide()
        self.details_button.hide()
        self.back_button.setEnabled(False)

        self.status.setText(
            f"Inspecting 0 of {len(self.files):,} images…"
        )

        self.table.setRowCount(len(self.files))

        for index, source in enumerate(self.files):
            item = QTableWidgetItem(Path(source).name)
            item.setToolTip(str(source))
            item.setData(Qt.UserRole, index)
            self.table.setItem(index, 0, item)
            self.thumbnail_scheduler.bind_item(index, item)
            self.table.setItem(
                index, 4, QTableWidgetItem("Pending")
            )

        self.worker = CropPreflight(
            self.recipe,
            self.files,
            self,
            previous=previous,
        )

        self.worker.finished.connect(
            self.checked
        )
        self.admission_timer.start()
        self.worker.start()


    def admit_inspections(self):
        """Consume a bounded number of observations per GUI tick."""
        from queue import Empty

        worker = self.worker

        if worker is None or self.closing:
            return

        for _ in range(32):
            try:
                index, properties, problems, qualified = (
                    worker.results.get_nowait()
                )
            except Empty:
                break

            self.inspection_count += 1

            for column, prefix in (
                (1, "original_display"),
                (2, "display"),
            ):
                width = properties.get(prefix + "_width")
                height = properties.get(prefix + "_height")

                value = (
                    f"{width} × {height}"
                    if width and height else "-"
                )

                self.table.setItem(
                    index, column,
                    QTableWidgetItem(value),
                )

            self.table.setItem(
                index, 4,
                QTableWidgetItem("Inspected"),
            )

        self.status.setText(
            f"Inspected {self.inspection_count:,} "
            f"of {len(self.files):,} images. "
            f"{len(self.files) - self.inspection_count:,} remaining. "
            "Finalizing output filenames after inspection."
        )

    def apply_thumbnail(self, key, item, image, error):
        if image is None or image.isNull():
            return True

        item.setIcon(QIcon(QPixmap.fromImage(image)))

        return True

    def invalidate_preview(self):
        self.preview_generation += 1
        self.preview_pending = False
        self.preview_timer.stop()

        if self.preview_task is not None:
            self.preview_task.requestInterruption()

        self.comparison.clear(
            "Inspecting images…"
        )

    def request_preview(self, *_):
        self.invalidate_preview()

        if self.worker is not None or self.closing:
            return

        index = self.table.currentRow()

        if not 0 <= index < len(self.review_rows):
            self.comparison.clear()
            return

        self.preview_pending = True
        source = self.files[index]
        self.comparison.clear(
            "Loading " + Path(source).name + "…"
        )
        self.preview_timer.start()

    def start_preview(self):
        if (
            self.closing
            or self.worker is not None
            or self.preview_task is not None
            or not self.preview_pending
        ):
            return

        index = self.table.currentRow()

        if not 0 <= index < len(self.review_rows):
            return

        row = self.review_rows[index]
        source = self.files[index]
        approved = row.approved

        generation = self.preview_generation

        self.preview_pending = False
        self.comparison.setToolTip(str(source))

        edge = min(
            2048,
            max(
                1024,
                int(
                    max(
                        self.comparison.width(),
                        self.comparison.height(),
                    ) * self.devicePixelRatioF()
                ),
            ),
        )

        def render():
            if approved is not None and not row.problems:
                return crop_review_images(
                    source, approved, edge
                )

            # A blocked source can still be visually
            # identified without creating a planned image.
            from kim_photo_selection import read_thumbnail

            original, _ = read_thumbnail(
                source,
                QSize(edge, edge),
                auto_orient=True,
                allow_upscale=False,
            )

            properties = row.properties

            dimensions = (
                properties.get("original_display_width"),
                properties.get("original_display_height"),
            )

            return (
                original,
                None,
                dimensions if all(dimensions) else None,
                None,
            )

        def completed(task, value, error, cancelled):
            if self.preview_task is not task:
                return

            self.preview_task = None

            if (
                not cancelled
                and not self.closing
                and generation == self.preview_generation
                and self.table.currentRow() == index
                and index < len(self.review_rows)
                and self.review_rows[index] is row
            ):
                if error:
                    self.comparison.clear(error)
                elif value is not None:
                    self.comparison.show_images(
                        *value,
                        message=(
                            "; ".join(row.problems)
                            if row.problems else ""
                        ),
                    )

            if self.preview_pending and not self.closing:
                self.preview_timer.start()

        self.preview_task = ReviewPreviewTask(
            render, completed, self
        )

        self.preview_task.start()

    def shutdown_previews(self, *_):
        self.admission_timer.stop()
        self.preview_timer.stop()
        self.preview_pending = False

        self.thumbnail_scheduler.shutdown()

        if self.preview_task is not None:
            task = self.preview_task
            self.preview_task = None
            task.discard(wait=True)

    def checked(self):
        self.admission_timer.stop()

        worker = self.worker
        self.worker = None

        if self.closing:
            worker.deleteLater()
            super().reject()
            return

        self.destination_controls.setEnabled(True)
        self.back_button.setEnabled(True)

        self.ready_indices = ()
        self.apply_button.setEnabled(False)

        if worker.error:
            self.status.setText(worker.error)
            worker.deleteLater()
            return

        self.review_rows = worker.rows

        if len(worker.rows) != len(self.files):
            self.status.setText(
                "Review did not inspect every selected image."
            )
            worker.deleteLater()
            return

        ready_indices = []
        details_records = []

        self.table.setUpdatesEnabled(False)

        try:
            for index, (source, row) in enumerate(
                zip(self.files, worker.rows)
            ):
                errors = list(row.problems)

                if not errors and (
                    not row.output
                    or row.approved is None
                ):
                    errors.append("No approved output")

                if not errors:
                    ready_indices.append(index)

                properties = row.properties

                def dimensions(width, height):
                    w = properties.get(width)
                    h = properties.get(height)

                    if not w or not h:
                        return "-"

                    return f"{w} × {h}"

                original_size = dimensions(
                    "original_display_width",
                    "original_display_height",
                )

                planned_size = (
                    "-"
                    if errors
                    else dimensions(
                        "display_width",
                        "display_height",
                    )
                )

                output = (
                    Path(row.output)
                    if not errors else None
                )

                from kim_review_classification import classify_preservation

                status = classify_preservation(
                    blocked=bool(errors),
                    warnings=row.warnings,
                )

                values = (
                    Path(source).name,
                    original_size,
                    planned_size,
                    output.name if output else "No output",
                    status,
                )

                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)

                    if column == 0:
                        item.setToolTip(str(source))
                        item.setData(Qt.UserRole, index)
                    elif column == 3 and output:
                        item.setToolTip(str(output))
                    elif column == 4 and errors:
                        item.setToolTip("; ".join(errors))
                    elif column == 4 and row.warnings:
                        item.setToolTip("\n".join(str(w) for w in row.warnings))
                    else:
                        item.setToolTip(value)

                    self.table.setItem(index, column, item)

                if errors:
                    style_skipped_values(
                        self.table,
                        index,
                        first_column=0,
                        shade=True,
                    )

                details_records.append({
                    "source": str(source),
                    "target": str(output) if output else "",
                    "status": status,
                    "reasons": errors,
                    "warnings": (
                        list(row.warnings)
                        if not errors else []
                    ),
                })

        finally:
            self.table.setUpdatesEnabled(True)

        self.ready_indices = tuple(ready_indices)

        if self.files and self.table.currentRow() < 0:
            self.table.setCurrentCell(0, 3)

        self.fit_review_rows()

        ready = len(self.ready_indices)
        blocked = len(self.files) - ready

        summary = f"{ready} Ready; {blocked} Blocked."

        if ready and blocked:
            noun = "image" if ready == 1 else "images"
            summary += (
                f" Only {ready} eligible {noun} "
                "will be processed."
            )

        reused = getattr(worker, "reused", 0)

        if reused:
            summary += (
                f" Reused {reused:,} image inspections."
            )

        self.status.setText(summary)

        from kim_review_ui import grouped_image_review_details

        details = grouped_image_review_details(
            details_records
        )

        # Retain the existing explicit JPEG metadata fallback
        # disclosure for eligible derivatives.
        if any(
            Path(self.files[index]).suffix.lower()
            in (".jpg", ".jpeg")
            for index in self.ready_indices
        ):
            details += (
                "\n\nMetadata notice: JPEG metadata will be "
                "preserved where possible. If source metadata "
                "is malformed, KIMng may omit it from a "
                "cropped copy. Original images remain unchanged."
            )

        self.details.setPlainText(details)
        self.details_button.setVisible(bool(details))
        self.details.hide()
        self.details_button.setText("Show details")

        self.apply_button.setEnabled(bool(ready))

        self.thumbnail_scheduler.reindex()
        self.thumbnail_scheduler.schedule()
        self.request_preview()

        if self._initial_compact_layout:
            self._initial_compact_layout = False
            QTimer.singleShot(0, self.compact_review)

        worker.deleteLater()

    def approve(self):
        if (
            self.worker is not None
            or not self.apply_button.isEnabled()
            or not self.ready_indices
            or len(self.review_rows) != len(self.files)
        ):
            return

        indices = self.ready_indices

        try:
            self.approved_plan = approve_rows(
                self.recipe,
                [self.files[index] for index in indices],
                [self.review_rows[index] for index in indices],
            )
        except (OSError, RecipeError) as exc:
            self.approved_plan = None
            self.approved_indices = ()
            self.status.setText(str(exc))
            self.apply_button.setEnabled(False)
            return

        self.approved_indices = indices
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







def run_standalone_crop(recipe, files):
    review = CropReview(recipe, files)

    if review.exec() != QDialog.Accepted:
        return 131

    if review.approved is None or review.approved_plan is None:
        return 1

    indices = review.approved_indices

    if (
        not indices
        or len(indices) != len(review.approved_plan)
        or len(set(indices)) != len(indices)
        or len(review.review_rows) != len(files)
        or any(
            index < 0 or index >= len(files)
            for index in indices
        )
        or tuple(sorted(indices)) != indices
    ):
        return 1

    sources = [files[index] for index in indices]

    # The approved output is authoritative, never a
    # newly calculated filename or destination.
    import os

    if any(
        item.source != os.path.abspath(source)
        for source, item in zip(
            sources, review.approved_plan
        )
    ):
        return 1

    from kim_job import (
        BatchProgressController,
        build_batch_result,
        create_job_progress_dialog,
        present_batch_completion,
        published_batch_outputs,
    )

    worker = RecipeWorker(
        review.approved,
        sources,
        approved_plan=review.approved_plan,
        standalone_crop=True,
    )

    progress = create_job_progress_dialog(
        "Cropping selected images…",
        "Cancel all",
        0,
        len(sources),
    )

    progress.setWindowTitle(
        "KIMng - Crop - Progress"
    )

    controller = BatchProgressController(
        progress,
        "Crop",
        len(sources),
        normalize_result=lambda result: {
            "ok": bool(result.get("ok")),
            "cancelled": bool(result.get("cancelled")),
            "skipped": bool(result.get("skipped")),
        },
    )

    worker.item_started.connect(controller.started)
    worker.item_finished.connect(controller.item_finished)
    worker.stage_changed.connect(controller.stage_changed)

    controller.run(worker)

    success = (
        not worker.cancelled
        and not worker.error
        and len(worker.results) == len(sources)
        and all(
            result.get("ok")
            for result in worker.results
        )
    )

    entries = [
        {
            "source": item.source,
            "target": item.output,
            "status": "change",
        }
        for item in review.approved_plan
    ]

    eligible_indices = set(indices)

    entries.extend(
        {
            "source": source,
            "status": "blocked",
            "error": (
                "; ".join(
                    review.review_rows[index].problems
                )
                or "No approved output"
            ),
        }
        for index, source in enumerate(files)
        if index not in eligible_indices
    )

    error = worker.error

    if (
        not success
        and not worker.cancelled
        and not error
        and all(
            result.get("ok")
            for result in worker.results
        )
    ):
        error = "Processing stopped unexpectedly."

    report = build_batch_result(
        "Crop",
        entries,
        sources,
        worker.results,
        stopped=worker.cancelled,
        error=error,
    )

    outputs = published_batch_outputs(
        entries, worker.results
    )

    present_batch_completion(
        report,
        outputs=outputs,
        active=progress.completion_active,
        force_report=(
            not success and not worker.cancelled
        ),
    )

    return 0 if success else 1
