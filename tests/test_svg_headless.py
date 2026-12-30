import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from metadata_integrity import sha256_noatime

BIN_DIR = Path(__file__).resolve().parents[1] / 'src' / 'bin'


class SvgHeadlessBoundaryTests(unittest.TestCase):
    def test_import_and_qualify_without_pyside6(self):
        script = f"""
import sys

class _BlockQt:
    def find_spec(self, name, path, target=None):
        if name == 'PySide6' or name.startswith('PySide6.'):
            raise ImportError(f'Blocked {{name}}')
        return None

sys.meta_path.insert(0, _BlockQt())
sys.path.insert(0, {str(BIN_DIR)!r})

import kim_svg as svg

loaded_qt = sorted(
    m for m in sys.modules
    if m == 'PySide6' or m.startswith('PySide6.') or m.startswith('shiboken')
)
assert not loaded_qt, f'Unexpected Qt modules loaded: {{loaded_qt}}'

simple = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="32" '
    b'viewBox="0 0 64 32"><rect x="0" y="0" width="64" height="32" '
    b'fill="#336699"/></svg>'
)
qualified = svg.qualify(simple)
assert (qualified.width, qualified.height) == (64.0, 32.0)
assert qualified.passthrough is not None

styled = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50">'
    b'<style>rect {{ fill: #123456; }}</style>'
    b'<rect width="100" height="50"/></svg>'
)
qualified_css = svg.qualify(styled)
assert (qualified_css.width, qualified_css.height) == (100.0, 50.0)
assert qualified_css.passthrough is None

rejected = [
    b'<svg xmlns="http://www.w3.org/2000/svg"><rect></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
    b'<script>alert(1)</script></svg>',
    b'<!DOCTYPE svg><svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>',
    b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
    b'<image href="https://example.com/a.png"/></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" onload="x()"/>',
    b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
    b'<style>:root {{ fill: red; }}</style></svg>',
]
for payload in rejected:
    try:
        svg.qualify(payload)
    except svg.SvgError:
        pass
    else:
        raise AssertionError(f'Expected SvgError for {{payload!r}}')

assert svg.PNG_MAGIC == b'\\x89PNG\\r\\n\\x1a\\n'
assert b'IHDR' in svg.PNG_CHUNKS
assert not any(
    m == 'PySide6' or m.startswith('PySide6.') or m.startswith('shiboken')
    for m in sys.modules
)
"""
        result = subprocess.run(
            [sys.executable, '-B', '-c', script],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_verify_conversion_source_preserves_identity_and_timestamps(self):
        with tempfile.TemporaryDirectory(prefix='kimng-svg-headless-') as tmp:
            root = Path(tmp)
            source = root / 'sample.svg'
            source.write_bytes(
                b'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32">'
                b'<rect width="32" height="32" fill="#0088ff"/></svg>'
            )
            os.utime(source, ns=(10**18, 15 * 10**17))
            before_stat = source.lstat()
            before_sha = sha256_noatime(source)
            identity = [
                before_stat.st_dev,
                before_stat.st_ino,
                before_stat.st_size,
                before_stat.st_atime_ns,
                before_stat.st_mtime_ns,
                before_stat.st_ctime_ns,
                before_stat.st_mode,
            ]
            ident_file = root / 'sample.identity'
            ident_file.write_text(json.dumps(identity))

            result = subprocess.run(
                [
                    sys.executable, '-B',
                    str(BIN_DIR / 'kim_svg.py'),
                    'verify-conversion-source',
                    str(source),
                    str(ident_file),
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

            after_stat = source.lstat()
            self.assertEqual(sha256_noatime(source), before_sha)
            self.assertEqual(after_stat.st_size, before_stat.st_size)
            self.assertEqual(after_stat.st_atime_ns, before_stat.st_atime_ns)
            self.assertEqual(after_stat.st_mtime_ns, before_stat.st_mtime_ns)
            self.assertEqual(after_stat.st_ctime_ns, before_stat.st_ctime_ns)


if __name__ == '__main__':
    unittest.main()
