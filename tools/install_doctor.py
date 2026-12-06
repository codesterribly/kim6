#!/usr/bin/env python3
"""Read-only diagnostics for an installed KIMng build."""

import hashlib
import json
import os
import re
import socket
import stat
import subprocess
import sys

from pathlib import Path, PurePosixPath


class DiagnosticReport:
    def __init__(self):
        self.errors = 0
        self.warnings = 0
        self.verbose = "--verbose" in sys.argv

        self.color = (
            sys.stdout.isatty()
            and "NO_COLOR" not in os.environ
            and os.environ.get("TERM", "dumb") != "dumb"
        )

    def emit(self, level, message):
        colors = {
            "PASS": "\033[1;32m",
            "WARN": "\033[1;33m",
            "FAIL": "\033[1;31m",
            "INFO": "\033[1;36m",
        }

        label = level

        if self.color:
            label = colors[level] + level + "\033[0m"

        print(f"{label}  {message}", flush=True)

    def passed(self, message):
        self.emit("PASS", message)

    def warn(self, message):
        self.warnings += 1
        self.emit("WARN", message)

    def fail(self, message):
        self.errors += 1
        self.emit("FAIL", message)

    def info(self, message):
        self.emit("INFO", message)

    def section(self, title):
        print()
        print(title)
        print("-" * 64)

    def show_art(self, name):
        if not self.color:
            return False

        path = (
            Path(__file__).resolve().parent
            / f"install-art-{name}.ansi"
        )

        try:
            content = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return False

        if not content.strip():
            return False

        print(content, end="")
        print("\033[0m", end="", flush=True)
        return True

    def opening(self):
        if not self.show_art("doctor-crusher"):
            print()
            print("I'll run a full diagnostic on your installation.")
            print("This won't hurt a bit.")

    def finish(self):
        print()
        print("-" * 64)

        if self.errors:
            print("KIMng installation requires attention")
        elif self.warnings:
            print("KIMng installation has warnings")
        else:
            print("KIMng installation is healthy")

        print(f"Errors: {self.errors} | Warnings: {self.warnings}")
        print("No installation changes made.")
        print()

        if self.errors or self.warnings:
            if not self.show_art("doctor-crusher-concerned"):
                print(
                    "I'm afraid we're going to need "
                    "a little treatment."
                )
        else:
            if not self.show_art("doctor-crusher-healthy"):
                print("You're in excellent shape. I like that.")

        return 1 if self.errors else 0


def regular_file(path):
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def safe_directory(path):
    return path.is_dir() and not path.is_symlink()


def safe_relative(root, name):
    if not isinstance(name, str):
        raise ValueError("Invalid manifest filename")

    relative = PurePosixPath(name)

    if (
        not name
        or relative.is_absolute()
        or ".." in relative.parts
        or relative.as_posix() != name
        or name == "."
    ):
        raise ValueError("Unsafe manifest filename")

    current = root

    for part in relative.parts[:-1]:
        current /= part

        if not safe_directory(current):
            raise ValueError(f"Missing or unsafe directory: {current}")

    return root / name


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def reject_duplicate_keys(pairs):
    result = {}

    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate manifest key: {key}")

        result[key] = value

    return result


def verify_manifest(runtime, report):
    manifest_path = runtime / ".kimng-manifest"

    if not regular_file(manifest_path):
        report.fail("Installed build manifest is missing or unsafe.")
        report.info("Reinstall KIMng to generate a valid manifest.")
        return False

    try:
        if manifest_path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("Manifest exceeds size limit")

        manifest = json.loads(
            manifest_path.read_text(encoding="utf-8"),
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
                files,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()

        if fingerprint != manifest.get("build_sha256"):
            raise ValueError("Manifest fingerprint mismatch")

    except (OSError, ValueError, TypeError) as exc:
        report.fail(f"Invalid build manifest: {exc}")
        return False

    report.passed("Installed build manifest is internally consistent")

    print(f"      Revision: {revision or 'Unknown'}")
    print(f"      Installed: {manifest.get('installed_utc', 'Unknown')}")

    if manifest.get("modified_checkout") is True:
        report.info("Build was installed from a modified checkout")

    verified = 0
    compiled = 0
    errors_before = report.errors

    required_entries = (
        "bin/kim_all",
        "bin/kim_dependencies.sh",
        "bin/kim_recipe_core.py",
        "bin/kim_recipe_menu.py",
        "bin/kim_settings_file.py",
    )

    for name in required_entries:
        if name not in files:
            report.fail(f"Required manifest entry missing: {name}")

    for name, expected in sorted(files.items()):
        try:
            path = safe_relative(runtime, name)

            if not regular_file(path):
                raise ValueError("Missing or unsafe file")

            if not isinstance(expected, dict):
                raise ValueError("Invalid manifest entry")

            info = path.stat()

            if info.st_size != expected.get("size"):
                raise ValueError("File size differs")

            if stat.S_IMODE(info.st_mode) != expected.get("mode"):
                raise ValueError("File permissions differ")

            if file_digest(path) != expected.get("sha256"):
                raise ValueError("SHA-256 checksum differs")

            verified += 1

            if name.startswith("bin/") and name.endswith(".py"):
                compile(path.read_bytes(), str(path), "exec")
                compiled += 1

            if report.verbose:
                report.passed(name)

        except (OSError, ValueError, SyntaxError, TypeError) as exc:
            report.fail(f"{name}: {exc}")

    if verified == len(files):
        report.passed(f"{verified}/{len(files)} runtime files verified")
    else:
        report.info(f"{verified}/{len(files)} runtime files verified")

    if report.errors == errors_before:
        report.passed(f"{compiled} Python modules compile")
        return True

    report.info("Reinstall KIMng to restore damaged runtime files.")
    return False


def verify_menus(prefix, runtime, report):
    # Reuse the existing authoritative inventory and ownership check.
    source = Path(__file__).resolve().parents[1]

    script = r'''
set -euo pipefail

SOURCE_DIR="$1"
PREFIX="$2"
RUNTIME="$PREFIX/kimng"

source "$SOURCE_DIR/tools/install_inventory.sh"

for name in "${menu_names[@]}"; do
    path="$PREFIX/$name"

    if ! menu_is_kimng "$path"; then
        printf 'FAIL|%s|Missing or invalid service menu\n' "$name"
    elif [ "$(stat -c '%a' -- "$path")" != 755 ]; then
        printf 'FAIL|%s|Incorrect permissions\n' "$name"
    else
        printf 'PASS|%s|Verified ownership and permissions\n' "$name"
    fi
done
'''

    result = subprocess.run(
        ["bash", "-c", script, "doctor", str(source), str(prefix)],
        capture_output=True,
        text=True,
        timeout=45,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )

    verified = 0
    total = 0

    for line in result.stdout.splitlines():
        parts = line.split("|", 2)

        if len(parts) != 3:
            continue

        level, name, detail = parts
        total += 1

        if level == "PASS":
            verified += 1

            if report.verbose:
                report.passed(f"{name}: {detail}")
        else:
            report.fail(f"{name}: {detail}")

    if result.returncode or not total:
        report.fail("Desktop menu verification could not complete.")
    elif verified == total:
        report.passed(f"{verified}/{total} desktop menus verified")


def verify_dependencies(runtime, report):
    dependency_script = runtime / "bin/kim_dependencies.sh"

    result = subprocess.run(
        ["bash", str(dependency_script)],
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )

    if result.returncode:
        report.fail("Dependency diagnostics could not complete.")
        return

    counts = {
        "required": [0, 0],
        "optional": [0, 0],
    }

    for line in result.stdout.splitlines():
        parts = line.split("|", 4)

        if len(parts) != 5:
            continue

        group, tool, label, purpose, status = parts

        if group not in counts:
            continue

        counts[group][1] += 1

        if status == "Available":
            counts[group][0] += 1

            if report.verbose:
                report.passed(label)

        elif group == "required":
            report.fail(f"{label} unavailable: {purpose}")

        else:
            report.warn(f"{label} unavailable: {purpose}")

    for group, (available, total) in counts.items():
        if not total:
            report.fail(f"No {group} dependency results received.")
        elif available == total:
            report.passed(
                f"{available}/{total} {group} dependencies available"
            )
        else:
            report.info(
                f"{available}/{total} {group} dependencies available"
            )


def verify_configuration(runtime, prefix, report):
    script = r'''
import os
import sys

from pathlib import Path

runtime = Path(sys.argv[1])
prefix = Path(sys.argv[2])

sys.path.insert(0, str(runtime / "bin"))

from kim_settings_file import read_settings
from kim_recipe_core import load_library
from kim_recipe_menu import render

config = Path(
    os.environ.get("XDG_CONFIG_HOME")
    or Path.home() / ".config"
) / "kimng"

try:
    read_settings(config / "settings.conf")
    print("PASS|Settings file readable")
except (OSError, ValueError):
    print("FAIL|Settings file is unreadable or invalid")

try:
    library = load_library()
    print("PASS|Recipe library valid")

    menu = prefix / "kim_recipes.desktop"

    expected = render(
        library,
        runtime / "bin/kim_recipe_core.py",
    )

    if menu.is_symlink() or not menu.is_file():
        print("FAIL|Recipes menu missing or unsafe")
    elif menu.read_text(encoding="utf-8") != expected:
        print("WARN|Recipe shortcuts require synchronization")
    else:
        print("PASS|Recipe shortcuts synchronized")

except Exception:
    print("FAIL|Recipe library or shortcut validation failed")
'''

    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            script,
            str(runtime),
            str(prefix),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )

    if result.returncode:
        report.fail("Configuration diagnostics could not complete.")
        return

    for line in result.stdout.splitlines():
        level, separator, message = line.partition("|")

        if not separator:
            continue

        if level == "PASS":
            report.passed(message)
        elif level == "WARN":
            report.warn(message)
        elif level == "FAIL":
            report.fail(message)


def main():
    report = DiagnosticReport()
    report.opening()

    prefix = Path(sys.argv[1]).absolute()

    print()
    print("KIMng | Installation Doctor")
    print("-" * 64)
    print(f"Host:   {socket.gethostname()}")
    print(f"Target: {prefix}")

    report.section("01  Installation integrity")

    if prefix.is_symlink():
        report.fail("Installation prefix is a symbolic link")
        return report.finish()

    prefix = prefix.resolve()
    runtime = prefix / "kimng"

    if not runtime.exists() and not runtime.is_symlink():
        report.fail("No KIMng installation found")
        report.info("Install KIMng using install.sh")
        return report.finish()

    if not safe_directory(runtime):
        report.fail("Runtime directory is unsafe")
        return report.finish()

    marker = runtime / ".kimng-owned"

    try:
        owned = regular_file(marker) and marker.read_text(encoding="utf-8").strip() == "KIMng runtime"
    except (OSError, UnicodeError):
        owned = False
    if not owned:
        report.fail("Runtime ownership could not be verified")
        return report.finish()

    report.passed("Installation ownership verified")

    integrity_ok = verify_manifest(runtime, report)

    report.section("02  Dolphin integration")

    try:
        verify_menus(prefix, runtime, report)
    except (OSError, subprocess.SubprocessError):
        report.fail("Desktop menu diagnostics could not complete")

    if integrity_ok:
        report.section("03  Dependencies")

        try:
            verify_dependencies(runtime, report)
        except (OSError, subprocess.SubprocessError):
            report.fail("Dependency diagnostics could not complete")

        report.section("04  User configuration")

        try:
            verify_configuration(runtime, prefix, report)
        except (OSError, subprocess.SubprocessError):
            report.fail("Configuration diagnostics could not complete")
    else:
        report.info(
            "Runtime-dependent checks skipped because integrity "
            "verification failed."
        )

    return report.finish()


if __name__ == "__main__":
    raise SystemExit(main())
