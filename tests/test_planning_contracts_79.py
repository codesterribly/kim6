from dataclasses import asdict, fields
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from kim_metadata_execution_plan import Target
from kim_metadata_sources import TargetIdentity
from kim_process import source_token
from kim_source_advisories import source_identity

BIN_DIR = Path(__file__).resolve().parents[1] / 'src' / 'bin'


class SharedPlanningContractTests(unittest.TestCase):
    def test_metadata_target_reuses_target_identity(self):
        self.assertIs(Target, TargetIdentity)
        self.assertEqual(
            [f.name for f in fields(Target)],
            ['source', 'source_path', 'qualified_tag', 'language', 'entry_keys', 'is_new'],
        )
        sample = Target('EXIF', '/tmp/a.jpg', 'IFD0:Artist', 'en', ('k1',), False)
        self.assertEqual(
            asdict(sample),
            {
                'source': 'EXIF',
                'source_path': '/tmp/a.jpg',
                'qualified_tag': 'IFD0:Artist',
                'language': 'en',
                'entry_keys': ('k1',),
                'is_new': False,
            },
        )
        self.assertTrue(sample.key)
        self.assertIn('en', sample.display)

    def test_source_advisories_identity_matches_source_token_and_rejects_hardlinks(self):
        with tempfile.TemporaryDirectory(prefix='kimng-79-src-id-') as tmp:
            root = Path(tmp)
            regular = root / 'photo.jpg'
            regular.write_bytes(b'abc')
            self.assertEqual(
                source_identity(regular),
                list(source_token(os.lstat(regular))),
            )

            link = root / 'photo_link.jpg'
            os.link(regular, link)
            with self.assertRaises(ValueError):
                source_identity(regular)
            with self.assertRaises(ValueError):
                source_identity(link)

            symlink = root / 'photo_sym.jpg'
            os.symlink(regular, symlink)
            with self.assertRaises(ValueError):
                source_identity(symlink)

    def test_headless_imports_without_pyside6(self):
        script = f"""
import sys

class _BlockQt:
    def find_spec(self, name, path, target=None):
        if name == 'PySide6' or name.startswith('PySide6.'):
            raise ImportError(f'Blocked {{name}}')
        return None

sys.meta_path.insert(0, _BlockQt())
sys.path.insert(0, {str(BIN_DIR)!r})

import kim_plan_validation
import kim_destination
import kim_composition_planning
import kim_metadata_execution_plan
import kim_metadata_sources
import kim_source_advisories

assert kim_metadata_execution_plan.Target is kim_metadata_sources.TargetIdentity
loaded_qt = sorted(
    m for m in sys.modules
    if m == 'PySide6' or m.startswith('PySide6.') or m.startswith('shiboken')
)
assert not loaded_qt, f'Unexpected Qt modules loaded: {{loaded_qt}}'
"""
        result = subprocess.run(
            [sys.executable, '-B', '-c', script],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)


if __name__ == '__main__':
    unittest.main()
