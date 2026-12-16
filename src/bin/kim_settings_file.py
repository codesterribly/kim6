"""Bounded, literal Settings text reads without Qt or shell evaluation."""
import os
import stat

MAX_SETTINGS_BYTES = 1024 * 1024


def read_settings(path):
    """Return ordered literal key/value pairs; only a missing path means empty Settings.

    Open without following the final symlink and without waiting for a FIFO.
    Validate the opened descriptor, not a prior pathname observation. Atomic
    replacement leaves this read on one complete inode; the next read sees the
    replacement. Concurrent in-place mutation is rejected where observable.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return []
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('KIMng Settings must be a regular file')
        if before.st_size > MAX_SETTINGS_BYTES:
            raise ValueError('KIMng Settings file exceeds size limit')
        chunks = []
        remaining = MAX_SETTINGS_BYTES + 1
        while remaining:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b''.join(chunks)
        if len(payload) > MAX_SETTINGS_BYTES:
            raise ValueError('KIMng Settings file exceeds size limit')
        after = os.fstat(fd)
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError('KIMng Settings changed while reading; retry')
    finally:
        os.close(fd)
    try:
        content = payload.decode('utf-8')
    except UnicodeError as exc:
        raise ValueError('KIMng Settings must be UTF-8 text') from exc
    if '\0' in content:
        raise ValueError('KIMng Settings must not contain NUL bytes')
    return [tuple(line.split('=', 1)) for line in content.splitlines()
            if line and not line.startswith('#') and '=' in line]


def validated_affix(value, default):
    """Return a safe filename affix or its established default."""
    import re

    if isinstance(value, str) and re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", value
    ):
        return value

    return default


def affix_position(value):
    """Normalize the shared filename affix position."""
    return "prefix" if value == "prefix" else "suffix"


def read_setting_values(defaults, *, env=None, path=None, normalize=None):
    """Read recognized literal Settings with optional consumer validation."""
    from pathlib import Path

    environment = os.environ if env is None else env
    values = dict(defaults)

    if path is None:
        xdg = (
            environment.get("XDG_CONFIG_HOME")
            or str(Path.home() / ".config")
        )
        path = Path(xdg) / "kimng" / "settings.conf"

    convert = normalize if normalize is not None else lambda value: value

    for key, value in read_settings(path):
        if key in values:
            values[key] = convert(value)

    for key in values:
        if key in environment:
            values[key] = convert(environment[key])

    return values


def read_affix_preferences(defaults, *, env=None):
    """Read one validated naming snapshot without importing Qt."""
    values = read_setting_values(
        {
            **defaults,
            "KIM_NAME_AFFIX_POSITION": "suffix",
        },
        env=env,
    )

    result = {
        key: validated_affix(values.get(key), default)
        for key, default in defaults.items()
    }

    result["KIM_NAME_AFFIX_POSITION"] = affix_position(
        values.get("KIM_NAME_AFFIX_POSITION")
    )

    return result


PROCESSING_DEFAULTS = {
    "KIM_PROCESSING_JPEG_SCAN": "auto",
    "KIM_PROCESSING_JPEG_OPTIMIZE": "no",
    "KIM_PROCESSING_JP2_MODE": "lossy",
    "KIM_PROCESSING_JP2_QUALITY": "95",
    "KIM_PROCESSING_RESIZE_FILTER": "auto",
    "KIM_PROCESSING_BACKGROUND": "#FFFFFF",
}

WORKFLOW_PLANNING_DEFAULTS = {
    "KIM_DESTINATION_SUBFOLDER_MODE": "none",
    "KIM_DESTINATION_SUBFOLDER_NAME": "Edited",
    "KIM_FILENAME_COLLISION_POLICY": "number",
}


def read_processing_preferences(*, env=None):
    """Read validated processing defaults without importing Qt."""
    import re

    values = read_setting_values(PROCESSING_DEFAULTS, env=env)

    scan = values.get("KIM_PROCESSING_JPEG_SCAN", "auto")
    if scan not in ("auto", "baseline", "progressive"):
        scan = "auto"

    optimize = values.get("KIM_PROCESSING_JPEG_OPTIMIZE", "no") == "yes"

    jp2_mode = values.get("KIM_PROCESSING_JP2_MODE", "lossy")
    if jp2_mode not in ("lossless", "lossy"):
        jp2_mode = "lossy"

    raw_jp2_q = values.get("KIM_PROCESSING_JP2_QUALITY", "95")
    if (
        isinstance(raw_jp2_q, str)
        and raw_jp2_q.isascii()
        and raw_jp2_q.isdecimal()
        and len(raw_jp2_q) <= 3
        and 1 <= int(raw_jp2_q) <= 100
    ):
        jp2_quality = int(raw_jp2_q)
    else:
        jp2_quality = 95

    resize_filter = values.get("KIM_PROCESSING_RESIZE_FILTER", "auto")
    if resize_filter not in ("auto", "Lanczos", "Cubic", "Point"):
        resize_filter = "auto"

    raw_bg = values.get("KIM_PROCESSING_BACKGROUND", "#FFFFFF")
    if isinstance(raw_bg, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", raw_bg):
        background = raw_bg.upper()
    else:
        background = "#FFFFFF"

    return {
        "jpeg_scan": scan,
        "jpeg_optimize": optimize,
        "jp2_mode": jp2_mode,
        "jp2_quality": jp2_quality,
        "resize_filter": resize_filter,
        "background": background,
    }


def read_workflow_planning_preferences(*, env=None):
    """Read validated destination-subfolder and collision preferences without Qt."""
    values = read_setting_values(WORKFLOW_PLANNING_DEFAULTS, env=env)

    subfolder_mode = values.get("KIM_DESTINATION_SUBFOLDER_MODE", "none")
    if subfolder_mode not in ("none", "named", "operation"):
        subfolder_mode = "none"

    raw_name = values.get("KIM_DESTINATION_SUBFOLDER_NAME", "Edited")
    if (
        isinstance(raw_name, str)
        and 1 <= len(raw_name) <= 64
        and raw_name == raw_name.strip()
        and raw_name not in (".", "..")
        and not any(ch in raw_name for ch in "/\\")
        and all(ch.isprintable() for ch in raw_name)
    ):
        subfolder_name = raw_name
    else:
        subfolder_name = "Edited"

    collision_policy = values.get("KIM_FILENAME_COLLISION_POLICY", "number")
    if collision_policy not in ("number", "skip", "block"):
        collision_policy = "number"

    return {
        "subfolder_mode": subfolder_mode,
        "subfolder_name": subfolder_name,
        "collision_policy": collision_policy,
    }


def read_active_privacy_profile(*, env=None):
    """Resolve built-in and custom profiles through canonical validation."""
    from kim_settings_dialog import (
        decode_privacy_profiles,
        privacy_profile_policy,
    )

    values = read_setting_values(
        {"KIM_METADATA_PRIVACY_PROFILES": ""},
        env=env,
    )

    try:
        document = decode_privacy_profiles(
            values["KIM_METADATA_PRIVACY_PROFILES"]
        )
        active = document["active"]
        strategy, fields = privacy_profile_policy(
            document, active
        )
        additional = next(
            (
                tuple(item.get("additional_fields", ()))
                for item in document["profiles"]
                if item["name"] == active
            ),
            (),
        )
    except (ValueError, TypeError, KeyError, RecursionError):
        return None

    return {
        "name": active,
        "strategy": strategy,
        "fields": tuple(fields),
        "additional_fields": additional,
    }


def _read_execution_tracing_enabled(*, env=None):
    """Explicit environment override, then saved opt-in preference."""
    environment = os.environ if env is None else env

    override = environment.get("KIMNG_TRACE")

    if override is not None:
        return override == "1"

    try:
        values = read_setting_values(
            {"KIM_EXECUTION_TRACE": "no"},
            env=environment,
        )
    except (OSError, ValueError):
        # Diagnostic configuration must not prevent image operations.
        return False

    return values["KIM_EXECUTION_TRACE"] == "yes"


_TRACE_ACTIVATION = None
_TRACE_ORIGIN_NS = None


def execution_tracing_enabled(*, env=None):
    """Keep one activation decision for the process lifetime."""
    global _TRACE_ACTIVATION, _TRACE_ORIGIN_NS

    if env is not None:
        return _read_execution_tracing_enabled(env=env)

    if _TRACE_ACTIVATION is None:
        from time import perf_counter_ns

        started = perf_counter_ns()
        enabled = _read_execution_tracing_enabled()

        _TRACE_ORIGIN_NS = started if enabled else None
        _TRACE_ACTIVATION = enabled

    return _TRACE_ACTIVATION


def execution_trace_origin():
    """Earliest shared tracing activation boundary in this process."""
    execution_tracing_enabled()
    return _TRACE_ORIGIN_NS
