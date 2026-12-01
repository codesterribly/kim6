"""Strict 5-attribute source-integrity regression tests for direct Recipe-based Web Export."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tests'))

from metadata_integrity import sha256_noatime


def signature(path: Path):
    info = path.stat()
    return (
        sha256_noatime(path),
        info.st_size,
        info.st_atime_ns,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def age_file(path: Path):
    os.utime(path, ns=(10**18, 15 * 10**17))


def make_fixture(path: Path, *, width=120, height=80):
    subprocess.run(
        [
            'magick',
            '-size',
            f'{width}x{height}',
            'xc:navy',
            '-fill',
            'orange',
            '-draw',
            f'rectangle {width // 2},0 {width - 1},{height - 1}',
            '-depth',
            '8',
            str(path),
        ],
        check=True,
        timeout=15,
        capture_output=True,
    )


def image_info(path: Path):
    out = subprocess.check_output(
        ['identify', '-regard-warnings', '-format', '%m|%w|%h', str(path)],
        timeout=10,
        text=True,
    )
    fmt, w, h = out.strip().split('|')
    return fmt, int(w), int(h)


@unittest.skipUnless(shutil.which('magick') and shutil.which('exiftool'), 'ImageMagick and ExifTool required')
class StandaloneWebExportSourceIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='kimng-m5b-webexport-', dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.bin_dir = self.base / 'bin'
        self.stub_dir = self.base / 'stubs'
        self.config_home = self.base / 'config'
        self.data_home = self.base / 'data'
        self.work_dir = self.base / 'work'
        for d in (self.bin_dir, self.stub_dir, self.config_home, self.data_home, self.work_dir):
            d.mkdir(parents=True)

        # Mirror kim_all with its code and data companions in the isolated runtime.
        shutil.copy2(ROOT / 'src/bin/kim_all', self.bin_dir / 'kim_all')
        (self.bin_dir / 'kim_all').chmod(0o755)
        for pattern in ('*.py', '*.tsv'):
            for companion in (ROOT / 'src/bin').glob(pattern):
                shutil.copy2(companion, self.bin_dir / companion.name)

        # Drive the actual shared review and publication pipeline.
        # Only user interaction is automated; planning, encoding,
        # verification and atomic publication remain real.
        shutil.copytree(
            ROOT / 'src/recipes',
            self.base / 'recipes',
        )

        launcher = self.bin_dir / 'kim_recipe_core.py'
        real_launcher = self.bin_dir / '_webexport_test_launcher.py'

        real_launcher.write_text(launcher.read_text())

        launcher.write_text(
            """import os
import runpy
from pathlib import Path

import sys
import importlib.util

spec = importlib.util.spec_from_file_location(
    'kim_recipe_core',
    Path(__file__).with_name(
        '_webexport_test_launcher.py'
    ),
)
core = importlib.util.module_from_spec(spec)
sys.modules['kim_recipe_core'] = core
spec.loader.exec_module(core)
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog

import kim_preview
import kim_job

real_classes = kim_preview.qt_classes

def test_classes():
    view, worker, dialog = real_classes()
    original_exec = dialog.exec

    def auto_exec(self):
        timer = QTimer(self)
        timer.setInterval(20)
        destination_reset = False

        def approve():
            nonlocal destination_reset

            if self.worker is not None:
                return

            if self.plan is None:
                if self.failure:
                    timer.stop()
                    self.reject()
                return

            if not self.apply.isEnabled():
                timer.stop()
                self.reject()
                return

            if (
                os.environ.get('KIMNG_TEST_BESIDE')
                and not destination_reset
            ):
                destination_reset = True
                self.apply_convert_destination('')
                return

            timer.stop()
            self.accept()

            if self.result() == QDialog.Accepted:
                occupied = os.environ.get(
                    'KIMNG_TEST_OCCUPY'
                )

                if occupied:
                    Path(occupied).write_bytes(
                        b'late collision'
                    )

        timer.timeout.connect(approve)
        timer.start()

        try:
            return original_exec(self)
        finally:
            timer.stop()

    dialog.exec = auto_exec
    return view, worker, dialog

kim_preview.qt_classes = test_classes

# Exercise the actual report construction, but do not
# wait for an interactive Close click in the test.
real_report = kim_job.batch_result_dialog

def auto_report(result):
    dialog = real_report(result)
    QTimer.singleShot(0, dialog.accept)
    return dialog

kim_job.batch_result_dialog = auto_report

# Inject a competing destination entry at the exact
# atomic link boundary, after successful encoding and
# verification.
original_link = os.link

def test_link(src, dst, *args, **kwargs):
    collision = os.environ.get(
        'KIMNG_TEST_COMMIT_COLLISION'
    )

    if (
        collision
        and os.fspath(dst) == Path(collision).name
        and kwargs.get('dst_dir_fd') is not None
    ):
        fd = os.open(
            dst,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
            dir_fd=kwargs['dst_dir_fd'],
        )

        with os.fdopen(fd, 'wb') as stream:
            stream.write(b'commit collision')

    return original_link(src, dst, *args, **kwargs)

os.link = test_link

raise SystemExit(core.main())
""",
            encoding='utf-8',
        )

        # Minimal non-blocking kdialog & qdbus stubs (all image tools are 100% real).
        kdialog = self.stub_dir / 'kdialog'
        kdialog.write_text(
            '#!/usr/bin/env bash\n'
            'if [ "${1:-}" = "--progressbar" ] || [[ " $* " == *" --progressbar "* ]]; then\n'
            '  echo "org.kde.kdialog-test /ProgressDialog"\n'
            'fi\n'
            'exit 0\n',
            encoding='utf-8',
        )
        kdialog.chmod(0o755)
        for qname in ('qdbus', 'qdbus6'):
            qstub = self.stub_dir / qname
            qstub.write_text(
                '#!/usr/bin/env bash\n'
                'if [[ " $* " == *" wasCancelled "* ]]; then echo "false"; fi\n'
                'exit 0\n',
                encoding='utf-8',
            )
            qstub.chmod(0o755)

        self.env = dict(os.environ)
        self.env['PATH'] = f'{self.stub_dir}:{os.environ.get("PATH", "")}'
        self.env['XDG_CONFIG_HOME'] = str(self.config_home)
        self.env['XDG_DATA_HOME'] = str(self.data_home)
        self.env['QT_QPA_PLATFORM'] = 'offscreen'

    def run_webexport(self, *args, extra_env=None):
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        # Invoke the same direct Recipe entry point as Dolphin.
        arguments = list(map(str, args))

        # The existing fixture helper expresses format and size
        # separately. Construct the current Recipe preset arguments.
        preset = []
        index = 0

        while index < len(arguments):
            argument = arguments[index]

            if argument == '--':
                preset.extend(arguments[index:])
                break

            if argument == '--size':
                width, height = arguments[index + 1].split('x')
                assert width == height
                preset.extend(['--web-size', width])
            elif argument == '--format':
                fmt = arguments[index + 1]
                preset.extend([
                    '--web-export',
                    'jpeg' if fmt == 'jpg' else fmt,
                ])
            elif argument == '--output-dir':
                preset.extend([
                    '--destination',
                    arguments[index + 1],
                ])
            else:
                raise AssertionError(
                    'Unexpected test preset argument: ' + argument
                )

            index += 2

        return subprocess.run(
            [
                sys.executable,
                str(self.bin_dir / 'kim_recipe_core.py'),
                *preset,
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_01_positive_control_ordinary_read_advances_atime(self):
        src = self.work_dir / 'positive.jpg'
        make_fixture(src)
        age_file(src)
        before = signature(src)
        self.assertEqual(before, signature(src))
        _ = src.read_bytes()
        after = signature(src)
        self.assertNotEqual(after[2], before[2], 'Test filesystem must advance atime on ordinary reads')
        self.assertEqual((after[0], after[1], after[3], after[4]), (before[0], before[1], before[3], before[4]))

    def test_02_standalone_webexport_preserves_all_five_attributes_and_affix(self):
        src = self.work_dir / 'fixed_src.jpg'
        make_fixture(src, width=1200, height=600)
        subprocess.run(
            ['exiftool', '-overwrite_original', '-Artist=Original Artist', '-XMP-dc:Title=Keep Untouched', str(src)],
            check=True,
            timeout=15,
            capture_output=True,
        )
        age_file(src)
        before = signature(src)
        self.assertEqual(before, signature(src))

        result = self.run_webexport(
            '--size', '640x640', '--format', 'jpg', '--', src,
            extra_env={'KIM_AFFIX_WEB': 'WACKAWACKA'},
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        after = signature(src)
        self.assertEqual(after, before, f'Source attributes changed: before={before} after={after}')

        out = src.parent / 'fixed_src_WACKAWACKA.jpg'
        self.assertTrue(out.exists(), list(src.parent.iterdir()))
        self.assertEqual(image_info(out), ('JPEG', 640, 320))
        tags = json.loads(
            subprocess.check_output(['exiftool', '-j', '-Artist', '-XMP:Title', str(out)], timeout=15)
        )[0]
        self.assertNotIn('Artist', tags)
        self.assertNotIn('Title', tags)

    def test_03_standalone_webexport_formats_png_webp_tiff_gif_and_psd(self):
        for ext in ('png', 'webp', 'tiff', 'gif', 'psd'):
            with self.subTest(ext=ext):
                src = self.work_dir / f'sample_{ext}.{ext}'
                make_fixture(src, width=960, height=720)
                age_file(src)
                before = signature(src)
                out_dir = self.work_dir / f'out_{ext}'
                out_dir.mkdir()
                result = self.run_webexport(
                    '--size', '640x640', '--format', 'jpg', '--output-dir', out_dir, '--', src,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(signature(src), before, f'{ext} source attributes changed')
                outputs = list(out_dir.iterdir())
                self.assertEqual(len(outputs), 1)
                self.assertEqual(image_info(outputs[0]), ('JPEG', 640, 480))

    def test_04_collision_numbering_preserves_occupied_and_source_integrity(self):
        src = self.work_dir / 'collide.jpg'
        make_fixture(src, width=80, height=60)
        age_file(src)
        before = signature(src)
        occupied = src.parent / 'collide_WACKAWACKA.jpg'
        occupied.write_bytes(b'sentinel-occupied')

        result = self.run_webexport(
            '--size', '640x640', '--format', 'jpg', '--', src,
            extra_env={'KIM_AFFIX_WEB': 'WACKAWACKA'},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(signature(src), before)
        self.assertEqual(occupied.read_bytes(), b'sentinel-occupied')
        self.assertTrue((src.parent / 'collide_WACKAWACKA_1.jpg').exists())

    def test_approved_name_occupied_after_review_blocks_without_renumbering(self):
        src = self.work_dir / 'late.jpg'
        make_fixture(src, width=80, height=60)
        age_file(src)
        before = signature(src)
        approved = src.with_name('late_web.jpg')

        result = self.run_webexport(
            '--size', '640x640', '--format', 'jpg', '--', src,
            extra_env={'KIMNG_TEST_OCCUPY': str(approved), 'KIM_AFFIX_WEB': 'web'},
        )
        self.assertEqual(approved.read_bytes(), b'late collision')
        self.assertEqual(signature(src), before)
        self.assertEqual(sorted(p.name for p in src.parent.iterdir()), ['late.jpg', 'late_web.jpg'])
        self.assertNotEqual(result.returncode, 0)

    def test_collision_at_atomic_commit_blocks_without_retrying_a_suffix(self):
        src = self.work_dir / 'commit.jpg'
        make_fixture(src, width=80, height=60)
        age_file(src)
        before = signature(src)
        approved = src.with_name('commit_web.jpg')
        result = self.run_webexport(
            '--size', '640x640', '--format', 'jpg', '--', src,
            extra_env={'KIMNG_TEST_COMMIT_COLLISION': str(approved), 'KIM_AFFIX_WEB': 'web'},
        )
        self.assertEqual(approved.read_bytes(), b'commit collision')
        self.assertEqual(signature(src), before)
        self.assertEqual(sorted(p.name for p in src.parent.iterdir()), ['commit.jpg', 'commit_web.jpg'])
        self.assertNotEqual(result.returncode, 0)

    def test_shared_destination_can_return_to_mixed_source_directories(self):
        first = self.work_dir / 'one' / 'same.jpg'
        second = self.work_dir / 'two' / 'same.jpg'
        shared = self.work_dir / 'shared'
        for folder in (first.parent, second.parent, shared):
            folder.mkdir()
        for source in (first, second):
            make_fixture(source, width=80, height=60)
            age_file(source)
        before = [signature(source) for source in (first, second)]
        result = self.run_webexport(
            '--output-dir', shared, '--size', '640x640', '--format', 'jpg', '--', first, second,
            extra_env={'KIMNG_TEST_BESIDE': '1', 'KIM_AFFIX_WEB': 'web'},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(shared.iterdir()), [])
        for source in (first, second):
            self.assertTrue(source.with_name('same_web.jpg').is_file())
        self.assertEqual([signature(source) for source in (first, second)], before)

    def test_05_protected_open_failure_fails_closed_without_unsafe_fallback(self):
        src = self.work_dir / 'sym_target.jpg'
        make_fixture(src, width=40, height=30)
        age_file(src)
        before = signature(src)
        link = self.work_dir / 'sym_link.jpg'
        link.symlink_to(src)

        for mode in ('is-psd', 'has-apng'):
            proc = subprocess.run(
                [sys.executable, str(ROOT / 'src/bin/kim_process.py'), mode, str(link)],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 125)
        proc = subprocess.run(
            [sys.executable, str(ROOT / 'src/bin/kim_process.py'), 'run-stdin', str(link), '--', 'cat'],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 125)
        self.assertEqual(signature(src), before)


if __name__ == '__main__':
    unittest.main()
