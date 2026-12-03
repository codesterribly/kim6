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
