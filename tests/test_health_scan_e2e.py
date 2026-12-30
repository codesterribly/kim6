"""End-to-end regression test for Check Image Health scanning (Assignment 99B)."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel, QTableView

import kim_extensions_dialog as ext


def _snapshot(path: Path):
    st = path.lstat()
    fd = os.open(path, os.O_RDONLY | os.O_NOATIME | os.O_NOFOLLOW)
    try:
        sha = hashlib.sha256(os.read(fd, st.st_size + 1)).hexdigest()
    finally:
        os.close(fd)
    return (sha, st.st_size, st.st_atime_ns, st.st_mtime_ns, st.st_ctime_ns)


class ImageHealthEndToEndScanTests(unittest.TestCase):
    def test_real_dialog_scans_six_valid_images_and_preserves_sources(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix='kimng-health-e2e-') as tmp:
            sources = []
            before = {}
            for index in range(6):
                image = Path(tmp) / f'photo_{index}.jpg'
                subprocess.run(
                    ['magick', '-size', '64x48', 'gradient:red-blue', str(image)],
                    check=True,
                    timeout=10,
                )
                os.utime(image, ns=(1_600_000_000_000_000_000, 1_650_000_000_000_000_000))
                sources.append(str(image))
                before[str(image)] = _snapshot(image)

            captured = {'ticks': 0, 'labels': [], 'rows': []}
            errors = []
            timer = QTimer()
            timer.setInterval(150)

            def poll():
                try:
                    captured['ticks'] += 1
                    win = app.activeModalWidget() or (
                        app.topLevelWidgets()[0] if app.topLevelWidgets() else None
                    )
                    if win is not None:
                        texts = [
                            lbl.text() for lbl in win.findChildren(QLabel)
                            if lbl.text().strip()
                        ]
                        inventory = win.splitter.findChildren(QTableView)
                        rows = [
                            view.model().rowCount()
                            for view in inventory
                            if view.model()
                        ]
                        captured["distribution_visible"] = (
                            win.health_distribution.isVisible()
                        )
                        if win.worker is not None:
                            return
                        model = win.health_distribution_model
                        captured["overview_rows"] = model.rowCount()
                        captured["overview_total"] = model.sort_values[0][1]
                        captured["overview_members"] = len(set(model.members[0]))
                        captured['labels'] = texts
                        captured['rows'] = rows
                        joined = ' | '.join(texts)
                        if (
                            'stat_result' in joined
                            or '6 of 6 files checked' in joined
                            or captured['ticks'] >= 60
                        ):
                            timer.stop()
                            app.closeAllWindows()
                            app.quit()
                    elif captured['ticks'] >= 60:
                        timer.stop()
                        app.quit()
                except Exception as exc:
                    errors.append(exc)
                    timer.stop()
                    app.closeAllWindows()
                    app.quit()

            timer.timeout.connect(poll)
            timer.start()
            ext.run_selection(sources)

            self.assertEqual(errors, [])
            joined = ' | '.join(captured['labels'])
            self.assertNotIn('stat_result', joined)
            self.assertNotIn('Inspection incomplete', joined)
            self.assertIn('6 of 6 files checked', joined)
            self.assertIn('All selected checks passed', joined)
            self.assertEqual(captured['rows'], [6])
            self.assertTrue(captured["distribution_visible"])
            self.assertGreaterEqual(captured["overview_rows"], 4)
            self.assertEqual(captured["overview_total"], 6)
            self.assertEqual(captured["overview_members"], 6)
            for path in sources:
                self.assertEqual(_snapshot(Path(path)), before[path])


if __name__ == '__main__':
    unittest.main()
