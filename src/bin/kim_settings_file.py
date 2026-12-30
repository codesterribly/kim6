"""Bounded, literal Settings text reads without Qt or shell evaluation."""
import os
import stat

MAX_SETTINGS_BYTES = 1024 * 1024


def config_path(env=None):
    """Return the authoritative KIMng settings.conf path without Qt imports."""
    from pathlib import Path

    environment = os.environ if env is None else env
    base = Path(
        environment.get("XDG_CONFIG_HOME")
        or str(Path.home() / ".config")
    )
    return base / "kimng" / "settings.conf"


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
    # The writer forbids CR and LF in values. Other Unicode separators
    # are literal text and must survive reading and rewriting.
    lines = content.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    return [tuple(line.split('=', 1)) for line in lines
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


def read_setting(key, default=None, *, path=None):
    """Read and validate one persisted setting without validating unrelated keys."""
    if path is None:
        path = config_path()
    entries = read_settings(path)
    settings_schema(entries)
    value = default
    for entry_key, entry_value in entries:
        if entry_key != key:
            continue
        normalized = validated_setting(key, entry_value)
        if normalized is not None:
            value = normalized
    return value


def read_setting_values(defaults, *, env=None, path=None, normalize=None):
    """Read recognized literal Settings with optional consumer validation."""
    from pathlib import Path

    environment = os.environ if env is None else env
    values = dict(defaults)

    if path is None:
        path = config_path(environment)

    convert = normalize if normalize is not None else lambda value: value

    entries = read_settings(path)
    settings_schema(entries)

    for key, value in entries:
        if key in values:
            values[key] = convert(value)

    for key in values:
        if key in environment:
            values[key] = convert(environment[key])

    return values


def output_policy_from_values(persisted, env=None):
    """Resolve the default policy without allowing an environment
    override to defeat a saved lock."""
    environment = os.environ if env is None else env
    locked = persisted.get("KIM_POLICY_LOCKED") == "yes"
    policy = persisted.get("KIM_POLICY", "create")
    if not locked:
        policy = environment.get("KIM_POLICY", policy)
    if policy not in VALID_POLICIES:
        policy = "create"
    return policy, locked


def read_output_policy(*, env=None, path=None):
    if path is None:
        path = config_path(env)
    entries = read_settings(path)
    settings_schema(entries)
    return output_policy_from_values(dict(entries), env)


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





def read_metadata_profile_document(*, env=None):
    from kim_metadata_profiles import (
        METADATA_PROFILE_KEY,
        default_metadata_profile_document,
        decode_metadata_profile_document,
        encode_metadata_profile_document,
    )

    values = read_setting_values(
        {
            METADATA_PROFILE_KEY: encode_metadata_profile_document(
                default_metadata_profile_document()
            ),
        },
        env=env,
    )

    return decode_metadata_profile_document(
        values[METADATA_PROFILE_KEY]
    )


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
_TRACE_LAUNCH_NS = None


def execution_tracing_enabled(*, env=None):
    """Keep one activation decision for the process lifetime."""
    global _TRACE_ACTIVATION, _TRACE_ORIGIN_NS, _TRACE_LAUNCH_NS

    if env is not None:
        return _read_execution_tracing_enabled(env=env)

    if _TRACE_ACTIVATION is None:
        from time import perf_counter_ns

        started = perf_counter_ns()
        enabled = _read_execution_tracing_enabled()

        _TRACE_ORIGIN_NS = started if enabled else None
        _TRACE_ACTIVATION = enabled

        if enabled:
            dispatch = os.environ.pop("KIMNG_TRACE_DISPATCH_US", "")
            handoff = os.environ.pop("KIMNG_TRACE_HANDOFF_US", "")
            if all(len(value) == 16 and value.isascii() and value.isdecimal()
                   for value in (dispatch, handoff)):
                from time import time_ns

                # Pair both clocks after reading Settings. Keep the
                # original activation timestamp as the handoff endpoint.
                sampled = perf_counter_ns()
                wall = time_ns()
                first, last = int(dispatch) * 1000, int(handoff) * 1000
                dispatcher = sampled - (wall - first)
                interpreter = sampled - (wall - last)
                if 0 <= started - interpreter <= started - dispatcher <= 300_000_000_000:
                    _TRACE_LAUNCH_NS = (dispatcher, interpreter)
            else:
                try:
                    from time import clock_gettime_ns, CLOCK_BOOTTIME

                    with open("/proc/self/stat", "r", encoding="ascii") as _stat:
                        _raw = _stat.read()
                    _ticks = int(_raw[_raw.rfind(")") + 2:].split()[19])
                    _start_boot = _ticks * 1_000_000_000 // os.sysconf("SC_CLK_TCK")
                    _elapsed_ns = clock_gettime_ns(CLOCK_BOOTTIME) - _start_boot
                    if 0 <= _elapsed_ns <= 300_000_000_000:
                        _proc_start = perf_counter_ns() - _elapsed_ns
                        if _proc_start <= started:
                            _TRACE_LAUNCH_NS = (_proc_start, _proc_start)
                except (OSError, ValueError, IndexError, AttributeError):
                    pass

    return _TRACE_ACTIVATION


def execution_trace_origin():
    """Earliest shared tracing activation boundary in this process."""
    execution_tracing_enabled()
    return _TRACE_ORIGIN_NS


def execution_trace_launch():
    """Validated dispatcher and handoff times on the process clock."""
    execution_tracing_enabled()
    return _TRACE_LAUNCH_NS


# Logical action label, Settings description, preview extension, separator.
AFFIX_ITEMS = (
    ('compressed', 'Compression', 'jpg', '_'),
    ('resized', 'Resize', 'jpg', '_'),
    ('web', 'Web export', 'jpg', '_'),
    ('rotated', 'Rotate', 'jpg', '_'),
    ('auto_rotated', 'Auto-rotate', 'jpg', '_'),
    ('flipped_vertical', 'Flip', 'jpg', '_'),
    ('flipped_horizontal', 'Flop', 'jpg', '_'),
    ('stripped', 'Remove all metadata', 'jpg', '_'),
    ('gps', 'Remove GPS metadata', 'jpg', '_'),
    ('ai', 'Remove AI metadata', 'jpg', '_'),
    ('copyright', 'Copyright information', 'jpg', '_'),
    ('timeshift', 'Shift image capture time', 'jpg', '_'),
    ('datesync', 'Synchronize dates', 'jpg', '_'),
    ('transcoded', 'Video transcode', 'mp4', '-'),
    ('frame', 'Extract video frame', 'png', '_'),
    ('thumbnail', 'Video thumbnail', 'jpg', '_'),
    ('contact-sheet', 'Video contact sheet', 'jpg', '_'),
    ('audio', 'Extract audio', 'mp3', '-'),
    ('muted', 'Remove video audio', 'mp4', '-'),
    ('animated', 'GIF from video', 'gif', '_'),
    ('slideshow', 'Slideshow from images', 'mp4', '_'),
)
_AFFIX_DEFAULT_VALUES = {
    'flipped_vertical': 'flipped_vertical',
    'flipped_horizontal': 'flopped_horizontal',
}
AFFIX_DEFAULTS = {
    "KIM_AFFIX_" + tag.upper().replace("-", "_"): _AFFIX_DEFAULT_VALUES.get(tag, tag)
    for tag, _description, _extension, _separator in AFFIX_ITEMS
}

PROCESSING_CHOICES = {
    "KIM_PROCESSING_JPEG_SCAN": {
        "auto", "baseline", "progressive",
    },
    "KIM_PROCESSING_JPEG_OPTIMIZE": {
        "yes", "no",
    },
    "KIM_PROCESSING_JP2_MODE": {
        "lossless", "lossy",
    },
    "KIM_PROCESSING_RESIZE_FILTER": {
        "auto", "Lanczos", "Cubic", "Point",
    },
}

SETTINGS_SCHEMA_KEY = "KIM_SETTINGS_SCHEMA"
SETTINGS_SCHEMA_VERSION = "1"

VALID_POLICIES = {"create", "overwrite"}
VALID_AFFIXES = {"prefix", "suffix"}


def default_settings():
    """Return a fresh copy of all KIMng Settings defaults without importing Qt."""
    from kim_destination import DESTINATION_FOLDER_KEY, DESTINATION_MODE_KEY
    from kim_metadata_profiles import (
        METADATA_PROFILE_KEY,
        default_metadata_profile_document,
        encode_metadata_profile_document,
    )

    return {
        METADATA_PROFILE_KEY: encode_metadata_profile_document(
            default_metadata_profile_document()
        ),
        **WORKFLOW_PLANNING_DEFAULTS,
        **PROCESSING_DEFAULTS,
        "KIM_EXECUTION_TRACE": "no",
        "KIM_POLICY": "create",
        "KIM_POLICY_LOCKED": "no",
        DESTINATION_MODE_KEY: "source",
        DESTINATION_FOLDER_KEY: "",
        "KIM_COMPLETION_NOTIFY": "inactive",
        "KIM_COMPLETION_OPEN_OUTPUT": "no",
        "KIM_COMPLETION_SOUND": "no",
        "KIM_AFTER_REPORT_MODE": "issues",
        "KIM_AFTER_REPORT_DESTINATIONS": "yes",
        "KIM_AFTER_REPORT_DETAILS": "no",
        "KIM_LOCATION_UNITS": "system",
        "KIM_LOCATION_ONLINE_MAPS": "no",
        "KIM_NAME_AFFIX_POSITION": "suffix",
        **AFFIX_DEFAULTS,
        "KIM_WEB_QUALITY_JPEG": "95",
        "KIM_WEB_QUALITY_WEBP": "95",
        "KIM_WEB_QUALITY_AVIF": "95",
    }


def normalized_quality(value):
    if value.isascii() and value.isdecimal() and len(value) <= 3:
        number = int(value)
        if 1 <= number <= 100:
            return str(number)
    return None


def validated_setting(key, value):
    """Return a normalized valid preference, or None."""
    import re
    from kim_destination import (
        DESTINATION_FOLDER_KEY,
        DESTINATION_MODE_KEY,
        valid_destination_preference,
    )
    from kim_metadata_profiles import (
        METADATA_PROFILE_KEY,
        decode_metadata_profile_document,
        encode_metadata_profile_document,
    )

    if not isinstance(value, str):
        return None

    if any(character in value for character in ("\r", "\n", "\0")):
        return None

    if key == METADATA_PROFILE_KEY:
        try:
            return encode_metadata_profile_document(
                decode_metadata_profile_document(value)
            )
        except (ValueError, TypeError, RecursionError):
            return None

    if key == DESTINATION_FOLDER_KEY:
        return value if valid_destination_preference(value) else None

    if key == "KIM_DESTINATION_SUBFOLDER_MODE":
        return (
            value
            if value in {"none", "named", "operation"}
            else None
        )

    if key == "KIM_DESTINATION_SUBFOLDER_NAME":
        if (
            1 <= len(value) <= 64
            and value == value.strip()
            and value not in (".", "..")
            and not any(character in value for character in '/\\')
            and all(character.isprintable() for character in value)
        ):
            return value
        return None

    # Normalize the retired prompt preference to the safe default.
    if key == "KIM_POLICY" and value == "prompt":
        return "create"

    if key == "KIM_FILENAME_COLLISION_POLICY":
        return value if value in {"number", "skip", "block"} else None

    if key in PROCESSING_CHOICES:
        return value if value in PROCESSING_CHOICES[key] else None

    if key == "KIM_PROCESSING_JP2_QUALITY":
        return normalized_quality(value)

    if key == "KIM_PROCESSING_BACKGROUND":
        if re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
            return value.upper()
        return None

    choices = {
        DESTINATION_MODE_KEY: {"source", "preferred"},
        "KIM_POLICY": VALID_POLICIES,
        "KIM_POLICY_LOCKED": {"yes", "no"},
        "KIM_LOCATION_UNITS": {"system", "imperial", "metric"},
        "KIM_LOCATION_ONLINE_MAPS": {"yes", "no"},
        "KIM_NAME_AFFIX_POSITION": VALID_AFFIXES,
        "KIM_COMPLETION_NOTIFY": {"always", "inactive", "never"},
        "KIM_COMPLETION_OPEN_OUTPUT": {"yes", "no"},
        "KIM_COMPLETION_SOUND": {"yes", "no"},
        "KIM_EXECUTION_TRACE": {"yes", "no"},
        "KIM_AFTER_REPORT_MODE": {"always", "issues", "never"},
        "KIM_AFTER_REPORT_DESTINATIONS": {"yes", "no"},
        "KIM_AFTER_REPORT_DETAILS": {"yes", "no"},
    }

    if key in choices:
        return value if value in choices[key] else None

    if key in AFFIX_DEFAULTS:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", value):
            return None
        if (
            key == "KIM_AFFIX_FLIPPED_HORIZONTAL"
            and value == "flipped_horizontal"
        ):
            return "flopped_horizontal"
        return value

    if key.startswith("KIM_WEB_QUALITY_") and key in default_settings():
        return normalized_quality(value)

    return None


def settings_schema(entries):
    versions = [
        value for key, value in entries
        if key == SETTINGS_SCHEMA_KEY
    ]
    if not versions:
        return "unversioned"
    if versions != [SETTINGS_SCHEMA_VERSION]:
        raise ValueError(
            "Unsupported or ambiguous Settings schema. "
            "The configuration has not been modified."
        )
    return SETTINGS_SCHEMA_VERSION


def settings_from_entries(entries):
    settings_schema(entries)
    settings = default_settings()
    for key, value in entries:
        if key not in settings:
            continue
        normalized = validated_setting(key, value)
        if normalized is not None:
            settings[key] = normalized
    return settings


def load_settings(path):
    return settings_from_entries(read_settings(path))


def settings_file_identity(path):
    """Detect external replacement and observable in-place changes."""
    from pathlib import Path

    path = Path(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(
            "KIMng Settings must be an ordinary regular file."
        )
    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
        info.st_mode,
        info.st_uid,
    )


def settings_snapshot(path):
    before = settings_file_identity(path)
    entries = tuple(read_settings(path))
    after = settings_file_identity(path)
    if before != after:
        raise ValueError(
            "Settings changed while being read. Reopen Settings."
        )
    settings_schema(entries)
    return before, entries


def prepare_settings_file(path, settings, entries):
    """Stage a complete configuration before replacing the file."""
    import re
    import tempfile
    from pathlib import Path
    from kim_metadata_profiles import RETIRED_METADATA_PROFILE_KEYS

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    settings_schema(entries)
    defaults = default_settings()

    # Preserve valid unknown literal keys, including their ordering
    # and repeated occurrences. Do not interpret their values.
    preserved = []
    for key, value in entries:
        if (
            key in defaults
            or key == SETTINGS_SCHEMA_KEY
            or key in RETIRED_METADATA_PROFILE_KEYS
        ):
            continue
        if (
            not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key)
            or any(character in value for character in ("\r", "\n", "\0"))
        ):
            raise ValueError(
                "The existing configuration contains an unknown "
                "entry that cannot be safely preserved."
            )
        preserved.append((key, value))

    payload = (
        "# KIMng user preferences\n"
        "# Environment variables may override applicable preferences.\n"
        f"{SETTINGS_SCHEMA_KEY}={SETTINGS_SCHEMA_VERSION}\n"
        + "".join(f"{key}={settings[key]}\n" for key in defaults)
    )
    if preserved:
        payload += "\n# Preferences owned by other components\n"
        payload += "".join(f"{key}={value}\n" for key, value in preserved)

    encoded = payload.encode("utf-8")
    if len(encoded) > MAX_SETTINGS_BYTES:
        raise ValueError(
            "The resulting configuration exceeds its size limit."
        )

    fd, temporary = tempfile.mkstemp(
        prefix=".settings-",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise

    return Path(temporary)


class _SettingsFileLock:
    """Advisory non-blocking POSIX lock matching the Settings .unlock() contract."""
    def __init__(self, fd):
        self._fd = fd

    def unlock(self):
        import fcntl

        if self._fd is not None:
            fd = self._fd
            self._fd = None
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)


def settings_lock(path):
    """Acquire an exclusive non-blocking Settings write lock without Qt."""
    import fcntl
    from pathlib import Path

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".kimng-write.lock")

    if lock_path.is_symlink():
        raise ValueError("Unexpected Settings lock type.")

    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
        ):
            raise ValueError("Unexpected Settings lock ownership.")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise OSError(
                "Another Settings instance is saving preferences. "
                "Retry after that operation finishes."
            ) from exc
    except BaseException:
        os.close(fd)
        raise

    return _SettingsFileLock(fd)


def _validated_settings(settings, *, partial=False):
    """Normalize a complete settings inventory or an explicit update."""
    from kim_translation import tr

    keys = set(default_settings())
    if not (set(settings) <= keys if partial else set(settings) == keys):
        raise ValueError(tr("Incomplete or unexpected Settings inventory."))

    result = {}
    for key, value in settings.items():
        normalized = validated_setting(key, value)
        if normalized is None:
            raise ValueError(tr("Invalid preference: {key}").format(key=key))
        result[key] = normalized
    return result


def validate_pending_settings(settings):
    """Validate the complete Settings draft, including dependent choices."""
    from kim_destination import DESTINATION_FOLDER_KEY, DESTINATION_MODE_KEY
    from kim_translation import tr

    result = _validated_settings(settings)
    if (result[DESTINATION_MODE_KEY] == "preferred"
            and not result[DESTINATION_FOLDER_KEY]):
        raise ValueError(tr("Choose a preferred destination folder."))
    return result


def publish_settings_file(path, temporary, expected_snapshot, *,
                          changed_message="Settings changed during saving. Reopen Settings."):
    """Publish a prepared Settings file while its caller holds the write lock."""
    if settings_snapshot(path) != expected_snapshot:
        raise ValueError(changed_message)
    os.replace(temporary, path)


def _prepare_merged_settings_file(path, updates, entries):
    """Patch only updated literal keys while keeping unrelated raw entries intact."""
    import re
    import tempfile
    from pathlib import Path

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    settings_schema(entries)

    written = set()
    patched = []
    for key, value in entries:
        if key in updates:
            if key not in written:
                patched.append((key, updates[key]))
                written.add(key)
            continue
        if (
            not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key)
            or any(character in value for character in ("\r", "\n", "\0"))
        ):
            raise ValueError(
                "The existing configuration contains an entry "
                "that cannot be safely preserved."
            )
        patched.append((key, value))

    for key, value in updates.items():
        if key not in written:
            patched.append((key, value))

    has_schema = any(key == SETTINGS_SCHEMA_KEY for key, _ in patched)
    lines = [
        "# KIMng user preferences\n",
        "# Environment variables may override applicable preferences.\n",
    ]
    if not has_schema:
        lines.append(f"{SETTINGS_SCHEMA_KEY}={SETTINGS_SCHEMA_VERSION}\n")
    lines.extend(f"{key}={value}\n" for key, value in patched)

    encoded = "".join(lines).encode("utf-8")
    if len(encoded) > MAX_SETTINGS_BYTES:
        raise ValueError("The resulting configuration exceeds its size limit.")

    fd, temporary = tempfile.mkstemp(prefix=".settings-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return Path(temporary)


def save_settings(path, settings, *, merge=False):
    """Persist complete settings or merge a benign preference update under the lock."""
    from pathlib import Path

    path = Path(path)
    if merge:
        if not set(settings) <= {
            "KIM_LOCATION_UNITS",
            "KIM_LOCATION_ONLINE_MAPS",
        }:
            raise ValueError("Only benign location preferences may be merged.")
        settings = _validated_settings(settings, partial=True)
    else:
        settings = validate_pending_settings(settings)

    lock = settings_lock(path)
    temporary = None
    try:
        snapshot = settings_snapshot(path)
        if merge and snapshot[0] is not None:
            temporary = _prepare_merged_settings_file(path, settings, snapshot[1])
        else:
            merged = (settings_from_entries(snapshot[1]) | settings) if merge else settings
            temporary = prepare_settings_file(path, merged, snapshot[1])
        publish_settings_file(path, temporary, snapshot)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        lock.unlock()


def system_location_units():
    # Qt follows the desktop's regional measurement setting.
    try:
        from PySide6.QtCore import QLocale
        if QLocale.system().measurementSystem() in (QLocale.ImperialUSSystem, QLocale.ImperialUKSystem):
            return 'imperial'
    except (ImportError, AttributeError, RuntimeError):
        pass
    return 'metric'


def location_unit_choices():
    system = system_location_units()
    other = 'metric' if system == 'imperial' else 'imperial'
    return [('System (' + system.title() + ')', 'system'), (other.title(), other)]


def location_unit_selection(value):
    # A legacy explicit choice equal to today's system becomes Follow System.
    return 'system' if value == system_location_units() else value
