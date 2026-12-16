"""Regression coverage for shared headless application foundations."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kim_selection import selected_sources
from kim_translation import N_, tr


class SharedFoundationTests(unittest.TestCase):

    def test_selection_order_and_directory_admission(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            first = root / "first.jpg"
            second = root / "second.png"

            first.write_bytes(b"fixture")
            second.write_bytes(b"fixture")

            nested = root / "nested"
            nested.mkdir()

            deeper = nested / "third.jpg"
            deeper.write_bytes(b"fixture")

            alias = root / "alias.jpg"
            alias.symlink_to(first)

            directory_alias = root / "directory-alias"
            directory_alias.symlink_to(nested)

            missing = root / "missing.jpg"

            result = list(selected_sources([
                first, first, root, alias,
                directory_alias, missing,
            ]))

            self.assertEqual(result, [
                (str(first), False),
                (str(second), True),
                (str(missing), False),
            ])

            self.assertEqual(
                list(selected_sources([nested])),
                [(str(deeper), True)],
            )

    def test_headless_imports_do_not_load_qt(self):
        for module in (
            "kim_translation",
            "kim_metadata_sources",
            "kim_health_inspection",
            "kim_health_sidecars",
        ):
            with self.subTest(module=module):
                subprocess.run([
                    sys.executable, "-c",
                    f"import {module}; import sys; "
                    "assert not any("
                    "x.startswith('PySide6') "
                    "for x in sys.modules)",
                ], check=True)

    def test_collection_ui_does_not_load_image_health(self):
        subprocess.run([
            sys.executable, "-c",
            "import kim_collection_ui; import sys; "
            "assert 'kim_extensions_dialog' "
            "not in sys.modules",
        ], check=True)

    def test_translation_helpers(self):
        message = "KIMng shared foundation regression fixture"

        self.assertEqual(N_(message), message)
        self.assertIsInstance(tr(message), str)

    def test_graphical_metadata_settings_remain_available(self):
        from kim_metadata_sources import _metadata_settings

        settings = _metadata_settings()

        self.assertEqual(settings.organizationName(), "KIMng")
        self.assertEqual(settings.applicationName(), "MetadataTools")


if __name__ == "__main__":
    unittest.main()
