"""Step 2 work counts and safety decisions, using disposable generated images.

Run only this module: python3 -B tests/run.py --pattern test_processing_reuse.py
Counts describe tool requests / presentation work, not elapsed-time speedups.
"""
import collections
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_recipes as base
import kim_recipe_core as core
import kim_recipe_image as image
import kim_image_ops as ops
import kim_location as location
import kim_preview as approval
from kim_psd_source import srgb, PSDError
from kim_process import inspection_context


class GeneratedImages(unittest.TestCase):
    def setUp(self):
        if not shutil.which('magick') or not shutil.which('exiftool'):
            self.skipTest('Real image tools required')
        self.tmp = tempfile.TemporaryDirectory(prefix='kimng-step2-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root/'source.jpg'
        self.command('magick', '-size', '40x30', 'xc:red', '-profile', srgb(), self.source)

    def command(self, *args):
        return subprocess.run(list(map(str, args)), check=True, capture_output=True, timeout=30).stdout

    def location_plan(self, policy='create'):
        target = self.source if policy == 'overwrite' else self.root/'exact name.jpg'
        plan = location.build_plan('apply', policy, [str(self.source)],
                                   {'latitude': '40', 'longitude': '-70'}, seeds=[str(target)])
        self.assertEqual(plan['entries'][0]['status'], 'change')
        path = self.root/'approved.json'
        path.write_text(json.dumps(plan))
        return plan, path, target

    def invoke(self, module, command, path, *args):
        with patch.object(sys, 'argv', ['helper', command, str(path), *map(str, args)]), \
                contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO())):
            return module.main()

    def test_recipe_cold_tool_counts_and_distinct_metadata(self):
        self.command('exiftool', '-overwrite_original', '-EXIF:Artist=EXIF artist',
                     '-XMP-dc:Creator=XMP creator', '-IPTC:By-line=IPTC author',
                     '-EXIF:DateTimeOriginal=2020:01:02 03:04:05', '-SubSecTimeOriginal=00123',
                     '-OffsetTimeOriginal=+05:30', '-XMP-exif:DateTimeOriginal=2021:02:03 04:05:06.123-02:00',
                     '-XMP-iptcExt:AISystemUsed=Test system', '-GPSLatitude=40', '-GPSLongitude=-70', self.source)
        counts = collections.Counter()
        run = image.run
        def counted(args, *a, **kw):
            counts[args[0]] += 1
            return run(args, *a, **kw)
        with patch.object(image, 'run', counted):
            row = core.preview(base.recipe(), [self.source])[0]
        self.assertFalse(row.problems, row.problems)
        self.assertEqual(counts, {'exiftool': 2})
        details = '\n'.join(row.metadata)
        for expected in ('EXIF artist', 'XMP creator', 'IPTC author', 'Test system',
                         'GPS: present', 'ICC: preserved sRGB', '2020-01-02 03:04:05.00123 +0530'):
            self.assertIn(expected, details)
        info = image.inspect(self.source)[0]
        self.assertEqual(info['SubSecTimeOriginal'], '00123')
        self.assertEqual(info['OffsetTimeOriginal'], '+05:30')
        self.assertEqual(info['_date_fields']['EXIF:DateTimeOriginal'], '2020:01:02 03:04:05')
        self.assertEqual(info['_date_fields']['XMP-exif:DateTimeOriginal'], '2021:02:03 04:05:06.123-02:00')

    def test_shared_logo_counts_replacement_generation_and_private_snapshot(self):
        logo = self.root/'logo.png'
        self.command('magick', '-size', '8x6', 'xc:blue', '-profile', srgb(), logo)
        step = dict(op='image.overlay', **ops.OVERLAY_DEFAULTS)
        step.update(kind='image', logo=str(logo), size=20)
        calls = collections.Counter(); run = image.run
        def counted(args, *a, **kw):
            calls[args[0]] += 1
            return run(args, *a, **kw)
        with patch.object(image, 'run', counted), ops.logo_inspections():
            records = [ops.overlay_plan(self.source, 40+i, 30+i, step) for i in range(10)]
            self.assertEqual(calls, {'exiftool': 2, 'magick': 1})
            self.assertEqual(records[-1]['width'], 49)
            self.assertTrue(records[0]['warnings'])  # Opaque logo notice retained.
            old = records[0]
            self.command('magick', '-size', '10x5', 'xc:green', logo)
            fresh = ops.overlay_plan(self.source, 40, 30, step)
            self.assertNotEqual(old['identity'], fresh['identity'])
            with self.assertRaisesRegex(core.RecipeError, 'changed since planning'):
                ops.overlay_arguments(self.source, {'overlays': [old], 'profile_srgb': True}, self.root)
        with patch.object(image, 'run', counted), ops.logo_inspections():
            ops.overlay_plan(self.source, 40, 30, step)
        self.assertEqual(calls, {'exiftool': 6, 'magick': 3})
        logo.unlink(); logo.symlink_to(self.source)
        with self.assertRaisesRegex(core.RecipeError, 'symlink'):
            ops.inspect_logo(logo)

    def test_logo_policy_and_cancellation_invalidate_reuse(self):
        logo = self.root/'logo.png'; policy = self.root/'policy.icc'
        self.command('magick', '-size', '8x6', 'xc:blue', logo)
        shutil.copyfile(srgb(), policy)
        with patch.object(image, 'srgb_profile', return_value=str(policy)), ops.logo_inspections(), patch.object(image, 'run', wraps=image.run) as run:
            ops.inspect_logo(logo)
            initial = run.call_count
            with inspection_context(cancelled=lambda: True), self.assertRaises(PSDError):
                ops.inspect_logo(logo)
            policy.write_bytes(policy.read_bytes())
            ops.inspect_logo(logo)
            self.assertEqual(run.call_count, initial * 2)

    def execute_gps(self, plan, *, authorize_original=False):
        return location.execute_location(
            plan,
            cancelled=lambda: False,
            progress=lambda *_: None,
            finished=lambda *_: None,
            original_update_authorized=authorize_original,
        )

    def test_gps_reviewed_execution_and_exact_destination(self):
        plan, path, target = self.location_plan()
        original = self.source.read_bytes()

        self.assertFalse(target.exists())
        self.assertEqual(plan['entries'][0]['target'], str(target))

        results = self.execute_gps(plan)

        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]['ok'], results)
        self.assertEqual(results[0]['output'], str(target))
        self.assertTrue(target.is_file())
        self.assertEqual(self.source.read_bytes(), original)

        # Publication changes the approved destination snapshot.
        # Inspect the resulting metadata without reusing the
        # pre-publication destination validator.
        entry = plan['entries'][0]
        wrong = self.root/'wrong.jpg'
        shutil.copyfile(self.source, wrong)

        records = location.read_many([str(target), str(wrong)])

        for output, expected in ((target, True), (wrong, False)):
            record = records[str(output)]
            self.assertFalse(record.get('error'), record)
            raw = record['raw']
            self.assertEqual(
                location.matches_approved(
                    location.summarize(raw),
                    raw,
                    entry['approved_location'],
                    allow_dji_xmp=bool(entry.get('dji_mpf_apply')),
                ),
                expected,
            )

        self.assertFalse(list(self.root.rglob('.kimng-stage.*')))

    def test_gps_rejects_changed_plan_source_dependency_and_destination(self):
        for change in (
            'plan', 'source', 'dependency',
            'destination', 'hardlink', 'symlink',
        ):
            with self.subTest(change=change):
                plan, path, target = self.location_plan()
                dep = self.root/'track.gpx'
                dep.write_text('track before')

                try:
                    if change == 'dependency':
                        plan['dependencies'] = [{
                            'path': str(dep),
                            'identity': approval.identity(dep),
                        }]
                        plan['approval_digest'] = location.approval_digest(plan)
                        dep.write_text('track after')

                    elif change == 'plan':
                        plan['entries'][0]['args'][-1] = '-GPSLongitude=1'

                    elif change == 'source':
                        stamp = self.source.stat().st_mtime_ns
                        self.command(
                            'exiftool', '-overwrite_original',
                            '-Artist=changed', self.source,
                        )
                        os.utime(self.source, ns=(stamp, stamp))

                    elif change == 'destination':
                        target.write_text('occupied')

                    elif change == 'hardlink':
                        os.link(self.source, target)

                    elif change == 'symlink':
                        target.symlink_to(self.source)

                    before = self.source.read_bytes()
                    target_before = (
                        target.lstat() if target.exists()
                        or target.is_symlink() else None
                    )

                    expected_errors = {
                        'source': 'Source changed after preview',
                        'destination': 'Destination changed after preview',
                        'hardlink': 'has 2 hard links',
                        'symlink': 'is a symbolic link',
                    }

                    if change in expected_errors:
                        with self.assertRaisesRegex(
                            ValueError, expected_errors[change]
                        ):
                            self.execute_gps(plan)
                    else:
                        with self.assertRaises(ValueError):
                            self.execute_gps(plan)

                    self.assertEqual(self.source.read_bytes(), before)

                    if target_before is None:
                        self.assertFalse(target.exists())
                        self.assertFalse(target.is_symlink())
                    else:
                        after = target.lstat()
                        self.assertEqual(
                            (after.st_dev, after.st_ino, after.st_size,
                             after.st_mtime_ns, after.st_ctime_ns),
                            (target_before.st_dev, target_before.st_ino,
                             target_before.st_size, target_before.st_mtime_ns,
                             target_before.st_ctime_ns),
                        )

                    if change == 'destination':
                        self.assertEqual(target.read_text(), 'occupied')
                    elif change == 'hardlink':
                        self.assertTrue(os.path.samefile(self.source, target))
                    elif change == 'symlink':
                        self.assertTrue(target.is_symlink())
                        self.assertEqual(target.readlink(), self.source)

                    self.assertFalse(
                        list(self.root.rglob('.kimng-stage.*'))
                    )
                finally:
                    if target.is_symlink() or target.exists():
                        target.unlink()

        plan, path, target = self.location_plan('overwrite')
        before = self.source.read_bytes()

        with self.assertRaisesRegex(ValueError, 'explicit authorization'):
            self.execute_gps(plan)

        self.assertEqual(self.source.read_bytes(), before)

        results = self.execute_gps(plan, authorize_original=True)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]['ok'], results)
        self.assertEqual(results[0]['output'], str(self.source))

    def test_missing_gps_plan_cannot_authorize_execution(self):
        original = self.source.read_bytes()

        with self.assertRaisesRegex(ValueError, 'approved GPS plan'):
            self.execute_gps({})

        self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse(list(self.root.rglob('.kimng-stage.*')))

    def test_gps_live_checks_run_again_during_combined_stage(self):
        plan, path, target = self.location_plan()
        original = self.source.read_bytes()
        process = location.location_process
        injected = []

        def replace_destination(args, *a, **kw):
            result = process(args, *a, **kw)

            if '-overwrite_original' in args and not injected:
                target.write_text('occupied during staging')
                injected.append(True)

            return result

        with patch.object(
            location, 'location_process', replace_destination
        ):
            results = self.execute_gps(plan)

        self.assertEqual(injected, [True])
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]['ok'], results)
        self.assertEqual(target.read_text(), 'occupied during staging')
        self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse(list(self.root.rglob('.kimng-stage.*')))

    def test_batched_metadata_publication_preserves_source_pixels_profile_and_collision(self):
        import kim_metadata_workflow as workflow
        from support import Workspace
        with contextlib.closing(Workspace()) as workspace:
            source = workspace.jpeg('input/photo.jpg')
            self.command('exiftool', '-overwrite_original', '-GPSLatitude=40', '-GPSLongitude=-70',
                         '-Artist=Preserved author', '-ICC_Profile<='+srgb(), source)
            occupied = source.with_name('photo_gps.jpg'); occupied.write_bytes(b'occupied')
            before = workspace.observe(source)
            plan = approval.build_plan(
                'strip', 'create', [str(source)], {'mode': 'gps'},
                [str(source.with_name('photo_gps.jpg'))],
            )
            with patch.dict(os.environ, {'KIM_JPEG_WEBP_ENGINE': 'native'}):
                results = workflow.execute_metadata(
                    plan,
                    cancelled=lambda: False,
                    progress=lambda *_: None,
                    finished=lambda *_: None,
                )
            self.assertTrue(results[0]['ok'], results)
            self.assertEqual(workspace.observe(source), before)
            self.assertEqual(occupied.read_bytes(), b'occupied')
            output = Path(results[0]['output'])
            self.assertTrue(output.is_file())
            self.assertNotEqual(output, occupied)
            self.assertEqual(self.command('exiftool', '-s3', '-GPS:all', output), b'')
            self.assertEqual(self.command('exiftool', '-s3', '-Artist', output).strip(), b'Preserved author')
            self.assertEqual(self.command('exiftool', '-b', '-ICC_Profile', output),
                             self.command('exiftool', '-b', '-ICC_Profile', source))
            self.assertEqual(self.command('magick', source, '-format', '%#', 'info:'),
                             self.command('magick', output, '-format', '%#', 'info:'))
            self.assertFalse(list(workspace.root.rglob('.kimng-stage.*')))

    def test_removal_union_equivalence_and_actual_exiftool_counts(self):
        import kim_metadata_reader as reader
        from kim_metadata_workflow import _assert_removed

        tags = ['-' + tag for tag in image.GPS_TAGS]

        def check(expected_removed):
            before = self.source.stat()

            with patch.object(
                reader, 'run_process', wraps=reader.run_process
            ) as run:
                if expected_removed:
                    _assert_removed(self.source, tags)
                else:
                    with self.assertRaisesRegex(
                        ValueError, 'reviewed metadata removal'
                    ):
                        _assert_removed(self.source, tags)

                self.assertEqual(run.call_count, 1)
                args = run.call_args.args[0]
                self.assertEqual(args[0], 'exiftool')
                self.assertIn('--struct', args)
                self.assertNotIn('-struct', args)
                for tag in tags:
                    self.assertIn(tag, args)
                self.assertEqual(args[-2:], ['--', '-'])
                self.assertIsNotNone(run.call_args.kwargs['stdin'])

            after = self.source.stat()
            for field in (
                'st_dev', 'st_ino', 'st_size',
                'st_atime_ns', 'st_mtime_ns', 'st_ctime_ns',
            ):
                self.assertEqual(
                    getattr(before, field), getattr(after, field), field
                )

        check(True)

        self.command(
            'exiftool', '-overwrite_original',
            '-XMP-iptcExt:LocationShownCity=Retained city',
            self.source,
        )
        check(True)

        for tag in (
            '-GPSLatitude=40',
            '-XMP-exif:GPSLatitude=41',
            '-XMP-iptcExt:LocationShownGPSLatitude=42',
        ):
            with self.subTest(tag=tag):
                self.command(
                    'exiftool', '-overwrite_original',
                    *[query + '=' for query in tags],
                    self.source,
                )
                check(True)

                self.command(
                    'exiftool', '-overwrite_original',
                    tag, self.source,
                )

                # Establish that the backend actually wrote the
                # requested coordinate before testing its rejection.
                query = tag.split('=', 1)[0]
                observed = reader.embedded_fields(
                    self.source, [query], structured=False
                )
                self.assertTrue(observed, query)
                check(False)

        # Preserve scalar/list distinctions and absent values.
        self.command(
            'exiftool', '-overwrite_original',
            '-XMP-dc:Creator=One', '-SubSecTimeOriginal=',
            self.source,
        )
        with patch.object(
            reader, 'run_process', wraps=reader.run_process
        ) as run:
            fields = reader.embedded_fields(
                self.source,
                ['-XMP-dc:Creator', '-SubSecTimeOriginal'],
            )
            self.assertEqual(run.call_count, 1)
            self.assertIn('-struct', run.call_args.args[0])
            self.assertNotIn('--struct', run.call_args.args[0])

        creators = [
            value for key, value in fields
            if key.split(':')[-1] == 'Creator'
        ]
        self.assertEqual(creators, [['One']])
        self.assertFalse(any(
            key.split(':')[-1] == 'SubSecTimeOriginal'
            for key, value in fields
        ))

    def test_removal_rejects_malformed_duplicate_and_structured_responses(self):
        import kim_metadata_reader as reader
        from kim_metadata_workflow import _assert_removed

        responses = [
            ('[]', False),
            ('{}', False),
            ('not JSON', False),
            ('[{"SourceFile":"-","GPS:Latitude":0}]', False),
            ('[{"SourceFile":"-","XMP:Location":{"GPSLatitude":40}}]', False),
            ('[{"SourceFile":"-","GPS:Latitude":[]}]', False),
            ('[{"SourceFile":"-","GPS:Latitude":"","GPS:Latitude":""}]', False),
            ('[{"SourceFile":"-","Error":"inspection failed"}]', False),
            ('[{"SourceFile":"-","Warning":"inspection warning"}]', False),
            ('[{"SourceFile":"wrong source"}]', False),
            ('[{"SourceFile":"-","SourceFile":"-"}]', False),
            ('[{"SourceFile":"-","GPS:Latitude":""}]', False),
            ('[{"SourceFile":"-"}]', True),
        ]

        for response, expected_removed in responses:
            with self.subTest(response=response):
                result = subprocess.CompletedProcess(
                    args=['exiftool'],
                    returncode=0,
                    stdout=response.encode(),
                    stderr=b'',
                )

                with patch.object(
                    reader, 'run_process', return_value=result
                ) as run:
                    if expected_removed:
                        _assert_removed(self.source, ['-GPS:all'])
                    else:
                        with self.assertRaises(ValueError):
                            _assert_removed(
                                self.source, ['-GPS:all']
                            )

                    self.assertEqual(run.call_count, 1)


class PresentationReuse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_controlled_batches_counts_gating_stale_results_and_selected_properties(self):
        import kim_recipe_run as gui
        class Rows(dict):
            visits = 0
            def values(self):
                for row in super().values(): self.visits += 1; yield row
            def items(self):
                for row in super().items(): self.visits += 1; yield row
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp}):
            for n in (10, 100, 500):
                with self.subTest(rows=n), patch.object(gui.RunRecipeDialog, 'start_preflight'):
                    w = gui.RunRecipeDialog(base.recipe(), ['/synthetic/source.jpg']*n)
                    w.invalidate_preflight(); w.rows = Rows()
                    sender = SimpleNamespace(generation=w.generation)
                    with patch.object(gui.RunRecipeDialog, 'sender', return_value=sender), \
                            patch.object(gui, 'property_fields', wraps=gui.property_fields) as fields:
                        for i in range(n):
                            row = core.PreviewRow('/synthetic/source.jpg', identity=(1, 1), warnings=['Unprofiled RGB/grayscale synthetic'])
                            w.inspected(row, i)
                            self.assertFalse(w.run_button.isEnabled())
                        self.assertEqual(w.rows.visits, 0)
                        self.assertEqual(fields.call_count, 1)
                        # A matching generation alone must not authorize execution.
                        w.reviewed_generation = w.generation
                        w.update_summary()
                        self.assertIsNone(w.approved_plan)
                        self.assertFalse(w.run_button.isEnabled())
                        self.assertEqual(w.summary.text(), f'0 Full; {n} Partial; 0 Blocked.')
                        source_path = '/synthetic/source.jpg'

                        # A current-generation result for the wrong source
                        # must not replace the existing inventory row.
                        previous = w.rows[1]
                        w.inspected(
                            core.PreviewRow('bad', problems=['wrong source']),
                            1,
                        )
                        self.assertIs(w.rows[1], previous)
                        self.assertNotIn(
                            'wrong source', w.diagnostics.toPlainText()
                        )

                        # A matching source and generation may update
                        # the row and its diagnostics.
                        w.inspected(
                            core.PreviewRow(
                                source_path, problems=['first issue']
                            ),
                            1,
                        )
                        self.assertFalse(w.run_button.isEnabled())
                        self.assertIn(
                            'first issue', w.diagnostics.toPlainText()
                        )
                        self.assertEqual(w.problem_count, 1)

                        w.inspected(
                            core.PreviewRow(
                                source_path,
                                properties={'_cancelled': True},
                            ),
                            1,
                        )
                        self.assertFalse(w.run_button.isEnabled())
                        self.assertNotIn(
                            'first issue', w.diagnostics.toPlainText()
                        )
                        self.assertTrue(
                            w.rows[1].properties.get('_cancelled')
                        )

                        # Isolate generation rejection: the source matches,
                        # but the result belongs to an obsolete generation.
                        previous = w.rows[0]
                        sender.generation -= 1
                        w.inspected(
                            core.PreviewRow(
                                source_path, problems=['stale issue']
                            ),
                            0,
                        )
                        self.assertIs(w.rows[0], previous)
                        self.assertNotIn(
                            'stale issue', w.diagnostics.toPlainText()
                        )
                    w.invalidate_preflight()
                    self.assertEqual(w.ready_count, 0); self.assertFalse(w.run_button.isEnabled())
                    w.deleteLater(); self.app.processEvents()


if __name__ == '__main__': unittest.main()
