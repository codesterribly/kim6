"""Reviewed, create-only favicon and application icon sets.

Call plan(), review its immutable inventory, then call execute() with approve().
The caller may supply KIMng's inspection_context for progress and cancellation.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
from html.parser import HTMLParser
import json
import logging
import math
import os
import posixpath
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import zipfile

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter

from kim_image_encoding import FormatRegistry, canonical_file_type
import kim_icon_formats as formats
import kim_icon_svg as svg
import kim_recipe_image as image
from kim_process import checkpoint, open_inspection_fd, run_process, stage
from kim_psd_source import LIMITS, source_session
from kim_recipe_core import component, directory_binding, source_identity
from kim_process import _open_directory_chain, rename_no_replace

WEBSITE_SIZES = (16, 32, 96)
LINUX_SIZES = (16, 22, 24, 32, 48, 64, 128, 256, 512)
WINDOWS_SIZES = (16, 24, 32, 48, 64, 72, 96, 128, 256)
ALIGNMENTS = ('start', 'center', 'end')
FILTERS = {'automatic': '', 'lanczos': 'Lanczos', 'bicubic': 'Catrom',
           'nearest': 'Point'}
SOURCE_LIMIT = 256 * 1024 * 1024
PIXEL_LIMIT = 40_000_000
MAX_RENDER_PIXELS = 32 * 1024 * 1024


@dataclass(frozen=True)
class Settings:
    platforms: tuple[str, ...] = ('website',)
    icon_name: str = 'icon'
    fit: str = 'fit'
    align_x: str = 'center'
    align_y: str = 'center'
    padding: int = 0
    background: str = 'transparent'
    filter: str = 'automatic'
    allow_enlarge: bool = True
    ico_mode: str = 'standard'
    website_svg: bool = False
    html: bool = False
    linux_hicolor: bool = False
    linux_svg: bool = False
    maskable: bool = False
    maskable_background: str = '#ffffff'
    manifest: bool = False
    touch_background: str = '#ffffff'
    custom_png: tuple[tuple[int, int], ...] = ()
    custom_ico: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Render:
    width: int
    height: int
    fit: str
    align_x: str
    align_y: str
    padding: int
    background: str
    maskable: bool


@dataclass(frozen=True)
class Output:
    path: str
    kind: str
    renders: tuple[Render, ...] = ()
    representations: tuple[bytes, ...] = ()


@dataclass(frozen=True)
class Source:
    path: Path
    identity: tuple
    kind: str
    width: int | float
    height: int | float
    vector: svg.Svg | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Plan:
    source: Source
    settings: Settings
    destination: Path
    publication: str
    parent_binding: tuple
    outputs: tuple[Output, ...]
    warnings: tuple[str, ...]
    blocked: tuple[str, ...]
    capabilities: tuple[str, ...]

    @property
    def inventory(self):
        return tuple(output.path for output in self.outputs)


@dataclass(frozen=True)
class Approval:
    plan: Plan


MAX_REUSED_RENDERS = 32
MAX_REUSED_RENDER_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class _RetainedRender:
    render: Render
    data: bytes
    sha256: str


@dataclass(frozen=True)
class _ReviewedRenders:
    plan: Plan
    entries: tuple[_RetainedRender, ...]


def retain_reviewed_renders(reviewed, images):
    """Capture trusted in-process preview PNGs for this exact plan.

    Only already rendered output representations are eligible.
    This is not an approval or an external artifact import API.
    """
    if not isinstance(reviewed, Plan):
        raise ValueError('Expected an icon output plan')

    checkpoint()
    verify_source(reviewed.source)

    available = tuple(dict.fromkeys(
        render
        for output in reviewed.outputs
        for render in output.renders
    ))

    entries = []
    total = 0

    for render in available:
        checkpoint()

        data = images.get(render)

        if data is None:
            continue

        if type(data) is not bytes or not data:
            raise ValueError('Invalid retained icon preview')

        if (
            len(entries) >= MAX_REUSED_RENDERS
            or total + len(data) > MAX_REUSED_RENDER_BYTES
        ):
            continue

        entries.append(_RetainedRender(
            render,
            data,
            hashlib.sha256(data).hexdigest(),
        ))

        total += len(data)

    verify_source(reviewed.source)

    return _ReviewedRenders(reviewed, tuple(entries))


def _qualified_reuse(reviewed, retained):
    """Validate the immutable snapshot before using any cached PNG."""
    if retained is None:
        return {}

    if (
        not isinstance(retained, _ReviewedRenders)
        or retained.plan is not reviewed
        or type(retained.entries) is not tuple
        or len(retained.entries) > MAX_REUSED_RENDERS
    ):
        raise ValueError('Retained renders do not match the reviewed icon plan')

    available = {
        render
        for output in reviewed.outputs
        for render in output.renders
    }

    result = {}
    total = 0

    for entry in retained.entries:
        checkpoint()

        if (
            not isinstance(entry, _RetainedRender)
            or entry.render not in available
            or entry.render in result
            or type(entry.data) is not bytes
            or not entry.data
        ):
            raise ValueError('Invalid retained icon representation')

        total += len(entry.data)

        if total > MAX_REUSED_RENDER_BYTES:
            raise ValueError('Retained icon render budget exceeded')

        if hashlib.sha256(entry.data).hexdigest() != entry.sha256:
            raise ValueError('Retained icon render checksum mismatch')

        # Full PNG validation remains in the common generation
        # path, immediately before the payload becomes an asset.
        result[entry.render] = entry.data

    return result


def _png(stem, sizes, *, background=None, maskable=False):
    return [(f'{stem}-{size}.png', 'png', ((size, size),), background, maskable)
            for size in sizes]


def _squares(sizes):
    return tuple((size, size) for size in sizes)


def _website(s):
    yield 'favicon.ico', 'ico', _squares(WEBSITE_SIZES), None, False
    yield from _png('favicon', WEBSITE_SIZES)
    if s.website_svg:
        yield 'favicon.svg', 'svg', (), None, False
    if s.html:
        yield 'icons.html', 'html', (), None, False


def _linux(s):
    for size in LINUX_SIZES:
        folder = f'hicolor/{size}x{size}/apps/' if s.linux_hicolor else ''
        name = f'{s.icon_name}.png' if folder else f'{s.icon_name}-{size}.png'
        yield folder + name, 'png', ((size, size),), None, False
    if s.linux_svg:
        folder = 'hicolor/scalable/apps/' if s.linux_hicolor else ''
        yield f'{folder}{s.icon_name}.svg', 'svg', (), None, False


def _pwa(s):
    yield from _png('pwa', (192, 512))
    if s.maskable:
        yield from _png('pwa-maskable', (192, 512), background=s.maskable_background,
                        maskable=True)
    if s.manifest:
        yield 'site.webmanifest', 'manifest', (), None, False


def _custom(s):
    for width, height in s.custom_png:
        yield f'{s.icon_name}-{width}x{height}.png', 'png', ((width, height),), None, False
    if s.custom_ico:
        yield f'{s.icon_name}-custom.ico', 'ico', s.custom_ico, None, False


PLATFORMS = {
    'website': _website, 'linux': _linux, 'pwa': _pwa, 'custom': _custom,
    'windows': lambda s: [(f'{s.icon_name}-windows.ico', 'ico', _squares(WINDOWS_SIZES), None, False)],
    'macos': lambda s: [(f'{s.icon_name}.icns', 'icns',
                         _squares(size for _, size in formats.ICNS_TYPES), None, False)],
    'apple-touch': lambda s: [('apple-touch-icon.png', 'png', ((180, 180),),
                              s.touch_background, False)],
}


def _color(value, *, transparent=False):
    if transparent and value == 'transparent':
        return
    if not isinstance(value, str) or not re.fullmatch(r'#[0-9A-Fa-f]{6}', value):
        raise ValueError('Background must be a solid #RRGGBB color or supported transparency')


def _sizes(values, maximum):
    if not isinstance(values, tuple) or len(values) > 24:
        raise ValueError('Choose up to 24 immutable custom dimensions per format')
    seen = set()
    for pair in values:
        if (not isinstance(pair, tuple) or len(pair) != 2
                or any(type(n) is not int or not 1 <= n <= maximum for n in pair)
                or pair in seen):
            raise ValueError('Custom dimensions must be unique positive integers within the format limit')
        seen.add(pair)


def _outputs(settings):
    s = settings
    if (not isinstance(s, Settings) or not isinstance(s.platforms, tuple)
            or not s.platforms or any(not isinstance(p, str) or p not in PLATFORMS for p in s.platforms)
            or len(set(s.platforms)) != len(s.platforms)):
        raise ValueError('Select one or more distinct icon platforms')
    if not isinstance(s.icon_name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', s.icon_name):
        raise ValueError('Icon name must be a portable filename stem')
    if s.icon_name.split('.')[0].upper() in {
        'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)),
        *(f'LPT{i}' for i in range(1, 10)),
    } or s.icon_name.endswith('.'):
        raise ValueError('Icon name is reserved on a target platform')
    if (s.fit not in ('fit', 'fill', 'stretch') or s.align_x not in ALIGNMENTS
            or s.align_y not in ALIGNMENTS or s.filter not in FILTERS
            or s.ico_mode not in ('standard', 'legacy', 'compact')
            or type(s.padding) is not int or not 0 <= s.padding <= 45):
        raise ValueError('Invalid icon rendering settings')
    for value in (s.allow_enlarge, s.website_svg, s.html, s.linux_hicolor,
                  s.linux_svg, s.maskable, s.manifest):
        if type(value) is not bool:
            raise ValueError('Icon options must be Boolean')
    _color(s.background, transparent=True)
    _color(s.maskable_background)
    _color(s.touch_background)
    _sizes(s.custom_png, 2048)
    _sizes(s.custom_ico, 256)
    options = {'website': s.website_svg or s.html, 'linux': s.linux_hicolor or s.linux_svg,
               'pwa': s.maskable or s.manifest, 'custom': s.custom_png or s.custom_ico}
    if any(active and name not in s.platforms for name, active in options.items()):
        raise ValueError('Enable the platform for its selected options')
    if 'custom' in s.platforms and not options['custom']:
        raise ValueError('Select at least one custom image size')

    outputs = []
    seen = set()
    for platform in s.platforms:
        for name, kind, sizes, bg, maskable in PLATFORMS[platform](s):
            name = platform + '/' + name
            _safe_path(name)
            if name.casefold() in seen:
                raise ValueError(f'Duplicate output filename: {name}')
            seen.add(name.casefold())
            renders = tuple(Render(w, h, 'fit' if maskable else s.fit,
                                   'center' if maskable else s.align_x,
                                   'center' if maskable else s.align_y, s.padding,
                                   (bg or s.background).lower(), maskable) for w, h in sizes)
            types = tuple(tag for tag, _ in formats.ICNS_TYPES) if kind == 'icns' else ()
            outputs.append(Output(name, kind, renders, types))
    keys = {item for output in outputs for item in output.renders}
    if sum(item.width * item.height for item in keys) > MAX_RENDER_PIXELS:
        raise ValueError('Requested icon render inventory exceeds the pixel budget')
    return tuple(outputs)


def _safe_path(name):
    path = PurePosixPath(name)
    if path.is_absolute() or path.as_posix() != name or not path.parts:
        raise ValueError('Expected a portable relative icon filename')
    for leaf in path.parts:
        component(leaf)


def _stamp(info):
    return (*source_identity(info), info.st_atime_ns, info.st_mode)


@contextmanager
def _source_fd(path, expected=None, *, check_on_exit=True):
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise ValueError('Select one independent regular source image')
    fd = open_inspection_fd(path)
    try:
        stamp = _stamp(before)
        if _stamp(os.fstat(fd)) != stamp or (expected is not None and stamp != expected):
            raise ValueError('Source changed after inspection or approval')
        yield fd, stamp
        if check_on_exit:
            _assert_source(path, fd, stamp)
    finally:
        os.close(fd)


def _assert_source(path, fd, stamp):
    if _stamp(os.fstat(fd)) != stamp or _stamp(path.lstat()) != stamp:
        raise ValueError('Source changed during icon generation')


def _inspect(path, fd, stamp):
    if stamp[2] > SOURCE_LIMIT or stamp[2] == 0:
        raise ValueError('Icon source is empty or exceeds 256 MiB')
    prefix = os.pread(fd, min(stamp[2], 4096), 0)
    xml_prefix = prefix.removeprefix(b'\xef\xbb\xbf').lstrip()
    if path.suffix.lower() == '.svg' or xml_prefix.startswith(b'<'):
        return _vector_source(path, stamp, fd)
    info, kind, width, height = image.inspect_open_path(path, fd)
    if info.get('FileType') != 'PSD' and canonical_file_type(info['FileType']).lower() != kind:
        raise ValueError('Image readers disagree on the source format')
    if not (0 < width <= 16384 and 0 < height <= 16384 and width * height <= PIXEL_LIMIT):
        raise ValueError('Raster source dimensions exceed the icon safety limit')
    if info.get('Orientation') in (5, 6, 7, 8):
        width, height = height, width
    return Source(path, stamp, kind, width, height)


def _vector_source(path, stamp, fd):
    stage('Qualifying the SVG artwork')
    vector = svg.qualify(os.pread(fd, min(stamp[2], svg.LIMIT + 1), 0))
    return Source(path, stamp, 'svg', vector.width, vector.height, vector)


def svg_thumbnail(path, size):
    """Protected, cancellable thumbnail for the shared image picker."""
    from kim_preview import identity

    path = Path(path)
    before = identity(path)
    with _source_fd(path) as (fd, stamp):
        source = _vector_source(path, stamp, fd)
        original = _original_render(source, min(size.width(), size.height()))
        data = _render_vectors(source, (original,))[original]
    if identity(path) != before:
        raise ValueError('Source changed while rendering the SVG thumbnail')
    return formats.decoded_image(data, b'png'), before


def _destination(source, destination, publication):
    if publication not in ('folder', 'zip'):
        raise ValueError('Choose folder or ZIP publication')
    suffix = '.zip' if publication == 'zip' else ''
    raw = Path(destination) if destination is not None else source.with_name(source.stem + '_icons' + suffix)
    if not raw.name or '..' in raw.parts or '\\' in str(raw):
        raise ValueError('Choose a named icon destination without traversal')
    component(raw.name)
    if publication == 'zip' and raw.suffix.lower() != '.zip':
        raise ValueError('Choose a .zip archive destination')
    # Resolve existing directory aliases before binding the destination.
    # Do not resolve the final filename: existing targets, including
    # symbolic links, must remain subject to create-only collision checks.
    absolute = raw.absolute()

    try:
        parent = absolute.parent.resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise ValueError(
            'The destination parent must already exist'
        ) from exc

    if not parent.is_dir():
        raise ValueError('Choose an existing destination directory')

    return parent / absolute.name


def _runtime(source, outputs, settings):
    kinds = {output.kind for output in outputs}
    needed = {'Qt PNG', 'atomic no-replace publication'}
    blocked = []
    magick_writers = set()
    if source.kind != 'svg':
        magick_writers.add('PNG')
    if 'ico' in kinds and settings.ico_mode != 'compact':
        magick_writers.add('ICO')
        needed.add('ImageMagick ICO writer')
    if magick_writers:
        needed.add('magick')
    if source.kind != 'svg':
        needed |= {'exiftool', 'sRGB ICC profile'}
    if source.kind == 'svg':
        needed.add(source.vector.backend)
        if not svg.advanced_available(source.vector):
            blocked.append('Isolated resvg is unavailable. Check KIMng dependencies.')
    if 'ico' in kinds:
        needed.add('Qt ICO')
    if 'icns' in kinds:
        needed.add('Qt ICNS')
    available = {bytes(fmt).decode('ascii', 'replace').upper()
                 for fmt in QImageReader.supportedImageFormats()}
    for requirement in ('PNG', 'ICO', 'ICNS'):
        if f'Qt {requirement}' in needed and requirement not in available:
            blocked.append(f'Qt {requirement} decoder is unavailable')
    if source.kind != 'svg':
        try:
            image.srgb_profile()
        except ValueError as exc:
            blocked.append(str(exc))
    if magick_writers and not shutil.which('magick'):
        blocked.append('ImageMagick is unavailable')
    elif magick_writers:
        result = run_process(['magick', '-list', 'format'], text=True, timeout=15)
        registry = FormatRegistry.parse(result.stdout if result.returncode == 0 else '')
        blocked.extend(f'ImageMagick {name} writer is unavailable'
                       for name in sorted(magick_writers) if not registry.supports(name, "write"))
    return tuple(sorted(needed)), tuple(blocked)


def _inner(render):
    width, height = render.width, render.height
    padding = render.padding / 100
    if render.maskable:
        # Inset for rounding and filtering at the boundary of the safe circle.
        return max(1, int(width * min(1 - 2 * padding, .8 / math.sqrt(2))) - 2), max(
            1, int(height * min(1 - 2 * padding, .8 / math.sqrt(2))) - 2)
    return max(1, width - 2 * round(width * padding)), max(1, height - 2 * round(height * padding))


def _scale(source, render, allow):
    w, h = _inner(render)
    sx, sy = w / source.width, h / source.height
    if render.fit != 'stretch':
        sx = sy = (min if render.fit == 'fit' else max)(sx, sy)
    if not allow:
        sx, sy = min(1, sx), min(1, sy)
    return max(1, round(source.width * sx)), max(1, round(source.height * sy))


def _source_path(source):
    path = Path(source).absolute()
    if '..' in path.parts or '\n' in str(path) or '\r' in str(path):
        raise ValueError('Choose a source path without traversal or line breaks')
    return path


def inspect_source(source, *, inspected=None):
    """Qualify a single still image or SVG through the protected source reader."""
    path = _source_path(source)
    with source_session(), _source_fd(path) as (fd, stamp):
        if isinstance(inspected, Source) and inspected.path == path and inspected.identity == stamp:
            return inspected
        return _inspect(path, fd, stamp)


def verify_source(source):
    """Confirm a previously qualified source still owns the protected identity."""
    with _source_fd(source.path, source.identity):
        pass


def plan(source, settings=Settings(), destination=None, *, publication='folder', inspected=None):
    """Inspect one source and return an immutable plan without creating output."""
    outputs = _outputs(settings)
    path = _source_path(source)
    target = _destination(path, destination, publication)
    binding = directory_binding(target.parent)
    if None in binding:
        raise ValueError('The destination parent must already exist')
    if target == path or target in path.parents or path in target.parents:
        raise ValueError('The icon destination must be separate from the source')
    if os.path.lexists(target):
        raise FileExistsError(f'Icon destination already exists: {target}')
    source = inspect_source(path, inspected=inspected)
    outputs, warning = _available_outputs(source, settings, outputs)
    capabilities, blocked = _runtime(source, outputs, settings)
    warnings = [warning] if warning else []
    if source.kind != 'svg':
        sizes = {f'{r.width}×{r.height}' for out in outputs for r in out.renders
                 if any(a > b for a, b in zip(_scale(source, r, True), (source.width, source.height)))}
        if sizes:
            behavior = 'These sizes require raster enlargement: ' if settings.allow_enlarge else (
                'Enlargement is disabled and these canvases may have extra background: ')
            warnings.append(behavior + ', '.join(sorted(sizes)))
    return Plan(source, settings, target, publication, binding, outputs, tuple(warnings), blocked, capabilities)


def svg_export_reason(source, settings):
    if source.kind != 'svg':
        return 'SVG export requires vector artwork.'
    if source.vector.passthrough is None:
        return 'This artwork can be rendered to pixels, but is outside the safe SVG export subset.'
    if (source.width != source.height or settings.fit != 'fit' or settings.padding or
            settings.background != 'transparent' or
            (settings.align_x, settings.align_y) != ('center', 'center')):
        return 'SVG export requires square artwork with centered Fit, zero padding and a transparent background.'
    return ''


def _available_outputs(source, settings, outputs=None):
    outputs = _outputs(settings) if outputs is None else outputs
    if any(output.kind == 'svg' for output in outputs):
        reason = svg_export_reason(source, settings)
        if reason:
            return tuple(output for output in outputs if output.kind != 'svg'), 'SVG export omitted. ' + reason
    return outputs, ''


def approve(reviewed):
    """Bind execution to this exact plan, including settings and destination."""
    if reviewed.blocked:
        raise ValueError(' '.join(reviewed.blocked))
    return Approval(reviewed)


def _offset(space, alignment):
    return (0, space // 2, space)[ALIGNMENTS.index(alignment)]


def _magick(args):
    result = run_process(['magick', *LIMITS, '-regard-warnings', *args], timeout=45)
    if result.returncode or result.stderr:
        raise ValueError('ImageMagick icon processing failed: ' + result.stderr.decode(errors='replace').strip())
    return result.stdout


def _prepare_raster(source, fd, path):
    profile = image.srgb_profile()
    space = image.run(['magick', 'identify', *LIMITS, '-ping', '-format', '%[colorspace]',
                       image.magick_input(source.kind)], source=source.path, fd=fd).casefold()
    if 'cmyk' in space:
        icc = image.run(['exiftool', '-s3', '-ICC_Profile:ProfileFileSignature', '-'],
                        source=source.path, fd=fd)
        if not icc.strip():
            raise ValueError('Unprofiled CMYK source has unknown colors')
    image.run(['magick', *LIMITS, '-regard-warnings', image.magick_input(source.kind),
               '-auto-orient', '-profile', profile, '-colorspace', 'sRGB',
               '-strip', 'PNG32:' + str(path)], source=source.path, fd=fd)



def _native_icon_raster(source, fd, *, edge=None):
    """Decode ordinary icon artwork without a photographic pipeline."""
    from PySide6.QtCore import QByteArray, QFile, QIODevice, QSize
    from PySide6.QtGui import QColorSpace, QImageReader

    if source.kind not in ('jpeg', 'png', 'webp', 'bmp'):
        return None

    checkpoint()

    os.lseek(fd, 0, os.SEEK_SET)
    device = QFile()

    if not device.open(fd, QIODevice.OpenModeFlag.ReadOnly):
        return None

    try:
        reader = QImageReader(
            device, QByteArray(source.kind.encode('ascii'))
        )
        reader.setAutoDetectImageFormat(False)
        reader.setAutoTransform(True)

        dimensions = reader.size()

        if not dimensions.isValid():
            return None

        # Keep bounded decoding. Unusually large artwork retains
        # the existing resource-limited ImageMagick path.
        if (
            dimensions.width() * dimensions.height() > 64_000_000
            or max(dimensions.width(), dimensions.height()) > 16384
        ):
            return None

        # Scaling during decoding is particularly useful for JPEG.
        if edge is not None:
            requested = dimensions.scaled(
                QSize(edge, edge),
                Qt.AspectRatioMode.KeepAspectRatio,
            )
            if (
                requested.width() < dimensions.width()
                or requested.height() < dimensions.height()
            ):
                reader.setScaledSize(requested)

        artwork = reader.read()

        if artwork.isNull():
            return None

        # Preserve visual colors without separately inspecting ICC
        # metadata. Untagged RGB images require no transformation.
        profile = artwork.colorSpace()
        srgb = QColorSpace(QColorSpace.NamedColorSpace.SRgb)

        if artwork.format() == getattr(
            QImage.Format, 'Format_CMYK8888', None
        ) and not profile.isValid():
            return None

        if profile.isValid() and profile != srgb:
            artwork.convertToColorSpace(srgb)

        artwork = artwork.convertToFormat(
            QImage.Format.Format_ARGB32_Premultiplied
        )

        if artwork.isNull():
            return None

        checkpoint()
        return artwork

    finally:
        device.close()



def _prepare_icon_asset(source, fd, settings, fallback_path):
    """Prepare icon pixels once; avoid disk intermediates when possible."""
    if not FILTERS[settings.filter]:
        artwork = _native_icon_raster(source, fd)
        if artwork is not None:
            return artwork

    _prepare_raster(source, fd, fallback_path)
    return fallback_path


def _render(source, asset, settings, render):
    (left, top, w, h), (px, py, sw, sh) = _placement(source, render, settings.allow_enlarge)

    x, y = px - left, py - top
    canvas = QImage(render.width, render.height, QImage.Format.Format_ARGB32_Premultiplied)
    if canvas.isNull():
        raise ValueError('Cannot allocate icon canvas')
    canvas.fill(Qt.GlobalColor.transparent if render.background == 'transparent' else QColor(render.background))
    painter = QPainter(canvas)
    try:
        painter.setClipRect(QRect(left, top, w, h))
        if isinstance(asset, QImage):
            painter.setRenderHint(
                QPainter.RenderHint.SmoothPixmapTransform, True
            )

            # Draw directly from the prepared pixels. The existing
            # clip rectangle implements Fill without allocating
            # an oversized intermediate image.
            painter.drawImage(
                QRectF(px, py, sw, sh),
                asset,
                QRectF(0, 0, asset.width(), asset.height()),
            )

        elif source.kind != 'svg':
            args = [str(asset)]
            dw, dh = sw, sh
            # Bound unusually wide/tall Fill intermediates before resampling.
            if max(sw, sh) > 8192 or sw * sh > 8_000_000:
                crop_width = min(source.width, max(1, math.ceil(w * source.width / sw)))
                crop_height = min(source.height, max(1, math.ceil(h * source.height / sh)))
                crop_x = _offset(source.width - crop_width, render.align_x)
                crop_y = _offset(source.height - crop_height, render.align_y)
                args += ['-crop', f'{crop_width}x{crop_height}+{crop_x}+{crop_y}', '+repage']
                dw, dh = round(sw * crop_width / source.width), round(sh * crop_height / source.height)
                x, y = _offset(w - dw, render.align_x), _offset(h - dh, render.align_y)
            filt = FILTERS[settings.filter]
            if filt:
                args += ['-filter', filt]
            data = _magick([*args, '-resize', f'{dw}x{dh}!', '-strip', 'PNG32:-'])
            art = formats.decoded_image(data, b'png')
            if (art.width(), art.height()) != (dw, dh):
                raise ValueError('Raster renderer returned unexpected dimensions')
            painter.drawImage(left + x, top + y, art)
    finally:
        painter.end()
    return formats.encode_png(canvas)


def _placement(source, render, allow):
    w, h = _inner(render)
    sw, sh = _scale(source, render, allow or source.kind == 'svg')
    left, top = (render.width - w) // 2, (render.height - h) // 2
    return ((left, top, w, h),
            (left + _offset(w - sw, render.align_x), top + _offset(h - sh, render.align_y), sw, sh))


def preview_pixel_key(source, settings, render):
    """Identify pixels within one qualified source and renderer session."""
    if render is None:
        render = _original_render(source, 256)
    geometry = _placement(source, render, settings.allow_enlarge)
    output = (render.width, render.height, render.background, geometry)
    if source.kind == 'svg':
        return output
    # Large raster intermediates may crop with the original alignment options.
    _, (_, _, width, height) = geometry
    crop_alignment = ((render.align_x, render.align_y)
                      if max(width, height) > 8192 or width * height > 8_000_000 else ())
    return (*output, settings.filter, *crop_alignment)


def _original_render(source, edge):
    ratio = min(1, edge / max(source.width, source.height))
    return Render(max(1, round(source.width * ratio)), max(1, round(source.height * ratio)),
                  'fit', 'center', 'center', 0, 'transparent', False)


def _render_vectors(source, renders, *, received=None):
    vector = source.vector
    if vector is None:
        raise ValueError('Missing qualified SVG data')
    unique = tuple(dict.fromkeys(renders))
    if not unique:
        return {}
    result = {}

    def save(r, data):
        formats.png_image(data, r.width, r.height, opaque=r.background != 'transparent')
        result[r] = data
        if received is not None:
            received(r, data)

    jobs = []
    for r in unique:
        bounds, placement = _placement(source, r, True)
        color = QColor(r.background)
        rgb = None if r.background == 'transparent' else [color.redF(), color.greenF(), color.blueF()]
        jobs.append((r.width, r.height, bounds, (*placement, source.width, source.height), rgb))

    def consume(index, payload):
        r = unique[index]
        stage(f'Checking {r.width}x{r.height} rendered SVG')
        decoded = formats.decoded_image(payload, b'png')
        if (decoded.width(), decoded.height()) != (r.width, r.height):
            raise ValueError('SVG renderer returned unexpected dimensions')
        save(r, formats.encode_png(decoded))

    svg.render_batch(vector, jobs, consume)
    return result



def conversion_raster(path, fd):
    """Prepare a native-size raster from a protected static SVG."""
    path = Path(path)
    stamp = _stamp(os.fstat(fd))

    _assert_source(path, fd, stamp)

    source = _vector_source(path, stamp, fd)

    width = max(1, round(source.width))
    height = max(1, round(source.height))

    if max(width, height) > 2048:
        raise ValueError(
            'SVG conversion exceeds the current 2048-pixel '
            'renderer limit. The image will not be downscaled.'
        )

    # Refuse metadata that cannot yet be transferred safely.
    os.lseek(fd, 0, os.SEEK_SET)

    result = run_process(
        [
            'exiftool', '-json', '-G1',
            '-ICC_Profile:all',
            '-EXIF:all', '-IPTC:all', '-XMP:all', '-',
        ],
        stdin=fd,
        text=True,
        timeout=30,
    )

    if result.returncode:
        raise ValueError(
            'Cannot safely inspect SVG metadata.'
        )

    try:
        metadata = json.loads(result.stdout)[0]
    except (ValueError, IndexError, TypeError):
        raise ValueError(
            'Cannot interpret SVG metadata.'
        ) from None

    if 'ExifTool:Error' in metadata:
        raise ValueError('Cannot safely inspect SVG metadata.')

    if any(
        key.startswith((
            'XMP', 'IPTC:', 'EXIF:', 'IFD0:',
            'ExifIFD:', 'GPS:', 'InteropIFD:',
            'ICC_Profile:', 'ICC-header:',
        ))
        and value not in (None, '', [], {})
        for key, value in metadata.items()
    ):
        raise ValueError(
            'SVG metadata preservation is not yet supported '
            'by the raster conversion adapter.'
        )

    variant = Render(
        width, height, 'fit', 'center', 'center',
        0, 'transparent', False,
    )

    checkpoint()

    try:
        payload = _render_vectors(
            source, (variant,)
        )[variant]
    except (ValueError, OSError) as exc:
        raise ValueError(
            'The qualified SVG could not be rendered safely.'
        ) from exc

    checkpoint()
    _assert_source(path, fd, stamp)

    return width, height, payload


def _manifest(outputs):
    icons = []
    for output in outputs:
        if output.kind == 'png' and output.path.startswith('pwa/pwa-'):
            render = output.renders[0]
            # Linux/custom filenames can use the same prefix. Only the exact
            # PWA definitions are eligible for a web declaration.
            purpose = 'maskable' if render.maskable else 'any'
            stem = 'pwa-maskable' if render.maskable else 'pwa'
            if render.width not in (192, 512) or output.path != f'pwa/{stem}-{render.width}.png':
                continue
            icons.append({'src': PurePosixPath(output.path).name, 'sizes': f'{render.width}x{render.height}',
                          'type': 'image/png', 'purpose': purpose})
    return {'icons': icons}


def _html(outputs):
    for node in outputs:
        if node.path == 'website/favicon.ico':
            yield ('icon', node.path, '')
        elif node.path == 'website/favicon.svg':
            yield ('icon', node.path, 'any')
        elif node.path in {f'website/favicon-{size}.png' for size in WEBSITE_SIZES}:
            render = node.renders[0]
            yield ('icon', node.path, f'{render.width}x{render.height}')
        elif node.path == 'apple-touch/apple-touch-icon.png':
            yield ('apple-touch-icon', node.path, '180x180')
        elif node.kind == 'manifest':
            yield ('manifest', node.path, '')


class _Declarations(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.references = []

    def handle_starttag(self, tag, attrs):
        if tag != 'link' or len(attrs) != len(dict(attrs)):
            raise ValueError('Invalid generated icon declaration')
        attributes = dict(attrs)
        self.references.append((attributes['rel'], attributes['href'], attributes.get('sizes', '')))


def _declaration(output, outputs):
    inventory = {item.path for item in outputs}
    parent = posixpath.dirname(output.path)
    if output.kind == 'manifest':
        manifest = _manifest(outputs)
        data = (json.dumps(manifest, indent=2) + '\n').encode()
        paths = [item['src'] for item in json.loads(data)['icons']]
    else:
        expected = [
            (rel, posixpath.relpath(name, parent), sizes)
            for rel, name, sizes in _html(outputs)
        ]
        lines = []
        for rel, name, sizes in expected:
            size_attribute = f' sizes="{sizes}"' if sizes else ''
            lines.append(f'<link rel="{rel}" href="{name}"{size_attribute}>')
        data = ('\n'.join(lines) + '\n').encode()
        parser = _Declarations()
        parser.feed(data.decode())
        parser.close()
        if parser.references != expected:
            raise ValueError('Generated HTML declarations failed validation')
        paths = [row[1] for row in parser.references]
    paths = [
        posixpath.normpath(posixpath.join(parent, path))
        for path in paths
    ]
    if not paths or len(paths) != len(set(paths)) or any(path not in inventory for path in paths):
        raise ValueError('Icon declaration references a missing or duplicate output')
    return data


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return hashlib.sha256(data).hexdigest()


def artwork_preview_render(settings):
    """Display-only artwork canvas, not a publication output."""
    return Render(
        width=512,
        height=512,
        fit=settings.fit,
        align_x=settings.align_x,
        align_y=settings.align_y,
        padding=settings.padding,
        background=settings.background.lower(),
        maskable=False,
    )

def preview(reviewed, renders=None):
    """Return validated PNG previews without publishing an icon set.

    The requested renders must belong to the supplied immutable plan.
    Source preparation and rendering use the same pipeline as execution.
    Destination paths are not opened or created.
    """
    if not isinstance(reviewed, Plan):
        raise ValueError('Expected an icon output plan')

    if reviewed.outputs != _available_outputs(reviewed.source, reviewed.settings)[0]:
        raise ValueError('Invalid icon preview inventory')

    available = tuple(dict.fromkeys(
        render
        for output in reviewed.outputs
        for render in output.renders
    ))

    selected = available if renders is None else tuple(renders)

    permitted = set(available) | {artwork_preview_render(reviewed.settings)}
    if any(render not in permitted for render in selected):
        raise ValueError('Preview render is outside the planned inventory')

    selected = tuple(dict.fromkeys(selected))
    if not selected:
        return {}

    if reviewed.source.kind == 'svg':
        return preview_vectors(reviewed, selected)[0]

    checkpoint()
    result = {}

    with tempfile.TemporaryDirectory(
        prefix='kimng-icon-preview-'
    ) as temporary:
        workspace = Path(temporary)

        with source_session(), _source_fd(
            reviewed.source.path,
            reviewed.source.identity,
        ) as (fd, stamp):
            source = reviewed.source

            stage('Preparing icon previews')
            checkpoint()

            asset = _prepare_icon_asset(
                source, fd, reviewed.settings,
                workspace / 'prepared.png',
            )

            for render in selected:
                checkpoint()
                stage(
                    f'Rendering {render.width}x'
                    f'{render.height} preview'
                )
                checkpoint()

                data = _render(
                    source,
                    asset,
                    reviewed.settings,
                    render,
                )

                formats.png_image(
                    data,
                    render.width,
                    render.height,
                    opaque=render.background != 'transparent',
                )

                result[render] = data

            checkpoint()

    return result


def preview_vectors(reviewed, renders, *, include_original=False, received=None):
    """Return the requested SVG icon PNGs and optional original from one renderer."""
    source = reviewed.source
    if source.kind != 'svg' or reviewed.outputs != _available_outputs(source, reviewed.settings)[0]:
        raise ValueError('Expected a qualified SVG icon preview plan')
    available = {r for output in reviewed.outputs for r in output.renders}
    available.add(artwork_preview_render(reviewed.settings))
    renders = tuple(dict.fromkeys(renders))
    if any(r not in available for r in renders):
        raise ValueError('Preview render is outside the planned inventory')
    slots = ((None,) if include_original else ()) + renders
    equivalents = {}
    for render in slots:
        key = preview_pixel_key(source, reviewed.settings, render)
        equivalents.setdefault(key, []).append(render)
    jobs = [group[0] or _original_render(source, 256) for group in equivalents.values()]
    with _source_fd(source.path, source.identity) as (fd, stamp):
        def relay(render, data):
            _assert_source(source.path, fd, stamp)
            if received is not None:
                key = preview_pixel_key(source, reviewed.settings, render)
                for requested in equivalents[key]:
                    received(requested, data)
        images = _render_vectors(source, jobs, received=relay)
    original = images[jobs[0]] if include_original else b''
    variants = {render: images[job] for job, group in zip(jobs, equivalents.values(), strict=True)
                for render in group if render is not None}
    return variants, original


def preview_source(reviewed, edge=512):
    """Return a bounded, oriented original for a reviewed source identity.

    Native raster readers use protected, explicitly typed input. SVG always
    crosses the icon policy before Qt sees it. For a raster with no matching
    Qt decoder, use the same protected ImageMagick path as icon rendering.
    """

    if not isinstance(reviewed, Plan) or type(edge) is not int or not 16 <= edge <= 1024:
        raise ValueError('Expected a reviewed source and a preview size between 16 and 1024 pixels')
    checkpoint()
    source = reviewed.source
    raster_types = {'jpeg', 'png', 'webp', 'avif', 'tiff', 'bmp', 'ppm', 'heic', 'psd', 'gif', 'jp2', 'jxl'}
    if source.kind not in raster_types | {'svg'}:
        raise ValueError('Unsupported icon source preview format')
    with _source_fd(source.path, source.identity) as (fd, _):
        ratio = min(1, edge / max(source.width, source.height))
        width = max(1, round(source.width * ratio))
        height = max(1, round(source.height * ratio))
        original = _native_icon_raster(source, fd, edge=edge)

        if original is not None:

            # Compose into a fresh canvas rather than retaining
            # source text or photographic metadata.
            canvas = QImage(
                width, height,
                QImage.Format.Format_ARGB32_Premultiplied,
            )

            if canvas.isNull():
                raise ValueError('Cannot allocate original preview')

            canvas.fill(Qt.GlobalColor.transparent)

            painter = QPainter(canvas)
            try:
                painter.setRenderHint(
                    QPainter.RenderHint.SmoothPixmapTransform, True
                )
                painter.drawImage(
                    QRectF(0, 0, width, height),
                    original,
                    QRectF(
                        0, 0, original.width(), original.height()
                    ),
                )
            finally:
                painter.end()

            checkpoint()
            return formats.encode_png(canvas)

        variant = Render(width, height, 'fit', 'center', 'center', 0, 'transparent', False)
        if source.kind == 'svg':
            return _render_vectors(source, (variant,))[variant]
        with tempfile.TemporaryDirectory(prefix='kimng-icon-original-') as temporary, source_session():
            asset = Path(temporary) / 'original.png'
            _prepare_raster(source, fd, asset)
            return _render(source, asset, Settings(), variant)


def _generate(reviewed, fd, workspace, folder, retained=None):
    source = reviewed.source
    cached = _qualified_reuse(reviewed, retained)

    needed = tuple(dict.fromkeys(
        render
        for output in reviewed.outputs
        for render in output.renders
        if render not in cached
    ))

    vector_pngs = {}
    asset = None

    if source.kind == 'svg':
        if needed:
            vector_pngs = _render_vectors(source, needed)
    elif needed:
        asset = _prepare_icon_asset(
            source, fd, reviewed.settings,
            workspace / 'prepared.png',
        )
    rendered = {}
    pixels = {}
    digests = {}
    for output in reviewed.outputs:
        stage(f'Generating {output.path}')
        paths = []
        for render in output.renders:
            checkpoint()
            if render not in rendered:
                if render in cached:
                    data = cached[render]
                elif source.kind == 'svg':
                    data = vector_pngs[render]
                else:
                    data = _render(
                        source, asset, reviewed.settings, render,
                    )
                path = workspace / f'render-{len(rendered)}.png'
                rendered[render] = path
                pixels[path] = formats.png_image(data, render.width, render.height,
                                                 opaque=render.background != 'transparent')
                path.write_bytes(data)
            paths.append((render.width, render.height, rendered[render]))
        if output.kind == 'png':
            data = paths[0][2].read_bytes()
        elif output.kind == 'ico':
            mode = reviewed.settings.ico_mode
            data = formats.encode_ico(paths, mode)
            formats.check_ico(data, paths, mode, pixels)
        elif output.kind == 'icns':
            images = [(tag, w, path) for tag, (w, _, path) in zip(output.representations, paths, strict=True)]
            data = formats.encode_icns(images)
            formats.check_icns(data, images, pixels)
        elif output.kind == 'svg':
            data = source.vector.passthrough
        else:
            data = _declaration(output, reviewed.outputs)
        digests[output.path] = _write(folder / output.path, data)
        stage(f'Icon files completed: {len(digests)}')
    return digests


def _verify_folder(folder, expected):
    actual = {path.relative_to(folder).as_posix(): path for path in folder.rglob('*')}
    directories = {parent.as_posix() for name in expected
                   for parent in PurePosixPath(name).parents if parent.parts}
    if set(actual) != directories | expected.keys():
        raise ValueError('Final icon inventory differs from the reviewed plan')
    for name, path in actual.items():
        checkpoint()
        if name in directories:
            if not stat.S_ISDIR(path.lstat().st_mode):
                raise ValueError('Unexpected icon output directory type')
        elif (not stat.S_ISREG(path.lstat().st_mode) or
              hashlib.sha256(path.read_bytes()).hexdigest() != expected[name]):
            raise ValueError('Final icon payload differs from the verified asset')
    for path in (folder, *(actual[name] for name in sorted(directories, reverse=True))):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _zip(folder, destination, expected):
    with destination.open('xb') as stream:
        with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for name in expected:
                checkpoint()
                archive.write(folder / name, name)
        stream.flush()
        os.fsync(stream.fileno())
    with zipfile.ZipFile(destination) as archive:
        entries = archive.infolist()
        if len(entries) != len(expected) or {entry.filename for entry in entries} != expected.keys():
            raise ValueError('ZIP inventory differs from the reviewed plan')
        for entry in entries:
            checkpoint()
            _safe_path(entry.filename)
            if (not stat.S_ISREG(entry.external_attr >> 16)
                    or hashlib.sha256(archive.read(entry)).hexdigest() != expected[entry.filename]):
                raise ValueError('Invalid ZIP entry or payload digest')


def _verify_parent(reviewed, fd):
    parent = reviewed.destination.parent
    if (directory_binding(parent) != reviewed.parent_binding or
            source_identity(os.fstat(fd))[:2] != reviewed.parent_binding[-1]):
        raise ValueError('Destination parent changed after review')


@contextmanager
def _workspace(parent_fd):
    """Keep staging and its cleanup tied to the opened directory."""
    parent = Path(f'/proc/{os.getpid()}/fd/{parent_fd}')
    name = Path(tempfile.mkdtemp(prefix='.kimng-icons-', dir=parent)).name
    before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    try:
        current = os.fstat(fd)
        if ((before.st_dev, before.st_ino) != (current.st_dev, current.st_ino)
                or current.st_uid != os.geteuid() or stat.S_IMODE(current.st_mode) != 0o700):
            raise ValueError('Private icon staging directory changed while opening')
        workspace = Path(f'/proc/{os.getpid()}/fd/{fd}')
        try:
            yield workspace, fd
        finally:
            # Remove our contents using the fd even if the parent was renamed.
            # A replaced staging name must never be recursively traversed.
            try:
                for child in workspace.iterdir():
                    try:
                        if child.is_dir() and not child.is_symlink():
                            shutil.rmtree(child.name, dir_fd=fd)
                        else:
                            os.unlink(child.name, dir_fd=fd)
                    except FileNotFoundError:
                        pass
                try:
                    named = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
                    if (named.st_dev, named.st_ino) == (current.st_dev, current.st_ino):
                        os.rmdir(name, dir_fd=parent_fd)
                except FileNotFoundError:
                    pass
            except OSError as exc:
                logging.getLogger(__name__).warning('Could not clean icon staging directory: %s', exc)
    finally:
        os.close(fd)


def execute(reviewed, approval, *, retained=None):
    """Generate and validate privately, then commit exactly one reviewed target."""
    if reviewed.blocked or not isinstance(approval, Approval) or approval.plan != reviewed:
        raise ValueError('Review and approve the current icon settings and destination')
    if (reviewed.outputs != _available_outputs(reviewed.source, reviewed.settings)[0] or reviewed.destination !=
            _destination(reviewed.source.path, reviewed.destination, reviewed.publication)):
        raise ValueError('Invalid approved icon inventory')
    checkpoint()
    parent_fd = _open_directory_chain(reviewed.destination.parent)
    try:
        _verify_parent(reviewed, parent_fd)
        try:
            os.stat(reviewed.destination.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError(f'Icon destination already exists: {reviewed.destination}')
        with (_source_fd(reviewed.source.path, reviewed.source.identity,
                         check_on_exit=False) as (fd, stamp),
              _workspace(parent_fd) as (workspace, stage_fd)):
            folder = workspace / 'icons'
            folder.mkdir()
            with source_session():
                expected = _generate(
                    reviewed, fd, workspace, folder, retained,
                )
            if set(expected) != set(reviewed.inventory):
                raise ValueError('Generated icon inventory differs from review')
            _verify_folder(folder, expected)
            publication = folder
            if reviewed.publication == 'zip':
                publication = workspace / 'icons.zip'
                _zip(folder, publication, expected)
            stage('Publishing verified icons')
            checkpoint()
            _verify_parent(reviewed, parent_fd)
            _assert_source(reviewed.source.path, fd, stamp)
            rename_no_replace(stage_fd, publication.name, parent_fd, reviewed.destination, label='Icon')
            try:
                os.fsync(parent_fd)
            except OSError as exc:
                logging.getLogger(__name__).warning('Icons published, but destination sync failed: %s', exc)
    finally:
        os.close(parent_fd)
    return reviewed.destination
