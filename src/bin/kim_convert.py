#!/usr/bin/env python3
"""KIMng Python-first Convert workflow controller (DEV-G).

Owns CLI parsing, PDF selection filtering, mandatory Settings and Review
Changes coordination, explicit conversion admission, independent approval
verification, and in-process reviewed batch execution for both ordinary
still conversions and qualified specialized conversions.
"""
from __future__ import annotations

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()


import os
from pathlib import Path
import re
import sys

from kim_diagnostics import (
    require_action_dependencies,
    show_action_error,
)
from kim_selection import filter_image_selection
from kim_destination import initial_derivative_destination
from kim_image_encoding import (
    admit_conversion_plan,
    conversion_tiff_mode,
    conversion_png_depth,
    conversion_webp_settings,
    WEBP_DEFAULT_QUALITY,
    conversion_heif_settings, HEIF_KEYS,
    conversion_jxl_settings, JXL_DEFAULT_QUALITY, JXL_DEFAULT_EFFORT,
    run_reviewed_image_batch,
    verify_image_approval_against_request,
)
from kim_preview import (
    logical_absolute,
    qt_classes,
    split_name,
)
from kim_process import psd_selection_status

_FORMAT_RE = re.compile(r"^[a-z0-9]+$")


def parse_convert_args(argv: list[str]) -> dict:
    """Parse established Convert CLI flags and positional forms."""
    args = list(argv)
    fmt = ""
    custom = False
    preview = True
    jp2_mode = ""
    jp2_quality = "75"
    tiff_compression = "auto"
    tiff_predictor = "auto"
    dds_compression = "dxt"
    png_depth = "auto"
    webp_mode = "auto"
    webp_quality = ""
    jxl_mode = "auto"
    heif = {}
    jxl_quality = jxl_effort = ""
    jpeg_scan = ""
    jpeg_optimize = False
    explicit_jp2_mode = False
    explicit_jp2_quality = False
    explicit_jpeg_scan = False
    explicit_jpeg_optimize = False
    bmp5 = False
    strip_metadata = False
    output_dir = None
    raw_files: list[str] = []

    if args and args[0].startswith("--"):
        i = 0
        while i < len(args):
            tok = args[i]
            if tok == "--preview":
                preview = True
                i += 1
            elif tok == "--custom-format":
                custom = True
                i += 1
            elif tok == "--format":
                if i + 1 >= len(args):
                    raise ValueError("convert: --format needs a value")
                fmt = args[i + 1].strip().lower()
                i += 2
            elif tok == "--jp2-mode":
                if i + 1 >= len(args):
                    raise ValueError("convert: --jp2-mode needs a value")
                jp2_mode = args[i + 1].strip().lower()
                explicit_jp2_mode = True
                i += 2
            elif tok == "--jp2-quality":
                if i + 1 >= len(args):
                    raise ValueError("convert: --jp2-quality needs a value")
                jp2_quality = args[i + 1].strip()
                explicit_jp2_quality = True
                i += 2
            elif tok in ("--heif-quality", "--heif-speed", "--heif-depth"):
                if i + 1 >= len(args) or not args[i + 1].strip():
                    raise ValueError(f"convert: {tok} needs a value")
                heif[tok[2:].replace("-", "_")] = args[i + 1].strip()
                i += 2
            elif tok in ("--jxl-mode", "--jxl-quality", "--jxl-effort"):
                if i + 1 >= len(args):
                    raise ValueError(f"convert: {tok} needs a value")
                if tok == "--jxl-mode":
                    jxl_mode = args[i + 1].strip().lower()
                elif tok == "--jxl-quality":
                    jxl_quality = args[i + 1].strip()
                else:
                    jxl_effort = args[i + 1].strip()
                i += 2
            elif tok in ("--webp-mode", "--webp-quality"):
                if i + 1 >= len(args):
                    raise ValueError(f"convert: {tok} needs a value")
                if tok == "--webp-mode":
                    webp_mode = args[i + 1].strip().lower()
                else:
                    webp_quality = args[i + 1].strip()
                i += 2
            elif tok == "--png-depth":
                if i + 1 >= len(args):
                    raise ValueError("convert: --png-depth needs a value")
                png_depth = args[i + 1].strip().lower()
                i += 2
            elif tok == "--tiff-compression":
                if i + 1 >= len(args):
                    raise ValueError("convert: --tiff-compression needs a value")
                tiff_compression = args[i + 1].strip().lower()
                i += 2
            elif tok == "--tiff-predictor":
                if i + 1 >= len(args):
                    raise ValueError("convert: --tiff-predictor needs a value")
                tiff_predictor = args[i + 1].strip().lower()
                i += 2
            elif tok == "--dds-compression":
                if i + 1 >= len(args):
                    raise ValueError("convert: --dds-compression needs a value")
                dds_compression = args[i + 1].strip().lower()
                i += 2
            elif tok == "--jpeg-progressive":
                if jpeg_scan:
                    raise ValueError("convert: conflicting JPEG scan options")
                jpeg_scan = "Plane"
                explicit_jpeg_scan = True
                i += 1
            elif tok == "--jpeg-baseline":
                if jpeg_scan:
                    raise ValueError("convert: conflicting JPEG scan options")
                jpeg_scan = "None"
                explicit_jpeg_scan = True
                i += 1
            elif tok == "--jpeg-optimize":
                jpeg_optimize = True
                explicit_jpeg_optimize = True
                i += 1
            elif tok == "--bmp5":
                bmp5 = True
                i += 1
            elif tok == "--strip-metadata":
                strip_metadata = True
                i += 1
            elif tok == "--output-dir":
                if i + 1 >= len(args):
                    raise ValueError("convert: --output-dir needs a value")
                output_dir = args[i + 1]
                i += 2
            elif tok == "--":
                raw_files.extend(args[i + 1:])
                break
            else:
                raise ValueError(f"convert: unknown option {tok}")
    else:
        if len(args) < 2:
            raise ValueError("convert: missing target format or files")
        fmt = args[0].strip().lower()
        rest = args[1:]
        if rest and rest[0] == "--":
            rest = rest[1:]
        raw_files.extend(rest)

    if not raw_files:
        raise ValueError("convert: select at least one image")

    if custom and fmt:
        raise ValueError("convert: --custom-format conflicts with --format")

    if not custom:
        if not fmt or not _FORMAT_RE.fullmatch(fmt):
            raise ValueError(f"convert: invalid target format: {fmt or '(empty)'}")
        if fmt in ("psd", "psb"):
            raise ValueError(
                "Photoshop documents are read-only inputs; "
                "choose JPEG, PNG, TIFF or PDF output."
            )
        if bmp5 and fmt != "bmp":
            raise ValueError("convert: --bmp5 is valid only with BMP output.")
        if (jpeg_scan or jpeg_optimize) and fmt not in ("jpg", "jpeg", "jpe", "jfif"):
            raise ValueError(
                "JPEG scan and optimization options require JPEG output."
            )
        if jp2_mode not in ("", "lossless", "lossy"):
            raise ValueError("JPEG 2000 mode must be lossless or lossy.")
        if fmt in ("jp2", "j2k", "jpc"):
            if not jp2_mode:
                jp2_mode = "lossy"
            if fmt != "jp2" and jp2_mode != "lossy":
                raise ValueError(
                    "JPEG 2000 mode options apply only to JP2 output."
                )

    if not jp2_quality.isdigit() or not 1 <= int(jp2_quality) <= 100:
        raise ValueError("JPEG 2000 lossy quality must be between 1 and 100.")

    if heif:
        heif.setdefault("heif_quality", "85")
        heif.setdefault("heif_speed", "6" if fmt == "avif" else "medium")
        heif.setdefault("heif_depth", "10")
        conversion_heif_settings({"format": fmt, **heif})
    from kim_image_encoding import conversion_tiff_predictor
    conversion_tiff_predictor({
        "format": fmt,
        "tiff_compression": tiff_compression,
        "tiff_predictor": tiff_predictor,
    })
    from kim_image_encoding import conversion_dds_compression
    conversion_dds_compression({"format": fmt, "dds_compression": dds_compression})
    conversion_png_depth({"format": fmt, "png_depth": png_depth})

    if webp_mode == "lossy" and not webp_quality:
        webp_quality = str(WEBP_DEFAULT_QUALITY)
    webp_mode, webp_quality = conversion_webp_settings({
        "format": fmt, "webp_mode": webp_mode, "webp_quality": webp_quality,
    })

    if jxl_mode != "auto" and not jxl_effort:
        jxl_effort = str(JXL_DEFAULT_EFFORT)
    if jxl_mode == "lossy" and not jxl_quality:
        jxl_quality = str(JXL_DEFAULT_QUALITY)
    jxl_mode, jxl_quality, jxl_effort = conversion_jxl_settings({
        "format": fmt, "jxl_mode": jxl_mode, "jxl_quality": jxl_quality, "jxl_effort": jxl_effort,
    })

    return {
        "format": fmt,
        **heif,
        "jxl_mode": jxl_mode, "jxl_quality": jxl_quality, "jxl_effort": jxl_effort,
        "webp_mode": webp_mode,
        "webp_quality": webp_quality,
        "tiff_compression": tiff_compression,
        "tiff_predictor": tiff_predictor,
        "dds_compression": dds_compression,
        "png_depth": png_depth,
        "custom": custom,
        "preview": preview,
        "jp2_mode": jp2_mode,
        "jp2_quality": jp2_quality,
        "jpeg_scan": jpeg_scan,
        "jpeg_optimize": jpeg_optimize,
        "explicit_jp2_mode": explicit_jp2_mode,
        "explicit_jp2_quality": explicit_jp2_quality,
        "explicit_jpeg_scan": explicit_jpeg_scan,
        "explicit_jpeg_optimize": explicit_jpeg_optimize,
        "bmp5": bmp5,
        "strip_metadata": strip_metadata,
        "output_dir": output_dir,
        "files": raw_files,
    }


def _build_convert_config(fmt: str, req: dict, *, return_to_settings: bool = False) -> dict:
    from kim_settings_file import read_processing_preferences

    try:
        proc = read_processing_preferences()
    except (OSError, ValueError):
        proc = {
            "jpeg_scan": "auto",
            "jpeg_optimize": False,
            "jp2_mode": "lossy",
            "jp2_quality": 95,
            "background": "#FFFFFF",
        }

    scan_map = {"progressive": "Plane", "baseline": "None", "auto": ""}
    if req.get("explicit_jpeg_scan"):
        eff_scan = req["jpeg_scan"]
    else:
        eff_scan = scan_map.get(proc["jpeg_scan"], "")

    eff_optimize = (
        req["jpeg_optimize"]
        if req.get("explicit_jpeg_optimize")
        else bool(proc["jpeg_optimize"])
    )
    eff_jp2_mode = (
        req["jp2_mode"]
        if req.get("explicit_jp2_mode")
        else proc["jp2_mode"]
    )
    if fmt in ("j2k", "jpc") and eff_jp2_mode != "lossy":
        if req.get("explicit_jp2_mode"):
            raise ValueError(
                "JPEG 2000 mode options apply only to JP2 output."
            )
        eff_jp2_mode = "lossy"

    eff_jp2_quality = (
        req["jp2_quality"]
        if req.get("explicit_jp2_quality")
        else str(proc["jp2_quality"])
    )

    return {
        "format": fmt,
        **{key: req[key] for key in HEIF_KEYS if key in req},
        "tiff_compression": req.get("tiff_compression", "auto"),
        "tiff_predictor": req.get("tiff_predictor", "auto"),
        "dds_compression": req.get("dds_compression", "dxt"),
        "png_depth": req.get("png_depth", "auto"),
        "webp_mode": req.get("webp_mode", "auto"),
        "webp_quality": req.get("webp_quality", ""),
        "jxl_mode": req.get("jxl_mode", "auto"),
        "jxl_quality": req.get("jxl_quality", ""),
        "jxl_effort": req.get("jxl_effort", ""),
        "jp2_mode": eff_jp2_mode if fmt in ("jp2", "j2k", "jpc") else "",
        "jp2_quality": eff_jp2_quality if fmt in ("jp2", "j2k", "jpc") else "75",
        "jpeg_scan": eff_scan if fmt in ("jpeg", "jpg", "jpe", "jfif") else "",
        "jpeg_optimize": (
            "true" if eff_optimize else "false"
        ) if fmt in ("jpeg", "jpg", "jpe", "jfif") else "false",
        "bmp5": "true" if req["bmp5"] and fmt == "bmp" else "false",
        "strip_metadata": "true" if req["strip_metadata"] else "false",
        "background": proc["background"],
        "return_to_settings": "true" if return_to_settings else "false",
    }


def _destination_seeds(files: list[str], fmt: str, destination: str) -> list[str]:
    seeds = []
    for filename in files:
        path = Path(filename)
        stem, _ext = split_name(filename)
        seeds.append(str(Path(destination or path.parent) / f"{stem}.{fmt}"))
    return seeds


def run_convert_controller(argv: list[str]) -> int:
    """Authoritative Python-first Convert workflow controller."""
    try:
        req = parse_convert_args(argv)
    except ValueError as exc:
        show_action_error("KIMng - Convert", str(exc))
        return 1

    try:
        require_action_dependencies(("magick", "exiftool"))
    except RuntimeError as exc:
        show_action_error("KIMng - Convert", str(exc))
        return 1

    try:
        kept, pdf_count = filter_image_selection(req["files"])
    except (OSError, ValueError) as exc:
        show_action_error("KIMng - Convert", str(exc))
        return 1
    if not kept:
        show_action_error(
            "KIMng - Convert",
            "PDF documents are not supported as image inputs for Convert.",
        )
        return 0 if pdf_count else 1

    files = [logical_absolute(p) for p in kept]
    if any("\n" in path for path in files):
        show_action_error("KIMng - Convert", "Convert: ambiguous filename.")
        return 1

    try:
        destination = initial_derivative_destination(req["output_dir"])
    except (OSError, ValueError) as exc:
        show_action_error("KIMng - Convert", str(exc))
        return 1
    if destination:
        if "\n" in destination or "\r" in destination:
            show_action_error("KIMng - Convert", "Convert: ambiguous output directory.")
            return 1
        destination = os.path.abspath(destination)
        if not (Path(destination).is_dir() and os.access(destination, os.W_OK | os.X_OK)):
            show_action_error("KIMng - Convert", f"Output directory is unavailable: {destination}")
            return 1

    if not req["custom"] and req["strip_metadata"]:
        if (
            req["format"] != "pdf"
            or any(Path(path).suffix.lower() == ".svg" for path in files)
            or psd_selection_status(files, require_all=True) != 0
        ):
            show_action_error(
                "KIMng - Convert",
                "convert: --strip-metadata is available only for PSD to PDF; "
                "use the metadata menus for other exports.",
            )
            return 1

    from PySide6.QtWidgets import QApplication, QDialog
    from kim_action_dialog import run_convert_workflow

    _app = QApplication.instance() or QApplication(sys.argv[:1])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(_app, _kimng_gui_trace_started)
    _, _, PreviewDialog = qt_classes()

    approved_plan: dict | None = None
    authoritative_config: dict | None = None
    authoritative_destination = destination

    # Dolphin's named presets explicitly request --preview.
    # They prefill the ordinary configuration dialog, rather
    # than bypassing it and opening the Apply page directly.
    menu_preset = (
        "--preview" in argv
        and not req["custom"]
    )

    if req["custom"] or menu_preset:
        try:
            if menu_preset:
                outcome = run_convert_workflow(
                    destination,
                    files,
                    preset_request=req,
                )
            else:
                outcome = run_convert_workflow(
                    destination, files
                )
        except (OSError, ValueError) as exc:
            show_action_error("KIMng - Convert", str(exc))
            return 1
        if outcome["status"] == "cancelled":
            return 130
        if outcome["status"] != "approved":
            show_action_error(
                "KIMng - Convert",
                outcome.get("error") or "Convert review did not succeed.",
            )
            return 125
        approved_plan = outcome["plan"]
        authoritative_config = outcome["config"]
        authoritative_destination = outcome.get("destination", "")
    else:
        fmt = req["format"]
        authoritative_config = _build_convert_config(fmt, req, return_to_settings=False)
        spec = {
            "operation": "convert",
            "policy": "create",
            "files": files,
            "seeds": _destination_seeds(files, fmt, destination),
            "config": authoritative_config,
        }
        review = PreviewDialog(spec)
        rc = review.exec()
        if rc != QDialog.Accepted or review.plan is None:
            review.deleteLater()
            return 130
        approved_plan = review.plan
        if review.destination_controls is not None:
            authoritative_destination = (
                review.destination_controls.entry.text().strip()
            )
        review.deleteLater()

    assert approved_plan is not None
    assert authoritative_config is not None

    expected_request = {
        "operation": "convert",
        "policy": "create",
        "sources": files,
        "config": authoritative_config,
        "destination": authoritative_destination,
        "reviewed_targets": {
            logical_absolute(entry["source"]): entry["target"]
            for entry in approved_plan["entries"]
        },
    }

    try:
        return run_reviewed_image_batch(
            approved_plan,
            "convert",
            expected_request=expected_request,
        )
    except (OSError, ValueError) as exc:
        show_action_error(
            "KIMng - Convert",
            f"Invalid conversion approval: {exc}\n\nNo images were changed.",
        )
        return 1


def main(argv: list[str] | None = None) -> int:
    from kim_selection import expand_selection_arguments

    try:
        expanded = expand_selection_arguments(sys.argv[1:] if argv is None else argv)
    except (OSError, ValueError) as exc:
        show_action_error("KIMng - Convert", str(exc))
        return 1
    return run_convert_controller(expanded)


if __name__ == "__main__":
    raise SystemExit(main())
