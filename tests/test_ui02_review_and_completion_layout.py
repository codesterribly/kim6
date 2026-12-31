"""UI02 regression tests for Metadata Review and shared completion dialog layouts."""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src" / "bin"))

from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QLabel,
    QPlainTextEdit,
    QPushButton,
)

import kim_job  # noqa: E402
import kim_metadata_editor  # noqa: E402


def _ensure_app():
    return QApplication.instance() or QApplication([])


def _content_gaps(dialog, *, exclude_bottom_spacer_before_buttons=False):
    """Measure visible top-level sections, excluding internal padding."""
    layout = dialog.layout()
    bands = []

    def contains_visible_widget(item):
        widget = item.widget()
        if widget is not None:
            return widget.isVisible()
        nested = item.layout()
        if nested is not None:
            return any(
                contains_visible_widget(nested.itemAt(index))
                for index in range(nested.count())
            )
        return False

    for index in range(layout.count()):
        item = layout.itemAt(index)
        if not contains_visible_widget(item):
            continue
        rect = item.geometry()
        if rect.height() > 0:
            bands.append((rect.y(), rect.y() + rect.height()))

    bands.sort()
    gaps = [
        bands[index + 1][0] - bands[index][1]
        for index in range(len(bands) - 1)
    ]

    if exclude_bottom_spacer_before_buttons and gaps:
        return gaps[:-1]
    return gaps


def _make_batch_result(action, succeeded_count, *, failed_count=0, long_paths=False, stats=None, settings=""):
    total = max(1, succeeded_count + failed_count)
    sources = [f"/tmp/src/photo_{i:03d}.jpg" for i in range(total)]
    entries = [{"source": src, "status": "change"} for src in sources]
    results = []
    outputs = []
    prefix = "/tmp/" + ("very_long_nested_directory_name/" * 6) if long_paths else "/tmp/out/"
    for i in range(succeeded_count):
        out = f"{prefix}photo_{i:03d}-metadata.jpg"
        outputs.append(out)
        results.append({"source": sources[i], "status": "ok", "output": out})
    for j in range(failed_count):
        src = sources[succeeded_count + j]
        results.append({"source": src, "status": "failed", "error": f"Write failed for {src}"})
    report = kim_job.build_batch_result(
        action,
        entries,
        sources,
        results,
        statistics=stats,
        settings_summary=settings,
    )
    return report, outputs


def _make_review_plan(image_count, fields_per_image=3):
    rows = []
    for i in range(image_count):
        image = f"photo_{i:03d}.jpg"
        path = f"/tmp/src/{image}"
        for f in range(fields_per_image):
            rows.append(
                {
                    "image": image,
                    "path": path,
                    "field": f"Field {f + 1}",
                    "operation": "Replace",
                    "status": "valid",
                    "before": f"Old value {f + 1} for {image}",
                    "after": f"New proposed value {f + 1} for {image}",
                    "warning": "",
                    "sources": "EXIF:ImageDescription",
                    "targets": "EXIF:ImageDescription, XMP:Description",
                    "result": f"/tmp/src/photo_{i:03d}-metadata.jpg",
                    "value": "Current: Old\nPlanned: New",
                }
            )
    return rows


class UI02CompletionDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_app()

    def _decision(self, *, show_destinations=True, expand_details=False):
        return SimpleNamespace(
            show_report=True,
            show_destinations=show_destinations,
            expand_details=expand_details,
        )

    def test_compact_spacing_for_zero_to_hundred_outputs(self):
        for count in (0, 1, 3, 6, 10, 100):
            with self.subTest(outputs=count):
                failed = 1 if count == 0 else 0
                report, outputs = _make_batch_result("Metadata Editor", count, failed_count=failed)
                dialog = kim_job.batch_result_dialog(
                    report, decision=self._decision(), outputs=outputs
                )
                try:
                    dialog.show()
                    self.app.processEvents()
                    natural_gaps = _content_gaps(dialog)
                    self.assertTrue(natural_gaps)
                    self.assertLessEqual(max(natural_gaps), 12)

                    if count == 0:
                        self.assertIsNone(dialog.destinations)
                    else:
                        self.assertIsNotNone(dialog.destinations)
                        natural_dest_h = dialog.destinations.height()
                        if count == 1:
                            self.assertLessEqual(natural_dest_h, 60)
                        elif count <= 6:
                            self.assertLessEqual(natural_dest_h, 150)

                    # Enlarging dialog must never inflate inter-section gaps.
                    dialog.resize(dialog.width(), dialog.height() + 300)
                    self.app.processEvents()
                    content_gaps = _content_gaps(
                        dialog, exclude_bottom_spacer_before_buttons=True
                    )
                    self.assertLessEqual(max(content_gaps), 12)

                    if count in (1, 3, 6):
                        self.assertLessEqual(dialog.destinations.height(), natural_dest_h + 6)
                    elif count in (10, 100):
                        self.assertGreater(dialog.destinations.height(), natural_dest_h + 200)
                finally:
                    dialog.close()

    def _settle_height(self, dialog, *, timeout_ms=1000):
        from PySide6.QtTest import QTest

        elapsed = 0
        previous = None
        stable = 0
        while elapsed < timeout_ms:
            self.app.processEvents()
            current = dialog.height()
            if current == previous:
                stable += 1
                if stable >= 2:
                    return current
            else:
                stable = 0
                previous = current
            QTest.qWait(20)
            elapsed += 20
        return dialog.height()

    def test_partial_success_details_expansion_and_copy_report(self):
        report, outputs = _make_batch_result("Metadata Editor", 2, failed_count=1, long_paths=True)
        dialog = kim_job.batch_result_dialog(report, decision=self._decision(), outputs=outputs)
        try:
            dialog.show()
            collapsed_h = self._settle_height(dialog)
            self.assertEqual(dialog.destinations.lineWrapMode(), QPlainTextEdit.NoWrap)
            self.assertTrue(dialog.details_button.isVisible())
            self.assertFalse(dialog.details.isVisible())

            dialog.details_button.setChecked(True)
            self._settle_height(dialog)
            self.assertTrue(dialog.details.isVisible())
            self.assertGreaterEqual(dialog.details.height(), 160)
            self.assertLessEqual(max(_content_gaps(dialog)), 12)

            dialog.copy_report_button.click()
            self.app.processEvents()
            copied = self.app.clipboard().text()
            self.assertIn("Metadata Editor", copied)
            self.assertIn(outputs[0], copied)

            dialog.details_button.setChecked(False)
            self.assertFalse(dialog.details.isVisible())
            restored_h = self._settle_height(dialog)
            self.assertLessEqual(abs(restored_h - collapsed_h), 12)
        finally:
            dialog.close()

    def test_compression_statistics_no_excessive_gaps_when_enlarged(self):
        report, outputs = _make_batch_result(
            "Compress",
            3,
            stats=[
                ("Original size", "1.20 MB (1,258,291 bytes)"),
                ("Saved", "400 KB (409,600 bytes)"),
            ],
            settings="JPEG: quality 85",
        )
        dialog = kim_job.batch_result_dialog(report, decision=self._decision(), outputs=outputs)
        try:
            dialog.show()
            self.app.processEvents()
            dialog.resize(dialog.width(), dialog.height() + 300)
            self.app.processEvents()
            content_gaps = _content_gaps(dialog, exclude_bottom_spacer_before_buttons=True)
            self.assertLessEqual(max(content_gaps), 12)
        finally:
            dialog.close()


class UI02MetadataReviewLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_app()

    def test_tree_absorbs_vertical_growth_across_inventory_and_window_sizes(self):
        for image_count in (1, 4, 100):
            with self.subTest(images=image_count):
                plan = _make_review_plan(image_count, fields_per_image=3)
                dialog = kim_metadata_editor.ReviewDialog(plan, selected_count=image_count)
                try:
                    dialog.show()
                    self.app.processEvents()

                    dialog.resize(1080, 700)
                    self.app.processEvents()
                    normal_tree = dialog.tree.height()
                    normal_detail = dialog.detail.height()
                    self.assertGreaterEqual(normal_tree, dialog.tree.minimumHeight())
                    self.assertTrue(dialog.tree.isVisible())
                    self.assertGreaterEqual(dialog.before_view.height(), 80)
                    self.assertTrue(dialog.apply_button.isVisible())
                    self.assertTrue(dialog.back_button.isVisible())

                    dialog.resize(1400, 950)
                    self.app.processEvents()
                    enlarged_tree = dialog.tree.height()
                    enlarged_detail = dialog.detail.height()
                    self.assertGreater(enlarged_tree - normal_tree, 200)
                    self.assertLessEqual(abs(enlarged_detail - normal_detail), 12)

                    dialog.resize(1920, 1080)
                    self.app.processEvents()
                    max_tree = dialog.tree.height()
                    max_detail = dialog.detail.height()
                    self.assertGreater(max_tree, enlarged_tree + 100)
                    self.assertLessEqual(abs(max_detail - normal_detail), 12)
                    self.assertGreaterEqual(max_tree, int(max_detail * 1.9))

                    # Manual splitter adjustment remains functional.
                    dialog.splitter.setSizes([350, 450])
                    self.app.processEvents()
                    self.assertGreaterEqual(dialog.detail.height(), 420)
                finally:
                    dialog.close()

    def test_technical_details_expand_and_collapse_cleanly(self):
        plan = _make_review_plan(4, fields_per_image=3)
        dialog = kim_metadata_editor.ReviewDialog(plan, selected_count=4)
        try:
            dialog.show()
            dialog.resize(1080, 700)
            self.app.processEvents()
            tree_before = dialog.tree.height()
            detail_before = dialog.detail.height()
            self.assertFalse(dialog.technical.isVisible())

            dialog.technical_button.setChecked(True)
            self.app.processEvents()
            self.assertTrue(dialog.technical.isVisible())
            self.assertGreaterEqual(dialog.technical.height(), 96)
            self.assertGreaterEqual(dialog.tree.height(), dialog.tree.minimumHeight())
            self.assertTrue(dialog.apply_button.isVisible())

            dialog.technical_button.setChecked(False)
            self.app.processEvents()
            self.assertFalse(dialog.technical.isVisible())
            self.assertLessEqual(abs(dialog.tree.height() - tree_before), 12)
            self.assertLessEqual(abs(dialog.detail.height() - detail_before), 12)
        finally:
            dialog.close()


if __name__ == "__main__":
    unittest.main()
