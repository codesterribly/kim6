"""Privacy-qualified geographic data and create-only geographic exports.

Consumes existing collection observations. Does not inspect image
metadata again, copy original images, fetch maps or modify sources.
"""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import html
import json
import math
import os
import xml.etree.ElementTree as ET
import zipfile

from kim_journey import qualified_point
from kim_location import utc_text
from kim_process import (
    checkpoint,
    identity,
    private_stage_workspace,
    publish_completed_file,
)


FORMATS = {
    ".kml": "KML",
    ".kmz": "KMZ",
    ".gpx": "GPX waypoints",
    ".geojson": "GeoJSON",
}

KML_NAMESPACE = "http://www.opengis.net/kml/2.2"
GPX_NAMESPACE = "http://www.topografix.com/GPX/1/1"


@dataclass(frozen=True)
class GeographicPrivacy:
    """Explicit publication policy. Sensitive information defaults off."""

    coordinates: str = "omit"
    precision: int = 2
    capture_dates: bool = False
    capture_times: bool = False
    place_names: bool = False
    filenames: bool = False
    altitude: bool = False
    recorded_track: bool = False

    def __post_init__(self):
        if self.coordinates not in ("omit", "reduced", "exact"):
            raise ValueError("Invalid coordinate disclosure policy")

        if type(self.precision) is not int or not 0 <= self.precision <= 4:
            raise ValueError("Choose coordinate precision from 0 to 4 decimal places")

        if self.capture_times and not self.capture_dates:
            raise ValueError("Capture times require capture dates")

        if self.recorded_track and self.coordinates == "omit":
            raise ValueError("Recorded tracks require coordinate disclosure")

        if self.recorded_track and self.coordinates == "reduced":
            raise ValueError(
                "Recorded GPX tracks require explicit exact-coordinate disclosure"
            )


@dataclass(frozen=True)
class PublishedImage:
    identifier: str
    name: str
    position: tuple | None
    capture_day: str | None = None
    capture_time: str | None = None
    place: str | None = None
    altitude: float | None = None


@dataclass(frozen=True)
class PublishedTrack:
    segments: tuple


@dataclass(frozen=True)
class GeographicDataset:
    """Public values only. No local paths, identities or raw metadata."""

    images: tuple
    track: PublishedTrack | None
    privacy: GeographicPrivacy
    excluded: int

    @property
    def mapped(self):
        return sum(image.position is not None for image in self.images)

    @property
    def days(self):
        return tuple(sorted({
            image.capture_day
            for image in self.images
            if image.capture_day
        }))


@dataclass(frozen=True)
class GeographicExportPlan:
    """Private immutable approval snapshot, separate from public data."""

    dataset: GeographicDataset
    observations: tuple
    target: str
    parent_identity: tuple
    track_source: tuple | None = None


def _finite_number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None

    return value if math.isfinite(value) else None


def _qualified_position(position, privacy):
    if position is None or privacy.coordinates == "omit":
        return None

    latitude, longitude = map(float, position)

    if not (
        math.isfinite(latitude)
        and math.isfinite(longitude)
        and -90 <= latitude <= 90
        and -180 <= longitude <= 180
    ):
        return None

    if privacy.coordinates == "reduced":
        latitude = round(latitude, privacy.precision)
        longitude = round(longitude, privacy.precision)

    return latitude, longitude


def _place_name(values):
    parts = []

    for field in ("city", "state", "country"):
        value = values.get(field)

        if value is None:
            continue

        text = str(value).strip()

        if text and text not in parts:
            parts.append(text)

    return ", ".join(parts) or None


def geographic_dataset(observations, privacy, track=None):
    """Derive publication data from already qualified observations."""

    images = []
    excluded = 0

    for observation in observations:
        checkpoint()

        if observation.error:
            excluded += 1
            continue

        index = len(images) + 1
        values = observation.values

        point = qualified_point(observation)

        position = _qualified_position(
            point.position if point else None,
            privacy,
        )

        name = (
            Path(observation.path).name
            if privacy.filenames
            else f"Image {index}"
        )

        capture_day = (
            values.get("capture_day")
            if privacy.capture_dates else None
        )

        capture_time = None

        if privacy.capture_times:
            # Only globally qualified UTC timestamps are exported
            # as geographic timestamps.
            seconds = values.get("capture_utc")

            if seconds is not None:
                capture_time = utc_text(seconds).replace(" ", "T")

        altitude = (
            _finite_number(values.get("altitude"))
            if (
                position is not None
                and privacy.altitude
                and privacy.coordinates == "exact"
            )
            else None
        )

        images.append(PublishedImage(
            identifier=f"image-{index:06d}",
            name=name,
            position=position,
            capture_day=str(capture_day) if capture_day else None,
            capture_time=capture_time,
            place=_place_name(values) if privacy.place_names else None,
            altitude=altitude,
        ))

    published_track = None

    if privacy.recorded_track:
        if track is None:
            raise ValueError("No qualified GPX track is available")

        segments = []

        for _, fixes in track["segments"]:
            points = []

            for seconds, latitude, longitude, altitude in fixes:
                checkpoint()

                position = _qualified_position(
                    (latitude, longitude), privacy
                )

                if position is None:
                    if points:
                        segments.append(tuple(points))
                        points = []
                    continue

                points.append((
                    position,
                    (
                        _finite_number(altitude)
                        if privacy.altitude else None
                    ),
                    (
                        utc_text(seconds).replace(" ", "T")
                        if privacy.capture_times else None
                    ),
                ))

            if points:
                segments.append(tuple(points))

        published_track = PublishedTrack(tuple(segments))

    return GeographicDataset(
        tuple(images),
        published_track,
        privacy,
        excluded,
    )


def _public_properties(image):
    properties = {
        "id": image.identifier,
        "name": image.name,
    }

    for name in (
        "capture_day",
        "capture_time",
        "place",
        "altitude",
    ):
        value = getattr(image, name)

        if value is not None:
            properties[name] = value

    return properties


def _coordinates(position, altitude=None):
    latitude, longitude = position
    result = [longitude, latitude]

    if altitude is not None:
        result.append(altitude)

    return result


def geojson_document(dataset):
    features = []

    for image in dataset.images:
        checkpoint()

        if image.position is None:
            continue

        features.append({
            "type": "Feature",
            "id": image.identifier,
            "geometry": {
                "type": "Point",
                "coordinates": _coordinates(
                    image.position, image.altitude
                ),
            },
            "properties": _public_properties(image),
        })

    if dataset.track:
        for index, segment in enumerate(dataset.track.segments, 1):
            checkpoint()

            if len(segment) < 2:
                continue

            # Avoid mixed coordinate dimensionality within a track.
            include_altitude = all(
                altitude is not None
                for _, altitude, _ in segment
            )

            features.append({
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        _coordinates(
                            position,
                            altitude if include_altitude else None,
                        )
                        for position, altitude, _ in segment
                    ],
                },
                "properties": {
                    "kind": "recorded_track",
                    "segment": index,
                    **(
                        {"timestamps": [
                            stamp for _, _, stamp in segment
                        ]}
                        if dataset.privacy.capture_times else {}
                    ),
                },
            })

    return {
        "type": "FeatureCollection",
        "features": features,
    }


def _element(parent, tag, value=None, **attributes):
    node = ET.SubElement(parent, tag, attributes)

    if value is not None:
        node.text = str(value)

    return node


def _coordinate_text(position, altitude=None):
    return ",".join(
        str(value)
        for value in _coordinates(position, altitude)
    )


def kml_document(dataset):
    root = ET.Element("kml", xmlns=KML_NAMESPACE)
    document = _element(root, "Document")
    _element(document, "name", "KIMng image journey")

    for image in dataset.images:
        checkpoint()

        if image.position is None:
            continue

        placemark = _element(document, "Placemark")
        _element(placemark, "name", image.name)

        if image.capture_time:
            timestamp = _element(placemark, "TimeStamp")
            _element(timestamp, "when", image.capture_time)

        details = _public_properties(image)
        details.pop("name", None)

        extended = _element(placemark, "ExtendedData")

        for key, value in details.items():
            item = _element(extended, "Data", name=key)
            _element(item, "value", value)

        point = _element(placemark, "Point")

        if image.altitude is not None:
            _element(point, "altitudeMode", "absolute")

        _element(
            point, "coordinates",
            _coordinate_text(
                image.position, image.altitude
            ),
        )

    if dataset.track:
        for index, segment in enumerate(dataset.track.segments, 1):
            checkpoint()

            if len(segment) < 2:
                continue

            placemark = _element(document, "Placemark")
            _element(placemark, "name", f"Recorded track {index}")

            line = _element(placemark, "LineString")

            include_altitude = all(
                altitude is not None
                for _, altitude, _ in segment
            )

            if include_altitude:
                _element(line, "altitudeMode", "absolute")
            else:
                _element(line, "tessellate", "1")

            _element(
                line, "coordinates",
                " ".join(
                    _coordinate_text(
                        position,
                        altitude if include_altitude else None,
                    )
                    for position, altitude, _ in segment
                ),
            )

    return ET.tostring(
        root, encoding="utf-8", xml_declaration=True
    )


def gpx_document(dataset):
    root = ET.Element(
        "gpx",
        xmlns=GPX_NAMESPACE,
        version="1.1",
        creator="KIMng",
    )

    for image in dataset.images:
        checkpoint()

        if image.position is None:
            continue

        latitude, longitude = image.position

        waypoint = _element(
            root,
            "wpt",
            lat=str(latitude),
            lon=str(longitude),
        )

        if image.altitude is not None:
            _element(waypoint, "ele", image.altitude)

        if image.capture_time:
            _element(waypoint, "time", image.capture_time)

        _element(waypoint, "name", image.name)

        description = "\n".join(
            value
            for value in (
                image.capture_day,
                image.place,
            )
            if value
        )

        if description:
            _element(waypoint, "desc", description)

    if dataset.track:
        track = _element(root, "trk")
        _element(track, "name", "Recorded GPX track")

        for segment in dataset.track.segments:
            track_segment = _element(track, "trkseg")

            for position, altitude, stamp in segment:
                checkpoint()

                latitude, longitude = position

                point = _element(
                    track_segment,
                    "trkpt",
                    lat=str(latitude),
                    lon=str(longitude),
                )

                if altitude is not None:
                    _element(point, "ele", altitude)

                if stamp:
                    _element(point, "time", stamp)

    return ET.tostring(
        root, encoding="utf-8", xml_declaration=True
    )


def plan_geographic_export(observations, privacy, target, track=None):
    """Prepare the exact dataset and destination for Review Changes."""

    observations = tuple(observations)
    target = Path(os.path.abspath(target))

    if target.suffix.casefold() not in FORMATS:
        raise ValueError("Choose KML, KMZ, GPX or GeoJSON")

    if privacy.coordinates == "omit":
        raise ValueError("Geographic exports require coordinate disclosure")

    if os.path.lexists(target):
        raise FileExistsError(
            "The selected output filename already exists"
        )

    parent = target.parent.resolve(strict=True)
    info = parent.stat()

    target = parent / target.name

    if os.path.lexists(target):
        raise FileExistsError(
            "The selected output filename already exists"
        )

    dataset = geographic_dataset(
        observations, privacy, track
    )

    if not dataset.mapped and not (
        dataset.track and dataset.track.segments
    ):
        raise ValueError("No qualified geographic records to export")

    included = tuple(
        observation
        for observation in observations
        if not observation.error
    )

    for observation in included:
        checkpoint()

        if not observation.is_current():
            raise ValueError(
                "Source changed; refresh the journey before exporting: "
                + Path(observation.path).name
            )

    track_source = None

    if privacy.recorded_track:
        track_source = (
            str(track["path"]),
            track["identity"],
        )

        if identity(track_source[0]) != track_source[1]:
            raise ValueError("GPX track changed before review")

    return GeographicExportPlan(
        dataset,
        included,
        str(target),
        (info.st_dev, info.st_ino),
        track_source,
    )


def validate_export_plan(plan):
    """Revalidate the reviewed source and destination identities."""

    for observation in plan.observations:
        checkpoint()

        if not observation.is_current():
            raise ValueError(
                "Source changed after review: "
                + Path(observation.path).name
            )

    if plan.track_source is not None:
        path, approved = plan.track_source

        if identity(path) != approved:
            raise ValueError("GPX track changed after review")

    target = Path(plan.target)
    info = target.parent.stat()

    if (
        info.st_dev,
        info.st_ino,
    ) != plan.parent_identity:
        raise ValueError("Destination directory changed after review")

    if os.path.lexists(target):
        raise FileExistsError(
            "Output collision: the reviewed filename already exists"
        )


def write_geographic_export(plan):
    """Publish exactly the approved plan, without replacing any file."""

    validate_export_plan(plan)

    target = Path(plan.target)
    suffix = target.suffix.casefold()

    with private_stage_workspace(target.parent) as workspace:
        stage = workspace / "geography"

        if suffix == ".geojson":
            stage.write_text(
                json.dumps(
                    geojson_document(plan.dataset),
                    ensure_ascii=False,
                    allow_nan=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

        elif suffix == ".kml":
            stage.write_bytes(kml_document(plan.dataset))

        elif suffix == ".gpx":
            stage.write_bytes(gpx_document(plan.dataset))

        elif suffix == ".kmz":
            with zipfile.ZipFile(
                stage, "w", zipfile.ZIP_DEFLATED
            ) as archive:
                archive.writestr(
                    "doc.kml", kml_document(plan.dataset)
                )

        else:
            raise ValueError("Unsupported geographic export format")

        # Revalidate after serialization, immediately before the
        # shared create-only publication boundary.
        validate_export_plan(plan)

        directory_fd = os.open(
            target.parent,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
        )

        try:
            opened = os.fstat(directory_fd)

            if (
                opened.st_dev,
                opened.st_ino,
            ) != plan.parent_identity:
                raise ValueError(
                    "Destination directory changed after review"
                )

            publish_completed_file(
                stage, directory_fd, target.name
            )

        finally:
            os.close(directory_fd)

    return str(target)
