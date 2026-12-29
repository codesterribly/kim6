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

    def test_initially_disabled_review_button_becomes_actionable(self):
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(
                [sys.executable, "-c", """
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QVBoxLayout
from kim_review_ui import set_review_actionable
from kim_settings_file import execution_trace_origin
from kim_trace import snapshot
from kim_trace_qt import install_gui_trace

app = QApplication([])
install_gui_trace(app, execution_trace_origin())

dialog = QDialog()
layout = QVBoxLayout(dialog)
apply = QPushButton("Apply")
layout.addWidget(apply)
set_review_actionable(apply, False)
dialog.show()
app.processEvents()

assert "gui.first_review_actionable" not in {
    r["name"] for r in snapshot()["internal_spans"]
}

set_review_actionable(apply, True)
app.processEvents()
assert "gui.first_review_actionable" in {
    r["name"] for r in snapshot()["internal_spans"]
}
dialog.close()
"""],
                env=dict(os.environ, KIMNG_TRACE="1", XDG_STATE_HOME=directory,
                         QT_QPA_PLATFORM="offscreen"),
                check=True, capture_output=True, timeout=15,
            )

    def test_enabled_change_on_marked_hidden_button_fires_once(self):
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(
                [sys.executable, "-c", """
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QVBoxLayout
from kim_settings_file import execution_trace_origin
from kim_trace import snapshot
from kim_trace_qt import install_gui_trace

app = QApplication([])
install_gui_trace(app, execution_trace_origin())

dialog = QDialog()
layout = QVBoxLayout(dialog)
apply = QPushButton("Apply")
apply.setProperty("_kimng_review_apply", True)
apply.setEnabled(False)
layout.addWidget(apply)
dialog.show()
app.processEvents()

assert "gui.first_review_actionable" not in {
    r["name"] for r in snapshot()["internal_spans"]
}

apply.setEnabled(True)
app.processEvents()
apply.setEnabled(False)
apply.setEnabled(True)
app.processEvents()

spans = [r for r in snapshot()["internal_spans"] if r["name"] == "gui.first_review_actionable"]
assert len(spans) == 1 and spans[0]["count"] == 1, spans
dialog.close()
"""],
                env=dict(os.environ, KIMNG_TRACE="1", XDG_STATE_HOME=directory,
                         QT_QPA_PLATFORM="offscreen"),
                check=True, capture_output=True, timeout=15,
            )

    def test_main_window_metadata_browser_lifecycle_flushed_on_quit(self):
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(
                [sys.executable, "-c", """
import time
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMainWindow
from kim_settings_file import execution_trace_origin
from kim_trace import milestone
from kim_trace_qt import install_gui_trace

app = QApplication([])
install_gui_trace(app, execution_trace_origin())

window = QMainWindow()
window.setWindowTitle("Private browser path.jpg")
window.resize(320, 240)
window.show()

def mark_preview():
    milestone("gui.first_preview_ready")

QTimer.singleShot(80, mark_preview)
QTimer.singleShot(160, app.quit)
app.exec()
"""],
                env=dict(os.environ, KIMNG_TRACE="1", XDG_STATE_HOME=directory,
                         QT_QPA_PLATFORM="offscreen"),
                check=True, capture_output=True, timeout=15,
            )
            report, = Path(directory).rglob("report.json")
            content = report.read_text()
            data = json.loads(content)
            names = {r["name"] for r in data["internal_spans"]}
            assert "gui.dialog_lifetime" in names, names
            assert "gui.first_preview_ready" in names, names
            assert data["dialog_activity"]["dialog_lifetime_seconds"] >= 0.08, data["dialog_activity"]
            assert "Private browser path" not in content


if __name__ == "__main__":
    unittest.main()
