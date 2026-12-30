from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import os
import stat
import unittest
import xml.etree.ElementTree as ET
import zipfile

from kim_statistics import Observation
from kim_metadata_reader import _source_identity
from kim_journey_publication import (
    GeographicPrivacy,
    geographic_dataset,
    geojson_document,
    gpx_document,
    kml_document,
    plan_geographic_export,
    write_geographic_export,
)


class GeographicPublicationTests(unittest.TestCase):

    def observation(self, name="/private/family.jpg"):
        return Observation(
            name,
            {},
            {
                "position": (42.1234567, -71.9876543),
                "gps_state": "coordinates",
                "capture_day": "2026-01-01",
                "capture_date": "2026-01-01T12:00:00",
                "capture_utc": Decimal(1767268800),
                "city": "Example City",
                "country": "Example Country",
                "altitude": 120,
            },
            {},
            (),
            None,
        )

    def test_default_privacy_discloses_no_geography(self):
        dataset = geographic_dataset(
            [self.observation()],
            GeographicPrivacy(),
        )

        image = dataset.images[0]

        self.assertIsNone(image.position)
        self.assertIsNone(image.capture_day)
        self.assertIsNone(image.capture_time)
        self.assertIsNone(image.place)
        self.assertIsNone(image.altitude)
        self.assertEqual(image.name, "Image 1")
        self.assertIsNone(dataset.track)

    def test_reduced_coordinates_do_not_disclose_exact_values(self):
        dataset = geographic_dataset(
            [self.observation()],
            GeographicPrivacy(
                coordinates="reduced",
                precision=2,
                altitude=True,
            ),
        )

        image = dataset.images[0]

        self.assertEqual(image.position, (42.12, -71.99))
        self.assertIsNone(image.altitude)

        encoded = json.dumps(geojson_document(dataset))

        self.assertNotIn("42.1234567", encoded)
        self.assertNotIn("-71.9876543", encoded)
        self.assertNotIn("family.jpg", encoded)
        self.assertNotIn("/private", encoded)

    def test_explicit_disclosure(self):
        dataset = geographic_dataset(
            [self.observation()],
            GeographicPrivacy(
                coordinates="exact",
                capture_dates=True,
                capture_times=True,
                filenames=True,
                place_names=True,
                altitude=True,
            ),
        )

        image = dataset.images[0]

        self.assertEqual(image.name, "family.jpg")
        self.assertEqual(
            image.position,
            (42.1234567, -71.9876543),
        )
        self.assertEqual(
            image.capture_time,
            "2026-01-01T12:00:00Z",
        )
        self.assertEqual(image.altitude, 120)
        self.assertEqual(
            image.place,
            "Example City, Example Country",
        )

        feature = geojson_document(dataset)["features"][0]

        self.assertEqual(
            feature["geometry"]["coordinates"],
            [-71.9876543, 42.1234567, 120],
        )

        self.assertNotIn(
            "/private",
            json.dumps(feature),
        )

    def test_track_requires_explicit_exact_coordinates(self):
        with self.assertRaises(ValueError):
            GeographicPrivacy(recorded_track=True)

        with self.assertRaises(ValueError):
            GeographicPrivacy(
                coordinates="reduced",
                recorded_track=True,
            )

    def test_xml_escapes_filenames(self):
        dataset = geographic_dataset(
            [self.observation("/private/a&b<test>.jpg")],
            GeographicPrivacy(
                coordinates="exact",
                filenames=True,
            ),
        )

        for document in (
            kml_document(dataset),
            gpx_document(dataset),
        ):
            root = ET.fromstring(document)

            names = [
                node.text
                for node in root.iter()
                if node.tag.endswith("}name")
            ]

            self.assertIn("a&b<test>.jpg", names)

    def test_track_segments_remain_separate(self):
        track = {
            "segments": [
                (
                    "1",
                    [
                        (Decimal(0), 42, -71, 10),
                        (Decimal(10), 43, -72, 20),
                    ],
                ),
                (
                    "2",
                    [
                        (Decimal(20), 44, -73, 30),
                        (Decimal(30), 45, -74, None),
                    ],
                ),
            ]
        }

        dataset = geographic_dataset(
            [self.observation()],
            GeographicPrivacy(
                coordinates="exact",
                recorded_track=True,
            ),
            track,
        )

        self.assertEqual(len(dataset.track.segments), 2)

        features = geojson_document(dataset)["features"]

        lines = [
            feature for feature in features
            if feature["geometry"]["type"] == "LineString"
        ]

        self.assertEqual(len(lines), 2)

        for line in lines:
            self.assertEqual(
                len(line["geometry"]["coordinates"]),
                2,
            )
            self.assertNotIn(
                "timestamps",
                line["properties"],
            )

        root = ET.fromstring(gpx_document(dataset))

        segments = [
            node for node in root.iter()
            if node.tag.endswith("}trkseg")
        ]

        self.assertEqual(len(segments), 2)

    def test_all_four_formats_publish_create_only(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)

            observation = self.observation()

            with patch.object(
                Observation, "is_current", return_value=True
            ):
                for suffix in (
                    ".geojson", ".kml", ".kmz", ".gpx"
                ):
                    target = root / ("journey" + suffix)

                    plan = plan_geographic_export(
                        [observation],
                        GeographicPrivacy(
                            coordinates="exact"
                        ),
                        target,
                    )

                    result = write_geographic_export(plan)

                    self.assertEqual(result, str(target))
                    self.assertTrue(target.is_file())

                    before = target.read_bytes()

                    with self.assertRaises(
                        (ValueError, OSError)
                    ):
                        write_geographic_export(plan)

                    self.assertEqual(
                        target.read_bytes(), before
                    )

                    if suffix == ".geojson":
                        document = json.loads(before)
                        self.assertEqual(
                            document["type"],
                            "FeatureCollection",
                        )

                    elif suffix == ".kmz":
                        with zipfile.ZipFile(target) as archive:
                            self.assertEqual(
                                archive.namelist(),
                                ["doc.kml"],
                            )
                            ET.fromstring(
                                archive.read("doc.kml")
                            )

                    else:
                        ET.fromstring(before)

    def test_source_change_blocks_publication(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "journey.geojson"

            with patch.object(
                Observation, "is_current", return_value=True
            ):
                plan = plan_geographic_export(
                    [self.observation()],
                    GeographicPrivacy(coordinates="exact"),
                    target,
                )

            with patch.object(
                Observation, "is_current", return_value=False
            ):
                with self.assertRaises(ValueError):
                    write_geographic_export(plan)

            self.assertFalse(target.exists())

    def test_source_replacement_during_stage_sync_blocks_publication(self):
        from dataclasses import replace

        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "image.jpg"
            source.write_bytes(b"observed bytes")
            target = root / "journey.geojson"
            observation = replace(
                self.observation(str(source)),
                identities=((str(source), _source_identity(source.stat())),),
            )
            plan = plan_geographic_export(
                [observation], GeographicPrivacy(coordinates="exact"), target,
            )
            replacement = root / "replacement"
            replacement.write_bytes(b"observed bytes")
            sync = os.fsync

            def replace_on_sync(fd):
                if stat.S_ISREG(os.fstat(fd).st_mode) and replacement.exists():
                    replacement.replace(source)
                return sync(fd)

            with patch.object(os, "fsync", replace_on_sync):
                with self.assertRaisesRegex(ValueError, "Source changed"):
                    write_geographic_export(plan)

            self.assertFalse(replacement.exists())
            self.assertFalse(target.exists())
            self.assertFalse(list(root.glob(".kimng-stage.*")))

    def test_canonical_target_is_retained_if_selection_alias_moves_during_sync(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            original = root / "original"
            other = root / "other"
            original.mkdir()
            other.mkdir()
            alias = root / "alias"
            alias.symlink_to(original, target_is_directory=True)
            sync = os.fsync

            def retarget(fd):
                if os.path.samestat(os.fstat(fd), original.stat()):
                    alias.unlink()
                    alias.symlink_to(other, target_is_directory=True)
                return sync(fd)

            with patch.object(Observation, "is_current", return_value=True):
                plan = plan_geographic_export(
                    [self.observation()], GeographicPrivacy(coordinates="exact"),
                    alias / "journey.kml",
                )
                with patch.object(os, "fsync", retarget):
                    result = write_geographic_export(plan)

            self.assertEqual(alias.resolve(), other)
            self.assertEqual(result, str(original / "journey.kml"))
            self.assertTrue(Path(result).is_file())
            self.assertEqual(list(other.iterdir()), [])

    def test_cancellation_during_sync_and_collision_at_geographic_link(self):
        from threading import Event
        from kim_process import ProcessCancelled, ProcessError, inspection_context

        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "journey.kml"
            stop = Event()
            sync = os.fsync
            link = os.link

            def cancel(fd):
                stop.set()
                return sync(fd)

            def collide(stage, name, **kwargs):
                target.write_bytes(b"contender")
                return link(stage, name, **kwargs)

            with patch.object(Observation, "is_current", return_value=True):
                plan = plan_geographic_export(
                    [self.observation()], GeographicPrivacy(coordinates="exact"), target,
                )
                with inspection_context(cancelled=stop.is_set), patch.object(os, "fsync", cancel):
                    with self.assertRaises(ProcessCancelled):
                        write_geographic_export(plan)
                self.assertEqual(list(root.iterdir()), [])
                with patch.object(os, "link", collide):
                    with self.assertRaisesRegex(ProcessError, "collision"):
                        write_geographic_export(plan)

            self.assertEqual(target.read_bytes(), b"contender")
            self.assertEqual(list(root.iterdir()), [target])

    def test_late_collision_preserves_existing_file(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "journey.kml"

            with patch.object(
                Observation, "is_current", return_value=True
            ):
                plan = plan_geographic_export(
                    [self.observation()],
                    GeographicPrivacy(coordinates="exact"),
                    target,
                )

                target.write_bytes(b"unrelated existing file")

                with self.assertRaises(FileExistsError):
                    write_geographic_export(plan)

            self.assertEqual(
                target.read_bytes(),
                b"unrelated existing file",
            )




class JourneyHTMLTests(unittest.TestCase):

    def dataset(self, privacy):
        observations = [
            Observation(
                "/private/first.jpg",
                {},
                {
                    "position": (42.123456, -71.123456),
                    "gps_state": "coordinates",
                    "capture_day": "2026-01-01",
                    "city": "First city",
                },
                {},
                (),
                None,
            ),
            Observation(
                "/private/second.jpg",
                {},
                {
                    "position": (43.123456, -72.123456),
                    "gps_state": "coordinates",
                    "capture_day": "2026-01-02",
                    "city": "Second city",
                },
                {},
                (),
                None,
            ),
        ]

        return geographic_dataset(observations, privacy)

    def test_offline_map_and_timeline(self):
        from kim_journey_html import (
            JourneyPresentation,
            render_journey_sections,
        )

        dataset = self.dataset(
            GeographicPrivacy(
                coordinates="reduced",
                capture_dates=True,
                place_names=True,
            )
        )

        result = render_journey_sections(
            JourneyPresentation(dataset)
        )

        self.assertIn("Journey map", result)
        self.assertIn("Capture timeline", result)
        self.assertIn("Daily itinerary", result)
        self.assertIn("2026-01-01", result)
        self.assertIn("First city", result)

        self.assertNotIn("/private", result)
        self.assertNotIn("first.jpg", result)
        self.assertNotIn("42.123456", result)
        self.assertNotIn("https://", result)
        from kim_journey_html import JOURNEY_MAP_SCRIPT

        # Interactive maps are now an approved offline feature.
        # Only the shared, locally supplied interaction script
        # may appear in geographic presentation.
        self.assertEqual(result.count("<script>"), 1)
        self.assertEqual(result.count("</script>"), 1)
        self.assertIn(JOURNEY_MAP_SCRIPT, result)

        self.assertNotIn("<script src=", result)
        self.assertNotIn("fetch(", result)
        self.assertNotIn("XMLHttpRequest", result)
        self.assertNotIn("WebSocket(", result)
        self.assertNotIn("sendBeacon(", result)
        self.assertNotRegex(
            result,
            r'(?:href|src)="(?:https?:)?//',
        )

        self.assertIn('class="journey-basemap"', result)
        self.assertIn("Made with Natural Earth", result)
        self.assertIn('data-action="zoom-in"', result)
        self.assertIn('data-action="zoom-out"', result)
        self.assertIn('data-action="fit"', result)

    def test_private_dates_and_locations_are_not_rendered(self):
        from kim_journey_html import (
            JourneyPresentation,
            render_journey_sections,
        )

        result = render_journey_sections(
            JourneyPresentation(
                self.dataset(GeographicPrivacy())
            )
        )

        self.assertNotIn("Journey map</h2>", result)
        self.assertNotIn("Capture timeline</h2>", result)
        self.assertNotIn("Daily itinerary</h2>", result)
        self.assertNotIn("First city", result)
        self.assertNotIn("2026-01-01", result)

    def test_chapter_subset_contains_only_its_images(self):
        from kim_journey_html import (
            JourneyPresentation,
            subset_presentation,
            render_journey_sections,
        )

        dataset = self.dataset(
            GeographicPrivacy(
                coordinates="exact",
                capture_dates=True,
                place_names=True,
            )
        )

        presentation = JourneyPresentation(
            dataset,
            image_links=(
                (dataset.images[0].identifier, "a"),
                (dataset.images[1].identifier, "b"),
            ),
        )

        subset = subset_presentation(
            presentation, ("b",)
        )

        self.assertEqual(len(subset.dataset.images), 1)

        result = render_journey_sections(subset)

        self.assertIn("Second city", result)
        self.assertNotIn("First city", result)
        self.assertIn('href="#b"', result)
        self.assertNotIn('href="#a"', result)

    def test_existing_story_renderer_accepts_geographic_content(self):
        from dataclasses import replace

        from kim_journey_html import JourneyPresentation
        from kim_story_publication import (
            StoryDocument,
            render_website,
        )

        document = StoryDocument(
            title="Example journey",
            introduction="Example introduction",
            publication_type="travelogue",
            style="classic",
            hide_filenames=True,
            elements=(),
        )

        baseline = render_website(document)

        dataset = self.dataset(
            GeographicPrivacy(
                coordinates="reduced",
                capture_dates=True,
            )
        )

        enriched = replace(
            document,
            journey_presentation=JourneyPresentation(dataset),
        )

        rendered = render_website(enriched)

        self.assertIn("Journey map", rendered.html)
        self.assertIn("Capture timeline", rendered.html)
        self.assertIn(".journey-map", rendered.css)
        self.assertNotIn("Journey map</h2>", baseline.html)

        self.assertEqual(
            render_website(document),
            baseline,
        )



class JourneyThumbnailTests(unittest.TestCase):

    def presentation(self):
        from kim_journey_html import JourneyPresentation

        observations = [
            Observation(
                f"/private/source-{index}.jpg",
                {},
                {
                    "position": (42.123456, -71.123456),
                    "gps_state": "coordinates",
                },
                {},
                (),
                None,
            )
            for index in range(5)
        ]

        dataset = geographic_dataset(
            observations,
            GeographicPrivacy(coordinates="reduced"),
        )

        return JourneyPresentation(
            dataset,
            image_links=tuple(
                (image.identifier, f"element-{index}")
                for index, image in enumerate(dataset.images)
            ),
            thumbnail_assets=tuple(
                (f"element-{index}", f"thumbs/{index}.jpg")
                for index in range(5)
            ),
        )

    def test_thumbnail_markers_and_location_gallery(self):
        from kim_journey_html import render_journey_map

        result = render_journey_map(self.presentation())

        self.assertEqual(result.count("<image href="), 3)
        self.assertEqual(result.count("<img src="), 5)

        for index in range(5):
            self.assertIn(
                f'src="thumbs/{index}.jpg"', result
            )
            self.assertIn(
                f'href="#element-{index}"', result
            )

        self.assertNotIn("/private", result)
        self.assertNotIn("source-0.jpg", result)
        self.assertNotIn("42.123456", result)

    def test_alternative_marker_styles(self):
        from dataclasses import replace
        from kim_journey_html import render_journey_map

        for style in ("numbered", "simple"):
            result = render_journey_map(
                replace(
                    self.presentation(),
                    marker_style=style,
                )
            )

            self.assertNotIn("<image href=", result)
            self.assertEqual(result.count("<img src="), 5)
            self.assertIn("journey-marker", result)

    def test_thumbnail_asset_paths_fail_closed(self):
        from dataclasses import replace
        from kim_journey_html import render_journey_map

        for unsafe in (
            "/private/image.jpg",
            "../image.jpg",
            "thumbs/../../image.jpg",
            "https://example.com/image.jpg",
        ):
            with self.subTest(unsafe=unsafe):
                presentation = replace(
                    self.presentation(),
                    thumbnail_assets=(
                        ("element-0", unsafe),
                    ),
                )

                with self.assertRaises(ValueError):
                    render_journey_map(presentation)

    def test_chapter_assets_remain_local(self):
        from kim_journey_html import (
            subset_presentation,
            render_journey_map,
        )

        subset = subset_presentation(
            self.presentation(),
            ("element-2",),
        )

        result = render_journey_map(subset)

        self.assertIn('href="#element-2"', result)
        self.assertIn('src="thumbs/2.jpg"', result)
        self.assertNotIn('src="thumbs/0.jpg"', result)

    def test_cross_page_thumbnail_navigation(self):
        from dataclasses import replace
        from kim_journey_html import render_journey_map

        presentation = replace(
            self.presentation(),
            image_pages=(
                ("element-0", "collection-first.html"),
            ),
        )

        result = render_journey_map(presentation)

        self.assertIn(
            'href="collection-first.html#element-0"',
            result,
        )

if __name__ == "__main__":
    unittest.main()
