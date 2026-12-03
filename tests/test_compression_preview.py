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
