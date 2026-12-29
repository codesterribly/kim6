"""Review guards at the same interface used immediately before execution."""
import os
from pathlib import Path
import tempfile
import unittest

from kim_destination import publish_reviewed_derivative, target_snapshot
from kim_plan_validation import preservation_approval_digest, verify_plan
from kim_process import identity


class ReviewedPlanValidationTests(unittest.TestCase):
    def test_no_executable_entries_and_wrong_entry_shape(self):
        for plan, message in (
            ({}, 'reviewed entry list'),
            ({'entries': 'not a list'}, 'reviewed entry list'),
            ({'entries': []}, 'No selected images'),
            ({'entries': [None]}, 'Invalid reviewed entry'),
        ):
            with self.subTest(plan=plan):
                with self.assertRaisesRegex(ValueError, message):
                    verify_plan(plan)

    def test_reviewed_disclosure_source_and_destination_are_revalidated(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'original.png'
            source.write_bytes(b'original')
            first, second = root / 'first', root / 'second'
            first.mkdir()
            second.mkdir()
            logical = root / 'output'
            logical.symlink_to(first, target_is_directory=True)
            target = logical / 'derivative.png'
            entry = dict(
                source=str(source), identity=identity(source),
                status='change', target=str(target), publication='create',
                destination=target_snapshot(target), preservation_class='Partial',
                warnings=['Ancillary data omitted'],
            )
            plan = dict(entries=[entry])
            plan['preservation_digest'] = preservation_approval_digest(plan)
            verify_plan(plan)
            self.assertFalse(target.exists())

            entry['warnings'] = ['Different ancillary data omitted']
            with self.assertRaisesRegex(ValueError, 'disclosures'):
                verify_plan(plan)
            entry['warnings'] = ['Ancillary data omitted']

            logical.unlink()
            logical.symlink_to(second, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, 'Destination changed'):
                verify_plan(plan)
            logical.unlink()
            logical.symlink_to(first, target_is_directory=True)

            target.symlink_to(first / 'missing.png')
            with self.assertRaisesRegex(ValueError, 'is a symbolic link'):
                verify_plan(plan)
            target.unlink()

            replacement = root / 'replacement.png'
            replacement.write_bytes(b'original')
            os.replace(replacement, source)
            with self.assertRaisesRegex(ValueError, 'Source changed'):
                verify_plan(plan)

    def test_only_explicit_collision_skips_can_omit_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'source.png'
            source.touch()
            entry = dict(
                source=str(source), identity=identity(source), status='skip',
                skip_reason='Reviewed target was occupied',
            )
            plan = dict(
                operation='compress', config={'collision_policy': 'skip'},
                entries=[entry],
            )
            verify_plan(plan)
            plan['config']['collision_policy'] = 'number'
            with self.assertRaisesRegex(ValueError, 'Invalid skipped Compression'):
                verify_plan(plan)

    def test_publication_requires_classification_consistency_after_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'source.png'
            source.touch()
            output = root / 'approved.png'
            with tempfile.TemporaryDirectory(prefix='.kimng-stage.', dir=root) as scratch:
                stage = Path(scratch) / 'encoded'
                stage.write_bytes(b'Independently verified fixture bytes')
                entry = dict(
                    source=str(source), identity=identity(source), target=str(output),
                    status='change', publication='create',
                    destination=target_snapshot(output), preservation_class='Partial',
                    warnings=['Ancillary data omitted'],
                )
                verify_plan(dict(entries=[entry]))
                entry['preservation_class'] = 'Ready'
                with self.assertRaisesRegex(ValueError, 'preservation class'):
                    publish_reviewed_derivative(entry, stage)
                self.assertFalse(output.exists())

                entry['preservation_class'] = 'Partial'
                publish_reviewed_derivative(entry, stage)
                self.assertEqual(output.read_bytes(), b'Independently verified fixture bytes')
                self.assertEqual(identity(source), entry['identity'])
