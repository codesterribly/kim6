"""Focused regression tests for Web Export planned-image previews."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_BIN = Path(__file__).resolve().parents[1] / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog

from kim_review_ui import ImageReviewComparison, RecipeReviewPreview


def _wait_until(predicate, timeout_ms=10000):
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(25)
    elapsed = [0]

    def tick():
        elapsed[0] += 25
        if predicate() or elapsed[0] >= timeout_ms:
            timer.stop()
            loop.quit()

    timer.timeout.connect(tick)
    timer.start()
    loop.exec()
    return bool(predicate())


class WebExportPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_sample_png(self, path, size=(320, 200), color="#336699"):
        image = QImage(size[0], size[1], QImage.Format_RGB32)
        image.fill(QColor(color))
        self.assertTrue(image.save(str(path), "PNG"))
        return path

    def _plan_web_export(self, source, *, fmt="jpeg", size=640, quality=80):
        import kim_recipe_core as core

        recipe = core.web_export_recipe(fmt, size, quality=quality)
        rows = core.preview(recipe, [str(source)], number_collisions=True)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertIsNotNone(row.approved, f"Unexpected problems: {row.problems}")
        return row

    def test_renders_original_and_planned_preview_with_format_and_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self._make_sample_png(root / "sample.png", (320, 200))
            before = source.read_bytes()
            before_stat = source.stat()

            row = self._plan_web_export(source, fmt="jpeg", size=640, quality=80)
            dialog = QDialog()
            comparison = ImageReviewComparison(dialog)
            comparison.resize(640, 240)
            preview = RecipeReviewPreview(dialog, comparison)

            preview.request(
                row,
                orig_dims=(320, 200),
                planned_dims=(320, 200),
                fmt="JPEG",
            )
            self.assertTrue(
                _wait_until(
                    lambda: (
                        not comparison.canvases[0].image.isNull()
                        and not comparison.canvases[1].image.isNull()
                    )
                ),
                f"Preview did not finish: {comparison.canvases[1].message}",
            )
            self.assertIn("Original: 320 × 200", comparison.labels[0].text())
            self.assertIn("Planned: 320 × 200", comparison.labels[1].text())
            self.assertIn("JPEG", comparison.labels[1].text())
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual(source.stat().st_mtime_ns, before_stat.st_mtime_ns)
            dialog.reject()

    def test_blocked_or_skipped_row_clears_planned_without_encoding(self):
        dialog = QDialog()
        comparison = ImageReviewComparison(dialog)
        preview = RecipeReviewPreview(dialog, comparison)

        with patch("kim_review_ui.ReviewPreviewTask") as task_cls:
            preview.request(
                None,
                original_only_reason="Skipped: animated image",
                orig_dims=(100, 100),
                planned_dims=None,
                fmt="GIF",
            )
            task_cls.assert_not_called()

        self.assertTrue(comparison.canvases[1].image.isNull())
        self.assertEqual(comparison.canvases[1].message, "Skipped: animated image")
        dialog.reject()

    def test_stale_result_rejected_and_settings_change_invalidates_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self._make_sample_png(root / "sample.png", (320, 200))
            row_jpeg = self._plan_web_export(source, fmt="jpeg", size=640, quality=80)
            row_png = self._plan_web_export(source, fmt="png", size=1200, quality=80)

            dialog = QDialog()
            comparison = ImageReviewComparison(dialog)
            comparison.resize(640, 240)
            preview = RecipeReviewPreview(dialog, comparison)

            # Seed cache with JPEG key.
            dummy_orig = QImage(10, 10, QImage.Format_RGB32)
            dummy_plan = QImage(10, 10, QImage.Format_RGB32)
            preview.request(row_jpeg, orig_dims=(320, 200), planned_dims=(120, 75), fmt="JPEG")
            jpeg_key = preview.requested[6]
            preview.timer.stop()
            preview.cache[jpeg_key] = (dummy_orig, dummy_plan, 1234)

            # Requesting a different recipe (PNG, size 100) must NOT hit JPEG cache.
            preview.request(row_png, orig_dims=(320, 200), planned_dims=(100, 63), fmt="PNG")
            png_key = preview.requested[6]
            self.assertNotEqual(jpeg_key, png_key)
            self.assertEqual(comparison.canvases[1].message, "Generating planned preview…")

            # Clear increments generation and cancels pending request.
            old_generation = preview.generation
            preview.clear("Cancelled")
            self.assertGreater(preview.generation, old_generation)
            self.assertIsNone(preview.requested)
            self.assertTrue(comparison.canvases[1].image.isNull())
            dialog.reject()

    def test_cache_is_bounded_and_source_change_invalidates_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self._make_sample_png(root / "sample.png", (200, 150))
            row = self._plan_web_export(source, fmt="jpeg", size=640, quality=80)

            dialog = QDialog()
            comparison = ImageReviewComparison(dialog)
            preview = RecipeReviewPreview(dialog, comparison)
            self.assertEqual(preview.maximum_cached, 4)

            # Mutate the source after planning: cached entry must be rejected.
            preview.request(row, orig_dims=(200, 150), planned_dims=(100, 75), fmt="JPEG")
            key = preview.requested[6]
            preview.timer.stop()
            preview.cache[key] = (
                QImage(8, 8, QImage.Format_RGB32),
                QImage(8, 8, QImage.Format_RGB32),
                512,
            )

            self._make_sample_png(source, (220, 150), color="#993333")
            preview.request(row, orig_dims=(200, 150), planned_dims=(100, 75), fmt="JPEG")
            self.assertNotIn(key, preview.cache)
            self.assertIn("changed", comparison.canvases[1].message.casefold())
            dialog.reject()

    def test_blocked_entry_loads_original_without_invoking_encoder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self._make_sample_png(root / "blocked.png", (200, 150))
            dialog = QDialog()
            comparison = ImageReviewComparison(dialog)
            comparison.resize(640, 240)
            preview = RecipeReviewPreview(dialog, comparison)

            with patch("kim_recipe_core.handler") as mock_handler:
                preview.request(
                    None,
                    original_only_reason="Skipped: animated image",
                    orig_dims=(200, 150),
                    planned_dims=None,
                    fmt="GIF",
                    source_path=str(source),
                )
                self.assertTrue(
                    _wait_until(lambda: not comparison.canvases[0].image.isNull())
                )
                mock_handler.assert_not_called()

            self.assertTrue(comparison.canvases[1].image.isNull())
            self.assertEqual(comparison.canvases[1].message, "Skipped: animated image")
            dialog.reject()

    def test_clear_retains_worker_ownership_and_prevents_overlap(self):
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s1 = self._make_sample_png(root / "one.png", (160, 120))
            s2 = self._make_sample_png(root / "two.png", (160, 120), color="#993333")
            r1 = self._plan_web_export(s1, fmt="jpeg", size=640, quality=80)
            r2 = self._plan_web_export(s2, fmt="jpeg", size=640, quality=80)

            dialog = QDialog()
            comparison = ImageReviewComparison(dialog)
            comparison.resize(640, 240)
            preview = RecipeReviewPreview(dialog, comparison)

            started = threading.Event()
            release = threading.Event()
            active = [0]
            max_active = [0]
            lock = threading.Lock()

            import kim_recipe_core as core
            orig_handler = core.handler

            def slow_handler(media):
                h = orig_handler(media)

                class _Wrapped:
                    def execute(self, *args, **kwargs):
                        with lock:
                            active[0] += 1
                            max_active[0] = max(max_active[0], active[0])
                        started.set()
                        release.wait(timeout=5)
                        try:
                            return h.execute(*args, **kwargs)
                        finally:
                            with lock:
                                active[0] -= 1

                return _Wrapped()

            with patch("kim_recipe_core.handler", side_effect=slow_handler):
                preview.request(r1, orig_dims=(160, 120), planned_dims=(160, 120), fmt="JPEG")
                self.assertTrue(_wait_until(started.is_set, timeout_ms=5000))
                first_worker = preview.worker
                self.assertIsNotNone(first_worker)

                # Clear must keep owning the active worker until it finishes.
                preview.clear("Updating…")
                self.assertIs(preview.worker, first_worker)

                # Overlapping request must not launch a second concurrent worker.
                preview.request(r2, orig_dims=(160, 120), planned_dims=(160, 120), fmt="JPEG")
                self.assertIs(preview.worker, first_worker)
                release.set()

                self.assertTrue(
                    _wait_until(
                        lambda: (
                            preview.worker is None
                            and not comparison.canvases[1].image.isNull()
                        ),
                        timeout_ms=10000,
                    )
                )
            self.assertEqual(max_active[0], 1)
            dialog.reject()

    def test_mismatched_output_dimensions_or_format_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self._make_sample_png(root / "sample.png", (320, 200))
            row = self._plan_web_export(source, fmt="jpeg", size=640, quality=80)

            dialog = QDialog()
            comparison = ImageReviewComparison(dialog)
            comparison.resize(640, 240)
            preview = RecipeReviewPreview(dialog, comparison)

            # Wrong expected dimensions must reject the rendered preview.
            preview.request(row, orig_dims=(320, 200), planned_dims=(999, 999), fmt="JPEG")
            self.assertTrue(
                _wait_until(lambda: "mismatch" in comparison.canvases[1].message.casefold())
            )
            self.assertTrue(comparison.canvases[1].image.isNull())

            # Wrong actual encoded format must reject independently of dimensions.
            import kim_recipe_core as core
            orig_handler = core.handler

            class _WrongFormatHandler:
                def execute(self, src_path, out_path, steps, state):
                    # Write a PNG file even though recipe expects JPEG.
                    self._save_png(out_path)

                @staticmethod
                def _save_png(out_path):
                    img = QImage(320, 200, QImage.Format_RGB32)
                    img.fill(QColor("#228844"))
                    img.save(str(out_path), "PNG")

            with patch("kim_recipe_core.handler", return_value=_WrongFormatHandler()):
                preview.request(row, orig_dims=(320, 200), planned_dims=(320, 200), fmt="JPEG")
                self.assertTrue(
                    _wait_until(lambda: "format mismatch" in comparison.canvases[1].message.casefold())
                )
            self.assertTrue(comparison.canvases[1].image.isNull())
            dialog.reject()

    def test_genuine_cache_hit_and_destination_only_change_reuse_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest_a = root / "dest_a"
            dest_b = root / "dest_b"
            dest_a.mkdir()
            dest_b.mkdir()
            source = self._make_sample_png(root / "sample.png", (320, 200))

            import kim_recipe_core as core
            rec_a = core.web_export_recipe("jpeg", 640, quality=80, destination=str(dest_a))
            rec_b = core.web_export_recipe("jpeg", 640, quality=80, destination=str(dest_b))
            row_a = core.preview(rec_a, [str(source)], number_collisions=True)[0]
            row_b = core.preview(rec_b, [str(source)], number_collisions=True)[0]

            dialog = QDialog()
            comparison = ImageReviewComparison(dialog)
            comparison.resize(640, 240)
            preview = RecipeReviewPreview(dialog, comparison)

            # Cold render encodes once.
            preview.request(row_a, orig_dims=(320, 200), planned_dims=(320, 200), fmt="JPEG")
            self.assertTrue(
                _wait_until(lambda: not comparison.canvases[1].image.isNull())
            )

            # Destination-only change hits cache with ZERO encoder calls.
            with patch("kim_recipe_core.handler") as mock_handler:
                preview.request(row_b, orig_dims=(320, 200), planned_dims=(320, 200), fmt="JPEG")
                mock_handler.assert_not_called()
            self.assertFalse(comparison.canvases[1].image.isNull())
            dialog.reject()

    def test_original_preview_arrives_while_planned_encode_runs(self):
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self._make_sample_png(root / "slow.png", (240, 180))
            row = self._plan_web_export(source, fmt="jpeg", size=640, quality=80)

            dialog = QDialog()
            comparison = ImageReviewComparison(dialog)
            comparison.resize(640, 240)
            preview = RecipeReviewPreview(dialog, comparison)

            release = threading.Event()
            in_encode = threading.Event()
            import kim_recipe_core as core
            orig_handler = core.handler

            def blocked_handler(media):
                h = orig_handler(media)

                class _Wrapped:
                    def execute(self, *args, **kwargs):
                        in_encode.set()
                        release.wait(timeout=5)
                        return h.execute(*args, **kwargs)

                return _Wrapped()

            with patch("kim_recipe_core.handler", side_effect=blocked_handler):
                preview.request(row, orig_dims=(240, 180), planned_dims=(240, 180), fmt="JPEG")
                self.assertTrue(_wait_until(in_encode.is_set, timeout_ms=5000))
                # Original canvas must populate BEFORE encoding finishes!
                self.assertTrue(
                    _wait_until(lambda: not comparison.canvases[0].image.isNull(), timeout_ms=5000)
                )
                self.assertTrue(comparison.canvases[1].image.isNull())
                release.set()
                self.assertTrue(
                    _wait_until(lambda: not comparison.canvases[1].image.isNull(), timeout_ms=10000)
                )
            dialog.reject()

    def test_original_only_source_mutation_invalidates_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self._make_sample_png(root / "mut.png", (180, 120))
            dialog = QDialog()
            comparison = ImageReviewComparison(dialog)
            comparison.resize(640, 240)
            preview = RecipeReviewPreview(dialog, comparison)

            preview.request(
                None,
                original_only_reason="Skipped: test",
                orig_dims=(180, 120),
                source_path=str(source),
            )
            self.assertTrue(_wait_until(lambda: not comparison.canvases[0].image.isNull()))

            # Mutate source on disk -> cached original-only entry must invalidate.
            self._make_sample_png(source, (200, 120), color="#aa2222")
            preview.request(
                None,
                original_only_reason="Skipped: test",
                orig_dims=(180, 120),
                source_path=str(source),
            )
            self.assertIn("changed", comparison.canvases[1].message.casefold())
            dialog.reject()

    def test_preview_dialog_webexport_mounts_comparison_widget_only_for_webexport(self):
        from kim_preview_ui import qt_classes

        PreviewDialog = qt_classes()[2]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self._make_sample_png(root / "photo.png", (240, 160))
            import kim_recipe_core as core

            recipe = core.web_export_recipe("jpeg", 640, quality=80)
            spec = {
                "operation": "webexport",
                "policy": "create",
                "files": [str(source)],
                "seeds": [str(source)],
                "config": {
                    "recipe": recipe,
                    "format": "jpeg",
                    "directory": "",
                    "return_to_settings": "true",
                },
            }
            dialog = PreviewDialog(spec)
            self.assertIsNotNone(dialog.webexport_comparison)
            self.assertIsNotNone(dialog.webexport_preview)
            self.assertIsNotNone(dialog.webexport_splitter)
            self.assertIsNone(dialog.back_button)
            self.assertFalse(dialog.webexport_final_review)
            self.assertIn("Review Changes", dialog.apply.text())

            final_spec = dict(spec, webexport_final_review=True)
            final = PreviewDialog(final_spec, dialog)

            try:
                self.assertTrue(final.webexport_final_review)
                self.assertIsNotNone(final.webexport_comparison)
                self.assertIsNotNone(final.webexport_preview)
                self.assertIsNotNone(final.webexport_splitter)
                self.assertIsNotNone(final.back_button)
                self.assertIn("Apply Changes", final.apply.text())
                self.assertIn("Review Changes", final.windowTitle())
            finally:
                final.reject()
                final.deleteLater()
            dialog.close()
            dialog.reject()
            if dialog.worker is not None:
                dialog.worker.requestInterruption()
                dialog.worker.wait()



if __name__ == "__main__":
    unittest.main()
