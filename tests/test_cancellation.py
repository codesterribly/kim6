"""K14: cancellation gates across direct Python execution boundaries."""
from pathlib import Path
import sys
import os
from unittest.mock import patch
import unittest
from support import Workspace

SRC_BIN = Path(__file__).resolve().parents[1] / "src/bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))


class CancellationTests(unittest.TestCase):
    def exercise(self, action, phase):
        import kim_compress_core as kcc
        import kim_image_encoding as kie
        import kim_metadata_execution as kme
        import kim_preview as kp

        w = Workspace()
        self.addCleanup(w.close)
        a = w.jpeg('input/first 雪.jpg')
        b = w.jpeg('input/second space.jpg')
        if action == 'convert':
            target_a = a.with_suffix('.png')
            target_b = b.with_suffix('.png')
            destination = w.png('input/first 雪_occupied.png')
        else:
            tag = {'compress': 'compressed', 'resize': 'resized', 'stripmeta': 'stripped'}[action]
            target_a = w.path(f'input/first 雪_{tag}_1.jpg')
            target_b = w.path(f'input/second space_{tag}.jpg')
            destination = w.path(f'input/first 雪_{tag}.jpg')
            destination.write_bytes(b'preexisting destination')
        before = {p: w.observe(p) for p in (a, b, destination)}

        entry_a = kp.base_entry(a)
        kp.finish_entry(entry_a, str(target_a), 'create')
        entry_b = kp.base_entry(b)
        kp.finish_entry(entry_b, str(target_b), 'create')

        finished_items = []
        cancelled = phase == 'before'
        gates = {
            'compress': ('Inspecting source', 'Verifying output', 'Writing / publishing output'),
            'resize': ('Validating reviewed source', 'Encoding and verifying output', 'Publishing approved output'),
            'convert': ('Validating reviewed source', 'Encoding and verifying output', 'Publishing approved output'),
            'stripmeta': ('Checking approved metadata change', 'Preparing protected copy',
                          'Publishing approved metadata update'),
        }
        trigger = dict(zip(('input', 'producer', 'publication'), gates[action])).get(phase)

        def progress(index, total, source, label):
            nonlocal cancelled
            if label == trigger:
                cancelled = True

        def is_cancelled():
            return cancelled or (phase == 'between' and bool(finished_items))

        def on_finished(*args):
            finished_items.append(args)

        if action == 'compress':
            from kim_destination import logical_absolute
            from kim_plan_validation import approved_targets_digest
            plan = kp.build_compression_plan(
                'create', '', 'compressed', 'suffix', ['75', '75', '75', '6', 'None', 'false'], [str(a), str(b)]
            )
            plan['approved_targets_digest'] = approved_targets_digest(plan)
            # Independently establish expected targets from explicit fixture paths.
            expected_targets = {
                logical_absolute(str(a)): str(target_a),
                logical_absolute(str(b)): str(target_b),
            }
            batch = kcc.execute_compression(
                plan, cancelled=is_cancelled, on_item_done=on_finished, progress=progress,
                expected_targets=expected_targets,
            )
            stopped = batch.stopped
            ok_count = batch.ok
        elif action in ('convert', 'resize'):
            config = (
                {'format': 'png', 'jp2_mode': '', 'jp2_quality': '75',
                 'jpeg_scan': '', 'jpeg_optimize': 'false', 'bmp5': 'false',
                 'strip_metadata': 'false', 'return_to_settings': 'false'}
                if action == 'convert'
                else {'geometry': '50%', 'resize_filter': 'auto', 'auto_orient': True}
            )
            plan = {
                'operation': action,
                'policy': 'create',
                'config': config,
                'destination': '',
                'entries': [entry_a, entry_b],
                'total': 2,
                'excluded_entries': [],
            }
            if action == 'convert':
                reviewed = kp.build_plan('convert', 'create', [str(a), str(b)], config,
                                         [str(target_a), str(target_b)])
                plan = kp.convert_approval_plan(reviewed)
            else:
                # Use the same classified approval constructor as Resize Review.
                plan = kp.classified_approval_plan(
                    'resize', 'create', config,
                    [(str(a), str(target_a), 'Ready', ''), (str(b), str(target_b), 'Ready', '')],
                    {entry['source']: entry['identity'] for entry in (entry_a, entry_b)},
                    {entry['source']: entry['destination'] for entry in (entry_a, entry_b)},
                )
            expected_request = {
                'operation': action,
                'policy': 'create',
                'sources': [str(a), str(b)],
                'config': config,
                'destination': '',
            }
            if action == 'convert':
                from kim_destination import logical_absolute
                expected_request['reviewed_targets'] = {
                    logical_absolute(str(a)): str(target_a),
                    logical_absolute(str(b)): str(target_b),
                }
            outcome = kie.execute_reviewed_image_batch(
                plan,
                expected_request=expected_request,
                cancelled=is_cancelled,
                item_finished=on_finished, progress=progress,
            )
            ok_count = sum(row['ok'] for row in outcome)
            stopped = len(outcome) < 2 or any(row.get('cancelled') for row in outcome)
        else:
            plan = dict(operation='strip', policy='create', config={'mode': 'all'},
                        destination='', entries=[entry_a, entry_b])
            results = kme.execute_metadata_batch(
                plan, lambda entry: kme.execute_staged_metadata(entry, None),
                cancelled=is_cancelled, progress=progress, finished=on_finished,
            )
            ok_count = sum(row['ok'] for row in results)
            stopped = len(results) < 2 or any(row.get('cancelled') for row in results)

        if trigger:
            self.assertTrue(cancelled, f'Execution never reached {trigger}')
        self.assertEqual(target_a.exists(), phase in ('healthy', 'between'))
        self.assertEqual(target_b.exists(), phase == 'healthy')
        self.assertFalse(list(w.root.rglob('.kimng-stage.*')))
        self.assertFalse(list(w.root.rglob('.kimng-publish.lock')))
        for path, entry in before.items():
            self.assertEqual(w.observe(path), entry, str(path))

        if phase == 'healthy':
            self.assertFalse(stopped)
            self.assertEqual(ok_count, 2)
            return
        if phase == 'between':
            self.assertTrue(stopped)
            self.assertEqual(ok_count, 1)
            self.assertFalse(target_b.exists())
            return
        self.assertTrue(stopped)
        self.assertEqual(ok_count, 0)
        self.assertFalse(target_a.exists())
        self.assertFalse(target_b.exists())


    @patch.dict(os.environ, {"KIMNG_BATCH_WORKERS": "1"})
    def test_cancellation_at_reviewed_batch_boundaries(self):
        # Python executors receive a single cancellation predicate. Exercise
        # each real progress boundary instead of duplicating shell bus states.
        for action in ('compress', 'convert', 'resize', 'stripmeta'):
            for phase in ('healthy', 'before', 'input', 'producer', 'publication', 'between'):
                with self.subTest(action=action, phase=phase):
                    self.exercise(action, phase)

    def test_image_executors_refuse_overwrite_before_processing(self):
        import kim_compress_core as compression
        import kim_image_encoding as encoding

        for action in ('compress', 'convert', 'resize'):
            plan = dict(operation=action, policy='overwrite', entries=[])
            with self.subTest(action=action), self.assertRaises(ValueError):
                if action == 'compress':
                    compression.execute_compression(plan)
                else:
                    encoding.execute_reviewed_image_batch(plan, expected_request=plan)
