"""Focused regression tests for simplified Configuration Backup/Restore."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_BIN = str(Path(__file__).resolve().parent.parent / "src" / "bin")
if SRC_BIN not in sys.path:
    sys.path.insert(0, SRC_BIN)

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QMessageBox
from unittest.mock import patch

import kim_cli
import kim_settings_dialog as sd
import kim_settings_file as sf


class SimplifiedConfigurationCheckpointsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_env(self, root: Path):
        config = root / "config.env"
        metadata_path = root / "metadata.ini"
        qsettings = QSettings(str(metadata_path), QSettings.IniFormat)
        preferences = sd.MetadataSourcePreferences(qsettings)
        checkpoints = sd.ConfigurationCheckpoints(config)
        return config, preferences, checkpoints

    def _capture_doc(self, config, preferences, checkpoints, description="Baseline", kind="manual"):
        snapshot = sd.settings_snapshot(config)
        meta = sd.metadata_store_snapshot(preferences)
        overview = sd.overview_store_snapshot(preferences)
        return checkpoints.capture(
            snapshot,
            meta,
            description,
            kind=kind,
            overview_snapshot=overview,
        )

    def test_retention_key_and_automatic_cleanup_removed(self):
        self.assertNotIn("KIM_CHECKPOINT_RETENTION", sd.DEFAULTS)
        self.assertIsNone(sf.validated_setting("KIM_CHECKPOINT_RETENTION", "20"))
        _defaults, schema = kim_cli._config_schema()
        self.assertNotIn("KIM_CHECKPOINT_RETENTION", schema)
        self.assertFalse(hasattr(sd.ConfigurationCheckpoints, "prune_automatic"))
        self.assertFalse(hasattr(sd, "CHECKPOINT_AUTOMATIC_RETENTION"))
        self.assertFalse(hasattr(sd, "checkpoint_kind_label"))

    def test_selective_diagnostics_checkpoint(self):
        from kim_settings_checkpoints import ConfigurationCheckpoints

        with tempfile.TemporaryDirectory() as tmp:
            config, preferences, checkpoints = self._make_env(Path(tmp))
            document = self._capture_doc(config, preferences, checkpoints)
            payload = document["payload"]
            payload["general"]["KIM_EXECUTION_TRACE"] = "yes"

            restored = sd.checkpoint_document(payload)
            self.assertEqual(
                ConfigurationCheckpoints.validate(restored)["general"][
                    "KIM_EXECUTION_TRACE"
                ],
                "yes",
            )

            path = checkpoints.capture_saved(
                preferences,
                "Diagnostics only",
                selected_categories={"Diagnostics"},
            )
            selected = checkpoints.read(path)["payload"]

            self.assertEqual(
                set(selected["general"]),
                {"KIM_EXECUTION_TRACE"},
            )
            self.assertEqual(selected["metadata"], {})
            self.assertNotIn("overview", selected)

            path = checkpoints.capture_saved(
                preferences,
                "General only",
                selected_categories={"General"},
            )
            selected = checkpoints.read(path)["payload"]

            self.assertNotIn(
                "KIM_EXECUTION_TRACE", selected["general"]
            )

    def test_legacy_checkpoint_with_retired_retention_key_is_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            config, preferences, checkpoints = self._make_env(Path(tmp))
            doc = self._capture_doc(config, preferences, checkpoints, "Legacy", kind="automatic")
            payload = dict(doc["payload"])
            general = dict(payload["general"])
            general["KIM_CHECKPOINT_RETENTION"] = "20"
            payload["general"] = general
            legacy_doc = sd.checkpoint_document(payload)

            validated = sd.ConfigurationCheckpoints.validate(legacy_doc)
            self.assertEqual(validated["general"]["KIM_CHECKPOINT_RETENTION"], "20")

            # Persisting and reading back via inventory must not mark it Unavailable.
            path = checkpoints.write(legacy_doc)
            valid, invalid = checkpoints.inventory()
            self.assertEqual([p.name for p, _ in valid], [path.name])
            self.assertEqual(invalid, [])

    def test_unknown_and_malformed_keys_are_still_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            config, preferences, checkpoints = self._make_env(Path(tmp))
            doc = self._capture_doc(config, preferences, checkpoints, "Test")

            unknown_payload = dict(doc["payload"])
            unknown_general = dict(unknown_payload["general"])
            unknown_general["KIM_NOT_A_REAL_SETTING"] = "1"
            unknown_payload["general"] = unknown_general
            with self.assertRaises(ValueError):
                sd.checkpoint_document(unknown_payload)

            malformed_payload = dict(doc["payload"])
            malformed_general = dict(malformed_payload["general"])
            malformed_general["KIM_POLICY"] = "delete_everything"
            malformed_payload["general"] = malformed_general
            with self.assertRaises(ValueError):
                sd.checkpoint_document(malformed_payload)

            tampered = {
                "payload": doc["payload"],
                "sha256": "0" * 64,
            }
            with self.assertRaises(ValueError):
                sd.ConfigurationCheckpoints.validate(tampered)

    def test_output_policy_and_lock_preserved_in_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            config, preferences, checkpoints = self._make_env(Path(tmp))
            values = dict(sd.DEFAULTS)
            values["KIM_POLICY"] = "overwrite"
            values["KIM_POLICY_LOCKED"] = "yes"
            temp = sf.prepare_settings_file(config, values, sd.settings_snapshot(config)[1])
            os.replace(temp, config)

            doc = self._capture_doc(config, preferences, checkpoints, "Locked overwrite")
            path = checkpoints.write(doc)
            loaded = checkpoints.read(path)
            self.assertEqual(loaded["payload"]["general"]["KIM_POLICY"], "overwrite")
            self.assertEqual(loaded["payload"]["general"]["KIM_POLICY_LOCKED"], "yes")

    def test_tab_ui_simplified_two_columns_and_save_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config, preferences, checkpoints = self._make_env(root)

            # Write one valid legacy automatic checkpoint and one corrupt file.
            doc = self._capture_doc(config, preferences, checkpoints, "Old backup", kind="automatic")
            payload = dict(doc["payload"])
            general = dict(payload["general"])
            general["KIM_CHECKPOINT_RETENTION"] = "50"
            payload["general"] = general
            checkpoints.write(sd.checkpoint_document(payload))

            corrupt_path = checkpoints.root / "20260101T000000Z-0123456789abcdef01234567.json"
            corrupt_path.write_text("{not json", encoding="utf-8")

            tab = sd.ConfigurationRestorationTab(config, preferences)
            tab.refresh()
            self.assertEqual(tab.create_button.text(), "Save checkpoint…")
            self.assertEqual(tab.history.columnCount(), 2)
            self.assertEqual(
                [tab.history.headerItem().text(i) for i in range(2)],
                ["Checkpoint", "Created"],
            )
            self.assertFalse(hasattr(tab, "retention"))
            self.assertFalse(hasattr(tab, "cleanup_button"))
            self.assertFalse(hasattr(tab, "cleanup_checkpoints"))

            self.assertEqual(tab.history.topLevelItemCount(), 2)
            self.assertEqual(tab.history.topLevelItem(0).text(0), "Old backup")
            self.assertEqual(tab.history.topLevelItem(1).text(1), "Unavailable")

            status = tab.status.text()
            self.assertIn("2 checkpoints", status)
            self.assertIn("1 unavailable", status)
            self.assertNotIn("automatic", status.lower())
            self.assertNotIn("manual", status.lower())
            self.assertNotIn("recovery", status.lower())

    def test_unavailable_malformed_and_incompatible_checkpoints_can_be_deleted_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config, preferences, checkpoints = self._make_env(root)
            checkpoints.ensure_directory()

            # Valid checkpoint stays untouched.
            valid_doc = self._capture_doc(config, preferences, checkpoints, "Valid")
            valid_path = checkpoints.write(valid_doc)

            # Malformed JSON checkpoint.
            corrupt = checkpoints.root / "20260101T000000Z-0123456789abcdef01234567.json"
            corrupt.write_text("{broken", encoding="utf-8")

            # Incompatible legacy checkpoint containing retired copyright keys.
            incompat = checkpoints.root / "20260102T000000Z-fedcba9876543210fedcba98.json"
            payload = dict(valid_doc["payload"])
            general = dict(payload["general"])
            general["KIM_COPYRIGHT_CREATOR"] = "legacy"
            payload["general"] = general
            incompat.write_text(
                json.dumps({"payload": payload, "sha256": sd.ConfigurationCheckpoints.checksum(payload)}),
                encoding="utf-8",
            )

            tab = sd.ConfigurationRestorationTab(config, preferences)
            tab.refresh()
            self.assertEqual(tab.history.topLevelItemCount(), 3)

            # Select malformed entry.
            for idx in range(tab.history.topLevelItemCount()):
                if tab.history.topLevelItem(idx).data(0, Qt.UserRole) == corrupt.name:
                    tab.history.setCurrentItem(tab.history.topLevelItem(idx))
                    break
            tab.update_actions()
            self.assertFalse(tab.restore_button.isEnabled())
            self.assertFalse(tab.details_button.isEnabled())
            self.assertFalse(tab.rename_button.isEnabled())
            self.assertFalse(tab.export_button.isEnabled())
            self.assertTrue(tab.delete_button.isEnabled())

            # Cancel leaves the file intact.
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel):
                tab.delete_checkpoint()
            self.assertTrue(corrupt.is_file())

            # Confirm removes only the selected unavailable file and refreshes counts.
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                tab.delete_checkpoint()
            self.assertFalse(corrupt.exists())
            self.assertTrue(incompat.is_file())
            self.assertTrue(valid_path.is_file())
            self.assertIn("2 checkpoints", tab.status.text())
            self.assertIn("1 unavailable", tab.status.text())

            # Select incompatible entry and delete it too.
            for idx in range(tab.history.topLevelItemCount()):
                if tab.history.topLevelItem(idx).data(0, Qt.UserRole) == incompat.name:
                    tab.history.setCurrentItem(tab.history.topLevelItem(idx))
                    break
            tab.update_actions()
            self.assertFalse(tab.restore_button.isEnabled())
            self.assertTrue(tab.delete_button.isEnabled())
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                tab.delete_checkpoint()
            self.assertFalse(incompat.exists())
            self.assertTrue(valid_path.is_file())
            self.assertIn("1 checkpoint", tab.status.text())
            self.assertNotIn("unavailable", tab.status.text())

    def test_unreadable_unavailable_checkpoint_can_be_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config, preferences, checkpoints = self._make_env(root)
            checkpoints.ensure_directory()
            unreadable = checkpoints.root / "20260103T000000Z-111111111111111111111111.json"
            unreadable.write_text("{}", encoding="utf-8")
            os.chmod(unreadable, 0o000)
            try:
                tab = sd.ConfigurationRestorationTab(config, preferences)
                tab.refresh()
                self.assertEqual(tab.history.topLevelItemCount(), 1)
                self.assertFalse(tab.restore_button.isEnabled())
                self.assertTrue(tab.delete_button.isEnabled())
                with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                    tab.delete_checkpoint()
                self.assertFalse(unreadable.exists())
            finally:
                if unreadable.exists():
                    os.chmod(unreadable, 0o644)

    def test_symlink_traversal_stale_and_missing_unavailable_entries_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config, preferences, checkpoints = self._make_env(root)
            checkpoints.ensure_directory()

            outside = root / "keep.json"
            outside.write_text("do not delete", encoding="utf-8")
            link = checkpoints.root / "20260104T000000Z-222222222222222222222222.json"
            link.symlink_to(outside)

            tab = sd.ConfigurationRestorationTab(config, preferences)
            tab.refresh()
            self.assertNotIn(link.name, tab.invalid_entries)
            self.assertFalse(tab.delete_button.isEnabled())
            self.assertTrue(outside.is_file())

            # Path traversal entry is rejected directly.
            tab.invalid_entries["../keep.json"] = (checkpoints.root / "../keep.json", (0, 0, 0, 0))
            with patch.object(tab, "invalid_selection", return_value=(checkpoints.root / "../keep.json", (0, 0, 0, 0))):
                with self.assertRaises(ValueError):
                    tab.verified_invalid_selection()

            # Stale modification after refresh is rejected without deleting.
            stale = checkpoints.root / "20260105T000000Z-333333333333333333333333.json"
            stale.write_text("{bad1", encoding="utf-8")
            tab.refresh()
            tab.history.clearSelection()
            for idx in range(tab.history.topLevelItemCount()):
                item = tab.history.topLevelItem(idx)
                if item.data(0, Qt.UserRole) == stale.name:
                    tab.history.setCurrentItem(item)
                    item.setSelected(True)
                    break
            stale.write_text("{bad2_longer", encoding="utf-8")
            errors = []
            with (
                patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
                patch.object(tab, "report_error", side_effect=lambda title, err: errors.append(str(err))),
            ):
                tab.delete_checkpoint()
            self.assertTrue(errors)
            self.assertTrue(stale.is_file())

            # Missing file after refresh reports error cleanly.
            missing = checkpoints.root / "20260106T000000Z-444444444444444444444444.json"
            missing.write_text("{bad", encoding="utf-8")
            tab.refresh()
            tab.history.clearSelection()
            for idx in range(tab.history.topLevelItemCount()):
                item = tab.history.topLevelItem(idx)
                if item.data(0, Qt.UserRole) == missing.name:
                    tab.history.setCurrentItem(item)
                    item.setSelected(True)
                    break
            missing.unlink()
            errors.clear()
            with (
                patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
                patch.object(tab, "report_error", side_effect=lambda title, err: errors.append(str(err))),
            ):
                tab.delete_checkpoint()
            self.assertTrue(errors)

    def test_batch_deletion_supports_extended_selection_mixed_and_stale(self):
        from PySide6.QtWidgets import QAbstractItemView

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config, preferences, checkpoints = self._make_env(root)
            checkpoints.ensure_directory()

            valid_doc = self._capture_doc(config, preferences, checkpoints, "Valid batch")
            valid_path = checkpoints.write(valid_doc)
            bad1 = checkpoints.root / "20260107T000000Z-555555555555555555555555.json"
            bad2 = checkpoints.root / "20260108T000000Z-666666666666666666666666.json"
            bad1.write_text("{corrupt1", encoding="utf-8")
            bad2.write_text("{corrupt2", encoding="utf-8")

            tab = sd.ConfigurationRestorationTab(config, preferences)
            tab.refresh()
            self.assertEqual(tab.history.selectionMode(), QAbstractItemView.ExtendedSelection)
            tab.history.selectAll()
            tab.update_actions()
            self.assertFalse(tab.restore_button.isEnabled())
            self.assertFalse(tab.details_button.isEnabled())
            self.assertFalse(tab.rename_button.isEnabled())
            self.assertFalse(tab.export_button.isEnabled())
            self.assertTrue(tab.delete_button.isEnabled())

            # Cancel deletes nothing.
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel) as ask:
                tab.delete_checkpoint()
                self.assertIn("3 selected checkpoints", ask.call_args[0][2])
            self.assertTrue(valid_path.is_file() and bad1.is_file() and bad2.is_file())

            # Modify bad2 after refresh so it fails stale-identity check while valid & bad1 delete.
            bad2.write_text("{corrupt2_changed_length", encoding="utf-8")
            errors = []
            with (
                patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as ask,
                patch.object(tab, "report_error", side_effect=lambda t, e: errors.append((t, str(e)))),
            ):
                tab.delete_checkpoint()
                self.assertEqual(ask.call_count, 1)
            self.assertFalse(valid_path.exists())
            self.assertFalse(bad1.exists())
            self.assertTrue(bad2.exists())
            self.assertEqual(len(errors), 1)
            self.assertIn(bad2.name, errors[0][1])
            self.assertIn("1 checkpoint", tab.status.text())


if __name__ == "__main__":
    unittest.main()
