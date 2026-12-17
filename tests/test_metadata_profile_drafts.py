import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from kim_metadata_editor import (
    BatchEditDialog, Draft, profile_batch_values, _editor_text,
)
from kim_metadata_profiles import default_metadata_profile_document


def profile(fields):
    return {
        "name": "Delivery", "description": "",
        "fields": [{"selector": k, "value": v} for k, v in fields],
    }


class ProfileDraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_values_and_unspecified_fields(self):
        values, count = profile_batch_values(profile([
            ("Title", "Example"), ("Creator", ["Brendan", "Second creator"]),
            ("Copyright", None),
        ]))
        self.assertEqual(values, {
            "title": "Example", "creator": "Brendan\nSecond creator",
        })
        self.assertEqual(count, 1)

    def test_unsupported_qualified_and_conflicting_values_rejected(self):
        for fields in (
            [("GPSLatitude", "42")],
            [("XMP-dc:Title", "Exact source")],
            [("Creator", "One"), ("Artist", "Two")],
            [("Title", ["One", "Two"])],
            [("Creator", ["One\nTwo"])],
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                profile_batch_values(profile(fields))

    def test_load_uses_existing_operations_without_implicit_permissions(self):
        document = default_metadata_profile_document()
        document["profiles"].append(profile([
            ("Title", "Example"), ("Creator", ["Brendan"]), ("Keywords", None),
        ]))
        existing = {"caption": Draft("Replace", "Keep this draft")}
        with patch("kim_settings_file.read_metadata_profile_document",
                   return_value=document):
            dialog = BatchEditDialog(
                ["/tmp/one.jpg", "/tmp/two.jpg"], {}, existing
            )
        try:
            dialog.profile_choice.setCurrentIndex(
                dialog.profile_choice.findText("Delivery")
            )
            self.assertTrue(dialog.profile_load.isEnabled())
            self.assertNotIn("title", dialog.selected_fields())
            dialog.profile_load.click()
            fields = dialog.selected_fields()
            self.assertEqual(fields["title"].operation, "Fill empty")
            self.assertEqual(fields["title"].value, "Example")
            self.assertEqual(fields["caption"].value, "Keep this draft")
            self.assertNotIn("keywords", fields)
            for key in ("title", "creator"):
                self.assertFalse(fields[key].authorize_new_target)
                self.assertFalse(fields[key].batch_preferred_source)
                self.assertFalse(fields[key].sync)
                self.assertFalse(fields[key].create_counterpart)
            dialog.profile_operation.setCurrentIndex(1)
            dialog.profile_load.click()
            self.assertEqual(dialog.selected_fields()["title"].operation, "Replace")
            self.assertEqual(existing["caption"].value, "Keep this draft")
        finally:
            dialog.close()
