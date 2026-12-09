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
            source, expected_identity,
            descriptive_sef=False,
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
    import os
    from kim_process import open_inspection_fd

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

    with os.fdopen(open_inspection_fd(stage_path), "rb") as stream:
        completed = inspect_image_descriptor(
            stream.fileno(),
            fields='%m %w %h %n\\n',
            full_decode=True,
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

    from kim_process import source_token

    inspection_target = Path(destination)

    result = inspect_image_source(
        inspection_target,
        source_token(inspection_target.lstat()),
        fields="%[colorspace]",
        full_decode=True,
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


def _decode_image_descriptor(
    fd,
    *,
    fields="%m|%w|%h\n",
    full_decode=False,
    operand="-",
    limits=(),
    env=None,
    timeout=180,
    regard_warnings=True,
):
    """Inspect an already protected, caller-owned image descriptor.

    The caller retains responsibility for descriptor identity,
    source identity and operation-specific eligibility.

    Every general ImageMagick image inspection uses this transport.
    The descriptor remains open for subsequent container validation.
    """
    import os
    from kim_process import checkpoint, run_process

    checkpoint()

    import fcntl

    if not hasattr(os, "O_NOATIME"):
        raise ValueError(
            "Protected image inspection is unavailable"
        )

    if not (
        fcntl.fcntl(fd, fcntl.F_GETFL)
        & os.O_NOATIME
    ):
        raise ValueError(
            "Image inspection requires a protected O_NOATIME descriptor"
        )

    arguments = ["magick", "identify", *limits]

    if regard_warnings:
        arguments.append("-regard-warnings")

    arguments.extend((
        "+ping" if full_decode else "-ping",
        "-format", fields,
        operand,
    ))

    with os.fdopen(
        os.dup(fd), "rb", buffering=0
    ) as stream:
        stream.seek(0)

        result = run_process(
            arguments,
            stdin=stream,
            timeout=timeout,
            env=env,
        )

    checkpoint()
    return result


# Cache only compatible header observations, not complete
# pixel verification or operation-specific eligibility.
from collections import OrderedDict as _InspectionCache
from threading import RLock as _InspectionLock

_IMAGE_OBSERVATIONS = _InspectionCache()
_IMAGE_OBSERVATION_LOCK = _InspectionLock()
_IMAGE_OBSERVATION_LIMIT = 1024

_OBSERVATION_FIELDS = (
    "%m", "%w", "%h", "%n", "%[orientation]",
)

_OBSERVATION_FORMAT = "|".join(_OBSERVATION_FIELDS) + "\n"

# Explicit compatible output projections. Other formats
# retain their existing decoder behavior.
_OBSERVATION_PROJECTIONS = {
    "%m|%w|%h\n": (0, 1, 2),
    "%m|%w|%h|%[orientation]\n": (0, 1, 2, 4),
    "%m|%w|%h|%n\n": (0, 1, 2, 3),
    "%m|%w|%h|%n|%[orientation]\n": (0, 1, 2, 3, 4),
    "%m %w %h %n\n": (0, 1, 2, 3),
    "%m %w %h\n": (0, 1, 2),
    "%w|%h|%[orientation]\n": (1, 2, 4),
    "%w %h": (1, 2),
}


def inspect_image_descriptor(
    fd,
    *,
    fields="%m|%w|%h\n",
    full_decode=False,
    operand="-",
    limits=(),
    env=None,
    timeout=180,
    regard_warnings=True,
):
    """Return protected image observations or qualified full decoding.

    Compatible header queries share a bounded identity-bound
    observation. Full decoding and restricted/custom decoder
    requests always execute their own required qualification.
    """
    import fcntl
    import os
    import stat
    import subprocess

    from kim_process import checkpoint

    checkpoint()

    if not (
        hasattr(os, "O_NOATIME")
        and fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_NOATIME
    ):
        raise ValueError(
            "Image inspection requires a protected O_NOATIME descriptor"
        )

    # ImageMagick accepts either a literal newline or the
    # escaped newline in an identify format string.
    normalized = fields.replace("\\n", "\n")

    projection = _OBSERVATION_PROJECTIONS.get(normalized)

    options = dict(
        fields=fields,
        full_decode=full_decode,
        operand=operand,
        limits=limits,
        env=env,
        timeout=timeout,
        regard_warnings=regard_warnings,
    )

    if (
        projection is None
        or full_decode
        or operand != "-"
        or limits
        or env is not None
        or not regard_warnings
    ):
        return _decode_image_descriptor(fd, **options)

    def descriptor_stamp():
        info = os.fstat(fd)

        if not stat.S_ISREG(info.st_mode):
            raise ValueError(
                "Image inspection requires a regular file"
            )

        return (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
            info.st_mode,
            info.st_uid,
            info.st_gid,
            info.st_nlink,
        )

    expected = descriptor_stamp()

    with _IMAGE_OBSERVATION_LOCK:
        observed = _IMAGE_OBSERVATIONS.get(expected)

        if observed is not None:
            _IMAGE_OBSERVATIONS.move_to_end(expected)

    if observed is None:
        result = _decode_image_descriptor(
            fd,
            fields=_OBSERVATION_FORMAT,
            timeout=timeout,
        )

        if descriptor_stamp() != expected:
            raise ValueError(
                "Source changed during image observation"
            )

        if result.returncode or result.stderr:
            # Preserve the previous diagnostic behavior
            # when the expanded observation is unsupported.
            return _decode_image_descriptor(fd, **options)

        try:
            records = tuple(
                tuple(line.split("|"))
                for line in result.stdout.decode(
                    "ascii"
                ).splitlines()
            )

            if not records or len(records) > 10000:
                raise ValueError("Invalid frame inventory")

            for record in records:
                if (
                    len(record) != 5
                    or not record[0].isalnum()
                    or any(
                        not value.isdecimal()
                        or int(value) <= 0
                        for value in record[1:4]
                    )
                    or record[4] not in (
                        "Undefined",
                        "TopLeft", "TopRight",
                        "BottomRight", "BottomLeft",
                        "LeftTop", "RightTop",
                        "RightBottom", "LeftBottom",
                    )
                ):
                    raise ValueError(
                        "Invalid expanded image observation"
                    )

        except (UnicodeError, ValueError):
            return _decode_image_descriptor(fd, **options)

        observed = records

        # Avoid retaining huge frame inventories in memory.
        # The invocation's existing Resize cache can still
        # retain those observations where necessary.
        if len(observed) <= 64:
            with _IMAGE_OBSERVATION_LOCK:
                _IMAGE_OBSERVATIONS[expected] = observed
                _IMAGE_OBSERVATIONS.move_to_end(expected)

                while (
                    len(_IMAGE_OBSERVATIONS)
                    > _IMAGE_OBSERVATION_LIMIT
                ):
                    _IMAGE_OBSERVATIONS.popitem(last=False)

    checkpoint()

    if descriptor_stamp() != expected:
        raise ValueError(
            "Source changed since image observation"
        )

    separator = "|" if "|" in normalized else " "

    projected = "\n".join(
        separator.join(
            record[index]
            for index in projection
        )
        for record in observed
    )

    if normalized.endswith("\n"):
        projected += "\n"

    return subprocess.CompletedProcess(
        args=("magick", "identify", "<shared image observation>"),
        returncode=0,
        stdout=projected.encode("ascii"),
        stderr=b"",
    )




def inspect_image_source(
    source,
    expected_identity,
    *,
    fields="%m|%w|%h\n",
    full_decode=False,
    operand="-",
    limits=(),
    env=None,
    timeout=180,
    regard_warnings=True,
):
    """Shared identity-verified decoder boundary for selected images."""
    import os
    from kim_process import (
        checkpoint,
        open_inspection_fd,
        source_token,
        check_source,
    )

    source = Path(source)
    expected = tuple(expected_identity[:5])

    checkpoint()
    check_source(source, expected)

    fd = open_inspection_fd(source)

    try:
        if source_token(os.fstat(fd)) != expected:
            raise ValueError(
                "Source changed before image inspection"
            )

        result = inspect_image_descriptor(
            fd,
            fields=fields,
            full_decode=full_decode,
            operand=operand,
            limits=limits,
            env=env,
            timeout=timeout,
            regard_warnings=regard_warnings,
        )

        if source_token(os.fstat(fd)) != expected:
            raise ValueError(
                "Source changed during image inspection"
            )
    finally:
        os.close(fd)

    check_source(source, expected)
    checkpoint()

    return result


def inspect_pdf_raster(path):
    """Inspect a private PDF-derived image using the shared decoder."""
    import subprocess
    from pathlib import Path
    from kim_process import source_token

    path = Path(path)

    observation = inspect_image_source(
        path,
        source_token(path.lstat()),
        fields="%m %w %h",
        regard_warnings=False,
        timeout=180,
    )

    return subprocess.CompletedProcess(
        args=observation.args,
        returncode=observation.returncode,
        stdout=observation.stdout.decode(
            "utf-8", errors="replace"
        ),
        stderr=observation.stderr.decode(
            "utf-8", errors="replace"
        ),
    )



def inspect_protected_image(
    source,
    expected_identity,
    *,
    full_decode=False,
    include_orientation=False,
    timeout=180,
):
    """Inspect an identity-bound image through protected stdin.

    Ordinary callers receive format, width and height records.
    Orientation-aware callers receive a fourth field.

    Header observations never imply that all pixels were decoded.
    Full decoding remains an explicit qualification requirement.
    """

    import tempfile

    if (
        not include_orientation
        and protected_jxl_signature(source, expected_identity)
    ):
        with tempfile.TemporaryDirectory(
            prefix="kimng-jxl-inspection."
        ) as temporary:
            raster = Path(temporary) / "decoded.png"

            width, height = decode_reference_jxl(
                source, expected_identity, raster, timeout
            )

            return (("JXL", width, height),)


    output_format = (
        "%m|%w|%h|%[orientation]\\n"
        if include_orientation
        else "%m|%w|%h\\n"
    )

    result = inspect_image_source(
        source,
        expected_identity,
        fields=output_format,
        full_decode=full_decode,
        timeout=timeout,
    )

    if (
        result.returncode
        and Path(source).suffix.lower() in (
            ".tga", ".icb", ".vda", ".vst"
        )
    ):
        result = inspect_image_source(
            source,
            expected_identity,
            fields=output_format,
            full_decode=full_decode,
            operand="TGA:-",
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

    if not include_orientation:
        return parse_decoded_image_records(
            result.stdout
        )

    records = []

    for line in result.stdout.decode("ascii").splitlines():
        fields = line.split("|")

        if len(fields) != 4:
            raise ValueError(
                "Invalid orientation-aware image observation"
            )

        coder, width, height = parse_decoded_image_records(
            "|".join(fields[:3])
        )[0]

        orientation = fields[3]

        if orientation not in (
            "Undefined",
            "TopLeft", "TopRight",
            "BottomRight", "BottomLeft",
            "LeftTop", "RightTop",
            "RightBottom", "LeftBottom",
        ):
            raise ValueError(
                "Unrecognized image orientation"
            )

        records.append(
            (coder, width, height, orientation)
        )

        if len(records) > 10000:
            raise ValueError(
                "Excessive source frame count"
            )

    if not records:
        raise ValueError(
            "Decoder returned no image observations"
        )

    return tuple(records)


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

    check_source(source, expected_identity)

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

    opaque_bg = _resolved_opaque_background(config)
    if coder in ("JPEG", "BMP"):
        background = (
            "-background", opaque_bg,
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




def _resolved_opaque_background(config=None):
    """Resolve only the reviewed value or a fixed legacy default."""
    import re

    raw = (config or {}).get("background", "#FFFFFF")

    if not isinstance(raw, str) or not re.fullmatch(
        r"#[0-9A-Fa-f]{6}", raw
    ):
        raise ValueError("Invalid reviewed transparency background.")

    return raw.upper()


_CONVERT_OPAQUE_BACKGROUND_FORMATS = frozenset({
    "jpeg", "jpg", "jpe", "jfif",
    "bmp", "bmp2", "bmp3", "dib",
    "pdf", "ppm", "pgm", "pbm", "pnm",
})

_CONVERT_ICC_BEARING_FORMATS = frozenset({
    "jp2", "jxl", "avif", "heic", "heif",
    "png", "webp", "gif", "gif87", "apng",
    "jpg", "jpeg", "jpe", "jfif",
    "tif", "tiff", "tiff64",
})

_CONVERT_MULTIFRAME_DOCUMENT_OUTPUTS = frozenset({
    "tif", "tiff", "tiff64", "pdf", "ico", "cur",
})

_CONVERT_PNM_CLASSES = frozenset({
    "PBM", "PGM", "PPM", "PAM",
})

_CONVERT_SPECIALIZED_STILL_OUTPUTS = (
    ORDINARY_CONVERSION_OUTPUTS
    | frozenset({
        "pdf", "j2k", "jpc",
        "bmp2", "bmp3", "gif87", "tiff64",
        "png00", "png8", "png24", "png32", "png48", "png64",
        "ppm", "pgm", "pbm", "pnm",
        "tga", "ico", "cur",
    })
)

_CONVERT_FORMAT_RE = re.compile(r"^[a-z0-9]+$")


def _validate_conversion_config(config):
    """Validate Convert configuration invariants before entry admission."""
    if not isinstance(config, dict):
        raise ValueError("Missing conversion configuration.")

    fmt = str(config.get("format", "")).strip().lower()
    if not fmt or not _CONVERT_FORMAT_RE.fullmatch(fmt):
        raise ValueError("Invalid conversion output format.")
    if fmt in ("psd", "psb"):
        raise ValueError(
            "Photoshop documents are read-only inputs; "
            "choose JPEG, PNG, TIFF or PDF output."
        )

    bmp5 = config.get("bmp5") in ("true", True)
    if bmp5 and fmt != "bmp":
        raise ValueError("Convert: --bmp5 is valid only with BMP output.")

    jpeg_scan = str(config.get("jpeg_scan", ""))
    jpeg_optimize = config.get("jpeg_optimize") in ("true", True)
    if jpeg_scan not in ("", "Plane", "None"):
        raise ValueError("Invalid JPEG scan mode.")
    if (jpeg_scan or jpeg_optimize) and fmt not in ("jpg", "jpeg", "jpe", "jfif"):
        raise ValueError(
            "JPEG scan and optimization options require JPEG output."
        )

    jp2_mode = str(config.get("jp2_mode", ""))
    if jp2_mode not in ("", "lossless", "lossy"):
        raise ValueError("JPEG 2000 mode must be lossless or lossy.")
    if fmt in ("j2k", "jpc") and jp2_mode not in ("", "lossy"):
        raise ValueError(
            "JPEG 2000 mode options apply only to JP2 output."
        )
    if fmt in ("jp2", "j2k", "jpc"):
        raw_quality = str(config.get("jp2_quality", "75")).strip()
        if not raw_quality.isdigit() or not 1 <= int(raw_quality) <= 100:
            raise ValueError(
                "JPEG 2000 lossy quality must be between 1 and 100."
            )

    strip_metadata = config.get("strip_metadata") in ("true", True)
    if strip_metadata and fmt != "pdf":
        raise ValueError(
            "Metadata stripping is available only for PSD to PDF conversion."
        )

    return fmt, bmp5, strip_metadata


def classify_conversion_entry(entry, config):
    """Explicitly classify one reviewed Convert entry into its qualified path.

    Rejection by one execution category never grants admission to another.
    """
    from kim_preview import conversion_rules, split_name

    fmt, _bmp5, strip_metadata = _validate_conversion_config(config)

    if (
        entry.get("status") != "change"
        or entry.get("publication") != "create"
        or entry.get("target") == entry.get("source")
        or entry.get("destination", {}).get("entry") is not None
    ):
        raise ValueError("Conversion entry is not a qualified create-only change.")

    facts = entry.get("preview_source")
    if not isinstance(facts, dict):
        raise ValueError("Conversion entry is missing inspected source facts.")

    raw_source_format = str(facts.get("format", "")).strip()
    frames = facts.get("frames")
    width = facts.get("width")
    height = facts.get("height")
    animated = bool(facts.get("animated"))

    if (
        not raw_source_format
        or type(frames) is not int or frames <= 0
        or type(width) is not int or width <= 0
        or type(height) is not int or height <= 0
    ):
        raise ValueError("Conversion entry has invalid inspected dimensions or frames.")

    source_format = format_class(raw_source_format)
    output_class = format_class(fmt)
    is_psd = bool(entry.get("psd"))
    is_svg_ext = Path(entry["source"]).suffix.lower() == ".svg"

    if is_psd != (source_format == "PSD"):
        raise ValueError("Conversion entry PSD classification mismatch.")
    if source_format == "SVG" and (not is_svg_ext or is_psd):
        raise ValueError("Conversion entry SVG classification mismatch.")
    if strip_metadata and (fmt != "pdf" or not is_psd or is_svg_ext):
        raise ValueError(
            "Metadata stripping is available only for PSD to PDF conversion."
        )

    # JPEG XL is strictly isolated to qualified still-image execution.
    if output_class == "JXL" or source_format == "JXL":
        if (
            frames == 1
            and not animated
            and not strip_metadata
            and source_format in ORDINARY_CONVERSION_CODERS
            and fmt in ORDINARY_CONVERSION_OUTPUTS
        ):
            return "ordinary_still"
        raise ValueError(
            "JPEG XL conversion requires qualified still-image execution."
        )

    _, ext = split_name(entry["source"])
    rule_state = conversion_rules(
        raw_source_format,
        frames,
        animated and source_format == "PNG",
        animated and source_format == "WEBP",
        config,
        ext[1:] if ext.startswith(".") else ext,
    )
    if rule_state != "change":
        raise ValueError("Conversion entry is not eligible for execution.")

    # 1. Qualified ordinary still-image conversion.
    if (
        fmt in ORDINARY_CONVERSION_OUTPUTS
        and not strip_metadata
        and frames == 1
        and not animated
        and source_format in (ORDINARY_CONVERSION_CODERS | {"SVG", "PSD"})
    ):
        return "ordinary_still"

    # 2. Qualified PSD to PDF conversion.
    if fmt == "pdf" and is_psd and frames == 1 and not animated:
        return "psd_pdf"

    # 3. Qualified animated preservation paths.
    if fmt == "apng":
        if (source_format == "PNG" and animated) or (
            source_format == "GIF" and frames > 1
        ):
            return "animated_apng"
        raise ValueError(
            "APNG output requires an animated PNG or animated GIF source."
        )

    if source_format == "GIF" and frames > 1 and fmt == "gif":
        return "animated_gif"

    if source_format == "WEBP" and (frames > 1 or animated) and fmt == "webp":
        return "animated_webp"

    # 4. Qualified multi-frame non-animated document conversion.
    if (
        frames > 1
        and not animated
        and source_format not in ("GIF", "WEBP", "AVIF", "HEIC", "JXL")
        and fmt in _CONVERT_MULTIFRAME_DOCUMENT_OUTPUTS
    ):
        return "multiframe_document"

    # 5. Qualified SVG specialized conversion (e.g. PDF, JP2 variants, PNM).
    if (
        source_format == "SVG"
        and frames == 1
        and not animated
        and fmt in _CONVERT_SPECIALIZED_STILL_OUTPUTS
    ):
        return "svg_specialized"

    # 6. Qualified specialized still-image conversion (HEIC/GIF/other sources,
    #    or PDF / specialized still outputs).
    if (
        frames == 1
        and not animated
        and fmt in _CONVERT_SPECIALIZED_STILL_OUTPUTS
    ):
        return "specialized_still"

    raise ValueError(
        f"Unqualified conversion path: {source_format} to {fmt.upper()}."
    )


def admit_conversion_plan(plan):
    """Validate a create-only Convert plan and return per-entry categories."""
    if (
        plan.get("operation") != "convert"
        or plan.get("policy") != "create"
        or not plan.get("entries")
    ):
        raise ValueError("Expected a reviewed create-only Convert plan.")

    config = plan.get("config", {})
    _validate_conversion_config(config)

    categories = []
    for entry in plan["entries"]:
        categories.append(classify_conversion_entry(entry, config))
    return categories


def _verify_encoded_frames(
    stage_path,
    expected_format,
    expected_dimensions,
    *,
    timeout=60,
):
    """Fully decode every frame of a staged output and verify format and geometry."""
    import os
    from kim_process import open_inspection_fd
    from kim_process import checkpoint, run_process

    checkpoint()
    stage_path = Path(stage_path)

    if not stage_path.is_file() or stage_path.stat().st_size <= 0:
        raise ValueError("Encoder produced no output.")

    with os.fdopen(open_inspection_fd(stage_path), "rb") as stream:
        completed = inspect_image_descriptor(
            stream.fileno(),
            fields='%m|%w|%h\\n',
            full_decode=True,
            timeout=timeout,
        )

    if completed.returncode:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(detail or "Encoded output failed full-decode verification.")

    records = parse_decoded_image_records(completed.stdout)
    if len(records) != len(expected_dimensions):
        raise ValueError(
            f"Encoded frame count mismatch (expected {len(expected_dimensions)}, "
            f"got {len(records)})."
        )

    expected_upper = expected_format.upper()
    expected_class = format_class(expected_upper)

    for (actual_fmt, width, height), (exp_w, exp_h) in zip(
        records, expected_dimensions
    ):
        if (width, height) != (exp_w, exp_h):
            raise ValueError(
                f"Encoded frame dimensions mismatch (expected {exp_w}x{exp_h}, "
                f"got {width}x{height})."
            )
        actual_class = format_class(actual_fmt)
        if expected_upper == "PNM":
            if actual_class not in _CONVERT_PNM_CLASSES:
                raise ValueError(
                    f"Encoded PNM output format mismatch (got {actual_fmt!r})."
                )
        elif actual_class != expected_class:
            raise ValueError(
                f"Encoded output format mismatch (expected {expected_class}, "
                f"got {actual_fmt!r})."
            )

    checkpoint()


def _verify_bmp5_header(stage_path):
    """Verify BMP version 5 file signature and 124-byte BITMAPV5HEADER."""
    with Path(stage_path).open("rb") as stream:
        header = stream.read(18)
    if (
        len(header) != 18
        or header[:2] != b"BM"
        or int.from_bytes(header[14:18], "little") != 124
    ):
        raise ValueError("Encoded output is not a BMP version 5 image.")


def _prepare_svg_raster(source, expected_identity, expected_dims, workspace_dir):
    """Render an SVG source through protected fd inspection into workspace staging."""
    import os
    from kim_process import open_inspection_fd, source_token
    from kim_svg import conversion_raster

    fd = open_inspection_fd(source)
    try:
        if source_token(os.fstat(fd)) != expected_identity:
            raise ValueError("SVG changed before rendering.")
        width, height, payload = conversion_raster(source, fd)
        if source_token(os.fstat(fd)) != expected_identity:
            raise ValueError("SVG changed during rendering.")
    finally:
        os.close(fd)

    if (width, height) != expected_dims:
        raise ValueError("SVG raster dimensions changed after review.")

    raster = Path(workspace_dir) / "source-raster.png"
    with raster.open("xb") as stream:
        stream.write(payload)
    return raster, source_token(raster.lstat())


def _prepare_psd_composite(source, expected_identity, workspace_dir):
    """Normalize a verified PSD source to sRGB composite in workspace staging."""
    import os
    from kim_process import has_psd_signature, open_inspection_fd, source_token
    from kim_psd_source import normalize

    fd = open_inspection_fd(source)
    try:
        if source_token(os.fstat(fd)) != expected_identity:
            raise ValueError("PSD changed before normalization.")
        if not has_psd_signature(fd):
            raise ValueError("Source does not have a valid Photoshop signature.")
        pixels = Path(
            normalize(
                source,
                Path(workspace_dir) / "photoshop",
                rgb=True,
                source_fd=fd,
            )
        )
        if source_token(os.fstat(fd)) != expected_identity:
            raise ValueError("PSD changed during normalization.")
    finally:
        os.close(fd)

    if pixels == Path(source):
        raise ValueError("Photoshop source was not normalized.")

    return pixels, source_token(pixels.lstat())


def _explicit_convert_coder(fmt):
    """Return the exact ImageMagick coder prefix for a specialized output format."""
    fmt_lower = fmt.lower()
    if fmt_lower in ("dib", "jfif", "heif"):
        return output_coder(fmt_lower)
    if fmt_lower in (
        "jp2", "j2k", "jpc", "bmp2", "bmp3", "gif87", "tiff64",
        "png00", "png8", "png24", "png32", "png48", "png64",
        "pdf", "ppm", "pgm", "pbm", "pnm", "tga", "ico", "cur",
    ):
        return fmt_lower.upper()
    return format_class(fmt_lower)


def _encode_psd_to_pdf(entry, destination, config, *, timeout=180):
    """Encode a verified Photoshop source to a single-page 72 PPI sRGB PDF."""
    from kim_process import check_source, checkpoint

    source = Path(entry["source"])
    destination = Path(destination)
    expected = tuple(entry["identity"][:5])
    facts = entry["preview_source"]
    expected_dims = (facts["width"], facts["height"])

    check_source(source, expected)
    checkpoint()

    pixels, pixel_identity = _prepare_psd_composite(
        source, expected, destination.parent
    )

    opaque_bg = _resolved_opaque_background(config)
    checkpoint()
    result = run_protected_image_encoder(
        pixels,
        pixel_identity,
        [
            "magick",
            "-",
            "-background", opaque_bg,
            "-alpha", "remove",
            "-alpha", "off",
            "-units", "PixelsPerInch",
            "-density", "72",
            "-strip",
            f"PDF:{destination}",
        ],
        timeout=timeout,
    )
    checkpoint()

    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(detail or "PSD to PDF encoder failed.")

    _verify_encoded_frames(destination, "PDF", [expected_dims], timeout=timeout)
    check_source(source, expected)
    checkpoint()


def _encode_specialized_still(entry, destination, config, *, timeout=180):
    """Encode and fully validate a specialized still-image conversion."""
    from kim_process import check_source, checkpoint, source_token

    source = Path(entry["source"])
    destination = Path(destination)
    expected = tuple(entry["identity"][:5])
    facts = entry["preview_source"]
    expected_dims = (facts["width"], facts["height"])
    source_format = format_class(facts["format"])

    fmt, bmp5, _strip_metadata = _validate_conversion_config(config)
    output_class = format_class(fmt)

    if output_class == "JXL" or source_format == "JXL":
        raise ValueError("JPEG XL cannot enter specialized ImageMagick encoding.")

    check_source(source, expected)
    checkpoint()

    if protected_jxl_signature(source, expected):
        raise ValueError("JPEG XL source requires qualified still-image execution.")

    pixels = source
    pixel_identity = expected
    is_svg = source_format == "SVG"
    is_psd = bool(entry.get("psd"))

    if is_svg:
        pixels, pixel_identity = _prepare_svg_raster(
            source, expected, expected_dims, destination.parent
        )
    elif is_psd:
        pixels, pixel_identity = _prepare_psd_composite(
            source, expected, destination.parent
        )
    else:
        source_records = inspect_protected_image(
            source, expected, timeout=timeout
        )
        if len(source_records) != 1:
            raise ValueError("Specialized still conversion requires one source frame.")
        actual_in_fmt, width, height = source_records[0]
        actual_format = format_class(actual_in_fmt)

        if actual_format != source_format:
            raise ValueError("Source format differs from reviewed classification.")

        if (width, height) != expected_dims:
            raise ValueError("Source dimensions differ from inspected dimensions.")

        verify_still_container(source, expected, actual_format)
        check_source(source, expected)

    source_profile = b""
    if fmt in _CONVERT_ICC_BEARING_FORMATS and not is_svg and not is_psd:
        source_profile = inspect_protected_icc(
            pixels, pixel_identity, timeout=timeout
        )

    background = ()
    opaque_bg = _resolved_opaque_background(config)
    if fmt in _CONVERT_OPAQUE_BACKGROUND_FORMATS:
        background = (
            "-background", opaque_bg,
            "-alpha", "remove",
            "-alpha", "off",
        )

    jpeg_scan = str(config.get("jpeg_scan", ""))
    jpeg_optimize = config.get("jpeg_optimize") in ("true", True)
    flags = jpeg_options(jpeg_scan, optimize=jpeg_optimize)

    if bmp5:
        flags.extend(("-define", "bmp:format=bmp5"))

    if fmt == "jp2":
        jp2_mode = str(config.get("jp2_mode", "")) or "lossy"
        if jp2_mode == "lossless":
            flags.extend(encoder_definition("jp2-lossless"))
        else:
            flags.extend(("-quality", str(int(config.get("jp2_quality", 75)))))

    coder = _explicit_convert_coder(fmt)
    checkpoint()
    result = run_protected_image_encoder(
        pixels,
        pixel_identity,
        [
            "magick",
            "-",
            *background,
            *flags,
            f"{coder}:{destination}",
        ],
        timeout=timeout,
    )
    checkpoint()

    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(detail or "Conversion encoder failed.")

    if source_profile:
        retain_exact_icc_profile(
            destination,
            source_profile,
            allow_restore=(
                fmt == "jp2" or output_class in ("JPEG", "PNG", "JP2")
            ),
            timeout=timeout,
        )

    _verify_encoded_frames(destination, fmt, [expected_dims], timeout=timeout)

    if output_class in ("PNG", "WEBP"):
        verify_still_container(
            destination,
            source_token(destination.lstat()),
            output_class,
        )

    if bmp5:
        _verify_bmp5_header(destination)

    check_source(source, expected)
    checkpoint()


def _encode_animated_gif(entry, destination, config, *, timeout=180):
    """Encode and validate animated GIF preservation (frames, timing, loops, ICC)."""
    from kim_process import check_source, checkpoint, run_process

    source = Path(entry["source"])
    destination = Path(destination)
    expected = tuple(entry["identity"][:5])

    check_source(source, expected)
    checkpoint()

    source_records = inspect_protected_image(source, expected, timeout=timeout)
    if len(source_records) <= 1 or any(
        format_class(fmt) != "GIF" for fmt, _, _ in source_records
    ):
        raise ValueError("Animated GIF conversion requires a multi-frame GIF source.")
    expected_dims = [(w, h) for _, w, h in source_records]

    anim_before_res = inspect_image_source(
        source,
        expected,
        fields="%T|%D|%W|%H|%X|%Y\\n",
        full_decode=True,
        timeout=timeout,
    )
    if anim_before_res.returncode:
        raise ValueError("Cannot inspect source GIF animation timing.")
    anim_before = anim_before_res.stdout.decode("ascii", errors="replace").strip()
    if not anim_before:
        raise ValueError("Missing source GIF animation metadata.")

    loops_before_res = run_protected_image_encoder(
        source,
        expected,
        ["exiftool", "-s3", "-AnimationIterations", "-"],
        timeout=timeout,
    )
    if loops_before_res.returncode:
        raise ValueError("Cannot inspect source GIF iteration count.")
    loops_before = loops_before_res.stdout.decode("utf-8", errors="replace").strip()

    source_profile = inspect_protected_icc(source, expected, timeout=timeout)

    checkpoint()
    enc = run_protected_image_encoder(
        source,
        expected,
        ["magick", "-", f"GIF:{destination}"],
        timeout=timeout,
    )
    checkpoint()
    if enc.returncode:
        detail = enc.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(detail or "Animated GIF encoder failed.")

    if source_profile:
        retain_exact_icc_profile(
            destination, source_profile, allow_restore=False, timeout=timeout
        )

    _verify_encoded_frames(destination, "GIF", expected_dims, timeout=timeout)

    from kim_process import source_token

    anim_after_res = inspect_image_source(
        destination,
        source_token(destination.lstat()),
        fields="%T|%D|%W|%H|%X|%Y\\n",
        full_decode=True,
        timeout=timeout,
    )
    if anim_after_res.returncode:
        raise ValueError("Cannot validate output GIF animation timing.")
    anim_after = anim_after_res.stdout.decode("ascii", errors="replace").strip()
    if anim_after != anim_before:
        raise ValueError("Encoded GIF animation timing, disposal, or geometry changed.")

    loops_after_res = run_process(
        ["exiftool", "-s3", "-AnimationIterations", "--", str(destination)],
        timeout=timeout,
    )
    if loops_after_res.returncode:
        raise ValueError("Cannot validate output GIF iteration count.")
    loops_after = loops_after_res.stdout.decode("utf-8", errors="replace").strip()
    if loops_after != loops_before:
        raise ValueError("Encoded GIF iteration count changed.")

    check_source(source, expected)
    checkpoint()


def _encode_animated_webp(entry, destination, config, *, timeout=180):
    """Encode and validate animated WebP preservation (VP8X, ANIM, ANMF, ICC)."""
    import os
    from kim_process import (
        check_source,
        checkpoint,
        open_inspection_fd,
        source_token,
        webp_animation_signature,
    )

    source = Path(entry["source"])
    destination = Path(destination)
    expected = tuple(entry["identity"][:5])

    check_source(source, expected)
    checkpoint()

    source_records = inspect_protected_image(source, expected, timeout=timeout)
    if not source_records or any(
        format_class(fmt) != "WEBP" for fmt, _, _ in source_records
    ):
        raise ValueError("Animated WebP conversion requires a WebP source.")
    expected_dims = [(w, h) for _, w, h in source_records]

    fd = open_inspection_fd(source)
    try:
        if source_token(os.fstat(fd)) != expected:
            raise ValueError("WebP source changed before animation inspection.")
        status_before, sig_before = webp_animation_signature(fd)
    finally:
        os.close(fd)

    if status_before != 0 or not sig_before:
        raise ValueError("Source is not a valid animated WebP container.")

    source_profile = inspect_protected_icc(source, expected, timeout=timeout)

    checkpoint()
    enc = run_protected_image_encoder(
        source,
        expected,
        ["magick", "-", f"WEBP:{destination}"],
        timeout=timeout,
    )
    checkpoint()
    if enc.returncode:
        detail = enc.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(detail or "Animated WebP encoder failed.")

    if source_profile:
        retain_exact_icc_profile(
            destination, source_profile, allow_restore=False, timeout=timeout
        )

    _verify_encoded_frames(destination, "WEBP", expected_dims, timeout=timeout)

    out_fd = open_inspection_fd(destination)
    try:
        status_after, sig_after = webp_animation_signature(out_fd)
    finally:
        os.close(out_fd)

    if status_after != 0 or sig_after != sig_before:
        raise ValueError(
            "Encoded WebP animation container (VP8X/ANIM/ANMF) changed."
        )

    check_source(source, expected)
    checkpoint()


def _parse_ffprobe_kv(data):
    values = {}
    for line in data.decode("utf-8", errors="replace").splitlines():
        if "=" in line:
            key, val = line.split("=", 1)
            values[key.strip()] = val.strip()
    return values


def _parse_packet_durations(data):
    """Parse ffprobe csv packet pts_time,duration_time lines into ms list and final_delay."""
    durations_ms = []
    final_delay = ""
    float_re = re.compile(r"^[0-9]+(?:\.[0-9]+)?$")
    for raw in data.decode("ascii", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split(",")
        dur = parts[1].strip() if len(parts) >= 2 else parts[0].strip()
        if not float_re.fullmatch(dur):
            raise ValueError("Invalid or missing animation packet duration.")
        durations_ms.append(round(float(dur) * 1000))
        final_delay = dur
    if len(durations_ms) < 2 or not final_delay:
        raise ValueError("Insufficient animation packet timing records.")
    return durations_ms, final_delay


def _encode_animated_apng(entry, destination, config, *, timeout=180):
    """Encode and validate APNG output from animated PNG or animated GIF."""
    import os
    import shutil
    from kim_process import (
        _apng_result,
        check_source,
        checkpoint,
        open_inspection_fd,
        run_process,
        source_token,
    )

    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise ValueError("APNG conversion requires ffmpeg and ffprobe.")

    source = Path(entry["source"])
    destination = Path(destination)
    expected = tuple(entry["identity"][:5])
    facts = entry["preview_source"]
    source_format = format_class(facts["format"])

    check_source(source, expected)
    checkpoint()

    apng_sig_before = None
    packet_durations_before = None
    apng_loop = 1

    if source_format == "PNG":
        demuxer = "apng"
        fd = open_inspection_fd(source)
        try:
            if source_token(os.fstat(fd)) != expected:
                raise ValueError("APNG source changed before inspection.")
            plays = _apng_result(fd, "apng-plays")
            apng_sig_before = _apng_result(fd, "apng-signature")
        finally:
            os.close(fd)

        if plays is None or not apng_sig_before:
            raise ValueError("APNG animation could not be safely inspected.")
        apng_loop = int(plays)

        probe_res = run_protected_image_encoder(
            source,
            expected,
            [
                "ffprobe", "-v", "error", "-f", "apng",
                "-select_streams", "v:0", "-count_frames",
                "-show_entries", "stream=codec_name,width,height,nb_read_frames",
                "-of", "default=noprint_wrappers=1", "-i", "pipe:0",
            ],
            timeout=timeout,
        )
        if probe_res.returncode:
            raise ValueError("APNG animation could not be safely inspected.")
        stream_info = _parse_ffprobe_kv(probe_res.stdout)
        if (
            stream_info.get("codec_name") != "apng"
            or not stream_info.get("width", "").isdigit()
            or not stream_info.get("height", "").isdigit()
            or not stream_info.get("nb_read_frames", "").isdigit()
        ):
            raise ValueError("APNG stream metadata is invalid.")
        source_width = int(stream_info["width"])
        source_height = int(stream_info["height"])
        input_frames = int(stream_info["nb_read_frames"])
        if source_width <= 0 or source_height <= 0 or input_frames <= 0:
            raise ValueError("APNG dimensions or frame count are invalid.")

        final_delay = "0.1"
        if input_frames > 1:
            pkt_res = run_protected_image_encoder(
                source,
                expected,
                [
                    "ffprobe", "-v", "error", "-f", "apng",
                    "-select_streams", "v:0",
                    "-show_entries", "packet=pts_time,duration_time",
                    "-of", "csv=p=0", "-i", "pipe:0",
                ],
                timeout=timeout,
            )
            if pkt_res.returncode:
                raise ValueError("Cannot inspect APNG packet durations.")
            _, final_delay = _parse_packet_durations(pkt_res.stdout)

    elif source_format == "GIF":
        demuxer = "gif"
        source_records = inspect_protected_image(source, expected, timeout=timeout)
        if len(source_records) <= 1 or any(
            format_class(fmt) != "GIF" for fmt, _, _ in source_records
        ):
            raise ValueError("GIF to APNG conversion requires a multi-frame GIF.")
        source_width, source_height = source_records[0][1], source_records[0][2]
        input_frames = len(source_records)

        loops_res = run_protected_image_encoder(
            source,
            expected,
            ["exiftool", "-s3", "-AnimationIterations", "-"],
            timeout=timeout,
        )
        if loops_res.returncode == 0:
            raw_loops = loops_res.stdout.decode("utf-8", errors="replace").strip().lower()
            if raw_loops == "infinite":
                apng_loop = 0
            elif raw_loops.isdigit():
                apng_loop = int(raw_loops)

        pkt_res = run_protected_image_encoder(
            source,
            expected,
            [
                "ffprobe", "-v", "error", "-f", "gif",
                "-select_streams", "v:0",
                "-show_entries", "packet=pts_time,duration_time",
                "-of", "csv=p=0", "-i", "pipe:0",
            ],
            timeout=timeout,
        )
        if pkt_res.returncode:
            raise ValueError("Cannot inspect GIF packet durations for APNG.")
        packet_durations_before, final_delay = _parse_packet_durations(pkt_res.stdout)
    else:
        raise ValueError("APNG output requires an animated PNG or animated GIF source.")

    source_profile = inspect_protected_icc(source, expected, timeout=timeout)

    checkpoint()
    enc = run_protected_image_encoder(
        source,
        expected,
        [
            "ffmpeg", "-hide_banner", "-v", "error", "-nostdin", "-n",
            "-f", demuxer, "-i", "pipe:0",
            "-map", "0:v:0", "-an", "-sn", "-dn",
            "-fps_mode", "passthrough",
            "-c:v", "apng",
            "-plays", str(apng_loop),
            "-final_delay", final_delay,
            "-f", "apng",
            str(destination),
        ],
        timeout=timeout,
    )
    checkpoint()
    if enc.returncode:
        detail = enc.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(detail or "APNG encoder failed.")

    if source_profile:
        retain_exact_icc_profile(
            destination, source_profile, allow_restore=False, timeout=timeout
        )

    out_probe = run_process(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
            "-show_entries", "stream=codec_name,width,height,nb_read_frames",
            "-of", "default=noprint_wrappers=1", "-i", str(destination),
        ],
        timeout=timeout,
    )
    if out_probe.returncode:
        raise ValueError("Cannot validate encoded APNG stream.")
    out_info = _parse_ffprobe_kv(out_probe.stdout)
    if (
        out_info.get("codec_name") != "apng"
        or out_info.get("width") != str(source_width)
        or out_info.get("height") != str(source_height)
        or out_info.get("nb_read_frames") != str(input_frames)
    ):
        raise ValueError("Encoded APNG dimensions or frame count mismatch.")

    decode_check = run_process(
        [
            "ffmpeg", "-hide_banner", "-v", "error", "-xerror", "-nostdin",
            "-i", str(destination), "-map", "0:v:0", "-f", "null", "-",
        ],
        timeout=timeout,
    )
    if decode_check.returncode:
        raise ValueError("Encoded APNG failed full-stream decode validation.")

    out_fd = open_inspection_fd(destination)
    try:
        if source_format == "PNG":
            apng_sig_after = _apng_result(out_fd, "apng-signature")
            if apng_sig_after != apng_sig_before:
                raise ValueError("Encoded APNG control chunks (acTL/fcTL) changed.")
        else:
            out_plays = _apng_result(out_fd, "apng-verified-plays")
            if out_plays != apng_loop:
                raise ValueError("Encoded APNG play count mismatch.")
    finally:
        os.close(out_fd)

    if source_format == "GIF":
        out_pkt = run_process(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "packet=pts_time,duration_time",
                "-of", "csv=p=0", "-i", str(destination),
            ],
            timeout=timeout,
        )
        if out_pkt.returncode:
            raise ValueError("Cannot validate encoded APNG packet durations.")
        packet_durations_after, _ = _parse_packet_durations(out_pkt.stdout)
        if packet_durations_after != packet_durations_before:
            raise ValueError("Encoded APNG packet durations differ from source GIF.")

    check_source(source, expected)
    checkpoint()


def _encode_multiframe_document(entry, destination, config, *, timeout=180):
    """Encode and validate a non-animated multi-frame image conversion."""
    from kim_process import check_source, checkpoint

    source = Path(entry["source"])
    destination = Path(destination)
    expected = tuple(entry["identity"][:5])
    fmt, _bmp5, _strip_metadata = _validate_conversion_config(config)

    check_source(source, expected)
    checkpoint()

    source_records = inspect_protected_image(source, expected, timeout=timeout)
    if len(source_records) <= 1:
        raise ValueError("Multi-frame document conversion requires multiple frames.")
    expected_dims = [(w, h) for _, w, h in source_records]

    source_profile = b""
    if fmt in _CONVERT_ICC_BEARING_FORMATS:
        source_profile = inspect_protected_icc(source, expected, timeout=timeout)

    coder = _explicit_convert_coder(fmt)

    background_flags = ()

    if fmt == "pdf":
        background_flags = (
            "-background", _resolved_opaque_background(config),
            "-alpha", "remove",
            "-alpha", "off",
        )

    checkpoint()
    enc = run_protected_image_encoder(
        source,
        expected,
        [
            "magick", "-",
            *background_flags,
            f"{coder}:{destination}",
        ],
        timeout=timeout,
    )
    checkpoint()
    if enc.returncode:
        detail = enc.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(detail or "Multi-frame conversion encoder failed.")

    if source_profile:
        retain_exact_icc_profile(
            destination, source_profile, allow_restore=False, timeout=timeout
        )

    _verify_encoded_frames(destination, fmt, expected_dims, timeout=timeout)
    check_source(source, expected)
    checkpoint()


def encode_reviewed_conversion_entry(entry, destination, config, *, category=None):
    """Dispatch a single reviewed Convert entry to its explicitly admitted encoder."""
    resolved = category or classify_conversion_entry(entry, config)
    if resolved == "ordinary_still":
        encode_reviewed_still_entry(entry, destination, config)
    elif resolved == "psd_pdf":
        _encode_psd_to_pdf(entry, destination, config)
    elif resolved in ("svg_specialized", "specialized_still"):
        _encode_specialized_still(entry, destination, config)
    elif resolved == "animated_gif":
        _encode_animated_gif(entry, destination, config)
    elif resolved == "animated_webp":
        _encode_animated_webp(entry, destination, config)
    elif resolved == "animated_apng":
        _encode_animated_apng(entry, destination, config)
    elif resolved == "multiframe_document":
        _encode_multiframe_document(entry, destination, config)
    else:
        raise ValueError(f"Unsupported conversion execution category: {resolved!r}")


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


def inspect_conversion_auxiliary_warnings(source, source_format):
    """Return specific Review Changes warnings for auxiliary content dropped on conversion.

    Cross-format conversion and Web Export decode and convert the primary image
    while leaving the original file untouched. Same-format transformations
    (Compress, Resize, Rotate, Flip/Flop) continue to use
    verify_raster_transform_input() to fail closed.
    """
    warnings = []
    if source_format == "JPEG":
        from kim_jpeg_gainmap import ISO, MPF, XMP, locate, payload, protected_read, scan

        data = protected_read(str(source))
        end, segments = scan(data)
        trailing = data[end:] if end < len(data) else b""
        xmp_seg = locate(data, segments, 0xe1, XMP)
        pkt = payload(data, xmp_seg, XMP) if xmp_seg is not None else b""

        has_iso = locate(data, segments, 0xe2, ISO) is not None
        has_mpf = locate(data, segments, 0xe2, MPF) is not None
        has_gainmap_xmp = b"hdrgm:Version" in pkt or b"GainMap" in pkt
        has_motion = (
            b"MicroVideo" in pkt
            or b"MotionPhoto" in pkt
            or (len(trailing) >= 8 and b"ftyp" in trailing[:64])
        )
        has_container_dir = b"Container:Directory" in pkt
        has_sef = b"SEFT" in trailing

        if has_iso or has_gainmap_xmp:
            warnings.append(
                "Ultra HDR gain map will not be retained in the converted derivative. "
                "The original file is preserved."
            )
        if has_mpf:
            warnings.append(
                "MPF auxiliary JPEG images will not be retained in the converted derivative. "
                "The original file is preserved."
            )
        if has_motion:
            warnings.append(
                "Motion Photo embedded video will not be retained in the converted derivative. "
                "The original file is preserved."
            )
        if has_sef:
            warnings.append(
                "Samsung SEF auxiliary data will not be retained in the converted derivative. "
                "The original file is preserved."
            )
        if not warnings and (has_container_dir or trailing):
            warnings.append(
                "Embedded auxiliary image data will not be retained in the converted derivative. "
                "The original file is preserved."
            )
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
        has_tmap = any(item.kind == b"tmap" for item in inventory.items)
        if has_tmap or hdr_properties:
            warnings.append(
                "HDR gain map or tone-map metadata will not be retained in the converted derivative. "
                "The original file is preserved."
            )
        if linked_images:
            warnings.append(
                "Linked auxiliary or thumbnail images will not be retained in the converted derivative. "
                "The original file is preserved."
            )
    return warnings







def verify_raster_transform_input(source, source_format, *, descriptive_sef=False):
    """Block auxiliary layouts that the ordinary raster encoder cannot preserve."""
    if source_format == "JPEG":
        if descriptive_sef:
            from kim_samsung_sef import (
                qualified_descriptive_sef_suffix,
            )

            return qualified_descriptive_sef_suffix(source)

        from kim_jpeg_gainmap import has_jpeg_auxiliary_content

        if has_jpeg_auxiliary_content(str(source)):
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


def inspect_dependent_thumbnail_resize(
    source, *, geometry, planned_dimensions=None,
    data=None,
    segments=None,
):
    """Qualify camera MPF preservation for proportional Resize."""

    from kim_jpeg_gainmap import (
        protected_read,
        scan,
        locate,
        payload,
        MPF,
        EXIF,
        inspect_dependent_thumbnail_mpf,
        dependent_thumbnail_resize_exif,
        require_proportional_thumbnail_resize,
    )

    if data is None:
        data = protected_read(str(source))

    if segments is None:
        _, segments = scan(data)

    if locate(data, segments, 0xe2, MPF) is None:
        return None

    observation = inspect_dependent_thumbnail_mpf(data)

    if any(flag in geometry for flag in ("!", "^", "@", "+", "-")):
        raise ValueError(
            "Camera MPF Resize requires proportional geometry."
        )

    dimensions = observation["primary_dimensions"]

    exif = locate(
        data, segments, 0xe1, EXIF, True
    )

    # Validate normal EXIF orientation and existing dimension
    # fields before admitting the source.
    dependent_thumbnail_resize_exif(
        payload(data, exif),
        dimensions,
        dimensions,
    )

    if planned_dimensions is not None:
        target = tuple(planned_dimensions)

        require_proportional_thumbnail_resize(
            dimensions, target
        )

        dependent_thumbnail_resize_exif(
            payload(data, exif),
            dimensions,
            target,
        )

    return data, observation


def inspect_jpeg_resize_auxiliary(
    source, geometry, planned_dimensions=None,
):
    """Distinguish HDR and dependent-thumbnail JPEG Resize.

    Unknown auxiliary representations remain fail-closed.
    """

    from kim_jpeg_gainmap import (
        protected_read,
        scan,
        locate,
        payload,
        ISO,
        XMP,
        inspect_hdr_resize,
    )

    data = protected_read(str(source))

    end, segments = scan(data)

    hdr_markers = any(
        (
            segment.marker == 0xe2
            and payload(data, segment).startswith(ISO)
        )
        or (
            segment.marker == 0xe1
            and payload(data, segment).startswith(XMP)
            and (
                b"GainMap" in payload(data, segment)
                or b"hdrgm:" in payload(data, segment)
            )
        )
        for segment in segments
    )

    if hdr_markers:
        if any(
            flag in geometry
            for flag in ("!", "^", "@", "+", "-")
        ):
            raise ValueError(
                "HDR Resize requires proportional geometry."
            )

        observed = inspect_hdr_resize(
            data,
            allow_c2pa_removal=True,
        )

        return "hdr", data, observed

    dependent = inspect_dependent_thumbnail_resize(
        source,
        geometry=geometry,
        planned_dimensions=planned_dimensions,
        data=data,
        segments=segments,
    )

    if dependent is not None:
        return "dependent", *dependent

    from kim_samsung_sef import qualify_descriptive_sef_data

    suffix = qualify_descriptive_sef_data(
        data,
        end=end,
        segments=segments,
    )

    return "ordinary", None, suffix


def inspect_resize_preservation(
    source, expected_identity, *,
    descriptive_sef=True,
    geometry=None,
    planned_dimensions=None,
    resize_filter="auto",
    observe_hdr=None,
):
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

    if (
        coder == "JPEG"
        and descriptive_sef
        and geometry is not None
    ):
        auxiliary = inspect_jpeg_resize_auxiliary(
            source,
            geometry,
            planned_dimensions,
        )

        if auxiliary is not None and auxiliary[0] == "hdr":
            from kim_jpeg_gainmap import (
                HDR_RESIZE_C2PA_DISCLOSURE,
                hdr_resize_authorization,
            )

            if planned_dimensions is None or observe_hdr is None:
                raise ValueError(
                    "HDR Resize requires a complete reviewed "
                    "preservation authorization."
                )

            _, data, observed = auxiliary

            authorization = hdr_resize_authorization(
                data,
                observed,
                planned_dimensions,
                geometry,
                resize_filter,
            )

            checkpoint()
            check_source(source, expected)

            observe_hdr(authorization)

            note = (
                "The HDR gain map will be resized with the "
                "primary image. Both JPEG resources will be "
                "re-encoded at quality 95."
            )

            if authorization["c2pa_removed"]:
                note += " " + HDR_RESIZE_C2PA_DISCLOSURE

            return note

        if auxiliary is not None and auxiliary[0] == "dependent":
            checkpoint()
            check_source(source, expected)

            return (
                "Original camera metadata and embedded "
                "previews will be preserved."
            )

        if auxiliary is not None and auxiliary[0] == "ordinary":
            checkpoint()
            check_source(source, expected)
            return None

    if coder in ("JPEG", "HEIC", "AVIF"):
        verify_raster_transform_input(
            source,
            coder,
            descriptive_sef=descriptive_sef,
        )

    checkpoint()
    check_source(source, expected)


def encode_resized_image(
    source, identity, destination, config, *,
    hdr_authorization=None,
):
    """Write and verify resized pixels in caller-owned scratch space."""
    import os
    from kim_process import open_inspection_fd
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
    operand = "-"
    if has_apng_control_chunk(open_inspection_fd(source)):
        raise ValueError("Animated PNG cannot be resized safely")

    stage("Inspecting source frames")
    inspected = inspect_image_source(
        source, identity,
        fields=fmt,
        full_decode=True,
        operand=operand,
    )
    if inspected.returncode and suffix in {"TGA", "ICB", "VDA", "VST"}:
        operand = "TGA:-"
        inspected = inspect_image_source(
            source, identity,
            fields=fmt,
            full_decode=True,
            operand=operand,
        )
    originals = _decode_raster_frame_records(inspected)
    source_format = originals[0][0]
    expected_format = expected_format or source_format
    dependent = None
    sef_suffix = b""

    auxiliary = None

    if source_format == "JPEG":
        auxiliary = inspect_jpeg_resize_auxiliary(
            source,
            geometry,
        )

    if auxiliary is not None and auxiliary[0] == "hdr":
        import tempfile

        from kim_jpeg_gainmap import (
            hdr_resize_authorization,
            resize_hdr_jpeg,
            inspect_container_full,
        )
        from kim_process import checkpoint, check_source

        if not isinstance(hdr_authorization, dict):
            raise ValueError(
                "HDR Resize was not authorized during review."
            )

        _, source_data, observed = auxiliary

        target = hdr_authorization.get("base_dimensions")

        if (
            not isinstance(target, list)
            or len(target) != 2
            or any(
                type(value) is not int or value <= 0
                for value in target
            )
        ):
            raise ValueError(
                "Invalid reviewed HDR Resize dimensions."
            )

        from kim_recipe_image import planned_geometry

        authoritative_dimensions = tuple(
            planned_geometry(
                observed.base_header.width,
                observed.base_header.height,
                geometry,
            )
        )

        if tuple(target) != authoritative_dimensions:
            raise ValueError(
                "Reviewed HDR Resize dimensions do not "
                "match the requested geometry."
            )

        expected = hdr_resize_authorization(
            source_data,
            observed,
            authoritative_dimensions,
            geometry,
            resize_filter,
        )

        if hdr_authorization != expected:
            raise ValueError(
                "HDR Resize preservation authorization "
                "differs from the reviewed source."
            )

        checkpoint()
        check_source(source, identity)

        stage("Resizing HDR primary image and gain map")

        with tempfile.TemporaryDirectory(
            prefix=".kimng-hdr-resize-",
            dir=Path(destination).parent,
        ) as workspace:
            result = resize_hdr_jpeg(
                source_data,
                target,
                workspace,
                resize_filter=resize_filter,
                allow_c2pa_removal=expected["c2pa_removed"],
            )

        final = inspect_container_full(result)

        if (
            [
                final.base_header.width,
                final.base_header.height,
            ] != expected["base_dimensions"]
            or [
                final.gain_header.width,
                final.gain_header.height,
            ] != expected["gain_dimensions"]
        ):
            raise ValueError(
                "HDR Resize output differs from reviewed geometry."
            )

        checkpoint()
        check_source(source, identity)

        Path(destination).write_bytes(result)

        checkpoint()
        check_source(source, identity)
        return

    if hdr_authorization is not None:
        raise ValueError(
            "Unexpected HDR authorization for a non-HDR source."
        )

    if auxiliary is not None and auxiliary[0] == "dependent":
        dependent = auxiliary[1:]

    if auxiliary is not None and auxiliary[0] == "ordinary":
        sef_suffix = auxiliary[2]

    elif dependent is None:
        sef_suffix = verify_raster_transform_input(
            source,
            source_format,
            descriptive_sef=True,
        )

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

    if dependent is not None:
        from kim_jpeg_gainmap import (
            protected_read,
            rebuild_dependent_thumbnail_mpf,
        )
        from kim_process import checkpoint, check_source

        stage("Preserving camera metadata and embedded previews")

        source_data, observation = dependent

        checkpoint()
        check_source(source, identity)

        reconstructed = rebuild_dependent_thumbnail_mpf(
            source_data,
            protected_read(str(destination)),
            observed=observation,
            proportional_resize=True,
        )

        check_source(source, identity)

        # Caller-owned private derivative staging.
        Path(destination).write_bytes(reconstructed)

        checkpoint()

    elif sef_suffix:
        stage("Preserving Samsung capture metadata")
        from kim_samsung_sef import restore_descriptive_sef_file

        restore_descriptive_sef_file(destination, sef_suffix)

    stage("Verifying resized image")
    read_output = "TGA:-" if expected_format == "TGA" else "-"
    with os.fdopen(open_inspection_fd(destination), "rb") as stream:
        actual = _decode_raster_frame_records(
            inspect_image_descriptor(
                stream.fileno(),
                fields=fmt,
                full_decode=True,
                operand=read_output,
                timeout=180,
            )
        )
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
    if operation not in ("transform", "rotate-batch") or policy != "create":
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
            or entry["target"] == source
            or entry["destination"]["entry"] is not None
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
    from kim_process import open_inspection_fd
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
    fmt = r"%m %w %h\n"
    with_targa_hint = source.suffix.lower() in (".tga", ".icb", ".vda", ".vst")
    operand = "-"
    result = inspect_image_source(
        source, identity,
        fields=fmt,
        full_decode=True,
        operand=operand,
    )
    if result.returncode and with_targa_hint:
        operand = "TGA:-"
        result = inspect_image_source(
            source, identity,
            fields=fmt,
            full_decode=True,
            operand=operand,
        )
    originals = _decode_raster_frame_records(result)
    coder = originals[0][0]
    if any(frame[0] != coder for frame in originals):
        raise ValueError("Mixed-format transformation frames")

    profile_args = ["exiftool", "-j", "-b", "-f", "-a", "-G1:4", "-ICC_Profile", "--"]
    profiles = _transform_profiles(run_protected_image_encoder(source, identity, [*profile_args, "-"]))
    stage("Transforming image")
    if method == "preserved":
        if entry["preservation"].get("container_type") == "samsung_descriptive_sef_custom":
            if arguments != [
                "-rotate",
                entry["preservation"].get("angle"),
            ]:
                raise ValueError(
                    "Custom Samsung rotation differs from review."
                )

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
    with os.fdopen(open_inspection_fd(destination), "rb") as stream:
        actual = _decode_raster_frame_records(
            inspect_image_descriptor(
                stream.fileno(),
                fields=fmt,
                full_decode=True,
                operand=operand,
                timeout=180,
            )
        )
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


def require_create_only_image_plan(plan, operation):
    """Reject replacement authority before reviewed image execution."""
    if (
        operation not in (
            "convert", "resize", "rotate-batch", "transform"
        )
        or plan.get("operation") != operation
        or plan.get("policy") != "create"
        or not plan.get("entries")
    ):
        raise ValueError("Expected a reviewed create-only image plan.")

    for entry in plan["entries"]:
        if (
            entry.get("status") != "change"
            or entry.get("publication") != "create"
            or entry.get("target") == entry.get("source")
            or entry.get("destination", {}).get("entry") is not None
        ):
            raise ValueError(
                "Original replacement is disabled for image operations."
            )


def verify_image_approval_against_request(plan, expected_request):
    """Independently verify an approved plan against the authoritative request.

    Never reconstructs expected selection or configuration from the plan itself.
    """
    from collections import Counter
    from kim_preview import (
        classified_plan_inventory,
        logical_absolute,
        physical_target_key,
        verify_plan,
    )

    if not isinstance(expected_request, dict):
        raise ValueError("Missing authoritative image operation request.")

    operation = expected_request.get("operation")
    policy = expected_request.get("policy", "create")
    if policy != "create":
        raise ValueError("Only create-only image publication is authorized.")

    require_create_only_image_plan(plan, operation)

    expected_sources = expected_request.get("sources")
    if not isinstance(expected_sources, (list, tuple)) or not expected_sources:
        raise ValueError("Authoritative image selection is empty.")
    expected_norm = [logical_absolute(s) for s in expected_sources]
    if len(expected_norm) != len(set(expected_norm)):
        raise ValueError("Repeated authoritative source selection.")

    if "destination" not in expected_request:
        raise ValueError("Missing authoritative destination policy.")

    if "destination" in expected_request:
        requested_directory = expected_request["destination"]

        for entry in plan["entries"]:
            expected_parent = (
                Path(requested_directory).resolve(strict=True)
                if requested_directory
                else Path(entry["source"]).parent.resolve(strict=True)
            )

            actual_parent = Path(entry["target"]).parent.resolve(strict=True)

            if actual_parent != expected_parent:
                raise ValueError(
                    "Approved target directory differs from requested destination."
                )

    if operation == "resize":
        expected_config = expected_request.get("config")
        if not isinstance(expected_config, dict):
            raise ValueError("Authoritative Resize configuration is missing.")
        classified_plan_inventory(
            plan, "resize", "create", expected_config, expected_norm
        )
        verify_plan(plan)
        return

    entries = plan.get("entries", [])
    excluded = plan.get("excluded_entries", [])
    if not isinstance(excluded, list):
        raise ValueError("Invalid excluded_entries in approved plan.")

    active_sources = [logical_absolute(e["source"]) for e in entries]
    excluded_sources = [logical_absolute(e["source"]) for e in excluded]
    combined = active_sources + excluded_sources

    if Counter(combined) != Counter(expected_norm):
        raise ValueError(
            "Approved plan sources do not match the authoritative selection."
        )
    if len(set(combined)) != len(combined):
        raise ValueError("Approved plan contains duplicate sources.")
    if set(active_sources) & set(excluded_sources):
        raise ValueError("Source appears in both active and excluded entries.")

    if operation == "convert":
        expected_config = expected_request.get("config")
        if not isinstance(expected_config, dict):
            raise ValueError("Authoritative Convert configuration is missing.")
        plan_config = plan.get("config", {})
        for key in (
            "format",
            "jp2_mode",
            "jp2_quality",
            "jpeg_scan",
            "jpeg_optimize",
            "bmp5",
            "strip_metadata",
            "background",
        ):
            if key in expected_config and str(plan_config.get(key, "")) != str(
                expected_config[key]
            ):
                raise ValueError(
                    f"Approved Convert setting '{key}' differs from request."
                )
        admit_conversion_plan(plan)
        verify_plan(plan)
        return

    if operation in ("rotate-batch", "transform"):
        verify_reviewed_transform(plan)

        expected_config = expected_request.get("config")
        if plan.get("config") != expected_config:
            raise ValueError("Transformation settings changed after review.")

        selections = expected_request.get("selections")
        reviewed_targets = expected_request.get("reviewed_targets")

        if (
            not isinstance(selections, dict)
            or set(selections) != set(expected_norm)
            or not isinstance(reviewed_targets, dict)
            or set(reviewed_targets) != set(active_sources)
        ):
            raise ValueError("Incomplete independent transformation request.")

        action_key = "angle" if operation == "rotate-batch" else "flip"

        expected_skips = {
            source
            for source, settings in selections.items()
            if settings["action"] == "SKIP"
        }

        from kim_preview import identity

        collision_policy = expected_request.get(
            "collision_policy", "number"
        )

        if collision_policy not in ("number", "skip", "block"):
            raise ValueError("Invalid transformation collision preference.")

        collision_skips = expected_request.get(
            "reviewed_collision_skips", {}
        )

        if not isinstance(collision_skips, dict):
            raise ValueError("Invalid reviewed collision exclusions.")

        if collision_skips and collision_policy != "skip":
            raise ValueError("Collision skips were not authorized.")

        if (
            set(collision_skips) - set(expected_norm)
            or set(collision_skips) & expected_skips
        ):
            raise ValueError("Unexpected collision exclusion inventory.")

        expected_skips |= set(collision_skips)

        if set(excluded_sources) != expected_skips:
            raise ValueError(
                "Transformation exclusions differ from reviewed Skip actions."
            )

        for entry in excluded:
            if entry.get("status") != "skip":
                raise ValueError("Unexpected transformation exclusion status.")

            source = logical_absolute(entry["source"])

            if source in collision_skips:
                if (
                    entry.get("collision_skip") is not True
                    or entry.get("target")
                    or "publication" in entry
                    or "destination" in entry
                    or not entry.get("reason")
                    or entry.get("identity") != collision_skips[source]
                    or identity(source) != collision_skips[source]
                ):
                    raise ValueError(
                        "Invalid reviewed collision skip: " + source
                    )
            elif entry.get("collision_skip"):
                raise ValueError("Unexpected automatic collision skip.")

        selected_keys = {
            physical_target_key(source)
            for source in expected_norm
        }

        for entry in entries:
            source = logical_absolute(entry["source"])
            settings = selections[source]

            if (
                entry.get(action_key) != settings["action"]
                or entry.get("method") != settings["method"]
            ):
                raise ValueError(
                    "Transformation action or preservation method changed: "
                    + source
                )

            if entry["target"] != reviewed_targets[source]:
                raise ValueError("Reviewed transformation filename changed.")

            if physical_target_key(entry["target"]) in selected_keys:
                raise ValueError("Transformation output aliases a selected source.")

        verify_plan(plan)
        return

    raise ValueError(f"Unsupported image operation: {operation!r}")


def execute_reviewed_image_batch(
    plan,
    *,
    expected_request,
    progress=None,
    item_finished=None,
    cancelled=None,
):
    """Execute a qualified image batch using its reviewed publication paths.

    All output filenames are binding. No unreviewed replacement,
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
    require_create_only_image_plan(plan, operation)
    resize = operation == "resize"
    transform = operation in ("transform", "rotate-batch")
    conversion_categories = None
    if transform:
        admitted = plan.get("policy") == "create"
    elif resize:
        admitted = _reviewed_resize_admitted(plan)
    else:
        conversion_categories = admit_conversion_plan(plan)
        admitted = bool(conversion_categories)
    if not admitted:
        raise ValueError("Batch is outside qualified reviewed image execution")

    verify_image_approval_against_request(plan, expected_request)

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
                        encode_resized_image(
                            source,
                            tuple(entry["identity"][:5]),
                            stage_path,
                            config,
                            hdr_authorization=entry.get(
                                "hdr_resize_authorization"
                            ),
                        )
                        os.chmod(stage_path, entry["identity"][5] & 0o7777)
                    elif transform:
                        encode_reviewed_transform(plan, entry, stage_path)
                    else:
                        encode_reviewed_conversion_entry(
                            entry,
                            stage_path,
                            config,
                            category=conversion_categories[index - 1],
                        )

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


def run_reviewed_image_batch(
    plan, operation, *, expected_request, executor=None
):
    """Run an already-verified reviewed image plan in-process with Qt progress.

    Returns 0 on full success, 130 on cancellation, 1 on failure.
    """
    import os

    require_create_only_image_plan(plan, operation)
    verify_image_approval_against_request(plan, expected_request)
    run_fn = execute_reviewed_image_batch if executor is None else executor
    action = {
        "resize": "Resize",
        "convert": "Convert",
        "rotate-batch": "Rotate",
        "transform": "Flip and Flop",
    }[operation]
    initial = {
        "resize": "Resizing",
        "convert": "Converting",
        "rotate-batch": "Rotating",
        "transform": "Transforming",
    }[operation]

    graphical = bool(
        os.environ.get("DISPLAY")
        or os.environ.get("WAYLAND_DISPLAY")
    )

    active = None

    if not graphical:
        app = None

        if operation == "convert" and any(
            format_class(
                entry.get("preview_source", {}).get("format", "")
            ) == "SVG"
            for entry in plan["entries"]
        ):
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance() or QApplication([])

        results = run_fn(plan, expected_request=expected_request)

    else:
        from PySide6.QtCore import QThread, Signal
        from PySide6.QtWidgets import QApplication
        from kim_job import (
            create_job_progress_dialog,
            BatchProgressController,
        )

        app = QApplication.instance() or QApplication(sys.argv[:1])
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
                    self.results = run_fn(
                        plan,
                        expected_request=expected_request,
                        progress=self.progressed.emit,
                        item_finished=self.item_done.emit,
                        cancelled=self.isInterruptionRequested,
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

        worker.progressed.connect(controller.progressed)
        worker.item_done.connect(controller.item_finished)
        controller.run(worker)
        active = dialog.completion_active

        if worker.error is not None:
            raise RuntimeError(worker.error)

        if worker.results is None:
            raise RuntimeError(
                f"{action} ended without execution results."
            )

        results = worker.results

    from kim_job import (
        build_batch_result,
        present_batch_completion,
        published_batch_outputs,
    )

    entries = (
        list(plan["entries"])
        + list(plan.get("excluded_entries", []))
    )

    stopped = (
        len(results) < len(plan["entries"])
        or any(result.get("cancelled") for result in results)
    )

    report = build_batch_result(
        action,
        entries,
        [entry["source"] for entry in plan["entries"]],
        results,
        stopped=stopped,
    )

    present_batch_completion(
        report,
        outputs=published_batch_outputs(plan["entries"], results),
        graphical=graphical,
        active=active,
    )

    if report["failed"]:
        return 1

    if stopped:
        return 130

    return 0


def main(argv):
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
