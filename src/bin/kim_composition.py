"""Reviewed ordered-image composition and create-only publication."""

import argparse
import os
from pathlib import Path
import re
import sys

from kim_file_copy import stage_verified_copy
from kim_destination import (
    PostPublicationDurabilityError,
    absolute,
    logical_absolute,
    publish_reviewed_derivative,
    target_snapshot,
)
from kim_process import (
    ProcessCancelled,
    checkpoint,
    identity,
    inspection_context,
    private_stage_workspace,
    run_process,
    stage,
    validate_workflow_component,
)
from kim_process import composition_stage, run_observed, trace_span
from kim_video_process import ffmpeg_video_encoders, run_ffmpeg_progress


def _valid_geometry_observation(observation, expected_identity):
    """Validate an identity-bound single-frame JPEG geometry observation."""
    return (
        isinstance(observation, dict)
        and observation.get("format") == "JPEG"
        and type(observation.get("frames")) is int
        and observation["frames"] == 1
        and type(observation.get("width")) is int
        and observation["width"] >= 1
        and type(observation.get("height")) is int
        and observation["height"] >= 1
        and not observation.get("animated_png")
        and observation.get("identity") == list(expected_identity)
    )


def _freeze_geometry_observation(raw_observation, expected_identity):
    """Return a qualified JPEG geometry record bound to expected_identity."""
    if not isinstance(raw_observation, dict):
        return None
    stamp = raw_observation.get("stamp", raw_observation.get("identity"))
    if stamp is None:
        return None
    candidate = {
        "format": raw_observation.get("format"),
        "frames": raw_observation.get("frames"),
        "width": raw_observation.get("width"),
        "height": raw_observation.get("height"),
        "animated_png": bool(raw_observation.get("animated_png")),
        "identity": list(stamp),
    }
    if not _valid_geometry_observation(candidate, expected_identity):
        return None
    candidate.pop("animated_png", None)
    return candidate


def _composition_preservation_digest(plan):
    """Hash reviewed source identities, preservation classes, and exact disclosures."""
    import hashlib
    import json

    frozen = [
        (
            entry["source"],
            entry["identity"],
            entry.get("preservation_class"),
            list(entry.get("warnings") or ()),
        )
        for entry in plan["sources"]
    ]
    return hashlib.sha256(
        json.dumps(frozen, sort_keys=True).encode("utf-8")
    ).hexdigest()


def freeze_composition(
    paths, target, *, observations=None, geometry_observations=None,
    advisories=None,
):
    """Capture ordered source identities and the exact destination."""
    from kim_review_classification import classify_preservation

    sources = []
    seen = set()

    for raw in paths:
        checkpoint()

        source = logical_absolute(raw)
        stamp = identity(source)
        key = tuple(stamp[:2])

        if key in seen:
            raise ValueError("Repeated source identity.")

        seen.add(key)

        if observations is not None:
            expected = observations.get(str(raw))

            if expected is None or list(expected) != stamp:
                raise ValueError(
                    "Source changed since inspection: " + source
                )

        atime = os.lstat(source).st_atime_ns

        if identity(source) != stamp:
            raise ValueError(
                "Source changed during review: " + source
            )

        entry = {
            "source": source,
            "identity": stamp,
            "atime_ns": atime,
        }

        if geometry_observations is not None:
            geometry = _freeze_geometry_observation(
                geometry_observations.get(str(raw)), stamp
            )
            if geometry is not None:
                entry["geometry"] = geometry

        if advisories is not None:
            raw_warnings = advisories.get(source)
            if raw_warnings is None:
                raw_warnings = advisories.get(str(raw))
            clean_warnings = [
                str(w) for w in (raw_warnings or ()) if str(w).strip()
            ]
            if clean_warnings:
                entry["warnings"] = list(dict.fromkeys(clean_warnings))
                entry["preservation_class"] = classify_preservation(
                    blocked=False, warnings=entry["warnings"]
                )

        sources.append(entry)

    if not sources:
        raise ValueError("Select at least one image.")

    target = logical_absolute(target)

    validate_workflow_component(Path(target).name)

    destination = target_snapshot(target)

    if destination["entry"] is not None:
        raise ValueError("Reviewed output already exists.")

    plan = {
        "sources": sources,
        "target": target,
        "destination": destination,
    }

    if advisories is not None:
        plan["preservation_digest"] = _composition_preservation_digest(plan)

    verify_composition(plan)

    return plan


@trace_span("review.validation", detail=False)
def verify_composition(plan):
    """Verify all sources and the exact create-only destination."""
    presentation = plan.get("settings", {}).get(
        "journey_presentation"
    )

    if presentation is not None:
        from kim_journey_html import validate_journey_sources

        validate_journey_sources(presentation)

    checkpoint()

    if not plan["sources"]:
        raise ValueError("Missing composition source inventory.")

    seen = set()

    for entry in plan["sources"]:
        checkpoint()

        source = entry["source"]

        if identity(source) != entry["identity"]:
            raise ValueError(
                "Source changed after review: " + source
            )

        if os.lstat(source).st_atime_ns != entry["atime_ns"]:
            raise ValueError(
                "Source access time changed after review: " + source
            )

        key = tuple(entry["identity"][:2])

        if key in seen:
            raise ValueError("Repeated composition source.")

        if "geometry" in entry and not _valid_geometry_observation(
            entry["geometry"], entry["identity"]
        ):
            raise ValueError(
                "Invalid or mismatched source geometry observation: " + source
            )

        if "preservation_class" in entry or entry.get("warnings"):
            from kim_review_classification import classify_preservation

            expected_class = classify_preservation(
                blocked=False, warnings=entry.get("warnings") or ()
            )
            if entry.get("preservation_class") != expected_class:
                raise ValueError(
                    "Source preservation classification disagrees with disclosures: " + source
                )

        seen.add(key)

    if (
        plan["destination"]["entry"] is not None
        or target_snapshot(plan["target"]) != plan["destination"]
    ):
        raise ValueError(
            "Destination changed after review: " + plan["target"]
        )

    if "preservation_digest" in plan and (
        plan["preservation_digest"] != _composition_preservation_digest(plan)
    ):
        raise ValueError(
            "Approved composition preservation disclosures or classification changed."
        )


def checked_tool(arguments, *, timeout=300, on_poll=None):
    """Execute an owned cancellable tool and reject failed processing."""
    checkpoint()

    options = {"timeout": timeout}
    if on_poll is not None:
        options["on_poll"] = on_poll

    result = run_process(arguments, **options)

    if result.returncode:
        raise ValueError(
            result.stderr.decode(errors="replace").strip()
            or f"{arguments[0]} failed."
        )

    checkpoint()

    return result.stdout


def prepare_composition_inputs(plan, workspace):
    """Prepare protected, verified copies in original selection order."""
    from kim_psd_source import normalize

    prepared = []
    total = len(plan["sources"])

    for index, entry in enumerate(plan["sources"], 1):
        checkpoint()

        source = Path(entry["source"])

        composition_stage(f"Preparing image {index} of {total}: {source.name}", max(0, (index) - 1), total)

        source_dir = workspace / f"input-{index:06d}"
        source_dir.mkdir(mode=0o700)

        # Keep the original filename for coders that need an extension.
        snapshot = source_dir / source.name

        stage_verified_copy(
            source,
            snapshot,
            tuple(entry["identity"][:5]),
        )

        # Preserve the legacy composition PSD color policy.
        prepared.append(
            str(normalize(
                snapshot,
                source_dir / "psd",
                rgb=True,
            ))
        )

    verify_composition(plan)

    return prepared


def publish_composition_directory(plan, output):
    """Publish a complete private directory without replacing an entry."""
    import stat

    from kim_process import (
        _open_directory_chain,
        rename_no_replace,
    )

    target = Path(plan["target"])
    output = Path(output)

    verify_composition(plan)

    physical_parent = target.parent.resolve(strict=True)

    pfd = _open_directory_chain(physical_parent)

    try:
        parent = os.fstat(pfd)

        if [parent.st_dev, parent.st_ino] != plan["destination"]["parent"]:
            raise ValueError("Destination parent changed after review.")

        stage_fd = os.open(
            output.parent.name,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            dir_fd=pfd,
        )

        try:
            root_fd = os.open(
                output.name,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=stage_fd,
            )

            try:
                root = os.fstat(root_fd)

                if root.st_uid != os.geteuid():
                    raise ValueError("Invalid gallery staging ownership.")

                # Validate and flush every staged asset before publication.
                # Only regular, non-linked files and directories are allowed.
                def flush_tree(fd):
                    for name in os.listdir(fd):
                        checkpoint()

                        info = os.stat(
                            name,
                            dir_fd=fd,
                            follow_symlinks=False,
                        )

                        if stat.S_ISDIR(info.st_mode):
                            child_fd = os.open(
                                name,
                                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                dir_fd=fd,
                            )

                            try:
                                flush_tree(child_fd)
                                os.fchmod(child_fd, 0o755)
                                os.fsync(child_fd)
                            finally:
                                os.close(child_fd)

                        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                            child_fd = os.open(
                                name,
                                os.O_RDONLY | os.O_NOFOLLOW,
                                dir_fd=fd,
                            )

                            try:
                                opened = os.fstat(child_fd)

                                if (
                                    (opened.st_dev, opened.st_ino)
                                    != (info.st_dev, info.st_ino)
                                    or opened.st_size < 1
                                ):
                                    raise ValueError(
                                        "Invalid staged gallery asset."
                                    )

                                os.fchmod(child_fd, 0o644)
                                os.fsync(child_fd)

                            finally:
                                os.close(child_fd)

                        else:
                            raise ValueError(
                                "Unsafe entry in staged gallery."
                            )

                    os.fsync(fd)

                flush_tree(root_fd)
                os.fchmod(root_fd, 0o755)
                os.fsync(root_fd)

                verify_composition(plan)

                named = os.stat(
                    output.name,
                    dir_fd=stage_fd,
                    follow_symlinks=False,
                )

                if (
                    (named.st_dev, named.st_ino)
                    != (root.st_dev, root.st_ino)
                ):
                    raise ValueError("Staged gallery directory changed.")

                checkpoint()

                rename_no_replace(
                    stage_fd,
                    output.name,
                    pfd,
                    target,
                    label="Gallery",
                )

                # The directory is now published. A subsequent
                # durability failure must not be reported as no output.
                try:
                    os.fsync(pfd)
                    os.fsync(stage_fd)
                except OSError as exc:
                    raise PostPublicationDurabilityError(
                        "Gallery published, but directory synchronization "
                        f"failed: {exc}"
                    ) from exc

            finally:
                os.close(root_fd)

        finally:
            os.close(stage_fd)

    finally:
        os.close(pfd)


def _plan_preservation_warnings(plan):
    """Return deduplicated reviewed preservation warnings from plan sources."""
    return list(dict.fromkeys(
        str(item)
        for entry in plan["sources"]
        for item in (entry.get("warnings") or ())
        if str(item).strip()
    ))


def execute_composition(
    plan, renderer, *,
    cancelled=lambda: False,
    progress=lambda *_: None,
):
    """Render and verify privately, then publish the reviewed output once."""
    target = Path(plan["target"])
    published = False
    warnings = _plan_preservation_warnings(plan)

    with inspection_context(
        cancelled=cancelled,
        progress=progress,
    ):
        verify_composition(plan)

        try:
            with private_stage_workspace(
                target.parent.resolve(strict=True),
                report_cleanup=True,
            ) as workspace:
                workspace = Path(workspace)

                inputs = prepare_composition_inputs(
                    plan, workspace
                )

                directory_output = plan.get("output_kind") == "directory"

                output = workspace / (
                    "gallery" if directory_output
                    else "output" + target.suffix
                )

                renderer(inputs, output)

                checkpoint()
                verify_composition(plan)

                # Adapt the ordered composition to the existing
                # directory-bound derivative publisher. All other
                # reviewed sources remain mandatory dependencies.
                first = plan["sources"][0]

                entry = {
                    "source": first["source"],
                    "identity": first["identity"],
                    "target": str(target),
                    "destination": plan["destination"],
                    "status": "change",
                    "publication": "create",
                }

                stage("Publishing approved output")

                try:
                    if directory_output:
                        publish_composition_directory(plan, output)
                    else:
                        publish_reviewed_derivative(
                            entry,
                            output,
                            revalidate=lambda: verify_composition(plan),
                        )
                except PostPublicationDurabilityError as exc:
                    warnings.append(str(exc))

                published = True

        except Exception as exc:
            if not published:
                raise

            warnings.append(
                "Output saved, but staging cleanup failed: " + str(exc)
            )

    return warnings


def identify_records_bytes(path, fields, *, full_decode=False):
    """Inspect a private composition resource through the shared decoder."""
    from kim_image_encoding import inspect_image_source
    from kim_process import source_token

    source = Path(path)

    result = inspect_image_source(
        source,
        source_token(source.lstat()),
        fields=fields,
        full_decode=full_decode,
        timeout=300,
    )

    if (
        result.returncode
        and source.suffix.lower() in (
            ".tga", ".icb", ".vda", ".vst"
        )
    ):
        result = inspect_image_source(
            source,
            source_token(source.lstat()),
            fields=fields,
            full_decode=full_decode,
            operand="TGA:-",
            timeout=300,
        )

    if result.returncode:
        raise ValueError(
            result.stderr.decode(
                "utf-8", errors="replace"
            ).strip()
            or "Cannot inspect composition image"
        )

    return result.stdout



def frame_geometry(path, *, verify_output=False):
    """Inspect ordered frame dimensions; fully decode completed outputs."""

    records = identify_records_bytes(path, "%m|%w|%h|%n\n", full_decode=verify_output).decode().splitlines()

    if not records:
        raise ValueError("No image frames found.")

    geometry = []

    for record in records:
        fields = record.split("|")

        if (
            len(fields) != 4
            or not re.fullmatch(r"[A-Za-z0-9]+", fields[0])
            or not all(
                re.fullmatch(r"[1-9][0-9]*", field)
                for field in fields[1:]
            )
        ):
            raise ValueError("Invalid image frame information.")

        coder, width, height, count = fields

        if verify_output and coder.upper() not in ("TIFF", "TIF"):
            raise ValueError("Unexpected output image format.")

        geometry.append((int(width), int(height)))

    return geometry


def render_tiff(inputs, output):
    """Join all input frames in order and verify every resulting page."""
    expected = []
    total = len(inputs)

    for index, path in enumerate(inputs, 1):
        composition_stage(
            f"Inspecting input frame {index} of {total}",
            index - 1,
            total,
        )
        expected.extend(frame_geometry(path))

    composition_stage(
        'Input frame inspection complete',
        total,
        total,
    )

    stage("Rendering multi-page TIFF")

    checked_tool([
        "magick",
        "--",
        *inputs,
        "-adjoin",
        str(output),
    ], timeout=1800)

    stage("Verifying multi-page TIFF")

    actual = frame_geometry(output, verify_output=True)

    if actual != expected:
        raise ValueError(
            "TIFF page count, order or dimensions do not match "
            "the approved source inventory."
        )


def composition_application():
    from PySide6.QtWidgets import QApplication
    from kim_settings_file import execution_trace_origin

    started = execution_trace_origin()
    app = QApplication.instance() or QApplication(sys.argv)

    if started is not None:
        from kim_trace_qt import install_gui_trace

        install_gui_trace(app, started)

    return app


def composition_error(message, title, exc, *, graphical):
    print(message, file=sys.stderr)
    if graphical:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.critical(None, title, str(exc))
    return 1


def graphical_session():
    return bool(
        os.environ.get("DISPLAY")
        or os.environ.get("WAYLAND_DISPLAY")
    )


def filter_headless_composition_sources(paths):
    """Exclude PDFs in-process for noninteractive CLI compositions."""
    from kim_selection import selected_images

    kept = selected_images(paths)
    return kept if kept else None


def run_composition_job(
    plan, renderer, action, *, graphical,
    determinate_encoding=False,
):
    """Present the shared native execution lifecycle for one output."""
    from kim_job import build_batch_result, present_batch_completion

    def execute(
        cancelled, progress, encoding_progress=lambda _: None,
    ):
        def render(inputs, output):
            if determinate_encoding:
                renderer(inputs, output, encoding_progress)
            else:
                renderer(inputs, output)

        result = {
            "source": plan["target"],
            "output": plan["target"],
            "ok": False,
        }

        try:
            preservation_warnings = _plan_preservation_warnings(plan)
            warnings = execute_composition(
                plan, render,
                cancelled=cancelled,
                progress=progress,
            )

            result["ok"] = True

            if warnings:
                result["warning"] = "\n".join(warnings)

            from kim_review_classification import classify_preservation

            result["preservation_class"] = classify_preservation(
                blocked=False, warnings=preservation_warnings
            )

        except ProcessCancelled as exc:
            result["cancelled"] = True
            result["error"] = str(exc)

        except Exception as exc:
            result["error"] = str(exc)
            from kim_review_classification import BLOCKED

            result["preservation_class"] = BLOCKED

        return result

    active = None

    if graphical:
        from PySide6.QtCore import QObject, QThread, Signal, Slot
        from kim_job import (
            create_job_progress_dialog,
            run_progress_worker,
        )

        class CompositionWorker(QThread):
            progressed = Signal(str, int)

            def run(self):
                import time

                last_emit = [0.0, None, None]

                def emit_progress(message, percent=-1):
                    now = time.monotonic()
                    if (
                        percent >= 0
                        and percent not in (0, 100)
                        and percent == last_emit[2]
                        and now - last_emit[0] < 0.04
                    ):
                        return
                    if (message, percent) == (last_emit[1], last_emit[2]):
                        return
                    last_emit[0] = now
                    last_emit[1] = message
                    last_emit[2] = percent
                    self.progressed.emit(message, percent)

                self.result = execute(
                    self.isInterruptionRequested,
                    emit_progress,
                    lambda value: emit_progress(
                        "Encoding MP4 slideshow", value
                    ),
                )

        progress_dialog = create_job_progress_dialog(
            action,
            "Cancel",
            0,
            0,
        )

        class ProgressPresentation(QObject):
            @Slot(str, int)
            def update(self, message, value):
                if progress_dialog.cancelling:
                    return

                progress_dialog.setLabelText(message)

                if value < 0:
                    if progress_dialog.bar.maximum() != 0:
                        progress_dialog.bar.setRange(0, 0)

                    progress_dialog.setStatusText("")
                else:
                    if (
                        progress_dialog.bar.minimum() != 0
                        or progress_dialog.bar.maximum() != 100
                    ):
                        progress_dialog.bar.setRange(0, 100)

                    progress_dialog.bar.setTextVisible(True)
                    progress_dialog.bar.setFormat("%p%")
                    progress_dialog.setValue(value)
                    progress_dialog.setStatusText(
                        "Progress for the current stage"
                    )

        presentation = ProgressPresentation(progress_dialog)
        worker = CompositionWorker(progress_dialog)
        worker.progressed.connect(presentation.update)

        run_progress_worker(progress_dialog, worker)

        active = progress_dialog.completion_active
        result = worker.result

    else:
        result = execute(
            lambda: False,
            lambda message, percent=-1: print(message, file=sys.stderr),
        )

    outputs = (plan["target"],) if result["ok"] else ()

    report = build_batch_result(
        action,
        [],
        [plan["target"]],
        [result],
    )

    if not result["ok"] and not result.get("cancelled"):
        message = result.get("error") or "Composition failed."
        print(f"{action}: {message}", file=sys.stderr)

        if graphical:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.critical(
                None, "KIMng: " + action, message
            )

    present_batch_completion(
        report,
        outputs=outputs,
        graphical=graphical,
        active=active,
    )

    if result["ok"]:
        return 0

    return 130 if result.get("cancelled") else 1


def choose_cli_target(
    requested, paths, extensions=(".tiff", ".tif")
):
    """Preserve explicit CLI naming before execution approval is frozen."""
    from kim_destination import reserve_numbered_destination
    from kim_destination import logical_absolute, physical_target_key

    path = Path(requested).expanduser().absolute()

    if path.suffix.lower() not in extensions:
        path = path.with_name(path.name + extensions[0])

    path = Path(logical_absolute(path))

    if os.path.lexists(path):
        try:
            target_identity = path.stat()
        except FileNotFoundError:
            target_identity = None

        if target_identity is not None:
            target_key = (
                target_identity.st_dev,
                target_identity.st_ino,
            )

            if any(
                tuple(identity(logical_absolute(source))[:2]) == target_key
                for source in paths
            ):
                raise ValueError(
                    "Output cannot replace a selected image."
                )

    parent_dev, parent_ino = physical_target_key(path)[:2]
    target, _ = reserve_numbered_destination(
        lambda number: (
            str(path) if number == 0
            else str(path.with_name(
                f"{path.stem}_{number}{path.suffix.lower()}"
            ))
        ),
        lambda candidate: (parent_dev, parent_ino, os.path.basename(candidate)),
        set(),
    )

    return target


# Layout values retain the established Create and Publish geometries.
# Each record is (columns, rows, cell width, cell height,
#                 page width, page height).

PDF_LAYOUTS = {
    "album": {
        "1": (1, 1, 575, 820, 595, 842),
        "2": (1, 1, 820, 575, 842, 595),
        "3": (1, 2, 380, 285, 842, 595),
        "4": (2, 1, 285, 427, 595, 842),
        "5": (2, 2, 410, 280, 842, 595),
        "6": (3, 2, 185, 277, 595, 842),
        "7": (3, 4, 270, 135, 842, 595),
        "8": (4, 4, 200, 135, 842, 595),
    },
    "print": {
        "1": (2, 2, 368, 255, 842, 595),
        "2": (1, 2, 283, 425, 842, 1191),
        "3": (1, 2, 326, 425, 842, 1191),
        "4": (1, 2, 369, 510, 842, 1191),
        "5": (1, 1, 709, 567, 842, 595),
        "6": (3, 2, 160, 300, 595, 842),
        "7": (4, 5, 110, 150, 595, 842),
    },
}


def validate_pdf_settings(operation, settings, source_count):
    """Reject invalid or incomplete reviewed PDF configuration."""
    if operation not in PDF_LAYOUTS:
        raise ValueError("Invalid PDF composition operation.")

    if settings.get("layout") not in PDF_LAYOUTS[operation]:
        raise ValueError("Invalid PDF layout.")

    if source_count < 1:
        raise ValueError("No approved images.")

    if operation == "print":
        if set(settings) != {"layout"}:
            raise ValueError("Unexpected Print configuration.")
        return

    if source_count > 200:
        raise ValueError("PDF Album supports up to 200 images.")

    if set(settings) != {
        "layout", "caption_mode", "capture_date",
        "camera_lens", "captions",
    }:
        raise ValueError("Incomplete PDF Album configuration.")

    if settings["caption_mode"] not in (
        "none", "embedded", "filename", "custom"
    ):
        raise ValueError("Invalid caption source.")

    for key in ("capture_date", "camera_lens"):
        if type(settings[key]) is not bool:
            raise ValueError("Invalid annotation setting.")

    captions = settings["captions"]

    if (
        not isinstance(captions, (list, tuple))
        or len(captions) != source_count
        or any(
            not isinstance(value, str)
            or "\0" in value
            or len(value) > 16384
            for value in captions
        )
    ):
        raise ValueError("Invalid ordered caption inventory.")


@trace_span("output.verification", detail=False)
def verify_pdf_document(path, expected_pages, width, height):
    """Fully decode the PDF and verify its exact page geometry."""
    stage("Verifying resulting PDF")

    records = identify_records_bytes(path, '%m|%w|%h|%n\n', full_decode=True).decode().splitlines()

    if len(records) != expected_pages:
        raise ValueError("PDF page count differs from the approved layout.")

    for record in records:
        fields = record.split("|")

        if (
            len(fields) != 4
            or fields[0] != "PDF"
            or fields[1] != str(width)
            or fields[2] != str(height)
            or fields[3] != str(expected_pages)
        ):
            raise ValueError(
                f"Invalid resulting PDF page geometry: "
                f"expected PDF|{width}|{height}|{expected_pages}, "
                f"got {record!r}."
            )

    if not Path(path).is_file() or Path(path).stat().st_size == 0:
        raise ValueError("Missing or empty PDF output.")


def render_annotation(
    source, output, width, height, pixels,
    background, mode, index=1, *,
    date=False, camera=False, custom="",
):
    """Render literal text through the existing Qt annotation service."""
    checked_tool([
        sys.executable,
        str(Path(__file__).with_name("kim_annotations.py")),
        str(source), str(output),
        str(width), str(height), str(pixels),
        background, mode, str(index),
        str(date).lower(), str(camera).lower(), custom,
    ])


def render_image_tile(
    pixels_source, metadata_source, output,
    width, height, *,
    background="white", fit="fit",
    label_height=0, font_pixels=12,
    mode="none", placement="below",
    index=1, date=False, camera=False, custom="",
):
    """Shared bounded image and annotation tile renderer."""
    output = Path(output)
    annotated = mode != "none" or date or camera

    photo_height = height - label_height if annotated else height

    if min(width, photo_height) < 1:
        raise ValueError("Invalid image tile geometry.")

    geometry = f"{width}x{photo_height}"

    if fit == "fill":
        geometry += "^"

    if not annotated:
        checked_tool([
            "magick", str(pixels_source),
            "-auto-orient",
            "-thumbnail", geometry,
            "-gravity", "center",
            "-background", background,
            "-extent", f"{width}x{photo_height}",
            "+set", "label",
            "PNG:" + str(output),
        ])
        return

    label = output.with_name(output.stem + ".label.png")

    render_annotation(
        metadata_source, label,
        width, label_height, font_pixels,
        background, mode, index,
        date=date, camera=camera, custom=custom,
    )

    photo_ops = [
        "(",
        str(pixels_source),
        "-auto-orient",
        "-thumbnail", geometry,
        "-gravity", "center",
        "-background", background,
        "-extent", f"{width}x{photo_height}",
        "+set", "label",
        ")",
    ]
    append_args = (
        [str(label), *photo_ops]
        if placement == "above"
        else [*photo_ops, str(label)]
    )

    checked_tool([
        "magick", *append_args,
        "-append", "+set", "label",
        "PNG:" + str(output),
    ])

    label.unlink()


def render_caption_tile(
    pixels_source, metadata_source, output,
    width, height, settings, index,
):
    """Album adapter for the shared annotation tile renderer."""
    render_image_tile(
        pixels_source, metadata_source, output,
        width, height,
        label_height=height // 3,
        font_pixels=max(8, min(14, width // 26)),
        mode=settings["caption_mode"],
        index=index,
        date=settings["capture_date"],
        camera=settings["camera_lens"],
        custom=settings["captions"][index - 1],
    )


def require_pdf_assembly(page_count):
    if page_count <= 1:
        return

    import shutil
    missing = [
        tool for tool in ("pdfunite", "pdfseparate")
        if shutil.which(tool) is None
    ]
    if missing:
        raise ValueError(
            "Multipage PDF assembly requires Poppler tools: "
            + ", ".join(missing)
        )


def assemble_pdf_pages(pages, output, width, height):
    """Merge with bounded fan-in and verify each final page independently."""
    from tempfile import TemporaryDirectory

    if not pages:
        raise ValueError("No PDF pages to assemble.")

    require_pdf_assembly(len(pages))

    with TemporaryDirectory(
        prefix=".pdf-assembly-", dir=Path(output).parent
    ) as directory:
        work = Path(directory)
        current = [Path(page) for page in pages]
        level = 0

        while len(current) > 1:
            merged = []
            for start in range(0, len(current), 32):
                checkpoint()
                group = current[start:start + 32]
                if len(group) == 1:
                    merged.append(group[0])
                    continue

                target = work / f"merge-{level}-{start:06d}.pdf"
                checked_tool([
                    "pdfunite", *map(str, group), str(target)
                ], timeout=1800)
                merged.append(target)

            current = merged
            level += 1

        result = current[0]

        if len(pages) == 1:
            verify_pdf_document(result, 1, width, height)
        else:
            split = work / "verify"
            split.mkdir()
            pattern = str(split / "page-%06d.pdf")
            # Escape percent signs in the directory portion for Poppler.
            pattern = str(split).replace("%", "%%") + "/page-%06d.pdf"

            checked_tool([
                "pdfseparate", str(result), pattern
            ], timeout=1800)

            verified_pages = sorted(split.glob("page-*.pdf"))
            if len(verified_pages) != len(pages):
                raise ValueError("Assembled PDF page count differs.")

            for index, page in enumerate(verified_pages, 1):
                checkpoint()
                composition_stage(
                    f"Verifying PDF page {index} of {len(pages)}",
                    index - 1, len(pages),
                )
                verify_pdf_document(page, 1, width, height)

        os.replace(result, output)


def render_pdf_composition(inputs, output, plan, operation):
    """Render an ordered PDF Album or Print document."""
    settings = plan["settings"]

    validate_pdf_settings(
        operation, settings, len(plan["sources"])
    )

    columns, rows, cell_width, cell_height, width, height = (
        PDF_LAYOUTS[operation][settings["layout"]]
    )

    annotated = (
        operation == "album"
        and (
            settings["caption_mode"] != "none"
            or settings["capture_date"]
            or settings["camera_lens"]
        )
    )

    frames = 0
    frame_counts = []
    total = len(inputs)

    for index, path in enumerate(inputs, 1):
        composition_stage(
            f"Inspecting input frame {index} of {total}",
            index - 1,
            total,
        )
        count = len(frame_geometry(path))
        frame_counts.append(count)

        if annotated and count != 1:
            raise ValueError(
                "Captions require single-frame source images."
            )

        frames += count

    composition_stage(
        'Input frame inspection complete',
        total,
        total,
    )

    capacity = columns * rows
    expected_pages = (frames + capacity - 1) // capacity

    if not expected_pages:
        raise ValueError("No PDF pages to render.")

    require_pdf_assembly(expected_pages)

    tiles = list(inputs)

    if annotated:
        tiles = []
        captions_dir = Path(output).parent / "captions"
        captions_dir.mkdir(mode=0o700)

        for index, source in enumerate(inputs, 1):
            checkpoint()

            entry = plan["sources"][index - 1]
            original_name = Path(entry["source"]).name

            # Shared composition preparation retains verified original
            # bytes in these private, ordered source directories.
            metadata_source = (
                Path(output).parent
                / f"input-{index:06d}"
                / original_name
            )

            if not metadata_source.is_file():
                raise ValueError(
                    "Missing protected annotation source."
                )

            composition_stage(f"Rendering album caption "
                f"{index} of {len(inputs)}", max(0, (index) - 1), len(inputs))

            tile = captions_dir / f"{index:06d}.png"

            render_caption_tile(
                source, metadata_source, tile,
                cell_width, cell_height,
                settings, index,
            )

            tiles.append(str(tile))

    from itertools import islice
    from tempfile import TemporaryDirectory

    def ordered_frames():
        for tile, count in zip(tiles, frame_counts):
            for frame in range(count):
                yield str(tile) if count == 1 else f"{tile}[{frame}]"

    frames_iter = iter(ordered_frames())

    with TemporaryDirectory(
        prefix=".pdf-pages-", dir=Path(output).parent
    ) as directory:
        pages = []

        for index in range(expected_pages):
            checkpoint()
            batch = list(islice(frames_iter, capacity))
            if not batch:
                raise ValueError("Missing PDF page inputs.")

            composition_stage(
                f"Rendering PDF page {index + 1} of {expected_pages}",
                index, expected_pages,
            )

            page = Path(directory) / f"page-{index:06d}.pdf"

            checked_tool([
                "magick", "montage",
                "-tile", f"{columns}x{rows}",
                "-geometry", f"{cell_width}x{cell_height}+5+5",
                "-page", f"{width}x{height}",
                "-density", "72",
                "-background", "white",
                "--", *batch, str(page),
            ], timeout=1800)

            pages.append(page)

        if next(frames_iter, None) is not None:
            raise ValueError("Unexpected additional PDF frames.")

        stage("Assembling PDF document")
        assemble_pdf_pages(pages, output, width, height)


def composition_selection(arguments, missing_message, *, empty_fallback=True):
    """Parse the directory-or-separator composition dispatcher convention."""
    arguments = list(arguments)
    if not arguments:
        raise ValueError(missing_message)

    starting_dir = arguments.pop(0)
    if arguments and arguments[0] == "--":
        arguments.pop(0)

    paths = [logical_absolute(path) for path in arguments]
    if not paths:
        raise ValueError(missing_message)

    if (
        (empty_fallback and not starting_dir)
        or starting_dir == "--"
        or not Path(starting_dir).is_dir()
    ):
        starting_dir = str(Path(paths[0]).parent)

    return starting_dir, paths


def run_pdf_action(operation, arguments):
    """Collect one native approved PDF plan and execute it."""
    from PySide6.QtWidgets import QDialog

    app = composition_application()

    try:
        starting_dir, paths = composition_selection(
            arguments, 'Select at least one image.',
        )

        if operation == "album":
            from kim_album_dialog import AlbumDialog

            dialog = AlbumDialog(paths)
            action = "PDF album"

        elif operation == "print":
            from kim_create_dialog import PrintLayoutDialog

            dialog = PrintLayoutDialog(
                starting_dir, paths
            )
            action = "Print PDF"

        else:
            raise ValueError("Unsupported PDF composition.")

        if dialog.exec() != QDialog.Accepted:
            return 130

        plan = dialog.approved_composition

        validate_pdf_settings(
            operation,
            plan["settings"],
            len(plan["sources"]),
        )

        verify_composition(plan)

        return run_composition_job(
            plan,
            lambda inputs, output: render_pdf_composition(
                inputs, output, plan, operation
            ),
            action,
            graphical=True,
        )

    except Exception as exc:
        return composition_error(
            f'{operation}: {exc}', 'KIMng: PDF creation', exc,
            graphical=True,
        )


CONTACT_DEFAULTS = {
    "paper": "letter",
    "orientation": "portrait",
    "grid": "auto",
    "labels": "both",
    "fit": "fit",
    "background": "white",
    "dpi": "300",
    "title": "Contact Sheet",
    "font_size": "auto",
    "label_placement": "below",
}

CONTACT_CHOICES = {
    "paper": ("letter", "a4"),
    "orientation": ("portrait", "landscape"),
    "grid": ("auto", "3x4", "4x5", "5x7"),
    "labels": (
        "number", "filename", "both", "none",
        "capture", "camera", "embedded",
    ),
    "fit": ("fit", "fill"),
    "background": ("white", "black"),
    "dpi": ("150", "300"),
    "font_size": ("auto", "small", "medium", "large"),
    "label_placement": ("above", "below"),
}


def validate_contact_settings(settings):
    if set(settings) != set(CONTACT_DEFAULTS):
        raise ValueError("Invalid Contact Sheet configuration.")

    for name, choices in CONTACT_CHOICES.items():
        if settings[name] not in choices:
            raise ValueError(
                f"Invalid Contact Sheet setting: {name}"
            )

    title = settings["title"]

    if (
        not isinstance(title, str)
        or len(title) > 150
        or any(char in title for char in "\r\n\0")
    ):
        raise ValueError("Invalid Contact Sheet heading.")

    if (
        settings["labels"] in ("capture", "camera", "embedded")
    ):
        import shutil

        if not shutil.which("exiftool"):
            raise ValueError(
                "ExifTool is required for metadata-derived captions."
            )


def contact_dimensions(settings):
    """Derive raster dimensions from verified PDF point geometry."""
    dpi = int(settings["dpi"])

    pdf_width, pdf_height = (
        (612, 792)
        if settings["paper"] == "letter"
        else (595, 842)
    )

    if settings["orientation"] == "landscape":
        pdf_width, pdf_height = pdf_height, pdf_width

    width = (pdf_width * dpi + 71) // 72
    height = (pdf_height * dpi + 71) // 72

    return width, height, pdf_width, pdf_height


def contact_input_geometry(path):
    records = identify_records_bytes(
        path,
        "%w|%h|%[orientation]\n",
    ).decode().splitlines()

    if len(records) != 1:
        raise ValueError(
            "Contact Sheet requires single-frame images."
        )

    fields = records[0].split("|")

    if (
        len(fields) != 3
        or not all(
            re.fullmatch(r"[1-9][0-9]*", value)
            for value in fields[:2]
        )
    ):
        raise ValueError("Invalid source dimensions.")

    width, height = map(int, fields[:2])

    if fields[2] in (
        "LeftTop", "RightTop",
        "RightBottom", "LeftBottom",
    ):
        width, height = height, width

    return width, height


def contact_page_plans(dimensions, settings, width, height):
    from kim_annotations import automatic_contactsheet_plan

    dpi = int(settings["dpi"])

    if settings["grid"] == "auto":
        return automatic_contactsheet_plan(
            dimensions, width, height, dpi,
            settings["labels"],
            settings["font_size"],
            settings["fit"],
        )

    columns, rows = map(int, settings["grid"].split("x"))

    tile_width = (width - dpi // 2) // columns - dpi // 10
    tile_height = (height - dpi) // rows - dpi // 5

    if min(tile_width, tile_height) < 60:
        raise ValueError("Contact Sheet cells are too small.")

    medium = max(12, min(40, dpi // 9))

    pixels = {
        "auto": min(
            dpi * 4 // (9 * columns),
            tile_height // 5,
        ),
        "small": medium * 4 // 5,
        "medium": medium,
        "large": medium * 5 // 4,
    }[settings["font_size"]]

    label_height = tile_height // 4
    pixels = max(4, min(pixels, label_height * 3 // 5))

    capacity = columns * rows

    return [
        (
            first, min(first + capacity, len(dimensions)),
            columns, rows,
            tile_width, tile_height,
            label_height, pixels,
            0, 0, 0, 0,
        )
        for first in range(0, len(dimensions), capacity)
    ]


def render_contactsheet(inputs, output, plan):
    settings = plan["settings"]
    validate_contact_settings(settings)

    width, height, pdf_width, pdf_height = (
        contact_dimensions(settings)
    )

    dpi = int(settings["dpi"])
    automatic = settings["grid"] == "auto"
    background = settings["background"]
    foreground = "white" if background == "black" else "black"

    total = len(inputs)
    dimensions = []
    workspace = Path(output).parent

    def original_snapshot(index):
        return (
            workspace
            / f"input-{index + 1:06d}"
            / Path(plan["sources"][index]["source"]).name
        )

    for index, path in enumerate(inputs):
        composition_stage(
            f"Planning contact-sheet image {index + 1} of {total}",
            index,
            total,
        )
        entry = (
            plan["sources"][index]
            if index < len(plan["sources"])
            else None
        )
        geometry = entry.get("geometry") if entry is not None else None
        if (
            geometry is not None
            and len(inputs) == len(plan["sources"])
            and Path(path) == original_snapshot(index)
            and _valid_geometry_observation(geometry, entry["identity"])
        ):
            dimensions.append((geometry["width"], geometry["height"]))
        else:
            dimensions.append(contact_input_geometry(path))

    composition_stage(
        'Contact-sheet geometry inspection complete',
        total,
        total,
    )

    pages = contact_page_plans(
        dimensions, settings, width, height
    )

    page_dir = workspace / "pages"
    tile_dir = workspace / "tiles"

    page_dir.mkdir(mode=0o700)
    tile_dir.mkdir(mode=0o700)

    page_files = []

    for page_index, geometry in enumerate(pages):
        checkpoint()

        (
            first, last, cols, rows,
            tile_width, tile_height,
            label_height, pixels,
            margin, gap, top, heading_height,
        ) = geometry

        if automatic:
            number_width = dpi * 3 // 2

            heading = page_dir / f"heading-{page_index}.png"
            number = page_dir / f"number-{page_index}.png"

            render_annotation(
                original_snapshot(0), heading,
                width - 2 * margin - number_width - gap,
                heading_height, dpi // 6,
                background, "custom",
                custom=settings["title"],
            )

            render_annotation(
                original_snapshot(0), number,
                number_width, heading_height,
                dpi * 10 // 72,
                background, "custom",
                custom=f"Page {page_index + 1} / {len(pages)}",
            )

            composition_top = top + (
                height - top - margin
                - rows * tile_height
                - (rows - 1) * gap
            ) // 2

            arguments = [
                "-size", f"{width}x{height}",
                "xc:" + background,
                "-gravity", "northwest",
                str(heading),
                "-geometry", f"+{margin}+{margin}",
                "-composite",
                str(number),
                "-geometry",
                f"+{width - margin - number_width}+{margin}",
                "-composite",
            ]

        else:
            arguments = []

        for index in range(first, last):
            checkpoint()

            composition_stage(f"Rendering contact-sheet thumbnail "
                f"{index + 1} of {len(inputs)}", max(0, (index + 1) - 1), len(inputs))

            tile = tile_dir / f"{index + 1:05d}.png"

            render_image_tile(
                inputs[index],
                original_snapshot(index),
                tile,
                tile_width, tile_height,
                background=background,
                fit=settings["fit"],
                label_height=label_height,
                font_pixels=pixels,
                mode=settings["labels"],
                placement=settings["label_placement"],
                index=index + 1,
            )

            if automatic:
                row, col = divmod(index - first, cols)
                row_count = min(cols, last - first - row * cols)

                row_width = (
                    row_count * tile_width
                    + (row_count - 1) * gap
                )

                x = (
                    (width - row_width) // 2
                    + col * (tile_width + gap)
                )

                y = composition_top + row * (tile_height + gap)

                arguments.extend([
                    str(tile),
                    "-geometry", f"+{x}+{y}",
                    "-composite",
                ])
            else:
                arguments.append(str(tile))

        page = page_dir / f"page-{page_index:04d}.png"

        composition_stage(f"Rendering contact-sheet page "
            f"{page_index + 1} of {len(pages)}", max(0, (page_index + 1) - 1), len(pages))

        if automatic:
            checked_tool([
                "magick", *arguments,
                "-units", "PixelsPerInch",
                "-density", str(dpi),
                "PNG:" + str(page),
            ])

        else:
            raw = page_dir / f"raw-{page_index:04d}.png"

            title = settings["title"].replace("%", "%%")

            if title.startswith("@"):
                title = " " + title

            checked_tool([
                "magick", "montage",
                "-font", "DejaVu-Sans",
                "-pointsize", str(pixels),
                "-background", background,
                "-fill", foreground,
                *arguments,
                "-tile", settings["grid"],
                "-geometry", f"+{dpi // 25}+{dpi // 25}",
                "-title",
                f"{title}: Page {page_index + 1} / {len(pages)}",
                "PNG:" + str(raw),
            ])

            checked_tool([
                "magick", str(raw),
                "-background", background,
                "-gravity", "north",
                "-extent", f"{width}x{height}",
                "-units", "PixelsPerInch",
                "-density", str(dpi),
                "PNG:" + str(page),
            ])

            raw.unlink()

        page_files.append(str(page))

    stage("Rendering contact-sheet PDF")

    from tempfile import TemporaryDirectory

    require_pdf_assembly(len(page_files))

    with TemporaryDirectory(
        prefix=".contact-pdf-", dir=Path(output).parent
    ) as directory:
        documents = []

        for index, image in enumerate(page_files):
            checkpoint()
            document = Path(directory) / f"page-{index:06d}.pdf"
            checked_tool([
                "magick",
                "-units", "PixelsPerInch",
                "-density", str(dpi),
                image, "PDF:" + str(document),
            ], timeout=300)
            documents.append(document)

        assemble_pdf_pages(
            documents, output, pdf_width, pdf_height
        )


def run_contactsheet_action(arguments):
    parser = argparse.ArgumentParser(
        description="KIMng Contact Sheet"
    )

    for name, default in CONTACT_DEFAULTS.items():
        parser.add_argument(
            "--" + name.replace("_", "-"),
            default=default,
        )

    parser.add_argument("--output")
    parser.add_argument("--interactive", action="store_true")
    parser.add_argument("files", nargs="+")

    args = parser.parse_args(arguments)

    settings = {
        name: getattr(args, name)
        for name in CONTACT_DEFAULTS
    }

    graphical = graphical_session()

    app = None

    try:
        paths = [logical_absolute(path) for path in args.files]

        if graphical:
            from PySide6.QtWidgets import QDialog
            from kim_contactsheet_dialog import ContactSheetDialog

            app = composition_application()

            dialog = ContactSheetDialog(paths)

            from PySide6.QtCore import QSignalBlocker

            # Prefill configuration as one update, not a succession
            # of independent preview and readiness refreshes.
            for name in CONTACT_CHOICES:
                widget = getattr(dialog, name)
                index = widget.findData(settings[name])

                if index < 0:
                    raise ValueError(
                        f"Invalid Contact Sheet setting: {name}"
                    )

                if widget.currentIndex() != index:
                    with QSignalBlocker(widget):
                        widget.setCurrentIndex(index)

            with QSignalBlocker(dialog.heading):
                dialog.heading.setText(settings["title"])

            if args.output:
                with QSignalBlocker(dialog.output):
                    dialog.output.setText(args.output)

            dialog.update_controls()
            dialog.schedule_creation_preview()

            if dialog.exec() != QDialog.Accepted:
                return 130

            plan = dialog.approved_composition

        else:
            if args.interactive or not args.output:
                raise ValueError(
                    "Contact Sheet requires a graphical review "
                    "or an explicit command-line output."
                )

            paths = filter_headless_composition_sources(paths)
            if paths is None:
                return 0

            validate_contact_settings(settings)

            plan = freeze_composition(
                paths,
                choose_cli_target(
                    args.output, paths, extensions=(".pdf",)
                ),
            )

            plan["settings"] = settings

        validate_contact_settings(plan["settings"])
        verify_composition(plan)

        return run_composition_job(
            plan,
            lambda inputs, output: render_contactsheet(
                inputs, output, plan
            ),
            "Contact sheet",
            graphical=graphical,
        )

    except Exception as exc:
        return composition_error(
            f'Contact Sheet: {exc}', 'KIMng: Contact Sheet', exc,
            graphical=app is not None,
        )


COLLAGE_LAYOUTS = ("grid", "mosaic", "hero", "filmstrip", "scattered")

COLLAGE_MAX_IMAGES = 200
COLLAGE_MAX_SPACING = 100

COLLAGE_FRAME_GEOMETRY = {
    "none": (0, 0),
    "thin": (5, 0),
    "polaroid": (14, 28),
}


def collage_slots(settings, count):
    canvas = settings["canvas"]

    if not re.fullmatch(r"[1-9][0-9]{2,3}x[1-9][0-9]{2,3}", canvas):
        raise ValueError(
            "Enter canvas dimensions as WIDTHxHEIGHT, "
            "with each dimension between 100 and 8192 pixels."
        )

    width, height = map(int, canvas.split("x"))
    gap = settings["gap"]
    layout = settings["layout"]

    if max(width, height) > 8192:
        raise ValueError(
            "Canvas dimensions cannot exceed 8192 pixels."
        )

    if not 1 <= count <= COLLAGE_MAX_IMAGES:
        raise ValueError(
            f"Select between 1 and {COLLAGE_MAX_IMAGES} images."
        )

    if not 0 <= gap <= COLLAGE_MAX_SPACING:
        raise ValueError(
            f"Spacing must be between 0 and "
            f"{COLLAGE_MAX_SPACING} pixels."
        )

    if layout not in COLLAGE_LAYOUTS:
        raise ValueError("Select a supported collage layout.")

    if settings["fit"] not in ("fit", "fill"):
        raise ValueError("Select a supported image placement.")

    if settings["frame"] not in COLLAGE_FRAME_GEOMETRY:
        raise ValueError("Select a supported image border.")

    if type(settings["shadow"]) is not bool:
        raise ValueError("Invalid drop-shadow setting.")

    if (
        not re.fullmatch(
            r"[A-Za-z0-9#(),._%+ -]{1,64}",
            settings["background"],
        )
        or ".." in settings["background"]
    ):
        raise ValueError(
            "Enter a valid background color."
        )

    if count == 1:
        layout = "grid"

    if layout == "grid":
        cols = 1
        while cols * cols * 2 < count * 3:
            cols += 1
        cols = min(cols, count)
        rows = (count + cols - 1) // cols
    elif layout == "mosaic":
        cols, rows = 2, (count + 2) // 3
    elif layout == "hero":
        cols = 1 if count <= 2 else 2
        rows = max(1, (count - 1 + cols - 1) // cols)
    else:
        cols = min(4, count)
        rows = (count + cols - 1) // cols

    border, bottom = COLLAGE_FRAME_GEOMETRY[settings["frame"]]

    slots = []

    for index in range(count):
        row, col = divmod(index, cols)

        if layout == "scattered":
            cw, ch = width // cols, height // rows
            sw = cw * 94 // 100 - gap
            sh = ch * 94 // 100 - gap
            x = width * 4 // 100 + col * cw * 87 // 100
            y = height * 5 // 100 + row * ch * 87 // 100

        elif layout in ("grid", "filmstrip"):
            sw = (width - gap * (cols + 1)) // cols
            sh = (height - gap * (rows + 1)) // rows
            x = gap + col * (sw + gap)
            y = gap + row * (sh + gap)

        elif layout == "mosaic":
            row, col = divmod(index, 3)
            ch = (height - gap * (rows + 1)) // rows
            y = gap + row * (ch + gap)

            if count - row * 3 == 1:
                x, sw, sh = gap, width - 2 * gap, ch
            elif col == 0:
                x, sw, sh = gap, (width - 3 * gap) * 2 // 3, ch
            else:
                sw = width - 3 * gap - (width - 3 * gap) * 2 // 3
                x = width - gap - sw
                sh = ch if count - row * 3 == 2 else (ch - gap) // 2
                if col == 2:
                    y += sh + gap

        else:
            if index == 0:
                x, y = gap, gap
                sw = (width - 3 * gap) * 3 // 5
                sh = height - 2 * gap
            else:
                row, col = divmod(index - 1, cols)
                cw = (width - 3 * gap) * 2 // 5
                sw = (cw - (cols - 1) * gap) // cols
                sh = (height - gap * (rows + 1)) // rows
                x = width - gap - cw + col * (sw + gap)
                y = gap + row * (sh + gap)

        if sw <= 2 * border or sh <= 2 * border + bottom:
            raise ValueError(
                f"The selected canvas cannot fit {count} images "
                "with this layout, spacing and border. "
                "Increase the canvas size, reduce spacing, "
                "change the layout or choose fewer images."
            )

        slots.append((x, y, sw, sh))

    return tuple(slots)


def freeze_collage_settings(settings, count):
    import random

    settings = dict(settings)
    settings["slots"] = collage_slots(settings, count)
    rng = random.SystemRandom()
    scattered = settings["layout"] == "scattered" and count > 1

    settings["angles"] = tuple(
        rng.randint(-15, 15) if scattered else 0
        for _ in range(count)
    )

    return settings


def verify_collage_png(path, width=None, height=None):
    records = identify_records_bytes(path, '%m|%w|%h|%n\n', full_decode=True).decode().splitlines()

    if (
        len(records) != 1
        or not re.fullmatch(
            r"PNG\|[1-9][0-9]*\|[1-9][0-9]*\|1",
            records[0],
        )
    ):
        raise ValueError(
            f"Invalid collage PNG: {records!r}"
        )

    if width is not None and height is not None:
        if records != [f"PNG|{width}|{height}|1"]:
            raise ValueError(
                f"Unexpected collage geometry: {records!r}"
            )


def render_collage(inputs, output, plan):
    settings = plan["settings"]
    slots = collage_slots(settings, len(inputs))
    angles = settings["angles"]

    if slots != tuple(settings["slots"]) or len(angles) != len(inputs):
        raise ValueError("Reviewed collage arrangement changed.")

    width, height = map(int, settings["canvas"].split("x"))
    scattered = settings["layout"] == "scattered" and len(inputs) > 1
    color = settings["background"]

    if any(
        type(a) is not int or abs(a) > 15 or (not scattered and a)
        for a in angles
    ):
        raise ValueError("Invalid reviewed rotation inventory.")

    border, bottom = COLLAGE_FRAME_GEOMETRY[settings["frame"]]

    workspace = Path(output).parent
    current = workspace / "canvas-0.png"

    checked_tool([
        "magick", "-size", settings["canvas"],
        "xc:" + color, "PNG:" + str(current),
    ])

    for index, (source, slot, angle) in enumerate(zip(inputs, slots, angles)):
        checkpoint()
        source_name = Path(
            plan["sources"][index]["source"]
        ).name

        composition_stage(
            f"Rendering collage image {index + 1} "
            f"of {len(inputs)}: {source_name}",
            index,
            len(inputs),
        )

        x, y, sw, sh = slot
        iw, ih = sw - 2 * border, sh - 2 * border - bottom
        geometry = f"{iw}x{ih}" + ("^" if settings["fit"] == "fill" else "")

        tile = workspace / f"tile-{index}.png"

        rotation = [
            "-background", "none", "-rotate", str(angle), "+repage"
        ] if scattered else []

        with open(source, "rb") as stream:
            result = run_process([
                "magick", "--", "-[0]",
                "-auto-orient", "-resize", geometry,
                "-background", color, "-gravity", "center",
                "-extent", f"{iw}x{ih}",
                "-background", "white", "-gravity", "north",
                "-extent", f"{sw}x{sh}",
                *rotation, "PNG:" + str(tile),
            ], stdin=stream, timeout=300)

        if result.returncode:
            raise ValueError(
                result.stderr.decode(errors="replace").strip()
                or "Collage tile rendering failed."
            )

        checkpoint()

        if settings["shadow"]:
            shadow = workspace / f"shadow-{index}.png"
            checked_tool([
                "magick", str(tile), "(", "+clone",
                "-background", "black", "-shadow", "45x3+3+3",
                ")", "+swap", "-background", "none",
                "-layers", "merge", "PNG:" + str(shadow),
            ])
            tile.unlink()
            tile = shadow

        next_canvas = workspace / f"canvas-{index + 1}.png"

        if scattered:
            gravity = "center"
            offset = f"{x + sw // 2 - width // 2:+d}{y + sh // 2 - height // 2:+d}"
        else:
            gravity = "northwest"
            offset = f"+{x}+{y}"

        checked_tool([
            "magick", "--", str(current), str(tile),
            "-colorspace", "sRGB",
            "-gravity", gravity, "-geometry", offset,
            "-compose", "over", "-composite",
            "PNG:" + str(next_canvas),
        ])

        current.unlink()
        tile.unlink()
        current = next_canvas

    checked_tool([
        "magick", "--", str(current), "PNG:" + str(output),
    ])

    verify_collage_png(output, width, height)


def _parse_collage_arguments(arguments):
    parser = argparse.ArgumentParser(description="KIMng Collage")
    parser.add_argument("--size")
    parser.add_argument("--tile")
    parser.add_argument("--overlap", type=int)
    parser.add_argument("--background")
    parser.add_argument("--border", type=int)
    parser.add_argument("--rotation", type=int)
    parser.add_argument("--random-rotation", type=int)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--output")
    parser.add_argument("--layout")
    parser.add_argument("--canvas")
    parser.add_argument("--fit")
    parser.add_argument("--gap", type=int)
    parser.add_argument("--frame")
    parser.add_argument("--shuffle", action="store_true")
    shadow_group = parser.add_mutually_exclusive_group()
    shadow_group.add_argument("--shadow", dest="shadow", action="store_true", default=True)
    shadow_group.add_argument("--no-shadow", dest="shadow", action="store_false")
    parser.add_argument("files", nargs="+")
    return parser.parse_args(arguments)


def _validate_legacy_collage_settings(args, count):
    import random

    size = args.size or "400x400"
    tile = args.tile or "5x4"
    overlap = 15 if args.overlap is None else args.overlap
    border = 2 if args.border is None else args.border
    random_rotation = 15 if args.random_rotation is None else args.random_rotation
    background = args.background or "grey"

    for value in (size, tile):
        if not re.fullmatch(r"[1-9][0-9]{0,8}x[1-9][0-9]{0,8}", value):
            raise ValueError("Invalid legacy collage geometry.")

    if not 0 <= overlap <= 90:
        raise ValueError("Overlap must be from 0 to 90 percent.")

    if not 0 <= border <= 50:
        raise ValueError("Border must be from 0 to 50 percent.")

    if not 0 <= random_rotation <= 180:
        raise ValueError("Random rotation must be from 0 to 180 degrees.")

    if args.rotation is not None and not -180 <= args.rotation <= 180:
        raise ValueError("Rotation must be from -180 to 180 degrees.")

    if args.seed is not None and not 0 <= args.seed <= 999999999:
        raise ValueError("Seed must be a non-negative integer.")

    if (
        "\n" in background
        or "\r" in background
        or not re.fullmatch(r"[A-Za-z0-9#(),._%+ \t-]{1,64}", background)
        or ".." in background
    ):
        raise ValueError("Invalid background color.")

    if args.rotation is not None:
        angles = tuple(args.rotation for _ in range(count))
    else:
        rng = (
            random.Random(args.seed)
            if args.seed is not None
            else random.SystemRandom()
        )
        angles = tuple(
            rng.randint(-random_rotation, random_rotation)
            for _ in range(count)
        )

    return {
        "size": size,
        "tile": tile,
        "overlap": overlap,
        "border": border,
        "background": background,
        "shadow": bool(args.shadow),
        "angles": angles,
    }


def run_collage_action(arguments):
    import random

    args = _parse_collage_arguments(arguments)
    graphical = graphical_session()
    app = None

    has_legacy_opts = any(
        value is not None
        for value in (
            args.size,
            args.tile,
            args.overlap,
            args.border,
            args.rotation,
            args.random_rotation,
            args.seed,
        )
    )
    has_modern_opts = bool(args.layout) or any(
        value is not None
        for value in (args.canvas, args.fit, args.gap, args.frame)
    )

    try:
        paths = [logical_absolute(path) for path in args.files]

        # 1. Interactive modern collage (default graphical service-menu route,
        #    or graphical modern CLI routed through settings + mandatory review).
        if not has_legacy_opts and (not has_modern_opts or graphical):
            if not graphical:
                raise ValueError(
                    "Interactive collage requires a graphical session "
                    "or explicit layout/tile options."
                )

            if args.layout and args.layout not in (
                "grid", "mosaic", "hero", "scattered", "filmstrip"
            ):
                raise ValueError("Invalid collage layout.")

            from kim_collage_dialog import collect_collage_plan

            app = composition_application()

            initial = None
            if has_modern_opts or args.background or args.output or args.shuffle or not args.shadow:
                initial = {
                    "layout": args.layout or "grid",
                    "canvas": args.canvas or "3840x2560",
                    "fit": args.fit or "fit",
                    "gap": 24 if args.gap is None else args.gap,
                    "frame": args.frame or "none",
                    "background": args.background or "white",
                    "shadow": bool(args.shadow),
                    "shuffle": bool(args.shuffle),
                    "output": args.output or "",
                }

            plan = collect_collage_plan(paths, initial=initial)
            if plan is None:
                return 130

            verify_composition(plan)

            return run_composition_job(
                plan,
                lambda inputs, output: render_collage(inputs, output, plan),
                "Collage",
                graphical=True,
            )

        # 2. Modern noninteractive CLI collage.
        if not has_legacy_opts and has_modern_opts:
            paths = filter_headless_composition_sources(paths)
            if paths is None:
                return 0

            layout = args.layout or "grid"
            if layout not in ("grid", "mosaic", "hero", "scattered", "filmstrip"):
                raise ValueError("Invalid collage layout.")

            if args.shuffle:
                random.SystemRandom().shuffle(paths)

            settings = freeze_collage_settings({
                "layout": layout,
                "canvas": args.canvas or "3840x2560",
                "fit": args.fit or "fit",
                "gap": 24 if args.gap is None else args.gap,
                "frame": args.frame or "none",
                "background": args.background or "white",
                "shadow": bool(args.shadow),
            }, len(paths))

            if not args.output:
                raise ValueError("Output path is required for noninteractive collage.")

            target = choose_cli_target(args.output, paths, extensions=(".png",))
            plan = freeze_composition(paths, target)
            plan["settings"] = settings

            return run_composition_job(
                plan,
                lambda inputs, output: render_collage(inputs, output, plan),
                "Collage",
                graphical=False,
            )

        # 3. Legacy scattered-tile collage (graphical requires mandatory Review Changes;
        #    noninteractive preserves established CLI execution policy).
        if args.layout and args.layout != "scattered":
            raise ValueError("Invalid collage layout.")

        if graphical:
            from kim_collage_dialog import review_legacy_collage_plan

            app = composition_application()

            requested = args.output or str(Path(paths[0]).parent / "collage.png")
            target = choose_cli_target(requested, paths, extensions=(".png",))

            plan = review_legacy_collage_plan(
                paths, target, args
            )

            if plan is None:
                return 130

            if len(plan["settings"]["angles"]) != len(plan["sources"]):
                raise ValueError(
                    "Incomplete reviewed rotation inventory."
                )

            verify_composition(plan)
        else:
            if not args.output:
                raise ValueError("Output path is required for noninteractive collage.")

            paths = filter_headless_composition_sources(paths)
            if paths is None:
                return 0

            settings = _validate_legacy_collage_settings(
                args, len(paths)
            )

            target = choose_cli_target(args.output, paths, extensions=(".png",))
            plan = freeze_composition(paths, target)
            plan["settings"] = settings

        return run_composition_job(
            plan,
            lambda inputs, output: render_legacy_collage(inputs, output, plan),
            "Collage",
            graphical=graphical,
        )

    except Exception as exc:
        return composition_error(
            f'Collage: {exc}', 'KIMng: Collage', exc,
            graphical=app is not None,
        )


def render_legacy_collage(inputs, output, plan):
    settings = plan["settings"]
    width = int(settings["size"].split("x")[0])
    overlap = width * settings["overlap"] // 100
    border = width * settings["border"] // 100
    angles = settings["angles"]

    if len(angles) != len(inputs):
        raise ValueError("Invalid collage rotation inventory.")

    workspace = Path(output).parent
    tiles = []

    shadow = [
        "-background", "black",
        "(", "+clone", "-shadow", "60x4+4+4", ")",
        "+swap", "-background", "none", "-flatten",
    ] if settings["shadow"] else []

    for index, (source, angle) in enumerate(zip(inputs, angles)):
        checkpoint()
        composition_stage(f"Rendering collage tile {index + 1} of {len(inputs)}", max(0, (index + 1) - 1), len(inputs))

        if type(angle) is not int or not -180 <= angle <= 180:
            raise ValueError("Invalid collage rotation.")

        tile = workspace / f"legacy-tile-{index:06d}.png"

        with open(source, "rb") as stream:
            result = run_process([
                "magick", "--", "-[0]",
                "-resize", settings["size"],
                "-bordercolor", "white",
                "-border", str(border),
                "-bordercolor", "grey60",
                "-border", "1",
                "-background", "none",
                "-rotate", str(angle),
                *shadow,
                "-depth", "8", "-quality", "95",
                "PNG:" + str(tile),
            ], stdin=stream, timeout=300)

        if result.returncode:
            raise ValueError(
                result.stderr.decode(errors="replace").strip()
                or "Legacy collage tile rendering failed."
            )

        checkpoint()
        verify_collage_png(tile)
        tiles.append(str(tile))

    stage("Rendering scattered-tile collage")

    checked_tool([
        "magick", "montage",
        "-background", settings["background"],
        "-tile", settings["tile"],
        "-geometry", f"-{overlap}-{overlap}",
        "--", *tiles,
        "PNG:" + str(output),
    ], timeout=1800)

    stage("Verifying completed collage")
    verify_collage_png(output)


def render_legacy_collage_preview(
    plan, *, cancelled=lambda: False, progress=lambda *_: None,
):
    """Render a private, bounded representative of the frozen collage."""
    import math
    import tempfile
    from copy import deepcopy

    from kim_process import private_stage_workspace

    preview = deepcopy(plan)
    settings = preview["settings"]
    count = len(preview["sources"])

    if not 1 <= count <= COLLAGE_MAX_IMAGES:
        raise ValueError("Collage preview exceeds the image limit.")

    width, height = map(int, settings["size"].split("x"))
    columns, rows = map(int, settings["tile"].split("x"))

    # Bound aggregate tile pixels, including rotation and frame
    # expansion. Retain the original tile aspect ratio.
    factor = min(
        1.0,
        384 / max(width, height),
        math.sqrt(
            (2 * 1024 * 1024)
            / max(1, count * width * height)
        ),
    )

    pw = max(1, int(width * factor))
    ph = max(1, int(height * factor))

    settings["size"] = f"{pw}x{ph}"

    # Account conservatively for borders, rotation and shadows.
    border = pw * settings["border"] // 100
    extent = pw + ph + 4 * border + 32

    # Montage can allocate a complete grid even if only a few
    # positions are occupied. Reject pathological preview grids.
    if (
        columns * extent > 16384
        or rows * extent > 16384
        or columns * rows * extent * extent > 32 * 1024**2
    ):
        raise ValueError("Collage grid exceeds the preview resource limit.")

    with inspection_context(
        cancelled=cancelled,
        progress=progress,
    ):
        verify_composition(plan)

        with private_stage_workspace(
            Path(tempfile.gettempdir()).resolve(strict=True),
            report_cleanup=True,
        ) as workspace:
            inputs = prepare_composition_inputs(plan, workspace)

            output = workspace / "representative.png"

            render_legacy_collage(
                inputs, output, preview
            )

            checkpoint()

            display = workspace / "display.png"

            checked_tool([
                "magick", "--", str(output),
                "-resize", "1280x1280>",
                "PNG:" + str(display),
            ], timeout=60)

            verify_collage_png(display)

            checkpoint()
            verify_composition(plan)

            if display.stat().st_size > 16 * 1024**2:
                raise ValueError("Collage preview exceeds its byte limit.")

            return display.read_bytes()


def validate_gallery_settings(settings, count):
    if not 1 <= count <= 200:
        raise ValueError("Select between 1 and 200 gallery images.")

    if settings["theme"] not in ("dark", "light"):
        raise ValueError("Invalid gallery theme.")

    if settings["resolution"] not in (1920, 3840):
        raise ValueError("Invalid gallery resolution.")

    if not 1 <= settings["columns"] <= 100:
        raise ValueError("Invalid gallery column count.")

    if len(settings["captions"]) != count:
        raise ValueError("Invalid gallery caption inventory.")

    for text in (
        settings["title"],
        settings["author"],
        *settings["captions"],
    ):
        if not isinstance(text, str) or "\0" in text:
            raise ValueError("Invalid gallery text.")


def gallery_image_records(path, *, full_decode=False):
    records = identify_records_bytes(path, '%m|%w|%h|%n\n', full_decode=full_decode).decode().splitlines()

    result = []

    for record in records:
        fields = record.split("|")

        if (
            len(fields) != 4
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,11}", fields[0])
            or not all(
                re.fullmatch(r"[1-9][0-9]*", value)
                for value in fields[1:]
            )
        ):
            raise ValueError("Invalid gallery image record.")

        result.append((
            fields[0],
            int(fields[1]),
            int(fields[2]),
            int(fields[3]),
        ))

    if not result:
        raise ValueError("Missing gallery image records.")

    if any(
        record[0] != result[0][0]
        or record[3] != len(result)
        for record in result
    ):
        raise ValueError("Inconsistent gallery image frame inventory.")

    return result


GALLERY_RAW_FORMATS = frozenset({
    "DNG", "CR2", "CR3", "NEF", "NRW", "ARW",
    "RAF", "ORF", "RW2", "PEF", "SRW", "RAW",
})


def gallery_asset_format(source_format, source_suffix, frame_count,
                         *, normalized_psd=False):
    """Select a browser-compatible derivative without dropping frames."""
    source_format = source_format.upper()
    suffix = source_suffix.casefold().lstrip(".")

    if normalized_psd:
        return "PNG"

    if source_format in {"JPEG", "PNG", "GIF", "WEBP"}:
        return source_format

    if frame_count != 1:
        raise ValueError(
            f"Gallery cannot safely preserve {source_format} "
            "animation or multiple images in a web-compatible output."
        )

    if (
        source_format in GALLERY_RAW_FORMATS
        or suffix.upper() in GALLERY_RAW_FORMATS
    ):
        return "JPEG"

    # PNG is a browser-compatible, lossless fallback for ordinary
    # still raster sources, including sources with transparency.
    return "PNG"


def gallery_source_problem(path, details):
    """Classify Gallery eligibility from the shared inspection result."""
    source = Path(path)

    if details.get("animated_png"):
        return "Animated PNG is not supported by Image Gallery."

    if source.suffix.lstrip(".").upper() in GALLERY_RAW_FORMATS:
        return ""

    if source.suffix.lower() in {".psd", ".psb"}:
        return ""

    try:
        gallery_asset_format(
            details["format"],
            source.suffix,
            details["frames"],
        )
    except ValueError as exc:
        return str(exc)

    return ""


def render_gallery(inputs, output, plan):
    import html
    from datetime import date

    settings = plan["settings"]
    validate_gallery_settings(settings, len(inputs))

    output = Path(output)
    output.mkdir(mode=0o700)

    images = output / "images"
    thumbs = output / "thumbs"

    images.mkdir(mode=0o700)
    thumbs.mkdir(mode=0o700)

    resources = Path(__file__).resolve().parent.parent / "gallery"

    # Both templates belong to the installed resource inventory.
    # Fail closed if installation is incomplete rather than maintain
    # a second embedded HTML/CSS/JavaScript implementation.
    first = (resources / "index.part1").read_text(encoding="utf-8")
    last = (resources / "index.part2").read_text(encoding="utf-8")

    if not first.strip() or not last.strip():
        raise ValueError("Gallery templates are missing or empty.")

    maximum = settings["resolution"]
    escape = html.escape

    presentation = settings.get("journey_presentation")

    if presentation is not None:
        from dataclasses import replace

        presentation = replace(
            presentation,
            thumbnail_assets=tuple(
                (
                    f"gallery-image-{index}",
                    f"thumbs/image_{index}.png",
                )
                for index in range(1, len(inputs) + 1)
            ),
        )

        from kim_journey_html import (
            JOURNEY_CSS,
            render_journey_sections,
            presentation_image_details,
        )

        if "</head>" not in first:
            raise ValueError(
                "Gallery template lacks its geographic stylesheet boundary."
            )

        first = first.replace(
            "</head>",
            "<style>" + JOURNEY_CSS + "</style></head>",
            1,
        )

    sections = [first]

    if settings["theme"] == "light":
        sections.append(
            '<script>document.body.classList.add("light")</script>\n'
        )

    sections.extend([
        '<div class="gallery-shell">\n',
        '<header class="gallery-header"><h1>'
        + escape(settings["title"])
        + '</h1><p>By '
        + escape(settings["author"])
        + " · "
        + date.today().strftime("%Y%m%d")
        + "</p></header>\n",
        f'<main class="gallery" style="--columns: {settings["columns"]}" '
        'aria-label="Images">\n',
    ])

    if presentation is not None:
        grid_start = sections.pop()

        sections.extend([
            render_journey_sections(presentation),
            grid_start,
        ])

    expected = {"index.html"}

    total = len(inputs)

    for index, source in enumerate(inputs, 1):
        original = Path(plan["sources"][index - 1]["source"])

        composition_stage(
            f"Rendering gallery image {index} of {total}: "
            + original.name,
            index - 1,
            total,
        )

        camera_raw = (
            original.suffix.lstrip(".").upper()
            in GALLERY_RAW_FORMATS
        )

        if camera_raw:
            # The native RAW reader selects the photographic raster,
            # rather than treating camera-specific TIFF directories
            # as independent display images.
            from PySide6.QtCore import QSize
            from PySide6.QtGui import QImage
            from kim_photo_selection import read_thumbnail

            raw_image, _ = read_thumbnail(
                str(source),
                QSize(maximum, maximum),
                allow_upscale=False,
            )

            if raw_image.isNull():
                raise ValueError(
                    "Camera RAW decoding failed: " + original.name
                )

            records = [(
                "JPEG",
                raw_image.width(),
                raw_image.height(),
                1,
            )]

        else:
            records = gallery_image_records(source)

        source_format = records[0][0]

        # PSD normalization produces a private composite. Preserve
        # the established PNG output policy for that composite.
        snapshot = (
            output.parent
            / f"input-{index:06d}"
            / original.name
        )

        normalized_psd = Path(source) != snapshot

        asset_format = gallery_asset_format(
            source_format,
            original.suffix,
            len(records),
            normalized_psd=normalized_psd,
        )
        extension = asset_format.lower()

        image_name = f"image_{index}.{extension}"
        thumb_name = f"image_{index}.png"

        image_path = images / image_name
        thumb_path = thumbs / thumb_name

        # The source here is a verified private copy or normalized
        # composite, never the selected original.
        if camera_raw:
            from kim_story_publication import _save_private_image

            from PySide6.QtCore import Qt
            from PySide6.QtGui import QPainter

            # Paint onto a fresh raster, as Photo Story does.
            # convertToFormat retains source image metadata.
            rgb = QImage(raw_image.size(), QImage.Format_RGB32)

            if rgb.isNull():
                raise ValueError(
                    "Could not allocate camera RAW display derivative"
                )

            rgb.fill(Qt.white)
            painter = QPainter(rgb)

            if not painter.isActive():
                raise ValueError(
                    "Could not prepare camera RAW display derivative"
                )

            try:
                painter.drawImage(0, 0, raw_image)
            finally:
                painter.end()

            # Reuse the verified private JPEG writer used by Photo Story.
            _save_private_image(
                rgb,
                image_path,
                "JPEG",
                "Could not create a safe camera RAW JPEG derivative",
                90,
            )

            del rgb, raw_image

        else:
            with open(source, "rb") as stream:
                result = run_process([
                    "magick", "-",
                    "-resize", f"{maximum}x{maximum}>",
                    "-strip",
                    f"{extension}:{image_path}",
                ], stdin=stream, timeout=300)

            if result.returncode:
                raise ValueError(
                    result.stderr.decode(errors="replace").strip()
                    or "Gallery image rendering failed."
                )

        checkpoint()

        rendered = gallery_image_records(
            image_path, full_decode=True
        )

        if (
            len(rendered) != len(records)
            or any(
                fmt != asset_format
                or width > maximum
                or height > maximum
                for fmt, width, height, frames in rendered
            )
        ):
            raise ValueError(
                "Gallery image failed format, dimension or frame validation."
            )

        checked_tool([
            "magick", "--",
            f"{image_path}[0]",
            "-resize", "360x360>",
            "PNG:" + str(thumb_path),
        ])

        thumbnail = gallery_image_records(
            thumb_path, full_decode=True
        )

        if (
            len(thumbnail) != 1
            or thumbnail[0][0] != "PNG"
            or thumbnail[0][1] > 360
            or thumbnail[0][2] > 360
        ):
            raise ValueError("Gallery thumbnail failed validation.")

        _, width, height, _ = thumbnail[0]

        image_url = f"images/{image_name}"
        thumb_url = f"thumbs/{thumb_name}"

        expected.update((image_url, thumb_url))

        caption = settings["captions"][index - 1]

        geographic_details = ""
        anchor = ""
        accessible_name = original.name

        if presentation is not None:
            element_id = f"gallery-image-{index}"
            anchor = f' id="{element_id}"'

            geographic_details = presentation_image_details(
                presentation, element_id
            )

            if not presentation.dataset.privacy.filenames:
                accessible_name = f"Image {index}"

        sections.append(
            f'<figure class="gallery-item"{anchor}>'
            f'<a href="{escape(image_url)}">'
            f'<img src="{escape(thumb_url)}" '
            f'width="{width}" height="{height}" '
            f'alt="{escape(accessible_name)}" '
            f'loading="lazy" decoding="async"></a>'
            f'<figcaption>{escape(caption)}</figcaption>'
            f'{geographic_details}</figure>\n'
        )

    composition_stage(
        'Gallery image rendering complete',
        total,
        total,
    )

    sections.append(last)

    index_file = output / "index.html"
    index_file.write_text("".join(sections), encoding="utf-8")

    stage("Verifying complete gallery inventory")

    actual = {
        path.relative_to(output).as_posix()
        for path in output.rglob("*")
        if path.is_file()
    }

    if actual != expected:
        raise ValueError("Gallery asset inventory differs from the plan.")

    for relative in expected:
        checkpoint()

        path = output / relative

        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_size < 1
        ):
            raise ValueError("Missing or unsafe gallery asset.")


def run_gallery_action(arguments):
    from PySide6.QtWidgets import QDialog
    from kim_create_dialog import GalleryDialog

    app = composition_application()

    try:
        starting_dir, paths = composition_selection(
            arguments, 'Select at least one gallery image.', empty_fallback=False,
        )

        dialog = GalleryDialog(starting_dir, paths)

        if dialog.exec() != QDialog.Accepted:
            return 130

        plan = dialog.approved_composition

        validate_gallery_settings(
            plan["settings"], len(plan["sources"])
        )

        verify_composition(plan)

        result = run_composition_job(
            plan,
            lambda inputs, output:
                render_gallery(inputs, output, plan),
            "Image Gallery",
            graphical=True,
        )

        if result == 0:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(
                QUrl.fromLocalFile(
                    str(Path(plan["target"]) / "index.html")
                )
            )

        return result

    except Exception as exc:
        return composition_error(
            f'Gallery: {exc}', 'KIMng: Image Gallery', exc,
            graphical=True,
        )


def gif_loop_iterations(filename, expected_frames):
    """Validate the GIF container and return total iterations."""
    with open(filename, 'rb') as stream:

        def take(length):
            data = stream.read(length)
            if len(data) != length:
                raise ValueError('Truncated GIF container')
            return data

        def byte():
            return take(1)[0]

        def skip_blocks():
            while True:
                size = byte()
                if size == 0:
                    return
                take(size)

        header = take(13)

        if header[:6] not in (b'GIF87a', b'GIF89a'):
            raise ValueError('Invalid GIF signature')

        if header[10] & 0x80:
            take(3 * (2 ** ((header[10] & 7) + 1)))

        frames = 0
        loops = None

        while True:
            marker = byte()

            if marker == 0x3B:
                if stream.read(1):
                    raise ValueError('Unexpected trailing GIF data')
                break

            if marker == 0x2C:
                descriptor = take(9)

                if descriptor[8] & 0x80:
                    take(3 * (2 ** ((descriptor[8] & 7) + 1)))

                take(1)
                skip_blocks()
                frames += 1
                continue

            if marker != 0x21:
                raise ValueError('Unexpected GIF block')

            label = byte()

            if label == 0xFF:
                identifier = take(byte())

                if identifier in (
                    b'NETSCAPE2.0',
                    b'ANIMEXTS1.0',
                ):
                    if loops is not None or frames:
                        raise ValueError('Ambiguous GIF loop extension')

                    payload = take(byte())

                    if len(payload) != 3 or payload[0] != 1:
                        raise ValueError('Invalid GIF loop extension')

                    raw = int.from_bytes(payload[1:], 'little')

                    if byte() != 0:
                        raise ValueError('Invalid GIF extension terminator')

                    # GIF stores repeat count, while ImageMagick
                    # reports total iterations. Zero means infinite.
                    loops = 0 if raw == 0 else raw + 1
                else:
                    skip_blocks()
            else:
                skip_blocks()

        if frames != expected_frames:
            raise ValueError('Unexpected GIF frame count')

        if frames < 1:
            raise ValueError('GIF contains no frames')

        return 1 if loops is None else loops


def validate_animation_settings(settings):
    if set(settings) != {
        "format", "delay", "loops", "canvas_mode",
    }:
        raise ValueError("Invalid animation configuration.")

    if settings["format"] not in ("gif", "apng"):
        raise ValueError("Invalid animation format.")

    for name in ("delay", "loops"):
        value = settings[name]

        if type(value) is not int or not 0 <= value <= 65535:
            raise ValueError(
                f"Invalid animation {name}."
            )

    if settings["canvas_mode"] not in (
        "fit", "fill", "preserve"
    ):
        raise ValueError("Invalid animation canvas mode.")

    import shutil

    if settings["format"] == "gif" and not shutil.which("ffmpeg"):
        raise ValueError(
            "GIF creation requires FFmpeg for bounded validation."
        )

    if settings["format"] == "apng":

        if settings["delay"] < 1:
            raise ValueError(
                "APNG requires a nonzero frame delay."
            )

        if not all(
            shutil.which(command)
            for command in ("ffmpeg", "ffprobe")
        ):
            raise ValueError(
                "APNG creation requires FFmpeg and FFprobe."
            )


def animation_has_apng(path):
    """Use the established protected PNG container inspector."""
    from kim_process import (
        has_apng_control_chunk,
        open_inspection_fd,
    )

    # The inspector takes ownership and closes the descriptor.
    return has_apng_control_chunk(open_inspection_fd(path))



def animation_canvas_geometry(dimensions, mode):
    """Calculate the same canvas for preview, review and execution."""
    if not dimensions:
        raise ValueError("No animation frames found.")

    if mode not in ("fit", "fill", "preserve"):
        raise ValueError("Invalid animation canvas mode.")

    if mode == "preserve":
        return (
            max(width for width, _ in dimensions),
            max(height for _, height in dimensions),
        )

    return dimensions[0]


def animation_frame_options(canvas, mode):
    width, height = canvas
    geometry = f"{width}x{height}"

    resize = {
        "fit": ["-resize", geometry],
        "fill": ["-resize", geometry + "^"],
        "preserve": [],
    }[mode]

    return [
        "-auto-orient",
        "-colorspace", "sRGB",
        *resize,
        "+repage",
        "-background", "none",
        "-gravity", "center",
        "-extent", geometry,
        "+repage",
        "-strip",
        "-depth", "8",
    ]


def gif_canvas_problem(canvas, count):
    """Limit individual decoded canvases, not aggregate frame count."""
    width, height = canvas

    if count < 1 or width < 1 or height < 1:
        return "No animation frames found."

    if max(width, height) > 8192 or width * height > 32000000:
        return (
            "GIF canvas exceeds the 8192-pixel dimension or "
            "32-million-pixel canvas limit."
        )

    return ""


def gif_source_inventory(path):
    """Inspect actual source frames and oriented canvas dimensions."""
    import struct

    records = identify_records_bytes(
        path, "%m|%w|%h|%n|%[orientation]\\n"
    ).decode().splitlines()

    geometry = []
    coders = set()

    for record in records:
        fields = record.split("|")

        if (
            len(fields) != 5
            or not all(
                re.fullmatch(r"[1-9][0-9]*", value)
                for value in fields[1:4]
            )
        ):
            raise ValueError("Invalid animation source geometry.")

        coder, width, height, count, orientation = fields

        if int(count) != len(records):
            raise ValueError("Inconsistent animation frame count.")

        width, height = int(width), int(height)

        if orientation in (
            "LeftTop", "RightTop", "RightBottom", "LeftBottom"
        ):
            width, height = height, width

        geometry.append((width, height))
        coders.add(coder)

    if not geometry or len(coders) != 1:
        raise ValueError("Invalid animation source inventory.")

    coder = next(iter(coders))

    if coder == "GIF":
        # The input is an already protected private snapshot.
        # Partial image descriptors do not define the logical canvas.
        with open(path, "rb") as stream:
            header = stream.read(13)

        if (
            len(header) != 13
            or header[:6] not in (b"GIF87a", b"GIF89a")
        ):
            raise ValueError("Invalid GIF logical canvas.")

        width, height = struct.unpack_from("<HH", header, 6)

        if not width or not height:
            raise ValueError("Invalid GIF logical canvas.")

        geometry = [(width, height)] * len(geometry)

    return coder, geometry



def verify_animation_gif(output, geometry, delay, loops):
    stage("Verifying GIF frame geometry and timing")

    records = identify_records_bytes(
        output, "%m|%w|%h|%T|%n\\n"
    ).decode().splitlines()

    expected = [
        f"GIF|{width}|{height}|{delay}|{len(geometry)}"
        for width, height in geometry
    ]

    if records != expected:
        raise ValueError(
            "GIF frame geometry, timing or frame count differs "
            "from the approved animation."
        )

    actual_loops = gif_loop_iterations(
        output, len(geometry)
    )

    if actual_loops != loops:
        raise ValueError(
            f"GIF loop verification failed: "
            f"expected {loops}, got {actual_loops}."
        )

    stage("Decoding completed GIF")

    checked_tool([
        "ffmpeg", "-hide_banner", "-v", "error",
        "-xerror", "-nostdin",
        "-ignore_loop", "1",
        "-i", str(output),
        "-f", "null", "-",
    ], timeout=1800)



def render_animation_gif(
    inputs, output, settings, *, checked_paths=(),
):
    import shutil
    from kim_gif_metadata import (
        append_animation_frame,
        write_animation_header,
    )

    inventory = []
    dimensions = []
    total_sources = len(inputs)

    for index, source in enumerate(inputs, 1):
        checkpoint()

        composition_stage(
            f"Inspecting GIF source {index} of {total_sources}",
            index - 1, total_sources,
        )

        if (
            Path(source) not in checked_paths
            and animation_has_apng(source)
        ):
            raise ValueError(
                "Animated PNG sources cannot be silently flattened."
            )

        coder, geometry = gif_source_inventory(source)

        inventory.append((source, coder, geometry))
        dimensions.extend(geometry)

    composition_stage(
        "GIF source inspection complete",
        total_sources, total_sources,
    )

    canvas = animation_canvas_geometry(
        dimensions, settings["canvas_mode"]
    )

    total_frames = len(dimensions)

    problem = gif_canvas_problem(canvas, total_frames)

    if problem:
        raise ValueError(problem)

    width, height = canvas

    frames_dir = Path(output).parent / "gif-frames"
    frames_dir.mkdir(mode=0o700)

    prepared = frames_dir / "prepared.gif"
    completed = 0

    try:
        with Path(output).open("xb") as stream:
            write_animation_header(
                stream, width, height, settings["loops"]
            )

            for source_index, (
                source, coder, geometry
            ) in enumerate(inventory, 1):

                checkpoint()

                source_dir = None

                if len(geometry) == 1:
                    frames = (Path(source),)

                else:
                    source_dir = (
                        frames_dir / f"source-{source_index:06d}"
                    )
                    source_dir.mkdir(mode=0o700)

                    # Bound temporary extraction to one source.
                    # GIF and animated WebP need disposal-aware
                    # reconstruction before frame transformation.
                    pixels = sum(w * h for w, h in geometry)

                    if coder == "GIF":
                        # PNG extraction may require up to four
                        # uncompressed bytes per pixel, plus overhead.
                        available = shutil.disk_usage(
                            source_dir
                        ).free

                        if pixels * 5 > available:
                            raise ValueError(
                                "Insufficient staging space for "
                                "animated GIF source."
                            )

                        stage(
                            f"Decoding GIF source "
                            f"{source_index} of {total_sources}: "
                            f"{len(geometry)} frames"
                        )

                        checked_tool([
                            "ffmpeg", "-hide_banner",
                            "-v", "error", "-xerror",
                            "-nostdin", "-ignore_loop", "1",
                            "-i", str(source),
                            "-fps_mode", "passthrough",
                            "-start_number", "0",
                            "-pix_fmt", "rgba",
                            str(source_dir / "frame-%08d.png"),
                        ], timeout=1800)

                    else:
                        # Keep existing non-GIF multi-frame source
                        # support, but bound this source's decoded
                        # inventory before using ImageMagick coalescing.
                        if pixels > 64000000:
                            raise ValueError(
                                "A multi-frame non-GIF source exceeds "
                                "the bounded decoding budget."
                            )

                        stage(
                            f"Preparing multi-frame source "
                            f"{source_index} of {total_sources}"
                        )

                        checked_tool([
                            "magick", "--", str(source),
                            "-coalesce",
                            "-auto-orient",
                            "+repage",
                            str(source_dir / "frame-%08d.png"),
                        ], timeout=1800)

                    frames = sorted(
                        source_dir.glob("frame-*.png")
                    )

                    if len(frames) != len(geometry):
                        raise ValueError(
                            "Decoded source frame count changed."
                        )

                try:
                    for frame in frames:
                        checkpoint()

                        composition_stage(
                            f"Preparing and encoding GIF frame "
                            f"{completed + 1} of {total_frames}",
                            completed, total_frames,
                        )

                        checked_tool([
                            "magick", "--", str(frame),
                            *animation_frame_options(
                                canvas, settings["canvas_mode"]
                            ),
                            "-colors", "256",
                            str(prepared),
                        ])

                        append_animation_frame(
                            stream,
                            prepared.read_bytes(),
                            canvas,
                            settings["delay"],
                        )

                        prepared.unlink()

                        if source_dir is not None:
                            frame.unlink()

                        completed += 1

                finally:
                    if source_dir is not None:
                        shutil.rmtree(source_dir)

            if completed != total_frames:
                raise ValueError(
                    "GIF assembly frame count changed."
                )

            stream.write(bytes((0x3b,)))

        composition_stage(
            "GIF frame assembly complete",
            completed, total_frames,
        )

        verify_animation_gif(
            output,
            [canvas] * total_frames,
            settings["delay"],
            settings["loops"],
        )

    finally:
        shutil.rmtree(frames_dir)


def animation_canvas(inputs, canvas_mode, *, checked_paths=()):
    """Retain the original APNG orientation and resource rules."""
    if not 2 <= len(inputs) <= 360:
        raise ValueError(
            "APNG requires 2 to 360 single-frame images."
        )

    dimensions = []

    total = len(inputs)

    for index, source in enumerate(inputs, 1):
        checkpoint()
        composition_stage(
            f'Inspecting APNG source {index} of {total}',
            index - 1, total,
        )

        if Path(source) not in checked_paths and animation_has_apng(source):
            raise ValueError(
                "Animated PNG cannot be used as a single still frame."
            )

        # Existing Contact Sheet geometry inspection already
        # rejects multi-frame inputs and accounts for orientation.
        dimensions.append(
            contact_input_geometry(source)
        )

    composition_stage(
        'APNG source inspection complete', total, total
    )

    width, height = animation_canvas_geometry(
        dimensions, canvas_mode
    )

    if max(width, height) > 4096:
        raise ValueError(
            "APNG canvas dimensions cannot exceed 4096 pixels."
        )

    if width * height * len(inputs) > 200000000:
        raise ValueError(
            "APNG exceeds the 200-million pixel-frame limit."
        )

    return width, height


def verify_animation_apng(
    output, width, height, frames, delay, loops,
):
    import json
    from decimal import Decimal, InvalidOperation
    from kim_process import _apng_result, open_inspection_fd

    stage("Verifying animated PNG")

    data = json.loads(checked_tool([
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-count_frames",
        "-show_entries",
        "stream=codec_name,width,height,nb_read_frames",
        "-of", "json",
        str(output),
    ]))

    streams = data.get("streams", [])

    if len(streams) != 1:
        raise ValueError("Invalid APNG stream inventory.")

    stream = streams[0]

    if (
        stream.get("codec_name") != "apng"
        or stream.get("width") != width
        or stream.get("height") != height
        or str(stream.get("nb_read_frames")) != str(frames)
    ):
        raise ValueError(
            "APNG frame count or canvas verification failed."
        )

    fd = open_inspection_fd(output)

    try:
        plays = _apng_result(
            fd, "apng-verified-plays"
        )
    finally:
        os.close(fd)

    if plays != loops:
        raise ValueError("APNG loop verification failed.")

    durations = checked_tool([
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "packet=duration_time",
        "-of", "csv=p=0",
        "-i", str(output),
    ]).decode().splitlines()

    if len(durations) != frames:
        raise ValueError(
            "APNG packet count differs from frame count."
        )

    expected_ms = delay * 10

    for duration in durations:
        if not re.fullmatch(
            r"[0-9]+(?:\.[0-9]+)?", duration
        ):
            raise ValueError(
                "Invalid APNG packet duration."
            )

        try:
            milliseconds = round(
                Decimal(duration) * 1000
            )
        except InvalidOperation as exc:
            raise ValueError(
                "Invalid APNG packet duration."
            ) from exc

        # Preserve the existing one-millisecond tolerance.
        if abs(milliseconds - expected_ms) > 1:
            raise ValueError(
                "APNG packet timing verification failed."
            )

    stage("Decoding completed APNG")

    checked_tool([
        "ffmpeg", "-hide_banner", "-v", "error",
        "-nostdin", "-i", str(output),
        "-f", "null", "-",
    ], timeout=1800)


def render_animation_apng(
    inputs, output, settings, *, checked_paths=(),
):
    canvas_mode = settings["canvas_mode"]

    width, height = animation_canvas(
        inputs, canvas_mode, checked_paths=checked_paths
    )

    frames_dir = Path(output).parent / "animation-frames"
    frames_dir.mkdir(mode=0o700)

    for index, source in enumerate(inputs):
        checkpoint()

        composition_stage(f"Preparing APNG frame {index + 1} of {len(inputs)}", max(0, (index + 1) - 1), len(inputs))

        frame = frames_dir / f"frame_{index:06d}.png"

        checked_tool([
            "magick", "--", str(source),
            *animation_frame_options(
                (width, height), canvas_mode
            ),
            "PNG32:" + str(frame),
        ])

        records = gallery_image_records(
            frame, full_decode=True
        )

        if records != [("PNG", width, height, 1)]:
            raise ValueError(
                "Prepared APNG frame failed validation."
            )

    composition_stage(
        'APNG frame preparation complete',
        len(inputs), len(inputs),
    )

    delay = settings["delay"]

    stage(
        f"Encoding animated PNG: {len(inputs)} frames"
    )

    checked_tool([
        "ffmpeg", "-hide_banner", "-v", "error",
        "-nostdin", "-y",
        "-framerate", f"100/{delay}",
        "-start_number", "0",
        "-i", str(frames_dir / "frame_%06d.png"),
        "-frames:v", str(len(inputs)),
        "-fps_mode", "passthrough",
        "-pix_fmt", "rgba",
        "-c:v", "apng",
        "-plays", str(settings["loops"]),
        "-final_delay", f"{delay // 100}.{delay % 100:02d}",
        "-f", "apng",
        str(output),
    ], timeout=1800)

    stage("Verifying animated PNG")

    verify_animation_apng(
        output, width, height, len(inputs),
        delay, settings["loops"],
    )


def render_animation(inputs, output, plan):
    settings = plan["settings"]

    validate_animation_settings(settings)

    # Check original private snapshots, independently of any
    # normalized inputs. Reuse only checks for identical paths.
    checked_paths = set()

    total = len(plan["sources"])

    for index, entry in enumerate(plan["sources"], 1):
        composition_stage(
            f'Checking animation source {index} of {total}',
            index - 1, total,
        )
        snapshot = (
            Path(output).parent
            / f"input-{index:06d}"
            / Path(entry["source"]).name
        )

        if animation_has_apng(snapshot):
            raise ValueError(
                "Animated PNG source is not supported for this operation."
            )

        checked_paths.add(snapshot)

    composition_stage(
        'Animation source checks complete', total, total
    )

    if settings["format"] == "gif":
        render_animation_gif(
            inputs, output, settings, checked_paths=checked_paths
        )
    else:
        render_animation_apng(
            inputs, output, settings, checked_paths=checked_paths
        )


def run_animation_action(arguments):
    parser = argparse.ArgumentParser(
        description="KIMng Animated Image"
    )

    parser.add_argument(
        "--format", choices=("gif", "apng"), default="gif"
    )

    parser.add_argument(
        "--canvas-mode",
        choices=("fit", "fill", "preserve"),
        default="fit",
    )

    parser.add_argument("--delay", type=int)
    parser.add_argument("--loop", type=int)
    parser.add_argument("--output")
    parser.add_argument("files", nargs="+")

    args = parser.parse_args(arguments)

    settings = {
        "format": args.format,
        "delay": 100 if args.delay is None else args.delay,
        "loops": 0 if args.loop is None else args.loop,
        "canvas_mode": args.canvas_mode,
    }

    graphical = graphical_session()

    complete = (
        args.delay is not None
        and args.loop is not None
        and bool(args.output)
    )

    app = None

    try:
        validate_animation_settings(settings)

        paths = [logical_absolute(path) for path in args.files]

        if graphical:
            from PySide6.QtWidgets import QDialog
            from kim_create_dialog import AnimatedImageDialog

            app = composition_application()

            dialog = AnimatedImageDialog(
                str(Path(paths[0]).parent),
                paths,
                output=args.output or "",
                delay=settings["delay"],
                loops=settings["loops"],
                animation_format=settings["format"],
                canvas_mode=settings["canvas_mode"],
            )

            if dialog.exec() != QDialog.Accepted:
                return 130

            plan = dialog.approved_composition

        else:
            if not complete:
                raise ValueError(
                    "Headless animation requires --delay, "
                    "--loop and --output."
                )

            paths = filter_headless_composition_sources(paths)
            if paths is None:
                return 0

            extension = (
                ".gif" if args.format == "gif" else ".png"
            )

            if Path(args.output).suffix.lower() != extension:
                raise ValueError(
                    f"Animation output must end in {extension}."
                )

            plan = freeze_composition(
                paths,
                choose_cli_target(
                    args.output,
                    paths,
                    extensions=(extension,),
                ),
            )

            plan["settings"] = settings

        validate_animation_settings(plan["settings"])

        verify_composition(plan)

        return run_composition_job(
            plan,
            lambda inputs, output:
                render_animation(inputs, output, plan),
            "Animated image",
            graphical=graphical,
        )

    except Exception as exc:
        return composition_error(
            f'Animation: {exc}', 'KIMng: Animation', exc,
            graphical=app is not None,
        )


SLIDESHOW_BACKGROUNDS = (
    "black", "white", "gray", "grey", "navy", "red",
    "green", "blue", "yellow", "orange", "purple",
)

SLIDESHOW_BLOCKED_SUFFIXES = frozenset({
    ".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf",
    ".orf", ".rw2", ".psb", ".pdf", ".svg", ".svgz",
    ".exr", ".hdr",
})


def validate_slideshow_settings(settings, count):
    seconds = settings["seconds"]
    fps = settings["fps"]
    size = settings["size"]
    background = settings["background"]

    if type(seconds) is not int or not 1 <= seconds <= 30:
        raise ValueError("Slide duration must be 1 to 30 seconds.")

    if type(fps) is not int or not 1 <= fps <= 30:
        raise ValueError("Frame rate must be 1 to 30 FPS.")

    if not re.fullmatch(r"[0-9]{2,4}x[0-9]{2,4}", size):
        raise ValueError("Slideshow size must be WIDTHxHEIGHT.")

    width, height = map(int, size.split("x"))

    if (
        not 160 <= width <= 1920
        or not 120 <= height <= 1080
        or width % 2
        or height % 2
        or width * height > 2073600
    ):
        raise ValueError(
            "Slideshow dimensions must be even and within "
            "the supported 1080p limits."
        )

    if (
        background not in SLIDESHOW_BACKGROUNDS
        and not re.fullmatch(r"#[0-9A-Fa-f]{6}", background)
    ):
        raise ValueError("Invalid slideshow background color.")

    if not 1 <= count <= 200:
        raise ValueError("Select between 1 and 200 images.")

    duration = seconds * count

    if duration > 600 or duration * fps > 18000:
        raise ValueError(
            "Slideshow exceeds the duration or frame-count limit."
        )

    return width, height, duration


def slideshow_color_profiles():
    def select(candidates, label):
        for candidate in candidates:
            path = Path(candidate)

            if path.is_file() and path.stat().st_size:
                return str(path)

        raise ValueError(
            f"An installed {label} ICC profile is required."
        )

    srgb = select((
        "/usr/share/color/icc/sRGB.icc",
        "/usr/share/color/icc/ghostscript/srgb.icc",
        "/usr/share/color/icc/colord/sRGB.icc",
        "/usr/share/color/icc/sRGB-v2-micro.icc",
    ), "sRGB")

    rec709 = select((
        "/usr/share/color/icc/colord/Rec709.icc",
        "/usr/share/color/icc/Rec709.icc",
        "/usr/share/color/icc/Rec709-v4.icc",
        "/usr/share/color/icc/Rec709-v2-micro.icc",
    ), "Rec. 709")

    return srgb, rec709


def slideshow_dependencies():
    import shutil

    for command in (
        "magick", "exiftool", "ffmpeg", "ffprobe",
    ):
        if not shutil.which(command):
            raise ValueError(
                f"Slideshow creation requires {command}."
            )

    if "libx264" not in ffmpeg_video_encoders():
        raise ValueError(
            "FFmpeg libx264 is required for H.264 encoding."
        )

    return slideshow_color_profiles()


def slideshow_source_record(source, *, apng_checked=False):
    """Inspect the private snapshot, never the selected original."""
    import base64
    import json

    if not apng_checked and animation_has_apng(source):
        raise ValueError(
            "Animated PNG cannot be flattened into a slideshow frame."
        )

    records = identify_records_bytes(source, '%m|%w|%h|%[orientation]|%[colorspace]|%n\n', full_decode=True).decode().splitlines()

    if len(records) != 1:
        raise ValueError(
            "Slideshow requires unambiguous single-frame images."
        )

    fields = records[0].split("|")

    if (
        len(fields) != 6
        or not re.fullmatch(r"[A-Za-z0-9]+", fields[0])
        or not all(
            re.fullmatch(r"[1-9][0-9]*", value)
            for value in fields[1:3]
        )
        or fields[5] != "1"
    ):
        raise ValueError("Invalid slideshow image record.")

    # Preserve the existing ExifTool ICC inspection and reject
    # unprofiled CMYK instead of assigning an arbitrary RGB profile.
    payload = json.loads(checked_tool([
        "exiftool", "-j", "-b", "-f", "-a", "-G1:4",
        "-ICC_Profile", "--", str(source),
    ]))

    if len(payload) != 1 or not isinstance(payload[0], dict):
        raise ValueError("Invalid ICC inspection result.")

    profiles = []

    for key, value in payload[0].items():
        if not key.endswith("ICC_Profile"):
            continue

        if value == "-":
            continue

        if (
            not isinstance(value, str)
            or not value.startswith("base64:")
        ):
            raise ValueError("Invalid embedded ICC profile.")

        try:
            profile = base64.b64decode(
                value[7:], validate=True
            )
        except ValueError as exc:
            raise ValueError(
                "Invalid embedded ICC profile."
            ) from exc

        if not profile:
            raise ValueError("Empty embedded ICC profile.")

        profiles.append(profile)

    if "cmyk" in fields[4].lower() and not profiles:
        raise ValueError(
            "CMYK slideshow input requires an embedded ICC profile."
        )

    if len(set(profiles)) > 1:
        raise ValueError("Conflicting embedded ICC profiles.")

    return fields


def verify_slideshow(output, settings, count):
    import json
    from decimal import Decimal
    from fractions import Fraction

    width, height, duration = validate_slideshow_settings(
        settings, count
    )

    fps = settings["fps"]

    stage("Verifying slideshow container and streams")

    data = json.loads(checked_tool([
        "ffprobe", "-v", "error", "-count_frames",
        "-show_entries",
        (
            "stream=codec_type,codec_name,width,height,"
            "pix_fmt,r_frame_rate,nb_read_frames,"
            "color_primaries,color_transfer,color_space:"
            "format=format_name,duration"
        ),
        "-of", "json", str(output),
    ], timeout=1800))

    streams = data.get("streams", [])

    if len(streams) != 1:
        raise ValueError(
            "Slideshow must contain exactly one video stream."
        )

    video = streams[0]

    if (
        video.get("codec_type") != "video"
        or video.get("codec_name") != "h264"
        or video.get("width") != width
        or video.get("height") != height
        or video.get("pix_fmt") != "yuv420p"
        or Fraction(video.get("r_frame_rate", "0")) != fps
        or str(video.get("nb_read_frames")) != str(duration * fps)
    ):
        raise ValueError(
            "Slideshow codec, geometry, frame rate or frame count "
            "failed verification."
        )

    if any(
        video.get(key) != "bt709"
        for key in (
            "color_primaries",
            "color_transfer",
            "color_space",
        )
    ):
        raise ValueError("Slideshow BT.709 color validation failed.")

    container = data.get("format", {})

    if "mp4" not in container.get("format_name", "").split(","):
        raise ValueError("Invalid slideshow output container.")

    value = container.get("duration", "")

    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError("Invalid slideshow duration.")

    if abs(Decimal(value) - duration) > Decimal(1) / fps:
        raise ValueError("Slideshow duration failed verification.")

    stage("Decoding completed slideshow")

    checked_tool([
        "ffmpeg", "-hide_banner", "-v", "error",
        "-xerror", "-nostdin",
        "-i", str(output),
        "-map", "0:v:0",
        "-an", "-f", "null", "-",
    ], timeout=1800)


def render_slideshow(
    inputs, output, plan, encoding_progress=lambda _: None,
):
    settings = plan["settings"]

    width, height, duration = validate_slideshow_settings(
        settings, len(inputs)
    )

    srgb, rec709 = slideshow_dependencies()

    geometry = f"{width}x{height}"
    workspace = Path(output).parent
    frame_paths = []

    for index, source in enumerate(inputs, 1):
        checkpoint()

        original = Path(
            plan["sources"][index - 1]["source"]
        )

        if original.suffix.lower() in SLIDESHOW_BLOCKED_SUFFIXES:
            raise ValueError(
                "Unsupported layered, RAW, vector or HDR input: "
                + original.name
            )

        snapshot = (
            workspace
            / f"input-{index:06d}"
            / original.name
        )

        if animation_has_apng(snapshot):
            raise ValueError(
                "Animated PNG cannot be flattened into a slideshow."
            )

        composition_stage(
            f"Preparing slideshow image {index} of {len(inputs)}: "
            + original.name,
            index - 1,
            len(inputs),
        )

        slideshow_source_record(
            source,
            apng_checked=Path(source) == snapshot,
        )

        frame = workspace / f"slide_{index:04d}.png"

        # Retain the established source -> sRGB -> Rec. 709
        # color conversion and original framing operations.
        checked_tool([
            "magick", "--", str(source),
            "-auto-orient",
            "-profile", srgb,
            "-profile", rec709,
            "-resize", geometry + ">",
            "-background", settings["background"],
            "-gravity", "center",
            "-extent", geometry,
            "PNG:" + str(frame),
        ])

        verify_collage_png(frame, width, height)
        frame_paths.append(str(frame))

    composition_stage(
        'Slideshow image preparation complete',
        len(inputs),
        len(inputs),
    )

    checkpoint()

    fps = settings["fps"]
    seconds = settings["seconds"]

    arguments = [
        "ffmpeg", "-hide_banner", "-v", "error",
        "-nostdin", "-n",
    ]

    filters = []

    for index, frame in enumerate(frame_paths):
        arguments.extend([
            "-loop", "1",
            "-framerate", str(fps),
            "-t", str(seconds),
            "-f", "image2",
            "-pattern_type", "none",
            "-i", frame,
        ])

        filters.append(
            f"[{index}:v]setsar=1,"
            f"setpts=PTS-STARTPTS[v{index}];"
        )

    filters.append(
        "".join(
            f"[v{index}]"
            for index in range(len(frame_paths))
        )
        + f"concat=n={len(frame_paths)}:v=1:a=0[vout]"
    )

    arguments.extend([
        "-filter_complex", "".join(filters),
        "-map", "[vout]",
        "-an", "-sn", "-dn",
        "-fps_mode", "cfr",
        "-r", str(fps),
        "-t", str(duration),
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-color_primaries", "bt709",
        "-color_trc", "bt709",
        "-colorspace", "bt709",
        "-x264-params",
        "colorprim=bt709:transfer=bt709:colormatrix=bt709",
        "-movflags", "+faststart",
        "-f", "mp4",
        str(output),
    ])

    stage("Encoding MP4 slideshow")

    run_ffmpeg_progress(
        arguments, output, duration, encoding_progress
    )

    verify_slideshow(
        output, settings, len(inputs)
    )


def _slideshow_order(paths):
    """Preserve the established GNU version-order CLI contract."""
    import subprocess

    records = []

    for path in paths:
        raw = os.fsencode(path)

        name = os.fsencode(Path(path).name)
        name = name.replace(b"%", b"%25").replace(b"\t", b"%09")

        records.append(name + b"\t" + raw)

    result = run_observed(
        ["sort", "-z", "-t", "\t", "-k1,1V", "-k2,2V"],
        input=b"\0".join(records) + b"\0",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=dict(os.environ, LC_ALL="C"),
        check=True,
        timeout=10,
    )

    ordered = [
        os.fsdecode(record.split(b"\t", 1)[1])
        for record in result.stdout.split(b"\0")
        if record
    ]

    if len(ordered) != len(paths):
        raise ValueError("Incomplete slideshow ordering.")

    return ordered


def _default_slideshow_target(first_source):
    from kim_destination import reserve_numbered_destination
    from kim_destination import physical_target_key, split_name

    source = Path(first_source)
    stem, _ = split_name(source.name)
    position = os.environ.get("NAME_AFFIX_POSITION", "suffix")
    if position not in ("prefix", "suffix"):
        position = "suffix"

    base = (
        f"slideshow_{stem}"
        if position == "prefix"
        else f"{stem}_slideshow"
    )

    parent_dev, parent_ino = physical_target_key(source.parent / f"{base}.mp4")[:2]
    target, _ = reserve_numbered_destination(
        lambda number: str(
            source.parent / (
                f"{base}.mp4" if number == 0 else f"{base}_{number}.mp4"
            )
        ),
        lambda candidate: (parent_dev, parent_ino, os.path.basename(candidate)),
        set(),
    )
    return target


def _validate_explicit_slideshow_output(
    requested, paths, *, require_unoccupied=True
):
    if Path(requested).suffix.lower() != ".mp4":
        raise ValueError("Slideshow output must use the .mp4 extension.")

    target = logical_absolute(Path(requested).expanduser())
    parent = Path(target).parent

    if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
        raise ValueError("Slideshow output directory is unavailable.")

    if target in paths:
        raise ValueError("Slideshow output cannot alias a selected source.")

    if require_unoccupied and os.path.lexists(target):
        raise ValueError(
            "Slideshow destination is occupied; choose a new path."
        )

    return target


def run_slideshow_action(arguments):
    parser = argparse.ArgumentParser(
        description="KIMng Slideshow"
    )

    parser.add_argument("--seconds-per-photo", type=int, default=3)
    parser.add_argument("--size", default="1280x720")
    parser.add_argument("--fps", type=int, default=25)
    parser.add_argument("--background", default="black")
    parser.add_argument("--output", default="")
    parser.add_argument("--interactive", action="store_true")
    parser.add_argument("files", nargs="+")

    args = parser.parse_args(arguments)

    settings = {
        "seconds": args.seconds_per_photo,
        "size": args.size,
        "fps": args.fps,
        "background": args.background,
    }

    graphical = graphical_session()

    app = None

    try:
        paths = [logical_absolute(path) for path in args.files]

        validate_slideshow_settings(settings, len(paths))
        slideshow_dependencies()

        for path in paths:
            if "\n" in path:
                raise ValueError(
                    "Slideshow filenames cannot contain newlines."
                )

        if graphical:
            from PySide6.QtWidgets import QDialog
            from kim_create_dialog import SlideshowDialog

            app = composition_application()

            if args.output:
                initial_output = _validate_explicit_slideshow_output(
                    args.output, paths, require_unoccupied=False
                )
            else:
                try:
                    initial_output = _default_slideshow_target(paths[0])
                except OSError:
                    initial_output = ""

            dialog = SlideshowDialog(
                settings["seconds"],
                settings["size"],
                settings["fps"],
                settings["background"],
                initial_output,
                paths,
            )

            if dialog.exec() != QDialog.Accepted:
                return 130

            plan = dialog.approved_composition

        else:
            if args.interactive:
                raise ValueError(
                    "Interactive slideshow requires a graphical session."
                )

            paths = filter_headless_composition_sources(paths)
            if paths is None:
                return 0

            validate_slideshow_settings(settings, len(paths))
            ordered = _slideshow_order(paths)

            if args.output:
                target = _validate_explicit_slideshow_output(
                    args.output, ordered, require_unoccupied=True
                )
            else:
                target = _default_slideshow_target(ordered[0])

            plan = freeze_composition(ordered, target)
            plan["settings"] = settings

        verify_composition(plan)

        return run_composition_job(
            plan,
            lambda inputs, output, encoding_progress:
                render_slideshow(
                    inputs, output, plan, encoding_progress
                ),
            "Slideshow",
            graphical=graphical,
            determinate_encoding=True,
        )

    except Exception as exc:
        return composition_error(
            f'Slideshow: {exc}', 'KIMng: Slideshow', exc,
            graphical=app is not None,
        )


def main(argv=None):
    os.environ.pop("KIM_PSD_CACHE", None)

    arguments = list(
        sys.argv[1:] if argv is None else argv
    )

    if arguments and arguments[0] in (
        "album", "animate", "contactsheet", "gallery",
        "collage", "print", "tiffjoin",
    ):
        from kim_diagnostics import require_action_dependencies

        try:
            require_action_dependencies(("magick",))
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)

            if graphical_session():
                from PySide6.QtWidgets import QMessageBox

                app = composition_application()
                QMessageBox.critical(
                    None, "KIMng", str(exc)
                )

            return 1

    if arguments and arguments[0] == "slideshow":
        return run_slideshow_action(arguments[1:])

    if arguments and arguments[0] == "animate":
        return run_animation_action(arguments[1:])

    if arguments and arguments[0] == "gallery":
        return run_gallery_action(arguments[1:])

    if arguments and arguments[0] == "collage":
        return run_collage_action(arguments[1:])

    if arguments and arguments[0] == "contactsheet":
        return run_contactsheet_action(arguments[1:])

    if arguments and arguments[0] in ("album", "print"):
        return run_pdf_action(
            arguments[0], arguments[1:]
        )

    parser = argparse.ArgumentParser(
        description="KIMng ordered-image composition"
    )

    parser.add_argument("operation", choices=["tiffjoin"])
    parser.add_argument("--output")
    parser.add_argument("files", nargs="+")
    args = parser.parse_args(argv)

    graphical = graphical_session()

    app = None

    try:
        if graphical:

            app = composition_application()

        paths = [logical_absolute(path) for path in args.files]

        if args.output is None:
            if not graphical:
                raise ValueError(
                    "TIFF Join requires a graphical review "
                    "or an explicit command-line output."
                )

            from PySide6.QtWidgets import QDialog
            from kim_create_dialog import TiffJoinDialog

            # None selects the in-process approval handoff.
            dialog = TiffJoinDialog(
                str(Path(paths[0]).parent),
                paths,
            )

            if dialog.exec() != QDialog.Accepted:
                return 130

            plan = dialog.approved_composition

        elif graphical:
            # Explicit output prefills the same mandatory native review.
            from PySide6.QtWidgets import QDialog
            from kim_create_dialog import TiffJoinDialog

            dialog = TiffJoinDialog(
                str(Path(paths[0]).parent),
                paths,
            )

            dialog.output.setText(args.output)

            if dialog.exec() != QDialog.Accepted:
                return 130

            plan = dialog.approved_composition

        else:
            # Preserve the existing explicit headless CLI contract.
            paths = filter_headless_composition_sources(paths)
            if paths is None:
                return 0

            target = choose_cli_target(args.output, paths)
            plan = freeze_composition(paths, target)

        verify_composition(plan)

        return run_composition_job(
            plan,
            render_tiff,
            "TIFF document",
            graphical=graphical,
        )

    except Exception as exc:
        print(f"TIFF Join: {exc}", file=sys.stderr)

        if app is not None:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.critical(
                None, "KIMng: TIFF Join", str(exc)
            )

        return 1


if __name__ == "__main__":
    raise SystemExit(main())
