import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/bin"))

from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget
import kim_video_contactsheet as contact


class PrefetchTests(unittest.TestCase):
    def test_two_workers_and_cached_selection(self):
        app = QApplication.instance() or QApplication([])
        lock = threading.Lock()
        counts = {"active": 0, "peak": 0, "starts": 0}
        base = contact.ContactFrameWorker

        class MeasuredWorker(base):
            def run(self):
                with lock:
                    counts["active"] += 1
                    counts["starts"] += 1
                    counts["peak"] = max(counts["peak"], counts["active"])
                try:
                    time.sleep(0.8)
                    if self.isInterruptionRequested():
                        return
                    image = QImage(64, 36, QImage.Format_RGB32)
                    image.fill(0xff336699)
                    info = {"identity": contact.contact_stamp(self.source)}
                    self.ready.emit(self.key, info, [(0.0, image)])
                finally:
                    with lock:
                        counts["active"] -= 1

        with tempfile.TemporaryDirectory() as directory:
            paths = [str(Path(directory) / name) for name in ("a.mp4", "b.mp4")]
            for path in paths:
                Path(path).write_bytes(b"test")

            contact._contact_frame_cache.clear()
            host = QWidget()
            foreground = contact.ContactPreview(host)
            prefetch = contact.ContactPreviewPrefetch(
                host, [(path, None) for path in paths]
            )
            config = dict(contact.CONTACT_DEFAULTS)
            results = []
            poll = QTimer(host)
            poll.setInterval(50)
            timeout = QTimer(host)
            timeout.setSingleShot(True)

            def check():
                if len(contact._contact_frame_cache) < 2:
                    return
                poll.stop()
                before = counts["starts"]
                foreground.request(paths[1], config)
                results.append((
                    before,
                    counts["starts"],
                    foreground.timer.isActive(),
                ))
                timeout.stop()
                app.quit()

            poll.timeout.connect(check)
            timeout.timeout.connect(app.quit)

            try:
                with patch.object(contact, "ContactFrameWorker", MeasuredWorker), \
                     patch.object(foreground, "compose"):
                    foreground.request(paths[0], config)
                    prefetch.update(paths[0], config)
                    poll.start()
                    timeout.start(10000)
                    app.exec()

                    prefetch.shutdown()
                    foreground.shutdown()

                self.assertTrue(results, "Timed out waiting for preloading")
                self.assertEqual(counts["peak"], 2)
                self.assertEqual(counts["starts"], 2)
                self.assertEqual(results[0], (2, 2, False))
            finally:
                poll.stop()
                timeout.stop()
                prefetch.shutdown()
                foreground.shutdown()
                contact._contact_frame_cache.clear()
                host.deleteLater()


if __name__ == "__main__":
    unittest.main()
