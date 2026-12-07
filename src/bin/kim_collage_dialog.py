#!/usr/bin/env python3
"""Single-window Qt 6 configuration for KIMng's existing collage renderer."""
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
    CreationImages, OrderedImageDialog, creation_output,
)




def collect_collage_plan(pictures):
    from kim_composition import (
        COLLAGE_MAX_IMAGES,
        COLLAGE_MAX_SPACING,
        COLLAGE_FRAME_GEOMETRY,
        collage_slots,
    )

    approved = None

    pictures = list(pictures)
    original_count = len(pictures)
    omitted_count = max(0, original_count - COLLAGE_MAX_IMAGES)
    pictures = pictures[:COLLAGE_MAX_IMAGES]

    app = QApplication.instance() or QApplication(sys.argv)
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
    output = QLineEdit(os.path.join(initial_dir, "collage.png"))
    output.setCursorPosition(0)
    browse = QPushButton("Browse…")

    output_layout.addWidget(output)
    output_layout.addWidget(browse)
    form.addRow("Save as:", output_row)
    collision = QLabel(); collision.setWordWrap(True)
    collision.setAccessibleName('Planned collage filename collision')
    form.addRow('', collision)

    displayed_target = None

    def update_collision():
        nonlocal displayed_target
        displayed_target = None
        message = ''
        try:
            requested, candidate = creation_output(
                output.text(), ('png',), dialog.ordered.ordered_paths()
            )
            displayed_target = str(candidate)
            message = (
                f'Output exists. Proposed filename: {candidate}'
                if requested != candidate
                else ''
            )
        except (OSError, ValueError) as exc:
            message = str(exc)
        collision.setText(message)
        collision.setVisible(bool(message))

    output.textChanged.connect(update_collision)
    update_collision()

    def browse_output():
        filename, _ = QFileDialog.getSaveFileName(
            dialog,
            "Save Collage",
            output.text(),
            "PNG Images (*.png)",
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

    settings_status = QLabel()
    settings_status.setWordWrap(True)
    settings_status.setAccessibleName("Collage settings validation")
    settings_status.hide()
    layout.insertWidget(
        layout.indexOf(preview_heading),
        settings_status,
    )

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

    def update_selection(*_):
        paths = dialog.ordered.ordered_paths()
        ready, blocked, pending = dialog.ordered.counts()
        count = len(paths)

        selection_status.setText(
            f"{count} selected images · "
            f"{ready} ready · "
            f"{blocked} blocked · "
            f"{pending} inspecting"
            + (
                "\n" + dialog.ordered.exclusion_message()
                if blocked else ""
            )
        )

        dialog.create.setEnabled(
            ready > 0
            and pending == 0
            and dialog.ordered.worker is None
            and dialog.finish_result is None
        )

        update_limit_status()

        error = ""

        if ready > 0 and pending == 0:
            try:
                collage_slots(current_settings(), ready)
            except ValueError as exc:
                error = str(exc)

        settings_status.setText(error)
        settings_status.setVisible(bool(error))

        if (
            error
            or not displayed_target
            or getattr(dialog.ordered, "_initial_admission", False)
        ):
            dialog.create.setEnabled(False)


    dialog.bind_creation_updates(update_selection)

    for widget in (
        design, canvas, placement, borders, background,
    ):
        widget.currentIndexChanged.connect(update_selection)

    spacing.valueChanged.connect(update_selection)
    custom_canvas.textChanged.connect(update_selection)
    custom_color.textChanged.connect(update_selection)
    shadow.toggled.connect(update_selection)
    output.textChanged.connect(update_selection)

    dialog.ordered.inventory_changed.connect(update_collision)
    dialog.ordered.add_initial_paths(pictures)
    update_selection()

    def accept():
        nonlocal approved
        previous_target = displayed_target
        update_selection()

        if not dialog.create.isEnabled():
            return

        if not dialog.ordered.validate_sources():
            update_selection()
            return

        selected_images = dialog.ordered.eligible_paths()

        if not selected_images:
            return
        dimensions = (
            custom_canvas.text().strip()
            if canvas.currentData() == "custom"
            else canvas.currentData()
        )

        if not re.fullmatch(r"[1-9][0-9]{0,5}x[1-9][0-9]{0,5}", dimensions):
            QMessageBox.warning(
                dialog, "Invalid canvas",
                "Enter dimensions as WIDTHxHEIGHT."
            )
            return

        name = output.text().strip()
        if not name:
            QMessageBox.warning(
                dialog, "Missing output",
                "Choose an output filename."
            )
            return

        if not name.lower().endswith(".png"):
            name += ".png"

        if not os.path.isdir(os.path.dirname(os.path.abspath(name))):
            QMessageBox.warning(
                dialog, "Invalid destination",
                "The selected output directory does not exist."
            )
            return

        color = (
            custom_color.text().strip()
            if background.currentData() == "custom"
            else background.currentData()
        )

        if not re.fullmatch(r"[A-Za-z0-9#(),._%+ -]{1,64}", color):
            QMessageBox.warning(
                dialog, "Invalid background",
                "Use a valid ImageMagick color name or hex color."
            )
            return

        update_collision()

        if not displayed_target:
            QMessageBox.warning(
                dialog, 'Invalid destination', collision.text()
            )
            return

        if displayed_target != previous_target:
            collision.setText(
                'Destination changed. Review the new filename, then Create:\n'
                + displayed_target
            )
            return


        import random
        from kim_composition import freeze_collage_settings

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

            settings = freeze_collage_settings(
                current_settings(), len(selected_images)
            )

            plan = dialog.review_creation_file(
                "Collage", displayed_target, ("png",),
                (
                    ("Layout:", design.currentText()),
                    ("Canvas:", dimensions),
                    ("Placement:", placement.currentText()),
                    ("Frame:", borders.currentText()),
                    ("Spacing:", str(spacing.value())),
                    ("Background:", color),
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
