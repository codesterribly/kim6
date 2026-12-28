"""Verify inline GPS selection without metadata publication."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kim_location_dialog import LocationDialog
from kim_location_map import TileMap, world_point


class GPSInlineSelectionTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def owner(self):
        path = "/images/source.jpg"

        owner = SimpleNamespace(
            selection_only=True,
            individual_map_mode=Mock(return_value=True),
            image_drafts={},
            refresh_draft_controls=Mock(),
            schedule_plan=Mock(),
            update_visual=Mock(),
            image_list=Mock(),
            worker=None,
            plan={"entries": []},
        )

        owner.image_list.current_path.return_value = path
        owner.image_list.selected_paths.return_value = [path]
        owner.map_targets = lambda: LocationDialog.map_targets(owner)
        owner.apply_selected_map_point = lambda point: (
            LocationDialog.apply_selected_map_point(owner, point)
        )

        entry = {
            "source": path,
            "location_before": {"position": [42.0, -71.0]},
        }

        owner.display_entries = [entry]

        owner.draft_position = lambda name: (
            [
                float(owner.image_drafts[name]["latitude"]),
                float(owner.image_drafts[name]["longitude"]),
            ]
            if name in owner.image_drafts else None
        )

        owner.apply_individual_map_point = (
            lambda path, entry, point, **kwargs:
            LocationDialog.apply_individual_map_point(
                owner, path, entry, point, **kwargs
            )
        )

        return owner, path, entry

    def test_inline_selection_registers_draft(self):
        owner, path, entry = self.owner()

        with patch(
            "kim_location_dialog.blocked_destination",
            return_value=None,
        ):
            LocationDialog.select_inline_map_point(
                owner, [40.0, -3.0]
            )

        self.assertEqual(
            owner.draft_position(path), [40.0, -3.0]
        )

        owner.schedule_plan.assert_called_once()
        owner.refresh_draft_controls.assert_called_once()

    def test_map_point_applies_only_to_selected_paths(self):
        owner, first, entry = self.owner()
        second = "/other/source.jpg"
        third = "/third/source.jpg"
        owner.display_entries += [
            {"source": second, "location_before": {"position": [41.0, -72.0]}},
            {"source": third, "location_before": {"position": [43.0, -73.0]}},
        ]
        owner.image_list.selected_paths.return_value = [first, second]
        with patch("kim_location_dialog.blocked_destination", return_value=None):
            LocationDialog.select_inline_map_point(owner, [40.0, -3.0])

        self.assertEqual(set(owner.image_drafts), {first, second})
        self.assertEqual(owner.draft_position(first), [40.0, -3.0])
        self.assertEqual(owner.draft_position(second), [40.0, -3.0])
        owner.schedule_plan.assert_called_once()
        owner.refresh_draft_controls.assert_called_once()

    def test_blocked_selection_leaves_all_drafts_untouched(self):
        owner, first, entry = self.owner()
        second = "/other/source.jpg"
        owner.display_entries.append(
            {"source": second, "location_before": {"position": [41.0, -72.0]}}
        )
        owner.image_list.selected_paths.return_value = [first, second]

        def blocked(item, inspecting):
            return "Unsupported" if item["source"] == second else None

        with patch("kim_location_dialog.blocked_destination", side_effect=blocked):
            LocationDialog.select_inline_map_point(owner, [40.0, -3.0])

        self.assertFalse(owner.image_drafts)
        owner.schedule_plan.assert_not_called()

    def test_original_location_clears_draft(self):
        owner, path, entry = self.owner()

        with patch(
            "kim_location_dialog.blocked_destination",
            return_value=None,
        ):
            owner.apply_individual_map_point(
                path, entry, [40.0, -3.0]
            )
            owner.apply_individual_map_point(
                path, entry, [42.0, -71.0]
            )

        self.assertNotIn(path, owner.image_drafts)

    def test_blocked_image_rejects_selection(self):
        owner, path, entry = self.owner()

        with patch(
            "kim_location_dialog.blocked_destination",
            return_value="Unsupported",
        ):
            LocationDialog.select_inline_map_point(
                owner, [40.0, -3.0]
            )

        self.assertFalse(owner.image_drafts)
        owner.schedule_plan.assert_not_called()

    def test_alternate_method_rejects_selection(self):
        owner, path, entry = self.owner()
        owner.individual_map_mode.return_value = False

        LocationDialog.select_inline_map_point(
            owner, [40.0, -3.0]
        )

        self.assertFalse(owner.image_drafts)
        owner.schedule_plan.assert_not_called()

    def test_read_only_click_does_not_select(self):
        canvas = TileMap(interactive=False, persistent=False)

        try:
            canvas.resize(400, 400)
            canvas.set_position([42.0, -71.0])

            selected = []
            canvas.position_changed.connect(selected.append)

            QTest.mouseClick(
                canvas, Qt.LeftButton,
                pos=QPoint(200, 200),
            )

            self.assertFalse(selected)

        finally:
            canvas.stop_requests()
            canvas.close()

    def test_navigation_requires_explicit_assignment(self):
        canvas = TileMap(interactive=False, persistent=False)

        try:
            canvas.resize(400, 400)
            original = [42.0, -71.0]

            canvas.set_position(original)
            canvas.set_interactive(True)

            selected = []
            canvas.position_changed.connect(selected.append)

            canvas.centre = world_point(
                [40.0, -3.0], canvas.zoom
            )
            canvas.reposition()

            QTest.mouseClick(
                canvas, Qt.LeftButton,
                pos=QPoint(240, 220),
            )

            self.assertFalse(selected)
            self.assertEqual(canvas.selected, original)

            zoom_before = canvas.zoom

            QTest.mouseDClick(
                canvas, Qt.LeftButton,
                pos=QPoint(200, 200),
            )

            self.assertEqual(canvas.zoom, zoom_before + 1)
            self.assertFalse(selected)
            self.assertEqual(canvas.selected, original)

            # Tile completion and view refresh must not assign GPS.
            canvas.map_changed()
            canvas.reposition()
            QApplication.processEvents()

            self.assertFalse(selected)
            self.assertEqual(canvas.selected, original)

            canvas.centre = world_point(
                [40.0, -3.0], canvas.zoom
            )

            canvas.select_center()

            self.assertEqual(len(selected), 1)
            self.assertAlmostEqual(selected[0][0], 40.0)
            self.assertAlmostEqual(selected[0][1], -3.0)

            canvas.set_interactive(False)
            canvas.select_center()

            self.assertEqual(len(selected), 1)

        finally:
            canvas.stop_requests()
            canvas.close()


    def test_pending_plan_does_not_clear_marker(self):
        owner, path, entry = self.owner()

        owner.proposal_only = False
        owner.accept_after_thumbnails = False
        owner.report_copy = Mock()
        owner.report_map = Mock()
        owner.location_map = Mock()
        owner.refresh_report_edit_action = Mock()
        owner.apply_button = Mock()
        owner.timer = Mock()
        owner.refresh_inspector = Mock()

        LocationDialog.schedule_plan(owner)

        self.assertIsNone(owner.plan)
        owner.location_map.set_position.assert_not_called()
        owner.apply_button.setEnabled.assert_called_once_with(False)
        owner.timer.start.assert_called_once()

    def test_rounded_coordinates_preserve_viewport(self):
        canvas = TileMap(interactive=True, persistent=False)

        try:
            canvas.resize(400, 400)
            canvas.zoom = 9

            position = [
                42.50572038009716,
                -72.05355853090546,
            ]

            canvas.set_position(position)

            canvas.centre = world_point(
                [40.0, -75.0], canvas.zoom
            )
            center = QPointF(canvas.centre)

            canvas.set_position([
                round(value, 12) for value in position
            ])

            self.assertEqual(canvas.zoom, 9)
            self.assertEqual(canvas.centre, center)
            self.assertEqual(canvas.selected, position)

        finally:
            canvas.stop_requests()
            canvas.close()

    def test_pending_selection_preserves_navigation(self):
        canvas = TileMap(interactive=True, persistent=False)

        try:
            canvas.resize(400, 400)
            canvas.zoom = 9
            canvas.set_position([42.0, -71.0])

            selected = []
            canvas.position_changed.connect(selected.append)

            canvas.selection_available = False
            canvas.centre = world_point(
                [40.0, -3.0], canvas.zoom
            )
            center = QPointF(canvas.centre)

            canvas.select_center()

            self.assertFalse(selected)
            self.assertTrue(canvas.interactive)
            self.assertEqual(canvas.zoom, 9)
            self.assertEqual(canvas.centre, center)
            self.assertEqual(canvas.selected, [42.0, -71.0])

            canvas.selection_available = True
            canvas.select_center()

            self.assertEqual(len(selected), 1)
            self.assertEqual(canvas.zoom, 9)
            self.assertEqual(canvas.centre, center)

        finally:
            canvas.stop_requests()
            canvas.close()


if __name__ == "__main__":
    unittest.main()
