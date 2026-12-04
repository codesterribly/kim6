"""Contract tests for the installed unified Dolphin entry point."""
from pathlib import Path
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from support import Workspace


ROOT = Path(__file__).resolve().parents[1]
MENU_TEMPLATES = sorted((ROOT / "src").glob("kim_*.desktop.in"))


def action_entries(path):
    text = path.read_text(encoding="utf-8")
    entries = []
    for section in re.split(r"\n(?=\[Desktop Action )", text):
        if section.startswith("[Desktop Action "):
            action_id = section.split("]", 1)[0][len("[Desktop Action "):]
            exec_line = next((line[5:] for line in section.splitlines() if line.startswith("Exec=")), "")
            name_line = next((line for line in section.splitlines() if line.startswith(("Name=", "_Name="))), "")
            entries.append((action_id, exec_line, name_line))
    return entries


class MenuContractTests(unittest.TestCase):
    def test_each_menu_action_uses_unified_dispatcher_and_local_argument_boundary(self):
        self.assertEqual(12, len(MENU_TEMPLATES))
        entries = [entry for path in MENU_TEMPLATES for entry in action_entries(path)]
        self.assertGreater(len(entries), 60)
        for path in MENU_TEMPLATES:
            text = path.read_text(encoding="utf-8")
            declared = next(line.split("=", 1)[1].rstrip(";").split(";") for line in text.splitlines()
                            if line.startswith("Actions="))
            defined = [action_id for action_id, _, _ in action_entries(path)]
            # Actions= determines menu order; group order may differ.
            self.assertEqual(set(declared), set(defined),
                             f"{path.name}: referenced and defined action IDs must match")
            self.assertEqual(len(declared), len(set(declared)) + declared.count("_SEPARATOR_") - int("_SEPARATOR_" in declared),
                             f"{path.name}: only KDE separators may be reused")
            self.assertEqual(len(defined), len(set(defined)), f"{path.name}: duplicate action IDs")
        for action_id, command, label in entries:
            if action_id == '_SEPARATOR_':
                self.assertFalse(command, 'KDE separators must not execute commands')
                continue
            with self.subTest(action=action_id):
                self.assertTrue(command, f"{action_id} has no Exec")
                self.assertRegex(command, r"(?:^|/)kim_all(?:\s|$)", command)
                self.assertNotRegex(command, r"\bkim_(?!all\b)[A-Za-z0-9_]*", command)
                executable = shlex.split(command)[0]
                self.assertTrue(executable == "kim_all" or executable.endswith("/kim_all"), command)
                if action_id not in {"Manual", "License", "About"}:
                    self.assertIn("-- %F", command)
                else:
                    self.assertNotIn("%F", command)
                self.assertTrue(label, f"{action_id} has no display label")

    def test_compression_preset_labels_describe_jpeg_quality(self):
        entries = {
            action_id: (command, label)
            for action_id, command, label in action_entries(
                ROOT / "src/kim_convertcompress.desktop.in"
            )
        }
        expected = {
            "160CompressRecommended":
                "python3 kim_compress.py --recommended --interactive -- %F",
            "170CompressMaximum":
                "python3 kim_compress.py --maximum --interactive -- %F",
            "180CompressCustom":
                "python3 kim_compress.py --custom -- %F",
        }
        for action_id, command in expected.items():
            with self.subTest(action=action_id):
                self.assertEqual(command, entries[action_id][0])
                self.assertIn("Compress", entries[action_id][1])
        self.assertEqual(
            3, sum(
                command.startswith("python3 kim_compress.py ")
                for command, _ in entries.values()
            )
        )

    def test_kde_service_menu_actions_have_valid_structure(self):
        validator = shutil.which("desktop-file-validate")
        merge = shutil.which("intltool-merge")
        if not merge:
            self.skipTest("intltool-merge is unavailable")
        with tempfile.TemporaryDirectory(prefix="kimng-desktop-validate-") as temporary:
            for path in MENU_TEMPLATES:
                rendered = Path(temporary) / path.name.removesuffix(".in")
                merged = subprocess.run([merge, "--desktop-style", str(ROOT / "po"), str(path), str(rendered)],
                                        text=True, capture_output=True)
                self.assertEqual(0, merged.returncode, f"{path}: {merged.stdout}{merged.stderr}")
                text = rendered.read_text(encoding="utf-8")
                self.assertIn("Type=Service", text)
                self.assertIn("X-KDE-ServiceTypes=KonqPopupMenu/Plugin", text)
                self.assertIn("X-KDE-Protocol=file", text)
                self.assertIn("Name=KIMng", text)
                if validator:
                    # desktop-file-validate implements the freedesktop
                    # Application Exec/actions schema, while KIO service menus
                    # use Type=Service plus KDE action groups. Keep its result
                    # available in assertion detail when KDE's service format
                    # gains standard-validator support.
                    result = subprocess.run([validator, str(rendered)], text=True, capture_output=True)
                    if result.returncode:
                        self.assertIn('only valid for type "Application"', result.stdout + result.stderr)


class InstallWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="kimng-install-test-")
        self.root = Path(self.temp.name)
        self.data_home = self.root / "xdg data"
        self.prefix = self.data_home / "kio/servicemenus"
        self.prefix.mkdir(parents=True)
        self.env = os.environ.copy()
        self.env.update({"HOME": str(self.root / "home"), "XDG_DATA_HOME": str(self.data_home),
                         "XDG_CACHE_HOME": str(self.root / "xdg cache"),
                         "XDG_CONFIG_HOME": str(self.root / "xdg config"),
                         "KIMNG_INSTALL_PREFIX": str(self.prefix), "LANG": "C", "LC_ALL": "C"})
        Path(self.env["HOME"]).mkdir()
        # Exercise local browser dispatch even when tests are run over SSH.
        for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
            self.env.pop(name, None)

    def tearDown(self):
        self.temp.cleanup()

    def run_install(self):
        return subprocess.run(["bash", str(ROOT / "install.sh"), "--prefix", str(self.prefix)],
                              cwd=ROOT, env=self.env, text=True, capture_output=True)

    def test_fresh_and_repeated_install_only_deploy_unified_runtime(self):
        first = self.run_install()
        self.assertEqual(0, first.returncode, first.stdout + first.stderr)
        runtime = self.prefix / "kimng"
        self.assertTrue((runtime / "bin/kim_all").is_file())
        self.assertTrue(os.access(runtime / "bin/kim_all", os.X_OK))
        self.assertTrue((runtime / "gallery/index.part1").is_file())
        self.assertTrue((runtime / "ABOUT").is_file())
        self.assertTrue((runtime / "INSTALL.md").is_file())
        self.assertTrue((runtime / "docs/index.html").is_file())
        self.assertTrue((runtime / "docs/work.css").is_file())
        self.assertEqual("KIMng runtime\n", (runtime / ".kimng-owned").read_text())
        # Obsolete language catalogs are no longer installed.
        for language in ("de", "es", "fr", "hu", "it", "nl", "zh_TW"):
            translation = runtime / f"locale/{language}/LC_MESSAGES/kimng.mo"
            self.assertFalse(translation.exists(), translation)
        # Read the exact file list and modes used by install.sh.
        inventory_command = (
            'set -euo pipefail; source "$1"; '
            'for index in "${!runtime_files[@]}"; do '
            r'printf "%s\0%s\0" '
            '"${runtime_files[$index]}" '
            '"${runtime_modes[$index]}"; '
            'done'
        )
        inventory_result = subprocess.run(
            ["bash", "-c", inventory_command,
             "bash", str(ROOT / "tools" / "install_inventory.sh")],
            capture_output=True,
            check=True,
        )
        records = inventory_result.stdout.split(b"\0")
        self.assertEqual(b"", records.pop())
        self.assertEqual(0, len(records) % 2)

        manifest = {
            destination.decode("utf-8"): int(mode, 8)
            for destination, mode in zip(
                records[0::2], records[1::2]
            )
        }
        self.assertEqual(len(records) // 2, len(manifest))
        self.assertIn("bin/kim_all", manifest)
        self.assertEqual(0o755, manifest["bin/kim_all"])

        for relative, expected_mode in manifest.items():
            installed = runtime / relative
            with self.subTest(runtime_file=relative):
                self.assertTrue(installed.is_file(), installed)
                self.assertFalse(installed.is_symlink(), installed)
                self.assertEqual(
                    expected_mode,
                    installed.stat().st_mode & 0o777,
                    installed,
                )

        expected_runtime_bin = {
            Path(relative).name
            for relative in manifest
            if Path(relative).parent == Path("bin")
        }
        actual_runtime_bin = {
            path.name
            for path in (runtime / "bin").iterdir()
            if path.name != "__pycache__"
        }
        self.assertEqual(
            expected_runtime_bin,
            actual_runtime_bin,
        )
        self.assertTrue(
            all(
                (runtime / "bin" / name).is_file()
                for name in actual_runtime_bin
            )
        )
        menu_files = list(self.prefix.glob("kim_*.desktop"))
        self.assertEqual({template.name.removesuffix(".in") for template in MENU_TEMPLATES},
                         {path.name for path in menu_files})
        for path in menu_files:
            self.assertNotRegex(path.read_text(), r"Exec=.*\bkim_(?!all\b)[A-Za-z0-9_]*")
        second = self.run_install()
        self.assertEqual(0, second.returncode, second.stdout + second.stderr)
        self.assertEqual(12, len(list(self.prefix.glob("kim_*.desktop"))))
        installed_dispatcher = runtime / "bin/kim_all"
        for menu in self.prefix.glob("kim_*.desktop"):
            for action_id, command, _ in action_entries(menu):
                if action_id == '_SEPARATOR_':
                    self.assertFalse(command, menu.name)
                    continue
                self.assertTrue(command.strip(), f'{menu.name}: {action_id} has no Exec')
                executable = shlex.split(command)[0]
                self.assertEqual(str(installed_dispatcher), executable)
                self.assertTrue(Path(executable).is_file())
        cache_builder = shutil.which("kbuildsycoca6")
        if cache_builder:
            cache = subprocess.run([cache_builder, "--noincremental"], env=self.env,
                                   text=True, capture_output=True, timeout=30)
            self.assertEqual(0, cache.returncode, cache.stdout + cache.stderr)

    def test_default_user_install_uses_xdg_data_home(self):
        tools = self.root / "user id tool"
        tools.mkdir()
        fake_id = tools / "id"
        fake_id.write_text("#!/bin/sh\nprintf '1000\\n'\n")
        fake_id.chmod(0o755)
        result = subprocess.run(["bash", str(ROOT / "install.sh")], cwd=ROOT,
                                env={**self.env, "PATH": f"{tools}:{os.environ['PATH']}"},
                                text=True, capture_output=True)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertTrue((self.data_home / "kio/servicemenus/kimng/bin/kim_all").is_file())

    def test_default_system_install_uses_first_xdg_data_dir(self):
        tools = self.root / "root id tool"
        tools.mkdir()
        fake_id = tools / "id"
        fake_id.write_text("#!/bin/sh\nprintf '0\\n'\n")
        fake_id.chmod(0o755)
        first_data = self.root / "first system data"
        second_data = self.root / "second system data"
        result = subprocess.run(["bash", str(ROOT / "install.sh")], cwd=ROOT,
                                env={**self.env, "PATH": f"{tools}:{os.environ['PATH']}",
                                     "XDG_DATA_DIRS": f"{first_data}:{second_data}"},
                                text=True, capture_output=True)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertTrue((first_data / "kio/servicemenus/kimng/bin/kim_all").is_file())
        self.assertFalse((second_data / "kio/servicemenus").exists())

    def test_installed_service_menus_have_kde_permissions(self):
        result = self.run_install()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        for menu in self.prefix.glob("kim_*.desktop"):
            with self.subTest(menu=menu.name):
                self.assertEqual(0o755, menu.stat().st_mode & 0o777, f"KDE service menu must have mode 0755: {menu}")
        dispatcher = self.prefix / "kimng/bin/kim_all"
        self.assertTrue(dispatcher.stat().st_mode & 0o111, "the unified dispatcher must remain executable")

    def test_installed_about_license_and_manual_use_installed_resources(self):
        result = self.run_install()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        runtime = self.prefix / "kimng"
        tools = self.root / "fake tools"
        tools.mkdir()
        opened = self.root / "opened paths.txt"
        opener = tools / "xdg-open"
        opener.write_text("#!/bin/sh\nprintf '%s\\n' \"$1\" >> \"$KIM_OPEN_LOG\"\n")
        opener.chmod(0o755)
        dialog = tools / "kdialog"
        dialog.write_text("#!/bin/sh\nexit 0\n")
        dialog.chmod(0o755)
        gettext_log = self.root / "gettext-env.txt"
        gettext = tools / "gettext"
        gettext.write_text("#!/bin/sh\nprintf '%s|%s\\n' \"$TEXTDOMAIN\" \"$TEXTDOMAINDIR\" >> \"$KIM_GETTEXT_LOG\"\nprintf '%s' \"$1\"\n")
        gettext.chmod(0o755)
        env = {**self.env, "PATH": f"{tools}:{os.environ['PATH']}", "KIM_OPEN_LOG": str(opened),
               "KIM_GETTEXT_LOG": str(gettext_log)}
        for action in ("about", "license", "manual"):
            opened.unlink(missing_ok=True)
            action_result = subprocess.run([str(runtime / "bin/kim_all"), action], cwd=self.root,
                                           env=env, text=True, capture_output=True, timeout=10)
            self.assertEqual(0, action_result.returncode, action_result.stdout + action_result.stderr)
            if action == "about":
                self.assertIn(f"kimng|{runtime / 'locale'}", gettext_log.read_text())
                continue
            opened_path = Path(opened.read_text().strip())
            self.assertTrue(opened_path.is_file())
            self.assertTrue(opened_path.is_relative_to(runtime))

    def test_install_and_uninstall_preserve_unrelated_files(self):
        unrelated = self.prefix / "kim_personal.desktop"
        unrelated.write_text("user-owned\n")
        result = self.run_install()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        removed = subprocess.run(["bash", str(ROOT / "uninstall.sh"), "--prefix", str(self.prefix)],
                                 cwd=ROOT, env=self.env, text=True, capture_output=True)
        self.assertEqual(0, removed.returncode, removed.stdout + removed.stderr)
        self.assertEqual("user-owned\n", unrelated.read_text())
        self.assertFalse((self.prefix / "kimng").exists())
        self.assertEqual([unrelated], list(self.prefix.glob("kim_*.desktop")))

        repeated = subprocess.run(["bash", str(ROOT / "uninstall.sh"), "--prefix", str(self.prefix)],
                                  cwd=ROOT, env=self.env, text=True, capture_output=True)
        self.assertEqual(0, repeated.returncode, repeated.stdout + repeated.stderr)
        self.assertEqual("user-owned\n", unrelated.read_text())

    def test_upgrade_replaces_known_resources_and_keeps_unknown_files(self):
        installed = self.run_install()
        self.assertEqual(0, installed.returncode, installed.stdout + installed.stderr)
        customized = self.prefix / "kimng/ABOUT"
        unknown = self.prefix / "kimng/my-notes.txt"
        customized.write_text("locally customized About text\n")
        unknown.write_text("keep this file\n")

        upgraded = self.run_install()
        self.assertEqual(0, upgraded.returncode, upgraded.stdout + upgraded.stderr)
        self.assertEqual((ROOT / "ABOUT").read_bytes(), customized.read_bytes())
        self.assertEqual("keep this file\n", unknown.read_text())

    def test_marker_and_dispatcher_identify_runtime_for_reinstall_and_uninstall(self):
        runtime = self.prefix / "kimng"
        (runtime / "bin").mkdir(parents=True)
        shutil.copyfile(ROOT / "src/bin/kim_all", runtime / "bin/kim_all")
        (runtime / ".kimng-owned").write_text("KIMng runtime\n")
        old_about = runtime / "ABOUT"
        old_about.write_text("older KIMng about resource\n")
        user_data = runtime / "user-data.txt"
        user_data.write_text("keep this unrelated file\n")

        installed = self.run_install()
        self.assertEqual(0, installed.returncode, installed.stdout + installed.stderr)
        self.assertEqual((ROOT / "ABOUT").read_bytes(), old_about.read_bytes())
        self.assertEqual("keep this unrelated file\n", user_data.read_text())

        removed = subprocess.run(["bash", str(ROOT / "uninstall.sh"), "--prefix", str(self.prefix)],
                                 cwd=ROOT, env=self.env, text=True, capture_output=True)
        self.assertEqual(0, removed.returncode, removed.stdout + removed.stderr)
        self.assertFalse((runtime / "bin/kim_all").exists())

    def test_install_refuses_symlinked_runtime_without_touching_referent(self):
        external = self.root / "external runtime"
        external.mkdir()
        sentinel = external / "keep.txt"
        sentinel.write_text("outside KIMng\n")
        (self.prefix / "kimng").symlink_to(external, target_is_directory=True)

        result = self.run_install()
        self.assertNotEqual(0, result.returncode)
        self.assertIn("refusing unsafe directory", result.stderr)
        self.assertEqual("outside KIMng\n", sentinel.read_text())
        self.assertTrue((self.prefix / "kimng").is_symlink())
        self.assertFalse(list(self.prefix.rglob("*.tmp.*")))

    def test_uninstall_refuses_symlinked_runtime_without_removing_menus(self):
        external = self.root / "external runtime"
        external.mkdir()
        sentinel = external / "keep.txt"
        sentinel.write_text("outside KIMng\n")
        (self.prefix / "kimng").symlink_to(external, target_is_directory=True)
        menu = self.prefix / "kim_compress.desktop"
        menu.write_text("[Desktop Entry]\nX-KIMng-Managed=true\n")

        result = subprocess.run(["bash", str(ROOT / "uninstall.sh"), "--prefix", str(self.prefix)],
                                cwd=ROOT, env=self.env, text=True, capture_output=True)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("refusing unsafe directory", result.stderr)
        self.assertEqual("outside KIMng\n", sentinel.read_text())
        self.assertEqual("[Desktop Entry]\nX-KIMng-Managed=true\n", menu.read_text())

    def test_uninstall_preserves_unrelated_nested_runtime_symlink(self):
        runtime = self.prefix / "kimng"
        (runtime / "bin").mkdir(parents=True)
        external = self.root / "external resource"
        external.write_text("outside KIMng\n")
        (runtime / ".kimng-owned").write_text("KIMng runtime\n")
        shutil.copyfile(ROOT / "src/bin/kim_all", runtime / "bin/kim_all")
        (runtime / "user-link").symlink_to(external)

        result = subprocess.run(["bash", str(ROOT / "uninstall.sh"), "--prefix", str(self.prefix)],
                                cwd=ROOT, env=self.env, text=True, capture_output=True)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertTrue((runtime / "user-link").is_symlink())
        self.assertEqual("outside KIMng\n", external.read_text())

    def test_uninstall_is_idempotent_for_an_existing_empty_prefix(self):
        first = subprocess.run(["bash", str(ROOT / "uninstall.sh"), "--prefix", str(self.prefix), "--no_message"],
                               cwd=ROOT, env=self.env, text=True, capture_output=True)
        second = subprocess.run(["bash", str(ROOT / "uninstall.sh"), "--prefix", str(self.prefix), "--no_message"],
                                cwd=ROOT, env=self.env, text=True, capture_output=True)
        self.assertEqual(0, first.returncode, first.stdout + first.stderr)
        self.assertEqual(0, second.returncode, second.stdout + second.stderr)

    def test_install_refuses_legacy_runtime_and_preserves_its_files(self):
        runtime_bin = self.prefix / "kimng/bin"
        runtime_bin.mkdir(parents=True)
        shutil.copyfile(ROOT / "src/bin/archive/kim_compress", runtime_bin / "kim_compress")
        shutil.copyfile(ROOT / "src/bin/archive/kim_video", runtime_bin / "kim_video")
        shutil.copyfile(ROOT / "src/bin/archive/kim_rename", runtime_bin / "kim_rename")
        legacy_menu = self.prefix / "kim_cropresizerotateflipflop.desktop"
        legacy_menu_text = "[Desktop Entry]\nType=Service\nActions=Compress;\n[Desktop Action Compress]\nExec=kim_compress 50 %D %U\n"
        legacy_menu.write_text(legacy_menu_text)
        result = self.run_install()
        self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("unrecognized runtime directory", result.stderr)
        for name in ("kim_compress", "kim_video", "kim_rename"):
            self.assertEqual((ROOT / "src/bin/archive" / name).read_bytes(),
                             (runtime_bin / name).read_bytes())
        self.assertEqual(legacy_menu_text, legacy_menu.read_text())
        self.assertFalse((runtime_bin / "kim_all").exists())

    def test_failed_preflight_keeps_existing_install_untouched(self):
        runtime = self.prefix / "kimng"
        runtime.mkdir()
        (runtime / "important-user-file").write_text("keep\n")
        old_menu = self.prefix / "kim_createpublish.desktop"
        old_menu.write_text("[Desktop Entry]\nExec=kim_galery %U\n")
        empty_path = self.root / "empty-path"
        empty_path.mkdir()
        result = subprocess.run(["/bin/bash", str(ROOT / "install.sh"), "--prefix", str(self.prefix)],
                                cwd=ROOT, env={**self.env, "PATH": str(empty_path)}, text=True, capture_output=True)
        self.assertNotEqual(0, result.returncode)
        self.assertEqual("keep\n", (runtime / "important-user-file").read_text())
        self.assertEqual("[Desktop Entry]\nExec=kim_galery %U\n", old_menu.read_text())


    def test_interrupted_install_is_repaired_by_rerunning(self):
        runtime = self.prefix / "kimng"
        (runtime / "bin").mkdir(parents=True)
        (runtime / "user-state").write_text("old runtime\n")
        (runtime / ".kimng-owned").write_text("KIMng runtime\n")
        shutil.copyfile(ROOT / "src/bin/kim_all", runtime / "bin/kim_all")
        old_menu = self.prefix / "kim_createpublish.desktop"
        old_content = ("[Desktop Entry]\nX-KIMng-Managed=true\nName=old owned menu\n"
                       f'Exec="{runtime / "bin/kim_all"}" gallery -- %F\n')
        old_menu.write_text(old_content)
        tools = self.root / "mv shim"
        tools.mkdir()
        shim = tools / "mv"
        shim.write_text("#!/usr/bin/env bash\n"
                        "if [[ \"${@: -1}\" == */kim_createpublish.desktop && \"$*\" == *.tmp.* ]]; then exit 71; fi\n"
                        "exec /bin/mv \"$@\"\n")
        shim.chmod(0o755)
        result = subprocess.run(["bash", str(ROOT / "install.sh"), "--prefix", str(self.prefix)],
                                cwd=ROOT, env={**self.env, "PATH": f"{tools}:{os.environ['PATH']}"},
                                text=True, capture_output=True)
        self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("kim_createpublish.desktop", result.stderr)
        self.assertEqual("old runtime\n", (runtime / "user-state").read_text())
        self.assertEqual(old_content, old_menu.read_text())
        self.assertTrue((runtime / "bin/kim_all").is_file())
        updated_menus = [path for path in self.prefix.glob("kim_*.desktop")
                         if path.name != "kim_createpublish.desktop"]
        self.assertEqual(8, len(updated_menus))
        self.assertTrue(all('Exec="' in path.read_text() and "kimng/bin/kim_all" in path.read_text()
                            for path in updated_menus))
        self.assertFalse(list(self.prefix.rglob("*.tmp.*")))

        recovered = self.run_install()
        self.assertEqual(0, recovered.returncode, recovered.stdout + recovered.stderr)
        self.assertTrue((runtime / "bin/kim_all").is_file())
        self.assertFalse((runtime / "bin/kim_compress").exists())
        self.assertNotIn("old owned menu", old_menu.read_text())

    def test_unmarked_menu_collision_is_refused_without_modification(self):
        runtime = self.prefix / "kimng"
        old_menu = self.prefix / "kim_convertcompress.desktop"
        old_content = "[Desktop Entry]\nType=Service\nName=unrelated\nExec=custom-launcher %F\n"
        old_menu.write_text(old_content)
        result = self.run_install()
        self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("refusing unrelated or unsafe menu file", result.stderr)
        self.assertEqual(old_content, old_menu.read_text())
        self.assertFalse(runtime.exists())
        removed = subprocess.run(["bash", str(ROOT / "uninstall.sh"), "--prefix", str(self.prefix)],
                                 cwd=ROOT, env=self.env, text=True, capture_output=True)
        self.assertNotEqual(0, removed.returncode, removed.stdout + removed.stderr)
        self.assertIn("refusing unrelated service menu", removed.stderr)
        self.assertEqual(old_content, old_menu.read_text())

    def test_symlinked_menu_is_refused_by_install_and_uninstall(self):
        external = self.root / "external menu.desktop"
        content = "[Desktop Entry]\nName=not KIM\nExec=some-launcher\n"
        external.write_text(content)
        menu = self.prefix / "kim_convertcompress.desktop"
        menu.symlink_to(external)

        installed = self.run_install()
        self.assertNotEqual(0, installed.returncode)
        self.assertIn("refusing unrelated or unsafe menu file", installed.stderr)
        removed = subprocess.run(["bash", str(ROOT / "uninstall.sh"), "--prefix", str(self.prefix)],
                                 cwd=ROOT, env=self.env, text=True, capture_output=True)
        self.assertNotEqual(0, removed.returncode)
        self.assertIn("refusing unsafe file", removed.stderr)
        self.assertTrue(menu.is_symlink())
        self.assertEqual(content, external.read_text())

    def test_partial_uninstall_preserves_unrelated_runtime_files(self):
        runtime = self.prefix / "kimng"
        (runtime / "bin").mkdir(parents=True)
        shutil.copyfile(ROOT / "src/bin/kim_all", runtime / "bin/kim_all")
        (runtime / ".kimng-owned").write_text("KIMng runtime\n")
        unknown_script = runtime / "bin/custom-tool"
        unknown_script.write_text("#!/bin/sh\n# unrelated tool\n")
        (runtime / "my-notes.txt").write_text("user data\n")
        (self.prefix / "kim_createpublish.desktop").write_text(
            f'[Desktop Entry]\nX-KIMng-Managed=true\nExec="{runtime / "bin/kim_all"}" gallery -- %F\n')
        result = subprocess.run(["bash", str(ROOT / "uninstall.sh"), "--prefix", str(self.prefix)],
                                cwd=ROOT, env=self.env, text=True, capture_output=True)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual("user data\n", (runtime / "my-notes.txt").read_text())
        self.assertFalse((runtime / "bin/kim_all").exists())
        self.assertEqual("#!/bin/sh\n# unrelated tool\n", unknown_script.read_text())
        self.assertTrue(runtime.is_dir(), "unknown files keep the runtime directory in place")


class MenuArgumentExecutionTests(unittest.TestCase):
    def test_missing_image_stack_dependencies_fail_before_processing_with_specific_message(self):
        for missing_tool in ("magick", "identify"):
            with self.subTest(missing_tool=missing_tool):
                w = Workspace()
                self.addCleanup(w.close)
                source = w.jpeg("input/photo.jpg")
                w.env["KIM_POLICY"] = "create"
                (w.bin / missing_tool).unlink()
                result = w.python_action("kim_compress.py", "--quality", "75", "--", source)
                self.assertNotEqual(0, result.returncode)
                error_dialogs = [call for call in result.calls if call["tool"] == "kdialog"
                                 and "--error" in call["argv"]]
                self.assertTrue(error_dialogs, result.calls)
                self.assertIn("ImageMagick", " ".join(error_dialogs[0]["argv"]))
                self.assertFalse(any(call["tool"] in {"magick", "identify"} for call in result.calls))
                self.assertEqual(source.read_bytes(),
                                 (w.root / "input/photo.jpg").read_bytes())

    def test_missing_exiftool_is_not_reported_as_an_exif_date_failure(self):
        w = Workspace()
        self.addCleanup(w.close)
        source = w.jpeg("input/photo.jpg")
        (w.bin / "exiftool").unlink()
        w.respond("kdialog", stdout="1")
        result = w.dispatch("rename", "exifdate", "--", source)
        self.assertNotEqual(0, result.returncode)
        errors = [call for call in result.calls if call["tool"] == "kdialog" and "--error" in call["argv"]]
        self.assertTrue(errors, result.calls)
        self.assertIn("ExifTool", " ".join(errors[-1]["argv"]))
        self.assertTrue(source.is_file())
        self.assertFalse((w.root / "input/20260101_000000.jpg").exists())

    def test_newline_filename_is_rejected_before_line_record_path_mapping(self):
        w = Workspace()
        self.addCleanup(w.close)
        source = w.jpeg("input/line\nbreak.jpg")
        original = source.read_bytes()
        w.dialog_result(["2x2"])
        result = w.dispatch("resize", "--size", "2x2", "--", source)
        self.assertNotEqual(0, result.returncode)
        errors = [call for call in result.calls if call["tool"] == "kdialog" and "--error" in call["argv"]]
        self.assertTrue(errors, result.calls)
        self.assertIn("line break", " ".join(errors[-1]["argv"]).lower())
        self.assertFalse(any(call["tool"] in {"magick", "identify"} for call in result.calls))
        self.assertEqual(original, source.read_bytes())
        self.assertEqual([source], list(source.parent.iterdir()))

    def test_newline_filename_rejects_the_entire_mixed_batch(self):
        w = Workspace()
        self.addCleanup(w.close)
        valid = w.jpeg("input/valid.jpg")
        invalid = w.jpeg("input/line\nbreak.jpg")
        originals = {path: path.read_bytes() for path in (valid, invalid)}
        w.dialog_result(["2x2"])
        result = w.dispatch("resize", "--size", "2x2", "--", valid, invalid)
        self.assertNotEqual(0, result.returncode)
        self.assertFalse(any(call["tool"] in {"magick", "identify"} for call in result.calls))
        self.assertEqual(originals, {path: path.read_bytes() for path in originals})
        self.assertEqual({valid, invalid}, set(valid.parent.iterdir()))

    def test_image_menu_option_contracts_reach_real_dispatcher_actions(self):
        w = Workspace()
        self.addCleanup(w.close)
        source = w.jpeg("input/selected file 雪.jpg")
        w.env["KIM_POLICY"] = "create"
        w.use_real_compression()
        result = w.python_action("kim_compress.py", "--quality", "73", "--", source)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(source.with_name("selected file 雪_compressed.jpg").is_file(), str(result.after_entries))

        w.use_real_conversion()
        result = w.dispatch("convert", "--format", "png", "--", source)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(source.with_suffix(".png").is_file())
