"""Image Health persistent observation storage tests."""

import os
import sqlite3
import tempfile
import time
import unittest

from pathlib import Path

from kim_health_cache import (
    HealthCache,
    MAX_AGE,
    cache_key,
    identity_for_cache,
    qualified_observation,
)


class HealthCacheTests(unittest.TestCase):

    def observation(self):
        return {
            "format": "JPEG",
            "stamp": "qualified",
            "integrity": "structural",
            "decode_status": "passed",
            "dimensions": "100 × 100",
        }

    def test_persistent_round_trip(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "cache"

            with HealthCache(root) as cache:
                self.assertTrue(
                    cache.put("key", self.observation())
                )

            with HealthCache(root) as cache:
                self.assertEqual(
                    cache.get("key"),
                    self.observation(),
                )

    def test_metadata_not_persisted(self):
        row = self.observation()

        row.update({
            "path": "/private/image.jpg",
            "camera": {"make": "Canon"},
            "embedded_scalar_xmp": {"rights": "private"},
            "additional_checks": {"metadata": {}},
            "processing_costs": {"metadata": 10},
        })

        observed = qualified_observation(row)

        for key in (
            "path", "camera", "embedded_scalar_xmp",
            "additional_checks", "processing_costs",
        ):
            self.assertNotIn(key, observed)

    def test_failed_observations_rejected(self):
        for status in (
            "failed", "failure", "limited"
        ):
            row = self.observation()
            row["decode_status"] = status

            self.assertIsNone(
                qualified_observation(row)
            )

    def test_structural_failure_rejected(self):
        row = self.observation()
        row["integrity"] = "damaged"

        self.assertIsNone(
            qualified_observation(row)
        )

    def test_source_change_invalidates_key(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "image.jpg"

            path.write_bytes(b"one")

            first = cache_key(
                path, identity_for_cache(path),
                "validator", {"integrity"},
            )

            path.write_bytes(b"changed")

            second = cache_key(
                path, identity_for_cache(path),
                "validator", {"integrity"},
            )

            self.assertNotEqual(first, second)

    def test_validator_change_invalidates_key(self):
        identity = (1, 2, 3, 4, 5)

        self.assertNotEqual(
            cache_key(
                "/image.jpg", identity,
                "validator1", {"integrity"},
            ),
            cache_key(
                "/image.jpg", identity,
                "validator2", {"integrity"},
            ),
        )

    def test_check_selection_invalidates_key(self):
        identity = (1, 2, 3, 4, 5)

        self.assertNotEqual(
            cache_key(
                "/image.jpg", identity,
                "validator", {"integrity"},
            ),
            cache_key(
                "/image.jpg", identity,
                "validator", {"integrity", "decoding"},
            ),
        )

    def test_expired_observations_not_reused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "cache"

            with HealthCache(root) as cache:
                cache.put("key", self.observation())

                cache.connection.execute(
                    "UPDATE observations SET created = ?",
                    (int(time.time()) - MAX_AGE - 1,),
                )
                cache.connection.commit()

                self.assertIsNone(cache.get("key"))

    def test_symlink_database_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "cache"
            root.mkdir(mode=0o700)

            target = Path(temporary) / "untouched"
            target.write_bytes(b"original")

            (root / "observations.sqlite3").symlink_to(
                target
            )

            with self.assertRaises(OSError):
                HealthCache(root).open()

            self.assertEqual(
                target.read_bytes(), b"original"
            )

    def test_unsafe_directory_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "cache"
            root.mkdir()
            root.chmod(0o755)

            with self.assertRaises(OSError):
                HealthCache(root).open()



class HealthCacheMaintenanceTests(unittest.TestCase):

    def test_active_cache_blocks_cleanup(self):
        from kim_health_cache import inspect_cache_storage

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "cache"

            with HealthCache(root) as cache:
                with self.assertRaises(BlockingIOError):
                    inspect_cache_storage(
                        root, clear=True
                    )

            result = inspect_cache_storage(
                root, clear=True
            )

            self.assertEqual(
                result["state"], "cleared"
            )

    def test_shared_inspection_locks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "cache"

            with HealthCache(root):
                with HealthCache(root):
                    pass

    def test_usage_and_cleanup(self):
        from kim_health_cache import inspect_cache_storage

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "cache"

            row = {
                "format": "JPEG",
                "stamp": "qualified",
                "integrity": "structural",
                "decode_status": "passed",
            }

            with HealthCache(root) as cache:
                self.assertTrue(
                    cache.put("one", row)
                )

            usage = inspect_cache_storage(root)

            self.assertEqual(
                usage["state"], "available"
            )
            self.assertEqual(usage["entries"], 1)
            self.assertGreater(usage["bytes"], 0)

            result = inspect_cache_storage(
                root, clear=True
            )

            self.assertEqual(result["bytes"], 0)

            self.assertTrue(
                (root / "cache.lock").exists()
            )

            with HealthCache(root) as cache:
                self.assertIsNone(cache.get("one"))

    def test_unexpected_file_blocks_cleanup(self):
        from kim_health_cache import inspect_cache_storage

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "cache"

            with HealthCache(root):
                pass

            unrelated = root / "unrelated.txt"
            unrelated.write_text("preserve")

            with self.assertRaises(OSError):
                inspect_cache_storage(
                    root, clear=True
                )

            self.assertEqual(
                unrelated.read_text(), "preserve"
            )

            self.assertTrue(
                (root / "observations.sqlite3").exists()
            )

    def test_absent_cache_not_created_by_maintenance(self):
        from kim_health_cache import inspect_cache_storage

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "missing"

            result = inspect_cache_storage(root)

            self.assertEqual(
                result["state"], "absent"
            )
            self.assertFalse(root.exists())


if __name__ == "__main__":
    unittest.main()
