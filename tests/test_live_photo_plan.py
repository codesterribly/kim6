"""Focused tests of the F05 read-only planning contract."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import kim_live_photo
from kim_destination import CollisionBlockedError
from kim_live_photo_plan import build_live_photo_plan, verify_live_photo_plan
from kim_process import ProcessCancelled, inspection_context, open_inspection_fd


IDENTIFIER = "synthetic-pair"
MOVIE_KEY = "com.apple.quicktime.content.identifier"


def observed(path):
    fd = open_inspection_fd(path)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        return (
            info.st_dev, info.st_ino, info.st_size, info.st_mode,
            info.st_atime_ns, info.st_mtime_ns, info.st_ctime_ns,
            hashlib.file_digest(stream, "sha256").hexdigest(),
        )


class LivePhotoPlanTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.still = self.root / "still.jpg"
        self.movie = self.root / "companion.mov"
        self.still.write_bytes(b"JPEG:synthetic-pair")
        self.movie.write_bytes(b"MOV:synthetic-pair")
        for source in (self.still, self.movie):
            os.utime(source, ns=(1_660_000_000_000_000_000, 1_670_000_000_000_000_000))
        self.photos = self.root / "photos"
        self.movies = self.root / "movies"
        self.photos.mkdir()
        self.movies.mkdir()
        self.still_target = self.photos / "reviewed.JPG"
        self.movie_target = self.movies / "reviewed.MOV"
        self.calls = []

    def tool(self, args, *, stdin, limit, timeout):
        """Replay external observations while the real recognizer owns the fd."""
        self.assertTrue(fcntl.fcntl(stdin, fcntl.F_GETFL) & os.O_NOATIME)
        self.assertLessEqual(limit, 256 * 1024)
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, 10)
        kind, identifier = os.pread(stdin, 256, 0).decode().split(":", 1)
        self.calls.append((args[0], kind))
        if args[0] == "exiftool":
            record = {"SourceFile": "-", "File:Main:FileType": kind}
            if kind == "JPEG":
                record.update({
                    "File:Main:ImageWidth": 24,
                    "File:Main:ImageHeight": 16,
                    "MakerNotes:Apple:Main:JPEG-APP1-IFD0-ExifIFD-MakerNotes:ContentIdentifier":
                        {"id": 17, "val": identifier},
                })
            elif kind == "MOV":
                record.update({
                    "QuickTime:Keys:Main:MOV-Movie-Meta-Keys:ContentIdentifier":
                        {"id": "content.identifier", "val": identifier},
                    "QuickTime:Track2:Doc1:MOV-Track-mebx:StillImageTime":
                        {"id": "still-image-time", "val": 0},
                    "QuickTime:Track2:Doc1:MOV-Track:SampleTime": 0.75,
                })
            payload = json.dumps([record])
        elif args[0] == "ffprobe":
            payload = json.dumps({
                "format": {"tags": {MOVIE_KEY: identifier}},
                "streams": [{
                    "codec_type": "video", "width": 24, "height": 16,
                    "disposition": {"attached_pic": 0},
                    "nb_frames": "12", "nb_read_frames": "12",
                }],
            })
        elif args[0] == "ffmpeg":
            payload = "0, qualified frame\n"
        else:
            self.fail(f"Unexpected external tool {args[0]}")
        return subprocess.CompletedProcess(args, 0, payload, "")

    def build(self, candidates=None, **kwargs):
        targets = dict(still_target=self.still_target, movie_target=self.movie_target)
        targets.update(kwargs)
        with patch.object(kim_live_photo, "location_process", side_effect=self.tool):
            return build_live_photo_plan(
                self.still, [self.movie] if candidates is None else candidates, **targets
            )

    def test_review_binds_both_resources_destinations_and_timing_without_writing(self):
        before = tuple(map(observed, (self.still, self.movie)))
        # A same-identifier sibling is deliberately outside the explicit inventory.
        (self.root / "unselected.mov").write_bytes(b"MOV:synthetic-pair")
        plan = self.build()
        self.assertEqual(plan.policy, "create")
        self.assertEqual(plan.operation, "live-photo-paired-copy")
        self.assertEqual(plan.association.status, "verified pair")
        self.assertEqual(plan.association.still.identifier, IDENTIFIER)
        self.assertEqual(plan.association.companion.identifier, IDENTIFIER)
        self.assertEqual(
            [(fact.name, fact.value) for fact in plan.association.companion.timing],
            [("StillImageTime", 0), ("SampleTime", 0.75)],
        )
        self.assertEqual([output.role for output in plan.outputs], ["still", "movie"])
        self.assertEqual(
            [output.target for output in plan.outputs],
            [str(self.still_target), str(self.movie_target)],
        )
        for output, source, folder in zip(
            plan.outputs, (self.still, self.movie), (self.photos, self.movies)
        ):
            self.assertEqual(output.resource.path, str(source))
            self.assertEqual(output.destination_directory, str(folder))
            self.assertEqual(output.resource.identity[:2], (source.stat().st_dev, source.stat().st_ino))
            self.assertEqual(output.destination_identity, (folder.stat().st_dev, folder.stat().st_ino))
            self.assertEqual(list(folder.iterdir()), [])
        verify_live_photo_plan(plan)
        self.assertEqual(tuple(map(observed, (self.still, self.movie))), before)

    def test_rejects_incomplete_ambiguous_mismatched_and_unsupported_inventory(self):
        match = self.root / "duplicate.mov"
        match.write_bytes(b"MOV:synthetic-pair")
        wrong = self.root / "wrong.mov"
        wrong.write_bytes(b"MOV:other")
        unsupported = self.root / "wrong-type.mov"
        unsupported.write_bytes(b"MP4:synthetic-pair")
        for candidates, expected in (
            ([], "no companion"),
            ([self.movie, match], "ambiguous association"),
            ([wrong], "conflicting identifiers"),
            ([unsupported], "unsupported representation"),
        ):
            with self.subTest(expected=expected), self.assertRaisesRegex(ValueError, expected):
                self.build(candidates)
        self.assertFalse(self.still_target.exists())
        self.assertFalse(self.movie_target.exists())

    def test_oversized_explicit_inventory_stops_at_the_recognition_limit(self):
        consumed = []

        def candidates():
            for index in range(1000):
                consumed.append(index)
                yield self.movie

        with self.assertRaisesRegex(ValueError, "More than 32"):
            self.build(candidates())
        self.assertEqual(len(consumed), kim_live_photo.MAX_CANDIDATES + 1)
        self.assertEqual(self.calls, [])

    def test_occupied_dangling_and_physically_duplicate_outputs_block_the_group(self):
        self.movie_target.symlink_to("missing")
        with self.assertRaises(CollisionBlockedError):
            self.build()
        self.assertTrue(self.movie_target.is_symlink())
        self.movie_target.unlink()

        self.still_target.write_bytes(b"existing")
        with self.assertRaises(CollisionBlockedError):
            self.build()
        self.assertEqual(self.still_target.read_bytes(), b"existing")
        self.still_target.unlink()

        alias = self.root / "photos-alias"
        alias.symlink_to(self.photos, target_is_directory=True)
        with self.assertRaises(CollisionBlockedError):
            self.build(movie_target=alias / self.still_target.name)
        self.assertEqual(list(self.photos.iterdir()), [])

    def test_source_replacement_and_late_collision_invalidate_the_plan(self):
        plan = self.build()
        self.movie_target.write_bytes(b"late contender")
        with self.assertRaisesRegex(ValueError, "Destination changed"):
            verify_live_photo_plan(plan)
        self.movie_target.unlink()

        replacement = self.root / "new.jpg"
        replacement.write_bytes(b"JPEG:synthetic-pair")
        replacement.replace(self.still)
        with self.assertRaisesRegex(ValueError, "Source changed"):
            verify_live_photo_plan(plan)

    def test_retargeting_a_logical_destination_invalidates_the_plan(self):
        alias = self.root / "movie-alias"
        alias.symlink_to(self.movies, target_is_directory=True)
        target = alias / "paired.mov"
        plan = self.build(movie_target=target)
        self.assertEqual(plan.outputs[1].target, str(target))
        alias.unlink()
        alias.symlink_to(self.photos, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Destination changed"):
            verify_live_photo_plan(plan)

    def test_changed_resource_during_inspection_is_rejected(self):
        original_tool = self.tool

        def change_during_probe(*args, **kwargs):
            response = original_tool(*args, **kwargs)
            if args[0][0] == "ffprobe":
                replacement = self.root / "new.mov"
                replacement.write_bytes(b"MOV:synthetic-pair")
                replacement.replace(self.movie)
            return response

        with patch.object(kim_live_photo, "location_process", side_effect=change_during_probe):
            with self.assertRaisesRegex(ValueError, "Resource changed during inspection"):
                build_live_photo_plan(
                    self.still, [self.movie],
                    still_target=self.still_target, movie_target=self.movie_target,
                )
        self.assertFalse(self.movie_target.exists())

    def test_wrong_target_formats_and_missing_destination_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "extension"):
            self.build(still_target=self.photos / "reviewed.png")
        with self.assertRaises((ValueError, FileNotFoundError)):
            self.build(movie_target=self.root / "missing" / "paired.mov")
        self.assertFalse(self.movie_target.exists())

    def test_cancellation_stops_before_opening_resources(self):
        with inspection_context(cancelled=lambda: True):
            with self.assertRaises(ProcessCancelled):
                self.build()
        self.assertEqual(self.calls, [])
