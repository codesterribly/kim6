"""Regression tests for Dolphin error dialogs and email cancellation."""

import unittest
from pathlib import Path

from support import Workspace


class DolphinUIAuditTests(unittest.TestCase):

    def setUp(self):
        self.w = Workspace()
        self.addCleanup(self.w.close)



    def test_invalid_option_shows_gui_error_and_preserves_cli_stderr(self):
        source = self.w.ppm("input/photo.ppm")
        before = self.w.observe(source)
        self.w.env["WAYLAND_DISPLAY"] = "wayland-test"

        result = self.w.dispatch("resize", "--what", source)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("resize: unknown option --what", result.stderr)

        dialogs = [
            call for call in result.calls
            if call["tool"] == "kdialog"
            and "--error" in call["argv"]
        ]
        self.assertEqual(len(dialogs), 1)
        self.assertIn("resize: unknown option --what", dialogs[0]["argv"])
        self.assertEqual(self.w.observe(source), before)




    def test_file_independent_actions_handle_multiselection(self):
        """One informational invocation for a multi-image selection."""
        import configparser
        import shlex

        menu = (
            Path(__file__).resolve().parents[1]
            / "src/kim_settingsabout.desktop.in"
        )

        parser = configparser.RawConfigParser()
        parser.optionxform = str
        self.assertTrue(parser.read(menu, encoding="utf-8"))

        routes = {
            "010Settings": "settings",
            "020About": "about",
            "030License": "license",
            "040Manual": "manual",
        }

        for action_id, route in routes.items():
            with self.subTest(action=action_id):
                command = parser.get(
                    f"Desktop Action {action_id}", "Exec"
                )
                self.assertEqual(
                    shlex.split(command),
                    ["kim_all", route, "--", "%F"],
                )


if __name__ == "__main__":
    unittest.main()
