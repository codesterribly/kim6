"""Local image selection and bounded, orientation-aware read-only previews."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

from kim_dialog_buttons import style_button_box
from collections import Counter, OrderedDict
import os
from pathlib import Path
from threading import Lock

from PySide6.QtCore import QEvent, QFile, QIODevice, QRect, QSize, Qt, QThread, Signal, QTimer
from PySide6.QtGui import QBrush, QImage, QImageIOHandler, QImageReader, QPalette
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
    QVBoxLayout, QWidget)
from kim_process import descriptor_identity, identity, inspection_context, inspection_path, trace_milestone

# These formats remain selectable even if Qt lacks their thumbnail plugin:
# ExifTool may still read them. Selecting one never broadens the write allowlist.
PHOTO_GROUPS = [
    ('JPEG', ('jpg', 'jpeg', 'jpe')),
    ('PNG', ('png',)), ('WebP', ('webp',)), ('TIFF', ('tif', 'tiff')),
    ('HEIC / HEIF', ('heic', 'heif', 'hif')), ('AVIF', ('avif',)),
]
IMAGE_GROUPS = PHOTO_GROUPS + [
    ('GIF / APNG', ('gif', 'apng')), ('BMP', ('bmp',)),
    ('JPEG 2000', ('jp2', 'j2k', 'jpf')), ('JPEG XL', ('jxl',)),
    ('Photoshop', ('psd',)), ('Portable images', ('ppm', 'pgm', 'pbm', 'pnm')),
    ('Camera RAW', ('dng', 'cr2', 'cr3', 'nef', 'arw', 'raf', 'orf', 'rw2', 'pef', 'srw')),
]
# Extra aliases used by creation / recipe callers, without broadening GPS browsing.
IMAGE_GROUPS = [(label, extensions + {'JPEG': ('jfif',), 'AVIF': ('avifs',)}.get(label, ()))
                for label, extensions in IMAGE_GROUPS]
CREATE_IMAGE_EXTENSIONS = frozenset({
    'jpg', 'jpeg', 'jpe', 'png', 'webp', 'avif', 'avifs', 'heic', 'heif',
    'tif', 'tiff', 'bmp', 'gif', 'jxl', 'jp2', 'j2k', 'jpf', 'apng', 'psd',
})
RECIPE_IMAGE_EXTENSIONS = frozenset({
    'jpg', 'jpeg', 'jpe', 'jfif', 'png', 'webp', 'avif', 'tif', 'tiff',
    'heic', 'heif', 'bmp', 'gif', 'jp2', 'jxl', 'psd', 'ppm', 'pnm',
})
OTHER_PHOTOS = {'bmp', 'gif', 'jp2', 'j2k', 'jxl', 'ppm', 'pgm', 'pbm',
                'dng', 'cr2', 'cr3', 'nef', 'arw', 'raf', 'orf', 'rw2', 'pef', 'srw', 'psd'}


def photo_extensions():
    """GPS browsing eligibility; metadata/write validation stays with Location."""
    readable = {bytes(fmt).decode('ascii', errors='ignore').lower() for fmt in QImageReader.supportedImageFormats()}
    other = sorted(OTHER_PHOTOS & (readable | {'dng', 'cr2', 'cr3', 'nef', 'arw', 'raf', 'orf', 'rw2', 'pef', 'srw', 'psd'}))
    groups = PHOTO_GROUPS + ([('Other readable images', tuple(other))] if other else [])
    return {ext for _, exts in groups for ext in exts}



def _bounded_avif_thumbnail(
    path, size, expected, auto_orient, allow_upscale
):
    """Decode one display-only AVIF frame using protected input."""
    import os
    import tempfile
    from pathlib import Path

    from PySide6.QtGui import QImage
    from kim_process import (
        checkpoint, open_inspection_fd,
        run_process, source_token, check_source,
    )

    source = Path(path)

    token = source_token(source.lstat())

    if identity(path) != expected:
        raise ValueError("Image changed before fallback preview")

    checkpoint()

    # The selection's content, not its filename, establishes
    # whether this fallback is applicable.
    with os.fdopen(open_inspection_fd(source), "rb") as stream:
        if source_token(os.fstat(stream.fileno())) != token:
            raise ValueError("Image changed while opening preview")

        signature = os.pread(stream.fileno(), 256, 0)

        if (
            signature[4:8] != b"ftyp"
            or not (
                b"avif" in signature
                or b"avis" in signature
            )
        ):
            raise ValueError("No supported bounded AVIF decoder")

        check_source(source, token)

        width = max(1, min(2048, size.width()))
        height = max(1, min(2048, size.height()))

        with tempfile.TemporaryDirectory(
            prefix="kimng-thumbnail-"
        ) as scratch:
            output = Path(scratch) / "preview.png"

            command = [
                "magick",
                "-limit", "width", "32000",
                "-limit", "height", "32000",
                "-limit", "area", "256MP",
                "-limit", "memory", "1GiB",
                "-limit", "map", "2GiB",
                "-limit", "disk", "2GiB",
                "-limit", "thread", "2",
                "-limit", "list-length", "2",
                "AVIF:-[0]",
            ]

            if auto_orient:
                command.append("-auto-orient")

            geometry = f"{width}x{height}"

            if not allow_upscale:
                geometry += ">"

            command.extend([
                "-thumbnail", geometry,
                str(output),
            ])

            os.lseek(stream.fileno(), 0, os.SEEK_SET)

            result = run_process(
                command,
                stdin=stream,
                timeout=30,
                env={
                    **os.environ,
                    "MAGICK_TEMPORARY_PATH": scratch,
                },
            )

            if result.returncode or not output.is_file():
                raise ValueError("Bounded AVIF thumbnail unavailable")

            if output.stat().st_size > 32 * 1024**2:
                raise ValueError("Thumbnail exceeds display budget")

            image = QImage(str(output))

            if image.isNull():
                raise ValueError("AVIF thumbnail decoding failed")

            if (
                image.width() > width
                or image.height() > height
            ):
                raise ValueError("Invalid fallback thumbnail dimensions")

        if source_token(os.fstat(stream.fileno())) != token:
            raise ValueError("Image changed during fallback preview")

    check_source(source, token)

    if identity(path) != expected:
        raise ValueError("Image changed while previewing")

    checkpoint()

    return image, expected


# Qt's allocation limit is process-wide. Configure it once instead
# of changing it around concurrent decoder calls.
_preview_policy_lock = Lock()
_large_preview_lock = Lock()
_preview_policy_initialized = False


def _preview_allocation_budget_mib():
    """Bound individual raster allocations using available system memory."""
    available = None

    try:
        with open('/proc/meminfo', encoding='ascii') as stream:
            for line in stream:
                if line.startswith('MemAvailable:'):
                    available = int(line.split()[1]) // 1024
                    break
    except (OSError, ValueError, IndexError):
        pass

    if available is None:
        return 256

    return max(1, min(2048, available // 8))


def _configure_preview_allocation():
    global _preview_policy_initialized

    with _preview_policy_lock:
        if not _preview_policy_initialized:
            if 'QT_IMAGEIO_MAXALLOC' not in os.environ:
                QImageReader.setAllocationLimit(
                    _preview_allocation_budget_mib()
                )

            _preview_policy_initialized = True


def _read_native_thumbnail(path, size, auto_orient=True, allow_upscale=True, *, image_format=None):
    """Use descriptor-backed no-atime reads; never modify an image.

    Prefer native decoder scaling. Full raster decoding is bounded by
    the allocation policy rather than an arbitrary camera pixel count.
    Large decodes are serialized and retained previews remain bounded.
    """
    from kim_process import checkpoint

    _configure_preview_allocation()
    checkpoint()
    before = identity(path)
    with inspection_path(path) as (_, fd):
        if descriptor_identity(fd) != before: raise ValueError('Image changed while opening preview')
        device = QFile()
        if not device.open(fd, QIODevice.ReadOnly): raise ValueError('Preview unavailable')
        reader = None
        large_decode_locked = False
        try:
            if image_format is None:
                reader = QImageReader(device)
                reader.setDecideFormatFromContent(True)
            else:
                reader = QImageReader(device, image_format)
                reader.setAutoDetectImageFormat(False)
            # SVG rendering belongs exclusively to the qualified
            # isolated renderer. Never invoke the native SVG decoder
            # through the ordinary raster thumbnail service.
            detected_format = bytes(reader.format()).lower()

            if detected_format in (b'svg', b'svgz'):
                raise ValueError(
                    'SVG previews require the isolated SVG renderer.'
                )

            reader.setAutoTransform(auto_orient)
            if not reader.canRead():
                raise ValueError('Image decoder: ' + reader.errorString())
            dimensions = reader.size()
            if not dimensions.isValid() or dimensions.width() * dimensions.height() > 1_000_000_000:
                raise ValueError('Preview dimensions unavailable or too large')
            native_scale = reader.supportsOption(QImageIOHandler.ScaledSize)
            # Qt allocates at least 32 bits/pixel. Deep and floating-point
            # rasters may require more than 64 bits/pixel.
            depth = max(
                4, (QImage(1, 1, reader.imageFormat()).depth() + 7) // 8
            )
            decoded_bytes = (
                dimensions.width() * dimensions.height() * depth
            )

            # Some plugins advertise scaled output but still perform
            # substantial full-resolution internal work.
            if decoded_bytes > 128 * 1024**2:
                while not _large_preview_lock.acquire(timeout=0.025):
                    checkpoint()
                large_decode_locked = True
                checkpoint()

            limit = QImageReader.allocationLimit()
            budget_mib = _preview_allocation_budget_mib()
            effective_limit = (
                min(limit, budget_mib) if limit > 0 else budget_mib
            )

            if not native_scale and decoded_bytes > effective_limit * 1024**2:
                raise ValueError(
                    f'Decoded image exceeds the {effective_limit} MiB '
                    'preview allocation limit; this decoder cannot '
                    'downscale while reading.'
                )
            target_size = dimensions.scaled(size, Qt.KeepAspectRatio)
            if not allow_upscale:
                target_size = QSize(min(dimensions.width(), target_size.width()),
                                    min(dimensions.height(), target_size.height()))
            reader.setScaledSize(target_size)
            image = reader.read()
            if image.isNull(): raise ValueError('Image decoding failed: ' + reader.errorString())
            if allow_upscale or image.width() > size.width() or image.height() > size.height():
                image = image.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        finally:
            try:
                # Destroy the native reader before closing its device.
                del reader
                device.close()
            finally:
                if large_decode_locked:
                    _large_preview_lock.release()
    checkpoint()
    if identity(path) != before: raise ValueError('Image changed while previewing')
    return image, before


def read_thumbnail(
    path, size, auto_orient=True, allow_upscale=True,
    *, image_format=None
):
    """Shared native preview with bounded AVIF fallback."""
    expected = identity(path)

    if image_format is None:
        from kim_xcf_source import is_xcf_header, normalize
        with inspection_path(path) as (_opened, fd):
            is_xcf = is_xcf_header(os.pread(fd, 9, 0))
        if is_xcf:
            import tempfile
            with tempfile.TemporaryDirectory(prefix="kimng-xcf-preview-") as directory:
                raster = normalize(path, directory)
                image, _ = _read_native_thumbnail(
                    raster, size, auto_orient=auto_orient,
                    allow_upscale=allow_upscale, image_format=None,
                )
            if identity(path) != expected:
                raise ValueError("Image changed while previewing")
            return image, expected

    try:
        return _read_native_thumbnail(
            path,
            size,
            auto_orient=auto_orient,
            allow_upscale=allow_upscale,
            image_format=image_format,
        )

    except ValueError as original_error:
        if identity(path) != expected:
            raise ValueError("Image changed while previewing")

        if image_format is not None and bytes(image_format).lower() != b"avif":
            raise

        from kim_process import ProcessCancelled

        try:
            return _bounded_avif_thumbnail(
                path,
                size,
                expected,
                auto_orient,
                allow_upscale,
            )

        except ProcessCancelled:
            raise

        except (OSError, ValueError):
            if identity(path) != expected:
                raise ValueError("Image changed while previewing")
            raise original_error



class ThumbnailWorker(QThread):
    thumbnail_ready = Signal(str, object, object)

    def __init__(self, paths, size, parent, thumbnail_reader=None):
        super().__init__(parent)
        self.paths = paths; self.size = size
        self.thumbnail_reader = thumbnail_reader or read_thumbnail
        self.errors = {}

    def run(self):
        with inspection_context(cancelled=self.isInterruptionRequested):
            for path in self.paths:
                if self.isInterruptionRequested(): break
                try: image, stamp = self.thumbnail_reader(path, self.size)
                except Exception as exc:
                    self.errors[path] = str(exc)
                    image, stamp = QImage(), None
                if not self.isInterruptionRequested(): self.thumbnail_ready.emit(path, image, stamp)


def start_thumbnail_worker(worker, ready, finished):
    """Connect and start a worker already owned by its caller."""
    worker.thumbnail_ready.connect(ready)
    worker.finished.connect(finished)
    worker.start()


class ImageTileDelegate(QStyledItemDelegate):
    """Paint the slideshow's full thumbnail/caption tiles without per-file widgets."""

    def paint(self, painter, option, index):
        picker = self.parent()
        kind, path = index.data(Qt.UserRole)
        background = QStyleOptionViewItem(option)
        self.initStyleOption(background, index)
        background.text = ''
        option.widget.style().drawControl(QStyle.CE_ItemViewItem, background, painter, option.widget)
        rect = option.rect.adjusted(5, 4, -5, -4)
        preview = QRect(rect.x(), rect.y(), rect.width(), 108)
        painter.save()
        selected = bool(option.state & QStyle.State_Selected)
        painter.setPen(option.palette.color(QPalette.HighlightedText if selected else QPalette.Text))
        cached = picker.thumbnail_cache.get(path)
        if kind == 'directory':
            icon = option.widget.style().standardIcon(QStyle.SP_DirIcon)
            icon.paint(painter, preview, Qt.AlignCenter)
        elif (
            cached is not None
            and path in picker.validated_thumbnails
        ):
            image = cached[1]
            size = image.size().scaled(preview.size(), Qt.KeepAspectRatio)
            target = QRect(0, 0, size.width(), size.height())
            target.moveCenter(preview.center())
            painter.drawImage(target, image)
        else:
            message = 'Preview unavailable' if path in picker.unavailable else 'Loading preview…'
            painter.drawText(preview, Qt.AlignCenter | Qt.TextWordWrap, message)
        caption = QRect(
            rect.x(), rect.y() + 111,
            rect.width(), rect.height() - 111,
        )

        filename = Path(path).name
        metrics = option.fontMetrics
        width = max(1, caption.width() - 6)
        line_height = metrics.lineSpacing()

        # Explicitly fit each line, including filenames without
        # whitespace. Preserve the extension in the last line.
        remaining = filename
        line_count = max(
            1, min(3, caption.height() // max(1, line_height))
        )

        painter.setClipRect(caption, Qt.IntersectClip)

        for row in range(line_count):
            if not remaining:
                break

            if row == line_count - 1:
                text = metrics.elidedText(
                    remaining, Qt.ElideMiddle, width
                )
                remaining = ""

            elif metrics.horizontalAdvance(remaining) <= width:
                text = remaining
                remaining = ""

            else:
                low, high = 1, len(remaining)

                while low < high:
                    middle = (low + high + 1) // 2

                    if metrics.horizontalAdvance(
                        remaining[:middle]
                    ) <= width:
                        low = middle
                    else:
                        high = middle - 1

                text = remaining[:low]
                remaining = remaining[low:]

                # A single unusually wide glyph must also fit.
                text = metrics.elidedText(
                    text, Qt.ElideRight, width
                )

            line = QRect(
                caption.x() + 3,
                caption.y() + row * line_height,
                width,
                line_height,
            )

            painter.drawText(
                line, Qt.AlignHCenter | Qt.AlignVCenter, text
            )
        painter.restore()


class ImagePicker(QDialog):
    """Local image inputs in selection order, independent of folder and filter.

    Extensions are browsing eligibility only. Callers must retain their source
    validation. selected_paths() returns approved paths only, or [] on cancel.
    One owned ThumbnailWorker loads visible tiles through read_thumbnail().
    """

    def __init__(self, parent=None, directory='', *, title='Add images',
                 multiple=True, extensions=None, accept_label='Add Selected Images', thumbnail_reader=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(780, 560)
        self.setMinimumSize(480, 350)
        self.multiple = multiple
        self.thumbnail_reader = thumbnail_reader
        self.extensions = frozenset(extensions if extensions is not None else photo_extensions())
        self.selection = {}  # Ordered across folders; rebuilding the view never changes it.
        self.approved_paths = []
        self.worker = None
        self.finish_result = None
        self.pending_directory = None
        self.current_directory = None
        self.image_items = {}
        # Reuse qualified pixels for repeated opens by the
        # same caller. Custom thumbnail readers remain isolated.
        if parent is not None and thumbnail_reader is None:
            cache = getattr(parent, "_image_picker_thumbnail_cache", None)

            if cache is None:
                cache = OrderedDict()
                parent._image_picker_thumbnail_cache = cache

            self.thumbnail_cache = cache
        else:
            self.thumbnail_cache = OrderedDict()

        # Cached pixels are not displayed until their source
        # identity has been checked for this picker view.
        self.validated_thumbnails = set()
        self.unavailable = set()
        self.cache_limit = 192

        # Creation inventories already own qualified thumbnails.
        # Seed the picker with those pixels where available.
        if parent is not None and thumbnail_reader is None:
            thumbnails = getattr(parent, "thumbnails", {})
            states = getattr(parent, "states", {})

            for path, image in thumbnails.items():
                state = states.get(path)

                if (
                    state is not None
                    and state[0] == "Ready"
                    and state[2] is not None
                    and state[2].get("stamp") is not None
                    and not image.isNull()
                ):
                    self.thumbnail_cache[path] = (
                        state[2]["stamp"], image
                    )
                    self.thumbnail_cache.move_to_end(path)

            while len(self.thumbnail_cache) > self.cache_limit:
                self.thumbnail_cache.popitem(last=False)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.load_visible_thumbnails)

        layout = QVBoxLayout(self)
        location = QHBoxLayout()
        self.up_button = QPushButton('Up')
        self.path_label = QLineEdit()
        self.path_label.setPlaceholderText("Enter folder path and press Enter")
        self.path_label.setAccessibleName('Current image folder')
        self.folder_button = QPushButton('Choose folder…')
        location.addWidget(self.up_button)
        location.addWidget(self.path_label, 1)
        location.addWidget(self.folder_button)
        layout.addLayout(location)

        self.filter = QComboBox()
        self.filter.setAccessibleName('Image file type')
        layout.addWidget(self.filter)
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setWrapping(True)
        self.grid.setSelectionMode(QAbstractItemView.ExtendedSelection if multiple else QAbstractItemView.SingleSelection)
        self.grid.setGridSize(QSize(170, 188))
        self.grid.setSpacing(5)
        self.grid.setUniformItemSizes(True)
        self.grid.setWordWrap(True)
        self.grid.setItemDelegate(ImageTileDelegate(self))
        self.grid.setAccessibleName('Image thumbnails and folders')
        self.grid.installEventFilter(self)
        layout.addWidget(self.grid, 1)
        self.status = QLabel()
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        style_button_box(buttons)
        self.add_button = buttons.button(QDialogButtonBox.Ok)
        self.add_button.setText(accept_label)
        layout.addWidget(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.up_button.clicked.connect(self.go_up)
        self.folder_button.clicked.connect(self.choose_directory)
        self.path_label.returnPressed.connect(self.open_typed_directory)
        self.grid.itemActivated.connect(self.open_item)
        self.grid.itemSelectionChanged.connect(self.update_selection)
        self.filter.currentIndexChanged.connect(self.apply_filter)
        self.grid.verticalScrollBar().valueChanged.connect(self.queue_thumbnails)
        self.open_directory(directory or Path.home())

    def selected_paths(self):
        return list(self.approved_paths)

    def update_selection(self):
        visible = {path for path, item in self.image_items.items() if not item.isHidden()}
        selected = self.grid.selectedItems()
        chosen = [item.data(Qt.UserRole)[1] for item in selected
                  if item.data(Qt.UserRole)[0] == 'file' and not item.isHidden()]
        if not chosen and any(item.data(Qt.UserRole)[0] == 'directory' for item in selected):
            # Opening a folder starts with a click that clears Qt's selection.
            # Navigation must not discard images already picked in this folder.
            if self.multiple:
                self.grid.blockSignals(True)
                for path in visible:
                    self.image_items[path].setSelected(path in self.selection)
                self.grid.blockSignals(False)
            self.update_status()
            return
        if not self.multiple and chosen:
            self.selection.clear()
        else:
            for path in visible - set(chosen):
                self.selection.pop(path, None)
        for path in chosen:
            self.selection[path] = None
        self.update_status()

    def update_status(self):
        self.add_button.setEnabled(bool(self.selection) and self.finish_result is None)
        self.status.setText(f'{len(self.image_items)} images in folder · {len(self.selection)} selected')

    def open_typed_directory(self):
        raw = self.path_label.text().strip()
        if not raw:
            self.path_label.setText(str(self.current_directory or Path.home()))
            return

        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = (self.current_directory or Path.home()) / candidate

        self.open_directory(candidate)

        # Restore the displayed directory if navigation was rejected.
        if (self.pending_directory is None
                and self.current_directory != candidate.resolve(strict=False)):
            self.path_label.setText(str(self.current_directory or Path.home()))

    def go_up(self):
        if self.current_directory is not None:
            self.open_directory(self.current_directory.parent)

    def choose_directory(self):
        folder = QFileDialog.getExistingDirectory(self, 'Choose Image Folder',
            str(self.current_directory or Path.home()), QFileDialog.ShowDirsOnly)
        if folder:
            self.open_directory(folder)

    def open_item(self, item):
        kind, path = item.data(Qt.UserRole)
        if kind == 'directory':
            self.open_directory(path)
        elif not self.multiple:
            self.accept()

    def eventFilter(self, watched, event):
        if (watched is self.grid and event.type() == QEvent.KeyPress
                and event.key() in (Qt.Key_Return, Qt.Key_Enter)):
            item = self.grid.currentItem()
            if item is not None and item.data(Qt.UserRole)[0] == 'directory':
                # Consume Enter: QDialog's default Add button must not also fire.
                self.open_item(item)
                return True
        return super().eventFilter(watched, event)

    def open_directory(self, directory):
        if self.finish_result is not None:
            return
        try:
            folder = Path(directory).resolve(strict=True)
            if not folder.is_dir():
                raise ValueError('Not a folder')
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Cannot open folder', str(exc))
            return
        self.timer.stop()
        if self.worker is not None:
            self.pending_directory = folder
            self.grid.setEnabled(False)
            self.add_button.setEnabled(False)
            self.worker.requestInterruption()
        else:
            self.show_directory(folder)

    def show_directory(self, folder):
        try:
            with os.scandir(folder) as entries:
                rows = [(entry.is_dir(follow_symlinks=False), entry.name) for entry in entries
                        if entry.is_dir(follow_symlinks=False) or
                        (entry.is_file(follow_symlinks=False) and
                         Path(entry.name).suffix.lower().lstrip('.') in self.extensions)]
        except OSError as exc:
            self.path_label.setText(str(self.current_directory or Path.home()))
            self.grid.setEnabled(True)
            self.update_status()
            QMessageBox.warning(self, 'Cannot read folder', str(exc))
            return
        self.current_directory = folder
        self.path_label.setText(str(folder))
        self.up_button.setEnabled(folder.parent != folder)
        self.grid.blockSignals(True)
        self.grid.clear()
        self.image_items.clear()
        self.unavailable.clear()
        self.validated_thumbnails.clear()
        for directory, name in sorted(rows, key=lambda row: (not row[0], row[1].casefold())):
            path = str(folder / name)
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, ('directory' if directory else 'file', path))
            item.setToolTip(('Open folder: ' if directory else '') + path)
            item.setSizeHint(QSize(160, 182))
            self.grid.addItem(item)
            if not directory:
                self.image_items[path] = item
            item.setSelected(path in self.selection)
        self.grid.blockSignals(False)
        self.grid.setEnabled(True)
        self.filter.blockSignals(True)
        self.filter.clear()
        self.filter.addItem('All supported images', None)
        counts = Counter(Path(path).suffix.lower().lstrip('.') for path in self.image_items)
        grouped = set()
        for label, extensions in IMAGE_GROUPS:
            count = sum(counts[ext] for ext in extensions)
            grouped.update(extensions)
            if count:
                self.filter.addItem(f'{label} ({count})', frozenset(extensions))
        for ext in sorted(counts.keys() - grouped):
            self.filter.addItem(f'{ext.upper()} ({counts[ext]})', frozenset({ext}))
        self.filter.blockSignals(False)
        self.apply_filter()

    def apply_filter(self, *_):
        extensions = self.filter.currentData()
        self.grid.blockSignals(True)
        for path, item in self.image_items.items():
            item.setHidden(extensions is not None and Path(path).suffix.lower().lstrip('.') not in extensions)
            item.setSelected(path in self.selection)
        self.grid.blockSignals(False)
        self.grid.doItemsLayout()
        self.update_status()
        self.queue_thumbnails()

    def queue_thumbnails(self, *_):
        if self.finish_result is None and self.pending_directory is None:
            self.timer.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.queue_thumbnails()

    def load_visible_thumbnails(self):
        if self.worker is not None or self.finish_result is not None or self.pending_directory is not None:
            return
        viewport = self.grid.viewport().rect()
        paths = []
        for path, item in self.image_items.items():
            if item.isHidden() or not self.grid.visualItemRect(item).intersects(viewport):
                continue
            cached = self.thumbnail_cache.get(path)
            if cached is not None:
                try:
                    if identity(path) == cached[0]:
                        self.thumbnail_cache.move_to_end(path)

                        if path not in self.validated_thumbnails:
                            self.validated_thumbnails.add(path)
                            self.grid.viewport().update(
                                self.grid.visualItemRect(item)
                            )

                        continue
                except (OSError, ValueError):
                    pass
                del self.thumbnail_cache[path]
            self.validated_thumbnails.discard(path)
            if path not in self.unavailable:
                paths.append(path)
        if not paths:
            return
        options = {'thumbnail_reader': self.thumbnail_reader} if self.thumbnail_reader else {}
        self.worker = ThumbnailWorker(paths[:16], QSize(140, 106), self, **options)
        start_thumbnail_worker(
            self.worker, self.receive_thumbnail, self.thumbnails_finished
        )

    def receive_thumbnail(self, path, image, stamp):
        if self.finish_result is not None or self.pending_directory is not None or path not in self.image_items:
            return
        try:
            valid = stamp is not None and identity(path) == stamp
        except (OSError, ValueError):
            valid = False
        if image.isNull() or not valid:
            self.unavailable.add(path)
        else:
            self.thumbnail_cache[path] = (stamp, image)
            self.validated_thumbnails.add(path)
            self.thumbnail_cache.move_to_end(path)

            while len(self.thumbnail_cache) > self.cache_limit:
                removed, _ = self.thumbnail_cache.popitem(last=False)
                self.validated_thumbnails.discard(removed)
        self.grid.viewport().update(self.grid.visualItemRect(self.image_items[path]))

    def thumbnails_finished(self):
        worker, self.worker = self.worker, None
        worker.wait()  # finished can be delivered just before native thread teardown.
        worker.deleteLater()
        if self.finish_result is not None:
            super().done(self.finish_result)
        elif self.pending_directory is not None:
            folder, self.pending_directory = self.pending_directory, None
            self.show_directory(folder)
        else:
            self.queue_thumbnails()

    def done(self, result):
        if self.finish_result is not None:
            return
        if result == QDialog.Accepted and not self.selection:
            return
        self.approved_paths = list(self.selection) if result == QDialog.Accepted else []
        self.finish_result = result
        self.timer.stop()
        self.grid.setEnabled(False)
        self.add_button.setEnabled(False)
        if self.worker is not None:
            self.worker.requestInterruption()
        else:
            super().done(result)

    def closeEvent(self, event):
        self.reject()
        if self.worker is not None:
            event.ignore()
        else:
            event.accept()


def choose_images(parent=None, directory='', *, title='Add images', multiple=True,
                  extensions=None, accept_label='Add Selected Images', thumbnail_reader=None):
    """Return approved local paths; [] is a normal cancellation."""
    picker = ImagePicker(parent, directory, title=title, multiple=multiple,
                         extensions=extensions, accept_label=accept_label, thumbnail_reader=thumbnail_reader)
    result = picker.exec()
    paths = picker.selected_paths() if result == QDialog.Accepted else []
    picker.deleteLater()
    return paths


class ImageCanvas(QWidget):
    """Aspect-preserving software painting; decoded pixels are already bounded."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = QImage(); self.message = 'Select an image'
        self.setMinimumSize(0, 110)
        from PySide6.QtWidgets import QSizePolicy
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName('Selected image preview')

    def paintEvent(self, event):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QPainter, QPalette
        painter = QPainter(self); painter.fillRect(self.rect(), self.palette().brush(QPalette.Base))
        if self.image.isNull():
            painter.setPen(self.palette().color(QPalette.Text))
            painter.drawText(self.rect().adjusted(12, 12, -12, -12), Qt.AlignCenter | Qt.TextWordWrap, self.message)
        else:
            size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
            rect = QRectF((self.width()-size.width())/2, (self.height()-size.height())/2, size.width(), size.height())
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawImage(rect, self.image)
            trace_milestone("gui.first_preview_ready")


class PhotoPreview(QWidget):
    """One asynchronous preview, latest selection wins; no full-size fallback."""
    idle = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.canvas = ImageCanvas(self); layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0); layout.addWidget(self.canvas)
        self.worker = None; self.requested = ''; self.stamp = None; self.stopped = False
        self.request_id = 0
        self.timer = QTimer(self); self.timer.setSingleShot(True); self.timer.setInterval(150)
        self.timer.timeout.connect(self.start_preview)

    def set_path(self, path):
        if self.stopped: return
        if path == self.requested and (self.worker or self.timer.isActive()): return
        try: unchanged = path == self.requested and self.stamp is not None and identity(path) == self.stamp
        except (OSError, ValueError): unchanged = False
        if unchanged: return
        self.requested = path; self.stamp = None; self.request_id += 1
        self.canvas.image = QImage(); self.canvas.message = 'Loading image preview…' if path else 'Select an image'
        self.canvas.setToolTip(path); self.canvas.update()
        if self.worker: self.worker.requestInterruption()
        self.timer.start()

    def start_preview(self):
        if self.worker or not self.requested or self.stopped: return
        self.timer.stop()  # Starting the latest request consumes its debounce.
        ratio = self.devicePixelRatioF()
        size = QSize(min(1600, max(640, round(self.canvas.width()*ratio))),
                     min(1200, max(480, round(self.canvas.height()*ratio))))
        self.worker = ThumbnailWorker([self.requested], size, self)
        # A pathname can recur after its original worker was interrupted.
        self.worker.request_id = self.request_id
        start_thumbnail_worker(
            self.worker, self.receive_preview, self.preview_finished
        )

    def receive_preview(self, path, image, stamp):
        if (self.worker is None or self.sender() is not self.worker or self.worker.request_id != self.request_id
                or path != self.requested or self.stopped): return
        try: valid = stamp is not None and identity(path) == stamp
        except (OSError, ValueError): valid = False
        if image.isNull() or not valid:
            self.canvas.image = QImage()
            reason = self.worker.errors.get(path, 'Image changed while previewing.' if stamp is not None else 'The preview worker returned no image.')
            self.canvas.message = 'Image preview unavailable.\n' + reason + '\nLocation metadata is inspected independently.'
        else: self.canvas.image = image; self.stamp = stamp
        self.canvas.update()

    def preview_finished(self):
        worker = self.worker
        worker.wait()  # finished can arrive before native thread teardown.
        if not self.stopped and worker.request_id == self.request_id and self.stamp is None:
            # Completion without a delivered image must leave a real error.
            self.receive_preview(worker.paths[0], QImage(), None)
        self.worker = None; worker.deleteLater()
        if not self.stopped and worker.request_id != self.request_id: self.start_preview()
        self.idle.emit()

    def stop(self):
        self.stopped = True; self.timer.stop()
        if self.worker: self.worker.requestInterruption()



class StatusIconDelegate(QStyledItemDelegate):
    """Keep status decorations proportional to the active desktop font."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        size = min(
            option.fontMetrics.height(),
            self.parent().style().pixelMetric(QStyle.PM_SmallIconSize),
        )
        option.decorationSize = QSize(size, size)


class ImageList(QWidget):
    """Shared two-column GPS image inventory, keyed by source path."""

    path_changed = Signal(str)
    selection_changed = Signal()
    activated = Signal(str)

    def __init__(self, parent=None, *, multiple=False):
        super().__init__(parent)

        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QTableWidget, QHeaderView
        from kim_review_ui import (
            ReviewTableControls, InventoryThumbnailScheduler,
        )

        self.multiple = multiple
        self.items = {}
        self.rows = {}
        self.populating = False

        self.settings = QSettings(
            'KIMng',
            'GPSViewerInventory' if multiple else 'GPSOperationInventory',
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.search = QLineEdit()
        self.search.setPlaceholderText('Find an image…')
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName('Find an image by filename')
        layout.addWidget(self.search)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(
            ['Filename', 'GPS state' if multiple else 'State']
        )

        self.table.setAccessibleName('Images and GPS state')
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(
            QAbstractItemView.ExtendedSelection
            if multiple else QAbstractItemView.SingleSelection
        )

        self.table.setIconSize(QSize(48, 36))
        self.table.setItemDelegateForColumn(
            1, StatusIconDelegate(self.table)
        )
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        self.table.setMinimumWidth(0)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(44)

        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(60)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Interactive)

        default_width = max(
            self.fontMetrics().horizontalAdvance(label)
            for label in (
                'GPS data exists',
                'GPS change pending',
                'Replace existing GPS',
                'No GPS data',
            )
        ) + 24

        try:
            width = int(
                self.settings.value('stateWidth', default_width)
            )
        except (TypeError, ValueError):
            width = default_width

        self.table.setColumnWidth(
            1, max(default_width, width)
        )

        self.controls = ReviewTableControls(
            self.table,
            self,
            categories=[('All images', '')],
            search=self.search,
            explicit_selection=multiple,
            filter_label='GPS state:' if multiple else 'State:',
        )

        self.controls.sort_column = 0

        layout.addWidget(self.controls)
        layout.addWidget(self.table, 1)

        self.count_label = QLabel()
        layout.addWidget(self.count_label)

        self.scheduler = InventoryThumbnailScheduler(
            self.table,
            self,
            render_fn=self.render_thumbnail,
            apply_fn=self.apply_thumbnail,
            is_eligible_fn=lambda: self.isVisible(),
        )

        self.table.currentItemChanged.connect(
            self.current_changed
        )

        self.table.itemSelectionChanged.connect(
            self.selection_updated
        )

        self.table.itemClicked.connect(self.activate_item)
        self.table.itemActivated.connect(self.activate_item)
        self.controls.filtered.connect(self.filter_changed)

        if hasattr(parent, 'finished'):
            parent.finished.connect(self.finish)

    @staticmethod
    def render_thumbnail(path, _payload):
        return read_thumbnail(
            path, QSize(96, 72), allow_upscale=False
        )

    def apply_thumbnail(self, path, item, value, error):
        from PySide6.QtGui import QIcon, QPixmap

        if error or not value:
            return True

        image, stamp = value

        try:
            valid = stamp is not None and identity(path) == stamp
        except (ValueError, OSError):
            valid = False

        if not valid or image.isNull():
            return True

        item.setIcon(QIcon(QPixmap.fromImage(image)))
        item.setData(Qt.UserRole + 1, stamp)

        return True

    def set_batch_selection(self, enabled, *, select_all=True):
        mode = (
            QAbstractItemView.ExtendedSelection if enabled
            else QAbstractItemView.SingleSelection
        )
        if self.table.selectionMode() == mode:
            return
        self.controls.explicit_selection = enabled
        self.table.setSelectionMode(mode)
        if enabled and select_all:
            self.select_paths(self.items)
        elif not enabled:
            row = self.table.currentRow()
            self.table.clearSelection()
            if row >= 0 and not self.table.isRowHidden(row):
                self.table.selectRow(row)
        self.update_count()

    def select_paths(self, paths):
        from PySide6.QtCore import QItemSelection, QItemSelectionModel
        from itertools import groupby

        table = self.table
        rows = sorted({
            self.items[path].row()
            for path in paths
            if path in self.items
            and not table.isRowHidden(self.items[path].row())
        })
        selection = QItemSelection()
        model = table.model()
        for _, group in groupby(
            enumerate(rows), lambda pair: pair[1] - pair[0]
        ):
            run = list(group)
            selection.select(
                model.index(run[0][1], 0),
                model.index(run[-1][1], table.columnCount() - 1),
            )
        table.selectionModel().select(
            selection,
            QItemSelectionModel.ClearAndSelect
            | QItemSelectionModel.Rows,
        )

    def current_path(self):
        row = self.table.currentRow()

        if row < 0 or self.table.isRowHidden(row):
            return ''

        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item else ''

    def selected_paths(self):
        result = []

        for index in self.table.selectionModel().selectedRows(0):
            row = index.row()

            if self.table.isRowHidden(row):
                continue

            item = self.table.item(row, 0)

            if item is not None:
                result.append(item.data(Qt.UserRole))

        return result

    def current_changed(self, *_):
        if not self.populating:
            self.path_changed.emit(self.current_path())

    def selection_updated(self, *_):
        if not self.populating:
            self.update_count()
            self.selection_changed.emit()

    def activate_item(self, item):
        source = self.table.item(item.row(), 0)

        if source is not None:
            self.activated.emit(source.data(Qt.UserRole))

    def filter_changed(self):
        if self.populating:
            return

        self.update_count()
        self.scheduler.schedule()
        self.path_changed.emit(self.current_path())
        self.selection_changed.emit()

    def update_count(self):
        visible = sum(
            not self.table.isRowHidden(row)
            for row in range(self.table.rowCount())
        )

        total = self.table.rowCount()

        self.count_label.setText(
            f'{visible:,} of {total:,} images'
            + (
                f' · {len(self.selected_paths()):,} selected'
                if self.controls.explicit_selection else ''
            )
        )

    def set_entries(self, rows):
        from PySide6.QtCore import QItemSelectionModel
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QTableWidgetItem
        from kim_review_ui import REVIEW_STATUS_ROLE

        table = self.table
        current = self.current_path()
        selected = set(self.selected_paths())
        initial = not self.items
        scroll = table.verticalScrollBar().value()
        wanted = self.controls.status.currentData() or ''

        self.populating = True
        table.blockSignals(True)
        table.setUpdatesEnabled(False)

        self.controls.begin_population()
        self.scheduler.reset_inventory()

        old_icons = {
            path: (
                item.icon(),
                item.data(Qt.UserRole + 1),
            )
            for path, item in self.items.items()
        }

        try:
            table.clearContents()
            table.setRowCount(len(rows))

            self.items = {}
            self.rows = {}

            counts = Counter()
            placeholder = QIcon.fromTheme('image-x-generic')

            for index, row in enumerate(rows):
                path = row['source']
                caption = row['caption']
                state = row.get('state', caption.split('\n', 1)[0])
                counts[state] += 1

                filename = QTableWidgetItem(Path(path).name)
                filename.setData(Qt.UserRole, path)
                filename.setData(REVIEW_STATUS_ROLE, state)

                icon, stamp = old_icons.get(
                    path, (placeholder, None)
                )

                filename.setIcon(icon)
                filename.setData(Qt.UserRole + 1, stamp)

                details = list(dict.fromkeys(
                    line for line in
                    row.get('details', caption).splitlines()
                    if line.strip()
                ))

                tooltip = '\n'.join([path, *details])

                filename.setToolTip(tooltip)

                status = QTableWidgetItem(state)
                status.setToolTip(tooltip)

                if row.get('status_icon'):
                    status.setIcon(QIcon.fromTheme(row['status_icon']))
                elif row.get('blocked'):
                    status.setBackground(
                        self.palette().brush(
                            QPalette.AlternateBase
                        )
                    )

                table.setItem(index, 0, filename)
                table.setItem(index, 1, status)

                self.items[path] = filename
                self.rows[path] = row

                self.scheduler.bind_item(path, filename)

                if stamp is not None:
                    self.scheduler.mark_loaded(path)

            if self.multiple:
                categories = [
                    'GPS data exists',
                    'No GPS data',
                    'Needs review',
                    'Unreadable',
                    'Inspecting',
                ]
                categories.extend(
                    sorted(set(counts) - set(categories))
                )
            else:
                categories = sorted(counts)

            choice = self.controls.status
            choice.blockSignals(True)
            choice.clear()
            choice.addItem(
                f'All images ({len(rows):,})', ''
            )

            for state in categories:
                choice.addItem(
                    f'{state} ({counts[state]:,})', state
                )

            choice.setCurrentIndex(
                max(0, choice.findData(wanted))
            )

            choice.blockSignals(False)

            self.controls.finish_population()

            selection = table.selectionModel()
            selection.clearSelection()

            for path in selected:
                item = self.items.get(path)

                if item is not None and not table.isRowHidden(item.row()):
                    selection.select(
                        table.model().index(item.row(), 0),
                        QItemSelectionModel.Select
                        | QItemSelectionModel.Rows,
                    )

            item = self.items.get(current)

            if item is None or table.isRowHidden(item.row()):
                item = next(
                    (
                        table.item(row, 0)
                        for row in range(table.rowCount())
                        if not table.isRowHidden(row)
                    ),
                    None,
                )

            if item is not None:
                selection.setCurrentIndex(
                    table.model().index(item.row(), 0),
                    QItemSelectionModel.NoUpdate,
                )

                if initial or not self.controls.explicit_selection:
                    selection.select(
                        table.model().index(item.row(), 0),
                        QItemSelectionModel.Select
                        | QItemSelectionModel.Rows,
                    )

            table.verticalScrollBar().setValue(scroll)

        finally:
            self.populating = False
            table.setUpdatesEnabled(True)
            table.blockSignals(False)

        self.update_count()
        self.scheduler.schedule()
        self.path_changed.emit(self.current_path())
        self.selection_changed.emit()

    def set_thumbnail(self, path, icon):
        item = self.items.get(path)

        if item is not None:
            item.setIcon(icon)

    def invalidate_thumbnail(self, path):
        from PySide6.QtGui import QIcon

        item = self.items.get(path)

        if item is not None:
            item.setIcon(QIcon.fromTheme('image-x-generic'))
            item.setData(Qt.UserRole + 1, None)

        self.scheduler.invalidate([path])

    def showEvent(self, event):
        super().showEvent(event)
        self.scheduler.schedule()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'scheduler'):
            self.scheduler.schedule()

    def finish(self, *_):
        self.scheduler.shutdown()
        self.settings.setValue(
            'stateWidth', self.table.columnWidth(1)
        )


def main():
    """Creation dispatcher protocol: only approved paths, separated by NUL."""
    import argparse
    import sys
    from PySide6.QtWidgets import QApplication

    parser = argparse.ArgumentParser(description='KIMng thumbnail image picker')
    parser.add_argument('--title', default='Add images')
    parser.add_argument('--directory', default='')
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)
    paths = choose_images(directory=args.directory, title=args.title,
                          extensions=CREATE_IMAGE_EXTENSIONS)
    if not paths:
        return 1
    sys.stdout.buffer.write(b''.join(os.fsencode(path) + b'\0' for path in paths))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
