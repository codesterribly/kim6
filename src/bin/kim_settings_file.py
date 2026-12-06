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
