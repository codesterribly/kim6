#!/usr/bin/env python3
"""Standalone, reviewed KDE workflow for creating an icon set."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

import argparse
from dataclasses import dataclass, field as data_field, replace
import os
from pathlib import Path
import re
import sys
import unicodedata

from PySide6.QtCore import QByteArray, QSettings, QThread, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QIcon, QImage
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog,
    QFormLayout, QHBoxLayout, QHeaderView, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

import kim_icon_core as core
from kim_icon_widgets import (
    ActualSizeStrip, Destination, IconCanvas, PlatformControls, SolidColor, combo, dimensions,
    field, heading, representation, rule,
)
from kim_dialog_buttons import style_button
from kim_photo_selection import ImageCanvas, STILL_IMAGE_EXTENSIONS, choose_images, read_thumbnail
from kim_process import ProcessError, inspection_context
from kim_job import create_job_progress_dialog
from kim_image_cache import remember_bounded
from kim_review_ui import restore_review_geometry, restore_splitter, set_exact, save_review_size

TITLE = 'KIMng - Create an icon set'
SMALL_SIZES = (16, 24, 32, 48, 64, 96)
BACKGROUND_OPTIONS = (('Light', 'light'), ('Dark', 'dark'), ('Transparent', 'transparent'))
ALIGNMENT_OPTIONS = (('Center', 'center'), ('Left', 'start'), ('Right', 'end'))
FORMAT_NAMES = {'jpeg': 'JPEG', 'webp': 'WebP', 'psd': 'PSD', 'svg': 'SVG',
                'jp2': 'JPEG 2000', 'jxl': 'JPEG XL'}
OUTPUT_FORMATS = {'png': 'PNG', 'ico': 'ICO', 'icns': 'ICNS', 'svg': 'SVG', 'html': 'HTML', 'manifest': 'JSON'}


def portable_name(path):
    text = unicodedata.normalize('NFKD', path.stem).encode('ascii', 'ignore').decode()
    name = re.sub(r'[^A-Za-z0-9_.-]+', '-', text).strip('.-_')[:64].rstrip('.') or 'icon'
    reserved = re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', name, re.I)
    return ('icon-' + name)[:64] if reserved else name


RASTER_THUMBNAIL_FORMATS = {
    'jpg': 'jpeg', 'jpeg': 'jpeg', 'jpe': 'jpeg', 'jfif': 'jpeg', 'png': 'png',
    'webp': 'webp', 'tif': 'tiff', 'tiff': 'tiff', 'bmp': 'bmp', 'gif': 'gif',
    'heic': 'heic', 'heif': 'heif', 'avif': 'avif', 'psd': 'psd',
    'ppm': 'ppm', 'pnm': 'ppm', 'jp2': 'jp2', 'jxl': 'jxl',
}


def icon_thumbnail(path, size):
    suffix = Path(path).suffix.lower().lstrip('.')
    if suffix == 'svg':
        return core.svg_thumbnail(path, size)
    coder = RASTER_THUMBNAIL_FORMATS.get(suffix)
    if not coder:
        raise ValueError('No protected raster thumbnail decoder is available for this file type')
    return read_thumbnail(path, size, image_format=QByteArray(coder.encode('ascii')))


def choose_source(owner, current):
    paths = choose_images(owner, str(current.parent) if current else '',
                          title='KIMng - Select a source image', multiple=False,
                          extensions=STILL_IMAGE_EXTENSIONS | {'svg'}, accept_label='Select image',
                          thumbnail_reader=icon_thumbnail)
    return Path(paths[0]) if paths else None


def operation_error(exc):
    detail = str(exc)
    if isinstance(exc, PermissionError):
        if 'protected' in detail or 'access time' in detail:
            return ('KIMng could not open the image without changing its timestamps. Check ownership or select another image.',
                    detail)
        return ('KIMng could not access the image or destination. Check permissions and try again.', detail)
    if isinstance(exc, FileNotFoundError):
        return ('The selected image or destination folder is unavailable. Check the path and try again.', detail)
    if isinstance(exc, FileExistsError):
        return ('The destination already exists. Choose a different destination folder.', detail)
    if 'source changed' in detail.casefold() or 'changed during inspection' in detail.casefold():
        return ('The source image changed during inspection. Select it again to refresh the preview.', detail)
    if isinstance(exc, (ValueError, OSError)):
        return (detail.splitlines()[0] if detail else 'KIMng could not read the image or prepare its output.', detail)
    return ('KIMng hit an unexpected error. See the details and try again.', detail)


def reserve_status(label, lines=2):
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    label.setFixedHeight(label.fontMetrics().lineSpacing() * lines)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)


def render_inventory(plan):
    return tuple(dict.fromkeys(render for output in plan.outputs for render in output.renders))


def small_renders(renders):
    candidates = [r for r in renders if max(r.width, r.height) <= 96 and not r.maskable]
    # Prefer standard transparent variants when a size has multiple backgrounds.
    candidates.sort(key=lambda r: (abs(r.width - r.height), r.background != 'transparent'))
    best = [min(candidates, key=lambda r: (abs(max(r.width, r.height) - size), max(r.width, r.height)))
            for size in SMALL_SIZES] if candidates else []
    return tuple(sorted(dict.fromkeys(best), key=lambda r: max(r.width, r.height)))


@dataclass
class PreviewCache:
    """Recent PNGs for one protected source, including inactive target variants."""
    source: core.Source | None = None
    original: bytes = b''
    images: dict = data_field(default_factory=dict)

    def snapshot(self):
        return PreviewCache(self.source, self.original, self.images.copy())

    def key(self, plan, render):
        return core.preview_pixel_key(plan.source, plan.settings, render)

    def remember(self, plan, render, data):
        remember_bounded(
            self.images,
            self.key(plan, render),
            data,
            measure=len,
            maximum_entries=32,
            maximum_bytes=32 * 1024 * 1024,
        )


@dataclass(frozen=True)
class PreviewRequest:
    revision: int
    source: Path
    settings: core.Settings
    destination: Path | None
    publication: str
    primary: core.Render | None
    cache: PreviewCache
    inspected: core.Source | None = None


@dataclass(frozen=True)
class PreviewResult:
    plan: core.Plan
    available: tuple[core.Render, ...]
    primary: core.Render
    small: tuple[core.Render, ...]
    images: dict
    original: bytes
    image_error: str = ''


class PreviewWorker(QThread):
    progress = Signal(int, str)
    partial = Signal(int, object, bytes)
    prepared = Signal(int, object)

    def __init__(self, request, parent):
        super().__init__(parent)
        self.request = request
        self.result = None
        self.error = ''
        self.diagnostic = ''
        self.source_lost = False

    def run(self):
        request = self.request
        cache = request.cache
        try:
            with inspection_context(progress=lambda text: self.progress.emit(request.revision, text),
                                    cancelled=self.isInterruptionRequested):
                plan = core.plan(request.source, request.settings, request.destination,
                                 publication=request.publication, inspected=cache.source or request.inspected)
                if plan.source is not cache.source:
                    cache = PreviewCache(plan.source)
                artwork = core.artwork_preview_render(plan.settings)
                inventory = render_inventory(plan)
                available = tuple(dict.fromkeys((artwork, *inventory)))
                primary = request.primary if request.primary in available else artwork
                small = small_renders(inventory)
                needed = tuple(dict.fromkeys((artwork, primary, *small)))
                images = {r: cache.images[cache.key(plan, r)] for r in available
                          if cache.key(plan, r) in cache.images}
                original = cache.original
                if original and plan.source.vector is not None:
                    original_key = cache.key(plan, None)
                    images.update({r: original for r in available if cache.key(plan, r) == original_key})
                self.prepared.emit(request.revision, PreviewResult(plan, available, primary, small, images.copy(), original))
                image_error = ''

                # Several inventory entries can require the same pixels.
                by_pixels = {}
                for render in needed:
                    if render not in images:
                        by_pixels.setdefault(cache.key(plan, render), []).append(render)
                missing = tuple(renders[0] for renders in by_pixels.values())

                def deliver(render, data):
                    nonlocal original
                    if render is None:
                        original = data
                        self.partial.emit(request.revision, None, data)
                    else:
                        for equivalent in by_pixels[cache.key(plan, render)]:
                            images[equivalent] = data
                            self.partial.emit(request.revision, equivalent, data)

                try:
                    if plan.source.kind == 'svg' and (missing or not original):
                        core.preview_vectors(plan, missing, include_original=not original, received=deliver)
                    else:
                        if not original:
                            deliver(None, core.preview_source(plan))
                        if missing:
                            for render, data in core.preview(plan, missing).items():
                                deliver(render, data)
                except (OSError, ValueError) as exc:
                    self.check_source(plan.source)
                    message, self.diagnostic = operation_error(exc)
                    image_error = f'Preview unavailable. {message}'
                if not self.source_lost and not self.isInterruptionRequested():
                    self.result = PreviewResult(plan, available, primary, small, images, original, image_error)
                elif self.source_lost:
                    self.error = image_error
        except Exception as exc:
            self.check_source(cache.source or request.inspected)
            self.error, self.diagnostic = operation_error(exc)

    def check_source(self, source):
        if source is not None:
            try:
                core.verify_source(source)
            except (OSError, ValueError):
                self.source_lost = True


class ExecutionWorker(QThread):
    progress = Signal(str)

    def __init__(self, plan, approval, parent, *, retained=None):
        super().__init__(parent)
        self.plan = plan
        self.approval = approval
        self.retained = retained
        self.output = None
        self.cancelled = False
        self.error = ''
        self.diagnostic = ''

    def run(self):
        try:
            with inspection_context(progress=self.progress.emit, cancelled=self.isInterruptionRequested):
                self.output = core.execute(
                    self.plan, self.approval,
                    retained=self.retained,
                )
        except (ProcessError, InterruptedError) as exc:
            self.cancelled = self.isInterruptionRequested()
            self.error, self.diagnostic = operation_error(exc)
        except Exception as exc:
            self.error, self.diagnostic = operation_error(exc)


class OutputTable(QTreeWidget):
    """Exact reviewed inventory, organized by target folder."""
    headings = ('Filename', 'Dimensions', 'Format', 'Status')

    def __init__(self):
        super().__init__()
        self.setColumnCount(4)
        self.setHeaderLabels(self.headings)
        self.setAccessibleName('Reviewed output inventory')
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setUniformRowHeights(True)
        self.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch)

        for index, width in enumerate((400, 220, 80, 100)):
            self.setColumnWidth(index, width)

        self.setMinimumHeight(140)
        self.file_items = []

    def set_outputs(self, outputs, status, describe):
        self.clear()
        self.file_items = []
        groups = {}

        labels = {
            'website': 'Website favicons',
            'pwa': 'Progressive web app',
            'apple-touch': 'Apple touch icon',
            'linux': 'Linux / KDE',
            'windows': 'Windows',
            'macos': 'macOS',
            'custom': 'Custom sizes',
        }

        for output in outputs:
            folder = output.path.split('/', 1)[0]

            if folder not in groups:
                group = QTreeWidgetItem([
                    labels.get(folder, folder), '', '', status
                ])
                group.setIcon(0, QIcon.fromTheme('folder'))
                group.setToolTip(0, folder + '/')
                self.addTopLevelItem(group)
                groups[folder] = group

            summary, details = describe(output)

            item = QTreeWidgetItem([
                output.path,
                summary,
                OUTPUT_FORMATS[output.kind],
                status,
            ])

            item.setToolTip(0, output.path)
            item.setToolTip(1, details)

            groups[folder].addChild(item)
            self.file_items.append(item)

        for group in groups.values():
            count = group.childCount()
            group.setText(1, f'{count} file' if count == 1 else f'{count} files')
            group.setExpanded(len(groups) == 1)

        self.setMaximumHeight(360)

    def mark_pending(self):
        for index in range(self.topLevelItemCount()):
            self.topLevelItem(index).setText(3, 'Pending')

        for item in self.file_items:
            item.setText(3, 'Pending')


class ReviewDialog(QDialog):
    BACK = 2

    def __init__(self, owner, result, override, preferences):
        super().__init__(owner)
        self.setWindowTitle(TITLE + ' - Review Changes')
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.preferences = preferences
        self.plan = None
        self.worker = None
        self.progress = None
        self.output = None
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.addWidget(field('Source image'))
        self.source_path = field()
        self.source_path.setWordWrap(True)
        self.source_path.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.source_path.setAccessibleName('Source image path')
        layout.addWidget(self.source_path)
        images = QHBoxLayout()
        self.original = IconCanvas('Reviewed original image')
        self.planned = IconCanvas('Reviewed icon preview at native size where space permits', limit_enlargement=True)
        self.original_dimensions = field()
        self.original_dimensions.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_column(images, 'Original', self.original, self.original_dimensions)
        arrow = field('→')
        images.addWidget(arrow, 0, Qt.AlignmentFlag.AlignCenter)
        self.preview_variants = QComboBox()
        self.preview_variants.setAccessibleName('Reviewed planned preview dimensions and format')
        self.preview_variants.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preview_variants.setMinimumContentsLength(14)
        self.preview_variants.currentIndexChanged.connect(self.select_preview)
        self.original_dimensions.setMinimumHeight(self.preview_variants.sizeHint().height())
        self.image_column(images, 'Prepared artwork', self.planned, self.preview_variants)
        layout.addLayout(images, 3)
        layout.addWidget(rule())

        table_header = QHBoxLayout()
        table_header.addWidget(heading('Output files'))
        table_header.addStretch()
        self.count = field()
        table_header.addWidget(self.count)
        layout.addLayout(table_header)
        self.inventory = OutputTable()
        layout.addWidget(self.inventory)
        self.status = field()
        reserve_status(self.status, lines=1)
        layout.addWidget(self.status)
        layout.addWidget(field('The original image will not be changed.'))
        layout.addWidget(rule())

        self.destination = Destination(show_output=True)
        self.destination.set_current(override)
        self.destination.initial_folder = str(result.plan.source.path.parent)
        self.destination.edited.connect(self.destination_edited)
        self.destination.submitted.connect(self.destination_changed)
        self.destination.validation_failed.connect(self.invalidate)
        layout.addWidget(self.destination)
        button_row = QHBoxLayout()
        self.back_button = QPushButton('Back')
        self.apply_button = QPushButton('Apply')
        self.cancel_button = QPushButton('Cancel')
        self.back_button.setAutoDefault(False)
        self.cancel_button.setAutoDefault(False)
        self.apply_button.setDefault(True)
        style_button(self.back_button, 'back', workflow_colors=True)
        style_button(self.apply_button, 'apply', workflow_colors=True)
        style_button(self.cancel_button, 'cancel', workflow_colors=True)
        self.back_button.clicked.connect(lambda: self.done(self.BACK))
        self.apply_button.clicked.connect(self.apply)
        self.cancel_button.clicked.connect(self.reject)
        button_row.addWidget(self.back_button)
        button_row.addStretch()
        button_row.addWidget(self.apply_button)
        button_row.addWidget(self.cancel_button)
        layout.addLayout(button_row)
        self.show_result(result)
        restore_review_geometry(self, preferences, (1000, 700))
        self.apply_button.setFocus()

    def image_column(self, row, title, canvas, caption):
        layout = QVBoxLayout()
        layout.addWidget(heading(title), 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(canvas, 1)
        layout.addWidget(caption, 0, Qt.AlignmentFlag.AlignHCenter)
        row.addLayout(layout, 1)

    def show_result(self, result):
        self.plan = plan = result.plan
        self.preview_images = result.images
        source = plan.source
        self.source_path.setText(str(source.path))
        self.source_path.setToolTip(str(source.path))
        self.original.set_image(result.original, 'Original preview unavailable')
        self.original.setToolTip('Original shown scaled to fit')
        self.original_dimensions.setText(
            f'{dimensions(source.width, source.height)} {FORMAT_NAMES.get(source.kind, source.kind.upper())}')
        self.planned.background = self.parent().preview_background.currentData()
        selected = self.preview_variants.currentData()
        self.preview_variants.blockSignals(True)
        self.preview_variants.clear()
        artwork = core.artwork_preview_render(plan.settings)
        choices = {(r, OUTPUT_FORMATS[out.kind]) for out in plan.outputs for r in out.renders if r in result.images}
        if artwork in result.images:
            choices.add((artwork, 'Preview'))
        for render, fmt in sorted(choices, key=lambda choice: (
                choice != (artwork, 'Preview'),
                choice[0].maskable, max(choice[0].width, choice[0].height), choice[0].width,
                choice[0].background, choice[1])):
            label = ('Prepared artwork' if fmt == 'Preview'
                     else f'{dimensions(render.width, render.height)} {fmt}')
            if render.maskable:
                label += ' · Maskable'
            elif render.background != plan.settings.background:
                label += f' · {render.background.upper()}'
            self.preview_variants.addItem(label, (render, fmt))
        candidates = (selected, (artwork, 'Preview'), (result.primary, 'PNG'), *(
            (result.primary, OUTPUT_FORMATS[out.kind]) for out in plan.outputs if result.primary in out.renders))
        for choice in candidates:
            index = next((i for i in range(self.preview_variants.count())
                          if self.preview_variants.itemData(i) == choice), None)
            if index is not None:
                self.preview_variants.setCurrentIndex(index)
                break
        self.preview_variants.blockSignals(False)
        self.preview_variants.setEnabled(self.preview_variants.count() > 0)
        self.select_preview()
        self.count.setText(f'{len(plan.outputs)} files')
        status = (
            'Blocked' if plan.blocked
            else 'Pending' if result.image_error
            else 'Ready'
        )
        self.inventory.set_outputs(plan.outputs, status, self.describe)
        if plan.blocked:
            self.set_status('Blocked: ' + '\n'.join(plan.blocked + plan.warnings))
        else:
            self.set_status('\n'.join((*plan.warnings, result.image_error)).strip())
        self.destination.update_plan(plan)
        self.apply_button.setEnabled(not plan.blocked and not result.image_error and result.primary in result.images)

    def select_preview(self):
        selected = self.preview_variants.currentData()
        self.planned.set_image(self.preview_images.get(selected[0]) if selected else None, 'Planned preview unavailable')

    @staticmethod
    def describe(output):
        if output.kind == 'icns':
            details = ', '.join(representation(tag, r.width)
                                for tag, r in zip(output.representations, output.renders, strict=True))
            sizes = [r.width for r in output.renders]
            return f'{min(sizes)}–{max(sizes)} px · Retina @2x', details
        renders = output.renders
        if len(renders) > 1:
            details = ', '.join(dimensions(r.width, r.height) for r in renders)
            if all(r.width == r.height for r in renders):
                sizes = ', '.join(str(r.width) for r in renders)
                return f'{sizes} px', details
            return details, details
        if renders:
            value = dimensions(renders[0].width, renders[0].height)
            return value, value
        if output.kind == 'svg':
            return 'Scalable', 'Scalable vector artwork'
        return '', ''

    def set_status(self, message):
        self.status.setText(message)
        self.status.setToolTip(message)

    def invalidate(self, message, *, source_lost=False):
        self.plan = None
        self.apply_button.setEnabled(False)
        self.destination.update_plan(None)
        self.preview_variants.setEnabled(False)
        if source_lost:
            self.original.set_image(message='Original preview unavailable')
            self.planned.set_image(message='Planned preview unavailable')
        self.inventory.mark_pending()
        self.set_status(message)

    def destination_edited(self):
        self.parent().destination_edited()
        self.invalidate('Updating the reviewed destination…')

    def destination_changed(self, directory):
        self.destination.set_current(directory)
        self.parent().destination.set_current(directory)
        self.parent().changed()

    @Slot()
    def apply(self):
        if self.worker is not None or self.plan is None or not self.apply_button.isEnabled():
            return
        plan = self.plan
        self.apply_button.setEnabled(False)
        try:
            core.verify_source(plan.source)
        except (OSError, ValueError) as exc:
            self.source_unavailable(exc)
            return
        try:
            approval = core.approve(plan)
        except (OSError, ValueError) as exc:
            self.set_status(str(exc))
            return
        try:
            retained = core.retain_reviewed_renders(
                plan, self.preview_images,
            )
        except (OSError, ValueError) as exc:
            self.set_status(str(exc))
            return

        self.worker = worker = ExecutionWorker(
            plan, approval, self, retained=retained,
        )
        self.back_button.setEnabled(False)
        self.destination.setEnabled(False)
        self.progress = progress = create_job_progress_dialog('Creating icon set…', 'Cancel', 0, 0, self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        style_button(progress.cancel_button, 'cancel', workflow_colors=True)
        progress.canceled.connect(self.cancel_execution)
        progress.setWindowTitle('KIMng - Creating icon set')
        self.completed_render_count = 0
        progress.bar.setRange(
            0,
            len(render_inventory(plan)) + len(plan.outputs) + 1
        )
        progress.setValue(0)
        worker.progress.connect(self.execution_progress)
        worker.finished.connect(self.execution_finished)
        worker.start()
        progress.show()

    @Slot(str)
    def execution_progress(self, message):
        if self.progress is None or self.worker is None:
            return

        plan = self.worker.plan
        total = len(plan.outputs)
        renders = render_inventory(plan)
        render_total = len(renders)

        prefix = 'Icon files completed: '

        if message.startswith(prefix):
            count = int(message[len(prefix):])

            self.progress.setValue(
                render_total + count
            )

            self.progress.setStatusText(
                f'{count} of {total} files created'
            )

        elif message.startswith('Generating '):
            filename = message[len('Generating '):]
            self.progress.setValue(
                max(self.progress.bar.value(), render_total)
            )
            self.progress.setStatusText(
                'Creating ' + Path(filename).name + '…'
            )

        elif message == 'Publishing verified icons':
            self.progress.setStatusText('Saving icon set…')

        elif message.startswith('Checking ') and 'rendered SVG' in message:
            self.completed_render_count += 1

            self.progress.setValue(
                min(self.completed_render_count, render_total)
            )

            size = message.split()[1].replace('x', ' × ')

            self.progress.setStatusText(
                f'Preparing {size} icon…'
            )

        elif message.startswith('Rendering '):
            size = message.split()[1].replace('x', ' × ')

            self.progress.setStatusText(
                f'Creating {size} icon…'
            )

        else:
            self.progress.setStatusText('Preparing icons…')

    def source_unavailable(self, error):
        owner = self.parent()
        owner.current = None
        owner.preview_failure(*operation_error(error), source_lost=True)

    @Slot()
    def cancel_execution(self):
        if self.worker is not None:
            self.worker.requestInterruption()
            self.progress.setLabelText('Stopping icon generation…')
            self.progress.cancel_button.setEnabled(False)

    @Slot()
    def execution_finished(self):
        worker = self.worker
        self.worker = None
        if worker.output is not None:
            self.progress.setValue(self.progress.bar.maximum())
        self.progress.complete()
        self.progress.deleteLater()
        self.progress = None
        self.back_button.setEnabled(True)
        self.destination.setEnabled(True)
        self.output = worker.output
        if self.output is None:
            try:
                core.verify_source(worker.plan.source)
            except (OSError, ValueError) as exc:
                self.source_unavailable(exc)
                worker.deleteLater()
                return
        if self.output is not None:
            self.accept()
        elif worker.cancelled:
            self.set_status('Icon generation was cancelled. No icon set was published.')
            self.apply_button.setEnabled(self.plan is not None and not self.plan.blocked)
        else:
            self.set_status('Icon generation failed: ' + worker.error)
            self.status.setToolTip(worker.diagnostic)
        worker.deleteLater()

    def done(self, result):
        if self.worker is not None:
            self.cancel_execution()
            return
        save_review_size(self, self.preferences)
        super().done(result)


class IconDialog(QDialog):
    published = Signal(object)

    def __init__(self, source=None, parent=None, *, preferences=None, review_preferences=None, inspected=None, sources=()):
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.preferences = preferences if preferences is not None else QSettings('KIMng', 'IconGenerator')
        self.review_preferences = review_preferences if review_preferences is not None else QSettings('KIMng', 'IconGeneratorReview')
        self.source = None
        self.inspected = None
        self.revision = 0
        self.active = None
        self.current = None
        self.cache = PreviewCache()
        self.source_caches = {}
        self.prefetch_attempted = {}
        self.prefetch_timer = QTimer(
            self, singleShot=True, interval=150)
        self.prefetch_timer.timeout.connect(self.prefetch_next)
        self.primary = None
        self.pending = None
        self.last_settings = None
        self.shown_original = b''
        self.strip_tiles = {}
        self.review_dialog = None
        self.completion = None
        self.closing = False
        self.queued = False
        self.timer = QTimer(self, singleShot=True, interval=300)
        self.timer.timeout.connect(self.start_preview)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        left = self.make_left()
        self.splitter.addWidget(left)
        self.splitter.addWidget(self.make_right())
        self.splitter.setStretchFactor(0, 45)
        self.splitter.setStretchFactor(1, 55)
        layout.addWidget(self.splitter, 1)
        self.strip_rule = rule()
        left.layout().addWidget(self.strip_rule)

        self.strip_title = heading('Actual-size previews')
        left.layout().addWidget(self.strip_title)
        self.strip_box = QWidget()
        self.strip = QHBoxLayout(self.strip_box)
        self.strip.setContentsMargins(0, 0, 0, 0)
        self.strip.setSpacing(12)
        self.strip_scroll = ActualSizeStrip(self.strip_box, max_edge=max(SMALL_SIZES))
        left.layout().addWidget(self.strip_scroll)
        self.clear_strip()
        self.status = field()
        reserve_status(self.status, lines=2)
        layout.addWidget(self.status)
        layout.addWidget(rule())

        layout.addWidget(self.output_settings)
        self.destination = Destination()
        self.destination.edited.connect(self.destination_edited)
        self.destination.submitted.connect(self.destination_submitted)
        self.destination.validation_failed.connect(self.preview_failure)
        layout.addWidget(self.destination)
        button_row = QHBoxLayout()
        self.review_button = QPushButton('Review Changes')
        self.cancel_button = QPushButton('Cancel')
        self.cancel_button.setAutoDefault(False)
        self.review_button.setDefault(True)
        style_button(self.review_button, 'review', workflow_colors=True)
        style_button(self.cancel_button, 'cancel', workflow_colors=True)
        self.review_button.clicked.connect(self.show_review)
        self.cancel_button.clicked.connect(self.close_action)
        button_row.addStretch()
        button_row.addWidget(self.review_button)
        button_row.addWidget(self.cancel_button)
        layout.addLayout(button_row)
        self.review_button.setEnabled(False)
        restore_review_geometry(self, self.preferences, (1000, 760))
        restore_splitter(self.splitter, self.preferences, 'splitter', [45, 55])
        self.source_list.blockSignals(True)
        try:
            for candidate in sources:
                self.add_source_candidate(candidate)
        finally:
            self.source_list.blockSignals(False)
        if source is None and sources:
            source = sources[0]

        if source is not None:
            self.set_source(source)
            self.inspected = inspected
        else:
            self.original_canvas.message = 'Choose a source image to begin'
            self.canvas.message = 'A planned icon will appear here'
        self.source_button.setFocus()

    def make_left(self):
        pane = QWidget()
        pane.setMinimumWidth(255)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 7, 0)
        layout.addWidget(heading('Source image'))
        instruction = field('Select the image to use for your icon set.')
        instruction.setWordWrap(True)
        layout.addWidget(instruction)

        self.original_canvas = ImageCanvas()
        self.original_canvas.hide()
        self.source_name = QLineEdit()
        self.source_name.setReadOnly(True)
        self.source_info = field()

        self.source_list = QListWidget()
        self.source_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.source_list.setAccessibleName('Source images')
        self.source_list.setMaximumHeight(86)
        self.source_list.currentItemChanged.connect(self.source_selected)
        layout.addWidget(self.source_list)
        source_actions = QHBoxLayout()
        source_actions.addWidget(self.source_info, 1)
        self.source_button = QPushButton('Select source image…')
        self.source_button.setIcon(QIcon.fromTheme('document-open'))
        self.source_button.clicked.connect(self.select_source)
        source_actions.addWidget(self.source_button)
        layout.addLayout(source_actions)
        layout.addWidget(rule())

        layout.addWidget(heading('Icon preview'))
        self.canvas = IconCanvas('Prepared artwork', limit_enlargement=True)
        self.canvas.setMinimumHeight(200)
        self.canvas.setToolTip('Scaled to fit this preview. Compare actual icon sizes below.')
        layout.addWidget(self.canvas, 1)
        row = QHBoxLayout()
        self.preview_variants = QComboBox()
        self.preview_variants.setAccessibleName('Planned preview variant')
        self.preview_variants.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preview_variants.setMinimumContentsLength(12)
        self.preview_variants.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.preview_variants.currentIndexChanged.connect(self.select_variant)
        row.addWidget(self.preview_variants, 1)
        self.preview_background = combo(BACKGROUND_OPTIONS)
        self.preview_background.setAccessibleName('Preview background')
        self.preview_background.setCurrentIndex(2)
        self.preview_background.currentIndexChanged.connect(self.update_display)
        row.addWidget(self.preview_background)
        layout.addLayout(row)
        self.mask_controls = QWidget()
        mask = QHBoxLayout(self.mask_controls)
        mask.setContentsMargins(0, 0, 0, 0)
        self.mask_shape = combo((('Full square', 'square'), ('Circular mask', 'circle'), ('Rounded square', 'rounded')))
        self.mask_shape.setAccessibleName('Maskable icon simulation')
        self.mask_shape.currentIndexChanged.connect(self.update_display)
        self.safe_area = QCheckBox('Safe-area guide')
        self.safe_area.setToolTip('Show a centered circle with a radius of 40% of the icon width.')
        self.safe_area.toggled.connect(self.update_display)
        mask.addWidget(self.mask_shape, 1)
        mask.addWidget(self.safe_area)
        mask_policy = self.mask_controls.sizePolicy()
        mask_policy.setRetainSizeWhenHidden(False)
        self.mask_controls.setSizePolicy(mask_policy)
        layout.addWidget(self.mask_controls)
        self.mask_controls.hide()
        return pane

    def make_right(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(295)
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(7, 0, 4, 0)
        layout.setSpacing(4)
        layout.addWidget(heading('Image preparation'))
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(4)
        layout.addLayout(form)
        self.fit = combo((('Fit', 'fit'), ('Fill', 'fill'), ('Stretch', 'stretch')))
        self.fit.setToolTip('Fit preserves the full image. Fill crops artwork to fill the canvas. Stretch can distort it.')
        self.align_x = combo(ALIGNMENT_OPTIONS)
        self.align_y = combo((('Center', 'center'), ('Top', 'start'), ('Bottom', 'end')))
        self.align_x.setAccessibleName('Horizontal alignment')
        self.align_y.setAccessibleName('Vertical alignment')
        align = QHBoxLayout()
        for label, control in (
            ('Horizontal', self.align_x),
            ('Vertical', self.align_y),
        ):
            axis = QVBoxLayout()
            axis.setSpacing(2)
            caption = field(label)
            caption.setBuddy(control)
            axis.addWidget(caption)
            axis.addWidget(control)
            align.addLayout(axis, 1)
        self.padding = QSpinBox()
        self.padding.setRange(0, 45)
        self.padding.setSuffix(' %')
        self.padding.setToolTip('Add space around the artwork on every side.')
        self.background = combo((('Transparent', False), ('Solid color', True)))
        self.solid = SolidColor()
        self.solid.setAccessibleName('Solid output background')
        backdrop = QHBoxLayout()
        backdrop.addWidget(self.background, 1)
        backdrop.addWidget(self.solid)
        self.solid.hide()
        self.filter = combo((('Automatic', 'automatic'), ('Lanczos', 'lanczos'), ('Bicubic', 'bicubic'),
                             ('Nearest neighbor', 'nearest')))
        self.filter.setToolTip('Nearest neighbor preserves hard edges in pixel art. SVG artwork is rendered directly.')
        self.enlarge = QCheckBox('Allow enlargement')
        self.enlarge.setChecked(True)
        self.ico = combo((
            ('Recommended', 'standard'),
            ('Smaller file', 'compact'),
            ('Older Windows compatibility', 'legacy'),
        ))
        self.ico.setToolTip(
            'Recommended supports modern Windows and browsers. '
            'Smaller file uses PNG icon representations. '
            'Older Windows compatibility uses bitmap representations.'
        )
        def adjacent(first, caption, control):
            row = QHBoxLayout()
            row.addWidget(first, 1)
            label = field(caption)
            label.setBuddy(control)
            row.addWidget(label)
            row.addWidget(control)
            return row

        form.addRow('Fitting', adjacent(self.fit, 'Padding', self.padding))
        form.addRow('Alignment', align)
        form.addRow('Background', backdrop)
        self.resampling_row = QWidget()
        row = QHBoxLayout(self.resampling_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.filter, 1)
        row.addWidget(self.enlarge)
        form.addRow('Resampling', self.resampling_row)

        self.vector_note = field('SVG artwork is rendered directly at each size.')
        self.vector_note.setWordWrap(True)
        self.vector_note.hide()
        layout.addWidget(self.vector_note)
        self.preparation = form
        for control in (self.fit, self.align_x, self.align_y, self.background, self.filter, self.ico):
            control.currentIndexChanged.connect(self.changed)
        self.padding.valueChanged.connect(self.changed)
        self.enlarge.toggled.connect(self.changed)
        self.solid.changed.connect(self.changed)
        layout.addWidget(rule())

        layout.addWidget(heading('Icon targets'))
        self.platforms = PlatformControls()
        self.platforms.changed.connect(self.changed)
        self.platforms.opened.connect(
            lambda panel: QTimer.singleShot(0, self, lambda: scroll.ensureWidgetVisible(panel, 4, 8)))
        layout.addWidget(self.platforms)
        layout.addWidget(rule())


        self.ico_options = QWidget()
        ico_layout = QFormLayout(self.ico_options)
        ico_layout.setContentsMargins(0, 0, 0, 0)
        ico_layout.addRow('Icon compatibility', self.ico)
        layout.addWidget(self.ico_options)

        for toggle in self.platforms.toggles.values():
            toggle.toggled.connect(self.refresh_visibility)

        self.output_settings = QWidget()
        output = QFormLayout(self.output_settings)
        output.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.name = QLineEdit()
        self.name.setToolTip('Use a portable filename stem with letters, numbers, dots, underscores or hyphens.')
        self.name.setMaxLength(180)
        self.name.textChanged.connect(self.changed)
        output.addRow('Icon set name', self.name)
        self.folder_button = QRadioButton('Folder')
        self.zip_button = QRadioButton('ZIP archive')
        self.folder_button.setChecked(True)
        self.publication_group = QButtonGroup(self)
        self.publication_group.addButton(self.folder_button)
        self.publication_group.addButton(self.zip_button)
        publication = QHBoxLayout()
        publication.addWidget(self.folder_button)
        publication.addWidget(self.zip_button)
        publication.addStretch()
        output.addRow('Save as', publication)
        self.folder_button.toggled.connect(self.changed)
        layout.addStretch()
        scroll.setWidget(pane)
        return scroll

    def remember_source_cache(self, path, cache):
        """Retain a small number of identity-qualified source caches."""
        if cache.source is None:
            return

        remember_bounded(
            self.source_caches,
            Path(path).absolute(),
            cache,
            measure=lambda value: (
                len(value.original)
                + sum(map(len, value.images.values()))
            ),
            maximum_entries=3,
            maximum_bytes=96 * 1024 * 1024,
        )

    def prefetch_settings(self, source):
        """Use current preparation settings, with candidate-local naming."""
        return replace(
            self.settings(),
            icon_name=portable_name(source),
        )

    def prefetch_next(self):
        """Prepare another candidate only when the foreground is idle."""
        if (
            self.closing
            or self.active is not None
            or self.current is None
            or self.review_dialog is not None
            or self.timer.isActive()
        ):
            return

        # Bound automatic work to three additional source candidates.
        candidates = []

        for index in range(self.source_list.count()):
            item = self.source_list.item(index)
            path = Path(item.data(Qt.ItemDataRole.UserRole))

            if path != self.source:
                candidates.append(path)

        for path in candidates[:3]:
            settings = self.prefetch_settings(path)

            if self.prefetch_attempted.get(path) == settings:
                continue

            self.prefetch_attempted[path] = settings
            cache = self.source_caches.get(path, PreviewCache())

            # Planning is read-only. No prefetch operation publishes files.
            target = path.parent / (portable_name(path) + '_icons')

            if target.exists():
                # Existing output is irrelevant to preview preloading.
                # Use a different planning-only destination.
                target = path.parent / (
                    '.' + path.stem + '-kimng-preview-plan'
                )

            request = PreviewRequest(
                self.revision,
                path,
                settings,
                target,
                'folder',
                None,
                cache.snapshot(),
                cache.source,
            )

            self.active = worker = PreviewWorker(request, self)
            worker.prefetch = True
            worker.finished.connect(self.preview_finished)
            worker.start()
            return

    def add_source_candidate(self, path):
        path = Path(path).absolute()
        for index in range(self.source_list.count()):
            item = self.source_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == str(path):
                return item

        item = QListWidgetItem(path.name)
        item.setData(Qt.ItemDataRole.UserRole, str(path))
        item.setToolTip(str(path))
        self.source_list.addItem(item)

        row_height = max(
            self.source_list.sizeHintForRow(0),
            self.source_list.fontMetrics().height() + 6,
        )

        self.source_list.setFixedHeight(
            row_height * min(4, self.source_list.count()) + 6
        )
        return item

    def source_selected(self, item, previous):
        if item is not None:
            path = Path(item.data(Qt.ItemDataRole.UserRole))
            if path != self.source:
                self.set_source(path)

    def select_source(self):
        path = choose_source(self, self.source)
        if path is not None:
            self.set_source(path)

    def set_source(self, path):
        previous = self.source
        if previous is not None and self.cache.source is not None:
            self.remember_source_cache(previous, self.cache)

        self.source = Path(path).absolute()
        self.source_list.blockSignals(True)
        try:
            item = self.add_source_candidate(self.source)
            self.source_list.setCurrentItem(item)
        finally:
            self.source_list.blockSignals(False)
        self.inspected = None
        self.primary = None
        self.cache = self.source_caches.pop(
            self.source, PreviewCache())

        if self.cache.source is not None:
            try:
                core.verify_source(self.cache.source)
            except (OSError, ValueError):
                self.cache = PreviewCache()
                self.prefetch_attempted.pop(self.source, None)
        set_exact(self.source_name, self.source.name)
        self.source_name.setToolTip(str(self.source))
        self.reset_artwork('Inspecting the source image…')
        self.source_button.setText('Change source image…')
        self.destination.initial_folder = str(self.source.parent)
        self.name.setText(portable_name(self.source))
        self.changed()

    def settings(self):
        return core.Settings(**self.platforms.values(), icon_name=self.name.text(),
                             fit=self.fit.currentData(), align_x=self.align_x.currentData(),
                             align_y=self.align_y.currentData(), padding=self.padding.value(),
                             background=self.solid.value if self.background.currentData() else 'transparent',
                             filter=self.filter.currentData(), allow_enlarge=self.enlarge.isChecked(),
                             ico_mode=self.ico.currentData())

    def refresh_visibility(self):
        settings = self.settings()
        self.solid.setVisible(self.background.currentData())
        ico = bool({'website', 'windows'}.intersection(settings.platforms) or settings.custom_ico)
        expanded = any(
            self.platforms.toggles[key].isChecked()
            for key in ('website', 'windows', 'custom')
        )
        self.ico_options.setVisible(ico and expanded)
        kind = self.cache.source.kind if self.cache.source is not None else None
        vector = kind == 'svg'
        self.preparation.setRowVisible(self.resampling_row, not vector)
        self.vector_note.hide()
        reason = (core.svg_export_reason(self.cache.source, settings)
                  if self.cache.source is not None else 'Select and inspect an image to check SVG export.')
        self.platforms.set_svg_options(not reason, reason)

    def destination_edited(self):
        self.timer.stop()
        self.prefetch_timer.stop()
        self.revision += 1
        self.current = self.pending = None
        self.queued = False
        self.review_button.setEnabled(False)
        self.destination.update_plan(None)
        if self.active is not None:
            self.active.requestInterruption()

    def destination_submitted(self, directory):
        self.destination.set_current(directory)
        self.changed()

    @Slot()
    def changed(self):
        if self.closing:
            return
        self.prefetch_timer.stop()
        if self.cancel_button.text() == 'Done':
            self.cancel_button.setText('Cancel')
            style_button(
                self.cancel_button, 'cancel', workflow_colors=True)
        self.refresh_visibility()
        self.revision += 1
        self.current = self.pending = None
        self.review_button.setEnabled(False)
        publication = 'folder' if self.folder_button.isChecked() else 'zip'
        self.update_proposed_location(publication)
        if self.review_dialog is not None:
            self.review_dialog.invalidate('Updating the reviewed destination…')
        self.status.setText('Updating preview…' if self.source else 'Choose one source image to start.')
        self.status.setToolTip('')
        self.preview_variants.setEnabled(False)
        if self.canvas.image.isNull():
            self.canvas.set_image(message='Updating preview…' if self.source else 'Choose a source image')
        self.queued = False
        if self.active is not None:
            self.active.requestInterruption()
        if self.source:
            settings = self.settings()
            plan_only = self.last_settings is not None and settings == replace(
                self.last_settings, icon_name=settings.icon_name, ico_mode=settings.ico_mode,
                html=settings.html, manifest=settings.manifest, website_svg=settings.website_svg,
                linux_svg=settings.linux_svg)
            self.timer.start(0 if self.cache.source is None or plan_only else 300)

    def variant_index(self, render):
        return next((index for index in range(self.preview_variants.count())
                     if self.preview_variants.itemData(index) == render), -1)

    def select_variant(self):
        chosen = self.preview_variants.currentData()
        if chosen is None or chosen == self.primary:
            return
        self.primary = chosen
        if self.current is not None and chosen in self.current.images:
            result = self.current
            self.current = PreviewResult(result.plan, result.available, chosen, result.small,
                                         result.images, result.original, result.image_error)
            self.update_display()
            return
        self.changed()
        if self.source is not None:
            self.timer.start(300)

    def close_action(self):
        if self.cancel_button.text() == 'Done':
            self.accept()
        else:
            self.reject()

    def proposed_destination(self, publication):
        if self.source is None:
            return None

        name = self.name.text()

        if (
            not name
            or name != name.strip()
            or not re.fullmatch(
                r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', name
            )
            or name.endswith('.')
            or re.fullmatch(
                r'(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\\..*)?',
                name, re.I
            )
        ):
            return None

        override = self.destination.entry.text()
        parent = Path(override) if override else self.source.parent

        if not parent.is_absolute():
            return None

        suffix = '.zip' if publication == 'zip' else ''
        return parent / (name + '_icons' + suffix)

    def update_proposed_location(self, publication):
        target = self.proposed_destination(publication)
        self.destination.update_plan(None, publication)

        if target is not None:
            self.destination.planned.setText(str(target))
            self.destination.planned.setToolTip(str(target))

    def start_preview(self):
        if self.closing or self.source is None:
            return
        if self.active is not None:
            self.queued = True
            self.active.requestInterruption()
            return
        publication = 'folder' if self.folder_button.isChecked() else 'zip'
        target = self.proposed_destination(publication)

        if target is None:
            self.preview_failure(
                'Enter a valid icon set name and destination folder.')
            return

        self.last_settings = self.settings()
        request = PreviewRequest(self.revision, self.source, self.last_settings, target, publication,
                                 self.primary, self.cache.snapshot(), self.inspected)
        self.active = worker = PreviewWorker(request, self)
        worker.finished.connect(self.preview_finished)
        worker.progress.connect(self.preview_progress)
        worker.partial.connect(self.preview_partial)
        worker.prepared.connect(self.preview_prepared)
        worker.start()

    @Slot(int, str)
    def preview_progress(self, revision, _text):
        if not self.closing and revision == self.revision and self.pending is None:
            self.status.setText('Checking source and output…')

    @Slot(int, object)
    def preview_prepared(self, revision, result):
        if self.closing or revision != self.revision:
            return
        source = result.plan.source
        if self.cache.source is not source:
            if self.cache.source is not None:
                self.reset_artwork('Inspecting the source image…')
            self.cache = PreviewCache(source)
        self.pending = result
        self.inspected = None
        if not result.original or result.primary not in result.images:
            message = 'Rendering preview…' if self.canvas.image.isNull() else 'Updating preview…'
        elif any(render not in result.images for render in result.small):
            message = 'Updating additional previews…'
        else:
            message = 'Checking output plan…'
        self.status.setText(message)
        self.source_info.setText(dimensions(source.width, source.height) + ' · ' + FORMAT_NAMES.get(source.kind, source.kind.upper()))
        self.refresh_visibility()
        if result.original:
            self.display_original(result.original)
        if result.primary in result.images:
            self.canvas.set_image(result.images[result.primary])
        self.populate_strip()

    def display_original(self, data):
        if data != self.shown_original:
            self.shown_original = data
            self.original_canvas.image = QImage.fromData(data, 'PNG') if data else QImage()
            self.original_canvas.update()
        self.original_canvas.message = 'Original preview unavailable'

    @Slot(int, object, bytes)
    def preview_partial(self, revision, render, data):
        if self.closing or revision != self.revision or self.pending is None:
            return
        if render is None:
            self.cache.original = data
            self.display_original(data)
        else:
            self.cache.remember(self.pending.plan, render, data)
            self.pending.images[render] = data
            if render == self.pending.primary:
                self.canvas.set_image(data)
                self.canvas.setToolTip(f'Planned {dimensions(render.width, render.height)} preview')
            if render in self.strip_tiles:
                self.strip_tiles[render].set_image(data)

    @Slot()
    def preview_finished(self):
        worker = self.active
        self.active = None
        if self.closing:
            worker.deleteLater()
            self.finish_close()
            return
        if getattr(worker, 'prefetch', False):
            path = worker.request.source

            if (
                worker.result is not None
                and not worker.source_lost
                and not worker.result.image_error
                and not worker.isInterruptionRequested()
            ):
                result = worker.result
                cache = worker.request.cache

                if cache.source is not result.plan.source:
                    cache = PreviewCache(result.plan.source)

                cache.original = result.original

                for render, data in result.images.items():
                    cache.remember(result.plan, render, data)

                if path == self.source:
                    self.cache = cache
                else:
                    self.remember_source_cache(path, cache)
            elif worker.isInterruptionRequested():
                self.prefetch_attempted.pop(path, None)

            worker.deleteLater()

            if self.queued:
                self.queued = False
                self.start_preview()
            elif not self.timer.isActive():
                self.prefetch_timer.start()

            return

        if worker.request.revision == self.revision:
            if worker.result is not None:
                self.show_preview(worker.result)
                self.status.setToolTip(worker.diagnostic or self.status.text())
            else:
                self.preview_failure(worker.error or 'Preview stopped.', worker.diagnostic, source_lost=worker.source_lost)
        worker.deleteLater()
        if self.queued:
            self.queued = False
            self.start_preview()
        elif self.current is not None:
            self.prefetch_timer.start()

    def reset_artwork(self, message):
        self.display_original(b'')
        self.original_canvas.message = message
        self.original_canvas.update()
        self.source_info.clear()
        self.canvas.set_image(message='Preview unavailable')
        self.clear_strip()

    def preview_failure(self, message, diagnostic='', *, source_lost=False):
        self.pending = None
        self.status.setText(message)
        self.status.setToolTip(diagnostic or message)
        if source_lost or self.cache.source is None:
            self.cache = PreviewCache()
            self.reset_artwork('Original preview unavailable')
        else:
            self.canvas.set_image(message='Preview unavailable')
        self.review_button.setEnabled(False)
        if self.review_dialog is not None:
            self.review_dialog.invalidate(message, source_lost=source_lost)

    def show_preview(self, result):
        if self.cache.source is not result.plan.source:
            self.cache = PreviewCache(result.plan.source)

        self.cache.original = result.original

        for render, data in result.images.items():
            self.cache.remember(result.plan, render, data)

        self.current = result
        self.pending = None
        self.primary = result.primary
        self.preview_variants.blockSignals(True)
        self.preview_variants.clear()
        artwork = core.artwork_preview_render(result.plan.settings)
        for render in sorted(result.available, key=lambda r: (
                r != artwork, r.maskable, max(r.width, r.height),
                r.width, r.background)):
            label = ('Prepared artwork' if render == artwork
                     else dimensions(render.width, render.height))
            if render.maskable:
                label += ' · Maskable'
            elif render.background != result.plan.settings.background:
                label += ' · ' + render.background.upper()
            self.preview_variants.addItem(label, render)
        self.preview_variants.setCurrentIndex(self.variant_index(result.primary))
        self.preview_variants.blockSignals(False)
        self.preview_variants.setEnabled(True)
        if result.original:
            self.display_original(result.original)
        self.destination.update_plan(result.plan)
        if result.plan.blocked:
            message = 'Blocked: ' + '\n'.join(result.plan.blocked)
        else:
            message = result.image_error or '\n'.join(result.plan.warnings)
        self.status.setText(message)
        self.status.setToolTip(message)
        self.review_button.setEnabled(not result.image_error and result.primary in result.images)
        self.refresh_visibility()
        self.update_display()
        self.populate_strip()
        if self.review_dialog is not None:
            self.review_dialog.show_result(result)

    @Slot()
    def update_display(self):
        current = self.current
        background = self.preview_background.currentData()
        self.canvas.background = background
        displayed = current or self.pending
        maskable = displayed is not None and displayed.primary.maskable
        self.mask_controls.setVisible(maskable)
        self.canvas.mask = self.mask_shape.currentData() if maskable else 'square'
        self.canvas.guide = maskable and self.safe_area.isChecked()
        if current is not None and current.primary in current.images:
            self.canvas.set_image(current.images[current.primary])
        else:
            self.canvas.update()
        for canvas in self.strip_box.findChildren(IconCanvas):
            canvas.background = background
            canvas.update()

    def clear_strip(self):
        while self.strip.count():
            item = self.strip.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        self.strip_tiles.clear()
        if self.source is None:
            self.strip_scroll.hide()
            self.strip_rule.hide()
            self.strip_title.hide()

    def populate_strip(self):
        result = self.current or self.pending
        if result is None:
            return
        variants = result.small
        shapes = lambda renders: tuple((r.width, r.height) for r in renders)
        if shapes(variants) == shapes(self.strip_tiles):
            self.strip_tiles = dict(zip(variants, self.strip_tiles.values(), strict=True))
        else:
            previous = {shape: canvas for shape, canvas in zip(shapes(self.strip_tiles), self.strip_tiles.values())}
            self.clear_strip()
            self.strip.addStretch()
            height = max((render.height for render in variants), default=36)
            for render in variants:
                tile = QWidget()
                tile.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
                column = QVBoxLayout(tile)
                column.setContentsMargins(0, 0, 0, 0)
                column.setSpacing(3)
                column.addStretch(1)
                canvas = IconCanvas(f'Actual-size {dimensions(render.width, render.height)} icon', actual=True)
                canvas.setFixedSize(max(42, render.width + 4), render.height + 4)
                canvas.background = self.preview_background.currentData()
                retained = previous.get((render.width, render.height))
                if retained is not None:
                    canvas.image = retained.image
                self.strip_tiles[render] = canvas
                column.addWidget(
                    canvas, 0, Qt.AlignmentFlag.AlignHCenter)
                label = field(dimensions(render.width, render.height))
                label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                column.addWidget(label)
                self.strip.addWidget(tile)
            self.strip.addStretch()
        for render, canvas in self.strip_tiles.items():
            canvas.setToolTip('Output background: ' + render.background)
            if render in result.images:
                canvas.set_image(result.images[render])
        self.strip_title.setText('Actual-size icons')
        self.strip_title.show()
        self.strip_rule.show()
        self.strip_scroll.show()

    def show_review(self):
        if self.current is None or not self.review_button.isEnabled() or self.review_dialog is not None:
            return
        try:
            core.verify_source(self.current.plan.source)
        except (OSError, ValueError) as exc:
            self.current = None
            self.preview_failure(*operation_error(exc), source_lost=True)
            return
        self.review_dialog = review = ReviewDialog(self, self.current, self.destination.entry.text(),
                                                   self.review_preferences)
        review.finished.connect(self.review_finished)
        review.open()

    @Slot(int)
    def review_finished(self, result):
        review = self.review_dialog
        self.review_dialog = None
        output = review.output
        review.deleteLater()
        if output is not None:
            display_output = output
            logical = review.plan.logical_destination
            if logical is not None:
                try:
                    if logical.resolve(strict=True) == output:
                        display_output = logical
                except (OSError, RuntimeError):
                    pass
            self.published.emit(output)
            self.status.setText(
                f'{len(review.plan.outputs)} icon files created successfully.\\n'
                f'{display_output}'
            )
            self.status.setToolTip(str(display_output))
            self.cancel_button.setText('Done')
            style_button(
                self.cancel_button, 'apply', workflow_colors=True)
            self.review_button.setEnabled(False)
            self.current = None
            self.pending = None
            self.show()
            self.raise_()
            self.activateWindow()
            self.prefetch_timer.start()
        elif self.closing:
            self.finish_close()
        else:
            self.show()
            self.raise_()
            self.activateWindow()

    def finish_close(self):
        if self.active is None and self.review_dialog is None:
            save_review_size(self, self.preferences)
            self.preferences.setValue('splitter', self.splitter.sizes())
            super().done(self.close_result)

    def done(self, result):
        self.closing = True
        self.close_result = result
        self.timer.stop()
        self.prefetch_timer.stop()
        if self.active is not None:
            self.active.requestInterruption()
        if self.review_dialog is not None:
            self.review_dialog.reject()
        else:
            self.finish_close()


def main(argv=None):
    os.environ.pop("KIM_PSD_CACHE", None)

    arguments = argparse.ArgumentParser(description='Create a reviewed KIMng icon set')
    arguments.add_argument('sources', type=Path, nargs='*', help='Candidate local source images')
    options = arguments.parse_args(argv)
    inspected = None
    source = options.sources[0] if options.sources else None
    if len(options.sources) == 1:
        try:
            inspected = core.inspect_source(source)
        except (OSError, ValueError) as exc:
            message, details = operation_error(exc)
            print(f'{TITLE}: {details or message}', file=sys.stderr)
            if os.environ.get('WAYLAND_DISPLAY') or os.environ.get('DISPLAY'):
                app = QApplication.instance() or QApplication([])
                if _kimng_gui_trace_started is not None:
                    from kim_trace_qt import install_gui_trace
                    install_gui_trace(app, _kimng_gui_trace_started)
                QMessageBox.critical(None, TITLE, message)
            return 1
    app = QApplication.instance() or QApplication([])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)
    dialog = IconDialog(source, inspected=inspected, sources=options.sources)
    dialog.show()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
