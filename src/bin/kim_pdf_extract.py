#!/usr/bin/env python3
"""KIMng PDF embedded-image extraction, reviewed and create-only."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()


import os
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QComboBox,
    QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
    QStackedWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget, QSizePolicy,
)

from kim_dialog_buttons import style_button
from kim_process import ProcessError, run_bounded_process
from kim_pdf_pages import (
    PDFError, identity, inspect_pdf, execute_pdf,
    publish_pdf_output, pdf_stage_workspace, validate_pdf_selection,
    initial_pdf_destination, resolve_pdf_destination,
    add_pdf_destination_controls,
    configure_pdf_review_table,
    add_pdf_review_details,
    KDialogBatchProgress,
)
from kim_pdf_pages import pdf_display_destination
from kim_pdf_pages import add_pdf_visual_preview, PDFThumbnailCache
from kim_review_ui import (
    DestinationReviewLifecycle,
    ReviewPreviewTask,
    InventoryThumbnailScheduler,
)
from PySide6.QtCore import QTimer, QSize
from PySide6.QtGui import QIcon, QPixmap


ACTION = "Extract embedded images from PDF"

# The listing is produced by Poppler. Keep parsing fail-closed.
IMAGE_LINE = re.compile(
    r"^\s*(\d+)\s+(\d+)\s+"
    r"(image|mask|smask|stencil)\s+"
    r"(\d+)\s+(\d+)\s+"
    r"(\S+)\s+(\d+)\s+(\d+)\s+(\S+)\b"
)

# JPEG/JP2 are retained in their native encoded form.
# Other raster images use PNG, except CMYK uses TIFF.
EXTRACTION_OPTIONS = (
    "-png", "-tiff", "-j", "-jp2"
)




from kim_image_encoding import inspect_pdf_raster

def component_label(kind):
    return {
        "image": "Image",
        "smask": "Transparency mask",
        "mask": "Image mask",
        "stencil": "Stencil mask",
    }.get(kind, "Mask")


def format_label(encoding):
    return {
        "jpeg": "JPEG",
        "jpg": "JPEG",
        "jpx": "JPEG 2000",
        "jp2": "JPEG 2000",
        "png": "PNG",
        "tif": "TIFF",
        "tiff": "TIFF",
        "ccitt": "CCITT",
        "jbig2": "JBIG2",
        "image": "PDF raster",
    }.get(encoding.lower(), encoding.upper())


def extension_for(record):
    encoding = record["encoding"].lower()
    color = record["color"].lower()

    if encoding == "jpeg":
        return "jpg"
    if encoding in ("jp2", "jpx"):
        return "jp2"
    if color == "cmyk":
        return "tif"
    return "png"




def image_listing(source, first, last, *, background=False):
    """Return ordered image records grouped by PDF page."""

    if not 1 <= first <= last <= source["pages"]:
        raise PDFError("Invalid PDF image listing page range.")

    data = execute_pdf(
        source["path"],
        [
            "pdfimages",
            "-f", str(first),
            "-l", str(last),
            "-list", "-",
        ],
        expected=source["identity"],
        background=background,
    )

    records = defaultdict(list)
    previous_page = first

    for line in data.splitlines():
        match = IMAGE_LINE.match(line)

        if not match:
            if line.strip() and line.lstrip()[0:1].isdigit():
                raise PDFError(
                    "Unrecognized PDF image listing: "
                    + line[:180]
                )
            continue

        (
            page_number, number, kind,
            width, height, color,
            components, bpc, encoding,
        ) = match.groups()

        page = int(page_number)

        if not first <= page <= last or page < previous_page:
            raise PDFError(
                "Unexpected page in PDF image listing."
            )

        previous_page = page

        records[page].append({
            "page": page,
            "number": len(records[page]),
            "kind": kind,
            "width": int(width),
            "height": int(height),
            "color": color,
            "components": int(components),
            "bpc": int(bpc),
            "encoding": encoding,
        })

    return records



def extract_pdf_page(
    source, page, stage, records,
    progress=None, *, background=False,
):
    """Extract and validate one ordered PDF page inventory."""
    root = stage / "asset"

    execute_pdf(
        source["path"],
        [
            "pdfimages",
            "-f", str(page),
            "-l", str(page),
            *EXTRACTION_OPTIONS,
            "-", str(root),
        ],
        progress,
        expected=source["identity"],
        background=background,
        timeout=30 if background else 300,
    )

    extracted = []

    for candidate in stage.iterdir():
        match = re.fullmatch(
            r"asset-(\d+)\."
            r"(png|tif|jpg|jp2)",
            candidate.name,
        )
        if not match:
            raise PDFError(
                "Unexpected extracted artifact: "
                + candidate.name
            )

        extracted.append((
            int(match.group(1)),
            candidate,
        ))

    extracted.sort(key=lambda item: item[0])

    expected_records = records

    if len(extracted) != len(expected_records):
        raise PDFError(
            "PDF image listing and extracted "
            "image count disagree."
        )

    for ordinal, (_, candidate) in enumerate(extracted):
        expected_ext = extension_for(
            expected_records[ordinal]
        )

        if candidate.suffix.lower() != (
            "." + expected_ext
        ):
            raise PDFError(
                "PDF image encoding differed "
                "from the approved review."
            )

    return extracted

def render_embedded_preview(artifact):
    """Decode a bounded preview of an extracted raster."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QImage
    from kim_photo_selection import read_thumbnail
    from kim_process import run_bounded_process

    if not artifact.is_file() or artifact.is_symlink() or not artifact.stat().st_size:
        raise PDFError("Embedded preview unavailable.")

    try:
        image, _ = read_thumbnail(
            str(artifact), QSize(640, 640), allow_upscale=False
        )
        return image

    except ValueError:
        if artifact.suffix.lower() != ".jp2":
            raise

    result = run_bounded_process(
        ["magick", str(artifact), "-thumbnail", "640x640>", "png:-"],
        limit=16 * 1024**2, timeout=30,
    )

    image = QImage.fromData(result.stdout, "PNG")

    if result.returncode or image.isNull():
        raise PDFError("JPEG 2000 preview could not be decoded.")

    return image


class ExtractDialog(QDialog):
    def __init__(self, paths):
        super().__init__()

        self.paths = list(paths)
        self.sources = []
        self.entries = []
        self.entry_keys = {}
        self.listing_cache = {}
        self.plan = []
        self.signature = None
        self.naming_warnings = {}
        self.shared_directory = initial_pdf_destination()

        self.preview_cache = PDFThumbnailCache(
            extract_pdf_page, render_embedded_preview
        )

        self.tasks = set()
        self.revision = 0
        self.loading = True
        self.load_index = 0
        self.load_errors = []
        self.plan_task = None

        self.setWindowTitle(f"KIMng - {ACTION} - Settings")
        self.setMinimumWidth(740)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(10)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)

        self.build_settings()
        self.build_review()

        buttons = QHBoxLayout()

        self.back = QPushButton("Back")
        style_button(self.back, "back")
        self.back.clicked.connect(self.show_settings)
        buttons.addWidget(self.back)
        buttons.addStretch(1)

        self.actions = QDialogButtonBox()
        self.primary = self.actions.addButton(
            "Review Changes…", QDialogButtonBox.AcceptRole
        )
        style_button(self.primary, "review", workflow_colors=True)
        self.primary.clicked.connect(self.advance)

        cancel = self.actions.addButton(QDialogButtonBox.Cancel)
        style_button(cancel, "cancel", workflow_colors=True)
        cancel.clicked.connect(self.reject)

        buttons.addWidget(self.actions)
        outer.addLayout(buttons)

        self.settings_thumbnails = self.make_scheduler(
            self.settings_table, 0
        )
        self.review_thumbnails = self.make_scheduler(self.table, 1)

        self.finished.connect(self.shutdown_tasks)
        self.all_pages.toggled.connect(self.refresh_settings_rows)
        self.first.valueChanged.connect(self.refresh_settings_rows)
        self.last.valueChanged.connect(self.refresh_settings_rows)
        self.include_masks.toggled.connect(self.refresh_settings_rows)
        self.include_masks.toggled.connect(self.update_load_status)

        self.show_settings()
        QTimer.singleShot(0, self.load_next)

    def task(self, operation, callback):
        def completed(task, value, error, cancelled):
            self.tasks.discard(task)
            callback(task, value, error, cancelled)

        task = ReviewPreviewTask(operation, completed, self)
        self.tasks.add(task)
        task.start()
        return task

    def shutdown_tasks(self, *_):
        self.revision += 1
        self.row_generation = getattr(self, "row_generation", 0) + 1

        self.settings_thumbnails.shutdown()
        self.review_thumbnails.shutdown()

        for task in list(self.tasks):
            task.discard(wait=True)

        self.tasks.clear()
        self.preview_cache.close()

    def make_scheduler(self, table, stage):
        def prepare(key, item):
            if not 0 <= key < len(self.entries):
                return None
            return self.entries[key]

        def render(key, entry):
            source, page, ordinal, record = entry
            return self.preview_cache.get(
                source, page, ordinal,
                self.listing_cache[(source["path"], page)]
            )

        def apply(key, item, image, error):
            if image is not None and not image.isNull():
                item.setIcon(QIcon(QPixmap.fromImage(image.scaled(
                    QSize(96, 72), Qt.KeepAspectRatio,
                    Qt.SmoothTransformation
                ))))
            elif error:
                item.setToolTip(error)

        return InventoryThumbnailScheduler(
            table, self,
            render_fn=render,
            apply_fn=apply,
            prepare_fn=prepare,
            is_eligible_fn=lambda: self.stack.currentIndex() == stage,
        )

    def load_next(self):
        if self.load_index >= len(self.paths):
            self.loading = False
            self.refresh_settings_rows()
            self.update_load_status()
            self.settings_thumbnails.resume()
            return

        path = self.paths[self.load_index]
        self.load_index += 1
        self.update_load_status()

        def operation():
            source = inspect_pdf(path, background=True)
            listing = image_listing(
                source, 1, source["pages"], background=True
            )
            return source, listing

        def completed(task, value, error, cancelled):
            if cancelled or error or value is None:
                self.load_errors.append(
                    (path, error or "Inspection cancelled")
                )
            else:
                source, listing = value
                self.sources.append(source)

                for page, records in sorted(listing.items()):
                    self.listing_cache[(source["path"], page)] = records

                    for ordinal, record in enumerate(records):
                        key = len(self.entries)
                        self.entries.append(
                            (source, page, ordinal, record)
                        )
                        self.entry_keys[
                            (source["path"], page, ordinal)
                        ] = key

                if self.sources:
                    self.last.blockSignals(True)
                    self.last.setValue(
                        min(s["pages"] for s in self.sources)
                    )
                    self.last.blockSignals(False)

                self.refresh_settings_rows()

            QTimer.singleShot(0, self.load_next)

        self.task(operation, completed)

    def update_load_status(self):
        if self.loading:
            self.primary.setEnabled(False)
            self.inventory_status.setText(
                f"Inspecting PDFs: {self.load_index} / {len(self.paths)}"
            )
        else:
            self.primary.setEnabled(
                bool(self.entries) and not self.load_errors
            )

            images = sum(r["kind"] == "image" for _, _, _, r in self.entries)
            masks = len(self.entries) - images
            text = f"Found {images:,} images"
            if masks:
                text += f" and {masks:,} masks"
                if not self.include_masks.isChecked():
                    text += " (masks excluded)"
            text += "."

            if self.load_errors:
                text += " Inspection failed: " + "; ".join(
                    f"{Path(path).name}: {error}"
                    for path, error in self.load_errors
                )

            self.inventory_status.setText(text)

    def refresh_settings_rows(self, *_):
        if not hasattr(self, "settings_thumbnails"):
            return

        self.row_generation = getattr(self, "row_generation", 0) + 1
        generation = self.row_generation

        self.settings_thumbnails.suspend()
        self.settings_thumbnails.reset_inventory()
        self.settings_table.setRowCount(0)

        all_pages = self.all_pages.isChecked()
        first, last = self.first.value(), self.last.value()
        masks = self.include_masks.isChecked()
        entries = tuple(self.entries)

        def fill(start, row):
            if generation != self.row_generation:
                return

            stop = min(start + 100, len(entries))

            for key in range(start, stop):
                source, page, ordinal, record = entries[key]

                if (not all_pages and not first <= page <= last) or (
                    not masks and record["kind"] != "image"
                ):
                    continue

                self.settings_table.setRowCount(row + 1)

                item = QTableWidgetItem(
                    f"{Path(source['path']).name}  ·  Page {page}, item {ordinal + 1}"
                )
                item.setData(Qt.UserRole, key)
                self.settings_table.setItem(row, 0, item)

                self.settings_table.setItem(
                    row, 1, QTableWidgetItem(
                        f"{record['width']} × {record['height']}"
                    )
                )
                self.settings_table.setItem(
                    row, 2, QTableWidgetItem(
                        component_label(record["kind"])
                    )
                )
                self.settings_table.setRowHeight(row, 76)
                row += 1

            if stop < len(entries):
                QTimer.singleShot(0, lambda: fill(stop, row))
            elif self.stack.currentIndex() == 0:
                self.settings_thumbnails.resume()

        fill(0, 0)

    def show_settings(self):
        self.revision += 1

        if self.plan_task is not None:
            self.plan_task.requestInterruption()
            self.plan_task = None

        self.plan = []
        self.signature = None
        self.visual_preview.clear()

        self.setWindowTitle(f"KIMng - {ACTION} - Settings")
        self.stack.setCurrentIndex(0)
        self.back.hide()
        self.primary.setText("Review Changes…")
        style_button(self.primary, "review", workflow_colors=True)
        self.resize(1050, 640)

        if hasattr(self, "review_thumbnails"):
            self.review_thumbnails.suspend()
            self.settings_thumbnails.resume()
            self.update_load_status()


    def destination_controls(self, layout, review=False):
        current = "" if review else self.shared_directory

        controls = add_pdf_destination_controls(
            self, layout, current
        )

        if review:
            self.review_destination_controls = controls
        else:
            self.settings_destination_controls = controls
            controls.submitted.connect(controls.set_current)

        return controls.feedback, controls.entry

    def build_settings(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        layout.addWidget(QLabel(
            f"Selected PDF documents: {len(self.paths)}"
        ))

        form = QFormLayout()

        self.all_pages = QCheckBox("All pages")
        self.all_pages.setChecked(True)
        form.addRow("Pages:", self.all_pages)

        self.first = QSpinBox()
        self.first.setRange(1, 100000)

        self.last = QSpinBox()
        self.last.setRange(1, 100000)
        self.last.setValue(1)

        form.addRow("First page:", self.first)
        form.addRow("Last page:", self.last)

        def range_visibility(all_selected):
            self.first.setEnabled(not all_selected)
            self.last.setEnabled(not all_selected)

        self.all_pages.toggled.connect(range_visibility)
        range_visibility(True)

        self.include_masks = QCheckBox(
            "Extract masks as separate images"
        )
        self.include_masks.setChecked(False)
        self.include_masks.setToolTip(
            "Masks control transparency or stenciling. They are saved as "
            "separate files and are not combined with the images."
        )
        form.addRow("", self.include_masks)

        layout.addLayout(form)

        self.inventory_status = QLabel("Preparing inventory…")
        self.inventory_status.setWordWrap(True)
        layout.addWidget(self.inventory_status)

        self.settings_table = QTableWidget(0, 3)
        self.settings_table.setHorizontalHeaderLabels(
            ["Embedded image", "Dimensions", "Type"]
        )
        self.settings_table.setIconSize(QSize(96, 72))
        self.settings_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.settings_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.settings_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch
        )
        layout.addWidget(self.settings_table, 1)

        note = QLabel(
            "Extract raster images stored inside PDF documents. "
            "JPEG and JPEG 2000 data are preserved where supported. "
            "Other encodings are written as PNG or TIFF. "
            "Transparency masks are not combined with extracted images. Select the checkbox to save masks separately."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        # Keep destination separated from settings without
        # creating an oversized empty area.
        layout.addSpacing(14)

        self.destination_label, self.destination = (
            self.destination_controls(layout)
        )

        self.stack.addWidget(widget)

    def build_review(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.table = QTableWidget(0, 6)
        self.table.setIconSize(QSize(96, 72))
        self.table.setHorizontalHeaderLabels([
            "Input", "Page / image", "Output",
            "Destination", "Action", "Status",
        ])

        configure_pdf_review_table(
            self.table, "PDFExtractReviewColumns"
        )

        self.table.currentCellChanged.connect(
            lambda row, *_: self.update_details(row)
        )
        layout.addWidget(self.table, 1)

        add_pdf_visual_preview(
            self, layout, self.preview_cache.get,
            'Extracted image preview',
        )
        add_pdf_review_details(self, layout)

        layout.addSpacing(14)

        self.review_label, self.review_destination = (
            self.destination_controls(layout, review=True)
        )

        self.review_lifecycle = DestinationReviewLifecycle(
            self.review_destination_controls,
            self,
            invalidate=self.invalidate_review_destination,
            replan=self.submit_review_destination,
            unchanged=self.restore_review_destination,
        )
        self.review_destination.editingFinished.connect(
            self.review_lifecycle.submit
        )

        self.stack.addWidget(widget)

    def settings_signature(self):
        return (
            self.all_pages.isChecked(),
            self.first.value(),
            self.last.value(),
            self.include_masks.isChecked(),
            self.destination.text().strip(),
        )

    def update_details(self, row):
        if row < 0 or row >= len(self.plan):
            self.details.clear()
            self.visual_preview.clear()
            return

        source, page, ordinal, image, target, _ = self.plan[row]
        self.visual_preview.request(
            source, page, ordinal,
            self.listing_cache[(source["path"], page)],
        )
        details = [
            f"Source PDF: {source['path']}",
            f"Page: {page} of {source['pages']}",
            f"Item: {ordinal + 1} ({component_label(image['kind'])})",
            f"Dimensions: {image['width']} × {image['height']} pixels",
            f"Source encoding: {format_label(image['encoding'])}",
            f"Output format: {format_label(target.suffix.lstrip('.'))}",
            f"Output filename: {target.name}",
            f"Output folder: {target.parent}",
        ]
        if image["kind"] != "image":
            details.append(
                "This mask controls transparency or stenciling. "
                "It will be saved separately."
            )
        if str(target) in self.naming_warnings:
            details.extend([
                "",
                "The suggested name is already in use by an existing file "
                "or another planned output. A number was added to keep names unique.",
            ])
        self.details.setPlainText("\n".join(details))

    def advance(self):
        if self.stack.currentIndex() == 1:
            self.apply_changes()
            return

        self.setWindowTitle(
            f"KIMng - {ACTION} - Review Changes"
        )
        self.stack.setCurrentIndex(1)
        self.back.show()

        self.primary.setText("Apply Changes")
        style_button(self.primary, "apply", workflow_colors=True)

        self.resize(1160, 740)
        self.populate_review()


    def populate_review(self):
        self.revision += 1
        revision = self.revision

        if self.plan_task is not None:
            self.plan_task.requestInterruption()

        self.signature = None
        self.plan = []
        self.primary.setEnabled(False)
        self.visual_preview.clear()
        self.review_thumbnails.reset_inventory()
        self.settings_thumbnails.suspend()
        self.table.setRowCount(0)
        self.summary.setText("Preparing review…")

        signature = self.settings_signature()
        entries = tuple(self.entries)
        sources = tuple(self.sources)
        self.review_destination_controls.set_current(signature[-1])
        lifecycle = getattr(self, "review_lifecycle", None)
        if lifecycle is not None:
            lifecycle.sync_directory(signature[-1])

        def operation():
            from kim_process import checkpoint
            from kim_destination import allocate, DestinationReservations

            all_pages, first, last, masks, destination = signature

            if destination and not Path(destination).is_absolute():
                raise PDFError("Destination must be an absolute directory.")

            folders = {}

            for source in sources:
                checkpoint()

                if identity(source["path"]) != source["identity"]:
                    raise PDFError("Source changed: " + source["path"])

                if not all_pages and (
                    first > last or last > source["pages"]
                ):
                    raise PDFError(
                        "Invalid page range for " + Path(source["path"]).name
                    )

                folder = resolve_pdf_destination(
                    destination, source["path"]
                )
                folders[source["path"]] = (folder, folder.stat())

            plan, warnings = [], {}
            reserved = DestinationReservations()

            for source, page, ordinal, record in entries:
                checkpoint()

                if not all_pages and not first <= page <= last:
                    continue

                if not masks and record["kind"] != "image":
                    continue

                folder, info = folders[source["path"]]
                parent_id = (info.st_dev, info.st_ino)
                ext = extension_for(record)

                preferred = folder / (
                    f"{Path(source['path']).stem}-page-{page:03d}"
                    f"-image-{ordinal + 1:03d}.{ext}"
                )

                target = Path(allocate(
                    source["path"], str(preferred), "create", reserved,
                    preserve_alias=True,
                    _normalized_parent=(str(folder), info),
                ))

                if target != preferred:
                    warnings[str(target)] = (
                        "Existing filename: " + preferred.name
                        + "\nProposed unique filename: " + target.name
                    )

                plan.append((
                    source, page, ordinal, record, target, parent_id
                ))

                if len(plan) > 2000:
                    raise PDFError(
                        "More than 2,000 outputs. Choose a smaller page range."
                    )

            return plan, warnings

        def completed(task, value, error, cancelled):
            if revision != self.revision:
                return

            self.plan_task = None

            if cancelled:
                self.summary.setText("Review preparation cancelled.")
                return

            if error or value is None:
                self.summary.setText("Review blocked: " + error)
                return

            self.plan, self.naming_warnings = value
            self.table.setRowCount(0)
            self.fill_review_rows(0, revision, signature)

        self.plan_task = self.task(operation, completed)

    def fill_review_rows(self, start, revision, signature):
        if revision != self.revision or self.stack.currentIndex() != 1:
            return

        stop = min(start + 100, len(self.plan))
        self.table.setRowCount(stop)

        for row in range(start, stop):
            source, page, ordinal, record, target, _ = self.plan[row]
            key = self.entry_keys[(source["path"], page, ordinal)]

            values = (
                Path(source["path"]).name,
                f"{page} / {ordinal + 1}",
                target.name,
                pdf_display_destination(signature[-1], source["path"]),
                ("Extract" if record["kind"] == "image" else "Extract mask"),
                'Ready'
                if str(target) in self.naming_warnings else "Ready",
            )

            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)

                if column == 0:
                    item.setData(Qt.UserRole, key)
                elif column == 2:
                    item.setData(Qt.UserRole, str(target))

                self.table.setItem(row, column, item)

            self.table.setRowHeight(row, 76)

        self.summary.setText(
            f"Preparing review: {stop:,} / {len(self.plan):,}"
        )

        if stop < len(self.plan):
            QTimer.singleShot(
                0, lambda: self.fill_review_rows(stop, revision, signature)
            )
            return

        self.signature = signature

        self.summary.setText(
            f"{len(self.sources)} PDFs  |  {len(self.plan):,} files ready"
            + (f"  |  {len(self.naming_warnings):,} names numbered to avoid conflicts"
               if self.naming_warnings else "")
        )

        self.primary.setEnabled(bool(self.plan))
        self.review_thumbnails.resume()
        self.review_thumbnails.schedule()

        if self.plan:
            self.table.selectRow(0)
            self.update_details(0)

    def invalidate_review_destination(self):
        if self.stack.currentIndex() == 1:
            self.primary.setEnabled(False)

    def restore_review_destination(self):
        if self.stack.currentIndex() != 1:
            return False

        if (
            self.signature is not None
            and self.settings_signature() == self.signature
            and bool(self.plan)
        ):
            self.primary.setEnabled(True)
            return True

        self.populate_review()
        return None

    def submit_review_destination(self, directory):
        if self.stack.currentIndex() != 1:
            return False

        if directory.strip() == self.destination.text().strip():
            return self.restore_review_destination()

        self.settings_destination_controls.set_current(directory)
        self.populate_review()
        return None

    def validate_approved_plan(self):
        if (
            self.signature is None
            or self.settings_signature() != self.signature
            or self.review_destination.text().strip() != self.signature[-1]
        ):
            raise PDFError("Review settings changed. Review again.")

        if not self.plan:
            raise PDFError("No approved outputs.")

        checked_sources, checked_destinations = set(), set()

        for source, page, ordinal, record, target, parent_id in self.plan:
            path = source["path"]

            if path not in checked_sources:
                if identity(path) != source["identity"]:
                    raise PDFError("Source changed after review: " + path)
                checked_sources.add(path)

            key = (path, target.parent, parent_id)

            if key not in checked_destinations:
                folder = resolve_pdf_destination(self.signature[-1], path)
                info = folder.stat()

                if folder != target.parent or (
                    info.st_dev, info.st_ino
                ) != parent_id:
                    raise PDFError("Destination changed after review.")

                checked_destinations.add(key)

            if os.path.lexists(target):
                raise PDFError(
                    "Output already exists. Review again: " + str(target)
                )


    def apply_changes(self):
        self.visual_preview.clear()
        progress = None
        published = 0

        try:
            self.validate_approved_plan()

            # Group one PDF page into one extraction invocation.
            groups = defaultdict(list)

            for row in self.plan:
                groups[(row[0]["path"], row[1])].append(row)

            progress = KDialogBatchProgress(
                len(self.plan), ACTION
            )

            for (path, page), rows in groups.items():
                source = rows[0][0]

                if identity(path) != source["identity"]:
                    raise PDFError(
                        "Source changed after review: " + path
                    )

                parent = rows[0][4].parent
                current = parent.stat()

                if (
                    current.st_dev,
                    current.st_ino,
                ) != rows[0][5]:
                    raise PDFError(
                        "Destination directory changed."
                    )

                with pdf_stage_workspace(parent, rows[0][5]) as stage:

                    first_target = rows[0][4]

                    progress.status.start(
                        path, published + 1
                    )
                    progress.stage(
                        source, page, first_target,
                        "Extracting embedded images"
                    )

                    extracted = extract_pdf_page(
                        source, page, stage,
                        self.listing_cache[(path, page)],
                        progress,
                    )

                    for row in rows:
                        source, page, ordinal, image, target, parent_id = row

                        if progress.cancelled():
                            raise PDFError(
                                "Operation cancelled."
                            )

                        candidate = extracted[ordinal][1]

                        progress.status.start(
                            path, published + 1
                        )
                        progress.stage(
                            source, page, target,
                            "Validating extracted image"
                        )

                        if (
                            not candidate.is_file()
                            or candidate.is_symlink()
                            or candidate.stat().st_size == 0
                        ):
                            raise PDFError(
                                "Extracted image missing or empty."
                            )

                        # Fail closed on unrecognized output.
                        result = inspect_pdf_raster(candidate)

                        if result.returncode:
                            raise PDFError(
                                "Extracted image validation failed: "
                                + candidate.name
                            )

                        progress.stage(
                            source, page, target,
                            "Publishing extracted image"
                        )

                        publish_pdf_output(
                            candidate, target, parent_id,
                            source, progress,
                        )

                        published += 1
                        progress.status.finish({
                            "ok": True,
                            "output": str(target),
                        })
                        progress.value(published)

            # Successful completion needs no additional
            # confirmation. Close progress and return to Dolphin.
            progress.close()
            progress = None
            self.accept()

        except (
            PDFError, ProcessError, OSError, subprocess.TimeoutExpired
        ) as exc:
            cancelled = bool(
                progress and progress.status.cancelling
            )

            remaining = max(
                0, len(self.plan) - published
            )

            QMessageBox.warning(
                self,
                f"KIMng - {ACTION}",
                f"{exc}\n\n"
                f"Succeeded: {published}\n"
                f"Failed: {0 if cancelled else 1}\n"
                f"Cancelled: {1 if cancelled else 0}\n"
                f"Not completed: {remaining}\n\n"
                "Previously published outputs remain.\n"
                "Original PDF documents are unchanged.",
            )

        finally:
            if progress:
                progress.close()




def main():
    os.environ.pop("KIM_PSD_CACHE", None)

    app = QApplication(sys.argv)
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)

    missing = [
        command for command in (
            "pdfinfo", "pdfimages", "magick",
        )
        if not shutil.which(command)
    ]

    if missing:
        QMessageBox.critical(
            None,
            f"KIMng - {ACTION}",
            "Missing utilities: "
            + ", ".join(missing)
            + "\nInstall poppler-utils.",
        )
        return 1

    paths = [
        value for value in sys.argv[1:]
        if value != "--"
    ]

    if not paths:
        QMessageBox.warning(
            None,
            f"KIMng - {ACTION}",
            "Select one or more PDF documents.",
        )
        return 1

    try:
        dialog = ExtractDialog(paths)
        return (
            0 if dialog.exec() == QDialog.Accepted
            else 1
        )
    except (PDFError, OSError) as exc:
        QMessageBox.critical(
            None, f"KIMng - {ACTION}", str(exc)
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
