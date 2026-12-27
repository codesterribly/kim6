"""Real Qt lifecycle instrumentation regression coverage."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class GuiTraceTests(unittest.TestCase):

    def test_review_readiness_and_worker_settlement(self):
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(
                [sys.executable, "-c", """
import tempfile
from pathlib import Path
from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QVBoxLayout
from kim_job import run_progress_worker
from kim_process import private_stage_workspace
from kim_review_ui import set_review_actionable
from kim_settings_file import execution_trace_origin
from kim_trace import snapshot
from kim_trace_qt import install_gui_trace

app = QApplication([])
install_gui_trace(app, execution_trace_origin())

class Dialog(QDialog):
    canceled = Signal()

    def complete(self):
        self.accept()

class Worker(QThread):
    def run(self):
        with tempfile.TemporaryDirectory() as root:
            with private_stage_workspace(Path(root)):
                while not self.isInterruptionRequested():
                    self.msleep(1)

dialog = Dialog()
layout = QVBoxLayout(dialog)
apply = QPushButton("Private; this text is never traced")
layout.addWidget(apply)
set_review_actionable(apply, True)
assert "gui.first_review_actionable" not in {r["name"] for r in snapshot()["internal_spans"]}
worker = Worker()
QTimer.singleShot(100, dialog.canceled.emit)
run_progress_worker(dialog, worker)
report = snapshot()
for name in ("gui.first_review_actionable", "gui.first_window_paint",
             "cancel.requested", "cancel.worker_settlement", "cleanup.stage"):
    assert name in {row["name"] for row in report["internal_spans"]}, report
assert "Private;" not in str(report)
"""],
                env=dict(os.environ, KIMNG_TRACE="1", XDG_STATE_HOME=directory,
                         QT_QPA_PLATFORM="offscreen"),
                check=True, capture_output=True, timeout=15,
            )

    def test_gui_lifecycle_and_privacy(self):
        with tempfile.TemporaryDirectory() as directory:
            env = dict(
                os.environ,
                KIMNG_TRACE="1",
                XDG_STATE_HOME=directory,
                QT_QPA_PLATFORM="offscreen",
            )

            subprocess.run(
                [sys.executable, "-c", """
import time

started = time.perf_counter_ns()

from PySide6.QtWidgets import QApplication, QDialog
from PySide6.QtCore import QTimer
from kim_trace_qt import install_gui_trace

app = QApplication([])

install_gui_trace(app, started)
install_gui_trace(app, started)

window = QDialog()
window.setWindowTitle("Private source filename.jpg")
window.resize(320, 240)
window.show()

def stall():
    time.sleep(0.45)

QTimer.singleShot(150, stall)
QTimer.singleShot(900, app.quit)

app.exec()
"""],
                env=env,
                check=True,
                capture_output=True,
                timeout=15,
            )

            reports = list(
                Path(directory).rglob("report.json")
            )

            self.assertEqual(len(reports), 1)

            content = reports[0].read_text()
            report = json.loads(content)

            spans = {
                row["name"]: row
                for row in report["internal_spans"]
            }

            for name in (
                "gui.application_ready",
                "gui.first_window_shown",
                "gui.first_window_paint",
                "gui.window_first_paint",
                "gui.event_loop_stall",
            ):
                self.assertIn(name, spans)
                self.assertGreater(
                    spans[name]["count"], 0
                )

            self.assertEqual(
                spans["gui.application_ready"]["count"],
                1,
            )

            self.assertNotIn(
                "Private source filename", content
            )


if __name__ == "__main__":
    unittest.main()
