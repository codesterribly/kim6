"""Fail-closed overwrite authorization at real dispatcher entry points."""

import unittest

from support import Workspace


class PolicyRefusalBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.w = Workspace()
        self.addCleanup(self.w.close)

        self.first = self.w.jpeg("input/first.jpg")
        self.second = self.w.jpeg("input/second.jpg")

        self.before = {
            path: self.w.observe(path)
            for path in (self.first, self.second)
        }

    def _reject_reviews(self):
        self.w.use_headless_image_reviews()
        (self.w.control / "kim_preview.py").write_text(
            "from kim_preview_real import *\n"
            "import kim_preview_real as _real\n"
            "from PySide6.QtWidgets import QDialog\n"
            "_orig_qt = _real.qt_classes\n"
            "def qt_classes():\n"
            "    a, b, c = _orig_qt()\n"
            "    c.exec = lambda self: QDialog.Rejected\n"
            "    return a, b, c\n"
            "_real.qt_classes = qt_classes\n",
            encoding="utf-8",
        )
        (self.w.control / "kim_action_dialog.py").write_text(
            "from PySide6.QtWidgets import QDialog\n"
            "from kim_action_dialog_real import *\n"
            "import kim_action_dialog_real as _ui\n"
            "_ui.ActionDialog.exec = lambda self: QDialog.Rejected\n"
            "_ui.TransformBatchDialog.exec = lambda self: QDialog.Rejected\n",
            encoding="utf-8",
        )
        import shutil
        review_ui = self.w.control / "kim_review_ui.py"
        review_ui_real = self.w.control / "kim_review_ui_real.py"
        if not review_ui_real.exists():
            shutil.copyfile(review_ui, review_ui_real)
        review_ui.write_text(
            "from kim_review_ui_real import *\n"
            "def choose_output_policy(*args, **kwargs):\n"
            "    return None\n",
            encoding="utf-8",
        )

    def assert_refused(self, module, *args):
        result = self.w.python_action(module, *args)

        self.assertNotEqual(
            result.returncode, 0, result.events
        )

        for path, snapshot in self.before.items():
            self.assertEqual(
                self.w.observe(path), snapshot, path
            )

        self.assertFalse(
            any(
                call["tool"] in ("magick", "mogrify", "ffmpeg")
                for call in result.calls
            ),
            result.events,
        )

        return result

    def test_env_legacy_overwrite_and_missing_gui_never_convert(self):
        self.w.env["KIM_POLICY"] = "overwrite"
        self._reject_reviews()
        self.assert_refused("kim_convert.py", "--format", "jpg", "--", self.first)

    def test_kconfig_legacy_overwrite_and_missing_gui_never_edit_metadata(self):
        self.w.configure("KIM_POLICY", "overwrite")
        self._reject_reviews()
        self.assert_refused(
            "kim_metadata_workflow.py", "copyright",
            "--creator", "Example",
            "--", self.first,
        )

    def test_closed_first_dialog_does_not_resize(self):
        self.w.env["KIM_POLICY"] = "prompt"
        self._reject_reviews()
        self.assert_refused(
            "kim_resize.py",
            "--size", "100x100",
            "--", self.first,
        )

    def test_unexpected_choice_does_not_strip_metadata(self):
        self.w.env["KIM_POLICY"] = "prompt"
        self._reject_reviews()
        self.assert_refused(
            "kim_metadata_workflow.py", "stripmeta",
            "--mode", "all",
            "--", self.first,
        )

    def test_declined_warning_does_not_rename_originals(self):
        self.w.env["KIM_POLICY"] = "prompt"
        self._reject_reviews()
        self.assert_refused(
            "kim_rename.py",
            "lowercase",
            "--",
            self.first, self.second,
        )

    def test_unavailable_warning_does_not_rotate_originals(self):
        self.w.env["KIM_POLICY"] = "overwrite"
        self._reject_reviews()
        self.assert_refused(
            "kim_transform.py", "rotate",
            "--angle", "90",
            "--", self.first,
        )

    def test_create_policy_never_authorizes_inplace_flip(self):
        self.w.env["KIM_POLICY"] = "create"
        self._reject_reviews()
        self.assert_refused(
            "kim_transform.py", "flipflop",
            "flip",
            "--", self.first,
        )


if __name__ == "__main__":
    unittest.main()
