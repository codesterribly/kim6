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
import subprocess
import sys
import tempfile

from kim_preview import identity, inspection_path
from kim_process import run_process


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
    method: str  # "lossless" or "reencode"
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


def read_exif_orientation(path: str | Path) -> tuple[int, bool]:
    """Read numeric EXIF Orientation (1..8) via O_NOATIME stdin; return (value, present)."""
    tool = shutil.which("exiftool")
    if not tool:
        return 1, False
    with inspection_path(str(path)) as (_, fd):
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


def plan_lossless_transform(path: str | Path, operation: str, angle: str = "", *,
                            jpegtran_path: str | None = None) -> LosslessPlan:
    """Determine lossless eligibility and exact method for one image during Review Changes."""
    source = str(path)
    canonical = normalize_operation(operation, angle)
    if canonical is None:
        return LosslessPlan(
            source=source, operation=f"{operation} {angle}".strip(),
            eligible=False, method="reencode",
            reason="Custom angles require re-encoding.",
            summary="Re-encoding (custom angle)",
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

    jpegtran = jpegtran_path if jpegtran_path is not None else shutil.which("jpegtran")
    if not jpegtran:
        return LosslessPlan(
            source=source, operation=canonical, eligible=False, method="reencode",
            reason="Lossless JPEG support is unavailable.",
            summary="JPEG re-encoding",
            is_jpeg=True, raw_width=header.width, raw_height=header.height,
            mcu_width=header.mcu_width, mcu_height=header.mcu_height, sampling=header.sampling,
        )

    exif_orient, _present = read_exif_orientation(source)
    composed = compose_transform(canonical, exif_orient)
    swaps = composed in SWAPS_DIMENSIONS
    target_w = header.height if swaps else header.width
    target_h = header.width if swaps else header.height

    ok, _detail = is_perfect_mcu_alignment(
        composed, header.width, header.height, header.mcu_width, header.mcu_height
    )
    if not ok:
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
        summary="Lossless JPEG",
        is_jpeg=True, jpegtran_op=composed, exif_orientation=exif_orient,
        raw_width=header.width, raw_height=header.height,
        target_width=target_w, target_height=target_h,
        mcu_width=header.mcu_width, mcu_height=header.mcu_height, sampling=header.sampling,
    )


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
        [exiftool, "-j", "-n", "-EXIF:Orientation", "-EXIF:ExifImageWidth",
         "-EXIF:ExifImageHeight", "-EXIF:ThumbnailImage", "--", str(tmp_path)],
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
    if "Orientation" in info or exif_orientation != 1:
        args.append("-EXIF:Orientation#=1")
        has_changes = True
    if "ExifImageWidth" in info:
        args.append(f"-EXIF:ExifImageWidth={target_w}")
        has_changes = True
    if "ExifImageHeight" in info:
        args.append(f"-EXIF:ExifImageHeight={target_h}")
        has_changes = True

    thumb_tmp = None
    try:
        if "ThumbnailImage" in info and composed_op != "identity":
            # Extract embedded thumbnail and transform it to match the new orientation
            # without touching the main image's DCT coefficients.
            ext = run_process([exiftool, "-b", "-EXIF:ThumbnailImage", "--", str(tmp_path)], timeout=20)
            if ext.returncode == 0 and ext.stdout.startswith(b"\xff\xd8"):
                jpegtran = shutil.which("jpegtran")
                t_args = D4_JPEGTRAN_ARGS[composed_op]
                transformed_thumb = None
                if jpegtran and t_args:
                    jt = subprocess.run(
                        [jpegtran, "-copy", "none", *t_args],
                        input=ext.stdout,
                        capture_output=True,
                        timeout=20,
                        check=False,
                    )
                    if jt.returncode == 0 and jt.stdout.startswith(b"\xff\xd8"):
                        transformed_thumb = jt.stdout
                if transformed_thumb is not None:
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
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    out_header = inspect_jpeg_header(tmp_path)
    if out_header is None or (out_header.width, out_header.height) != (plan.target_width, plan.target_height):
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError("Lossless JPEG output failed dimension verification")

    return out_header.width, out_header.height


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
        if entry.get("method") not in ("lossless", "reencode"):
            raise ValueError("Invalid Rotate transformation method: " + str(entry.get("method")))
        if not entry.get("angle") or entry.get("angle") == "SKIP":
            raise ValueError("Invalid Rotate angle in approved plan")


def run_source_read(source: str | Path, command: list[str]) -> int:
    """Run command with source attached on stdin via O_NOATIME."""
    if not command:
        return 2
    with inspection_path(str(source)) as (_, fd):
        completed = subprocess.run(command, stdin=fd, check=False)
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
        try:
            if plan_path is not None:
                from kim_preview import absolute

                plan_data = json.loads(plan_path.read_text())
                abs_src = absolute(source)
                entry = next(e for e in plan_data["entries"] if e["source"] == abs_src)
                if os.lstat(abs_src).st_atime_ns != entry["atime_ns"]:
                    raise ValueError("Source access time changed after preview")
                expected_identity = tuple(entry["identity"])
            w, h = execute_lossless_transform(
                source, tmp_output, operation, angle,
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
        from kim_preview import absolute

        plan_data = json.loads(Path(args[1]).read_text())
        abs_src = absolute(args[2])
        entry = next((e for e in plan_data.get("entries", []) if e.get("source") == abs_src), None)
        method = entry.get("method", "reencode") if isinstance(entry, dict) else "reencode"
        print(method if method in ("lossless", "reencode") else "reencode")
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
            from kim_preview import absolute

            plan_data = json.loads(Path(args[1]).read_text())
            abs_src = absolute(args[2])
            entry = next((e for e in plan_data.get("entries", []) if e.get("source") == abs_src), None)
            if entry is None:
                sys.stdout.buffer.write(b"SKIP\0\0\0")
                return 0
            op = entry.get("flip") or plan_data.get("config", {}).get("flip")
            if op not in ("flip", "flop"):
                raise ValueError("Invalid Flip operation in approved plan")
            method = entry.get("method", "reencode")
            if method not in ("lossless", "reencode"):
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
            from kim_preview import absolute

            plan_data = json.loads(Path(args[1]).read_text())
            abs_src = absolute(args[2])
            entry = next(e for e in plan_data["entries"] if e["source"] == abs_src)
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
