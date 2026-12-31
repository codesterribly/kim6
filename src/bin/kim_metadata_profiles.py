"""Read-only metadata compliance over qualified MetadataReader records."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from kim_metadata_reader import _select_fields, _source_identity
from kim_metadata_sources import (
    overview_source, _normalized_language as normalized_language,
)
from kim_metadata_compare import _canonical
from kim_metadata_reader import auxiliary_metadata_diagnostic
from kim_process import checkpoint


PASS = "Passed"
FAIL = "Failed"
MISSING = "Missing"
CONFLICT = "Conflicting"
UNKNOWN = "Uninspectable"

OPERATORS = {
    "required",
    "forbidden",
    "equals",
    "allowed",
    "consistent",
    "range",
}

SOURCES = {
    "",
    "Embedded XMP",
    "XMP sidecar",
    "IPTC-IIM",
    "EXIF",
    "Embedded image",
    "Associated sidecar",
}


@dataclass(frozen=True)
class Rule:
    label: str
    field: str
    operator: str
    expected: object = None
    source: str = ""
    language: str = ""


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    rules: tuple


@dataclass(frozen=True)
class Finding:
    rule: str
    status: str
    detail: str


@dataclass(frozen=True)
class AuditResult:
    path: str
    findings: tuple
    warnings: tuple = ()

    @property
    def status(self):
        statuses = {finding.status for finding in self.findings}
        for status in (UNKNOWN, CONFLICT, FAIL, MISSING):
            if status in statuses:
                return status
        return PASS


BUILTIN_PROFILES = (
    Profile(
        "Copyright and ownership",
        "Check creator and copyright notice, including "
        "conflicting stored representations.",
        (
            Rule("Creator recorded", "Creator", "required"),
            Rule("Copyright notice recorded", "Copyright", "required"),
            Rule("Creator consistency", "Creator", "consistent"),
            Rule("Copyright consistency", "Copyright", "consistent"),
        ),
    ),
    Profile(
        "Descriptive metadata",
        "Check the descriptive fields commonly used "
        "to identify and organize delivered images.",
        (
            Rule("Title recorded", "Title", "required"),
            Rule("Description recorded", "Description", "required"),
            Rule("Keywords recorded", "Keywords", "required"),
            Rule("Creator recorded", "Creator", "required"),
            Rule("Copyright notice recorded", "Copyright", "required"),
        ),
    ),
    Profile(
        "Publication readiness",
        "Example delivery checklist for JPEG, PNG and WebP images "
        "with descriptive and ownership metadata.",
        (
            Rule(
                "Delivery format",
                "FileType",
                "allowed",
                ("JPEG", "PNG", "WEBP"),
                source="Embedded image",
            ),
            Rule(
                "Minimum image width",
                "ImageWidth",
                "range",
                (1200, 100000),
                source="Embedded image",
            ),
            Rule(
                "Minimum image height",
                "ImageHeight",
                "range",
                (800, 100000),
                source="Embedded image",
            ),
            Rule(
                "Delivery file size",
                "@size",
                "range",
                (1, 50 * 1024 * 1024),
            ),
            Rule("Title recorded", "Title", "required"),
            Rule("Creator recorded", "Creator", "required"),
            Rule("Copyright notice recorded", "Copyright", "required"),
        ),
    ),
)


def nonempty(value):
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return any(nonempty(item) for item in value)
    if isinstance(value, dict):
        return any(nonempty(item) for item in value.values())
    return value is not None




def numeric(value):
    if isinstance(value, bool):
        raise ValueError("Boolean is not a numeric observation")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Numeric observation unavailable") from exc
    if not result.is_finite():
        raise ValueError("Non-finite numeric observation")
    return result






def ancillary_metadata_warning(message):
    """Audit-specific allowance, not a global suppression policy."""
    return auxiliary_metadata_diagnostic(message) in (
        "opaque_makernotes",
        "makernotes_offsets",
        "app8_padding",
    ) or str(message).strip().casefold() == (
        "[minor] unknown app4 segment"
    )


def canonical(value):
    # Preserve audit's existing whitespace policy while
    # reusing Metadata Compare's typed serialization.
    return _canonical(
        value.strip() if isinstance(value, str) else value
    )


DESCRIPTIVE_FIELDS = frozenset((
    "title",
    "description",
    "keywords",
    "creator",
    "copyright",
    "usageterms",
))


class CompiledProfile:
    """Validate once and reuse compiled selectors across the inventory."""

    def __init__(self, profile):
        if not isinstance(profile, Profile):
            raise ValueError("Invalid metadata profile")
        if not profile.name or not 1 <= len(profile.rules) <= 64:
            raise ValueError("A profile requires 1–64 rules")

        self.profile = profile
        self.rules = []
        labels = set()

        for rule in profile.rules:
            if (
                not isinstance(rule, Rule)
                or not rule.label
                or rule.label in labels
                or rule.operator not in OPERATORS
                or rule.source not in SOURCES
                or not isinstance(rule.language, str)
            ):
                raise ValueError("Invalid or duplicate compliance rule")

            labels.add(rule.label)

            if rule.field == "@size":
                if rule.source or rule.language:
                    raise ValueError("File size has no metadata representation")
                selection = None
            else:
                selection = _select_fields((rule.field,))

            if rule.operator == "allowed":
                if not isinstance(rule.expected, (list, tuple)) or not rule.expected:
                    raise ValueError("Allowed values must be a nonempty sequence")
            elif rule.operator == "range":
                if (
                    not isinstance(rule.expected, (list, tuple))
                    or len(rule.expected) != 2
                    or numeric(rule.expected[0]) > numeric(rule.expected[1])
                ):
                    raise ValueError("Invalid numeric range")

            self.rules.append((rule, selection))

    def evaluate(self, record, *, file_size=None):
        checkpoint()

        # Absence cannot be established from a failed or
        # incomplete protected metadata inspection.
        blocking_warnings = [
            str(item) for item in record.warnings
            if not ancillary_metadata_warning(item)
        ]

        if record.error or blocking_warnings:
            detail = (
                record.error
                or "; ".join(blocking_warnings)
            )
            return AuditResult(
                record.path,
                tuple(
                    Finding(rule.label, UNKNOWN, detail)
                    for rule, _ in self.rules
                ),
                tuple(map(str, record.warnings)),
            )

        findings = []

        for rule, selector in self.rules:
            checkpoint()

            if record.warnings and (
                rule.operator == "forbidden"
                or (
                    rule.field.casefold() not in DESCRIPTIVE_FIELDS
                    and rule.field not in (
                        "@size", "FileType",
                        "ImageWidth", "ImageHeight",
                    )
                )
            ):
                findings.append(Finding(
                    rule.label,
                    UNKNOWN,
                    "Inspection coverage is limited: "
                    + "; ".join(map(str, record.warnings)),
                ))
                continue

            if rule.field == "@size":
                if file_size is None:
                    findings.append(Finding(
                        rule.label, UNKNOWN,
                        "Qualified file size unavailable",
                    ))
                    continue
                observed = [(file_size, "File")]
            else:
                observed = []

                for entry in record.entries:
                    if not selector.includes(entry):
                        continue

                    source = overview_source(entry, record)

                    if rule.source and source != rule.source:
                        continue

                    if (
                        rule.language
                        and normalized_language(entry.language)
                        != normalized_language(rule.language)
                    ):
                        continue

                    provenance = source
                    if entry.language:
                        provenance += " · " + entry.language

                    if nonempty(entry.value):
                        observed.append((entry.value, provenance))

            findings.append(self._evaluate_rule(rule, observed))

        return AuditResult(
            record.path,
            tuple(findings),
            tuple(map(str, record.warnings)),
        )

    @staticmethod
    def _evaluate_rule(rule, observed):
        def result(status, detail):
            return Finding(rule.label, status, detail)

        if rule.operator == "forbidden":
            if observed:
                return result(
                    FAIL,
                    "Forbidden field has recorded values",
                )
            return result(PASS, "No matching nonempty value")

        if not observed:
            return result(MISSING, "Required observation unavailable")

        if rule.operator == "required":
            return result(
                PASS,
                ", ".join(dict.fromkeys(source for _, source in observed)),
            )

        values = [value for value, _ in observed]

        if rule.operator == "consistent":
            if len({canonical(value) for value in values}) > 1:
                return result(
                    CONFLICT,
                    "Recorded representations contain different values",
                )
            return result(PASS, "Recorded values agree")

        if rule.operator == "equals":
            passed = all(
                canonical(value) == canonical(rule.expected)
                for value in values
            )
        elif rule.operator == "allowed":
            allowed = {
                canonical(value) for value in rule.expected
            }
            passed = all(canonical(value) in allowed for value in values)
        elif rule.operator == "range":
            try:
                low, high = map(numeric, rule.expected)
                passed = all(
                    low <= numeric(value) <= high
                    for value in values
                )
            except ValueError:
                return result(UNKNOWN, "Numeric value cannot be qualified")
        else:
            raise ValueError("Unknown compliance operator")

        return result(
            PASS if passed else FAIL,
            "Matches requirement" if passed
            else "Recorded value does not satisfy requirement",
        )


def qualified_file_size(record):
    """Validate the complete protected MetadataReader identity."""
    expected = record.identities.get(record.path)

    if expected is None:
        return None

    try:
        info = Path(record.path).lstat()

        if _source_identity(info) != tuple(expected):
            return None

        return info.st_size

    except (OSError, ValueError):
        return None


# Existing saved profile document contracts.
import json
import re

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


def privacy_profile_is_builtin(name):
    return any(
        name == builtin_name
        for builtin_name, strategy, fields in PRIVACY_BUILTINS
    )


def profile_names(document, exclude=None, reserved=()):
    names = {name.casefold() for name in reserved}
    names.update(
        profile["name"].casefold()
        for profile in document["profiles"]
        if profile["name"] != exclude
    )
    return names


def append_named_profile(document, profile):
    document["profiles"].append(profile)
    document["active"] = profile["name"]


def rename_named_profile(document, previous, name):
    for profile in document["profiles"]:
        if profile["name"] == previous:
            profile["name"] = name
            break
    document["active"] = name


def remove_named_profile(document, name):
    document["profiles"] = [
        profile for profile in document["profiles"]
        if profile["name"] != name
    ]


# Unified profiles describe fields and optional values.
# Consumers choose the operation independently.


PROFILE_DOCUMENT_SCHEMA = 2
PROFILE_LIMIT = 64
PROFILE_FIELD_LIMIT = 128
PROFILE_DOCUMENT_BYTES = 262144
METADATA_PROFILE_KEY = "KIM_METADATA_PROFILES"

RETIRED_METADATA_PROFILE_KEYS = frozenset({
    "KIM_COPYRIGHT_PROFILES",
    "KIM_METADATA_PRIVACY_PROFILES",
    "KIM_COPYRIGHT_CREATOR",
    "KIM_COPYRIGHT_NOTICE",
    "KIM_COPYRIGHT_USAGE_RIGHTS",
})


def validate_metadata_profile(document):
    """A profile describes fields and optional values, never operations."""
    if (
        not isinstance(document, dict)
        or set(document) != {"name", "description", "fields"}
    ):
        raise ValueError("Invalid metadata profile.")

    name = document["name"]
    description = document["description"]
    fields = document["fields"]

    if not valid_privacy_profile_name(name):
        raise ValueError("Invalid metadata profile name.")

    if (
        not isinstance(description, str)
        or len(description) > 2000
        or "\0" in description
    ):
        raise ValueError("Invalid metadata profile description.")

    if not isinstance(fields, list) or len(fields) > PROFILE_FIELD_LIMIT:
        raise ValueError("Invalid metadata profile field inventory.")

    normalized = []
    seen = set()

    for field in fields:
        if (
            not isinstance(field, dict)
            or set(field) != {"selector", "value"}
        ):
            raise ValueError("Invalid metadata profile field.")

        selector = field["selector"]
        value = field["value"]

        if (
            not isinstance(selector, str)
            or selector.startswith("category:")
        ):
            raise ValueError("Choose an individual metadata field.")

        _select_fields((selector,))

        if selector.casefold() in seen:
            raise ValueError("Duplicate metadata field.")

        if value is not None:
            values = value if isinstance(value, list) else [value]

            if (
                not values
                or len(values) > 256
                or any(
                    not isinstance(item, str)
                    or not item.strip()
                    or len(item) > 10000
                    or "\0" in item
                    for item in values
                )
            ):
                raise ValueError("Invalid metadata field value.")

        seen.add(selector.casefold())

        normalized.append({
            "selector": selector,
            "value": list(value) if isinstance(value, list) else value,
        })

    return {
        "name": name,
        "description": description,
        "fields": normalized,
    }


def builtin_metadata_profiles():
    """Explicit starter collections, not exhaustive privacy policies."""
    ownership = (
        "Creator", "Copyright", "UsageTerms", "Credit",
    )

    descriptive = (
        "Title", "Description", "Keywords",
    )

    definitions = (
        (
            "Copyright and ownership",
            "Common ownership, licensing and attribution fields.",
            ownership + (
                "CopyrightStatus", "WebStatement", "Rights",
            ),
        ),
        (
            "Personal information",
            "Common identity and contact fields.",
            (
                "Creator", "Artist", "OwnerName",
                "CreatorContactInfo", "CreatorWorkEmail",
                "CreatorWorkTelephone", "CreatorWorkURL",
                "CreatorAddress", "CreatorCity",
                "CreatorRegion", "CreatorPostalCode",
                "CreatorCountry", "PersonInImage",
            ),
        ),
        (
            "Geographic information",
            "Common position, direction and geographic description fields.",
            (
                "GPSLatitude", "GPSLatitudeRef",
                "GPSLongitude", "GPSLongitudeRef",
                "GPSAltitude", "GPSAltitudeRef",
                "GPSPosition", "GPSImgDirection",
                "GPSImgDirectionRef", "GPSDateStamp",
                "GPSTimeStamp", "GPSProcessingMethod",
                "GPSAreaInformation", "Location",
                "City", "State", "Country", "CountryCode",
            ),
        ),
        (
            "Equipment identifiers",
            "Common equipment and image identifiers.",
            (
                "SerialNumber", "BodySerialNumber",
                "LensSerialNumber", "InternalSerialNumber",
                "CameraOwnerName", "ImageUniqueID",
            ),
        ),
        (
            "Descriptive metadata",
            "Common title, caption and descriptive fields.",
            descriptive + (
                "Headline", "Rating", "Subject",
            ),
        ),
        (
            "Camera and exposure",
            "Common camera, lens, exposure and capture fields.",
            (
                "Make", "Model", "LensModel",
                "ISO", "ExposureTime", "FNumber",
                "FocalLength", "ExposureCompensation",
                "ExposureProgram", "MeteringMode",
                "WhiteBalance", "Flash", "DateTimeOriginal",
            ),
        ),
        (
            "AI information",
            "Explicit AI-related fields and the digital source type.",
            (
                "XMP-iptcExt:AIPromptInformation",
                "XMP-iptcExt:AIPromptWriterName",
                "XMP-iptcExt:AISystemUsed",
                "XMP-iptcExt:AISystemVersionUsed",
                "XMP-iptcExt:DigitalSourceType",
            ),
        ),
        (
            "Publication essentials",
            "Common ownership and descriptive publication fields.",
            ownership + descriptive,
        ),
    )

    return tuple(
        validate_metadata_profile({
            "name": name,
            "description": description,
            "fields": [
                {"selector": selector, "value": None}
                for selector in selectors
            ],
        })
        for name, description, selectors in definitions
    )


def validate_metadata_profile_document(document):
    if (
        not isinstance(document, dict)
        or set(document) != {"schema", "profiles"}
        or type(document["schema"]) is not int
        or document["schema"] != PROFILE_DOCUMENT_SCHEMA
    ):
        raise ValueError("Invalid metadata profile document.")

    profiles = document["profiles"]

    if not isinstance(profiles, list) or len(profiles) > PROFILE_LIMIT:
        raise ValueError("Invalid metadata profile inventory.")

    names = {
        item["name"].casefold()
        for item in builtin_metadata_profiles()
    }

    normalized = []

    for profile in profiles:
        profile = validate_metadata_profile(profile)
        name = profile["name"].casefold()

        if name in names:
            raise ValueError("Duplicate or reserved metadata profile name.")

        names.add(name)
        normalized.append(profile)

    return {
        "schema": PROFILE_DOCUMENT_SCHEMA,
        "profiles": normalized,
    }


def encode_metadata_profile_document(document):
    raw = json.dumps(
        validate_metadata_profile_document(document),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )

    if len(raw.encode("utf-8")) > PROFILE_DOCUMENT_BYTES:
        raise ValueError("Metadata profile document exceeds its size limit.")

    return raw


def decode_metadata_profile_document(raw):
    if (
        not isinstance(raw, str)
        or len(raw.encode("utf-8")) > PROFILE_DOCUMENT_BYTES
    ):
        raise ValueError("Invalid metadata profile document size.")

    try:
        return validate_metadata_profile_document(
            json.loads(raw, object_pairs_hook=privacy_unique_object)
        )
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("Invalid metadata profile document.") from exc


def default_metadata_profile_document():
    return {
        "schema": PROFILE_DOCUMENT_SCHEMA,
        "profiles": [],
    }


def available_metadata_profiles(document):
    return [
        *builtin_metadata_profiles(),
        *document["profiles"],
    ]


def configured_metadata_profile(document, name):
    return next(
        (profile for profile in available_metadata_profiles(document)
         if profile["name"] == name),
        None,
    )


def profile_field_label(selector):
    from kim_metadata_sources import OVERVIEW_CATALOG

    for field in OVERVIEW_CATALOG:
        if selector.casefold() == field.selector.casefold():
            return field.label

    return selector


def metadata_profile_audit(profile, operation):
    """Interpret a field collection using an explicitly chosen audit action."""
    profile = validate_metadata_profile(profile)

    if operation not in (
        "Check fields and values",
        "Check populated",
        "Check absence",
    ):
        raise ValueError("Unsupported metadata audit operation.")

    rules = []

    for field in profile["fields"]:
        value = field["value"]

        if operation == "Check absence":
            operator = "forbidden"
            expected = None
        elif operation == "Check fields and values" and value is not None:
            operator = "equals"
            expected = value
        else:
            operator = "required"
            expected = None

        rule_field = field["selector"]
        rule_language = ""
        if rule_field.casefold().endswith("-x-default"):
            base = rule_field[:-len("-x-default")]
            if base.casefold() in {
                "xmp-dc:title",
                "xmp-dc:description",
                "xmp-dc:rights",
                "xmp-xmprights:usageterms",
            }:
                rule_field = base
                rule_language = "x-default"

        rules.append(Rule(
            label=field["selector"],
            field=rule_field,
            operator=operator,
            expected=expected,
            language=rule_language,
        ))

    if not rules:
        raise ValueError("This profile contains no metadata fields.")

    if len(rules) > 64:
        raise ValueError("An audit currently supports up to 64 fields.")

    result = Profile(
        name=profile["name"],
        description=profile["description"],
        rules=tuple(rules),
    )

    CompiledProfile(result)
    return result
