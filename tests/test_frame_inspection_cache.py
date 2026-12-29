"""Focused tests for invocation-private in-memory FrameInspectionCache (IM04)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_BIN = REPO_ROOT / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))

import kim_image_encoding as encoding
import kim_preview as preview
from kim_process import ProcessCancelled, inspection_context


def _create_image(path: Path, size: str = "16x12", color: str = "red") -> Path:
    magick = shutil.which("magick")
    if not magick:
        raise unittest.SkipTest("ImageMagick 'magick' is required")
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [magick, "-size", size, f"xc:{color}", str(path)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return path


def _create_multiframe_gif(path: Path) -> Path:
    magick = shutil.which("magick")
    if not magick:
        raise unittest.SkipTest("ImageMagick 'magick' is required")
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            magick,
            "-delay", "10",
            "-size", "16x12", "xc:red",
            "-size", "16x12", "xc:blue",
            "-size", "16x12", "xc:green",
            str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return path


class FrameInspectionCacheTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kim-im04-test-")
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_cache_hit_miss_and_return_formats(self):
        source = _create_image(self.root / "sample.jpg", "32x20")
        cache = preview.FrameInspectionCache()

        calls = []
        real_inspect = encoding.inspect_protected_image

        def spy_inspect(*args, **kwargs):
            calls.append((args, kwargs))
            return real_inspect(*args, **kwargs)

        with patch.object(encoding, "inspect_protected_image", side_effect=spy_inspect):
            stamp1, records1 = preview.cached_frame_inspection(
                source, cache, include_records=True
            )
            stamp2, records2 = preview.cached_frame_inspection(
                source, cache, include_records=True
            )
            stamp3, lines3 = preview.cached_frame_inspection(
                source, cache, include_records=False
            )

        self.assertEqual(len(calls), 1)
        self.assertEqual(stamp1, stamp2)
        self.assertEqual(stamp1, stamp3)
        self.assertEqual(records1, records2)
        self.assertEqual(records1, (("JPEG", 32, 20, "Undefined"),))
        self.assertEqual(lines3, ["32 20 Undefined"])
        self.assertEqual(cache.misses, 1)
        self.assertEqual(cache.hits, 2)
        self.assertEqual(len(cache), 1)
        self.assertEqual(cache.total_frames, 1)
        self.assertFalse(list(self.root.rglob("resize-frames-*.json")))

    def test_source_mutation_invalidates_cache_entry(self):
        source = _create_image(self.root / "mutate.png", "20x10")
        cache = preview.FrameInspectionCache()

        stamp1, records1 = preview.cached_frame_inspection(
            source, cache, include_records=True
        )
        self.assertEqual(records1[0][1:3], (20, 10))
        self.assertEqual(cache.misses, 1)

        # Mutate the source image dimensions and content in place.
        _create_image(source, "40x30", color="blue")

        stamp2, records2 = preview.cached_frame_inspection(
            source, cache, include_records=True
        )
        self.assertNotEqual(stamp1, stamp2)
        self.assertEqual(records2[0][1:3], (40, 30))
        self.assertEqual(cache.misses, 2)
        self.assertEqual(cache.hits, 0)
        self.assertEqual(len(cache), 1)
        self.assertEqual(cache.total_frames, 1)

    def test_source_changed_during_inspection_not_cached(self):
        source = _create_image(self.root / "race.png", "16x16")
        cache = preview.FrameInspectionCache()
        real_inspect = encoding.inspect_protected_image

        def mutating_inspect(*args, **kwargs):
            result = real_inspect(*args, **kwargs)
            _create_image(source, "24x24", color="green")
            return result

        with patch.object(
            encoding, "inspect_protected_image", side_effect=mutating_inspect
        ):
            with self.assertRaisesRegex(ValueError, "Source changed during frame inspection"):
                preview.cached_frame_inspection(source, cache, include_records=True)

        self.assertEqual(len(cache), 0)
        self.assertEqual(cache.total_frames, 0)

    def test_alias_and_path_identity_behavior(self):
        real_dir = self.root / "real"
        alias_dir = self.root / "alias"
        source = _create_image(real_dir / "photo.jpg", "28x14")
        alias_dir.symlink_to(real_dir)
        aliased_source = alias_dir / "photo.jpg"

        cache = preview.FrameInspectionCache()
        calls = []
        real_inspect = encoding.inspect_protected_image

        def spy_inspect(*args, **kwargs):
            calls.append(args[0])
            return real_inspect(*args, **kwargs)

        with patch.object(encoding, "inspect_protected_image", side_effect=spy_inspect):
            stamp_real, rec_real = preview.cached_frame_inspection(
                source, cache, include_records=True
            )
            stamp_alias, rec_alias = preview.cached_frame_inspection(
                aliased_source, cache, include_records=True
            )
            # Re-reading both aliases hits their respective logical path keys.
            preview.cached_frame_inspection(source, cache, include_records=True)
            preview.cached_frame_inspection(aliased_source, cache, include_records=True)

        self.assertEqual(stamp_real, stamp_alias)
        self.assertEqual(rec_real, rec_alias)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(cache), 2)
        self.assertEqual(cache.hits, 2)

        # Direct symlink to a file remains rejected.
        file_link = self.root / "direct-link.jpg"
        file_link.symlink_to(source)
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            preview.cached_frame_inspection(file_link, cache, include_records=True)

    def test_mixed_format_and_multiframe_observations_and_fallback(self):
        jpg = _create_image(self.root / "a.jpg", "18x12")
        png = _create_image(self.root / "b.png", "22x14")
        webp = _create_image(self.root / "c.webp", "26x16")
        gif = _create_multiframe_gif(self.root / "anim.gif")

        cache = preview.FrameInspectionCache()

        _, r_jpg = preview.cached_frame_inspection(jpg, cache, include_records=True)
        _, r_png = preview.cached_frame_inspection(png, cache, include_records=True)
        _, r_webp = preview.cached_frame_inspection(webp, cache, include_records=True)
        _, r_gif = preview.cached_frame_inspection(gif, cache, include_records=True)

        self.assertEqual(r_jpg[0][:3], ("JPEG", 18, 12))
        self.assertEqual(r_png[0][:3], ("PNG", 22, 14))
        self.assertEqual(r_webp[0][:3], ("WEBP", 26, 16))
        self.assertEqual(len(r_gif), 3)
        self.assertTrue(all(f[:3] == ("GIF", 16, 12) for f in r_gif))
        self.assertEqual(len(cache), 4)
        self.assertEqual(cache.total_frames, 6)

        # Header-inspection failure falls back to full_decode=True and caches result.
        fallback_calls = []

        def fake_inspect(path, token, **kwargs):
            fallback_calls.append(bool(kwargs.get("full_decode")))
            if not kwargs.get("full_decode"):
                raise ValueError("header unavailable")
            return [("PNG", 22, 14, "TopLeft")]

        fresh_cache = preview.FrameInspectionCache()
        with patch.object(encoding, "inspect_protected_image", side_effect=fake_inspect):
            _, rec = preview.cached_frame_inspection(png, fresh_cache, include_records=True)
            _, rec_cached = preview.cached_frame_inspection(png, fresh_cache, include_records=True)

        self.assertEqual(fallback_calls, [False, True])
        self.assertEqual(rec, (("PNG", 22, 14, "TopLeft"),))
        self.assertEqual(rec_cached, rec)

    def test_cancellation_propagates_on_miss_and_hit(self):
        source = _create_image(self.root / "cancel.png", "16x16")
        cache = preview.FrameInspectionCache()

        # Cancelled before miss.
        with inspection_context(cancelled=lambda: True):
            with self.assertRaises(ProcessCancelled):
                preview.cached_frame_inspection(source, cache, include_records=True)
        self.assertEqual(len(cache), 0)

        # Populate cache, then cancel before hit.
        preview.cached_frame_inspection(source, cache, include_records=True)
        self.assertEqual(len(cache), 1)
        with inspection_context(cancelled=lambda: True):
            with self.assertRaises(ProcessCancelled):
                preview.cached_frame_inspection(source, cache, include_records=True)

        # ProcessCancelled inside inspect_protected_image does not fall back or cache.
        fresh_cache = preview.FrameInspectionCache()
        calls = []

        def cancel_inspect(*args, **kwargs):
            calls.append(kwargs.get("full_decode", False))
            raise ProcessCancelled("cancelled")

        with patch.object(encoding, "inspect_protected_image", side_effect=cancel_inspect):
            with self.assertRaises(ProcessCancelled):
                preview.cached_frame_inspection(source, fresh_cache, include_records=True)

        self.assertEqual(calls, [False])
        self.assertEqual(len(fresh_cache), 0)

    def test_concurrent_access_thread_safety(self):
        sources = [
            _create_image(self.root / f"c_{i}.png", f"{16 + i}x12")
            for i in range(12)
        ]
        cache = preview.FrameInspectionCache(max_entries=100)

        def worker(idx: int):
            src = sources[idx % len(sources)]
            _, rec = preview.cached_frame_inspection(src, cache, include_records=True)
            return rec[0][1]

        with ThreadPoolExecutor(max_workers=8) as pool:
            widths = list(pool.map(worker, range(64)))

        expected = [16 + (i % len(sources)) for i in range(64)]
        self.assertEqual(widths, expected)
        self.assertEqual(len(cache), len(sources))
        self.assertEqual(cache.total_frames, len(sources))
        self.assertGreater(cache.hits, 0)

    def test_invocation_isolation_and_no_disk_files(self):
        source = _create_image(self.root / "iso.jpg", "20x20")
        cache_a = preview.FrameInspectionCache()
        cache_b = preview.FrameInspectionCache()

        preview.cached_frame_inspection(source, cache_a, include_records=True)
        self.assertEqual(len(cache_a), 1)
        self.assertEqual(len(cache_b), 0)

        # Second invocation cache starts cold.
        preview.cached_frame_inspection(source, cache_b, include_records=True)
        self.assertEqual(cache_b.misses, 1)
        self.assertEqual(cache_b.hits, 0)

        cache_a.clear()
        self.assertEqual(len(cache_a), 0)
        self.assertEqual(cache_a.total_frames, 0)
        self.assertEqual(len(cache_b), 1)

        # Passing a directory path fails closed rather than writing disk JSON.
        with self.assertRaises(TypeError):
            preview.cached_frame_inspection(source, self.root, include_records=True)

        # None disables caching cleanly without writing files.
        _, rec = preview.cached_frame_inspection(source, None, include_records=True)
        self.assertEqual(rec[0][:3], ("JPEG", 20, 20))
        self.assertFalse(list(self.root.rglob("resize-frames-*.json")))

    def test_bounded_eviction_by_entries_and_frames(self):
        cache = preview.FrameInspectionCache(max_entries=3, max_frames=5)
        stamp = (1, 2, 3, 4, 5, 6, 1)

        cache.put("/a.jpg", stamp, (("JPEG", 10, 10, "Undefined"),))
        cache.put("/b.jpg", stamp, (("JPEG", 10, 10, "Undefined"),))
        cache.put("/c.jpg", stamp, (("JPEG", 10, 10, "Undefined"),))
        # Touch /a.jpg so /b.jpg becomes LRU.
        self.assertIsNotNone(cache.get("/a.jpg", stamp))
        cache.put("/d.jpg", stamp, (("JPEG", 10, 10, "Undefined"),))

        self.assertEqual(len(cache), 3)
        self.assertEqual(cache.evictions, 1)
        self.assertIsNone(cache.get("/b.jpg", stamp))
        self.assertIsNotNone(cache.get("/a.jpg", stamp))

        # Inserting a 4-frame entry evicts oldest entries until total_frames <= 5.
        four_frames = tuple(("GIF", 10, 10, "Undefined") for _ in range(4))
        self.assertTrue(cache.put("/anim.gif", stamp, four_frames))
        self.assertLessEqual(cache.total_frames, 5)
        self.assertIsNotNone(cache.get("/anim.gif", stamp))

        # Entry larger than max_frames is skipped cleanly.
        six_frames = tuple(("GIF", 10, 10, "Undefined") for _ in range(6))
        self.assertFalse(cache.put("/huge.gif", stamp, six_frames))

    def test_settings_worker_and_review_share_in_memory_cache_without_disk_files(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialog, QPushButton
        import kim_action_dialog as kad

        app = QApplication.instance() or QApplication([])
        source = _create_image(self.root / "shared.jpg", "40x20")
        out_dir = self.root / "out"
        out_dir.mkdir()
        cache = preview.FrameInspectionCache()

        inspect_calls = []
        real_inspect = encoding.inspect_protected_image

        def spy_inspect(*args, **kwargs):
            inspect_calls.append(args[0])
            return real_inspect(*args, **kwargs)

        with patch.object(encoding, "inspect_protected_image", side_effect=spy_inspect):
            # Step 1: Settings SourceHeaders worker populates frame_cache.
            dialog = kad.ActionDialog("resize", [str(source)], frame_cache=cache)
            try:
                worker = getattr(dialog, "worker", None)
                if worker is not None:
                    worker.wait(5000)
                app.processEvents()
            finally:
                dialog.close()
                dialog.deleteLater()
                app.processEvents()

            self.assertEqual(len(inspect_calls), 1)
            self.assertEqual(len(cache), 1)
            self.assertEqual(cache.misses, 1)

            # Step 2: resize_output_review reuses the populated frame_cache with 0 new probes.
            records, seeds = preview.build_resize_records(
                [(str(source), "", "Ready", "")], str(out_dir), "resized", "suffix"
            )
            orig_exec = QDialog.exec

            def auto_approve(dlg):
                attempts = [0]

                def step():
                    attempts[0] += 1
                    if attempts[0] > 100:
                        dlg.reject()
                        return
                    for btn in dlg.findChildren(QPushButton):
                        if "apply" in btn.text().replace("&", "").casefold() and btn.isEnabled():
                            btn.click()
                            return
                    QTimer.singleShot(20, step)

                QTimer.singleShot(20, step)
                return orig_exec(dlg)

            with patch.object(QDialog, "exec", auto_approve):
                outcome = kad.resize_output_review(
                    records,
                    seeds,
                    cache,
                    str(out_dir),
                    "20x10",
                    "Lanczos",
                    False,
                )

        self.assertEqual(outcome["status"], "approved")
        self.assertEqual(len(inspect_calls), 1)
        self.assertGreaterEqual(cache.hits, 1)
        self.assertFalse(list(self.root.rglob("resize-frames-*.json")))

    def test_nested_record_immutability_in_frame_inspection_cache(self):
        cache = preview.FrameInspectionCache()
        stamp = (1, 2, 3, 4, 5, 6, 1)
        inner = ["JPEG", 640, 480, "TopLeft"]
        cache.put("/photo.jpg", stamp, [inner])

        # Mutating the caller's inner list must not corrupt the cached observation.
        inner[1] = 9999
        cached = cache.get("/photo.jpg", stamp)
        self.assertEqual(cached, (("JPEG", 640, 480, "TopLeft"),))
        with self.assertRaises(TypeError):
            cached[0][1] = 123

    def test_back_to_settings_destination_change_and_clean_worker_shutdown(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialog, QPushButton
        import kim_action_dialog as kad

        app = QApplication.instance() or QApplication([])
        source = _create_image(self.root / "hop.jpg", "48x24")
        out_a = self.root / "out_a"
        out_b = self.root / "out_b"
        out_a.mkdir()
        out_b.mkdir()
        cache = preview.FrameInspectionCache()

        inspect_calls = []
        real_inspect = encoding.inspect_protected_image

        def spy_inspect(*args, **kwargs):
            inspect_calls.append(args[0])
            return real_inspect(*args, **kwargs)

        with patch.object(encoding, "inspect_protected_image", side_effect=spy_inspect):
            # 1. Initial Settings populates cache and shuts down worker cleanly.
            d1 = kad.ActionDialog("resize", [str(source)], frame_cache=cache)
            try:
                if getattr(d1, "worker", None) is not None:
                    self.assertTrue(d1.worker.wait(5000))
                app.processEvents()
            finally:
                d1.close()
                d1.deleteLater()
                app.processEvents()
            self.assertEqual(len(inspect_calls), 1)

            # 2. Back-to-Settings hop reuses cache with 0 new probes.
            d2 = kad.ActionDialog("resize", [str(source)], frame_cache=cache)
            try:
                if getattr(d2, "worker", None) is not None:
                    self.assertTrue(d2.worker.wait(5000))
                app.processEvents()
            finally:
                d2.close()
                d2.deleteLater()
                app.processEvents()
            self.assertEqual(len(inspect_calls), 1)
            self.assertGreaterEqual(cache.hits, 1)

            # 3. Review with destination A -> then destination B reuses cache with 0 new probes.
            orig_exec = QDialog.exec

            def auto_approve(dlg):
                attempts = [0]

                def step():
                    attempts[0] += 1
                    if attempts[0] > 100:
                        dlg.reject()
                        return
                    for btn in dlg.findChildren(QPushButton):
                        if "apply" in btn.text().replace("&", "").casefold() and btn.isEnabled():
                            btn.click()
                            return
                    QTimer.singleShot(20, step)

                QTimer.singleShot(20, step)
                return orig_exec(dlg)

            for dest in (out_a, out_b):
                records, seeds = preview.build_resize_records(
                    [(str(source), "", "Ready", "")], str(dest), "resized", "suffix"
                )
                with patch.object(QDialog, "exec", auto_approve):
                    outcome = kad.resize_output_review(
                        records, seeds, cache, str(dest), "24x12", "Lanczos", False
                    )
                self.assertEqual(outcome["status"], "approved")
                self.assertEqual(outcome["destination"], str(dest))

        self.assertEqual(len(inspect_calls), 1)
        self.assertGreaterEqual(cache.hits, 3)
        cache.clear()
        self.assertEqual(len(cache), 0)
        self.assertEqual(cache.total_frames, 0)


class SharedHeaderObservationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_multiframe_header_projections_match_decoder_delimiters(self):
        import os
        import subprocess
        from kim_process import open_inspection_fd

        fixture = self.root / "two.gif"
        subprocess.run(
            ["magick", "-size", "12x8", "xc:red", "xc:blue", str(fixture)],
            check=True, capture_output=True,
        )
        fd = open_inspection_fd(fixture)
        try:
            for fields in ("%m %w %h", "%z|%[channels]", "%[colorspace]", "%m|%w|%h\n"):
                with self.subTest(fields=fields):
                    exact = encoding._decode_image_descriptor(fd, fields=fields)
                    cached = encoding.inspect_image_descriptor(fd, fields=fields)
                    self.assertEqual((cached.returncode, cached.stdout, cached.stderr),
                                     (exact.returncode, exact.stdout, exact.stderr))
        finally:
            os.close(fd)

    def test_expanded_projections_share_single_header_read_and_bypass_full_decode(self):
        import os
        from kim_process import open_inspection_fd

        source = _create_image(self.root / "shared.jpg", "32x24")
        queries = (
            "%m|%w|%h\n",
            "%m %w %h",
            "%z|%[channels]|%[colorspace]\n",
            "%z|%[channels]",
            "%[colorspace]",
            "%m|%w|%h|%n|%[orientation]|%z|%[colorspace]\n",
            "%m|%w|%h|%n|%[orientation]|%z|%[colorspace]|%[channels]\n",
        )
        real_decode = encoding._decode_image_descriptor
        calls = []

        def spy_decode(fd, **kwargs):
            calls.append((bool(kwargs.get("full_decode")), kwargs.get("fields")))
            return real_decode(fd, **kwargs)

        with encoding._IMAGE_OBSERVATION_LOCK:
            encoding._IMAGE_OBSERVATIONS.clear()

        with patch.object(encoding, "_decode_image_descriptor", side_effect=spy_decode):
            fd = open_inspection_fd(source)
            try:
                results = {
                    q: encoding.inspect_image_descriptor(fd, fields=q).stdout.decode("ascii")
                    for q in queries
                }
                # full_decode=True must NEVER be satisfied by a header-only observation.
                full_res = encoding.inspect_image_descriptor(
                    fd, fields="%m|%w|%h\n", full_decode=True
                )
                self.assertEqual(full_res.returncode, 0)
            finally:
                os.close(fd)

        self.assertEqual(len(calls), 2, calls)
        self.assertFalse(calls[0][0])
        self.assertTrue(calls[1][0])
        self.assertEqual(results["%m|%w|%h\n"], "JPEG|32|24\n")
        self.assertEqual(results["%m %w %h"], "JPEG 32 24")
        self.assertEqual(results["%[colorspace]"], "sRGB")
        self.assertTrue(results["%z|%[channels]|%[colorspace]\n"].startswith("8|"))

        # Source replacement must invalidate the identity-bound entry.
        _create_image(source, "48x16")
        with patch.object(encoding, "_decode_image_descriptor", side_effect=spy_decode):
            fd = open_inspection_fd(source)
            try:
                replaced = encoding.inspect_image_descriptor(fd, fields="%m|%w|%h\n")
            finally:
                os.close(fd)
        self.assertEqual(replaced.stdout.decode("ascii"), "JPEG|48|16\n")
        self.assertEqual(len(calls), 3, calls)


if __name__ == "__main__":
    unittest.main()
