"""Qualification of shared collection and geographic journey data."""

from decimal import Decimal
import unittest

from kim_statistics import Observation

from kim_journey import (
    JourneyCollection,
    cluster_projected_points,
    longitude_extent,
)


def observation(path, position=None, seconds=None, **values):
    values = dict(values)

    if position is not None:
        values["position"] = position
        values.setdefault("gps_state", "coordinates")

    else:
        values.setdefault("gps_state", "missing")

    if seconds is not None:
        values["capture_utc"] = Decimal(seconds)

    return Observation(path, (), values, {})


class JourneyTests(unittest.TestCase):

    def test_missing_and_outside_coverage(self):
        journey = JourneyCollection([
            observation("/a", (0, 0)),
            observation("/b", (90, 30)),
            observation("/c"),
            observation("/d", gps_state="conflict"),
        ])

        self.assertEqual(journey.total, 4)
        self.assertEqual(set(journey.points), {"/a"})
        self.assertEqual(set(journey.outside_coverage), {"/b"})
        self.assertEqual(set(journey.unmapped), {"/c", "/d"})
        self.assertEqual(journey.points["/a"].position, (0, 0))
        self.assertEqual(sum(journey.states.values()), 4)

    def test_invalid_coordinate_rejected(self):
        journey = JourneyCollection([
            observation("/a", (91, 0)),
            observation("/b", (0, float("nan"))),
            observation("/c", (0, 181)),
        ])

        self.assertFalse(journey.points)
        self.assertEqual(len(journey.unmapped), 3)

    def test_failed_observation_not_mapped(self):
        failed = Observation(
            "/a", (),
            {"position": (10, 20)},
            {}, (), "Inspection failed",
        )

        journey = JourneyCollection([failed])

        self.assertFalse(journey.points)
        self.assertEqual(set(journey.unmapped), {"/a"})

    def test_duplicate_sources_rejected(self):
        item = observation("/a", (0, 0))

        with self.assertRaises(ValueError):
            JourneyCollection([item, item])

    def test_antimeridian_extent(self):
        start, extent = longitude_extent([179, -179])

        self.assertAlmostEqual(start, 179)
        self.assertAlmostEqual(extent, 2)

        start, extent = longitude_extent([-71, -70])

        self.assertAlmostEqual(start, -71)
        self.assertAlmostEqual(extent, 1)

    def test_single_position_extent(self):
        self.assertEqual(
            longitude_extent([180, -180]),
            (-180, 0),
        )

        self.assertIsNone(longitude_extent([]))

    def test_bounds(self):
        journey = JourneyCollection([
            observation("/a", (10, 179)),
            observation("/b", (20, -179)),
        ])

        bounds = journey.bounds()

        self.assertEqual(bounds["south"], 10)
        self.assertEqual(bounds["north"], 20)
        self.assertEqual(bounds["longitude"], (179, 2))

    def test_camera_and_date_filters(self):
        journey = JourneyCollection([
            observation(
                "/a", (10, 20),
                make="Canon", model="A",
                capture_day="2026-01-01",
            ),
            observation(
                "/b", (10, 21),
                make="Canon", model="A",
                capture_day="2026-02-01",
            ),
            observation(
                "/c", (10, 22),
                make="Canon", model="B",
                capture_day="2026-01-01",
            ),
            observation("/d"),
        ])

        self.assertEqual(
            journey.filtered_paths(
                camera=("Canon", "A"),
                first_day="2026-01-01",
                last_day="2026-01-31",
            ),
            ("/a",),
        )

    def test_antimeridian_filter(self):
        journey = JourneyCollection([
            observation("/a", (10, 179)),
            observation("/b", (10, -179)),
            observation("/c", (10, 0)),
        ])

        self.assertEqual(
            journey.filtered_paths(
                location=(0, 20, 170, -170),
            ),
            ("/a", "/b"),
        )

    def test_chronology(self):
        journey = JourneyCollection([
            observation("/c", (0, 2), 30),
            observation("/a", (0, 0), 10),
            observation("/b", (0, 1), 20),
            observation(
                "/unknown", (0, 3),
                capture_date="2026-01-01 12:00:00",
            ),
        ])

        self.assertEqual(
            journey.chronological_paths(),
            ("/a", "/b", "/c"),
        )

        self.assertEqual(
            journey.chronological_paths(
                ["/c", "/a"],
            ),
            ("/a", "/c"),
        )

        self.assertEqual(
            journey.chronological_paths(utc=False),
            ("/unknown",),
        )

    def test_inferred_connections(self):
        journey = JourneyCollection([
            observation("/a", (0, 0), 10),
            observation("/b", (0, .01), 20),
        ])

        result = journey.connection_statistics()

        self.assertEqual(result["connections"], 1)
        self.assertAlmostEqual(
            result["estimated_distance_metres"],
            1111.95,
            places=1,
        )

    def test_missing_coordinates_break_connections(self):
        journey = JourneyCollection([
            observation("/a", (0, 0), 10),
            observation("/b", None, 20),
            observation("/c", (0, 1), 30),
        ])

        self.assertEqual(
            list(journey.chronological_edges()),
            [],
        )

    def test_filtered_images_break_connections(self):
        journey = JourneyCollection([
            observation("/a", (0, 0), 10),
            observation("/b", (0, 1), 20),
            observation("/c", (0, 2), 30),
        ])

        self.assertEqual(
            list(journey.chronological_edges(["/a", "/c"])),
            [],
        )

    def test_equal_times_not_connected(self):
        journey = JourneyCollection([
            observation("/a", (0, 0), 10),
            observation("/b", (0, 1), 10),
        ])

        self.assertFalse(list(journey.chronological_edges()))

    def test_clusters_retain_membership(self):
        clusters = cluster_projected_points(
            [
                ("/a", 10, 10),
                ("/b", 20, 20),
                ("/c", 100, 100),
                ("/outside", 9000, 9000),
            ],
            width=800,
            height=600,
        )

        self.assertEqual(len(clusters), 2)

        self.assertEqual(clusters[0].paths, ("/a", "/b"))
        self.assertEqual(clusters[0].x, 15)
        self.assertEqual(clusters[0].y, 15)

        self.assertEqual(clusters[1].paths, ("/c",))

    def test_large_collection(self):
        observations = [
            observation(
                f"/images/{number}.jpg",
                (42, -71 + (number % 100) / 10000),
                number,
                make="Canon",
                model="A",
                capture_day="2026-01-01",
            )
            for number in range(10000)
        ]

        journey = JourneyCollection(observations)

        self.assertEqual(journey.total, 10000)
        self.assertEqual(len(journey.points), 10000)
        self.assertEqual(len(journey.utc_order), 10000)

        clusters = cluster_projected_points(
            (
                (point.path, number % 800, number % 600)
                for number, point in enumerate(
                    journey.points.values()
                )
            ),
            width=800,
            height=600,
        )

        self.assertEqual(
            sum(len(cluster.paths) for cluster in clusters),
            10000,
        )

        self.assertLessEqual(len(clusters), 300)

        self.assertEqual(
            len(journey.filtered_paths(camera=("Canon", "A"))),
            10000,
        )




class CaptureActivityTests(unittest.TestCase):

    def test_histogram_conserves_all_captures(self):
        from kim_journey import capture_activity

        result = capture_activity(
            (0, 0, 1, 5, 10), bins=10
        )

        self.assertEqual(sum(result), 5)
        self.assertEqual(result[0], 2)
        self.assertEqual(result[-1], 1)

    def test_identical_and_empty_capture_times(self):
        from kim_journey import capture_activity

        self.assertEqual(capture_activity(()), ())

        result = capture_activity((100,) * 10000)

        self.assertEqual(sum(result), 10000)
        self.assertEqual(result[0], 10000)



class TrackMatchTests(unittest.TestCase):

    def test_capture_track_match_preserves_coordinates(self):
        from decimal import Decimal
        from kim_statistics import Observation
        from kim_journey import match_capture_to_track

        values = {
            "capture_utc": Decimal(30),
            "position": (40, -70),
        }

        image = Observation(
            "/example.jpg", {}, values, {}, (), None
        )

        track = {
            "segments": [
                (
                    "1.1",
                    [
                        (Decimal(0), 42, -71, 10),
                        (Decimal(60), 44, -73, 30),
                    ],
                )
            ]
        }

        match, error = match_capture_to_track(
            image, track, 60
        )

        self.assertIsNone(error)
        self.assertEqual(match["position"], [43, -72])
        self.assertEqual(match["altitude"], 20)
        self.assertEqual(values["position"], (40, -70))

        match, error = match_capture_to_track(
            image, track, 59
        )

        self.assertIsNone(match)
        self.assertIsNotNone(error)

    def test_unqualified_capture_cannot_match(self):
        from kim_statistics import Observation
        from kim_journey import match_capture_to_track

        image = Observation(
            "/example.jpg", {}, {}, {}, (), None
        )

        match, error = match_capture_to_track(
            image, {}, 300
        )

        self.assertIsNone(match)
        self.assertIn("UTC", error)

if __name__ == "__main__":
    unittest.main()
