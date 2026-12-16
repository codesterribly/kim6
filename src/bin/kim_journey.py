"""Read-only journey navigation using qualified image observations."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import math

from kim_process import checkpoint
from kim_statistics import distance_metres


MAX_MAP_LATITUDE = 85.0511287798066


@dataclass(frozen=True)
class JourneyPoint:
    path: str
    latitude: float
    longitude: float

    @property
    def position(self):
        return self.latitude, self.longitude


@dataclass(frozen=True)
class JourneyCluster:
    paths: tuple
    x: float
    y: float


def normalized_longitude(value):
    return (value + 180) % 360 - 180


def longitude_extent(longitudes):
    """Find the smallest circular longitude extent.

    A collection crossing the antimeridian must not be fitted
    to almost the entire world.
    """
    values = sorted({
        (float(value) + 180) % 360
        for value in longitudes
    })

    if not values:
        return None

    if len(values) == 1:
        longitude = normalized_longitude(values[0] - 180)
        return longitude, 0.0

    gaps = [
        values[index + 1] - values[index]
        for index in range(len(values) - 1)
    ]

    gaps.append(values[0] + 360 - values[-1])

    index = max(
        range(len(gaps)),
        key=gaps.__getitem__,
    )

    start = values[(index + 1) % len(values)]
    extent = 360 - gaps[index]

    return normalized_longitude(start - 180), extent


def qualified_point(observation):
    """Consume the existing protected GPS qualification result."""
    if observation.error:
        return None

    position = observation.values.get("position")

    if position is None or len(position) != 2:
        return None

    try:
        latitude, longitude = map(float, position)
    except (TypeError, ValueError, OverflowError):
        return None

    if not (
        math.isfinite(latitude)
        and math.isfinite(longitude)
        and -90 <= latitude <= 90
        and -180 <= longitude <= 180
    ):
        return None

    return JourneyPoint(
        observation.path,
        latitude,
        normalized_longitude(longitude),
    )


class JourneyCollection:
    """Authoritative image membership and geographic navigation data."""

    def __init__(self, observations, excluded=()):
        self.observations = {}
        self.points = {}
        self.unmapped = {}
        self.outside_coverage = {}
        self.states = Counter()
        self.cameras = Counter()
        self.capture_days = Counter()
        self.excluded = tuple(excluded)

        for observation in observations:
            checkpoint()

            path = observation.path

            if path in self.observations:
                raise ValueError("Duplicate journey image")

            self.observations[path] = observation
            values = observation.values

            state = values.get("gps_state", "unavailable")
            self.states[state] += 1

            camera = (
                values.get("make"),
                values.get("model"),
            )

            self.cameras[camera] += 1
            self.capture_days[values.get("capture_day")] += 1

            point = qualified_point(observation)

            if point is None:
                self.unmapped[path] = state

            elif abs(point.latitude) > MAX_MAP_LATITUDE:
                self.outside_coverage[path] = point

            else:
                self.points[path] = point

        self.utc_order = tuple(sorted(
            (
                path for path, observation
                in self.observations.items()
                if not observation.error
                and "capture_utc" in observation.values
            ),
            key=lambda path: (
                self.observations[path].values["capture_utc"],
                path,
            ),
        ))

        self.recorded_order = tuple(sorted(
            (
                path for path, observation
                in self.observations.items()
                if not observation.error
                and "capture_date" in observation.values
            ),
            key=lambda path: (
                self.observations[path].values["capture_date"],
                path,
            ),
        ))

    @property
    def total(self):
        return len(self.observations)

    def filtered_paths(
        self, *, camera=None, first_day=None,
        last_day=None, location=None,
    ):
        """Filter image identities without inspecting files again.

        location is south, north, west, east in geographic degrees.
        A west bound greater than east crosses the antimeridian.
        """
        if first_day and last_day and first_day > last_day:
            raise ValueError("Invalid capture date range")

        result = []

        for path, observation in self.observations.items():
            checkpoint()
            values = observation.values

            if camera is not None:
                actual = (
                    values.get("make"),
                    values.get("model"),
                )

                if actual != camera:
                    continue

            day = values.get("capture_day")

            if first_day and (day is None or day < first_day):
                continue

            if last_day and (day is None or day > last_day):
                continue

            if location is not None:
                point = self.points.get(path)

                if point is None:
                    continue

                south, north, west, east = location

                if not south <= point.latitude <= north:
                    continue

                if west <= east:
                    inside = west <= point.longitude <= east
                else:
                    inside = (
                        point.longitude >= west
                        or point.longitude <= east
                    )

                if not inside:
                    continue

            result.append(path)

        return tuple(result)

    def bounds(self, paths=None):
        selected = (
            self.points.values()
            if paths is None
            else (
                self.points[path]
                for path in paths
                if path in self.points
            )
        )

        points = list(selected)

        if not points:
            return None

        return {
            "south": min(point.latitude for point in points),
            "north": max(point.latitude for point in points),
            "longitude": longitude_extent(
                point.longitude for point in points
            ),
        }

    def chronological_paths(self, paths=None, *, utc=True):
        """Return a timeline without inventing missing capture dates.

        Recorded-clock ordering is available for browsing, but
        does not imply a globally qualified chronology.
        """
        order = self.utc_order if utc else self.recorded_order

        if paths is None:
            return order

        allowed = set(paths)

        return tuple(
            path for path in order
            if path in allowed
        )

    def chronological_edges(self, paths=None):
        """Inferred connections between UTC-qualified mapped images.

        Missing coordinates, excluded images and equal timestamps
        break the sequence. Recorded-clock-only dates never establish
        a globally comparable route.
        """
        allowed = (
            None if paths is None else set(paths)
        )

        previous = None

        for path in self.utc_order:
            checkpoint()

            observation = self.observations[path]
            seconds = observation.values["capture_utc"]
            point = self.points.get(path)

            if (
                point is None
                or allowed is not None and path not in allowed
            ):
                previous = None
                continue

            if previous is not None:
                previous_point, previous_seconds = previous

                if seconds > previous_seconds:
                    yield previous_point, point

            previous = point, seconds

    def connection_statistics(self, paths=None):
        """Estimated straight-line connections, not measured travel."""
        length = 0.0
        count = 0

        for first, second in self.chronological_edges(paths):
            checkpoint()
            length += distance_metres(
                first.position,
                second.position,
            )
            count += 1

        return {
            "connections": count,
            "estimated_distance_metres": length,
        }




def timeline_coordinates(journey, paths, *, utc=True):
    """Return comparable timeline positions for an existing ordered subset.

    UTC mode uses qualified instants. Camera mode displays recorded
    calendar time without implying verified cross-camera chronology.
    """
    from datetime import datetime

    result = []

    for path in paths:
        checkpoint()
        values = journey.observations[path].values

        if utc:
            seconds = float(values["capture_utc"])

        else:
            clock = datetime.fromisoformat(
                values["capture_date"].replace("Z", "+00:00")
            )

            # Preserve the recorded wall-clock fields.
            clock = clock.replace(tzinfo=None)
            seconds = (
                clock - datetime(1970, 1, 1)
            ).total_seconds()

        if not math.isfinite(seconds):
            raise ValueError("Invalid capture timeline coordinate")

        result.append(seconds)

    return tuple(result)


def capture_activity(coordinates, bins=60):
    """Aggregate capture activity into equal-duration histogram bins."""
    if not 1 <= bins <= 512:
        raise ValueError("Invalid capture histogram bin count")

    if not coordinates:
        return ()

    first = min(coordinates)
    last = max(coordinates)

    counts = [0] * bins
    span = last - first

    for seconds in coordinates:
        index = (
            min(bins - 1, int((seconds - first) / span * bins))
            if span else 0
        )

        counts[index] += 1

    return tuple(counts)



def cluster_projected_points(
    projected, *, width, height, cell_size=44,
):
    """Group visible map points into bounded screen-space cells.

    The map renderer supplies projected coordinates using the
    existing map engine. No alternative projection is introduced.

    Runtime is linear in the supplied visible point candidates.
    """
    if (
        width <= 0 or height <= 0
        or not math.isfinite(cell_size)
        or cell_size <= 0
    ):
        raise ValueError("Invalid clustering viewport")

    cells = {}

    for path, x, y in projected:
        checkpoint()

        if not math.isfinite(x) or not math.isfinite(y):
            continue

        if not (
            -cell_size <= x <= width + cell_size
            and -cell_size <= y <= height + cell_size
        ):
            continue

        key = (
            math.floor(x / cell_size),
            math.floor(y / cell_size),
        )

        if key not in cells:
            cells[key] = [[], 0.0, 0.0]

        cell = cells[key]

        cell[0].append(path)
        cell[1] += x
        cell[2] += y

    return tuple(
        JourneyCluster(
            tuple(paths),
            sum_x / len(paths),
            sum_y / len(paths),
        )
        for paths, sum_x, sum_y in cells.values()
    )



def inspect_journey_track(path):
    """Inspect a track once and prepare immutable display geometry."""
    from kim_location import parse_gpx
    from kim_statistics import summarize_gpx

    track = parse_gpx(path)
    statistics = summarize_gpx(track)

    segments = []
    elevation = []
    cumulative = 0.0

    for name, fixes in track["segments"]:
        checkpoint()

        points = []
        heights = []
        previous = None

        for fix in fixes:
            checkpoint()

            seconds, latitude, longitude, altitude = fix

            if previous is not None:
                cumulative += distance_metres(
                    previous[1:3], fix[1:3]
                )

            points.append((
                float(latitude),
                normalized_longitude(float(longitude)),
            ))

            heights.append((
                cumulative,
                float(altitude) if altitude is not None else None,
                seconds,
            ))

            previous = fix

        segments.append((name, tuple(points)))
        elevation.append((name, tuple(heights)))

    return {
        "track": track,
        "statistics": statistics,
        "segments": tuple(segments),
        "elevation": tuple(elevation),
    }


def qualified_camera_direction(observation):
    """Accept only a recorded bearing with an explicit reference."""
    if observation.error:
        return None

    values = observation.values

    try:
        bearing = float(values["direction"])
    except (KeyError, TypeError, ValueError):
        return None

    reference = str(
        values.get("direction_reference") or ""
    ).strip().casefold()

    reference = {
        "t": "true",
        "true": "true",
        "true north": "true",
        "m": "magnetic",
        "magnetic": "magnetic",
        "magnetic north": "magnetic",
    }.get(reference)

    if (
        reference is None
        or not math.isfinite(bearing)
        or not 0 <= bearing < 360
    ):
        return None

    return bearing, reference


def elevation_display_bins(segments, width):
    """Bound elevation rendering while retaining extrema and gaps."""
    width = max(1, int(width))

    maximum = max(
        (
            points[-1][0]
            for _, points in segments if points
        ),
        default=0,
    )

    bins = {}

    for _, points in segments:
        checkpoint()

        previous = None

        for distance, altitude, seconds in points:
            if altitude is None:
                previous = None
                continue

            column = (
                min(width - 1, int(distance / maximum * width))
                if maximum else 0
            )

            current = bins.get(column)

            if current is None:
                bins[column] = [
                    altitude, altitude, altitude,
                    seconds, previous is not None,
                ]
            else:
                current[0] = min(current[0], altitude)
                current[1] = max(current[1], altitude)
                current[2] = altitude
                current[3] = seconds

                if previous is None:
                    current[4] = False

            previous = column

    return maximum, tuple(
        (column, *values)
        for column, values in sorted(bins.items())
    )



def match_capture_to_track(observation, track, maximum_gap):
    """Return a read-only timestamp match, never a GPS assignment.

    The existing GPX matcher owns timestamp interpolation,
    overlapping-segment rejection, duplicate timestamp
    qualification and maximum-gap enforcement.
    """
    from kim_location import match_gpx

    if observation is None or observation.error:
        return None, "Image inspection unavailable"

    seconds = observation.values.get("capture_utc")

    if seconds is None:
        return None, "Capture timestamp has no qualified UTC offset"

    try:
        matched = match_gpx(
            track, seconds, maximum_gap
        )
    except ValueError as exc:
        return None, str(exc)

    position = matched["position"]

    if abs(position[0]) > 85.0511287798066:
        return None, "Matched position is outside map coverage"

    return matched, None
