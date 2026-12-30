"""Coordinated create-only publication of one explicitly approved Live Photo pair."""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Literal

from kim_destination import physical_target_key
from kim_live_photo_plan import (
    LivePhotoPlan,
    verify_live_photo_output,
    verify_live_photo_plan,
)
from kim_live_photo_stage import StagedResource, open_bound_destination, stage_live_photo_pair
from kim_process import (
    ProcessCancelled,
    checkpoint,
    descriptor_identity,
    identity,
    open_inspection_fd,
    publish_completed_file,
    stat_identity,
)


@dataclass(frozen=True)
class PublishedResource:
    """Last observation of a linked resource in its originally bound directory."""

    target: str
    state: Literal["present", "changed", "missing", "replaced", "unknown"]
    destination_bound: bool


@dataclass(frozen=True)
class LivePhotoPublicationResult:
    """Outcome after at least one link. Earlier failures propagate normally."""

    status: Literal["complete", "partial"]
    publications: tuple[PublishedResource, ...]
    error: str | None = None
    cancelled: bool = False
    rollback_blocked: bool = False
    warnings: tuple[str, ...] = ()

    @property
    def retained(self) -> tuple[str, ...]:
        """Paths still bound to a retained inode from this invocation."""
        return tuple(record.target for record in self.publications
                     if record.destination_bound and record.state in ("present", "changed"))


@dataclass(frozen=True)
class _Destination:
    staged: StagedResource
    fd: int

    @property
    def name(self) -> str:
        return Path(self.staged.output.target).name

    def observe(self) -> PublishedResource:
        output = self.staged.output
        try:
            destination_bound = physical_target_key(output.target)[:2] == output.destination_identity
        except OSError:
            destination_bound = False

        try:
            current = stat_identity(os.stat(self.name, dir_fd=self.fd, follow_symlinks=False))
        except FileNotFoundError:
            state = "missing"
        except OSError:
            state = "unknown"
        else:
            expected = self.staged.identity
            if tuple(current[:2]) != expected[:2]:
                state = "replaced"
            # The link itself changes ctime. Compare the other fields.
            elif tuple(current[:4] + current[5:]) != expected[:4] + expected[5:]:
                state = "changed"
            else:
                state = "present"
        return PublishedResource(output.target, state, destination_bound)


def _pin_destination(staged: StagedResource, handles: ExitStack) -> _Destination:
    parent = open_bound_destination(staged.output)
    handles.callback(os.close, parent)
    # Keep the inode alive until the final observation, even if the stage
    # is cleaned up and another writer replaces the public name.
    original = open_inspection_fd(staged.path)
    handles.callback(os.close, original)
    if tuple(descriptor_identity(original)) != staged.identity:
        raise ValueError("Staged Live Photo resource changed before publication.")
    return _Destination(staged, parent)


def publish_live_photo_pair(
    plan: LivePhotoPlan, *, publication_authorized: bool,
) -> LivePhotoPublicationResult:
    """Publish an explicitly approved pair at two exact create-only paths.

    Each link is separate. On interruption, report any surviving output.
    A public pathname cannot be safely unlinked based on an earlier stat.
    """
    if publication_authorized is not True:
        raise ValueError("Live Photo publication requires explicit approval of the complete pair.")

    published: list[_Destination] = []
    error = None
    with ExitStack() as handles:
        try:
            with stage_live_photo_pair(plan, staging_authorized=True) as stages:
                first, second = (_pin_destination(staged, handles) for staged in stages)
                verify_live_photo_plan(plan)
                for destination in (first, second):
                    checkpoint()
                    staged = destination.staged

                    def revalidate():
                        if published:
                            previous = first.observe()
                            if previous.state != "present" or not previous.destination_bound:
                                raise ValueError("The first Live Photo output changed before the second link.")
                            source = first.staged.output.resource
                            if tuple(identity(source.path)) != source.identity:
                                raise ValueError("Live Photo source changed before the second link.")
                            verify_live_photo_output(staged.output)
                            required = (staged,)
                        else:
                            verify_live_photo_plan(plan)
                            required = (first.staged, second.staged)

                        for resource in required:
                            if tuple(identity(resource.path)) != resource.identity:
                                raise ValueError("Staged Live Photo resource changed before publication.")

                    try:
                        publish_completed_file(
                            staged.path, destination.fd, destination.name,
                            revalidate=revalidate,
                        )
                    except (Exception, KeyboardInterrupt):
                        # An interruption may arrive just after the link.
                        if destination.observe().state in ("present", "changed"):
                            published.append(destination)
                        raise
                    published.append(destination)
                    os.fsync(destination.fd)
        except (Exception, KeyboardInterrupt) as exc:
            if not published:
                raise
            error = exc

        observations = tuple(destination.observe() for destination in published)

    if len(observations) == 2 and all(
        record.state == "present" and record.destination_bound for record in observations
    ):
        warnings = (f"Both resources were linked, but completion reported: {error}",) if error else ()
        return LivePhotoPublicationResult("complete", observations, warnings=warnings)

    rollback_blocked = any(record.state in ("present", "changed", "unknown") for record in observations)
    warnings = (
        "A linked output may remain. Safe rollback needs an identity-conditional removal primitive.",
    ) if rollback_blocked else ()
    return LivePhotoPublicationResult(
        "partial", observations,
        error=str(error) if error else "The complete pair is no longer present at the reviewed paths.",
        cancelled=isinstance(error, (ProcessCancelled, KeyboardInterrupt)),
        rollback_blocked=rollback_blocked,
        warnings=warnings,
    )
