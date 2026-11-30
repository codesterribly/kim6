"""Render an invocation-private comparison using the selected Compress encoder."""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from PySide6.QtCore import QSize
from PySide6.QtGui import QColorSpace

from kim_image_encoding import encoder_definition, jpeg_options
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
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_STAMP = re.compile(r'(\d+):(\d+):(\d+):(\d+):(.+ [+-]\d{4}):(.+ [+-]\d{4})')


class PreviewUnavailable(ValueError):
    """An otherwise eligible source exceeds the preview budget."""


@dataclass(frozen=True)
class CompressionOptions:
    jpeg_quality: int
    webp_quality: int
    avif_quality: int
    png_level: int
    jpeg_scan: str
    jpeg_optimize: bool

    @classmethod
    def from_args(cls, jpeg, webp, avif, png, scan, optimize):
        values = tuple(int(value) for value in (jpeg, webp, avif, png))
        if (not all(1 <= value <= 100 for value in values[:3]) or not 0 <= values[3] <= 9
                or scan not in ('Plane', 'None') or optimize not in ('true', 'false')):
            raise ValueError('Invalid compression preview settings')
        return cls(*values, scan, optimize == 'true')

    def flags(self, coder):
        if coder == 'JPEG':
            return jpeg_options(self.jpeg_scan, optimize=self.jpeg_optimize,
                                quality=self.jpeg_quality)
        if coder == 'PNG':
            return encoder_definition('png-compression', self.png_level)
        return ['-quality', str(self.webp_quality if coder == 'WEBP' else self.avif_quality)]


def source_token(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Compression preview needs an independent regular source file')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def planned_token(stamp):
    """Read the existing GNU stat review stamp without truncating nanoseconds."""
    match = _STAMP.fullmatch(stamp)
    if not match or match[1] != '1':
        raise ValueError('Compression review did not capture a regular source identity')

    def timestamp(value):
        first, fraction = value.split('.', 1)
        nanos, offset = fraction.split()
        if len(nanos) != 9 or not nanos.isdecimal():
            raise ValueError('Invalid timestamp in compression review')
        delta = datetime.fromisoformat(first + offset) - _EPOCH
        return (delta.days * 86400 + delta.seconds) * 10**9 + int(nanos)

    return (*map(int, match.groups()[1:4]), timestamp(match[5]), timestamp(match[6]))


def check_source(source, expected):
    if source_token(source.lstat()) != expected:
        raise ValueError('Source changed since compression was planned')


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


def _render(source, expected, options, scratch, original_ready=None):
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

        original = _display_thumbnail(source)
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
    """Only bounded thumbnails survive replanning within this invocation."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, exist_ok=True)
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
        paths = tuple(self.directory / f'{key}-{kind}.png' for kind in ('original', 'planned'))
        size_path = self.directory / f'{key}.size'

        if all(path.is_file() for path in paths) and size_path.is_file():
            try:
                encoded_bytes = int(size_path.read_text())
            except (OSError, ValueError):
                encoded_bytes = 0

            if encoded_bytes > 0:
                return tuple(map(str, paths)), encoded_bytes
        with tempfile.TemporaryDirectory(prefix='render-', dir=self.directory) as folder:
            scratch = Path(folder)
            thumbnails, encoded_bytes = _render(
                source, expected, options, scratch, original_ready
            )
            saved = [scratch / path.name for path in paths]
            for image, path in zip(thumbnails, saved):
                if not image.save(str(path), 'PNG'):
                    raise ValueError('Cannot store compression preview thumbnail')
            saved_size = scratch / size_path.name
            saved_size.write_text(str(encoded_bytes))

            size = (
                sum(path.stat().st_size for path in saved)
                + saved_size.stat().st_size
            )

            previous_size = sum(
                path.stat().st_size for path in (*paths, size_path)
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
            for temporary, final in zip(saved, paths):
                os.replace(temporary, final)
            os.replace(saved_size, size_path)
            self.total += size - previous_size

        return tuple(map(str, paths)), encoded_bytes
