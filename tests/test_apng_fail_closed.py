"""Animated APNG must not be silently flattened by resize or web export."""

from pathlib import Path
import shutil
import sys
import subprocess
import unittest

from support import Workspace


class APNGFailClosedTests(unittest.TestCase):

    def setUp(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("FFmpeg required for real APNG fixture")

        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.w.env["KIM_POLICY"] = "create"
        self.w.env["KIM_WEB_COLOR_MODE"] = "preserve"
        self.w.env.setdefault("QT_QPA_PLATFORM", "offscreen")

        self.source = self.w.path("input/moving.png")
        self.source.parent.mkdir(parents=True, exist_ok=True)

        subprocess.run(
            [
                shutil.which("ffmpeg"),
                "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi",
                "-i", "testsrc2=size=16x16:rate=2",
                "-frames:v", "2",
                "-plays", "0",
                "-f", "apng",
                str(self.source),
            ],
            check=True,
            capture_output=True,
            timeout=20,
        )

        self.before = self.w.observe(self.source)

        # Wrap only the Qt dialog entry points in this private test workspace
        # while keeping real kim_resize.py APNG inspection and approval checks.
        helper = self.w.control / "kim_action_dialog.py"
        real_helper = self.w.control / "kim_action_dialog_real.py"
        shutil.copyfile(helper, real_helper)
        helper.write_text(
            """import os
from pathlib import Path
from PySide6.QtWidgets import QDialog
from kim_action_dialog_real import *
import kim_action_dialog_real as _real

_control = Path(os.environ["KIM_TEST_ROOT"]) / ".control"


class ActionDialog(_real.ActionDialog):
    def __init__(self, kind, files=(), **kwargs):
        # Use real controls without launching Settings-only source inspection.
        # The controller still passes its original files into APNG preflight.
        super().__init__(kind, () if kind == "resize" else files, **kwargs)

    def exec(self):
        if self.kind == "resize":
            if (_control / "apng-resize-blocked").exists():
                return QDialog.Rejected
            self.values = ["8x8", "auto"]
            return QDialog.Accepted
        return super().exec()


def resize_output_review(
    records, seeds, cache_dir, destination, geometry, resize_filter, auto_orient=False
):
    if not any(
        len(r) >= 4
        and r[2] == "Blocked"
        and r[3] == "Animated PNG cannot be resized safely."
        for r in records
    ):
        raise SystemExit(97)
    (_control / "apng-resize-blocked").write_text("blocked")
    if os.environ.get("KIM_TEST_FORGE_RESIZE_APPROVAL"):
        return {"status": "approved", "destination": destination, "plan": None}
    return {"status": "cancelled", "destination": destination}
""",
            encoding="utf-8",
        )

    def assert_refused(self, *args):
        result = self.w.python_action("kim_resize.py", *args)

        self.assertNotEqual(result.returncode, 0, result.events)
        self.assertEqual(self.w.observe(self.source), self.before)
        self.assertFalse(result.outputs)
        self.assertFalse(any(
            call["tool"] == "magick"
            for call in result.calls
        ))
        self.assertFalse(list(
            self.w.root.rglob(".kimng-stage.*")
        ))

        self.assertTrue(
            (self.w.control / "apng-resize-blocked").is_file(),
            result.events,
        )
        # Refusal now occurs before the processing batch.
        # Do not require a completion report for a batch that
        # was never authorized to start.
        self.assertFalse(any(
            call["tool"] in ("ln", "mv")
            for call in result.calls
        ), result.calls)

    def test_resize_refuses_real_animated_png(self):
        self.assert_refused(
            "--size", "8x8", "--", self.source
        )

    def test_resize_rejects_success_without_approval(self):
        self.w.env["KIM_TEST_FORGE_RESIZE_APPROVAL"] = "1"

        self.assert_refused(
            "--size", "8x8", "--", self.source
        )

    def test_resize_refuses_apng_extension(self):
        alternate = self.w.path("input/moving.apng")
        alternate.write_bytes(self.source.read_bytes())

        self.source = alternate
        self.before = self.w.observe(alternate)

        self.assert_refused(
            "--size", "8x8", "--", alternate
        )




    def test_webexport_refuses_animated_png(self):
        from metadata_integrity import sha256_noatime
        import os

        destination = self.w.path("exports")
        destination.mkdir()

        executable = shutil.which("exiftool")
        self.assertIsNotNone(executable)

        # Use actual metadata inspection on this owned APNG fixture.
        adapter = self.w.bin / "exiftool"
        self.assertTrue(adapter.is_symlink())
        adapter.unlink()
        adapter.symlink_to(executable)

        repo = Path(__file__).resolve().parents[1]

        # Age the fixture before inspection so atime changes are visible.
        os.utime(
            self.source,
            ns=(10**18, 15 * 10**17),
        )

        def signature():
            info = self.source.stat()
            return (
                sha256_noatime(self.source),
                info.st_size,
                info.st_atime_ns,
                info.st_mtime_ns,
                info.st_ctime_ns,
            )

        before = signature()

        script = r"""
import sys

sys.path.insert(0, sys.argv[1])

import kim_recipe_core as core
import kim_preview

source, destination = sys.argv[2:4]

recipe = core.resolve_web_export_preset(
    "png",
    640,
    color="preserve",
    destination=destination,
)

plan = kim_preview.build_plan(
    "webexport",
    "create",
    [source],
    config={
        "recipe": recipe,
        "format": "png",
        "directory": destination,
    },
    seeds=[source],
)

assert len(plan["entries"]) == 1, plan

entry = plan["entries"][0]

assert entry["source"] == source, entry
assert entry["status"] == "skip", entry
assert "Animated PNG" in entry["skip_reason"], entry
assert not entry.get("target"), entry

try:
    kim_preview.approve_recipe_review(plan)
except ValueError as exc:
    assert "No ready images" in str(exc), str(exc)
else:
    raise AssertionError("APNG-only review was authorized")

results = core.execute(recipe, [source])

assert len(results) == 1, results
assert results[0]["ok"] is False, results
assert "Animated PNG" in results[0]["error"], results
assert not results[0].get("output"), results

print("PASS: APNG skipped in Web Export review")
print("PASS: Review approval refused")
print("PASS: Direct Recipe execution refused")
"""

        result = self.w._run([
            sys.executable,
            "-B",
            "-c",
            script,
            str(repo / "src/bin"),
            str(self.source),
            str(destination),
        ])

        self.assertEqual(
            result.returncode, 0,
            (result.stdout, result.stderr, result.events),
        )
        self.assertIn(
            "PASS: Direct Recipe execution refused",
            result.stdout,
        )
        self.assertEqual(signature(), before)
        self.assertFalse(result.outputs)
        self.assertFalse(list(destination.iterdir()))
        self.assertFalse(any(
            call["tool"] == "magick"
            for call in result.calls
        ), result.calls)
        self.assertFalse(list(
            self.w.root.rglob(".kimng-stage.*")
        ))


if __name__ == "__main__":
    unittest.main()
