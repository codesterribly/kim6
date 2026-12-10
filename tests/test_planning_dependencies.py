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
            "from kim_preview import verify_plan, publish_reviewed_derivative",
            "kim_image_encoding", "PySide6",
        )

    def test_shared_video_process_imports_without_preview(self):
        self.assert_imports_without(
            "from kim_video_process import protected_video_command",
            "kim_preview", "kim_image_encoding", "PySide6",
        )

    def test_destination_allocation_imports_without_preview(self):
        self.assert_imports_without(
            "from kim_destination import allocate_derivative, verify_entry",
            "kim_preview", "kim_image_encoding", "PySide6",
        )
