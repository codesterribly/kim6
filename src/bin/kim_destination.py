"""Validation of a shared directory for derivative-image reviews."""
import os
from pathlib import Path


PATH_CONTROL_CHARACTERS = ("\r", "\n", "\0")


def has_path_control_chars(value):
    """Return whether a path string contains forbidden CR, LF or NUL characters."""
    text = str(value)
    return any(character in text for character in PATH_CONTROL_CHARACTERS)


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
        and not has_path_control_chars(folder)
    ):
        try:
            resolved = folder.resolve(strict=True)
            if resolved.is_dir() and os.access(resolved, os.W_OK | os.X_OK):
                if has_path_control_chars(resolved):
                    raise ValueError('Destination contains a line break.')
                return value if preserve_alias else str(resolved)
        except (OSError, RuntimeError):
            pass
    raise ValueError('Choose an existing writable directory.')


class CollisionSkippedError(ValueError):
    """Raised during planning when collision policy skips an occupied target."""


class CollisionBlockedError(ValueError):
    """Raised during planning when collision policy blocks an occupied target."""


def reserve_numbered_destination(
    candidate_for,
    key_for,
    reserved,
    *,
    start=0,
    maximum=None,
    collision_policy="number",
):
    """Reserve an available destination candidate according to collision policy.

    The caller supplies naming and directory identity
    semantics. Reservation is private to the current plan.

    Filesystem entries, including dangling symlinks, and
    already reserved physical destinations are occupied.

    Supported collision_policy values:
      - 'number': append incrementing numeric suffixes (default).
      - 'skip': raise CollisionSkippedError when the initial candidate is occupied.
      - 'block': raise CollisionBlockedError when the initial candidate is occupied.

    This function never creates directories or files.
    """
    import os
    from kim_process import checkpoint

    if collision_policy not in ("number", "skip", "block"):
        raise ValueError("Invalid destination collision policy.")

    if collision_policy != "number" and start != 0:
        raise ValueError(
            "Skip and block require an unnumbered candidate."
        )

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

        if number == start:
            if collision_policy == "skip":
                raise CollisionSkippedError(
                    "Output filename already exists (skipped by collision policy): "
                    + Path(candidate).name
                )
            if collision_policy == "block":
                raise CollisionBlockedError(
                    "Output filename already exists (blocked by collision policy): "
                    + Path(candidate).name
                )

        number += 1

    raise ValueError(
        "Unable to find a free numbered output filename"
    )


DESTINATION_MODE_KEY = "KIM_DESTINATION_MODE"
DESTINATION_FOLDER_KEY = "KIM_DESTINATION_FOLDER"


def valid_destination_preference(value):
    """Validate stored path syntax without requiring a mounted folder."""
    return (
        isinstance(value, str)
        and len(value.encode("utf-8")) <= 4096
        and not has_path_control_chars(value)
        and (not value or Path(value).is_absolute())
    )


def preferred_destination_from_settings(*, validate=True):
    """Read the preferred destination through the protected Settings reader."""
    from kim_settings_file import read_settings

    base = Path(
        os.environ.get("XDG_CONFIG_HOME")
        or str(Path.home() / ".config")
    )

    path = base / "kimng" / "settings.conf"

    mode = "source"
    folder = ""

    try:
        for key, value in read_settings(path):
            if key == DESTINATION_MODE_KEY:
                mode = value
            elif key == DESTINATION_FOLDER_KEY:
                folder = value

    except (OSError, UnicodeError, ValueError) as error:
        raise ValueError(
            "Unable to read destination preferences: " + str(error)
        ) from error

    if mode not in ("source", "preferred"):
        raise ValueError("Invalid default destination preference.")

    if not valid_destination_preference(folder):
        raise ValueError("Invalid preferred destination folder.")

    if mode == "source":
        return ""

    if not folder:
        raise ValueError("Choose a preferred destination folder.")

    return validate_shared_directory(folder) if validate else folder


def initial_derivative_destination(explicit=None):
    """Resolve the initial destination of a new derivative workflow.

    None means no destination has been supplied.
    An empty string explicitly selects beside each source.

    Resolve Settings only during workflow initialization, never
    during review reconstruction or approved execution.
    """
    if explicit is None:
        return preferred_destination_from_settings()

    if not isinstance(explicit, str):
        raise ValueError("Invalid output directory.")

    if has_path_control_chars(explicit):
        raise ValueError("Invalid output directory.")

    return explicit
