import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/bin"))

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from kim_video_contactsheet import ContactPreview, CONTACT_DEFAULTS


class ContactPreviewReuseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_switching_reuses_completed_frames(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("a.mp4", "b.mp4")]
            for path in paths:
                path.write_bytes(b"test")

            preview = ContactPreview()
            config = dict(CONTACT_DEFAULTS, columns=3, rows=3)
            image = QImage(64, 36, QImage.Format_RGB32)
            image.fill(0xff336699)

            try:
                with patch.object(preview, "compose") as compose:
                    for path in paths:
                        preview.request(str(path), config)
                        preview.receive(preview.key, {}, [(0.0, image)])
                        preview.timer.stop()

                    for path in (paths[0], paths[1], paths[0]):
                        preview.request(str(path), config)
                        self.assertFalse(preview.timer.isActive())
                        self.assertEqual(preview.cache[0][0], str(path))

                    self.assertEqual(compose.call_count, 5)
                    self.assertEqual(len(preview.frame_cache), 2)

                    paths[0].write_bytes(b"changed source")
                    preview.request(str(paths[0]), config)
                    self.assertTrue(preview.timer.isActive())
            finally:
                preview.shutdown()


if __name__ == "__main__":
    unittest.main()
