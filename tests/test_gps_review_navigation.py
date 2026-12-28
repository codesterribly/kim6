import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import patch
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QWidget, QPushButton
import kim_location_dialog as gps


class MapStub(QWidget):
    def __init__(self, parent=None, **kwargs):
        super().__init__(parent)

    def set_position(self, position, empty_text=""):
        self.position = position

    def stop_requests(self):
        pass


class Owner(QDialog):
    accept = gps.LocationDialog.accept

    def __init__(self):
        super().__init__()
        self.kind = "reduce"
        self.policy = "create"
        self.units = "metric"
        self.proposal_only = self.selection_only = False
        self.worker = None
        self.timer = QTimer(self)
        self.apply_button = QPushButton(self)
        self.accept_after_thumbnails = False
        self.plan = {
            "config": {"kind": "reduce"},
            "approval_digest": "reviewed",
            "entries": [
                {"source": "/tmp/blocked.jpg", "status": "error",
                 "error": "Unsupported location store",
                 "location_before": {"position": [42, -71]}},
                {"source": "/tmp/ready.jpg", "status": "change",
                 "target": "/tmp/ready-location.jpg",
                 "location_before": {"position": [42, -71]},
                 "approved_location": {"position": [42.01, -71.01]}},
            ],
        }
        self.display_entries = self.plan["entries"]

    def config(self):
        return {}

    def engine_kind(self):
        return "reduce"


class GPSReviewNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.maps = patch.object(gps, "LocationMap", MapStub)
        self.maps.start()
        self.addCleanup(self.maps.stop)
        self._widgets = []
        self.addCleanup(self._cleanup_widgets)
        self.owner = self._track(Owner())

    def _track(self, widget):
        self._widgets.append(widget)
        return widget

    def _cleanup_widgets(self):
        from PySide6.QtCore import QEvent
        for widget in reversed(self._widgets):
            widget.close()
            widget.deleteLater()
        self._widgets.clear()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_manual_coordinates_allow_multiple_images(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        config = {
            "method": "manual",
            "latitude": "37.7749",
            "longitude": "-122.4194",
            "altitude": "",
            "direction": "",
        }

        owner = SimpleNamespace(
            files=["first.jpg", "second.jpg"],
            config=lambda: config,
            destination_count=lambda: 2,
            individual_map_mode=lambda: False,
            context=Mock(),
        )

        self.assertTrue(gps.LocationDialog.selection_ready(owner))

        config["latitude"] = "91"
        self.assertFalse(gps.LocationDialog.selection_ready(owner))

        config["latitude"] = ""
        self.assertFalse(gps.LocationDialog.selection_ready(owner))

        config["latitude"] = "37.7749"
        owner.destination_count = lambda: 0
        self.assertFalse(gps.LocationDialog.selection_ready(owner))


    def test_manual_batch_selection_survives_inventory_refresh(self):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QComboBox, QAbstractItemView
        from kim_photo_selection import ImageList

        images = ImageList(self.owner)
        self.addCleanup(images.finish)

        rows = [
            {"source": f"/tmp/{name}.jpg", "caption": "GPS data exists"}
            for name in ("one", "two", "three")
        ]
        paths = [row["source"] for row in rows]
        images.set_entries(rows)
        images.set_batch_selection(True)

        self.assertEqual(
            images.table.selectionMode(),
            QAbstractItemView.ExtendedSelection,
        )
        self.assertEqual(set(images.selected_paths()), set(paths))

        method = self._track(QComboBox())
        method.addItem("Manual Coordinates", "manual")
        method.addItem("Point on Map", "map")

        owner = SimpleNamespace(
            selection_only=True,
            kind="apply",
            files=paths,
            image_list=images,
            method=method,
        )
        owner.manual_selection_mode = lambda: (
            gps.LocationDialog.manual_selection_mode(owner)
        )

        def targets():
            return gps.LocationDialog.selection_target_files(owner)

        images.select_paths([paths[2], paths[0]])
        self.assertEqual(targets(), [paths[0], paths[2]])

        images.set_entries(rows)
        self.assertEqual(targets(), [paths[0], paths[2]])

        images.select_paths([])
        self.assertEqual(targets(), [])

        images.set_entries(rows)
        self.assertEqual(targets(), [])

        images.set_batch_selection(False)
        method.setCurrentIndex(1)
        self.assertEqual(
            images.table.selectionMode(),
            QAbstractItemView.SingleSelection,
        )
        self.assertEqual(targets(), paths)

    def test_dji_review_warning_presentation(self):
        from kim_location_ui import gps_review_warnings

        raw = [
            "Warning: [minor] Possibly incorrect maker notes offsets (fix by -456?)",
            "DJI dependent-thumbnail MPF: EXIF and XMP-drone-dji latitude/longitude will be synchronized; XMP-drone-dji:GpsStatus, AltitudeType, AbsoluteAltitude, and RelativeAltitude remain unchanged.",
            "Independent warning",
        ]
        entry = {
            "status": "change",
            "dji_mpf_apply": True,
            "warnings": list(raw),
        }

        presented = gps_review_warnings(entry)
        self.assertIn("metadata integrity will be verified", presented[0])
        self.assertIn("EXIF and DJI metadata", presented[1])
        self.assertIn("relative altitude will remain unchanged", presented[2])
        self.assertEqual(presented[3], "Independent warning")
        self.assertEqual(entry["warnings"], raw)

        entry["dji_mpf_apply"] = False
        self.assertEqual(gps_review_warnings(entry), raw)

        entry["dji_mpf_apply"] = True
        entry["status"] = "error"
        self.assertEqual(gps_review_warnings(entry), raw)

    def test_partial_review_summary_matches_rows(self):
        from PySide6.QtWidgets import QLabel

        entry = self.owner.plan["entries"][1]
        entry["warnings"] = ["Preservation disclosure"]
        entry["preservation_class"] = "Partial"

        review = self._track(gps.GPSReviewDialog(self.owner))

        self.assertEqual(review.table.item(1, 3).text(), "Partial")
        headings = [label.text() for label in review.findChildren(QLabel)]
        self.assertTrue(
            any(text.startswith("1 Partial; 1 Blocked.") for text in headings),
            headings,
        )

    def test_ready_image_selected_and_blocked_location_unchanged(self):
        review = self._track(gps.GPSReviewDialog(self.owner))
        self.assertEqual(review.table.currentRow(), 1)
        self.assertEqual(
            [review.table.horizontalHeaderItem(i).text()
             for i in range(review.table.columnCount())],
            ["Original", "Planned", "Action", "Status"],
        )
        self.assertEqual(review.table.item(1, 0).text(), "ready.jpg")
        self.assertEqual(
            review.table.item(1, 1).text(), "ready-location.jpg"
        )
        self.assertFalse(hasattr(review, "filename"))
        review.table.selectRow(0)
        self.assertEqual(review.table.item(0, 1).text(), "No output")
        self.assertEqual(review.table.item(0, 1).text(), "No output")
        self.assertEqual(review.table.item(0, 2).text(), "No output")
        self.assertEqual(review.map_panels[1][0].position, [42, -71])
        self.assertIn("Unchanged", review.map_panels[1][1].text())

    def test_planned_filename_refreshes_for_unselected_row(self):
        review = self._track(gps.GPSReviewDialog(self.owner))

        review.table.selectRow(0)
        review.entries[1]["target"] = "/tmp/other/ready-location-2.jpg"
        review.refresh_planned_names()

        self.assertEqual(review.table.currentRow(), 0)
        self.assertEqual(
            review.table.item(1, 1).text(), "ready-location-2.jpg"
        )
        self.assertEqual(
            review.table.item(1, 1).toolTip(),
            "/tmp/other/ready-location-2.jpg",
        )
        self.assertEqual(review.table.item(0, 1).text(), "No output")

    def test_back_returns_to_settings_without_reentrant_review(self):
        original = gps.GPSReviewDialog
        reviews = []

        def create(owner):
            review = self._track(original(owner))
            reviews.append(review)
            QTimer.singleShot(0, owner.accept)
            QTimer.singleShot(20, review.back_button.click)
            QTimer.singleShot(1000, review.reject)
            return review

        with patch.object(gps, "GPSReviewDialog", side_effect=create), \
             patch("kim_location.location_execution_plan") as execute:
            self.owner.accept()
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0].result(), original.BACK)
        self.assertFalse(self.owner._reduction_review_open)
        self.assertIsNone(self.owner._reduction_review_digest)
        self.assertFalse(self.owner.accept_after_thumbnails)
        self.assertTrue(self.owner.isVisible())
        execute.assert_not_called()

    def _destination_review(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from kim_location import approval_digest
        from kim_preview import base_entry, finish_entry

        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root = Path(workspace.name)
        entries = []
        for directory in (root / "first", root / "second"):
            directory.mkdir()
            source = directory / "image.jpg"
            source.write_bytes(b"original")
            entry = base_entry(str(source))
            finish_entry(entry, str(directory / "image-location.jpg"), "create")
            entry["rows"] = [["", "Output policy / destination", "", "", ""]]
            entries.append(entry)
        self.owner.plan = {
            "operation": "location", "total": len(entries), "policy": "create",
            "config": {"kind": "reduce"}, "entries": entries, "dependencies": [],
        }
        self.owner.plan["approval_digest"] = approval_digest(self.owner.plan)
        self.owner.display_entries = entries
        return root, self._track(gps.GPSReviewDialog(self.owner))

    def _choose_directory(self, review, path):
        with patch.object(gps.QFileDialog, "getExistingDirectory", return_value=str(path)):
            review.destination_controls.choose.click()

    def _button(self, review, label):
        return next(button for button in review.findChildren(QPushButton) if button.text() == label)

    def test_invalid_directory_disables_apply_until_valid_destination_is_submitted(self):
        root, review = self._destination_review()
        original = self.owner.plan
        apply = self._button(review, "Apply Changes")
        self.assertTrue(apply.isEnabled())
        with patch.object(gps.QMessageBox, "warning"):
            self._choose_directory(review, root / "missing")
        self.assertFalse(apply.isEnabled())
        self.assertIn("existing writable directory", review.destination_controls.feedback.text())
        self.assertIs(self.owner.plan, original)
        review.accept()
        self.assertEqual(review.result(), QDialog.Rejected)

        self._choose_directory(review, root)
        self.assertTrue(apply.isEnabled())
        self.assertIsNot(self.owner.plan, original)

    def test_changed_alias_numbers_collisions_and_beside_restores_mixed_sources(self):
        from kim_location import location_execution_plan

        root, review = self._destination_review()
        original = self.owner.plan
        physical = root / "shared destination"
        physical.mkdir()
        alias = root / "shared alias"
        alias.symlink_to(physical, target_is_directory=True)
        contender = physical / "image-location.jpg"
        contender.write_bytes(b"occupied")

        self._choose_directory(review, alias)
        targets = [str(alias / f"image-location-{number}.jpg") for number in (1, 2)]
        changed = location_execution_plan(self.owner.plan)
        self.assertEqual([entry["target"] for entry in changed["entries"]], targets)
        self.assertEqual([entry["publication"] for entry in changed["entries"]], ["create", "create"])
        self.assertEqual([review.table.item(i, 1).toolTip() for i in (0, 1)], targets)
        self.assertNotEqual(changed["approval_digest"], original["approval_digest"])
        self.assertEqual(contender.read_bytes(), b"occupied")

        redirected = root / "different directory"
        redirected.mkdir()
        alias.unlink()
        alias.symlink_to(redirected, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Destination changed after preview"):
            location_execution_plan(changed)

        review.destination_controls.beside.click()
        self.assertEqual(review.destination_controls.entry.text(), "")
        restored = location_execution_plan(self.owner.plan)
        self.assertEqual(restored["approval_digest"], original["approval_digest"])
        self.assertEqual(restored["entries"][0]["target"], str(root / "first/image-location.jpg"))
        self.assertEqual(restored["entries"][1]["target"], str(root / "second/image-location.jpg"))
        self._button(review, "Apply Changes").click()
        self.assertEqual(review.result(), QDialog.Accepted)

    def test_unchanged_destination_preserves_reviewed_paths_and_detects_late_collision(self):
        from pathlib import Path

        root, review = self._destination_review()
        self._choose_directory(review, root)
        plan = self.owner.plan
        self._choose_directory(review, root)
        self.assertIs(self.owner.plan, plan)
        apply = self._button(review, "Apply Changes")
        self.assertTrue(apply.isEnabled())
        target = Path(plan["entries"][0]["target"])
        target.write_bytes(b"late collision")
        self._choose_directory(review, root)
        self.assertFalse(apply.isEnabled())
        self.assertIn("Destination changed after preview", review.destination_controls.feedback.text())
        self.assertEqual(target.read_bytes(), b"late collision")
        self.assertIs(self.owner.plan, plan)

    def test_failed_replan_keeps_the_old_plan_and_blocks_apply(self):
        from pathlib import Path

        root, review = self._destination_review()
        original = self.owner.plan
        Path(original["entries"][1]["source"]).write_bytes(b"changed source")
        self._choose_directory(review, root)
        self.assertIs(self.owner.plan, original)
        self.assertFalse(self._button(review, "Apply Changes").isEnabled())
        self.assertIn("Source changed after preview", review.destination_controls.feedback.text())
        self.assertEqual(review.destination_controls.entry.text(), str(root))

    def test_back_and_cancel_discard_pending_destination_edits(self):
        from PySide6.QtTest import QTest

        root, review = self._destination_review()
        shared = root / "chosen"
        shared.mkdir()
        self._choose_directory(review, shared)
        current = self.owner.plan

        review.destination_controls.entry.setText(str(root))
        self._button(review, "Back").click()
        self.assertEqual(review.result(), gps.GPSReviewDialog.BACK)

        reopened = self._track(gps.GPSReviewDialog(self.owner))
        self.assertEqual(reopened.destination_controls.entry.text(), str(shared))
        reopened.destination_controls.entry.setText(str(root))
        self._button(reopened, "Cancel").click()
        self.assertEqual(reopened.result(), QDialog.Rejected)
        QTest.qWait(325)
        self.assertIs(self.owner.plan, current)
        self.assertFalse(list(shared.iterdir()))
