"""Focused integrity, operation-count, and regression tests for IM03."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/bin"))

import kim_convert
import kim_image_encoding as encoding
import kim_preview as preview
import kim_resize
import kim_transform
from kim_process import identity


def _make_jpeg(path: Path, size: str = "64x48") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["magick", "-size", size, "gradient:red-blue", "-colorspace", "sRGB", str(path)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return path


def _make_convert_plan(sources: list[Path], out_dir: Path, fmt: str = "webp") -> tuple[dict, dict]:
    files = [str(p) for p in sources]
    args = ["--format", fmt, "--output-dir", str(out_dir), "--", *files]
    req_parsed = kim_convert.parse_convert_args(args)
    config = kim_convert._build_convert_config(fmt, req_parsed)
    seeds = [str(out_dir / f"{p.stem}.{fmt}") for p in sources]
    plan = preview.build_plan("convert", "create", files, config, seeds)
    approved = preview.convert_approval_plan(plan)
    expected_request = {
        "operation": "convert",
        "policy": "create",
        "sources": files,
        "config": config,
        "destination": str(out_dir),
        "reviewed_targets": {
            preview.logical_absolute(entry["source"]): entry["target"]
            for entry in approved["entries"]
        },
    }
    return approved, expected_request


def _make_resize_plan(sources: list[Path], out_dir: Path, geometry: str = "50%") -> tuple[dict, dict]:
    files = [str(p) for p in sources]
    config = {"geometry": geometry, "resize_filter": "Lanczos", "auto_orient": False}
    records, identities, destinations, observations = [], {}, {}, {}
    for p in sources:
        src = str(p)
        target = str(out_dir / f"{p.stem}_resized{p.suffix}")
        identities[src] = identity(p)
        destinations[src] = preview.target_snapshot(target)
        observations[src] = {
            "format": "JPEG", "width": 64, "height": 48,
            "frames": 1, "animated": False,
            "output_width": 32, "output_height": 24,
        }
        records.append((src, target, "Ready", "Will create a resized copy."))
    plan = preview.classified_approval_plan(
        "resize", "create", config, records, identities, destinations
    )
    for entry in plan["entries"]:
        entry["preview_source"] = observations[entry["source"]]
    expected_request = {
        "operation": "resize",
        "policy": "create",
        "sources": files,
        "config": config,
        "destination": str(out_dir),
    }
    return plan, expected_request


def _make_transform_plan(
    sources: list[Path], out_dir: Path, *, operation: str, angle: str = "", flip_op: str = ""
) -> tuple[dict, dict]:
    from kim_jpeg_lossless import plan_lossless_transform

    files = [str(p) for p in sources]
    action = angle or flip_op
    config = {"destination": str(out_dir)}
    entries, selections, targets = [], {}, {}
    for p in sources:
        src = str(p)
        entry = preview.base_entry(src, preserve_alias=True)
        entry["atime_ns"] = p.lstat().st_atime_ns
        args = ("-" + action, "") if action in ("flip", "flop") else ("-rotate", action)
        loss_plan = plan_lossless_transform(src, *args)
        entry["action"] = action
        entry["method"] = loss_plan.method
        entry["method_summary"] = loss_plan.summary
        entry["method_reason"] = loss_plan.reason
        entry["exif_orientation"] = loss_plan.exif_orientation
        entry["preservation_class"] = loss_plan.preservation_class
        if loss_plan.warnings:
            entry["warnings"] = list(loss_plan.warnings)
        if loss_plan.preservation is not None:
            entry["preservation"] = loss_plan.preservation
        target = str(out_dir / p.name)
        preview.finish_entry(entry, target, "create")
        token = tuple(entry["identity"][:5])
        recs = encoding.inspect_protected_image(p, token, timeout=30)
        entry["preview_source"] = encoding.transform_resource_observation(
            entry, operation, (token, recs), loss_plan
        )
        entries.append(entry)
        selections[src] = {"action": action, "method": loss_plan.method}
        targets[src] = target
    plan = {
        "operation": operation,
        "policy": "create",
        "total": len(entries),
        "config": config,
        "entries": entries,
        "excluded_entries": [],
    }
    expected_request = {
        "operation": operation,
        "policy": "create",
        "sources": files,
        "destination": str(out_dir),
        "config": dict(config),
        "selections": selections,
        "collision_policy": "number",
        "reviewed_targets": targets,
    }
    return plan, expected_request


class DerivativeApprovalConsolidationTests(unittest.TestCase):
    def setUp(self):
        if shutil.which("magick") is None:
            self.skipTest("ImageMagick is required")
        self._tmp = tempfile.TemporaryDirectory(prefix="kim-im03-test-")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_nested_mutation_of_approval_and_plan_rejected(self):
        """Regression test: ValidatedImageApproval is recursively immutable."""
        s1 = _make_jpeg(self.root / "mut.jpg")
        out_dir = self.root / "out_mut"
        out_dir.mkdir()
        plan, req = _make_convert_plan([s1], out_dir, "webp")
        original_target = plan["entries"][0]["target"]

        approval = encoding.verify_image_approval_against_request(plan, req)

        # Mutating caller's original plan must NOT affect approval.plan.
        unauthorized_target = str(self.root / "unauthorized.webp")
        plan["entries"][0]["target"] = unauthorized_target
        self.assertEqual(approval.plan["entries"][0]["target"], original_target)

        # Mutating nested dicts/lists or attributes on approval must raise TypeError/AttributeError.
        with self.assertRaises(TypeError):
            approval.plan["entries"][0]["target"] = unauthorized_target
        with self.assertRaises(TypeError):
            approval.expected_request["destination"] = str(self.root)
        with self.assertRaises(AttributeError):
            approval.plan = plan
        with self.assertRaises(AttributeError):
            del approval.plan

    def test_single_validation_across_convert_resize_rotate_flip_flop(self):
        s1 = _make_jpeg(self.root / "a.jpg")
        s2 = _make_jpeg(self.root / "b.jpg")

        cases = [
            ("convert", lambda d: _make_convert_plan([s1, s2], d, "webp"), "convert"),
            ("resize", lambda d: _make_resize_plan([s1, s2], d, "50%"), "resize"),
            ("rotate", lambda d: _make_transform_plan([s1, s2], d, operation="transform", angle="90"), "transform"),
            ("flip", lambda d: _make_transform_plan([s1, s2], d, operation="transform", flip_op="flip"), "transform"),
            ("flop", lambda d: _make_transform_plan([s1, s2], d, operation="transform", flip_op="flop"), "transform"),
        ]

        for label, builder, op in cases:
            with self.subTest(workflow=label):
                out_dir = self.root / f"out_{label}"
                out_dir.mkdir()
                plan, req = builder(out_dir)

                verify_calls = 0
                admit_calls = 0
                real_verify = encoding.verify_image_approval_against_request
                real_admit = encoding.admit_conversion_plan

                def count_verify(*a, **kw):
                    nonlocal verify_calls
                    verify_calls += 1
                    return real_verify(*a, **kw)

                def count_admit(*a, **kw):
                    nonlocal admit_calls
                    admit_calls += 1
                    return real_admit(*a, **kw)

                with patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}), \
                     patch.object(encoding, "verify_image_approval_against_request", side_effect=count_verify), \
                     patch.object(encoding, "admit_conversion_plan", side_effect=count_admit):
                    rc = encoding.run_reviewed_image_batch(
                        plan, op, expected_request=req
                    )

                self.assertEqual(rc, 0)
                self.assertEqual(verify_calls, 1, f"{label} ran verify {verify_calls} times")
                if op == "convert":
                    self.assertEqual(admit_calls, 1, f"convert ran admit {admit_calls} times")

    def test_direct_headless_execute_validates_once(self):
        s1 = _make_jpeg(self.root / "h1.jpg")
        out_dir = self.root / "out_headless"
        out_dir.mkdir()
        plan, req = _make_convert_plan([s1], out_dir, "webp")

        verify_calls = 0
        admit_calls = 0
        real_verify = encoding.verify_image_approval_against_request
        real_admit = encoding.admit_conversion_plan

        def count_verify(*a, **kw):
            nonlocal verify_calls
            verify_calls += 1
            return real_verify(*a, **kw)

        def count_admit(*a, **kw):
            nonlocal admit_calls
            admit_calls += 1
            return real_admit(*a, **kw)

        with patch.object(encoding, "verify_image_approval_against_request", side_effect=count_verify), \
             patch.object(encoding, "admit_conversion_plan", side_effect=count_admit):
            results = encoding.execute_reviewed_image_batch(plan, expected_request=req)

        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]["ok"])
        self.assertEqual(verify_calls, 1)
        self.assertEqual(admit_calls, 1)

    def test_custom_executor_shares_exact_validation_boundary_and_receives_frozen_plan(self):
        s1 = _make_jpeg(self.root / "c1.jpg")
        out_dir = self.root / "out_custom"
        out_dir.mkdir()
        plan, req = _make_convert_plan([s1], out_dir, "webp")

        seen = []

        def custom_exec(passed_plan, *, expected_request):
            # Must receive frozen mappings/tuples, preventing mutation inside custom executor.
            with self.assertRaises(TypeError):
                passed_plan["entries"][0]["target"] = "/tmp/evil.webp"
            seen.append((passed_plan, expected_request))
            return [{"ok": True, "source": str(s1), "target": passed_plan["entries"][0]["target"]}]

        with patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            rc = encoding.run_reviewed_image_batch(
                plan, "convert", expected_request=req, executor=custom_exec
            )
        self.assertEqual(rc, 0)
        self.assertEqual(len(seen), 1)

        # Tampered plan must be rejected BEFORE custom executor is invoked.
        tampered_plan = dict(plan)
        tampered_plan["config"] = {**plan["config"], "format": "png"}
        called = []
        with patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            with self.assertRaises(ValueError):
                encoding.run_reviewed_image_batch(
                    tampered_plan,
                    "convert",
                    expected_request=req,
                    executor=lambda *a, **kw: called.append(True),
                )
        self.assertEqual(called, [])

    def test_unauthorized_output_and_changed_config_rejected_with_controller_error(self):
        s1 = _make_jpeg(self.root / "t1.jpg")
        out_dir = self.root / "out_tamper"
        out_dir.mkdir()
        plan, req = _make_convert_plan([s1], out_dir, "webp")

        # 1. Unauthorized destination change
        bad_dest = {**plan, "entries": [{**plan["entries"][0], "target": str(self.root / "escape.webp")}]}
        with self.assertRaises(ValueError):
            encoding.execute_reviewed_image_batch(bad_dest, expected_request=req)

        # 2. Changed configuration
        bad_req = {**req, "config": {**req["config"], "format": "png"}}
        with self.assertRaises(ValueError):
            encoding.execute_reviewed_image_batch(plan, expected_request=bad_req)

        # 3. Controller error reporting preserves user-visible error dialog and rc=1
        with patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}), \
             patch.object(kim_convert, "require_action_dependencies", return_value=None), \
             patch("kim_action_dialog.run_convert_workflow", return_value={
                 "status": "approved", "plan": bad_dest, "config": req["config"], "destination": str(out_dir)
             }), \
             patch.object(kim_convert, "show_action_error") as show_err:
            rc = kim_convert.run_convert_controller(["--preview", "--format", "webp", "--output-dir", str(out_dir), "--", str(s1)])
        self.assertEqual(rc, 1)
        show_err.assert_called_once()
        self.assertIn("Invalid conversion approval", show_err.call_args.args[1])
        self.assertFalse((self.root / "escape.webp").exists())

    def test_changed_source_and_late_collision_still_rejected(self):
        s1 = _make_jpeg(self.root / "s1.jpg")
        s2 = _make_jpeg(self.root / "s2.jpg")
        out_dir = self.root / "out_safe"
        out_dir.mkdir()
        plan, req = _make_convert_plan([s1, s2], out_dir, "webp")

        # 1. Source mutation before execution is rejected fail-closed.
        s1_bytes = s1.read_bytes()
        s1.write_bytes(s1_bytes + b"\x00")
        with self.assertRaisesRegex(ValueError, "Source changed"):
            encoding.execute_reviewed_image_batch(plan, expected_request=req)

        # 2. Late source mutation and late destination collision DURING execution are isolated & rejected.
        s1 = _make_jpeg(self.root / "s1b.jpg")
        s2 = _make_jpeg(self.root / "s2b.jpg")
        out_dir2 = self.root / "out_late"
        out_dir2.mkdir()
        plan2, req2 = _make_convert_plan([s1, s2], out_dir2, "webp")
        real_enc = encoding.encode_verified_conversion

        def inject_late(source, destination, **kw):
            if Path(source).name == "s1b.jpg":
                Path(source).write_bytes(Path(source).read_bytes() + b"\x00")
            if Path(source).name == "s2b.jpg":
                (out_dir2 / "s2b.webp").write_bytes(b"occupied")
            return real_enc(source, destination, **kw)

        with patch.object(encoding, "encode_verified_conversion", side_effect=inject_late):
            results = encoding.execute_reviewed_image_batch(plan2, expected_request=req2)
        self.assertFalse(results[0]["ok"])
        self.assertFalse(results[1]["ok"])
        self.assertEqual((out_dir2 / "s2b.webp").read_bytes(), b"occupied")


if __name__ == "__main__":
    unittest.main()
