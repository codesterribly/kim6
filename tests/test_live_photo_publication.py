"""Focused tests of F05 paired publication through real filesystem links."""
from dataclasses import replace
import errno
import os
from pathlib import Path
import stat
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from kim_live_photo import Association, Resource
from kim_live_photo_plan import LivePhotoPlan, ResourceOutput
from kim_live_photo_publication import publish_live_photo_pair
from kim_metadata_reader import MetadataEntry
from kim_process import identity, inspection_context, open_inspection_fd


def read_protected(path):
    with os.fdopen(open_inspection_fd(path), "rb") as stream:
        return stream.read()


def source_snapshot(path):
    return (identity(path), path.stat().st_atime_ns, read_protected(path))


class LivePhotoPublicationTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.still_dir = self.root / "still-outputs"
        self.movie_dir = self.root / "movie-outputs"
        self.still_dir.mkdir()
        self.movie_dir.mkdir()
        self.still = self.root / "still.jpg"
        self.movie = self.root / "movie.mov"
        self.still.write_bytes(b"still content with association metadata")
        self.movie.write_bytes(b"movie content with association and timing metadata")
        self.sources = (self.still, self.movie)
        for source in self.sources:
            os.utime(source, ns=(1_660_000_000_000_000_000, 1_670_000_000_000_000_000))
        self.before = tuple(map(source_snapshot, self.sources))
        self.still_target = self.still_dir / "review.jpg"
        self.movie_target = self.movie_dir / "review.mov"

        def planned(role, path, kind, target):
            tag = MetadataEntry("ContentIdentifier", (), None, "synthetic-pair",
                                str(path), "ContentIdentifier")
            resource = Resource(str(path), tuple(identity(path)), kind, (tag,))
            parent = target.parent.stat()
            return ResourceOutput(role, resource, str(target), (parent.st_dev, parent.st_ino))

        still = planned("still", self.still, "JPEG", self.still_target)
        movie = planned("movie", self.movie, "MOV", self.movie_target)
        association = Association("verified pair", "Matching identifiers", still.resource,
                                  (movie.resource,), movie.resource)
        self.plan = LivePhotoPlan(association, (still, movie))

    def tearDown(self):
        self.assertFalse(list(self.root.rglob(".kimng-stage.*")))
        self.assertEqual(tuple(map(source_snapshot, self.sources)), self.before)

    def test_approved_pair_publishes_both_exact_outputs(self):
        result = publish_live_photo_pair(self.plan, publication_authorized=True)
        self.assertEqual(result.status, "complete")
        self.assertEqual(result.retained, (str(self.still_target), str(self.movie_target)))
        self.assertEqual(result.warnings, ())
        for target, before in zip((self.still_target, self.movie_target), self.before):
            self.assertEqual(read_protected(target), before[2])
            self.assertEqual(target.stat().st_nlink, 1)

    def test_requires_explicit_approval_before_staging(self):
        with self.assertRaisesRegex(ValueError, "approval"):
            publish_live_photo_pair(self.plan, publication_authorized=False)
        self.assertFalse(self.still_target.exists())
        self.assertFalse(self.movie_target.exists())

    def test_second_output_is_staged_and_verified_before_any_link(self):
        fsync = os.fsync

        def fail_movie_write(fd):
            info = os.fstat(fd)
            if stat.S_ISREG(info.st_mode) and info.st_size == len(self.before[1][2]):
                raise OSError("injected movie stage failure")
            fsync(fd)

        with patch.object(os, "fsync", side_effect=fail_movie_write):
            with self.assertRaisesRegex(OSError, "movie stage failure"):
                publish_live_photo_pair(self.plan, publication_authorized=True)
        self.assertFalse(self.still_target.exists())
        self.assertFalse(self.movie_target.exists())

    def test_late_second_collision_leaves_only_identified_publication_and_contender(self):
        link = os.link

        def collide(src, dst, **kwargs):
            if dst == self.movie_target.name:
                self.movie_target.write_bytes(b"contender")
            return link(src, dst, **kwargs)

        with patch.object(os, "link", side_effect=collide):
            result = publish_live_photo_pair(self.plan, publication_authorized=True)
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.retained, (str(self.still_target),))
        self.assertTrue(result.rollback_blocked)
        self.assertIn("collision", result.error)
        self.assertEqual(self.movie_target.read_bytes(), b"contender")
        self.assertEqual(read_protected(self.still_target), self.before[0][2])

    def test_cancellation_between_links_preserves_the_completed_output(self):
        cancelled = Event()
        link = os.link

        def cancel_after_link(src, dst, **kwargs):
            link(src, dst, **kwargs)
            cancelled.set()

        with inspection_context(cancelled=cancelled.is_set), patch.object(os, "link", side_effect=cancel_after_link):
            result = publish_live_photo_pair(self.plan, publication_authorized=True)
        self.assertEqual(result.status, "partial")
        self.assertTrue(result.cancelled)
        self.assertTrue(result.rollback_blocked)
        self.assertEqual(result.retained, (str(self.still_target),))
        self.assertFalse(self.movie_target.exists())

    def test_another_process_replacing_the_first_name_keeps_its_file(self):
        link = os.link

        def replace_visible_file(src, dst, **kwargs):
            link(src, dst, **kwargs)
            if dst == self.still_target.name:
                replacement = self.still_dir / "replacement"
                replacement.write_bytes(b"replacement")
                replacement.replace(self.still_target)

        with patch.object(os, "link", side_effect=replace_visible_file):
            result = publish_live_photo_pair(self.plan, publication_authorized=True)
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.publications[0].state, "replaced")
        self.assertEqual(result.retained, ())
        self.assertFalse(result.rollback_blocked)
        self.assertEqual(self.still_target.read_bytes(), b"replacement")
        self.assertFalse(self.movie_target.exists())

    def test_changed_movie_source_stops_second_publication(self):
        replacement = self.root / "replacement.mov"
        replacement.write_bytes(b"external replacement")
        replacement_snapshot = source_snapshot(replacement)
        link = os.link

        def replace_source_after_still(src, dst, **kwargs):
            link(src, dst, **kwargs)
            if dst == self.still_target.name:
                replacement.replace(self.movie)
                self.assertEqual(read_protected(self.movie), replacement_snapshot[2])
                self.assertEqual(self.movie.stat().st_atime_ns, replacement_snapshot[1])
                self.before = (self.before[0], source_snapshot(self.movie))

        with patch.object(os, "link", side_effect=replace_source_after_still):
            result = publish_live_photo_pair(self.plan, publication_authorized=True)
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.retained, (str(self.still_target),))
        self.assertIn("Source changed", result.error)
        self.assertFalse(self.movie_target.exists())

    def test_retargeted_movie_directory_is_not_used_after_still_link(self):
        alias = self.root / "movies-link"
        alias.symlink_to(self.movie_dir, target_is_directory=True)
        movie = replace(self.plan.outputs[1], target=str(alias / self.movie_target.name))
        plan = replace(self.plan, outputs=(self.plan.outputs[0], movie))
        unrelated = self.root / "unrelated"
        unrelated.mkdir()
        link = os.link

        def retarget_after_still(src, dst, **kwargs):
            link(src, dst, **kwargs)
            if dst == self.still_target.name:
                alias.unlink()
                alias.symlink_to(unrelated, target_is_directory=True)

        with patch.object(os, "link", side_effect=retarget_after_still):
            result = publish_live_photo_pair(plan, publication_authorized=True)
        self.assertEqual(result.status, "partial")
        self.assertIn("Destination changed", result.error)
        self.assertFalse(self.movie_target.exists())
        self.assertEqual(list(unrelated.iterdir()), [])

    def test_movie_alias_retarget_during_first_destination_sync_blocks_both_links(self):
        alias = self.root / "movie-alias"
        alias.symlink_to(self.movie_dir, target_is_directory=True)
        unrelated = self.root / "elsewhere"
        unrelated.mkdir()
        movie_output = replace(
            self.plan.outputs[1], target=str(alias / self.movie_target.name),
        )
        plan = replace(self.plan, outputs=(self.plan.outputs[0], movie_output))
        sync = os.fsync

        def retarget(fd):
            if os.path.samestat(os.fstat(fd), self.still_dir.stat()):
                alias.unlink()
                alias.symlink_to(unrelated, target_is_directory=True)
            return sync(fd)

        with patch.object(os, "fsync", retarget):
            with self.assertRaisesRegex(ValueError, "Destination changed"):
                publish_live_photo_pair(plan, publication_authorized=True)

        self.assertEqual(alias.resolve(), unrelated)
        self.assertFalse(self.still_target.exists())
        self.assertFalse(self.movie_target.exists())
        self.assertEqual(list(unrelated.iterdir()), [])

    def test_replaced_movie_source_during_second_destination_sync_leaves_still_only(self):
        replacement = self.root / "replacement.mov"
        replacement.write_bytes(b"external replacement")
        sync = os.fsync

        def replace_on_sync(fd):
            if self.still_target.exists() and os.path.samestat(os.fstat(fd), self.movie_dir.stat()):
                replacement.replace(self.movie)
                self.before = (self.before[0], source_snapshot(self.movie))
            return sync(fd)

        with patch.object(os, "fsync", replace_on_sync):
            result = publish_live_photo_pair(self.plan, publication_authorized=True)

        self.assertFalse(replacement.exists())
        self.assertEqual(result.status, "partial")
        self.assertIn("Source changed", result.error)
        self.assertEqual(result.retained, (str(self.still_target),))
        self.assertFalse(self.movie_target.exists())

    def test_late_directory_sync_failure_keeps_both_outputs_with_warning(self):
        fsync = os.fsync
        movie_directory = self.movie_dir.stat()

        def fail_after_both_visible(fd):
            info = os.fstat(fd)
            if self.movie_target.exists() and (info.st_dev, info.st_ino) == (
                movie_directory.st_dev, movie_directory.st_ino,
            ):
                raise OSError(errno.EIO, "injected post-link sync failure")
            fsync(fd)

        with patch.object(os, "fsync", side_effect=fail_after_both_visible):
            result = publish_live_photo_pair(self.plan, publication_authorized=True)
        self.assertEqual(result.status, "complete")
        self.assertEqual(result.retained, (str(self.still_target), str(self.movie_target)))
        self.assertIn("injected post-link sync failure", result.warnings[0])
