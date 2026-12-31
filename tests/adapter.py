#!/usr/bin/python3
"""External-command adapters. Never forward media or desktop calls by default.

Unknown invocations fail closed. Writes stay within registered, owned fixture roots.
Filesystem adapters are deliberately narrow: extend them with tests when needed.
"""
import json
import re
import base64
import hashlib
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time


ROOT = Path(os.environ["KIM_TEST_ROOT"]).resolve()
CONTROL = ROOT / ".control"
EFFECTS = {}


def real_inspection_command(args):
    """Resolve the real ImageMagick inspection executable."""
    executable = shutil.which("magick", path=os.defpath)

    if not executable:
        raise ValueError("ImageMagick 7 is unavailable")

    return [executable, "identify", *args]


def owned(value):
    path = Path(value)
    if not path.is_absolute():
        path = Path.cwd() / path
    roots = [ROOT, *(Path(p).resolve() for p in json.loads(os.environ.get('KIM_TEST_EXTRA_ROOTS', '[]')))]
    if not any(path.resolve().is_relative_to(root) for root in roots):
        raise ValueError("adapter refused path outside test workspace")
    if path.resolve() in roots:
        raise ValueError("adapter refused workspace root operation")
    return path


def interrupt_progress(state):
    """Inject one progress outcome only within this synthetic workspace."""
    if state not in ('cancelled', 'gone', 'query_failed', 'owner_failed', 'malformed'):
        raise ValueError("unknown progress interruption")
    (CONTROL / "progress-state").write_text(state)
    EFFECTS["progress_interruption"] = state


def run_compress_preview_tool(tool, args, scratch):
    scratch = owned(scratch)
    source = owned(os.readlink('/proc/self/fd/0'))
    if source.stat().st_size > 8 * 1024**2 or not scratch.is_dir():
        raise ValueError("compression preview fixture exceeds its bounds")
    # Only the two preview commands may reach real ImageMagick using this route.
    limits = (
        '-limit', 'width', '32000', '-limit', 'height', '32000',
        '-limit', 'list-length', '2', '-limit', 'memory', '1GiB',
        '-limit', 'map', '2GiB', '-limit', 'disk', '2GiB', '-limit', 'thread', '2',
    )
    if tuple(args[:len(limits)]) != limits:
        raise ValueError("unbounded compression preview command")
    operation = args[len(limits):]
    if tool == 'identify':
        if operation != ['-regard-warnings', '-ping', '-format', '%m %w %h %n\n', '-']:
            raise ValueError("invalid compression preview inspection")
    else:
        coder = operation[0].removesuffix(':-')
        expected = [f'{coder}:-', '+profile', '!{icc,exif}', '+set', 'comment']
        if (coder not in ('JPEG', 'PNG', 'WEBP', 'AVIF') or operation[:5] != expected
                or operation[-1] != f'{coder}:{scratch / "encoded"}'):
            raise ValueError("invalid compression preview encode")
        flags = ' '.join(operation[5:-1])
        if not re.fullmatch(r'(?:-interlace (?:None|Plane) )?(?:-quality [0-9]{1,3})(?: -define jpeg:optimize-coding=true)?|-define png:compression-level=[0-9]',
                            flags):
            raise ValueError("invalid compression preview options")
    command = (
        real_inspection_command(args)
        if tool == "identify"
        else [shutil.which(tool, path=os.defpath), *args]
    )
    return subprocess.run(command, timeout=15,
                          env=dict(os.environ, PATH=os.defpath)).returncode


def main():
    tool, args = Path(sys.argv[0]).name, sys.argv[1:]

    if tool == "magick" and args[:1] == ["identify"]:
        tool, args = "identify", args[1:]
    if tool == "setsid":
        executable = shutil.which("setsid", path=os.defpath)
        if not executable:
            return 127
        os.execv(executable, [executable, *args])
    if tool == "sleep":
        if args != ["0.1"]:
            raise ValueError("test adapter only permits the bounded process-grace delay")
        time.sleep(0.1)
        return 0
    with (CONTROL / "calls.jsonl").open("a") as stream:
        stream.write(json.dumps({"tool": tool, "argv": args}, ensure_ascii=True) + "\n")
    scratch = Path(os.environ.get("MAGICK_TEMPORARY_PATH", ""))
    if (tool in ("magick", "identify") and scratch.name.startswith(('render-', 'inspect-'))
            and scratch.parent.name == "compress-previews"):
        return run_compress_preview_tool(tool, args, scratch)
    plan = json.loads((CONTROL / "plan.json").read_text())

    # Fault injection targets an actual protected encoder invocation,
    # never format discovery or read-only image inspection.
    if (
        tool == "magick"
        and args
        and (
            args[0] == "-"
            or args[0].endswith(":-")
        )
        and plan.get("conversion_encoder_faults")
    ):
        import fcntl
        import stat

        descriptor = sys.stdin.fileno()
        info = os.fstat(descriptor)

        if not stat.S_ISREG(info.st_mode):
            raise ValueError(
                "Encoder fault requires a regular source descriptor"
            )

        if not (
            fcntl.fcntl(descriptor, fcntl.F_GETFL)
            & os.O_NOATIME
        ):
            raise ValueError(
                "Encoder fault requires protected source access"
            )

        source = owned(
            os.readlink("/proc/self/fd/0")
        )

        if not os.path.samestat(info, source.stat()):
            raise ValueError(
                "Encoder fault source identity mismatch"
            )

        fault = plan["conversion_encoder_faults"].get(
            str(source.resolve())
        )

        if fault is not None:
            output = args[-1]

            if ":" in output:
                output = output.split(":", 1)[1]

            destination = owned(output)

            if not any(
                parent.name.startswith(".kimng-stage.")
                for parent in destination.parents
            ):
                raise ValueError(
                    "Encoder fault requires destination-local staging"
                )

            if destination.exists() or destination.is_symlink():
                raise ValueError(
                    "Encoder fault refuses occupied stage"
                )

            if "output_base64" in fault:
                payload = base64.b64decode(
                    fault["output_base64"],
                    validate=True,
                )

                if len(payload) > 8388608:
                    raise ValueError(
                        "Invalid synthetic encoder payload"
                    )

                with destination.open("xb") as stream:
                    stream.write(payload)

            for name, content in fault.get("writes", {}).items():
                target = owned(ROOT / name)

                with target.open("x", encoding="utf-8") as stream:
                    stream.write(content)

            marker = CONTROL / "conversion-encoder-faults.jsonl"

            with marker.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({
                    "source": str(source),
                    "destination": str(destination),
                    "status": int(fault.get("status", 0)),
                }) + chr(10))

            sys.stderr.write(
                fault.get("stderr", "")
            )

            return int(fault.get("status", 0))

    # Convert uses the shared protected inspector. The adapter
    # normalizes "magick identify" to "identify" before dispatch.
    if (
        tool == "identify"
        and "real_conversion" in plan
        and args
        and (
            args[-1] == "-"
            or args[-1].endswith(":-")
        )
    ):
        routes = plan.get("routes", {}).get("identify", {})

        if (
            not any(argument in routes for argument in args)
            and "identify" not in plan.get("responses", {})
        ):
            return real_conversion(
                plan["real_conversion"],
                ["identify", *args],
            )

    # Resize Review Changes uses a protected stdin inspection.
    # This is independent of execution-stage decoder fault injection.
    # Permit only the exact read-only review command, using an owned,
    # bounded fixture and the real installed decoder.
    if (
        tool == "identify"
        and len(args) == 5
        and args[0] == "-regard-warnings"
        and args[1] in ("+ping", "-ping")
        and args[2] == "-format"
        and args[3] in ("%w %h %[orientation]\n", "%m %w %h %n\n")
        and args[4] in ("-", "TGA:-")
    ):

        # Explicit synthetic review fixtures are isolated
        # from execution decoder responses.
        review_response = plan.get("resize_review_response")

        if review_response is not None:
            fixture = owned(os.readlink("/proc/self/fd/0"))

            if not fixture.is_file():
                raise ValueError("Invalid synthetic review fixture")

            sys.stdout.write(review_response["stdout"])
            return int(review_response.get("status", 0))

        fixture = owned(os.readlink("/proc/self/fd/0"))

        if not fixture.is_file():
            raise ValueError(
                "Resize review requires an owned regular fixture"
            )

        limit = 8388608

        if fixture.stat().st_size > limit:
            raise ValueError(
                "Resize review fixture exceeds its test bound"
            )

        payload = sys.stdin.buffer.read(limit + 1)

        if not payload or len(payload) > limit:
            raise ValueError(
                "Invalid Resize review fixture size"
            )

        executable = shutil.which("magick", path=os.defpath)

        if not executable:
            raise ValueError(
                "Resize review image validator unavailable"
            )

        result = subprocess.run(
            real_inspection_command(["-limit", "width", "16384", "-limit", "height", "16384", "-limit", "memory", "768MiB", "-limit", "map", "0", "-limit", "disk", "0", *args]),
            input=payload,
            capture_output=True,
            timeout=60,
            env=dict(os.environ, PATH=os.defpath),
        )

        sys.stdout.buffer.write(result.stdout)
        sys.stderr.buffer.write(result.stderr)
        return result.returncode


    geometry_limits = [
        "-limit", "memory", "256MiB",
        "-limit", "map", "512MiB",
        "-limit", "disk", "1GiB",
        "-limit", "thread", "2",
    ]

    if (
        tool == "magick"
        and args[:len(geometry_limits)] == geometry_limits
    ):
        operation = args[len(geometry_limits):]

        if (
            len(operation) != 8
            or operation[0] != "-size"
            or operation[2:4] != ["xc:none", "-resize"]
            or operation[5:] != ["-format", "%w %h", "info:"]
        ):
            raise ValueError("Invalid geometry planner operation")

        match = re.fullmatch(
            r"([1-9][0-9]*)x([1-9][0-9]*)",
            operation[1],
        )

        if not match:
            raise ValueError("Invalid geometry planner canvas")

        width, height = map(int, match.groups())

        if (
            width > 16384
            or height > 16384
            or width * height > 100000000
        ):
            raise ValueError("Geometry planner fixture exceeds bounds")

        geometry = operation[4]

        if not re.fullmatch(
            r"[0-9xX.%+!^<>@-]+", geometry
        ):
            raise ValueError("Invalid geometry planner geometry")

        executable = shutil.which("magick", path=os.defpath)

        if not executable:
            raise ValueError("ImageMagick geometry planner unavailable")

        return subprocess.run(
            [
                executable,
                "-limit", "width", "16384",
                "-limit", "height", "16384",
                *args,
            ],
            timeout=60,
            env=dict(os.environ, PATH=os.defpath),
        ).returncode

    response = plan["responses"].get(tool)
    counter_name = tool
    for argument, routed in plan.get("routes", {}).get(tool, {}).items():
        if argument in args:
            response = routed
            counter_name += "." + hashlib.sha256(argument.encode()).hexdigest()[:12]
            break
    if tool == "identify" and args == ["-list", "format"] and response is None:
        return subprocess.run(
            real_inspection_command(args),
            timeout=12,
            env=dict(os.environ, PATH=os.defpath),
        ).returncode
    # Profile validation is independent of scripted metadata producers.
    profile_query = ["-j", "-b", "-f", "-a", "-G1:4", "-ICC_Profile", "--"]
    if tool == "exiftool" and args[:-1] == profile_query and "-ICC_Profile" not in plan.get("routes", {}).get(tool, {}):
        fixture = owned(os.readlink('/proc/self/fd/0')) if args[-1] == '-' else owned(args[-1])
        if fixture.stat().st_size > 8388608:
            raise ValueError("profile fixture exceeds owned test bound")
        executable = shutil.which("exiftool", path=os.defpath)
        if not executable:
            raise ValueError("profile validator unavailable")
        return subprocess.run([executable, *args], timeout=10).returncode
    if (tool == "exiftool" and args[:3] == ["-b", "-ICC_Profile", "--"]
            and len(args) == 4 and response is None):
        fixture = owned(args[3])
        if fixture.stat().st_size > 8388608:
            raise ValueError("ICC profile fixture exceeds owned test bound")
        executable = shutil.which("exiftool", path=os.defpath)
        if not executable:
            raise ValueError("test ICC profile reader is unavailable")
        return subprocess.run([executable, *args], timeout=10,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    # Validate the D-Bus boundary even when a response has been scripted.
    if tool in ("qdbus", "qdbus6"):
        references = plan.get("progress_references", [plan.get("progress_reference", "org.kde.kdialog-test /ProgressDialog")])
        owner_query = (len(args) == 4 and args[:3] == ["org.freedesktop.DBus",
            "/org/freedesktop/DBus", "org.freedesktop.DBus.NameHasOwner"]
            and any(args[3] == reference.split()[0] for reference in references))
        if not owner_query and (len(args) < 3 or not any(args[:2] == reference.split() for reference in references)):
            raise ValueError("qdbus requires separate service and object path")
        method = args[2]
        interface = "org.kde.kdialog.ProgressDialog"
        valid = (owner_query or (method in ("wasCancelled", "close") and len(args) == 3)
                 or (method == "showCancelButton" and len(args) == 4 and args[3] in ("true", "false"))
                 or (method == "setLabelText" and len(args) == 4)
                 or (method == "org.freedesktop.DBus.Properties.Set" and len(args) == 6
                     and args[3] == interface and
                     ((args[4] == "autoClose" and args[5] in ("true", "false"))
                      or (args[4] in ("value", "maximum") and args[5].isdecimal()))))
        if not valid:
            raise ValueError("qdbus method argument contract mismatch")
        if (
            not owner_query
            and method == "org.freedesktop.DBus.Properties.Set"
            and len(args) == 6
            and args[4] == "value"
            and plan.get("video_interrupt_after_first_item")
            and any(
                candidate.is_file()
                for candidate in ROOT.rglob("*-transcoded.mp4")
                if CONTROL not in candidate.parents
            )
        ):
            (CONTROL / "progress-gone").touch()
            return 0
    # A producer can remove only this workspace's simulated dialog service.
    if tool in ("qdbus", "qdbus6") and (CONTROL / "progress-gone").exists():
        if owner_query:
            print("false")
            return 0
        sys.stderr.write("ServiceUnknown: owned simulated service disappeared\n")
        return 2
    if tool in ("qdbus", "qdbus6") and (CONTROL / "progress-state").exists():
        state = (CONTROL / "progress-state").read_text()
        if owner_query:
            if state == "owner_failed":
                return 2
            print("false" if state == "gone" else "true")
            return 0
        if state == "gone" or (args[2] == "wasCancelled" and state in ("query_failed", "owner_failed")):
            return 2
        if args[2] == "wasCancelled":
            print("true" if state == "cancelled" else "unexpected")
            return 0
    if (tool in ("qdbus", "qdbus6") and len(args) >= 3 and args[2] == "wasCancelled"
            and plan.get("slideshow_interrupt_during_frame")
            and (CONTROL / "slideshow-magick.pid").exists()):
        (CONTROL / "progress-gone").touch()
    if tool == "magick" and "real_slideshow_magick" in plan and response is None:
        if plan.get("slideshow_hold_magick"):
            (CONTROL / "slideshow-magick.pid").write_text(str(os.getpid()))
            time.sleep(10)
            return 1
        command = list(args)
        if (len(command) != 15 or command[0] != "-" or command[1] != "-auto-orient"
                or command[2] != "-profile" or command[4] != "-profile" or command[6] != "-resize"):
            raise ValueError("unsupported slideshow frame command")
        profiles, output = (command[3], command[5]), command[-1]
        if any(not profile.startswith("/usr/share/color/icc/") or not Path(profile).is_file()
               for profile in profiles):
            raise ValueError("slideshow requires an installed ICC profile")
        if command[8] != "-background" or command[10:13] != ["-gravity", "center", "-extent"]:
            raise ValueError("invalid slideshow padding command")
        payload = sys.stdin.buffer.read(1048577)
        if len(payload) > 1048576 or not payload.startswith((b'\x89PNG\r\n\x1a\n', b'P6\n', b'P3\n', b'\xff\xd8\xff')) or output != "PNG:-":
            raise ValueError("slideshow requires a bounded supported image stream")
        result = subprocess.run([plan["real_slideshow_magick"], *command], input=payload,
                                timeout=10, capture_output=True,
                                env=dict(os.environ, PATH=os.defpath, MAGICK_THREAD_LIMIT="1"))
        sys.stdout.buffer.write(result.stdout)
        sys.stderr.buffer.write(result.stderr)
        return result.returncode
    if tool == "identify" and "real_slideshow_magick" in plan and response is None:
        if len(args) != 5 or args[:3] != ["-regard-warnings", "+ping", "-format"] or args[-1] != "-":
            raise ValueError("unsupported slideshow image inspection")
        payload = sys.stdin.buffer.read(1048577)
        if len(payload) > 1048576:
            raise ValueError("slideshow image exceeds test bound")
        result = subprocess.run(real_inspection_command([*args]), input=payload,
                                capture_output=True, env=dict(os.environ, PATH=os.defpath))
        sys.stdout.buffer.write(result.stdout)
        sys.stderr.buffer.write(result.stderr)
        return result.returncode
    if tool == "magick" and "real_magick" in plan and response is None:
        return real_magick(plan["real_magick"], args)
    if (tool == "magick" and ("real_conversion" in plan or "real_web_email_tools" in plan)
            and response is None and args == ["-list", "format"]):
        executable = plan.get("real_conversion") or plan["real_web_email_tools"]["magick"]
        return subprocess.run([executable, *args], timeout=10,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if tool == "magick" and "real_conversion" in plan and response is None:
        return real_conversion(plan["real_conversion"], args)
    if (tool == "exiftool" and args == ["-b", "-ICC_Profile", "-"]
            and response is None):
        payload = sys.stdin.buffer.read(8388609)
        if len(payload) > 8388608:
            raise ValueError("Resize ICC fixture exceeds test bound")
        return subprocess.run(
            [shutil.which("exiftool", path=os.defpath), *args], input=payload, timeout=20,
            env=dict(os.environ, PATH=os.defpath),
        ).returncode
    if tool == "exiftool" and "real_web_email_tools" in plan and response is None:
        is_readonly = (
            args and args[0] in ("-json", "-j", "-s3")
            and not any(a in ("-o", "-overwrite_original", "-overwrite_original_in_place") or a.startswith("-tagsfromfile") for a in args)
        )
        if is_readonly and args[-1] == "-":
            payload = sys.stdin.buffer.read(1048577)
            if len(payload) > 1048576:
                raise ValueError("web/email metadata probe exceeds test bound")
            return subprocess.run(
                [shutil.which("exiftool", path=os.defpath), *args], input=payload, timeout=15,
                env=dict(os.environ, PATH=os.defpath),
            ).returncode
        if is_readonly and (args[-1].startswith("/") or args[-1].startswith("/proc/")):
            target = owned(args[-1])
            if target.stat().st_size > 1048576:
                raise ValueError("web/email metadata target exceeds test bound")
            return subprocess.run(
                [shutil.which("exiftool", path=os.defpath), *args], timeout=15,
                env=dict(os.environ, PATH=os.defpath),
            ).returncode
        return real_web_email_tool(plan["real_web_email_tools"], tool, args)

    if tool == "exiftool" and "real_conversion" in plan and response is None:
        executable = shutil.which("exiftool", path=os.defpath)
        for value in args:
            path = value.split("<=", 1)[-1] if "<=" in value else value
            if path != "--" and path.startswith("/"):
                owned(path)
        return subprocess.run([executable, *args], timeout=15,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if tool == "cmp" and "real_web_email_tools" in plan and response is None:
        for value in args:
            if value != "--" and value.startswith("/"):
                candidate = Path(value)
                if candidate.is_relative_to(ROOT):
                    owned(candidate)
        executable = shutil.which("cmp", path=os.defpath)
        return subprocess.run([executable, *args], timeout=10,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if tool == "cmp" and "real_conversion" in plan and response is None:
        for value in args:
            if value != "--" and value.startswith("/"):
                owned(value)
        return subprocess.run([shutil.which("cmp", path=os.defpath), *args], timeout=10,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if tool in ("head", "grep", "cut", "od") and response is None:
        executable = shutil.which(tool, path=os.defpath)
        if tool in ("head", "od"):
            path = owned(args[-1])
            if path.stat().st_size > 8388608:
                raise ValueError("format-probe fixture exceeds test bound")
            if tool == "head" and args[:2] != ["-c", "1048576"]:
                raise ValueError("APNG header read exceeded the approved prefix")
        else:
            payload = sys.stdin.buffer.read(1048577)
            if len(payload) > 1048576:
                raise ValueError("format-probe input exceeds its one-megabyte bound")
            result = subprocess.run([executable, *args], input=payload, capture_output=True,
                                    timeout=10, env=dict(os.environ, PATH=os.defpath))
            sys.stdout.buffer.write(result.stdout)
            sys.stderr.buffer.write(result.stderr)
            return result.returncode
        return subprocess.run([executable, *args], timeout=10,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    # Protected Convert and Compression image inspection.
    # Accept only the canonical stdin command. Preserve explicit
    # decoder fault injection and reject unrelated invocations.
    # Shared protected ImageMagick inspection transport.
    # Scripted responses retain precedence over real inspection.
    if (
        tool == "identify"
        and response is None
        and len(args) == 5
        and args[0] == "-regard-warnings"
        and args[1] in ("-ping", "+ping")
        and args[2] == "-format"
        and args[3].replace("\\n", "\n") in (
            "%m|%w|%h\n",
            "%m|%w|%h|%n\n",
            "%m|%w|%h|%n|%[orientation]\n",
            "%m|%w|%h|%n|%[orientation]|%z|%[colorspace]|%[channels]\n",
        )
        and args[4] == "-"
    ):
        import fcntl
        import stat

        descriptor = sys.stdin.fileno()
        info = os.fstat(descriptor)

        if not stat.S_ISREG(info.st_mode):
            raise ValueError(
                "Image inspection requires a regular fixture"
            )

        if not (
            hasattr(os, "O_NOATIME")
            and fcntl.fcntl(descriptor, fcntl.F_GETFL)
                & os.O_NOATIME
        ):
            raise ValueError(
                "Image inspection requires protected stdin"
            )

        fixture = owned(
            os.readlink("/proc/self/fd/0")
        )

        if (
            not fixture.is_file()
            or not os.path.samestat(info, fixture.stat())
        ):
            raise ValueError(
                "Image inspection requires an owned regular fixture"
            )

        limit = 8 * 1024**2

        if info.st_size > limit:
            raise ValueError(
                "Image inspection fixture exceeds test bound"
            )

        payload = sys.stdin.buffer.read(limit + 1)

        if not payload or len(payload) > limit:
            raise ValueError(
                "Empty or oversized image inspection fixture"
            )

        completed = subprocess.run(
            real_inspection_command([
                "-limit", "width", "16384",
                "-limit", "height", "16384",
                "-limit", "memory", "192MiB",
                "-limit", "map", "0",
                "-limit", "disk", "0",
                "-limit", "thread", "1",
                *args,
            ]),
            input=payload,
            capture_output=True,
            timeout=20,
            env=dict(
                os.environ,
                PATH=os.defpath,
                MAGICK_THREAD_LIMIT="1",
            ),
        )

        sys.stdout.buffer.write(completed.stdout)
        sys.stderr.buffer.write(completed.stderr)

        return completed.returncode

    if (
        tool == "identify" and "real_transform" in plan
        and response is None and len(args) == 5
        and args[0] == "-regard-warnings"
        and args[1] in ("-ping", "+ping")
        and args[2] == "-format" and args[4] == "TGA:-"
    ):
        fields = args[3]
        if not re.fullmatch(r"[%a-zA-Z0-9 |_\[\]\\\n]+", fields):
            raise ValueError("Unsupported TGA inspection format")

        fixture = owned(os.readlink("/proc/self/fd/0"))
        if not fixture.is_file() or fixture.stat().st_size > 65536:
            raise ValueError("TGA inspection exceeds test fixture bounds")

        payload = sys.stdin.buffer.read(65537)
        if len(payload) > 65536:
            raise ValueError("TGA inspection exceeds test fixture bounds")

        return subprocess.run(
            real_inspection_command(args),
            input=payload,
            timeout=15,
            env=dict(os.environ, PATH=os.defpath),
        ).returncode

    if tool == "identify" and response is None:
        executable = shutil.which("magick", path=os.defpath)
        if executable and args and "--" in args and args[-1] != "-":
            owned(args[-1])
            return subprocess.run(real_inspection_command([*args]), timeout=15,
                                  env=dict(os.environ, PATH=os.defpath)).returncode
    if tool == "magick" and "real_compression" in plan and response is None:
        return real_compression(plan["real_compression"], args)
    if tool == "magick" and "real_resize" in plan and response is None:
        return real_resize(plan["real_resize"], args)
    if tool == "magick" and "real_transform" in plan and response is None:
        return real_transform(plan["real_transform"], args)
    if tool in ("ffmpeg", "ffprobe") and "real_video_tools" in plan and response is None:
        return real_video_tool(plan["real_video_tools"], tool, args, plan)
    if tool == "exiftool" and "real_video_tools" in plan and response is None:
        source = owned(args[-1])
        return subprocess.run([shutil.which("exiftool", path=os.defpath), *args], timeout=15,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if "real_contactsheet_tools" in plan and tool in ("magick", "identify") and response is None:
        return real_contactsheet_tool(plan["real_contactsheet_tools"], tool, args)
    if "real_publication_tools" in plan and tool in ("magick", "identify", "pdfinfo", "pdftoppm") and response is None:
        return real_publication_tool(plan["real_publication_tools"], tool, args)
    if "real_web_email_tools" in plan and tool in ("magick", "identify", "exiftool") and response is None:
        return real_web_email_tool(plan["real_web_email_tools"], tool, args)
    if "real_gallery_collage_tools" in plan and tool in ("magick", "identify") and response is None:
        return real_gallery_collage_tool(plan["real_gallery_collage_tools"], tool, args)
    if tool == "exiftool" and "real_stripmeta" in plan and response is None:
        return real_stripmeta(plan["real_stripmeta"], args)
    if isinstance(response, list):
        counter = CONTROL / (counter_name + ".index")
        index = int(counter.read_text()) if counter.exists() else 0
        if index >= len(response):
            raise ValueError("scripted responses exhausted for " + tool)
        counter.write_text(str(index + 1))
        response = response[index]
    if response and response.get("passthrough"):
        if "interrupt" in response:
            interrupt_progress(response["interrupt"])
        for name, content in response.get("writes", {}).items():
            path = owned(ROOT / name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        response = None
        if tool == "magick" and "real_transform" in plan:
            return real_transform(plan["real_transform"], args)
        if tool == "magick" and "real_publication_tools" in plan:
            return real_publication_tool(plan["real_publication_tools"], tool, args)
        if tool == "magick" and "real_gallery_collage_tools" in plan:
            return real_gallery_collage_tool(plan["real_gallery_collage_tools"], tool, args)
        if tool in ("magick", "identify") and "real_web_email_tools" in plan:
            return real_web_email_tool(plan["real_web_email_tools"], tool, args)
    if tool == "mv" and "real_mv" in plan and response is None:
        if args in (["--help"], ["--version"]):
            return subprocess.call([plan["real_mv"], *args])
        if len(args) != 5 or args[2] != "--" or args[:2] not in (
                ["--no-copy", "-fT"], ["--exchange", "-T"]):
            raise ValueError("real mv requires a rename-only publication form")
        for value in args[3:]:
            owned(value)
        if plan.get("metadata_publication_fail"):
            return 74
        return subprocess.call([plan["real_mv"], *args])
    if response is not None:
        if tool == "ffmpeg" and "-progress" in args:
            progress_path = owned(args[args.index("-progress") + 1])
            with progress_path.open("wb") as stream:
                stream.write(b"out_time_ms=100000\nprogress=end\n")
        if tool == "kdialog" and any(flag in args for flag in (
                "--getexistingdirectory", "--getsavefilename")) and response.get("stdout", "").strip():
            owned(response["stdout"].strip())
        for name, content in response.get("writes", {}).items():
            path = owned(ROOT / name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        if "output_base64" in response:
            if tool not in ("magick", "convert", "montage", "mogrify", "exiftool", "cp", "ffmpeg"):
                raise ValueError("output injection unsupported for " + tool)
            output = args[args.index("-o") + 1] if tool == "exiftool" else args[-1]
            if tool == "magick":
                if ":" in output:
                    output = output.split(":", 1)[1]
            path = owned(output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(base64.b64decode(response["output_base64"], validate=True))
            EFFECTS["output"] = str(path)
        if "interrupt" in response:
            interrupt_progress(response["interrupt"])
        if response.get("disappear_progress"):
            (CONTROL / "progress-gone").touch()
            EFFECTS["progress_service_disappeared"] = True
        if response.get("cancel"):
            (CONTROL / "cancelled").touch()
            EFFECTS["cancel_requested"] = True
        if response.get("barrier"):
            barrier = owned(CONTROL / ("barrier-" + response["barrier"]))
            barrier.mkdir(exist_ok=True)
            (barrier / str(os.getpid())).touch()
            deadline = time.monotonic() + 5
            while len(list(barrier.iterdir())) < 2:
                if time.monotonic() > deadline:
                    raise ValueError("barrier timed out")
                time.sleep(0.01)
        sys.stdout.write(response.get("stdout", ""))
        sys.stderr.write(response.get("stderr", ""))
        return response.get("status", 0)
    if tool in plan.get('real_rename_files', {}) and not (tool == 'rm' and '-rf' in args):
        if tool == 'stat':
            if len(args) != 4 or args[0] != '-c' or args[2] != '--':
                raise ValueError('unsupported rename stat')
            owned(args[-1])
        else:
            forms = {'cp': ['--preserve=mode,ownership,timestamps,xattr', '--'], 'ln': ['-T', '--'], 'cmp': ['-s', '--']}
            if tool == 'rm':
                values = args[2:] if args[:2] == ['-f', '--'] else args[1:] if args[:1] == ['--'] else []
                if len(values) != 1:
                    raise ValueError('unsupported rename removal')
            else:
                if args[:2] != forms[tool] or len(args) != 4:
                    raise ValueError('unsupported rename filesystem command')
                values = args[2:]
            for value in values:
                owned(value)
            if tool == 'cp' and not Path(args[-1]).parent.name.startswith('.kimng-stage.'):
                raise ValueError('rename copies require private staging')
        return subprocess.run([plan['real_rename_files'][tool], *args], timeout=10).returncode
    if tool == 'exiftool' and 'real_rename_exif' in plan:
        raw = (len(args)==4 and args[0]=='-s3' and args[1] in
               ('-DateTimeOriginal','-CreateDate','-ModifyDate') and args[2]=='--')
        formatted = (len(args)==6 and args[0]=='-s3' and args[1] in
               ('-DateTimeOriginal','-CreateDate','-ModifyDate') and args[2]=='-d' and args[4]=='--')
        if not (raw or formatted):
            raise ValueError('unsupported rename EXIF query')
        owned(args[-1])
        return subprocess.run([plan['real_rename_exif'], *args], timeout=10).returncode
    if tool in plan.get("real_metadata_tools", {}):
        if tool == "exiftool":
            for value in args:
                if value == "--":
                    continue
                candidate = value.split("<=", 1)[-1]
                if candidate.startswith("/") and Path(candidate).exists():
                    owned(candidate)
            if "-o" in args:
                destination = owned(args[args.index("-o") + 1])
                if destination.exists() or destination.is_symlink():
                    raise ValueError("metadata output must be an unused owned stage")
        elif tool == "touch" and args[:1] in (["-m"], ["-a"]) and len(args) == 5 and args[1] == "-d" and args[3] == "--":
            owned(args[4])
        elif tool == "touch" and args[:1] == ["-m"] and len(args) == 5 and args[1] == "-r" and args[3] == "--":
            owned(args[2]); owned(args[4])
        elif tool == "touch" and len(args) == 4 and args[0] == "-r" and args[2] == "--":
            owned(args[1]); owned(args[3])
        elif tool == "chmod" and len(args) == 2 and args[0].startswith("--reference="):
            owned(args[0].split("=", 1)[1]); owned(args[1])
        else:
            if tool != "exiftool":
                raise ValueError("unsupported real metadata preparation")
        result = subprocess.run([plan["real_metadata_tools"][tool], *args], timeout=10)
        return result.returncode
    if tool == "gettext":
        print(args[-1])
    elif tool == "kreadconfig6":
        key = args[args.index("--key") + 1]
        print(plan["config"].get(key, ""))
    elif tool in ("qdbus", "qdbus6"):
        if args[2] == "org.freedesktop.DBus.NameHasOwner":
            print("true")
        elif args[2] == "wasCancelled":
            print("true" if (CONTROL / "cancelled").exists() else "false")
    elif tool == "kdialog":
        if "--progressbar" in args:
            print(plan.get("progress_reference", "org.kde.kdialog-test /ProgressDialog"))
        elif "--inputbox" in args:
            index = args.index("--inputbox")
            print(args[index + 2] if len(args) > index + 2 else "")
        elif "--radiolist" in args:
            choices = args[args.index("--radiolist") + 2:]
            for index in range(0, len(choices), 3):
                if choices[index + 2] == "on":
                    print(choices[index])
                    break
            else:
                raise ValueError("radiolist has no selected default")
        elif "--menu" in args:
            index = args.index("--menu") + 2
            print(args[index])
        elif "--getexistingdirectory" in args:
            path = owned(ROOT / "out")
            path.mkdir(exist_ok=True)
            print(path)
        elif "--getsavefilename" in args:
            path = owned(ROOT / "out")
            path.mkdir(exist_ok=True)
            print(path / "publication.pdf")
        elif not any(flag in args for flag in ("--yesnocancel", "--yesno", "--error", "--msgbox", "--textbox")):
            raise ValueError("unsupported kdialog invocation")
    elif tool == "mktemp":
        directory = "-d" in args
        template = args[-1] if args else str(CONTROL / "tmp" / "settings.XXXXXX")
        # kim_all hard-codes /tmp; relocate that allocation into this test.
        if template.startswith("/tmp/kim."):
            template = str(CONTROL / "tmp" / Path(template).name)
        path = owned(template)
        prefix, separator, suffix = path.name.partition("XXXXXX")
        if not separator:
            raise ValueError("unsupported mktemp template")
        if directory:
            directory_name = tempfile.mkdtemp(prefix=prefix, suffix=suffix, dir=path.parent)
            EFFECTS["directory_mode"] = Path(directory_name).stat().st_mode & 0o777
            print(directory_name)
        else:
            descriptor, name = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=path.parent)
            os.close(descriptor)
            print(name)
    elif tool == "identify":
        signature_format = "%m %w %h %[orientation] %[colorspace] %[gamma] %g %T %D %#\\n"
        image_records_format = "%m|%w|%h|%T|%n|%#\\n"
        web_input_format = "%m|%w|%h|%[orientation]|%n\\n"
        web_color_input_format = "%m|%w|%h|%[orientation]|%n|%[colorspace]\\n"
        signature = (len(args) == 5 and args[:3] == ["-regard-warnings", "+ping", "-format"]
                     and args[3] == signature_format and args[4] in ("-", "TGA:-"))
        hinted = args == ["-regard-warnings", "+ping", "-format", "%m %w %h\\n", "TGA:-"]
        compression = hinted or args == ["-regard-warnings", "+ping", "-format", "%m %w %h\\n", "-"]
        compression = compression or (
            len(args) == 5
            and args[:3] == ["-regard-warnings", "+ping", "-format"]
            and args[3].replace(chr(92) + "n", chr(10))
                == "%m %w %h %n" + chr(10)
            and args[4] == "-"
        )
        formatted = signature or compression or args == ["-regard-warnings", "+ping", "-format", "%m\\n", "-"]
        limit = 8388608 if signature else (8388608 if compression and "real_resize" in plan else (65536 if compression else 4096))
        expanded = (
            len(args) == 5
            and args[:3] == ["-regard-warnings", "-ping", "-format"]
            and args[3].replace("\\n", "\n") == "%m|%w|%h|%n|%[orientation]\n"
            and args[4] == "-"
        )
        if expanded:
            fixture_path = owned(os.readlink("/proc/self/fd/0"))
            if fixture_path.stat().st_size > 8388608:
                raise ValueError("expanded observation exceeds test fixture bounds")
            limit = 8388608
            payload = sys.stdin.buffer.read(limit + 1)
            image_format = args[3]
            formatted = True
        elif (len(args) == 4 and args[:3] == ['-ping', '-format', web_color_input_format]
                and args[3] == '-'):
            payload = sys.stdin.buffer.read(limit + 1)
            image_format = web_color_input_format
        elif (len(args) == 4 and args[:3] == ['-ping', '-format', web_input_format]
                and args[3] == '-'):
            payload = sys.stdin.buffer.read(limit + 1)
            image_format = web_input_format
        elif (len(args) == 5 and args[:3] == ['-regard-warnings', '-format', image_records_format]
                and args[3] == '--'):
            fixture_path = owned(args[4])
            if fixture_path.stat().st_size > 8388608:
                raise ValueError('full image validation fixture exceeds test bound')
            payload = fixture_path.read_bytes()
            image_format = image_records_format
        elif formatted:
            payload = sys.stdin.buffer.read(limit + 1)
            image_format = args[3] if signature or compression else ("%m %w %h\\n" if compression else "%m\\n")
        elif len(args) == 4 and args[:3] == ["-regard-warnings", "+ping", "--"]:
            payload = owned(args[3]).read_bytes()
        else:
            raise ValueError("unconfigured external command: identify " + repr(args))
        if len(payload) > limit:
            raise ValueError("validation fixture too large")
        executable = shutil.which("magick", path=os.defpath)
        if not executable:
            raise ValueError("test image validator is unavailable")
        with tempfile.TemporaryDirectory(dir=CONTROL) as folder:
            fixture = Path(folder) / "fixture"
            fixture.write_bytes(payload)
            options = ["-format", image_format] if formatted or image_format in (image_records_format, web_input_format, web_color_input_format) else []
            input_name = ("TGA:" if hinted or (signature and args[4] == "TGA:-") else "") + str(fixture)
            # Decoder delegates (e.g. Ghostscript) need their normal utility
            # PATH. Input remains a bounded, private synthetic fixture.
            environment = dict(os.environ, PATH=os.defpath)
            return subprocess.call(real_inspection_command(["-regard-warnings", "+ping", *options, "--", input_name]),
                                   env=environment)
    elif tool == "mv" and args == ["--help"]:
        # Model a rename-only-capable installation; missing capability is tested
        # separately. Filesystem implementation below uses os.rename, no copy.
        print("--no-copy --no-target-directory")
    elif tool == "mv" and args == ["--version"]:
        print("mv (modeled coreutils)")
    elif tool == 'cmp':
        if len(args) != 4 or args[:2] != ['-s', '--']:
            raise ValueError('unsupported byte comparison')
        for value in args[2:]:
            owned(value)
        return subprocess.call([shutil.which('cmp', path=os.defpath), *args])
    elif tool == "stat":
        if (len(args) == 4
                and args[:3] == ["-Lc", "%d:%i", "--"]):
            info = owned(args[3]).stat()
            print(f"{info.st_dev}:{info.st_ino}")
            return 0
        if len(args) != 4 or args[:1] != ["-c"] or args[2] != "--":
            raise ValueError("unsupported stat invocation")
        info = owned(args[3]).lstat()
        formats = {"%h:%d:%i": f"{info.st_nlink}:{info.st_dev}:{info.st_ino}",
                   "%d:%i": f"{info.st_dev}:{info.st_ino}", "%d": str(info.st_dev),
                   "%h": str(info.st_nlink), "%s": str(info.st_size)}
        if args[1] == '%d:%i:%s:%y:%f:%u:%g':
            print(f'{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_mode}:{info.st_uid}:{info.st_gid}')
            return 0
        if args[1] == '%a:%u:%g:%y':
            print(f'{info.st_mode & 0o7777}:{info.st_uid}:{info.st_gid}:{info.st_mtime_ns}')
            return 0
        if args[1] == '%x:%y':
            print(f'{info.st_atime_ns}:{info.st_mtime_ns}')
            return 0
        if args[1] in (
            '%h:%d:%i:%s:%y:%z',
            '%d:%i:%s:%y:%z:%h',
        ):
            return subprocess.run(
                [shutil.which('stat', path=os.defpath), *args],
                timeout=10,
                env=dict(os.environ, PATH=os.defpath),
            ).returncode
        if args[1] in ('%x', '%y', '%Y'):
            return subprocess.run([shutil.which('stat', path=os.defpath), *args], timeout=10,
                                  env=dict(os.environ, PATH=os.defpath)).returncode
        if args[1] not in formats:
            raise ValueError("unsupported stat format")
        print(formats[args[1]])
    elif tool == "sort":
        if len(args) != 5 or args[:2] != ["-z", "-t"] or args[3:] != ["-k1,1V", "-k2,2V"] or args[2] != "\t":
            raise ValueError("unsupported sort operation")
        result = subprocess.run([shutil.which("sort", path=os.defpath), *args], input=sys.stdin.buffer.read(),
                                capture_output=True, timeout=5)
        sys.stdout.buffer.write(result.stdout)
        return result.returncode
    elif tool in ("basename", "dirname"):
        value = args[-1]
        print(os.path.basename(value) if tool == "basename" else os.path.dirname(value) or ".")
    elif tool in ("date", "tr"):
        if tool == "date" and not (len(args) == 1 and args[0].startswith("+") or
                                    len(args) == 3 and args[0] == "-d" and args[2].startswith("+")):
            raise ValueError("unsupported date conversion")
        if tool == "tr" and args not in (["[:upper:]", "[:lower:]"], ["[:lower:]", "[:upper:]"]):
            raise ValueError("only case translation is supported")
        return subprocess.call(["/usr/bin/" + tool, *args])
    elif tool == "awk":
        return subprocess.call([shutil.which("awk", path=os.defpath), *args])
    elif tool == "cat":
        if not args:
            sys.stdout.buffer.write(sys.stdin.buffer.read())
        for value in args:
            if value != "--":
                sys.stdout.buffer.write(owned(value).read_bytes())
    elif tool in ("mkdir", "mkfifo", "rm", "cp", "mv", "touch", "chmod", "ln"):
        filesystem(tool, args)
    else:
        raise ValueError("unconfigured external command: " + tool)
    return 0


def real_magick(executable, args):
    # Restrict the real-tool seam to synthetic PPM files and a tiny operation
    # grammar. No coders, delegates, URLs, @files, globs or output side effects.
    if len(args) not in (2, 3):
        raise ValueError("real magick supports copy, -flip and -flop only")
    source, destination = owned(args[0]), owned(args[-1])
    operation = args[1:-1]
    if operation not in ([], ["-flip"], ["-flop"]):
        raise ValueError("unsupported real magick operation")
    for path in (source, destination):
        if path.suffix != ".ppm" or any(char in str(path) for char in "[]%@:*?\\"):
            raise ValueError("real magick requires plain owned PPM paths")
    if source == destination or destination.exists() or destination.is_symlink():
        raise ValueError("real magick requires a new output")
    if source.read_bytes() != b"P6\n3 2\n255\n" + bytes.fromhex(
            "ff0000 00ff00 0000ff ffff00 ff00ff 00ffff"):
        raise ValueError("real magick accepts only the synthetic fixture")
    destination.parent.mkdir(parents=True, exist_ok=True)
    return subprocess.call([executable, str(source), *operation, "-depth", "8", str(destination)])


def real_contactsheet_tool(tools, tool, args):
    """Bounded, workspace-owned ImageMagick calls for contact sheet regression tests."""
    executable = tools[tool]
    if tool == "magick":
        if args[0] == 'montage':
            assert '-tile' in args and '-geometry' in args and '-title' in args
            output_name = args[-1]
        elif ('-extent' in args or '-append' in args) and args[-1].startswith('PNG:'):
            output_name = args[-1]
        elif (args[-2] == '-adjoin' or '-density' in args) and args[-1].startswith('PDF:'):
            output_name = args[-1]
        else:
            raise ValueError('unsupported contact-sheet ImageMagick command')
        output = owned(output_name.removeprefix('PNG:').removeprefix('PDF:'))
        if (output.exists() or not any(x.name.startswith('.kimng-stage.') for x in output.parents)):
            raise ValueError('contact-sheet output must use a new owned stage')
        for item in args:
            value = item.removeprefix('PNG:').removeprefix('PDF:')
            if value.startswith('/'):
                owned(value)
        return subprocess.run([executable, *args], timeout=90,
                              env=dict(os.environ, PATH=os.defpath,
                                       MAGICK_THREAD_LIMIT='1')).returncode
    if tool == 'identify':
        if not (len(args) == 5 and args[3] == '--' and args[0] in ('-ping', '-regard-warnings')):
            raise ValueError('unsupported contact-sheet inspection')
        owned(args[-1])
        return subprocess.run(real_inspection_command([*args]), timeout=90,
                              env=dict(os.environ, PATH=os.defpath,
                                       MAGICK_THREAD_LIMIT='1')).returncode
    raise ValueError('unsupported contact-sheet tool')


def real_publication_tool(tools, tool, args):
    executable = tools.get(tool, shutil.which(tool, path=os.defpath))
    if tool == 'magick':
        if len(args) < 4 or args[-1].split('.')[-1].lower() not in ('pdf', 'tif', 'tiff', 'gif'):
            raise ValueError('publication producer requires an approved derived format')
        output = owned(args[-1])
        in_stage = (
            output.parent.name.startswith('.kimng-stage.')
            or (
                output.parent.name.startswith('.pdf-pages-')
                and output.parent.parent.name.startswith('.kimng-stage.')
            )
        )
        if output.exists() or output.is_symlink() or not in_stage:
            raise ValueError('publication producer requires a new private stage')
        if args[0] == 'montage':
            if (len(args) < 14 or args[1] != '-tile' or args[3] != '-geometry' or
                    args[5] != '-page' or args[7:11] != ['-density', '72', '-background', 'white'] or
                    args[11] != '--'):
                raise ValueError('unsupported real montage invocation')
            input_values = args[12:-1]
            if not input_values:
                raise ValueError('real montage requires input images')
        elif args[0] == '--':
            if len(args) >= 4 and args[-2] == '-adjoin':
                input_values = args[1:-2]
                if not input_values:
                    raise ValueError('real TIFF join requires input images')
            elif (len(args) >= 8 and args[-6:-4] == ['-set', 'delay'] and
                  args[-4].isdigit() and args[-3] == '-loop' and args[-2].isdigit()):
                input_values = args[1:-6]
                if not input_values:
                    raise ValueError('real GIF animation requires input images')
            else:
                raise ValueError('unsupported real publication command')
        else:
            raise ValueError('unsupported real publication command')
        for value in input_values:
            source = owned(value)
            if not source.is_file() or source.stat().st_size > 65536 or source.suffix.lower() not in ('.ppm', '.png'):
                raise ValueError('publication producer requires small owned image fixtures')
        return subprocess.run([executable, *args], timeout=30,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if tool == 'identify':
        if args and args[-1] != '-' and '--' in args:
            fixture = owned(args[-1])
            if fixture.stat().st_size > 1048576:
                raise ValueError('web/email image exceeds test bound')
            return subprocess.run(real_inspection_command([*args]), timeout=20,
                                  env=dict(os.environ, PATH=os.defpath)).returncode
        if (len(args) == 5 and args[0] in ('-ping', '-regard-warnings') and
                args[1] == '-format' and args[3] == '--'):
            owned(args[4])
        elif len(args) == 4 and args[:3] == ['-regard-warnings', '-verbose', '--']:
            owned(args[3])
        elif len(args) == 3 and args[0] == '-verbose' and args[1] == '--':
            owned(args[2])
        else:
            raise ValueError('unsupported real publication identify query')
        return subprocess.run(real_inspection_command([*args]), timeout=20,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if tool == 'pdfinfo':
        if len(args) != 1:
            raise ValueError('pdfinfo accepts one owned PDF')
        owned(args[0])
        return subprocess.run([executable, *args], timeout=20, text=True,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if tool == 'pdftoppm':
        if len(args) != 9 or args[:6] != ['-f', args[1], '-l', args[3], '-scale-to', '32'] or args[6] != '-png':
            raise ValueError('unsupported PDF validation render')
        owned(args[7])
        owned(args[8])
        return subprocess.run([executable, *args], timeout=30,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    raise ValueError('unsupported real publication tool')


def real_gallery_collage_tool(tools, tool, args):
    """Use real ImageMagick only on small owned PPMs and private PNG/PPM stages."""
    executable = (
        shutil.which("magick", path=os.defpath)
        if tool == "identify" else tools[tool]
    )
    def is_private_stage(path):
        return any(parent.name.startswith('.kimng-stage.') for parent in path.parents)

    if tool == 'identify':
        valid = (len(args) == 5 and args[:3] == ['-regard-warnings', '-format', '%m|%w|%h|%T|%n|%#\\n']
                 and args[3] == '--')
        ping = (len(args) == 5 and args[:2] == ['-ping', '-format']
                and args[2] == '%m|%w|%h|%n\\n' and args[3] == '--')
        pixels = (len(args) == 5 and args[:2] == ['-regard-warnings', '-format']
                  and args[2] == '%[pixel:p{5,5}]|%[pixel:p{17,5}]' and args[3] == '--')
        if not (valid or ping or pixels):
            raise ValueError('unsupported gallery/collage image inspection')
        path = owned(args[-1])
        if not path.is_file() or path.stat().st_size > 8388608:
            raise ValueError('gallery/collage inspection requires a small owned image')
        return subprocess.run(real_inspection_command([*args]), timeout=20,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    # New KIMng collage layouts: permit only small, owned ImageMagick stages.
    # Keep the old collage producer's strict command grammar unchanged.
    if tool == 'magick' and args[:1] == ['-size']:
        if (len(args) != 4 or not re.fullmatch(r'[1-9][0-9]{2,3}x[1-9][0-9]{2,3}', args[1])
                or not args[2].startswith('xc:')):
            raise ValueError('unsupported collage canvas initialization')
        width, height = map(int, args[1].split('x'))
        output = owned(args[-1].removeprefix('PNG:'))
        if (width > 1024 or height > 1024 or not is_private_stage(output)
                or output.exists() or not args[-1].startswith('PNG:')):
            raise ValueError('collage canvas is outside test bounds')
        return subprocess.run([executable, *args], timeout=30,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if tool == 'magick' and args[:3] == ['--', '-[0]', '-auto-orient']:
        output = owned(args[-1].removeprefix('PNG:'))
        payload = sys.stdin.buffer.read(1048577)
        if (len(payload) > 131072 or not payload.startswith((b'P6\n', b'P3\n'))
                or args[3] != '-resize' or '-extent' not in args
                or not is_private_stage(output) or output.exists()
                or not args[-1].startswith('PNG:')):
            raise ValueError('unsupported new collage tile')
        return subprocess.run([executable, *args], input=payload, timeout=30,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if tool == 'magick' and len(args) >= 4 and args[1] == '(':
        source = owned(args[0])
        output = owned(args[-1].removeprefix('PNG:'))
        if (not source.is_file() or not is_private_stage(source)
                or not is_private_stage(output) or output.exists()
                or '-shadow' not in args or not args[-1].startswith('PNG:')):
            raise ValueError('unsupported new collage shadow')
        return subprocess.run([executable, *args], timeout=30,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if tool == 'magick' and args[:1] == ['--'] and '-composite' in args:
        if len(args) < 6 or args[-2] != '-composite':
            raise ValueError('unsupported new collage composition')
        canvas = owned(args[1]); tile = owned(args[2])
        output = owned(args[-1].removeprefix('PNG:'))
        if (not all(path.is_file() and is_private_stage(path) and path.stat().st_size <= 8388608
                    for path in (canvas, tile))
                or not is_private_stage(output) or output.exists()
                or not args[-1].startswith('PNG:')):
            raise ValueError('new collage composition must stay in private staging')
        return subprocess.run([executable, *args], timeout=30,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if tool == 'magick' and args[:1] == ['--'] and len(args) == 3 and args[-1].startswith('PNG:'):
        source = owned(args[1]); output = owned(args[-1].removeprefix('PNG:'))
        if (not source.is_file() or not is_private_stage(source)
                or not is_private_stage(output) or source.stat().st_size > 8388608):
            raise ValueError('new collage finalization must stay in private staging')
        return subprocess.run([executable, *args], timeout=30,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if args[:1] == ['montage']:
        if len(args) < 10 or args[1] != '-background' or args[3] != '-tile' or args[5] != '-geometry' or args[7] != '--':
            raise ValueError('unsupported real collage montage')
        output = owned(args[-1].removeprefix('PNG:'))
        inputs = [owned(value) for value in args[8:-1]]
        if (not inputs or output.exists() or output.is_symlink() or not is_private_stage(output)):
            raise ValueError('montage output must be a new private stage')
        if any(not path.is_file() or path.stat().st_size > 131072 or path.suffix != '.png'
               for path in inputs):
            raise ValueError('montage inputs must be small private PNG tiles')
        return subprocess.run([executable, *args], timeout=30,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    # Gallery main image producer consumes stdin; all collage producers consume
    # one test-owned PPM source and write one private PNG tile.
    if args[:1] == ['-']:
        if (len(args) != 4 or args[1] != '-resize'
                or args[2] not in ('1920x1920>', '3840x3840>')):
            raise ValueError('unsupported real gallery image producer')
        output = owned(args[-1].split(':', 1)[1])
        if output.suffix != '.ppm' or not output.parent.name == 'images':
            raise ValueError('gallery image must be a private PPM asset')
        return subprocess.run([executable, *args], stdin=sys.stdin.buffer, timeout=20,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if args[:1] == ['--']:
        if len(args) == 5 and args[1].endswith('[0]') and args[2:4] == ['-resize', '360x360>']:
            source = owned(args[1][:-3])
            output = owned(args[-1].removeprefix('PNG:'))
            if (source.suffix not in ('.ppm', '.png') or source.stat().st_size > 8388608
                    or output.suffix != '.png'):
                raise ValueError('unsupported gallery thumbnail')
            return subprocess.run([executable, *args], timeout=20,
                                  env=dict(os.environ, PATH=os.defpath)).returncode
        if args[:2] == ['--', '-[0]']:
            output = owned(args[-1].removeprefix('PNG:'))
            payload = sys.stdin.buffer.read(1048577)
            if (args[2] != '-resize' or len(payload) > 131072
                    or not payload.startswith((b'P6\n', b'P3\n'))
                    or not is_private_stage(output)
                    or output.exists() or output.is_symlink()):
                raise ValueError('collage tile requires a tiny PPM and private stage')
            return subprocess.run([executable, *args], input=payload, timeout=30,
                                  env=dict(os.environ, PATH=os.defpath)).returncode
    raise ValueError('unsupported real gallery/collage ImageMagick command')


def real_web_email_tool(tools, tool, args):
    """Run only small PPM/JPEG fixtures through the web/email action grammar."""
    executable = tools.get(tool, shutil.which(tool, path=os.defpath))
    if tool == 'identify':
        # Permit the dispatcher's read-only ICC inspection of
        # generated files inside the disposable test workspace.
        if (len(args) == 4 and args[0] == '-format'
                and args[2] == '--'
                and args[1] in ('%[profiles]\\n', '%[profile:icc]')):
            fixture = owned(args[3])
            if not fixture.is_file() or fixture.stat().st_size > 1048576:
                raise ValueError('web/email ICC inspection exceeds test bound')
            return subprocess.run(real_inspection_command([*args]), timeout=20,
                                  env=dict(os.environ, PATH=os.defpath)).returncode
        if (len(args) == 5 and args[:2] == ['-regard-warnings', '-format']
                and args[3] == '--'):
            fixture = owned(args[4])
            if fixture.stat().st_size > 1048576:
                raise ValueError('web/email output exceeds test bound')
            return subprocess.run(real_inspection_command([*args]), timeout=20,
                                  env=dict(os.environ, PATH=os.defpath)).returncode
        if (len(args) == 4 and args[0] == '-ping' and args[1] == '-format'
                and args[3] == '-'):
            payload = sys.stdin.buffer.read(1048577)
        elif args == ["-regard-warnings", "+ping", "-format", r"%m %w %h\n", "-"]:
            payload = sys.stdin.buffer.read(1048577)
        elif (len(args) == 4 and args[0] == '-regard-warnings'
              and args[1] == '-format' and args[3] == '-'):
            payload = sys.stdin.buffer.read(1048577)
        elif (len(args) == 4 and args[0] == '-ping'
              and args[1] == '-format'
              and re.fullmatch(r"(?:(?:JPEG|PNG|WEBP|TIFF|GIF|BMP|PPM|JP2):fd:0|-)", args[3])):
            payload = sys.stdin.buffer.read(1048577)
        else:
            raise ValueError('unsupported web/email identify command')
        if len(payload) > 1048576:
            raise ValueError('web/email fixture exceeds test bound')
        return subprocess.run(real_inspection_command([*args]), input=payload, timeout=20,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if (tool == 'exiftool' and len(args) == 4
            and args[0] == '-overwrite_original'
            and args[1].startswith('-ICC_Profile<=')
            and args[2] == '--'):
        profile = Path(args[1].split('<=', 1)[1])
        output = owned(args[3])

        if (not profile.is_relative_to(Path('/usr/share/color/icc'))
                or not profile.is_file() or profile.is_symlink()
                or profile.stat().st_size > 8388608
                or not output.is_file() or output.is_symlink()
                or not output.parent.name.startswith('.kimng-stage.')
                or output.suffix.lower() != '.png'
                or output.stat().st_size > 1048576):
            raise ValueError('web/email ICC write exceeds test bounds')

        return subprocess.run(
            [shutil.which('exiftool', path=os.defpath), *args],
            timeout=20,
            env=dict(os.environ, PATH=os.defpath),
        ).returncode

    if tool == 'exiftool' and args[:2] == ['-b', '-ICC_Profile'] and len(args) == 4 and args[2] == '--':
        source = owned(args[3])
        if source.stat().st_size > 1048576:
            raise ValueError('web/email source exceeds test bound')
        return subprocess.run([shutil.which('exiftool', path=os.defpath), *args], timeout=15,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if (len(args) == 2 and args[1] == 'null:'):
        input_path = owned(args[0])
        if input_path.stat().st_size > 1048576 or not any(p.name.startswith('.kimng-stage.') for p in input_path.parents):
            raise ValueError('web/email decode check requires an owned stage file')
        return subprocess.run(
            [tools['magick'], *args], timeout=15,
            env=dict(os.environ, PATH=os.defpath),
        ).returncode
    reads_stdin = bool(
        args and re.fullmatch(r"(?:(?:JPEG|PNG|WEBP|TIFF|GIF|BMP|PPM|JP2):fd:0|-)", args[0])
    )
    if not args or len(args) < 4:
        raise ValueError('web/email production must read one image from stdin')
    if not reads_stdin:
        input_path = owned(args[0])
        if input_path.stat().st_size > 1048576 or not any(p.name.startswith('.kimng-stage.') for p in input_path.parents):
            raise ValueError('web/email production must read one image from stdin')
    allowed = {'-auto-orient', '-strip', '+repage'}
    index = 1
    while index < len(args) - 1:
        if args[index] in allowed:
            index += 1
        elif args[index] == '-resize' and index + 1 < len(args) - 1:
            index += 2
        elif args[index] == '-background' and index + 1 < len(args) - 1:
            index += 2
        elif args[index] == '-alpha' and index + 1 < len(args) - 1 and args[index + 1] in ('remove', 'off', 'on', 'opaque', 'extract'):
            index += 2
        elif args[index] == '-depth' and index + 1 < len(args) - 1 and args[index + 1] in ('8', '16'):
            index += 2
        elif args[index:index + 4] == ["-format", r"%w %h\n", "-write", "info:"]:
            index += 4
        elif args[index] == '-quality' and index + 1 < len(args) - 1:
            index += 2
        elif args[index] == '-interlace' and index + 1 < len(args) - 1 and args[index + 1] in ('Plane', 'None'):
            index += 2
        elif args[index] == '-define' and index + 1 < len(args) - 1 and args[index + 1] in ('jpeg:optimize-coding=true', 'png:compression-level=0'):
            index += 2
        elif args[index] == '-profile' and index + 1 < len(args) - 1:
            profile = Path(args[index + 1])
            if not profile.is_relative_to(Path('/usr/share/color/icc')):
                profile = owned(profile)
            if not profile.is_file() or profile.is_symlink():
                raise ValueError('web/email profile is not a trusted installed resource')
            if profile.stat().st_size > 8388608:
                raise ValueError('web/email profile exceeds test bound')
            index += 2
        else:
            break
    if index != len(args) - 1 or ':' not in args[-1]:
        raise ValueError('unsupported web/email ImageMagick command')
    output = owned(args[-1].split(':', 1)[1])
    if output.exists() or output.is_symlink():
        raise ValueError('web/email producer requires a new owned stage')
    if reads_stdin:
        payload = sys.stdin.buffer.read(1048577)
        if len(payload) > 1048576 or not payload.startswith((b'P6\n', b'P3\n', b'\xff\xd8\xff',
                                                              b'\x89PNG\r\n\x1a\n', b'GIF87a', b'GIF89a', b'II*\x00', b'MM\x00*', b'RIFF')):
            raise ValueError('web/email producer requires a small synthetic image fixture')
    else:
        payload = None
    if not (any(p.name.startswith('.kimng-stage.') for p in output.parents) or
            output.parent.resolve().is_relative_to((CONTROL / 'tmp').resolve())):
        raise ValueError('web/email output must be in a private or destination-local stage')
    return subprocess.run([executable, *args], input=payload, timeout=30,
                          env=dict(os.environ, PATH=os.defpath)).returncode


def real_conversion(executable, args):
    """Exercise bounded, owned fixtures through production Convert transport."""
    import fcntl
    import stat

    formats = {
        "ppm", "png", "jpg", "jpeg", "jpe", "jfif",
        "gif", "gif87", "bmp", "dib", "bmp2", "bmp3",
        "tif", "tiff", "tiff64", "webp", "avif",
        "heic", "heif", "pnm", "pam", "pgm", "pbm",
        "png00", "png8", "png24", "png32", "png48",
        "png64", "pdf", "miff", "ico", "cur",
        "apng", "jp2", "j2k", "jpc", "jxl",
        "tga", "icb", "vda", "vst",
    }

    coders = {
        value.upper() for value in formats
    } | {
        "JPEG", "TIFF", "HEIC", "JP2",
        "CR2", "CR3", "DNG", "NEF", "NRW",
        "ORF", "PEF", "RAF", "RW2", "ARW",
    }

    environment = dict(
        os.environ,
        PATH=os.defpath,
        MAGICK_THREAD_LIMIT="1",
    )

    if not args:
        raise ValueError("Missing conversion arguments")

    def validate_stream():
        descriptor = sys.stdin.fileno()
        info = os.fstat(descriptor)

        if not stat.S_ISREG(info.st_mode):
            raise ValueError(
                "Conversion requires a regular fixture descriptor"
            )

        if info.st_size > 8 * 1024 * 1024:
            raise ValueError(
                "Conversion fixture exceeds test bound"
            )

        if not (
            fcntl.fcntl(descriptor, fcntl.F_GETFL)
            & os.O_NOATIME
        ):
            raise ValueError(
                "Conversion fixture is not protected by O_NOATIME"
            )

        source = owned(
            os.readlink("/proc/self/fd/0")
        )

        actual = source.stat()

        if (actual.st_dev, actual.st_ino) != (
            info.st_dev, info.st_ino
        ):
            raise ValueError(
                "Conversion fixture identity mismatch"
            )

        return source

    def stream_operand(value):
        return (
            value == "-"
            or (
                value.endswith(":-")
                and value[:-2].upper() in coders
            )
        )

    if args[0] == "identify":
        source_operand = args[-1]

        if not stream_operand(source_operand):
            raise ValueError(
                "Unsupported conversion inspection input"
            )

        validate_stream()

        options = list(args[1:-1])

        if "-format" not in options:
            raise ValueError(
                "Conversion inspection requires a format projection"
            )

        index = options.index("-format")
        projection = options[index + 1]

        permitted_projections = {
            "%m|%w|%h",
            "%m|%w|%h|%n|%[orientation]",
            "%m|%w|%h|%[orientation]",
            "%m %w %h",
            "%m %w %h %n",
            "%m %wx%h",
            "%m",
            "%z|%[channels]",
            "%z|%[channels]|%[colorspace]",
            "%[colorspace]",
            "%T",
        }

        normalized = projection.rstrip().removesuffix(
            chr(92) + "n"
        ).rstrip()

        if normalized not in permitted_projections:
            raise ValueError(
                "Unsupported conversion inspection projection: "
                + repr(projection)
            )

        remaining = (
            options[:index] + options[index + 2:]
        )

        if any(
            option not in (
                "-regard-warnings", "-ping", "+ping"
            )
            for option in remaining
        ):
            raise ValueError(
                "Unsupported conversion inspection options"
            )

        return subprocess.run(
            [executable, *args],
            stdin=sys.stdin.buffer,
            timeout=30,
            env=environment,
        ).returncode

    if stream_operand(args[0]):
        source = validate_stream()
        options = args[1:-1]
        stdin = sys.stdin.buffer

    elif args[0] == "--" and len(args) >= 3:
        source = owned(args[1])
        options = args[2:-1]
        stdin = None

    else:
        raise ValueError(
            "Conversion requires an approved input operand"
        )

    output = args[-1]

    if ":" in output:
        coder, name = output.split(":", 1)

        if coder.upper() not in coders:
            raise ValueError(
                "Unsupported conversion output coder"
            )
    else:
        name = output

    destination = owned(name)

    if destination.suffix.lower().lstrip(".") not in formats:
        raise ValueError(
            "Unsupported conversion output extension"
        )

    if any(
        character in str(destination)
        for character in "[]%@:*?" + chr(92)
    ):
        raise ValueError(
            "Conversion requires a plain owned output path"
        )

    if (
        source.stat().st_size > 8 * 1024 * 1024
        or source == destination
        or destination.exists()
        or destination.is_symlink()
    ):
        raise ValueError(
            "Conversion requires tiny input and unused output"
        )

    if not any(
        parent.name.startswith(".kimng-stage.")
        for parent in destination.parents
    ) and not destination.parent.resolve().is_relative_to(
        (CONTROL / "tmp").resolve()
    ):
        raise ValueError(
            "Conversion requires private staging"
        )

    options = list(options)

    while options:
        flag = options.pop(0)

        if flag in (
            "-auto-orient", "+repage"
        ):
            continue

        if not options:
            raise ValueError(
                "Missing conversion option value"
            )

        value = options.pop(0)

        if flag == "-interlace":
            valid = value in ("None", "Plane")

        elif flag == "-quality":
            valid = (
                value.isdecimal()
                and 1 <= int(value) <= 100
            )

        elif flag == "-define":
            valid = value in (
                "jp2:rate=1",
                "jpeg:optimize-coding=true",
                "bmp:format=bmp5",
            )

        elif flag == "-background":
            valid = (
                value.lower() in ("white", "black")
                or (
                    len(value) == 7
                    and value.startswith("#")
                    and all(
                        item in "0123456789abcdefABCDEF"
                        for item in value[1:]
                    )
                )
            )

        elif flag == "-depth":
            valid = value in ("8", "16")

        elif flag == "-type":
            valid = value in (
                "TrueColor",
                "TrueColorAlpha",
                "Grayscale",
                "GrayscaleAlpha",
            )

        elif flag == "-alpha":
            valid = value in (
                "remove", "off", "on"
            )

        elif flag == "-units":
            valid = value == "PixelsPerInch"

        elif flag == "-density":
            valid = value == "72"

        elif flag == "-resize":
            valid = value == "256x256>"

        else:
            valid = False

        if not valid:
            raise ValueError(
                "Conversion option outside test grammar: "
                + repr((flag, value))
            )

    return subprocess.run(
        [executable, *args],
        stdin=stdin,
        timeout=30,
        env=environment,
    ).returncode


def real_compression(executable, args):
    stdin_mode = args[:1] == ["JPEG:-"] and args[1:5] == ["+profile", "!{icc,exif}", "+set", "comment"]
    if stdin_mode:
        options = args[5:-1]
    elif args[:1] == ["--"] and args[2:6] == ["+profile", "!{icc,exif}", "+set", "comment"]:
        options = args[6:-1]
    else:
        raise ValueError("real compression requires approved JPEG options")
    if not options or options[0] != "-interlace" or options[1] not in ("Plane", "None"):
        raise ValueError("real compression requires an explicit supported scan mode")
    options = options[2:]
    quality_seen = False
    optimize_seen = False
    quality_value = None
    while options:
        if options[:1] == ["-quality"] and not quality_seen and len(options) >= 2:
            quality_seen = True
            quality_value = options[1]
            options = options[2:]
        elif options[:2] == ["-define", "jpeg:optimize-coding=true"] and not optimize_seen:
            optimize_seen = True
            options = options[2:]
        else:
            raise ValueError("unsupported compression options")
    if not quality_seen or not str(quality_value).isdigit() or not 1 <= int(quality_value) <= 100:
        raise ValueError("invalid real compression quality")
    destination = owned(args[-1].removeprefix("JPEG:"))
    if destination.exists() or destination.is_symlink():
        raise ValueError("real compression requires bounded input and unused output")
    if stdin_mode:
        if any(c in str(destination) for c in "[]%@:*?\\"):
            raise ValueError("real compression requires plain fixture paths")
        payload = sys.stdin.buffer.read(65537)
        if not payload or len(payload) > 65536:
            raise ValueError("real compression requires bounded input and unused output")
        return subprocess.run([executable, *args], input=payload).returncode
    source = owned(args[1])
    if source.stat().st_size > 65536:
        raise ValueError("real compression requires bounded input and unused output")
    if any(c in str(p) for p in (source, destination) for c in "[]%@:*?\\"):
        raise ValueError("real compression requires plain fixture paths")
    return subprocess.call([executable, *args])


def real_stripmeta(executable, args):
    inspection_prefix = [
        "-j", "-a", "-u", "-G0:1:2:4", "-D", "-struct",
        "-charset", "filename=UTF8",
    ]
    selective_inspection = [
        "-j", "-a", "-G1:4", "-struct",
        "-FileType", "-EXIF:all", "-IPTC:all", "-XMP:all",
        "-Comment", "-ICC_Profile:ProfileDescription",
        "-ICC_Profile:ProfileFileSignature",
        "-Error", "-Warning", "--", "-",
    ]
    full_inspection = inspection_prefix + [
        "-all:all", "-XMP:*", "--", "-",
    ]
    numeric_inspection = inspection_prefix + [
        "-n", "-all:all", "-XMP:*", "--", "-",
    ]
    icc_inspection = [
        "-j", "-a", "-G1:4", "-struct",
        "-b", "-ICC_Profile", "-Error", "-Warning",
        "--", "-",
    ]
    if args in (
        selective_inspection,
        full_inspection,
        numeric_inspection,
        icc_inspection,
    ):
        payload = sys.stdin.buffer.read(8388609)
        if len(payload) > 8388608:
            raise ValueError("stripmeta inspection exceeds bounded input")
        return subprocess.run(
            [executable, *args],
            input=payload,
            timeout=10,
            env=dict(os.environ, PATH=os.defpath),
        ).returncode
    if (len(args) != 9 or args[0:2] != ["-all=", "-tagsfromfile"]
            or args[3:6] != ["-icc_profile", "-Orientation", "-o"]
            or args[7] != "--" or args[2] != args[8]):
        raise ValueError("unsupported metadata stripping operation")
    source, destination = owned(args[2]), owned(args[6])
    if source.stat().st_size > 8388608 or destination.exists() or destination.is_symlink():
        raise ValueError("stripmeta requires bounded input and unused output")
    if any(c in str(p) for p in (source, destination) for c in "[]%@:*?\\"):
        raise ValueError("stripmeta requires plain owned fixture paths")
    return subprocess.run([executable, *args], timeout=10,
                          env=dict(os.environ, PATH=os.defpath)).returncode


def real_resize(executable, args):
    import stat

    if not args:
        raise ValueError("Missing resize arguments")

    explicit = args[0] == "--"

    protected = (
        args[0] in ("-", "fd:0")
        or re.fullmatch(
            r"[A-Za-z0-9]+:(?:fd:0|-)",
            args[0],
        ) is not None
    )

    if not explicit and not protected:
        raise ValueError("Unsupported resize source operand")

    offset = 2 if explicit else 1

    if args[offset:offset + 1] == ["-auto-orient"]:
        offset += 1

    if args[offset:offset + 1] == ["-filter"]:
        if args[offset + 1] not in (
            "Lanczos", "Cubic", "Point"
        ):
            raise ValueError("Unsupported test resize filter")

        offset += 2

    if (
        len(args) != offset + 7
        or args[offset] != "-resize"
        or args[offset + 2:offset + 6] != [
            "-format",
            "%w %h" + chr(92) + "n",
            "-write",
            "info:",
        ]
    ):
        raise ValueError(
            "Unsupported resize arguments: " + repr(args)
        )

    if protected:
        source = owned(os.readlink("/proc/self/fd/0"))
        descriptor = os.fstat(0)
        entry = source.stat()

        if (
            not stat.S_ISREG(descriptor.st_mode)
            or (descriptor.st_dev, descriptor.st_ino)
            != (entry.st_dev, entry.st_ino)
        ):
            raise ValueError("Unsafe protected input descriptor")

        source_size = descriptor.st_size
    else:
        source = owned(args[1])
        source_size = source.stat().st_size

    output = args[-1]

    if ":" in output:
        encoding, output = output.split(":", 1)

        if not encoding.isalnum():
            raise ValueError("Invalid output encoder")

    destination = owned(output)

    if (
        source_size > 8388608
        or destination.exists()
        or destination.is_symlink()
        or not destination.parent.name.startswith(".kimng-stage.")
    ):
        raise ValueError("Unsafe resize fixture or output stage")

    if any(
        c in str(path)
        for path in (source, destination)
        for c in "[]%@:*?\\"
    ):
        raise ValueError("Unsupported owned fixture path")

    limits = [
        "-limit", "width", "16384",
        "-limit", "height", "16384",
        "-limit", "memory", "768MiB",
        "-limit", "map", "0",
        "-limit", "disk", "0",
    ]

    return subprocess.run(
        [executable, *limits, *args],
        timeout=60,
        env=dict(os.environ, PATH=os.defpath),
    ).returncode


def real_transform(executable, args):
    protected = args[:1] in (["-"], ["TGA:-"]) and args[1] in ("-rotate", "-auto-orient", "-flip", "-flop")
    if ((not protected and (args[:1] != ["--"] or args[2] not in ("-rotate", "-auto-orient", "-flip", "-flop")))
            or args[-5:-1] != ["-format", "%w %h\\n", "-write", "info:"]):
        raise ValueError("unsupported real transformation")
    output = args[-1]
    if ":" in output:
        encoding, output = output.split(":", 1)
        if not encoding.isalnum():
            raise ValueError("invalid transformation encoder")
    source = owned(os.readlink('/proc/self/fd/0')) if protected else owned(args[1])
    destination = owned(output)
    if (source.stat().st_size > 65536 or destination.exists() or destination.is_symlink()
            or not destination.parent.name.startswith('.kimng-stage.')):
        raise ValueError("transformation requires small source and unused private stage")
    return subprocess.run([executable, *args], timeout=15,
                          env=dict(os.environ, PATH=os.defpath)).returncode


def real_video_tool(tools, tool, args, plan):
    executable = tools[tool]

    def video_input(value):
        if value not in ("fd:", "pipe:0"):
            return owned(value)

        import fcntl
        import stat

        descriptor = sys.stdin.fileno()
        info = os.fstat(descriptor)

        if not stat.S_ISREG(info.st_mode):
            raise ValueError(
                "Protected video input must be a regular file"
            )

        if not (
            hasattr(os, "O_NOATIME")
            and fcntl.fcntl(descriptor, fcntl.F_GETFL)
                & os.O_NOATIME
        ):
            raise ValueError(
                "Protected video input requires O_NOATIME"
            )

        fixture = owned(os.readlink("/proc/self/fd/0"))

        if (
            not fixture.is_file()
            or not os.path.samestat(info, fixture.stat())
        ):
            raise ValueError(
                "Protected video descriptor identity mismatch"
            )

        if info.st_size > 2 * 1024 * 1024:
            raise ValueError(
                "Protected video fixture exceeds test bound"
            )

        return fixture
    if tool == "ffmpeg" and args == ["-hide_banner", "-encoders"]:
        return subprocess.run([executable, *args], timeout=10,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if (
        tool == "ffmpeg"
        and len(args) == 3
        and args[:2] == ["-hide_banner", "-h"]
        and args[2] in {
            "encoder=libx264",
            "encoder=libx265",
            "encoder=libsvtav1",
            "encoder=libaom-av1",
        }
    ):
        return subprocess.run(
            [executable, *args],
            timeout=10,
            env=dict(os.environ, PATH=os.defpath),
        ).returncode

    if tool == "ffmpeg" and plan.get("video_fail_encoding"):
        if "-progress" in args:
            progress_path = Path(
                args[args.index("-progress") + 1]
            )
            progress_fd = os.open(
                progress_path, os.O_WRONLY
            )
            os.write(
                progress_fd,
                b"out_time_ms=100000\nprogress=continue\n",
            )
            os.close(progress_fd)

        return 19
    if tool == "ffmpeg" and plan.get("video_fail_before_progress"):
        return 19
    if (
        tool == "ffmpeg"
        and args[:10] == [
            "-hide_banner", "-v", "error", "-nostdin",
            "-n", "-f", "gif", "-i", "pipe:0",
            "-map",
        ]
        and args[10:20] == [
            "0:v:0", "-an", "-sn", "-dn",
            "-fps_mode", "passthrough",
            "-c:v", "apng", "-plays",
            args[19],
        ]
        and len(args) == 25
        and args[20] == "-final_delay"
        and args[22:24] == ["-f", "apng"]
    ):
        source = video_input("pipe:0")
        destination = owned(args[-1])

        if (
            not args[19].isdigit()
            or not 0 <= int(args[19]) <= 65535
        ):
            raise ValueError("Invalid APNG loop count")

        delay = float(args[21])

        if not 0 <= delay <= 3600:
            raise ValueError("Invalid APNG final delay")

        if (
            not any(
                parent.name.startswith(".kimng-stage.")
                for parent in destination.parents
            )
            or destination.suffix != ".apng"
            or destination.exists()
            or destination.is_symlink()
        ):
            raise ValueError("APNG requires a fresh private stage")

        return subprocess.run(
            [executable, *args],
            stdin=sys.stdin.buffer,
            timeout=30,
            env=dict(os.environ, PATH=os.defpath),
        ).returncode

    if tool == "ffprobe":
        if "-i" not in args:
            raise ValueError("real ffprobe requires an explicit input")
        source = video_input(args[args.index("-i") + 1])
        if source.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("video fixture exceeds test bound")
        result = subprocess.run([executable, *args], timeout=10,
                                env=dict(os.environ, PATH=os.defpath), capture_output=True)
        if (
            plan.get("video_force_output_format")
            and source.parent.name.startswith(".kimng-stage.")
            and "json" in args
            and result.returncode == 0
        ):
            import json as structured_json
            data = structured_json.loads(result.stdout)
            data.setdefault("format", {})["format_name"] = (
                plan["video_force_output_format"]
            )
            result.stdout = structured_json.dumps(data).encode("utf-8")

        if (plan.get("video_force_output_format") and
                source.parent.name.startswith(".kimng-stage.") and
                any(value.startswith("format=format_name") for value in args)):
            result.stdout = result.stdout.replace(
                b"format_name=mov,mp4,m4a,3gp,3g2,mj2",
                plan["video_force_output_format"].encode("ascii"),
            )
        if (plan.get("video_force_input_dimensions") and
                not source.parent.name.startswith(".kimng-stage.") and
                "stream=codec_type,codec_name,width,height,duration,nb_frames" in args):
            dimensions = plan["video_force_input_dimensions"]
            result.stdout = result.stdout.replace(b"width=96", f"width={dimensions['width']}".encode())
            result.stdout = result.stdout.replace(b"height=64", f"height={dimensions['height']}".encode())
        if (
            plan.get("video_force_input_dimensions")
            and not source.parent.name.startswith(".kimng-stage.")
            and "json" in args
        ):
            import json

            data = json.loads(result.stdout)

            dimensions = plan["video_force_input_dimensions"]

            for stream in data.get("streams", []):
                if "width" in stream and "height" in stream:
                    stream.update(dimensions)

            result.stdout = json.dumps(data).encode("utf-8")

        if plan.get("video_interrupt_on_probe_output") and source.parent.name.startswith(".kimng-stage."):
            (CONTROL / "progress-state").write_text(plan["video_interrupt_on_probe_output"])
        sys.stdout.buffer.write(result.stdout)
        sys.stderr.buffer.write(result.stderr)
        return result.returncode
    else:
        decoding_validation = args[-3:] == ["-f", "null", "-"]
        protected_frame = (
            args.count("-i") == 1
            and args[args.index("-i") + 1] == "fd:"
            and "-frames:v" in args
            and args[args.index("-frames:v") + 1] == "1"
        )

        pipe_frame = (
            protected_frame
            and args[-5:] == [
                "-f", "image2pipe", "-vcodec", "png", "pipe:1"
            ]
        )

        staged_frame = (
            protected_frame
            and args[-3:-1] == ["-f", "image2"]
            and "-n" in args
        )

        protected_audio = (
            args.count("-i") == 1
            and args[args.index("-i") + 1] == "fd:"
            and "-n" in args
            and (
                (
                    "-c:a" in args
                    and "0:a:0" in args
                )
                or (
                    "-c" in args
                    and args[args.index("-c") + 1] == "copy"
                    and "-0:a" in args
                )
            )
        )

        protected_gif = (
            args.count("-i") == 1
            and args[args.index("-i") + 1] == "fd:"
            and args[-3:-1] == ["-f", "gif"]
            and "-n" in args
            and "-vf" in args
            and "-loop" in args
            and "-t" in args
        )

        if (
            "-nostdin" not in args
            or (
                "-progress" not in args
                and not decoding_validation
                and not pipe_frame
                and not staged_frame
                and not protected_audio
                and not protected_gif
            )
        ):
            raise ValueError(
                "Unsupported or unmonitored FFmpeg operation"
            )

        input_paths = [
            video_input(args[index + 1])
            for index, value in enumerate(args[:-1])
            if value == "-i"
        ]
        if not input_paths or any(path.stat().st_size > 2 * 1024 * 1024 for path in input_paths):
            raise ValueError("real ffmpeg requires bounded test-owned inputs")
        if decoding_validation or pipe_frame:
            output = None
        else:
            if "-n" not in args:
                raise ValueError("real ffmpeg output must refuse replacement")
            output = owned(args[-1])
            if output.exists() or output.is_symlink() or not output.parent.name.startswith(".kimng-stage."):
                raise ValueError("real ffmpeg requires a new destination-local stage")
        if plan.get("video_create_collision") and output is not None:
            source = input_paths[0]
            target = source.with_name(source.stem + "-transcoded." + output.suffix.lstrip("."))
            target = owned(target)
            target.write_bytes(b"created during transcode; preserve me")
        if plan.get("video_hold_process"):
            child = subprocess.Popen(["/bin/sleep", "20"])
            (CONTROL / "video-child.pid").write_text(str(child.pid))
            if plan.get("video_interrupt_during_encode"):
                (CONTROL / "progress-state").write_text(plan["video_interrupt_during_encode"])
            progress_fd = None

            if "-progress" in args:
                progress_path = Path(
                    args[args.index("-progress") + 1]
                )
                progress_fd = os.open(
                    progress_path, os.O_WRONLY
                )
                os.write(
                    progress_fd,
                    b"out_time_ms=100000\nprogress=continue\n",
                )

            def stop_child(_signum, _frame):
                child.terminate()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                if progress_fd is not None:
                    os.close(progress_fd)
                raise SystemExit(143)

            signal.signal(signal.SIGTERM, stop_child)
            os.write(1, b"out_time_ms=100000\nprogress=continue\n")
            while True:
                time.sleep(1)
    command = list(args)
    if tool == "ffmpeg" and plan.get("video_limit_output_duration") and output is not None:
        command[-1:-1] = ["-t", plan["video_limit_output_duration"]]
    result = subprocess.run([executable, *command], timeout=15,
                            env=dict(os.environ, PATH=os.defpath))
    if tool == "ffmpeg" and plan.get("video_interrupt_after_encode") and output is not None:
        (CONTROL / "progress-state").write_text(plan["video_interrupt_after_encode"])
    return result.returncode


def filesystem(tool, args):
    # Only forms used by the recovered dispatcher; reject unknown options.
    if tool == "touch" and args[:1] in (["-m"], ["-a"]) and len(args) == 5 and args[1] == "-d" and args[3] == "--":
        owned(args[4])
        return subprocess.run([shutil.which("touch", path=os.defpath), *args], timeout=10,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    if tool == "touch" and args[:1] == ["-m"] and len(args) == 5 and args[1] == "-r" and args[3] == "--":
        owned(args[2]); owned(args[4])
        return subprocess.run([shutil.which("touch", path=os.defpath), *args], timeout=10,
                              env=dict(os.environ, PATH=os.defpath)).returncode
    allowed = {"mkdir": {"-p", "--"}, "mkfifo": {"--"}, "rm": {"-f", "-rf", "--"},
               "cp": {"-f", "-p", "--preserve=mode,ownership,timestamps,xattr", "--preserve=mode,timestamps", "--"}, "mv": {"-f", "-fT", "-T", "--no-clobber", "--no-copy", "--"},
               "ln": {"-T", "--"},
               "touch": {"-r", "--"}, "chmod": set()}
    values = []
    for value in args:
        if value.startswith("--reference=") and tool == "chmod":
            values.append(value.split("=", 1)[1])
        elif value in allowed[tool]:
            continue
        elif value.startswith("-"):
            raise ValueError("unsupported filesystem option: " + value)
        else:
            values.append(value)
    paths = [owned(value) for value in values]
    if tool == "mkdir":
        for path in paths:
            path.mkdir(parents="-p" in args, exist_ok="-p" in args)
    elif tool == "mkfifo":
        for path in paths:
            os.mkfifo(path)
    elif tool == "rm":
        for path in paths:
            if path.is_symlink():
                path.unlink()
            elif path.is_dir():
                if "-rf" not in args:
                    raise ValueError("recursive rm not requested")
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok="-f" in args or "-rf" in args)
    elif tool == "ln":
        if len(paths) != 2 or args[:2] != ["-T", "--"]:
            raise ValueError("unsupported link invocation")
        os.link(*paths, follow_symlinks=False)
    elif tool in ("cp", "mv"):
        if tool == 'mv' and args[:3] == ['--no-clobber', '-T', '--'] and len(args) == 5:
            source, destination = map(owned, args[3:])
            executable = shutil.which('mv', path=os.defpath)
            if not executable:
                raise ValueError('installed mv unavailable')
            return_code = subprocess.run([executable, *args], timeout=10).returncode
            if return_code != 0:
                raise ValueError('directory publication refused')
            return
        if len(paths) != 2 or paths[1].is_dir():
            raise ValueError("only explicit single-file destinations are supported")
        if tool == "cp":
            (shutil.copy2 if '-p' in args or any(value.startswith('--preserve=') for value in args) else shutil.copyfile)(*paths)
        elif "--no-copy" in args:
            os.rename(*paths)
        else:
            shutil.move(*paths)
    elif tool == "touch":
        if "-r" in args:
            reference, destination = paths
            destination.touch(exist_ok=True)
            attributes = reference.stat()
            os.utime(destination, ns=(attributes.st_atime_ns, attributes.st_mtime_ns))
        else:
            for path in paths:
                path.touch()
    elif tool == "chmod":
        reference, destination = paths
        destination.chmod(reference.stat().st_mode & 0o7777)


if __name__ == "__main__":
    try:
        status = main()
    except (ValueError, OSError, IndexError) as error:
        print("KIM test adapter: " + str(error), file=sys.stderr)
        status = 97
        EFFECTS["error"] = str(error)
    with (CONTROL / "events.jsonl").open("a") as stream:
        stream.write(json.dumps({"tool": Path(sys.argv[0]).name,
                                 "argv": sys.argv[1:], "status": status,
                                 **EFFECTS}) + "\n")
    raise SystemExit(status)
