#!/usr/bin/env python3
"""Single-window Qt 6 configuration for KIMng's existing collage renderer."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

from kim_dialog_buttons import style_button_box, configure_review_button

import os
import re
import sys

from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QColorDialog, QDialog,
    QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QPen
from PySide6.QtCore import Qt, QRectF

from kim_create_dialog import (
    CreationImages, OrderedImageDialog,
)




def collect_collage_plan(pictures, initial=None):
    from kim_composition import (
        COLLAGE_MAX_IMAGES,
        COLLAGE_MAX_SPACING,
        COLLAGE_FRAME_GEOMETRY,
        collage_slots,
    )

    approved = None
    initial = dict(initial or {})

    pictures = list(pictures)
    original_count = len(pictures)
    omitted_count = max(0, original_count - COLLAGE_MAX_IMAGES)
    pictures = pictures[:COLLAGE_MAX_IMAGES]

    app = QApplication.instance() or QApplication(sys.argv)
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)
    # KIMNG_COLLAGE_ORDERED_SELECTION_V1
    dialog = OrderedImageDialog()
    dialog.setWindowTitle("KIMng - Create collage")
    dialog.setMinimumWidth(880)
    dialog.resize(1200, 780)

    outer, splitter, left, layout = (
        dialog.creation_splitter_layout()
    )

    instruction = QLabel(
        "Images appear in composition order. "
        "Drag rows or use Move Up / Move Down to reorder."
    )
    instruction.setWordWrap(True)

    dialog.ordered = CreationImages(dialog, "Collage")
    dialog.ordered.max_images = COLLAGE_MAX_IMAGES
    dialog.ordered.update_controls()
    dialog.ordered.use_expanding_image_list()
    left.addWidget(dialog.ordered, 1)

    selection_status = QLabel()
    selection_status.setWordWrap(True)
    left.addWidget(selection_status)

    limit_status = QLabel()
    limit_status.setWordWrap(True)
    limit_status.setAccessibleName("Collage image limit")
    left.addWidget(limit_status)

    def update_limit_status():
        count = len(dialog.ordered.ordered_paths())

        if omitted_count:
            limit_status.setText(
                f"Collage limit: {COLLAGE_MAX_IMAGES} images. "
                f"{omitted_count:,} additional images from the "
                "initial selection were not added."
            )
        elif count >= COLLAGE_MAX_IMAGES:
            limit_status.setText(
                f"Collage limit reached: {COLLAGE_MAX_IMAGES} images."
            )
        else:
            limit_status.setText(
                f"Maximum {COLLAGE_MAX_IMAGES} images per collage."
            )

    form = QFormLayout()
    layout.addLayout(form)

    def choice(label, entries):
        widget = QComboBox()
        for text, value in entries:
            widget.addItem(text, value)
        form.addRow(label, widget)
        return widget

    design = choice("Layout:", [
        ("Classic Grid", "grid"),
        ("Mosaic", "mosaic"),
        ("Hero + Supporting Images", "hero"),
        ("Scattered / Polaroid", "scattered"),
        ("Filmstrip / Storyboard", "filmstrip"),
    ])

    canvas = choice("Canvas:", [
        ("3840 × 2560 (3:2)", "3840x2560"),
        ("3840 × 2160 (16:9)", "3840x2160"),
        ("3200 × 3200 (Square)", "3200x3200"),
        ("3200 × 4000 (Portrait)", "3200x4000"),
        ("Custom dimensions", "custom"),
    ])

    custom_canvas = QLineEdit("3840x2560")
    form.addRow("Custom canvas:", custom_canvas)

    def sync_canvas():
        custom_canvas.setEnabled(canvas.currentData() == "custom")

    canvas.currentIndexChanged.connect(sync_canvas)
    sync_canvas()

    placement = choice("Image placement:", [
        ("Fit entire image", "fit"),
        ("Fill and crop", "fill"),
    ])

    spacing = QSpinBox()
    spacing.setRange(0, COLLAGE_MAX_SPACING)
    spacing.setValue(24)
    spacing.setSuffix(" px")
    form.addRow("Spacing:", spacing)

    borders = choice("Image borders:", [
        ("None", "none"),
        ("Thin white border", "thin"),
        ("Polaroid frame", "polaroid"),
    ])

    background = choice("Background:", [
        ("White", "white"),
        ("Black", "black"),
        ("Transparent", "none"),
        ("Custom color", "custom"),
    ])

    custom_color_row = QWidget()
    color_layout = QHBoxLayout(custom_color_row)
    color_layout.setContentsMargins(0, 0, 0, 0)

    custom_color = QLineEdit("#808080")
    custom_color.setPlaceholderText("#RRGGBB")
    custom_color.setToolTip(
        "Enter a hexadecimal color or choose a color."
    )

    color_swatch = QLabel()
    color_swatch.setFixedSize(26, 22)
    color_swatch.setAccessibleName(
        "Selected background color preview"
    )

    choose_color = QPushButton("Choose Color…")

    color_layout.addWidget(custom_color, 1)
    color_layout.addWidget(color_swatch)
    color_layout.addWidget(choose_color)

    form.addRow("Custom color:", custom_color_row)

    def update_color_swatch(text):
        color = QColor(text.strip())
        fill = (
            color.name()
            if color.isValid()
            else "transparent"
        )
        color_swatch.setStyleSheet(
            "QLabel { background-color: " + fill + "; "
            "border: 1px solid palette(mid); }"
        )
        color_swatch.setToolTip(
            color.name()
            if color.isValid()
            else "Invalid color"
        )

    def choose_background_color():
        initial = QColor(custom_color.text().strip())
        if not initial.isValid():
            initial = QColor("#808080")

        selected = QColorDialog.getColor(
            initial,
            dialog,
            "Choose Collage Background Color"
        )

        if selected.isValid():
            custom_color.setText(selected.name())

    def sync_color():
        custom_color_row.setEnabled(
            background.currentData() == "custom"
        )

    custom_color.textChanged.connect(update_color_swatch)
    choose_color.clicked.connect(choose_background_color)
    background.currentIndexChanged.connect(sync_color)

    update_color_swatch(custom_color.text())
    sync_color()

    shadow = QCheckBox("Enable drop shadows")
    shadow.setChecked(True)
    form.addRow("Shadows:", shadow)

    shuffle = QCheckBox("Shuffle selected images")
    form.addRow("Order:", shuffle)

    output_row = QWidget()
    output_layout = QHBoxLayout(output_row)
    output_layout.setContentsMargins(0, 0, 0, 0)

    initial_dir = os.path.dirname(os.path.abspath(pictures[0]))
    output = QLineEdit(
        initial.get("output") or os.path.join(initial_dir, "collage.png")
    )
    output.setCursorPosition(0)
    browse = QPushButton("Browse…")

    if initial:
        layout_idx = design.findData(initial.get("layout"))
        if layout_idx >= 0:
            design.setCurrentIndex(layout_idx)
        canvas_val = initial.get("canvas")
        if canvas_val:
            canvas_idx = canvas.findData(canvas_val)
            if canvas_idx >= 0:
                canvas.setCurrentIndex(canvas_idx)
            else:
                canvas.setCurrentIndex(canvas.findData("custom"))
                custom_canvas.setText(str(canvas_val))
        fit_idx = placement.findData(initial.get("fit"))
        if fit_idx >= 0:
            placement.setCurrentIndex(fit_idx)
        if initial.get("gap") is not None:
            spacing.setValue(int(initial["gap"]))
        frame_idx = borders.findData(initial.get("frame"))
        if frame_idx >= 0:
            borders.setCurrentIndex(frame_idx)
        bg_val = initial.get("background")
        if bg_val:
            bg_idx = background.findData(bg_val)
            if bg_idx >= 0:
                background.setCurrentIndex(bg_idx)
            else:
                background.setCurrentIndex(background.findData("custom"))
                custom_color.setText(str(bg_val))
        if "shadow" in initial:
            shadow.setChecked(bool(initial["shadow"]))
        if "shuffle" in initial:
            shuffle.setChecked(bool(initial["shuffle"]))
        sync_canvas()
        sync_color()

    output_layout.addWidget(output)
    output_layout.addWidget(browse)
    form.addRow("Save as:", output_row)
    collision = QLabel(); collision.setWordWrap(True)
    collision.setAccessibleName('Planned collage filename collision')
    form.addRow('', collision)

    dialog.selection_status = selection_status
    dialog.output = output
    dialog.status = collision
    dialog.displayed_target = None

    def browse_output():
        filename, _ = QFileDialog.getSaveFileName(
            dialog,
            "Save Collage",
            output.text(),
            "PNG Images (*.png)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if filename:
            output.setText(filename)

    browse.clicked.connect(browse_output)


    # KIMNG_COLLAGE_LAYOUT_PREVIEW_V1
    preview_heading = QLabel("Layout preview")
    preview_heading.setAccessibleName("Collage layout preview heading")
    layout.addWidget(preview_heading)

    preview_image = QLabel()
    preview_image.setAlignment(Qt.AlignCenter)
    preview_image.setMinimumHeight(200)
    preview_image.setAccessibleName("Approximate collage composition")
    layout.addWidget(preview_image, 1)

    preview_note = QLabel(
        "Approximate layout using available thumbnails. "
        "Final rendering may differ."
    )
    preview_note.setWordWrap(True)
    layout.addWidget(preview_note)

    def current_settings():
        return {
            "layout": design.currentData(),
            "canvas": (
                custom_canvas.text().strip()
                if canvas.currentData() == "custom"
                else canvas.currentData()
            ),
            "fit": placement.currentData(),
            "gap": spacing.value(),
            "frame": borders.currentData(),
            "background": (
                custom_color.text().strip()
                if background.currentData() == "custom"
                else background.currentData()
            ),
            "shadow": shadow.isChecked(),
        }

    def refresh_preview(*_, target=None):
        target = preview_image if target is None else target

        if (
            getattr(dialog.ordered, "_initial_admission", False)
            or dialog.ordered.worker is not None
        ):
            target.setText("Inspecting selected images…")
            return

        paths = dialog.ordered.preview_paths()
        count = len(paths)

        if not count:
            target.setText("Add images to preview")
            return

        settings = current_settings()

        try:
            slots = collage_slots(settings, count)
        except ValueError as exc:
            target.setText(
                "Preview unavailable with the current settings."
            )
            preview_note.setText(str(exc))
            return

        cw, ch = map(int, settings["canvas"].split("x"))

        display_width, display_height = (
            dialog.preview_page_geometry(target, cw, ch)
        )

        image = QImage(
            max(1, int(display_width)),
            max(1, int(display_height)),
            QImage.Format_ARGB32_Premultiplied,
        )

        image.fill(Qt.transparent)

        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(
            QPainter.SmoothPixmapTransform,
            True,
        )

        area = QRectF(
            0,
            0,
            image.width(),
            image.height(),
        )

        background_value = (
            custom_color.text().strip()
            if background.currentData() == "custom"
            else background.currentData()
        )

        if background_value == "none":
            painter.fillRect(area, QColor("#f3f3f3"))
            step = 12
            for yy in range(int(area.top()), int(area.bottom()), step):
                for xx in range(int(area.left()), int(area.right()), step):
                    if ((xx // step) + (yy // step)) % 2 == 0:
                        square = QRectF(xx, yy, step, step)
                        painter.fillRect(
                            square.intersected(area),
                            QColor("#d0d0d0"),
                        )
        else:
            backdrop = QColor(background_value)
            painter.fillRect(
                area,
                backdrop if backdrop.isValid() else QColor("white"),
            )

        selected_layout = settings["layout"]

        scale_x = area.width() / cw
        scale_y = area.height() / ch

        border, bottom = COLLAGE_FRAME_GEOMETRY[
            settings["frame"]
        ]

        # Very small tiles are represented by their actual
        # geometry rather than unreadable numbers or expensive
        # thumbnail requests that cannot convey useful detail.
        meaningful_paths = [
            path
            for path, (_, _, sw, sh) in zip(paths, slots)
            if (
                (sw - 2 * border) * scale_x >= 8
                and (sh - 2 * border - bottom) * scale_y >= 8
            )
        ]

        maximum_width = max(
            (slot[2] * scale_x for slot in slots),
            default=1,
        )

        maximum_height = max(
            (slot[3] * scale_y for slot in slots),
            default=1,
        )

        stream = dialog.creation_stream(
            meaningful_paths,
            maximum_width,
            maximum_height,
            key=selected_layout,
        )

        def draw_tile(index, slot):
            sx, sy, sw, sh = slot

            tile = QRectF(
                area.x() + sx * scale_x,
                area.y() + sy * scale_y,
                sw * scale_x,
                sh * scale_y,
            )

            if settings["shadow"]:
                painter.fillRect(
                    tile.translated(
                        3 * scale_x,
                        3 * scale_y,
                    ),
                    QColor(0, 0, 0, 70),
                )

            if border or bottom:
                painter.fillRect(tile, QColor("white"))

            content = tile.adjusted(
                border * scale_x,
                border * scale_y,
                -border * scale_x,
                -(border + bottom) * scale_y,
            )

            painter.fillRect(content, QColor("#999999"))

            thumbnail = (
                stream.image(paths[index])
                if content.width() >= 8 and content.height() >= 8
                else None
            )

            if thumbnail is not None and not thumbnail.isNull():
                iw = thumbnail.width()
                ih = thumbnail.height()

                if iw > 0 and ih > 0:
                    source_rect = QRectF(0, 0, iw, ih)

                    if placement.currentData() == "fill":
                        scale = max(
                            content.width() / iw,
                            content.height() / ih,
                        )
                        crop_width = content.width() / scale
                        crop_height = content.height() / scale

                        source_rect = QRectF(
                            (iw - crop_width) / 2,
                            (ih - crop_height) / 2,
                            crop_width,
                            crop_height,
                        )
                        target = content
                    else:
                        scale = min(
                            content.width() / iw,
                            content.height() / ih,
                        )
                        target_width = iw * scale
                        target_height = ih * scale

                        target = QRectF(
                            content.center().x() - target_width / 2,
                            content.center().y() - target_height / 2,
                            target_width,
                            target_height,
                        )

                    painter.drawImage(
                        target, thumbnail, source_rect
                    )
            if tile.width() >= 4 and tile.height() >= 4:
                painter.setPen(QPen(QColor("#555555"), 0.6))
                painter.drawRect(tile)

        for index, slot in enumerate(slots):
            draw_tile(index, slot)

        painter.end()
        target.setPixmap(QPixmap.fromImage(image))

        if selected_layout == "scattered":
            note = (
                "Illustrative preview. Scattered/Polaroid rotation "
                "angles are selected before review and retained for rendering."
            )
        else:
            note = (
                "Approximate composition using cached thumbnails. "
                "Final rendering may differ."
            )

        if shuffle.isChecked():
            note += (
                " Shuffle will rearrange the image list before "
                "Review Changes."
            )

        preview_note.setText(note)

    # All updates are GUI-thread-only and use existing cached
    # thumbnails. No additional decoding or rendering workers.
    for widget in (
        design, canvas, placement, borders, background,
    ):
        widget.currentIndexChanged.connect(dialog.schedule_creation_preview)

    for widget in (spacing,):
        widget.valueChanged.connect(dialog.schedule_creation_preview)

    for widget in (custom_canvas, custom_color):
        widget.textChanged.connect(dialog.schedule_creation_preview)

    for widget in (shadow, shuffle):
        widget.toggled.connect(dialog.schedule_creation_preview)

    dialog.configure_responsive_preview(
        preview_image,
        refresh_preview,
    )

    dialog.configure_creation_renderer(
        lambda target: refresh_preview(target=target)
    )

    preview_image.setMaximumHeight(16777215)

    dialog.ordered.changed.connect(
        dialog.schedule_creation_preview
    )

    dialog.ordered.thumbnail_changed.connect(
        dialog.schedule_creation_preview
    )

    refresh_preview()

    buttons = QDialogButtonBox(
        QDialogButtonBox.Ok | QDialogButtonBox.Cancel
    )
    style_button_box(buttons)

    dialog.create = buttons.button(QDialogButtonBox.Ok)
    configure_review_button(dialog.create)

    dialog.add_source_notice(outer)
    outer.addWidget(buttons)

    def validate_collage_settings():
        settings = current_settings()
        dimensions = settings["canvas"]
        if not re.fullmatch(r"[1-9][0-9]{0,5}x[1-9][0-9]{0,5}", dimensions):
            raise ValueError("Enter dimensions as WIDTHxHEIGHT.")

        color = settings["background"]
        if (
            not re.fullmatch(r"[A-Za-z0-9#(),._%+ -]{1,64}", color)
            or ".." in color
        ):
            raise ValueError(
                "Use a valid ImageMagick color name or hex color."
            )

        ready = dialog.ordered.counts()[0]
        if ready > 0:
            collage_slots(settings, ready)

    def update_controls(*_):
        update_limit_status()
        dialog.update_creation_readiness(
            ("png",), validate_collage_settings
        )
        if dialog.finish_result is not None:
            dialog.create.setEnabled(False)

    dialog.update_controls = update_controls
    dialog.bind_creation_updates(update_controls)

    for widget in (
        design, canvas, placement, borders, background,
    ):
        widget.currentIndexChanged.connect(update_controls)

    spacing.valueChanged.connect(update_controls)
    custom_canvas.textChanged.connect(update_controls)
    custom_color.textChanged.connect(update_controls)
    shadow.toggled.connect(update_controls)
    output.textChanged.connect(update_controls)

    dialog.ordered.add_initial_paths(pictures)
    update_controls()

    def accept():
        nonlocal approved
        if dialog.finish_result is not None:
            return

        target = dialog.approve_creation_target()
        if target is None:
            return

        selected_images = dialog.ordered.eligible_paths()
        if not selected_images:
            return

        import random
        from kim_composition_planning import freeze_collage_settings

        try:
            if shuffle.isChecked():
                paths = list(selected_images)
                random.SystemRandom().shuffle(paths)
                QMessageBox.information(
                    dialog,
                    "Shuffled image order",
                    "The selected images will now be rearranged. "
                    "Review their order before creating the collage."
                )

                # Shuffle eligible positions, retaining blocked rows.
                eligible = set(selected_images)
                shuffled = iter(paths)

                order = [
                    next(shuffled) if path in eligible else path
                    for path in dialog.ordered.ordered_paths()
                ]

                dialog.ordered.images.reorder(order)

                shuffle.setChecked(False)
                refresh_preview()
                return

            active = current_settings()
            settings = freeze_collage_settings(
                active, len(selected_images)
            )

            plan = dialog.review_creation_file(
                "Collage", target, ("png",),
                (
                    ("Layout:", design.currentText()),
                    ("Canvas:", active["canvas"]),
                    ("Placement:", placement.currentText()),
                    ("Frame:", borders.currentText()),
                    ("Spacing:", str(spacing.value())),
                    ("Background:", active["background"]),
                    ("Shadow:", "Yes" if shadow.isChecked() else "No"),
                    ("Order:", "Composition order"),
                ),
            )

            if plan is None:
                return

            plan["settings"] = settings
            approved = plan
            dialog.done(QDialog.Accepted)
            return

        except (OSError, ValueError) as exc:
            QMessageBox.warning(dialog, "Cannot approve collage", str(exc))
            return

    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)

    accepted = dialog.exec() == QDialog.Accepted


    return approved if accepted else None


def review_legacy_collage_plan(pictures, target, args):
    """Qualify, preview and review a frozen legacy collage."""
    from PySide6.QtCore import QEventLoop, QTimer, QThread, Signal
    from kim_composition import (
        COLLAGE_MAX_IMAGES,
        _validate_legacy_collage_settings,
        freeze_composition,
        render_legacy_collage_preview,
    )
    from kim_job import (
        create_job_progress_dialog,
        run_progress_worker,
    )
    from kim_process import ProcessCancelled

    pictures = list(pictures)

    if len(pictures) > COLLAGE_MAX_IMAGES:
        raise ValueError(
            f"Collage supports at most {COLLAGE_MAX_IMAGES} images."
        )

    app = QApplication.instance() or QApplication(sys.argv)
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)

    dialog = OrderedImageDialog()
    dialog.ordered = CreationImages(dialog, "Collage")
    ordered = dialog.ordered

    def busy():
        return (
            ordered._initial_admission
            or ordered.admission_worker is not None
            or ordered.worker is not None
        )

    try:
        preparation = create_job_progress_dialog(
            "Inspecting selected images",
            "Cancel",
            0,
            0,
            parent=dialog,
        )

        cancelled = False

        def cancel_preparation():
            nonlocal cancelled

            cancelled = True
            ordered.stop()

        def check_ready(*_):
            if cancelled:
                if (
                    not busy()
                    and ordered.thumbnail_worker is None
                ):
                    preparation.complete()
                return

            ready, blocked, pending = ordered.counts()

            preparation.setLabelText(
                f"Inspecting images: {ready} ready, "
                f"{blocked} blocked, {pending} pending"
            )

            if not busy() and not pending:
                preparation.complete()

        preparation.canceled.connect(cancel_preparation)
        ordered.changed.connect(check_ready)
        ordered.idle.connect(check_ready)

        ordered.add_paths(pictures)

        QTimer.singleShot(0, check_ready)

        try:
            preparation.exec()
        finally:
            ordered.changed.disconnect(check_ready)
            ordered.idle.disconnect(check_ready)
            preparation.canceled.disconnect(cancel_preparation)
            preparation.deleteLater()

        if cancelled or not ordered.validate_sources():
            return None

        paths = ordered.eligible_paths()

        settings = _validate_legacy_collage_settings(
            args, len(paths)
        )

        observations = {
            path: ordered.states[path][2]["stamp"]
            for path in paths
        }

        preview_plan = freeze_composition(
            paths,
            target,
            observations=observations,
        )

        preview_plan["settings"] = settings

        class MontagePreviewWorker(QThread):
            progressed = Signal(str, int)

            def run(self):
                self.payload = None
                self.error = None

                try:
                    self.payload = render_legacy_collage_preview(
                        preview_plan,
                        cancelled=self.isInterruptionRequested,
                        progress=lambda message, percent=-1: self.progressed.emit(message, percent),
                    )
                except ProcessCancelled:
                    pass
                except Exception as exc:
                    self.error = str(exc)

        progress = create_job_progress_dialog(
            "Preparing collage preview",
            "Cancel",
            0,
            0,
            parent=dialog,
        )

        worker = MontagePreviewWorker(progress)

        def update_progress(message, percent):
            if progress.cancelling:
                return

            progress.setLabelText(message)

            if percent < 0:
                progress.bar.setRange(0, 0)
            else:
                progress.bar.setRange(0, 100)
                progress.bar.setValue(percent)

        worker.progressed.connect(update_progress)

        run_progress_worker(progress, worker)

        was_cancelled = (
            progress.cancelling
            or worker.isInterruptionRequested()
        )

        payload = worker.payload
        error = worker.error

        progress.deleteLater()

        if was_cancelled:
            return None

        if error or not payload:
            QMessageBox.warning(
                dialog,
                "Cannot preview collage",
                error or "The collage preview could not be rendered.",
            )
            return None

        preview = QPixmap()

        if not preview.loadFromData(payload, "PNG"):
            QMessageBox.warning(
                dialog,
                "Cannot preview collage",
                "The rendered collage preview is invalid.",
            )
            return None

        def show_preview(widget):
            width, height = dialog.preview_canvas_size(widget)

            widget.setPixmap(
                preview.scaled(
                    width,
                    height,
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation,
                )
            )

            widget.setToolTip(
                "Representative collage rendered using the "
                "approved image order, rotations and layout. "
                "Tile dimensions are reduced for preview."
            )

        dialog.configure_creation_renderer(show_preview)
        dialog._creation_preview_heading = "Representative collage preview"

        details = (
            ("Style:", "Legacy scattered tiles"),
            ("Tile size:", settings["size"]),
            ("Tile grid:", settings["tile"]),
            ("Overlap:", f"{settings['overlap']}%"),
            ("Border:", f"{settings['border']}%"),
            ("Background:", settings["background"]),
            ("Shadow:", "Yes" if settings["shadow"] else "No"),
            ("Images:", len(paths)),
            ("Rotation:", "Fixed rotation assignments"),
        )

        return dialog.review_creation_file(
            "Collage",
            target,
            ("png",),
            details,
            frozen_settings=settings,
        )

    finally:
        ordered.stop()

        if busy() or ordered.thumbnail_worker is not None:
            shutdown = QEventLoop(dialog)
            ordered.idle.connect(shutdown.quit)
            shutdown.exec()

        dialog.deleteLater()
