"""Qualification of read-only image statistical observations."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from kim_metadata_reader import MetadataEntry, MetadataRecord, _source_identity
from kim_statistics import (
    CollectionStatistics,
    Observation,
    capture_value,
    inspect_images,
    numeric_value,
    observe,
    summarize,
)


PATH = "/example/image.jpg"
STAMP = (1, 2, 33188, 1, 1000, 1000, 2048, 3, 4, 5)


def entry(name, value, groups=("EXIF", "ExifIFD"), source=PATH):
    return MetadataEntry(
        name, groups, None, value, source,
        ":".join((*groups, name)),
    )


def record(*entries):
    return MetadataRecord(
        PATH,
        list(entries),
        identities={PATH: STAMP},
    )


class StatisticsTests(unittest.TestCase):

    def test_numeric_qualification(self):
        self.assertEqual(numeric_value("1/250"), 0.004)
        self.assertEqual(numeric_value("-1/3", signed=True), -1 / 3)
        self.assertEqual(numeric_value(0, signed=True), 0)
        for value in (True, "", "NaN", float("inf"), "1/0", -1, 0, []):
            self.assertIsNone(numeric_value(value))

    def test_capture_date(self):
        self.assertEqual(
            capture_value("2026:12:15 18:40:00"),
            "2026-12-15 18:40:00",
        )
        self.assertEqual(
            capture_value("2026-12-15T18:40:00+05:00"),
            "2026-12-15 18:40:00+05:00",
        )
        for value in ("0000:00:00 00:00:00", "2026-02-30 10:00:00", "", None):
            self.assertIsNone(capture_value(value))

    def test_camera_and_exposure(self):
        observed = observe(record(
            entry("Make", "Canon"),
            entry("Model", "EOS 6D"),
            entry("LensModel", "EF 24-105mm"),
            entry("FocalLength", 50),
            entry("FNumber", 4),
            entry("ExposureTime", "1/250"),
            entry("ISO", 100),
            entry("ExposureCompensation", -1),
            entry("DateTimeOriginal", "2026:12:15 18:40:00"),
        ))
        self.assertEqual(observed.values["equipment"], (
            "Canon", "EOS 6D", "EF 24-105mm",
        ))
        self.assertEqual(observed.values["shutter_speed"], 0.004)
        self.assertEqual(observed.values["capture_day"], "2026-12-15")
        self.assertEqual(observed.values["bytes"], 2048)
        self.assertNotIn("equivalent_focal_length", observed.values)

    def test_recorded_equivalent_only(self):
        observed = observe(record(
            entry("FocalLength", 24),
            entry("FocalLengthIn35mmFormat", 36),
        ))
        self.assertEqual(observed.values["equivalent_focal_length"], 36)

    def test_source_preferences(self):
        observed = observe(record(
            entry("Model", "EXIF camera"),
            entry("Model", "XMP camera", ("XMP", "XMP-tiff")),
        ))
        self.assertEqual(observed.values["model"], "XMP camera")

        observed = observe(record(
            entry("Model", "EXIF camera"),
            entry("Model", "XMP camera", ("XMP", "XMP-tiff")),
        ), ("EXIF", "Embedded XMP", "XMP sidecar", "IPTC-IIM"))
        self.assertEqual(observed.values["model"], "EXIF camera")

    def test_conflicting_values(self):
        observed = observe(record(
            entry("ISO", 100),
            entry("ISO", 200),
        ))
        self.assertNotIn("iso", observed.values)

    def test_primary_geometry(self):
        observed = observe(record(
            entry("FileType", "JPEG", ("File",)),
            entry("ImageWidth", 6000, ("File",)),
            entry("ImageHeight", 4000, ("File",)),
            entry("ImageWidth", 160, ("EXIF", "IFD1")),
            entry("ImageHeight", 120, ("EXIF", "IFD1")),
            entry("BitsPerSample", 8, ("File",)),
        ))
        self.assertEqual(observed.values["dimensions"], (6000, 4000))
        self.assertEqual(observed.values["sample_depth"], 8)

    def test_conflicting_geometry(self):
        observed = observe(record(
            entry("ImageWidth", 6000, ("File",)),
            entry("ImageWidth", 4000, ("PNG",)),
        ))
        self.assertNotIn("width", observed.values)

    def test_sidecar_technical_values_excluded(self):
        observed = observe(record(
            entry("ImageWidth", 6000, ("File",), "/example/image.xmp"),
        ))
        self.assertNotIn("width", observed.values)

    def test_missing_identity(self):
        observed = observe(MetadataRecord(PATH))
        self.assertIsNotNone(observed.error)

    def test_collection_accounting(self):
        first = observe(record(entry("ISO", 100)))
        second = Observation("/other.jpg", (), {}, {}, (), "Unreadable")
        statistics = summarize((first, second))
        self.assertEqual(statistics.total, 2)
        self.assertEqual(statistics.failed, 1)
        self.assertEqual(statistics.storage, 2048)
        self.assertEqual(statistics.missing("iso"), 1)
        self.assertEqual(statistics.subset("iso", 100), (PATH,))

    def test_duplicate_source(self):
        statistics = CollectionStatistics()
        observed = observe(record())
        statistics.add(observed)
        with self.assertRaises(ValueError):
            statistics.add(observed)

    def test_large_collection(self):
        statistics = CollectionStatistics()
        for number in range(10000):
            statistics.add(Observation(
                f"/images/{number}.jpg",
                (),
                {"iso": 100 * (1 + number % 4), "bytes": 1024},
                {},
            ))

        self.assertEqual(statistics.total, 10000)
        self.assertEqual(statistics.storage, 10240000)
        self.assertEqual(len(statistics.subset("iso", 100)), 2500)
        self.assertEqual(statistics.missing("lens"), 10000)
        self.assertEqual(sum(statistics.counts["iso"].values()), 10000)

    @unittest.skipUnless(shutil.which("exiftool"), "ExifTool unavailable")
    def test_protected_real_image(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.jpg"
            Image.new("RGB", (64, 48)).save(path)

            subprocess.run(
                [
                    "exiftool", "-overwrite_original",
                    "-Make=Canon", "-Model=EOS 6D",
                    "-ISO=100", "-FNumber=4",
                    "-ExposureTime=1/250",
                    "-FocalLength=50",
                    "-DateTimeOriginal=2026:12:15 18:40:00",
                    str(path),
                ],
                check=True,
                capture_output=True,
            )

            before = _source_identity(path.stat())
            observed, = inspect_images([path])

            self.assertIsNone(observed.error)
            self.assertTrue(observed.is_current())
            self.assertEqual(observed.values["model"], "EOS 6D")
            self.assertEqual(observed.values["iso"], 100)
            self.assertEqual(observed.values["dimensions"], (64, 48))
            self.assertEqual(observed.values["shutter_speed"], 0.004)
            self.assertEqual(before, _source_identity(path.stat()))

            os.utime(path, None)
            self.assertFalse(observed.is_current())


class GeographicStatisticsTests(unittest.TestCase):

    @staticmethod
    def gps(name, value, source=PATH, group="GPS"):
        return entry(name, value, ("EXIF", group, "Location"), source)

    def test_zero_coordinates(self):
        observed = observe(record(
            self.gps("GPSLatitude", 0),
            self.gps("GPSLatitudeRef", "N"),
            self.gps("GPSLongitude", 0),
            self.gps("GPSLongitudeRef", "E"),
        ))
        self.assertEqual(observed.values["position"], (0, 0))

    def test_southern_western_coordinates(self):
        observed = observe(record(
            self.gps("GPSLatitude", 40),
            self.gps("GPSLatitudeRef", "S"),
            self.gps("GPSLongitude", 70),
            self.gps("GPSLongitudeRef", "W"),
        ))
        self.assertEqual(observed.values["position"], (-40, -70))

    def test_partial_coordinates(self):
        observed = observe(record(
            self.gps("GPSLatitude", 40),
            self.gps("GPSLatitudeRef", "N"),
        ))
        self.assertNotIn("position", observed.values)
        self.assertEqual(observed.values["gps_state"], "conflict")

    def test_duplicate_conflicting_coordinates(self):
        observed = observe(record(
            self.gps("GPSLatitude", 40),
            self.gps("GPSLatitude", 41),
            self.gps("GPSLatitudeRef", "N"),
            self.gps("GPSLongitude", 70),
            self.gps("GPSLongitudeRef", "W"),
        ))
        self.assertNotIn("position", observed.values)

    def test_sidecar_axes_not_combined(self):
        sidecar = "/example/image.xmp"
        rec = record(
            self.gps("GPSLatitude", 40),
            self.gps("GPSLatitudeRef", "N"),
            entry("GPSLongitude", -70, ("XMP", "XMP-exif"), sidecar),
        )
        rec.identities[sidecar] = STAMP
        observed = observe(rec)
        self.assertNotIn("position", observed.values)

    def test_composite_coordinates_excluded(self):
        observed = observe(record(
            entry("GPSLatitude", 40, ("Composite",)),
            entry("GPSLongitude", -70, ("Composite",)),
        ))
        self.assertNotIn("position", observed.values)

    def test_qualified_altitude(self):
        observed = observe(record(
            self.gps("GPSLatitude", 40),
            self.gps("GPSLatitudeRef", "N"),
            self.gps("GPSLongitude", 70),
            self.gps("GPSLongitudeRef", "W"),
            self.gps("GPSAltitude", 12),
            self.gps("GPSAltitudeRef", 1),
        ))
        self.assertEqual(observed.values["altitude"], -12)

    def test_capture_time_qualification(self):
        from decimal import Decimal

        observed = observe(record(
            entry("DateTimeOriginal", "2026:12:15 18:40:00"),
            entry("OffsetTimeOriginal", "+00:00"),
            entry("SubSecTimeOriginal", "125"),
        ))
        self.assertIn("capture_utc", observed.values)
        self.assertEqual(
            observed.values["capture_utc"] % 1,
            Decimal(".125"),
        )

        observed = observe(record(
            entry("DateTimeOriginal", "2026:12:15 18:40:00"),
        ))
        self.assertNotIn("capture_utc", observed.values)

    def test_geographic_summary(self):
        from kim_statistics import geographic_statistics

        observations = [
            Observation("/a", (), {
                "position": (0, 0),
                "gps_state": "coordinates",
                "altitude": 0,
            }, {}),
            Observation("/b", (), {
                "position": (10, 20),
                "gps_state": "coordinates",
                "altitude": 100,
            }, {}),
            Observation("/c", (), {"gps_state": "missing"}, {}),
        ]
        summary = geographic_statistics(observations)
        self.assertEqual(summary["geotagged"], 2)
        self.assertEqual(summary["distinct_positions"], 2)
        self.assertEqual(summary["altitude_range"], (0, 100))

    def test_sessions(self):
        from decimal import Decimal
        from kim_statistics import chronological_statistics

        observations = [
            Observation(
                f"/{i}", (),
                {"capture_utc": Decimal(seconds), "position": position},
                {},
            )
            for i, (seconds, position) in enumerate((
                (0, (0, 0)),
                (60, (0, .001)),
                (120, (0, 1)),
                (4000, (0, 1)),
            ))
        ]
        summary = chronological_statistics(observations)

        self.assertEqual(
            [session["images"] for session in summary["sessions"]],
            [2, 1, 1],
        )

    def test_incomparable_clocks_remain_separate(self):
        from kim_statistics import chronological_statistics

        observations = [
            Observation("/a", (), {
                "make": "Canon",
                "model": "A",
                "capture_date": "2026-12-15 12:00:00",
            }, {}),
            Observation("/b", (), {
                "make": "Canon",
                "model": "B",
                "capture_date": "2026-12-15 12:01:00",
            }, {}),
            Observation("/c", (), {
                "capture_date": "2026-12-15 12:01:00",
            }, {}),
        ]
        summary = chronological_statistics(observations)
        self.assertEqual(len(summary["sessions"]), 2)
        self.assertEqual(summary["unqualified_timestamps"], 1)

    def test_gpx_segments_and_elevation(self):
        from kim_statistics import gpx_statistics

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.gpx"
            path.write_text("""<gpx xmlns="http://www.topografix.com/GPX/1/1">
<trk><trkseg>
<trkpt lat="0" lon="0"><ele>10</ele><time>2026-12-15T00:00:00Z</time></trkpt>
<trkpt lat="0" lon="0.01"><ele>30</ele><time>2026-12-15T00:01:00Z</time></trkpt>
</trkseg><trkseg>
<trkpt lat="30" lon="30"><ele>50</ele><time>2026-12-15T01:00:00Z</time></trkpt>
<trkpt lat="30" lon="30"><ele>40</ele><time>2026-12-15T01:01:00Z</time></trkpt>
</trkseg></trk></gpx>""")
            before = _source_identity(path.stat())
            result = gpx_statistics(str(path))

            self.assertEqual(result["segments"], 2)
            self.assertEqual(result["points"], 4)
            self.assertEqual(result["duration_seconds"], 120)
            self.assertAlmostEqual(result["distance_metres"], 1111.95, places=1)
            self.assertEqual(result["altitude_range"], (10, 50))
            self.assertEqual(result["ascent_metres"], 20)
            self.assertEqual(result["descent_metres"], 10)
            self.assertEqual(before, _source_identity(path.stat()))



class StatisticsReportTests(unittest.TestCase):

    def test_report_publication(self):
        import json
        from kim_statistics import (
            geographic_statistics,
            chronological_statistics,
            report_document,
            write_statistics_report,
        )

        observation = Observation(
            "/images/<script>alert(1)</script>.jpg",
            (),
            {
                "format": "JPEG",
                "bytes": 2048,
                "gps_state": "missing",
                "model": "Test & camera",
            },
            {},
        )

        stats = summarize([observation])
        document = report_document(
            stats,
            geographic_statistics([observation]),
            chronological_statistics([observation]),
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            html_path = root / "report.html"
            json_path = root / "report.json"

            write_statistics_report(html_path, document)
            write_statistics_report(json_path, document)

            contents = html_path.read_text()
            self.assertIn("KIMng Image Statistics", contents)
            self.assertIn("&lt;script&gt;", contents)
            self.assertNotIn("<script>", contents)

            decoded = json.loads(json_path.read_text())
            self.assertEqual(decoded["images"], 1)
            self.assertEqual(decoded["storage_bytes"], 2048)

            original = html_path.read_bytes()

            with self.assertRaises(FileExistsError):
                write_statistics_report(html_path, document)

            self.assertEqual(html_path.read_bytes(), original)

    def test_report_destination_alias_retarget_during_sync_blocks_publication(self):
        from kim_statistics import write_statistics_report

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            approved = root / "approved"
            other = root / "other"
            approved.mkdir()
            other.mkdir()
            alias = root / "alias"
            alias.symlink_to(approved, target_is_directory=True)
            sync = os.fsync

            def retarget(fd):
                if os.path.samestat(os.fstat(fd), approved.stat()):
                    alias.unlink()
                    alias.symlink_to(other, target_is_directory=True)
                return sync(fd)

            with patch.object(os, "fsync", retarget):
                with self.assertRaisesRegex(ValueError, "Destination directory changed"):
                    write_statistics_report(alias / "report.json", {"images": 0})

            self.assertEqual(alias.resolve(), other)
            self.assertEqual(list(approved.iterdir()), [])
            self.assertEqual(list(other.iterdir()), [])

    def test_report_requires_exact_approved_name_and_parent_at_worker_start(self):
        from kim_destination import physical_target_key
        from kim_statistics import write_statistics_report

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            approved = root / "approved"
            other = root / "other"
            approved.mkdir()
            other.mkdir()
            alias = root / "alias"
            alias.symlink_to(approved, target_is_directory=True)
            report = alias / "report.json"
            target_key = physical_target_key(report)

            with self.assertRaisesRegex(ValueError, "filename changed"):
                write_statistics_report(
                    report.with_name("new-name.json"), {}, approved_target=target_key,
                )
            alias.unlink()
            alias.symlink_to(other, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "Destination directory changed"):
                write_statistics_report(report, {}, approved_target=target_key)

            self.assertEqual(list(approved.iterdir()), [])
            self.assertEqual(list(other.iterdir()), [])

    def test_statistics_confirmation_cannot_authorize_a_retargeted_alias(self):
        from types import SimpleNamespace

        from kim_statistics import chronological_statistics, geographic_statistics
        from kim_statistics_dialog import QFileDialog, QMessageBox, StatisticsWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            approved = root / "approved"
            other = root / "other"
            approved.mkdir()
            other.mkdir()
            alias = root / "alias"
            alias.symlink_to(approved, target_is_directory=True)
            target = alias / "report.json"
            window = SimpleNamespace(
                worker=None, statistics=summarize([]),
                geography=geographic_statistics([]), chronology=chronological_statistics([]),
                excluded=(), gpx=None, report_saved=None,
                start_analysis=lambda work, ready: work(),
            )

            def confirm(*args):
                alias.unlink()
                alias.symlink_to(other, target_is_directory=True)
                return QMessageBox.Yes

            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "JSON")), \
                 patch.object(QMessageBox, "question", side_effect=confirm):
                with self.assertRaisesRegex(ValueError, "Destination directory changed"):
                    StatisticsWindow.export_report(window)

            self.assertEqual(list(approved.iterdir()), [])
            self.assertEqual(list(other.iterdir()), [])

    def test_report_cancellation_during_sync_and_collision_at_link(self):
        from threading import Event
        from kim_process import ProcessCancelled, ProcessError, inspection_context
        from kim_statistics import write_statistics_report

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "report.json"
            stop = Event()
            sync = os.fsync
            link = os.link

            def cancel(fd):
                stop.set()
                return sync(fd)

            with inspection_context(cancelled=stop.is_set), patch.object(os, "fsync", cancel):
                with self.assertRaises(ProcessCancelled):
                    write_statistics_report(target, {"images": 0})

            self.assertEqual(list(root.iterdir()), [])

            def collide(stage, name, **kwargs):
                target.write_bytes(b"contender")
                return link(stage, name, **kwargs)

            with patch.object(os, "link", collide):
                with self.assertRaisesRegex(ProcessError, "collision"):
                    write_statistics_report(target, {"images": 0})

            self.assertEqual(target.read_bytes(), b"contender")
            self.assertEqual(list(root.iterdir()), [target])

    def test_report_never_overwrites_symlink_target(self):
        from kim_statistics import (
            geographic_statistics,
            chronological_statistics,
            report_document,
            write_statistics_report,
        )

        document = report_document(
            summarize([]),
            geographic_statistics([]),
            chronological_statistics([]),
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.write_text("Original")
            link = root / "report.html"
            link.symlink_to(source)

            with self.assertRaises(FileExistsError):
                write_statistics_report(link, document)

            self.assertEqual(source.read_text(), "Original")



class AdditionalTechnicalStatisticsTests(unittest.TestCase):

    def test_avif_component_depth(self):
        observed = observe(record(
            entry("FileType", "AVIF", ("File",)),
            entry(
                "ImagePixelDepth", "10 10 10",
                ("QuickTime", "Image"),
            ),
        ))
        self.assertEqual(observed.values["sample_depth"], 10)

    def test_heif_component_depth(self):
        observed = observe(record(
            entry("FileType", "HEIC", ("File",)),
            entry("BitDepthLuma", 8, ("QuickTime", "Video")),
            entry("BitDepthChroma", 8, ("QuickTime", "Video")),
        ))
        self.assertEqual(observed.values["sample_depth"], 8)

    def test_conflicting_heif_component_depth(self):
        observed = observe(record(
            entry("FileType", "HEIC", ("File",)),
            entry("BitDepthLuma", 8, ("QuickTime", "Video")),
            entry("BitDepthChroma", 10, ("QuickTime", "Video")),
        ))
        self.assertNotIn("sample_depth", observed.values)

    def test_openexr_channel_depth(self):
        observed = observe(record(
            entry("FileType", "EXR", ("File",)),
            entry(
                "Channels",
                ["B half 1 1", "G half 1 1", "R half 1 1"],
                ("OpenEXR", "Image"),
            ),
        ))
        self.assertEqual(observed.values["sample_depth"], 16)

    def test_gif_palette_resolution_is_not_sample_depth(self):
        observed = observe(record(
            entry("FileType", "GIF", ("File",)),
            entry("ColorResolutionDepth", 8, ("GIF", "Image")),
        ))
        self.assertNotIn("sample_depth", observed.values)

    def test_dds_protected_signature_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.dds"

            header = bytearray(128)
            header[:4] = b"DDS "
            header[4:8] = (124).to_bytes(4, "little")
            header[76:80] = (32).to_bytes(4, "little")
            path.write_bytes(header)

            identity = _source_identity(path.stat())

            observed = observe(MetadataRecord(
                str(path),
                error="Unknown file type",
                identities={str(path): identity},
            ))

            self.assertIsNone(observed.error)
            self.assertEqual(observed.values["format"], "DDS")
            self.assertTrue(observed.warnings)
            self.assertNotIn("sample_depth", observed.values)
            self.assertTrue(observed.is_current())

    def test_invalid_dds_signature(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "invalid.dds"
            path.write_bytes(bytes(128))

            observed = observe(MetadataRecord(
                str(path),
                error="Unknown file type",
                identities={
                    str(path): _source_identity(path.stat()),
                },
            ))

            self.assertIsNotNone(observed.error)
            self.assertNotIn("format", observed.values)



class DepthClassificationTests(unittest.TestCase):

    def test_bmp_pixel_depth_is_not_sample_depth(self):
        observed = observe(record(
            entry("FileType", "BMP", ("File",)),
            entry("BitDepth", 24, ("BMP", "Image")),
        ))

        self.assertEqual(observed.values["format"], "BMP")
        self.assertNotIn("sample_depth", observed.values)



class GroupedStatisticsTests(unittest.TestCase):

    def test_capture_grouping(self):
        from kim_statistics import grouped_distribution

        observations = [
            Observation("/a", (), {"capture_day": "2025-01-01"}, {}),
            Observation("/b", (), {"capture_day": "2025-01-02"}, {}),
            Observation("/c", (), {"capture_day": "2025-02-01"}, {}),
            Observation("/d", (), {"capture_day": "2026-01-01"}, {}),
            Observation("/e", (), {}, {}),
        ]

        statistics = summarize(observations)

        for grouping, expected in (
            ("year", 3),
            ("month", 4),
            ("day", 5),
        ):
            result = grouped_distribution(
                statistics, "capture_day", grouping
            )

            self.assertEqual(len(result), expected)
            self.assertEqual(sum(row[1] for row in result), 5)

            memberships = [
                path
                for _, _, paths in result
                for path in paths
            ]

            self.assertCountEqual(
                memberships, statistics.observations
            )

    def test_exposure_range_boundaries(self):
        from kim_statistics import grouped_distribution

        observations = [
            Observation("/a", (), {"iso": 99}, {}),
            Observation("/b", (), {"iso": 100}, {}),
            Observation("/c", (), {"iso": 199}, {}),
            Observation("/d", (), {"iso": 200}, {}),
            Observation("/e", (), {}, {}),
        ]

        result = {
            value: (count, paths)
            for value, count, paths in grouped_distribution(
                summarize(observations), "iso", "ranges"
            )
        }

        self.assertEqual(result[(None, 100)][1], ["/a"])
        self.assertCountEqual(
            result[(100, 200)][1], ["/b", "/c"]
        )
        self.assertEqual(result[(200, 400)][1], ["/d"])
        self.assertEqual(result[None][1], ["/e"])

    def test_storage_measurement_accounting(self):
        from kim_statistics import storage_distribution

        observations = [
            Observation("/a", (), {"format": "JPEG", "bytes": 100}, {}),
            Observation("/b", (), {"format": "JPEG", "bytes": 300}, {}),
            Observation("/c", (), {"format": "JPEG"}, {}),
            Observation("/d", (), {"format": "PNG", "bytes": 600}, {}),
            Observation("/e", (), {}, {}, (), "Unavailable"),
        ]

        statistics = summarize(observations)

        groups = {
            row["format"]: row
            for row in storage_distribution(statistics)
        }

        jpeg = groups["JPEG"]

        self.assertEqual(jpeg["images"], 3)
        self.assertEqual(jpeg["measured"], 2)
        self.assertEqual(jpeg["bytes"], 400)
        self.assertEqual(jpeg["average"], 200)
        self.assertEqual(jpeg["share"], 40)

        self.assertEqual(groups["PNG"]["share"], 60)
        self.assertIsNone(groups[None]["average"])

        self.assertEqual(
            sum(row["bytes"] for row in groups.values()),
            statistics.storage,
        )

    def test_large_grouped_collection(self):
        from kim_statistics import (
            grouped_distribution,
            storage_distribution,
        )

        observations = [
            Observation(
                f"/images/{number}.jpg",
                (),
                {
                    "format": "JPEG",
                    "bytes": 1024,
                    "iso": 100 * (number % 16 + 1),
                    "capture_day": "2026-12-15",
                },
                {},
            )
            for number in range(10000)
        ]

        statistics = summarize(observations)

        grouped = grouped_distribution(
            statistics, "iso", "ranges"
        )

        self.assertEqual(
            sum(count for _, count, _ in grouped), 10000
        )

        grouped = grouped_distribution(
            statistics, "capture_day", "month"
        )

        self.assertEqual(grouped[0][1], 10000)

        storage = storage_distribution(statistics)

        self.assertEqual(storage[0]["bytes"], 10240000)
        self.assertEqual(storage[0]["share"], 100)



if __name__ == "__main__":
    unittest.main()
