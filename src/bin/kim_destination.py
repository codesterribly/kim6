"""Validation of a shared directory for derivative-image reviews."""
import os
from pathlib import Path


def validate_shared_directory(value):
    """Return a canonical directory or the empty per-source choice.

    Existing symlink ancestors may resolve normally. The selected directory
    itself must be real, writable and searchable. Execution validates again.
    """
    if value == '':
        return ''
    folder = Path(value)
    if folder.is_absolute() and not folder.is_symlink():
        try:
            resolved = folder.resolve(strict=True)
            if resolved.is_dir() and os.access(resolved, os.W_OK | os.X_OK):
                return str(resolved)
        except (OSError, RuntimeError):
            pass
    raise ValueError('Choose an existing writable directory (not a symbolic link).')
