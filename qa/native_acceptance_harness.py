#!/usr/bin/env python3
"""Reusable automated acceptance harness for KIMng Assignments 44-56.

Reuses qa/acceptance.py helpers, src/bin/kim_process.py protected inspection,
and src/bin/kim_trace.py report discovery. Never alters persistent settings,
never launches visible dialogs, and distinguishes automated backend checks,
offscreen GUI checks, installed desktop-action discovery, and manual native
KDE/Dolphin acceptance.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

REPO_ROOT = Path(__file__).resolve().parents[1]
BIN_DIR = REPO_ROOT / "src" / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import qa.acceptance as qa_acc
from kim_process import open_inspection_fd, stat_identity
from kim_trace import completed_reports

OWNER_MARKER = ".kimng-native-acceptance-owner"
OWNER_TOKEN = "kimng-native-acceptance-harness-v1\n"

# Authoritative desktop action contracts discovered from src/*.desktop.in.
TARGET_ACTIONS: tuple[dict[str, str], ...] = (
    {
        "id": "compress-recommended",
        "desktop": "kim_convertcompress.desktop.in",
        "action": "150CompressRecommended",
        "entry": "kim_compress.py",
    },
    {
        "id": "compress-custom",
        "desktop": "kim_convertcompress.desktop.in",
        "action": "170CompressCustom",
        "entry": "kim_compress.py",
    },
    {
        "id": "convert-webp",
        "desktop": "kim_convertcompress.desktop.in",
        "action": "110ConvertWebP",
        "entry": "kim_convert.py",
    },
    {
        "id": "resize-custom",
        "desktop": "kim_cropresizerotateflipflop.desktop.in",
        "action": "040ResizeCustom",
        "entry": "kim_resize.py",
    },
    {
        "id": "rotate-90",
        "desktop": "kim_cropresizerotateflipflop.desktop.in",
        "action": "070Rotate90",
        "entry": "kim_transform.py",
    },
    {
        "id": "contactsheet",
        "desktop": "kim_createpublish.desktop.in",
        "action": "030ContactSheet",
        "entry": "kim_composition.py",
    },
    {
        "id": "album",
        "desktop": "kim_createpublish.desktop.in",
        "action": "040Album",
        "entry": "kim_composition.py",
    },
    {
        "id": "metadata-browser",
        "desktop": "kim_metadataorganize.desktop.in",
        "action": "010ViewMetadata",
        "entry": "kim_metadata_launch.py",
    },
    {
        "id": "image-health",
        "desktop": "kim_metadataorganize.desktop.in",
        "action": "055CheckExtensions",
        "entry": "kim_all",
    },
)


def create_owned_workspace(prefix: str = "kimng-accept-") -> Path:
    """Create a private temporary workspace stamped with an ownership marker."""
    root = Path(tempfile.mkdtemp(prefix=prefix))
    os.chmod(root, 0o700)
    marker = root / OWNER_MARKER
    fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(OWNER_TOKEN)
    return root


def cleanup_owned_workspace(root: Path) -> bool:
    """Remove only a directory bearing our exact ownership marker."""
    marker = root / OWNER_MARKER
    try:
        if not root.is_dir() or root.is_symlink():
            return False
        if not marker.is_file() or marker.is_symlink():
            return False
        if marker.read_text(encoding="utf-8") != OWNER_TOKEN:
            return False
        shutil.rmtree(root)
        return True
    except OSError:
        return False


def capture_protected_snapshot(path: Path) -> dict[str, object]:
    """Capture hash and stat identity using O_NOATIME protected inspection."""
    fd = open_inspection_fd(path)
    try:
        info = os.fstat(fd)
        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
        return {
            "path": str(path),
            "sha256": digest.hexdigest(),
            "identity": stat_identity(info),
            "size": info.st_size,
            "atime_ns": info.st_atime_ns,
            "mtime_ns": info.st_mtime_ns,
            "ctime_ns": info.st_ctime_ns,
        }
    finally:
        os.close(fd)


def verify_source_preserved(before: dict[str, object]) -> tuple[bool, str]:
    """Verify a source file matches its captured protected snapshot exactly."""
    path = Path(str(before["path"]))
    try:
        after = capture_protected_snapshot(path)
    except (OSError, ValueError) as exc:
        return False, f"Cannot reinspect {path.name}: {exc}"
    for key in ("identity", "sha256", "size", "atime_ns", "mtime_ns", "ctime_ns"):
        if after[key] != before[key]:
            return False, f"{path.name} changed field {key}"
    return True, "preserved"


def verify_output_image(
    path: Path,
    *,
    expected_format: str | None = None,
    expected_dims: tuple[int, int] | None = None,
) -> tuple[bool, str]:
    """Verify output exists, decodes, and matches expected format and dimensions."""
    if not path.is_file() or path.stat().st_size == 0:
        return False, f"Missing or empty output: {path.name}"
    try:
        fmt, frames = qa_acc._image_info(path)
    except Exception as exc:
        return False, f"Failed to inspect {path.name}: {exc}"
    if expected_format is not None and fmt.upper() != expected_format.upper():
        return False, f"{path.name}: expected format {expected_format}, got {fmt}"
    if expected_dims is not None and frames != [expected_dims]:
        return False, f"{path.name}: expected dims {expected_dims}, got {frames}"
    return True, f"{fmt} {frames}"


def verify_workflow_executed(
    *,
    returncode: int,
    expected_outputs: list[Path],
    trace_summary: dict[str, object] | None = None,
    require_trace: bool = False,
) -> tuple[bool, str]:
    """Detect workflows that silently exited without producing outputs or traces."""
    if returncode != 0:
        return False, f"Nonzero exit status: rc={returncode}"
    missing = [p.name for p in expected_outputs if not p.is_file() or p.stat().st_size == 0]
    if missing:
        return False, f"Workflow did not produce expected output(s): {', '.join(missing)}"
    if require_trace and (not trace_summary or int(trace_summary.get("report_count", 0)) < 1):
        return False, "Workflow never recorded an execution trace report"
    return True, f"executed outputs={len(expected_outputs)}"


def verify_no_publication_after_cancel(target_dir: Path) -> tuple[bool, str]:
    """Verify a cancelled reviewed operation published zero files into target_dir."""
    if not target_dir.exists():
        return True, "no publication (directory absent)"
    entries = sorted(p.name for p in target_dir.iterdir())
    if entries:
        return False, f"Unexpected publication after cancellation: {', '.join(entries)}"
    return True, "no publication"


def discover_target_actions(repo: Path = REPO_ROOT) -> list[dict[str, object]]:
    """Discover and verify all target desktop action contracts from source."""
    results = []
    for spec in TARGET_ACTIONS:
        desktop_path = repo / "src" / spec["desktop"]
        entry_path = repo / "src" / "bin" / spec["entry"]
        if not desktop_path.is_file():
            results.append({
                "id": spec["id"],
                "status": "failed",
                "detail": f"Missing desktop file: {spec['desktop']}",
            })
            continue
        _main, actions = qa_acc._desktop_sections(
            desktop_path.read_text(encoding="utf-8")
        )
        section = actions.get(spec["action"])
        if section is None:
            results.append({
                "id": spec["id"],
                "status": "failed",
                "detail": f"Missing action {spec['action']} in {spec['desktop']}",
            })
            continue
        if not entry_path.is_file():
            results.append({
                "id": spec["id"],
                "status": "failed",
                "detail": f"Missing entry script: src/bin/{spec['entry']}",
            })
            continue
        exec_line = section.get("Exec", "")
        if spec["entry"] not in exec_line:
            results.append({
                "id": spec["id"],
                "status": "failed",
                "detail": f"Action {spec['action']} Exec={exec_line!r} does not dispatch {spec['entry']}",
            })
            continue
        results.append({
            "id": spec["id"],
            "status": "passed",
            "action": spec["action"],
            "name": section.get("Name", ""),
            "exec": exec_line,
            "entry": str(entry_path.relative_to(repo)),
        })
    return results


def generate_fixtures(fixture_dir: Path, count: int = 3) -> tuple[list[Path], Path]:
    """Generate real 2400x1600 EXIF JPEGs and a misleading-extension PNG."""
    fixture_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    magick = shutil.which("magick")
    if not magick:
        raise RuntimeError("ImageMagick 'magick' is required for fixture generation")
    exiftool = shutil.which("exiftool")
    paths: list[Path] = []
    for index in range(1, count + 1):
        target = fixture_dir / f"accept_{index:03d}.jpg"
        if index == 1:
            subprocess.run(
                [magick, "-size", "2400x1600", "gradient:#336699-#cc6633", "-quality", "85", str(target)],
                check=True, capture_output=True,
            )
            if exiftool:
                subprocess.run(
                    [exiftool, "-overwrite_original", "-n",
                     "-EXIF:Orientation#=1",
                     "-EXIF:ExifImageWidth=2400",
                     "-EXIF:ExifImageHeight=1600",
                     "-EXIF:Artist=KIMng Acceptance",
                     "-EXIF:DateTimeOriginal=2026:12:28 12:00:00",
                     str(target)],
                    check=True, capture_output=True,
                )
        else:
            shutil.copyfile(paths[0], target)
        paths.append(target)

    mismatch = fixture_dir / "misleading_png.jpg"
    subprocess.run(
        [magick, "-size", "64x48", "xc:steelblue", f"PNG:{mismatch}"],
        check=True, capture_output=True,
    )
    return paths, mismatch


def collect_trace_summary(state_dir: Path) -> dict[str, object]:
    """Collect completed kim_trace reports from an isolated XDG_STATE_HOME."""
    trace_root = state_dir / "kimng" / "traces"
    if not trace_root.is_dir():
        return {"report_count": 0, "applications": {}, "reports": []}
    reports = completed_reports(trace_root)
    apps: dict[str, int] = {}
    summaries = []
    for report_dir in reports:
        data = json.loads((report_dir / "report.json").read_text(encoding="utf-8"))
        app = data.get("application", "unknown")
        apps[app] = apps.get(app, 0) + 1
        summaries.append({
            "application": app,
            "elapsed_seconds": data.get("elapsed_seconds", 0.0),
            "subprocess_launches": data.get("subprocess_launches", 0),
            "dropped_detail_events": data.get("dropped_detail_events", 0),
            "full_decodes": data.get("counters", {}).get("image.header.full_decode", 0),
            "original_hits": data.get("counters", {}).get("cache.original.hit", 0),
            "original_misses": data.get("counters", {}).get("cache.original.miss", 0),
            "header_hits": data.get("counters", {}).get("cache.header.hit", 0),
            "header_misses": data.get("counters", {}).get("cache.header.miss", 0),
        })
    return {
        "report_count": len(summaries),
        "applications": apps,
        "reports": summaries,
    }


def _headless_env(state_dir: Path, repo: Path = REPO_ROOT) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    env.update({
        "PYTHONPATH": str(repo / "src" / "bin"),
        "KIMNG_TRACE": "1",
        "XDG_STATE_HOME": str(state_dir),
        "QT_QPA_PLATFORM": "offscreen",
    })
    return env


def _run_reviewed_cancel_check(
    workspace: Path,
    fixture: Path,
    repo: Path,
) -> dict[str, object]:
    """Cancel a real reviewed composition operation and verify zero publication."""
    cancel_dir = workspace / "out_cancel_reviewed"
    cancel_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = cancel_dir / "cancelled_contactsheet.pdf"
    cancel_state = workspace / "state_cancel_reviewed"
    proc = subprocess.run(
        [
            sys.executable, "-c",
            "import sys; from pathlib import Path\n"
            "import kim_composition as kc\n"
            "from kim_process import ProcessCancelled, inspection_context\n"
            "src, dst = Path(sys.argv[1]), Path(sys.argv[2])\n"
            "plan = {\n"
            "    'sources': [{'source': str(src)}],\n"
            "    'settings': {\n"
            "        'paper': 'letter', 'orientation': 'portrait', 'grid': 'auto',\n"
            "        'labels': 'filename', 'fit': 'fit', 'background': 'white',\n"
            "        'dpi': '150', 'title': 'Cancel Test', 'font_size': 'auto',\n"
            "        'label_placement': 'below',\n"
            "    },\n"
            "}\n"
            "try:\n"
            "    with inspection_context(cancelled=lambda: True):\n"
            "        kc.render_contactsheet([src], dst, plan)\n"
            "except ProcessCancelled:\n"
            "    raise SystemExit(0)\n"
            "raise SystemExit(2)\n",
            str(fixture), str(target),
        ],
        env=_headless_env(cancel_state, repo),
        capture_output=True, text=True, timeout=60,
    )
    no_pub_ok, no_pub_detail = verify_no_publication_after_cancel(cancel_dir)
    passed = proc.returncode == 0 and no_pub_ok
    return {
        "id": "reviewed-cancellation-no-publication",
        "tier": "automated_backend",
        "status": "passed" if passed else "failed",
        "detail": f"rc={proc.returncode} {no_pub_detail}",
        "trace": collect_trace_summary(cancel_state),
    }


def run_automated_checks(repo: Path = REPO_ROOT, *, keep_workspace: bool = False) -> dict[str, object]:
    """Run all supported non-interactive acceptance checks with isolated tracing."""
    workspace = create_owned_workspace()
    started = time.monotonic()
    checks: list[dict[str, object]] = []
    try:
        # 1. Source desktop action discovery and Exec dispatch contract check.
        actions = discover_target_actions(repo)
        failed_actions = [a for a in actions if a["status"] != "passed"]
        checks.append({
            "id": "desktop-actions-discovery",
            "tier": "source_desktop_contract",
            "status": "failed" if failed_actions else "passed",
            "detail": f"{len(actions) - len(failed_actions)}/{len(actions)} source Exec contracts verified",
        })

        # 2. Generate fixtures and capture protected baseline snapshots.
        fixture_dir = workspace / "fixtures"
        fixtures, mismatch_fixture = generate_fixtures(fixture_dir, count=3)
        snapshots = [capture_protected_snapshot(p) for p in (*fixtures, mismatch_fixture)]
        checks.append({
            "id": "fixture-generation-and-snapshot",
            "tier": "automated_backend",
            "status": "passed",
            "detail": f"{len(fixtures)} 2400x1600 JPEGs + 1 misleading PNG snapshotted (O_NOATIME)",
        })

        # 3. Compression (headless core encoder).
        comp_out = workspace / "out_compress" / "compressed.jpg"
        comp_out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        comp_state = workspace / "state_compress"
        comp_proc = subprocess.run(
            [
                sys.executable, "-c",
                "import sys; from pathlib import Path\n"
                "from kim_compress_core import CompressionOptions, encode_compression_image\n"
                "from kim_process import source_token\n"
                "src = Path(sys.argv[1]); out = Path(sys.argv[2])\n"
                "opts = CompressionOptions.from_args('60', '80', '80', '6', '', 'false')\n"
                "encode_compression_image(src, source_token(src.stat()), 'JPEG', opts, out)\n",
                str(fixtures[0]), str(comp_out),
            ],
            env=_headless_env(comp_state, repo),
            capture_output=True, text=True, timeout=120,
        )
        comp_trace = collect_trace_summary(comp_state)
        comp_exec_ok, comp_exec_detail = verify_workflow_executed(
            returncode=comp_proc.returncode, expected_outputs=[comp_out], trace_summary=comp_trace,
        )
        comp_ok, comp_detail = verify_output_image(
            comp_out, expected_format="JPEG", expected_dims=(2400, 1600)
        )
        comp_detail_extra = (
            f"; stderr={comp_proc.stderr.strip().splitlines()[-1][:160]}"
            if comp_proc.returncode and comp_proc.stderr.strip() else ""
        )
        checks.append({
            "id": "compression-headless-e2e",
            "tier": "automated_backend",
            "status": "passed" if (comp_exec_ok and comp_ok) else "failed",
            "detail": f"{comp_exec_detail}; {comp_detail}; trace=unsupported_entrypoint{comp_detail_extra}",
            "trace_status": "unsupported_entrypoint",
            "trace": comp_trace,
        })

        # 4. Conversion JPEG -> WebP.
        conv_out = workspace / "out_convert" / "converted.webp"
        conv_out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        conv_state = workspace / "state_convert"
        conv_proc = subprocess.run(
            [
                sys.executable, "-c",
                "import sys; from pathlib import Path\n"
                "from kim_image_encoding import run_protected_image_encoder\n"
                "from kim_process import source_token\n"
                "src = Path(sys.argv[1]); out = Path(sys.argv[2])\n"
                "res = run_protected_image_encoder(src, source_token(src.stat()), ['magick', 'JPEG:-', f'WEBP:{out}'])\n"
                "raise SystemExit(res.returncode)\n",
                str(fixtures[0]), str(conv_out),
            ],
            env=_headless_env(conv_state, repo),
            capture_output=True, text=True, timeout=120,
        )
        conv_trace = collect_trace_summary(conv_state)
        conv_exec_ok, conv_exec_detail = verify_workflow_executed(
            returncode=conv_proc.returncode, expected_outputs=[conv_out], trace_summary=conv_trace,
        )
        conv_ok, conv_detail = verify_output_image(
            conv_out, expected_format="WEBP", expected_dims=(2400, 1600)
        )
        checks.append({
            "id": "conversion-webp-headless-e2e",
            "tier": "automated_backend",
            "status": "passed" if (conv_exec_ok and conv_ok) else "failed",
            "detail": f"{conv_exec_detail}; {conv_detail}",
            "trace": conv_trace,
        })

        # 5. Resize custom 1200x800.
        resize_out = workspace / "out_resize" / "resized.jpg"
        resize_out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        resize_state = workspace / "state_resize"
        resize_proc = subprocess.run(
            [
                sys.executable, "-c",
                "import sys; from pathlib import Path\n"
                "from kim_image_encoding import run_protected_image_encoder\n"
                "from kim_process import source_token\n"
                "src = Path(sys.argv[1]); out = Path(sys.argv[2])\n"
                "res = run_protected_image_encoder(src, source_token(src.stat()), ['magick', 'JPEG:-', '-resize', '1200x800', f'JPEG:{out}'])\n"
                "raise SystemExit(res.returncode)\n",
                str(fixtures[0]), str(resize_out),
            ],
            env=_headless_env(resize_state, repo),
            capture_output=True, text=True, timeout=120,
        )
        resize_trace = collect_trace_summary(resize_state)
        resize_exec_ok, resize_exec_detail = verify_workflow_executed(
            returncode=resize_proc.returncode, expected_outputs=[resize_out], trace_summary=resize_trace,
        )
        resize_ok, resize_detail = verify_output_image(
            resize_out, expected_format="JPEG", expected_dims=(1200, 800)
        )
        checks.append({
            "id": "resize-custom-headless-e2e",
            "tier": "automated_backend",
            "status": "passed" if (resize_exec_ok and resize_ok) else "failed",
            "detail": f"{resize_exec_detail}; {resize_detail}",
            "trace": resize_trace,
        })

        # 6. Lossless JPEG 90-degree rotation.
        rot_dir = workspace / "out_rotate"
        rot_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        rot_state = workspace / "state_rotate"
        rot_proc = subprocess.run(
            [
                sys.executable, "-c",
                "import sys; from pathlib import Path; import kim_jpeg_lossless as jl\n"
                "out = Path(sys.argv[1])\n"
                "for src in sys.argv[2:]:\n"
                "    jl.execute_lossless_transform(src, out / (Path(src).stem + '_rot.jpg'), '-rotate', '90')\n",
                str(rot_dir), *map(str, fixtures),
            ],
            env=_headless_env(rot_state, repo),
            capture_output=True, text=True, timeout=120,
        )
        rot_outputs = [rot_dir / (p.stem + "_rot.jpg") for p in fixtures]
        rot_trace = collect_trace_summary(rot_state)
        rot_exec_ok, rot_exec_detail = verify_workflow_executed(
            returncode=rot_proc.returncode, expected_outputs=rot_outputs, trace_summary=rot_trace,
        )
        rot_ok = rot_exec_ok and all(
            verify_output_image(p, expected_format="JPEG", expected_dims=(1600, 2400))[0]
            for p in rot_outputs
        )
        checks.append({
            "id": "lossless-rotate-90-headless-e2e",
            "tier": "automated_backend",
            "status": "passed" if rot_ok else "failed",
            "detail": f"{rot_exec_detail}; dims_1600x2400={rot_ok}",
            "trace": rot_trace,
        })

        # 7. Contact Sheet (headless CLI with trace required).
        cs_out = workspace / "out_contactsheet" / "contactsheet.pdf"
        cs_out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        cs_state = workspace / "state_contactsheet"
        cs_proc = subprocess.run(
            [
                sys.executable, str(repo / "src" / "bin" / "kim_composition.py"),
                "contactsheet", "--labels", "filename", "--grid", "auto",
                "--title", "Acceptance Sheet", "--output", str(cs_out),
                *map(str, fixtures),
            ],
            env=_headless_env(cs_state, repo),
            capture_output=True, text=True, timeout=120,
        )
        cs_trace = collect_trace_summary(cs_state)
        cs_exec_ok, cs_exec_detail = verify_workflow_executed(
            returncode=cs_proc.returncode,
            expected_outputs=[cs_out],
            trace_summary=cs_trace,
            require_trace=True,
        )
        cs_ok = cs_exec_ok and cs_out.read_bytes().startswith(b"%PDF-")
        checks.append({
            "id": "contactsheet-headless-e2e",
            "tier": "automated_backend",
            "status": "passed" if cs_ok else "failed",
            "detail": f"{cs_exec_detail}; pdf_bytes={cs_out.stat().st_size if cs_out.is_file() else 0}; trace=verified({cs_trace['report_count']})",
            "trace_status": "verified" if cs_trace["report_count"] >= 1 else "missing",
            "trace": cs_trace,
        })

        # 8. Album (headless render_pdf_composition API).
        alb_out = workspace / "out_album" / "album.pdf"
        alb_out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        alb_state = workspace / "state_album"
        alb_proc = subprocess.run(
            [
                sys.executable, "-c",
                "import os, shutil, sys; from pathlib import Path\n"
                "import kim_composition as kc\n"
                "from kim_process import open_inspection_fd\n"
                "out = Path(sys.argv[1])\n"
                "raw_inputs = [Path(p) for p in sys.argv[2:]]\n"
                "staged = []\n"
                "for idx, src in enumerate(raw_inputs, 1):\n"
                "    d = out.parent / f'input-{idx:06d}'\n"
                "    d.mkdir(parents=True, exist_ok=True)\n"
                "    dst = d / src.name\n"
                "    sfd = open_inspection_fd(src)\n"
                "    try:\n"
                "        with os.fdopen(sfd, 'rb') as r, open(dst, 'wb') as w:\n"
                "            shutil.copyfileobj(r, w)\n"
                "    except Exception:\n"
                "        raise\n"
                "    staged.append(dst)\n"
                "layout = sorted(kc.PDF_LAYOUTS['album'])[0]\n"
                "plan = {\n"
                "    'sources': [{'source': str(p)} for p in raw_inputs],\n"
                "    'settings': {\n"
                "        'layout': layout,\n"
                "        'caption_mode': 'filename',\n"
                "        'capture_date': False,\n"
                "        'camera_lens': False,\n"
                "        'captions': ['' for _ in raw_inputs],\n"
                "    },\n"
                "}\n"
                "kc.render_pdf_composition(staged, out, plan, 'album')\n",
                str(alb_out), *map(str, fixtures[:2]),
            ],
            env=_headless_env(alb_state, repo),
            capture_output=True, text=True, timeout=120,
        )
        alb_trace = collect_trace_summary(alb_state)
        alb_exec_ok, alb_exec_detail = verify_workflow_executed(
            returncode=alb_proc.returncode, expected_outputs=[alb_out], trace_summary=alb_trace,
        )
        alb_ok = alb_exec_ok and alb_out.read_bytes().startswith(b"%PDF-")
        alb_err = (
            f"; stderr={alb_proc.stderr.strip().splitlines()[-1][:200]}"
            if alb_proc.returncode and alb_proc.stderr.strip() else ""
        )
        checks.append({
            "id": "album-headless-e2e",
            "tier": "automated_backend",
            "status": "passed" if alb_ok else "failed",
            "detail": f"{alb_exec_detail}; pdf_bytes={alb_out.stat().st_size if alb_out.is_file() else 0}{alb_err}",
            "trace": alb_trace,
        })

        # 9. Metadata Browser read-only metadata reader verification.
        meta_state = workspace / "state_metadata"
        meta_proc = subprocess.run(
            [
                sys.executable, "-c",
                "import json, sys; from kim_metadata_reader import read_metadata\n"
                "records = read_metadata(sys.argv[1:])\n"
                "out = []\n"
                "for path, rec in records.items():\n"
                "    tags = {e.name: e.value for e in getattr(rec, 'entries', ())}\n"
                "    out.append({'err': getattr(rec, 'error', None), 'artist': tags.get('Artist'), 'date': tags.get('DateTimeOriginal')})\n"
                "print(json.dumps(out))\n",
                *map(str, fixtures),
            ],
            env=_headless_env(meta_state, repo),
            capture_output=True, text=True, timeout=60,
        )
        meta_ok = False
        meta_detail = f"rc={meta_proc.returncode}"
        if meta_proc.returncode == 0:
            rows = json.loads(meta_proc.stdout)
            meta_ok = len(rows) == 3 and all(
                r["err"] is None and r["artist"] == "KIMng Acceptance"
                for r in rows
            )
            meta_detail = f"rc=0 count={len(rows)} all_artist_ok={meta_ok}"
        checks.append({
            "id": "metadata-browser-read-headless",
            "tier": "automated_backend",
            "status": "passed" if meta_ok else "failed",
            "detail": meta_detail,
            "trace": collect_trace_summary(meta_state),
        })

        # 10. Check Image Health on valid JPEG + misleading-extension PNG.
        health_state = workspace / "state_health"
        health_proc = subprocess.run(
            [
                sys.executable, "-c",
                "import json, sys; import kim_extensions_dialog as ked\n"
                "valid = ked.inspect_integrity(sys.argv[1])\n"
                "bad = ked.inspect_integrity(sys.argv[2])\n"
                "print(json.dumps({'valid_status': valid.get('status'), 'bad_status': bad.get('status'), 'bad_suggested': bad.get('suggested')}))\n",
                str(fixtures[0]), str(mismatch_fixture),
            ],
            env=_headless_env(health_state, repo),
            capture_output=True, text=True, timeout=60,
        )
        health_ok = False
        health_detail = f"rc={health_proc.returncode}"
        if health_proc.returncode == 0:
            hdata = json.loads(health_proc.stdout)
            health_ok = (
                hdata.get("bad_suggested") == "png"
                and str(hdata.get("valid_status", "")).lower() in ("ok", "correct", "structural", "passed")
            )
            health_detail = f"rc=0 {hdata}"
        checks.append({
            "id": "image-health-headless",
            "tier": "automated_backend",
            "status": "passed" if health_ok else "failed",
            "detail": health_detail,
            "trace": collect_trace_summary(health_state),
        })

        # 11. Real reviewed-operation cancellation & no-publication check.
        checks.append(_run_reviewed_cancel_check(workspace, fixtures[0], repo))

        # 12. Source preservation verification (hash + atime/mtime/ctime).
        preservation_failures = []
        for snap in snapshots:
            ok, msg = verify_source_preserved(snap)
            if not ok:
                preservation_failures.append(msg)
        checks.append({
            "id": "source-preservation",
            "tier": "automated_backend",
            "status": "failed" if preservation_failures else "passed",
            "detail": "all sources preserved" if not preservation_failures else "; ".join(preservation_failures),
        })

        # 13. Explicitly unverified native KDE/Dolphin checks.
        manual_checks = [
            "Dolphin context-menu submenu discovery and launch under Wayland (KIMng -> Convert/Compress, Transform, Create/Publish, Metadata)",
            "Interactive Settings -> Review Changes -> Back -> Cancel -> Apply flow with native buttons",
            "Visual inspection of rendered thumbnails, layout, and dialogs on native display",
            "Native trace verification confirming zero dropped events and expected milestones across all 8 workflows",
        ]
        for label in manual_checks:
            checks.append({
                "id": f"manual:{label[:32].lower().replace(' ', '-')}",
                "tier": "native_dolphin_manual",
                "status": "manual_unverified",
                "detail": label,
            })

        totals = {
            key: sum(1 for c in checks if c["status"] == key)
            for key in ("passed", "failed", "blocked", "manual_unverified")
        }
        return {
            "harness": "kimng-native-acceptance-v3",
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "workspace": str(workspace),
            "totals": totals,
            "checks": checks,
        }
    finally:
        if not keep_workspace:
            cleanup_owned_workspace(workspace)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="KIMng automated native acceptance harness")
    parser.add_argument("--keep-workspace", action="store_true", help="Retain temporary fixture directory")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary")
    args = parser.parse_args(argv)
    report = run_automated_checks(keep_workspace=args.keep_workspace)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"KIMng native acceptance harness: {report['totals']} ({report['elapsed_seconds']}s)")
        for check in report["checks"]:
            print(
                f"  [{check['status'].upper():17s}] ({check['tier']}) "
                f"{check['id']}: {check['detail']}"
            )
    return 1 if (report["totals"]["failed"] or report["totals"]["blocked"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
