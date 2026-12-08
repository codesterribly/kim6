"""Action-level coverage for safe HTML galleries and photo collages."""
import shutil
import base64
import unittest
from pathlib import Path

from support import Workspace


class GalleryCollageTests(unittest.TestCase):
    def setUp(self):
        self.w = Workspace()
        self.addCleanup(self.w.close)
        self.source = self.w.ppm('source/photo.ppm')
        self.w.path('out').mkdir()
        shutil.copytree(Path(__file__).resolve().parents[1] / 'src/gallery', self.w.path('gallery'))

    def test_gallery_never_reuses_or_overwrites_an_occupied_output_directory(self):
        occupied = self.w.path("out/gallery")
        occupied.mkdir()
        sentinel = occupied / "index.html"
        sentinel.write_text("user-owned gallery index")
        before = self.w.observe(sentinel)

        target = self._gallery_target("gallery")

        self.assertNotEqual(target, occupied)
        self.assertEqual(target.name, "gallery_1")

        plan = self._gallery_plan(target)

        self._execute_gallery(plan)

        self.assertEqual(self.w.observe(sentinel), before)
        self.assertTrue((target / "index.html").is_file())
        self._assert_no_stages()

    def test_modern_grid_layout_retains_sources_and_exact_canvas(self):
        self.w.use_real_gallery_collage()
        other = self.w.ppm('source/second.ppm')
        output = self.w.path('out/grid.png')
        before = (self.w.observe(self.source), self.w.observe(other))
        result = self.w.dispatch(
            'collage', '--layout', 'grid', '--canvas', '400x300',
            '--fit', 'fit', '--gap', '12', '--frame', 'none',
            '--no-shadow', '--output', output, '--', self.source, other,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.w.observe(self.source), self.w.observe(other)), before)
        self.assertTrue(output.is_file())
        dims = self.w.command('identify', '-regard-warnings', '-format',
                              '%m|%w|%h|%T|%n|%#\\n', '--', output)
        self.assertTrue(dims.stdout.startswith('PNG|400|300|'), dims.stdout)

    def _assert_modern_layout(self, layout):
        self.w.use_real_gallery_collage()
        second = self.w.ppm('source/second.ppm')
        inputs = (self.source, second)
        before = tuple(self.w.observe(source) for source in inputs)
        output = self.w.path(f'out/{layout}.png')
        result = self.w.dispatch(
            'collage', '--layout', layout, '--canvas', '400x300',
            '--gap', '12', '--fit', 'fill', '--frame', 'thin',
            '--no-shadow', '--output', output, '--', *inputs,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        dimensions = self.w.command('identify', '-regard-warnings', '-format',
                                    '%m|%w|%h|%T|%n|%#\\n', '--', output)
        self.assertTrue(dimensions.stdout.startswith('PNG|400|300|'), dimensions.stdout)
        self.assertEqual(tuple(self.w.observe(source) for source in inputs), before)
        self.assertFalse(any(path.name == 'collage-tiles' for path in
                             self.w.path('out').rglob('*')))
        self.assertFalse(any(path.name.startswith('.kimng-stage.') for path in
                             self.w.path('out').iterdir()))

    def test_mosaic_layout_keeps_sources_and_cleans_tiles(self):
        self._assert_modern_layout('mosaic')

    def test_hero_layout_keeps_sources_and_cleans_tiles(self):
        self._assert_modern_layout('hero')

    def test_filmstrip_layout_keeps_sources_and_cleans_tiles(self):
        self._assert_modern_layout('filmstrip')

    def test_grid_failure_does_not_replace_existing_output_or_leave_staging(self):
        from unittest.mock import patch
        import kim_composition as composition

        occupied = self.w.path("out/previous.png")
        occupied.write_bytes(b"previous content")

        before = self.w.observe(occupied)
        original = self.w.observe(self.source)

        target = self.w.path("out/new-grid.png")

        plan = composition.freeze_composition(
            [str(self.source)],
            str(target),
        )

        plan["settings"] = composition.freeze_collage_settings(
            {
                "layout": "grid",
                "canvas": "400x300",
                "fit": "fit",
                "gap": 12,
                "frame": "none",
                "background": "white",
                "shadow": False,
            },
            1,
        )

        reached = []

        def fail(arguments, *args, **kwargs):
            # The first actual grid canvas-rendering command.
            self.assertIn("-size", arguments)
            self.assertIn("400x300", arguments)
            reached.append(True)
            raise RuntimeError("Injected grid renderer failure")

        with patch.object(
            composition, "checked_tool", side_effect=fail
        ) as renderer:
            with self.assertRaisesRegex(
                RuntimeError, "Injected grid renderer failure"
            ):
                composition.execute_composition(
                    plan,
                    lambda inputs, output:
                        composition.render_collage(inputs, output, plan),
                )

            renderer.assert_called_once()

        self.assertEqual(reached, [True])
        self.assertEqual(self.w.observe(occupied), before)
        self.assertEqual(self.w.observe(self.source), original)
        self.assertFalse(target.exists())
        self._assert_no_stages()

    def test_collage_interactive_options_are_exposed(self):
        from unittest.mock import patch

        from PySide6.QtWidgets import (
            QApplication,
            QCheckBox,
            QComboBox,
            QDialog,
            QLabel,
        )

        from kim_create_dialog import OrderedImageDialog
        from kim_collage_dialog import collect_collage_plan

        app = QApplication.instance() or QApplication([])
        self._qt_application = app

        inspected = []

        def inspect(dialog):
            try:
                combos = dialog.findChildren(QComboBox)

                self.assertTrue(
                    any(
                        widget.findData("grid") >= 0
                        and widget.findData("mosaic") >= 0
                        for widget in combos
                    )
                )

                labels = [
                    widget.text().lower()
                    for widget in dialog.findChildren(QLabel)
                ]

                controls = [
                    widget.text().lower()
                    for widget in dialog.findChildren(QCheckBox)
                ]

                options = [
                    widget.itemText(index).lower()
                    for widget in combos
                    for index in range(widget.count())
                ]

                self.assertTrue(
                    any("background" in text for text in labels),
                    labels,
                )

                self.assertTrue(
                    any("shadow" in text for text in controls),
                    controls,
                )

                self.assertTrue(
                    any("shuffle" in text for text in controls),
                    controls,
                )

                self.assertTrue(
                    any("custom color" in text for text in options),
                    options,
                )

                inspected.append(True)

                return QDialog.Rejected

            finally:
                self._close_dialog(dialog)

        with patch.object(
            OrderedImageDialog,
            "exec",
            inspect,
        ):
            result = collect_collage_plan(
                [str(self.source)]
            )

        self.assertIsNone(result)
        self.assertEqual(inspected, [True])

    def test_gallery_installed_templates_have_offline_lightbox_and_missing_templates_fail_closed(self):
        target = self.w.path("out/gallery")
        plan = self._gallery_plan(target)

        self._execute_gallery(plan)

        html = (target / "index.html").read_text()

        self.assertIn('class="lightbox"', html)
        self.assertIn("ArrowLeft", html)
        self.assertIn("ArrowRight", html)
        self.assertNotIn("https://cdn.", html)

        # Simulate an incomplete installation without touching
        # the actual repository or installed templates.
        missing = self.w.path("out/missing-templates")
        plan = self._gallery_plan(missing)

        import kim_composition as composition
        from unittest.mock import patch

        original_read = Path.read_text

        def missing_template(resource, *args, **kwargs):
            if resource.name in ("index.part1", "index.part2"):
                raise FileNotFoundError("Injected missing gallery template")
            return original_read(resource, *args, **kwargs)

        with patch.object(Path, "read_text", missing_template):
            with self.assertRaises(FileNotFoundError):
                self._execute_gallery(plan)

        self.assertFalse(missing.exists())
        self._assert_no_stages()

    def test_gallery_resolution_selector_supports_high_resolution(self):
            from kim_create_dialog import GalleryDialog

            self._application()

            dialog = GalleryDialog(
                str(self.w.path("out")), []
            )

            try:
                index = dialog.resolution.findData("3840")
                self.assertGreaterEqual(index, 0)

                dialog.resolution.setCurrentIndex(index)

                self.assertEqual(
                    dialog.resolution.currentData(), "3840"
                )
            finally:
                self._close_dialog(dialog)

            import kim_composition as composition
            from unittest.mock import patch

            plan = self._gallery_plan(
                self.w.path("out/high-resolution"),
                resolution=3840,
            )

            commands = []
            original = composition.run_process

            def record(arguments, *args, **kwargs):
                commands.append(tuple(map(str, arguments)))
                return original(arguments, *args, **kwargs)

            with patch.object(
                composition, "run_process", record
            ):
                self._execute_gallery(plan)

            self.assertTrue(
                any("3840x3840>" in command for command in commands),
                commands,
            )

            self.assertTrue(
                (Path(plan["target"]) / "index.html").is_file()
            )
            self._assert_no_stages()

    def test_modern_collage_rejects_invalid_canvas_before_publication(self):
        self.w.use_real_gallery_collage()
        output = self.w.path('out/invalid.png')
        result = self.w.dispatch(
            'collage', '--layout', 'mosaic', '--canvas', '400x0',
            '--no-shadow', '--output', output, '--', self.source,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())

    def test_collage_dispatcher_creates_a_collage_artifact(self):
        self.w.use_real_gallery_collage()
        output = self.w.path('out/collage.png')
        result = self.w.dispatch('collage', '--size', '40x40', '--tile', '1x1',
                                 '--rotation', '0', '--no-shadow', '--output', output,
                                 '--', self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(output.is_file())
        self.assertGreater(output.stat().st_size, 0)
        self.assertIn('PNG', self.w.command('identify', '-regard-warnings', '-format', '%m|%w|%h|%T|%n|%#\\n', '--', output).stdout)

    def test_gallery_builds_escaped_relative_assets_from_mixed_sources(self):
        import html as html_module
        import subprocess

        first = self.w.path('left/ <&"雪>.ppm')
        second = self.w.path('right/ <&"雪>.ppm')

        first.parent.mkdir()
        second.parent.mkdir()

        first.write_bytes(self.source.read_bytes())
        second.write_bytes(self.source.read_bytes())

        before = tuple(
            self.w.observe(path)
            for path in (first, second)
        )

        target = self.w.path("out/gallery")

        plan = self._gallery_plan(
            target,
            sources=[first, second],
            title='A <title> & "show"',
            author="O'Neil & Co",
            columns=1,
            captions=[first.name, second.name],
        )

        self._execute_gallery(plan)

        html = (target / "index.html").read_text()

        self.assertIn(
            'A &lt;title&gt; &amp; &quot;show&quot;',
            html,
        )

        self.assertIn(
            html_module.escape("O'Neil & Co"), html
        )

        self.assertIn(
            '&lt;&amp;&quot;雪&gt;.ppm',
            html,
        )

        self.assertIn('href="images/image_1.ppm"', html)
        self.assertIn('src="thumbs/image_2.png"', html)
        self.assertIn('<main class="gallery"', html)
        self.assertIn('class="lightbox"', html)

        self.assertEqual(
            sorted(p.name for p in (target / "images").iterdir()),
            ["image_1.ppm", "image_2.ppm"],
        )

        self.assertEqual(
            sorted(p.name for p in (target / "thumbs").iterdir()),
            ["image_1.png", "image_2.png"],
        )

        for relative, expected in (
            ("images/image_1.ppm", "PPM|3|2"),
            ("thumbs/image_1.png", "PNG|3|2"),
        ):
            result = subprocess.run(
                [
                    shutil.which("magick"), "identify",
                    "-regard-warnings", "+ping",
                    "-format", "%m|%w|%h",
                    str(target / relative),
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=20,
            )

            self.assertEqual(result.stdout, expected)

        self.assertEqual(
            tuple(self.w.observe(p) for p in (first, second)),
            before,
        )

        self._assert_no_stages()

    def test_gallery_suffix_collision_and_symlink_are_never_replaced(self):
        occupied = self.w.path("out/gallery")
        occupied.mkdir()
        (occupied / "sentinel").write_text("mine")

        linked = self.w.path("out/gallery_1")
        linked.symlink_to(
            occupied, target_is_directory=True
        )

        target = self._gallery_target("gallery")

        self.assertEqual(target.name, "gallery_2")

        self._execute_gallery(
            self._gallery_plan(target)
        )

        self.assertEqual(
            (occupied / "sentinel").read_text(),
            "mine",
        )
        self.assertTrue(linked.is_symlink())
        self.assertEqual(linked.resolve(), occupied)
        self.assertTrue((target / "index.html").is_file())

        self._assert_no_stages()

    def test_gallery_partial_producer_failure_publishes_nothing_and_cleans_stage(self):
        import kim_composition as composition
        from unittest.mock import patch

        target = self.w.path("out/gallery")
        plan = self._gallery_plan(target)

        original = composition.checked_tool
        failures = []

        def fail_after_asset(arguments, *args, **kwargs):
            result = original(arguments, *args, **kwargs)

            if any(
                "/images/image_" in str(arg)
                or "/thumbs/image_" in str(arg)
                for arg in arguments
            ):
                failures.append(True)
                raise RuntimeError(
                    "Injected failure after asset production"
                )

            return result

        with patch.object(
            composition, "checked_tool", fail_after_asset
        ):
            with self.assertRaisesRegex(
                RuntimeError, "Injected failure"
            ):
                self._execute_gallery(plan)

        self.assertEqual(len(failures), 1)
        self.assertFalse(target.exists())

        self._assert_no_stages()

    def test_gallery_directory_publication_failure_leaves_no_partial_public_tree(self):
        import kim_composition as composition
        from unittest.mock import patch

        target = self.w.path("out/gallery")
        plan = self._gallery_plan(target)

        def fail_publication(approved, stage):
            self.assertIs(approved, plan)
            self.assertTrue(
                (Path(stage) / "index.html").is_file()
            )
            self.assertTrue(
                (Path(stage) / "images").is_dir()
            )
            self.assertTrue(
                (Path(stage) / "thumbs").is_dir()
            )
            raise OSError("Injected directory publication failure")

        with patch.object(
            composition,
            "publish_composition_directory",
            side_effect=fail_publication,
        ) as publisher:
            with self.assertRaisesRegex(
                OSError, "Injected directory publication failure"
            ):
                self._execute_gallery(plan)

            publisher.assert_called_once()

        self.assertFalse(target.exists())
        self._assert_no_stages()

    def test_gallery_no_clobber_publication_preserves_directory_created_during_processing(self):
        import kim_composition as composition
        from unittest.mock import patch

        target = self.w.path("out/gallery")
        plan = self._gallery_plan(target)

        original = composition.render_gallery

        def competing_writer(inputs, output, approved):
            original(inputs, output, approved)

            target.mkdir()
            (target / "sentinel").write_text(
                "concurrent owner"
            )

        with patch.object(
            composition,
            "render_gallery",
            competing_writer,
        ):
            with self.assertRaises((ValueError, OSError)):
                self._execute_gallery(plan)

        self.assertEqual(
            (target / "sentinel").read_text(),
            "concurrent owner",
        )

        self.assertEqual(
            sorted(p.name for p in target.iterdir()),
            ["sentinel"],
        )

        self._assert_no_stages()

    def test_gallery_cancellation_after_asset_generation_prevents_directory_publication(self):
        import kim_composition as composition
        from kim_process import ProcessCancelled
        from unittest.mock import patch

        second = self.w.ppm("source/second.ppm")
        target = self.w.path("out/gallery")

        plan = self._gallery_plan(
            target, sources=[self.source, second]
        )

        cancelled = False
        generated = []

        original = composition.checked_tool

        def cancel_after_asset(arguments, *args, **kwargs):
            nonlocal cancelled

            result = original(arguments, *args, **kwargs)

            if any(
                "/images/image_" in str(arg)
                or "/thumbs/image_" in str(arg)
                for arg in arguments
            ):
                generated.append(True)
                cancelled = True

            return result

        with (
            patch.object(
                composition,
                "checked_tool",
                cancel_after_asset,
            ),
            patch.object(
                composition,
                "publish_composition_directory",
            ) as publisher,
        ):
            with self.assertRaises(ProcessCancelled):
                self._execute_gallery(
                    plan,
                    cancelled=lambda: cancelled,
                )

            publisher.assert_not_called()

        self.assertEqual(len(generated), 1)
        self.assertFalse(target.exists())
        self._assert_no_stages()

    def test_collage_invalid_producer_output_and_service_loss_are_never_published(self):
        self.w.use_real_gallery_collage()
        target = self.w.path('out/collage.png')
        target.write_bytes(b'owned destination')
        original = self.w.observe(target)
        self.w.approve_overwrite()
        self.w.respond('magick', status=0, output_base64=base64.b64encode(b'invalid').decode())
        result = self.w.dispatch('collage', '--size', '40x40', '--tile', '1x1',
                                 '--rotation', '0', '--no-shadow', '--output', target, '--', self.source)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.w.observe(target), original)
        self.assertFalse(any(call['tool'] == 'mv' for call in result.calls))

    def test_collage_cancellation_after_production_prevents_publication(self):
        import kim_composition as composition
        from kim_process import ProcessCancelled
        from unittest.mock import patch

        occupied = self.w.path("out/collage.png")
        occupied.write_bytes(b"authorized existing output")

        before = self.w.observe(occupied)
        target = self.w.path("out/collage_1.png")
        plan = self._collage_plan(target)

        cancelled = False
        rendered = []

        def render(inputs, output):
            nonlocal cancelled

            composition.render_legacy_collage(
                inputs, output, plan
            )

            self.assertTrue(Path(output).is_file())

            rendered.append(True)
            cancelled = True

        with patch.object(
            composition, "publish_reviewed_derivative"
        ) as publisher:
            with self.assertRaises(ProcessCancelled):
                composition.execute_composition(
                    plan,
                    render,
                    cancelled=lambda: cancelled,
                )

            publisher.assert_not_called()

        self.assertEqual(rendered, [True])
        self.assertEqual(self.w.observe(occupied), before)
        self.assertFalse(target.exists())

        self._assert_no_stages()

    def test_collage_publication_failure_preserves_authorized_destination(self):
        import kim_composition as composition
        from unittest.mock import patch

        occupied = self.w.path("out/collage.png")
        occupied.write_bytes(b"authorized prior collage")

        before = self.w.observe(occupied)
        target = self.w.path("out/collage_1.png")

        plan = self._collage_plan(target)

        def fail_publication(entry, stage, **kwargs):
            self.assertEqual(entry["target"], str(target))
            self.assertTrue(Path(stage).is_file())

            composition.verify_collage_png(stage)

            raise OSError("Injected file publication failure")

        with patch.object(
            composition,
            "publish_reviewed_derivative",
            side_effect=fail_publication,
        ) as publisher:
            with self.assertRaisesRegex(
                OSError, "Injected file publication failure"
            ):
                composition.execute_composition(
                    plan,
                    lambda inputs, output:
                        composition.render_legacy_collage(
                            inputs, output, plan
                        ),
                )

            publisher.assert_called_once()

        self.assertEqual(self.w.observe(occupied), before)
        self.assertFalse(target.exists())

        self._assert_no_stages()

    def test_collage_random_rotation_is_seeded_and_preserves_shadow_setting(self):
        self.w.use_real_gallery_collage()
        second = self.w.path('source/second.ppm')
        second.write_bytes(self.source.read_bytes())
        rotations = []
        signatures = []
        for name in ('random-one.png', 'random-two.png'):
            output = self.w.path('out/' + name)
            result = self.w.dispatch('collage', '--size', '40x40', '--tile', '2x1',
                                     '--overlap', '0', '--background', '#ffffff', '--border', '2',
                                     '--random-rotation', '15', '--seed', '1234', '--shadow',
                                     '--output', output, '--', self.source, second)
            self.assertEqual(result.returncode, 0, result.stderr)
            tile_calls = [call['argv'] for call in result.calls
                          if call['tool'] == 'magick' and call['argv'][:1] == ['--']]
            rotations.append([argv[argv.index('-rotate') + 1] for argv in tile_calls])
            self.assertTrue(all('-shadow' in argv for argv in tile_calls))
            signature = self.w.command('identify', '-regard-warnings', '-format', '%m|%w|%h|%T|%n|%#\\n', '--', output)
            signatures.append(signature.stdout)
        self.assertEqual(rotations[0], rotations[1])
        self.assertEqual(signatures[0], signatures[1])

    def test_collage_preserves_selected_tile_order_and_real_pixel_content(self):
        self.w.use_real_gallery_collage()
        red = self.w.path('left/red[0].ppm')
        green = self.w.path('right/green.ppm')
        red.parent.mkdir(); green.parent.mkdir()
        red.write_bytes(b'P6\n2 2\n255\n' + bytes([255, 0, 0] * 4))
        green.write_bytes(b'P6\n2 2\n255\n' + bytes([0, 255, 0] * 4))
        output = self.w.path('out/ordered.png')
        result = self.w.dispatch('collage', '--size', '10x10', '--tile', '2x1',
                                 '--overlap', '0', '--background', 'white', '--border', '0',
                                 '--rotation', '0', '--no-shadow', '--output', output, '--', red, green)
        self.assertEqual(result.returncode, 0, result.stderr)
        dimensions = self.w.command('identify', '-regard-warnings', '-format', '%m|%w|%h|%T|%n|%#\\n', '--', output)
        self.assertIn('PNG|24|12|', dimensions.stdout)
        pixels = self.w.command('identify', '-regard-warnings', '-format',
                                '%[pixel:p{5,5}]|%[pixel:p{17,5}]', '--', output)
        self.assertEqual(pixels.stdout, 'srgb(255,0,0)|srgb(0,255,0)')

    def test_collage_accepts_spaced_safe_background_colors(self):
        self.w.use_real_gallery_collage()
        output = self.w.path('out/spaced-color.png')
        result = self.w.dispatch('collage', '--size', '20x20', '--tile', '1x1',
                                 '--overlap', '0', '--background', 'light goldenrod',
                                 '--rotation', '0', '--no-shadow', '--output', output, '--', self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(output.is_file())

    def test_collage_uses_options_and_never_changes_source_or_occupied_target(self):
        self.w.use_real_gallery_collage()
        before = self.w.observe(self.source)
        second = self.w.path('source/second.ppm')
        second.write_bytes(self.source.read_bytes())
        output = self.w.path('out/collage.png')
        output.write_bytes(b'user destination')
        prior = self.w.observe(output)
        result = self.w.dispatch('collage', '--size', '40x40', '--tile', '2x1',
                                 '--overlap', '0', '--background', 'white', '--border', '0',
                                 '--rotation', '0', '--no-shadow', '--output', output, '--',
                                 self.source, second)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.w.observe(self.source), before)
        self.assertEqual(self.w.observe(output), prior)
        numbered = self.w.path('out/collage_1.png')
        self.assertTrue(numbered.is_file())
        dims = self.w.command('identify', '-regard-warnings', '-format', '%m|%w|%h|%T|%n|%#\\n', '--', numbered)
        _, width, height, *_ = dims.stdout.strip().split('|')
        width, height = int(width), int(height)
        self.assertGreater(width, 40)
        self.assertGreater(height, 0)

    def test_collage_never_follows_output_symlink_or_aliases_a_selected_source(self):
        self.w.use_real_gallery_collage()
        sentinel = self.w.path('out/sentinel.png')
        sentinel.write_bytes(b'user-owned target')
        link = self.w.path('out/link.png')
        link.symlink_to(sentinel)
        result = self.w.dispatch('collage', '--size', '20x20', '--tile', '1x1',
                                 '--rotation', '0', '--no-shadow', '--output', link, '--', self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(link.is_symlink())
        self.assertEqual(sentinel.read_bytes(), b'user-owned target')
        self.assertTrue(self.w.path('out/link_1.png').is_file())

        selected_png = self.w.path('source/selected.png')
        selected_png.write_bytes(self.source.read_bytes())
        before = self.w.observe(selected_png)
        self.w.approve_overwrite()
        alias = self.w.dispatch('collage', '--size', '20x20', '--tile', '1x1',
                                '--rotation', '0', '--no-shadow', '--output', selected_png,
                                '--', selected_png)
        self.assertNotEqual(alias.returncode, 0)
        self.assertEqual(self.w.observe(selected_png), before)

    def _application(self):
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()

        if app is None:
            app = QApplication([])

        self._qt_application = app
        return app


    def _close_dialog(self, dialog):
        import time

        app = self._application()

        dialog.ordered.stop()

        deadline = time.monotonic() + 15

        while (
            dialog.ordered._initial_admission
            or dialog.ordered.admission_worker is not None
            or dialog.ordered.worker is not None
            or dialog.ordered.thumbnail_worker is not None
        ):
            app.processEvents()

            if time.monotonic() >= deadline:
                raise AssertionError(
                    "Owned dialog worker failed to stop"
                )

            time.sleep(0.005)

        dialog.deleteLater()
        app.processEvents()


    def _gallery_target(self, name):
        self._application()

        from kim_create_dialog import GalleryDialog

        dialog = GalleryDialog(
            str(self.w.path("out")), []
        )

        try:
            dialog.folder_name.setText(name)

            target, collision = dialog.gallery_target()

            return Path(target)

        finally:
            self._close_dialog(dialog)


    def _gallery_plan(self, target, sources=None, **changes):
        import kim_composition as composition

        paths = [
            str(path)
            for path in (
                [self.source] if sources is None else sources
            )
        ]

        plan = composition.freeze_composition(
            paths, str(target)
        )

        plan["output_kind"] = "directory"

        plan["settings"] = dict(
            title="Test Gallery",
            author="Test Author",
            columns=4,
            theme="dark",
            resolution=1920,
            captions=[Path(p).name for p in paths],
        )

        plan["settings"].update(changes)

        composition.validate_gallery_settings(
            plan["settings"], len(paths)
        )

        return plan


    def _execute_gallery(self, plan, **kwargs):
        import kim_composition as composition

        return composition.execute_composition(
            plan,
            lambda inputs, output:
                composition.render_gallery(
                    inputs, output, plan
                ),
            **kwargs,
        )


    def _collage_plan(self, target):
        import kim_composition as composition

        arguments = composition._parse_collage_arguments([
            "--size", "40x40",
            "--tile", "1x1",
            "--rotation", "0",
            "--no-shadow",
            "--output", str(target),
            "--", str(self.source),
        ])

        plan = composition.freeze_composition(
            [str(self.source)], str(target)
        )

        plan["settings"] = (
            composition._validate_legacy_collage_settings(
                arguments, 1
            )
        )

        return plan


    def _assert_no_stages(self):
        self.assertFalse(
            list(self.w.root.rglob(".kimng-stage.*"))
        )


if __name__ == '__main__':
    unittest.main()
