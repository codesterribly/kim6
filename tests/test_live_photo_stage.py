"""Focused tests for approved F05 paired staging, without a publisher."""
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from kim_live_photo import Association, Resource
from kim_live_photo_plan import LivePhotoPlan, ResourceOutput
from kim_live_photo_stage import stage_live_photo_pair
from kim_metadata_reader import MetadataEntry
from kim_process import ProcessCancelled, identity, inspection_context, open_inspection_fd


def read_protected(path):
    with os.fdopen(open_inspection_fd(path), "rb") as stream:
        return stream.read()


def observed(path):
    return (*identity(path), path.stat().st_atime_ns, read_protected(path))


class LivePhotoStageTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.photo_dir = self.root / "photos"
        self.movie_dir = self.root / "movies"
        self.photo_dir.mkdir()
        self.movie_dir.mkdir()

        self.still = self.root / "still.jpg"
        self.movie = self.root / "clip.mov"
        self.still.write_bytes(b"synthetic still with embedded pair identifier")
        self.movie.write_bytes(b"synthetic movie with embedded identifier and timing")
        for source in (self.still, self.movie):
            os.utime(source, ns=(1_660_000_000_000_000_000, 1_670_000_000_000_000_000))

        def resource(source, kind, timing=()):
            identifier = MetadataEntry("ContentIdentifier", (), None, "pair-id",
                                       str(source), "ContentIdentifier")
            return Resource(str(source), tuple(identity(source)), kind, (identifier,), timing)

        still = resource(self.still, "JPEG")
        time = MetadataEntry("SampleTime", ("QuickTime", "Track2"), None, 0.75,
                             str(self.movie), "QuickTime:Track2:SampleTime")
        movie = resource(self.movie, "MOV", (time,))
        association = Association("verified pair", "Matching identifiers", still, (movie,), movie)

        def output(role, resource, target):
            parent = target.parent.stat()
            return ResourceOutput(role, resource, str(target), (parent.st_dev, parent.st_ino))

        self.still_target = self.photo_dir / "reviewed.jpg"
        self.movie_target = self.movie_dir / "reviewed.mov"
        self.plan = LivePhotoPlan(association, (
            output("still", still, self.still_target),
            output("movie", movie, self.movie_target),
        ))
        self.before = [observed(self.still), observed(self.movie)]

    def assert_no_owned_stages(self):
        self.assertFalse(list(self.root.rglob(".kimng-stage.*")))

    def with_copy_fault(self, action):
        """Inject a filesystem event as the second output finishes syncing."""
        sync = os.fsync
        count = 0

        def fsync(fd):
            nonlocal count
            count += 1
            if count == 2:
                action(fd)
            sync(fd)

        return patch.object(os, "fsync", side_effect=fsync)

    def test_authorized_pair_yields_both_verified_private_copies_without_publication(self):
        with stage_live_photo_pair(self.plan, staging_authorized=True) as stages:
            self.assertEqual(len(stages), 2)
            for stage, source, before, directory, target in zip(
                stages, (self.still, self.movie), self.before,
                (self.photo_dir, self.movie_dir), (self.still_target, self.movie_target),
            ):
                self.assertEqual(read_protected(stage.path), before[-1])
                self.assertEqual(stage.size, len(before[-1]))
                self.assertEqual(stage.sha256, hashlib.sha256(before[-1]).hexdigest())
                self.assertEqual(stage.output.target, str(target))
                self.assertEqual(stage.output.resource.path, str(source))
                self.assertEqual(stage.output.resource.identifier, "pair-id")
                self.assertEqual(stage.path.resolve().parent.parent, directory)
                self.assertEqual(stage.path.parent.stat().st_mode & 0o777, 0o700)
                self.assertFalse(target.exists())
            self.assertEqual(stages[1].output.resource.timing[0].value, 0.75)
        self.assert_no_owned_stages()
        self.assertEqual([observed(self.still), observed(self.movie)], self.before)

    def test_unapproved_or_inconsistent_group_is_rejected_before_staging(self):
        with self.assertRaisesRegex(ValueError, "approval"):
            with stage_live_photo_pair(self.plan, staging_authorized=False):
                self.fail("A planning report cannot authorize staging")
        wrong_resource = replace(self.plan.outputs[1], resource=self.plan.outputs[0].resource)
        wrong_plan = replace(self.plan, outputs=(self.plan.outputs[0], wrong_resource))
        with self.assertRaisesRegex(ValueError, "association"):
            with stage_live_photo_pair(wrong_plan, staging_authorized=True):
                self.fail("An unrelated resource was staged")
        self.assert_no_owned_stages()

    def test_second_copy_failure_cleans_both_private_workspaces(self):
        def fail(_):
            raise OSError("injected write sync failure")

        with self.with_copy_fault(fail), self.assertRaisesRegex(OSError, "injected"):
            with stage_live_photo_pair(self.plan, staging_authorized=True):
                self.fail("An incomplete pair was handed off")
        self.assert_no_owned_stages()
        self.assertEqual([observed(self.still), observed(self.movie)], self.before)

    def test_cancellation_during_second_copy_cleans_both_workspaces(self):
        cancelled = Event()
        with (
            inspection_context(cancelled=cancelled.is_set),
            self.with_copy_fault(lambda _: cancelled.set()),
            self.assertRaises(ProcessCancelled),
        ):
            with stage_live_photo_pair(self.plan, staging_authorized=True):
                self.fail("Cancelled staging returned a pair")
        self.assert_no_owned_stages()
        self.assertFalse(self.still_target.exists())
        self.assertFalse(self.movie_target.exists())

    def test_source_changed_before_or_during_copy_blocks_both_stages(self):
        def replace_still(_):
            replacement = self.root / "replacement.jpg"
            replacement.write_bytes(read_protected(self.still))
            replacement.replace(self.still)

        with self.with_copy_fault(replace_still), self.assertRaisesRegex(ValueError, "Source changed"):
            with stage_live_photo_pair(self.plan, staging_authorized=True):
                self.fail("Replaced source was accepted")
        self.assert_no_owned_stages()
        with self.assertRaisesRegex(ValueError, "Source changed"):
            with stage_live_photo_pair(self.plan, staging_authorized=True):
                self.fail("Stale plan was accepted")
        self.assert_no_owned_stages()

    def test_late_destination_collision_preserves_the_contender(self):
        with (
            self.with_copy_fault(lambda _: self.still_target.write_bytes(b"contender")),
            self.assertRaisesRegex(ValueError, "Destination changed"),
        ):
            with stage_live_photo_pair(self.plan, staging_authorized=True):
                self.fail("Pair was handed off after a destination collision")
        self.assertEqual(self.still_target.read_bytes(), b"contender")
        self.assertFalse(self.movie_target.exists())
        self.assert_no_owned_stages()

    def test_alias_retarget_cleans_owned_stages_and_preserves_new_directory(self):
        alias = self.root / "movies-link"
        alias.symlink_to(self.movie_dir, target_is_directory=True)
        movie = replace(self.plan.outputs[1], target=str(alias / self.movie_target.name))
        plan = replace(self.plan, outputs=(self.plan.outputs[0], movie))
        unrelated = self.root / "unrelated"
        unrelated.mkdir()
        (unrelated / "keep").write_bytes(b"unrelated")

        def retarget(_):
            alias.unlink()
            alias.symlink_to(unrelated, target_is_directory=True)

        with self.with_copy_fault(retarget), self.assertRaisesRegex(ValueError, "Destination changed"):
            with stage_live_photo_pair(plan, staging_authorized=True):
                self.fail("A redirected destination was accepted")
        self.assert_no_owned_stages()
        self.assertEqual(list(unrelated.iterdir()), [unrelated / "keep"])
        self.assertEqual((unrelated / "keep").read_bytes(), b"unrelated")

    def test_detects_corruption_of_first_stage_while_the_second_is_copied(self):
        def corrupt_first(_):
            stage, = self.photo_dir.glob(".kimng-stage.*/*")
            # Preserve size to exercise byte verification or the recorded
            # stage identity, rather than an incomplete-length check.
            stage.write_bytes(b"x" * stage.stat().st_size)

        with self.with_copy_fault(corrupt_first), self.assertRaisesRegex(ValueError, "Staged"):
            with stage_live_photo_pair(self.plan, staging_authorized=True):
                self.fail("Corrupted staged contents were handed off")
        self.assert_no_owned_stages()
        self.assertEqual([observed(self.still), observed(self.movie)], self.before)

    def test_both_staged_identities_are_current_at_pair_handoff(self):
        def change_still_during_movie_verification(path):
            if path.suffix == ".mov":
                still, = self.photo_dir.glob(".kimng-stage.*/*")
                still.write_bytes(b"x" * still.stat().st_size)
            return open_inspection_fd(path)

        with (
            patch("kim_live_photo_stage.open_inspection_fd",
                  side_effect=change_still_during_movie_verification),
            self.assertRaisesRegex(ValueError, "before pair handoff"),
        ):
            with stage_live_photo_pair(self.plan, staging_authorized=True):
                self.fail("A changed verified stage was handed off")
        self.assert_no_owned_stages()

    def test_exception_from_use_of_verified_pair_still_cleans_both_stages(self):
        with self.assertRaisesRegex(RuntimeError, "consumer failed"):
            with stage_live_photo_pair(self.plan, staging_authorized=True):
                raise RuntimeError("consumer failed")
        self.assert_no_owned_stages()
        self.assertFalse(self.still_target.exists())
        self.assertFalse(self.movie_target.exists())
