"""Shared read-only installation diagnostics.

The installer imports this module from its trusted checkout.
Settings uses the installed copy for local diagnostic reporting.
"""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()


import hashlib
import json
import os
import re
import shutil
import stat
import subprocess

from pathlib import PurePosixPath


REQUIRED_MANIFEST_ENTRIES = (
    "bin/kim_all",
    "bin/kim_dependencies.sh",
    "bin/kim_recipe_core.py",
    "bin/kim_recipe_menu.py",
    "bin/kim_settings_file.py",
)


def regular_file(path):
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def safe_directory(path):
    return path.is_dir() and not path.is_symlink()


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate manifest key: {key}")
        result[key] = value
    return result


def read_manifest(runtime, *, size_limit=2 * 1024 * 1024):
    path = runtime / ".kimng-manifest"

    if not regular_file(path):
        return None

    if path.stat().st_size > size_limit:
        raise ValueError("Manifest exceeds size limit")

    manifest = json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=reject_duplicate_keys,
    )

    if not isinstance(manifest, dict):
        raise ValueError("Invalid manifest object")
    if manifest.get("schema") != 1:
        raise ValueError("Unsupported manifest schema")
    if manifest.get("project") != "KIMng":
        raise ValueError("Incorrect manifest project")

    files = manifest.get("files")

    if not isinstance(files, dict) or not files:
        raise ValueError("Missing runtime inventory")

    revision = manifest.get("revision")

    if revision is not None and (
        not isinstance(revision, str)
        or not re.fullmatch(r"[0-9a-f]{40,64}", revision)
    ):
        raise ValueError("Invalid source revision")

    fingerprint = hashlib.sha256(
        json.dumps(
            files, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()

    if fingerprint != manifest.get("build_sha256"):
        raise ValueError("Manifest fingerprint mismatch")

    return manifest


def inspect_runtime_file(runtime, name, expected):
    """Return a status, explanation and verified path if available."""

    if not isinstance(name, str):
        return "unsafe", "Invalid manifest filename", None

    relative = PurePosixPath(name)

    if (
        not name
        or relative.is_absolute()
        or ".." in relative.parts
        or relative.as_posix() != name
        or name == "."
        or not isinstance(expected, dict)
    ):
        return "unsafe", "Unsafe manifest entry", None

    path = runtime

    for part in relative.parts:
        path = path / part

        if path.is_symlink():
            return "unsafe", "Symbolic link in runtime path", None

    try:
        info = path.lstat()
    except FileNotFoundError:
        return "missing", "Missing runtime file", None
    except OSError as error:
        return "unsafe", str(error), None

    if not stat.S_ISREG(info.st_mode):
        return "unsafe", "Missing or unsafe file", None

    if info.st_size != expected.get("size"):
        return "changed", "File size differs", None

    if stat.S_IMODE(info.st_mode) != expected.get("mode"):
        return "changed", "File permissions differ", None

    try:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(
                stream, "sha256"
            ).hexdigest()
    except OSError as error:
        return "unsafe", str(error), None

    if digest != expected.get("sha256"):
        return "changed", "SHA-256 checksum differs", None

    return "verified", "", path


def inspect_manifest_files(runtime, manifest):
    for name, expected in sorted(manifest["files"].items()):
        yield name, *inspect_runtime_file(runtime, name, expected)


def dependency_results(script):
    """Run the authoritative dependency probe and validate its rows."""

    if not regular_file(script):
        return None

    try:
        result = subprocess.run(
            ["bash", str(script)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            check=True,
            timeout=120,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
    except (OSError, subprocess.SubprocessError):
        return None

    rows = []

    for line in result.stdout.splitlines():
        fields = line.split("|")

        if (
            len(fields) != 5
            or fields[0] not in ("required", "optional")
            or fields[4] not in ("Available", "Unavailable")
        ):
            return None

        rows.append(tuple(fields))

    return rows or None


def missing_action_dependencies(commands):
    """Check only the external executables required by this action."""
    labels = {
        "magick": "ImageMagick 7",
        "exiftool": "ExifTool",
        "ffmpeg": "FFmpeg",
        "ffprobe": "FFmpeg",
    }

    return [
        f"{labels.get(command, command)} ({command})"
        for command in dict.fromkeys(commands)
        if shutil.which(command) is None
    ]


from kim_process import trace_span


@trace_span("admission.dependencies")
def require_action_dependencies(commands):
    """Fail before processing when an essential executable is absent."""
    missing = missing_action_dependencies(commands)

    if missing:
        raise RuntimeError(
            "Required dependency is unavailable: "
            + ", ".join(missing)
        )


def has_display():
    """Return whether a graphical X11 or Wayland display is available."""
    return bool(
        os.environ.get("DISPLAY")
        or os.environ.get("WAYLAND_DISPLAY")
    )


def report_startup_failure(title, message):
    """Report an application launch failure without requiring Qt imports."""
    import sys

    print(f"{title}: {message}", file=sys.stderr)

    if not has_display():
        return

    dialog = shutil.which("kdialog")

    if dialog:
        try:
            subprocess.run(
                [dialog, "--title", title, "--error", message],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass


def show_action_error(title, message, *, parent=None, plain_text=False):
    """Present an action error via Qt when a display is available, else stderr."""
    import sys

    if not has_display():
        print(f"{title}: {message}", file=sys.stderr)
        return

    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except Exception:
        report_startup_failure(title, message)
        return

    _app = QApplication.instance() or QApplication(sys.argv[:1])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(_app, _kimng_gui_trace_started)
    if plain_text:
        from PySide6.QtCore import Qt

        box = QMessageBox(parent)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Critical)
        box.setTextFormat(Qt.PlainText)
        box.setText(message)
        box.exec()
        return
    QMessageBox.critical(parent, title, message)
