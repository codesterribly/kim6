"""Real encodes and protected source reads for mandatory Compress previews."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from kim_process import inspection_context, open_inspection_fd
import kim_process as _shared_identity


def source_signature(path):
    stat = path.stat()
    with os.fdopen(open_inspection_fd(path), 'rb') as stream:
        return (hashlib.file_digest(stream, 'sha256').hexdigest(), stat.st_size,
                stat.st_atime_ns, stat.st_mtime_ns, stat.st_ctime_ns)


class CompressionPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.magick = shutil.which('magick')
        self.assertTrue(self.magick)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cache = self.root / 'cache'

    def fixture(self, coder):
        source = self.root / ('source.' + coder.lower())
        subprocess.run([self.magick, '-seed', '37', '-size', '110x85', 'plasma:fractal',
                        str(source)], capture_output=True, check=True, timeout=10)
        os.utime(source, ns=(1_600_000_000_000_000_000, source.stat().st_mtime_ns))
        return source

    def test_four_formats_match_actual_selected_encode_and_keep_source_identity(self):
        from kim_photo_selection import read_thumbnail
        from kim_compress_preview import PREVIEW_SIZE
        from kim_compress_preview import PreviewCache
        from kim_compress_artifact import CompressionOptions
        from kim_process import source_token

        options = CompressionOptions(23, 31, 43, 2, 'None', True)
        commands = {
            'JPEG': ['-interlace', 'None', '-quality', '23', '-define', 'jpeg:optimize-coding=true'],
            'PNG': ['-define', 'png:compression-level=2'],
            'WEBP': ['-quality', '31'],
            'AVIF': ['-quality', '43'],
        }
        cache = PreviewCache(self.cache)
        for coder, flags in commands.items():
            with self.subTest(coder=coder):
                source = self.fixture(coder)
                expected = self.root / ('expected.' + coder.lower())
                subprocess.run([self.magick, '--', str(source), '+profile', '!{icc,exif}', '+set',
                                'comment', *flags, f'{coder}:{expected}'], capture_output=True,
                               check=True, timeout=10)
                before = source_signature(source)
                original, planned = cache.pair(source, source_token(source.stat()), options)
                self.assertEqual(QImage(original), read_thumbnail(source, PREVIEW_SIZE, allow_upscale=False)[0])
                self.assertEqual(QImage(planned), QImage(expected))
                self.assertEqual(source_signature(source), before)
                self.assertEqual(set(self.cache.glob('render-*')), set())
                if coder == 'JPEG':
                    self.assertNotEqual(QImage(planned), QImage(original))
                    with inspection_context(cancelled=lambda: True), self.assertRaises(ValueError):
                        cache.pair(source, source_token(source.stat()), options)
                    self.assertEqual((original, planned), cache.pair(source, source_token(source.stat()), options))

    def test_original_thumbnail_reused_across_encoder_settings(self):
        from dataclasses import replace
        import kim_compress_preview as preview
        import kim_compress_artifact as artifact

        source = self.fixture('JPEG')
        before = source_signature(source)
        expected = _shared_identity.source_token(source.stat())

        options = artifact.CompressionOptions(
            23, 31, 43, 2, 'None', True
        )

        display = preview._display_thumbnail
        ready = []

        with patch.object(
            preview, '_display_thumbnail', wraps=display
        ) as render:
            first, first_size = preview.PreviewCache(
                self.cache
            ).pair_info(source, expected, options)

            second, second_size = preview.PreviewCache(
                self.cache
            ).pair_info(
                source, expected,
                replace(options, jpeg_quality=87),
                original_ready=ready.append,
            )

            original_calls = [
                call for call in render.call_args_list
                if Path(call.args[0]) == source
            ]

            self.assertEqual(len(original_calls), 1)
            self.assertEqual(render.call_count, 3)

        self.assertEqual(first[0], second[0])
        self.assertNotEqual(first[1], second[1])
        self.assertNotEqual(first_size, second_size)
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0], QImage(first[0]))
        self.assertEqual(
            len(list(self.cache.glob('*-original.png'))), 1
        )
        self.assertEqual(
            len(list(self.cache.glob('*-planned.png'))), 2
        )
        self.assertEqual(
            preview.PreviewCache(self.cache).total,
            sum(p.stat().st_size for p in self.cache.iterdir())
        )
        self.assertEqual(source_signature(source), before)

    def test_optional_encoded_artifact_retention(self):
        import hashlib
        import json
        import kim_compress_preview as preview
        import kim_compress_artifact as artifact

        source = self.fixture('JPEG')
        before = source_signature(source)
        expected = _shared_identity.source_token(source.stat())
        options = artifact.CompressionOptions(
            85, 75, 60, 6, 'Plane', True
        )

        artifacts = self.cache.parent / 'artifacts'

        cache = preview.PreviewCache(
            self.cache,
            artifact_directory=artifacts,
        )

        paths, measured = cache.pair_info(
            source, expected, options
        )

        key = artifact.artifact_key(
            source, expected, options
        , 'JPEG')

        entry = artifacts / key
        encoded = entry / 'encoded'

        manifest = json.loads(
            (entry / 'manifest.json').read_text()
        )

        self.assertEqual(manifest['version'], 2)
        self.assertEqual(manifest['key'], key)
        self.assertEqual(manifest['length'], measured)
        self.assertEqual(encoded.stat().st_size, measured)
        self.assertEqual(
            manifest['sha256'],
            hashlib.sha256(encoded.read_bytes()).hexdigest(),
        )

        self.assertTrue(
            all(Path(path).is_file() for path in paths)
        )

        self.assertEqual(
            cache.total,
            sum(p.stat().st_size for p in self.cache.iterdir())
        )

        self.assertEqual(
            cache.artifacts.usage(),
            sum(p.stat().st_size for p in entry.iterdir())
        )

        with patch.object(
            preview, '_render',
            side_effect=AssertionError('Unexpected encode')
        ):
            self.assertEqual(
                (paths, measured),
                cache.pair_info(source, expected, options)
            )

        self.assertEqual(source_signature(source), before)

    def test_artifact_budget_does_not_block_preview(self):
        import kim_compress_preview as preview
        import kim_compress_artifact as artifact

        source = self.fixture('JPEG')
        before = source_signature(source)
        expected = _shared_identity.source_token(source.stat())
        options = artifact.CompressionOptions(
            85, 75, 60, 6, 'Plane', True
        )

        artifacts = self.cache.parent / 'artifacts'

        import kim_compress_artifact as artifact
        with patch.object(artifact, 'MAX_ARTIFACT_CACHE', 1):
            cache = preview.PreviewCache(
                self.cache,
                artifact_directory=artifacts,
            )

            paths, measured = cache.pair_info(
                source, expected, options
            )

        self.assertGreater(measured, 0)
        self.assertTrue(
            all(Path(path).is_file() for path in paths)
        )
        self.assertEqual(list(artifacts.iterdir()), [])
        self.assertEqual(source_signature(source), before)

    def test_artifact_storage_failure_does_not_block_preview(self):
        import kim_compress_preview as preview
        import kim_compress_artifact as artifact

        source = self.fixture('JPEG')
        before = source_signature(source)
        expected = _shared_identity.source_token(source.stat())
        options = artifact.CompressionOptions(
            85, 75, 60, 6, 'Plane', True
        )

        artifacts = self.cache.parent / 'artifacts'

        with patch.object(
            preview.ArtifactCache, 'retain',
            side_effect=OSError('Injected storage failure')
        ):
            paths, measured = preview.PreviewCache(
                self.cache,
                artifact_directory=artifacts,
            ).pair_info(source, expected, options)

        self.assertGreater(measured, 0)
        self.assertTrue(
            all(Path(path).is_file() for path in paths)
        )
        self.assertEqual(list(artifacts.iterdir()), [])
        self.assertEqual(source_signature(source), before)

    def test_verified_artifact_staging_and_settings_isolation(self):
        from dataclasses import replace
        import kim_compress_preview as preview
        import kim_compress_artifact as artifact

        image = self.fixture('JPEG')
        before = source_signature(image)
        expected = _shared_identity.source_token(image.stat())
        options = artifact.CompressionOptions(
            85, 75, 60, 6, 'Plane', True
        )

        artifacts = self.cache.parent / 'artifacts'
        staging = self.cache.parent / 'staging'
        staging.mkdir(mode=0o700)

        cache = preview.PreviewCache(
            self.cache, artifact_directory=artifacts
        )

        _, measured = cache.pair_info(
            image, expected, options
        )

        key = artifact.artifact_key(image, expected, options, 'JPEG')
        encoded = artifacts / key / 'encoded'
        output = staging / 'output.jpg'

        self.assertTrue(cache.artifacts.stage(
            image, expected, options, output
        , coder='JPEG'))

        self.assertEqual(output.stat().st_size, measured)
        self.assertEqual(output.read_bytes(), encoded.read_bytes())

        other = staging / 'other.jpg'

        self.assertFalse(cache.artifacts.stage(
            image, expected,
            replace(options, jpeg_quality=45),
            other,
         coder='JPEG'))

        self.assertFalse(other.exists())

        with self.assertRaises(FileExistsError):
            cache.artifacts.stage(
                image, expected, options, output
            , coder='JPEG')

        self.assertEqual(output.read_bytes(), encoded.read_bytes())
        self.assertEqual(source_signature(image), before)

    def test_corrupt_artifact_cannot_be_staged(self):
        import kim_compress_preview as preview
        import kim_compress_artifact as artifact

        image = self.fixture('JPEG')
        before = source_signature(image)
        expected = _shared_identity.source_token(image.stat())
        options = artifact.CompressionOptions(
            85, 75, 60, 6, 'Plane', True
        )

        artifacts = self.cache.parent / 'artifacts'
        staging = self.cache.parent / 'staging'
        staging.mkdir(mode=0o700)

        cache = preview.PreviewCache(
            self.cache, artifact_directory=artifacts
        )

        cache.pair_info(image, expected, options)

        key = artifact.artifact_key(image, expected, options, 'JPEG')
        encoded = artifacts / key / 'encoded'

        data = bytearray(encoded.read_bytes())
        data[len(data) // 2] ^= 1
        encoded.write_bytes(data)

        output = staging / 'output.jpg'

        with self.assertRaisesRegex(
            ValueError, 'checksum mismatch'
        ):
            cache.artifacts.stage(
                image, expected, options, output
            , coder='JPEG')

        self.assertFalse(output.exists())
        self.assertEqual(source_signature(image), before)

    def test_changed_source_cannot_reuse_artifact(self):
        import kim_compress_preview as preview
        import kim_compress_artifact as artifact

        image = self.fixture('JPEG')
        expected = _shared_identity.source_token(image.stat())
        options = artifact.CompressionOptions(
            85, 75, 60, 6, 'Plane', True
        )

        artifacts = self.cache.parent / 'artifacts'
        staging = self.cache.parent / 'staging'
        staging.mkdir(mode=0o700)

        cache = preview.PreviewCache(
            self.cache, artifact_directory=artifacts
        )

        cache.pair_info(image, expected, options)

        with image.open('ab') as stream:
            stream.write(b'changed')

        output = staging / 'output.jpg'

        with self.assertRaisesRegex(
            ValueError, 'Source changed'
        ):
            cache.artifacts.stage(
                image, expected, options, output
            , coder='JPEG')

        self.assertFalse(output.exists())

    def test_cancelled_artifact_copy_removes_stage(self):
        import kim_compress_preview as preview
        import kim_compress_artifact as artifact
        from kim_process import inspection_context, ProcessError

        image = self.fixture('JPEG')
        before = source_signature(image)
        expected = _shared_identity.source_token(image.stat())
        options = artifact.CompressionOptions(
            85, 75, 60, 6, 'Plane', True
        )

        artifacts = self.cache.parent / 'artifacts'
        staging = self.cache.parent / 'staging'
        staging.mkdir(mode=0o700)

        cache = preview.PreviewCache(
            self.cache, artifact_directory=artifacts
        )

        cache.pair_info(image, expected, options)

        output = staging / 'output.jpg'

        with inspection_context(
            cancelled=lambda: output.exists()
        ):
            with self.assertRaises(ProcessError):
                cache.artifacts.stage(
                    image, expected, options, output
                , coder='JPEG')

        self.assertFalse(output.exists())
        self.assertEqual(source_signature(image), before)

    def test_missing_and_malformed_artifact_manifest(self):
        import kim_compress_preview as preview
        import kim_compress_artifact as artifact

        image = self.fixture('JPEG')
        before = source_signature(image)
        expected = _shared_identity.source_token(image.stat())
        options = artifact.CompressionOptions(
            85, 75, 60, 6, 'Plane', True
        )

        artifacts = self.cache.parent / 'artifacts'
        staging = self.cache.parent / 'staging'
        staging.mkdir(mode=0o700)

        cache = preview.PreviewCache(
            self.cache, artifact_directory=artifacts
        )

        output = staging / 'output.jpg'

        self.assertFalse(cache.artifacts.stage(
            image, expected, options, output
        , coder='JPEG'))

        cache.pair_info(image, expected, options)

        key = artifact.artifact_key(image, expected, options, 'JPEG')
        manifest = artifacts / key / 'manifest.json'

        manifest.write_text('invalid json')

        with self.assertRaises(ValueError):
            cache.artifacts.stage(
                image, expected, options, output
            , coder='JPEG')

        self.assertFalse(output.exists())

        manifest.unlink()

        with self.assertRaises(OSError):
            cache.artifacts.stage(
                image, expected, options, output
            , coder='JPEG')

        self.assertFalse(output.exists())
        self.assertEqual(source_signature(image), before)

    def test_artifact_module_does_not_import_qt(self):
        import sys

        code = """
import sys
import kim_compress_artifact

assert not any(
    name == 'PySide6' or name.startswith('PySide6.')
    for name in sys.modules
)

assert 'kim_compress_preview' not in sys.modules
assert 'kim_photo_selection' not in sys.modules

print('Headless dependency boundary: PASS')
"""

        result = subprocess.run(
            [sys.executable, '-B', '-c', code],
            capture_output=True,
            text=True,
            timeout=10,
        )

        self.assertEqual(
            result.returncode, 0, result.stderr
        )

        self.assertIn(
            'Headless dependency boundary: PASS',
            result.stdout,
        )

    def test_stale_source_and_cancel_cannot_use_or_publish_a_preview(self):
        from kim_compress_preview import PreviewCache
        from kim_compress_artifact import CompressionOptions
        from kim_process import source_token

        options = CompressionOptions(23, 31, 43, 2, 'None', True)
        cache = PreviewCache(self.cache)
        source = self.fixture('PNG')
        expected = source_token(source.stat())
        with inspection_context(cancelled=lambda: True), self.assertRaises(ValueError):
            cache.pair(source, expected, options)
        self.assertEqual(list(self.cache.glob('render-*')), [])
        cache.pair(source, expected, options)
        source.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            cache.pair(source, expected, options)
        self.assertEqual(list(self.cache.glob('render-*')), [])

    def test_active_encoder_is_reaped_and_private_scratch_is_removed(self):
        from kim_compress_preview import PreviewCache
        from kim_compress_artifact import CompressionOptions
        from kim_process import source_token

        options = CompressionOptions(23, 31, 43, 2, 'None', False)
        cache = PreviewCache(self.cache)
        source = self.fixture('JPEG')
        marker = self.root / 'encoder.pid'
        shim = self.root / 'magick'
        shim.write_text(
            '#!/usr/bin/python3\nimport os, time\nfrom pathlib import Path\n'
            f'Path({str(marker)!r}).write_text(str(os.getpid()))\n'
            'time.sleep(60)\n'
        )
        shim.chmod(0o755)
        before = source_signature(source)
        start = time.monotonic()
        with patch.dict(os.environ, PATH=f'{self.root}:{os.environ["PATH"]}'):
            with inspection_context(cancelled=marker.exists), self.assertRaisesRegex(ValueError, 'cancelled'):
                cache.pair(source, source_token(source.stat()), options)
        self.assertLess(time.monotonic() - start, 5)
        with self.assertRaises(ProcessLookupError):
            os.kill(int(marker.read_text()), 0)
        self.assertEqual(list(self.cache.iterdir()), [])
        self.assertEqual(source_signature(source), before)

    def test_original_and_planned_keep_orientation_profile_and_alpha_for_display(self):
        from PySide6.QtGui import QColorSpace
        from kim_compress_preview import PreviewCache
        from kim_compress_artifact import CompressionOptions
        from kim_process import source_token

        options = CompressionOptions(31, 49, 51, 2, 'Plane', False)
        cache = PreviewCache(self.cache)
        photo = self.root / 'oriented.jpg'
        profile = self.root / 'p3.icc'
        profile.write_bytes(bytes(QColorSpace(QColorSpace.DisplayP3).iccProfile()))
        subprocess.run([self.magick, '-size', '96x72', 'gradient:darkred-blue',
                        '-profile', str(profile), str(photo)], capture_output=True,
                       check=True, timeout=10)
        subprocess.run(['exiftool', '-overwrite_original', '-Orientation#=6', str(photo)],
                       capture_output=True, check=True, timeout=10)
        before = source_signature(photo)
        for thumbnail in cache.pair(photo, source_token(photo.stat()), options):
            image = QImage(thumbnail)
            self.assertEqual((image.width(), image.height()), (72, 96))
            self.assertEqual(image.colorSpace(), QColorSpace(QColorSpace.SRgb))
        self.assertEqual(source_signature(photo), before)

        alpha = self.root / 'alpha.png'
        subprocess.run([self.magick, '-size', '76x56', 'xc:none', '-fill', '#33669988',
                        '-draw', 'rectangle 5,5 70,45', str(alpha)], capture_output=True,
                       check=True, timeout=10)
        before = source_signature(alpha)
        original, planned = map(QImage, cache.pair(alpha, source_token(alpha.stat()), options))
        self.assertEqual(original, planned)
        self.assertTrue(planned.hasAlphaChannel())
        self.assertEqual(planned.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(planned.pixelColor(15, 15).alpha(), 136)
        self.assertEqual(source_signature(alpha), before)


    def test_unrelated_format_settings_preserve_preview_and_artifact(self):
        from dataclasses import replace
        from unittest.mock import patch

        import kim_compress_preview as preview
        import kim_compress_artifact as artifact

        source = self.fixture('JPEG')
        before = source_signature(source)

        expected = _shared_identity.source_token(
            source.stat()
        )

        options = artifact.CompressionOptions(
            85, 75, 60, 6, 'Plane', True
        )

        changed_png = replace(
            options, png_level=9
        )

        changed_jpeg = replace(
            options, jpeg_quality=50
        )

        cache = preview.PreviewCache(
            self.cache,
            artifact_directory=self.cache.parent / 'artifacts',
        )

        with patch.object(
            preview,
            'check_compression_eligibility',
            wraps=preview.check_compression_eligibility,
        ) as inspect:
            with patch.object(
                preview,
                'encode_compression_image',
                wraps=preview.encode_compression_image,
            ) as encode:
                first = cache.pair_info(
                    source, expected, options
                )

                second = cache.pair_info(
                    source, expected, changed_png
                )

                self.assertEqual(first, second)
                self.assertEqual(encode.call_count, 1)

                third = cache.pair_info(
                    source, expected, changed_jpeg
                )

                self.assertNotEqual(first[0][1], third[0][1])
                self.assertEqual(encode.call_count, 2)

            self.assertEqual(inspect.call_count, 1)

        staging = self.cache.parent / 'staging'
        staging.mkdir(mode=0o700)

        first_output = staging / 'first.jpg'
        second_output = staging / 'second.jpg'

        self.assertTrue(
            cache.artifacts.stage(
                source,
                expected,
                options,
                first_output,
                coder='JPEG',
            )
        )

        self.assertTrue(
            cache.artifacts.stage(
                source,
                expected,
                changed_png,
                second_output,
                coder='JPEG',
            )
        )

        self.assertEqual(
            first_output.read_bytes(),
            second_output.read_bytes(),
        )

        self.assertEqual(
            artifact.artifact_key(
                source, expected, options, 'JPEG'
            ),
            artifact.artifact_key(
                source, expected, changed_png, 'JPEG'
            ),
        )

        self.assertNotEqual(
            artifact.artifact_key(
                source, expected, options, 'JPEG'
            ),
            artifact.artifact_key(
                source, expected, changed_jpeg, 'JPEG'
            ),
        )

        self.assertEqual(
            source_signature(source), before
        )


    def test_verified_settings_inspection_reused_by_preview(self):
        from unittest.mock import patch

        import kim_compress_preview as preview
        import kim_compress_artifact as artifact
        from kim_compress_core import (
            VerifiedCompressionSource,
            check_compression_eligibility,
        )

        source = self.fixture('JPEG')
        before = source_signature(source)

        expected = _shared_identity.source_token(
            source.stat()
        )

        coder, width, height = (
            check_compression_eligibility(
                source, expected
            )
        )

        record = VerifiedCompressionSource(
            str(source.absolute()),
            expected,
            coder,
            width,
            height,
        )

        cache = preview.PreviewCache(self.cache)

        cache.accept_verified_sources({
            record.source: record,
        })

        options = artifact.CompressionOptions(
            85, 75, 60, 6, 'Plane', True
        )

        with patch.object(
            preview,
            'check_compression_eligibility',
            side_effect=AssertionError(
                'Redundant eligibility inspection'
            ),
        ):
            paths, size = cache.pair_info(
                source, expected, options
            )

        self.assertGreater(size, 0)
        self.assertTrue(all(Path(p).is_file() for p in paths))

        self.assertEqual(
            source_signature(source), before
        )

        # A changed source must never qualify through
        # a previously accepted inspection record.
        source.write_bytes(
            source.read_bytes() + b'changed'
        )

        with self.assertRaises(ValueError):
            record.validate(source, expected)


class PreservationClassificationAndBindingTests(unittest.TestCase):
    """A04A-010 / UI10A-001/003/007: Compression review and plan binding."""

    def test_compression_review_records_distinguish_partial_and_preserve_warnings(self):
        from kim_preview import compression_review_records

        plan = {
            'entries': [
                {'source': '/tmp/a.jpg', 'target': '/tmp/a_c.jpg', 'status': 'change', 'note': 'JPEG', 'identity': (1, 2, 3, 4, 5)},
                {'source': '/tmp/b.jpg', 'target': '/tmp/b_c.jpg', 'status': 'change', 'note': 'JPEG', 'warnings': ['C2PA credentials removed'], 'identity': (1, 2, 3, 4, 6)},
                {'source': '/tmp/c.jpg', 'target': '', 'status': 'skip', 'note': 'Exists', 'identity': (1, 2, 3, 4, 7)},
                {'source': '/tmp/d.jpg', 'target': '', 'status': 'error', 'note': 'Corrupt', 'identity': (1, 2, 3, 4, 8)},
            ],
            'excluded_entries': [
                {'source': '/tmp/e.jpg', 'note': 'Unsupported', 'identity': (1, 2, 3, 4, 9)},
            ],
        }
        records = compression_review_records(plan)
        self.assertEqual([r[2] for r in records], ['Ready', 'Partial', 'Skipped', 'Blocked', 'Excluded'])
        self.assertIn('C2PA credentials removed', records[1][3])
        self.assertEqual(records[0][3], 'JPEG')

    def test_verify_plan_rejects_mismatched_preservation_class(self):
        from unittest.mock import patch
        from kim_plan_validation import verify_plan

        with patch('kim_plan_validation.verify_entry'):
            verify_plan({'entries': [{'source': '/tmp/a.jpg', 'preservation_class': 'Ready', 'warnings': []}]})
            verify_plan({'entries': [{'source': '/tmp/b.jpg', 'preservation_class': 'Partial', 'warnings': ['Loss']}]})

            for bad_entry in (
                {'source': '/tmp/c.jpg', 'preservation_class': 'Ready', 'warnings': ['Loss']},
                {'source': '/tmp/d.jpg', 'preservation_class': 'Partial', 'warnings': []},
            ):
                with self.subTest(entry=bad_entry):
                    with self.assertRaisesRegex(ValueError, 'preservation class'):
                        verify_plan({'entries': [bad_entry]})

    def test_classified_approval_plan_accepts_partial_entries(self):
        import tempfile
        from pathlib import Path
        from kim_preview import classified_approval_plan
        from kim_process import identity

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'photo.jpg'
            target = root / 'photo_out.jpg'
            src.write_bytes(b'src')
            stamp = identity(str(src))
            parent = src.parent.stat()
            dest = {'parent': [parent.st_dev, parent.st_ino], 'entry': None}
            plan = classified_approval_plan(
                'convert', 'create', {'format': 'png'},
                [(str(src), str(target), 'Partial', 'Disclosed warning')],
                {str(src): stamp},
                {str(src): dest},
            )
            self.assertEqual(len(plan['entries']), 1)
            self.assertEqual(plan['entries'][0]['target'], str(target))

    def test_convert_approval_plan_binds_immutable_preservation_digest(self):
        import copy
        import subprocess
        import tempfile
        from pathlib import Path
        import kim_image_encoding as enc
        import kim_preview as preview

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'sample.png'
            subprocess.run(['magick', '-size', '16x16', 'xc:#8040c0', str(src)], check=True, timeout=5)
            out = src.with_suffix('.exr')
            config = {'format': 'exr'}
            plan = preview.build_plan('convert', 'create', [str(src)], config, [str(out)])
            plan['entries'][0]['preservation_class'] = 'Partial'

            approved = preview.convert_approval_plan(plan)
            req = dict(
                operation='convert',
                policy='create',
                sources=[str(src)],
                config=copy.deepcopy(config),
                destination='',
                reviewed_targets={str(src): str(out)},
            )

            # Baseline passes and ValidatedImageApproval stays immutable post-freeze
            tok = enc.verify_image_approval_against_request(approved, req)
            self.assertTrue(tok.plan['entries'][0]['warnings'])

            scenarios = {
                'clear_warnings_and_set_Ready': lambda e: e.update(warnings=[], preservation_class='Ready'),
                'remove_preservation_class': lambda e: e.pop('preservation_class', None),
                'remove_both_fields': lambda e: (e.pop('preservation_class', None), e.pop('warnings', None)),
                'substitute_warnings_keep_Partial': lambda e: e.update(warnings=['Substituted warning'], preservation_class='Partial'),
            }
            for label, mutate in scenarios.items():
                with self.subTest(scenario=label):
                    tampered = copy.deepcopy(approved)
                    mutate(tampered['entries'][0])
                    with self.assertRaisesRegex(ValueError, 'preservation disclosures or classification changed'):
                        enc.verify_image_approval_against_request(tampered, req)


class CompressionSdrFallbackTests(unittest.TestCase):
    PIXEL_DIR = Path('/tmp/kimng-preservation-D4GzYR/Compress')

    def _base_jpeg(self):
        import subprocess
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'base.jpg'
            subprocess.run(
                ['magick', '-size', '16x16', 'xc:#4080c0', str(path)],
                check=True,
                timeout=5,
            )
            return path.read_bytes()

    @staticmethod
    def _insert_app(jpeg_bytes: bytes, marker: int, payload: bytes) -> bytes:
        seg = bytes([0xFF, marker]) + (len(payload) + 2).to_bytes(2, 'big') + payload
        return jpeg_bytes[:2] + seg + jpeg_bytes[2:]

    def test_sdr_fallback_rejects_samsung_seft(self):
        import kim_compress_core as kcc

        data = self._base_jpeg() + b'SEFT'
        self.assertIsNone(kcc._primary_jpeg_sdr_fallback(data, has_hdr=True, has_motion=False))

    def test_verify_sdr_fallback_rejects_trailing_and_stale_segments(self):
        import tempfile
        import kim_compress_core as kcc
        import kim_jpeg_gainmap as kjg

        base = self._base_jpeg()
        hdr = kjg.header(base)
        info = {'base_dimensions': [hdr.width, hdr.height]}

        cases = {
            'trailing_bytes': base + b'\x00\x01\x02\x03',
            'stale_extended_xmp': self._insert_app(base, 0xE1, kjg.EXTENDED_XMP + b'GUID' + b'x'),
            'stale_hdr_xmp': self._insert_app(base, 0xE1, kjg.XMP + b'<x hdrgm:Version="1.0"/>'),
            'stale_motion_xmp': self._insert_app(base, 0xE1, kjg.XMP + b'<x GCamera:MotionPhoto="1"/>'),
            'stale_iso': self._insert_app(base, 0xE2, kjg.ISO + b'\x00\x00'),
            'stale_mpf': self._insert_app(base, 0xE2, kjg.MPF + b'\x00\x00'),
            'stale_c2pa': self._insert_app(
                base,
                0xEB,
                b'JP\x00\x01\x00\x00\x00\x01' + (16).to_bytes(4, 'big') + b'jumb' + b'c2pa\x00\x00\x00\x00',
            ),
        }

        with tempfile.TemporaryDirectory() as tmp:
            for label, payload in cases.items():
                with self.subTest(case=label):
                    out = Path(tmp) / f'{label}.jpg'
                    out.write_bytes(payload)
                    with self.assertRaises(ValueError):
                        kcc._verify_sdr_fallback_output(out, info)

            with tempfile.TemporaryDirectory() as tmp2:
                # Reusing kim_recipe_image._restore_extended_jpeg_metadata preserves
                # descriptive XMP while stripping all stale HDR/Motion/ExtendedXMP tags.
                from kim_recipe_image import _restore_extended_jpeg_metadata

                xmp_mixed = (
                    b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
                    b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                    b'<rdf:Description rdf:about=""'
                    b' xmlns:dc="http://purl.org/dc/elements/1.1/"'
                    b' xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/"'
                    b' xmlns:xmpNote="http://ns.adobe.com/xmp/note/"'
                    b' xmlns:GCamera="http://ns.google.com/photos/1.0/camera/"'
                    b' hdrgm:Version="1.0"'
                    b' xmpNote:HasExtendedXMP="0123456789ABCDEF0123456789ABCDEF"'
                    b' GCamera:MotionPhoto="1"'
                    b' dc:title="Preserve Me">'
                    b'<dc:description><rdf:Alt><rdf:li xml:lang="x-default">'
                    b'Unrelated caption'
                    b'</rdf:li></rdf:Alt></dc:description>'
                    b'<dc:creator><rdf:Seq><rdf:li>Alice Photographer</rdf:li></rdf:Seq></dc:creator>'
                    b'</rdf:Description></rdf:RDF></x:xmpmeta>'
                )
                ext_body = (
                    b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
                    b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                    b'<rdf:Description rdf:about=""'
                    b' xmlns:GCamera="http://ns.google.com/photos/1.0/camera/"'
                    b' GCamera:MotionPhotoVersion="1"/>'
                    b'</rdf:RDF></x:xmpmeta>'
                )
                ext_xmp = (
                    kjg.EXTENDED_XMP
                    + b'0123456789ABCDEF0123456789ABCDEF'
                    + len(ext_body).to_bytes(4, 'big')
                    + (0).to_bytes(4, 'big')
                    + ext_body
                )
                meta_src = Path(tmp2) / 'mixed_src.jpg'
                meta_src.write_bytes(
                    self._insert_app(
                        self._insert_app(base, 0xE1, kjg.XMP + xmp_mixed),
                        0xE1,
                        ext_xmp,
                    )
                )
                cleaned_path = Path(tmp2) / 'cleaned.jpg'
                cleaned_path.write_bytes(base)
                _restore_extended_jpeg_metadata(meta_src, cleaned_path, ['-EXIF', '-XMP', '-IPTC'])
                kcc._verify_sdr_fallback_output(cleaned_path, info)
                cleaned_data = cleaned_path.read_bytes()
                self.assertIn(b'Preserve Me', cleaned_data)
                self.assertIn(b'Unrelated caption', cleaned_data)
                self.assertIn(b'Alice Photographer', cleaned_data)
                self.assertNotIn(b'MotionPhotoVersion', cleaned_data)
                self.assertNotIn(b'MotionPhoto', cleaned_data)
                self.assertNotIn(b'HasExtendedXMP', cleaned_data)
                self.assertNotIn(b'hdrgm:', cleaned_data)

    def test_verify_sdr_fallback_rejects_dimension_mismatch(self):
        import tempfile
        import kim_compress_core as kcc

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'mismatch.jpg'
            out.write_bytes(self._base_jpeg())
            with self.assertRaisesRegex(ValueError, 'dimensions differ'):
                kcc._verify_sdr_fallback_output(out, {'base_dimensions': [32, 32]})

    def test_pixel_fixtures_produce_partial_clean_sdr_outputs(self):
        import tempfile
        import kim_compress_artifact as kca
        import kim_compress_core as kcc
        import kim_jpeg_gainmap as kjg
        import kim_preview as kp

        fixtures = [
            (
                'PXL_20260610_161536620.MP.jpg',
                'HDR gain map, Motion Photo video, Extended XMP camera metadata, and C2PA Content Credentials',
            ),
            (
                'PXL_20261005_182513168.jpg',
                'HDR gain map, Extended XMP camera metadata, and C2PA Content Credentials',
            ),
        ]
        if not all((self.PIXEL_DIR / name).exists() for name, _ in fixtures):
            self.skipTest('Disposable Pixel fixtures not present')

        settings = ['80', '80', '80', '6', 'Plane', 'true']
        options = kca.CompressionOptions.from_args(*settings)
        with tempfile.TemporaryDirectory() as tmp:
            sources = [str(self.PIXEL_DIR / name) for name, _ in fixtures]
            before = {name: source_signature(self.PIXEL_DIR / name) for name, _ in fixtures}

            # Verify both direct planning and inspected_formats/inspected_auxiliary reuse path.
            for reused in (False, True):
                with self.subTest(reused_inspection=reused):
                    kwargs = {}
                    if reused:
                        kwargs['expected_identities'] = {
                            str(self.PIXEL_DIR / name): tuple(kp.identity(str(self.PIXEL_DIR / name))[:5])
                            for name, _ in fixtures
                        }
                        kwargs['inspected_formats'] = {
                            str(self.PIXEL_DIR / name): ('JPEG', 4080 if 'MP' in name else 3072, 3072 if 'MP' in name else 4080)
                            for name, _ in fixtures
                        }
                        kwargs['inspected_auxiliary'] = {
                            str(self.PIXEL_DIR / name): True for name, _ in fixtures
                        }
                    plan = kp.build_compression_plan(
                        'create', tmp, 'compressed', 'suffix', settings, sources, **kwargs
                    )
                    records = kp.compression_review_records(plan)
                    for (name, expected_phrase), entry, rec in zip(fixtures, plan['entries'], records):
                        self.assertEqual(entry['status'], 'change')
                        self.assertEqual(entry['preservation_class'], 'Partial')
                        self.assertEqual(rec[2], 'Partial')
                        self.assertIn(expected_phrase, entry['warnings'][0])
                        self.assertIn(expected_phrase, rec[3])

            # Encode and verify both outputs once.
            plan = kp.build_compression_plan(
                'create', tmp, 'compressed', 'suffix', settings, sources
            )
            for (name, _), entry in zip(fixtures, plan['entries']):
                src = self.PIXEL_DIR / name
                out = Path(entry['target'])
                token = tuple(entry['identity'][:5])
                kcc.encode_compression_image(src, token, 'JPEG', options, out)
                kcc.verify_compression_jpeg_preservation(src, token, out)
                out_data = out.read_bytes()
                end, segs = kjg.scan(out_data)
                self.assertEqual(end, len(out_data))
                self.assertFalse(
                    any(kcc._is_stale_sdr_fallback_segment(s, kjg.payload(out_data, s)) for s in segs)
                )
                self.assertTrue(
                    any(s.marker == 0xE1 and kjg.payload(out_data, s).startswith(b'Exif\x00\x00') for s in segs)
                )
                self.assertEqual(source_signature(src), before[name])


class PyWorker01RegressionTests(unittest.TestCase):
    def _ensure_qapp(self):
        from PySide6.QtWidgets import QApplication
        return QApplication.instance() or QApplication([])

    def test_source_headers_incremental_admission_cancel_pdf_and_isolation(self):
        import tempfile
        from unittest.mock import patch
        import kim_action_dialog as kad
        import kim_compress_core as kcc

        self._ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = []
            for i in range(25):
                p = root / f'img_{i:02d}.jpg'
                p.write_bytes(b'\xff\xd8\xff\xd9')
                files.append(str(p))

            pdf = root / 'doc.pdf'
            pdf.write_bytes(b'%PDF-1.4\n%%EOF\n')

            # 1. Active cancellation after progress item 1 skips unvisited tail.
            opened = [0]
            cancelled = [False]
            real_open = kcc.open_inspection_fd

            def counting_open(path):
                opened[0] += 1
                return real_open(path)

            worker = kad.SourceHeaders(files, None)

            def on_prog(idx, _total, _path, _rec, _prob):
                if idx >= 1:
                    cancelled[0] = True

            worker.compression_progress.connect(on_prog)
            with patch.object(worker, 'isInterruptionRequested', side_effect=lambda: cancelled[0]), \
                 patch.object(kcc, 'open_inspection_fd', side_effect=counting_open), \
                 patch.object(kcc, 'check_compression_eligibility', return_value=('JPEG', 64, 64)):
                worker.inspect_compression_sources()
            self.assertEqual(opened[0], 1)

            # 2. Ordering, PDF handling, source preservation, and per-file error isolation.
            mixed = [files[0], str(pdf), files[1], files[2]]
            before = {p: source_signature(Path(p)) for p in mixed}
            emitted = []
            worker2 = kad.SourceHeaders(mixed, None)
            worker2.compression_progress.connect(lambda idx, total, path, rec, prob: emitted.append(path))

            def fake_elig(p, *a, **kw):
                if str(p) == files[1]:
                    raise ValueError('Unsupported format')
                return ('JPEG', 64, 32)

            with patch.object(kcc, 'check_compression_eligibility', side_effect=fake_elig):
                worker2.inspect_compression_sources()

            self.assertIsNone(worker2.error)
            self.assertEqual(emitted, mixed)
            self.assertEqual(worker2.headers[str(pdf)], (None, None, 'PDF', None))
            self.assertEqual(worker2.headers[files[0]], (64, 32, 'JPEG', None))
            self.assertIn('Unsupported format', worker2.problems[files[1]])
            for p in mixed:
                self.assertEqual(source_signature(Path(p)), before[p])

            # 3. Duplicate physical identity rejected.
            dup = kad.SourceHeaders([files[0], files[0]], None)
            with patch.object(kcc, 'check_compression_eligibility', return_value=('JPEG', 64, 32)):
                dup.inspect_compression_sources()
            self.assertIsNotNone(dup.error)
            self.assertIn('more than once', dup.error)

    def test_geometry_plan_bounded_parallel_ordering_isolation_and_cancel(self):
        import subprocess
        import tempfile
        import threading
        import time
        from unittest.mock import patch
        import kim_action_dialog as kad
        import kim_image_encoding as kie
        from kim_process import review_inspection_worker_count

        self._ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = []
            headers = {}
            for i in range(12):
                p = root / f'ord_{i:02d}.jpg'
                subprocess.run(['magick', '-size', '64x32', 'xc:#336699', str(p)], check=True, timeout=5)
                files.append(str(p))
                headers[str(p)] = (64, 32, 'JPEG', None)
            missing = str(root / 'missing.jpg')
            files.append(missing)
            headers[missing] = (64, 32, 'JPEG', None)

            max_workers = review_inspection_worker_count(len(files))
            active = [0]
            peak = [0]
            lock = threading.Lock()
            real_inspect = kie.inspect_resize_preservation

            def spy_inspect(*args, **kwargs):
                with lock:
                    active[0] += 1
                    peak[0] = max(peak[0], active[0])
                try:
                    time.sleep(0.02)
                    return real_inspect(*args, **kwargs)
                finally:
                    with lock:
                        active[0] -= 1

            gp = kad.GeometryPlan(files, headers, '50%', None)
            with patch.object(kie, 'inspect_resize_preservation', side_effect=spy_inspect):
                gp.run()

            self.assertIsNone(gp.error)
            self.assertEqual([r[0] for r in gp.rows], files)
            self.assertEqual(gp.rows[-1][5], 'Blocked')
            self.assertTrue(all(r[5] == 'Ready' for r in gp.rows[:-1]))
            self.assertGreater(peak[0], 1)
            self.assertLessEqual(peak[0], max_workers)

            # Active cancellation mid-inspection stops cleanly.
            seen = [0]
            cancelled = [False]
            real_check = kie.inspect_resize_preservation

            def cancel_on_second(*args, **kwargs):
                with lock:
                    seen[0] += 1
                    if seen[0] >= 2:
                        cancelled[0] = True
                time.sleep(0.02)
                return real_check(*args, **kwargs)

            gp_cancel = kad.GeometryPlan(files, headers, '50%', None)
            with patch.object(gp_cancel, 'isInterruptionRequested', side_effect=lambda: cancelled[0]), \
                 patch.object(kie, 'inspect_resize_preservation', side_effect=cancel_on_second):
                gp_cancel.run()
            self.assertIsNone(gp_cancel.error)
            self.assertLess(len(gp_cancel.rows), len(files))
