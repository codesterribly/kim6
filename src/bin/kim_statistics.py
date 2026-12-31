"""Read-only image observations and collection statistics."""

from collections import Counter, defaultdict
from decimal import Decimal
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
import math
import os
from pathlib import Path
import re

from kim_metadata_reader import (
    _source_identity,
    _xmp_sidecar_index,
    associated_xmp_sidecars,
    read_metadata,
)
from kim_metadata_sources import SOURCE_PRIORITY_DEFAULT, preferred_entry
from kim_process import checkpoint
from kim_location import (
    instant, optional_gps, optional_gps_record, parse_gpx,
    summarize as summarize_location,
)


PHOTO_FIELDS = {
    "make": ("Make",),
    "model": ("Model",),
    "lens": ("LensModel", "LensID", "Lens"),
    "focal_length": ("FocalLength",),
    "equivalent_focal_length": ("FocalLengthIn35mmFormat",),
    "aperture": ("FNumber",),
    "shutter_speed": ("ExposureTime",),
    "iso": ("ISO", "PhotographicSensitivity", "ISOSpeedRatings"),
    "exposure_compensation": ("ExposureCompensation", "ExposureBiasValue"),
    "capture_date": ("DateTimeOriginal",),
}

TECHNICAL_FIELDS = (
    "FileType",
    "MajorBrand",
    "CompatibleBrands",
    "ImageWidth",
    "ImageHeight",
    "BitsPerSample",
    "BitDepth",
    "ImagePixelDepth",
    "BitDepthLuma",
    "BitDepthChroma",
    "Channels",
)

GEOGRAPHIC_FIELDS = (
    "GPSLatitude",
    "GPSLatitudeRef",
    "GPSLongitude",
    "GPSLongitudeRef",
    "GPSMapDatum",
    "GPSAltitude",
    "GPSAltitudeRef",
    "GPSImgDirection",
    "GPSImgDirectionRef",
    "OffsetTimeOriginal",
    "SubSecTimeOriginal",
    "City",
    "State",
    "Country",
    "CountryName",
)

STATISTICS_FIELDS = tuple(dict.fromkeys(
    [tag for aliases in PHOTO_FIELDS.values() for tag in aliases]
    + list(TECHNICAL_FIELDS)
    + list(GEOGRAPHIC_FIELDS)
))

NUMERIC_FIELDS = frozenset((
    "focal_length",
    "equivalent_focal_length",
    "aperture",
    "shutter_speed",
    "iso",
    "exposure_compensation",
))

PRIMARY_GROUPS = frozenset((
    "file", "png", "gif", "bmp", "riff", "ifd0",
    "jpeg2000", "jxl", "photoshop", "exr", "dds",
))


@dataclass(frozen=True)
class Observation:
    path: str
    identities: tuple
    values: dict
    provenance: dict
    warnings: tuple = ()
    error: str | None = None
    priority: tuple | None = None
    sidecars: tuple[str, ...] = ()

    def is_current(
        self,
        *,
        priority=None,
        check_sidecars=True,
        _directory_index=None,
        require_priority=False,
    ):
        if not self.identities:
            return False
        if priority is not None:
            expected_priority = tuple(priority)
            if self.priority is None:
                if require_priority:
                    return False
            elif tuple(self.priority) != expected_priority:
                return False
        try:
            for path, expected in self.identities:
                if _source_identity(os.stat(path, follow_symlinks=False)) != expected:
                    return False
            if check_sidecars:
                current_sidecars = {
                    os.path.abspath(candidate)
                    for candidate in associated_xmp_sidecars(
                        self.path,
                        _directory_index=_directory_index,
                    )
                }
                observed_sidecars = {
                    os.path.abspath(path)
                    for path in (
                        self.sidecars
                        if self.sidecars
                        else (
                            path
                            for path, _ in self.identities
                            if path != self.path
                        )
                    )
                }
                if current_sidecars != observed_sidecars:
                    return False
            return True
        except OSError:
            return False


def partition_reusable_observations(
    paths,
    observations,
    *,
    priority=None,
    progress=None,
):
    """Split requested paths into valid reusable Observations and paths to inspect.

    Indexes adjacent XMP sidecars once per unique parent directory so large
    selections remain O(directories) for sidecar discovery and O(n) for stats.
    Never opens image file contents and respects cancellation checkpoints.
    """
    candidates = {}
    for observation in observations or ():
        if observation is None or getattr(observation, "error", None):
            continue
        candidates[os.path.abspath(observation.path)] = observation

    directory_indexes = {}
    reusable = []
    stale = []
    requested = list(paths)
    total = len(requested)

    for index, raw_path in enumerate(requested, 1):
        checkpoint()
        key = os.path.abspath(raw_path)
        observation = candidates.get(key)
        if observation is not None:
            parent = Path(key).parent
            dir_index = directory_indexes.get(parent)
            if dir_index is None:
                dir_index = _xmp_sidecar_index(parent)
                directory_indexes[parent] = dir_index
            if observation.is_current(
                priority=priority,
                check_sidecars=True,
                _directory_index=dir_index,
                require_priority=priority is not None,
            ):
                reusable.append(observation)
            else:
                stale.append(raw_path)
        else:
            stale.append(raw_path)
        if progress and (index == total or index % 500 == 0):
            progress(
                index,
                total,
                f"Checking existing observations ({index:,} of {total:,})",
            )

    return reusable, stale


def numeric_value(value, *, signed=False):
    if type(value) not in (str, int, float):
        return None

    try:
        if isinstance(value, str):
            value = value.strip()
            if len(value) > 100:
                return None
            value = float(Fraction(value))
        else:
            value = float(value)

        if not math.isfinite(value):
            return None

        if not signed and value <= 0:
            return None

        return value
    except (ValueError, TypeError, OverflowError, ZeroDivisionError):
        return None


def text_value(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > 4096:
        return None
    return value


def capture_value(value):
    """Preserve recorded wall-clock time; never infer a timezone."""
    if not isinstance(value, str) or len(value) > 128:
        return None

    value = re.sub(
        r"^(\d{4}):(\d{2}):(\d{2})",
        r"\1-\2-\3",
        value.strip(),
    )

    if not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}"
        r"(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?",
        value,
    ):
        return None

    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None

    return value.replace("T", " ")


def observe(record, priority=SOURCE_PRIORITY_DEFAULT):
    """Reduce a protected metadata record to statistical scalar observations."""
    values = {}
    provenance = {}

    def result(error=None):
        return Observation(
            record.path,
            tuple(sorted(record.identities.items())),
            values,
            provenance,
            tuple(record.warnings),
            error,
            tuple(priority),
            tuple(record.sidecars),
        )

    if record.path not in record.identities:
        return result(record.error or "Source identity unavailable")

    if record.error:
        # ExifTool does not recognize every valid DDS representation.
        # Reuse protected signature recognition without claiming that
        # metadata extraction or pixel decoding succeeded.
        if (
            Path(record.path).suffix.casefold() == ".dds"
            and "unknown file type" in record.error.casefold()
        ):
            from kim_health_formats import qualify_content_alias

            stamp = record.identities[record.path]
            expected = (
                stamp[0], stamp[1], stamp[6], stamp[8], stamp[9],
            )

            try:
                kind = qualify_content_alias(
                    Path(record.path), expected, "", set(), "dds",
                )
            except (OSError, ValueError):
                return result(record.error)

            if kind == "DDS":
                values.update({
                    "format": "DDS",
                    "recognized_image_format": True,
                    "bytes": stamp[6],
                })
                return Observation(
                    record.path,
                    tuple(sorted(record.identities.items())),
                    values,
                    provenance,
                    tuple(record.warnings) + (
                        "DDS signature recognized; metadata extraction unavailable.",
                    ),
                    None,
                    tuple(priority),
                    tuple(record.sidecars),
                )

        return result(record.error)

    indexed = defaultdict(list)
    for entry in record.entries:
        indexed[entry.name.casefold()].append(entry)

    def remember(key, value, entry):
        if value is not None:
            values[key] = value
            provenance[key] = (entry.source, entry.qualified_name)

    for key, aliases in PHOTO_FIELDS.items():
        checkpoint()

        entries = [
            entry
            for alias in aliases
            for entry in indexed[alias.casefold()]
        ]

        entry = preferred_entry(entries, record, priority)
        if entry is None:
            continue

        if key in NUMERIC_FIELDS:
            value = numeric_value(
                entry.value,
                signed=key == "exposure_compensation",
            )
        elif key == "capture_date":
            value = capture_value(entry.value)
        else:
            value = text_value(entry.value)

        remember(key, value, entry)

    def technical(tag, normalize, allowed=PRIMARY_GROUPS):
        candidates = []

        for entry in indexed[tag.casefold()]:
            if entry.source != record.path:
                continue

            groups = {group.casefold() for group in entry.groups}
            if not groups.intersection(allowed):
                continue

            value = normalize(entry.value)
            if value is not None:
                candidates.append((value, entry))

        if not candidates:
            return None, None

        if len({value for value, _ in candidates}) != 1:
            return None, None

        return candidates[0]

    def positive_integer(value):
        number = numeric_value(value)
        return int(number) if number is not None and number.is_integer() else None

    format_name, entry = technical("FileType", text_value, {"file"})

    if format_name:
        from kim_health_inspection import FORMATS
        from kim_health_formats import qualify_content_alias

        brands = set()
        for tag in ("majorbrand", "compatiblebrands"):
            for brand_entry in indexed[tag]:
                if brand_entry.source != record.path:
                    continue
                if "QuickTime" not in brand_entry.groups:
                    continue

                brand = brand_entry.value
                brands.update(
                    map(str, brand)
                    if isinstance(brand, list)
                    else str(brand).split()
                )

        if format_name in (
            "MP4", "HEIF", "HEIC", "AVIF", "ICO"
        ) or Path(record.path).suffix.casefold() in (
            ".ico", ".cur", ".dds"
        ):
            stamp = record.identities[record.path]
            expected = (
                stamp[0], stamp[1], stamp[6],
                stamp[8], stamp[9],
            )
            try:
                format_name = qualify_content_alias(
                    Path(record.path),
                    expected,
                    format_name,
                    brands,
                    Path(record.path).suffix.lstrip(".").casefold(),
                )
            except (OSError, ValueError) as exc:
                return result(str(exc))

        recognized = FORMATS.get(format_name)

        if format_name.startswith("WEBP"):
            format_name = "WEBP"
            recognized = FORMATS.get(format_name)

        values["recognized_image_format"] = bool(recognized)

        if recognized:
            format_name = recognized[0]

    remember("format", format_name, entry)

    width, width_entry = technical("ImageWidth", positive_integer)
    height, height_entry = technical("ImageHeight", positive_integer)

    remember("width", width, width_entry)
    remember("height", height, height_entry)

    if width is not None and height is not None:
        values["dimensions"] = (width, height)

    def depth(value):
        if isinstance(value, str):
            parts = re.split(r"[\s,]+", value.strip())
        elif isinstance(value, (list, tuple)):
            parts = value
        else:
            parts = (value,)

        depths = tuple(positive_integer(part) for part in parts)
        if not depths or None in depths:
            return None

        return depths[0] if len(set(depths)) == 1 else depths

    # BMP BitDepth describes packed pixel depth, not the
    # number of bits in an individual color sample.
    depth_tags = (
        ("BitsPerSample",)
        if format_name == "BMP"
        else ("BitsPerSample", "BitDepth")
    )

    depths = [
        technical(tag, depth)
        for tag in depth_tags
    ]
    depths = [(value, entry) for value, entry in depths if value is not None]

    if depths and len({value for value, _ in depths}) == 1:
        remember("sample_depth", *depths[0])

    if format_name in ("HEIC/HEIF", "AVIF"):
        component_depth, component_entry = technical(
            "ImagePixelDepth", depth, {"quicktime"}
        )

        luma_depth, luma_entry = technical(
            "BitDepthLuma", positive_integer, {"quicktime"}
        )
        chroma_depth, chroma_entry = technical(
            "BitDepthChroma", positive_integer, {"quicktime"}
        )

        if component_depth is not None:
            remember("sample_depth", component_depth, component_entry)
        elif (
            luma_depth is not None
            and chroma_depth is not None
            and luma_depth == chroma_depth
        ):
            remember("sample_depth", luma_depth, luma_entry)

    elif format_name == "EXR":
        def exr_depth(value):
            channels = value if isinstance(value, list) else [value]
            types = {"half": 16, "float": 32, "uint": 32}
            observed = []

            for channel in channels:
                if not isinstance(channel, str):
                    return None

                parts = channel.split()

                if len(parts) < 4 or parts[-3].casefold() not in types:
                    return None

                observed.append(types[parts[-3].casefold()])

            if not observed:
                return None

            return (
                observed[0] if len(set(observed)) == 1
                else tuple(observed)
            )

        channel_depth, channel_entry = technical(
            "Channels", exr_depth, {"openexr"}
        )
        remember("sample_depth", channel_depth, channel_entry)

    stamp = record.identities[record.path]
    values["bytes"] = stamp[6]

    equipment = tuple(values.get(key) for key in ("make", "model", "lens"))
    if any(equipment):
        values["equipment"] = equipment

    if "capture_date" in values:
        values["capture_day"] = values["capture_date"][:10]

        source_path, qualified = provenance["capture_date"]
        selected = next(
            entry for entry in indexed["datetimeoriginal"]
            if entry.source == source_path
            and entry.qualified_name == qualified
        )

        def companion(name):
            candidates = [
                entry.value for entry in indexed[name.casefold()]
                if entry.source == selected.source
                and entry.groups[:2] == selected.groups[:2]
            ]
            if len({str(value) for value in candidates}) > 1:
                raise ValueError("Conflicting " + name)
            return str(candidates[0]) if candidates else ""

        try:
            offset = companion("OffsetTimeOriginal")
            subsec = companion("SubSecTimeOriginal")
            values["capture_utc"] = instant(
                values["capture_date"],
                subsec=subsec,
                offset=offset,
            )
        except ValueError:
            pass

    values.update(geographic_observation(record))

    for tag, key in (
        ("City", "city"),
        ("State", "state"),
        ("Country", "country"),
        ("CountryName", "country_name"),
    ):
        entry = preferred_entry(indexed[tag.casefold()], record, priority)
        if entry is not None:
            remember(key, text_value(entry.value), entry)

    return result()


def inspect_images(
    paths, *, priority=SOURCE_PRIORITY_DEFAULT,
    timeout=3600, progress=None, observation_ready=None,
):
    """Use the shared protected reader without decoding image pixels."""
    observations = {}

    def admit(record):
        checkpoint()
        observation = observe(record, priority)
        observations[record.path] = observation
        if observation_ready is not None:
            observation_ready(observation)

    records = read_metadata(
        paths,
        fields=STATISTICS_FIELDS,
        numeric=True,
        timeout=timeout,
        progress=progress,
        **({"image_ready": admit} if observation_ready is not None else {}),
    )

    if observation_ready is None:
        for record in records.values():
            admit(record)

    return [observations[path] for path in records]


GROUP_FIELDS = (
    "make",
    "model",
    "lens",
    "equipment",
    "focal_length",
    "equivalent_focal_length",
    "aperture",
    "shutter_speed",
    "iso",
    "exposure_compensation",
    "capture_day",
    "format",
    "dimensions",
    "sample_depth",
    "gps_state",
    "city",
    "state",
    "country",
    "country_name",
)


class CollectionStatistics:
    """Incremental aggregation with image membership for interactive filtering."""

    def __init__(self):
        self.observations = {}
        self.counts = {key: Counter() for key in GROUP_FIELDS}
        self.members = {key: defaultdict(list) for key in GROUP_FIELDS}
        self.storage = 0
        self.failed = 0
        self.with_warnings = 0

    def add(self, observation):
        checkpoint()
        path = observation.path

        if path in self.observations:
            raise ValueError("Duplicate statistical source")

        self.observations[path] = observation

        if observation.error:
            self.failed += 1

        if observation.warnings:
            self.with_warnings += 1

        self.storage += observation.values.get("bytes", 0)

        for key in GROUP_FIELDS:
            value = observation.values.get(key)
            self.counts[key][value] += 1
            self.members[key][value].append(path)

    @property
    def total(self):
        return len(self.observations)

    def subset(self, field, value):
        return tuple(self.members[field].get(value, ()))

    def distribution(self, field):
        return self.counts[field].most_common()

    def missing(self, field):
        return self.counts[field][None]


def summarize(observations):
    statistics = CollectionStatistics()
    for observation in observations:
        statistics.add(observation)
    return statistics




EXPOSURE_RANGES = {
    "focal_length": (14, 24, 35, 50, 85, 135, 200, 300, 600),
    "equivalent_focal_length": (14, 24, 35, 50, 85, 135, 200, 300, 600),
    "aperture": (1.4, 2, 2.8, 4, 5.6, 8, 11, 16, 22),
    "shutter_speed": (
        1 / 4000, 1 / 2000, 1 / 1000,
        1 / 500, 1 / 250, 1 / 125,
        1 / 60, 1 / 30, 1 / 15,
        1 / 8, 1 / 4, 1 / 2,
        1, 2, 4, 8, 30,
    ),
    "iso": (100, 200, 400, 800, 1600, 3200, 6400, 12800),
    "exposure_compensation": (
        -3, -2, -1, -.5, -.125, .125, .5, 1, 2, 3,
    ),
}


def grouped_distribution(statistics, field, grouping):
    """Group existing observations without rereading source metadata.

    Return grouped values and their exact image memberships.
    Numeric ranges are lower-inclusive and upper-exclusive.
    """
    from bisect import bisect_right

    if field == "capture_day":
        lengths = {"year": 4, "month": 7, "day": 10}

        if grouping not in lengths:
            raise ValueError("Unsupported capture date grouping")

        length = lengths[grouping]

        def group(value):
            return value[:length]

    elif field in EXPOSURE_RANGES and grouping == "ranges":
        boundaries = EXPOSURE_RANGES[field]

        def group(value):
            index = bisect_right(boundaries, value)

            return (
                boundaries[index - 1] if index else None,
                boundaries[index] if index < len(boundaries) else None,
            )

    else:
        raise ValueError("Unsupported statistical grouping")

    members = defaultdict(list)

    for value, paths in statistics.members[field].items():
        checkpoint()

        key = None if value is None else group(value)
        members[key].extend(paths)

    return [
        (value, len(paths), paths)
        for value, paths in members.items()
    ]


def storage_distribution(statistics):
    """Account for known storage by detected format.

    A missing file size is not interpreted as zero bytes.
    """
    groups = {}

    for observation in statistics.observations.values():
        checkpoint()

        values = observation.values
        kind = values.get("format")

        row = groups.setdefault(kind, {
            "format": kind,
            "images": 0,
            "measured": 0,
            "bytes": 0,
            "paths": [],
        })

        row["images"] += 1
        row["paths"].append(observation.path)

        size = values.get("bytes")

        if type(size) is int and size >= 0:
            row["measured"] += 1
            row["bytes"] += size

    total = sum(row["bytes"] for row in groups.values())

    for row in groups.values():
        row["average"] = (
            row["bytes"] / row["measured"]
            if row["measured"] else None
        )

        row["share"] = (
            100 * row["bytes"] / total
            if total else None
        )

    return sorted(
        groups.values(),
        key=lambda row: (
            row["format"] is None,
            -row["bytes"],
            str(row["format"]),
        ),
    )



def geographic_observation(record):
    """Adapt protected metadata to the existing stored-GPS validator.

    Keep embedded and sidecar sources separate. Never use calculated
    Composite coordinates or combine axes from different representations.
    """
    raw = {}
    source_ids = {
        source: index
        for index, source in enumerate(sorted(record.identities))
    }

    for entry in record.entries:
        if not entry.name.startswith("GPS"):
            continue

        if entry.source not in source_ids:
            continue

        groups = entry.groups

        if len(groups) < 2:
            continue

        group = groups[1]

        if group not in ("GPS", "XMP-exif"):
            continue

        key = ":".join((
            group,
            "Location",
            "Source" + str(source_ids[entry.source]),
            *groups[3:],
            entry.name,
        ))

        if key in raw:
            base = key.rsplit(":", 1)[0]
            index = 1
            while key in raw:
                key = f"{base}:Copy{index}:{entry.name}"
                index += 1

        raw[key] = entry.value

    location = summarize_location(raw)
    result = {"gps_state": location["state"]}

    if location["position"] is None:
        return result

    result["position"] = tuple(location["position"])

    optional = (
        ("GPSAltitude", "altitude", -12000, 100000),
        ("GPSImgDirection", "direction", 0, 359.999999),
    )

    for tag, key, low, high in optional:
        try:
            value, reference = optional_gps_record(
                raw, tag, low, high
            )
        except ValueError:
            continue

        if value is not None:
            result[key] = value
            if key == "direction":
                result["direction_reference"] = reference

    return result


def distance_metres(first, second):
    """Great-circle distance estimate, not recorded route length."""
    lat1, lon1 = map(math.radians, first)
    lat2, lon2 = map(math.radians, second)

    hav = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2)
        * math.sin((lon2 - lon1) / 2) ** 2
    )

    return 2 * 6371008.8 * math.asin(
        math.sqrt(min(1, max(0, hav)))
    )


def geographic_statistics(observations):
    """Summarize qualified coordinates without network lookups."""
    positions = []
    altitudes = []
    states = Counter()

    for observation in observations:
        checkpoint()
        values = observation.values
        states[values.get("gps_state", "unavailable")] += 1

        if "position" in values:
            positions.append(values["position"])

        if "altitude" in values:
            altitudes.append(values["altitude"])

    return {
        "geotagged": len(positions),
        "distinct_positions": len(set(positions)),
        "states": dict(states),
        "latitude_range": (
            (min(p[0] for p in positions), max(p[0] for p in positions))
            if positions else None
        ),
        "altitude_count": len(altitudes),
        "altitude_range": (
            (min(altitudes), max(altitudes))
            if altitudes else None
        ),
    }


def chronological_statistics(
    observations, *, gap_seconds=1800, gap_metres=1000
):
    """Group comparable timestamps into configurable shooting sessions.

    UTC-qualified observations are comparable across cameras.
    Offsetless observations remain separate by camera model and make.
    Their elapsed times are recorded-clock estimates, not UTC durations.
    """
    if not math.isfinite(gap_seconds) or gap_seconds <= 0:
        raise ValueError("Session time gap must be positive")

    if not math.isfinite(gap_metres) or gap_metres <= 0:
        raise ValueError("Session distance gap must be positive")

    cohorts = defaultdict(list)
    missing = 0

    for observation in observations:
        checkpoint()
        values = observation.values
        if "capture_utc" in values:
            cohorts[("utc",)].append(
                (values["capture_utc"], observation)
            )
        elif (
            "capture_date" in values
            and values.get("make")
            and values.get("model")
        ):
            try:
                clock = datetime.fromisoformat(
                    values["capture_date"].replace("Z", "+00:00")
                )
                if clock.tzinfo is not None:
                    missing += 1
                    continue
                delta = clock - datetime(1970, 1, 1)
                seconds = (
                    Decimal(delta.days * 86400 + delta.seconds)
                    + Decimal(delta.microseconds) / 1000000
                )
            except ValueError:
                missing += 1
                continue

            cohort = ("recorded-clock", values["make"], values["model"])
            cohorts[cohort].append((seconds, observation))
        else:
            missing += 1

    sessions = []

    for cohort, items in cohorts.items():
        checkpoint()
        items.sort(key=lambda item: (item[0], item[1].path))

        session = None
        previous = None
        previous_position = None

        for seconds, observation in items:
            checkpoint()
            position = observation.values.get("position")
            elapsed = (
                float(seconds - previous)
                if previous is not None else None
            )

            distance = (
                distance_metres(previous_position, position)
                if previous_position is not None and position is not None
                else None
            )

            if (
                session is None
                or elapsed > gap_seconds
                or (distance is not None and distance > gap_metres)
            ):
                session = {
                    "clock": cohort,
                    "start": seconds,
                    "end": seconds,
                    "paths": [],
                    "geotagged": 0,
                }
                sessions.append(session)

            session["end"] = seconds
            session["paths"].append(observation.path)
            session["geotagged"] += position is not None

            previous = seconds
            previous_position = position

    for session in sessions:
        session["duration_seconds"] = float(
            session["end"] - session["start"]
        )
        session["images"] = len(session["paths"])

    return {
        "sessions": sessions,
        "unqualified_timestamps": missing,
        "gap_seconds": gap_seconds,
        "gap_metres": gap_metres,
    }


def gpx_statistics(path):
    """Statistics from the existing qualified GPX parser.

    Never bridge segment boundaries or invalid fixes. Distances are
    sums of great-circle estimates between recorded track points.
    """
    return summarize_gpx(parse_gpx(path))


def summarize_gpx(track):
    """Summarize an already qualified GPX inspection."""
    path = track["path"]
    distance = 0.0
    duration = Decimal(0)
    ascent = 0.0
    descent = 0.0
    elevations = []
    elevation_edges = 0

    for _, fixes in track["segments"]:
        checkpoint()

        duration += fixes[-1][0] - fixes[0][0]

        for fix in fixes:
            checkpoint()
            if fix[3] is not None:
                elevations.append(fix[3])

        for first, second in zip(fixes, fixes[1:]):
            checkpoint()

            distance += distance_metres(
                first[1:3], second[1:3]
            )

            if first[3] is not None and second[3] is not None:
                change = second[3] - first[3]
                ascent += max(0, change)
                descent += max(0, -change)
                elevation_edges += 1

    return {
        "path": str(path),
        "points": track["count"],
        "segments": len(track["segments"]),
        "invalid_points": track["invalid"],
        "start": track["start"],
        "end": track["end"],
        "distance_metres": distance,
        "duration_seconds": float(duration),
        "altitude_count": len(elevations),
        "altitude_range": (
            (min(elevations), max(elevations))
            if elevations else None
        ),
        "ascent_metres": ascent if elevation_edges else None,
        "descent_metres": descent if elevation_edges else None,
        "elevation_edges": elevation_edges,
        "identity": track["identity"],
    }


def report_document(statistics, geography, chronology, gpx=None, excluded=()):
    """Produce a portable snapshot without retaining raw metadata responses."""
    distributions = {}

    for field in GROUP_FIELDS:
        checkpoint()
        distributions[field] = [
            {"value": value, "images": count}
            for value, count in statistics.distribution(field)
        ]

    images = []

    for observation in statistics.observations.values():
        checkpoint()

        images.append({
            "path": observation.path,
            "values": observation.values,
            "provenance": observation.provenance,
            "warnings": observation.warnings,
            "error": observation.error,
        })

    return {
        "report": "KIMng Image Statistics",
        "schema_version": 1,
        "images": statistics.total,
        "storage_bytes": statistics.storage,
        "inspection_failures": statistics.failed,
        "images_with_warnings": statistics.with_warnings,
        "excluded": [
            {
                "path": observation.path,
                "format": observation.values.get("format"),
            }
            for observation in excluded
        ],
        "distributions": distributions,
        "storage_by_format": [
            {
                key: value for key, value in row.items()
                if key != "paths"
            }
            for row in storage_distribution(statistics)
        ],
        "geography": geography,
        "chronology": {
            "sessions": chronology["sessions"],
            "unqualified_timestamps": chronology[
                "unqualified_timestamps"
            ],
            "gap_seconds": chronology["gap_seconds"],
            "gap_metres": chronology["gap_metres"],
        },
        "gpx": (
            {
                key: value
                for key, value in gpx.items()
                if key != "identity"
            }
            if gpx else None
        ),
        "observations": images,
    }


def write_statistics_report(target, document, *, approved_target=None):
    """Publish a completed observation report at the selected create-only target.

    A caller that confirms the destination before calling the writer supplies
    the approved physical target key. Direct callers bind it on entry.
    """
    import html
    import json

    from kim_destination import directory_identity, physical_target_key
    from kim_process import (
        private_stage_workspace,
        publish_completed_file,
    )

    target = Path(os.path.abspath(target))
    suffix = target.suffix.casefold()

    if suffix not in (".html", ".json"):
        raise ValueError("Choose an HTML or JSON report.")

    if os.path.lexists(target):
        raise FileExistsError("A file already exists at the selected destination.")

    if approved_target is None:
        approved_target = physical_target_key(target)
    elif target.name != approved_target[2]:
        raise ValueError("Report filename changed after approval.")

    def display(value):
        if value is None:
            return "Not recorded or unavailable"
        if isinstance(value, (list, tuple, dict)):
            return json.dumps(value, ensure_ascii=False, default=str)
        return str(value)

    def cell(value):
        return "<td>" + html.escape(display(value)) + "</td>"

    def heading(value):
        return html.escape(str(value))

    def table(stream, headers, rows):
        stream.write("<table><thead><tr>")
        for header in headers:
            stream.write("<th>" + heading(header) + "</th>")
        stream.write("</tr></thead><tbody>")

        for row in rows:
            checkpoint()
            stream.write("<tr>" + "".join(map(cell, row)) + "</tr>")

        stream.write("</tbody></table>\n")

    directory_fd = os.open(
        target.parent,
        os.O_RDONLY | os.O_DIRECTORY,
    )

    def revalidate():
        if physical_target_key(target) != approved_target:
            raise ValueError("Destination directory changed before report publication.")

    try:
        if (*directory_identity(directory_fd), target.name) != approved_target:
            raise ValueError("Destination directory changed before report publication.")

        pinned = Path(f"/proc/{os.getpid()}/fd/{directory_fd}")

        with private_stage_workspace(pinned) as workspace:
            stage = Path(workspace) / "report"

            with stage.open("x", encoding="utf-8") as stream:
                if suffix == ".json":
                    json.dump(
                        document,
                        stream,
                        ensure_ascii=False,
                        indent=2,
                        default=str,
                        allow_nan=False,
                    )

                else:
                    stream.write("""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>KIMng Image Statistics</title>
<style>
:root{color-scheme:light dark}
body{font-family:system-ui,sans-serif;max-width:1200px;
margin:2rem auto;padding:0 1rem;line-height:1.5}
table{width:100%;border-collapse:collapse;margin:1rem 0}
td,th{padding:.5rem;border:1px solid #888;text-align:left;
overflow-wrap:anywhere}
summary{font-weight:600;cursor:pointer;padding:.6rem}
details{margin:.5rem 0;border:1px solid #888;padding:.5rem}
.bar{background:#3daee9;height:.65rem;min-width:0}
</style></head><body>
<h1>KIMng Image Statistics</h1>
<p>Read-only inspection report. Missing observations are not estimated.
Recorded camera-clock intervals are not necessarily UTC durations.
GPX distances are estimates between recorded track points.</p>
""")

                    table(stream, ("Summary", "Value"), (
                        ("Images", document["images"]),
                        ("Storage bytes", document["storage_bytes"]),
                        ("Inspection failures", document["inspection_failures"]),
                        ("Images with warnings", document["images_with_warnings"]),
                        ("Excluded files", len(document["excluded"])),
                    ))

                    stream.write("<h2>Distributions</h2>\n")

                    for field, rows in document["distributions"].items():
                        checkpoint()
                        stream.write(
                            "<details><summary>"
                            + heading(field.replace("_", " ").capitalize())
                            + "</summary><table><thead><tr>"
                            "<th>Value</th><th>Images</th><th>Share</th>"
                            "</tr></thead><tbody>"
                        )

                        for row in rows:
                            checkpoint()
                            count = row["images"]
                            share = (
                                100 * count / document["images"]
                                if document["images"] else 0
                            )

                            stream.write(
                                "<tr>"
                                + cell(row["value"])
                                + cell(count)
                                + f'<td>{share:.1f}%'
                                  f'<div class="bar" style="width:{share:.4f}%">'
                                  '</div></td></tr>'
                            )

                        stream.write("</tbody></table></details>\n")

                    stream.write("<h2>Storage by format</h2>")
                    table(stream, (
                        "Format", "Images", "Measured sizes",
                        "Total bytes", "Average bytes", "Storage share",
                    ), (
                        (
                            row["format"],
                            row["images"],
                            row["measured"],
                            row["bytes"],
                            row["average"],
                            f"{row['share']:.2f}%"
                            if row["share"] is not None
                            else None,
                        )
                        for row in document["storage_by_format"]
                    ))

                    stream.write("<h2>Geographic coverage</h2>")
                    table(
                        stream,
                        ("Property", "Value"),
                        document["geography"].items(),
                    )

                    stream.write("<h2>Shooting sessions</h2>")
                    table(stream, (
                        "Clock", "Images", "Duration (s)", "Geotagged"
                    ), (
                        (
                            session["clock"],
                            session["images"],
                            session["duration_seconds"],
                            session["geotagged"],
                        )
                        for session in document["chronology"]["sessions"]
                    ))

                    if document["gpx"]:
                        stream.write("<h2>GPX track</h2>")
                        table(
                            stream,
                            ("Property", "Value"),
                            document["gpx"].items(),
                        )

                    stream.write("<h2>Image inventory</h2>")
                    table(stream, (
                        "Image", "Camera", "Capture date",
                        "Format", "Dimensions", "Warnings", "Error",
                    ), (
                        (
                            image["path"],
                            " ".join(
                                image["values"].get(key, "")
                                for key in ("make", "model")
                            ),
                            image["values"].get("capture_date"),
                            image["values"].get("format"),
                            image["values"].get("dimensions"),
                            image["warnings"],
                            image["error"],
                        )
                        for image in document["observations"]
                    ))

                    if document["excluded"]:
                        stream.write("<h2>Excluded files</h2>")
                        table(stream, ("Path", "Format"), (
                            (row["path"], row["format"])
                            for row in document["excluded"]
                        ))

                    stream.write("</body></html>")

            publish_completed_file(
                stage,
                directory_fd,
                target.name,
                revalidate=revalidate,
            )

    finally:
        os.close(directory_fd)

    return target
