"""Read-only plans for a reviewed, create-only copy of a Live Photo pair."""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Iterable, Literal

from kim_destination import (
    DestinationReservations,
    allocate_derivative,
    has_path_control_chars,
    physical_target_key,
    verify_entry,
)
from kim_live_photo import (
    MAX_CANDIDATES,
    MAX_RESOURCE_BYTES,
    Association,
    Resource,
    recognize_live_photo,
)
from kim_process import checkpoint, validate_workflow_component


_EXTENSIONS = {
    "JPEG": (".jpg", ".jpeg"),
    "HEIC": (".heic",),
    "MOV": (".mov",),
}


@dataclass(frozen=True)
class ResourceOutput:
    """Describe one resource and its exact, currently unoccupied output."""

    role: Literal["still", "movie"]
    resource: Resource
    target: str
    destination_identity: tuple[int, int]

    @property
    def destination_directory(self) -> str:
        return os.path.dirname(self.target)


@dataclass(frozen=True)
class LivePhotoPlan:
    """One review group, with no authority to execute or publish it."""

    association: Association
    outputs: tuple[ResourceOutput, ResourceOutput]
    operation: Literal["live-photo-paired-copy"] = field(default="live-photo-paired-copy", init=False)
    policy: Literal["create"] = field(default="create", init=False)


def _target_parts(target: str | Path) -> tuple[str, str]:
    target = os.fspath(target)
    if not os.path.isabs(target):
        raise ValueError("Choose an absolute output path for each Live Photo resource.")
    directory, name = os.path.split(target)
    validate_workflow_component(name, error_type=ValueError)
    return directory, name


def _verify_output_extension(role: str, resource: Resource, name: str) -> None:
    if Path(name).suffix.casefold() not in _EXTENSIONS[resource.file_type]:
        raise ValueError(f"Output extension must match the {resource.file_type} {role} resource.")


def _plan_output(
    role: Literal["still", "movie"],
    resource: Resource,
    target: str | Path,
    reserved: DestinationReservations,
) -> ResourceOutput:
    if has_path_control_chars(resource.path):
        raise ValueError("Live Photo source path contains an unsupported control character.")
    directory, name = _target_parts(target)
    # Use the same physical reservations for both outputs. An occupied
    # exact name blocks the entire group, even when reached through an alias.
    target, snapshot = allocate_derivative(
        resource.path, name, directory, reserved, collision_policy="block",
    )
    _verify_output_extension(role, resource, name)
    parent_device, parent_inode = snapshot["parent"]
    return ResourceOutput(role, resource, target, (parent_device, parent_inode))


def build_live_photo_plan(
    still: str | Path,
    candidates: Iterable[str | Path],
    *,
    still_target: str | Path,
    movie_target: str | Path,
) -> LivePhotoPlan:
    """Plan exact same-format copies using only the supplied MOV candidates."""
    checkpoint()
    association = recognize_live_photo(still, candidates)
    movie = association.companion
    if association.status != "verified pair" or movie is None:
        raise ValueError(f"{association.status}: {association.reason}")
    if association.still.identity[:2] == movie.identity[:2]:
        raise ValueError("Live Photo resources must be separate files.")

    reserved = DestinationReservations()
    plan = LivePhotoPlan(association, (
        _plan_output("still", association.still, still_target, reserved),
        _plan_output("movie", movie, movie_target, reserved),
    ))
    verify_live_photo_plan(plan)
    return plan


def verify_live_photo_plan(plan: LivePhotoPlan) -> None:
    """Check the complete group, its source identities and exact empty destinations."""
    checkpoint()
    if (
        not isinstance(plan, LivePhotoPlan)
        or plan.policy != "create"
        or plan.operation != "live-photo-paired-copy"
    ):
        raise ValueError("Expected a create-only Live Photo pair plan.")

    association = plan.association
    still, movie = association.still, association.companion
    if (
        association.status != "verified pair"
        or movie is None
        or not still.identifier
        or still.identifier != movie.identifier
        or len(association.candidates) > MAX_CANDIDATES
        or {candidate.identity[:2] for candidate in association.candidates
            if candidate.identifier == still.identifier} != {movie.identity[:2]}
        or movie not in association.candidates
        or still.identity[:2] == movie.identity[:2]
        or still.file_type not in ("JPEG", "HEIC")
        or movie.file_type != "MOV"
        or tuple((output.role, output.resource) for output in plan.outputs)
        != (("still", still), ("movie", movie))
    ):
        raise ValueError("Live Photo outputs do not match the verified pair association.")

    targets = set()
    for output in plan.outputs:
        checkpoint()
        resource = output.resource
        if has_path_control_chars(resource.path):
            raise ValueError("Live Photo source path contains an unsupported control character.")
        if len(resource.identity) != 8 or not 0 < resource.identity[2] <= MAX_RESOURCE_BYTES:
            raise ValueError("Live Photo source is outside the qualified resource size limit.")

        _, name = _target_parts(output.target)
        _verify_output_extension(output.role, resource, name)

        verify_live_photo_output(output)
        key = physical_target_key(output.target)
        if key in targets:
            raise ValueError("Live Photo outputs resolve to the same destination.")
        targets.add(key)


def verify_live_photo_output(output: ResourceOutput) -> None:
    """Recheck a qualified source and its still-unoccupied reviewed output."""
    checkpoint()
    verify_entry({
        "source": output.resource.path,
        "identity": list(output.resource.identity),
        "status": "change",
        "target": output.target,
        "destination": {"parent": list(output.destination_identity), "entry": None},
    })
