"""Headless tests for general Settings persistence on disposable files."""
import fcntl
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from kim_settings_file import load_settings, read_settings, save_settings


class SettingsPersistenceTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.path = Path(workspace.name) / "settings.conf"

    def test_benign_update_uses_latest_settings_and_preserves_unknown_entries(self):
        edited = (
            "KIM_POLICY=overwrite\nKIM_POLICY_LOCKED=yes\n"
            "PLUGIN_OPTION=literal $HOME\nPLUGIN_OPTION=second value\n"
        )
        self.path.write_text("KIM_POLICY=create\n")
        flock = fcntl.flock

        def competing_save(fd, flags):
            if flags & fcntl.LOCK_EX:
                replacement = self.path.with_suffix(".new")
                replacement.write_text(edited)
                os.replace(replacement, self.path)
            return flock(fd, flags)

        with patch.object(fcntl, "flock", side_effect=competing_save):
            save_settings(self.path, {"KIM_LOCATION_UNITS": "metric"}, merge=True)

        self.assertEqual(load_settings(self.path)["KIM_LOCATION_UNITS"], "metric")
        self.assertEqual(load_settings(self.path)["KIM_POLICY"], "overwrite")
        self.assertEqual(load_settings(self.path)["KIM_POLICY_LOCKED"], "yes")
        self.assertEqual(
            [value for key, value in read_settings(self.path) if key == "PLUGIN_OPTION"],
            ["literal $HOME", "second value"],
        )
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_external_change_during_preparation_preserves_external_file(self):
        external = "KIM_POLICY=overwrite\nEXTERNAL_SETTING=keep\n"
        self.path.write_text("KIM_POLICY=create\n")
        fsync = os.fsync

        def external_edit(fd):
            fsync(fd)
            self.path.write_text(external)

        with patch.object(os, "fsync", side_effect=external_edit):
            with self.assertRaisesRegex(ValueError, "Settings changed during saving"):
                save_settings(self.path, {"KIM_LOCATION_UNITS": "metric"}, merge=True)

        self.assertEqual(self.path.read_text(), external)
        self.assertEqual(list(self.path.parent.glob(".settings-*")), [])

    def test_complete_save_persists_normalized_values(self):
        from kim_settings_file import default_settings

        settings = default_settings()
        settings["KIM_POLICY"] = "prompt"
        settings["KIM_PROCESSING_BACKGROUND"] = "#aabbcc"

        save_settings(self.path, settings)

        entries = dict(read_settings(self.path))
        self.assertEqual(entries["KIM_POLICY"], "create")
        self.assertEqual(
            entries["KIM_PROCESSING_BACKGROUND"], "#AABBCC"
        )

    def test_literal_values_with_unicode_separators_round_trip(self):
        from kim_settings_file import default_settings

        folder = self.path.parent / "first\u2028second"
        folder.mkdir()
        self.path.write_text("PLUGIN_OPTION=part\u0085two\r\n")
        settings = {
            **default_settings(),
            "KIM_DESTINATION_MODE": "preferred",
            "KIM_DESTINATION_FOLDER": str(folder),
        }

        save_settings(self.path, settings)

        self.assertEqual(load_settings(self.path), settings)
        self.assertIn(("PLUGIN_OPTION", "part\u0085two"), read_settings(self.path))

    def test_merge_preserves_unrelated_raw_known_and_unknown_values(self):
        self.path.write_text(
            "KIM_SETTINGS_SCHEMA=1\n"
            "KIM_WEB_QUALITY_JPEG=999\n"
            "KIM_LOCATION_UNITS=metric\n"
            "PLUGIN_OPTION=a=b\n"
        )
        save_settings(self.path, {"KIM_LOCATION_UNITS": "imperial"}, merge=True)
        entries = dict(read_settings(self.path))
        self.assertEqual(entries["KIM_LOCATION_UNITS"], "imperial")
        self.assertEqual(entries["KIM_WEB_QUALITY_JPEG"], "999")
        self.assertEqual(entries["PLUGIN_OPTION"], "a=b")

    def test_future_schema_rejected_by_output_policy_and_setting_readers(self):
        from kim_settings_file import read_output_policy, read_setting_values

        self.path.write_text(
            "KIM_SETTINGS_SCHEMA=99\n"
            "KIM_POLICY=overwrite\n"
            "KIM_POLICY_LOCKED=yes\n"
        )
        with self.assertRaisesRegex(ValueError, "Unsupported or ambiguous Settings schema"):
            read_output_policy(path=self.path, env={"KIM_POLICY": "create"})
        with self.assertRaisesRegex(ValueError, "Unsupported or ambiguous Settings schema"):
            read_setting_values({"KIM_POLICY": "create"}, path=self.path, env={})

    def test_system_location_units_falls_back_to_metric_without_qt(self):
        import builtins
        from unittest.mock import patch
        from kim_settings_file import system_location_units

        real_import = builtins.__import__

        def block_pyside(name, *args, **kwargs):
            if name.startswith("PySide6"):
                raise ModuleNotFoundError("No module named 'PySide6'")
            return real_import(name, *args, **kwargs)

        with patch.object(builtins, "__import__", side_effect=block_pyside):
            self.assertEqual(system_location_units(), "metric")

    def test_merge_rejects_output_policy_changes(self):
        original = "KIM_POLICY=create\n"
        self.path.write_text(original)

        with self.assertRaises(ValueError):
            save_settings(
                self.path, {"KIM_POLICY": "overwrite"}, merge=True
            )

        self.assertEqual(self.path.read_text(), original)

    def test_complete_save_rejects_missing_preferred_destination(self):
        from kim_settings_file import default_settings
        from kim_destination import (
            DESTINATION_MODE_KEY, DESTINATION_FOLDER_KEY,
        )

        original = "KIM_POLICY=create\n"
        self.path.write_text(original)

        settings = default_settings()
        settings[DESTINATION_MODE_KEY] = "preferred"
        settings[DESTINATION_FOLDER_KEY] = ""

        with self.assertRaises(ValueError):
            save_settings(self.path, settings)

        self.assertEqual(self.path.read_text(), original)

    def test_locked_or_invalid_update_leaves_file_untouched(self):
        from kim_settings_file import settings_lock

        original = "KIM_POLICY=create\n"
        self.path.write_text(original)
        lock = settings_lock(self.path)
        try:
            with self.assertRaisesRegex(OSError, "Another Settings instance"):
                save_settings(self.path, {"KIM_LOCATION_UNITS": "metric"}, merge=True)
        finally:
            lock.unlock()
        with self.assertRaises(ValueError):
            save_settings(self.path, {"CUSTOM_PLUGIN_KEY": "unchanged"}, merge=True)
        self.assertEqual(self.path.read_text(), original)
