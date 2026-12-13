"""Focused M1 tests. Never publish metadata or create image outputs."""
import dataclasses
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(
    0,
    os.environ.get(
        "KIMNG_TEST_RUNTIME", str(ROOT / "src/bin")
    ),
)

from kim_metadata_editor import (
    Draft, FIELD_SPECS, MetadataEditor, new_destination,
)
from kim_metadata_execution_plan import (
    build_execution_contract, verify_execution_contract,
)
from kim_metadata_reader import read_metadata
from kim_metadata_sources import SOURCE_PRIORITY_DEFAULT
from kim_location import build_manual_proposal


class MetadataExecutionContractTests(unittest.TestCase):
    def setUp(self):
        if not shutil.which("magick"):
            self.skipTest("ImageMagick required for disposable images")

        self.directory = tempfile.TemporaryDirectory(prefix="kimng-m1-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.image = self.root / "camera.jpg"

        subprocess.run(
            ["magick", "-size", "12x10", "xc:blue", str(self.image)],
            check=True, stdout=subprocess.DEVNULL,
        )
        self.path = str(self.image)
        self.records = read_metadata([self.path])

        title = next(
            spec for spec in FIELD_SPECS if spec.key == "title"
        )
        target = new_destination(self.path, title)
        self.draft = Draft(
            "Replace", "A test title", target,
            authorize_new_target=True,
        )

    def plan(self, draft=None, source_drafts=()):
        drafts = {
            self.path: {
                "title": self.draft if draft is None else draft,
            }
        }
        return build_execution_contract(
            [self.path], self.records, drafts, (),
            source_drafts, {}, SOURCE_PRIORITY_DEFAULT,
        )

    def test_editor_has_lazy_contract_entry_point(self):
        self.assertTrue(
            callable(MetadataEditor.snapshot_execution_contract)
        )

    def test_frozen_target_and_no_publication(self):
        before = self.image.stat()
        existing = set(self.root.iterdir())

        plan = self.plan()

        self.assertFalse(plan.blocked)
        self.assertFalse(plan.publication_authorized)
        self.assertEqual(1, plan.schema_version)
        self.assertEqual(
            "XMP-dc:Title",
            plan.images[0].changes[0].target.qualified_tag,
        )
        self.assertEqual(
            "x-default",
            plan.images[0].changes[0].target.language,
        )
        self.assertFalse(Path(plan.images[0].output.path).exists())
        self.assertEqual(existing, set(self.root.iterdir()))

        after = self.image.stat()
        self.assertEqual(
            (
                before.st_size, before.st_atime_ns,
                before.st_mtime_ns, before.st_ctime_ns,
            ),
            (
                after.st_size, after.st_atime_ns,
                after.st_mtime_ns, after.st_ctime_ns,
            ),
        )

        verify_execution_contract(plan)

        with self.assertRaises(dataclasses.FrozenInstanceError):
            plan.images[0].source = "changed"

    def test_typed_scalar_value(self):
        change = self.plan().images[0].changes[0]
        self.assertEqual(
            "A test title", change.assignment_value
        )

    def test_typed_list_value(self):
        spec = next(
            field for field in FIELD_SPECS
            if field.key == "keywords"
        )
        draft = Draft(
            "Replace keywords", "first\nsecond",
            new_destination(self.path, spec),
            authorize_new_target=True,
        )
        plan = build_execution_contract(
            [self.path], self.records,
            {self.path: {"keywords": draft}},
            (), (), {}, SOURCE_PRIORITY_DEFAULT,
        )
        self.assertFalse(plan.blocked)
        self.assertEqual(
            ("first", "second"),
            plan.images[0].changes[0].assignment_value,
        )
        self.assertFalse(plan.publication_authorized)

    def test_approved_create_only_publication(self):
        from kim_metadata_execution_plan import (
            execute_approved_image, _snapshot,
        )
        from kim_metadata_reader import embedded_fields

        plan = self.plan()
        before = _snapshot(self.image)
        output = Path(plan.images[0].output.path)

        self.assertFalse(output.exists())

        self.assertTrue(execute_approved_image(
            plan, self.path, approved_seal=plan.seal,
        ))

        self.assertTrue(output.is_file())
        self.assertEqual(before, _snapshot(self.image))

        values = embedded_fields(
            output, ["-XMP-dc:Title"],
        )

        self.assertIn(
            ("XMP-dc:Title", "A test title"),
            values,
        )

    def test_publication_requires_matching_seal(self):
        from kim_metadata_execution_plan import execute_approved_image

        plan = self.plan()

        with self.assertRaisesRegex(ValueError, "approved"):
            execute_approved_image(
                plan, self.path, approved_seal="incorrect",
            )

        self.assertFalse(Path(plan.images[0].output.path).exists())

    def test_publication_preserves_late_collision(self):
        from kim_metadata_execution_plan import execute_approved_image

        plan = self.plan()
        output = Path(plan.images[0].output.path)
        output.write_bytes(b"existing file")

        with self.assertRaisesRegex(ValueError, "occupied"):
            execute_approved_image(
                plan, self.path, approved_seal=plan.seal,
            )

        self.assertEqual(b"existing file", output.read_bytes())

    def test_publication_rejects_new_sidecar(self):
        from kim_metadata_execution_plan import execute_approved_image

        plan = self.plan()
        self.image.with_suffix(".xmp").write_text(
            '<x:xmpmeta xmlns:x="adobe:ns:meta/"/>'
        )

        with self.assertRaisesRegex(ValueError, "Sidecar"):
            execute_approved_image(
                plan, self.path, approved_seal=plan.seal,
            )

        self.assertFalse(Path(plan.images[0].output.path).exists())

    def test_failed_verification_never_publishes(self):
        from unittest.mock import patch
        from kim_metadata_execution_plan import (
            execute_approved_image, _snapshot,
        )

        plan = self.plan()
        before = _snapshot(self.image)

        with patch(
            "kim_metadata_execution.verify_metadata_edit",
            side_effect=ValueError("Injected verification failure"),
        ):
            with self.assertRaisesRegex(
                ValueError, "Injected verification failure",
            ):
                execute_approved_image(
                    plan, self.path, approved_seal=plan.seal,
                )

        self.assertFalse(Path(plan.images[0].output.path).exists())
        self.assertEqual(before, _snapshot(self.image))
        self.assertFalse(list(self.root.glob(".kimng-stage.*")))

    def test_editor_review_can_approve_qualified_image(self):
        from kim_metadata_execution_plan import (
            qualify_editor_review,
            approved_editor_subset,
            editor_review_rows,
        )

        plan = qualify_editor_review(self.plan())
        approved = approved_editor_subset(plan)
        rows = editor_review_rows(plan, self.records)

        self.assertFalse(approved.blocked)
        self.assertEqual(1, len(approved.images))
        self.assertEqual(plan.seal, approved.seal)
        self.assertEqual(
            plan.images[0].output.path,
            rows[0]["result"],
        )
        self.assertEqual("A test title", rows[0]["after"])

    def test_editor_review_allocates_occupied_filename(self):
        first = self.plan()
        occupied = Path(first.images[0].output.path)
        occupied.write_bytes(b"existing derivative")

        second = self.plan()

        self.assertFalse(second.blocked)
        self.assertNotEqual(
            first.images[0].output.path,
            second.images[0].output.path,
        )
        self.assertEqual(
            b"existing derivative", occupied.read_bytes(),
        )

    def test_editor_review_requires_blocked_exclusion(self):
        from kim_metadata_execution_plan import (
            qualify_editor_review,
            approved_editor_subset,
        )

        plan = qualify_editor_review(
            self.plan(draft=Draft("Replace", "Test", None))
        )

        with self.assertRaisesRegex(ValueError, "exclude"):
            approved_editor_subset(plan)

        with self.assertRaisesRegex(ValueError, "No qualified"):
            approved_editor_subset(
                plan, exclude_blocked=True,
            )

    def test_late_output_collision_is_blocked(self):
        plan = self.plan()
        Path(plan.images[0].output.path).write_text("occupied")

        with self.assertRaisesRegex(ValueError, "occupied"):
            verify_execution_contract(plan)

    def test_new_sidecar_blocks_stale_plan(self):
        plan = self.plan()
        self.image.with_suffix(".xmp").write_text(
            '<x:xmpmeta xmlns:x="adobe:ns:meta/"/>'
        )

        with self.assertRaisesRegex(ValueError, "Sidecar"):
            verify_execution_contract(plan)

    def test_changed_sidecar_blocks_stale_plan(self):
        sidecar = self.image.with_suffix(".xmp")
        sidecar.write_text(
            '<x:xmpmeta xmlns:x="adobe:ns:meta/"/>'
        )
        plan = self.plan()
        sidecar.write_text(
            '<x:xmpmeta xmlns:x="adobe:ns:meta/">changed</x:xmpmeta>'
        )

        with self.assertRaisesRegex(ValueError, "Sidecar"):
            verify_execution_contract(plan)

    def test_replaced_image_blocks_stale_plan(self):
        plan = self.plan()
        replacement = self.root / "replacement.jpg"
        shutil.copyfile(self.image, replacement)
        os.replace(replacement, self.image)

        with self.assertRaisesRegex(ValueError, "Image changed"):
            verify_execution_contract(plan)

    def test_unqualified_target_is_blocked(self):
        plan = self.plan(draft=Draft("Replace", "Test", None))

        self.assertTrue(plan.blocked)
        self.assertIn(
            "qualified", plan.images[0].changes[0].reason
        )

    def test_unqualified_sync_cannot_be_compiled(self):
        draft = dataclasses.replace(self.draft, sync=True)
        plan = self.plan(draft=draft)

        self.assertTrue(plan.blocked)
        self.assertIn(
            "synchronization",
            plan.images[0].changes[0].reason,
        )

    def test_duplicate_target_is_blocked(self):
        plan = self.plan(
            source_drafts=[(self.path, "title", self.draft)]
        )
        self.assertTrue(plan.blocked)
        self.assertEqual(
            2,
            sum(
                change.status == "blocked"
                for change in plan.images[0].changes
            ),
        )

    def test_gps_only_png_contract(self):
        png = self.root / "no-gps.png"
        subprocess.run(
            ["magick", "-size", "12x10", "xc:blue", str(png)],
            check=True, stdout=subprocess.DEVNULL,
        )
        proposal = build_manual_proposal(
            str(png),
            {
                "method": "manual",
                "latitude": "42.1",
                "longitude": "-71.2",
            },
        )
        self.assertEqual(
            "valid", proposal["status"], proposal.get("blocked")
        )

        plan = build_execution_contract(
            [str(png)], {}, {}, (), (),
            {str(png): proposal}, SOURCE_PRIORITY_DEFAULT,
        )
        self.assertEqual(
            "valid", plan.images[0].changes[0].status
        )
        self.assertFalse(plan.blocked)
        self.assertFalse(plan.publication_authorized)
        self.assertFalse(Path(plan.images[0].output.path).exists())

        verify_execution_contract(plan)


if __name__ == "__main__":
    unittest.main()
