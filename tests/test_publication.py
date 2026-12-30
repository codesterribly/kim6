"""Exercise the reviewed publication paths used by Convert, Recipes and Dates."""
from concurrent.futures import ThreadPoolExecutor
import errno
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

import kim_convert
from kim_destination import PostPublicationDurabilityError, publish_reviewed_derivative
import kim_image_encoding as encoding
import kim_preview as preview
import kim_process as process
import kim_recipe_core as recipes
from kim_metadata_execution import execute_staged_metadata
from support import Workspace


def observed(path):
    info = path.lstat()
    data = Workspace._read_without_atime(path) if stat.S_ISREG(info.st_mode) else None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mode, info.st_nlink,
            info.st_atime_ns, info.st_mtime_ns, info.st_ctime_ns, data)


class PublicationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / 'photo.png'
        subprocess.run(['magick', '-size', '24x16', 'xc:red', str(self.source)], check=True)
        self.source.chmod(0o640)
        os.utime(self.source, ns=(1600000000000000001, 1600000000123456789))
        self.before = observed(self.source)
        self.target = self.root / 'photo.jpg'
        self.lock = self.root / '.kimng-publish.lock'
        self.foreign = self.root / '.kimng-stage.foreign'
        self.foreign.mkdir()
        (self.foreign / 'notes').write_bytes(b'unrelated')

    def tearDown(self):
        self.assertEqual((self.foreign / 'notes').read_bytes(), b'unrelated')
        self.assertEqual(list(self.root.rglob('.kimng-stage.*')), [self.foreign])
        if not getattr(self, 'foreign_lock', False):
            self.assertFalse(self.lock.exists())
        self.assertEqual(observed(self.source), self.before)

    def entry(self, original=False):
        entry = preview.base_entry(self.source)
        preview.finish_entry(entry, str(self.source if original else self.target),
                             'overwrite' if original else 'create')
        return entry

    def publish(self, entry, content=b'prepared', barrier=None):
        parent = Path(entry['target']).parent.resolve()
        with process.private_stage_workspace(parent) as folder:
            self.assertEqual(folder.parent, parent)
            self.assertEqual(folder.stat().st_dev, parent.stat().st_dev)
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
            stage = folder / 'output.jpg'
            stage.write_bytes(content)
            if barrier:
                barrier.wait(timeout=5)
            publish_reviewed_derivative(entry, stage)

    def convert(self):
        from kim_destination import logical_absolute
        files = [str(self.source)]
        request = kim_convert.parse_convert_args(['--format', 'jpg', '--', *files])
        config = kim_convert._build_convert_config('jpg', request)
        plan = preview.build_plan('convert', 'create', files, config, [str(self.target)])
        approved = preview.convert_approval_plan(plan)
        # Independently establish the expected target from the fixture path
        # and collision state — never derive it from plan['entries'].
        expected_target = (
            self.root / 'photo_1.jpg'
            if self.target.exists()
            else self.target
        )
        expected = dict(
            operation='convert',
            policy='create',
            sources=files,
            config=config,
            destination='',
            reviewed_targets={
                logical_absolute(str(self.source)): str(expected_target),
            },
        )
        return encoding.execute_reviewed_image_batch(approved, expected_request=expected)

    def test_conversion_allocates_distinct_valid_output(self):
        self.target.write_bytes(b'existing')
        before = observed(self.target)
        result = self.convert()
        self.assertEqual([row['ok'] for row in result], [True], result)
        self.assertEqual(observed(self.target), before)
        output, = set(self.root.glob('*.jpg')) - {self.target}
        self.assertEqual(subprocess.check_output(
            ['identify', '-format', '%m %wx%h', str(output)]), b'JPEG 24x16')

    def test_failed_or_invalid_render_never_publishes(self):
        for payload, fails in ((None, True), (b'partial', True), (b'bad', False),
                               (b'\xff\xd8\xff\xe0', False), (b'', False)):
            with self.subTest(payload=payload, fails=fails):
                def render(source, output, **kwargs):
                    if payload is not None:
                        output.write_bytes(payload)
                    if fails:
                        raise OSError('encoder failed')

                with patch.object(encoding, 'encode_staged_conversion', side_effect=render) as encoder:
                    result = self.convert()
                encoder.assert_called_once()
                self.assertEqual([row['ok'] for row in result], [False], result)
                self.assertFalse(self.target.exists())

    def test_stage_allocation_failure_preserves_existing_target(self):
        self.target.write_bytes(b'existing')
        before = observed(self.target)
        with patch.object(process, 'private_stage_workspace', side_effect=OSError('full')) as allocate:
            result = self.convert()
        allocate.assert_called_once()
        self.assertEqual([row['ok'] for row in result], [False], result)
        self.assertEqual(observed(self.target), before)
        self.assertEqual(list(self.root.glob('*.jpg')), [self.target])

    def test_web_export_private_destination_local_stage(self):
        recipe = recipes.web_export_recipe('jpeg', 640, color='preserve')
        rows = recipes.preview(recipe, [self.source])
        approved = recipes.approve_rows(recipe, [self.source], rows)
        real = process.private_stage_workspace
        parents = []

        def stage(parent, **kwargs):
            parents.append(Path(parent).resolve())
            return real(parent, **kwargs)

        with patch.object(process, 'private_stage_workspace', side_effect=stage):
            result, = recipes.execute(recipe, [self.source], approved_plan=approved)
        self.assertTrue(result['ok'], result)
        output = Path(result['output'])
        self.assertIn(output.parent.resolve(), parents)
        self.assertEqual(subprocess.check_output(['identify', '-format', '%m', str(output)]), b'JPEG')

    def test_occupied_entries_are_never_replaced(self):
        other = self.root / 'other'
        other.write_bytes(b'keep')
        for kind in ('file', 'symlink', 'dangling', 'hardlink'):
            with self.subTest(kind=kind):
                entry = self.entry()
                if kind == 'file':
                    self.target.write_bytes(b'racer')
                elif kind == 'hardlink':
                    os.link(other, self.target)
                else:
                    self.target.symlink_to(other if kind == 'symlink' else self.root / 'missing')
                before = observed(self.target), observed(other)
                with self.assertRaises((ValueError, OSError)):
                    self.publish(entry)
                allocated, snapshot = preview.allocate_derivative(
                    str(self.source), self.target.name, str(self.root), set())
                self.assertNotEqual(allocated, str(self.target))
                self.assertIsNone(snapshot['entry'])
                self.assertEqual((observed(self.target), observed(other)), before)
                self.target.unlink()

    def test_atomic_link_loses_last_instant_race(self):
        entry = self.entry()

        def race(*args, **kwargs):
            self.target.write_bytes(b'winner')
            raise FileExistsError(errno.EEXIST, 'collision')

        with patch.object(os, 'link', side_effect=race) as link:
            with self.assertRaises((process.ProcessError, ValueError, OSError)):
                self.publish(entry)
        link.assert_called_once()
        self.assertEqual(self.target.read_bytes(), b'winner')

    def test_alias_retarget_during_stage_sync_blocks_publication(self):
        approved_directory = self.root / 'approved'
        other_directory = self.root / 'other'
        approved_directory.mkdir()
        other_directory.mkdir()
        alias = self.root / 'alias'
        alias.symlink_to(approved_directory, target_is_directory=True)

        entry = preview.base_entry(self.source)
        preview.finish_entry(entry, str(alias / self.target.name), 'create')
        sync = os.fsync
        redirected = False

        def retarget_on_stage_sync(fd):
            nonlocal redirected
            sync(fd)
            if stat.S_ISREG(os.fstat(fd).st_mode) and not redirected:
                alias.unlink()
                alias.symlink_to(other_directory, target_is_directory=True)
                redirected = True

        with patch.object(os, 'fsync', side_effect=retarget_on_stage_sync):
            with self.assertRaisesRegex(ValueError, 'Destination changed after preview'):
                self.publish(entry)

        self.assertTrue(redirected)
        self.assertFalse((approved_directory / self.target.name).exists())
        self.assertFalse((other_directory / self.target.name).exists())

    def test_alias_retarget_during_directory_sync_blocks_publication(self):
        approved_directory = self.root / 'approved_dir'
        other_directory = self.root / 'other_dir'
        approved_directory.mkdir()
        other_directory.mkdir()
        alias = self.root / 'alias_dir'
        alias.symlink_to(approved_directory, target_is_directory=True)

        entry = preview.base_entry(self.source)
        preview.finish_entry(entry, str(alias / self.target.name), 'create')
        sync = os.fsync
        redirected = False

        def retarget_on_dir_sync(fd):
            nonlocal redirected
            sync(fd)
            if stat.S_ISDIR(os.fstat(fd).st_mode) and not redirected:
                alias.unlink()
                alias.symlink_to(other_directory, target_is_directory=True)
                redirected = True

        with patch.object(os, 'fsync', side_effect=retarget_on_dir_sync):
            with self.assertRaisesRegex(ValueError, 'Destination changed after preview'):
                self.publish(entry)

        self.assertTrue(redirected)
        self.assertFalse((approved_directory / self.target.name).exists())
        self.assertFalse((other_directory / self.target.name).exists())

    def test_source_replacement_during_stage_sync_blocks_publication(self):
        temp_source = self.root / 'race_source.jpg'
        original_bytes = b'source-race-fixture-bytes'
        temp_source.write_bytes(original_bytes)
        entry = preview.base_entry(temp_source)
        preview.finish_entry(entry, str(self.target), 'create')
        sync = os.fsync
        replaced = False

        def replace_source_on_sync(fd):
            nonlocal replaced
            sync(fd)
            if stat.S_ISREG(os.fstat(fd).st_mode) and not replaced:
                new_src = self.root / 'replacement_src.jpg'
                new_src.write_bytes(original_bytes)
                new_src.replace(temp_source)
                replaced = True

        with patch.object(os, 'fsync', side_effect=replace_source_on_sync):
            with self.assertRaisesRegex(ValueError, 'changed'):
                self.publish(entry)

        self.assertTrue(replaced)
        self.assertFalse(self.target.exists())

    def test_failed_link_has_no_copy_fallback(self):
        for code in (errno.EXDEV, errno.EACCES):
            with self.subTest(code=code), patch.object(os, 'link', side_effect=OSError(code, 'refused')) as link:
                with self.assertRaises((process.ProcessError, ValueError, OSError)):
                    self.publish(self.entry())
                link.assert_called_once()
                self.assertFalse(self.target.exists())

    def test_nonlocal_and_exposed_stages_refused(self):
        other = self.root / 'other'
        other.mkdir()
        for parent in (other, self.root):
            with process.private_stage_workspace(parent) as folder:
                stage = folder / 'stage'
                stage.write_bytes(b'prepared')
                if parent == self.root:
                    folder.chmod(0o755)
                with self.assertRaisesRegex(ValueError, 'destination-local|private'):
                    publish_reviewed_derivative(self.entry(), stage)
                self.assertEqual(stage.read_bytes(), b'prepared')
                self.assertFalse(self.target.exists())

    def test_post_link_sync_failure_keeps_published_output(self):
        real_fsync = os.fsync

        def fail_after_publication(fd):
            if self.target.exists():
                raise OSError(errno.EIO, 'directory sync failed')
            real_fsync(fd)

        with patch.object(os, 'fsync', side_effect=fail_after_publication):
            with self.assertRaisesRegex(PostPublicationDurabilityError, 'post-publication'):
                self.publish(self.entry())

        self.assertEqual(self.target.read_bytes(), b'prepared')

    def test_symlinked_parent_publishes_on_physical_filesystem(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        self.target = alias / 'photo.jpg'
        self.publish(self.entry())
        self.assertEqual((self.root / 'photo.jpg').read_bytes(), b'prepared')

    def test_concurrent_create_has_one_winner(self):
        entry = self.entry()
        barrier = threading.Barrier(2)
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(self.publish, entry, data, barrier) for data in (b'one', b'two')]
        winner, = [i for i, future in enumerate(futures) if future.exception() is None]
        self.assertIsInstance(futures[1-winner].exception(), (ValueError, OSError, process.ProcessError))
        self.assertEqual(self.target.read_bytes(), (b'one', b'two')[winner])

    def update(self, **kwargs):
        return execute_staged_metadata(self.entry(True), None, original_update_authorized=True,
                                       mtime_ns=1700000000000000000, **kwargs)

    def test_original_requires_authorization(self):
        with self.assertRaisesRegex(ValueError, 'authority'):
            execute_staged_metadata(self.entry(True), None)
        with self.assertRaisesRegex(ValueError, 'create-only'):
            self.publish(self.entry(True))

    def test_original_aliases_refused(self):
        alias = self.root / 'alias'
        for destination in (self.source, self.root / 'missing'):
            alias.symlink_to(destination)
            with self.assertRaisesRegex(ValueError, 'symbolic link'):
                preview.base_entry(alias)
            self.assertEqual(alias.readlink(), destination)
            alias.unlink()
        os.link(self.source, alias)
        self.before = observed(self.source)
        with self.assertRaisesRegex(ValueError, 'hard links'):
            self.update()
        self.assertEqual(observed(alias), self.before)

    def test_authorized_date_replaces_once_preserving_bytes_mode_and_atime(self):
        with patch.object(os, 'replace', wraps=os.replace) as replace:
            self.update()
        after = observed(self.source)
        before, self.before = self.before, after
        replace.assert_called_once()
        self.assertNotEqual(after[1], before[1])
        self.assertEqual(after[2:6], before[2:6])
        self.assertEqual(after[6], 1700000000000000000)
        self.assertEqual(after[-1], before[-1])

    def test_replace_errors_preserve_original_without_copy_fallback(self):
        for code in (errno.EXDEV, errno.ENOSYS, errno.EIO):
            with self.subTest(code=code), patch.object(os, 'replace', side_effect=OSError(code, 'failed')) as replace:
                with self.assertRaises(OSError) as caught:
                    self.update()
                self.assertEqual(caught.exception.errno, code)
                replace.assert_called_once()
                self.assertEqual(observed(self.source), self.before)

    def test_preexisting_lock_survives(self):
        self.foreign_lock = True
        self.lock.mkdir()
        before = self.lock.stat().st_ino
        with self.assertRaises((process.ProcessError, ValueError, OSError)):
            self.update()
        self.assertEqual(self.lock.stat().st_ino, before)

    def test_replaced_lock_is_never_removed(self):
        def substitute():
            if self.lock.exists():
                self.lock.rename(self.root / 'moved')
                self.lock.mkdir()
                self.foreign_lock = True

        with self.assertRaisesRegex(ValueError, 'lock changed'):
            self.update(revalidate=substitute)
        self.assertTrue(self.lock.is_dir())

    def test_cancellation_under_lock_releases_only_owned_lock(self):
        def cancel():
            if self.lock.exists():
                raise process.ProcessCancelled('cancelled')

        with self.assertRaises(process.ProcessCancelled):
            self.update(revalidate=cancel)

    def test_rejected_metadata_content_never_reaches_replace(self):
        def invalid(snapshot, output):
            output.write_bytes(b'truncated')
            raise ValueError('content mismatch')

        with patch.object(os, 'replace') as replace:
            with self.assertRaisesRegex(ValueError, 'content mismatch'):
                execute_staged_metadata(self.entry(True), invalid, original_update_authorized=True)
        replace.assert_not_called()


    def test_native_exchange_cross_device_error_preserves_both_files(self):
        executable = shutil.which("mv")
        version = subprocess.run([executable, "--version"], capture_output=True,
                                 text=True, check=True).stdout.strip()
        if version != "mv (uutils coreutils) 0.12.0":
            self.skipTest("native exchange proof applies to audited uutils 0.12.0")
        if not Path("/dev/shm").is_dir() or not os.access("/dev/shm", os.W_OK):
            self.skipTest("second writable local filesystem unavailable")
        stage = self.root / "native-stage"
        stage.write_bytes(b"synthetic prepared bytes")
        with tempfile.TemporaryDirectory(prefix="kimng-exdev-", dir="/dev/shm") as folder:
            target = Path(folder) / "target"
            target.write_bytes(b"synthetic existing destination")
            if stage.stat().st_dev == target.stat().st_dev:
                self.skipTest("test locations share a filesystem")
            before_stage = (stage.stat().st_ino, stage.read_bytes())
            before_target = (target.stat().st_ino, target.read_bytes())
            result = subprocess.run([executable, "--exchange", "-T", "--", str(stage), str(target)],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((stage.stat().st_ino, stage.read_bytes()), before_stage)
            self.assertEqual((target.stat().st_ino, target.read_bytes()), before_target)


if __name__ == "__main__":
    unittest.main()
