"""Focused regression tests for UI01: shared completion dialog geometry, byte units, and excluded thumbnails."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

SRC_BIN = str(Path(__file__).resolve().parent.parent / "src" / "bin")
if SRC_BIN not in sys.path:
    sys.path.insert(0, SRC_BIN)

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QPlainTextEdit

import kim_compress as kc
import kim_compress_artifact as kca
import kim_compress_core as kcc
import kim_compress_review as kcr
import kim_job
import kim_preview as kp
from kim_process import source_token


def _make_image(path: Path, fmt: str = "JPEG", w: int = 120, h: int = 90) -> Path:
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(QColor(50, 140, 220))
    assert img.save(str(path), fmt)
    return path


class UI01CompletionAndExcludedThumbnailsTests(unittest.TestCase):
    OPT_ARGS = ["85", "80", "55", "6", "Plane", "false"]

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kim-ui01-test-")
        self.root = Path(self._tmp.name)
        self.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        self._tmp.cleanup()

    def test_completion_dialog_output_paths_geometry_across_inventory_sizes(self):
        opts = kca.CompressionOptions.from_args(*self.OPT_ARGS)
        base_batch = kcc.CompressionBatchResult(
            policy="create",
            options=opts,
            ok=1,
            original_bytes=1_289_748,
            output_bytes=644_874,
            measured=1,
            settings_summary="JPEG: quality 85, progressive",
        )
        stats = kc._compression_statistics_rows(base_batch)

        show_decision = kim_job.CompletionDecision(
            show_report=True,
            show_destinations=True,
            expand_details=False,
            notify=False,
            open_directories=(),
            play_sound=False,
        )
        hide_decision = kim_job.CompletionDecision(
            show_report=True,
            show_destinations=False,
            expand_details=False,
            notify=False,
            open_directories=(),
            play_sound=False,
        )

        heights = {}
        for n in (1, 2, 3, 10, 100):
            outputs = tuple(
                str(self.root / f"very_long_directory_name_for_hscroll/photo_{i:04d}_compressed.jpg")
                for i in range(n)
            )
            report = kim_job.build_batch_result(
                "Compress",
                [],
                [],
                [],
                statistics=stats,
                settings_summary=base_batch.settings_summary,
            )
            report["succeeded"] = n
            if n == 3:
                report["groups"]["diagnostic"].append("Sample diagnostic line for expansion test")

            dlg = kim_job.batch_result_dialog(report, decision=show_decision, outputs=outputs)
            try:
                dlg.show()
                self.app.processEvents()
                dest = dlg.destinations
                self.assertIsNotNone(dest)
                self.assertEqual(dest.lineWrapMode(), QPlainTextEdit.NoWrap)
                h = dest.height()
                heights[n] = h

                if n <= 3:
                    # Compact natural height for 1-3 outputs, never ballooning to QPlainTextEdit's 192px default.
                    self.assertLess(h, 125, f"n={n} output box too tall: {h}px")

                if n == 3:
                    # Expanding diagnostics must give vertical space to details, not bloat the 3-line output box.
                    dlg.details_button.setChecked(True)
                    self.app.processEvents()
                    self.assertTrue(dlg.details.isVisible())
                    self.assertLessEqual(dest.height(), h + 8)
                    self.assertGreaterEqual(dlg.details.height(), 150)

                if n == 10:
                    # Larger inventory (>6) expands usefully when dialog is resized taller.
                    dlg.resize(dlg.width(), dlg.height() + 240)
                    self.app.processEvents()
                    self.assertGreater(dest.height(), h + 100)
            finally:
                dlg.close()
                dlg.deleteLater()
                self.app.processEvents()

        # 10-output box starts taller than 1-output box, and 100-output box stays bounded (not 100 lines tall).
        self.assertGreater(heights[10], heights[1])
        self.assertLess(heights[100], 300)

        # Destination visibility disabled: no destinations widget, Copy Report omits Saved as.
        report_hidden = kim_job.build_batch_result(
            "Compress", [], [], [], statistics=stats, settings_summary=base_batch.settings_summary
        )
        report_hidden["succeeded"] = 2
        dlg_hidden = kim_job.batch_result_dialog(
            report_hidden,
            decision=hide_decision,
            outputs=(str(self.root / "a.jpg"), str(self.root / "b.jpg")),
        )
        try:
            self.assertIsNone(dlg_hidden.destinations)
            self.app.clipboard().clear()
            dlg_hidden.copy_report_button.click()
            self.app.processEvents()
            copied = self.app.clipboard().text()
            self.assertNotIn("Saved as:", copied)
        finally:
            dlg_hidden.close()
            dlg_hidden.deleteLater()
            self.app.processEvents()

    def test_exact_byte_count_units_match_between_gui_and_clipboard(self):
        opts = kca.CompressionOptions.from_args(*self.OPT_ARGS)
        batch = kcc.CompressionBatchResult(
            policy="create",
            options=opts,
            ok=2,
            original_bytes=1_289_748,
            output_bytes=644_874,
            measured=2,
            settings_summary="JPEG: quality 85, progressive",
        )
        stats = kc._compression_statistics_rows(batch)
        report = kim_job.build_batch_result(
            "Compress", [], [], [], statistics=stats, settings_summary=batch.settings_summary
        )
        report["succeeded"] = 2

        decision = kim_job.CompletionDecision(
            show_report=True,
            show_destinations=False,
            expand_details=False,
            notify=False,
            open_directories=(),
            play_sound=False,
        )
        dlg = kim_job.batch_result_dialog(report, decision=decision, outputs=())
        try:
            dlg.show()
            self.app.processEvents()

            for label, expected_value in stats:
                gui_label = dlg.statistic_labels[label]
                self.assertEqual(gui_label.text(), expected_value)
                if "bytes)" in expected_value:
                    self.assertFalse(gui_label.wordWrap())
                    needed_w = gui_label.fontMetrics().horizontalAdvance(expected_value)
                    self.assertGreaterEqual(gui_label.width(), needed_w)

            self.app.clipboard().clear()
            dlg.copy_report_button.click()
            self.app.processEvents()
            copied = self.app.clipboard().text()
            for label, expected_value in stats:
                self.assertIn(f"{label}: {expected_value}", copied)
                if "bytes)" in expected_value:
                    self.assertIn("bytes)", copied)
        finally:
            dlg.close()
            dlg.deleteLater()
            self.app.processEvents()

    def test_excluded_compression_review_thumbnails_protected_and_non_executable(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QDialog

        eligible = _make_image(self.root / "eligible.jpg", "JPEG", w=320, h=240)
        # 320x240 BMP: readable by Qt/ImageMagick, excluded from Compression.
        excluded_bmp = _make_image(self.root / "excluded.bmp", "BMP", w=320, h=240)
        excluded_bmp_id = tuple(source_token(excluded_bmp.lstat()))
        excluded_bmp2 = _make_image(self.root / "excluded2.bmp", "BMP", w=320, h=240)
        excluded_bmp2_id = tuple(source_token(excluded_bmp2.lstat()))
        # Mutated BMP: mutated AFTER its inventory thumbnail loads but BEFORE selection.
        late_mutated_bmp = _make_image(self.root / "late_mutated.bmp", "BMP", w=320, h=240)
        late_mutated_id = tuple(source_token(late_mutated_bmp.lstat()))
        # Malformed longer identity (>5 elements) must NOT be silently truncated.
        malformed_id_bmp = _make_image(self.root / "malformed_id.bmp", "BMP", w=160, h=120)
        bad_long_id = tuple(source_token(malformed_id_bmp.lstat())) + (999,)
        # Unreadable file: no identity -> no thumbnail.
        corrupt = self.root / "corrupt.bin"
        corrupt.write_bytes(b"not an image")

        excluded_entries = [
            {
                "source": str(excluded_bmp),
                "status": "error",
                "error": "BMP format is not supported for compression.",
                "identity": excluded_bmp_id,
            },
            {
                "source": str(excluded_bmp2),
                "status": "error",
                "error": "BMP format is not supported for compression.",
                "identity": excluded_bmp2_id,
            },
            {
                "source": str(late_mutated_bmp),
                "status": "error",
                "error": "BMP format is not supported for compression.",
                "identity": late_mutated_id,
            },
            {
                "source": str(malformed_id_bmp),
                "status": "error",
                "error": "BMP format is not supported for compression.",
                "identity": bad_long_id,
            },
            {
                "source": str(corrupt),
                "status": "error",
                "error": "Could not identify source image",
            },
        ]

        plan = kp.build_compression_plan(
            "create",
            "",
            "compressed",
            "suffix",
            self.OPT_ARGS,
            [str(eligible)],
            excluded_entries=excluded_entries,
            check_eligibility=True,
        )
        # Excluded sources never enter executable plan['entries'].
        self.assertEqual([e["source"] for e in plan["entries"]], [str(eligible)])

        records = kp.compression_review_records(plan)
        by_name = {Path(r[0]).name: r for r in records}
        self.assertEqual(by_name["excluded.bmp"][2], "Excluded")
        self.assertEqual(by_name["excluded.bmp"][4], excluded_bmp_id)
        # Malformed >5-element identity is rejected (not truncated).
        self.assertEqual(by_name["malformed_id.bmp"][4], ())
        self.assertEqual(by_name["corrupt.bin"][4], ())

        opts = kca.CompressionOptions.from_args(*self.OPT_ARGS)
        row_for = {Path(records[i][0]).name: i for i in range(len(records))}
        bmp_row = row_for["excluded.bmp"]
        bmp2_row = row_for["excluded2.bmp"]
        late_row = row_for["late_mutated.bmp"]
        malformed_row = row_for["malformed_id.bmp"]
        corrupt_row = row_for["corrupt.bin"]
        artifact_dir = self.root / "artifact_cache"
        observed = {}

        from kim_image_cache import OriginalImageCache
        from kim_review_ui import InventoryThumbnailScheduler

        cache = OriginalImageCache(maximum_bytes=512 * 1024)
        schedulers = []
        real_init = InventoryThumbnailScheduler.__init__

        def capture_scheduler(scheduler, *args, **kwargs):
            real_init(scheduler, *args, **kwargs)
            schedulers.append(scheduler)

        def _inspect_thumbnails(dialog):
            dialog.show()
            scheduler = next(
                item for item in schedulers if item.parent is dialog
            )

            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                self.app.processEvents()
                if all(
                    scheduler.is_loaded(records[row][0])
                    for row in (
                        bmp_row, bmp2_row, late_row,
                        malformed_row, corrupt_row,
                    )
                ):
                    break
                time.sleep(0.02)

            observed["bmp_icon_null"] = dialog.table.item(
                bmp_row, 0
            ).icon().isNull()
            observed["bmp2_icon_null"] = dialog.table.item(
                bmp2_row, 0
            ).icon().isNull()
            observed["late_icon_null"] = dialog.table.item(
                late_row, 0
            ).icon().isNull()
            observed["malformed_icon_null"] = dialog.table.item(
                malformed_row, 0
            ).icon().isNull()
            observed["corrupt_icon_null"] = dialog.table.item(
                corrupt_row, 0
            ).icon().isNull()

            observed["cache_bytes"] = cache.used_bytes

            for row in (bmp_row, bmp2_row, late_row):
                self.assertEqual(
                    dialog.table.item(row, 1).text(), "No output"
                )
                self.assertEqual(
                    dialog.table.item(row, 2).text(), "Excluded"
                )

            original = cache.get(excluded_bmp, excluded_bmp_id)
            observed["orig_size"] = (
                original.width(), original.height()
            )

            dialog.table.selectRow(bmp2_row)
            self.app.processEvents()
            cache.get(excluded_bmp2, excluded_bmp2_id)
            observed["cache_bytes_after_switch"] = cache.used_bytes

            # Re-request the thumbnail after changing its source.
            # A cached original must not bypass identity validation.
            _make_image(late_mutated_bmp, "BMP", w=64, h=64)

            with self.assertRaises((OSError, ValueError)):
                cache.get(late_mutated_bmp, late_mutated_id)

            from PySide6.QtGui import QIcon
            dialog.table.item(late_row, 0).setIcon(QIcon())
            scheduler.invalidate([str(late_mutated_bmp)])
            dialog.table.selectRow(late_row)
            scheduler.schedule()

            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                self.app.processEvents()
                if scheduler.is_loaded(str(late_mutated_bmp)):
                    break
                time.sleep(0.02)

            observed["late_settled"] = scheduler.is_loaded(
                str(late_mutated_bmp)
            )
            observed["late_mutated_icon_null"] = dialog.table.item(
                late_row, 0
            ).icon().isNull()

            return QDialog.Rejected

        with (
            patch.object(
                InventoryThumbnailScheduler, "__init__", capture_scheduler
            ),
            patch.object(
                kcr.CompressionReview, "exec", _inspect_thumbnails
            ),
        ):
            kcr.run_compression_review(
                plan,
                sources=[str(eligible)],
                affix="compressed",
                position="suffix",
                option_args=self.OPT_ARGS,
                policy="create",
                destination="",
                interactive=True,
                options=opts,
                cache_dir=self.root / "preview_cache",
                artifact_dir=artifact_dir,
                original_cache=cache,
            )

        self.assertFalse(observed["bmp_icon_null"])
        self.assertFalse(observed["bmp2_icon_null"])
        self.assertFalse(observed["late_icon_null"])
        self.assertTrue(observed["malformed_icon_null"])
        self.assertTrue(observed["corrupt_icon_null"])

        self.assertGreater(observed["cache_bytes"], 0)
        self.assertLessEqual(
            observed["cache_bytes"], cache.maximum_bytes
        )
        self.assertLessEqual(
            observed["cache_bytes_after_switch"], cache.maximum_bytes
        )
        self.assertGreater(observed["orig_size"][0], 72)
        self.assertGreater(observed["orig_size"][1], 54)
        self.assertTrue(observed["late_settled"])
        self.assertTrue(observed["late_mutated_icon_null"])
        self.assertTrue(schedulers)
        self.assertTrue(all(s.is_idle() for s in schedulers))

        # No compression artifact generated for any excluded BMP.
        if artifact_dir.exists():
            self.assertFalse(any("bmp" in p.name.lower() for p in artifact_dir.rglob("*")))

    def test_settings_to_plan_to_review_identity_propagation_and_close_cancellation(self):
        import threading
        from unittest.mock import patch
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog
        from kim_action_dialog import ActionDialog
        from kim_image_cache import OriginalImageCache

        eligible = _make_image(self.root / "ok.jpg", "JPEG", w=320, h=240)
        excluded_bmp = _make_image(self.root / "blocked.bmp", "BMP", w=320, h=240)

        real_action_exec = ActionDialog.exec

        def _auto_accept_settings(dialog):
            def _poll():
                if dialog.worker is None and (
                    dialog.compression_type.count() > 0 or dialog.header_errors
                ):
                    dialog.accept()
                    return
                QTimer.singleShot(20, _poll)

            QTimer.singleShot(20, _poll)
            return real_action_exec(dialog)

        with patch.object(ActionDialog, "exec", _auto_accept_settings):
            outcome = kc.run_compression_settings(
                "custom", [str(eligible), str(excluded_bmp)]
            )

        self.assertIsNotNone(outcome)
        self.assertEqual(list(outcome.approved_files), [str(eligible)])
        self.assertEqual(len(outcome.excluded_entries), 1)
        excluded_entry = outcome.excluded_entries[0]
        self.assertEqual(excluded_entry["source"], str(excluded_bmp))
        self.assertEqual(
            excluded_entry.get("identity"),
            tuple(source_token(excluded_bmp.lstat())),
        )

        opt_args = [
            str(outcome.options.jpeg_quality),
            str(outcome.options.webp_quality),
            str(outcome.options.avif_quality),
            str(outcome.options.png_level),
            outcome.options.jpeg_scan,
            "true" if outcome.options.jpeg_optimize else "false",
        ]
        # Build real plan from Settings outcome and verify Review close cancels active selected-image work.
        plan = kp.build_compression_plan(
            "create",
            "",
            "compressed",
            "suffix",
            opt_args,
            list(outcome.approved_files),
            expected_identities=outcome.expected_identities,
            inspected_formats=outcome.inspected_formats,
            inspected_auxiliary=outcome.inspected_auxiliary,
            excluded_entries=outcome.excluded_entries,
            check_eligibility=True,
        )
        self.assertEqual([e["source"] for e in plan["entries"]], [str(eligible)])

        from kim_review_ui import InventoryThumbnailScheduler

        started = threading.Event()
        cancelled = threading.Event()
        exited = threading.Event()
        schedulers = []

        real_get = OriginalImageCache.get
        real_init = InventoryThumbnailScheduler.__init__

        def capture_scheduler(scheduler, *args, **kwargs):
            real_init(scheduler, *args, **kwargs)
            schedulers.append(scheduler)

        def slow_get(self_cache, source, expected):
            if Path(source).name != "blocked.bmp":
                return real_get(self_cache, source, expected)

            from kim_process import checkpoint
            started.set()
            try:
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    checkpoint()
                    time.sleep(0.01)
                return real_get(self_cache, source, expected)
            except ValueError:
                cancelled.set()
                raise
            finally:
                exited.set()

        real_review_exec = kcr.CompressionReview.exec

        def _select_and_close(dialog):
            def _trigger():
                dialog.table.selectRow(1)
                deadline = time.monotonic() + 3.0
                while not started.is_set() and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.01)
                dialog.reject()

            QTimer.singleShot(20, _trigger)
            return real_review_exec(dialog)

        with (
            patch.object(OriginalImageCache, "get", slow_get),
            patch.object(
                InventoryThumbnailScheduler, "__init__", capture_scheduler
            ),
            patch.object(kcr.CompressionReview, "exec", _select_and_close),
        ):
            rev = kcr.run_compression_review(
                plan,
                sources=list(outcome.approved_files),
                affix="compressed",
                position="suffix",
                option_args=opt_args,
                policy="create",
                destination="",
                interactive=True,
                options=outcome.options,
                cache_dir=self.root / "p_cache",
                artifact_dir=self.root / "a_cache",
            )

        self.assertEqual(rev.action, "cancel")
        self.assertTrue(started.is_set())
        self.assertTrue(cancelled.is_set())
        self.assertTrue(exited.is_set())
        self.assertTrue(schedulers)
        self.assertTrue(all(s.is_idle() for s in schedulers))
        if outcome.settings_dialog is not None:
            outcome.settings_dialog.close()
            outcome.settings_dialog.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
