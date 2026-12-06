"""K14: cancellation gates across direct Python execution boundaries."""
from pathlib import Path
import sys
import unittest
from support import Workspace

SRC_BIN = Path(__file__).resolve().parents[1] / "src/bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))


class CancellationTests(unittest.TestCase):
    def exercise(self, action, mode, phase, state):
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

        cancel_now = state is not None and phase != 'between'
        finished_items = []

        def is_cancelled():
            if cancel_now:
                return True
            if state is not None and phase == 'between' and len(finished_items) >= 1:
                return True
            return False

        def on_finished(*args):
            finished_items.append(args)

        if action == 'compress':
            plan = kp.build_compression_plan(
                'create', '', 'compressed', 'suffix', ['--quality', '75'], [str(a), str(b)]
            )
            batch = kcc.execute_compression(
                plan, cancelled=is_cancelled, item_finished=on_finished,
            )
            stopped = batch.stopped
            ok_count = batch.ok
        elif action in ('convert', 'resize'):
            config = (
                {'format': 'png', 'jp2_mode': '', 'jp2_quality': '75',
                 'jpeg_scan': '', 'jpeg_optimize': 'false', 'bmp5': 'false',
                 'strip_metadata': 'false', 'return_to_settings': 'false'}
                if action == 'convert'
                else {'geometry': '100%', 'resize_filter': 'auto', 'auto_orient': True}
            )
            plan = {
                'operation': action,
                'policy': 'create',
                'config': config,
                'destination': '',
                'entries': [entry_a, entry_b],
            }
            expected_request = {
                'operation': action,
                'policy': 'create',
                'sources': [str(a), str(b)],
                'config': config,
                'destination': '',
            }
            outcome = kie.execute_reviewed_image_batch(
                plan,
                expected_request=expected_request,
                cancelled=is_cancelled,
                item_finished=on_finished,
            )
            stopped = outcome['stopped']
            ok_count = outcome['ok']
        else:
            def noop_apply(entry, _plan):
                Path(entry['target']).write_bytes(Path(entry['source']).read_bytes())
                return {'status': 'ok', 'source': entry['source'], 'target': entry['target']}

            plan = {
                'operation': 'strip',
                'policy': 'create',
                'config': {'mode': 'all'},
                'destination': '',
                'entries': [entry_a, entry_b],
            }
            results = kme.execute_metadata_batch(
                plan, noop_apply, cancelled=is_cancelled, item_finished=on_finished,
            )
            ok_count = sum(1 for r in results if r.get('status') == 'ok')
            stopped = ok_count < len(plan['entries'])

        self.assertFalse(list(w.root.rglob('.kimng-stage.*')))
        self.assertFalse(list(w.root.rglob('.kimng-publish.lock')))
        for path, entry in before.items():
            self.assertEqual(w.observe(path), entry, str(path))

        if state is None:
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


def case(action, mode, phase, state):
    def test(self):
        self.exercise(action, mode, phase, state)
    return test


for _action in ('compress', 'convert', 'resize', 'stripmeta'):
    for _mode in ('create', 'overwrite'):
        setattr(CancellationTests, f'test_{_action}_{_mode}_confirmed_false_batch',
                case(_action, _mode, 'healthy', None))
        for _state in ('cancelled', 'gone'):
            setattr(CancellationTests, f'test_{_action}_{_mode}_between_items_{_state}',
                    case(_action, _mode, 'between', _state))
        for _state in ('cancelled', 'gone', 'query_failed', 'owner_failed', 'malformed'):
            setattr(CancellationTests, f'test_{_action}_{_mode}_publication_{_state}',
                    case(_action, _mode, 'publication', _state))
        for _phase in ('before', 'input', 'producer', 'metadata'):
            if _action == 'convert' and _mode == 'create' and _phase == 'metadata':
                continue  # This action/mode intentionally performs no metadata preparation.
            for _state in ('cancelled', 'gone'):
                setattr(CancellationTests, f'test_{_action}_{_mode}_{_phase}_{_state}',
                        case(_action, _mode, _phase, _state))
