"""Headless Image Health policy, classification, and presentation constants.

Zero Qt imports. Reused by kim_extensions_dialog.py, kim_health_model.py,
and kim_health_scan.py without duplicating status or dependency tables.
"""

from __future__ import annotations

from itertools import islice
import os

from kim_annotations import identity
from kim_health_inspection import health_result, project_image_health
from kim_process import ProcessCancelled, checkpoint
from kim_translation import tr

PROFILE_KEY = "metadata_profile"

CORRECTABLE_SUFFIXES = frozenset({
    "jpg", "png", "webp", "avif", "heic", "heif",
    "gif", "tif", "bmp", "psd", "jp2", "j2k", "jxl",
})

HEALTH_STATUS_GROUPS = {
    "passed": frozenset({"correct", "structural", "not_applicable", "limited_healthy"}),
    "warnings": frozenset({"mismatch", "diagnostic_warning"}),
    "damaged": frozenset({"damaged", "empty"}),
    "failed": frozenset({"failure", "decode_failed", "diagnostic_failed"}),
    "incomplete": frozenset({"partial", "unknown"}),
    "advisories": frozenset({"diagnostic_advisory"}),
}

HEALTH_PROBLEM_STATUSES = frozenset().union(
    HEALTH_STATUS_GROUPS["warnings"],
    HEALTH_STATUS_GROUPS["damaged"],
    HEALTH_STATUS_GROUPS["failed"],
)

REQUIRED_HEALTH_CHECKS: dict[str, set[str]] = {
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
    PROFILE_KEY: {"extensions", PROFILE_KEY},
}


def health_modes() -> dict[str, tuple[str, str]]:
    """Return translated Image Health inspection mode titles and descriptions."""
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
    return modes


def health_check_titles() -> dict[str, str]:
    """Return translated Image Health individual check titles."""
    return {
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
        PROFILE_KEY: tr("Metadata profile"),
    }


def health_result_labels() -> dict[str, str]:
    return {
        "passed": tr("Passed"),
        "absent": tr("Not present"),
        "not_applicable": tr("Not applicable"),
        "warning": tr("Warning"),
        "failed": tr("Failed"),
        "failure": tr("Check failed"),
        "limited": tr("Limited checks"),
        "unchecked": tr("Not checked"),
        "advisory": tr("Advisory"),
    }


def health_status_labels() -> dict[str, str]:
    return {
        "correct": tr("Passed"),
        "not_applicable": tr("Not applicable"),
        "structural": tr("No problems detected"),
        "mismatch": tr("Incorrect extension"),
        "partial": tr("Limited checks"),
        "damaged": tr("Damaged"),
        "empty": tr("Empty file"),
        "unknown": tr("Unsupported"),
        "failure": tr("Check failed"),
        "decode_failed": tr("Decode failed"),
        "diagnostic_warning": tr("Check warning"),
        "diagnostic_failed": tr("Failed check"),
        "diagnostic_advisory": tr("Metadata advisory"),
        "limited_healthy": tr("No problems detected"),
    }


def health_status_icons() -> dict[str, str]:
    return {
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
        "diagnostic_advisory": "dialog-information",
        "limited_healthy": "dialog-ok-apply",
    }


def custom_check_dependencies(selected, required_checks=None) -> set[str]:
    """Expand selected custom check IDs with their required prerequisite checks."""
    table = REQUIRED_HEALTH_CHECKS if required_checks is None else required_checks
    required: set[str] = set()
    for key in selected:
        required.update(table[key])
    return required


def extension_status(row) -> str:
    if row.get("extension_detail"):
        return "failure"
    if row.get("mismatch"):
        return "mismatch"
    if row.get("stamp"):
        return "correct"
    return "unknown"


def visible_health_checks(mode: str, custom_checks=()):
    if mode == "all":
        return REQUIRED_HEALTH_CHECKS["all"]
    if mode == "custom":
        return custom_checks
    return {mode}


def classify_health_row(row, mode: str, *, custom_checks=(), checks=None) -> str:
    if mode == "extensions":
        return extension_status(row)
    return project_image_health(
        row,
        visible_health_checks(mode, custom_checks),
        checks=checks,
    )


def is_extension_correction_eligible(row) -> bool:
    return (
        bool(row.get("mismatch"))
        and bool(row.get("stamp"))
        and row.get("suggested") in CORRECTABLE_SUFFIXES
        and row.get("integrity") not in ("damaged", "empty", "failure")
        and row.get("decode_status") not in ("failed", "failure")
        and not any(
            result["status"] in ("failed", "failure")
            for result in row.get("additional_checks", {}).values()
        )
    )


def profile_health_rows(rows, compiled, profile_name):
    """Evaluate a compiled metadata compliance profile over inspected rows."""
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
                    for result in evaluate_profile_batch(paths, compiled)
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

                report = health_result(status, chr(10).join(messages))

            # Profile results belong only to this inspection.
            projected = row.copy()
            checks = dict(row.get("additional_checks", {}))
            checks[PROFILE_KEY] = report
            projected["additional_checks"] = checks

            yield projected
