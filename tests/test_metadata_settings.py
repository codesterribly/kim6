"""Central Settings metadata controls through native widgets and shared storage."""
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/bin'))
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QDialogButtonBox, QListWidget, QPushButton, QSpinBox, QTabWidget
import kim_settings_dialog as settings
from kim_metadata_sources import MetadataSourcePreferences


class MetadataSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='kimng-central-settings-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / 'settings.conf'
        self.about = self.root / 'ABOUT'
        self.about.write_text('Test about text')
        self.metadata_path = self.root / 'metadata.ini'
        self.preferences = self.read_preferences()

    def profile_setting(self):
        document = settings.default_metadata_profile_document()
        document["profiles"].append({
            "name": "Test rights",
            "description": "",
            "fields": [{"selector": "Creator", "value": "Photographer"}],
        })
        return settings.encode_metadata_profile_document(document)

    def read_preferences(self):
        return MetadataSourcePreferences(QSettings(str(self.metadata_path), QSettings.IniFormat))

    def discard_dialog(self, dialog):
        with patch.object(
            settings.QMessageBox, "question",
            return_value=settings.QMessageBox.Discard,
        ):
            dialog.reject()
            dialog.close()

    def jpeg_quality(self, dialog):
        from PySide6.QtWidgets import QFormLayout

        matches = []
        for form in dialog.findChildren(QFormLayout):
            for row in range(form.rowCount()):
                label = form.itemAt(row, QFormLayout.LabelRole)
                field = form.itemAt(row, QFormLayout.FieldRole)

                if label is None or field is None:
                    continue

                label_widget = label.widget()
                field_widget = field.widget()

                if (
                    label_widget is not None
                    and hasattr(label_widget, "text")
                    and label_widget.text() == "JPEG quality:"
                    and isinstance(field_widget, QSpinBox)
                ):
                    matches.append(field_widget)

        self.assertEqual(1, len(matches))
        return matches[0]

    def open_settings(self):
        dialog = settings.create_dialog(self.about, self.path, self.preferences)
        self.addCleanup(self.discard_dialog, dialog)
        self.tabs = dialog.findChild(QTabWidget)
        index = next(i for i in range(self.tabs.count()) if self.tabs.tabText(i) == 'Metadata')
        self.tabs.setCurrentIndex(index)
        self.tab = self.tabs.widget(index)
        controls = self.tab.findChild(settings.MetadataSettingsTab)
        self.assertIsNotNone(controls)
        self.sources = controls.sources
        self.sync = controls.sync_default
        self.buttons = dialog.findChild(QDialogButtonBox)
        return dialog

    def click(self, parent, text):
        next(button for button in parent.findChildren(QPushButton) if button.text() == text).click()

    def order(self):
        from PySide6.QtCore import Qt
        sources = self.sources
        result = []
        for index in range(sources.count()):
            item = sources.item(index)
            canonical = item.data(Qt.UserRole)
            self.assertEqual(f"{index + 1}. {canonical}", item.text())
            result.append(canonical)
        return tuple(result)

    def test_general_publication_failure_preserves_saved_metadata(self):
        import kim_settings_checkpoints as configuration

        dialog = self.open_settings()
        self.sync.setChecked(True)
        self.jpeg_quality(dialog).setValue(72)

        with patch.object(
            configuration,
            "publish_settings_file",
            side_effect=OSError("Injected general publication failure"),
        ) as publish, patch.object(
            settings.QMessageBox, "critical"
        ) as error:
            self.buttons.button(QDialogButtonBox.Ok).click()

        publish.assert_called_once()
        error.assert_called_once()
        self.assertIn(
            "Metadata preferences were saved and verified.",
            error.call_args.args[2],
        )
        self.assertIn(
            "General preferences were not published.",
            error.call_args.args[2],
        )
        self.assertTrue(self.read_preferences().sync_default)
        self.assertFalse(self.path.exists())
        self.assertEqual(QDialog.Rejected, dialog.result())
        self.assertEqual(72, self.jpeg_quality(dialog).value())

        # Retry the pending general changes without republishing metadata.
        with patch.object(
            self.preferences, "save",
            side_effect=AssertionError("Metadata was already saved"),
        ):
            self.buttons.button(QDialogButtonBox.Ok).click()

        self.assertEqual(QDialog.Accepted, dialog.result())
        self.assertTrue(self.path.exists())
        self.assertTrue(self.read_preferences().sync_default)

    def test_save_reordered_priority_keeps_general_settings_byte_for_byte(self):
        values = {**settings.DEFAULTS, 'KIM_WEB_QUALITY_JPEG': '83',
                  'KIM_LOCATION_UNITS': settings.system_location_units(),
                  settings.METADATA_PROFILE_KEY: self.profile_setting()}
        settings.save_settings(self.path, values)
        before = self.path.read_bytes()
        dialog = self.open_settings()
        self.assertEqual(('Embedded XMP', 'XMP sidecar', 'IPTC-IIM', 'EXIF'), self.order())
        self.assertFalse(self.sync.isChecked())
        self.sources.setCurrentRow(0)
        self.click(self.tab, 'Move down')
        self.assertEqual(('XMP sidecar', 'Embedded XMP', 'IPTC-IIM', 'EXIF'), self.order())
        self.assertEqual(('Embedded XMP', 'XMP sidecar', 'IPTC-IIM', 'EXIF'), self.read_preferences().priority)
        self.buttons.button(QDialogButtonBox.Ok).click()
        self.assertEqual(QDialog.Accepted, dialog.result())
        self.assertEqual(('XMP sidecar', 'Embedded XMP', 'IPTC-IIM', 'EXIF'), self.read_preferences().priority)
        self.assertFalse(self.read_preferences().sync_default)
        self.assertEqual(before, self.path.read_bytes())

    def run_metadata_process(self, script):
        result = subprocess.run(
            [sys.executable, '-B', '-c', script, str(self.metadata_path)],
            env={**os.environ, 'PYTHONPATH': str(Path(settings.__file__).parent)},
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        return result.stdout.strip()

    def save_browser_order(self):
        self.run_metadata_process('''import sys
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QListWidget, QPushButton
from kim_metadata_browser import MetadataBrowser
from kim_metadata_sources import MetadataSourcePreferences

class BrowserHost(QDialog):
    open_metadata_settings = MetadataBrowser.open_metadata_settings

    def _reload_overview_preferences(self):
        self.metadata_preferences.reload()

app = QApplication([])
browser = BrowserHost()
browser.metadata_preferences = MetadataSourcePreferences(QSettings(sys.argv[1], QSettings.IniFormat))
def change_order():
    modal = app.activeModalWidget()
    modal.findChild(QListWidget).setCurrentRow(0)
    next(button for button in modal.findChildren(QPushButton) if button.text() == 'Move down').click()
    modal.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()

QTimer.singleShot(0, change_order)
browser.open_metadata_settings()
assert browser.metadata_preferences.priority[0] == 'XMP sidecar'
''')
        self.assertEqual('XMP sidecar', self.read_preferences().priority[0])

    def test_browser_order_during_settings_preparation_merges_sync_default(self):
        dialog = self.open_settings()
        self.sync.setChecked(True)
        self.jpeg_quality(dialog).setValue(72)
        import kim_settings_checkpoints as configuration
        prepare = configuration.prepare_settings_file

        def interleave(*args):
            result = prepare(*args)
            self.save_browser_order()
            return result

        with patch.object(configuration, 'prepare_settings_file', side_effect=interleave), \
             patch.object(settings.QMessageBox, 'critical') as error:
            self.buttons.button(QDialogButtonBox.Ok).click()

        error.assert_not_called()
        self.assertEqual(QDialog.Accepted, dialog.result())
        self.assertTrue(self.read_preferences().sync_default)
        self.assertEqual('XMP sidecar', self.read_preferences().priority[0])

    def test_browser_order_during_settings_preparation_conflicts_with_order_draft(self):
        dialog = self.open_settings()
        self.sources.setCurrentRow(2)
        self.click(self.tab, 'Move up')
        draft = self.order()
        self.jpeg_quality(dialog).setValue(72)
        import kim_settings_checkpoints as configuration
        prepare = configuration.prepare_settings_file

        def interleave(*args):
            result = prepare(*args)
            self.save_browser_order()
            return result

        with patch.object(configuration, 'prepare_settings_file', side_effect=interleave), \
             patch.object(settings.QMessageBox, 'critical') as error:
            self.buttons.button(QDialogButtonBox.Ok).click()

        self.assertIn('changed', error.call_args.args[2])
        self.assertEqual(QDialog.Rejected, dialog.result())
        self.assertEqual(draft, self.order())
        self.assertFalse(self.path.exists())
        self.assertEqual('XMP sidecar', self.read_preferences().priority[0])

    def test_competing_process_is_rejected_between_check_and_metadata_publication(self):
        from kim_metadata_sources import SYNC_SETTING_KEY

        dialog = self.open_settings()
        self.sync.setChecked(True)
        set_value = QSettings.setValue
        contention = []

        def interleave(store, key, value):
            if key == SYNC_SETTING_KEY:
                contention.append(self.run_metadata_process('''import sys
from PySide6.QtCore import QSettings
from kim_metadata_sources import MetadataSourcePreferences
prefs = MetadataSourcePreferences(QSettings(sys.argv[1], QSettings.IniFormat))
try:
    prefs.save(priority=('XMP sidecar', 'Embedded XMP'))
except OSError as error:
    print(error)
'''))
            return set_value(store, key, value)

        with patch.object(QSettings, 'setValue', interleave):
            self.buttons.button(QDialogButtonBox.Ok).click()

        self.assertEqual(QDialog.Accepted, dialog.result())
        self.assertEqual(1, len(contention))
        self.assertIn('Retry', contention[0])
        self.save_browser_order()
        self.assertTrue(self.read_preferences().sync_default)

    def test_overview_toggle_rechecks_under_lock_and_preserves_other_pins(self):
        from kim_metadata_reader import MetadataEntry, MetadataRecord
        from kim_metadata_sources import OverviewPreferences

        first = OverviewPreferences(self.preferences.settings)
        second = OverviewPreferences(self.read_preferences().settings)
        path = str(self.root / 'image.jpg')
        rating = MetadataEntry('Rating', ('XMP',), None, 3, path, 'XMP:Rating')
        software = MetadataEntry('Software', ('EXIF',), None, 'Camera', path, 'EXIF:Software')
        record = MetadataRecord(path, [rating, software])

        set_value = QSettings.setValue
        competing = []

        def interleave(store, key, value):
            if key == OverviewPreferences.KEY:
                try:
                    second.toggle_entry(software, record)
                except OSError as error:
                    competing.append(str(error))
            return set_value(store, key, value)

        with patch.object(QSettings, 'setValue', interleave):
            self.assertTrue(first.toggle_entry(rating, record))
        self.assertEqual(1, len(competing))
        self.assertIn('Retry', competing[0])
        self.assertTrue(second.toggle_entry(software, record))
        self.assertFalse(first.toggle_entry(rating, record))
        stored = OverviewPreferences(self.read_preferences().settings)
        self.assertFalse(stored.is_pinned(rating, record))
        self.assertTrue(stored.is_pinned(software, record))

    def test_native_metadata_sync_failure_does_not_publish_general_or_pending_values(self):
        from kim_metadata_sources import SYNC_SETTING_KEY

        folder = self.root / 'settings'
        folder.mkdir()
        self.metadata_path = folder / 'metadata.ini'
        self.preferences = self.read_preferences()
        self.preferences.settings.setValue('future/key', 'preserve')
        self.preferences.settings.setValue(SYNC_SETTING_KEY, False)
        self.preferences.settings.sync()
        before = self.metadata_path.read_bytes()
        dialog = self.open_settings()
        self.sync.setChecked(True)
        self.jpeg_quality(dialog).setValue(72)
        set_value = QSettings.setValue

        def sabotage_sync(store, key, value):
            if key == SYNC_SETTING_KEY:
                staged = Path(store.fileName())
                self.assertNotEqual(self.metadata_path, staged)
                staged.unlink()
                staged.mkdir()
            return set_value(store, key, value)

        with patch.object(QSettings, 'setValue', sabotage_sync), \
             patch.object(settings.QMessageBox, 'critical') as error:
            self.buttons.button(QDialogButtonBox.Ok).click()
        self.assertIn('QSettings reported a metadata storage failure', error.call_args.args[2])

        self.assertEqual(QDialog.Rejected, dialog.result())
        self.assertTrue(self.sync.isChecked())
        self.assertFalse(self.path.exists())
        self.assertEqual(before, self.metadata_path.read_bytes())
        self.assertFalse(self.read_preferences().sync_default)
        self.assertEqual('preserve', self.read_preferences().settings.value('future/key'))
        self.run_metadata_process('''import sys
from PySide6.QtCore import QSettings
from kim_metadata_sources import MetadataSourcePreferences
MetadataSourcePreferences(QSettings(sys.argv[1], QSettings.IniFormat)).save(sync_default=True)
''')
        self.assertTrue(self.preferences.reload().sync_default)


    def test_checkpoint_backup_and_checked_restore_preserve_external_overview(self):
        from PySide6.QtCore import QTimer
        from kim_metadata_sources import OverviewField, OverviewPreferences

        older_pins = [OverviewField('Rating', 'Saved rating')]
        current_pins = [OverviewField('Software', 'Current software')]
        competing_pins = [OverviewField('Creator', 'New creator')]
        overview = OverviewPreferences(self.preferences.settings)
        self.preferences.save(sync_default=True)
        overview.save(older_pins)
        dialog = self.open_settings()
        tab = dialog.findChild(settings.ConfigurationRestorationTab)
        capture = tab.checkpoints.capture
        contention = []

        def capture_with_competitor(*args, **kwargs):
            contention.append(self.run_metadata_process('''import sys
from PySide6.QtCore import QSettings
from kim_metadata_sources import MetadataSourcePreferences
prefs = MetadataSourcePreferences(QSettings(sys.argv[1], QSettings.IniFormat))
try:
    prefs.save(sync_default=False)
except OSError as error:
    print(error)
'''))
            return capture(*args, **kwargs)

        def click_modal_button(text):
            self.click(QApplication.activeModalWidget(), text)

        with patch.object(tab.checkpoints, 'capture', side_effect=capture_with_competitor):
            QTimer.singleShot(0, lambda: click_modal_button('Save checkpoint'))
            tab.create_checkpoint()

        self.assertEqual(1, len(contention))
        self.assertIn('Retry', contention[0])
        files = list(tab.checkpoints.root.glob('*.json'))
        self.assertEqual(1, len(files))
        saved = tab.checkpoints.read(files[0])
        self.assertTrue(saved['payload']['metadata']['sync_default'])
        self.assertEqual('Saved rating', saved['payload']['overview'][0]['label'])

        self.preferences.save(sync_default=False)
        overview.save(current_pins)
        dialog = self.open_settings()
        tab = dialog.findChild(settings.ConfigurationRestorationTab)
        with patch.object(settings.QMessageBox, 'information'):
            QTimer.singleShot(0, lambda: click_modal_button('Load selected preferences'))
            tab.preview_restore(saved)
        self.assertTrue(self.sync.isChecked())
        self.assertFalse(self.read_preferences().sync_default)
        overview.save(competing_pins)

        with patch.object(settings.QMessageBox, 'critical') as error:
            self.buttons.button(QDialogButtonBox.Ok).click()
        self.assertIn('overview fields changed', error.call_args.args[2])
        self.assertTrue(self.sync.isChecked())
        self.assertFalse(self.read_preferences().sync_default)
        self.assertEqual(competing_pins, overview.reload().fields)

    def test_cancel_discards_priority_sync_and_general_changes(self):
        settings.save_settings(self.path, settings.DEFAULTS)
        self.preferences.save(('EXIF', 'IPTC-IIM', 'XMP sidecar', 'Embedded XMP'), True)
        before = self.path.read_bytes(), self.metadata_path.read_bytes()
        dialog = self.open_settings()
        self.sources.setCurrentRow(0)
        self.click(self.tab, 'Move down')
        self.sync.setChecked(False)
        self.jpeg_quality(dialog).setValue(72)
        with patch.object(
            settings.QMessageBox, "question",
            return_value=settings.QMessageBox.Discard,
        ):
            self.buttons.button(QDialogButtonBox.Cancel).click()
        self.assertEqual(QDialog.Rejected, dialog.result())
        self.assertEqual(before, (self.path.read_bytes(), self.metadata_path.read_bytes()))

    def test_restore_defaults_only_changes_pending_metadata_then_save_applies_all_tabs(self):
        self.preferences.save(('EXIF', 'IPTC-IIM', 'XMP sidecar', 'Embedded XMP'), True)
        dialog = self.open_settings()
        quality = self.jpeg_quality(dialog)
        quality.setValue(72)
        self.click(dialog, 'Restore defaults')
        self.assertEqual(('Embedded XMP', 'XMP sidecar', 'IPTC-IIM', 'EXIF'), self.order())
        self.assertFalse(self.sync.isChecked())
        self.assertEqual(72, quality.value())
        self.assertEqual(('EXIF', 'IPTC-IIM', 'XMP sidecar', 'Embedded XMP'), self.read_preferences().priority)
        self.assertTrue(self.read_preferences().sync_default)
        self.tabs.setCurrentIndex(0)
        self.buttons.button(QDialogButtonBox.Ok).click()
        self.assertEqual(QDialog.Accepted, dialog.result())
        self.assertEqual(('Embedded XMP', 'XMP sidecar', 'IPTC-IIM', 'EXIF'), self.read_preferences().priority)
        self.assertFalse(self.read_preferences().sync_default)
        self.assertEqual('72', settings.load_settings(self.path)['KIM_WEB_QUALITY_JPEG'])

    def test_deliberate_sync_default_round_trip_preserves_pinned_fields(self):
        from kim_metadata_sources import OverviewField, OverviewPreferences
        pins = [OverviewField('Rating', 'My rating'), OverviewField('Title', 'My title')]
        OverviewPreferences(self.preferences.settings).save(pins)
        dialog = self.open_settings()
        self.sync.setChecked(True)
        self.buttons.button(QDialogButtonBox.Ok).click()
        self.assertEqual(QDialog.Accepted, dialog.result())
        restored = self.read_preferences()
        self.assertTrue(restored.sync_default)
        self.assertEqual(pins, OverviewPreferences(restored.settings).fields)
        self.assertFalse(self.path.exists(), 'Metadata-only Save must not create settings.conf')
        reopened = self.open_settings()
        self.assertTrue(self.sync.isChecked())
        with patch.object(
            settings.QMessageBox, "question",
            return_value=settings.QMessageBox.Discard,
        ):
            self.buttons.button(QDialogButtonBox.Cancel).click()

    def test_metadata_storage_failure_stays_open_and_does_not_save_general_values(self):
        blocked = self.root / 'not-a-directory'
        blocked.write_text('Keep this file')
        self.preferences = MetadataSourcePreferences(QSettings(str(blocked / 'metadata.ini'), QSettings.IniFormat))
        dialog = self.open_settings()
        dialog.show()
        self.sync.setChecked(True)
        self.jpeg_quality(dialog).setValue(72)
        with patch.object(settings.QMessageBox, 'critical') as error:
            self.buttons.button(QDialogButtonBox.Ok).click()
        self.assertTrue(dialog.isVisible())
        self.assertFalse(self.path.exists())
        self.assertIn('metadata storage failure', error.call_args.args[2])
        self.assertIn('General preferences were not published', error.call_args.args[2])
        self.assertIn(str(blocked), error.call_args.args[2])
        self.assertEqual('Keep this file', blocked.read_text())

    def test_general_storage_failure_reports_partial_save_without_accepting(self):
        dialog = self.open_settings()
        dialog.show()
        self.jpeg_quality(dialog).setValue(72)
        self.sync.setChecked(True)

        real_replace = settings.os.replace
        def fail_final_publication(source, destination, *args, **kwargs):
            if Path(destination) == self.path:
                raise OSError("Injected final Settings publication failure")
            return real_replace(source, destination, *args, **kwargs)

        with patch.object(settings.os, "replace", side_effect=fail_final_publication), \
             patch.object(settings.QMessageBox, "critical") as error:
            self.buttons.button(QDialogButtonBox.Ok).click()

        self.assertTrue(dialog.isVisible())
        self.assertEqual(QDialog.Rejected, dialog.result())
        self.assertTrue(self.read_preferences().sync_default)
        self.assertFalse(self.path.exists())
        message = error.call_args.args[2]
        self.assertIn("publish general preferences", message)
        self.assertIn("Metadata preferences were saved and verified", message)
        self.assertIn("General preferences were not published", message)

        self.buttons.button(QDialogButtonBox.Ok).click()
        self.assertEqual(QDialog.Accepted, dialog.result())
        self.assertEqual("72", settings.load_settings(self.path)["KIM_WEB_QUALITY_JPEG"])
        self.assertTrue(self.read_preferences().sync_default)

    def test_general_preflight_failure_does_not_modify_metadata(self):
        dialog = self.open_settings()
        dialog.show()
        self.jpeg_quality(dialog).setValue(72)
        self.sync.setChecked(True)
        before = self.metadata_path.read_bytes() if self.metadata_path.exists() else None
        self.path.mkdir()

        with patch.object(settings.QMessageBox, "critical") as error:
            self.buttons.button(QDialogButtonBox.Ok).click()

        self.assertTrue(dialog.isVisible())
        self.assertEqual(QDialog.Rejected, dialog.result())
        self.assertFalse(self.read_preferences().sync_default)
        after = self.metadata_path.read_bytes() if self.metadata_path.exists() else None
        self.assertEqual(before, after)
        self.assertTrue(self.path.is_dir())
        self.assertIn("No general configuration was published", error.call_args.args[2])
        self.path.rmdir()

    def select_category(self, name):
        index = next(
            i for i in range(self.tabs.count())
            if self.tabs.tabText(i) == name
        )
        self.tabs.setCurrentIndex(index)

    def test_location_unit_save_preserves_competing_policy(self):
        import kim_location_ui
        import kim_settings_file

        lock = kim_settings_file.settings_lock

        def save_policy_before_lock(path):
            path.write_text("KIM_POLICY=overwrite\nKIM_POLICY_LOCKED=yes\n")
            return lock(path)

        self.path.write_text("KIM_POLICY=create\n")
        with patch.object(kim_location_ui, "config_path", return_value=self.path), \
             patch.object(kim_settings_file, "settings_lock", side_effect=save_policy_before_lock):
            kim_location_ui.persist_units("metric")

        values = kim_settings_file.load_settings(self.path)
        self.assertEqual(values["KIM_LOCATION_UNITS"], "metric")
        self.assertEqual(values["KIM_POLICY"], "overwrite")
        self.assertEqual(values["KIM_POLICY_LOCKED"], "yes")

    def test_location_restore_defaults_resets_legacy_location_units(self):
        settings.save_settings(self.path, {
            **settings.DEFAULTS,
            'KIM_LOCATION_UNITS': settings.system_location_units(),
        })
        dialog = self.open_settings()
        self.select_category('Location and maps')
        self.click(dialog, 'Restore defaults')
        self.buttons.button(QDialogButtonBox.Ok).click()
        self.assertEqual(
            'system',
            settings.load_settings(self.path)['KIM_LOCATION_UNITS'],
        )

    def test_output_policy_radios_and_independent_lock(self):
        from kim_review_ui import OutputPolicyChoice

        dialog = self.open_settings()
        policy = dialog.findChild(
            OutputPolicyChoice, "defaultOutputPolicy"
        )
        locked = dialog.findChild(
            QCheckBox, "outputPolicyLocked"
        )
        self.assertIsNotNone(policy)
        self.assertIsNotNone(locked)
        self.assertEqual(len(policy.group.buttons()), 2)
        self.assertEqual(policy.value(), "create")
        self.assertFalse(locked.isChecked())

        policy.overwrite.setChecked(True)
        locked.setChecked(True)
        self.buttons.button(QDialogButtonBox.Ok).click()

        self.assertEqual(QDialog.Accepted, dialog.result())
        stored = settings.load_settings(self.path)
        self.assertEqual(stored["KIM_POLICY"], "overwrite")
        self.assertEqual(stored["KIM_POLICY_LOCKED"], "yes")

    def test_general_reset_does_not_reset_other_categories(self):
        values = {
            **settings.DEFAULTS,
            'KIM_POLICY': 'create',
            settings.DESTINATION_MODE_KEY: 'preferred',
            settings.DESTINATION_FOLDER_KEY: str(self.root),
            'KIM_LOCATION_UNITS': settings.system_location_units(),
            'KIM_LOCATION_ONLINE_MAPS': 'yes',
            'KIM_WEB_QUALITY_JPEG': '83',
            settings.METADATA_PROFILE_KEY: self.profile_setting(),
            'KIM_AFFIX_COMPRESSED': 'small',
        }
        settings.save_settings(self.path, values)

        dialog = self.open_settings()
        self.select_category('Settings')
        self.click(dialog, 'Restore defaults')

        self.buttons.button(QDialogButtonBox.Ok).click()

        self.assertEqual(QDialog.Accepted, dialog.result())

        expected = {
            **values,
            'KIM_POLICY': 'create',
            settings.DESTINATION_MODE_KEY: settings.DEFAULTS[settings.DESTINATION_MODE_KEY],
            settings.DESTINATION_FOLDER_KEY: settings.DEFAULTS[settings.DESTINATION_FOLDER_KEY],
        }
        self.assertEqual(expected, settings.load_settings(self.path))

    def test_processing_reset_does_not_reset_other_categories(self):
        values = {
            **settings.DEFAULTS,
            'KIM_POLICY': 'create',
            'KIM_WEB_QUALITY_JPEG': '83',
            'KIM_WEB_QUALITY_WEBP': '76',
            'KIM_WEB_QUALITY_AVIF': '68',
            settings.METADATA_PROFILE_KEY: self.profile_setting(),
            'KIM_LOCATION_ONLINE_MAPS': 'yes',
        }
        settings.save_settings(self.path, values)

        dialog = self.open_settings()
        self.select_category('Image processing')
        self.click(dialog, 'Restore defaults')
        self.buttons.button(QDialogButtonBox.Ok).click()

        expected = dict(values)

        for key in (
            'KIM_WEB_QUALITY_JPEG',
            'KIM_WEB_QUALITY_WEBP',
            'KIM_WEB_QUALITY_AVIF',
        ):
            expected[key] = settings.DEFAULTS[key]

        self.assertEqual(QDialog.Accepted, dialog.result())
        self.assertEqual(expected, settings.load_settings(self.path))

    def test_sidebar_search_and_programmatic_navigation(self):
        from PySide6.QtWidgets import QLineEdit

        dialog = self.open_settings()

        search = dialog.findChild(QLineEdit, 'settingsSearch')
        navigation = dialog.findChild(QListWidget, 'settingsNavigation')

        self.assertIsNotNone(search)
        self.assertIsNotNone(navigation)

        expected = [
            "Settings", "After Report", "Image processing", "Output filenames",
            "Metadata", "Location and maps", "Configuration Backup/Restore",
            "System information", "About", "What's new", "License", "User guide",
        ]
        self.assertEqual(expected, [
            self.tabs.tabText(i) for i in range(self.tabs.count())
        ])
        self.assertEqual(len(expected) + 1, navigation.count())

        def visible_categories():
            return [
                navigation.item(i).text()
                for i in range(navigation.count())
                if not navigation.item(i).isHidden() and navigation.item(i).text()
            ]

        search.setText('GPS')
        self.assertIn('Location and maps', visible_categories())
        self.assertIn('Metadata', visible_categories())
        self.assertIn(navigation.currentItem().text(), visible_categories())
        search.setText('geographic coordinates')
        self.assertEqual(['Location and maps'], visible_categories())
        self.assertEqual(
            'Location and maps',
            self.tabs.tabText(self.tabs.currentIndex()),
        )

        search.setText('AVIF')
        self.assertEqual(['Image processing'], visible_categories())
        self.assertEqual(
            'Image processing',
            self.tabs.tabText(self.tabs.currentIndex()),
        )

        self.select_category('Metadata')

        self.assertEqual('', search.text())
        self.assertEqual('Metadata', navigation.currentItem().text())

        search.setText('no-such-setting-123456')
        self.assertEqual([], visible_categories())

        search.clear()
        self.assertEqual(
            ["General", *expected[1:]], visible_categories()
        )

    def test_save_remains_available_on_read_only_pages(self):
        dialog = self.open_settings()
        dialog.show()

        self.jpeg_quality(dialog).setValue(83)
        self.select_category('About')

        self.assertFalse(self.buttons.isHidden())
        self.assertTrue(
            self.buttons.button(QDialogButtonBox.Ok).isEnabled()
        )

        self.buttons.button(QDialogButtonBox.Ok).click()

        self.assertEqual(QDialog.Accepted, dialog.result())
        self.assertEqual(
            '83',
            settings.load_settings(self.path)['KIM_WEB_QUALITY_JPEG'],
        )


class MetadataSettingsActivationTests(unittest.TestCase):
    def test_central_save_reloads_open_windows_without_losing_drafts_targets_or_pins(self):
        import test_metadata_browser as browser_tests
        from kim_metadata_editor import MetadataEditor
        from kim_metadata_sources import OverviewField
        from metadata_integrity import sha256_noatime
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtWidgets import QLabel

        browser_tests.MetadataBrowserLoadingTests.setUpClass()
        driver = browser_tests.MetadataBrowserLoadingTests()
        driver.setUp()
        self.addCleanup(driver.doCleanups)
        driver.configure(delay=0.01, entries=0, metadata={
            'XMP:XMP-dc:Image:Title': {'id': 'title', 'val': 'Embedded title'},
            'IPTC:IPTC:Image:ObjectName': {'id': 'ObjectName', 'val': 'Legacy title'},
            'XMP:XMP-dc:Image:Description': {'id': 'description', 'val': 'Embedded caption'},
            'IPTC:IPTC:Image:Caption-Abstract': {'id': 'Caption-Abstract', 'val': 'Legacy caption'},
        })
        sidecar = driver.paths[0].with_suffix('.xmp')
        sidecar.write_text('Disposable sidecar fixture')

        def signature(path):
            info = path.stat()
            return sha256_noatime(path), info.st_size, info.st_atime_ns, info.st_mtime_ns, info.st_ctime_ns

        before = {path: signature(path) for path in [*driver.paths, sidecar]}
        editor = MetadataEditor(list(map(str, driver.paths)))
        driver.windows.append(editor)
        self.addCleanup(editor.drafts.clear)
        self.addCleanup(editor.source_drafts.clear)
        self.addCleanup(editor.batch_sessions.clear)
        editor.show()
        path = editor.paths[0]
        driver.wait_for(lambda: editor._record(path) is not None and editor.worker is None)

        # Explicitly select a different title source via the existing chooser.
        def select_iptc():
            chooser = driver.app.activeModalWidget()
            chooser.list.setCurrentRow(next(i for i in range(chooser.list.count())
                                            if chooser.list.item(i).data(Qt.UserRole).source == 'IPTC-IIM'))
            next(button for button in chooser.findChildren(QPushButton)
                 if button.text() == 'Edit this source').click()

        QTimer.singleShot(0, select_iptc)
        editor.field_controls['title']['details'].click()
        self.assertEqual('Legacy title', editor.field_controls['title']['edit'].text())
        editor.field_controls['caption']['edit'].setPlainText('Keep this draft')
        draft = editor.drafts[path]['caption']
        explicit_targets = {path: dict(targets) for path, targets in editor.source_targets.items()}
        pins = [OverviewField('Title', 'Title')]
        editor.overview_preferences.save(pins)
        browser = driver.open_browser()
        driver.wait_for(lambda: browser._overview_record(path) is not None and browser.worker is None)
        labels = lambda: [label.text() for label in browser.overview_body.findChildren(QLabel)]
        self.assertIn('Embedded title', labels())

        about = driver.workspace.control / 'ABOUT'
        about.write_text('Test Settings')
        # A separate Settings process exercises QSettings synchronization.
        script = '''import sys
from pathlib import Path
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QTabWidget, QListWidget, QCheckBox, QDialogButtonBox, QPushButton, QDialog
from kim_metadata_sources import MetadataSourcePreferences
from kim_settings_dialog import create_dialog
app = QApplication([])
preferences = MetadataSourcePreferences(QSettings(sys.argv[1], QSettings.IniFormat))
dialog = create_dialog(Path(sys.argv[2]), Path(sys.argv[3]), preferences)
tabs = dialog.findChild(QTabWidget)
tab = tabs.widget(next(i for i in range(tabs.count()) if tabs.tabText(i) == 'Metadata'))
tabs.setCurrentWidget(tab)
sources = tab.findChild(QListWidget)
sources.setCurrentRow(2)
up = next(button for button in tab.findChildren(QPushButton) if button.text() == 'Move up')
up.click(); up.click()
tab.findChild(QCheckBox).setChecked(True)
dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
assert dialog.result() == QDialog.Accepted
'''
        result = subprocess.run([sys.executable, '-B', '-c', script,
                                 editor.preferences.settings.fileName(), str(about),
                                 str(driver.workspace.control / 'settings.conf')],
                                env={**os.environ, 'PYTHONPATH': str(Path(settings.__file__).parent)},
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(0, result.returncode, result.stderr)
        driver.app.setActiveWindow(editor)
        driver.wait_for(lambda: editor.preferences.priority[0] == 'IPTC-IIM')
        driver.app.setActiveWindow(browser)
        driver.wait_for(lambda: browser.metadata_preferences.priority[0] == 'IPTC-IIM')
        self.assertIn('Legacy title', labels())
        self.assertTrue(editor.preferences.sync_default)
        self.assertTrue(browser.metadata_preferences.sync_default)
        self.assertIs(draft, editor.drafts[path]['caption'])
        self.assertEqual('Keep this draft', editor.field_controls['caption']['edit'].toPlainText())
        self.assertEqual(explicit_targets, editor.source_targets)
        self.assertEqual('Legacy title', editor.field_controls['title']['edit'].text())
        self.assertEqual(pins, editor.overview_preferences.fields)
        self.assertEqual(pins, browser.overview_preferences.fields)
        self.assertEqual(before, {path: signature(path) for path in before})
