#!/usr/bin/env python3
"""KIMng persistent settings and About dialog."""
from kim_dialog_buttons import style_button, style_button_box
from kim_manual_viewer import add_history_controls, current_guide_url

from dataclasses import asdict
import hashlib
import json
import secrets
from datetime import datetime, timezone
from html import escape
import os
import platform
import queue
import re
import shutil
import stat
import subprocess
import threading
import sys
import tempfile
from pathlib import Path
from kim_settings_file import read_settings, MAX_SETTINGS_BYTES
from kim_metadata_sources import (
    MetadataSourcePreferences,
    OverviewField,
    OverviewPreferences,
    OVERVIEW_DEFAULTS,
    SOURCE_PRIORITY_DEFAULT,
    SOURCE_SETTING_KEY,
    SYNC_SETTING_KEY,
)

from PySide6.QtCore import (
    QLocale, QSettings, QUrl, Qt, QLockFile,
    QStandardPaths, QTimer, QEvent, QObject, qVersion,
)
from PySide6.QtGui import (
    QDesktopServices, QIcon, QPalette,
    QKeySequence, QShortcut,
)
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QLabel, QMessageBox,
    QPushButton, QSpinBox, QTabWidget, QTextEdit, QTextBrowser, QLineEdit, QCheckBox, QGroupBox,
    QVBoxLayout, QWidget, QScrollArea, QListWidget, QListWidgetItem, QFrame,
    QFileDialog, QInputDialog, QTreeWidget, QTreeWidgetItem,
    QHeaderView, QAbstractItemView,
)

# Logical action label, Settings description, preview extension, separator.
AFFIX_ITEMS = (
    ('compressed', 'Compression', 'jpg', '_'),
    ('resized', 'Resize', 'jpg', '_'),
    ('web', 'Web export', 'jpg', '_'),
    ('rotated', 'Rotate', 'jpg', '_'),
    ('auto_rotated', 'Auto-rotate', 'jpg', '_'),
    ('flipped_vertical', 'Flip', 'jpg', '_'),
    ('flipped_horizontal', 'Flop', 'jpg', '_'),
    ('stripped', 'Remove all metadata', 'jpg', '_'),
    ('gps', 'Remove GPS metadata', 'jpg', '_'),
    ('ai', 'Remove AI metadata', 'jpg', '_'),
    ('copyright', 'Copyright information', 'jpg', '_'),
    ('timeshift', 'Shift image capture time', 'jpg', '_'),
    ('datesync', 'Synchronize dates', 'jpg', '_'),
    ('transcoded', 'Video transcode', 'mp4', '-'),
    ('frame', 'Extract video frame', 'png', '_'),
    ('thumbnail', 'Video thumbnail', 'jpg', '_'),
    ('contact-sheet', 'Video contact sheet', 'jpg', '_'),
    ('audio', 'Extract audio', 'mp3', '-'),
    ('muted', 'Remove video audio', 'mp4', '-'),
    ('animated', 'GIF from video', 'gif', '_'),
    ('slideshow', 'Slideshow from images', 'mp4', '_'),
)
_AFFIX_DEFAULT_VALUES = {
    'flipped_vertical': 'flipped_vertical',
    'flipped_horizontal': 'flopped_horizontal',
}
AFFIX_DEFAULTS = {
    "KIM_AFFIX_" + tag.upper().replace("-", "_"): _AFFIX_DEFAULT_VALUES.get(tag, tag)
    for tag, _description, _extension, _separator in AFFIX_ITEMS
}
AFFIX_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}\Z")


def system_location_units():
    # Qt follows the desktop's regional measurement setting.
    try:
        if QLocale.system().measurementSystem() in (QLocale.ImperialUSSystem, QLocale.ImperialUKSystem):
            return 'imperial'
    except (AttributeError, RuntimeError): pass
    return 'metric'


def location_unit_choices():
    system = system_location_units()
    other = 'metric' if system == 'imperial' else 'imperial'
    return [('System (' + system.title() + ')', 'system'), (other.title(), other)]


def location_unit_selection(value):
    # A legacy explicit choice equal to today's system becomes Follow System.
    return 'system' if value == system_location_units() else value



COPYRIGHT_PROFILE_KEY = "KIM_COPYRIGHT_PROFILES"

COPYRIGHT_FIELDS = (
    "KIM_COPYRIGHT_CREATOR",
    "KIM_COPYRIGHT_NOTICE",
    "KIM_COPYRIGHT_USAGE_RIGHTS",
)

COPYRIGHT_PROFILE_LIMIT = 32
COPYRIGHT_PROFILE_BYTES = 32768


def default_copyright_profiles():
    return {
        "schema": 1,
        "active": "Default",
        "profiles": [
            {
                "name": "Default",
                "creator": "",
                "notice": "",
                "rights": "",
            }
        ],
    }


def encode_copyright_profiles(document):
    return json.dumps(
        document,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def decode_copyright_profiles(value):
    if not isinstance(value, str):
        raise ValueError("Invalid copyright profile configuration.")

    if len(value.encode("utf-8")) > COPYRIGHT_PROFILE_BYTES:
        raise ValueError("Copyright profile configuration is too large.")

    document = json.loads(value)

    if (
        not isinstance(document, dict)
        or set(document) != {"schema", "active", "profiles"}
        or type(document["schema"]) is not int
        or document["schema"] != 1
        or not isinstance(document["active"], str)
        or not isinstance(document["profiles"], list)
        or not 1 <= len(document["profiles"]) <= COPYRIGHT_PROFILE_LIMIT
    ):
        raise ValueError("Invalid copyright profile inventory.")

    names = set()
    exact_names = set()

    for profile in document["profiles"]:
        if (
            not isinstance(profile, dict)
            or set(profile) != {
                "name", "creator", "notice", "rights"
            }
        ):
            raise ValueError("Invalid copyright profile.")

        for field, text in profile.items():
            maximum = 80 if field == "name" else 500

            if (
                not isinstance(text, str)
                or len(text) > maximum
                or any(
                    character in text
                    for character in ("\r", "\n", "\0")
                )
            ):
                raise ValueError(
                    "Invalid copyright profile field."
                )

        name = profile["name"]

        if not name.strip() or name != name.strip():
            raise ValueError("Invalid copyright profile name.")

        if name.casefold() in names:
            raise ValueError("Duplicate copyright profile name.")

        names.add(name.casefold())
        exact_names.add(name)

    if document["active"] not in exact_names:
        raise ValueError("The active copyright profile is missing.")

    return document


def active_copyright_profile(document):
    return next(
        profile
        for profile in document["profiles"]
        if profile["name"] == document["active"]
    )




def copyright_profile_values(document):
    profile = active_copyright_profile(document)

    return {
        "KIM_COPYRIGHT_CREATOR": profile["creator"],
        "KIM_COPYRIGHT_NOTICE": profile["notice"],
        "KIM_COPYRIGHT_USAGE_RIGHTS": profile["rights"],
    }



from kim_destination import (
    DESTINATION_MODE_KEY,
    DESTINATION_FOLDER_KEY,
    valid_destination_preference,
    validate_shared_directory,
)



PROCESSING_DEFAULTS = {
    "KIM_PROCESSING_JPEG_SCAN": "auto",
    "KIM_PROCESSING_JPEG_OPTIMIZE": "no",
    "KIM_PROCESSING_JP2_MODE": "lossy",
    "KIM_PROCESSING_JP2_QUALITY": "95",
    "KIM_PROCESSING_RESIZE_FILTER": "auto",
    "KIM_PROCESSING_BACKGROUND": "#FFFFFF",
}

PROCESSING_CHOICES = {
    "KIM_PROCESSING_JPEG_SCAN": {
        "auto", "baseline", "progressive",
    },
    "KIM_PROCESSING_JPEG_OPTIMIZE": {
        "yes", "no",
    },
    "KIM_PROCESSING_JP2_MODE": {
        "lossless", "lossy",
    },
    "KIM_PROCESSING_RESIZE_FILTER": {
        "auto", "Lanczos", "Cubic", "Point",
    },
}

PROCESSING_LABELS = {
    "KIM_PROCESSING_JPEG_SCAN": "JPEG encoding mode",
    "KIM_PROCESSING_JPEG_OPTIMIZE": "Optimize JPEG encoding",
    "KIM_PROCESSING_JP2_MODE": "JPEG 2000 encoding mode",
    "KIM_PROCESSING_JP2_QUALITY": "JPEG 2000 lossy quality",
    "KIM_PROCESSING_RESIZE_FILTER": "Resampling algorithm",
    "KIM_PROCESSING_BACKGROUND": "Transparency background color",
}



WORKFLOW_PLANNING_DEFAULTS = {
    "KIM_DESTINATION_SUBFOLDER_MODE": "none",
    "KIM_DESTINATION_SUBFOLDER_NAME": "Edited",
    "KIM_FILENAME_COLLISION_POLICY": "number",
}

WORKFLOW_PLANNING_LABELS = {
    "KIM_DESTINATION_SUBFOLDER_MODE": "Destination subfolder",
    "KIM_DESTINATION_SUBFOLDER_NAME": "Subfolder name",
    "KIM_FILENAME_COLLISION_POLICY": "Filename collision handling",
}



PRIVACY_PROFILE_KEY = "KIM_METADATA_PRIVACY_PROFILES"

PRIVACY_FIELDS = (
    ("copyright", "Copyright notice"),
    ("creator", "Creator / artist"),
    ("licensing", "Usage rights and licensing"),
    ("credit", "Credit and attribution"),
    ("title", "Image title"),
    ("caption", "Caption / description"),
    ("keywords", "Keywords"),
    ("dates", "Image capture dates"),
    ("camera", "Camera and exposure information"),
    ("gps", "GPS coordinates"),
    ("equipment", "Camera and lens serial numbers"),
    ("ai", "Recognized AI-generation metadata"),
    ("contact", "Creator contact information"),
)

PRIVACY_PRESERVATION_DEFAULTS = (
    "copyright",
    "creator",
    "licensing",
    "credit",
)

PRIVACY_DESCRIPTIVE_DEFAULTS = (
    *PRIVACY_PRESERVATION_DEFAULTS,
    "title",
    "caption",
    "keywords",
)

# name, strategy, selected fields
PRIVACY_BUILTINS = (
    ("Preserve metadata", "selected", ()),
    ("Location privacy", "selected", ("gps",)),
    ("Equipment privacy", "selected", ("equipment",)),
    (
        "Public sharing",
        "selected",
        ("gps", "equipment"),
    ),
    ("AI metadata removal", "selected", ("ai",)),
    (
        "Copyright and attribution only",
        "except",
        PRIVACY_PRESERVATION_DEFAULTS,
    ),
    (
        "Copyright and descriptive information only",
        "except",
        PRIVACY_DESCRIPTIVE_DEFAULTS,
    ),
    (
        "Maximum privacy",
        "except",
        (),
    ),
)

PRIVACY_PROFILE_LIMIT = 32
PRIVACY_DOCUMENT_LIMIT = 32768
PRIVACY_ADDITIONAL_FIELD_LIMIT = 64

PRIVACY_SELECTOR_PATTERN = re.compile(
    r"(?:EXIF|IFD0|IFD1|ExifIFD|GPS|IPTC|XMP|"
    r"XMP-[A-Za-z0-9_-]+):"
    r"[A-Za-z][A-Za-z0-9_-]{0,127}\Z",
    re.IGNORECASE,
)


def valid_privacy_selector(selector):
    return (
        isinstance(selector, str)
        and len(selector) <= 192
        and PRIVACY_SELECTOR_PATTERN.fullmatch(
            selector
        ) is not None
    )


def normalize_privacy_additional_fields(fields):
    if (
        not isinstance(fields, list)
        or len(fields) > PRIVACY_ADDITIONAL_FIELD_LIMIT
    ):
        raise ValueError(
            "Invalid additional metadata field inventory."
        )

    result = []
    seen = set()

    for entry in fields:
        if (
            not isinstance(entry, dict)
            or set(entry) != {
                "selector", "label", "selected"
            }
        ):
            raise ValueError(
                "Invalid additional metadata field."
            )

        selector = entry["selector"]
        label = entry["label"]
        selected = entry["selected"]

        if not valid_privacy_selector(selector):
            raise ValueError(
                "Invalid qualified metadata selector."
            )

        if (
            not isinstance(label, str)
            or not 1 <= len(label) <= 160
            or not all(
                character.isprintable()
                for character in label
            )
        ):
            raise ValueError(
                "Invalid metadata field label."
            )

        if type(selected) is not bool:
            raise ValueError(
                "Invalid additional field selection."
            )

        folded = selector.casefold()

        if folded in seen:
            raise ValueError(
                "Duplicate additional metadata selector."
            )

        seen.add(folded)

        result.append({
            "selector": selector,
            "label": label,
            "selected": selected,
        })

    return result

PRIVACY_LEGACY_FIELDS = {
    "gps": ("gps",),
    "equipment": ("equipment",),
    "ai": ("ai",),
    "camera": ("camera",),
    "dates": ("dates",),
    "description": ("caption", "keywords"),
    "rights": ("copyright", "creator", "licensing"),
}


def default_privacy_profiles():
    return {
        "schema": 2,
        "active": "Preserve metadata",
        "profiles": [],
    }


def privacy_unique_object(pairs):
    result = {}

    for key, value in pairs:
        if key in result:
            raise ValueError(
                "Duplicate privacy profile document key."
            )

        result[key] = value

    return result


def valid_privacy_profile_name(name):
    return (
        isinstance(name, str)
        and 1 <= len(name) <= 80
        and name == name.strip()
        and all(
            character.isprintable()
            for character in name
        )
    )


def migrate_privacy_profiles(document):
    if (
        not isinstance(document, dict)
        or set(document) != {
            "schema", "active", "profiles"
        }
        or type(document["schema"]) is not int
    ):
        raise ValueError(
            "Invalid metadata privacy profile document."
        )

    if document["schema"] == 2:
        return document

    if document["schema"] != 1:
        raise ValueError(
            "Unsupported privacy profile schema."
        )

    profiles = document["profiles"]

    if (
        not isinstance(profiles, list)
        or len(profiles) > PRIVACY_PROFILE_LIMIT
    ):
        raise ValueError(
            "Invalid legacy privacy profile inventory."
        )

    migrated = []

    reserved = {
        name.casefold()
        for name, strategy, fields in PRIVACY_BUILTINS
    }

    used = set(reserved)

    active = document["active"]

    if not valid_privacy_profile_name(active):
        raise ValueError(
            "Invalid legacy active privacy profile."
        )

    legacy_seen = set()

    for profile in profiles:
        if (
            not isinstance(profile, dict)
            or set(profile) != {"name", "remove"}
        ):
            raise ValueError(
                "Invalid legacy privacy profile."
            )

        name = profile["name"]
        fields = profile["remove"]

        if not valid_privacy_profile_name(name):
            raise ValueError(
                "Invalid legacy privacy profile name."
            )

        if name.casefold() in legacy_seen:
            raise ValueError(
                "Duplicate legacy privacy profile name."
            )

        legacy_seen.add(name.casefold())

        if (
            not isinstance(fields, list)
            or len(fields) > len(PRIVACY_LEGACY_FIELDS)
            or any(
                not isinstance(field, str)
                or field not in PRIVACY_LEGACY_FIELDS
                for field in fields
            )
            or len(set(fields)) != len(fields)
        ):
            raise ValueError(
                "Invalid legacy metadata removal policy."
            )

        # New built-in names may overlap an existing custom
        # profile. Preserve that profile with a unique name.
        migrated_name = name

        if migrated_name.casefold() in used:
            suffix = " (custom)"

            migrated_name = (
                name[:80 - len(suffix)].rstrip()
                + suffix
            )

            index = 2

            while migrated_name.casefold() in used:
                suffix = f" (custom {index})"

                migrated_name = (
                    name[:80 - len(suffix)].rstrip()
                    + suffix
                )

                index += 1

        used.add(migrated_name.casefold())

        mapped = {
            new_field
            for old_field in fields
            for new_field in PRIVACY_LEGACY_FIELDS[
                old_field
            ]
        }

        migrated.append({
            "name": migrated_name,
            "strategy": "selected",
            "fields": [
                key for key, label in PRIVACY_FIELDS
                if key in mapped
            ],
        })

        if active == name:
            active = migrated_name

    return {
        "schema": 2,
        "active": active,
        "profiles": migrated,
    }


def validate_privacy_profiles(document):
    document = migrate_privacy_profiles(document)

    if (
        not isinstance(document, dict)
        or set(document) != {
            "schema", "active", "profiles"
        }
        or type(document["schema"]) is not int
        or document["schema"] != 2
    ):
        raise ValueError(
            "Unsupported metadata privacy profile document."
        )

    active = document["active"]
    profiles = document["profiles"]

    if not valid_privacy_profile_name(active):
        raise ValueError("Invalid active privacy profile.")

    if (
        not isinstance(profiles, list)
        or len(profiles) > PRIVACY_PROFILE_LIMIT
    ):
        raise ValueError(
            "Invalid custom privacy profile inventory."
        )

    available_names = {
        name
        for name, strategy, fields in PRIVACY_BUILTINS
    }

    seen = {
        name.casefold()
        for name in available_names
    }

    valid_fields = {
        key for key, label in PRIVACY_FIELDS
    }

    normalized = []

    for profile in profiles:
        if (
            not isinstance(profile, dict)
            or set(profile) not in (
                {"name", "strategy", "fields"},
                {
                    "name", "strategy", "fields",
                    "additional_fields",
                },
            )
        ):
            raise ValueError(
                "Invalid custom privacy profile."
            )

        name = profile["name"]
        strategy = profile["strategy"]
        fields = profile["fields"]

        if not valid_privacy_profile_name(name):
            raise ValueError(
                "Invalid custom privacy profile name."
            )

        if name.casefold() in seen:
            raise ValueError(
                "Privacy profile names must be unique."
            )

        if (
            not isinstance(strategy, str)
            or strategy not in {"selected", "except"}
        ):
            raise ValueError(
                "Invalid metadata removal strategy."
            )

        if (
            not isinstance(fields, list)
            or len(fields) > len(PRIVACY_FIELDS)
            or any(
                not isinstance(field, str)
                or field not in valid_fields
                for field in fields
            )
            or len(set(fields)) != len(fields)
        ):
            raise ValueError(
                "Invalid metadata field selection."
            )

        seen.add(name.casefold())
        available_names.add(name)

        normalized_profile = {
            "name": name,
            "strategy": strategy,
            "fields": [
                key
                for key, label in PRIVACY_FIELDS
                if key in fields
            ],
        }

        additional = normalize_privacy_additional_fields(
            profile.get("additional_fields", [])
        )

        if additional:
            normalized_profile["additional_fields"] = additional

        normalized.append(normalized_profile)

    if active not in available_names:
        raise ValueError(
            "The active privacy profile does not exist."
        )

    return {
        "schema": 2,
        "active": active,
        "profiles": normalized,
    }


def encode_privacy_profiles(document):
    normalized = validate_privacy_profiles(document)

    raw = json.dumps(
        normalized,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )

    if len(raw.encode("utf-8")) > PRIVACY_DOCUMENT_LIMIT:
        raise ValueError(
            "Privacy profile document exceeds its size limit."
        )

    return raw


def decode_privacy_profiles(raw):
    if raw == "":
        return default_privacy_profiles()

    if (
        not isinstance(raw, str)
        or len(raw.encode("utf-8")) > PRIVACY_DOCUMENT_LIMIT
    ):
        raise ValueError(
            "Invalid privacy profile document size."
        )

    try:
        return validate_privacy_profiles(
            json.loads(
                raw,
                object_pairs_hook=privacy_unique_object,
            )
        )

    except (
        ValueError,
        TypeError,
        RecursionError,
    ) as error:
        raise ValueError(
            "Invalid metadata privacy profile document."
        ) from error


def privacy_profile_policy(document, name):
    for builtin_name, strategy, fields in PRIVACY_BUILTINS:
        if name == builtin_name:
            return strategy, tuple(fields)

    for profile in document["profiles"]:
        if profile["name"] == name:
            return (
                profile["strategy"],
                tuple(profile["fields"]),
            )

    raise ValueError("Privacy profile not found.")


def privacy_profile_fields(document, name):
    return privacy_profile_policy(document, name)[1]


def privacy_profile_is_builtin(name):
    return any(
        name == builtin_name
        for builtin_name, strategy, fields in PRIVACY_BUILTINS
    )



DEFAULTS = {
    PRIVACY_PROFILE_KEY: encode_privacy_profiles(
        default_privacy_profiles()
    ),
    **WORKFLOW_PLANNING_DEFAULTS,
    **PROCESSING_DEFAULTS,
    "KIM_CHECKPOINT_RETENTION": "20",
    "KIM_POLICY": "prompt",
    DESTINATION_MODE_KEY: "source",
    DESTINATION_FOLDER_KEY: "",
    "KIM_COMPLETION_NOTIFY": "inactive",
    "KIM_COMPLETION_OPEN_OUTPUT": "no",
    "KIM_COMPLETION_SOUND": "no",
    "KIM_AFTER_REPORT_MODE": "issues",
    "KIM_AFTER_REPORT_DESTINATIONS": "yes",
    "KIM_AFTER_REPORT_DETAILS": "no",
    "KIM_LOCATION_UNITS": "system",
    "KIM_LOCATION_ONLINE_MAPS": "no",
    "KIM_NAME_AFFIX_POSITION": "suffix",
    **AFFIX_DEFAULTS,
    "KIM_WEB_QUALITY_JPEG": "95",
    "KIM_WEB_QUALITY_WEBP": "95",
    "KIM_WEB_QUALITY_AVIF": "95",
    "KIM_COPYRIGHT_CREATOR": "",
    "KIM_COPYRIGHT_NOTICE": "",
    "KIM_COPYRIGHT_USAGE_RIGHTS": "",
    COPYRIGHT_PROFILE_KEY: "",
}

SETTINGS_SCHEMA_KEY = "KIM_SETTINGS_SCHEMA"
SETTINGS_SCHEMA_VERSION = "1"

VALID_POLICIES = {"prompt", "create"}
VALID_AFFIXES = {"prefix", "suffix"}


def config_path():
    base = Path(
        os.environ.get("XDG_CONFIG_HOME")
        or str(Path.home() / ".config")
    )
    return base / "kimng" / "settings.conf"


def validated_setting(key, value):
    """Return a normalized valid preference, or None."""
    if not isinstance(value, str):
        return None

    if any(character in value for character in ("\r", "\n", "\0")):
        return None

    if key == PRIVACY_PROFILE_KEY:
        try:
            return encode_privacy_profiles(
                decode_privacy_profiles(value)
            )

        except (ValueError, TypeError, RecursionError):
            return None

    if key == COPYRIGHT_PROFILE_KEY:
        if value == "":
            return value

        try:
            document = decode_copyright_profiles(value)
            return encode_copyright_profiles(document)

        except (ValueError, TypeError, RecursionError):
            return None

    if key.startswith("KIM_COPYRIGHT_") and key in DEFAULTS:
        return value if len(value) <= 500 else None

    if key == DESTINATION_FOLDER_KEY:
        return value if valid_destination_preference(value) else None

    if key == "KIM_DESTINATION_SUBFOLDER_MODE":
        return (
            value
            if value in {"none", "named", "operation"}
            else None
        )

    if key == "KIM_DESTINATION_SUBFOLDER_NAME":
        if (
            1 <= len(value) <= 64
            and value == value.strip()
            and value not in (".", "..")
            and not any(
                character in value
                for character in '/\\'
            )
            and all(character.isprintable() for character in value)
        ):
            return value

        return None

    if key == "KIM_FILENAME_COLLISION_POLICY":
        return (
            value
            if value in {"number", "skip", "block"}
            else None
        )

    if key in PROCESSING_CHOICES:
        return (
            value
            if value in PROCESSING_CHOICES[key]
            else None
        )

    if key == "KIM_PROCESSING_JP2_QUALITY":
        if (
            value.isascii()
            and value.isdecimal()
            and len(value) <= 3
            and 1 <= int(value) <= 100
        ):
            return str(int(value))

        return None

    if key == "KIM_PROCESSING_BACKGROUND":
        if re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
            return value.upper()

        return None

    choices = {
        DESTINATION_MODE_KEY: {"source", "preferred"},
        "KIM_CHECKPOINT_RETENTION": {
            "5", "10", "20", "50", "100"
        },
        "KIM_POLICY": VALID_POLICIES,
        "KIM_LOCATION_UNITS": {"system", "imperial", "metric"},
        "KIM_LOCATION_ONLINE_MAPS": {"yes", "no"},
        "KIM_NAME_AFFIX_POSITION": VALID_AFFIXES,
        "KIM_COMPLETION_NOTIFY": {"always", "inactive", "never"},
        "KIM_COMPLETION_OPEN_OUTPUT": {"yes", "no"},
        "KIM_COMPLETION_SOUND": {"yes", "no"},
        "KIM_AFTER_REPORT_MODE": {"always", "issues", "never"},
        "KIM_AFTER_REPORT_DESTINATIONS": {"yes", "no"},
        "KIM_AFTER_REPORT_DETAILS": {"yes", "no"},
    }

    if key in choices:
        return value if value in choices[key] else None

    if key in AFFIX_DEFAULTS:
        if not AFFIX_PATTERN.fullmatch(value):
            return None

        if (
            key == "KIM_AFFIX_FLIPPED_HORIZONTAL"
            and value == "flipped_horizontal"
        ):
            return "flopped_horizontal"

        return value

    if key.startswith("KIM_WEB_QUALITY_") and key in DEFAULTS:
        if value.isascii() and value.isdecimal() and len(value) <= 3:
            number = int(value)
            if 1 <= number <= 100:
                return str(number)

    return None


def settings_schema(entries):
    versions = [
        value for key, value in entries
        if key == SETTINGS_SCHEMA_KEY
    ]

    if not versions:
        return "unversioned"

    if versions != [SETTINGS_SCHEMA_VERSION]:
        raise ValueError(
            "Unsupported or ambiguous Settings schema. "
            "The configuration has not been modified."
        )

    return SETTINGS_SCHEMA_VERSION


def settings_from_entries(entries):
    settings_schema(entries)

    settings = DEFAULTS.copy()

    for key, value in entries:
        if key not in settings:
            continue

        normalized = validated_setting(key, value)

        if normalized is not None:
            settings[key] = normalized

    return settings


def load_settings(path):
    return settings_from_entries(read_settings(path))


def validate_pending_settings(settings):
    if set(settings) != set(DEFAULTS):
        raise ValueError("Incomplete or unexpected Settings inventory.")

    result = {}

    for key, value in settings.items():
        normalized = validated_setting(key, value)

        if normalized is None:
            raise ValueError(f"Invalid preference: {key}")

        result[key] = normalized

    if (
        result[DESTINATION_MODE_KEY] == "preferred"
        and not result[DESTINATION_FOLDER_KEY]
    ):
        raise ValueError("Choose a preferred destination folder.")

    if result["KIM_POLICY"] != "create":
        raise ValueError(
            "Only create-new-files mode is currently available."
        )

    return result


def settings_file_identity(path):
    """Detect external replacement and observable in-place changes."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None

    if not stat.S_ISREG(info.st_mode):
        raise ValueError(
            "KIMng Settings must be an ordinary regular file."
        )

    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
        info.st_mode,
        info.st_uid,
    )


def settings_snapshot(path):
    before = settings_file_identity(path)
    entries = tuple(read_settings(path))
    after = settings_file_identity(path)

    if before != after:
        raise ValueError(
            "Settings changed while being read. Reopen Settings."
        )

    settings_schema(entries)

    return before, entries


def prepare_settings_file(path, settings, entries):
    """Stage a complete configuration before changing either store."""
    path.parent.mkdir(parents=True, exist_ok=True)

    settings_schema(entries)

    # Preserve valid unknown literal keys, including their ordering
    # and repeated occurrences. Do not interpret their values.
    preserved = []

    for key, value in entries:
        if key in DEFAULTS or key == SETTINGS_SCHEMA_KEY:
            continue

        if (
            not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key)
            or any(character in value for character in ("\r", "\n", "\0"))
        ):
            raise ValueError(
                "The existing configuration contains an unknown "
                "entry that cannot be safely preserved."
            )

        preserved.append((key, value))

    payload = (
        "# KIMng user preferences\n"
        "# Environment variables may override applicable preferences.\n"
        f"{SETTINGS_SCHEMA_KEY}={SETTINGS_SCHEMA_VERSION}\n"
        + "".join(
            f"{key}={settings[key]}\n"
            for key in DEFAULTS
        )
    )

    if preserved:
        payload += "\n# Preferences owned by other components\n"
        payload += "".join(
            f"{key}={value}\n"
            for key, value in preserved
        )

    encoded = payload.encode("utf-8")

    if len(encoded) > MAX_SETTINGS_BYTES:
        raise ValueError(
            "The resulting configuration exceeds its size limit."
        )

    fd, temporary = tempfile.mkstemp(
        prefix=".settings-",
        dir=str(path.parent),
    )

    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())

        os.chmod(temporary, 0o600)

    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise

    return Path(temporary)


def settings_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)

    lock_path = path.with_name(path.name + ".kimng-write.lock")

    if lock_path.is_symlink():
        raise ValueError("Unexpected Settings lock type.")

    if lock_path.exists():
        info = lock_path.lstat()

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
        ):
            raise ValueError("Unexpected Settings lock ownership.")

    lock = QLockFile(str(lock_path))

    if not lock.tryLock(0):
        raise OSError(
            "Another Settings instance is saving preferences. "
            "Retry after that operation finishes."
        )

    return lock


def save_settings(path, settings):
    """Preserve the existing public save interface."""
    if set(settings) != set(DEFAULTS):
        raise ValueError("Incomplete Settings inventory.")

    for key, value in settings.items():
        if validated_setting(key, value) is None:
            raise ValueError(f"Invalid preference: {key}")

    lock = settings_lock(path)
    temporary = None

    try:
        snapshot = settings_snapshot(path)

        temporary = prepare_settings_file(
            path, settings, snapshot[1]
        )

        if settings_snapshot(path) != snapshot:
            raise ValueError(
                "Settings changed during saving. Reopen Settings."
            )

        os.replace(temporary, path)

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

        lock.unlock()


def metadata_store_snapshot(preferences):
    """Snapshot only the two metadata preferences owned by Settings."""
    store = preferences.settings

    store.sync()

    if store.status() != QSettings.NoError:
        raise OSError(
            "The metadata preference store could not be synchronized."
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
            "Invalid metadata overview field inventory."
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
                "Invalid metadata overview field."
            )

        if not {"selector", "label"} <= set(entry) <= allowed:
            raise ValueError(
                "Unexpected metadata overview field properties."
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
                "Invalid metadata overview aliases."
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
                    "Invalid metadata overview field value."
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
            "The metadata overview store could not be synchronized."
        )

    key = OverviewPreferences.KEY
    exists = store.contains(key)
    raw = store.value(key, "")

    if exists and raw:
        if not isinstance(raw, str):
            raise ValueError(
                "Stored metadata overview preferences are invalid."
            )

        if len(raw.encode("utf-8")) > CHECKPOINT_LIMIT:
            raise ValueError(
                "Stored metadata overview preferences are too large."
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
        "Metadata privacy": (
            PRIVACY_PROFILE_KEY,
        ),
        "Copyright and rights": tuple(
            key for key in DEFAULTS
            if key.startswith("KIM_COPYRIGHT_")
        ),
        "Location and maps": tuple(
            key for key in DEFAULTS
            if key.startswith("KIM_LOCATION_")
        ),
        "Configuration Backup/Restore": (
            "KIM_CHECKPOINT_RETENTION",
        ),
    }


CHECKPOINT_SCHEMA = 2
CHECKPOINT_LIMIT = 2 * 1024 * 1024
CHECKPOINT_AUTOMATIC_RETENTION = 20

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
                    f"Checkpoint path is not an ordinary directory: {candidate}"
                )

            if info.st_uid != os.getuid():
                raise ValueError(
                    f"Checkpoint directory is not owned by the current user: {candidate}"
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
                            f"Checkpoint directory changed during inspection: {candidate}"
                        )

                    os.fchmod(
                        fd,
                        stat.S_IMODE(opened.st_mode) & ~prohibited,
                    )

                    updated = os.fstat(fd)

                    if updated.st_mode & prohibited:
                        raise ValueError(
                            f"Cannot secure checkpoint directory: {candidate}"
                        )

                    current = candidate.lstat()

                    if (
                        not stat.S_ISDIR(current.st_mode)
                        or current.st_uid != os.getuid()
                        or (current.st_dev, current.st_ino)
                        != (updated.st_dev, updated.st_ino)
                    ):
                        raise ValueError(
                            f"Checkpoint directory changed during permission correction: {candidate}"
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
                f"Checkpoint directory must be private to its owner: {self.root}"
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
                "Invalid configuration checkpoint description."
            )

        return description

    @classmethod
    def validate(cls, document):
        if (
            not isinstance(document, dict)
            or set(document) != {"payload", "sha256"}
        ):
            raise ValueError(
                "Invalid configuration checkpoint structure."
            )

        payload = document["payload"]

        if not isinstance(payload, dict):
            raise ValueError(
                "Invalid checkpoint payload."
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
                "Configuration checkpoint checksum mismatch."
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
                "Unexpected configuration checkpoint fields."
            )

        if (
            type(payload["schema"]) is not int
            or payload["schema"] not in (1, CHECKPOINT_SCHEMA)
            or payload["project"] != "KIMng"
        ):
            raise ValueError(
                "Unsupported configuration checkpoint schema."
            )

        if payload["kind"] not in (
            "manual",
            "automatic",
            "pre-restoration",
            "pre-migration",
        ):
            raise ValueError(
                "Invalid configuration checkpoint type."
            )

        cls.validate_description(payload["description"])

        if not isinstance(payload["created_utc"], str):
            raise ValueError(
                "Invalid configuration checkpoint timestamp."
            )

        try:
            timestamp = datetime.fromisoformat(
                payload["created_utc"]
            )
        except ValueError as error:
            raise ValueError(
                "Invalid configuration checkpoint timestamp."
            ) from error

        if (
            timestamp.tzinfo is None
            or timestamp.utcoffset() != timezone.utc.utcoffset(None)
        ):
            raise ValueError(
                "Checkpoint timestamp must use UTC."
            )

        if payload["configuration_schema"] not in (
            "unversioned",
            SETTINGS_SCHEMA_VERSION,
        ):
            raise ValueError(
                "Unsupported saved configuration schema."
            )

        if type(payload["configuration_existed"]) is not bool:
            raise ValueError(
                "Invalid configuration existence marker."
            )

        general = payload["general"]

        if not isinstance(general, dict):
            raise ValueError(
                "Invalid general preference inventory."
            )

        recognized = set(DEFAULTS)
        required = recognized - {
            PRIVACY_PROFILE_KEY,
            *WORKFLOW_PLANNING_DEFAULTS,
            *PROCESSING_DEFAULTS,
            DESTINATION_MODE_KEY,
            DESTINATION_FOLDER_KEY,
            COPYRIGHT_PROFILE_KEY,
            "KIM_CHECKPOINT_RETENTION",
            "KIM_AFTER_REPORT_MODE",
            "KIM_AFTER_REPORT_DESTINATIONS",
            "KIM_AFTER_REPORT_DETAILS",
        }

        if payload["schema"] == 1:
            compatible = required <= set(general) <= recognized
        else:
            compatible = set(general) <= recognized

        if not compatible:
            raise ValueError(
                "Checkpoint preference inventory is incompatible "
                "with this KIMng version."
            )

        for key, value in general.items():
            if validated_setting(key, value) is None:
                raise ValueError(
                    f"Invalid checkpoint preference: {key}"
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
                "Invalid metadata preference inventory."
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
                    "Invalid metadata reading preferences."
                )

        if "overview" in payload:
            decode_overview_fields(payload["overview"])

        if not general and not metadata and "overview" not in payload:
            raise ValueError(
                "The checkpoint contains no preferences."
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

        if selected_categories is not None and kind != "manual":
            raise ValueError(
                "Automatic recovery checkpoints must not be selective."
            )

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
                    "Invalid checkpoint category selection."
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
                "Configuration checkpoint exceeds its size limit."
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
                    "Invalid checkpoint file type or size."
                )

            if private and (
                before.st_uid != os.getuid()
                or before.st_nlink != 1
                or before.st_mode & 0o077
            ):
                raise ValueError(
                    "Unsafe local checkpoint ownership or permissions."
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
                    "Checkpoint exceeds its size limit."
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
                    "Checkpoint changed while being read."
                )

        finally:
            os.close(fd)

        def reject_duplicate_keys(pairs):
            result = {}

            for key, value in pairs:
                if key in result:
                    raise ValueError(
                        "Duplicate checkpoint field."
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

    def prune_automatic(
        self,
        retention=CHECKPOINT_AUTOMATIC_RETENTION,
    ):
        """Prune only valid ordinary automatic checkpoints."""

        if type(retention) is not int or not 1 <= retention <= 1000:
            raise ValueError(
                "Invalid automatic checkpoint retention."
            )

        valid, invalid = self.inventory()

        automatic = [
            (path, document)
            for path, document in valid
            if document["payload"]["kind"] == "automatic"
        ]

        removed = 0

        for path, original in automatic[retention:]:
            # Revalidate immediately before deletion.
            current = self.read(path)

            if (
                current != original
                or current["payload"]["kind"] != "automatic"
            ):
                continue

            path.unlink()
            removed += 1

        return removed




def checkpoint_document(payload):
    document = {
        "payload": payload,
        "sha256": ConfigurationCheckpoints.checksum(payload),
    }

    ConfigurationCheckpoints.validate(document)
    return document


def checkpoint_label(payload):
    return payload["description"] or "Configuration checkpoint"


def checkpoint_kind_label(kind):
    return {
        "manual": "Manual",
        "automatic": "Automatic",
        "pre-restoration": "Recovery",
        "pre-migration": "Migration",
    }.get(kind, kind)


def checkpoint_local_time(payload):
    from PySide6.QtCore import QDateTime

    timestamp = datetime.fromisoformat(
        payload["created_utc"]
    )

    local = QDateTime.fromSecsSinceEpoch(
        int(timestamp.timestamp())
    ).toLocalTime()

    return QLocale.system().toString(
        local,
        QLocale.ShortFormat,
    )


def export_checkpoint_document(document, destination):
    """Export validated literal JSON without overwriting a file."""

    ConfigurationCheckpoints.validate(document)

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

    if len(encoded) > CHECKPOINT_LIMIT:
        raise ValueError("Checkpoint exceeds its size limit.")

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



def settings_page_heading(title, description=""):
    """Consistent native typography for Settings pages."""

    container = QWidget()
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 4)
    layout.setSpacing(5)

    heading = QLabel(title)
    font = heading.font()
    font.setBold(True)

    if font.pointSizeF() > 0:
        font.setPointSizeF(font.pointSizeF() + 1)
    else:
        font.setPixelSize(max(font.pixelSize(), 12) + 2)

    heading.setFont(font)
    layout.addWidget(heading)

    if description:
        explanation = QLabel(description)
        explanation.setWordWrap(True)
        layout.addWidget(explanation)

    return container



class CopyrightProfilesTab(QWidget):
    """Edit pending profiles without modifying saved preferences."""

    def __init__(self, values, parent=None):
        super().__init__(parent)

        self.loading = False

        raw = values.get(COPYRIGHT_PROFILE_KEY, "")

        if raw:
            self.document = decode_copyright_profiles(raw)
        else:
            self.document = default_copyright_profiles()

            profile = active_copyright_profile(self.document)

            profile.update({
                "creator": values["KIM_COPYRIGHT_CREATOR"],
                "notice": values["KIM_COPYRIGHT_NOTICE"],
                "rights": values["KIM_COPYRIGHT_USAGE_RIGHTS"],
            })

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        layout.addWidget(settings_page_heading(
            "Copyright and rights",
            "Manage reusable copyright and creator information.",
        ))

        group = QGroupBox("Active profile")
        group_layout = QVBoxLayout(group)

        row = QHBoxLayout()

        self.selector = QComboBox()
        self.selector.setAccessibleName("Active copyright profile")

        row.addWidget(self.selector, 1)

        actions = (
            ("list-add", "Create profile", self.create_profile),
            ("edit-copy", "Duplicate profile", self.duplicate_profile),
            ("edit-rename", "Rename profile", self.rename_profile),
            ("edit-delete", "Delete profile", self.delete_profile),
        )

        for icon_name, label, callback in actions:
            button = QPushButton(
                QIcon.fromTheme(icon_name),
                "",
            )

            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(callback)

            row.addWidget(button)

            if label == "Delete profile":
                self.delete_button = button

        group_layout.addLayout(row)

        layout.addWidget(group)

        identity = QGroupBox("Copyright information")
        identity_layout = QVBoxLayout(identity)

        self.form = QFormLayout()

        self.creator = QLineEdit()
        self.notice = QLineEdit()
        self.rights = QLineEdit()

        for field in (
            self.creator,
            self.notice,
            self.rights,
        ):
            field.setMaxLength(500)

        self.form.addRow("Creator / artist:", self.creator)
        self.form.addRow("Copyright notice:", self.notice)
        self.form.addRow("Usage rights:", self.rights)

        identity_layout.addLayout(self.form)

        layout.addWidget(identity)

        note = QLabel(
            "The active profile supplies defaults for copyright operations."
        )

        note.setWordWrap(True)
        layout.addWidget(note)

        layout.addStretch()

        # A private, noninteractive Qt value widget exposes
        # the serialized profile state to existing dirty
        # tracking. No additional persistence store is used.
        self.state = QLineEdit(self)
        self.state.setMaxLength(COPYRIGHT_PROFILE_BYTES)
        self.state.hide()

        self.selector.currentIndexChanged.connect(
            self.select_profile
        )

        for field in (
            self.creator,
            self.notice,
            self.rights,
        ):
            field.textChanged.connect(self.update_profile)

        self.load_document(self.document)

    def serialized(self):
        return encode_copyright_profiles(self.document)

    def load_document(self, document):
        # Validate and copy rather than retain a mutable
        # reference to a checkpoint payload.
        document = decode_copyright_profiles(
            encode_copyright_profiles(document)
        )

        self.loading = True

        try:
            self.document = document

            self.selector.clear()

            for profile in document["profiles"]:
                self.selector.addItem(
                    profile["name"],
                    profile["name"],
                )

            self.selector.setCurrentIndex(
                self.selector.findData(document["active"])
            )

            self.load_active_fields()

        finally:
            self.loading = False

        self.publish_state()

    def load_active_fields(self):
        profile = active_copyright_profile(self.document)

        self.creator.setText(profile["creator"])
        self.notice.setText(profile["notice"])
        self.rights.setText(profile["rights"])

        self.delete_button.setEnabled(
            len(self.document["profiles"]) > 1
        )


    def publish_state(self):
        self.state.setText(self.serialized())

    def select_profile(self, index):
        if self.loading or index < 0:
            return

        name = self.selector.currentData()

        if name == self.document["active"]:
            return

        self.document["active"] = name
        self.loading = True

        try:
            self.load_active_fields()

        finally:
            self.loading = False

        self.publish_state()

    def update_profile(self, *_unused):
        if self.loading:
            return

        profile = active_copyright_profile(self.document)

        profile.update({
            "creator": self.creator.text(),
            "notice": self.notice.text(),
            "rights": self.rights.text(),
        })

        self.publish_state()

    def request_name(self, title, initial="", exclude=None):
        name, accepted = QInputDialog.getText(
            self,
            title,
            "Profile name:",
            text=initial,
        )

        if not accepted:
            return None

        name = name.strip()

        if (
            not name
            or len(name) > 80
            or any(c in name for c in ("\r", "\n", "\0"))
        ):
            QMessageBox.warning(
                self,
                "Invalid profile name",
                "Enter a name containing between 1 and 80 characters.",
            )
            return None

        existing = {
            profile["name"].casefold()
            for profile in self.document["profiles"]
            if profile["name"] != exclude
        }

        if name.casefold() in existing:
            QMessageBox.warning(
                self,
                "Duplicate profile name",
                "A profile with that name already exists.",
            )
            return None

        return name

    def room_for_profile(self):
        if len(self.document["profiles"]) < COPYRIGHT_PROFILE_LIMIT:
            return True

        QMessageBox.information(
            self,
            "Copyright profile limit",
            f"Up to {COPYRIGHT_PROFILE_LIMIT} profiles are supported.",
        )

        return False

    def create_profile(self):
        if not self.room_for_profile():
            return

        name = self.request_name(
            "Create copyright profile"
        )

        if name is None:
            return

        document = decode_copyright_profiles(
            self.serialized()
        )

        document["profiles"].append({
            "name": name,
            "creator": "",
            "notice": "",
            "rights": "",
        })

        document["active"] = name

        self.try_load_document(document)

    def duplicate_profile(self):
        if not self.room_for_profile():
            return

        profile = active_copyright_profile(self.document)

        name = self.request_name(
            "Duplicate copyright profile",
            profile["name"] + " copy",
        )

        if name is None:
            return

        document = decode_copyright_profiles(
            self.serialized()
        )

        duplicate = dict(profile)
        duplicate["name"] = name

        document["profiles"].append(duplicate)
        document["active"] = name

        self.try_load_document(document)

    def rename_profile(self):
        previous = self.document["active"]

        name = self.request_name(
            "Rename copyright profile",
            previous,
            exclude=previous,
        )

        if name is None or name == previous:
            return

        document = decode_copyright_profiles(
            self.serialized()
        )

        profile = active_copyright_profile(document)

        profile["name"] = name
        document["active"] = name

        self.try_load_document(document)

    def delete_profile(self):
        if len(self.document["profiles"]) <= 1:
            return

        name = self.document["active"]

        result = QMessageBox.question(
            self,
            "Delete copyright profile",
            "Delete the selected profile?\n\n" + name
            + "\n\nChanges are not saved until Apply or OK.",
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )

        if result != QMessageBox.Yes:
            return

        document = decode_copyright_profiles(
            self.serialized()
        )

        document["profiles"] = [
            profile
            for profile in document["profiles"]
            if profile["name"] != name
        ]

        document["active"] = document["profiles"][0]["name"]

        self.try_load_document(document)

    def try_load_document(self, document):
        try:
            self.load_document(document)

        except (ValueError, TypeError) as error:
            QMessageBox.warning(
                self,
                "Unable to change copyright profiles",
                str(error),
            )

    def restore_defaults(self):
        self.load_document(
            default_copyright_profiles()
        )







from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QSortFilterProxyModel,
)
from PySide6.QtWidgets import (
    QTableView,
    QSplitter,
    QToolButton,
)


_PRIVACY_FIELD_CATALOG = None
_PRIVACY_CATALOG_LOCK = threading.Lock()

PRIVACY_PROTECTED_TAGS = frozenset({
    "orientation",
    "imagewidth",
    "imageheight",
    "exifimagewidth",
    "exifimageheight",
    "compression",
    "bitspersample",
    "samplesperpixel",
    "photometricinterpretation",
    "planarconfiguration",
    "stripoffsets",
    "stripbytecounts",
    "tileoffsets",
    "tilebytecounts",
    "jpeginterchangeformat",
    "jpeginterchangeformatlength",
    "icc_profile",
    "iccprofile",
    "all",
})


def privacy_selectable_field(selector):
    if not valid_privacy_selector(selector):
        return False

    tag = selector.split(":", 1)[1].casefold()

    return tag not in PRIVACY_PROTECTED_TAGS


def privacy_field_catalog():
    """Discover metadata definitions without inspecting image files."""
    global _PRIVACY_FIELD_CATALOG

    with _PRIVACY_CATALOG_LOCK:
        if _PRIVACY_FIELD_CATALOG is not None:
            return _PRIVACY_FIELD_CATALOG

        result = build_privacy_field_catalog()

        # Cache successful inventories, but allow a failed
        # discovery to be retried on the next opening.
        if not result[1]:
            _PRIVACY_FIELD_CATALOG = result

        return result


def build_privacy_field_catalog():
    import xml.etree.ElementTree as ET

    from kim_metadata_sources import OVERVIEW_CATALOG

    friendly = {}

    for field in OVERVIEW_CATALOG:
        friendly[field.selector.casefold()] = field.label

        for alias in field.aliases:
            friendly.setdefault(
                alias.casefold(),
                field.label,
            )

    fallback = (
        ("EXIF:Artist", "Artist"),
        ("EXIF:Copyright", "Copyright"),
        ("EXIF:DateTimeOriginal", "Original capture date"),
        ("EXIF:ExposureTime", "Exposure time"),
        ("EXIF:FNumber", "Aperture"),
        ("EXIF:ISO", "ISO"),
        ("EXIF:FocalLength", "Focal length"),
        ("EXIF:BodySerialNumber", "Camera body serial number"),
        ("EXIF:LensSerialNumber", "Lens serial number"),
        ("EXIF:ImageUniqueID", "Unique image identifier"),
        ("EXIF:Software", "Processing software"),
        ("EXIF:UserComment", "User comment"),
        ("EXIF:WhiteBalance", "White balance"),
        ("EXIF:Flash", "Flash"),
        ("IPTC:By-line", "Creator"),
        ("IPTC:Credit", "Credit"),
        ("IPTC:Source", "Source"),
        ("IPTC:City", "City"),
        ("IPTC:Country-PrimaryLocationName", "Country"),
        ("IPTC:Keywords", "Keywords"),
        ("IPTC:Caption-Abstract", "Caption"),
        ("XMP-dc:Title", "Image title"),
        ("XMP-dc:Creator", "Creator"),
        ("XMP-dc:Rights", "Copyright and rights"),
        ("XMP-dc:Description", "Description"),
        ("XMP-dc:Subject", "Keywords"),
        ("XMP-xmp:Rating", "Image rating"),
        ("XMP-xmp:CreatorTool", "Creator tool"),
        ("XMP-photoshop:Instructions", "Special instructions"),
        ("XMP-iptcCore:CreatorContactInfo", "Creator contact information"),
        ("XMP-xmpRights:WebStatement", "Rights information URL"),
        ("XMP-xmpRights:UsageTerms", "Usage terms"),
    )

    entries = {
        selector.casefold(): (selector, label)
        for selector, label in fallback
    }

    errors = []
    counts = {}

    executable = shutil.which("exiftool")

    if executable is None:
        return (
            fallback,
            ("ExifTool executable not found.",),
            counts,
        )

    def local_name(element):
        return element.tag.rsplit("}", 1)[-1]

    for family in ("EXIF", "IPTC", "XMP"):
        discovered = {}

        try:
            result = subprocess.run(
                [
                    executable,
                    "-lang", "en",
                    "-listx",
                    "-" + family + ":All",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )

            if result.returncode:
                reason = result.stderr.decode(
                    "utf-8", errors="replace"
                ).strip()

                raise ValueError(
                    reason[:300]
                    or f"ExifTool exit status {result.returncode}"
                )

            if not result.stdout:
                raise ValueError("Empty tag inventory.")

            if len(result.stdout) > 64 * 1024 * 1024:
                raise ValueError("Tag inventory exceeds size limit.")

            root = ET.fromstring(result.stdout)

            for table in root.iter():
                if local_name(table) != "table":
                    continue

                table_group = (
                    table.get("g1")
                    or table.get("g0")
                    or family
                )

                for tag in table:
                    if local_name(tag) != "tag":
                        continue

                    name = tag.get("name", "")

                    group = (
                        tag.get("g1")
                        or table_group
                    )

                    selector = group + ":" + name

                    if not privacy_selectable_field(selector):
                        continue

                    writable = tag.get(
                        "writable", ""
                    ).casefold()

                    if writable in {"false", "no", "0"}:
                        continue

                    description = next(
                        (
                            item.text
                            for item in tag
                            if local_name(item) == "desc"
                            and item.get("lang", "en") == "en"
                            and item.text
                        ),
                        None,
                    )

                    label = (
                        friendly.get(name.casefold())
                        or description
                        or name
                    )

                    label = " ".join(
                        label.split()
                    )[:160]

                    if not label:
                        continue

                    discovered.setdefault(
                        selector.casefold(),
                        (selector, label),
                    )

            if not discovered:
                raise ValueError(
                    "No eligible qualified fields were found."
                )

            entries.update(discovered)
            counts[family] = len(discovered)

        except (
            OSError,
            ValueError,
            ET.ParseError,
            subprocess.SubprocessError,
        ) as error:
            errors.append(
                family + ": " + str(error)
            )

    return (
        tuple(sorted(
            entries.values(),
            key=lambda item: (
                item[1].casefold(),
                item[0].casefold(),
            ),
        )),
        tuple(errors),
        counts,
    )


class PrivacyCatalogModel(QAbstractTableModel):
    """Virtualized checkable field catalog."""

    def __init__(self, selected, callback, parent=None):
        super().__init__(parent)

        self.rows = ()
        self.selected = selected
        self.callback = callback

    def replace_rows(self, rows):
        self.beginResetModel()
        self.rows = tuple(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 3

    def headerData(self, section, orientation, role):
        if (
            orientation == Qt.Horizontal
            and role == Qt.DisplayRole
        ):
            return ("Field", "Group", "Tag")[section]

        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None

        selector, label = self.rows[index.row()]
        group, tag = selector.split(":", 1)

        if role == Qt.DisplayRole:
            return (label, group, tag)[index.column()]

        if role == Qt.ToolTipRole:
            return selector

        if (
            role == Qt.CheckStateRole
            and index.column() == 0
        ):
            return (
                Qt.Checked
                if selector.casefold() in self.selected
                else Qt.Unchecked
            )

        if role == Qt.UserRole:
            return selector

        return None

    def flags(self, index):
        flags = super().flags(index)

        if index.isValid() and index.column() == 0:
            flags |= Qt.ItemIsUserCheckable

        return flags

    def setData(self, index, value, role=Qt.EditRole):
        if (
            not index.isValid()
            or index.column() != 0
            or role != Qt.CheckStateRole
        ):
            return False

        selector, label = self.rows[index.row()]

        self.callback(
            selector,
            label,
            value == Qt.Checked
            or value == Qt.Checked.value,
        )

        self.dataChanged.emit(
            index,
            index,
            [Qt.CheckStateRole],
        )

        return True

    def refresh_checks(self):
        if self.rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self.rows) - 1, 0),
                [Qt.CheckStateRole],
            )


class PrivacyCatalogFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)

        self.terms = ()
        self.group = ""

        self.setSortCaseSensitivity(
            Qt.CaseInsensitive
        )

    def set_filters(self, text, group):
        self.terms = tuple(
            text.casefold().split()
        )
        self.group = group.casefold()

        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        selector, label = self.sourceModel().rows[row]

        group = selector.split(
            ":", 1
        )[0].casefold()

        if self.group:
            if self.group == "family:exif":
                if group not in {
                    "exif",
                    "ifd0",
                    "ifd1",
                    "exififd",
                    "gps",
                }:
                    return False

            elif self.group == "family:xmp":
                if not group.startswith("xmp"):
                    return False

            elif group != self.group:
                return False

        searchable = (
            label + " " + selector
        ).casefold()

        return all(
            term in searchable
            for term in self.terms
        )


class PrivacyFieldPicker(QDialog):
    """Select additional metadata fields without reading images."""

    def __init__(self, existing, parent=None):
        super().__init__(parent)

        self.setWindowTitle(
            "KIMng - Add metadata fields"
        )

        self.resize(880, 650)
        self.setMinimumSize(560, 420)

        self.existing = {
            selector.casefold()
            for selector in existing
        }

        self.remaining = max(
            0,
            PRIVACY_ADDITIONAL_FIELD_LIMIT
            - len(self.existing),
        )

        self.selected = {}
        self.catalog = ()
        self.catalog_errors = ()

        # The worker communicates through a plain Python queue.
        # No Qt widget is accessed from the worker thread.
        self.catalog_results = queue.Queue(maxsize=1)

        layout = QVBoxLayout(self)

        layout.addWidget(settings_page_heading(
            "Add metadata fields",
            "Choose additional fields for the privacy profile.",
        ))

        filters = QHBoxLayout()

        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(
            "Search field names, groups and tags…"
        )

        self.group = QComboBox()
        self.group.addItem("All groups", "")

        filters.addWidget(self.search, 1)
        filters.addWidget(self.group)

        layout.addLayout(filters)

        self.catalog_status = QLabel(
            "Loading metadata field catalog…"
        )

        self.catalog_status.setWordWrap(True)

        layout.addWidget(self.catalog_status)

        self.details_button = QToolButton()
        self.details_button.setText("Catalog details")
        self.details_button.setToolButtonStyle(
            Qt.ToolButtonTextBesideIcon
        )
        self.details_button.setIcon(
            QIcon.fromTheme("dialog-information")
        )
        self.details_button.hide()

        self.details_button.clicked.connect(
            self.show_catalog_details
        )

        layout.addWidget(
            self.details_button,
            0,
            Qt.AlignLeft,
        )

        self.splitter = QSplitter(Qt.Vertical)

        self.model = PrivacyCatalogModel(
            self.selected,
            self.set_field_selected,
            self,
        )

        self.proxy = PrivacyCatalogFilter(self)
        self.proxy.setSourceModel(self.model)

        self.results = QTableView()
        self.results.setModel(self.proxy)
        self.results.setAlternatingRowColors(True)
        self.results.setSortingEnabled(True)
        self.results.setSelectionBehavior(
            QAbstractItemView.SelectRows
        )
        self.results.setSelectionMode(
            QAbstractItemView.SingleSelection
        )
        self.results.setEditTriggers(
            QAbstractItemView.NoEditTriggers
        )

        self.results.verticalHeader().hide()

        self.results.verticalHeader().setDefaultSectionSize(
            self.fontMetrics().height() + 10
        )

        header = self.results.horizontalHeader()

        header.setSectionResizeMode(
            0, QHeaderView.Stretch
        )

        header.setSectionResizeMode(
            1, QHeaderView.Interactive
        )

        header.setSectionResizeMode(
            2, QHeaderView.Interactive
        )

        self.results.setColumnWidth(1, 160)
        self.results.setColumnWidth(2, 240)

        self.results.sortByColumn(
            0, Qt.AscendingOrder
        )

        self.splitter.addWidget(self.results)

        selected_group = QGroupBox(
            "Selected fields"
        )

        selected_layout = QVBoxLayout(
            selected_group
        )

        self.selected_list = QTreeWidget()

        self.selected_list.setHeaderLabels(
            ["Field", "Qualified tag"]
        )

        self.selected_list.setRootIsDecorated(False)
        self.selected_list.setAlternatingRowColors(True)

        self.selected_list.setSelectionMode(
            QAbstractItemView.ExtendedSelection
        )

        self.selected_list.header().setSectionResizeMode(
            0, QHeaderView.Stretch
        )

        self.selected_list.header().setSectionResizeMode(
            1, QHeaderView.ResizeToContents
        )

        selected_layout.addWidget(
            self.selected_list
        )

        selected_buttons = QHBoxLayout()

        remove_button = QPushButton(
            QIcon.fromTheme("list-remove"),
            "Remove selected",
        )

        clear_button = QPushButton("Clear all")

        remove_button.clicked.connect(
            self.remove_selected
        )

        clear_button.clicked.connect(
            self.clear_selected
        )

        selected_buttons.addWidget(remove_button)
        selected_buttons.addWidget(clear_button)
        selected_buttons.addStretch()

        selected_layout.addLayout(
            selected_buttons
        )

        self.splitter.addWidget(selected_group)

        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 1)

        layout.addWidget(self.splitter, 1)

        self.advanced_button = QToolButton()

        self.advanced_button.setText(
            "Advanced: enter a qualified tag"
        )

        self.advanced_button.setCheckable(True)
        self.advanced_button.setChecked(False)

        self.advanced_button.setArrowType(
            Qt.RightArrow
        )

        self.advanced_button.setToolButtonStyle(
            Qt.ToolButtonTextBesideIcon
        )

        layout.addWidget(
            self.advanced_button,
            0,
            Qt.AlignLeft,
        )

        self.manual_widget = QWidget()

        manual_layout = QHBoxLayout(
            self.manual_widget
        )

        manual_layout.setContentsMargins(
            0, 0, 0, 0
        )

        self.manual = QLineEdit()

        self.manual.setPlaceholderText(
            "For example: XMP-xmp:Rating"
        )

        self.manual.setMaxLength(192)

        manual_add = QPushButton(
            QIcon.fromTheme("list-add"),
            "Add",
        )

        manual_add.clicked.connect(
            self.add_manual
        )

        manual_layout.addWidget(self.manual, 1)
        manual_layout.addWidget(manual_add)

        layout.addWidget(self.manual_widget)

        self.manual_widget.hide()

        self.advanced_button.toggled.connect(
            self.toggle_advanced
        )

        self.summary = QLabel()
        self.summary.setWordWrap(True)

        layout.addWidget(self.summary)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.Ok
            | QDialogButtonBox.Cancel
        )

        add_button = self.buttons.button(
            QDialogButtonBox.Ok
        )

        add_button.setText("Add fields")
        add_button.setIcon(
            QIcon.fromTheme("dialog-ok")
        )

        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout.addWidget(self.buttons)

        self.search.textChanged.connect(
            self.update_filter
        )

        self.group.currentIndexChanged.connect(
            self.update_filter
        )

        # Persist benign geometry only.
        self.ui_settings = QSettings(
            "KIMng", "Settings"
        )

        prefix = "privacyFieldPicker/"

        geometry = self.ui_settings.value(
            prefix + "geometry"
        )

        columns = self.ui_settings.value(
            prefix + "columns"
        )

        splitter = self.ui_settings.value(
            prefix + "splitter"
        )

        if geometry:
            self.restoreGeometry(geometry)

        if columns:
            header.restoreState(columns)

        if splitter:
            self.splitter.restoreState(splitter)

        self.finished.connect(
            self.save_ui_state
        )

        self.catalog_timer = QTimer(self)

        self.catalog_timer.setInterval(100)

        self.catalog_timer.timeout.connect(
            self.poll_catalog
        )

        self.finished.connect(
            self.catalog_timer.stop
        )

        self.catalog_timer.start()

        result_queue = self.catalog_results

        def load_catalog():
            try:
                result = privacy_field_catalog()
            except Exception as error:
                result = (
                    (),
                    (str(error),),
                    {},
                )

            result_queue.put(result)

        threading.Thread(
            target=load_catalog,
            daemon=True,
        ).start()

        self.update_summary()

    def save_ui_state(self, *_unused):
        prefix = "privacyFieldPicker/"

        self.ui_settings.setValue(
            prefix + "geometry",
            self.saveGeometry(),
        )

        self.ui_settings.setValue(
            prefix + "columns",
            self.results.horizontalHeader().saveState(),
        )

        self.ui_settings.setValue(
            prefix + "splitter",
            self.splitter.saveState(),
        )

    def poll_catalog(self):
        try:
            catalog, errors, counts = (
                self.catalog_results.get_nowait()
            )
        except queue.Empty:
            return

        self.catalog_timer.stop()

        self.catalog_errors = errors

        self.catalog = tuple(
            (selector, label)
            for selector, label in catalog
            if selector.casefold() not in self.existing
        )

        self.model.replace_rows(self.catalog)

        groups = sorted({
            selector.split(":", 1)[0]
            for selector, label in self.catalog
        }, key=str.casefold)

        previous = self.group.blockSignals(True)

        try:
            self.group.clear()
            self.group.addItem("All groups", "")
            self.group.addItem("EXIF family", "family:exif")
            self.group.addItem("XMP family", "family:xmp")

            for group in groups:
                self.group.addItem(group, group)

        finally:
            self.group.blockSignals(previous)

        if errors:
            self.catalog_status.setText(
                f"{len(self.catalog):,} fields available. "
                "Some metadata catalogs could not be loaded."
            )
            self.details_button.show()

        else:
            self.catalog_status.setText(
                f"{len(self.catalog):,} metadata fields available."
            )

        self.details_button.setToolTip(
            "\n".join(
                f"{family}: {count:,} fields"
                for family, count in counts.items()
            )
        )

        self.update_filter()

    def show_catalog_details(self):
        QMessageBox.information(
            self,
            "Metadata catalog details",
            "\n\n".join(
                self.catalog_errors
            ) or "Catalog loaded successfully.",
        )

    def update_filter(self, *_unused):
        self.proxy.set_filters(
            self.search.text(),
            self.group.currentData() or "",
        )

        self.update_summary()

    def toggle_advanced(self, checked):
        self.advanced_button.setArrowType(
            Qt.DownArrow
            if checked
            else Qt.RightArrow
        )

        self.manual_widget.setVisible(checked)

    def set_field_selected(
        self,
        selector,
        label,
        checked,
    ):
        key = selector.casefold()

        if checked:
            if key in self.existing:
                return

            if (
                key not in self.selected
                and len(self.selected) >= self.remaining
            ):
                QMessageBox.information(
                    self,
                    "Additional field limit",
                    f"You may add {self.remaining} more fields.",
                )
                return

            self.selected[key] = (
                selector, label
            )

        else:
            self.selected.pop(key, None)

        self.refresh_selected()

    def refresh_selected(self):
        self.selected_list.clear()

        for selector, label in self.selected.values():
            item = QTreeWidgetItem([
                label,
                selector,
            ])

            item.setData(
                0, Qt.UserRole, selector.casefold()
            )

            self.selected_list.addTopLevelItem(item)

        self.model.refresh_checks()
        self.update_summary()

    def remove_selected(self):
        for item in self.selected_list.selectedItems():
            self.selected.pop(
                item.data(0, Qt.UserRole),
                None,
            )

        self.refresh_selected()

    def clear_selected(self):
        self.selected.clear()
        self.refresh_selected()

    def update_summary(self):
        self.summary.setText(
            f"{self.proxy.rowCount():,} matching fields"
            f"  ·  {len(self.selected)} selected"
            f"  ·  {self.remaining} available slots"
        )

        self.buttons.button(
            QDialogButtonBox.Ok
        ).setEnabled(bool(self.selected))

    def add_manual(self):
        selector = self.manual.text().strip()

        if not privacy_selectable_field(selector):
            QMessageBox.warning(
                self,
                "Invalid or protected metadata field",
                "Enter an individual qualified metadata "
                "tag that is not a protected image field.",
            )
            return

        key = selector.casefold()

        if key in self.existing:
            QMessageBox.information(
                self,
                "Field already included",
                "This field is already in the profile.",
            )
            return

        entry = next(
            (
                entry
                for entry in self.catalog
                if entry[0].casefold() == key
            ),
            None,
        )

        if entry is None:
            entry = (
                selector,
                selector.split(":", 1)[1],
            )

        self.set_field_selected(
            entry[0],
            entry[1],
            True,
        )

        self.manual.clear()

    def selected_fields(self):
        return [
            {
                "selector": selector,
                "label": label,
                "selected": True,
            }
            for selector, label in self.selected.values()
        ]


class MetadataPrivacyProfilesTab(QWidget):
    """Manage pending privacy policies without modifying images."""

    def __init__(self, values, parent=None):
        super().__init__(parent)

        self.loading = False

        self.document = decode_privacy_profiles(
            values.get(PRIVACY_PROFILE_KEY, "")
        )

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        profile_group = QGroupBox("Active profile")
        profile_layout = QVBoxLayout(profile_group)

        profile_row = QHBoxLayout()

        self.selector = QComboBox()

        self.selector.setAccessibleName(
            "Active metadata privacy profile"
        )

        profile_row.addWidget(self.selector, 1)

        actions = (
            (
                "list-add",
                "Create profile",
                self.create_profile,
                "create_button",
            ),
            (
                "edit-copy",
                "Duplicate profile",
                self.duplicate_profile,
                "duplicate_button",
            ),
            (
                "edit-rename",
                "Rename profile",
                self.rename_profile,
                "rename_button",
            ),
            (
                "edit-delete",
                "Delete profile",
                self.delete_profile,
                "delete_button",
            ),
        )

        for icon_name, label, callback, attribute in actions:
            button = QPushButton(
                QIcon.fromTheme(icon_name),
                "",
            )

            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(callback)

            setattr(self, attribute, button)
            profile_row.addWidget(button)

        profile_layout.addLayout(profile_row)

        self.profile_status = QLabel()
        self.profile_status.setWordWrap(True)

        profile_layout.addWidget(self.profile_status)

        strategy_form = QFormLayout()

        self.strategy = QComboBox()

        self.strategy.addItem(
            "Remove selected metadata",
            "selected",
        )

        self.strategy.addItem(
            "Remove all metadata except selected fields",
            "except",
        )

        self.strategy.setAccessibleName(
            "Metadata removal strategy"
        )

        self.strategy.setToolTip(
            "Remove selected metadata preserves unrelated fields. "
            "Remove all except selected fields specifies an "
            "explicit preservation policy."
        )

        strategy_form.addRow(
            "Removal strategy:",
            self.strategy,
        )

        profile_layout.addLayout(strategy_form)

        self.strategy.currentIndexChanged.connect(
            self.change_strategy
        )

        layout.addWidget(profile_group)

        self.removal_group = QGroupBox("Remove metadata")
        removal_layout = QVBoxLayout(self.removal_group)

        self.fields = {}

        fields_container = QWidget(self)
        fields_container.hide()

        fields_layout = QVBoxLayout(fields_container)

        fields_layout.setContentsMargins(0, 0, 0, 0)
        fields_layout.setSpacing(3)

        tooltips = {
            "copyright": "Copyright notice and ownership statements.",
            "creator": "Creator, photographer or artist names.",
            "licensing": "Usage terms, licenses and rights URLs.",
            "credit": "Credit lines and attribution information.",
            "title": "Embedded image title.",
            "caption": "Embedded image captions and descriptions.",
            "keywords": "Embedded keywords and subject tags.",
            "contact": "Creator email, telephone and postal contact information.",
            "gps": (
                "Recognized embedded GPS coordinates. "
                "Other location clues may remain."
            ),
            "equipment": (
                "Recognized camera, camera body and lens "
                "serial numbers and equipment identifiers."
            ),
            "ai": (
                "Recognized AI-generation metadata. "
                "Signed Content Credentials and proprietary "
                "generator metadata may remain."
            ),
            "camera": (
                "Camera model, lens and exposure information."
            ),
            "dates": (
                "Embedded image capture dates. "
                "This does not select filesystem timestamp changes."
            ),
            "description": (
                "Embedded captions, descriptions and keywords."
            ),
            "rights": (
                "Embedded copyright, creator and usage rights information."
            ),
        }

        for key, label in PRIVACY_FIELDS:
            control = QCheckBox(label)
            control.setAccessibleName(label)
            control.setToolTip(tooltips[key])

            control.toggled.connect(self.update_fields)

            self.fields[key] = control
            fields_layout.addWidget(control)

        self.profile_fields = QTreeWidget()

        self.profile_fields.setHeaderLabels(
            ["Metadata field", "Group / tag"]
        )

        self.profile_fields.setRootIsDecorated(False)
        self.profile_fields.setAlternatingRowColors(True)

        self.profile_fields.setSelectionMode(
            QAbstractItemView.ExtendedSelection
        )

        self.profile_fields.setUniformRowHeights(True)

        self.profile_fields.header().setSectionResizeMode(
            0, QHeaderView.Stretch
        )

        self.profile_fields.header().setSectionResizeMode(
            1, QHeaderView.Interactive
        )

        self.profile_fields.setColumnWidth(1, 220)

        self.profile_fields.setMinimumHeight(200)

        removal_layout.addWidget(
            self.profile_fields, 1
        )

        self.profile_fields.itemChanged.connect(
            self.update_unified_fields
        )

        field_buttons = QHBoxLayout()

        self.add_fields_button = QPushButton(
            QIcon.fromTheme("list-add"),
            "Add fields…",
        )

        self.remove_fields_button = QPushButton(
            QIcon.fromTheme("list-remove"),
            "Remove fields",
        )

        self.add_fields_button.clicked.connect(
            self.add_additional_fields
        )

        self.remove_fields_button.clicked.connect(
            self.remove_additional_fields
        )

        self.profile_fields.itemSelectionChanged.connect(
            self.update_additional_buttons
        )

        field_buttons.addWidget(self.add_fields_button)
        field_buttons.addWidget(self.remove_fields_button)

        self.select_all_button = QPushButton("Select all")
        self.clear_all_button = QPushButton("Clear all")

        self.select_all_button.clicked.connect(
            lambda: self.set_all_fields(True)
        )

        self.clear_all_button.clicked.connect(
            lambda: self.set_all_fields(False)
        )

        field_buttons.addWidget(self.select_all_button)
        field_buttons.addWidget(self.clear_all_button)
        field_buttons.addStretch()

        removal_layout.addLayout(field_buttons)

        layout.addWidget(self.removal_group, 1)

        protection_note = QLabel(
            "Protected: ICC color profiles and image orientation. "
            "Original images and sidecars remain unchanged."
        )

        protection_note.setWordWrap(True)

        layout.addWidget(protection_note)

        pending_note = QLabel(
            "Profiles are not yet applied to operations. "
            "Field support depends on the image format."
        )

        pending_note.setWordWrap(True)
        layout.addWidget(pending_note)

        # Reuse Settings' existing textChanged dirty-state
        # infrastructure, as the copyright profile editor does.
        self.state = QLineEdit(self)
        self.state.setMaxLength(PRIVACY_DOCUMENT_LIMIT)
        self.state.hide()

        self.selector.currentIndexChanged.connect(
            self.select_profile
        )

        self.load_document(self.document)

    def serialized(self):
        return encode_privacy_profiles(self.document)

    def publish_state(self):
        self.state.setText(self.serialized())

    def load_document(self, document):
        normalized = validate_privacy_profiles(document)

        # Enforce the serialized size limit before touching
        # any existing widget state.
        encode_privacy_profiles(normalized)

        self.loading = True

        previous = self.selector.blockSignals(True)

        try:
            self.document = normalized
            self.selector.clear()

            for name, strategy, fields in PRIVACY_BUILTINS:
                self.selector.addItem(name, name)

            for profile in self.document["profiles"]:
                name = profile["name"]
                self.selector.addItem(name, name)

            index = self.selector.findData(
                self.document["active"]
            )

            if index < 0:
                raise ValueError(
                    "Unable to select the active privacy profile."
                )

            self.selector.setCurrentIndex(index)

            self.show_profile()

        finally:
            self.selector.blockSignals(previous)
            self.loading = False

        self.publish_state()

    def show_profile(self):
        name = self.document["active"]

        builtin = privacy_profile_is_builtin(name)

        strategy, selected_fields = privacy_profile_policy(
            self.document,
            name,
        )

        fields = set(selected_fields)

        previous = self.strategy.blockSignals(True)

        try:
            self.strategy.setCurrentIndex(
                self.strategy.findData(strategy)
            )

            self.strategy.setEnabled(not builtin)

        finally:
            self.strategy.blockSignals(previous)

        self.removal_group.setTitle(
            "Keep selected metadata"
            if strategy == "except"
            else "Remove selected metadata"
        )

        self.select_all_button.setEnabled(not builtin)
        self.clear_all_button.setEnabled(not builtin)

        self.add_fields_button.setEnabled(not builtin)

        for key, control in self.fields.items():
            previous = control.blockSignals(True)

            try:
                control.setChecked(key in fields)
                control.setEnabled(not builtin)

            finally:
                control.blockSignals(previous)

        self.refresh_additional_fields()

        available = (
            len(self.document["profiles"])
            < PRIVACY_PROFILE_LIMIT
        )

        self.create_button.setEnabled(available)
        self.duplicate_button.setEnabled(available)
        self.rename_button.setEnabled(not builtin)
        self.delete_button.setEnabled(not builtin)

        if builtin:
            text = (
                "Built-in profile. Duplicate it to customize "
                "its settings."
            )
        else:
            text = "Custom profile."

        self.profile_status.setText(text)

    def select_profile(self, *_unused):
        if self.loading:
            return

        name = self.selector.currentData()

        if not isinstance(name, str):
            return

        self.document["active"] = name

        self.show_profile()
        self.publish_state()

    def update_fields(self, *_unused):
        if self.loading:
            return

        name = self.document["active"]

        if privacy_profile_is_builtin(name):
            return

        for profile in self.document["profiles"]:
            if profile["name"] == name:
                profile["fields"] = [
                    key
                    for key, label in PRIVACY_FIELDS
                    if self.fields[key].isChecked()
                ]

                self.publish_state()
                return

    def active_custom_profile(self):
        active = self.document["active"]

        return next(
            (
                profile
                for profile in self.document["profiles"]
                if profile["name"] == active
            ),
            None,
        )

    def refresh_additional_fields(self):
        profile = self.active_custom_profile()

        builtin = profile is None

        entries = (
            profile.get("additional_fields", [])
            if profile is not None
            else []
        )

        previous = self.profile_fields.blockSignals(True)

        try:
            self.profile_fields.clear()

            for key, label in PRIVACY_FIELDS:
                item = QTreeWidgetItem([
                    label,
                    "Standard category",
                ])

                item.setData(
                    0, Qt.UserRole, ("standard", key)
                )

                item.setFlags(
                    item.flags() | Qt.ItemIsUserCheckable
                )

                if builtin:
                    item.setFlags(
                        item.flags()
                        & ~Qt.ItemIsUserCheckable
                    )

                item.setCheckState(
                    0,
                    Qt.Checked
                    if self.fields[key].isChecked()
                    else Qt.Unchecked,
                )

                item.setToolTip(
                    0,
                    self.fields[key].toolTip(),
                )

                self.profile_fields.addTopLevelItem(item)

            for entry in entries:
                item = QTreeWidgetItem([
                    entry["label"],
                    entry["selector"],
                ])

                item.setData(
                    0,
                    Qt.UserRole,
                    ("additional", entry["selector"]),
                )

                item.setFlags(
                    item.flags() | Qt.ItemIsUserCheckable
                )

                item.setCheckState(
                    0,
                    Qt.Checked
                    if entry["selected"]
                    else Qt.Unchecked,
                )

                item.setToolTip(
                    1, entry["selector"]
                )

                self.profile_fields.addTopLevelItem(item)

        finally:
            self.profile_fields.blockSignals(previous)

        self.update_additional_buttons()

    def update_additional_buttons(self):
        custom = self.active_custom_profile() is not None

        removable = any(
            item.data(0, Qt.UserRole)[0] == "additional"
            for item in self.profile_fields.selectedItems()
        )

        self.remove_fields_button.setEnabled(
            custom and removable
        )

    def update_unified_fields(self, item, column):
        if self.loading or column != 0:
            return

        profile = self.active_custom_profile()

        if profile is None:
            return

        kind, key = item.data(
            0, Qt.UserRole
        )

        checked = (
            item.checkState(0) == Qt.Checked
        )

        if kind == "standard":
            control = self.fields[key]

            previous = control.blockSignals(True)

            try:
                control.setChecked(checked)

            finally:
                control.blockSignals(previous)

            self.update_fields()

        else:
            for entry in profile.get(
                "additional_fields", []
            ):
                if entry["selector"] == key:
                    entry["selected"] = checked
                    break

            self.publish_state()

    def add_additional_fields(self):
        profile = self.active_custom_profile()

        if profile is None:
            return

        existing = profile.get(
            "additional_fields", []
        )

        if len(existing) >= PRIVACY_ADDITIONAL_FIELD_LIMIT:
            QMessageBox.information(
                self,
                "Additional field limit",
                f"Each custom profile may contain up to "
                f"{PRIVACY_ADDITIONAL_FIELD_LIMIT} additional fields.",
            )
            return

        picker = PrivacyFieldPicker(
            [
                entry["selector"]
                for entry in existing
            ],
            self,
        )

        if picker.exec() != QDialog.Accepted:
            return

        additions = picker.selected_fields()

        document = decode_privacy_profiles(
            self.serialized()
        )

        active = document["active"]

        target = next(
            profile for profile in document["profiles"]
            if profile["name"] == active
        )

        target.setdefault(
            "additional_fields", []
        ).extend(additions)

        # Validate the complete document before modifying
        # the original pending profile.
        self.try_load_document(document)

    def remove_additional_fields(self):
        profile = self.active_custom_profile()

        if profile is None:
            return

        selected = {
            item.data(0, Qt.UserRole)[1]
            for item in self.profile_fields.selectedItems()
            if item.data(0, Qt.UserRole)[0] == "additional"
        }

        if not selected:
            return

        document = decode_privacy_profiles(
            self.serialized()
        )

        target = next(
            profile for profile in document["profiles"]
            if profile["name"] == document["active"]
        )

        target["additional_fields"] = [
            entry
            for entry in target.get(
                "additional_fields", []
            )
            if entry["selector"] not in selected
        ]

        self.try_load_document(document)

    def change_strategy(self, *_unused):
        if self.loading:
            return

        active = self.document["active"]

        if privacy_profile_is_builtin(active):
            return

        strategy = self.strategy.currentData()

        if strategy not in ("selected", "except"):
            return

        for profile in self.document["profiles"]:
            if profile["name"] != active:
                continue

            if strategy == profile["strategy"]:
                return

            profile["strategy"] = strategy

            # Do not silently reinterpret checked removal
            # fields as preservation exceptions.
            profile["fields"] = (
                list(PRIVACY_PRESERVATION_DEFAULTS)
                if strategy == "except"
                else []
            )

            for entry in profile.get(
                "additional_fields", []
            ):
                entry["selected"] = False

            self.show_profile()
            self.publish_state()
            return

    def set_all_fields(self, checked):
        active = self.document["active"]

        if privacy_profile_is_builtin(active):
            return

        for profile in self.document["profiles"]:
            if profile["name"] != active:
                continue

            profile["fields"] = (
                [key for key, label in PRIVACY_FIELDS]
                if checked
                else []
            )

            for entry in profile.get(
                "additional_fields", []
            ):
                entry["selected"] = checked

            self.show_profile()
            self.publish_state()
            return

    def unique_suggestion(self, base):
        used = {
            name.casefold()
            for name, strategy, fields in PRIVACY_BUILTINS
        }

        used.update(
            profile["name"].casefold()
            for profile in self.document["profiles"]
        )

        base = base[:80].strip()

        if base.casefold() not in used:
            return base

        for index in range(2, PRIVACY_PROFILE_LIMIT + 3):
            suffix = " " + str(index)

            candidate = (
                base[:80 - len(suffix)].rstrip()
                + suffix
            )

            if candidate.casefold() not in used:
                return candidate

        raise ValueError("Unable to generate a unique profile name.")

    def request_name(self, title, suggestion, exclude=None):
        used = {
            name.casefold()
            for name, strategy, fields in PRIVACY_BUILTINS
        }

        used.update(
            profile["name"].casefold()
            for profile in self.document["profiles"]
            if profile["name"] != exclude
        )

        name, accepted = QInputDialog.getText(
            self,
            title,
            "Profile name:",
            QLineEdit.Normal,
            suggestion,
        )

        if not accepted:
            return None

        name = name.strip()

        if (
            not valid_privacy_profile_name(name)
            or name.casefold() in used
        ):
            QMessageBox.warning(
                self,
                "Invalid profile name",
                "Use a unique profile name of 1 to 80 characters.",
            )

            return None

        return name

    def try_load_document(self, document):
        try:
            self.load_document(document)
            return True

        except (ValueError, TypeError) as error:
            QMessageBox.warning(
                self,
                "Unable to change privacy profiles",
                str(error),
            )

            return False

    def add_profile(
        self,
        name,
        fields,
        strategy="selected",
        additional_fields=(),
    ):
        if len(self.document["profiles"]) >= PRIVACY_PROFILE_LIMIT:
            return

        document = decode_privacy_profiles(
            self.serialized()
        )

        document["profiles"].append({
            "name": name,
            "strategy": strategy,
            "fields": list(fields),
            "additional_fields": [
                dict(entry)
                for entry in additional_fields
            ],
        })

        document["active"] = name

        self.try_load_document(document)

    def create_profile(self):
        name = self.request_name(
            "Create privacy profile",
            self.unique_suggestion("Custom profile"),
        )

        if name is not None:
            self.add_profile(name, ())

    def duplicate_profile(self):
        active = self.document["active"]

        name = self.request_name(
            "Duplicate privacy profile",
            self.unique_suggestion(active + " copy"),
        )

        if name is not None:
            strategy, fields = privacy_profile_policy(
                self.document,
                active,
            )

            original_profile = self.active_custom_profile()

            self.add_profile(
                name,
                fields,
                strategy,
                additional_fields=(
                    original_profile.get(
                        "additional_fields", []
                    )
                    if original_profile is not None
                    else ()
                ),
            )

    def rename_profile(self):
        active = self.document["active"]

        if privacy_profile_is_builtin(active):
            return

        name = self.request_name(
            "Rename privacy profile",
            active,
            exclude=active,
        )

        if name is None or name == active:
            return

        document = decode_privacy_profiles(
            self.serialized()
        )

        for profile in document["profiles"]:
            if profile["name"] == active:
                profile["name"] = name
                break

        document["active"] = name

        self.try_load_document(document)

    def delete_profile(self):
        active = self.document["active"]

        if privacy_profile_is_builtin(active):
            return

        confirmation = QMessageBox.question(
            self,
            "Delete privacy profile",
            "Delete the custom privacy profile?\n\n" + active,
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )

        if confirmation != QMessageBox.Yes:
            return

        document = decode_privacy_profiles(
            self.serialized()
        )

        document["profiles"] = [
            profile
            for profile in document["profiles"]
            if profile["name"] != active
        ]

        document["active"] = "Preserve metadata"

        self.try_load_document(document)

    def restore_defaults(self):
        if self.document["profiles"]:
            confirmation = QMessageBox.question(
                self,
                "Restore metadata privacy defaults",
                "Remove all custom privacy profiles and "
                "select Preserve metadata?\n\n"
                "Changes are not saved until you click Apply or OK.",
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )

            if confirmation != QMessageBox.Yes:
                return

        self.load_document(default_privacy_profiles())


class ConfigurationRestorationTab(QWidget):
    """Manage checkpoints without directly writing active preferences."""

    def __init__(
        self,
        configuration,
        preferences,
        parent=None,
    ):
        super().__init__(parent)

        self.configuration = Path(configuration)
        self.preferences = preferences

        self.checkpoints = ConfigurationCheckpoints(
            self.configuration
        )

        self.documents = {}
        self.preview_restore = None

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        layout.addWidget(settings_page_heading(
            "Configuration Backup/Restore",
            "Create and restore configuration checkpoints.",
        ))

        actions = QHBoxLayout()

        self.reset_button = QPushButton(
            QIcon.fromTheme("edit-undo"),
            "Reset all…",
        )

        self.reset_button.setToolTip(
            "Preview restoring all supported preferences "
            "to their defaults"
        )

        self.create_button = QPushButton(
            QIcon.fromTheme("bookmark-new"),
            "Create checkpoint…",
        )

        self.import_button = QPushButton(
            QIcon.fromTheme("document-import"),
            "Import…",
        )

        self.refresh_button = QPushButton(
            QIcon.fromTheme("view-refresh"),
            "",
        )

        self.refresh_button.setToolTip(
            "Refresh checkpoint history"
        )

        self.refresh_button.setAccessibleName(
            "Refresh checkpoint history"
        )

        actions.addWidget(self.create_button)
        actions.addWidget(self.import_button)
        actions.addWidget(self.reset_button)
        actions.addStretch()
        actions.addWidget(self.refresh_button)

        layout.addLayout(actions)

        self.history = QTreeWidget()
        self.history.setAccessibleName(
            "Configuration checkpoint history"
        )
        self.history.setHeaderLabels((
            "Checkpoint",
            "Created",
            "Type",
        ))

        self.history.setRootIsDecorated(False)
        self.history.setAlternatingRowColors(True)
        self.history.setUniformRowHeights(True)
        self.history.setMaximumWidth(1000)
        self.history.setSelectionMode(
            QAbstractItemView.SingleSelection
        )
        self.history.setSelectionBehavior(
            QAbstractItemView.SelectRows
        )

        header = self.history.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(72)

        header.setSectionResizeMode(
            0, QHeaderView.Stretch
        )
        header.setSectionResizeMode(
            1, QHeaderView.ResizeToContents
        )
        header.setSectionResizeMode(
            2, QHeaderView.ResizeToContents
        )

        history_row = QHBoxLayout()
        history_row.setContentsMargins(0, 0, 0, 0)
        history_row.addWidget(self.history, 1)
        history_row.addStretch(0)

        layout.addLayout(history_row, 1)

        row = QHBoxLayout()

        self.restore_button = QPushButton(
            QIcon.fromTheme("document-revert"),
            "Restore…",
        )

        self.restore_button.setToolTip(
            "Preview configuration changes before restoration"
        )

        self.details_button = QPushButton(
            QIcon.fromTheme("document-properties"),
            "Details…",
        )

        self.rename_button = QPushButton(
            QIcon.fromTheme("edit-rename"),
            "Rename…",
        )

        self.export_button = QPushButton(
            QIcon.fromTheme("document-export"),
            "Export…",
        )

        self.delete_button = QPushButton(
            QIcon.fromTheme("edit-delete"),
            "Delete…",
        )

        for button in (
            self.restore_button,
            self.details_button,
            self.rename_button,
            self.export_button,
            self.delete_button,
        ):
            row.addWidget(button)

        row.addStretch()
        layout.addLayout(row)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setAccessibleName(
            "Configuration checkpoint status"
        )
        layout.addWidget(self.status)

        automatic = QGroupBox("Automatic checkpoints")
        automatic.setMaximumWidth(1000)

        automatic_layout = QVBoxLayout(automatic)
        automatic_layout.setSpacing(6)

        automatic_note = QLabel(
            "Create a recovery checkpoint before saving preferences."
        )
        automatic_note.setWordWrap(True)
        automatic_layout.addWidget(automatic_note)

        retention_row = QHBoxLayout()

        retention_label = QLabel("Keep latest:")

        self.retention = QComboBox()
        self.retention.setAccessibleName(
            "Automatic checkpoint retention"
        )

        for count in (5, 10, 20, 50, 100):
            self.retention.addItem(
                str(count),
                str(count),
            )

        retention_index = self.retention.findData(
            DEFAULTS["KIM_CHECKPOINT_RETENTION"]
        )

        self.retention.setCurrentIndex(retention_index)
        self.retention.setMaximumWidth(120)

        retention_row.addWidget(retention_label)
        retention_row.addWidget(self.retention)
        retention_row.addStretch()

        automatic_layout.addLayout(retention_row)

        protection_note = QLabel(
            "Manual and recovery checkpoints are kept "
            "until explicitly deleted."
        )
        protection_note.setWordWrap(True)

        automatic_layout.addWidget(protection_note)

        self.cleanup_button = QPushButton(
            QIcon.fromTheme("edit-clear"),
            "Clean up…",
        )

        self.cleanup_button.setToolTip(
            "Remove older automatic checkpoints using "
            "the currently saved retention preference."
        )

        retention_row.addWidget(self.cleanup_button)

        self.cleanup_button.clicked.connect(
            self.cleanup_checkpoints
        )

        layout.addWidget(automatic)

        self.create_button.clicked.connect(
            self.create_checkpoint
        )
        self.import_button.clicked.connect(
            self.import_checkpoint
        )
        self.refresh_button.clicked.connect(
            self.refresh
        )
        self.restore_button.clicked.connect(
            self.open_restore
        )
        self.rename_button.clicked.connect(
            self.rename_checkpoint
        )
        self.details_button.clicked.connect(
            self.show_checkpoint_details
        )
        self.export_button.clicked.connect(
            self.export_checkpoint
        )
        self.delete_button.clicked.connect(
            self.delete_checkpoint
        )

        self.history.itemSelectionChanged.connect(
            self.update_actions
        )

        self.history.itemDoubleClicked.connect(
            self.preview_double_click
        )

        self.history.setContextMenuPolicy(
            Qt.CustomContextMenu
        )

        self.history.customContextMenuRequested.connect(
            self.open_context_menu
        )

        self.update_actions()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def report_error(self, title, error):
        QMessageBox.critical(
            self,
            title,
            str(error),
        )

    def selection(self):
        item = self.history.currentItem()

        if item is None:
            return None

        filename = item.data(0, Qt.UserRole)

        return self.documents.get(filename)


    def preview_double_click(self, item, column):
        if self.selection() is not None:
            self.open_restore()

    def open_context_menu(self, position):
        from PySide6.QtWidgets import QMenu

        item = self.history.itemAt(position)

        if item is None:
            return

        self.history.setCurrentItem(item)

        menu = QMenu(self.history)

        if self.selection() is None:
            reason = item.toolTip(0)

            action = menu.addAction("Show problem…")

            action.triggered.connect(
                lambda: QMessageBox.warning(
                    self,
                    "Invalid or incompatible checkpoint",
                    reason,
                )
            )

        else:
            for button in (
                self.restore_button,
                self.details_button,
                self.rename_button,
                self.export_button,
            ):
                action = menu.addAction(
                    button.icon(),
                    button.text(),
                )

                action.setEnabled(
                    button.isEnabled()
                )

                action.triggered.connect(
                    button.click
                )

            menu.addSeparator()

            action = menu.addAction(
                self.delete_button.icon(),
                self.delete_button.text(),
            )

            action.setEnabled(
                self.delete_button.isEnabled()
            )

            action.triggered.connect(
                self.delete_button.click
            )

        menu.exec(
            self.history.viewport().mapToGlobal(position)
        )

    def verified_selection(self):
        selected = self.selection()

        if selected is None:
            raise ValueError(
                "Select a configuration checkpoint first."
            )

        path, original = selected

        self.checkpoints.ensure_directory()

        if path.parent != self.checkpoints.root:
            raise ValueError(
                "Unexpected checkpoint location."
            )

        current = self.checkpoints.read(path)

        if current != original:
            raise ValueError(
                "The selected checkpoint changed. "
                "Refresh the checkpoint history."
            )

        return path, current

    def update_actions(self):
        # Read only this widget's own state. Do not access the
        # containing Settings dialog during widget destruction.
        selected = self.selection() is not None

        for button in (
            self.restore_button,
            self.details_button,
            self.rename_button,
            self.export_button,
            self.delete_button,
        ):
            button.setEnabled(selected)


    def refresh(self):
        from PySide6.QtCore import QSize

        try:
            selected = self.history.currentItem()

            previous_name = (
                selected.data(0, Qt.UserRole)
                if selected is not None
                else None
            )

            valid, invalid = self.checkpoints.inventory()

            self.documents = {
                path.name: (path, document)
                for path, document in valid
            }

            restored_selection = None

            icons = {
                "manual": "bookmark-new",
                "automatic": "document-save",
                "pre-restoration": "document-revert",
                "pre-migration": "document-revert",
            }

            row_height = (
                self.history.fontMetrics().height() + 12
            )

            previous = self.history.blockSignals(True)

            try:
                self.history.clear()

                for path, document in valid:
                    payload = document["payload"]

                    item = QTreeWidgetItem((
                        checkpoint_label(payload),
                        checkpoint_local_time(payload),
                        checkpoint_kind_label(payload["kind"]),
                    ))

                    item.setData(
                        0, Qt.UserRole, path.name
                    )

                    item.setIcon(
                        0,
                        QIcon.fromTheme(
                            icons.get(
                                payload["kind"],
                                "document-properties",
                            )
                        ),
                    )

                    item.setSizeHint(
                        0, QSize(0, row_height)
                    )

                    item.setToolTip(
                        0, checkpoint_label(payload)
                    )

                    self.history.addTopLevelItem(item)

                    if path.name == previous_name:
                        restored_selection = item

                for path, error in invalid:
                    item = QTreeWidgetItem((
                        path.name,
                        "",
                        "Unavailable",
                    ))

                    item.setIcon(
                        0,
                        QIcon.fromTheme("dialog-warning"),
                    )

                    item.setData(
                        0, Qt.UserRole, path.name
                    )

                    item.setToolTip(
                        0, str(error)
                    )

                    item.setToolTip(
                        2,
                        "Invalid, incompatible or unreadable checkpoint",
                    )

                    item.setSizeHint(
                        0, QSize(0, row_height)
                    )

                    self.history.addTopLevelItem(item)

                    if path.name == previous_name:
                        restored_selection = item

            finally:
                self.history.blockSignals(previous)

            if restored_selection is not None:
                self.history.setCurrentItem(
                    restored_selection
                )

            elif self.history.topLevelItemCount():
                self.history.setCurrentItem(
                    self.history.topLevelItem(0)
                )

            ordinary = sum(
                document["payload"]["kind"] == "automatic"
                for path, document in valid
            )

            manual = sum(
                document["payload"]["kind"] == "manual"
                for path, document in valid
            )

            recovery = len(valid) - ordinary - manual

            measured_bytes = 0

            for checkpoint_path, document in valid:
                try:
                    info = checkpoint_path.lstat()

                    if stat.S_ISREG(info.st_mode):
                        measured_bytes += info.st_size

                except OSError:
                    continue

            if measured_bytes >= 1024 * 1024:
                storage = (
                    f"{measured_bytes / (1024 * 1024):.2f} MiB"
                )

            elif measured_bytes >= 1024:
                storage = (
                    f"{measured_bytes / 1024:.1f} KiB"
                )

            else:
                storage = f"{measured_bytes} bytes"

            parts = [
                f"{count} {name}"
                for count, name in (
                    (ordinary, "automatic"),
                    (manual, "manual"),
                    (recovery, "recovery"),
                    (len(invalid), "unavailable"),
                )
                if count
            ]

            total = len(valid) + len(invalid)

            if total:
                message = (
                    f"{total} checkpoint"
                    + ("" if total == 1 else "s")
                    + " (" + ", ".join(parts) + ")"
                    + " · " + storage
                )
            else:
                message = "No configuration checkpoints."

            self.status.setText(message)

            self.status.setToolTip(
                "Storage usage includes validated checkpoints only. "
                "Unavailable checkpoints are not modified."
            )

            persisted = load_settings(
                self.configuration
            )

            retention = int(
                persisted["KIM_CHECKPOINT_RETENTION"]
            )

            self.cleanup_button.setEnabled(
                ordinary > retention
            )

            self.update_actions()

        except (
            OSError,
            ValueError,
            RuntimeError,
        ) as error:
            self.documents = {}

            self.status.setText(
                "Checkpoint history unavailable: "
                + str(error)
            )

            self.cleanup_button.setEnabled(False)
            self.update_actions()

    def create_checkpoint(self):
        from PySide6.QtCore import QDate

        window = QDialog(self)
        window.setWindowTitle(
            "KIMng - Create configuration checkpoint"
        )
        window.resize(490, 460)

        layout = QVBoxLayout(window)

        layout.addWidget(settings_page_heading(
            "Create checkpoint",
            "Choose which saved preferences to include.",
        ))

        form = QFormLayout()

        description = QLineEdit(
            "Configuration checkpoint "
            + QLocale.system().toString(
                QDate.currentDate(),
                QLocale.ShortFormat,
            )
        )

        description.setMaxLength(200)
        description.setAccessibleName(
            "Checkpoint description"
        )

        form.addRow("Description:", description)
        layout.addLayout(form)

        group = QGroupBox("Configuration categories")
        categories_layout = QVBoxLayout(group)

        choices = {}

        for name in (
            *checkpoint_general_categories(),
            "Metadata reading preferences",
            "Metadata overview fields",
        ):
            choice = QCheckBox(name)
            choice.setChecked(True)

            choices[name] = choice
            categories_layout.addWidget(choice)

        selection_row = QHBoxLayout()

        select_all = QPushButton("Select all")
        select_none = QPushButton("Clear selection")

        selection_row.addWidget(select_all)
        selection_row.addWidget(select_none)
        selection_row.addStretch()

        categories_layout.addLayout(selection_row)

        layout.addWidget(group)

        note = QLabel(
            "Checkpoints contain saved preferences only. "
            "Unapplied changes, recipes, images and caches "
            "are not included."
        )

        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch()

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok
            | QDialogButtonBox.Cancel
        )

        style_button_box(buttons)

        create = buttons.button(QDialogButtonBox.Ok)
        create.setText("Create checkpoint")

        def update_create(*_unused):
            create.setEnabled(
                bool(description.text().strip())
                and any(
                    choice.isChecked()
                    for choice in choices.values()
                )
            )

        def select_categories(checked):
            for choice in choices.values():
                choice.setChecked(checked)

        select_all.clicked.connect(
            lambda: select_categories(True)
        )

        select_none.clicked.connect(
            lambda: select_categories(False)
        )

        for choice in choices.values():
            choice.toggled.connect(update_create)

        description.textChanged.connect(update_create)

        buttons.accepted.connect(window.accept)
        buttons.rejected.connect(window.reject)

        layout.addWidget(buttons)
        update_create()

        if window.exec() != QDialog.Accepted:
            return

        selected = {
            name
            for name, choice in choices.items()
            if choice.isChecked()
        }

        lock = None

        try:
            lock = settings_lock(self.configuration)

            general = settings_snapshot(
                self.configuration
            )

            metadata = metadata_store_snapshot(
                self.preferences
            )

            overview = overview_store_snapshot(
                self.preferences
            )

            document = self.checkpoints.capture(
                general,
                metadata,
                description.text().strip(),
                kind="manual",
                overview_snapshot=overview,
                selected_categories=selected,
            )

            if settings_snapshot(
                self.configuration
            ) != general:
                raise ValueError(
                    "General preferences changed during "
                    "checkpoint creation."
                )

            if metadata_store_snapshot(
                self.preferences
            ) != metadata:
                raise ValueError(
                    "Metadata preferences changed during "
                    "checkpoint creation."
                )

            if overview_store_snapshot(
                self.preferences
            ) != overview:
                raise ValueError(
                    "Metadata overview fields changed during "
                    "checkpoint creation."
                )

            self.checkpoints.write(document)

        except (OSError, ValueError, RuntimeError, TypeError) as error:
            self.report_error(
                "Unable to create checkpoint",
                error,
            )
            return

        finally:
            if lock is not None:
                lock.unlock()

        self.refresh()

        self.status.setText(
            "Checkpoint created from selected saved preferences."
        )

    def import_checkpoint(self):
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Import configuration checkpoint",
            "",
            "KIMng configuration checkpoints (*.json);;All files (*)",
        )

        if not filename:
            return

        lock = None

        try:
            document = self.checkpoints.read(
                filename,
                private=False,
            )

            payload = dict(document["payload"])

            # Imported checkpoints are explicitly retained.
            # They must not be removed by automatic retention.
            payload["kind"] = "manual"

            document = checkpoint_document(payload)

            lock = settings_lock(self.configuration)

            self.checkpoints.write(document)

        except (
            OSError,
            ValueError,
            RuntimeError,
            TypeError,
            RecursionError,
        ) as error:
            self.report_error(
                "Unable to import checkpoint",
                error,
            )
            return

        finally:
            if lock is not None:
                lock.unlock()

        self.refresh()

        self.status.setText(
            "Checkpoint imported. Active preferences are unchanged."
        )

    def export_checkpoint(self):
        try:
            path, document = self.verified_selection()

            filename, _ = QFileDialog.getSaveFileName(
                self,
                "Export configuration checkpoint",
                str(Path.home() / (
                    "kimng-" + path.name
                )),
                "KIMng configuration checkpoints (*.json)",
            )

            if not filename:
                return

            destination = Path(filename)

            if destination.suffix.lower() != ".json":
                destination = destination.with_name(
                    destination.name + ".json"
                )

            # Exports are separate files. Existing targets
            # are never overwritten, even after a collision.
            export_checkpoint_document(
                document,
                destination,
            )

            self.status.setText(
                "Configuration checkpoint exported."
            )

        except (
            OSError,
            ValueError,
            RuntimeError,
        ) as error:
            self.report_error(
                "Unable to export checkpoint",
                error,
            )

    def rename_checkpoint(self):
        lock = None

        try:
            path, document = self.verified_selection()

            description, accepted = QInputDialog.getText(
                self,
                "Rename configuration checkpoint",
                "Description:",
                text=checkpoint_label(
                    document["payload"]
                ),
            )

            if not accepted:
                return

            description = (
                self.checkpoints.validate_description(
                    description.strip()
                )
            )

            lock = settings_lock(self.configuration)

            current = self.checkpoints.read(path)

            if current != document:
                raise ValueError(
                    "Checkpoint changed before renaming."
                )

            payload = dict(current["payload"])
            payload["description"] = description

            replacement = checkpoint_document(payload)

            # Preserve the original checkpoint filename and type.
            encoded = (
                json.dumps(
                    replacement,
                    indent=2,
                    sort_keys=True,
                    ensure_ascii=False,
                    allow_nan=False,
                )
                + "\n"
            ).encode("utf-8")

            if len(encoded) > CHECKPOINT_LIMIT:
                raise ValueError(
                    "Renamed checkpoint exceeds its size limit."
                )

            fd, temporary = tempfile.mkstemp(
                prefix=".checkpoint-rename-",
                dir=self.checkpoints.root,
            )

            try:
                with os.fdopen(fd, "wb") as stream:
                    os.fchmod(stream.fileno(), 0o600)
                    stream.write(encoded)
                    stream.flush()
                    os.fsync(stream.fileno())

                if self.checkpoints.read(path) != current:
                    raise ValueError(
                        "Checkpoint changed before publication."
                    )

                os.replace(temporary, path)

            finally:
                Path(temporary).unlink(missing_ok=True)

        except (OSError, ValueError, RuntimeError) as error:
            self.report_error(
                "Unable to rename checkpoint",
                error,
            )
            return

        finally:
            if lock is not None:
                lock.unlock()

        self.refresh()

    def delete_checkpoint(self):
        lock = None

        try:
            path, document = self.verified_selection()

            result = QMessageBox.question(
                self,
                "Delete configuration checkpoint",
                "Permanently delete this checkpoint?\n\n"
                + checkpoint_label(document["payload"]),
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )

            if result != QMessageBox.Yes:
                return

            lock = settings_lock(self.configuration)

            if self.checkpoints.read(path) != document:
                raise ValueError(
                    "Checkpoint changed before deletion."
                )

            path.unlink()

        except (OSError, ValueError, RuntimeError) as error:
            self.report_error(
                "Unable to delete checkpoint",
                error,
            )
            return

        finally:
            if lock is not None:
                lock.unlock()

        self.refresh()


    def show_checkpoint_details(self):
        try:
            path, document = self.verified_selection()
            payload = ConfigurationCheckpoints.validate(
                document
            )

            general = payload["general"]
            metadata = payload["metadata"]

            categories = [
                (
                    "General",
                    any(
                        key in general
                        for key in checkpoint_general_categories()["General"]
                    ),
                ),
                (
                    "After Report and notifications",
                    any(
                        key.startswith((
                            "KIM_COMPLETION_",
                            "KIM_AFTER_REPORT_",
                        ))
                        for key in general
                    ),
                ),
                (
                    "Image processing",
                    any(
                        key.startswith("KIM_WEB_QUALITY_")
                        or key in PROCESSING_DEFAULTS
                        for key in general
                    ),
                ),
                (
                    "Output filenames",
                    any(
                        key in checkpoint_general_categories()[
                            "Output filenames"
                        ]
                        for key in general
                    ),
                ),
                (
                    "Metadata privacy",
                    PRIVACY_PROFILE_KEY in general,
                ),
                (
                    "Copyright and rights",
                    any(
                        key.startswith("KIM_COPYRIGHT_")
                        for key in general
                    ),
                ),
                (
                    "Location and maps",
                    "KIM_LOCATION_UNITS" in general,
                ),
                (
                    "Metadata reading preferences",
                    bool(metadata),
                ),
                (
                    "Metadata overview fields",
                    "overview" in payload,
                ),
                (
                    "Checkpoint retention",
                    "KIM_CHECKPOINT_RETENTION" in general,
                ),
            ]

            details = [
                checkpoint_label(payload),
                "",
                "Created: " + checkpoint_local_time(payload),
                "Type: " + checkpoint_kind_label(payload["kind"]),
                "Checkpoint schema: " + str(payload["schema"]),
                "Configuration schema: "
                + str(payload["configuration_schema"]),
                "Integrity: Checksum verified",
                "Compatibility: Supported",
                "",
                "Captured categories",
                "Only included preferences will be restored.",
                "Excludes recipes, images, caches and unrelated "
                "application configuration.",
                "",
            ]

            for name, included in categories:
                details.append(
                    ("Included: " if included else "Not included: ")
                    + name
                )

            details.extend((
                "",
                "Recognized preferences: " + str(len(general)),
                "Metadata reading priority: "
                + (
                    " > ".join(metadata["priority"])
                    if metadata
                    else "Not included"
                ),
                "Metadata overview fields: "
                + (
                    str(len(payload["overview"]))
                    if "overview" in payload
                    else "Not included"
                ),
                "",
                "SHA-256:",
                document["sha256"],
                "",
                "Checksums detect corruption; they do not "
                "authenticate the origin of a checkpoint.",
            ))

            report = "\n".join(details) + "\n"

            window = QDialog(self)
            window.setWindowTitle(
                "KIMng - Checkpoint details"
            )
            window.resize(680, 520)

            layout = QVBoxLayout(window)

            view = QTextEdit()
            view.setReadOnly(True)
            view.setPlainText(report)
            view.setAccessibleName(
                "Checkpoint details"
            )

            layout.addWidget(view, 1)

            footer = QHBoxLayout()

            copy = QPushButton(
                QIcon.fromTheme("edit-copy"),
                "Copy to Clipboard",
            )

            copy.clicked.connect(
                lambda: QApplication.clipboard().setText(
                    report
                )
            )

            footer.addWidget(copy)
            footer.addStretch()

            buttons = QDialogButtonBox(
                QDialogButtonBox.Close
            )

            style_button_box(buttons)
            buttons.rejected.connect(window.reject)

            footer.addWidget(buttons)
            layout.addLayout(footer)

            window.exec()

        except (
            OSError,
            ValueError,
            RuntimeError,
        ) as error:
            self.report_error(
                "Unable to inspect checkpoint",
                error,
            )

    def cleanup_checkpoints(self):
        lock = None

        try:
            persisted = load_settings(self.configuration)

            retention = int(
                persisted["KIM_CHECKPOINT_RETENTION"]
            )

            valid, invalid = self.checkpoints.inventory()

            automatic = [
                (path, document)
                for path, document in valid
                if document["payload"]["kind"] == "automatic"
            ]

            approved = automatic[retention:]

            if not approved:
                QMessageBox.information(
                    self,
                    "Checkpoint cleanup",
                    "There are no automatic checkpoints "
                    "older than the saved retention limit.",
                )
                return

            result = QMessageBox.question(
                self,
                "Clean up automatic checkpoints",
                f"Delete {len(approved)} older automatic "
                f"checkpoints and retain the latest {retention}?"
                "\n\nManual and recovery checkpoints "
                "will not be removed.",
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )

            if result != QMessageBox.Yes:
                return

            lock = settings_lock(self.configuration)

            # Check that retention did not change while the
            # confirmation dialog was open.
            if (
                load_settings(self.configuration)[
                    "KIM_CHECKPOINT_RETENTION"
                ]
                != str(retention)
            ):
                raise ValueError(
                    "Checkpoint retention changed. "
                    "Review the cleanup again."
                )

            current, invalid = self.checkpoints.inventory()

            current_automatic = [
                (path, document)
                for path, document in current
                if document["payload"]["kind"] == "automatic"
            ]

            if current_automatic[retention:] != approved:
                raise ValueError(
                    "Checkpoint history changed. "
                    "Review the cleanup again."
                )

            removed = self.checkpoints.prune_automatic(
                retention
            )

        except (
            OSError,
            ValueError,
            RuntimeError,
        ) as error:
            self.report_error(
                "Unable to clean up checkpoints",
                error,
            )
            self.refresh()
            return

        finally:
            if lock is not None:
                lock.unlock()

        self.refresh()

        self.status.setText(
            f"Removed {removed} older automatic checkpoints."
        )

    def open_restore(self):
        try:
            path, document = self.verified_selection()

            if self.preview_restore is None:
                raise RuntimeError(
                    "Restoration controls are not available."
                )

            self.preview_restore(document)

        except (
            OSError,
            ValueError,
            RuntimeError,
            TypeError,
        ) as error:
            self.report_error(
                "Unable to restore checkpoint",
                error,
            )


class SettingsDialog(QDialog):
    """Route Escape, Cancel and window close through one policy."""

    def __init__(self):
        super().__init__()
        self.request_close = None

    def reject(self):
        if self.request_close is None or self.request_close():
            super().reject()

    def closeEvent(self, event):
        if self.request_close is None or self.request_close():
            event.accept()
            QDialog.reject(self)
        else:
            event.ignore()


class MetadataSettingsTab(QWidget):
    """Pending controls for the existing shared metadata preferences."""


    def __init__(self, preferences, parent=None, *, sources_only=False):
        super().__init__(parent)

        from PySide6.QtCore import QSize

        self.preferences = preferences
        self.sources_only = sources_only

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        if not sources_only:
            layout.addWidget(settings_page_heading(
                "Metadata",
                "Configure how KIMng reads and handles image metadata.",
            ))

        reading_group = QGroupBox("Reading priority")
        reading_layout = QVBoxLayout(reading_group)
        reading_layout.setSpacing(8)

        description = QLabel(
            "Use the first available supported value in this order."
        )
        description.setWordWrap(True)

        reading_layout.addWidget(description)

        self.sources = QListWidget()
        self.sources.setAccessibleName(
            "Metadata reading priority"
        )

        self.sources.setAccessibleDescription(
            "Use Move up, Move down, or drag an item "
            "to change the reading priority."
        )

        self.sources.addItems(preferences.priority)

        self.sources.setSelectionMode(
            QAbstractItemView.SingleSelection
        )

        self.sources.setDragDropMode(
            QAbstractItemView.InternalMove
        )

        self.sources.setDefaultDropAction(
            Qt.MoveAction
        )

        self.sources.setDropIndicatorShown(True)
        self.sources.setAlternatingRowColors(True)

        self._number_sources()

        row_height = (
            self.sources.fontMetrics().height() + 12
        )

        for index in range(self.sources.count()):
            self.sources.item(index).setSizeHint(
                QSize(0, row_height)
            )

        frame = self.sources.frameWidth() * 2

        self.sources.setFixedHeight(
            row_height * self.sources.count()
            + frame + 6
        )

        self.sources.setCurrentRow(0)

        source_row = QHBoxLayout()

        source_row.addWidget(self.sources, 1)

        controls = QVBoxLayout()

        up = QPushButton(
            QIcon.fromTheme("go-up"),
            "Move up",
        )

        down = QPushButton(
            QIcon.fromTheme("go-down"),
            "Move down",
        )

        controls.addWidget(up)
        controls.addWidget(down)
        controls.addStretch()

        source_row.addLayout(controls)

        reading_layout.addLayout(source_row)
        layout.addWidget(reading_group)

        up.clicked.connect(
            lambda: self.move_source(-1)
        )

        down.clicked.connect(
            lambda: self.move_source(1)
        )

        def update_moves(*_unused):
            row = self.sources.currentRow()

            up.setEnabled(row > 0)

            down.setEnabled(
                0 <= row < self.sources.count() - 1
            )

        def refresh_order(*_unused):
            self._number_sources()
            update_moves()

        self.sources.currentRowChanged.connect(
            update_moves
        )

        self.sources.model().rowsMoved.connect(
            refresh_order
        )

        update_moves()

        synchronization = QGroupBox(
            "Synchronization"
        )

        synchronization_layout = QVBoxLayout(
            synchronization
        )
        synchronization_layout.setSpacing(6)

        self.sync_default = QCheckBox(
            "Sync IPTC and XMP by default"
        )

        self.sync_default.setChecked(
            preferences.sync_default
        )

        synchronization_layout.addWidget(
            self.sync_default
        )

        note = QLabel(
            "Applies to metadata edit plans. Metadata "
            "writing is not yet enabled in the Editor."
        )
        note.setWordWrap(True)

        synchronization_layout.addWidget(note)

        layout.addWidget(synchronization)

        if sources_only:
            synchronization.hide()

        layout.addStretch()


    def _number_sources(self):
        from PySide6.QtCore import QSize

        row_height = (
            self.sources.fontMetrics().height() + 12
        )

        for index in range(self.sources.count()):
            item = self.sources.item(index)
            source = item.data(Qt.UserRole)

            if source is None:
                source = item.text()
                item.setData(Qt.UserRole, source)

            item.setText(f"{index + 1}. {source}")
            item.setSizeHint(QSize(0, row_height))

    def move_source(self, delta):
        row = self.sources.currentRow()
        target = row + delta
        if 0 <= row < self.sources.count() and 0 <= target < self.sources.count():
            item = self.sources.takeItem(row)
            self.sources.insertItem(target, item)
            self._number_sources()
            self.sources.setCurrentRow(target)

    def restore_defaults(self):
        self.sources.clear()
        self.sources.addItems(SOURCE_PRIORITY_DEFAULT)
        self._number_sources()
        self.sources.setCurrentRow(0)
        if not self.sources_only:
            self.sync_default.setChecked(False)

    def snapshot(self):
        from PySide6.QtCore import Qt
        return (
            tuple(
                self.sources.item(i).data(Qt.UserRole)
                for i in range(self.sources.count())
            ),
            self.sync_default.isChecked(),
        )


def map_cache_path():
    root = QStandardPaths.writableLocation(
        QStandardPaths.GenericCacheLocation
    )
    if not root:
        return None
    return Path(root) / "KIMng" / "location-tiles"


def cache_tree_size(root):
    """Inspect only an ordinary, user-owned cache directory."""
    total = 0
    count = 0
    uid = os.getuid()

    for parent in (root.parent, root):
        info = parent.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != uid
        ):
            raise ValueError("Cache ownership cannot be verified.")

    pending = [root]

    while pending:
        directory = pending.pop()

        with os.scandir(directory) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)

                if info.st_uid != uid:
                    raise ValueError(
                        "Unexpected cache entry ownership."
                    )

                if stat.S_ISDIR(info.st_mode):
                    pending.append(Path(entry.path))

                elif (
                    stat.S_ISREG(info.st_mode)
                    and info.st_nlink == 1
                ):
                    if entry.name != "cache.lock":
                        total += info.st_size

                else:
                    raise ValueError(
                        "Unexpected cache entry type."
                    )

                count += 1

                if count > 100000:
                    raise ValueError(
                        "Cache inventory exceeds its safety limit."
                    )

    return total


def inspect_map_cache(root, clear=False):
    """Use the same interprocess lock as the existing TileStore."""
    if root is None:
        return "Cache location unavailable.", False

    if not root.exists() and not root.is_symlink():
        return "No persistent map cache found.", False

    try:
        for parent in (root.parent, root):
            info = parent.lstat()

            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid()
            ):
                raise ValueError(
                    "Cache ownership cannot be verified."
                )

        lock_path = root / "cache.lock"

        if lock_path.is_symlink():
            raise ValueError(
                "Unexpected cache lock type."
            )

        if lock_path.exists():
            info = lock_path.lstat()

            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_nlink != 1
            ):
                raise ValueError(
                    "Unexpected cache lock ownership."
                )

        lock = QLockFile(str(lock_path))

        if not lock.tryLock(0):
            return "Map cache is in use by another process.", False

        try:
            used = cache_tree_size(root)

            if clear:
                # Qt owns the cache format. Let Qt clear it.
                # Do not recursively delete the directory.
                from PySide6.QtNetwork import QNetworkDiskCache

                cache = QNetworkDiskCache()
                cache.setCacheDirectory(str(root))
                cache.clear()
                del cache

                remaining = cache_tree_size(root)

                return (
                    "Map cache cleanup complete. "
                    f"{remaining / 1048576:.2f} MiB remains.",
                    remaining > 0,
                )

            return (
                f"Persistent map cache: {used / 1048576:.2f} MiB",
                used > 0,
            )

        finally:
            lock.unlock()

    except (OSError, ValueError, ImportError, RuntimeError):
        return (
            "Map cache could not be safely inspected or cleared.",
            False,
        )


def diagnostic_command(executable, arguments, timeout=4):
    """Run a bounded, local, read-only diagnostic command."""
    binary = shutil.which(executable)

    if binary is None:
        return None

    try:
        result = subprocess.run(
            [binary, *arguments],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
            text=True,
            errors="replace",
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None

    if result.returncode != 0:
        return None

    return result.stdout



def runtime_root():
    return Path(__file__).resolve().parent.parent


def development_root():
    candidate = runtime_root().parent

    if (
        (candidate / ".git").exists()
        and (candidate / "install.sh").is_file()
    ):
        return candidate

    return None


def read_build_manifest():
    path = runtime_root() / ".kimng-manifest"

    if path.is_symlink() or not path.is_file():
        return None

    if path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("Build manifest exceeds size limit.")

    manifest = json.loads(path.read_text(encoding="utf-8"))

    if (
        not isinstance(manifest, dict)
        or manifest.get("schema") != 1
        or manifest.get("project") != "KIMng"
        or not isinstance(manifest.get("files"), dict)
    ):
        raise ValueError("Invalid KIMng build manifest.")

    return manifest


def build_information():
    checkout = development_root()

    if checkout is not None:
        def git(*args):
            try:
                return subprocess.run(
                    ["git", "-C", str(checkout), *args],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=3,
                ).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                return None

        revision = git("rev-parse", "HEAD")
        changes = git("status", "--porcelain")

        return {
            "release": "Development build (unreleased)",
            "revision": (
                revision
                if revision and re.fullmatch(r"[0-9a-f]{40,64}", revision)
                else "Unavailable"
            ),
            "checkout": (
                "Uncommitted changes" if changes
                else "Clean" if changes is not None
                else "Unknown"
            ),
            "build": "Development environment",
        }

    try:
        manifest = read_build_manifest()
    except (OSError, ValueError, TypeError):
        manifest = None

    if manifest is None:
        return {
            "release": "Unreleased",
            "revision": "Unavailable",
            "checkout": "Unknown",
            "build": "Installed manifest unavailable",
        }

    revision = manifest.get("revision")
    digest = manifest.get("build_sha256")

    return {
        "release": "Development build (unreleased)",
        "revision": (
            revision
            if isinstance(revision, str)
            and re.fullmatch(r"[0-9a-f]{40,64}", revision)
            else "Unavailable"
        ),
        "checkout": (
            "Uncommitted changes at installation"
            if manifest.get("modified_checkout") is True
            else "Clean at installation"
            if manifest.get("modified_checkout") is False
            else "Unknown"
        ),
        "build": (
            digest[:20]
            if isinstance(digest, str)
            and re.fullmatch(r"[0-9a-f]{64}", digest)
            else "Unavailable"
        ),
    }


def installation_integrity():
    if development_root() is not None:
        return [
            "Integrity: Development checkout; "
            "installed verification does not apply."
        ]

    try:
        manifest = read_build_manifest()

        if manifest is None:
            return [
                "Integrity: No installed manifest. "
                "Reinstall KIMng to enable verification."
            ]

        files = manifest["files"]

        if not files or len(files) > 10000:
            raise ValueError("Invalid manifest inventory.")

        expected = hashlib.sha256(
            json.dumps(
                files,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()

        if expected != manifest.get("build_sha256"):
            raise ValueError("Manifest fingerprint mismatch.")

        counts = dict(verified=0, missing=0, changed=0, unsafe=0)

        for name, record in files.items():
            relative = Path(name)

            if (
                relative.is_absolute()
                or ".." in relative.parts
                or not relative.parts
                or not isinstance(record, dict)
            ):
                counts["unsafe"] += 1
                continue

            path = runtime_root()
            unsafe = False

            for part in relative.parts:
                path = path / part

                if path.is_symlink():
                    unsafe = True
                    break

            if unsafe:
                counts["unsafe"] += 1
                continue

            if not path.exists():
                counts["missing"] += 1
                continue

            info = path.stat()

            if not stat.S_ISREG(info.st_mode):
                counts["unsafe"] += 1
                continue

            if (
                info.st_size != record.get("size")
                or info.st_mode & 0o777 != record.get("mode")
            ):
                counts["changed"] += 1
                continue

            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()

            if digest == record.get("sha256"):
                counts["verified"] += 1
            else:
                counts["changed"] += 1

        return [
            f"Verified runtime files: {counts['verified']}",
            f"Missing runtime files: {counts['missing']}",
            f"Modified runtime files: {counts['changed']}",
            f"Unsafe manifest entries: {counts['unsafe']}",
            "Integrity: " + (
                "Discrepancies detected"
                if any(counts[k] for k in ("missing", "changed", "unsafe"))
                else "All recorded runtime files match"
            ),
            "Local byte verification is not signed release authentication.",
        ]

    except (OSError, ValueError, TypeError, KeyError):
        return ["Integrity: Installed manifest could not be verified."]


def shared_dependency_results():
    script = Path(__file__).with_name("kim_dependencies.sh")

    if not script.is_file() or script.is_symlink():
        return None

    try:
        result = subprocess.run(
            ["bash", str(script)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            check=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    rows = []

    for line in result.stdout.splitlines():
        fields = line.split("|")

        if (
            len(fields) != 5
            or fields[0] not in ("required", "optional")
            or fields[4] not in ("Available", "Unavailable")
        ):
            return None

        rows.append(tuple(fields))

    return rows or None



def specialized_capabilities(dependencies):
    """Report backend readiness without qualifying arbitrary images.

    Dependency probes establish only their documented capabilities.
    Source-specific planners and Review Changes remain authoritative.
    No user image is opened or transformed here.
    """
    discovered = {
        tool: status
        for group, tool, label, purpose, status in (
            dependencies or ()
        )
    }

    def dependency_state(*tools):
        states = [
            discovered.get(tool)
            for tool in tools
        ]

        if "Unavailable" in states:
            return "Unavailable"

        if states and all(
            state == "Available"
            for state in states
        ):
            return "Available"

        return "Not verified"

    def implementation_present(module, *functions):
        # Inspect the actual local implementation without importing
        # processing modules or triggering application startup.
        candidate = Path(__file__).with_name(module + ".py")

        try:
            if (
                candidate.is_symlink()
                or not candidate.is_file()
                or candidate.stat().st_size > 4 * 1024 * 1024
            ):
                return False

            import ast

            tree = ast.parse(
                candidate.read_text(encoding="utf-8")
            )

            definitions = {
                node.name
                for node in tree.body
                if isinstance(
                    node,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                )
            }

            return all(
                function in definitions
                for function in functions
            )

        except (OSError, ValueError, SyntaxError):
            return False

    def conditional(module, functions, tools=()):
        if not implementation_present(module, *functions):
            return "Not verified"

        if not tools:
            return "Conditional"

        state = dependency_state(*tools)

        if state == "Available":
            return "Conditional"

        return state

    def executable_state(*names):
        return (
            "Available"
            if all(shutil.which(name) for name in names)
            else "Unavailable"
        )

    def add(rows, label, status, detail):
        rows.append((label, status, detail))

    rows = []

    # JPEG and auxiliary-image preservation.
    add(
        rows,
        "Lossless JPEG transformations",
        conditional(
            "kim_jpeg_lossless",
            ("plan_lossless_transform", "execute_lossless_transform"),
            ("jpegtran", "exiftool"),
        ),
        "Supported right-angle and reflection operations require "
        "source geometry, orientation and MCU qualification.",
    )

    add(
        rows,
        "HDR gain map preservation",
        conditional(
            "kim_jpeg_gainmap",
            ("plan", "execute", "inspect_container_full"),
            ("jpegtran", "magick", "exiftool"),
        ),
        "Qualified JPEG gain map representations only. "
        "Unsupported auxiliary content is blocked.",
    )

    motion_state = conditional(
        "kim_jpeg_gainmap",
        ("plan", "execute", "motion_video"),
        ("jpegtran", "magick", "exiftool"),
    )

    if executable_state("ffprobe") == "Unavailable":
        motion_state = "Unavailable"

    add(
        rows,
        "Motion Photo preservation",
        motion_state,
        "Supported embedded video and container representations "
        "require source-specific preservation qualification.",
    )

    add(
        rows,
        "Samsung auxiliary data preservation",
        conditional(
            "kim_samsung_sef",
            (
                "inspect_sef",
                "split_samsung_hdr",
                "rebuild_samsung_rotated_hdr",
            ),
            ("jpegtran", "magick", "exiftool"),
        ),
        "Qualified Samsung HDR and SEF structures only. "
        "Unknown or unsupported records fail closed.",
    )

    add(
        rows,
        "Apple Live Photo recognition",
        conditional(
            "kim_live_photo",
            ("recognize_live_photo",),
            ("exiftool", "ffprobe"),
        ),
        "Recognizes supported still-image and MOV associations. "
        "Recognition does not establish transformation support.",
    )

    add(
        rows,
        "Custom-angle auxiliary preservation",
        "Blocked",
        "Custom-angle rotation cannot guarantee preservation of "
        "HDR gain maps, Motion Photo or Samsung auxiliary content.",
    )

    # JPEG XL.
    jxl_probe = dependency_state("jpeg-xl")

    try:
        from kim_image_encoding import reference_jxl_available

        jxl_tools_present = bool(reference_jxl_available())

    except (ImportError, OSError, RuntimeError):
        jxl_tools_present = None

    if jxl_tools_present is False:
        jxl_status = "Unavailable"
    elif jxl_tools_present is None:
        jxl_status = "Not verified"
    else:
        jxl_status = jxl_probe

    if not implementation_present(
        "kim_image_encoding",
        "encode_reference_jxl",
        "decode_reference_jxl",
    ):
        jxl_status = "Not verified"

    add(
        rows,
        "JPEG XL reference backend",
        jxl_status,
        "Requires cjxl, djxl and jxlinfo. Availability also "
        "depends on the shared encoding and decoding probe.",
    )

    add(
        rows,
        "JPEG XL metadata preservation",
        (
            "Conditional"
            if jxl_status == "Available"
            else jxl_status
        ),
        "Only qualified descriptive metadata and supported "
        "container representations are admitted.",
    )

    add(
        rows,
        "JPEG XL lossless JPEG reconstruction",
        (
            "Not verified"
            if jxl_status == "Available"
            else jxl_status
        ),
        "Reference utilities being available does not establish "
        "byte-identical JPEG reconstruction by a KIMng workflow.",
    )

    # Advanced raster formats.
    add(
        rows,
        "Native HEIC / HEIF transformations",
        conditional(
            "kim_heic_native",
            ("inspect", "plan", "execute"),
            ("magick",),
        ),
        "Qualified native container transformations for supported "
        "right-angle rotations and reflections. Encoded extents, "
        "item relationships and decoded output are validated.",
    )

    add(
        rows,
        "Animated GIF metadata preservation",
        (
            "Conditional"
            if implementation_present(
                "kim_gif_metadata",
                "reconstruct",
            )
            else "Not verified"
        ),
        "Qualified lossless metadata reconstruction. "
        "Animation preservation remains operation-specific.",
    )

    add(
        rows,
        "APNG transformations",
        "Blocked",
        "Animated PNG processing remains fail-closed until "
        "frame and animation preservation are supported.",
    )

    # SVG qualification and isolated renderer.
    svg_probe = dependency_state(
        "resvg",
        "bwrap",
        "prlimit",
        "tinycss2",
        "isolated-resvg",
    )

    if not implementation_present(
        "kim_svg",
        "qualify",
        "resvg_isolation_error",
        "render_batch",
    ):
        svg_probe = "Not verified"

    add(
        rows,
        "Restricted SVG rendering",
        (
            "Restricted"
            if svg_probe == "Available"
            else svg_probe
        ),
        "Only qualified SVG content is admitted. Advanced "
        "rendering uses the existing isolated resvg backend.",
    )

    add(
        rows,
        "SVG renderer isolation",
        svg_probe,
        "Uses the shared restricted execution capability probe; "
        "executable presence alone is insufficient.",
    )

    # PDF and desktop image plugins.
    pdf_state = dependency_state("pdftoppm")

    add(
        rows,
        "PDF page rendering",
        (
            "Conditional"
            if pdf_state == "Available"
            else pdf_state
        ),
        "Poppler availability detected. Individual PDF pages "
        "must pass normal source and rendering checks.",
    )

    pdf_extract_state = executable_state("pdfimages")

    if not implementation_present(
        "kim_pdf_extract",
        "image_listing",
        "run_poppler",
    ):
        pdf_extract_state = "Not verified"

    add(
        rows,
        "PDF embedded image extraction",
        (
            "Conditional"
            if pdf_extract_state == "Available"
            else pdf_extract_state
        ),
        "Uses Poppler pdfimages and the existing protected "
        "source-reading workflow.",
    )

    for tool, label in (
        ("qt-ico", "ICO decoding"),
        ("qt-icns", "ICNS decoding"),
    ):
        add(
            rows,
            label,
            dependency_state(tool),
            "Qt image-reader plugin discovery. This does not "
            "establish support for every file representation.",
        )

    # Metadata capabilities.
    metadata_state = conditional(
        "kim_metadata_reader",
        ("read_metadata", "associated_xmp_sidecars"),
        ("exiftool",),
    )

    add(
        rows,
        "Embedded metadata inspection",
        metadata_state,
        "Protected reads with tag provenance and supported "
        "structured metadata representations.",
    )

    add(
        rows,
        "XMP sidecar inspection",
        metadata_state,
        "Associated sidecar discovery and source-aware metadata "
        "inspection; inspection is not permission to write.",
    )

    add(
        rows,
        "Metadata reading priority",
        (
            "Conditional"
            if metadata_state == "Conditional"
            else metadata_state
        ),
        "Existing configurable source priority selects preferred "
        "representations while retaining alternate values.",
    )

    add(
        rows,
        "Metadata Editor writing",
        "Restricted",
        "The general Metadata Editor is a change planner. "
        "Dedicated approved metadata and GPS actions remain separate.",
    )

    gps_state = dependency_state("exiftool")

    add(
        rows,
        "GPS metadata processing",
        (
            "Conditional"
            if gps_state == "Available"
            else gps_state
        ),
        "Dedicated GPS workflows require supported metadata, "
        "source identity checks and operation-specific review.",
    )

    add(
        rows,
        "Interactive maps",
        dependency_state("qtnetwork"),
        "Qt map dependencies checked locally. Network access "
        "and display authorization remain runtime conditions.",
    )

    return rows


def runtime_diagnostics(configuration, cache_root):
    """Return privacy-conscious diagnostic text and cache state."""
    from PySide6 import __version__ as pyside_version

    lines = [
        "KIMng system information",
        "",
        "System and build information",
        "----------------------------",
    ]

    try:
        release = platform.freedesktop_os_release()
        distribution = release.get("PRETTY_NAME", "Linux")
    except OSError:
        distribution = platform.system()

    runtime = Path(__file__).resolve()
    checkout = runtime.parent.parent.parent

    development = (
        (checkout / ".git").exists()
        and (checkout / "install.sh").is_file()
    )

    lines.extend((
        f"Operating system: {distribution}",
        f"Kernel: {platform.release()}",
        f"Architecture: {platform.machine()}",
        f"Python: {platform.python_version()}",
        f"Qt: {qVersion()}",
        f"PySide6: {pyside_version}",
        "Runtime: " + (
            "Development environment" if development
            else "Installed or standalone runtime"
        ),
    ))

    build = build_information()

    lines.extend((
        f"Release status: {build['release']}",
        f"Git revision: {build['revision']}",
        f"Source status: {build['checkout']}",
        f"Build ID: {build['build']}",
    ))

    lines.extend((
        "",
        "Configuration",
        "-------------",
    ))

    try:
        snapshot = settings_snapshot(configuration)
        loaded = settings_from_entries(snapshot[1])

        lines.append(
            "Configuration schema: "
            + settings_schema(snapshot[1])
        )

        known_entries = {
            key for key, value in snapshot[1]
            if key in DEFAULTS
        }

        invalid_keys = {
            key for key, value in snapshot[1]
            if key in DEFAULTS
            and validated_setting(key, value) is None
        }

        unknown_count = sum(
            1 for key, value in snapshot[1]
            if key not in DEFAULTS
            and key != SETTINGS_SCHEMA_KEY
        )

        lines.append(
            f"Stored recognized preferences: {len(known_entries)}"
        )
        lines.append(
            f"Invalid stored preferences: {len(invalid_keys)}"
        )
        lines.append(
            f"Additional configuration entries: {unknown_count}"
        )

        lines.append(
            "Configuration: readable"
            if configuration.exists()
            else "Configuration: using defaults"
        )
        lines.append(f"Recognized settings: {len(loaded)}")

    except (OSError, ValueError):
        lines.append("Configuration: read or validation failure")

    dependencies = shared_dependency_results()

    for classification, heading in (
        ("required", "Required dependencies"),
        ("optional", "Optional dependencies"),
    ):
        lines.extend(("", heading, "-" * len(heading)))

        if dependencies is None:
            lines.append("Shared dependency probe unavailable.")
            continue

        for group, tool, label, purpose, status in dependencies:
            if group == classification:
                lines.append(f"{label}: {status}; {purpose}")

    lines.extend((
        "",
        "Runtime tools",
        "-------------",
        "Individual executable versions and discovery results.",
    ))

    # Report selected runtime tools, not a duplicated installation
    # dependency classification table.
    tools = (
        ("ImageMagick", "magick", ["-version"]),
        ("ExifTool", "exiftool", ["-ver"]),
        ("FFmpeg", "ffmpeg", ["-version"]),
        ("FFprobe", "ffprobe", ["-version"]),
        ("KDialog", "kdialog", ["--version"]),
        ("JPEG XL encoder", "cjxl", ["--version"]),
        ("JPEG XL decoder", "djxl", ["--version"]),
        ("SVG renderer", "resvg", ["--version"]),
        ("PDF renderer", "pdftoppm", ["-v"]),
        ("Lossless JPEG tool", "jpegtran", ["-version"]),
    )

    for label, executable, arguments in tools:
        if shutil.which(executable) is None:
            lines.append(f"{label}: not found")
            continue

        result = diagnostic_command(executable, arguments)

        # Extract a version only. Never include arbitrary command
        # output, usernames, environment values or filesystem paths.
        version = None

        if result:
            match = re.search(
                r"\b\d+\.\d+(?:\.\d+)*(?:-\d+)?\b",
                result[:4096],
            )
            if match:
                version = match.group(0)

        lines.append(
            f"{label}: "
            + (version if version else "available; version unreported")
        )

    lines.extend((
        "",
        "Additional desktop tools",
        "------------------------",
    ))

    for executable in (
        "kbuildsycoca6",
        "xdg-open",
        "bwrap",
        "prlimit",
        "jxlinfo",
    ):
        lines.append(
            f"{executable}: "
            + ("available" if shutil.which(executable) else "not found")
        )

    lines.extend((
        "",
        "Format capabilities",
        "-------------------",
        "Backend availability, not a guarantee of safe conversion.",
    ))

    listing = diagnostic_command(
        "magick",
        ["-list", "format"],
        timeout=8,
    )

    if listing is None:
        lines.append(
            "ImageMagick format registry unavailable."
        )
    else:
        try:
            from kim_image_encoding import (
                FormatRegistry,
                conversion_coder_supported,
            )

            registry = FormatRegistry.parse(listing)

            for coder in (
                "JPEG", "PNG", "WEBP", "AVIF", "HEIC",
                "TIFF", "GIF", "BMP", "JXL", "SVG",
                "PSD", "PDF", "APNG",
            ):
                read = conversion_coder_supported(
                    registry, coder, "read"
                )

                write = (
                    coder != "APNG"
                    and conversion_coder_supported(
                        registry, coder, "write"
                    )
                )

                lines.append(
                    f"{coder:6} "
                    f"Read: {'Yes' if read else 'No':3}  "
                    f"Write: {'Yes' if write else 'No'}"
                )

            lines.extend((
                "",
                "APNG writing remains disabled by KIMng policy.",
                "Specialized backends may provide additional support.",
                "Metadata, animation, HDR and auxiliary-image",
                "preservation remain subject to operation validation.",
            ))

        except (ImportError, ValueError, OSError, RuntimeError):
            lines.append(
                "KIMng capability registry could not be queried."
            )

    lines.extend((
        "",
        "Specialized capabilities",
        "------------------------",
    ))

    lines.append(
        "Backend readiness only. Individual images and operations "
        "must still pass Review Changes qualification."
    )

    for label, status, detail in specialized_capabilities(dependencies):
        lines.append(f"{label}: {status}; {detail}")

    lines.extend((
        "",
        "Installation integrity",
        "----------------------",
    ))

    lines.extend(installation_integrity())

    lines.extend((
        "",
        "Dolphin integration",
        "-------------------",
    ))

    service_roots = QStandardPaths.standardLocations(
        QStandardPaths.GenericDataLocation
    )

    installations = set()
    recognized_runtimes = set()

    candidates = [runtime_root()]

    candidates.extend(
        Path(base) / "kio/servicemenus/kimng"
        for base in service_roots
    )

    for candidate in candidates:
        marker = candidate / ".kimng-owned"
        dispatcher = candidate / "bin/kim_all"

        try:
            if (
                not candidate.is_symlink()
                and not marker.is_symlink()
                and not dispatcher.is_symlink()
                and marker.is_file()
                and dispatcher.is_file()
                and marker.stat().st_size <= 128
                and marker.read_text(
                    encoding="utf-8"
                ).strip() == "KIMng runtime"
            ):
                recognized_runtimes.add(candidate.resolve())

        except (OSError, UnicodeError):
            continue

    lines.append(
        f"Recognized KIMng runtimes: {len(recognized_runtimes)}"
    )

    if len(recognized_runtimes) > 1:
        lines.append("Multiple recognized installations detected.")

    for base in service_roots:
        menu = (
            Path(base)
            / "kio"
            / "servicemenus"
            / "kim_settingsabout.desktop"
        )
        if menu.is_file():
            installations.add(menu.resolve())

    lines.append(
        f"Settings service menu registrations found: "
        f"{len(installations)}"
    )

    if len(installations) > 1:
        lines.append(
            "Multiple registrations found; inspect installation paths."
        )
    elif not installations:
        lines.append(
            "No registration found in standard data locations."
        )

    lines.append(
        "Custom installation prefixes are not included in this count."
    )

    lines.extend((
        "",
        "Storage and caches",
        "------------------",
    ))

    cache_status, can_clear = inspect_map_cache(cache_root)

    lines.append(cache_status)

    try:
        workspace = Path(tempfile.gettempdir())
        disk = shutil.disk_usage(workspace)

        lines.append(
            f"Temporary filesystem free space: "
            f"{disk.free / 1073741824:.2f} GiB"
        )

    except OSError:
        lines.append("Temporary filesystem free space: unavailable")

    lines.extend((
        "",
        "Image and processing caches are invocation-owned.",
        "Active processing workspaces are not inspected or cleared.",
        "Memory used by other KIMng processes is not included.",
        "",
        "Privacy",
        "-------",
        "Source filenames, image metadata, GPS data, credentials,",
        "configuration values and absolute paths are excluded.",
    ))

    return "\n".join(lines), cache_status, can_clear


def format_support_report(report):
    """Produce portable, readable plaintext without table delimiters."""
    lines = report.splitlines()
    sections = []
    current = []
    title = "KIMng system information"

    index = 0

    while index < len(lines):
        text = lines[index].strip()

        if not text or re.fullmatch(r"[-=]{3,}", text):
            index += 1
            continue

        if text == title:
            index += 1
            continue

        if (
            index + 1 < len(lines)
            and re.fullmatch(
                r"-{3,}",
                lines[index + 1].strip(),
            )
        ):
            current = []
            sections.append((text, current))
            index += 2
            continue

        if not sections:
            sections.append(("Overview", current))

        current.append(text)
        index += 1

    output = [title, "=" * len(title)]

    for heading, entries in sections:
        output.extend(("", heading, ""))

        if heading == "Format capabilities":
            for entry in entries:
                match = re.fullmatch(
                    r"(\S+)\s+Read:\s+(Yes|No)"
                    r"\s+Write:\s+(Yes|No)",
                    entry,
                )

                if match:
                    name, read, write = match.groups()

                    read_text = (
                        "available" if read == "Yes"
                        else "unavailable"
                    )
                    write_text = (
                        "available" if write == "Yes"
                        else "unavailable"
                    )

                    output.append(
                        f"  {name + ':':7} "
                        f"Read {read_text}; write {write_text}"
                    )
                else:
                    output.append("  " + entry)

            continue

        pairs = [
            entry.partition(": ")
            for entry in entries
        ]

        width = min(
            36,
            max(
                (
                    len(key) + 1
                    for key, separator, value in pairs
                    if separator
                ),
                default=0,
            ),
        )

        for key, separator, value in pairs:
            if separator:
                output.append(
                    f"  {key + ':':<{width}}  {value}"
                )
            else:
                output.append("  " + key)

    return "\n".join(output).rstrip() + "\n"


def render_system_information(browser, report):
    browser.document().setDefaultFont(browser.font())
    """Present existing diagnostic data using native Qt theme colors."""
    from PySide6.QtGui import QTextDocument

    palette = browser.palette()

    foreground = palette.color(QPalette.Text).name()
    background = palette.color(QPalette.Base).name()
    alternate = palette.color(QPalette.AlternateBase).name()
    muted = palette.color(QPalette.PlaceholderText).name()
    border = palette.color(QPalette.Mid).name()

    section_icons = {
        "System and build information": "computer",
        "Configuration": "preferences-system",
        "Runtime tools": "applications-system",
        "Required dependencies": "applications-system",
        "Optional dependencies": "preferences-desktop",
        "Installation integrity": "security-high",
        "Specialized capabilities": "applications-graphics",
        "Additional desktop tools": "preferences-desktop",
        "Format capabilities": "image-x-generic",
        "Dolphin integration": "system-file-manager",
        "Storage and caches": "drive-harddisk",
        "Storage": "drive-harddisk",
        "Privacy": "security-high",
    }

    def theme_icon(name, size=18):
        icon = QIcon.fromTheme(name)

        if icon.isNull():
            return ""

        image = icon.pixmap(size, size).toImage()
        url = QUrl(f"kimng-icon:/{name}-{size}")

        browser.document().addResource(
            QTextDocument.ImageResource,
            url,
            image,
        )

        return (
            f'<img src="{url.toString()}" '
            f'width="{size}" height="{size}"/>'
        )

    def status_icon(available):
        return theme_icon(
            "dialog-ok-apply" if available
            else "dialog-information",
            15,
        )

    # Recognize the existing report sections without executing
    # diagnostics again or duplicating capability detection.
    sections = []
    current = None
    lines = report.splitlines()

    for index, line in enumerate(lines):
        text = line.strip()

        if not text:
            continue

        if text == "KIMng system information":
            continue

        if re.fullmatch(r"-{3,}", text):
            continue

        if (
            index + 1 < len(lines)
            and re.fullmatch(
                r"-{3,}",
                lines[index + 1].strip(),
            )
        ):
            current = [text, []]
            sections.append(current)
            continue

        if current is None:
            current = ["Overview", []]
            sections.append(current)

        current[1].append(text)

    html = [
        "<html><head>",
        '<meta charset="utf-8"/>',
        "<style>",
        f"body {{ color: {foreground}; "
        f"background-color: {background}; }}",
        f"h3 {{ color: {foreground}; "
        "font-size: 13pt; font-weight: 600; "
        "margin-top: 18px; margin-bottom: 7px; }",
        f".note {{ color: {muted}; "
        "margin-top: 5px; margin-bottom: 5px; }",
        f".key {{ color: {foreground}; }}",
        f".value {{ color: {foreground}; }}",
        f"th {{ background-color: {alternate}; "
        "font-weight: 600; }",
        "</style></head><body>",
    ]

    def paragraph(text):
        html.append(
            f'<p class="note">{escape(text)}</p>'
        )

    def begin_table():
        html.append(
            '<table width="100%" cellspacing="0" '
            'cellpadding="6">'
        )

    def property_row(key, value, index, icon=""):
        bg = alternate if index % 2 == 0 else background

        html.append(
            f'<tr bgcolor="{bg}">'
            '<td width="36%" class="key">'
            f'{icon} {escape(key)}</td>'
            '<td class="value">'
            f'{escape(value)}</td>'
            '</tr>'
        )

    for heading, entries in sections:
        if heading == "Storage and caches":
            heading = "Storage"
            entries = [
                line for line in entries
                if not line.startswith((
                    "Persistent map cache:",
                    "No persistent map cache",
                    "Map cache",
                    "Cache location",
                ))
            ]

        icon = theme_icon(
            section_icons.get(
                heading,
                "dialog-information",
            )
        )

        html.append(
            f'<h3>{icon} {escape(heading)}</h3>'
        )

        html.append(
            f'<hr style="color: {border};"/>'
        )

        if heading == "Format capabilities":
            formats = []
            notes = []

            for line in entries:
                match = re.fullmatch(
                    r"(\S+)\s+Read:\s+(Yes|No)"
                    r"\s+Write:\s+(Yes|No)",
                    line,
                )

                if match:
                    formats.append(match.groups())
                else:
                    notes.append(line)

            if formats:
                begin_table()

                html.append(
                    '<tr>'
                    '<th width="30%" align="left">Format</th>'
                    '<th width="35%">Read</th>'
                    '<th width="35%">Write</th>'
                    '</tr>'
                )

                for index, (name, read, write) in enumerate(formats):
                    bg = (
                        alternate
                        if index % 2 == 0
                        else background
                    )

                    html.append(
                        f'<tr bgcolor="{bg}">'
                        f'<td><b>{escape(name)}</b></td>'
                    )

                    for value in (read, write):
                        available = value == "Yes"

                        label = (
                            "Available"
                            if available
                            else "Unavailable"
                        )

                        color = (
                            foreground if available else muted
                        )

                        html.append(
                            f'<td align="center" '
                            f'style="color: {color};">'
                            f'{status_icon(available)} '
                            f'{label}</td>'
                        )

                    html.append("</tr>")

                html.append("</table>")

            for note in notes:
                paragraph(note)

            continue

        table_open = False
        row_index = 0

        for line in entries:
            key, separator, value = line.partition(": ")

            if not separator:
                if table_open:
                    html.append("</table>")
                    table_open = False

                paragraph(line)
                continue

            if not table_open:
                begin_table()
                table_open = True

            icon = ""

            if heading == "Specialized capabilities":
                status, separator, detail = value.partition("; ")

                if status == "Available":
                    icon = theme_icon("dialog-ok-apply")
                elif status in ("Blocked", "Unavailable"):
                    icon = theme_icon("dialog-warning")
                else:
                    icon = theme_icon("dialog-information")

            elif heading in (
                "Runtime tools",
                "Additional desktop tools",
                "Required dependencies",
                "Optional dependencies",
            ):
                icon = status_icon(
                    value != "not found"
                    and not value.startswith("Unavailable")
                )

            property_row(
                key,
                value,
                row_index,
                icon,
            )

            row_index += 1

        if table_open:
            html.append("</table>")

    html.append("</body></html>")

    browser.setHtml("".join(html))
    browser.document().setDocumentMargin(10)
    browser.verticalScrollBar().setValue(0)


class SystemInformationTab(QWidget):
    """Read-only diagnostics and explicitly authorized cache maintenance."""

    def __init__(self, configuration, parent=None):
        super().__init__(parent)

        self.configuration = configuration
        self.cache_root = map_cache_path()
        self.cache_status = None
        self.results = queue.Queue()
        self.scanning = False
        self.report = ""

        layout = QVBoxLayout(self)

        heading = QLabel("System information")
        heading_font = heading.font()
        heading_font.setBold(True)

        if heading_font.pointSizeF() > 0:
            heading_font.setPointSizeF(
                heading_font.pointSizeF() * 1.2
            )

        heading.setFont(heading_font)
        layout.addWidget(heading)

        intro = QLabel(
            'View build information, dependencies and supported capabilities.'
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.information = QTextBrowser()
        self.information.setReadOnly(True)
        self.information.setOpenLinks(False)
        self.information.setOpenExternalLinks(False)
        self.information.setFrameShape(QFrame.NoFrame)
        self.information.setAccessibleName("System information")
        self.information.setPlaceholderText(
            "Open this page to inspect the installation."
        )
        self.information.setMaximumWidth(900)

        information_row = QHBoxLayout()
        information_row.setContentsMargins(0, 0, 0, 0)
        information_row.addWidget(self.information, 1)
        information_row.addStretch(0)

        layout.addLayout(information_row, 1)

        self.status = QLabel("Information has not been collected.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        actions = QHBoxLayout()

        self.refresh_button = QPushButton(
            QIcon.fromTheme("view-refresh"),
            "Refresh",
        )

        self.copy_button = QPushButton(
            QIcon.fromTheme("edit-copy"),
            "Copy to Clipboard",
        )
        self.copy_button.setToolTip(
            "Copy formatted plaintext system information."
        )

        self.report_button = QPushButton(
            QIcon.fromTheme("document-export"),
            "Support report…",
        )

        self.clear_button = QPushButton(
            QIcon.fromTheme("edit-delete"),
            "Clear map cache…",
        )

        actions.addWidget(self.refresh_button)
        actions.addWidget(self.copy_button)
        actions.addWidget(self.report_button)
        actions.addStretch()

        layout.addLayout(actions)

        self.report_button.setEnabled(False)
        self.copy_button.setEnabled(False)
        self.clear_button.setEnabled(False)

        self.copy_button.clicked.connect(self.copy_information)
        self.refresh_button.clicked.connect(self.refresh)
        self.report_button.clicked.connect(self.show_report)
        self.clear_button.clicked.connect(self.clear_cache)

        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.receive_result)

    def refresh(self):
        if self.scanning:
            return

        self.scanning = True
        self.refresh_button.setEnabled(False)
        self.report_button.setEnabled(False)
        self.copy_button.setEnabled(False)
        self.status.setText("Collecting system information…")

        # Capture values before starting the worker. The worker never
        # reads or modifies GUI widgets.
        configuration = self.configuration
        cache_root = self.cache_root
        results = self.results

        def collect():
            try:
                results.put(
                    runtime_diagnostics(
                        configuration, cache_root
                    )
                )
            except Exception:
                results.put((
                    "System information could not be collected.",
                    "Diagnostic collection failed.",
                    False,
                ))

        threading.Thread(
            target=collect,
            daemon=True,
            name="kimng-settings-diagnostics",
        ).start()

        self.timer.start()

    def receive_result(self):
        try:
            report, status, can_clear = (
                self.results.get_nowait()
            )
        except queue.Empty:
            return

        self.timer.stop()
        self.scanning = False

        self.report = report

        render_system_information(
            self.information,
            report,
        )
        self.status.setText(
            "System information collected."
        )

        self.refresh_button.setEnabled(True)
        self.report_button.setEnabled(True)
        self.copy_button.setEnabled(True)

        if self.cache_status is not None:
            self.cache_status.setText(status)
            self.clear_button.setEnabled(can_clear)

    def showEvent(self, event):
        super().showEvent(event)

        if not self.report and not self.scanning:
            self.refresh()

    def create_map_cache_group(self):
        group = QGroupBox("Map cache")
        group.setMaximumWidth(680)

        layout = QVBoxLayout(group)
        layout.setSpacing(8)

        self.cache_status = QLabel(
            "Map cache usage has not been checked."
        )
        self.cache_status.setWordWrap(True)
        self.cache_status.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )
        layout.addWidget(self.cache_status)

        explanation = QLabel(
            "Clearing cached map tiles frees disk space. "
            "Images, metadata and location preferences are unaffected. "
            "Maps may need to download tiles again."
        )
        explanation.setWordWrap(True)

        from PySide6.QtWidgets import QSizePolicy

        explanation.setSizePolicy(
            QSizePolicy.Preferred,
            QSizePolicy.Minimum,
        )
        group.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Minimum,
        )

        layout.addWidget(explanation)

        row = QHBoxLayout()

        refresh = QPushButton(
            QIcon.fromTheme("view-refresh"),
            "Refresh",
        )
        refresh.setToolTip("Refresh map cache usage")
        refresh.clicked.connect(self.refresh_map_cache)

        row.addWidget(refresh)
        row.addWidget(self.clear_button)
        row.addStretch()

        layout.addLayout(row)

        return group

    def refresh_map_cache(self):
        if self.cache_status is None:
            return

        status, can_clear = inspect_map_cache(
            self.cache_root
        )

        self.cache_status.setText(status)
        self.clear_button.setEnabled(can_clear)

    def clear_cache(self):
        answer = QMessageBox.question(
            self,
            "Clear map cache",
            "Remove cached OpenStreetMap tiles?\n\n"
            "This does not remove source images, metadata, "
            "preferences or active processing workspaces.\n\n"
            "Maps may need to download their tiles again.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if answer != QMessageBox.Yes:
            return

        status, _ = inspect_map_cache(
            self.cache_root,
            clear=True,
        )

        QMessageBox.information(
            self,
            "Map cache",
            status,
        )

        self.refresh_map_cache()

        # Invalidate the previously collected diagnostic report.
        # Refresh automatically when System information is opened.
        self.report = ""
        self.copy_button.setEnabled(False)
        self.report_button.setEnabled(False)

    def copy_information(self):
        if self.report:
            QApplication.clipboard().setText(
                format_support_report(self.report)
            )
            self.status.setText(
                "Plaintext system information copied to clipboard."
            )

    def show_report(self):
        from PySide6.QtWidgets import QFileDialog

        dialog = QDialog(self)
        dialog.setWindowTitle("KIMng - Support report")
        dialog.resize(740, 620)

        layout = QVBoxLayout(dialog)

        note = QLabel(
            "Review this report before copying or saving it. "
            "Nothing is sent automatically."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        include_paths = QCheckBox(
            "Include absolute installation and configuration paths"
        )
        layout.addWidget(include_paths)

        preview = QTextEdit()
        preview.setReadOnly(True)
        preview.setAcceptRichText(False)
        layout.addWidget(preview, 1)

        def update_preview():
            report = format_support_report(
                self.report
            ).rstrip()

            if include_paths.isChecked():
                report += (
                    "\n\nExplicitly included paths\n"
                    "-------------------------\n"
                    f"Runtime: {Path(__file__).resolve()}\n"
                    f"Configuration: {self.configuration}\n"
                    f"Map cache: {self.cache_root}"
                )

            preview.setPlainText(report)

        include_paths.toggled.connect(update_preview)
        update_preview()

        buttons = QDialogButtonBox(
            QDialogButtonBox.Close
        )

        copy_button = buttons.addButton(
            "Copy report",
            QDialogButtonBox.ActionRole,
        )
        save_button = buttons.addButton(
            "Save report…",
            QDialogButtonBox.ActionRole,
        )

        style_button_box(buttons)

        def copy_report():
            QApplication.clipboard().setText(
                preview.toPlainText()
            )

        def save_report():
            filename, _ = QFileDialog.getSaveFileName(
                dialog,
                "Save support report",
                str(Path.home() / "kimng-support-report.txt"),
                "Text files (*.txt)",
            )

            if not filename:
                return

            try:
                # Never replace an existing file or follow an
                # existing symbolic link.
                fd = os.open(
                    filename,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o600,
                )

                with os.fdopen(
                    fd, "w", encoding="utf-8"
                ) as stream:
                    stream.write(preview.toPlainText())
                    stream.write("\n")

            except OSError:
                QMessageBox.warning(
                    dialog,
                    "Unable to save support report",
                    "The destination already exists or is not "
                    "writable. Choose a new filename.",
                )

        copy_button.clicked.connect(copy_report)
        save_button.clicked.connect(save_report)
        buttons.rejected.connect(dialog.reject)

        layout.addWidget(buttons)
        dialog.exec()


def create_dialog(about_path, path=None, metadata_preferences=None):
    path = config_path() if path is None else path
    original_file = settings_snapshot(path)
    values = settings_from_entries(original_file[1])
    preferences = metadata_preferences if metadata_preferences is not None else MetadataSourcePreferences()
    original_metadata_store = metadata_store_snapshot(preferences)
    original_metadata = original_metadata_store[0]

    original_overview_store = overview_store_snapshot(
        preferences
    )

    baseline_overview = original_overview_store[0]
    pending_overview = baseline_overview
    general_defaults_requested = False

    dialog = SettingsDialog()
    dialog.setWindowTitle("KIMng - Settings")
    dialog.setMinimumWidth(680)
    dialog.resize(880, 640)

    outer = QVBoxLayout(dialog)

    body = QHBoxLayout()
    outer.addLayout(body, 1)

    navigation_panel = QWidget()
    navigation_panel.setMinimumWidth(190)
    navigation_panel.setMaximumWidth(240)

    navigation_layout = QVBoxLayout(navigation_panel)
    navigation_layout.setContentsMargins(0, 0, 0, 0)

    search = QLineEdit()
    search.setObjectName("settingsSearch")
    search.setPlaceholderText("Search settings…")
    search.setAccessibleName("Search settings")
    search.setAccessibleDescription(
        "Search preference names and categories. "
        "Use Tab to reach matching settings and "
        "Enter to open a selected result."
    )
    search.setToolTip(
        "Search settings (Ctrl+F or Ctrl+K)"
    )
    search.setClearButtonEnabled(True)
    search.addAction(
        QIcon.fromTheme("edit-find"),
        QLineEdit.LeadingPosition,
    )
    navigation_layout.addWidget(search)

    search_results = QListWidget()
    search_results.setObjectName("settingsSearchResults")
    search_results.setAccessibleName("Matching settings")
    search_results.setAccessibleDescription(
        "Use the arrow keys to select a matching setting "
        "and Enter to open it."
    )
    search_results.setHorizontalScrollBarPolicy(
        Qt.ScrollBarAlwaysOff
    )
    search_results.setWordWrap(True)
    search_results.setMaximumHeight(220)
    search_results.hide()

    navigation_layout.addWidget(search_results)

    navigation = QListWidget()
    navigation.setObjectName("settingsNavigation")
    navigation.setAccessibleName("Settings categories")
    navigation.setAccessibleDescription(
        "Use the arrow keys to select a category. "
        "Press Alt+Right to move to its controls."
    )
    navigation.setUniformItemSizes(False)
    navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    navigation_layout.addWidget(navigation, 1)

    search_status = QLabel()
    search_status.setAccessibleName("Search status")
    search_status.setWordWrap(True)
    search_status.hide()
    navigation_layout.addWidget(search_status)

    body.addWidget(navigation_panel)

    tabs = QTabWidget()
    tabs.tabBar().hide()
    tabs.setDocumentMode(True)
    body.addWidget(tabs, 1)

    def page_heading(title, description):
        return settings_page_heading(title, description)

    settings_tab = QWidget()
    settings_layout = QVBoxLayout(settings_tab)
    settings_layout.addWidget(page_heading(
        "General",
        "Configure general output behavior for KIMng.",
    ))
    form = QFormLayout()
    settings_layout.addLayout(form)

    def combo(label, entries, selected, target_form=None):
        widget = QComboBox()
        for text, value in entries:
            widget.addItem(text, value)
        index = widget.findData(selected)
        widget.setCurrentIndex(max(0, index))
        if target_form is None:
            target_form = form
        target_form.addRow(label, widget)
        return widget

    policy = combo(
        "Output policy:",
        [
            ("Always prompt for create / overwrite", "prompt"),
            ("Always create new files", "create"),
        ],
        "create",
    )

    unavailable_policy = policy.model().item(
        policy.findData("prompt")
    )
    unavailable_policy.setEnabled(False)
    unavailable_policy.setToolTip(
        "Overwriting originals is currently unavailable."
    )

    destination_mode = combo(
        "Default destination:",
        [
            ("Beside each source", "source"),
            ("Preferred destination folder", "preferred"),
        ],
        values[DESTINATION_MODE_KEY],
        form,
    )

    destination_mode.setAccessibleName("Default destination")

    destination_mode.setToolTip(
        "Choose the initial destination for derivative images."
    )

    destination_folder = QLineEdit(values[DESTINATION_FOLDER_KEY])
    destination_folder.setReadOnly(True)
    destination_folder.setPlaceholderText("Not configured")
    destination_folder.setAccessibleName("Preferred destination folder")

    destination_row = QWidget()
    destination_row_layout = QHBoxLayout(destination_row)
    destination_row_layout.setContentsMargins(0, 0, 0, 0)
    destination_row_layout.setSpacing(4)

    destination_row_layout.addWidget(destination_folder, 1)

    destination_browse = QPushButton(
        QIcon.fromTheme("document-open-folder"), ""
    )
    destination_browse.setToolTip("Choose preferred destination folder")
    destination_browse.setAccessibleName("Choose preferred destination folder")

    destination_clear = QPushButton(
        QIcon.fromTheme("edit-clear"), ""
    )
    destination_clear.setToolTip("Clear preferred destination folder")
    destination_clear.setAccessibleName("Clear preferred destination folder")

    destination_row_layout.addWidget(destination_browse)
    destination_row_layout.addWidget(destination_clear)

    form.addRow("Preferred destination folder:", destination_row)

    destination_error = QLabel()
    destination_error.setWordWrap(True)
    destination_error.setMinimumWidth(240)
    destination_error.setSizePolicy(
        destination_folder.sizePolicy().horizontalPolicy(),
        destination_error.sizePolicy().verticalPolicy(),
    )
    destination_error.setAccessibleName(
        "Preferred destination folder validation"
    )
    destination_error.setStyleSheet(
        "QLabel { color: #da4453; }"
    )
    destination_error.hide()
    form.addRow("", destination_error)

    def choose_preferred_destination():
        from PySide6.QtWidgets import QFileDialog

        folder = QFileDialog.getExistingDirectory(
            dialog,
            "Choose preferred destination folder",
            destination_folder.text() or str(Path.home()),
        )

        if not folder:
            return

        try:
            normalized = validate_shared_directory(folder)

        except ValueError as error:
            QMessageBox.warning(
                dialog,
                "Invalid destination folder",
                str(error),
            )
            return

        destination_folder.setText(normalized)

    def clear_preferred_destination():
        if destination_mode.currentData() == "preferred":
            destination_mode.setCurrentIndex(
                destination_mode.findData("source")
            )

        destination_folder.clear()

    def update_destination_controls(*_unused):
        preferred = destination_mode.currentData() == "preferred"

        destination_folder.setEnabled(preferred)
        destination_browse.setEnabled(preferred)
        destination_clear.setEnabled(
            preferred and bool(destination_folder.text())
        )

        destination_folder.setToolTip(
            destination_folder.text() or "Not configured"
        )

    destination_browse.clicked.connect(choose_preferred_destination)
    destination_clear.clicked.connect(clear_preferred_destination)
    destination_folder.textChanged.connect(update_destination_controls)
    destination_mode.currentIndexChanged.connect(
        update_destination_controls
    )

    update_destination_controls()

    subfolder_group = QGroupBox("Destination subfolders")
    subfolder_layout = QVBoxLayout(subfolder_group)

    subfolder_form = QFormLayout()
    subfolder_layout.addLayout(subfolder_form)

    subfolder_mode = combo(
        "Destination subfolder:",
        [
            ("None", "none"),
            ("Named subfolder", "named"),
            ("Operation-specific subfolder", "operation"),
        ],
        values["KIM_DESTINATION_SUBFOLDER_MODE"],
        subfolder_form,
    )

    subfolder_mode.setToolTip(
        "Choose whether future derivative plans use a subfolder "
        "within the selected destination."
    )

    subfolder_name = QLineEdit(
        values["KIM_DESTINATION_SUBFOLDER_NAME"]
    )

    subfolder_name.setMaxLength(64)
    subfolder_name.setMaximumWidth(320)

    subfolder_name.setToolTip(
        "Enter a single folder name, not a directory path."
    )

    subfolder_form.addRow(
        "Subfolder name:",
        subfolder_name,
    )

    subfolder_preview = QLabel()
    subfolder_preview.setWordWrap(True)
    subfolder_preview.setTextFormat(Qt.PlainText)
    subfolder_preview.setTextInteractionFlags(
        Qt.TextSelectableByMouse
    )

    subfolder_layout.addWidget(subfolder_preview)

    def update_subfolder_preview(*_unused):
        mode = subfolder_mode.currentData()
        name = subfolder_name.text()

        subfolder_name.setEnabled(mode == "named")

        if mode == "named":
            valid = validated_setting(
                "KIM_DESTINATION_SUBFOLDER_NAME",
                name,
            )

            if valid is None:
                subfolder_preview.setText(
                    "Enter a valid subfolder name."
                )
                return

            relative = name + "/image_resized.jpg"

        elif mode == "operation":
            relative = "Resized/image_resized.jpg"

        else:
            relative = "image_resized.jpg"

        subfolder_preview.setText(
            "Example: " + relative
        )

    subfolder_mode.currentIndexChanged.connect(
        update_subfolder_preview
    )

    subfolder_name.textChanged.connect(
        update_subfolder_preview
    )

    update_subfolder_preview()

    subfolder_note = QLabel(
        "Subfolder preferences are saved but not yet "
        "applied to operations."
    )
    subfolder_note.setWordWrap(True)

    subfolder_layout.addWidget(subfolder_note)
    settings_layout.addWidget(subfolder_group)

    location_tab = QWidget()
    location_layout = QVBoxLayout(location_tab)
    location_layout.addWidget(page_heading(
        "Location and maps",
        "Configure geographic measurements and online map behavior.",
    ))

    location_form = QFormLayout()
    location_layout.addLayout(location_form)

    location_units = combo(
        "Image location units:",
        location_unit_choices(),
        location_unit_selection(values["KIM_LOCATION_UNITS"]),
        location_form,
    )
    original_location_selection = location_units.currentData()

    explanation = QLabel(
        "Overwriting originals is currently unavailable. "
        "Review Changes remains required before processing."
    )
    explanation.setWordWrap(True)
    settings_layout.addWidget(explanation)

    maps = QGroupBox("Maps")
    maps_layout = QVBoxLayout(maps)
    online_maps = QCheckBox("Load maps automatically")
    online_maps.setChecked(values["KIM_LOCATION_ONLINE_MAPS"] == "yes")
    maps_layout.addWidget(online_maps)
    online_maps.setToolTip(
        "Load OpenStreetMap tiles automatically when displaying maps."
    )
    map_privacy = QLabel(
        "Online map tiles are requested from an external map service. "
        "Leave automatic loading disabled to avoid automatic tile requests."
    )
    map_privacy.setWordWrap(True)
    maps_layout.addWidget(map_privacy)

    location_layout.addWidget(maps)
    location_layout.addStretch()

    processing_tab = QWidget()
    processing_layout = QVBoxLayout(processing_tab)

    processing_layout.addWidget(page_heading(
        "Image processing",
        "Configure default settings for image processing.",
    ))

    processing_widgets = {}

    # Existing operational web quality preferences.
    quality_group = QGroupBox("Web export quality")
    quality_layout = QVBoxLayout(quality_group)

    processing_form = QFormLayout()
    quality_layout.addLayout(processing_form)

    quality = {}

    for key, label in (
        ("KIM_WEB_QUALITY_JPEG", "JPEG quality:"),
        ("KIM_WEB_QUALITY_WEBP", "WebP quality:"),
        ("KIM_WEB_QUALITY_AVIF", "AVIF quality:"),
    ):
        widget = QSpinBox()
        widget.setRange(1, 100)
        widget.setValue(int(values[key]))
        processing_form.addRow(label, widget)
        quality[key] = widget

    quality_note = QLabel(
        "Quality values are format-specific and are not "
        "directly comparable between formats."
    )
    quality_note.setWordWrap(True)
    quality_layout.addWidget(quality_note)

    processing_layout.addWidget(quality_group)

    # Additional defaults are stored but not consumed by
    # processing workflows in this development increment.
    format_group = QGroupBox("Format-specific defaults")
    format_form = QFormLayout(format_group)

    jpeg_scan = combo(
        "JPEG encoding mode:",
        [
            ("Automatic (encoder default)", "auto"),
            ("Baseline", "baseline"),
            ("Progressive", "progressive"),
        ],
        values["KIM_PROCESSING_JPEG_SCAN"],
        format_form,
    )

    jpeg_scan.setToolTip(
        "Automatic uses the encoder default. "
        "Baseline uses conventional JPEG encoding. "
        "Progressive allows an image to appear at low detail "
        "and become sharper as it loads."
    )

    processing_widgets["KIM_PROCESSING_JPEG_SCAN"] = jpeg_scan

    jpeg_optimize = QCheckBox("Optimize JPEG encoding")

    jpeg_optimize.setChecked(
        values["KIM_PROCESSING_JPEG_OPTIMIZE"] == "yes"
    )

    jpeg_optimize.setToolTip(
        "Optimize JPEG entropy coding without changing "
        "the selected quality setting."
    )

    format_form.addRow("", jpeg_optimize)

    processing_widgets[
        "KIM_PROCESSING_JPEG_OPTIMIZE"
    ] = jpeg_optimize

    jp2_mode = combo(
        "JPEG 2000 encoding mode:",
        [
            ("Lossy", "lossy"),
            ("Lossless", "lossless"),
        ],
        values["KIM_PROCESSING_JP2_MODE"],
        format_form,
    )

    processing_widgets["KIM_PROCESSING_JP2_MODE"] = jp2_mode

    jp2_quality = QSpinBox()
    jp2_quality.setRange(1, 100)

    jp2_quality.setValue(
        int(values["KIM_PROCESSING_JP2_QUALITY"])
    )

    jp2_quality.setToolTip(
        "Quality used for lossy JPEG 2000 encoding."
    )

    format_form.addRow(
        "JPEG 2000 lossy quality:",
        jp2_quality,
    )

    processing_widgets[
        "KIM_PROCESSING_JP2_QUALITY"
    ] = jp2_quality

    def update_jp2_quality_state(*_unused):
        jp2_quality.setEnabled(
            jp2_mode.currentData() == "lossy"
        )

    jp2_mode.currentIndexChanged.connect(
        update_jp2_quality_state
    )

    update_jp2_quality_state()

    processing_layout.addWidget(format_group)

    resize_group = QGroupBox("Resize defaults")
    resize_form = QFormLayout(resize_group)

    resize_filter = combo(
        "Resampling algorithm:",
        [
            ("Automatic (ImageMagick default)", "auto"),
            ("Lanczos", "Lanczos"),
            ("Bicubic", "Cubic"),
            ("Nearest-neighbor", "Point"),
        ],
        values["KIM_PROCESSING_RESIZE_FILTER"],
        resize_form,
    )

    resize_filter.setToolTip(
        "Initial resampling algorithm for new resize operations."
    )

    processing_widgets[
        "KIM_PROCESSING_RESIZE_FILTER"
    ] = resize_filter

    processing_layout.addWidget(resize_group)

    transparency_group = QGroupBox("Transparency handling")
    transparency_layout = QVBoxLayout(transparency_group)
    transparency_form = QFormLayout()
    transparency_layout.addLayout(transparency_form)

    background_color = QLineEdit(
        values["KIM_PROCESSING_BACKGROUND"]
    )

    background_color.setReadOnly(True)
    background_color.setMaxLength(7)

    background_color.setFixedWidth(
        max(
            background_color.fontMetrics().horizontalAdvance(
                "#FFFFFF"
            ) + 32,
            background_color.minimumSizeHint().width(),
        )
    )

    background_color.setAccessibleName(
        "Transparency background color"
    )

    background_color.setToolTip(
        "Background used when an output cannot retain transparency."
    )

    background_row = QWidget()
    background_layout = QHBoxLayout(background_row)

    background_layout.setContentsMargins(0, 0, 0, 0)
    background_layout.setSpacing(6)

    background_swatch = QFrame()
    background_swatch.setFixedSize(26, 26)
    background_swatch.setFrameShape(QFrame.StyledPanel)

    background_choose = QPushButton("Choose color…")

    background_choose.setIcon(
        QIcon.fromTheme("color-management")
    )

    background_choose.setAccessibleName(
        "Choose transparency background color"
    )

    background_layout.addWidget(background_swatch)
    background_layout.addWidget(background_color)
    background_layout.addWidget(background_choose)
    background_layout.addStretch(1)

    transparency_form.addRow(
        "Background color:",
        background_row,
    )

    def update_background_swatch(*_unused):
        value = validated_setting(
            "KIM_PROCESSING_BACKGROUND",
            background_color.text(),
        )

        if value is None:
            value = PROCESSING_DEFAULTS[
                "KIM_PROCESSING_BACKGROUND"
            ]

        background_swatch.setStyleSheet(
            "background-color: " + value + ";"
        )

    def choose_background_color():
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QColorDialog

        initial = QColor(background_color.text())

        if not initial.isValid():
            initial = QColor("#FFFFFF")

        selected = QColorDialog.getColor(
            initial,
            dialog,
            "Choose transparency background color",
        )

        if selected.isValid():
            background_color.setText(
                selected.name().upper()
            )

    background_choose.clicked.connect(
        choose_background_color
    )

    background_color.textChanged.connect(
        update_background_swatch
    )

    update_background_swatch()

    processing_widgets[
        "KIM_PROCESSING_BACKGROUND"
    ] = background_color

    transparency_note = QLabel(
        "Used when converting transparent images to opaque formats."
    )
    transparency_note.setWordWrap(True)

    transparency_layout.addWidget(transparency_note)
    processing_layout.addWidget(transparency_group)

    def align_processing_forms():
        forms = (
            processing_form,
            format_form,
            resize_form,
            transparency_form,
        )

        labels = []

        for current_form in forms:
            current_form.setLabelAlignment(
                Qt.AlignRight | Qt.AlignVCenter
            )

            current_form.setFormAlignment(
                Qt.AlignLeft | Qt.AlignTop
            )

            current_form.setFieldGrowthPolicy(
                QFormLayout.FieldsStayAtSizeHint
            )

            for row in range(current_form.rowCount()):
                item = current_form.itemAt(
                    row,
                    QFormLayout.LabelRole,
                )

                if item is None:
                    continue

                label = item.widget()

                if isinstance(label, QLabel):
                    labels.append(label)

        if labels:
            label_width = max(
                label.sizeHint().width()
                for label in labels
            )

            for label in labels:
                label.setMinimumWidth(label_width)

        spinboxes = (
            *quality.values(),
            jp2_quality,
        )

        quality_width = max(
            max(
                widget.sizeHint().width(),
                widget.fontMetrics().horizontalAdvance("100")
                + 38,
            )
            for widget in spinboxes
        )

        for widget in spinboxes:
            widget.setFixedWidth(quality_width)

        # The three form-only groups and the two groups
        # containing nested form layouts should have the
        # same effective left and right content margins.
        for current_form in (
            processing_form,
            transparency_form,
        ):
            current_form.setContentsMargins(0, 0, 0, 0)

    align_processing_forms()

    processing_pending_note = QLabel(
        "New processing defaults are saved but not yet "
        "applied to operations."
    )

    processing_pending_note.setWordWrap(True)
    processing_layout.addWidget(processing_pending_note)

    processing_layout.addStretch()



    copyright_tab = CopyrightProfilesTab(values)

    copyright_form = copyright_tab.form

    copyright_widgets = {
        "KIM_COPYRIGHT_CREATOR": copyright_tab.creator,
        "KIM_COPYRIGHT_NOTICE": copyright_tab.notice,
        "KIM_COPYRIGHT_USAGE_RIGHTS": copyright_tab.rights,
    }

    settings_layout.addStretch()
    tabs.addTab(settings_tab, "Settings")

    completion_tab = QWidget()
    completion_layout = QVBoxLayout(completion_tab)

    completion_layout.addWidget(page_heading(
        "After Report and notifications",
        "Choose how KIMng reports the results of completed operations.",
    ))

    report_group = QGroupBox("After Report")
    report_layout = QVBoxLayout(report_group)
    report_layout.setSpacing(8)

    report_form = QFormLayout()
    report_layout.addLayout(report_form)

    after_report_mode = combo(
        "Open After Report:",
        [
            ("Always", "always"),
            ("Only when warnings or errors occur", "issues"),
            ("Never automatically", "never"),
        ],
        values["KIM_AFTER_REPORT_MODE"],
        report_form,
    )

    after_report_mode.setAccessibleName(
        "Automatically open After Report"
    )

    after_report_mode.setToolTip(
        "Choose when the detailed processing results "
        "window opens automatically."
    )

    completion_open = QCheckBox(
        "Offer to open destination folders"
    )

    completion_open.setChecked(
        values["KIM_AFTER_REPORT_DESTINATIONS"] == "yes"
    )

    completion_open.setToolTip(
        "Include destination-opening controls in the "
        "After Report. Folders are not opened automatically."
    )

    report_layout.addWidget(completion_open)

    after_report_details = QCheckBox(
        "Expand execution details automatically"
    )

    after_report_details.setChecked(
        values["KIM_AFTER_REPORT_DETAILS"] == "yes"
    )

    after_report_details.setToolTip(
        "Show individual processing results when "
        "the After Report opens."
    )

    report_layout.addWidget(after_report_details)
    completion_layout.addWidget(report_group)

    notification_group = QGroupBox(
        "Desktop notifications"
    )

    notification_layout = QVBoxLayout(
        notification_group
    )
    notification_layout.setSpacing(8)

    completion_form = QFormLayout()

    notification_layout.addLayout(
        completion_form
    )

    completion_notify = combo(
        "Show notifications:",
        [
            ("Always", "always"),
            ("Only when KIMng is inactive", "inactive"),
            ("Never", "never"),
        ],
        values["KIM_COMPLETION_NOTIFY"],
        completion_form,
    )

    completion_notify.setAccessibleName(
        "Desktop completion notifications"
    )

    completion_notify.setToolTip(
        "Use the native desktop notification system "
        "to report processing results."
    )

    completion_sound = QCheckBox(
        "Play completion sound"
    )

    completion_sound.setChecked(
        values["KIM_COMPLETION_SOUND"] == "yes"
    )

    completion_sound.setToolTip(
        "Play the desktop notification sound "
        "when reporting a completed operation."
    )

    notification_layout.addWidget(completion_sound)
    completion_layout.addWidget(notification_group)



    completion_layout.addStretch()

    tabs.addTab(completion_tab, "After Report")
    tabs.addTab(processing_tab, "Image processing")

    # Keep general preferences separate from output filename customization.
    names_tab = QWidget()
    names_layout = QVBoxLayout(names_tab)
    names_layout.addWidget(page_heading(
        "Output filenames",
        "Customize the labels KIMng adds to filenames automatically. "
        "Filenames you choose yourself are not changed.",
    ))

    affix = QComboBox()
    affix.addItem("Suffix (image_web.jpg)", "suffix")
    affix.addItem("Prefix (web_image.jpg)", "prefix")
    affix.setCurrentIndex(
        max(0, affix.findData(values["KIM_NAME_AFFIX_POSITION"]))
    )
    names_layout.addWidget(QLabel("Label position:"))
    affix.setMaximumWidth(360)
    names_layout.addWidget(affix, 0, Qt.AlignLeft)

    collision_group = QGroupBox("Filename collisions")
    collision_layout = QVBoxLayout(collision_group)

    collision_form = QFormLayout()
    collision_layout.addLayout(collision_form)

    collision_policy = combo(
        "If a planned filename already exists:",
        [
            ("Append a sequence number", "number"),
            ("Skip the image", "skip"),
            ("Require conflict resolution", "block"),
        ],
        values["KIM_FILENAME_COLLISION_POLICY"],
        collision_form,
    )

    collision_preview = QLabel()
    collision_preview.setWordWrap(True)
    collision_preview.setTextFormat(Qt.PlainText)

    collision_layout.addWidget(collision_preview)

    def update_collision_preview(*_unused):
        descriptions = {
            "number": (
                "Example: image_resized_2.jpg"
            ),
            "skip": (
                "The conflicting image is skipped."
            ),
            "block": (
                "Resolve the filename conflict before applying."
            ),
        }

        collision_preview.setText(
            descriptions[collision_policy.currentData()]
        )

    collision_policy.currentIndexChanged.connect(
        update_collision_preview
    )

    update_collision_preview()

    collision_note = QLabel(
        "This preference applies to planning only and is "
        "not yet active. Existing collision protection "
        "remains unchanged."
    )

    collision_note.setWordWrap(True)
    collision_layout.addWidget(collision_note)

    names_layout.addWidget(collision_group)

    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    content = QWidget()
    names_form = QFormLayout(content)
    names_form.setLabelAlignment(
        Qt.AlignLeft | Qt.AlignVCenter
    )
    names_form.setFormAlignment(
        Qt.AlignLeft | Qt.AlignTop
    )
    names_form.setFieldGrowthPolicy(
        QFormLayout.AllNonFixedFieldsGrow
    )
    names_form.setRowWrapPolicy(
        QFormLayout.WrapLongRows
    )
    names_form.setHorizontalSpacing(18)
    names_form.setVerticalSpacing(8)

    content.setMaximumWidth(920)
    scroll.setAlignment(Qt.AlignLeft | Qt.AlignTop)

    affix_widgets = {}
    affix_previews = {}

    def filename_group(title):
        heading = QLabel(title)
        font = heading.font()
        font.setBold(True)
        heading.setFont(font)

        section = QWidget()
        section_layout = QVBoxLayout(section)
        section_layout.setContentsMargins(0, 10, 0, 4)
        section_layout.setSpacing(6)
        section_layout.addWidget(heading)

        separator = QFrame()
        separator.setFrameShape(QFrame.HLine)
        separator.setFrameShadow(QFrame.Sunken)
        section_layout.addWidget(separator)

        names_form.addRow(section)

    filename_group("Image operations")

    for tag, description, extension, separator in AFFIX_ITEMS:
        if tag == "transcoded":
            filename_group("Video and slideshow operations")
        key = "KIM_AFFIX_" + tag.upper().replace("-", "_")
        label_widget = QLineEdit(values[key])
        label_widget.setMaxLength(32)
        label_widget.setAccessibleName(description + " filename label")

        # Size the editor for its actual maximum value.
        metrics = label_widget.fontMetrics()
        field_width = metrics.horizontalAdvance("M" * 32) + 24

        label_widget.setMaximumWidth(
            min(330, field_width)
        )
        label_widget.setMinimumWidth(100)
        label_widget.setToolTip(
            "1–32 characters: letters, numbers, _ and -"
        )

        preview = QLabel()
        preview.setWordWrap(True)
        preview.setTextInteractionFlags(Qt.TextSelectableByMouse)

        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(18)

        preview.setMinimumWidth(0)
        preview.setForegroundRole(QPalette.WindowText)

        row_layout.addWidget(label_widget, 1)
        row_layout.addWidget(preview, 2)

        names_form.addRow(description + ":", row)
        affix_widgets[key] = label_widget
        affix_previews[key] = (preview, extension, separator, tag)

    scroll.setWidget(content)
    names_layout.addWidget(scroll)

    def update_filename_previews(*_unused):
        prefix = affix.currentData() == "prefix"

        for key, widget in affix_widgets.items():
            preview, extension, separator, tag = affix_previews[key]
            value = widget.text()

            if not AFFIX_PATTERN.fullmatch(value):
                preview.setText(
                    "Invalid label: use 1–32 letters, digits, _ or -"
                )
                continue

            sample = "video" if tag in {
                "transcoded", "frame", "thumbnail", "contact-sheet",
                "audio", "muted", "animated",
            } else "image"

            if tag == "frame":
                value += "-00-01-30"

            filename = (
                f"{value}{separator}{sample}.{extension}"
                if prefix else
                f"{sample}{separator}{value}.{extension}"
            )
            preview.setText(filename)

    affix.currentIndexChanged.connect(update_filename_previews)
    for widget in affix_widgets.values():
        widget.textChanged.connect(update_filename_previews)

    update_filename_previews()
    tabs.addTab(names_tab, "Output filenames")

    metadata_page = QWidget()
    metadata_page_layout = QVBoxLayout(metadata_page)

    metadata_page_layout.addWidget(page_heading(
        "Metadata",
        "Configure metadata reading, synchronization and privacy.",
    ))

    metadata_sections = QTabWidget()

    metadata_tab = MetadataSettingsTab(preferences)

    # The outer page supplies the shared heading.
    # Remove only the original reading page heading.
    original_heading = metadata_tab.layout().takeAt(0)

    if original_heading is not None:
        heading_widget = original_heading.widget()

        if heading_widget is not None:
            heading_widget.hide()
            heading_widget.deleteLater()

    privacy_tab = MetadataPrivacyProfilesTab(values)

    metadata_sections.addTab(
        metadata_tab,
        "Reading and synchronization",
    )

    metadata_sections.addTab(
        privacy_tab,
        "Privacy profiles",
    )

    metadata_page_layout.addWidget(metadata_sections, 1)

    tabs.addTab(metadata_page, "Metadata")
    tabs.addTab(copyright_tab, "Copyright and rights")
    tabs.addTab(location_tab, "Location and maps")

    restoration_tab = ConfigurationRestorationTab(
        path,
        preferences,
        dialog,
    )

    restoration_tab.retention.setCurrentIndex(
        restoration_tab.retention.findData(
            values["KIM_CHECKPOINT_RETENTION"]
        )
    )

    tabs.addTab(
        restoration_tab,
        "Configuration Backup/Restore",
    )

    system_tab = SystemInformationTab(path)
    tabs.addTab(system_tab, "System information")

    map_cache_group = system_tab.create_map_cache_group()

    location_layout.insertWidget(
        location_layout.count() - 1,
        map_cache_group,
    )

    maps.setMaximumWidth(680)

    def refresh_location_cache(index):
        if tabs.widget(index) is location_tab:
            system_tab.refresh_map_cache()

    tabs.currentChanged.connect(
        refresh_location_cache
    )


    about_tab = QWidget()
    about_layout = QVBoxLayout(about_tab)

    about_scroll = QScrollArea()
    about_scroll.setWidgetResizable(True)
    about_scroll.setFrameShape(QFrame.NoFrame)
    about_scroll.setAlignment(Qt.AlignLeft | Qt.AlignTop)

    about_content = QWidget()
    about_content.setMaximumWidth(820)

    content_layout = QVBoxLayout(about_content)
    content_layout.setSpacing(14)

    resource_root = Path(about_path).resolve().parent

    def about_resource(relative):
        for base in (
            resource_root,
            resource_root.parent,
            resource_root.parent.parent,
        ):
            candidate = base / relative

            if candidate.is_file():
                return candidate

        return resource_root / relative

    header = QHBoxLayout()
    header.setSpacing(20)

    logo = QLabel()
    logo.setAlignment(Qt.AlignCenter)
    logo.setFixedSize(112, 112)

    # Use the existing raster branding asset because QtSvg
    # does not support every element in the approved source SVG.
    logo_path = about_resource("docs/images/kimng-brand-icon.png")

    if logo_path.is_file():
        icon = QIcon(str(logo_path))

        if not icon.isNull():
            logo.setPixmap(icon.pixmap(100, 100))

    header.addWidget(logo)

    identity = QVBoxLayout()

    name = QLabel("KIMng")
    font = name.font()
    font.setBold(True)
    font.setPointSizeF(max(font.pointSizeF(), 10) * 2.3)
    name.setFont(font)
    identity.addWidget(name)

    tagline = QLabel("Image tools, right where you need them.")
    tagline.setWordWrap(True)
    identity.addWidget(tagline)
    identity.addWidget(QLabel("For KDE Plasma 6 and Dolphin"))

    header.addLayout(identity, 1)
    content_layout.addLayout(header)

    description = QLabel(
        "Image processing, conversion, organization, metadata "
        "and reusable workflows integrated directly into Dolphin."
    )
    description.setWordWrap(True)
    content_layout.addWidget(description)

    build_group = QGroupBox("Build information")
    build_form = QFormLayout(build_group)
    build = build_information()

    for label, key in (
        ("Release status:", "release"),
        ("Git revision:", "revision"),
        ("Source status:", "checkout"),
        ("Build ID:", "build"),
    ):
        value = QLabel(build[key])
        value.setTextFormat(Qt.PlainText)
        value.setWordWrap(True)
        value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        build_form.addRow(label, value)

    content_layout.addWidget(build_group)

    project_group = QGroupBox("Project")
    project_layout = QVBoxLayout(project_group)

    for url, label in (
        (
            "https://github.com/codesterribly/kim6",
            "KIMng source code and project updates",
        ),
        (
            "https://github.com/KIM-6/kim6",
            "Original KIM6 project",
        ),
    ):
        link = QLabel(f'<a href="{url}">{label}</a>')
        link.setOpenExternalLinks(True)
        project_layout.addWidget(link)

    project_layout.addWidget(
        QLabel("Free and open-source software.")
    )
    content_layout.addWidget(project_group)

    credits_group = QGroupBox("Contributors and acknowledgments")
    credits_layout = QVBoxLayout(credits_group)

    credits = Path(about_path).read_text(
        encoding="utf-8"
    ).partition("\nProject updates:")[0].strip()

    credits_label = QLabel(credits)
    credits_label.setTextFormat(Qt.PlainText)
    credits_label.setWordWrap(True)
    credits_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

    credits_layout.addWidget(credits_label)
    content_layout.addWidget(credits_group)
    content_layout.addStretch()

    about_scroll.setWidget(about_content)
    about_layout.addWidget(about_scroll, 1)
    tabs.addTab(about_tab, "About")

    news_tab = QWidget()
    news_layout = QVBoxLayout(news_tab)

    news_layout.addWidget(page_heading(
        "What's new",
        "Changes documented for this KIMng development build.",
    ))

    news_view = QTextBrowser()
    news_view.setMaximumWidth(900)
    news_view.setFrameShape(QFrame.NoFrame)
    news_view.setOpenLinks(False)
    news_view.setOpenExternalLinks(False)

    changelog = about_resource("CHANGELOG.md")

    if changelog.is_file():
        news_view.setMarkdown(
            changelog.read_text(encoding="utf-8", errors="replace")
        )
    else:
        news_view.setPlainText("Installed release notes are unavailable.")

    news_layout.addWidget(news_view, 1)
    tabs.addTab(news_tab, "What's new")



    # License and manual tabs supplement the existing menu actions.
    resource_dir = Path(about_path).resolve().parent

    def find_resource(relative):
        candidates = [
            resource_dir / relative,
            resource_dir.parent / relative,
            resource_dir.parent.parent / relative,
        ]
        return next(
            (p for p in candidates if p.is_file()),
            candidates[0],
        )

    license_path = find_resource("LICENSE.md")
    manual_path = find_resource("docs/index.html")

    license_tab = QWidget()
    license_layout = QVBoxLayout(license_tab)
    license_view = QTextEdit()
    license_view.setReadOnly(True)

    if license_path.is_file():
        license_view.setPlainText(
            license_path.read_text(encoding="utf-8", errors="replace")
        )
    else:
        license_view.setPlainText("Installed license not found.")

    license_layout.addWidget(license_view)
    tabs.addTab(license_tab, "License")

    manual_tab = QWidget()
    manual_layout = QVBoxLayout(manual_tab)
    manual_status = QLabel()
    manual_status.setWordWrap(True)
    manual_layout.addWidget(manual_status)

    manual_view = None
    manual_web_view = None

    if manual_path.is_file():
        try:
            from PySide6.QtWebEngineWidgets import QWebEngineView
            manual_view = QWebEngineView()
            manual_view.setUrl(QUrl.fromLocalFile(str(manual_path)))
            manual_web_view = manual_view
            manual_status.hide()
        except (ImportError, RuntimeError):
            manual_view = QTextBrowser()
            manual_view.setOpenExternalLinks(True)
            markdown_path = find_resource("README.md")
            manual_view.setSearchPaths([
                str(markdown_path.parent),
                str(markdown_path.parent / "docs"),
            ])
            manual_view.setStyleSheet(
                "QTextBrowser { font-size: 14px; "
                "padding: 20px 28px; }"
            )
            if markdown_path.is_file():
                manual_view.setMarkdown(
                    markdown_path.read_text(
                        encoding="utf-8", errors="replace"
                    )
                )
            else:
                manual_view.setPlainText(
                    "The installed Markdown guide is unavailable."
                )
            manual_status.setText(
                "NOTE: Full HTML rendering is unavailable in this viewer session, so KIMng is displaying the Markdown version of the README. Use Open in Browser for the complete illustrated User Guide."
            )

        manual_layout.addWidget(manual_view, 1)
    else:
        manual_status.setText("Installed HTML User Guide not found.")

    manual_controls = QHBoxLayout()
    if manual_web_view is not None:
        add_history_controls(manual_controls, manual_web_view)
    manual_controls.addStretch()

    open_browser = QPushButton("Open in browser…")
    open_browser.setObjectName("manualOpenBrowser")
    open_browser.setAutoDefault(False)
    open_browser.setEnabled(manual_path.is_file())

    def launch_manual_browser():
        if not QDesktopServices.openUrl(
            current_guide_url(
                manual_web_view,
                QUrl.fromLocalFile(str(manual_path)),
            )
        ):
            QMessageBox.warning(
                dialog,
                "KIMng User Guide",
                "Could not launch a browser.",
            )

    open_browser.clicked.connect(launch_manual_browser)
    manual_controls.addWidget(open_browser)
    manual_layout.addLayout(manual_controls)

    tabs.addTab(manual_tab, "User guide")

    searchable_controls = []

    def register_setting(page, control, label, keywords="", marker=None):
        accessible_label = label.rstrip(":")

        if not control.accessibleName():
            control.setAccessibleName(accessible_label)

        searchable_controls.append((
            page,
            control,
            label.rstrip(":"),
            keywords.casefold(),
            marker if marker is not None else control,
        ))

    def register_form_setting(
        page, target_form, control, fallback, keywords=""
    ):
        label_widget = target_form.labelForField(control)
        label = (
            label_widget.text()
            if isinstance(label_widget, QLabel)
            else fallback
        )
        register_setting(
            page,
            control,
            label,
            keywords,
            label_widget,
        )

    register_form_setting(
        settings_tab, form, policy,
        "Output policy",
        "create overwrite original safety derivative prompt",
    )

    register_form_setting(
        settings_tab, form, destination_mode,
        "Default destination",
        "output directory folder location derivative shared source",
    )

    register_setting(
        settings_tab,
        destination_browse,
        "Preferred destination folder",
        "output browse shared folder directory path",
        form.labelForField(destination_row),
    )

    register_form_setting(
        settings_tab,
        subfolder_form,
        subfolder_mode,
        "Destination subfolder",
        "output directory operation named subfolder destination",
    )

    register_form_setting(
        settings_tab,
        subfolder_form,
        subfolder_name,
        "Subfolder name",
        "custom destination directory folder name",
    )

    register_form_setting(
        names_tab,
        collision_form,
        collision_policy,
        "Filename collision handling",
        "duplicate existing file conflict numbering skip block",
    )

    register_form_setting(
        completion_tab, report_form, after_report_mode,
        "Automatically open After Report",
        "after action report results warnings errors "
        "success processing popup completion",
    )

    register_setting(
        completion_tab,
        completion_open,
        completion_open.text(),
        "dolphin folder destination output report browse",
    )

    register_setting(
        completion_tab,
        after_report_details,
        after_report_details.text(),
        "execution details per image results expand "
        "processing report log",
    )

    register_form_setting(
        completion_tab, completion_form, completion_notify,
        "Desktop notifications",
        "alert finished desktop inactive batch kde",
    )

    register_setting(
        completion_tab,
        completion_sound,
        completion_sound.text(),
        "audio notification alert finished sound",
    )

    for key, widget in quality.items():
        format_name = key.rsplit("_", 1)[-1]
        register_form_setting(
            processing_tab,
            processing_form,
            widget,
            f"{format_name} export quality",
            f"{format_name} encoder compression web quality "
            + ("jpg" if format_name == "JPEG" else ""),
        )

    for key, widget in processing_widgets.items():
        register_setting(
            processing_tab,
            widget,
            PROCESSING_LABELS[key],
            "image processing encoding conversion resize "
            "resampling quality transparency background color",
        )

    register_setting(
        names_tab,
        affix,
        "Filename label position",
        "prefix suffix naming output",
    )

    for tag, description, extension, separator in AFFIX_ITEMS:
        key = "KIM_AFFIX_" + tag.upper().replace("-", "_")
        widget = affix_widgets[key]

        row_widget = widget.parentWidget()
        label_widget = names_form.labelForField(row_widget)

        register_setting(
            names_tab,
            widget,
            description + " filename label",
            f"{tag} {extension} prefix suffix naming output "
            + (
                "flop horizontal flip"
                if tag == "flipped_horizontal"
                else ""
            ),
            label_widget,
        )

    register_setting(
        metadata_page,
        metadata_tab.sources,
        "Metadata reading priority",
        "embedded exif xmp iptc iim sidecar order source",
    )
    register_setting(
        metadata_page,
        metadata_tab.sync_default,
        metadata_tab.sync_default.text(),
        "metadata synchronization iptc xmp edit planner",
    )

    register_setting(
        metadata_page,
        privacy_tab.selector,
        "Active metadata privacy profile",
        "privacy removal custom profile public sharing",
    )

    register_setting(
        metadata_page,
        privacy_tab.add_fields_button,
        "Add metadata fields",
        "privacy additional custom exif iptc xmp tag selector",
    )

    register_setting(
        metadata_page,
        privacy_tab.strategy,
        "Metadata removal strategy",
        "remove all metadata except keep preserve fields",
    )

    for key, label in PRIVACY_FIELDS:
        register_setting(
            metadata_page,
            privacy_tab.profile_fields,
            label,
            "metadata privacy remove preserve " + key,
        )

    register_setting(
        copyright_tab,
        copyright_tab.selector,
        "Active copyright profile",
        "photographer creator identity rights profile "
        "copyright personal professional client",
    )

    for key, widget in copyright_widgets.items():
        register_form_setting(
            copyright_tab,
            copyright_form,
            widget,
            key,
            "copyright rights creator artist author ownership",
        )

    register_form_setting(
        location_tab,
        location_form,
        location_units,
        "Image location units",
        "gps coordinates geographic metric imperial distance",
    )
    register_setting(
        location_tab,
        online_maps,
        online_maps.text(),
        "gps maps online offline openstreetmap privacy tiles",
    )

    register_setting(
        system_tab,
        system_tab.information,
        "System information",
        "installation dependency version codec format capability "
        "python qt pyside imagemagick exiftool ffmpeg jpeg xl "
        "dolphin registration diagnostics disk space",
    )
    register_setting(
        system_tab,
        system_tab.copy_button,
        "Copy to Clipboard",
        "plaintext text copy clipboard system diagnostics hdr gain map motion photo jpeg xl heic specialized capabilities preservation gif apng svg pdf",
    )

    register_setting(
        system_tab,
        system_tab.report_button,
        "Support report",
        "diagnostics copy save export report troubleshooting privacy",
    )
    register_setting(
        location_tab,
        system_tab.clear_button,
        "Clear map cache",
        "storage cache cleanup openstreetmap tiles disk",
    )

    override_keys = {
        "KIM_POLICY",
        "KIM_NAME_AFFIX_POSITION",
        *AFFIX_DEFAULTS,
        *copyright_widgets,
        *quality,
    }

    override_labels = {
        "KIM_POLICY": "Output policy",
        "KIM_NAME_AFFIX_POSITION": "Filename label position",
    }

    for tag, description, extension, separator in AFFIX_ITEMS:
        key = "KIM_AFFIX_" + tag.upper().replace("-", "_")
        override_labels[key] = description + " filename label"

    for key in copyright_widgets:
        override_labels[key] = key.removeprefix(
            "KIM_COPYRIGHT_"
        ).replace("_", " ").title()

    for key in quality:
        override_labels[key] = (
            key.rsplit("_", 1)[-1] + " export quality"
        )

    active_overrides = {
        key: os.environ[key]
        for key in sorted(override_keys)
        if key in os.environ
    }

    if active_overrides:
        overrides_group = QGroupBox("Environment overrides")
        overrides_group.setMaximumWidth(680)

        overrides_layout = QVBoxLayout(overrides_group)

        override_note = QLabel(
            "These environment variables are present in the current "
            "session. Applicable workflows may use their values "
            "instead of saved preferences."
        )
        override_note.setWordWrap(True)
        overrides_layout.addWidget(override_note)

        override_form = QFormLayout()
        override_form.setRowWrapPolicy(QFormLayout.WrapLongRows)

        for key, value in active_overrides.items():
            normalized = validated_setting(key, value)

            # Do not evaluate shell syntax or render rich text.
            display = value if len(value) <= 200 else value[:200] + "..."

            if normalized is None:
                display += " (invalid preference value)"

            value_label = QLabel(display)
            value_label.setTextFormat(Qt.PlainText)
            value_label.setWordWrap(True)
            value_label.setTextInteractionFlags(
                Qt.TextSelectableByMouse
            )
            value_label.setToolTip(key)

            override_form.addRow(
                override_labels.get(key, key) + ":",
                value_label,
            )

        overrides_layout.addLayout(override_form)

        settings_layout.insertWidget(
            settings_layout.count() - 1,
            overrides_group,
        )

        register_setting(
            settings_tab,
            overrides_group,
            "Environment overrides",
            "environment variable effective value override configuration",
        )

    register_setting(
        restoration_tab,
        restoration_tab.retention,
        "Automatic checkpoint retention",
        "backup history recovery keep limit retention",
    )

    register_setting(
        restoration_tab,
        restoration_tab.cleanup_button,
        "Clean up automatic checkpoints",
        "backup cleanup delete older history retention",
    )

    register_setting(
        restoration_tab,
        restoration_tab.reset_button,
        "Reset all preferences",
        "restore factory defaults reset configuration recovery",
    )

    register_setting(
        restoration_tab,
        restoration_tab.create_button,
        "Create configuration checkpoint",
        "backup snapshot recovery save configuration preferences",
    )

    register_setting(
        restoration_tab,
        restoration_tab.restore_button,
        "Restore configuration checkpoint",
        "restore recovery previous settings rollback undo",
    )

    register_setting(
        restoration_tab,
        restoration_tab.import_button,
        "Import configuration checkpoint",
        "configuration import settings recovery",
    )

    register_setting(
        restoration_tab,
        restoration_tab.export_button,
        "Export configuration checkpoint",
        "configuration export portable preferences backup",
    )

    category_information = {
        "Configuration Backup/Restore": (
            "Configuration Backup/Restore",
            "document-revert",
            "configuration checkpoints backup restore recovery "
            "snapshot history import export previous settings",
        ),
        "Settings": (
            "General",
            "configure",
            "output policy create overwrite original files prompt safety",
        ),
        "After Report": (
            "After Report",
            "preferences-desktop-notification",
            "after action report completion notification "
            "finished batch sound alert dolphin destination "
            "results warnings errors execution details",
        ),
        "Image processing": (
            "Image processing",
            "image-x-generic",
            "jpeg jpg webp avif export quality compression encoder",
        ),
        "Output filenames": (
            "Output filenames",
            "document-edit",
            "filename naming prefix suffix affix labels "
            "resize crop rotate flip flop compress convert "
            "rename metadata video audio slideshow",
        ),
        "Metadata": (
            "Metadata",
            "document-properties",
            "exif iptc xmp sidecar reading priority "
            "synchronization browser editor privacy profiles "
            "remove preserve copyright attribution gps equipment",
        ),
        "Copyright and rights": (
            "Copyright and rights",
            "document-sign",
            "copyright creator artist author usage rights ownership",
        ),
        "Location and maps": (
            "Location and maps",
            "mark-location",
            "gps geographic coordinates maps openstreetmap "
            "online offline privacy imperial metric units",
        ),
        "System information": (
            "System information",
            "computer",
            "diagnostics system installation version dependency "
            "capabilities formats cache storage support report",
        ),
        "About": (
            "About",
            "help-about",
            "version contributors credits project information",
        ),
        "What's new": (
            "What's new",
            "document-new",
            "release notes changelog changes updates features history",
        ),
        "License": (
            "License",
            "text-x-generic",
            "license gpl free software legal",
        ),
        "User guide": (
            "User guide",
            "help-contents",
            "manual guide documentation help instructions",
        ),
    }

    navigation_items = []
    reference_items = []
    preference_items = []

    separator_item = QListWidgetItem()
    separator_item.setFlags(Qt.NoItemFlags)

    separator_frame = QFrame()
    separator_frame.setFrameShape(QFrame.HLine)
    separator_frame.setFrameShadow(QFrame.Sunken)
    separator_frame.setContentsMargins(8, 4, 8, 4)

    for index in range(tabs.count()):
        tab_name = tabs.tabText(index)

        if tab_name == "System information":
            navigation.addItem(separator_item)
            separator_item.setSizeHint(
                separator_frame.sizeHint()
            )
            navigation.setItemWidget(
                separator_item,
                separator_frame,
            )

        label, icon_name, keywords = category_information[tab_name]

        item = QListWidgetItem(
            QIcon.fromTheme(icon_name),
            label,
        )
        item.setData(Qt.UserRole, index)
        item.setData(
            Qt.AccessibleTextRole,
            label,
        )
        item.setData(
            Qt.UserRole + 1,
            f"{label} {keywords}".casefold(),
        )
        navigation.addItem(item)
        navigation_items.append(item)

        if tab_name in (
            "System information", "About", "What's new",
            "License", "User guide"
        ):
            reference_items.append(item)
        else:
            preference_items.append(item)

    def navigate_to_item(current, previous=None):
        if (
            current is not None
            and current is not separator_item
            and not current.isHidden()
        ):
            tabs.setCurrentIndex(current.data(Qt.UserRole))

    navigation.currentItemChanged.connect(navigate_to_item)

    from PySide6.QtGui import QColor, QFontMetrics
    from PySide6.QtWidgets import (
        QStyledItemDelegate,
        QStyleOptionViewItem,
        QStyle,
    )

    validation_error_role = int(Qt.UserRole) + 51

    class SettingsCategoryDelegate(QStyledItemDelegate):
        """Preserve native category rendering and mark invalid pages."""

        def paint(self, painter, option, index):
            if not index.data(validation_error_role):
                super().paint(painter, option, index)
                return

            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)

            style = (
                opt.widget.style()
                if opt.widget is not None
                else navigation.style()
            )

            text_rect = style.subElementRect(
                QStyle.SE_ItemViewItemText,
                opt,
                opt.widget,
            )

            metrics = QFontMetrics(opt.font)
            marker = " *"
            marker_width = metrics.horizontalAdvance(marker)

            # Reserve room for the marker when the category is elided.
            label = metrics.elidedText(
                opt.text,
                opt.textElideMode,
                max(0, text_rect.width() - marker_width),
            )

            # Render the normal native item background, icon and focus.
            opt.text = ""
            style.drawControl(
                QStyle.CE_ItemViewItem,
                opt,
                painter,
                opt.widget,
            )

            painter.save()

            try:
                painter.setClipRect(text_rect)
                painter.setFont(opt.font)

                selected = bool(
                    opt.state & QStyle.State_Selected
                )

                role = (
                    opt.palette.ColorRole.HighlightedText
                    if selected
                    else opt.palette.ColorRole.Text
                )

                painter.setPen(opt.palette.color(role))

                baseline = (
                    text_rect.y()
                    + (text_rect.height() - metrics.height()) // 2
                    + metrics.ascent()
                )

                x = text_rect.x()

                painter.drawText(x, baseline, label)

                painter.setPen(QColor("#da4453"))

                painter.drawText(
                    x + metrics.horizontalAdvance(label),
                    baseline,
                    marker,
                )
            finally:
                painter.restore()

    navigation.setItemDelegate(
        SettingsCategoryDelegate(navigation)
    )


    def synchronize_navigation(index):
        if not 0 <= index < len(navigation_items):
            return

        item = navigation_items[index]

        # Programmatic navigation, including validation failures, must
        # always be able to reveal the relevant category.
        if item.isHidden():
            search.clear()

        navigation.setCurrentItem(item)

    highlighted = None

    def clear_search_highlight():
        nonlocal highlighted

        if highlighted is None:
            return

        widget, palette, auto_fill = highlighted

        widget.setPalette(palette)
        widget.setAutoFillBackground(auto_fill)

        highlighted = None

    def highlight_setting(widget):
        nonlocal highlighted

        clear_search_highlight()

        original_palette = widget.palette()
        original_fill = widget.autoFillBackground()

        palette = QPalette(original_palette)

        palette.setColor(
            QPalette.Window,
            original_palette.color(QPalette.Highlight),
        )
        palette.setColor(
            QPalette.WindowText,
            original_palette.color(QPalette.HighlightedText),
        )

        palette.setColor(
            QPalette.Base,
            original_palette.color(QPalette.Highlight),
        )
        palette.setColor(
            QPalette.Text,
            original_palette.color(QPalette.HighlightedText),
        )

        highlighted = (
            widget,
            original_palette,
            original_fill,
        )

        widget.setPalette(palette)
        widget.setAutoFillBackground(True)

    def activate_search_result(item):
        if item is None:
            return

        result_index = item.data(Qt.UserRole)

        if result_index is None:
            return

        page, control, label, keywords, marker = (
            searchable_controls[result_index]
        )

        tabs.setCurrentWidget(page)

        if page is metadata_page:
            if (
                control is privacy_tab
                or privacy_tab.isAncestorOf(control)
            ):
                metadata_sections.setCurrentWidget(
                    privacy_tab
                )
            else:
                metadata_sections.setCurrentWidget(
                    metadata_tab
                )

        # Scroll controls in long pages into view using Qt itself.
        ancestor = control.parentWidget()

        while ancestor is not None:
            if isinstance(ancestor, QScrollArea):
                ancestor.ensureWidgetVisible(
                    control, 12, 24
                )
                break
            ancestor = ancestor.parentWidget()

        highlight_setting(marker)

        if (
            control.isEnabled()
            and control.focusPolicy() != Qt.NoFocus
        ):
            control.setFocus(Qt.ShortcutFocusReason)
        else:
            # Some search targets are groups or read-only
            # information rather than interactive controls.
            # Move to the first eligible control inside them.
            for child in control.findChildren(QWidget):
                if (
                    child.isVisible()
                    and child.isEnabled()
                    and child.focusPolicy() & Qt.TabFocus
                ):
                    child.setFocus(Qt.ShortcutFocusReason)
                    break

    def activate_first_search_result():
        if search_results.count():
            search_results.setCurrentRow(0)
            activate_search_result(
                search_results.currentItem()
            )

    search_results.itemActivated.connect(
        activate_search_result
    )
    search_results.itemClicked.connect(
        activate_search_result
    )
    search.returnPressed.connect(
        activate_first_search_result
    )

    def filter_navigation(text):
        clear_search_highlight()
        search_results.clear()

        terms = text.casefold().split()
        matched_pages = set()

        if terms:
            for result_index, entry in enumerate(
                searchable_controls
            ):
                page, control, label, keywords, marker = entry

                page_name = tabs.tabText(
                    tabs.indexOf(page)
                )

                category_label = category_information[
                    page_name
                ][0]

                haystack = (
                    f"{label} {category_label} {keywords}"
                ).casefold()

                if not all(term in haystack for term in terms):
                    continue

                result = QListWidgetItem(
                    f"{label}\n{category_label}"
                )
                result.setData(
                    Qt.UserRole,
                    result_index,
                )
                result.setToolTip(
                    f"{category_label}: {label}"
                )
                result.setData(
                    Qt.AccessibleTextRole,
                    f"{label}, {category_label}",
                )

                search_results.addItem(result)
                matched_pages.add(page)

        search_results.setVisible(
            bool(terms) and search_results.count() > 0
        )

        first_match = None

        for item in navigation_items:
            index = item.data(Qt.UserRole)
            page = tabs.widget(index)

            haystack = item.data(Qt.UserRole + 1)

            matches = (
                all(term in haystack for term in terms)
                or page in matched_pages
            )

            item.setHidden(not matches)

            if matches and first_match is None:
                first_match = item

        separator_item.setHidden(
            not (
                any(
                    not item.isHidden()
                    for item in preference_items
                )
                and any(
                    not item.isHidden()
                    for item in reference_items
                )
            )
        )

        current = navigation.currentItem()

        if first_match is None:
            search_status.setText("No matching settings.")
            search_status.show()
            return

        search_status.hide()

        if current is None or current.isHidden():
            navigation.setCurrentItem(first_match)

    tabs.currentChanged.connect(
        lambda _index: clear_search_highlight()
    )

    search.textChanged.connect(filter_navigation)
    tabs.currentChanged.connect(synchronize_navigation)

    navigation.setCurrentRow(tabs.currentIndex())

    footer = QHBoxLayout()
    restore = QPushButton(
        QIcon.fromTheme("edit-undo"),
        "Restore defaults",
    )
    restore.setToolTip(
        "Restore defaults for the selected category. "
        "Changes are not saved until you select Apply or OK."
    )
    footer.addWidget(restore)
    footer.addStretch()

    dirty_status = QLabel()
    dirty_status.hide()
    dirty_status.setObjectName("settingsDirtyStatus")
    dirty_status.setWordWrap(True)
    dirty_status.setTextFormat(Qt.RichText)
    dirty_status.setTextInteractionFlags(
        Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard
    )
    dirty_status.setOpenExternalLinks(False)
    dirty_status.setAccessibleName("Settings validation errors")
    # Validation feedback belongs on the affected page,
    # not in the Settings button row.
    dirty_status.hide()

    buttons = QDialogButtonBox(
        QDialogButtonBox.Ok
        | QDialogButtonBox.Apply
        | QDialogButtonBox.Cancel
    )
    style_button_box(buttons)

    for button in buttons.buttons():
        button.setAutoDefault(False)
        button.setDefault(False)

    footer.addWidget(buttons)
    outer.addLayout(footer)

    def restore_defaults():
        nonlocal general_defaults_requested

        page = tabs.currentWidget()

        if page is restoration_tab:
            restoration_tab.retention.setCurrentIndex(
                restoration_tab.retention.findData(
                    DEFAULTS["KIM_CHECKPOINT_RETENTION"]
                )
            )

        elif page is metadata_page:
            if metadata_sections.currentWidget() is privacy_tab:
                privacy_tab.restore_defaults()
            else:
                metadata_tab.restore_defaults()

        elif page is settings_tab:
            policy.setCurrentIndex(
                policy.findData("create")
            )

            destination_mode.setCurrentIndex(
                destination_mode.findData("source")
            )

            destination_folder.clear()

            subfolder_mode.setCurrentIndex(
                subfolder_mode.findData(
                    DEFAULTS["KIM_DESTINATION_SUBFOLDER_MODE"]
                )
            )

            subfolder_name.setText(
                DEFAULTS["KIM_DESTINATION_SUBFOLDER_NAME"]
            )

        elif page is location_tab:
            general_defaults_requested = True

            online_maps.setChecked(
                DEFAULTS["KIM_LOCATION_ONLINE_MAPS"] == "yes"
            )
            location_units.setCurrentIndex(
                location_units.findData(DEFAULTS["KIM_LOCATION_UNITS"])
            )

        elif page is names_tab:
            collision_policy.setCurrentIndex(
                collision_policy.findData(
                    DEFAULTS["KIM_FILENAME_COLLISION_POLICY"]
                )
            )

            affix.setCurrentIndex(
                affix.findData(DEFAULTS["KIM_NAME_AFFIX_POSITION"])
            )

            for key, widget in affix_widgets.items():
                widget.setText(DEFAULTS[key])

        elif page is completion_tab:
            after_report_mode.setCurrentIndex(
                after_report_mode.findData(
                    DEFAULTS["KIM_AFTER_REPORT_MODE"]
                )
            )

            completion_notify.setCurrentIndex(
                completion_notify.findData(
                    DEFAULTS["KIM_COMPLETION_NOTIFY"]
                )
            )

            completion_open.setChecked(
                DEFAULTS["KIM_AFTER_REPORT_DESTINATIONS"] == "yes"
            )

            after_report_details.setChecked(
                DEFAULTS["KIM_AFTER_REPORT_DETAILS"] == "yes"
            )

            completion_sound.setChecked(
                DEFAULTS["KIM_COMPLETION_SOUND"] == "yes"
            )

        elif page is processing_tab:
            for key, widget in quality.items():
                widget.setValue(int(DEFAULTS[key]))

            for key, widget in processing_widgets.items():
                value = PROCESSING_DEFAULTS[key]

                if isinstance(widget, QComboBox):
                    widget.setCurrentIndex(
                        widget.findData(value)
                    )

                elif isinstance(widget, QCheckBox):
                    widget.setChecked(value == "yes")

                elif isinstance(widget, QSpinBox):
                    widget.setValue(int(value))

                elif isinstance(widget, QLineEdit):
                    widget.setText(value)

        elif page is copyright_tab:
            copyright_tab.restore_defaults()

    restore.clicked.connect(restore_defaults)

    def pending_settings():
        updated = {
            "KIM_CHECKPOINT_RETENTION": (
                restoration_tab.retention.currentData()
            ),
            "KIM_LOCATION_ONLINE_MAPS": (
                "yes" if online_maps.isChecked() else "no"
            ),
            "KIM_LOCATION_UNITS": (
                values["KIM_LOCATION_UNITS"]
                if not general_defaults_requested
                and location_units.currentData() == original_location_selection
                else location_units.currentData()
            ),
            "KIM_POLICY": policy.currentData(),
            DESTINATION_MODE_KEY: destination_mode.currentData(),
            DESTINATION_FOLDER_KEY: destination_folder.text(),
            "KIM_DESTINATION_SUBFOLDER_MODE": (
                subfolder_mode.currentData()
            ),
            "KIM_DESTINATION_SUBFOLDER_NAME": (
                subfolder_name.text()
            ),
            "KIM_FILENAME_COLLISION_POLICY": (
                collision_policy.currentData()
            ),
            "KIM_NAME_AFFIX_POSITION": affix.currentData(),
            "KIM_COMPLETION_NOTIFY": completion_notify.currentData(),
            "KIM_COMPLETION_OPEN_OUTPUT": (
                values["KIM_COMPLETION_OPEN_OUTPUT"]
            ),
            "KIM_COMPLETION_SOUND": (
                "yes" if completion_sound.isChecked() else "no"
            ),
            "KIM_AFTER_REPORT_MODE": (
                after_report_mode.currentData()
            ),
            "KIM_AFTER_REPORT_DESTINATIONS": (
                "yes" if completion_open.isChecked() else "no"
            ),
            "KIM_AFTER_REPORT_DETAILS": (
                "yes" if after_report_details.isChecked() else "no"
            ),
        }

        for key, widget in affix_widgets.items():
            updated[key] = widget.text()

        for key, widget in quality.items():
            updated[key] = str(widget.value())

        for key, widget in processing_widgets.items():
            if isinstance(widget, QComboBox):
                updated[key] = widget.currentData()

            elif isinstance(widget, QCheckBox):
                updated[key] = (
                    "yes" if widget.isChecked() else "no"
                )

            elif isinstance(widget, QSpinBox):
                updated[key] = str(widget.value())

            elif isinstance(widget, QLineEdit):
                updated[key] = widget.text()

            else:
                raise ValueError(
                    f"Unsupported processing preference: {key}"
                )

        updated.update(
            copyright_profile_values(
                copyright_tab.document
            )
        )

        updated[COPYRIGHT_PROFILE_KEY] = (
            copyright_tab.serialized()
        )

        updated[PRIVACY_PROFILE_KEY] = (
            privacy_tab.serialized()
        )

        return updated

    def pending_metadata():
        priority, sync = metadata_tab.snapshot()

        if (
            len(priority) != len(SOURCE_PRIORITY_DEFAULT)
            or set(priority) != set(SOURCE_PRIORITY_DEFAULT)
            or not isinstance(sync, bool)
        ):
            raise ValueError(
                "Metadata reading priority is invalid."
            )

        return priority, sync

    # The initial widget state is the dirty-state baseline.
    # Merely opening a legacy configuration does not count as editing.
    baseline_general = pending_settings()
    baseline_metadata = pending_metadata()

    ok_button = buttons.button(QDialogButtonBox.Ok)
    apply_button = buttons.button(QDialogButtonBox.Apply)
    apply_button.setIcon(QIcon())

    dirty_tracking_active = True
    dirty_connections = []

    def stop_dirty_tracking(*_unused):
        nonlocal dirty_tracking_active

        if not dirty_tracking_active:
            return

        dirty_tracking_active = False

        for signal in dirty_connections:
            try:
                signal.disconnect(update_dirty_state)
            except (RuntimeError, TypeError):
                pass

        dirty_connections.clear()

    def connect_dirty_signal(signal):
        signal.connect(update_dirty_state)
        dirty_connections.append(signal)

    def is_dirty():
        return (
            pending_settings() != baseline_general
            or metadata_tab.snapshot() != baseline_metadata
            or pending_overview != baseline_overview
        )

    validation_errors = []
    validation_highlights = {}
    validation_revealed = set()
    validation_page = tabs.currentWidget()

    validation_pages = {
        "General": settings_tab,
        "After Report": completion_tab,
        "Image processing": processing_tab,
        "Output filenames": names_tab,
        "Metadata": metadata_page,
        "Metadata privacy": metadata_page,
        "Copyright and rights": copyright_tab,
        "Location and maps": location_tab,
        "Configuration Backup/Restore": restoration_tab,
    }

    def collect_validation_errors():
        errors = []

        def add(category, key, reason, control=None):
            errors.append((category, key, str(reason), control))

        categories = {
            key: category
            for category, keys in restoration_categories.items()
            for key in keys
        }

        try:
            proposed = pending_settings()
        except ValueError as error:
            add(
                "Copyright and rights",
                COPYRIGHT_PROFILE_KEY,
                error,
                copyright_tab,
            )
            proposed = None

        if proposed is not None:
            if set(proposed) != set(DEFAULTS):
                add(
                    "General",
                    None,
                    "The pending Settings inventory is incomplete.",
                    settings_tab,
                )

            for key, value in proposed.items():
                if validated_setting(key, value) is not None:
                    continue

                category = categories.get(key, "General")
                control = preference_controls.get(key)

                if key == COPYRIGHT_PROFILE_KEY:
                    control = copyright_tab

                elif key == PRIVACY_PROFILE_KEY:
                    control = privacy_tab

                if key.startswith("KIM_AFFIX_"):
                    reason = (
                        "Use 1 to 32 letters, digits, underscores "
                        "or hyphens. Start with a letter or digit."
                    )
                elif key == DESTINATION_FOLDER_KEY:
                    reason = "Choose an absolute destination folder."
                elif key == "KIM_DESTINATION_SUBFOLDER_NAME":
                    reason = (
                        "Enter a single folder name of 1 to 64 "
                        "characters, without directory separators."
                    )
                else:
                    reason = "Enter a valid value for this preference."

                add(category, key, reason, control)

            if proposed.get(DESTINATION_MODE_KEY) == "preferred":
                folder = proposed.get(DESTINATION_FOLDER_KEY, "")

                if not folder:
                    add(
                        "General",
                        DESTINATION_FOLDER_KEY,
                        "Choose a preferred destination folder.",
                        destination_folder,
                    )
                elif valid_destination_preference(folder):
                    # An unchanged saved preference may refer to a
                    # temporarily unmounted destination. Do not block
                    # unrelated edits solely because it is offline.
                    destination_changed = (
                        proposed.get(DESTINATION_MODE_KEY)
                        != baseline_general.get(DESTINATION_MODE_KEY)
                        or folder
                        != baseline_general.get(DESTINATION_FOLDER_KEY)
                    )

                    if destination_changed:
                        try:
                            validate_shared_directory(folder)
                        except (OSError, ValueError) as error:
                            add(
                                "General",
                                DESTINATION_FOLDER_KEY,
                                error,
                                destination_folder,
                            )

            if proposed.get("KIM_POLICY") != "create":
                add(
                    "General",
                    "KIM_POLICY",
                    "Only create-new-files mode is currently available.",
                    policy,
                )

            if not errors:
                try:
                    validate_pending_settings(proposed)
                except ValueError as error:
                    add("General", None, error, settings_tab)

        try:
            pending_metadata()
        except ValueError as error:
            add("Metadata", None, error, metadata_tab.sources)

        try:
            decode_overview_fields(pending_overview)
        except ValueError as error:
            add("Metadata", None, error, metadata_tab)

        return errors



    def update_dirty_state(*_unused):
        if not dirty_tracking_active:
            return

        validation_errors[:] = collect_validation_errors()

        valid = not validation_errors

        try:
            dirty = is_dirty()
        except ValueError:
            dirty = True

        ok_button.setEnabled(not dirty or valid)
        apply_button.setEnabled(dirty and valid)

        for control, saved in validation_highlights.items():
            control.setStyleSheet(saved[0])
            control.setToolTip(saved[1])

        validation_highlights.clear()

        invalid_categories = {
            category
            for category, key, reason, control
            in validation_errors
        }

        # Once corrected, a category gets a fresh editing period.
        validation_revealed.intersection_update(
            invalid_categories
        )

        destination_messages = []

        for category, key, reason, control in validation_errors:
            if category not in validation_revealed:
                continue

            if key == DESTINATION_FOLDER_KEY:
                destination_messages.append(reason)

            if control is None or control in validation_highlights:
                continue

            validation_highlights[control] = (
                control.styleSheet(),
                control.toolTip(),
            )

            # Apply directly to the affected control. Explicit
            # object-name targeting avoids broad descendant styles.
            object_name = control.objectName()

            if not object_name:
                object_name = (
                    "kimngInvalidPreference"
                    + str(id(control))
                )
                control.setObjectName(object_name)

            if isinstance(control, QLineEdit):
                control.setStyleSheet(
                    "QLineEdit, QLineEdit:focus, "
                    "QLineEdit:read-only, QLineEdit:enabled {"
                    " border: 2px solid #da4453;"
                    " border-radius: 3px;"
                    " padding: 2px 5px;"
                    " }"
                )
            else:
                control.setStyleSheet(
                    control.styleSheet()
                    + "\n"
                    + f"#{object_name} {{"
                    + " border: 2px solid #da4453;"
                    + " border-radius: 3px;"
                    + " }"
                )

            control.setToolTip(reason)

        destination_error.setText(
            "\n".join(dict.fromkeys(destination_messages))
        )

        destination_error.setVisible(
            bool(destination_messages)
        )

        for item in navigation_items:
            index = item.data(Qt.UserRole)

            if not isinstance(index, int):
                continue

            page = tabs.widget(index)

            invalid = any(
                validation_pages.get(category) is page
                for category in validation_revealed
            )

            item.setData(validation_error_role, invalid)

            label = item.text()

            item.setData(
                Qt.AccessibleTextRole,
                label + ", invalid settings" if invalid else label,
            )

        dirty_status.clear()
        dirty_status.hide()

    def reveal_validation_on_page_exit(index):
        nonlocal validation_page

        previous = validation_page
        validation_page = tabs.widget(index)

        for category, key, reason, control in collect_validation_errors():
            if validation_pages.get(category) is previous:
                validation_revealed.add(category)

        update_dirty_state()

    tabs.currentChanged.connect(
        reveal_validation_on_page_exit
    )




    restoration_pending = False

    restoration_categories = {
        "Configuration Backup/Restore": (
            "KIM_CHECKPOINT_RETENTION",
        ),
        "General": (
            "KIM_POLICY",
            DESTINATION_MODE_KEY,
            DESTINATION_FOLDER_KEY,
            "KIM_DESTINATION_SUBFOLDER_MODE",
            "KIM_DESTINATION_SUBFOLDER_NAME",
        ),
        "After Report": (
            "KIM_AFTER_REPORT_MODE",
            "KIM_AFTER_REPORT_DESTINATIONS",
            "KIM_AFTER_REPORT_DETAILS",
            "KIM_COMPLETION_NOTIFY",
            "KIM_COMPLETION_SOUND",
        ),
        "Image processing": (
            *quality,
            *processing_widgets,
        ),
        "Output filenames": (
            "KIM_NAME_AFFIX_POSITION",
            "KIM_FILENAME_COLLISION_POLICY",
            *affix_widgets,
        ),
        "Metadata privacy": (
            PRIVACY_PROFILE_KEY,
        ),
        "Copyright and rights": (
            *copyright_widgets,
            COPYRIGHT_PROFILE_KEY,
        ),
        "Location and maps": (
            "KIM_LOCATION_ONLINE_MAPS",
            "KIM_LOCATION_UNITS",
        ),
        "Metadata": (),
        "Metadata overview fields": (),
    }

    preference_controls = {
        "KIM_CHECKPOINT_RETENTION": restoration_tab.retention,
        "KIM_POLICY": policy,
        DESTINATION_MODE_KEY: destination_mode,
        DESTINATION_FOLDER_KEY: destination_folder,
        "KIM_DESTINATION_SUBFOLDER_MODE": subfolder_mode,
        "KIM_DESTINATION_SUBFOLDER_NAME": subfolder_name,
        "KIM_FILENAME_COLLISION_POLICY": collision_policy,
        "KIM_NAME_AFFIX_POSITION": affix,
        "KIM_LOCATION_UNITS": location_units,
        "KIM_LOCATION_ONLINE_MAPS": online_maps,
        "KIM_COMPLETION_NOTIFY": completion_notify,
        "KIM_COMPLETION_SOUND": completion_sound,
        "KIM_AFTER_REPORT_MODE": after_report_mode,
        "KIM_AFTER_REPORT_DESTINATIONS": completion_open,
        "KIM_AFTER_REPORT_DETAILS": after_report_details,
        **affix_widgets,
        **quality,
        **processing_widgets,
        **copyright_widgets,
        COPYRIGHT_PROFILE_KEY: copyright_tab.state,
        PRIVACY_PROFILE_KEY: privacy_tab.state,
    }

    preference_names = {
        **WORKFLOW_PLANNING_LABELS,
        **PROCESSING_LABELS,
        DESTINATION_MODE_KEY: "Default destination",
        DESTINATION_FOLDER_KEY: "Preferred destination folder",
        COPYRIGHT_PROFILE_KEY: "Copyright profiles",
        PRIVACY_PROFILE_KEY: "Metadata privacy profiles",
        "KIM_CHECKPOINT_RETENTION": "Automatic checkpoint retention",
        "KIM_POLICY": "Output policy",
        "KIM_NAME_AFFIX_POSITION": "Filename label position",
        "KIM_LOCATION_UNITS": "Location units",
        "KIM_LOCATION_ONLINE_MAPS": "Automatic map loading",
        "KIM_COMPLETION_NOTIFY": "Desktop notifications",
        "KIM_COMPLETION_SOUND": "Completion sound",
        "KIM_AFTER_REPORT_MODE": "Open After Report",
        "KIM_AFTER_REPORT_DESTINATIONS": (
            "Offer to open destination folders"
        ),
        "KIM_AFTER_REPORT_DETAILS": (
            "Expand execution details automatically"
        ),
    }

    for tag, description, extension, separator in AFFIX_ITEMS:
        key = (
            "KIM_AFFIX_"
            + tag.upper().replace("-", "_")
        )

        preference_names[key] = (
            description + " filename label"
        )

    for key in quality:
        preference_names[key] = (
            key.rsplit("_", 1)[-1]
            + " quality"
        )

    for key in copyright_widgets:
        preference_names[key] = (
            key.removeprefix("KIM_COPYRIGHT_")
            .replace("_", " ")
            .title()
        )

    def restoration_display(key, value):
        if key == PRIVACY_PROFILE_KEY:
            document = decode_privacy_profiles(value)

            labels = dict(PRIVACY_FIELDS)

            def describe(name):
                strategy, fields = privacy_profile_policy(
                    document,
                    name,
                )

                selected = ", ".join(
                    labels[field]
                    for field in fields
                )

                if strategy == "except":
                    policy = (
                        "Remove all except: " + selected
                        if fields else
                        "Remove all nonessential metadata"
                    )

                else:
                    policy = (
                        "Remove: " + selected
                        if fields else
                        "No additional removal"
                    )

                custom = next(
                    (
                        profile
                        for profile in document["profiles"]
                        if profile["name"] == name
                    ),
                    None,
                )

                if custom is not None:
                    additional = custom.get(
                        "additional_fields", []
                    )

                    if additional:
                        policy += "; additional fields: " + ", ".join(
                            entry["selector"]
                            + (
                                " (selected)"
                                if entry["selected"]
                                else " (not selected)"
                            )
                            for entry in additional
                        )

                return name + ": " + policy

            descriptions = [
                "Active: " + describe(document["active"])
            ]

            descriptions.extend(
                describe(profile["name"])
                for profile in document["profiles"]
                if profile["name"] != document["active"]
            )

            return "\\n".join(descriptions)

        if key == COPYRIGHT_PROFILE_KEY:
            if not value:
                return "Default profile"

            document = decode_copyright_profiles(value)

            return (
                f"Active: {document['active']}; "
                + ", ".join(
                    profile["name"]
                    for profile in document["profiles"]
                )
            )

        control = preference_controls[key]

        if isinstance(control, QComboBox):
            index = control.findData(value)

            if (
                key == "KIM_LOCATION_UNITS"
                and index < 0
                and value == system_location_units()
            ):
                index = control.findData("system")

            if index >= 0:
                return control.itemText(index)

        if isinstance(control, QCheckBox):
            return "On" if value == "yes" else "Off"

        if value == "":
            return "(empty)"

        return str(value)

    def set_restoration_control(key, value):
        nonlocal general_defaults_requested

        if key == PRIVACY_PROFILE_KEY:
            privacy_tab.load_document(
                decode_privacy_profiles(value)
            )
            return

        if key == COPYRIGHT_PROFILE_KEY:
            if value:
                copyright_tab.load_document(
                    decode_copyright_profiles(value)
                )
            else:
                copyright_tab.restore_defaults()

            return

        control = preference_controls[key]

        if isinstance(control, QComboBox):
            if key == "KIM_LOCATION_UNITS":
                value = location_unit_selection(value)
                general_defaults_requested = True

            index = control.findData(value)

            if index < 0:
                raise ValueError(
                    f"Unavailable preference value: {key}"
                )

            control.setCurrentIndex(index)

        elif isinstance(control, QCheckBox):
            control.setChecked(value == "yes")

        elif isinstance(control, QSpinBox):
            control.setValue(int(value))

        elif isinstance(control, QLineEdit):
            control.setText(value)

        else:
            raise ValueError(
                f"Unsupported restoration control: {key}"
            )

    def preview_configuration_restore(document):
        nonlocal restoration_pending
        nonlocal pending_overview

        payload = ConfigurationCheckpoints.validate(
            document
        )

        if is_dirty():
            QMessageBox.information(
                dialog,
                "Pending settings changes",
                "Save or discard your existing preference "
                "changes before starting a restoration.",
            )
            return

        current = pending_settings()

        proposed = dict(current)

        proposed.update({
            key: validated_setting(key, value)
            for key, value in payload["general"].items()
        })

        captured_general = payload["general"]

        if COPYRIGHT_PROFILE_KEY in captured_general:
            raw_profiles = captured_general[COPYRIGHT_PROFILE_KEY]

            if raw_profiles:
                profiles = decode_copyright_profiles(
                    raw_profiles
                )
            else:
                profiles = default_copyright_profiles()

                profile = active_copyright_profile(profiles)

                profile.update({
                    "creator": proposed["KIM_COPYRIGHT_CREATOR"],
                    "notice": proposed["KIM_COPYRIGHT_NOTICE"],
                    "rights": proposed["KIM_COPYRIGHT_USAGE_RIGHTS"],
                })

            proposed[COPYRIGHT_PROFILE_KEY] = (
                encode_copyright_profiles(profiles)
            )

            proposed.update(
                copyright_profile_values(profiles)
            )

        elif any(
            key in captured_general
            for key in COPYRIGHT_FIELDS
        ):
            # Older checkpoints contain effective fields only.
            # Restore those into the current active profile,
            # preserving every other named profile.
            profiles = decode_copyright_profiles(
                current[COPYRIGHT_PROFILE_KEY]
            )

            profile = active_copyright_profile(profiles)

            for key, field in (
                ("KIM_COPYRIGHT_CREATOR", "creator"),
                ("KIM_COPYRIGHT_NOTICE", "notice"),
                ("KIM_COPYRIGHT_USAGE_RIGHTS", "rights"),
            ):
                if key in captured_general:
                    profile[field] = proposed[key]

            proposed[COPYRIGHT_PROFILE_KEY] = (
                encode_copyright_profiles(profiles)
            )

            proposed.update(
                copyright_profile_values(profiles)
            )

        # Checkpoints created before configurable retention
        # do not alter the current retention preference.
        proposed.setdefault(
            "KIM_CHECKPOINT_RETENTION",
            current["KIM_CHECKPOINT_RETENTION"],
        )

        # Historical checkpoints may lack After Report
        # preferences. Leave those preferences unchanged.
        for key in (
            "KIM_AFTER_REPORT_MODE",
            "KIM_AFTER_REPORT_DESTINATIONS",
            "KIM_AFTER_REPORT_DETAILS",
        ):
            proposed.setdefault(key, current[key])

        # The obsolete automatic-opening preference is
        # not part of the restoration interface.
        proposed["KIM_COMPLETION_OPEN_OUTPUT"] = (
            current["KIM_COMPLETION_OPEN_OUTPUT"]
        )

        # Historical prompt mode is no longer selectable.
        # Explain the restriction rather than restore it.
        policy_adjusted = proposed["KIM_POLICY"] != "create"
        proposed["KIM_POLICY"] = "create"

        validate_pending_settings(proposed)

        current_priority, current_sync = pending_metadata()

        captured_metadata = payload["metadata"]

        proposed_priority = tuple(
            captured_metadata.get(
                "priority",
                current_priority,
            )
        )

        proposed_sync = captured_metadata.get(
            "sync_default",
            current_sync,
        )

        proposed_overview = payload.get(
            "overview",
            pending_overview,
        )

        decode_overview_fields(proposed_overview)

        groups = {}

        for category, keys in restoration_categories.items():
            differences = []

            for key in keys:
                if current[key] != proposed[key]:
                    differences.append((
                        preference_names.get(key, key),
                        restoration_display(
                            key, current[key]
                        ),
                        restoration_display(
                            key, proposed[key]
                        ),
                    ))

            if category == "Metadata":
                if current_priority != proposed_priority:
                    differences.append((
                        "Metadata reading priority",
                        " > ".join(current_priority),
                        " > ".join(proposed_priority),
                    ))

                if current_sync != proposed_sync:
                    differences.append((
                        "Sync IPTC and XMP by default",
                        "On" if current_sync else "Off",
                        "On" if proposed_sync else "Off",
                    ))

            if (
                category == "Metadata overview fields"
                and proposed_overview != pending_overview
            ):
                current_fields = decode_overview_fields(
                    pending_overview
                )

                restored_fields = decode_overview_fields(
                    proposed_overview
                )

                def describe_field(field):
                    return (
                        field.label
                        + " [" + field.selector + "]"
                        + (
                            " · " + field.source
                            if field.source
                            else ""
                        )
                        + (
                            " · " + field.language
                            if field.language
                            else ""
                        )
                    )

                for index in range(max(
                    len(current_fields),
                    len(restored_fields),
                )):
                    before = (
                        describe_field(current_fields[index])
                        if index < len(current_fields)
                        else "(not present)"
                    )

                    after = (
                        describe_field(restored_fields[index])
                        if index < len(restored_fields)
                        else "(not present)"
                    )

                    if (
                        index < len(current_fields)
                        and index < len(restored_fields)
                        and current_fields[index] == restored_fields[index]
                    ):
                        continue

                    differences.append((
                        f"Overview field {index + 1}",
                        before,
                        after,
                    ))

            if differences:
                groups[category] = differences

        if not groups:
            QMessageBox.information(
                dialog,
                "Configuration is unchanged",
                "This checkpoint contains the same "
                "supported preferences as the current configuration.",
            )
            return

        review = QDialog(dialog)
        review.setWindowTitle(
            "KIMng - Review configuration changes"
        )
        review.resize(860, 580)

        layout = QVBoxLayout(review)

        heading = QLabel(
            checkpoint_label(payload)
        )
        heading.setTextFormat(Qt.PlainText)
        heading.setWordWrap(True)

        font = heading.font()
        font.setBold(True)
        heading.setFont(font)

        layout.addWidget(heading)

        description = QLabel(
            "Select the categories to restore. "
            "Your saved preferences will not change until "
            "you click Apply or OK in Settings."
        )
        description.setWordWrap(True)
        layout.addWidget(description)

        if policy_adjusted:
            note = QLabel(
                "The checkpoint contains an older output "
                "policy. Only create-new-files mode is "
                "currently supported; that restriction "
                "will be preserved."
            )
            note.setWordWrap(True)
            layout.addWidget(note)

        tree = QTreeWidget()
        tree.setHeaderLabels((
            "Preference",
            "Current",
            "Restored",
        ))
        tree.setAlternatingRowColors(True)
        tree.setAccessibleName(
            "Configuration Backup/Restore differences"
        )

        tree.header().setSectionResizeMode(
            0, QHeaderView.ResizeToContents
        )
        tree.header().setSectionResizeMode(
            1, QHeaderView.Stretch
        )
        tree.header().setSectionResizeMode(
            2, QHeaderView.Stretch
        )

        categories = []

        for category, differences in groups.items():
            item = QTreeWidgetItem((
                category,
                "",
                "",
            ))

            item.setFlags(
                item.flags() | Qt.ItemIsUserCheckable
            )
            item.setCheckState(0, Qt.Checked)

            tree.addTopLevelItem(item)
            categories.append((category, item))

            for label, before, after in differences:
                child = QTreeWidgetItem((
                    label,
                    before,
                    after,
                ))

                child.setToolTip(1, before)
                child.setToolTip(2, after)

                item.addChild(child)

            item.setExpanded(True)

        layout.addWidget(tree, 1)

        note = QLabel(
            "A recovery checkpoint will be created "
            "before the restored preferences are saved."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        review_buttons = QDialogButtonBox(
            QDialogButtonBox.Apply
            | QDialogButtonBox.Cancel
        )

        style_button_box(review_buttons)

        apply_button = review_buttons.button(
            QDialogButtonBox.Apply
        )

        apply_button.setText(
            "Load selected preferences"
        )

        apply_button.setAccessibleName(
            "Load selected configuration preferences"
        )

        selected_categories = []

        def accept_selection():
            selected_categories[:] = [
                category
                for category, item in categories
                if item.checkState(0) == Qt.Checked
            ]

            if selected_categories:
                review.accept()

        apply_button.clicked.connect(
            accept_selection
        )
        review_buttons.rejected.connect(
            review.reject
        )

        layout.addWidget(review_buttons)

        if review.exec() != QDialog.Accepted:
            return

        # Verify all selected values are representable before
        # modifying any pending controls.
        for category in selected_categories:
            for key in restoration_categories[category]:
                control = preference_controls[key]
                value = proposed[key]

                if isinstance(control, QComboBox):
                    if key == "KIM_LOCATION_UNITS":
                        value = location_unit_selection(value)

                    if control.findData(value) < 0:
                        raise ValueError(
                            f"Unsupported restoration value: {key}"
                        )

        # No persistence occurs in this operation.
        for category in selected_categories:
            if category == "Copyright and rights":
                set_restoration_control(
                    COPYRIGHT_PROFILE_KEY,
                    proposed[COPYRIGHT_PROFILE_KEY],
                )
            else:
                for key in restoration_categories[category]:
                    set_restoration_control(
                        key,
                        proposed[key],
                    )

            if category == "Metadata":
                model = metadata_tab.sources.model()

                previous = model.blockSignals(True)

                try:
                    metadata_tab.sources.clear()
                    metadata_tab.sources.addItems(
                        proposed_priority
                    )
                    metadata_tab._number_sources()
                    metadata_tab.sources.setCurrentRow(0)

                finally:
                    model.blockSignals(previous)

                metadata_tab.sync_default.setChecked(
                    proposed_sync
                )

            if category == "Metadata overview fields":
                pending_overview = proposed_overview

        restoration_pending = is_dirty()

        update_dirty_state()

        if restoration_pending:
            restoration_tab.status.setText(
                "Restored preferences are pending. "
                "Click Apply or OK to save them, or Cancel to discard."
            )

            QMessageBox.information(
                dialog,
                "Configuration ready to restore",
                "The selected preferences have been loaded. "
                "Review them in Settings and click Apply or OK to save "
                "the restoration.",
            )

        else:
            restoration_tab.status.setText(
                "No configuration changes are required."
            )

    restoration_tab.preview_restore = (
        preview_configuration_restore
    )

    def preview_reset_all():
        defaults = DEFAULTS.copy()
        defaults["KIM_POLICY"] = "create"

        payload = {
            "schema": CHECKPOINT_SCHEMA,
            "project": "KIMng",
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "kind": "manual",
            "description": "Restore configuration defaults",
            "configuration_schema": SETTINGS_SCHEMA_VERSION,
            "configuration_existed": original_file[0] is not None,
            "general": defaults,
            "metadata": {
                "priority": list(SOURCE_PRIORITY_DEFAULT),
                "sync_default": False,
            },
            "overview": encode_overview_fields(
                OVERVIEW_DEFAULTS
            ),
        }

        preview_configuration_restore(
            checkpoint_document(payload)
        )

    restoration_tab.reset_button.clicked.connect(
        preview_reset_all
    )

    def save():
        nonlocal restoration_pending
        nonlocal original_file
        nonlocal original_metadata_store
        nonlocal baseline_general
        nonlocal baseline_metadata
        nonlocal baseline_overview
        nonlocal original_overview_store
        nonlocal values
        nonlocal original_location_selection
        nonlocal general_defaults_requested

        # Validate all pending settings before touching either store.
        try:
            updated = validate_pending_settings(pending_settings())
            metadata = pending_metadata()
            overview_fields = decode_overview_fields(
                pending_overview
            )

        except ValueError as error:
            QMessageBox.warning(
                dialog,
                "Invalid settings",
                str(error),
            )
            update_dirty_state()
            return False

        general_changed = updated != baseline_general
        metadata_changed = metadata != baseline_metadata
        overview_changed = pending_overview != baseline_overview

        if not general_changed and not metadata_changed and not overview_changed:
            return True

        lock = None
        temporary = None
        metadata_written = False
        general_written = False
        stage = "configuration preflight"

        try:
            lock = settings_lock(path)

            # Detect changes by other Settings instances and external
            # editors. Never silently merge an overlapping edit.
            if settings_snapshot(path) != original_file:
                raise ValueError(
                    "General preferences changed after this dialog "
                    "was opened. Close and reopen Settings to load "
                    "the current configuration."
                )

            fresh_metadata = metadata_store_snapshot(preferences)

            if fresh_metadata != original_metadata_store:
                raise ValueError(
                    "Metadata reading preferences changed after this "
                    "dialog was opened. Close and reopen Settings "
                    "before saving."
                )

            fresh_overview = overview_store_snapshot(
                preferences
            )

            if fresh_overview != original_overview_store:
                raise ValueError(
                    "Metadata overview fields changed after Settings "
                    "was opened. Reopen Settings before saving."
                )

            # Prepare and fsync the general file before modifying
            # metadata preferences. Most general-storage errors will
            # therefore be detected before any preference is changed.
            if general_changed:
                stage = "prepare general preferences"

                temporary = prepare_settings_file(
                    path, updated, original_file[1]
                )

            if settings_snapshot(path) != original_file:
                raise ValueError(
                    "General preferences changed during preparation."
                )

            stage = "create recovery checkpoint"

            checkpoints = ConfigurationCheckpoints(path)

            checkpoint = checkpoints.capture(
                original_file,
                fresh_metadata,
                (
                    "Before restoring configuration"
                    if restoration_pending
                    else "Before saving changed preferences"
                ),
                kind=(
                    "pre-restoration"
                    if restoration_pending
                    else "automatic"
                ),
                overview_snapshot=fresh_overview,
            )

            checkpoints.write(checkpoint)

            # Check again after checkpoint publication because
            # external writers may not use the Settings lock.
            if settings_snapshot(path) != original_file:
                raise ValueError(
                    "General preferences changed during "
                    "checkpoint creation."
                )

            if metadata_store_snapshot(preferences) != fresh_metadata:
                raise ValueError(
                    "Metadata preferences changed during "
                    "checkpoint creation."
                )

            if overview_store_snapshot(preferences) != fresh_overview:
                raise ValueError(
                    "Metadata overview fields changed during "
                    "checkpoint creation."
                )

            if metadata_changed:
                stage = "save metadata preferences"

                preferences.save(*metadata)

                if preferences.settings.status() != QSettings.NoError:
                    raise OSError(
                        "QSettings reported a metadata storage failure."
                    )

                # Update only the two settings owned by this dialog.
                # Existing overview fields and unrelated keys remain
                # managed by the existing MetadataSourcePreferences.
                confirmed = metadata_store_snapshot(preferences)

                if confirmed[0] != metadata:
                    raise OSError(
                        "Saved metadata preferences could not be verified."
                    )

                metadata_written = True

                original_metadata_store = confirmed
                baseline_metadata = metadata

            if overview_changed:
                stage = "save metadata overview fields"

                if overview_store_snapshot(preferences) != fresh_overview:
                    raise ValueError(
                        "Metadata overview fields changed before publication."
                    )

                overview_preferences = OverviewPreferences(
                    preferences.settings
                )

                overview_preferences.save(overview_fields)

                if preferences.settings.status() != QSettings.NoError:
                    raise OSError(
                        "Metadata overview storage reported a failure."
                    )

                confirmed_overview = overview_store_snapshot(
                    preferences
                )

                if confirmed_overview[0] != pending_overview:
                    raise OSError(
                        "Saved metadata overview fields could not be verified."
                    )

                original_overview_store = confirmed_overview
                baseline_overview = pending_overview
                metadata_written = True

            if general_changed:
                stage = "publish general preferences"

                if settings_snapshot(path) != original_file:
                    raise ValueError(
                        "General preferences changed before publication."
                    )

                os.replace(temporary, path)
                general_written = True

                # Reconcile the original state immediately after
                # publication, including the new file identity.
                original_file = settings_snapshot(path)
                values = settings_from_entries(original_file[1])

                baseline_general = dict(updated)
                original_location_selection = location_units.currentData()
                general_defaults_requested = False

        except (OSError, ValueError, RuntimeError) as error:
            details = [
                f"Failed during: {stage}.",
                "",
                str(error),
            ]

            if stage == "save metadata overview fields":
                details.extend((
                    "",
                    "Metadata overview storage may have changed partially.",
                    "A recovery checkpoint was created before writing.",
                    "General preferences were not published.",
                    "Reopen Settings before retrying.",
                ))

            elif metadata_written and not general_written:
                details.extend((
                    "",
                    "Metadata preferences were saved and verified.",
                    "General preferences were not published.",
                    "Pending general changes remain in this dialog.",
                    "No rollback of unrelated metadata keys was attempted.",
                ))

            elif stage == "save metadata preferences":
                details.extend((
                    "",
                    "Metadata storage may have changed partially.",
                    "General preferences were not published.",
                    "Reopen Settings before retrying.",
                ))

            elif general_written:
                details.extend((
                    "",
                    "General preferences were published, but their "
                    "final verification failed.",
                    "Reopen Settings before retrying.",
                ))

            else:
                details.extend((
                    "",
                    "No general configuration was published.",
                ))

            details.extend((
                "",
                "Check storage permissions, available disk space "
                "and competing Settings instances.",
            ))

            QMessageBox.critical(
                dialog,
                "Unable to save KIMng settings",
                "\n".join(details),
            )

            update_dirty_state()
            return False

        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

            if lock is not None:
                lock.unlock()

        retention_lock = None

        try:
            retention_lock = settings_lock(path)

            persisted = load_settings(path)

            checkpoints.prune_automatic(
                int(persisted["KIM_CHECKPOINT_RETENTION"])
            )

        except (OSError, ValueError, RuntimeError) as error:
            QMessageBox.warning(
                dialog,
                "Configuration checkpoint retention",
                "Your preferences were saved, but older automatic "
                "checkpoints could not be pruned.\n\n"
                + str(error),
            )

        finally:
            if retention_lock is not None:
                retention_lock.unlock()

        restoration_pending = False

        update_dirty_state()
        return True

    def apply_changes():
        if not is_dirty():
            return True

        if not save():
            return False

        restoration_tab.refresh()
        return True

    def save_and_close():
        if not is_dirty() or save():
            stop_dirty_tracking()
            dialog.accept()

    def confirm_close():
        if not is_dirty():
            stop_dirty_tracking()
            return True

        result = QMessageBox.question(
            dialog,
            "Unsaved settings",
            "Apply your changes before closing Settings?",
            QMessageBox.Save |
            QMessageBox.Discard |
            QMessageBox.Cancel,
            QMessageBox.Cancel,
        )

        if result == QMessageBox.Save:
            if save():
                stop_dirty_tracking()
                dialog.accept()
            return False

        if result == QMessageBox.Discard:
            stop_dirty_tracking()
            return True

        return False

    dialog.request_close = confirm_close

    buttons.accepted.connect(save_and_close)
    buttons.rejected.connect(dialog.reject)
    apply_button.clicked.connect(apply_changes)

    for widget in (
        policy,
        affix,
        location_units,
        completion_notify,
        after_report_mode,
        restoration_tab.retention,
    ):
        connect_dirty_signal(widget.currentIndexChanged)

    connect_dirty_signal(destination_mode.currentIndexChanged)
    connect_dirty_signal(destination_folder.textChanged)
    connect_dirty_signal(subfolder_mode.currentIndexChanged)
    connect_dirty_signal(subfolder_name.textChanged)
    connect_dirty_signal(collision_policy.currentIndexChanged)

    for widget in (
        online_maps,
        completion_open,
        completion_sound,
        after_report_details,
        metadata_tab.sync_default,
    ):
        connect_dirty_signal(widget.toggled)

    for widget in quality.values():
        connect_dirty_signal(widget.valueChanged)

    for widget in processing_widgets.values():
        if isinstance(widget, QComboBox):
            connect_dirty_signal(widget.currentIndexChanged)

        elif isinstance(widget, QCheckBox):
            connect_dirty_signal(widget.toggled)

        elif isinstance(widget, QSpinBox):
            connect_dirty_signal(widget.valueChanged)

        elif isinstance(widget, QLineEdit):
            connect_dirty_signal(widget.textChanged)

    for widget in (
        *affix_widgets.values(),
        copyright_tab.state,
        privacy_tab.state,
    ):
        connect_dirty_signal(widget.textChanged)

    # Source priority changes may reorder rows without changing
    # the current row selection. Observe the actual list model.
    source_model = metadata_tab.sources.model()

    connect_dirty_signal(source_model.rowsInserted)
    connect_dirty_signal(source_model.rowsRemoved)
    connect_dirty_signal(source_model.rowsMoved)
    connect_dirty_signal(source_model.modelReset)
    connect_dirty_signal(source_model.dataChanged)

    connect_dirty_signal(restore.clicked)

    dialog.finished.connect(stop_dirty_tracking)
    dialog.destroyed.connect(stop_dirty_tracking)

    update_dirty_state()

    editable_pages = {
        restoration_tab,
        settings_tab,
        completion_tab,
        processing_tab,
        names_tab,
        metadata_page,
        copyright_tab,
        location_tab,
    }

    def update_settings_buttons(index):
        restore.setVisible(
            tabs.widget(index) in editable_pages
        )

    tabs.currentChanged.connect(update_settings_buttons)
    update_settings_buttons(tabs.currentIndex())


    def install_keyboard_navigation():
        """Native window-scoped shortcuts and accessible controls."""

        shortcuts = []

        def bind_shortcut(sequence, callback):
            shortcut = QShortcut(QKeySequence(sequence), dialog)
            shortcut.setContext(Qt.WindowShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(callback)
            shortcuts.append(shortcut)

        def focus_search():
            search.setFocus(Qt.ShortcutFocusReason)
            search.selectAll()

        def focus_navigation():
            navigation.setFocus(Qt.ShortcutFocusReason)

        def focus_current_page():
            page = tabs.currentWidget()

            if page is None:
                return

            for control in page.findChildren(QWidget):
                if (
                    control.isVisible()
                    and control.isEnabled()
                    and control.focusPolicy() & Qt.TabFocus
                ):
                    control.setFocus(Qt.ShortcutFocusReason)
                    return

        def change_category(direction):
            available = []

            for row in range(navigation.count()):
                item = navigation.item(row)

                if (
                    not item.isHidden()
                    and item.flags() & Qt.ItemIsEnabled
                    and item.flags() & Qt.ItemIsSelectable
                ):
                    available.append(row)

            if not available:
                return

            current = navigation.currentRow()

            if current not in available:
                target = available[0]
            else:
                index = available.index(current)
                index = max(
                    0,
                    min(len(available) - 1, index + direction),
                )
                target = available[index]

            navigation.setCurrentRow(target)
            focus_navigation()

        def keyboard_save():
            if apply_button.isEnabled():
                apply_button.click()

        bind_shortcut("Ctrl+F", focus_search)
        bind_shortcut("Ctrl+K", focus_search)
        bind_shortcut("Alt+Left", focus_navigation)
        bind_shortcut("Alt+Right", focus_current_page)

        bind_shortcut(
            "Ctrl+Page Up",
            lambda: change_category(-1),
        )

        bind_shortcut(
            "Ctrl+Page Down",
            lambda: change_category(1),
        )

        bind_shortcut("Ctrl+S", keyboard_save)

        restore.setAccessibleName(
            "Restore defaults for this category"
        )
        restore.setAccessibleDescription(
            "Restore the current category to its defaults. "
            "Changes are not written until Apply or OK is selected."
        )

        ok_button.setAccessibleName("OK")
        ok_button.setToolTip(
            "Apply changes and close Settings"
        )
        ok_button.setAccessibleDescription(
            "Save any pending preferences and close Settings."
        )

        apply_button.setAccessibleName("Apply settings")
        apply_button.setToolTip(
            "Apply changes without closing Settings (Ctrl+S)"
        )
        apply_button.setAccessibleDescription(
            "Save pending preferences and keep Settings open. "
            "Unavailable when there are no changes or "
            "a preference is invalid."
        )

        cancel_button = buttons.button(
            QDialogButtonBox.Cancel
        )

        cancel_button.setAccessibleName("Cancel settings")
        cancel_button.setAccessibleDescription(
            "Close Settings and discard pending changes. "
            "Previously applied changes are retained. "
            "Unsaved changes require confirmation."
        )

        dirty_status.setAccessibleName(
            "Configuration change status"
        )

        # Retain normal native Qt widget focus behavior.
        # No application event filter, custom focus-chain traversal,
        # forced tab ordering or teardown callbacks are necessary.
        dialog.keyboard_shortcuts = shortcuts


    install_keyboard_navigation()

    class PreferenceWheelFilter(QObject):
        """Prevent unintended changes while scrolling Settings."""

        def eventFilter(self, watched, event):
            if event.type() == QEvent.Wheel:
                event.ignore()
                return True

            return False

    wheel_filter = PreferenceWheelFilter(dialog)

    for control in (
        *dialog.findChildren(QComboBox),
        *dialog.findChildren(QSpinBox),
    ):
        control.installEventFilter(wheel_filter)

    # Native widget ownership manages filter lifetime.
    # Keep the Python wrapper alive for the dialog lifetime.
    dialog.preference_wheel_filter = wheel_filter

    return dialog


def main():
    if len(sys.argv) != 2:
        return 2

    app = QApplication(sys.argv)
    try:
        dialog = create_dialog(sys.argv[1])
    except (OSError, ValueError, RuntimeError) as error:
        QMessageBox.critical(
            None,
            "Unable to open KIMng settings",
            str(error),
        )
        return 2

    return 0 if dialog.exec() == QDialog.Accepted else 1


if __name__ == "__main__":
    sys.exit(main())
