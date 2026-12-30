"""Exercise the standalone Qt workflow with disposable, source-safe fixtures."""
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from kim_icon_dialog import IconDialog
from metadata_integrity import sha256_noatime


def signature(path):
    st = path.stat()
    return sha256_noatime(path), st.st_size, st.st_atime_ns, st.st_mtime_ns, st.st_ctime_ns


class IconDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'Artwork sample.png'
        subprocess.run(['magick', '-size', '240x120', 'xc:navy', str(self.source)],
                       check=True, timeout=10)
        os.utime(self.source, ns=(10**18, 15 * 10**17))
        self.before = signature(self.source)
        self.preferences = QSettings(str(self.root / 'dialog.ini'), QSettings.IniFormat)
        self.review_preferences = QSettings(str(self.root / 'review.ini'), QSettings.IniFormat)
        self.dialog = IconDialog(self.source, preferences=self.preferences, review_preferences=self.review_preferences)
        self.addCleanup(self.close_dialog)
        self.dialog.show()

    def wait(self, predicate, seconds=10):
        deadline = time.monotonic() + seconds
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(predicate(), 'Timed out waiting for the dialog')
        self.app.processEvents()

    def ready(self):
        self.wait(lambda: self.dialog.review_button.isEnabled())

    def close_dialog(self):
        self.dialog.reject()
        self.wait(lambda: not self.dialog.isVisible())
        self.assertEqual(signature(self.source), self.before)

    def test_updating_preview_keeps_artwork_and_layout_until_current(self):
        self.ready()
        d = self.dialog
        before = (d.original_canvas.geometry(), d.canvas.geometry(), d.strip_scroll.geometry())
        pixels = (d.original_canvas.image.cacheKey(), d.canvas.image.cacheKey())
        d.padding.setValue(d.padding.value() + 10)
        self.app.processEvents()
        self.assertEqual((d.original_canvas.image.cacheKey(), d.canvas.image.cacheKey()), pixels)
        self.assertTrue(d.strip_scroll.isVisible())
        self.assertFalse(d.review_button.isEnabled())
        self.assertIn('Updating', d.status.text())
        self.assertEqual((d.original_canvas.geometry(), d.canvas.geometry(), d.strip_scroll.geometry()), before)
        self.ready()
        self.assertEqual(d.original_canvas.image.cacheKey(), pixels[0])
        self.assertNotEqual(d.canvas.image.cacheKey(), pixels[1])
        self.assertEqual((d.original_canvas.geometry(), d.canvas.geometry(), d.strip_scroll.geometry()), before)

    def test_review_cancel_returns_to_settings(self):
        self.ready()
        dialog = self.dialog
        current = dialog.current.plan
        pixels = dialog.canvas.image.cacheKey()

        dialog.review_button.click()
        self.assertIsNotNone(dialog.review_dialog)
        dialog.review_dialog.cancel_button.click()
        self.wait(lambda: dialog.review_dialog is None)

        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.current.plan, current)
        self.assertEqual(dialog.canvas.image.cacheKey(), pixels)
        self.assertFalse(current.destination.exists())

    def test_default_review_and_back_preserve_source(self):
        self.ready()
        self.assertEqual(self.dialog.name.text(), 'Artwork-sample')
        self.assertEqual(self.dialog.destination.entry.text(), '')
        output = self.root / 'Artwork-sample_icons'
        self.assertFalse(output.exists())
        self.dialog.review_button.click()
        review = self.dialog.review_dialog
        self.assertEqual(review.plan.destination, output)
        self.assertEqual(len(review.inventory.file_items), 4)
        review.back_button.click()
        self.wait(lambda: self.dialog.review_dialog is None)
        self.assertEqual(self.dialog.name.text(), 'Artwork-sample')
        self.assertFalse(output.exists())

    def test_review_inventory_selector_destination_and_button_conventions(self):
        from kim_dialog_buttons import style_button
        self.ready()
        d = self.dialog
        pixels = d.canvas.image.cacheKey()
        d.review_button.click()
        review = d.review_dialog
        self.app.processEvents()
        self.assertEqual([review.inventory.headerItem().text(i) for i in range(4)],
                         ['Filename', 'Dimensions', 'Format', 'Status'])
        self.assertEqual([review.inventory.file_items[i].text(2) for i in range(4)], ['ICO', 'PNG', 'PNG', 'PNG'])
        self.assertEqual(review.destination.output_label.text(), 'Output folder')
        self.assertGreater(review.preview_variants.count(), 1)
        self.assertEqual(review.preview_variants.currentText(), 'Prepared artwork')
        self.assertLess(review.inventory.columnWidth(3), review.inventory.columnWidth(0))
        self.assertGreater(review.inventory.columnWidth(3), review.inventory.columnWidth(2))
        self.assertLess(review.back_button.x(), review.apply_button.x())
        self.assertLess(review.apply_button.x(), review.cancel_button.x())
        from PySide6.QtWidgets import QPushButton
        for button, kind in ((review.back_button, 'back'), (review.apply_button, 'apply'),
                             (review.cancel_button, 'cancel'), (d.review_button, 'review')):
            reference = QPushButton()
            style_button(reference, kind, workflow_colors=True)
            self.assertEqual(button.icon().pixmap(16, 16).toImage(),
                             reference.icon().pixmap(16, 16).toImage())
        review.back_button.click()
        self.wait(lambda: d.review_dialog is None)
        self.assertEqual(d.canvas.image.cacheKey(), pixels)
        d.zip_button.setChecked(True)
        self.assertEqual(d.destination.output_label.text(), 'Output archive')
        self.ready()
        d.review_button.click()
        self.assertEqual(d.review_dialog.destination.output_label.text(), 'Output archive')
        self.assertEqual(d.review_dialog.plan.publication, 'zip')
        d.review_dialog.back_button.click()

    def test_platform_controls_and_custom_validation(self):
        self.ready()
        p = self.dialog.platforms
        self.assertFalse(p.toggles['linux'].isEnabled())
        p.checks['linux'].setChecked(True)
        p.checks['windows'].setChecked(True)
        p.toggles['linux'].setChecked(True)
        self.assertTrue(p.panels['linux'].isVisible())
        self.assertTrue(p.hicolor.currentData())
        p.toggles['windows'].setChecked(True)
        self.assertFalse(p.panels['linux'].isVisible())
        self.assertTrue(p.panels['windows'].isVisible())
        p.checks['custom'].setChecked(True)
        self.assertTrue(p.panels['custom'].isVisible())
        self.assertFalse(p.custom_ico.isVisible())
        p.include_custom_ico.setChecked(True)
        self.assertTrue(p.custom_ico.isVisible())
        self.assertEqual(p.custom_ico.table.cellWidget(0, 0).maximum(), 256)
        p.custom_png.add_pair(128, 128)
        self.wait(lambda: self.dialog.active is None and 'unique positive' in self.dialog.status.text())
        self.assertFalse(self.dialog.review_button.isEnabled())
        self.assertTrue(self.dialog.canvas.image.isNull())
        p.custom_png.remove.click()
        self.ready()
        self.assertEqual(self.dialog.current.plan.settings.platforms, ('website', 'linux', 'windows', 'custom'))

    def test_candidate_preloading_reuses_protected_pixels(self):
        from unittest.mock import patch
        import kim_icon_core as core

        self.ready()
        d = self.dialog

        alternate = self.root / 'Alternate.png'
        subprocess.run(
            ['magick', '-size', '120x240', 'xc:red', str(alternate)],
            check=True, timeout=10,
        )
        os.utime(alternate, ns=(10**18, 15 * 10**17))
        before = signature(alternate)

        item = d.add_source_candidate(alternate)
        d.prefetch_next()

        self.wait(
            lambda: alternate in d.source_caches
            and d.active is None,
            seconds=20,
        )

        cached = d.source_caches[alternate]
        self.assertTrue(cached.images)
        self.assertEqual(cached.source.path, alternate)

        with patch.object(
            core, 'preview', wraps=core.preview
        ) as render:
            d.source_list.setCurrentItem(item)
            self.ready()
            self.assertEqual(d.current.plan.source.path, alternate)
            self.assertEqual(render.call_count, 0)

            first = d.source_list.item(0)
            d.source_list.setCurrentItem(first)
            self.ready()
            self.assertEqual(d.current.plan.source.path, self.source)
            self.assertEqual(render.call_count, 0)

        self.assertEqual(signature(alternate), before)
        self.assertFalse((self.root / 'Alternate_icons').exists())

    def test_source_selection_resets_preview_and_preserves_new_source(self):
        from unittest.mock import patch
        self.ready()
        alternate = self.root / 'New logo.svg'
        alternate.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">'
                             '<circle cx="24" cy="24" r="20" fill="red"/></svg>')
        os.utime(alternate, ns=(10**18, 15 * 10**17))
        before = signature(alternate)
        with patch('kim_icon_dialog.choose_source', return_value=alternate):
            self.dialog.source_button.click()
        self.assertFalse(self.dialog.review_button.isEnabled())
        self.ready()
        self.assertFalse(self.dialog.original_canvas.image.isNull())
        self.assertEqual(self.dialog.name.text(), 'New-logo')
        self.assertIn('SVG', self.dialog.source_info.text())
        self.assertTrue(self.dialog.platforms.website_svg.isEnabled())
        self.assertFalse(self.dialog.filter.isVisible())
        self.assertEqual(signature(alternate), before)
        from dataclasses import replace
        import kim_icon_core as core

        plan = self.dialog.current.plan
        wrong_format = replace(plan, source=replace(plan.source, kind='SVG'))
        with self.assertRaises(ValueError):
            core.preview_source(wrong_format)

    def test_publication_format_destination_and_icon_name_reuse_pixels(self):
        from unittest.mock import patch
        import kim_icon_core as core

        self.ready()
        pixels = self.dialog.current.images.copy()
        folder = self.root / 'selected'
        folder.mkdir()
        with patch.object(core, 'preview', wraps=core.preview) as render:
            self.dialog.zip_button.setChecked(True)
            self.dialog.name.setText('Other-icon')
            self.dialog.destination.entry.setText(str(folder))
            self.dialog.destination.submit()
            self.assertFalse(self.dialog.review_button.isEnabled())
            self.ready()
            self.assertEqual(render.call_count, 0)
            self.assertEqual(pixels, self.dialog.current.images)
        self.assertEqual(self.dialog.current.plan.destination, folder / 'Other-icon_icons.zip')
        self.assertEqual(self.dialog.current.plan.settings.icon_name, 'Other-icon')
        self.assertEqual(list(folder.iterdir()), [])

    def test_svg_cache_renders_only_missing_pixels_across_target_and_plan_changes(self):
        from unittest.mock import patch
        import kim_icon_core as core
        import kim_svg as svg

        d = self.dialog
        self.ready()
        path = self.root / 'SVG cache exercise.svg'
        path.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
                        '<circle cx="256" cy="256" r="170" fill="navy"/></svg>')
        os.utime(path, ns=(10**18, 15 * 10**17))
        before = signature(path)
        destination = self.root / 'new folder'
        destination.mkdir()
        with patch.object(svg, 'qualify', wraps=svg.qualify) as qualify, \
                patch.object(core, '_render_vectors', wraps=core._render_vectors) as render:
            d.set_source(path)
            self.ready()
            self.assertEqual(qualify.call_count, 1)
            initial = render.call_count
            for change in (lambda: d.name.setText('different-name'), lambda: d.zip_button.setChecked(True),
                           lambda: d.ico.setCurrentIndex(1), lambda: d.preview_background.setCurrentIndex(1)):
                change()
                self.ready()
                self.assertEqual(render.call_count, initial)
            d.destination.entry.setText(str(destination))
            d.destination.submit()
            self.ready()
            self.assertEqual(render.call_count, initial)
            d.platforms.checks['windows'].setChecked(True)
            self.ready()
            self.assertEqual(render.call_count, initial + 1)
            self.assertEqual({r.width for r in render.call_args.args[1]}, {24, 48, 64})
            for enabled in (False, True):
                d.platforms.checks['windows'].setChecked(enabled)
                self.ready()
                self.assertEqual(render.call_count, initial + 1)
            d.align_x.setCurrentIndex(1)  # A square source already fills the aligned box.
            self.ready()
            self.assertEqual(render.call_count, initial + 1)
            d.padding.setValue(15)
            self.ready()
            self.assertEqual(render.call_count, initial + 2)
            d.review_button.click()
            review = d.review_dialog
            review.preview_variants.setCurrentIndex(0)
            review.back_button.click()
            self.assertEqual(render.call_count, initial + 2)
            self.assertEqual(qualify.call_count, 1)
        self.assertEqual(signature(path), before)

    def test_source_identity_change_blocks_cached_review_and_clears_artwork(self):
        self.ready()
        path = self.root / 'Changeable.svg'
        path.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 50 50">'
                        '<rect width="50" height="50" fill="red"/></svg>')
        self.dialog.set_source(path)
        self.ready()
        path.unlink()
        self.dialog.review_button.click()
        self.assertIsNone(self.dialog.review_dialog)
        self.assertTrue(self.dialog.original_canvas.image.isNull())
        self.assertTrue(self.dialog.canvas.image.isNull())
        self.assertFalse(self.dialog.review_button.isEnabled())
        self.assertIn('unavailable', self.dialog.status.text())

    def test_apply_clears_previews_if_source_identity_changes_during_review(self):
        self.ready()
        path = self.root / 'Changed during review.svg'
        path.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 50 50">'
                        '<rect width="50" height="50" fill="red"/></svg>')
        self.dialog.set_source(path)
        self.ready()
        self.dialog.review_button.click()
        review = self.dialog.review_dialog
        target = review.plan.destination
        path.write_text(path.read_text().replace('red', 'blue'))
        review.apply_button.click()
        self.assertFalse(review.apply_button.isEnabled())
        self.assertIsNone(review.plan)
        self.assertFalse(target.exists())
        self.assertTrue(review.original.image.isNull())
        self.assertTrue(review.planned.image.isNull())
        self.assertTrue(self.dialog.original_canvas.image.isNull())
        self.assertIn('source image changed', review.status.text())
        review.back_button.click()

    def test_display_only_controls_do_not_invalidate_plan(self):
        from unittest.mock import patch
        import kim_icon_core as core

        p = self.dialog.platforms
        p.checks['pwa'].setChecked(True)
        p.maskable.setChecked(True)
        self.ready()
        mask = next(r for r in self.dialog.current.available if r.maskable and r.width == 512)
        self.dialog.preview_variants.setCurrentIndex(self.dialog.variant_index(mask))
        self.ready()
        plan = self.dialog.current.plan
        revision = self.dialog.revision
        with patch.object(core, 'preview', wraps=core.preview) as render:
            self.dialog.preview_background.setCurrentIndex(1)
            self.dialog.mask_shape.setCurrentIndex(1)
            self.dialog.safe_area.setChecked(True)
            self.app.processEvents()
            self.assertEqual(render.call_count, 0)
        self.assertIs(self.dialog.current.plan, plan)
        self.assertEqual(self.dialog.revision, revision)
        self.assertEqual(self.dialog.canvas.mask, 'circle')
        self.assertTrue(self.dialog.canvas.guide)
        self.assertEqual(self.dialog.canvas.background, 'dark')

    def test_preview_is_debounced_and_stale_request_is_discarded(self):
        from threading import Event
        from unittest.mock import patch
        from kim_process import cancelled
        import kim_icon_core as core

        entered = Event()
        interrupted = Event()
        released = Event()
        self.addCleanup(released.set)
        actual = core.preview
        requests = []

        def render(plan, renders):
            requests.append(plan.settings.padding)
            if plan.settings.padding == 9:
                entered.set()
                deadline = time.monotonic() + 5
                while not released.is_set() and time.monotonic() < deadline:
                    if cancelled():
                        interrupted.set()
                    time.sleep(.01)
                return {}  # Deliberately return from an obsolete request.
            return actual(plan, renders)

        self.ready()
        visible = self.dialog.canvas.image.cacheKey()
        with patch.object(core, 'preview', side_effect=render):
            self.dialog.padding.setValue(7)
            self.dialog.padding.setValue(9)
            self.wait(entered.is_set)
            stale = self.dialog.active.request.revision
            self.dialog.padding.setValue(11)
            self.wait(interrupted.is_set)
            self.assertGreater(self.dialog.revision, stale)
            self.assertFalse(self.dialog.review_button.isEnabled())
            self.assertEqual(self.dialog.canvas.image.cacheKey(), visible)
            released.set()
            self.ready()
        self.assertEqual(requests, [9, 11])
        self.assertEqual(self.dialog.current.plan.settings.padding, 11)
        self.assertNotEqual(self.dialog.canvas.image.cacheKey(), visible)

    def test_window_close_waits_for_preview_cancellation(self):
        from threading import Event
        from unittest.mock import patch
        from kim_process import checkpoint
        import kim_icon_core as core

        entered = Event()

        def render(_plan, _renders):
            entered.set()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                checkpoint()
                time.sleep(.01)
            raise AssertionError('Preview was not cancelled')

        self.ready()
        with patch.object(core, 'preview', side_effect=render):
            self.dialog.padding.setValue(8)
            self.wait(entered.is_set)
            self.dialog.close()
            self.wait(lambda: self.dialog.active is None and not self.dialog.isVisible())

    def test_review_uses_full_zip_inventory_and_replans_destination(self):
        self.dialog.platforms.checks['linux'].setChecked(True)
        self.dialog.platforms.checks['macos'].setChecked(True)
        self.dialog.zip_button.setChecked(True)
        self.ready()
        self.dialog.review_button.click()
        review = self.dialog.review_dialog
        old = review.plan
        self.assertEqual(review.inventory.headerItem().text(0), 'Filename')
        self.assertEqual([review.inventory.file_items[i].text(0) for i in range(len(review.inventory.file_items))],
                         list(old.inventory))
        self.assertTrue(any(path.startswith('linux/hicolor/') for path in old.inventory))
        self.assertTrue(any('@2x' in review.inventory.file_items[i].toolTip(1)
                            for i in range(len(review.inventory.file_items))))
        folder = self.root / 'override'
        folder.mkdir()
        review.destination.entry.setText(str(folder))
        review.destination.submit()
        self.assertFalse(review.apply_button.isEnabled())
        self.assertIsNone(review.plan)
        self.wait(review.apply_button.isEnabled)
        self.assertIsNot(review.plan, old)
        self.assertEqual(review.plan.destination, folder / 'Artwork-sample_icons.zip')
        self.assertEqual(list(folder.iterdir()), [])
        review.back_button.click()
        self.wait(lambda: self.dialog.review_dialog is None)
        self.assertEqual(self.dialog.destination.entry.text(), str(folder))

    def test_shared_destination_picker_and_invalid_review(self):
        from unittest.mock import patch
        from kim_review_ui import DestinationControls

        self.ready()
        d = self.dialog
        self.assertIsInstance(d.destination, DestinationControls)
        self.assertTrue(d.destination.entry.isReadOnly())
        self.assertTrue(d.destination.output_label.isHidden())
        self.assertTrue(d.destination.planned.isHidden())
        self.assertEqual(
            d.destination.feedback.text(),
            'Destination: Beside each source',
        )
        self.assertEqual(
            d.destination.planned.text(),
            str(d.current.plan.destination),
        )
        self.assertEqual(
            d.current.plan.destination.parent,
            d.current.plan.source.path.parent,
        )

        d.review_button.click()
        review = d.review_dialog
        self.assertIsInstance(review.destination, DestinationControls)
        self.assertFalse(review.destination.output_label.isHidden())
        self.assertFalse(review.destination.planned.isHidden())
        self.assertTrue(review.destination.planned.isReadOnly())
        original = review.plan.destination

        missing = self.root / 'missing destination'
        review.destination.entry.setText(str(missing))
        review.destination.submit()
        self.assertFalse(review.apply_button.isEnabled())
        self.assertIsNone(review.plan)
        self.app.processEvents()
        self.assertFalse(review.apply_button.isEnabled())

        folder = self.root / 'shared picker destination'
        folder.mkdir()

        with patch(
            'kim_review_ui.QFileDialog.getExistingDirectory',
            return_value=str(folder),
        ):
            review.destination.choose.click()

        self.wait(review.apply_button.isEnabled)
        self.assertEqual(
            review.plan.destination,
            folder / original.name,
        )
        self.assertEqual(
            review.destination.planned.text(),
            str(review.plan.destination),
        )
        self.assertEqual(
            review.destination.entry.text(),
            str(folder),
        )

        review.destination.beside.click()
        self.wait(review.apply_button.isEnabled)
        self.assertEqual(review.plan.destination, original)
        self.assertEqual(review.destination.entry.text(), '')
        self.assertFalse(original.exists())
        self.assertEqual(list(folder.iterdir()), [])

        review.back_button.click()
        self.wait(lambda: d.review_dialog is None)

    def test_review_dialog_preserves_logical_alias_and_canonical_binding(self):
        from unittest.mock import patch
        real = self.root / 'alias physical target'
        real.mkdir()
        alias = self.root / 'alias logical link'
        alias.symlink_to(real, target_is_directory=True)

        d = self.dialog
        self.ready()
        d.review_button.click()
        review = d.review_dialog
        self.assertIsNotNone(review)
        try:
            with patch(
                'kim_review_ui.QFileDialog.getExistingDirectory',
                return_value=str(alias),
            ):
                review.destination.choose.click()

            self.wait(review.apply_button.isEnabled)
            self.assertEqual(
                review.destination.entry.text(),
                str(alias),
            )
            # Review presents the logical directory alias spelling...
            self.assertEqual(
                review.destination.planned.text(),
                str(alias / review.plan.destination.name),
            )
            self.assertEqual(
                review.destination.planned.toolTip(),
                str(alias / review.plan.destination.name),
            )
            # ...while the plan remains bound to the canonical physical directory.
            self.assertEqual(
                review.plan.destination,
                real / review.plan.destination.name,
            )
            self.assertEqual(
                review.plan.logical_destination,
                alias / review.plan.destination.name,
            )
        finally:
            review.back_button.click()
            self.wait(lambda: d.review_dialog is None)

    def test_completion_reports_canonical_path_if_alias_moves_during_staging(self):
        from unittest.mock import patch
        import kim_icon_core as core

        real = self.root / 'original destination'
        other = self.root / 'other destination'
        real.mkdir()
        other.mkdir()
        alias = self.root / 'selected alias'
        alias.symlink_to(real, target_is_directory=True)
        dialog = self.dialog
        self.ready()
        dialog.review_button.click()
        review = dialog.review_dialog
        published = []
        dialog.published.connect(published.append)
        real_generate = core._generate

        def redirect(*args, **kwargs):
            result = real_generate(*args, **kwargs)
            alias.unlink()
            alias.symlink_to(other, target_is_directory=True)
            return result

        try:
            with patch('kim_review_ui.QFileDialog.getExistingDirectory', return_value=str(alias)):
                review.destination.choose.click()
            self.wait(review.apply_button.isEnabled)
            expected = review.plan.destination
            self.assertEqual(expected.parent, real)
            with patch.object(core, '_generate', redirect):
                review.apply_button.click()
                self.wait(lambda: dialog.review_dialog is None, seconds=20)

            self.assertEqual(published, [expected])
            self.assertTrue(expected.exists())
            self.assertEqual(list(other.iterdir()), [])
            self.assertEqual(dialog.status.toolTip(), str(expected))
            self.assertNotIn(str(alias), dialog.status.text())
        finally:
            if dialog.review_dialog is not None:
                review.reject()
                self.wait(lambda: dialog.review_dialog is None, seconds=20)

    def test_blocked_review_cannot_approve(self):
        from unittest.mock import patch
        import kim_icon_core as core

        vector = self.root / 'Icon.svg'
        vector.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
                          '<rect width="32" height="32" fill="blue"/></svg>')
        os.utime(vector, ns=(10**18, 15 * 10**17))
        before = signature(vector)
        self.dialog.set_source(vector)
        self.ready()
        from dataclasses import replace
        actual = core.plan

        with patch.object(core, 'plan', side_effect=lambda *a, **kw:
                          replace(actual(*a, **kw), blocked=('An output encoder is unavailable.',))):
            self.dialog.padding.setValue(5)
            self.ready()
        self.dialog.review_button.click()
        review = self.dialog.review_dialog
        self.assertTrue(review.plan.blocked)
        self.assertIn('Blocked:', review.status.text())
        self.assertFalse(review.apply_button.isEnabled())
        with patch.object(core, 'approve', wraps=core.approve) as approve:
            review.apply()
            self.assertEqual(approve.call_count, 0)
        self.assertFalse(review.plan.destination.exists())
        self.assertEqual(signature(vector), before)
        review.back_button.click()

    def test_existing_destination_is_reported_and_never_replaced(self):
        self.ready()
        destination = self.dialog.current.plan.destination
        destination.write_bytes(b'occupied')
        self.dialog.padding.setValue(6)
        self.wait(lambda: self.dialog.active is None and 'already exists' in self.dialog.status.text())
        self.assertFalse(self.dialog.review_button.isEnabled())
        self.assertTrue(self.dialog.canvas.image.isNull())
        self.assertEqual(destination.read_bytes(), b'occupied')

    def test_execution_uses_exact_review_and_reports_committed_output(self):
        from unittest.mock import patch
        from PySide6.QtCore import QThread
        import kim_icon_core as core

        self.ready()
        self.dialog.review_button.click()
        review = self.dialog.review_dialog
        plan = review.plan
        actual = core.execute
        calls = []

        def execute(current, approval, *, retained=None):
            calls.append((current, approval.plan))
            self.assertIsNotNone(retained)
            self.assertIs(retained.plan, current)
            self.assertTrue(retained.entries)
            output = actual(
                current, approval, retained=retained,
            )
            # A late cancellation cannot reverse an already committed output.
            QThread.currentThread().requestInterruption()
            return output

        with patch.object(core, 'execute', side_effect=execute):
            review.apply_button.click()
            self.wait(lambda: self.dialog.review_dialog is None and self.dialog.cancel_button.text() == 'Done')
        self.assertIn('created successfully', self.dialog.status.text())
        self.dialog.cancel_button.click()
        self.wait(lambda: not self.dialog.isVisible())
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0][0], plan)
        self.assertIs(calls[0][1], plan)
        self.assertIsNone(self.dialog.completion)
        self.assertEqual(
            self.dialog.result(),
            QDialog.DialogCode.Accepted,
        )
        self.assertTrue(plan.destination.is_dir())
        self.assertEqual({item.relative_to(plan.destination).as_posix() for item in plan.destination.rglob('*') if item.is_file()}, set(plan.inventory))

    def test_execution_cancellation_reports_no_publication(self):
        from threading import Event
        from unittest.mock import patch
        from kim_process import checkpoint
        import kim_icon_core as core

        entered = Event()

        def execute(_plan, _approval, *, retained=None):
            entered.set()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                checkpoint()
                time.sleep(.01)
            raise AssertionError('Execution was not cancelled')

        self.ready()
        self.dialog.review_button.click()
        review = self.dialog.review_dialog
        with patch.object(core, 'execute', side_effect=execute):
            review.apply_button.click()
            self.wait(entered.is_set)
            review.progress.cancel_button.click()
            self.wait(lambda: review.worker is None)
        self.assertIn('cancelled', review.status.text())
        self.assertFalse(review.plan.destination.exists())
        self.assertIsNone(self.dialog.completion)
        review.back_button.click()

    def test_standalone_picker_reads_protected_thumbnails(self):
        from PySide6.QtCore import QTimer
        from kim_photo_selection import ImagePicker

        self.ready()
        selected = []
        deadline = time.monotonic() + 5

        def choose():
            picker = self.dialog.findChild(ImagePicker)
            path = str(self.source)
            if picker is not None and path in picker.thumbnail_cache:
                item = picker.image_items[path]
                picker.grid.setCurrentItem(item)
                item.setSelected(True)
                selected.append(path)
                picker.accept()
            elif time.monotonic() < deadline:
                QTimer.singleShot(50, choose)
            elif picker is not None:
                picker.reject()

        QTimer.singleShot(50, choose)
        self.dialog.source_button.click()
        self.ready()
        self.assertEqual(selected, [str(self.source)])
        self.assertEqual(signature(self.source), self.before)

    def test_inspection_failure_ends_loading_and_recovers(self):
        self.ready()
        invalid = self.root / 'broken.svg'
        invalid.write_text('<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>')
        os.utime(invalid, ns=(10**18, 15 * 10**17))
        original = signature(invalid)
        self.dialog.set_source(invalid)
        self.wait(lambda: self.dialog.active is None and 'SVG' in self.dialog.status.text())
        self.assertEqual(self.dialog.original_canvas.message, 'Original preview unavailable')
        self.assertTrue(self.dialog.original_canvas.image.isNull())
        self.assertEqual(self.dialog.canvas.message, 'Preview unavailable')
        self.assertFalse(self.dialog.review_button.isEnabled())
        self.assertEqual(signature(invalid), original)
        self.dialog.set_source(self.source)
        self.ready()
        self.assertFalse(self.dialog.original_canvas.image.isNull())
        self.assertFalse(self.dialog.canvas.image.isNull())

    def test_restores_preview_splitter_and_geometry(self):
        self.ready()
        self.dialog.resize(780, 700)
        self.dialog.splitter.setSizes([325, 445])
        self.app.processEvents()
        ratios = self.dialog.splitter.sizes()
        self.dialog.reject()
        self.wait(lambda: not self.dialog.isVisible())
        replacement = IconDialog(preferences=self.preferences, review_preferences=self.review_preferences)
        self.addCleanup(replacement.reject)
        replacement.show()
        self.app.processEvents()
        sizes = replacement.splitter.sizes()
        self.assertAlmostEqual(sizes[0] / sum(sizes), ratios[0] / sum(ratios), delta=.04)
        self.assertTrue(replacement.screen().availableGeometry().contains(replacement.geometry()))
