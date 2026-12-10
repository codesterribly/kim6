#!/usr/bin/env python3
"""KIMng focused release regression checks.

Uses disposable inputs only. Never modifies user photographs.
Runs static packaging/menu checks and actual Flip tests.
"""

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from support import Workspace


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src"
RUNTIME = Path.home() / ".local/share/kio/servicemenus/kimng/bin"
DISPATCHER = SOURCE / "bin/kim_all"


def run(*args, env=None, timeout=90):
    return subprocess.run(
        [str(a) for a in args],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        timeout=timeout,
    )


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PackagingTests(unittest.TestCase):

    def test_required_runtime_files(self):
        from test_installation_inventory import inventory

        installer = (ROOT / "install.sh").read_text()

        self.assertIn(
            'source "$SOURCE_DIR/tools/install_inventory.sh"',
            installer,
        )
        self.assertIn(
            'for index in "${!runtime_files[@]}"',
            installer,
        )

        files, _, retired = inventory()

        installed_pairs = {
            (destination, source)
            for source, destination, _ in files
        }

        required = (
            "kim_all",
            "kim_collage_dialog.py",
            "kim_contactsheet_dialog.py",
            "kim_album_dialog.py",
            "kim_create_dialog.py",
            "kim_manual_viewer.py",
            "kim_settings_dialog.py",
            "kim_png_metadata.py",
            "kim_jpeg_webp_metadata.py",
            "kim_gif_metadata.py",
            "kim_tiff_verify.py",
            "kim_isobmff_verify.py",
        )

        for name in required:
            with self.subTest(name=name):
                source = SOURCE / "bin" / name
                destination = "bin/" + name

                self.assertTrue(
                    source.is_file(),
                    f"Missing source helper: {source}",
                )

                self.assertIn(
                    (destination, "src/bin/" + name),
                    installed_pairs,
                    f"Installer inventory does not map {name}",
                )

                self.assertNotIn(destination, retired)

                if name.endswith(".py"):
                    compile(
                        source.read_bytes(),
                        str(source),
                        "exec",
                    )

    def test_bash_syntax(self):
        for name in ("src/bin/kim_all", "install.sh"):
            with self.subTest(name=name):
                result = run("bash", "-n", ROOT / name)
                self.assertEqual(
                    result.returncode, 0, result.stderr
                )

    def test_creation_only_operations(self):
        import shlex

        text = (
            SOURCE / "kim_createpublish.desktop.in"
        ).read_text()

        routes = [
            shlex.split(line[5:])
            for line in text.splitlines()
            if line.startswith("Exec=")
        ]

        expected = {
            "album", "contactsheet", "collage",
            "print", "tiffjoin", "animate", "slideshow",
        }

        actual = set()

        for args in routes:
            if args[:2] != ["python3", "kim_composition.py"]:
                continue

            actual.add(args[2])
            self.assertNotIn("--overwrite", args)
            self.assertEqual(args[-2:], ["--", "%F"])

        self.assertEqual(actual, expected)

    def test_safe_publication_paths_exist(self):
        from kim_process import publish_completed_file, ProcessError

        with tempfile.TemporaryDirectory(
            prefix="kimng-publication-test-"
        ) as temporary:
            root = Path(temporary)
            stage_directory = root / "private"
            stage_directory.mkdir()

            stage = stage_directory / "verified"
            stage.write_bytes(b"verified derivative")

            original = root / "original.png"
            original.write_bytes(b"original image")

            occupied = root / "occupied.png"
            occupied.write_bytes(b"existing derivative")

            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)

            try:
                for name, expected in (
                    (original.name, b"original image"),
                    (occupied.name, b"existing derivative"),
                ):
                    with self.subTest(collision=name):
                        with self.assertRaisesRegex(
                            ProcessError, "Output collision"
                        ):
                            publish_completed_file(
                                stage, fd, name
                            )

                        self.assertEqual(
                            (root / name).read_bytes(), expected
                        )
                        self.assertEqual(
                            stage.read_bytes(),
                            b"verified derivative",
                        )

                output = root / "approved.png"

                self.assertFalse(output.exists())

                self.assertEqual(
                    publish_completed_file(
                        stage, fd, output.name
                    ),
                    output.name,
                )

                self.assertEqual(
                    output.read_bytes(),
                    b"verified derivative",
                )

                self.assertEqual(
                    original.read_bytes(),
                    b"original image",
                )

                self.assertEqual(
                    occupied.read_bytes(),
                    b"existing derivative",
                )

                self.assertTrue(stage.exists())

                self.assertEqual(
                    {item.name for item in root.iterdir()},
                    {
                        "private", "original.png",
                        "occupied.png", "approved.png",
                    },
                )

            finally:
                os.close(fd)


    def test_composition_destination_safety(self):
        import sys
        from unittest.mock import patch

        with patch.object(
            sys, "path",
            [str(SOURCE / "bin"), *sys.path],
        ):
            from kim_composition import (
                choose_cli_target,
                freeze_composition,
                verify_composition,
            )

        with tempfile.TemporaryDirectory(
            prefix="kimng-destination-safety-"
        ) as directory:
            root = Path(directory)

            source = root / "original.png"
            source.write_bytes(b"original")

            occupied = root / "result.png"
            occupied.write_bytes(b"existing")

            selected = [str(source)]

            target = choose_cli_target(
                occupied,
                selected,
                extensions=(".png",),
            )

            self.assertEqual(
                Path(target),
                root / "result_1.png",
            )

            plan = freeze_composition(
                selected, target
            )

            verify_composition(plan)

            with self.assertRaises(ValueError):
                choose_cli_target(
                    source,
                    selected,
                    extensions=(".png",),
                )

            Path(target).write_bytes(b"late collision")

            with self.assertRaises(ValueError):
                verify_composition(plan)

            self.assertEqual(
                source.read_bytes(),
                b"original",
            )

            self.assertEqual(
                occupied.read_bytes(),
                b"existing",
            )

            self.assertEqual(
                Path(target).read_bytes(),
                b"late collision",
            )


class WebExportTests(unittest.TestCase):

    FORMATS = ("jpg", "png", "webp", "avif")
    SIZES = (2048, 1200, 640)


    def test_twelve_menu_presets(self):
        import shlex
        from collections import Counter

        found = []

        for path in SOURCE.glob("*.desktop.in"):
            for line in path.read_text().splitlines():
                if not line.startswith("Exec="):
                    continue

                args = shlex.split(line[5:])

                if "--web-export" not in args:
                    continue

                self.assertEqual(
                    args[:2], ["python3", "kim_recipe_core.py"]
                )
                self.assertEqual(args[-2:], ["--", "%F"])

                fmt = args[args.index("--web-export") + 1]
                size = int(args[args.index("--web-size") + 1])

                if fmt == "jpeg":
                    fmt = "jpg"

                found.append((fmt, size))

        expected = [
            (fmt, size)
            for fmt in self.FORMATS
            for size in self.SIZES
        ]

        self.assertEqual(Counter(found), Counter(expected))

    def test_image_encoders_available(self):
        formats = run("magick", "-list", "format")
        self.assertEqual(formats.returncode, 0, formats.stderr)

        for fmt in self.FORMATS:
            with self.subTest(format=fmt):
                # Write binary image data to a temporary file.
                # The text-mode subprocess helper must not decode it.
                with tempfile.TemporaryDirectory(
                    prefix="kimng-encoder-"
                ) as directory:
                    output = Path(directory) / f"test.{fmt}"
                    result = run(
                        "magick", "-size", "19x13",
                        "gradient:red-blue",
                        f"{fmt.upper()}:{output}",
                    )
                    self.assertEqual(
                        result.returncode, 0,
                        f"{fmt} encoder failed: {result.stderr}",
                    )
                    self.assertTrue(output.is_file())
                    self.assertGreater(output.stat().st_size, 0)

                    identification = run(
                        "identify", "-format", "%m %w %h", output
                    )
                    self.assertEqual(
                        identification.returncode, 0,
                        identification.stderr,
                    )
                    expected_format = "JPEG" if fmt == "jpg" else fmt.upper()
                    self.assertEqual(
                        identification.stdout,
                        f"{expected_format} 19 13",
                    )


    def test_webexport_dispatcher_present(self):
        import kim_recipe_core as core

        self.assertEqual(
            set(core.WEB_EXPORT_FORMATS),
            {"jpeg", "png", "webp", "avif"},
        )
        self.assertEqual(
            set(core.WEB_EXPORT_SIZES),
            {2048, 1200, 640},
        )

        for fmt in self.FORMATS:
            for size in self.SIZES:
                with self.subTest(format=fmt, size=size):
                    recipe = core.resolve_web_export_preset(
                        fmt, size, quality=90
                    )
                    steps = {
                        step["op"]: step
                        for step in recipe["steps"]
                    }
                    self.assertEqual(
                        steps["image.convert"]["format"],
                        "jpeg" if fmt == "jpg" else fmt,
                    )
                    self.assertEqual(
                        steps["image.resize"]["max_width"], size
                    )
                    self.assertEqual(
                        steps["image.resize"]["max_height"], size
                    )
                    self.assertFalse(
                        steps["image.resize"]["upscale"]
                    )
                    self.assertIn("metadata.strip_all", steps)


class FlipFunctionalTests(unittest.TestCase):

    def setUp(self):
        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.w.use_real_transform()
        self.w.env["KIM_POLICY"] = "create"
        self.w.env["KIM_NAME_AFFIX_POSITION"] = "suffix"
        self.path = self.w.path("input")
        self.path.mkdir()

        # Distinctive colored regions expose horizontal/vertical
        # orientation mistakes.
        self.source = self.path / "fixture.png"
        created = run(
            "magick", "-size", "37x23",
            "xc:white",
            "-fill", "red",
            "-draw", "rectangle 0,0 11,22",
            "-fill", "blue",
            "-draw", "rectangle 12,0 36,7",
            f"PNG:{self.source}",
        )

        self.assertEqual(
            created.returncode, 0, created.stderr
        )
        self.original_hash = sha256(self.source)

    def invoke(self, operation):
        self.w.use_headless_image_reviews()
        result = self.w.python_action(
            "kim_transform.py", "flipflop", operation, "--", self.source,
        )

        self.assertEqual(
            result.returncode, 0,
            f"Flip {operation} failed:\n"
            f"stdout: {result.stdout}\n"
            f"stderr: {result.stderr}",
        )

        self.assertEqual(
            sha256(self.source),
            self.original_hash,
            "Original image was modified",
        )

        outputs = sorted(
            p for p in self.path.glob("*.png")
            if p != self.source
        )

        self.assertTrue(
            outputs,
            f"No derived output for {operation}",
        )

        return outputs

    def test_horizontal_flip_pixels(self):
        outputs = self.invoke("flop")

        expected = self.path / "expected.png"
        result = run(
            "magick",
            self.source,
            "-flop",
            expected,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        candidate = outputs[-1]

        comparison = run(
            "compare",
            "-metric", "AE",
            expected,
            candidate,
            "null:",
        )
        self.assertEqual(
            comparison.returncode, 0,
            f"Horizontal flip pixels differ: "
            f"{comparison.stderr}",
        )

    def test_vertical_flip_pixels(self):
        outputs = self.invoke("flip")

        expected = self.path / "expected.png"
        result = run(
            "magick",
            self.source,
            "-flip",
            expected,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        comparison = run(
            "compare",
            "-metric", "AE",
            expected,
            outputs[-1],
            "null:",
        )
        self.assertEqual(
            comparison.returncode, 0,
            f"Vertical flip pixels differ: "
            f"{comparison.stderr}",
        )

    def test_collision_protection(self):
        first = self.invoke("flop")
        count_before = len(first)

        second = self.invoke("flop")

        self.assertGreater(
            len(second),
            count_before,
            "Repeated flip did not create another file",
        )

        self.assertEqual(
            sha256(self.source),
            self.original_hash,
        )

        for output in second:
            self.assertGreater(output.stat().st_size, 0)

    def test_png_format_preserved(self):
        outputs = self.invoke("flop")

        result = run(
            "identify",
            "-format", "%m %w %h",
            outputs[-1],
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "PNG 37 23")



class RotateReleaseTests(unittest.TestCase):
    """Actual rotation, format preservation and collision tests."""

    def setUp(self):
        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.w.use_real_transform()
        self.w.env["KIM_POLICY"] = "create"
        self.w.env["KIM_NAME_AFFIX_POSITION"] = "suffix"
        self.directory = self.w.path("input")
        self.directory.mkdir()
        self.source = self.directory / "rotation_fixture.png"

        result = run(
            "magick", "-size", "37x23", "xc:white",
            "-fill", "red",
            "-draw", "rectangle 0,0 11,22",
            "-fill", "blue",
            "-draw", "rectangle 12,0 36,7",
            f"PNG:{self.source}",
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        self.original_hash = sha256(self.source)

    def rotate(self, angle):
        before = set(self.directory.glob("*.png"))
        self.w.use_headless_image_reviews()

        result = self.w.python_action(
            "kim_transform.py", "rotate", "--angle", str(angle), "--", self.source,
        )

        self.assertEqual(
            result.returncode, 0,
            f"Rotate {angle} failed: {result.stderr}"
        )
        self.assertEqual(
            sha256(self.source),
            self.original_hash,
            "Rotation changed the original image",
        )

        new_files = set(self.directory.glob("*.png")) - before
        self.assertEqual(
            len(new_files), 1,
            f"Expected one new rotated image: {new_files}",
        )
        return next(iter(new_files))

    def test_rotate_90(self):
        self.verify_rotation(90, "23 37")

    def test_rotate_180(self):
        self.verify_rotation(180, "37 23")

    def test_rotate_270(self):
        self.verify_rotation(270, "23 37")

    def verify_rotation(self, angle, dimensions):
        output = self.rotate(angle)

        info = run(
            "identify", "-format", "%m %w %h", output
        )
        self.assertEqual(info.returncode, 0, info.stderr)
        self.assertEqual(info.stdout, "PNG " + dimensions)

        expected = self.directory / "reference.png"
        reference = run(
            "magick", self.source,
            "-rotate", str(angle),
            f"PNG:{expected}",
        )
        self.assertEqual(
            reference.returncode, 0, reference.stderr
        )

        comparison = run(
            "compare", "-metric", "AE",
            expected, output, "null:",
        )
        self.assertEqual(
            comparison.returncode, 0,
            f"Rotation {angle} differs: {comparison.stderr}",
        )

    def test_rotate_collision(self):
        first = self.rotate(90)
        first_hash = sha256(first)

        second = self.rotate(90)

        self.assertNotEqual(first, second)
        self.assertEqual(sha256(first), first_hash)
        self.assertEqual(sha256(self.source), self.original_hash)


class WebExportFunctionalTests(unittest.TestCase):
    """Execute all twelve Web Export menu presets."""

    FORMATS = {
        "jpg": "JPEG",
        "png": "PNG",
        "webp": "WEBP",
        "avif": "HEIC",
    }
    SIZES = {
        2048: (960, 540),
        1200: (960, 540),
        640: (640, 360),
    }

    def setUp(self):
        self.w = Workspace()
        self.addCleanup(self.w.close)

        self.directory = self.w.root
        self.source = self.w.path("web_fixture.png")
        self.destination = self.w.path("exports")
        self.destination.mkdir()

        result = run(
            "magick",
            "-size", "960x540",
            "gradient:red-blue",
            f"PNG:{self.source}",
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        self.original_hash = sha256(self.source)

        self.w.env["KIM_POLICY"] = "create"
        self.w.env["KIM_NAME_AFFIX_POSITION"] = "suffix"

        # Use the existing real-image and simulated-dialog adapters.
        self.w.use_real_web_email()
        self.w.use_real_metadata_tools()

    def tearDown(self):
        # Workspace cleanup is registered with addCleanup().
        pass


    def export(self, fmt, size):
        import kim_recipe_core as core

        before = set(self.destination.iterdir())

        recipe = core.resolve_web_export_preset(
            fmt,
            size,
            quality=90,
            color="srgb",
            affix="web",
            affix_position="suffix",
            destination=str(self.destination),
        )

        sources = [self.source]

        rows = core.preview(
            recipe, sources, number_collisions=True
        )

        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0].problems, rows[0].problems)

        approved = core.approve_rows(recipe, sources, rows)

        results = core.execute(
            recipe, sources, approved_plan=approved
        )

        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]["ok"], results[0])

        self.assertEqual(
            sha256(self.source),
            self.original_hash,
            "Web Export changed the original image",
        )

        new_files = set(self.destination.iterdir()) - before
        self.assertEqual(len(new_files), 1)

        output = next(iter(new_files))
        self.assertEqual(output, Path(approved[0].output))
        return output

    def test_all_twelve_presets(self):
        for fmt in self.FORMATS:
            for size, dimensions in self.SIZES.items():
                with self.subTest(format=fmt, size=size):
                    output = self.export(fmt, size)

                    self.assertEqual(
                        output.suffix.lower(),
                        "." + fmt,
                    )
                    self.assertGreater(output.stat().st_size, 0)

                    info = run(
                        "identify", "-format",
                        "%m %w %h", output,
                    )
                    self.assertEqual(
                        info.returncode, 0, info.stderr
                    )

                    actual_format, width, height = (
                        info.stdout.split()
                    )

                    if fmt == "avif":
                        self.assertIn(
                            actual_format, ("HEIC", "AVIF")
                        )
                    else:
                        self.assertEqual(
                            actual_format,
                            self.FORMATS[fmt],
                        )

                    self.assertEqual(
                        (int(width), int(height)),
                        dimensions,
                    )

                    # Web exports must not carry source
                    # comments or ordinary descriptive tags.
                    metadata = run(
                        "exiftool", "-s3",
                        "-Comment",
                        "-Description",
                        "-ImageDescription",
                        "-GPSLatitude",
                        "-GPSLongitude",
                        output,
                    )
                    self.assertEqual(
                        metadata.returncode, 0,
                        metadata.stderr,
                    )
                    self.assertEqual(
                        metadata.stdout.strip(), "",
                        f"Unexpected web metadata: "
                        f"{metadata.stdout}",
                    )

    def test_web_export_collision(self):
        first = self.export("png", 640)
        original_export_hash = sha256(first)

        second = self.export("png", 640)

        self.assertNotEqual(first, second)
        self.assertEqual(
            sha256(first),
            original_export_hash,
            "Existing export was overwritten",
        )
        self.assertEqual(
            sha256(self.source),
            self.original_hash,
        )

    def test_source_metadata_not_copied(self):
        tag = run(
            "exiftool", "-overwrite_original",
            "-Comment=KIMNG_RELEASE_TEST_MARKER",
            self.source,
        )
        self.assertEqual(
            tag.returncode, 0, tag.stderr
        )

        self.original_hash = sha256(self.source)

        source_metadata = run(
            "exiftool", "-s3", "-Comment", self.source
        )
        self.assertIn(
            "KIMNG_RELEASE_TEST_MARKER",
            source_metadata.stdout,
        )

        output = self.export("jpg", 640)
        exported_metadata = run(
            "exiftool", "-s3", "-Comment", output
        )
        self.assertEqual(
            exported_metadata.returncode, 0,
            exported_metadata.stderr,
        )
        self.assertNotIn(
            "KIMNG_RELEASE_TEST_MARKER",
            exported_metadata.stdout,
        )


if __name__ == "__main__":
    print(f"KIMng root: {ROOT}", flush=True)
    print(f"Installed dispatcher: {DISPATCHER}", flush=True)
    unittest.main(verbosity=2)
