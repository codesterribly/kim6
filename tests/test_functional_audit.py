"""Regression checks for batch preflight, duplicate sources and metadata isolation.

Only disposable files are modified. Direct Python controllers and planners are
exercised alongside remaining Bash dispatcher helpers.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC_BIN = ROOT / "src/bin"
SOURCE = SRC_BIN / "kim_all"
ENTRYPOINT = '\nmain "$@"\n'

if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))


class FunctionalAuditTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="kimng-functional-audit-", dir="/tmp")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        script = SOURCE.read_text(encoding="utf-8")
        self.assertEqual(script.count(ENTRYPOINT), 1)
        self.library = self.root / "kim-library.sh"
        self.library.write_text(script.replace(ENTRYPOINT, "\n"), encoding="utf-8")

    def run_action(self, action, *inputs, extra='', policy='create', extra_env=None):
        harness = r'''
source "$1"
set +e
shift
KIM_POLICY="${KIM_TEST_POLICY:-create}"
KIM_NAME_AFFIX_POSITION=suffix
gettext(){ printf '%s' "$1"; }
kdialog(){ case " $* " in *--radiolist*) printf 'review\n' ;; esac; return 0; }
progress_error(){ printf 'ERROR:%s\n' "$1"; }
progress_open(){ printf 'fake'; }
progress_begin_item(){ return 0; }
progress_cancelled(){ return 1; }
progress_value(){ return 0; }
progress_close(){ return 0; }
report_finish_dialog(){ printf 'summary ok=%s fail=%s\n' "$REPORT_OK" "$REPORT_FAIL"; }
mk_workdir
'''
        result = subprocess.run(
            ["bash", "-c", harness + extra + "\n" + action + "\nexit $?\n",
             "bash", str(self.library), *map(str, inputs)],
            cwd=self.root, env={**os.environ, "KIM_TEST_POLICY": policy, **(extra_env or {})},
            capture_output=True, text=True, timeout=30,
        )
        return result

    def run_controller(self, module, *args, policy='create', extra_env=None):
        env = {
            **os.environ,
            "QT_QPA_PLATFORM": "offscreen",
            "KIM_POLICY": policy,
            "DISPLAY": "",
            "WAYLAND_DISPLAY": "",
            **(extra_env or {}),
        }
        # Drive the same controller entry point. Offscreen Qt still runs modal
        # event loops, so dismiss diagnostics and explicitly reject any review.
        driver = """
import importlib, sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
app = QApplication([])
def dismiss():
    dialog = QApplication.activeModalWidget()
    if isinstance(dialog, QMessageBox):
        print(dialog.text(), file=sys.stderr, flush=True)
        dialog.reject()
    elif isinstance(dialog, QDialog) and getattr(dialog, 'worker', None) is None:
        button = getattr(dialog, 'apply', None)
        if button is not None and button.isEnabled() and "Apply Changes" in button.text():
            print('unexpected approval available', file=sys.stderr, flush=True)
        dialog.reject()
timer = QTimer()
timer.timeout.connect(dismiss)
timer.start(100)
sys.path.insert(0, sys.argv[1])
controller = importlib.import_module(sys.argv[2])
if sys.argv[2] == "kim_date_dialog":
    controller.QApplication = lambda argv: app
sys.exit(controller.main(sys.argv[3:]))
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", driver, str(SRC_BIN), Path(module).stem, *map(str, args)],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("unexpected approval available", result.stderr)
        self.assertGreaterEqual(result.returncode, 0, result.stderr)
        return result

    def test_newline_selection_rejected_before_any_batch_progress(self):
        good = self.root / 'ordinary.jpg'
        bad = self.root / 'bad\nfilename.jpg'
        good.write_bytes(b'not a picture')
        bad.write_bytes(b'not a picture')
        invocations = (
            ("kim_compress.py", "--quality", "70", "--", good, bad),
            ("kim_convert.py", "--format", "png", "--", good, bad),
            ("kim_resize.py", "--percent", "50", "--", good, bad),
            ("kim_transform.py", "rotate", "--angle", "90", "--", good, bad),
            ("kim_transform.py", "flipflop", "flip", "--", good, bad),
            ("kim_metadata_workflow.py", "stripmeta", "--mode", "all", "--", good, bad),
            ("kim_metadata_workflow.py", "stripmeta", "--mode", "gps", "--", good, bad),
            ("kim_metadata_workflow.py", "copyright", "--creator", "Photographer", "--", good, bad),
            ("kim_date_dialog.py", "timeshift", "--offset", "+01:00:00", "--", good, bad),
        )
        for module, *args in invocations:
            with self.subTest(controller=module, args=args[:2]):
                result = self.run_controller(module, *args)
                self.assertNotEqual(result.returncode, 0, (module, result.stdout, result.stderr))
                self.assertEqual(good.read_bytes(), b'not a picture')

    def test_duplicate_preflight_policy_is_action_specific(self):
        from kim_preview import build_plan
        from kim_selection import dispatcher_arguments

        source = self.root / 'ordinary.jpg'
        other = self.root / 'other.jpg'
        source.write_bytes(b'unchanged input')
        other.write_bytes(b'distinct input')

        # The dispatcher preserves repetitions and their original positions.
        arguments = ['--', str(source), str(other), str(source)]
        status, selected = dispatcher_arguments('animate', arguments)
        self.assertEqual(status, 'ok')
        self.assertEqual(selected, arguments)

        # Rename admission requires independent physical sources. The first
        # source remains eligible, while its repeated selection is blocked.
        config = {'method': 'addprefix', 'value': 'new-'}
        plan = build_plan('rename', 'create', selected[1:], config)
        self.assertEqual([entry['status'] for entry in plan['entries']],
                         ['change', 'change', 'error'])
        self.assertIn('same source identity', plan['entries'][2]['error'])

        distinct = build_plan('rename', 'create', [str(source), str(other)], config)
        self.assertEqual([entry['status'] for entry in distinct['entries']],
                         ['change', 'change'])

        alias = self.root / 'alias.jpg'
        os.link(source, alias)
        aliased = build_plan('rename', 'create', [str(source), str(alias)], config)
        self.assertEqual([entry['status'] for entry in aliased['entries']],
                         ['error', 'error'])
        self.assertTrue(all('hard links' in entry['error']
                            for entry in aliased['entries']))
        self.assertEqual(source.read_bytes(), b'unchanged input')
        self.assertEqual(other.read_bytes(), b'distinct input')

    @unittest.skipUnless(shutil.which('magick') and shutil.which('identify'),
                         'ImageMagick 7 is required for the resize fixture')
    def test_duplicate_overwrite_percent_resize_is_rejected_without_changes(self):
        source = self.root / 'photo.png'
        subprocess.run([shutil.which('magick'), '-size', '100x100', 'xc:skyblue', str(source)],
                       check=True, capture_output=True)
        result = self.run_controller(
            'kim_resize.py', '--percent', '50', '--', source, source,
            policy='overwrite',
        )
        self.assertNotEqual(result.returncode, 0, result.stderr + result.stdout)
        output = subprocess.run([shutil.which('identify'), '-format', '%wx%h', str(source)],
                                check=True, capture_output=True, text=True).stdout
        self.assertEqual(output, '100x100')

    def test_failed_items_return_nonzero_from_image_actions(self):
        corrupt = self.root / 'corrupt.jpg'
        corrupt.write_bytes(b'not an actual image')
        invocations = (
            ("kim_compress.py", "--quality", "70", "--", corrupt),
            ("kim_convert.py", "--format", "png", "--", corrupt),
            ("kim_resize.py", "--percent", "50", "--", corrupt),
            ("kim_transform.py", "rotate", "--angle", "90", "--", corrupt),
            ("kim_transform.py", "flipflop", "flip", "--", corrupt),
            ("kim_metadata_workflow.py", "stripmeta", "--mode", "all", "--", corrupt),
        )
        for module, *args in invocations:
            with self.subTest(controller=module, args=args[:2]):
                result = self.run_controller(module, *args)
                self.assertNotEqual(result.returncode, 0, (module, result.stdout, result.stderr))
                self.assertEqual(corrupt.read_bytes(), b'not an actual image')

    @unittest.skipUnless(shutil.which('magick') and shutil.which('identify'),
                         'ImageMagick 7 is required for the mixed-batch fixture')
    def test_mixed_batch_keeps_successful_output_but_returns_failure(self):
        import kim_image_encoding as kie
        from kim_preview import base_entry, finish_entry

        corrupt = self.root / 'bad.png'
        correct = self.root / 'good.png'
        corrupt.write_bytes(b'not a picture')
        subprocess.run([shutil.which('magick'), '-size', '100x100', 'xc:skyblue',
                        str(correct)], check=True, capture_output=True)
        before = correct.read_bytes()

        bad_entry = base_entry(corrupt)
        finish_entry(bad_entry, str(self.root / 'bad_resized.png'), 'create')
        good_entry = base_entry(correct)
        finish_entry(good_entry, str(self.root / 'good_resized.png'), 'create')
        config = {'geometry': '50%', 'resize_filter': 'auto', 'auto_orient': True}
        plan = {
            'operation': 'resize',
            'policy': 'create',
            'config': config,
            'destination': '',
            'entries': [bad_entry, good_entry],
            'excluded_entries': [],
            'total': 2,
        }
        expected_request = {
            'operation': 'resize',
            'policy': 'create',
            'sources': [str(corrupt), str(correct)],
            'config': config,
            'destination': '',
        }
        outcome = kie.execute_reviewed_image_batch(plan, expected_request=expected_request)
        self.assertEqual([row['ok'] for row in outcome], [False, True], outcome)
        output = self.root / 'good_resized.png'
        self.assertTrue(output.is_file(), outcome)
        self.assertEqual(correct.read_bytes(), before)
        dimensions = subprocess.run([shutil.which('identify'), '-format', '%wx%h',
                                     str(output)], check=True, capture_output=True,
                                    text=True).stdout
        self.assertEqual(dimensions, '50x50')

    def test_gps_ai_batch_does_not_delete_non_ai_digital_source_type(self):
        import kim_preview

        first = self.root / 'first.jpg'
        second = self.root / 'second.jpg'
        first.write_bytes(b'placeholder')
        second.write_bytes(b'placeholder')

        def fake_read(path, _tags):
            base = {
                'File:FileType': 'JPEG',
                'GPS:GPSLatitude': '40.0',
                'XMP-iptcExt:AIGenerativePrompt': 'sunset',
            }
            if Path(path).name == 'first.jpg':
                base['XMP-iptcExt:DigitalSourceType'] = 'trainedAlgorithmicMedia'
            else:
                base['XMP-iptcExt:DigitalSourceType'] = 'negativeFilm'
            return base

        entry1 = kim_preview.base_entry(first)
        entry2 = kim_preview.base_entry(second)
        with patch.object(kim_preview, 'read_metadata', side_effect=fake_read):
            kim_preview.removal_plan(entry1, {'mode': 'gps', 'remove_ai': 'true'})
            kim_preview.removal_plan(entry2, {'mode': 'gps', 'remove_ai': 'true'})

        self.assertIn('-XMP-iptcExt:DigitalSourceType=', entry1['args'])
        self.assertNotIn('-XMP-iptcExt:DigitalSourceType=', entry2['args'])
