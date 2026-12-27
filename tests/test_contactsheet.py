"""Bounded end-to-end tests for the standalone contact-sheet action."""
import json
import shutil
import unittest
from support import Workspace


class ContactSheetTests(unittest.TestCase):
    def setUp(self):
        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.source = self.w.ppm('in/one.ppm')
        self.w.path('out').mkdir()
        tools = {name: shutil.which(name) for name in ('magick', 'identify')}
        if not all(tools.values()):
            raise unittest.SkipTest('ImageMagick tools unavailable')
        plan = json.loads(self.w.plan.read_text())
        plan['real_contactsheet_tools'] = tools
        self.w.plan.write_text(json.dumps(plan))
        self.w.env['KIM_POLICY'] = 'create'
        self.w.env['MAGICK_TEMPORARY_PATH'] = str(self.w.control / 'tmp')
        self.w.env['MAGICK_THREAD_LIMIT'] = '1'

    def test_contactsheet_prints_labeled_pdf_and_preserves_source(self):
        target = self.w.path('out/contact.pdf')
        before = self.w.observe(self.source)
        result = self.w.dispatch('contactsheet', '--dpi', '150', '--grid', '3x4',
                                 '--output', target, '--', self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.w.observe(self.source), before)
        self.assertTrue(target.is_file())
        self.assertTrue(target.read_bytes().startswith(b'%PDF-'))
        self.assertFalse(list(self.w.path('out').glob('.kimng-stage.*')))

    def test_invalid_options_do_not_publish(self):
        target = self.w.path('out/contact.pdf')
        result = self.w.dispatch('contactsheet', '--grid', '8x100',
                                 '--output', target, '--', self.source)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.w.path('out').glob('.kimng-stage.*')))

    def test_failed_render_does_not_replace_existing_pdf(self):
        target = self.w.path('out/contact.pdf')
        target.write_bytes(b'existing destination')
        before = self.w.observe(target)
        self.w.approve_overwrite()
        self.w.respond('magick', status=1)
        result = self.w.dispatch('contactsheet', '--dpi', '150', '--grid', '3x4',
                                 '--output', target, '--', self.source)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.w.observe(target), before)
        self.assertFalse(list(self.w.path('out').glob('.kimng-stage.*')))

    def test_create_mode_preserves_occupied_destination_and_uses_numbered_output(self):
        target = self.w.path('out/contact.pdf')
        target.write_bytes(b'existing unrelated PDF')
        before_target = self.w.observe(target)
        before_source = self.w.observe(self.source)

        result = self.w.dispatch('contactsheet', '--dpi', '150', '--grid', '3x4',
                                 '--output', target, '--', self.source)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.w.observe(target), before_target)
        self.assertEqual(self.w.observe(self.source), before_source)
        numbered = self.w.path('out/contact_1.pdf')
        self.assertTrue(numbered.is_file())
        self.assertTrue(numbered.read_bytes().startswith(b'%PDF-'))
        self.assertFalse(list(self.w.path('out').glob('.kimng-stage.*')))

    def test_overwrite_mode_refuses_symlink_destination(self):
        protected = self.w.path('out/protected.pdf')
        protected.write_bytes(b'protected PDF')
        target = self.w.path('out/contact.pdf')
        target.symlink_to(protected.name)
        before_target = self.w.observe(target)
        before_protected = self.w.observe(protected)
        before_source = self.w.observe(self.source)
        self.w.approve_overwrite()

        result = self.w.dispatch('contactsheet', '--dpi', '150', '--grid', '3x4',
                                 '--output', target, '--', self.source)

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.w.observe(target), before_target)
        self.assertEqual(self.w.observe(protected), before_protected)
        self.assertEqual(self.w.observe(self.source), before_source)
        self.assertFalse(list(self.w.path('out').glob('.kimng-stage.*')))

    def test_failed_pdf_validation_preserves_existing_output(self):
        target = self.w.path('out/contact.pdf')
        target.write_bytes(b'existing unrelated PDF')
        before_target = self.w.observe(target)
        before_source = self.w.observe(self.source)
        self.w.approve_overwrite()
        self.w.respond_to('identify', '-regard-warnings', {'status': 70})

        result = self.w.dispatch('contactsheet', '--dpi', '150', '--grid', '3x4',
                                 '--output', target, '--', self.source)

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(any(call['tool'] == 'magick' and
                            call['argv'][-1].startswith('PDF:') for call in result.calls))
        self.assertEqual(self.w.observe(target), before_target)
        self.assertEqual(self.w.observe(self.source), before_source)
        self.assertFalse(list(self.w.path('out').glob('.kimng-stage.*')))

    def test_gallery_assets_are_scoped_to_gallery_action(self):
        source = (self.w.production).read_text()
        gallery = source.split('action_gallery() {', 1)[1].split('\naction_print() {', 1)[0]
        album = source.split('action_album() {', 1)[1].split('\naction_compress() {', 1)[0]
        self.assertIn('local -a files=() image_assets=() thumb_assets=()', gallery)
        self.assertNotIn('image_assets=()', album)


class ContactSheetGeometryReuseTests(unittest.TestCase):
    def _make_jpeg(self, path, size='64x32', *, orientation=None):
        import subprocess
        subprocess.run(['magick', '-size', size, 'xc:#336699', str(path)], check=True, timeout=5)
        if orientation is not None:
            subprocess.run(
                ['exiftool', '-overwrite_original', '-q', f'-Orientation#={orientation}', '-n', str(path)],
                check=True,
                timeout=5,
            )

    def _settings(self):
        import kim_composition as kc
        return dict(kc.CONTACT_DEFAULTS, grid='3x4', dpi='150')

    def test_freeze_and_render_reuse_qualified_jpeg_geometry_with_exif_swap(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import kim_composition as kc
        from kim_process import identity

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img1 = root / 'landscape.jpg'
            img2 = root / 'rotated.jpg'
            target = root / 'sheet.pdf'
            self._make_jpeg(img1, '64x32')
            self._make_jpeg(img2, '64x32', orientation=6)

            geom_obs = {
                str(img1): {'format': 'JPEG', 'frames': 1, 'width': 64, 'height': 32, 'stamp': identity(str(img1)), 'animated_png': False},
                str(img2): {'format': 'JPEG', 'frames': 1, 'width': 32, 'height': 64, 'stamp': identity(str(img2)), 'animated_png': False},
            }
            plan = kc.freeze_composition([str(img1), str(img2)], str(target), geometry_observations=geom_obs)
            plan['settings'] = self._settings()
            self.assertEqual(plan['sources'][0]['geometry']['width'], 64)
            self.assertEqual(plan['sources'][0]['geometry']['height'], 32)
            self.assertEqual(plan['sources'][1]['geometry']['width'], 32)
            self.assertEqual(plan['sources'][1]['geometry']['height'], 64)

            observed_dims = []
            real_page_plans = kc.contact_page_plans

            def capture_plans(dims, *args, **kwargs):
                observed_dims.extend(dims)
                return real_page_plans(dims, *args, **kwargs)

            with patch.object(kc, 'contact_input_geometry', side_effect=AssertionError('should reuse JPEG geometry')), \
                 patch.object(kc, 'contact_page_plans', side_effect=capture_plans):
                kc.run_composition_job(
                    plan,
                    lambda inputs, output: kc.render_contactsheet(inputs, output, plan),
                    'Contact sheet',
                    graphical=False,
                )

            self.assertEqual(observed_dims, [(64, 32), (32, 64)])
            self.assertTrue(target.exists())
            self.assertGreater(target.stat().st_size, 0)

    def test_stale_and_reordered_geometry_rejected(self):
        import copy
        import tempfile
        from pathlib import Path
        import kim_composition as kc
        from kim_process import identity

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / 'a.jpg'
            b = root / 'b.jpg'
            self._make_jpeg(a, '64x32')
            self._make_jpeg(b, '32x64')
            geom_obs = {
                str(a): {'format': 'JPEG', 'frames': 1, 'width': 64, 'height': 32, 'stamp': identity(str(a)), 'animated_png': False},
                str(b): {'format': 'JPEG', 'frames': 1, 'width': 32, 'height': 64, 'stamp': identity(str(b)), 'animated_png': False},
            }
            plan = kc.freeze_composition([str(a), str(b)], str(root / 'out.pdf'), geometry_observations=geom_obs)

            reordered = copy.deepcopy(plan)
            reordered['sources'][0]['geometry'], reordered['sources'][1]['geometry'] = (
                reordered['sources'][1]['geometry'],
                reordered['sources'][0]['geometry'],
            )
            with self.assertRaisesRegex(ValueError, 'Invalid or mismatched source geometry observation'):
                kc.verify_composition(reordered)

            stale = copy.deepcopy(plan)
            stale['sources'][0]['geometry']['identity'][2] += 1
            with self.assertRaisesRegex(ValueError, 'Invalid or mismatched source geometry observation'):
                kc.verify_composition(stale)

    def test_non_jpeg_multiframe_and_headless_fall_back_to_independent_inspection(self):
        import tempfile
        from pathlib import Path
        import kim_composition as kc
        from kim_process import identity

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = root / 'sample.jpg'
            self._make_jpeg(img, '32x32')
            stamp = identity(str(img))

            # Headless plan omits geometry.
            headless = kc.freeze_composition([str(img)], str(root / 'h.pdf'))
            self.assertNotIn('geometry', headless['sources'][0])

            # Non-JPEG and multi-frame observations are excluded.
            for bad in (
                {'format': 'PNG', 'frames': 1, 'width': 32, 'height': 32, 'stamp': stamp, 'animated_png': False},
                {'format': 'JPEG', 'frames': 2, 'width': 32, 'height': 32, 'stamp': stamp, 'animated_png': False},
                {'format': 'JPEG', 'frames': 1, 'width': 32, 'height': 32, 'stamp': stamp, 'animated_png': True},
            ):
                with self.subTest(bad=bad):
                    plan = kc.freeze_composition(
                        [str(img)],
                        str(root / 'b.pdf'),
                        geometry_observations={str(img): bad},
                    )
                    self.assertNotIn('geometry', plan['sources'][0])

    def test_normalized_copy_falls_back_to_independent_inspection(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import kim_composition as kc
        from kim_process import identity

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = root / 'sample.jpg'
            target = root / 'sheet.pdf'
            self._make_jpeg(img, '64x32')
            geom_obs = {
                str(img): {'format': 'JPEG', 'frames': 1, 'width': 64, 'height': 32, 'stamp': identity(str(img)), 'animated_png': False},
            }
            plan = kc.freeze_composition([str(img)], str(target), geometry_observations=geom_obs)
            plan['settings'] = self._settings()

            # Simulate a normalized layered document path that differs from original_snapshot(0).
            normalized = root / 'normalized.png'
            self._make_jpeg(normalized, '64x32')
            ws = root / 'ws'
            ws.mkdir(mode=0o700)
            out = ws / 'output.pdf'
            with patch.object(kc, 'contact_input_geometry', return_value=(64, 32)) as inspect_mock:
                kc.render_contactsheet([str(normalized)], out, plan)
                inspect_mock.assert_called_once_with(str(normalized))
