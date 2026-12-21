import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
import kim_settings_dialog as settings
from kim_metadata_profiles import (
    PROFILE_DOCUMENT_BYTES,
    decode_metadata_profile_document,
    default_metadata_profile_document,
)


class ProfileTransferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.tab = settings.MetadataProfilesTab(dict(settings.DEFAULTS))
        self.addCleanup(self.tab.deleteLater)

    def document(self, name="Artist"):
        return {
            **default_metadata_profile_document(),
            "profiles": [{
                "name": name, "description": "Exact source",
                "fields": [{"selector": "IFD0:Artist", "value": "Brendan"}],
            }],
        }

    def import_file(self, path):
        with patch.object(
            settings.QFileDialog, "getOpenFileName",
            return_value=(str(path), ""),
        ):
            self.tab.import_profiles()

    def test_round_trip_preserves_exact_selectors_and_values(self):
        destination = self.root / "profiles.json"
        document = self.document()
        settings.export_metadata_profiles(document, destination)
        self.assertEqual(
            document,
            decode_metadata_profile_document(destination.read_text()),
        )
        self.import_file(destination)
        self.assertEqual(document, self.tab.candidate())
        self.assertEqual("Artist", self.tab.selector.currentData())
        self.assertIn("pending", self.tab.transfer_status.text())

    def test_export_refuses_existing_file(self):
        destination = self.root / "existing.json"
        destination.write_text("original")
        with self.assertRaises(FileExistsError):
            settings.export_metadata_profiles(self.document(), destination)
        self.assertEqual("original", destination.read_text())
        self.assertFalse(list(self.root.glob(".kimng-export-*")))

    def test_collision_is_renamed_without_replacing_existing_profile(self):
        self.tab.load_document(self.document())
        destination = self.root / "profiles.json"
        destination.write_text(json.dumps(self.document()))
        with patch.object(
            settings.QInputDialog, "getText",
            return_value=("Imported artist", True),
        ):
            self.import_file(destination)
        profiles = self.tab.candidate()["profiles"]
        self.assertEqual(["Artist", "Imported artist"], [
            profile["name"] for profile in profiles
        ])

    def test_cancelled_collision_leaves_pending_document_unchanged(self):
        original = self.document()
        self.tab.load_document(original)
        incoming = self.document("New profile")
        incoming["profiles"].extend(self.document()["profiles"])
        destination = self.root / "profiles.json"
        destination.write_text(json.dumps(incoming))
        with patch.object(
            settings.QInputDialog, "getText", return_value=("", False),
        ):
            self.import_file(destination)
        self.assertEqual(original, self.tab.candidate())

    def test_oversized_and_duplicate_key_imports_are_rejected(self):
        original = self.tab.candidate()
        destination = self.root / "invalid.json"
        for content in (
            b" " * (PROFILE_DOCUMENT_BYTES + 1),
            b'{"schema":1,"profiles":[],"profiles":[]}',
        ):
            destination.write_bytes(content)
            with patch.object(settings.QMessageBox, "warning") as warning:
                self.import_file(destination)
            warning.assert_called_once()
            self.assertEqual(original, self.tab.candidate())

    def test_export_does_not_publish_pending_settings(self):
        self.tab.load_document(self.document())
        before = self.tab.serialized()
        destination = self.root / "export.json"
        with patch.object(
            settings.QFileDialog, "getSaveFileName",
            return_value=(str(destination), ""),
        ), patch.object(
            settings, "save_settings",
            side_effect=AssertionError("Export must not save Settings"),
        ):
            self.tab.export_profiles()
        self.assertEqual(before, self.tab.serialized())
        self.assertTrue(destination.exists())


if __name__ == "__main__":
    unittest.main()
