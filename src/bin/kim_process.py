"""Headless tool execution, context-local cancellation/progress and diagnostics.

The shell job adapter owns its group; library/Qt callers own each tool group.
Codec decoding and profile decisions belong to their format-specific modules.
"""
import contextlib
import contextvars
import os
from pathlib import Path
import re
import stat
import signal
import selectors
import subprocess
import sys
import time


class ProcessError(ValueError):
    pass


class ProcessCancelled(ProcessError):
    """Raised exclusively when the active inspection/execution context is cancelled."""
    pass


_PROGRESS = contextvars.ContextVar('kim_image_progress', default=None)
_CANCELLED = contextvars.ContextVar('kim_image_cancelled', default=None)
_WARNINGS = contextvars.ContextVar('kim_image_warnings', default=None)
_SHELL_GROUP = contextvars.ContextVar('kim_shell_process_group', default=False)
DIGEST_WARNING = ('Photoshop staging reported a stale IPTC digest; this does not establish conflicting IPTC/XMP values. '
                  'KIMng has not synchronized or repaired these fields. Metadata is kept unless a removal step is selected.')


@contextlib.contextmanager
def inspection_context(progress=None, cancelled=None):
    tokens = (_PROGRESS.set(progress), _CANCELLED.set(cancelled))
    try:
        yield
    finally:
        _CANCELLED.reset(tokens[1]); _PROGRESS.reset(tokens[0])


def open_inspection_fd(path):
    """Caller owns a regular-file descriptor that can be passed directly as stdin."""
    noatime = getattr(os, 'O_NOATIME', None)
    if noatime is None:
        raise OSError('Protected source inspection is unavailable on this system')
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | noatime)
    except PermissionError as exc:
        raise PermissionError(f'Cannot inspect {path} without changing its access time') from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f'Expected a regular inspection source: {path}')
    except BaseException:
        os.close(fd)
        raise
    return fd


def cancelled():
    callback = _CANCELLED.get()
    return bool(callback and callback())


def checkpoint():
    if cancelled(): raise ProcessCancelled('Image processing cancelled')


def stage(message):
    checkpoint()
    callback = _PROGRESS.get()
    if callback: callback(message)
    elif os.environ.get('KIM_JOB_STAGE'): Path(os.environ['KIM_JOB_STAGE']).write_text(message)


def inspection_worker_count(count):
    """Conservative CPU-aware limit for protected metadata inspection."""
    try:
        cpus = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = os.cpu_count() or 1

    return max(1, min(count, 8, max(1, cpus // 2)))


@contextlib.contextmanager
def ordered_inspections(inspect, inputs, *, workers):
    """Yield ordered results with bounded admission and owned cancellation.

    Each task receives the caller's context. Closing the result iterator
    cancels outstanding work and waits for owned subprocess cleanup.
    """
    from concurrent.futures import ThreadPoolExecutor
    from collections import deque
    from threading import Event

    parent_cancelled = _CANCELLED.get()
    stopped = Event()

    def is_cancelled():
        return stopped.is_set() or bool(
            parent_cancelled and parent_cancelled()
        )

    def task(item):
        token = _CANCELLED.set(is_cancelled)
        try:
            checkpoint()
            result = inspect(item)
            checkpoint()
            return result
        finally:
            _CANCELLED.reset(token)

    source = iter(inputs)
    pending = deque()
    workers = max(1, int(workers))

    if workers == 1:
        def serial():
            for item in source:
                yield task(item)

        results = serial()
        try:
            yield results
        finally:
            stopped.set()
            results.close()
        return

    executor = ThreadPoolExecutor(
        max_workers=workers,
        thread_name_prefix='kimng-metadata-inspect',
    )

    def admit():
        checkpoint()

        try:
            item = next(source)
        except StopIteration:
            return

        context = contextvars.copy_context()
        pending.append(
            executor.submit(context.run, task, item)
        )

    def ordered():
        for _ in range(workers):
            admit()

        while pending:
            checkpoint()
            future = pending.popleft()
            result = future.result()
            checkpoint()
            yield result
            admit()

    results = ordered()

    try:
        yield results
    finally:
        stopped.set()
        results.close()

        for future in pending:
            future.cancel()

        executor.shutdown(
            wait=True,
            cancel_futures=True,
        )


def owned_exit(process):
    """Observe an owned leader without freeing its PID before group cleanup."""
    return os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)


def stop_owned_group(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return

    # Keep the leader unreaped until the group has stopped. A delegate can
    # ignore SIGTERM and close the pipes before communicate() sees it.
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if owned_exit(process):
            break
        time.sleep(.01)
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def abort_process(process, own_group, reap):
    """Terminate owned work without changing the caller's capture strategy."""
    if own_group:
        stop_owned_group(process)
        reap()
        return

    try:
        process.terminate()
    except ProcessLookupError:
        pass

    try:
        reap(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        reap()


def run_process(args, timeout=150, *, on_poll=None,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs):
    """Own delegates too; cancellation reaps the group before workspace cleanup."""
    own_group = not _SHELL_GROUP.get()
    process = subprocess.Popen(args, stdout=stdout, stderr=stderr,
                               start_new_session=own_group, **kwargs)
    started = time.monotonic()
    try:
        while True:
            callback = _CANCELLED.get()
            if callback and callback(): raise ProcessCancelled('Image processing cancelled')
            if time.monotonic() - started > timeout: raise subprocess.TimeoutExpired(args, timeout)
            try:
                stdout, stderr = process.communicate(timeout=.1)
                return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                if on_poll is not None:
                    on_poll()
                continue
    except BaseException:
        abort_process(process, own_group, process.communicate)
        raise


def run_bounded_process(args, *, stdin=None, limit, timeout=120,
                        own_group=None):
    """Capture bounded binary output with cancellation and owned cleanup."""
    if not isinstance(limit, int) or limit < 0:
        raise ValueError('Invalid process output limit')

    checkpoint()

    if own_group is None:
        own_group = not _SHELL_GROUP.get()

    process = subprocess.Popen(
        args, stdin=stdin, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, start_new_session=own_group,
    )

    outputs = [bytearray(), bytearray()]
    deadline = time.monotonic() + timeout

    def remaining():
        checkpoint()
        left = deadline - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired(args, timeout)
        return left

    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ, 0)
            selector.register(process.stderr, selectors.EVENT_READ, 1)

            while selector.get_map():
                for key, _ in selector.select(min(.1, remaining())):
                    checkpoint()
                    chunk = os.read(key.fileobj.fileno(), 65536)

                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue

                    if sum(map(len, outputs)) + len(chunk) > limit:
                        raise ProcessError(
                            'Process output exceeds the bounded metadata limit'
                        )

                    outputs[key.data].extend(chunk)

        while True:
            try:
                status = process.wait(timeout=min(.1, remaining()))
                break
            except subprocess.TimeoutExpired:
                continue

        return subprocess.CompletedProcess(
            args, status, bytes(outputs[0]), bytes(outputs[1])
        )

    except BaseException:
        abort_process(process, own_group, process.wait)
        raise

    finally:
        process.stdout.close()
        process.stderr.close()


def metadata_diagnostics(args, status, diagnostics):
    """Whitelist one successful ExifTool advisory, never a failed write or ICC warning.

    A stale Photoshop digest is not evidence that either metadata block is wrong.
    In particular, do not use -m or write a new digest to conceal that uncertainty.
    """
    if args[0] != 'exiftool' or status:
        return diagnostics
    remaining = []
    for line in diagnostics.splitlines():
        if re.fullmatch(r'Warning: IPTCDigest is not current\. XMP may be out of sync - .+', line):
            warnings = _WARNINGS.get()
            if warnings is not None:
                if DIGEST_WARNING not in warnings: warnings.append(DIGEST_WARNING)
                exact='IPTCDigest staging diagnostic: '+line
                if exact not in warnings: warnings.append(exact)
        else:
            remaining.append(line)
    return '\n'.join(remaining)


def session_warnings():
    return list(_WARNINGS.get() or [])


@contextlib.contextmanager
def warning_context():
    token = _WARNINGS.set([])
    try:
        yield
    finally:
        _WARNINGS.reset(token)


def add_warning(warning):
    warnings = _WARNINGS.get()
    if warnings is not None and warning not in warnings:
        warnings.append(warning)


def record_warnings(directory, source, identity, warnings):
    """Append source-attributed diagnostics; presentation groups categories later."""
    if not os.environ.get('KIM_PSD_CACHE'): return
    import json
    source=os.path.realpath(source)
    # stdin snapshots resolve back to the selected file on Linux. Never use the
    # derived TIFF/JPEG name as an additional affected source.
    with (Path(directory)/'warnings.jsonl').open('a') as log:
        for warning in warnings:
            log.write(json.dumps({'source':source,'identity':list(identity),'warning':warning})+'\n')


def is_psd_header(data):
    """Identify the Photoshop signature in an already-read header."""
    return data.startswith(b'8BPS')


def has_psd_signature(fd):
    """Borrow a protected descriptor, preserving its position."""
    return is_psd_header(os.pread(fd, 4, 0))


def psd_selection_status(paths, *, require_all=False):
    """Return 0 for a match, 1 for a mismatch and 125 for a protected I/O failure."""
    inspected = matched = 0
    failed = False
    for path in paths:
        try:
            fd = open_inspection_fd(path)
            try:
                matches = has_psd_signature(fd)
            finally:
                os.close(fd)
        except OSError as exc:
            if not failed:
                print(f'Source inspection: {path}: {exc}', file=sys.stderr)
            failed = True
            continue
        inspected += 1
        matched += matches

    if failed:
        return 125
    qualifies = matched == inspected if require_all else matched > 0
    return 0 if inspected and qualifies else 1


class PNGInspectionError(ValueError):
    """A PNG container could not be inspected safely."""


class _NotPNG(PNGInspectionError):
    """The protected read succeeded and the signature does not identify PNG."""


PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


def _png_chunks(fd):
    """Yield bounded PNG chunk headers without reading pixel payloads.

    The descriptor remains owned by the caller. Explicit-offset reads
    do not alter its current position. This is structural inspection,
    not a replacement for full image decoding or CRC validation.
    """
    if os.pread(fd, 8, 0) != PNG_SIGNATURE:
        raise _NotPNG('Invalid PNG signature')

    filesize = os.fstat(fd).st_size
    offset = 8

    while True:
        if offset + 12 > filesize:
            raise PNGInspectionError('Truncated PNG')

        header = os.pread(fd, 8, offset)

        if len(header) != 8:
            raise PNGInspectionError('Truncated PNG')

        length = int.from_bytes(header[:4], 'big')
        tag = header[4:8]

        if length > filesize - offset - 12:
            raise PNGInspectionError('Truncated PNG')

        yield tag, length, offset

        if tag == b'IEND':
            return
        offset += length + 12


def _apng_control(chunks, *, check_frame_order=False):
    """Consume up to the first control or image data. Return the chunk header offset."""
    try:
        for tag, length, offset in chunks:
            if tag == b'acTL':
                if length != 8:
                    raise PNGInspectionError('Invalid APNG control length')
                return offset
            if tag in (b'IDAT', b'IEND'):
                break
            if check_frame_order and tag == b'fcTL':
                raise PNGInspectionError('APNG frame control precedes animation control')
    except _NotPNG:
        pass
    return None


def has_apng_control_chunk(fd):
    """Take ownership of fd. Return a boolean, or raise on failed inspection."""
    try:
        return _apng_control(_png_chunks(fd)) is not None
    finally:
        os.close(fd)


def _png_payload(fd, offset, length):
    data = os.pread(fd, length, offset)
    if len(data) != length:
        raise PNGInspectionError('Truncated PNG payload')
    return data


def _apng_result(fd, mode):
    """Borrow fd. Return None for no match, otherwise the requested CLI value."""
    chunks = _png_chunks(fd)
    verify_frames = mode in ('apng-signature', 'apng-verified-plays')
    offset = _apng_control(chunks, check_frame_order=verify_frames)
    if offset is None or mode in ('has-apng', 'apng-offset'):
        return offset

    control = _png_payload(fd, offset + 8, 8)
    plays = int.from_bytes(control[4:], 'big')
    if not verify_frames:
        return plays

    count = 0
    declared = int.from_bytes(control[:4], 'big')
    records = ['ACTL:' + control.hex()]
    for tag, length, offset in chunks:
        if tag == b'acTL':
            raise PNGInspectionError('Duplicate APNG control')
        if tag == b'fcTL':
            if length != 26:
                raise PNGInspectionError('Invalid APNG frame control length')
            if count >= declared:
                raise PNGInspectionError('APNG frame count mismatch')
            frame = _png_payload(fd, offset + 12, 22)  # exclude the sequence number
            if mode == 'apng-signature':
                records.append(frame.hex())
            count += 1

    if not count or count != declared:
        raise PNGInspectionError('APNG frame count mismatch')
    return '\n'.join(records) if mode == 'apng-signature' else plays


def png_review_features(fd):
    """Borrow fd for the conversion planner's animation and transparency warnings."""
    animated = transparent = False
    for tag, _, _ in _png_chunks(fd):
        checkpoint()
        animated |= tag == b'acTL'
        transparent |= tag == b'tRNS'
    return animated, transparent


def inspect_still_png(fd):
    """Reject animation markers and incomplete PNG chunk structures.

    The caller retains ownership of the supplied descriptor.
    """
    for tag, length, _ in _png_chunks(fd):
        if tag in (b'acTL', b'fcTL', b'fdAT'):
            raise PNGInspectionError(
                'Animated PNG is unavailable in Recipes v1'
            )

        if tag == b'IEND' and length != 0:
            raise PNGInspectionError('Invalid PNG end chunk')


def _resize_source_stamp(info):
    if not stat.S_ISREG(info.st_mode):
        raise OSError('Expected a regular resize source')
    return f'{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}'


def _resize_apng_observation(source, previous):
    """Reuse only a successful review observation of this exact file identity."""
    if previous.startswith(('0 ', '1 ')):
        if previous[2:] == _resize_source_stamp(os.lstat(source)):
            return previous

    fd = open_inspection_fd(source)
    try:
        stamp = _resize_source_stamp(os.fstat(fd))
        animated = _apng_control(_png_chunks(fd)) is not None
        if _resize_source_stamp(os.lstat(source)) != stamp:
            raise OSError('Source changed during resize inspection')
    finally:
        os.close(fd)
    return f'{0 if animated else 1} {stamp}'


def _webp_read(fd, offset, size):
    data = os.pread(fd, size, offset)
    if len(data) != size:
        raise ValueError('Truncated WebP container')
    return data


def webp_chunks(fd):
    """Borrow a protected descriptor. Yield bounded payload ranges, excluding padding."""
    size = os.fstat(fd).st_size
    header = _webp_read(fd, 0, 12)
    if (header[:4] != b'RIFF' or header[8:] != b'WEBP'
            or int.from_bytes(header[4:8], 'little') + 8 != size):
        raise ValueError('Invalid WebP container')
    offset = 12
    while offset < size:
        checkpoint()
        header = _webp_read(fd, offset, 8)
        length = int.from_bytes(header[4:], 'little')
        payload = offset + 8
        offset = payload + length + length % 2
        if offset > size:
            raise ValueError('Truncated WebP chunk')
        yield header[:4], payload, length


def webp_extended_flags(fd, offset, length):
    if length != 10:
        raise ValueError('Invalid WebP extended header')
    return _webp_read(fd, offset, 1)[0]


def webp_review_features(fd):
    animated = transparent = False
    for tag, offset, length in webp_chunks(fd):
        animated |= tag in (b'acTL', b'ANIM', b'ANMF')
        if tag == b'ALPH':
            transparent = True
        elif tag == b'VP8X':
            flags = webp_extended_flags(fd, offset, length)
            transparent |= bool(flags & 0x10)
            animated |= bool(flags & 0x02)
        elif tag == b'VP8L' and length >= 5:
            prefix = _webp_read(fd, offset, 5)
            transparent |= prefix[0] == 0x2f and bool(prefix[4] & 0x10)
    return animated, transparent


def webp_animation_signature(fd):
    """0 animated, 1 still, 3 other container. Malformed input raises."""
    header = os.pread(fd, 12, 0)
    if header[:4] != b'RIFF':
        return 3, None
    if len(header) < 12:
        raise ValueError('Truncated RIFF header')
    if header[8:] != b'WEBP':
        return 3, None
    extended = animation = None
    frames = []
    still_payload = False
    for tag, offset, length in webp_chunks(fd):
        if tag == b'VP8X':
            if extended is not None or offset != 20 or length != 10:
                raise ValueError('Invalid WebP extended header')
            extended = _webp_read(fd, offset, 10)
        elif tag == b'ANIM':
            if not extended or not extended[0] & 2 or animation is not None or length != 6:
                raise ValueError('Invalid WebP animation control')
            animation = _webp_read(fd, offset, 6)
        elif tag == b'ANMF':
            if animation is None or length < 16:
                raise ValueError('Invalid WebP animation frame')
            frames.append(_webp_read(fd, offset, 16).hex())
        elif tag in (b'VP8 ', b'VP8L'):
            if still_payload or (extended and extended[0] & 2):
                raise ValueError('Unexpected top-level WebP image payload')
            prefix_size = 10 if tag == b'VP8 ' else 5
            if length < prefix_size:
                raise ValueError('Truncated WebP image header')
            prefix = _webp_read(fd, offset, prefix_size)
            if (tag == b'VP8 ' and prefix[3:6] != b'\x9d\x01\x2a'
                    or tag == b'VP8L' and prefix[0] != 0x2f):
                raise ValueError('Invalid WebP image header')
            still_payload = True
    if extended and extended[0] & 2:
        if not frames:
            raise ValueError('Missing WebP animation frames')
        return 0, '\n'.join(['VP8X:' + extended.hex(), 'ANIM:' + animation.hex(), *frames])
    if not still_payload:
        raise ValueError('Missing WebP image payload')
    return 1, None


def selection_identity_status(paths):
    """Follow aliases during selection only. Later authorization is independent."""
    seen = set()
    for path in paths:
        try:
            info = os.stat(path)
            if not stat.S_ISREG(info.st_mode):
                raise OSError('Expected a regular file')
        except OSError as exc:
            print(f'Selection inspection: {path}: {exc}', file=sys.stderr)
            return 125
        identity = info.st_dev, info.st_ino
        if identity in seen:
            return 1
        seen.add(identity)
    return 0


def _cli(argv):
    """Inspection exits: 0 match, 1 inspected nonmatch, 125 unavailable or malformed.

    Value modes print only a complete result. Errors go to stderr.
    run-stdin retains the executed command's exit status.
    """
    if len(argv) < 2:
        return 2
    mode, source = argv[0], argv[1]
    if mode == 'webp-signature':
        if len(argv) != 2:
            return 2
        try:
            fd = open_inspection_fd(source)
            try:
                status, signature = webp_animation_signature(fd)
            finally:
                os.close(fd)
        except (ValueError, OSError, MemoryError) as exc:
            print(f'Source inspection: {source}: {exc}', file=sys.stderr)
            return 125
        if signature is not None:
            print(signature)
        return status
    if mode == 'selection-identities':
        return selection_identity_status(argv[1:])
    if mode in ('is-psd', 'any-psd', 'all-psd'):
        paths = [source] if mode == 'is-psd' else argv[1:]
        return psd_selection_status(paths, require_all=mode == 'all-psd')
    if mode == 'resize-apng-batch':
        # argv preserves paths. stdin carries only prior, positional review records.
        for path in argv[1:]:
            previous = sys.stdin.readline().rstrip('\n')
            try:
                record = _resize_apng_observation(path, previous)
            except (OSError, PNGInspectionError) as exc:
                print(f'Source inspection: {path}: {exc}', file=sys.stderr)
                record = '125'
            sys.stdout.buffer.write(record.encode('ascii') + b'\0')
        return 0
    if mode in ('has-apng', 'apng-offset', 'apng-plays', 'apng-signature', 'apng-verified-plays'):
        try:
            fd = open_inspection_fd(source)
            try:
                value = _apng_result(fd, mode)
            finally:
                os.close(fd)
        except (OSError, PNGInspectionError, MemoryError) as exc:
            print(f'Source inspection: {source}: {exc}', file=sys.stderr)
            return 125
        if value is None:
            return 1
        if mode != 'has-apng':
            print(value)
        return 0
    try:
        fd = open_inspection_fd(source)
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        return 125
    if mode == 'run-stdin':
        if len(argv) < 4 or argv[2] != '--':
            os.close(fd)
            return 2
        cmd = argv[3:]
        try:
            os.dup2(fd, 0)
            os.set_inheritable(0, True)
        finally:
            if fd != 0:
                os.close(fd)
        os.execvp(cmd[0], cmd)
    os.close(fd)
    return 2




def rename_no_replace(source_fd, source_name, parent_fd, target, *,
                      label="Publication", availability=None):
    """Atomically publish a reviewed file or directory on the same filesystem."""
    import ctypes
    import errno

    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = getattr(libc, "renameat2", None)
    if renameat2 is None:
        raise RuntimeError(
            f"Safe no-replace {availability or label} publication is unavailable on this system")
    renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                          ctypes.c_char_p, ctypes.c_uint]
    renameat2.restype = ctypes.c_int
    if renameat2(source_fd, os.fsencode(source_name), parent_fd,
                 os.fsencode(target.name), 1) != 0:
        error = ctypes.get_errno()
        if error == errno.EEXIST:
            raise FileExistsError(f"{label} destination appeared after review: {target}")
        raise OSError(error, os.strerror(error), str(target))


def _open_directory_chain(path: Path) -> int:
    """Open every component without following symlinks; return the pinned fd."""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open("/", flags)
    try:
        for component in path.parts[1:]:
            next_fd = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except Exception:
        os.close(fd)
        raise

def validate_publication_component(
    name, *, error_type=ProcessError
):
    """Require one safe destination filename component."""
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or "/" in name
        or chr(92) in name
        or chr(0) in name
        or chr(10) in name
        or chr(13) in name
    ):
        raise error_type("Expected one safe filename component")

    return name


def validate_workflow_text(value, limit=500, *, error_type=ProcessError):
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 for c in value):
        raise error_type('Invalid text')
    return value


def validate_workflow_component(
    value, *, error_type=ProcessError
):
    validate_workflow_text(
        value, 180, error_type=error_type
    )

    return validate_publication_component(
        value, error_type=error_type
    )


def publish_completed_file(stage, directory_fd, name, *, error_type=ProcessError):
    """Publish a completed file with one atomic no-replace link; never renumber.

    The private stage remains until caller cleanup. After linking, failures must
    never remove the final entry: it is already a successfully published output.
    """
    import errno

    validate_publication_component(
        name, error_type=error_type
    )
    stage_fd = os.open(stage, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(stage_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size == 0 or info.st_nlink != 1:
            raise error_type('Missing or invalid staged output')
        if info.st_dev != os.fstat(directory_fd).st_dev:
            raise error_type('Unsupported destination filesystem: staging must be on the destination filesystem')
        try:
            os.fsync(stage_fd)
            # Check directory fsync support before making anything visible.
            os.fsync(directory_fd)
        except OSError as exc:
            if exc.errno in (errno.EINVAL, errno.EOPNOTSUPP, errno.ENOSYS):
                raise error_type('Unsupported destination filesystem: completed-file durability synchronization unavailable: ' + str(exc)) from exc
            raise
        if source_token(os.stat(stage, follow_symlinks=False)) != source_token(info):
            raise error_type('Staged output changed before publication')
        checkpoint()
    finally:
        os.close(stage_fd)
    # All writers and the synchronization descriptor are closed before linking.
    try:
        os.link(stage, name, dst_dir_fd=directory_fd, follow_symlinks=False)
    except FileExistsError as exc:
        raise error_type('Output collision: approved filename already exists: ' + name) from exc
    except OSError as exc:
        if exc.errno in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOSYS, errno.EXDEV, errno.EINVAL):
            raise error_type('Unsupported destination filesystem: atomic no-replace hard-link publication unavailable: ' + str(exc)) from exc
        raise
    return name


@contextlib.contextmanager
def private_stage_workspace(parent, *, report_cleanup=False):
    """Own and clean a destination-local private staging directory."""
    import shutil
    import tempfile

    checkpoint()
    parent = Path(parent)
    parent_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
    pinned_parent = Path(f"/proc/{os.getpid()}/fd/{parent_fd}")

    try:
        name = Path(tempfile.mkdtemp(
            prefix=".kimng-stage.", dir=pinned_parent,
        )).name
        fd = os.open(
            name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            dir_fd=parent_fd,
        )
        try:
            opened = os.fstat(fd)
            if opened.st_uid != os.geteuid() or stat.S_IMODE(opened.st_mode) != 0o700:
                raise ProcessError("Staging directory is not private")
            try:
                yield parent / name
            finally:
                for child in os.listdir(fd):
                    try:
                        info = os.stat(child, dir_fd=fd, follow_symlinks=False)
                        if stat.S_ISDIR(info.st_mode):
                            shutil.rmtree(child, dir_fd=fd)
                        else:
                            os.unlink(child, dir_fd=fd)
                    except FileNotFoundError:
                        continue
                try:
                    named = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
                    if (named.st_dev, named.st_ino) == (opened.st_dev, opened.st_ino):
                        os.rmdir(name, dir_fd=parent_fd)
                    elif report_cleanup:
                        raise OSError("The stage directory was replaced. The new entry was retained.")
                except FileNotFoundError:
                    if report_cleanup:
                        raise OSError("The owned stage directory disappeared during cleanup.") from None
        finally:
            os.close(fd)
    finally:
        os.close(parent_fd)


if __name__ == '__main__':
    raise SystemExit(_cli(sys.argv[1:]))


def stat_identity(info):
    """Eight-field identity used by reviewed image plans."""
    return [info.st_dev, info.st_ino, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns,
            info.st_mode, info.st_uid, info.st_gid]


def descriptor_identity(fd):
    return stat_identity(os.fstat(fd))


def source_token(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Source must be an independent regular file')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

def check_source(source, expected):
    if source_token(source.lstat()) != expected:
        raise ValueError('Source changed since inspection')


def composition_stage(message, completed, total):
    """Report structured rendering progress to composition jobs."""
    checkpoint()

    percent = (
        max(0, min(100, int(completed * 100 / total)))
        if total > 0 else -1
    )

    callback = _PROGRESS.get()

    if callback:
        callback(message, percent)
    else:
        stage(message)
