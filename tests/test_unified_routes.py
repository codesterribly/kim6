"""Validate installed menu routes and shared runtime ownership."""

from pathlib import Path
import re
import shlex
import subprocess
import unittest

from kim_desktop_exec import DIRECT_MODULES
from test_installation_inventory import inventory

ROOT = Path(__file__).resolve().parents[1]


class RouteTests(unittest.TestCase):
    def test_all_current_desktop_routes_and_translation_hooks(self):
        files, menus, _ = inventory()
        installed = {
            (source, destination)
            for source, destination, _ in files
        }

        dispatcher = (ROOT / "src/bin/kim_all").read_text()
        direct_modules = set()
        dispatcher_routes = set()

        templates = sorted(
            (ROOT / "src").glob("kim_*.desktop.in")
        )

        self.assertTrue(templates)

        for path in templates:
            self.assertIn(
                path.name.removesuffix(".in"),
                menus,
            )

            sections = re.split(
                r"\n(?=\[Desktop Action )",
                path.read_text(),
            )

            declared = next(
                line.split("=", 1)[1].strip(";").split(";")
                for line in sections[0].splitlines()
                if line.startswith("Actions=")
            )

            actual = []

            for section in sections[1:]:
                action = section.split("]", 1)[0].removeprefix(
                    "[Desktop Action "
                )
                actual.append(action)

                if action == "_SEPARATOR_":
                    continue

                with self.subTest(
                    menu=path.name,
                    action=action,
                ):
                    lines = section.splitlines()

                    commands = [
                        line[5:]
                        for line in lines
                        if line.startswith("Exec=")
                    ]

                    self.assertEqual(len(commands), 1)
                    args = shlex.split(commands[0])

                    self.assertGreaterEqual(len(args), 2)
                    self.assertTrue(
                        any(
                            line.startswith("_Name=")
                            and line[6:].strip()
                            for line in lines
                        )
                    )

                    self.assertEqual(args[-2:], ["--", "%F"])

                    if args[0] == "python3":
                        module = args[1]
                        direct_modules.add(module)

                        self.assertIn(module, DIRECT_MODULES)
                        self.assertTrue(
                            (ROOT / "src/bin" / module).is_file()
                        )
                        self.assertIn(
                            ("src/bin/" + module, "bin/" + module),
                            installed,
                        )

                    elif args[0] == "kim_all":
                        route = args[1]
                        dispatcher_routes.add(route)

                        self.assertRegex(
                            dispatcher,
                            r"(?m)^\s+" + re.escape(route) + r"\)",
                        )

                        self.assertIn(
                            ("src/bin/kim_all", "bin/kim_all"),
                            installed,
                        )

                    else:
                        self.fail(
                            f"Unrecognized menu launcher: {args[0]}"
                        )

            self.assertCountEqual(
                [a for a in declared if a != "_SEPARATOR_"],
                [a for a in actual if a != "_SEPARATOR_"],
                path.name,
            )

            self.assertEqual(set(declared), set(actual))

        self.assertEqual(direct_modules, set(DIRECT_MODULES))
        self.assertEqual(
            dispatcher_routes,
            {
                "about",
                "inspectintegrity",
                "license",
                "live-photo",
                "manual",
                "settings",
            },
        )

    def test_generated_dispatcher_block_matches_action_specs(self):
        result = subprocess.run(
            [
                "python3",
                "-B",
                str(ROOT / "tools/render_desktop_menus.py"),
                "--check-dispatch",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("49 actions", result.stdout)

    def test_unified_dates_menu_has_installed_controller(self):
        path = ROOT / "src/kim_metadataorganize.desktop.in"
        source = path.read_text()

        sections = re.split(
            r"\n(?=\[Desktop Action )",
            source,
        )

        date_sections = [
            section
            for section in sections[1:]
            if "_Name=Set dates…" in section.splitlines()
        ]

        self.assertEqual(len(date_sections), 1)

        self.assertIn(
            "Exec=python3 kim_date_dialog.py capturedate "
            "--mode unified --interactive -- %F",
            date_sections[0].splitlines(),
        )

        self.assertIn("image/*;", source)
        self.assertIn("application/x-photoshop;", source)

    def test_shared_helpers_are_all_installed_and_uninstalled(self):
        files, _, retired = inventory()

        pairs = {
            (source, destination)
            for source, destination, _ in files
        }

        helpers = (
            "kim_ui",
            "kim_date_tools",
            "kim_date_dialog",
            "kim_filename",
            "kim_job",
            "kim_action_dialog",
        )

        for name in helpers:
            with self.subTest(helper=name):
                relative = "bin/" + name + ".py"
                self.assertIn(
                    ("src/" + relative, relative),
                    pairs,
                )
                self.assertNotIn(relative, retired)

        for name in ("install.sh", "uninstall.sh"):
            script = (ROOT / name).read_text()

            self.assertIn(
                'source "$SOURCE_DIR/tools/install_inventory.sh"',
                script,
            )

            result = subprocess.run(
                ["bash", "-n", str(ROOT / name)],
                capture_output=True,
                text=True,
            )

            self.assertEqual(
                result.returncode, 0, result.stderr
            )

        uninstall = (ROOT / "uninstall.sh").read_text()

        self.assertIn(
            '"${runtime_files[@]}" "${retired_runtime_files[@]}"',
            uninstall,
        )


if __name__ == "__main__":
    unittest.main()
