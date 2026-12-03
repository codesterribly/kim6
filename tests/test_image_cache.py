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
