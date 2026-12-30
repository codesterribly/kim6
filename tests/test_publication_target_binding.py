"""End-to-end publication reproductions for Assignment 80B.

PublicationDefectTests assert the required safe behavior (no unauthorized
output published on disk) and are expected to FAIL on the vulnerable
Assignment 96 baseline.
PublicationControlTests PASS on the baseline.
"""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

import kim_compress_core as kcc
from kim_destination import target_snapshot
import kim_image_encoding as enc
from kim_plan_validation import approved_targets_digest, preservation_approval_digest
import kim_preview as preview
from test_compress_py01 import _make_image, _observe, _plan_for


class PublicationDefectTests(unittest.TestCase):
    def test_compress_publishes_substituted_filename_without_target_binding(self):
        with tempfile.TemporaryDirectory(prefix='kimng-80b-compress-') as tmp:
            root = Path(tmp)
            src = _make_image(root / 'a.jpg', 'JPEG', size='40x30')
            before = _observe(src)
            out_dir = root / 'out'
            out_dir.mkdir()

            plan = _plan_for([src], destination=str(out_dir))
            plan['preservation_digest'] = preservation_approval_digest(plan)

            approved_target = Path(plan['entries'][0]['target'])
            substituted = out_dir / 'UNAUTHORIZED_a.jpg'
            tampered = deepcopy(plan)
            tampered['entries'][0]['target'] = str(substituted)
            tampered['entries'][0]['destination'] = target_snapshot(str(substituted))
            self.assertEqual(
                tampered['preservation_digest'],
                preservation_approval_digest(tampered),
            )

            try:
                batch = kcc.execute_compression(tampered)
            except ValueError:
                batch = None

            self.assertEqual(_observe(src), before)
            self.assertFalse(
                substituted.exists(),
                f'UNAUTHORIZED COMPRESS PUBLICATION: {substituted} created '
                f'(approved was {approved_target}; batch.ok={getattr(batch, "ok", None)})',
            )

    def test_compress_publishes_swapped_targets_in_multifile_batch(self):
        with tempfile.TemporaryDirectory(prefix='kimng-80b-compress-swap-') as tmp:
            root = Path(tmp)
            src_a = _make_image(root / 'a.jpg', 'JPEG', size='40x30')
            src_b = _make_image(root / 'b.jpg', 'JPEG', size='40x30')
            before_a, before_b = _observe(src_a), _observe(src_b)
            out_dir = root / 'out'
            out_dir.mkdir()

            plan = _plan_for([src_a, src_b], destination=str(out_dir))
            plan['preservation_digest'] = preservation_approval_digest(plan)

            tampered = deepcopy(plan)
            orig_t0, orig_d0 = tampered['entries'][0]['target'], tampered['entries'][0]['destination']
            tampered['entries'][0]['target'] = tampered['entries'][1]['target']
            tampered['entries'][0]['destination'] = tampered['entries'][1]['destination']
            tampered['entries'][1]['target'] = orig_t0
            tampered['entries'][1]['destination'] = orig_d0
            self.assertEqual(
                tampered['preservation_digest'],
                preservation_approval_digest(tampered),
            )

            try:
                batch = kcc.execute_compression(tampered)
            except ValueError:
                batch = None

            self.assertEqual(_observe(src_a), before_a)
            self.assertEqual(_observe(src_b), before_b)
            self.assertFalse(
                getattr(batch, 'ok', 0) > 0,
                f'UNAUTHORIZED COMPRESS SWAP PUBLISHED: batch.ok={getattr(batch, "ok", None)}, '
                f'results={[(r.source, r.target, r.status) for r in getattr(batch, "results", [])]}',
            )

    def test_resize_publishes_substituted_filename_in_approved_directory(self):
        with tempfile.TemporaryDirectory(prefix='kimng-80b-resize-') as tmp:
            root = Path(tmp)
            src = _make_image(root / 'a.png', 'PNG', size='40x30')
            before = _observe(src)
            out_dir = root / 'out'
            out_dir.mkdir()
            config = {
                'geometry': '20x20>',
                'resize_filter': 'Lanczos',
                'auto_orient': True,
            }
            approved_target = out_dir / 'a_resized.png'
            substituted = out_dir / 'UNAUTHORIZED_a.png'

            plan = preview.build_plan('resize', 'create', [str(src)], config, [str(approved_target)])
            plan['config'] = deepcopy(config)
            plan['excluded_entries'] = []
            plan['entries'][0]['target'] = str(approved_target)
            plan['entries'][0]['destination'] = target_snapshot(str(approved_target))
            plan['entries'][0]['status'] = 'change'
            plan['entries'][0]['publication'] = 'create'
            plan['entries'][0]['preservation_class'] = 'Ready'
            plan['entries'][0]['warnings'] = []
            plan['preservation_digest'] = preservation_approval_digest(plan)
            req = {
                'operation': 'resize',
                'policy': 'create',
                'sources': [str(src)],
                'config': deepcopy(config),
                'destination': str(out_dir),
            }

            tampered = deepcopy(plan)
            tampered['entries'][0]['target'] = str(substituted)
            tampered['entries'][0]['destination'] = target_snapshot(str(substituted))
            self.assertEqual(
                tampered['preservation_digest'],
                preservation_approval_digest(tampered),
            )

            try:
                enc.execute_reviewed_image_batch(
                    tampered, expected_request=req,
                )
            except ValueError:
                pass

            self.assertEqual(_observe(src), before)
            self.assertFalse(
                substituted.exists(),
                f'UNAUTHORIZED RESIZE PUBLICATION: {substituted} created '
                f'(approved was {approved_target})',
            )

    def test_resize_publishes_swapped_targets_in_multifile_batch(self):
        with tempfile.TemporaryDirectory(prefix='kimng-80b-resize-swap-') as tmp:
            root = Path(tmp)
            src_a = _make_image(root / 'a.png', 'PNG', size='40x30')
            src_b = _make_image(root / 'b.png', 'PNG', size='40x30')
            before_a, before_b = _observe(src_a), _observe(src_b)
            out_dir = root / 'out'
            out_dir.mkdir()
            config = {
                'geometry': '20x20>',
                'resize_filter': 'Lanczos',
                'auto_orient': True,
            }
            target_a = out_dir / 'a_resized.png'
            target_b = out_dir / 'b_resized.png'

            plan = preview.build_plan(
                'resize', 'create', [str(src_a), str(src_b)], config,
                [str(target_a), str(target_b)],
            )
            plan['config'] = deepcopy(config)
            plan['excluded_entries'] = []
            for idx, target in enumerate((target_a, target_b)):
                plan['entries'][idx]['target'] = str(target)
                plan['entries'][idx]['destination'] = target_snapshot(str(target))
                plan['entries'][idx]['status'] = 'change'
                plan['entries'][idx]['publication'] = 'create'
                plan['entries'][idx]['preservation_class'] = 'Ready'
                plan['entries'][idx]['warnings'] = []
            plan['preservation_digest'] = preservation_approval_digest(plan)
            req = {
                'operation': 'resize',
                'policy': 'create',
                'sources': [str(src_a), str(src_b)],
                'config': deepcopy(config),
                'destination': str(out_dir),
            }

            tampered = deepcopy(plan)
            orig_t0, orig_d0 = tampered['entries'][0]['target'], tampered['entries'][0]['destination']
            tampered['entries'][0]['target'] = tampered['entries'][1]['target']
            tampered['entries'][0]['destination'] = tampered['entries'][1]['destination']
            tampered['entries'][1]['target'] = orig_t0
            tampered['entries'][1]['destination'] = orig_d0

            results = None
            try:
                results = enc.execute_reviewed_image_batch(
                    tampered, expected_request=req,
                )
            except ValueError:
                pass

            self.assertEqual(_observe(src_a), before_a)
            self.assertEqual(_observe(src_b), before_b)
            self.assertFalse(
                target_a.exists() or target_b.exists(),
                f'UNAUTHORIZED RESIZE SWAP PUBLISHED: target_a={target_a.exists()}, '
                f'target_b={target_b.exists()}, results={results}',
            )

    def test_convert_direct_validator_accepts_omitted_reviewed_targets_with_recomputed_digest(self):
        with tempfile.TemporaryDirectory(prefix='kimng-80b-convert-opt-') as tmp:
            root = Path(tmp)
            src = _make_image(root / 'sample.png', 'PNG', size='16x16')
            out = root / 'sample.exr'
            substituted = root / 'UNAUTHORIZED_sample.exr'
            config = {'format': 'exr'}
            plan = preview.build_plan('convert', 'create', [str(src)], config, [str(out)])
            plan['entries'][0]['preservation_class'] = 'Partial'
            approved = preview.convert_approval_plan(plan)

            tampered = deepcopy(approved)
            tampered['entries'][0]['target'] = str(substituted)
            tampered['entries'][0]['destination'] = target_snapshot(str(substituted))
            tampered['approved_targets_digest'] = approved_targets_digest(tampered)

            req_without_targets = dict(
                operation='convert',
                policy='create',
                sources=[str(src)],
                config=deepcopy(config),
                destination='',
            )
            with self.assertRaises(ValueError):
                enc.verify_image_approval_against_request(tampered, req_without_targets)


class PublicationControlTests(unittest.TestCase):
    def test_convert_blocks_substitution_when_reviewed_targets_supplied(self):
        with tempfile.TemporaryDirectory(prefix='kimng-80b-convert-ctrl-') as tmp:
            root = Path(tmp)
            src = _make_image(root / 'sample.png', 'PNG', size='16x16')
            out = root / 'sample.exr'
            substituted = root / 'UNAUTHORIZED_sample.exr'
            config = {'format': 'exr'}
            plan = preview.build_plan('convert', 'create', [str(src)], config, [str(out)])
            plan['entries'][0]['preservation_class'] = 'Partial'
            approved = preview.convert_approval_plan(plan)

            tampered = deepcopy(approved)
            tampered['entries'][0]['target'] = str(substituted)
            tampered['entries'][0]['destination'] = target_snapshot(str(substituted))
            tampered['approved_targets_digest'] = approved_targets_digest(tampered)

            req_with_targets = dict(
                operation='convert',
                policy='create',
                sources=[str(src)],
                config=deepcopy(config),
                destination='',
                reviewed_targets={str(src): str(out)},
            )
            with self.assertRaises(ValueError):
                enc.verify_image_approval_against_request(tampered, req_with_targets)
            self.assertFalse(substituted.exists())


if __name__ == '__main__':
    unittest.main()
