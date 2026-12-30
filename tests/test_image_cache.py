"""Qualification of shared original-image caching."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "src" / "bin"),
)

from PySide6.QtCore import QSize
from PySide6.QtGui import QImage

from kim_image_cache import OriginalImageCache
from kim_process import source_token


class OriginalImageCacheTests(unittest.TestCase):

    def test_original_is_decoded_once_for_multiple_consumers(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.jpg"
            image = QImage(320, 200, QImage.Format_RGB32)
            image.fill(0xff336699)

            self.assertTrue(image.save(str(source), "JPEG"))

            identity = source_token(source.lstat())
            cache = OriginalImageCache()

            import kim_image_cache

            with patch.object(
                kim_image_cache,
                "read_thumbnail",
                wraps=kim_image_cache.read_thumbnail,
            ) as decode:
                small = cache.thumbnail(
                    source, identity, QSize(84, 64)
                )

                review = cache.get(source, identity)

                again = cache.thumbnail(
                    source, identity, QSize(72, 54)
                )

                self.assertEqual(decode.call_count, 1)

            self.assertFalse(small.isNull())
            self.assertFalse(review.isNull())
            self.assertFalse(again.isNull())
            self.assertGreater(review.width(), small.width())
            self.assertEqual(cache.misses, 1)
            self.assertGreaterEqual(cache.hits, 2)

    def test_changed_source_rejects_cached_original(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.jpg"

            image = QImage(100, 100, QImage.Format_RGB32)
            image.fill(0xff445566)

            self.assertTrue(image.save(str(source), "JPEG"))

            info = source.stat()
            identity = source_token(info)

            cache = OriginalImageCache()
            cache.get(source, identity)

            os.utime(
                source,
                ns=(
                    info.st_atime_ns,
                    info.st_mtime_ns + 1000000,
                ),
            )

            with self.assertRaises(ValueError):
                cache.get(source, identity)

    def test_thumbnail_pressure_refreshes_lru_and_reclaims_thumbnails_first(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            sources = [root / f"image-{i}.png" for i in range(3)]
            image = QImage(80, 80, QImage.Format_RGB32)
            image.fill(0xff334455)
            for source in sources:
                self.assertTrue(image.save(str(source)))
            keys = [(source, source_token(source.stat())) for source in sources]

            # Three originals fit exactly. Two thumbnails fit in the sub-budget.
            budget = 80 * 80 * 4 * 3
            cache = OriginalImageCache(maximum_bytes=budget)
            first = cache.thumbnail(*keys[0], QSize(44, 44))
            cache.thumbnail(*keys[1], QSize(44, 44))
            cache.thumbnail(*keys[0], QSize(44, 44))
            hits = cache.thumbnail_hits
            cache.thumbnail(*keys[0], QSize(43, 43))
            cache.thumbnail(*keys[0], QSize(44, 44))
            self.assertEqual(cache.thumbnail_hits, hits + 1)
            cache.thumbnail(*keys[1], QSize(44, 44))
            self.assertEqual(cache.thumbnail_hits, hits + 1)
            self.assertGreater(cache.used_bytes, first.sizeInBytes())

            cache.get(*keys[2])
            self.assertEqual(cache.used_bytes, budget)
            self.assertTrue(all(cache.peek(*key) is not None for key in keys))
            self.assertEqual(cache.evictions, 0)

    def test_cache_retention_is_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = OriginalImageCache(
                maximum_bytes=50000,
                maximum_size=QSize(100, 100),
            )

            for index in range(4):
                source = Path(folder) / f"source-{index}.jpg"

                image = QImage(
                    100, 100, QImage.Format_RGB32
                )
                image.fill(0xff336699 + index)

                self.assertTrue(
                    image.save(str(source), "JPEG")
                )

                identity = source_token(source.stat())
                cache.get(source, identity)

                self.assertLessEqual(
                    cache.used_bytes,
                    cache.maximum_bytes,
                )

            self.assertGreater(cache.evictions, 0)

    def test_cache_reads_preserve_source_identity_and_atime(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.jpg"

            image = QImage(100, 100, QImage.Format_RGB32)
            image.fill(0xff556677)

            self.assertTrue(image.save(str(source), "JPEG"))

            os.utime(
                source,
                ns=(
                    1600000000000000000,
                    1600000000000000000,
                ),
            )

            before = source.stat()
            identity = source_token(before)

            cache = OriginalImageCache()
            cache.get(source, identity)
            cache.get(source, identity)

            after = source.stat()

            self.assertEqual(source_token(after), identity)
            self.assertEqual(
                after.st_atime_ns, before.st_atime_ns
            )


    def test_concurrent_consumers_share_one_decode(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        import time

        import kim_image_cache

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.jpg"

            image = QImage(320, 200, QImage.Format_RGB32)
            image.fill(0xff336699)

            self.assertTrue(
                image.save(str(source), "JPEG")
            )

            expected = source_token(source.lstat())
            cache = OriginalImageCache()

            entered = Event()
            release = Event()
            second_started = Event()

            original_decode = kim_image_cache.read_thumbnail

            def delayed_decode(*args, **kwargs):
                entered.set()

                if not release.wait(5):
                    raise RuntimeError("Decode release timed out")

                return original_decode(*args, **kwargs)

            def second_consumer():
                second_started.set()
                return cache.get(source, expected)

            with patch.object(
                kim_image_cache,
                "read_thumbnail",
                side_effect=delayed_decode,
            ) as decode:
                with ThreadPoolExecutor(
                    max_workers=2
                ) as executor:
                    first = executor.submit(
                        cache.get, source, expected
                    )

                    try:
                        self.assertTrue(entered.wait(5))

                        second = executor.submit(
                            second_consumer
                        )

                        self.assertTrue(
                            second_started.wait(5)
                        )

                        time.sleep(0.05)

                        self.assertTrue(
                            cache.decoding(source, expected)
                        )
                        self.assertEqual(decode.call_count, 1)

                    finally:
                        release.set()

                    self.assertFalse(
                        first.result(timeout=5).isNull()
                    )

                    self.assertFalse(
                        second.result(timeout=5).isNull()
                    )

                self.assertEqual(decode.call_count, 1)

            self.assertFalse(
                cache.decoding(source, expected)
            )

    def test_derived_thumbnails_are_reused_and_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "thumb_src.jpg"
            image = QImage(320, 200, QImage.Format_RGB32)
            image.fill(0xff336699)
            self.assertTrue(image.save(str(source), "JPEG"))

            stamp = source_token(source.lstat())
            cache = OriginalImageCache(
                maximum_bytes=1024 * 1024,
                maximum_size=QSize(320, 200),
            )

            first = cache.thumbnail(source, stamp, QSize(84, 64))
            second = cache.thumbnail(source, stamp, QSize(84, 64))
            other = cache.thumbnail(source, stamp, QSize(64, 48))

            self.assertEqual(first.size(), second.size())
            self.assertNotEqual(first.size(), other.size())
            self.assertEqual(cache.misses, 1)
            self.assertEqual(cache.thumbnail_misses, 2)
            self.assertEqual(cache.thumbnail_hits, 1)
            self.assertLessEqual(cache.used_bytes, cache.maximum_bytes)

            cache.clear()
            self.assertEqual(cache.used_bytes, 0)
            self.assertEqual(cache._thumbnail_bytes, 0)
            self.assertEqual(len(cache._thumbnails), 0)

    def test_thumbnail_callers_cannot_mutate_cached_images(self):
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.png"
            image = QImage(100, 80, QImage.Format_RGB32)
            image.fill(0xff336699)
            self.assertTrue(image.save(str(source)))
            stamp = source_token(source.lstat())
            cache = OriginalImageCache(maximum_bytes=100_000)
            size = QSize(40, 32)
            first = cache.thumbnail(source, stamp, size)
            first.fill(0xffffffff)

            def replace_pixels(_):
                copy = cache.thumbnail(source, stamp, size)
                initial = copy.pixel(0, 0)
                copy.bits()[0] = 0
                return initial

            with ThreadPoolExecutor(max_workers=4) as pool:
                self.assertEqual(list(pool.map(replace_pixels, range(40))), [0xff336699] * 40)
            self.assertLessEqual(cache.used_bytes, cache.maximum_bytes)

    def test_thumbnails_reclaimed_before_originals_under_pressure(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = OriginalImageCache(
                maximum_bytes=120_000,
                maximum_size=QSize(160, 100),
            )
            sources = []
            for idx in range(3):
                p = Path(folder) / f"p_{idx}.jpg"
                img = QImage(160, 100, QImage.Format_RGB32)
                img.fill(0xff112233 + idx)
                self.assertTrue(img.save(str(p), "JPEG"))
                sources.append((p, source_token(p.stat())))

            cache.thumbnail(sources[0][0], sources[0][1], QSize(80, 50))
            self.assertGreater(len(cache._thumbnails), 0)
            cache.get(sources[1][0], sources[1][1])
            self.assertLessEqual(cache.used_bytes, cache.maximum_bytes)
            cache.get(sources[2][0], sources[2][1])
            self.assertLessEqual(cache.used_bytes, cache.maximum_bytes)
            self.assertEqual(len(cache._thumbnails), 0)


class PreviewDialogCacheReuseTests(unittest.TestCase):
    def test_preview_dialog_shares_original_cache_with_preview_view(self):
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtWidgets import QApplication
        from kim_image_cache import OriginalImageCache
        from kim_preview import qt_classes
        from kim_process import identity

        app = QApplication.instance() or QApplication([])
        _, _, PreviewDialog = qt_classes()

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "sample.png"
            image = QImage(32, 24, QImage.Format_RGB32)
            image.fill(QColor("steelblue"))
            self.assertTrue(image.save(str(source), "PNG"))

            spec = {
                "operation": "convert",
                "policy": "create",
                "files": [str(source)],
                "seeds": [str(source.with_suffix(".jpg"))],
                "config": {"format": "jpeg", "return_to_settings": "true"},
            }

            shared = OriginalImageCache()
            stamp = identity(source)[:5]
            shared.thumbnail(source, stamp, QSize(84, 64))
            self.assertEqual(shared.misses, 1)
            self.assertEqual(shared.hits, 0)

            review = PreviewDialog(spec, original_cache=shared)
            try:
                self.assertIs(review.view._original_cache, shared)
                review.view._original_cache.thumbnail(source, stamp, QSize(84, 64))
                self.assertEqual(shared.misses, 1)
                self.assertEqual(shared.thumbnail_hits, 1)
                self.assertEqual(shared.hits, 0)

                # Source replacement invalidates the old identity key safely.
                image2 = QImage(40, 30, QImage.Format_RGB32)
                image2.fill(QColor("crimson"))
                self.assertTrue(image2.save(str(source), "PNG"))
                new_stamp = identity(source)[:5]
                self.assertNotEqual(new_stamp, stamp)
                shared.thumbnail(source, new_stamp, QSize(84, 64))
                self.assertEqual(shared.misses, 2)
            finally:
                review.deleteLater()
                app.processEvents()
