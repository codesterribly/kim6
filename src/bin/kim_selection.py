"""Protected, order-preserving selection inspection for image-only actions."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from kim_process import checkpoint, open_inspection_fd, run_process, trace_span


_NATURAL_TOKEN = re.compile(r"([0-9]+)")


def natural_text_key(text):
    """Return a deterministic natural-order key for a filename or label.

    Uses ASCII digit runs so Unicode superscripts/fractions never crash int().
    Equal numeric values tie-break by shorter leading-zero length, and equal
    casefolded text tie-breaks deterministically by the raw text.
    """
    value = str(text)
    tokens = tuple(
        (0, int(part), len(part))
        if part.isascii() and part.isdigit()
        else (1, part.casefold())
        for part in _NATURAL_TOKEN.split(value)
        if part
    )
    return (tokens, value)


def natural_path_key(path):
    """Return a deterministic natural-order key for a filesystem path.

    Orders primarily by natural basename, then by natural full path so
    identical basenames in different directories stay deterministic.
    """
    raw = os.fspath(path)
    return (natural_text_key(os.path.basename(raw)), natural_text_key(raw))


def pdf_descriptor(fd):
    return os.pread(fd, 5, 0) == b'%PDF-'


def notify_selection(message, *, modal=False, error=False):
    print(message, file=sys.stderr)
    if shutil.which('kdialog') and (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        options = (['--error' if error else '--sorry', message]
                   if modal else ['--passivepopup', message, '7'])
        try:
            run_process(['kdialog', '--title', 'KIMng - PDF selection', *options],
                        timeout=float("inf") if modal else 10)
        except (OSError, subprocess.TimeoutExpired):
            pass


@trace_span("admission.selection")
def partition_images(paths, *, allow_directories=False):
    """Return original non-PDF operands and excluded count. Inspection errors propagate."""
    def stamp(st):
        return st.st_dev, st.st_ino, st.st_size, st.st_ctime_ns, st.st_mtime_ns, st.st_atime_ns

    kept = []
    count = 0
    for path in paths:
        checkpoint()
        if allow_directories and os.path.isdir(path) and not os.path.islink(path):
            kept.append(path)
            continue
        with os.fdopen(open_inspection_fd(path), 'rb') as stream:
            info = os.fstat(stream.fileno())
            pdf = pdf_descriptor(stream.fileno())
            if stamp(info) != stamp(os.lstat(path)):
                raise ValueError(f'Source changed during selection inspection: {path}')
        if pdf:
            count += 1
        else:
            kept.append(path)
    return kept, count


def filter_image_selection(paths):
    kept, count = partition_images(paths)
    if kept and count:
        notify_selection(f'Skipping {count} selected PDF document(s). '
                         'The selected images will continue through the normal review.')
    return kept, count


def selected_images(paths):
    kept, count = filter_image_selection(paths)
    if count and not kept:
        notify_selection('No supported image files remain in the selection. '
                         'PDF documents are not supported as image inputs for this action.', modal=True)
    return kept


def dispatcher_arguments(command, arguments):
    # Preserve legacy optional terminators. Forward option values verbatim, including paths.
    valued = {
        'animate': 'format canvas-mode output delay loop',
        'checkextensions': 'directory',
        'collage': 'size tile overlap background border rotation random-rotation seed output layout canvas fit gap frame',
        'contactsheet': 'paper orientation grid labels fit background dpi title output font-size label-placement',
        'slideshow': 'seconds-per-photo size fps background output',
        'tiffjoin': 'output',
    }
    value_options = {'--' + name for name in valued.get(command, '').split()}
    positions = []
    operands = False
    index = 0
    while index < len(arguments):
        arg = arguments[index]
        if not operands and arg == '--':
            operands = True
        elif not operands and arg in value_options:
            index += 1
        elif not operands and (arg.startswith('--') or
                index == 0 and command in ('album', 'gallery', 'print')):
            pass
        else:
            positions.append(index)
        index += 1

    if '--' in arguments:
        terminator = arguments.index('--')
        positions = list(range(terminator + 1, len(arguments)))

    paths = [arguments[i] for i in positions]
    kept, count = partition_images(paths, allow_directories=command == 'checkextensions')
    if not count:
        return 'ok', arguments
    if command == 'metadata-compare' and len(kept) != 2:
        print(
            'Select exactly two images to compare their metadata. '
            'PDF documents are excluded.',
            file=sys.stderr,
        )
        return 'error', []
    if not kept:
        notify_selection('No supported image files remain after excluding PDF documents.', modal=True)
        return 'empty', []
    if command in ('metadata-edit', 'metadata-compare'):
        print(f'KIMng: Excluded {count} PDF document(s); opening {len(kept)} image(s).', file=sys.stderr)
    else:
        notify_selection(f'Skipping {count} selected PDF document(s). '
                         'The selected images will continue through the normal review.')
    removed = set(paths) - set(kept)
    remove_indices = {i for i in positions if arguments[i] in removed}
    return 'ok', [arg for i, arg in enumerate(arguments) if i not in remove_indices]


def qualify_arguments(command, arguments):
    """Qualify invocation arguments without a separate interpreter.

    Return None when PDF exclusion leaves no eligible inputs.
    Invalid selections raise an actionable exception.
    Original argument order and optional separators are retained.
    """
    status, qualified = dispatcher_arguments(
        command, list(arguments)
    )

    if status == 'ok':
        return qualified

    if status == 'empty':
        return None

    if command == 'metadata-compare':
        raise ValueError(
            'Select exactly two images to compare their metadata. '
            'PDF documents are excluded.'
        )

    raise ValueError('Invalid image selection.')


def selected_sources(inputs):
    """Resolve only the selection supplied by Dolphin.

    Explicitly selected directories may be inspected nonrecursively.
    No internal source selection or directory navigation is provided.
    """
    seen = set()

    for raw in inputs:
        path = Path(os.path.abspath(raw))

        if path.is_symlink():
            continue

        if path.is_dir():
            with os.scandir(path) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        continue

                    if not entry.is_file(follow_symlinks=False):
                        continue

                    candidate = entry.path

                    if candidate not in seen:
                        seen.add(candidate)
                        yield candidate, True

        elif str(path) not in seen:
            seen.add(str(path))
            yield str(path), False



def require_raster_action_header(header):
    """Reject editable documents from raster editing actions."""
    from kim_process import is_psd_header
    from kim_xcf_source import is_xcf_header

    if is_psd_header(header) or is_xcf_header(header):
        raise ValueError(
            "Layered documents cannot be edited by this action. "
            "Convert to a raster image first."
        )


def require_raster_action_source(path):
    """Inspect a protected source without changing its access time."""
    from kim_process import check_source, source_token

    path = Path(path)
    with os.fdopen(open_inspection_fd(path), "rb") as stream:
        token = source_token(os.fstat(stream.fileno()))
        require_raster_action_header(os.pread(stream.fileno(), 26, 0))
        if source_token(os.fstat(stream.fileno())) != token:
            raise ValueError("Source changed during inspection")
    check_source(path, token)
