"""Permanent regression tests for headless configuration consistency (ARCH-05A / ARCH-09)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = REPO_ROOT / "src" / "bin"

if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import kim_cli
import kim_settings_file as sf


class ConfigurationConsistencyTests(unittest.TestCase):
    def _config_entries(self, cfg_root: Path, env_extra: dict[str, str] | None = None):
        env = {"XDG_CONFIG_HOME": str(cfg_root), **(env_extra or {})}
        with patch.dict(os.environ, env, clear=True):
            payload, rc = kim_cli.build_config_report(["show"])
        return payload, rc, {e["key"]: e for e in payload.get("entries", ())}

    def test_cli_defaults_match_runtime_defaults(self):
        runtime_defaults = sf.default_settings()
        with tempfile.TemporaryDirectory(prefix="kimng-cfg-defaults-") as tmp:
            payload, rc, entries = self._config_entries(Path(tmp))
        self.assertEqual(rc, 0)
        self.assertEqual(payload["status"], "ok")
        for key, entry in entries.items():
            if key in runtime_defaults:
                with self.subTest(key=key):
                    self.assertEqual(entry["default"], runtime_defaults[key])
                    self.assertEqual(entry["value"], runtime_defaults[key])
                    self.assertEqual(entry["source"], "default")
                    self.assertTrue(entry["valid"])
        self.assertEqual(entries[sf.SETTINGS_SCHEMA_KEY]["default"], sf.SETTINGS_SCHEMA_VERSION)
        self.assertEqual(entries["KIM_COMPLETION_NOTIFY"]["type"], "enum")
        self.assertEqual(entries["KIM_COMPLETION_NOTIFY"]["default"], "inactive")
        self.assertEqual(entries["KIM_LOCATION_UNITS"]["default"], "system")
        self.assertEqual(entries["KIM_DESTINATION_SUBFOLDER_NAME"]["default"], "Edited")

    def test_environment_precedence_and_policy_lock(self):
        with tempfile.TemporaryDirectory(prefix="kimng-cfg-env-") as tmp:
            cfg = Path(tmp) / "kimng"
            cfg.mkdir()
            (cfg / "settings.conf").write_text(
                f"{sf.SETTINGS_SCHEMA_KEY}={sf.SETTINGS_SCHEMA_VERSION}\n"
                "KIM_POLICY=create\n"
                "KIM_POLICY_LOCKED=yes\n"
                "KIM_FILENAME_COLLISION_POLICY=number\n",
                encoding="utf-8",
            )
            _, rc, entries = self._config_entries(
                Path(tmp),
                {
                    "KIM_POLICY": "overwrite",
                    "KIM_POLICY_LOCKED": "no",
                    "KIM_FILENAME_COLLISION_POLICY": "block",
                },
            )
            self.assertEqual(rc, 0)
            # Saved lock prevents KIM_POLICY environment override and ignores env lock override.
            self.assertEqual(entries["KIM_POLICY"]["value"], "create")
            self.assertEqual(entries["KIM_POLICY"]["source"], "settings")
            self.assertEqual(entries["KIM_POLICY_LOCKED"]["value"], "yes")
            self.assertEqual(entries["KIM_POLICY_LOCKED"]["source"], "settings")
            # Normal keys allow environment overrides.
            self.assertEqual(entries["KIM_FILENAME_COLLISION_POLICY"]["value"], "block")
            self.assertEqual(entries["KIM_FILENAME_COLLISION_POLICY"]["source"], "environment")

    def test_validation_and_normalization_match_runtime(self):
        with tempfile.TemporaryDirectory(prefix="kimng-cfg-val-") as tmp:
            cfg = Path(tmp) / "kimng"
            cfg.mkdir()
            (cfg / "settings.conf").write_text(
                f"{sf.SETTINGS_SCHEMA_KEY}={sf.SETTINGS_SCHEMA_VERSION}\n"
                "KIM_POLICY=bogus\n"
                "KIM_LOCATION_UNITS=parsecs\n"
                "KIM_COMPLETION_NOTIFY=maybe\n"
                "KIM_COMPLETION_SOUND=true\n"
                "KIM_WEB_QUALITY_JPEG=999\n"
                "KIM_PROCESSING_JP2_QUALITY=0\n"
                "KIM_PROCESSING_BACKGROUND=#aabbcc\n"
                "KIM_DESTINATION_SUBFOLDER_MODE=invalid\n",
                encoding="utf-8",
            )
            _, rc, entries = self._config_entries(Path(tmp))
            self.assertEqual(rc, 0)
            self.assertFalse(entries["KIM_POLICY"]["valid"])
            self.assertEqual(entries["KIM_POLICY"]["value"], "create")
            for key in (
                "KIM_LOCATION_UNITS",
                "KIM_COMPLETION_NOTIFY",
                "KIM_COMPLETION_SOUND",
                "KIM_WEB_QUALITY_JPEG",
                "KIM_PROCESSING_JP2_QUALITY",
                "KIM_DESTINATION_SUBFOLDER_MODE",
            ):
                with self.subTest(key=key):
                    self.assertFalse(entries[key]["valid"])
            self.assertTrue(entries["KIM_PROCESSING_BACKGROUND"]["valid"])
            self.assertEqual(entries["KIM_PROCESSING_BACKGROUND"]["value"], "#AABBCC")

            # Retired KIM_POLICY=prompt normalizes to create and remains valid.
            (cfg / "settings.conf").write_text(
                f"{sf.SETTINGS_SCHEMA_KEY}={sf.SETTINGS_SCHEMA_VERSION}\n"
                "KIM_POLICY=prompt\n",
                encoding="utf-8",
            )
            _, rc, entries = self._config_entries(Path(tmp))
            self.assertEqual(rc, 0)
            self.assertTrue(entries["KIM_POLICY"]["valid"])
            self.assertEqual(entries["KIM_POLICY"]["value"], "create")

    def test_unsupported_and_ambiguous_schemas_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix="kimng-cfg-schema-") as tmp:
            cfg = Path(tmp) / "kimng"
            cfg.mkdir()
            settings_path = cfg / "settings.conf"
            for content in (
                "KIM_SETTINGS_SCHEMA=99\nKIM_POLICY=overwrite\n",
                "KIM_SETTINGS_SCHEMA=1\nKIM_SETTINGS_SCHEMA=2\n",
            ):
                with self.subTest(content=content):
                    settings_path.write_text(content, encoding="utf-8")
                    payload, rc, _ = self._config_entries(Path(tmp))
                    self.assertEqual(rc, 1)
                    self.assertEqual(payload["status"], "error")
                    self.assertIn("schema", payload["error"].lower())
                    with self.assertRaises(ValueError):
                        sf.load_settings(settings_path)

    def test_unknown_keys_and_partial_merge_preserve_unrelated_entries(self):
        with tempfile.TemporaryDirectory(prefix="kimng-cfg-merge-") as tmp:
            settings_path = Path(tmp) / "kimng" / "settings.conf"
            settings_path.parent.mkdir()
            settings_path.write_text(
                f"{sf.SETTINGS_SCHEMA_KEY}={sf.SETTINGS_SCHEMA_VERSION}\n"
                "KIM_LOCATION_UNITS=metric\n"
                "KIM_LOCATION_ONLINE_MAPS=no\n"
                "KIM_PROCESSING_JP2_QUALITY=invalid-raw\n"
                "KIM_FUTURE_PLUGIN_KEY=keep\u2028literal\n",
                encoding="utf-8",
            )
            sf.save_settings(
                settings_path,
                {"KIM_LOCATION_UNITS": "imperial"},
                merge=True,
            )
            raw_entries = dict(sf.read_settings(settings_path))
            self.assertEqual(raw_entries["KIM_LOCATION_UNITS"], "imperial")
            self.assertEqual(raw_entries["KIM_LOCATION_ONLINE_MAPS"], "no")
            self.assertEqual(raw_entries["KIM_PROCESSING_JP2_QUALITY"], "invalid-raw")
            self.assertEqual(raw_entries["KIM_FUTURE_PLUGIN_KEY"], "keep\u2028literal")

    def test_headless_config_report_without_pyside6(self):
        with tempfile.TemporaryDirectory(prefix="kimng-cfg-headless-") as tmp:
            code = (
                "import json, sys\n"
                "sys.modules['PySide6'] = None\n"
                "sys.modules['PySide6.QtCore'] = None\n"
                f"sys.path.insert(0, {str(BIN_DIR)!r})\n"
                "import kim_cli, kim_settings_file\n"
                "assert kim_settings_file.system_location_units() == 'metric'\n"
                "payload, rc = kim_cli.build_config_report(['show'])\n"
                "assert rc == 0 and payload['status'] == 'ok'\n"
                "print(json.dumps({'count': len(payload['entries'])}))\n"
            )
            env = {**os.environ, "XDG_CONFIG_HOME": tmp}
            result = subprocess.run(
                [sys.executable, "-B", "-c", code],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertGreater(json.loads(result.stdout)["count"], 20)


if __name__ == "__main__":
    unittest.main()
