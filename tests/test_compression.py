"""K19 JPEG compression through the installed dispatcher and Python-first engine."""
import base64
import inspect
import os
from pathlib import Path
import shutil
import struct
import subprocess
import unittest
from support import Workspace


def _install_compression_test_seam():
    """Test-only seam for driving headless review approval and native fault injection."""
    import os
    from pathlib import Path
    import sys

    if Path(sys.argv[0]).name != "kim_compress.py":
        return

    import kim_compress_core
    import kim_compress_review
    import kim_preview
    import kim_process
    import tempfile

    review_action = os.environ.get("KIMNG_TEST_REVIEW_ACTION", "apply")

    def _headless_review(plan, **_kwargs):
        if review_action == "cancel":
            return kim_compress_review.ReviewOutcome(action="cancel")
        desired_policy = os.environ.get("KIM_POLICY", "create")
        if plan.get("policy") != desired_policy:
            return kim_compress_review.ReviewOutcome(action="cancel")
        return kim_compress_review.ReviewOutcome(action="apply", approved_plan=plan)

    kim_compress_review.run_compression_review = _headless_review

    if os.environ.get("KIMNG_TEST_DRIVE_ACTION_DIALOG") == "1":
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog, QPushButton

        original_exec = QDialog.exec

        def _drive_action_dialog(dialog):
            if type(dialog).__name__ != "ActionDialog":
                return original_exec(dialog)

            def _apply():
                review = next(
                    (
                        widget
                        for widget in dialog.findChildren(QPushButton)
                        if widget.text().replace("&", "").casefold().rstrip("….")
                        == "review changes"
                        and widget.isVisible()
                    ),
                    None,
                )
                if review is None or not review.isEnabled():
                    QTimer.singleShot(15, _apply)
                    return
                dialog.fields["jpeg_quality"].setValue(85)
                dialog.fields["png"].setValue(6)
                dialog.fields["progressive"].setCurrentIndex(dialog.fields["progressive"].findData("Plane"))
                dialog.fields["optimize"].setChecked(True)
                review.click()

            QTimer.singleShot(0, _apply)
            return original_exec(dialog)

        QDialog.exec = _drive_action_dialog

    fail_op = os.environ.get("KIMNG_TEST_FAIL_OP", "")
    if fail_op == "link":
        def _fail_link(*_args, **_kwargs):
            raise OSError(13, "injected publication link failure")
        os.link = _fail_link
    elif fail_op == "replace":
        def _fail_replace(*_args, **_kwargs):
            raise OSError(13, "injected publication replace failure")
        os.replace = _fail_replace
    elif fail_op == "chmod":
        real_chmod = os.chmod

        def _fail_chmod(path, mode, *args, **kwargs):
            if Path(path).parent.name.startswith(".kimng-stage."):
                raise OSError(13, "injected metadata chmod failure")
            return real_chmod(path, mode, *args, **kwargs)

        os.chmod = _fail_chmod
    elif fail_op == "mkdtemp":
        real_mkdtemp = tempfile.mkdtemp

        def _fail_stage_mkdtemp(*args, **kwargs):
            prefix = kwargs.get("prefix", "")
            if isinstance(prefix, str) and prefix.startswith(".kimng-stage."):
                raise OSError(13, "injected staging mkdtemp failure")
            return real_mkdtemp(*args, **kwargs)

        tempfile.mkdtemp = _fail_stage_mkdtemp

    if os.environ.get("KIMNG_TEST_CANCEL_AFTER_ENCODE") == "1":
        real_encode = kim_compress_core.encode_compression_image

        def _encode_then_cancel(*args, **kwargs):
            real_encode(*args, **kwargs)
            raise kim_process.ProcessCancelled("Image processing cancelled")

        kim_compress_core.encode_compression_image = _encode_then_cancel


class CompressionTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Workspace()
        self.addCleanup(self.workspace.close)
        self.source = self.workspace.jpeg('input/photo 雪.jpg')
        self.workspace.env['KIM_POLICY'] = 'create'
        self.workspace.env['PYTHONPATH'] = str(self.workspace.control)
        (self.workspace.control / 'sitecustomize.py').write_text(
            inspect.getsource(_install_compression_test_seam)
            + "\n_install_compression_test_seam()\n"
        )

    def dispatch(self, quality='75', *sources):
        return self.workspace.python_action("kim_compress.py", quality, self.source.parent, *(sources or (self.source,)))

    def assert_clean(self):
        self.assertFalse(list(self.workspace.root.rglob('.kimng-stage.*')))
        self.assertFalse(list(self.workspace.root.rglob('.kimng-publish.lock')))
        self.assertEqual(list((self.workspace.control / 'tmp').iterdir()), [])

    def test_real_create_is_staged_and_fully_decodable(self):
        before = self.workspace.observe(self.source)
        self.workspace.use_real_compression()
        result = self.dispatch()
        output = self.source.with_name('photo 雪_compressed.jpg')
        self.assertEqual(result.returncode, 0, result.stderr)
        decoded = subprocess.run([shutil.which('identify'), '-regard-warnings', '+ping',
                                  '-format', '%m %w %h', '-'], input=output.read_bytes(), capture_output=True)
        self.assertEqual(decoded.returncode, 0, decoded.stderr)
        self.assertEqual(decoded.stdout, b'JPEG 3 2')
        call = next(c for c in result.calls if c['tool'] == 'magick')
        stage = Path(call['argv'][-1].removeprefix('JPEG:'))
        self.assertNotEqual(stage, output)
        self.assertEqual(stage.parent.parent, output.parent)
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assert_clean()

    def test_quality_08_is_decimal_eight(self):
        self.workspace.use_real_compression()
        result = self.dispatch('08')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.source.with_name('photo 雪_compressed.jpg').exists())
        call = next(c for c in result.calls if c['tool'] == 'magick')
        self.assertEqual(call['argv'][call['argv'].index('-quality') + 1], '8')
        self.assert_clean()

    def test_png_content_named_jpg_keeps_actual_format(self):
        self.source.write_bytes(self.workspace.png('.control/reference.png').read_bytes())
        before = self.workspace.observe(self.source)
        (self.workspace.bin/'magick').unlink(); (self.workspace.bin/'magick').symlink_to(shutil.which('magick'))
        result = self.dispatch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.workspace.observe(self.source), before)
        output = self.source.with_name('photo 雪_compressed.jpg')
        self.assertEqual(subprocess.check_output([shutil.which('identify'), '-format', '%m', str(output)]), b'PNG')
        self.assert_clean()

    def test_wrong_jpeg_dimensions_are_rejected(self):
        fixture = self.workspace.path('.control/small.jpg')
        subprocess.run([shutil.which('magick'), '-size', '1x1', 'xc:red', str(fixture)], check=True)
        self.workspace.respond('magick', output_base64=base64.b64encode(fixture.read_bytes()).decode())
        result = self.dispatch()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.source.with_name('photo 雪_compressed.jpg').exists())
        self.assertIn('Files failed: 1', result.stderr)
        self.assert_clean()

    def test_real_orientation_and_icc_are_preserved(self):
        # Compact Rec2020 micro ICC fixture; its embedded copyright is CC0.
        profile = base64.b64decode('AAABzGxjbXMCEAAAbW50clJHQiBYWVogB+IAAwAUAAkADgAdYWNzcE1TRlQAAAAAc2F3c2N0cmwAAAAAAAAAAAAAAAAAAPbWAAEAAAAA0y1oYW5kF8tE0Q3K4ckDPiCFSmdOqQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAJZGVzYwAAAPAAAABfY3BydAAAAQwAAAAMd3RwdAAAARgAAAAUclhZWgAAASwAAAAUZ1hZWgAAAUAAAAAUYlhZWgAAAVQAAAAUclRSQwAAAWgAAABkZ1RSQwAAAWgAAABkYlRSQwAAAWgAAABkZGVzYwAAAAAAAAAFdTIwMgAAAAAAAAAAAAAAAHRleHQAAAAAQ0MwAFhZWiAAAAAAAADzUQABAAAAARbMWFlaIAAAAAAAAKxpAABHcP///4FYWVogAAAAAAAAKmoAAKzjAAAHrVhZWiAAAAAAAAAgAwAAC60AAMv/Y3VydgAAAAAAAAAsAAABUwKlA/gFTgbWCJgKjwzDDzER3BTDF+gbTB7wItUm+itiMAw0+jorP6JFXUtfUadYN18NZixtlHVFfT+FhI4Tlu6gE6mGs0S9T8eo0k7dQuiG9Bb//w==')
        exif = (b'Exif\0\0II*\0\x08\0\0\0' + struct.pack('<H', 1)
                + struct.pack('<HHI', 0x112, 3, 1) + struct.pack('<H', 6) + b'\0\0' + struct.pack('<I', 0))
        def segment(marker, data):
            return b'\xff' + bytes([marker]) + struct.pack('>H', len(data) + 2) + data
        self.source.write_bytes(self.source.read_bytes()[:2] + segment(0xe1, exif)
                                + segment(0xe2, b'ICC_PROFILE\0\x01\x01' + profile)
                                + self.source.read_bytes()[2:])
        self.workspace.use_real_compression()
        result = self.dispatch('100')
        self.assertEqual(result.returncode, 0, result.stderr)
        output = self.source.with_name('photo 雪_compressed.jpg')
        info = subprocess.run([shutil.which('identify'), '-format', '%[orientation] %[profiles] %w %h', str(output)],
                              capture_output=True, text=True, check=True).stdout
        self.assertEqual(info, 'RightTop exif,icc 3 2')
        profile_out = subprocess.run([shutil.which('magick'), str(output), 'ICC:-'], capture_output=True, check=True).stdout
        self.assertEqual(profile_out, profile)
        def displayed(path):
            return subprocess.run([shutil.which('magick'), str(path), '-auto-orient', '-depth', '8', 'RGB:-'],
                                  capture_output=True, check=True).stdout
        original_pixels, output_pixels = displayed(self.source), displayed(output)
        self.assertEqual(len(original_pixels), len(output_pixels))
        self.assertLess(sum(abs(a-b) for a,b in zip(original_pixels, output_pixels)) / len(original_pixels), 8)
        self.assert_clean()

    def test_cancel_after_production_preserves_original(self):
        before = self.workspace.observe(self.source)
        self.workspace.env['KIM_POLICY'] = 'create'
        self.workspace.env['KIMNG_TEST_CANCEL_AFTER_ENCODE'] = '1'
        self.workspace.respond('magick', output_base64=base64.b64encode(self.source.read_bytes()).decode())
        result = self.dispatch()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assertFalse(self.source.with_name('photo 雪_compressed.jpg').exists())
        # Ordinary cancellation returns directly without an extra completion dialog.
        self.assertNotIn('Compression cancelled.', result.stderr)
        self.assert_clean()

    def test_create_keeps_source_mode_but_has_new_mtime(self):
        self.source.chmod(0o640)
        os.utime(self.source, (1_600_000_000, 1_600_000_000))
        before = self.workspace.observe(self.source)
        self.workspace.use_real_compression()
        result = self.dispatch()
        self.assertEqual(result.returncode, 0, result.stderr)
        output = self.source.with_name('photo 雪_compressed.jpg')
        self.assertEqual(output.stat().st_mode & 0o777, 0o640)
        self.assertNotEqual(output.stat().st_mtime_ns, before.mtime_ns)
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assert_clean()

    def test_overwrite_policy_is_temporarily_rejected_and_preserves_original(self):
        self.workspace.env['KIM_POLICY'] = 'overwrite'
        self.source.chmod(0o640)
        os.utime(self.source, (1_600_000_000, 1_600_000_000))
        before = self.workspace.observe(self.source)
        self.workspace.use_real_compression()
        result = self.dispatch('100')
        self.assertNotEqual(result.returncode, 0)
        # Rejected review authorization must not publish.
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assertFalse(any(c['tool'] == 'magick' for c in result.calls))
        self.assertFalse(self.source.with_name('photo 雪_compressed.jpg').exists())
        self.assert_clean()

    def test_prefix_suffix_collisions_and_duplicate_basename_batch(self):
        second = self.workspace.jpeg('other/photo 雪.jpg')
        destination = self.workspace.path('exports')
        destination.mkdir()
        occupied = destination / 'compressed_photo 雪.jpg'
        occupied.symlink_to('missing')
        before = {p: self.workspace.observe(p) for p in (self.source, second, occupied)}
        self.workspace.env['KIM_NAME_AFFIX_POSITION'] = 'prefix'
        self.workspace.use_real_compression()
        result = self.workspace.python_action("kim_compress.py", '75', destination, self.source, second)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(result.outputs), {'exports/compressed_photo 雪_1.jpg', 'exports/compressed_photo 雪_2.jpg'})
        for p, state in before.items():
            self.assertEqual(self.workspace.observe(p), state)
        self.assert_clean()

    def test_jpeg_content_with_different_extension_still_encodes_jpeg(self):
        source = self.workspace.jpeg('input/space 雪.png')
        self.workspace.use_real_compression()
        result = self.dispatch('75', source)
        output = source.with_name('space 雪_compressed.png')
        self.assertEqual(result.returncode, 0, result.stderr)
        decoded = subprocess.run([shutil.which('identify'), '-regard-warnings', '+ping',
                                  '-format', '%m', '-'], input=output.read_bytes(), capture_output=True)
        self.assertEqual(decoded.returncode, 0, decoded.stderr)
        self.assertEqual(decoded.stdout, b'JPEG')
        self.assert_clean()

    def test_explicit_baseline_jpeg_disables_progressive_scan(self):
        self.workspace.use_real_compression()
        result = self.workspace.python_action("kim_compress.py", '--quality', '85', '--jpeg-baseline', '--', str(self.source))
        self.assertEqual(0, result.returncode, result.stderr)
        output = self.source.with_name('photo 雪_compressed.jpg')
        verbose = subprocess.run([shutil.which('identify'), '-verbose', str(output)],
                                 check=True, capture_output=True, text=True).stdout
        self.assertRegex(verbose, r'Interlace:\s+None')

    def test_progressive_jpeg_option_remains_decodable(self):
        self.workspace.use_real_compression()
        result = self.workspace.python_action("kim_compress.py", '--quality', '85', '--jpeg-progressive', '--', str(self.source))
        self.assertEqual(0, result.returncode, result.stderr)
        output = self.source.with_name('photo 雪_compressed.jpg')
        verbose = subprocess.run([shutil.which('identify'), '-verbose', str(output)],
                                 check=True, capture_output=True, text=True).stdout
        self.assertRegex(verbose, r'Interlace:\s+(JPEG|Plane)')
        self.assertEqual(0, subprocess.run([shutil.which('identify'), str(output)],
                                            capture_output=True).returncode)

    def test_custom_quality_dialog_exposes_scan_and_huffman_optimization_choices(self):
        exiftool = shutil.which('exiftool')
        if exiftool is None:
            self.skipTest('ExifTool is required for Compress settings inspection')
        (self.workspace.bin / 'exiftool').unlink()
        (self.workspace.bin / 'exiftool').symlink_to(exiftool)
        self.workspace.use_real_compression()
        self.workspace.env['KIMNG_TEST_DRIVE_ACTION_DIALOG'] = '1'
        result = self.workspace.python_action("kim_compress.py", '--custom', '--', str(self.source))
        self.assertEqual(0, result.returncode, result.stderr)
        output = self.source.with_name('photo 雪_compressed.jpg')
        self.assertTrue(output.is_file())
        encoders = [c['argv'] for c in result.calls if c['tool'] == 'magick']
        self.assertEqual(len(encoders), 1)
        self.assertIn('Plane', encoders[0])
        self.assertIn('jpeg:optimize-coding=true', encoders[0])

    def test_newly_occupied_destination_is_never_deleted(self):
        self.workspace.respond('magick', output_base64=base64.b64encode(self.source.read_bytes()).decode(),
                               writes={'input/photo 雪_compressed.jpg': 'other invocation'})
        result = self.dispatch()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.source.with_name('photo 雪_compressed.jpg').read_bytes(), b'other invocation')
        self.assertIn('Files failed: 1', result.stderr)
        self.assert_clean()

    def test_jpeg_huffman_optimization_option_reaches_real_encoder(self):
        source = self.workspace.jpeg("input/optimized.jpg")
        self.workspace.env["KIM_POLICY"] = "create"
        self.workspace.use_real_compression()
        result = self.workspace.python_action("kim_compress.py", "--quality", "82", "--jpeg-optimize", "--", source)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(any(call["tool"] == "magick" and "jpeg:optimize-coding=true" in call["argv"]
                            for call in result.calls))
        output = source.with_name("optimized_compressed.jpg")
        self.assertEqual(0, subprocess.run([shutil.which("identify"), "-regard-warnings", str(output)],
                                           capture_output=True).returncode)
        self.assert_clean()

    def test_cancel_before_prompt_prevents_production(self):
        self.workspace.env.pop('KIM_POLICY')
        self.workspace.env['KIMNG_TEST_REVIEW_ACTION'] = 'cancel'
        result = self.dispatch()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(c['tool'] == 'magick' for c in result.calls))
        self.assert_clean()

    def test_batch_continues_after_failed_item(self):
        second = self.workspace.jpeg('input/second 雪.jpg')
        before = {p: self.workspace.observe(p) for p in (self.source, second)}
        self.workspace.sequence('magick', [{'status': 23},
            {'output_base64': base64.b64encode(second.read_bytes()).decode()}])
        result = self.dispatch('75', self.source, second)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(set(result.outputs), {'input/second 雪_compressed.jpg'})
        self.assertIn('Files failed: 1', result.stderr)
        self.assertIn('Files successfully processed: 1', result.stderr)
        for p, state in before.items():
            self.assertEqual(self.workspace.observe(p), state)
        self.assert_clean()


def quality_case(quality, accepted):
    def test(self):
        self.workspace.use_real_compression()
        before = self.workspace.observe(self.source)
        result = self.dispatch(quality)
        self.assertEqual(result.returncode == 0, accepted, result.stderr)
        self.assertEqual(self.source.with_name('photo 雪_compressed.jpg').exists(), accepted)
        self.assertEqual(self.workspace.observe(self.source), before)
        self.assertEqual(any(c['tool'] == 'magick' for c in result.calls), accepted)
        self.assert_clean()
    return test


for _quality, _accepted in (('1', True), ('100', True), ('0', False), ('101', False),
                             ('-1', False), ('1.5', False), ('abc', False), ('999999999999999999999', False)):
    setattr(CompressionTests, 'test_quality_' + _quality.replace('.', '_').replace('-', 'minus'),
            quality_case(_quality, _accepted))


def failure_case(mode, scenario):
    def test(self):
        w = self.workspace
        w.env['KIM_POLICY'] = mode
        output = self.source if mode == 'overwrite' else self.source.with_name('photo 雪_compressed.jpg')
        sentinel = w.jpeg('retained.jpg')
        if scenario == 'source_symlink':
            self.source.unlink()
            self.source.symlink_to('../retained.jpg')
        before = {p: w.observe(p) for p in (self.source, sentinel, output)}
        payload = sentinel.read_bytes()
        response = {'output_base64': base64.b64encode(payload).decode()}
        if scenario == 'before':
            response = {'status': 23}
        elif scenario == 'partial':
            response = {'status': 23, 'output_base64': base64.b64encode(b'partial bytes').decode()}
        elif scenario in ('empty', 'invalid', 'truncated', 'wrong_encoding'):
            data = {'empty': b'', 'invalid': b'garbage', 'truncated': payload[:-25],
                    'wrong_encoding': w.png('.control/wrong.png').read_bytes()}[scenario]
            response = {'output_base64': base64.b64encode(data).decode()}
        elif scenario == 'publication':
            w.env['KIMNG_TEST_FAIL_OP'] = 'replace' if mode == 'overwrite' else 'link'
        elif scenario == 'encoder':
            response = {'status': 127, 'stderr': 'encoder unavailable\n'}
        elif scenario == 'metadata':
            w.env['KIMNG_TEST_FAIL_OP'] = 'chmod'
        elif scenario == 'cancel':
            w.env['KIMNG_TEST_CANCEL_AFTER_ENCODE'] = '1'
        elif scenario == 'staging':
            w.env['KIMNG_TEST_FAIL_OP'] = 'mkdtemp'
        w.respond('magick', **response)
        result = self.dispatch()
        self.assertNotEqual(result.returncode, 0)
        for p, state in before.items():
            self.assertEqual(w.observe(p), state)
        if scenario == 'source_symlink':
            # Rejected before execution at plan verification.
            self.assertFalse(any(c['tool'] == 'magick' for c in result.calls))
        elif scenario == 'cancel':
            # Ordinary cancellation preserves originals and returns without a result dialog.
            self.assertNotIn('Compression cancelled.', result.stderr)
        else:
            self.assertIn('Files failed: 1', result.stderr)
        self.assertFalse(any(c['tool'] == 'cp' for c in result.calls))
        self.assert_clean()
    return test


for _scenario in ('before', 'partial', 'empty', 'invalid', 'truncated', 'wrong_encoding',
                  'publication', 'encoder', 'metadata', 'cancel', 'staging'):
    setattr(CompressionTests, 'test_create_preservation_on_' + _scenario,
            failure_case('create', _scenario))
setattr(CompressionTests, 'test_create_source_symlink_is_preserved', failure_case('create', 'source_symlink'))


if __name__ == '__main__':
    unittest.main()
