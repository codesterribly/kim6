#!/usr/bin/env python3
"""KIMng Python-first Compression workflow controller and CLI entry point.

Owns CLI parsing, source validation, interactive settings, mandatory Review
Changes, private invocation workspace, native progress/cancellation, headless
execution, and completion reporting under one QApplication.
"""

from __future__ import annotations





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
from kim_compress_core import VerifiedCompressionSource
from kim_job import (
    completion_decision,
    completion_preferences_or_default,
    perform_completion_actions,
    show_compression_result,
)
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


    _app = QApplication.instance() or QApplication(sys.argv[:1])



    if settings_dialog is None:
        dialog = ActionDialog(
            "compress",
            files=all_files,
            preset=preset,
            resume_options=resume_options,
        )
    else:
        dialog = settings_dialog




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
    verified_sources=None,
) -> CompressionBatchResult:
    """Execute the approved plan with responsive native Qt progress and JobStatus accounting (R04, R09)."""
    if not _has_display():
        return execute_compression(
            approved_plan,
            artifact_cache,
            preset_label=preset_label,
            preset_adjusted=preset_adjusted,
         verified_sources=verified_sources)

    from PySide6.QtCore import QThread, Signal
    from PySide6.QtWidgets import QApplication
    from kim_job import (
        create_job_progress_dialog,
        BatchProgressController,
    )

    tr = _translator()
    _app = QApplication.instance() or QApplication(sys.argv[:1])
    total = len(approved_plan["entries"])


    class _CompressWorker(QThread):
        progressed = Signal(int, int, str, str)
        item_finished = Signal(object)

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
                 verified_sources=verified_sources)
                self.result_batch = batch
            except Exception as exc:
                self.fatal_error = str(exc)

    dialog = create_job_progress_dialog(
        tr("Compressing selected images…"),
        tr("Cancel"),
        0,
        max(1, total),
    )

    dialog.setWindowTitle(tr("KIMng – Compress"))
    worker = _CompressWorker(dialog)

    controller = BatchProgressController(
        dialog,
        tr("Compress Images"),
        total,
        normalize_result=lambda item: {
            "ok": item.status == "ok",
            "cancelled": item.status == "cancelled",
            "skipped": item.status == "skipped",
        },
    )

    worker.progressed.connect(
        controller.progressed
    )

    worker.item_finished.connect(
        controller.item_finished
    )

    controller.run(worker)

    if worker.fatal_error is not None:
        raise RuntimeError(worker.fatal_error)
    if worker.result_batch is None:
        raise RuntimeError("Compression execution ended without a result.")
    worker.result_batch.completion_active = dialog.completion_active
    return worker.result_batch






def run_compression_workflow(argv: list[str] | tuple[str, ...]) -> int:
    """Execute the full interactive/reviewed Compression workflow in-process."""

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


    if not all_files:
        return 0

    try:
        affix, position = load_compression_affix()
    except (OSError, ValueError) as exc:
        _show_error(tr("KIMng – Compress"), f"Cannot read KIMng Settings.\n{exc}")
        return 1

    policy = "create"
    from kim_destination import initial_derivative_destination
    from kim_settings_file import read_workflow_planning_preferences

    try:
        output_dir = initial_derivative_destination(request.output_dir)
        collision_policy = (
            read_workflow_planning_preferences()["collision_policy"]
        )
    except (OSError, ValueError) as exc:
        _show_error(tr("KIMng - Compress"), str(exc))
        return 1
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
    from kim_compress_preview import PreviewCache

    with tempfile.TemporaryDirectory(prefix="kim-compress.") as workspace_str:
        workspace = Path(workspace_str)
        os.chmod(workspace, 0o700)
        cache_dir = workspace / "compress-previews"
        artifact_dir = workspace / "compress-artifacts"
        preview_cache = None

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
                    collision_policy=collision_policy,
                )
                previous_plan = plan
            except (OSError, ValueError) as exc:
                _show_error(
                    tr("KIMng – Compress"),
                    f"Cannot prepare compression review.\n{exc}\n\nNo images were changed.",
                )
                return 1

            verified_sources = {}

            for source, inspected in (
                inspected_formats or {}
            ).items():
                token = expected_identities[source]
                coder, width, height = inspected

                verified = VerifiedCompressionSource(
                    str(Path(source).absolute()),
                    tuple(token),
                    coder,
                    width,
                    height,
                )

                verified.validate(source, token)

                verified_sources[verified.source] = verified

            if preview_cache is None:
                preview_cache = PreviewCache(
                    cache_dir,
                    artifact_directory=artifact_dir,
                    original_cache=(
                        settings_dialog.compression_original_cache
                        if settings_dialog is not None
                        else None
                    ),
                )

            preview_cache.accept_verified_sources(
                verified_sources
            )

            def replan_destination(directory, current_plan):
                return build_compression_plan(
                    policy,
                    directory,
                    affix,
                    position,
                    option_args,
                    files,
                    expected_identities=expected_identities,
                    previous_plan=current_plan,
                    inspected_formats=inspected_formats,
                    check_eligibility=True,
                    collision_policy=collision_policy,
                )

            outcome = run_compression_review(
                plan,
                sources=files, affix=affix, position=position, option_args=option_args,
                replan_destination=replan_destination,
                policy=policy,
                destination=output_dir,
                interactive=request.interactive,
                options=options,
                cache_dir=cache_dir,
                artifact_dir=artifact_dir,
                preview_cache=preview_cache,
                original_cache=(
                    settings_dialog.compression_original_cache
                    if settings_dialog is not None
                    else None
                ),
            )

            if outcome.action == "apply" and outcome.approved_plan is not None:
                approved_plan = outcome.approved_plan
                output_dir = outcome.value
                break

            if outcome.action == "back":
                if not request.interactive:
                    return 1

                output_dir = outcome.value

                if outcome.approved_plan is not None:
                    previous_plan = outcome.approved_plan

                edit_settings = True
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

        artifact_cache = (
            preview_cache.artifacts
            if preview_cache is not None
            else None
        )

        try:
            batch = _run_with_progress(
                approved_plan,
                artifact_cache,
                preset_label=request.preset_label,
                preset_adjusted=preset_adjusted,
                verified_sources=verified_sources,
            )
        except Exception as exc:
            _show_error(tr("KIMng – Compress"), f"Compression failed: {exc}")
            return 1

        preferences = completion_preferences_or_default()
        graphical = _has_display()
        active = getattr(batch, 'completion_active', None)

        outputs = tuple(dict.fromkeys(
            str(Path(item.target))
            for item in batch.results
            if item.status == "ok"
            and Path(item.target).is_absolute()
            and Path(item.target).is_file()
        ))

        decision = completion_decision(
            preferences,
            succeeded=batch.ok,
            failed=batch.failed,
            cancelled=max(batch.cancelled, int(batch.stopped)),
            skipped=batch.skipped,
            warnings=bool(batch.warnings),
            outputs=outputs,
            active=active is not False,
        )

        if batch.failed or batch.warnings:
            from dataclasses import replace

            decision = replace(
                decision,
                show_report=True,
                show_destinations=preferences.show_destinations,
                expand_details=preferences.expand_details,
            )

        if graphical:
            message = (
                f"{batch.ok} succeeded; "
                f"{batch.failed} failed; "
                f"{batch.cancelled} cancelled; "
                f"{batch.skipped} skipped."
            )

            perform_completion_actions(
                "Compress",
                decision,
                message=message,
            )

        if decision.show_report:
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
