"""Shared metadata preference transactions and source selection helpers."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import MutableMapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, is_dataclass
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
from threading import RLock
from typing import Any

from kim_translation import tr


def _metadata_settings():
    """Open the existing settings store only when requested."""
    try:
        from PySide6.QtCore import QSettings
    except ModuleNotFoundError as exc:
        if exc.name and exc.name.startswith("PySide6"):
            raise RuntimeError(
                "PySide6 QSettings is required for metadata preferences"
            ) from exc
        raise

    return QSettings("KIMng", "MetadataTools")


SOURCE_PRIORITY_DEFAULT = (
    "Embedded XMP",
    "XMP sidecar",
    "IPTC-IIM",
    "EXIF",
)
SOURCE_SETTING_KEY = "metadata/readingPriority"
SYNC_SETTING_KEY = "metadata/syncIptcXmpDefault"


class MetadataPreferenceConflict(ValueError):
    """A preference in the draft changed since it was read."""


_memory_preferences_lock = RLock()
_USE_DISPLAYED_OVERVIEW = object()


def _sync_preference_store(store):
    store.sync()
    if hasattr(store, "status"):
        from PySide6.QtCore import QSettings

        if store.status() != QSettings.NoError:
            raise OSError(tr("QSettings reported a metadata storage failure."))


@contextmanager
def metadata_preference_transaction(store):
    """Serialize checked operations on one file-backed MetadataTools store."""
    if not hasattr(store, "fileName"):
        # Retain support for the injected in-memory settings adapter.
        with _memory_preferences_lock:
            _sync_preference_store(store)
            yield None
        return

    from kim_settings_file import settings_lock

    path = Path(store.fileName()).resolve()
    try:
        lock = settings_lock(path)
    except (OSError, ValueError) as error:
        raise OSError(tr(
            "A metadata storage failure prevented locking {path}. {error}"
        ).format(path=path, error=error)) from error
    try:
        _sync_preference_store(store)
        yield path
    finally:
        lock.unlock()


def _publish_preferences(store, values, path):
    """Write and verify the delta while the caller holds the metadata lock."""
    if not values:
        return

    if path is None:
        _write_preferences(store, values)
        return

    from PySide6.QtCore import QSettings
    from kim_settings_file import settings_file_identity

    original = settings_file_identity(path)
    if not store.isWritable():
        raise OSError(tr("QSettings reported a metadata storage failure."))

    # A failed QSettings.sync can leave changes queued against its filename.
    # Give the writer a private filename so no later sync can replay them.
    with tempfile.TemporaryDirectory(prefix=".metadata-", dir=path.parent) as folder:
        staged = Path(folder) / path.name
        if original is not None:
            shutil.copyfile(path, staged)
        else:
            staged.touch(mode=0o600)

        writer = QSettings(str(staged), store.format())
        failure = None
        try:
            _sync_preference_store(writer)
            _write_preferences(writer, values)
        except OSError as error:
            failure = str(error)
        del writer
        if failure is not None:
            raise OSError(failure)

        if original is not None:
            os.chmod(staged, stat.S_IMODE(original[5]))
            modified = staged.stat()
            if modified.st_mtime_ns // 1_000_000 <= original[3] // 1_000_000:
                # Qt's file cache compares size and millisecond timestamps.
                os.utime(staged, ns=(modified.st_atime_ns, original[3] + 1_000_000))
        with staged.open("rb") as stream:
            os.fsync(stream.fileno())

        if (Path(store.fileName()).resolve() != path
                or settings_file_identity(path) != original):
            raise MetadataPreferenceConflict(tr(
                "The metadata preference file changed during publication. Reopen the preferences."
            ))
        os.replace(staged, path)

    _sync_preference_store(store)
    _verify_preferences(store, values)


def _write_preferences(store, values):
    for key, value in values.items():
        store.setValue(key, value)
    _sync_preference_store(store)
    _verify_preferences(store, values)


def _verify_preferences(store, values):
    if any(store.value(key, type=type(value)) != value for key, value in values.items()):
        raise OSError(tr("Saved metadata preferences could not be verified."))


def overview_source(entry, record):
    """Keep file provenance even for tags outside the editable source families."""
    known = source_name(entry, record)
    if known:
        return known
    return 'Embedded image' if os.path.abspath(entry.source) == os.path.abspath(record.path) else 'Associated sidecar'


@dataclass(frozen=True)
class OverviewField:
    selector: str
    label: str
    section: str = 'Additional fields'
    aliases: tuple[str, ...] = ()
    source: str = ''
    language: str = ''

    @property
    def selectors(self):
        return self.aliases or (self.selector,)

    @property
    def key(self):
        return self.selector.casefold(), self.source, self.language.casefold()

    def entries(self, record):
        from kim_metadata_reader import _select_fields
        selection = _select_fields(self.selectors)
        return [entry for entry in record.entries if selection.includes(entry) and
                (not self.source or overview_source(entry, record) == self.source) and
                (not self.language or (entry.language or '').casefold() == self.language.casefold())]


OVERVIEW_DEFAULTS = (
    OverviewField('Title', 'Title', 'Description', ('Title', 'ObjectName')),
    OverviewField('Description', 'Description', 'Description', ('Description', 'Caption-Abstract', 'ImageDescription')),
    OverviewField('Keywords', 'Keywords', 'Description', ('Subject', 'Keywords')),
    OverviewField('Creator', 'Creator', 'Creator & rights', ('Creator', 'By-line', 'Artist')),
    OverviewField('Copyright', 'Copyright notice', 'Creator & rights', ('Rights', 'CopyrightNotice', 'Copyright')),
    OverviewField('UsageTerms', 'Usage terms', 'Creator & rights', ('UsageTerms', 'RightsUsageTerms')),
    OverviewField('Make', 'Camera', 'Camera & capture', ('Make', 'Model')),
    OverviewField('LensModel', 'Lens', 'Camera & capture', ('LensModel', 'LensID')),
    OverviewField('DateTimeOriginal', 'Capture date', 'Camera & capture', ('DateTimeOriginal', 'CreateDate')),
    OverviewField('ImageSize', 'Image dimensions', 'Camera & capture', ('ImageSize', 'ImageWidth', 'ImageHeight')),
    OverviewField('ExposureTime', 'Exposure', 'Camera & capture'),
    OverviewField('FNumber', 'Aperture', 'Camera & capture', ('FNumber', 'Aperture')),
    OverviewField('ISO', 'ISO', 'Camera & capture', ('ISO', 'PhotographicSensitivity')),
    OverviewField('FocalLength', 'Focal length', 'Camera & capture'),
    OverviewField('GPSPosition', 'GPS position', 'Location', ('GPSPosition', 'GPSCoordinates', 'GPSLatitude', 'GPSLongitude', 'GPSLatitudeRef', 'GPSLongitudeRef')),
    OverviewField('GPSAltitude', 'GPS altitude', 'Location', ('GPSAltitude', 'GPSAltitudeRef')),
    OverviewField('Location', 'Location', 'Location', ('Location', 'City', 'State', 'Country', 'CountryName')),
)
PINNED_DEFAULTS = OVERVIEW_DEFAULTS[:6]

OVERVIEW_CATALOG = OVERVIEW_DEFAULTS + tuple(OverviewField(tag, label) for tag, label in (
    ('Rating', 'Rating'), ('Software', 'Software'), ('WhiteBalance', 'White balance'),
    ('Flash', 'Flash'), ('ExposureProgram', 'Exposure program'), ('ColorSpace', 'Color space'),
    ('Orientation', 'Orientation'), ('SerialNumber', 'Camera serial number'),
    ('ImageUniqueID', 'Image identifier'), ('PersonInImage', 'People in image')))


class OverviewPreferences:
    """One ordered field selection shared by metadata inspection applications."""
    KEY = 'metadata/overviewFieldsV1'

    def __init__(self, settings=None):
        self.settings = settings if settings is not None else _metadata_settings()
        self.reload()

    def reload(self):
        self.settings.sync()
        self.stored_fields = self.settings.value(self.KEY, '')
        self.fields = self._decode(self.stored_fields)
        return self

    @classmethod
    def _decode(cls, raw):
        try:
            decoded = json.loads(raw) if raw else None
            if decoded is None:
                return list(OVERVIEW_DEFAULTS)
            if not isinstance(decoded, list):
                raise ValueError('Invalid overview configuration.')
            fields = [
                OverviewField(**dict(value, aliases=tuple(value.get('aliases', ()))))
                for value in decoded
            ]
            cls.validate(fields)
            return fields
        except (AttributeError, ValueError, TypeError, KeyError):
            return list(PINNED_DEFAULTS)

    @classmethod
    def encode(cls, fields):
        cls.validate(fields)
        return json.dumps([asdict(field) for field in fields], ensure_ascii=False)

    @staticmethod
    def validate(fields):
        from kim_metadata_reader import _select_fields
        if any(not isinstance(field, OverviewField) or
               any(not isinstance(getattr(field, name), str) for name in ('selector', 'label', 'section', 'source', 'language'))
               for field in fields):
            raise ValueError('Invalid overview field.')
        if len(fields) > 64 or len({field.key for field in fields}) != len(fields):
            raise ValueError('Choose at most 64 distinct overview fields.')
        for field in fields:
            if not field.label or len(field.label) > 256 or field.source not in ('', *SOURCE_PRIORITY_DEFAULT, 'Embedded image', 'Associated sidecar'):
                raise ValueError('Invalid overview field.')
            _select_fields((field.selector,))
        selectors = tuple(dict.fromkeys(['FileType', 'ImageWidth', 'ImageHeight'] + [name for field in fields for name in field.selectors]))
        _select_fields(selectors)
        return selectors

    @property
    def display_fields(self):
        """Current display selection, independent of saved Overview pins."""
        selected = getattr(self, "_profile_display_fields", None)
        return self.fields if selected is None else selected

    @property
    def displaying_profile(self):
        return getattr(self, "_profile_display_fields", None) is not None

    def set_display_profile(self, profile):
        """Project a named metadata collection into the existing Overview."""
        if profile is None:
            self._profile_display_fields = None
            return

        from kim_metadata_profiles import (
            validate_metadata_profile, profile_field_label,
        )
        from kim_metadata_reader import _select_fields

        profile = validate_metadata_profile(profile)

        fields = [
            OverviewField(
                field["selector"],
                profile_field_label(field["selector"]),
                "Profile fields",
            )
            for field in profile["fields"]
        ]

        try:
            gps = next(
                field for field in OVERVIEW_DEFAULTS
                if field.label == "GPS position"
            )

            selectors = tuple(dict.fromkeys((
                *self.validate(fields),
                *gps.selectors,
            )))

            _select_fields(selectors)

        except ValueError as exc:
            raise ValueError(
                "This profile exceeds the current Overview field limit. "
                "Choose a smaller collection or use All tags."
            ) from exc

        self._profile_display_fields = fields

    @property
    def selectors(self):
        gps = next(field for field in OVERVIEW_DEFAULTS if field.label == 'GPS position')
        return tuple(dict.fromkeys((
            *self.validate(self.display_fields),
            *gps.selectors,
        )))

    def save(self, fields, *, expected=_USE_DISPLAYED_OVERVIEW):
        fields = list(fields)
        encoded = self.encode(fields)
        baseline = self.stored_fields if expected is _USE_DISPLAYED_OVERVIEW else expected
        with metadata_preference_transaction(self.settings) as path:
            values = self.checked_delta(self.settings, baseline, encoded)
            _publish_preferences(self.settings, values, path)
            self.stored_fields = encoded
            self.fields = fields

    @classmethod
    def checked_delta(cls, store, expected, encoded):
        current = store.value(cls.KEY, '')
        if current == encoded:
            return {}
        if current != expected:
            raise MetadataPreferenceConflict(tr(
                "Metadata overview fields changed. Reopen the preferences before saving."
            ))
        return {cls.KEY: encoded}

    def _update_fields(self, update):
        with metadata_preference_transaction(self.settings) as path:
            raw = self.settings.value(self.KEY, '')
            fields = self._decode(raw)
            updated = update(fields)
            if updated != fields:
                raw = self.encode(updated)
                _publish_preferences(self.settings, {self.KEY: raw}, path)
            self.stored_fields = raw
            self.fields = updated

    @staticmethod
    def _entry_field(entry, record):
        return OverviewField(entry.qualified_name, entry.name + (f' ({entry.language})' if entry.language else '') + f' · {entry.group}',
                             source=overview_source(entry, record), language=entry.language or '')

    def is_pinned(self, entry, record):
        key = self._entry_field(entry, record).key
        return any(field.key == key for field in self.fields)

    def toggle_entry(self, entry, record):
        field = self._entry_field(entry, record)

        def toggle(fields):
            remaining = [item for item in fields if item.key != field.key]
            return [*fields, field] if remaining == fields else remaining

        self._update_fields(toggle)
        return self.is_pinned(entry, record)

    def save_section_expanded(self, section, expanded):
        key = f"overview/expanded/{section}"
        with metadata_preference_transaction(self.settings) as path:
            if self.settings.value(key, True, type=bool) != expanded:
                _publish_preferences(self.settings, {key: expanded}, path)

    def remove_field(self, field):
        self._update_fields(
            lambda fields: [item for item in fields if item.key != field.key]
        )

    def select_record(self, record):
        from kim_metadata_reader import MetadataRecord, _select_fields
        selection = _select_fields(self.selectors)
        fields = [(field, _select_fields(field.selectors)) for field in self.display_fields]
        entries = [entry for entry in record.entries if selection.includes(entry) and (
            entry.name.casefold() == 'filetype' or any(chosen.includes(entry) and
            (not field.source or overview_source(entry, record) == field.source) and
            (not field.language or (entry.language or '').casefold() == field.language.casefold())
            for field, chosen in fields))]
        return MetadataRecord(record.path, entries,
                              record.sidecars, record.error, record.warnings)


def _valid_priority(value: Any) -> tuple[str, ...]:
    try:
        values = list(value)
    except TypeError:
        values = []
    ordered = [source for source in values if source in SOURCE_PRIORITY_DEFAULT]
    ordered = list(dict.fromkeys(ordered))
    ordered.extend(source for source in SOURCE_PRIORITY_DEFAULT if source not in ordered)
    return tuple(ordered)


class MetadataSourcePreferences:
    """Qt settings wrapper shared by the standalone Editor and Browser."""

    def __init__(self, settings=None):
        if settings is None:
            settings = _metadata_settings()
        self.settings = settings
        self.reload()

    def _read(self):
        store = self.settings
        return (
            _valid_priority(store.value(SOURCE_SETTING_KEY, SOURCE_PRIORITY_DEFAULT)),
            bool(store.value(SYNC_SETTING_KEY, False, type=bool)),
        )

    def reload(self):
        self.settings.sync()
        self.priority, self.sync_default = self._read()
        return self

    def save(self, priority=None, sync_default=None, *, expected=None, overview=None):
        """Commit edited source fields and an optional checked Overview replacement.

        Expected is the source snapshot displayed when the draft opened.
        Overview is the pair of originally stored and newly encoded field lists.
        """
        baseline = self.snapshot() if expected is None else expected
        proposed = (
            baseline[0] if priority is None else _valid_priority(priority),
            baseline[1] if sync_default is None else bool(sync_default),
        )
        with metadata_preference_transaction(self.settings) as path:
            current = self._read()
            values = {}
            for key, before, after, saved in zip(
                (SOURCE_SETTING_KEY, SYNC_SETTING_KEY), baseline, proposed, current
            ):
                if before == after or after == saved:
                    continue
                if before != saved:
                    raise MetadataPreferenceConflict(tr(
                        "Metadata reading preferences changed. "
                        "Reopen the preferences before saving."
                    ))
                values[key] = list(after) if key == SOURCE_SETTING_KEY else after

            if overview is not None:
                values.update(OverviewPreferences.checked_delta(self.settings, *overview))

            _publish_preferences(self.settings, values, path)
            self.priority, self.sync_default = self._read()
        return self

    def snapshot(self) -> tuple[tuple[str, ...], bool]:
        return self.priority, self.sync_default


@dataclass(frozen=True)
class TargetIdentity:
    """Stable, explicit identity for a planned source representation."""

    source: str
    source_path: str
    qualified_tag: str
    language: str | None = None
    entry_keys: tuple[str, ...] = ()
    is_new: bool = False

    @property
    def key(self) -> str:
        parts = (self.source, self.source_path, self.qualified_tag,
                 self.language or "", "\x1e".join(self.entry_keys), str(self.is_new))
        return "\x1f".join(parts)

    @property
    def display(self) -> str:
        language = f" · {self.language}" if self.language else ""
        return f"{self.source}{language}"


@dataclass(frozen=True)
class MetadataRepresentation:
    source: str
    source_path: str
    qualified_tag: str
    language: str | None
    entries: tuple[Any, ...]
    value: Any
    ambiguous: bool = False
    canonical_target: str = ""
    editable: bool = True

    @property
    def target(self) -> TargetIdentity:
        keys = tuple(_entry_key(entry) for entry in self.entries)
        return TargetIdentity(self.source, self.source_path, self.canonical_target or self.qualified_tag,
                              self.language, keys)

    @property
    def is_empty(self) -> bool:
        return self.value in (None, "", [], {})


def _entry_key(entry) -> str:
    return "\x1f".join((entry.qualified_name, str(entry.tag_id or ""),
                        entry.language or "", str(entry.source)))


def source_name(entry, record) -> str | None:
    """Return only a known, qualified metadata source category."""
    try:
        # Extraction already canonicalizes paths and rejects final symlinks.
        # Source classification must not repeat filesystem resolution per value.
        sidecar = entry.source != record.path and os.path.abspath(entry.source) != os.path.abspath(record.path)
    except (OSError, ValueError):
        return None
    groups = tuple(str(group).casefold() for group in (entry.groups or ()))
    if sidecar:
        return "XMP sidecar" if any(group.startswith("xmp") for group in groups) else None
    if any(group.startswith("xmp") for group in groups):
        return "Embedded XMP"
    if any(group.startswith("iptc") for group in groups):
        return "IPTC-IIM"
    if any(group.startswith("exif") for group in groups):
        return "EXIF"
    return None


def _source_mapping(spec, entry, source):
    groups = tuple(str(group).casefold() for group in (entry.groups or ()))
    name = entry.name.casefold()
    aliases = {str(value).casefold() for value in spec.aliases}
    if name not in aliases:
        return None
    exact_exif = getattr(spec, "exact_exif", None)
    if exact_exif:
        return (
            exact_exif
            if source == "EXIF" and "ifd0" in groups
            else None
        )
    if source in ("Embedded XMP", "XMP sidecar") and any(g.startswith("xmp") for g in groups):
        return spec.xmp
    if source == "IPTC-IIM" and spec.iim and any(g.startswith("iptc") for g in groups):
        return spec.iim
    exif_target = getattr(spec, "exif", None)
    if source == "EXIF" and exif_target and any(g.startswith("exif") for g in groups):
        return exif_target
    return None


def _typed_value(entries, multiple):
    if multiple:
        result = []
        for entry in entries:
            value = entry.value
            result.extend(value if isinstance(value, list) else [value])
        return result
    values = [entry.value for entry in entries]
    if len(values) > 1 and len({repr(value) for value in values}) > 1:
        return values
    return values[0] if values else ""


def metadata_representations(record, spec) -> list[MetadataRepresentation]:
    """Group actual entries by source, qualified field and language."""
    return _representations_from_entries(record, spec, record.entries)


def index_metadata_representations(record, specs) -> dict[str, list[MetadataRepresentation]]:
    """Select all requested fields in one pass, preserving entry order."""
    specs = tuple(specs)
    fields_by_name = {}
    candidates = {spec.key: [] for spec in specs}
    for spec in specs:
        for name in {alias.casefold() for alias in spec.aliases}:
            fields_by_name.setdefault(name, []).append(spec.key)
    for entry in record.entries:
        for key in fields_by_name.get(entry.name.casefold(), ()):
            candidates[key].append(entry)
    return {spec.key: _representations_from_entries(record, spec, candidates[spec.key])
            for spec in specs}


def _representations_from_entries(record, spec, entries):
    buckets = {}
    editability = {}
    aliases = {name.casefold() for name in spec.aliases}
    for entry in entries:
        if entry.name.casefold() not in aliases:
            continue
        source = source_name(entry, record)
        if not source:
            continue
        mapping = _source_mapping(spec, entry, source)
        if getattr(spec, "exact_exif", None) and not mapping:
            continue
        editable = bool(mapping)
        if not mapping and source == "EXIF":
            # Keep a qualified, inspectable provenance representation without
            # inventing a writable EXIF mapping for a registry field.
            mapping = entry.qualified_name
            editable = False
        if not mapping:
            continue
        language = entry.language if spec.language_alt else None

        # ExifTool reports the default language without a suffix.
        # Normalize only known XMP language-alternative fields.
        if (
            spec.language_alt
            and source in ("Embedded XMP", "XMP sidecar")
            and mapping == spec.xmp
            and language is None
            and entry.name.casefold() == spec.xmp.rsplit(":", 1)[-1].casefold()
        ):
            language = "x-default"
        # A list property is one representation. Repeated IPTC list entries
        # share a qualified property and retain their input order/multiplicity.
        key = (source, str(Path(entry.source).resolve(strict=False)),
               mapping, language, entry.qualified_name, str(entry.tag_id or ""))
        buckets.setdefault(key, []).append(entry)
        editability[key] = editable
    representations = []
    for key, entries in buckets.items():
        source, source_path, mapping, language, qualified, _tag_id = key
        value = _typed_value(entries, spec.multiple)
        ambiguous = isinstance(value, list) and not spec.multiple
        representations.append(MetadataRepresentation(
            source, source_path, qualified, language, tuple(entries), value, ambiguous, mapping,
            editability[key]))
    return representations


def _normalized_language(value: str | None) -> str:
    return (value or "").replace("_", "-").casefold()


def ordered_representations(representations, priority=SOURCE_PRIORITY_DEFAULT,
                            locale=""):
    ranks = {source: index for index, source in enumerate(_valid_priority(priority))}
    locale_key = _normalized_language(locale)

    def language_rank(representation):
        language = _normalized_language(representation.language)
        if locale_key and language == locale_key:
            return 0
        if language == "x-default":
            return 1 if locale_key else 0
        if not language:
            return 2 if locale_key else 1
        return 2

    return sorted(representations, key=lambda item: (
        ranks.get(item.source, len(ranks)), language_rank(item),
        item.source_path.casefold(), item.qualified_tag.casefold(),
        (item.language or "").casefold()))


def preferred_entry(entries, record, priority=SOURCE_PRIORITY_DEFAULT,
                    language_alt=False, locale=""):
    """Choose one existing metadata entry without merging source values."""
    candidates = []
    for order, entry in enumerate(entries):
        source = source_name(entry, record)
        if source not in priority:
            continue
        candidates.append((source, entry, order))
    if not candidates:
        return None
    ranks = {source: index for index, source in enumerate(_valid_priority(priority))}
    locale_key = _normalized_language(locale)

    def language_rank(entry):
        if not language_alt:
            return 0
        language = _normalized_language(entry.language)
        if locale_key and language == locale_key:
            return 0
        if language == "x-default":
            return 1 if locale_key else 0
        if not language:
            return 2 if locale_key else 1
        return 2

    candidates.sort(key=lambda row: (ranks.get(row[0], len(ranks)),
                                     language_rank(row[1]), row[2]))
    best_source, best, _order = candidates[0]
    same_target = [entry for source, entry, _ in candidates
                   if source == best_source and language_rank(entry) == language_rank(best)]
    if len(same_target) > 1 and not isinstance(best.value, list) and len({repr(entry.value) for entry in same_target}) > 1:
        return None
    return best


def preferred_representation(record, spec, priority=SOURCE_PRIORITY_DEFAULT, locale="", *,
                             representations=None):
    """Rank stored representations using current source and language preferences."""
    if representations is None:
        representations = metadata_representations(record, spec)
    ordered = ordered_representations(representations, priority, locale)
    if not ordered:
        return None, representations
    first = ordered[0]
    if first.ambiguous:
        return None, representations
    equal_rank = [item for item in ordered
                  if item.source == first.source and item.language == first.language]
    # A scalar field with multiple different qualified values in the same
    # source/language is ambiguous. Never pick an arbitrary alias as a winner.
    if not spec.multiple and len(equal_rank) > 1:
        values = {repr(item.value) for item in equal_rank}
        if len(values) > 1:
            return None, representations
    return first, representations


def kimng_simple_field_label(label):
    """Friendly display name without storage hierarchy."""
    name = str(label).split(" · ", 1)[0].strip()
    aliases = {
        "ExposureTime": "Shutter Speed",
        "ShutterSpeedValue": "Shutter Speed",
        "FNumber": "Aperture",
        "ApertureValue": "Aperture",
        "PhotographicSensitivity": "ISO",
        "ISOSpeedRatings": "ISO",
        "FocalLength": "Focal Length",
        "DateTimeOriginal": "Capture Date",
        "CreateDate": "Creation Date",
        "ImageWidth": "Image Width",
        "ImageHeight": "Image Height",
        "ExposureBiasValue": "Exposure Compensation",
        "ExposureCompensation": "Exposure Compensation",
        "ExposureProgram": "Exposure Program",
        "ExposureMode": "Exposure Mode",
        "WhiteBalance": "White Balance",
    }
    return aliases.get(name, name)


def metadata_alternatives(entry, record):
    names = next((field.selectors for field in OVERVIEW_DEFAULTS
                  if entry.name.casefold() in {name.casefold() for name in field.selectors}), (entry.name,))
    names = {name.casefold() for name in names}
    return [entry] + [other for other in record.entries if other is not entry and other.name.casefold() in names]


def _file_stamp(path):
    try:
        info = os.lstat(path)
        return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
                info.st_size, info.st_atime_ns, info.st_mtime_ns, info.st_ctime_ns)
    except OSError:
        return None


def _record_stamp(path, sidecars):
    image = _file_stamp(path)
    if image is None:
        return None
    try:
        folder = os.stat(Path(path).parent)
    except OSError:
        return None
    return (image, (folder.st_dev, folder.st_ino, folder.st_mtime_ns, folder.st_ctime_ns),
            tuple((str(sidecar), _file_stamp(sidecar)) for sidecar in sidecars))


def _record_bytes(record):
    """Measure owned Python data outside the GUI thread, without serializing it."""
    pending = [record]
    seen = set()
    total = 0
    while pending:
        value = pending.pop()
        if id(value) in seen:
            continue
        seen.add(id(value))
        total += sys.getsizeof(value)
        if isinstance(value, dict):
            pending.extend(value.keys())
            pending.extend(value.values())
        elif isinstance(value, (list, tuple)):
            pending.extend(value)
        elif is_dataclass(value) and not isinstance(value, type):
            pending.append(vars(value))
    return total


class InspectionCache(MutableMapping):
    """LRU with byte and entry limits; every lookup validates its source stamp."""
    def __init__(self, entries, budget, preview=False):
        self.limit = entries
        self.budget = budget
        self.preview = preview
        self.bytes = 0
        self._items = OrderedDict()

    def __len__(self):
        return len(self._items)

    def __iter__(self):
        return iter(tuple(self._items))

    def __delitem__(self, key):
        self.bytes -= self._items.pop(key)[2]

    def clear(self):
        self._items.clear()
        self.bytes = 0

    def __getitem__(self, key):
        stamp, value, _weight = self._items[key]
        current = (_file_stamp(key) if self.preview else _record_stamp(key, value.sidecars))
        if (stamp is None and not getattr(value, 'error', False)) or current != stamp:
            del self[key]
            raise KeyError(key)
        self._items.move_to_end(key)
        return value

    def __setitem__(self, key, value):
        stamp = _file_stamp(key) if self.preview else _record_stamp(key, value.sidecars)
        weight = value[0].sizeInBytes() if self.preview else _record_bytes(value)
        self.store(key, value, stamp, weight)

    def store(self, key, value, stamp, weight):
        if key in self._items:
            del self[key]
        if (stamp is None and not getattr(value, 'error', False)) or weight > self.budget:
            return
        self._items[key] = (stamp, value, weight)
        self.bytes += weight
        while len(self._items) > self.limit or self.bytes > self.budget:
            del self[next(iter(self._items))]
