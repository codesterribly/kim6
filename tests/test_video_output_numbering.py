"""Exact reviewed video derivative allocation and publication."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT / "src" / "bin"))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from kim_destination import allocate_derivative, verify_entry
from kim_process import ProcessCancelled

import kim_video_workflow as workflow
import kim_video_convert as convert


class VideoOutputNumbering(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(
            prefix="kimng-numbering-"
        )

        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        self.source = self.root / "clip.mp4"
        self.source.write_bytes(b"Original source")

        self.destination = self.root / "outputs"
        self.destination.mkdir()

        self.record = workflow.selected_sources(
            [self.source]
        )[0]

        self.before = self.source.stat()

    def assert_source_preserved(self):
        after = self.source.stat()

        for attribute in (
            "st_dev",
            "st_ino",
            "st_size",
            "st_atime_ns",
            "st_mtime_ns",
            "st_ctime_ns",
            "st_mode",
            "st_uid",
            "st_gid",
        ):
            self.assertEqual(
                getattr(after, attribute),
                getattr(self.before, attribute),
                attribute,
            )

    def name(self, number=0, seed="clip-transcoded.mp4"):
        path = Path(seed)

        return (
            path.stem
            + (f"_{number}" if number else "")
            + path.suffix
        )

    def occupy(self, count, seed="clip-transcoded.mp4"):
        for number in range(count):
            target = self.destination / self.name(number, seed)

            target.write_bytes(b"Existing destination")

    def allocate(self, seed="clip-transcoded.mp4"):
        target, snapshot = allocate_derivative(
            str(self.source),
            seed,
            str(self.destination),
            set(),
        )

        entry = dict(
            self.record,
            status="change",
            publication="create",
            target=str(target),
            destination=snapshot,
            entry=None,
            format=Path(target).suffix.lstrip("."),
        )

        verify_entry(entry)

        return entry

    def snapshot(self):
        result = {}

        for path in self.destination.iterdir():
            result[path.name] = (
                ("symlink", os.readlink(path))
                if path.is_symlink()
                else ("file", path.read_bytes())
            )

        return result

    def execute(self, entry, cancelled=lambda: False, render=None):
        # Deliberately test publication separately from FFmpeg.
        # Real encoding and validation have dedicated suites.

        def producer(entry, config, output, cancelled, progress):
            Path(output).write_bytes(b"Validated derivative")

        return workflow.execute_reviewed_entry(
            entry,
            {},
            cancelled,
            lambda _: None,
            render or producer,
        )

    def test_available_base_and_existing_numbered_names(self):
        for count in (0, 1, 5):
            with self.subTest(occupied=count):
                self.occupy(count)

                before = self.snapshot()
                entry = self.allocate()

                target = Path(entry["target"])

                self.assertEqual(
                    target.name,
                    self.name(count),
                )

                self.execute(entry)

                self.assertEqual(
                    target.read_bytes(),
                    b"Validated derivative",
                )

                after = self.snapshot()

                after.pop(target.name)

                self.assertEqual(after, before)
                self.assert_source_preserved()

                for path in self.destination.iterdir():
                    path.unlink()

    def test_selected_target_survives_more_than_1000_existing_names(self):
        self.occupy(1004)

        before = self.snapshot()
        entry = self.allocate()

        target = Path(entry["target"])

        self.assertEqual(
            target.name,
            self.name(1004),
        )

        self.execute(entry)

        self.assertEqual(
            target.read_bytes(),
            b"Validated derivative",
        )

        after = self.snapshot()
        after.pop(target.name)

        self.assertEqual(after, before)
        self.assert_source_preserved()

    def test_raced_target_and_symlink_are_preserved(self):
        self.occupy(5)

        entry = self.allocate()

        target = Path(entry["target"])
        target.symlink_to("nonexistent-target")

        before = self.snapshot()

        with self.assertRaises((ValueError, OSError)):
            self.execute(entry)

        self.assertTrue(target.is_symlink())
        self.assertEqual(self.snapshot(), before)
        self.assert_source_preserved()

    def test_custom_prefix_is_preserved_when_reviewed_target_is_occupied(self):
        seed = "Custom-clip.mp4"

        self.occupy(3, seed)

        entry = self.allocate(seed)
        target = Path(entry["target"])

        self.assertEqual(
            target.name,
            "Custom-clip_3.mp4",
        )

        def compete(entry, config, output, cancelled, progress):
            Path(output).write_bytes(b"Validated derivative")
            target.write_bytes(b"Competing destination")

        before = self.snapshot()

        with self.assertRaises((OSError, ValueError)):
            self.execute(entry, render=compete)

        before[target.name] = (
            "file", b"Competing destination"
        )

        self.assertEqual(self.snapshot(), before)
        self.assert_source_preserved()

    def test_selected_name_is_kept_when_a_lower_number_becomes_free(self):
        self.occupy(3)

        entry = self.allocate()

        target = Path(entry["target"])

        self.assertEqual(
            target.name,
            self.name(3),
        )

        base = self.destination / self.name()
        base.unlink()

        before = self.snapshot()

        self.execute(entry)

        self.assertFalse(base.exists())
        self.assertTrue(target.is_file())

        after = self.snapshot()
        after.pop(target.name)

        self.assertEqual(after, before)
        self.assert_source_preserved()

    def test_more_than_1000_late_collisions_do_not_trigger_renumbering(self):
        entry = self.allocate()

        def compete(entry, config, output, cancelled, progress):
            Path(output).write_bytes(b"Validated derivative")
            self.occupy(1004)

        with self.assertRaises((ValueError, OSError)):
            self.execute(entry, render=compete)

        expected = {
            self.name(number): (
                "file", b"Existing destination"
            )
            for number in range(1004)
        }

        self.assertEqual(self.snapshot(), expected)
        self.assert_source_preserved()

    def test_noncollision_publication_failure_does_not_retry(self):
        entry = self.allocate()

        staged = []

        def refuse(entry, stage, **kwargs):
            stage = Path(stage)

            self.assertEqual(
                stage.read_bytes(),
                b"Validated derivative",
            )

            staged.append(stage)

            raise OSError("Injected publication failure")

        with patch.object(
            workflow,
            "publish_reviewed_derivative",
            side_effect=refuse,
        ) as publish:
            with self.assertRaisesRegex(
                OSError,
                "Injected publication failure",
            ):
                self.execute(entry)

            publish.assert_called_once()

        self.assertEqual(len(staged), 1)
        self.assertFalse(staged[0].exists())
        self.assertEqual(self.snapshot(), {})
        self.assert_source_preserved()

    def test_cancellation_preserves_destinations_and_cleans_stage(self):
        self.occupy(3)

        entry = self.allocate()
        before = self.snapshot()

        cancelled = False
        staged = []

        def stop(entry, config, output, cancel, progress):
            nonlocal cancelled

            stage = Path(output)

            stage.write_bytes(b"Unpublished derivative")

            staged.append(stage)

            cancelled = True

        with self.assertRaises(ProcessCancelled):
            self.execute(
                entry,
                lambda: cancelled,
                render=stop,
            )

        self.assertEqual(len(staged), 1)
        self.assertFalse(staged[0].exists())

        self.assertEqual(self.snapshot(), before)
        self.assert_source_preserved()


if __name__ == "__main__":
    unittest.main()
