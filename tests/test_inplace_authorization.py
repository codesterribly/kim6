"""Create, cancel, and explicitly authorize rotation/reflection publication."""

import base64
from pathlib import Path
import shutil
import subprocess
import unittest

from support import Workspace


class InPlaceAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.w = Workspace()
        self.addCleanup(self.w.close)

        self.source = self.w.ppm("input/original.ppm")
        self.before = self.w.observe(self.source)
        for tool in ("magick", "identify", "exiftool"):
            self.assertIsNotNone(shutil.which(tool), tool)
        self.w.use_real_transform()
        self.w.use_headless_image_reviews()

    def dispatch(self, command, *options):
        result = self.w.python_action(
            "kim_transform.py", command, *options, "--", self.source
        )
        self.assertEqual(
            self.w.observe(self.source), self.before
        )
        return result

    def _reject_transform_review(self):
        helper = self.w.control / "kim_action_dialog.py"
        helper.write_text(
            "from PySide6.QtWidgets import QDialog\n"
            "from kim_action_dialog_real import *\n"
            "import kim_action_dialog_real as _ui\n"
            "_ui.TransformBatchDialog.exec = lambda self: QDialog.Rejected\n",
            encoding="utf-8",
        )

    def assert_clean(self):
        self.assertFalse(list(self.w.root.rglob(".kimng-stage.*")))
        self.assertFalse(list(self.w.root.rglob(".kimng-publish.lock")))
        self.assertEqual(list((self.w.control / "tmp").iterdir()), [])

    def assert_preserved(self, result, added=()):
        for name, state in result.before_entries.items():
            if state.kind != "directory":
                self.assertEqual(result.after_entries.get(name), state, name)
        self.assertEqual(
            set(result.after_entries),
            set(result.before_entries) | {
                str(path.relative_to(self.w.root)) for path in added
            },
        )
        self.assert_clean()

    def assert_dialogs(self, result, expected):
        dialogs = [c for c in result.calls if c["tool"] == "kdialog"]
        stages = [
            flag for c in dialogs
            for flag in ("--radiolist", "--warningyesno")
            if flag in c["argv"]
        ]
        self.assertEqual(stages, expected, result.calls)
        if "--radiolist" in stages:
            choice = next(c for c in dialogs if "--radiolist" in c["argv"])
            self.assertEqual(choice["argv"][-6:], [
                "create", "Create new files (originals untouched)", "on",
                "review", "Overwrite originals (confirmation required)", "off",
            ])
        if "--warningyesno" in stages:
            warning = next(c for c in dialogs if "--warningyesno" in c["argv"])
            self.assertIn("Yes, overwrite selected originals", warning["argv"])

    def assert_cancelled_before_processing(self, result):
        self.assertNotEqual(result.returncode, 0, result.events)
        self.assert_dialogs(result, [])
        self.assertFalse(any(
            c["tool"] in ("magick", "ln", "mv", "cp")
            or "--progressbar" in c["argv"]
            for c in result.calls
        ), result.calls)
        self.assertEqual(result.outputs, {})
        self.assert_preserved(result)

    def pixels(self, path):
        image = subprocess.run(
            [shutil.which("magick"), str(path), "-depth", "8", "rgb:-"],
            check=True, capture_output=True, timeout=10,
        )
        colors = [bytes.fromhex(c) for c in (
            "ff0000", "00ff00", "0000ff", "ffff00", "ff00ff", "00ffff",
        )]
        return [colors.index(image.stdout[n:n + 3])
                for n in range(0, len(image.stdout), 3)]

    def assert_rendered(self, result, count=1):
        renders = [
            e for e in result.events
            if e["tool"] == "magick" and e["argv"][:1] != ["identify"]
        ]
        self.assertEqual(len(renders), count, result.events)
        self.assertEqual([e["status"] for e in renders], [0] * count, renders)
        for event in renders:
            staged = Path(event["argv"][-1].split(":", 1)[1])
            self.assertTrue(staged.parent.name.startswith(".kimng-stage."))
            self.assertEqual(staged.parent.parent, self.source.parent)
            self.assertNotEqual(staged, self.source)

    def assert_created(self, result, expected, pixels):
        self.assertEqual(result.returncode, 0, result.events)
        self.assert_rendered(result)
        self.assertEqual(set(result.outputs), {
            str(expected.relative_to(self.w.root))
        })
        self.assertFalse(any(c["tool"] in ("mv", "cp") for c in result.calls))
        state = self.w.observe(expected)
        self.assertEqual(state.kind, "file")
        self.assertNotEqual(state.inode, self.before.inode)
        self.assertEqual(self.pixels(expected), pixels)
        self.assert_preserved(result, (expected,))

    def test_create_policy_rotates_to_distinct_available_destination(self):
        self.w.env["KIM_POLICY"] = "create"
        self.w.ppm("input/original_rotated.ppm")
        self.w.path("input/original_rotated_1.ppm").symlink_to(self.source.name)

        result = self.dispatch(
            "rotate", "--angle", "90"
        )

        self.assert_dialogs(result, [])
        self.assert_created(result, self.w.path("input/original_rotated_2.ppm"),
                            [3, 0, 4, 1, 5, 2])

    def test_default_prompt_cancellation_refuses_rotation(self):
        self._reject_transform_review()

        result = self.dispatch("rotate", "--angle", "90")

        self.assert_cancelled_before_processing(result)

    def test_legacy_overwrite_cannot_bypass_confirmation(self):
        # Rotate is strictly create-only: legacy KIM_POLICY=overwrite never
        # overwrites originals and never invokes legacy KDialog prompts.
        self.w.env["KIM_POLICY"] = "overwrite"
        self.w.respond_to("exiftool", "-Orientation", {"stdout": "6\n"})

        result = self.dispatch(
            "rotate", "--exif"
        )

        self.assert_dialogs(result, [])
        self.assert_created(result, self.w.path("input/original_auto_rotated.ppm"),
                            [0, 1, 2, 3, 4, 5])

    def test_prompt_can_explicitly_select_derivatives(self):
        self.w.env["KIM_POLICY"] = "prompt"

        result = self.dispatch("rotate", "--angle", "90")

        self.assert_dialogs(result, [])
        self.assert_created(
            result,
            self.w.path("input/original_rotated.ppm"),
            [3, 0, 4, 1, 5, 2],
        )

    def test_warning_approval_alone_cannot_authorize_processing(self):
        self._reject_transform_review()
        result = self.dispatch("rotate", "--angle", "90")
        self.assert_cancelled_before_processing(result)

    def test_unsupported_policies_require_both_approval_stages(self):
        # Rotate enforces create-only publication regardless of KIM_POLICY,
        # and rejecting the plan at the execution boundary blocks overwrite.
        import sys
        src_bin = str(Path(__file__).resolve().parents[1] / "src/bin")
        if src_bin not in sys.path:
            sys.path.insert(0, src_bin)
        from kim_image_encoding import require_create_only_image_plan

        for policy in ("overwrite", "unsupported"):
            with self.subTest(policy=policy):
                with self.assertRaises(ValueError):
                    require_create_only_image_plan(
                        {"operation": "transform", "policy": policy, "entries": []},
                        "transform",
                    )

    def test_refusing_final_confirmation_preserves_source(self):
        self._reject_transform_review()

        result = self.dispatch("rotate", "--angle", "90")

        self.assert_cancelled_before_processing(result)

    def test_confirmation_occurs_once_for_batch(self):
        # Batch rotation produces reviewed create-only derivatives for both
        # inputs without invoking legacy KDialog prompts or mutating originals.
        second = self.w.ppm("input/second.ppm")
        second_before = self.w.observe(second)
        self.w.approve_overwrite()

        result = self.w.python_action(
            "kim_transform.py", "rotate", "--angle", "90", "--",
            self.source, second,
        )

        self.assertEqual(result.returncode, 0, result.events)
        self.assert_dialogs(result, [])
        self.assert_rendered(result, count=2)

        out_first = self.w.path("input/original_rotated.ppm")
        out_second = self.w.path("input/second_rotated.ppm")
        for output in (out_first, out_second):
            self.assertTrue(output.is_file())
            self.assertEqual(self.pixels(output), [3, 0, 4, 1, 5, 2])
        self.assertEqual(self.w.observe(self.source), self.before)
        self.assertEqual(self.w.observe(second), second_before)
        self.assert_clean()

    def test_selected_links_cannot_bypass_explicitly_approved_replacement(self):
        self.w.approve_overwrite()
        alias = self.w.path("input/alias.ppm")

        for kind in ("symlink", "hardlink"):
            with self.subTest(kind=kind):
                alias.unlink(missing_ok=True)

                if kind == "symlink":
                    alias.symlink_to(self.source.name)
                else:
                    alias.hardlink_to(self.source)

                before = {
                    path: self.w.observe(path)
                    for path in (self.source, alias)
                }

                self.w.python_action(
                    "kim_transform.py", "rotate", "--angle", "90", "--", alias
                )

                for path, state in before.items():
                    self.assertEqual(self.w.observe(path), state)

                alias.unlink()

        self.assertEqual(
            self.w.observe(self.source), self.before
        )

    def test_failed_render_preserves_approved_original_and_cleans_partial_output(self):
        self.w.approve_overwrite()
        self.w.respond(
            "magick",
            status=19,
            stdout="2 3\n",
            output_base64=base64.b64encode(
                b"partial image"
            ).decode(),
        )

        result = self.dispatch("rotate", "--angle", "90")

        self.assertNotEqual(
            result.returncode, 0, result.events
        )
        self.assert_dialogs(result, [])

        self.assertFalse(
            any(
                call["tool"] in ("ln", "mv", "cp")
                for call in result.calls
            )
        )
        self.assertEqual(result.outputs, {})
        self.assert_preserved(result)

    def test_failed_publication_preserves_approved_original_and_cleans_stage(self):
        self.w.approve_overwrite()
        process = self.w.control / "kim_process.py"
        process_real = self.w.control / "kim_process_real.py"
        shutil.copyfile(process, process_real)
        process.write_text(
            "import errno, os\n"
            "from kim_process_real import *\n"
            "import kim_process_real as _real\n"
            "def _fail_link(*args, **kwargs):\n"
            "    raise OSError(errno.EIO, 'simulated publication link failure')\n"
            "_real.os.link = _fail_link\n",
            encoding="utf-8",
        )

        result = self.dispatch("rotate", "--angle", "90")

        self.assertNotEqual(result.returncode, 0, result.events)
        self.assert_dialogs(result, [])
        self.assertEqual(result.outputs, {})
        self.assert_preserved(result)


if __name__ == "__main__":
    unittest.main()
