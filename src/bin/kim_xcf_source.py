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
import subprocess
from functools import lru_cache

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

PRECISION_BITS = {
    100: 8, 150: 8, 175: 8,
    200: 16, 250: 16, 275: 16,
    300: 32, 350: 32, 375: 32,
    500: 16, 550: 16, 575: 16,
    600: 32, 650: 32, 675: 32,
    700: 64, 750: 64, 775: 64,
}
FLOAT_PRECISIONS = frozenset((500, 550, 575, 600, 650, 675, 700, 750, 775))

def raster_depth(precision):
    return 8 if PRECISION_BITS[precision] == 8 else 16

def precision_warning(precision):
    bits = PRECISION_BITS[precision]
    if precision in FLOAT_PRECISIONS:
        return (
            f"XCF uses {bits}-bit floating-point samples. The raster is rendered "
            "to 16-bit integer; values outside 0 to 1 may be clipped and "
            "precision may be lost. The original remains unchanged."
        )
    if bits > 16:
        return (
            f"XCF uses {bits}-bit integer samples. The raster is rendered "
            "to 16-bit integer and may lose precision. The original remains unchanged."
        )
    return None


@lru_cache(maxsize=1)
def gimp_executable():
    """Find an installed GIMP 3 executable once per process."""
    for name in ("gimp-console", "gimp"):
        executable = shutil.which(name)
        if not executable:
            continue
        try:
            result = subprocess.run(
                [executable, "--version"], capture_output=True,
                text=True, timeout=10, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0 and re.search(r"\bversion 3\.", result.stdout):
            return executable
    return None


def is_xcf_header(data):
    return data.startswith(b"gimp xcf ")


def parse_header(data):
    if not is_xcf_header(data):
        return None

    if len(data) < 26:
        raise XCFError("Truncated XCF header")

    tag = data[9:14]
    if tag == b"file\x00":
        version = 0
    else:
        match = re.fullmatch(rb"v([0-9]{3})\x00", tag)
        if match is None:
            raise XCFError("Invalid XCF version header")
        version = int(match.group(1))

    width, height, base_type = struct.unpack(">III", data[14:26])

    # XCF 0 through 3 have implicit 8-bit nonlinear precision.
    if version <= 3:
        precision = 150
    else:
        if len(data) < 30:
            raise XCFError("Truncated XCF precision header")
        precision, = struct.unpack(">I", data[26:30])
        # XCF 4 used 0 for 8-bit nonlinear precision.
        if version == 4 and precision == 0:
            precision = 150

    if (
        not width or not height
        or width > MAX_EDGE
        or height > MAX_EDGE
        or width * height > MAX_PIXELS
    ):
        raise XCFError("XCF canvas exceeds the qualified resource limits")

    # Preserve the existing raster precision contract.
    # GIMP determines whether the actual document version is readable.
    if (base_type not in (0, 1, 2) or precision not in PRECISION_BITS
        or (base_type == 2 and precision != 150)):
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
    original_base = int(image.get_base_type())
    original_precision = int(image.get_precision())
    if original_base not in (0, 1, 2) or original_precision != int(os.environ["KIMNG_XCF_PRECISION"]):
        raise RuntimeError("Unsupported XCF color model or precision")
    if original_base != 0 and not image.convert_rgb():
        raise RuntimeError("GIMP could not convert the XCF to RGB")
    if int(image.get_base_type()) != 0 or int(image.get_precision()) != original_precision:
        raise RuntimeError("GIMP changed XCF precision during RGB conversion")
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
    ):
        config.set_property(name, True)

    # XCF XMP can trigger ImageMagick XML parsing warnings.
    # Keep it out of the intermediate raster. The source retains it.
    config.set_property("include-xmp", False)

    # Temporary lossless raster. Avoid expensive PNG compression.
    config.set_property("compression", 0)

    result = procedure.run(config)

    if result.index(0) != Gimp.PDBStatusType.SUCCESS:
        raise RuntimeError("GIMP composite export failed")

    print("KIMNG_XCF_RESULT=" + json.dumps({
        "width": image.get_width(),
        "height": image.get_height(),
        "precision": original_precision,
        "base_type": original_base,
        "layers": len(image.get_layers()),
    }))

finally:
    image.delete()
'''


# Float output shares the native loader and protected staging with PNG.
_FLOAT_RENDER_PROGRAM = _RENDER_PROGRAM.split(
    '    procedure = Gimp.get_pdb().lookup_procedure("file-png-export")', 1
)[0] + '\n    import sys\n    from array import array\n    gi.require_version("Gegl", "0.4")\n    from gi.repository import Gegl\n\n    layer = image.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)\n    if layer is None:\n        raise RuntimeError("GIMP could not merge the visible layers")\n\n    profile = Gimp.ColorProfile.new_rgb_srgb_linear()\n    current = image.get_effective_color_profile()\n    if not current.is_equal(profile) and not image.convert_color_profile(\n        profile, Gimp.ColorRenderingIntent.RELATIVE_COLORIMETRIC, False\n    ):\n        raise RuntimeError("GIMP could not convert to linear sRGB")\n\n    if int(image.get_precision()) != original_precision:\n        raise RuntimeError("GIMP changed floating-point precision")\n\n    width, height = image.get_width(), image.get_height()\n    ok, x, y = layer.get_offsets()\n    if not ok or (x, y, layer.get_width(), layer.get_height()) != (0, 0, width, height):\n        raise RuntimeError("Merged layer does not match the canvas")\n\n    buffer = layer.get_buffer()\n    plane_bytes = width * height * 4\n\n    with open(target, "xb") as stream:\n        stream.truncate(plane_bytes * 4)\n        for top in range(0, height, 32):\n            rows = min(32, height - top)\n            rect = Gegl.Rectangle.new(0, top, width, rows)\n            data = array("f")\n            data.frombytes(buffer.get(rect, 1.0, "RGBA float", Gegl.AbyssPolicy.NONE))\n            if len(data) != width * rows * 4:\n                raise RuntimeError("Unexpected GEGL buffer length")\n\n            for plane, channel in enumerate((1, 2, 0, 3)):\n                values = data[channel::4]\n                if sys.byteorder != "little":\n                    values.byteswap()\n                stream.seek(plane * plane_bytes + top * width * 4)\n                stream.write(values.tobytes())\n\n    print("KIMNG_XCF_RESULT=" + json.dumps({\n        "width": width, "height": height, "precision": original_precision,\n        "base_type": original_base,\n    }))\nfinally:\n    image.delete()\n'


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


def normalize(path, directory, *, float_output=False):
    """Return a verified private PNG composite for a qualified XCF.

    Original documents are never supplied by filename to GIMP.
    """

    source = Path(path)
    directory = Path(directory)

    if not directory.is_dir():
        raise XCFError("XCF staging directory is unavailable")

    gimp = gimp_executable()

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
        if float_output and (
            precision not in FLOAT_PRECISIONS or width * height * 16 > MAX_RENDER_BYTES
        ):
            raise XCFError("Floating-point XCF exceeds the qualified export limits")
        if raster_depth(precision) == 16 and not float_output:
            from kim_image_encoding import magick_native_quantum_supported
            if not magick_native_quantum_supported():
                raise XCFError("16-bit XCF rendering requires ImageMagick Q16 without HDRI")

        with tempfile.TemporaryDirectory(
            prefix=".xcf-render-", dir=directory
        ) as temporary:

            workspace = Path(temporary)
            copied = workspace / "source.xcf"
            output = workspace / ("composite.gbrapf32le" if float_output else "composite.png")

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
                "KIMNG_XCF_PRECISION": str(precision),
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
                    "--batch=" + (_FLOAT_RENDER_PROGRAM if float_output else _RENDER_PROGRAM),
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
                or observed["base_type"] not in (0, 1, 2)
            ):
                raise XCFError(
                    "Native XCF rendering changed document properties"
                )

            if (
                not output.is_file()
                or output.stat().st_size > MAX_RENDER_BYTES
            ):
                raise XCFError("XCF composite exceeds qualified limits")

            if float_output:
                if output.stat().st_size != width * height * 16:
                    raise XCFError("Floating-point composite size differs")
            else:
                png = _png_header(output)

                if (
                    png[:2] != (width, height)
                    or png[2] != raster_depth(precision)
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

                expected = f"{width}|{height}|{raster_depth(precision)}"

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
                suffix=".gbrapf32le" if float_output else ".png",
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


def encode_float_exr(raster, destination, dimensions, *, timeout=180):
    """Encode the linear GIMP composite as full-float, premultiplied EXR."""
    from kim_image_encoding import exr_encoder_available, verify_exr_output
    if not exr_encoder_available():
        raise XCFError("The installed FFmpeg build does not provide the OpenEXR encoder.")

    width, height = dimensions
    if Path(raster).stat().st_size != width * height * 16:
        raise XCFError("Floating-point composite size differs")

    result = process.run_process([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo",
        "-pixel_format", "gbrapf32le", "-video_size", f"{width}x{height}",
        "-i", str(raster), "-vf", "premultiply=inplace=1",
        "-frames:v", "1", "-c:v", "exr", "-format", "float",
        "-compression", "zip16", "-y", str(destination),
    ], timeout=timeout)
    if result.returncode:
        raise XCFError(result.stderr.decode("utf-8", errors="replace")[-2000:] or "OpenEXR encoding failed")

    verify_exr_output(destination, dimensions, alpha=True, pixel_type=2)
    decoded = process.run_process([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror",
        "-i", str(destination), "-f", "null", "-",
    ], timeout=timeout)
    if decoded.returncode:
        raise XCFError(decoded.stderr.decode("utf-8", errors="replace")[-2000:] or "OpenEXR decoding failed")
