"""Immutable, inspection-only contract for future metadata publication.

M1 never invokes metadata writers, creates outputs or authorizes publication.
The accepted Editor/Review UI remains authoritative for visible drafts.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import stat
from types import MappingProxyType

from kim_metadata_sources import TargetIdentity as Target


QUALIFIED_EXACT_EXIF_TAGS = (
    "IFD0:Artist",
    "IFD0:Copyright",
    "IFD0:ImageDescription",
    "IFD0:Software",
    "IFD0:DocumentName",
    "IFD0:HostComputer",
    "IFD0:ProcessingSoftware",
)
QUALIFIED_EXACT_EXIF_CONTAINERS = frozenset({
    "JPEG", "TIFF", "PNG", "WEBP", "AVIF", "HEIC",
})


@dataclass(frozen=True)
class FileIdentity:
    path: str
    device: int
    inode: int
    mode: int
    links: int
    uid: int
    gid: int
    size: int
    atime_ns: int
    mtime_ns: int
    ctime_ns: int
    sha256: str


@dataclass(frozen=True)
class OutputIdentity:
    path: str
    parent: str
    parent_device: int
    parent_inode: int
    expected_absent: bool


@dataclass(frozen=True)
class Change:
    kind: str
    field: str
    operation: str
    value: str
    target: Target | None
    status: str
    reason: str = ""
    synchronization_requested: bool = False
    warnings: tuple[str, ...] = ()
    gps_removed_fields: tuple[str, ...] = ()
    assignment_value: str | tuple[str, ...] | None = None


@dataclass(frozen=True)
class ImageContract:
    source: str
    identity: FileIdentity | None
    sidecars: tuple[FileIdentity, ...]
    output: OutputIdentity | None
    changes: tuple[Change, ...]
    metadata_format: str = ""
    c2pa_removed: bool = False


@dataclass(frozen=True)
class ExecutionContract:
    images: tuple[ImageContract, ...]
    seal: str
    schema_version: int = 1

    @property
    def publication_authorized(self) -> bool:
        return False

    @property
    def blocked(self) -> bool:
        return any(
            change.status == "blocked"
            for image in self.images
            for change in image.changes
        )


def _stat_key(info):
    return (
        info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
        info.st_uid, info.st_gid, info.st_size,
        info.st_atime_ns, info.st_mtime_ns, info.st_ctime_ns,
    )


def _snapshot(path: str | Path) -> FileIdentity:
    """Hash through O_NOATIME and reject changed or unsafe sources."""
    from kim_destination import absolute
    from kim_process import checkpoint, open_inspection_fd

    name = absolute(path)
    before = os.lstat(name)
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise ValueError("Source must be an independent regular file")

    fd = open_inspection_fd(name)
    try:
        if _stat_key(os.fstat(fd)) != _stat_key(before):
            raise ValueError("Source changed before protected inspection")
        digest = hashlib.sha256()

        while True:
            checkpoint()
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
        if (
            _stat_key(os.fstat(fd)) != _stat_key(before)
            or _stat_key(os.lstat(name)) != _stat_key(before)
        ):
            raise ValueError("Source changed during protected inspection")
    finally:
        os.close(fd)

    return FileIdentity(name, *_stat_key(before), digest.hexdigest())


def _sidecar_names(source: str) -> tuple[str, ...]:
    """Enumerate XMP sidecars through a no-atime directory handle."""
    image = Path(source)
    noatime = getattr(os, "O_NOATIME", None)
    if noatime is None:
        raise ValueError("O_NOATIME is unavailable")

    fd = os.open(
        image.parent,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW |
        noatime | getattr(os, "O_CLOEXEC", 0),
    )
    try:
        before = os.fstat(fd)
        with os.scandir(fd) as entries:
            names = [
                str(image.parent / entry.name)
                for entry in entries
                if (
                    Path(entry.name).stem.casefold()
                    == image.stem.casefold()
                    and Path(entry.name).suffix.casefold() == ".xmp"
                )
            ]
        after = os.fstat(fd)
        def directory_key(info):
            return (
                info.st_dev, info.st_ino, info.st_atime_ns,
                info.st_mtime_ns, info.st_ctime_ns,
            )
        if directory_key(before) != directory_key(after):
            raise ValueError("Source directory changed during sidecar scan")
    finally:
        os.close(fd)

    return tuple(sorted(names, key=lambda name: (name.casefold(), name)))


def _output(
    source: str, directory: str | None, reserved=None,
) -> OutputIdentity:
    """Freeze the shared allocator's create-only destination."""
    from kim_destination import allocate_derivative

    image = Path(source)
    seed = f"{image.stem}-metadata{image.suffix}"

    target, snapshot = allocate_derivative(
        source,
        seed,
        directory or "",
        reserved if reserved is not None else set(),
        collision_policy="number",
    )

    parent = str(Path(target).parent.resolve(strict=True))
    target = str(Path(parent) / Path(target).name)

    return OutputIdentity(
        target, parent, *snapshot["parent"],
        snapshot["entry"] is None,
    )


def _typed_target(value) -> Target | None:
    if value is None:
        return None
    return Target(
        value.source, value.source_path, value.qualified_tag,
        value.language, tuple(value.entry_keys), bool(value.is_new),
    )


def _description(path, record, spec, draft, priority, conflict="") -> Change:
    from kim_metadata_editor import _targeted_plan_row, metadata_write_format
    from kim_metadata_sources import metadata_representations

    target = _typed_target(draft.target)
    errors = [conflict] if conflict else []
    status = "blocked"
    value = draft.value
    assignment_value = None

    fmt = metadata_write_format(record)

    if not fmt:
        errors.append(
            "No qualified metadata writer for this image format"
        )

    from kim_recipe_image import NO_LEGACY_IPTC

    if (
        fmt and target is not None
        and target.source == "IPTC-IIM"
        and fmt.lower() in NO_LEGACY_IPTC
    ):
        errors.append(
            "This container does not support qualified legacy IPTC writing"
        )
    if record.error:
        errors.append(record.error)

    if target is None:
        errors.append("No explicitly qualified metadata target")
    else:
        if target.source not in ("Embedded XMP", "IPTC-IIM", "EXIF"):
            errors.append("Unsupported metadata source")
        if target.source == "EXIF":
            if (
                spec.exact_exif not in QUALIFIED_EXACT_EXIF_TAGS
                or fmt not in QUALIFIED_EXACT_EXIF_CONTAINERS
            ):
                errors.append(
                    f"Exact {spec.exact_exif or 'EXIF'} editing requires a qualified JPEG, TIFF, PNG, WebP, AVIF, or HEIC"
                )
            if target.language is not None:
                errors.append(f"{spec.exact_exif} cannot have a language target")
            if not draft.value.isascii():
                errors.append(f"{spec.exact_exif} requires ASCII text")

        expected = (
            spec.xmp if target.source == "Embedded XMP"
            else spec.exif if target.source == "EXIF" else spec.iim
        )
        if not expected or target.qualified_tag != expected:
            errors.append("Target tag does not match the field mapping")
        if target.source_path != path:
            errors.append("Metadata target is not the selected image")
        if target.source == "IPTC-IIM" and target.language is not None:
            errors.append("IPTC-IIM cannot have an XMP language target")
        if (
            spec.language_alt and target.source == "Embedded XMP"
            and not target.language
        ):
            errors.append("XMP language alternative must be explicit")

        representations = metadata_representations(record, spec)
        matches = [
            item for item in representations
            if item.target.key == draft.target.key
        ]
        occupied = [
            item for item in representations
            if (
                item.source, item.source_path,
                item.canonical_target, item.language
            ) == (
                target.source, target.source_path,
                target.qualified_tag, target.language
            )
        ]

        if spec.exact_exif and (
            len(occupied) > 1 or any(item.ambiguous for item in occupied)
        ):
            errors.append("Ambiguous exact EXIF target")

        if target.is_new:
            if occupied:
                errors.append("New destination now exists; review again")
            if not draft.authorize_new_target:
                errors.append("New target requires explicit authorization")
        elif len(matches) != 1:
            errors.append(
                "Existing metadata representation changed or is ambiguous"
            )

        if draft.sync:
            errors.append(
                "IPTC/XMP synchronization requires a qualified counterpart plan"
            )

        if not errors:
            row = _targeted_plan_row(
                path, record, spec, draft, priority
            )
            status = row["status"]
            value = str(row.get("after", value))
            if row.get("warning"):
                errors.append(str(row["warning"]))
                status = "blocked"

            if status == "valid":
                if draft.operation == "Clear":
                    assignment_value = (
                        () if spec.multiple else ""
                    )
                elif spec.multiple:
                    requested = tuple(
                        item for item in draft.value.splitlines()
                        if item
                    )

                    existing = (
                        matches[0].value if matches else None
                    )

                    current = (
                        tuple(existing)
                        if isinstance(existing, list)
                        else (existing,)
                        if isinstance(existing, str) and existing
                        else ()
                    )

                    if draft.operation == "Add keywords":
                        assignment_value = tuple(dict.fromkeys(
                            current + requested
                        ))
                    elif draft.operation == "Remove keywords":
                        assignment_value = tuple(
                            item for item in current
                            if item not in requested
                        )
                    elif draft.operation in (
                        "Replace", "Replace keywords", "Fill empty"
                    ):
                        assignment_value = requested
                    else:
                        errors.append(
                            "Unsupported list operation"
                        )
                elif draft.operation in (
                    "Replace", "Fill empty"
                ):
                    assignment_value = draft.value
                else:
                    errors.append(
                        "Unsupported scalar operation"
                    )

    return Change(
        "descriptive", spec.key, draft.operation, value, target,
        status if not errors else "blocked",
        "; ".join(filter(None, errors)),
        bool(draft.sync),
        assignment_value=assignment_value,
    )


def _gps_change(path: str, proposal) -> Change:
    from kim_location import manual_location, proposal_problem

    reasons = list(proposal.get("blocked", ()))

    if proposal.get("source") != path:
        reasons.append("GPS proposal belongs to a different image")

    problem = proposal_problem(proposal)
    if problem:
        reasons.append(problem)

    expected = proposal.get("status")
    if expected not in ("valid", "noop"):
        reasons.append("GPS proposal has not passed validation")

    proposed = proposal.get("proposed")
    if (
        not isinstance(proposed, dict)
        or proposed.get("category") != "camera"
    ):
        reasons.append("GPS proposal lacks an explicit camera target")
    else:
        try:
            coordinates, altitude, direction = manual_location(
                proposal["input"]
            )
            if (
                proposed.get("position") != coordinates
                or proposed.get("altitude") != altitude
                or proposed.get("direction") != direction
                or proposed.get("direction_ref") != "T"
            ):
                reasons.append("GPS assignment differs from validated input")
        except (KeyError, TypeError, ValueError) as exc:
            reasons.append("Invalid GPS input: " + str(exc))

    value = (
        json.dumps(proposed, sort_keys=True, ensure_ascii=False)
        if proposed else ""
    )
    return Change(
        "gps", "GPS location", "Reconcile embedded camera GPS",
        value,
        Target("Embedded EXIF GPS", path, "GPS camera", None, (), False),
        "blocked" if reasons else expected,
        "; ".join(reasons),
        False,
        tuple(str(note) for note in proposal.get("warnings", ())),
        tuple(str(key) for key in proposal.get("removed_fields", ())),
    )


def _resolve_batch_target(
    path, record, spec, draft, sessions, priority, locale
):
    from kim_metadata_editor import Draft, new_destination
    from kim_metadata_sources import preferred_representation

    session = next(
        (
            item for item in sessions
            if path in item.get("paths", ())
            and item.get("fields", {}).get(spec.key) is draft
        ),
        None,
    )
    if not session:
        return draft

    pins = session.get("targets", {}).get(spec.key, {})
    if path in pins:
        target = pins[path]
    elif draft.batch_preferred_source or spec.exact_exif:
        preferred, alternatives = preferred_representation(
            record, spec, priority, locale
        )
        target = (
            preferred.target if preferred
            else None if alternatives
            else new_destination(path, spec, priority)
        )
    else:
        target = None

    return Draft(
        draft.operation, draft.value, target, draft.sync,
        draft.create_counterpart, draft.authorize_new_target,
        draft.batch_preferred_source,
    )


def _seal(images):
    payload = json.dumps(
        [asdict(item) for item in images],
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _immutable_contract_value(value):
    """Accept only the contract's frozen records and immutable value leaves."""
    if value is None or isinstance(value, (str, int)):
        return True
    if isinstance(value, tuple):
        return all(_immutable_contract_value(item) for item in value)
    if type(value) in (
        FileIdentity, OutputIdentity, Target, Change, ImageContract,
    ):
        return all(
            _immutable_contract_value(getattr(value, field.name))
            for field in fields(value)
        )
    return False


@dataclass(frozen=True, slots=True, init=False)
class _ExecutionSession:
    """One validated approval with private, indexed image snapshots."""

    _images: object
    seal: str

    def image(self, source: str) -> ImageContract:
        try:
            return deepcopy(self._images[source])
        except (KeyError, TypeError) as exc:
            raise ValueError(
                "Source is not uniquely present in the approved contract"
            ) from exc


def open_execution_session(
    plan: ExecutionContract, *, approved_seal: str,
) -> _ExecutionSession:
    """Validate the complete approved contract once before batch execution."""
    from kim_process import checkpoint

    checkpoint()
    if (
        not isinstance(plan, ExecutionContract)
        or plan.schema_version != 1
        or not isinstance(plan.images, tuple)
        or not isinstance(approved_seal, str)
        or approved_seal != plan.seal
    ):
        raise ValueError("Execution contract was not approved")

    try:
        images = deepcopy(plan.images)
        if not all(isinstance(image, ImageContract) for image in images):
            raise ValueError("Malformed execution contract")
        if _seal(images) != approved_seal:
            raise ValueError("Execution contract was not approved")
    except (TypeError, AttributeError) as exc:
        raise ValueError("Malformed execution contract") from exc

    index = {}
    destinations = set()
    has_change = False
    for image in images:
        checkpoint()
        if not _immutable_contract_value(image):
            raise ValueError("Execution contract contains mutable values")
        if not isinstance(image.source, str) or not image.source:
            raise ValueError("Malformed execution contract source")
        if image.source in index:
            raise ValueError("Duplicate source in approved contract")
        if (
            not isinstance(image.identity, FileIdentity)
            or image.identity.path != image.source
            or not isinstance(image.sidecars, tuple)
            or not all(isinstance(sidecar, FileIdentity) for sidecar in image.sidecars)
        ):
            raise ValueError("Malformed execution contract identity")
        if image.output is not None:
            if (
                not isinstance(image.output, OutputIdentity)
                or not isinstance(image.output.path, str)
                or not image.output.path
                or not isinstance(image.output.parent, str)
            ):
                raise ValueError("Malformed execution contract output")
            if image.output.path in destinations:
                raise ValueError("Duplicate output in approved contract")
            destinations.add(image.output.path)
        if (
            not isinstance(image.changes, tuple)
            or not all(isinstance(change, Change) for change in image.changes)
        ):
            raise ValueError("Malformed execution contract changes")
        if any(change.status == "blocked" for change in image.changes):
            raise ValueError("Execution contract contains blocked operations")
        if any(change.status == "valid" for change in image.changes):
            has_change = True
        index[image.source] = image

    if not has_change:
        raise ValueError("Execution contract has no changes to publish")

    session = object.__new__(_ExecutionSession)
    object.__setattr__(session, "_images", MappingProxyType(index))
    object.__setattr__(session, "seal", approved_seal)
    return session


def build_execution_contract(
    paths, records, drafts, batch_sessions=(),
    source_drafts=(), gps_drafts=None, priority=(),
    destination_directory=None, locale=""
) -> ExecutionContract:
    """Build a non-executable snapshot from current in-memory drafts."""
    from kim_metadata_editor import FIELD_SPECS, _plan_draft, metadata_write_format
    from kim_metadata_reader import MetadataRecord
    from kim_destination import absolute

    from kim_destination import DestinationReservations
    from kim_process import checkpoint

    gps_drafts = gps_drafts or {}
    images = []
    reserved = DestinationReservations()

    for item in dict.fromkeys(paths):
        checkpoint()
        path = absolute(item)
        issues = []
        identity = None
        sidecars = ()
        output = None

        try:
            identity = _snapshot(path)
            sidecars = tuple(
                _snapshot(name) for name in _sidecar_names(path)
            )
        except (OSError, ValueError) as exc:
            issues.append("Source/sidecar blocked: " + str(exc))

        record = records.get(
            path, MetadataRecord(path, error="Metadata scan is incomplete")
        )
        changes = []

        for spec in FIELD_SPECS:
            draft, conflict = _plan_draft(
                path, spec, drafts, "Combined", batch_sessions
            )
            selected = []
            if draft.operation != "Leave unchanged":
                selected.append((
                    _resolve_batch_target(
                        path, record, spec, draft, batch_sessions,
                        priority, locale,
                    ),
                    conflict,
                ))

            selected.extend(
                (other, "")
                for source, field, other in source_drafts
                if source == path and field == spec.key
                and other.operation != "Leave unchanged"
            )
            for proposed, problem in selected:
                changes.append(_description(
                    path, record, spec, proposed, priority, problem
                ))

        if path in gps_drafts:
            changes.append(_gps_change(path, gps_drafts[path]))

        counts = {}
        for change in changes:
            if change.target and change.kind == "descriptive":
                counts[change.target] = counts.get(change.target, 0) + 1

        changes = [
            replace(
                change, status="blocked",
                reason="Duplicate writes to one metadata target",
            )
            if change.target and counts.get(change.target, 0) > 1
            else change
            for change in changes
        ]

        if any(change.status == "valid" for change in changes):
            try:
                output = _output(
                    path, destination_directory, reserved,
                )
                if not output.expected_absent:
                    issues.append("Planned output filename is occupied")
            except (OSError, ValueError) as exc:
                issues.append("Destination blocked: " + str(exc))

        if issues:
            changes.append(Change(
                "safety", "Image and destination", "Block publication",
                "", None, "blocked", "; ".join(issues),
            ))

        images.append(ImageContract(
            path, identity, sidecars, output, tuple(changes),
            metadata_write_format(record) or "",
        ))

    destinations = {}
    for image in images:
        if image.output is not None:
            destinations[image.output.path] = (
                destinations.get(image.output.path, 0) + 1
            )

    unique_images = []
    for image in images:
        if image.output and destinations[image.output.path] > 1:
            image = replace(
                image,
                changes=image.changes + (
                    Change(
                        "safety", "Output destination",
                        "Block publication", "", None, "blocked",
                        "Multiple images would share an output filename",
                    ),
                ),
            )
        unique_images.append(image)

    frozen = tuple(unique_images)
    return ExecutionContract(frozen, _seal(frozen))


def verify_execution_contract(plan: ExecutionContract) -> None:
    """Recheck a snapshot without ever invoking a publisher."""
    if plan.schema_version != 1:
        raise ValueError("Unsupported execution contract version")
    if plan.seal != _seal(plan.images):
        raise ValueError("Execution contract changed after review")
    if plan.blocked:
        raise ValueError("Execution contract contains blocked operations")
    if not any(
        change.status == "valid"
        for image in plan.images
        for change in image.changes
    ):
        raise ValueError("Execution contract has no changes to publish")

    for image in plan.images:
        verify_image_contract(image)


def verify_image_contract(image: ImageContract) -> None:
    """Recheck one frozen image and its exact destination."""
    if (
        image.identity is None
        or _snapshot(image.source) != image.identity
    ):
        raise ValueError("Image changed after review")

    current_sidecars = tuple(
        _snapshot(name) for name in _sidecar_names(image.source)
    )
    if current_sidecars != image.sidecars:
        raise ValueError("Sidecar or membership changed after review")

    if image.output is not None:
        info = os.stat(image.output.parent)
        if (
            info.st_dev, info.st_ino
        ) != (
            image.output.parent_device,
            image.output.parent_inode,
        ):
            raise ValueError("Output directory changed after review")
        if os.path.lexists(image.output.path):
            raise ValueError("Approved output filename is now occupied")


def compile_image_assignments(image: ImageContract):
    """Compile only explicitly qualified descriptive changes."""
    from kim_metadata_execution import (
        reviewed_metadata_assignments,
        validate_iptc_encoding,
    )
    from kim_metadata_editor import FIELD_SPECS

    specs = {spec.key: spec for spec in FIELD_SPECS}
    assignments = []

    if any(change.status == "blocked" for change in image.changes):
        raise ValueError("Image contains blocked operations")

    for change in image.changes:
        if change.status in ("noop", "unchanged"):
            continue

        if (
            change.status != "valid"
            or change.kind != "descriptive"
            or change.synchronization_requested
            or change.target is None
        ):
            raise ValueError("Unqualified Editor operation")

        target = change.target
        spec = specs.get(change.field)

        if (
            spec is None
            or target.source_path != image.source
            or target.source not in ("Embedded XMP", "IPTC-IIM", "EXIF")
        or (target.source == "EXIF" and (
            spec.exact_exif not in QUALIFIED_EXACT_EXIF_TAGS
            or image.metadata_format not in QUALIFIED_EXACT_EXIF_CONTAINERS
        ))
        ):
            raise ValueError("Unqualified metadata target")

        expected = (
            spec.xmp if target.source == "Embedded XMP"
            else spec.exif if target.source == "EXIF" else spec.iim
        )

        if not expected or target.qualified_tag != expected:
            raise ValueError("Metadata target does not match its field")

        field = expected

        if target.source == "Embedded XMP" and spec.language_alt:
            import re

            if not target.language or not re.fullmatch(
                r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*",
                target.language,
            ):
                raise ValueError("Invalid or missing language target")

            field += "-" + target.language

        elif target.language is not None:
            raise ValueError("Unexpected metadata language target")

        value = change.assignment_value

        if spec.multiple:
            if not isinstance(value, tuple):
                raise ValueError("Expected a typed metadata list")
        elif not isinstance(value, str):
            raise ValueError("Expected a typed scalar value")

        if field in QUALIFIED_EXACT_EXIF_TAGS and not value.isascii():
            raise ValueError(f"{field} requires ASCII text")

        if target.source == "IPTC-IIM" and spec.iim_limit:
            values = value if isinstance(value, tuple) else (value,)

            if any(
                len(item.encode("utf-8")) > spec.iim_limit
                for item in values
            ):
                raise ValueError("Legacy IPTC byte limit exceeded")

        assignments.append((field, value))

    if not assignments:
        raise ValueError("No qualified metadata assignments")

    edits = reviewed_metadata_assignments(assignments)
    validate_iptc_encoding(image.source, edits)

    return tuple(edits.items())


def execute_approved_image(
    plan: ExecutionContract | _ExecutionSession,
    source: str,
    *,
    approved_seal: str,
):
    """Publish one explicitly approved, create-only Editor derivative.

    The caller must supply the exact seal accepted in final review.
    The Editor batch worker passes a session validated before its first image.
    """
    from kim_metadata_execution import (
        image_fingerprint,
        color_profiles,
        write_exiftool,
        verify_metadata_edit,
        execute_staged_metadata,
    )
    from kim_destination import target_snapshot
    from kim_process import identity, stage, checkpoint

    session = (
        plan if isinstance(plan, _ExecutionSession)
        else open_execution_session(plan, approved_seal=approved_seal)
    )
    if approved_seal != session.seal:
        raise ValueError("Execution contract was not approved")
    image = session.image(source)

    if image.output is None or not image.output.expected_absent:
        raise ValueError("No approved create-only output")

    from kim_metadata_editor import _METADATA_WRITE_EXTENSIONS

    approved_format = image.metadata_format

    if (
        approved_format not in _METADATA_WRITE_EXTENSIONS
        or Path(image.source).suffix.lower()
            not in _METADATA_WRITE_EXTENSIONS[approved_format]
    ):
        raise ValueError("Editor writing is not qualified for this container")

    # Shared staging performs the complete approved image
    # and sidecar verification before creating a private copy.
    # Do not repeat the same full verification here.
    assignments = compile_image_assignments(image)

    entry = {
        "source": image.source,
        "identity": identity(image.source),
        "target": image.output.path,
        "destination": target_snapshot(image.output.path),
        "publication": "create",
        "status": "change",
    }

    if entry["destination"]["parent"] != [
        image.output.parent_device,
        image.output.parent_inode,
    ]:
        raise ValueError("Output directory changed after review")

    if entry["destination"]["entry"] is not None:
        raise ValueError("Approved output filename is now occupied")

    def revalidate():
        checkpoint()
        verify_image_contract(image)

    def prepare(snapshot, output):
        stage("Inspecting original decoded image")
        pixels = image_fingerprint(snapshot)

        coder = pixels.split(None, 1)[0].decode("ascii")

        heif_formats = {"HEIC", "HEIF"}

        if (
            coder != approved_format
            and not {coder, approved_format} <= heif_formats
            and not (
                approved_format == "AVIF" and coder == "HEIC"
            )
        ):
            raise ValueError(
                "Decoded container differs from the approved format"
            )

        def write_and_verify(reference, container=None, profiles=None):
            options = {}
            if container is not None and container.kind not in ('plain', 'sef'):
                options['auxiliary'] = container

            write_exiftool(reference, output, assignments, **options)

            verify_metadata_edit(
                reference, output, assignments,
                pixels, profiles,
                encoded_format=approved_format, descriptive=True,
                decoded_only=approved_format in (
                    "WEBP", "HEIC", "HEIF", "AVIF", "JXL", "JP2",
                ),
            )

        if approved_format == 'JPEG':
            import tempfile
            from kim_jpeg_gainmap import protected_read
            from kim_jpeg_descriptive import descriptive_reference

            reference_data, removed, container = descriptive_reference(
                protected_read(snapshot)
            )

            if removed != image.c2pa_removed:
                raise ValueError(
                    "JPEG preservation requirements differ from the approved review."
                )

            if removed:
                stage("Inspecting original color profiles")
                profiles = color_profiles(snapshot)

                stage("Removing approved invalidated Content Credentials")

                with tempfile.TemporaryDirectory(
                    prefix=".kimng-credentials.",
                    dir=Path(snapshot).parent,
                ) as directory:
                    reference = Path(directory) / snapshot.name
                    reference.write_bytes(reference_data)
                    write_and_verify(reference, container, profiles)
            else:
                write_and_verify(snapshot, container)
        else:
            if image.c2pa_removed:
                raise ValueError("Unexpected JPEG credential removal authorization.")

            write_and_verify(snapshot)

        return True

    return execute_staged_metadata(
        entry,
        prepare,
        original_update_authorized=False,
        revalidate=revalidate,
    )


def qualify_editor_review(plan):
    """Mark unsupported operations before final approval."""
    from kim_process import checkpoint

    images = []

    for image in plan.images:
        checkpoint()
        changes = image.changes
        c2pa_removed = False

        if any(
            change.kind == "gps"
            for change in changes
        ):
            changes += (
                Change(
                    "safety", "Publication",
                    "Block publication", "", None, "blocked",
                    "This writing phase supports descriptive "
                    "embedded metadata only. GPS drafts are retained.",
                ),
            )

        if (
            any(change.status == "valid" for change in changes)
            and not any(change.status == "blocked" for change in changes)
        ):
            try:
                compile_image_assignments(image)
                if image.metadata_format == 'JPEG':
                    from kim_jpeg_descriptive import review_preservation

                    c2pa_removed = review_preservation(
                        image.source, image.identity.sha256
                    )
            except (OSError, ValueError) as exc:
                changes += (
                    Change(
                        "safety", "Publication",
                        "Block publication", "", None,
                        "blocked", str(exc),
                    ),
                )

        blocked = any(
            change.status == "blocked"
            for change in changes
        )

        images.append(replace(
            image,
            changes=changes,
            output=None if blocked else image.output,
            c2pa_removed=c2pa_removed and not blocked,
        ))

    frozen = tuple(images)
    return ExecutionContract(frozen, _seal(frozen))


def approved_editor_subset(plan, *, exclude_blocked=False):
    """Freeze the qualified subset of the reviewed contract."""
    if plan.schema_version != 1 or plan.seal != _seal(plan.images):
        raise ValueError("Review contract changed")

    if plan.blocked and not exclude_blocked:
        raise ValueError("Explicitly exclude blocked images")

    images = tuple(
        image for image in plan.images
        if image.output is not None
        and image.output.expected_absent
        and not any(
            change.status == "blocked"
            for change in image.changes
        )
        and any(
            change.status == "valid"
            for change in image.changes
        )
    )

    if not images:
        raise ValueError("No qualified images to publish")

    return ExecutionContract(images, _seal(images))


def editor_review_rows(plan, records):
    """Present the exact frozen targets and typed values."""
    from kim_metadata_editor import FIELD_SPECS
    from kim_metadata_sources import metadata_representations

    specs = {spec.key: spec for spec in FIELD_SPECS}
    rows = []

    def display(value):
        if isinstance(value, (tuple, list)):
            return "\n".join(map(str, value))
        return "" if value is None else str(value)

    for image in plan.images:
        record = records.get(image.source)

        blocked = any(
            change.status == "blocked"
            for change in image.changes
        )

        for change in image.changes:
            target = change.target
            spec = specs.get(change.field)

            before = "Not present"
            targets = ""
            untouched = []

            if target is not None:
                targets = (
                    target.source + ": " + target.qualified_tag
                    + (
                        " (" + target.language + ")"
                        if target.language else ""
                    )
                )

            if (
                record is not None
                and spec is not None
                and target is not None
            ):
                for representation in metadata_representations(
                    record, spec
                ):
                    if _typed_target(representation.target) == target:
                        before = display(representation.value)
                    else:
                        untouched.append(
                            representation.source + ": "
                            + representation.qualified_tag
                            + (
                                " (" + representation.language + ")"
                                if representation.language else ""
                            )
                        )

            value = change.assignment_value

            if change.status == "valid" and value is not None:
                after = display(value) if value else "(cleared)"
            else:
                after = change.value

            status = change.status
            warning = change.reason

            if blocked and status == "valid":
                status = "blocked"
                warning = (
                    "Another operation blocks publication "
                    "of this image."
                )

            preservation_warning = ""

            if image.c2pa_removed and not blocked:
                from kim_jpeg_descriptive import CREDENTIAL_DISCLOSURE

                preservation_warning = CREDENTIAL_DISCLOSURE

                if status == "valid":
                    warning = "; ".join(filter(
                        None, (warning, preservation_warning)
                    ))

            rows.append({
                "preservation_warning": preservation_warning,
                "image": Path(image.source).name,
                "path": image.source,
                "field": spec.label if spec else change.field,
                "operation": change.operation,
                "status": status,
                "before": before,
                "after": after,
                "warning": warning,
                "sources": target.source if target else "",
                "targets": targets,
                "untouched": "; ".join(untouched),
                "result": (
                    image.output.path
                    if image.output is not None and not blocked
                    else "No output planned"
                ),
            })

    return rows
