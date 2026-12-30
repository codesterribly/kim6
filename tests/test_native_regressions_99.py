"""Regression tests for Assignment 99 native acceptance fixes."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from kim_health_policy import profile_health_rows
from kim_jpeg_lossless import plan_lossless_transform
from kim_process import stat_identity
from kim_review_classification import classify_preservation, verify_reviewed_classification

BIN_DIR = Path(__file__).resolve().parents[1] / 'src' / 'bin'
SAMSUNG_SAMPLE = Path('/home/coolian/tmp/picexamples/20250712_162247.jpg')


def _make_jpeg(path: Path, size: str = '64x48') -> Path:
    subprocess.run(
        ['magick', '-size', size, 'gradient:red-blue', str(path)],
        check=True,
        timeout=10,
    )
    return path


class NativeRegressions99Tests(unittest.TestCase):
    def _launch_and_close(self, script_name: str, args: list[str], source: Path):
        code = f"""
import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
sys.path.insert(0, {str(BIN_DIR)!r})
app = QApplication.instance() or QApplication([])
QTimer.singleShot(150, app.closeAllWindows)
QTimer.singleShot(250, app.quit)
import {script_name} as mod
sys.exit(mod.main({[*args, str(source)]!r}))
"""
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen')
        return subprocess.run(
            [sys.executable, '-B', '-c', code],
            capture_output=True,
            text=True,
            timeout=15,
            env=env,
        )

    def test_compress_launcher_opens_without_unbound_local(self):
        with tempfile.TemporaryDirectory(prefix='kimng-99-compress-') as tmp:
            src = _make_jpeg(Path(tmp) / 'sample.jpg')
            res = self._launch_and_close(
                'kim_compress', ['--recommended', '--interactive', '--'], src,
            )
            self.assertNotIn('UnboundLocalError', res.stderr)
            self.assertNotIn('Traceback', res.stderr)

    def test_resize_launcher_opens_without_unbound_local(self):
        with tempfile.TemporaryDirectory(prefix='kimng-99-resize-') as tmp:
            src = _make_jpeg(Path(tmp) / 'sample.jpg')
            res = self._launch_and_close(
                'kim_resize', ['--size', '1600x1600', '--'], src,
            )
            self.assertNotIn('UnboundLocalError', res.stderr)
            self.assertNotIn('Traceback', res.stderr)

    def test_health_policy_accepts_unchanged_scan_stamp(self):
        from types import SimpleNamespace
        from kim_extensions_dialog import inspect_integrity
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(prefix='kimng-99-health-') as tmp:
            src = _make_jpeg(Path(tmp) / 'sample.jpg')
            observed = inspect_integrity(src, extensions_only=True)
            self.assertTrue(observed.get('stamp'), observed)
            rows = [observed]
            fake_result = SimpleNamespace(
                path=str(src), status='pass', summary='OK', details='', missing=(), issues=(), findings=(), warnings=(),
            )
            with patch('kim_metadata_audit.evaluate_profile_batch', return_value=[fake_result]):
                out = list(profile_health_rows(rows, object(), 'TestProfile'))
            self.assertEqual(len(out), 1)
            self.assertIsNotNone(out[0])
            self.assertNotIn('stat_result', str(out[0]))
            self.assertNotIn('Source changed', str(out[0]))

    def test_samsung_sef_preservation_class_matches_warnings(self):
        if not SAMSUNG_SAMPLE.is_file():
            self.skipTest('Samsung SEF fixture unavailable')
        before = SAMSUNG_SAMPLE.lstat()
        plan = plan_lossless_transform(str(SAMSUNG_SAMPLE), '-rotate', '90')
        after = SAMSUNG_SAMPLE.lstat()
        self.assertEqual(stat_identity(before), stat_identity(after))
        self.assertEqual(plan.method, 'preserved')
        self.assertEqual(
            plan.preservation_class,
            classify_preservation(warnings=plan.warnings),
        )
        verify_reviewed_classification(
            str(SAMSUNG_SAMPLE), plan.preservation_class, plan.warnings,
        )


if __name__ == '__main__':
    unittest.main()
