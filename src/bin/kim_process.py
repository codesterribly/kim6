"""Headless tool execution, context-local cancellation/progress and diagnostics.

The shell job adapter owns its group; library/Qt callers own each tool group.
Codec decoding and profile decisions belong to their format-specific modules.
"""
from collections import OrderedDict, namedtuple
import contextlib
import contextvars
import os
from pathlib import Path
import re
import shutil
import stat
import signal
import selectors
import subprocess
import sys
import threading
import time


from kim_settings_file import execution_tracing_enabled

_TRACE_ENABLED = execution_tracing_enabled()

if _TRACE_ENABLED:
    from kim_trace import (
        begin_process as _trace_begin,
        end_process as _trace_end,
        process_launched as _trace_launch,
        set_stage as _trace_stage,
    )


if _TRACE_ENABLED:
    from kim_trace import (
        timed_span as trace_span,
        count_event as trace_count,
        milestone as trace_milestone,
        record_interval as trace_interval,
        phase_scope as trace_phase_scope,
    )
    trace_clock = time.perf_counter_ns
else:
    def trace_span(name, *, detail=True):
        return lambda function: function

    def trace_count(name, amount=1):
        pass

    def trace_milestone(name):
        pass

    def trace_clock():
        return None

    def trace_interval(name, started, *, detail=True):
        pass

    def trace_phase_scope(phase, *, default_only=False):
        return contextlib.nullcontext()


def _trace_owned_process(function):
    if not _TRACE_ENABLED:
        return function

    from functools import wraps

    @wraps(function)
    def traced(args, *positional, **keywords):
        token = _trace_begin(args)
        outcome = "failed"

        try:
            result = function(args, *positional, **keywords)
            outcome = (
                "completed" if result.returncode == 0 else "failed"
            )
            return result
        except ProcessCancelled:
            outcome = "cancelled"
            raise
        except subprocess.TimeoutExpired:
            outcome = "timeout"
            raise
        finally:
            _trace_end(token, outcome)

    return traced


def spawn_observed(args, **kwargs):
    """Observe a direct launch without taking ownership from the caller."""
    if not _TRACE_ENABLED:
        return subprocess.Popen(args, **kwargs)

    token = _trace_begin(args)
    outcome = "failed"
    try:
        process = subprocess.Popen(args, **kwargs)
        _trace_launch(args)
        outcome = "completed"
        return process
    finally:
        _trace_end(token, outcome)


@_trace_owned_process
def run_observed(args, **kwargs):
    """Observe a direct subprocess.run without changing its handling."""
    try:
        result = subprocess.run(args, **kwargs)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        if _TRACE_ENABLED:
            _trace_launch(args)
        raise
    if _TRACE_ENABLED:
        _trace_launch(args)
    return result


class ProcessError(ValueError):
    pass


class ProcessCancelled(ProcessError):
    """Raised exclusively when the active inspection/execution context is cancelled."""
    pass


_ENCODER_THREADS = contextvars.ContextVar(
    'kim_encoder_threads', default=None
)


@contextlib.contextmanager
def encoder_thread_context(threads=None):
    """Limit compatible owned encoders for one execution context."""
    token = _ENCODER_THREADS.set(threads)

    try:
        yield
    finally:
        _ENCODER_THREADS.reset(token)


_CapabilityCacheInfo = namedtuple(
    "CapabilityCacheInfo", ("hits", "misses", "maxsize", "currsize")
)


def backend_executable_identity(command, *, env_keys=(), env=None):
    """Return a verified executable + configuration identity tuple, or None.

    Limitations: captures resolved executable path, filesystem stat identity
    (dev, ino, size, mtime_ns, ctime_ns), and relevant environment variables.
    In-place edits to system-wide backend configuration files (such as
    /etc/ImageMagick-7/policy.xml) without changing the executable or
    configuration environment variables are not detected automatically.
    """
    source_env = os.environ if env is None else env
    executable = shutil.which(
        str(command),
        path=source_env.get("PATH"),
    )
    if executable is None:
        return None

    try:
        resolved = str(Path(executable).resolve(strict=True))
        observed = os.stat(resolved)
    except OSError:
        return None

    env_tuple = tuple(
        (key, source_env.get(key))
        for key in sorted(env_keys)
    )
    return (
        executable,
        resolved,
        observed.st_dev,
        observed.st_ino,
        observed.st_size,
        observed.st_mtime_ns,
        observed.st_ctime_ns,
        env_tuple,
    )


class _InFlightCapability:
    __slots__ = ("done", "has_value", "value")

    def __init__(self):
        self.done = threading.Event()
        self.has_value = False
        self.value = None


class SingleFlightCapabilityCache:
    """Bounded, thread-safe, single-flight cache for backend capability probes.

    Concurrent callers for the same cold key share one probe. Different keys
    probe concurrently without global serialization. Waiters remain
    cancellable, failed or cancelled probes never poison the cache, and a
    failed/cancelled leader never strands waiting callers.
    """

    def __init__(self, *, maxsize=16):
        if maxsize < 1:
            raise ValueError("Capability cache maxsize must be positive")
        self.maxsize = int(maxsize)
        self._lock = threading.Lock()
        self._values = OrderedDict()
        self._inflight = {}
        self._hits = 0
        self._misses = 0

    def get_or_probe(self, key, probe, *, revalidate=None):
        """Return a cached capability value or execute one single-flight probe."""
        while True:
            checkpoint()
            leader = False
            slot = None

            with self._lock:
                if key in self._values:
                    self._hits += 1
                    trace_count("cache.capability.hit", 1)
                    self._values.move_to_end(key)
                    return self._values[key]

                slot = self._inflight.get(key)
                if slot is None:
                    self._misses += 1
                    trace_count("cache.capability.miss", 1)
                    slot = _InFlightCapability()
                    self._inflight[key] = slot
                    leader = True

            if not leader:
                while not slot.done.wait(timeout=0.05):
                    checkpoint()
                checkpoint()
                if revalidate is not None and not revalidate():
                    raise ValueError("Backend identity changed while waiting for capability probe")
                if slot.has_value:
                    with self._lock:
                        self._hits += 1
                        trace_count("cache.capability.hit", 1)
                    return slot.value
                # Leader failed or was cancelled; loop to re-check or elect new leader.
                continue

            try:
                value = probe()
                checkpoint()
                if revalidate is not None and not revalidate():
                    raise ValueError("Backend identity changed during capability probe")
                with self._lock:
                    slot.value = value
                    slot.has_value = True
                    self._values[key] = value
                    self._values.move_to_end(key)
                    while len(self._values) > self.maxsize:
                        self._values.popitem(last=False)
                return value
            finally:
                with self._lock:
                    if self._inflight.get(key) is slot:
                        del self._inflight[key]
                slot.done.set()

    def clear(self):
        with self._lock:
            self._values.clear()
            self._hits = 0
            self._misses = 0

    def cache_info(self):
        with self._lock:
            return _CapabilityCacheInfo(
                self._hits, self._misses, self.maxsize, len(self._values)
            )

    def __len__(self):
        with self._lock:
            return len(self._values)


_DJXL_CAPABILITY_CACHE = SingleFlightCapabilityCache(maxsize=16)
_MAGICK_FORMAT_CACHE = SingleFlightCapabilityCache(maxsize=8)
_MAGICK_QUANTUM_CACHE = SingleFlightCapabilityCache(maxsize=8)


def _djxl_thread_option_supported(executable, identity):
    """Probe optional djxl --num_threads capability for one verified executable."""
    key = (executable, identity)

    def probe():
        with trace_phase_scope("admission", default_only=True):
            result = run_process(
                [executable, "-v", "-v", "--help"],
                timeout=15,
            )
        if result.returncode != 0:
            raise ValueError("djxl capability probe failed")
        output = result.stdout + result.stderr
        return bool(re.search(rb"--num_threads\b", output))

    def revalidate():
        try:
            resolved = str(Path(executable).resolve(strict=True))
            observed = os.stat(resolved)
        except OSError:
            return False
        return (
            resolved,
            observed.st_dev,
            observed.st_ino,
            observed.st_size,
            observed.st_mtime_ns,
            observed.st_ctime_ns,
        ) == identity

    try:
        return _DJXL_CAPABILITY_CACHE.get_or_probe(
            key, probe, revalidate=revalidate
        )
    except ProcessCancelled:
        raise
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


_djxl_thread_option_supported.cache_clear = _DJXL_CAPABILITY_CACHE.clear
_djxl_thread_option_supported.cache_info = _DJXL_CAPABILITY_CACHE.cache_info


def djxl_thread_option_supported(command):
    """Resolve the installed decoder before probing its options."""
    backend = backend_executable_identity(command)
    if backend is None:
        return False
    return _djxl_thread_option_supported(backend[0], backend[1:7])


def encoder_process_arguments(args, env=None):
    """Apply experimental thread limits without global environment changes."""
    threads = _ENCODER_THREADS.get()

    if threads is None or not args:
        return args, env

    executable = Path(str(args[0])).name

    if executable == "magick":
        env = dict(os.environ if env is None else env)

        env["MAGICK_THREAD_LIMIT"] = str(threads)
        env["OMP_NUM_THREADS"] = str(threads)

    elif executable == "cjxl" and not any(str(arg).startswith("--num_threads") for arg in args):
        args = [*args, f"--num_threads={threads}"]
    elif executable == "djxl":
        # Capability probes themselves must not receive
        # the optional argument they are testing.
        if (
            not any(
                str(arg) in ("-h", "--help", "-V", "--version")
                for arg in args[1:]
            )
            and not any(
                str(arg).startswith("--num_threads")
                for arg in args[1:]
            )
            and djxl_thread_option_supported(str(args[0]))
        ):
            args = [
                *args,
                f"--num_threads={threads}",
            ]

    return args, env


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
    if _TRACE_ENABLED:
        _trace_stage(message)
    checkpoint()
    callback = _PROGRESS.get()
    if callback: callback(message)
    elif os.environ.get('KIM_JOB_STAGE'): Path(os.environ['KIM_JOB_STAGE']).write_text(message)


def inspection_worker_count(count, *, ceiling=8):
    """CPU-aware limit for protected metadata inspection."""
    try:
        cpus = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = os.cpu_count() or 1

    budget = cpus if ceiling > 8 else max(1, cpus // 2)
    return max(1, min(count, ceiling, budget))



def review_inspection_worker_count(count):
    """Existing Resize/Convert review admission policy."""
    if count < 4:
        return 1
    try:
        requested = int(os.environ.get("KIMNG_REVIEW_WORKERS", "3"))
    except ValueError:
        requested = 3
    return max(1, min(requested, 4, os.cpu_count() or 1))


def derivative_worker_budget(
    entries, requested, *,
    worker_ceiling=4,
    cpus_per_worker=4,
):
    """Estimate conservative concurrency for qualified still images.

    Admission estimates are not enforced codec memory ceilings.
    Missing observations retain sequential execution.
    """
    import shutil
    import tempfile

    report = {
        "requested_workers": requested,
        "workers": 1,
        "entries": len(entries),
        "worker_ceiling": worker_ceiling,
        "cpus_per_worker": cpus_per_worker,
        "reason": "Sequential execution",
    }

    if requested <= 1 or len(entries) <= 1:
        return report

    try:
        cpus = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = os.cpu_count() or 1

    try:
        available = next(
            int(line.split()[1]) * 1024
            for line in Path("/proc/meminfo").read_text().splitlines()
            if line.startswith("MemAvailable:")
        )

        # Account for a readable cgroup v2 resource limit.
        cpu_limit = Path("/sys/fs/cgroup/cpu.max")

        if cpu_limit.is_file():
            quota, period = cpu_limit.read_text().split()

            if quota != "max":
                cpus = min(
                    cpus,
                    max(1, int(quota) // int(period)),
                )

        memory_limit = Path("/sys/fs/cgroup/memory.max")
        memory_current = Path("/sys/fs/cgroup/memory.current")

        if memory_limit.is_file() and memory_current.is_file():
            maximum = memory_limit.read_text().strip()

            if maximum != "max":
                available = min(
                    available,
                    max(
                        0,
                        int(maximum)
                        - int(memory_current.read_text().strip()),
                    ),
                )

        largest_memory = 0
        largest_scratch = 0
        scratch = {}

        def observe_storage(directory):
            directory = Path(directory).resolve(strict=True)
            device = directory.stat().st_dev

            if device not in scratch:
                scratch[device] = shutil.disk_usage(directory).free

        observe_storage(tempfile.gettempdir())

        for entry in entries:
            facts = entry["preview_source"]
            width = facts["width"]
            height = facts["height"]
            size = entry["identity"][2]

            if (
                type(width) is not int
                or type(height) is not int
                or width <= 0
                or height <= 0
                or size <= 0
                or facts.get("frames") != 1
                or facts.get("animated")
            ):
                raise ValueError("Incomplete still-image observations")

            output_width = facts.get("output_width", width)
            output_height = facts.get("output_height", height)

            if (
                type(output_width) is not int
                or type(output_height) is not int
                or output_width <= 0
                or output_height <= 0
            ):
                raise ValueError("Incomplete output geometry")

            # Enlargement can dominate the resource requirement.
            # Preserve the established Convert estimate when source
            # and output dimensions are equal.
            pixels = max(
                width * height,
                output_width * output_height,
            )

            largest_memory = max(
                largest_memory,
                pixels * 96 + size * 3 + 256 * 1024 ** 2,
            )

            largest_scratch = max(
                largest_scratch,
                pixels * 48 + size * 4 + 128 * 1024 ** 2,
            )

            observe_storage(Path(entry["target"]).parent)

        free_scratch = min(scratch.values())

        memory_budget = available // 3
        scratch_budget = free_scratch // 3

        workers = max(
            1,
            min(
                requested,
                len(entries),
                max(1, worker_ceiling),
                max(1, cpus // max(1, cpus_per_worker)),
                memory_budget // largest_memory,
                scratch_budget // largest_scratch,
            ),
        )

        report.update(
            workers=workers,
            cpu_allowance=cpus,
            memory_available_bytes=available,
            memory_budget_bytes=memory_budget,
            scratch_available_bytes=free_scratch,
            estimated_peak_job_bytes=largest_memory,
            estimated_scratch_job_bytes=largest_scratch,
            reason=(
                "Qualified concurrent experiment"
                if workers > 1
                else "Resource admission retained sequential execution"
            ),
        )

    except (
        OSError, ValueError, KeyError,
        TypeError, StopIteration, ZeroDivisionError,
    ) as error:
        report["reason"] = (
            "Resource observations unavailable: "
            + type(error).__name__
        )

    return report


@contextlib.contextmanager
def ordered_inspections(
    inspect, inputs, *, workers, settle_started=False,
    completion_order=False, span_name=None,
):
    """Yield ordered results with bounded admission and owned cancellation.

    Each task receives the caller's context. Closing the result iterator
    cancels outstanding work and waits for owned subprocess cleanup.

    settle_started preserves terminal execution outcomes after
    cancellation, including successfully published derivatives.
    Such tasks own their internal cancellation checkpoints.
    Inspection retains its original cancellation behavior.

    Completion-order delivery replenishes available worker
    slots without waiting for an earlier input. Consumers
    requiring final selection order restore it separately.
    """
    from concurrent.futures import (
        FIRST_COMPLETED,
        ThreadPoolExecutor,
        wait,
    )
    from collections import deque
    from threading import Event

    parent_cancelled = _CANCELLED.get()
    stopped = Event()

    def is_cancelled():
        return stopped.is_set() or bool(
            parent_cancelled and parent_cancelled()
        )

    if span_name is None:
        span_name = "execution.worker" if settle_started else "inspection.worker"

    @trace_span(span_name)
    def task(item):
        token = _CANCELLED.set(is_cancelled)
        try:
            if settle_started:
                return inspect(item)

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
                if settle_started and is_cancelled():
                    break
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
        if settle_started:
            if is_cancelled():
                return
        else:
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
            if not settle_started:
                checkpoint()

            future = pending.popleft()
            result = future.result()

            if not settle_started:
                checkpoint()

            yield result
            admit()

    def completed():
        for _ in range(workers):
            admit()

        while pending:
            if not settle_started:
                checkpoint()

            ready, _ = wait(
                tuple(pending),
                return_when=FIRST_COMPLETED,
            )

            # The queue contains at most the admitted worker
            # count. Preserve submission order for futures
            # observed ready in the same completion cycle.
            for future in tuple(pending):
                if future not in ready:
                    continue

                result = future.result()
                pending.remove(future)

                if not settle_started:
                    checkpoint()

                yield result
                admit()

    results = completed() if completion_order else ordered()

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


@trace_span("cleanup.subprocess_abort", detail=False)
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


@_trace_owned_process
def run_process(args, timeout=150, *, on_poll=None,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs):
    """Own delegates too; cancellation reaps the group before workspace cleanup."""
    own_group = not _SHELL_GROUP.get()

    args, effective_env = encoder_process_arguments(
        args, kwargs.get("env")
    )

    if effective_env is not None:
        kwargs["env"] = effective_env

    process = subprocess.Popen(args, stdout=stdout, stderr=stderr,
                               start_new_session=own_group, **kwargs)
    if _TRACE_ENABLED:
        _trace_launch(args)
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


@_trace_owned_process
def run_bounded_process(args, *, stdin=None, limit, timeout=120,
                        own_group=None, on_poll=None):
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

    if _TRACE_ENABLED:
        _trace_launch(args)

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
                if on_poll is not None:
                    on_poll()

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
                if on_poll is not None:
                    on_poll()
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


def png_review_features(fd, *, timing=None):
    """Inspect animation and transparency; optionally collect APNG timing."""
    animated = transparent = False
    declared_frames = None
    plays = None
    delays = []
    issues = set()
    sequence = 0

    for tag, length, header_offset in _png_chunks(fd):
        checkpoint()

        # PNG iteration returns the chunk header offset.
        # Skip the four-byte length and four-byte type.
        offset = header_offset + 8

        animated |= tag == b'acTL'
        transparent |= tag == b'tRNS'

        if timing is None:
            continue

        if tag == b'acTL':
            if length != 8 or declared_frames is not None:
                issues.add("Invalid or repeated APNG animation control")
                continue

            data = os.pread(fd, 8, offset)

            if len(data) != 8:
                issues.add("Incomplete APNG animation control")
                continue

            declared_frames = int.from_bytes(data[:4], "big")
            plays = int.from_bytes(data[4:8], "big")

            if declared_frames == 0:
                issues.add("APNG declares zero animation frames")

        elif tag == b'fcTL':
            if length != 26:
                issues.add("Invalid APNG frame control length")
                continue

            data = os.pread(fd, 26, offset)

            if len(data) != 26:
                issues.add("Incomplete APNG frame control")
                continue

            observed_sequence = int.from_bytes(data[:4], "big")

            if observed_sequence != sequence:
                issues.add("APNG frame sequence is inconsistent")

            sequence = observed_sequence + 1

            numerator = int.from_bytes(data[20:22], "big")
            denominator = int.from_bytes(data[22:24], "big") or 100

            if len(delays) < 10000:
                delays.append(numerator / denominator)
            elif len(delays) == 10000:
                issues.add("APNG timing inventory exceeds inspection limit")
                delays.append(None)

        elif tag == b'fdAT':
            if length < 4:
                issues.add("Invalid APNG frame data length")
                continue

            data = os.pread(fd, 4, offset)

            if len(data) != 4:
                issues.add("Incomplete APNG frame sequence")
                continue

            observed_sequence = int.from_bytes(data, "big")

            if observed_sequence != sequence:
                issues.add("APNG frame sequence is inconsistent")

            sequence = observed_sequence + 1

    if timing is not None and animated:
        if (
            None not in delays
            and declared_frames != len(delays)
        ):
            issues.add("APNG declared and observed frame counts differ")

        timing.update(
            frames=len(delays),
            declared_frames=declared_frames,
            delays=delays,
            plays=plays,
            issues=sorted(issues),
        )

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


def webp_review_features(fd, *, timing=None):
    """Inspect WebP features and optionally collect animation timing."""
    animated = transparent = False
    delays = []
    issues = set()
    loops = None
    animation_control_seen = False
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

        if timing is None:
            continue

        if tag == b'ANIM':
            if length != 6 or animation_control_seen:
                issues.add("Invalid or repeated WebP animation control")
                continue

            data = _webp_read(fd, offset, 6)

            loops = int.from_bytes(data[4:6], "little")
            animation_control_seen = True

        elif tag == b'ANMF':
            if length < 16:
                issues.add("Incomplete WebP animation frame header")
                continue

            data = _webp_read(fd, offset, 16)

            duration = int.from_bytes(
                data[12:15], "little"
            )

            if len(delays) < 10000:
                delays.append(duration / 1000)
            elif len(delays) == 10000:
                issues.add("WebP timing inventory exceeds inspection limit")
                delays.append(None)

    if timing is not None and animated:
        if not animation_control_seen:
            issues.add("WebP animation control is missing")

        if not delays:
            issues.add("No WebP animation frames observed")

        timing.update(
            frames=len(delays),
            delays=delays,
            plays=loops,
            issues=sorted(issues),
        )

    return animated, transparent


def webp_animation_signature(fd, *, expected_still_payload=None):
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
            if expected_still_payload is not None and tag != expected_still_payload:
                raise ValueError('Encoded WebP mode differs from reviewed settings.')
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




def _cli(argv):
    """Dispatcher PSD inspection: match, nonmatch or unsafe input."""
    if len(argv) < 2 or argv[0] != 'any-psd':
        return 2
    return psd_selection_status(argv[1:])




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


def publish_completed_file(
    stage, directory_fd, name, *, error_type=ProcessError, revalidate=None,
):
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
        if revalidate is not None:
            revalidate()
        try:
            current = source_token(os.stat(stage, follow_symlinks=False))
        except (FileNotFoundError, ValueError) as exc:
            raise error_type('Staged output changed before publication') from exc
        if current != source_token(info):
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
                cleanup_started = trace_clock()
                try:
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
                    trace_interval("cleanup.stage", cleanup_started, detail=False)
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


def full_stat_identity(info):
    """Ten-field read-only inspection identity including nlink and atime."""
    return (
        info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
        info.st_uid, info.st_gid, info.st_size,
        info.st_atime_ns, info.st_mtime_ns, info.st_ctime_ns,
    )


def identity(path):
    info=os.lstat(path)
    if stat.S_ISLNK(info.st_mode): reason = 'is a symbolic link'
    elif stat.S_ISDIR(info.st_mode): reason = 'is a folder, not an image or GPX file'
    elif not stat.S_ISREG(info.st_mode): reason = 'is not a regular file'
    elif info.st_nlink != 1: reason = 'has ' + str(info.st_nlink) + ' hard links'
    else: reason = None
    if reason: raise ValueError(str(path) + ': ' + reason + '. Select an independent regular file.')
    return stat_identity(info)


@contextlib.contextmanager
def inspection_path(path):
    # Inspect through an inherited descriptor so even access times stay intact.
    # Fail closed when the filesystem/user cannot provide O_NOATIME.
    try: fd=open_inspection_fd(path)
    except PermissionError as exc:
        raise ValueError('Cannot inspect this source without changing its access time. Preview requires ownership or permission for read-only, no-access-time inspection: '+str(path)) from exc
    try: yield f'/proc/self/fd/{fd}',fd
    finally: os.close(fd)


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
        if _TRACE_ENABLED:
            _trace_stage(message)
        callback(message, percent)
    else:
        stage(message)
