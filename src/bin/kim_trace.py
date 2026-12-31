"""Opt-in, privacy-preserving runtime performance tracing."""

import atexit
import bisect
import collections
import contextvars
import json
import os
from pathlib import Path
import tempfile
import resource
import stat
import sys
import re
import threading
import time


from kim_settings_file import (
    execution_tracing_enabled,
    execution_trace_origin,
    execution_trace_launch,
)

ENABLED = execution_tracing_enabled()

# Bound detailed events independently of complete aggregate counts.
MAX_EVENTS = 2048
MAX_EVENTS_PER_GROUP = 64

# Aggregate timing is independent of sampled timeline events.
# Bound disjoint merged intervals per accounting collection.
MAX_ACCOUNTING_INTERVALS = 32768
MAX_REPORTS = 50
_REPORT_FILES = frozenset({
    "report.json", "report.txt", "timeline.json",
    "complete",
})
_REPORT_NAME = re.compile(r'trace-[A-Za-z0-9_]+\Z')
_APPLICATIONS = frozenset({
    'kim_action_dialog',
    'kim_album_dialog',
    'kim_annotations',
    'kim_cli',
    'kim_collage_dialog',
    'kim_collection_ui',
    'kim_composition',
    'kim_compress',
    'kim_compress_artifact',
    'kim_compress_core',
    'kim_compress_preview',
    'kim_compress_review',
    'kim_contactsheet_dialog',
    'kim_convert',
    'kim_create_dialog',
    'kim_crop_standalone',
    'kim_date_dialog',
    'kim_date_execution',
    'kim_date_tools',
    'kim_dates_unified',
    'kim_desktop_exec',
    'kim_destination',
    'kim_diagnostics',
    'kim_dialog_buttons',
    'kim_extensions_dialog',
    'kim_file_copy',
    'kim_filename',
    'kim_filename_execution',
    'kim_gallery_chooser',
    'kim_gallery_viewer',
    'kim_gif_metadata',
    'kim_health_cache',
    'kim_health_findings',
    'kim_health_formats',
    'kim_health_inspection',
    'kim_health_properties',
    'kim_health_sidecars',
    'kim_heic_native',
    'kim_icon_core',
    'kim_icon_dialog',
    'kim_icon_formats',
    'kim_icon_widgets',
    'kim_image_cache',
    'kim_image_encoding',
    'kim_image_ops',
    'kim_image_ops_dialog',
    'kim_isobmff_verify',
    'kim_job',
    'kim_journey',
    'kim_journey_dialog',
    'kim_journey_export_dialog',
    'kim_journey_html',
    'kim_journey_map',
    'kim_journey_publication',
    'kim_journey_widgets',
    'kim_jpeg_descriptive',
    'kim_jpeg_gainmap',
    'kim_jpeg_lossless',
    'kim_jpeg_webp_metadata',
    'kim_live_photo',
    'kim_location',
    'kim_location_dialog',
    'kim_location_map',
    'kim_location_ui',
    'kim_manual_viewer',
    'kim_metadata_browser',
    'kim_metadata_compare',
    'kim_metadata_editor',
    'kim_metadata_execution',
    'kim_metadata_execution_plan',
    'kim_metadata_gps_actions',
    'kim_metadata_launch',
    'kim_metadata_publication',
    'kim_metadata_reader',
    'kim_metadata_sources',
    'kim_metadata_workflow',
    'kim_pdf_extract',
    'kim_pdf_pages',
    'kim_photo_selection',
    'kim_photo_story_dialog',
    'kim_photo_story_preview',
    'kim_png_metadata',
    'kim_preview',
    'kim_preview_ui',
    'kim_process',
    'kim_psd_source',
    'kim_recipe_author_ui',
    'kim_recipe_core',
    'kim_recipe_dates',
    'kim_recipe_dialog',
    'kim_recipe_execution',
    'kim_recipe_image',
    'kim_recipe_menu',
    'kim_recipe_param_ui',
    'kim_recipe_params',
    'kim_recipe_run',
    'kim_rename',
    'kim_resize',
    'kim_review_classification',
    'kim_review_ui',
    'kim_samsung_sef',
    'kim_selection',
    'kim_settings_dialog',
    'kim_settings_file',
    'kim_settings_reporting',
    'kim_source_advisories',
    'kim_statistics',
    'kim_statistics_dialog',
    'kim_story_publication',
    'kim_story_publish',
    'kim_svg',
    'kim_tiff_verify',
    'kim_trace',
    'kim_trace_qt',
    'kim_transform',
    'kim_translation',
    'kim_ui',
    'kim_video_audio',
    'kim_video_contactsheet',
    'kim_video_convert',
    'kim_video_dialog',
    'kim_video_frames',
    'kim_video_gif',
    'kim_video_process',
    'kim_video_workflow',
    'kim_video_workflow_ui',
    'kim_xcf_source',
})

_stage = contextvars.ContextVar(
    "kim_trace_stage",
    default="Unclassified",
)
_phase = contextvars.ContextVar(
    "kim_trace_phase",
    default="unclassified",
)

_activation_ns = execution_trace_origin() or time.perf_counter_ns()
_launch_ns = execution_trace_launch()
_start_ns = _launch_ns[0] if _launch_ns else _activation_ns
_lock = threading.Lock()
_events = []
_totals = {}
_launches = {}
_dropped = 0
_flushed = False
_stage_intervals = {}
_stage_totals = {}
_span_totals = {}
_counters = {}
_milestones = set()
_milestone_times = {}
class _IntervalUnion:
    """Bounded union of completed intervals.

    Callers serialize updates using the existing trace lock.
    Intervals may complete out of chronological order.
    """

    def __init__(self):
        self.intervals = []
        self.dropped = 0

    def append(self, interval):
        start, end = interval
        if end <= start:
            return

        intervals = self.intervals
        index = bisect.bisect_left(intervals, (start,))

        if index and intervals[index - 1][1] >= start:
            index -= 1

        stop = index
        while stop < len(intervals):
            old_start, old_end = intervals[stop]
            if old_start > end:
                break
            start = min(start, old_start)
            end = max(end, old_end)
            stop += 1

        if stop == index and len(intervals) >= MAX_ACCOUNTING_INTERVALS:
            self.dropped += 1
            return

        intervals[index:stop] = [(start, end)]

    def __iter__(self):
        return iter(self.intervals)

    def __len__(self):
        return len(self.intervals)


_process_spans = _IntervalUnion()
_dialog_spans = _IntervalUnion()
_work_spans = _IntervalUnion()
_phase_spans = collections.defaultdict(_IntervalUnion)
_phase_totals = {}

_IDENT_RE = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}\Z')

_ALL_PHASES = (
    "dispatch",
    "startup",
    "admission",
    "inspection",
    "preview",
    "review_readiness",
    "user_decision",
    "execution",
    "verification",
    "publication",
    "cleanup",
)

_POINT_MILESTONES = frozenset({
    "cancel.requested",
    "gui.first_review_actionable",
    "gui.first_preview_ready",
})

_PHASE_BY_SPAN = {
    "startup.dispatch_to_handoff": "dispatch",
    "startup.handoff_to_activation": "startup",
    "gui.application_ready": "startup",
    "gui.first_window_shown": "startup",
    "gui.first_window_paint": "startup",
    "gui.window_first_paint": "startup",
    "admission.dependencies": "admission",
    "admission.selection": "admission",
    "inspection.worker": "inspection",
    "execution.worker": "execution",
    "image.inspect.header_only": "inspection",
    "image.inspect.full_decode": "inspection",
    "image.inspect.header_reuse": "inspection",
    "fingerprint.native.header": "inspection",
    "fingerprint.native.export": "inspection",
    "fingerprint.native.fallback_decode": "inspection",
    "metadata.embedded_fields": "inspection",
    "metadata.persistent.start": "inspection",
    "metadata.persistent.read": "inspection",
    "preview.prepare": "preview",
    "preview.creation.deliver": "preview",
    "gui.first_preview_ready": "preview",
    "cache.original.decode": "preview",
    "review.plan": "review_readiness",
    "review.convert.settings_replan": "review_readiness",
    "review.compression.prepare": "review_readiness",
    "review.compression.rows": "review_readiness",
    "review.validation": "review_readiness",
    "gui.first_review_actionable": "review_readiness",
    "gui.dialog_lifetime": "user_decision",
    "gui.user_decision": "user_decision",
    "approval.validation": "execution",
    "output.verification": "verification",
    "output.verification.fingerprint": "verification",
    "output.publication": "publication",
    "cancel.requested": "cleanup",
    "cancel.worker_settlement": "cleanup",
    "cleanup.subprocess_abort": "cleanup",
    "cleanup.stage": "cleanup",
    "cleanup.metadata_backend": "cleanup",
}

_PHASE_BY_STAGE = {
    "Approval validation": "execution",
    "Planning": "review_readiness",
    "Metadata inspection": "inspection",
    "Inspection": "inspection",
    "Loading": "inspection",
    "Decoding": "inspection",
    "Preparation": "preview",
    "Encoding": "execution",
    "Conversion": "execution",
    "Transformation": "execution",
    "Rendering": "execution",
    "Generation": "execution",
    "Metadata update": "execution",
    "Restoration": "execution",
    "Preservation": "execution",
    "Verification": "verification",
    "Publication": "publication",
    "Staging": "execution",
    "Cancellation": "cleanup",
}

_SPANS = frozenset({
    "metadata.embedded_fields",
    "review.plan",
    "review.convert.settings_replan",
    "review.compression.prepare",
    "review.compression.rows",
    "review.validation",
    "approval.validation",
    "preview.prepare",
    "preview.creation.deliver",
    "output.verification",
    "output.verification.fingerprint",
    "output.publication",
    "cancel.requested",
    "cancel.worker_settlement",
    "cleanup.subprocess_abort",
    "cleanup.stage",
    "cleanup.metadata_backend",
    "startup.dispatch_to_handoff",
    "startup.handoff_to_activation",
    "admission.dependencies",
    "admission.selection",
    "gui.first_preview_ready",
    "gui.first_review_actionable",
    "gui.dialog_lifetime",
    "gui.user_decision",
    "metadata.persistent.start",
    "metadata.persistent.read",
    "inspection.worker",
    "execution.worker",
    "image.inspect.header_only",
    "image.inspect.full_decode",
    "image.inspect.header_reuse",
    "fingerprint.native.header",
    "fingerprint.native.export",
    "fingerprint.native.fallback_decode",
    "cache.original.decode",
    "gui.application_ready",
    "gui.first_window_shown",
    "gui.first_window_paint",
    "gui.window_first_paint",
    "gui.event_loop_stall",
})

_COUNTERS = frozenset({
    "cache.original.invalidation",
    "cache.header.hit",
    "cache.header.miss",
    "cache.header.eviction",
    "image.header.uncached",
    "image.header.full_decode",
    "fingerprint.native.header_fast_path",
    "fingerprint.native.header_fallback",
    "cache.jxl_header.hit",
    "cache.jxl_header.miss",
    "cache.convert_plan.hit",
    "cache.convert_plan.miss",
    "cache.convert_plan.invalidation",
    "cache.convert_disclosure.hit",
    "cache.convert_disclosure.miss",
    "cache.compression_inspection.hit",
    "cache.compression_inspection.miss",
    "cache.original.hit",
    "cache.original.miss",
    "cache.original.eviction",
    "cache.capability.hit",
    "cache.capability.miss",
})

# Unknown executable names are grouped rather than exposed.
_TOOLS = frozenset({
    "magick", "convert", "identify",
    "exiftool", "jpegtran",
    "ffmpeg", "ffprobe",
    "cjxl", "djxl", "jxlinfo",
    "cwebp", "dwebp", "webpmux", "webpinfo",
    "avifenc", "avifdec",
    "heif-enc", "heif-convert",
    "pngcheck", "optipng", "pngquant",
    "gifsicle", "gs", "pdfinfo",
    "pdftoppm", "pdfimages", "pdfunite",
    "python", "python3", "bash",
    "sort", "kdialog", "resvg",
    "rsvg-convert", "inkscape",
})

# Never serialize arbitrary caller-provided stage strings.
_STAGE_PREFIXES = (
    ("checking approved source", "Approval validation"),
    ("validating recipe", "Planning"),
    ("checking metadata", "Metadata inspection"),
    ("inspecting", "Inspection"),
    ("reading", "Inspection"),
    ("checking", "Inspection"),
    ("loading", "Loading"),
    ("decoding", "Decoding"),
    ("preparing", "Preparation"),
    ("planning", "Planning"),
    ("encoding", "Encoding"),
    ("compressing", "Encoding"),
    ("converting", "Conversion"),
    ("resizing", "Transformation"),
    ("rotating", "Transformation"),
    ("rendering", "Rendering"),
    ("generating", "Generation"),
    ("updating metadata", "Metadata update"),
    ("restoring", "Restoration"),
    ("preserving", "Preservation"),
    ("verifying", "Verification"),
    ("validating", "Verification"),
    ("writing", "Publication"),
    ("publishing", "Publication"),
    ("copying", "Staging"),
    ("cancelling", "Cancellation"),
)


def set_stage(value):
    if not ENABLED:
        return

    value = str(value).casefold()

    category = next(
        (
            name
            for prefix, name in _STAGE_PREFIXES
            if value.startswith(prefix)
        ),
        "Other",
    )

    _stage.set(category)
    _phase.set(_PHASE_BY_STAGE.get(category, "unclassified"))

    thread = threading.get_ident()
    now = time.perf_counter_ns()

    with _lock:
        previous = _stage_intervals.get(thread)

        if previous is not None:
            old_category, started = previous

            if old_category == category:
                return

            _record_stage(old_category, now - started)

        if previous is not None or len(_stage_intervals) < 1024:
            _stage_intervals[thread] = (category, now)


def _record_stage(category, duration):
    count, total, maximum = _stage_totals.get(
        category, (0, 0, 0)
    )

    _stage_totals[category] = (
        count + 1,
        total + duration,
        max(maximum, duration),
    )


def count_event(name, amount=1):
    if not ENABLED or name not in _COUNTERS or type(amount) is not int or amount < 0:
        return

    with _lock:
        _counters[name] = _counters.get(name, 0) + amount


def timed_span(name, *, detail=True):
    """Measure an allowlisted internal operation, without arguments."""
    def decorate(function):
        if not ENABLED:
            return function

        if name not in _SPANS:
            raise ValueError("Unknown diagnostic span")

        from functools import wraps

        @wraps(function)
        def measured(*args, **kwargs):
            started = time.perf_counter_ns()
            outcome = "completed"
            prev_phase = _phase.get()
            mapped = _PHASE_BY_SPAN.get(name)
            token = _phase.set(mapped) if mapped is not None else None

            try:
                return function(*args, **kwargs)
            except BaseException:
                outcome = "failed"
                raise
            finally:
                if token is not None:
                    _phase.reset(token)
                _finish_span(name, started, outcome, detail=detail)

        return measured

    return decorate


def record_interval(name, started, *, detail=True):
    """Record an explicitly measured, allowlisted lifecycle interval."""
    if ENABLED and started is not None and name in _SPANS:
        _finish_span(name, started, "completed", detail=detail)


def milestone(name):
    """Record the first actual readiness transition for this invocation."""
    if not ENABLED or name not in _SPANS:
        return
    now = time.perf_counter_ns()
    with _lock:
        if name in _milestones:
            return
        _milestones.add(name)
        _milestone_times[name] = now
    _finish_span(name, _activation_ns, "completed", ended=now)


def _record_phase(phase, started, ended):
    duration = max(0, ended - started)
    count, total, maximum = _phase_totals.get(phase, (0, 0, 0))
    _phase_totals[phase] = (count + 1, total + duration, max(maximum, duration))
    _phase_spans[phase].append((started, ended))


class phase_scope:
    """Attribute nested work and subprocesses to an allowlisted phase."""

    def __init__(self, phase, *, default_only=False):
        self._phase = phase if ENABLED and phase in _ALL_PHASES else None
        self._default_only = default_only
        self._token = None

    def __enter__(self):
        if self._phase is not None and (
            not self._default_only or _phase.get() == "unclassified"
        ):
            self._token = _phase.set(self._phase)
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        if self._token is not None:
            _phase.reset(self._token)
        return False


def record_dialog_interval(started, ended=None):
    """Record a top-level dialog open interval separately from active work."""
    if not ENABLED or started is None:
        return
    if ended is None:
        ended = time.perf_counter_ns()
    if ended < started:
        ended = started
    with _lock:
        _dialog_spans.append((started, ended))
    _finish_span("gui.dialog_lifetime", started, "completed", ended=ended)


def _merge_intervals(intervals):
    if isinstance(intervals, _IntervalUnion):
        return list(intervals.intervals)
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        cur_start, cur_end = merged[-1]
        if start <= cur_end:
            if end > cur_end:
                merged[-1] = (cur_start, end)
        else:
            merged.append((start, end))
    return merged


def _merged_duration_ns(intervals):
    return sum(max(0, end - start) for start, end in _merge_intervals(intervals))


def _intersect_duration_ns(outer_merged, inner_merged):
    total = 0
    i = j = 0
    while i < len(outer_merged) and j < len(inner_merged):
        a0, a1 = outer_merged[i]
        b0, b1 = inner_merged[j]
        start = max(a0, b0)
        end = min(a1, b1)
        if end > start:
            total += end - start
        if a1 < b1:
            i += 1
        else:
            j += 1
    return total


def _caller_label():
    """Return allowlisted (module.function) caller without paths or args."""
    frame = sys._getframe(1)
    try:
        for _ in range(16):
            frame = frame.f_back
            if frame is None:
                break
            code = frame.f_code
            mod = Path(code.co_filename).stem
            if mod in ("kim_trace", "kim_process", "kim_trace_qt", "kim_video_process"):
                continue
            if mod in _APPLICATIONS:
                func = code.co_name
                if _IDENT_RE.fullmatch(func):
                    return f"{mod}.{func}"
                return mod
        return "unknown"
    finally:
        del frame


def _finish_span(name, started, outcome, ended=None, *, detail=True):
    global _dropped

    if ended is None:
        ended = time.perf_counter_ns()
    duration = max(0, ended - started)
    phase = _PHASE_BY_SPAN.get(name, _phase.get())
    key = (name, outcome)

    with _lock:
        count, total, maximum = _span_totals.get(
            key, (0, 0, 0)
        )

        _span_totals[key] = (
            count + 1,
            total + duration,
            max(maximum, duration),
        )
        if (
            phase != "unclassified"
            and name not in _POINT_MILESTONES
            and name != "gui.dialog_lifetime"
        ):
            _record_phase(phase, started, ended)
        if (
            name not in _POINT_MILESTONES
            and not name.startswith("gui.")
            and not name.startswith("startup.")
        ):
            _work_spans.append((started, ended))

        if not detail:
            return
        if count < MAX_EVENTS_PER_GROUP and len(_events) < MAX_EVENTS:
            _events.append({
                "name": name,
                "cat": f"{phase}: Internal operations",
                "ph": "X",
                "ts": (started - _start_ns) / 1000,
                "dur": duration / 1000,
                "pid": os.getpid(),
                "tid": threading.get_ident(),
                "args": {"outcome": outcome, "phase": phase},
            })
        else:
            _dropped += 1


def _tool_label(args):
    try:
        executable = os.path.basename(os.fsdecode(args[0]))
    except (IndexError, TypeError, ValueError):
        executable = "other"

    return executable if executable in _TOOLS else "other"


def process_launched(args):
    if ENABLED:
        key = (_stage.get(), _tool_label(args))
        with _lock:
            _launches[key] = _launches.get(key, 0) + 1


def begin_process(args):
    if not ENABLED:
        return None

    return (
        time.perf_counter_ns(),
        _stage.get(),
        _phase.get(),
        _tool_label(args),
        _caller_label(),
        threading.get_ident(),
    )


def end_process(token, outcome="completed"):
    global _dropped

    if token is None:
        return

    started, stage, phase, executable, caller, thread = token
    ended = time.perf_counter_ns()
    duration = max(0, ended - started)

    if outcome not in {
        "completed", "failed", "cancelled", "timeout",
    }:
        outcome = "failed"

    key = (stage, phase, executable, caller, outcome)

    with _lock:
        count, total, maximum = _totals.get(key, (0, 0, 0))

        _totals[key] = (
            count + 1,
            total + duration,
            max(maximum, duration),
        )
        _process_spans.append((started, ended))
        _work_spans.append((started, ended))
        if phase != "unclassified":
            _record_phase(phase, started, ended)

        if count < MAX_EVENTS_PER_GROUP and len(_events) < MAX_EVENTS:
            _events.append({
                "name": executable,
                "cat": f"{phase}: {stage}",
                "ph": "X",
                "ts": (started - _start_ns) / 1000,
                "dur": duration / 1000,
                "pid": os.getpid(),
                "tid": thread,
                "args": {
                    "outcome": outcome,
                    "phase": phase,
                    "caller": caller,
                },
            })
        else:
            _dropped += 1


def application_name():
    candidate = Path(sys.argv[0]).stem

    if candidate == "kim_metadata_launch":
        mode = sys.argv[1] if len(sys.argv) > 1 else ""
        candidate = {
            "browser": "kim_metadata_browser",
            "compare": "kim_metadata_compare",
            "editor": "kim_metadata_editor",
            "statistics": "kim_statistics_dialog",
            "journey": "kim_journey_dialog",
        }.get(mode, candidate)

    if candidate in _APPLICATIONS:
        return candidate

    return "unknown"


def completed_reports(directory=None):
    """Return recognized completed reports, newest first."""
    directory = (
        report_directory()
        if directory is None
        else Path(directory)
    )

    info = directory.lstat()

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise PermissionError("Unsafe trace directory")

    reports = []

    with os.scandir(directory) as entries:
        for entry in entries:
            if not _REPORT_NAME.fullmatch(entry.name):
                continue

            try:
                observed = entry.stat(follow_symlinks=False)

                if (
                    not stat.S_ISDIR(observed.st_mode)
                    or observed.st_uid != os.getuid()
                    or observed.st_mode & 0o077
                ):
                    continue

                candidate = Path(entry.path)

                children = list(candidate.iterdir())

                if {child.name for child in children} != _REPORT_FILES:
                    continue

                valid = True

                for child in children:
                    item = child.lstat()

                    if (
                        not stat.S_ISREG(item.st_mode)
                        or item.st_uid != os.getuid()
                        or item.st_nlink != 1
                        or item.st_mode & 0o077
                    ):
                        valid = False
                        break

                if valid:
                    reports.append((
                        (candidate / "complete").stat().st_mtime_ns,
                        candidate,
                    ))

            except OSError:
                continue

    reports.sort(reverse=True)

    return [path for _, path in reports]


def remove_completed_report(path):
    """Delete only a recognized completed report using pinned descriptors."""
    path = Path(path)

    if not _REPORT_NAME.fullmatch(path.name):
        return False

    parent_fd = None
    report_fd = None

    try:
        parent_fd = os.open(
            path.parent,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
        )

        parent_info = os.fstat(parent_fd)

        if (
            parent_info.st_uid != os.getuid()
            or parent_info.st_mode & 0o077
        ):
            return False

        report_fd = os.open(
            path.name,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            dir_fd=parent_fd,
        )

        info = os.fstat(report_fd)

        if (
            info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            return False

        if set(os.listdir(report_fd)) != _REPORT_FILES:
            return False

        for name in _REPORT_FILES:
            child = os.stat(
                name,
                dir_fd=report_fd,
                follow_symlinks=False,
            )

            if (
                not stat.S_ISREG(child.st_mode)
                or child.st_uid != os.getuid()
                or child.st_nlink != 1
                or child.st_mode & 0o077
            ):
                return False

        # Remove completion marker first so an interrupted
        # cleanup cannot present a partial report as complete.
        os.unlink("complete", dir_fd=report_fd)

        for name in sorted(_REPORT_FILES - {"complete"}):
            os.unlink(name, dir_fd=report_fd)

        current = os.stat(
            path.name,
            dir_fd=parent_fd,
            follow_symlinks=False,
        )

        if (
            current.st_dev,
            current.st_ino,
        ) != (info.st_dev, info.st_ino):
            return False

        os.rmdir(path.name, dir_fd=parent_fd)

        return True

    except OSError:
        return False

    finally:
        if report_fd is not None:
            os.close(report_fd)

        if parent_fd is not None:
            os.close(parent_fd)


def prune_reports(*, keep=MAX_REPORTS):
    if not isinstance(keep, int) or keep < 0:
        raise ValueError("Invalid trace retention")

    reports = completed_reports()

    return sum(
        remove_completed_report(path)
        for path in reports[keep:]
    )


def latest_report():
    reports = completed_reports()

    return reports[0] / "report.txt" if reports else None


def _build_bottleneck_summary(aggregates, spans, phases, dropped):
    operations = []
    for row in aggregates:
        operations.append({
            "kind": "subprocess",
            "label": f"{row['caller']} -> {row['executable']}",
            "phase": row["phase"],
            "count": row["count"],
            "total_seconds": row["total_seconds"],
            "maximum_seconds": row["maximum_seconds"],
        })
    for row in spans:
        if row["name"] in _POINT_MILESTONES or row["name"] == "gui.dialog_lifetime":
            continue
        operations.append({
            "kind": "span",
            "label": row["name"],
            "phase": _PHASE_BY_SPAN.get(row["name"], "unclassified"),
            "count": row["count"],
            "total_seconds": row["total_seconds"],
            "maximum_seconds": row["maximum_seconds"],
        })
    top_operations = sorted(
        operations,
        key=lambda item: item["total_seconds"],
        reverse=True,
    )[:5]

    repeated = sorted(
        (
            {
                "stage": row["stage"],
                "phase": row["phase"],
                "executable": row["executable"],
                "caller": row["caller"],
                "count": row["count"],
                "total_seconds": row["total_seconds"],
                "maximum_seconds": row["maximum_seconds"],
            }
            for row in aggregates
            if row["count"] >= 4
        ),
        key=lambda item: (-item["count"], -item["total_seconds"]),
    )[:5]

    stall_rows = [row for row in spans if row["name"] == "gui.event_loop_stall"]
    gui_stalls = {
        "count": sum(r["count"] for r in stall_rows),
        "total_seconds": sum(r["total_seconds"] for r in stall_rows),
        "maximum_seconds": max((r["maximum_seconds"] for r in stall_rows), default=0.0),
    }

    observed_phases = {row["phase"] for row in phases}
    missing_phases = [p for p in _ALL_PHASES if p not in observed_phases]
    unknown_callers = sum(row["count"] for row in aggregates if row["caller"] == "unknown")

    return {
        "top_operations": top_operations,
        "repeated_subprocesses": repeated,
        "gui_stalls": gui_stalls,
        "coverage_gaps": {
            "unobserved_phases": missing_phases,
            "unknown_subprocess_callers": unknown_callers,
            "dropped_detail_events": dropped,
        },
        "notes": (
            "Overlapping and inclusive durations cannot establish exclusive CPU time. "
            "Unobserved phases may be uninstrumented or unused by this workflow."
        ),
    }


def snapshot():
    with _lock:
        aggregates = [
            {
                "stage": stage,
                "phase": phase,
                "executable": executable,
                "caller": caller,
                "outcome": outcome,
                "count": count,
                "total_seconds": total / 1e9,
                "maximum_seconds": maximum / 1e9,
            }
            for (stage, phase, executable, caller, outcome),
                (count, total, maximum)
            in sorted(_totals.items())
        ]

        events = list(_events)
        dropped = _dropped
        counters = dict(_counters)

        stages = dict(_stage_totals)
        launches = [
            {"stage": stage, "executable": tool, "count": count}
            for (stage, tool), count in sorted(_launches.items())
        ]

        accounting_drops = {
            "subprocess": _process_spans.dropped,
            "dialog": _dialog_spans.dropped,
            "work": _work_spans.dropped,
            "phases": {
                phase: intervals.dropped
                for phase, intervals in sorted(_phase_spans.items())
                if intervals.dropped
            },
        }
        accounting_complete = not (
            accounting_drops["subprocess"]
            or accounting_drops["dialog"]
            or accounting_drops["work"]
            or accounting_drops["phases"]
        )

        process_wall_ns = _merged_duration_ns(_process_spans)
        dialog_merged = _merge_intervals(_dialog_spans)
        work_merged = _merge_intervals(_work_spans)
        dialog_wall_ns = sum(max(0, end - start) for start, end in dialog_merged)
        dialog_work_ns = _intersect_duration_ns(dialog_merged, work_merged)
        dialog_idle_ns = max(0, dialog_wall_ns - dialog_work_ns)
        dialog_activity = {
            "interval_accounting_complete": not (
                accounting_drops["dialog"] or accounting_drops["work"]
            ),
            "dialog_lifetime_seconds": dialog_wall_ns / 1e9,
            "active_work_during_dialogs_seconds": dialog_work_ns / 1e9,
            "idle_wait_seconds": dialog_idle_ns / 1e9,
            "uninstrumented_dialog_seconds": dialog_idle_ns / 1e9,
        }
        review_timing = None
        actionable_ns = _milestone_times.get("gui.first_review_actionable")
        if actionable_ns is not None:
            window = [(_activation_ns, max(_activation_ns, actionable_ns))]
            elapsed_to_actionable_ns = max(0, actionable_ns - _activation_ns)
            active_pre_ns = _intersect_duration_ns(window, work_merged)
            review_phase_merged = _merge_intervals(
                _phase_spans.get("review_readiness", ())
            )
            review_prep_ns = _intersect_duration_ns(window, review_phase_merged)
            pre_dialog_ns = _intersect_duration_ns(window, dialog_merged)
            review_timing = {
                "interval_accounting_complete": not (
                    accounting_drops["dialog"]
                    or accounting_drops["work"]
                    or accounting_drops["phases"].get("review_readiness")
                ),
                "activation_to_first_actionable_seconds": elapsed_to_actionable_ns / 1e9,
                "active_work_before_actionable_seconds": active_pre_ns / 1e9,
                "review_preparation_work_seconds": review_prep_ns / 1e9,
                "pre_review_dialog_seconds": pre_dialog_ns / 1e9,
                "uninstrumented_pre_review_seconds": max(
                    0, elapsed_to_actionable_ns - active_pre_ns
                ) / 1e9,
            }
        phases = []
        for phase in _ALL_PHASES:
            if phase not in _phase_totals:
                continue
            count, total_ns, max_ns = _phase_totals[phase]
            wall_ns = _merged_duration_ns(_phase_spans.get(phase, ()))
            phases.append({
                "phase": phase,
                "count": count,
                "wall_seconds": wall_ns / 1e9,
                "cumulative_seconds": total_ns / 1e9,
                "maximum_seconds": max_ns / 1e9,
                "interval_accounting_complete": not (
                    accounting_drops["phases"].get(phase)
                ),
                "overlapped": (
                    None if accounting_drops["phases"].get(phase)
                    else total_ns > wall_ns + 1_000_000
                ),
            })

        # Open intervals are deliberately excluded: a stage
        # notification alone does not establish when work ended.
        spans = [
            {
                "name": name,
                "outcome": outcome,
                "count": count,
                "total_seconds": total / 1e9,
                "maximum_seconds": maximum / 1e9,
            }
            for (name, outcome), (count, total, maximum)
            in sorted(_span_totals.items())
        ]

        stage_durations = [
            {
                "stage": name,
                "count": count,
                "total_seconds": total / 1e9,
                "maximum_seconds": maximum / 1e9,
            }
            for name, (count, total, maximum)
            in sorted(stages.items())
        ]

    attempts = sum(row["count"] for row in aggregates)
    cumulative_seconds = sum(row["total_seconds"] for row in aggregates)
    own = resource.getrusage(resource.RUSAGE_SELF)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    bottlenecks = _build_bottleneck_summary(aggregates, spans, phases, dropped)

    return {
        "schema": 2,
        "application": application_name(),
        "elapsed_origin": "dispatcher" if _launch_ns else "python_activation",
        "gui_milestone_origin": "python_activation",
        "pid": os.getpid(),
        "elapsed_seconds": (
            time.perf_counter_ns() - _start_ns
        ) / 1e9,
        "subprocess_count": attempts,
        "subprocess_attempts": attempts,
        "subprocess_launches": sum(row["count"] for row in launches),
        "subprocess_launches_by_stage": launches,
        "subprocess_wall_seconds": process_wall_ns / 1e9,
        "subprocess_cumulative_seconds": cumulative_seconds,
        "subprocess_overlapped": (
            None if accounting_drops["subprocess"]
            else cumulative_seconds > (process_wall_ns / 1e9) + 0.001
        ),
        "interval_accounting": {
            "complete": accounting_complete,
            "capacity_per_collection": MAX_ACCOUNTING_INTERVALS,
            "dropped_intervals": accounting_drops,
        },
        "dialog_activity": dialog_activity,
        "review_timing": review_timing,
        "phases": phases,
        "bottlenecks": bottlenecks,
        "aggregates": aggregates,
        "internal_spans": spans,
        "stage_intervals": stage_durations,
        "counters": counters,
        "resources": {
            "process_peak_rss_kib": own.ru_maxrss,
            "process_user_cpu_seconds": own.ru_utime,
            "process_system_cpu_seconds": own.ru_stime,
            "reaped_children_user_cpu_seconds": children.ru_utime,
            "reaped_children_system_cpu_seconds": children.ru_stime,
            "largest_reaped_child_rss_kib": children.ru_maxrss,
        },
        "traceEvents": events,
        "dropped_detail_events": dropped,
        "coverage": (
            "Counts cover instrumented process attempts and successful launches. "
            "Uninstrumented children and delegates are outside coverage. "
            "Durations are inclusive and can overlap; wall_seconds merges "
            "overlapping intervals and cannot establish exclusive CPU time."
        ),
    }


def report_directory():
    state = os.environ.get("XDG_STATE_HOME")

    root = (
        Path(state)
        if state
        else Path.home() / ".local/state"
    )

    directory = root / "kimng/traces"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    info = directory.lstat()

    if (
        directory.is_symlink()
        or not directory.is_dir()
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise PermissionError(
            "Trace directory must be private"
        )

    return directory


def summary(document):
    lines = [
        f"KIMng execution trace (schema {document.get('schema', 2)})",
        "Application: " + document["application"],
        "",
        f"Elapsed wall time ({document['elapsed_origin']}): {document['elapsed_seconds']:.3f} s",
        f"Subprocess attempts: {document['subprocess_attempts']}",
        f"Successful launches: {document['subprocess_launches']}",
        f"Subprocess wall time (merged): {document.get('subprocess_wall_seconds', 0.0):.3f} s",
        "Cumulative subprocess attempt time: "
        f"{document['subprocess_cumulative_seconds']:.3f} s"
        + (" [overlapped]" if document.get("subprocess_overlapped") else ""),
    ]

    accounting = document.get("interval_accounting")
    if accounting is not None and not accounting["complete"]:
        lines.insert(
            2,
            "WARNING: Interval accounting incomplete. Affected merged "
            "durations and intersections are lower bounds; derived idle "
            "or uninstrumented durations may be inaccurate. Counts and "
            "cumulative durations remain complete.",
        )
        lines.append(
            "Dropped accounting intervals: "
            + json.dumps(accounting["dropped_intervals"], sort_keys=True)
        )

    dialog = document.get("dialog_activity") or {}
    if dialog.get("dialog_lifetime_seconds", 0.0) > 0:
        uninstrumented = dialog.get(
            "uninstrumented_dialog_seconds",
            dialog.get("idle_wait_seconds", 0.0),
        )
        lines.append(
            f"Dialog lifetime (merged): {dialog['dialog_lifetime_seconds']:.3f} s "
            f"(active work inside dialogs: {dialog['active_work_during_dialogs_seconds']:.3f} s, "
            f"uninstrumented dialog time: {uninstrumented:.3f} s; "
            "not exclusively user decision time)"
        )

    review_timing = document.get("review_timing")
    if review_timing:
        lines.append(
            "Review readiness timing: "
            f"activation to first actionable {review_timing['activation_to_first_actionable_seconds']:.3f} s "
            f"(active work before actionable: {review_timing['active_work_before_actionable_seconds']:.3f} s, "
            f"review preparation phase work: {review_timing['review_preparation_work_seconds']:.3f} s, "
            f"dialog dwell before actionable: {review_timing['pre_review_dialog_seconds']:.3f} s, "
            f"uninstrumented pre-review time: {review_timing['uninstrumented_pre_review_seconds']:.3f} s)"
        )

    phases = document.get("phases") or []
    if phases:
        lines += [
            "",
            "Phases (wall / cumulative / calls / max)",
        ]
        for row in phases:
            tag = " [overlapped]" if row.get("overlapped") else ""
            lines.append(
                f"{row['phase']} / wall {row['wall_seconds']:.3f}s / "
                f"cum {row['cumulative_seconds']:.3f}s / "
                f"{row['count']} / max {row['maximum_seconds']:.3f}s{tag}"
            )

    bottlenecks = document.get("bottlenecks") or {}
    lines += ["", "Bottleneck summary"]
    top_ops = bottlenecks.get("top_operations") or []
    if top_ops:
        lines.append("Top operations:")
        for row in top_ops:
            lines.append(
                f"  - [{row['phase']}] {row['label']} ({row['kind']}): "
                f"{row['count']}x, total {row['total_seconds']:.3f}s, max {row['maximum_seconds']:.3f}s"
            )
    repeated = bottlenecks.get("repeated_subprocesses") or []
    if repeated:
        lines.append("Repeated subprocess launches (>= 4):")
        for row in repeated:
            lines.append(
                f"  - [{row['phase']}] {row['caller']} -> {row['executable']}: "
                f"{row['count']}x, total {row['total_seconds']:.3f}s"
            )
    stalls = bottlenecks.get("gui_stalls") or {}
    if stalls.get("count", 0) > 0:
        lines.append(
            f"GUI stalls: {stalls['count']}x, "
            f"total {stalls['total_seconds']:.3f}s, max {stalls['maximum_seconds']:.3f}s"
        )
    gaps = bottlenecks.get("coverage_gaps") or {}
    missing = gaps.get("unobserved_phases") or []
    if missing:
        lines.append("Unobserved/uninstrumented phases: " + ", ".join(missing))
    if gaps.get("unknown_subprocess_callers", 0):
        lines.append(f"Subprocess attempts with unknown caller: {gaps['unknown_subprocess_callers']}")
    if bottlenecks.get("notes"):
        lines.append(bottlenecks["notes"])

    lines += [
        "",
        "Subprocess attribution (phase / stage / caller / executable / outcome / calls / total / max)",
    ]

    for row in sorted(
        document["aggregates"],
        key=lambda row: row["total_seconds"],
        reverse=True,
    ):
        lines.append(
            f"{row.get('phase', 'unclassified')} / {row['stage']} / "
            f"{row.get('caller', 'unknown')} / {row['executable']} / "
            f"{row['outcome']} / {row['count']} / "
            f"{row['total_seconds']:.3f}s / "
            f"{row['maximum_seconds']:.3f}s"
        )

    lines += [
        "",
        "Internal operations (inclusive durations)",
        "GUI milestones are relative to Python activation.",
    ]

    for row in document["internal_spans"]:
        lines.append(
            f"{row['name']} / {row['outcome']} / "
            f"{row['count']} / "
            f"{row['total_seconds']:.3f}s / "
            f"{row['maximum_seconds']:.3f}s"
        )

    lines += [
        "",
        "Intervals between successive stage notifications",
        "May include idle time; not exclusive processing time.",
    ]

    for row in document["stage_intervals"]:
        lines.append(
            f"{row['stage']} / {row['count']} / "
            f"{row['total_seconds']:.3f}s"
        )

    lines += ["", "Counters"]

    for name, value in sorted(document["counters"].items()):
        lines.append(f"{name}: {value}")

    lines += ["", "Resource accounting"]

    for name, value in document["resources"].items():
        lines.append(f"{name}: {value}")

    lines += [
        "",
        f"Dropped detailed events: "
        f"{document['dropped_detail_events']}",
        document["coverage"],
    ]

    return "\n".join(lines) + "\n"


def flush():
    global _flushed

    if not ENABLED:
        return None

    with _lock:
        if _flushed:
            return None

        _flushed = True

    document = snapshot()

    if not (
        document["subprocess_count"]
        or document["internal_spans"]
        or document["stage_intervals"]
        or document["counters"]
    ):
        return None

    directory = report_directory()

    # Unique private directory, never overwrite an earlier report.
    destination = Path(tempfile.mkdtemp(
        prefix="trace-",
        dir=directory,
    ))

    try:
        for filename, contents in (
            (
                "report.json",
                json.dumps(document, indent=2) + "\n",
            ),
            ("report.txt", summary(document)),
            (
                "timeline.json",
                json.dumps({
                    "traceEvents": document["traceEvents"],
                    "displayTimeUnit": "ms",
                    "metadata": {
                        "schema": document["schema"],
                        "application": document["application"],
                        "elapsed_seconds": document["elapsed_seconds"],
                        "subprocess_wall_seconds": document["subprocess_wall_seconds"],
                        "subprocess_cumulative_seconds": document["subprocess_cumulative_seconds"],
                        "bottlenecks": document["bottlenecks"],
                    },
                }) + "\n",
            ),
        ):
            path = destination / filename

            fd = os.open(
                path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )

            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(contents)

        marker = os.open(
            destination / "complete",
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        os.close(marker)

        # Retention is best effort and cannot invalidate
        # an otherwise successfully generated report.
        try:
            prune_reports()
        except (OSError, ValueError):
            pass

        return destination

    except OSError:
        # A diagnostic failure must not change an operation's result.
        return None


def _shutdown():
    try:
        flush()
    except Exception:
        # Tracing must never change application exit status.
        pass


if ENABLED:
    if _launch_ns:
        dispatch, handoff = _launch_ns
        _finish_span("startup.dispatch_to_handoff", dispatch, "completed", handoff)
        _finish_span("startup.handoff_to_activation", handoff, "completed", _activation_ns)
    atexit.register(_shutdown)
