"""Real Qt lifecycle instrumentation regression coverage."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class GuiTraceTests(unittest.TestCase):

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
