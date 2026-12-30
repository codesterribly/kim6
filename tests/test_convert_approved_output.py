"""Regression tests for exact reviewed Convert output filename/destination binding."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "src" / "bin"
if str(BIN) not in sys.path:
    sys.path.insert(0, str(BIN))

from kim_destination import target_snapshot
from kim_image_encoding import execute_reviewed_image_batch
from kim_plan_validation import approved_targets_digest, preservation_approval_digest
from kim_preview import build_plan, convert_approval_plan
from kim_process import ProcessCancelled, open_inspection_fd


def _make_png(path: Path, color: str = "blue") -> None:
    subprocess.run(["magick", "-size", "24x16", f"xc:{color}", str(path)], check=True)


def _fingerprint(path: Path):
    info = path.stat()
    with os.fdopen(open_inspection_fd(path), "rb") as stream:
        return info.st_size, info.st_atime_ns, info.st_mtime_ns, info.st_ctime_ns, stream.read()


class ConvertApprovedOutputBindingTests(unittest.TestCase):
    def setUp(self):
        if not shutil.which("magick"):
            self.skipTest("magick required")

    def test_filename_substitution_rejected_even_with_valid_preservation_digest(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            source = root / "photo.png"
            _make_png(source)
            before = _fingerprint(source)
            intended = source.with_suffix(".jpg")
            changed = intended.with_name("different.jpg")

            plan = build_plan("convert", "create", [str(source)], {"format": "jpg"}, [str(intended)])
            approved = convert_approval_plan(plan)
            request = {
                "operation": "convert",
                "policy": "create",
                "sources": [str(source)],
                "config": plan["config"],
                "destination": "",
                "reviewed_targets": {str(source): str(intended)},
            }
            approved["entries"][0]["target"] = str(changed)
            self.assertEqual(approved["entries"][0]["destination"], target_snapshot(changed))
            self.assertEqual(approved["preservation_digest"], preservation_approval_digest(approved))

            with self.assertRaisesRegex(ValueError, "Reviewed conversion filename changed"):
                execute_reviewed_image_batch(approved, expected_request=request)

            self.assertFalse(intended.exists())
            self.assertFalse(changed.exists())
            self.assertEqual(_fingerprint(source), before)

    def test_reviewed_targets_blocks_forged_digest_and_destination_substitution(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            source = root / "photo.png"
            other_dir = root / "other"
            other_dir.mkdir()
            _make_png(source)
            intended = source.with_suffix(".jpg")
            forged = source.with_name("forged.jpg")
            relocated = other_dir / "photo.jpg"

            plan = build_plan("convert", "create", [str(source)], {"format": "jpg"}, [str(intended)])
            approved = convert_approval_plan(plan)
            request = {
                "operation": "convert",
                "policy": "create",
                "sources": [str(source)],
                "config": plan["config"],
                "destination": "",
                "reviewed_targets": {str(source): str(intended)},
            }

            # Forge both target and approved_targets_digest; independent reviewed_targets must reject.
            approved["entries"][0]["target"] = str(forged)
            approved["approved_targets_digest"] = approved_targets_digest(approved)
            with self.assertRaisesRegex(ValueError, "Reviewed conversion filename changed"):
                execute_reviewed_image_batch(approved, expected_request=request)
            self.assertFalse(forged.exists())

            # Destination substitution must also be rejected.
            approved["entries"][0]["target"] = str(relocated)
            approved["entries"][0]["destination"] = target_snapshot(relocated)
            approved["approved_targets_digest"] = approved_targets_digest(approved)
            with self.assertRaisesRegex(ValueError, "destination|filename"):
                execute_reviewed_image_batch(approved, expected_request=request)
            self.assertFalse(relocated.exists())

    def test_multi_image_swap_and_single_substitution_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            s1, s2 = root / "a.png", root / "b.png"
            _make_png(s1, "red")
            _make_png(s2, "green")
            t1, t2 = s1.with_suffix(".jpg"), s2.with_suffix(".jpg")

            plan = build_plan("convert", "create", [str(s1), str(s2)], {"format": "jpg"}, [str(t1), str(t2)])
            approved = convert_approval_plan(plan)
            request = {
                "operation": "convert",
                "policy": "create",
                "sources": [str(s1), str(s2)],
                "config": plan["config"],
                "destination": "",
                "reviewed_targets": {str(s1): str(t1), str(s2): str(t2)},
            }

            # Swap outputs between the two rows.
            approved["entries"][0]["target"], approved["entries"][1]["target"] = str(t2), str(t1)
            with self.assertRaisesRegex(ValueError, "Reviewed conversion filename changed"):
                execute_reviewed_image_batch(approved, expected_request=request)
            self.assertFalse(t1.exists())
            self.assertFalse(t2.exists())

            # Restore first, substitute only second.
            approved["entries"][0]["target"] = str(t1)
            approved["entries"][1]["target"] = str(root / "evil.jpg")
            with self.assertRaisesRegex(ValueError, "Reviewed conversion filename changed"):
                execute_reviewed_image_batch(approved, expected_request=request)
            self.assertFalse((root / "evil.jpg").exists())

    def test_legitimate_numbered_output_alias_late_collision_and_cancel(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            real_dir = root / "real_out"
            real_dir.mkdir()
            alias_dir = root / "alias_out"
            alias_dir.symlink_to(real_dir, target_is_directory=True)
            source = root / "photo.png"
            _make_png(source, "blue")
            before = _fingerprint(source)
            numbered = alias_dir / "photo_1.jpg"

            plan = build_plan("convert", "create", [str(source)], {"format": "jpg"}, [str(numbered)])
            approved = convert_approval_plan(plan)
            request = {
                "operation": "convert",
                "policy": "create",
                "sources": [str(source)],
                "config": plan["config"],
                "destination": str(alias_dir),
                "reviewed_targets": {str(source): str(numbered)},
            }

            # Cancellation produces no output.
            cancelled_results = execute_reviewed_image_batch(
                approved, expected_request=request, cancelled=lambda: True
            )
            self.assertEqual(cancelled_results, [])
            self.assertFalse(numbered.exists())

            # Legitimate approved execution publishes exact numbered target via alias.
            results = execute_reviewed_image_batch(approved, expected_request=request)
            self.assertEqual(len(results), 1)
            self.assertTrue(results[0]["ok"])
            self.assertTrue((real_dir / "photo_1.jpg").is_file())
            self.assertEqual(_fingerprint(source), before)

            # Late collision at the approved target is rejected without overwriting.
            sentinel = (real_dir / "photo_1.jpg").read_bytes()
            with self.assertRaisesRegex(ValueError, "Destination changed|exists"):
                execute_reviewed_image_batch(approved, expected_request=request)
            self.assertEqual((real_dir / "photo_1.jpg").read_bytes(), sentinel)


if __name__ == "__main__":
    unittest.main()
