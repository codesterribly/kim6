"""Real GPS source access on fresh ext4 fixtures, without timestamp restoration."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import time
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src/bin'))
from kim_location import read_many, summarize, build_plan
from kim_preview import identity, save_plan
from metadata_integrity import sha256_noatime


def signature(path):
    info = path.stat()
    return sha256_noatime(path), info.st_size, info.st_atime_ns, info.st_mtime_ns, info.st_ctime_ns


def protected_copy(source, target):
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOATIME | os.O_NOFOLLOW), 'rb') as stream:
        with target.open('xb') as output:
            shutil.copyfileobj(stream, output)


class GPSSourceIOTests(unittest.TestCase):
    def setUp(self):
        if not all(shutil.which(tool) for tool in ('exiftool', 'magick', 'identify')):
            self.skipTest('ExifTool and ImageMagick required')
        self.temp = tempfile.TemporaryDirectory(
            prefix='.kimng-gps-test-',
            dir=ROOT.parent,
        )
        self.assertEqual(
            ROOT.stat().st_dev,
            Path(self.temp.name).stat().st_dev,
            'GPS integrity fixtures must use the repository filesystem',
        )
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.control = self.folder / 'control'
        self.control.mkdir()

    def fixture(self, name='雪 photo.jpg', *, gps=True):
        prepared = self.control / ('prepared' + Path(name).suffix)
        subprocess.run(['magick', '-size', '40x20', 'gradient:red-blue',
                        '-profile', '/usr/share/color/icc/colord/AdobeRGB1998.icc', str(prepared)],
                       check=True, capture_output=True)
        args = ['exiftool', '-overwrite_original', '-Artist=GPS test',
                '-XMP-dc:Description=Caption retained', '-XMP-dc:Title-fr=Titre',
                '-DateTimeOriginal=2026:11:15 12:00:00']
        if gps:
            args += ['-GPSLatitude=48.5', '-GPSLongitude=2.25', '-GPSLatitudeRef=N',
                     '-GPSLongitudeRef=E', '-GPSAltitude=100', '-GPSAltitudeRef=0']
        subprocess.run([*args, str(prepared)], check=True, capture_output=True)
        # Preload an exact byte-copy's metadata so a prior ordinary read cannot
        # mask the independently tested stage or publisher's first source read.
        data = read_many([str(prepared)])[str(prepared)]
        self.assertNotIn('error', data, data)
        source = self.folder / name
        source.parent.mkdir(parents=True, exist_ok=True)
        protected_copy(prepared, source)
        self.assertLess(source.stat().st_atime_ns, source.stat().st_mtime_ns)
        return source, {'raw': data['raw'], 'identity': identity(source), 'complete': True}

    def plan(self, source, data, kind='apply', **config):
        config = config or dict(method='manual', latitude='40.25', longitude='-71.5', altitude='50')
        target = self.folder / ('approved-result' + source.suffix)
        plan = build_plan(kind, 'create', [str(source)], config, [str(target)], cache={str(source): data})
        self.assertEqual('change', plan['entries'][0]['status'], plan['entries'][0])
        path = self.control / 'preview.approved'
        save_plan(path, plan)
        return path, target, plan



    def publish(self, source, output, *, mode='create', cancel=False):
        from kim_location import execute_location

        plan = json.loads(
            (self.control / 'preview.approved').read_text()
        )

        self.assertEqual(mode, plan['policy'])
        self.assertEqual(1, len(plan['entries']))
        self.assertEqual(str(source), plan['entries'][0]['source'])
        self.assertEqual(str(output), plan['entries'][0]['target'])

        try:
            results = execute_location(
                plan,
                cancelled=lambda: cancel,
                progress=lambda *_: None,
                finished=lambda *_: None,
                original_update_authorized=mode == 'overwrite',
            )
        except Exception as exc:
            return subprocess.CompletedProcess(
                [], 1, '', str(exc)
            )

        success = bool(results) and all(
            row.get('ok') or row.get('skipped')
            for row in results
        )
        errors = '\n'.join(
            row.get('error', '') for row in results
        )

        return subprocess.CompletedProcess(
            [], 0 if success else 1, '', errors,
        )

    def test_independent_map_drafts_preserve_untouched_images(self):
        fixtures = [
            self.fixture('first.jpg'),
            self.fixture('second.jpg'),
            self.fixture('third.jpg', gps=False),
            self.fixture('fourth.jpg'),
        ]

        files = [str(path) for path, _ in fixtures]
        cache = {
            str(path): data for path, data in fixtures
        }

        before = {
            path: signature(Path(path)) for path in files
        }

        targets = [
            str(self.folder / f'result-{index}.jpg')
            for index in range(len(files))
        ]

        config = dict(method='map', image_drafts={})

        empty = build_plan(
            'apply', 'create', files, config,
            targets, cache=cache,
        )

        self.assertTrue(empty['pending_input'])
        self.assertTrue(all(
            entry['status'] != 'change'
            for entry in empty['entries']
        ))

        config['image_drafts'] = {
            files[1]: dict(
                latitude='41.8973676',
                longitude='12.5084420',
                altitude='30.48',
                direction='178.5',
                direction_ref='M',
            ),
            files[2]: dict(
                latitude='42.2720472',
                longitude='18.8468667',
                altitude='',
                direction='',
            ),
        }

        plan = build_plan(
            'apply', 'create', files, config,
            targets, cache=cache,
        )

        self.assertEqual(
            ['skip', 'change', 'change', 'skip'],
            [entry['status'] for entry in plan['entries']],
        )

        first, second, third, fourth = plan['entries']

        self.assertEqual([], first['args'])
        self.assertEqual([], fourth['args'])

        self.assertEqual(
            [41.8973676, 12.5084420],
            second['approved_location']['position'],
        )
        self.assertEqual(
            [42.2720472, 18.8468667],
            third['approved_location']['position'],
        )

        self.assertEqual(
            30.48, second['approved_location']['altitude']
        )
        self.assertEqual(
            178.5, second['approved_location']['direction']
        )
        self.assertEqual(
            'M', second['approved_location']['direction_ref']
        )
        self.assertIn(
            '-EXIF:GPSImgDirectionRef=M', second['args']
        )

        self.assertIsNone(
            third['approved_location']['altitude']
        )
        self.assertIsNone(
            third['approved_location']['direction']
        )

        self.assertEqual(targets[1], second['target'])
        self.assertEqual(targets[2], third['target'])

        save_plan(self.control / 'individual.approved', plan)

        self.assertFalse(any(
            Path(target).exists() for target in targets
        ))

        self.assertEqual(before, {
            path: signature(Path(path)) for path in files
        })

    def test_inspection_preserves_exact_signature(self):
        source, _ = self.fixture()
        before = signature(source)
        result = read_many([str(source)])[str(source)]
        self.assertNotIn('error', result, result)
        self.assertEqual([48.5, 2.25], summarize(result['raw'])['position'])
        self.assertEqual(before, signature(source))

    def test_report_is_selective_and_publication_planning_upgrades_its_cache(self):
        source, data = self.fixture()
        before = signature(source)
        cache = {}
        report = build_plan('report', 'create', [str(source)], {}, cache=cache)
        self.assertEqual(summarize(data['raw']), report['entries'][0]['location_before'])
        self.assertFalse(any(key.endswith(':Artist') for key in cache[str(source)]['raw']))
        self.assertFalse(cache[str(source)]['complete'])
        plan = build_plan('apply', 'create', [str(source)],
                          dict(method='manual', latitude='40.25', longitude='-71.5'),
                          [str(self.folder / 'new.jpg')], cache=cache)
        self.assertTrue(cache[str(source)]['complete'])
        self.assertTrue(any(key.endswith(':Artist') for key in cache[str(source)]['raw']))
        self.assertEqual('change', plan['entries'][0]['status'])
        self.assertEqual(before, signature(source))

    def test_stage_preserves_exact_signature_and_expected_gps(self):
        source, data = self.fixture()
        plan_path, output, _ = self.plan(source, data)
        before = signature(source)
        result = self.publish(source, output)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(before, signature(source))
        info = read_many([str(output)])[str(output)]
        self.assertEqual([40.25, -71.5], summarize(info['raw'])['position'])

    def test_gps_publisher_preserves_exact_source_and_approved_destination(self):
        source, data = self.fixture()
        sidecar = source.with_suffix('.xmp')
        sidecar.write_text('<x:xmpmeta xmlns:x="adobe:ns:meta/"/>')
        sidecar_before = signature(sidecar)
        plan_path, output, _ = self.plan(source, data)
        before = signature(source)
        result = self.publish(source, output)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(output.is_file())
        self.assertEqual(before, signature(source))
        self.assertEqual(sidecar_before, signature(sidecar))
        self.assertFalse(list(self.folder.glob('.kimng-stage.*')))

    def test_supported_staging_formats_preserve_source_and_embedded_metadata(self):
        for suffix in ('.png', '.webp', '.avif'):
            with self.subTest(format=suffix):
                source, data = self.fixture('source' + suffix)
                plan_path, _output, _plan = self.plan(source, data)
                before = signature(source)
                published = self.publish(source, self.folder / ('approved-result' + suffix))
                self.assertEqual(0, published.returncode, published.stderr)
                self.assertEqual(before, signature(source))

    def test_canon_autofocus_warning_is_gps_report_only(self):
        import json
        from unittest.mock import patch
        from kim_location import inspect_location_metadata

        source, _ = self.fixture()
        before = signature(source)

        warning = '[minor] Invalid CanonAFInfo data'
        maker_key = (
            'ExifTool:Main:JPEG-APP1-IFD0-ExifIFD-MakerNotes:Warning'
        )
        gps_key = 'ExifTool:Main:JPEG-APP1-IFD0-GPS:Warning'

        cases = (
            (False, 0, {maker_key: warning}, '', True),
            (True, 0, {maker_key: warning}, '', False),
            (False, 1, {maker_key: warning}, '', False),
            (False, 0, {gps_key: warning}, '', False),
            (False, 0, {
                maker_key: warning,
                gps_key: warning,
            }, '', False),
            (False, 0, {
                maker_key: '[minor] Unrelated warning',
            }, '', False),
            (False, 0, {
                maker_key: warning,
                gps_key: '[minor] Invalid GPS data',
            }, '', False),
            (False, 0, {
                maker_key: warning,
            }, 'Error: Invalid GPS data', False),
        )

        for complete, code, diagnostics, stderr, admitted in cases:
            with self.subTest(
                complete=complete, code=code,
                diagnostics=diagnostics, stderr=stderr,
            ):
                record = {
                    'SourceFile': '-',
                    'Composite:Location:Main:Composite:GPSLatitude': 40.25,
                    'Composite:Location:Main:Composite:GPSLongitude': -71.5,
                    **diagnostics,
                }

                response = subprocess.CompletedProcess(
                    args=['exiftool'],
                    returncode=code,
                    stdout=json.dumps([record]),
                    stderr=stderr,
                )

                with patch(
                    'kim_location.location_process',
                    return_value=response,
                ):
                    result = inspect_location_metadata(
                        str(source), complete=complete,
                    )

                if admitted:
                    self.assertNotIn('error', result, result)
                    self.assertEqual(
                        result['inspection_warnings'],
                        ['Warning: ' + warning],
                    )
                    self.assertEqual(result['raw'], record)
                else:
                    self.assertIn('error', result, result)

                self.assertEqual(signature(source), before)

    def test_opaque_makernotes_advisory_is_admitted_and_bound_to_reduction(self):
        import struct
        from kim_location import OPAQUE_MAKERNOTES_KEY, preserved_metadata

        prepared = self.control / 'opaque-prepared.jpg'
        subprocess.run(['magick', '-size', '16x16', 'xc:red', str(prepared)],
                       check=True, capture_output=True)
        maker_notes = b'UnknownMaker\0' + bytes(range(64))
        ifd0 = (struct.pack('<H', 1)
                + struct.pack('<HHII', 0x8769, 4, 1, 26)
                + struct.pack('<I', 0))
        exif_ifd = (struct.pack('<H', 1)
                    + struct.pack('<HHII', 0x927c, 7, len(maker_notes), 44)
                    + struct.pack('<I', 0))
        payload = (b'Exif\0\0II*\0' + struct.pack('<I', 8)
                   + ifd0 + exif_ifd + maker_notes)
        segment = b'\xff\xe1' + struct.pack('>H', len(payload) + 2) + payload
        jpeg = prepared.read_bytes()
        prepared.write_bytes(jpeg[:2] + segment + jpeg[2:])
        subprocess.run([
            'exiftool', '-overwrite_original',
            '-GPSLatitude=24.656316', '-GPSLatitudeRef=N',
            '-GPSLongitude=81.2793626', '-GPSLongitudeRef=W',
            str(prepared),
        ], check=True, capture_output=True)

        source = self.folder / 'opaque-source.jpg'
        protected_copy(prepared, source)
        before = signature(source)
        inspected = read_many([str(source)])[str(source)]
        self.assertNotIn('error', inspected, inspected)
        self.assertEqual(inspected['inspection_warnings'],
                         ['Warning: [minor] Unrecognized MakerNotes'])
        digest = hashlib.sha256(maker_notes).hexdigest()
        self.assertEqual(inspected['raw'][OPAQUE_MAKERNOTES_KEY], digest)
        self.assertEqual(preserved_metadata(inspected['raw'], True)
                         [OPAQUE_MAKERNOTES_KEY], digest)

        target = self.folder / 'opaque-reduced.jpg'
        plan = build_plan('reduce', 'create', [str(source)],
                          {'grid': 1000}, [str(target)])
        entry = plan['entries'][0]
        self.assertEqual(entry['status'], 'change', entry)
        self.assertTrue(entry['approved_location']['reduce'])
        self.assertNotEqual(summarize(inspected['raw'])['position'],
                            entry['approved_location']['position'])
        self.assertFalse(target.exists())
        self.assertEqual(signature(source), before)

    def test_precision_publication_uses_approved_grid_position(self):
        source, data = self.fixture()
        _plan_path, output, plan = self.plan(source, data, 'reduce', grid=1000)
        expected = plan['entries'][0]['approved_location']['position']
        self.assertNotEqual([48.5, 2.25], expected)
        before = signature(source)
        result = self.publish(source, output)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(before, signature(source))
        result = summarize(read_many([str(output)])[str(output)]['raw'])['position']
        for actual, approved in zip(result, expected):
            self.assertAlmostEqual(approved, actual, places=8)

    def test_cancel_and_occupied_destination_never_publish(self):
        for cancel in (True, False):
            with self.subTest(cancel=cancel):
                source, data = self.fixture('cancel' + str(cancel) + '.jpg')
                _plan_path, output, _plan = self.plan(source, data)
                if not cancel:
                    output.write_bytes(b'Existing destination')
                before = signature(source)
                result = self.publish(source, output, cancel=cancel)
                self.assertNotEqual(0, result.returncode)
                self.assertEqual(before, signature(source))
                if cancel:
                    self.assertFalse(output.exists())
                else:
                    self.assertEqual(b'Existing destination', output.read_bytes())
                    output.unlink()
                self.assertFalse(list(self.folder.rglob('.kimng-stage.*')))
                self.assertFalse(list(self.control.glob('location-source-*')))

    def test_repeated_and_absent_gps_inspection_is_safe(self):
        source, _data = self.fixture(gps=False)
        before = signature(source)
        for _ in range(3):
            records = read_many([str(source)])
            self.assertNotIn('error', records[str(source)])
            self.assertIsNone(summarize(records[str(source)]['raw'])['position'])
        self.assertEqual(before, signature(source))

    def test_noatime_permission_failure_does_not_fall_back(self):
        source = Path('/etc/hosts')
        if source.stat().st_uid in (os.geteuid(),) or os.geteuid() == 0:
            self.skipTest('Requires readable input owned by another user')
        before = source.stat()
        result = read_many([str(source)])[str(source)]
        self.assertIn('without changing its access time', result['error'])
        self.assertEqual(before.st_atime_ns, source.stat().st_atime_ns)

    def test_tiff_preexisting_offset_rejection_preserves_source(self):
        source, data = self.fixture('source.tiff')
        plan_path, _target, _plan = self.plan(source, data)
        stage = _target
        before = signature(source)
        result = self.publish(source, stage)
        # Confirmed against the pre-task implementation: TIFF StripOffsets move
        # under ExifTool and the existing metadata guard rejects that change.
        self.assertNotEqual(0, result.returncode)
        self.assertIn('Unrelated descriptive, date, orientation or rights metadata changed', result.stderr)
        self.assertFalse(stage.exists())
        self.assertEqual(before, signature(source))

    def test_source_change_before_stage_is_rejected_without_further_mutation(self):
        source, data = self.fixture()
        plan_path, output, _plan = self.plan(source, data)
        with source.open('ab') as stream:
            stream.write(b'External source change')
        changed = signature(source)
        result = self.publish(source, output)
        self.assertNotEqual(0, result.returncode)
        self.assertFalse(output.exists())
        self.assertEqual(changed, signature(source))

    def test_failed_stage_never_publishes_and_cleans_owned_snapshots(self):
        source, data = self.fixture()
        _plan_path, output, _plan = self.plan(source, data)
        tool = self.control / 'bin'
        tool.mkdir()
        broken = tool / 'exiftool'
        broken.write_text('#!/bin/sh\necho "fixture stage failure" >&2\nexit 1\n')
        broken.chmod(0o700)
        before = signature(source)
        with patch.dict(os.environ, PATH=str(tool) + os.pathsep + os.environ['PATH']):
            result = self.publish(source, output)
        self.assertNotEqual(0, result.returncode)
        self.assertFalse(output.exists())
        self.assertEqual(before, signature(source))
        self.assertFalse(list(self.folder.rglob('.kimng-stage.*')))
        self.assertFalse(list(self.control.glob('location-source*')))

    def test_explicit_overwrite_policy_remains_available(self):
        source, data = self.fixture()
        plan = build_plan('apply', 'overwrite', [str(source)],
                          dict(method='manual', latitude='40.25', longitude='-71.5'),
                          [str(source)], cache={str(source): data})
        self.assertEqual('change', plan['entries'][0]['status'])
        save_plan(self.control/'preview.approved', plan)
        before = signature(source)
        result = self.publish(source, source, mode='overwrite')
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertNotEqual(before[0], signature(source)[0])
        self.assertEqual([40.25, -71.5], summarize(read_many([str(source)])[str(source)]['raw'])['position'])

    def test_reference_image_and_gpx_reads_preserve_their_signatures(self):
        reference, _reference_data = self.fixture('reference.jpg')
        source, data = self.fixture('destination.jpg', gps=False)
        before = {p: signature(p) for p in (reference, source)}
        plan = build_plan('apply', 'create', [str(source)],
                          dict(method='photo', reference=str(reference)),
                          [str(self.folder/'from-reference.jpg')], cache={str(source): data})
        self.assertEqual('change', plan['entries'][0]['status'])
        self.assertEqual([48.5, 2.25], plan['entries'][0]['approved_location']['position'])
        self.assertEqual(before, {p: signature(p) for p in before})
        track = self.folder/'track 雪.gpx'
        track.write_text('<gpx xmlns="http://www.topografix.com/GPX/1/1" version="1.1"><trk><trkseg><trkpt lat="40" lon="-71"><time>2026-11-15T12:00:00Z</time></trkpt></trkseg></trk></gpx>')
        from kim_location import parse_gpx
        track_before = signature(track)
        self.assertEqual(1, parse_gpx(str(track))['count'])
        self.assertEqual(track_before, signature(track))
        plan = build_plan('gpx', 'create', [str(source)],
                          dict(gpx=str(track), timezone='UTC', seconds='0', gap='300', sync=[]),
                          [str(self.folder/'from-track.jpg')])
        self.assertEqual('change', plan['entries'][0]['status'], plan['entries'][0])
        self.assertEqual([40.0, -71.0], plan['entries'][0]['approved_location']['position'])
        save_plan(self.control/'preview.approved', plan)
        output = Path(plan['entries'][0]['target'])
        published = self.publish(source, output)
        self.assertEqual(0, published.returncode, published.stderr)
        self.assertEqual(before, {p: signature(p) for p in before})
        self.assertEqual(track_before, signature(track))

    def test_actual_viewer_and_cancelled_review_preserve_image_and_sidecar(self):
        from PySide6.QtWidgets import QApplication
        from kim_location_dialog import LocationDialog
        app = QApplication.instance() or QApplication([])
        source, _data = self.fixture()
        sidecar = source.with_suffix('.xmp')
        sidecar.write_text('<x:xmpmeta xmlns:x="adobe:ns:meta/"/>')
        before = {p: signature(p) for p in (source, sidecar)}
        config = self.control/'config'/'kimng'
        config.mkdir(parents=True)
        (config/'settings.conf').write_text('KIM_LOCATION_ONLINE_MAPS=no\nKIM_LOCATION_UNITS=metric\n')
        def wait(condition):
            end = time.monotonic() + 10
            while not condition():
                app.processEvents()
                if time.monotonic() > end:
                    self.fail('GPS dialog did not settle')
                time.sleep(.002)
            app.processEvents()
        with patch.dict(os.environ, XDG_CONFIG_HOME=str(config.parent)):
            for kind in ('report', 'apply'):
                with self.subTest(kind=kind):
                    target = self.folder/'not-published.jpg'
                    initial = None if kind == 'report' else dict(method='manual', latitude='40.25', longitude='-71.5')
                    dialog = LocationDialog(kind, [str(source)], 'create', [str(target)], initial)
                    dialog.show()
                    try:
                        wait(lambda: dialog.plan is not None and dialog.worker is None and not dialog.timer.isActive())
                        if kind == 'report':
                            dialog.accept()
                            self.assertTrue(dialog.isVisible(), 'Read-only viewer cannot approve a write')
                        else:
                            self.assertTrue(dialog.apply_button.isEnabled())
                        dialog.reject()
                        wait(lambda: not dialog.isVisible())
                        self.assertIsNone(dialog.worker)
                        self.assertIsNone(dialog.thumbnail_worker)
                        self.assertIsNone(dialog.photo_preview.worker)
                        self.assertFalse(target.exists())
                        self.assertEqual(before, {p: signature(p) for p in before})
                    finally:
                        dialog.reject()
                        wait(lambda: not dialog.isVisible())

    def test_dispatcher_real_review_gate_publication_and_cancellation(self):
        from support import Workspace
        for operation, cancel in (('apply', False), ('reduce', False), ('apply', True)):
            with self.subTest(operation=operation, cancel=cancel):
                workspace = Workspace()
                self.addCleanup(workspace.close)
                workspace.env['KIM_TEST_EXTRA_ROOTS'] = json.dumps([str(self.folder)])
                workspace.env['KIM_POLICY'] = 'create'
                workspace.use_headless_image_reviews()
                workspace.env['GPS_TEST_CANCEL'] = 'yes' if cancel else 'no'
                trace = workspace.control/'gps-ui.jsonl'
                workspace.env['GPS_TEST_TRACE'] = str(trace)
                for name in ('exiftool', 'identify', 'magick', 'chmod', 'touch'):
                    executable = workspace.bin/name
                    executable.unlink()
                    executable.symlink_to(shutil.which(name))
                workspace.use_real_mv()
                config = workspace.control/'config'/'kimng'
                config.mkdir(exist_ok=True)
                (config/'settings.conf').write_text('KIM_LOCATION_ONLINE_MAPS=no\nKIM_LOCATION_UNITS=metric\n')
                # Automate native user choices in the real Qt dialogs. Reading,
                # planning, review validation, staging and publication are real.
                driver = workspace.control/'gps-user.py'
                driver.write_text("import sys,os,json,time\nfrom pathlib import Path\nfrom PySide6.QtWidgets import QApplication,QDialog\nfrom PySide6.QtCore import QTimer\nimport kim_location_dialog as gps\nimport kim_metadata_workflow as workflow\nimport kim_job as job\n\napp=QApplication([])\napp.setQuitOnLastWindowClosed(False)\n\ndef log(record):\n    with Path(os.environ['GPS_TEST_TRACE']).open('a') as stream:\n        stream.write(json.dumps(record)+'\\n')\n\noriginal_exec = gps.LocationDialog.exec\noriginal_review_exec = gps.GPSReviewDialog.exec\n\ndef drive(dialog, owner, execute):\n    started=time.monotonic()\n    attempted=False\n\n    def choose():\n        nonlocal attempted\n\n        if time.monotonic()-started>12:\n            print('GPS user driver timed out',file=sys.stderr)\n            dialog.reject()\n            return\n\n        if attempted or owner.worker or owner.timer.isActive() or not owner.plan:\n            return\n\n        button = owner.apply_button\n\n        if dialog is not owner:\n            from PySide6.QtWidgets import QPushButton\n            button = next(\n                (item for item in dialog.findChildren(QPushButton)\n                 if item.text().replace('&','').casefold()\n                 == 'apply changes'),\n                None,\n            )\n\n        if button is None or not button.isEnabled():\n            return\n\n        attempted=True\n\n        targets=[\n            entry.get('target')\n            for entry in owner.plan['entries']\n            if entry['status']=='change'\n        ]\n\n        assert all(not Path(target).exists() for target in targets)\n\n        policy='select' if owner.selection_only else owner.policy\n\n        log(dict(\n            phase=policy,\n            files=owner.files,\n            targets=targets,\n            button=button.text().replace('&',''),\n            approved=[\n                entry.get('approved_location')\n                for entry in owner.plan['entries']\n            ],\n        ))\n\n        if policy!='select' and os.environ.get('GPS_TEST_CANCEL')=='yes':\n            dialog.reject()\n        else:\n            button.click()\n\n    timer=QTimer()\n    timer.timeout.connect(choose)\n    timer.start(10)\n\n    try:\n        return execute(dialog)\n    finally:\n        timer.stop()\n\ndef location_exec(dialog):\n    if getattr(dialog,'dedicated_review',False):\n        return original_exec(dialog)\n    return drive(dialog,dialog,original_exec)\n\ngps.LocationDialog.exec=location_exec\n\ndef review_exec(dialog):\n    owner=dialog.parent()\n    if not isinstance(owner,gps.LocationDialog):\n        candidates=[\n            widget for widget in app.topLevelWidgets()\n            if isinstance(widget,gps.LocationDialog)\n            and getattr(widget,'dedicated_review',False)\n        ]\n        owner=candidates[-1]\n    return drive(dialog,owner,original_review_exec)\n\ngps.GPSReviewDialog.exec=review_exec\n\noriginal_finish=workflow.finish_metadata_batch\n\ndef finish(title,plan,excluded,results,error,active):\n    outputs=job.published_batch_outputs(plan['entries'],results)\n    saved=list(outputs)\n    ok=sum(1 for row in results if row.get('ok'))\n\n    log(dict(\n        phase='result',\n        ok=ok,\n        saved=saved,\n    ))\n\n    timer=QTimer()\n    timer.timeout.connect(\n        lambda: app.activeModalWidget().reject()\n        if app.activeModalWidget() else None\n    )\n    timer.start(10)\n\n    try:\n        return original_finish(title,plan,excluded,results,error,active)\n    finally:\n        timer.stop()\n\nworkflow.finish_metadata_batch=finish\n\nkind,*arguments=sys.argv[1:]\n\ninitial=dict(\n    method='manual',\n    latitude='40.25',\n    longitude='-71.5',\n    altitude='50',\n) if kind=='apply' else None\n\nsys.exit(gps.run_location(kind,arguments,initial=initial))\n")
                python = workspace.bin/'python3'
                python.unlink()
                python.write_text('#!' + sys.executable + '\n' + '''import os,sys
from pathlib import Path
args=sys.argv[1:]
index=1 if args[:1]==['-B'] else 0
if len(args)>index and Path(args[index]).name=='kim_location_dialog.py':
    driver=str(Path(__file__).resolve().parent.parent/'gps-user.py')
    os.execv(sys.executable,[sys.executable,'-B',driver,*args[index+1:]])
os.execv(sys.executable,[sys.executable,*args])
''')
                python.chmod(0o700)
                source, _data = self.fixture(f"cli-inputs/-雪 ' $ GPS {operation} {cancel}.jpg")
                before = signature(source)
                result = subprocess.run([str(workspace.dispatcher), 'location-'+operation, '--', str(source)],
                                        cwd=workspace.root, env=workspace.env, capture_output=True, text=True, timeout=45)
                self.assertEqual(before, signature(source))
                events = [json.loads(line) for line in trace.read_text().splitlines()] if trace.exists() else []
                self.assertTrue(
                    any(event['phase'] == 'create' for event in events),
                    'Dispatcher did not reach review: '
                    + repr(events) + '\n' + result.stderr,
                )
                review = next(
                    event for event in reversed(events)
                    if event['phase'] == 'create'
                )
                self.assertEqual([str(source)], review['files'])
                self.assertEqual('apply changes', review['button'].casefold())
                if cancel:
                    self.assertNotEqual(0, result.returncode)
                    self.assertFalse(any(event['phase']=='result' for event in events))
                    self.assertFalse(any(Path(path).exists() for path in review['targets']))
                else:
                    self.assertEqual(0, result.returncode, result.stderr)
                    receipt = next(event for event in events if event['phase']=='result')
                    self.assertEqual(1, receipt['ok'])
                    self.assertEqual(review['targets'], receipt['saved'])
                    self.assertNotEqual(str(source), receipt['saved'][0])
                    raw = read_many(receipt['saved'])[receipt['saved'][0]]['raw']
                    position = summarize(raw)['position']
                    for actual, approved in zip(position, review['approved'][0]['position']):
                        self.assertAlmostEqual(actual, approved, places=8)
                self.assertFalse(list(self.folder.rglob('.kimng-stage.*')))
                self.assertFalse(list((workspace.control/'tmp').glob('kim.*')))

    def test_selective_report_retains_supported_location_representations(self):
        prepared = self.control/'rich.jpg'
        subprocess.run(['magick', '-size', '40x20', 'xc:red', str(prepared)], check=True, capture_output=True)
        subprocess.run(['exiftool', '-overwrite_original', '-GPSLatitude=48.5', '-GPSLongitude=2.25',
                        '-GPSLatitudeRef=N', '-GPSLongitudeRef=E', '-GPSAltitude=100',
                        '-XMP-exif:GPSLatitude=48.5', '-XMP-exif:GPSLongitude=2.25',
                        '-XMP-photoshop:City=Ville',
                        '-XMP-iptcExt:LocationShown=[{GPSLatitude=10,GPSLongitude=20,City=Other place}]',
                        '-XMP-dc:Description-fr=Texte conservé', str(prepared)], check=True, capture_output=True)
        full = read_many([str(prepared)])[str(prepared)]
        self.assertNotIn('error', full)
        source = self.folder/'rich 雪.jpg'
        protected_copy(prepared, source)
        before = signature(source)
        cache = {}
        report = build_plan('report', 'create', [str(source)], {}, cache=cache)
        self.assertEqual(summarize(full['raw']), report['entries'][0]['location_before'])
        self.assertTrue(any(key.startswith('XMP-iptcExt:') for key in cache[str(source)]['raw']))
        self.assertTrue(any(key.startswith('XMP-exif:') for key in cache[str(source)]['raw']))
        self.assertTrue(any(key.startswith('GPS:') for key in cache[str(source)]['raw']))
        self.assertEqual(before, signature(source))

    def test_cancellation_during_protected_copy_removes_only_its_own_output(self):
        from kim_file_copy import stage_verified_copy
        from kim_process import inspection_context, ProcessError, source_token
        source, _data = self.fixture()
        before = signature(source)
        output = self.control/'partial.jpg'
        calls = []
        def cancelled():
            calls.append(True)
            return len(calls) > 1
        with inspection_context(cancelled=cancelled):
            with self.assertRaises(ProcessError):
                stage_verified_copy(str(source), output, source_token(source.lstat()))
        self.assertFalse(output.exists())
        self.assertEqual(before, signature(source))
        output.write_bytes(b'Existing output')
        with self.assertRaises(FileExistsError):
            stage_verified_copy(str(source), output, source_token(source.lstat()))
        self.assertEqual(b'Existing output', output.read_bytes())
        self.assertEqual(before, signature(source))

    def test_unsupported_gif_stays_readonly(self):
        source = self.folder/'still.gif'
        subprocess.run(['magick', '-size', '40x20', 'xc:red', str(source)], check=True, capture_output=True)
        before = signature(source)
        plan = build_plan('apply', 'create', [str(source)],
                          dict(method='manual', latitude='40.25', longitude='-71.5'),
                          [str(self.folder/'blocked.gif')])
        self.assertEqual('error', plan['entries'][0]['status'])
        self.assertIn(
            'GPS location changes require verified',
            plan['entries'][0]['error'],
        )
        self.assertIn(
            'read-only',
            plan['entries'][0]['error'],
        )
        self.assertFalse((self.folder/'blocked.gif').exists())
        self.assertEqual(before, signature(source))

    def test_apng_stays_blocked_without_mutating_source(self):
        import struct
        from test_png_metadata_container import fixture, chunk
        source = self.folder/'animated.png'
        source.write_bytes(fixture(
            chunk(b'acTL', struct.pack('>II', 1, 0)),
            chunk(b'fcTL', struct.pack('>IIIIIHHBB', 0, 1, 1, 0, 0, 1, 10, 0, 0))))
        before = signature(source)
        target = self.folder/'blocked-animation.png'
        plan = build_plan('apply', 'create', [str(source)],
                          dict(method='manual', latitude='40.25', longitude='-71.5'), [str(target)])
        self.assertEqual('error', plan['entries'][0]['status'])
        self.assertFalse(target.exists())
        self.assertEqual(before, signature(source))

    def test_atomic_publication_failure_keeps_original_and_removes_staging(self):
        source, data = self.fixture()
        _plan_path, output, _plan = self.plan(source, data)
        before = signature(source)
        with patch(
            'kim_process.os.link',
            side_effect=OSError('Injected publication failure'),
        ) as publication:
            result = self.publish(source, output)

        self.assertNotEqual(0, result.returncode)
        publication.assert_called_once()
        self.assertIn('Injected publication failure', result.stderr)
        self.assertFalse(output.exists())
        self.assertEqual(before, signature(source))
        self.assertFalse(list(self.folder.rglob('.kimng-stage.*')))
        self.assertFalse(list(self.control.glob('location-source*')))
