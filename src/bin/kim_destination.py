"""Validation of a shared directory for derivative-image reviews."""
import os
from pathlib import Path

from kim_process import checkpoint


PATH_CONTROL_CHARACTERS = ("\r", "\n", "\0")


def has_path_control_chars(value):
    """Return whether a path string contains forbidden CR, LF or NUL characters."""
    text = value if isinstance(value, str) else str(value)
    return "\r" in text or "\n" in text or "\0" in text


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


class DestinationReservations(set):
    """Plan-scoped reservation set with reserved-run skip tracking.

    Behaves as a standard set of reserved physical destination keys
    while tracking contiguous runs of already-reserved numbers per
    naming family so repeated allocations do not rescan previously
    reserved slots.

    Filesystem-occupied slots are never added to skip runs, so
    candidates that become free on disk remain eligible.
    """

    def __init__(self, iterable=()):
        super().__init__(iterable)
        self._reserved_runs = {}

    def next_unreserved(self, family, number):
        state = self._reserved_runs.get(family)
        if state is None or number < 0:
            return number
        if isinstance(state, int):
            return state if number < state else number
        watermark, runs = state
        if number < watermark:
            number = watermark
        if number in runs:
            end = number
            while end in runs:
                end = runs[end]
            current = number
            while current != end:
                nxt = runs[current]
                runs[current] = end
                current = nxt
            return end
        return number

    def mark_reserved(self, family, number):
        if number < 0:
            return
        state = self._reserved_runs.get(family)
        if state is None:
            if number == 0:
                self._reserved_runs[family] = 1
            else:
                self._reserved_runs[family] = [0, {number: number + 1}]
            return
        if isinstance(state, int):
            if number == state:
                self._reserved_runs[family] = state + 1
            elif number > state:
                self._reserved_runs[family] = [state, {number: number + 1}]
            return
        watermark, runs = state
        if number < watermark:
            return
        if number == watermark:
            watermark = number + 1
            while watermark in runs:
                watermark = runs.pop(watermark)
            state[0] = watermark
            if not runs:
                self._reserved_runs[family] = watermark
        elif number not in runs:
            runs[number] = number + 1

    def _reset_runs(self):
        self._reserved_runs.clear()

    def clear(self):
        super().clear()
        self._reset_runs()

    def discard(self, element):
        if element in self:
            super().discard(element)
            self._reset_runs()

    def remove(self, element):
        super().remove(element)
        self._reset_runs()

    def pop(self):
        value = super().pop()
        self._reset_runs()
        return value

    def difference_update(self, *others):
        before = len(self)
        super().difference_update(*others)
        if len(self) != before:
            self._reset_runs()

    def symmetric_difference_update(self, other):
        super().symmetric_difference_update(other)
        self._reset_runs()

    def intersection_update(self, *others):
        before = len(self)
        super().intersection_update(*others)
        if len(self) != before:
            self._reset_runs()

    def __isub__(self, other):
        before = len(self)
        result = super().__isub__(other)
        if len(self) != before:
            self._reset_runs()
        return result

    def __ixor__(self, other):
        result = super().__ixor__(other)
        self._reset_runs()
        return result

    def __iand__(self, other):
        before = len(self)
        result = super().__iand__(other)
        if len(self) != before:
            self._reset_runs()
        return result


def reserve_numbered_destination(
    candidate_for,
    key_for,
    reserved,
    *,
    start=0,
    maximum=None,
    collision_policy="number",
    family=None,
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
    if collision_policy not in ("number", "skip", "block"):
        raise ValueError("Invalid destination collision policy.")

    if collision_policy != "number" and start != 0:
        raise ValueError(
            "Skip and block require an unnumbered candidate."
        )

    track_runs = (
        family is not None
        and isinstance(reserved, DestinationReservations)
    )
    skip_runs = track_runs and collision_policy == "number"

    number = start

    if skip_runs:
        skipped = reserved.next_unreserved(family, number)
        if maximum is not None and number <= maximum < skipped:
            checkpoint()
        number = skipped

    while maximum is None or number <= maximum:
        checkpoint()

        candidate = candidate_for(number)
        key = key_for(candidate)

        if key in reserved:
            if skip_runs:
                reserved.mark_reserved(family, number)
                number = reserved.next_unreserved(family, number + 1)
                continue
        elif not os.path.lexists(candidate):
            reserved.add(key)
            if track_runs and (number > 0 or family in reserved._reserved_runs):
                reserved.mark_reserved(family, number)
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
        if skip_runs:
            number = reserved.next_unreserved(family, number)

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
