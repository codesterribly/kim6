"""KIMng must never manage system dependency packages."""

import ast
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class InstallerPackagePolicyTests(unittest.TestCase):
    def test_installer_has_no_automatic_provisioning_interface(self):
        source = (ROOT / "install.sh").read_text()

        for forbidden in (
            "KIMNG_AUTO_INSTALL_DEPS",
            "provision_cmd",
            "can_provision",
            "provision_reply",
            "jpegtran_missing",
            "sudo -n",
            "apt-get install",
            "Provisioning optional dependency",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_distribution_package_recommendations_remain(self):
        source = (ROOT / "install.sh").read_text()

        for expected in (
            "apt:jpegtran",
            "dnf:jpegtran",
            "pacman:jpegtran",
            "sudo apt install",
            "sudo dnf install",
            "sudo pacman -S",
            "kimng_probe_dependency",
            "kimng_suggest_package",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, source)

    def test_no_direct_package_manager_execution(self):
        scripts = (
            ROOT / "install.sh",
            ROOT / "uninstall.sh",
            ROOT / "src/bin/kim_dependencies.sh",
        )

        command = re.compile(
            r"^\s*(?:command\s+|exec\s+)?"
            r"(?:sudo\s+)?"
            r"(?:apt(?:-get)?|dnf|pacman|zypper|pkcon|pip3?)"
            r"\s+"
            r"(?:install|upgrade|update|remove|purge|-S|-R)"
            r"(?:\s|$)",
            re.MULTILINE,
        )

        for path in scripts:
            with self.subTest(path=path.name):
                self.assertIsNone(
                    command.search(path.read_text())
                )

    def test_dependency_report_does_not_execute_package_manager(self):
        with tempfile.TemporaryDirectory(
            prefix="kimng-package-policy-"
        ) as temporary:
            root = Path(temporary)
            commands = root / "bin"
            commands.mkdir()

            log = root / "package-manager-called"
            prefix = root / "unused-prefix"

            for name in (
                "sudo", "apt", "apt-get", "dnf",
                "pacman", "zypper", "pkcon",
                "pip", "pip3",
            ):
                shim = commands / name

                shim.write_text(
                    "#!/bin/sh\n"
                    'printf "%s\\n" "$0 $*" '
                    '>> "$KIM_TEST_PACKAGE_LOG"\n'
                    "exit 97\n"
                )

                shim.chmod(0o755)

            for override in (None, "0", "1", "yes", "no"):
                with self.subTest(legacy_override=override):
                    env = dict(os.environ)

                    env["PATH"] = (
                        str(commands)
                        + os.pathsep
                        + env["PATH"]
                    )

                    env["KIM_TEST_PACKAGE_LOG"] = str(log)
                    env["NO_COLOR"] = "1"

                    env.pop("KIMNG_AUTO_INSTALL_DEPS", None)

                    if override is not None:
                        env["KIMNG_AUTO_INSTALL_DEPS"] = override

                    result = subprocess.run(
                        [
                            "bash",
                            str(ROOT / "install.sh"),
                            "--check-dependencies",
                            "--prefix",
                            str(prefix),
                        ],
                        cwd=ROOT,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=60,
                    )

                    self.assertEqual(
                        result.returncode, 0, result.stderr
                    )

                    self.assertFalse(
                        log.exists(),
                        log.read_text() if log.exists() else "",
                    )

                    self.assertFalse(prefix.exists())


if __name__ == "__main__":
    unittest.main()
