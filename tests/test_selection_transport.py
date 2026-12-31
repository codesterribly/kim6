"""Focused tests for shared large-selection transport (COLLECTION-05)."""

import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SRC_BIN = Path(__file__).resolve().parents[1] / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))

import kim_selection  # noqa: E402


def _synthetic_10k_paths() -> list[str]:
    specials = [
        "/mixed dir/café résumé 日本語/IMG 0001.jpg",
        "/dir with spaces/-leading-dash.png",
        "/dir'\"quotes/file\nnewline\ttab.tiff",
        "/a/b/c/--selection-file",
        "/emoji/camera_📷_final (1).heic",
    ]
    base = [
        f"/collection/album_{i % 37:02d}/photo space {i:05d} 日本語.jpg"
        for i in range(10000 - len(specials))
    ]
    return specials + base


class SelectionTransportTests(unittest.TestCase):
    def test_small_selection_uses_direct_argv(self):
        paths = ["/tmp/one.jpg", "/tmp/two image.png"]
        args, transport = kim_selection.prepare_selection_arguments(
            ["-B", "kim_metadata_launch.py", "browser"],
            paths,
        )
        self.assertIsNone(transport)
        self.assertEqual(
            args,
            ["-B", "kim_metadata_launch.py", "browser", "--", *paths],
        )

    def test_10000_path_round_trip_preserves_exact_membership_and_order(self):
        paths = _synthetic_10k_paths()
        self.assertEqual(len(paths), 10000)

        args, transport = kim_selection.prepare_selection_arguments(
            ["-B", "kim_metadata_launch.py", "statistics"],
            paths,
        )
        self.assertIsNotNone(transport)
        assert transport is not None
        self.assertTrue(transport.exists())
        self.assertLess(sum(len(a.encode()) for a in args), 512)

        dir_mode = stat.S_IMODE(os.lstat(transport.parent).st_mode)
        file_mode = stat.S_IMODE(os.lstat(transport).st_mode)
        self.assertEqual(dir_mode, 0o700)
        self.assertEqual(file_mode, 0o600)

        expanded = kim_selection.expand_selection_arguments(args[2:])
        self.assertEqual(expanded[:2], ["statistics", "--"])
        self.assertEqual(expanded[2:], paths)
        self.assertFalse(transport.exists())
        self.assertFalse(transport.parent.exists())

    def test_subprocess_10000_path_transport_and_cleanup(self):
        paths = _synthetic_10k_paths()
        args, transport = kim_selection.prepare_selection_arguments(
            [
                sys.executable,
                "-B",
                "-c",
                (
                    "import json, sys; "
                    f"sys.path.insert(0, {str(SRC_BIN)!r}); "
                    "from kim_selection import expand_selection_arguments; "
                    "out = expand_selection_arguments(sys.argv[1:]); "
                    "assert out[0] == '--'; "
                    "print(json.dumps({'count': len(out) - 1, 'first': out[1], 'last': out[-1]}))"
                ),
            ],
            paths,
        )
        self.assertIsNotNone(transport)
        assert transport is not None
        result = subprocess.run(args, capture_output=True, text=True, check=True, timeout=30)
        self.assertIn('"count": 10000', result.stdout)
        self.assertFalse(transport.exists())
        self.assertFalse(transport.parent.exists())

    def test_rejects_symlink_substitution_without_deleting_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            victim = root / "victim.txt"
            victim.write_bytes(b"KIMNGSEL1\01\0/a.jpg\0")
            os.chmod(victim, 0o600)

            private_dir = root / "kimng-selection-symlink"
            private_dir.mkdir(mode=0o700)
            link = private_dir / "selection.bin"
            link.symlink_to(victim)

            with self.assertRaises((OSError, ValueError)):
                kim_selection.read_selection_file(link, remove=True)
            self.assertTrue(victim.exists())
            self.assertEqual(victim.read_bytes(), b"KIMNGSEL1\01\0/a.jpg\0")

    def test_rejects_non_private_permissions(self):
        transport = kim_selection.write_selection_file(["/a.jpg"])
        try:
            os.chmod(transport, 0o644)
            with self.assertRaises(ValueError):
                kim_selection.read_selection_file(transport, remove=False)
            os.chmod(transport, 0o600)
            os.chmod(transport.parent, 0o755)
            with self.assertRaises(ValueError):
                kim_selection.read_selection_file(transport, remove=False)
        finally:
            os.chmod(transport.parent, 0o700)
            os.chmod(transport, 0o600)
            kim_selection.remove_selection_file(transport)

    def test_rejects_malformed_payloads(self):
        bad_payloads = [
            b"NOTMAGIC\01\0/a.jpg\0",
            b"KIMNGSEL1\0bad\0/a.jpg\0",
            b"KIMNGSEL1\02\0/a.jpg\0",
            b"KIMNGSEL1\01\0/a.jpg",
            b"KIMNGSEL1\00\0\0",
            b"KIMNGSEL1\01\0\0",
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                transport = kim_selection.write_selection_file(["/placeholder.jpg"])
                transport.write_bytes(payload)
                with self.assertRaises(ValueError):
                    kim_selection.read_selection_file(transport, remove=True)
                self.assertFalse(transport.exists())

    def test_expand_selection_arguments_edge_cases(self):
        # No flag -> untouched.
        raw = ["browser", "--", "--selection-file", "/literal.jpg"]
        self.assertEqual(kim_selection.expand_selection_arguments(raw), raw)

        # Duplicate flag -> ValueError.
        with self.assertRaises(ValueError):
            kim_selection.expand_selection_arguments(
                ["browser", "--selection-file", "a", "--selection-file", "b"]
            )

        # Missing value -> ValueError.
        with self.assertRaises(ValueError):
            kim_selection.expand_selection_arguments(["browser", "--selection-file"])

    def test_stale_transport_cleanup_preserves_fresh_and_unrelated_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            stale = Path(tmp) / "kimng-selection-stale"
            stale.mkdir(mode=0o700)
            stale_file = stale / "selection.bin"
            stale_file.write_bytes(b"KIMNGSEL1\01\0/a.jpg\0")
            os.chmod(stale_file, 0o600)
            old_ts = os.stat(stale).st_mtime - 7200
            os.utime(stale, (old_ts, old_ts))

            fresh = Path(tmp) / "kimng-selection-fresh"
            fresh.mkdir(mode=0o700)
            fresh_file = fresh / "selection.bin"
            fresh_file.write_bytes(b"KIMNGSEL1\01\0/b.jpg\0")
            os.chmod(fresh_file, 0o600)

            unrelated = Path(tmp) / "unrelated-dir"
            unrelated.mkdir(mode=0o700)
            os.utime(unrelated, (old_ts, old_ts))

            kim_selection._cleanup_stale_selection_dirs(tmp)

            self.assertFalse(stale.exists())
            self.assertTrue(fresh_file.exists())
            self.assertTrue(unrelated.exists())

    def test_launch_collection_application_cleans_up_on_start_failure(self):
        import kim_collection_ui
        from PySide6.QtCore import QProcess
        from PySide6.QtWidgets import QMessageBox

        paths = _synthetic_10k_paths()
        captured = {}

        def fake_start_detached(_exe, cmd_args):
            captured["args"] = list(cmd_args)
            return False, 0

        with (
            patch.object(QProcess, "startDetached", side_effect=fake_start_detached),
            patch.object(QMessageBox, "warning"),
        ):
            started = kim_collection_ui.launch_collection_application(
                None, "kim_metadata_launch.py", "statistics", paths, "Image Statistics"
            )

        self.assertFalse(started)
        self.assertIn("--selection-file", captured["args"])
        idx = captured["args"].index("--selection-file")
        transport = Path(captured["args"][idx + 1])
        self.assertFalse(transport.exists())
        self.assertFalse(transport.parent.exists())

    def test_remove_selection_file_ignores_unrelated_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            unrelated = Path(tmp) / "important.bin"
            unrelated.write_bytes(b"keep")
            kim_selection.remove_selection_file(unrelated)
            self.assertTrue(unrelated.exists())


if __name__ == "__main__":
    unittest.main()
