#!/usr/bin/env python3
"""KIMng Python-first Resize workflow controller (DEV-G).

Owns CLI parsing, PDF selection filtering, Settings and mandatory Review
Changes coordination in-process without private transport files, independent
approval verification, and create-only reviewed batch execution via the
shared kim_image_encoding.execute_reviewed_image_batch engine.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

from kim_selection import filter_image_selection
from kim_destination import initial_derivative_destination
from kim_image_encoding import (
    run_reviewed_image_batch,
    verify_image_approval_against_request,
)
from kim_preview import (
    build_resize_records,
    logical_absolute,
)
from kim_process import (
    has_apng_control_chunk,
    open_inspection_fd,
)

_SIZE_RE = re.compile(r"^([1-9][0-9]*)x([1-9][0-9]*)$")
_PERCENT_RE = re.compile(r"^([0-9]{1,4})$")
_RESUME_PERCENT_RE = re.compile(r"^([0-9]{1,4})%$")
_RESUME_DIM_RE = re.compile(r"^([1-9][0-9]*)x([1-9][0-9]*)([!>]?)$")
_VALID_FILTERS = ("auto", "Lanczos", "Cubic", "Point")


def _has_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _show_error(title: str, message: str) -> None:
    if not _has_display():
        print(f"{title}: {message}", file=sys.stderr)
        return
    from PySide6.QtWidgets import QApplication, QMessageBox

    _app = QApplication.instance() or QApplication(sys.argv[:1])
    QMessageBox.critical(None, title, message)


def _require_tools() -> str | None:
    missing = [t for t in ("magick",) if shutil.which(t) is None]
    if missing:
        return "Required tools are unavailable: " + ", ".join(missing)
    return None


def load_resize_affix() -> tuple[str, str]:
    from kim_settings_file import read_affix_preferences

    values = read_affix_preferences({
        "KIM_AFFIX_RESIZED": "resized",
    })

    return (
        values["KIM_AFFIX_RESIZED"],
        values["KIM_NAME_AFFIX_POSITION"],
    )


def parse_resize_args(argv: list[str]) -> dict:
    """Parse established Resize CLI flags and positional forms."""
    args = list(argv)
    scale = ""
    percent = ""
    custom = False
    custom_percent = False
    output_dir = None
    raw_files: list[str] = []
    used_flags = False

    if args and args[0].startswith("--"):
        used_flags = True
        i = 0
        while i < len(args):
            tok = args[i]
            if tok == "--custom":
                custom = True
                i += 1
            elif tok == "--custom-percent":
                custom_percent = True
                i += 1
            elif tok == "--size":
                if i + 1 >= len(args):
                    raise ValueError("resize: --size needs a value")
                scale = args[i + 1].strip()
                i += 2
            elif tok == "--percent":
                if i + 1 >= len(args):
                    raise ValueError("resize: --percent needs a value")
                percent = args[i + 1].strip()
                i += 2
            elif tok == "--output-dir":
                if i + 1 >= len(args):
                    raise ValueError("resize: --output-dir needs a value")
                output_dir = args[i + 1]
                i += 2
            elif tok == "--":
                raw_files.extend(args[i + 1:])
                break
            else:
                raise ValueError(f"resize: unknown option {tok}")

        chosen = sum(bool(x) for x in (custom, custom_percent, scale, percent))
        if chosen != 1:
            raise ValueError("resize: choose exactly one size option")
        if percent:
            if not _PERCENT_RE.fullmatch(percent) or not 1 <= int(percent) <= 1000:
                raise ValueError("Resize percentage must be an integer from 1 to 1000.")
        if scale:
            if not _SIZE_RE.fullmatch(scale):
                raise ValueError("Resize preset must be WIDTHxHEIGHT")
    else:
        if len(args) < 3:
            raise ValueError("resize: missing scale, output directory, or files")
        scale = args[0].strip()
        output_dir = args[1]
        raw_files.extend(args[2:])

    if not raw_files:
        raise ValueError("resize: select at least one image")

    return {
        "scale": scale,
        "percent": percent,
        "custom": custom,
        "custom_percent": custom_percent,
        "output_dir": output_dir,
        "files": raw_files,
        "used_flags": used_flags,
    }


def _open_resize_settings(
    files: list[str],
    *,
    preset_size: str = "",
    preset_percent: str = "",
    resume_geometry: str = "",
    resume_filter: str = "",
    cache_dir: str | None = None,
) -> tuple[str, str] | None:
    """Open ActionDialog('resize') with optional preset or resumed geometry."""
    from PySide6.QtWidgets import QDialog
    from kim_action_dialog import ActionDialog

    dialog = ActionDialog("resize", files, cache_dir=cache_dir)
    if preset_size:
        m = _SIZE_RE.fullmatch(preset_size)
        if not m:
            raise ValueError("Resize preset must be WIDTHxHEIGHT")
        width, height = int(m.group(1)), int(m.group(2))
        if not (1 <= width <= 100000 and 1 <= height <= 100000):
            raise ValueError("Resize preset dimensions are out of range")
        dialog.fields["width"].setValue(width)
        dialog.fields["height"].setValue(height)
        if width == height:
            idx = dialog.fields["preset"].findData(str(width))
            if idx >= 0:
                dialog.fields["preset"].setCurrentIndex(idx)
        dialog.refresh()
    elif preset_percent:
        val = int(preset_percent)
        if not 1 <= val <= 1000:
            raise ValueError("Percentage must be between 1 and 1000")
        dialog.fields["method"].setCurrentIndex(dialog.fields["method"].findData("percent"))
        dialog.fields["percent"].setValue(val)
        dialog.refresh()
    elif resume_geometry:
        pm = _RESUME_PERCENT_RE.fullmatch(resume_geometry)
        dm = _RESUME_DIM_RE.fullmatch(resume_geometry)
        if pm:
            val = int(pm.group(1))
            if not 1 <= val <= 1000:
                raise ValueError("Invalid saved Resize percentage")
            dialog.fields["method"].setCurrentIndex(dialog.fields["method"].findData("percent"))
            dialog.fields["percent"].setValue(val)
        elif dm:
            width, height, suffix = int(dm.group(1)), int(dm.group(2)), dm.group(3)
            if not (1 <= width <= 100000 and 1 <= height <= 100000):
                raise ValueError("Invalid saved Resize dimensions")
            method = "exact" if suffix == "!" else "fit"
            dialog.fields["method"].setCurrentIndex(dialog.fields["method"].findData(method))
            dialog.fields["width"].setValue(width)
            dialog.fields["height"].setValue(height)
            if method == "fit":
                dialog.fields["upscale"].setChecked(suffix != ">")
        else:
            raise ValueError("Unsupported saved Resize geometry")
        if resume_filter:
            idx = dialog.fields["resize_filter"].findData(resume_filter)
            if idx < 0:
                raise ValueError("Invalid saved Resize resampling algorithm")
            dialog.fields["resize_filter"].setCurrentIndex(idx)
        dialog.refresh()

    if dialog.exec() != QDialog.Accepted:
        return None
    if len(dialog.values) != 2 or not dialog.values[0]:
        raise ValueError("Resize options are incomplete.")
    geometry, resize_filter = str(dialog.values[0]), str(dialog.values[1])
    if resize_filter not in _VALID_FILTERS:
        raise ValueError("Unsupported Resize resampling algorithm.")
    return geometry, resize_filter


def _inspect_apng_records(files: list[str]) -> list[tuple[str, str, str, str]]:
    """Build initial 4-field review records using protected APNG inspection.

    Note: has_apng_control_chunk(fd) takes ownership of and closes fd.
    """
    records: list[tuple[str, str, str, str]] = []
    for source in files:
        status = "Ready"
        note = "Will create a resized copy."
        try:
            fd = open_inspection_fd(Path(source))
            if has_apng_control_chunk(fd):
                status = "Blocked"
                note = "Animated PNG cannot be resized safely."
        except (OSError, ValueError):
            status = "Blocked"
            note = "Cannot safely inspect the source."
        records.append((source, "", status, note))
    return records


def run_resize_controller(argv: list[str]) -> int:
    """Authoritative Python-first Resize workflow controller."""
    try:
        req = parse_resize_args(argv)
    except ValueError as exc:
        _show_error("KIMng - Resize", str(exc))
        return 1

    tool_err = _require_tools()
    if tool_err:
        _show_error("KIMng - Resize", tool_err)
        return 1

    try:
        affix, position = load_resize_affix()
    except (OSError, ValueError) as exc:
        _show_error("KIMng - Resize", f"Cannot read KIMng Settings.\n{exc}")
        return 1

    try:
        kept, pdf_count = filter_image_selection(req["files"])
    except (OSError, ValueError) as exc:
        _show_error("KIMng - Resize", str(exc))
        return 1
    if not kept:
        _show_error(
            "KIMng - Resize",
            "PDF documents are not supported as image inputs for Resize.",
        )
        return 0 if pdf_count else 1

    files = [logical_absolute(p) for p in kept]
    try:
        destination = initial_derivative_destination(req["output_dir"])
    except (OSError, ValueError) as exc:
        _show_error("KIMng - Resize", str(exc))
        return 1
    if destination:
        destination = os.path.abspath(destination)
        if not (Path(destination).is_dir() and os.access(destination, os.W_OK | os.X_OK)):
            _show_error("KIMng - Resize", f"Output directory is unavailable: {destination}")
            return 1

    from PySide6.QtWidgets import QApplication
    from kim_action_dialog import resize_output_review

    _app = QApplication.instance() or QApplication(sys.argv[:1])

    from kim_settings_file import read_processing_preferences

    try:
        default_filter = read_processing_preferences()["resize_filter"]
    except (OSError, ValueError):
        default_filter = "auto"

    geometry = req["scale"]
    resize_filter = default_filter
    auto_orient = bool(req["percent"])

    approved_plan: dict | None = None

    # Local frame/geometry inspection cache shared across Settings, Review,
    # and any Back-to-Settings hops.
    with tempfile.TemporaryDirectory(prefix="kim-resize-cache.") as cache_dir:
        os.chmod(cache_dir, 0o700)

        if req["used_flags"]:
            try:
                if req["custom"]:
                    chosen = _open_resize_settings(files, cache_dir=cache_dir)
                elif req["custom_percent"]:
                    chosen = _open_resize_settings(
                        files, preset_percent="50", cache_dir=cache_dir
                    )
                elif req["percent"]:
                    chosen = _open_resize_settings(
                        files, preset_percent=req["percent"], cache_dir=cache_dir
                    )
                else:
                    chosen = _open_resize_settings(
                        files, preset_size=req["scale"], cache_dir=cache_dir
                    )
            except ValueError as exc:
                _show_error("KIMng - Resize", str(exc))
                return 1
            if chosen is None:
                return 130
            geometry, resize_filter = chosen

        while True:
            try:
                records, seeds = build_resize_records(
                    _inspect_apng_records(files),
                    destination,
                    affix,
                    position,
                )
            except (OSError, ValueError) as exc:
                _show_error("KIMng - Resize", f"Cannot prepare Resize review:\n{exc}")
                return 1

            outcome = resize_output_review(
                records,
                seeds,
                cache_dir,
                destination,
                geometry,
                resize_filter,
                auto_orient,
            )
            destination = outcome.get("destination", destination)

            if outcome["status"] == "approved":
                approved_plan = outcome.get("plan")
                if not approved_plan:
                    _show_error("KIMng - Resize", "Resize review did not return an approved plan.")
                    return 1
                break

            if outcome["status"] in ("back", "cancelled"):
                try:
                    chosen = _open_resize_settings(
                        files,
                        resume_geometry=geometry,
                        resume_filter=resize_filter,
                        cache_dir=cache_dir,
                    )
                except ValueError as exc:
                    _show_error("KIMng - Resize", str(exc))
                    return 1
                if chosen is None:
                    return 130
                geometry, resize_filter = chosen
                continue

            return 130

    if destination:
        if not (Path(destination).is_dir() and os.access(destination, os.W_OK | os.X_OK)):
            _show_error("KIMng - Resize", "Resize destination changed after approval.")
            return 1

    assert approved_plan is not None
    expected_request = {
        "operation": "resize",
        "policy": "create",
        "sources": files,
        "config": {
            "geometry": geometry,
            "resize_filter": resize_filter,
            "auto_orient": bool(auto_orient),
        },
        "destination": destination,
    }
    try:
        verify_image_approval_against_request(approved_plan, expected_request)
    except (OSError, ValueError) as exc:
        _show_error(
            "KIMng - Resize",
            f"Invalid Resize approval: {exc}\n\nNo images were changed.",
        )
        return 1

    return run_reviewed_image_batch(
        approved_plan,
        "resize",
        expected_request=expected_request,
    )


def main(argv: list[str] | None = None) -> int:
    return run_resize_controller(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
