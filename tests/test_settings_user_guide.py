"""Regression tests for Settings User Guide system-browser launch."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
SRC_BIN = str(ROOT / "src" / "bin")
if SRC_BIN not in sys.path:
    sys.path.insert(0, SRC_BIN)

from PySide6.QtCore import QSettings, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QLabel, QListWidget, QPushButton

import kim_settings_dialog as sd


class SettingsUserGuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _open_dialog(self, about_path: Path, root: Path):
        cfg = root / "config.env"
        meta = QSettings(str(root / "meta.ini"), QSettings.IniFormat)
        prefs = sd.MetadataSourcePreferences(meta)
        return sd.create_dialog(str(about_path), cfg, metadata_preferences=prefs)

    def _select_page(self, dialog, label: str) -> bool:
        for lst in dialog.findChildren(QListWidget):
            for idx in range(lst.count()):
                if lst.item(idx).text().lower() == label.lower():
                    lst.setCurrentRow(idx)
                    self.app.processEvents()
                    return True
        return False

    def _make_doc_tree(self, root: Path, *, with_html=True):
        about = root / "ABOUT"
        about.write_text("KIMng\n", encoding="utf-8")
        (root / "CHANGELOG.md").write_text("# Notes\n\nChange 1\n", encoding="utf-8")
        (root / "LICENSE.md").write_text("GPL-3.0\n", encoding="utf-8")
        if with_html:
            docs = root / "docs"
            docs.mkdir(exist_ok=True)
            (docs / "index.html").write_text("<html><body><h1>Guide</h1></body></html>", encoding="utf-8")
        return about

    def test_single_open_user_guide_button_launches_system_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            about = self._make_doc_tree(root)
            orig_module = sys.modules.pop("PySide6.QtWebEngineWidgets", None)
            try:
                dialog = self._open_dialog(about, root)
                try:
                    self.assertTrue(self._select_page(dialog, "User guide"))
                    self.assertNotIn("PySide6.QtWebEngineWidgets", sys.modules)
                    open_btn = dialog.findChild(QPushButton, "manualOpenGuide")
                    self.assertIsNotNone(open_btn)
                    self.assertEqual(open_btn.text(), "Open User Guide…")
                    self.assertTrue(open_btn.isEnabled())
                    self.assertIsNone(dialog.findChild(QPushButton, "manualOpenStandalone"))
                    with patch.object(QDesktopServices, "openUrl", return_value=True) as launch:
                        open_btn.click()
                        launch.assert_called_once_with(QUrl.fromLocalFile(str(root / "docs" / "index.html")))
                finally:
                    dialog.close()
                    self.app.processEvents()
            finally:
                if orig_module is not None:
                    sys.modules["PySide6.QtWebEngineWidgets"] = orig_module

    def test_missing_html_guide_handled_without_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            about = self._make_doc_tree(root, with_html=False)
            dialog = self._open_dialog(about, root)
            try:
                self.assertTrue(self._select_page(dialog, "User guide"))
                labels = [lbl.text() for lbl in dialog.findChildren(QLabel)]
                self.assertTrue(any("not found" in text.lower() for text in labels))
                self.assertFalse(dialog.findChild(QPushButton, "manualOpenGuide").isEnabled())
            finally:
                dialog.close()
                self.app.processEvents()

    def test_unreadable_docs_handled_without_permission_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            about = self._make_doc_tree(root, with_html=True)
            targets = [root / "CHANGELOG.md", root / "LICENSE.md", root / "docs" / "index.html"]
            for path in targets:
                os.chmod(path, 0o000)
            try:
                dialog = self._open_dialog(about, root)
                try:
                    for page in ("What's new", "License", "User guide"):
                        self.assertTrue(self._select_page(dialog, page))
                    self.assertFalse(dialog.findChild(QPushButton, "manualOpenGuide").isEnabled())
                finally:
                    dialog.close()
                    self.app.processEvents()
            finally:
                for path in targets:
                    os.chmod(path, 0o644)


if __name__ == "__main__":
    unittest.main()
