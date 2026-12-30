"""Dolphin-selected extension inspection and reviewed copy planning."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

from kim_dialog_buttons import style_button, style_button_box
import os
from pathlib import Path
import stat
import sys

from kim_annotations import identity
from kim_process import inspection_context
from kim_translation import tr
from kim_health_formats import inspect_extended_structure
from kim_health_sidecars import SidecarInventory, inspect_sidecars

# Deliberately distinguish JPEG 2000 containers from raw codestreams. Generic
# HEIF content is accepted under either established HEIF/HEIC image suffix.
from kim_health_inspection import FORMATS, health_coverage_limited, health_result, inspect_animation_health, inspect_color_profile, inspect_decoding, inspect_embedded_previews, inspect_file, inspect_hdr_health, inspect_jpeg_preview, inspect_metadata_health, inspect_motion_health, inspect_properties_health, named_health_checks, project_image_health


IMAGE_SUFFIXES = {ext for _, extensions in FORMATS.values() for ext in extensions}


def format_health_size(size):
    """Format a byte count without changing the numeric observation."""
    amount = float(size)
    units = ("B", "KiB", "MiB", "GiB", "TiB")

    for unit in units:
        if amount < 1024 or unit == units[-1]:
            break
        amount /= 1024

    return (
        f"{size:,} B"
        if unit == "B"
        else f"{amount:,.1f} {unit}"
    )


def source_stamp(path):
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(tr('Select an ordinary file with no symlinks or hardlink aliases'))
    return ':'.join(map(str, identity(info)))


def jpeg_auxiliary_results(row, data, inspected=None):
    """Record independently qualified auxiliary representations."""
    import kim_jpeg_gainmap as jpeg

    results = row.setdefault("jpeg_checks", {})

    results["previews"] = inspect_jpeg_preview(data)

    if inspected is not None:
        layout = inspected.layout

        results["hdr"] = health_result(
            "passed" if layout.gain is not None else "absent",
            inspected.representation
            if layout.gain is not None
            else tr("No HDR gain map in the qualified container."),
        )

        results["motion"] = health_result(
            "passed" if layout.video else "absent",
            tr("Supported Motion Photo video and component references passed.")
            if layout.video
            else tr("No Motion Photo video in the qualified container."),
        )

    elif row.get("primary_only"):
        results["hdr"] = health_result(
            "absent",
            tr("No HDR auxiliary representation detected."),
        )

        results["motion"] = health_result(
            "absent",
            tr("No Motion Photo representation detected."),
        )

    else:
        for key in ("hdr", "motion"):
            results[key] = health_result(
                "limited",
                tr("Auxiliary representation could not be qualified."),
            )


def inspect_jpeg_health(path, expected, *, details=None):
    """Inspect qualified JPEG boundaries without decoding pixels."""
    from kim_process import ProcessCancelled, check_source, checkpoint
    import kim_jpeg_gainmap as jpeg

    check_source(path, expected)

    try:
        data = jpeg.protected_read(path)
    except ProcessCancelled:
        raise
    except (OSError, ValueError, RuntimeError) as exc:
        check_source(path, expected)
        return "partial", str(exc)

    check_source(path, expected)
    checkpoint()

    # The parser supports ordinary and progressive JPEG scans.
    try:
        end, segments = jpeg.scan(data)
    except ProcessCancelled:
        raise
    except jpeg.GainMapError as exc:
        check_source(path, expected)

        # Only established malformed boundaries are damage.
        # Unsupported marker types or coding schemes are not.
        reason = str(exc)

        if reason in (
            "Missing JPEG SOI.",
            "Missing JPEG EOI.",
            "Invalid JPEG segment length.",
        ):
            return "damaged", reason

        return "partial", reason

    try:
        jpeg.header(data)

        auxiliary = (
            end < len(data)
            or jpeg.jpeg_primary_has_auxiliary_content(
                data, segments
            )
        )

        if auxiliary:
            # Existing qualified HDR and Motion Photo validator.
            # Other camera-specific representations may be valid
            # but are not necessarily supported by this service.
            try:
                inspected = jpeg.inspect_container_full(data)

                representation = inspected.representation

                if details is not None:
                    jpeg_auxiliary_results(
                        details, data, inspected
                    )

            except ProcessCancelled:
                raise

            except (ValueError, OSError, RuntimeError) as exc:
                check_source(path, expected)

                if details is not None:
                    jpeg_auxiliary_results(details, data)

                return "partial", (
                    tr("Primary JPEG boundaries checked. "
                       "Auxiliary representation not fully qualified: ")
                    + str(exc)[:500]
                )

            check_source(path, expected)

            return "structural", (
                tr("JPEG and supported auxiliary-container checks passed: ")
                + representation
            )

    except ProcessCancelled:
        raise

    except (ValueError, OSError, RuntimeError) as exc:
        check_source(path, expected)
        return "partial", str(exc)[:500]

    check_source(path, expected)

    if details is not None:
        details["primary_only"] = True
        jpeg_auxiliary_results(details, data)

    return "structural", tr(
        "JPEG marker and scan boundaries checked."
    )


def inspect_integrity(
    path, *, extensions_only=False, observation=None,
    validate_metadata=False,
):
    """Protected format inspection and qualified health checks."""
    from kim_process import (
        ProcessCancelled,
        check_source,
        checkpoint,
        open_inspection_fd,
        png_review_features,
        source_token,
        webp_review_features,
    )
    from kim_image_encoding import inspect_protected_image

    checkpoint()

    path = Path(path)

    # Compatible extension observations may be reused only while
    # the original source identity remains authoritative.
    try:
        info = path.lstat()
        initial_stamp = ":".join(map(str, identity(info)))
    except OSError:
        info = None
        initial_stamp = ""

    if (
        observation is not None
        and initial_stamp
        and observation.get("stamp") == initial_stamp
    ):
        row = observation.copy()
        row["detail"] = row.get("extension_detail", "")
    else:
        row = inspect_file(
            str(path), validate_metadata=validate_metadata
        )

    row["extension_detail"] = row.get("detail", "")

    row.update(
        integrity="unchecked",
        dimensions="",
        frames="",
        size="",
        findings="",
        integrity_findings="",
        structural_checked=False,
        structural_observed=not extensions_only,
        primary_only=False,
        jpeg_checks={},
        animated=False,
        decode_status="unchecked",
        decode_findings="",
    )

    findings = []

    def finish(status, message=""):
        row["integrity"] = status

        if message:
            row["integrity_findings"] = message
            findings.append(message)

        row["findings"] = "; ".join(findings)
        row["detail"] = row["findings"]

        row["status"] = {
            "unchecked": row["status"],
            "structural": tr("Passed"),
            "partial": tr("Limited checks"),
            "damaged": tr("Damaged"),
            "empty": tr("Empty file"),
            "unknown": tr("Unknown or unsupported format"),
            "failure": tr("Inspection failure"),
        }[status]

        return row

    try:
        info = path.lstat()

        if not stat.S_ISREG(info.st_mode):
            return finish("failure", tr("Not a regular file"))

        row["size"] = info.st_size
        expected = source_token(info)

        if info.st_size == 0:
            return finish("empty", tr("File contains no data"))

        if row["extension_detail"]:
            return finish("failure", row["extension_detail"])

        if not row.get("stamp"):
            return finish(
                "unknown",
                tr("Content format could not be qualified"),
            )

        if row["stamp"] != ":".join(map(str, identity(info))):
            return finish(
                "failure",
                tr("Source changed during inspection")
            )

        if row.get("mismatch"):
            findings.append(
                tr("Incorrect extension; suggested suffix: .{suffix}").format(
                    suffix=row["suggested"]
                )
            )

        if extensions_only:
            check_source(path, expected)
            return finish("unchecked")

        structural = False

        if row["format"] == "JPEG":
            status, message = inspect_jpeg_health(
                path, expected, details=row
            )

            if status == "damaged":
                return finish(status, message)

            structural = status == "structural"
            findings.append(message)

        elif row["format"] in ("PNG", "WebP"):
            fd = open_inspection_fd(path)

            try:
                if source_token(os.fstat(fd)) != expected:
                    raise OSError(
                        tr("Source changed before inspection")
                    )

                try:
                    timing = {}

                    if row["format"] == "PNG":
                        animated, _ = png_review_features(
                            fd, timing=timing
                        )
                    else:
                        animated, _ = webp_review_features(
                            fd, timing=timing
                        )

                    if timing:
                        row["animation_timing"] = timing

                except ProcessCancelled:
                    raise

                except ValueError as exc:
                    check_source(path, expected)
                    return finish("damaged", str(exc))

                if source_token(os.fstat(fd)) != expected:
                    raise OSError(
                        tr("Source changed during inspection")
                    )

                structural = True
                row["animated"] = animated

                if animated:
                    findings.append(tr("Animation detected"))

            finally:
                os.close(fd)

        if row["format"] in (
            "TIFF", "GIF", "HEIC", "HEIF", "HEIC/HEIF", "AVIF"
        ):
            status, message = inspect_extended_structure(
                path, expected, row["format"], details=row
            )

            structural = status == "structural"
            findings.append(message)

        row["structural_checked"] = structural

        try:
            records = inspect_protected_image(
                path, expected, full_decode=False
            )

        except ProcessCancelled:
            raise

        except (OSError, ValueError, RuntimeError) as exc:
            check_source(path, expected)

            return finish(
                "partial",
                tr("Header inspection incomplete: {reason}").format(
                    reason=str(exc)[:500]
                ),
            )

        check_source(path, expected)
        checkpoint()

        geometries = {
            (width, height) for _, width, height in records
        }

        _, width, height = records[0]
        row["dimensions"] = f"{width} × {height}"

        if len(geometries) > 1:
            row["dimensions"] += " " + tr("(varies)")

        row["frames"] = str(len(records))

        if structural:
            return finish(
                "structural",
                tr("Supported structural and header checks passed."),
            )

        return finish(
            "partial",
            tr("Image headers checked; complete structural "
               "validation was not established."),
        )

    except ProcessCancelled:
        raise

    except (OSError, ValueError, RuntimeError) as exc:
        return finish("failure", str(exc)[:500])


def available_report_path(directory, suffix=".csv"):
    """Suggest an unused report filename without replacing existing data."""
    directory = Path(directory)

    for number in range(100000):
        ending = "" if number == 0 else "_" + str(number)
        target = directory / ("kimng-imagehealth" + ending + suffix)

        if not os.path.lexists(target):
            return target

    raise ValueError("Cannot find an unused report filename")


from kim_health_findings import group_health_findings, summarize_health_checks
from kim_selection import selected_sources


CORRECTABLE_SUFFIXES = frozenset({
    "jpg", "png", "webp", "avif", "heic", "heif",
    "gif", "tif", "bmp", "psd", "jp2", "j2k", "jxl",
})


HEALTH_STATUS_GROUPS = {
    'passed': frozenset({"correct", "structural", "not_applicable", "limited_healthy"}),
    "warnings": frozenset({"mismatch", "diagnostic_warning"}),
    "damaged": frozenset({"damaged", "empty"}),
    "failed": frozenset({
        "failure", "decode_failed", "diagnostic_failed",
    }),
    "incomplete": frozenset({"partial", "unknown"}),
    'advisories': frozenset({"diagnostic_advisory"}),
}

HEALTH_PROBLEM_STATUSES = frozenset().union(
    HEALTH_STATUS_GROUPS["warnings"],
    HEALTH_STATUS_GROUPS["damaged"],
    HEALTH_STATUS_GROUPS["failed"],
)


def health_group_counts(counts):
    return {
        group: sum(counts.get(status, 0) for status in statuses)
        for group, statuses in HEALTH_STATUS_GROUPS.items()
    }


def health_problem_count(counts):
    return sum(
        counts.get(status, 0)
        for status in HEALTH_PROBLEM_STATUSES
    )


def build_extension_plan(rows, directory=""):
    """Create an exact, collision-safe plan from inspected sources."""
    from kim_destination import (
        DestinationReservations,
        validate_shared_directory,
        reserve_numbered_destination,
    )
    from kim_preview import (
        logical_absolute,
        identity,
        physical_target_key,
        target_snapshot,
    )
    from kim_plan_validation import verify_plan
    from kim_process import (
        checkpoint,
        validate_workflow_component,
    )

    directory = validate_shared_directory(
        directory, preserve_alias=True
    )

    entries = []
    identities = set()
    reserved = DestinationReservations()

    allowed = CORRECTABLE_SUFFIXES

    for row in rows:
        checkpoint()

        source = Path(logical_absolute(row["path"]))

        extension = row["suggested"]
        expected = row["stamp"]

        if extension not in allowed:
            raise ValueError("Unsupported proposed extension")

        if source_stamp(source) != expected:
            raise ValueError(
                "An inspected source changed. Inspect it again."
            )

        reviewed = reviewed_identity(source)

        key = tuple(reviewed[:2])

        if key in identities:
            raise ValueError("Duplicate selected source")

        identities.add(key)

        base = source.name

        if "." in base and not (
            base.startswith(".") and base.count(".") == 1
        ):
            stem = base.rsplit(".", 1)[0]
        else:
            stem = base

        correct_suffix = "." + extension

        if (
            stem.casefold().endswith(correct_suffix.casefold())
            and len(stem) > len(correct_suffix)
        ):
            stem = stem[:-len(correct_suffix)]

        parent = Path(directory) if directory else source.parent

        def candidate_for(number):
            suffix = "" if number == 0 else "_" + str(number)

            return parent / (
                stem + suffix + "." + extension
            )

        planned_parent = physical_target_key(
            parent / (stem + "." + extension)
        )[:2]
        parent_dev, parent_ino = planned_parent

        target, _ = reserve_numbered_destination(
            candidate_for,
            lambda candidate: (parent_dev, parent_ino, candidate.name),
            reserved,
            maximum=100000,
            family=(parent_dev, parent_ino, stem, "_", "." + extension),
        )

        validate_workflow_component(target.name)

        destination = target_snapshot(target)

        if tuple(destination["parent"]) != tuple(planned_parent):
            raise ValueError(
                "Destination directory changed during planning"
            )

        if destination["entry"] is not None:
            raise ValueError(
                "Destination changed during planning"
            )

        if source_stamp(source) != expected:
            raise ValueError(
                "Inspected source changed during planning"
            )

        if reviewed_identity(source) != reviewed:
            raise ValueError(
                "Source identity changed during planning"
            )

        entries.append({
            "source": str(source),
            "target": str(target),
            "identity": reviewed,
            "destination": destination,
            "status": "change",
            "publication": "create",
            "warnings": [],
            "rows": [],
            "args": [],
        })

    plan = {
        "operation": "checkextensions",
        "policy": "create",
        "config": {
            "directory": directory,
        },
        "entries": entries,
        "total": len(entries),
    }

    verify_plan(plan)

    return plan




def review_extensions(parent, rows, directory=""):
    """Use shared destination controls and review button conventions."""
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import (
        QDialog,
        QVBoxLayout,
        QHBoxLayout,
        QLabel,
        QTableWidget,
        QTableWidgetItem,
        QAbstractItemView,
        QMessageBox,
    )

    from kim_review_ui import (
        DestinationControls,
        DestinationReviewLifecycle,
        review_title,
        review_buttons,
        remember_dialog_size,
        configure_review_columns,
        save_review_columns,
    )

    from kim_plan_validation import verify_plan

    plan = build_extension_plan(rows, directory)

    dialog = QDialog(parent)

    dialog.setWindowTitle(
        review_title("Check image health")
    )

    layout = QVBoxLayout(dialog)

    summary = QLabel()
    layout.addWidget(summary)

    note = QLabel(
        tr("Image content will remain unchanged. Original files will be kept.")
    )

    note.setWordWrap(True)

    layout.addWidget(note)

    table = QTableWidget(0, 5)

    table.setHorizontalHeaderLabels([
        tr("Current"),
        tr("Proposed"),
        tr("Source directory"),
        tr("Action"),
        tr("Status"),
    ])

    table.setEditTriggers(
        QAbstractItemView.NoEditTriggers
    )

    table.setSelectionBehavior(
        QAbstractItemView.SelectRows
    )

    from PySide6.QtCore import Qt
    table.setTextElideMode(Qt.ElideMiddle)
    table.verticalHeader().hide()

    layout.addWidget(table, 1)

    settings_name = "ImageHealthCorrectionReviewV2"

    configure_review_columns(
        table,
        settings_name,
        [240, 240, 240, 115, 85],
        adaptive=True,
        compact_columns=(3, 4),
    )

    destination = DestinationControls(
        directory,
        str(Path(rows[0]["path"]).parent),
        tr("Change destination"),
        editable=True,
        preserve_alias=True,
        parent=dialog,
    )

    layout.addSpacing(8)
    layout.addWidget(destination)

    button_row = QHBoxLayout()
    layout.addLayout(button_row)

    approved = None

    def approve():
        nonlocal approved

        if not apply_button.isEnabled():
            return

        try:
            verify_plan(plan)

        except (OSError, ValueError, RuntimeError) as exc:
            apply_button.setEnabled(False)

            QMessageBox.warning(
                dialog,
                tr("Review Changes"),
                str(exc),
            )

            return

        approved = plan
        dialog.accept()

    apply_button, _, _ = review_buttons(
        button_row,
        approve,
        dialog.reject,
        back=lambda: dialog.done(2),
    )

    def refresh():
        table.setSortingEnabled(False)

        entries = plan["entries"]

        table.setRowCount(len(entries))

        for row_number, entry in enumerate(entries):
            source = Path(entry["source"])
            target = Path(entry["target"])

            values = (
                source.name,
                target.name,
                str(source.parent),
                tr("Fix extension"),
                tr("Ready"),
            )

            tooltips = (
                str(source),
                str(target),
                str(source.parent),
                tr("Fix extension"),
                tr("Ready"),
            )

            for column, value in enumerate(values):
                item = QTableWidgetItem(value)

                item.setToolTip(tooltips[column])

                table.setItem(
                    row_number,
                    column,
                    item,
                )

        table.setSortingEnabled(True)

        summary.setText(
            (
                tr("Create 1 correctly named image copy.")
                if len(entries) == 1
                else tr("Create {count:,} correctly named image copies.").format(
                    count=len(entries)
                )
            )
        )

        apply_button.setEnabled(bool(entries))

    def invalidate():
        apply_button.setEnabled(False)

    def replan(new_directory):
        nonlocal plan

        apply_button.setEnabled(False)

        try:
            replacement = build_extension_plan(
                rows,
                new_directory,
            )

        except (OSError, ValueError, RuntimeError) as exc:
            destination.feedback.setText(str(exc))

            # Do not allow an old plan to be applied while
            # the destination control displays a new path.

            return False

        plan = replacement

        refresh()
        return True

    def unchanged():
        return replan(destination.entry.text())

    lifecycle = DestinationReviewLifecycle(
        destination,
        dialog,
        invalidate=invalidate,
        replan=replan,
        unchanged=unchanged,
    )

    # Retain the lifecycle throughout the modal review.
    dialog._destination_lifecycle = lifecycle

    remember_dialog_size(
        dialog,
        settings_name,
        QSize(1000, 440),
    )

    dialog.finished.connect(
        lambda *_: save_review_columns(
            table,
            settings_name,
        )
    )

    refresh()

    import shiboken6

    try:
        result = dialog.exec()

        return (
            result,
            approved,
            plan["config"]["directory"],
        )

    finally:
        lifecycle.close()
        shiboken6.delete(dialog)


def run_selection(inputs, *, integrity=True):
    """Unified read-only inspector with explicitly reviewed corrections."""
    from collections import Counter
    from html import escape
    from time import monotonic
    from queue import Queue, Empty, Full

    from PySide6.QtCore import (
        QAbstractTableModel, QModelIndex, QSortFilterProxyModel,
        QSettings, QThread, Signal, QTimer, QSize, Qt, QUrl,
    )
    from PySide6.QtGui import (
        QIcon, QImage, QFont, QPalette, QDesktopServices,
    )
    from PySide6.QtWidgets import (
        QApplication, QDialog, QVBoxLayout, QHBoxLayout,
        QLabel, QComboBox, QLineEdit, QProgressBar,
        QPushButton, QTableView, QHeaderView,
        QAbstractItemView, QDialogButtonBox,
        QTextBrowser, QWidget, QSplitter, QMessageBox,
        QToolButton, QFrame, QGridLayout, QFileDialog, QMenu,
        QCheckBox,
    )

    from kim_review_ui import remember_dialog_size
    from kim_filename_execution import run_interactive_copies
    from kim_process import (
        ordered_inspections, inspection_worker_count,
        ProcessCancelled, checkpoint, source_token,
    )
    from kim_image_cache import OriginalImageCache
    from kim_photo_selection import (
        ImageCanvas, ThumbnailWorker, start_thumbnail_worker,
    )

    if not inputs:
        raise ValueError(tr("Select images or a folder in Dolphin."))

    modes = {
        "all": (
            tr("Check everything"),
            tr("Check extensions, container structures, decoding, "
               "color profiles, metadata, image properties, XMP sidecars and supported auxiliary content."),
        ),
        "extensions": (
            tr("Check extensions"),
            tr("Compare filename extensions with detected image formats. "
               "Incorrect extensions can be corrected by creating copies."),
        ),
        "integrity": (
            tr("Check image integrity"),
            tr("Detect empty files and inspect image headers and "
               "supported JPEG, PNG and WebP container structures."),
        ),
        "decoding": (
            tr("Check image decoding"),
            tr("Completely decode supported JPEG, PNG, WebP, GIF "
               "and TIFF image data. This check may take longer."),
        ),
        "icc": (
            tr("Check color profiles"),
            tr("Inspect embedded ICC profile headers, tag boundaries "
               "and supported color-space interpretation."),
        ),
        "metadata": (
            tr("Check metadata"),
            tr("Validate supported embedded metadata structures "
               "and report ExifTool warnings and errors."),
        ),
        "previews": (
            tr("Check embedded previews"),
            tr("Inspect supported embedded EXIF JPEG thumbnail references."),
        ),
        "hdr": (
            tr("Check HDR content"),
            tr("Inspect qualified JPEG gain maps and auxiliary references."),
        ),
        "motion": (
            tr("Check Motion Photos"),
            tr("Inspect qualified embedded Motion Photo video "
               "and component boundaries."),
        ),
        "sidecars": (
            tr("Check sidecars"),
            tr("Inspect adjacent XMP files and identify "
               "ambiguous image associations."),
        ),
        "properties": (
            tr("Check image properties"),
            tr("Compare image geometry with primary EXIF "
               "dimension and orientation declarations."),
        ),
        "animation": (
            tr("Check animation"),
            tr("Inspect supported animation markers and frame observations."),
        ),
    }

    modes["custom"] = (
        tr("Custom checks…"),
        tr("Choose a combination of image health checks."),
    )

    additional_checks = {
        "icc": inspect_color_profile,
        "metadata": inspect_metadata_health,
        "previews": inspect_embedded_previews,
        "hdr": inspect_hdr_health,
        "motion": inspect_motion_health,
        "animation": inspect_animation_health,
        "properties": inspect_properties_health,
    }

    required_checks = {
        "all": {
            "extensions", "integrity", "decoding",
            "icc", "metadata", "previews",
            "hdr", "motion", "animation", "properties", "sidecars",
        },
        "extensions": {"extensions"},
        "integrity": {"extensions", "integrity"},
        "decoding": {"extensions", "integrity", "decoding"},
        "icc": {"extensions", "integrity", "icc"},
        "metadata": {"extensions", "integrity", "metadata"},
        "properties": {
            "extensions", "integrity", "metadata", "properties",
        },
        "sidecars": {"extensions", "sidecars"},
        "previews": {"extensions", "integrity", "previews"},
        "hdr": {"extensions", "integrity", "hdr"},
        "motion": {"extensions", "integrity", "motion"},
        "animation": {
            "extensions", "integrity", "decoding", "animation",
        },
    }

    check_titles = {
        "extensions": tr("Filename extension"),
        "integrity": tr("Container structure"),
        "decoding": tr("Image decoding"),
        "icc": tr("Color profile"),
        "metadata": tr("Embedded metadata"),
        "previews": tr("JPEG embedded previews"),
        "hdr": tr("JPEG HDR content"),
        "motion": tr("JPEG Motion Photo"),
        "animation": tr("Animation"),
        "properties": tr("Image properties"),
        "sidecars": tr("XMP sidecars"),
    }

    profile_key = "metadata_profile"
    check_titles[profile_key] = tr("Metadata profile")
    required_checks[profile_key] = {"extensions", profile_key}

    custom_checks = set()
    required_checks["custom"] = set()

    def custom_dependencies(selected):
        required = set()

        for key in selected:
            required.update(required_checks[key])

        return required

    result_labels = {
        "passed": tr("Passed"),
        "absent": tr("Not present"),
        "not_applicable": tr("Not applicable"),
        "warning": tr("Warning"),
        "failed": tr("Failed"),
        "failure": tr("Check failed"),
        "limited": tr("Limited checks"),
        "unchecked": tr("Not checked"),
        'advisory': tr("Advisory"),
    }

    labels = {
        "correct": tr("Passed"),
        "not_applicable": tr("Not applicable"),
        'structural': tr("No problems detected"),
        "mismatch": tr("Incorrect extension"),
        "partial": tr("Limited checks"),
        "damaged": tr("Damaged"),
        "empty": tr("Empty file"),
        "unknown": tr("Unsupported"),
        "failure": tr("Check failed"),
        "decode_failed": tr("Decode failed"),
        "diagnostic_warning": tr("Check warning"),
        "diagnostic_failed": tr("Failed check"),
        'diagnostic_advisory': tr("Metadata advisory"),
        'limited_healthy': tr("No problems detected"),
    }

    icons = {
        "correct": "dialog-ok-apply",
        "not_applicable": "dialog-information",
        "structural": "dialog-ok-apply",
        "mismatch": "dialog-warning",
        "partial": "dialog-information",
        "damaged": "dialog-error",
        "empty": "dialog-error",
        "unknown": "dialog-information",
        "failure": "dialog-error",
        "decode_failed": "dialog-error",
        "diagnostic_warning": "dialog-warning",
        "diagnostic_failed": "dialog-error",
        'diagnostic_advisory': "dialog-information",
        'limited_healthy': "dialog-ok-apply",
    }

    def extension_status(row):
        if row.get("extension_detail"):
            return "failure"
        if row.get("mismatch"):
            return "mismatch"
        if row.get("stamp"):
            return "correct"
        return "unknown"

    def visible_health_checks(mode):
        if mode == "all":
            return required_checks["all"]
        if mode == "custom":
            return custom_checks
        return {mode}

    def classification(row, mode, *, checks=None):
        if mode == "extensions":
            return extension_status(row)

        return project_image_health(
            row, visible_health_checks(mode),
            checks=checks,
        )

    def eligible(row):
        return (
            bool(row.get("mismatch"))
            and bool(row.get("stamp"))
            and row.get("suggested") in CORRECTABLE_SUFFIXES
            and row.get("integrity") not in (
                "damaged", "empty", "failure"
            )
            and row.get("decode_status") not in (
                "failed", "failure"
            )
            and not any(
                result["status"] in ("failed", "failure")
                for result in row.get(
                    "additional_checks", {}
                ).values()
            )
        )

    def profile_health_rows(rows, compiled, profile_name):
        from itertools import islice
        from kim_metadata_audit import evaluate_profile_batch
        from kim_metadata_profiles import PASS, UNKNOWN

        iterator = iter(rows)

        while True:
            checkpoint()
            batch = list(islice(iterator, 16))

            if not batch:
                return

            paths = [
                row["path"] for row in batch
                if row is not None and row.get("stamp")
            ]

            findings = {}

            if paths:
                try:
                    findings = {
                        result.path: result
                        for result in evaluate_profile_batch(
                            paths, compiled
                        )
                    }
                except ProcessCancelled:
                    raise
                except (OSError, ValueError, RuntimeError) as error:
                    failure = str(error)
                else:
                    failure = ""
            else:
                failure = ""

            for row in batch:
                checkpoint()

                if row is None:
                    yield None
                    continue

                result = findings.get(row["path"])
                reason = failure

                if result is not None:
                    try:
                        stamp = ":".join(map(
                            str, identity(os.lstat(row["path"]))
                        ))
                        if stamp != row.get("stamp"):
                            reason = tr(
                                "Source changed during profile inspection."
                            )
                            result = None
                    except OSError as error:
                        reason = str(error)
                        result = None

                if result is None:
                    report = health_result(
                        "limited",
                        reason or tr("Profile inspection unavailable."),
                    )
                else:
                    failures = [
                        finding for finding in result.findings
                        if finding.status != PASS
                    ]

                    unknown = [
                        finding for finding in failures
                        if finding.status == UNKNOWN
                    ]

                    status = (
                        "limited" if unknown else
                        "warning" if failures else
                        "passed"
                    )

                    messages = [
                        profile_name + " · "
                        + str(len(result.findings) - len(failures))
                        + " of " + str(len(result.findings))
                        + " checks passed"
                    ]

                    messages.extend(
                        f"{finding.rule}: {finding.status}"
                        for finding in failures
                    )

                    messages.extend(dict.fromkeys(
                        finding.detail for finding in failures
                        if finding.detail
                    ))

                    messages.extend(
                        warning for warning in result.warnings
                        if warning and warning not in messages
                    )

                    report = health_result(
                        status, chr(10).join(messages)
                    )

                # Profile results belong only to this inspection.
                projected = row.copy()
                checks = dict(row.get("additional_checks", {}))
                checks[profile_key] = report
                projected["additional_checks"] = checks

                yield projected

    class Scan(QThread):
        discovered = Signal(int)

        def __init__(self, parent, mode, observations=None):
            super().__init__(parent)
            self.mode = mode
            required = frozenset(required_checks[mode])
            self.required = required - {profile_key}
            self.profile_check = None
            self.profile_name = ""

            if mode == "custom" and profile_key in required:
                from kim_metadata_profiles import CompiledProfile

                self.profile_check = CompiledProfile(
                    parent.health_profile
                )
                self.profile_name = parent.health_profile_name
            self.observations = observations or {}
            self.sidecar_inventory = SidecarInventory(
                IMAGE_SUFFIXES
            )
            self.results = Queue(maxsize=256)
            self.total = None
            self.error = ""
            self.complete = False

        def inspect(self, candidate):
            path, folder = candidate
            checkpoint()

            processing_started = monotonic()
            costs = {}

            from kim_process import open_inspection_fd
            from kim_health_cache import cache_key

            fresh = self.fresh or path in self.fresh_paths

            observation = (
                None if fresh else self.observations.get(path)
            )

            persistent_key = None
            persistent_identity = None
            cache_hit = False
            compatible = False

            caching = (
                self.health_cache is not None
                and "integrity" in self.required
            )

            # A saved observation never substitutes for protected
            # source admission. The descriptor establishes both
            # identity and current protected-read eligibility.
            if observation is not None or caching:
                try:
                    fd = open_inspection_fd(path)

                    try:
                        info = os.fstat(fd)
                        current = source_token(info)
                        stamp = ":".join(map(str, identity(info)))

                        if source_token(os.lstat(path)) != current:
                            raise OSError(
                                "Source changed during inspection admission"
                            )
                    finally:
                        os.close(fd)

                    if caching:
                        persistent_identity = current
                        persistent_key = cache_key(
                            path,
                            current,
                            self.cache_validator,
                            self.required,
                        )

                        if observation is None and not fresh:
                            cached = self.health_cache.get(
                                persistent_key
                            )

                            if (
                                cached is not None
                                and cached.get("stamp") == stamp
                                and cached.get("structural_observed")
                            ):
                                observation = cached
                                observation.update(path=path, additional_checks={})
                                cache_hit = True

                    if observation is not None:
                        if observation.get("stamp") != stamp:
                            observation = None
                            cache_hit = False
                        else:
                            compatible = bool(
                                observation.get("structural_observed")
                            )

                except (OSError, ValueError):
                    observation = None
                    persistent_key = None
                    cache_hit = False

            if compatible:
                row = observation if cache_hit else observation.copy()
            else:
                row = inspect_integrity(
                    path,
                    extensions_only="integrity" not in self.required,
                    observation=observation,
                    validate_metadata="metadata" in self.required,
                )

            costs["preliminary"] = (
                monotonic() - processing_started
            )

            required = self.required

            if (
                "decoding" in required
                and row.get("decode_status", "unchecked")
                    == "unchecked"
            ):
                started = monotonic()
                row = inspect_decoding(row)
                costs["decoding"] = monotonic() - started

            if (
                self.health_cache is not None
                and persistent_key is not None
                and not cache_hit
            ):
                from kim_health_cache import identity_for_cache

                try:
                    current = identity_for_cache(path)

                    if current == persistent_identity:
                        self.health_cache.put(
                            persistent_key, row
                        )

                except (OSError, ValueError):
                    pass

            row["persistent_cache_hit"] = (
                cache_hit
                or (
                    compatible
                    and bool(row.get("persistent_cache_hit"))
                )
            )

            results = dict(
                row.get("additional_checks", {})
            )

            for key, inspector in additional_checks.items():
                if key in required and key not in results:
                    checkpoint()
                    started = monotonic()
                    results[key] = inspector(row)
                    costs[key] = monotonic() - started

            if "sidecars" in required:
                checkpoint()

                started = monotonic()

                results["sidecars"] = inspect_sidecars(
                    row["path"],
                    self.sidecar_inventory,
                    embedded=row.get("embedded_scalar_xmp"),
                )

                costs["sidecars"] = monotonic() - started

            row.pop("_metadata_response", None)
            results.pop(profile_key, None)
            row["additional_checks"] = results

            row["processing_costs"] = costs

            row["processing_seconds"] = (
                monotonic() - processing_started
            )

            # Preserve independent extension observations. A structural
            # diagnostic must not be mistaken for a format-read failure.
            row.setdefault("extension_detail", "")

            if (
                folder
                and not row.get("stamp")
                and row.get("extension") not in IMAGE_SUFFIXES
            ):
                return None

            return row

        def run(self):
            try:
                with inspection_context(
                    cancelled=self.isInterruptionRequested
                ):
                    if self.cache_enabled:
                        from kim_health_cache import (
                            HealthCache,
                            validator_fingerprint,
                        )
                        import sqlite3

                        try:
                            self.cache_validator = (
                                validator_fingerprint()
                            )

                            self.health_cache = HealthCache().open()

                        except (
                            OSError, ValueError, sqlite3.Error
                        ):
                            self.health_cache = None

                    candidates = []

                    for candidate in selected_sources(inputs):
                        checkpoint()
                        candidates.append(candidate)

                    self.total = len(candidates)
                    self.discovered.emit(self.total)

                    workers = min(
                        6, inspection_worker_count(6)
                    )

                    with ordered_inspections(
                        self.inspect,
                        candidates,
                        workers=workers,
                    ) as results:
                        if self.profile_check is not None:
                            results = profile_health_rows(
                                results,
                                self.profile_check,
                                self.profile_name,
                            )

                        for row in results:
                            checkpoint()

                            while True:
                                checkpoint()
                                try:
                                    self.results.put(
                                        row, timeout=0.05
                                    )
                                    break
                                except Full:
                                    continue

                    checkpoint()
                    self.complete = True

            except ProcessCancelled:
                pass

            except Exception as exc:
                self.error = str(exc)

            finally:
                if self.health_cache is not None:
                    self.health_cache.close()
                    self.health_cache = None

    class Model(QAbstractTableModel):
        headers = (
            tr("Filename"),
            tr("Format"),
            tr("Status"),
            tr("Dimensions"),
            tr("File size"),
            tr("Current suffix"),
            tr("Suggested suffix"),
            tr("Frames"),
            tr("Warnings"),
            tr("Advisories"),
            tr("Coverage"),
            tr("Decoding"),
        )

        def __init__(self, parent):
            super().__init__(parent)
            self.rows = []
            self.statuses = []
            self.display_statuses = []
            self.paths = []
            self.filenames = []
            self.filenames_fold = []
            self.formats = []
            self.dimensions = []
            self.size_labels = []
            self.size_sort = []
            self.ext_labels = []
            self.sugg_labels = []
            self.frames = []
            self.limited_flags = []
            self.mode = "all"
            self._active_keys = visible_health_checks("all")
            self._unknown_label = tr("Unknown")
            self._failed_suffix = tr(" failed")
            self._warning_suffix = tr(" warning")
            self._limited_label = tr("Limited")
            self._complete_label = tr("Complete")
            self._unchecked_result = health_result("unchecked", "")
            self._check_titles = tuple(check_titles.items())
            self.diagnostic_cache = {}
            self.check_inventory = []

        def _display_status(self, status, checks):
            if status in ("diagnostic_failed", "diagnostic_warning"):
                wanted = "failed" if status == "diagnostic_failed" else "warning"
                active = self._active_keys
                affected = [
                    title
                    for key, title in self._check_titles
                    if key in active
                    and checks.get(key, {}).get("status") == wanted
                ]
                if len(affected) == 1:
                    return affected[0] + (
                        self._failed_suffix if wanted == "failed" else self._warning_suffix
                    )
            return labels[status]

        def _is_limited(self, checks):
            unchecked = self._unchecked_result
            active = self._active_keys
            return health_coverage_limited({
                key: checks.get(key, unchecked) for key in active
            })

        def active_checks(self, number):
            observed = self.check_inventory[number]
            unchecked = self._unchecked_result
            return {
                key: observed.get(key, unchecked)
                for key in self._active_keys
            }

        def limited(self, number):
            return self.limited_flags[number]

        def rowCount(self, parent=QModelIndex()):
            return 0 if parent.isValid() else len(self.rows)

        def columnCount(self, parent=QModelIndex()):
            return 12

        def headerData(self, section, orientation, role):
            if (
                orientation == Qt.Horizontal
                and role == Qt.DisplayRole
            ):
                return self.headers[section]
            return None

        def data(self, index, role=Qt.DisplayRole):
            if not index.isValid():
                return None

            r = index.row()
            c = index.column()

            if role == Qt.DisplayRole:
                if c == 0:
                    return self.filenames[r]
                if c == 1:
                    return self.formats[r]
                if c == 2:
                    return self.display_statuses[r]
                if c == 3:
                    return self.dimensions[r]
                if c == 4:
                    return self.size_labels[r]
                if c == 5:
                    return self.ext_labels[r]
                if c == 6:
                    return self.sugg_labels[r]
                if c == 7:
                    return self.frames[r]
            elif role == Qt.UserRole:
                if c == 4:
                    return self.size_sort[r]
                if c == 0:
                    return self.filenames[r]
                if c == 1:
                    return self.formats[r]
                if c == 2:
                    return self.display_statuses[r]
                if c == 3:
                    return self.dimensions[r]
                if c == 5:
                    return self.ext_labels[r]
                if c == 6:
                    return self.sugg_labels[r]
                if c == 7:
                    return self.frames[r]
            elif role == Qt.ToolTipRole:
                row = self.rows[r]
                return row["path"] + "\n" + row.get("findings", "")
            elif role == Qt.DecorationRole and c == 2:
                return QIcon.fromTheme(icons[self.statuses[r]])
            else:
                return None

            if c >= 8:
                cached = self.diagnostic_cache.get(r)
                if cached is None:
                    observed = self.check_inventory[r]
                    checks = self.active_checks(r)
                    counts = summarize_health_checks(checks)
                    limited = self.limited_flags[r]
                    decoding = observed.get(
                        "decoding",
                        self._unchecked_result,
                    )["status"]
                    cached = (
                        counts["warnings"],
                        counts["advisories"],
                        limited,
                        decoding,
                    )
                    self.diagnostic_cache[r] = cached

                value = cached[c - 8]
                if c in (8, 9):
                    return value
                if c == 10:
                    if role == Qt.UserRole:
                        return int(value)
                    return self._limited_label if value else self._complete_label
                return result_labels.get(value, value)

            return None

        def append(self, rows):
            if not rows:
                return

            start = len(self.rows)

            self.beginInsertRows(
                QModelIndex(), start, start + len(rows) - 1
            )

            unknown = self._unknown_label
            mode = self.mode
            new_checks = [named_health_checks(row) for row in rows]
            new_paths = []
            new_names = []
            new_names_fold = []
            new_formats = []
            new_dims = []
            new_size_labels = []
            new_size_sort = []
            new_ext = []
            new_sugg = []
            new_frames = []
            new_statuses = []
            new_disp_statuses = []
            new_limited = []

            for row, checks in zip(rows, new_checks):
                path = row["path"]
                name = os.path.basename(path)
                size = row.get("size", "")
                is_int = isinstance(size, int)
                ext = row["extension"]
                sugg = row["suggested"]
                status = classification(row, mode, checks=checks)

                new_paths.append(path.casefold())
                new_names.append(name)
                new_names_fold.append(name.casefold())
                new_formats.append(row.get("format") or unknown)
                new_dims.append(row.get("dimensions", ""))
                new_size_labels.append(format_health_size(size) if is_int else size)
                new_size_sort.append(size if is_int else -1)
                new_ext.append("." + ext if ext else "")
                new_sugg.append("." + sugg if sugg else "")
                new_frames.append(row.get("frames", ""))
                new_statuses.append(status)
                new_disp_statuses.append(self._display_status(status, checks))
                new_limited.append(self._is_limited(checks))

            self.rows.extend(rows)
            self.check_inventory.extend(new_checks)
            self.paths.extend(new_paths)
            self.filenames.extend(new_names)
            self.filenames_fold.extend(new_names_fold)
            self.formats.extend(new_formats)
            self.dimensions.extend(new_dims)
            self.size_labels.extend(new_size_labels)
            self.size_sort.extend(new_size_sort)
            self.ext_labels.extend(new_ext)
            self.sugg_labels.extend(new_sugg)
            self.frames.extend(new_frames)
            self.statuses.extend(new_statuses)
            self.display_statuses.extend(new_disp_statuses)
            self.limited_flags.extend(new_limited)

            self.endInsertRows()

        def project(self, mode):
            self.beginResetModel()
            self.diagnostic_cache.clear()
            self.mode = mode
            self._active_keys = visible_health_checks(mode)
            new_statuses = []
            new_disp_statuses = []
            new_limited = []
            for row, checks in zip(self.rows, self.check_inventory):
                status = classification(row, mode, checks=checks)
                new_statuses.append(status)
                new_disp_statuses.append(self._display_status(status, checks))
                new_limited.append(self._is_limited(checks))
            self.statuses = new_statuses
            self.display_statuses = new_disp_statuses
            self.limited_flags = new_limited
            self.endResetModel()

        def clear(self):
            self.beginResetModel()
            self.diagnostic_cache.clear()
            self.rows.clear()
            self.check_inventory.clear()
            self.paths.clear()
            self.filenames.clear()
            self.filenames_fold.clear()
            self.formats.clear()
            self.dimensions.clear()
            self.size_labels.clear()
            self.size_sort.clear()
            self.ext_labels.clear()
            self.sugg_labels.clear()
            self.frames.clear()
            self.statuses.clear()
            self.display_statuses.clear()
            self.limited_flags.clear()
            self.endResetModel()

    class Filter(QSortFilterProxyModel):
        def __init__(self, parent):
            super().__init__(parent)
            self.term = ""
            self.status = ""
            self._status_kind = 0  # 0=all, 1=attention, 2=coverage, 3=set, 4=exact
            self._status_set = ()
            self.setSortRole(Qt.UserRole)
            self.setSortCaseSensitivity(Qt.CaseInsensitive)

        def _compile_status(self, status):
            if not status:
                self._status_kind = 0
                self._status_set = ()
            elif status == "attention":
                self._status_kind = 1
                self._status_set = HEALTH_PROBLEM_STATUSES
            elif status == "group:coverage":
                self._status_kind = 2
                self._status_set = ()
            elif status.startswith("group:"):
                self._status_kind = 3
                self._status_set = HEALTH_STATUS_GROUPS.get(
                    status.removeprefix("group:"),
                    (),
                )
            else:
                self._status_kind = 4
                self._status_set = ()

        def set_filter(self, term, status):
            """Update filter criteria using the supported Qt 6.9+ API."""
            if term == self.term and status == self.status:
                return
            if (
                hasattr(self, "beginFilterChange")
                and hasattr(self, "endFilterChange")
            ):
                self.beginFilterChange()
                self.term = term
                self.status = status
                self._compile_status(status)
                self.endFilterChange(
                    QSortFilterProxyModel.Direction.Rows
                )
            else:
                self.term = term
                self.status = status
                self._compile_status(status)
                self.invalidateFilter()

        def filterAcceptsRow(self, row, parent):
            model = self.sourceModel()
            term = self.term
            if term and term not in model.paths[row]:
                return False

            kind = self._status_kind
            if kind == 0:
                return True
            if kind == 2:
                return model.limited_flags[row]
            if kind == 4:
                return model.statuses[row] == self.status
            return model.statuses[row] in self._status_set

        def lessThan(self, left, right):
            model = self.sourceModel()
            col = left.column()
            lr = left.row()
            rr = right.row()
            if col == 0:
                return model.filenames_fold[lr] < model.filenames_fold[rr]
            if col == 4:
                return model.size_sort[lr] < model.size_sort[rr]
            if col == 1:
                return model.formats[lr].casefold() < model.formats[rr].casefold()
            if col == 2:
                return model.display_statuses[lr].casefold() < model.display_statuses[rr].casefold()
            if col == 3:
                return model.dimensions[lr] < model.dimensions[rr]
            if col == 5:
                return model.ext_labels[lr].casefold() < model.ext_labels[rr].casefold()
            if col == 6:
                return model.sugg_labels[lr].casefold() < model.sugg_labels[rr].casefold()
            if col == 7:
                return model.frames[lr] < model.frames[rr]
            return super().lessThan(left, right)

    class Inspector(QDialog):
        def __init__(self):
            super().__init__()

            self.setWindowTitle(
                tr("KIMng - Check image health")
            )

            self.worker = None
            self.preview_worker = None
            self.preview_pending = None
            self.preview_path = ""
            self.approved = None
            self.directory = ""
            self.complete = False
            self.started_at = None
            self.elapsed = 0.0
            self.observed_checks = frozenset()
            self.custom_editing = False
            self.closing = False
            self.inspected = 0
            self.total = None
            self.counts = Counter()
            self.limited_coverage = 0
            self.corrections = 0
            self.excluded_corrections = set()

            self.cache = OriginalImageCache(
                maximum_bytes=32 * 1024**2,
                maximum_size=QSize(420, 320),
            )

            self.settings = QSettings(
                "KIMng", "ImageHealthInspectorV3"
            )

            layout = QVBoxLayout(self)
            layout.setContentsMargins(16, 14, 16, 14)
            layout.setSpacing(9)

            # Inspection selection belongs at the top.
            controls = QHBoxLayout()

            label = QLabel(tr("Inspection:"))
            controls.addWidget(label)

            self.mode = QComboBox()

            for key, (title, description) in modes.items():
                self.mode.addItem(title, key)

            self.mode.setCurrentIndex(
                self.mode.findData(
                    "all" if integrity else "extensions"
                )
            )

            label.setBuddy(self.mode)
            self.mode.setSizeAdjustPolicy(
                QComboBox.AdjustToContents
            )
            controls.addWidget(self.mode)

            self.custom_button = QPushButton(
                tr("Choose checks…")
            )

            self.custom_button.setIcon(
                QIcon.fromTheme("configure")
            )

            self.custom_button.clicked.connect(
                self.edit_custom_checks
            )

            self.custom_button.hide()
            controls.addWidget(self.custom_button)

            self.run_button = QPushButton(tr("Recheck"))
            self.run_button.setIcon(
                QIcon.fromTheme("view-refresh")
            )
            self.run_button.setIconSize(QSize(22, 22))
            self.run_button.setMinimumHeight(34)
            self.run_button.setMinimumWidth(110)
            self.run_button.setToolTip(tr(
                "Inspect the selected images again using fresh observations."
            ))
            controls.addWidget(self.run_button)
            controls.addStretch(1)

            layout.addLayout(controls)

            self.description = QLabel()
            self.description.setWordWrap(True)
            layout.addWidget(self.description)

            self.description.setToolTip(tr(
                "Passed means the selected qualified checks passed. "
                "Unsupported representations remain limited. "
                "Auxiliary validation covers qualified JPEG representations. "
                "Other formats and unsupported checks remain limited."
            ))

            # Progress state is distinct from diagnostic counts.
            progress_row = QHBoxLayout()

            self.summary = QLabel()
            summary_font = QFont(self.summary.font())
            summary_font.setBold(True)
            self.summary.setFont(summary_font)
            progress_row.addWidget(self.summary, 1)

            self.progress_count = QLabel()
            progress_row.addWidget(self.progress_count)

            layout.addLayout(progress_row)

            self.progress = QProgressBar()
            self.progress.setRange(0, 0)
            self.progress.setTextVisible(False)
            self.progress.setMaximumHeight(9)
            self.progress.setAccessibleName(tr("Inspection progress"))
            layout.addWidget(self.progress)
            self.progress.hide()

            # Native summary strip with palette-aware theme icons.
            summary_grid = QGridLayout()
            summary_grid.setHorizontalSpacing(10)
            summary_grid.setVerticalSpacing(2)

            self.summary_values = {}

            groups = (
                ("passed", tr("No problems detected"), "dialog-ok-apply"),
                ("advisories", tr("Advisories"), "dialog-information"),
                ("warnings", tr("Warnings"), "dialog-warning"),
                ("damaged", tr("Damaged or empty"), "dialog-error"),
                ("failed", tr("Failed checks"), "dialog-error"),
                ("incomplete", tr("Not fully checked"), "dialog-information"),
            )

            for column, (key, title, icon_name) in enumerate(groups):
                from kim_ui import MetricTile

                item = MetricTile(title, icon_name)
                item.set_value("0")
                number = item.value
                caption = item.caption
                icon = item.icon

                summary_grid.addWidget(item, 0, column)
                summary_grid.setColumnStretch(column, 1)

                self.summary_values[key] = number

                caption.setCursor(Qt.PointingHandCursor)
                number.setCursor(Qt.PointingHandCursor)
                item.setCursor(Qt.PointingHandCursor)

                for control in (item, caption, number, icon):
                    control.setToolTip(
                        tr("Show matching inspection results")
                    )

                    control.mousePressEvent = (
                        lambda event, group=key:
                        self.show_summary_group(group)
                    )

            layout.addLayout(summary_grid)

            summary_separator = QFrame()
            summary_separator.setFrameShape(QFrame.HLine)
            summary_separator.setFrameShadow(QFrame.Sunken)
            layout.addWidget(summary_separator)

            filters = QHBoxLayout()

            self.search = QLineEdit()
            self.search.setPlaceholderText(
                tr("Search filenames or paths…")
            )
            self.search.setClearButtonEnabled(True)
            filters.addWidget(self.search, 1)

            filters.addWidget(QLabel(tr("Show:")))

            self.status_filter = QComboBox()
            self.status_filter.setMinimumContentsLength(23)
            filters.addWidget(self.status_filter)

            self.export_button = QToolButton()
            self.export_button.setIcon(
                QIcon.fromTheme("document-export")
            )
            self.export_button.setIconSize(QSize(20, 20))
            self.export_button.setToolTip(tr("Export inspection report…"))
            self.export_button.setAccessibleName(
                tr("Export inspection report")
            )
            self.export_button.setEnabled(False)
            self.export_button.clicked.connect(self.export_report)
            filters.addWidget(self.export_button)

            self.columns_button = QToolButton()
            self.columns_button.setIcon(
                QIcon.fromTheme("view-list-details")
            )
            self.columns_button.setIconSize(QSize(20, 20))
            self.columns_button.setToolTip(tr("Configure columns"))
            self.columns_button.setAccessibleName(
                tr("Configure inventory columns")
            )
            self.columns_button.clicked.connect(self.column_menu)
            filters.addWidget(self.columns_button)

            self.collection_button = QToolButton()

            self.collection_button.setIcon(
                QIcon.fromTheme("view-statistics")
            )

            self.collection_button.setIconSize(QSize(20, 20))

            self.collection_button.setToolTip(
                tr("Collection summary and report comparison")
            )

            self.collection_button.setAccessibleName(
                tr("Collection analysis")
            )

            self.collection_button.clicked.connect(
                self.collection_menu
            )

            self.collection_button.setEnabled(False)

            filters.addWidget(self.collection_button)

            layout.addLayout(filters)

            self.model = Model(self)
            self.proxy = Filter(self)
            self.proxy.setSourceModel(self.model)

            self.table = QTableView()
            self.table.setModel(self.proxy)
            self.table.setSelectionBehavior(
                QAbstractItemView.SelectRows
            )
            self.table.setSelectionMode(
                QAbstractItemView.ExtendedSelection
            )
            self.table.setEditTriggers(
                QAbstractItemView.NoEditTriggers
            )
            self.table.setAlternatingRowColors(True)
            self.table.setTextElideMode(Qt.ElideMiddle)
            self.table.verticalHeader().hide()
            self.table.verticalHeader().setDefaultSectionSize(28)

            header = self.table.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.Interactive)
            header.setMinimumSectionSize(65)

            widths = (
                320, 120, 245, 125, 100, 120, 140, 85,
                90, 95, 110, 125,
            )

            for column, width in enumerate(widths):
                self.table.setColumnWidth(column, width)

            header.setSectionResizeMode(0, QHeaderView.Stretch)
            header.setSectionResizeMode(1, QHeaderView.Interactive)
            header.setSectionResizeMode(2, QHeaderView.Interactive)

            status_section = header.visualIndex(2)
            header.moveSection(
                status_section, header.count() - 1
            )
            header.setSectionsMovable(False)

            self.table.setSortingEnabled(True)
            self.table.sortByColumn(0, Qt.AscendingOrder)

            # A resizable details pane, not a nine-column wall of text.
            self.splitter = QSplitter(Qt.Vertical)

            inventory_panel = QWidget()
            inventory_layout = QVBoxLayout(inventory_panel)
            inventory_layout.setContentsMargins(0, 0, 0, 0)
            inventory_layout.setSpacing(2)

            inventory_layout.addWidget(self.table, 1)

            self.inventory_action_row = (
                self.build_inventory_action_row()
            )

            inventory_layout.addWidget(
                self.inventory_action_row
            )

            self.splitter.addWidget(inventory_panel)

            self.table.selectionModel().selectionChanged.connect(
                self.refresh_inventory_actions
            )

            self.refresh_inventory_actions()

            self.detail_widget = QWidget()
            detail_layout = QVBoxLayout(self.detail_widget)
            detail_layout.setContentsMargins(0, 4, 0, 0)
            detail_layout.setSpacing(5)

            self.details_toggle = QToolButton()
            self.details_toggle.setText(tr("Image details"))
            self.details_toggle.setCheckable(True)
            self.details_toggle.setChecked(True)
            self.details_toggle.setArrowType(Qt.DownArrow)
            self.details_toggle.setToolButtonStyle(
                Qt.ToolButtonTextBesideIcon
            )
            self.details_toggle.setAutoRaise(True)

            detail_layout.addWidget(
                self.details_toggle, 0, Qt.AlignLeft
            )

            self.detail_body = QWidget()
            detail_row = QHBoxLayout(self.detail_body)
            detail_row.setContentsMargins(0, 0, 0, 0)
            detail_row.setSpacing(16)

            from PySide6.QtWidgets import (
                QTreeWidget, QTreeWidgetItem,
            )

            self.detail_splitter = QSplitter(Qt.Horizontal)
            self.detail_splitter.setChildrenCollapsible(False)

            preview_panel = QWidget()
            preview_layout = QVBoxLayout(preview_panel)
            preview_layout.setContentsMargins(0, 0, 0, 0)
            preview_layout.setSpacing(5)

            self.thumbnail = ImageCanvas()
            self.thumbnail.setMinimumSize(120, 100)
            self.display_preview(message=tr("No preview"))
            self.thumbnail.setMaximumWidth(16777215)

            preview_layout.addWidget(self.thumbnail, 1)

            self.image_summary = QLabel()
            self.image_summary.setWordWrap(True)
            self.image_summary.setTextFormat(Qt.PlainText)
            self.image_summary.setTextInteractionFlags(
                Qt.TextSelectableByMouse
            )
            from kim_ui import information_summary
            information_summary(self.image_summary, increase=0)
            preview_layout.addWidget(self.image_summary)

            self.detail_splitter.addWidget(preview_panel)

            checks_panel = QWidget()
            checks_layout = QVBoxLayout(checks_panel)
            checks_layout.setContentsMargins(0, 0, 0, 0)
            checks_layout.setSpacing(4)

            self.check_list = QTreeWidget()
            self.check_list.setHeaderLabels([
                tr("Inspection"), tr("Result"),
            ])
            self.check_list.setRootIsDecorated(False)
            self.check_list.setItemsExpandable(False)
            self.check_list.setUniformRowHeights(True)
            self.check_list.setAllColumnsShowFocus(True)
            self.check_list.setAlternatingRowColors(True)
            self.check_list.setTextElideMode(Qt.ElideRight)
            self.check_list.setMinimumWidth(250)

            check_header = self.check_list.header()

            check_header.setSectionResizeMode(
                0, QHeaderView.Stretch
            )
            check_header.setSectionResizeMode(
                1, QHeaderView.ResizeToContents
            )

            checks_layout.addWidget(self.check_list, 1)
            self.detail_splitter.addWidget(checks_panel)

            findings_panel = QWidget()
            findings_layout = QVBoxLayout(findings_panel)
            findings_layout.setContentsMargins(0, 0, 0, 0)
            findings_layout.setSpacing(4)

            self.findings_title = QLabel(tr("Findings"))
            from kim_ui import information_value
            information_value(self.findings_title, increase=1)

            findings_layout.addWidget(self.findings_title)

            from PySide6.QtWidgets import QCheckBox as HealthCheckBox

            self.technical_findings = HealthCheckBox(
                tr("Show technical diagnostics")
            )
            self.technical_findings.setChecked(False)

            findings_layout.addWidget(
                self.technical_findings
            )

            self.details = QTextBrowser()
            self.details.setFrameShape(QFrame.NoFrame)
            self.details.setOpenLinks(False)
            self.details.setOpenExternalLinks(False)
            self.details.setAccessibleName(
                tr("Selected inspection findings")
            )

            findings_layout.addWidget(self.details, 1)

            self.detail_splitter.addWidget(findings_panel)

            self.detail_splitter.setStretchFactor(0, 2)
            self.detail_splitter.setStretchFactor(1, 3)
            self.detail_splitter.setStretchFactor(2, 5)
            self.detail_splitter.setSizes([260, 340, 540])

            self.check_item_type = QTreeWidgetItem
            self.diagnostic_fragments = {}
            self.complete_details_html = ""

            self.grouped_findings_button = QPushButton(
                tr("Grouped findings…")
            )

            self.grouped_findings_button.setIcon(
                QIcon.fromTheme("view-list-details")
            )

            self.grouped_findings_button.setToolTip(
                tr("Group recurring diagnostics across inspected images")
            )

            self.grouped_findings_button.clicked.connect(
                self.show_grouped_findings
            )

            checks_layout.insertWidget(
                0, self.grouped_findings_button
            )

            self.selected_diagnostic_results = {}

            self.technical_findings.toggled.connect(
                lambda: self.show_check_findings(
                    self.check_list.currentItem()
                )
            )

            self.check_list.currentItemChanged.connect(
                self.show_check_findings
            )

            detail_row.addWidget(self.detail_splitter, 1)
            detail_layout.addWidget(self.detail_body, 1)

            self.splitter.addWidget(self.detail_widget)
            self.splitter.setChildrenCollapsible(False)
            self.splitter.setStretchFactor(0, 3)
            self.splitter.setStretchFactor(1, 2)
            self.splitter.setSizes([320, 230])

            self.expanded_detail_height = 230

            self.details_toggle.toggled.connect(
                self.toggle_details
            )

            layout.addWidget(self.splitter, 1)

            self.notice = QLabel()
            self.notice.setWordWrap(True)
            self.notice.setTextFormat(Qt.PlainText)
            self.notice.hide()
            layout.addWidget(self.notice)

            self.buttons = QDialogButtonBox()

            self.review = self.buttons.addButton(
                tr("Review corrections…"),
                QDialogButtonBox.ActionRole,
            )
            style_button(
                self.review, "apply", workflow_colors=True
            )

            self.cancel = self.buttons.addButton(
                QDialogButtonBox.Cancel
            )
            self.close_button = self.buttons.addButton(
                QDialogButtonBox.Close
            )

            for button in (self.cancel, self.close_button):
                style_button(
                    button, "cancel", workflow_colors=True
                )

            self.review.setEnabled(False)
            self.close_button.hide()

            layout.addWidget(self.buttons)

            self.timer = QTimer(self)
            self.timer.setInterval(40)
            self.timer.timeout.connect(self.drain)

            self.search.textChanged.connect(self.apply_filter)
            self.status_filter.currentIndexChanged.connect(
                self.apply_filter
            )
            self.mode.currentIndexChanged.connect(
                self.change_mode
            )
            self.run_button.clicked.connect(
                lambda checked=False:
                    self.start_scan(fresh=True)
            )
            self.review.clicked.connect(self.open_review)
            self.cancel.clicked.connect(self.cancel_scan)
            self.close_button.clicked.connect(self.reject)

            self.table.selectionModel().currentChanged.connect(
                self.show_details
            )

            self.table.setContextMenuPolicy(
                Qt.CustomContextMenu
            )

            self.table.customContextMenuRequested.connect(
                self.result_menu
            )

            remember_dialog_size(
                self, "ImageHealthInspectorV3", QSize(1020, 780)
            )

            detail_state = self.settings.value(
                "detailSplitter"
            )

            if detail_state:
                self.detail_splitter.restoreState(detail_state)

            state = self.settings.value("splitter")
            if state:
                self.splitter.restoreState(state)

            self.details_toggle.setChecked(
                self.settings.value(
                    "detailsExpanded", True, type=bool
                )
            )

            self.finished.connect(
                lambda *_: self.save_presentation()
            )

            self.change_mode()
            QTimer.singleShot(0, self.start_scan)

        def save_presentation(self):
            self.settings.setValue(
                "splitter", self.splitter.saveState()
            )

            self.settings.setValue(
                "detailSplitter",
                self.detail_splitter.saveState(),
            )
            self.settings.setValue(
                "detailsExpanded",
                self.details_toggle.isChecked(),
            )

        def toggle_details(self, expanded):
            sizes = self.splitter.sizes()
            total = sum(sizes)

            if expanded:
                self.detail_body.show()
                self.details_toggle.setArrowType(Qt.DownArrow)
                self.detail_widget.setMaximumHeight(16777215)

                height = min(
                    max(190, self.expanded_detail_height),
                    max(190, total // 2),
                )

                self.splitter.setSizes([
                    max(100, total - height), height
                ])

                current = self.table.currentIndex()
                if current.isValid():
                    self.show_details(current)

            else:
                self.expanded_detail_height = max(
                    190, sizes[1]
                )

                self.preview_pending = None

                if self.preview_worker is not None:
                    self.preview_worker.requestInterruption()

                self.detail_body.hide()
                self.details_toggle.setArrowType(Qt.RightArrow)

                height = self.details_toggle.sizeHint().height() + 10
                self.detail_widget.setMaximumHeight(height)

                self.splitter.setSizes([
                    max(100, total - height), height
                ])

        def choose_custom_checks(self):
            chooser = QDialog(self)

            chooser.setWindowTitle(
                tr("KIMng - Choose image health checks")
            )
            chooser.setMinimumWidth(480)

            layout = QVBoxLayout(chooser)
            layout.setContentsMargins(16, 16, 16, 16)
            layout.setSpacing(10)

            explanation = QLabel(tr(
                "Select the inspections you want to perform. "
                "Required checks are included automatically."
            ))

            explanation.setWordWrap(True)
            layout.addWidget(explanation)

            controls = QHBoxLayout()
            controls.setSpacing(8)

            select_all = QPushButton(tr("Select all"))
            select_none = QPushButton(tr("Clear selection"))

            button_width = max(
                select_all.sizeHint().width(),
                select_none.sizeHint().width(),
            )

            select_all.setMinimumWidth(button_width)
            select_none.setMinimumWidth(button_width)

            controls.addWidget(select_all)
            controls.addWidget(select_none)
            controls.addStretch(1)

            layout.addLayout(controls)
            layout.addSpacing(4)

            explicit = set(
                (custom_checks - {profile_key}) or {"extensions", "integrity"}
            )
            saved = self.settings.value("lastCustomChecks", [])
            if isinstance(saved, str):
                saved = [saved]
            if isinstance(saved, (list, tuple)):
                restored = {
                    key for key in saved
                    if isinstance(key, str) and key in check_titles and key != profile_key
                }
                if restored:
                    explicit.clear()
                    explicit.update(restored)

            import json

            from PySide6.QtWidgets import (
                QInputDialog as ProfileInputDialog,
            )

            builtins = {
                "quick": (
                    tr("Quick integrity check"),
                    {"extensions", "integrity"},
                ),
                "raster": (
                    tr("Raster integrity"),
                    {"extensions", "integrity", "decoding"},
                ),
                "metadata": (
                    tr("Metadata quality"),
                    {
                        "metadata", "properties",
                        "previews", "sidecars",
                    },
                ),
                "delivery": (
                    tr("Image delivery"),
                    {
                        "extensions", "integrity", "decoding",
                        "icc", "metadata", "properties",
                    },
                ),
                "raw": (
                    tr("Photographic RAW inspection"),
                    {
                        "extensions", "integrity", "decoding",
                        "metadata", "properties", "sidecars",
                    },
                ),
                "animation": (
                    tr("Animation inspection"),
                    {
                        "extensions", "integrity",
                        "decoding", "animation",
                    },
                ),
                "complete": (
                    tr("Complete inspection"),
                    set(check_titles) - {profile_key},
                ),
            }

            presets = {}

            try:
                stored = json.loads(
                    self.settings.value(
                        "customProfiles", "{}"
                    )
                )
            except (TypeError, ValueError):
                stored = {}

            if isinstance(stored, dict):
                for name, keys in stored.items():
                    if (
                        isinstance(name, str)
                        and name.strip()
                        and isinstance(keys, list)
                    ):
                        valid = {
                            key for key in keys
                            if isinstance(key, str)
                            and key in check_titles and key != profile_key
                        }

                        if valid:
                            presets[name] = valid

            profile_row = QHBoxLayout()

            profile_label = QLabel(tr("Saved checks:"))
            profile_row.addWidget(profile_label)

            profile_box = QComboBox()
            profile_label.setBuddy(profile_box)
            profile_row.addWidget(profile_box, 1)

            save_profile = QPushButton(tr("Save as…"))
            delete_profile = QPushButton(tr("Delete"))

            profile_row.addWidget(save_profile)
            profile_row.addWidget(delete_profile)

            layout.addLayout(profile_row)

            checkboxes = {}
            required_labels = {}

            from PySide6.QtWidgets import QGroupBox

            categories = (
                (
                    tr("File and image"),
                    ("extensions", "integrity", "decoding",
                     "properties", "icc"),
                ),
                (
                    tr("Metadata and embedded content"),
                    ("metadata", "sidecars", "previews",
                     "hdr", "motion", "animation"),
                ),
            )

            columns = QHBoxLayout()

            for heading, keys in categories:
                group = QGroupBox(heading)
                group.setAlignment(Qt.AlignLeft)
                grid = QGridLayout(group)

                for index, key in enumerate(keys):
                    checkbox = QCheckBox(check_titles[key])
                    checkbox.setTristate(True)

                    required_label = QLabel(tr("Required"))
                    required_label.setAccessibleName(
                        check_titles[key] + " " + tr("Required")
                    )

                    checkboxes[key] = checkbox
                    required_labels[key] = required_label

                    grid.addWidget(checkbox, index, 0)
                    grid.addWidget(required_label, index, 1)

                grid.setColumnStretch(0, 1)
                grid.setRowStretch(len(keys), 1)
                columns.addWidget(group, 1)

            layout.addLayout(columns)

            from kim_metadata_audit import (
                available_metadata_profiles,
                read_metadata_profile_document,
                metadata_profile_audit,
            )

            profile_group = QGroupBox(
                tr("Check against a metadata profile")
            )
            profile_group.setCheckable(True)
            profile_group.setChecked(False)
            profile_group.setAlignment(Qt.AlignLeft)
            profile_layout = QGridLayout(profile_group)

            metadata_box = QComboBox()
            operation_box = QComboBox()

            operation_box.addItems([
                "Check fields and values",
                "Check populated",
                "Check absence",
            ])

            profile_error = ""

            try:
                document = read_metadata_profile_document()
                for profile in available_metadata_profiles(document):
                    metadata_box.addItem(profile["name"], profile)
            except (ValueError, OSError) as error:
                profile_error = str(error)

            previous_profile = getattr(
                self, "health_profile_name", ""
            )
            previous_operation = getattr(
                self, "health_profile_operation",
                "Check fields and values",
            )

            index = metadata_box.findText(previous_profile)
            if index >= 0:
                metadata_box.setCurrentIndex(index)

            operation_box.setCurrentText(previous_operation)

            if (
                profile_key in custom_checks
                and index >= 0
            ):
                profile_group.setChecked(True)

            from kim_ui import edit_metadata_profile
            profile_details = QPushButton(
                QIcon.fromTheme("document-edit"),
                tr("Edit profile…"),
            )

            profile_details.clicked.connect(
                lambda: edit_metadata_profile(metadata_box, chooser)
            )

            metadata_label = QLabel(tr("Profile:"))
            metadata_label.setBuddy(metadata_box)

            operation_label = QLabel(tr("Check:"))
            operation_label.setBuddy(operation_box)

            profile_layout.addWidget(metadata_label, 0, 0)
            profile_layout.addWidget(metadata_box, 0, 1)
            profile_layout.addWidget(profile_details, 0, 2)
            profile_layout.addWidget(operation_label, 1, 0)
            profile_layout.addWidget(operation_box, 1, 1, 1, 2)
            profile_layout.setColumnStretch(1, 1)

            profile_summary = QLabel()
            profile_summary.setWordWrap(True)
            profile_summary.setTextFormat(Qt.PlainText)
            profile_layout.addWidget(profile_summary, 2, 0, 1, 3)

            layout.addWidget(profile_group)

            note = QLabel(tr(
                "Partially checked items are required preliminary "
                "checks. Click one to include it as an independent "
                "inspection result."
            ))

            note.setWordWrap(True)
            layout.addWidget(note)

            buttons = QDialogButtonBox(
                QDialogButtonBox.Ok | QDialogButtonBox.Cancel
            )

            style_button_box(
                buttons, workflow_colors=True
            )

            ok = buttons.button(QDialogButtonBox.Ok)
            ok.setText(tr("Use selected checks"))

            def update():
                automatic = (
                    custom_dependencies(explicit) - explicit
                )

                for key, checkbox in checkboxes.items():
                    required = key in automatic

                    if key in explicit:
                        state = Qt.CheckState.Checked
                    elif required:
                        state = Qt.CheckState.PartiallyChecked
                    else:
                        state = Qt.CheckState.Unchecked

                    previous = checkbox.blockSignals(True)

                    try:
                        checkbox.setCheckState(state)
                        required_labels[key].setVisible(required)

                    finally:
                        checkbox.blockSignals(previous)

                enabled = profile_group.isChecked()
                selected_profile = metadata_box.currentData()
                profile_details.setEnabled(bool(selected_profile))

                valid = True
                summary = ""

                if selected_profile:
                    fields = selected_profile["fields"]
                    values = sum(
                        field["value"] is not None
                        for field in fields
                    )

                    summary = (
                        f"{len(fields)} fields · "
                        f"{values} specified values"
                    )

                    if enabled:
                        try:
                            metadata_profile_audit(
                                selected_profile,
                                operation_box.currentText(),
                            )
                        except ValueError as error:
                            summary = str(error)
                            valid = False
                else:
                    summary = (
                        profile_error or
                        tr("No metadata profiles available.")
                    )
                    valid = not enabled

                profile_summary.setText(summary)
                ok.setEnabled(valid and (bool(explicit) or enabled))
                save_profile.setEnabled(bool(explicit))

            def changed(key):
                if key in explicit:
                    explicit.remove(key)
                else:
                    explicit.add(key)

                update()

            def set_all(checked):
                explicit.clear()
                if not checked:
                    profile_group.setChecked(False)

                if checked:
                    explicit.update(checkboxes)

                update()

            for key, checkbox in checkboxes.items():
                checkbox.clicked.connect(
                    lambda checked, name=key: changed(name)
                )

            select_all.clicked.connect(
                lambda: set_all(True)
            )

            select_none.clicked.connect(
                lambda: set_all(False)
            )

            def refresh_profiles(selected=None):
                previous = profile_box.blockSignals(True)

                try:
                    profile_box.clear()

                    profile_box.addItem(
                        tr("Custom selection"), None
                    )

                    for key, (label, checks) in builtins.items():
                        profile_box.addItem(
                            label, "builtin:" + key
                        )

                    for name in sorted(
                        presets, key=str.casefold
                    ):
                        profile_box.addItem(
                            name, "saved:" + name
                        )

                    profile_box.setCurrentIndex(
                        max(0, profile_box.findData(selected))
                    )

                finally:
                    profile_box.blockSignals(previous)

                delete_profile.setEnabled(
                    isinstance(selected, str)
                    and selected.startswith("saved:")
                    and selected[6:] in presets
                )

            def load_profile(*_):
                selected = profile_box.currentData()

                if not selected:
                    delete_profile.setEnabled(False)
                    return

                if selected.startswith("builtin:"):
                    checks = builtins[selected[8:]][1]
                else:
                    checks = presets[selected[6:]]

                explicit.clear()
                explicit.update(checks)

                delete_profile.setEnabled(
                    selected.startswith("saved:")
                )

                update()

            def save_current_profile():
                name, accepted = ProfileInputDialog.getText(
                    chooser,
                    tr("Save custom checks"),
                    tr("Profile name:"),
                )

                name = name.strip()

                if not accepted or not name:
                    return

                if len(name) > 100:
                    QMessageBox.warning(
                        chooser,
                        tr("Inspection profile"),
                        tr("Use a name of at most 100 characters."),
                    )
                    return

                if name in presets:
                    answer = QMessageBox.question(
                        chooser,
                        tr("Replace saved checks"),
                        tr("Replace the saved profile named {name}?").format(
                            name=name
                        ),
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No,
                    )

                    if answer != QMessageBox.Yes:
                        return

                presets[name] = set(explicit)
                refresh_profiles("saved:" + name)

            def remove_profile():
                selected = profile_box.currentData()

                if not selected or not selected.startswith("saved:"):
                    return

                name = selected[6:]

                answer = QMessageBox.question(
                    chooser,
                    tr("Delete inspection profile"),
                    tr("Delete the saved profile named {name}?").format(
                        name=name
                    ),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )

                if answer != QMessageBox.Yes:
                    return

                presets.pop(name, None)
                refresh_profiles()

            def mark_custom_selection():
                previous = profile_box.blockSignals(True)

                try:
                    profile_box.setCurrentIndex(0)
                finally:
                    profile_box.blockSignals(previous)

                delete_profile.setEnabled(False)

            for checkbox in checkboxes.values():
                checkbox.clicked.connect(mark_custom_selection)

            select_all.clicked.connect(mark_custom_selection)
            select_none.clicked.connect(mark_custom_selection)

            profile_group.toggled.connect(lambda *_: update())
            metadata_box.currentIndexChanged.connect(lambda *_: update())
            operation_box.currentIndexChanged.connect(lambda *_: update())
            profile_box.currentIndexChanged.connect(load_profile)
            save_profile.clicked.connect(save_current_profile)
            delete_profile.clicked.connect(remove_profile)

            refresh_profiles()

            buttons.accepted.connect(chooser.accept)
            buttons.rejected.connect(chooser.reject)

            layout.addWidget(buttons)

            update()

            layout.activate()
            chooser.adjustSize()
            available = chooser.screen().availableGeometry()
            chooser.resize(
                min(chooser.sizeHint().width(), available.width() * 9 // 10),
                min(chooser.sizeHint().height(), available.height() * 9 // 10),
            )

            if chooser.exec() != QDialog.Accepted:
                return None

            self.settings.setValue(
                "customProfiles",
                json.dumps({
                    name: sorted(keys)
                    for name, keys in presets.items()
                }, ensure_ascii=False, sort_keys=True),
            )

            self.settings.setValue(
                "lastCustomChecks", sorted(explicit)
            )
            selected_checks = set(explicit)
            self.health_profile = None

            if profile_group.isChecked():
                selected_profile = metadata_box.currentData()

                self.health_profile = metadata_profile_audit(
                    selected_profile, operation_box.currentText()
                )
                self.health_profile_name = selected_profile["name"]
                self.health_profile_operation = operation_box.currentText()
                selected_checks.add(profile_key)

            return selected_checks

        def edit_custom_checks(self):
            if self.worker is not None:
                return

            chosen = self.choose_custom_checks()

            if chosen is None:
                return

            custom_checks.clear()
            custom_checks.update(chosen)

            required_checks["custom"] = (
                custom_dependencies(chosen)
            )

            self.custom_editing = True

            try:
                self.change_mode()
            finally:
                self.custom_editing = False

        def change_mode(self, *_):
            mode = self.mode.currentData()

            if mode == "custom":
                if not self.custom_editing:
                    chosen = self.choose_custom_checks()

                    if chosen is None:
                        previous = self.mode.findData(
                            self.model.mode
                        )

                        self.mode.blockSignals(True)
                        self.mode.setCurrentIndex(previous)
                        self.mode.blockSignals(False)
                        return

                    custom_checks.clear()
                    custom_checks.update(chosen)

                    required_checks["custom"] = (
                        custom_dependencies(chosen)
                    )

                self.description.setText(
                    tr("Selected checks: ")
                    + ", ".join(
                        title
                        for key, title in check_titles.items()
                        if key in custom_checks
                    )
                )
            else:
                self.description.setText(modes[mode][1])

            if mode == "custom" and profile_key in custom_checks:
                self.description.setText(
                    self.description.text()
                    + " · " + self.health_profile_name
                    + " · " + self.health_profile_operation
                )

            self.custom_button.setVisible(mode == "custom")

            upgrade = (
                self.complete
                and not (
                    required_checks[mode]
                    <= self.observed_checks
                )
            )

            restart = (
                not self.complete
                and self.worker is None
                and bool(self.model.rows)
            )

            visible = {0, 1, 2, 5, 6} if mode == "extensions" else {0, 1, 2}

            for column in range(self.model.columnCount()):
                self.table.setColumnHidden(
                    column, column not in visible
                )

            for column in self.optional_columns(mode):
                self.table.setColumnHidden(column, False)

            self.model.project(mode)
            self.counts = Counter(self.model.statuses)
            self.limited_coverage = sum(
                self.model.limited(number)
                for number in range(len(self.model.rows))
            )

            self.refresh_filters(reset=True)

            if self.complete:
                problems = health_problem_count(self.counts)

                index = self.status_filter.findData(
                    "attention" if problems else ""
                )
                self.status_filter.setCurrentIndex(max(0, index))

            self.refresh_summary()

            self.review.setVisible(
                mode in ("all", "extensions")
            )
            self.refresh_review()

            if restart:
                self.start_scan()
                return

            if upgrade:
                observations = {
                    row["path"]: row
                    for row in self.model.rows
                }

                self.start_scan(observations=observations)
                return

            if self.proxy.rowCount():
                self.table.setCurrentIndex(
                    self.proxy.index(0, 0)
                )

        def optional_columns(self, mode):
            value = self.settings.value(
                "columns/" + mode, ""
            )

            return {
                int(part)
                for part in str(value).split(",")
                if part.isdecimal()
                and int(part) in (3, 4, 7, 8, 9, 10, 11)
            }

        def column_menu(self):
            menu = QMenu(self)

            mode = self.mode.currentData()
            selected = self.optional_columns(mode)

            for column in (3, 4, 7, 8, 9, 10, 11):
                action = menu.addAction(
                    self.model.headers[column]
                )
                action.setCheckable(True)
                action.setChecked(column in selected)
                action.setData(column)

            action = menu.exec(
                self.columns_button.mapToGlobal(
                    self.columns_button.rect().bottomLeft()
                )
            )

            if action is None:
                return

            column = action.data()

            if action.isChecked():
                selected.add(column)
            else:
                selected.discard(column)

            self.settings.setValue(
                "columns/" + mode,
                ",".join(map(str, sorted(selected))),
            )

            self.table.setColumnHidden(
                column, column not in selected
            )

        def refresh_review(self):
            self.review.setText(
                tr("Review corrections ({count:,})…").format(
                    count=self.corrections
                )
            )

            self.review.setEnabled(
                self.complete
                and self.corrections > 0
                and self.mode.currentData() in (
                    "all", "extensions"
                )
            )

            if hasattr(self, "inventory_buttons"):
                self.refresh_inventory_actions()

        def refresh_filters(self, *, reset=False):
            wanted = self.status_filter.currentData() or ""

            keys = (
                ("correct", "mismatch", "unknown", "failure")
                if self.model.mode == "extensions"
                else (
                    "structural", "mismatch", "partial",
                    "damaged", "empty", "unknown", "failure",
                    "decode_failed",
                    "diagnostic_advisory",
                    "limited_healthy",
                    "diagnostic_warning",
                    "diagnostic_failed",
                    "not_applicable",
                )
            )

            self.status_filter.blockSignals(True)

            if reset:
                self.status_filter.clear()
                self.status_filter.addItem("", "")
                self.status_filter.addItem("", "attention")

                for key in keys:
                    self.status_filter.addItem("", key)

                for key in self.summary_values:
                    self.status_filter.addItem(
                        "", "group:" + key
                    )

                self.status_filter.addItem(
                    "", "group:coverage"
                )

            self.status_filter.setItemText(
                0, f'{tr("All results")} ({len(self.model.rows):,})'
            )

            problems = health_problem_count(self.counts)

            self.status_filter.setItemText(
                1, f'{tr("Problems and warnings")} ({problems:,})'
            )

            for i, key in enumerate(keys, 2):
                self.status_filter.setItemText(
                    i, f"{labels[key]} ({self.counts[key]:,})"
                )

            counts = health_group_counts(self.counts)

            groups = (
                ("passed", tr("No problems detected"), counts["passed"]),
                ("advisories", tr("Advisories"), counts["advisories"]),
                ("warnings", tr("Warnings"), counts["warnings"]),
                ("damaged", tr("Damaged or empty"), counts["damaged"]),
                ("failed", tr("Failed checks"), counts["failed"]),
                ("incomplete", tr("Not fully checked"), counts["incomplete"]),
                ("coverage", tr("Limited diagnostic coverage"), self.limited_coverage),
            )

            for key, title, count in groups:
                index = self.status_filter.findData("group:" + key)

                if index >= 0:
                    self.status_filter.setItemText(
                        index, f"{title} ({count:,})"
                    )

            self.status_filter.setCurrentIndex(
                max(0, self.status_filter.findData(wanted))
            )

            self.status_filter.blockSignals(False)

            if reset:
                self.apply_filter()

        def show_summary_group(self, key):
            index = self.status_filter.findData("group:" + key)

            if index >= 0:
                self.status_filter.setCurrentIndex(index)

        def apply_filter(self, *_):
            term = self.search.text().strip().casefold()
            status = self.status_filter.currentData() or ""
            self.proxy.set_filter(term, status)

        def refresh_summary(self):
            values = health_group_counts(self.counts)

            passed = values["passed"]
            warnings = values["warnings"]
            damaged = values["damaged"]
            failed = values["failed"]
            incomplete = values["incomplete"]

            for key, number in values.items():
                self.summary_values[key].setText(
                    f"{number:,}"
                )

            if self.total is None:
                self.summary.setText(
                    tr("Discovering selected images…")
                )
                self.progress_count.clear()
                return

            self.progress_count.setText(
                tr("{done:,} of {total:,} files checked").format(
                    done=self.inspected,
                    total=self.total,
                )
            )

            if self.complete and self.elapsed > 0:
                self.progress_count.setText(
                    self.progress_count.text()
                    + tr(" · {seconds:.1f} s · {rate:.1f} files/s").format(
                        seconds=self.elapsed,
                        rate=self.inspected / self.elapsed,
                    )
                )

            if self.complete:
                if passed and not (
                    warnings + damaged + failed + incomplete
                    + values["advisories"] + self.limited_coverage
                ):
                    self.summary.setText(
                        tr("All selected checks passed")
                    )
                else:
                    self.summary.setText(
                        tr("Inspection complete")
                    )

            elif self.worker is not None:
                self.summary.setText(
                    tr("Cancelling inspection…")
                    if self.worker.isInterruptionRequested()
                    else tr("Checking image health…")
                )

            else:
                self.summary.setText(
                    tr("Inspection incomplete")
                )

        def start_scan(
            self, checked=False, *,
            observations=None, fresh=False,
            fresh_paths=None,
        ):
            if self.worker is not None:
                return

            self.model.clear()
            self.complete = False
            self.refresh_inventory_actions()
            self.started_at = monotonic()
            self.elapsed = 0.0
            self.inspected = 0
            self.total = None
            self.counts.clear()
            self.limited_coverage = 0
            self.corrections = 0

            self.clear_check_details()
            self.display_preview(message=tr("No preview"))
            self.preview_pending = None
            self.preview_path = ""

            if self.preview_worker is not None:
                self.preview_worker.requestInterruption()

            self.notice.hide()

            self.mode.setEnabled(False)
            self.custom_button.setEnabled(False)
            self.run_button.setEnabled(False)
            self.export_button.setEnabled(False)
            self.collection_button.setEnabled(False)
            self.review.setEnabled(False)
            self.cancel.setEnabled(True)
            self.cancel.show()
            self.close_button.hide()

            self.refresh_filters(reset=True)
            self.status_filter.setCurrentIndex(0)

            self.progress.setRange(0, 0)
            self.progress.show()
            self.refresh_summary()

            self.worker = Scan(
                self, self.mode.currentData(), observations
            )

            self.worker.health_cache = None
            self.worker.cache_validator = ""

            self.worker.cache_enabled = (
                self.settings.value(
                    "persistentHealthCache", False, type=bool
                )
            )

            self.worker.fresh = fresh

            self.worker.fresh_paths = frozenset(
                fresh_paths or ()
            )

            self.worker.discovered.connect(self.discovered)
            self.worker.finished.connect(self.drain)

            self.timer.start()
            self.worker.start()

        def discovered(self, total):
            self.total = total
            self.progress.setRange(0, max(1, total))
            self.refresh_summary()

        def drain(self):
            worker = self.worker
            if worker is None:
                return

            batch = []

            for _ in range(128):
                try:
                    batch.append(worker.results.get_nowait())
                except Empty:
                    break

            if batch:
                self.inspected += len(batch)

                rows = [row for row in batch if row is not None]

                self.model.append(rows)

                first = len(self.model.rows) - len(rows)

                self.limited_coverage += sum(
                    self.model.limited(number)
                    for number in range(
                        first, len(self.model.rows)
                    )
                )

                if rows:
                    self.counts.update(
                        self.model.statuses[-len(rows):]
                    )

                self.corrections += sum(
                    bool(eligible(row))
                    and row["path"] not in self.excluded_corrections
                    for row in rows
                )

                self.refresh_filters()
                self.refresh_summary()
                self.progress.setValue(self.inspected)

            if worker.isRunning() or not worker.results.empty():
                return

            self.timer.stop()
            worker.wait()
            self.progress.hide()

            self.complete = (
                worker.complete
                and self.inspected == worker.total
            )

            self.observed_checks = (
                worker.required
                if self.complete
                else frozenset()
            )

            if not self.complete:
                self.notice.setText(
                    worker.error or tr(
                        "Inspection cancelled. Completed results "
                        "are retained. Corrections are unavailable."
                    )
                )
                self.notice.show()

            self.worker = None
            worker.deleteLater()

            if self.started_at is not None:
                self.elapsed = monotonic() - self.started_at

            self.mode.setEnabled(True)
            self.custom_button.setEnabled(True)
            self.run_button.setEnabled(True)
            self.export_button.setEnabled(
                bool(self.model.rows)
            )

            self.collection_button.setEnabled(
                bool(self.model.rows)
            )
            self.cancel.hide()
            self.close_button.show()
            self.refresh_review()
            self.refresh_summary()

            if self.complete:
                problems = health_problem_count(self.counts)

                index = self.status_filter.findData(
                    "attention" if problems else ""
                )

                self.status_filter.setCurrentIndex(max(0, index))

            if self.closing:
                self.reject()
                return

            if (
                self.proxy.rowCount()
                and not self.table.currentIndex().isValid()
            ):
                self.table.setCurrentIndex(
                    self.proxy.index(0, 0)
                )

        def show_collection_summary(self):
            from kim_health_findings import summarize_health_collection

            from PySide6.QtWidgets import (
                QTableWidget, QTableWidgetItem,
            )

            records = self.report_rows(export_messages=False)

            dialog = QDialog(self)
            dialog.setWindowTitle(
                tr("KIMng - Image Health - Collection summary")
            )

            layout = QVBoxLayout(dialog)

            controls = QHBoxLayout()
            controls.addWidget(QLabel(tr("Group by:")))

            grouping = QComboBox()
            grouping.addItem(tr("Directory"), "directory")
            grouping.addItem(tr("Image format"), "format")
            grouping.addItem(tr("Camera manufacturer"), "make")
            grouping.addItem(tr("Camera model"), "model")
            controls.addWidget(grouping, 1)

            layout.addLayout(controls)

            summary = QLabel()
            layout.addWidget(summary)

            class FileSizeItem(QTableWidgetItem):
                def __init__(self, size):
                    self.size = size

                    super().__init__(format_health_size(size))
                    self.setToolTip(f"{size:,} bytes")
                    self.setData(Qt.UserRole, size)

                def __lt__(self, other):
                    if isinstance(other, FileSizeItem):
                        return self.size < other.size

                    return super().__lt__(other)

            table = QTableWidget()
            table.setColumnCount(8)

            table.setHorizontalHeaderLabels([
                tr("Group"),
                tr("Images"),
                tr("With warnings"),
                tr("With advisories"),
                tr("With errors"),
                tr("Limited coverage"),
                tr("File size"),
                tr("Processing time (s)"),
            ])

            table.setEditTriggers(
                QAbstractItemView.NoEditTriggers
            )

            table.setSelectionBehavior(
                QAbstractItemView.SelectRows
            )

            table.setAlternatingRowColors(True)
            table.verticalHeader().hide()

            header = table.horizontalHeader()
            header.setSectionResizeMode(
                0, QHeaderView.Stretch
            )

            for column in range(1, 8):
                header.setSectionResizeMode(
                    column, QHeaderView.ResizeToContents
                )

            layout.addWidget(table, 1)

            explanation = QLabel(tr(
                "Counts represent affected images, not individual "
                "diagnostics. Categories may overlap. "
                "Processing time sums per-image worker times; "
                "parallel processing means it may exceed elapsed time."
            ))

            explanation.setWordWrap(True)
            layout.addWidget(explanation)

            processing = QLabel()
            processing.setWordWrap(True)

            layout.addWidget(processing)

            def populate(*_):
                groups = summarize_health_collection(
                    records,
                    group_by=grouping.currentData(),
                )

                table.setSortingEnabled(False)
                table.setRowCount(len(groups))

                for number, group in enumerate(groups):
                    item = QTableWidgetItem(group["name"])
                    item.setToolTip(group["name"])
                    table.setItem(number, 0, item)

                    for column, key in enumerate((
                        "images", "warnings", "advisories",
                        "failed", "limited", "bytes",
                        "processing_seconds",
                    ), 1):
                        if key == "bytes":
                            item = FileSizeItem(group[key])

                        else:
                            item = QTableWidgetItem()

                            item.setData(
                                Qt.DisplayRole,
                                round(group[key], 2)
                                if key == "processing_seconds"
                                else group[key]
                            )

                        item.setTextAlignment(
                            Qt.AlignRight | Qt.AlignVCenter
                        )

                        table.setItem(number, column, item)

                table.setSortingEnabled(True)
                table.sortItems(1, Qt.DescendingOrder)

                from collections import Counter as CostCounter

                costs = CostCounter()

                for group in groups:
                    costs.update(group["processing_costs"])

                processing.setText(
                    tr("Processing time by inspection:")
                    + " "
                    + " · ".join(
                        (
                            tr("Format and structure")
                            if key == "preliminary"
                            else check_titles.get(key, key)
                        )
                        + f": {seconds:.2f} s"
                        for key, seconds in
                        costs.most_common()
                    )
                )

                hits = sum(
                    record.get("persistent_cache_hit", False)
                    for record in records
                )

                count = len(records)
                group_count = len(groups)

                image_text = (
                    tr("1 inspected image")
                    if count == 1
                    else tr("{count:,} inspected images").format(
                        count=count
                    )
                )

                group_text = (
                    tr("in 1 group.")
                    if group_count == 1
                    else tr("in {count:,} groups.").format(
                        count=group_count
                    )
                )

                cache_message = (
                    tr("Persistent cache disabled.")
                    if not self.settings.value(
                        "persistentHealthCache", False, type=bool
                    )
                    else tr(
                        "{count:,} reused saved inspection results."
                    ).format(count=hits)
                    if hits
                    else tr("No saved inspection results reused.")
                )

                summary.setText(
                    image_text + " " + group_text
                    + " " + cache_message
                )

            grouping.currentIndexChanged.connect(populate)

            buttons = QDialogButtonBox(
                QDialogButtonBox.Close
            )
            buttons.rejected.connect(dialog.reject)

            layout.addWidget(buttons)

            populate()

            remember_dialog_size(
                dialog,
                "ImageHealthCollectionSummary",
                QSize(1050, 560),
            )

            dialog.exec()

        def compare_previous_report(self):
            import json

            from kim_health_findings import compare_health_reports

            from PySide6.QtWidgets import (
                QTableWidget, QTableWidgetItem,
            )

            filename, _ = QFileDialog.getOpenFileName(
                self,
                tr("Select previous image health report"),
                str(Path.home()),
                tr("JSON report (*.json)"),
            )

            if not filename:
                return

            try:
                # Bound untrusted report input.
                with Path(filename).open("rb") as stream:
                    payload = stream.read(64 * 1024**2 + 1)

                if len(payload) > 64 * 1024**2:
                    raise ValueError(
                        tr("The report exceeds the 64 MiB import limit.")
                    )

                previous = json.loads(payload)

                result = compare_health_reports(previous, {
                    "inspection": self.model.mode,
                    "complete": self.complete,
                    "results": self.report_rows(),
                })

            except (
                OSError, ValueError, TypeError,
                KeyError, AttributeError,
            ) as exc:
                QMessageBox.warning(
                    self, tr("Compare reports"), str(exc)
                )
                return

            dialog = QDialog(self)

            dialog.setWindowTitle(
                tr("KIMng - Image Health - Report comparison")
            )

            layout = QVBoxLayout(dialog)

            summary = QLabel(
                tr(
                    "Previous: {previous:,} images · "
                    "Current: {current:,} images · "
                    "In both: {common:,} images · "
                    "Changes: {changes:,}"
                ).format(
                    previous=result["previous"],
                    current=result["current"],
                    common=result["common"],
                    changes=len(result["changes"]),
                )
            )

            summary.setWordWrap(True)
            layout.addWidget(summary)

            explanation = QLabel(tr(
                "Comparison uses recorded inspection observations. "
                "An image absent from the current selection is not "
                "necessarily missing from disk. Unreported findings "
                "do not establish successful repair."
            ))

            explanation.setWordWrap(True)
            layout.addWidget(explanation)

            changes = result["changes"]

            table = QTableWidget(len(changes), 3)

            table.setHorizontalHeaderLabels([
                tr("Image"),
                tr("Change"),
                tr("Details"),
            ])

            table.setEditTriggers(
                QAbstractItemView.NoEditTriggers
            )

            table.setSelectionBehavior(
                QAbstractItemView.SelectRows
            )

            table.setAlternatingRowColors(True)
            table.verticalHeader().hide()

            for number, change in enumerate(changes):
                for column, value in enumerate((
                    change["path"],
                    change["change"],
                    change["details"],
                )):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    table.setItem(number, column, item)

            header = table.horizontalHeader()

            header.setSectionResizeMode(
                0, QHeaderView.Interactive
            )
            header.resizeSection(0, 340)

            header.setSectionResizeMode(
                1, QHeaderView.ResizeToContents
            )

            header.setSectionResizeMode(
                2, QHeaderView.Stretch
            )

            table.setSortingEnabled(True)

            layout.addWidget(table, 1)

            buttons = QDialogButtonBox(
                QDialogButtonBox.Close
            )

            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)

            remember_dialog_size(
                dialog,
                "ImageHealthReportComparison",
                QSize(1100, 650),
            )

            dialog.exec()

        def collection_menu(self):
            menu = QMenu(self)

            summary = menu.addAction(
                tr("Collection summary…")
            )

            compare = menu.addAction(
                tr("Compare previous report…")
            )

            menu.addSeparator()

            cache = menu.addAction(
                tr("Reuse saved inspection results")
            )

            cache.setCheckable(True)

            cache.setChecked(
                self.settings.value(
                    "persistentHealthCache", False, type=bool
                )
            )

            cache.setToolTip(
                tr(
                    "Reuse qualified structural and decoding results "
                    "during subsequent inspections. Metadata and "
                    "sidecars are always checked separately."
                )
            )

            cache.toggled.connect(
                lambda enabled: self.settings.setValue(
                    "persistentHealthCache", enabled
                )
            )

            summary.setEnabled(bool(self.model.rows))
            compare.setEnabled(self.complete)

            try:
                selected = menu.exec(
                    self.collection_button.mapToGlobal(
                        self.collection_button.rect().bottomLeft()
                    )
                )

                if selected == summary:
                    self.show_collection_summary()

                elif selected == compare:
                    self.compare_previous_report()

            finally:
                menu.deleteLater()

        def show_grouped_findings(self):
            if not self.complete or self.worker is not None:
                return

            from PySide6.QtWidgets import (
                QCheckBox, QDialog, QDialogButtonBox,
                QHeaderView, QLabel, QSplitter,
                QTextBrowser, QTreeWidget, QTreeWidgetItem,
                QVBoxLayout, QWidget,
            )
            from PySide6.QtCore import QItemSelectionModel

            dialog = QDialog(self)
            dialog.setWindowTitle(
                tr("KIMng – Image Health – Grouped findings")
            )

            layout = QVBoxLayout(dialog)

            summary = QLabel()
            summary.setWordWrap(True)
            layout.addWidget(summary)

            include_coverage = QCheckBox(
                tr("Include limited diagnostic coverage")
            )
            layout.addWidget(include_coverage)

            technical = QCheckBox(
                tr("Show technical diagnostics")
            )
            layout.addWidget(technical)

            from PySide6.QtWidgets import (
                QComboBox as FindingsComboBox,
                QLineEdit as FindingsLineEdit,
                QHBoxLayout as FindingsHBoxLayout,
            )

            filter_layout = FindingsHBoxLayout()

            finding_search = FindingsLineEdit()
            finding_search.setPlaceholderText(
                tr("Search findings or affected images…")
            )
            finding_search.setClearButtonEnabled(True)

            filter_layout.addWidget(finding_search, 1)

            finding_severity = FindingsComboBox()

            for label, value in (
                (tr("All severities"), ""),
                (tr("Errors"), "errors"),
                (tr("Warnings"), "warning"),
                (tr("Advisories"), "advisory"),
                (tr("Limited coverage"), "coverage"),
            ):
                finding_severity.addItem(label, value)

            filter_layout.addWidget(finding_severity)
            layout.addLayout(filter_layout)

            splitter = QSplitter(Qt.Vertical)

            tree = QTreeWidget()
            tree.setRootIsDecorated(False)
            tree.setAlternatingRowColors(True)
            tree.setUniformRowHeights(True)

            tree.setHeaderLabels([
                tr("Severity"),
                tr("Inspection"),
                tr("Finding"),
                tr("Images"),
            ])

            header = tree.header()

            for column in (0, 1, 3):
                header.setSectionResizeMode(
                    column, QHeaderView.ResizeToContents
                )

            header.setSectionResizeMode(
                2, QHeaderView.Stretch
            )

            splitter.addWidget(tree)

            detail = QTextBrowser()
            detail.setOpenLinks(False)
            detail.setOpenExternalLinks(False)
            splitter.addWidget(detail)

            splitter.setSizes([330, 250])
            layout.addWidget(splitter, 1)

            buttons = QDialogButtonBox()

            select_button = buttons.addButton(
                tr("Select affected images"),
                QDialogButtonBox.ActionRole,
            )

            copy_button = buttons.addButton(
                tr("Copy finding"),
                QDialogButtonBox.ActionRole,
            )

            close_button = buttons.addButton(
                QDialogButtonBox.Close
            )

            close_button.clicked.connect(dialog.reject)

            layout.addWidget(buttons)

            records = self.report_rows()
            groups = []
            grouped_by_coverage = {}

            def current_group():
                item = tree.currentItem()

                if item is None:
                    return None

                index = item.data(0, Qt.UserRole)
                return groups[index]

            def show_finding(*_):
                group = current_group()

                select_button.setEnabled(group is not None)
                copy_button.setEnabled(group is not None)

                if group is None:
                    detail.clear()
                    return

                sections = [
                    group["title"],
                    "",
                ]

                if group["explanation"]:
                    sections.extend((
                        group["explanation"],
                        "",
                    ))

                sections.append(
                    tr("Affected images: {count:,}").format(
                        count=group["count"]
                    )
                )

                sections.append("")

                # Keep full paths in the underlying model. Display
                # concise names unless technical output is requested.
                from collections import Counter

                names = Counter(
                    Path(path).name
                    for path in group["paths"]
                )

                sections.extend(
                    path
                    if technical.isChecked()
                    or names[Path(path).name] > 1
                    else Path(path).name
                    for path in group["paths"]
                )

                if technical.isChecked():
                    sections.extend((
                        "",
                        tr("Technical diagnostics"),
                        "",
                    ))

                    for message, paths in group["diagnostics"].items():
                        sections.append(
                            tr("{count} image(s): {message}").format(
                                count=len(paths),
                                message=message,
                            )
                        )

                        sections.extend(
                            "    " + path for path in paths
                        )

                        sections.append("")

                detail.setPlainText(chr(10).join(sections))
                detail.verticalScrollBar().setValue(0)

            def populate(*_):
                coverage = include_coverage.isChecked()

                if coverage not in grouped_by_coverage:
                    grouped_by_coverage[coverage] = group_health_findings(
                        records, coverage
                    )

                groups[:] = grouped_by_coverage[coverage]

                severity = finding_severity.currentData()
                term = finding_search.text().strip().casefold()

                def matches(group):
                    status = group["severity"]

                    if severity == "errors":
                        if status not in ("failed", "failure"):
                            return False
                    elif severity == "coverage":
                        if status not in ("limited", "unchecked"):
                            return False
                    elif severity and status != severity:
                        return False

                    if not term:
                        return True

                    return (
                        term in group["title"].casefold()
                        or term in group["explanation"].casefold()
                        or any(
                            term in message.casefold()
                            for message in group["diagnostics"]
                        )
                        or any(
                            term in path.casefold()
                            for path in group["paths"]
                        )
                    )

                groups[:] = [
                    group for group in groups
                    if matches(group)
                ]

                affected = {
                    path
                    for group in groups
                    for path in group["paths"]
                }

                summary.setText(tr(
                    "{groups:,} distinct findings across "
                    "{images:,} images."
                ).format(
                    groups=len(groups),
                    images=len(affected),
                ))

                tree.blockSignals(True)

                try:
                    tree.clear()

                    items = []

                    for index, group in enumerate(groups):
                        item = QTreeWidgetItem([
                            result_labels.get(
                                group["severity"],
                                group["severity"],
                            ),
                            check_titles.get(
                                group["check"],
                                group["check"],
                            ),
                            group["title"],
                            str(group["count"]),
                        ])

                        item.setData(0, Qt.UserRole, index)
                        item.setToolTip(2, group["message"])
                        item.setTextAlignment(
                            3, Qt.AlignRight | Qt.AlignVCenter
                        )

                        items.append(item)

                    tree.addTopLevelItems(items)

                    if items:
                        tree.setCurrentItem(items[0])

                finally:
                    tree.blockSignals(False)

                show_finding()

            def select_affected():
                group = current_group()

                if group is None:
                    return

                affected = set(group["paths"])

                # Clear restrictive filters so every affected
                # source can be selected in the existing model.
                self.search.clear()
                self.status_filter.setCurrentIndex(0)

                selection = self.table.selectionModel()
                selection.clearSelection()

                first = None

                for number, row in enumerate(self.model.rows):
                    if row["path"] not in affected:
                        continue

                    index = self.proxy.mapFromSource(
                        self.model.index(number, 0)
                    )

                    if not index.isValid():
                        continue

                    selection.select(
                        index,
                        QItemSelectionModel.Select
                        | QItemSelectionModel.Rows,
                    )

                    if first is None:
                        first = index

                if first is not None:
                    selection.setCurrentIndex(
                        first, QItemSelectionModel.NoUpdate
                    )
                    self.table.scrollTo(first)

                dialog.accept()

            def copy_finding():
                QApplication.clipboard().setText(
                    detail.toPlainText()
                )

            tree.currentItemChanged.connect(show_finding)
            include_coverage.toggled.connect(populate)

            finding_search.textChanged.connect(populate)

            def severity_changed(*_):
                if (
                    finding_severity.currentData() == "coverage"
                    and not include_coverage.isChecked()
                ):
                    include_coverage.setChecked(True)
                    return

                populate()

            finding_severity.currentIndexChanged.connect(
                severity_changed
            )
            technical.toggled.connect(show_finding)
            select_button.clicked.connect(select_affected)
            copy_button.clicked.connect(copy_finding)

            populate()

            remember_dialog_size(
                dialog, "ImageHealthGroupedFindings", QSize(980, 700)
            )

            dialog.exec()

        def clear_check_details(self):
            previous = self.check_list.blockSignals(True)

            try:
                self.check_list.clear()
            finally:
                self.check_list.blockSignals(previous)

            self.diagnostic_fragments.clear()
            self.selected_diagnostic_results.clear()
            self.complete_details_html = ""
            self.image_summary.clear()
            self.findings_title.setText(tr("Findings"))
            self.details.clear()

        def show_check_findings(self, current, previous=None):
            from html import escape

            if current is None:
                self.findings_title.setText(tr("Findings"))
                self.details.clear()
                return

            key = current.data(0, Qt.UserRole)

            title, original_html = self.diagnostic_fragments.get(
                key, ("", "")
            )

            self.findings_title.setText(
                title or tr("Findings")
            )

            result = self.selected_diagnostic_results.get(key, {})

            groups = group_health_findings([{
                "path": "",
                "checks": {key: result},
            }], include_coverage=True) if result else []

            if (
                key == profile_key
                or self.technical_findings.isChecked()
                or not groups
            ):
                self.details.setHtml(original_html)
            else:
                sections = []

                for group in groups:
                    sections.append(
                        "<p><b>"
                        + escape(group["title"])
                        + "</b> &nbsp; "
                        + escape(result_labels.get(
                            group["severity"], group["severity"]
                        ))
                        + "</p>"
                    )

                    if group["explanation"]:
                        sections.append(
                            "<p>"
                            + escape(group["explanation"])
                            + "</p>"
                        )

                    count = len(group["diagnostics"])

                    if count > 1:
                        sections.append(
                            "<p><small>"
                            + escape(tr(
                                "{count} technical diagnostics"
                            ).format(count=count))
                            + "</small></p>"
                        )

                self.details.setHtml("".join(sections))

            self.details.verticalScrollBar().setValue(0)
            self.details.horizontalScrollBar().setValue(0)

        def show_details(self, current, previous=None):
            if not current.isValid():
                self.clear_check_details()
                self.preview_path = ""
                self.preview_pending = None
                self.display_preview(message=tr("No preview"))
                return

            index = self.proxy.mapToSource(current)

            if not index.isValid():
                return

            row = self.model.rows[index.row()]
            mode = self.model.mode

            def safe(value):
                return escape(str(value))

            filename = Path(row["path"]).name

            technical = [
                row.get("format") or tr("Unknown format")
            ]

            if row.get("dimensions"):
                technical.append(row["dimensions"])

            size = row.get("size")

            if isinstance(size, int):
                technical.append(format_health_size(size))

            html = [
                '<p style="font-size:large;margin:0;">'
                f"<b>{safe(filename)}</b></p>",
                '<p style="margin:3px 0 12px 0;">'
                f'{safe(" · ".join(technical))}</p>',
            ]

            checks = self.model.check_inventory[index.row()]
            self.selected_diagnostic_results = checks

            self.image_summary.setText(
                filename + chr(10) + " · ".join(technical)
            )

            self.image_summary.setToolTip(row["path"])

            self.diagnostic_fragments.clear()

            previous_signals = self.check_list.blockSignals(True)
            self.check_list.clear()

            dark = self.palette().color(
                QPalette.ColorRole.Base
            ).lightness() < 128

            result_colors = {
                "passed": "#49cf84" if dark else "#14864c",
                "failed": "#f56875" if dark else "#bb2737",
                "failure": "#f56875" if dark else "#bb2737",
                "warning": "#e9b35c" if dark else "#946200",
                "limited": "#6fb8ec" if dark else "#256a9d",
                "absent": self.palette().color(
                    QPalette.ColorRole.PlaceholderText
                ).name(),
                "unchecked": self.palette().color(
                    QPalette.ColorRole.PlaceholderText
                ).name(),
                'advisory': "#6fb8ec" if dark else "#256a9d",
            }

            visible_checks = visible_health_checks(mode)

            html.append(
                '<table cellspacing="4" cellpadding="3">'
            )

            severity = {
                "failed": 0,
                "failure": 0,
                "warning": 1,
                "limited": 2,
                "unchecked": 3,
                "passed": 4,
                "absent": 5,
                "not_applicable": 6,
                'advisory': 2,
            }

            ordered_checks = sorted(
                check_titles.items(),
                key=lambda item: severity.get(
                    checks.get(item[0], {}).get(
                        "status", "unchecked"
                    ),
                    3,
                ),
            )

            for key, title in ordered_checks:
                if key not in visible_checks:
                    continue

                result = checks.get(
                    key,
                    health_result("unchecked", ""),
                )

                status = result["status"]

                fragment_start = len(html)

                html.append(
                    "<tr>"
                    f'<td width="220" valign="top"><b>{safe(title)}</b></td>'
                    f'<td width="160" align="left" valign="top"><b>'
                    f'<span style="color:{result_colors.get(status, result_colors["absent"])}">'
                    f'{safe(result_labels[status])}</span>'
                    "</b></td>"
                    "</tr>"
                )

                if result["message"]:
                    message = result["message"]

                    if result.get("findings"):
                        message = chr(10).join(
                            result_labels[item["severity"]]
                            + ": " + item["message"]
                            for item in result["findings"]
                        )

                    # Do not repeat the old structural decoder
                    # disclaimer when decoding has its own result.
                    if key == "integrity":
                        message = message.replace(
                            " Pixel data not fully decoded.", ""
                        )

                    html.append(
                        '<tr><td colspan="2">'
                        f'{safe(message).replace(chr(10), "<br>")}</td></tr>'
                    )

                self.diagnostic_fragments[key] = (
                    title,
                    '<table cellspacing="4" cellpadding="3">'
                    + "".join(html[fragment_start:])
                    + "</table>",
                )

                item = self.check_item_type([
                    title, result_labels[status]
                ])

                item.setData(0, Qt.UserRole, key)

                item.setToolTip(0, title)
                item.setToolTip(1, result["message"])

                from PySide6.QtGui import QColor, QBrush

                item.setForeground(
                    1,
                    QBrush(QColor(
                        result_colors.get(
                            status, result_colors["absent"]
                        )
                    )),
                )

                self.check_list.addTopLevelItem(item)

            html.append("</table>")

            correction_start = len(html)

            if row.get("mismatch") and mode in (
                "all", "extensions"
            ):
                suggested = str(
                    Path(filename).with_suffix(
                        "." + row["suggested"]
                    )
                )

                html.append(
                    "<p><b>"
                    + safe(tr("Suggested filename: "))
                    + safe(suggested)
                    + "</b></p>"
                )

                if (
                    eligible(row)
                    and row["path"] in self.excluded_corrections
                ):
                    html.append(
                        "<p>" + safe(tr(
                            "Correction excluded from review."
                        )) + "</p>"
                    )

                elif eligible(row):
                    html.append(
                        "<p>"
                        + safe(tr(
                            "Correction: fix extension. "
                            "The original will be kept."
                        ))
                        + "</p>"
                    )

            if (
                "extensions" in self.diagnostic_fragments
                and len(html) > correction_start
            ):
                title, content = self.diagnostic_fragments["extensions"]

                self.diagnostic_fragments["extensions"] = (
                    title,
                    content + "".join(html[correction_start:]),
                )

            if row.get("frames"):
                html.append(
                    "<p>"
                    + safe(tr("Frames observed: "))
                    + safe(row["frames"])
                    + "</p>"
                )

            html.append(
                '<p style="font-size:small;">'
                + safe(row["path"])
                + "</p>"
            )

            self.complete_details_html = "".join(html)

            self.check_list.blockSignals(previous_signals)

            first = self.check_list.topLevelItem(0)

            if first is not None:
                self.check_list.setCurrentItem(first)
                self.show_check_findings(first)
            else:
                self.show_check_findings(None)

            self.preview_path = row["path"]
            self.preview_pending = None
            self.display_preview(message=tr("Preview unavailable"))

            if not self.details_toggle.isChecked():
                return

            if (
                row.get("stamp")
                and row.get("integrity") not in (
                    "damaged", "empty", "failure"
                )
            ):
                self.preview_pending = row

            if self.preview_worker is not None:
                self.preview_worker.requestInterruption()
            else:
                self.start_preview()

        def display_preview(self, image=None, message=""):
            self.thumbnail.image = (
                QImage(image) if image is not None else QImage()
            )
            self.thumbnail.message = message
            self.thumbnail.update()

        def start_preview(self):
            row = self.preview_pending
            self.preview_pending = None

            if row is None or self.closing:
                return

            self.display_preview(message=tr("Loading preview…"))

            expected_stamp = row["stamp"]

            def read_preview(path, size):
                source = Path(path)
                info = source.lstat()

                if ":".join(map(str, identity(info))) != expected_stamp:
                    raise ValueError(
                        tr("Image changed since inspection")
                    )

                image = self.cache.get(
                    source, source_token(info)
                )

                return image, expected_stamp

            worker = ThumbnailWorker(
                [row["path"]],
                QSize(420, 320),
                self,
                thumbnail_reader=read_preview,
            )

            self.preview_worker = worker

            start_thumbnail_worker(
                worker,
                self.preview_loaded,
                self.preview_finished,
            )

        def preview_loaded(self, path, image, stamp):
            if path != self.preview_path or self.closing:
                return

            if image is not None and not image.isNull():
                self.display_preview(image)
            else:
                self.display_preview(message=tr("Preview unavailable"))

        def preview_finished(self):
            worker = self.preview_worker
            if worker is not None:
                worker.wait()
                worker.deleteLater()

            self.preview_worker = None

            if self.thumbnail.message == tr("Loading preview…"):
                self.display_preview(message=tr("Preview unavailable"))

            self.start_preview()

        def cancel_scan(self):
            if self.worker is not None:
                self.worker.requestInterruption()
                self.cancel.setEnabled(False)
                self.summary.setText(
                    tr("Cancelling inspection…")
                )

        def report_rows(self, *, export_messages=True):
            rows = []

            mode = self.model.mode
            active = visible_health_checks(mode)

            for number, row in enumerate(self.model.rows):
                checks = self.model.check_inventory[number]

                checks = {
                    key: checks.get(
                        key,
                        health_result("unchecked", ""),
                    )
                    for key in check_titles
                    if key in active
                }

                if export_messages:
                    checks = {
                        key: (
                            dict(result, message=chr(10).join(
                                item["severity"] + ": " + item["message"]
                                for item in result["findings"]
                            ))
                            if result.get("findings") else result
                        )
                        for key, result in checks.items()
                    }

                rows.append({
                    "path": row["path"],
                    "format": row.get("format", ""),
                    "status": labels[
                        self.model.statuses[number]
                    ],
                    "dimensions": row.get("dimensions", ""),
                    "bytes": row.get("size", ""),
                    "frames": row.get("frames", ""),
                    "coverage": (
                        "limited" if health_coverage_limited(checks)
                        else "complete"
                    ),
                    "diagnostic_counts": summarize_health_checks(checks),
                    "camera": row.get("camera", {}),
                    "persistent_cache_hit": bool(
                        row.get("persistent_cache_hit", False)
                    ),
                    "processing_costs": row.get(
                        "processing_costs", {}
                    ),
                    "processing_seconds": row.get(
                        "processing_seconds", 0.0
                    ),
                    "checks": checks,
                })

            return rows

        def export_report(self):
            import csv
            import json

            from PySide6.QtWidgets import QFileDialog

            filters = tr(
                "CSV report (*.csv);;"
                "JSON report (*.json);;"
                "HTML report (*.html)"
            )

            try:
                proposed = available_report_path(Path.home())
            except (OSError, ValueError) as exc:
                QMessageBox.warning(
                    self, tr("Export report"), str(exc)
                )
                return

            while True:
                filename, selected_filter = QFileDialog.getSaveFileName(
                    self,
                    tr("Export image health report"),
                    str(proposed),
                    filters,
                    options=QFileDialog.Option.DontConfirmOverwrite,
                )

                if not filename:
                    return

                target = Path(filename)
                suffix = target.suffix.casefold()

                selected_suffix = (
                    ".json" if "JSON" in selected_filter
                    else ".html" if "HTML" in selected_filter
                    else ".csv"
                )

                if not suffix or (
                    suffix == ".csv"
                    and target.stem == proposed.stem
                ):
                    target = target.with_suffix(selected_suffix)
                    suffix = selected_suffix

                if suffix not in (".csv", ".json", ".html"):
                    QMessageBox.warning(
                        self,
                        tr("Export report"),
                        tr("Choose CSV, JSON or HTML."),
                    )
                    proposed = target
                    continue

                if os.path.lexists(target):
                    QMessageBox.warning(
                        self,
                        tr("Export report"),
                        tr("A report already exists at this location. "
                           "Choose a different filename to keep the existing report."),
                    )

                    try:
                        proposed = available_report_path(
                            target.parent, suffix
                        )
                    except (OSError, ValueError) as exc:
                        QMessageBox.warning(
                            self, tr("Export report"), str(exc)
                        )
                        return

                    continue

                break

            rows = self.report_rows()
            created = False

            # Reports never overwrite existing files or selected
            # sources. Exclusive creation also protects against
            # collisions occurring after the file dialog closes.
            try:
                with target.open(
                    "x", encoding="utf-8", newline=""
                ) as stream:
                    created = True

                    if suffix == ".json":
                        json.dump(
                            {
                                "inspection": self.model.mode,
                                "complete": self.complete,
                                "inspected": self.inspected,
                                "total": self.total,
                                "results": rows,
                            },
                            stream,
                            ensure_ascii=False,
                            indent=2,
                        )

                    elif suffix == ".csv":
                        writer = csv.writer(stream)

                        writer.writerow((
                            "Path", "Format", "Status",
                            "Dimensions", "Bytes", "Frames",
                            "Coverage", "Check", "Result", "Findings",
                        ))

                        from kim_metadata_reader import spreadsheet_safe

                        for row in rows:
                            for key, result in row["checks"].items():
                                writer.writerow([
                                    spreadsheet_safe(value)
                                    for value in (
                                        row["path"],
                                        row["format"],
                                        row["status"],
                                        row["dimensions"],
                                        row["bytes"],
                                        row["frames"],
                                        row["coverage"],
                                        check_titles.get(key, key),
                                        result["status"],
                                        result["message"],
                                    )
                                ])

                    else:
                        from kim_health_findings import write_health_html_report

                        write_health_html_report(
                            stream,
                            rows,
                            inspection=self.model.mode,
                            complete=self.complete,
                            inspected=self.inspected,
                            total=self.total,
                            check_titles=check_titles,
                        )

            except (OSError, ValueError) as exc:
                # Do not unlink by pathname after a failed write:
                # the created pathname could have been replaced.
                detail = str(exc)

                if created:
                    detail += "\\n" + tr(
                        "A partial report may remain."
                    )

                QMessageBox.warning(
                    self, tr("Export report"), detail
                )
                return

            QMessageBox.information(
                self,
                tr("Export report"),
                tr("Report saved to:") + "\\n" + str(target),
            )

        def selected_inventory_paths(self):
            paths = set()

            for item in self.table.selectionModel().selectedRows():
                index = self.proxy.mapToSource(item)

                if index.isValid():
                    paths.add(
                        self.model.rows[index.row()]["path"]
                    )

            return paths

        def recheck_health_paths(self, selected):
            if not self.complete or self.worker is not None:
                return

            selected = set(selected)

            if not selected:
                return

            observations = {
                row["path"]: row
                for row in self.model.rows
                if row["path"] not in selected
            }

            self.start_scan(
                observations=observations,
                fresh_paths=selected,
            )

        def recheck_health_group(self, group):
            if group == "coverage":
                selected = {
                    row["path"]
                    for number, row in enumerate(self.model.rows)
                    if self.model.limited(number)
                }

            else:
                statuses = HEALTH_STATUS_GROUPS[group]

                selected = {
                    row["path"]
                    for row, status in zip(
                        self.model.rows,
                        self.model.statuses,
                    )
                    if status in statuses
                }

            self.recheck_health_paths(selected)

        def copy_inventory_paths(self, full_paths):
            selected = self.selected_inventory_paths()

            paths = [
                row["path"]
                for row in self.model.rows
                if row["path"] in selected
            ]

            QApplication.clipboard().setText(
                chr(10).join(
                    path if full_paths else Path(path).name
                    for path in paths
                )
            )

        def recheck_selected(self):
            self.recheck_health_paths(
                self.selected_inventory_paths()
            )

        def set_correction_selection(self, paths, included):
            if not self.complete or self.worker is not None:
                return

            if included:
                self.excluded_corrections.difference_update(paths)
            else:
                self.excluded_corrections.update(paths)

            self.corrections = sum(
                eligible(row)
                and row["path"] not in self.excluded_corrections
                for row in self.model.rows
            )

            self.refresh_review()

            current = self.table.currentIndex()

            if current.isValid():
                self.show_details(current)

        def open_metadata_application(self, mode, paths):
            """Reuse the installed metadata application launcher."""
            from PySide6.QtCore import QProcess

            paths = sorted(set(paths))

            if mode == "browser":
                if not paths:
                    return
            elif mode == "compare":
                if len(paths) != 2:
                    return
            else:
                raise ValueError("Unsupported metadata application")

            launcher = Path(__file__).with_name(
                "kim_metadata_launch.py"
            )

            started, _ = QProcess.startDetached(
                sys.executable,
                [
                    "-B", str(launcher),
                    mode, "--", *paths,
                ],
            )

            if not started:
                QMessageBox.warning(
                    self,
                    tr("Metadata"),
                    tr("Could not start the metadata application."),
                )

        def result_menu(self, position):
            index = self.table.indexAt(position)

            if not index.isValid():
                return

            if not self.table.selectionModel().isSelected(index):
                self.table.setCurrentIndex(index)

            menu, actions, targeted, execute = (
                self.inventory_actions()
            )

            try:
                selected = menu.exec(
                    self.table.viewport().mapToGlobal(position)
                )

                execute(selected)

            finally:
                menu.deleteLater()

        def build_inventory_action_row(self):
            panel = QWidget()
            layout = QHBoxLayout(panel)

            layout.setContentsMargins(4, 3, 4, 3)
            layout.setSpacing(6)

            self.inventory_buttons = {}

            definitions = (
                ("open", tr("Open image"), "document-open"),
                ("locate", tr("Show in Dolphin"), "system-file-manager"),
                ("metadata", tr("View metadata"), "document-properties"),
                ("compare", tr("Compare metadata"), "document-compare"),
                ("copy", tr("Copy"), "edit-copy"),
                ("recheck", tr("Recheck"), "view-refresh"),
                ("corrections", tr("Corrections"), "edit-rename"),
            )

            for key, title, icon in definitions:
                button = QToolButton(panel)
                button.setText(title)
                button.setIcon(QIcon.fromTheme(icon))
                button.setToolButtonStyle(
                    Qt.ToolButtonTextBesideIcon
                )

                button.setAutoRaise(True)
                button.setToolTip(title)
                button.setAccessibleName(title)

                if key in ("copy", "recheck", "corrections"):
                    button.setArrowType(Qt.DownArrow)
                    button.setToolTip(
                        title + tr(" options")
                    )

                button.clicked.connect(
                    lambda checked=False, name=key:
                        self.invoke_inventory_action(name)
                )

                self.inventory_buttons[key] = button
                layout.addWidget(button)

            layout.addStretch(1)

            return panel

        def refresh_inventory_actions(self, *_):
            selection = self.table.selectionModel()
            count = len(selection.selectedRows())

            selected = count > 0

            self.inventory_buttons["open"].setEnabled(count == 1)
            self.inventory_buttons["locate"].setEnabled(count == 1)
            self.inventory_buttons["metadata"].setEnabled(selected)
            self.inventory_buttons["compare"].setEnabled(count == 2)
            self.inventory_buttons["copy"].setEnabled(selected)

            self.inventory_buttons["recheck"].setEnabled(
                self.complete and bool(self.model.rows)
            )

            self.inventory_buttons["corrections"].setEnabled(
                self.complete
                and selected
                and self.mode.currentData() in (
                    "all", "extensions"
                )
            )

        def invoke_inventory_action(self, key):
            menu, actions, targeted, execute = (
                self.inventory_actions()
            )

            try:
                if key in (
                    "open", "locate", "metadata", "compare"
                ):
                    execute(actions[key])
                    return

                button = self.inventory_buttons[key]

                submenu = QMenu(self)

                if key == "copy":
                    names = (
                        "copy_findings",
                        "copy_names",
                        "copy_paths",
                    )
                elif key == "recheck":
                    names = ("recheck",)
                elif key == "corrections":
                    names = ("include", "exclude")
                else:
                    return

                for name in names:
                    submenu.addAction(actions[name])

                if key == "recheck":
                    submenu.addSeparator()
                    submenu.addMenu(targeted)

                try:
                    selected = submenu.exec(
                        button.mapToGlobal(
                            button.rect().bottomLeft()
                        )
                    )

                    execute(selected)

                finally:
                    submenu.deleteLater()

            finally:
                menu.deleteLater()

        def inventory_actions(self):
            """Build the shared inventory actions and handlers."""
            menu = QMenu(self)

            copy = menu.addAction(
                QIcon.fromTheme("edit-copy"),
                tr("Copy findings"),
            )

            index = self.table.currentIndex()
            source_index = self.proxy.mapToSource(index)

            selected_paths = self.selected_inventory_paths()

            row = (
                self.model.rows[source_index.row()]
                if source_index.isValid()
                else None
            )

            if row is None or row["path"] not in selected_paths:
                row = next(
                    (
                        candidate
                        for candidate in self.model.rows
                        if candidate["path"] in selected_paths
                    ),
                    None,
                )

            path = Path(row["path"]) if row else None

            correction_paths = {
                candidate["path"]
                for candidate in self.model.rows
                if candidate["path"] in selected_paths
                and eligible(candidate)
            }

            menu.addSeparator()

            recheck = menu.addAction(
                QIcon.fromTheme("view-refresh"),
                tr("Recheck selected images"),
            )

            include = menu.addAction(
                tr("Include selected corrections")
            )

            exclude = menu.addAction(
                tr("Exclude selected corrections")
            )

            targeted_recheck = menu.addMenu(
                tr("Recheck by result")
            )

            targeted_recheck.setEnabled(self.complete)

            for group, label in (
                ("warnings", tr("Images with warnings")),
                ("failed", tr("Images with failed checks")),
                ("damaged", tr("Damaged or empty images")),
                ("incomplete", tr("Not fully checked images")),
                ("coverage", tr("Images with limited coverage")),
            ):
                action = targeted_recheck.addAction(label)

                available = (
                    self.limited_coverage
                    if group == "coverage"
                    else health_group_counts(
                        self.counts
                    ).get(group, 0)
                )

                action.setEnabled(
                    self.complete and bool(available)
                )

                action.triggered.connect(
                    lambda checked=False, group=group:
                        self.recheck_health_group(group)
                )

            copy_names = menu.addAction(
                tr("Copy selected filenames")
            )

            copy_paths = menu.addAction(
                tr("Copy selected full paths")
            )

            copy_names.setEnabled(bool(selected_paths))
            copy_paths.setEnabled(bool(selected_paths))

            include.setEnabled(
                self.complete and bool(
                    correction_paths & self.excluded_corrections
                )
            )

            exclude.setEnabled(
                self.complete and bool(
                    correction_paths - self.excluded_corrections
                )
            )

            menu.addSeparator()

            open_image = menu.addAction(
                QIcon.fromTheme("document-open"),
                tr("Open image"),
            )

            locate = menu.addAction(
                QIcon.fromTheme("system-file-manager"),
                tr("Show in Dolphin"),
            )

            menu.addSeparator()

            metadata_browser = menu.addAction(
                QIcon.fromTheme("document-properties"),
                tr("View metadata"),
            )

            metadata_compare = menu.addAction(
                tr("Compare metadata"),
            )

            metadata_browser.setEnabled(
                bool(selected_paths)
            )

            metadata_compare.setEnabled(
                len(selected_paths) == 2
            )

            metadata_compare.setToolTip(
                tr("Select exactly two images to compare metadata.")
            )

            copy.setEnabled(row is not None)
            open_image.setEnabled(
                row is not None and len(selected_paths) == 1
            )
            locate.setEnabled(
                row is not None and len(selected_paths) == 1
            )
            recheck.setEnabled(
                self.complete and bool(selected_paths)
            )

            actions = {
                "open": open_image,
                "locate": locate,
                "metadata": metadata_browser,
                "compare": metadata_compare,
                "copy_findings": copy,
                "copy_names": copy_names,
                "copy_paths": copy_paths,
                "recheck": recheck,
                "include": include,
                "exclude": exclude,
            }

            def execute(selected):
                if selected is None or not selected.isEnabled():
                    return

                if selected == copy:
                    from PySide6.QtGui import QTextDocument

                    if row is not None:
                        for number, candidate in enumerate(self.model.rows):
                            if candidate["path"] == row["path"]:
                                current = self.proxy.mapFromSource(
                                    self.model.index(number, 0)
                                )

                                if current.isValid():
                                    self.show_details(current)

                                break

                    document = QTextDocument()
                    document.setHtml(self.complete_details_html)

                    QApplication.clipboard().setText(
                        document.toPlainText()
                    )

                elif selected == copy_names:
                    self.copy_inventory_paths(False)

                elif selected == copy_paths:
                    self.copy_inventory_paths(True)

                elif selected == recheck:
                    self.recheck_selected()

                elif selected == include:
                    self.set_correction_selection(
                        correction_paths, True
                    )

                elif selected == exclude:
                    self.set_correction_selection(
                        correction_paths, False
                    )

                elif selected == metadata_browser:
                    self.open_metadata_application(
                        "browser", selected_paths
                    )

                elif selected == metadata_compare:
                    self.open_metadata_application(
                        "compare", selected_paths
                    )

                elif selected == open_image:
                    QDesktopServices.openUrl(
                        QUrl.fromLocalFile(str(path))
                    )

                elif selected == locate:
                    from PySide6.QtCore import QProcess

                    QProcess.startDetached(
                        "dolphin", ["--select", str(path)]
                    )

            return menu, actions, targeted_recheck, execute

        def open_review(self):
            if not self.review.isEnabled():
                return

            rows = [
                row.copy() for row in self.model.rows
                if eligible(row)
                and row["path"] not in self.excluded_corrections
            ]

            if not rows:
                return

            try:
                result, plan, directory = review_extensions(
                    self, rows, self.directory
                )
            except (OSError, ValueError, RuntimeError) as exc:
                QMessageBox.warning(
                    self, tr("Review corrections"), str(exc)
                )
                return

            self.directory = directory

            if result == QDialog.Accepted and plan is not None:
                self.approved = plan
                self.accept()

        def reject(self):
            if self.worker is not None:
                self.closing = True
                self.cancel_scan()
                return

            self.closing = True
            super().reject()

        def closeEvent(self, event):
            if self.worker is not None:
                self.reject()
                event.ignore()
            else:
                event.accept()

    app = QApplication.instance() or QApplication(sys.argv[:1])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)

    import shiboken6

    previous = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)

    try:
        dialog = Inspector()

        try:
            dialog.exec()
            approved = dialog.approved

        finally:
            dialog.closing = True
            dialog.timer.stop()

            for worker in (
                dialog.worker,
                dialog.preview_worker,
            ):
                if worker is not None:
                    worker.requestInterruption()
                    worker.wait()

            shiboken6.delete(dialog)

        if approved is not None:
            return run_interactive_copies(approved)

        return 0

    finally:
        app.setQuitOnLastWindowClosed(previous)


def main():
    os.environ.pop("KIM_PSD_CACHE", None)

    from kim_diagnostics import require_action_dependencies
    from kim_selection import qualify_arguments

    require_action_dependencies(("exiftool",))

    arguments = iter(sys.argv[1:])
    inputs = []
    integrity = True

    for argument in arguments:
        if argument == "--":
            inputs.extend(arguments)
            break

        if argument == "--integrity":
            integrity = True
            continue

        if argument == "--extensions":
            integrity = False
            continue

        if argument == "--directory":
            value = next(arguments, None)
            if value is None:
                raise ValueError(
                    "--directory needs a value"
                )

            directory = Path(value)

            if not directory.is_dir() or directory.is_symlink():
                raise ValueError(
                    "Select a real directory, not a symlink"
                )

            inputs.append(str(directory))

        elif argument.startswith("-"):
            raise ValueError(
                "Unknown option: " + argument
            )

        else:
            inputs.append(argument)

    if not inputs:
        raise ValueError(
            "Select images or a folder in Dolphin."
        )

    qualified = qualify_arguments(
        "checkextensions", ["--", *inputs]
    )

    if qualified is None:
        return 0

    import tempfile

    previous = os.environ.get("KIM_SOURCE_ADVISORY_DIR")

    with tempfile.TemporaryDirectory(
        prefix="kimng-extensions-"
    ) as workspace:
        os.environ["KIM_SOURCE_ADVISORY_DIR"] = str(
            Path(workspace) / "psd"
        )

        try:
            return run_selection(
                qualified[1:], integrity=integrity
            )
        finally:
            if previous is None:
                os.environ.pop("KIM_SOURCE_ADVISORY_DIR", None)
            else:
                os.environ["KIM_SOURCE_ADVISORY_DIR"] = previous


if __name__ == "__main__":
    try:
        raise SystemExit(main())

    except (OSError, ValueError, RuntimeError) as exc:
        from kim_selection import notify_selection
        notify_selection(
            str(exc), modal=True, error=True
        )
        raise SystemExit(1)
