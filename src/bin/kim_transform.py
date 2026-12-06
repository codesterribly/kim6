#!/usr/bin/env python3
"""KIMng Python-first Rotate, Auto-rotate EXIF, Flip and Flop controller (DEV-G).

Owns CLI parsing, PDF selection filtering, mandatory Review Changes in-process
without private transport files, independent approval verification, and
create-only reviewed execution via kim_image_encoding.execute_reviewed_image_batch.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys

from kim_selection import filter_image_selection
from kim_image_encoding import (
    run_reviewed_image_batch,
    verify_image_approval_against_request,
)
from kim_preview import (
    derivative_filename_seed,
    logical_absolute,
)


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
    missing = [t for t in ("magick", "identify", "exiftool") if shutil.which(t) is None]
    if missing:
        return "Required tools are unavailable: " + ", ".join(missing)
    return None


def load_transform_affixes():
    """Capture validated transformation naming preferences."""
    from kim_settings_file import read_affix_preferences

    values = read_affix_preferences({
        "KIM_AFFIX_ROTATED": "rotated",
        "KIM_AFFIX_AUTO_ROTATED": "auto_rotated",
        "KIM_AFFIX_FLIPPED_VERTICAL": "flipped_vertical",
        "KIM_AFFIX_FLIPPED_HORIZONTAL": "flopped_horizontal",
    })

    return {
        "position": values["KIM_NAME_AFFIX_POSITION"],
        "rotate": values["KIM_AFFIX_ROTATED"],
        "EXIF": values["KIM_AFFIX_AUTO_ROTATED"],
        "flip": values["KIM_AFFIX_FLIPPED_VERTICAL"],
        "flop": values["KIM_AFFIX_FLIPPED_HORIZONTAL"],
    }


def transform_filename_seed(source, action, naming):
    """Build a filename from the captured transformation naming snapshot."""
    return derivative_filename_seed(
        source,
        naming[action],
        naming["position"],
    )


def parse_transform_args(argv: list[str]) -> dict:
    """Parse rotate, rotatewithexif, and flipflop CLI arguments."""
    args = list(argv)
    if not args:
        raise ValueError("transform: missing command (rotate or flipflop)")

    cmd = args[0]
    rest = args[1:]

    if cmd == "rotatewithexif":
        if rest and rest[0] == "--":
            rest = rest[1:]
        if not rest:
            raise ValueError("rotatewithexif: missing files")
        return {"mode": "rotate", "preset": "EXIF", "files": rest}

    if cmd == "flipflop":
        if len(rest) < 2:
            raise ValueError("flipflop: missing mode or files")
        op = rest[0].lstrip("-").lower()
        if op not in ("flip", "flop"):
            raise ValueError("flipflop: expected flip or flop")
        files = rest[1:]
        if files and files[0] == "--":
            files = files[1:]
        if not files:
            raise ValueError("flipflop: missing files")
        return {"mode": "flipflop", "operation": op, "files": files}

    if cmd == "rotate":
        angle = ""
        custom = False
        exif = False
        files: list[str] = []
        if rest and rest[0].startswith("--"):
            i = 0
            while i < len(rest):
                tok = rest[i]
                if tok == "--angle":
                    if i + 1 >= len(rest):
                        raise ValueError("rotate: --angle needs a value")
                    angle = rest[i + 1]
                    i += 2
                elif tok == "--exif":
                    exif = True
                    i += 1
                elif tok == "--preview":
                    i += 1
                elif tok == "--custom":
                    custom = True
                    i += 1
                elif tok == "--":
                    files.extend(rest[i + 1:])
                    break
                else:
                    raise ValueError(f"rotate: unknown option {tok}")
            if custom:
                if angle or exif:
                    raise ValueError("rotate: --custom conflicts with other rotation flags")
                angle = "custom"
            elif exif:
                if angle:
                    raise ValueError("rotate: --exif conflicts with --angle")
                angle = "EXIF"
        else:
            if len(rest) < 2:
                raise ValueError("rotate: missing angle or images")
            angle = rest[0]
            files = rest[1:]
            if files and files[0] == "--":
                files = files[1:]

        if not angle or not files:
            raise ValueError("rotate: missing angle or images")
        if angle not in ("90", "270", "180", "EXIF", "custom"):
            raise ValueError(f"rotate: invalid rotation preset: {angle}")
        return {"mode": "rotate", "preset": angle, "files": files}

    raise ValueError(f"transform: unknown command {cmd}")


def run_transform_controller(argv: list[str]) -> int:
    """Authoritative Python-first Rotate, Flip, and Flop controller."""
    try:
        req = parse_transform_args(argv)
    except ValueError as exc:
        _show_error("KIMng - Transform", str(exc))
        return 1

    tool_err = _require_tools()
    if tool_err:
        _show_error("KIMng - Transform", tool_err)
        return 1

    try:
        kept, pdf_count = filter_image_selection(req["files"])
    except (OSError, ValueError) as exc:
        _show_error("KIMng - Transform", str(exc))
        return 1
    if not kept:
        _show_error(
            "KIMng - Transform",
            "PDF documents are not supported as image inputs for Rotate, Flip, or Flop.",
        )
        return 0 if pdf_count else 1

    files = [logical_absolute(p) for p in kept]

    from kim_destination import initial_derivative_destination

    try:
        destination = initial_derivative_destination()
        naming = load_transform_affixes()
    except (OSError, ValueError) as exc:
        _show_error("KIMng - Transform", str(exc))
        return 1

    from PySide6.QtWidgets import QApplication
    from kim_action_dialog import flip_output_review, run_rotate_batch_workflow

    _app = QApplication.instance() or QApplication(sys.argv[:1])

    if req["mode"] == "rotate":
        try:
            outcome = run_rotate_batch_workflow(
                req["preset"], files, destination=destination,
                naming=naming,
            )
        except (OSError, ValueError) as exc:
            _show_error("KIMng - Rotate", str(exc))
            return 1
        if outcome["status"] != "approved":
            return 130
        approved_plan = outcome["plan"]
        operation = "rotate-batch"
    else:
        pairs = [
            (source, str(Path(source).parent / transform_filename_seed(source, req["operation"], naming)))
            for source in files
        ]
        try:
            outcome = flip_output_review(
                pairs, req["operation"], destination=destination,
                naming=naming,
            )
        except (OSError, ValueError) as exc:
            _show_error("KIMng - Flip and Flop", str(exc))
            return 1
        if outcome["status"] != "approved":
            return 130
        approved_plan = outcome["plan"]
        operation = "transform"

    expected_request = outcome["request"]

    if (
        expected_request.get("operation") != operation
        or expected_request.get("policy") != "create"
        or expected_request.get("sources") != files
    ):
        _show_error(
            "KIMng - Transform",
            "Transformation request changed during review. No images were changed.",
        )
        return 1

    try:
        verify_image_approval_against_request(approved_plan, expected_request)
    except (OSError, ValueError) as exc:
        _show_error(
            "KIMng - Transform",
            f"Invalid transformation approval: {exc}\n\nNo images were changed.",
        )
        return 1

    return run_reviewed_image_batch(
        approved_plan,
        operation,
        expected_request=expected_request,
    )


def main(argv: list[str] | None = None) -> int:
    return run_transform_controller(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
