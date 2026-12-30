"""Convert review reuses only qualified source disclosures."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import kim_image_encoding as encoding
import kim_metadata_reader as metadata
import kim_preview as preview
from kim_process import ProcessCancelled, identity, open_inspection_fd


FIXTURE = Path(__file__).resolve().parent / 'fixtures/hdr/iso-rgb.jpg'


def source_snapshot(path):
    with os.fdopen(open_inspection_fd(path), 'rb') as stream:
        return (
            identity(path), os.fstat(stream.fileno()).st_atime_ns,
            hashlib.file_digest(stream, 'sha256').hexdigest(),
        )


class ConvertDisclosureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'selected.jpg'
        with os.fdopen(open_inspection_fd(FIXTURE), 'rb') as stream:
            self.fixture = stream.read()
        self.source.write_bytes(self.fixture)
        self.cache = {}

    def plan(self, quality, *, sources=None, cache=None, cancelled=lambda: False):
        sources = [str(source) for source in (sources or [self.source])]
        return preview.build_plan(
            'convert', 'create', sources,
            {'format': 'webp', 'webp_mode': 'lossy', 'webp_quality': str(quality)},
            [str(Path(source).with_suffix('.webp')) for source in sources],
            conversion_cache=self.cache if cache is None else cache,
            cancelled=cancelled,
        )

    def test_quality_replan_reuses_disclosures_and_publishes_exact_approved_webp(self):
        before = source_snapshot(self.source)
        with (
            patch.object(metadata, 'run_process', wraps=metadata.run_process) as exiftool,
            patch.object(encoding, 'inspect_conversion_auxiliary_warnings',
                         wraps=encoding.inspect_conversion_auxiliary_warnings) as auxiliary,
        ):
            first = self.plan(95)
            self.assertEqual(first['entries'][0]['status'], 'change', first)
            self.assertEqual((exiftool.call_count, auxiliary.call_count), (1, 1))
            self.cache = dict(self.cache)  # Settings-to-review handoff.
            revised = self.plan(85)
            self.assertEqual((exiftool.call_count, auxiliary.call_count), (1, 1))

        self.assertEqual(revised, self.plan(85, cache={}))
        self.assertIn('lossy WebP quality 95', first['entries'][0]['warnings'][-1])
        warnings = revised['entries'][0]['warnings']
        self.assertIn('lossy WebP quality 85', warnings[-1])
        self.assertTrue(any('Ultra HDR gain map' in warning for warning in warnings))
        approve = preview.convert_approval_plan(revised)
        from kim_destination import logical_absolute
        # Independently establish expected target from the fixture path.
        expected_target = str(self.source.with_suffix('.webp'))
        request = dict(
            operation='convert', policy='create', config=revised['config'],
            sources=[str(self.source)], destination='',
            reviewed_targets={
                logical_absolute(str(self.source)): expected_target,
            },
        )
        with self.assertRaises(ValueError):
            encoding.execute_reviewed_image_batch(
                approve, expected_request=dict(request, config=first['config'])
            )
        self.assertFalse(self.source.with_suffix('.webp').exists())
        rows = encoding.execute_reviewed_image_batch(approve, expected_request=request)
        self.assertEqual([row['ok'] for row in rows], [True], rows)
        output, = self.root.glob('*.webp')
        self.assertEqual(str(output), approve['entries'][0]['target'])
        self.assertEqual(
            subprocess.check_output(['magick', 'identify', '-format', '%m %wx%h', str(output)]),
            b'WEBP 640x384',
        )
        self.assertEqual(source_snapshot(self.source), before)

    def test_metadata_groups_match_fresh_review_and_other_formats_reinspect(self):
        subprocess.run(['magick', '-size', '12x8', 'xc:blue', str(self.source)], check=True)
        subprocess.run([
            'exiftool', '-overwrite_original', '-EXIF:Artist=Example',
            '-IPTC:Keywords=example', '-XMP-dc:Subject=example', str(self.source),
        ], check=True, capture_output=True)

        self.plan(95)
        self.assertEqual(self.plan(85), self.plan(85, cache={}))
        self.assertIn(
            'Metadata: some EXIF, IPTC-IIM, XMP fields may not be retained.',
            self.plan(85)['entries'][0]['warnings'],
        )
        with patch.object(metadata, 'embedded_fields', wraps=metadata.embedded_fields) as read:
            png = preview.build_plan(
                'convert', 'create', [str(self.source)], {'format': 'png'},
                [str(self.source.with_suffix('.png'))], conversion_cache=self.cache,
            )
        self.assertEqual(png['entries'][0]['status'], 'change')
        read.assert_called_once()

    def test_replaced_source_gets_fresh_observation_and_invalidates_approval(self):
        approval = preview.convert_approval_plan(self.plan(95))
        replacement = self.root / 'replacement.jpg'
        subprocess.run(['magick', '-size', '12x8', 'xc:blue', str(replacement)], check=True)
        replacement.replace(self.source)

        with (
            patch.object(metadata, 'embedded_fields', wraps=metadata.embedded_fields) as read,
            patch.object(encoding, 'inspect_conversion_auxiliary_warnings',
                         wraps=encoding.inspect_conversion_auxiliary_warnings) as auxiliary,
        ):
            revised = self.plan(85)
        self.assertEqual((read.call_count, auxiliary.call_count), (1, 1))
        self.assertFalse(any('gain map' in warning for warning in revised['entries'][0]['warnings']))
        self.assertEqual(revised['entries'][0]['output_dimensions'], [12, 8])
        with self.assertRaisesRegex(ValueError, 'Source changed'):
            from kim_plan_validation import verify_plan
            verify_plan(approval)

    def test_cancelled_inspection_does_not_cache_or_authorize(self):
        cancelled = Event()
        real_read = metadata.embedded_fields

        def cancel_after_read(*args, **kwargs):
            fields = real_read(*args, **kwargs)
            cancelled.set()
            return fields

        with patch.object(metadata, 'embedded_fields', side_effect=cancel_after_read):
            with self.assertRaises(ProcessCancelled):
                self.plan(95, cancelled=cancelled.is_set)
        self.assertEqual(self.cache, {})
        self.assertFalse(self.source.with_suffix('.webp').exists())
        self.assertEqual(self.plan(85)['entries'][0]['status'], 'change')

    def test_parallel_replans_respect_disclosure_retention_limit(self):
        sources = [self.source]
        for index in range(3):
            source = self.root / f'selected-{index}.jpg'
            source.write_bytes(self.fixture)
            sources.append(source)
        with (
            patch.object(preview, '_CONVERT_DISCLOSURE_LIMIT', 1),
            patch.dict(os.environ, {'KIMNG_REVIEW_WORKERS': '2'}),
            patch.object(metadata, 'embedded_fields', wraps=metadata.embedded_fields) as read,
        ):
            self.plan(95, sources=sources)
            self.assertEqual(read.call_count, 4)
            revised = self.plan(85, sources=sources)
            self.assertEqual(read.call_count, 7)
            self.assertEqual(len(self.cache), 4)
        self.assertEqual(revised, self.plan(85, sources=sources, cache={}))
