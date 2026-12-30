import ast
from pathlib import Path
import subprocess
import sys
import unittest

BIN_DIR = Path(__file__).resolve().parents[1] / 'src' / 'bin'


class IconCoreHeadlessBoundaryTests(unittest.TestCase):
    def test_no_top_level_pyside6_imports_in_icon_core(self):
        source = (BIN_DIR / 'kim_icon_core.py').read_text(encoding='utf-8')
        tree = ast.parse(source, filename='kim_icon_core.py')
        top_qt = []
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == 'PySide6' or alias.name.startswith('PySide6.'):
                        top_qt.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ''
                if mod == 'PySide6' or mod.startswith('PySide6.'):
                    top_qt.append(mod)
        self.assertEqual(top_qt, [])

    def test_import_icon_core_without_pyside6_when_svg_is_headless(self):
        # Stub kim_svg so this test qualifies kim_icon_core independently of
        # Assignment 86C-1 (which removes kim_svg's own top-level PySide6 import).
        script = f"""
import sys, types

class _BlockQt:
    def find_spec(self, name, path, target=None):
        if name == 'PySide6' or name.startswith('PySide6.'):
            raise ImportError(f'Blocked {{name}}')
        return None

sys.meta_path.insert(0, _BlockQt())
sys.modules['kim_svg'] = types.SimpleNamespace(
    PNG_MAGIC=b'\\x89PNG\\r\\n\\x1a\\n',
)
sys.path.insert(0, {str(BIN_DIR)!r})

import kim_icon_core as core

loaded_qt = sorted(
    m for m in sys.modules
    if m == 'PySide6' or m.startswith('PySide6.') or m.startswith('shiboken')
)
assert not loaded_qt, f'Unexpected Qt modules loaded: {{loaded_qt}}'
assert core.Settings().platforms == ('website',)
assert core.WEBSITE_SIZES == (16, 32, 96)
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
