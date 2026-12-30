"""Regression coverage for the read-only Image Health inspector."""

import os
import sys
import tempfile
import unittest

from collections import Counter
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "src/bin")
)

import kim_extensions_dialog as health
import kim_health_findings as findings
from kim_gif_metadata import reconstruct, UnsafeGIF


class ImageHealthTests(unittest.TestCase):
    def test_summary_accounting(self):
        counts = Counter({
            "correct": 3,
            "structural": 5,
            "not_applicable": 2,
            "mismatch": 1,
            "diagnostic_warning": 2,
            "damaged": 1,
            "decode_failed": 1,
            "failure": 1,
            "partial": 6,
            "unknown": 4,
        })

        groups = health.health_group_counts(counts)

        self.assertEqual(groups, {
            "passed": 10,
            "advisories": 0,
            "warnings": 3,
            "damaged": 1,
            "failed": 2,
            "incomplete": 10,
        })

        self.assertEqual(
            health.health_problem_count(counts), 6
        )

        self.assertEqual(
            sum(groups.values()), sum(counts.values())
        )

    def test_report_collision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            original = health.available_report_path(root)

            self.assertEqual(
                original.name, "kimng-imagehealth.csv"
            )

            original.write_text("Existing report")

            self.assertEqual(
                health.available_report_path(root).name,
                "kimng-imagehealth_1.csv",
            )

            self.assertEqual(
                original.read_text(), "Existing report"
            )

    def test_report_symlink_collision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            target = root / "kimng-imagehealth.json"
            target.symlink_to(root / "nonexistent")

            self.assertEqual(
                health.available_report_path(root, ".json").name,
                "kimng-imagehealth_1.json",
            )

    def test_format_aliases(self):
        self.assertIn(
            "jps", health.FORMATS["JPEG"][1]
        )

        self.assertEqual(
            health.FORMATS["JXL Codestream"][0],
            "JPEG XL",
        )

        self.assertIn(
            "cur", health.FORMATS["ICO"][1]
        )

    def test_raw_recognition_inventory(self):
        from kim_image_encoding import RAW_INPUT_CODERS

        self.assertTrue(
            RAW_INPUT_CODERS <= health.FORMATS.keys()
        )

    def test_unsupported_correction_suffix(self):
        self.assertNotIn(
            "dds", health.CORRECTABLE_SUFFIXES
        )

    @staticmethod
    def gif_data(delays=(10, 20)):
        # Two-color, single-pixel GIF frames.
        header = bytes.fromhex(
            "47494638396101000100800000000000ffffff"
        )

        loop = (
            b"\x21\xff\x0bNETSCAPE2.0"
            b"\x03\x01\x00\x00\x00"
        )

        frame = bytes.fromhex(
            "2c0000000001000100000202440100"
        )

        chunks = [header, loop]

        for delay in delays:
            chunks.append(
                b"\x21\xf9\x04\x00"
                + delay.to_bytes(2, "little")
                + b"\x00\x00"
            )

            chunks.append(frame)

        chunks.append(b"\x3b")

        return b"".join(chunks)

    def test_gif_timing_observation(self):
        data = self.gif_data()

        observations = {}

        self.assertEqual(
            reconstruct(data, observations=observations),
            reconstruct(data),
        )

        self.assertEqual(observations, {
            "frames": 2,
            "delays": (10, 20),
            "repeats": 0,
        })

    def test_gif_truncation(self):
        with self.assertRaises(UnsafeGIF):
            reconstruct(
                self.gif_data()[:-1],
                observations={},
            )

    def test_gif_animation_result(self):
        row = {
            "format": "GIF",
            "frames": "2",
            "decode_status": "passed",
            "gif_timing": {
                "frames": 2,
                "delays": (10, 20),
                "repeats": 0,
            },
        }

        result = health.inspect_animation_health(row)

        self.assertEqual(result["status"], "passed")
        self.assertIn("0.30", result["message"])

    def test_gif_zero_delay_warning(self):
        row = {
            "format": "GIF",
            "frames": "2",
            "decode_status": "passed",
            "gif_timing": {
                "frames": 2,
                "delays": (0, 20),
                "repeats": None,
            },
        }

        self.assertEqual(
            health.inspect_animation_health(row)["status"],
            "warning",
        )

    def test_gif_frame_count_disagreement(self):
        row = {
            "format": "GIF",
            "frames": "3",
            "decode_status": "passed",
            "gif_timing": {
                "frames": 2,
                "delays": (10, 20),
                "repeats": 0,
            },
        }

        self.assertEqual(
            health.inspect_animation_health(row)["status"],
            "failed",
        )

    def test_raw_animation_not_applicable(self):
        self.assertEqual(
            health.inspect_animation_health({
                "format": "CR3",
                "frames": "1",
            })["status"],
            "not_applicable",
        )


class ImageHealthSeverityTests(unittest.TestCase):
    def test_conformance_advisories(self):
        for message in (
            "[minor] Unknown APP4 segment",
            "ExifIFD tag 0x9010 OffsetTime requires ExifVersion 0231 or higher",
            "Non-standard format (int16u) for GPS 0x0005 GPSAltitudeRef",
        ):
            self.assertEqual(
                findings.metadata_warning_severity(message),
                "advisory",
            )

    def test_actionable_warnings(self):
        for message in (
            "Invalid GPS coordinates",
            "Truncated metadata",
            "Invalid EXIF offset",
            "[minor] Unknown diagnostic",
        ):
            self.assertEqual(
                findings.metadata_warning_severity(message),
                "warning",
            )

    def test_successful_decode_with_limited_structure(self):
        row = {
            "integrity": "partial",
            "decode_status": "passed",
        }

        self.assertEqual(
            health.project_image_health(
                row, {"integrity", "decoding"}
            ),
            "limited_healthy",
        )

    def test_unknown_image_remains_unknown(self):
        self.assertEqual(
            health.project_image_health(
                {"integrity": "unknown"},
                {"integrity", "decoding"},
            ),
            "unknown",
        )

    def test_decode_failure_remains_failure(self):
        self.assertEqual(
            health.project_image_health(
                {
                    "integrity": "partial",
                    "decode_status": "failed",
                },
                {"integrity", "decoding"},
            ),
            "decode_failed",
        )

    def test_advisories_excluded_from_problems(self):
        self.assertNotIn(
            "diagnostic_advisory",
            health.HEALTH_PROBLEM_STATUSES,
        )


class ImageHealthGroupingTests(unittest.TestCase):
    def test_identical_findings_grouped(self):
        records = [
            {
                "path": path,
                "checks": {
                    "metadata": {
                        "status": "advisory",
                        "message": "Original message",
                        "findings": [
                            {
                                "severity": "advisory",
                                "message": "Original message",
                            },
                        ],
                    },
                },
            }
            for path in ("/one.jpg", "/two.jpg", "/one.jpg")
        ]

        groups = health.group_health_findings(records)

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["count"], 2)
        self.assertEqual(groups[0]["message"], "Original message")

    def test_coverage_is_optional(self):
        records = [{
            "path": "/one.jpg",
            "checks": {
                "integrity": {
                    "status": "limited",
                    "message": "Unsupported container",
                },
            },
        }]

        self.assertEqual(
            health.group_health_findings(records),
            [],
        )

        self.assertEqual(
            health.group_health_findings(
                records, include_coverage=True
            )[0]["count"],
            1,
        )

    def test_mixed_severities_preserved(self):
        records = [{
            "path": "/one.jpg",
            "checks": {
                "metadata": {
                    "status": "warning",
                    "message": "Two findings",
                    "findings": [
                        {
                            "severity": "advisory",
                            "message": "Conformance detail",
                        },
                        {
                            "severity": "warning",
                            "message": "Invalid coordinates",
                        },
                    ],
                },
            },
        }]

        groups = health.group_health_findings(records)

        self.assertEqual(
            [group["severity"] for group in groups],
            ["warning", "advisory"],
        )

    def test_known_explanation(self):
        explanation = findings.explain_health_finding(
            "metadata", "[minor] Unknown APP4 segment"
        )

        self.assertTrue(explanation)

    def test_unknown_finding_not_explained_speculatively(self):
        self.assertEqual(
            findings.explain_health_finding(
                "metadata", "Unrecognized validator diagnostic"
            ),
            "",
        )


class ImageHealthSemanticTests(unittest.TestCase):
    def test_related_alignment_diagnostics_grouped(self):
        messages = (
            "[minor] Odd offset for ExifIFD tag 0x829a ExposureTime",
            "[minor] Odd offset for ExifIFD tag 0x829d FNumber",
        )

        records = [{
            "path": "/one.jpg",
            "checks": {
                "metadata": {
                    "status": "advisory",
                    "findings": [
                        {
                            "severity": "advisory",
                            "message": message,
                        }
                        for message in messages
                    ],
                },
            },
        }]

        groups = health.group_health_findings(records)

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["count"], 1)
        self.assertEqual(
            set(groups[0]["diagnostics"]), set(messages)
        )

    def test_related_ordering_diagnostics_grouped(self):
        messages = (
            "Entries in IFD0 are out of order [x6]",
            "Tag ID 0x0101 ImageHeight out of sequence in IFD0",
            "Entries in GPS are out of order [x3]",
        )

        categories = {
            findings.health_finding_category("metadata", item)[0]
            for item in messages
        }

        self.assertEqual(categories, {"metadata_order"})

        for message in messages:
            self.assertEqual(
                findings.metadata_warning_severity(message),
                "advisory",
            )

    def test_invalid_offset_is_not_minor_alignment(self):
        self.assertEqual(
            findings.metadata_warning_severity(
                "Invalid EXIF offset"
            ),
            "warning",
        )

    def test_alignment_advisory(self):
        self.assertEqual(
            findings.metadata_warning_severity(
                "[minor] Odd offset for ExifIFD tag 0x829a ExposureTime"
            ),
            "advisory",
        )

    def test_unknown_diagnostics_remain_distinct(self):
        first = findings.health_finding_category(
            "metadata", "Invalid EXIF offset"
        )

        second = findings.health_finding_category(
            "metadata", "Truncated metadata"
        )

        self.assertNotEqual(first[0], second[0])


class ImageHealthFinalWorkflowTests(unittest.TestCase):
    def test_shared_diagnostic_module(self):
        import kim_health_findings as findings

        self.assertIs(
            health.group_health_findings,
            findings.group_health_findings,
        )

    def test_semantic_counts(self):
        from kim_health_findings import summarize_health_checks

        result = summarize_health_checks({
            "metadata": {
                "status": "warning",
                "findings": [
                    {
                        "severity": "advisory",
                        "message": "Entries in IFD0 are out of order [x6]",
                    },
                    {
                        "severity": "advisory",
                        "message": "Entries in GPS are out of order [x3]",
                    },
                    {
                        "severity": "warning",
                        "message": "Invalid coordinates",
                    },
                ],
            },
            "integrity": {
                "status": "limited",
                "message": "Incomplete container inspection",
            },
        })

        self.assertEqual(result, {
            "warnings": 1,
            "advisories": 1,
            "failed": 0,
            "limited": 1,
        })

    def test_makernote_offsets_not_silently_downgraded(self):
        message = (
            "[minor] Possibly incorrect maker notes offsets "
            "(fix by -4567)"
        )

        self.assertEqual(
            findings.metadata_warning_severity(message),
            "warning",
        )

    def test_makernote_category(self):
        category, title, explanation = findings.health_finding_category(
            "metadata",
            "[minor] Unrecognized MakerNotes",
        )

        self.assertEqual(
            category, "makernotes_unrecognized"
        )

        self.assertTrue(title)
        self.assertTrue(explanation)


class ImageHealthHTMLTests(unittest.TestCase):
    def test_html_preserves_and_escapes_evidence(self):
        from io import StringIO
        from kim_health_findings import write_health_html_report

        output = StringIO()

        records = [{
            "path": "/images/<script>.jpg",
            "format": "JPEG",
            "status": "Warning",
            "coverage": "limited",
            "checks": {
                "metadata": {
                    "status": "warning",
                    "message": "<script>alert(1)</script>",
                },
            },
        }]

        write_health_html_report(
            output,
            records,
            inspection="all",
            complete=True,
            inspected=1,
            total=1,
            check_titles={"metadata": "Embedded metadata"},
        )

        content = output.getvalue()

        self.assertIn("Grouped findings", content)
        self.assertIn("Individual images", content)
        self.assertIn("<details>", content)
        self.assertIn("Technical diagnostics", content)
        self.assertIn("&lt;script&gt;", content)
        self.assertNotIn("<script>", content)
        self.assertIn("Limited diagnostic coverage", content)

    def test_empty_report(self):
        from io import StringIO
        from kim_health_findings import write_health_html_report

        output = StringIO()

        write_health_html_report(
            output, [],
            inspection="all",
            complete=True,
            inspected=0,
            total=0,
            check_titles={},
        )

        self.assertIn(
            "No warnings, advisories or errors reported.",
            output.getvalue(),
        )


class ImageHealthCollectionTests(unittest.TestCase):
    def record(self, path, status="passed", message=""):
        return {
            "path": path,
            "format": "JPEG",
            "status": status,
            "bytes": 100,
            "coverage": (
                "limited" if status == "limited"
                else "complete"
            ),
            "checks": {
                "metadata": {
                    "status": status,
                    "message": message,
                },
            },
        }

    def report(self, records, mode="metadata"):
        return {
            "inspection": mode,
            "complete": True,
            "results": records,
        }

    def test_directory_summary(self):
        from kim_health_findings import summarize_health_collection

        rows = [
            self.record("/a/one.jpg"),
            self.record("/a/two.jpg", "warning", "A warning"),
            self.record("/b/three.jpg", "limited"),
        ]

        groups = summarize_health_collection(rows)

        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]["images"], 2)
        self.assertEqual(groups[0]["warnings"], 1)
        self.assertEqual(groups[0]["bytes"], 200)
        self.assertEqual(groups[1]["limited"], 1)

    def test_format_summary(self):
        from kim_health_findings import summarize_health_collection

        rows = [
            self.record("/a/one.jpg"),
            self.record("/b/two.jpg"),
        ]

        groups = summarize_health_collection(
            rows, group_by="format"
        )

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["images"], 2)
        self.assertEqual(groups[0]["name"], "JPEG")

    def test_report_new_finding(self):
        from kim_health_findings import compare_health_reports

        before = self.report([
            self.record("/a/one.jpg"),
        ])

        after = self.report([
            self.record("/a/one.jpg", "warning", "New warning"),
        ])

        result = compare_health_reports(before, after)

        self.assertTrue(any(
            change["change"] == "New finding"
            for change in result["changes"]
        ))

    def test_limited_coverage_not_resolution(self):
        from kim_health_findings import compare_health_reports

        before = self.report([
            self.record("/a/one.jpg", "warning", "Bad tag"),
        ])

        after = self.report([
            self.record("/a/one.jpg", "limited", "Unsupported"),
        ])

        result = compare_health_reports(before, after)

        self.assertTrue(any(
            change["change"] == "Finding no longer confirmed"
            for change in result["changes"]
        ))

    def test_mismatched_inspection_rejected(self):
        from kim_health_findings import compare_health_reports

        with self.assertRaises(ValueError):
            compare_health_reports(
                self.report([], "all"),
                self.report([], "metadata"),
            )

    def test_absent_selection_not_missing_file(self):
        from kim_health_findings import compare_health_reports

        result = compare_health_reports(
            self.report([self.record("/a/one.jpg")]),
            self.report([]),
        )

        self.assertEqual(
            result["changes"][0]["change"],
            "Not in current inspection",
        )


class ImageHealthConsistencyTests(unittest.TestCase):
    def test_missing_gps_is_not_a_problem(self):
        from kim_health_properties import inspect_metadata_consistency

        self.assertEqual(
            inspect_metadata_consistency({}), []
        )

    def test_partial_gps_is_reported(self):
        from kim_health_properties import inspect_metadata_consistency

        findings = inspect_metadata_consistency({
            "GPS:GPSLatitude": 42.5,
            "GPS:GPSLatitudeRef": "N",
        })

        self.assertTrue(any(
            item["severity"] == "warning"
            and "GPS consistency" in item["message"]
            for item in findings
        ))

    def test_valid_local_capture_time(self):
        from kim_health_properties import inspect_metadata_consistency

        self.assertEqual(
            inspect_metadata_consistency({
                "ExifIFD:DateTimeOriginal": "2026:01:01 12:30:00",
            }),
            [],
        )

    def test_invalid_calendar_date(self):
        from kim_health_properties import inspect_metadata_consistency

        findings = inspect_metadata_consistency({
            "ExifIFD:DateTimeOriginal": "2026:02:31 12:30:00",
        })

        self.assertTrue(findings)
        self.assertEqual(findings[0]["severity"], "warning")

    def test_different_date_roles_are_not_conflicts(self):
        from kim_health_properties import inspect_metadata_consistency

        self.assertEqual(
            inspect_metadata_consistency({
                "ExifIFD:DateTimeOriginal": "2020:01:01 12:30:00",
                "IFD0:ModifyDate": "2026:01:01 12:30:00",
            }),
            [],
        )

    def test_thumbnail_orientation_difference_is_advisory(self):
        from kim_health_properties import thumbnail_orientation_findings

        findings = thumbnail_orientation_findings({
            "IFD0:Orientation": 6,
            "IFD1:Orientation": 1,
        })

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "advisory")

    def test_invalid_thumbnail_orientation(self):
        from kim_health_properties import thumbnail_orientation_findings

        findings = thumbnail_orientation_findings({
            "IFD1:Orientation": 12,
        })

        self.assertEqual(findings[0]["severity"], "warning")

    def test_ambiguous_embedded_xmp_not_compared(self):
        from kim_health_properties import embedded_scalar_xmp

        self.assertEqual(
            embedded_scalar_xmp({
                "XMP-xmp:Rating": 1,
                "XMP-xmp:Copy1:Rating": 5,
            }),
            {},
        )

    def test_scalar_xmp_normalization(self):
        from kim_health_properties import embedded_scalar_xmp

        values = embedded_scalar_xmp({
            "XMP-xmp:Rating": 4,
            "XMP-xmpRights:Marked": True,
        })

        self.assertEqual(
            set(values.values()), {"4", "true"}
        )


class ImageHealthAnimationTimingTests(unittest.TestCase):
    def test_apng_timing_does_not_authorize_decoding(self):
        result = health.inspect_animation_health({
            "format": "PNG",
            "animated": True,
            "decode_status": "limited",
            "animation_timing": {
                "frames": 2,
                "declared_frames": 2,
                "delays": [0.1, 0.2],
                "plays": 0,
                "issues": [],
            },
        })

        self.assertEqual(result["status"], "limited")
        self.assertIn("0.300", result["message"])

    def test_webp_zero_delay_warning(self):
        result = health.inspect_animation_health({
            "format": "WebP",
            "animated": True,
            "animation_timing": {
                "frames": 2,
                "delays": [0.0, 0.2],
                "plays": 1,
                "issues": [],
            },
        })

        self.assertEqual(result["status"], "warning")

    def test_apng_sequence_warning(self):
        result = health.inspect_animation_health({
            "format": "PNG",
            "animated": True,
            "animation_timing": {
                "issues": [
                    "APNG frame sequence is inconsistent",
                ],
            },
        })

        self.assertEqual(result["status"], "warning")

    def test_camera_summary_and_costs(self):
        from kim_health_findings import summarize_health_collection

        records = [
            {
                "path": "/images/a.jpg",
                "format": "JPEG",
                "status": "Passed",
                "coverage": "complete",
                "bytes": 100,
                "checks": {},
                "camera": {
                    "make": "Canon", "model": "EOS 6D",
                },
                "processing_seconds": 0.4,
                "processing_costs": {
                    "metadata": 0.2,
                },
            },
            {
                "path": "/images/b.jpg",
                "format": "JPEG",
                "status": "Passed",
                "coverage": "complete",
                "bytes": 200,
                "checks": {},
                "camera": {
                    "make": "Canon", "model": "EOS 6D",
                },
                "processing_seconds": 0.6,
                "processing_costs": {
                    "metadata": 0.3,
                },
            },
        ]

        groups = summarize_health_collection(
            records, group_by="model"
        )

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["images"], 2)
        self.assertEqual(groups[0]["name"], "Canon EOS 6D")
        self.assertAlmostEqual(
            groups[0]["processing_seconds"], 1.0
        )
        self.assertAlmostEqual(
            groups[0]["processing_costs"]["metadata"],
            0.5,
        )



class ImageHealthBinaryAnimationTests(unittest.TestCase):

    @staticmethod
    def png_chunk(tag, data):
        import struct
        import zlib

        return (
            struct.pack(">I", len(data))
            + tag + data
            + struct.pack(
                ">I", zlib.crc32(tag + data) & 0xffffffff
            )
        )

    @classmethod
    def apng(cls, second_sequence=1, declared_frames=2):
        import struct
        import zlib

        def frame(sequence, numerator, denominator):
            return struct.pack(
                ">IIIIIHHBB",
                sequence, 1, 1, 0, 0,
                numerator, denominator, 0, 0,
            )

        chunk = cls.png_chunk

        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(
                b"IHDR",
                struct.pack(
                    ">IIBBBBB",
                    1, 1, 8, 2, 0, 0, 0,
                ),
            )
            + chunk(
                b"acTL",
                struct.pack(">II", declared_frames, 0),
            )
            + chunk(b"fcTL", frame(0, 1, 10))
            + chunk(
                b"IDAT",
                zlib.compress(b"\x00\xff\x00\x00"),
            )
            + chunk(
                b"fcTL",
                frame(second_sequence, 2, 10),
            )
            + chunk(
                b"fdAT",
                struct.pack(">I", 2)
                + zlib.compress(b"\x00\x00\xff\x00"),
            )
            + chunk(b"IEND", b"")
        )

    @staticmethod
    def animated_webp():
        import struct

        def chunk(tag, data):
            return (
                tag
                + struct.pack("<I", len(data))
                + data
                + (b"\x00" if len(data) % 2 else b"")
            )

        def u24(number):
            return number.to_bytes(3, "little")

        def frame(duration):
            # Container timing fixture, not a qualified
            # compressed pixel payload.
            return (
                u24(0) * 4
                + u24(duration)
                + b"\x00"
                + chunk(
                    b"VP8L",
                    b"\x2f\x00\x00\x00\x00",
                )
            )

        body = (
            b"WEBP"
            + chunk(
                b"VP8X",
                b"\x02\x00\x00\x00"
                + u24(0) + u24(0),
            )
            + chunk(
                b"ANIM",
                b"\x00\x00\x00\x00"
                + struct.pack("<H", 3),
            )
            + chunk(b"ANMF", frame(100))
            + chunk(b"ANMF", frame(250))
        )

        return (
            b"RIFF"
            + struct.pack("<I", len(body))
            + body
        )

    def inspect_fixture(self, payload, suffix, parser):
        import os
        import tempfile

        from pathlib import Path
        from kim_process import open_inspection_fd

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / ("animation" + suffix)
            path.write_bytes(payload)

            before = path.stat()

            timing = {}
            fd = open_inspection_fd(path)

            try:
                features = parser(fd, timing=timing)
                self.assertTrue(features[0])

                # Legacy conversion callers retain the
                # original two-value interface.
                self.assertEqual(parser(fd), features)

            finally:
                os.close(fd)

            after = path.stat()

            for field in (
                "st_size",
                "st_atime_ns",
                "st_mtime_ns",
                "st_ctime_ns",
            ):
                self.assertEqual(
                    getattr(before, field),
                    getattr(after, field),
                    field,
                )

            return timing

    def test_binary_apng_timing(self):
        from kim_process import png_review_features

        timing = self.inspect_fixture(
            self.apng(), ".png", png_review_features
        )

        self.assertEqual(timing["frames"], 2)
        self.assertEqual(timing["declared_frames"], 2)
        self.assertEqual(timing["plays"], 0)
        self.assertEqual(timing["issues"], [])
        self.assertAlmostEqual(sum(timing["delays"]), 0.3)

        result = health.inspect_animation_health({
            "format": "PNG",
            "animated": True,
            "animation_timing": timing,
        })

        self.assertEqual(result["status"], "limited")

    def test_binary_apng_sequence_disagreement(self):
        from kim_process import png_review_features

        timing = self.inspect_fixture(
            self.apng(second_sequence=9),
            ".png",
            png_review_features,
        )

        self.assertTrue(any(
            "sequence" in issue
            for issue in timing["issues"]
        ))

    def test_binary_apng_frame_count_disagreement(self):
        from kim_process import png_review_features

        timing = self.inspect_fixture(
            self.apng(declared_frames=5),
            ".png",
            png_review_features,
        )

        self.assertTrue(any(
            "frame counts differ" in issue
            for issue in timing["issues"]
        ))

    def test_binary_webp_timing(self):
        from kim_process import webp_review_features

        timing = self.inspect_fixture(
            self.animated_webp(),
            ".webp",
            webp_review_features,
        )

        self.assertEqual(timing["frames"], 2)
        self.assertEqual(timing["plays"], 3)
        self.assertEqual(timing["issues"], [])
        self.assertAlmostEqual(sum(timing["delays"]), 0.35)

        result = health.inspect_animation_health({
            "format": "WebP",
            "animated": True,
            "animation_timing": timing,
        })

        self.assertEqual(result["status"], "limited")


class ImageHealthConsolidationTests(unittest.TestCase):

    def test_backend_owns_complete_format_inventory(self):
        import kim_health_inspection as backend

        self.assertIs(health.FORMATS, backend.FORMATS)

        self.assertIn("CR3", backend.FORMATS)
        self.assertIn("JXL Codestream", backend.FORMATS)
        self.assertIn("DDS", backend.FORMATS)
        self.assertIn("jps", backend.FORMATS["JPEG"][1])

    def test_format_inspection_preserves_cancellation(self):
        import kim_health_inspection as backend
        from kim_process import ProcessCancelled

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "image.jpg"
            path.write_bytes(b"fixture")

            with patch.object(
                backend, "read_tags",
                side_effect=ProcessCancelled,
            ):
                with self.assertRaises(ProcessCancelled):
                    backend.inspect_file(str(path))


class ImageHealthProjectionReuseTests(unittest.TestCase):

    def test_precomputed_checks_preserve_classification(self):
        from unittest.mock import patch
        import kim_health_inspection as backend

        for structural in (
            "structural", "partial", "unknown",
            "damaged", "empty", "failure",
        ):
            for decoding in (
                "passed", "failed", "limited",
                "failure", "unchecked",
            ):
                for diagnostic in (
                    "passed", "warning", "advisory",
                    "failure", "failed", "limited",
                ):
                    row = {
                        "stamp": "qualified",
                        "integrity": structural,
                        "decode_status": decoding,
                        "additional_checks": {
                            "metadata": {
                                "status": diagnostic,
                                "message": "fixture",
                            }
                        },
                    }

                    checks = backend.named_health_checks(row)

                    for selected in (
                        {"extensions"},
                        {"integrity"},
                        {"decoding"},
                        {"metadata"},
                        set(checks),
                    ):
                        expected = backend.project_image_health(
                            row, selected
                        )

                        with patch.object(
                            backend,
                            "named_health_checks",
                            side_effect=AssertionError(
                                "Redundant diagnostic projection"
                            ),
                        ):
                            actual = backend.project_image_health(
                                row, selected, checks=checks
                            )

                        self.assertEqual(actual, expected)


class SharedProtectedReaderTests(unittest.TestCase):

    def test_annotation_reader_preserves_return_contract(self):
        import json
        import subprocess
        from unittest.mock import patch
        import kim_annotations as annotations

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "image.jpg"
            path.write_bytes(b"fixture")

            result = subprocess.CompletedProcess(
                [], 1,
                stdout=json.dumps([{
                    "File:FileType": "JPEG",
                    "ExifTool:Error": "fixture diagnostic",
                }]).encode(),
                stderr=b"fixture stderr",
            )

            with patch.object(
                annotations, "run_process",
                return_value=result,
            ) as reader:
                record, stamp, rc = annotations.read_tags(
                    path, ("FileType",), numeric=True
                )

            self.assertEqual(record["File:FileType"], "JPEG")
            self.assertEqual(record["SourceFile"], str(path))
            self.assertEqual(stamp, annotations.identity(path.stat()))
            self.assertEqual(rc, 1)

            self.assertEqual(
                reader.call_args.args[0],
                [
                    "exiftool", "-json", "-G1", "-a",
                    "-n", "-FileType", "-",
                ],
            )

    def test_validation_preserves_groups_and_diagnostics(self):
        import json
        import subprocess
        from unittest.mock import patch
        import kim_annotations as annotations

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "image.jpg"
            path.write_bytes(b"fixture")

            stamp = annotations.identity(path.stat())

            payload = {
                "ExifTool:Warning": "first",
                "ExifTool:Copy1:Warning": "second",
                "IFD0:Make": "Camera",
            }

            process = subprocess.CompletedProcess(
                [], 1,
                stdout=json.dumps([payload]).encode(),
                stderr=b"diagnostic output",
            )

            with patch.object(
                annotations, "run_process",
                return_value=process,
            ) as reader:
                record, observed, result = (
                    annotations.read_tag_response(
                        path,
                        ("validate", "warning", "Orientation#"),
                        groups="-G1:4",
                        timeout=60,
                        expected=stamp,
                    )
                )

            self.assertEqual(observed, stamp)
            self.assertEqual(record["ExifTool:Warning"], "first")
            self.assertEqual(record["ExifTool:Copy1:Warning"], "second")
            self.assertEqual(result.stderr, b"diagnostic output")

            self.assertEqual(
                reader.call_args.args[0],
                [
                    "exiftool", "-json", "-G1:4", "-a",
                    "-validate", "-warning", "-Orientation#", "-",
                ],
            )

            self.assertEqual(
                reader.call_args.kwargs["timeout"], 60
            )

    def test_changed_source_rejected_before_exiftool(self):
        from unittest.mock import patch
        import kim_annotations as annotations

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "image.jpg"
            path.write_bytes(b"original")

            stamp = annotations.identity(path.stat())

            path.write_bytes(b"replacement content")

            with patch.object(
                annotations, "run_process"
            ) as reader:
                with self.assertRaises(ValueError):
                    annotations.read_tag_response(
                        path,
                        ("FileType",),
                        expected=stamp,
                    )

                reader.assert_not_called()

    def test_cancellation_propagates_through_reader(self):
        from unittest.mock import patch
        from kim_process import ProcessCancelled
        import kim_annotations as annotations

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "image.jpg"
            path.write_bytes(b"fixture")

            with patch.object(
                annotations, "run_process",
                side_effect=ProcessCancelled,
            ):
                with self.assertRaises(ProcessCancelled):
                    annotations.read_tag_response(
                        path, ("FileType",)
                    )


class CombinedMetadataObservationTests(unittest.TestCase):

    def test_combined_response_preserves_raw_format_evidence(self):
        import subprocess
        from unittest.mock import patch
        import kim_health_inspection as backend

        stamp = (1, 2, 3, 4, 5, 1)

        record = {
            "File:FileType": "HEIC",
            "QuickTime:MajorBrand": "heic",
            "QuickTime:CompatibleBrands": ["mif1", "heic"],
            "IFD0:Make": "Camera",
            "ExifTool:Warning": "fixture warning",
        }

        process = subprocess.CompletedProcess(
            [], 0, stdout=b"", stderr=b""
        )

        with patch(
            "kim_annotations.read_tag_response",
            return_value=(record, stamp, process),
        ) as reader:
            data, observed, response = (
                backend.combined_format_observation(
                    "fixture.heic", stamp
                )
            )

        self.assertEqual(observed, stamp)
        self.assertEqual(data["File:FileType"], "HEIC")
        self.assertEqual(data["QuickTime:MajorBrand"], "heic")
        self.assertEqual(
            data["QuickTime:CompatibleBrands"],
            ["mif1", "heic"],
        )
        self.assertNotIn("File:FileType", response[0])
        self.assertEqual(
            response[0]["ExifTool:Warning"],
            "fixture warning",
        )
        self.assertEqual(
            response[0]["IFD0:Make"], "Camera"
        )

        self.assertIn(
            "MajorBrand#", reader.call_args.args[1]
        )
        self.assertEqual(
            reader.call_args.kwargs["expected"], stamp
        )

    def test_failed_combined_response_requires_fallback(self):
        import subprocess
        from unittest.mock import patch
        import kim_health_inspection as backend

        stamp = (1, 2, 3, 4, 5, 1)

        process = subprocess.CompletedProcess(
            [], 1, stdout=b"", stderr=b"failure"
        )

        with patch(
            "kim_annotations.read_tag_response",
            return_value=(
                {"File:FileType": "JPEG"},
                stamp, process,
            ),
        ):
            self.assertIsNone(
                backend.combined_format_observation(
                    "fixture.jpg", stamp
                )
            )

    def test_ambiguous_format_evidence_requires_fallback(self):
        import subprocess
        from unittest.mock import patch
        import kim_health_inspection as backend

        stamp = (1, 2, 3, 4, 5, 1)

        process = subprocess.CompletedProcess(
            [], 0, stdout=b"", stderr=b""
        )

        with patch(
            "kim_annotations.read_tag_response",
            return_value=(
                {
                    "File:FileType": "JPEG",
                    "File:Copy1:FileType": "PNG",
                },
                stamp, process,
            ),
        ):
            self.assertIsNone(
                backend.combined_format_observation(
                    "fixture.jpg", stamp
                )
            )

    def test_combined_reader_propagates_cancellation(self):
        from unittest.mock import patch
        from kim_process import ProcessCancelled
        import kim_health_inspection as backend

        with patch(
            "kim_annotations.read_tag_response",
            side_effect=ProcessCancelled,
        ):
            with self.assertRaises(ProcessCancelled):
                backend.combined_format_observation(
                    "fixture.jpg", (1, 2, 3, 4, 5, 1)
                )


class ImageHealthFilterModernizationTests(unittest.TestCase):
    def test_filter_set_filter_uses_supported_api_and_skips_noops(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QDialog

        app = QApplication.instance() or QApplication([])
        captured = {}

        def fake_exec(win):
            app.processEvents()
            win.timer.stop()
            if win.worker:
                win.worker.requestInterruption()
                win.worker.wait(2000)
            captured["has_begin_filter_change"] = hasattr(win.proxy, "beginFilterChange")
            rows = [
                {
                    "path": "/photos/alpha.jpg",
                    "extension": "jpg",
                    "suggested": "png",
                    "format": "JPEG",
                    "dimensions": "100x80",
                    "size": 2048,
                    "frames": 1,
                    "status": "mismatch",
                    "checks": {},
                },
                {
                    "path": "/photos/beta.jpg",
                    "extension": "jpg",
                    "suggested": "",
                    "format": "JPEG",
                    "dimensions": "100x80",
                    "size": 1024,
                    "frames": 1,
                    "status": "ok",
                    "checks": {},
                },
            ]
            win.model.clear()
            win.model.append(rows)
            win.model.statuses[0] = "mismatch"
            captured["filenames"] = list(win.model.filenames)
            captured["sizes_display"] = [
                win.model.data(win.model.index(r, 4), Qt.DisplayRole)
                for r in range(2)
            ]
            captured["sizes_sort"] = [
                win.model.data(win.model.index(r, 4), Qt.UserRole)
                for r in range(2)
            ]
            # Filtering via supported API
            calls = []
            orig_invalidate = win.proxy.invalidateFilter
            win.proxy.invalidateFilter = lambda: (calls.append("legacy"), orig_invalidate())
            win.proxy.set_filter("", "attention")
            captured["attention_rows"] = win.proxy.rowCount()
            win.proxy.set_filter("beta", "")
            captured["search_rows"] = win.proxy.rowCount()
            win.proxy.set_filter("beta", "")  # identical no-op
            win.proxy.set_filter("", "")
            captured["all_rows"] = win.proxy.rowCount()
            captured["legacy_calls"] = len(calls)
            return 0

        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / "a.jpg"
            fixture.write_bytes(b"x")
            with patch.object(QDialog, "exec", fake_exec):
                health.run_selection([str(fixture)])

        self.assertEqual(captured["filenames"], ["alpha.jpg", "beta.jpg"])
        self.assertEqual(captured["sizes_sort"], [2048, 1024])
        self.assertEqual(captured["attention_rows"], 1)
        self.assertEqual(captured["search_rows"], 1)
        self.assertEqual(captured["all_rows"], 2)
        if captured["has_begin_filter_change"]:
            self.assertEqual(captured["legacy_calls"], 0)
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
