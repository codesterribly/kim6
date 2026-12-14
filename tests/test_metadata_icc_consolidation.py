"""ICC preservation when reviewed metadata is written to a private stage."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import kim_metadata_execution
import kim_metadata_reader
from kim_metadata_editor import Draft, FIELD_SPECS, new_destination
from kim_metadata_execution import color_profiles
from kim_metadata_execution_plan import (
    build_execution_contract, execute_approved_image, qualify_editor_review,
)
from kim_metadata_reader import read_metadata
from kim_process import ProcessCancelled, inspection_context


class ICCConsolidationTests(unittest.TestCase):
    def setUp(self):
        self.magick = shutil.which('magick')
        self.exiftool = shutil.which('exiftool')
        self.profile = Path('/usr/share/color/icc/sRGB-v2-micro.icc')
        if not self.magick or not self.exiftool or not self.profile.is_file():
            self.skipTest('ImageMagick, ExifTool and a test ICC profile required')
        self.temporary = tempfile.TemporaryDirectory(prefix='kimng-icc-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / 'source.jpg'
        self.output_dir = self.root / 'published'
        self.output_dir.mkdir()
        subprocess.run(
            [self.magick, '-size', '16x16', 'xc:red', str(self.source)],
            check=True, capture_output=True, timeout=15,
        )
        subprocess.run(
            [self.exiftool, '-overwrite_original',
             f'-ICC_Profile<={self.profile}', str(self.source)],
            check=True, capture_output=True, timeout=15,
        )
        self.assertTrue(color_profiles(self.source))

    def contract(self, field='title'):
        title = next(spec for spec in FIELD_SPECS if spec.key == field)
        draft = Draft(
            operation='Replace', value='Reviewed ICC test',
            target=new_destination(str(self.source), title),
            authorize_new_target=True,
        )
        contract = build_execution_contract(
            [str(self.source)], read_metadata([self.source]),
            {str(self.source.resolve(strict=False)): {field: draft}},
            destination_directory=str(self.output_dir),
        )
        contract = qualify_editor_review(contract)
        self.assertFalse(contract.blocked)
        return contract

    def execute(self, contract):
        return execute_approved_image(
            contract, contract.images[0].source,
            approved_seal=contract.seal,
        )

    def test_both_icc_observations_use_metadata_inspection_processes(self):
        contract = self.contract()
        calls = []
        reader = kim_metadata_reader.run_process
        execution = kim_metadata_execution.run_process

        def count(real):
            def run(args, *other, **options):
                if Path(args[0]).name == 'exiftool':
                    calls.append(tuple(args))
                return real(args, *other, **options)
            return run

        with patch.object(kim_metadata_reader, 'run_process', count(reader)), \
             patch.object(kim_metadata_execution, 'run_process', count(execution)):
            self.assertTrue(self.execute(contract))

        self.assertEqual(len(calls), 3)
        combined = [
            args for args in calls
            if '-ICC_Profile' in args and '-all:all' in args
        ]
        self.assertEqual(len(combined), 2)
        self.assertFalse(any(
            '-ICC_Profile' in args and '-all:all' not in args
            for args in calls
        ))
        self.assertEqual(
            color_profiles(self.source),
            color_profiles(Path(contract.images[0].output.path)),
        )

    def test_removed_icc_is_rejected_before_publication(self):
        contract = self.contract()
        original = kim_metadata_execution.write_exiftool

        def change_profile(snapshot, output, assignments):
            original(snapshot, output, assignments)
            subprocess.run(
                [self.exiftool, '-overwrite_original', '-ICC_Profile=',
                 str(output)],
                check=True, capture_output=True, timeout=15,
            )

        with patch.object(kim_metadata_execution, 'write_exiftool', change_profile):
            with self.assertRaisesRegex(ValueError, 'color|metadata|ICC'):
                self.execute(contract)
        self.assertFalse(Path(contract.images[0].output.path).exists())

    def test_replaced_icc_bytes_are_rejected_before_publication(self):
        alternate = Path('/usr/share/color/icc/DisplayP3-v2-micro.icc')
        if not alternate.is_file():
            self.skipTest('Second ICC profile required')
        contract = self.contract()
        original = kim_metadata_execution.write_exiftool

        def change_profile(snapshot, output, assignments):
            original(snapshot, output, assignments)
            subprocess.run(
                [self.exiftool, '-overwrite_original',
                 f'-ICC_Profile<={alternate}', str(output)],
                check=True, capture_output=True, timeout=15,
            )

        with patch.object(kim_metadata_execution, 'write_exiftool', change_profile):
            with self.assertRaisesRegex(ValueError, 'color|metadata|ICC'):
                self.execute(contract)
        self.assertFalse(Path(contract.images[0].output.path).exists())

    def test_unexpected_added_icc_is_rejected_before_publication(self):
        subprocess.run(
            [self.exiftool, '-overwrite_original', '-ICC_Profile=',
             str(self.source)],
            check=True, capture_output=True, timeout=15,
        )
        self.assertEqual(color_profiles(self.source), [])
        contract = self.contract()
        original = kim_metadata_execution.write_exiftool

        def add_profile(snapshot, output, assignments):
            original(snapshot, output, assignments)
            subprocess.run(
                [self.exiftool, '-overwrite_original',
                 f'-ICC_Profile<={self.profile}', str(output)],
                check=True, capture_output=True, timeout=15,
            )

        with patch.object(kim_metadata_execution, 'write_exiftool', add_profile):
            with self.assertRaisesRegex(ValueError, 'color|metadata|ICC'):
                self.execute(contract)
        self.assertFalse(Path(contract.images[0].output.path).exists())

    def test_malformed_staged_icc_is_rejected_before_publication(self):
        contract = self.contract()
        original = kim_metadata_execution.write_exiftool

        def corrupt_profile(snapshot, output, assignments):
            original(snapshot, output, assignments)
            data = bytearray(Path(output).read_bytes())
            marker = data.find(b'ICC_PROFILE\x00\x01\x01')
            self.assertGreaterEqual(marker, 0)
            offset = marker + len(b'ICC_PROFILE\x00\x01\x01')
            data[offset:offset + 4] = b'\xff\xff\xff\xff'
            Path(output).write_bytes(data)

        with patch.object(kim_metadata_execution, 'write_exiftool', corrupt_profile):
            with self.assertRaisesRegex(ValueError, 'encoded image|ICC|profile|Warning'):
                self.execute(contract)
        self.assertFalse(Path(contract.images[0].output.path).exists())

    def test_profile_change_after_scope_inspection_is_rejected(self):
        webp = self.root / 'source.webp'
        subprocess.run(
            [self.magick, str(self.source), str(webp)],
            check=True, capture_output=True, timeout=15,
        )
        subprocess.run(
            [self.exiftool, '-overwrite_original',
             '-XMP-dc:Title=Existing title', str(webp)],
            check=True, capture_output=True, timeout=15,
        )
        self.source = webp
        self.assertTrue(color_profiles(self.source))
        contract = self.contract('caption')
        original = kim_metadata_execution.image_fingerprint
        changed = []

        def change_after_decode(path):
            result = original(path)
            if Path(path).name.startswith('output.') and not changed:
                subprocess.run(
                    [self.exiftool, '-overwrite_original',
                     '-ICC_Profile=', str(path)],
                    check=True, capture_output=True, timeout=15,
                )
                changed.append(True)
            return result

        with patch.object(kim_metadata_execution, 'image_fingerprint', change_after_decode):
            with self.assertRaisesRegex(ValueError, 'color|profile|changed'):
                self.execute(contract)
        self.assertTrue(changed)
        self.assertFalse(Path(contract.images[0].output.path).exists())

    def test_profile_change_during_color_progress_is_rejected(self):
        webp = self.root / 'source.webp'
        subprocess.run(
            [self.magick, str(self.source), str(webp)],
            check=True, capture_output=True, timeout=15,
        )
        subprocess.run(
            [self.exiftool, '-overwrite_original',
             '-XMP-dc:Title=Existing title', str(webp)],
            check=True, capture_output=True, timeout=15,
        )
        self.source = webp
        contract = self.contract('caption')
        changed = []

        def on_stage(label):
            if label != 'Verifying embedded color profiles':
                return
            output, = self.output_dir.glob('.kimng-stage.*/output.webp')
            subprocess.run(
                [self.exiftool, '-overwrite_original',
                 '-ICC_Profile=', str(output)],
                check=True, capture_output=True, timeout=15,
            )
            changed.append(True)

        with inspection_context(progress=on_stage):
            with self.assertRaisesRegex(ValueError, 'color|profile|changed'):
                self.execute(contract)
        self.assertTrue(changed)
        self.assertFalse(Path(contract.images[0].output.path).exists())

    def test_source_profile_change_after_inventory_is_rejected(self):
        webp = self.root / 'source.webp'
        subprocess.run(
            [self.magick, str(self.source), str(webp)],
            check=True, capture_output=True, timeout=15,
        )
        subprocess.run(
            [self.exiftool, '-overwrite_original',
             '-XMP-dc:Title=Existing title', str(webp)],
            check=True, capture_output=True, timeout=15,
        )
        self.source = webp
        self.assertTrue(color_profiles(self.source))
        contract = self.contract('caption')
        changed = []

        def on_stage(label):
            if label != 'Verifying embedded color profiles':
                return
            snapshot, = self.output_dir.glob('.kimng-stage.*/source.webp')
            subprocess.run(
                [self.exiftool, '-overwrite_original',
                 '-ICC_Profile=', str(snapshot)],
                check=True, capture_output=True, timeout=15,
            )
            changed.append(True)

        with inspection_context(progress=on_stage):
            with self.assertRaisesRegex(
                ValueError, 'Private source changed during verification'
            ):
                self.execute(contract)

        self.assertTrue(changed)
        self.assertFalse(Path(contract.images[0].output.path).exists())

    def test_duplicate_png_profile_representations_are_preserved(self):
        png = self.root / 'source.png'
        subprocess.run(
            [self.magick, str(self.source), str(png)],
            check=True, capture_output=True, timeout=15,
        )
        self.source = png
        expected = color_profiles(self.source)
        self.assertEqual(len(expected), 2)
        contract = self.contract()
        self.assertTrue(self.execute(contract))
        self.assertEqual(
            color_profiles(Path(contract.images[0].output.path)), expected,
        )

    def test_absent_profile_remains_absent(self):
        subprocess.run(
            [self.exiftool, '-overwrite_original', '-ICC_Profile=',
             str(self.source)],
            check=True, capture_output=True, timeout=15,
        )
        self.assertEqual(color_profiles(self.source), [])
        contract = self.contract()
        self.assertTrue(self.execute(contract))
        self.assertEqual(
            color_profiles(Path(contract.images[0].output.path)), [],
        )

    def test_unreviewed_metadata_is_rejected_before_publication(self):
        contract = self.contract()
        original = kim_metadata_execution.write_exiftool

        def change_metadata(snapshot, output, assignments):
            original(snapshot, output, assignments)
            subprocess.run(
                [self.exiftool, '-overwrite_original',
                 '-XMP-dc:Description=unreviewed', str(output)],
                check=True, capture_output=True, timeout=15,
            )

        with patch.object(kim_metadata_execution, 'write_exiftool', change_metadata):
            with self.assertRaisesRegex(ValueError, 'Unapproved embedded metadata change'):
                self.execute(contract)
        self.assertFalse(Path(contract.images[0].output.path).exists())

    def test_failed_combined_inspection_cleans_stage(self):
        contract = self.contract()
        real = kim_metadata_reader.run_process

        def fail_output(args, *other, **options):
            if '-ICC_Profile' in args and '-all:all' in args:
                return subprocess.CompletedProcess(args, 1, b'', b'ICC read failed')
            return real(args, *other, **options)

        with patch.object(kim_metadata_reader, 'run_process', fail_output):
            with self.assertRaisesRegex(ValueError, 'ICC read failed'):
                self.execute(contract)
        self.assertFalse(Path(contract.images[0].output.path).exists())
        self.assertFalse(list(self.output_dir.glob('.kimng-stage.*')))

    def test_cancelled_combined_inspection_cleans_stage(self):
        contract = self.contract()
        real = kim_metadata_reader.run_process

        def cancel_output(args, *other, **options):
            if '-ICC_Profile' in args and '-all:all' in args:
                raise ProcessCancelled('Image processing cancelled')
            return real(args, *other, **options)

        with patch.object(kim_metadata_reader, 'run_process', cancel_output):
            with self.assertRaises(ProcessCancelled):
                self.execute(contract)
        self.assertFalse(Path(contract.images[0].output.path).exists())
        self.assertFalse(list(self.output_dir.glob('.kimng-stage.*')))


if __name__ == '__main__':
    unittest.main()
