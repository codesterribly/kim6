"""Protected native GIMP XCF composite preparation.

This module does not admit XCF into processing workflows by itself.
Consumers must qualify rendering and disclose native document flattening.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import tempfile

import kim_process as process


XCFError = process.ProcessError

WARNING = (
    "The XCF document will be rendered as a raster composite. "
    "Editable layers, masks, text and other native document "
    "structures will not be retained in the derivative."
)

MAX_FILE_BYTES = 512 * 1024**2
MAX_PIXELS = 64_000_000
MAX_EDGE = 16000
MAX_RENDER_BYTES = 512 * 1024**2

# Initially restrict admission to the version actually observed
# on the development system. Additional versions require qualification.
SUPPORTED_VERSIONS = {11}


def is_xcf_header(data):
    return data.startswith(b"gimp xcf ")


def parse_header(data):
    if not is_xcf_header(data):
        return None

    if len(data) < 30:
        raise XCFError("Truncated XCF header")

    match = re.fullmatch(rb"v([0-9]{3})\x00", data[9:14])

    if match is None:
        raise XCFError("Unqualified XCF version")

    version = int(match.group(1))

    if version not in SUPPORTED_VERSIONS:
        raise XCFError(
            f"XCF version {version} requires qualification"
        )

    width, height, base_type, precision = struct.unpack(
        ">IIII", data[14:30]
    )

    if (
        not width or not height
        or width > MAX_EDGE
        or height > MAX_EDGE
        or width * height > MAX_PIXELS
    ):
        raise XCFError("XCF canvas exceeds the qualified resource limits")

    # The initial qualified representation is 8-bit nonlinear RGB.
    # Do not silently quantize unsupported higher-precision documents.
    if base_type != 0 or precision != 150:
        raise XCFError(
            "XCF color model or precision requires qualification"
        )

    return width, height, version, precision


def identity(info):
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_nlink,
        info.st_uid,
        info.st_gid,
        info.st_size,
        info.st_atime_ns,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def inspect(path):
    fd = process.open_inspection_fd(path)

    try:
        before = identity(os.fstat(fd))
        document = parse_header(os.pread(fd, 30, 0))

        if document is None:
            return None

        if before[6] > MAX_FILE_BYTES:
            raise XCFError("XCF exceeds the qualified input size limit")

        if (
            identity(os.fstat(fd)) != before
            or identity(os.lstat(path)) != before
        ):
            raise XCFError("XCF changed during inspection")

        return document

    finally:
        os.close(fd)


# A constant batch program. Source filenames are supplied through
# the private process environment, never interpolated into Python code.
_RENDER_PROGRAM = r'''
import json
import os
import gi

gi.require_version("Gimp", "3.0")

from gi.repository import Gimp, Gio

source = os.environ["KIMNG_XCF_SOURCE"]
target = os.environ["KIMNG_XCF_OUTPUT"]

image = Gimp.file_load(
    Gimp.RunMode.NONINTERACTIVE,
    Gio.File.new_for_path(source),
)

if image is None:
    raise RuntimeError("GIMP could not load the XCF document")

try:
    procedure = Gimp.get_pdb().lookup_procedure("file-png-export")

    if procedure is None:
        raise RuntimeError("GIMP PNG export is unavailable")

    config = procedure.create_config()

    config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
    config.set_property("image", image)
    config.set_property("file", Gio.File.new_for_path(target))

    for name in (
        "include-color-profile",
        "include-exif",
        "include-iptc",
        "include-xmp",
    ):
        config.set_property(name, True)

    result = procedure.run(config)

    if result.index(0) != Gimp.PDBStatusType.SUCCESS:
        raise RuntimeError("GIMP composite export failed")

    print("KIMNG_XCF_RESULT=" + json.dumps({
        "width": image.get_width(),
        "height": image.get_height(),
        "precision": int(image.get_precision()),
        "base_type": int(image.get_base_type()),
        "layers": len(image.get_layers()),
    }))

finally:
    image.delete()
'''


def _png_header(path):
    with path.open("rb") as stream:
        header = stream.read(29)

    if (
        len(header) != 29
        or header[:8] != b"\x89PNG\r\n\x1a\n"
        or header[12:16] != b"IHDR"
    ):
        raise XCFError("GIMP did not produce a valid PNG header")

    return struct.unpack(">IIBBBBB", header[16:29])


def normalize(path, directory):
    """Return a verified private PNG composite for a qualified XCF.

    Original documents are never supplied by filename to GIMP.
    """

    source = Path(path)
    directory = Path(directory)

    if not directory.is_dir():
        raise XCFError("XCF staging directory is unavailable")

    gimp = shutil.which("gimp")

    if gimp is None:
        raise XCFError("Native GIMP rendering is unavailable")

    fd = process.open_inspection_fd(source)

    try:
        before = identity(os.fstat(fd))

        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise XCFError("XCF source is not a regular file")

        document = parse_header(os.pread(fd, 30, 0))

        if document is None:
            raise XCFError("Input does not contain an XCF signature")

        if before[6] > MAX_FILE_BYTES:
            raise XCFError("XCF exceeds the qualified input size limit")

        width, height, version, precision = document

        with tempfile.TemporaryDirectory(
            prefix=".xcf-render-", dir=directory
        ) as temporary:

            workspace = Path(temporary)
            copied = workspace / "source.xcf"
            output = workspace / "composite.png"

            # Copy from the already protected descriptor.
            digest = hashlib.sha256()

            os.lseek(fd, 0, os.SEEK_SET)

            with copied.open("xb") as stream:
                while True:
                    chunk = os.read(fd, 1024 * 1024)

                    if not chunk:
                        break

                    digest.update(chunk)
                    stream.write(chunk)

            if identity(os.fstat(fd)) != before:
                raise XCFError("XCF changed during protected staging")

            for name in ("config", "cache", "data", "tmp"):
                (workspace / name).mkdir(mode=0o700)

            env = os.environ.copy()

            env.update({
                "XDG_CONFIG_HOME": str(workspace / "config"),
                "XDG_CACHE_HOME": str(workspace / "cache"),
                "XDG_DATA_HOME": str(workspace / "data"),
                "TMPDIR": str(workspace / "tmp"),
                "KIMNG_XCF_SOURCE": str(copied),
                "KIMNG_XCF_OUTPUT": str(output),
                "GEGL_THREADS": "2",
            })

            process.stage("Rendering XCF document")

            result = process.run_process(
                [
                    gimp,
                    "--new-instance",
                    "--no-interface",
                    "--console-messages",
                    "--batch-interpreter=python-fu-eval",
                    "--batch=" + _RENDER_PROGRAM,
                    "--quit",
                ],
                env=env,
                timeout=120,
            )

            diagnostics = result.stderr.decode(
                "utf-8", errors="replace"
            )

            if result.returncode:
                raise XCFError(
                    "Native XCF rendering failed: "
                    + diagnostics[-2000:]
                )

            records = [
                line.removeprefix("KIMNG_XCF_RESULT=")
                for line in result.stdout.decode(
                    "utf-8", errors="replace"
                ).splitlines()
                if line.startswith("KIMNG_XCF_RESULT=")
            ]

            if len(records) != 1:
                raise XCFError(
                    "Native renderer did not confirm composite completion"
                )

            observed = json.loads(records[0])

            if (
                observed["width"] != width
                or observed["height"] != height
                or observed["precision"] != precision
                or observed["base_type"] != 0
            ):
                raise XCFError(
                    "Native XCF rendering changed document properties"
                )

            if (
                not output.is_file()
                or output.stat().st_size > MAX_RENDER_BYTES
            ):
                raise XCFError("XCF composite exceeds qualified limits")

            png = _png_header(output)

            if (
                png[:2] != (width, height)
                or png[2] != 8
                or png[3] not in (2, 6)
            ):
                raise XCFError(
                    "XCF composite geometry, precision or channels differ"
                )

            # Verify complete raster decoding, rather than trusting IHDR.
            from kim_image_encoding import inspect_image_source
            from kim_process import source_token

            decoded = inspect_image_source(
                output,
                source_token(output.lstat()),
                fields="%w|%h|%z\n",
                full_decode=True,
                regard_warnings=True,
                timeout=120,
            )

            expected = f"{width}|{height}|8"

            if (
                decoded.returncode
                or decoded.stderr
                or decoded.stdout.decode().strip() != expected
            ):
                raise XCFError("XCF composite failed full raster validation")

            if (
                identity(os.fstat(fd)) != before
                or identity(os.lstat(source)) != before
            ):
                raise XCFError("XCF changed during native rendering")

            # Exclusive private output allocation. No original replacement.
            output_fd, name = tempfile.mkstemp(
                prefix="xcf-composite-",
                suffix=".png",
                dir=directory,
            )

            os.close(output_fd)
            target = Path(name)

            try:
                os.replace(output, target)
            except BaseException:
                target.unlink(missing_ok=True)
                raise

            # Preserve diagnostic visibility during initial qualification.
            if diagnostics.strip():
                process.add_warning(
                    "GIMP reported XCF rendering diagnostics: "
                    + diagnostics[-2000:]
                )

            process.add_warning(WARNING)

            return str(target)

    finally:
        os.close(fd)
