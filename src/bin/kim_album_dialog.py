#!/usr/bin/env python3
"""KIMng PDF Album editor with ordered images, captions and page preview."""
from kim_dialog_buttons import style_button_box, configure_review_button

import os
from pathlib import Path

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QPen
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QVBoxLayout, QWidget, QCheckBox, QTableWidget,
    QTableWidgetItem, QPlainTextEdit, QHeaderView, QGroupBox,
)

from kim_ui import tr
from kim_annotations import clean_text
from kim_create_dialog import (
    CreationImages, OrderedImageDialog,
    creation_output, )

# KIMNG_ALBUM_ORDERED_PREVIEW_V1
# These capacities match the existing kim_all album renderer.
LAYOUTS = [
    ("1 × 1, Portrait", "1", 1, 1, False),
    ("1 × 1, Landscape", "2", 1, 1, True),
    ("1 × 2, Landscape", "3", 1, 2, True),
    ("2 × 1, Portrait", "4", 2, 1, False),
    ("2 × 2, Landscape", "5", 2, 2, True),
    ("3 × 2, Portrait", "6", 3, 2, False),
    ("3 × 4, Landscape", "7", 3, 4, True),
    ("4 × 4, Landscape", "8", 4, 4, True),
]


class AlbumDialog(OrderedImageDialog):
    def __init__(self, images):
        super().__init__()
        self.captions_by_path = {}
        self.displayed_target = None

        self.setWindowTitle("KIMng - Create a PDF album")
        self.setMinimumWidth(900)
        self.resize(1200, 760)

        outer, splitter, left, layout = self.creation_splitter_layout()

        self.ordered = CreationImages(self, "PDF Album")
        self.ordered.use_expanding_image_list()
        left.addWidget(self.ordered, 1)

        self.selection_status = QLabel()
        self.selection_status.setWordWrap(True)
        left.addWidget(self.selection_status)

        form = QFormLayout()
        layout.addLayout(form)

        self.album_layout = QComboBox()
        for label, key, _, _, _ in LAYOUTS:
            self.album_layout.addItem(label, key)
        self.album_layout.setCurrentIndex(4)
        form.addRow("Layout:", self.album_layout)

        annotation_group = QGroupBox(
            tr("Captions beneath each image")
        )
        annotation_layout = QVBoxLayout(annotation_group)

        annotation_form = QFormLayout()
        annotation_layout.addLayout(annotation_form)
        layout.addWidget(annotation_group)

        self.caption_source = QComboBox()
        for label, key in (
            (tr("None"), "none"),
            (tr("Embedded caption"), "embedded"),
            (tr("Filename"), "filename"),
            (tr("Custom per-image captions"), "custom"),
        ):
            self.caption_source.addItem(label, key)

        annotation_form.addRow(
            tr("Caption source:"), self.caption_source
        )

        self.capture_date = QCheckBox(tr("Include image capture date"))
        self.camera_lens = QCheckBox(
            tr("Include camera and lens")
        )

        annotation_form.addRow(self.capture_date)
        annotation_form.addRow(self.camera_lens)

        from kim_create_dialog import CreationCaptionView

        self.captions = CreationCaptionView(self)
        self.captions.setMaximumHeight(164)
        self.captions.hide()
        annotation_layout.addWidget(self.captions)

        source_dir = (
            str(Path(images[0]).absolute().parent)
            if images else str(Path.home())
        )

        self.output = QLineEdit(
            os.path.join(source_dir, "pdfalbum.pdf")
        )
        self.output.setCursorPosition(0)
        browse = QPushButton("Browse…")

        output_row = QWidget()
        output_layout = QHBoxLayout(output_row)
        output_layout.setContentsMargins(0, 0, 0, 0)
        output_layout.addWidget(self.output, 1)
        output_layout.addWidget(browse)

        form.addRow("Save PDF:", output_row)

        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )
        layout.addWidget(self.status)

        layout.addWidget(QLabel("Page preview"))

        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        from PySide6.QtWidgets import QSizePolicy

        self.preview.setMinimumHeight(220)
        self.preview.setSizePolicy(
            QSizePolicy.Ignored,
            QSizePolicy.Ignored,
        )

        self.preview.setMinimumWidth(0)
        self.preview.setAccessibleName(
            "Approximate PDF album first-page preview"
        )
        layout.addWidget(self.preview, 1)


        self.configure_responsive_preview(
            self.preview,
            self.update_preview,
        )

        self.preview_note = QLabel(
            "Approximate first-page preview using cached thumbnails."
        )
        self.preview_note.setWordWrap(True)
        layout.addWidget(self.preview_note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        style_button_box(buttons)
        self.create = buttons.button(QDialogButtonBox.Ok)
        configure_review_button(self.create)

        self.add_source_notice(outer)
        outer.addWidget(buttons)

        browse.clicked.connect(self.choose_output)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        self.bind_creation_updates(self.selection_changed)
        self.ordered.thumbnail_changed.connect(self.schedule_creation_preview)

        self.album_layout.currentIndexChanged.connect(
            self.update_preview
        )
        self.caption_source.currentIndexChanged.connect(
            self.caption_mode_changed
        )
        self.capture_date.toggled.connect(self.annotation_changed)
        self.camera_lens.toggled.connect(self.annotation_changed)
        self.output.textChanged.connect(self.update_controls)

        self.ordered.source_policy = self.album_source_reason
        self.ordered.add_initial_paths(images)
        self.selection_changed()

    def paths(self):
        return self.ordered.ordered_paths()

    def caption_mode_changed(self, *_):
        custom = self.caption_source.currentData() == "custom"

        if custom:
            self.captions.set_paths(self.paths())

        self.captions.setVisible(custom)
        self.annotation_changed()

    def selection_changed(self, *_):
        paths = tuple(self.paths())

        if paths != getattr(self, "_caption_inventory", None):
            self._caption_inventory = paths
            active = set(paths)

            for path in tuple(self.captions_by_path):
                if path not in active:
                    del self.captions_by_path[path]

            if self.caption_source.currentData() == "custom":
                self.captions.set_paths(paths)

        self.update_controls()

    def caption_changed(self, path, text):
        if path in self.paths():
            self.captions_by_path[path] = text
            self.update_preview()

    def chosen_layout(self):
        key = self.album_layout.currentData()
        return next(
            spec for spec in LAYOUTS if spec[1] == key
        )

    def album_source_reason(self, path, details):
        annotated = (
            self.caption_source.currentData() != "none"
            or self.capture_date.isChecked()
            or self.camera_lens.isChecked()
        )

        if annotated and (
            details["frames"] != 1
            or details["animated_png"]
        ):
            return (
                "Captions and camera information require "
                "single-frame images"
            )

        return None

    def annotation_changed(self, *_):
        self.ordered.refresh_items()
        self.update_controls()

    def validate_album_settings(self):
        if self.ordered.counts()[0] > 200:
            raise ValueError("PDF Album supports up to 200 images.")

    def update_controls(self, *_):
        self.update_creation_readiness(
            ("pdf",),
            self.validate_album_settings,
        )

        self.schedule_creation_preview()

    def choose_output(self):
        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Save PDF Album",
            self.output.text(),
            "PDF documents (*.pdf)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if filename:
            self.output.setText(filename)



    def update_preview(self, *_):
        paths = self.ordered.preview_paths()
        _, _, columns, rows, landscape = self.chosen_layout()

        page_width, page_height = (
            (842, 595) if landscape else (595, 842)
        )

        width, height = self.preview_page_geometry(
            self.preview,
            page_width,
            page_height,
        )

        image = QImage(
            width,
            height,
            QImage.Format_ARGB32_Premultiplied,
        )

        image.fill(QColor("white"))

        painter = QPainter(image)
        painter.setRenderHint(
            QPainter.SmoothPixmapTransform, True
        )

        page = QRectF(
            1.0,
            1.0,
            max(1.0, width - 2.0),
            max(1.0, height - 2.0),
        )

        painter.fillRect(page, QColor("white"))
        painter.setPen(QPen(QColor("#aaaaaa"), 1))
        painter.drawRect(page)

        gap = max(2.0, page.width() * 0.018)
        margin = max(5.0, page.width() * 0.035)

        cell_width = (
            page.width() - margin * 2
            - gap * (columns - 1)
        ) / columns

        cell_height = (
            page.height() - margin * 2
            - gap * (rows - 1)
        ) / rows

        annotated = (
            self.caption_source.currentData() != "none"
            or self.capture_date.isChecked()
            or self.camera_lens.isChecked()
        )

        self.prepare_composition_preview(
            paths[:columns * rows],
            cell_width * 2,
            cell_height * 2,
        )

        for index, path in enumerate(
            paths[:columns * rows]
        ):
            row = index // columns
            column = index % columns

            rect = QRectF(
                page.x() + margin
                + column * (cell_width + gap),
                page.y() + margin
                + row * (cell_height + gap),
                max(1.0, cell_width),
                max(1.0, cell_height),
            )

            caption_height = (
                rect.height() * 0.23 if annotated else 0
            )

            picture = QRectF(
                rect.x(), rect.y(),
                rect.width(),
                max(1.0, rect.height() - caption_height),
            )

            painter.fillRect(
                picture, QColor("white")
            )

            self.paint_fitted_thumbnail(
                painter,
                self.ordered.preview_image(path),
                picture,
            )

            if annotated:
                mode = self.caption_source.currentData()

                if mode == "custom":
                    label = self.captions_by_path.get(
                        path, ""
                    )
                elif mode == "filename":
                    label = Path(path).name
                elif mode == "embedded":
                    label = "Embedded caption"
                else:
                    label = ""

                if self.capture_date.isChecked():
                    label += "  Date"
                if self.camera_lens.isChecked():
                    label += "  Camera/lens"

                font = painter.font()
                font.setPixelSize(7)
                painter.setFont(font)
                painter.setPen(QColor("#333333"))

                caption_rect = QRectF(
                    rect.x(),
                    picture.bottom(),
                    rect.width(),
                    caption_height,
                )

                painter.drawText(
                    caption_rect,
                    Qt.AlignHCenter | Qt.AlignVCenter,
                    painter.fontMetrics().elidedText(
                        label.strip(),
                        Qt.ElideRight,
                        max(1, int(rect.width())),
                    ),
                )

        painter.end()

        self.preview.setPixmap(
            QPixmap.fromImage(image)
        )

        notes = [
            "Approximate first-page preview.",
            "The final PDF uses the selected layout.",
        ]

        if len(paths) > columns * rows:
            notes.append(
                "Additional images continue on later pages."
            )

        if any(
            self.ordered.states[path][2] is not None
            and self.ordered.states[path][2]["frames"] > 1
            for path in paths
        ):
            notes.append(
                "Multi-frame sources may change pagination."
            )

        if self.caption_source.currentData() == "embedded":
            notes.append(
                "Embedded captions use placeholders."
            )

        self.preview_note.setText(" ".join(notes))

    def accept(self):
        if self.finish_result is not None:
            return

        previous_target = self.displayed_target
        self.update_controls()

        if (
            not self.create.isEnabled()
            or not self.ordered.validate_sources()
        ):
            return

        if self.displayed_target != previous_target:
            self.status.setText(
                "Destination changed. Review the new "
                "numbered filename, then Create."
            )
            return

        paths = self.ordered.eligible_paths()

        from kim_composition import validate_pdf_settings

        settings = {
            "layout": self.album_layout.currentData(),
            "caption_mode": self.caption_source.currentData(),
            "capture_date": self.capture_date.isChecked(),
            "camera_lens": self.camera_lens.isChecked(),
            "captions": tuple(
                clean_text(
                    self.captions_by_path.get(path, "")
                )
                for path in paths
            ),
        }

        try:
            validate_pdf_settings(
                "album", settings, len(paths)
            )
        except ValueError as exc:
            self.status.setText(str(exc))
            return

        plan = self.review_creation_file(
            "PDF Album",
            self.displayed_target,
            ("pdf",),
            (
                ("Layout:", self.album_layout.currentText()),
                ("Selected images:", len(paths)),
                ("Captions:", self.caption_source.currentText()),
                (
                    "Include image capture date:",
                    "Yes" if settings["capture_date"] else "No",
                ),
                (
                    "Include camera and lens:",
                    "Yes" if settings["camera_lens"] else "No",
                ),
                ("Order:", "Composition order"),
            ),
        )

        if plan is None:
            return

        plan["settings"] = settings
        self.approved_composition = plan
        self.done(QDialog.Accepted)
        return
