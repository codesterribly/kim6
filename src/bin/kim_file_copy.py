"""Protected byte copying and reviewed filename transactions."""

import hashlib
import os
from pathlib import Path
import stat

from kim_process import (
    checkpoint,
    check_source,
    open_inspection_fd,
    source_token,
)


def _read_attributes(fd):
    """Read extended attributes from the pinned descriptor."""
    checkpoint()

    attributes = {}

    for name in sorted(os.listxattr(fd)):
        checkpoint()
        attributes[name] = os.getxattr(fd, name)

    return attributes


def _preserve_attributes(source_fd, output_fd, before):
    """Preserve ownership, permissions and extended attributes."""
    attributes = _read_attributes(source_fd)

    output = os.fstat(output_fd)

    if (output.st_uid, output.st_gid) != (
        before.st_uid, before.st_gid
    ):
        os.fchown(output_fd, before.st_uid, before.st_gid)

    os.fchmod(output_fd, stat.S_IMODE(before.st_mode))

    existing = _read_attributes(output_fd)

    for name in existing.keys() - attributes.keys():
        checkpoint()
        os.removexattr(output_fd, name)

    for name, value in attributes.items():
        checkpoint()

        if existing.get(name) != value:
            os.setxattr(output_fd, name, value)

    if _read_attributes(output_fd) != attributes:
        raise ValueError("Extended attribute preservation failed")

    output = os.fstat(output_fd)

    if (
        output.st_uid,
        output.st_gid,
        stat.S_IMODE(output.st_mode),
    ) != (
        before.st_uid,
        before.st_gid,
        stat.S_IMODE(before.st_mode),
    ):
        raise ValueError("Ownership or permission preservation failed")

    if _read_attributes(source_fd) != attributes:
        raise ValueError("Source attributes changed during copying")


def stage_verified_copy(source, destination, expected):
    """Copy protected source bytes into an exclusively created stage."""
    source = Path(source)
    destination = Path(destination)

    checkpoint()
    check_source(source, expected)

    created = False
    output_fd = None
    output_identity = None

    try:
        with os.fdopen(
            open_inspection_fd(source), "rb"
        ) as input_stream:
            before = os.fstat(input_stream.fileno())

            if not stat.S_ISREG(before.st_mode):
                raise ValueError("Source is not a regular file")

            if before.st_nlink != 1:
                raise ValueError("Source has hardlink aliases")

            if source_token(before) != tuple(expected):
                raise ValueError("Source changed")

            output_fd = os.open(
                destination,
                os.O_RDWR | os.O_CREAT | os.O_EXCL |
                os.O_NOFOLLOW | os.O_NONBLOCK,
                0o600,
            )
            created = True

            output_info = os.fstat(output_fd)
            output_identity = (
                output_info.st_dev,
                output_info.st_ino,
            )

            digest = hashlib.sha256()
            length = 0

            with os.fdopen(
                os.dup(output_fd), "wb"
            ) as output_stream:
                while True:
                    checkpoint()

                    block = input_stream.read(1024 * 1024)

                    if not block:
                        break

                    output_stream.write(block)
                    digest.update(block)
                    length += len(block)

                output_stream.flush()

            if length != before.st_size:
                raise ValueError("Incomplete source copy")

            if source_token(
                os.fstat(input_stream.fileno())
            ) != tuple(expected):
                raise ValueError("Source changed during copy")

            check_source(source, expected)

            os.lseek(output_fd, 0, os.SEEK_SET)
            verified = hashlib.sha256()
            verified_length = 0

            while True:
                checkpoint()

                block = os.read(output_fd, 1024 * 1024)

                if not block:
                    break

                verified.update(block)
                verified_length += len(block)

            if (
                verified_length != length
                or verified.digest() != digest.digest()
            ):
                raise ValueError("Staged copy verification failed")

            _preserve_attributes(
                input_stream.fileno(), output_fd, before
            )

            os.utime(
                output_fd,
                ns=(before.st_atime_ns, before.st_mtime_ns),
            )

            output = os.fstat(output_fd)

            if (
                output.st_atime_ns,
                output.st_mtime_ns,
            ) != (
                before.st_atime_ns,
                before.st_mtime_ns,
            ):
                raise ValueError("Timestamp preservation failed")

            if output.st_nlink != 1:
                raise ValueError("Staged copy has unexpected aliases")

            os.fsync(output_fd)

            checkpoint()

            if source_token(
                os.fstat(input_stream.fileno())
            ) != tuple(expected):
                raise ValueError("Source changed before completion")

            check_source(source, expected)

            current = destination.lstat()

            if (
                current.st_dev,
                current.st_ino,
            ) != output_identity:
                raise ValueError("Staging filename was replaced")

            if not stat.S_ISREG(current.st_mode):
                raise ValueError("Invalid staged file")

            return length, digest.hexdigest()

    except BaseException:
        if created:
            try:
                current = destination.lstat()

                if (
                    current.st_dev,
                    current.st_ino,
                ) == output_identity:
                    destination.unlink()

            except FileNotFoundError:
                pass

        raise

    finally:
        if output_fd is not None:
            os.close(output_fd)


def publish_reviewed_copy(entry):
    """Publish an exact reviewed byte-copy derivative.

    Preserve the complete reviewed identity contract while adapting
    to the protected copy engine's processing token.
    """
    from kim_process import private_stage_workspace
    from kim_preview import (
        identity as reviewed_identity,
        publish_reviewed_derivative,
    )

    source = Path(entry["source"])
    target = Path(entry["target"])
    approved = tuple(entry["identity"])

    def verify_reviewed_source():
        checkpoint()

        if tuple(reviewed_identity(source)) != approved:
            raise ValueError("Source changed since review")

    verify_reviewed_source()

    expected = source_token(source.lstat())

    verify_reviewed_source()

    if target == source:
        raise ValueError("Reviewed copy aliases source")

    if target.exists() or target.is_symlink():
        raise FileExistsError("Reviewed destination is occupied")

    from kim_preview import PostPublicationDurabilityError

    published = False
    publication_warning = None

    try:
        with private_stage_workspace(target.parent) as workspace:
            stage = Path(workspace) / "verified-copy"

            stage_verified_copy(source, stage, expected)

            verify_reviewed_source()

            try:
                publish_reviewed_derivative(entry, stage)
            except PostPublicationDurabilityError as exc:
                publication_warning = str(exc)

            published = True

    except Exception as exc:
        if not published:
            raise

        details = [
            "Output published, but private staging cleanup failed: "
            + str(exc)
        ]

        if publication_warning:
            details.insert(0, publication_warning)

        raise PostPublicationDurabilityError(
            "; ".join(details)
        ) from exc

    if publication_warning:
        raise PostPublicationDurabilityError(
            publication_warning
        )



def rename_reviewed_original(entry):
    """Rename one approved original on the same filesystem.

    Authorization belongs to the confirmed original-renaming plan.
    Never overwrite an occupied destination.
    """
    from kim_process import (
        _open_directory_chain,
        rename_no_replace,
        validate_workflow_component,
    )
    from kim_preview import verify_entry

    if (
        entry["status"] != "change"
        or entry["publication"] != "create"
        or entry["destination"]["entry"] is not None
    ):
        raise ValueError("Invalid original-renaming entry")

    checkpoint()
    verify_entry(entry)

    source = Path(entry["source"])
    target = Path(entry["target"])

    validate_workflow_component(source.name)
    validate_workflow_component(target.name)

    if source == target:
        raise ValueError("Source and destination are identical")

    source_parent = source.parent.resolve(strict=True)
    target_parent = target.parent.resolve(strict=True)

    source_fd = _open_directory_chain(source_parent)
    target_fd = None

    try:
        target_fd = _open_directory_chain(target_parent)

        source_directory = os.fstat(source_fd)
        target_directory = os.fstat(target_fd)

        expected = tuple(entry["identity"])

        if source_directory.st_dev != target_directory.st_dev:
            raise ValueError(
                "Cross-filesystem original rename requires "
                "the verified copy-and-remove transaction"
            )

        if (
            target_directory.st_dev,
            target_directory.st_ino,
        ) != tuple(entry["destination"]["parent"]):
            raise ValueError("Destination directory changed")

        def verify_pinned_source():
            info = os.stat(
                source.name,
                dir_fd=source_fd,
                follow_symlinks=False,
            )

            token = (
                info.st_dev,
                info.st_ino,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
                info.st_mode,
                info.st_uid,
                info.st_gid,
            )

            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or token != expected
            ):
                raise ValueError("Reviewed source changed")

        verify_pinned_source()

        # Establish directory synchronization support before
        # making the irreversible filename change.

        os.fsync(source_fd)
        os.fsync(target_fd)

        checkpoint()
        verify_entry(entry)
        verify_pinned_source()

        rename_no_replace(
            source_fd,
            source.name,
            target_fd,
            target,
            label="Original rename",
        )

        warnings = []

        # The rename is now irreversible. Synchronization
        # failures must not be reported as an unperformed rename.

        for fd, label in (
            (target_fd, "Destination"),
            (source_fd, "Source"),
        ):
            try:
                os.fsync(fd)
            except OSError as exc:
                warnings.append(
                    label
                    + " directory synchronization failed after rename: "
                    + str(exc)
                )

        return warnings

    finally:
        if target_fd is not None:
            os.close(target_fd)

        os.close(source_fd)



def move_reviewed_original(entry):
    """Move an explicitly authorized original without replacing a target.

    Same-filesystem moves use the existing atomic rename primitive.
    Cross-filesystem moves retain both files if removal cannot safely
    complete after verified publication.
    """
    from kim_process import _open_directory_chain
    from kim_preview import (
        identity as reviewed_identity,
        verify_entry,
        PostPublicationDurabilityError,
    )

    if (
        entry["status"] != "change"
        or entry["publication"] != "create"
        or entry["destination"]["entry"] is not None
    ):
        raise ValueError("Invalid original-renaming entry")

    checkpoint()
    verify_entry(entry)

    source = Path(entry["source"])
    target = Path(entry["target"])
    approved = tuple(entry["identity"])

    if source == target:
        raise ValueError("Source and destination are identical")

    source_fd = _open_directory_chain(
        source.parent.resolve(strict=True)
    )

    destination_fd = None

    try:
        destination_fd = _open_directory_chain(
            target.parent.resolve(strict=True)
        )

        source_directory = os.fstat(source_fd)
        destination_directory = os.fstat(destination_fd)

        if (
            destination_directory.st_dev,
            destination_directory.st_ino,
        ) != tuple(entry["destination"]["parent"]):
            raise ValueError("Destination directory changed")

        if source_directory.st_dev == destination_directory.st_dev:
            warnings = rename_reviewed_original(entry)

            return {
                "status": "succeeded",
                "source_removed": True,
                "published": True,
                "warnings": warnings,
            }

        # Establish directory synchronization support before
        # publishing or removing anything.

        os.fsync(source_fd)
        os.fsync(destination_fd)

        verify_entry(entry)
        checkpoint()

        warnings = []

        try:
            publish_reviewed_copy(entry)

        except PostPublicationDurabilityError as exc:
            return {
                "status": "partial",
                "source_removed": False,
                "published": True,
                "warnings": [
                    str(exc),
                    "Original retained because destination "
                    "durability could not be confirmed.",
                ],
            }

        # Publication succeeded. Never remove the destination
        # as compensation for a subsequent failure.

        try:
            checkpoint()

            if tuple(reviewed_identity(source)) != approved:
                raise ValueError(
                    "Original changed after destination publication"
                )

            current = os.stat(
                source.name,
                dir_fd=source_fd,
                follow_symlinks=False,
            )

            pinned_identity = (
                current.st_dev,
                current.st_ino,
                current.st_size,
                current.st_mtime_ns,
                current.st_ctime_ns,
                current.st_mode,
                current.st_uid,
                current.st_gid,
            )

            if (
                pinned_identity != approved
                or not stat.S_ISREG(current.st_mode)
                or current.st_nlink != 1
            ):
                raise ValueError(
                    "Pinned original changed before removal"
                )

            directory = target.parent.stat()

            if (
                directory.st_dev,
                directory.st_ino,
            ) != tuple(entry["destination"]["parent"]):
                raise ValueError(
                    "Published destination directory changed"
                )

            # Validate the destination before removing the source.

            target_info = os.stat(
                target.name,
                dir_fd=destination_fd,
                follow_symlinks=False,
            )

            if (
                not stat.S_ISREG(target_info.st_mode)
                or target_info.st_nlink != 1
                or target_info.st_size != current.st_size
            ):
                raise ValueError(
                    "Published destination is missing or invalid"
                )

            import hashlib

            def digest_fd(fd):
                digest = hashlib.sha256()

                while True:
                    checkpoint()

                    block = os.read(fd, 1024 * 1024)

                    if not block:
                        break

                    digest.update(block)

                return digest.hexdigest()

            from kim_process import open_inspection_fd

            input_fd = open_inspection_fd(source)

            try:
                output_fd = open_inspection_fd(target)

                try:
                    input_before = os.fstat(input_fd)
                    output_before = os.fstat(output_fd)

                    if (
                        input_before.st_dev,
                        input_before.st_ino,
                    ) != approved[:2]:
                        raise ValueError(
                            "Original identity changed"
                        )

                    if (
                        output_before.st_dev,
                        output_before.st_ino,
                    ) != (
                        target_info.st_dev,
                        target_info.st_ino,
                    ):
                        raise ValueError(
                            "Published destination identity changed"
                        )

                    if digest_fd(input_fd) != digest_fd(output_fd):
                        raise ValueError(
                            "Published destination bytes differ"
                        )

                    if source_token(os.fstat(input_fd)) != (
                        source_token(input_before)
                    ):
                        raise ValueError(
                            "Original changed during final verification"
                        )

                    if source_token(os.fstat(output_fd)) != (
                        source_token(output_before)
                    ):
                        raise ValueError(
                            "Destination changed during final verification"
                        )

                    for attribute in (
                        "st_mode",
                        "st_uid",
                        "st_gid",
                        "st_atime_ns",
                        "st_mtime_ns",
                    ):
                        if getattr(input_before, attribute) != getattr(
                            output_before, attribute
                        ):
                            raise ValueError(
                                "Published destination metadata differs"
                            )

                    if _read_attributes(input_fd) != (
                        _read_attributes(output_fd)
                    ):
                        raise ValueError(
                            "Published destination attributes differ"
                        )

                    os.fsync(output_fd)
                    os.fsync(destination_fd)

                    checkpoint()

                    if tuple(reviewed_identity(source)) != approved:
                        raise ValueError(
                            "Original changed before removal"
                        )

                    final_source = os.stat(
                        source.name,
                        dir_fd=source_fd,
                        follow_symlinks=False,
                    )

                    final_target = os.stat(
                        target.name,
                        dir_fd=destination_fd,
                        follow_symlinks=False,
                    )

                    if source_token(final_source) != (
                        source_token(input_before)
                    ):
                        raise ValueError(
                            "Original directory entry changed"
                        )

                    if source_token(final_target) != (
                        source_token(output_before)
                    ):
                        raise ValueError(
                            "Destination directory entry changed"
                        )

                    if (
                        target.parent.stat().st_dev,
                        target.parent.stat().st_ino,
                    ) != tuple(entry["destination"]["parent"]):
                        raise ValueError(
                            "Destination directory changed before removal"
                        )

                    os.unlink(source.name, dir_fd=source_fd)

                finally:
                    os.close(output_fd)

            finally:
                os.close(input_fd)

        except Exception as exc:
            return {
                "status": "partial",
                "source_removed": False,
                "published": True,
                "warnings": [
                    str(exc),
                    "Original retained. Published destination kept.",
                ],
            }

        try:
            os.fsync(source_fd)
        except OSError as exc:
            warnings.append(
                "Original removed, but source directory "
                "synchronization failed: " + str(exc)
            )

        return {
            "status": "succeeded",
            "source_removed": True,
            "published": True,
            "warnings": warnings,
        }

    finally:
        if destination_fd is not None:
            os.close(destination_fd)

        os.close(source_fd)


def execute_reviewed_copies(
    plan,
    *,
    cancelled=lambda: False,
    progress=lambda *_: None,
    completed=lambda *_: None,
    original_rename_authorized=False,
):
    """Execute exact reviewed filename operations.

    Original renaming requires separate explicit authorization.
    Report irreversible publication separately from failures.
    """
    from kim_preview import (
        PostPublicationDurabilityError,
        verify_plan,
    )

    if plan.get("operation") not in ("rename", "checkextensions"):
        raise ValueError("Unsupported reviewed filename operation")

    policy = plan.get("policy")

    original_rename = (
        plan.get("operation") == "rename"
        and policy == "overwrite"
        and original_rename_authorized
    )

    if policy != "create" and not original_rename:
        raise ValueError(
            "Original renaming requires explicit authorization"
        )

    verify_plan(plan)

    entries = plan["entries"]

    for entry in entries:
        if entry["status"] == "skip":
            continue

        if (
            entry["status"] != "change"
            or entry.get("publication") != "create"
        ):
            raise ValueError("Unapproved filename execution entry")

    results = []

    for index, entry in enumerate(entries):
        source = entry["source"]
        target = entry.get("target")

        result = {
            "source": source,
            "target": target,
            "status": None,
            "warnings": [],
        }

        if cancelled():
            result["status"] = "not-scheduled"
            results.append(result)
            completed(result)
            continue

        if entry["status"] == "skip":
            result["status"] = "skipped"
            results.append(result)
            completed(result)
            continue

        if (
            entry["status"] != "change"
            or entry.get("publication") != "create"
        ):
            raise ValueError("Unapproved filename execution entry")

        progress(index, len(entries), source)

        if cancelled():
            result["status"] = "not-scheduled"
            results.append(result)
            completed(result)
            continue

        try:
            if original_rename:
                result.update(
                    move_reviewed_original(entry)
                )
            else:
                publish_reviewed_copy(entry)
                result["status"] = "succeeded"
                result["published"] = True
                result["source_removed"] = False

        except PostPublicationDurabilityError as exc:
            result["status"] = "succeeded"
            result["warnings"].append(str(exc))

        except (OSError, ValueError, RuntimeError) as exc:
            if cancelled():
                result["status"] = "cancelled"
            else:
                result["status"] = "failed"

            result["error"] = str(exc)

        else:
            if result["status"] is None:
                result["status"] = "succeeded"

        results.append(result)
        completed(result)

    return results
