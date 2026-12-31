"""Focused F09 regression tests for exact-source IFD0:Software JPEG edits."""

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


class ExactSoftwareTests(unittest.TestCase):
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
        self.spec = next(s for s in FIELD_SPECS if s.key == "ifd0_software")

    def seed(self, *assignments):
        subprocess.run(
            ["exiftool", "-overwrite_original", *assignments, "--", self.path],
            check=True, capture_output=True,
        )

    def contract(self, operation="Replace", value="KIMng Delivery 1.0", consent=False):
        records = read_metadata([self.path])
        representations = metadata_representations(records[self.path], self.spec)
        target = (
            representations[0].target if representations
            else new_destination(self.path, self.spec)
        )
        return build_execution_contract(
            [self.path], records,
            {self.path: {self.spec.key: Draft(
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

    def test_authoritative_registry_includes_software(self):
        self.assertIn("IFD0:Software", QUALIFIED_EXACT_EXIF_TAGS)
        self.assertEqual(
            QUALIFIED_EXACT_EXIF_TAGS[:4],
            ("IFD0:Artist", "IFD0:Copyright", "IFD0:ImageDescription", "IFD0:Software"),
        )

    def test_profile_selector_loads_ifd0_software(self):
        values, unspecified = profile_batch_values({
            "name": "Delivery", "description": "",
            "fields": [
                {"selector": "IFD0:Software", "value": "KIMng Delivery 1.0"},
            ],
        })
        self.assertEqual(unspecified, 0)
        self.assertEqual({"ifd0_software": "KIMng Delivery 1.0"}, values)

    def test_missing_target_requires_consent(self):
        plan = self.contract()
        self.assertTrue(plan.blocked)
        self.assertIn("authorization", plan.images[0].changes[0].reason)

    def test_create_exact_software_preserves_source_and_untargeted_tags(self):
        self.seed("-IFD0:Artist=Original Artist", "-XMP-dc:Creator=XMP Creator")
        plan = self.contract(consent=True)
        self.assertFalse(plan.blocked)
        self.assertEqual(
            (("IFD0:Software", "KIMng Delivery 1.0"),),
            compile_image_assignments(plan.images[0]),
        )
        before = _snapshot(self.path)
        execute_approved_image(plan, self.path, approved_seal=plan.seal)
        self.assertEqual(before, _snapshot(self.path))
        output = Path(plan.images[0].output.path)
        self.assertEqual(self.values(output, "IFD0:Software"), ["KIMng Delivery 1.0"])
        self.assertEqual(self.values(output, "IFD0:Artist"), ["Original Artist"])
        self.assertEqual(self.values(output, "XMP-dc:Creator"), [["XMP Creator"]])

    def test_fill_empty_replace_and_clear_exact_software(self):
        self.seed("-IFD0:Software=Old Tool")
        # Fill empty must leave existing value untouched.
        fill_plan = self.contract(operation="Fill empty", value="New Tool")
        with self.assertRaises(ValueError):
            compile_image_assignments(fill_plan.images[0])
        # Replace updates only IFD0:Software.
        rep_plan = self.contract(operation="Replace", value="New Tool 2.0")
        self.assertFalse(rep_plan.blocked)
        execute_approved_image(rep_plan, self.path, approved_seal=rep_plan.seal)
        self.assertEqual(
            self.values(rep_plan.images[0].output.path, "IFD0:Software"),
            ["New Tool 2.0"],
        )
        # Clear removes IFD0:Software without affecting original.
        clr_plan = self.contract(operation="Clear", value="")
        self.assertFalse(clr_plan.blocked)
        before = _snapshot(self.path)
        execute_approved_image(clr_plan, self.path, approved_seal=clr_plan.seal)
        self.assertEqual(before, _snapshot(self.path))
        self.assertEqual(
            self.values(clr_plan.images[0].output.path, "IFD0:Software"),
            [],
        )

    def test_non_ascii_rejected(self):
        plan = self.contract(value="Café Editor", consent=True)
        self.assertTrue(plan.blocked)
        self.assertIn("ASCII", plan.images[0].changes[0].reason)


if __name__ == "__main__":
    unittest.main()
