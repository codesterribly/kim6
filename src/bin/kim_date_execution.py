"""Execute approved date changes with protected copies and exact verification."""
import os
from pathlib import Path
import re

from kim_metadata_execution import (
    color_profiles, execute_metadata_batch, execute_staged_metadata, image_fingerprint,
    verify_metadata_scope, verify_preservation, write_exiftool,
)
from kim_preview import (
    PostPublicationDurabilityError, verify_dependencies, verify_entry,
)
from kim_process import checkpoint, open_inspection_fd, source_token, stage

_DATE_ASSIGNMENT = re.compile(
    r"-(?:(?:EXIF:)?(?:DateTimeOriginal|CreateDate|ModifyDate|"
    r"SubSecTimeOriginal|SubSecTimeDigitized|SubSecTime|OffsetTimeOriginal|"
    r"OffsetTimeDigitized|OffsetTime)|XMP-(?:exif:DateTimeOriginal|"
    r"photoshop:DateCreated|xmp:CreateDate|xmp:ModifyDate)|IPTC:(?:DateCreated|TimeCreated))=.*"
)
def _edit_date(snapshot, output, assignments, fmt):
    if not assignments or not all(_DATE_ASSIGNMENT.fullmatch(item) for item in assignments):
        raise ValueError("Invalid reviewed date assignments.")

    stage("Inspecting original pixels and color")
    before_pixels = image_fingerprint(snapshot)
    before_icc = color_profiles(snapshot)
    coder = before_pixels.split(None, 1)[0].decode("ascii")
    if coder not in ("JPEG", "PNG", "TIFF", "WEBP", "HEIC", "HEIF", "AVIF", "JP2", "JXL", "PSD"):
        raise ValueError("This format cannot safely store the reviewed date fields.")
    if coder != fmt.upper() and coder in ("JPEG", "WEBP", "TIFF", "HEIC", "HEIF", "AVIF"):
        if not ({coder, fmt.upper()} <= {"HEIC", "HEIF", "AVIF"}):
            raise ValueError("Image decoders disagree on the file format.")

    write_exiftool(snapshot, output, assignments)
    verify_metadata_scope(snapshot, output, assignments, encoded_format=fmt.upper())
    verify_preservation(snapshot, output, before_pixels, before_icc, encoded_format=fmt.upper())


def _update_original_time(plan, entry, before, epoch, authorized):
    from kim_metadata_publication import modify_reviewed_original
    from kim_process import private_stage_workspace

    path = Path(entry["source"])
    def update(directory, _workspace):
        pinned = Path(f"/proc/self/fd/{directory}") / path.name
        with os.fdopen(open_inspection_fd(pinned), "rb") as source:
            fd = source.fileno()
            original = (before.st_atime_ns, before.st_mtime_ns)
            checkpoint()
            verify_dependencies(plan)
            verify_entry(entry)
            current = os.fstat(fd)
            if source_token(current) != source_token(before) or current.st_atime_ns != original[0]:
                raise ValueError("Source changed before updating its modification date.")
            checkpoint()
            try:
                os.utime(fd, ns=(original[0], epoch))
                after = os.fstat(fd)
                if (after.st_atime_ns, after.st_mtime_ns) != (original[0], epoch):
                    raise ValueError("The filesystem cannot store the requested date precisely.")
                if source_token(path.lstat()) != source_token(after):
                    raise ValueError("Source path changed during the date update.")
            except (ValueError, OSError) as failure:
                try:
                    changed = os.fstat(fd)
                    if (changed.st_atime_ns, changed.st_mtime_ns) != original:
                        os.utime(fd, ns=original)
                    rolled_back = os.fstat(fd)
                    if (rolled_back.st_atime_ns, rolled_back.st_mtime_ns) != original:
                        raise OSError("Filesystem did not restore the original timestamps.")
                except OSError as rollback:
                    raise OSError(f"{failure} Timestamp rollback failed: {rollback}") from rollback
                raise
            try:
                os.fsync(fd)
            except OSError as exc:
                raise PostPublicationDurabilityError(f"Date updated, but file sync failed: {exc}") from exc

    completed = False
    failure = None
    try:
        with private_stage_workspace(path.parent.resolve(strict=True), report_cleanup=True) as workspace:
            try:
                modify_reviewed_original(entry, workspace, before, authorized=authorized,
                                         revalidate=lambda: verify_dependencies(plan), modify=update)
                completed = True
            except BaseException as exc:
                failure = exc
                raise
    except OSError as exc:
        if completed:
            raise PostPublicationDurabilityError(f"Date updated, but stage cleanup failed: {exc}") from exc
        if failure is not None and failure is not exc:
            failure.add_note(f"Stage cleanup failed: {exc}")
            raise failure from exc
        raise


def _execute_date_entry(plan, entry, *, original_update_authorized):
    """Apply the exact timestamp or assignments frozen during review."""
    source, target = Path(entry["source"]), Path(entry["target"])
    verify_dependencies(plan)
    verify_entry(entry)
    before = source.lstat()
    proposal = entry["date_result"]
    replace = plan["policy"] == "overwrite"
    if (replace and (source != target or entry["publication"] != "overwrite")
            or not replace and (source == target or entry["publication"] != "create")):
        raise ValueError("Unapproved date publication.")
    if "epoch_ns" in proposal and replace:
        _update_original_time(plan, entry, before, proposal["epoch_ns"], original_update_authorized)
        return

    prepare = None
    if "epoch_ns" not in proposal:
        def prepare(snapshot, output):
            _edit_date(snapshot, output, entry["args"], proposal["format"])

    return execute_staged_metadata(
        entry, prepare, mtime_ns=proposal.get("epoch_ns"),
        original_update_authorized=original_update_authorized,
        revalidate=lambda: verify_dependencies(plan),
    )


def execute_dates(plan: dict, *, cancelled, progress, finished,
                  original_update_authorized: bool = False) -> list[dict]:
    """Execute only reviewed dates, with separate authority for original changes."""
    if plan["operation"] != "date" or plan["policy"] not in ("create", "overwrite"):
        raise ValueError("Expected an approved date plan.")
    if plan["policy"] == "overwrite" and not original_update_authorized:
        raise ValueError("Updating original dates requires explicit authorization.")
    return execute_metadata_batch(
        plan, lambda entry: _execute_date_entry(
            plan, entry, original_update_authorized=original_update_authorized
        ), cancelled=cancelled, progress=progress, finished=finished,
    )
