"""Private-stage atime tolerance must not weaken original protection."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import kim_metadata_reader as reader


class PrivateStageMetadataIdentityTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)
        self.stage = self.root / ".kimng-stage.regression"
        self.stage.mkdir(mode=0o700)

    def inspect_with_mutation(self, path, mutation, **options):
        path.write_bytes(b"metadata identity regression")
        real_run = reader.run_process

        def run(*args, **kwargs):
            mutation(path)
            return subprocess.CompletedProcess(
                args[0], 0,
                stdout=b'[{"SourceFile":"-","EXIF:Artist":"Test"}]',
                stderr=b"",
            )

        with patch.object(reader, "run_process", side_effect=run):
            return reader.embedded_fields(
                path, ["-Artist"], **options
            )

    def advance_atime(self, path):
        info = path.stat()

        os.utime(path, ns=(
            info.st_atime_ns + 5_000_000_000,
            info.st_mtime_ns,
        ))

    def simulated_atime_only(self, path, **options):
        path.write_bytes(b"metadata identity regression")

        # Simulate a desktop read without using utime, which would
        # also change ctime and invalidate the intended test.
        original = reader._source_identity
        calls = 0

        def observed(info):
            nonlocal calls
            calls += 1
            identity = original(info)

            if calls > 2:
                return (
                    identity[:7]
                    + (identity[7] + 5_000_000_000,)
                    + identity[8:]
                )

            return identity

        result = subprocess.CompletedProcess(
            [], 0,
            stdout=b'[{"SourceFile":"-","EXIF:Artist":"Test"}]',
            stderr=b"",
        )

        with patch.object(
            reader, "_source_identity", side_effect=observed
        ), patch.object(
            reader, "run_process", return_value=result
        ):
            return reader.embedded_fields(
                path, ["-Artist"], **options
            )

    def test_private_staged_input_tolerates_atime_only(self):
        fields = self.simulated_atime_only(
            self.stage / "source.jpg"
        )
        self.assertEqual(fields, [("EXIF:Artist", "Test")])

    def test_private_staged_output_tolerates_atime_only(self):
        fields = self.simulated_atime_only(
            self.stage / "output.jpg", staged_output=True
        )
        self.assertEqual(fields, [("EXIF:Artist", "Test")])

    def test_original_rejects_atime_change(self):
        with self.assertRaisesRegex(
            ValueError, "Source changed during metadata inspection"
        ):
            self.simulated_atime_only(self.root / "original.jpg")

    def test_nonprivate_stage_rejects_atime_change(self):
        self.stage.chmod(0o755)

        with self.assertRaisesRegex(
            ValueError, "Source changed during metadata inspection"
        ):
            self.simulated_atime_only(self.stage / "source.jpg")

    def test_private_stage_rejects_content_change(self):
        def mutate(path):
            path.write_bytes(b"changed content")

        with self.assertRaisesRegex(
            ValueError, "Source changed during metadata inspection"
        ):
            self.inspect_with_mutation(
                self.stage / "source.jpg", mutate
            )

    def test_private_stage_rejects_ctime_change(self):
        with self.assertRaisesRegex(
            ValueError, "Source changed during metadata inspection"
        ):
            self.inspect_with_mutation(
                self.stage / "source.jpg", self.advance_atime
            )

    def test_private_stage_rejects_inode_replacement(self):
        def mutate(path):
            replacement = path.with_suffix(".replacement")
            replacement.write_bytes(b"metadata identity regression")
            replacement.replace(path)

        with self.assertRaisesRegex(
            ValueError, "Source changed during metadata inspection"
        ):
            self.inspect_with_mutation(
                self.stage / "source.jpg", mutate
            )


if __name__ == "__main__":
    unittest.main()
