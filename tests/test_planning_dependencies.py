"""Headless planning is usable without image encoders or review presentation."""
from pathlib import Path
import subprocess
import sys
import unittest


class PlanningDependencyTests(unittest.TestCase):
    def assert_imports_without(self, statement, *unavailable):
        script = "\n".join([
            "import sys",
            *(f"sys.modules[{name!r}] = None" for name in unavailable),
            statement,
        ])
        result = subprocess.run(
            [sys.executable, "-B", "-c", script],
            cwd=Path(__file__).resolve().parents[1] / "src/bin",
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_review_guards_import_without_encoding(self):
        self.assert_imports_without(
            "from kim_plan_validation import verify_plan",
            "kim_preview", "kim_image_encoding", "PySide6",
        )

    def test_reviewed_executors_import_without_preview(self):
        for module in ("kim_metadata_execution", "kim_date_execution", "kim_compress_core"):
            with self.subTest(module=module):
                self.assert_imports_without(f"import {module}", "kim_preview", "PySide6")

    def test_shared_video_process_imports_without_preview(self):
        self.assert_imports_without(
            "from kim_video_process import protected_video_command",
            "kim_preview", "kim_image_encoding", "PySide6",
        )

    def test_destination_and_publication_import_without_preview(self):
        self.assert_imports_without(
            "from kim_destination import (allocate_derivative, verify_entry, "
            "publish_reviewed_derivative, PostPublicationDurabilityError)",
            "kim_preview", "kim_image_encoding", "PySide6",
        )

    def test_headless_publication_consumers_import_without_preview(self):
        for module in (
            "kim_composition",
            "kim_metadata_publication",
            "kim_video_workflow",
            "kim_video_audio",
            "kim_video_convert",
            "kim_video_frames",
            "kim_video_gif",
        ):
            with self.subTest(module=module):
                self.assert_imports_without(
                    f"import {module}", "kim_preview", "kim_image_encoding", "PySide6"
                )
