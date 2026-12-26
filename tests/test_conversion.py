"""K13: conversion preserves originals and validates actual encoded output."""
import base64
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from support import Workspace


def is_image_producer(call):
    """Identify an actual encoder invocation, not a read-only probe."""
    arguments = call["argv"]

    return (
        call["tool"] == "magick"
        and bool(arguments)
        and arguments[0] not in (
            "identify", "-list", "-version", "--version",
        )
    )


def conversion_test_plan(source, extension):
    """Exercise authoritative planning without depending on dialog text."""
    from kim_preview import build_plan

    source = Path(source)

    config = {
        "format": extension,
        "jpeg_scan": "",
        "jpeg_optimize": "false",
        "bmp5": "false",
        "strip_metadata": "false",
        "background": "#FFFFFF",
        "directory": str(source.parent),
    }

    plan = build_plan(
        "convert",
        "create",
        [str(source)],
        config=config,
        seeds=[
            str(source.with_suffix("." + extension))
        ],
    )

    return plan["entries"][0]


class ConversionTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Workspace()
        self.addCleanup(self.workspace.close)
        self.source = self.workspace.ppm("input/photo 雪.ppm")
        self.workspace.env["KIM_POLICY"] = "create"
        self.workspace.use_headless_image_reviews()

    def assert_clean(self):
        self.assertFalse(list(self.workspace.root.rglob(".kimng-stage.*")))
        self.assertFalse(list(self.workspace.root.rglob(".kimng-publish.lock")))
        self.assertEqual(list((self.workspace.control / "tmp").iterdir()), [])

    def assert_real_image(self, path, fmt):
        result = subprocess.run([shutil.which("identify"), "-regard-warnings", "+ping",
                                 "-format", "%m %wx%h", "-"], input=path.read_bytes(), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.decode(), fmt + " 3x2")


    def test_svg_embedded_png_conversion_review(self):
        from PySide6.QtWidgets import QApplication
        from kim_preview import base_entry, conversion_plan

        app = QApplication.instance() or QApplication([])

        embedded = self.workspace.png(
            "input/embedded-reference.png"
        )

        payload = base64.b64encode(
            embedded.read_bytes()
        ).decode("ascii")

        source = self.workspace.path(
            "input/embedded.svg"
        )

        source.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:xlink="http://www.w3.org/1999/xlink" '
            'width="3" height="2" viewBox="0 0 3 2">'
            '<image width="3" height="2" '
            'xlink:href="data:image/png;base64,'
            + payload
            + '"/></svg>',
            encoding="utf-8",
        )

        before = self.workspace.observe(source)
        entry = base_entry(str(source))

        conversion_plan(
            entry,
            {"format": "png"},
            " PNG* rw+ PNG encoder",
        )

        self.assertEqual(entry["status"], "change")
        self.assertEqual(entry["input_format"], "SVG")

        self.assertTrue(
            any(
                "rasterized at 3 x 2" in warning
                for warning in entry["warnings"]
            )
        )

        self.assertEqual(
            before, self.workspace.observe(source)
        )

    def test_real_svg_conversion_preserves_source(self):
        source = self.workspace.path("input/vector.svg")

        source.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'width="3" height="2" viewBox="0 0 3 2">'
            '<rect width="2" height="2" fill="#ff0000"/>'
            '</svg>',
            encoding="utf-8",
        )

        before = self.workspace.observe(source)

        self.workspace.use_real_conversion()

        result = self.workspace.python_action(
            "kim_convert.py", "png", source
        )

        self.assertEqual(
            result.returncode, 0, result.stderr
        )

        self.assert_real_image(
            source.with_suffix(".png"), "PNG"
        )

        self.assertEqual(
            before, self.workspace.observe(source)
        )

        self.assert_clean()

    def test_svg_external_reference_is_blocked(self):
        from kim_preview import base_entry, conversion_plan

        source = self.workspace.path(
            "input/external.svg"
        )

        source.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:xlink="http://www.w3.org/1999/xlink" '
            'width="3" height="2">'
            '<image width="3" height="2" '
            'xlink:href="file:///etc/passwd"/>'
            '</svg>',
            encoding="utf-8",
        )

        before = self.workspace.observe(source)

        with self.assertRaises(ValueError):
            conversion_plan(
                base_entry(str(source)),
                {"format": "png"},
                " PNG* rw+ PNG encoder",
            )

        self.assertEqual(
            before, self.workspace.observe(source)
        )

        self.assertFalse(
            source.with_suffix(".png").exists()
        )

    def test_conversion_impacts_are_source_specific(self):
        from kim_preview import conversion_impact_warnings

        plain = conversion_impact_warnings(
            'JPEG', {'format': 'jpeg'}, {}, False, 8
        )
        self.assertFalse(
            any(note.startswith('Transparency:') for note in plain)
        )
        self.assertTrue(
            any(note.startswith('Image quality:') for note in plain)
        )

        alpha = conversion_impact_warnings(
            'JPEG', {'format': 'jpeg'},
            {
                'ExifIFD:DateTimeOriginal': '2026:01:01 12:00:00',
                'XMP-dc:Description': 'Example',
            },
            True, 16,
        )
        self.assertTrue(
            any(note.startswith('Transparency:') for note in alpha)
        )
        self.assertTrue(
            any(note.startswith('Color precision:') for note in alpha)
        )

        gif = conversion_impact_warnings(
            'GIF', {'format': 'gif'},
            {'IPTC:Caption-Abstract': 'Caption'},
            True, 8,
        )
        self.assertTrue(
            any('IPTC-IIM' in note for note in gif)
        )
        self.assertTrue(
            any(note.startswith('Color palette:') for note in gif)
        )

    def test_png_alpha_is_detected_in_conversion_plan(self):
        from unittest.mock import patch
        from kim_preview import base_entry, conversion_plan

        source = self.workspace.path('input/transparent.png')

        subprocess.run(
            [
                shutil.which('magick'),
                '-size', '4x4',
                'xc:none',
                'PNG32:' + str(source),
            ],
            check=True,
            capture_output=True,
            timeout=20,
        )

        before = self.workspace.observe(source)
        entry = base_entry(str(source))

        with patch('kim_preview.read_metadata', return_value={}):
            conversion_plan(
                entry,
                {'format': 'jpeg'},
                ' JPEG* rw+ JPEG encoder',
            )

        self.assertEqual('change', entry['status'])
        self.assertTrue(
            any(
                note.startswith('Transparency:')
                for note in entry['warnings']
            ),
            entry['warnings'],
        )
        self.assertEqual(before, self.workspace.observe(source))

    def test_conversion_review_shows_selected_image_impacts(self):
        from PySide6.QtWidgets import QApplication
        from kim_preview import qt_classes

        app = QApplication.instance() or QApplication([])
        view = qt_classes()[0]()

        try:
            plan = {
                'operation': 'convert',
                'policy': 'create',
                'total': 2,
                'config': {'format': 'jpeg'},
                'entries': [
                    {
                        'source': str(self.source),
                        'status': 'change',
                        'publication': 'create',
                        'target': str(self.source.with_suffix('.jpg')),
                        'input_format': 'PPM',
                        'warnings': [
                            'Transparency: JPEG cannot preserve alpha.'
                        ],
                        'rows': [[
                            'source.ppm', 'output.jpg', '/tmp',
                            'PPM to JPEG', 'Ready'
                        ]],
                    },
                    {
                        'source': str(self.source),
                        'status': 'skip',
                        'publication': 'create',
                        'warnings': [],
                        'skip_reason': 'Already JPEG',
                        'rows': [[
                            'source.ppm', '(no output)', '',
                            'Already JPEG', 'Skipped'
                        ]],
                    },
                ],
            }

            view.show_plan(plan)
            self.assertIn(
                'Transparency:',
                view.impact_details.toPlainText(),
            )

            view.table.selectRow(1)

            self.assertIn(
                'Skipped: Already JPEG',
                view.impact_details.toPlainText(),
            )
        finally:
            view.cancel_thumbnails()
            view.close()
            view.deleteLater()

    def test_convert_review_destination_and_back_navigation(self):
        import time
        from PySide6.QtWidgets import QApplication
        from kim_preview import qt_classes

        app = QApplication.instance() or QApplication([])
        second = self.workspace.ppm(
            'another-directory/second image.ppm'
        )
        shared = self.workspace.path('shared-output')
        shared.mkdir(parents=True, exist_ok=True)

        sources = [self.source, second]
        spec = {
            'operation': 'convert',
            'policy': 'create',
            'files': [str(path) for path in sources],
            'seeds': [
                str(path.with_suffix('.png'))
                for path in sources
            ],
            'config': {
                'format': 'png',
                'return_to_settings': 'true',
            },
        }

        before = [
            self.workspace.observe(path)
            for path in sources
        ]

        dialog = qt_classes()[2](spec)

        def wait_for_plan():
            deadline = time.monotonic() + 20

            while time.monotonic() < deadline:
                app.processEvents()

                if dialog.failure is not None:
                    self.fail(
                        "Convert inspection failed: "
                        + str(dialog.failure)
                    )

                if (
                    dialog.worker is None
                    and dialog.plan is not None
                    and not dialog.initial_plan_pending
                ):
                    break

                time.sleep(0.01)

            self.assertIsNone(
                dialog.worker,
                "Convert inspection worker did not finish."
            )
            self.assertIsNotNone(
                dialog.plan,
                "Convert inspection did not produce a plan. "
                + str(dialog.failure or dialog.view.summary.text())
            )

        try:
            dialog.show()
            wait_for_plan()

            self.assertTrue(dialog.apply.isEnabled())
            self.assertIsNotNone(dialog.back_button)

            original_targets = [
                Path(entry['target'])
                for entry in dialog.plan['entries']
            ]

            for source, target in zip(
                sources, original_targets
            ):
                self.assertEqual(source.parent, target.parent)

            dialog.destination_entry.setText(str(shared))
            self.assertFalse(dialog.apply.isEnabled())

            dialog.destination_entry.returnPressed.emit()
            wait_for_plan()

            self.assertTrue(dialog.apply.isEnabled())

            revised_targets = [
                Path(entry['target'])
                for entry in dialog.plan['entries']
            ]

            self.assertTrue(
                all(target.parent == shared
                    for target in revised_targets)
            )

            for target in revised_targets:
                self.assertFalse(target.exists())

            dialog.back_button.click()
            self.assertEqual(131, dialog.result())

            self.assertEqual(
                before,
                [
                    self.workspace.observe(path)
                    for path in sources
                ],
            )

        finally:
            if dialog.worker is not None:
                dialog.worker.requestInterruption()
                dialog.worker.wait(10000)

            dialog.close()
            dialog.deleteLater()
            app.processEvents()

    def test_real_successful_create_is_destination_locally_staged(self):
        before = self.workspace.observe(self.source)
        self.workspace.use_real_conversion()
        result = self.workspace.python_action("kim_convert.py", "png", self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = self.source.with_suffix(".png")
        self.assert_real_image(output, "PNG")
        self.assertEqual(set(result.outputs), {"input/photo 雪.png"})
        producer = next(
            event for event in result.events
            if is_image_producer(event)
        )

        operand = producer["argv"][-1]

        if ":" in operand:
            operand = operand.split(":", 1)[1]

        stage = Path(operand)
        self.assertNotEqual(stage, output)
        self.assertEqual(stage.parent.parent, output.parent)
        self.assertTrue(stage.parent.name.startswith(".kimng-stage."))
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assert_clean()

    def test_wrong_encoded_format_is_rejected(self):
        before = self.workspace.observe(self.source)
        self.workspace.inject_conversion_encoder(
            self.source,
            output_base64=base64.b64encode(
                self.source.read_bytes()
            ).decode(),
        )
        result = self.workspace.python_action("kim_convert.py", "png", self.source)
        self.assertFalse(self.source.with_suffix(".png").exists())
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assertEqual(
            len(self.workspace.conversion_encoder_faults()), 1
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Failed: 1", result.stderr)
        self.assert_clean()

    def test_dangling_collision_is_numbered_and_preserved(self):
        occupied = self.source.with_suffix(".png")
        occupied.symlink_to("missing")
        before = self.workspace.observe(occupied)
        self.workspace.use_real_conversion()
        result = self.workspace.python_action("kim_convert.py", "png", self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_real_image(self.source.with_name("photo 雪_1.png"), "PNG")
        self.assertEqual(self.workspace.observe(occupied), before)
        self.assert_clean()

    def test_create_preserves_destination_aliasing_selected_source(self):
        selected = self.workspace.png("input/selected.png")
        target = self.source.with_suffix(".png")
        os.link(selected, target)
        before = {p: self.workspace.observe(p) for p in (self.source, selected, target)}
        self.workspace.approve_overwrite()
        self.workspace.use_real_conversion()
        result = self.workspace.python_action("kim_convert.py", "png", self.source, selected)
        self.assertEqual(
            result.returncode, 0,
            (result.stderr, result.events),
        )

        output = self.source.with_name("photo 雪_1.png")

        self.assert_real_image(output, "PNG")

        self.assertNotEqual(
            output.stat().st_ino,
            selected.stat().st_ino,
        )

        self.assertEqual(
            target.stat().st_ino,
            selected.stat().st_ino,
        )
        for p, state in before.items():
            self.assertEqual(self.workspace.observe(p), state)
        self.assert_clean()


    def test_cancel_after_output_does_not_publish(self):
        from unittest.mock import patch

        import kim_process
        from kim_destination import publish_reviewed_derivative

        before = self.workspace.observe(self.source)

        entry = conversion_test_plan(self.source, "png")

        self.assertEqual(entry["status"], "change", entry)

        target = Path(entry["target"])
        cancelled = False

        with kim_process.private_stage_workspace(
            target.parent
        ) as directory:
            stage = directory / "output.png"

            reference = self.workspace.png(
                ".control/cancellation-reference.png"
            )

            shutil.copyfile(reference, stage)

            self.assertTrue(stage.is_file())
            self.assertGreater(stage.stat().st_size, 0)

            cancelled = True

            with kim_process.inspection_context(
                cancelled=lambda: cancelled
            ):
                with patch(
                    "kim_process.os.link",
                    wraps=os.link,
                ) as link:
                    with self.assertRaises(
                        kim_process.ProcessCancelled
                    ):
                        publish_reviewed_derivative(
                            entry, stage
                        )

                    link.assert_not_called()

            self.assertFalse(target.exists())

        self.assertFalse(directory.exists())

        self.assertEqual(
            self.workspace.observe(self.source),
            before,
        )

        self.assert_clean()

    def test_real_authorized_overwrite_keeps_mode_and_fresh_timestamp(self):
        # Convert is strictly create-only: an existing target is never overwritten,
        # and the converted derivative publishes to a fresh numbered filename.
        target = self.workspace.png("input/photo 雪.png")
        target.chmod(0o640)
        os.utime(target, (1_600_000_000, 1_600_000_000))
        old = self.workspace.observe(target)
        source_before = self.workspace.observe(self.source)
        self.workspace.approve_overwrite()
        self.workspace.use_real_conversion()
        result = self.workspace.python_action("kim_convert.py", "png", self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = self.workspace.path("input/photo 雪_1.png")
        self.assert_real_image(output, "PNG")
        self.assertEqual(self.workspace.observe(target), old)
        self.assertEqual(self.workspace.observe(self.source), source_before)
        self.assert_clean()

    def test_create_collisions_and_duplicate_basenames_batch(self):
        second = self.workspace.ppm("input/photo 雪.pnm")
        occupied = self.workspace.png("input/photo 雪.png")
        directory = self.workspace.path("input/photo 雪_1.png")
        directory.mkdir()
        link = self.workspace.path("input/photo 雪_2.png")
        link.symlink_to(occupied.name)
        before = {p: self.workspace.observe(p) for p in (self.source, second, occupied, directory, link)}
        self.workspace.use_real_conversion()
        result = self.workspace.python_action("kim_convert.py", "png", self.source, second)
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("photo 雪_3.png", "photo 雪_4.png"):
            self.assert_real_image(self.source.with_name(name), "PNG")
        for p, state in before.items():
            self.assertEqual(self.workspace.observe(p), state)
        self.assert_clean()

    def test_duplicate_basenames_receive_distinct_derivatives(self):
        second = self.workspace.ppm("input/photo 雪.pnm")

        before = {
            path: self.workspace.observe(path)
            for path in (self.source, second)
        }

        self.workspace.use_real_conversion()

        result = self.workspace.python_action(
            "kim_convert.py", "png", self.source, second
        )

        self.assertEqual(
            result.returncode, 0,
            (result.stderr, result.events),
        )

        for name in ("photo 雪.png", "photo 雪_1.png"):
            self.assert_real_image(
                self.source.with_name(name), "PNG"
            )

        for path, state in before.items():
            self.assertEqual(
                self.workspace.observe(path), state
            )

        self.assert_clean()

    def test_symlinked_parent_mapping_duplicates_rejected(self):
        alias = self.workspace.path("alias")
        alias.symlink_to(self.source.parent, target_is_directory=True)
        self.workspace.approve_overwrite()
        result = self.workspace.python_action("kim_convert.py", "png", self.source, alias / self.source.name)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(is_image_producer(c) for c in result.calls))
        self.assert_clean()

    def test_symlinked_parent_is_supported_for_create(self):
        alias = self.workspace.path("alias")
        alias.symlink_to(self.source.parent, target_is_directory=True)
        self.workspace.use_real_conversion()
        result = self.workspace.python_action("kim_convert.py", "png", alias / self.source.name)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_real_image(self.source.with_suffix(".png"), "PNG")
        self.assert_clean()


    def test_review_preserves_logical_conversion_paths(self):
        from kim_preview import build_plan, convert_approval_plan

        alias = self.workspace.path("alias")
        alias.symlink_to(self.source.parent, target_is_directory=True)

        selected = alias / self.source.name
        target = selected.with_suffix(".png")

        plan = build_plan(
            "convert", "create",
            [str(selected)],
            {"format": "png"},
            [str(target)],
        )

        entry = convert_approval_plan(plan)["entries"][0]

        self.assertEqual(entry["source"], str(selected))
        self.assertEqual(entry["target"], str(target))
        self.assertEqual(entry["rows"][0][2], str(alias))

        info = self.source.parent.stat()
        self.assertEqual(
            entry["destination"]["parent"],
            [info.st_dev, info.st_ino],
        )

    def test_review_alias_collision_keys_are_physical(self):
        from kim_preview import allocate

        alias = self.workspace.path("alias")
        alias.symlink_to(self.source.parent, target_is_directory=True)

        reserved = set()

        first = self.source.with_suffix(".png")
        second = alias / first.name

        first_target = allocate(
            str(self.source), str(first), "create", reserved,
            preserve_alias=True,
        )

        second_target = allocate(
            str(self.source), str(second), "create", reserved,
            preserve_alias=True,
        )

        self.assertEqual(first_target, str(first))
        self.assertEqual(
            second_target,
            str(alias / (first.stem + "_1.png")),
        )

    def test_reviewed_conversion_alias_publication(self):
        import tempfile
        from kim_destination import publish_reviewed_derivative
        from kim_preview import build_plan, convert_approval_plan

        physical = self.workspace.path("destination")
        physical.mkdir()

        alias = self.workspace.path("destination-alias")
        alias.symlink_to(physical, target_is_directory=True)

        target = alias / "converted.png"

        plan = build_plan(
            "convert", "create",
            [str(self.source)],
            {"format": "png"},
            [str(target)],
        )

        entry = convert_approval_plan(plan)["entries"][0]

        fixture = self.workspace.png("fixture.png")
        before = self.workspace.observe(self.source)

        with tempfile.TemporaryDirectory(
            prefix=".kimng-stage.", dir=physical
        ) as scratch:
            stage = Path(scratch) / "converted.png"
            shutil.copyfile(fixture, stage)

            publish_reviewed_derivative(entry, stage)

        self.assertEqual(entry["target"], str(target))
        self.assertTrue((physical / target.name).is_file())
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assert_clean()

    def test_reviewed_conversion_alias_redirection_blocks_publication(self):
        import tempfile
        from kim_destination import publish_reviewed_derivative
        from kim_preview import build_plan, convert_approval_plan

        first = self.workspace.path("first")
        second = self.workspace.path("second")
        first.mkdir()
        second.mkdir()

        alias = self.workspace.path("destination-alias")
        alias.symlink_to(first, target_is_directory=True)

        target = alias / "converted.png"

        plan = build_plan(
            "convert", "create",
            [str(self.source)],
            {"format": "png"},
            [str(target)],
        )

        entry = convert_approval_plan(plan)["entries"][0]
        fixture = self.workspace.png("fixture.png")
        before = self.workspace.observe(self.source)

        with tempfile.TemporaryDirectory(
            prefix=".kimng-stage.", dir=first
        ) as scratch:
            stage = Path(scratch) / "converted.png"
            shutil.copyfile(fixture, stage)

            alias.unlink()
            alias.symlink_to(second, target_is_directory=True)

            with self.assertRaisesRegex(
                ValueError, "Destination changed"
            ):
                publish_reviewed_derivative(entry, stage)

        self.assertFalse((first / target.name).exists())
        self.assertFalse((second / target.name).exists())
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assert_clean()

    def test_same_format_overwrite_is_unchanged_noop(self):
        before = self.workspace.observe(self.source)
        self.workspace.approve_overwrite()
        self.workspace.use_real_conversion()
        result = self.workspace.python_action("kim_convert.py", "PPM", self.source)
        self.assertEqual(result.returncode, 130, result.stderr)
        self.assertFalse(any(is_image_producer(c) for c in result.calls))
        self.assertEqual(self.workspace.observe(self.source), before)
        entry = conversion_test_plan(self.source, "ppm")
        self.assertEqual(entry["status"], "skip", entry)
        self.assert_clean()

    def test_same_format_create_is_noop(self):
        before = self.workspace.observe(self.source)
        self.workspace.use_real_conversion()
        result = self.workspace.python_action("kim_convert.py", "ppm", self.source)
        self.assertEqual(result.returncode, 130, result.stderr)
        self.assertEqual(result.outputs, {})
        self.assertFalse(any(
            is_image_producer(call) for call in result.calls
        ))
        self.assertFalse(
            self.source.with_name("photo 雪_1.ppm").exists()
        )
        self.assertEqual(self.workspace.observe(self.source), before)
        entry = conversion_test_plan(self.source, "ppm")
        self.assertEqual(entry["status"], "skip", entry)
        self.assert_clean()

    def test_same_format_overwrite_reencodes_when_a_jpeg_scan_option_is_requested(self):
        # Convert is strictly create-only: re-encoding with --jpeg-baseline creates
        # a separate derivative and leaves the original JPEG untouched.
        source = self.workspace.jpeg("input/same.jpg")
        self.workspace.approve_overwrite()
        self.workspace.use_real_conversion()
        before = self.workspace.observe(source)
        result = self.workspace.python_action("kim_convert.py", "--format", "jpg", "--jpeg-baseline", "--", source)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(any(call["tool"] == "magick" for call in result.calls))
        self.assertEqual(before, self.workspace.observe(source))
        output = source.with_name("same_1.jpg")
        self.assertTrue(output.is_file())
        details = subprocess.run([shutil.which("identify"), "-verbose", str(output)],
                                 check=True, capture_output=True, text=True).stdout
        self.assertRegex(details, r"Interlace:\s+None")
        self.assert_clean()

    def test_jfif_alias_applies_jpeg_scan_options(self):
        source = self.workspace.jpeg("input/jfif-alias.jpg")
        self.workspace.env["KIM_POLICY"] = "create"
        self.workspace.use_real_conversion()
        result = self.workspace.python_action("kim_convert.py", "--format", "jfif", "--jpeg-baseline", "--", source)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(any(call["tool"] == "magick" and "-interlace" in call["argv"]
                            for call in result.calls))
        output = source.with_name("jfif-alias.jfif")
        details = subprocess.run([shutil.which("identify"), "-verbose", str(output)],
                                 check=True, capture_output=True, text=True).stdout
        self.assertRegex(details, r"Interlace:\s+None")
        self.assert_clean()

    def test_real_apng_conversion_preserves_all_animation_frames(self):
        self.workspace.use_real_conversion()
        self.workspace.use_real_video_tools()
        first = self.workspace.ppm("input/apng-first.ppm")
        second = self.workspace.ppm("input/apng-second.ppm")
        second.write_bytes(b"P6\n3 2\n255\n" + bytes.fromhex(
            "000000 000000 000000 000000 ffffff 000000"))
        source = self.workspace.path("input/two-frames.gif")
        subprocess.run([shutil.which("magick"), "-delay", "20", str(first),
                        "-delay", "60", str(second), "-loop", "0", str(source)],
                       check=True, capture_output=True, timeout=15)
        before = self.workspace.observe(source)
        result = self.workspace.python_action("kim_convert.py", "apng", source)
        output = source.with_suffix(".apng")
        self.assertEqual(result.returncode, 0, (result.stderr, result.events))
        self.assertTrue(output.is_file(), result.events)
        details = subprocess.run([shutil.which("ffprobe"), "-v", "error", "-select_streams", "v:0",
                                  "-count_frames", "-show_entries", "stream=codec_name,nb_read_frames",
                                  "-of", "default=noprint_wrappers=1", str(output)], check=True,
                                 capture_output=True, text=True, timeout=15).stdout
        self.assertIn("codec_name=apng", details)
        self.assertIn("nb_read_frames=2", details)
        import struct
        data = output.read_bytes()
        offset = 8
        animation_control = None
        delays = []
        while offset + 12 <= len(data):
            length = struct.unpack_from(">I", data, offset)[0]
            kind = data[offset + 4:offset + 8]
            if kind == b'acTL':
                animation_control = struct.unpack_from(">II", data, offset + 8)
            elif kind == b'fcTL':
                numerator, denominator = struct.unpack_from(">HH", data, offset + 28)
                delays.append((numerator, denominator))
            offset += length + 12
        self.assertEqual(animation_control, (2, 0), '2 frames and infinite playback must survive')
        self.assertEqual(len(delays), 2)
        self.assertAlmostEqual(delays[0][0] / delays[0][1], 0.2, delta=0.01)
        self.assertAlmostEqual(delays[1][0] / delays[1][1], 0.6, delta=0.01)
        producer = next(call["argv"] for call in result.calls
                        if call["tool"] == "ffmpeg"
                        and "-plays" in call["argv"]
                        and "apng" in call["argv"])
        self.assertEqual(producer[producer.index("-plays") + 1], "0")
        self.assertIn(b"acTL", output.read_bytes(), "success requires a real APNG animation")
        self.assertEqual(self.workspace.observe(source), before)

        # Same-format APNG conversion without extra processing is a no-op.
        apng_before = self.workspace.observe(output)
        roundtrip = self.workspace.python_action("kim_convert.py", "apng", output)

        self.assertEqual(
            roundtrip.returncode, 130,
            (roundtrip.stderr, roundtrip.events),
        )
        self.assertEqual(roundtrip.outputs, {})
        self.assertFalse(any(
            is_image_producer(call)
            for call in roundtrip.calls
        ))
        self.assertFalse(
            output.with_name("two-frames_1.apng").exists()
        )
        self.assertEqual(self.workspace.observe(output), apng_before)
        self.assertEqual(self.workspace.observe(source), before)
        entry = conversion_test_plan(output, "apng")
        self.assertEqual(entry["status"], "skip", entry)
        self.assert_clean()

    def test_real_gif_same_format_preserves_animation_without_reencoding(self):
        self.workspace.use_real_conversion()
        magick = shutil.which("magick")
        first = self.workspace.ppm("input/gif-first.ppm")
        second = self.workspace.path("input/gif-second.ppm")
        second.write_bytes(
            b'P6\n3 2\n255\n'
            + bytes.fromhex(
                "000000 000000 000000 000000 ffffff 000000"
            )
        )
        source = self.workspace.path("input/timed.gif")
        subprocess.run(
            [magick, "-delay", "20", str(first),
             "-delay", "60", str(second),
             "-loop", "0", str(source)],
            check=True, capture_output=True, timeout=15
        )

        before = self.workspace.observe(source)
        identify = shutil.which("identify")
        exiftool = shutil.which("exiftool")

        def animation_details():
            delays = subprocess.run(
                [identify, "-format", "%T\\n", str(source)],
                check=True, capture_output=True, text=True,
                timeout=10
            ).stdout
            looping = subprocess.run(
                [exiftool, "-s", "-AnimationIterations", str(source)],
                check=True, capture_output=True, text=True,
                timeout=10
            ).stdout
            return delays, looping

        original_details = animation_details()
        self.assertEqual(original_details[0].splitlines(), ["20", "60"])
        self.assertIn("Infinite", original_details[1])

        result = self.workspace.python_action("kim_convert.py", "gif", source)

        self.assertEqual(result.returncode, 130, result.stderr)
        self.assertEqual(result.outputs, {})
        self.assertFalse(any(
            is_image_producer(call) for call in result.calls
        ))
        self.assertFalse(source.with_name("timed_1.gif").exists())
        self.assertEqual(self.workspace.observe(source), before)
        self.assertEqual(animation_details(), original_details)
        entry = conversion_test_plan(source, "gif")
        self.assertEqual(entry["status"], "skip", entry)
        self.assert_clean()

    def test_real_optional_heic_jp2_and_jxl_decoders_are_used_when_available(self):
        self.workspace.use_real_conversion()
        magick = shutil.which("magick")
        if not magick:
            self.skipTest("ImageMagick is unavailable")
        listing = subprocess.run([magick, "-list", "format"], check=True,
                                 capture_output=True, text=True).stdout
        import re
        attempted = 0
        for extension, coder in (("heic", "HEIC"), ("jp2", "JP2"), ("jxl", "JXL")):
            readable = any(re.search(r"^\s*" + coder + r"\*?\s", line)
                           and len(line.split()) > 2 and "r" in line.split()[2]
                           for line in listing.splitlines())
            if not readable:
                continue
            attempted += 1
            encoded = self.workspace.path("input/source." + extension)
            producer = subprocess.run([magick, str(self.source), coder + ":" + str(encoded)],
                                      capture_output=True, text=True, timeout=20)
            if producer.returncode != 0 or not encoded.is_file() or encoded.stat().st_size == 0:
                self.skipTest(coder + " encoder is advertised but unusable in this ImageMagick build")
            result = self.workspace.python_action("kim_convert.py", "png", encoded)
            self.assertEqual(result.returncode, 0, (coder, result.stderr, result.events))
            self.assertEqual(self.workspace.image_info(encoded.with_suffix(".png"))[0], "PNG")
        if not attempted:
            self.skipTest("No HEIC, JPEG 2000 or JPEG XL decoder is installed")
        self.assert_clean()

    def test_hdr_input_fails_closed_for_sdr_output_without_modifying_source(self):
        self.workspace.use_real_conversion()
        magick = shutil.which("magick")
        if not magick:
            self.skipTest("ImageMagick is unavailable")
        hdr = self.workspace.path("input/high-range.exr")
        subprocess.run([magick, str(self.source), "-colorspace", "RGB", "-depth", "16", str(hdr)],
                       check=True, capture_output=True, timeout=15)
        before = self.workspace.observe(hdr)
        result = self.workspace.python_action("kim_convert.py", "jpg", hdr)
        entry = conversion_test_plan(hdr, 'jpg')
        self.assertEqual(entry["status"], "skip", entry)
        self.assertIn('tone mapping', entry.get("skip_reason", ""))
        self.assertEqual(self.workspace.observe(hdr), before)
        self.assertFalse(hdr.with_suffix(".jpg").exists())
        self.assertFalse(any(is_image_producer(call) for call in result.calls))
        self.assertNotEqual(result.returncode, 0)
        self.assert_clean()

    def test_format_capability_probe_fails_closed_for_unavailable_jxl_encoder(self):
        from unittest.mock import patch
        from kim_image_encoding import reference_jxl_available

        before = self.workspace.observe(self.source)
        real_which = shutil.which

        for missing in ("cjxl", "djxl", "jxlinfo"):
            with self.subTest(missing=missing):
                def available(name, *args, **kwargs):
                    if name == missing:
                        return None
                    return real_which(name, *args, **kwargs)

                with patch(
                    "shutil.which",
                    side_effect=available,
                ):
                    self.assertFalse(
                        reference_jxl_available()
                    )

                    entry = conversion_test_plan(
                        self.source, "jxl"
                    )

                    self.assertEqual(
                        entry["status"], "error", entry
                    )

                    self.assertRegex(
                        entry.get("error", ""),
                        r"(?i)(JPEG XL|JXL)",
                    )

                self.assertFalse(
                    self.source.with_suffix(".jxl").exists()
                )

                self.assertEqual(
                    self.workspace.observe(self.source),
                    before,
                )

        self.assert_clean()

    def test_multiframe_conversion_to_still_format_is_rejected_before_producer(self):
        first = self.workspace.ppm("input/first.ppm")
        second = self.workspace.ppm("input/second.ppm")
        source = self.workspace.path("input/animated.gif")
        subprocess.run([shutil.which("magick"), "-delay", "10", str(first),
                        "-delay", "20", str(second), str(source)], check=True,
                       capture_output=True, timeout=15)
        before = self.workspace.observe(source)
        result = self.workspace.python_action("kim_convert.py", "jpg", source)
        self.assertFalse(source.with_suffix(".jpg").exists())
        self.assertFalse(any(is_image_producer(call) for call in result.calls))
        self.assertEqual(self.workspace.observe(source), before)
        entry = conversion_test_plan(source, 'jpg')
        self.assertEqual(entry["status"], "skip", entry)
        self.assertIn('multi-frame', entry.get("skip_reason", ""))
        self.assertNotEqual(result.returncode, 0)
        self.assert_clean()

    def test_animated_gif_refuses_multiframe_tiff_without_timing_contract(self):
        first = self.workspace.ppm("input/animated-one.ppm")
        second = self.workspace.ppm("input/animated-two.ppm")
        source = self.workspace.path("input/animated-document.gif")
        subprocess.run([shutil.which("magick"), "-delay", "10", str(first),
                        "-delay", "40", str(second), "-loop", "0", str(source)],
                       check=True, capture_output=True, timeout=15)
        before = self.workspace.observe(source)
        result = self.workspace.python_action("kim_convert.py", "tiff", source)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(source.with_suffix(".tiff").exists())
        self.assertFalse(any(is_image_producer(call) for call in result.calls))
        entry = conversion_test_plan(source, 'tiff')
        self.assertEqual(entry["status"], "skip", entry)
        self.assertIn('Animated GIF playback is not verified', entry.get("skip_reason", ""))
        self.assertEqual(self.workspace.observe(source), before)
        self.assert_clean()

    def test_jp2_lossless_uses_the_jpeg2000_rate_option_after_runtime_capability_check(self):
        self.workspace.inject_conversion_encoder(
            self.source,
            output_base64=base64.b64encode(
                self.source.read_bytes()
            ).decode(),
        )
        result = self.workspace.python_action("kim_convert.py", "--format", "jp2", "--jp2-mode", "lossless",
                                         "--", self.source)
        producer = next(call["argv"] for call in result.calls
                        if is_image_producer(call))
        self.assertIn("jp2:rate=1", producer)
        self.assertTrue(any(value.startswith("JP2:") for value in producer))
        self.assertFalse(self.source.with_suffix(".jp2").exists(),
                         "fake PPM bytes must fail JP2 validation")
        self.assertEqual(
            len(self.workspace.conversion_encoder_faults()), 1
        )

        self.assertNotEqual(result.returncode, 0)
        self.assert_clean()

    def test_jp2_lossy_uses_image_magick_quality_not_jpeg_options(self):
        self.workspace.inject_conversion_encoder(
            self.source,
            output_base64=base64.b64encode(
                self.source.read_bytes()
            ).decode(),
        )
        result = self.workspace.python_action("kim_convert.py", "--format", "jp2", "--jp2-mode", "lossy",
                                         "--jp2-quality", "62", "--", self.source)
        producer = next(call["argv"] for call in result.calls
                        if is_image_producer(call))
        self.assertEqual(producer[producer.index("-quality") + 1], "62")
        self.assertFalse(any("jp2:rate=1" in value for value in producer))
        self.assertFalse(self.source.with_suffix(".jp2").exists())
        self.assertEqual(
            len(self.workspace.conversion_encoder_faults()), 1
        )

        self.assertNotEqual(result.returncode, 0)
        self.assert_clean()

    def test_real_jpeg2000_lossless_mode_is_pixel_exact_when_encoder_exists(self):
        self.workspace.use_real_conversion()
        magick = shutil.which("magick")
        listing = subprocess.run([magick, "-list", "format"], check=True,
                                 capture_output=True, text=True).stdout
        import re
        if not any(re.search(r"^\s*JP2\*?\s", line) and len(line.split()) > 2
                   and "w" in line.split()[2] for line in listing.splitlines()):
            self.skipTest("ImageMagick JPEG 2000 encoder is unavailable")
        original = subprocess.run([magick, str(self.source), "-depth", "8", "-format",
                                   "%[pixel:p{0,0}]", "info:"], capture_output=True)
        self.assertEqual(original.returncode, 0, original.stderr)
        result = self.workspace.python_action("kim_convert.py", "--format", "jp2", "--jp2-mode", "lossless",
                                         "--", self.source)
        self.assertEqual(result.returncode, 0, (result.stderr, result.events))
        output = self.source.with_suffix(".jp2")
        self.assertEqual(self.workspace.image_info(output)[0], "JP2")
        decoded = subprocess.run([magick, str(output), "-depth", "8", "-format",
                                 "%[pixel:p{0,0}]", "info:"], capture_output=True)
        self.assertEqual(decoded.returncode, 0, decoded.stderr)
        self.assertEqual(decoded.stdout, original.stdout)
        self.assert_clean()

    def test_real_jpeg2000_lossy_and_16_bit_profiled_lossless_when_encoder_exists(self):
        magick = shutil.which("magick")
        if not magick:
            self.skipTest("ImageMagick is unavailable")
        listing = subprocess.run([magick, "-list", "format"], check=True,
                                 capture_output=True, text=True).stdout
        import re
        writable = any(re.search(r"^\s*JP2\*?\s", line) and len(line.split()) > 2
                       and "w" in line.split()[2] for line in listing.splitlines())
        if not writable:
            self.skipTest("ImageMagick JPEG 2000 encoder is unavailable")

        self.workspace.use_real_conversion()
        lossy = self.workspace.python_action("kim_convert.py", "--format", "jp2", "--jp2-mode", "lossy",
                                        "--jp2-quality", "65", "--", self.source)
        self.assertEqual(lossy.returncode, 0, (lossy.stderr, lossy.events))
        self.assertEqual(self.workspace.image_info(self.source.with_suffix(".jp2"))[0], "JP2")

        import struct
        sixteen = self.workspace.path("input/16-bit.ppm")
        sixteen.write_bytes(b"P6\n2 1\n65535\n" + struct.pack(">6H", 1000, 7000, 16000, 30000, 40000, 60000))
        adobe = Path("/usr/share/color/icc/colord/AdobeRGB1998.icc")
        if not adobe.is_file():
            self.skipTest("Adobe RGB ICC profile is unavailable")
        profiled = self.workspace.path("input/16-bit-profiled.tif")
        subprocess.run([magick, str(sixteen), "-profile", str(adobe), str(profiled)],
                       check=True, capture_output=True, timeout=15)
        result = self.workspace.python_action("kim_convert.py", "--format", "jp2", "--jp2-mode", "lossless",
                                         "--", profiled)
        self.assertEqual(result.returncode, 0, (result.stderr, result.events))
        output = profiled.with_suffix(".jp2")
        self.assertEqual(self.workspace.image_info(output)[:3], ("JP2", 2, 1))
        profile = subprocess.run([shutil.which("exiftool"), "-b", "-ICC_Profile", str(output)],
                                 check=True, capture_output=True, timeout=15).stdout
        self.assertTrue(profile, "lossless JPEG 2000 should retain embedded ICC when supported")
        difference = subprocess.run([magick, "compare", "-metric", "AE", str(profiled), str(output), "null:"],
                                    capture_output=True, text=True, timeout=15)
        self.assertEqual(difference.returncode, 0, difference.stderr + difference.stdout)

    def test_producer_time_destination_creation_is_preserved(self):
        payload = self.workspace.png(".control/reference.png").read_bytes()
        self.workspace.inject_conversion_encoder(
            self.source,
            output_base64=base64.b64encode(payload).decode(),
            writes={"input/photo 雪.png": "concurrent owner"},
        )
        result = self.workspace.python_action("kim_convert.py", "png", self.source)
        self.assertEqual(self.source.with_suffix(".png").read_bytes(), b"concurrent owner")
        self.assertEqual(
            len(self.workspace.conversion_encoder_faults()), 1
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Failed: 1", result.stderr)
        self.assert_clean()

    def test_cross_device_publication_fails_without_copy(self):
        import errno
        from unittest.mock import patch
        from kim_destination import publish_reviewed_derivative

        before = self.workspace.observe(self.source)

        entry = conversion_test_plan(self.source, "png")

        self.assertEqual(entry["status"], "change", entry)

        stage_directory = self.source.parent / ".kimng-stage.exdev"
        stage_directory.mkdir(mode=0o700)

        try:
            stage = self.workspace.png(
                "input/.kimng-stage.exdev/output.png"
            )

            with patch(
                "kim_process.os.link",
                side_effect=OSError(
                    errno.EXDEV, "Injected cross-device failure"
                ),
            ) as link:
                with self.assertRaisesRegex(
                    (OSError, ValueError, RuntimeError),
                    "atomic no-replace hard-link publication unavailable",
                ):
                    publish_reviewed_derivative(entry, stage)

                link.assert_called_once()

            self.assertTrue(stage.is_file())
            self.assertFalse(
                self.source.with_suffix(".png").exists()
            )

        finally:
            shutil.rmtree(stage_directory)

        self.assertEqual(
            self.workspace.observe(self.source), before
        )

        self.assert_clean()

    def test_failed_item_does_not_stop_batch(self):
        second = self.workspace.ppm("input/second 雪.ppm")
        payload = self.workspace.png(".control/reference.png").read_bytes()
        self.workspace.inject_conversion_encoder(
            self.source,
            status=23,
            stderr="Injected encoder failure",
        )

        self.workspace.inject_conversion_encoder(
            second,
            output_base64=base64.b64encode(payload).decode(),
        )
        result = self.workspace.python_action("kim_convert.py", "png", self.source, second)
        self.assertFalse(self.source.with_suffix(".png").exists())
        self.assert_real_image(second.with_suffix(".png"), "PNG")
        faults = self.workspace.conversion_encoder_faults()

        self.assertEqual(len(faults), 2)

        self.assertEqual(
            {
                Path(fault["source"]): fault["status"]
                for fault in faults
            },
            {
                self.source: 23,
                second: 0,
            },
        )

        self.assertIn("Failed: 1", result.stderr)
        self.assertIn("Succeeded: 1", result.stderr)
        self.assert_clean()


    def test_cancellation_before_publication_preserves_occupied_destination(self):
        from unittest.mock import patch

        import kim_process
        from kim_destination import publish_reviewed_derivative

        occupied = self.workspace.png(
            "input/photo 雪.png"
        )

        before = {
            path: self.workspace.observe(path)
            for path in (self.source, occupied)
        }

        entry = conversion_test_plan(
            self.source, "png"
        )

        self.assertEqual(entry["status"], "change", entry)

        target = Path(entry["target"])

        self.assertNotEqual(target, occupied)
        self.assertFalse(target.exists())

        with kim_process.private_stage_workspace(
            target.parent
        ) as directory:
            stage = directory / "output.png"

            reference = self.workspace.png(
                ".control/cancellation-reference.png"
            )

            shutil.copyfile(reference, stage)

            with kim_process.inspection_context(
                cancelled=lambda: True
            ):
                with patch(
                    "kim_process.os.link",
                    wraps=os.link,
                ) as link:
                    with self.assertRaises(
                        kim_process.ProcessCancelled
                    ):
                        publish_reviewed_derivative(
                            entry, stage
                        )

                    link.assert_not_called()

            self.assertFalse(target.exists())

        for path, state in before.items():
            self.assertEqual(
                self.workspace.observe(path),
                state,
            )

        self.assert_clean()

    def test_leading_and_trailing_stem_spaces_are_preserved(self):
        source = self.workspace.ppm("input/ space 雪 .ppm")
        self.workspace.use_real_conversion()
        result = self.workspace.python_action("kim_convert.py", "png", source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_real_image(source.with_suffix(".png"), "PNG")
        self.assert_clean()

    def test_newline_mapping_is_rejected_before_processing(self):
        source = self.workspace.ppm("input/ambiguous\nname.ppm")
        before = self.workspace.observe(source)
        self.workspace.approve_overwrite()
        result = self.workspace.python_action("kim_convert.py", "png", source)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(c["tool"] == "magick" for c in result.calls))
        self.assertEqual(self.workspace.observe(source), before)
        self.assert_clean()


def failure_case(mode, failure):
    def test(self):
        w = self.workspace
        w.set_policy_for_test(mode)
        target = self.source.with_suffix(".png")
        retained = w.png("retained.png")
        if mode == "overwrite":
            w.png("input/photo 雪.png")
        if failure in ("symlink", "dangling"):
            if target.exists():
                target.unlink()
            target.symlink_to("../retained.png" if failure == "symlink" else "../missing.png")
        before = {p: w.observe(p) for p in (self.source, target, retained)}
        # Production staging and publication are Python
        # operations, not external mktemp, ln or mv commands.
        if failure in ("publication", "staging"):
            import errno
            from unittest.mock import patch

            import kim_process
            from kim_destination import publish_reviewed_derivative

            entry = conversion_test_plan(
                self.source, "png"
            )

            self.assertEqual(
                entry["status"], "change", entry
            )

            derivative = Path(entry["target"])

            self.assertFalse(derivative.exists())

            if failure == "staging":
                with patch(
                    "tempfile.mkdtemp",
                    side_effect=OSError(
                        errno.ENOSPC,
                        "Injected staging failure",
                    ),
                ) as create_stage:
                    with self.assertRaisesRegex(
                        OSError,
                        "Injected staging failure",
                    ):
                        with kim_process.private_stage_workspace(
                            derivative.parent
                        ):
                            self.fail(
                                "Failed staging must not yield a workspace"
                            )

                    create_stage.assert_called_once()

            else:
                with kim_process.private_stage_workspace(
                    derivative.parent
                ) as directory:
                    stage = directory / "output.png"

                    reference = w.png(
                        ".control/reference.png"
                    )

                    shutil.copyfile(reference, stage)

                    with patch(
                        "kim_process.os.link",
                        side_effect=OSError(
                            errno.EPERM,
                            "Injected publication failure",
                        ),
                    ) as link:
                        with self.assertRaisesRegex(
                            (OSError, ValueError, RuntimeError),
                            "atomic no-replace hard-link publication unavailable",
                        ):
                            publish_reviewed_derivative(
                                entry, stage
                            )

                        link.assert_called_once()

                    self.assertTrue(stage.is_file())

            self.assertFalse(derivative.exists())

            for path, state in before.items():
                self.assertEqual(
                    w.observe(path),
                    state,
                )

            self.assert_clean()
            return

        payload = w.png(".control/reference.png").read_bytes()
        response = {"output_base64": base64.b64encode(payload).decode()}
        if failure == "before":
            response = {"status": 23}
        elif failure == "partial":
            response = {"status": 23, "output_base64": base64.b64encode(b"partial").decode()}
        elif failure in ("empty", "corrupt", "truncated", "wrong_format"):
            data = {"empty": b"", "corrupt": b"garbage", "truncated": payload[:45],
                    "wrong_format": self.source.read_bytes()}[failure]
            response = {"output_base64": base64.b64encode(data).decode()}
        elif failure == "metadata":
            w.respond("chmod", status=73)
        elif failure == "encoder":
            response = {"status": 1, "stderr": "no encode delegate\n"}
        elif failure == "decoder":
            w.respond("identify", status=1, stderr="no decode delegate\n")
        encoder_failures = {
            "before", "partial", "empty",
            "corrupt", "truncated", "wrong_format",
            "encoder",
        }

        if failure in encoder_failures:
            w.inject_conversion_encoder(
                self.source,
                **response,
            )
        else:
            w.respond("magick", **response)

        result = w.python_action(
            "kim_convert.py", "png", self.source
        )

        if failure in encoder_failures:
            faults = w.conversion_encoder_faults()

            self.assertEqual(
                len(faults), 1,
                (failure, result.stderr, result.events),
            )

            self.assertEqual(
                Path(faults[0]["source"]),
                self.source,
            )

            self.assertEqual(
                faults[0]["status"],
                response.get("status", 0),
            )

            self.assertIn("Failed: 1", result.stderr)
            self.assertEqual(result.outputs, {})
        for p, state in before.items():
            self.assertEqual(w.observe(p), state)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(c["tool"] == "cp" for c in result.calls))
        self.assert_clean()
    return test


for _mode in ("create", "overwrite"):
    for _failure in ("before", "partial", "empty", "corrupt", "truncated", "wrong_format",
                     "publication", "encoder", "decoder", "staging"):
        setattr(ConversionTests, "test_" + _mode + "_preserves_on_" + _failure,
                failure_case(_mode, _failure))
for _failure in ("symlink", "dangling", "metadata"):
    setattr(ConversionTests, "test_overwrite_preserves_on_" + _failure, failure_case("overwrite", _failure))


def real_format_case(extension, magic):
    def test(self):
        if extension == "jxl":
            from kim_image_encoding import (
                reference_jxl_available,
                classify_conversion_entry,
                encode_reviewed_conversion_entry,
                inspect_protected_image,
            )
            from kim_preview import build_plan
            from kim_process import source_token

            if not reference_jxl_available():
                self.skipTest(
                    "Reference JPEG XL utilities unavailable"
                )

            before = self.workspace.observe(self.source)

            target = self.source.with_suffix(".jxl")

            config = {
                "format": "jxl",
                "jpeg_scan": "",
                "jpeg_optimize": "false",
                "bmp5": "false",
                "strip_metadata": "false",
                "background": "#FFFFFF",
                "directory": str(target.parent),
            }

            plan = build_plan(
                "convert",
                "create",
                [str(self.source)],
                config=config,
                seeds=[str(target)],
            )

            entry = plan["entries"][0]

            self.assertEqual(
                entry["status"], "change", entry
            )

            category = classify_conversion_entry(
                entry, plan["config"]
            )

            encode_reviewed_conversion_entry(
                entry,
                target,
                plan["config"],
                category=category,
            )

            self.assertEqual(
                inspect_protected_image(
                    target,
                    source_token(target.lstat()),
                    full_decode=True,
                ),
                (("JXL", 3, 2),),
            )

            self.assertEqual(
                self.workspace.observe(self.source),
                before,
            )

            self.assert_clean()
            return

        executable = shutil.which("magick")
        if not executable:
            self.skipTest("ImageMagick is unavailable")
        coder = {"avif": "AVIF", "heic": "HEIC", "heif": "HEIC", "webp": "WEBP",
                 "jxl": "JXL", "jp2": "JP2", "j2k": "JP2", "jpc": "JP2"}.get(extension)
        if coder:
            import re
            formats = subprocess.run([executable, "-list", "format"], capture_output=True,
                                     text=True, check=True).stdout
            writable = any(re.search(r"^\s*" + coder + r"\*?\s", line)
                           and len(line.split()) > 2 and "w" in line.split()[2]
                           for line in formats.splitlines())
            if not writable:
                self.skipTest("ImageMagick " + coder + " encoder is unavailable")
        self.workspace.use_real_conversion()
        before = self.workspace.observe(self.source)
        result = self.workspace.python_action("kim_convert.py", extension, self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_real_image(self.source.with_suffix("." + extension), magic)
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assert_clean()
    return test


for _extension, _magic in (("jpg", "JPEG"), ("jpeg", "JPEG"), ("jpe", "JPEG"), ("jfif", "JPEG"),
        ("png8", "PNG"), ("gif", "GIF"), ("gif87", "GIF"), ("bmp", "BMP"),
        ("dib", "BMP"), ("bmp2", "BMP2"), ("bmp3", "BMP3"), ("tif", "TIFF"), ("tiff", "TIFF"),
        ("tiff64", "TIFF64"), ("webp", "WEBP"), ("avif", "AVIF"), ("heic", "HEIC"),
        ("heif", "HEIC"), ("jxl", "JXL"), ("jp2", "JP2"), ("j2k", "J2K"), ("jpc", "JP2"),
        ("pdf", "PDF"), ("pnm", "PPM"), ("pgm", "PGM"), ("pbm", "PBM"), ("pam", "PAM")):
    setattr(ConversionTests, "test_real_format_" + _extension, real_format_case(_extension, _magic))


if __name__ == "__main__":
    unittest.main()
