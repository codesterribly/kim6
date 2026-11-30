"""Exercise renderer polling and the tool group lifecycle."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/bin'))
from kim_process import ProcessError, inspection_context, run_process


class ProcessPollingTests(unittest.TestCase):
    def test_poll_failure_stops_the_group_even_when_delegate_closed_output(self):
        parent = """
import pathlib, subprocess, sys, time
ready, pid_file = map(pathlib.Path, sys.argv[1:])
delegate = subprocess.Popen([sys.executable, '-c', '''
import pathlib, signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
pathlib.Path(sys.argv[1]).touch()
time.sleep(30)
''', str(ready)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
while not ready.exists():
    time.sleep(.01)
pid_file.write_text(str(delegate.pid))
time.sleep(30)
"""
        with tempfile.TemporaryDirectory() as temporary:
            ready = Path(temporary) / 'ready'
            pid_file = Path(temporary) / 'pid'

            def poll():
                if pid_file.exists():
                    raise RuntimeError('preview callback failed')

            pid = None
            try:
                with self.assertRaisesRegex(RuntimeError, 'preview callback failed'):
                    run_process([sys.executable, '-c', parent, ready, pid_file], timeout=3, on_poll=poll)
                pid = int(pid_file.read_text())
                status = Path(f'/proc/{pid}/status')
                until = time.monotonic() + 1
                while status.is_file() and time.monotonic() < until:
                    try:
                        state = next(line for line in status.read_text().splitlines() if line.startswith('State:'))
                    except FileNotFoundError:
                        break
                    if '\tZ' in state:
                        break
                    time.sleep(.01)
                else:
                    self.assertFalse(status.is_file(), f'Delegate {pid} was still running')
            finally:
                if pid is not None:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

    def test_polling_preserves_output_timeout_and_cancellation(self):
        command = [sys.executable, '-c',
                   "import sys, time; print('data', flush=True); time.sleep(.3); print('note', file=sys.stderr)"]
        ticks = []
        result = run_process(command, timeout=3, on_poll=lambda: ticks.append(True))
        self.assertEqual((result.stdout, result.stderr), (b'data\n', b'note\n'))
        self.assertTrue(ticks)
        with self.assertRaises(subprocess.TimeoutExpired):
            run_process(command, timeout=.05, on_poll=lambda: None)
        ticks.clear()
        with inspection_context(cancelled=lambda: bool(ticks)):
            with self.assertRaisesRegex(ProcessError, 'cancelled'):
                run_process(command, timeout=3, on_poll=lambda: ticks.append(True))
