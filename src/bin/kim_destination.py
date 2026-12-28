"""Destination paths, reservations and reviewed publication."""
import os
import re
import stat
from pathlib import Path
from typing import Literal, TypedDict

from kim_process import checkpoint, identity, trace_span
from kim_review_classification import classify_preservation


class TargetSnapshot(TypedDict):
    """Filesystem parent/target snapshot captured at planning time."""

    parent: list[int]
    entry: list[int] | None


class DestinationEntry(TypedDict, total=False):
    """Entry fields consumed by destination verification and publication."""

    source: str
    identity: list[int]
    status: Literal["change", "skip", "error"]
    target: str
    destination: TargetSnapshot
    publication: Literal["create", "overwrite"]
    error: str
    warnings: list[str]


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


def absolute(path):
    if has_path_control_chars(path):
        raise ValueError('Paths containing line breaks are unsupported.')
    path = Path(os.path.abspath(path))
    resolved = path.parent.resolve(strict=True) / path.name
    if has_path_control_chars(resolved):
        raise ValueError('Resolved path contains a line break.')
    return str(resolved)


def _logical_absolute_with_parent(path):
    """Validate a logical path and return (logical_str, parent_str, parent_stat)."""
    if isinstance(path, str):
        if (
            path.startswith("/")
            and not path.endswith("/")
            and "//" not in path
            and "/." not in path
        ):
            logical = path
        else:
            logical = str(Path(path).absolute())
    else:
        logical = str(Path(path).absolute())

    if has_path_control_chars(logical):
        raise ValueError('Paths containing line breaks are unsupported.')

    parent = os.path.dirname(logical) or "/"
    physical_parent = os.path.realpath(parent, strict=True)

    if has_path_control_chars(physical_parent):
        raise ValueError('Resolved directory contains a line break.')

    try:
        parent_info = os.stat(physical_parent)
    except OSError:
        parent_info = None

    if parent_info is None or not stat.S_ISDIR(parent_info.st_mode):
        raise ValueError('Parent directory is unavailable: ' + parent)

    return logical, parent, parent_info


def logical_absolute(path):
    """Validate a path without replacing its directory aliases."""
    return _logical_absolute_with_parent(path)[0]


def physical_target_key(target):
    """Identify an output entry independently of its directory spelling."""
    if isinstance(target, str) and target.startswith("/") and not target.endswith("/"):
        parent, name = target.rsplit("/", 1)
        if name and name not in (".", ".."):
            info = os.stat(parent or "/")
            return (info.st_dev, info.st_ino, name)
    path = Path(target)
    info = path.parent.stat()
    return (info.st_dev, info.st_ino, path.name)


def split_name(path):
    if isinstance(path, str) and not path.endswith("/"):
        name = path.rsplit("/", 1)[-1]
        if name in ("", ".", ".."):
            name = Path(path).name
    else:
        name = Path(path).name
    if '.' in name and not (name.startswith('.') and name.count('.')==1):
        stem,ext=name.rsplit('.',1); return stem,('.'+ext if ext else '')
    return name,''


def target_snapshot(target: str | os.PathLike[str]) -> TargetSnapshot:
    if isinstance(target, str) and target.startswith("/") and not target.endswith("/"):
        parent = target.rsplit("/", 1)[0] or "/"
    else:
        parent = str(Path(target).parent)
    try:
        info = os.stat(parent)
    except OSError:
        info = None
    if info is None or not stat.S_ISDIR(info.st_mode) or not os.access(parent, os.W_OK | os.X_OK):
        raise ValueError('Destination directory is unavailable: ' + parent)
    return {'parent': [info.st_dev, info.st_ino],
            'entry': identity(target) if os.path.lexists(target) else None}


def allocate(source, candidate, policy, reserved, separator='_',
             sequential=None, rename=False, *, preserve_alias=False,
             collision_policy="number", _normalized_parent=None):
    parent_info = None
    if _normalized_parent is not None:
        parent_dir, parent_info = _normalized_parent
    elif preserve_alias:
        candidate, parent_dir, parent_info = _logical_absolute_with_parent(candidate)
    else:
        candidate = absolute(candidate)
        parent_dir = os.path.dirname(candidate) or "/"

    stem, ext = split_name(candidate)
    sep = separator or '_'
    parent_prefix = "/" if parent_dir == "/" else parent_dir + "/"

    # A numbered Rename can keep its own existing filename. If the source
    # cannot occur among these candidates, every collision needs a new name.
    number_original = (
        rename and policy == 'overwrite' and separator is not None
        and isinstance(source, str) and candidate != source
        and not source.startswith(f"{parent_prefix}{stem}{sep}")
    )
    if sequential is None and (policy == 'create' or number_original):
        # Canonical callers share the same live directory collision
        # watermarks as logical-path callers. Reservation key spelling
        # stays compatible with the caller's publication policy.
        if parent_info is None and isinstance(reserved, DestinationReservations):
            parent_info = os.stat(parent_dir)
        prefix_len = len(parent_prefix)
        if preserve_alias:
            parent_dev = parent_info.st_dev
            parent_ino = parent_info.st_ino
            key = lambda path: (parent_dev, parent_ino, path[prefix_len:])
            family = (parent_dev, parent_ino, candidate[prefix_len:], sep)
        else:
            key = lambda path: path
            family = (candidate, sep)

        def candidate_for(number):
            if number == 0:
                return candidate
            return f"{parent_prefix}{stem}{sep}{number}{ext}"

        target, _ = reserve_numbered_destination(
            candidate_for,
            key,
            reserved,
            collision_policy="number" if rename else collision_policy,
            family=family,
            _dir_info=(parent_dir, parent_info) if parent_info is not None else None,
        )

        return target

    if preserve_alias:
        parent_dev = parent_info.st_dev
        parent_ino = parent_info.st_ino
        prefix_len = len(parent_prefix)
        key = lambda path: (parent_dev, parent_ino, path[prefix_len:])
    else:
        key = lambda path: path

    n = 1
    target = candidate
    while os.path.lexists(target) or key(target) in reserved:
        checkpoint()
        if rename and policy == 'overwrite' and target == source:
            break
        if policy == 'overwrite' and not rename:
            break
        if rename and policy == 'overwrite' and sequential is None and separator is None:
            raise ValueError('The planned filename is occupied: ' + target)
        if sequential is not None:
            sequential[0] += 1
            if sequential[0] >= 10**18:
                raise ValueError('Sequential numbering is exhausted.')
            target = f"{parent_prefix}{sequential[1]}{str(sequential[0]).zfill(sequential[2])}{ext}"
        else:
            target = f"{parent_prefix}{stem}{sep}{n}{ext}"
            n += 1
    target_key = key(target)
    if target_key in reserved:
        raise ValueError('Two images would use the same destination: ' + target)
    reserved.add(target_key)
    return target


def verify_entry(entry: DestinationEntry) -> None:
    if entry['status']=='error': raise ValueError(entry.get('error','Blocking error'))
    if identity(entry['source'])!=entry['identity']: raise ValueError('Source changed after preview: '+entry['source'])
    if target_snapshot(entry['target'])!=entry['destination']: raise ValueError('Destination changed after preview: '+entry['target'])


class PostPublicationDurabilityError(RuntimeError):
    """Raised when publication succeeded irreversibly, but post-publication fsync failed."""


@trace_span("output.publication", detail=False)
def publish_reviewed_derivative(
    entry: DestinationEntry,
    stage: str | os.PathLike[str],
    *,
    revalidate=lambda: None,
):
    """Publish an approved derivative through a verified directory fd."""
    from kim_process import (
        _open_directory_chain,
        publish_completed_file,
    )
    from kim_process import validate_workflow_component

    if (
        entry['status'] != 'change'
        or entry['publication'] != 'create'
        or entry['destination']['entry'] is not None
    ):
        raise ValueError('Expected an approved create-only derivative.')

    verify_entry(entry)

    target = Path(entry['target'])
    physical_parent = target.parent.resolve(strict=True)
    expected = tuple(entry['destination']['parent'])

    stage = Path(stage)

    if not stage.is_absolute():
        raise ValueError('Invalid output staging path.')

    if not stage.parent.name.startswith('.kimng-stage.'):
        raise ValueError('Output staging directory is not private.')

    parent_fd = _open_directory_chain(physical_parent)
    stage_fd = None

    try:
        info = os.fstat(parent_fd)

        if (info.st_dev, info.st_ino) != expected:
            raise ValueError('Destination directory changed since review.')

        stage_parent = stage.parent.parent.stat()

        if (stage_parent.st_dev, stage_parent.st_ino) != expected:
            raise ValueError('Output staging is not destination-local.')

        stage_fd = os.open(
            stage.parent.name,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            dir_fd=parent_fd,
        )

        stage_info = os.fstat(stage_fd)

        if (
            stage_info.st_uid != os.getuid()
            or stage_info.st_mode & 0o077
        ):
            raise ValueError('Output staging directory is not private.')

        pinned_stage = Path(
            f'/proc/self/fd/{stage_fd}'
        ) / stage.name

        # Revalidate the logical alias and source immediately
        # before the existing atomic no-replace publisher.
        verify_entry(entry)
        if 'preservation_class' in entry:
            expected_class = classify_preservation(
                blocked=False,
                warnings=entry.get('warnings') or (),
            )
            if entry['preservation_class'] != expected_class:
                raise ValueError(
                    'Reviewed preservation class does not match warnings: '
                    + entry['source']
                )

        validate_workflow_component(target.name)

        # Composition callers may have additional approved sources.
        # Validate them against the frozen review before publication.
        revalidate()

        publish_completed_file(
            pinned_stage,
            parent_fd,
            target.name,
        )
        try:
            os.fsync(parent_fd)
        except OSError as exc:
            raise PostPublicationDurabilityError(
                'Output was published, but post-publication directory sync failed: ' + str(exc)
            ) from exc

    finally:
        if stage_fd is not None:
            os.close(stage_fd)
        os.close(parent_fd)


def derivative_filename_seed(source, affix, position):
    """Common naming convention for affixed image derivatives."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,31}', affix):
        raise ValueError('Invalid derivative filename affix.')

    if position not in ('prefix', 'suffix'):
        raise ValueError('Invalid derivative affix position.')

    stem, extension = split_name(source)

    name = (
        affix + '_' + stem
        if position == 'prefix'
        else stem + '_' + affix
    )

    return name + extension


CollisionPolicy = Literal["number", "skip", "block"]


def allocate_derivative(
    source: str | os.PathLike[str],
    seed: str,
    destination: str | os.PathLike[str] | None,
    reserved: "DestinationReservations",
    *,
    collision_policy: CollisionPolicy = "number",
) -> tuple[str, bool]:
    """Allocate an unused name using the existing physical allocator."""
    if not isinstance(seed, str) or not seed or "/" in seed or seed in (".", ".."):
        if not seed or Path(seed).name != seed:
            raise ValueError('Invalid derivative filename seed.')

    base_dir = (
        destination
        if destination
        else (os.path.dirname(os.fspath(source)) or ".")
    )
    directory, parent, parent_info = _logical_absolute_with_parent(
        os.path.join(os.fspath(base_dir), seed)
    )

    if not os.access(parent, os.W_OK | os.X_OK):
        raise ValueError(
            'Output directory is unavailable or not writable: '
            + parent
        )

    target = allocate(
        source,
        directory,
        'create',
        reserved,
        preserve_alias=True,
        collision_policy=collision_policy,
        _normalized_parent=(parent, parent_info),
    )

    try:
        snapshot = target_snapshot(target)
        if snapshot['parent'] != [parent_info.st_dev, parent_info.st_ino]:
            raise ValueError('Destination directory changed during planning: ' + parent)
        if snapshot['entry'] is not None:
            raise ValueError('Output became occupied during planning: ' + target)
    except (OSError, ValueError):
        reserved.discard((parent_info.st_dev, parent_info.st_ino, os.path.basename(target)))
        raise

    return target, snapshot


class CollisionSkippedError(ValueError):
    """Raised during planning when collision policy skips an occupied target."""


class CollisionBlockedError(ValueError):
    """Raised during planning when collision policy blocks an occupied target."""


_MAX_WATERMARK_DIRECTORIES = 64
_MAX_WATERMARK_ENTRIES = 4_096
_MAX_WATERMARK_RETRIES = 2


class DestinationReservations(set):
    """Plan-scoped reservation set with reserved-run and live-probed watermark tracking.

    Behaves as a standard set of reserved physical destination keys
    while tracking:
    - Contiguous runs of already-reserved numbers per naming family.
    - Bounded, directory-stamp-qualified watermarks over live-probed
      contiguous filesystem collision runs, eliminating full directory
      enumeration while avoiding repeated O(N*K) probing on dense
      existing collisions.

    Watermarks are strictly advisory acceleration hints scoped to one
    plan and invalidated in O(1) whenever directory timestamps change
    or reservations are mutated. Live os.path.lexists() and
    authoritative target_snapshot() checks always govern reservation
    and publication safety.
    """

    def __init__(self, iterable=()):
        from collections import OrderedDict

        super().__init__(iterable)
        self._reserved_runs = {}
        self._fs_watermarks = OrderedDict()
        self._fs_watermark_count = 0

    def invalidate_directory(self, dir_key):
        """Invalidate cached watermarks for one directory in O(1)."""
        removed = self._fs_watermarks.pop(dir_key, None)
        if removed is not None:
            self._fs_watermark_count -= len(removed[1])

    def next_unoccupied(self, dir_key, family, number, dir_stamp):
        entry = self._fs_watermarks.get(dir_key)
        if entry is None:
            return number
        if entry[0] != dir_stamp:
            self.invalidate_directory(dir_key)
            return number
        self._fs_watermarks.move_to_end(dir_key)
        wm = entry[1].get(family)
        if wm is not None and number < wm:
            return wm
        return number

    def advance_fs_watermark(self, dir_key, family, number, dir_stamp):
        entry = self._fs_watermarks.get(dir_key)
        if entry is not None and entry[0] != dir_stamp:
            self.invalidate_directory(dir_key)
            entry = None
        if entry is None:
            entry = (dir_stamp, {})
            self._fs_watermarks[dir_key] = entry
        else:
            self._fs_watermarks.move_to_end(dir_key)
        families = entry[1]
        prev = families.get(family)
        if prev is None:
            families[family] = number
            self._fs_watermark_count += 1
        elif number > prev:
            families[family] = number
        while (
            len(self._fs_watermarks) > _MAX_WATERMARK_DIRECTORIES
            or self._fs_watermark_count > _MAX_WATERMARK_ENTRIES
        ):
            _, (_, evicted_families) = self._fs_watermarks.popitem(last=False)
            self._fs_watermark_count -= len(evicted_families)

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
        self._fs_watermarks.clear()
        self._fs_watermark_count = 0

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
    _dir_info=None,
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

    dir_key = None
    dir_stamp = None
    parent_dir = None

    if skip_runs and _dir_info is not None:
        parent_dir, parent_info = _dir_info
        dir_key = (parent_info.st_dev, parent_info.st_ino)
        dir_stamp = (parent_info.st_mtime_ns, parent_info.st_ctime_ns)

    watermark_restarts = 0
    used_watermark_skip = False
    probed_fs_collision = False
    number = start

    if skip_runs:
        skipped = reserved.next_unreserved(family, number)
        if dir_key is not None:
            fs_skipped = reserved.next_unoccupied(dir_key, family, skipped, dir_stamp)
            if fs_skipped > skipped:
                skipped = fs_skipped
                used_watermark_skip = True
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
            if (used_watermark_skip or probed_fs_collision) and parent_dir is not None and dir_key is not None:
                try:
                    live_dir = os.stat(parent_dir)
                except OSError:
                    live_dir = None
                if (
                    live_dir is None
                    or (live_dir.st_dev, live_dir.st_ino) != dir_key
                    or (live_dir.st_mtime_ns, live_dir.st_ctime_ns) != dir_stamp
                ):
                    reserved.invalidate_directory(dir_key)
                    used_watermark_skip = False
                    probed_fs_collision = False
                    if watermark_restarts < _MAX_WATERMARK_RETRIES:
                        watermark_restarts += 1
                        number = reserved.next_unreserved(family, start)
                        continue
                    parent_dir = None
                    number = reserved.next_unreserved(family, start)
                    continue

            reserved.add(key)
            if track_runs and (number > 0 or family in reserved._reserved_runs):
                reserved.mark_reserved(family, number)
            if (used_watermark_skip or probed_fs_collision) and parent_dir is not None and dir_key is not None:
                reserved.advance_fs_watermark(dir_key, family, number + 1, dir_stamp)
            return candidate, number
        else:
            probed_fs_collision = True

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
    from kim_settings_file import config_path, read_settings

    path = config_path()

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


def directory_identity(fd):
    """Return the (device, inode) pair for an open directory descriptor."""
    info = os.fstat(fd)
    return info.st_dev, info.st_ino


def directory_binding(directory, *, allow_aliases=False, error_type=ValueError):
    """Bind every path component without following symlinks, including ancestors.

    Only the final component may be absent (a new approved directory). Its
    existing parent is still bound and mkdir must subsequently create it anew.
    """
    from kim_process import validate_workflow_component

    directory = Path(directory)
    flags = os.O_RDONLY | os.O_DIRECTORY

    if not allow_aliases:
        flags |= os.O_NOFOLLOW

    fd = os.open(
        directory.anchor,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    )
    identities = [directory_identity(fd)]
    try:
        for index, part in enumerate(directory.parts[1:], 1):
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                try:
                    os.stat(part, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    raise error_type(
                        'Destination contains an unavailable directory alias'
                    )

                for remaining in directory.parts[index:]:
                    validate_workflow_component(remaining, error_type=error_type)
                    identities.append(None)
                break
            os.close(fd)
            fd = child
            identities.append(directory_identity(fd))
    finally:
        os.close(fd)
    return tuple(identities)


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
