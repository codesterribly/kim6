"""GPS-1 proposals only: protected real reads and native Qt draft lifecycle."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/bin'))
from metadata_integrity import sha256_noatime
import kim_location as gps
from kim_location_dialog import LocationDialog, ProposalWorker
from kim_metadata_editor import MetadataEditor, ReviewDialog, Draft, gps_review_rows
from kim_metadata_reader import read_metadata
from PySide6.QtCore import QTimer, QPointF
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox


def signature(path):
    st = path.stat()
    return (sha256_noatime(path), st.st_size, st.st_atime_ns, st.st_mtime_ns, st.st_ctime_ns)


class GPSProposalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if not all(shutil.which(x) for x in ('magick', 'exiftool')):
            raise unittest.SkipTest('ImageMagick and ExifTool required')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='kimng-gps1-')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.image = self.folder / 'image.jpg'
        subprocess.run(['magick', '-size', '16x12', 'xc:red', str(self.image)], check=True, capture_output=True)
        subprocess.run(['exiftool', '-overwrite_original', '-GPSLatitude=48.5', '-GPSLongitude=2.25',
                        '-GPSLatitudeRef=N', '-GPSLongitudeRef=E', '-GPSMapDatum=WGS-84',
                        '-GPSDateStamp=2020:01:01', '-GPSTimeStamp=12:00:00', '-GPSSpeed=20',
                        '-XMP-dc:Title=Original', str(self.image)], check=True, capture_output=True)
        self.sidecar = self.image.with_suffix('.xmp')
        self.sidecar.write_text('''<x:xmpmeta xmlns:x="adobe:ns:meta/">
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description xmlns:exif="http://ns.adobe.com/exif/1.0/" exif:GPSLatitude="10,0N" exif:GPSLongitude="20,0E"/>
</rdf:RDF></x:xmpmeta>''')
        self.config = dict(method='manual', latitude='-40.25', longitude='71.5', altitude='-50', direction='123')

    def proposal(self, **updates):
        return gps.build_manual_proposal(str(self.image), dict(self.config, **updates))

    def wait_for(self, predicate):
        deadline = time.monotonic() + 8
        while not predicate():
            self.app.processEvents()
            if time.monotonic() > deadline: self.fail('Focused worker timed out')
            time.sleep(.01)

    def editor(self, *, wait=True, paths=None):
        # Exercise the actual widgets, keeping unrelated progressive loading out.
        for name in ('_pump_load', '_pump_thumbnails', '_ensure_preview', '_restore_splitter_sizes'):
            # PySide6 6.10 inspects class methods while connecting Qt signals.
            # Use real callable stubs, since MagicMock attributes can crash that inspection.
            patcher = patch.object(MetadataEditor, name, lambda self, *args, **kwargs: None)
            patcher.start(); self.addCleanup(patcher.stop)
        paths = paths or [str(self.image)]
        editor = MetadataEditor(paths)
        editor._scan_complete(read_metadata(paths), {})
        def close():
            editor.drafts.clear(); editor.source_drafts.clear(); editor.batch_sessions.clear(); editor.gps_drafts.clear()
            editor.close()
            self.wait_for(lambda: editor._gps_inspection is None and editor._gps_dialog is None)
            editor.deleteLater(); self.app.processEvents()
        self.addCleanup(close)
        if wait: self.wait_for(lambda: str(self.image) in editor._gps_snapshots)
        return editor

    def dialog(self, config=None):
        dialog = LocationDialog('apply', [str(self.image)], 'proposal', None, initial=self.config if config is None else config)
        def close():
            dialog.reject()
            self.wait_for(lambda: dialog.worker is None and dialog.inspection_worker is None and dialog.photo_preview.worker is None)
            dialog.deleteLater(); self.app.processEvents()
        self.addCleanup(close)
        return dialog

    def test_review_groups_one_gps_operation_and_cannot_accept(self):
        proposal = self.proposal()
        dialog = ReviewDialog(gps_review_rows(proposal), selected_count=1)
        self.assertIn('1 image has proposed changes', dialog.summary.text())
        self.assertIn('1 proposed operation', dialog.summary.text())
        self.assertEqual(1, dialog.tree.topLevelItem(0).childCount())
        self.assertEqual('Change GPS location', dialog.tree.topLevelItem(0).child(0).text(0))
        self.assertFalse(dialog.apply_button.isEnabled())
        dialog.apply_button.click()
        dialog.accept()
        dialog.done(QDialog.Accepted)
        self.assertNotEqual(QDialog.Accepted, dialog.result())
        dialog.technical_button.setChecked(True)
        self.assertIn('GPS fix details', dialog.technical.toPlainText())
        self.assertIn(str(self.sidecar), dialog.technical.toPlainText())
        self.assertNotIn('Planned result:', dialog.result_label.text())
        dialog.back_button.click()

    def test_permanent_fields_and_gps_pin_share_one_editor_section(self):
        from kim_metadata_sources import OVERVIEW_DEFAULTS
        editor = self.editor()
        editor.overview_preferences.fields = list(OVERVIEW_DEFAULTS)
        editor._refresh_editor_pins()
        self.assertEqual(3, len(editor.capture_values))
        self.assertFalse(any(field.label == 'GPS position' for field, card, key in editor._pin_order))
        self.assertIn('1 change', self._pending_gps(editor))
        editor.overview_preferences.fields = []
        editor._refresh_editor_pins()
        self.assertFalse(editor.capture_section.isHidden())
        self.assertFalse(editor.gps_section.isHidden())

    def _pending_gps(self, editor):
        editor.gps_drafts[str(self.image)] = self.proposal()
        editor._refresh_pending()
        return editor.pending_label.text()

    def test_coordinate_form_is_compact_and_keyboard_review_cannot_accept(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtCore import Qt
        before = [signature(p) for p in (self.image, self.sidecar)]
        dialog = self.dialog()
        dialog.show()
        self.wait_for(lambda: dialog.proposal is not None and dialog.worker is None)
        self.assertEqual('Edit GPS location', dialog.windowTitle())
        self.assertEqual('Use this location', dialog.apply_button.text())
        latitude = dialog.inputs['latitude']; longitude = dialog.inputs['longitude']
        self.assertEqual(latitude.y(), longitude.y())
        self.assertGreater(dialog.inputs['altitude'].y(), latitude.y())
        self.assertLess(dialog.controls.height(), 300)
        review = ReviewDialog(gps_review_rows(dialog.proposal))
        review.show()
        self.app.processEvents()
        self.assertTrue(review.apply_button.isVisible())
        self.app.sendEvent(review, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))
        self.app.sendEvent(review, QKeyEvent(QEvent.KeyRelease, Qt.Key_Return, Qt.NoModifier))
        review.accept()
        self.assertNotEqual(QDialog.Accepted, review.result())
        review.reject()
        self.assertEqual(before, [signature(p) for p in (self.image, self.sidecar)])

    def test_add_blocked_and_noop_review_keep_details_and_operation_counts(self):
        subprocess.run(['exiftool', '-overwrite_original', '-GPS:all=', str(self.image)], check=True, capture_output=True)
        proposal = self.proposal()
        review = ReviewDialog(gps_review_rows(proposal))
        self.assertEqual('Add GPS location', review.items[0].text(0))
        self.assertIn('1 proposed operation', review.summary.text())
        self.assertIn('No camera GPS', review.before_view.toPlainText())
        review.reject()
        self.sidecar.write_text(self.sidecar.read_text() + ' ')
        review = ReviewDialog(gps_review_rows(proposal))
        self.assertIn('1 blocked operation', review.summary.text())
        self.assertIn('changed', review.warning_label.text())
        self.assertFalse(review.apply_button.isEnabled())
        review.reject()
        noop = dict(image='image.jpg', path=str(self.image), field='Title', operation='No change required',
                    status='noop', before='Title', after='Unchanged')
        review = ReviewDialog([noop])
        self.assertTrue(review.has_proposals)
        self.assertIn('1 no-op operation', review.summary.text())
        review.reject()

    def test_editor_gps_section_is_independent_of_pins_and_loading(self):
        editor = self.editor(wait=False)
        self.assertTrue(hasattr(editor, 'gps_section'))
        self.assertIs(editor.gps_section.parentWidget(), editor.capture_section)
        self.assertGreater(editor.fields_layout.indexOf(editor.capture_section), 0)
        self.assertEqual('Checking GPS location…', editor.gps_status.text())
        self.assertFalse(editor.add_gps_button.isEnabled())

    def test_proposal_reuses_preview_and_interactive_map(self):
        dialog = self.dialog()
        self.assertTrue(hasattr(dialog, 'photo_preview'))
        self.assertTrue(hasattr(dialog, 'location_map'))
        self.assertTrue(dialog.location_map.canvas.interactive)
        self.assertTrue(dialog.sidebar.isHidden())
        self.assertEqual('Use this location', dialog.apply_button.text())

    def test_embedded_and_sidecar_conflict_is_visible_without_merging(self):
        before = [signature(p) for p in (self.image, self.sidecar)]
        editor = self.editor()
        self.assertTrue(editor.gps_status.text().startswith('GPS:'))
        self.assertIn('48.500000', editor.gps_status.text())
        self.assertIn('Sidecar image.xmp (unchanged)', editor.gps_status.text())
        self.assertIn('conflict', editor.gps_status.text())
        self.assertEqual('Edit GPS location…', editor.add_gps_button.text())
        self.assertTrue(editor.add_gps_button.isEnabled())
        self.assertEqual(before, [signature(p) for p in (self.image, self.sidecar)])

    def test_sidecar_only_state_does_not_seed_embedded_coordinates(self):
        subprocess.run(['exiftool', '-overwrite_original', '-GPS:all=', str(self.image)], check=True, capture_output=True)
        editor = self.editor()
        self.assertIn('Sidecar-only GPS', editor.gps_status.text())
        self.assertEqual('Add GPS location…', editor.add_gps_button.text())
        self.assertTrue(editor.add_gps_button.isEnabled())
        dialog = self.dialog({})
        self.wait_for(lambda: dialog.inspection_worker is None and dialog.gps_snapshot is not None)
        self.assertEqual('', dialog.inputs['latitude'].text())
        self.assertIsNone(dialog.proposal)
        self.assertNotIn('Invalid', dialog.coordinate_readout.text())

    def test_absent_gps_navigation_and_pin_changes(self):
        other = self.folder / 'absent.jpg'
        subprocess.run(['magick', '-size', '16x12', 'xc:blue', str(other)], check=True, capture_output=True)
        editor = self.editor(paths=[str(self.image), str(other)])
        editor.overview_preferences.fields = []
        editor._refresh_editor_pins()
        self.assertFalse(editor.gps_section.isHidden())
        self.assertIs(editor.gps_section.parentWidget(), editor.capture_section)
        self.assertGreater(editor.fields_layout.indexOf(editor.capture_section), 0)
        editor.navigate(1)
        self.assertEqual('Checking GPS location…', editor.gps_status.text())
        self.assertFalse(editor.add_gps_button.isEnabled())
        self.wait_for(lambda: str(other) in editor._gps_snapshots)
        self.assertEqual('No camera GPS coordinates recorded.', editor.gps_status.text())
        self.assertEqual('Add GPS location…', editor.add_gps_button.text())
        editor.navigate(-1)
        self.assertTrue(editor.gps_status.text().startswith('GPS:'))

    def test_conflicting_embedded_coordinates_disable_editing(self):
        subprocess.run(['exiftool', '-overwrite_original', '-XMP-exif:GPSLatitude=12',
                        '-XMP-exif:GPSLongitude=34', str(self.image)], check=True, capture_output=True)
        editor = self.editor()
        self.assertIn('Conflicting', editor.gps_status.text())
        self.assertIn('XMP-exif', editor.gps_status.text())
        self.assertFalse(editor.add_gps_button.isEnabled())
        self.assertFalse(editor.view_gps_button.isHidden())

    def test_unreadable_and_unsupported_sources_are_not_absent_gps(self):
        for name, contents in [('broken.jpg', b'not an image'), ('unknown.raw', b'unsupported')]:
            with self.subTest(name=name):
                path = self.folder / name; path.write_bytes(contents)
                snapshot = gps.inspect_editor_gps(str(path))
                self.assertTrue(snapshot['blocked'])
                self.assertNotIn('No camera GPS coordinates recorded.', gps.editor_gps_description(snapshot))
        png = self.folder / 'supported.png'
        subprocess.run(['magick', '-size', '16x12', 'xc:blue', str(png)], check=True, capture_output=True)
        snapshot = gps.inspect_editor_gps(str(png))
        self.assertIn('No camera GPS coordinates recorded.', gps.editor_gps_description(snapshot))
        self.assertFalse(snapshot['blocked'])

    def test_manual_and_map_entry_and_preview_preserve_source_signatures(self):
        before = [signature(p) for p in (self.image, self.sidecar)]
        dialog = self.dialog({})
        dialog.show()
        self.wait_for(lambda: dialog.proposal is not None and dialog.worker is None and dialog.photo_preview.worker is None)
        self.assertEqual('48.5', dialog.inputs['latitude'].text())
        self.assertFalse(dialog.photo_preview.canvas.image.isNull())
        canvas = dialog.location_map.canvas
        canvas.select_at(QPointF(canvas.width() / 2 + 20, canvas.height() / 2))
        self.wait_for(lambda: dialog.proposal is not None and dialog.worker is None)
        self.assertAlmostEqual(canvas.selected[1], dialog.proposal['proposed']['position'][1], places=10)
        self.assertNotEqual(2.25, dialog.proposal['proposed']['position'][1])
        # The established map emits this signal for a click or Space selection.
        dialog.location_map.canvas.position_changed.emit([-23.5, 0])
        self.wait_for(lambda: dialog.proposal is not None and dialog.worker is None)
        self.assertEqual([-23.5, 0], dialog.proposal['proposed']['position'])
        self.assertEqual([-23.5, 0], dialog.location_map.canvas.selected)
        dialog.inputs['latitude'].setText('91')
        self.wait_for(lambda: dialog.proposal is not None and dialog.worker is None)
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertTrue(dialog.proposal['blocked'])
        dialog.inputs['latitude'].setText('-12.25')
        self.wait_for(lambda: dialog.proposal is not None and dialog.worker is None)
        self.assertEqual([-12.25, 0], dialog.proposal['proposed']['position'])
        self.assertEqual(before, [signature(p) for p in (self.image, self.sidecar)])

    def test_pending_section_and_explicit_discard_preserve_metadata_draft(self):
        editor = self.editor(); path = str(self.image)
        editor.field_controls['title']['edit'].setText('Retained')
        draft = editor.drafts[path]['title']
        proposal = self.proposal(); editor.gps_drafts[path] = proposal
        editor._refresh_pending()
        self.assertIn('Current:', editor.gps_status.text())
        self.assertIn('Proposed:', editor.gps_status.text())
        self.assertEqual('Edit GPS location…', editor.add_gps_button.text())
        self.assertFalse(editor.discard_gps_button.isHidden())
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Cancel): editor.discard_gps_proposal()
        self.assertIs(proposal, editor.gps_drafts[path])
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Discard): editor.discard_gps_proposal()
        self.assertNotIn(path, editor.gps_drafts)
        self.assertIs(draft, editor.drafts[path]['title'])

    def test_standalone_location_methods_and_buttons_remain_available(self):
        dialog = LocationDialog('apply', [str(self.image)], 'select', None)
        try:
            self.assertEqual(['photo', 'map', 'manual', 'gpx'], [dialog.method.itemData(i) for i in range(dialog.method.count())])
            self.assertEqual('Review changes…', dialog.apply_button.text())
            self.assertTrue(hasattr(dialog, 'output_create'))
            self.assertTrue(dialog.location_map.store.persistent)
            self.assertTrue(dialog.selection_only)
            self.assertFalse(dialog.proposal_only)
            self.assertEqual("map", dialog.method.currentData())
            self.assertTrue(dialog.individual_map_mode())
            self.assertTrue(dialog.location_map.canvas.interactive)
            self.assertFalse(dialog.sidebar.isHidden())
        finally:
            dialog.reject()
            self.wait_for(lambda: dialog.worker is None and dialog.thumbnail_worker is None and dialog.photo_preview.worker is None)
            dialog.deleteLater(); self.app.processEvents()

    def test_valid_proposal_provenance_and_exact_signatures(self):
        before = [signature(p) for p in (self.image, self.sidecar)]
        p = self.proposal()
        self.assertEqual('valid', p['status'], p)
        self.assertEqual([48.5, 2.25], p['existing']['position'])
        self.assertEqual([-40.25, 71.5], p['proposed']['position'])
        self.assertEqual('1', p['proposed']['altitude_ref'])
        self.assertEqual('T', p['proposed']['direction_ref'])
        self.assertEqual([10, 20], p['sidecars'][0]['existing']['position'])
        self.assertTrue(p['embedded_provenance'])
        self.assertTrue(p['removed_fields'])
        self.assertFalse(p['noop'])
        self.assertEqual(before, [signature(x) for x in (self.image, self.sidecar)])
        forbidden = {'args', 'target', 'destination', 'publication', 'policy', 'approved_location', 'approval_digest'}
        def check(value):
            if isinstance(value, dict):
                self.assertFalse((forbidden - {'destination'}).intersection(value))
                if 'destination' in value:
                    self.assertIn('camera', value)  # semantic coordinate categories, not an output
                for child in value.values(): check(child)
            elif isinstance(value, list):
                for child in value: check(child)
        check(p)
        rows = gps_review_rows(p)
        self.assertTrue(any(row['status'] == 'unchanged' and 'sidecar' in row['sources'].lower() for row in rows))
        self.assertIn('timestamps', rows[0]['warning'])

    def test_sidecar_coordinates_do_not_supply_an_embedded_target(self):
        subprocess.run(['exiftool', '-overwrite_original', '-GPS:all=', str(self.image)],
                       check=True, capture_output=True)
        p = self.proposal()
        self.assertEqual('valid', p['status'], p)
        self.assertIsNone(p['existing']['position'])
        self.assertEqual([10, 20], p['sidecars'][0]['existing']['position'])
        self.assertEqual([-40.25, 71.5], p['proposed']['position'])

    def test_changed_source_blocks_dialog_acceptance(self):
        dialog = self.dialog()
        self.wait_for(lambda: dialog.proposal is not None and dialog.worker is None)
        with self.image.open('ab') as stream: stream.write(b' ')
        dialog.accept()
        self.assertNotEqual(QDialog.Accepted, dialog.result())
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertIn('regenerate', dialog.summary.text())

    def test_first_input_cancel_keeps_descriptive_draft_and_adds_no_gps(self):
        editor = self.editor(); path = str(self.image)
        editor.field_controls['title']['edit'].setText('Retained')
        original = editor.drafts[path]['title']
        def cancel(dialog):
            dialog.reject(); return QDialog.Rejected
        with patch.object(LocationDialog, 'exec', cancel): editor.add_gps_location()
        self.assertFalse(editor.gps_drafts)
        self.assertIs(original, editor.drafts[path]['title'])

    def test_invalid_numeric_input_and_optional_fields(self):
        for updates in (dict(latitude='91'), dict(longitude='-181'), dict(latitude='NaN'),
                        dict(latitude='1.1234567890123'), dict(altitude='-12001'),
                        dict(altitude='bad'), dict(direction='360'), dict(direction='-1'), dict(method='photo')):
            with self.subTest(updates=updates):
                p = self.proposal(**updates)
                self.assertEqual('blocked', p['status']); self.assertTrue(p['blocked'])
        p = self.proposal(altitude='', direction='')
        self.assertEqual('valid', p['status'])
        self.assertIsNone(p['proposed']['altitude']); self.assertIsNone(p['proposed']['direction'])

    def test_stale_fix_is_not_noop_and_canonical_coordinates_can_be_noop(self):
        p = self.proposal(latitude='48.5', longitude='2.25', altitude='', direction='')
        self.assertFalse(p['noop']); self.assertEqual('valid', p['status'])
        subprocess.run(['exiftool', '-overwrite_original', '-GPSDateStamp=', '-GPSTimeStamp=',
                        '-GPSSpeed=', str(self.image)], check=True, capture_output=True)
        p = self.proposal(latitude='48.5', longitude='2.25', altitude='', direction='')
        self.assertEqual('noop', p['status'], p)
        self.assertTrue(ReviewDialog(gps_review_rows(p)).has_proposals)

    def test_duplicate_coordinates_require_reconciliation(self):
        subprocess.run(['exiftool', '-overwrite_original', '-XMP-exif:GPSLatitude=48.5',
                        '-XMP-exif:GPSLongitude=2.25', str(self.image)], check=True, capture_output=True)
        p = self.proposal(latitude='48.5', longitude='2.25', altitude='', direction='')
        self.assertEqual('valid', p['status']); self.assertFalse(p['noop'])
        self.assertTrue(any('XMP-exif' in field for field in p['removed_fields']))

    def test_stale_source_sidecar_and_membership_block_without_rebase(self):
        for target in (self.image, self.sidecar):
            p = self.proposal(); old = p['freshness']
            with target.open('ab') as stream: stream.write(b' ')
            self.assertIn('changed', gps.proposal_problem(p))
            self.assertTrue(any(r['status'] == 'blocked' for r in gps_review_rows(p)))
            self.assertIs(old, p['freshness'])
        p = self.proposal()
        other = self.folder / 'IMAGE.XMP'; other.write_text(self.sidecar.read_text())
        self.assertIn('membership changed', gps.proposal_problem(p))
        other.unlink()
        p = self.proposal(); self.sidecar.unlink()
        self.assertIn('changed', gps.proposal_problem(p))

    def test_unsupported_jpeg_variants_and_extensions(self):
        for name, args in [('progressive.jpg', ['-interlace', 'Plane']),
                           ('wrong.png', []), ('image.dat', [])]:
            target = self.folder / name
            if name in ('wrong.png', 'image.dat'): shutil.copyfile(self.image, target)
            else: subprocess.run(['magick', '-size', '12x8', 'xc:blue', *args, str(target)], check=True, capture_output=True)
            p = gps.build_manual_proposal(str(target), self.config)
            self.assertEqual('blocked', p['status'], p)
            self.assertIn('Progressive JPEG' if name == 'progressive.jpg' else 'matching extension', p['blocked'][0])

    def test_noatime_failure_fails_closed(self):
        before = [signature(p) for p in (self.image, self.sidecar)]
        with patch('kim_preview.os.open', side_effect=PermissionError('no protected access')):
            p = self.proposal()
            inspection = gps.inspect_editor_gps(str(self.image))
        self.assertEqual('blocked', p['status']); self.assertIn('access time', p['blocked'][0])
        self.assertTrue(inspection['blocked'])
        self.assertEqual(before, [signature(p) for p in (self.image, self.sidecar)])

    def test_gps_only_and_combined_review_close_retain_all_drafts(self):
        editor = self.editor(); path = str(self.image)
        p = self.proposal(); editor.gps_drafts[path] = p
        self.assertEqual([path], editor._proposal_paths())
        editor._refresh_pending(); self.assertTrue(editor.review_button.isEnabled())
        plans = []
        def review(dialog):
            plans.append(dialog.plan)
            self.assertFalse(dialog.apply_button.isEnabled())
            dialog.back_button.click()
            return QDialog.Rejected
        with patch.object(ReviewDialog, 'exec', review): editor.review_changes()
        # Proposal rows retain their GPS identity.
        proposal_rows = editor._combined_plan()
        self.assertTrue(proposal_rows)
        self.assertTrue(all(r.get("gps") for r in proposal_rows))

        # Publication review must explicitly block unsupported GPS
        # writing while retaining the complete proposal.
        self.assertTrue(plans[0])
        self.assertTrue(any(
            r["field"] == "GPS location"
            and r["status"] == "blocked"
            for r in plans[0]
        ))
        self.assertTrue(any(
            r["field"] == "Publication"
            and r["status"] == "blocked"
            and "GPS drafts are retained" in r["warning"]
            for r in plans[0]
        ))
        self.assertTrue(all(
            r["result"] == "No output planned"
            for r in plans[0]
        ))
        self.assertIs(p, editor.gps_drafts[path])
        editor.field_controls['title']['edit'].setText('Description retained')
        draft = editor.drafts[path]['title']
        with patch.object(ReviewDialog, 'exec', review): editor.review_changes()
        proposal_rows = editor._combined_plan()
        self.assertTrue(any(
            r["field"] == "Title" and r["status"] == "valid"
            for r in proposal_rows
        ))
        self.assertTrue(any(r.get("gps") for r in proposal_rows))

        self.assertEqual(2, len(plans))
        for field in ("Title", "GPS location", "Publication"):
            self.assertTrue(any(
                r["field"] == field and r["status"] == "blocked"
                for r in plans[-1]
            ), (field, plans[-1]))

        self.assertTrue(all(
            r["result"] == "No output planned"
            for r in plans[-1]
        ))
        self.assertIs(p, editor.gps_drafts[path]); self.assertIs(draft, editor.drafts[path]['title'])

    def test_explicit_replacement_cancel_and_navigation_retention(self):
        editor = self.editor(); path = str(self.image)
        p = self.proposal(); editor.gps_drafts[path] = p
        editor.field_controls['title']['edit'].setText('Retained')
        draft = editor.drafts[path]['title']
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Cancel), patch.object(LocationDialog, 'exec') as run:
            editor.add_gps_location(); run.assert_not_called()
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes), patch.object(LocationDialog, 'exec', lambda self: QDialog.Rejected):
            editor.add_gps_location()
        self.assertIs(p, editor.gps_drafts[path]); self.assertIs(draft, editor.drafts[path]['title'])
        replacement = self.proposal(latitude='12')
        def accept(dialog):
            self.assertEqual(self.config['latitude'], dialog.inputs['latitude'].text())
            dialog.timer.stop(); dialog.proposal = replacement
            return QDialog.Accepted
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes), patch.object(LocationDialog, 'exec', accept):
            editor.add_gps_location()
        self.assertIs(replacement, editor.gps_drafts[path]); self.assertIs(draft, editor.drafts[path]['title'])
        editor._image_changed(-1); editor._image_changed(0)
        self.assertIs(replacement, editor.gps_drafts[path])

    def test_editor_close_protects_and_explicit_discard_clears_gps(self):
        editor = self.editor(); path = str(self.image); p = self.proposal()
        editor.gps_drafts[path] = p
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Cancel):
            event = QCloseEvent(); editor.closeEvent(event)
        self.assertFalse(event.isAccepted()); self.assertIs(p, editor.gps_drafts[path])
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Discard):
            event = QCloseEvent(); editor.closeEvent(event)
        self.assertFalse(editor.gps_drafts); self.assertTrue(editor._closing)

    def test_proposal_dialog_has_no_publication_settings_or_map_side_effects(self):
        before = [signature(p) for p in (self.image, self.sidecar)]
        with patch('kim_location.build_plan', side_effect=AssertionError('publication planner')), \
             patch('kim_location.allocate', side_effect=AssertionError('allocate output')), \
             patch('kim_location.assignments', side_effect=AssertionError('writer arguments')), \
             patch('kim_location_dialog.save_plan', side_effect=AssertionError('save plan')), \
             patch('kim_location_dialog.persist_units', side_effect=AssertionError('settings write')), \
             patch('kim_location_map.save_settings', side_effect=AssertionError('map settings write')), \
             patch('kim_location_map.QNetworkDiskCache', side_effect=AssertionError('map disk cache')):
            dialog = self.dialog()
            self.wait_for(lambda: dialog.proposal is not None and dialog.worker is None)
            self.assertEqual('valid', dialog.proposal['status'])
            self.assertTrue(dialog.apply_button.isEnabled())
            self.assertFalse(hasattr(dialog, 'output_create'))
            self.assertFalse(dialog.location_map.store.persistent)
            self.assertIsNone(dialog.location_map.store.network)
            dialog.location_map.online.click()
            with patch('kim_location_map.capability_problems', return_value=[]):
                dialog.location_map.store.initialize()
            self.assertIsNone(dialog.location_map.store.network.cache())
            dialog.unit_choice.setCurrentIndex((dialog.unit_choice.currentIndex() + 1) % dialog.unit_choice.count())
            self.wait_for(lambda: dialog.proposal is not None and dialog.worker is None and dialog.photo_preview.worker is None)
            dialog.accept(); self.assertEqual(QDialog.Accepted, dialog.result())
        self.assertEqual(before, [signature(p) for p in (self.image, self.sidecar)])

    def test_cancellation_interrupts_worker_and_prevents_late_acceptance(self):
        from kim_process import checkpoint
        started = []
        def slow(path, config, *, cancelled, snapshot=None):
            with gps.inspection_context(cancelled=cancelled):
                started.append(True)
                while True: checkpoint(); time.sleep(.01)
        with patch('kim_location_dialog.build_manual_proposal', slow):
            dialog = self.dialog(); dialog.timer.stop(); dialog._start_proposal()
            self.wait_for(lambda: bool(started))
            dialog.reject(); self.wait_for(lambda: dialog.worker is None)
            dialog.accept()
            self.assertIsNone(dialog.proposal); self.assertEqual(QDialog.Rejected, dialog.result())

    def test_editor_shutdown_interrupts_active_gps_input(self):
        from kim_process import checkpoint
        editor = self.editor(); started = []; dialogs = []
        before = [signature(p) for p in (self.image, self.sidecar)]
        def slow(path, config, *, cancelled, snapshot=None):
            with gps.inspection_context(cancelled=cancelled):
                started.append(True)
                while True: checkpoint(); time.sleep(.01)
        def run(dialog):
            dialogs.append(dialog)
            dialog.timer.stop(); dialog._start_proposal()
            def shut_down():
                if not started: QTimer.singleShot(10, shut_down); return
                editor.closeEvent(QCloseEvent())
            QTimer.singleShot(10, shut_down)
            QTimer.singleShot(3000, dialog.reject)
            return QDialog.exec(dialog)
        with patch('kim_location_dialog.build_manual_proposal', slow), patch.object(LocationDialog, 'exec', run):
            editor.add_gps_location()
        self.assertTrue(started); self.assertTrue(editor._closing)
        self.assertFalse(editor.gps_drafts); self.assertIsNone(editor._gps_dialog)
        self.assertIsNone(dialogs[0].worker); self.assertIsNone(dialogs[0].proposal)
        self.assertEqual(before, [signature(p) for p in (self.image, self.sidecar)])

    def test_view_on_map_still_uses_existing_report_dialog(self):
        editor = self.editor(); p = self.proposal(); editor.gps_drafts[str(self.image)] = p
        with patch('kim_location_dialog.LocationDialog') as dialog:
            editor.view_gps_on_map()
            dialog.assert_called_once_with('report', [str(self.image)], 'create', None)
            dialog.return_value.exec.assert_called_once()
        self.assertIs(p, editor.gps_drafts[str(self.image)])

    def test_meta01a_edit_gps_from_report_preserves_position_and_existing_drafts(self):
        from unittest.mock import MagicMock

        editor = self.editor()
        path = str(self.image)
        before = signature(self.image)
        editor.drafts.setdefault(path, {})['title'] = Draft(operation='Replace', value='Keep me')
        editor._gps_snapshots[path]['initial'] = {
            'method': 'manual', 'latitude': '1.0', 'longitude': '2.0',
            'altitude': '125', 'direction': '90',
        }
        captured = {}

        def fake_dialog(kind, files, policy, seeds, initial=None):
            captured['args'] = (kind, files, policy, seeds)
            captured['initial'] = initial
            mock_dlg = MagicMock()
            mock_dlg.exec.return_value = QDialog.Rejected
            mock_dlg.proposal = None
            return mock_dlg

        with patch('kim_location_dialog.LocationDialog', side_effect=fake_dialog):
            editor.edit_gps_from_report(path, (45.5017, -73.5673))

        self.assertEqual(captured['args'], ('apply', [path], 'proposal', None))
        self.assertEqual(captured['initial']['latitude'], '45.5017')
        self.assertEqual(captured['initial']['longitude'], '-73.5673')
        self.assertEqual(captured['initial']['altitude'], '125')
        self.assertEqual(captured['initial']['direction'], '90')
        self.assertEqual(editor.drafts[path]['title'].value, 'Keep me')
        self.assertEqual(signature(self.image), before)

    def test_meta01b_browser_gps_dispatch_reuses_matching_editor_safely(self):
        from PySide6.QtCore import Qt
        from kim_metadata_browser import MetadataBrowser
        from kim_metadata_gps_actions import GPSField, dispatch

        second_img = self.folder / 'second.jpg'
        shutil.copyfile(self.image, second_img)
        first, second = str(self.image), str(second_img)
        before = [signature(self.image), signature(second_img)]
        browser = MetadataBrowser([first, second])
        self.addCleanup(browser.close)
        self.wait_for(lambda: browser.worker is None)

        editor = browser.open_in_editor()
        def _clean_editor():
            editor.drafts.clear()
            editor.gps_drafts.clear()
            editor.close()
            self.wait_for(lambda: editor.worker is None and editor._gps_inspection is None and not editor.preview_workers and not editor.thumbnail_workers)
        self.addCleanup(_clean_editor)
        self.wait_for(lambda: editor.worker is None and editor._gps_inspection is None)
        editor.drafts.setdefault(first, {})['title'] = Draft(operation='Replace', value='Draft A')
        second_proposal = gps.build_manual_proposal(second, dict(self.config, latitude='48.8566', longitude='2.3522'))
        editor.gps_drafts[second] = second_proposal
        first_proposal = gps.build_manual_proposal(first, dict(self.config, latitude='45.5017', longitude='-73.5673'))

        class _FakeLocDialog:
            def __init__(self, *args, **kwargs):
                self.proposal = first_proposal
            def windowFlags(self): return Qt.Dialog
            def setParent(self, *_): pass
            def exec(self): return QDialog.Accepted
            def reject(self): pass
            def deleteLater(self): pass

        field = GPSField(first, (45.5017, -73.5673), True, 'Embedded image · EXIF · camera')
        with patch('kim_location_dialog.LocationDialog', _FakeLocDialog):
            dispatch(browser, field, ('Edit GPS', 'document-edit', True, '', (45.5017, -73.5673)))

        self.assertEqual(len(getattr(browser, '_editors', [])), 1)
        self.assertFalse(getattr(browser, '_gps_editors', []))
        self.assertEqual(editor.paths, [first, second])
        self.assertEqual(editor._active_path(), first)
        self.assertEqual(editor.drafts[first]['title'].value, 'Draft A')
        self.assertIs(editor.gps_drafts[first], first_proposal)
        self.assertIs(editor.gps_drafts[second], second_proposal)

        # Cancelling replacement keeps the existing proposal intact.
        replacement = gps.build_manual_proposal(first, dict(self.config, latitude='40.7128', longitude='-74.0060'))
        class _FakeLocDialog2(_FakeLocDialog):
            def __init__(self, *args, **kwargs):
                self.proposal = replacement
        with patch('kim_location_dialog.LocationDialog', _FakeLocDialog2), \
             patch('kim_metadata_editor.QMessageBox.question', return_value=QMessageBox.Cancel):
            dispatch(browser, field, ('Edit GPS', 'document-edit', True, '', (45.5017, -73.5673)))
        self.assertIs(editor.gps_drafts[first], first_proposal)

        # Combined ReviewDialog stays strictly read-only and ExecutionContract unauthorized.
        plan = editor._combined_plan()
        self.assertTrue(any(row.get('gps') and row.get('path') == first for row in plan))
        self.assertTrue(any(row.get('gps') and row.get('path') == second for row in plan))
        review = ReviewDialog(plan, editor, len(editor.paths))
        self.assertFalse(review.apply_button.isEnabled())
        contract = editor.snapshot_execution_contract()
        self.assertFalse(contract.publication_authorized)
        self.assertEqual(before, [signature(self.image), signature(second_img)])

        # Unrelated image selection does not hijack or replace the open Editor's paths.
        third_img = self.folder / 'third.jpg'
        shutil.copyfile(self.image, third_img)
        third = str(third_img)
        third_proposal = gps.build_manual_proposal(third, dict(self.config, latitude='51.5074', longitude='-0.1278'))
        class _FakeLocDialog3(_FakeLocDialog):
            def __init__(self, *args, **kwargs):
                self.proposal = third_proposal
        third_field = GPSField(third, (51.5074, -0.1278), True, 'Embedded image · EXIF · camera')
        with patch('kim_location_dialog.LocationDialog', _FakeLocDialog3):
            dispatch(browser, third_field, ('Edit GPS', 'document-edit', True, '', (51.5074, -0.1278)))
        self.assertEqual(editor.paths, [first, second])
        self.assertEqual(len(getattr(browser, '_gps_editors', [])), 1)
        other_editor = browser._gps_editors[0]
        def _clean_other():
            other_editor.drafts.clear()
            other_editor.gps_drafts.clear()
            other_editor.close()
            self.wait_for(lambda: other_editor.worker is None and other_editor._gps_inspection is None and not other_editor.preview_workers and not other_editor.thumbnail_workers)
        self.addCleanup(_clean_other)
        self.assertEqual(other_editor.paths, [third])
        self.assertIs(other_editor.gps_drafts[third], third_proposal)

    def test_meta01c_navigation_preserves_independent_per_image_gps_drafts(self):
        second_img = self.folder / 'second.jpg'
        shutil.copyfile(self.image, second_img)
        first, second = str(self.image), str(second_img)
        editor = self.editor(paths=[first, second])
        p1 = gps.build_manual_proposal(first, dict(self.config, latitude='45.5017', longitude='-73.5673'))
        p2 = gps.build_manual_proposal(second, dict(self.config, latitude='48.8566', longitude='2.3522'))
        editor.gps_drafts[first] = p1
        editor.gps_drafts[second] = p2
        editor._refresh_pending()

        editor.navigate(1)
        self.assertEqual(editor._active_path(), second)
        self.assertIs(editor.gps_drafts[first], p1)
        self.assertIs(editor.gps_drafts[second], p2)

        editor.navigate(-1)
        self.assertEqual(editor._active_path(), first)
        self.assertIs(editor.gps_drafts[first], p1)
        self.assertIs(editor.gps_drafts[second], p2)

        with patch('kim_metadata_editor.QMessageBox.question', return_value=QMessageBox.Discard):
            editor.discard_gps_proposal()
        self.assertNotIn(first, editor.gps_drafts)
        self.assertIs(editor.gps_drafts[second], p2)


    def test_retained_inspection_reuses_metadata_and_rejects_stale_sources(self):
        import copy

        path = str(self.image)
        before = signature(self.image), signature(self.sidecar)

        configurations = [
            dict(self.config, latitude=str(latitude))
            for latitude in (-40.25, -41.25, -42.25)
        ]

        with patch.object(
            gps, 'location_process', wraps=gps.location_process
        ) as observed:
            baseline = [
                gps.build_manual_proposal(path, config)
                for config in configurations
            ]
            self.assertEqual(6, observed.call_count)
            self.assertTrue(
                all(p['status'] == 'valid' for p in baseline)
            )

            observed.reset_mock()

            snapshot = gps.inspect_editor_gps(
                path, retain_raw=True
            )
            self.assertFalse(snapshot['blocked'])

            original_snapshot = copy.deepcopy(snapshot)

            optimized = [
                gps.build_manual_proposal(
                    path, config, snapshot=snapshot
                )
                for config in configurations
            ]

            self.assertEqual(2, observed.call_count)
            self.assertEqual(baseline, optimized)
            self.assertEqual(original_snapshot, snapshot)
            self.assertEqual(
                before,
                (signature(self.image), signature(self.sidecar)),
            )

            observed.reset_mock()

            extra = self.folder / 'image.XMP'
            extra.write_text(
                '<x:xmpmeta xmlns:x="adobe:ns:meta/"/>'
            )

            stale = gps.build_manual_proposal(
                path, self.config, snapshot=snapshot
            )
            self.assertEqual('blocked', stale['status'])
            self.assertTrue(stale['blocked'])
            self.assertEqual(0, observed.call_count)

            extra.unlink()

            # Membership restored: unchanged originals remain usable.
            recovered = gps.build_manual_proposal(
                path, self.config, snapshot=snapshot
            )
            self.assertEqual(baseline[0], recovered)
            self.assertEqual(0, observed.call_count)

            # Test source mutation independently of sidecar mutation.
            with self.image.open('ab') as stream:
                stream.write(b'disposable source mutation')

            stale = gps.build_manual_proposal(
                path, self.config, snapshot=snapshot
            )
            self.assertEqual('blocked', stale['status'])
            self.assertTrue(stale['blocked'])
            self.assertEqual(0, observed.call_count)



    def test_retained_inspection_rejects_changed_sidecar(self):
        path = str(self.image)
        snapshot = gps.inspect_editor_gps(path, retain_raw=True)
        self.assertFalse(snapshot['blocked'])

        before = signature(self.image)

        with self.sidecar.open('ab') as stream:
            stream.write(b'\\n')

        with patch.object(
            gps, 'location_process', wraps=gps.location_process
        ) as observed:
            stale = gps.build_manual_proposal(
                path, self.config, snapshot=snapshot
            )
            self.assertEqual('blocked', stale['status'])
            self.assertTrue(stale['blocked'])
            self.assertEqual(0, observed.call_count)

        self.assertEqual(before, signature(self.image))


if __name__ == '__main__': unittest.main()
