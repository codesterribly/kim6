"""Render an invocation-private comparison using the selected Compress encoder."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from PySide6.QtCore import QSize
from PySide6.QtGui import QColorSpace, QImage

from kim_compress_artifact import (
    ArtifactCache,
    artifact_key,
)
from kim_process import check_source
from kim_compress_core import (
    VerifiedCompressionSource,
    check_compression_eligibility,
    encode_compression_image,
)
from kim_photo_selection import read_thumbnail
from kim_process import checkpoint


MAX_PIXELS = 24_000_000
MAX_COMPRESSION_PIXELS = 64_000_000
MAX_EDGE = 12000
MAX_INPUT = 128 * 1024**2
MAX_CACHE = 128 * 1024**2
PREVIEW_SIZE = QSize(640, 420)
_LIMITS = (
    '-limit', 'width', str(MAX_EDGE), '-limit', 'height', str(MAX_EDGE),
    '-limit', 'list-length', '2', '-limit', 'memory', '192MiB',
    '-limit', 'map', '256MiB', '-limit', 'disk', '384MiB', '-limit', 'thread', '2',
)


class PreviewUnavailable(ValueError):
    """An otherwise eligible source exceeds the preview budget."""


def _display_thumbnail(path):
    image, _ = read_thumbnail(path, PREVIEW_SIZE, allow_upscale=False)
    space = image.colorSpace()
    display = QColorSpace(QColorSpace.NamedColorSpace.SRgb)
    if space.isValid() and space != display:
        image = image.convertedToColorSpace(display)
        if image.isNull():
            raise ValueError('Cannot display the embedded color profile')
    return image


def _render(source, expected, options, scratch, original_ready=None,
            cached_original=None, *, inspected):
    encoded = scratch / 'encoded'
    env = {**os.environ, 'MAGICK_TEMPORARY_PATH': str(scratch)}
    source_path = Path(source)

    check_source(source_path, expected)
    coder, width, height = inspected

    original = (
        cached_original if cached_original is not None
        else _display_thumbnail(source)
    )
    check_source(source_path, expected)
    checkpoint()

    if original_ready is not None:
        original_ready(original)

    # Single authoritative encoder shared with final execution (R07).
    try:
        encode_compression_image(
            source_path,
            expected,
            coder,
            options,
            encoded,
            limits=_LIMITS,
            timeout=30,
            env=env,
        )
    except subprocess.TimeoutExpired:
        checkpoint()
        check_source(source_path, expected)
        raise PreviewUnavailable(
            'Compression preview timed out. Compression can still proceed.'
        ) from None

    checkpoint()
    if not encoded.is_file() or not encoded.stat().st_size:
        raise ValueError('Compression preview encoder returned no image')
    encoded_bytes = encoded.stat().st_size
    planned = _display_thumbnail(encoded)
    check_source(source_path, expected)
    return (original, planned), encoded_bytes


class PreviewCache:
    """Bounded thumbnails and optional encoded artifacts."""

    def __init__(
        self, directory, artifact_directory=None,
        original_cache=None,
    ):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, exist_ok=True)
        self.artifacts = None
        self.original_cache = original_cache

        # Successful protected inspections only.
        self._inspections = {}

        if artifact_directory is not None:
            try:
                self.artifacts = ArtifactCache(
                    artifact_directory
                )
            except (OSError, ValueError):
                pass

        self.total = sum(
            path.stat().st_size for path in self.directory.iterdir()
            if path.is_file() and path.suffix in ('.png', '.size')
        )

    def accept_verified_sources(self, inventory):
        """Seed this invocation with qualified Settings inspections."""
        for source, verified in inventory.items():
            if not isinstance(
                verified, VerifiedCompressionSource
            ):
                raise ValueError(
                    "Invalid compression inspection record"
                )

            verified.validate(source, verified.identity)

            key = (
                verified.source,
                verified.identity,
            )

            inspected = (
                verified.coder,
                verified.width,
                verified.height,
            )

            previous = self._inspections.get(key)

            if (
                previous is not None
                and previous != inspected
            ):
                raise ValueError(
                    "Conflicting compression inspections"
                )

            self._inspections[key] = inspected

    def inspect_source(self, source, expected):
        """Reuse a successful preview inspection by verified identity."""
        source = Path(source)
        expected = tuple(expected)
        checkpoint()
        check_source(source, expected)

        key = (str(source.absolute()), expected)

        inspected = self._inspections.get(key)

        if inspected is None:
            with tempfile.TemporaryDirectory(
                prefix='inspect-', dir=self.directory
            ) as folder:
                env = {
                    **os.environ,
                    'MAGICK_TEMPORARY_PATH': folder,
                }

                inspected = check_compression_eligibility(
                    source,
                    expected,
                    limits=_LIMITS,
                    env=env,
                    timeout=30,
                )

            checkpoint()
            check_source(source, expected)
            self._inspections[key] = inspected

        check_source(source, expected)
        return inspected

    def pair(self, source, expected, options):
        """Preserve the existing two-thumbnail interface."""
        paths, _ = self.pair_info(source, expected, options)
        return paths

    def pair_info(self, source, expected, options, original_ready=None):
        """Return thumbnail paths and measured scratch-encoded bytes."""
        checkpoint()
        source = Path(source)
        check_source(source, expected)
        inspected = self.inspect_source(source, expected)
        coder, width, height = inspected

        if (
            expected[2] > MAX_INPUT
            or width > MAX_EDGE
            or height > MAX_EDGE
            or width * height > MAX_COMPRESSION_PIXELS
        ):
            if original_ready is not None:
                original = _display_thumbnail(source)
                check_source(source, expected)
                checkpoint()

                if not original.isNull():
                    original_ready(original)

            raise PreviewUnavailable(
                'Image is too large for a compression preview. '
                'Compression can still proceed.'
            )

        key = artifact_key(
            source, expected, options, coder
        )
        def render(scratch, cached_original):
            return _render(
                source,
                expected,
                options,
                scratch,
                original_ready,
                cached_original=cached_original,
                inspected=inspected,
            )

        retain = None

        if self.artifacts is not None:
            def retain(encoded):
                return self.artifacts.retain(
                    source,
                    expected,
                    options,
                    encoded,
                    coder=coder,
                )

        return self.render_cached_pair(
            source,
            expected,
            key,
            render,
            retain=retain,
        )

    def render_cached_pair(
        self, source, expected, key, render, *, retain=None
    ):
        """Store an operation-qualified comparison in private cache."""
        checkpoint()
        source = Path(source)
        expected = tuple(expected)
        check_source(source, expected)

        if (
            len(key) != 64
            or any(c not in '0123456789abcdef' for c in key)
        ):
            raise ValueError("Invalid preview cache key")

        original_key = hashlib.sha256(os.fsencode(repr((
            str(source), expected, PREVIEW_SIZE.width(),
            PREVIEW_SIZE.height(), 'original-srgb-v1',
        )))).hexdigest()
        paths = (
            self.directory / f'{original_key}-original.png',
            self.directory / f'{key}-planned.png',
        )
        size_path = self.directory / f'{key}.size'

        cached_original = None
        valid_disk_original = False

        if paths[0].is_file():
            candidate = QImage(str(paths[0]))
            if not candidate.isNull():
                cached_original = candidate
                valid_disk_original = True

        if (cached_original is not None
                and paths[1].is_file()
                and size_path.is_file()):
            try:
                encoded_bytes = int(size_path.read_text())
            except (OSError, ValueError):
                encoded_bytes = 0

            if (
                encoded_bytes > 0
                and not QImage(str(paths[1])).isNull()
            ):
                checkpoint()
                check_source(source, expected)
                return tuple(map(str, paths)), encoded_bytes
        if (
            cached_original is None
            and self.original_cache is not None
        ):
            cached_original = self.original_cache.get(
                source, expected
            )

        with tempfile.TemporaryDirectory(prefix='render-', dir=self.directory) as folder:
            scratch = Path(folder)
            thumbnails, encoded_bytes = render(
                scratch, cached_original
            )
            pending = [
                (image, path)
                for index, (image, path) in enumerate(zip(thumbnails, paths))
                if index != 0 or not valid_disk_original
            ]
            saved = [scratch / path.name for _, path in pending]
            destinations = [path for _, path in pending]

            for (image, _), path in zip(pending, saved):
                if not image.save(str(path), 'PNG'):
                    raise ValueError('Cannot store compression preview thumbnail')
            saved_size = scratch / size_path.name
            saved_size.write_text(str(encoded_bytes))

            size = (
                sum(path.stat().st_size for path in saved)
                + saved_size.stat().st_size
            )

            previous_size = sum(
                path.stat().st_size for path in (*destinations, size_path)
                if path.is_file()
            )

            if self.total - previous_size + size > MAX_CACHE:
                checkpoint()
                check_source(source, expected)
                raise PreviewUnavailable(
                    'Compression preview cache is full. '
                    'Compression can still proceed.'
                )
            checkpoint()
            check_source(source, expected)
            for temporary, final in zip(saved, destinations):
                os.replace(temporary, final)
            os.replace(saved_size, size_path)
            self.total += size - previous_size

            if retain is not None:
                try:
                    retain(scratch / 'encoded')
                except OSError:
                    # Optional retention does not invalidate an
                    # otherwise successful display preview.
                    pass

        return tuple(map(str, paths)), encoded_bytes



def conversion_preview_pair(
    cache, entry, config, original_ready=None
):
    """Generate a bounded comparison, never a publication approval."""
    from kim_image_encoding import (
        encode_staged_conversion,
        format_class,
        jpeg_options,
        output_coder,
    )

    source = Path(entry['source'])
    expected = tuple(entry['identity'][:5])
    facts = entry.get('preview_source') or {}

    checkpoint()
    check_source(source, expected)

    original = (
        cache.original_cache.get(source, expected)
        if cache.original_cache is not None
        else _display_thumbnail(source)
    )

    if original_ready is not None:
        original_ready(original)

    if entry.get('status') != 'change':
        raise PreviewUnavailable(
            'No planned conversion for this image.'
        )

    source_format = format_class(
        str(facts.get('format', ''))
    )

    target_format = str(
        config.get('format', '')
    ).upper()

    ordinary_sources = {
        'JPEG', 'PNG', 'WEBP', 'AVIF',
        'BMP', 'GIF', 'TIFF', 'HEIC', 'JXL',
    }

    ordinary_targets = {
        'JPEG', 'JPG', 'JPE', 'JFIF',
        'PNG', 'WEBP', 'AVIF', 'BMP',
        'GIF', 'TIFF', 'TIF', 'HEIC',
        'HEIF', 'JXL', 'DIB',
    }

    if (
        entry.get('psd')
        or source_format not in ordinary_sources
        or target_format not in ordinary_targets
        or facts.get('frames') != 1
        or facts.get('animated')
        or config.get('bmp5') == 'true'
        or config.get('strip_metadata') == 'true'
    ):
        raise PreviewUnavailable(
            'Planned preview unavailable for this '
            'conversion path. Conversion can still proceed.'
        )

    width = facts.get('width')
    height = facts.get('height')

    if (
        not isinstance(width, int)
        or not isinstance(height, int)
        or width <= 0
        or height <= 0
        or expected[2] > MAX_INPUT
        or width > MAX_EDGE
        or height > MAX_EDGE
        or width * height > MAX_PIXELS
    ):
        raise PreviewUnavailable(
            'Image exceeds the planned preview resource limits. '
            'Conversion can still proceed.'
        )

    coder = output_coder(target_format)

    jpeg_flags = ()

    if format_class(target_format) == 'JPEG':
        jpeg_flags = tuple(jpeg_options(
            config.get('jpeg_scan', ''),
            optimize=(
                config.get('jpeg_optimize') == 'true'
            ),
        ))

    key = hashlib.sha256(
        os.fsencode(repr((
            'convert-comparison-v1',
            str(source.absolute()),
            expected,
            coder,
            jpeg_flags,
        )))
    ).hexdigest()

    def render(scratch, cached_original):
        encoded = scratch / 'encoded'

        env = {
            **os.environ,
            'MAGICK_TEMPORARY_PATH': str(scratch),
        }

        try:
            encode_staged_conversion(
                source,
                encoded,
                coder=coder,
                jpeg_flags=jpeg_flags,
                expected_identity=expected,
                limits=_LIMITS,
                timeout=30,
                env=env,
            )
        except subprocess.TimeoutExpired:
            raise PreviewUnavailable(
                'Conversion preview timed out. '
                'Conversion can still proceed.'
            ) from None

        checkpoint()

        planned = _display_thumbnail(encoded)

        if planned.isNull():
            raise PreviewUnavailable(
                'The encoded format cannot be displayed '
                'by the preview decoder.'
            )

        check_source(source, expected)

        return (
            (
                cached_original
                if cached_original is not None
                else original,
                planned,
            ),
            encoded.stat().st_size,
        )

    return cache.render_cached_pair(
        source,
        expected,
        key,
        render,
    )


from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QLabel,
)

from kim_image_cache import OriginalImageCache
from kim_photo_selection import ImageCanvas
from kim_process import inspection_context, ProcessCancelled


class ConvertComparisonWorker(QThread):
    original_ready = Signal(int, object)
    completed = Signal(int, object, str)

    def __init__(
        self, cache, entry, config, generation, parent
    ):
        super().__init__(parent)
        self.cache = cache
        self.entry = entry
        self.config = config
        self.generation = generation

    def run(self):
        with inspection_context(
            cancelled=self.isInterruptionRequested
        ):
            try:
                result = conversion_preview_pair(
                    self.cache,
                    self.entry,
                    self.config,
                    original_ready=lambda image:
                        self.original_ready.emit(
                            self.generation, image
                        ),
                )
            except ProcessCancelled:
                return
            except Exception as exc:
                if not self.isInterruptionRequested():
                    self.completed.emit(
                        self.generation,
                        None,
                        str(exc),
                    )
            else:
                if not self.isInterruptionRequested():
                    self.completed.emit(
                        self.generation,
                        result,
                        '',
                    )


class ConvertComparison(QWidget):
    """Demand-driven comparison using shared preview storage."""

    def __init__(self, table, parent=None, *, original_cache=None):
        super().__init__(parent)

        self.table = table
        self.worker = None
        self.requested = None
        self.generation = 0
        self.stopped = False

        self.workspace = tempfile.TemporaryDirectory(
            prefix='kimng-convert-preview-'
        )

        self.cache = PreviewCache(
            Path(self.workspace.name),
            original_cache=(
                original_cache
                if original_cache is not None
                else OriginalImageCache()
            ),
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        comparisons = QHBoxLayout()

        self.original = ImageCanvas(self)
        self.planned = ImageCanvas(self)

        for label, canvas in (
            ('Original', self.original),
            ('Planned', self.planned),
        ):
            column = QVBoxLayout()
            heading = QLabel(label)
            column.addWidget(heading)
            column.addWidget(canvas, 1)
            comparisons.addLayout(column, 1)

        layout.addLayout(comparisons, 1)

        self.summary = QLabel(
            'Select an image to compare.'
        )
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self.start_preview)

    def set_canvas(self, canvas, image=None, message=''):
        canvas.image = (
            image if image is not None else QImage()
        )
        canvas.message = message
        canvas.update()

    def clear_selection(self, message='Select an image'):
        self.generation += 1
        self.requested = None
        self.timer.stop()

        if self.worker is not None:
            self.worker.requestInterruption()

        self.set_canvas(self.original, message=message)
        self.set_canvas(self.planned, message=message)
        self.summary.clear()

    def select(self, entry, config):
        if self.stopped:
            return

        request = (
            dict(entry),
            dict(config),
        )

        if request == self.requested:
            return

        self.clear_selection()

        self.requested = request

        self.set_canvas(
            self.original,
            message='Loading original image…',
        )

        self.set_canvas(
            self.planned,
            message='Generating planned preview…',
        )

        self.summary.setText(
            Path(entry['source']).name
        )

        self.timer.start()

    def start_preview(self):
        if (
            self.stopped
            or self.worker is not None
            or self.requested is None
        ):
            return

        self.timer.stop()

        entry, config = self.requested

        worker = ConvertComparisonWorker(
            self.cache,
            entry,
            config,
            self.generation,
            self,
        )

        self.worker = worker

        worker.original_ready.connect(
            self.receive_original
        )
        worker.completed.connect(
            self.receive_result
        )
        worker.finished.connect(
            self.worker_finished
        )

        worker.start()

    def receive_original(self, generation, image):
        if (
            self.stopped
            or generation != self.generation
        ):
            return

        self.set_canvas(self.original, image)

    def receive_result(self, generation, result, error):
        if (
            self.stopped
            or generation != self.generation
        ):
            return

        if error or result is None:
            self.set_canvas(
                self.planned,
                message=(
                    error
                    or 'Planned preview unavailable'
                ),
            )

            self.summary.setText(
                'Preview unavailable. Review eligibility '
                'and final validation remain independent.'
            )

            return

        paths, encoded_bytes = result

        self.set_canvas(
            self.original,
            QImage(paths[0]),
        )

        self.set_canvas(
            self.planned,
            QImage(paths[1]),
        )

        entry, _ = self.requested

        original_bytes = int(entry['identity'][2])

        def display_size(value):
            if value >= 1024**2:
                return f'{value / 1024**2:.2f} MiB'

            return f'{value / 1024:.1f} KiB'

        self.summary.setText(
            f'Original: {display_size(original_bytes)}'
            f'    Planned preview: {display_size(encoded_bytes)}'
            '    Final size may vary.'
        )

    def worker_finished(self):
        worker = self.sender()

        if worker is not self.worker:
            return

        worker.wait()
        self.worker = None

        generation = worker.generation

        worker.deleteLater()

        if (
            not self.stopped
            and self.requested is not None
            and generation != self.generation
        ):
            self.start_preview()

    def shutdown(self):
        if self.stopped:
            return

        self.stopped = True
        self.timer.stop()
        self.requested = None

        if self.worker is not None:
            self.worker.requestInterruption()
            self.worker.wait()
            self.worker.deleteLater()
            self.worker = None

        self.cache.original_cache.clear()
        self.workspace.cleanup()
