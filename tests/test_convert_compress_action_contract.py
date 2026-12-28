"""Dolphin Convert/Compress launchers through the real CLI parsers and trace dispatch."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

from kim_compress_core import parse_compress_args
from kim_convert import parse_convert_args

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "src/kim_convertcompress.desktop.in"
DISPATCHER = ROOT / "src/bin/kim_all"


class ConvertCompressActionContractTests(unittest.TestCase):
    def setUp(self):
        self.actions = {}
        for section in TEMPLATE.read_text().split("[Desktop Action ")[1:]:
            action_id, _, body = section.partition("]")
            for line in body.splitlines():
                if line.startswith("Exec="):
                    self.actions[action_id] = shlex.split(line.removeprefix("Exec="))

    def test_menu_order_and_cli_requests(self):
        expected_formats = ("avif", "bmp", "gif", "heic", "jpg", "jp2",
                            "jxl", "pdf", "png", "tiff", "webp")
        path = "-leading name ü.jpg"
        commands = list(self.actions.values())
        self.assertEqual(len(commands), 17)
        self.assertEqual([cmd[1] for cmd in commands[12:14]],
                         ["kim_pdf_pages.py", "kim_pdf_extract.py"])
        order = next(line.removeprefix("Actions=").strip(";").split(";")
                     for line in TEMPLATE.read_text().splitlines() if line.startswith("Actions="))
        self.assertEqual([action for action in order if action != "_SEPARATOR_"], list(self.actions))
        self.assertEqual(order[-4], "_SEPARATOR_")

        for command, fmt in zip(commands[:12], (*expected_formats, "")):
            with self.subTest(format=fmt):
                self.assertEqual(command[:2], ["python3", "kim_convert.py"])
                self.assertEqual(command[-2:], ["--", "%F"])
                self.assertIn("--preview", command)
                request = parse_convert_args([*command[2:-1], path])
                self.assertEqual(request["format"], fmt)
                self.assertEqual(request["files"], [path])
                self.assertEqual(request["custom"], not fmt)
                self.assertEqual(request["bmp5"], fmt == "bmp")
                self.assertTrue(request["preview"])

        compression = (
            ("150CompressRecommended", "recommended", 85, 6),
            ("160CompressMaximum", "maximum", 70, 9),
            ("170CompressCustom", "custom", None, 6),
        )
        for action, preset, quality, png_level in compression:
            with self.subTest(action=action):
                command = self.actions[action]
                self.assertEqual(command[:2], ["python3", "kim_compress.py"])
                self.assertEqual(command[-2:], ["--", "%F"])
                request = parse_compress_args([*command[2:-1], path])
                self.assertTrue(request.interactive)
                self.assertEqual((request.preset, request.quality, request.png_level),
                                 (preset, quality, png_level))
                self.assertEqual(request.raw_files, (path,))

    def test_traced_dispatch_reaches_same_entry_points_and_preserves_arguments(self):
        with tempfile.TemporaryDirectory() as temporary:
            shim = Path(temporary) / "python3"
            shim.write_text('#!/bin/sh\nprintf "%s\\0" "$KIMNG_TRACE" "$@"\nexit 23\n')
            shim.chmod(0o700)
            env = {**os.environ, "PATH": temporary + os.pathsep + os.environ["PATH"]}
            for action, operation in (("010ConvertAVIF", "convert"),
                                      ("150CompressRecommended", "compress")):
                command = self.actions[action]
                args = [*command[2:-1], "-leading name ü.jpg"]
                with self.subTest(operation=operation):
                    result = subprocess.run(
                        ["bash", str(DISPATCHER), "trace", operation, *args],
                        env=env, capture_output=True, text=True, timeout=5,
                    )
                    self.assertEqual(result.returncode, 23)
                    self.assertEqual(result.stdout.split("\0")[:-1],
                                     ["1", str(DISPATCHER.parent / command[1]), *args])

            unknown = subprocess.run(
                ["bash", str(DISPATCHER), "trace", "unknown-image-action", "--", "a.jpg"],
                env=env, capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(unknown.returncode, 1)
            self.assertEqual(unknown.stdout, "")
            self.assertIn("Unknown command: unknown-image-action", unknown.stderr)
