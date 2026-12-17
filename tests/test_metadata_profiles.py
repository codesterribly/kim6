import os
import hashlib
import subprocess
import tempfile
import unittest

from pathlib import Path

from kim_metadata_reader import (
    MetadataEntry, MetadataRecord, read_metadata,
)
from kim_metadata_profiles import (
    Rule, Profile, CompiledProfile, qualified_file_size,
    PASS, FAIL, MISSING, CONFLICT, UNKNOWN,
)
from kim_process import open_inspection_fd


def entry(name, value, group="XMP-dc", path="/tmp/image.jpg",
          language=None):
    return MetadataEntry(
        name,
        ("XMP", group),
        1,
        value,
        path,
        group + ":" + name,
        language,
    )


class MetadataProfileTests(unittest.TestCase):
    def evaluate(self, rule, entries=(), **kwargs):
        record = MetadataRecord(
            "/tmp/image.jpg", list(entries), **kwargs
        )
        compiled = CompiledProfile(
            Profile("Test", "", (rule,))
        )
        return compiled.evaluate(record).findings[0].status

    def test_required(self):
        rule = Rule("Creator", "Creator", "required")
        self.assertEqual(self.evaluate(rule), MISSING)
        self.assertEqual(
            self.evaluate(rule, [entry("Creator", "  ")]),
            MISSING,
        )
        self.assertEqual(
            self.evaluate(rule, [entry("Creator", ["Alice"])]),
            PASS,
        )

    def test_forbidden(self):
        rule = Rule("Creator", "Creator", "forbidden")
        self.assertEqual(self.evaluate(rule), PASS)
        self.assertEqual(
            self.evaluate(rule, [entry("Creator", "Alice")]),
            FAIL,
        )

    def test_failed_inspection_is_not_compliance(self):
        rule = Rule("Privacy", "GPSLatitude", "forbidden")
        self.assertEqual(
            self.evaluate(rule, error="Inspection failed"),
            UNKNOWN,
        )
        self.assertEqual(
            self.evaluate(rule, warnings=["Incomplete inspection"]),
            UNKNOWN,
        )

    def test_ancillary_warning_does_not_block_description(self):
        rule = Rule("Creator", "Creator", "required")

        self.assertEqual(
            self.evaluate(
                rule,
                [entry("Creator", "Alice")],
                warnings=["[minor] Unknown APP4 segment"],
            ),
            PASS,
        )

        self.assertEqual(
            self.evaluate(
                rule,
                warnings=["[minor] Unknown APP4 segment"],
            ),
            MISSING,
        )

    def test_ancillary_warning_does_not_prove_privacy(self):
        rule = Rule("Privacy", "GPSLatitude", "forbidden")

        self.assertEqual(
            self.evaluate(
                rule,
                warnings=["[minor] Unknown APP4 segment"],
            ),
            UNKNOWN,
        )

    def test_unknown_minor_warning_remains_uninspectable(self):
        rule = Rule("Creator", "Creator", "required")

        self.assertEqual(
            self.evaluate(
                rule,
                [entry("Creator", "Alice")],
                warnings=["[minor] Incomplete XMP data"],
            ),
            UNKNOWN,
        )

    def test_shared_diagnostic_recognition(self):
        from kim_metadata_reader import auxiliary_metadata_diagnostic
        from kim_health_findings import metadata_warning_severity

        cases = {
            "[minor] Unknown APP4 segment": "unknown_app_segment",
            "[minor] Unknown APP8 'PADDING' segment": "app8_padding",
            "[minor] Unrecognized MakerNotes": "opaque_makernotes",
            "[minor] Possibly incorrect maker notes offsets (fix by -456?)":
                "makernotes_offsets",
        }

        for message, expected in cases.items():
            self.assertEqual(
                auxiliary_metadata_diagnostic(message), expected
            )

        self.assertEqual(
            metadata_warning_severity("[minor] Unknown APP4 segment"),
            "advisory",
        )

        self.assertIsNone(
            auxiliary_metadata_diagnostic(
                "[minor] Incomplete XMP data"
            )
        )

    def test_dji_padding_warning(self):
        warnings = [
            "[minor] Possibly incorrect maker notes offsets (fix by -456?)",
            "[minor] Unknown APP8 'PADDING' segment",
        ]

        self.assertEqual(
            self.evaluate(
                Rule("Creator", "Creator", "required"),
                [entry("Creator", "Alice")],
                warnings=warnings,
            ),
            PASS,
        )

        self.assertEqual(
            self.evaluate(
                Rule("Creator", "Creator", "required"),
                warnings=warnings,
            ),
            MISSING,
        )

        self.assertEqual(
            self.evaluate(
                Rule("Privacy", "GPSLatitude", "forbidden"),
                warnings=warnings,
            ),
            UNKNOWN,
        )

    def test_shared_spreadsheet_safety(self):
        from kim_metadata_reader import spreadsheet_safe

        for value in ("=1+1", "+1", "-1", "@SUM(A1)", "  =1"):
            self.assertEqual(spreadsheet_safe(value), "'" + value)

        self.assertEqual(spreadsheet_safe("Normal title"), "Normal title")

    def test_conflicting_representations(self):
        rule = Rule("Creator", "Creator", "consistent")
        self.assertEqual(
            self.evaluate(rule, [
                entry("Creator", "Alice"),
                entry("Creator", "Bob", path="/tmp/image.xmp"),
            ]),
            CONFLICT,
        )

    def test_source_targeting(self):
        rule = Rule(
            "Creator", "Creator", "required",
            source="Embedded XMP",
        )

        self.assertEqual(
            self.evaluate(rule, [
                entry("Creator", "Alice", path="/tmp/image.xmp"),
            ]),
            MISSING,
        )

        self.assertEqual(
            self.evaluate(rule, [entry("Creator", "Alice")]),
            PASS,
        )

    def test_language_targeting(self):
        rule = Rule(
            "Title", "Title", "required",
            language="fr",
        )

        self.assertEqual(
            self.evaluate(rule, [
                entry("Title", "English", language="en"),
            ]),
            MISSING,
        )

        self.assertEqual(
            self.evaluate(rule, [
                entry("Title", "French", language="fr"),
            ]),
            PASS,
        )

    def test_values(self):
        self.assertEqual(
            self.evaluate(
                Rule("Creator", "Creator", "equals", "Alice"),
                [entry("Creator", "Alice")],
            ),
            PASS,
        )

        self.assertEqual(
            self.evaluate(
                Rule("Creator", "Creator", "allowed", ("Alice", "Bob")),
                [entry("Creator", "Charlie")],
            ),
            FAIL,
        )

    def test_numeric_range(self):
        rule = Rule("Width", "ImageWidth", "range", (100, 1000))
        self.assertEqual(
            self.evaluate(rule, [entry("ImageWidth", 500)]),
            PASS,
        )
        self.assertEqual(
            self.evaluate(rule, [entry("ImageWidth", 50)]),
            FAIL,
        )
        self.assertEqual(
            self.evaluate(rule, [entry("ImageWidth", "unknown")]),
            UNKNOWN,
        )

    def test_invalid_profile_rejected(self):
        with self.assertRaises(ValueError):
            CompiledProfile(Profile(
                "Invalid", "",
                (Rule("Bad", "-overwrite_original", "required"),),
            ))

    def test_file_size_rejects_stale_source_identity(self):
        from kim_metadata_reader import _source_identity

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "image.jpg"
            path.write_bytes(b"original")

            record = MetadataRecord(
                str(path),
                identities={
                    str(path): _source_identity(path.lstat())
                },
            )

            self.assertEqual(qualified_file_size(record), 8)

            replacement = path.with_suffix(".replacement")
            replacement.write_bytes(b"modified")
            os.replace(replacement, path)

            self.assertIsNone(qualified_file_size(record))

    def test_actual_metadata_and_source_integrity(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "profile.jpg"

            subprocess.run([
                "magick", "-size", "127x83",
                "gradient:red-blue", str(path),
            ], check=True, capture_output=True)

            subprocess.run([
                "exiftool", "-overwrite_original",
                "-XMP-dc:Creator=KIMng Test",
                str(path),
            ], check=True, capture_output=True)

            os.utime(path, ns=(10**18, 15 * 10**17))

            def signature():
                info = path.stat()

                with os.fdopen(
                    open_inspection_fd(path), "rb"
                ) as stream:
                    digest = hashlib.file_digest(
                        stream, "sha256"
                    ).hexdigest()

                return (
                    digest, info.st_size, info.st_atime_ns,
                    info.st_mtime_ns, info.st_ctime_ns,
                )

            before = signature()

            record = read_metadata(
                [str(path)], numeric=True
            )[str(path)]

            self.assertFalse(record.error, record.error)
            self.assertFalse(record.warnings, record.warnings)

            profile = CompiledProfile(Profile(
                "Real image", "",
                (
                    Rule("Creator", "Creator", "required"),
                    Rule("Size", "@size", "range", (1, 1000000)),
                ),
            ))

            size = qualified_file_size(record)
            self.assertEqual(size, path.stat().st_size)

            result = profile.evaluate(record, file_size=size)
            self.assertEqual(result.status, PASS, result.findings)
            self.assertEqual(signature(), before)



class UnifiedMetadataProfileTests(unittest.TestCase):

    def profile(self):
        return {
            "name": "My publication identity",
            "description": "Example",
            "fields": [
                {"selector": "Creator", "value": "Alice"},
                {"selector": "Title", "value": None},
            ],
        }

    def test_operation_independent_document(self):
        from kim_metadata_profiles import (
            default_metadata_profile_document,
            encode_metadata_profile_document,
            decode_metadata_profile_document,
            available_metadata_profiles,
        )

        document = default_metadata_profile_document()
        document["profiles"].append(self.profile())

        self.assertEqual(set(document), {"schema", "profiles"})
        self.assertEqual(
            decode_metadata_profile_document(
                encode_metadata_profile_document(document)
            ),
            document,
        )
        self.assertEqual(
            len(available_metadata_profiles(document)), 9
        )

    def test_same_profile_supports_different_audit_operations(self):
        from kim_metadata_profiles import metadata_profile_audit

        profile = self.profile()

        values = metadata_profile_audit(
            profile, "Check fields and values"
        )

        populated = metadata_profile_audit(
            profile, "Check populated"
        )

        absence = metadata_profile_audit(
            profile, "Check absence"
        )

        self.assertEqual(
            [rule.operator for rule in values.rules],
            ["equals", "required"],
        )
        self.assertEqual(
            [rule.operator for rule in populated.rules],
            ["required", "required"],
        )
        self.assertEqual(
            [rule.operator for rule in absence.rules],
            ["forbidden", "forbidden"],
        )
        self.assertEqual(values.rules[0].expected, "Alice")
        self.assertEqual(profile, self.profile())

    def test_superseded_profile_contract_rejected(self):
        from kim_metadata_profiles import (
            validate_metadata_profile_document,
            default_metadata_profile_document,
            validate_metadata_profile,
        )

        document = default_metadata_profile_document()
        document["defaults"] = {"privacy": None}

        with self.assertRaises(ValueError):
            validate_metadata_profile_document(document)

        profile = self.profile()
        profile["fields"][0]["mode"] = "value"

        with self.assertRaises(ValueError):
            validate_metadata_profile(profile)

    def test_all_builtins_use_individual_fields(self):
        from kim_metadata_profiles import (
            builtin_metadata_profiles,
            metadata_profile_audit,
        )

        profiles = builtin_metadata_profiles()

        self.assertEqual(len(profiles), 8)

        for profile in profiles:
            self.assertTrue(profile["fields"])

            for field in profile["fields"]:
                self.assertEqual(set(field), {"selector", "value"})
                self.assertFalse(
                    field["selector"].startswith("category:")
                )
                self.assertIsNone(field["value"])

            metadata_profile_audit(profile, "Check absence")

    def test_empty_profile_rejected_for_audit(self):
        from kim_metadata_profiles import metadata_profile_audit

        with self.assertRaises(ValueError):
            metadata_profile_audit({
                "name": "Empty",
                "description": "",
                "fields": [],
            }, "Check populated")



class MetadataProfileDisplayTests(unittest.TestCase):

    def test_display_uses_actual_metadata_without_modifying_pins(self):
        from PySide6.QtCore import QSettings
        from kim_metadata_sources import OverviewPreferences

        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(
                str(Path(directory) / "overview.ini"),
                QSettings.IniFormat,
            )

            preferences = OverviewPreferences(settings)

            original = list(preferences.fields)
            original_setting = settings.value(preferences.KEY)

            profile = {
                "name": "Display test",
                "description": "",
                "fields": [
                    {"selector": "Creator", "value": "Expected creator"},
                ],
            }

            preferences.set_display_profile(profile)

            self.assertTrue(preferences.displaying_profile)
            self.assertEqual(
                [field.selector for field in preferences.display_fields],
                ["Creator"],
            )

            record = MetadataRecord(
                "/tmp/image.jpg",
                [
                    entry("Creator", "Actual creator"),
                    entry("Title", "Not in this profile"),
                ],
            )

            displayed = preferences.select_record(record)

            self.assertEqual(len(displayed.entries), 1)
            self.assertEqual(
                displayed.entries[0].value, "Actual creator"
            )

            preferences.reload()

            self.assertTrue(preferences.displaying_profile)
            self.assertEqual(preferences.fields, original)

            preferences.set_display_profile(None)

            self.assertFalse(preferences.displaying_profile)
            self.assertEqual(preferences.display_fields, original)
            self.assertEqual(
                settings.value(preferences.KEY), original_setting
            )


if __name__ == "__main__":
    unittest.main()
