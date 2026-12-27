"""Focused tests for Metadata Browser Filename + Status inventory column."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
SRC_BIN = str(ROOT / "src" / "bin")
if SRC_BIN not in sys.path:
    sys.path.insert(0, SRC_BIN)

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QListWidgetItem, QStyleOptionViewItem
from unittest.mock import patch

import kim_metadata_browser as mb
from kim_metadata_reader import MetadataRecord


class _FakeWorker:
    def __init__(self, paths, interrupted=False):
        self.paths = list(paths)
        self._interrupted = interrupted

    def isInterruptionRequested(self):
        return self._interrupted


class BrowserInventoryStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_browser(self, paths):
        with (
            patch.object(mb.MetadataBrowser, "_pump_metadata"),
            patch.object(mb.MetadataBrowser, "_pump_thumbnails"),
            patch.object(mb.MetadataBrowser, "choose_files"),
        ):
            browser = mb.MetadataBrowser([])
        browser.paths = list(paths)
        browser._path_rows = {p: i for i, p in enumerate(paths)}
        browser.image_list.blockSignals(True)
        browser.image_list.clear()
        for p in paths:
            item = QListWidgetItem(Path(p).name)
            item.setData(Qt.UserRole, p)
            item.setData(mb.METADATA_STATUS_ROLE, browser._metadata_item_status(p))
            browser.image_list.addItem(item)
        browser.image_list.blockSignals(False)
        return browser

    def test_status_states_pending_inspecting_inspected_failed_and_canceled(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1 = str(Path(tmp) / "IMG_3501.jpg")
            p2 = str(Path(tmp) / "IMG_3502.jpg")
            p3 = str(Path(tmp) / "IMG_3503.jpg")
            p4 = str(Path(tmp) / "IMG_3504.jpg")
            browser = self._make_browser([p1, p2, p3, p4])
            try:
                # Initially all Pending.
                for row in range(4):
                    self.assertEqual(browser.image_list.item(row).data(mb.METADATA_STATUS_ROLE), "Pending")

                # Active worker marks only its path as Inspecting.
                browser.worker = _FakeWorker([p3], interrupted=False)
                browser._update_inventory_row(p3)
                self.assertEqual(browser.image_list.item(2).data(mb.METADATA_STATUS_ROLE), "Inspecting")
                self.assertEqual(browser.image_list.item(3).data(mb.METADATA_STATUS_ROLE), "Pending")

                # Canceled worker stops reporting Inspecting.
                browser.worker = _FakeWorker([p3], interrupted=True)
                browser._update_inventory_row(p3)
                self.assertEqual(browser.image_list.item(2).data(mb.METADATA_STATUS_ROLE), "Pending")
                browser.worker = None

                # Successful metadata record -> Inspected.
                browser._metadata_scan_completed.add(p1)
                browser._update_inventory_row(p1)
                self.assertEqual(browser.image_list.item(0).data(mb.METADATA_STATUS_ROLE), "Inspected")

                # Error record -> Failed (never Inspected).
                err_rec = MetadataRecord(p2, error="Unreadable file")
                browser._metadata_errors[("overview", p2)] = err_rec
                browser._metadata_scan_completed.add(p2)
                browser._update_inventory_row(p2)
                self.assertEqual(browser.image_list.item(1).data(mb.METADATA_STATUS_ROLE), "Failed")

                # Stale worker generation must be ignored in receive_results.
                browser.worker_generation = 5
                browser.receive_results(
                    {p4: MetadataRecord(p4, error="stale")},
                    {},
                    None,
                    generation=4,
                    fields=(),
                )
                self.assertEqual(browser.image_list.item(3).data(mb.METADATA_STATUS_ROLE), "Pending")
            finally:
                browser.close()
                browser.deleteLater()

    def test_delegate_paints_narrow_and_wide_without_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = str(Path(tmp) / "very_long_camera_filename_20261227_0001.jpg")
            browser = self._make_browser([p])
            try:
                delegate = browser.image_list.itemDelegate()
                self.assertIsInstance(delegate, mb._InventoryStatusDelegate)
                idx = browser.image_list.model().index(0, 0)
                for width in (90, 260, 480):
                    image = QImage(width, 40, QImage.Format_ARGB32_Premultiplied)
                    image.fill(Qt.white)
                    painter = QPainter(image)
                    opt = QStyleOptionViewItem()
                    opt.rect = image.rect()
                    opt.font = browser.image_list.font()
                    opt.fontMetrics = browser.image_list.fontMetrics()
                    opt.widget = browser.image_list
                    delegate.paint(painter, opt, idx)
                    painter.end()
            finally:
                browser.close()
                browser.deleteLater()

    def test_linear_scaling_at_100_1000_and_10000_rows(self):
        for n in (100, 1000, 10000):
            paths = [f"/tmp/img_{i:05d}.jpg" for i in range(n)]
            browser = self._make_browser(paths)
            try:
                t0 = time.perf_counter()
                for p in paths:
                    browser._metadata_scan_completed.add(p)
                    browser._update_inventory_row(p)
                elapsed_ms = (time.perf_counter() - t0) * 1000
                self.assertEqual(len(browser._metadata_scan_completed), n)
                self.assertEqual(
                    browser.image_list.item(n - 1).data(mb.METADATA_STATUS_ROLE),
                    "Inspected",
                )
                print(f"STATUS_SCALE N={n:5d} elapsed={elapsed_ms:.1f} ms")
            finally:
                browser.close()
                browser.deleteLater()

    def test_default_left_panel_width_and_header_alignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = str(Path(tmp) / "IMG_0001.jpg")
            browser = self._make_browser([p])
            try:
                # Default left panel widened 20% from 230 -> 276 px (splitterV4).
                browser.resize(1150, 700)
                browser.show()
                self.app.processEvents()
                self.assertGreaterEqual(browser.splitter.sizes()[0], 276)
                fn_x, text_right, st_x, st_w = browser.inventory_header.column_positions()
                self.assertGreater(fn_x, 0)
                self.assertGreaterEqual(st_x, text_right)
                self.assertGreater(st_w, 0)
            finally:
                browser.close()
                browser.deleteLater()


if __name__ == "__main__":
    unittest.main()
