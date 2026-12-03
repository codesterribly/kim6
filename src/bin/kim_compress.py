#!/usr/bin/env python3
"""KIMng Python-first Compression workflow controller and CLI entry point.

Owns CLI parsing, source validation, interactive settings, mandatory Review
Changes, private invocation workspace, native progress/cancellation, headless
execution, and completion reporting under one QApplication.
"""

from __future__ import annotations

import os as _startup_os
import sys as _startup_sys
import time as _startup_time

def _startup_trace(stage):
    if _startup_os.environ.get("KIMNG_STARTUP_METRICS") == "1":
        print(
            f"KIMNG_STARTUP {stage} {_startup_time.time():.6f}",
            file=_startup_sys.stderr,
            flush=True,
        )

_startup_trace("python-entry")


from dataclasses import dataclass
import gettext
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

from kim_compress_artifact import ArtifactCache, CompressionOptions
from kim_compress_core import (
    CompressionBatchResult,
    CompressionItemResult,
    CompressionRequest,
    collect_valid_sources,
    execute_compression,
    load_compression_affix,
    parse_compress_args,
)
from kim_job import JobStatus, show_compression_result
from kim_preview import (
    build_compression_plan,
    logical_absolute,
    verify_plan,
)


@dataclass(frozen=True)
class CompressionSettingsOutcome:
    """Structured in-process outcome from the native Compress settings dialog."""

    options: CompressionOptions
    approved_files: tuple[str, ...]
    expected_identities: dict[str, tuple[int, int, int, int, int]]
    preset_adjusted: bool
    inspected_formats: dict[str, tuple[str, int, int]] | None = None
    settings_dialog: object | None = None


def _translator():
    localedir = os.environ.get("TEXTDOMAINDIR") or str(
        Path(__file__).resolve().parent.parent / "locale"
    )
    return gettext.translation("kimng", localedir=localedir, fallback=True).gettext


def _has_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _show_error(title: str, message: str) -> None:
    if not _has_display():
        print(f"{title}: {message}", file=sys.stderr)
        return
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    _app = QApplication.instance() or QApplication(sys.argv[:1])
    box = QMessageBox()
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Critical)
    box.setTextFormat(Qt.PlainText)
    box.setText(message)
    box.exec()


def _check_required_tools(*, interactive: bool) -> str | None:
    required = ["magick", "identify"]
    if interactive:
        required.append("exiftool")
    missing = [tool for tool in required if shutil.which(tool) is None]
    if missing:
        return "Required tools are unavailable: " + ", ".join(missing)
    return None


def run_compression_settings(
    preset: str,
    all_files: list[str],
    *,
    resume_options: CompressionOptions | None = None,
    settings_dialog=None,
) -> CompressionSettingsOutcome | None:
    """Launch the existing native Compress settings dialog in-process (R08, R12)."""
    from PySide6.QtWidgets import QApplication, QDialog
    from kim_action_dialog import ActionDialog

    from time import perf_counter

    dialog_started = perf_counter()
    _app = QApplication.instance() or QApplication(sys.argv[:1])

    _startup_metric("QApplication initialization", dialog_started)

    construction_started = perf_counter()

    if settings_dialog is None:
        dialog = ActionDialog(
            "compress",
            files=all_files,
            preset=preset,
            resume_options=resume_options,
        )
    else:
        dialog = settings_dialog

    _startup_metric(
        "settings construction or reuse",
        construction_started,
    )

    if _startup_os.environ.get("KIMNG_STARTUP_METRICS") == "1":
        from PySide6.QtCore import QObject, QEvent

        class FirstPaintObserver(QObject):
            def __init__(self, parent):
                super().__init__(parent)
                self.seen = False

            def eventFilter(self, watched, event):
                if (
                    not self.seen
                    and event.type() == QEvent.Paint
                ):
                    self.seen = True
                    _startup_trace("settings-first-paint")
                return False

        observer = FirstPaintObserver(dialog)
        dialog.installEventFilter(observer)

    _startup_trace("settings-exec")

    if dialog.exec() != QDialog.Accepted:
        return None

    values = list(dialog.values)
    if len(values) < 7:
        raise ValueError("Compression settings dialog returned incomplete values.")

    options = CompressionOptions.from_args(
        values[0], values[1], values[2], values[3], values[4], values[5]
    )
    preset_adjusted = values[6] == "true"

    allowed = set(all_files)
    seen: set[str] = set()
    approved_files: list[str] = []
    expected_identities: dict[str, tuple[int, int, int, int, int]] = {}
    inspected_formats: dict[str, tuple[str, int, int]] = {}

    for path in list(dialog.compress_eligible):
        if path not in allowed or path in seen:
            raise ValueError("Compression settings contain an unexpected file.")
        seen.add(path)
        stamp = dialog.header_stamps.get(path)
        if not stamp:
            raise ValueError("Compression settings did not capture source identity: " + path)
        token = tuple(int(part) for part in stamp)
        if len(token) != 5:
            raise ValueError("Invalid compression source identity: " + path)
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Compression source is not an independent regular file.")
        current = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if current != token:
            raise ValueError("Image changed since compression settings: " + path)
        header = dialog.headers.get(path)
        if not header:
            raise ValueError("Missing compression inspection: " + path)

        width, height, coder, _ = header
        if (
            coder not in ("JPEG", "PNG", "WEBP", "AVIF")
            or not isinstance(width, int)
            or not isinstance(height, int)
            or width <= 0
            or height <= 0
        ):
            raise ValueError("Invalid compression inspection: " + path)

        approved_files.append(path)
        expected_identities[path] = token
        inspected_formats[path] = (coder, width, height)

    if not approved_files:
        raise ValueError("No eligible images were selected for compression.")

    return CompressionSettingsOutcome(
        options=options,
        approved_files=tuple(approved_files),
        expected_identities=expected_identities,
        preset_adjusted=preset_adjusted,
        inspected_formats=inspected_formats,
        settings_dialog=dialog,
    )


def _run_with_progress(
    approved_plan: dict,
    artifact_cache: ArtifactCache | None,
    *,
    preset_label: str,
    preset_adjusted: bool,
) -> CompressionBatchResult:
    """Execute the approved plan with responsive native Qt progress and JobStatus accounting (R04, R09)."""
    if not _has_display():
        return execute_compression(
            approved_plan,
            artifact_cache,
            preset_label=preset_label,
            preset_adjusted=preset_adjusted,
        )

    from PySide6.QtCore import Qt, QThread, Signal
    from PySide6.QtWidgets import QApplication, QProgressDialog

    tr = _translator()
    _app = QApplication.instance() or QApplication(sys.argv[:1])
    total = len(approved_plan["entries"])
    job = JobStatus(action=tr("Compress Images"), total=total)

    class _CompressWorker(QThread):
        progressed = Signal(int, int, str, str)
        item_finished = Signal(object)
        completed = Signal(object)
        failed = Signal(str)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.result_batch: CompressionBatchResult | None = None
            self.fatal_error: str | None = None

        def run(self):
            try:
                batch = execute_compression(
                    approved_plan,
                    artifact_cache,
                    progress=lambda idx, tot, src, stg: self.progressed.emit(idx, tot, src, stg),
                    on_item_done=lambda item: self.item_finished.emit(item),
                    cancelled=self.isInterruptionRequested,
                    preset_label=preset_label,
                    preset_adjusted=preset_adjusted,
                )
                self.result_batch = batch
                self.completed.emit(batch)
            except Exception as exc:
                self.fatal_error = str(exc)
                self.failed.emit(str(exc))

    class _ResponsiveProgressDialog(QProgressDialog):
        """Keep the GUI event loop responsive until the worker cleanly exits (R09)."""

        def __init__(self):
            super().__init__(
                tr("Compressing selected images…"),
                tr("Cancel"),
                0,
                max(1, total),
            )
            self._worker: _CompressWorker | None = None
            self.setWindowTitle(tr("KIMng – Compress"))
            self.setWindowModality(Qt.ApplicationModal)
            self.setMinimumDuration(0)
            self.setAutoClose(False)
            self.setAutoReset(False)

        def closeEvent(self, event):
            if self._worker is not None and self._worker.isRunning():
                event.ignore()
                self._request_cancel()
                return
            super().closeEvent(event)

        def reject(self):
            if self._worker is not None and self._worker.isRunning():
                self._request_cancel()
                return
            super().reject()

        def _request_cancel(self):
            if self._worker is not None and not job.cancelling:
                job.cancelling = True
                self.setCancelButtonText(tr("Cancelling…"))
                self.setLabelText(job.label())
                self._worker.requestInterruption()

    dialog = _ResponsiveProgressDialog()
    worker = _CompressWorker(dialog)
    dialog._worker = worker

    def on_progress(index: int, total_count: int, source: str, stage_text: str) -> None:
        job.start(source, index)
        job.stage = stage_text
        dialog.setMaximum(max(1, total_count))
        dialog.setLabelText(job.label())

    def on_item_finished(item: CompressionItemResult) -> None:
        job.finish({
            "ok": item.status == "ok",
            "cancelled": item.status == "cancelled",
            "skipped": item.status == "skipped",
        })
        dialog.setValue(len(job.results))
        dialog.setLabelText(job.label())

    def on_done(_payload=None) -> None:
        dialog.setValue(dialog.maximum())
        dialog.accept()

    worker.progressed.connect(on_progress)
    worker.item_finished.connect(on_item_finished)
    worker.completed.connect(on_done)
    worker.failed.connect(on_done)
    dialog.canceled.connect(dialog._request_cancel)

    worker.start()
    dialog.exec()
    if worker.isRunning():
        worker.requestInterruption()
        while worker.isRunning():
            _app.processEvents()
            worker.wait(50)

    if worker.fatal_error is not None:
        raise RuntimeError(worker.fatal_error)
    if worker.result_batch is None:
        raise RuntimeError("Compression execution ended without a result.")
    return worker.result_batch


_startup_trace("module-imports-complete")


def _startup_metric(stage, started):
    """Report opt-in startup timing without changing normal output."""
    if os.environ.get("KIMNG_STARTUP_METRICS") != "1":
        return

    from time import perf_counter

    print(
        f"KIMng Compression startup: {stage}: "
        f"{perf_counter() - started:.6f}s",
        file=sys.stderr,
        flush=True,
    )


def run_compression_workflow(argv: list[str] | tuple[str, ...]) -> int:
    """Execute the full interactive/reviewed Compression workflow in-process."""
    from time import perf_counter

    started = perf_counter()
    tr = _translator()

    try:
        request: CompressionRequest = parse_compress_args(argv)
    except ValueError as exc:
        _show_error(tr("KIMng – Compress"), str(exc))
        return 1

    tool_error = _check_required_tools(interactive=request.interactive)
    if tool_error is not None:
        _show_error(tr("KIMng – Compress"), tool_error)
        return 1

    _startup_metric("arguments and dependencies", started)

    collection_started = perf_counter()

    try:
        if request.interactive:
            all_files = []

            for raw in request.raw_files:
                if not raw or chr(10) in raw or chr(13) in raw:
                    raise ValueError(
                        f"Unsupported source path: {raw!r}"
                    )

                all_files.append(logical_absolute(raw))

            if len(all_files) != len(set(all_files)):
                raise ValueError(
                    "The same file was selected more than once."
                )
        else:
            all_files = collect_valid_sources(request.raw_files)
    except (OSError, ValueError) as exc:
        _show_error(tr("KIMng – Compress"), str(exc))
        return 1

    _startup_metric("source collection", collection_started)

    if not all_files:
        return 0

    try:
        affix, position = load_compression_affix()
    except (OSError, ValueError) as exc:
        _show_error(tr("KIMng – Compress"), f"Cannot read KIMng Settings.\n{exc}")
        return 1

    policy = "create"
    output_dir = request.output_dir
    files = list(all_files)
    expected_identities: dict[str, tuple[int, int, int, int, int]] | None = None
    previous_plan: dict | None = None
    inspected_formats: dict[str, tuple[str, int, int]] | None = None
    preset_adjusted = False
    edit_settings = request.interactive
    settings_dialog = None

    if not request.interactive:
        assert request.quality is not None
        options: CompressionOptions | None = CompressionOptions(
            jpeg_quality=request.quality,
            webp_quality=request.quality,
            avif_quality=request.quality,
            png_level=request.png_level,
            jpeg_scan=request.jpeg_scan,
            jpeg_optimize=request.jpeg_optimize,
        )
    else:
        options = None

    from kim_compress_review import run_compression_review

    with tempfile.TemporaryDirectory(prefix="kim-compress.") as workspace_str:
        workspace = Path(workspace_str)
        os.chmod(workspace, 0o700)
        cache_dir = workspace / "compress-previews"
        artifact_dir = workspace / "compress-artifacts"

        approved_plan: dict | None = None

        while True:
            if request.interactive and edit_settings:
                try:
                    settings_outcome = run_compression_settings(
                        request.preset,
                        all_files,
                        settings_dialog=settings_dialog,
                    )
                except (OSError, ValueError) as exc:
                    _show_error(
                        tr("KIMng – Compress"),
                        f"Cannot collect compression settings.\n{exc}\n\nNo images were changed.",
                    )
                    return 1
                if settings_outcome is None:
                    return 1
                settings_dialog = settings_outcome.settings_dialog
                options = settings_outcome.options
                files = list(settings_outcome.approved_files)
                expected_identities = settings_outcome.expected_identities
                inspected_formats = settings_outcome.inspected_formats
                preset_adjusted = settings_outcome.preset_adjusted
                edit_settings = False

            assert options is not None
            option_args = [
                str(options.jpeg_quality),
                str(options.webp_quality),
                str(options.avif_quality),
                str(options.png_level),
                options.jpeg_scan,
                "true" if options.jpeg_optimize else "false",
            ]

            try:
                plan = build_compression_plan(
                    policy,
                    output_dir,
                    affix,
                    position,
                    option_args,
                    files,
                    expected_identities=expected_identities,
                    previous_plan=previous_plan,
                    inspected_formats=inspected_formats,
                    check_eligibility=True,
                )
                previous_plan = plan
            except (OSError, ValueError) as exc:
                _show_error(
                    tr("KIMng – Compress"),
                    f"Cannot prepare compression review.\n{exc}\n\nNo images were changed.",
                )
                return 1

            outcome = run_compression_review(
                plan,
                policy=policy,
                destination=output_dir,
                interactive=request.interactive,
                options=options,
                cache_dir=cache_dir,
                artifact_dir=artifact_dir,
                original_cache=(
                    settings_dialog.compression_original_cache
                    if settings_dialog is not None
                    else None
                ),
            )

            if outcome.action == "apply" and outcome.approved_plan is not None:
                approved_plan = outcome.approved_plan
                break

            if outcome.action == "back":
                if not request.interactive:
                    return 1
                edit_settings = True
                continue

            if outcome.action == "directory":
                chosen = outcome.value
                if chosen:
                    chosen_path = Path(logical_absolute(chosen))
                    if not (chosen_path.is_dir() and os.access(chosen_path, os.W_OK | os.X_OK)):
                        _show_error(tr("KIMng – Compress"), "Invalid compression destination.")
                        return 1
                output_dir = chosen
                continue

            # Cancel or closed dialog never authorizes execution.
            return 1

        assert approved_plan is not None
        try:
            verify_plan(approved_plan)
        except (OSError, ValueError) as exc:
            _show_error(
                tr("KIMng – Compress"),
                f"Invalid compression approval: {exc}\n\nNo images were changed.",
            )
            return 1

        if output_dir:
            out_path = Path(output_dir)
            if not (out_path.is_dir() and os.access(out_path, os.W_OK | os.X_OK)):
                _show_error(
                    tr("KIMng – Compress"),
                    f"compress: output dir is inaccessible: {output_dir}",
                )
                return 1

        artifact_cache = ArtifactCache(artifact_dir) if artifact_dir.exists() else None

        try:
            batch = _run_with_progress(
                approved_plan,
                artifact_cache,
                preset_label=request.preset_label,
                preset_adjusted=preset_adjusted,
            )
        except Exception as exc:
            _show_error(tr("KIMng – Compress"), f"Compression failed: {exc}")
            return 1

        # Show a completion dialog only when actionable failures or publication
        # durability warnings require user attention. Ordinary success and
        # ordinary cancellation close progress and return directly to Dolphin.
        if batch.failed > 0 or batch.warnings:
            show_compression_result(
                ok=batch.ok,
                failed=batch.failed,
                cancelled=batch.cancelled,
                skipped=batch.skipped,
                original=batch.original_bytes,
                output=batch.output_bytes,
                measured=batch.measured,
                settings=batch.settings_summary,
                stopped=batch.stopped,
                detail_lines=batch.detail_lines(),
            )
        return 0 if batch.succeeded_all else 1


def main(argv: list[str] | None = None) -> int:
    return run_compression_workflow(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
