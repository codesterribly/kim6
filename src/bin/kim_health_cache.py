"""Bounded, optional persistent Image Health observations."""

import hashlib
import fcntl
import json
import os
import sqlite3
import stat
import time

from pathlib import Path
from threading import Lock

from kim_process import source_token


MAX_ENTRIES = 25000
MAX_BYTES = 64 * 1024**2
MAX_RECORD_BYTES = 128 * 1024
MAX_AGE = 30 * 86400

SCHEMA_VERSION = 2

# Retain only qualified structural and decoding observations.
FIELDS = frozenset({
    "format",
    "extension",
    "suggested",
    "stamp",
    "mismatch",
    "extension_detail",
    "integrity",
    "dimensions",
    "frames",
    "size",
    "integrity_findings",
    "structural_checked",
    "structural_observed",
    "status",
    "findings",
    "detail",
    "jpeg_checks",
    "primary_only",
    "animated",
    "decode_status",
    "decode_findings",
    "animation_timing",
    "gif_timing",
})


def cache_root():
    base = os.environ.get("XDG_CACHE_HOME")

    if not base or not Path(base).is_absolute():
        base = Path.home() / ".cache"

    return Path(base) / "kimng" / "image-health"


def acquire_cache_lock(root, *, exclusive=False):
    """Hold a shared inspection or exclusive maintenance lock."""
    root = Path(root)

    info = root.lstat()

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise OSError("Unsafe Image Health cache directory")

    fd = os.open(
        root / "cache.lock",
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
        0o600,
    )

    try:
        info = os.fstat(fd)

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or info.st_mode & 0o077
        ):
            raise OSError("Unsafe Image Health cache lock")

        mode = (
            fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        )

        fcntl.flock(fd, mode | fcntl.LOCK_NB)

        return fd

    except BaseException:
        os.close(fd)
        raise


def inspect_cache_storage(root=None, *, clear=False):
    """Inspect or clear only the known persistent cache files."""
    root = Path(root) if root else cache_root()

    if not root.exists() and not root.is_symlink():
        return {
            "state": "absent",
            "bytes": 0,
            "entries": 0,
        }

    lock = acquire_cache_lock(root, exclusive=True)

    try:
        database = root / "observations.sqlite3"

        allowed = {
            "cache.lock",
            "observations.sqlite3",
            "observations.sqlite3-journal",
            "observations.sqlite3-wal",
            "observations.sqlite3-shm",
        }

        files = []

        with os.scandir(root) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)

                if (
                    entry.name not in allowed
                    or not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_nlink != 1
                    or info.st_mode & 0o077
                ):
                    raise OSError(
                        "Unexpected Image Health cache entry"
                    )

                if entry.name != "cache.lock":
                    files.append((
                        Path(entry.path), info.st_size
                    ))

        if clear:
            # Never remove the lock file: its inode is the
            # shared interprocess coordination identity.
            for path, _ in files:
                path.unlink()

            return {
                "state": "cleared",
                "bytes": 0,
                "entries": 0,
            }

        size = sum(size for _, size in files)
        count = 0

        if database.is_file():
            with sqlite3.connect(
                database.as_uri() + "?mode=ro",
                uri=True,
                timeout=0.25,
            ) as connection:
                count = connection.execute(
                    "SELECT COUNT(*) FROM observations"
                ).fetchone()[0]

        return {
            "state": "available" if files else "absent",
            "bytes": size,
            "entries": count,
        }

    finally:
        os.close(lock)


def validator_fingerprint():
    """Identify the installed inspection implementation and dependencies."""
    import shutil
    import sys

    from kim_process import checkpoint

    digest = hashlib.sha256()
    root = Path(__file__).resolve().parent

    # Hash installed Python implementation files once per scan.
    # This deliberately invalidates results after any KIMng
    # backend update rather than risking a stale observation.
    for path in sorted(root.glob("kim_*.py")):
        checkpoint()

        digest.update(path.name.encode("utf-8"))

        with path.open("rb") as stream:
            while True:
                block = stream.read(1024 * 1024)

                if not block:
                    break

                digest.update(block)

    digest.update(sys.version.encode("utf-8"))

    for name in (
        "exiftool",
        "magick",
        "identify",
        "convert",
        "jpegtran",
        "djxl",
        "heif-info",
        "heif-convert",
        "ffmpeg",
        "ffprobe",
    ):
        checkpoint()

        executable = shutil.which(name)

        digest.update(name.encode("utf-8"))

        if executable is None:
            digest.update(b"unavailable")
            continue

        path = Path(executable).resolve()
        info = path.stat()

        digest.update(str(path).encode("utf-8"))

        digest.update(repr((
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )).encode("ascii"))

    # Debian/Ubuntu package changes may replace linked decoder
    # libraries without replacing the executable itself.
    packages = Path("/var/lib/dpkg/status")

    if packages.is_file():
        info = packages.stat()

        digest.update(repr((
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )).encode("ascii"))

    for name in (
        "LANG", "LC_ALL", "LC_MESSAGES",
        "MAGICK_CONFIGURE_PATH",
        "MAGICK_CODER_MODULE_PATH",
        "LD_LIBRARY_PATH",
        "EXIFTOOL_HOME",
        "HOME",
    ):
        digest.update(name.encode("ascii"))
        digest.update(os.environ.get(
            name, ""
        ).encode("utf-8"))

    return digest.hexdigest()


def identity_for_cache(path):
    return source_token(Path(path).lstat())


def cache_key(path, identity, validator, checks):
    payload = json.dumps(
        [
            SCHEMA_VERSION,
            os.path.abspath(path),
            list(identity),
            validator,
            sorted(checks),
        ],
        ensure_ascii=True,
        separators=(",", ":"),
    )

    return hashlib.sha256(
        payload.encode("utf-8")
    ).hexdigest()


def qualified_observation(row, *, already_filtered=False):
    if row.get("integrity") != "structural":
        return None

    if not row.get("stamp"):
        return None

    if row.get("extension_detail"):
        return None

    if row.get("decode_status") not in (
        "passed", "unchecked"
    ):
        return None

    if already_filtered:
        return row if row.keys() <= FIELDS else None

    return {
        key: value for key, value in row.items()
        if key in FIELDS
    }


class HealthCache:
    """Serialized access to bounded SQLite observation storage."""

    def __init__(self, root=None):
        self.root = Path(root) if root else cache_root()
        self.lock = Lock()
        self.connection = None
        self.pending_writes = 0
        self.batch_size = 64
        self.lock_fd = None

    def open(self):
        if self.connection is not None:
            raise RuntimeError("Image Health cache is already open")

        self.root.mkdir(
            parents=True, exist_ok=True, mode=0o700
        )

        self.lock_fd = acquire_cache_lock(self.root)

        try:
            return self._open_locked()
        except BaseException:
            os.close(self.lock_fd)
            self.lock_fd = None
            raise

    def _open_locked(self):
        self.root.mkdir(
            parents=True, exist_ok=True, mode=0o700
        )

        info = self.root.lstat()

        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise OSError("Unsafe Image Health cache directory")

        database = self.root / "observations.sqlite3"

        fd = os.open(
            database,
            os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
            0o600,
        )

        try:
            info = os.fstat(fd)

            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_nlink != 1
                or info.st_mode & 0o077
            ):
                raise OSError("Unsafe Image Health cache database")
        finally:
            os.close(fd)

        connection = sqlite3.connect(
            database,
            timeout=0.25,
            check_same_thread=False,
        )

        try:
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA synchronous=NORMAL")

            page_size = connection.execute(
                "PRAGMA page_size"
            ).fetchone()[0]

            connection.execute(
                f"PRAGMA max_page_count={MAX_BYTES // page_size}"
            )

            connection.execute("""
                CREATE TABLE IF NOT EXISTS observations (
                    key TEXT PRIMARY KEY,
                    created INTEGER NOT NULL,
                    accessed INTEGER NOT NULL,
                    payload TEXT NOT NULL
                )
            """)

            connection.execute("""
                CREATE INDEX IF NOT EXISTS observations_accessed
                ON observations(accessed)
            """)

            connection.execute("""
                DELETE FROM observations
                WHERE created < ?
            """, (int(time.time()) - MAX_AGE,))

            connection.commit()

        except BaseException:
            connection.close()
            raise

        self.connection = connection
        return self

    def get(self, key):
        with self.lock:
            if self.connection is None:
                return None

            try:
                now = int(time.time())

                found = self.connection.execute("""
                    SELECT payload FROM observations
                    WHERE key = ? AND created >= ?
                """, (key, now - MAX_AGE)).fetchone()

                if found is None:
                    return None

                row = json.loads(found[0])

                if not isinstance(row, dict):
                    return None

                if qualified_observation(row, already_filtered=True) is None:
                    return None

                # A cache hit does not require a disk write.
                # Eviction uses the most recent stored observation.
                return row

            except (
                sqlite3.Error, ValueError, TypeError
            ):
                return None

    def put(self, key, row):
        observation = qualified_observation(row)

        if observation is None:
            return False

        try:
            payload = json.dumps(
                observation,
                ensure_ascii=True,
                allow_nan=False,
                separators=(",", ":"),
            )
        except (TypeError, ValueError):
            return False

        if len(payload.encode("utf-8")) > MAX_RECORD_BYTES:
            return False

        with self.lock:
            if self.connection is None:
                return False

            try:
                now = int(time.time())

                self.connection.execute("""
                    INSERT OR REPLACE INTO observations
                    VALUES (?, ?, ?, ?)
                """, (key, now, now, payload))

                self.pending_writes += 1

                if self.pending_writes >= self.batch_size:
                    self._flush_locked()

                return True

            except sqlite3.Error:
                self.connection.rollback()
                self.pending_writes = 0
                return False

    def _flush_locked(self):
        if not self.pending_writes:
            return

        count = self.connection.execute(
            "SELECT COUNT(*) FROM observations"
        ).fetchone()[0]

        excess = count - MAX_ENTRIES

        if excess > 0:
            self.connection.execute("""
                DELETE FROM observations WHERE key IN (
                    SELECT key FROM observations
                    ORDER BY accessed, key
                    LIMIT ?
                )
            """, (excess,))

        self.connection.commit()
        self.pending_writes = 0

    def flush(self):
        with self.lock:
            if self.connection is None:
                return

            try:
                self._flush_locked()
            except sqlite3.Error:
                self.connection.rollback()
                self.pending_writes = 0

    def close(self):
        with self.lock:
            if self.connection is not None:
                try:
                    self._flush_locked()
                except sqlite3.Error:
                    self.connection.rollback()
                finally:
                    self.connection.close()
                    self.connection = None
                    self.pending_writes = 0

            if self.lock_fd is not None:
                os.close(self.lock_fd)
                self.lock_fd = None

    def __enter__(self):
        return self.open()

    def __exit__(self, *_):
        self.close()
