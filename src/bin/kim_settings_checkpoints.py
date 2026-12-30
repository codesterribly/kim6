"""Configuration checkpoint storage, validation and coordinated capture."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile

from PySide6.QtCore import QSettings

from kim_translation import N_, tr
from kim_settings_file import (
    default_settings,
    PROCESSING_DEFAULTS,
    WORKFLOW_PLANNING_DEFAULTS,
    SETTINGS_SCHEMA_VERSION,
    settings_schema,
    settings_from_entries,
    settings_lock,
    settings_snapshot,
    prepare_settings_file,
    publish_settings_file,
    validated_setting,
)
from kim_destination import (
    DESTINATION_MODE_KEY,
    DESTINATION_FOLDER_KEY,
)
from kim_metadata_profiles import METADATA_PROFILE_KEY
from kim_metadata_sources import (
    metadata_preference_transaction,
    OverviewField,
    OverviewPreferences,
    OVERVIEW_DEFAULTS,
    SOURCE_PRIORITY_DEFAULT,
    SOURCE_SETTING_KEY,
    SYNC_SETTING_KEY,
)

DEFAULTS = default_settings()


def metadata_store_snapshot(preferences):
    """Snapshot only the two metadata preferences owned by Settings."""
    store = preferences.settings

    store.sync()

    if store.status() != QSettings.NoError:
        raise OSError(
            tr("The metadata preference store could not be synchronized.")
        )

    preferences.reload()

    raw = tuple(
        (
            key,
            store.contains(key),
            store.value(key),
        )
        for key in (SOURCE_SETTING_KEY, SYNC_SETTING_KEY)
    )

    return preferences.snapshot(), raw


def encode_overview_fields(fields):
    """Serialize the existing validated metadata field model."""

    fields = list(fields)
    OverviewPreferences.validate(fields)

    return json.loads(
        json.dumps(
            [asdict(field) for field in fields],
            ensure_ascii=False,
            allow_nan=False,
        )
    )


def decode_overview_fields(encoded):
    """Validate checkpoint data using the shared overview model."""

    if not isinstance(encoded, list) or len(encoded) > 64:
        raise ValueError(
            tr("Invalid metadata overview field inventory.")
        )

    fields = []

    allowed = {
        "selector",
        "label",
        "section",
        "aliases",
        "source",
        "language",
    }

    for entry in encoded:
        if not isinstance(entry, dict):
            raise ValueError(
                tr("Invalid metadata overview field.")
            )

        if not {"selector", "label"} <= set(entry) <= allowed:
            raise ValueError(
                tr("Unexpected metadata overview field properties.")
            )

        aliases = entry.get("aliases", [])

        if (
            not isinstance(aliases, list)
            or len(aliases) > 128
            or any(
                not isinstance(alias, str)
                or len(alias) > 1024
                for alias in aliases
            )
        ):
            raise ValueError(
                tr("Invalid metadata overview aliases.")
            )

        for key, value in entry.items():
            if key != "aliases" and (
                not isinstance(value, str)
                or len(value) > 1024
                or "\0" in value
                or "\r" in value
                or "\n" in value
            ):
                raise ValueError(
                    tr("Invalid metadata overview field value.")
                )

        fields.append(
            OverviewField(
                **dict(entry, aliases=tuple(aliases))
            )
        )

    OverviewPreferences.validate(fields)

    return fields


def overview_store_snapshot(preferences):
    """Capture the shared overview preference without writing it."""

    store = preferences.settings
    store.sync()

    if store.status() != QSettings.NoError:
        raise OSError(
            tr("The metadata overview store could not be synchronized.")
        )

    key = OverviewPreferences.KEY
    exists = store.contains(key)
    raw = store.value(key, "")

    if exists and raw:
        if not isinstance(raw, str):
            raise ValueError(
                tr("Stored metadata overview preferences are invalid.")
            )

        if len(raw.encode("utf-8")) > CHECKPOINT_LIMIT:
            raise ValueError(
                tr("Stored metadata overview preferences are too large.")
            )

        fields = decode_overview_fields(json.loads(raw))

    else:
        fields = list(OVERVIEW_DEFAULTS)

    return (
        encode_overview_fields(fields),
        exists,
        raw,
    )


def checkpoint_general_categories():
    """Recognized general preference groups for selective backup."""

    return {
        "General": (
            "KIM_POLICY",
            "KIM_POLICY_LOCKED",
            DESTINATION_MODE_KEY,
            DESTINATION_FOLDER_KEY,
            "KIM_DESTINATION_SUBFOLDER_MODE",
            "KIM_DESTINATION_SUBFOLDER_NAME",
        ),
        "After Report": tuple(
            key for key in DEFAULTS
            if key.startswith((
                "KIM_AFTER_REPORT_",
                "KIM_COMPLETION_",
            ))
        ),
        "Image processing": tuple(
            key for key in DEFAULTS
            if key.startswith("KIM_WEB_QUALITY_")
            or key in PROCESSING_DEFAULTS
        ),
        "Output filenames": tuple(
            key for key in DEFAULTS
            if key.startswith("KIM_AFFIX_")
            or key in (
                "KIM_NAME_AFFIX_POSITION",
                "KIM_FILENAME_COLLISION_POLICY",
            )
        ),
        "Diagnostics": ("KIM_EXECUTION_TRACE",),
        "Metadata profiles": (METADATA_PROFILE_KEY,),
        "Location and maps": tuple(
            key for key in DEFAULTS
            if key.startswith("KIM_LOCATION_")
        ),
    }


CHECKPOINT_CATEGORY_LABELS = {
    "General": N_("General"),
    "After Report": N_("After Report"),
    "Image processing": N_("Image processing"),
    "Output filenames": N_("Output filenames"),
    "Diagnostics": N_("Diagnostics"),
    "Metadata profiles": N_("Metadata profiles"),
    "Location and maps": N_("Location and maps"),
    "Metadata reading preferences": N_("Metadata reading preferences"),
    "Metadata overview fields": N_("Metadata overview fields"),
}


CHECKPOINT_SCHEMA = 2
CHECKPOINT_LIMIT = 2 * 1024 * 1024
CHECKPOINT_RETIRED_GENERAL_KEYS = frozenset({
    "KIM_CHECKPOINT_RETENTION",
})

CHECKPOINT_NAME = re.compile(
    r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{24}\.json\Z"
)


class ConfigurationCheckpoints:
    """Versioned local recovery snapshots.

    Configuration snapshots are data only. They are never evaluated
    as Python, shell commands or executable configuration.
    """

    def __init__(self, configuration):
        self.configuration = Path(configuration)
        self.root = self.configuration.parent / "checkpoints"

    def ensure_directory(self):
        parent = self.root.parent

        parent.mkdir(
            mode=0o700,
            parents=True,
            exist_ok=True,
        )

        for candidate in (parent, self.root):
            if candidate == self.root:
                candidate.mkdir(
                    mode=0o700,
                    exist_ok=True,
                )

            info = candidate.lstat()

            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(
                    tr("Checkpoint path is not an ordinary directory: {candidate}").format(
                        candidate=candidate
                    )
                )

            if info.st_uid != os.getuid():
                raise ValueError(
                    tr("Checkpoint directory is not owned by the current user: {candidate}").format(
                        candidate=candidate
                    )
                )

            # Previous KIMng versions could create their application
            # directory with group-write permissions. Tighten only
            # these application-owned directories using a protected
            # directory descriptor.
            prohibited = 0o077 if candidate == self.root else 0o022

            if info.st_mode & prohibited:
                fd = os.open(
                    candidate,
                    os.O_RDONLY
                    | os.O_DIRECTORY
                    | os.O_NOFOLLOW
                    | os.O_CLOEXEC,
                )

                try:
                    opened = os.fstat(fd)

                    if (
                        not stat.S_ISDIR(opened.st_mode)
                        or opened.st_uid != os.getuid()
                        or (opened.st_dev, opened.st_ino)
                        != (info.st_dev, info.st_ino)
                    ):
                        raise ValueError(
                            tr("Checkpoint directory changed during inspection: {candidate}").format(
                                candidate=candidate
                            )
                        )

                    os.fchmod(
                        fd,
                        stat.S_IMODE(opened.st_mode) & ~prohibited,
                    )

                    updated = os.fstat(fd)

                    if updated.st_mode & prohibited:
                        raise ValueError(
                            tr("Cannot secure checkpoint directory: {candidate}").format(
                                candidate=candidate
                            )
                        )

                    current = candidate.lstat()

                    if (
                        not stat.S_ISDIR(current.st_mode)
                        or current.st_uid != os.getuid()
                        or (current.st_dev, current.st_ino)
                        != (updated.st_dev, updated.st_ino)
                    ):
                        raise ValueError(
                            tr("Checkpoint directory changed during permission correction: {candidate}").format(
                                candidate=candidate
                            )
                        )

                finally:
                    os.close(fd)

        info = self.root.lstat()

        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise ValueError(
                tr("Checkpoint directory must be private to its owner: {root}").format(
                    root=self.root
                )
            )

    @staticmethod
    def canonical_payload(payload):
        return json.dumps(
            payload,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")

    @classmethod
    def checksum(cls, payload):
        return hashlib.sha256(
            cls.canonical_payload(payload)
        ).hexdigest()

    @staticmethod
    def validate_description(description):
        if (
            not isinstance(description, str)
            or len(description) > 200
            or any(
                ord(character) < 32
                for character in description
            )
        ):
            raise ValueError(
                tr("Invalid configuration checkpoint description.")
            )

        return description

    @classmethod
    def validate(cls, document):
        if (
            not isinstance(document, dict)
            or set(document) != {"payload", "sha256"}
        ):
            raise ValueError(
                tr("Invalid configuration checkpoint structure.")
            )

        payload = document["payload"]

        if not isinstance(payload, dict):
            raise ValueError(
                tr("Invalid checkpoint payload.")
            )

        checksum = document["sha256"]

        if (
            not isinstance(checksum, str)
            or not re.fullmatch(r"[0-9a-f]{64}", checksum)
            or not secrets.compare_digest(
                cls.checksum(payload),
                checksum,
            )
        ):
            raise ValueError(
                tr("Configuration checkpoint checksum mismatch.")
            )

        expected_fields = {
            "schema",
            "project",
            "created_utc",
            "kind",
            "description",
            "configuration_schema",
            "configuration_existed",
            "general",
            "metadata",
        }

        allowed_fields = set(expected_fields)

        if payload.get("schema") == 2:
            allowed_fields.add("overview")

        if not expected_fields <= set(payload) <= allowed_fields:
            raise ValueError(
                tr("Unexpected configuration checkpoint fields.")
            )

        if (
            type(payload["schema"]) is not int
            or payload["schema"] not in (1, CHECKPOINT_SCHEMA)
            or payload["project"] != "KIMng"
        ):
            raise ValueError(
                tr("Unsupported configuration checkpoint schema.")
            )

        if payload["kind"] not in (
            "manual",
            "automatic",
            "pre-restoration",
            "pre-migration",
        ):
            raise ValueError(
                tr("Invalid configuration checkpoint type.")
            )

        cls.validate_description(payload["description"])

        if not isinstance(payload["created_utc"], str):
            raise ValueError(
                tr("Invalid configuration checkpoint timestamp.")
            )

        try:
            timestamp = datetime.fromisoformat(
                payload["created_utc"]
            )
        except ValueError as error:
            raise ValueError(
                tr("Invalid configuration checkpoint timestamp.")
            ) from error

        if (
            timestamp.tzinfo is None
            or timestamp.utcoffset() != timezone.utc.utcoffset(None)
        ):
            raise ValueError(
                tr("Checkpoint timestamp must use UTC.")
            )

        if payload["configuration_schema"] not in (
            "unversioned",
            SETTINGS_SCHEMA_VERSION,
        ):
            raise ValueError(
                tr("Unsupported saved configuration schema.")
            )

        if type(payload["configuration_existed"]) is not bool:
            raise ValueError(
                tr("Invalid configuration existence marker.")
            )

        general = payload["general"]

        if not isinstance(general, dict):
            raise ValueError(
                tr("Invalid general preference inventory.")
            )

        recognized = set(DEFAULTS)
        accepted = recognized | CHECKPOINT_RETIRED_GENERAL_KEYS
        required = recognized - {
            *WORKFLOW_PLANNING_DEFAULTS,
            *PROCESSING_DEFAULTS,
            DESTINATION_MODE_KEY,
            DESTINATION_FOLDER_KEY,
            "KIM_POLICY_LOCKED",
            "KIM_EXECUTION_TRACE",
            "KIM_AFTER_REPORT_MODE",
            "KIM_AFTER_REPORT_DESTINATIONS",
            "KIM_AFTER_REPORT_DETAILS",
        }

        if payload["schema"] == 1:
            compatible = required <= set(general) <= accepted
        else:
            compatible = set(general) <= accepted

        if not compatible:
            raise ValueError(
                tr(
                    "Checkpoint preference inventory is incompatible "
                    "with this KIMng version."
                )
            )

        for key, value in general.items():
            if key in CHECKPOINT_RETIRED_GENERAL_KEYS:
                continue
            if validated_setting(key, value) is None:
                raise ValueError(
                    tr("Invalid checkpoint preference: {key}").format(key=key)
                )

        metadata = payload["metadata"]

        if (
            not isinstance(metadata, dict)
            or (
                set(metadata) != {"priority", "sync_default"}
                and not (
                    payload["schema"] == 2
                    and not metadata
                )
            )
        ):
            raise ValueError(
                tr("Invalid metadata preference inventory.")
            )

        if metadata:
            priority = metadata["priority"]

            if (
                not isinstance(priority, list)
                or not all(
                    isinstance(value, str)
                    for value in priority
                )
                or len(priority) != len(SOURCE_PRIORITY_DEFAULT)
                or set(priority) != set(SOURCE_PRIORITY_DEFAULT)
                or type(metadata["sync_default"]) is not bool
            ):
                raise ValueError(
                    tr("Invalid metadata reading preferences.")
                )

        if "overview" in payload:
            decode_overview_fields(payload["overview"])

        if not general and not metadata and "overview" not in payload:
            raise ValueError(
                tr("The checkpoint contains no preferences.")
            )

        return payload

    def capture(
        self,
        general_snapshot,
        metadata_snapshot,
        description,
        kind="manual",
        *,
        overview_snapshot=None,
        selected_categories=None,
    ):
        """Capture verified persisted preferences."""

        identity, entries = general_snapshot
        priority, synchronization = metadata_snapshot[0]

        payload = {
            "schema": CHECKPOINT_SCHEMA,
            "project": "KIMng",
            "created_utc": datetime.now(
                timezone.utc
            ).isoformat(),
            "kind": kind,
            "description": self.validate_description(
                description
            ),
            "configuration_schema": settings_schema(entries),
            "configuration_existed": identity is not None,
            "general": settings_from_entries(entries),
            "metadata": {
                "priority": list(priority),
                "sync_default": synchronization,
            },
        }

        if overview_snapshot is not None:
            payload["overview"] = overview_snapshot[0]

        if selected_categories is not None:
            categories = checkpoint_general_categories()

            recognized_categories = (
                set(categories)
                | {"Metadata reading preferences", "Metadata overview fields"}
            )

            selected = set(selected_categories)

            if not selected or not selected <= recognized_categories:
                raise ValueError(
                    tr("Invalid checkpoint category selection.")
                )

            included_keys = {
                key
                for category in selected
                for key in categories.get(category, ())
            }

            payload["general"] = {
                key: value
                for key, value in payload["general"].items()
                if key in included_keys
            }

            if "Metadata reading preferences" not in selected:
                payload["metadata"] = {}

            if "Metadata overview fields" not in selected:
                payload.pop("overview", None)

        document = {
            "payload": payload,
            "sha256": self.checksum(payload),
        }

        self.validate(document)

        return document

    def capture_saved(
        self, preferences, description, *,
        selected_categories=None,
    ):
        """Capture and publish persisted preferences under existing locks."""
        lock = settings_lock(self.configuration)

        try:
            general = settings_snapshot(self.configuration)

            with metadata_preference_transaction(preferences.settings):
                metadata = metadata_store_snapshot(preferences)
                overview = overview_store_snapshot(preferences)

                document = self.capture(
                    general,
                    metadata,
                    description,
                    kind="manual",
                    overview_snapshot=overview,
                    selected_categories=selected_categories,
                )

                if settings_snapshot(self.configuration) != general:
                    raise ValueError(
                        tr(
                            "General preferences changed during "
                            "checkpoint creation."
                        )
                    )

                return self.write(document)

        finally:
            lock.unlock()

    def write(self, document):
        """Publish a private checkpoint without replacing an existing one."""

        payload = self.validate(document)
        self.ensure_directory()

        encoded = (
            json.dumps(
                document,
                indent=2,
                sort_keys=True,
                ensure_ascii=False,
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")

        if len(encoded) > CHECKPOINT_LIMIT:
            raise ValueError(
                tr("Configuration checkpoint exceeds its size limit.")
            )

        timestamp = datetime.fromisoformat(
            payload["created_utc"]
        ).strftime("%Y%m%dT%H%M%SZ")

        filename = (
            timestamp
            + "-"
            + secrets.token_hex(12)
            + ".json"
        )

        destination = self.root / filename

        fd, temporary = tempfile.mkstemp(
            prefix=".checkpoint-",
            dir=self.root,
        )

        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())

            # Link-based publication refuses existing targets.
            os.link(temporary, destination)

            directory_fd = os.open(
                self.root,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            )

            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)

        finally:
            Path(temporary).unlink(missing_ok=True)

        return destination

    @classmethod
    def read(cls, path, private=True):
        """Bounded literal read, refusing links and nonregular files."""

        path = Path(path)

        fd = os.open(
            path,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
        )

        try:
            before = os.fstat(fd)

            if (
                not stat.S_ISREG(before.st_mode)
                or before.st_size > CHECKPOINT_LIMIT
            ):
                raise ValueError(
                    tr("Invalid checkpoint file type or size.")
                )

            if private and (
                before.st_uid != os.getuid()
                or before.st_nlink != 1
                or before.st_mode & 0o077
            ):
                raise ValueError(
                    tr("Unsafe local checkpoint ownership or permissions.")
                )

            remaining = CHECKPOINT_LIMIT + 1
            chunks = []

            while remaining:
                chunk = os.read(
                    fd,
                    min(65536, remaining),
                )

                if not chunk:
                    break

                chunks.append(chunk)
                remaining -= len(chunk)

            encoded = b"".join(chunks)

            if len(encoded) > CHECKPOINT_LIMIT:
                raise ValueError(
                    tr("Checkpoint exceeds its size limit.")
                )

            after = os.fstat(fd)

            if (
                before.st_size,
                before.st_mtime_ns,
                before.st_ctime_ns,
            ) != (
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            ):
                raise ValueError(
                    tr("Checkpoint changed while being read.")
                )

        finally:
            os.close(fd)

        def reject_duplicate_keys(pairs):
            result = {}

            for key, value in pairs:
                if key in result:
                    raise ValueError(
                        tr("Duplicate checkpoint field.")
                    )

                result[key] = value

            return result

        document = json.loads(
            encoded.decode("utf-8"),
            object_pairs_hook=reject_duplicate_keys,
        )

        cls.validate(document)

        return document

    def inventory(self):
        """Return valid checkpoints and explicit unreadable entries."""

        if not self.root.exists():
            return [], []

        self.ensure_directory()

        valid = []
        invalid = []

        for path in sorted(self.root.iterdir()):
            if not CHECKPOINT_NAME.fullmatch(path.name):
                continue

            try:
                document = self.read(path)
                valid.append((path, document))

            except (
                OSError,
                ValueError,
                UnicodeError,
                TypeError,
                RecursionError,
            ) as error:
                invalid.append((path, str(error)))

        valid.sort(
            key=lambda entry: (
                datetime.fromisoformat(
                    entry[1]["payload"]["created_utc"]
                ),
                entry[0].name,
            ),
            reverse=True,
        )

        return valid, invalid


def checkpoint_document(payload):
    document = {
        "payload": payload,
        "sha256": ConfigurationCheckpoints.checksum(payload),
    }

    ConfigurationCheckpoints.validate(document)
    return document


def export_checkpoint_document(document, destination):
    """Export a validated configuration checkpoint without overwriting."""
    ConfigurationCheckpoints.validate(document)
    return _export_json_document(document, destination, CHECKPOINT_LIMIT)


def _export_json_document(document, destination, limit):
    """Export validated literal JSON without overwriting a file."""


    destination = Path(destination)

    encoded = (
        json.dumps(
            document,
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")

    if len(encoded) > limit:
        raise ValueError(tr("Export exceeds its size limit."))

    fd, temporary = tempfile.mkstemp(
        prefix=".kimng-export-",
        dir=destination.parent,
    )

    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())

        # Do not overwrite another exported file.
        os.link(temporary, destination)

    finally:
        Path(temporary).unlink(missing_ok=True)



@dataclass
class ConfigurationSaveState:
    """Publication progress across independent preference stores."""

    stage: str = "configuration preflight"
    metadata_written: bool = False
    general_written: bool = False


def save_configuration_stores(
    *,
    path,
    preferences,
    original_file,
    updated,
    metadata,
    baseline_metadata,
    original_overview_store,
    overview_fields,
    general_changed,
    metadata_changed,
    overview_changed,
    state,
    reconcile_metadata,
    reconcile_general,
):
    """Coordinate existing checked writes without merging commit points."""

    lock = None
    temporary = None

    try:
        lock = settings_lock(path)

        if settings_snapshot(path) != original_file:
            raise ValueError(
                tr(
                    "General preferences changed after this dialog "
                    "was opened. Close and reopen Settings to load "
                    "the current configuration."
                )
            )

        if general_changed:
            state.stage = "prepare general preferences"
            temporary = prepare_settings_file(
                path, updated, original_file[1]
            )

        if settings_snapshot(path) != original_file:
            raise ValueError(
                tr("General preferences changed during preparation.")
            )

        if metadata_changed or overview_changed:
            state.stage = "save metadata preferences"

            overview = (
                (
                    original_overview_store[2],
                    OverviewPreferences.encode(overview_fields),
                )
                if overview_changed else None
            )

            preferences.save(
                *metadata,
                expected=baseline_metadata,
                overview=overview,
            )

            state.metadata_written = True
            reconcile_metadata(preferences.snapshot(), overview)

        if general_changed:
            state.stage = "publish general preferences"

            publish_settings_file(
                path,
                temporary,
                original_file,
                changed_message=tr(
                    "General preferences changed before publication."
                ),
            )

            state.general_written = True
            reconcile_general(settings_snapshot(path))

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

        if lock is not None:
            lock.unlock()
