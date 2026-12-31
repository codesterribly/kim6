"""Owned workspaces for dispatcher subprocess tests; Python standard library only.

These helpers are for trusted tests of the current Bash dispatcher, not a kernel
sandbox for hostile scripts. Fixtures belong under Workspace.root or explicitly
registered temporary roots used for cross-filesystem tests.
"""
from pathlib import Path
from dataclasses import dataclass, field
import hashlib
import base64
import json
import os
import shutil
import signal
import sys
import stat
import subprocess
import tempfile
import unittest


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str
    calls: list
    outputs: dict
    before_entries: dict = field(default_factory=dict)
    after_entries: dict = field(default_factory=dict)
    events: list = field(default_factory=list)

    @property
    def changed_entries(self):
        """Include deletion and metadata-only changes, without following links."""
        names = self.before_entries.keys() | self.after_entries.keys()
        absent = EntryState(False)
        return {
            name: (self.before_entries.get(name, absent), self.after_entries.get(name, absent))
            for name in names
            if self.before_entries.get(name, absent) != self.after_entries.get(name, absent)
        }


@dataclass(frozen=True)
class EntryState:
    exists: bool
    kind: str | None = None
    device: int | None = None
    inode: int | None = None
    size: int | None = None
    mtime_ns: int | None = None
    mode: int | None = None
    sha256: str | None = None
    link_target: str | None = None


class Workspace:
    def __init__(self):
        self._temporary = tempfile.TemporaryDirectory(prefix="kimng-test-", dir="/tmp")
        self._extra_temporaries = []
        self.root = Path(self._temporary.name).resolve()
        self.control = self.root / ".control"
        self.bin = self.control / "bin"
        self.bin.mkdir(parents=True)
        for directory in ("home", "config", "data", "cache", "runtime", "tmp"):
            (self.control / directory).mkdir(mode=0o700)
        self.production = Path(__file__).resolve().parents[1] / "src/bin/kim_all"
        self.dispatcher = self.control / "kim_all"
        shutil.copyfile(self.production, self.dispatcher)
        self.dispatcher.chmod(0o700)
        # Mirror the code and data companions declared by the production installer.
        # Keep the isolated dispatcher and restricted tool PATH unchanged.
        inventory = self.production.parents[2] / "tools" / "install_inventory.sh"
        inventory_command = (
            'set -euo pipefail; source "$1"; '
            'for index in "${!runtime_files[@]}"; do '
            'printf "%s|%s\\n" '
            '"${runtime_sources[$index]}" '
            '"${runtime_files[$index]}"; '
            'done'
        )
        result = subprocess.run(
            ["bash", "-c", inventory_command, "bash", str(inventory)],
            capture_output=True, text=True, check=True,
        )
        for record in result.stdout.splitlines():
            source, destination = record.split("|", 1)
            if not destination.startswith("bin/") or destination == "bin/kim_all":
                continue
            source_path = self.production.parents[2] / source
            target_path = self.control / Path(destination).name
            if not source_path.is_file() or target_path.exists():
                raise RuntimeError(
                    f"Invalid isolated runtime companion: {source}"
                )
            shutil.copyfile(source_path, target_path)
        self.plan = self.control / "plan.json"
        self.plan.write_text(json.dumps({"responses": {}, "config": {}}))
        self.log = self.control / "calls.jsonl"
        self.log.touch()
        self.events = self.control / "events.jsonl"
        self.events.touch()
        adapter = self.control / "adapter.py"
        shutil.copyfile(Path(__file__).with_name("adapter.py"), adapter)
        adapter.chmod(0o700)
        self.tools = {
            "kdialog", "qdbus", "qdbus6", "kreadconfig6", "gettext", "magick",
            "convert", "mogrify", "montage", "identify", "exiftool", "pdfinfo", "pdftoppm", "ffmpeg",
            "ffprobe", "xdg-open", "okular",
            "mktemp", "rm", "cp", "mv", "mkdir", "mkfifo", "touch", "chmod", "dirname", "awk",
            "basename", "cat", "date", "tr", "stat", "ln", "cmp", "sleep", "head", "grep", "cut", "od", "sort", "setsid",
        }
        for tool in self.tools:
            (self.bin / tool).symlink_to(adapter)
        (self.bin / "bash").symlink_to(shutil.which("bash"))
        (self.bin / "python3").symlink_to(sys.executable)
        self.env = {
            "HOME": str(self.control / "home"), "PATH": str(self.bin),
            "TMPDIR": str(self.control / "tmp"), "LANG": "C.UTF-8",
            "QT_QPA_PLATFORM": "offscreen",
            "LC_ALL": "C.UTF-8", "TZ": "UTC", "PYTHONDONTWRITEBYTECODE": "1",
            "XDG_CONFIG_HOME": str(self.control / "config"),
            "XDG_DATA_HOME": str(self.control / "data"),
            "XDG_CACHE_HOME": str(self.control / "cache"),
            "XDG_RUNTIME_DIR": str(self.control / "runtime"),
            "KIM_CONFIG_FILE": str(self.control / "config/kim_kdeimagemenu"),
            "KIM_TEST_ROOT": str(self.root),
            # Existing failure-injection tests exercise ExifTool.
            # Native JPEG/WebP tests explicitly override this.
            "KIM_JPEG_WEBP_ENGINE": "legacy",
            "KIM_GIF_ENGINE": "legacy",
            "KIM_TIFF_VERIFY": "legacy",
            "KIM_ISOBMFF_VERIFY": "legacy",
            # The adapter PATH intentionally excludes general executables.
            # Only the PNG metadata subprocess receives this interpreter.
            "KIM_PNG_PYTHON": sys.executable,
        }
        Path(self.env["KIM_CONFIG_FILE"]).touch()

    def path(self, relative):
        path = self.root / relative
        roots = [self.root, *(Path(t.name) for t in self._extra_temporaries)]
        if not any(path.resolve().is_relative_to(root) for root in roots):
            raise ValueError("path escapes test workspace")
        return path

    def close(self):
        for temporary in self._extra_temporaries:
            temporary.cleanup()
        self._temporary.cleanup()

    def add_filesystem_root(self, parent):
        """Register another temporary fixture root for genuine EXDEV tests."""
        temporary = tempfile.TemporaryDirectory(prefix='.kimng-test-', dir=parent)
        self._extra_temporaries.append(temporary)
        self.env['KIM_TEST_EXTRA_ROOTS'] = json.dumps([t.name for t in self._extra_temporaries])
        return Path(temporary.name)

    def respond(self, tool, **response):
        """Script an external response: stdout/stderr/status and owned writes.

        writes maps workspace-relative filenames to text. It can deliberately
        produce nonempty output followed by failure, without running a codec.
        """
        if tool not in self.tools:
            raise ValueError("unknown adapter")
        plan = json.loads(self.plan.read_text())
        plan["responses"][tool] = response
        self.plan.write_text(json.dumps(plan))

    def sequence(self, tool, responses):
        """One scripted response per call; exhaustion is an adapter error."""
        if tool not in self.tools:
            raise ValueError("unknown adapter")
        plan = json.loads(self.plan.read_text())
        plan["responses"][tool] = list(responses)
        self.plan.write_text(json.dumps(plan))
        (self.control / (tool + ".index")).unlink(missing_ok=True)

    def approve_overwrite(self):
        """Simulate explicit approval of both KDialog stages in tests."""
        self.env["KIM_POLICY"] = "prompt"
        self.env["KIM_TEST_POLICY_CHOICE"] = "overwrite"
        self.respond_to(
            "kdialog", "Create new files (recommended; originals untouched)",
            {"stdout": "review\n"},
        )
        self.respond_to(
            "kdialog", "Keep originals unchanged (recommended)",
            {"stdout": "review\n"},
        )
        # Current dispatcher: explicitly select overwrite review.
        self.respond_to(
            "kdialog",
            "Overwrite originals (confirmation required)",
            {"stdout": "review\n"},
        )
        self.respond_to(
            "kdialog", "--warningyesno",
            {"status": 0},
        )

    def set_policy_for_test(self, mode):
        """Handle historical test modes without silent overwrite."""
        if mode == "overwrite":
            self.approve_overwrite()
            return

        self.env["KIM_POLICY"] = mode

        plan = json.loads(self.plan.read_text())
        routes = plan.get("routes", {}).get("kdialog", {})

        for option, approval in (
            ("Create new files (recommended; originals untouched)", {"stdout": "review\n"}),
            ("Overwrite originals (confirmation required)", {"stdout": "review\n"}),
            ("--warningyesno", {"status": 0}),
        ):
            if routes.get(option) == approval:
                routes.pop(option)

        self.plan.write_text(json.dumps(plan))

    def configure(self, key, value):
        """Set a value returned by the isolated kreadconfig6 adapter."""
        plan = json.loads(self.plan.read_text())
        plan["config"][key] = value
        self.plan.write_text(json.dumps(plan))

    def respond_to(self, tool, argument, responses):
        """Route a response/sequence by one external argument, not call order."""
        if tool not in self.tools:
            raise ValueError("unknown adapter")
        plan = json.loads(self.plan.read_text())
        plan.setdefault("routes", {}).setdefault(tool, {})[argument] = responses
        self.plan.write_text(json.dumps(plan))
        tag = hashlib.sha256(argument.encode()).hexdigest()[:12]
        (self.control / f"{tool}.{tag}.index").unlink(missing_ok=True)

    def ppm(self, relative):
        """3x2 P6 fixture: red/green/blue above yellow/magenta/cyan."""
        path = self.path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"P6\n3 2\n255\n" + bytes.fromhex(
            "ff0000 00ff00 0000ff ffff00 ff00ff 00ffff"))
        return path

    def jpeg(self, relative):
        """Embedded 3x2 six-color JPEG; no installed encoder needed by K02.

        Encoded once from ppm() inside an owned workspace with ImageMagick.
        Tests copy these bytes, never transform repository fixture files.
        """
        data = (
            "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoH"
            "BwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMUFRUVDA8XGBYUGBIUFRT/2wBDAQME"
            "BAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQU"
            "FBQUFBQUFBQUFBQUFBT/wAARCAACAAMDAREAAhEBAxEB/8QAFAABAAAAAAAA"
            "AAAAAAAAAAAAB//EAB4QAAMAAgEFAAAAAAAAAAAAAAECAwQFBgAHITEy/8QAFQEBAQ"
            "AAAAAAAAAAAAAAAAAABwj/xAAeEQEBAAICAgMAAAAAAAAAAAACAQMEBQYRMQcSIv/a"
            "AAwDAQACEQMRAD8AVX7T8I2mx29s3hugy7Ls82C0vq4OwnPJrOaAlflUVVUegqg"
            "DwB0s9G5Le0up8Ti1c7ButgVhVkqeINrxLP02klfaVqvm22yB83cvyXH983cOn"
            "svGKdd2FoyvJrYcmRWSyfZtJte00krbbb//2Q=="
        )
        path = self.path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(data, validate=True))
        return path

    def png(self, relative):
        """3x2 six-color RGB PNG built with the standard library, no encoder."""
        import struct
        import zlib
        def chunk(kind, data):
            return (struct.pack("!I", len(data)) + kind + data
                    + struct.pack("!I", zlib.crc32(kind + data)))
        pixels = bytes.fromhex("ff0000 00ff00 0000ff ffff00 ff00ff 00ffff")
        raw = b"\0" + pixels[:9] + b"\0" + pixels[9:]
        data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack("!IIBBBBB", 3, 2, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
        path = self.path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def inject_conversion_encoder(self, source, **fault):
        """Target a specific protected Convert encoder invocation."""
        source = self.path(source).resolve()

        if not source.is_file():
            raise ValueError("Encoder fault requires an owned source")

        self.use_real_conversion()

        plan = json.loads(self.plan.read_text())

        plan.setdefault(
            "conversion_encoder_faults", {}
        )[str(source)] = fault

        self.plan.write_text(json.dumps(plan))

    def conversion_encoder_faults(self):
        marker = self.control / "conversion-encoder-faults.jsonl"

        if not marker.exists():
            return []

        return [
            json.loads(line)
            for line in marker.read_text().splitlines()
        ]

    def use_real_conversion(self):
        """Enable the narrow real encoder seam for tiny owned image fixtures."""
        executable = shutil.which("magick")
        if not executable:
            raise unittest.SkipTest("ImageMagick magick is unavailable")
        plan = json.loads(self.plan.read_text())
        plan["real_conversion"] = executable
        self.plan.write_text(json.dumps(plan))
        self.env["MAGICK_TEMPORARY_PATH"] = str(self.control / "tmp")
        self.env["MAGICK_THREAD_LIMIT"] = "1"

    def use_real_compression(self):
        """Enable only JPEG compression of bounded, test-owned fixtures."""
        executable = shutil.which("magick")
        if not executable:
            raise unittest.SkipTest("ImageMagick magick is unavailable")
        plan = json.loads(self.plan.read_text())
        plan["real_compression"] = executable
        self.plan.write_text(json.dumps(plan))
        self.env["MAGICK_TEMPORARY_PATH"] = str(self.control / "tmp")
        self.env["MAGICK_THREAD_LIMIT"] = "1"

    def dialog_result(self, values, helper='kim_date_dialog.py'):
        """Replace CLI date-dialog parameter collection; planning/apply remain real.

        Actual Qt control behavior is covered by test_unified_ui and
        test_unified_dates_jobs. This keeps dispatcher policy tests headless.
        """
        if helper != 'kim_date_dialog.py':
            raise ValueError(f'Unsupported CLI dialog helper: {helper}')
        self.subprocess_timeout=40  # Real monitored metadata tools, not GUI delay.
        python=self.bin/'python3'
        if not python.exists(): python.symlink_to(sys.executable)
        payload=json.dumps(values)
        code="import sys\nfrom pathlib import Path\nPath(sys.argv[2]).write_text("+repr(payload)+")\n"
        (self.control/helper).write_text(code)

    def shared_progress(self, body, *args):
        """Exercise shared progress helpers with the real dispatcher definitions."""
        source = self.dispatcher.read_text()
        entrypoint = '\nmain "$@"\n'
        if source.count(entrypoint) != 1:
            raise ValueError("dispatcher entrypoint changed")
        harness = self.control / "progress-helper"
        harness.write_text(source.replace(entrypoint, "\n") + "\nmk_workdir\n" + body + "\n")
        return self._run(["/bin/bash", str(harness), *map(str, args)])

    def use_real_stripmeta(self):
        """Run only the fixed metadata-removal command on owned fixtures."""
        executable = shutil.which("exiftool")
        if not executable:
            raise unittest.SkipTest("exiftool unavailable")
        plan = json.loads(self.plan.read_text())
        plan["real_stripmeta"] = executable
        self.plan.write_text(json.dumps(plan))

    def use_real_metadata_tools(self):
        """Check installed chmod/touch on owned staging entries."""
        plan = json.loads(self.plan.read_text())
        plan["real_metadata_tools"] = {name: shutil.which(name) for name in ("touch", "chmod", "exiftool")}
        if not all(plan["real_metadata_tools"].values()):
            raise unittest.SkipTest("chmod/touch unavailable")
        self.plan.write_text(json.dumps(plan))

    def metadata_fault(self, **options):
        """Inject a metadata producer failure or owned D-Bus disappearance."""
        plan = json.loads(self.plan.read_text())
        plan.update(options)
        self.plan.write_text(json.dumps(plan))

    def use_real_resize(self):
        """Enable only bounded synthetic fixture resizing with installed ImageMagick."""
        executable = shutil.which("magick")
        if not executable:
            raise unittest.SkipTest("ImageMagick magick is unavailable")
        plan = json.loads(self.plan.read_text())
        plan["real_resize"] = executable
        self.plan.write_text(json.dumps(plan))
        self.env["MAGICK_TEMPORARY_PATH"] = str(self.control / "tmp")
        self.env["MAGICK_THREAD_LIMIT"] = "1"

    def use_real_transform(self):
        """Run rotation/reflection only on small owned fixtures and private stages."""
        executable = shutil.which("magick")
        if not executable:
            raise unittest.SkipTest("ImageMagick unavailable")
        plan = json.loads(self.plan.read_text())
        plan["real_transform"] = executable
        self.plan.write_text(json.dumps(plan))
        self.env["MAGICK_TEMPORARY_PATH"] = str(self.control / "tmp")
        self.env["MAGICK_THREAD_LIMIT"] = "1"

    def use_real_magick(self):
        """Opt in to narrowly validated real PPM operations, never arbitrary CLI."""
        executable = shutil.which("magick")
        if not executable:
            raise unittest.SkipTest("optional real ImageMagick magick is unavailable")
        plan = json.loads(self.plan.read_text())
        plan["real_magick"] = executable
        self.plan.write_text(json.dumps(plan))

    def use_real_video_tools(self):
        """Run FFmpeg/ffprobe only on short, test-owned videos and stages."""
        tools = {name: shutil.which(name) for name in ("ffmpeg", "ffprobe")}
        if not all(tools.values()):
            raise unittest.SkipTest("FFmpeg and ffprobe are unavailable")
        plan = json.loads(self.plan.read_text())
        plan["real_video_tools"] = tools
        self.plan.write_text(json.dumps(plan))

    def use_real_slideshow_tools(self):
        self.use_real_video_tools()
        self.use_real_metadata_tools()
        executable = shutil.which("magick")
        if not executable:
            raise unittest.SkipTest("ImageMagick is unavailable")
        plan = json.loads(self.plan.read_text())
        plan["real_slideshow_magick"] = executable
        self.plan.write_text(json.dumps(plan))

    def use_real_publication_tools(self):
        """Run real PDF/TIFF/GIF producers and validators on tiny owned fixtures."""
        tools = {name: shutil.which(name) for name in ('magick', 'identify', 'pdfinfo', 'pdftoppm')}
        if not all(tools.values()):
            raise unittest.SkipTest('real publication tools are unavailable')
        plan = json.loads(self.plan.read_text())
        plan['real_publication_tools'] = tools
        self.plan.write_text(json.dumps(plan))
        self.env['MAGICK_TEMPORARY_PATH'] = str(self.control / 'tmp')
        self.env['MAGICK_THREAD_LIMIT'] = '1'

    def use_real_gallery_collage(self):
        """Run gallery and collage encoders on bounded owned PPM fixtures."""
        tools = {name: shutil.which(name) for name in ('magick', 'identify')}
        if not all(tools.values()):
            raise unittest.SkipTest('real gallery/collage image tools are unavailable')
        plan = json.loads(self.plan.read_text())
        plan['real_gallery_collage_tools'] = tools
        self.plan.write_text(json.dumps(plan))
        self.env['MAGICK_TEMPORARY_PATH'] = str(self.control / 'tmp')
        self.env['MAGICK_THREAD_LIMIT'] = '1'

    def use_real_web_email(self):
        """Run bounded synthetic-image web/email producers and validators."""
        tools = {name: shutil.which(name) for name in ('magick', 'identify')}
        if not all(tools.values()):
            raise unittest.SkipTest('real web/email image tools are unavailable')
        plan = json.loads(self.plan.read_text())
        plan['real_web_email_tools'] = tools
        self.plan.write_text(json.dumps(plan))
        self.env['MAGICK_TEMPORARY_PATH'] = str(self.control / 'tmp')
        self.env['MAGICK_THREAD_LIMIT'] = '1'

    def image_info(self, path):
        executable = shutil.which('identify')
        if not executable:
            raise unittest.SkipTest('ImageMagick identify unavailable')
        result = subprocess.run([executable, '-regard-warnings', '-format', '%m|%w|%h', '-'],
                                input=Path(path).read_bytes(), capture_output=True, text=False, timeout=10)
        if result.returncode:
            raise AssertionError(result.stderr.decode(errors='replace'))
        format_name, width, height = result.stdout.decode().split('|')
        return format_name, int(width), int(height)

    def use_real_mv(self):
        """Exercise only installed rename-only forms on test-owned paths."""
        executable = shutil.which("mv")
        if not executable:
            raise unittest.SkipTest("mv is unavailable")
        plan = json.loads(self.plan.read_text())
        plan["real_mv"] = executable
        self.plan.write_text(json.dumps(plan))

    def use_real_rename_files(self):
        """Exercise installed copy/link/unlink/stat/compare on owned fixtures."""
        plan = json.loads(self.plan.read_text())
        plan['real_rename_files'] = {name: shutil.which(name) for name in ('cp', 'ln', 'rm', 'stat', 'cmp')}
        if not all(plan['real_rename_files'].values()):
            raise unittest.SkipTest('rename filesystem utilities unavailable')
        plan['real_rename_exif'] = shutil.which('exiftool')
        if not plan['real_rename_exif']:
            raise unittest.SkipTest('ExifTool unavailable')
        self.plan.write_text(json.dumps(plan))

    @staticmethod
    def _read_without_atime(path):
        try:
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOATIME", 0))
        except OSError:
            return path.read_bytes()
        with os.fdopen(descriptor, "rb") as source:
            return source.read()

    def _snapshot(self):
        snapshot = {}
        for path in self.root.rglob("*"):
            if (path.relative_to(self.root).parts[0] == ".control" or path.is_symlink()
                    or not path.is_file() or not path.resolve().is_relative_to(self.root)):
                continue
            payload = self._read_without_atime(path)
            snapshot[str(path.relative_to(self.root))] = payload
        return snapshot

    def observe(self, relative):
        """lstat an owned entry, including dangling links; never hash a referent.

        Access time is deliberately excluded: reading fixtures may update it.
        Parents must resolve inside the workspace, but the final symlink is
        observed as an entry even if it points outside or no longer resolves.
        """
        path = Path(os.path.abspath(self.root / relative))
        roots = [self.root, *(Path(t.name) for t in self._extra_temporaries)]
        if not any(path.is_relative_to(root) and path.parent.resolve().is_relative_to(root) for root in roots):
            raise ValueError("observation escapes test workspace")
        try:
            info = path.lstat()
        except FileNotFoundError:
            return EntryState(False)
        kind = ("symlink" if stat.S_ISLNK(info.st_mode) else
                "file" if stat.S_ISREG(info.st_mode) else
                "directory" if stat.S_ISDIR(info.st_mode) else "other")
        return EntryState(
            True, kind, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            stat.S_IMODE(info.st_mode),
            hashlib.sha256(self._read_without_atime(path)).hexdigest() if kind == "file" else None,
            os.readlink(path) if kind == "symlink" else None,
        )

    def _entries(self):
        return {
            str(path.relative_to(self.root)): self.observe(path)
            for path in self.root.rglob("*")
            if path.relative_to(self.root).parts[0] != ".control"
        }

    def _run(self, argv):
        before = self._snapshot()
        before_entries = self._entries()
        first_call = len(self.log.read_text().splitlines())
        first_event = len(self.events.read_text().splitlines())
        process = subprocess.Popen(argv, cwd=self.root, env=self.env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True)
        try:
            stdout, stderr = process.communicate(timeout=getattr(self,'subprocess_timeout',10))
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise
        finally:
            # No owned background child may outlive the test invocation.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        after = self._snapshot()
        after_entries = self._entries()
        calls = [json.loads(line) for line in self.log.read_text().splitlines()[first_call:]]
        events = [json.loads(line) for line in self.events.read_text().splitlines()[first_event:]]
        return Result(process.returncode, stdout.decode("utf-8", "surrogateescape"),
                      stderr.decode("utf-8", "surrogateescape"), calls,
                      {name: data for name, data in after.items() if before.get(name) != data},
                      before_entries, after_entries, events)

    def dispatch(self, *args):
        for argument in args:
            if str(argument).startswith("/"):
                self.path(argument)
        return self._run([str(self.dispatcher), *map(str, args)])

    def use_headless_image_reviews(self):
        """Auto-approve real Qt Review Changes dialogs in isolated test workspaces.

        Planning, eligibility checks, request binding, verification, encoding,
        and publication remain completely real; only the modal Apply click is
        driven offscreen when Apply is enabled (otherwise the dialog rejects).
        """
        self.env.setdefault("QT_QPA_PLATFORM", "offscreen")
        preview = self.control / "kim_preview.py"
        preview_real = self.control / "kim_preview_real.py"
        if not preview_real.exists():
            shutil.copyfile(preview, preview_real)
            preview.write_text(
                "from kim_preview_real import *\n"
                "import kim_preview_real as _real\n"
                "_orig_qt_classes = _real.qt_classes\n"
                "def qt_classes():\n"
                "    app_cls, worker_cls, dialog_cls = _orig_qt_classes()\n"
                "    if not getattr(dialog_cls, '_kimng_headless_wrapped', False):\n"
                "        from PySide6.QtCore import QTimer\n"
                "        orig_exec = dialog_cls.exec\n"
                "        def _exec(self):\n"
                "            def _step():\n"
                "                if getattr(self, 'worker', None) is not None:\n"
                "                    QTimer.singleShot(15, _step)\n"
                "                    return\n"
                "                if self.apply.isEnabled():\n"
                "                    self.apply.click()\n"
                "                if self.isVisible():\n"
                "                    self.reject()\n"
                "            QTimer.singleShot(15, _step)\n"
                "            QTimer.singleShot(15000, self.reject)\n"
                "            return orig_exec(self)\n"
                "        dialog_cls.exec = _exec\n"
                "        dialog_cls._kimng_headless_wrapped = True\n"
                "    return app_cls, worker_cls, dialog_cls\n"
                "_real.qt_classes = qt_classes\n",
                encoding="utf-8",
            )

        action_dialog = self.control / "kim_action_dialog.py"
        action_real = self.control / "kim_action_dialog_real.py"
        if not action_real.exists():
            shutil.copyfile(action_dialog, action_real)
            action_dialog.write_text(
                "from PySide6.QtCore import QTimer\n"
                "from PySide6.QtWidgets import QDialog, QPushButton\n"
                "from kim_action_dialog_real import *\n"
                "import kim_action_dialog_real as _ui\n"
                "_orig_action_exec = _ui.ActionDialog.exec\n"
                "_orig_transform_exec = _ui.TransformBatchDialog.exec\n"
                "_orig_rev_exec = _ui.RotateReviewDialog.exec\n"
                "def _action_exec(self):\n"
                "    def _step():\n"
                "        if getattr(self, 'worker', None) is not None:\n"
                "            QTimer.singleShot(15, _step)\n"
                "            return\n"
                "        btn = getattr(self, 'apply', None) or getattr(self, 'ok_button', None)\n"
                "        if btn is None:\n"
                "            for cand in self.findChildren(QPushButton):\n"
                "                label = cand.text().replace('&', '').casefold().rstrip('….')\n"
                "                if label in ('review changes', 'apply changes', 'ok') and cand.isVisible():\n"
                "                    btn = cand\n"
                "                    break\n"
                "        if btn is not None and btn.isEnabled():\n"
                "            btn.click()\n"
                "        if self.isVisible():\n"
                "            self.reject()\n"
                "    QTimer.singleShot(15, _step)\n"
                "    QTimer.singleShot(15000, self.reject)\n"
                "    return _orig_action_exec(self)\n"
                "def _batch_exec(orig):\n"
                "    def _exec(self):\n"
                "        def _step():\n"
                "            if (getattr(self, 'pending', None) or getattr(self, 'queue', None) or getattr(self, 'tasks', None)):\n"
                "                QTimer.singleShot(15, _step)\n"
                "                return\n"
                "            if self.apply.isEnabled():\n"
                "                self.apply.click()\n"
                "            if self.isVisible():\n"
                "                self.reject()\n"
                "        QTimer.singleShot(15, _step)\n"
                "        QTimer.singleShot(15000, self.reject)\n"
                "        return orig(self)\n"
                "    return _exec\n"
                "def _rev_exec(self):\n"
                "    def _step():\n"
                "        if self.apply_button.isEnabled():\n"
                "            self.apply_button.click()\n"
                "        if self.isVisible():\n"
                "            self.reject()\n"
                "    QTimer.singleShot(15, _step)\n"
                "    QTimer.singleShot(15000, self.reject)\n"
                "    return _orig_rev_exec(self)\n"
                "_ui.ActionDialog.exec = _action_exec\n"
                "_ui.TransformBatchDialog.exec = _batch_exec(_orig_transform_exec)\n"
                "_ui.RotateReviewDialog.exec = _rev_exec\n",
                encoding="utf-8",
            )

        review_ui = self.control / "kim_review_ui.py"
        review_ui_real = self.control / "kim_review_ui_real.py"
        if review_ui.exists() and not review_ui_real.exists():
            shutil.copyfile(review_ui, review_ui_real)
            review_ui.write_text(
                "import os\n"
                "from PySide6.QtCore import QTimer\n"
                "from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox\n"
                "from kim_review_ui_real import *\n"
                "import kim_review_ui_real as _ui\n"
                "_orig_choose_output_policy = _ui.choose_output_policy\n"
                "def choose_output_policy(*args, **kwargs):\n"
                "    want = os.environ.get('KIM_TEST_POLICY_CHOICE', 'create')\n"
                "    if os.environ.get('KIM_POLICY') == 'create':\n"
                "        want = 'create'\n"
                "    timer = QTimer()\n"
                "    def _step():\n"
                "        dlg = QApplication.activeModalWidget()\n"
                "        if not isinstance(dlg, QDialog):\n"
                "            return\n"
                "        choice = dlg.findChild(_ui.OutputPolicyChoice)\n"
                "        if choice is None:\n"
                "            return\n"
                "        choice.set_value(want if want in ('create', 'overwrite') else 'create')\n"
                "        box = dlg.findChild(QDialogButtonBox)\n"
                "        ok = box.button(QDialogButtonBox.Ok) if box is not None else None\n"
                "        if ok is not None and ok.isEnabled():\n"
                "            timer.stop()\n"
                "            ok.click()\n"
                "    timer.timeout.connect(_step)\n"
                "    timer.start(10)\n"
                "    try:\n"
                "        return _orig_choose_output_policy(*args, **kwargs)\n"
                "    finally:\n"
                "        timer.stop()\n"
                "_ui.choose_output_policy = choose_output_policy\n",
                encoding="utf-8",
            )

        metadata_workflow = self.control / "kim_metadata_workflow.py"
        metadata_real = self.control / "kim_metadata_workflow_real.py"
        if metadata_workflow.exists() and not metadata_real.exists():
            shutil.copyfile(metadata_workflow, metadata_real)
            metadata_workflow.write_text(
                "import os\n"
                "import sys\n"
                "from PySide6.QtWidgets import QMessageBox\n"
                "from kim_metadata_workflow_real import *\n"
                "import kim_metadata_workflow_real as _workflow\n"
                "import kim_job as _job\n"
                "_original_present = _job.present_batch_completion\n"
                "def _present(report, *args, **kwargs):\n"
                "    kwargs['graphical'] = False\n"
                "    return _original_present(report, *args, **kwargs)\n"
                "def _main():\n"
                "    _job.present_batch_completion = _present\n"
                "    warning = QMessageBox.warning\n"
                "    critical = QMessageBox.critical\n"
                "    def _warning(parent, title, message, *args, **kwargs):\n"
                "        if title == 'Confirm updating originals':\n"
                "            allow = (\n"
                "                os.environ.get('KIM_TEST_POLICY_CHOICE') == 'overwrite'\n"
                "                and os.environ.get('KIM_POLICY') != 'create'\n"
                "            )\n"
                "            return QMessageBox.Yes if allow else QMessageBox.Cancel\n"
                "        print(f'{title}: {message}', file=sys.stderr)\n"
                "        return QMessageBox.Cancel\n"
                "    def _critical(parent, title, message, *args, **kwargs):\n"
                "        print(f'{title}: {message}', file=sys.stderr)\n"
                "        return QMessageBox.Ok\n"
                "    QMessageBox.warning = staticmethod(_warning)\n"
                "    QMessageBox.critical = staticmethod(_critical)\n"
                "    try:\n"
                "        return _workflow.main()\n"
                "    finally:\n"
                "        QMessageBox.warning = warning\n"
                "        QMessageBox.critical = critical\n"
                "if __name__ == '__main__':\n"
                "    raise SystemExit(_main())\n",
                encoding="utf-8",
            )

        date_dialog = self.control / "kim_date_dialog.py"
        date_dialog_real = self.control / "kim_date_dialog_real.py"
        if date_dialog.exists() and not date_dialog_real.exists():
            shutil.copyfile(date_dialog, date_dialog_real)
            date_dialog.write_text(
                "import os\n"
                "from PySide6.QtCore import QTimer\n"
                "from PySide6.QtWidgets import QApplication, QMessageBox\n"
                "from kim_date_dialog_real import *\n"
                "import kim_date_dialog_real as _dd\n"
                "_orig_date_exec = _dd.PhotoDateDialog.exec\n"
                "def _confirm_overwrite():\n"
                "    if os.environ.get('KIM_TEST_POLICY_CHOICE') != 'overwrite' or os.environ.get('KIM_POLICY') == 'create':\n"
                "        return\n"
                "    dlg = QApplication.activeModalWidget()\n"
                "    if isinstance(dlg, QMessageBox) and dlg.windowTitle() == 'Confirm updating originals':\n"
                "        yes = dlg.button(QMessageBox.Yes)\n"
                "        if yes is not None:\n"
                "            yes.click()\n"
                "def _date_exec(self):\n"
                "    seconds = os.environ.get('KIM_TEST_INTERACTIVE_DATE_SECONDS')\n"
                "    if seconds is not None:\n"
                "        assert self.kind == 'shift' and self.preset is None\n"
                "        seconds = int(seconds)\n"
                "        self.adjust.sign.setCurrentIndex(int(seconds < 0))\n"
                "        remaining = abs(seconds)\n"
                "        for widget, unit in self.adjust.parts:\n"
                "            amount, remaining = divmod(remaining, unit)\n"
                "            widget.setValue(amount)\n"
                "        assert self.adjust.value() == seconds\n"
                "        index = self.fields.findData('all')\n"
                "        assert index >= 0\n"
                "        self.fields.setCurrentIndex(index)\n"
                "        self.refresh()\n"
                "    confirm_timer = QTimer(self)\n"
                "    confirm_timer.timeout.connect(_confirm_overwrite)\n"
                "    step_timer = QTimer(self)\n"
                "    deadline = QTimer(self)\n"
                "    deadline.setSingleShot(True)\n"
                "    deadline.timeout.connect(self.reject)\n"
                "    def _step():\n"
                "        if getattr(self, 'worker', None) is not None or getattr(self, 'pending', False):\n"
                "            return\n"
                "        step_timer.stop()\n"
                "        if self.apply.isEnabled():\n"
                "            self.apply.click()\n"
                "        if self.isVisible():\n"
                "            self.reject()\n"
                "    step_timer.timeout.connect(_step)\n"
                "    confirm_timer.start(10)\n"
                "    step_timer.start(15)\n"
                "    deadline.start(15000)\n"
                "    try:\n"
                "        return _orig_date_exec(self)\n"
                "    finally:\n"
                "        confirm_timer.stop()\n"
                "        step_timer.stop()\n"
                "        deadline.stop()\n"
                "        confirm_timer.deleteLater()\n"
                "        step_timer.deleteLater()\n"
                "        deadline.deleteLater()\n"
                "_dd.PhotoDateDialog.exec = _date_exec\n"
                "if __name__ == '__main__':\n"
                "    import sys\n"
                "    def _critical(parent, title, message, *args, **kwargs):\n"
                "        print(f'{title}: {message}', file=sys.stderr, flush=True)\n"
                "        return QMessageBox.Ok\n"
                "    QMessageBox.critical = staticmethod(_critical)\n"
                "    import kim_job as _job\n"
                "    _original_present = _job.present_batch_completion\n"
                "    def _present(report, *args, **kwargs):\n"
                "        kwargs['graphical'] = False\n"
                "        return _original_present(report, *args, **kwargs)\n"
                "    _job.present_batch_completion = _present\n"
                "    raise SystemExit(_dd.main())\n",
                encoding="utf-8",
            )

        rename_mod = self.control / "kim_rename.py"
        rename_real = self.control / "kim_rename_real.py"
        if rename_mod.exists() and not rename_real.exists():
            shutil.copyfile(rename_mod, rename_real)
            rename_mod.write_text(
                "import json, os\n"
                "from pathlib import Path\n"
                "from PySide6.QtCore import QTimer\n"
                "from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox\n"
                "from kim_rename_real import *\n"
                "import kim_rename_real as _rm\n"
                "import kim_job as _job\n"
                "_orig_run = _rm.run\n"
                "_orig_main = _rm.main\n"
                "_orig_present = _job.present_batch_completion\n"
                "def _log_ui(record):\n"
                "    log_path = os.environ.get('KIM_TEST_UI_EVENTS')\n"
                "    if log_path:\n"
                "        with Path(log_path).open('a', encoding='utf-8') as stream:\n"
                "            stream.write(json.dumps(record, ensure_ascii=False) + '\\n')\n"
                "def _present_hook(report, *args, **kwargs):\n"
                "    _log_ui({\n"
                "        'kind': 'completion',\n"
                "        'title': report.get('title'),\n"
                "        'succeeded': report.get('succeeded', 0),\n"
                "        'failed': report.get('failed', 0),\n"
                "        'cancelled': report.get('cancelled', 0),\n"
                "        'skipped': report.get('skipped', 0),\n"
                "        'stopped': bool(report.get('stopped')),\n"
                "        'retained': list(report.get('groups', {}).get('retained', ())),\n"
                "        'diagnostics': list(report.get('groups', {}).get('diagnostic', ())),\n"
                "        'outputs': [str(p) for p in kwargs.get('outputs', ())],\n"
                "    })\n"
                "    if os.environ.get('KIM_TEST_DISMISS_COMPLETION') == 'yes':\n"
                "        return None\n"
                "    return _orig_present(report, *args, **kwargs)\n"
                "_job.present_batch_completion = _present_hook\n"
                "def _make_input_queue():\n"
                "    raw = os.environ.get('KIM_TEST_INPUT_DIALOGS')\n"
                "    return list(json.loads(raw)) if raw else None\n"
                "def _install_input_hooks():\n"
                "    queue = _make_input_queue()\n"
                "    if queue is None:\n"
                "        return None\n"
                "    orig_text = QInputDialog.getText\n"
                "    orig_item = QInputDialog.getItem\n"
                "    def _get_text(parent, title, label, *args, **kwargs):\n"
                "        if not queue:\n"
                "            _log_ui({'kind': 'input_exhausted', 'label': label})\n"
                "            return '', False\n"
                "        value = queue.pop(0)\n"
                "        _log_ui({'kind': 'input_text', 'label': label, 'value': value})\n"
                "        return ('', False) if value is None else (str(value), True)\n"
                "    def _get_item(parent, title, label, items, *args, **kwargs):\n"
                "        if not queue:\n"
                "            _log_ui({'kind': 'input_exhausted', 'label': label})\n"
                "            return '', False\n"
                "        value = queue.pop(0)\n"
                "        _log_ui({'kind': 'input_item', 'label': label, 'value': value})\n"
                "        if value is None:\n"
                "            return '', False\n"
                "        if isinstance(value, int):\n"
                "            return str(items[value]), True\n"
                "        return str(value), True\n"
                "    QInputDialog.getText = staticmethod(_get_text)\n"
                "    QInputDialog.getItem = staticmethod(_get_item)\n"
                "    return orig_text, orig_item\n"
                "def _run_with_timers(fn, *args, **kwargs):\n"
                "    saved_input = _install_input_hooks()\n"
                "    saved_msgs = None\n"
                "    capture = os.environ.get('KIM_TEST_CAPTURE_ERRORS') == 'yes'\n"
                "    if capture:\n"
                "        saved_msgs = (QMessageBox.critical, QMessageBox.warning, QMessageBox.information)\n"
                "        def _critical(parent, title, text, *a, **kw):\n"
                "            _log_ui({'kind': 'critical', 'title': title, 'text': text})\n"
                "            return QMessageBox.Ok\n"
                "        def _warning(parent, title, text, *a, **kw):\n"
                "            _log_ui({'kind': 'warning', 'title': title, 'text': text})\n"
                "            if title == 'Confirm renaming originals':\n"
                "                allow = (os.environ.get('KIM_TEST_POLICY_CHOICE') == 'overwrite'\n"
                "                         and os.environ.get('KIM_POLICY') != 'create')\n"
                "                return QMessageBox.Yes if allow else QMessageBox.Cancel\n"
                "            return QMessageBox.Cancel\n"
                "        def _information(parent, title, text, *a, **kw):\n"
                "            _log_ui({'kind': 'information', 'title': title, 'text': text})\n"
                "            return QMessageBox.Ok\n"
                "        QMessageBox.critical = staticmethod(_critical)\n"
                "        QMessageBox.warning = staticmethod(_warning)\n"
                "        QMessageBox.information = staticmethod(_information)\n"
                "    timer = QTimer()\n"
                "    deadline = QTimer()\n"
                "    deadline.setSingleShot(True)\n"
                "    def _confirm():\n"
                "        if os.environ.get('KIM_TEST_POLICY_CHOICE') != 'overwrite' or os.environ.get('KIM_POLICY') == 'create':\n"
                "            return\n"
                "        dlg = QApplication.activeModalWidget()\n"
                "        if isinstance(dlg, QMessageBox) and dlg.windowTitle() == 'Confirm renaming originals':\n"
                "            yes = dlg.button(QMessageBox.Yes)\n"
                "            if yes is not None:\n"
                "                yes.click()\n"
                "    def _stop():\n"
                "        timer.stop()\n"
                "        deadline.stop()\n"
                "    deadline.timeout.connect(_stop)\n"
                "    timer.timeout.connect(_confirm)\n"
                "    if not capture:\n"
                "        timer.start(10)\n"
                "    deadline.start(15000)\n"
                "    try:\n"
                "        return fn(*args, **kwargs)\n"
                "    finally:\n"
                "        _stop()\n"
                "        timer.deleteLater()\n"
                "        deadline.deleteLater()\n"
                "        if saved_msgs is not None:\n"
                "            QMessageBox.critical, QMessageBox.warning, QMessageBox.information = saved_msgs\n"
                "        if saved_input is not None:\n"
                "            QInputDialog.getText, QInputDialog.getItem = saved_input\n"
                "def run(args):\n"
                "    return _run_with_timers(_orig_run, args)\n"
                "def main(argv=None):\n"
                "    return _run_with_timers(_orig_main, argv)\n"
                "_rm.run = run\n"
                "_rm.main = main\n"
                "if __name__ == '__main__':\n"
                "    raise SystemExit(main())\n",
                encoding="utf-8",
            )

    def script_input_dialogs(self, answers):
        """Supply explicit answers to Qt QInputDialog prompts in test runs."""
        self.env["KIM_TEST_INPUT_DIALOGS"] = json.dumps(list(answers))

    def capture_ui_events(self, *, dismiss_completion=True, capture_errors=True):
        """Record real Qt error/info/completion events for assertions."""
        log = self.control / "ui_events.jsonl"
        log.touch(exist_ok=True)
        self.env["KIM_TEST_UI_EVENTS"] = str(log)
        if dismiss_completion:
            self.env["KIM_TEST_DISMISS_COMPLETION"] = "yes"
        if capture_errors:
            self.env["KIM_TEST_CAPTURE_ERRORS"] = "yes"
        return log

    def read_ui_events(self):
        log = self.control / "ui_events.jsonl"
        if not log.exists():
            return []
        return [
            json.loads(line)
            for line in log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def install_module_hook(self, module_name, body):
        """Wrap an isolated workspace copy of a Python module without editing src/."""
        target = self.control / f"{module_name}.py"
        backup = self.control / f"{module_name}_real.py"
        if not backup.exists():
            shutil.copyfile(target, backup)
        target.write_text(body, encoding="utf-8")

    def python_action(self, module, *args):
        allowed = {
            "kim_compress.py",
            "kim_convert.py",
            "kim_date_dialog.py",
            "kim_metadata_workflow.py",
            "kim_recipe_core.py",
            "kim_rename.py",
            "kim_resize.py",
            "kim_transform.py",
        }

        if module not in allowed:
            raise ValueError("unknown Python action")

        for argument in args:
            if str(argument).startswith("/"):
                self.path(argument)

        self.env.setdefault("QT_QPA_PLATFORM", "offscreen")
        return self._run([
            str(self.bin / "python3"),
            str(self.control / module),
            *map(str, args),
        ])

    def command(self, tool, *args):
        if tool not in self.tools:
            raise ValueError("unknown adapter")
        return self._run([str(self.bin / tool), *map(str, args)])
