"""Native selection admission without a dispatcher subprocess."""

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/bin"))

from PySide6.QtWidgets import QApplication, QDialog

import kim_selection
from kim_process import open_inspection_fd


def signature(path):
    with os.fdopen(open_inspection_fd(path), "rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").digest()

    info = Path(path).stat()

    return (
        info.st_dev, info.st_ino, info.st_size,
        info.st_atime_ns, info.st_mtime_ns,
        info.st_ctime_ns, digest,
    )


class NativeSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(
            prefix="kimng-native-selection-"
        )
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        self.first = self.root / "first 雪 image.png"
        self.second = self.root / "-second image.png"
        self.pdf = self.root / "document.jpg"

        for path in (self.first, self.second):
            subprocess.run(
                ["magick", "-size", "8x8", "xc:red", str(path)],
                check=True, capture_output=True, timeout=20,
            )

        # Qualification is content-based, not extension-based.
        self.pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

        self.files = list(map(str, (
            self.first, self.pdf, self.second, self.first,
        )))

        self.expected = list(map(str, (
            self.first, self.second, self.first,
        )))

        self.before = {
            path: signature(path)
            for path in (self.first, self.second, self.pdf)
        }

        notice = patch.object(kim_selection, "notify_selection")
        self.notice = notice.start()
        self.addCleanup(notice.stop)

    def tearDown(self):
        for path, expected in self.before.items():
            self.assertEqual(signature(path), expected)

    def test_qualified_arguments_preserve_order_and_duplicates(self):
        for command in (
            "crop", "overlay",
            "location-gpx", "location-copy",
            "location-apply", "location-reduce",
            "location-report", "photo-story",
        ):
            for separator in ([], ["--"]):
                with self.subTest(
                    command=command, separator=separator
                ):
                    result = kim_selection.qualify_arguments(
                        command, separator + self.files
                    )

                    self.assertEqual(
                        result, separator + self.expected
                    )

    def test_pdf_only_selection_returns_no_work(self):
        for command in (
            "crop", "overlay", "location-report",
            "photo-story",
        ):
            self.assertIsNone(
                kim_selection.qualify_arguments(
                    command, ["--", str(self.pdf)]
                )
            )

    def test_crop_and_overlay_entry_points_qualify_operands(self):
        import kim_image_ops_dialog as operations

        for operation in ("crop", "overlay"):
            with self.subTest(operation=operation):
                argv = [
                    "kim_image_ops_dialog.py",
                    operation, "--", *self.files,
                ]

                with patch.object(
                    operations, "ImageOperationDialog"
                ) as dialog, patch.object(sys, "argv", argv):
                    dialog.return_value.exec.return_value = (
                        QDialog.Rejected
                    )

                    operations.main()

                    dialog.assert_called_once()

                    self.assertEqual(
                        dialog.call_args.args[1], self.expected
                    )

    def test_crop_and_overlay_pdf_only_never_construct_dialog(self):
        import kim_image_ops_dialog as operations

        for operation in ("crop", "overlay"):
            argv = [
                "kim_image_ops_dialog.py",
                operation, "--", str(self.pdf),
            ]

            with patch.object(
                operations, "ImageOperationDialog"
            ) as dialog, patch.object(sys, "argv", argv):

                self.assertEqual(operations.main(), 0)
                dialog.assert_not_called()

    def test_location_entry_points_preserve_filtered_arguments(self):
        import kim_location_dialog as location

        for kind in ("gpx", "copy", "apply", "reduce", "report"):
            argv = [
                "kim_location_dialog.py",
                kind, "--", *self.files,
            ]

            with self.subTest(kind=kind), patch.object(
                location, "check_graphical_session"
            ), patch.object(
                location, "QApplication",
                return_value=self.app,
            ), patch.object(
                location, "run_location", return_value=130
            ) as launch, patch.object(sys, "argv", argv):

                self.assertEqual(location.main(), 130)

                launch.assert_called_once_with(
                    kind, ["--", *self.expected]
                )

    def test_location_pdf_only_never_starts_operation(self):
        import kim_location_dialog as location

        argv = [
            "kim_location_dialog.py",
            "report", "--", str(self.pdf),
        ]

        with patch.object(
            location, "check_graphical_session"
        ), patch.object(
            location, "QApplication",
            return_value=self.app,
        ), patch.object(
            location, "run_location"
        ) as launch, patch.object(sys, "argv", argv):

            self.assertEqual(location.main(), 0)
            launch.assert_not_called()

    def test_photo_story_qualifies_selection_and_strips_separator(self):
        import kim_photo_story_dialog as story

        with patch.object(
            story, "QApplication", return_value=self.app
        ), patch.object(
            story, "PhotoStoryDialog"
        ) as dialog:

            dialog.return_value.exec.return_value = (
                QDialog.Rejected
            )

            result = story.main(["--", *self.files])

            self.assertEqual(result, QDialog.Rejected)

            dialog.assert_called_once_with(self.expected)

    def test_photo_story_pdf_only_never_constructs_dialog(self):
        import kim_photo_story_dialog as story

        with patch.object(story, "PhotoStoryDialog") as dialog:
            self.assertEqual(
                story.main(["--", str(self.pdf)]), 0
            )
            dialog.assert_not_called()

    def test_unsafe_selection_fails_protected_inspection(self):
        alias = self.root / "alias.png"
        alias.symlink_to(self.first)

        with self.assertRaises(OSError):
            kim_selection.qualify_arguments(
                "crop", ["--", str(alias)]
            )


    def test_extension_entrypoint_preserves_qualified_selection(self):
        import kim_extensions_dialog as extensions

        with patch.object(
            extensions, "run_selection", return_value=130
        ) as launch, patch.object(
            sys, "argv",
            ["kim_extensions_dialog.py", "--", *self.files]
        ):
            self.assertEqual(extensions.main(), 130)
            launch.assert_called_once_with(self.expected)

    def test_extension_entrypoint_accepts_real_directory(self):
        import kim_extensions_dialog as extensions

        with patch.object(
            extensions, "run_selection", return_value=130
        ) as launch, patch.object(
            sys, "argv",
            [
                "kim_extensions_dialog.py",
                "--directory", str(self.root),
            ]
        ):
            self.assertEqual(extensions.main(), 130)
            launch.assert_called_once_with([str(self.root)])

    def test_extension_entrypoint_rejects_symlink_directory(self):
        import kim_extensions_dialog as extensions

        directory = self.root / "real"
        directory.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(directory, target_is_directory=True)

        with patch.object(
            extensions, "run_selection"
        ) as launch, patch.object(
            sys, "argv",
            [
                "kim_extensions_dialog.py",
                "--directory", str(alias),
            ]
        ):
            with self.assertRaises(ValueError):
                extensions.main()

            launch.assert_not_called()

    def test_extension_entrypoint_pdf_only_does_not_scan(self):
        import kim_extensions_dialog as extensions

        with patch.object(
            extensions, "run_selection"
        ) as launch, patch.object(
            sys, "argv",
            [
                "kim_extensions_dialog.py",
                "--", str(self.pdf),
            ]
        ):
            self.assertEqual(extensions.main(), 0)
            launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
