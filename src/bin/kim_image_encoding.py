"""ImageMagick format and encoding contracts, with no process or UI policy."""

from fnmatch import fnmatchcase
from functools import cache
from pathlib import Path
import re
import stat
import sys


_CODER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+-]*\*?")
_MODE = re.compile(r"[r-][w-][+-]")


class FormatRegistry:
    """Interpret exact coder permissions from either ImageMagick listing layout."""

    def __init__(self, modes):
        self._modes = modes

    @classmethod
    def parse(cls, listing):
        modes = {}
        for line in listing.splitlines():
            fields = line.split()
            if not fields or not _CODER.fullmatch(fields[0]):
                continue
            coder = fields[0].removesuffix("*").upper()
            mode = None
            if len(fields) >= 2 and _MODE.fullmatch(fields[1]):
                mode = fields[1]
            elif (len(fields) >= 3 and _CODER.fullmatch(fields[1])
                  and _MODE.fullmatch(fields[2])):
                mode = fields[2]
            if mode is None:
                continue  # ImageMagick includes indented description continuations.
            # Keep the first mode or the conflict marker for the lifetime of this registry.
            if modes.setdefault(coder, mode) != mode:
                modes[coder] = None
        return cls(modes)

    def supports(self, coder, operation):
        mode = self._modes.get(coder.upper())
        position = {"read": 0, "write": 1}.get(operation)
        return mode is not None and position is not None and mode[position] != "-"


# Keys are the runtime schema. Values and profile precedence come from the table.
_REQUIRED_KEYS = {
    "alias": set("JPG JPE JFIF JPS PJPEG TIF TIFF64 PTIF APNG BMP2 BMP3 DIB GIF87 J2C J2K JPC JPM JPT HEIF".split()),
    "pattern": {"PNG[0-9]*"},
    "encoder": {"DIB", "JFIF", "HEIF"},
    "define": {"jpeg-optimize", "png-compression", "jp2-lossless"},
    "profile": {"system", "ghostscript", "colord"},
    "web-profile": {"micro"},
}


class EncodingDataError(ValueError):
    """The installed encoding table cannot be used."""


@cache
def _encoding_data():
    path = Path(__file__).with_suffix(".tsv")
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise EncodingDataError(f"KIMng encoding data {path} must be a regular file")
        contents = path.read_text(encoding="ascii")
    except (OSError, UnicodeError) as error:
        raise EncodingDataError(f"KIMng cannot read encoding data {path}: {error}") from error

    data = {kind: {} for kind in _REQUIRED_KEYS}
    for number, line in enumerate(contents.splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != 3:
            raise EncodingDataError(f"KIMng encoding data {path}: invalid row at line {number}")
        kind, key, value = fields
        if (key not in _REQUIRED_KEYS.get(kind, ()) or not value or
                value.strip() != value or not value.isprintable()):
            raise EncodingDataError(f"KIMng encoding data {path}: invalid entry at line {number}")
        if key in data[kind]:
            raise EncodingDataError(f"KIMng encoding data {path}: duplicate entry {kind}/{key} at line {number}")
        data[kind][key] = value

    for kind, keys in _REQUIRED_KEYS.items():
        missing = sorted(keys - data[kind].keys())
        if missing:
            entries = ", ".join(f"{kind}/{key}" for key in missing)
            raise EncodingDataError(f"KIMng encoding data {path}: missing required entry: {entries}")
    return data


def format_class(name):
    """Group observed formats and known aliases for classification only."""
    name = name.upper()
    data = _encoding_data()
    for pattern, family in data["pattern"].items():
        if fnmatchcase(name, pattern):
            return family
    return data["alias"].get(name, name)


def canonical_file_type(value):
    """Normalize the established content-type aliases only.

    Unlike format_class(), this deliberately preserves distinctions
    such as APNG versus PNG and JP2 versus raw JPEG 2000 codestreams.
    Unknown values, including None, pass through unchanged.
    """
    return {'Extended WEBP':'WEBP','HEIF':'HEIC'}.get(value,value)


def output_coder(name):
    """Name the exact ImageMagick coder used to probe a Convert output."""
    name = name.upper()
    return _encoding_data()["encoder"].get(name, name)


def encoder_definition(name, value=None):
    """Build the shared ImageMagick definition without selecting a preset."""
    definition = _encoding_data()["define"][name]
    if value is not None:
        definition += "=" + str(value)
    return ["-define", definition]


def jpeg_options(scan="", *, optimize=False, quality=None, depth=None):
    """Build JPEG flags from the action's already selected encoder options."""
    args = []
    if depth is not None:
        args.extend(("-depth", str(depth)))
    if scan:
        args.extend(("-interlace", scan))
    if quality is not None:
        args.extend(("-quality", str(quality)))
    if optimize:
        args.extend(encoder_definition("jpeg-optimize"))
    return args


def find_srgb_profile():
    """Return the first regular profile file in the shared Python search order."""
    return next((name for name in _encoding_data()["profile"].values() if Path(name).is_file()), None)




def run_protected_image_encoder(
    source,
    expected_identity,
    arguments,
    *,
    timeout=180,
    env=None,
):
    """Run an encoder against a verified protected source.

    Encoding parameters and output verification remain
    the consuming operation's responsibility.
    """
    import os

    from kim_process import (
        checkpoint,
        check_source,
        open_inspection_fd,
        run_process,
        source_token,
    )

    source = Path(source)
    expected_identity = tuple(expected_identity)

    checkpoint()
    check_source(source, expected_identity)

    with os.fdopen(
        open_inspection_fd(source), "rb"
    ) as stream:
        if source_token(
            os.fstat(stream.fileno())
        ) != expected_identity:
            raise ValueError(
                "Source changed before image encoding"
            )

        result = run_process(
            arguments,
            stdin=stream,
            timeout=timeout,
            env=env,
        )

        checkpoint()

        if source_token(
            os.fstat(stream.fileno())
        ) != expected_identity:
            raise ValueError(
                "Source changed during image encoding"
            )

    check_source(source, expected_identity)

    return result



# JPEG XL reference backend. This is part of the shared still-image
# execution service, not an independent conversion workflow.

def conversion_coder_supported(registry, coder, operation):
    coder = coder.upper()

    if coder == "JXL":
        return (
            operation in ("read", "write")
            and reference_jxl_available()
        )

    return registry.supports(coder, operation)


def is_jxl_signature(signature):
    return (
        signature.startswith(bytes.fromhex("ff0a"))
        or signature[:12] == bytes.fromhex(
            "0000000c4a584c200d0a870a"
        )
    )


def reference_jxl_available():
    import shutil

    return all(
        shutil.which(name)
        for name in ("cjxl", "djxl", "jxlinfo")
    )


def require_reference_jxl():
    if not reference_jxl_available():
        raise ValueError(
            "JPEG XL requires the cjxl, djxl and jxlinfo utilities. "
            "Install the distribution JPEG XL tools package."
        )


def protected_jxl_signature(source, expected_identity):
    import os
    from kim_process import (
        checkpoint, check_source,
        open_inspection_fd, source_token,
    )

    expected_identity = tuple(expected_identity)
    checkpoint()
    check_source(source, expected_identity)

    with os.fdopen(open_inspection_fd(source), "rb") as stream:
        if source_token(os.fstat(stream.fileno())) != expected_identity:
            raise ValueError("Source changed before signature inspection")

        header = stream.read(12)

        if source_token(os.fstat(stream.fileno())) != expected_identity:
            raise ValueError("Source changed during signature inspection")

    check_source(source, expected_identity)

    return is_jxl_signature(header)


def reference_jxl_run(arguments, timeout):
    from kim_process import checkpoint, run_process

    checkpoint()
    result = run_process(arguments, timeout=timeout)
    checkpoint()

    if result.returncode:
        raise ValueError(
            result.stderr.decode("utf-8", errors="replace").strip()[:1500]
            or "JPEG XL reference utility failed"
        )

    return result


def copy_protected_jxl(source, expected_identity, destination):
    import os
    from kim_process import (
        checkpoint, check_source,
        open_inspection_fd, source_token,
    )

    expected_identity = tuple(expected_identity)
    check_source(source, expected_identity)

    with os.fdopen(open_inspection_fd(source), "rb") as inp:
        if source_token(os.fstat(inp.fileno())) != expected_identity:
            raise ValueError("JPEG XL source changed before staging")

        remaining = os.fstat(inp.fileno()).st_size

        if remaining > 1024 ** 3:
            raise ValueError("JPEG XL source exceeds the staging limit")

        with Path(destination).open("xb") as out:
            while remaining:
                checkpoint()
                data = inp.read(min(1024 ** 2, remaining))

                if not data:
                    raise ValueError("JPEG XL source truncated during staging")

                out.write(data)
                remaining -= len(data)

        if inp.read(1):
            raise ValueError("JPEG XL source grew during staging")

        if source_token(os.fstat(inp.fileno())) != expected_identity:
            raise ValueError("JPEG XL source changed during staging")

    check_source(source, expected_identity)
    checkpoint()


def inspect_reference_jxl(source, timeout):
    require_reference_jxl()

    result = reference_jxl_run(
        ["jxlinfo", str(source)], timeout
    )

    output = (
        result.stdout + bytes([10]) + result.stderr
    ).decode("utf-8", errors="replace")

    if "JPEG XL animation," in output:
        raise ValueError(
            "Animated JPEG XL is not qualified "
            "for still-image conversion"
        )

    records = []

    for line in output.splitlines():
        line = line.strip()

        if not line.startswith("JPEG XL image,"):
            continue

        fields = line.split(",")

        if len(fields) < 3:
            continue

        dimensions = fields[1].strip().split("x")
        samples = fields[-1].strip().split(maxsplit=1)

        if len(dimensions) != 2 or len(samples) != 2:
            continue

        if not all(value.isdecimal() for value in dimensions):
            continue

        depth_text, channels = samples

        if not depth_text.endswith("-bit"):
            continue

        depth_text = depth_text.removesuffix("-bit")

        if not depth_text.isdecimal():
            continue

        width, height = map(int, dimensions)
        depth = int(depth_text)

        if channels not in (
            "RGB", "RGB+Alpha",
            "Grayscale", "Grayscale+Alpha",
        ):
            continue

        records.append((width, height, depth, channels))

    if len(records) != 1:
        raise ValueError(
            "Cannot establish supported JPEG XL "
            "still-image properties: "
            + output.strip()[:1000]
        )

    width, height, depth, channels = records[0]

    if (
        width <= 0
        or height <= 0
        or width * height > 100_000_000
        or depth not in (8, 16)
    ):
        raise ValueError(
            "JPEG XL dimensions or sample depth "
            "exceed qualified limits"
        )

    color_records = [
        line.strip()
        for line in output.splitlines()
        if line.strip().startswith("Color space:")
    ]

    if (
        len(color_records) != 1
        or "sRGB transfer function," not in color_records[0]
    ):
        raise ValueError(
            "JPEG XL color encoding requires "
            "additional qualification"
        )

    return width, height, depth, channels


def decode_reference_jxl(source, expected_identity, destination, timeout):
    import tempfile
    from kim_process import check_source, source_token

    require_reference_jxl()

    if not protected_jxl_signature(source, expected_identity):
        raise ValueError("Invalid JPEG XL signature")

    destination = Path(destination)

    with tempfile.TemporaryDirectory(
        prefix=".kimng-jxl-input.",
        dir=destination.parent,
    ) as temporary:
        staged = Path(temporary) / "source.jxl"

        copy_protected_jxl(source, expected_identity, staged)

        width, height, depth, channels = inspect_reference_jxl(
            staged, timeout
        )

        reference_jxl_run(
            ["djxl", str(staged), str(destination)],
            timeout,
        )

        records = inspect_protected_image(
            destination,
            source_token(destination.lstat()),
            full_decode=True,
            timeout=timeout,
        )

        if records != (("PNG", width, height),):
            raise ValueError("Decoded JPEG XL dimensions or format mismatch")

        with destination.open("rb") as stream:
            header = stream.read(29)

        if (
            len(header) != 29
            or header[:8] != bytes.fromhex("89504e470d0a1a0a")
            or header[12:16] != b"IHDR"
            or header[24] != depth
        ):
            raise ValueError("JPEG XL decoder changed sample depth")

        allowed_types = {
            "RGB": {2},
            "RGB+Alpha": {6},
            "Grayscale": {0},
            "Grayscale+Alpha": {4},
        }

        if header[25] not in allowed_types[channels]:
            raise ValueError("JPEG XL decoder changed channel semantics")

    descriptive = jxl_descriptive_metadata(
        source, expected_identity, timeout
    )

    if descriptive:
        verify_jxl_descriptive_metadata(
            source,
            expected_identity,
            destination,
            source_token(destination.lstat()),
            timeout,
        )

    check_source(source, expected_identity)
    return width, height


def qualified_tiff_structural_value(tag, value):
    import math

    value = value.strip()

    if tag == "Orientation":
        return value in ("Horizontal (normal)", "1")

    if tag == "PageNumber":
        return value.split() == ["0", "1"]

    expected = {
        "WhitePoint": (0.3127, 0.3290),
        "PrimaryChromaticities": (
            0.64, 0.33,
            0.30, 0.60,
            0.15, 0.06,
        ),
    }.get(tag)

    if expected is None:
        return False

    try:
        actual = tuple(map(float, value.split()))
    except ValueError:
        return False

    return (
        len(actual) == len(expected)
        and all(
            math.isfinite(a)
            and abs(a - b) <= 0.000001
            for a, b in zip(actual, expected)
        )
    )



def jxl_descriptive_metadata(source, expected_identity, timeout):
    """Read group-qualified EXIF/XMP for strict comparison.

    The caller must separately establish raster structure,
    metadata-family eligibility and color compatibility.
    """
    import json

    result = run_protected_image_encoder(
        source,
        expected_identity,
        [
            "exiftool",
            "-j", "-G1:4", "-a", "-n", "-struct",
            "-EXIF:all", "-XMP:all",
            "-IPTC:all", "-JUMBF:all", "-"
        ],
        timeout=timeout,
    )

    if result.returncode or result.stderr.strip():
        raise ValueError(
            "Cannot establish JPEG XL metadata requirements"
        )

    records = json.loads(result.stdout)

    if len(records) != 1:
        raise ValueError(
            "Unexpected JPEG XL metadata inventory"
        )

    structural = {
        "ImageWidth", "ImageHeight",
        "ExifImageWidth", "ExifImageHeight",
        "BitsPerSample", "Compression",
        "PhotometricInterpretation", "StripOffsets",
        "SamplesPerPixel", "RowsPerStrip",
        "StripByteCounts", "PlanarConfiguration",
        "Predictor", "TileWidth", "TileLength",
        "TileOffsets", "TileByteCounts",
        "ExtraSamples", "SampleFormat",
        "FillOrder", "ColorMap",
        "YCbCrPositioning", "ComponentsConfiguration",
        "XResolution", "YResolution", "ResolutionUnit",
    }

    supported_exif = {
        "Make", "Model", "Artist", "Copyright",
        "DateTimeOriginal", "CreateDate", "ModifyDate",
        "OffsetTimeOriginal", "OffsetTimeDigitized",
        "OffsetTime", "SubSecTime",
        "SubSecTimeOriginal", "SubSecTimeDigitized",
        "ExifVersion", "ColorSpace",
        "Orientation",
    }

    observations = {}

    for key, value in records[0].items():
        if key == "SourceFile":
            continue

        parts = key.split(":")
        group = parts[0]
        tag = parts[-1]

        if tag in ("Warning", "Error"):
            raise ValueError(
                "Metadata inspection reported a diagnostic"
            )

        if group in ("IFD0", "ExifIFD"):
            if tag in structural:
                continue

            if tag not in supported_exif:
                raise ValueError(
                    "Unqualified JPEG XL EXIF field: " + key
                )

            if tag == "Orientation" and value != 1:
                raise ValueError(
                    "JPEG XL orientation requires qualification"
                )

        elif group.startswith("XMP-"):
            # Preserve structured values and language
            # alternatives in the comparison inventory.
            if group == "XMP-x" and tag == "XMPToolkit":
                continue

        else:
            raise ValueError(
                "Unqualified JPEG XL metadata group: " + key
            )

        observations[key] = value

    return observations


def verify_jxl_descriptive_metadata(
    original, original_identity,
    result, result_identity, timeout,
):
    expected = jxl_descriptive_metadata(
        original, original_identity, timeout
    )

    actual = jxl_descriptive_metadata(
        result, result_identity, timeout
    )

    if expected != actual:
        missing = sorted(
            set(expected) - set(actual)
        )

        added = sorted(
            set(actual) - set(expected)
        )

        changed = sorted(
            key for key in set(expected) & set(actual)
            if expected[key] != actual[key]
        )

        raise ValueError(
            "JPEG XL metadata verification failed: "
            + "missing=" + repr(missing)
            + "; added=" + repr(added)
            + "; changed=" + repr(changed)
        )

    return expected


def _reject_legacy_jxl_metadata(
    source, expected_identity, timeout
):
    # TIFF stores essential raster structure in IFD0.
    # Only explicitly recognized structural fields may
    # bypass the descriptive metadata guard.
    result = run_protected_image_encoder(
        source,
        expected_identity,
        [
            "exiftool", "-G1", "-s", "-a",
            "-EXIF:all", "-IPTC:all", "-XMP:all",
            "-ICC_Profile:all", "-JUMBF:all", "-"
        ],
        timeout=timeout,
    )

    if result.returncode or result.stderr.strip():
        raise ValueError(
            "Cannot safely establish JPEG XL "
            "metadata preservation requirements: "
            + result.stderr.decode(
                "utf-8", errors="replace"
            ).strip()[:1000]
        )

    structural_ifd0 = {
        "ImageWidth",
        "ImageHeight",
        "BitsPerSample",
        "Compression",
        "PhotometricInterpretation",
        "StripOffsets",
        "SamplesPerPixel",
        "RowsPerStrip",
        "StripByteCounts",
        "PlanarConfiguration",
        "Predictor",
        "TileWidth",
        "TileLength",
        "TileOffsets",
        "TileByteCounts",
        "ExtraSamples",
        "SampleFormat",
        "FillOrder",
        "ColorMap",
    }

    unsupported = []

    for line in result.stdout.decode(
        "utf-8", errors="replace"
    ).splitlines():
        if not line.strip():
            continue

        match = re.match(
            r"^\[([^\]]+)\]\s+(\S+)\s*:",
            line,
        )

        if match:
            group, tag = match.groups()

            if group == "IFD0":
                if tag in structural_ifd0:
                    continue

                if qualified_tiff_structural_value(
                    tag, line.split(":", 1)[1]
                ):
                    continue

        unsupported.append(line.strip())

    if unsupported:
        raise ValueError(
            "JPEG XL metadata/profile preservation "
            "is not qualified for this source: "
            + "; ".join(unsupported)[:1000]
        )



def reject_unqualified_jxl_metadata(
    source, expected_identity, timeout
):
    """Admit only explicitly qualified photographic metadata.

    Existing strict raster-only admission remains available.
    The expanded path retains unsupported-family restrictions
    and requires exact descriptive metadata verification.
    """
    try:
        _reject_legacy_jxl_metadata(
            source, expected_identity, timeout
        )

        return

    except ValueError:
        pass

    # Explicitly reject native IPTC, JUMBF and embedded
    # profiles. These require separate transport contracts.
    result = run_protected_image_encoder(
        source,
        expected_identity,
        [
            "exiftool",
            "-G1", "-s", "-a",
            "-IPTC:all",
            "-JUMBF:all",
            "-ICC_Profile:all",
            "-MakerNotes:all",
            "-MPF:all",
            "-Trailer:all",
            "-"
        ],
        timeout=timeout,
    )

    if (
        result.returncode
        or result.stderr.strip()
    ):
        raise ValueError(
            "Cannot establish JPEG XL metadata eligibility"
        )

    if result.stdout.strip():
        raise ValueError(
            "JPEG XL source contains unqualified "
            "IPTC, ICC, auxiliary or private metadata"
        )

    # Descriptive metadata must satisfy the explicit
    # supported-field and orientation contract.
    metadata = jxl_descriptive_metadata(
        source, expected_identity, timeout
    )

    if not metadata:
        raise ValueError(
            "JPEG XL source metadata is outside "
            "the qualified preservation contract"
        )

    # Existing JPEG auxiliary-content checks apply
    # independently of descriptive metadata eligibility.
    from kim_process import open_inspection_fd
    import os

    with os.fdopen(
        open_inspection_fd(source), "rb"
    ) as stream:
        signature = os.pread(
            stream.fileno(), 12, 0
        )

    if signature.startswith(bytes((255, 216, 255))):
        inspect_resize_preservation(
            source, expected_identity
        )
    elif not protected_jxl_signature(
        source, expected_identity
    ):
        raise ValueError(
            "Expanded JPEG XL metadata preservation "
            "is qualified only for JPEG and JPEG XL inputs"
        )


def encode_reference_jxl(
    source, expected_identity, destination,
    *, background_flags=(), timeout=180,
):
    import tempfile
    from kim_process import check_source, source_token

    require_reference_jxl()
    reject_unqualified_jxl_metadata(
        source, expected_identity, timeout
    )

    descriptive = jxl_descriptive_metadata(
        source, expected_identity, timeout
    )

    destination = Path(destination)

    with tempfile.TemporaryDirectory(
        prefix=".kimng-jxl-encode.",
        dir=destination.parent,
    ) as temporary:
        workspace = Path(temporary)
        raster = workspace / "source.png"
        decoded = workspace / "verified.png"

        if protected_jxl_signature(source, expected_identity):
            decode_reference_jxl(
                source, expected_identity, raster, timeout
            )
        else:
            encode_staged_conversion(
                source,
                raster,
                coder="PNG",
                background_flags=background_flags,
                expected_identity=expected_identity,
                timeout=timeout,
            )

        reference_jxl_run(
            ["cjxl", str(raster), str(destination), "-d", "0"],
            timeout,
        )

        if descriptive:
            verify_jxl_descriptive_metadata(
                source,
                expected_identity,
                destination,
                source_token(destination.lstat()),
                timeout,
            )

        decode_reference_jxl(
            destination,
            source_token(destination.lstat()),
            decoded,
            timeout,
        )

        if descriptive:
            verify_jxl_descriptive_metadata(
                source,
                expected_identity,
                decoded,
                source_token(decoded.lstat()),
                timeout,
            )

        result = reference_jxl_run(
            [
                "magick", "compare",
                "-metric", "AE",
                str(raster), str(decoded), "null:",
            ],
            timeout,
        )

        metric = result.stderr.decode(
            "ascii", errors="replace"
        ).strip()

        if "".join(metric.split()) not in ("0", "0(0)"):
            raise ValueError(
                "Lossless JPEG XL pixel equivalence was not established"
            )

    check_source(source, expected_identity)


def encode_staged_conversion(
    source, destination, *,
    coder="",
    jpeg_flags=(),
    background_flags=(),
    expected_identity=None,
    limits=(),
    timeout=180,
    env=None,
):
    """Encode an ordinary conversion to caller-owned staging.

    Publication, format eligibility, metadata policy and
    encoded-output validation remain caller responsibilities.

    This function preserves the existing ordinary Convert
    ImageMagick argument order.
    """

    import tempfile

    if coder.upper() == "JXL":
        if expected_identity is None:
            raise ValueError(
                "JPEG XL requires protected reviewed execution"
            )

        encode_reference_jxl(
            source,
            expected_identity,
            destination,
            background_flags=background_flags,
            timeout=timeout,
        )
        return

    if (
        expected_identity is not None
        and protected_jxl_signature(source, expected_identity)
    ):
        from kim_process import source_token, check_source

        reject_unqualified_jxl_metadata(
            source, expected_identity, timeout
        )

        with tempfile.TemporaryDirectory(
            prefix=".kimng-jxl-convert.",
            dir=Path(destination).parent,
        ) as temporary:
            raster = Path(temporary) / "decoded.png"

            decode_reference_jxl(
                source, expected_identity, raster, timeout
            )

            encode_staged_conversion(
                raster,
                destination,
                coder=coder,
                jpeg_flags=jpeg_flags,
                background_flags=background_flags,
                expected_identity=source_token(raster.lstat()),
                limits=limits,
                timeout=timeout,
                env=env,
            )

        check_source(source, expected_identity)
        return

    from kim_process import run_process, checkpoint

    source = Path(source)
    destination = Path(destination)

    checkpoint()

    output = (
        f"{coder}:{destination}"
        if coder
        else str(destination)
    )

    flags = (
        *background_flags,
        *jpeg_flags,
        output,
    )

    if expected_identity is None:
        result = run_process(
            [
                "magick",
                *limits,
                "--",
                str(source),
                *flags,
            ],
            timeout=timeout,
            env=env,
        )
    else:
        expected_identity = tuple(expected_identity)

        if not coder:
            raise ValueError(
                "Protected conversion requires an explicit output coder"
            )

        result = run_protected_image_encoder(
            source,
            expected_identity,
            [
                "magick",
                *limits,
                "-",
                *flags,
            ],
            timeout=timeout,
            env=env,
        )

    checkpoint()

    if result.returncode:
        diagnostic = result.stderr.decode(
            "utf-8", errors="replace"
        ).strip()

        raise ValueError(
            diagnostic
            or "Conversion encoder failed"
        )

    if (
        not destination.is_file()
        or destination.stat().st_size <= 0
    ):
        raise ValueError(
            "Conversion encoder produced no output"
        )


def staged_conversion_main(argv):
    """Internal dispatcher entry for ordinary staged encoding."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        prog="kim_image_encoding staged-convert"
    )

    parser.add_argument("source")
    parser.add_argument("destination")
    parser.add_argument("coder")
    parser.add_argument(
        "--background-white",
        action="store_true",
    )
    parser.add_argument(
        "--jpeg-scan",
        choices=("", "Plane", "None"),
        default="",
    )
    parser.add_argument(
        "--jpeg-optimize",
        action="store_true",
    )

    args = parser.parse_args(argv)

    background = (
        ("-background", "white", "-alpha", "remove", "-alpha", "off")
        if args.background_white
        else ()
    )

    flags = (
        jpeg_options(
            args.jpeg_scan,
            optimize=args.jpeg_optimize,
        )
        if args.jpeg_scan or args.jpeg_optimize
        else ()
    )

    try:
        encode_staged_conversion(
            args.source,
            args.destination,
            coder=args.coder,
            jpeg_flags=flags,
            background_flags=background,
        )
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1

    return 0




def verify_encoded_still_image(
    stage_path,
    expected_coder,
    expected_width,
    expected_height,
    *,
    allow_format_aliases=False,
    timeout=60,
):
    """Fully decode a staged still image and verify its output."""

    if expected_coder.upper() == "JXL":
        from kim_process import source_token

        stage_path = Path(stage_path)

        records = inspect_protected_image(
            stage_path,
            source_token(stage_path.lstat()),
            full_decode=True,
            timeout=timeout,
        )

        if records != (("JXL", expected_width, expected_height),):
            raise ValueError(
                "Encoded JPEG XL format or dimensions mismatch"
            )

        return

    from kim_process import checkpoint, run_process

    checkpoint()
    stage_path = Path(stage_path)

    if (
        not stage_path.is_file()
        or stage_path.stat().st_size == 0
    ):
        raise ValueError(
            "Encoder produced no output"
        )

    with stage_path.open("rb") as stream:
        completed = run_process(
            [
                "identify",
                "-regard-warnings",
                "+ping",
                "-format",
                "%m %w %h %n\\n",
                "-",
            ],
            stdin=stream,
            timeout=timeout,
        )

    if completed.returncode:
        detail = completed.stderr.decode(
            "utf-8", errors="replace"
        ).strip()

        raise ValueError(
            detail or "Encoded output failed verification"
        )

    records = completed.stdout.decode(
        "ascii", errors="replace"
    ).strip().splitlines()

    if len(records) != 1:
        raise ValueError(
            "Encoded output has an unexpected frame count"
        )

    fields = records[0].split()

    if len(fields) != 4:
        raise ValueError(
            "Invalid encoded image inspection result"
        )

    actual, width, height = parse_decoded_image_records(
        "|".join(fields[:3])
    )[0]

    frames = fields[3]

    if allow_format_aliases:
        actual = format_class(actual)
        expected_coder = format_class(expected_coder)

    try:
        valid = (
            actual == expected_coder
            and width == expected_width
            and height == expected_height
            and int(frames) == 1
        )
    except ValueError:
        valid = False

    if not valid:
        raise ValueError(
            "Encoded output format or dimensions mismatch "
            f"(expected {expected_coder} "
            f"{expected_width}x{expected_height}, "
            f"got {records[0]!r})"
        )

    checkpoint()



def retain_exact_icc_profile(
    destination, source_profile, *,
    allow_restore=False, timeout=60,
):
    """Retain the exact source ICC bytes in a private staged derivative.

    Never assign a substitute profile, modify the original, or accept an
    output whose embedded profile differs from the reviewed source.
    """
    import tempfile

    from kim_process import checkpoint, run_process

    if not source_profile:
        return False

    destination = Path(destination)

    def read_profile():
        checkpoint()

        result = run_process(
            [
                "exiftool",
                "-b",
                "-ICC_Profile",
                "--",
                str(destination),
            ],
            timeout=timeout,
        )

        if result.returncode:
            raise ValueError(
                "Cannot verify encoded ICC profile: "
                + result.stderr.decode(
                    "utf-8", errors="replace"
                ).strip()
            )

        return result.stdout

    if read_profile() == source_profile:
        return False

    if not allow_restore:
        raise ValueError(
            "Encoded image failed exact ICC profile retention"
        )

    # Validate the ICC header before interpreting its
    # declared input color model.
    if (
        len(source_profile) < 128
        or source_profile[36:40] != b"acsp"
        or int.from_bytes(source_profile[:4], "big")
            != len(source_profile)
    ):
        raise ValueError(
            "Cannot safely restore an invalid ICC profile"
        )

    result = run_process(
        [
            "identify",
            "-regard-warnings",
            "+ping",
            "-format",
            "%[colorspace]",
            str(destination),
        ],
        timeout=timeout,
    )

    if result.returncode:
        raise ValueError(
            "Cannot establish encoded image color model"
        )

    model = result.stdout.decode(
        "ascii", errors="replace"
    ).strip().casefold()

    profile_model = source_profile[16:20]

    compatible = {
        b"RGB ": {"rgb", "srgb"},
        b"GRAY": {"gray", "lineargray"},
        b"CMYK": {"cmyk"},
    }

    if model not in compatible.get(
        profile_model, set()
    ):
        raise ValueError(
            "Original ICC profile is incompatible with "
            "the encoded image color model"
        )

    # An existing differing profile could represent an
    # actual color transformation. Do not replace it
    # merely to satisfy byte-for-byte comparison.
    if read_profile():
        raise ValueError(
            "Encoder substituted a different ICC profile"
        )

    # The encoder did not retain the original profile.
    # Restore it to staging using the established
    # ExifTool binary-profile write mechanism.
    #
    # Both the profile file and derivative remain
    # inside the caller's private staging directory.

    with tempfile.TemporaryDirectory(
        prefix=".kimng-icc.",
        dir=destination.parent,
    ) as temporary:

        profile_path = Path(temporary) / "source.icc"
        profile_path.write_bytes(source_profile)

        checkpoint()

        result = run_process(
            [
                "exiftool",
                "-overwrite_original",
                "-ICC_Profile<=" + str(profile_path),
                "--",
                str(destination),
            ],
            timeout=timeout,
        )

        if result.returncode:
            raise ValueError(
                "Cannot retain original ICC profile: "
                + result.stderr.decode(
                    "utf-8", errors="replace"
                ).strip()
            )

        checkpoint()

        if read_profile() != source_profile:
            raise ValueError(
                "Encoded image failed exact ICC profile retention"
            )

    return True



# These are qualified execution contracts, not a list
# of every format the installed encoder can advertise.
#
# Additional formats must meet their actual container,
# metadata and color preservation requirements.

ORDINARY_CONVERSION_CODERS = frozenset({
    "JPEG", "PNG", "BMP", "TIFF", "WEBP",
    "AVIF", "JXL", "JP2",
})

ORDINARY_CONVERSION_OUTPUTS = frozenset({
    "jpeg", "jpg", "jpe", "jfif", "png", "bmp",
    "tif", "tiff", "webp", "avif", "jxl", "jp2",
    "heic", "heif", "gif", "dib",
})

ICC_BEARING_ORDINARY_CODERS = frozenset({
    "JPEG", "PNG", "TIFF", "WEBP",
    "AVIF", "JXL", "JP2", "HEIC", "GIF",
})


ORDINARY_OUTPUT_CODERS = (
    ORDINARY_CONVERSION_CODERS
    | {"HEIC", "GIF"}
)


def parse_decoded_image_records(data):
    """Parse strict ImageMagick format and dimension records.

    No filename extension inference, missing dimensions,
    malformed records or empty image lists are accepted.
    """
    if isinstance(data, bytes):
        data = data.decode("ascii")

    records = []

    for line in data.splitlines():
        fields = line.split("|")

        if len(fields) != 3:
            raise ValueError(
                "Invalid image inspection result"
            )

        coder, width, height = fields

        if (
            not coder
            or not width.isdecimal()
            or not height.isdecimal()
        ):
            raise ValueError(
                "Invalid decoded image record"
            )

        width, height = int(width), int(height)

        if width <= 0 or height <= 0:
            raise ValueError(
                "Invalid decoded image dimensions"
            )

        records.append(
            (coder.upper(), width, height)
        )

    if not records:
        raise ValueError(
            "Decoder returned no image records"
        )

    return tuple(records)


def inspect_protected_image(
    source,
    expected_identity,
    *,
    full_decode=False,
    timeout=180,
):
    """Inspect an identity-bound image through protected stdin."""

    import tempfile

    if protected_jxl_signature(source, expected_identity):
        with tempfile.TemporaryDirectory(
            prefix="kimng-jxl-inspection."
        ) as temporary:
            raster = Path(temporary) / "decoded.png"

            width, height = decode_reference_jxl(
                source, expected_identity, raster, timeout
            )

            return (("JXL", width, height),)


    result = run_protected_image_encoder(
        source,
        expected_identity,
        [
            "identify",
            "-regard-warnings",
            "+ping" if full_decode else "-ping",
            "-format",
            "%m|%w|%h\\n",
            "-",
        ],
        timeout=timeout,
    )

    if result.returncode:
        diagnostic = result.stderr.decode(
            "utf-8", errors="replace"
        ).strip()

        if (
            "base64" in diagnostic.lower()
            or any(
                len(word) > 120
                for word in diagnostic.split()
            )
        ):
            diagnostic = (
                "The decoder rejected embedded image data."
            )

        raise ValueError(
            diagnostic[:1000]
            or "Cannot safely inspect image"
        )

    return parse_decoded_image_records(
        result.stdout
    )


def inspect_protected_icc(
    source,
    expected_identity,
    *,
    timeout=180,
):
    """Read the exact embedded ICC bytes without reopening source."""

    result = run_protected_image_encoder(
        source,
        expected_identity,
        [
            "exiftool",
            "-b",
            "-ICC_Profile",
            "-",
        ],
        timeout=timeout,
    )

    if result.returncode:
        raise ValueError(
            result.stderr.decode(
                "utf-8", errors="replace"
            ).strip()[:1000]
            or "Cannot safely inspect source ICC profile"
        )

    return result.stdout



def verify_still_container(path, identity, coder):
    """Reject animated PNG and WebP at execution time."""
    import os

    from kim_process import (
        check_source,
        open_inspection_fd,
        png_review_features,
        source_token,
        webp_animation_signature,
    )

    if coder not in ("PNG", "WEBP"):
        return

    check_source(path, identity)

    fd = open_inspection_fd(path)

    try:
        if source_token(os.fstat(fd)) != tuple(identity):
            raise ValueError(
                "Image changed before container validation"
            )

        if coder == "PNG":
            animated, _ = png_review_features(fd)
        else:
            status, _ = webp_animation_signature(fd)

            if status not in (0, 1):
                raise ValueError(
                    "Invalid WebP container"
                )

            animated = status == 0

        if animated:
            raise ValueError(
                "Animated image cannot use still-image execution"
            )

    finally:
        os.close(fd)

    check_source(path, identity)


def encode_verified_conversion(
    source,
    destination,
    *,
    coder,
    expected_identity,
    expected_dimensions,
    jpeg_scan="",
    jpeg_optimize=False,
    jp2_mode="",
    jp2_quality=75,
    background_flags=(),
    bmp5=False,
    timeout=180,
):
    """Encode and validate an ordinary still-image derivative.

    The caller owns staging and publication. Successful
    encoding is not permission to publish.

    Source identity, encoded format, frame count,
    dimensions and ICC retention are checked.
    """

    from kim_process import (
        checkpoint,
        check_source,
        source_token,
    )

    source = Path(source)
    destination = Path(destination)

    expected_identity = tuple(expected_identity)
    expected_dimensions = tuple(expected_dimensions)

    coder = coder.upper()

    if coder not in ORDINARY_OUTPUT_CODERS:
        raise ValueError(
            "Unqualified ordinary conversion output"
        )

    if coder != "JPEG" and (
        jpeg_scan or jpeg_optimize
    ):
        raise ValueError(
            "JPEG options require JPEG output"
        )

    if jpeg_scan not in ("", "Plane", "None"):
        raise ValueError("Invalid JPEG scan mode")

    if (
        len(expected_dimensions) != 2
        or any(
            type(value) is not int or value <= 0
            for value in expected_dimensions
        )
    ):
        raise ValueError("Invalid expected image dimensions")

    checkpoint()
    check_source(source, expected_identity)



    source_records = inspect_protected_image(
        source,
        expected_identity,
        timeout=timeout,
    )

    if len(source_records) != 1:
        raise ValueError(
            "Ordinary conversion requires one source frame"
        )

    input_format, width, height = source_records[0]

    if (
        format_class(input_format)
        not in ORDINARY_CONVERSION_CODERS
    ):
        raise ValueError(
            "Unqualified ordinary conversion input"
        )

    if (width, height) != expected_dimensions:
        raise ValueError(
            "Source dimensions differ from inspected dimensions"
        )

    verify_still_container(
        source,
        expected_identity,
        format_class(input_format),
    )

    source_profile = b""

    if coder in ICC_BEARING_ORDINARY_CODERS:
        source_profile = inspect_protected_icc(
            source,
            expected_identity,
            timeout=timeout,
        )

    checkpoint()

    flags = jpeg_options(
        jpeg_scan,
        optimize=jpeg_optimize,
    )

    if bmp5:
        if coder != "BMP":
            raise ValueError(
                "BMP5 requires BMP output"
            )

        flags.extend((
            "-define", "bmp:format=bmp5",
        ))

    if coder == "JP2":
        if jp2_mode not in ("", "lossless", "lossy"):
            raise ValueError(
                "Invalid JPEG 2000 encoding mode"
            )

        if jp2_mode == "lossless":
            flags.extend(
                encoder_definition("jp2-lossless")
            )
        else:
            quality = int(jp2_quality)

            if not 1 <= quality <= 100:
                raise ValueError(
                    "Invalid JPEG 2000 quality"
                )

            flags.extend(("-quality", str(quality)))

    encode_staged_conversion(
        source,
        destination,
        coder=coder,
        jpeg_flags=flags,
        background_flags=background_flags,
        expected_identity=expected_identity,
        timeout=timeout,
    )

    checkpoint()

    if source_profile:
        retain_exact_icc_profile(
            destination,
            source_profile,
            allow_restore=coder in (
                "JPEG", "PNG", "JP2"
            ),
            timeout=timeout,
        )

    # Validate the final staged bytes, including any
    # ICC retention operation, before publication.
    verify_encoded_still_image(
        destination,
        coder,
        expected_dimensions[0],
        expected_dimensions[1],
        allow_format_aliases=True,
        timeout=timeout,
    )

    if coder in ("PNG", "WEBP"):
        verify_still_container(
            destination,
            source_token(Path(destination).lstat()),
            coder,
        )

    if bmp5:
        with destination.open("rb") as stream:
            header = stream.read(18)

        if (
            len(header) != 18
            or header[:2] != b"BM"
            or int.from_bytes(
                header[14:18], "little"
            ) != 124
        ):
            raise ValueError(
                "Encoded output is not a BMP version 5 image"
            )

    checkpoint()
    check_source(source, expected_identity)

    return destination.stat().st_size






def encode_reviewed_still_entry(entry, destination, config):
    """Encode one reviewed still image using its qualified source adapter."""
    import os
    from kim_process import (
        check_source,
        checkpoint,
        open_inspection_fd,
        source_token,
    )

    source = Path(entry["source"])
    destination = Path(destination)
    expected = tuple(entry["identity"][:5])
    facts = entry["preview_source"]

    check_source(source, expected)
    checkpoint()

    pixels = source
    pixel_identity = expected

    source_format = format_class(facts["format"])
    coder = format_class(config["format"])
    background = ()

    if source_format == "SVG":
        from kim_svg import conversion_raster

        fd = open_inspection_fd(source)

        try:
            if source_token(os.fstat(fd)) != expected:
                raise ValueError(
                    "SVG changed before rendering"
                )

            width, height, payload = conversion_raster(
                source, fd
            )

            if source_token(os.fstat(fd)) != expected:
                raise ValueError(
                    "SVG changed during rendering"
                )

        finally:
            os.close(fd)

        if (width, height) != (
            facts["width"], facts["height"]
        ):
            raise ValueError(
                "SVG raster dimensions changed after review"
            )

        pixels = destination.parent / "source-raster.png"

        with pixels.open("xb") as stream:
            stream.write(payload)

        pixel_identity = source_token(pixels.lstat())

    elif entry.get("psd"):
        from kim_psd_source import normalize

        fd = open_inspection_fd(source)

        try:
            if source_token(os.fstat(fd)) != expected:
                raise ValueError(
                    "PSD changed before normalization"
                )

            pixels = Path(normalize(
                source,
                destination.parent / "photoshop",
                rgb=True,
                source_fd=fd,
            ))

            if source_token(os.fstat(fd)) != expected:
                raise ValueError(
                    "PSD changed during normalization"
                )

        finally:
            os.close(fd)

        if pixels == source:
            raise ValueError(
                "Photoshop source was not normalized"
            )

        pixel_identity = source_token(pixels.lstat())

    if (
        source_format == "SVG"
        or entry.get("psd")
    ) and coder in ("JPEG", "BMP"):
        background = (
            "-background", "white",
            "-alpha", "remove",
            "-alpha", "off",
        )

    checkpoint()

    encode_verified_conversion(
        pixels,
        destination,
        coder=coder,
        expected_identity=pixel_identity,
        expected_dimensions=(
            facts["width"],
            facts["height"],
        ),
        jpeg_scan=config.get("jpeg_scan", ""),
        jpeg_optimize=config.get("jpeg_optimize") in ("true", True),
        jp2_mode=config.get("jp2_mode", ""),
        jp2_quality=config.get("jp2_quality", 75),
        background_flags=background,
        bmp5=config.get("bmp5") in ("true", True),
    )

    check_source(source, expected)
    checkpoint()


def ordinary_conversion_admitted(plan):
    """Return whether every approved entry is qualified."""

    if (
        plan.get("operation") != "convert"
        or plan.get("policy") != "create"
        or not plan.get("entries")
    ):
        return False

    config = plan.get("config", {})

    if (
        config.get("format")
        not in ORDINARY_CONVERSION_OUTPUTS
    ):
        return False

    if (
        config.get("strip_metadata") in ("true", True)
        or (
            config.get("bmp5") in ("true", True)
            and config.get("format") != "bmp"
        )
    ):
        return False

    for entry in plan["entries"]:
        facts = entry.get("preview_source", {})

        if (
            entry.get("status") != "change"
            or entry.get("publication") != "create"
            or facts.get("animated")
            or facts.get("frames") != 1
            or format_class(
                facts.get("format", "")
            ) not in (
                ORDINARY_CONVERSION_CODERS
                | {"SVG", "PSD"}
            )
            or type(facts.get("width")) is not int
            or type(facts.get("height")) is not int
            or facts["width"] <= 0
            or facts["height"] <= 0
        ):
            return False

        source_format = format_class(
            facts.get("format", "")
        )

        if source_format == "SVG":
            if Path(entry["source"]).suffix.lower() != ".svg":
                return False

        if bool(entry.get("psd")) != (
            source_format == "PSD"
        ):
            return False

    return True


_RESIZE_ALIASES = {
    "ICB": "TGA", "VDA": "TGA", "VST": "TGA",
    "AI": "PDF", "EPDF": "PDF", "PDFA": "PDF",
}
_STREAM_RESIZE_CODERS = {"JPEG", "PNG", "WEBP", "TIFF", "GIF", "BMP", "PPM", "JP2"}


def _decode_raster_frame_records(result):
    if result.returncode:
        raise ValueError("ImageMagick could not decode the image")
    records = []
    for line in result.stdout.decode("ascii").splitlines():
        coder, width, height = line.split()
        if not coder.isalnum() or not all(n.isdecimal() and int(n) > 0 for n in (width, height)):
            raise ValueError("Invalid decoded frame record")
        records.append((coder, int(width), int(height)))
    if not records:
        raise ValueError("Image decoder returned no frames")
    return records


def verify_raster_transform_input(source, source_format):
    """Block auxiliary layouts that the ordinary raster encoder cannot preserve."""
    if source_format == "JPEG":
        from kim_jpeg_lossless import _has_jpeg_auxiliary_content

        if _has_jpeg_auxiliary_content(str(source)):
            raise ValueError("Raster processing cannot safely preserve JPEG auxiliary content")
    elif source_format in ("HEIC", "AVIF"):
        from kim_heic_native import inspect as inspect_heic

        inventory = inspect_heic(source)
        linked_images = any(kind in (b"auxl", b"thmb") for kind, _, _ in inventory.references)
        hdr_properties = any(
            kind in (b"clli", b"mdcv")
            or (kind == b"colr" and value.startswith(b"nclx")
                and value[6:8] in (b"\0\x10", b"\0\x12"))
            for kind, value in inventory.properties
        )
        if linked_images or hdr_properties or any(item.kind == b"tmap" for item in inventory.items):
            raise ValueError("Raster processing cannot safely preserve linked images or HDR")


def inspect_resize_preservation(source, expected_identity):
    """Apply the ordinary raster preservation contract during planning.

    Use content identification, not the filename suffix.
    Execution independently revalidates the same restrictions.
    """
    import os

    from kim_process import (
        checkpoint,
        open_inspection_fd,
        source_token,
        check_source,
        run_process,
    )

    source = Path(source)
    expected = tuple(expected_identity[:5])

    checkpoint()
    check_source(source, expected)

    with os.fdopen(
        open_inspection_fd(source), "rb"
    ) as stream:
        if source_token(
            os.fstat(stream.fileno())
        ) != expected:
            raise ValueError(
                "Source changed before preservation inspection"
            )

        signature = os.pread(stream.fileno(), 12, 0)
        os.lseek(stream.fileno(), 0, os.SEEK_SET)

        if signature.startswith(bytes((255, 216, 255))):
            coder = "JPEG"

        elif signature[4:8] == b"ftyp":
            # ISO BMFF major brand is a bounded header observation.
            # The full preservation validator still checks the
            # container and refuses unsupported auxiliary content.
            major_brand = signature[8:12]

            if major_brand == b"avif":
                coder = "AVIF"
            else:
                result = run_process(
                    ["exiftool", "-s3", "-FileType", "-"],
                    stdin=stream,
                    text=True,
                    timeout=30,
                )

                if result.returncode or not result.stdout.strip():
                    raise ValueError(
                        "Cannot establish container preservation eligibility"
                    )

                coder = canonical_file_type(
                    result.stdout.strip()
                )

                if not coder:
                    raise ValueError(
                        "Unrecognized image container"
                    )

        else:
            coder = None

        if source_token(
            os.fstat(stream.fileno())
        ) != expected:
            raise ValueError(
                "Source changed during preservation inspection"
            )

    if coder in ("JPEG", "HEIC", "AVIF"):
        verify_raster_transform_input(
            source,
            coder,
        )

    checkpoint()
    check_source(source, expected)


def encode_resized_image(source, identity, destination, config):
    """Write and verify resized pixels in caller-owned scratch space."""
    import re

    from kim_process import has_apng_control_chunk, open_inspection_fd, run_process, stage
    geometry = config["geometry"]
    resize_filter = config["resize_filter"]
    if resize_filter not in ("auto", "Lanczos", "Cubic", "Point"):
        raise ValueError("Unsupported Resize resampling algorithm")
    if type(config["auto_orient"]) is not bool or not re.fullmatch(r"[0-9x%!^<>@+-]+", geometry):
        raise ValueError("Invalid reviewed Resize geometry")

    source = Path(source)
    suffix = source.suffix[1:].upper()
    expected_format = _RESIZE_ALIASES.get(suffix, format_class(suffix))
    fmt = r"%m %w %h\n"
    identify = ["identify", "-regard-warnings", "+ping", "-format", fmt]
    operand = "-"
    if has_apng_control_chunk(open_inspection_fd(source)):
        raise ValueError("Animated PNG cannot be resized safely")

    stage("Inspecting source frames")
    inspected = run_protected_image_encoder(source, identity, [*identify, operand])
    if inspected.returncode and suffix in {"TGA", "ICB", "VDA", "VST"}:
        operand = "TGA:-"
        inspected = run_protected_image_encoder(source, identity, [*identify, operand])
    originals = _decode_raster_frame_records(inspected)
    source_format = originals[0][0]
    expected_format = expected_format or source_format
    verify_raster_transform_input(source, source_format)

    options = ["-auto-orient"] if config["auto_orient"] else []
    if resize_filter != "auto":
        options.extend(("-filter", resize_filter))
    if source_format in _STREAM_RESIZE_CODERS and operand == "-":
        operand = f"{source_format}:fd:0"
    icc = inspect_protected_icc(source, identity)
    output = str(destination)
    stage("Resizing image")
    result = run_protected_image_encoder(
        source, identity,
        ["magick", operand, *options, "-resize", geometry,
         "-format", r"%w %h\n", "-write", "info:", output],
    )
    if result.returncode:
        raise ValueError("ImageMagick could not resize the image")
    dimensions = result.stdout.decode("ascii").splitlines()

    stage("Verifying resized image")
    read_output = "TGA:-" if expected_format == "TGA" else "-"
    with destination.open("rb") as stream:
        actual = _decode_raster_frame_records(run_process([*identify, read_output], stdin=stream, timeout=180))
        stream.seek(0)
        if icc:
            output_profile = run_process(["exiftool", "-b", "-ICC_Profile", "-"], stdin=stream, timeout=180)
            if output_profile.returncode or output_profile.stdout != icc:
                raise ValueError("Resize output did not retain the original color profile")
    destination_formats = {"PBM", "PGM", "PPM", "PAM"} if expected_format == "PNM" else {expected_format}
    if (
        len(actual) != len(originals)
        or any(coder not in destination_formats for coder, _, _ in actual)
        or [f"{width} {height}" for _, width, height in actual] != dimensions
    ):
        raise ValueError("The Resize output format, frame count or dimensions differ from the requested result")


def staged_resize_main(argv):
    """Encode a reviewed Resize replacement stage."""
    import json
    import os
    import subprocess

    from kim_preview import verify_entry
    from kim_process import _SHELL_GROUP, source_token

    try:
        source, destination, plan_path, _geometry, reserved_argument = argv

        if reserved_argument:
            raise ValueError("Invalid replacement stage arguments")
        source = Path(source)
        destination = Path(destination)
        token = _SHELL_GROUP.set(bool(os.environ.get("KIM_JOB_STAGE")))
        try:
            if plan_path:
                plan = json.loads(Path(plan_path).read_text())
                if plan["operation"] != "resize" or plan["policy"] != "overwrite":
                    raise ValueError("Expected a reviewed Resize replacement")
                entry = next(entry for entry in plan["entries"] if entry["source"] == str(source))
                verify_entry(entry)
                config = plan["config"]
                identity = tuple(entry["identity"][:5])
            else:
                raise ValueError(
                    "Resize replacement requires an approved plan"
                )

            encode_resized_image(
                source, identity, destination, config,
            )
        finally:
            _SHELL_GROUP.reset(token)
    except (OSError, ValueError, KeyError, StopIteration, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


def _transform_arguments(operation, entry):
    import re

    if operation == "transform":
        direction = entry["flip"]
        if direction not in ("flip", "flop"):
            raise ValueError("Invalid reviewed Flip or Flop direction")
        return ["-" + direction]
    angle = entry["angle"]
    if angle == "EXIF":
        return ["-auto-orient"]
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", angle):
        raise ValueError("Invalid reviewed Rotate angle")
    return ["-rotate", angle]


def verify_reviewed_transform(plan, entries=None):
    """Validate the native plan and its selected sources before staging."""
    import os
    from kim_preview import physical_target_key, verify_entry, verify_plan

    operation = plan["operation"]
    policy = plan["policy"]
    if operation not in ("transform", "rotate-batch") or policy not in ("create", "overwrite"):
        raise ValueError("Invalid reviewed transformation plan")
    if entries is None:
        verify_plan(plan)
        entries = plan["entries"]
        if plan["total"] != len(entries):
            raise ValueError("Incomplete reviewed transformation")
    sources = set()
    destinations = set()
    for entry in entries:
        verify_entry(entry)
        source = entry["source"]
        source_key = tuple(entry["identity"][:2])
        destination = physical_target_key(entry["target"])
        if (
            entry["status"] != "change" or entry["publication"] != policy
            or source_key in sources or destination in destinations
            or (policy == "overwrite" and entry["target"] != source)
            or (policy == "create" and entry["destination"]["entry"] is not None)
        ):
            raise ValueError("Invalid or repeated reviewed transformation entry")
        sources.add(source_key)
        destinations.add(destination)
        if os.lstat(source).st_atime_ns != entry["atime_ns"]:
            raise ValueError("Source access time changed after review")
        if entry.get("preservation_class") == "Blocked":
            raise ValueError("Blocked transformation")
        if entry["method"] not in ("lossless", "preserved", "reencode"):
            raise ValueError("Invalid reviewed transformation method")
        if entry["method"] == "preserved" and not isinstance(entry.get("preservation"), dict):
            raise ValueError("Missing reviewed preservation plan")
        _transform_arguments(operation, entry)


def _transform_profiles(result):
    import json
    import re

    if result.returncode:
        raise ValueError("Cannot inspect the transformation ICC profile")
    records, = json.loads(result.stdout)
    values = {value for name, value in records.items() if name.split(":")[-1] == "ICC_Profile"}
    if len(values) > 1 or any(
        not isinstance(value, str) or not re.fullmatch(r"-|base64:[A-Za-z0-9+/=]+", value)
        for value in values
    ):
        raise ValueError("Ambiguous transformation ICC profile")
    return values - {"-"}


def encode_reviewed_transform(plan, entry, destination):
    """Run only the saved method in the selected image's approved plan."""
    import os
    from kim_jpeg_lossless import execute_lossless_transform, execute_preserved_transform
    from kim_process import has_apng_control_chunk, open_inspection_fd, run_process, stage

    verify_reviewed_transform(plan, [entry])
    source = Path(entry["source"])
    identity = tuple(entry["identity"][:5])
    arguments = _transform_arguments(plan["operation"], entry)
    method = entry["method"]
    if has_apng_control_chunk(open_inspection_fd(source)):
        raise ValueError("Animated PNG cannot be transformed safely")
    identify = ["identify", "-regard-warnings", "+ping", "-format", r"%m %w %h\n"]
    with_targa_hint = source.suffix.lower() in (".tga", ".icb", ".vda", ".vst")
    operand = "-"
    result = run_protected_image_encoder(source, identity, [*identify, operand])
    if result.returncode and with_targa_hint:
        operand = "TGA:-"
        result = run_protected_image_encoder(source, identity, [*identify, operand])
    originals = _decode_raster_frame_records(result)
    coder = originals[0][0]
    if any(frame[0] != coder for frame in originals):
        raise ValueError("Mixed-format transformation frames")

    profile_args = ["exiftool", "-j", "-b", "-f", "-a", "-G1:4", "-ICC_Profile", "--"]
    profiles = _transform_profiles(run_protected_image_encoder(source, identity, [*profile_args, "-"]))
    stage("Transforming image")
    if method == "preserved":
        width, height = execute_preserved_transform(
            source, destination, entry["preservation"], entry.get("exif_orientation", 1),
            expected_identity=tuple(entry["identity"]),
        )
        expected = [f"{width} {height}"]
    elif method == "lossless":
        width, height = execute_lossless_transform(
            source, destination, arguments[0], arguments[1] if len(arguments) == 2 else "",
            expected_identity=tuple(entry["identity"]),
        )
        expected = [f"{width} {height}"]
    else:
        verify_raster_transform_input(source, coder)
        result = run_protected_image_encoder(
            source, identity,
            ["magick", operand, *arguments, "-format", r"%w %h\n", "-write", "info:",
             f"{coder}:{destination}"],
        )
        if result.returncode:
            raise ValueError("ImageMagick could not transform the reviewed image")
        expected = result.stdout.decode("ascii").splitlines()
        if arguments[0] in ("-flip", "-flop", "-rotate"):
            angle = float(arguments[1]) % 360 if arguments[0] == "-rotate" else 0
            if angle in (0, 90, 180, 270):
                dimensions = [f"{h} {w}" if angle in (90, 270) else f"{w} {h}" for _, w, h in originals]
                if dimensions != expected:
                    raise ValueError("Unexpected geometry for the reviewed orthogonal transform")

    stage("Verifying transformed image")
    with destination.open("rb") as stream:
        actual = _decode_raster_frame_records(run_process([*identify, operand], stdin=stream, timeout=180))
    if (
        len(actual) != len(originals) or any(frame[0] != coder for frame in actual)
        or [f"{width} {height}" for _, width, height in actual] != expected
    ):
        raise ValueError("Unexpected transformed format, dimensions or frame count")
    if _transform_profiles(run_process([*profile_args, str(destination)], timeout=180)) != profiles:
        raise ValueError("Transformed image did not preserve its ICC profile")
    verify_reviewed_transform(plan, [entry])
    os.chmod(destination, entry["identity"][5] & 0o7777)
    if plan["operation"] == "rotate-batch":
        os.utime(destination, ns=(entry["atime_ns"], entry["identity"][3]))


def _reviewed_resize_admitted(plan):
    return plan.get("policy") == "create" and bool(plan.get("entries"))


def execute_reviewed_image_batch(
    plan,
    *,
    progress=None,
    item_finished=None,
    cancelled=None,
):
    """Execute a qualified image batch using its reviewed publication paths.

    All output filenames are binding. No source replacement,
    late renumbering or unreviewed publication is permitted.
    """

    import os

    from kim_preview import (
        verify_plan,
        verify_entry,
        publish_reviewed_derivative,
        PostPublicationDurabilityError,
    )

    from kim_process import (
        checkpoint,
        inspection_context,
    )

    operation = plan.get("operation")
    resize = operation == "resize"
    transform = operation in ("transform", "rotate-batch")
    if transform:
        admitted = plan.get("policy") == "create"
    elif resize:
        admitted = _reviewed_resize_admitted(plan)
    else:
        admitted = ordinary_conversion_admitted(plan)
    if not admitted:
        raise ValueError("Batch is outside qualified reviewed image execution")

    if resize:
        from kim_preview import classified_plan_inventory

        sources = [entry["source"] for entry in plan["entries"] + plan["excluded_entries"]]
        classified_plan_inventory(plan, "resize", "create", plan["config"], sources)
    elif transform:
        verify_reviewed_transform(plan)
    else:
        verify_plan(plan)

    config = plan["config"]
    entries = plan["entries"]

    results = []

    def completed(result):
        results.append(result)

        if item_finished is not None:
            item_finished(result)

    index = 0
    source = ""

    def report_encoding_stage(message):
        if progress is not None and index:
            progress(
                index,
                len(entries),
                str(source),
                message,
            )

    with inspection_context(
        cancelled=cancelled,
        progress=report_encoding_stage if progress is not None else None,
    ):

        for index, entry in enumerate(entries, 1):

            if cancelled is not None and cancelled():
                break

            source = Path(entry["source"])
            target = Path(entry["target"])
            if progress is not None:
                progress(
                    index,
                    len(entries),
                    str(source),
                    "Validating reviewed source",
                )

            result = {
                "source": str(source),
                "output": str(target),
                "ok": False,
            }

            published = False

            try:
                checkpoint()
                verify_entry(entry)

                physical_parent = target.parent.resolve(
                    strict=True
                )

                from kim_process import private_stage_workspace

                with private_stage_workspace(
                    physical_parent
                ) as workspace:

                    stage_path = (
                        Path(workspace) / (
                            "output" + target.suffix if resize or transform else "output." + config["format"]
                        )
                    )

                    if progress is not None:
                        progress(
                            index,
                            len(entries),
                            str(source),
                            "Encoding and verifying output",
                        )

                    if resize:
                        encode_resized_image(source, tuple(entry["identity"][:5]), stage_path, config)
                        os.chmod(stage_path, entry["identity"][5] & 0o7777)
                    elif transform:
                        encode_reviewed_transform(plan, entry, stage_path)
                    else:
                        encode_reviewed_still_entry(entry, stage_path, config)

                    checkpoint()

                    if progress is not None:
                        progress(
                            index,
                            len(entries),
                            str(source),
                            "Publishing approved output",
                        )

                    if transform:
                        verify_reviewed_transform(plan, [entry])
                    try:
                        publish_reviewed_derivative(
                            entry,
                            stage_path,
                        )
                    except PostPublicationDurabilityError as error:
                        published = True
                        result["warning"] = str(error)
                    else:
                        published = True

                    result["ok"] = True

            except Exception as error:
                if published:
                    # Publication is irreversible. Do not
                    # report an already saved output as absent.
                    result["ok"] = True
                    result["warning"] = str(error)

                elif cancelled is not None and cancelled():
                    result["cancelled"] = True

                else:
                    result["error"] = str(error)

            completed(result)

            if result.get("cancelled"):
                break

    return results


def reviewed_image_batch_main(argv, operation):
    """Consume an approved image operation plan."""

    import json
    import os

    from kim_preview import verify_plan
    from kim_job import requires_actionable_result

    if len(argv) < 1 or (operation == "convert" and len(argv) != 1):
        return 2

    try:
        plan = json.loads(Path(argv[0]).read_text())
        if plan.get("operation") != operation:
            raise ValueError("Approved image operation does not match")
        if operation == "resize":
            from kim_preview import classified_plan_inventory

            _, geometry, resize_filter, auto_orient, *sources = argv
            config = dict(geometry=geometry, resize_filter=resize_filter, auto_orient=bool(auto_orient))
            classified_plan_inventory(plan, operation, "create", config, sources)
        elif operation in ("rotate-batch", "transform"):
            verify_reviewed_transform(plan)
        elif not ordinary_conversion_admitted(plan):
            # Already-qualified specialized Convert paths own these batches.
            return 78
        verify_plan(plan)
        action = {"resize": "Resize", "convert": "Convert", "rotate-batch": "Rotate",
                  "transform": "Flip and Flop"}[operation]
        initial = {"resize": "Resizing", "convert": "Converting", "rotate-batch": "Rotating",
                   "transform": "Transforming"}[operation]

        graphical = bool(
            os.environ.get("DISPLAY")
            or os.environ.get("WAYLAND_DISPLAY")
        )

        if not graphical:
            app = None

            if operation == "convert" and any(
                format_class(
                    entry["preview_source"]["format"]
                ) == "SVG"
                for entry in plan["entries"]
            ):
                os.environ.setdefault(
                    "QT_QPA_PLATFORM", "offscreen"
                )
                from PySide6.QtWidgets import QApplication

                app = (
                    QApplication.instance()
                    or QApplication([])
                )

            results = execute_reviewed_image_batch(plan)

        else:
            from PySide6.QtCore import QThread, Signal
            from PySide6.QtWidgets import QApplication
            from kim_job import (
                create_job_progress_dialog,
                BatchProgressController,
            )

            app = (
                QApplication.instance()
                or QApplication(sys.argv[:1])
            )

            total = len(plan["entries"])

            class Worker(QThread):
                progressed = Signal(int, int, str, str)
                item_done = Signal(object)

                def __init__(self, parent):
                    super().__init__(parent)
                    self.results = None
                    self.error = None

                def run(self):
                    try:
                        self.results = (
                            execute_reviewed_image_batch(
                                plan,
                                progress=self.progressed.emit,
                                item_finished=self.item_done.emit,
                                cancelled=self.isInterruptionRequested,
                            )
                        )
                    except Exception as error:
                        self.error = str(error)

            dialog = create_job_progress_dialog(
                f"{initial} selected images…",
                "Cancel",
                0,
                total,
            )

            dialog.setWindowTitle(f"KIMng - {action}")

            worker = Worker(dialog)

            controller = BatchProgressController(
                dialog,
                f"{action} images",
                total,
            )

            worker.progressed.connect(
                controller.progressed
            )

            worker.item_done.connect(
                controller.item_finished
            )

            controller.run(worker)

            if worker.error is not None:
                raise RuntimeError(worker.error)

            if worker.results is None:
                raise RuntimeError(
                    f"{action} ended without execution results."
                )

            results = worker.results

        from kim_job import (
            build_batch_result,
            batch_result_dialog,
            batch_result_details,
        )

        entries = (
            list(plan["entries"])
            + list(plan.get("excluded_entries", []))
        )

        stopped = (
            len(results) < len(plan["entries"])
            or any(
                result.get("cancelled")
                for result in results
            )
        )

        report = build_batch_result(
            action,
            entries,
            [
                entry["source"]
                for entry in plan["entries"]
            ],
            results,
            stopped=stopped,
        )

        if requires_actionable_result(
            failed=report["failed"],
            diagnostics=report["groups"]["diagnostic"],
        ):
            if graphical:
                batch_result_dialog(report).exec()
            else:
                from kim_job import batch_result_rows

                for label, count in batch_result_rows(report):
                    print(f"{label}: {count}", file=sys.stderr)
                print(batch_result_details(report), file=sys.stderr)

        if report["failed"]:
            return 1

        if (
            len(results) < len(plan["entries"])
            or any(
                result.get("cancelled")
                for result in results
            )
        ):
            return 130

        return 0

    except Exception as error:
        print(str(error), file=sys.stderr)
        return 1


def main(argv):
    if argv[:1] == ["ordinary-convert-batch"]:
        return reviewed_image_batch_main(argv[1:], "convert")

    if argv[:1] == ["reviewed-resize-batch"]:
        return reviewed_image_batch_main(argv[1:], "resize")

    if argv[:1] == ["reviewed-transform-batch"] and len(argv) == 3:
        return reviewed_image_batch_main(argv[2:], argv[1])

    if argv[:1] == ["staged-resize"]:
        return staged_resize_main(argv[1:])

    if argv[:1] == ["staged-convert"]:
        return staged_conversion_main(argv[1:])

    match argv:
        case ["encoding-data"]:
            for kind, values in _encoding_data().items():
                for key, value in values.items():
                    print(kind, key, value, sep="\t")
            return 0
        case ["supports", coder, operation]:
            registry = FormatRegistry.parse(sys.stdin.read())
            return 0 if conversion_coder_supported(
                registry, coder, operation
            ) else 1
        case ["jpeg", scan, optimize, quality] if scan in ("", "Plane", "None") and optimize in ("true", "false"):
            options = jpeg_options(scan, optimize=optimize == "true", quality=quality or None)
            if options:
                print(*options, sep="\n")
            return 0
        case _:
            return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except EncodingDataError as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from None
