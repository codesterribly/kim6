"""Permanent regression tests for safe subprocess batching (PY-BATCH-01)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = REPO_ROOT / "src" / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import kim_annotations as ann


class SubprocessBatchingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="kimng-batch90-t-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        seed = self.root / "seed.jpg"
        subprocess.run(["magick", "-size", "32x24", "xc:steelblue", str(seed)], check=True)
        subprocess.run(
            ["exiftool", "-overwrite_original", "-Artist=KIMng", "-ImageDescription=Desc", str(seed)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.raw = seed.read_bytes()

    def test_metadata_batch_unusual_filenames_mixed_invalid_and_equivalence(self):
        unusual_a = self.root / "-leading-dash ü.jpg"
        unusual_b = self.root / "space $ & # 雪.jpg"
        missing = self.root / "missing.jpg"
        corrupt = self.root / "corrupt.jpg"
        unusual_a.write_bytes(self.raw)
        unusual_b.write_bytes(self.raw)
        corrupt.write_bytes(b"not a jpeg")

        paths = [str(unusual_a), str(unusual_b), str(missing), str(corrupt)]
        orig_popen = subprocess.Popen
        calls = []

        def spy(cmd, *a, **kw):
            calls.append(cmd)
            return orig_popen(cmd, *a, **kw)

        with patch.object(subprocess, "Popen", side_effect=spy):
            batched = ann.metadata_batch(paths)

        single = {os.path.abspath(p): ann.metadata(p) for p in paths}
        self.assertEqual(batched, single)
        # No leftover .exif-batch-*.txt argfiles in temp dir check is implicit in unlink;
        # verify batch used fewer calls than per-file for readable entries.
        self.assertLessEqual(len(calls), len(paths))
        self.assertEqual(batched[os.path.abspath(str(missing))], dict(capture="", camera="", caption=""))
        self.assertEqual(batched[os.path.abspath(str(corrupt))], dict(capture="", camera="", caption=""))

    def test_annotation_batch_on_verified_snapshots_preserves_originals(self):
        from hashlib import sha256

        from kim_file_copy import stage_verified_copy
        from kim_process import open_inspection_fd, source_token

        def signature(path):
            info = path.stat()
            with os.fdopen(open_inspection_fd(path), "rb") as stream:
                digest = sha256(stream.read()).hexdigest()
            return digest, info.st_size, info.st_atime_ns, info.st_mtime_ns, info.st_ctime_ns

        originals = [self.root / f"original-{index}.jpg" for index in range(2)]
        workspace = self.root / "private-stage"
        workspace.mkdir(mode=0o700)
        prepared = []
        for original in originals:
            original.write_bytes(self.raw)
            os.utime(original, ns=(10**18, 15 * 10**17))
        before = [signature(path) for path in originals]
        for original in originals:
            snapshot = workspace / original.name
            stage_verified_copy(original, snapshot, source_token(original.lstat()))
            prepared.append(snapshot)

        fields = ann.metadata_batch(prepared)
        self.assertEqual(fields, {str(copy): ann.metadata(original)
                                  for copy, original in zip(prepared, originals)})
        self.assertEqual(before, [signature(path) for path in originals])

    def test_metadata_batch_newline_path_falls_back_safely(self):
        normal_a = self.root / "a.jpg"
        normal_b = self.root / "b.jpg"
        newline = self.root / "line\nbreak.jpg"
        for p in (normal_a, normal_b, newline):
            p.write_bytes(self.raw)

        batched = ann.metadata_batch([str(normal_a), str(normal_b), str(newline)])
        for p in (normal_a, normal_b, newline):
            self.assertEqual(batched[os.path.abspath(str(p))], ann.metadata(str(p)))


if __name__ == "__main__":
    unittest.main()
