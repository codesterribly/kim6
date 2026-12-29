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
            profiles.assert_called_once_with("output", opaque_gopro=True, opaque_dji=False)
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


class SamsungMccRemovalTests(unittest.TestCase):
    FIXTURE_DIR = Path("/home/coolian/tmp/picexamples")

    def test_samsung_mcc_flag_is_bound_to_approval_digest(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        src = root / "samsung.jpg"
        src.write_bytes(b"data")
        target = str(root / "out.jpg")
        plan = dict(
            operation="location",
            policy="create",
            total=1,
            config={"kind": "reduce", "grid": 1000},
            dependencies=[],
            entries=[
                dict(
                    source=str(src),
                    identity=identity(str(src)),
                    status="change",
                    target=target,
                    publication="create",
                    destination=target_snapshot(target),
                    args=[],
                    samsung_mcc_removed=True,
                    warnings=["Samsung carrier country code (MCC_Data, 0x0AA1) will be removed."],
                    preservation_class="Partial",
                ),
            ],
        )
        plan["approval_digest"] = approval_digest(plan)
        verify_dependencies(plan)

        tampered = copy.deepcopy(plan)
        tampered["entries"][0]["samsung_mcc_removed"] = False
        with self.assertRaisesRegex(ValueError, "Approved location configuration or plan changed"):
            verify_dependencies(tampered)

    def test_descriptive_sef_without_mcc_rejects_unqualified_layouts(self):
        import kim_samsung_sef as sef

        with self.assertRaises(sef.SEFError):
            sef.descriptive_sef_without_mcc(b"\xff\xd8\xff\xd9invalid", jpeg_end=4)

        with self.assertRaises(sef.SEFError):
            sef.descriptive_sef_suffix(
                b"\xff\xd8\xff\xd9" + b"\x00" * 104 + (96).to_bytes(4, "little") + b"SEFT",
                jpeg_end=4,
                allow_mcc_removed=True,
            )

    def test_real_samsung_fixtures_reduce_removes_mcc_and_apply_preserves_sef(self):
        import json
        import shutil
        import subprocess
        import kim_jpeg_gainmap as kjg
        import kim_location as kl
        import kim_samsung_sef as sef

        fixtures = ("20250712_162247.jpg", "20250822_110600.jpg")
        if not all((self.FIXTURE_DIR / name).exists() for name in fixtures):
            self.skipTest("Samsung camera fixtures not present")

        for name in fixtures:
            with self.subTest(fixture=name), tempfile.TemporaryDirectory() as tmp:
                dst = Path(tmp) / name
                shutil.copy2(self.FIXTURE_DIR / name, dst)
                before_id = identity(str(dst))
                before_bytes_sha = kjg.digest(kjg.protected_read(str(dst)))

                plan = kl.build_plan("reduce", "create", [str(dst)], {"kind": "reduce", "grid": 1000})
                entry = plan["entries"][0]
                self.assertEqual(entry["status"], "change")
                self.assertEqual(entry["preservation_class"], "Partial")
                self.assertTrue(entry.get("samsung_mcc_removed"))
                self.assertTrue(any("MCC_Data" in w for w in entry["warnings"]))

                kl.execute_location(
                    plan,
                    cancelled=lambda: False,
                    progress=lambda *a: None,
                    finished=lambda *a: None,
                )

                out_path = Path(entry["target"])
                self.assertTrue(out_path.exists())
                out_data = kjg.protected_read(str(out_path))
                out_end, _ = kjg.scan(out_data)
                suffix = sef.descriptive_sef_suffix(
                    out_data, jpeg_end=out_end, allow_mcc_removed=True
                )
                self.assertEqual(len(suffix), 112)
                inv = sef.inspect_sef(out_data, jpeg_end=out_end)
                self.assertEqual(
                    {(c.tag, c.name) for c in inv.components},
                    {(0x0A01, "Image_UTC_Data"), (0x0C61, "Camera_Capture_Mode_Info")},
                )
                with self.assertRaises(sef.SEFError):
                    sef.descriptive_sef_suffix(out_data, jpeg_end=out_end)

                et = json.loads(subprocess.check_output(
                    ["exiftool", "-j", "-G1:4", "-a", "-Samsung:all", "-Warning", "-Error", str(out_path)],
                    timeout=10,
                ))[0]
                self.assertNotIn("Samsung:MCCData", et)
                self.assertIn("Samsung:TimeStamp", et)
                self.assertNotIn("Warning", et)
                self.assertNotIn("Error", et)

                # Original untouched.
                self.assertEqual(identity(str(dst)), before_id)
                self.assertEqual(kjg.digest(kjg.protected_read(str(dst))), before_bytes_sha)

                # GPS apply keeps 143 B SEF intact without flagging MCC removal.
                apply_plan = kl.build_plan(
                    "apply", "create", [str(dst)],
                    {"kind": "apply", "method": "manual", "latitude": "37.7749", "longitude": "-122.4194"},
                )
                ae = apply_plan["entries"][0]
                self.assertEqual(ae["status"], "change")
                self.assertEqual(ae["preservation_class"], "Ready")
                self.assertFalse(ae.get("samsung_mcc_removed"))

    def test_samsung_gps_apply_preserves_full_attributes_and_accepts_reduced_112b_sef(self):
        import json
        import os
        import shutil
        import subprocess
        import kim_jpeg_gainmap as kjg
        import kim_location as kl
        import kim_samsung_sef as sef

        fixtures = ("20250712_162247.jpg", "20250822_110600.jpg")
        if not all((self.FIXTURE_DIR / name).exists() for name in fixtures):
            self.skipTest("Samsung camera fixtures not present")

        def full_stat(path: Path):
            st = path.lstat()
            return (
                st.st_ino,
                st.st_size,
                st.st_atime_ns,
                st.st_mtime_ns,
                st.st_ctime_ns,
                kjg.digest(kjg.protected_read(str(path))),
            )

        for name in fixtures:
            with self.subTest(fixture=name), tempfile.TemporaryDirectory() as tmp:
                dst = Path(tmp) / name
                shutil.copyfile(self.FIXTURE_DIR / name, dst)
                st = dst.stat()
                # Force old atime so any non-O_NOATIME read under relatime bumps it.
                os.utime(dst, ns=(st.st_mtime_ns - 86_400_000_000_000, st.st_mtime_ns))
                before = full_stat(dst)

                # 1. GPS Apply on original 143 B Samsung JPEG retains MCCData and preserves source attributes.
                apply_plan = kl.build_plan(
                    "apply", "create", [str(dst)],
                    {"kind": "apply", "method": "manual", "latitude": "37.7749", "longitude": "-122.4194"},
                )
                self.assertEqual(apply_plan["entries"][0]["status"], "change")
                self.assertEqual(apply_plan["entries"][0]["preservation_class"], "Ready")
                kl.execute_location(
                    apply_plan,
                    cancelled=lambda: False,
                    progress=lambda *a: None,
                    finished=lambda *a: None,
                )
                apply_out = Path(apply_plan["entries"][0]["target"])
                self.assertTrue(apply_out.exists())
                apply_data = kjg.protected_read(str(apply_out))
                apply_end, _ = kjg.scan(apply_data)
                self.assertEqual(
                    len(sef.descriptive_sef_suffix(apply_data, jpeg_end=apply_end)), 143
                )
                self.assertEqual(full_stat(dst), before)

                # 2. Reduce -> 112 B Samsung derivative (no MCCData).
                reduce_plan = kl.build_plan(
                    "reduce", "create", [str(dst)], {"kind": "reduce", "grid": 1000}
                )
                kl.execute_location(
                    reduce_plan,
                    cancelled=lambda: False,
                    progress=lambda *a: None,
                    finished=lambda *a: None,
                )
                reduced = Path(reduce_plan["entries"][0]["target"])
                self.assertTrue(reduced.exists())
                self.assertEqual(full_stat(dst), before)

                # 3. Subsequent GPS Apply on the 112 B reduced derivative succeeds and preserves 112 B SEF.
                rst = reduced.stat()
                os.utime(reduced, ns=(rst.st_mtime_ns - 86_400_000_000_000, rst.st_mtime_ns))
                reduced_before = full_stat(reduced)
                reapply_plan = kl.build_plan(
                    "apply", "create", [str(reduced)],
                    {"kind": "apply", "method": "manual", "latitude": "37.7749", "longitude": "-122.4194"},
                )
                self.assertEqual(reapply_plan["entries"][0]["status"], "change")
                self.assertEqual(reapply_plan["entries"][0]["preservation_class"], "Ready")
                self.assertFalse(reapply_plan["entries"][0].get("samsung_mcc_removed"))
                kl.execute_location(
                    reapply_plan,
                    cancelled=lambda: False,
                    progress=lambda *a: None,
                    finished=lambda *a: None,
                )
                reapply_out = Path(reapply_plan["entries"][0]["target"])
                self.assertTrue(reapply_out.exists())
                reapply_data = kjg.protected_read(str(reapply_out))
                reapply_end, _ = kjg.scan(reapply_data)
                self.assertEqual(
                    len(sef.descriptive_sef_suffix(reapply_data, jpeg_end=reapply_end, allow_mcc_removed=True)),
                    112,
                )
                et = json.loads(subprocess.check_output(
                    ["exiftool", "-j", "-G1:4", "-a", "-Samsung:all", "-Warning", "-Error", str(reapply_out)],
                    timeout=10,
                ))[0]
                self.assertNotIn("Samsung:MCCData", et)
                self.assertIn("Samsung:TimeStamp", et)
                self.assertNotIn("Warning", et)
                self.assertNotIn("Error", et)
                self.assertEqual(full_stat(reduced), reduced_before)
