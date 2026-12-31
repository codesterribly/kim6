"""Qualify static SVG for rendering and apply a stricter browser export policy."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
import base64
import json
import math
import os
from pathlib import Path
import re
import struct
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from xml.parsers import expat
import zlib


from kim_process import (
    checkpoint, run_process, stage,
    open_inspection_fd, source_token,
)

LIMIT = 32 * 1024 * 1024
PASSTHROUGH_LIMIT = 512 * 1024
NS = 'http://www.w3.org/2000/svg'
NUMBER = r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?'
IDENTIFIER = r'[A-Za-z_][A-Za-z0-9_.-]{0,63}'
PAINT_REF = re.compile(r'url\(#(' + IDENTIFIER + r')\)')
COLOR = re.compile(r'(?:#[0-9a-fA-F]{3}|#[0-9a-fA-F]{6}|[A-Za-z]{1,24})')
PAINT = {'fill', 'stroke', 'stop-color'}
OPACITY = {'opacity', 'fill-opacity', 'stroke-opacity', 'stop-opacity'}
COMMON = {'id', 'transform', 'fill', 'stroke', 'stroke-width', 'opacity',
          'fill-opacity', 'stroke-opacity', 'fill-rule', 'stroke-linecap',
          'stroke-linejoin', 'stroke-miterlimit'}
SHAPES = {
    'path': {'d'}, 'rect': {'x', 'y', 'width', 'height', 'rx', 'ry'},
    'circle': {'cx', 'cy', 'r'}, 'ellipse': {'cx', 'cy', 'rx', 'ry'},
    'line': {'x1', 'x2', 'y1', 'y2'}, 'polyline': {'points'}, 'polygon': {'points'},
}
GRADIENTS = {
    'linearGradient': {'x1', 'y1', 'x2', 'y2'},
    'radialGradient': {'cx', 'cy', 'r', 'fx', 'fy'},
}
ATTRIBUTES = {
    'svg': COMMON | {'width', 'height', 'viewBox', 'preserveAspectRatio'},
    'g': COMMON, 'defs': set(), 'title': set(), 'desc': set(),
    'stop': {'offset', 'stop-color', 'stop-opacity'},
    **{tag: COMMON | attrs for tag, attrs in SHAPES.items()},
    **{tag: attrs | {'id', 'gradientUnits', 'gradientTransform', 'spreadMethod'}
       for tag, attrs in GRADIENTS.items()},
}
KEYWORDS = {
    'fill-rule': {'nonzero', 'evenodd'}, 'stroke-linecap': {'butt', 'round', 'square'},
    'stroke-linejoin': {'miter', 'round', 'bevel'},
    'gradientUnits': {'userSpaceOnUse', 'objectBoundingBox'},
    'spreadMethod': {'pad', 'reflect', 'repeat'}, 'preserveAspectRatio': {'xMidYMid', 'xMidYMid meet'},
}
VISIBLE = set(SHAPES) | {'g', 'title', 'desc'}
CHILDREN = {
    'svg': VISIBLE | {'defs'}, 'g': VISIBLE,
    'defs': set(GRADIENTS), **{tag: {'stop'} for tag in GRADIENTS},
}
TRANSFORM = re.compile(r'(matrix|translate|scale|rotate|skewX|skewY)\(([^()]*)\)')


@dataclass(frozen=True)
class Svg:
    data: bytes
    width: float
    height: float
    passthrough: bytes | None = None
    engine: str = 'resvg'

    @property
    def backend(self):
        return 'resvg'


def _numbers(value, *, path=False):
    expression = NUMBER + (r'|[MmZzLlHhVvCcSsQqTtAa]' if path else '')
    tokens = re.findall(expression, value)
    leftover = re.sub(expression, '', value)
    if not tokens or re.search(r'[^ ,\t\r\n]', leftover):
        raise ValueError('Unsupported SVG numeric expression')
    numbers = [float(token) for token in tokens if not token.isalpha()]
    if any(not math.isfinite(item) or abs(item) > 100_000 for item in numbers):
        raise ValueError('SVG coordinates are out of range')
    return numbers, len(tokens)


def _path_tokens(value):
    _, count = _numbers(value, path=True)
    arities = dict(M=2, L=2, H=1, V=1, C=6, S=4, Q=4, T=2, A=7, Z=0)
    parts = re.findall(r'([MmZzLlHhVvCcSsQqTtAa])([^MmZzLlHhVvCcSsQqTtAa]*)', value)
    if not parts or re.match(r'\s*[Mm]', value) is None:
        raise ValueError('SVG paths must start with a move command')
    for command, operands in parts:
        size = arities[command.upper()]
        numbers = re.findall(NUMBER, operands)
        if (not size and numbers) or (size and (not numbers or len(numbers) % size)):
            raise ValueError('Malformed SVG path command')
        if command.upper() == 'A':
            for index in range(0, len(numbers), size):
                radius_x, radius_y, _, large, sweep, _, _ = numbers[index:index + size]
                if (float(radius_x) < 0 or float(radius_y) < 0 or
                        large not in ('0', '1') or sweep not in ('0', '1')):
                    raise ValueError('Unsupported SVG arc parameters')
    return count


def _attribute(name, value):
    if name in KEYWORDS:
        if value not in KEYWORDS[name]:
            raise ValueError(f'Unsupported SVG {name}')
        return 0
    if name in ('id', *PAINT):
        return 0
    if name in ('transform', 'gradientTransform'):
        pieces = list(TRANSFORM.finditer(value))
        if not pieces or len(pieces) > 4 or re.search(r'[^ ,\t\r\n]', TRANSFORM.sub('', value)):
            raise ValueError('Unsupported SVG transform')
        for piece in pieces:
            values, _ = _numbers(piece.group(2))
            kind = piece.group(1)
            arities = {'matrix': (6,), 'translate': (1, 2), 'scale': (1, 2),
                       'rotate': (1, 3), 'skewX': (1,), 'skewY': (1,)}
            if len(values) not in arities[kind]:
                raise ValueError('Invalid SVG transform')
            if kind in ('scale', 'matrix') and any(abs(x) > 16 for x in values[:4]):
                raise ValueError('SVG transform scale is out of range')
            if kind.startswith('skew') and abs(values[0]) > 75:
                raise ValueError('SVG skew is out of range')
        return len(pieces)
    if name == 'd':
        return _path_tokens(value)
    if name in ('points', 'viewBox'):
        values, count = _numbers(value)
        if name == 'points' and (len(values) < 4 or len(values) % 2):
            raise ValueError('Malformed SVG point list')
        return count
    unit = value.endswith('%')
    numeric = value[:-1] if unit else value.removesuffix('px')
    if not re.fullmatch(NUMBER, numeric):
        raise ValueError(f'Unsupported SVG {name}')
    number = float(numeric)
    if not math.isfinite(number) or abs(number) > 100_000:
        raise ValueError('SVG coordinates are out of range')
    if name in OPACITY and (unit or not 0 <= number <= 1):
        raise ValueError('SVG opacity is out of range')
    return 1


def _qualify_passthrough(data):
    if len(data) > PASSTHROUGH_LIMIT:
        raise ValueError('SVG exceeds the input size limit')
    try:
        text = data.decode('utf-8-sig')
    except UnicodeError as exc:
        raise ValueError('SVG must use UTF-8') from exc

    def reject(*_):
        raise ValueError('SVG contains a prohibited XML declaration or instruction')

    parser = expat.ParserCreate(encoding='UTF-8', namespace_separator=' ')
    parser.StartDoctypeDeclHandler = reject
    parser.ProcessingInstructionHandler = reject
    parser.ExternalEntityRefHandler = reject
    parser.EntityDeclHandler = reject

    def declaration(version, encoding, _standalone):
        if version != '1.0' or (encoding and encoding.lower() not in ('utf-8', 'utf8')):
            reject()

    parser.XmlDeclHandler = declaration
    try:
        parser.Parse(text.encode('utf-8'), True)
        root = ET.fromstring(text)
    except (expat.ExpatError, ET.ParseError) as exc:
        raise ValueError('Malformed SVG XML') from exc

    ids = {}
    references = []
    count = tokens = 0

    def visit(node, parent, depth, transforms):
        nonlocal count, tokens
        count += 1
        if depth > 20 or count > 1024 or not node.tag.startswith(f'{{{NS}}}'):
            raise ValueError('SVG namespace or complexity exceeds the accepted subset')
        tag = node.tag.split('}', 1)[1]
        if (tag not in ATTRIBUTES or (parent is None and tag != 'svg') or
                (parent is not None and tag not in CHILDREN.get(parent, ()))):
            raise ValueError(f'Unsupported SVG element: {tag}')
        if (node.text or '').strip() and tag not in ('title', 'desc'):
            raise ValueError('SVG text rendering is outside the accepted subset')
        if (node.tail or '').strip():
            raise ValueError('Unexpected SVG text')
        for name, value in node.attrib.items():
            if name not in ATTRIBUTES[tag]:
                raise ValueError(f'Unsupported SVG attribute: {name}')
            if name == 'id':
                if not re.fullmatch(IDENTIFIER, value) or value in ids:
                    raise ValueError('Invalid or duplicate SVG identifier')
                ids[value] = tag
            if name in PAINT:
                ref = PAINT_REF.fullmatch(value) if name != 'stop-color' else None
                if ref:
                    references.append(ref.group(1))
                elif not COLOR.fullmatch(value):
                    raise ValueError('SVG paints must be literal colors or local gradients')
            n = _attribute(name, value)
            tokens += n
            if name in ('transform', 'gradientTransform'):
                transforms += n
            if transforms > 5 or tokens > 16_384:
                raise ValueError('SVG transforms or path complexity exceed the limit')
        node.tag = tag
        for child in node:
            visit(child, tag, depth + 1, transforms)

    visit(root, None, 0, 0)
    if any(ids.get(ref) not in GRADIENTS for ref in references):
        raise ValueError('SVG has an unresolved or unsafe gradient reference')
    viewbox = root.get('viewBox')
    if viewbox:
        box, _ = _numbers(viewbox)
        if len(box) != 4 or min(box[2:]) < 1:
            raise ValueError('SVG requires a positive viewBox')
    dims = []
    for index, name in enumerate(('width', 'height')):
        value = root.get(name)
        if value is None and viewbox:
            dims.append(box[index + 2])
        elif value is None or value.endswith('%'):
            raise ValueError('SVG requires a viewBox or absolute dimensions')
        else:
            dims.append(float(value.removesuffix('px')))
    if not all(1 <= value <= 16384 for value in dims):
        raise ValueError('SVG canvas dimensions are out of range')
    if viewbox and not math.isclose(dims[0] / dims[1], box[2] / box[3], rel_tol=1e-6):
        raise ValueError('SVG viewport and viewBox must share an aspect ratio')
    root.set('xmlns', NS)
    safe = ET.tostring(root, encoding='utf-8')
    return Svg(safe, *dims, passthrough=safe)


class SvgError(ValueError):
    """A predictable SVG qualification or rendering failure."""


ELEMENTS = set(ATTRIBUTES) | set("""
    svg symbol use image clipPath mask pattern marker filter text tspan textPath
    style metadata feBlend feColorMatrix feComponentTransfer feComposite feConvolveMatrix
    feDiffuseLighting feDisplacementMap feDistantLight feDropShadow feFlood feFuncA
    feFuncB feFuncG feFuncR feGaussianBlur feMerge feMergeNode feMorphology feOffset
    fePointLight feSpecularLighting feSpotLight feTile feTurbulence
""".split())
PRESENTATION = {
    'fill', 'stroke', 'clip-path', 'mask', 'filter', 'marker-start', 'marker-mid',
    'marker-end', 'cursor', 'color-profile',
}
EDITOR_NAMESPACES = {'http://www.inkscape.org/namespaces/inkscape',
                     'http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd'}
XLINK = 'http://www.w3.org/1999/xlink'
XML = 'http://www.w3.org/XML/1998/namespace'
MAX_ELEMENTS = 250_000
MAX_GRAPH_WORK = 6_000_000
MAX_DEPTH = 64
MAX_DATA_BYTES = 8 * 1024 * 1024
MAX_DATA_PIXELS = 12_000_000
MAX_STYLE = 256 * 1024
PNG_MAGIC = b'\x89PNG\r\n\x1a\n'
PNG_CHUNKS = {b'IHDR', b'IDAT', b'IEND', b'sRGB', b'gAMA', b'cHRM', b'pHYs'}
LOCAL = re.compile(r'#[A-Za-z_][A-Za-z0-9_.:-]{0,127}')
FAST_URL = re.compile(r'url\((#[A-Za-z_][A-Za-z0-9_.:-]{0,127})\)')


def _reference(value):
    if not LOCAL.fullmatch(value):
        raise SvgError('SVG resource references must point to an element in this document')
    return value[1:]


def _css_nodes(value, stylesheet=False):
    try:
        import tinycss2
    except ImportError as exc:
        raise SvgError('Install python3-tinycss2 to qualify SVG artwork with CSS') from exc

    if len(value) > MAX_STYLE:
        raise SvgError('SVG styles exceed the resource budget')

    def tokens(items, depth=0):
        if depth > 24:
            raise SvgError('CSS nesting exceeds the SVG resource budget')
        for item in items:
            if item.type in ('at-rule', 'at-keyword', 'error'):
                raise SvgError('SVG CSS imports, at-rules, and malformed styles are unsupported')
            if item.type == 'url':
                yield _reference(item.value)
            elif item.type == 'function':
                if item.lower_name == 'url':
                    args = [token for token in item.arguments if token.type not in ('whitespace', 'comment')]
                    if len(args) != 1 or args[0].type != 'string':
                        raise SvgError('SVG CSS URL must be a local element reference')
                    yield _reference(args[0].value)
                elif item.lower_name in {'image', 'image-set', '-webkit-image-set', 'src', 'element', 'paint'}:
                    raise SvgError('SVG CSS image functions are unsupported')
                else:
                    yield from tokens(item.arguments, depth + 1)
            elif hasattr(item, 'content'):
                yield from tokens(item.content, depth + 1)

    if stylesheet:
        for rule in tinycss2.parse_stylesheet(value, skip_comments=True, skip_whitespace=True):
            if rule.type != 'qualified-rule':
                raise SvgError('Only ordinary qualified SVG CSS rules are supported')
            selector = tinycss2.serialize(rule.prelude)
            if re.search(r':\s*root\b', selector, re.IGNORECASE):
                raise SvgError(
                    'The SVG uses an unsupported CSS root selector.'
                )
            # A stylesheet selector can match arbitrarily many elements.
            # Require inline resource URLs so expansion can be counted.
            if list(tokens(rule.prelude)) or list(tokens(rule.content)):
                raise SvgError('Use inline local references for SVG resources in styles')
        return ()
    return tuple(tokens(tinycss2.parse_component_value_list(value)))


def _canvas(root):
    # SVG absolute CSS units at 96 dpi. A viewBox supplies dimensions when
    # an editor uses percentage sizes or omits width and height.
    raw = root.get('viewBox', '')
    box = []
    if raw:
        box, _ = _numbers(raw)
        if len(box) != 4 or min(box[2:]) <= 0:
            raise SvgError('SVG has an invalid viewBox')
    dims = []
    factors = {'': 1, 'px': 1, 'in': 96, 'cm': 96 / 2.54, 'mm': 96 / 25.4,
               'pt': 96 / 72, 'pc': 16, 'q': 96 / 101.6}
    for index, name in enumerate(('width', 'height')):
        value = root.get(name, '').strip()
        match = re.fullmatch(f'({NUMBER})(px|in|cm|mm|pt|pc|q|%)?', value)
        if match and match[2] != '%':
            dims.append(float(match[1]) * factors[match[2] or ''])
        elif (not value or (match and match[2] == '%')) and box:
            dims.append(box[index + 2])
        else:
            raise SvgError('SVG requires a viewBox or absolute canvas dimensions')
    if not all(math.isfinite(value) and 1 <= value <= 16384 for value in dims):
        raise SvgError('SVG canvas dimensions exceed the resource budget')
    return tuple(dims)


def _png_budget(value):
    marker = 'data:image/png;base64,'
    if not value.startswith(marker) or len(value) > MAX_DATA_BYTES * 4 // 3 + len(marker) + 1024:
        raise SvgError('Embedded SVG artwork must be a bounded base64 PNG')
    try:
        image = base64.b64decode(''.join(value[len(marker):].split()), validate=True)
    except ValueError as exc:
        raise SvgError('Embedded SVG PNG is malformed') from exc
    if len(image) < 33 or not image.startswith(PNG_MAGIC + b'\0\0\0\rIHDR'):
        raise SvgError('Embedded SVG PNG is malformed')
    width, height = struct.unpack_from('>II', image, 16)
    if not 0 < width <= 4096 or not 0 < height <= 4096:
        raise SvgError('Embedded SVG PNG dimensions exceed the resource budget')
    start = 8
    while start + 12 <= len(image):
        length, tag = struct.unpack_from('>I4s', image, start)
        start += length + 12
        if start > len(image) or tag in (b'acTL', b'fcTL', b'fdAT'):
            break
        if tag == b'IEND' and not length and start == len(image):
            return len(image), width * height
    raise SvgError('Embedded SVG PNG is malformed or animated')


def _check_graph(weights, edges):
    complete = {}
    active = set()

    def expand(node, depth):
        if node in active or depth > MAX_DEPTH:
            raise SvgError('SVG has recursive or excessively deep resource references')
        if node in complete:
            cost, height = complete[node]
            if height + depth > MAX_DEPTH:
                raise SvgError('SVG resource reference depth exceeds its budget')
            return cost, height
        if node not in weights:
            raise SvgError('SVG has an unresolved local resource reference')
        active.add(node)
        cost = weights[node]
        height = 0
        for target, occurrences in edges.get(node, {}).items():
            children, child_height = expand(target, depth + 1)
            height = max(height, 1 + child_height)
            cost += occurrences * children
            if cost > MAX_GRAPH_WORK:
                raise SvgError('SVG resource expansion exceeds its budget')
        active.remove(node)
        complete[node] = cost, height
        return cost, height

    expand('', 0)


def _inspect_static(data):
    if len(data) > LIMIT:
        raise SvgError('SVG source exceeds the 32 MiB input budget')
    if b'\0' in data:
        raise SvgError('SVG must use UTF-8 XML')

    def reject(*_):
        raise SvgError('SVG document types, entities, and processing instructions are unsupported')

    parser = expat.ParserCreate(encoding='UTF-8', namespace_separator=' ')
    parser.StartDoctypeDeclHandler = reject
    parser.ProcessingInstructionHandler = reject
    parser.ExternalEntityRefHandler = reject
    parser.EntityDeclHandler = reject
    parser.XmlDeclHandler = lambda version, encoding, _: (
        reject() if version != '1.0' or encoding and encoding.casefold() not in ('utf-8', 'utf8') else None)
    weights = {'': 0}
    edges = {}
    stack = []
    style = []
    style_size = count = refs = embedded = pixels = 0
    canvas = None

    def add_refs(owner, targets):
        nonlocal refs
        if targets:
            refs += len(targets)
            if refs > MAX_ELEMENTS * 3:
                raise SvgError('SVG has too many local resource references')
            edges.setdefault(owner, Counter()).update(targets)

    def start(name, attrs):
        nonlocal count, embedded, pixels, canvas, style_size
        count += 1
        if count > MAX_ELEMENTS or len(stack) >= MAX_DEPTH or len(attrs) > 96:
            raise SvgError('SVG element count or nesting exceeds its budget')
        namespace, _, tag = name.rpartition(' ')
        parent_owner, parent_inert, parent_tag = stack[-1] if stack else ('', False, '')
        inert = parent_inert or (namespace == NS and tag == 'metadata') or (
            namespace in EDITOR_NAMESPACES and tag == 'namedview')
        if not stack:
            if name != NS + ' svg':
                raise SvgError('Expected an SVG document with the standard SVG namespace')
            canvas = _canvas(attrs)
        if parent_tag == 'style':
            raise SvgError('SVG style elements may contain CSS text only')
        if inert:
            if tag in ('script', 'foreignObject', 'include') or namespace == NS and tag not in ('metadata', 'title', 'desc'):
                raise SvgError('Active content inside SVG metadata is unsupported')
        elif namespace != NS or tag not in ELEMENTS:
            raise SvgError(f'Unsupported or active SVG element: {tag}')
        owner = parent_owner
        ident = attrs.get('id')
        if ident and not inert:
            if not LOCAL.fullmatch('#' + ident) or ident in weights:
                raise SvgError('Invalid or duplicate SVG identifier')
            weights[ident] = 0
            add_refs(owner, (ident,))
            owner = ident
        weights[owner] += 1
        for attr, value in attrs.items():
            ns, _, key = attr.rpartition(' ')
            key_lower = key.casefold()
            if (key_lower.startswith('on') or key_lower in {'src', 'base'}
                    or (ns and ns not in (XLINK, XML, *EDITOR_NAMESPACES) and not inert)):
                raise SvgError(f'Unsupported or active SVG attribute: {key}')
            if inert:
                continue
            if key_lower == 'href':
                if ns not in ('', XLINK) or key != 'href':
                    raise SvgError('Unsupported SVG resource attribute')
                if tag == 'image':
                    length, area = _png_budget(value)
                    embedded += length
                    pixels += area
                    if embedded > MAX_DATA_BYTES or pixels > MAX_DATA_PIXELS:
                        raise SvgError('Embedded PNGs exceed the SVG resource budget')
                elif tag in {'use', 'linearGradient', 'radialGradient', 'pattern', 'textPath'}:
                    add_refs(owner, (_reference(value),))
                else:
                    raise SvgError('This SVG element may not reference a resource')
            elif key == 'style':
                add_refs(owner, _css_nodes(value))
            elif key in PRESENTATION:
                direct = FAST_URL.fullmatch(value)
                if direct:
                    add_refs(owner, (_reference(direct[1]),))
                elif '(' in value or '\\' in value:
                    add_refs(owner, _css_nodes(value))
            elif key in ('width', 'height', 'stdDeviation', 'filterRes', 'kernelMatrix', 'order'):
                # Reject extreme numeric surface or convolution requests early.
                cap = {'stdDeviation': 128, 'filterRes': 2048, 'kernelMatrix': 2048, 'order': 16}.get(key, 100_000)
                matches = re.findall(NUMBER, value)
                if len(matches) > 256 or any(not math.isfinite(float(n)) or abs(float(n)) > cap for n in matches):
                    raise SvgError('SVG geometry or filter exceeds the resource budget')
            elif key == 'd' and len(value) <= 16_384:
                _path_tokens(value)
        if tag == 'style' and not inert:
            style_size = 0
            style.clear()
        stack.append((owner, inert, tag))

    def text(value):
        nonlocal style_size
        if stack and stack[-1][2] == 'style' and not stack[-1][1]:
            style_size += len(value)
            if style_size > MAX_STYLE:
                raise SvgError('SVG stylesheet exceeds the size budget')
            style.append(value)

    def end(_):
        _, inert, tag = stack.pop()
        if tag == 'style' and not inert:
            _css_nodes(''.join(style), stylesheet=True)
            style.clear()

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text
    try:
        for offset in range(0, len(data), 65_536):
            checkpoint()
            parser.Parse(data[offset:offset + 65_536], False)
        parser.Parse(b'', True)
    except expat.ExpatError as exc:
        raise SvgError(f'Malformed SVG XML at line {exc.lineno}') from exc
    _check_graph(weights, edges)
    return canvas, count


def qualify(data):
    if data.startswith(b'\x1f\x8b'):
        if len(data) > LIMIT:
            raise SvgError('Compressed SVG exceeds the 32 MiB input budget')
        checkpoint()
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            data = decoder.decompress(data, LIMIT + 1)
        except zlib.error as exc:
            raise SvgError('Invalid compressed SVG data') from exc
        if len(data) > LIMIT or decoder.unconsumed_tail:
            raise SvgError('Decompressed SVG exceeds the 32 MiB input budget')
        if not decoder.eof or decoder.unused_data:
            raise SvgError('Incomplete or trailing compressed SVG data')
        checkpoint()
    dimensions, _ = _inspect_static(data)
    if len(data) <= PASSTHROUGH_LIMIT:
        try:
            safe = _qualify_passthrough(data)
            return Svg(data, *dimensions, passthrough=safe.passthrough)
        except ValueError:
            pass
    return Svg(data, *dimensions)


def advanced_available(vector):
    return resvg_available()


def _namespace(root):
    return ['/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--cap-drop', 'ALL',
            '--clearenv', '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
            '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev',
            '--tmpfs', '/tmp', '--ro-bind-try', '/etc/fonts', '/etc/fonts',
            '--bind', str(root), '/job', '--chdir', '/job', '--setenv', 'HOME', '/tmp',
            '--setenv', 'PATH', '/usr/bin:/bin', '--setenv', 'LC_ALL', 'C.UTF-8']


def resvg_isolation_error():
    missing = [tool for tool in ('bwrap', 'resvg', 'prlimit')
               if not os.access(Path('/usr/bin', tool), os.X_OK)]
    if missing:
        return 'Missing system executables: ' + ', '.join(missing)
    try:
        with tempfile.TemporaryDirectory(prefix='kimng-svg-probe-') as root:
            result = run_process([*_namespace(root), '/usr/bin/true'], timeout=5)
            if result.returncode:
                return result.stderr.decode(errors='replace').strip() or 'Namespace creation failed'
    except (OSError, subprocess.TimeoutExpired) as exc:
        return str(exc)
    return ''


def resvg_available():
    return not resvg_isolation_error()


def _resvg_input(root, vector, index, job):
    """Build a private render input without changing the source SVG."""
    w, h, bounds, placement, color = job

    if (type(w) is not int or type(h) is not int
            or not 1 <= w <= 2048 or not 1 <= h <= 2048):
        raise SvgError('SVG rendering canvas is outside its budget')

    left, top, bw, bh = bounds
    x, y, sw, sh, nw, nh = placement

    values = (*bounds, *placement)
    if not all(math.isfinite(value) for value in values):
        raise SvgError('Invalid SVG rendering geometry')

    if min(bw, bh, sw, sh, nw, nh) <= 0:
        raise SvgError('Invalid SVG rendering geometry')

    # Preserve the original root document for ordinary proportional
    # rendering, including native-size format conversion.
    if (color is None
            and tuple(bounds) == (0, 0, w, h)
            and (x, y, sw, sh) == (0, 0, w, h)
            and math.isclose(w * nh, h * nw, rel_tol=1e-9)):
        return ['--width', str(w), 'artwork.svg']

    # Keep the qualified artwork in a separate SVG document.
    # Generated canvas identifiers and CSS cannot collide with it.
    canvas = ET.Element(f'{{{NS}}}svg', {
        'width': str(w),
        'height': str(h),
        'viewBox': f'0 0 {w} {h}',
    })

    if color is not None:
        if len(color) != 3 or not all(
                math.isfinite(v) and 0 <= v <= 1 for v in color):
            raise SvgError('Invalid SVG background color')
        rgb = tuple(round(v * 255) for v in color)
        ET.SubElement(canvas, f'{{{NS}}}rect', {
            'width': str(w),
            'height': str(h),
            'fill': '#%02x%02x%02x' % rgb,
        })

    definitions = ET.SubElement(canvas, f'{{{NS}}}defs')
    clipping = ET.SubElement(definitions, f'{{{NS}}}clipPath', {
        'id': 'kimng_canvas_clip',
        'clipPathUnits': 'userSpaceOnUse',
    })
    ET.SubElement(clipping, f'{{{NS}}}rect', {
        'x': str(left),
        'y': str(top),
        'width': str(bw),
        'height': str(bh),
    })

    group = ET.SubElement(canvas, f'{{{NS}}}g', {
        'clip-path': 'url(#kimng_canvas_clip)',
    })
    ET.SubElement(group, f'{{{NS}}}image', {
        'x': str(x),
        'y': str(y),
        'width': str(sw),
        'height': str(sh),
        'preserveAspectRatio': 'none',
        '{http://www.w3.org/1999/xlink}href': 'artwork.svg',
    })

    filename = f'canvas-{index}.svg'
    (root / filename).write_bytes(
        ET.tostring(canvas, encoding='utf-8')
    )

    return [filename]


def _render_resvg(root, vector, jobs, collect):
    """Render qualified SVGs in a bounded, isolated namespace."""
    from time import monotonic

    deadline = monotonic() + 180
    diagnostics = root / 'renderer.stderr'

    for index, job in enumerate(jobs):
        checkpoint()

        remaining = deadline - monotonic()

        if remaining <= 0:
            raise SvgError('SVG rendering exceeded its time budget')

        arguments = _resvg_input(root, vector, index, job)

        command = [
            *_namespace(root),
            '/usr/bin/prlimit',
            '--as=3758096384',
            '--cpu=60',
            '--fsize=33554432',
            '--core=0',
            '/usr/bin/resvg',
            '--resources-dir', '/job',
            *arguments,
            f'{index}.partial.png',
        ]

        stage(f'Rendering {job[0]}x{job[1]} SVG')

        try:
            with diagnostics.open('wb') as errors:
                result = run_process(
                    command,
                    cwd=root,
                    timeout=min(75, remaining),
                    stdout=subprocess.DEVNULL,
                    stderr=errors,
                )
        except subprocess.TimeoutExpired as exc:
            raise SvgError(
                'SVG rendering exceeded its time budget'
            ) from exc

        checkpoint()

        partial = root / f'{index}.partial.png'

        if result.returncode or not partial.is_file():
            raise SvgError(
                'Isolated resvg could not render the SVG '
                'within its resource budget'
            )

        partial.rename(root / f'{index}.png')
        collect()


def render_batch(vector, jobs, receive):
    """Render every qualified SVG through the shared resvg pathway."""
    if not resvg_available():
        raise SvgError(
            'Isolated resvg is unavailable. Check KIMng dependencies.'
        )

    with tempfile.TemporaryDirectory(prefix='kimng-svg-render-') as temporary:
        root = Path(temporary)
        (root / 'artwork.svg').write_bytes(vector.data)
        next_index = 0

        def collect():
            nonlocal next_index
            while next_index < len(jobs):
                output = root / f'{next_index}.png'
                if not output.is_file():
                    break
                checkpoint()
                data = output.read_bytes()
                receive(next_index, data)
                next_index += 1

        stage('Preparing the SVG renderer')
        _render_resvg(root, vector, jobs, collect)

        if next_index != len(jobs):
            raise SvgError('SVG renderer returned incomplete PNG output')


def _stamp(info):
    return (*source_token(info), info.st_atime_ns, info.st_mode)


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
        raise ValueError('Source changed during image processing')


def decoded_image(data, coder, index=0):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage, QImageReader
    source = QBuffer()
    source.setData(QByteArray(data))
    source.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(source, QByteArray(coder))
    if index and not reader.jumpToImage(index):
        raise ValueError(f'Qt could not select {coder!r} representation {index}')
    image = reader.read()
    if image.isNull():
        raise ValueError(f'Qt could not decode {coder!r}: {reader.errorString()}')
    return image.convertToFormat(QImage.Format.Format_RGBA8888)


def png_image(data, width, height, *, opaque=False):
    if not data.startswith(PNG_MAGIC):
        raise ValueError('Invalid PNG signature')
    offset = len(PNG_MAGIC)
    chunks = []
    while offset + 12 <= len(data):
        count, tag = struct.unpack_from('>I4s', data, offset)
        end = offset + 12 + count
        if tag not in PNG_CHUNKS or end > len(data):
            raise ValueError('Unexpected PNG chunk or bounds')
        if zlib.crc32(data[offset + 4:end - 4]) != struct.unpack_from('>I', data, end - 4)[0]:
            raise ValueError('Invalid PNG checksum')
        chunks.append(tag)
        if len(chunks) == 1:
            if (tag != b'IHDR' or count != 13 or
                    struct.unpack_from('>IIBBBBB', data, offset + 8) !=
                    (width, height, 8, 6, 0, 0, 0)):
                raise ValueError('Expected a noninterlaced 8-bit RGBA PNG at the reviewed size')
        elif tag == b'IHDR':
            raise ValueError('Duplicate PNG header')
        offset = end
        if tag == b'IEND':
            if count:
                raise ValueError('Invalid PNG end chunk')
            break
    if (not chunks or chunks[-1] != b'IEND' or b'IDAT' not in chunks or
            offset != len(data)):
        raise ValueError('Incomplete PNG')
    image = decoded_image(data, b'png')
    pixels = bytes(image.constBits())
    if (image.width(), image.height()) != (width, height):
        raise ValueError('Decoded PNG size differs from the reviewed dimensions')
    if opaque and any(alpha != 255 for alpha in pixels[3::4]):
        raise ValueError('Rendered image must be opaque')
    return pixels


def encode_png(image):
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage
    output = QBuffer()
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    if not image.save(output, 'PNG'):
        raise ValueError('Qt could not encode PNG')
    return bytes(output.data())


def normalize_rendered_png(
    payload, width, height, *, opaque=False
):
    """Normalize a qualified SVG render to validated RGBA PNG."""
    decoded = decoded_image(payload, b'png')

    if (decoded.width(), decoded.height()) != (width, height):
        raise ValueError(
            'SVG renderer returned unexpected dimensions'
        )

    data = encode_png(decoded)
    png_image(data, width, height, opaque=opaque)

    return data





def conversion_raster(path, fd):
    """Prepare a native-size raster from a protected static SVG."""
    path = Path(path)
    stamp = _stamp(os.fstat(fd))

    _assert_source(path, fd, stamp)

    stage('Qualifying the SVG artwork')
    source = qualify(
        os.pread(fd, min(stamp[2], LIMIT + 1), 0)
    )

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

    ratio = min(
        width / source.width,
        height / source.height,
    )

    sw = max(1, round(source.width * ratio))
    sh = max(1, round(source.height * ratio))

    bounds = (0, 0, width, height)
    placement = (
        (width - sw) // 2,
        (height - sh) // 2,
        sw, sh, source.width, source.height,
    )

    jobs = (
        (width, height, bounds, placement, None),
    )

    rendered = []

    def consume(index, data):
        if index != 0 or rendered:
            raise ValueError('Unexpected SVG render result')

        stage(f'Checking {width}x{height} rendered SVG')

        rendered.append(
            normalize_rendered_png(data, width, height)
        )

    checkpoint()

    try:
        render_batch(source, jobs, consume)

        if len(rendered) != 1:
            raise ValueError('Missing SVG render result')

        payload = rendered[0]
    except (ValueError, OSError) as exc:
        raise ValueError(
            'The qualified SVG could not be rendered safely.'
        ) from exc

    checkpoint()
    _assert_source(path, fd, stamp)

    return width, height, payload


def conversion_main(args):
    """Bridge qualified SVG rendering to the conversion executor."""
    import stat
    from kim_process import open_inspection_fd

    def fingerprint(path, fd):
        info = os.fstat(fd)
        current = path.lstat()

        if (
            not stat.S_ISREG(info.st_mode)
            or not stat.S_ISREG(current.st_mode)
            or info.st_nlink != 1
            or current.st_nlink != 1
        ):
            raise ValueError(
                'Expected an independent regular SVG source.'
            )

        def record(item):
            return [
                item.st_dev,
                item.st_ino,
                item.st_size,
                item.st_atime_ns,
                item.st_mtime_ns,
                item.st_ctime_ns,
                item.st_mode,
            ]

        observed = record(info)

        if observed != record(current):
            raise ValueError('SVG source identity changed.')

        return observed

    if len(args) != 3:
        raise ValueError('Invalid SVG conversion invocation.')

    operation, source, target = args
    source = Path(source)
    target = Path(target)

    if operation == 'verify-conversion-source':
        fd = open_inspection_fd(source)
        try:
            expected = json.loads(target.read_text())
            if fingerprint(source, fd) != expected:
                raise ValueError('SVG changed during conversion.')
        finally:
            os.close(fd)
        return 0

    if operation != 'prepare-conversion':
        raise ValueError('Unknown SVG conversion operation.')

    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

    from PySide6.QtWidgets import QApplication
    import kim_process

    app = QApplication.instance() or QApplication([])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)

    # The shell monitor owns its entire process group.
    if os.environ.get('KIM_JOB_STAGE'):
        kim_process._SHELL_GROUP.set(True)

    with _source_fd(source) as (fd, stamp):
        before = fingerprint(source, fd)

        width, height, payload = conversion_raster(
            source, fd
        )

        if fingerprint(source, fd) != before:
            raise ValueError('SVG changed during rendering.')

        with target.open('xb') as stream:
            stream.write(payload)

        with target.with_suffix('.identity').open('x') as stream:
            json.dump(before, stream)

    print(f'SVG|{width}|{height}')

    return 0


if __name__ == '__main__':

    if sys.argv[1:2] in (
        ['prepare-conversion'],
        ['verify-conversion-source'],
    ):
        try:
            raise SystemExit(conversion_main(sys.argv[1:]))
        except Exception as exc:
            message = str(exc)
            if (
                'base64' in message.lower()
                or len(message) > 300
                or any(
                    len(word) > 120
                    for word in message.split()
                )
            ):
                message = 'SVG could not be processed safely.'
            print(message, file=sys.stderr)
            raise SystemExit(1)

    if sys.argv[1:] != ['--check-isolation']:
        raise SystemExit('Usage: kim_svg.py --check-isolation')
    if error := resvg_isolation_error():
        raise SystemExit(error)
