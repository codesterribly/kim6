"""Mixed-batch publication safety for copyright and camera-time edits."""

import shutil
import os
from pathlib import Path
from unittest.mock import patch
import subprocess
import unittest

from support import Workspace


class MetadataBatchSafetyTests(unittest.TestCase):

    def setUp(self):
        if not shutil.which("exiftool") or not shutil.which("magick"):
            self.skipTest("ExifTool and ImageMagick required")

        self.w = Workspace()
        self.addCleanup(self.w.close)

        self.good = self.w.jpeg("input/first.jpg")

        subprocess.run(
            [
                shutil.which("exiftool"),
                "-overwrite_original",
                "-Artist=Original Artist",
                "-DateTimeOriginal=2024:02:28 23:30:00",
                str(self.good),
            ],
            check=True,
            capture_output=True,
        )

        # Valid JPEG bytes under a RAW extension. KIMng must refuse
        # metadata editing of this source, even if ExifTool can read it.
        self.unsupported = self.w.path("input/second.dng")
        self.unsupported.write_bytes(self.good.read_bytes())

    def execute(self, operation, sources, *, policy="overwrite", fault=None, creator="New Artist"):
        """Use the current reviewed metadata boundary and inject faults at private staging."""
        from contextlib import nullcontext
        from kim_preview import build_plan, approve_reviewed_subset
        from kim_metadata_workflow import execute_metadata
        from kim_date_execution import execute_dates
        from kim_date_dialog import date_request, parse_arguments
        from kim_job import build_batch_result

        paths = list(map(str, sources))
        if operation == "copyright":
            config = {"creator": creator, "notice": "", "rights": ""}
            execute = execute_metadata
            label = "copyright"
        else:
            _, label, config = date_request(parse_arguments(
                ["timeshift", "--offset", "+01:00:00", "--fields", "capture", "--", *paths]
            ))
            operation = "date"
            execute = execute_dates
        seeds = [str(Path(path).with_name(Path(path).stem + "_" + label + Path(path).suffix))
                 for path in paths]
        plan = build_plan(operation, policy, paths, config, seeds)
        excluded = [entry for entry in plan["entries"] if entry["status"] == "error"]
        approved = approve_reviewed_subset(
            plan, operation, policy, config, paths,
            [entry["source"] for entry in excluded], seeds=seeds,
        )

        if policy == "overwrite":
            # The current executor requires explicit original-update authority.
            with self.assertRaises(ValueError):
                execute(approved, original_update_authorized=False,
                        cancelled=lambda: False, progress=lambda *_: None,
                        finished=lambda *_: None)

        fault_hits = []
        def inject(method):
            native = getattr(os, method)
            def intercepted(path, *args, **kwargs):
                if isinstance(path, (str, os.PathLike)):
                    private = Path(path)
                    if (private.parent.name.startswith(".kimng-stage.")
                            and private.name.startswith("output")
                            and not fault_hits):
                        fault_hits.append(str(private))
                        raise OSError("injected private-stage " + method + " failure")
                return native(path, *args, **kwargs)
            return patch.object(os, method, side_effect=intercepted)

        with inject(fault) if fault else nullcontext():
            results = execute(
                approved, original_update_authorized=policy == "overwrite",
                cancelled=lambda: False, progress=lambda *_: None, finished=lambda *_: None,
            )
        report = build_batch_result(
            operation, excluded, [entry["source"] for entry in approved["entries"]], results
        )
        if fault:
            self.assertEqual(len(fault_hits), 1, results)
            failed = [row for row in results if "injected private-stage" in row.get("error", "")]
            self.assertEqual(len(failed), 1, results)
            if policy == "create":
                self.assertFalse(Path(failed[0]["output"]).exists())
        self.assertGreater(report["failed"] + report["excluded"], 0, report)
        return results

    def tag(self, path, name):
        result = subprocess.run(
            [shutil.which("exiftool"), "-s3", name, str(path)],
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    def assert_clean(self):
        self.assertFalse(
            list(self.w.root.rglob(".kimng-stage.*"))
        )

    def test_copyright_overwrite_preserves_failed_second_file(self):
        before_bad = self.w.observe(self.unsupported)
        before_good = self.w.observe(self.good)

        self.execute("copyright", [self.good, self.unsupported], creator="Updated Artist")
        self.assertNotEqual(self.w.observe(self.good), before_good)
        self.assertEqual(
            self.tag(self.good, "-Artist"),
            "Updated Artist",
        )
        self.assertEqual(
            self.w.observe(self.unsupported),
            before_bad,
        )
        self.assert_clean()

    def test_timeshift_overwrite_preserves_failed_second_file(self):
        before_bad = self.w.observe(self.unsupported)
        before_good = self.w.observe(self.good)

        self.execute("timeshift", [self.good, self.unsupported])
        self.assertNotEqual(self.w.observe(self.good), before_good)
        self.assertEqual(
            self.tag(self.good, "-DateTimeOriginal"),
            "2024:02:29 00:30:00",
        )
        self.assertEqual(
            self.w.observe(self.unsupported),
            before_bad,
        )
        self.assert_clean()

    def test_timeshift_create_keeps_sources_and_completed_output(self):

        before_good = self.w.observe(self.good)
        before_bad = self.w.observe(self.unsupported)

        self.execute("timeshift", [self.good, self.unsupported], policy="create")

        output = self.good.with_name("first_timeshift.jpg")

        self.assertEqual(self.w.observe(self.good), before_good)
        self.assertEqual(self.w.observe(self.unsupported), before_bad)

        self.assertTrue(output.is_file())
        self.assertEqual(
            self.tag(output, "-DateTimeOriginal"),
            "2024:02:29 00:30:00",
        )
        self.assertEqual(
            self.tag(self.good, "-DateTimeOriginal"),
            "2024:02:28 23:30:00",
        )
        self.assert_clean()


    def test_copyright_chmod_failure_preserves_overwrite_source(self):
        before = self.w.observe(self.good)
        self.execute("copyright", [self.good], fault="chmod")

        self.assertEqual(self.w.observe(self.good), before)
        self.assertEqual(self.tag(self.good, "-Artist"), "Original Artist")
        self.assert_clean()

    def test_timeshift_touch_failure_preserves_overwrite_source(self):
        before = self.w.observe(self.good)
        self.execute("timeshift", [self.good], fault="utime")

        self.assertEqual(self.w.observe(self.good), before)
        self.assertEqual(self.tag(self.good, "-DateTimeOriginal"), "2024:02:28 23:30:00")
        self.assert_clean()

    def test_failed_create_keeps_occupied_destination_and_source(self):
        target = self.good.with_name("first_copyright.jpg")
        target.write_bytes(b"unrelated existing destination")
        before_source = self.w.observe(self.good)
        before_target = self.w.observe(target)
        self.execute("copyright", [self.good], policy="create", fault="chmod")

        self.assertEqual(self.w.observe(self.good), before_source)
        self.assertEqual(self.w.observe(target), before_target)
        self.assertFalse(self.good.with_name("first_copyright-1.jpg").exists())
        self.assert_clean()

    def test_stage_failure_in_batch_does_not_block_later_valid_photo(self):
        second = self.w.path("input/second-valid.jpg")
        second.write_bytes(self.good.read_bytes())
        before_first = self.w.observe(self.good)
        self.execute("copyright", [self.good, second], fault="chmod")

        self.assertEqual(self.w.observe(self.good), before_first)
        self.assertEqual(self.tag(self.good, "-Artist"), "Original Artist")
        self.assertEqual(self.tag(second, "-Artist"), "New Artist")
        self.assert_clean()


if __name__ == "__main__":
    unittest.main()
