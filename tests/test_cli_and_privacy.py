"""Permanent regression tests for CLI-02..CLI-10 and F14 privacy services."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = REPO_ROOT / "src" / "bin"
DISPATCHER = BIN_DIR / "kim_all"

if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import kim_cli
import kim_image_encoding as enc
import kim_privacy
import kim_process as proc
import kim_video_process as vp


def _snap_noatime(path: Path) -> tuple:
    st = path.lstat()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NOATIME", 0))
    try:
        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            digest.update(chunk)
    finally:
        os.close(fd)
    return (st.st_ino, st.st_size, st.st_mtime_ns, st.st_atime_ns, st.st_ctime_ns, digest.hexdigest())


def _backdate_48h(path: Path) -> tuple:
    stamp = time.time() - 48 * 3600
    os.utime(path, (stamp, stamp))
    return _snap_noatime(path)


def _run_cli(*args: str, env=None, exe: Path = DISPATCHER):
    return subprocess.run(
        [str(exe), *args],
        capture_output=True,
        text=True,
        env=env,
    )


class CliContractTests(unittest.TestCase):
    def test_action_discovery_matches_dispatcher_routes(self):
        text = DISPATCHER.read_text(encoding="utf-8")
        # Extract top-level case "$cmd" labels, skipping nested case..esac blocks (e.g. trace).
        body = text.split('case "$cmd" in', 1)[1]
        routed = set()
        depth = 1
        for line in body.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if re.match(r"^case\s+", stripped):
                depth += 1
                continue
            if stripped == "esac":
                depth -= 1
                if depth == 0:
                    break
                continue
            if depth != 1 or stripped.startswith("*)"):
                continue
            match = re.match(r"^([a-z0-9|_-]+)\)", stripped)
            if not match:
                continue
            for token in match.group(1).split("|"):
                if token.startswith("-"):
                    continue
                routed.add(token)

        report, code = kim_cli.build_actions_report()
        self.assertEqual(code, 0)
        self.assertEqual(report["schema_version"], 1)
        discovered = {item["id"] for item in report["actions"]}
        self.assertEqual(discovered, routed)
        ids = [item["id"] for item in report["actions"]]
        self.assertEqual(ids, sorted(ids))

    def test_desktop_actions_match_registry(self):
        from kim_desktop_exec import DIRECT_MODULES

        cli_ids = {item["id"] for item in kim_cli.build_actions_report()[0]["actions"]}
        desktop_dir = REPO_ROOT / "src"
        direct_modules = set()
        for template in sorted(desktop_dir.glob("kim_*.desktop.in")):
            for line in template.read_text(encoding="utf-8").splitlines():
                if line.startswith("Exec=kim_all "):
                    cmd = line.split()[1]
                    self.assertIn(cmd, cli_ids, (template.name, cmd))
                elif line.startswith("Exec=python3 "):
                    module = line.split()[1]
                    direct_modules.add(module)
        self.assertEqual(direct_modules - DIRECT_MODULES, set())

    def test_version_config_and_capabilities_json(self):
        r = _run_cli("--json", "--version")
        self.assertEqual(r.returncode, 0, r.stderr)
        version = json.loads(r.stdout)
        self.assertEqual(version["schema_version"], 1)
        self.assertEqual(version["command"], "version")
        self.assertEqual(version["install_mode"], "source")


        with tempfile.TemporaryDirectory(prefix="kimng-cli-cfg-") as cfg_dir:
            kim_cfg = Path(cfg_dir) / "kimng"
            kim_cfg.mkdir()
            (kim_cfg / "settings.conf").write_text(
                "KIM_DESTINATION_MODE=preferred\n"
                "KIM_LOCATION_ONLINE_MAPS=invalid-bool\n",
                encoding="utf-8",
            )
            env = {
                **os.environ,
                "XDG_CONFIG_HOME": cfg_dir,
                "KIM_FILENAME_COLLISION_POLICY": "skip",
            }
            r = _run_cli("--json", "config", "show", env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            entries = {e["key"]: e for e in json.loads(r.stdout)["entries"]}
            self.assertEqual(entries["KIM_DESTINATION_MODE"]["source"], "settings")
            self.assertEqual(entries["KIM_FILENAME_COLLISION_POLICY"]["source"], "environment")
            self.assertFalse(entries["KIM_LOCATION_ONLINE_MAPS"]["valid"])
            self.assertEqual(entries["KIM_POLICY"]["source"], "default")


    def test_capabilities_scopes_missing_tools_and_cache_invalidation(self):
        bad, code = kim_cli.build_capabilities_report("unknown")
        self.assertEqual(code, 2)
        self.assertEqual(bad["status"], "unsupported")

        with (
            patch.object(enc, "magick_backend_identity", return_value=None),
            patch.object(vp, "ffmpeg_backend_identity", return_value=None),
            patch.object(kim_cli.shutil, "which", return_value=None),
        ):
            missing, code = kim_cli.build_capabilities_report("all")
            self.assertEqual(code, 0)
            self.assertEqual(missing["status"], "unavailable")
            self.assertEqual(missing["imagemagick"]["status"], "unavailable")
            self.assertEqual(missing["ffmpeg"]["status"], "unavailable")

        backend_a = ("/usr/bin/ffmpeg", "/usr/bin/ffmpeg", 1, 10, 1, 1, 1)
        backend_b = ("/usr/bin/ffmpeg", "/usr/bin/ffmpeg", 1, 20, 2, 2, 2)
        active = [backend_a]
        vp._FFMPEG_ENCODER_CACHE.clear()
        with (
            patch.object(vp, "ffmpeg_backend_identity", side_effect=lambda: active[0]),
            patch.object(
                vp,
                "run_bounded_process",
                side_effect=[
                    subprocess.CompletedProcess(["ffmpeg"], 0, b" V..... libx264 H.264\n", b""),
                    subprocess.CompletedProcess(["ffmpeg"], 0, b" V..... libx264 H.264\n V..... exr EXR\n", b""),
                ],
            ) as spy_vp,
        ):
            ra, _ = kim_cli.build_capabilities_report("video")
            self.assertFalse(ra["ffmpeg"]["qualified_encoders"]["exr"])
            active[0] = backend_b
            rb, _ = kim_cli.build_capabilities_report("video")
            self.assertTrue(rb["ffmpeg"]["qualified_encoders"]["exr"])
            self.assertEqual(spy_vp.call_count, 2)

    def test_isolated_manifest_doctor_detects_tampering(self):
        with tempfile.TemporaryDirectory(prefix="kimng-cli-inst-") as prefix:
            rt = Path(prefix)
            bdir = rt / "bin"
            bdir.mkdir()
            manifest_files = {}
            for name in ("kim_all", "kim_cli.py", "kim_diagnostics.py", "kim_process.py", "kim_settings_file.py", "kim_trace.py"):
                dst = bdir / name
                shutil.copy2(BIN_DIR / name, dst)
                st = dst.lstat()
                manifest_files[f"bin/{name}"] = {
                    "size": st.st_size,
                    "mode": stat.S_IMODE(st.st_mode),
                    "sha256": hashlib.sha256(dst.read_bytes()).hexdigest(),
                }
            manifest = {
                "schema": 1,
                "project": "KIMng",
                "revision": "0" * 40,
                "files": manifest_files,
                "build_sha256": hashlib.sha256(
                    json.dumps(manifest_files, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest(),
            }
            (rt / ".kimng-manifest").write_text(json.dumps(manifest), encoding="utf-8")
            inst_exe = bdir / "kim_all"

            r = _run_cli("--json", "--version", exe=inst_exe)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["install_mode"], "installed")

            r = _run_cli("--json", "doctor", exe=inst_exe)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertEqual(json.loads(r.stdout)["runtime_integrity"]["counts"]["verified"], len(manifest_files))

            # Append a comment so kim_trace.py stays importable while its hash changes.
            trace_file = bdir / "kim_trace.py"
            trace_file.write_text(trace_file.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
            r = _run_cli("--json", "doctor", exe=inst_exe)
            self.assertEqual(r.returncode, 1)
            doc = json.loads(r.stdout)
            self.assertEqual(doc["status"], "degraded")
            self.assertEqual(doc["runtime_integrity"]["counts"]["changed"], 1)

    def test_inspect_and_plan_preserve_source_and_aliases(self):
        with tempfile.TemporaryDirectory(prefix="kimng-cli-ip-") as tmp:
            root = Path(tmp)
            real_out = root / "real_out"
            real_out.mkdir()
            alias_out = root / "alias_out"
            alias_out.symlink_to(real_out)

            src = root / "photo.jpg"
            subprocess.run(["magick", "-size", "200x100", "xc:steelblue", str(src)], check=True)
            subprocess.run(
                [
                    "exiftool", "-overwrite_original",
                    "-GPSLatitude=40.7128", "-GPSLatitudeRef=N",
                    "-SerialNumber=SN987654",
                    "-Artist=PrivateAuthor",
                    str(src),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            before = _backdate_48h(src)

            bad = root / "bad.jpg"
            bad.write_bytes(b"corrupt")
            sym = root / "link.jpg"
            sym.symlink_to(src)

            # Inspect: privacy-redacted, mixed statuses, O_NOATIME
            r = _run_cli("--json", "inspect", "--", str(src), str(bad), str(root / "missing.jpg"), str(sym))
            self.assertEqual(r.returncode, 1, r.stderr)
            insp = json.loads(r.stdout)
            self.assertEqual(insp["status"], "partial")
            self.assertTrue(insp["privacy_redacted"])
            for secret in ("40.7128", "SN987654", "PrivateAuthor"):
                self.assertNotIn(secret, r.stdout)
            self.assertEqual([i["status"] for i in insp["items"]], ["ok", "failed", "absent", "unsupported"])
            self.assertEqual(_snap_noatime(src), before)

            # Cancellation
            with proc.inspection_context(cancelled=lambda: True):
                cdata, ccode = kim_cli.build_inspect_report([str(src)])
            self.assertEqual(ccode, 130)
            self.assertEqual(cdata["status"], "cancelled")

            # Plan: logical alias, collision numbering, non-authorizing, zero side effects
            (real_out / "photo_resize.jpg").write_bytes(b"occupied")
            listing_before = sorted(p.name for p in real_out.iterdir())
            r = _run_cli("--json", "plan", "resize", "--long-edge", "100", "--output-dir", str(alias_out), "--", str(src))
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(r.stdout)
            self.assertFalse(plan["authorizes_execution"])
            entry = plan["entries"][0]
            self.assertEqual(entry["status"], "ok")
            self.assertEqual((entry["width"], entry["height"]), (100, 50))
            self.assertEqual(entry["target"], str(alias_out / "photo_resize_1.jpg"))
            self.assertTrue(entry["collision"])
            self.assertEqual(sorted(p.name for p in real_out.iterdir()), listing_before)
            self.assertEqual(_snap_noatime(src), before)


class PrivacyF14RegressionTests(unittest.TestCase):
    def test_readonly_privacy_inspection_and_unavailable_recipe_redaction(self):
        with tempfile.TemporaryDirectory(prefix="kimng-f14-reg-") as tmp:
            root = Path(tmp)
            out_dir = root / "out"
            out_dir.mkdir()

            # Build oriented (EXIF Orientation=6) JPEG with sensitive metadata + thumbnail
            src = root / "oriented.jpg"
            thumb = root / "thumb.jpg"
            subprocess.run(["magick", "-size", "160x100", "xc:red", str(src)], check=True)
            subprocess.run(["magick", "-size", "32x20", "xc:lime", "-strip", str(thumb)], check=True)
            subprocess.run(
                [
                    "exiftool", "-overwrite_original",
                    "-Orientation#=6",
                    "-GPSLatitude=40.7128", "-GPSLatitudeRef=N",
                    "-City=SecretCity",
                    "-SerialNumber=SN111222",
                    "-Artist=SecretArtist",
                    f"-ThumbnailImage<={thumb}",
                    str(src),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            before = _backdate_48h(src)

            # Phase A
            rep = kim_privacy.inspect_privacy(src)
            self.assertEqual(rep["status"], "ok")
            self.assertFalse(rep["automatic_privacy_guarantee"])
            self.assertTrue(rep["privacy_redacted"])
            for cat in ("gps", "location_descriptions", "serial_numbers", "descriptive_fields", "embedded_previews"):
                self.assertTrue(rep["categories"][cat]["present"], cat)
            serialized = json.dumps(rep)
            for secret in ("40.7128", "SecretCity", "SN111222", "SecretArtist"):
                self.assertNotIn(secret, serialized)
            self.assertEqual(_snap_noatime(src), before)

            import kim_recipe_core as core
            recipe = {'schema': core.RECIPE_SCHEMA, 'id': 'f14-test', 'name': 'F14',
                      'description': '', 'media': 'image',
                      'steps': [{'op': 'image.redact', 'x': .25, 'y': .25, 'w': .5, 'h': .5},
                                {'op': 'metadata.strip_all'}],
                      'destination': {'mode': 'beside'}}
            with self.assertRaises(core.RecipeError):
                core.validate(recipe)
            self.assertEqual(_snap_noatime(src), before)

    def test_standalone_privacy_route_removed(self):
        menu = (REPO_ROOT / 'src' / 'kim_metadataorganize.desktop.in').read_text()
        self.assertNotIn('045RedactPrivacy', menu)
        self.assertNotIn('045RedactImage', menu)
        self.assertNotIn('kim_privacy_dialog.py', menu)
        self.assertNotIn('redact)', DISPATCHER.read_text())
        self.assertFalse((BIN_DIR / 'kim_privacy_dialog.py').exists())
        self.assertNotIn('kim_privacy_dialog.py', (REPO_ROOT / 'tools' / 'install_inventory.sh').read_text())


if __name__ == "__main__":
    unittest.main()
