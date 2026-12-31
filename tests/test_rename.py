"""Rename planning and filesystem publication through the dispatcher boundary."""
import os
import subprocess
import shutil
import unittest
from pathlib import Path
from support import Workspace


class RenameTests(unittest.TestCase):
    def setUp(self):
        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.source = self.w.jpeg('input/PHOTO 雪.JPG')
        self.w.approve_overwrite()
        self.w.use_headless_image_reviews()
        self.w.capture_ui_events()

    def clean(self):
        self.assertFalse(list(self.w.root.rglob('.kimng-stage.*')))
        self.assertEqual(list((self.w.control / 'tmp').iterdir()), [])

    def completions(self):
        return [e for e in self.w.read_ui_events() if e.get('kind') == 'completion']

    def criticals(self):
        return [e for e in self.w.read_ui_events() if e.get('kind') == 'critical']

    def real(self):
        self.w.use_real_rename_files()
        self.w.use_real_metadata_tools()

    def failed(self, result, before):
        for path, state in before.items():
            self.assertEqual(self.w.observe(path), state, result.stderr)
        self.assertEqual(result.outputs, {})
        self.clean()

    def cross_destination(self):
        for parent in (self.w.production.parents[2], Path('/dev/shm')):
            if parent.is_dir() and os.access(parent, os.W_OK) and parent.stat().st_dev != self.source.stat().st_dev:
                destination = self.w.add_filesystem_root(parent) / 'output'
                destination.mkdir()
                return destination
        self.skipTest('A second writable local filesystem is unavailable')

    def force_cross_device_branch(self):
        """Simulate st_dev mismatch on directory fstats inside kim_file_copy."""
        self.w.install_module_hook(
            'kim_file_copy',
            "import os\n"
            "from kim_file_copy_real import *\n"
            "import kim_file_copy_real as _fc\n"
            "_orig_move = _fc.move_reviewed_original\n"
            "def move_reviewed_original(entry):\n"
            "    orig_fstat = os.fstat\n"
            "    seen = {}\n"
            "    class _FakeStat:\n"
            "        def __init__(self, real, dev):\n"
            "            self._real = real\n"
            "            self.st_dev = dev\n"
            "        def __getattr__(self, name):\n"
            "            return getattr(self._real, name)\n"
            "    def _fstat(fd):\n"
            "        info = orig_fstat(fd)\n"
            "        import stat as _st\n"
            "        if _st.S_ISDIR(info.st_mode):\n"
            "            if info.st_ino not in seen:\n"
            "                seen[info.st_ino] = len(seen) + 1001\n"
            "            return _FakeStat(info, seen[info.st_ino])\n"
            "        return info\n"
            "    os.fstat = _fstat\n"
            "    try:\n"
            "        return _orig_move(entry)\n"
            "    finally:\n"
            "        os.fstat = orig_fstat\n"
            "_fc.move_reviewed_original = move_reviewed_original\n",
        )

    def _hook_process(self, code):
        self.w.install_module_hook(
            'kim_process',
            "import errno, os, json\n"
            "from pathlib import Path\n"
            "from kim_process_real import *\n"
            "from kim_process_real import _open_directory_chain\n"
            "import kim_process_real as _pr\n"
            "def _export_all():\n"
            "    for _k, _v in vars(_pr).items():\n"
            "        if not _k.startswith('__') and _k not in globals():\n"
            "            globals()[_k] = _v\n"
            "_export_all()\n"
            + code,
        )

    def _hook_file_copy(self, code):
        self.w.install_module_hook(
            'kim_file_copy',
            "import errno, os, json, stat\n"
            "from pathlib import Path\n"
            "from kim_file_copy_real import *\n"
            "import kim_file_copy_real as _fc\n"
            "class _FakeStat:\n"
            "    def __init__(self, real, dev):\n"
            "        self._real = real; self.st_dev = dev\n"
            "    def __getattr__(self, name): return getattr(self._real, name)\n"
            "def _make_cross_dev_fstat(orig_fstat):\n"
            "    count = [0]\n"
            "    def _fstat(fd):\n"
            "        info = orig_fstat(fd)\n"
            "        if stat.S_ISDIR(info.st_mode) and count[0] < 1:\n"
            "            count[0] += 1\n"
            "            return _FakeStat(info, 1000 + count[0])\n"
            "        return info\n"
            "    return _fstat\n"
            + code,
        )

    def test_preflight_refuses_dangling_destination_without_modifying_batch(self):
        second = self.w.jpeg('other/SECOND.JPG')
        occupied = self.w.path('other/second.JPG')
        occupied.symlink_to('missing')
        before = {p: self.w.observe(p) for p in (self.source, second, occupied)}
        result = self.w.dispatch('rename', 'lowercase', self.source, second)
        self.assertNotEqual(result.returncode, 0)
        for path, state in before.items():
            self.assertEqual(self.w.observe(path), state)
        self.assertEqual(result.outputs, {})
        self.clean()

    def test_move_uses_no_clobber_link_before_source_removal(self):
        marker = self.w.control / 'rename_called.txt'
        self._hook_process(
            "_orig_rename = _pr.rename_no_replace\n"
            "def rename_no_replace(*args, **kwargs):\n"
            f"    Path({str(marker)!r}).write_text('called\\n')\n"
            "    return _orig_rename(*args, **kwargs)\n"
            "_pr.rename_no_replace = rename_no_replace\n"
        )
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        destination = self.source.with_name('photo 雪.JPG')
        self.assertFalse(self.source.exists())
        self.assertEqual(self.w.observe(destination).inode, before.inode)
        self.assertEqual(self.w.observe(destination).mtime_ns, before.mtime_ns)
        self.assertTrue(marker.is_file(), 'rename_no_replace was not called')
        self.assertFalse(any(c['tool'] == 'mv' for c in result.calls))
        self.clean()

    def test_sequential_custom_base_start_padding_and_extensions(self):
        second = self.w.png('other/next.png')
        self.w.script_input_dialogs(['Album_', '08', '4'])
        result = self.w.dispatch('rename', 'sequential', '--output-dir', self.source.parent, self.source, second)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.source.with_name('Album_0008.JPG').read_bytes(), self.w.jpeg('.control/ref.jpg').read_bytes())
        self.assertTrue((self.source.parent / 'Album_0009.png').is_file())
        self.assertFalse(self.source.exists())
        self.assertFalse(second.exists())
        self.clean()

    def test_create_restores_mode_and_nanosecond_mtime_before_publication(self):
        self.w.env['KIM_POLICY'] = 'create'
        self.source.chmod(0o640)
        os.utime(self.source, ns=(1600000000000000000, 1600000001123456789))
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', self.source)
        output = self.source.with_name('photo 雪.JPG')
        self.assertEqual(self.w.observe(output).mtime_ns, before.mtime_ns, result.stderr)
        self.assertEqual(self.w.observe(output).mode, before.mode)
        self.assertEqual(self.w.observe(self.source), before)
        self.clean()

    def test_real_copy_preserves_extended_attributes(self):
        os.setxattr(self.source, b'user.kimng', b'fixture metadata')
        self.w.env['KIM_POLICY'] = 'create'
        self.w.use_real_rename_files()
        result = self.w.dispatch('rename', 'lowercase', self.source)
        self.assertEqual(os.getxattr(self.source.with_name('photo 雪.JPG'), b'user.kimng'),
                         b'fixture metadata', result.stderr)
        self.clean()

    def test_real_move_preserves_inode_metadata_and_bytes(self):
        self.real()
        os.utime(self.source, ns=(1600000000000000000, 1600000001123456789))
        self.source.chmod(0o604)
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', self.source)
        self.assertEqual(self.w.observe(self.source.with_name('photo 雪.JPG')), before, result.stderr)
        self.assertFalse(self.source.exists())
        self.clean()

    def test_real_create_is_independent_and_preserves_metadata(self):
        self.real()
        self.w.env['KIM_POLICY'] = 'create'
        os.utime(self.source, ns=(1600000000000000000, 1600000001987654321))
        self.source.chmod(0o640)
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', self.source)
        after = self.w.observe(self.source.with_name('photo 雪.JPG'))
        self.assertEqual(self.w.observe(self.source), before)
        self.assertNotEqual(after.inode, before.inode)
        self.assertEqual((after.sha256, after.mode, after.mtime_ns), (before.sha256, before.mode, before.mtime_ns))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.clean()

    def test_cross_device_branch_copies_validates_then_removes_source(self):
        self.real()
        trace = self.w.control / 'cross_trace.jsonl'
        self._hook_file_copy(
            f"_TRACE = Path({str(trace)!r})\n"
            "def _mark(name):\n"
            "    with _TRACE.open('a') as f: f.write(name + '\\n')\n"
            "_orig_stage = _fc.stage_verified_copy\n"
            "_orig_pub = _fc.publish_reviewed_copy\n"
            "_orig_move = _fc.move_reviewed_original\n"
            "def stage_verified_copy(*args, **kwargs):\n"
            "    _mark('stage')\n"
            "    return _orig_stage(*args, **kwargs)\n"
            "def publish_reviewed_copy(*args, **kwargs):\n"
            "    res = _orig_pub(*args, **kwargs)\n"
            "    _mark('publish')\n"
            "    return res\n"
            "def move_reviewed_original(entry):\n"
            "    orig_fstat = os.fstat\n"
            "    orig_unlink = os.unlink\n"
            "    def _unlink(name, *args, **kwargs):\n"
            f"        if name == {self.source.name!r}:\n"
            "            _mark('unlink')\n"
            "        return orig_unlink(name, *args, **kwargs)\n"
            "    os.fstat = _make_cross_dev_fstat(orig_fstat); os.unlink = _unlink\n"
            "    try:\n"
            "        return _orig_move(entry)\n"
            "    finally:\n"
            "        os.fstat = orig_fstat; os.unlink = orig_unlink\n"
            "_fc.stage_verified_copy = stage_verified_copy\n"
            "_fc.publish_reviewed_copy = publish_reviewed_copy\n"
            "_fc.move_reviewed_original = move_reviewed_original\n"
        )
        destination = self.w.path('out')
        destination.mkdir()
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', '--output-dir', destination, self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = destination / 'photo 雪.JPG'
        after = self.w.observe(output)
        self.assertEqual((after.sha256, after.mode, after.mtime_ns), (before.sha256, before.mode, before.mtime_ns), result.stderr)
        self.assertNotEqual(after.inode, before.inode)
        self.assertFalse(self.source.exists())
        steps = trace.read_text().splitlines()
        self.assertIn('stage', steps)
        self.assertIn('publish', steps)
        self.assertIn('unlink', steps)
        self.assertLess(steps.index('stage'), steps.index('publish'))
        self.assertLess(steps.index('publish'), steps.index('unlink'))
        self.assertFalse(any(c['tool'] == 'mv' for c in result.calls))
        self.clean()

    def test_source_unlink_failure_retains_both_names_and_reports_destination(self):
        self.real()
        self._hook_file_copy(
            "_orig_move = _fc.move_reviewed_original\n"
            "def move_reviewed_original(entry):\n"
            "    orig_fstat = os.fstat\n"
            "    orig_unlink = os.unlink\n"
            "    def _unlink(name, *args, **kwargs):\n"
            f"        if name == {self.source.name!r}:\n"
            "            raise PermissionError(errno.EACCES, 'simulated unlink failure')\n"
            "        return orig_unlink(name, *args, **kwargs)\n"
            "    os.fstat = _make_cross_dev_fstat(orig_fstat); os.unlink = _unlink\n"
            "    try:\n"
            "        return _orig_move(entry)\n"
            "    finally:\n"
            "        os.fstat = orig_fstat; os.unlink = orig_unlink\n"
            "_fc.move_reviewed_original = move_reviewed_original\n"
        )
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', self.source)
        self.assertNotEqual(result.returncode, 0)
        destination = self.source.with_name('photo 雪.JPG')
        self.assertEqual(self.w.observe(self.source), before)
        self.assertEqual(destination.read_bytes(), self.source.read_bytes())
        reports = self.completions()
        self.assertTrue(reports, result.stderr)
        self.assertIn(str(destination), reports[-1]['retained'])
        self.clean()

    def test_cross_device_unlink_failure_retains_original_and_copy(self):
        self.test_source_unlink_failure_retains_both_names_and_reports_destination()

    def test_publication_race_never_replaces_newly_occupied_destination(self):
        self.real()
        dest = self.source.with_name('photo 雪.JPG')
        self._hook_process(
            "_orig_rename = _pr.rename_no_replace\n"
            "def rename_no_replace(source_fd, source_name, parent_fd, target, *args, **kwargs):\n"
            f"    if str(target) == {str(dest)!r}:\n"
            "        Path(target).write_bytes(b'unselected concurrent entry')\n"
            "    return _orig_rename(source_fd, source_name, parent_fd, target, *args, **kwargs)\n"
            "_pr.rename_no_replace = rename_no_replace\n"
        )
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', self.source)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.w.observe(self.source), before)
        self.assertEqual(dest.read_bytes(), b'unselected concurrent entry')
        reports = self.completions()
        self.assertTrue(reports and reports[-1]['failed'] == 1, reports)
        self.clean()

    def test_copy_publication_failure_preserves_source_and_existing_entry(self):
        self.real()
        self.w.env['KIM_POLICY'] = 'create'
        dest = self.source.with_name('photo 雪.JPG')
        self._hook_process(
            "_orig_link = os.link\n"
            "def _race_link(src, dst, *args, **kwargs):\n"
            "    if kwargs.get('dst_dir_fd') is not None:\n"
            f"        Path({str(dest)!r}).write_bytes(b'occupied after planning')\n"
            "    return _orig_link(src, dst, *args, **kwargs)\n"
            "os.link = _race_link\n"
        )
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', self.source)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.w.observe(self.source), before)
        self.assertEqual(dest.read_bytes(), b'occupied after planning')
        self.clean()

    def test_partial_copy_failure_cleans_only_owned_stage(self):
        self.real()
        self.w.env['KIM_POLICY'] = 'create'
        self._hook_file_copy(
            "def stage_verified_copy(source, destination, expected):\n"
            "    Path(destination).write_bytes(b'partial')\n"
            "    Path(destination).unlink()\n"
            "    raise OSError(errno.EIO, 'simulated partial copy failure')\n"
            "_fc.stage_verified_copy = stage_verified_copy\n"
        )
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', self.source)
        self.assertNotEqual(result.returncode, 0)
        self.failed(result, {self.source: before})

    def test_zero_exit_changed_copy_is_not_published(self):
        self.real()
        self.w.env['KIM_POLICY'] = 'create'
        self._hook_file_copy(
            "_orig_stage = _fc.stage_verified_copy\n"
            "def stage_verified_copy(source, destination, expected):\n"
            "    _orig_stage(source, destination, expected)\n"
            "    Path(destination).write_bytes(b'wrong bytes')\n"
            "    raise ValueError('Staged copy verification failed')\n"
            "_fc.stage_verified_copy = stage_verified_copy\n"
        )
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', self.source)
        self.assertNotEqual(result.returncode, 0)
        self.failed(result, {self.source: before})

    def test_timestamp_failure_does_not_publish(self):
        self.real()
        self.w.env['KIM_POLICY'] = 'create'
        self._hook_file_copy(
            "_orig_utime = os.utime\n"
            "def _fail_utime(*args, **kwargs):\n"
            "    raise PermissionError(errno.EPERM, 'simulated utime failure')\n"
            "os.utime = _fail_utime\n"
        )
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', self.source)
        self.assertNotEqual(result.returncode, 0)
        self.failed(result, {self.source: before})

    def test_mixed_directories_relative_paths_leading_dashes_and_unicode(self):
        second = self.w.jpeg('other/-SECOND 雪.JPG')
        before = {p: self.w.observe(p) for p in (self.source, second)}
        self.real()
        result = self.w.dispatch('rename', 'lowercase', 'input/PHOTO 雪.JPG', 'other/-SECOND 雪.JPG')
        for source, name in ((self.source, 'photo 雪.JPG'), (second, '-second 雪.JPG')):
            self.assertEqual(self.w.observe(source.with_name(name)), before[source], result.stderr)
            self.assertFalse(source.exists())
        self.clean()

    def test_duplicate_basename_create_to_selected_directory_is_numbered(self):
        self.real()
        self.w.env['KIM_POLICY'] = 'create'
        second = self.w.png('other/PHOTO 雪.JPG')
        destination = self.w.path('out')
        destination.mkdir()
        before = {p: self.w.observe(p) for p in (self.source, second)}
        result = self.w.dispatch('rename', 'lowercase', '--output-dir', destination, self.source, second)
        self.assertEqual((destination / 'photo 雪.JPG').read_bytes(), self.source.read_bytes(), result.stderr)
        self.assertEqual((destination / 'photo 雪_1.JPG').read_bytes(), second.read_bytes())
        for path, state in before.items():
            self.assertEqual(self.w.observe(path), state)
        self.clean()

    def test_duplicate_move_targets_abort_complete_batch(self):
        second = self.w.png('other/PHOTO 雪.JPG')
        destination = self.w.path('out')
        destination.mkdir()
        before = {p: self.w.observe(p) for p in (self.source, second)}
        result = self.w.dispatch('rename', 'lowercase', '--output-dir', destination, self.source, second)
        self.assertNotEqual(result.returncode, 0)
        self.failed(result, before)

    def test_existing_selected_source_target_chain_is_rejected(self):
        second = self.w.png('input/photo 雪.JPG')
        before = {p: self.w.observe(p) for p in (self.source, second)}
        result = self.w.dispatch('rename', 'lowercase', self.source, second)
        self.assertNotEqual(result.returncode, 0)
        self.failed(result, before)

    def test_hardlink_symlink_and_duplicate_selection_abort(self):
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', self.source, self.source)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.criticals(), 'Expected critical error dialog for duplicate selection')
        self.failed(result, {self.source: before})

        alias = self.w.path('input/alias.JPG')
        alias.symlink_to(self.source.name)
        before_all = {p: self.w.observe(p) for p in (self.source, alias)}
        result = self.w.dispatch('rename', 'lowercase', alias)
        self.assertNotEqual(result.returncode, 0)
        self.failed(result, before_all)

        alias.unlink()
        os.link(self.source, alias)
        before_all = {p: self.w.observe(p) for p in (self.source, alias)}
        result = self.w.dispatch('rename', 'lowercase', self.source)
        self.assertNotEqual(result.returncode, 0)
        self.failed(result, before_all)

    def test_newline_in_selection_aborts_before_changing_any_file(self):
        second = self.w.jpeg('other/LINE\nBREAK.JPG')
        before = {p: self.w.observe(p) for p in (self.source, second)}
        result = self.w.dispatch('rename', 'lowercase', self.source, second)
        self.assertNotEqual(result.returncode, 0)
        self.failed(result, before)

    def test_path_injection_from_dialog_is_rejected(self):
        before = self.w.observe(self.source)
        self.w.script_input_dialogs(['../escape/'])
        result = self.w.dispatch('rename', 'addprefix', self.source)
        self.assertNotEqual(result.returncode, 0)
        self.failed(result, {self.source: before})

    def test_destination_symlink_parent_resolves_safely(self):
        self.real()
        out = self.w.path('out')
        out.mkdir()
        link = self.w.path('linked output')
        link.symlink_to(out, target_is_directory=True)
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', '--output-dir', link, self.source)
        self.assertEqual(self.w.observe(out / 'photo 雪.JPG'), before, result.stderr)
        self.clean()

    def test_sequential_skips_occupied_numbers_and_preserves_existing_files(self):
        occupied = self.w.jpeg('input/wallpaper_001.JPG')
        dangling = self.w.path('input/wallpaper_002.JPG')
        dangling.symlink_to('missing')
        before = {p: self.w.observe(p) for p in (occupied, dangling)}
        self.w.script_input_dialogs(['wallpaper_', '1', '3'])
        result = self.w.dispatch('rename', 'sequential', '--output-dir', self.source.parent, self.source)
        self.assertTrue(self.source.with_name('wallpaper_003.JPG').is_file(), result.stderr)
        for path, state in before.items():
            self.assertEqual(self.w.observe(path), state)
        self.clean()

    def test_interactive_numbering_and_directory_chooser(self):
        out_dir = self.w.path('out')
        out_dir.mkdir()
        before = self.w.observe(self.source)
        self.w.use_headless_image_reviews()
        (self.w.control / 'kim_preview.py').write_text(
            "from PySide6.QtWidgets import QDialog\n"
            "from kim_preview_real import *\n"
            "import kim_preview_real as _real\n"
            "from _test_qt_driver import drive_dialog, find_action_button\n"
            "_orig_confirm = _real.confirm_frozen_review\n"
            "def confirm_frozen_review(parent, plan, action, revalidate):\n"
            "    orig_exec = QDialog.exec\n"
            "    def _exec(dlg):\n"
            "        btn_ref = {'btn': None}\n"
            "        def _ready():\n"
            "            btn = find_action_button(dlg, ('apply changes', 'apply'))\n"
            "            btn_ref['btn'] = btn\n"
            "            return btn is not None and btn.isEnabled()\n"
            "        def _approve():\n"
            "            btn = btn_ref['btn']\n"
            "            if btn is not None and btn.isEnabled():\n"
            "                btn.click()\n"
            "            if dlg.isVisible():\n"
            "                dlg.reject()\n"
            "        return drive_dialog(\n"
            "            dlg, lambda: orig_exec(dlg),\n"
            "            label=f'FrozenReview ({dlg.windowTitle()})',\n"
            "            ready=_ready,\n"
            "            on_ready=_approve,\n"
            "        )\n"
            "    QDialog.exec = _exec\n"
            "    try:\n"
            "        return _orig_confirm(parent, plan, action, revalidate)\n"
            "    finally:\n"
            "        QDialog.exec = orig_exec\n"
            "_real.confirm_frozen_review = confirm_frozen_review\n",
            encoding='utf-8',
        )
        (self.w.control / 'kim_action_dialog.py').write_text(
            "from kim_action_dialog_real import *\n"
            "import kim_action_dialog_real as _ui\n"
            "from _test_qt_driver import drive_dialog\n"
            "_orig_exec = _ui.ActionDialog.exec\n"
            "def _exec(self):\n"
            "    if self.kind == 'rename':\n"
            "        self.rename_create.setChecked(True)\n"
            "        idx = self.fields['method'].findData('sequential')\n"
            "        self.fields['method'].setCurrentIndex(idx)\n"
            "        self.fields['value'].setText('wallpaper_')\n"
            "        self.fields['start'].setValue(1)\n"
            "        self.fields['padding'].setValue(3)\n"
            f"        self.fields['directory'].setText({str(out_dir)!r})\n"
            "        self.rename_destination.submit()\n"
            "    state = {'destination_checked': False}\n"
            "    def _ready():\n"
            "        return (\n"
            "            not getattr(self, 'rename_pending', False)\n"
            "            and not self.timer.isActive()\n"
            "            and self.rename_approved is not None\n"
            "            and self.apply.isEnabled()\n"
            "        )\n"
            "    def _approve():\n"
            "        if not state['destination_checked']:\n"
            f"            assert self.rename_destination.directory == {str(out_dir)!r}\n"
            "            state['destination_checked'] = True\n"
            "            self.rename_destination.controls.beside.click()\n"
            "            return False\n"
            "        assert self.rename_destination.directory == ''\n"
            "        assert not self.rename_destination.dirty\n"
            "        assert self.fields['directory'].text() == ''\n"
            "        self.apply.click()\n"
            "        return True\n"
            "    return drive_dialog(\n"
            "        self, lambda: _orig_exec(self),\n"
            "        label=f'ActionDialog ({self.windowTitle()})',\n"
            "        ready=_ready,\n"
            "        on_ready=_approve,\n"
            "    )\n"
            "_ui.ActionDialog.exec = _exec\n",
            encoding='utf-8',
        )
        result = self.w.dispatch('rename', 'interactive', self.source)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(self.source.with_name('wallpaper_001.JPG').is_file(), result.stderr)
        self.assertFalse(self.w.path('out/wallpaper_001.JPG').exists())
        self.assertEqual(before, self.w.observe(self.source))
        self.clean()

    def test_literal_replacement_keeps_pattern_characters_and_ampersands_literal(self):
        source = self.w.jpeg('input/A[1]&.JPG')
        self.w.script_input_dialogs(['[1]&', '&x'])
        result = self.w.dispatch('rename', 'overwrite', source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(source.with_name('A&x.JPG').is_file(), result.stderr)
        self.assertFalse(source.exists())
        self.clean()

    def test_actual_cross_filesystem_move_preserves_bytes_attributes_and_timestamps(self):
        self.real()
        destination = self.cross_destination()
        self.assertNotEqual(destination.stat().st_dev, self.source.stat().st_dev)
        self.source.chmod(0o640)
        os.utime(self.source, ns=(1600000000000000000, 1600000001123456789))
        os.setxattr(self.source, b'user.kimng', b'cross-device fixture')
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', '--output-dir', destination, self.source)
        output = destination / 'photo 雪.JPG'
        after = self.w.observe(output)
        self.assertEqual((after.sha256, after.mode, after.mtime_ns), (before.sha256, before.mode, before.mtime_ns), result.stderr)
        self.assertEqual(os.getxattr(output, b'user.kimng'), b'cross-device fixture')
        self.assertFalse(self.source.exists())
        self.assertFalse(list(destination.glob('.kimng-stage.*')))
        self.clean()

    def test_actual_cross_filesystem_unlink_failure_retains_both(self):
        self.real()
        destination = self.cross_destination()
        self.assertNotEqual(destination.stat().st_dev, self.source.stat().st_dev)
        self._hook_file_copy(
            "_orig_move = _fc.move_reviewed_original\n"
            "def move_reviewed_original(entry):\n"
            "    orig_unlink = os.unlink\n"
            "    def _unlink(name, *args, **kwargs):\n"
            f"        if name == {self.source.name!r}:\n"
            "            raise PermissionError(errno.EACCES, 'simulated cross-FS unlink failure')\n"
            "        return orig_unlink(name, *args, **kwargs)\n"
            "    os.unlink = _unlink\n"
            "    try:\n"
            "        return _orig_move(entry)\n"
            "    finally:\n"
            "        os.unlink = orig_unlink\n"
            "_fc.move_reviewed_original = move_reviewed_original\n"
        )
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', '--output-dir', destination, self.source)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.w.observe(self.source), before)
        self.assertEqual((destination / 'photo 雪.JPG').read_bytes(), self.source.read_bytes(), result.stderr)
        reports = self.completions()
        self.assertTrue(reports and str(destination / 'photo 雪.JPG') in reports[-1]['retained'], reports)
        self.assertFalse(list(destination.glob('.kimng-stage.*')))
        self.clean()

    def test_real_exif_date_collisions_and_mixed_directory_sources(self):
        self.real()
        second = self.w.jpeg('other/SECOND.JPG')
        for source in (self.source, second):
            subprocess.run([shutil.which('exiftool'), '-overwrite_original',
                            '-DateTimeOriginal=2020:03:14 15:09:26', str(source)],
                           check=True, capture_output=True)
        before = {p: self.w.observe(p) for p in (self.source, second)}
        destination = self.w.path('out')
        destination.mkdir()
        occupied = self.w.path('out/20200314_150926.JPG')
        occupied.write_bytes(b'keep')
        self.w.script_input_dialogs([0])
        result = self.w.dispatch('rename', 'exifdate', '--output-dir', destination, self.source, second)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(occupied.read_bytes(), b'keep')
        for source, index in ((self.source, 1), (second, 2)):
            self.assertFalse(source.exists())
            self.assertEqual(self.w.observe(destination / f'20200314_150926_{index}.JPG'), before[source], result.stderr)
        self.clean()

    def test_missing_date_preflight_refuses_batch_until_another_method_is_chosen(self):
        self.real()
        dated = self.w.jpeg('other/DATED.JPG')
        subprocess.run([shutil.which('exiftool'), '-overwrite_original',
                        '-CreateDate=2021:04:05 06:07:08', str(dated)],
                       check=True, capture_output=True)
        before = {p: self.w.observe(p) for p in (self.source, dated)}
        self.w.script_input_dialogs([0])
        # Override PreviewDialog wrapper to decline proceeding with excluded undated files.
        self.w.install_module_hook(
            'kim_preview',
            "from PySide6.QtWidgets import QDialog\n"
            "from kim_preview_real import *\n"
            "import kim_preview_real as _real\n"
            "_orig_qt = _real.qt_classes\n"
            "def qt_classes():\n"
            "    a, b, c = _orig_qt()\n"
            "    c.exec = lambda self: QDialog.Rejected\n"
            "    return a, b, c\n"
            "_real.qt_classes = qt_classes\n",
        )
        result = self.w.dispatch('rename', 'exifdate', self.source, dated)
        self.assertNotEqual(result.returncode, 0)
        for path, state in before.items():
            self.assertEqual(self.w.observe(path), state)
        self.clean()

    def test_invalid_destination_is_reported_without_fallback(self):
        before = self.w.observe(self.source)
        result = self.w.dispatch('rename', 'lowercase', '--output-dir', self.w.path('missing'), self.source)
        self.assertNotEqual(result.returncode, 0)
        self.failed(result, {self.source: before})
        self.assertTrue(self.criticals(), 'Expected critical error dialog for invalid destination')


def mode_case(mode, name, dialogs, expected):
    def test(self):
        source = self.w.jpeg('other/' + name)
        self.real()
        if dialogs:
            self.w.script_input_dialogs(dialogs)
        before = self.w.observe(source)
        result = self.w.dispatch('rename', mode, source)
        if expected == name:
            self.assertEqual(result.returncode, 130, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(source.exists())
        self.assertEqual(self.w.observe(source.with_name(expected)), before, result.stderr)
        self.clean()
    return test


for mode, name, dialogs, expected in (
    ('uppercase', 'photo 雪.jpg', [], 'PHOTO 雪.jpg'),
    ('lowercase', ' .PHOTO 名.JPG', [], ' .photo 名.JPG'),
    ('spacestodash', 'One Two.png', [], 'One-Two.png'),
    ('dashestospace', 'One-Two.png', [], 'One Two.png'),
    ('addprefix', 'name.PNG', ['pre_'], 'pre_name.PNG'),
    ('addsuffix', 'name.PNG', ['_post'], 'name_post.PNG'),
    ('overwrite', 'old-old.PNG', ['old', 'new'], 'new-new.PNG'),
    ('lowercase', '.HIDDEN', [], '.hidden'),
    ('lowercase', 'PHOTO', [], 'photo'),
    ('lowercase', 'photo.JPG', [], 'photo.JPG'),
):
    safe_name = name.replace(' ', '_').replace('.', '_')
    setattr(RenameTests, 'test_mode_' + mode + '_' + safe_name, mode_case(mode, name, dialogs, expected))


def date_case(preset, expected):
    def test(self):
        self.real()
        subprocess.run([shutil.which('exiftool'), '-overwrite_original',
                        '-DateTimeOriginal=2020:03:14 15:09:26', str(self.source)],
                       check=True, capture_output=True)
        before = self.w.observe(self.source)
        self.w.script_input_dialogs([preset - 1])
        result = self.w.dispatch('rename', 'exifdate', self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.w.observe(self.source.with_name(expected + '.JPG')), before, result.stderr)
        self.assertFalse(self.source.exists())
        self.clean()
    return test


for preset, expected in ((1, '20200314_150926'), (2, '2020-03-14_15-09-26'),
                         (3, '2020-14-03_15-09-26'), (4, 'IMG-20200314_150926')):
    setattr(RenameTests, 'test_real_date_format_' + str(preset), date_case(preset, expected))


def interruption_case(mode, phase, state):
    def test(self):
        self.real()
        self.w.set_policy_for_test(mode)
        second = self.w.jpeg('other/SECOND.JPG')
        before = {p: self.w.observe(p) for p in (self.source, second)}
        if phase == 'before':
            self._hook_file_copy(
                "_orig_exec = _fc.execute_reviewed_copies\n"
                "def execute_reviewed_copies(plan, *, cancelled=lambda: False, **kwargs):\n"
                "    return _orig_exec(plan, cancelled=lambda: True, **kwargs)\n"
                "_fc.execute_reviewed_copies = execute_reviewed_copies\n"
            )
        elif phase == 'publication':
            self._hook_file_copy(
                "_orig_exec = _fc.execute_reviewed_copies\n"
                "def execute_reviewed_copies(plan, *, cancelled=lambda: False, **kwargs):\n"
                "    calls = [0]\n"
                "    def _cancel():\n"
                "        calls[0] += 1\n"
                "        return calls[0] >= 2\n"
                "    return _orig_exec(plan, cancelled=_cancel, **kwargs)\n"
                "_fc.execute_reviewed_copies = execute_reviewed_copies\n"
            )
        elif phase == 'copy':
            self._hook_file_copy(
                "def stage_verified_copy(source, destination, expected):\n"
                "    Path(destination).write_bytes(b'partial')\n"
                "    Path(destination).unlink()\n"
                f"    raise RuntimeError('interrupted during copy: {state}')\n"
                "_fc.stage_verified_copy = stage_verified_copy\n"
                "_orig_exec = _fc.execute_reviewed_copies\n"
                "def execute_reviewed_copies(plan, *, cancelled=lambda: False, **kwargs):\n"
                "    flag = {'stop': False}\n"
                "    orig_stage = _fc.stage_verified_copy\n"
                "    def _stage(*a, **kw):\n"
                "        flag['stop'] = True\n"
                "        return orig_stage(*a, **kw)\n"
                "    _fc.stage_verified_copy = _stage\n"
                "    return _orig_exec(plan, cancelled=lambda: flag['stop'], **kwargs)\n"
                "_fc.execute_reviewed_copies = execute_reviewed_copies\n"
            )
        else:
            self._hook_file_copy(
                "_orig_exec = _fc.execute_reviewed_copies\n"
                "def execute_reviewed_copies(plan, *, cancelled=lambda: False, **kwargs):\n"
                "    flag = {'stop': False}\n"
                "    orig_utime = os.utime\n"
                "    def _utime(*a, **kw):\n"
                "        flag['stop'] = True\n"
                "        raise RuntimeError('interrupted during metadata')\n"
                "    os.utime = _utime\n"
                "    try:\n"
                "        return _orig_exec(plan, cancelled=lambda: flag['stop'], **kwargs)\n"
                "    finally:\n"
                "        os.utime = orig_utime\n"
                "_fc.execute_reviewed_copies = execute_reviewed_copies\n"
            )
        result = self.w.dispatch('rename', 'lowercase', self.source, second)
        self.assertNotEqual(result.returncode, 0)
        self.failed(result, before)
        self.assertNotIn('could not close owned progress', result.stderr)
    return test


for mode, phase, state in (
    ('overwrite', 'before', 'cancelled'), ('create', 'before', 'gone'),
    ('create', 'copy', 'gone'), ('create', 'metadata', 'cancelled'),
    ('overwrite', 'publication', 'gone'), ('create', 'publication', 'query_failed'),
    ('overwrite', 'publication', 'owner_failed'), ('create', 'publication', 'malformed'),
):
    setattr(RenameTests, 'test_interruption_' + '_'.join((mode, phase, state)), interruption_case(mode, phase, state))


def test_actual_cross_filesystem_move_keeps_original_access_time(self):
    self.real()
    destination = self.cross_destination()
    access = 1500000000123456789
    modified = 1600000000123456789
    os.utime(self.source, ns=(access, modified))
    result = subprocess.run([str(self.w.dispatcher), 'rename', 'lowercase', '--output-dir',
                             str(destination), str(self.source)], cwd=self.w.root, env=self.w.env,
                            capture_output=True, text=True, timeout=10)
    self.assertEqual(result.returncode, 0, result.stderr)
    info = (destination / 'photo 雪.JPG').stat()
    self.assertEqual(info.st_atime_ns, access)
    self.assertEqual(info.st_mtime_ns, modified)
    self.assertFalse(self.source.exists())
    self.assertFalse(list(destination.glob('.kimng-stage.*')))
    self.clean()


RenameTests.test_actual_cross_filesystem_move_keeps_original_access_time = test_actual_cross_filesystem_move_keeps_original_access_time


def test_stage_allocation_failure_preserves_source(self):
    self.w.env['KIM_POLICY'] = 'create'
    self._hook_process(
        "import contextlib\n"
        "@contextlib.contextmanager\n"
        "def private_stage_workspace(*args, **kwargs):\n"
        "    raise OSError(errno.ENOSPC, 'simulated stage allocation failure')\n"
        "    yield\n"
        "_pr.private_stage_workspace = private_stage_workspace\n"
    )
    before = self.w.observe(self.source)
    result = self.w.dispatch('rename', 'lowercase', self.source)
    self.assertNotEqual(result.returncode, 0)
    self.failed(result, {self.source: before})


RenameTests.test_stage_allocation_failure_preserves_source = test_stage_allocation_failure_preserves_source


def test_source_change_after_preflight_is_not_moved(self):
    self._hook_file_copy(
        "_orig_move = _fc.move_reviewed_original\n"
        "def move_reviewed_original(entry):\n"
        f"    Path({str(self.source)!r}).write_bytes(b'external source update')\n"
        "    return _orig_move(entry)\n"
        "_fc.move_reviewed_original = move_reviewed_original\n"
    )
    result = self.w.dispatch('rename', 'lowercase', self.source)
    self.assertNotEqual(result.returncode, 0)
    self.assertEqual(self.source.read_bytes(), b'external source update')
    self.assertFalse(self.source.with_name('photo 雪.JPG').exists())
    self.clean()


RenameTests.test_source_change_after_preflight_is_not_moved = test_source_change_after_preflight_is_not_moved


def test_source_replaced_after_publication_is_not_removed(self):
    self.real()
    self._hook_file_copy(
        "_orig_move = _fc.move_reviewed_original\n"
        "_orig_pub = _fc.publish_reviewed_copy\n"
        "def move_reviewed_original(entry):\n"
        "    orig_fstat = os.fstat\n"
        "    def _pub(e):\n"
        "        res = _orig_pub(e)\n"
        f"        Path({str(self.source)!r}).write_bytes(b'replacement source entry')\n"
        "        return res\n"
        "    os.fstat = _make_cross_dev_fstat(orig_fstat)\n"
        "    _fc.publish_reviewed_copy = _pub\n"
        "    try:\n"
        "        return _orig_move(entry)\n"
        "    finally:\n"
        "        os.fstat = orig_fstat\n"
        "        _fc.publish_reviewed_copy = _orig_pub\n"
        "_fc.move_reviewed_original = move_reviewed_original\n"
    )
    original_bytes = self.source.read_bytes()
    result = self.w.dispatch('rename', 'lowercase', self.source)
    self.assertNotEqual(result.returncode, 0)
    self.assertEqual(self.source.read_bytes(), b'replacement source entry')
    dest = self.source.with_name('photo 雪.JPG')
    self.assertEqual(dest.read_bytes(), original_bytes)
    reports = self.completions()
    self.assertTrue(reports and str(dest) in reports[-1]['retained'], reports)
    self.clean()


RenameTests.test_source_replaced_after_publication_is_not_removed = test_source_replaced_after_publication_is_not_removed


def test_cancellation_after_publication_retains_both_and_stops_batch(self):
    self.real()
    second = self.w.jpeg('other/SECOND.JPG')
    before = {p: self.w.observe(p) for p in (self.source, second)}
    self._hook_file_copy(
        "_orig_exec = _fc.execute_reviewed_copies\n"
        "_orig_move = _fc.move_reviewed_original\n"
        "_orig_pub = _fc.publish_reviewed_copy\n"
        "def execute_reviewed_copies(plan, *, cancelled=lambda: False, **kwargs):\n"
        "    from kim_process import inspection_context\n"
        "    flag = {'stop': False}\n"
        "    def _move(entry):\n"
        "        orig_fstat = os.fstat\n"
        "        def _pub(e):\n"
        "            res = _orig_pub(e)\n"
        "            flag['stop'] = True\n"
        "            return res\n"
        "        os.fstat = _make_cross_dev_fstat(orig_fstat)\n"
        "        _fc.publish_reviewed_copy = _pub\n"
        "        try:\n"
        "            return _orig_move(entry)\n"
        "        finally:\n"
        "            os.fstat = orig_fstat\n"
        "            _fc.publish_reviewed_copy = _orig_pub\n"
        "    _fc.move_reviewed_original = _move\n"
        "    try:\n"
        "        with inspection_context(cancelled=lambda: flag['stop']):\n"
        "            return _orig_exec(plan, cancelled=lambda: flag['stop'], **kwargs)\n"
        "    finally:\n"
        "        _fc.move_reviewed_original = _orig_move\n"
        "_fc.execute_reviewed_copies = execute_reviewed_copies\n"
    )
    result = self.w.dispatch('rename', 'lowercase', self.source, second)
    self.assertNotEqual(result.returncode, 0)
    for path, state in before.items():
        self.assertEqual(self.w.observe(path), state)
    dest = self.source.with_name('photo 雪.JPG')
    self.assertEqual(dest.read_bytes(), self.source.read_bytes())
    self.assertFalse(second.with_name('second.JPG').exists())
    reports = self.completions()
    self.assertTrue(reports and reports[-1]['stopped'], reports)
    self.assertIn(str(dest), reports[-1]['retained'])
    self.clean()


RenameTests.test_cancellation_after_publication_retains_both_and_stops_batch = test_cancellation_after_publication_retains_both_and_stops_batch


def test_cancellation_between_items_keeps_completed_move(self):
    self.real()
    second = self.w.jpeg('other/SECOND.JPG')
    before = self.w.observe(second)
    self._hook_file_copy(
        "_orig_exec = _fc.execute_reviewed_copies\n"
        "def execute_reviewed_copies(plan, *, cancelled=lambda: False, completed=lambda *_: None, **kwargs):\n"
        "    flag = {'stop': False}\n"
        "    def _done(row):\n"
        "        flag['stop'] = True\n"
        "        completed(row)\n"
        "    return _orig_exec(plan, cancelled=lambda: flag['stop'], completed=_done, **kwargs)\n"
        "_fc.execute_reviewed_copies = execute_reviewed_copies\n"
    )
    result = self.w.dispatch('rename', 'lowercase', self.source, second)
    self.assertNotEqual(result.returncode, 0)
    self.assertFalse(self.source.exists())
    self.assertTrue(self.source.with_name('photo 雪.JPG').is_file())
    self.assertEqual(self.w.observe(second), before)
    self.assertFalse(second.with_name('second.JPG').exists())
    reports = self.completions()
    self.assertTrue(reports and reports[-1]['succeeded'] == 1 and reports[-1]['stopped'], reports)
    self.clean()


RenameTests.test_cancellation_between_items_keeps_completed_move = test_cancellation_between_items_keeps_completed_move


def test_failed_move_does_not_undo_completed_items_or_block_later_items(self):
    self.real()
    second = self.w.jpeg('other/SECOND.JPG')
    self._hook_process(
        "_orig_rename = _pr.rename_no_replace\n"
        "def rename_no_replace(source_fd, source_name, parent_fd, target, *args, **kwargs):\n"
        f"    if source_name == {self.source.name!r}:\n"
        "        raise OSError(errno.EIO, 'simulated move failure')\n"
        "    return _orig_rename(source_fd, source_name, parent_fd, target, *args, **kwargs)\n"
        "_pr.rename_no_replace = rename_no_replace\n"
    )
    before = self.w.observe(self.source)
    result = self.w.dispatch('rename', 'lowercase', self.source, second)
    self.assertNotEqual(result.returncode, 0)
    self.assertEqual(self.w.observe(self.source), before)
    self.assertFalse(second.exists())
    self.assertTrue(second.with_name('second.JPG').is_file())
    reports = self.completions()
    self.assertTrue(reports and reports[-1]['succeeded'] == 1 and reports[-1]['failed'] == 1, reports)
    self.clean()


RenameTests.test_failed_move_does_not_undo_completed_items_or_block_later_items = test_failed_move_does_not_undo_completed_items_or_block_later_items


def test_symlinked_parent_with_trailing_newline_is_rejected_without_path_confusion(self):
    physical = self.w.path('physical\n')
    physical.mkdir()
    selected = physical / 'PHOTO.JPG'
    selected.write_bytes(b'selected data')
    other = self.w.path('physical')
    other.mkdir()
    unselected = other / 'PHOTO.JPG'
    unselected.write_bytes(b'unselected data')
    alias = self.w.path('alias')
    alias.symlink_to(physical, target_is_directory=True)
    before = {p: self.w.observe(p) for p in (selected, unselected)}
    result = self.w.dispatch('rename', 'lowercase', alias / selected.name)
    self.assertNotEqual(result.returncode, 0)
    self.failed(result, before)


RenameTests.test_symlinked_parent_with_trailing_newline_is_rejected_without_path_confusion = test_symlinked_parent_with_trailing_newline_is_rejected_without_path_confusion
