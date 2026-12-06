"""Selection counts and destructive-target descriptions before publication."""

from pathlib import Path
import unittest

from support import Workspace

SCRIPT = Path(__file__).resolve().parents[1] / "src/bin/kim_all"


class PolicyOutputContextTests(unittest.TestCase):
    def test_source_modification_actions_require_batch_authorization(self):
        # Convert, Resize, and Compression are strictly create-only direct
        # Python controllers: overwrite plans are rejected at the execution
        # boundary, and cancelling review never invokes magick or mutates sources.
        import sys
        src_bin = str(Path(__file__).resolve().parents[1] / "src/bin")
        if src_bin not in sys.path:
            sys.path.insert(0, src_bin)
        import kim_compress_core as kcc
        from kim_image_encoding import require_create_only_image_plan

        with self.assertRaises(ValueError):
            kcc.execute_compression({"operation": "compress", "policy": "overwrite", "entries": []})
        for op in ("resize", "convert"):
            with self.assertRaises(ValueError):
                require_create_only_image_plan(
                    {"operation": op, "policy": "overwrite", "entries": []}, op
                )

        operations = (
            ("kim_compress.py", ("--quality", "65", "--")),
            ("kim_resize.py", ("--size", "100x100", "--")),
            ("kim_convert.py", ("--format", "jpg", "--")),
        )

        for module, options in operations:
            with self.subTest(controller=module):
                w = Workspace()
                try:
                    one = w.jpeg("input/one.jpg")
                    two = w.jpeg("input/two.jpg")
                    before = (w.observe(one), w.observe(two))
                    w.env["KIM_POLICY"] = "prompt"
                    w.use_headless_image_reviews()
                    # Force review cancellation for all three controllers.
                    (w.control / "kim_preview.py").write_text(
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
                    (w.control / "kim_action_dialog.py").write_text(
                        "from PySide6.QtWidgets import QDialog\n"
                        "from kim_action_dialog_real import *\n"
                        "import kim_action_dialog_real as _ui\n"
                        "_ui.ActionDialog.exec = lambda self: QDialog.Rejected\n",
                        encoding="utf-8",
                    )
                    (w.control / "kim_compress_review.py").write_text(
                        "from dataclasses import dataclass\n"
                        "@dataclass\n"
                        "class ReviewOutcome:\n"
                        "    action: str\n"
                        "    approved_plan: dict | None = None\n"
                        "def run_compression_review(*_a, **_kw):\n"
                        "    return ReviewOutcome(action='cancel')\n",
                        encoding="utf-8",
                    )

                    result = w.python_action(module, *options, one, two)

                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual((w.observe(one), w.observe(two)), before)
                    self.assertFalse(any(
                        c["tool"] == "magick"
                        for c in result.calls
                    ))
                finally:
                    w.close()

    def test_derived_output_calls_identify_output_replacement(self):
        src = SCRIPT.read_text()

        action_names = (
            "action_album",
            "action_contactsheet",
            "action_print",
            "action_tiffjoin",
            "action_animate",
            "collage_render_layout",
            "action_collage",
        )

        for name in action_names:
            with self.subTest(action=name):
                opening = (
                    f"{name}() (\n"
                    if name == "collage_render_layout"
                    else f"{name}() {{\n"
                )
                closing = (
                    "\n)\n"
                    if name == "collage_render_layout"
                    else "\n}\n"
                )

                begin = src.index(opening)
                end = src.index(closing, begin)
                body = src[begin:end]

                self.assertEqual(body.count("choose_output_mode"), 1)
                self.assertIn('"${#files[@]}" output)', body)


if __name__ == "__main__":
    unittest.main()
