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

        # Contact sheet is create-only: it preserves both the symlink and its
        # referent untouched and publishes a numbered derivative instead.
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.w.observe(target), before_target)
        self.assertEqual(self.w.observe(protected), before_protected)
        self.assertEqual(self.w.observe(self.source), before_source)
        numbered = self.w.path('out/contact_1.pdf')
        self.assertTrue(numbered.is_file())
        self.assertTrue(numbered.read_bytes().startswith(b'%PDF-'))
        self.assertFalse(list(self.w.path('out').glob('.kimng-stage.*')))

    def test_failed_pdf_validation_preserves_existing_output(self):
        target = self.w.path('out/contact.pdf')
        target.write_bytes(b'existing unrelated PDF')
        before_target = self.w.observe(target)
        before_source = self.w.observe(self.source)
        self.w.approve_overwrite()
        # Fail only post-render PDF validation (+ping), not pre-render inspection (-ping).
        self.w.respond_to('identify', '+ping', {'status': 70})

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
        # Gallery and Album now dispatch to Python rather than inline Bash functions.
        self.assertNotIn('action_gallery() {', source)
        self.assertNotIn('action_album() {', source)
        self.assertNotIn('image_assets=()', source)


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


class CreationPreservationClassificationTests(unittest.TestCase):
    from pathlib import Path as _Path
    from os import environ as _environ
    FIXTURE_DIR = _Path(_environ.get(
        'KIMNG_CAMERA_FIXTURE_DIR',
        str(_Path(__file__).resolve().parent / 'fixtures' / 'camera'),
    ))

    def _make_jpeg(self, path):
        import subprocess
        subprocess.run(['magick', '-size', '32x32', 'xc:#4477aa', str(path)], check=True, timeout=5)

    def _make_psd(self, path):
        path.write_bytes(
            b'8BPS\x00\x01' + b'\x00' * 6 + b'\x00\x03'
            + (16).to_bytes(4, 'big') + (16).to_bytes(4, 'big')
            + b'\x00\x08\x00\x03'
        )

    def test_preservation_digest_rejects_all_tampering_vectors(self):
        import copy
        import tempfile
        import kim_composition as kc
        import kim_source_advisories as ksa

        with tempfile.TemporaryDirectory() as tmp:
            root = self._Path(tmp)
            psd = root / 'layered.psd'
            self._make_psd(psd)
            recs = ksa.source_advisories([str(psd)])
            plan = kc.freeze_composition(
                [str(psd)],
                str(root / 'out.pdf'),
                advisories=ksa.advisory_warnings_by_source(recs),
            )
            self.assertIn('preservation_digest', plan)
            self.assertEqual(plan['sources'][0]['preservation_class'], 'Partial')
            kc.verify_composition(plan)

            scenarios = {
                'clear_warnings_and_set_Ready': lambda e: e.update(warnings=[], preservation_class='Ready'),
                'remove_both_fields': lambda e: (e.pop('warnings', None), e.pop('preservation_class', None)),
                'substitute_warnings_keep_Partial': lambda e: e.update(
                    warnings=['Substituted warning'], preservation_class='Partial'
                ),
            }
            for label, mutate in scenarios.items():
                with self.subTest(scenario=label):
                    tampered = copy.deepcopy(plan)
                    mutate(tampered['sources'][0])
                    with self.assertRaisesRegex(ValueError, 'preservation'):
                        kc.verify_composition(tampered)

            # Recomputed digest with inconsistent class vs warnings still rejected.
            inconsistent = copy.deepcopy(plan)
            inconsistent['sources'][0]['preservation_class'] = 'Ready'
            inconsistent['preservation_digest'] = kc._composition_preservation_digest(inconsistent)
            with self.assertRaisesRegex(ValueError, 'disagrees with disclosures'):
                kc.verify_composition(inconsistent)

    def test_fixture_classifications_and_cache_pruning(self):
        import tempfile
        import kim_composition as kc
        import kim_psd_source as kps
        import kim_source_advisories as ksa

        with tempfile.TemporaryDirectory() as tmp:
            root = self._Path(tmp)
            ordinary = root / 'ordinary.jpg'
            psd = root / 'layered.psd'
            self._make_jpeg(ordinary)
            self._make_psd(psd)

            cache = {}
            self.assertEqual(ksa.source_advisories([str(ordinary)], cache), [])
            self.assertEqual(len(cache), 1)

            psd_recs = ksa.source_advisories([str(psd)], cache)
            self.assertEqual(len(psd_recs), 1)
            self.assertEqual(psd_recs[0]['warning'], kps.WARNING)
            # Deselected ordinary.jpg must be pruned so cache never grows unbounded.
            self.assertEqual(len(cache), 1)

            samsung = self.FIXTURE_DIR / '20250712_162247.jpg'
            if samsung.exists():
                self.assertEqual(ksa.source_advisories([str(samsung)]), [])

            pixel_mp = self.FIXTURE_DIR / 'PXL_20260610_161536620.MP.jpg'
            pixel_hdr = self.FIXTURE_DIR / 'PXL_20261005_182513168.jpg'
            if pixel_mp.exists() and pixel_hdr.exists():
                recs = ksa.source_advisories([str(pixel_mp), str(pixel_hdr)])
                self.assertEqual(len(recs), 2)
                self.assertIn('HDR gain map', recs[0]['warning'])
                self.assertIn('Motion Photo video', recs[0]['warning'])
                self.assertIn('C2PA Content Credentials', recs[0]['warning'])
                self.assertIn('HDR gain map', recs[1]['warning'])
                self.assertIn('C2PA Content Credentials', recs[1]['warning'])

                plan = kc.freeze_composition(
                    [str(ordinary), str(pixel_mp)],
                    str(root / 'mixed.pdf'),
                    advisories=ksa.advisory_warnings_by_source(recs),
                )
                self.assertNotIn('preservation_class', plan['sources'][0])
                self.assertEqual(plan['sources'][1]['preservation_class'], 'Partial')
                kc.verify_composition(plan)

            for name in (
                'dji_mimo_20261128_181748_0002_1796751674310_photo.jpg',
                'GP010524_ALTA2723822737925409960.JPG',
            ):
                p = self.FIXTURE_DIR / name
                if p.exists():
                    # Inspected cleanly without exceptions.
                    self.assertIsInstance(ksa.source_advisories([str(p)]), list)

    def test_oversized_jpeg_discloses_inspection_limit_instead_of_ready(self):
        import os
        import stat
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch
        import kim_source_advisories as ksa

        with tempfile.TemporaryDirectory() as tmp:
            big = self._Path(tmp) / 'huge.jpg'
            big.write_bytes(b'\xff\xd8\xff\xd9')
            real_fstat = os.fstat

            def fake_fstat(fd):
                st = real_fstat(fd)
                if stat.S_ISREG(st.st_mode):
                    return SimpleNamespace(st_mode=st.st_mode, st_size=129 * 1024 * 1024)
                return st

            with patch.object(os, 'fstat', side_effect=fake_fstat):
                warning = ksa._jpeg_auxiliary_warning(str(big))
            self.assertIsNotNone(warning)
            self.assertIn('128 MiB', warning)
            self.assertIn('could not be checked', warning)

    def test_ordered_images_ui_displays_ready_partial_blocked_and_counts(self):
        import tempfile
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        import kim_create_dialog as kcd

        QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = self._Path(tmp)
            ready = str(root / 'ready.jpg')
            partial = str(root / 'partial.jpg')
            blocked = str(root / 'blocked.jpg')
            for p in (ready, partial, blocked):
                self._make_jpeg(p)

            ordered = kcd.OrderedImages(None, mode='contactsheet')
            try:
                ordered.advisories = {
                    partial: {
                        'source': partial,
                        'identity': [0, 0, 0, 0, 0],
                        'warning': 'Auxiliary JPEG content not retained: HDR gain map.',
                    }
                }
                ordered.states[ready] = ('Ready', 'OK', {'frames': 1})
                ordered.states[partial] = ('Ready', 'OK', {'frames': 1})
                ordered.states[blocked] = ('Blocked', 'Unsupported', {'frames': 1})
                ordered._effective_states = {ready: 'Ready', partial: 'Ready', blocked: 'Blocked'}
                ordered._status_counts = {'Ready': 2, 'Blocked': 1, 'Inspecting': 0}
                ordered._eligible_paths = (ready, partial)
                ordered.images.inventory_model.append([ready, partial, blocked])
                ordered.images.sync_counts()

                # Actionable eligibility still includes Partial.
                self.assertEqual(ordered.eligible_paths(), (ready, partial))

                # Visible status column shows Ready, Partial, Blocked independently.
                model = ordered.images.inventory_model
                statuses = [model.data(model.index(r, 1), Qt.DisplayRole) for r in range(3)]
                self.assertEqual(statuses, ['Ready', 'Partial', 'Blocked'])
                filter_roles = [model.data(model.index(r, 1), Qt.UserRole) for r in range(3)]
                self.assertEqual(filter_roles, ['Ready', 'Partial', 'Blocked'])
                partial_tip = model.data(model.index(1, 1), Qt.ToolTipRole)
                self.assertIn('HDR gain map', partial_tip)

                # Filter dropdown displays independent counts.
                labels = [
                    ordered.images.status_filter.itemText(i)
                    for i in range(ordered.images.status_filter.count())
                ]
                self.assertEqual(
                    labels,
                    ['All images (3)', 'Ready (1)', 'Partial (1)', 'Blocked (1)', 'Inspecting (0)'],
                )
            finally:
                ordered.deleteLater()


class CompositionSafetyRegressionTests(unittest.TestCase):
    def test_render_annotation_preserves_literal_caption_without_mutating_platform_env(self):
        import os
        import subprocess
        import sys
        import tempfile
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'label.png'
            env = dict(os.environ, PYTHONPATH=str(root / 'src/bin'), DISPLAY=':0')
            env.pop('QT_QPA_PLATFORM', None)
            subprocess.run(
                [sys.executable, '-c', f"""
import os
import kim_composition as kc
from pathlib import Path

kc.render_annotation(
    Path({str(output)!r}), Path({str(output)!r}),
    320, 48, 12, 'white', 'custom', custom='Literal $(echo unsafe) %m'
)
assert 'QT_QPA_PLATFORM' not in os.environ, os.environ.get('QT_QPA_PLATFORM')
data = Path({str(output)!r}).read_bytes()
assert data.startswith(b'\\x89PNG\\r\\n\\x1a\\n'), len(data)
"""],
                env=env, check=True, capture_output=True, text=True, timeout=20,
            )

    def test_render_annotations_batches_multiple_labels_without_mutating_platform_env(self):
        import os
        import subprocess
        import sys
        import tempfile
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, PYTHONPATH=str(root / 'src/bin'), DISPLAY=':0')
            env.pop('QT_QPA_PLATFORM', None)
            subprocess.run(
                [sys.executable, '-c', f"""
import os
from pathlib import Path
import kim_composition as kc

work = Path({directory!r})
launches = []
orig_checked = kc.checked_tool

def spy_checked(args, **kwargs):
    launches.append(list(args))
    return orig_checked(args, **kwargs)

kc.checked_tool = spy_checked
jobs = [
    {{
        'source': str(work / f'src-{{i}}.jpg'),
        'output': str(work / f'label-{{i}}.png'),
        'width': 320, 'height': 48, 'pixels': 12,
        'background': 'white', 'mode': 'custom',
        'index': i + 1, 'date': False, 'camera': False,
        'custom': f'Item {{i}} $(echo unsafe) %m',
    }}
    for i in range(4)
]
kc.render_annotations(jobs, workspace=work)
assert len(launches) == 1, launches
assert '--batch' in launches[0], launches[0]
assert 'QT_QPA_PLATFORM' not in os.environ, os.environ.get('QT_QPA_PLATFORM')
assert not list(work.glob('.annotations-*.json'))
for i in range(4):
    data = (work / f'label-{{i}}.png').read_bytes()
    assert data.startswith(b'\\x89PNG\\r\\n\\x1a\\n'), (i, len(data))
"""],
                env=env, check=True, capture_output=True, text=True, timeout=30,
            )

    def test_metadata_batch_matches_single_file_reader_and_handles_missing(self):
        import shutil
        import subprocess
        import sys
        import tempfile
        from pathlib import Path

        if not shutil.which('magick') or not shutil.which('exiftool'):
            self.skipTest('magick and exiftool required')
        root = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(root / 'src/bin'))
        import kim_annotations as ka

        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            base = work / 'a.jpg'
            subprocess.run(['magick', '-size', '64x48', 'xc:#224466', str(base)], check=True)
            subprocess.run([
                'exiftool', '-overwrite_original', '-q',
                '-DateTimeOriginal=2025:05:01 10:20:30',
                '-Model=CamA',
                '-LensModel=Lens35',
                '-ImageDescription=Caption Alpha',
                str(base),
            ], check=True)
            second = work / 'b.jpg'
            second.write_bytes(base.read_bytes())
            subprocess.run([
                'exiftool', '-overwrite_original', '-q',
                '-DateTimeOriginal=2024:11:12 08:09:10',
                '-Model=CamB',
                '-ImageDescription=Caption Beta',
                str(second),
            ], check=True)
            missing = work / 'missing.jpg'

            batched = ka.metadata_batch([str(base), str(second), str(base), str(missing)])
            self.assertEqual(batched[str(base.resolve())], ka.metadata(str(base)))
            self.assertEqual(batched[str(second.resolve())], ka.metadata(str(second)))
            self.assertEqual(batched[str(missing.resolve())], dict(capture='', camera='', caption=''))

    def test_render_annotations_cancellation_cleans_manifest(self):
        import sys
        import tempfile
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(root / 'src/bin'))
        import kim_composition as kc
        from kim_process import ProcessCancelled, inspection_context

        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            jobs = [
                {
                    'source': str(work / f'src-{i}.jpg'),
                    'output': str(work / f'label-{i}.png'),
                    'width': 320, 'height': 48, 'pixels': 12,
                    'background': 'white', 'mode': 'custom',
                    'index': i + 1, 'date': False, 'camera': False,
                    'custom': f'Cancel test {i}',
                }
                for i in range(5)
            ]
            with inspection_context(cancelled=lambda: True):
                with self.assertRaises(ProcessCancelled):
                    kc.render_annotations(jobs, workspace=work)
            self.assertEqual(list(work.glob('.annotations-*.json')), [])
            self.assertEqual(list(work.glob('label-*.png')), [])
