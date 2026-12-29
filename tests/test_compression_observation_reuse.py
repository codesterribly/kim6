"""Compression settings-to-review reuse with real protected JPEG inspection."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QWidget

import kim_compress_core
from kim_action_dialog import SourceHeaders
from kim_preview import build_compression_plan
from kim_process import ProcessCancelled, inspection_context
from test_compress_py01 import _observe


class CompressionObservationReuseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_qualified_fallback_reuses_settings_observation_until_source_changes(self):
        fixture = Path(__file__).resolve().parent / "fixtures/hdr/dual.jpg"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "fixture.jpg"
            source.write_bytes(fixture.read_bytes())
            os.utime(source, ns=(1_600_000_000_000_000_000, source.stat().st_mtime_ns))
            before = _observe(source)
            path = str(source)
            owner = QWidget()
            owner.kind = "compress"
            worker = SourceHeaders([path], owner)
            worker.run()
            self.assertEqual(worker.problems, {})
            options = ["85", "85", "85", "6", "Plane", "false"]
            hdr = worker.headers[path]
            scope = dict(expected_identities=worker.stamps,
                         inspected_formats={path: (hdr[2], *hdr[:2])},
                         inspected_auxiliary=worker.auxiliary)
            dest = root / "shared"
            dest.mkdir()

            def plan(directory="", previous=None, observations=None):
                return build_compression_plan(
                    "create", directory, "compressed", "suffix", options, [path],
                    previous_plan=previous, **scope, **(observations or {}),
                )

            original = plan()
            reuse = {"inspected_fallback_warnings": worker.fallback_warnings}
            with patch.object(kim_compress_core, "check_compression_eligibility",
                              wraps=kim_compress_core.check_compression_eligibility) as inspect:
                self.assertEqual(plan(observations=reuse), original)
                moved = plan(str(dest), original, reuse)
                options[0] = "80"
                changed = plan(str(dest), moved, reuse)
                self.assertEqual(changed["entries"][0]["warnings"], original["entries"][0]["warnings"])
                self.assertEqual(changed["entries"][0]["preservation_class"], "Partial")
                self.assertEqual(changed["entries"][0]["target"], str(dest / "fixture_compressed.jpg"))
                inspect.assert_not_called()

            with inspection_context(cancelled=lambda: True), self.assertRaises(ProcessCancelled):
                plan(observations=reuse)
            self.assertEqual(_observe(source), before)

            subprocess.run(["exiftool", "-overwrite_original", "-Artist=metadata edit", path],
                           check=True, capture_output=True, timeout=5)
            stale = plan(observations=reuse)["entries"][0]
            self.assertEqual(stale["status"], "error")
            self.assertIn("Source changed", stale["error"])

            replacement = root / "replacement.jpg"
            replacement.write_bytes(fixture.read_bytes())
            replacement.replace(source)
            stale = plan(observations=reuse)["entries"][0]
            self.assertEqual(stale["status"], "error")
            self.assertIn("Source changed", stale["error"])
