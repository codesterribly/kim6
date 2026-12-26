import copy
import tempfile
import unittest
from pathlib import Path
from kim_destination import target_snapshot
from kim_process import identity
from kim_location import location_execution_plan, approval_digest, verify_dependencies


class MixedReductionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        source = self.root / "ready.jpg"
        blocked = self.root / "blocked.jpg"
        source.write_bytes(b"ready")
        blocked.write_bytes(b"blocked")
        target = str(self.root / "result.jpg")
        self.plan = dict(
            operation="location", policy="create", total=2,
            config={"kind": "reduce", "grid": 1000}, dependencies=[],
            entries=[
                dict(source=str(source), identity=identity(str(source)),
                     status="change", target=target, publication="create",
                     destination=target_snapshot(target), args=[]),
                dict(source=str(blocked), identity=identity(str(blocked)),
                     status="error", error="Unsupported location store"),
            ],
        )
        self.freeze()

    def freeze(self):
        self.plan["approval_digest"] = approval_digest(self.plan)

    def test_subset_preserves_review_and_blocked_source(self):
        before = copy.deepcopy(self.plan)
        approved = location_execution_plan(self.plan)
        self.assertEqual(self.plan, before)
        self.assertEqual(approved["entries"], before["entries"][:1])
        self.assertEqual(approved["excluded_entries"], before["entries"][1:])
        verify_dependencies(approved)
        self.assertFalse(Path(approved["entries"][0]["target"]).exists())
        self.assertEqual(Path(before["entries"][1]["source"]).read_bytes(), b"blocked")

    def test_changed_review_rejected(self):
        self.plan["config"]["grid"] = 5000
        with self.assertRaises(ValueError):
            location_execution_plan(self.plan)

    def test_changed_source_rejected(self):
        Path(self.plan["entries"][0]["source"]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            location_execution_plan(self.plan)

    def test_late_collision_rejected(self):
        Path(self.plan["entries"][0]["target"]).write_bytes(b"occupied")
        with self.assertRaises(ValueError):
            location_execution_plan(self.plan)

    def test_excluded_source_protected(self):
        entry = self.plan["entries"][0]
        entry["target"] = self.plan["entries"][1]["source"]
        entry["destination"] = target_snapshot(entry["target"])
        self.freeze()
        with self.assertRaises(ValueError):
            location_execution_plan(self.plan)

    def test_duplicate_outputs_rejected(self):
        source = self.root / "other.jpg"
        source.write_bytes(b"other")
        entry = copy.deepcopy(self.plan["entries"][0])
        entry.update(source=str(source), identity=identity(str(source)))
        self.plan["entries"].append(entry)
        self.plan["total"] = 3
        self.freeze()
        with self.assertRaises(ValueError):
            location_execution_plan(self.plan)

    def test_all_blocked_rejected(self):
        self.plan["entries"] = self.plan["entries"][1:]
        self.freeze()
        with self.assertRaises(ValueError):
            location_execution_plan(self.plan)

    def test_overwrite_and_other_actions_remain_blocked(self):
        for policy, kind in (("overwrite", "reduce"), ("create", "apply")):
            self.plan["policy"] = policy
            self.plan["config"]["kind"] = kind
            self.freeze()
            with self.assertRaises(ValueError):
                location_execution_plan(self.plan)



class GoProPreservationTests(unittest.TestCase):
    def test_qualified_color_read_retains_pixel_and_profile_checks(self):
        from unittest.mock import patch
        import kim_metadata_execution as execution

        with patch.object(execution, "stage"), \
             patch.object(execution, "qualify_gopro_source", return_value={}), \
             patch.object(execution, "image_fingerprint", return_value=b"pixels"), \
             patch.object(execution, "color_profiles", return_value=[]) as profiles:
            execution.verify_preservation(
                "source", "output", b"pixels", [], opaque_gopro=True
            )
            profiles.assert_called_once_with("output", opaque_gopro=True)
            with self.assertRaises(ValueError):
                execution.verify_preservation(
                    "source", "output", b"different", [], opaque_gopro=True
                )
            profiles.return_value = ["changed ICC"]
            with self.assertRaises(ValueError):
                execution.verify_preservation(
                    "source", "output", b"pixels", [], opaque_gopro=True
                )

    def test_unqualified_gopro_structure_is_rejected(self):
        from unittest.mock import patch
        import kim_metadata_execution as execution

        for qualifications in ((None, {}), ({}, None)):
            with self.subTest(qualifications=qualifications), \
                 patch.object(execution, "stage"), \
                 patch.object(execution, "qualify_gopro_source",
                              side_effect=qualifications):
                with self.assertRaises(ValueError):
                    execution.verify_preservation(
                        "source", "output", b"pixels", [], opaque_gopro=True
                    )


class LocationPreservationBindingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        source = self.root / "signed.jpg"
        blocked = self.root / "blocked.jpg"
        source.write_bytes(b"signed")
        blocked.write_bytes(b"blocked")
        target = str(self.root / "result.jpg")
        self.plan = dict(
            operation="location",
            policy="create",
            total=2,
            config={"kind": "reduce", "grid": 1000},
            dependencies=[],
            entries=[
                dict(
                    source=str(source),
                    identity=identity(str(source)),
                    status="change",
                    target=target,
                    publication="create",
                    destination=target_snapshot(target),
                    args=[],
                    c2pa_removed=True,
                    warnings=["C2PA Content Credentials will be removed from the new image."],
                    preservation_class="Partial",
                ),
                dict(
                    source=str(blocked),
                    identity=identity(str(blocked)),
                    status="error",
                    error="Unsupported location store",
                    preservation_class="Blocked",
                ),
            ],
        )
        self.plan["approval_digest"] = approval_digest(self.plan)

    def test_partial_entry_remains_actionable_and_bound(self):
        approved = location_execution_plan(self.plan)
        self.assertEqual(len(approved["entries"]), 1)
        self.assertEqual(approved["entries"][0]["preservation_class"], "Partial")
        self.assertEqual(
            approved["entries"][0]["warnings"],
            ["C2PA Content Credentials will be removed from the new image."],
        )
        self.assertEqual(approved["excluded_entries"][0]["preservation_class"], "Blocked")
        verify_dependencies(approved)

    def test_disclosure_mutations_invalidate_approval(self):
        scenarios = {
            "clear_warnings_and_set_Ready": lambda e: e.update(warnings=[], preservation_class="Ready"),
            "remove_preservation_class": lambda e: e.pop("preservation_class", None),
            "remove_both_fields": lambda e: (e.pop("preservation_class", None), e.pop("warnings", None)),
            "substitute_warnings_keep_Partial": lambda e: e.update(warnings=["Substituted warning"], preservation_class="Partial"),
            "remove_c2pa_flag": lambda e: e.update(c2pa_removed=False),
        }
        for label, mutate in scenarios.items():
            with self.subTest(scenario=label):
                tampered = copy.deepcopy(self.plan)
                mutate(tampered["entries"][0])
                with self.assertRaisesRegex(ValueError, "Approved location configuration or plan changed"):
                    verify_dependencies(tampered)

    def test_recomputed_digest_rejects_inconsistent_preservation_class(self):
        for label, update in (
            ("ready_with_warnings", dict(preservation_class="Ready")),
            ("partial_without_warnings", dict(warnings=[], preservation_class="Partial")),
        ):
            with self.subTest(scenario=label):
                tampered = copy.deepcopy(self.plan)
                tampered["entries"][0].update(update)
                tampered["approval_digest"] = approval_digest(tampered)
                with self.assertRaisesRegex(ValueError, "preservation classification disagrees with disclosures"):
                    verify_dependencies(tampered)

    def test_gps_status_labels_and_tiles_classify_partial(self):
        import kim_location_dialog as dlg

        self.assertEqual(dlg._gps_entry_status_label({"status": "change", "warnings": []}), "Ready")
        self.assertEqual(dlg._gps_entry_status_label({"status": "change", "warnings": ["Notice"]}), "Partial")
        self.assertEqual(dlg._gps_entry_status_label({"status": "skip", "warnings": ["Notice"]}), "Unchanged")
        self.assertEqual(dlg._gps_entry_status_label({"status": "error", "error": "Fail"}), "Blocked")
