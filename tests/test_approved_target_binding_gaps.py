"""Deterministic reproductions for Assignment 80A approved-target binding gaps.

DefectReproductionTests intentionally FAIL on the vulnerable Assignment 96
baseline because they assert the required fail-closed behavior.
SafetyControlTests PASS on the baseline and confirm existing protections.
"""
from copy import deepcopy
from pathlib import Path
import subprocess
import tempfile
import unittest

from kim_compress_core import CompressionOptions, execute_compression
from kim_destination import target_snapshot
from kim_image_encoding import verify_image_approval_against_request
from kim_plan_validation import (
    approved_targets_digest,
    preservation_approval_digest,
    verify_plan,
)
from kim_process import identity


def _make_png(path: Path, size: str = '32x24', color: str = '#336699') -> None:
    subprocess.run(
        ['magick', '-size', size, f'xc:{color}', str(path)],
        check=True,
        timeout=10,
    )


def _resize_fixture(root: Path):
    src_a = root / 'a.png'
    src_b = root / 'b.png'
    out_dir = root / 'out'
    out_dir.mkdir()
    _make_png(src_a, color='#336699')
    _make_png(src_b, color='#993366')
    config = {
        'geometry': '16x16>',
        'resize_filter': 'Lanczos',
        'auto_orient': True,
    }
    target_a = str(out_dir / 'a.png')
    target_b = str(out_dir / 'b.png')
    plan = {
        'operation': 'resize',
        'policy': 'create',
        'total': 2,
        'config': deepcopy(config),
        'entries': [
            {
                'source': str(src_a),
                'target': target_a,
                'identity': identity(src_a),
                'destination': target_snapshot(target_a),
                'status': 'change',
                'publication': 'create',
                'preservation_class': 'Ready',
                'warnings': [],
            },
            {
                'source': str(src_b),
                'target': target_b,
                'identity': identity(src_b),
                'destination': target_snapshot(target_b),
                'status': 'change',
                'publication': 'create',
                'preservation_class': 'Ready',
                'warnings': [],
            },
        ],
        'excluded_entries': [],
    }
    plan['preservation_digest'] = preservation_approval_digest(plan)
    expected_request = {
        'operation': 'resize',
        'policy': 'create',
        'sources': [str(src_a), str(src_b)],
        'config': deepcopy(config),
        'destination': str(out_dir),
    }
    return plan, expected_request, out_dir


class DefectReproductionTests(unittest.TestCase):
    def test_resize_rejects_filename_substitution_in_approved_directory(self):
        with tempfile.TemporaryDirectory(prefix='kimng-80a-resize-') as tmp:
            plan, expected_request, out_dir = _resize_fixture(Path(tmp))
            substituted = str(out_dir / 'substituted_a.png')
            tampered = deepcopy(plan)
            tampered['entries'][0]['target'] = substituted
            tampered['entries'][0]['destination'] = target_snapshot(substituted)

            with self.assertRaises(ValueError):
                verify_image_approval_against_request(tampered, expected_request)

    def test_resize_rejects_swapped_targets_between_entries(self):
        with tempfile.TemporaryDirectory(prefix='kimng-80a-resize-swap-') as tmp:
            plan, expected_request, _ = _resize_fixture(Path(tmp))
            tampered = deepcopy(plan)
            first_target = tampered['entries'][0]['target']
            first_dest = tampered['entries'][0]['destination']
            tampered['entries'][0]['target'] = tampered['entries'][1]['target']
            tampered['entries'][0]['destination'] = tampered['entries'][1]['destination']
            tampered['entries'][1]['target'] = first_target
            tampered['entries'][1]['destination'] = first_dest

            with self.assertRaises(ValueError):
                verify_image_approval_against_request(tampered, expected_request)

    def test_compress_rejects_substituted_target_with_unchanged_preservation_digest(self):
        with tempfile.TemporaryDirectory(prefix='kimng-80a-compress-') as tmp:
            root = Path(tmp)
            src = root / 'photo.png'
            out_dir = root / 'out'
            out_dir.mkdir()
            _make_png(src, size='64x48', color='#4477aa')
            options = CompressionOptions(
                jpeg_quality=85,
                webp_quality=80,
                avif_quality=60,
                png_level=6,
                jpeg_scan='progressive',
                jpeg_optimize=True,
            )
            approved_target = str(out_dir / 'photo.png')
            substituted_target = str(out_dir / 'wrong_name.png')
            plan = {
                'operation': 'compress',
                'policy': 'create',
                'total': 1,
                'config': {
                    'options': ['85', '80', '60', '6', 'progressive', '1'],
                    'collision_policy': 'number',
                },
                'entries': [
                    {
                        'source': str(src),
                        'target': approved_target,
                        'identity': identity(src),
                        'destination': target_snapshot(approved_target),
                        'status': 'change',
                        'publication': 'create',
                        'format': 'PNG',
                        'preservation_class': 'Ready',
                        'warnings': [],
                    },
                ],
                'excluded_entries': [],
            }
            plan['preservation_digest'] = preservation_approval_digest(plan)
            verify_plan(plan)

            tampered = deepcopy(plan)
            tampered['entries'][0]['target'] = substituted_target
            tampered['entries'][0]['destination'] = target_snapshot(substituted_target)
            self.assertEqual(
                tampered['preservation_digest'],
                preservation_approval_digest(tampered),
            )

            try:
                batch = execute_compression(tampered)
            except ValueError:
                batch = None

            self.assertFalse(
                Path(substituted_target).exists(),
                f'Unauthorized substituted output was published: {substituted_target} (batch={batch})',
            )

    def test_convert_validator_requires_reviewed_targets_in_request(self):
        with tempfile.TemporaryDirectory(prefix='kimng-80a-convert-opt-') as tmp:
            root = Path(tmp)
            src = root / 'a.png'
            out_dir = root / 'out'
            out_dir.mkdir()
            _make_png(src)
            substituted = str(out_dir / 'other.jpg')
            config = {
                'format': 'jpg',
                'quality': 90,
                'strip_metadata': False,
                'background': '#ffffff',
            }
            plan = {
                'operation': 'convert',
                'policy': 'create',
                'total': 1,
                'config': deepcopy(config),
                'entries': [
                    {
                        'source': str(src),
                        'target': substituted,
                        'identity': identity(src),
                        'destination': target_snapshot(substituted),
                        'status': 'change',
                        'publication': 'create',
                        'preservation_class': 'Ready',
                        'warnings': [],
                    },
                ],
                'excluded_entries': [],
            }
            plan['preservation_digest'] = preservation_approval_digest(plan)
            plan['approved_targets_digest'] = approved_targets_digest(plan)
            request_without_targets = {
                'operation': 'convert',
                'policy': 'create',
                'sources': [str(src)],
                'config': deepcopy(config),
                'destination': str(out_dir),
            }

            with self.assertRaises(ValueError):
                verify_image_approval_against_request(plan, request_without_targets)


class SafetyControlTests(unittest.TestCase):
    def test_convert_rejects_substitution_when_reviewed_targets_supplied(self):
        with tempfile.TemporaryDirectory(prefix='kimng-80a-convert-ctrl-') as tmp:
            root = Path(tmp)
            src = root / 'a.png'
            out_dir = root / 'out'
            out_dir.mkdir()
            _make_png(src)
            approved_target = str(out_dir / 'a.jpg')
            substituted = str(out_dir / 'other.jpg')
            config = {
                'format': 'jpg',
                'quality': 90,
                'strip_metadata': False,
                'background': '#ffffff',
            }
            plan = {
                'operation': 'convert',
                'policy': 'create',
                'total': 1,
                'config': deepcopy(config),
                'entries': [
                    {
                        'source': str(src),
                        'target': substituted,
                        'identity': identity(src),
                        'destination': target_snapshot(substituted),
                        'status': 'change',
                        'publication': 'create',
                        'preservation_class': 'Ready',
                        'warnings': [],
                    },
                ],
                'excluded_entries': [],
            }
            plan['preservation_digest'] = preservation_approval_digest(plan)
            plan['approved_targets_digest'] = approved_targets_digest(plan)
            expected_request = {
                'operation': 'convert',
                'policy': 'create',
                'sources': [str(src)],
                'config': deepcopy(config),
                'destination': str(out_dir),
                'reviewed_targets': {str(src): approved_target},
            }

            with self.assertRaises(ValueError):
                verify_image_approval_against_request(plan, expected_request)

    def test_transform_rejects_missing_reviewed_targets(self):
        with tempfile.TemporaryDirectory(prefix='kimng-80a-transform-ctrl-') as tmp:
            root = Path(tmp)
            src = root / 'a.png'
            out_dir = root / 'out'
            out_dir.mkdir()
            _make_png(src)
            target = str(out_dir / 'a_rotated.png')
            config = {'preset': '90cw'}
            plan = {
                'operation': 'transform',
                'policy': 'create',
                'total': 1,
                'config': deepcopy(config),
                'entries': [
                    {
                        'source': str(src),
                        'target': target,
                        'identity': identity(src),
                        'atime_ns': src.lstat().st_atime_ns,
                        'destination': target_snapshot(target),
                        'status': 'change',
                        'publication': 'create',
                        'action': 'ROTATE_90',
                        'method': 'reencode',
                        'preservation_class': 'Ready',
                        'warnings': [],
                    },
                ],
                'excluded_entries': [],
            }
            expected_request = {
                'operation': 'transform',
                'policy': 'create',
                'sources': [str(src)],
                'config': deepcopy(config),
                'destination': str(out_dir),
                'selections': {str(src): {'action': 'ROTATE_90', 'method': 'reencode'}},
            }

            with self.assertRaises(ValueError):
                verify_image_approval_against_request(plan, expected_request)


if __name__ == '__main__':
    unittest.main()
