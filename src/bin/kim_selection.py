"""Protected, order-preserving selection inspection for image-only actions."""
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from kim_process import checkpoint, open_inspection_fd, run_process, trace_span


SELECTION_FILE_FLAG = "--selection-file"
_SELECTION_MAGIC = b"KIMNGSEL1\0"
_SELECTION_DIR_PREFIX = "kimng-selection-"
_SELECTION_FILENAME = "selection.bin"
_SELECTION_MAX_BYTES = 256 * 1024 * 1024
_SELECTION_MAX_AGE_SECONDS = 3600
_SELECTION_ARG_THRESHOLD_BYTES = 128 * 1024
_SELECTION_SINGLE_ARG_LIMIT = 64 * 1024


def _selection_temp_root() -> str:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        try:
            st = os.lstat(runtime)
            if (
                stat.S_ISDIR(st.st_mode)
                and st.st_uid == os.getuid()
                and (st.st_mode & 0o077) == 0
            ):
                return runtime
        except OSError:
            pass
    return tempfile.gettempdir()


def _cleanup_stale_selection_dirs(root: str) -> None:
    now = time.time()
    uid = os.getuid()
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                if not entry.name.startswith(_SELECTION_DIR_PREFIX):
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if (
                    not stat.S_ISDIR(st.st_mode)
                    or st.st_uid != uid
                    or (st.st_mode & 0o077) != 0
                    or (now - st.st_mtime) < _SELECTION_MAX_AGE_SECONDS
                ):
                    continue
                remove_selection_file(Path(entry.path) / _SELECTION_FILENAME)
    except OSError:
        pass


def remove_selection_file(path: os.PathLike[str] | str) -> None:
    """Safely remove an invocation-owned selection transport file and directory."""
    target = Path(path)
    parent = target.parent
    if (
        target.name != _SELECTION_FILENAME
        or not parent.name.startswith(_SELECTION_DIR_PREFIX)
    ):
        return

    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
    uid = os.getuid()
    dir_fd = -1
    try:
        dir_fd = os.open(parent, dir_flags)
        dir_st = os.fstat(dir_fd)
        if (
            not stat.S_ISDIR(dir_st.st_mode)
            or dir_st.st_uid != uid
            or (dir_st.st_mode & 0o077) != 0
        ):
            return
        try:
            entry_st = os.stat(_SELECTION_FILENAME, dir_fd=dir_fd, follow_symlinks=False)
            if (
                stat.S_ISREG(entry_st.st_mode)
                and entry_st.st_uid == uid
                and (entry_st.st_mode & 0o077) == 0
                and entry_st.st_nlink == 1
            ):
                os.unlink(_SELECTION_FILENAME, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
    except OSError:
        return
    finally:
        if dir_fd >= 0:
            os.close(dir_fd)

    try:
        os.rmdir(parent)
    except OSError:
        pass


def write_selection_file(paths) -> Path:
    """Write exact ordered image paths to a private NUL-delimited transport file."""
    encoded_paths = []
    for raw in paths:
        encoded = os.fsencode(os.fspath(raw))
        if not encoded or b"\0" in encoded:
            raise ValueError("Invalid path in selection transport.")
        encoded_paths.append(encoded)

    if not encoded_paths:
        raise ValueError("Selection transport requires at least one path.")

    root = _selection_temp_root()
    _cleanup_stale_selection_dirs(root)

    directory = Path(tempfile.mkdtemp(prefix=_SELECTION_DIR_PREFIX, dir=root))
    target = directory / _SELECTION_FILENAME
    dir_fd = -1
    file_fd = -1
    uid = os.getuid()
    try:
        os.chmod(directory, 0o700)
        dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
        dir_fd = os.open(directory, dir_flags)
        dir_st = os.fstat(dir_fd)
        if dir_st.st_uid != uid or (dir_st.st_mode & 0o077) != 0:
            raise OSError("Selection transport directory is not private.")

        file_fd = os.open(
            _SELECTION_FILENAME,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=dir_fd,
        )
        chunks = [
            _SELECTION_MAGIC,
            str(len(encoded_paths)).encode("ascii"),
            b"\0",
        ]
        for encoded in encoded_paths:
            chunks.append(encoded)
            chunks.append(b"\0")
        payload = b"".join(chunks)
        if len(payload) > _SELECTION_MAX_BYTES:
            raise ValueError("Selection transport exceeds maximum size.")

        view = memoryview(payload)
        written = 0
        while written < len(view):
            step = os.write(file_fd, view[written:])
            if step <= 0:
                raise OSError("Short write creating selection transport.")
            written += step
        return target
    except Exception:
        if file_fd >= 0:
            os.close(file_fd)
            file_fd = -1
        if dir_fd >= 0:
            os.close(dir_fd)
            dir_fd = -1
        remove_selection_file(target)
        raise
    finally:
        if file_fd >= 0:
            os.close(file_fd)
        if dir_fd >= 0:
            os.close(dir_fd)


def read_selection_file(path: os.PathLike[str] | str, *, remove: bool = True) -> tuple[str, ...]:
    """Read and validate exact paths from a private selection transport file."""
    target = Path(path)
    parent = target.parent
    uid = os.getuid()
    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
    dir_fd = -1
    file_fd = -1
    owned_transport = False

    try:
        dir_fd = os.open(parent, dir_flags)
        dir_st = os.fstat(dir_fd)
        if (
            not stat.S_ISDIR(dir_st.st_mode)
            or dir_st.st_uid != uid
            or (dir_st.st_mode & 0o077) != 0
        ):
            raise ValueError("Selection transport directory is not private.")

        file_fd = os.open(
            target.name,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=dir_fd,
        )
        file_st = os.fstat(file_fd)
        if (
            not stat.S_ISREG(file_st.st_mode)
            or file_st.st_uid != uid
            or (file_st.st_mode & 0o077) != 0
            or file_st.st_nlink != 1
        ):
            raise ValueError("Selection transport file failed safety checks.")

        owned_transport = (
            target.name == _SELECTION_FILENAME
            and parent.name.startswith(_SELECTION_DIR_PREFIX)
        )

        if file_st.st_size > _SELECTION_MAX_BYTES:
            raise ValueError("Selection transport exceeds maximum size.")

        chunks = []
        total = 0
        while True:
            chunk = os.read(file_fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > _SELECTION_MAX_BYTES:
                raise ValueError("Selection transport exceeds maximum size.")
            chunks.append(chunk)
        data = b"".join(chunks)
    finally:
        if file_fd >= 0:
            os.close(file_fd)
        if dir_fd >= 0:
            os.close(dir_fd)
        if remove and owned_transport:
            remove_selection_file(target)

    if not data.startswith(_SELECTION_MAGIC) or not data.endswith(b"\0"):
        raise ValueError("Malformed selection transport header.")

    body = data[len(_SELECTION_MAGIC):]
    count_end = body.find(b"\0")
    if count_end <= 0:
        raise ValueError("Malformed selection transport count.")

    count_bytes = body[:count_end]
    if not count_bytes.isascii() or not count_bytes.isdigit():
        raise ValueError("Malformed selection transport count.")
    expected_count = int(count_bytes)
    if expected_count <= 0:
        raise ValueError("Selection transport contains no paths.")

    entries = body[count_end + 1:-1].split(b"\0")
    if len(entries) != expected_count or any(not entry for entry in entries):
        raise ValueError("Malformed selection transport entries.")

    return tuple(os.fsdecode(entry) for entry in entries)


def should_use_selection_file(argv_prefix, paths) -> bool:
    """Return True when passing paths directly in argv risks hitting OS limits."""
    total = 0
    for arg in argv_prefix:
        total += len(os.fsencode(os.fspath(arg))) + 1
    for raw in paths:
        size = len(os.fsencode(os.fspath(raw)))
        if size > _SELECTION_SINGLE_ARG_LIMIT:
            return True
        total += size + 1
        if total > _SELECTION_ARG_THRESHOLD_BYTES:
            return True

    env_bytes = sum(
        len(os.fsencode(k)) + len(os.fsencode(v)) + 2
        for k, v in os.environ.items()
    )
    try:
        arg_max = os.sysconf("SC_ARG_MAX")
    except (AttributeError, OSError, ValueError):
        arg_max = 131072
    return (total + env_bytes) > (arg_max // 4)


def prepare_selection_arguments(argv_prefix, paths, *, force_file: bool = False) -> tuple[list[str], Path | None]:
    """Build subprocess argv using direct operands or a private selection file."""
    prefix = [os.fspath(arg) for arg in argv_prefix]
    items = [os.fspath(path) for path in paths]
    if not items:
        return prefix, None

    if force_file or should_use_selection_file(prefix, items):
        selection_file = write_selection_file(items)
        return [*prefix, SELECTION_FILE_FLAG, str(selection_file)], selection_file

    return [*prefix, "--", *items], None


def expand_selection_arguments(argv) -> list[str]:
    """Expand a leading --selection-file option into literal operands after '--'."""
    args = list(argv)
    boundary = args.index("--") if "--" in args else len(args)
    selection_path = None
    filtered = []
    index = 0

    while index < boundary:
        token = args[index]
        if token == SELECTION_FILE_FLAG:
            if selection_path is not None:
                raise ValueError("Duplicate --selection-file option.")
            if index + 1 >= boundary:
                raise ValueError("--selection-file requires a path.")
            selection_path = args[index + 1]
            index += 2
            continue
        filtered.append(token)
        index += 1

    if selection_path is None:
        return args

    paths = read_selection_file(selection_path, remove=True)
    trailing = args[boundary + 1:] if boundary < len(args) else []
    return [*filtered, "--", *trailing, *paths]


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
