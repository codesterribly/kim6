"""K20 resizing at the isolated dispatcher boundary, with real geometry/codec tests."""
import ast
import textwrap
import base64
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import struct
import unittest
import zlib
from support import Workspace


def is_resize_producer(call):
    if call.get("tool") != "magick":
        return False

    args = call.get("argv", [])

    if not args or "-resize" not in args:
        return False

    if args[-5:-1] != [
        "-format",
        "%w %h" + chr(92) + "n",
        "-write",
        "info:",
    ]:
        return False

    return (
        args[0] in ("--", "-", "fd:0")
        or re.fullmatch(
            r"[A-Za-z0-9]+:(?:fd:0|-)",
            args[0],
        ) is not None
    )


def resize_producers(result):
    return [
        call for call in result.calls
        if is_resize_producer(call)
    ]



def assert_resize_report(test, result, **counts):
    reports = [result.stderr, result.stdout]

    reports.extend(
        " ".join(call.get("argv", []))
        for call in result.calls
        if call.get("tool") == "kdialog"
    )

    report_lines = {
        line.strip()
        for report in reports
        for line in report.splitlines()
    }

    for name, count in counts.items():
        expected = f"{name.capitalize()}: {count}"
        test.assertIn(
            expected,
            report_lines,
            result.stderr,
        )


def valid_resize_payload(workspace, source, geometry="2x2",
                         suffix=".png"):
    target = workspace.path(
        ".control/valid-resize-fixture" + suffix
    )

    subprocess.run(
        [
            shutil.which("magick"),
            str(source),
            "-resize", geometry,
            str(target),
        ],
        check=True,
        capture_output=True,
    )

    return base64.b64encode(
        target.read_bytes()
    ).decode()


class ResizeTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Workspace()
        self.addCleanup(self.workspace.close)

        helper = self.workspace.control / "kim_action_dialog.py"
        helper_source = helper.read_text(encoding="utf-8")

        # Drive the actual Resize review Apply button in the
        # isolated workspace. Do not manufacture approved plans,
        # bypass disabled controls, or modify production source.
        #
        # Locate the review event-loop statement structurally,
        # rather than matching its incidental formatting.

        tree = ast.parse(helper_source)

        reviews = [
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "resize_output_review"
        ]

        if len(reviews) != 1:
            raise RuntimeError("Resize review boundary changed")

        review = reviews[0]

        event_statements = []

        for statement in review.body:
            if isinstance(statement, ast.FunctionDef):
                continue

            calls = [
                node
                for node in ast.walk(statement)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "dialog"
                and node.func.attr == "exec"
            ]

            if calls:
                event_statements.append(statement)

        if len(event_statements) != 1:
            raise RuntimeError(
                "Resize review event-loop boundary changed"
            )

        statement = event_statements[0]
        lines = helper_source.splitlines(keepends=True)

        hook = textwrap.indent(
            textwrap.dedent("""
            _test_review_attempts = [0]

            def _test_approve_resize_review():
                _test_review_attempts[0] += 1

                if _test_review_attempts[0] > 160:
                    dialog.reject()
                    return

                if apply_button.isEnabled():
                    apply_button.click()
                else:
                    QTimer.singleShot(
                        25, _test_approve_resize_review
                    )

            QTimer.singleShot(0, _test_approve_resize_review)
            """).strip() + "\n",
            " " * statement.col_offset,
        )

        helper_source = (
            "".join(lines[:statement.lineno - 1])
            + hook
            + "".join(lines[statement.lineno - 1:])
        )

        # Settings is now owned by kim_resize._open_resize_settings.
        # Wrap the public modal execution boundary, after the
        # real controller has configured its requested geometry.

        helper_source += """

    # Isolated Resize test automation only.
    _original_test_resize_action_exec = ActionDialog.exec
    _test_resize_settings_invocations = 0

    def _test_resize_action_exec(self):
        global _test_resize_settings_invocations

        _test_resize_settings_invocations += 1

        # A rejected Review Changes dialog returns to Settings.
        # Close resumed Settings rather than automatically
        # approving an endless cancellation/review loop.
        if _test_resize_settings_invocations > 1:
            return QDialog.Rejected

        attempts = [0]
        filter_selected = [False]

        def approve_settings():
            attempts[0] += 1

            if attempts[0] > 160:
                self.reject()
                return

            timer = getattr(self, "timer", None)

            if (
                getattr(self, "worker", None) is not None
                or (timer is not None and timer.isActive())
            ):
                QTimer.singleShot(25, approve_settings)
                return

            requested_filter = __import__("os").environ.get(
                "KIM_TEST_RESIZE_FILTER"
            )

            if requested_filter and not filter_selected[0]:
                selector = self.fields["resize_filter"]
                index = selector.findData(requested_filter)

                if index < 0:
                    self.reject()
                    return

                filter_selected[0] = True
                selector.setCurrentIndex(index)
                self.refresh()

                QTimer.singleShot(25, approve_settings)
                return

            if self.apply.isEnabled():
                self.apply.click()
            else:
                QTimer.singleShot(25, approve_settings)

        QTimer.singleShot(0, approve_settings)

        return _original_test_resize_action_exec(self)

    ActionDialog.exec = _test_resize_action_exec
    """

        compile(helper_source, str(helper), "exec")

        helper.write_text(
            helper_source,
            encoding="utf-8",
        )

        self.source = self.workspace.png('input/photo 雪.png')
        self.workspace.env['KIM_POLICY'] = 'create'

    def dispatch(self, geometry='2x2', destination='', sources=None):
        return self.workspace.python_action('kim_resize.py', geometry, destination, *(sources or (self.source,)))

    def configure_percent_headers(self, source):
        """Provide real fixture dimensions to the isolated ExifTool adapter."""
        fmt, width, height = self.workspace.image_info(source)

        self.workspace.respond_to(
            "exiftool",
            "-ImageWidth",
            {
                "stdout": json.dumps([{
                    "SourceFile": str(source),
                    "File:ImageWidth": width,
                    "File:ImageHeight": height,
                    "File:FileType": fmt,
                }]),
                "status": 0,
            },
        )

    def assert_clean(self):
        self.assertFalse(list(self.workspace.root.rglob('.kimng-stage.*')))
        self.assertFalse(list(self.workspace.root.rglob('.kimng-publish.lock')))
        self.assertEqual(list((self.workspace.control / 'tmp').iterdir()), [])

    def decoded(self, path):
        result = subprocess.run([shutil.which('identify'), '-regard-warnings', '+ping',
                                 '-format', '%m %w %h\n', 'TGA:-' if path.suffix in ('.tga', '.vda') else '-'], input=path.read_bytes(), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.decode().strip()

    def test_large_frame_dimensions_need_only_one_producer(self):
        # Metadata streams model large decoded frames without pixel buffers.
        # Literals cover percentage, aspect ratio, force, shrink and area syntax.
        for width, height, geometry, dimensions in (
            (6000, 4000, '50%', '3000 2000'),
            (8256, 5504, '25%', '2064 1376'),
            (12000, 8000, '900x900', '900 600'),
            (9504, 6336, '1920x1080', '1620 1080'),
            (9504, 6336, '1920x1080!', '1920 1080'),
            (6000, 4000, '8000x8000>', '6000 4000'),
            (9504, 6336, '1000000@', '1225 816'),
        ):
            with self.subTest(geometry=geometry, source=(width, height)):
                fixture_plan = json.loads(self.workspace.plan.read_text())
                fixture_plan["resize_review_response"] = {'stdout': f'{width} {height} Undefined\n'}
                self.workspace.plan.write_text(json.dumps(fixture_plan))
                self.workspace.sequence("identify", [{'stdout': f'PNG {width} {height}\n'}, {'stdout': f'PNG {dimensions}\n'}])
                self.workspace.respond('magick', stdout=dimensions + '\n',
                    output_base64=base64.b64encode(self.source.read_bytes()).decode())
                result = self.dispatch(geometry)
                if geometry == '8000x8000>':
                    # An entirely skipped review cannot
                    # authorize derivative production.
                    self.assertEqual(result.outputs, {})
                    self.assertFalse(any(c['tool'] == 'magick' for c in result.calls))
                else:
                    self.assertEqual(len(resize_producers(result)), 1)
                if geometry != '8000x8000>':
                    self.assertTrue(result.outputs)
                for name in result.outputs:
                    (self.workspace.root / name).unlink()
                self.assert_clean()

    def test_large_multi_frame_dimensions_use_one_producer(self):
        source = self.workspace.png('input/frames.gif')
        fixture_plan = json.loads(self.workspace.plan.read_text())
        fixture_plan["resize_review_response"] = {'stdout': '6000 4000 Undefined\n9504 6336 Undefined\n'}
        self.workspace.plan.write_text(json.dumps(fixture_plan))
        self.workspace.sequence("identify", [{'stdout': 'GIF 6000 4000\nGIF 9504 6336\n'}, {'stdout': 'GIF 3000 2000\nGIF 4752 3168\n'}])
        self.workspace.respond('magick', stdout='3000 2000\n4752 3168\n',
            output_base64=base64.b64encode(source.read_bytes()).decode())
        result = self.dispatch('50%', sources=[source])
        self.assertTrue(result.outputs)
        self.assertEqual(len(resize_producers(result)), 1)
        self.assert_clean()

    def test_real_large_photograph_dimensions(self):
        for width, height, geometry, expected in (
            (6000, 4000, '50%', 'PNG 3000 2000'),
            (9504, 6336, '1920x1080', 'PNG 1620 1080'),
        ):
            with self.subTest(source=(width, height), geometry=geometry):
                # One-bit PNG built a scanline at a time: no full-size fixture
                # canvas, and only the actual decoder/resize needs pixel memory.
                compressor = zlib.compressobj()
                compressed = bytearray()
                row = bytes(1 + (width + 7) // 8)
                for _ in range(height):
                    compressed.extend(compressor.compress(row))
                compressed.extend(compressor.flush())
                def chunk(kind, data):
                    return (struct.pack('>I', len(data)) + kind + data +
                            struct.pack('>I', zlib.crc32(kind + data)))
                source = self.workspace.path(f'input/large-{width}.png')
                source.write_bytes(b'\x89PNG\r\n\x1a\n' +
                    chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 1, 0, 0, 0, 0)) +
                    chunk(b'IDAT', bytes(compressed)) + chunk(b'IEND', b''))
                self.workspace.use_real_resize()
                before = self.workspace.observe(source)
                result = self.dispatch(geometry, sources=[source])
                self.assertEqual(self.decoded(source.with_name(source.stem + '_resized.png')), expected)
                self.assertEqual(self.workspace.observe(source), before)
                self.assertEqual(len(resize_producers(result)), 1)
                self.assert_clean()

    def test_missing_or_extra_producer_frame_dimensions_prevent_publication(self):
        for stream in ('', '3 2\n3 2\n', 'invalid\n'):
            with self.subTest(stream=stream):
                before = self.workspace.observe(self.source)
                self.workspace.respond('magick', stdout=stream,
                    output_base64=base64.b64encode(self.source.read_bytes()).decode())
                result = self.dispatch('2x2')
                self.assertEqual(result.outputs, {})
                self.assertEqual(self.workspace.observe(self.source), before)
                assert_resize_report(self, result, failed=1)
                self.assert_clean()

    def test_real_create_stages_locally_and_preserves_aspect_ratio(self):
        self.workspace.use_real_resize()
        before = self.workspace.observe(self.source)
        result = self.dispatch()
        self.assertEqual(result.returncode, 0, result.stderr)
        output = self.source.with_name('photo 雪_resized.png')
        self.assertEqual(self.decoded(output), 'PNG 2 1')
        producer = next(c for c in result.calls if is_resize_producer(c))
        stage = Path(producer['argv'][-1])
        self.assertNotEqual(stage, output)
        self.assertEqual(stage.parent.parent, output.parent)
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assert_clean()

    def test_selected_resampling_filters_reach_real_encoder(self):
        source = self.workspace.png("input/resampling.png")

        subprocess.run(
            [
                shutil.which("magick"),
                "-size", "8x4",
                "gradient:red-blue",
                str(source),
            ],
            check=True,
        )

        self.workspace.use_real_resize()
        self.configure_percent_headers(source)

        before = self.workspace.observe(source)
        output = source.with_name("resampling_resized.png")

        for filter_name in ("Lanczos", "Cubic", "Point"):
            with self.subTest(filter=filter_name):
                self.workspace.env[
                    "KIM_TEST_RESIZE_FILTER"
                ] = filter_name

                result = self.workspace.python_action(
                    "kim_resize.py",
                    "--percent",
                    "50",
                    "--",
                    str(source),
                )

                self.assertEqual(
                    0, result.returncode, result.stderr
                )

                producers = [
                    call for call in result.calls
                    if (
                        is_resize_producer(call)
                    )
                ]

                self.assertEqual(1, len(producers))
                arguments = producers[0]["argv"]

                self.assertIn("-filter", arguments)
                filter_index = arguments.index("-filter")

                self.assertEqual(
                    filter_name,
                    arguments[filter_index + 1],
                )

                self.assertEqual(
                    "PNG 4 2",
                    self.decoded(output),
                )

                self.assertEqual(
                    self.workspace.observe(source),
                    before,
                )

                output.unlink()
                self.assert_clean()

        self.workspace.env.pop(
            "KIM_TEST_RESIZE_FILTER", None
        )

    def test_resize_back_status_reaches_dispatcher(self):
        from unittest.mock import patch
        import kim_resize

        settings_calls = []

        def fake_settings(files, **kwargs):
            settings_calls.append(kwargs)
            if len(settings_calls) == 1:
                return ("800x800>", "Lanczos")
            return None

        before = self.workspace.observe(self.source)
        with patch.object(kim_resize, "require_action_dependencies", return_value=None), \
             patch.object(kim_resize, "_open_resize_settings", side_effect=fake_settings), \
             patch("kim_action_dialog.resize_output_review", return_value={"status": "back", "destination": ""}), \
             patch.object(kim_resize, "run_reviewed_image_batch") as run_batch:
            rc = kim_resize.run_resize_controller(["--size", "800x800", "--", str(self.source)])

        self.assertEqual(130, rc)
        self.assertEqual(2, len(settings_calls))
        self.assertEqual("800x800>", settings_calls[1].get("resume_geometry"))
        self.assertEqual("Lanczos", settings_calls[1].get("resume_filter"))
        run_batch.assert_not_called()
        self.assertEqual(self.workspace.observe(self.source), before)


    def test_percent_option_resizes_without_changing_aspect_ratio(self):
        source = self.workspace.png('input/percent.png')
        subprocess.run([shutil.which('magick'), '-size', '8x4', 'xc:red', str(source)], check=True)
        self.workspace.use_real_resize()
        self.configure_percent_headers(source)
        result = self.workspace.python_action('kim_resize.py', '--percent', '50', '--', str(source))
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(self.decoded(source.with_name('percent_resized.png')), 'PNG 4 2')

    def test_percent_option_rejects_out_of_range_values_before_production(self):
        for value in ('0', '1001', '1.5', '-25'):
            with self.subTest(value=value):
                result = self.workspace.python_action('kim_resize.py', '--percent', value, '--', str(self.source))
                self.assertNotEqual(0, result.returncode)
                self.assertFalse(any(c['tool'] == 'magick' for c in result.calls))

    def test_percent_enlargement_is_explicit_and_keeps_aspect_ratio(self):
        source = self.workspace.png('input/enlarge.png')
        subprocess.run([shutil.which('magick'), '-size', '8x4', 'xc:blue', str(source)], check=True)
        self.workspace.use_real_resize()
        self.configure_percent_headers(source)
        result = self.workspace.python_action('kim_resize.py', '--percent', '150', '--', str(source))
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(self.decoded(source.with_name('enlarge_resized.png')), 'PNG 12 6')

    def test_invalid_explicit_destination_does_not_fall_back(self):
        self.workspace.use_real_resize()
        before = self.workspace.observe(self.source)
        result = self.dispatch(destination=self.workspace.path('missing/destination'))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(is_resize_producer(c) for c in result.calls))
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assertEqual(result.outputs, {})
        self.assert_clean()

    def test_wrong_dimensions_are_rejected(self):
        self.workspace.respond('magick', stdout='2 1\n', output_base64=base64.b64encode(self.source.read_bytes()).decode())
        result = self.dispatch()
        self.assertFalse(self.source.with_name('photo 雪_resized.png').exists())
        assert_resize_report(self, result, failed=1)
        self.assert_clean()

    def test_wrong_encoding_is_rejected(self):
        w = self.workspace
        payload = valid_resize_payload(
            w, self.source, suffix=".jpg"
        )

        before = w.observe(self.source)

        w.respond(
            "magick",
            stdout="2 1" + chr(10),
            output_base64=payload,
        )

        result = self.dispatch("2x2")

        self.assertFalse(
            self.source.with_name(
                "photo 雪_resized.png"
            ).exists()
        )

        self.assertEqual(w.observe(self.source), before)
        self.assertEqual(len(resize_producers(result)), 1)

        assert_resize_report(self, result, failed=1)

        self.assert_clean()

    def _install_qt_cancel_bridge(self, *, reject_review=False, wait_for_flag=False):
        """Bridge mock cancel signals to real Qt dialog/worker cancellation."""
        control = self.workspace.control
        if reject_review:
            action_dialog = control / 'kim_action_dialog.py'
            action_real = control / 'kim_action_dialog_real.py'
            if not action_real.exists():
                shutil.copyfile(action_dialog, action_real)
            action_dialog.write_text(
                "from pathlib import Path\n"
                "from PySide6.QtCore import QTimer\n"
                "from kim_action_dialog_real import *\n"
                "import kim_action_dialog_real as _ui\n"
                "_orig_exec = _ui.ActionDialog.exec\n"
                "_orig_review = _ui.resize_output_review\n"
                "_cancel_flag = Path(__file__).parent / 'cancelled'\n"
                f"_wait_for_flag = {wait_for_flag!r}\n"
                "def _cancel_exec(self):\n"
                "    QTimer.singleShot(0, self.reject)\n"
                "    return _orig_exec(self)\n"
                "def resize_output_review(*args, **kwargs):\n"
                "    if _wait_for_flag and not _cancel_flag.exists():\n"
                "        outcome = _orig_review(*args, **kwargs)\n"
                "        if _cancel_flag.exists():\n"
                "            return {'status': 'cancelled'}\n"
                "        return outcome\n"
                "    return {'status': 'cancelled'}\n"
                "_ui.ActionDialog.exec = _cancel_exec\n"
                "_ui.resize_output_review = resize_output_review\n",
                encoding='utf-8',
            )
        else:
            enc = control / 'kim_image_encoding.py'
            enc_real = control / 'kim_image_encoding_real.py'
            if not enc_real.exists():
                shutil.copyfile(enc, enc_real)
            tsv = control / 'kim_image_encoding.tsv'
            tsv_real = control / 'kim_image_encoding_real.tsv'
            if tsv.exists() and not tsv_real.exists():
                shutil.copyfile(tsv, tsv_real)
            enc.write_text(
                "from pathlib import Path\n"
                "from kim_image_encoding_real import *\n"
                "import kim_image_encoding_real as _real\n"
                "_orig_exec = _real._execute_validated_image_batch\n"
                "_cancel_flag = Path(__file__).parent / 'cancelled'\n"
                "def _wrapped_exec(validated, *args, **kwargs):\n"
                "    orig_cancelled = kwargs.get('cancelled')\n"
                "    def _is_cancelled():\n"
                "        return bool((orig_cancelled and orig_cancelled()) or _cancel_flag.exists())\n"
                "    kwargs['cancelled'] = _is_cancelled\n"
                "    return _orig_exec(validated, *args, **kwargs)\n"
                "_real._execute_validated_image_batch = _wrapped_exec\n",
                encoding='utf-8',
            )

    def test_cancellation_prevents_publication_and_next_batch_item(self):
        w = self.workspace
        second = w.png("input/second.png")

        payload = valid_resize_payload(w, self.source)

        before = {
            p: w.observe(p)
            for p in (self.source, second)
        }

        w.approve_overwrite()
        self._install_qt_cancel_bridge(reject_review=False)
        # Exercise the next-item admission guarantee with a single worker.
        w.env["KIMNG_BATCH_WORKERS"] = "1"

        w.respond_to(
            "magick",
            "-resize",
            {
                "stdout": "2 1" + chr(10),
                "output_base64": payload,
                "cancel": True,
            },
        )

        result = self.dispatch(
            "2x2",
            sources=[self.source, second],
        )

        for p, state in before.items():
            self.assertEqual(w.observe(p), state)

        self.assertEqual(len(resize_producers(result)), 1, result.calls)

        self.assertFalse(
            any(
                c["tool"] in ("ln", "mv")
                for c in result.calls
            )
        )

        self.assertEqual(result.outputs, {})
        self.assert_clean()

    def test_real_overwrite_has_fresh_mtime_and_keeps_mode(self):
        self.workspace.approve_overwrite()
        self.workspace.use_real_resize()
        self.workspace.use_real_mv()
        self.source.chmod(0o640)
        os.utime(self.source, (1_600_000_000, 1_600_000_000))
        before = self.workspace.observe(self.source)
        result = self.dispatch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.decoded(self.source), 'PNG 2 1')
        self.assertNotEqual(self.workspace.observe(self.source).inode, before.inode)
        self.assertNotEqual(self.source.stat().st_mtime_ns, before.mtime_ns)
        self.assertEqual(self.source.stat().st_mode & 0o777, 0o640)
        self.assert_clean()

    def test_real_create_keeps_source_and_has_fresh_mtime(self):
        self.workspace.use_real_resize()
        self.source.chmod(0o640)
        os.utime(self.source, (1_600_000_000, 1_600_000_000))
        before = self.workspace.observe(self.source)
        result = self.dispatch()
        self.assertEqual(
            result.returncode, 0, result.stderr
        )
        output = self.source.with_name('photo 雪_resized.png')
        self.assertNotEqual(output.stat().st_mtime_ns, before.mtime_ns)
        self.assertEqual(output.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assert_clean()

    def test_prefix_collision_numbering_and_duplicate_basenames(self):
        second = self.workspace.png('other/photo 雪.png')
        destination = self.workspace.path('exports')
        destination.mkdir()
        occupied = destination / 'resized_photo 雪.png'
        occupied.write_bytes(b'preexisting export')
        dangling = destination / 'resized_photo 雪_1.png'
        dangling.symlink_to('missing')
        before = {p: self.workspace.observe(p) for p in (self.source, second, occupied, dangling)}
        self.workspace.env['KIM_NAME_AFFIX_POSITION'] = 'prefix'
        self.workspace.use_real_resize()
        result = self.dispatch(destination=destination, sources=[self.source, second])
        self.assertEqual(set(result.outputs), {'exports/resized_photo 雪_2.png', 'exports/resized_photo 雪_3.png'})
        for name in result.outputs:
            self.assertEqual(self.decoded(self.workspace.path(name)), 'PNG 2 1')
        for p, state in before.items():
            self.assertEqual(self.workspace.observe(p), state)
        self.assert_clean()

    def test_regular_file_explicit_destination_is_rejected(self):
        destination = self.workspace.png('not-a-directory.png')
        before = self.workspace.observe(destination)
        result = self.dispatch(destination=destination)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.workspace.observe(destination), before)
        self.assertEqual(result.outputs, {})
        self.assert_clean()

    def test_inaccessible_staging_reports_failure_without_fallback(self):
        destination = self.workspace.path('exports')
        destination.mkdir()
        before = self.workspace.observe(self.source)
        self.workspace.sequence('mktemp', [{'passthrough': True}, {'status': 73}])
        self.workspace.respond('magick', status=23)
        result = self.dispatch(destination=destination)
        self.assertEqual(result.outputs, {})
        self.assertFalse(any(is_resize_producer(c) for c in result.calls))
        self.assertEqual(self.workspace.observe(self.source), before)
        assert_resize_report(self, result, failed=1)
        self.assert_clean()

    def test_newly_occupied_destination_is_preserved(self):
        w = self.workspace

        payload = valid_resize_payload(w, self.source)
        before = w.observe(self.source)

        target = self.source.with_name(
            "photo 雪_resized.png"
        )

        self.assertFalse(target.exists())

        w.respond(
            "magick",
            stdout="2 1" + chr(10),
            output_base64=payload,
            writes={
                "input/photo 雪_resized.png":
                    "other invocation",
            },
        )

        result = self.dispatch("2x2")

        self.assertEqual(
            target.read_bytes(),
            b"other invocation",
        )

        self.assertEqual(
            w.observe(self.source), before
        )

        self.assertNotEqual(
            result.returncode, 0, result.stderr
        )

        self.assertEqual(
            len(resize_producers(result)), 1,
            result.calls,
        )

        self.assertFalse(
            any(
                event["tool"] in ("ln", "mv")
                and event["status"] == 0
                for event in result.events
            ),
            result.events,
        )

        assert_resize_report(self, result, failed=1)

        self.assert_clean()

    def test_cancel_before_production_does_not_start_batch(self):
        self.workspace.use_real_resize()
        self._install_qt_cancel_bridge(reject_review=True)
        before = self.workspace.observe(self.source)
        result = self.dispatch()
        self.assertEqual(result.returncode, 130, result.stderr)
        self.assertFalse(resize_producers(result), result.calls)
        self.assertEqual(result.outputs, {})
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assert_clean()

    def test_cancel_during_metadata_preparation_prevents_publication(self):
        self.workspace.approve_overwrite()
        self.workspace.use_real_resize()
        self.workspace.respond('chmod', cancel=True)
        before = self.workspace.observe(self.source)
        result = self.dispatch()
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assertFalse(any(c['tool'] == 'mv' for c in result.calls))
        self.assert_clean()

    def test_failed_batch_item_does_not_prevent_next_success(self):
        w = self.workspace
        second = w.png("input/second.png")

        payload = valid_resize_payload(w, second)

        before = {
            p: w.observe(p)
            for p in (self.source, second)
        }

        w.sequence(
            "magick",
            [
                {"status": 23},
                {
                    "stdout": "2 1" + chr(10),
                    "output_base64": payload,
                },
            ],
        )

        result = self.dispatch(
            "2x2",
            sources=[self.source, second],
        )

        self.assertEqual(
            set(result.outputs),
            {"input/second_resized.png"},
        )

        self.assertEqual(
            self.decoded(
                second.with_name("second_resized.png")
            ),
            "PNG 2 1",
        )

        for p, state in before.items():
            self.assertEqual(w.observe(p), state)

        assert_resize_report(
            self, result, failed=1, succeeded=1
        )

        self.assertEqual(
            len(resize_producers(result)), 2,
            result.calls,
        )

        self.assert_clean()

    def test_multi_frame_gif_preserves_frames_and_geometry(self):
        source = self.workspace.path('input/animated.gif')
        subprocess.run([shutil.which('magick'), '-size', '3x2', 'xc:red', '-size', '3x2', 'xc:blue',
                        '-loop', '0', str(source)], check=True)
        self.workspace.use_real_resize()
        self.dispatch(sources=[source])
        self.assertEqual(self.decoded(source.with_name('animated_resized.gif')), 'GIF 2 1\nGIF 2 1')
        self.assert_clean()

    def test_filename_suffix_continues_selecting_output_format(self):
        source = self.workspace.png('input/misnamed.jpg')
        self.workspace.use_real_resize()
        self.dispatch(sources=[source])
        self.assertEqual(self.decoded(source.with_name('misnamed_resized.jpg')), 'JPEG 2 1')
        self.assert_clean()

    def test_exif_orientation_icc_and_existing_metadata_are_preserved(self):
        source = self.workspace.jpeg('input/oriented 雪.jpg')
        # Same embedded CC0 Rec2020 micro profile used by the K19 fixture.
        profile = base64.b64decode('AAABzGxjbXMCEAAAbW50clJHQiBYWVogB+IAAwAUAAkADgAdYWNzcE1TRlQAAAAAc2F3c2N0cmwAAAAAAAAAAAAAAAAAAPbWAAEAAAAA0y1oYW5kF8tE0Q3K4ckDPiCFSmdOqQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAJZGVzYwAAAPAAAABfY3BydAAAAQwAAAAMd3RwdAAAARgAAAAUclhZWgAAASwAAAAUZ1hZWgAAAUAAAAAUYlhZWgAAAVQAAAAUclRSQwAAAWgAAABkZ1RSQwAAAWgAAABkYlRSQwAAAWgAAABkZGVzYwAAAAAAAAAFdTIwMgAAAAAAAAAAAAAAAHRleHQAAAAAQ0MwAFhZWiAAAAAAAADzUQABAAAAARbMWFlaIAAAAAAAAKxpAABHcP///4FYWVogAAAAAAAAKmoAAKzjAAAHrVhZWiAAAAAAAAAgAwAAC60AAMv/Y3VydgAAAAAAAAAsAAABUwKlA/gFTgbWCJgKjwzDDzER3BTDF+gbTB7wItUm+itiMAw0+jorP6JFXUtfUadYN18NZixtlHVFfT+FhI4Tlu6gE6mGs0S9T8eo0k7dQuiG9Bb//w==')
        exif = (b'Exif\0\0II*\0\x08\0\0\0' + struct.pack('<H', 1)
                + struct.pack('<HHI', 0x112, 3, 1) + struct.pack('<H', 6) + b'\0\0' + struct.pack('<I', 0))
        def segment(marker, data):
            return b'\xff' + bytes([marker]) + struct.pack('>H', len(data) + 2) + data
        data = source.read_bytes()
        source.write_bytes(data[:2] + segment(0xe1, exif)
                           + segment(0xe2, b'ICC_PROFILE\0\x01\x01' + profile)
                           + segment(0xfe, b'existing resize comment') + data[2:])
        before = self.workspace.observe(source)
        self.workspace.use_real_resize()
        result = self.dispatch(sources=[source])
        self.assertEqual(result.returncode, 0, result.stderr)
        output = source.with_name('oriented 雪_resized.jpg')
        self.assertEqual(self.decoded(output), 'JPEG 2 1')
        info = subprocess.run([shutil.which('identify'), '-format', '%[orientation] %[profiles] %[comment]', str(output)],
                              capture_output=True, text=True, check=True).stdout
        self.assertEqual(info, 'RightTop exif,icc existing resize comment')
        profile_out = subprocess.run([shutil.which('magick'), str(output), 'ICC:-'], capture_output=True, check=True).stdout
        self.assertEqual(profile_out, profile)
        displayed = subprocess.run([shutil.which('magick'), str(output), '-auto-orient', '-format', '%w %h', 'info:'],
                                   capture_output=True, text=True, check=True).stdout
        self.assertEqual(displayed, '1 2')
        self.assertEqual(self.workspace.observe(source), before)
        self.assert_clean()

    def test_no_extension_retains_input_encoding(self):
        source = self.workspace.png('input/no-extension')
        self.workspace.use_real_resize()
        result = self.dispatch(sources=[source])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.decoded(source.with_name('no-extension_resized')), 'PNG 2 1')
        self.assert_clean()


    def test_cancel_during_input_preparation_prevents_production(self):
        w = self.workspace

        before = w.observe(self.source)
        self._install_qt_cancel_bridge(reject_review=True, wait_for_flag=True)

        w.respond(
            "identify",
            stdout="PNG|3|2|1|Undefined|8|sRGB|srgb" + chr(10),
            cancel=True,
        )

        result = self.dispatch("2x2")

        self.assertFalse(resize_producers(result))

        self.assertTrue(
            any(
                (
                    event["tool"] == "identify"
                    or (
                        event["tool"] == "magick"
                        and event.get("argv", [None])[0] == "identify"
                    )
                )
                and event.get("cancel_requested")
                for event in result.events
            ),
            result.events,
        )

        self.assertEqual(result.outputs, {})
        self.assertEqual(w.observe(self.source), before)

        self.assert_clean()

    def test_tga_output_rejects_wrong_encoding(self):
        w = self.workspace
        source = w.path("input/targa.tga")

        subprocess.run(
            [
                shutil.which("magick"),
                str(self.source),
                str(source),
            ],
            check=True,
        )

        payload = valid_resize_payload(
            w, source, suffix=".jpg"
        )

        before = w.observe(source)

        w.respond(
            "magick",
            stdout="2 1" + chr(10),
            output_base64=payload,
        )

        result = self.dispatch(
            "2x2", sources=[source]
        )

        self.assertEqual(w.observe(source), before)

        self.assertFalse(
            source.with_name("targa_resized.tga").exists()
        )

        self.assertEqual(len(resize_producers(result)), 1)

        assert_resize_report(self, result, failed=1)

        self.assert_clean()


def geometry_case(geometry, dimensions):
    def test(self):
        self.workspace.use_real_resize()
        result = self.dispatch(geometry)
        if dimensions == '3 2':
            self.assertEqual(result.outputs, {})
            self.assertFalse(self.source.with_name('photo 雪_resized.png').exists())
            self.assertFalse(any(c['tool'] == 'magick' for c in result.calls))
        else:
            self.assertEqual(
                result.returncode, 0, result.stderr
            )
            self.assertEqual(
                self.decoded(self.source.with_name('photo 雪_resized.png')),
                'PNG ' + dimensions
            )
        self.assert_clean()
    return test


# Literal expected dimensions reflect existing ImageMagick resize semantics.
for _geometry, _dimensions in (
        ('300x300', '300 200'), ('600x600', '600 400'), ('800x800', '800 533'),
        ('1024x1024', '1024 683'), ('1280x1280', '1280 853'), ('1400x1400', '1400 933'),
        ('1600x1600', '1600 1067'), ('1920x1920', '1920 1280'), ('2560x2560', '2560 1707'),
        ('3440x3440', '3440 2293'), ('3840x3840', '3840 2560'),
        ('50%', '2 1'), ('2x2!', '2 2'), ('2x2^', '3 2'), ('4x4>', '3 2'),
        ('2x2<', '3 2'), ('4@', '2 2'), ('2', '2 1'), ('x3', '5 3'),
        ('2x2+1+1', '2 1'), ('0x0', '1 1')):
    setattr(ResizeTests, 'test_geometry_' + _geometry, geometry_case(_geometry, _dimensions))


def failure_case(mode, scenario):
    def test(self):
        w = self.workspace
        w.set_policy_for_test(mode)

        valid_payload = valid_resize_payload(w, self.source)

        output = (
            self.source if mode == "overwrite"
            else self.source.with_name("photo 雪_resized.png")
        )

        before = {
            p: w.observe(p)
            for p in (self.source, output)
        }

        response = {
            "stdout": "2 1" + chr(10),
            "output_base64": valid_payload,
        }

        tool, status = "magick", 0
        publication_marker = None

        if scenario == "before":
            response = {"status": 23}
            status = 23

        elif scenario == "partial":
            response = {
                "status": 23,
                "output_base64": base64.b64encode(
                    b"partial output"
                ).decode(),
            }
            status = 23

        elif scenario in (
            "empty", "corrupt", "truncated", "wrong_encoding"
        ):
            payloads = {
                "empty": b"",
                "corrupt": b"garbage",
                "truncated": base64.b64decode(valid_payload)[:45],
                "wrong_encoding": base64.b64decode(
                    valid_resize_payload(
                        w, self.source, suffix=".jpg"
                    )
                ),
            }

            response["output_base64"] = base64.b64encode(
                payloads[scenario]
            ).decode()

        elif scenario == "publication":
            tool = "mv" if mode == "overwrite" else "ln"
            status = 73

            if mode == "overwrite":
                w.respond_to(
                    "mv", "-fT", {"status": status}
                )
            else:
                runtime = w.control / "kim_recipe_core.py"
                publication_marker = (
                    w.control / "injected-publication-failure"
                )

                runtime_source = runtime.read_text()

                needle = (
                    "        os.link(stage, name, "
                    "dst_dir_fd=directory_fd, "
                    "follow_symlinks=False)"
                )

                if runtime_source.count(needle) != 1:
                    raise RuntimeError(
                        "Shared publisher injection point missing"
                    )

                injected = (
                    "        with open("
                    + repr(str(publication_marker))
                    + ", 'w') as marker:"
                    + chr(10)
                    + "            marker.write('attempted')"
                    + chr(10)
                    + "        raise OSError("
                    + "5, 'Injected publication failure')"
                )

                runtime_source = runtime_source.replace(
                    needle, injected, 1
                )

                compile(
                    runtime_source,
                    str(runtime),
                    "exec",
                )

                runtime.write_text(runtime_source)

        elif scenario == "encoder":
            response = {
                "status": 127,
                "stderr": "missing encoder" + chr(10),
            }
            status = 127

        elif scenario == "decoder":
            tool, status = "identify", 127

            w.sequence(
                "identify",
                [
                    {"stdout": "PNG 3 2" + chr(10)},
                    {"status": status},
                ],
            )

        elif scenario == "metadata":
            tool, status = "chmod", 73
            w.respond(tool, status=status)

        w.respond("magick", **response)

        result = self.dispatch("2x2")

        for p, state in before.items():
            self.assertEqual(w.observe(p), state)

        self.assertNotEqual(
            result.returncode, 0, result.stderr
        )

        self.assertEqual(result.outputs, {})

        assert_resize_report(self, result, failed=1)

        if publication_marker is not None:
            self.assertTrue(
                publication_marker.is_file(),
                "Shared publisher was never reached",
            )
            self.assertEqual(
                publication_marker.read_text(),
                "attempted",
            )
        else:
            self.assertTrue(
                any(
                    e["tool"] == tool
                    and e["status"] == status
                    for e in result.events
                ),
                result.events,
            )

        self.assertEqual(
            len(resize_producers(result)), 1,
            result.calls,
        )

        self.assertFalse(
            any(c["tool"] == "cp" for c in result.calls)
        )

        self.assert_clean()

    return test


for _mode in ('create', 'overwrite'):
    for _scenario in ('before', 'partial', 'empty', 'corrupt', 'truncated', 'wrong_encoding',
                      'publication', 'encoder', 'decoder', 'metadata'):
        setattr(ResizeTests, 'test_' + _mode + '_preserves_on_' + _scenario, failure_case(_mode, _scenario))


def invalid_geometry_case(geometry):
    def test(self):
        destination = self.source.with_name('photo 雪_resized.png')
        destination.write_bytes(b'preexisting destination')
        source_bytes = self.source.read_bytes()
        before = {p: self.workspace.observe(p) for p in (self.source, destination)}
        self.workspace.use_real_resize()
        for mode in ('create', 'overwrite'):
            with self.subTest(mode=mode):
                self.workspace.set_policy_for_test(mode)
                result = self.dispatch(geometry)
                self.assertEqual(self.source.read_bytes(), source_bytes)
                for path, state in before.items():
                    self.assertEqual(self.workspace.observe(path), state)
                self.assertEqual(result.outputs, {})
                self.assertNotEqual(
                    result.returncode, 0, result.stderr
                )
                self.assertFalse(
                    resize_producers(result),
                    result.calls,
                )
                self.assertFalse(any(c['tool'] in ('ln', 'mv') for c in result.calls))
                self.assert_clean()
    return test


for _geometry in ('nonsense', '1xnoheight', '100000x100000!', '99999999999999999999x99999999999999999999'):
    setattr(ResizeTests, 'test_invalid_geometry_' + _geometry, invalid_geometry_case(_geometry))


def format_case(extension, magic):
    def test(self):
        source = self.workspace.path('input/format.' + extension)
        subprocess.run([shutil.which('magick'), str(self.source), str(source)], check=True)
        self.workspace.use_real_resize()
        result = self.dispatch(sources=[source])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.decoded(source.with_name('format_resized.' + extension)), magic + ' 2 1')
        self.assert_clean()
    return test


for _extension, _magic in (('jpg', 'JPEG'), ('gif', 'GIF'), ('tiff', 'TIFF'), ('bmp', 'BMP'),
                            ('webp', 'WEBP'), ('avif', 'AVIF'), ('heic', 'HEIC'), ('pdf', 'PDF'),
                            ('png8', 'PNG'), ('tif', 'TIFF'), ('pnm', 'PPM'), ('heif', 'HEIC'), ('pjpeg', 'JPEG'),
                            ('j2c', 'JP2'), ('jpc', 'JP2'), ('jpm', 'JP2'),
                            ('epdf', 'PDF'), ('pdfa', 'PDF'), ('ai', 'PDF'), ('ptif', 'TIFF'), ('apng', 'PNG'), ('tga', 'TGA'), ('vda', 'TGA')):
    setattr(ResizeTests, 'test_real_format_' + _extension, format_case(_extension, _magic))


if __name__ == '__main__':
    unittest.main()
