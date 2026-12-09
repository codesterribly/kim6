"""Focused regression tests for shared path control-character validation (PY-PATH-01)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "bin"))

from kim_destination import (  # noqa: E402
    has_path_control_chars,
    initial_derivative_destination,
    valid_destination_preference,
    validate_shared_directory,
)
from kim_preview import (  # noqa: E402
    absolute,
    allocate,
    allocate_derivative,
    approved_path,
    logical_absolute,
    physical_target_key,
)


class SharedPathControlCharacterValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_validate_shared_directory_rejects_actual_lf_cr_and_nul(self):
        lf_dir = self.root / "dir\nwith_lf"
        cr_dir = self.root / "dir\rwith_cr"
        lf_dir.mkdir()
        cr_dir.mkdir()

        alias_to_lf = self.root / "alias_to_lf"
        alias_to_lf.symlink_to(lf_dir, target_is_directory=True)

        alias_to_cr = self.root / "alias_to_cr"
        alias_to_cr.symlink_to(cr_dir, target_is_directory=True)

        for preserve_alias in (False, True):
            for candidate in (
                str(lf_dir),
                str(cr_dir),
                str(alias_to_lf),
                str(alias_to_cr),
                str(self.root / "bad\x00dir"),
            ):
                with self.subTest(
                    candidate=candidate, preserve_alias=preserve_alias
                ):
                    with self.assertRaises(ValueError):
                        validate_shared_directory(
                            candidate, preserve_alias=preserve_alias
                        )

    def test_validate_shared_directory_accepts_literal_backslash_sequences(self):
        lit_n_dir = self.root / r"dir\nliteral"
        lit_r_dir = self.root / r"dir\rliteral"
        lit_n_dir.mkdir()
        lit_r_dir.mkdir()

        alias_to_lit_n = self.root / "alias_to_lit_n"
        alias_to_lit_n.symlink_to(lit_n_dir, target_is_directory=True)

        alias_to_lit_r = self.root / "alias_to_lit_r"
        alias_to_lit_r.symlink_to(lit_r_dir, target_is_directory=True)

        self.assertEqual(
            validate_shared_directory(str(lit_n_dir)),
            str(lit_n_dir.resolve()),
        )
        self.assertEqual(
            validate_shared_directory(str(lit_r_dir)),
            str(lit_r_dir.resolve()),
        )
        self.assertEqual(
            validate_shared_directory(str(alias_to_lit_n)),
            str(lit_n_dir.resolve()),
        )
        self.assertEqual(
            validate_shared_directory(str(alias_to_lit_n), preserve_alias=True),
            str(alias_to_lit_n),
        )
        self.assertEqual(
            validate_shared_directory(str(alias_to_lit_r), preserve_alias=True),
            str(alias_to_lit_r),
        )

    def test_logical_absolute_rejects_actual_lf_cr_and_nul(self):
        lf_dir = self.root / "parent\nlf"
        cr_dir = self.root / "parent\rcr"
        lf_dir.mkdir()
        cr_dir.mkdir()

        alias_to_lf = self.root / "clean_alias_lf"
        alias_to_lf.symlink_to(lf_dir, target_is_directory=True)

        alias_to_cr = self.root / "clean_alias_cr"
        alias_to_cr.symlink_to(cr_dir, target_is_directory=True)

        for candidate in (
            str(self.root / "file\nname.png"),
            str(self.root / "file\rname.png"),
            str(self.root / "file\x00name.png"),
            str(lf_dir / "photo.png"),
            str(cr_dir / "photo.png"),
            str(alias_to_lf / "photo.png"),
            str(alias_to_cr / "photo.png"),
        ):
            with self.subTest(candidate=candidate):
                with self.assertRaises(ValueError):
                    logical_absolute(candidate)

    def test_logical_absolute_accepts_literal_backslash_and_preserves_alias(self):
        lit_n_dir = self.root / r"folder\nname"
        lit_r_dir = self.root / r"folder\rname"
        lit_n_dir.mkdir()
        lit_r_dir.mkdir()

        alias = self.root / "alias_lit"
        alias.symlink_to(lit_n_dir, target_is_directory=True)

        direct_n = str(lit_n_dir / r"photo\n1.png")
        direct_r = str(lit_r_dir / r"photo\r1.png")
        via_alias = str(alias / r"photo\n1.png")

        self.assertEqual(logical_absolute(direct_n), direct_n)
        self.assertEqual(logical_absolute(direct_r), direct_r)
        self.assertEqual(logical_absolute(via_alias), via_alias)

        # Physical identity matches across logical alias and direct path.
        self.assertEqual(
            physical_target_key(via_alias),
            physical_target_key(direct_n),
        )

    def test_ordinary_paths_and_existing_invalid_paths_preserved(self):
        ordinary = self.root / "ordinary"
        ordinary.mkdir()
        alias = self.root / "ordinary_alias"
        alias.symlink_to(ordinary, target_is_directory=True)

        self.assertEqual(validate_shared_directory(""), "")
        self.assertEqual(
            validate_shared_directory(str(ordinary)),
            str(ordinary.resolve()),
        )
        self.assertEqual(
            validate_shared_directory(str(alias), preserve_alias=True),
            str(alias),
        )
        self.assertEqual(
            logical_absolute(str(alias / "image.jpg")),
            str(alias / "image.jpg"),
        )

        # Missing parent still rejected by logical_absolute.
        with self.assertRaises(OSError):
            logical_absolute(str(self.root / "nonexistent" / "image.jpg"))

        # Regular file as parent still rejected by logical_absolute.
        regular = self.root / "not_a_dir"
        regular.write_text("content", encoding="utf-8")
        with self.assertRaises(ValueError):
            logical_absolute(str(regular / "image.jpg"))

    def test_downstream_allocation_and_approved_path_consumers(self):
        target_dir = self.root / r"out\ndir"
        target_dir.mkdir()
        alias_a = self.root / "alias_a"
        alias_b = self.root / "alias_b"
        alias_a.symlink_to(target_dir, target_is_directory=True)
        alias_b.symlink_to(target_dir, target_is_directory=True)

        source = self.root / r"src\nimg.png"
        source.write_bytes(b"png-placeholder")
        before_stat = os.lstat(source)

        reserved = set()
        first = allocate(
            str(source),
            str(alias_a / r"photo\n.png"),
            "create",
            reserved,
            preserve_alias=True,
        )
        second = allocate(
            str(source),
            str(alias_b / r"photo\n.png"),
            "create",
            reserved,
            preserve_alias=True,
        )

        # Logical alias spelling preserved; physical collision triggers numbering.
        self.assertEqual(first, str(alias_a / r"photo\n.png"))
        self.assertEqual(second, str(alias_b / r"photo\n_1.png"))

        # allocate_derivative preserves alias and handles literal \r filename.
        deriv_reserved = set()
        derived, snapshot = allocate_derivative(
            str(source),
            r"out\r.png",
            str(alias_a),
            deriv_reserved,
        )
        self.assertEqual(derived, str(alias_a / r"out\r.png"))
        self.assertEqual(
            tuple(snapshot["parent"]),
            (os.stat(target_dir).st_dev, os.stat(target_dir).st_ino),
        )
        self.assertIsNone(snapshot["entry"])

        # Actual newline behind alias is rejected by allocate_derivative and approved_path.
        lf_dir = self.root / "bad\ndir"
        lf_dir.mkdir()
        alias_bad = self.root / "alias_bad"
        alias_bad.symlink_to(lf_dir, target_is_directory=True)

        with self.assertRaises(ValueError):
            allocate_derivative(
                str(source),
                "out.png",
                str(alias_bad),
                set(),
            )

        plan = {"operation": "resize", "policy": "create"}
        self.assertEqual(
            approved_path(plan, str(alias_a / r"photo\n.png")),
            str(alias_a / r"photo\n.png"),
        )
        with self.assertRaises(ValueError):
            approved_path(plan, str(alias_bad / "photo.png"))

        # Verify source file attributes were not modified.
        after_stat = os.lstat(source)
        self.assertEqual(before_stat.st_ino, after_stat.st_ino)
        self.assertEqual(before_stat.st_mtime_ns, after_stat.st_mtime_ns)
        self.assertEqual(before_stat.st_atime_ns, after_stat.st_atime_ns)

    def test_shared_helper_consistent_with_destination_preferences(self):
        self.assertTrue(has_path_control_chars("/tmp/a\nb"))
        self.assertTrue(has_path_control_chars("/tmp/a\rb"))
        self.assertTrue(has_path_control_chars("/tmp/a\x00b"))
        self.assertFalse(has_path_control_chars(r"/tmp/a\nb"))
        self.assertFalse(has_path_control_chars(r"/tmp/a\rb"))

        self.assertTrue(valid_destination_preference(r"/tmp/a\nb"))
        self.assertFalse(valid_destination_preference("/tmp/a\nb"))
        self.assertEqual(
            initial_derivative_destination(r"/tmp/a\nb"), r"/tmp/a\nb"
        )
        with self.assertRaises(ValueError):
            initial_derivative_destination("/tmp/a\nb")

    def test_destination_controls_downstream_validation(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from kim_review_ui import DestinationControls

        _app = QApplication.instance() or QApplication([])

        lit_dir = self.root / r"lit\ndest"
        lit_dir.mkdir()
        alias_lit = self.root / "alias_lit_dest"
        alias_lit.symlink_to(lit_dir, target_is_directory=True)

        lf_dir = self.root / "bad\ndest"
        lf_dir.mkdir()
        alias_lf = self.root / "alias_lf_dest"
        alias_lf.symlink_to(lf_dir, target_is_directory=True)

        control = DestinationControls(
            "", str(self.root), "Choose destination", preserve_alias=True
        )
        submitted = []
        control.submitted.connect(submitted.append)

        # Legitimate literal \n directory behind alias is accepted and alias preserved.
        control.entry.setText(str(alias_lit))
        control.submit()
        self.assertEqual(submitted, [str(alias_lit)])

        # Alias pointing to actual newline directory is rejected (not submitted).
        control.entry.setText(str(alias_lf))
        control.submit()
        self.assertEqual(submitted, [str(alias_lit)])


    def test_canonical_absolute_rejects_resolved_control_characters(self):
        for control in ("\n", "\r"):
            with self.subTest(control=repr(control)):
                directory = self.root / ("bad" + control + "parent")
                directory.mkdir()

                alias = self.root / ("alias_" + str(ord(control)))
                alias.symlink_to(directory, target_is_directory=True)

                with self.assertRaises(ValueError):
                    absolute(str(alias / "image.png"))

                with self.assertRaises(ValueError):
                    approved_path(
                        {"operation": "rename", "policy": "create"},
                        str(alias / "image.png"),
                    )

        with self.assertRaises(ValueError):
            absolute(str(self.root / "bad\x00name.png"))

    def test_canonical_absolute_preserves_literal_backslashes(self):
        for literal in (r"\n", r"\r"):
            with self.subTest(literal=literal):
                directory = self.root / ("parent" + literal)
                directory.mkdir()

                alias = self.root / ("alias_" + literal[-1])
                alias.symlink_to(directory, target_is_directory=True)

                filename = "image" + literal + ".png"
                expected = str(directory / filename)

                self.assertEqual(
                    absolute(str(alias / filename)),
                    expected,
                )

                self.assertEqual(
                    approved_path(
                        {"operation": "rename", "policy": "create"},
                        str(alias / filename),
                    ),
                    expected,
                )

    def test_crop_destination_control_characters(self):
        from kim_crop_standalone import CropReview

        validate = CropReview.validate_destination

        self.assertEqual(validate(None, ""), "")

        for control in ("\n", "\r", "\0"):
            with self.subTest(control=repr(control)):
                with self.assertRaises(ValueError):
                    validate(
                        None,
                        str(self.root / ("new" + control + "dir")),
                    )

        for literal in (r"\n", r"\r", r"\0"):
            with self.subTest(literal=literal):
                directory = self.root / ("new" + literal + "dir")

                self.assertEqual(
                    validate(None, str(directory)),
                    str(directory),
                )

                self.assertFalse(directory.exists())

                directory.mkdir()

                self.assertEqual(
                    validate(None, str(directory)),
                    str(directory),
                )

    def test_pdf_source_control_characters(self):
        from kim_pdf_pages import PDFError, validate_pdf_source

        for control in ("\n", "\r", "\0"):
            with self.subTest(control=repr(control)):
                filename = self.root / ("document" + control + ".pdf")

                if control != "\0":
                    filename.write_bytes(b"%PDF-1.7\n")

                with self.assertRaises(PDFError):
                    validate_pdf_source(str(filename))

        for literal in (r"\n", r"\r", r"\0"):
            with self.subTest(literal=literal):
                filename = self.root / ("document" + literal + ".pdf")
                filename.write_bytes(b"%PDF-1.7\n")

                before = filename.stat()

                self.assertIsNotNone(
                    validate_pdf_source(str(filename))
                )

                after = filename.stat()

                self.assertEqual(before.st_atime_ns, after.st_atime_ns)
                self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)
                self.assertEqual(before.st_ctime_ns, after.st_ctime_ns)
                self.assertEqual(before.st_size, after.st_size)

    def test_web_export_source_control_characters(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication, QDialog
        from kim_recipe_core import RecipeError, launch_web_export

        app = QApplication.instance() or QApplication([])

        recipe = {
            "steps": [
                {"op": "image.convert", "format": "jpeg"}
            ],
            "destination": {"path": ""},
        }

        received = []

        class CancelledReview:
            def __init__(self, spec):
                received.append(spec)

            def exec(self):
                return QDialog.Rejected

        with patch(
            "kim_preview.qt_classes",
            return_value=(None, None, CancelledReview),
        ):
            for control in ("\n", "\r", "\0"):
                with self.subTest(control=repr(control)):
                    filename = self.root / ("image" + control + ".png")

                    if control != "\0":
                        filename.write_bytes(b"placeholder")

                    with self.assertRaises(RecipeError):
                        launch_web_export(recipe, [str(filename)])

            self.assertEqual(received, [])

            for literal in (r"\n", r"\r", r"\0"):
                with self.subTest(literal=literal):
                    filename = self.root / ("image" + literal + ".png")
                    filename.write_bytes(b"placeholder")

                    self.assertEqual(
                        launch_web_export(recipe, [str(filename)]),
                        0,
                    )

                    self.assertEqual(
                        received[-1]["files"],
                        [str(filename)],
                    )

            self.assertEqual(len(received), 3)



if __name__ == "__main__":
    unittest.main()
