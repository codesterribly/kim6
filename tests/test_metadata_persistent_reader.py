"""Qualify persistent private-stage metadata transport against stdin."""

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "src/bin")
)

from kim_metadata_reader import (
    _PERSISTENT_TAGS,
    embedded_fields,
    owned_metadata_stage,
    staged_metadata_session,
)
from kim_process import (
    ProcessCancelled,
    inspection_context,
    open_inspection_fd,
)


def comparable(fields):
    return Counter(
        (key, json.dumps(value, sort_keys=True))
        for key, value in fields
        if key.split(":")[:2] != ["File", "System"]
    )


def signature(path, *, include_atime=False):
    with os.fdopen(open_inspection_fd(path), "rb") as stream:
        info = os.fstat(stream.fileno())

        result = (
            info.st_dev, info.st_ino, info.st_mode,
            info.st_uid, info.st_gid, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            hashlib.file_digest(stream, "sha256").hexdigest(),
        )

        return (
            result + (info.st_atime_ns,)
            if include_atime else result
        )


@unittest.skipUnless(
    shutil.which("exiftool") and shutil.which("ffmpeg"),
    "ExifTool and FFmpeg required",
)
class PersistentMetadataTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(
            prefix="kimng-persistent-test-"
        )

        cls.addClassCleanup(temp.cleanup)

        cls.root = Path(temp.name)
        cls.stage = cls.root / ".kimng-stage.test"
        cls.stage.mkdir(mode=0o700)
        cls.paths = []

        for index in range(3):
            path = cls.stage / f"sample-{index}.jpg"

            subprocess.run([
                "ffmpeg", "-hide_banner", "-v", "error",
                "-f", "lavfi",
                "-i", "color=blue:size=128x96",
                "-frames:v", "1", "-threads", "1",
                str(path),
            ], check=True, timeout=30)

            subprocess.run([
                "exiftool", "-overwrite_original",
                f"-EXIF:Artist=Artist {index}",
                f"-XMP-dc:Title=Title {index}",
                str(path),
            ], check=True, capture_output=True, timeout=30)

            cls.paths.append(path)

    def setUp(self):
        stage = owned_metadata_stage(self.stage)
        stage.__enter__()
        self.addCleanup(stage.__exit__, None, None, None)

    def test_unapproved_stage_name_does_not_authorize_persistence(self):
        other = self.root / ".kimng-stage.unapproved"
        other.mkdir(mode=0o700, exist_ok=True)
        path = other / "source.jpg"
        shutil.copyfile(self.paths[0], path)

        with staged_metadata_session() as reader:
            embedded_fields(path, _PERSISTENT_TAGS)
            self.assertIsNone(reader.process)

            with self.assertRaisesRegex(
                ValueError, "authorized private stage"
            ):
                reader.read(path, _PERSISTENT_TAGS)

    def test_inventory_equivalence_and_process_reuse(self):
        expected = {
            path: comparable(
                embedded_fields(path, _PERSISTENT_TAGS)
            )
            for path in self.paths
        }

        signatures = {
            path: signature(path)
            for path in self.paths
        }

        with staged_metadata_session() as reader:
            self.assertIsNone(reader.process)

            for path in (
                *self.paths, self.paths[0], self.paths[-1]
            ):
                self.assertEqual(
                    comparable(
                        embedded_fields(path, _PERSISTENT_TAGS)
                    ),
                    expected[path],
                )

            self.assertEqual(reader.starts, 1)
            self.assertEqual(reader.requests, 5)

            process = reader.process

        self.assertIsNone(reader.process)
        self.assertIsNotNone(process.returncode)

        for path in self.paths:
            self.assertEqual(signature(path), signatures[path])

    def test_original_inspection_keeps_protected_stdin(self):
        path = self.root / "original.jpg"
        shutil.copyfile(self.paths[0], path)

        before = signature(path, include_atime=True)

        with staged_metadata_session() as reader:
            embedded_fields(path, _PERSISTENT_TAGS)

            self.assertIsNone(reader.process)
            self.assertEqual(reader.requests, 0)

        self.assertEqual(
            signature(path, include_atime=True),
            before,
        )

    def test_arbitrary_options_are_not_sent(self):
        with staged_metadata_session() as reader:
            with self.assertRaisesRegex(
                ValueError, "Unsupported persistent"
            ):
                reader.read(
                    self.paths[0],
                    ("-EXIF:Artist=unapproved",),
                )

            self.assertIsNone(reader.process)

    def test_nonprivate_file_is_rejected_by_transport(self):
        path = self.root / "external.jpg"
        shutil.copyfile(self.paths[0], path)

        with staged_metadata_session() as reader:
            with self.assertRaisesRegex(
                ValueError, "private stage"
            ):
                reader.read(path, _PERSISTENT_TAGS)

            self.assertIsNone(reader.process)

    def test_error_response_does_not_contaminate_next_request(self):
        path = self.stage / "invalid.jpg"

        # Establish a real metadata extraction failure with the
        # authoritative one-shot transport before testing persistence.
        candidates = (
            b"",
            b"\\xff\\xd8",
            b"\\xff\\xd8\\xff\\xe1\\xff\\xff",
            b"\\x89PNG\\r\\n\\x1a\\n",
            bytes(range(256)),
        )

        for candidate in candidates:
            path.write_bytes(candidate)

            try:
                embedded_fields(path, _PERSISTENT_TAGS)
            except ValueError:
                break
        else:
            self.fail(
                "Could not establish an independent ExifTool failure"
            )

        expected = comparable(
            embedded_fields(self.paths[0], _PERSISTENT_TAGS)
        )

        with staged_metadata_session() as reader:
            embedded_fields(self.paths[1], _PERSISTENT_TAGS)
            requests = reader.requests

            with self.assertRaises(ValueError):
                embedded_fields(path, _PERSISTENT_TAGS)

            self.assertEqual(reader.requests, requests + 1)

            actual = comparable(
                embedded_fields(self.paths[0], _PERSISTENT_TAGS)
            )

            self.assertEqual(actual, expected)

    def test_timeout_reaps_process_and_restarts_cleanly(self):
        with staged_metadata_session() as reader:
            embedded_fields(
                self.paths[0], _PERSISTENT_TAGS
            )

            process = reader.process

            os.kill(process.pid, signal.SIGSTOP)

            with self.assertRaises(subprocess.TimeoutExpired):
                reader.read(
                    self.paths[1],
                    _PERSISTENT_TAGS,
                    timeout=0.2,
                )

            self.assertIsNone(reader.process)
            self.assertIsNotNone(process.returncode)

            embedded_fields(
                self.paths[2], _PERSISTENT_TAGS
            )

            self.assertEqual(reader.starts, 2)

    def test_cancellation_reaps_process(self):
        import time

        with staged_metadata_session() as reader:
            embedded_fields(
                self.paths[0], _PERSISTENT_TAGS
            )

            process = reader.process
            os.kill(process.pid, signal.SIGSTOP)

            started = time.monotonic()

            with inspection_context(
                cancelled=lambda: (
                    time.monotonic() - started > 0.2
                )
            ):
                with self.assertRaises(ProcessCancelled):
                    reader.read(
                        self.paths[1], _PERSISTENT_TAGS
                    )

            self.assertIsNone(reader.process)
            self.assertIsNotNone(process.returncode)


if __name__ == "__main__":
    unittest.main()


class PersistentPublicationTests(unittest.TestCase):

    @unittest.skipUnless(
        shutil.which("exiftool") and shutil.which("magick"),
        "ExifTool and ImageMagick required",
    )
    def test_reviewed_batch_reuses_reader_and_preserves_sources(self):
        import kim_metadata_execution_plan as contracts

        from kim_metadata_editor import (
            Draft, FIELD_SPECS, new_destination,
        )
        from kim_metadata_reader import read_metadata

        with tempfile.TemporaryDirectory(
            prefix="kimng-persistent-publication-"
        ) as directory:
            root = Path(directory)
            destination = root / "published"
            destination.mkdir()

            sources = []
            drafts = {}

            title = next(
                field for field in FIELD_SPECS
                if field.key == "title"
            )

            for index in range(4):
                path = root / f"source-{index}.jpg"

                subprocess.run([
                    "magick", "-size", "64x48",
                    "xc:blue", str(path),
                ], check=True, capture_output=True, timeout=30)

                source = str(path)
                sources.append(source)

                drafts[source] = {
                    "title": Draft(
                        "Replace",
                        f"Reviewed title {index}",
                        new_destination(source, title),
                        authorize_new_target=True,
                    )
                }

            records = read_metadata(sources)

            plan = contracts.build_execution_contract(
                sources, records, drafts,
                destination_directory=str(destination),
            )

            plan = contracts.qualify_editor_review(plan)

            self.assertFalse(plan.blocked)

            originals = [
                signature(Path(source), include_atime=True)
                for source in sources
            ]

            with staged_metadata_session() as reader:
                session = contracts.open_execution_session(
                    plan, approved_seal=plan.seal,
                )

                for image in plan.images:
                    self.assertTrue(
                        contracts.execute_approved_image(
                            session,
                            image.source,
                            approved_seal=plan.seal,
                        )
                    )

                self.assertEqual(reader.starts, 1)
                self.assertEqual(reader.requests, 8)

                process = reader.process

            self.assertIsNotNone(process.returncode)

            self.assertEqual(
                originals,
                [
                    signature(Path(source), include_atime=True)
                    for source in sources
                ],
            )

            self.assertEqual(
                set(destination.iterdir()),
                {
                    Path(image.output.path)
                    for image in plan.images
                },
            )

            for index, image in enumerate(plan.images):
                fields = embedded_fields(
                    image.output.path,
                    ["-XMP-dc:Title"],
                )

                self.assertTrue(
                    any(
                        value == f"Reviewed title {index}"
                        for _, value in fields
                    )
                )
