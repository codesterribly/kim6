"""Guarded publication of completed stages for existing metadata actions."""
from contextlib import ExitStack
import os
from pathlib import Path

from kim_destination import verify_entry
from kim_preview import PostPublicationDurabilityError
from kim_process import (
    _open_directory_chain, checkpoint, open_inspection_fd, rename_no_replace,
    source_token, validate_publication_component,
)


def _directory_identity(info):
    return info.st_dev, info.st_ino


def _release_lock(parent, name, owner, failure, published):
    try:
        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if _directory_identity(current) != owner:
            raise OSError("The publication lock was replaced. The new entry was retained.")
        os.rmdir(name, dir_fd=parent)
        os.fsync(parent)
    except OSError as exc:
        detail = f"Could not clean up the original-file publication lock: {exc}"
        if failure:
            failure.add_note(detail)
        else:
            error = PostPublicationDurabilityError if published else OSError
            raise error(detail) from exc


def modify_reviewed_original(entry, workspace_path, before, *, authorized, revalidate, modify):
    """Run a single original mutation while holding the reviewed parent's owned lock."""
    target = Path(entry["target"])
    if (authorized is not True or entry["status"] != "change"
            or entry["publication"] != "overwrite" or target != Path(entry["source"])
            or entry["destination"]["entry"] != entry["identity"]):
        raise ValueError("Original modification requires explicit reviewed authority.")
    validate_publication_component(target.name)
    lock = ".kimng-publish.lock"
    with ExitStack() as stack:
        directory = _open_directory_chain(target.parent.resolve(strict=True))
        stack.callback(os.close, directory)
        parent = _directory_identity(os.fstat(directory))
        if parent != tuple(entry["destination"]["parent"]):
            raise ValueError("Destination parent changed since review.")
        if (not workspace_path.name.startswith(".kimng-stage.")
                or _directory_identity(workspace_path.parent.stat()) != parent):
            raise ValueError("Original modification requires a destination-local private stage.")
        workspace = os.open(workspace_path.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=directory)
        stack.callback(os.close, workspace)
        info = os.fstat(workspace)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("The metadata stage is not private.")
        os.mkdir("publication-lock", mode=0o700, dir_fd=workspace)
        own = os.open("publication-lock", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=workspace)
        stack.callback(os.close, own)
        owner = _directory_identity(os.fstat(own))
        checkpoint()
        rename_no_replace(workspace, "publication-lock", directory, target.parent / lock,
                          label="Original-file publication lock")
        completed = False
        failure = None
        try:
            os.fsync(directory)
            revalidate()
            verify_entry(entry)
            original = os.stat(target.name, dir_fd=directory, follow_symlinks=False)
            if (source_token(original), original.st_atime_ns) != (source_token(before), before.st_atime_ns):
                raise ValueError("The original changed since review.")
            if _directory_identity(os.stat(lock, dir_fd=directory, follow_symlinks=False)) != owner:
                raise ValueError("The original-file publication lock changed.")
            checkpoint()
            modify(directory, workspace)
            completed = True
        except BaseException as exc:
            failure = exc
            raise
        finally:
            _release_lock(directory, lock, owner, failure, completed)


def replace_reviewed_original(entry, output, before, *, authorized, revalidate):
    target = Path(entry["target"])
    output = Path(output)
    token = source_token(output.lstat())
    def replace(directory, workspace):
        pinned = Path(f"/proc/self/fd/{workspace}") / output.name
        with os.fdopen(open_inspection_fd(pinned), "rb") as stream:
            staged = os.fstat(stream.fileno())
            if (source_token(staged) != token or not staged.st_size
                    or staged.st_dev != os.fstat(directory).st_dev):
                raise ValueError("Invalid stage on the destination filesystem.")
            os.fsync(stream.fileno())
            checkpoint()
            current = os.stat(output.name, dir_fd=workspace, follow_symlinks=False)
            if (source_token(current), current.st_atime_ns) != (token, staged.st_atime_ns):
                raise ValueError("The private metadata stage changed before publication.")
            verify_entry(entry)
            os.replace(output.name, target.name, src_dir_fd=workspace, dst_dir_fd=directory)
            try:
                os.fsync(directory)
            except OSError as exc:
                raise PostPublicationDurabilityError(
                    f"Output saved, but the destination directory sync failed: {exc}"
                ) from exc

    modify_reviewed_original(entry, output.parent, before, authorized=authorized,
                             revalidate=revalidate, modify=replace)
