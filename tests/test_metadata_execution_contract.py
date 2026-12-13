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

    def test_validated_session_rejects_unauthorized_and_changed_contracts(self):
        from dataclasses import replace
        from kim_metadata_execution_plan import (
            open_execution_session, execute_approved_image,
        )

        plan = self.plan()
        session = open_execution_session(plan, approved_seal=plan.seal)
        self.assertEqual(session.image(self.path), plan.images[0])

        with self.assertRaisesRegex(ValueError, "approved"):
            open_execution_session(plan, approved_seal="incorrect")
        with self.assertRaisesRegex(ValueError, "approved"):
            open_execution_session(replace(plan, seal="changed"), approved_seal=plan.seal)
        with self.assertRaisesRegex(ValueError, "approved"):
            open_execution_session(
                replace(plan, images=(replace(plan.images[0], metadata_format="PNG"),)),
                approved_seal=plan.seal,
            )
        with self.assertRaisesRegex(ValueError, "approved"):
            execute_approved_image(session, self.path, approved_seal="incorrect")
        with self.assertRaisesRegex(ValueError, "approved"):
            session.image(str(self.root / "unknown.jpg"))

    def test_session_rejects_duplicate_blocked_and_malformed_entries(self):
        from dataclasses import replace
        from kim_metadata_execution_plan import (
            Change, ExecutionContract, _seal, open_execution_session,
        )

        plan = self.plan()

        def reseal(images):
            return ExecutionContract(images, _seal(images))

        duplicate = reseal(plan.images * 2)
        with self.assertRaisesRegex(ValueError, "Duplicate source"):
            open_execution_session(duplicate, approved_seal=duplicate.seal)

        other = replace(
            plan.images[0], source=str(self.root / "other.jpg"),
            identity=replace(plan.images[0].identity,
                             path=str(self.root / "other.jpg")),
        )
        duplicate_output = reseal((plan.images[0], other))
        with self.assertRaisesRegex(ValueError, "Duplicate output"):
            open_execution_session(
                duplicate_output, approved_seal=duplicate_output.seal,
            )

        blocked_image = replace(
            plan.images[0],
            changes=plan.images[0].changes + (
                Change("safety", "Image", "Block", "", None, "blocked"),
            ),
        )
        blocked = reseal((blocked_image,))
        with self.assertRaisesRegex(ValueError, "blocked"):
            open_execution_session(blocked, approved_seal=blocked.seal)

        malformed = reseal((replace(plan.images[0], identity=None),))
        with self.assertRaisesRegex(ValueError, "Malformed"):
            open_execution_session(malformed, approved_seal=malformed.seal)

    def test_session_rejects_mutable_nested_approved_values(self):
        from dataclasses import replace
        from kim_metadata_execution_plan import (
            ExecutionContract, _seal, open_execution_session,
        )

        plan = self.plan()
        original = plan.images[0].changes[0]
        mutable_changes = (
            replace(original, warnings=["reviewed warning"]),
            replace(original, assignment_value=["reviewed value"]),
            replace(original, target=replace(
                original.target, entry_keys=["reviewed key"],
            )),
        )

        for change in mutable_changes:
            with self.subTest(field=change):
                images = (replace(plan.images[0], changes=(change,)),)
                contract = ExecutionContract(images, _seal(images))
                with self.assertRaisesRegex(ValueError, "mutable"):
                    open_execution_session(
                        contract, approved_seal=contract.seal,
                    )

    def test_session_snapshot_and_lookup_do_not_repeat_contract_validation(self):
        from dataclasses import replace
        from unittest.mock import patch
        import kim_metadata_execution_plan as contracts

        class CountedSource(str):
            comparisons = 0

            def __eq__(self, other):
                type(self).comparisons += 1
                return super().__eq__(other)

            __hash__ = str.__hash__

        plan = self.plan()
        images = tuple(
            replace(plan.images[0], source=CountedSource(f"/synthetic/{index}.jpg"),
                    identity=replace(plan.images[0].identity,
                                     path=f"/synthetic/{index}.jpg"),
                    output=replace(plan.images[0].output,
                                   path=f"/synthetic/{index}-metadata.jpg"))
            for index in range(100)
        )
        contract = contracts.ExecutionContract(images, contracts._seal(images))
        with patch.object(contracts, "_seal", wraps=contracts._seal) as seal:
            session = contracts.open_execution_session(
                contract, approved_seal=contract.seal,
            )
            CountedSource.comparisons = 0
            for image in images:
                session.image(str(image.source))
            self.assertEqual(seal.call_count, 1)
            self.assertLessEqual(CountedSource.comparisons, len(images) * 2)

        original = session.image(images[0].source)
        object.__setattr__(images[0], "metadata_format", "PNG")
        object.__setattr__(original, "metadata_format", "PNG")
        self.assertEqual(session.image(images[0].source).metadata_format,
                         plan.images[0].metadata_format)

    def test_session_execution_revalidates_source_sidecars_and_publication(self):
        from unittest.mock import patch
        import kim_metadata_execution_plan as contracts

        plan = self.plan()
        session = contracts.open_execution_session(plan, approved_seal=plan.seal)
        output = Path(plan.images[0].output.path)
        with patch.object(contracts, "verify_image_contract",
                          wraps=contracts.verify_image_contract) as verify:
            self.assertTrue(contracts.execute_approved_image(
                session, self.path, approved_seal=plan.seal,
            ))
            self.assertGreaterEqual(verify.call_count, 2)
        self.assertTrue(output.is_file())

    def test_session_publishes_two_approved_images_with_one_seal_check(self):
        from unittest.mock import patch
        import kim_metadata_execution_plan as contracts

        second = self.root / "second.jpg"
        shutil.copyfile(self.image, second)
        second_path = str(second)
        title = next(spec for spec in FIELD_SPECS if spec.key == "title")
        drafts = {
            self.path: {"title": self.draft},
            second_path: {"title": Draft(
                "Replace", "Second title",
                new_destination(second_path, title),
                authorize_new_target=True,
            )},
        }
        plan = build_execution_contract(
            [self.path, second_path],
            read_metadata([self.path, second_path]),
            drafts, (), (), {}, SOURCE_PRIORITY_DEFAULT,
        )
        self.assertFalse(plan.blocked)
        originals = tuple(contracts._snapshot(path) for path in (self.path, second_path))

        with patch.object(contracts, "_seal", wraps=contracts._seal) as seal:
            session = contracts.open_execution_session(
                plan, approved_seal=plan.seal,
            )
            for image in plan.images:
                self.assertTrue(contracts.execute_approved_image(
                    session, image.source, approved_seal=plan.seal,
                ))
            self.assertEqual(seal.call_count, 1)

        self.assertTrue(all(Path(image.output.path).is_file() for image in plan.images))
        self.assertEqual(
            originals,
            tuple(contracts._snapshot(path) for path in (self.path, second_path)),
        )

    def test_direct_execution_keeps_unselected_no_output_image_eligible(self):
        from dataclasses import replace
        import kim_metadata_execution_plan as contracts

        selected = self.plan()
        other_path = str(self.root / "unchanged.jpg")
        unchanged = replace(
            selected.images[0], source=other_path,
            identity=replace(selected.images[0].identity, path=other_path),
            output=None, changes=(),
        )
        images = selected.images + (unchanged,)
        mixed = contracts.ExecutionContract(images, contracts._seal(images))

        self.assertTrue(contracts.execute_approved_image(
            mixed, self.path, approved_seal=mixed.seal,
        ))
        self.assertTrue(Path(selected.images[0].output.path).is_file())
        session = contracts.open_execution_session(
            mixed, approved_seal=mixed.seal,
        )
        with self.assertRaisesRegex(ValueError, "create-only"):
            contracts.execute_approved_image(
                session, other_path, approved_seal=mixed.seal,
            )

    def test_session_execution_rejects_late_collision_and_sidecar_change(self):
        from kim_metadata_execution_plan import (
            open_execution_session, execute_approved_image,
        )

        plan = self.plan()
        session = open_execution_session(plan, approved_seal=plan.seal)
        output = Path(plan.images[0].output.path)
        output.write_bytes(b"late collision")
        with self.assertRaisesRegex(ValueError, "occupied"):
            execute_approved_image(session, self.path, approved_seal=plan.seal)
        self.assertEqual(output.read_bytes(), b"late collision")

        output.unlink()
        self.image.with_suffix(".xmp").write_text("new sidecar")
        with self.assertRaisesRegex(ValueError, "Sidecar"):
            execute_approved_image(session, self.path, approved_seal=plan.seal)
        self.assertFalse(output.exists())

    def test_session_execution_rejects_changed_original(self):
        from kim_metadata_execution_plan import (
            open_execution_session, execute_approved_image,
        )

        plan = self.plan()
        session = open_execution_session(plan, approved_seal=plan.seal)
        self.image.write_bytes(self.image.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "Image changed"):
            execute_approved_image(session, self.path, approved_seal=plan.seal)
        self.assertFalse(Path(plan.images[0].output.path).exists())

    def test_session_execution_rejects_changed_sidecar_content(self):
        from kim_metadata_execution_plan import (
            open_execution_session, execute_approved_image,
        )

        sidecar = self.image.with_suffix(".xmp")
        sidecar.write_text("original sidecar")
        plan = self.plan()
        session = open_execution_session(plan, approved_seal=plan.seal)
        sidecar.write_text("changed sidecar")
        with self.assertRaisesRegex(ValueError, "Sidecar"):
            execute_approved_image(session, self.path, approved_seal=plan.seal)
        self.assertFalse(Path(plan.images[0].output.path).exists())

    def test_session_open_respects_cancellation(self):
        from kim_metadata_execution_plan import open_execution_session
        from kim_process import ProcessCancelled, inspection_context

        plan = self.plan()
        with inspection_context(cancelled=lambda: True):
            with self.assertRaises(ProcessCancelled):
                open_execution_session(plan, approved_seal=plan.seal)

    def test_session_open_failure_resolves_worker_and_reports_error(self):
        from dataclasses import replace
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        import kim_job
        from kim_metadata_workflow import run_metadata_worker
        from kim_metadata_execution_plan import open_execution_session
        from kim_process import inspection_context

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        approved = self.plan()
        altered = replace(approved, seal="altered")
        dialogs = []
        create_dialog = kim_job.create_job_progress_dialog

        def capture_dialog(*args, **kwargs):
            dialog = create_dialog(*args, **kwargs)
            dialogs.append(dialog)
            return dialog

        def work(*, cancelled, progress, finished):
            with inspection_context(cancelled=cancelled):
                open_execution_session(
                    altered, approved_seal=approved.seal,
                )
            self.fail("Invalid contract reached image execution")

        entries = [{"source": self.path, "target":
                    approved.images[0].output.path, "status": "change"}]
        with patch.object(kim_job, "create_job_progress_dialog",
                          side_effect=capture_dialog):
            results, error, active = run_metadata_worker(
                "Write metadata", {"entries": entries}, work,
            )

        self.assertEqual(results, [])
        self.assertIn("not approved", error)
        self.assertTrue(dialogs[0].finished_job)
        self.assertFalse(dialogs[0].isVisible())
        self.assertFalse(Path(entries[0]["target"]).exists())

        report = kim_job.build_batch_result(
            "Write metadata", [], [self.path], results,
            stopped=not error and bool(entries), error=error,
        )
        self.assertEqual(report["succeeded"], 0)
        self.assertEqual(report["unprocessed"], 1)
        self.assertEqual(kim_job.batch_result_heading(report),
                         "Write metadata failed")
        self.assertIn(error, report["groups"]["diagnostic"])
        with (
            patch.object(kim_job, "batch_result_dialog") as result_dialog,
            patch.object(kim_job, "perform_completion_actions"),
            patch.object(kim_job, "completion_preferences_or_default",
                         return_value=kim_job.CompletionPreferences()),
        ):
            kim_job.present_batch_completion(
                report, outputs=(), active=active, force_report=True,
            )
        result_dialog.assert_called_once()
        result_dialog.return_value.exec.assert_called_once()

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
