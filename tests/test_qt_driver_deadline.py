"""Focused Assignment 84 regression tests for tests/support.py Qt driver deadlines."""

import subprocess
import sys
import unittest

import support


class QtDriverDeadlineTests(unittest.TestCase):
    def _run_case(self, body, *, timeout=5.0):
        ws = support.Workspace()
        try:
            ws.use_headless_image_reviews()
            script = (
                "import faulthandler, os, sys\n"
                "faulthandler.enable()\n"
                "os.environ['QT_QPA_PLATFORM'] = 'offscreen'\n"
                f"sys.path.insert(0, {str(ws.control)!r})\n"
                "from PySide6.QtCore import QTimer\n"
                "from PySide6.QtWidgets import QApplication, QDialog\n"
                "from _test_qt_driver import drive_dialog\n"
                "app = QApplication.instance() or QApplication([])\n"
                + body
            )
            return subprocess.run(
                [sys.executable, "-c", script],
                capture_output=True, text=True, timeout=timeout,
            )
        finally:
            ws.close()

    def test_1_readiness_never_true_times_out_cleanly(self):
        r = self._run_case(
            "dlg = QDialog()\n"
            "res = drive_dialog(dlg, dlg.exec, label='never_ready', "
            "ready=lambda: False, on_ready=lambda: None, timeout_ms=250)\n"
            "print('RETURNED', res)\n"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("RETURNED 0", r.stdout)
        self.assertIn("watchdog expired after 250ms waiting for never_ready", r.stderr)

    def test_2_ready_but_dialog_stays_open_times_out_cleanly(self):
        r = self._run_case(
            "dlg = QDialog()\n"
            "calls = []\n"
            "res = drive_dialog(dlg, dlg.exec, label='ready_stays_open', "
            "ready=lambda: True, on_ready=lambda: (calls.append(1), True)[1], timeout_ms=250)\n"
            "print('RETURNED', res, 'calls=', len(calls))\n"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("RETURNED 0 calls= 1", r.stdout)
        self.assertIn("watchdog expired after 250ms waiting for ready_stays_open", r.stderr)

    def test_3_nested_modal_stays_open_unwinds_without_segfault(self):
        r = self._run_case(
            "dlg = QDialog()\n"
            "calls = []\n"
            "def on_ready():\n"
            "    calls.append(1)\n"
            "    nested = QDialog(dlg)\n"
            "    nested.exec()\n"
            "    return True\n"
            "res = drive_dialog(dlg, dlg.exec, label='nested_stays_open', "
            "ready=lambda: True, on_ready=on_ready, timeout_ms=250)\n"
            "print('RETURNED', res, 'calls=', len(calls))\n"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("RETURNED 0 calls= 1", r.stdout)
        self.assertIn("watchdog expired after 250ms waiting for nested_stays_open", r.stderr)

    def test_4_nested_modal_completes_normally_without_reentrancy(self):
        r = self._run_case(
            "dlg = QDialog()\n"
            "calls = []\n"
            "def on_ready():\n"
            "    calls.append(1)\n"
            "    nested = QDialog(dlg)\n"
            "    QTimer.singleShot(60, nested.accept)\n"
            "    nested.exec()\n"
            "    dlg.accept()\n"
            "    return True\n"
            "res = drive_dialog(dlg, dlg.exec, label='nested_completes', "
            "ready=lambda: True, on_ready=on_ready, interval_ms=10, timeout_ms=800)\n"
            "print('RETURNED', res, 'calls=', len(calls))\n"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("RETURNED 1 calls= 1", r.stdout)
        self.assertEqual(r.stderr.strip(), "")

    def test_5_ordinary_approval_and_6_cancel_reject(self):
        r_ok = self._run_case(
            "dlg = QDialog()\n"
            "res = drive_dialog(dlg, dlg.exec, label='ordinary_ok', "
            "ready=lambda: True, on_ready=lambda: (dlg.accept(), True)[1], timeout_ms=800)\n"
            "print('RETURNED', res)\n"
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertIn("RETURNED 1", r_ok.stdout)

        r_cancel = self._run_case(
            "dlg = QDialog()\n"
            "res = drive_dialog(dlg, dlg.exec, label='cancel_reject', "
            "ready=lambda: True, on_ready=lambda: (dlg.reject(), True)[1], timeout_ms=800)\n"
            "print('RETURNED', res)\n"
        )
        self.assertEqual(r_cancel.returncode, 0, r_cancel.stderr)
        self.assertIn("RETURNED 0", r_cancel.stdout)

    def test_7_repeated_invocations_leave_no_active_timers(self):
        r = self._run_case(
            "from PySide6.QtCore import QTimer as QT\n"
            "for i in range(5):\n"
            "    dlg = QDialog()\n"
            "    res = drive_dialog(dlg, dlg.exec, label=f'rep_{i}', "
            "ready=lambda: True, on_ready=lambda d=dlg: (d.accept(), True)[1], timeout_ms=800)\n"
            "    active = [t for t in dlg.findChildren(QT) if t.isActive()]\n"
            "    assert not active, f'active timers left: {active}'\n"
            "    app.processEvents()\n"
            "    dlg.deleteLater()\n"
            "    app.processEvents()\n"
            "print('ALL_OK')\n"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ALL_OK", r.stdout)
        self.assertEqual(r.stderr.strip(), "")


if __name__ == "__main__":
    unittest.main()
