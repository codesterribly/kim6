"""Permanent regression tests for shared source observation reuse (PY-OBS-01)."""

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

import kim_image_encoding as enc
from kim_process import source_token


class SourceObservationReuseTests(unittest.TestCase):
    def setUp(self):
        enc._IMAGE_OBSERVATIONS.clear()
        self.tmp = tempfile.TemporaryDirectory(prefix="kimng-obs-reuse-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _make_image(self, name: str, *args: str) -> Path:
        path = self.root / name
        subprocess.run(["magick", *args, str(path)], check=True)
        return path

    def test_compatible_projections_and_regard_warnings_hit_reuse(self):
        for ext in ("jpg", "png", "tiff", "webp", "gif"):
            with self.subTest(format=ext):
                enc._IMAGE_OBSERVATIONS.clear()
                path = self._make_image(f"sample.{ext}", "-size", "64x48", "xc:steelblue")
                token = source_token(path.lstat())
                orig_decode = enc._decode_image_descriptor
                calls = []

                def spy(fd, **kw):
                    calls.append((kw.get("fields"), kw.get("regard_warnings", True), kw.get("full_decode", False)))
                    return orig_decode(fd, **kw)

                # Capture ground-truth uncached outputs first.
                gt_whzc = orig_decode_stdout(path, token, "%w|%h|%z|%[colorspace]\n")
                gt_orient = orig_decode_stdout(path, token, "%[orientation]")
                gt_cz = orig_decode_stdout(path, token, "%[colorspace]|%z")
                gt_cs = orig_decode_stdout(path, token, "%[colorspace]", regard_warnings=False)
                gt_wh = orig_decode_stdout(path, token, "%w %h", regard_warnings=False)

                enc._IMAGE_OBSERVATIONS.clear()
                with patch.object(enc, "_decode_image_descriptor", side_effect=spy):
                    enc.inspect_image_source(path, token, fields="%m|%w|%h\n")
                    r_whzc = enc.inspect_image_source(path, token, fields="%w|%h|%z|%[colorspace]\n")
                    r_orient = enc.inspect_image_source(path, token, fields="%[orientation]")
                    r_cz = enc.inspect_image_source(path, token, fields="%[colorspace]|%z")
                    r_cs = enc.inspect_image_fields(path, fields="%[colorspace]")
                    r_wh = enc.inspect_image_fields(path, fields="%w %h")

                self.assertEqual(len(calls), 1)
                self.assertEqual(r_whzc.stdout.decode("ascii"), gt_whzc)
                self.assertEqual(r_orient.stdout.decode("ascii"), gt_orient)
                self.assertEqual(r_cz.stdout.decode("ascii"), gt_cz)
                self.assertEqual(r_cs, gt_cs)
                self.assertEqual(r_wh, gt_wh)

    def test_regard_warnings_false_miss_does_not_populate_cache(self):
        path = self._make_image("miss.png", "-size", "32x24", "xc:crimson")
        token = source_token(path.lstat())
        orig_decode = enc._decode_image_descriptor
        calls = []

        def spy(fd, **kw):
            calls.append((kw.get("fields"), kw.get("regard_warnings", True)))
            return orig_decode(fd, **kw)

        with patch.object(enc, "_decode_image_descriptor", side_effect=spy):
            # Miss with regard_warnings=False must run uncached and NOT populate cache.
            enc.inspect_image_fields(path, fields="%[colorspace]")
            self.assertEqual(len(calls), 1)
            self.assertFalse(calls[0][1])
            self.assertEqual(len(enc._IMAGE_OBSERVATIONS), 0)

            # Subsequent regard_warnings=True call populates the cache cleanly.
            enc.inspect_image_source(path, token, fields="%m|%w|%h\n")
            self.assertEqual(len(calls), 2)
            self.assertTrue(calls[1][1])
            self.assertEqual(len(enc._IMAGE_OBSERVATIONS), 1)

            # Now regard_warnings=False reuses the strictly stronger cached observation.
            enc.inspect_image_fields(path, fields="%w %h")
            self.assertEqual(len(calls), 2)

    def test_full_decode_limits_and_explicit_operand_bypass_cache(self):
        path = self._make_image("bypass.png", "-size", "32x24", "xc:gold")
        token = source_token(path.lstat())
        orig_decode = enc._decode_image_descriptor
        calls = []

        def spy(fd, **kw):
            calls.append((kw.get("full_decode", False), kw.get("operand", "-"), kw.get("limits", ())))
            return orig_decode(fd, **kw)

        with patch.object(enc, "_decode_image_descriptor", side_effect=spy):
            enc.inspect_image_source(path, token, fields="%m|%w|%h\n")
            enc.inspect_image_source(path, token, fields="%m|%w|%h\n", full_decode=True)
            enc.inspect_image_source(path, token, fields="%m|%w|%h\n", operand="PNG:-")
            enc.inspect_image_source(path, token, fields="%m|%w|%h\n", limits=("memory", "64MiB"))

        self.assertEqual(len(calls), 4)
        self.assertTrue(calls[1][0])
        self.assertEqual(calls[2][1], "PNG:-")
        self.assertEqual(calls[3][2], ("memory", "64MiB"))

    def test_identity_change_invalidates_cached_observation(self):
        path = self._make_image("mutate.jpg", "-size", "32x24", "xc:red")
        token_a = source_token(path.lstat())
        r1 = enc.inspect_image_source(path, token_a, fields="%w|%h\n")
        self.assertEqual(r1.stdout.decode("ascii"), "32|24\n")

        # Replace with different dimensions.
        replacement = self._make_image("replacement.jpg", "-size", "48x16", "xc:blue")
        replacement.replace(path)
        token_b = source_token(path.lstat())
        self.assertNotEqual(token_a, token_b)

        r2 = enc.inspect_image_source(path, token_b, fields="%w|%h\n")
        self.assertEqual(r2.stdout.decode("ascii"), "48|16\n")
        with self.assertRaises(ValueError):
            enc.inspect_image_source(path, token_a, fields="%w|%h\n")


def orig_decode_stdout(path: Path, token, fields: str, *, regard_warnings: bool = True) -> str:
    from kim_process import open_inspection_fd

    fd = open_inspection_fd(path)
    try:
        res = enc._decode_image_descriptor(fd, fields=fields, regard_warnings=regard_warnings)
    finally:
        os.close(fd)
    return res.stdout.decode("ascii")


if __name__ == "__main__":
    unittest.main()
