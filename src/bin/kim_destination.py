"""Validation of a shared directory for derivative-image reviews."""
import os
from pathlib import Path


def validate_shared_directory(value, *, preserve_alias=False):
    """Return a canonical directory or the empty per-source choice.

    Existing directory aliases, including the selected directory itself,
    resolve to a canonical writable and searchable directory.
    The canonical path is presented for review and used for publication.
    Execution validates the approved destination again.
    """
    if value == '':
        return ''
    folder = Path(value)
    if (
        folder.is_absolute()
        and '\\n' not in str(folder)
        and '\\r' not in str(folder)
    ):
        try:
            resolved = folder.resolve(strict=True)
            if resolved.is_dir() and os.access(resolved, os.W_OK | os.X_OK):
                if any(c in str(resolved) for c in ('\\n', '\\r')):
                    raise ValueError('Destination contains a line break.')
                return value if preserve_alias else str(resolved)
        except (OSError, RuntimeError):
            pass
    raise ValueError('Choose an existing writable directory.')


def reserve_numbered_destination(
    candidate_for,
    key_for,
    reserved,
    *,
    start=0,
    maximum=None,
):
    """Reserve the first available destination candidate.

    The caller supplies naming and directory identity
    semantics. Reservation is private to the current plan.

    Filesystem entries, including dangling symlinks, and
    already reserved physical destinations are occupied.

    This function never creates directories or files.
    """
    import os
    from kim_process import checkpoint

    number = start

    while maximum is None or number <= maximum:
        checkpoint()

        candidate = candidate_for(number)
        key = key_for(candidate)

        if (
            key not in reserved
            and not os.path.lexists(candidate)
        ):
            reserved.add(key)
            return candidate, number

        number += 1

    raise ValueError(
        "Unable to find a free numbered output filename"
    )
