"""Transactional overwrite safety for filesystem timestamp updates."""

import os
import shutil
import subprocess
import unittest
from unittest.mock import patch

from support import Workspace
from kim_date_execution import execute_dates
from kim_preview import build_plan, approve_reviewed_subset


class DateSyncOverwriteSafetyTests(unittest.TestCase):

    def setUp(self):
        exiftool = shutil.which("exiftool")
        if not exiftool or not shutil.which("magick"):
            self.skipTest("ExifTool and ImageMagick are required")

        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.source = self.w.jpeg("input/date-rollback.jpg")

        subprocess.run(
            [
                exiftool,
                "-overwrite_original",
                "-DateTimeOriginal=2024:02:29 23:59:58",
                "-SubSecTimeOriginal=123456789",
                "-OffsetTimeOriginal=-05:00",
                str(self.source),
            ],
            check=True,
            capture_output=True,
        )

        self.original_times = (
            1_700_000_000_123_456_789,
            1_700_000_001_987_654_321,
        )
        os.utime(self.source, ns=self.original_times)
        self.before = self.w.observe(self.source)

        config = {
            "kind": "exif-to-file",
            "timezone": "embedded",
            "fields": "capture",
        }
        sources = [str(self.source)]

        plan = build_plan("date", "overwrite", sources, config)

        self.assertEqual(len(plan["entries"]), 1)
        entry = plan["entries"][0]
        self.assertEqual(entry["status"], "change", entry)
        self.assertEqual(entry["publication"], "overwrite")
        self.assertEqual(entry["target"], str(self.source))

        self.plan = approve_reviewed_subset(
            plan, "date", "overwrite", config, sources, [],
        )

        self.requested_times = (
            self.original_times[0],
            entry["date_result"]["epoch_ns"],
        )
        self.assertNotEqual(
            self.requested_times[1], self.original_times[1],
        )
        self.assertEqual(self.source.stat().st_atime_ns,
                         self.original_times[0])

    def run_sync(self, authorized=True):
        return execute_dates(
            self.plan,
            cancelled=lambda: False,
            progress=lambda *_: None,
            finished=lambda *_: None,
            original_update_authorized=authorized,
        )

    def assert_clean(self):
        self.assertFalse(list(self.w.root.rglob(".kimng-stage.*")))
        self.assertFalse(list(self.w.root.rglob(".kimng-publish.lock")))

    def assert_original_preserved(self):
        self.assertEqual(self.w.observe(self.source), self.before)
        info = self.source.stat()
        self.assertEqual(
            (info.st_atime_ns, info.st_mtime_ns),
            self.original_times,
        )
        self.assert_clean()

    def inject_timestamp_fault(self, partial_write):
        real_utime = os.utime
        original = self.source.stat()
        calls = []

        def injected(target, *args, **kwargs):
            if not isinstance(target, int):
                return real_utime(target, *args, **kwargs)

            info = os.fstat(target)
            if (info.st_dev, info.st_ino) != (
                original.st_dev, original.st_ino,
            ):
                return real_utime(target, *args, **kwargs)

            calls.append(kwargs["ns"])

            if len(calls) == 1:
                if partial_write:
                    # Simulate a filesystem returning incorrect timestamps.
                    real_utime(
                        target,
                        ns=(
                            self.original_times[0] + 1_000_000_000,
                            self.requested_times[1],
                        ),
                    )
                    return

                raise OSError("Injected timestamp write failure")

            return real_utime(target, *args, **kwargs)

        with patch("kim_date_execution.os.utime", side_effect=injected):
            results = self.run_sync()

        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]["ok"], results)
        return calls, results[0]["error"]

    def test_failed_mtime_write_preserves_original(self):
        calls, error = self.inject_timestamp_fault(False)

        self.assertIn("Injected timestamp write failure", error)
        self.assertEqual(calls, [self.requested_times])
        self.assert_original_preserved()

    def test_inexact_timestamp_write_rolls_back_both_times(self):
        calls, error = self.inject_timestamp_fault(True)

        self.assertIn(
            "The filesystem cannot store the requested date precisely",
            error,
        )
        self.assertEqual(
            calls,
            [self.requested_times, self.original_times],
        )
        self.assert_original_preserved()

    def test_overwrite_requires_explicit_authorization(self):
        with self.assertRaisesRegex(ValueError, "explicit authorization"):
            self.run_sync(authorized=False)

        self.assert_original_preserved()

    def test_authorized_update_preserves_bytes_and_atime(self):
        results = self.run_sync()
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]["ok"], results)

        after = self.w.observe(self.source)
        self.assertEqual(after.sha256, self.before.sha256)

        info = self.source.stat()
        self.assertEqual(
            (info.st_atime_ns, info.st_mtime_ns),
            self.requested_times,
        )
        self.assert_clean()


if __name__ == "__main__":
    unittest.main()
