"""Focused tests for shared preservation classifications."""

import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1] / "src" / "bin"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kim_review_classification import classify_row


def row(*, warnings=None, problems=None, cancelled=False):
    return SimpleNamespace(
        warnings=list(warnings or []),
        problems=list(problems or []),
        properties={"_cancelled": cancelled},
    )


class PreservationClassificationTests(unittest.TestCase):
    def test_full(self):
        self.assertEqual(classify_row(row()), "Ready")

    def test_partial(self):
        self.assertEqual(
            classify_row(row(warnings=["Gain map re-encoded"])),
            "Partial",
        )

    def test_multiple_warnings_remain_one_partial(self):
        self.assertEqual(
            classify_row(row(warnings=["C2PA removed", "Gain map re-encoded"])),
            "Partial",
        )

    def test_blocked_overrides_warnings(self):
        self.assertEqual(
            classify_row(row(
                warnings=["Metadata change"],
                problems=["Invalid MPF references"],
            )),
            "Blocked",
        )

    def test_cancelled_excluded(self):
        self.assertIsNone(classify_row(row(cancelled=True)))

    def test_runner_classifies_only_changed_rows(self):
        from PySide6.QtCore import QObject, Signal
        from PySide6.QtWidgets import QApplication
        from kim_recipe_core import PreviewRow
        from kim_recipe_run import RunRecipeDialog
        from test_recipes import recipe

        class Inspection(QObject):
            started = Signal(str, int, int)
            completed = Signal(object, int)

        class Inventory(dict):
            visits = 0

            def values(self):
                self.visits += len(self)
                return super().values()

        app = QApplication.instance() or QApplication([])
        files = [f'/tmp/runner-{i}.png' for i in range(5)]
        dialog = RunRecipeDialog(None, files)
        self.addCleanup(dialog.deleteLater)
        dialog.recipe = dialog.execution_recipe = recipe()
        dialog.runner_phase = 'review'
        dialog.inputs.setCurrentItem(None)
        dialog.rows = Inventory()
        feed = Inspection()
        feed.generation = dialog.generation
        feed.started.connect(dialog.preflight_started)
        feed.completed.connect(dialog.inspected)
        dialog.preflight_batch_started = 0
        rows = [
            PreviewRow(files[0]),
            PreviewRow(files[1], warnings=['C2PA removed']),
            PreviewRow(files[2], warnings=['C2PA removed', 'Gain map re-encoded']),
            PreviewRow(files[3], problems=['Invalid MPF']),
            PreviewRow(files[4], properties={'_cancelled': True}),
        ]
        for index, result in enumerate(rows):
            feed.started.emit(result.source, index + 1, len(files))
            dialog.refresh_preflight_status()
            feed.completed.emit(result, index)
        self.assertEqual(dialog.summary.text(), '1 Full; 2 Partial; 1 Blocked.')
        self.assertEqual((dialog.ready_count, dialog.problem_count), (3, 1))
        self.assertEqual(dialog.rows.visits, 0)
        self.assertFalse(dialog.run_button.isEnabled())
        dialog.status_filter.setCurrentText('Blocked')
        self.assertTrue(dialog.inputs.source_item(1).isHidden())
        feed.completed.emit(rows[1], 1)
        feed.completed.emit(PreviewRow(files[1], problems=['Blocked']), 1)
        self.assertFalse(dialog.inputs.source_item(1).isHidden())
        self.assertEqual(dialog.summary.text(), '1 Full; 1 Partial; 2 Blocked.')
        feed.completed.emit(PreviewRow(files[2]), 2)
        self.assertFalse(dialog.warning_view.groups.categories)
        feed.completed.emit(PreviewRow(files[3]), 3)
        self.assertEqual((dialog.ready_count, dialog.problem_count), (3, 1))
        feed.started.emit(files[4], 5, 5)
        self.assertTrue(dialog.summary.text().startswith('3 Full; 0 Partial; 1 Blocked.'))
        dialog.reviewed_generation = dialog.generation
        dialog.approved_indices = (0, 2, 3)
        dialog.update_summary()
        self.assertFalse(dialog.run_button.isEnabled())
        dialog.approved_plan = (object(),)
        dialog.update_summary()
        self.assertTrue(dialog.run_button.isEnabled())
        dialog.invalidate_preflight()
        self.assertFalse(dialog.run_button.isEnabled())
        feed.completed.emit(rows[1], 1)
        self.assertFalse(dialog.rows)
        feed.generation = dialog.generation
        feed.completed.emit(rows[0], 0)
        self.assertEqual(dialog.summary.text(), '1 Full; 0 Partial; 0 Blocked.')
        self.assertFalse(dialog.run_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
