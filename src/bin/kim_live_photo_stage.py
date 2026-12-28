"""Private, verified staging for an explicitly approved Live Photo copy pair."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
from typing import Iterator

from kim_destination import directory_identity
from kim_file_copy import stage_verified_copy
from kim_live_photo_plan import LivePhotoPlan, ResourceOutput, verify_live_photo_plan
from kim_process import (
    _open_directory_chain,
    checkpoint,
    descriptor_identity,
    identity,
    open_inspection_fd,
    private_stage_workspace,
)


@dataclass(frozen=True)
class StagedResource:
    """One verified copy. Its path is usable only within the staging context."""

    output: ResourceOutput
    path: Path
    size: int
    sha256: str
    identity: tuple[int, ...]


def open_bound_destination(output: ResourceOutput) -> int:
    """Return an owned directory descriptor for the approved destination."""
    physical_parent = Path(output.destination_directory).resolve(strict=True)
    parent_fd = _open_directory_chain(physical_parent)
    try:
        if directory_identity(parent_fd) != output.destination_identity:
            raise ValueError("Live Photo destination directory changed since review.")
    except BaseException:
        os.close(parent_fd)
        raise
    return parent_fd


def _stage_path(output: ResourceOutput, stack: ExitStack) -> Path:
    parent_fd = open_bound_destination(output)
    stack.callback(os.close, parent_fd)

    # Keep creation, copying and cleanup on the bound directory even if the
    # displayed directory alias changes while the other resource is staged.
    workspace = stack.enter_context(private_stage_workspace(
        Path(f"/proc/self/fd/{parent_fd}"), report_cleanup=True,
    ))
    stage_fd = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    stack.callback(os.close, stage_fd)
    info = os.fstat(stage_fd)
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError("Live Photo staging directory is not private.")
    return Path(f"/proc/self/fd/{stage_fd}") / Path(output.target).name


def _verify_staged_resource(stage: StagedResource) -> None:
    """Compare the final private copy to the verified digest from its own source."""
    checkpoint()
    expected = stage.identity
    if expected[2] != stage.size:
        raise ValueError("Staged Live Photo resource has the wrong size.")

    digest = hashlib.sha256()
    remaining = stage.size
    with os.fdopen(open_inspection_fd(stage.path), "rb") as stream:
        if tuple(descriptor_identity(stream.fileno())) != expected:
            raise ValueError("Staged Live Photo resource changed before verification.")
        while remaining:
            checkpoint()
            block = stream.read(min(remaining, 1024 * 1024))
            if not block:
                raise ValueError("Staged Live Photo resource is incomplete.")
            digest.update(block)
            remaining -= len(block)
        if (
            digest.hexdigest() != stage.sha256
            or tuple(descriptor_identity(stream.fileno())) != expected
            or tuple(identity(stage.path)) != expected
        ):
            raise ValueError("Staged Live Photo resource differs from the verified copy.")


@contextmanager
def stage_live_photo_pair(
    plan: LivePhotoPlan, *, staging_authorized: bool,
) -> Iterator[tuple[StagedResource, StagedResource]]:
    """Yield both private byte-exact copies after the caller approves this plan.

    The caller must keep the context open while using the staged paths.
    Authorization here covers private staging only.
    """
    if staging_authorized is not True:
        raise ValueError("Live Photo staging requires explicit approval of the pair plan.")

    verify_live_photo_plan(plan)
    with ExitStack() as stack:
        stages = []
        for output in plan.outputs:
            path = _stage_path(output, stack)
            size, digest = stage_verified_copy(
                output.resource.path, path, output.resource.identity[:5],
            )
            stages.append(StagedResource(output, path, size, digest, tuple(identity(path))))

        still, movie = stages
        # The still could change while the movie is copied. Recheck the
        # complete group and both copies before handing anything off.
        verify_live_photo_plan(plan)
        _verify_staged_resource(still)
        _verify_staged_resource(movie)
        verify_live_photo_plan(plan)
        for staged in (still, movie):
            checkpoint()
            if tuple(identity(staged.path)) != staged.identity:
                raise ValueError("Staged Live Photo resource changed before pair handoff.")
        checkpoint()
        yield still, movie
