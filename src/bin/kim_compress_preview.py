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
    CompressionOptions,
    artifact_key,
    check_source,
    planned_token,
    source_token,
)
from kim_photo_selection import read_thumbnail
from kim_process import checkpoint, has_apng_control_chunk, open_inspection_fd, run_process


MAX_PIXELS = 24_000_000
MAX_EDGE = 12000
MAX_INPUT = 128 * 1024**2
MAX_CACHE = 128 * 1024**2
PREVIEW_SIZE = QSize(640, 420)
_LIMITS = (
    '-limit', 'width', str(MAX_EDGE), '-limit', 'height', str(MAX_EDGE),
    '-limit', 'list-length', '2', '-limit', 'memory', '192MiB',
    '-limit', 'map', '256MiB', '-limit', 'disk', '384MiB', '-limit', 'thread', '2',
)
_FORMATS = ('JPEG', 'PNG', 'WEBP', 'AVIF')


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


def _tool(arguments, **kwargs):
    result = run_process(arguments, timeout=30, **kwargs)
    if result.returncode:
        message = result.stderr.decode(errors='replace').splitlines()
        raise ValueError(message[0] if message else 'Compression preview encoder failed')
    return result.stdout


def _render(source, expected, options, scratch, original_ready=None,
            cached_original=None):
    encoded = scratch / 'encoded'
    env = {**os.environ, 'MAGICK_TEMPORARY_PATH': str(scratch)}
    with os.fdopen(open_inspection_fd(source), 'rb') as stream:
        if source_token(os.fstat(stream.fileno())) != expected:
            raise ValueError('Source changed while opening the compression preview')
        # Inspect the format and dimensions before applying the
        # preview-specific width and height budget. The installed
        # ImageMagick security policy still applies.
        info = _tool(['identify', *_LIMITS[6:], '-regard-warnings', '-ping', '-format',
                      '%m %w %h %n\n', '-'], stdin=stream, env=env)
        fields = info.decode('ascii').strip().split()
        if len(fields) != 4 or fields[0] not in _FORMATS or fields[3] != '1':
            raise ValueError('Compression preview requires one JPEG, PNG, WebP or AVIF frame')
        coder, width, height, _ = fields
        width, height = int(width), int(height)

        if width <= 0 or height <= 0:
            raise ValueError('Invalid image dimensions')

        stream.seek(0)
        if coder == 'PNG' and has_apng_control_chunk(os.dup(stream.fileno())):
            raise ValueError('Animated PNG cannot be represented by a still compression preview')
        stream.seek(0)

        # Only a known preview-budget limitation may be waived.
        # Unsupported content, identity failures and other
        # inspection errors remain blocking conditions.
        if source_token(os.fstat(stream.fileno())) != expected:
            raise ValueError('Source changed during compression preview inspection')

        check_source(source, expected)
        checkpoint()

        if (
            expected[2] > MAX_INPUT
            or width > MAX_EDGE
            or height > MAX_EDGE
            or width * height > MAX_PIXELS
        ):
            raise PreviewUnavailable(
                'Image is too large for a compression preview. '
                'Compression can still proceed.'
            )

        original = (
            cached_original if cached_original is not None
            else _display_thumbnail(source)
        )
        check_source(source, expected)
        checkpoint()

        if original_ready is not None:
            original_ready(original)
        # Same coder, pixel dimensions, encoder flags and metadata selection as
        # Apply. Only the input transport and private output name differ.
        try:
            _tool(['magick', *_LIMITS, f'{coder}:-', '+profile', '!{icc,exif}',
                   '+set', 'comment', *options.flags(coder), f'{coder}:{encoded}'],
                  stdin=stream, env=env)
        except subprocess.TimeoutExpired:
            checkpoint()
            if source_token(os.fstat(stream.fileno())) != expected:
                raise ValueError('Source changed while rendering the compression preview')
            check_source(source, expected)
            raise PreviewUnavailable(
                'Compression preview timed out. Compression can still proceed.'
            ) from None
        if source_token(os.fstat(stream.fileno())) != expected:
            raise ValueError('Source changed while rendering the compression preview')
    checkpoint()
    if not encoded.is_file() or not encoded.stat().st_size:
        raise ValueError('Compression preview encoder returned no image')
    encoded_bytes = encoded.stat().st_size
    planned = _display_thumbnail(encoded)
    check_source(source, expected)
    return (original, planned), encoded_bytes


class PreviewCache:
    """Bounded thumbnails and optional encoded artifacts."""

    def __init__(self, directory, artifact_directory=None):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, exist_ok=True)
        self.artifacts = None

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

    def pair(self, source, expected, options):
        """Preserve the existing two-thumbnail interface."""
        paths, _ = self.pair_info(source, expected, options)
        return paths

    def pair_info(self, source, expected, options, original_ready=None):
        """Return thumbnail paths and measured scratch-encoded bytes."""
        checkpoint()
        source = Path(source)
        check_source(source, expected)
        key = hashlib.sha256(os.fsencode(repr((str(source), expected, options)))).hexdigest()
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
        if paths[0].is_file():
            candidate = QImage(str(paths[0]))
            if not candidate.isNull():
                cached_original = candidate

        if (cached_original is not None
                and paths[1].is_file()
                and size_path.is_file()):
            try:
                encoded_bytes = int(size_path.read_text())
            except (OSError, ValueError):
                encoded_bytes = 0

            if encoded_bytes > 0:
                return tuple(map(str, paths)), encoded_bytes
        with tempfile.TemporaryDirectory(prefix='render-', dir=self.directory) as folder:
            scratch = Path(folder)
            thumbnails, encoded_bytes = _render(
                source, expected, options, scratch, original_ready,
                cached_original=cached_original,
            )
            pending = [
                (image, path)
                for index, (image, path) in enumerate(zip(thumbnails, paths))
                if index != 0 or cached_original is None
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

            if self.artifacts is not None:
                try:
                    self.artifacts.retain(
                        source, expected, options,
                        scratch / 'encoded',
                    )
                except OSError:
                    # Retention is optional. A storage failure must
                    # not invalidate an otherwise successful preview.
                    pass

        return tuple(map(str, paths)), encoded_bytes
