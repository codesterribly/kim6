"""Reviewed GPS removal shortcuts."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication

import kim_metadata_workflow as workflow

from kim_location_dialog import LocationDialog
from kim_metadata_browser import gps_removal_button


class GPSRemovalShortcutTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_removal_uses_existing_workflow(self):
        with patch.object(workflow, "run", return_value=0) as run:
            result = workflow.remove_gps_from_images(
                ["/tmp/example.jpg"]
            )

        self.assertEqual(result, 0)
        run.assert_called_once()

        args = run.call_args.args[0]

        self.assertEqual(args.command, "stripmeta")
        self.assertEqual(args.mode, "gps")
        self.assertFalse(args.remove_ai)
        self.assertEqual(args.files, ["/tmp/example.jpg"])
        self.assertEqual(run.call_args.kwargs, {"force_create": True})

    def test_empty_selection(self):
        with patch.object(workflow, "run") as run:
            self.assertEqual(workflow.remove_gps_from_images([]), 130)

        run.assert_not_called()

    def test_viewer_dispatch(self):
        owner = SimpleNamespace(
            report_action_targets=Mock(
                return_value=(["/tmp/example.jpg"], "")
            ),
            refresh_report_edit_action=Mock(),
            run_report_operation=Mock(),
        )

        LocationDialog.remove_report_gps(owner)

        owner.report_action_targets.assert_called_once_with(remove=True)
        owner.run_report_operation.assert_called_once_with(
            "remove-gps", ["/tmp/example.jpg"]
        )

    def test_unavailable_viewer_selection(self):
        owner = SimpleNamespace(
            report_action_targets=Mock(
                return_value=([], "Wait for GPS inspection.")
            ),
            refresh_report_edit_action=Mock(),
            run_report_operation=Mock(),
        )

        LocationDialog.remove_report_gps(owner)

        owner.run_report_operation.assert_not_called()

    def test_browser_button_dispatches_exact_image(self):
        owner = SimpleNamespace(remove_gps_from_browser=Mock())
        context = SimpleNamespace(
            path="/tmp/example.jpg",
            position=[42.0, -71.0],
        )

        button = gps_removal_button(owner, context)
        self.assertIsNotNone(button)

        button.click()

        owner.remove_gps_from_browser.assert_called_once_with(
            context.path
        )

        button.deleteLater()

    def test_missing_coordinates_do_not_offer_removal(self):
        owner = SimpleNamespace(remove_gps_from_browser=Mock())
        context = SimpleNamespace(
            path="/tmp/example.jpg",
            position=None,
        )

        self.assertIsNone(gps_removal_button(owner, context))

    def test_editor_does_not_receive_browser_removal_button(self):
        context = SimpleNamespace(
            path="/tmp/example.jpg",
            position=[42.0, -71.0],
        )

        self.assertIsNone(
            gps_removal_button(SimpleNamespace(), context)
        )


if __name__ == "__main__":
    unittest.main()
