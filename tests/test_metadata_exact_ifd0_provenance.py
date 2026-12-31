"""Focused F09 regression tests for exact-source IFD0 provenance JPEG edits."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from kim_metadata_editor import (
    Draft, FIELD_SPECS, new_destination, profile_batch_values,
)
from kim_metadata_execution_plan import (
    QUALIFIED_EXACT_EXIF_TAGS, _snapshot, build_execution_contract,
    compile_image_assignments, execute_approved_image,
)
from kim_metadata_reader import read_metadata
from kim_metadata_sources import (
    SOURCE_PRIORITY_DEFAULT, metadata_representations,
)

TARGETS = (
    ("ifd0_document_name", "IFD0:DocumentName", "Archive Plate 04", "Archive Plate 05"),
    ("ifd0_host_computer", "IFD0:HostComputer", "Workstation Alpha", "Workstation Beta"),
    ("ifd0_processing_software", "IFD0:ProcessingSoftware", "KIMng 6.0", "KIMng 6.1"),
)


class ExactIFD0ProvenanceTests(unittest.TestCase):
    def setUp(self):
        for tool in ("magick", "exiftool"):
            if not shutil.which(tool):
                self.skipTest(tool + " is required")
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = str(Path(self.temporary.name) / "source.jpg")
        subprocess.run(
            ["magick", "-size", "12x10", "xc:blue", self.path],
            check=True, capture_output=True,
        )

    def seed(self, *assignments):
        subprocess.run(
            ["exiftool", "-overwrite_original", *assignments, "--", self.path],
            check=True, capture_output=True,
        )

    def contract(self, spec, operation, value, consent=False):
        records = read_metadata([self.path])
        representations = metadata_representations(records[self.path], spec)
        target = (
            representations[0].target if representations
            else new_destination(self.path, spec)
        )
        return build_execution_contract(
            [self.path], records,
            {self.path: {spec.key: Draft(
                operation, value, target, authorize_new_target=consent,
            )}},
            (), (), {}, SOURCE_PRIORITY_DEFAULT,
        )

    def values(self, path, selector):
        record = read_metadata([str(path)])[str(path)]
        group, name = selector.split(":")
        return [
            entry.value for entry in record.entries
            if entry.name == name and group in entry.groups
        ]

    def test_registry_and_profile_loading(self):
        fields = []
        expected = {}
        for key, selector, initial, _ in TARGETS:
            self.assertIn(selector, QUALIFIED_EXACT_EXIF_TAGS)
            fields.append({"selector": selector, "value": initial})
            expected[key] = initial
        values, unspecified = profile_batch_values({
            "name": "Provenance", "description": "", "fields": fields,
        })
        self.assertEqual(unspecified, 0)
        self.assertEqual(values, expected)

    def test_create_fill_replace_clear_and_ascii_guard(self):
        for key, selector, initial, updated in TARGETS:
            with self.subTest(selector=selector):
                spec = next(s for s in FIELD_SPECS if s.key == key)
                # Fresh source per target so unrelated tags remain verified.
                self.seed("-IFD0:Artist=Keep Artist", "-XMP-dc:Creator=Keep XMP")

                # Missing target requires consent.
                blocked = self.contract(spec, "Replace", initial, consent=False)
                self.assertTrue(blocked.blocked)
                self.assertIn("authorization", blocked.images[0].changes[0].reason)

                # Non-ASCII value rejected.
                bad = self.contract(spec, "Replace", "Café", consent=True)
                self.assertTrue(bad.blocked)
                self.assertIn("ASCII", bad.images[0].changes[0].reason)

                # Create with consent preserves source and unrelated tags.
                create_plan = self.contract(spec, "Replace", initial, consent=True)
                self.assertFalse(create_plan.blocked)
                self.assertEqual(
                    ((selector, initial),),
                    compile_image_assignments(create_plan.images[0]),
                )
                before = _snapshot(self.path)
                execute_approved_image(create_plan, self.path, approved_seal=create_plan.seal)
                self.assertEqual(before, _snapshot(self.path))
                created = Path(create_plan.images[0].output.path)
                self.assertEqual(self.values(created, selector), [initial])
                self.assertEqual(self.values(created, "IFD0:Artist"), ["Keep Artist"])
                self.assertEqual(self.values(created, "XMP-dc:Creator"), [["Keep XMP"]])

                # Seed existing target, then test Fill empty, Replace, Clear.
                self.seed(f"-{selector}={initial}")
                fill_plan = self.contract(spec, "Fill empty", updated)
                with self.assertRaises(ValueError):
                    compile_image_assignments(fill_plan.images[0])

                rep_plan = self.contract(spec, "Replace", updated)
                self.assertFalse(rep_plan.blocked)
                execute_approved_image(rep_plan, self.path, approved_seal=rep_plan.seal)
                self.assertEqual(self.values(rep_plan.images[0].output.path, selector), [updated])

                clr_plan = self.contract(spec, "Clear", "")
                self.assertFalse(clr_plan.blocked)
                before = _snapshot(self.path)
                execute_approved_image(clr_plan, self.path, approved_seal=clr_plan.seal)
                self.assertEqual(before, _snapshot(self.path))
                self.assertEqual(self.values(clr_plan.images[0].output.path, selector), [])


if __name__ == "__main__":
    unittest.main()
