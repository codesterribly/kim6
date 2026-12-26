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
        self.owner = Owner()
        self.addCleanup(self.owner.close)

    def test_partial_review_summary_matches_rows(self):
        from PySide6.QtWidgets import QLabel

        entry = self.owner.plan["entries"][1]
        entry["warnings"] = ["Preservation disclosure"]
        entry["preservation_class"] = "Partial"

        review = gps.GPSReviewDialog(self.owner)
        self.addCleanup(review.close)

        self.assertEqual(review.table.item(1, 2).text(), "Partial")
        headings = [label.text() for label in review.findChildren(QLabel)]
        self.assertTrue(
            any(text.startswith("1 Partial; 1 Blocked.") for text in headings),
            headings,
        )

    def test_ready_image_selected_and_blocked_location_unchanged(self):
        review = gps.GPSReviewDialog(self.owner)
        self.addCleanup(review.close)
        self.assertEqual(review.table.currentRow(), 1)
        self.assertEqual(review.filename.text(), "ready-location.jpg")
        review.table.selectRow(0)
        self.assertEqual(review.table.item(0, 1).text(), "No output")
        self.assertIn("excluded", review.filename.placeholderText())
        self.assertEqual(review.map_panels[1][0].position, [42, -71])
        self.assertIn("Unchanged", review.map_panels[1][1].text())

    def test_back_returns_to_settings_without_reentrant_review(self):
        original = gps.GPSReviewDialog
        reviews = []

        def create(owner):
            review = original(owner)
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
