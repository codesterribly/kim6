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
        from kim_compress_preview import CompressionOptions, PreviewCache, source_token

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

    def test_stale_source_and_cancel_cannot_use_or_publish_a_preview(self):
        from kim_compress_preview import CompressionOptions, PreviewCache, source_token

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
        from kim_compress_preview import CompressionOptions, PreviewCache, source_token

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
        from kim_compress_preview import CompressionOptions, PreviewCache, source_token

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
