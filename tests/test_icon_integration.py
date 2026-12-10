"""Exercise the managed payload, dispatcher, and runtime probes without installing."""

from configparser import ConfigParser
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_installation_inventory import ROOT, inventory


class IconIntegrationTests(unittest.TestCase):
    def test_dispatcher_preserves_source_candidates(self):
        with tempfile.TemporaryDirectory(prefix='kimng runtime ü (icons) ') as temporary:
            base = Path(temporary)
            runtime = base / 'kimng' / 'bin'
            runtime.mkdir(parents=True)
            dispatcher = runtime / 'kim_all'
            shutil.copy2(ROOT / 'src/bin/kim_all', dispatcher)
            (runtime / 'kim_icon_dialog.py').write_text(
                'import json, sys\nprint(json.dumps(sys.argv[1:]))\n', encoding='utf-8')
            env = {**os.environ, 'DISPLAY': '', 'WAYLAND_DISPLAY': ''}
            source = str(base / 'Étude (source).svg')

            def run(*args):
                return subprocess.run([dispatcher, 'icons', *args], text=True,
                                      capture_output=True, env=env, timeout=10)

            result = run('--', source)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), ['--', source])
            result = run()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), ['--'])
            alternate = str(base / 'extra.png')
            result = run('--', source, alternate)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                json.loads(result.stdout), ['--', source, alternate]
            )

    def test_dispatcher_rejects_content_before_opening_the_dialog(self):
        try:
            import PySide6.QtWidgets
        except ImportError:
            self.skipTest('PySide6 Qt Widgets is unavailable')
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'Not an image.svg'
            path.write_text('%PDF-1.7\n', encoding='ascii')
            env = {**os.environ, 'DISPLAY': '', 'WAYLAND_DISPLAY': '', 'QT_QPA_PLATFORM': 'offscreen'}
            result = subprocess.run([ROOT / 'src/bin/kim_all', 'icons', '--', path],
                                    env=env, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('Create an icon set', result.stderr)
        self.assertIn('SVG', result.stderr)

    def test_dependency_report_is_read_only_and_checks_namespace_capability(self):
        with tempfile.TemporaryDirectory() as temporary:
            prefix = Path(temporary) / 'unused'
            release = Path(temporary) / 'os-release'
            release.write_text('ID=fedora\n', encoding='ascii')
            env = {**os.environ, 'KIMNG_OS_RELEASE_FILE': str(release),
                   'KIMNG_AUTO_INSTALL_DEPS': '1'}
            result = subprocess.run([ROOT / 'install.sh', '--check-dependencies', '--prefix', prefix],
                                    env=env, text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(prefix.exists())
        self.assertRegex(result.stdout, r'(?m)^Package manager:\s+dnf\s*$')
        for capability in ('tinycss2', 'resvg',
                           'Bubblewrap', 'prlimit', 'Qt ICO', 'Qt ICNS'):
            self.assertIn(capability, result.stdout)
        self.assertNotRegex(
            result.stdout,
            r'^Isolated resvg[^\n]+$',
        )
        self.assertIn('resvg', result.stdout)
        self.assertIn('SVG rendering', result.stdout)
        self.assertNotIn('Provisioning optional dependency', result.stdout)

    def test_managed_worker_renders_svg_from_its_sibling_module(self):
        try:
            import PySide6.QtGui
            import tinycss2
            if not shutil.which('resvg'):
                raise OSError('resvg is unavailable')
        except (ImportError, OSError, AttributeError) as exc:
            self.skipTest(f'Advanced SVG runtime is unavailable: {exc}')

        modules = {'core', 'dialog', 'formats', 'widgets'}
        files, _, _ = inventory()
        expected = {(f'src/bin/kim_icon_{name}.py', f'bin/kim_icon_{name}.py', '0644')
                    for name in modules}
        self.assertEqual({row for row in files if row[0].startswith('src/bin/kim_icon_')}, expected)
        self.assertIn(
            ('src/bin/kim_svg.py', 'bin/kim_svg.py', '0644'),
            files,
        )
        with tempfile.TemporaryDirectory(prefix='kimng payload é ') as temporary:
            base = Path(temporary)
            for source, destination, mode in files:
                if not destination.startswith('bin/'):
                    continue
                path = base / 'kimng' / destination
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / source, path)
                path.chmod(int(mode, 8))
            artwork = base / 'Icône (source).svg'
            artwork.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32">'
                '<style>rect {fill: red}</style><rect width="32" height="32"/></svg>',
                encoding='utf-8')
            runtime = base / 'kimng/bin'
            result = subprocess.run([sys.executable, '-IB', '-c', """
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from kim_icon_core import plan, preview_source
from kim_svg import decoded_image

planned = plan(Path(sys.argv[2]))
assert planned.source.vector.backend == 'resvg', planned.source.vector.backend
image = decoded_image(preview_source(planned, edge=16), b'png')
assert image.pixelColor(8, 8).name() == '#ff0000'
""", runtime, artwork], cwd=base, text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_managed_publication_includes_icon_generator(self):
        _, menus, _ = inventory()

        self.assertIn('kim_createpublish.desktop', menus)
        self.assertNotIn('kim_publication_icons.desktop', menus)

        publication = ConfigParser(interpolation=None)
        publication.read(
            ROOT / 'src/kim_createpublish.desktop.in',
            encoding='utf-8',
        )

        entry = publication['Desktop Entry']

        self.assertEqual(
            entry['_X-KDE-Submenu'],
            'KIMng - Create/Publish',
        )

        self.assertEqual(
            entry['X-KIMng-Managed'],
            'true',
        )

        self.assertEqual(
            entry['MimeType'],
            'image/*;application/x-photoshop;application/pdf;',
        )

        self.assertNotIn('ExcludeServiceTypes', entry)
        self.assertNotIn('X-KDE-RequiredNumberOfUrls', entry)

        declared = entry['Actions'].rstrip(';').split(';')

        self.assertEqual(len(declared), 9)

        self.assertEqual(
            len(declared),
            len(set(declared)),
        )

        actions = [
            publication['Desktop Action ' + identifier]
            for identifier in declared
        ]

        icons = [
            action for action in actions
            if action['Exec'] == 'python3 kim_icon_dialog.py -- %F'
        ]

        self.assertEqual(len(icons), 1)

        self.assertEqual(
            icons[0]['_Name'],
            'Create an icon set…',
        )
