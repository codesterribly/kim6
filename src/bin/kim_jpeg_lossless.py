#!/usr/bin/env python3
"""Lossless JPEG rotation and flipping via libjpeg-turbo jpegtran.

Determines exact MCU-alignment eligibility during planning (using O_NOATIME
protected reads and actual JPEG bitstream headers, never filename extensions),
composes all eight EXIF orientations with the five orthogonal transformations,
and executes coefficient-domain transforms with jpegtran -perfect (never -trim).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile

from kim_preview import identity, inspection_path
from kim_process import checkpoint, run_process


SUPPORTED_OPS = {
    "rotate_90": ("90° clockwise rotation", ("-rotate", "90")),
    "rotate_270": ("90° counterclockwise rotation", ("-rotate", "270")),
    "rotate_180": ("180° rotation", ("-rotate", "180")),
    "flip_h": ("horizontal flop", ("-flip", "horizontal")),
    "flip_v": ("vertical flip", ("-flip", "vertical")),
    "auto_orient": ("EXIF orientation correction", ()),
}

# Canonical D4 transform codes mapped to jpegtran flags.
D4_JPEGTRAN_ARGS = {
    "identity": (),
    "flip_h": ("-flip", "horizontal"),
    "rotate_180": ("-rotate", "180"),
    "flip_v": ("-flip", "vertical"),
    "transpose": ("-transpose",),
    "rotate_90": ("-rotate", "90"),
    "transverse": ("-transverse",),
    "rotate_270": ("-rotate", "270"),
}

# EXIF orientation value (1..8) -> display transform applied to raw stored pixels.
EXIF_TO_D4 = {
    1: "identity",
    2: "flip_h",
    3: "rotate_180",
    4: "flip_v",
    5: "transpose",
    6: "rotate_90",
    7: "transverse",
    8: "rotate_270",
}

SWAPS_DIMENSIONS = frozenset({"rotate_90", "rotate_270", "transpose", "transverse"})


def _apply_grid_op(grid: list[list[int]], op: str) -> list[list[int]]:
    """Apply a D4 transform to a 2D pixel grid (rows x cols)."""
    h, w = len(grid), len(grid[0])
    if op == "identity":
        return [row[:] for row in grid]
    if op == "flip_h":
        return [row[::-1] for row in grid]
    if op == "flip_v":
        return [row[:] for row in grid[::-1]]
    if op == "rotate_180":
        return [row[::-1] for row in grid[::-1]]
    if op == "rotate_90":
        return [[grid[h - 1 - r][c] for r in range(h)] for c in range(w)]
    if op == "rotate_270":
        return [[grid[r][w - 1 - c] for r in range(h)] for c in range(w)]
    if op == "transpose":
        return [[grid[r][c] for r in range(h)] for c in range(w)]
    if op == "transverse":
        return [[grid[h - 1 - r][w - 1 - c] for r in range(h)] for c in range(w)]
    raise ValueError(f"Unsupported D4 transform: {op}")


def _build_d4_composition() -> dict[tuple[str, str], str]:
    base = [[0, 1, 2], [3, 4, 5]]
    by_result = {
        tuple(tuple(row) for row in _apply_grid_op(base, name)): name
        for name in D4_JPEGTRAN_ARGS
    }
    table: dict[tuple[str, str], str] = {}
    for first in D4_JPEGTRAN_ARGS:
        mid = _apply_grid_op(base, first)
        for second in D4_JPEGTRAN_ARGS:
            final = tuple(tuple(row) for row in _apply_grid_op(mid, second))
            table[(second, first)] = by_result[final]
    return table


_D4_COMPOSE = _build_d4_composition()


def compose_transform(user_op: str, exif_orientation: int) -> str:
    """Return the single D4 transform C = user_op(D(exif_orientation)(raw))."""
    if user_op not in SUPPORTED_OPS:
        raise ValueError(f"Unsupported transform: {user_op}")
    display_op = EXIF_TO_D4.get(exif_orientation, "identity")
    if user_op == "auto_orient":
        return display_op
    return _D4_COMPOSE[(user_op, display_op)]


def normalize_operation(operation: str, angle: str = "") -> str | None:
    """Map KIMng CLI transform arguments to a canonical orthogonal op or None."""
    op = operation.lstrip("-")
    if op == "flop":
        return "flip_h"
    if op == "flip":
        return "flip_v"
    if op == "auto-orient":
        return "auto_orient"
    if op == "rotate":
        val = (angle or "").strip()
        if val == "EXIF":
            return "auto_orient"
        if val in ("90", "+90", "-270"):
            return "rotate_90"
        if val in ("270", "+270", "-90"):
            return "rotate_270"
        if val in ("180", "+180", "-180"):
            return "rotate_180"
        return None
    return None


@dataclass(frozen=True)
class JpegHeaderInfo:
    width: int
    height: int
    mcu_width: int
    mcu_height: int
    sampling: str
    progressive: bool
    arithmetic: bool


@dataclass(frozen=True)
class LosslessPlan:
    source: str
    operation: str
    eligible: bool
    method: str  # "lossless", "reencode", "preserved", or "blocked"
    reason: str
    summary: str
    is_jpeg: bool = False
    jpegtran_op: str = ""
    exif_orientation: int = 1
    raw_width: int = 0
    raw_height: int = 0
    target_width: int = 0
    target_height: int = 0
    mcu_width: int = 0
    mcu_height: int = 0
    sampling: str = ""
    preservation: dict | None = None
    preservation_class: str = "Ready"
    warnings: tuple[str, ...] = ()
    blocked_reason: str = ""


def _parse_jpeg_header_bytes(data: bytes) -> JpegHeaderInfo | None:
    """Parse SOF dimensions and chroma sampling from raw JPEG header bytes."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    offset = 2
    size = len(data)
    while offset + 2 <= size:
        while offset < size and data[offset] == 0xFF:
            offset += 1
        if offset >= size:
            break
        marker = data[offset]
        offset += 1
        if marker in (0x00, 0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
            continue
        if marker in (0xD9, 0xDA):
            break
        if offset + 2 > size:
            break
        seg_len = int.from_bytes(data[offset:offset + 2], "big")
        if seg_len < 2 or offset + seg_len > size:
            break
        payload = data[offset + 2:offset + seg_len]
        # SOF markers: baseline(C0), ext-seq(C1), progressive(C2), arithmetic(C9,CA)
        if marker in (0xC0, 0xC1, 0xC2, 0xC9, 0xCA):
            if len(payload) < 6:
                return None
            height = int.from_bytes(payload[1:3], "big")
            width = int.from_bytes(payload[3:5], "big")
            ncomp = payload[5]
            if width <= 0 or height <= 0 or ncomp <= 0 or len(payload) < 6 + 3 * ncomp:
                return None
            h_samps = []
            v_samps = []
            for idx in range(ncomp):
                hv = payload[6 + 3 * idx + 1]
                h_samps.append((hv >> 4) & 0x0F)
                v_samps.append(hv & 0x0F)
            max_h = max(h_samps)
            max_v = max(v_samps)
            if max_h <= 0 or max_v <= 0:
                return None
            if ncomp == 1:
                sampling = "Grayscale (8x8 MCU)"
            elif (max_h, max_v) == (1, 1):
                sampling = "4:4:4"
            elif (max_h, max_v) == (2, 1):
                sampling = "4:2:2"
            elif (max_h, max_v) == (1, 2):
                sampling = "4:4:0"
            elif (max_h, max_v) == (2, 2):
                sampling = "4:2:0"
            else:
                sampling = f"{max_h}x{max_v}"
            return JpegHeaderInfo(
                width=width,
                height=height,
                mcu_width=8 * max_h,
                mcu_height=8 * max_v,
                sampling=sampling,
                progressive=marker in (0xC2, 0xCA),
                arithmetic=marker in (0xC9, 0xCA),
            )
        offset += seg_len
    return None


def inspect_jpeg_header(path: str | Path) -> JpegHeaderInfo | None:
    """Read JPEG SOF header via O_NOATIME without changing source atime."""
    with inspection_path(str(path)) as (_, fd):
        # Scan up to 4 MiB of header/APP segments (sufficient for large ICC/XMP).
        chunks = []
        total = 0
        limit = 4 * 1024 * 1024
        while total < limit:
            chunk = os.read(fd, min(65536, limit - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if len(chunks) == 1 and not chunk.startswith(b"\xff\xd8"):
                return None
            parsed = _parse_jpeg_header_bytes(b"".join(chunks))
            if parsed is not None:
                return parsed
    return _parse_jpeg_header_bytes(b"".join(chunks))


def _exif_ifd0_has_chained_ifd(exif_payload: bytes) -> bool:
    """Return True if a validated Exif\\x00\\x00 IFD0 chains to IFD1 or a SubIFD."""
    tiff = exif_payload[6:]
    endian = "<" if tiff[:2] == b"II" else ">"
    offset = struct.unpack_from(endian + "I", tiff, 4)[0]
    count = struct.unpack_from(endian + "H", tiff, offset)[0]
    next_ifd = struct.unpack_from(endian + "I", tiff, offset + 2 + count * 12)[0]
    if next_ifd != 0:
        return True
    for index in range(count):
        tag = struct.unpack_from(endian + "H", tiff, offset + 2 + index * 12)[0]
        if tag == 330:  # SubIFDs
            return True
    return False


def _jpeg_orientation_from_bytes(data: bytes) -> tuple[int, bool] | None:
    """Derive EXIF orientation using existing JPEG/EXIF parsers, or None if uncertain.

    Uncertain, duplicate, malformed, IFD1-only, or trailing-without-primary-EXIF
    containers return None so callers retain qualified ExifTool inspection.
    """
    if not data.startswith(b"\xff\xd8"):
        return None
    from kim_jpeg_gainmap import EXIF, GainMapError, scan
    from kim_jpeg_webp_metadata import UnsafeImage, orientation_from_exif

    try:
        end, segments = scan(data)
    except GainMapError:
        return None

    exif_segs = []
    for seg in segments:
        if seg.marker != 0xE1:
            continue
        seg_data = data[seg.payload:seg.end]
        if seg_data.startswith(EXIF):
            exif_segs.append(seg_data)
        elif seg_data[:4].lower() == b"exif":
            return None

    if len(exif_segs) > 1:
        return None

    has_trailer = end < len(data)
    if not exif_segs:
        return None if has_trailer else (1, False)

    exif_payload = exif_segs[0]
    try:
        orient = orientation_from_exif(exif_payload)
    except UnsafeImage:
        return None

    if orient is not None:
        return orient, True

    if has_trailer or _exif_ifd0_has_chained_ifd(exif_payload):
        return None
    return 1, False


def _read_bounded_fd_bytes(fd: int, limit: int) -> bytes | None:
    """Read a regular descriptor up to limit while verifying stat invariance."""
    before = os.fstat(fd)
    if before.st_size > limit:
        return None
    if os.pread(fd, 2, 0) != b"\xff\xd8":
        return None
    chunks = []
    total = 0
    while True:
        chunk = os.read(fd, 1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            return None
        chunks.append(chunk)
    after = os.fstat(fd)
    if (
        (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        != (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        or total != before.st_size
    ):
        return None
    return b"".join(chunks)


def read_exif_orientation(
    path: str | Path, *, data: bytes | None = None
) -> tuple[int, bool]:
    """Read numeric EXIF Orientation (1..8) via O_NOATIME; return (value, present)."""
    if data is not None:
        observed = _jpeg_orientation_from_bytes(data)
        if observed is not None:
            return observed

    from kim_jpeg_gainmap import LIMIT

    with inspection_path(str(path)) as (_, fd):
        if data is None:
            blob = _read_bounded_fd_bytes(fd, LIMIT)
            if blob is not None:
                observed = _jpeg_orientation_from_bytes(blob)
                if observed is not None:
                    return observed
            os.lseek(fd, 0, os.SEEK_SET)
        tool = shutil.which("exiftool")
        if not tool:
            return 1, False
        completed = run_process(
            [tool, "-s3", "-n", "-EXIF:Orientation", "--", "-"],
            stdin=fd, timeout=30,
        )
    if completed.returncode != 0:
        return 1, False
    raw = completed.stdout.decode("utf-8", errors="replace").strip()
    if not raw:
        return 1, False
    try:
        val = int(raw.splitlines()[0].strip())
        if 1 <= val <= 8:
            return val, True
    except ValueError:
        pass
    return 1, False


def is_perfect_mcu_alignment(d4_op: str, width: int, height: int, mcu_w: int, mcu_h: int) -> tuple[bool, str]:
    """Exact libjpeg-turbo jtransform_perfect_transform alignment rules."""
    if d4_op in ("identity", "transpose"):
        return True, ""
    if d4_op == "flip_h":
        if width % mcu_w == 0:
            return True, ""
        return False, f"width {width} px is not a multiple of the {mcu_w} px MCU width"
    if d4_op == "flip_v":
        if height % mcu_h == 0:
            return True, ""
        return False, f"height {height} px is not a multiple of the {mcu_h} px MCU height"
    if d4_op == "rotate_90":
        if height % mcu_h == 0:
            return True, ""
        return False, f"height {height} px is not a multiple of the {mcu_h} px MCU height"
    if d4_op == "rotate_270":
        if width % mcu_w == 0:
            return True, ""
        return False, f"width {width} px is not a multiple of the {mcu_w} px MCU width"
    if d4_op in ("rotate_180", "transverse"):
        bad = []
        if width % mcu_w != 0:
            bad.append(f"width {width} px is not a multiple of {mcu_w} px")
        if height % mcu_h != 0:
            bad.append(f"height {height} px is not a multiple of {mcu_h} px")
        if not bad:
            return True, ""
        return False, " and ".join(bad)
    return False, f"unsupported lossless transform {d4_op}"


_D4_MAGICK_THUMB_ARGS = {
    "identity": (),
    "rotate_90": ("-rotate", "90"),
    "rotate_180": ("-rotate", "180"),
    "rotate_270": ("-rotate", "270"),
    "flip_h": ("-flop",),
    "flip_v": ("-flip",),
    "transpose": ("-transpose",),
    "transverse": ("-transverse",),
}






def _preservation_summary(pres: dict) -> str:
    rep = pres.get("representation") or "HDR / Motion Photo"
    pm = pres.get("primary_method", "lossless")
    gm = pres.get("gain_method")
    if pm == "lossless" and (gm in (None, "lossless")):
        return f"{rep} (Lossless)"
    if pm == "lossless" and gm == "reencode":
        return f"{rep} (Primary lossless; gain map re-encoded)"
    return f"{rep} (Full-frame re-encoding)"


def plan_lossless_transform(path: str | Path, operation: str, angle: str = "", *,
                            jpegtran_path: str | None = None,
                            inspect_preservation: bool = True) -> LosslessPlan:
    """Determine lossless and auxiliary-preservation eligibility during Review Changes."""
    from kim_selection import require_raster_action_source
    require_raster_action_source(path)
    source = str(path)
    canonical = normalize_operation(operation, angle)
    if canonical is None:
        try:
            header = inspect_jpeg_header(source)
        except Exception:
            header = None
        if header is not None and inspect_preservation:
            try:
                from kim_samsung_sef import (
                    inspect_descriptive_sef_candidate,
                )

                from kim_jpeg_gainmap import (
                    protected_read,
                    scan,
                    jpeg_primary_has_auxiliary_content,
                )

                data = protected_read(source)

                descriptive = inspect_descriptive_sef_candidate(
                    source, data=data
                )

                if descriptive is not None:
                    import math
                    import re

                    from kim_jpeg_gainmap import (
                        digest,
                        GAIN_REENCODE_QUALITY,
                    )

                    value = str(angle).strip()

                    if (
                        operation.lstrip("-") != "rotate"
                        or not re.fullmatch(
                            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)",
                            value,
                        )
                        or not math.isfinite(float(value))
                        or abs(float(value)) > 360
                    ):
                        raise ValueError(
                            "Invalid reviewed custom rotation angle."
                        )

                    if (
                        not shutil.which("magick")
                        or not shutil.which("exiftool")
                    ):
                        raise ValueError(
                            "Custom Samsung rotation requires "
                            "ImageMagick and ExifTool."
                        )

                    exif_orientation, _ = read_exif_orientation(source, data=data)

                    width, height = header.width, header.height

                    if exif_orientation in (5, 6, 7, 8):
                        width, height = height, width

                    observed = run_process(
                        [
                            "magick",
                            "-size", f"{width}x{height}",
                            "xc:white",
                            "-rotate", value,
                            "+repage",
                            "-format", "%w %h",
                            "info:",
                        ],
                        timeout=120,
                    )

                    if observed.returncode:
                        raise ValueError(
                            "Could not establish custom rotation geometry."
                        )

                    target_w, target_h = map(
                        int, observed.stdout.split()
                    )

                    reason = (
                        "Custom-angle rotation requires full-frame JPEG "
                        "re-encoding. Samsung capture metadata is retained."
                    )

                    preservation = {
                        "container_type": "samsung_descriptive_sef_custom",
                        "representation": "Samsung descriptive SEF",
                        "source_sha256": digest(data),
                        "sef_sha256": digest(descriptive),
                        "angle": value,
                        "primary_method": "reencode",
                        "primary_quality": GAIN_REENCODE_QUALITY,
                        "gain_method": None,
                        "base_dimensions": [target_w, target_h],
                        "disclosures": [reason],
                    }

                    return LosslessPlan(
                        source=source,
                        operation=f"rotate {value}",
                        eligible=False,
                        method="preserved",
                        reason=reason,
                        summary=_preservation_summary(preservation),
                        is_jpeg=True,
                        exif_orientation=exif_orientation,
                        raw_width=header.width,
                        raw_height=header.height,
                        target_width=target_w,
                        target_height=target_h,
                        mcu_width=header.mcu_width,
                        mcu_height=header.mcu_height,
                        sampling=header.sampling,
                        preservation=preservation,
                        preservation_class="Ready",
                        warnings=(reason,),
                    )

                end, segments = scan(data)

                if (
                    end < len(data)
                    or jpeg_primary_has_auxiliary_content(data, segments)
                ):
                    reason = (
                        "Custom angle rotation cannot safely preserve HDR gain-map, "
                        "Samsung SEF, or Motion Photo auxiliary content."
                    )
                    return LosslessPlan(
                        source=source, operation=f"{operation} {angle}".strip(),
                        eligible=False, method="blocked",
                        reason=reason,
                        summary="Blocked (custom angle unsupported for HDR / Motion Photo)",
                        is_jpeg=True, raw_width=header.width, raw_height=header.height,
                        mcu_width=header.mcu_width, mcu_height=header.mcu_height,
                        sampling=header.sampling,
                        preservation_class="Blocked",
                        blocked_reason=reason,
                    )
            except Exception as exc:
                reason = str(exc)
                return LosslessPlan(
                    source=source, operation=f"{operation} {angle}".strip(),
                    eligible=False, method="blocked",
                    reason=reason,
                    summary="Blocked (auxiliary inspection failed)",
                    is_jpeg=True, raw_width=header.width, raw_height=header.height,
                    mcu_width=header.mcu_width, mcu_height=header.mcu_height,
                    sampling=header.sampling,
                    preservation_class="Blocked",
                    blocked_reason=reason,
                )
        return LosslessPlan(
            source=source, operation=f"{operation} {angle}".strip(),
            eligible=False, method="reencode",
            reason="Custom angles require re-encoding.",
            summary="Re-encoding (custom angle)",
            is_jpeg=header is not None,
        )

    try:
        header = inspect_jpeg_header(source)
    except Exception:
        return LosslessPlan(
            source=source, operation=canonical, eligible=False, method="reencode",
            reason="This JPEG encoding does not support lossless transformation.",
            summary="JPEG re-encoding",
        )

    if header is None:
        return LosslessPlan(
            source=source, operation=canonical, eligible=False, method="reencode",
            reason="",
            summary="Standard transformation",
            is_jpeg=False,
        )

    if header.arithmetic:
        return LosslessPlan(
            source=source, operation=canonical, eligible=False, method="reencode",
            reason="This JPEG encoding does not support lossless transformation.",
            summary="JPEG re-encoding",
            is_jpeg=True, raw_width=header.width, raw_height=header.height,
            mcu_width=header.mcu_width, mcu_height=header.mcu_height, sampling=header.sampling,
        )

    data = None
    read_error = None
    if inspect_preservation:
        from kim_jpeg_gainmap import GainMapError, protected_read

        try:
            data = protected_read(source)
        except (GainMapError, ValueError) as exc:
            read_error = exc

    exif_orient, _present = read_exif_orientation(source, data=data)
    composed = compose_transform(canonical, exif_orient)
    swaps = composed in SWAPS_DIMENSIONS
    target_w = header.height if swaps else header.width
    target_h = header.width if swaps else header.height

    descriptive_sef = None

    if inspect_preservation:
        from kim_jpeg_gainmap import (
            GainMapError,
            plan as plan_gainmap,
        )
        from kim_samsung_sef import inspect_descriptive_sef_candidate

        try:
            if read_error is not None:
                raise read_error

            descriptive_sef = inspect_descriptive_sef_candidate(
                source, data=data
            )

            if descriptive_sef is not None:
                pres = None
            else:
                pres = plan_gainmap(
                    source, composed,
                    reported_auxiliary=False,
                    allow_primary_reencode=True,
                    data=data,
                )
        except (GainMapError, ValueError) as exc:
            reason = str(exc)
            return LosslessPlan(
                source=source, operation=canonical, eligible=False, method="blocked",
                reason=reason,
                summary="Blocked (auxiliary content cannot be safely preserved)",
                is_jpeg=True, jpegtran_op=composed, exif_orientation=exif_orient,
                raw_width=header.width, raw_height=header.height,
                target_width=target_w, target_height=target_h,
                mcu_width=header.mcu_width, mcu_height=header.mcu_height,
                sampling=header.sampling,
                preservation=None,
                preservation_class="Blocked",
                blocked_reason=reason,
            )

        if pres is not None:
            disclosures = tuple(pres.get("disclosures") or ())
            p_class = "Partial" if disclosures else "Ready"
            jpegtran = jpegtran_path if jpegtran_path is not None else shutil.which("jpegtran")
            if (
                (pres.get("primary_method") == "lossless" or pres.get("gain_method") == "lossless")
                and not jpegtran
            ):
                reason = "Lossless JPEG support (jpegtran) is unavailable for this preserved container."
                return LosslessPlan(
                    source=source, operation=canonical, eligible=False, method="blocked",
                    reason=reason,
                    summary="Blocked (jpegtran unavailable)",
                    is_jpeg=True, jpegtran_op=composed, exif_orientation=exif_orient,
                    raw_width=header.width, raw_height=header.height,
                    target_width=target_w, target_height=target_h,
                    mcu_width=header.mcu_width, mcu_height=header.mcu_height,
                    sampling=header.sampling,
                    preservation=None,
                    preservation_class="Blocked",
                    blocked_reason=reason,
                )
            return LosslessPlan(
                source=source, operation=canonical,
                eligible=(pres.get("primary_method") == "lossless"),
                method="preserved",
                reason=" ".join(disclosures),
                summary=_preservation_summary(pres),
                is_jpeg=True, jpegtran_op=composed, exif_orientation=exif_orient,
                raw_width=header.width, raw_height=header.height,
                target_width=target_w, target_height=target_h,
                mcu_width=header.mcu_width, mcu_height=header.mcu_height,
                sampling=header.sampling,
                preservation=pres,
                preservation_class=p_class,
                warnings=disclosures,
            )

    jpegtran = jpegtran_path if jpegtran_path is not None else shutil.which("jpegtran")
    if not jpegtran:
        if descriptive_sef is not None:
            reason = (
                "Descriptive Samsung SEF transformation "
                "requires lossless JPEG support."
            )

            return LosslessPlan(
                source=source,
                operation=canonical,
                eligible=False,
                method="blocked",
                reason=reason,
                summary="Blocked (jpegtran unavailable)",
                is_jpeg=True,
                preservation_class="Blocked",
                blocked_reason=reason,
            )

        return LosslessPlan(
            source=source, operation=canonical, eligible=False, method="reencode",
            reason="Lossless JPEG support is unavailable.",
            summary="JPEG re-encoding",
            is_jpeg=True, raw_width=header.width, raw_height=header.height,
            mcu_width=header.mcu_width, mcu_height=header.mcu_height, sampling=header.sampling,
        )

    ok, _detail = is_perfect_mcu_alignment(
        composed, header.width, header.height, header.mcu_width, header.mcu_height
    )
    if not ok:
        if descriptive_sef is not None:
            from kim_jpeg_gainmap import (
                digest,
                GAIN_REENCODE_QUALITY,
            )

            if not shutil.which("magick") or not shutil.which("exiftool"):
                reason = (
                    "Samsung SEF full-frame transformation "
                    "requires ImageMagick and ExifTool."
                )

                return LosslessPlan(
                    source=source,
                    operation=canonical,
                    eligible=False,
                    method="blocked",
                    reason=reason,
                    summary="Blocked (required backend unavailable)",
                    is_jpeg=True,
                    preservation_class="Blocked",
                    blocked_reason=reason,
                )

            reason = (
                "The primary JPEG will be re-encoded at full "
                "resolution to retain every pixel without "
                "cropping. Samsung capture metadata will be preserved."
            )

            preservation = {
                "container_type": "samsung_descriptive_sef",
                "representation": "Samsung descriptive SEF",
                "source_sha256": digest(data),
                "sef_sha256": digest(descriptive_sef),
                "operation": composed,
                "primary_method": "reencode",
                "primary_quality": GAIN_REENCODE_QUALITY,
                "gain_method": None,
                "base_dimensions": [target_w, target_h],
                "disclosures": [reason],
            }

            return LosslessPlan(
                source=source,
                operation=canonical,
                eligible=False,
                method="preserved",
                reason=reason,
                summary=_preservation_summary(preservation),
                is_jpeg=True,
                jpegtran_op=composed,
                exif_orientation=exif_orient,
                raw_width=header.width,
                raw_height=header.height,
                target_width=target_w,
                target_height=target_h,
                mcu_width=header.mcu_width,
                mcu_height=header.mcu_height,
                sampling=header.sampling,
                preservation=preservation,
                preservation_class="Ready",
                warnings=(reason,),
            )

        return LosslessPlan(
            source=source, operation=canonical, eligible=False, method="reencode",
            reason="Image dimensions prevent lossless transformation. Re-encoding avoids cropping.",
            summary="JPEG re-encoding",
            is_jpeg=True, jpegtran_op=composed, exif_orientation=exif_orient,
            raw_width=header.width, raw_height=header.height,
            target_width=target_w, target_height=target_h,
            mcu_width=header.mcu_width, mcu_height=header.mcu_height, sampling=header.sampling,
        )

    return LosslessPlan(
        source=source, operation=canonical, eligible=True, method="lossless",
        reason="",
        summary=(
            "Samsung SEF (Lossless JPEG)"
            if descriptive_sef is not None
            else "Lossless JPEG"
        ),
        is_jpeg=True, jpegtran_op=composed, exif_orientation=exif_orient,
        raw_width=header.width, raw_height=header.height,
        target_width=target_w, target_height=target_h,
        mcu_width=header.mcu_width, mcu_height=header.mcu_height, sampling=header.sampling,
    )


def _run_owned_stdin_bytes(command: list[str], payload: bytes, *, timeout: float):
    """Run an owned subprocess with in-memory bytes via an unlinked temp stream."""
    checkpoint()
    with tempfile.TemporaryFile() as stream:
        stream.write(payload)
        stream.seek(0)
        return run_process(command, stdin=stream, timeout=timeout)


def _transform_embedded_thumbnail(thumb_bytes: bytes, composed_op: str) -> bytes | None:
    """Transform an embedded EXIF JPEG thumbnail losslessly or via ImageMagick fallback."""
    orig_hdr = _parse_jpeg_header_bytes(thumb_bytes)
    expected_dims = None
    if orig_hdr is not None:
        expected_dims = (
            (orig_hdr.height, orig_hdr.width)
            if composed_op in SWAPS_DIMENSIONS
            else (orig_hdr.width, orig_hdr.height)
        )

    transformed = None
    jpegtran = shutil.which("jpegtran")
    t_args = D4_JPEGTRAN_ARGS.get(composed_op, ())
    if jpegtran and t_args:
        jt = _run_owned_stdin_bytes(
            [jpegtran, "-copy", "none", "-perfect", *t_args],
            thumb_bytes,
            timeout=20,
        )
        if jt.returncode == 0 and jt.stdout.startswith(b"\xff\xd8"):
            transformed = jt.stdout

    if transformed is None:
        magick = shutil.which("magick")
        m_args = _D4_MAGICK_THUMB_ARGS.get(composed_op, ())
        if magick and m_args:
            mg = _run_owned_stdin_bytes(
                [magick, "jpeg:-", *m_args, "-strip", "-quality", "85", "jpeg:-"],
                thumb_bytes,
                timeout=30,
            )
            if mg.returncode == 0 and mg.stdout.startswith(b"\xff\xd8"):
                transformed = mg.stdout

    if transformed is None:
        return None

    new_hdr = _parse_jpeg_header_bytes(transformed)
    if new_hdr is None or new_hdr.width <= 0 or new_hdr.height <= 0:
        return None
    if expected_dims is not None and (new_hdr.width, new_hdr.height) != expected_dims:
        return None
    return transformed


def _normalize_jpeg_metadata(tmp_path: Path, composed_op: str, target_w: int, target_h: int,
                             exif_orientation: int) -> None:
    """Update EXIF Orientation, dimensions, and embedded thumbnail without re-encoding main pixels."""
    exiftool = shutil.which("exiftool")
    if not exiftool:
        if exif_orientation != 1:
            raise RuntimeError("ExifTool is required to normalize EXIF orientation after lossless transform")
        return

    # Inspect which EXIF dimension/orientation/thumbnail tags exist in the transformed copy.
    probe = run_process(
        [exiftool, "-j", "-n", "-G1", "-EXIF:Orientation", "-IFD1:Orientation",
         "-EXIF:ExifImageWidth", "-EXIF:ExifImageHeight", "-EXIF:ThumbnailImage",
         "--", str(tmp_path)],
        timeout=30,
    )
    if probe.returncode != 0 or not probe.stdout:
        return
    try:
        info = json.loads(probe.stdout.decode("utf-8", errors="replace"))[0]
    except (ValueError, IndexError, KeyError):
        return

    args = [exiftool, "-overwrite_original", "-n"]
    has_changes = False
    if any(k.endswith(":Orientation") for k in info) or exif_orientation != 1:
        args.append("-EXIF:Orientation#=1")
        has_changes = True
    if "IFD1:Orientation" in info:
        args.append("-IFD1:Orientation#=1")
        has_changes = True
    if any(k.endswith(":ExifImageWidth") for k in info):
        args.append(f"-EXIF:ExifImageWidth={target_w}")
        has_changes = True
    if any(k.endswith(":ExifImageHeight") for k in info):
        args.append(f"-EXIF:ExifImageHeight={target_h}")
        has_changes = True

    thumb_tmp = None
    expected_thumb_dims = None
    try:
        has_thumb = any(k.endswith(":ThumbnailImage") for k in info)
        if has_thumb and composed_op != "identity":
            # Extract embedded thumbnail and transform/regenerate it to match the new
            # orientation without touching the main image's DCT coefficients.
            ext = run_process([exiftool, "-b", "-EXIF:ThumbnailImage", "--", str(tmp_path)], timeout=20)
            if ext.returncode == 0 and ext.stdout.startswith(b"\xff\xd8"):
                transformed_thumb = _transform_embedded_thumbnail(ext.stdout, composed_op)
                if transformed_thumb is not None:
                    th = _parse_jpeg_header_bytes(transformed_thumb)
                    if th is not None:
                        expected_thumb_dims = (th.width, th.height)
                    fd, thumb_name = tempfile.mkstemp(prefix=".kimng-thumb-", suffix=".jpg", dir=str(tmp_path.parent))
                    thumb_tmp = Path(thumb_name)
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(transformed_thumb)
                    args.append(f"-EXIF:ThumbnailImage<={thumb_tmp}")
                    has_changes = True
                else:
                    args.append("-EXIF:ThumbnailImage=")
                    has_changes = True

        if has_changes:
            args.extend(["--", str(tmp_path)])
            res = run_process(args, timeout=30)
            if res.returncode != 0:
                detail = res.stderr.decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"Failed to normalize EXIF metadata after lossless transform: {detail}")

        # Verify normalized EXIF orientation and embedded thumbnail geometry.
        if expected_thumb_dims is not None:
            v_ext = run_process([exiftool, "-b", "-EXIF:ThumbnailImage", "--", str(tmp_path)], timeout=20)
            v_hdr = _parse_jpeg_header_bytes(v_ext.stdout) if v_ext.returncode == 0 else None
            if v_hdr is None or (v_hdr.width, v_hdr.height) != expected_thumb_dims:
                raise RuntimeError("Embedded EXIF thumbnail failed post-normalization geometry verification")
    finally:
        if thumb_tmp is not None and thumb_tmp.exists():
            thumb_tmp.unlink(missing_ok=True)


def execute_lossless_transform(source: str | Path, tmp_output: str | Path,
                               operation: str, angle: str = "", *,
                               expected_identity: tuple | None = None,
                               jpegtran_path: str | None = None) -> tuple[int, int]:
    """Execute an approved lossless JPEG transform into tmp_output.

    Fails closed if jpegtran is missing, the source changed, or jpegtran -perfect
    refuses the image. Never uses -trim and never silently falls back to re-encoding.
    """
    source_str = str(source)
    tmp_path = Path(tmp_output)
    before = tuple(identity(source_str))
    if expected_identity is not None and before != tuple(expected_identity):
        raise ValueError("Source image changed after Review Changes")

    plan = plan_lossless_transform(source_str, operation, angle, jpegtran_path=jpegtran_path)
    if not plan.eligible or plan.method != "lossless":
        raise ValueError(f"Approved lossless transformation is unavailable: {plan.reason}")

    from kim_samsung_sef import (
        inspect_descriptive_sef_candidate,
        restore_descriptive_sef_file,
    )

    descriptive_sef = inspect_descriptive_sef_candidate(
        source_str
    )

    if tuple(identity(source_str)) != before:
        raise ValueError(
            "Source changed during SEF qualification"
        )

    jpegtran = jpegtran_path if jpegtran_path is not None else shutil.which("jpegtran")
    if not jpegtran:
        raise RuntimeError("jpegtran is unavailable; approved lossless transformation cannot run")

    cmd = [jpegtran, "-copy", "all", "-perfect", *D4_JPEGTRAN_ARGS[plan.jpegtran_op],
           "-outfile", str(tmp_path)]

    with inspection_path(source_str) as (_, fd):
        completed = run_process(cmd, stdin=fd, timeout=120)

    if tuple(identity(source_str)) != before:
        tmp_path.unlink(missing_ok=True)
        raise ValueError("Source image changed during lossless transformation")

    if completed.returncode != 0 or not tmp_path.is_file() or tmp_path.stat().st_size == 0:
        tmp_path.unlink(missing_ok=True)
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"jpegtran -perfect failed: {detail or f'exit {completed.returncode}'}")

    try:
        _normalize_jpeg_metadata(
            tmp_path, plan.jpegtran_op, plan.target_width, plan.target_height, plan.exif_orientation
        )

        if descriptive_sef is not None:
            restore_descriptive_sef_file(
                tmp_path,
                descriptive_sef,
            )

        if tuple(identity(source_str)) != before:
            raise ValueError(
                "Source changed during metadata normalization"
            )
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    out_header = inspect_jpeg_header(tmp_path)
    if out_header is None or (out_header.width, out_header.height) != (plan.target_width, plan.target_height):
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError("Lossless JPEG output failed dimension verification")

    return out_header.width, out_header.height



def _execute_descriptive_sef_transform(
    source,
    destination,
    preservation,
    exif_orientation,
):
    """Execute the exact reviewed descriptive SEF transformation."""

    from kim_jpeg_gainmap import (
        protected_read,
        scan,
        digest,
        reencode_primary,
        GAIN_REENCODE_QUALITY,
    )
    from kim_samsung_sef import (
        inspect_descriptive_sef_candidate,
        descriptive_sef_suffix,
        restore_descriptive_sef_file,
    )
    from kim_process import checkpoint

    destination = Path(destination)

    checkpoint()

    data = protected_read(source)

    suffix = inspect_descriptive_sef_candidate(
        source,
        data=data,
    )

    if not suffix:
        raise ValueError(
            "Reviewed descriptive Samsung SEF source is unavailable."
        )

    if (
        digest(data) != preservation.get("source_sha256")
        or digest(suffix) != preservation.get("sef_sha256")
    ):
        raise ValueError(
            "Samsung SEF source differs from the reviewed plan."
        )

    operation = preservation.get("operation")

    if (
        operation not in D4_JPEGTRAN_ARGS
        or preservation.get("primary_method") != "reencode"
        or preservation.get("primary_quality") != GAIN_REENCODE_QUALITY
        or preservation.get("gain_method") is not None
    ):
        raise ValueError(
            "Invalid reviewed descriptive SEF transformation."
        )

    end, _ = scan(data)

    if descriptive_sef_suffix(
        data,
        jpeg_end=end,
    ) != suffix:
        raise ValueError(
            "Descriptive SEF component verification failed."
        )

    primary = data[:end]

    original_header = _parse_jpeg_header_bytes(primary)

    if original_header is None:
        raise ValueError(
            "Cannot establish reviewed primary JPEG geometry."
        )

    expected = (
        (
            original_header.height,
            original_header.width,
        )
        if operation in SWAPS_DIMENSIONS
        else (
            original_header.width,
            original_header.height,
        )
    )

    if tuple(
        preservation.get("base_dimensions") or ()
    ) != expected:
        raise ValueError(
            "Samsung SEF geometry differs from reviewed plan."
        )

    with tempfile.TemporaryDirectory(
        prefix=".kimng-sef-",
        dir=str(destination.parent),
    ) as workspace:

        encoded = reencode_primary(
            primary,
            operation,
            workspace,
        )

    checkpoint()

    destination.write_bytes(encoded)

    _normalize_jpeg_metadata(
        destination,
        operation,
        expected[0],
        expected[1],
        exif_orientation,
    )

    restore_descriptive_sef_file(
        destination,
        suffix,
    )

    checked = protected_read(str(destination))
    checked_end, _ = scan(checked)

    if descriptive_sef_suffix(
        checked,
        jpeg_end=checked_end,
    ) != suffix:
        raise ValueError(
            "Transformed JPEG failed descriptive SEF verification."
        )

    checkpoint()



def _execute_custom_descriptive_sef(
    source,
    destination,
    preservation,
):
    """Apply an approved custom angle using protected JPEG encoding."""

    import math
    import re

    from kim_jpeg_gainmap import (
        protected_read,
        digest,
        GAIN_REENCODE_QUALITY,
    )
    from kim_samsung_sef import (
        inspect_descriptive_sef_candidate,
        restore_descriptive_sef_file,
    )
    from kim_image_encoding import (
        run_protected_image_encoder,
        inspect_image_source,
    )
    from kim_process import (
        checkpoint,
        source_token,
    )

    source = Path(source)
    destination = Path(destination)

    data = protected_read(str(source))

    suffix = inspect_descriptive_sef_candidate(
        source,
        data=data,
    )

    if (
        not suffix
        or digest(data) != preservation.get("source_sha256")
        or digest(suffix) != preservation.get("sef_sha256")
        or preservation.get("primary_method") != "reencode"
        or preservation.get("primary_quality") != GAIN_REENCODE_QUALITY
        or preservation.get("gain_method") is not None
    ):
        raise ValueError(
            "Custom SEF transformation differs from review."
        )

    angle = preservation.get("angle")

    if (
        not isinstance(angle, str)
        or not re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)",
            angle,
        )
        or not math.isfinite(float(angle))
        or abs(float(angle)) > 360
    ):
        raise ValueError(
            "Invalid reviewed custom rotation angle."
        )

    token = source_token(source.lstat())

    result = run_protected_image_encoder(
        source,
        token,
        [
            "magick", "JPEG:-",
            "-auto-orient",
            "-rotate", angle,
            "+repage",
            "-quality", str(GAIN_REENCODE_QUALITY),
            "JPEG:" + str(destination),
        ],
        timeout=180,
    )

    if result.returncode:
        raise ValueError(
            "Custom Samsung JPEG rotation failed."
        )

    checkpoint()

    observed = inspect_image_source(
        destination,
        source_token(destination.lstat()),
        fields="%m|%w|%h\\n",
        full_decode=True,
    )

    if observed.returncode:
        raise ValueError(
            "Custom Samsung JPEG failed complete decoding."
        )

    expected = tuple(
        preservation.get("base_dimensions") or ()
    )

    if observed.stdout.decode().splitlines() != [
        f"JPEG|{expected[0]}|{expected[1]}"
    ]:
        raise ValueError(
            "Custom Samsung JPEG dimensions differ from review."
        )

    # The primary pixels have already been oriented.
    # Do not retain a thumbnail representing the old geometry.
    result = run_process(
        [
            "exiftool",
            "-overwrite_original",
            "-n",
            "-EXIF:Orientation#=1",
            f"-EXIF:ExifImageWidth={expected[0]}",
            f"-EXIF:ExifImageHeight={expected[1]}",
            "-ThumbnailImage=",
            str(destination),
        ],
        timeout=60,
    )

    if result.returncode:
        raise ValueError(
            "Could not normalize custom rotation metadata."
        )

    from kim_jpeg_webp_metadata import regenerate_exif_jpeg_thumbnail

    regenerate_exif_jpeg_thumbnail(data, destination)

    restore_descriptive_sef_file(
        destination,
        suffix,
    )

    checkpoint()


def execute_preserved_transform(source: str | Path, tmp_output: str | Path,
                                preservation: dict, exif_orientation: int = 1, *,
                                expected_identity: tuple | None = None) -> tuple[int, int]:
    """Execute a frozen HDR / Samsung SEF / Motion Photo preservation plan."""
    from kim_jpeg_gainmap import execute as execute_gainmap

    source_str = str(source)
    tmp_path = Path(tmp_output)
    before = tuple(identity(source_str))
    if expected_identity is not None and before != tuple(expected_identity):
        raise ValueError("Source image changed after Review Changes")

    if not isinstance(preservation, dict) or not preservation.get("source_sha256"):
        raise ValueError("Missing frozen preservation plan")

    try:
        if preservation.get("container_type") == "samsung_descriptive_sef_custom":
            _execute_custom_descriptive_sef(
                source_str,
                tmp_path,
                preservation,
            )
        elif preservation.get("container_type") == "samsung_descriptive_sef":
            _execute_descriptive_sef_transform(
                source_str,
                tmp_path,
                preservation,
                exif_orientation,
            )
        else:
            execute_gainmap(
                source_str,
                tmp_path,
                preservation,
                exif_orientation,
            )
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    if tuple(identity(source_str)) != before:
        tmp_path.unlink(missing_ok=True)
        raise ValueError("Source image changed during preserved transformation")

    out_header = inspect_jpeg_header(tmp_path)
    expected_dims = tuple(preservation.get("base_dimensions") or ())
    if out_header is None or (out_header.width, out_header.height) != expected_dims:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError("Preserved JPEG output failed dimension verification")

    return out_header.width, out_header.height


def _find_plan_entry(plan_data: dict, source: str) -> dict | None:
    """Locate an approved plan entry by logical or canonical source path."""
    from kim_preview import absolute, approved_path

    candidates = set()
    try:
        candidates.add(approved_path(plan_data, source))
    except Exception:
        pass
    try:
        candidates.add(absolute(source))
    except Exception:
        pass
    for entry in plan_data.get("entries", []):
        if isinstance(entry, dict) and entry.get("source") in candidates:
            return entry
    return None


def verify_rotate_plan(plan: dict, entries: list[dict] | None = None) -> None:
    """Verify an approved native Rotate Review Changes plan before publication."""
    from kim_preview import verify_entry, verify_plan

    if plan.get("operation") != "rotate-batch" or plan.get("policy") not in ("create", "overwrite"):
        raise ValueError("Invalid Rotate publication plan")
    if entries is None:
        verify_plan(plan)
        entries = plan["entries"]
    else:
        for entry in entries:
            verify_entry(entry)
    for entry in entries:
        if os.lstat(entry["source"]).st_atime_ns != entry["atime_ns"]:
            raise ValueError("Source access time changed after review: " + entry["source"])
        method = entry.get("method")
        if method not in ("lossless", "reencode", "preserved"):
            raise ValueError("Invalid Rotate transformation method: " + str(method))
        if method == "preserved" and not isinstance(entry.get("preservation"), dict):
            raise ValueError("Missing frozen preservation plan for Rotate entry")
        if not entry.get("angle") or entry.get("angle") == "SKIP":
            raise ValueError("Invalid Rotate angle in approved plan")


def run_source_read(source: str | Path, command: list[str]) -> int:
    """Run command with source attached on stdin via O_NOATIME."""
    if not command:
        return 2
    checkpoint()
    with inspection_path(str(source)) as (_, fd):
        completed = run_process(command, stdin=fd, stdout=None, stderr=None)
    return completed.returncode


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        return 2
    cmd = args[0]
    if cmd == "plan" and len(args) >= 3:
        source, operation = args[1], args[2]
        angle = args[3] if len(args) >= 4 else ""
        plan = plan_lossless_transform(source, operation, angle)
        print(json.dumps(asdict(plan)))
        return 0
    if cmd == "transform" and len(args) >= 4:
        plan_path = None
        rest = args[1:]
        if len(rest) >= 2 and rest[0] in ("--flip-plan", "--rotate-plan"):
            plan_path = Path(rest[1])
            rest = rest[2:]
        if len(rest) < 3:
            return 2
        source, tmp_output, operation = rest[0], rest[1], rest[2]
        angle = rest[3] if len(rest) >= 4 else ""
        expected_identity = None
        entry = None
        try:
            if plan_path is not None:
                plan_data = json.loads(plan_path.read_text())
                entry = _find_plan_entry(plan_data, source)
                if entry is None:
                    raise ValueError("Source is not in the approved plan")
                if os.lstat(entry["source"]).st_atime_ns != entry["atime_ns"]:
                    raise ValueError("Source access time changed after preview")
                expected_identity = tuple(entry["identity"])
            if entry is not None and entry.get("method") == "preserved":
                w, h = execute_preserved_transform(
                    entry["source"],
                    tmp_output,
                    entry["preservation"],
                    int(entry.get("exif_orientation", 1)),
                    expected_identity=expected_identity,
                )
            else:
                w, h = execute_lossless_transform(
                    entry["source"] if entry is not None else source,
                    tmp_output,
                    operation,
                    angle,
                    expected_identity=expected_identity,
                )
        except Exception as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"{w} {h}")
        return 0
    if cmd == "source-read" and len(args) >= 3:
        return run_source_read(args[1], args[2:])
    if cmd == "flip-method" and len(args) == 3:
        plan_data = json.loads(Path(args[1]).read_text())
        entry = _find_plan_entry(plan_data, args[2])
        method = entry.get("method", "reencode") if isinstance(entry, dict) else "reencode"
        print(method if method in ("lossless", "reencode", "preserved") else "reencode")
        return 0
    if cmd == "flip-plan-policy" and len(args) == 2:
        try:
            plan_data = json.loads(Path(args[1]).read_text())
            policy = plan_data.get("policy")
            if policy not in ("create", "overwrite"):
                raise ValueError("Invalid Flip plan policy")
        except Exception as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(policy)
        return 0
    if cmd == "flip-plan-entry" and len(args) == 3:
        try:
            plan_data = json.loads(Path(args[1]).read_text())
            entry = _find_plan_entry(plan_data, args[2])
            if entry is None:
                sys.stdout.buffer.write(b"SKIP\0\0\0")
                return 0
            op = entry.get("flip") or plan_data.get("config", {}).get("flip")
            if op not in ("flip", "flop"):
                raise ValueError("Invalid Flip operation in approved plan")
            method = entry.get("method", "reencode")
            if method not in ("lossless", "reencode", "preserved"):
                raise ValueError("Invalid Flip transformation method in approved plan")
            target = entry.get("target")
            if not target:
                raise ValueError("Missing Flip target in approved plan")
        except Exception as exc:
            print(str(exc), file=sys.stderr)
            return 1
        sys.stdout.buffer.write(
            op.encode("ascii") + b"\0" + method.encode("ascii") + b"\0" + os.fsencode(target) + b"\0"
        )
        return 0
    if cmd == "rotate-plan-policy" and len(args) == 2:
        try:
            plan_data = json.loads(Path(args[1]).read_text())
            verify_rotate_plan(plan_data)
        except Exception as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(plan_data["policy"])
        return 0
    if cmd == "rotate-plan-entry" and len(args) == 3:
        try:
            plan_data = json.loads(Path(args[1]).read_text())
            entry = _find_plan_entry(plan_data, args[2])
            if entry is None:
                sys.stdout.buffer.write(b"SKIP\0\0")
                return 0
            verify_rotate_plan(plan_data, [entry])
        except Exception as exc:
            print(str(exc), file=sys.stderr)
            return 1
        sys.stdout.buffer.write(
            entry["method"].encode("ascii") + b"\0" + os.fsencode(entry["target"]) + b"\0"
        )
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
