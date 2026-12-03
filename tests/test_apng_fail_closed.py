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

        # Simulate only the Qt review boundaries exercised by this suite.
        # Real processing helpers still run through the test adapters.
        python_shim = self.w.bin / "python3"

        # Workspace installs a symlink to the real Python interpreter.
        # Replace only the symlink in this private test workspace.
        # Never write through it to the system interpreter.
        if not python_shim.is_symlink():
            raise RuntimeError("Expected test-local Python symlink")

        if python_shim.resolve() != Path(sys.executable).resolve():
            raise RuntimeError("Unexpected test-local Python target")

        python_shim.unlink()
        python_shim.write_text(
            f"#!{sys.executable}\n" + """
import os
from pathlib import Path
import sys

helper = Path(sys.argv[1]).name if len(sys.argv) > 1 else ""
kind = sys.argv[2] if len(sys.argv) > 2 else ""
control = Path(os.environ["KIM_TEST_ROOT"]) / ".control"
nul = bytes([0])

if helper == "kim_action_dialog.py":
    if kind == "resize":
        if sys.argv[4:6] != ["--preset", "8x8"]:
            sys.exit(97)
        Path(sys.argv[3]).write_bytes(b"8x8" + nul + b"auto" + nul)
        sys.exit(0)

    if kind == "resize-output-review":
        fields = Path(sys.argv[3]).read_bytes().split(nul)
        if (b"Blocked" not in fields
                or b"Animated PNG cannot be resized safely." not in fields):
            sys.exit(97)
        (control / "apng-resize-blocked").write_text("blocked")
        # Simulate a blocked review. A separate case verifies
        # that returning success without approval also fails.
        sys.exit(
            0 if os.environ.get("KIM_TEST_FORGE_RESIZE_APPROVAL")
            else 130
        )

    if kind == "email-options":
        if sys.argv[4] not in ("8x8", "full"):
            sys.exit(97)
        Path(sys.argv[3]).write_bytes(
            sys.argv[4].encode("ascii") + nul + b"xdg-email" + nul
        )
        sys.exit(0)

    if kind == "email-ready-review":
        if not Path(sys.argv[3]).is_file() or sys.argv[4] != "xdg-email":
            sys.exit(97)
        sys.exit(0)

os.execv(sys.executable, [sys.executable, *sys.argv[1:]])
"""
        )
        python_shim.chmod(0o700)

    def assert_refused(self, command, *args):
        result = self.w.dispatch(command, *args)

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
            "resize", "--size", "8x8", "--", self.source
        )

    def test_resize_rejects_success_without_approval(self):
        self.w.env["KIM_TEST_FORGE_RESIZE_APPROVAL"] = "1"

        self.assert_refused(
            "resize", "--size", "8x8", "--", self.source
        )

    def test_resize_refuses_apng_extension(self):
        alternate = self.w.path("input/moving.apng")
        alternate.write_bytes(self.source.read_bytes())

        self.source = alternate
        self.before = self.w.observe(alternate)

        self.assert_refused(
            "resize", "--size", "8x8", "--", alternate
        )

    def test_email_resize_refuses_real_animated_png(self):
        result = self.w.dispatch(
            "resizeandsend", "--size", "8x8", "--", self.source,
        )
        self.assertNotEqual(result.returncode, 0, result.events)
        self.assertEqual(self.w.observe(self.source), self.before)
        self.assertFalse(any(
            c["tool"] in ("magick", "identify") for c in result.calls
        ))
        self.assertFalse(result.outputs)
        storage = self.w.control / "data" / "kimng" / "email-attachments"
        self.assertFalse(list(storage.glob("*")))
        self.assertTrue(any(
            "Animated PNG email resizing" in str(event)
            for event in result.events
        ), result.events)

    def test_email_full_size_keeps_apng_bytes(self):
        self.w.use_real_web_email()
        result = self.w.dispatch(
            "resizeandsend", "--size", "full", "--", self.source,
        )
        self.assertEqual(
            result.returncode, 0, (result.stderr, result.events)
        )
        self.assertEqual(self.w.observe(self.source), self.before)
        storage = self.w.control / "data" / "kimng" / "email-attachments"
        attachments = list(storage.rglob("moving__send_1.png"))
        self.assertEqual(len(attachments), 1)
        self.assertEqual(
            attachments[0].read_bytes(), self.source.read_bytes()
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
