"""ImageMagick format and encoding contracts, with no process or UI policy."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()


from fnmatch import fnmatchcase
from functools import cache
from pathlib import Path
import re
import stat
import subprocess
import sys
from types import MappingProxyType

from kim_process import trace_clock, trace_count, trace_interval, trace_span


_CODER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+-]*\*?")
_MODE = re.compile(r"[r-][w-][+-]")


class FormatRegistry:
    """Interpret exact coder permissions from either ImageMagick listing layout."""

    __slots__ = ("_modes",)

    def __init__(self, modes):
        object.__setattr__(self, "_modes", MappingProxyType(dict(modes)))

    def __setattr__(self, name, value):
        raise AttributeError("FormatRegistry is immutable")

    def __delattr__(self, name):
        raise AttributeError("FormatRegistry is immutable")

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


MAGICK_CAPABILITY_ENV_KEYS = (
    "MAGICK_CODER_FILTER_PATH",
    "MAGICK_CODER_MODULE_PATH",
    "MAGICK_CONFIGURE_PATH",
    "MAGICK_HOME",
)

def magick_backend_identity():
    """Return verified ImageMagick executable + configuration identity, or None.

    Limitations: captures executable stat identity and MAGICK_CONFIGURE_PATH /
    MAGICK_CODER_* / MAGICK_HOME env vars; in-place edits to system-wide
    policy.xml without changing those env vars are not auto-invalidated.
    """
    from kim_process import backend_executable_identity

    return backend_executable_identity(
        "magick", env_keys=MAGICK_CAPABILITY_ENV_KEYS
    )


def magick_format_listing(*, timeout=15):
    """Return (raw_listing, FormatRegistry) cached per verified ImageMagick backend.

    Raises ValueError if ImageMagick is unavailable or probing fails; failed
    or cancelled probes are never cached.
    """
    import kim_process

    kim_process.checkpoint()
    backend = magick_backend_identity()
    if backend is None:
        raise ValueError("ImageMagick is unavailable")

    def probe():
        result = kim_process.run_process(
            [backend[0], "-list", "format"],
            text=True,
            timeout=timeout,
        )
        if result.returncode != 0:
            raise ValueError("ImageMagick format capabilities could not be queried.")
        listing = result.stdout or ""
        registry = FormatRegistry.parse(listing)
        if not registry._modes:
            raise ValueError("ImageMagick format listing was empty or malformed.")
        return listing, registry

    return kim_process._MAGICK_FORMAT_CACHE.get_or_probe(
        backend,
        probe,
        revalidate=lambda: magick_backend_identity() == backend,
    )


def magick_format_registry(*, timeout=15):
    """Return the parsed FormatRegistry for the active ImageMagick backend."""
    _, registry = magick_format_listing(timeout=timeout)
    return registry


def magick_native_quantum_supported(*, timeout=10):
    """Return whether ImageMagick is Q16 non-HDRI, cached per verified backend."""
    import kim_process

    kim_process.checkpoint()
    backend = magick_backend_identity()
    if backend is None:
        return False

    def probe():
        result = kim_process.run_process(
            [backend[0], "-version"],
            timeout=timeout,
        )
        if result.returncode != 0:
            raise ValueError("ImageMagick version query failed")
        version = result.stdout.decode("ascii", errors="replace")
        return (
            re.search(r"\bQ16\b", version) is not None
            and "HDRI" not in version
        )

    try:
        return kim_process._MAGICK_QUANTUM_CACHE.get_or_probe(
            backend,
            probe,
            revalidate=lambda: magick_backend_identity() == backend,
        )
    except kim_process.ProcessCancelled:
        raise
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


# Keys are the runtime schema. Values and profile precedence come from the table.
_REQUIRED_KEYS = {
    "alias": set("JPG JPE JFIF JPS PJPEG TIF TIFF64 PTIF APNG BMP2 BMP3 DIB GIF87 J2C J2K JPC JPM JPT HEIF".split()),
    "pattern": {"PNG[0-9]*"},
    "encoder": {"DIB", "JFIF", "HEIF", "TIF"},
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
    return {
        'Extended WEBP': 'WEBP',
        'Extended WEBP (lossless)': 'WEBP',
        'HEIF': 'HEIC',
    }.get(value, value)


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


TIFF_COMPRESSION_CHOICES = (
    ("Automatic", "auto"), ("Uncompressed", "none"),
    ("LZW", "lzw"), ("ZIP", "zip"),
    ("Zstd", "zstd"), ("LZMA", "lzma"), ("RLE (PackBits)", "rle"),
    ("JPEG (lossy)", "jpeg"), ("CCITT Group4 (bilevel)", "group4"),
)
_TIFF_COMPRESSION = {
    "none": "None",
    "lzw": "LZW",
    "zip": "Zip",
    "zstd": "Zstd",
    "lzma": "LZMA",
    "rle": "RLE",
    "jpeg": "JPEG",
    "group4": "Group4",
}


def tiff_options(mode="auto"):
    """Build qualified TIFF compression flags."""
    if mode == "auto":
        return []
    if not isinstance(mode, str) or mode not in _TIFF_COMPRESSION:
        raise ValueError("Invalid TIFF compression mode.")
    if mode == "jpeg":
        return ["-depth", "8", "-compress", "JPEG", "-quality", "90"]
    return ["-compress", _TIFF_COMPRESSION[mode]]


TIFF_PREDICTOR_CHOICES = (
    ("Automatic", "auto"),
    ("None (1)", "1"),
    ("Horizontal differencing (2)", "2"),
)
_TIFF_PREDICTOR_COMPRESSIONS = frozenset(("lzw", "zip"))


def tiff_predictor_options(compression="auto", predictor="auto"):
    """Build qualified TIFF Predictor flags (LZW and ZIP/Deflate only)."""
    if predictor == "auto":
        return []
    if not isinstance(predictor, str) or predictor not in ("1", "2"):
        raise ValueError(
            "Unsupported TIFF predictor. Only none (1) and horizontal "
            "differencing (2) are qualified; floating-point predictor (3) "
            "is not supported by this non-HDRI Q16 backend."
        )
    if compression not in _TIFF_PREDICTOR_COMPRESSIONS:
        raise ValueError(
            "TIFF predictor requires LZW or ZIP compression. Zstd and LZMA "
            "silently ignore tiff:predictor in this backend."
        )
    return ["-define", f"tiff:predictor={predictor}"]


def conversion_tiff_predictor(config):
    predictor = config.get("tiff_predictor", "auto")
    mode = conversion_tiff_mode(config)
    tiff_predictor_options(mode, predictor)
    return predictor


def read_tiff_predictor_tag(path):
    """Read TIFF IFD0 Predictor using bounded protected reads."""
    import os
    import struct
    from kim_process import open_inspection_fd

    fd = open_inspection_fd(Path(path))
    try:
        size = os.fstat(fd).st_size

        def read_exact(offset, length):
            if offset < 0 or length < 0 or offset + length > size:
                raise ValueError("TIFF directory exceeds file bounds.")
            data = os.pread(fd, length, offset)
            if len(data) != length:
                raise ValueError("Truncated TIFF directory.")
            return data

        header = read_exact(0, 8)
        if header[:2] == b"II":
            endian = "<"
        elif header[:2] == b"MM":
            endian = ">"
        else:
            raise ValueError("Not a TIFF file.")

        magic = struct.unpack(endian + "H", header[2:4])[0]
        if magic == 42:
            offset = struct.unpack(endian + "I", header[4:8])[0]
            count_size, entry_size, value_offset = 2, 12, 8
            count_format, entry_format = "H", "HHI"
            minimum_offset = 8
            next_size = 4
        elif magic == 43:
            header = read_exact(0, 16)
            if struct.unpack(endian + "HH", header[4:8]) != (8, 0):
                raise ValueError("Invalid BigTIFF header.")
            offset = struct.unpack(endian + "Q", header[8:16])[0]
            count_size, entry_size, value_offset = 8, 20, 12
            count_format, entry_format = "Q", "HHQ"
            minimum_offset = 16
            next_size = 8
        else:
            raise ValueError("Unsupported TIFF version.")

        if offset < minimum_offset:
            raise ValueError("Invalid TIFF directory offset.")

        count = struct.unpack(
            endian + count_format, read_exact(offset, count_size)
        )[0]

        if count > 65535:
            raise ValueError("TIFF directory exceeds inspection limit.")

        start = offset + count_size
        length = count * entry_size
        if start + length + next_size > size:
            raise ValueError("Truncated TIFF directory.")

        predictor = None
        for first in range(0, count, 256):
            batch = min(256, count - first)
            entries = read_exact(
                start + first * entry_size, batch * entry_size
            )
            for index in range(batch):
                base = index * entry_size
                tag, typ, cnt = struct.unpack_from(
                    endian + entry_format, entries, base
                )
                if tag != 317:
                    continue
                if typ != 3 or cnt != 1 or predictor is not None:
                    raise ValueError("Invalid TIFF Predictor tag.")
                predictor = struct.unpack_from(
                    endian + "H", entries, base + value_offset
                )[0]

        return predictor
    finally:
        os.close(fd)


def verify_tiff_predictor(destination, expected_predictor):
    """Verify actual TIFF Predictor tag matches the requested setting."""
    if expected_predictor == "auto":
        return
    expected = int(expected_predictor)
    actual = read_tiff_predictor_tag(destination)
    if actual != expected:
        raise ValueError(
            f"Encoded TIFF Predictor tag mismatch: expected {expected}, got {actual!r}."
        )


def conversion_tiff_mode(config):
    mode = config.get("tiff_compression", "auto")
    tiff_options(mode)
    if mode != "auto" and config.get("format", "").lower() not in ("tif", "tiff"):
        raise ValueError("Explicit TIFF compression requires TIFF output.")
    return mode


def tiff_recompression_requested(config, source_format, frames, animated):
    """Share explicit TIFF admission between review and execution."""
    mode = conversion_tiff_mode(config)
    predictor = conversion_tiff_predictor(config)
    if predictor != "auto":
        if frames != 1 or animated:
            raise ValueError("Explicit TIFF predictor requires one still image.")
        if format_class(source_format) not in ("JPEG", "PNG", "TIFF", "BMP"):
            raise ValueError("Explicit TIFF predictor requires a qualified raster source.")
    if mode == "auto":
        return False
    if mode == "jpeg":
        if frames != 1 or animated:
            raise ValueError("JPEG-compressed TIFF requires one opaque 8-bit still image.")
        if format_class(source_format) not in ("JPEG", "PNG", "TIFF", "BMP"):
            raise ValueError("JPEG-compressed TIFF requires a qualified ordinary raster source.")
        return False
    if mode == "group4":
        if frames != 1 or animated:
            raise ValueError("Group4-compressed TIFF requires one 1-bit bilevel still image.")
        if format_class(source_format) not in ("TIFF", "PNG"):
            raise ValueError("Group4-compressed TIFF requires a qualified bilevel TIFF or PNG source.")
        return False
    tiff_source = format_class(source_format) == "TIFF"
    if animated or (frames != 1 and not tiff_source):
        raise ValueError("Explicit TIFF compression requires a still image or qualified TIFF pages.")
    return tiff_source


def qualify_tiff_jpeg(source, identity, *, timeout=180):
    """Qualify the source or staged JPEG-compressed TIFF representation."""
    result = inspect_image_source(
        source, identity,
        fields="%z|%[channels]|%[colorspace]\\n",
        timeout=timeout,
    )
    records = result.stdout.decode("ascii", errors="replace").splitlines()
    if result.returncode or len(records) != 1:
        raise ValueError("Cannot establish JPEG-compressed TIFF raster properties.")
    parts = records[0].split("|")
    if (
        len(parts) != 3
        or parts[0] != "8"
        or parts[1].partition(" ")[0].lower() not in ("srgb", "gray")
        or parts[2] not in ("sRGB", "Gray")
    ):
        raise ValueError("JPEG-compressed TIFF requires an opaque 8-bit RGB or grayscale image.")


def qualify_tiff_group4(source, identity, *, timeout=180):
    """Qualify that a source or staged image is opaque 1-bit bilevel grayscale."""
    result = inspect_image_source(
        source, identity,
        fields="%z|%[bit-depth]|%[channels]|%[colorspace]\\n",
        full_decode=True,
        timeout=timeout,
    )
    records = result.stdout.decode("ascii", errors="replace").splitlines()
    if result.returncode or len(records) != 1:
        raise ValueError("Cannot establish Group4 TIFF bilevel properties.")
    parts = records[0].split("|")
    if (
        len(parts) != 4
        or parts[0] != "1"
        or parts[1] != "1"
        or parts[2].partition(" ")[0].lower() != "gray"
        or parts[3] != "Gray"
    ):
        raise ValueError(
            "Group4-compressed TIFF requires an opaque 1-bit bilevel grayscale image."
        )


def qualify_tiff_recompression(source, identity, frames, dimensions, *, config=None):
    from kim_tiff_verify import recompression_pages

    pages = recompression_pages(
        source, identity, allow_high_precision=config is not None
    )
    if any(len(page) == 8 for page in pages):
        import shutil

        if (
            conversion_tiff_mode(config) not in ("none", "lzw", "zip")
            or conversion_tiff_predictor(config) != "auto"
            or str(config.get("format", "")).lower() not in ("tif", "tiff")
        ):
            raise ValueError(
                "32-bit TIFF requires uncompressed, LZW or Deflate TIFF "
                "output with automatic predictor selection."
            )
        if not shutil.which("vips"):
            raise ValueError("32-bit TIFF recompression requires optional libvips.")
    if len(pages) != frames or pages[0][:2] != tuple(dimensions):
        raise ValueError("TIFF directory count or geometry differs from inspected source.")
    for page in pages:
        profile = page[6]
        if profile and _validate_icc_profile_header(profile) != (b"RGB " if page[3] == 2 else b"GRAY"):
            raise ValueError("TIFF page has an invalid or incompatible ICC profile.")
    return pages


def _require_tiff_compression(records, mode, expected_frames):
    tiff_options(mode)
    expected = ("TIFF|" + _TIFF_COMPRESSION[mode]).lower()
    if len(records) != expected_frames or any(record.lower() != expected for record in records):
        raise ValueError("Encoded TIFF compression differs from reviewed settings.")


def tiff_page_signatures(source, identity, pages, *, mode="auto", timeout=180):
    """Fully decode each page once and bind its signature to native layout."""
    result = inspect_image_source(
        source, identity, fields="%m|%C|%w|%h|%z|%#\n",
        full_decode=True, timeout=timeout,
    )
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip() or "TIFF page decode failed.")
    records = [line.split("|") for line in result.stdout.decode("ascii").splitlines()]
    if len(records) != len(pages):
        raise ValueError("Decoded TIFF page count differs from native directories.")
    signatures = []
    for record, page in zip(records, pages, strict=True):
        if (len(record) != 6 or format_class(record[0]) != "TIFF"
                or tuple(record[2:5]) != tuple(map(str, page[:3]))
                or not re.fullmatch(r"[0-9a-f]{64}", record[5])):
            raise ValueError("Decoded TIFF page geometry, precision or signature differs from native layout.")
        signatures.append(record[5])
    if mode != "auto":
        _require_tiff_compression(["|".join(record[:2]) for record in records], mode, len(pages))
    return tuple(signatures)


def verify_tiff_compression(destination, mode, *, timeout=180):
    """Verify the actual staged TIFF compression before publication."""
    if mode == "auto":
        return
    from kim_process import source_token

    tiff_options(mode)
    destination = Path(destination)
    result = inspect_image_source(
        destination, source_token(destination.lstat()),
        fields="%m|%C\\n", timeout=timeout,
    )
    if result.returncode:
        # ImageMagick promotes these specific EXIF dimension-tag
        # warnings to failure under -regard-warnings, even when
        # TIFF compression inspection succeeds.
        qualified_warnings = {
            (
                b'identify: Wrong data type 3 for "PixelXDimension"; '
                b"tag ignored. `TIFFReadCustomDirectory' "
                b"@ warning/tiff.c/TIFFWarnings/913."
            ),
            (
                b'identify: Wrong data type 3 for "PixelYDimension"; '
                b"tag ignored. `TIFFReadCustomDirectory' "
                b"@ warning/tiff.c/TIFFWarnings/913."
            ),
        }

        diagnostics = result.stderr.splitlines()

        if (
            result.returncode != 1
            or not diagnostics
            or any(line not in qualified_warnings for line in diagnostics)
        ):
            raise ValueError(
                "Encoded TIFF compression differs from reviewed settings."
            )

        # Confirm successful inspection without warning promotion.
        # All diagnostics and exact compression records remain checked.
        result = inspect_image_source(
            destination, source_token(destination.lstat()),
            fields="%m|%C\\n", timeout=timeout,
            regard_warnings=False,
        )

        if (
            result.returncode
            or any(
                line not in qualified_warnings
                for line in result.stderr.splitlines()
            )
        ):
            raise ValueError(
                "Encoded TIFF compression differs from reviewed settings."
            )
    _require_tiff_compression(result.stdout.decode("ascii").splitlines(), mode, 1)
    if mode == "jpeg":
        qualify_tiff_jpeg(destination, source_token(destination.lstat()), timeout=timeout)
    elif mode == "group4":
        qualify_tiff_group4(destination, source_token(destination.lstat()), timeout=timeout)


PNG_DEPTH_CHOICES = (("Automatic", "auto"), ("8-bit", "8"), ("16-bit", "16"))


def png_depth_options(depth="auto"):
    """Request exact stored PNG sample depth, including low-color images."""
    if depth == "auto":
        return []
    if depth not in ("8", "16"):
        raise ValueError("Invalid PNG output bit depth.")
    return ["-depth", depth, "-define", "png:bit-depth=" + depth]


def conversion_png_depth(config):
    depth = config.get("png_depth", "auto")
    png_depth_options(depth)
    if depth != "auto" and config.get("format", "").lower() != "png":
        raise ValueError("Explicit PNG bit depth requires PNG output.")
    return depth


def verify_png_depth(destination, depth):
    """Check the actual IHDR depth after existing complete decode validation."""
    if depth == "auto":
        return
    import os
    from kim_process import PNG_SIGNATURE, check_source, open_inspection_fd, source_token

    png_depth_options(depth)
    destination = Path(destination)
    expected = source_token(destination.lstat())
    fd = open_inspection_fd(destination)
    try:
        if source_token(os.fstat(fd)) != expected:
            raise ValueError("PNG changed before bit-depth verification.")
        header = os.pread(fd, 26, 0)
        if source_token(os.fstat(fd)) != expected:
            raise ValueError("PNG changed during bit-depth verification.")
    finally:
        os.close(fd)
    check_source(destination, expected)
    if (len(header) != 26 or header[:8] != PNG_SIGNATURE
            or header[8:16] != b"\x00\x00\x00\x0dIHDR"
            or header[24] != int(depth)):
        raise ValueError("Encoded PNG bit depth differs from reviewed settings.")


WEBP_MODE_CHOICES = (("Automatic", "auto"), ("Lossless", "lossless"), ("Lossy", "lossy"))
WEBP_DEFAULT_QUALITY = 85


def webp_options(mode="auto", quality=""):
    """Explicit still WebP settings; automatic preserves existing behavior."""
    if mode not in ("auto", "lossless", "lossy"):
        raise ValueError("Invalid WebP encoding mode.")
    if mode != "lossy":
        if quality != "":
            raise ValueError("WebP quality requires Lossy mode.")
        if mode == "auto":
            return []
        return ["-quality", "100", "-define", "webp:lossless=true",
                "-define", "webp:exact=true"]
    raw = str(quality)
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= 100:
        raise ValueError("WebP lossy quality must be between 1 and 100.")
    return ["-quality", str(int(raw)), "-define", "webp:lossless=false"]


def conversion_webp_settings(config):
    mode = config.get("webp_mode", "auto")
    quality = config.get("webp_quality", "")
    webp_options(mode, quality)
    if mode != "auto" and config.get("format", "").lower() != "webp":
        raise ValueError("Explicit WebP mode requires WebP output.")
    return mode, str(int(quality)) if mode == "lossy" else ""


JXL_MODE_CHOICES = (("Automatic", "auto"), ("Lossless", "lossless"), ("Lossy", "lossy"))
JXL_DEFAULT_QUALITY = 90
JXL_DEFAULT_EFFORT = 3


HEIF_PRESETS = ("ultrafast", "fast", "medium", "slow", "veryslow")
HEIF_INPUTS = {"JPEG", "PNG", "TIFF", "WEBP", "HEIC", "AVIF"}
HEIF_KEYS = ("heif_quality", "heif_speed", "heif_depth")


def conversion_heif_settings(config):
    """Empty fields retain the existing automatic ImageMagick path."""
    quality, speed, depth = (config.get(k, "") for k in HEIF_KEYS)
    if (quality, speed, depth) == ("", "", ""):
        return None
    coder = format_class(config.get("format") or "")
    speeds = tuple("0123456789") if coder == "AVIF" else HEIF_PRESETS
    if coder not in ("AVIF", "HEIC"):
        raise ValueError("HEIF settings require AVIF or HEIC output.")
    if not isinstance(quality, str) or not re.fullmatch(r"[1-9][0-9]?|100", quality):
        raise ValueError("AVIF/HEIC quality must be 1 to 100.")
    if speed not in speeds or depth not in ("8", "10", "12"):
        raise ValueError("Invalid encoder speed or sample depth for " + coder)
    return quality, speed, depth


@cache
def _heif_probes():
    from kim_process import SingleFlightCapabilityCache
    return SingleFlightCapabilityCache()


def heif_backend(coder):
    from kim_process import backend_executable_identity, run_process
    identity = backend_executable_identity("heif-enc")
    if not identity:
        raise ValueError("Explicit AVIF/HEIC controls require heif-enc.")
    avif = coder == "AVIF"
    command = (identity[0], "-A" if avif else "--hevc", "-e", "aom" if avif else "x265")

    def probe():
        result = run_process([*command, "-P"], timeout=10)
        params = (result.stdout + result.stderr).decode(errors="replace")
        required = ("AOMedia", "speed,", "[0;9]") if avif else ("x265", "preset,", *HEIF_PRESETS)
        if result.returncode or not all(key in params for key in (*required, "quality,", "[0;100]")):
            raise ValueError("Missing qualified " + coder + " encoder controls.")
        return command

    return _heif_probes().get_or_probe((coder, identity), probe,
        revalidate=lambda: backend_executable_identity("heif-enc") == identity)


def qualify_heif_source(source, identity, source_format, coder, profile, depth):
    heif_backend(coder)
    if source_format not in HEIF_INPUTS:
        raise ValueError("Explicit AVIF/HEIC requires a qualified still raster source.")

    # Convert permits a reviewed primary-image derivative with disclosed
    # auxiliary JPEG losses. For AVIF inputs targeting Custom AVIF, a
    # standalone qualified alpha auxiliary item (without HDR or other
    # linked images) is preserved and verified below.
    # Raster transformations retain their stricter preservation policy.
    # All ordinary Convert qualification, protected inspection and final
    # output verification still apply.
    if source_format == "AVIF" and coder == "AVIF":
        from kim_heic_native import inspect as inspect_heic
        from kim_isobmff_verify import UnsafeBMFF, qualified_avif_alpha
        inventory = inspect_heic(source)
        hdr_properties = any(
            kind in (b"clli", b"mdcv")
            or (kind == b"colr" and value.startswith(b"nclx")
                and value[6:8] in (b"\0\x10", b"\0\x12"))
            for kind, value in inventory.properties
        )
        if hdr_properties or any(item.kind == b"tmap" for item in inventory.items):
            raise ValueError("Raster processing cannot safely preserve linked images or HDR")
        try:
            qualified_avif_alpha(inventory)
        except UnsafeBMFF as exc:
            raise ValueError("Raster processing cannot safely preserve linked images or HDR") from exc
    elif source_format != "JPEG":
        verify_raster_transform_input(source, source_format)

    result = inspect_image_source(source, identity, fields="%z|%[channels]|%[colorspace]\n")
    parts = result.stdout.decode("ascii", errors="replace").strip().split("|")
    if result.returncode or len(parts) != 3 or not parts[0].isdigit() or not 1 <= int(parts[0]) <= 16:
        raise ValueError("Cannot establish AVIF/HEIC source precision.")
    channels = parts[1].partition(" ")[0].lower()
    alpha = channels in ("srgba", "rgba", "graya")
    if channels not in ("srgb", "gray", "srgba", "rgba", "graya") or parts[2] not in ("sRGB", "Gray"):
        raise ValueError("Explicit AVIF/HEIC requires qualified sRGB or grayscale.")
    if alpha:
        opacity = inspect_image_source(
            source, identity, fields="%[opaque]\\n", full_decode=True,
        )
        observed = opacity.stdout.decode("ascii", errors="replace").strip().lower()
        if opacity.returncode or observed not in ("true", "false"):
            raise ValueError("Cannot establish AVIF/HEIC source transparency.")
        alpha = observed == "false"
    if alpha:
        source_depth = int(parts[0])
        target_depth = int(depth)
        if coder != "AVIF":
            raise ValueError(
                "Alpha preservation is blocked for Custom lossy HEIC output: "
                "the installed x265 encoder does not expose independent lossless alpha "
                "(lossless-alpha) and alters alpha samples even at quality 100. "
                "Use a qualified Custom AVIF output or a lossless format instead."
            )
        qualified_sources = {
            8: range(1, 9),
            10: (10,),
            12: (10, 12),
        }
        if source_depth not in qualified_sources.get(target_depth, ()):
            if target_depth == 8:
                raise ValueError(
                    f"Alpha preservation for 8-bit Custom AVIF requires an 8-bit or lower source; "
                    f"{source_depth}-bit source alpha would lose precision."
                )
            if source_depth <= 8:
                raise ValueError(
                    f"Alpha preservation for {target_depth}-bit Custom AVIF is blocked for {source_depth}-bit sources "
                    f"because libheif 16-bit scaling alters exact alpha values (including opaque 255). "
                    f"Use 8-bit Custom AVIF output instead."
                )
            raise ValueError(
                f"Alpha preservation for {target_depth}-bit Custom AVIF is not qualified for "
                f"{source_depth}-bit sources; higher-depth source alpha would lose precision or is unqualified."
            )
    if profile:
        expected_model = b"RGB " if parts[2] == "sRGB" else b"GRAY"
        profile_model = _validate_icc_profile_header(profile)
        if profile_model != expected_model:
            raise ValueError(
                "Explicit AVIF/HEIC requires a matching "
                + ("RGB" if parts[2] == "sRGB" else "grayscale")
                + " ICC profile."
            )
        if alpha and profile_model == b"GRAY":
            raise ValueError(
                "Alpha preservation with an embedded grayscale ICC profile is not yet qualified for Custom AVIF/HEIC."
            )
    return int(parts[0]), alpha


def avif_alpha_digest(source, identity, timeout, *, normalize=False, depth=8):
    sample_depth = "8" if int(depth) == 8 else "16"
    return _sample_digest(source, identity, timeout, normalize=normalize, depth=sample_depth)


def _sample_digest(source, identity, timeout, *, normalize=False, rgba=False, depth="8"):
    """Hash decoded 8- or 16-bit alpha or RGBA using bounded memory."""
    import hashlib
    import tempfile
    from kim_process import checkpoint

    with tempfile.TemporaryDirectory(prefix=".kimng-samples.") as private:
        raw = Path(private) / "alpha.raw"
        result = run_protected_image_encoder(source, identity, [
            "magick", "-",
            *(conversion_geometry_flags("AVIF") if normalize else []),
            *(["-alpha", "on"] if rgba else ["-alpha", "extract"]),
            "-depth", str(depth), ("rgba:" if rgba else "gray:") + str(raw),
        ], timeout=timeout)

        if result.returncode or not raw.is_file() or not raw.stat().st_size:
            raise ValueError("Cannot verify decoded image samples.")

        digest = hashlib.sha256()
        with raw.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                checkpoint()
                digest.update(chunk)

        return raw.stat().st_size, digest.digest()


def encode_heif(source, identity, destination, coder, settings, timeout, *, alpha=False, monochrome=False):
    import tempfile
    from kim_process import run_process
    quality, speed, depth = conversion_heif_settings(
        dict(zip(HEIF_KEYS, settings, strict=True), format=coder))
    command = heif_backend(coder)
    parameter = "speed=" if coder == "AVIF" else "preset="
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".kimng-heif.") as private:
        raster = Path(private) / "pixels.png"
        # libheif takes 8-bit samples directly and downsamples 16-bit PNG for 10/12.
        if alpha and (coder != "AVIF" or monochrome):
            raise ValueError("Unqualified AVIF/HEIC alpha encoding.")
        if monochrome:
            png_depth = "8" if depth == "8" else "16"
            stage_flags = [
                "-colorspace", "Gray", "+profile", "!icc,*",
                "-depth", png_depth,
                "-define", "png:color-type=0",
                "-define", "png:bit-depth=" + png_depth,
                f"PNG:{raster}",
            ]
        else:
            png = ("PNG32" if depth == "8" else "PNG64") if alpha else ("PNG24" if depth == "8" else "PNG48")
            stage_flags = ["-colorspace", "sRGB", "+profile", "!icc,*", f"{png}:{raster}"]
        result = run_protected_image_encoder(source, identity, [
            "magick", "-", *conversion_geometry_flags(coder), *stage_flags,
        ], timeout=timeout)
        if result.returncode:
            raise ValueError(result.stderr.decode(errors="replace") or "HEIF preparation failed.")
        verify_png_depth(raster, "8" if depth == "8" else "16")
        result = run_process([*command, "-q", quality, "-p", parameter + speed,
                              *(["-p", "lossless-alpha=true"] if alpha else []),
                              *([] if depth == "8" else ["-b", depth]),
                              "-o", str(destination), str(raster)], timeout=timeout)
        if result.returncode:
            raise ValueError(result.stderr.decode(errors="replace") or "HEIF encoding failed.")


# Portable capture/descriptive fields, not encoded raster layout or
# opaque camera structures. XMP languages and structured values retain
# their own namespace and representation; native IPTC-IIM is not mapped.
_HEIF_IFD0_TAGS = frozenset("""
    ImageDescription Make Model Software ModifyDate Artist Copyright
    XPTitle XPComment XPAuthor XPKeywords XPSubject Rating RatingPercent
    HostComputer
""".split())
_HEIF_CAPTURE_TAGS = frozenset("""
    ExposureTime FNumber ExposureProgram SpectralSensitivity ISO
    SensitivityType StandardOutputSensitivity RecommendedExposureIndex
    ISOSpeed ISOSpeedLatitudeyyy ISOSpeedLatitudezzz
    DateTimeOriginal CreateDate OffsetTime OffsetTimeOriginal OffsetTimeDigitized
    SubSecTime SubSecTimeOriginal SubSecTimeDigitized
    ShutterSpeedValue ApertureValue BrightnessValue ExposureCompensation
    MaxApertureValue SubjectDistance MeteringMode LightSource Flash FocalLength
    UserComment Temperature Humidity Pressure WaterDepth Acceleration CameraElevationAngle
    FlashEnergy ExposureIndex SensingMethod FileSource SceneType
    CustomRendered ExposureMode WhiteBalance DigitalZoomRatio FocalLengthIn35mmFormat
    SceneCaptureType GainControl Contrast Saturation Sharpness SubjectDistanceRange
    OwnerName CameraOwnerName SerialNumber BodySerialNumber LensInfo LensMake
    LensModel LensSerialNumber
""".split())
_HEIF_XMP_GROUPS = frozenset((
    "XMP-dc", "XMP-xmpRights", "XMP-iptcCore", "XMP-iptcExt",
    "XMP-photoshop", "XMP-xmp", "XMP-exif", "XMP-exifEX",
    "XMP-tiff", "XMP-aux",
))
_HEIF_XMP_EXCLUDED = frozenset((
    "Format", "Identifier", "ImageWidth", "ImageHeight", "ExifImageWidth",
    "ExifImageHeight", "PixelXDimension", "PixelYDimension", "Orientation",
    "BitsPerSample", "Compression", "PhotometricInterpretation", "SamplesPerPixel",
    "PlanarConfiguration", "YCbCrSubSampling", "YCbCrPositioning", "ColorSpace",
    "ICCProfile", "ColorMode", "XResolution", "YResolution", "ResolutionUnit",
    "ComponentsConfiguration", "CompressedBitsPerPixel", "FocalPlaneXResolution",
    "FocalPlaneYResolution", "FocalPlaneResolutionUnit", "ImageUniqueID",
    "SubjectArea", "SubjectLocation", "ImageRegion", "ImageRegionName",
    "RegionInfo", "Thumbnails", "Thumbnail", "DocumentAncestors",
    "DerivedFrom", "History", "Ingredients", "Manifest", "Pantry",
    "NativeDigest", "HasExtendedXMP", "XMPToolkit",
))


def heif_portable_metadata(fields):
    """Keep group-qualified values and every observed language/duplicate."""
    selected = {}
    for key, value in fields:
        group, *_, name = key.split(":") if ":" in key else ("", key)
        # Family 4 CopyN labels are observation indices, not write targets.
        qualified = group + ":" + name
        if group == "GPS":
            keep = name != "GPSVersionID"
        elif group == "IFD0":
            keep = name in _HEIF_IFD0_TAGS
        elif group == "ExifIFD":
            keep = name in _HEIF_CAPTURE_TAGS
        elif group in _HEIF_XMP_GROUPS:
            # Only selected EXIF/TIFF capture fields and GPS properties belong
            # to the new raster. Other descriptive namespaces are portable
            # except geometry, embedded images and document bookkeeping.
            base = name.split("-", 1)[0]
            if group in ("XMP-exif", "XMP-exifEX", "XMP-tiff", "XMP-aux"):
                keep = (base in _HEIF_CAPTURE_TAGS or base in _HEIF_IFD0_TAGS
                        or base.startswith("GPS"))
            else:
                keep = base not in _HEIF_XMP_EXCLUDED
            keep = keep and base not in _HEIF_XMP_EXCLUDED
        else:
            keep = False
        if keep:
            # ExifTool selectors are code-owned, exact group:tag names, never
            # interpreted as arbitrary options or source-supplied expressions.
            if not re.fullmatch(r"[A-Za-z0-9_-]+:[A-Za-z0-9_-]+", qualified):
                raise ValueError("Unsupported descriptive metadata selector")
            selected.setdefault(qualified, []).append(value)
    return selected


_HEIF_METADATA_FIELDS = ("-EXIF:all", "-XMP:all", "-n")


def validate_heif_metadata_warnings(warnings, source_format):
    # ExifTool still reads these PNG chunks. This advisory was already
    # disclosed by Convert review; do not suppress it or use -m on writes.
    for warning in warnings:
        if source_format == "PNG" and re.fullmatch(
            r"\[minor\] Text/EXIF chunk\(s\) found after PNG IDAT \(may be ignored by some readers\)(?: \[x[0-9]+\])?",
            warning,
        ):
            continue
        raise ValueError("Cannot establish portable AVIF/HEIC metadata: " + warning)


def restore_heif_metadata(source, identity, destination, coder, dimensions, timeout, *, source_format):
    """Copy portable embedded metadata, verify it and attach to a private stage."""
    import os
    import tempfile
    from kim_heic_native import _read
    from kim_isobmff_verify import verify_descriptive_attachment
    from kim_metadata_reader import embedded_fields
    from kim_process import check_source, metadata_diagnostics, checkpoint, source_token

    check_source(source, identity)
    warnings = []
    fields = embedded_fields(source, _HEIF_METADATA_FIELDS, warnings=warnings)
    validate_heif_metadata_warnings(warnings, source_format)
    check_source(source, identity)
    expected = heif_portable_metadata(fields)
    if not expected:
        return
    if any(len(values) != 1 for values in expected.values()):
        raise ValueError("Duplicate portable metadata requires additional AVIF/HEIC qualification.")
    destination = Path(destination)
    staged_identity = source_token(destination.lstat())
    # -o preserves the pristine native stage until metadata, its item graph,
    # and the unchanged encoded primary image have all been verified.
    with tempfile.TemporaryDirectory(prefix=".kimng-heif-metadata.", dir=destination.parent) as private:
        updated = Path(private) / destination.name
        exif = any(not key.startswith("XMP-") for key in expected)
        geometry = {}
        if exif:
            geometry = {"IFD0:Orientation": 1,
                        "ExifIFD:ExifImageWidth": dimensions[0],
                        "ExifIFD:ExifImageHeight": dimensions[1]}
        if any(key.startswith("XMP-") for key in expected):
            source_keys = {key.split(":")[0] + ":" + key.split(":")[-1] for key, _ in fields}
            for key, value in (("XMP-tiff:Orientation", 1),
                               ("XMP-tiff:ImageWidth", dimensions[0]),
                               ("XMP-tiff:ImageHeight", dimensions[1]),
                               ("XMP-exif:ExifImageWidth", dimensions[0]),
                               ("XMP-exif:ExifImageHeight", dimensions[1])):
                if key in source_keys:
                    geometry[key] = value
        args = ["exiftool", "-struct", "-n", "-TagsFromFile", "-",
                *["-" + key for key in expected],
                *["-" + key + "#=" + str(value) for key, value in geometry.items()],
                "-o", str(updated), "--", str(destination)]
        result = run_protected_image_encoder(source, identity, args, timeout=timeout)
        diagnostics = metadata_diagnostics(args, result.returncode, result.stderr.decode(errors="replace"))
        if result.returncode or diagnostics.strip() or not updated.is_file():
            raise ValueError("Cannot retain AVIF/HEIC metadata: " + (diagnostics.strip() or "metadata transfer failed"))
        check_source(destination, staged_identity)
        updated_identity = source_token(updated.lstat())
        observed_fields = embedded_fields(updated, _HEIF_METADATA_FIELDS)
        observed = heif_portable_metadata(observed_fields)
        if expected != observed:
            differing = sorted(key for key in expected.keys() | observed.keys()
                               if expected.get(key) != observed.get(key))
            raise ValueError("AVIF/HEIC metadata retention differs: " + ", ".join(differing))
        facts = {}
        for key, value in observed_fields:
            qualified = key.split(":")[0] + ":" + key.split(":")[-1]
            if qualified in geometry:
                facts.setdefault(qualified, []).append(value)
        if facts != {key: [value] for key, value in geometry.items()}:
            raise ValueError("AVIF/HEIC metadata geometry was not normalized.")
        original, _ = _read(destination)
        candidate, _ = _read(updated)
        verify_descriptive_attachment(original, candidate, "avif" if coder == "AVIF" else "heif")
        check_source(source, identity)
        check_source(destination, staged_identity)
        check_source(updated, updated_identity)
        checkpoint()
        os.replace(updated, destination)


def verify_heif_depth(destination, coder, depth, *, monochrome=False):
    """Cross-check primary codec configuration and associated pixel information."""
    from kim_heic_native import inspect
    inventory = inspect(Path(destination))
    avif = coder == "AVIF"
    brands = (b"avif",) if avif else (b"heic", b"heix")
    item = next(i for i in inventory.items if i.item_id == inventory.primary)
    if inventory.brands[0] not in brands or item.kind != (b"av01" if avif else b"hvc1"):
        raise ValueError("Encoded HEIF format differs from review.")
    properties = [inventory.properties[n - 1] for n, _ in item.properties]
    pixi = [v for k, v in properties if k == b"pixi"]
    codec = [v for k, v in properties if k == (b"av1C" if avif else b"hvcC")]
    bits = int(depth)
    expected_pixi = (
        [bytes([0, 0, 0, 0, 1, bits])]
        if monochrome
        else [bytes([0, 0, 0, 0, 3, bits, bits, bits])]
    )
    if len(codec) != 1 or pixi != expected_pixi:
        raise ValueError("Encoded HEIF sample depth differs from review.")
    data = codec[0]
    if avif:
        valid = (
            len(data) >= 4
            and data[0] == 129
            and data[2] & 96 == {8: 0, 10: 64, 12: 96}[bits]
            and (not monochrome or bool(data[2] & 16))
        )
    else:
        valid = len(data) >= 23 and data[0] == 1 and all(8 + (v & 7) == bits for v in data[17:19])
    if not valid:
        raise ValueError("Encoded HEIF codec depth differs from review.")


def conversion_jxl_settings(config):
    """Canonical reviewed reference-encoder settings; preserve automatic defaults."""
    mode = config.get("jxl_mode", "auto")
    quality = config.get("jxl_quality", "")
    effort = config.get("jxl_effort", "")
    if mode not in ("auto", "lossless", "lossy"):
        raise ValueError("Invalid JPEG XL encoding mode.")
    if mode == "auto":
        if quality != "" or effort != "":
            raise ValueError("JPEG XL quality and effort require an explicit mode.")
        return mode, "", ""
    if config.get("format", "").lower() != "jxl":
        raise ValueError("Explicit JPEG XL mode requires JPEG XL output.")
    if str(effort) not in tuple(str(n) for n in range(1, 10)):
        raise ValueError("JPEG XL encoder effort must be between 1 and 9.")
    if mode == "lossless":
        if quality != "":
            raise ValueError("JPEG XL quality requires Lossy mode.")
        return mode, "", str(effort)
    raw = str(quality)
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= 99:
        raise ValueError("JPEG XL lossy quality must be between 1 and 99.")
    return mode, str(int(raw)), str(effort)


def still_encoder_settings(fmt, options, quality):
    """Adapt shared quality controls to Convert's strict, mode-specific settings."""
    fmt = fmt.lower()
    if fmt == "webp":
        mode = options.get("webp_mode", "auto")
        return conversion_webp_settings(dict(format=fmt, webp_mode=mode,
                                             webp_quality=quality if mode == "lossy" else ""))
    if fmt == "jxl":
        mode = options.get("jxl_mode", "auto")
        effort = options.get("jxl_effort", JXL_DEFAULT_EFFORT)
        return conversion_jxl_settings(dict(format=fmt, jxl_mode=mode,
            jxl_quality=quality if mode == "lossy" else "",
            jxl_effort=effort if mode != "auto" else ""))
    raise ValueError("Expected WebP or JPEG XL")


def webp_quality_options(mode, quality):
    """Automatic preserves the pre-existing quality-driven WebP policy."""
    settings = still_encoder_settings("webp", {"webp_mode": mode}, quality)
    return webp_options(*settings) if mode != "auto" else ["-quality", str(quality)]


def jxl_options(settings=("auto", "", "")):
    mode, quality, effort = conversion_jxl_settings(dict(zip(
        ("format", "jxl_mode", "jxl_quality", "jxl_effort"), ("jxl", *settings), strict=True,
    )))
    if mode == "lossy":
        return ["-q", quality, "-e", effort, "-a", "0", "--resampling=1", "--ec_resampling=1", "--keep_invisible=1"]
    return ["-d", "0", "-e", effort or str(JXL_DEFAULT_EFFORT)]


def find_srgb_profile():
    """Return the first regular profile file in the shared Python search order."""
    return next((name for name in _encoding_data()["profile"].values() if Path(name).is_file()), None)


def magick_input(file_type):
    """Use seekable inherited stdin for stream-capable coders.

    ImageMagick sniffs bare '-' via a temporary file. Its HEIC delegate
    requires that named scratch input; native stream readers can use fd:0.
    The caller supplies the observed content type, never a filename suffix.
    """
    coder = file_type.upper()
    if coder in ('JPEG', 'PNG', 'WEBP', 'TIFF', 'GIF', 'BMP', 'PPM', 'JP2'):
        return coder + ':fd:0'
    return '-'




# Mainstream photographic RAW inputs handled by the installed
# ImageMagick/LibRaw backend. RAW writing is not implied.
RAW_INPUT_CODERS = frozenset({
    "ARW", "CR2", "CR3", "DNG", "NEF",
    "NRW", "ORF", "PEF", "RAF", "RW2",
})


def protected_decoder_operand(source):
    """Select a decoder where anonymous stdin detection is ambiguous.

    Selection is a decoder hint, not an assertion that the file is
    valid. The selected decoder must still establish actual image
    properties and successfully decode the required pixels.
    """
    suffix = Path(source).suffix.upper().lstrip(".")

    if suffix in RAW_INPUT_CODERS:
        return suffix + ":-"

    return {
        "TGA": "TGA:-",
        "ICB": "TGA:-",
        "VDA": "TGA:-",
        "VST": "TGA:-",
        "ICO": "ICO:-",
        "CUR": "CUR:-",
        "XWD": "XWD:-",
    }.get(suffix, "-")



def _raster_policy_directory():
    """Reuse one private ImageMagick policy directory per process."""
    import tempfile

    with _RASTER_POLICY_LOCK:
        global _RASTER_POLICY_DIRECTORY

        if _RASTER_POLICY_DIRECTORY is None:
            directory = tempfile.TemporaryDirectory(
                prefix="kimng-raster-policy."
            )

            try:
                (Path(directory.name) / "policy.xml").write_text(
                    '<policymap>'
                    '<policy domain="coder" rights="none" '
                    'pattern="{SVG,SVGZ,MSVG,RSVG}"/>'
                    '<policy domain="module" rights="none" pattern="SVG"/>'
                    '<policy domain="delegate" rights="none" '
                    'pattern="{svg,SVG,svg:decode,SVG:decode,msvg,rsvg}"/>'
                    '</policymap>',
                    encoding="utf-8",
                )
            except BaseException:
                directory.cleanup()
                raise

            _RASTER_POLICY_DIRECTORY = directory

        return _RASTER_POLICY_DIRECTORY.name


from threading import Lock as _RasterPolicyLock

_RASTER_POLICY_LOCK = _RasterPolicyLock()
_RASTER_POLICY_DIRECTORY = None


def _run_raster_process(arguments, *, stdin, timeout, env=None, stdout=subprocess.PIPE):
    """Run ordinary raster processing without unqualified SVG decoding."""
    import os

    from kim_process import run_process

    if Path(str(arguments[0])).name != "magick":
        return run_process(
            arguments, stdin=stdin, timeout=timeout, env=env, stdout=stdout
        )

    effective_env = dict(os.environ if env is None else env)
    directory = _raster_policy_directory()
    existing = effective_env.get("MAGICK_CONFIGURE_PATH")

    effective_env["MAGICK_CONFIGURE_PATH"] = (
        existing + os.pathsep + directory
        if existing else directory
    )

    return run_process(
        arguments,
        stdin=stdin,
        timeout=timeout,
        env=effective_env,
        stdout=stdout,
    )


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
        source_token,
    )

    source = Path(source)
    expected_identity = tuple(expected_identity)

    operand = protected_decoder_operand(source)

    if (
        operand != "-"
        and arguments
        and Path(str(arguments[0])).name == "magick"
    ):
        arguments = list(arguments)

        # Existing protected ImageMagick encoder calls
        # consume their source through one anonymous operand.
        # Do not modify already explicit operands.
        if arguments.count("-") == 1:
            arguments[arguments.index("-")] = operand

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

        result = _run_raster_process(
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


from typing import NamedTuple as _NamedTuple


class _JxlInfo(_NamedTuple):
    width: int
    height: int
    depth: int
    channels: str
    orientation: int
    has_icc: bool
    icc_colorspace: str
    has_jbrd: bool
    has_metadata_boxes: bool
    coding_mode: str = ""
    color_description: str = ""


_JXL_NON_METADATA_BOXES = frozenset({
    "JXL ", "ftyp", "jxll", "jxlc", "jxlp", "jbrd",
})


def _validate_icc_profile_header(profile):
    """Return the 4-byte ICC color space signature if structurally valid, else None."""
    if (
        not isinstance(profile, (bytes, bytearray))
        or len(profile) < 128
        or profile[36:40] != b"acsp"
        or int.from_bytes(profile[:4], "big") != len(profile)
    ):
        return None
    return bytes(profile[16:20])


def _jpeg_sof_channel_family_from_bytes(data):
    """Return 'RGB' or 'Grayscale' from JPEG SOF component count, or None."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    offset = 2
    size = len(data)
    while offset + 2 <= size:
        while offset < size and data[offset] == 0xFF:
            offset += 1
        if offset >= size:
            break
        marker = data[offset]
        offset += 1
        if marker in (0x00, 0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
            continue
        if marker in (0xD9, 0xDA):
            break
        if offset + 2 > size:
            break
        seg_len = int.from_bytes(data[offset:offset + 2], "big")
        if seg_len < 2 or offset + seg_len > size:
            break
        if marker in (0xC0, 0xC1, 0xC2, 0xC9, 0xCA):
            payload = data[offset + 2:offset + seg_len]
            if len(payload) < 6:
                return None
            ncomp = payload[5]
            if ncomp == 1:
                return "Grayscale"
            if ncomp == 3:
                return "RGB"
            return None
        offset += seg_len
    return None


def _inspect_jpeg_channel_family(source, expected_identity):
    """Read JPEG SOF channel family via protected O_NOATIME descriptor."""
    import os
    from kim_process import (
        checkpoint, check_source,
        open_inspection_fd, source_token,
    )

    expected_identity = tuple(expected_identity)
    checkpoint()
    check_source(source, expected_identity)

    limit = 4 * 1024 * 1024
    chunks = []
    total = 0
    family = None

    with os.fdopen(open_inspection_fd(source), "rb") as stream:
        if source_token(os.fstat(stream.fileno())) != expected_identity:
            raise ValueError("Source changed before JPEG header inspection")

        while total < limit:
            checkpoint()
            chunk = stream.read(min(65536, limit - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if len(chunks) == 1 and not chunk.startswith(b"\xff\xd8"):
                break
            family = _jpeg_sof_channel_family_from_bytes(b"".join(chunks))
            if family is not None:
                break

        if source_token(os.fstat(stream.fileno())) != expected_identity:
            raise ValueError("Source changed during JPEG header inspection")

    check_source(source, expected_identity)
    if family is None and chunks:
        family = _jpeg_sof_channel_family_from_bytes(b"".join(chunks))
    return family


def _parse_jxlinfo_output(output):
    """Parse jxlinfo (-v) stdout+stderr into a validated _JxlInfo observation."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]

    if (
        "JPEG XL animation," in output
        or any(line == "have_animation: 1" for line in lines)
    ):
        raise ValueError(
            "Animated JPEG XL is not qualified "
            "for still-image conversion"
        )

    records = []

    for line in lines:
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

        coding_mode = fields[2].strip() if len(fields) == 4 else ""
        records.append((width, height, depth, channels, coding_mode))

    if len(records) != 1:
        raise ValueError(
            "Cannot establish supported JPEG XL "
            "still-image properties: "
            + output.strip()[:1000]
        )

    width, height, depth, channels, coding_mode = records[0]

    if (
        width <= 0
        or height <= 0
        or width * height > 256_000_000
        or depth not in (8, 16)
    ):
        raise ValueError(
            "JPEG XL dimensions or sample depth "
            "exceed qualified limits"
        )

    color_records = [
        line for line in lines
        if line.startswith("Color space:")
    ]

    if (
        len(color_records) != 1
        or not (
            "sRGB transfer function," in color_records[0]
            or "icc profile" in color_records[0].lower()
        )
    ):
        raise ValueError(
            "JPEG XL color encoding requires "
            "additional qualification"
        )

    color_line = color_records[0]
    has_icc = "icc profile" in color_line.lower()
    icc_colorspace = ""
    if has_icc:
        cs_match = re.search(r'color space:\s*"([^"]{1,8})"', color_line)
        if cs_match is not None:
            icc_colorspace = cs_match.group(1)

    orientation = 1
    orientation_lines = [
        line for line in lines
        if line.startswith("Orientation:")
    ]

    if orientation_lines:
        if len(orientation_lines) != 1:
            raise ValueError("Ambiguous JPEG XL orientation")

        match = re.fullmatch(
            r"Orientation:\s*([1-8])(?:\s+.*)?",
            orientation_lines[0],
        )

        if match is None:
            raise ValueError("Unrecognized JPEG XL orientation")

        orientation = int(match.group(1))

    has_jbrd = any(
        line == "JPEG bitstream reconstruction data available"
        for line in lines
    )

    has_metadata_boxes = False
    for line in lines:
        if line.startswith("box:"):
            box_match = re.match(r'box:\s+type:\s+"(.{4})"', line)
            if (
                box_match is None
                or box_match.group(1) not in _JXL_NON_METADATA_BOXES
            ):
                has_metadata_boxes = True
                break
        elif "metadata:" in line.lower():
            has_metadata_boxes = True
            break

    return _JxlInfo(
        width=width,
        height=height,
        depth=depth,
        channels=channels,
        orientation=orientation,
        has_icc=has_icc,
        icc_colorspace=icc_colorspace,
        has_jbrd=has_jbrd,
        has_metadata_boxes=has_metadata_boxes,
        coding_mode=coding_mode,
        color_description=color_line,
    )


def _inspect_reference_jxl_info(source, timeout):
    require_reference_jxl()

    result = reference_jxl_run(
        ["jxlinfo", "-v", str(source)], timeout
    )

    output = (
        result.stdout + bytes([10]) + result.stderr
    ).decode("utf-8", errors="replace")

    return _parse_jxlinfo_output(output)


def inspect_reference_jxl(
    source, timeout, *, include_orientation=False
):
    info = _inspect_reference_jxl_info(source, timeout)

    if include_orientation:
        return (
            info.width, info.height, info.depth,
            info.channels, info.orientation,
        )

    return info.width, info.height, info.depth, info.channels


_JXL_PIPE_INSPECT_LIMIT = 16 * 1024 * 1024

_PAM_CHANNEL_SPECS = {
    "RGB": (3, "RGB"),
    "RGB+Alpha": (4, "RGB_ALPHA"),
    "Grayscale": (1, "GRAYSCALE"),
    "Grayscale+Alpha": (2, "GRAYSCALE_ALPHA"),
}


def _descriptor_stamp(fd):
    """Return a 9-field regular-file identity stamp for an open descriptor."""
    import os
    import stat

    info = os.fstat(fd)

    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Image inspection requires a regular file")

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


def _jxl_displayed_dimensions(info):
    if info.orientation in (5, 6, 7, 8):
        return info.height, info.width
    return info.width, info.height


def qualify_pam_source(source, identity, *, timeout=60):
    """Establish an independently observed PAM representation."""
    result = inspect_image_source(
        source, identity,
        fields="%z|%[channels]|%[colorspace]" + chr(10),
        timeout=timeout,
    )
    if result.returncode:
        raise ValueError("Cannot establish PAM source representation.")

    records = result.stdout.decode("ascii").strip().splitlines()
    if len(records) != 1:
        raise ValueError("PAM requires one qualified still image.")

    parts = records[0].split("|")
    if len(parts) != 3:
        raise ValueError("Invalid PAM source representation.")

    bits, channels, colorspace = parts
    channel_tokens = channels.lower().split()

    models = {
        ("gray", "Gray"): "Grayscale",
        ("graya", "Gray"): "Grayscale+Alpha",
        ("srgb", "sRGB"): "RGB",
        ("srgba", "sRGB"): "RGB+Alpha",
    }

    model = models.get(
        (channel_tokens[0], colorspace)
    ) if channel_tokens else None

    if model is None or bits not in ("8", "16"):
        raise ValueError(
            "PAM requires qualified 8-bit or 16-bit grayscale "
            "or sRGB samples, with optional alpha."
        )

    count, tuple_type = _PAM_CHANNEL_SPECS[model]
    return {
        "model": model,
        "tuple_type": tuple_type,
        "depth": count,
        "bits": int(bits),
        "maxval": 255 if bits == "8" else 65535,
    }


def verify_pam_output(
    destination, dimensions=None, *,
    tuple_type=None, depth=None, maxval=None,
):
    """Verify qualified PAM representation and exact raster length."""
    import os
    from kim_process import (
        check_source, checkpoint, open_inspection_fd, source_token,
    )

    destination = Path(destination)
    identity = source_token(destination.lstat())
    qualified = {
        name: count
        for count, name in _PAM_CHANNEL_SPECS.values()
    }

    checkpoint()
    check_source(destination, identity)

    with os.fdopen(open_inspection_fd(destination), "rb") as stream:
        initial = os.fstat(stream.fileno())
        if source_token(initial) != identity:
            raise ValueError("PAM changed before verification.")

        magic = stream.readline(64)
        if magic != b"P7\n":
            raise ValueError("Invalid PAM magic.")

        fields = {}
        header_bytes = len(magic)

        while header_bytes < 4096:
            line = stream.readline(
                min(256, 4096 - header_bytes)
            )
            if not line or not line.endswith(b"\n"):
                raise ValueError("Incomplete or oversized PAM header.")

            header_bytes += len(line)
            stripped = line.strip()

            if not stripped or stripped.startswith(b"#"):
                continue

            if stripped == b"ENDHDR":
                break

            parts = stripped.decode("ascii").split(None, 1)
            if len(parts) != 2:
                raise ValueError("Malformed PAM header field.")

            key, value = parts
            if key in fields:
                raise ValueError("Duplicate PAM header field: " + key)

            fields[key] = value
        else:
            raise ValueError("Incomplete or oversized PAM header.")

        required = {"WIDTH", "HEIGHT", "DEPTH", "MAXVAL", "TUPLTYPE"}
        if set(fields) != required:
            raise ValueError("Missing or unsupported PAM header fields.")

        numbers = ("WIDTH", "HEIGHT", "DEPTH", "MAXVAL")
        if any(not fields[key].isdecimal() for key in numbers):
            raise ValueError("Invalid PAM numeric field.")

        width, height, channels, samples = (
            int(fields[key]) for key in numbers
        )
        model = fields["TUPLTYPE"]

        if width <= 0 or height <= 0:
            raise ValueError("Invalid PAM dimensions.")

        if qualified.get(model) != channels:
            raise ValueError("Unsupported PAM channel representation.")

        if samples not in (255, 65535):
            raise ValueError("Unsupported PAM sample precision.")

        if dimensions is not None and (width, height) != tuple(dimensions):
            raise ValueError("PAM geometry differs from expected dimensions.")

        if tuple_type is not None and model != tuple_type:
            raise ValueError("PAM channel semantics differ from expectation.")

        if depth is not None and channels != depth:
            raise ValueError("PAM channel count differs from expectation.")

        if maxval is not None and samples != maxval:
            raise ValueError("PAM sample precision differs from expectation.")

        expected_size = (
            header_bytes + width * height * channels
            * (1 if samples == 255 else 2)
        )

        if initial.st_size != expected_size:
            raise ValueError("PAM raster payload size mismatch.")

        if source_token(os.fstat(stream.fileno())) != identity:
            raise ValueError("PAM changed during verification.")

    check_source(destination, identity)
    checkpoint()

    return {
        "width": width,
        "height": height,
        "depth": channels,
        "maxval": samples,
        "tuple_type": model,
    }


def _verify_pam_file(
    path, expected_width, expected_height, expected_depth, expected_channels
):
    """Verify the JPEG XL decoder's expected PAM representation."""
    spec = _PAM_CHANNEL_SPECS.get(expected_channels)
    if spec is None or expected_depth not in (8, 16):
        raise ValueError("Unsupported JPEG XL PAM verification contract")

    channels, tuple_type = spec

    verify_pam_output(
        path,
        (expected_width, expected_height),
        tuple_type=tuple_type,
        depth=channels,
        maxval=255 if expected_depth == 8 else 65535,
    )


def _jxl_metadata_boxes(source, identity, *, allow_compressed=False):
    """Read bounded metadata boxes, retaining compressed-box identities only."""

    import os
    from kim_isobmff_verify import read_box_header
    from kim_process import check_source, checkpoint, open_inspection_fd, source_token

    check_source(source, identity)
    result = {}
    with os.fdopen(open_inspection_fd(source), "rb") as stream:
        fd = stream.fileno()
        if source_token(os.fstat(fd)) != identity:
            raise ValueError("JPEG XL source changed.")
        position = 0
        for _ in range(4096):
            checkpoint()
            if position == identity[2]:
                break
            header = os.pread(fd, 16, position)
            if header.startswith(bytes.fromhex("ff0a")) and position == 0:
                break
            if len(header) < 8 or (header[:4] == bytes.fromhex("00000001") and len(header) < 16):
                raise ValueError("Truncated JPEG XL box header.")
            kind, start, end = read_box_header(header, 0, identity[2] - position)
            compressed = kind == b"brob"
            if compressed and allow_compressed:
                kind = os.pread(fd, 4, position + start)
                if kind not in (b"Exif", b"xml "):
                    raise ValueError("Unsupported compressed JPEG XL metadata box.")
            if kind in (b"Exif", b"xml "):
                if kind in result or not 0 < end - start <= 16 * 1024**2:
                    raise ValueError("Unsupported JPEG XL metadata size or duplicate box.")
                if compressed:
                    if end - start <= 4:
                        raise ValueError("Truncated compressed JPEG XL metadata.")
                    result[kind] = None
                else:
                    data = os.pread(fd, end - start, position + start)
                    if len(data) != end - start:
                        raise ValueError("Truncated JPEG XL metadata.")
                    result[kind] = data
            elif kind.decode("latin1") not in _JXL_NON_METADATA_BOXES or kind == b"jbrd":
                raise ValueError("Cannot preserve compressed or unknown JPEG XL boxes.")
            position += end
        else:
            raise ValueError("JPEG XL box limit exceeded.")
        if source_token(os.fstat(fd)) != identity:
            raise ValueError("JPEG XL source changed during metadata inspection.")
    check_source(source, identity)
    return result


def jxl_metadata_digests(source, identity):
    """Read only bounded EXIF/XMP boxes. Reject reconstruction and unknown boxes."""
    import hashlib
    return {
        kind: hashlib.sha256(data).digest()
        for kind, data in _jxl_metadata_boxes(source, identity).items()
    }


# The extra raw-profile inspections outweigh PNG staging on small images.
_JXL_METADATA_PAM_MIN_PIXELS = 8_000_000


def _read_raw_conversion_profile(source, identity, tag, timeout):
    import os
    from kim_process import (
        checkpoint, check_source, open_inspection_fd, run_bounded_process,
        source_token,
    )

    check_source(source, identity)
    with os.fdopen(open_inspection_fd(source), "rb") as stream:
        if source_token(os.fstat(stream.fileno())) != identity:
            raise ValueError("Source changed before metadata inspection")
        result = run_bounded_process(
            ["exiftool", "-a", "-b", "-" + tag, "-"],
            stdin=stream, limit=16 * 1024**2, timeout=timeout,
        )
        if source_token(os.fstat(stream.fileno())) != identity:
            raise ValueError("Source changed during metadata inspection")
    check_source(source, identity)
    checkpoint()
    if result.returncode or result.stderr.strip():
        raise ValueError("Cannot establish an exact " + tag + " profile")
    return result.stdout


def _qualified_jxl_conversion_profiles(source, identity, info, timeout):
    """Return exact EXIF/XMP profiles for a qualified normalized still."""
    from kim_jpeg_webp_metadata import orientation_from_exif
    from kim_process import ProcessCancelled, check_source, checkpoint

    if info.orientation != 1 or info.has_jbrd or info.channels not in ("RGB", "RGB+Alpha"):
        return None
    if info.has_icc:
        if info.icc_colorspace != "RGB ":
            return None
    elif "D65," not in info.color_description or "sRGB primaries," not in info.color_description:
        # A PAM cannot retain the PNG decoder's non-sRGB color declarations.
        return None

    try:
        boxes = _jxl_metadata_boxes(source, identity, allow_compressed=True)
        profiles = {}
        for kind, payload in boxes.items():
            tag = "EXIF" if kind == b"Exif" else "XMP"
            if payload is None:
                # ExifTool reads Brotli metadata boxes without decoding pixels.
                payload = _read_raw_conversion_profile(source, identity, tag, timeout)
            elif tag == "EXIF":
                # Only the standard zero-offset TIFF representation is qualified.
                if not payload.startswith(b"\0\0\0\0"):
                    return None
                payload = payload[4:]
                # Let the established metadata reader reject uncertain IFDs
                # (including unrecognized MakerNotes) before raster decoding.
                if _read_raw_conversion_profile(source, identity, tag, timeout) != payload:
                    return None

            if not payload:
                return None
            if tag == "EXIF":
                if orientation_from_exif(b"Exif\0\0" + payload) not in (None, 1):
                    return None
            else:
                # PNG iTXt carries UTF-8 XML. Retain other encodings on the
                # reference decoder's established metadata path.
                if b"\0" in payload:
                    return None
                payload.decode("utf-8", errors="strict")
            profiles[tag] = payload

        return profiles or None

    except ProcessCancelled:
        raise
    except (ValueError, OSError, subprocess.TimeoutExpired):
        # Unknown representations remain on the reference PNG path.
        check_source(source, identity)
        checkpoint()
        return None


def _write_jxl_metadata_carrier(path, profiles):
    """A one-pixel PNG carrying exact profiles for ImageMagick's -profile."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    with Path(path).open("xb") as stream:
        stream.write(b"\x89PNG\r\n\x1a\n")
        stream.write(chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)))
        if "EXIF" in profiles:
            stream.write(chunk(b"eXIf", profiles["EXIF"]))
        if "XMP" in profiles:
            stream.write(chunk(b"iTXt", b"XML:com.adobe.xmp\0\0\0\0\0" + profiles["XMP"]))
        stream.write(chunk(b"IDAT", zlib.compress(b"\0\0\0\0")))
        stream.write(chunk(b"IEND", b""))


def _verify_jxl_conversion_profiles(destination, profiles, timeout):
    from kim_process import ProcessCancelled, source_token, check_source, checkpoint

    identity = source_token(Path(destination).lstat())
    try:
        return all(
            _read_raw_conversion_profile(destination, identity, tag, timeout) == profiles.get(tag, b"")
            for tag in ("EXIF", "XMP")
        )
    except ProcessCancelled:
        raise
    except (ValueError, OSError, subprocess.TimeoutExpired):
        check_source(destination, identity)
        checkpoint()
        return False


def recompress_jxl(source, identity, output, settings, timeout):
    """Re-encode a qualified still and verify the metadata outside its codestream."""
    from kim_process import check_source

    header = qualify_jxl_recompression(source, identity, timeout)
    profile = inspect_protected_icc(source, identity, timeout=timeout) if header.has_icc else b""
    stamp, dimensions, verified = encode_reference_jxl(
        source, identity, output, source_profile=profile, timeout=timeout,
        jxl_settings=settings, portable_boxes=header.has_metadata_boxes)
    check_source(output, stamp)
    if dimensions != (header.width, header.height) or verified != profile:
        raise ValueError("JPEG XL geometry or profile changed.")
    final = _inspect_protected_jxl_header(output, stamp, timeout)
    if (header.depth, header.channels, header.orientation, header.has_icc) != (
            final.depth, final.channels, final.orientation, final.has_icc):
        raise ValueError("JPEG XL samples or orientation changed.")
    if header.has_metadata_boxes or final.has_metadata_boxes:
        if jxl_metadata_digests(source, identity) != jxl_metadata_digests(output, stamp):
            raise ValueError("JPEG XL embedded EXIF or XMP changed.")
    check_source(source, identity)


def qualify_jxl_recompression(source, identity, timeout=60):
    """Admit only normalized still rasters without unpreservable container data."""
    info = _inspect_protected_jxl_header(source, identity, timeout)
    if info.has_jbrd or info.orientation != 1:
        raise ValueError("JPEG XL recompression cannot preserve reconstruction data "
                         "or non-normal orientation.")
    if info.has_metadata_boxes and not jxl_metadata_digests(source, identity):
        raise ValueError("Cannot qualify JPEG XL metadata.")
    if info.depth not in (8, 16):
        raise ValueError("JPEG XL recompression requires 8-bit or 16-bit samples.")
    inspect_conversion_channel_properties(
        source, identity, timeout=timeout, require_srgb=True,
        profile_model=info.icc_colorspace.encode("ascii") if info.has_icc else None)
    return info


def _inspect_protected_jxl_header(source, expected_identity, timeout):
    """Inspect a protected JXL file's header with bounded identity-keyed caching.

    Uses an in-memory anonymous memfd (<= 16 MiB) fed from the open O_NOATIME
    descriptor so jxlinfo never touches source atime or creates disk copies.
    Files > 16 MiB fall back to bounded private staging via copy_protected_jxl.
    """
    import os
    import tempfile
    from kim_process import (
        checkpoint, check_source, open_inspection_fd,
        run_process, source_token,
    )

    require_reference_jxl()
    source = Path(source)
    expected_identity = tuple(expected_identity)

    checkpoint()
    check_source(source, expected_identity)

    fd = open_inspection_fd(source)
    try:
        if source_token(os.fstat(fd)) != expected_identity:
            raise ValueError("JPEG XL source changed before header inspection")

        stamp = _descriptor_stamp(fd)
        header = os.pread(fd, 12, 0)
        if not is_jxl_signature(header):
            raise ValueError("Invalid JPEG XL signature")

        with _IMAGE_OBSERVATION_LOCK:
            cached = _JXL_OBSERVATIONS.get(stamp)
            if cached is not None:
                _JXL_OBSERVATIONS.move_to_end(stamp)

        trace_count("cache.jxl_header.miss" if cached is None else "cache.jxl_header.hit")
        if cached is not None:
            if _descriptor_stamp(fd) != stamp:
                raise ValueError("JPEG XL source changed during header inspection")
            os.close(fd)
            fd = -1
            check_source(source, expected_identity)
            checkpoint()
            return cached

        file_size = stamp[2]
        if file_size > 1024 ** 3:
            raise ValueError("JPEG XL source exceeds the staging limit")

        info = None
        if file_size <= _JXL_PIPE_INSPECT_LIMIT and hasattr(os, "memfd_create"):
            mfd = -1
            try:
                mfd = os.memfd_create("kimng-jxlinfo", os.MFD_CLOEXEC)
            except OSError:
                mfd = -1

            if mfd >= 0:
                with os.fdopen(mfd, "wb+") as mem_stream:
                    remaining = file_size
                    offset = 0
                    while remaining:
                        checkpoint()
                        chunk = os.pread(fd, min(1024 ** 2, remaining), offset)
                        if not chunk:
                            raise ValueError("JPEG XL source truncated during inspection")
                        mem_stream.write(chunk)
                        offset += len(chunk)
                        remaining -= len(chunk)

                    if os.pread(fd, 1, offset):
                        raise ValueError("JPEG XL source grew during inspection")

                    if _descriptor_stamp(fd) != stamp:
                        raise ValueError("JPEG XL source changed during inspection")

                    os.close(fd)
                    fd = -1

                    mem_stream.flush()
                    mem_stream.seek(0)
                    checkpoint()
                    result = run_process(
                        ["jxlinfo", "-v", "/dev/stdin"],
                        stdin=mem_stream,
                        timeout=timeout,
                    )
                    checkpoint()

                if result.returncode:
                    raise ValueError(
                        result.stderr.decode("utf-8", errors="replace").strip()[:1500]
                        or "JPEG XL reference utility failed"
                    )

                output = (
                    result.stdout + bytes([10]) + result.stderr
                ).decode("utf-8", errors="replace")
                info = _parse_jxlinfo_output(output)

        if info is None:
            os.close(fd)
            fd = -1
            with tempfile.TemporaryDirectory(
                prefix="kimng-jxl-info."
            ) as temporary:
                staged = Path(temporary) / "source.jxl"
                copy_protected_jxl(source, expected_identity, staged)
                info = _inspect_reference_jxl_info(staged, timeout)
    finally:
        if fd >= 0:
            os.close(fd)

    check_source(source, expected_identity)
    checkpoint()

    with _IMAGE_OBSERVATION_LOCK:
        _JXL_OBSERVATIONS[stamp] = info
        _JXL_OBSERVATIONS.move_to_end(stamp)
        while len(_JXL_OBSERVATIONS) > _IMAGE_OBSERVATION_LIMIT:
            _JXL_OBSERVATIONS.popitem(last=False)

    return info


def _decode_reference_jxl_to_pam(
    source,
    expected_identity,
    destination_pam,
    timeout,
    *,
    icc_destination=None,
    private_staged=False,
):
    """Decode a JXL file to verified uncompressed PAM (zero-copy via O_NOATIME stdin)."""
    from kim_process import check_source, checkpoint

    require_reference_jxl()
    source = Path(source)
    destination_pam = Path(destination_pam)

    if private_staged:
        checkpoint()
        check_source(source, expected_identity)
        info = _inspect_reference_jxl_info(source, timeout)
        args = ["djxl", str(source), str(destination_pam)]
        if icc_destination is not None:
            args.append(f"--icc_out={icc_destination}")
        reference_jxl_run(args, timeout)
    else:
        info = _inspect_protected_jxl_header(source, expected_identity, timeout)
        args = ["djxl", "-", str(destination_pam)]
        if icc_destination is not None:
            args.append(f"--icc_out={icc_destination}")
        result = run_protected_image_encoder(
            source,
            expected_identity,
            args,
            timeout=timeout,
        )
        if result.returncode:
            raise ValueError(
                result.stderr.decode("utf-8", errors="replace").strip()[:1500]
                or "JPEG XL reference utility failed"
            )

    disp_width, disp_height = _jxl_displayed_dimensions(info)
    _verify_pam_file(
        destination_pam,
        disp_width,
        disp_height,
        info.depth,
        info.channels,
    )
    check_source(source, expected_identity)
    return disp_width, disp_height, info


def decode_reference_jxl(
    source, expected_identity, destination, timeout, *, icc_destination=None
):
    from kim_process import check_source, source_token

    require_reference_jxl()

    info = _inspect_protected_jxl_header(source, expected_identity, timeout)
    width, height = _jxl_displayed_dimensions(info)
    depth = info.depth
    channels = info.channels

    destination = Path(destination)
    args = ["djxl", "-", str(destination)]
    if icc_destination is not None:
        args.append(f"--icc_out={icc_destination}")

    result = run_protected_image_encoder(
        source,
        expected_identity,
        args,
        timeout=timeout,
    )
    if result.returncode:
        raise ValueError(
            result.stderr.decode("utf-8", errors="replace").strip()[:1500]
            or "JPEG XL reference utility failed"
        )

    records = inspect_protected_image(
        destination,
        source_token(destination.lstat()),
        full_decode=True,
        include_orientation=True,
        timeout=timeout,
    )

    if (
        len(records) != 1
        or records[0][:3] != ("PNG", width, height)
        or records[0][3] not in ("Undefined", "TopLeft")
    ):
        raise ValueError(
            "Decoded JPEG XL geometry or orientation mismatch "
            f"(expected normalized PNG {width}x{height}, "
            f"got {records!r})"
        )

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

    check_source(source, expected_identity)
    return width, height














def encode_reference_jxl(
    source, expected_identity, destination,
    *, background_flags=(), timeout=180,
    source_profile=b"", direct_jpeg_observation=None, prepared_png=False, portable_boxes=False,
    jxl_settings=("auto", "", ""),
):
    import tempfile
    from kim_process import (
        check_source, source_token, checkpoint, stage,
        ProcessCancelled,
    )

    require_reference_jxl()
    options = jxl_options(jxl_settings)
    if prepared_png:
        # Recipe metadata writes need a container even for a bare RGB raster.
        options.append("--container=1")
    mode = jxl_settings[0]
    lossy = mode == "lossy"
    profile_model = _validate_icc_profile_header(source_profile) if source_profile else None
    if lossy and source_profile:
        if profile_model not in (b"RGB ", b"GRAY"):
            raise ValueError("Lossy JPEG XL requires a qualified RGB or grayscale ICC profile.")
        # Keep samples in the source ICC color space instead of using XYB.
        # The existing decoded-display ICC comparison remains mandatory.
        options.append("--disable_perceptual_optimizations")

    destination = Path(destination)

    if destination.exists() or destination.is_symlink():
        raise ValueError("JPEG XL staging destination already exists")

    with tempfile.TemporaryDirectory(
        prefix=".kimng-jxl-encode.",
        dir=destination.parent,
    ) as temporary:
        workspace = Path(temporary)
        raster = workspace / "source.png"
        decoded_pam = workspace / "verified.pam"
        verified_icc_path = workspace / "verified.icc"

        if direct_jpeg_observation is not None and not background_flags and not lossy:
            obs_tuple = tuple(direct_jpeg_observation)
            if len(obs_tuple) == 4:
                obs_width, obs_height, obs_orientation, expected_channels = obs_tuple
            elif len(obs_tuple) == 3:
                obs_width, obs_height, obs_orientation = obs_tuple
                expected_channels = None
            else:
                raise ValueError("Invalid direct JPEG observation")

            profile_model = (
                _validate_icc_profile_header(source_profile)
                if source_profile
                else None
            )
            direct_color_eligible = (
                not source_profile
                or (
                    profile_model in (b"RGB ", b"GRAY")
                    and (
                        expected_channels is None
                        or (expected_channels == "RGB" and profile_model == b"RGB ")
                        or (expected_channels == "Grayscale" and profile_model == b"GRAY")
                    )
                )
            )

            if direct_color_eligible:
                stage("Preparing lossless JPEG recompression")
                staged_jpeg = workspace / "source.jpg"
                reconstructed = workspace / "reconstructed.jpg"
                candidate = workspace / "direct.jxl"
                direct_icc_path = workspace / "direct.icc"

                copy_protected_jxl(
                    source, expected_identity, staged_jpeg
                )

                direct_verified = False
                verified_direct_profile = b""

                try:
                    stage("Recompressing JPEG losslessly")
                    reference_jxl_run(
                        [
                            "cjxl", str(staged_jpeg), str(candidate),
                            *options,
                            "--lossless_jpeg=1",
                        ],
                        timeout,
                    )

                    stage("Verifying exact JPEG reconstruction")
                    identity = source_token(candidate.lstat())

                    info = _inspect_reference_jxl_info(candidate, timeout)
                    width = info.width
                    height = info.height

                    if (
                        (info.width, info.height, info.orientation)
                        != (obs_width, obs_height, obs_orientation)
                        or info.depth != 8
                        or not info.has_jbrd
                        or info.channels not in ("RGB", "Grayscale")
                        or (
                            expected_channels is not None
                            and info.channels != expected_channels
                        )
                    ):
                        raise ValueError(
                            "Direct JPEG XL properties are not qualified"
                        )

                    if source_profile:
                        expected_icc_cs = (
                            "RGB " if info.channels == "RGB" else "GRAY"
                        )
                        if (
                            not info.has_icc
                            or info.icc_colorspace != expected_icc_cs
                            or profile_model != expected_icc_cs.encode("ascii")
                        ):
                            raise ValueError(
                                "Direct JPEG XL color encoding does not match source ICC"
                            )
                    elif info.has_icc:
                        raise ValueError(
                            "Direct JPEG XL unexpectedly introduced an ICC profile"
                        )

                    reference_jxl_run(
                        ["djxl", str(candidate), str(reconstructed)],
                        timeout,
                    )

                    if staged_jpeg.stat().st_size != reconstructed.stat().st_size:
                        raise ValueError("JPEG reconstruction size mismatch")

                    with (
                        staged_jpeg.open("rb") as original_jpeg,
                        reconstructed.open("rb") as rebuilt_jpeg,
                    ):
                        while True:
                            checkpoint()
                            block = original_jpeg.read(1024 ** 2)
                            if block != rebuilt_jpeg.read(1024 ** 2):
                                raise ValueError(
                                    "JPEG reconstruction differs from original"
                                )
                            if not block:
                                break

                    if source_profile:
                        stage("Verifying embedded color profile")
                        reference_jxl_run(
                            [
                                "djxl",
                                str(candidate),
                                "/dev/null",
                                "--output_format=pam",
                                f"--icc_out={direct_icc_path}",
                            ],
                            timeout,
                        )
                        if (
                            not direct_icc_path.is_file()
                            or direct_icc_path.read_bytes() != source_profile
                        ):
                            raise ValueError(
                                "Direct JPEG XL failed exact display ICC retention"
                            )
                        verified_direct_profile = source_profile

                    check_source(candidate, identity)
                    direct_verified = True

                except ProcessCancelled:
                    raise
                except ValueError:
                    # Unsupported JPEG reconstruction falls back to the
                    # qualified primary-image raster conversion.
                    # Source identity failures never authorize fallback.
                    checkpoint()
                    check_source(source, expected_identity)

                if direct_verified:
                    check_source(source, expected_identity)
                    import os

                    os.link(candidate, destination)
                    candidate.unlink()
                    return (
                        source_token(destination.lstat()),
                        (width, height),
                        verified_direct_profile,
                    )

                stage("Preparing primary-image raster fallback")

        stage("Preparing intermediate image")
        source_depth = source_alpha = None
        if lossy:
            source_depth, source_alpha = inspect_conversion_channel_properties(
                source, expected_identity, timeout=timeout, require_srgb=True,
                profile_model=profile_model,
            )
        if prepared_png:
            # Only an invocation-private, already processed raster may use this path.
            check_source(source, expected_identity)
            raster = Path(source)
        elif protected_jxl_signature(source, expected_identity):
            if portable_boxes:
                options.append("--compress_boxes=0")
            decode_reference_jxl(
                source, expected_identity, raster, timeout
            )
        else:
            encode_staged_conversion(
                source,
                raster,
                coder="PNG",
                jpeg_flags=(
                    "-define", "png:compression-level=0",
                ),
                background_flags=background_flags,
                expected_identity=expected_identity,
                timeout=timeout,
            )

        # JPEG XL verification currently qualifies 8-bit and
        # 16-bit samples. Expand sub-byte PNG representations
        # without changing their decoded pixel values.
        with raster.open("rb") as stream:
            header = stream.read(26)

        if (
            len(header) != 26
            or header[:8] != bytes(
                [137, 80, 78, 71, 13, 10, 26, 10]
            )
            or header[12:16] != b"IHDR"
        ):
            raise ValueError(
                "Invalid JPEG XL intermediate PNG"
            )

        if header[24] in (1, 2, 4):
            expanded = workspace / "expanded.png"

            reference_jxl_run(
                [
                    "magick", str(raster),
                    "-depth", "8",
                    "-define", "png:bit-depth=8",
                    "-define", "png:compression-level=0",
                    f"PNG:{expanded}",
                ],
                timeout,
            )

            reference_jxl_run(
                [
                    "magick", "compare",
                    "-metric", "AE",
                    str(raster), str(expanded),
                    "null:",
                ],
                timeout,
            )

            with expanded.open("rb") as stream:
                expanded_header = stream.read(26)

            if (
                len(expanded_header) != 26
                or expanded_header[24] != 8
            ):
                raise ValueError(
                    "JPEG XL sample expansion failed"
                )

            raster = expanded
            header = expanded_header

        if lossy:
            raster_identity = source_token(raster.lstat())
            raster_depth, raster_alpha = inspect_conversion_channel_properties(
                raster, raster_identity, timeout=timeout, require_srgb=True,
                profile_model=profile_model,
            )
            if (raster_depth not in (8, 16) or raster_alpha is None or
                    (source_depth is not None and raster_depth < source_depth) or
                    (source_alpha is True and not raster_alpha)):
                raise ValueError("JPEG XL intermediate changed sample depth or transparency.")
            if inspect_protected_icc(raster, raster_identity, timeout=timeout) != source_profile:
                raise ValueError("JPEG XL intermediate changed the source ICC profile.")

        stage("Encoding lossy JPEG XL" if lossy else "Encoding lossless JPEG XL")
        reference_jxl_run(
            [
                "cjxl", str(raster), str(destination),
                *options,
            ],
            timeout,
        )

        verified_identity = source_token(destination.lstat())

        # Keep stored geometry distinct from the raster geometry
        # returned after the decoder applies orientation.
        stored_width = int.from_bytes(header[16:20], "big")
        stored_height = int.from_bytes(header[20:24], "big")

        raster_observations = inspect_protected_image(
            raster,
            source_token(raster.lstat()),
            include_orientation=True,
            timeout=timeout,
        )

        if (
            len(raster_observations) != 1
            or raster_observations[0][:3]
            != ("PNG", stored_width, stored_height)
        ):
            raise ValueError("Invalid intermediate raster geometry")

        raster_orientation = raster_observations[0][3]

        stage("Decoding JPEG XL for verification")

        disp_width, disp_height, verified_info = _decode_reference_jxl_to_pam(
            destination,
            verified_identity,
            decoded_pam,
            timeout,
            icc_destination=verified_icc_path if source_profile else None,
            private_staged=True,
        )
        dimensions = (disp_width, disp_height)

        if lossy:
            color = verified_info.color_description
            if source_profile:
                # jxlinfo reports non-XYB codestreams as "(possibly) lossless"
                # even when cjxl encoded with an explicit lossy distance.
                expected_model = "RGB " if verified_info.channels.startswith("RGB") else "GRAY"
                color_ok = (verified_info.coding_mode in ("lossy", "(possibly) lossless")
                            and verified_info.has_icc
                            and verified_info.icc_colorspace == expected_model
                            and profile_model == expected_model.encode("ascii"))
            else:
                color_ok = (verified_info.coding_mode == "lossy"
                            and not verified_info.has_icc and "D65," in color
                            and (not verified_info.channels.startswith("RGB") or "sRGB primaries," in color))
            if not color_ok or verified_info.has_jbrd:
                raise ValueError("Encoded JPEG XL mode or color encoding differs from reviewed settings.")
            if (verified_info.depth != header[24] or
                    verified_info.channels.endswith("+Alpha") != raster_alpha):
                raise ValueError("Encoded JPEG XL changed sample depth or transparency.")
        elif mode == "lossless" and verified_info.coding_mode == "lossy":
            raise ValueError("Encoded JPEG XL mode differs from reviewed settings.")

        stage("Verifying transparency" if lossy else "Verifying lossless pixel equivalence")

        comparison_raster = raster

        # Compare displayed pixels in the same orientation.
        # The original staging raster and its metadata are retained.
        if raster_orientation not in ("Undefined", "TopLeft"):
            comparison_raster = workspace / "oriented.png"

            reference_jxl_run(
                [
                    "magick", str(raster),
                    "-auto-orient",
                    "-define", "png:compression-level=0",
                    f"PNG:{comparison_raster}",
                ],
                timeout,
            )

        expected_decoded_dimensions = (
            (stored_height, stored_width)
            if raster_orientation in (
                "LeftTop", "RightTop",
                "RightBottom", "LeftBottom",
            )
            else (stored_width, stored_height)
        )

        if dimensions != expected_decoded_dimensions:
            raise ValueError(
                "JPEG XL changed displayed image geometry"
            )

        if not lossy or raster_alpha:
            compare_flags = ["-channel", "A"] if lossy else []
            result = reference_jxl_run(
                ["magick", "compare", *compare_flags, "-metric", "AE",
                 str(comparison_raster), str(decoded_pam), "null:"],
                timeout,
            )
            metric = result.stderr.decode("ascii", errors="replace").strip()
            if "".join(metric.split()) not in ("0", "0(0)"):
                raise ValueError("JPEG XL transparency equivalence was not established" if lossy else
                                 "Lossless JPEG XL pixel equivalence was not established")

        verified_profile = b""
        if source_profile:
            stage("Verifying embedded color profile")
            if (
                not verified_info.has_icc
                or not verified_icc_path.is_file()
            ):
                raise ValueError(
                    "Encoded image failed exact ICC profile retention"
                )

            verified_profile = verified_icc_path.read_bytes()

            if verified_profile != source_profile:
                raise ValueError(
                    "Encoded image failed exact ICC profile retention"
                )

        check_source(destination, verified_identity)

    check_source(source, expected_identity)
    return (
        verified_identity,
        (stored_width, stored_height),
        verified_profile,
    )


def encode_staged_conversion(
    source, destination, *,
    coder="",
    jpeg_flags=(),
    background_flags=(),
    expected_identity=None,
    limits=(),
    timeout=180,
    env=None,
    source_profile=b"",
    direct_jpeg_observation=None,
    jxl_settings=("auto", "", ""),
    input_profile_path=None,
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

        return encode_reference_jxl(
            source,
            expected_identity,
            destination,
            background_flags=background_flags,
            timeout=timeout,
            source_profile=source_profile,
            direct_jpeg_observation=direct_jpeg_observation,
            jxl_settings=jxl_settings,
        )

    if (
        expected_identity is not None
        and protected_jxl_signature(source, expected_identity)
    ):
        from kim_process import source_token, check_source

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

    profile_flags = (
        ("-profile", str(input_profile_path))
        if input_profile_path is not None
        else ()
    )

    flags = (
        *profile_flags,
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


@trace_span("output.verification", detail=False)
def verify_encoded_still_image(
    stage_path,
    expected_coder,
    expected_width,
    expected_height,
    *,
    allow_format_aliases=False,
    expected_depth=None,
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
            fields='%m %w %h %n %z\n' if expected_depth else '%m %w %h %n\\n',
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
    if expected_depth and (len(fields) != 5 or fields.pop() != str(expected_depth)):
        raise ValueError("Decoded HEIF sample depth differs from review.")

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

        from kim_process import source_token

        expected = source_token(destination.lstat())

        return inspect_protected_icc(
            destination, expected, timeout=timeout
        )

    if read_profile() == source_profile:
        return False

    if not allow_restore:
        raise ValueError(
            "Encoded image failed exact ICC profile retention"
        )

    # Validate the ICC header before interpreting its
    # declared input color model.
    profile_model = _validate_icc_profile_header(source_profile)
    if profile_model is None:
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
    from kim_process import checkpoint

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

        result = _run_raster_process(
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
_JXL_OBSERVATIONS = _InspectionCache()
_IMAGE_OBSERVATION_LOCK = _InspectionLock()
_IMAGE_OBSERVATION_LIMIT = 16384

_OBSERVATION_FIELDS = (
    "%m", "%w", "%h", "%n", "%[orientation]",
    "%z", "%[colorspace]", "%[channels]",
)

_OBSERVATION_FORMAT = "|".join(_OBSERVATION_FIELDS) + "\n"

# Explicit compatible output projections. Other formats
# retain their existing decoder behavior.
_OBSERVATION_PROJECTIONS = {
    "%m|%w|%h\n": (0, 1, 2),
    "%m|%w|%h|%[orientation]\n": (0, 1, 2, 4),
    "%m|%w|%h|%n\n": (0, 1, 2, 3),
    "%m|%w|%h|%n|%[orientation]\n": (0, 1, 2, 3, 4),
    "%m|%w|%h|%[orientation]|%[colorspace]|%n\n": (0, 1, 2, 4, 6, 3),
    "%m|%w|%h|%n|%[orientation]|%z|%[colorspace]\n": (0, 1, 2, 3, 4, 5, 6),
    "%m|%w|%h|%n|%[orientation]|%z|%[colorspace]|%[channels]\n": (0, 1, 2, 3, 4, 5, 6, 7),
    "%m %w %h %n %z\n": (0, 1, 2, 3, 5),
    "%m %w %h %n\n": (0, 1, 2, 3),
    "%m %w %h\n": (0, 1, 2),
    "%m %w %h": (0, 1, 2),
    "%w|%h|%[orientation]\n": (1, 2, 4),
    "%w|%h|%z|%[colorspace]\n": (1, 2, 5, 6),
    "%w|%h\n": (1, 2),
    "%w %h": (1, 2),
    "%z|%[channels]|%[colorspace]\n": (5, 7, 6),
    "%z|%[channels]\n": (5, 7),
    "%z|%[channels]": (5, 7),
    "%[orientation]\n": (4,),
    "%[orientation]": (4,),
    "%[colorspace]|%z\n": (6, 5),
    "%[colorspace]|%z": (6, 5),
    "%[colorspace]\n": (6,),
    "%[colorspace]": (6,),
}


def inspect_still_image_header(
    path,
    fd,
    *,
    allowed=("JPEG", "PNG", "WEBP", "AVIF", "TIFF", "BMP", "PPM", "HEIC", "PSD", "GIF", "JP2", "JXL"),
    error_type=ValueError,
):
    """Protected single-frame header/dimension inspection without Recipe coupling."""
    import json
    import os
    from pathlib import Path
    from kim_process import (
        PNGInspectionError,
        has_psd_signature,
        inspect_still_png,
        run_process,
        source_token,
        webp_chunks,
        webp_extended_flags,
    )
    from kim_psd_source import PSDError, prepared_read

    path = Path(path)
    try:
        with prepared_read(
            [
                "exiftool", "-json", "-G1", "-a", "-n",
                "-FileType", "-ImageWidth", "-ImageHeight",
                "-Orientation", "-MajorBrand", "-AnimationIterations", "-",
            ],
            str(path),
            fd,
        ) as (resolved, stdin):
            res = run_process(resolved, timeout=120, text=True, stdin=stdin)
    except (OSError, PSDError) as exc:
        raise error_type(str(exc)) from exc
    if res.returncode or "Error:" in (res.stderr or ""):
        raise error_type("exiftool: " + (res.stderr or res.stdout)[-1500:])
    grouped = json.loads(res.stdout)[0]
    info = {key.split(":")[-1]: value for key, value in grouped.items()}
    if "IFD0:Orientation" in grouped:
        info["Orientation"] = grouped["IFD0:Orientation"]
    file_type = canonical_file_type(grouped.get("File:FileType"))
    info["FileType"] = file_type

    if has_psd_signature(fd) != (file_type == "PSD"):
        raise error_type("Photoshop signature and container type disagree")
    if file_type == "APNG":
        raise error_type("Animated PNG is unavailable; use the existing animation menus.")
    if file_type not in allowed:
        raise error_type("Unsupported input image format: " + str(file_type))
    if info.get("AnimationIterations") is not None:
        raise error_type("Animated images are unavailable; use the existing animation menus.")
    if info.get("MajorBrand") in ("avis", "msf1", "hevs", "hevm", "heis"):
        raise error_type("Image sequences are unavailable; select a single still image.")
    if file_type == "WEBP":
        try:
            animated = any(
                tag in (b"ANIM", b"ANMF")
                or (tag == b"VP8X" and webp_extended_flags(fd, offset, length) & 2)
                for tag, offset, length in webp_chunks(fd)
            )
        except ValueError as exc:
            raise error_type(str(exc)) from exc
        if animated:
            raise error_type("Animated WebP is unavailable; use the existing animation menus.")
    if file_type == "PNG":
        try:
            inspect_still_png(fd)
        except PNGInspectionError as exc:
            raise error_type(str(exc)) from exc

    if file_type == "JXL":
        stamp = source_token(os.fstat(fd))
        header = _inspect_protected_jxl_header(path, stamp, 60)
        if header.orientation != 1 or header.depth not in (8, 16):
            raise error_type("JPEG XL requires normalized 8-bit or 16-bit still images.")
        info["_magick_depth"] = header.depth
        info["_magick_colorspace"] = "srgb" if header.channels.startswith("RGB") else "gray"
        info["_jbrd"] = header.has_jbrd
        return info, "jxl", header.width, header.height

    frames = inspect_image_fields(
        path,
        fd=fd,
        fields="%m %w %h\n",
        file_type=file_type,
        error_type=error_type,
    ).splitlines()
    if len(frames) != 1:
        raise error_type("Only single-frame images are supported")
    fmt, width, height = frames[0].split()
    fmt = canonical_file_type(fmt)
    if fmt.upper() not in allowed:
        raise error_type("Unsupported input image format: " + fmt)
    return info, fmt.lower(), int(width), int(height)


def inspect_image_fields(
    path,
    *,
    fd=None,
    fields,
    file_type=None,
    full_decode=False,
    limits=(),
    timeout=120,
    error_type=ValueError,
):
    """Inspect image fields through a protected descriptor with PSD support."""
    import os
    import subprocess
    from pathlib import Path
    from kim_process import (
        check_source,
        open_inspection_fd,
        source_token,
    )
    inspection_identity = source_token
    from kim_psd_source import PSDError, prepared_read

    path = os.path.abspath(path)
    operand = magick_input(file_type) if file_type is not None else "-"
    owned = fd is None
    if owned:
        fd = open_inspection_fd(path)

    try:
        before = inspection_identity(os.fstat(fd))
        expected = source_token(os.fstat(fd))
        check_source(Path(path), expected)

        args = ["magick", "identify", operand]
        with prepared_read(args, path, fd) as (resolved, stdin):
            if stdin is None:
                composite = resolved[-1]
                composite_fd = open_inspection_fd(composite)
                try:
                    result = inspect_image_descriptor(
                        composite_fd,
                        fields=fields,
                        full_decode=full_decode,
                        limits=limits,
                        timeout=timeout,
                        regard_warnings=False,
                    )
                finally:
                    os.close(composite_fd)
            else:
                result = inspect_image_descriptor(
                    stdin,
                    fields=fields,
                    full_decode=full_decode,
                    operand=resolved[-1],
                    limits=limits,
                    timeout=timeout,
                    regard_warnings=False,
                )

        if (
            inspection_identity(os.fstat(fd)) != before
            or inspection_identity(os.stat(path, follow_symlinks=False)) != before
        ):
            raise error_type("Source changed during image inspection")

        check_source(Path(path), expected)
        diagnostic = result.stderr.decode("utf-8", errors="replace")
        if result.returncode or "Warning:" in diagnostic or "Error:" in diagnostic:
            raise error_type(
                "identify: "
                + (diagnostic or result.stdout.decode("utf-8", errors="replace"))[-1500:]
            )
        return result.stdout.decode("utf-8")
    except (OSError, subprocess.TimeoutExpired, PSDError) as exc:
        raise error_type(str(exc)) from exc
    finally:
        if owned:
            os.close(fd)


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
    ):
        trace_started = trace_clock()
        if full_decode:
            trace_count("image.header.full_decode")
            span_name = "image.inspect.full_decode"
        else:
            trace_count("image.header.uncached")
            span_name = "image.inspect.header_only"
        try:
            return _decode_image_descriptor(fd, **options)
        finally:
            trace_interval(span_name, trace_started, detail=False)

    expected = _descriptor_stamp(fd)
    trace_started = trace_clock()

    with _IMAGE_OBSERVATION_LOCK:
        observed = _IMAGE_OBSERVATIONS.get(expected)

        if observed is not None:
            _IMAGE_OBSERVATIONS.move_to_end(expected)

    if observed is None and not regard_warnings:
        # Never populate the shared cache from a weaker regard_warnings=False
        # invocation; only reuse an already-verified clean observation on hit.
        trace_count("image.header.uncached")
        try:
            return _decode_image_descriptor(fd, **options)
        finally:
            trace_interval("image.inspect.header_only", trace_started, detail=False)

    trace_count("cache.header.miss" if observed is None else "cache.header.hit")
    if observed is None:
        result = _decode_image_descriptor(
            fd,
            fields=_OBSERVATION_FORMAT,
            timeout=timeout,
        )
        trace_interval("image.inspect.header_only", trace_started, detail=False)

        if _descriptor_stamp(fd) != expected:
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
                    len(record) != 8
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
                    or not record[5].isdecimal()
                    or int(record[5]) <= 0
                    or not record[6]
                    or not record[7]
                    or any(ord(c) < 32 or ord(c) > 126 for c in record[6])
                    or any(ord(c) < 32 or ord(c) > 126 for c in record[7])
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
                    trace_count("cache.header.eviction")
    else:
        trace_interval("image.inspect.header_reuse", trace_started, detail=False)

    checkpoint()

    if _descriptor_stamp(fd) != expected:
        raise ValueError(
            "Source changed since image observation"
        )

    separator = "|" if "|" in normalized else " "

    record_separator = "\n" if normalized.endswith("\n") else ""
    projected = record_separator.join(
        separator.join(
            record[index]
            for index in projection
        )
        for record in observed
    )

    projected += record_separator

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

    if operand == "-":
        operand = protected_decoder_operand(source)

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
        protected_jxl_signature(source, expected_identity)
    ):
        if full_decode:
            with tempfile.TemporaryDirectory(
                prefix="kimng-jxl-inspection."
            ) as temporary:
                pam = Path(temporary) / "decoded.pam"

                width, height, _info = _decode_reference_jxl_to_pam(
                    source, expected_identity, pam, timeout
                )
        else:
            info = _inspect_protected_jxl_header(
                source, expected_identity, timeout
            )
            width, height = _jxl_displayed_dimensions(info)

        if include_orientation:
            return (("JXL", width, height, "TopLeft"),)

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


def inspect_conversion_channel_properties(
    source, expected_identity, *, timeout=60, require_srgb=False, profile_model=None,
):
    """Read optional depth and alpha facts for Convert disclosures.

    Missing optional observations must not block a decodable
    image. Source-identity and protected-read failures propagate.
    """
    if protected_jxl_signature(source, expected_identity):
        info = _inspect_protected_jxl_header(
            source, expected_identity, timeout
        )
        if require_srgb:
            if info.has_icc:
                expected_model = "RGB " if info.channels.startswith("RGB") else "GRAY"
                if (info.icc_colorspace != expected_model
                        or profile_model != expected_model.encode("ascii")):
                    raise ValueError("Lossy JPEG XL requires a qualified RGB or grayscale ICC profile matching the source channels.")
            else:
                color = info.color_description
                if ("D65," not in color or
                        (info.channels.startswith("RGB") and "sRGB primaries," not in color)):
                    raise ValueError("Lossy JPEG XL requires qualified sRGB or grayscale color encoding.")
        return info.depth, info.channels.endswith("+Alpha")

    fields = "%z|%[channels]"
    if require_srgb:
        fields += "|%[colorspace]"
    result = inspect_image_source(
        source,
        expected_identity,
        fields=fields + "\\n",
        timeout=timeout,
    )

    if result.returncode:
        if require_srgb:
            raise ValueError("Cannot establish lossy JPEG XL source color encoding.")
        return None, None

    records = result.stdout.decode(
        "ascii", errors="replace"
    ).splitlines()

    if len(records) != 1:
        if require_srgb:
            raise ValueError("Cannot establish lossy JPEG XL source color encoding.")
        return None, None

    parts = records[0].split("|")

    if require_srgb:
        color = parts[2].strip() if len(parts) == 3 else ""
        expected_model = {"sRGB": b"RGB ", "Gray": b"GRAY"}.get(color)
        if expected_model is None:
            raise ValueError("Lossy JPEG XL requires qualified sRGB or grayscale color encoding.")
        if profile_model is not None and profile_model != expected_model:
            raise ValueError("Lossy JPEG XL ICC profile does not match the source channels.")
        parts = parts[:2]
    if len(parts) != 2:
        return None, None

    depth_text, channels = parts

    depth = (
        int(depth_text)
        if depth_text.isdecimal()
        else None
    )

    model = channels.strip().lower().split()

    if not model:
        return depth, None

    channel_model = model[0]

    if channel_model in (
        "rgba", "srgba", "graya", "cmyka",
        "lineargraya",
    ):
        return depth, True

    if channel_model in (
        "rgb", "srgb", "gray", "cmyk",
        "lineargray",
    ):
        return depth, False

    return depth, None


_PNG_ICC_SAFE_CHUNKS = frozenset({
    b"IHDR", b"PLTE", b"IDAT", b"IEND",
    b"tRNS", b"cHRM", b"gAMA", b"sBIT", b"sRGB",
    b"bKGD", b"hIST", b"pHYs", b"sPLT", b"tIME",
    b"acTL", b"fcTL", b"fdAT", b"iCCP", b"eXIf",
    b"tEXt", b"zTXt", b"iTXt",
})

_WEBP_KNOWN_CHUNKS = frozenset({
    b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ANIM", b"ANMF",
    b"ICCP", b"EXIF", b"XMP ",
})

_ICC_EXTRACTION_LIMIT = 16 * 1024 * 1024


def _extract_container_icc_from_fd(fd):
    """Extract exact ICC bytes from PNG/JPEG/WebP via existing container parsers.

    Returns b"" when absence is proven, exact ICC bytes when valid, or None
    when uncertain/unsupported so callers fall back to ExifTool.
    """
    import binascii
    import os

    from kim_process import (
        PNG_SIGNATURE,
        PNGInspectionError,
        _png_chunks,
        checkpoint,
        webp_chunks,
        webp_extended_flags,
    )

    checkpoint()
    try:
        sig = os.pread(fd, 12, 0)
    except OSError:
        return None

    if sig.startswith(PNG_SIGNATURE):
        from kim_png_metadata import UnsafePNG, decompress_limited

        try:
            filesize = os.fstat(fd).st_size
            seen_ihdr = False
            seen_iend = False
            end_offset = 8
            iccp_entries = []
            for index, (tag, length, offset) in enumerate(_png_chunks(fd)):
                if tag not in _PNG_ICC_SAFE_CHUNKS:
                    return None
                if index == 0:
                    if tag != b"IHDR" or offset != 8 or length != 13:
                        return None
                    seen_ihdr = True
                elif tag == b"IHDR":
                    return None
                if tag == b"iCCP":
                    iccp_entries.append((offset, length))
                elif tag == b"IEND":
                    if length != 0:
                        return None
                    seen_iend = True
                    end_offset = offset + 12

            if not (seen_ihdr and seen_iend and end_offset == filesize):
                return None
            if not iccp_entries:
                return b""
            if len(iccp_entries) > 1:
                return None

            offset, length = iccp_entries[0]
            if length > _ICC_EXTRACTION_LIMIT:
                return None
            raw = os.pread(fd, length + 4, offset + 8)
            if len(raw) != length + 4:
                return None
            payload = raw[:-4]
            crc = int.from_bytes(raw[-4:], "big")
            if (binascii.crc32(b"iCCP" + payload) & 0xFFFFFFFF) != crc:
                return None
            nul = payload.find(b"\x00")
            if not (1 <= nul <= 79) or nul + 2 > len(payload):
                return None
            if payload[nul + 1] != 0:
                return None
            profile = decompress_limited(payload[nul + 2:])
            return profile if _validate_icc_profile_header(profile) is not None else None
        except (PNGInspectionError, UnsafePNG, OSError, ValueError):
            return None

    if len(sig) >= 12 and sig[:4] == b"RIFF" and sig[8:12] == b"WEBP":
        try:
            vp8x_icc = None
            iccp_ranges = []
            for tag, offset, length in webp_chunks(fd):
                if tag not in _WEBP_KNOWN_CHUNKS:
                    return None
                if tag == b"VP8X":
                    if vp8x_icc is not None:
                        return None
                    vp8x_icc = bool(webp_extended_flags(fd, offset, length) & 0x20)
                elif tag == b"ICCP":
                    iccp_ranges.append((offset, length))
            if not iccp_ranges:
                return None if vp8x_icc else b""
            if len(iccp_ranges) > 1 or vp8x_icc is False:
                return None
            offset, length = iccp_ranges[0]
            if length > _ICC_EXTRACTION_LIMIT:
                return None
            profile = os.pread(fd, length, offset)
            if len(profile) != length:
                return None
            return profile if _validate_icc_profile_header(profile) is not None else None
        except (OSError, ValueError):
            return None

    if sig.startswith(b"\xff\xd8\xff"):
        from kim_jpeg_gainmap import GainMapError, ICC, LIMIT, scan

        try:
            before = os.fstat(fd)
            if before.st_size > LIMIT:
                return None
            os.lseek(fd, 0, os.SEEK_SET)
            chunks = []
            total = 0
            while True:
                checkpoint()
                chunk = os.read(fd, 1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > LIMIT:
                    return None
                chunks.append(chunk)
            if total != before.st_size:
                return None
            data = b"".join(chunks)
            end, segments = scan(data)
            if end != len(data):
                return None

            icc_parts = {}
            declared_total = None
            for seg in segments:
                if seg.marker != 0xE2:
                    continue
                seg_data = data[seg.payload:seg.end]
                if seg_data.startswith(ICC):
                    if len(seg_data) <= 14:
                        return None
                    seq = seg_data[12]
                    count = seg_data[13]
                    if count == 0 or not (1 <= seq <= count):
                        return None
                    if declared_total is None:
                        declared_total = count
                    elif declared_total != count:
                        return None
                    if seq in icc_parts:
                        return None
                    icc_parts[seq] = seg_data[14:]
                elif seg_data[:11].lower() == b"icc_profile":
                    return None

            if not icc_parts:
                return b""
            if len(icc_parts) != declared_total:
                return None
            profile = b"".join(icc_parts[i] for i in range(1, declared_total + 1))
            if len(profile) > _ICC_EXTRACTION_LIMIT:
                return None
            return profile if _validate_icc_profile_header(profile) is not None else None
        except (GainMapError, OSError, ValueError):
            return None

    return None


def inspect_protected_icc(
    source,
    expected_identity,
    *,
    timeout=180,
):
    """Read the exact embedded ICC bytes without reopening source."""

    import os

    from kim_process import (
        checkpoint,
        check_source,
        open_inspection_fd,
        source_token,
    )


    if protected_jxl_signature(source, expected_identity):
        import tempfile
        from kim_process import source_token

        info = _inspect_protected_jxl_header(
            source, expected_identity, timeout
        )
        if not info.has_icc:
            return b""

        with tempfile.TemporaryDirectory(
            prefix="kimng-jxl-profile."
        ) as temporary:
            icc_path = Path(temporary) / "profile.icc"
            result = run_protected_image_encoder(
                source,
                expected_identity,
                [
                    "djxl",
                    "-",
                    "/dev/null",
                    "--output_format=pam",
                    f"--icc_out={icc_path}",
                ],
                timeout=timeout,
            )
            if result.returncode == 0 and icc_path.is_file():
                profile = icc_path.read_bytes()
                if _validate_icc_profile_header(profile) is not None:
                    return profile

            decoded = Path(temporary) / "profile.png"

            decode_reference_jxl(
                source, expected_identity, decoded, timeout
            )

            return inspect_protected_icc(
                decoded,
                source_token(decoded.lstat()),
                timeout=timeout,
            )

    expected = tuple(expected_identity[:5])

    checkpoint()
    check_source(source, expected)

    fd = open_inspection_fd(source)

    try:
        if source_token(os.fstat(fd)) != expected:
            raise ValueError(
                "Source changed before ICC inspection"
            )

        profile = _extract_container_icc_from_fd(fd)

        if source_token(os.fstat(fd)) != expected:
            raise ValueError(
                "Source changed during ICC inspection"
            )
    finally:
        os.close(fd)

    check_source(source, expected)
    checkpoint()

    if profile is not None:
        return profile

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



def webp_payload_mode(mode, quality):
    """Resolve the historical quality-driven policy for output inspection only."""
    if mode == "auto":
        return "lossless" if int(quality) == 100 else "lossy"
    return mode



def _opaque_png_sample_digest(source, identity):
    """Derive exact alpha samples for a qualified opaque still PNG.

    Unknown formats, alpha-bearing PNGs and transparency chunks
    retain the ordinary decoded-sample verification path.
    """
    import hashlib
    import os

    from kim_process import (
        check_source,
        checkpoint,
        open_inspection_fd,
        png_review_features,
        source_token,
    )

    check_source(source, identity)
    fd = open_inspection_fd(source)

    try:
        if source_token(os.fstat(fd)) != tuple(identity):
            raise ValueError("Image changed before alpha verification.")

        header = os.pread(fd, 33, 0)

        if (
            len(header) != 33
            or header[:8] != b"\x89PNG\r\n\x1a\n"
            or header[8:12] != b"\x00\x00\x00\x0d"
            or header[12:16] != b"IHDR"
        ):
            return None

        width = int.from_bytes(header[16:20], "big")
        height = int.from_bytes(header[20:24], "big")
        depth = header[24]
        color_type = header[25]

        # Only ordinary grayscale, RGB or indexed PNGs can
        # establish opacity without decoding an alpha plane.
        if (
            width <= 0
            or height <= 0
            or width * height > 250_000_000
            or color_type not in (0, 2, 3)
            or depth not in {
                0: (1, 2, 4, 8, 16),
                2: (8, 16),
                3: (1, 2, 4, 8),
            }[color_type]
            or header[26:28] != b"\x00\x00"
            or header[28] not in (0, 1)
        ):
            return None

        animated, transparent = png_review_features(fd)

        if animated or transparent:
            return None

        if source_token(os.fstat(fd)) != tuple(identity):
            raise ValueError("PNG changed during alpha verification.")

    finally:
        os.close(fd)

    check_source(source, identity)

    expected = _opaque_alpha_digest(width, height)
    check_source(source, identity)

    return expected


def _opaque_alpha_digest(width, height):
    """Exact 8-bit opaque alpha samples for qualified geometry."""
    import hashlib
    from kim_process import checkpoint

    if (
        type(width) is not int
        or type(height) is not int
        or width <= 0
        or height <= 0
        or width * height > 250_000_000
    ):
        raise ValueError("Unqualified opaque image dimensions.")

    count = width * height
    remaining = count

    block = bytes([255]) * min(count, 1024 * 1024)
    digest = hashlib.sha256()

    while remaining:
        checkpoint()
        size = min(remaining, len(block))
        digest.update(block[:size])
        remaining -= size

    return count, digest.digest()


def verify_opaque_webp_output(
    output, dimensions, mode, quality, *, timeout=180,
):
    """Validate lossy WebP produced from a qualified opaque raster.

    The caller must establish source opacity and exact transformed
    dimensions. This function still decodes the encoded alpha plane.
    """
    from kim_process import source_token

    if webp_payload_mode(mode, quality) != "lossy":
        raise ValueError("Opaque verification requires lossy WebP.")

    output = Path(output)
    stamp = source_token(output.lstat())

    verify_still_container(
        output, stamp, "WEBP", webp_mode="lossy"
    )

    expected = _opaque_alpha_digest(*dimensions)

    if expected != _sample_digest(output, stamp, timeout):
        raise ValueError("WebP changed expected opaque samples.")


@trace_span("output.verification", detail=False)
def verify_webp_samples(source, identity, output, mode, quality, *, timeout=180):
    """Verify the reviewed WebP bitstream and exact promised samples."""
    from kim_process import source_token
    output = Path(output)
    stamp = source_token(output.lstat())
    verify_still_container(output, stamp, "WEBP", webp_mode=webp_payload_mode(mode, quality))
    rgba = mode == "lossless"
    expected_samples = None

    if webp_payload_mode(mode, quality) == "lossy":
        expected_samples = _opaque_png_sample_digest(
            source, identity
        )

    if expected_samples is None:
        expected_samples = _sample_digest(
            source, identity, timeout, rgba=rgba
        )

    if expected_samples != _sample_digest(
        output, stamp, timeout, rgba=rgba
    ):
        raise ValueError("WebP changed lossless samples or transparency.")


def verify_still_container(path, identity, coder, *, webp_mode="auto"):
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
            payload = {"auto": None, "lossless": b"VP8L", "lossy": b"VP8 "}[webp_mode]
            status, _ = webp_animation_signature(fd, expected_still_payload=payload)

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
    tiff_compression="auto",
    tiff_predictor="auto",
    png_depth="auto",
    png_truecolor=False,
    webp_mode="auto",
    webp_quality="",
    jxl_settings=("auto", "", ""),
    heif_settings=None,
    background_flags=(),
    bmp5=False,
    timeout=180,
    reviewed_output_dimensions=None,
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
        stage,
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



    stage("Validating source image")
    need_orientation = coder in ("AVIF", "HEIC", "JXL")
    source_records = inspect_protected_image(
        source,
        expected_identity,
        include_orientation=need_orientation,
        timeout=timeout,
    )

    if len(source_records) != 1:
        raise ValueError(
            "Ordinary conversion requires one source frame"
        )

    if need_orientation:
        input_format, width, height, source_orientation = source_records[0]
    else:
        input_format, width, height = source_records[0]
        source_orientation = "Undefined"

    if (
        format_class(input_format) not in ORDINARY_CONVERSION_CODERS
        and not (heif_settings and format_class(input_format) == "HEIC")
        and not (
            coder == "JXL"
            and format_class(input_format) in _JXL_ADDITIONAL_INPUT_CODERS
        )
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

    source_is_jxl = format_class(input_format) == "JXL"
    source_profile = b""

    if (
        not (source_is_jxl and coder != "JXL")
        and coder in ICC_BEARING_ORDINARY_CODERS
        and format_class(input_format) not in _CONVERT_PNM_CLASSES
    ):
        source_profile = inspect_protected_icc(
            source,
            expected_identity,
            timeout=timeout,
        )

    checkpoint()

    output_dimensions = expected_dimensions

    if coder in ("AVIF", "HEIC"):
        output_dimensions = conversion_output_geometry(
            width, height, coder, source_orientation
        )

    if (
        reviewed_output_dimensions is not None
        and tuple(reviewed_output_dimensions) != output_dimensions
    ):
        raise ValueError("Output dimensions differ from reviewed geometry.")

    flags = [
        *conversion_geometry_flags(coder),
        *jpeg_options(
            jpeg_scan,
            optimize=jpeg_optimize,
        ),
    ]

    if bmp5:
        if coder != "BMP":
            raise ValueError(
                "BMP5 requires BMP output"
            )

        flags.extend((
            "-define", "bmp:format=bmp5",
        ))

    if webp_mode != "auto" and coder != "WEBP":
        raise ValueError("Explicit WebP mode requires WebP output.")
    flags.extend(webp_options(webp_mode, webp_quality))

    if png_truecolor:
        if coder != "PNG":
            raise ValueError("Truecolor PNG requires PNG output.")
        flags.extend(("-define", "png:color-type=6"))

    if png_depth != "auto":
        if coder != "PNG":
            raise ValueError("Explicit PNG bit depth requires PNG output.")
        flags.extend(png_depth_options(png_depth))

    if tiff_compression != "auto":
        if coder != "TIFF":
            raise ValueError("Explicit TIFF compression requires TIFF output.")
        if tiff_compression == "jpeg":
            qualify_tiff_jpeg(source, expected_identity, timeout=timeout)
        elif tiff_compression == "group4":
            qualify_tiff_group4(source, expected_identity, timeout=timeout)
        flags.extend(tiff_options(tiff_compression))
        flags.extend(tiff_predictor_options(tiff_compression, tiff_predictor))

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

    direct_jpeg_observation = None

    if (
        coder == "JXL"
        and jxl_settings[0] != "lossy"
        and format_class(input_format) == "JPEG"
        and not background_flags
    ):
        expected_channels = _inspect_jpeg_channel_family(
            source, expected_identity
        )
        profile_model = (
            _validate_icc_profile_header(source_profile)
            if source_profile
            else None
        )
        color_eligible = (
            expected_channels in ("RGB", "Grayscale")
            and (
                not source_profile
                or (expected_channels == "RGB" and profile_model == b"RGB ")
                or (expected_channels == "Grayscale" and profile_model == b"GRAY")
            )
        )

        if color_eligible:
            orientation_codes = {
                "Undefined": 1,
                "TopLeft": 1,
                "TopRight": 2,
                "BottomRight": 3,
                "BottomLeft": 4,
                "LeftTop": 5,
                "RightTop": 6,
                "RightBottom": 7,
                "LeftBottom": 8,
            }

            direct_jpeg_observation = (
                *expected_dimensions,
                orientation_codes[source_orientation],
                expected_channels,
            )

    stage("Encoding output image")
    profile_verified = False

    heif_monochrome = False
    if heif_settings:
        _, heif_alpha = qualify_heif_source(
            source, expected_identity, format_class(input_format), coder,
            source_profile, heif_settings[2])
        heif_monochrome = bool(
            source_profile and _validate_icc_profile_header(source_profile) == b"GRAY"
        )
        encode_heif(source, expected_identity, destination, coder,
                    heif_settings, timeout, alpha=heif_alpha,
                    monochrome=heif_monochrome)
        stage("Retaining supported EXIF and XMP metadata")
        restore_heif_metadata(source, expected_identity, destination, coder, output_dimensions, timeout,
                              source_format=format_class(input_format))
    elif coder == "JXL":
        verification = encode_staged_conversion(
            source,
            destination,
            coder=coder,
            jpeg_flags=flags,
            background_flags=background_flags,
            expected_identity=expected_identity,
            timeout=timeout,
            source_profile=source_profile,
            direct_jpeg_observation=direct_jpeg_observation,
            jxl_settings=jxl_settings,
        )
    elif source_is_jxl:
        import shutil
        import tempfile

        verification = None
        jxl_info = _inspect_protected_jxl_header(
            source, expected_identity, timeout
        )
        need_icc = (
            coder in ICC_BEARING_ORDINARY_CODERS
            and jxl_info.has_icc
        )

        with tempfile.TemporaryDirectory(
            prefix=".kimng-jxl-convert.",
            dir=destination.parent,
        ) as temporary:
            workspace = Path(temporary)
            decoded_icc = workspace / "source.icc"
            metadata_profiles = None
            if (
                jxl_info.has_metadata_boxes
                and coder in ("JPEG", "PNG", "WEBP", "AVIF")
                and width * height >= _JXL_METADATA_PAM_MIN_PIXELS
            ):
                metadata_profiles = _qualified_jxl_conversion_profiles(
                    source, expected_identity, jxl_info, timeout
                )
                if metadata_profiles is not None:
                    channels, _ = _PAM_CHANNEL_SPECS[jxl_info.channels]
                    raster_bytes = width * height * channels * (jxl_info.depth // 8)
                    profile_bytes = sum(map(len, metadata_profiles.values()))
                    if shutil.disk_usage(workspace).free < raster_bytes + profile_bytes + 4096:
                        metadata_profiles = None

            use_pam = not jxl_info.has_metadata_boxes or metadata_profiles is not None

            while True:
                input_profile_path = None
                encode_flags = flags

                if use_pam:
                    decoded_raster = workspace / "decoded.pam"
                    _decode_reference_jxl_to_pam(
                        source, expected_identity, decoded_raster, timeout,
                        icc_destination=decoded_icc if need_icc else None,
                    )
                    if need_icc:
                        if not decoded_icc.is_file():
                            raise ValueError("Cannot extract JPEG XL embedded ICC profile")
                        extracted_icc = decoded_icc.read_bytes()
                        if _validate_icc_profile_header(extracted_icc) is None:
                            raise ValueError("Invalid JPEG XL embedded ICC profile")
                        source_profile = extracted_icc
                        input_profile_path = decoded_icc
                    if metadata_profiles is not None:
                        carrier = workspace / "metadata.png"
                        _write_jxl_metadata_carrier(carrier, metadata_profiles)
                        encode_flags = ["-orient", "TopLeft", "-profile", str(carrier), *flags]
                else:
                    decoded_raster = workspace / "decoded.png"
                    decode_reference_jxl(
                        source, expected_identity, decoded_raster, timeout,
                        icc_destination=decoded_icc if need_icc else None,
                    )
                    if need_icc:
                        extracted_icc = decoded_icc.read_bytes() if decoded_icc.is_file() else b""
                        if _validate_icc_profile_header(extracted_icc) is not None:
                            source_profile = extracted_icc
                        else:
                            source_profile = inspect_protected_icc(
                                decoded_raster,
                                source_token(decoded_raster.lstat()),
                                timeout=timeout,
                            )

                encode_kwargs = dict(
                    coder=coder, jpeg_flags=encode_flags,
                    background_flags=background_flags,
                    expected_identity=source_token(decoded_raster.lstat()),
                    timeout=timeout,
                )
                if input_profile_path is not None:
                    encode_kwargs["input_profile_path"] = input_profile_path
                encode_staged_conversion(decoded_raster, destination, **encode_kwargs)

                if metadata_profiles is None:
                    break

                if source_profile:
                    stage("Verifying embedded color profile")
                    retain_exact_icc_profile(
                        destination, source_profile,
                        allow_restore=coder in ("JPEG", "PNG"), timeout=timeout,
                    )
                    profile_verified = True
                stage("Verifying JPEG XL metadata profiles")
                if _verify_jxl_conversion_profiles(destination, metadata_profiles, timeout):
                    break

                # A writer that changes a raw profile is not qualified for
                # PAM staging. Retry only the known reference PNG path.
                checkpoint()
                check_source(source, expected_identity)
                destination.unlink()
                decoded_raster.unlink()
                decoded_icc.unlink(missing_ok=True)
                metadata_profiles = None
                use_pam = False
                profile_verified = False

        check_source(source, expected_identity)
    else:
        verification = None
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

    if coder != "JXL" and source_profile and not profile_verified:
        stage("Verifying embedded color profile")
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
    stage("Verifying encoded output")

    if coder == "JXL":
        if verification is None:
            raise ValueError("Missing JPEG XL verification result")

        verified_identity, dimensions, verified_profile = verification

        check_source(destination, verified_identity)

        if dimensions != output_dimensions:
            raise ValueError(
                "Encoded JPEG XL format or dimensions mismatch"
            )

        if source_profile and verified_profile != source_profile:
            raise ValueError(
                "Encoded image failed exact ICC profile retention"
            )
    else:
        verify_encoded_still_image(
            destination,
            coder,
            output_dimensions[0],
            output_dimensions[1],
            allow_format_aliases=True,
            **({"expected_depth": heif_settings[2]} if heif_settings else {}),
            timeout=timeout,
        )

    if heif_settings:
        verify_heif_depth(destination, coder, heif_settings[2], monochrome=heif_monochrome)
        if heif_alpha:
            from kim_heic_native import inspect
            from kim_isobmff_verify import qualified_avif_alpha

            stage("Verifying exact AVIF transparency")

            if qualified_avif_alpha(inspect(destination)) is None:
                raise ValueError("Encoded AVIF alpha item is missing.")

            expected_alpha = avif_alpha_digest(
                source, expected_identity, timeout, normalize=True,
                depth=int(heif_settings[2]))

            actual_alpha = avif_alpha_digest(
                destination, source_token(destination.lstat()), timeout,
                depth=int(heif_settings[2]))

            if expected_alpha != actual_alpha:
                raise ValueError("Encoded AVIF failed exact alpha preservation.")
    if coder == "PNG":
        verify_png_depth(destination, png_depth)
    if coder == "TIFF":
        verify_tiff_compression(destination, tiff_compression, timeout=timeout)
        verify_tiff_predictor(destination, tiff_predictor)

    if coder in ("PNG", "WEBP"):
        verify_still_container(
            destination,
            source_token(Path(destination).lstat()),
            coder,
            webp_mode=webp_mode,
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






def _repair_xcf_jpeg_thumbnail(destination):
    """Unlink stale EXIF thumbnails without rewriting MakerNotes."""
    import os
    import stat
    import struct
    import tempfile
    from pathlib import Path

    from kim_jpeg_gainmap import protected_read, scan, locate
    from kim_jpeg_webp_metadata import exif_jpeg_thumbnail, verify_selective
    from kim_process import checkpoint, check_source, source_token

    destination = Path(destination)
    identity = source_token(destination.lstat())
    before = protected_read(str(destination))

    if exif_jpeg_thumbnail(before) is None:
        return

    _, segments = scan(before)
    segment = locate(before, segments, 0xe1, b"Exif" + bytes(2), required=True)
    tiff_start = segment.payload + 6
    endian = {b"II": "<", b"MM": ">"}[before[tiff_start:tiff_start + 2]]

    ifd0 = struct.unpack_from(endian + "I", before, tiff_start + 4)[0]
    count = struct.unpack_from(endian + "H", before, tiff_start + ifd0)[0]
    link = tiff_start + ifd0 + 2 + 12 * count

    if link + 4 > segment.end:
        raise ValueError("Invalid EXIF thumbnail directory link.")

    candidate = before[:link] + bytes(4) + before[link + 4:]

    if exif_jpeg_thumbnail(candidate) is not None:
        raise ValueError("Could not unlink the stale EXIF thumbnail.")

    verify_selective(before, candidate, "jpeg")
    checkpoint()
    check_source(destination, identity)

    fd, temporary = tempfile.mkstemp(
        prefix=".kimng-exif-", dir=destination.parent
    )
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), stat.S_IMODE(destination.stat().st_mode))
            stream.write(candidate)

        checkpoint()
        check_source(destination, identity)
        os.replace(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)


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
    xcf_png_depth = None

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

    elif entry.get("xcf"):
        from kim_xcf_source import inspect, normalize, raster_depth

        document = inspect(source)
        if document is None or document[:2] != (facts["width"], facts["height"]):
            raise ValueError("XCF dimensions changed after review.")
        xcf_png_depth = "16" if raster_depth(document[3]) == 16 else None
        check_source(source, expected)
        pixels = Path(normalize(source, destination.parent))
        check_source(source, expected)
        if pixels == source:
            raise ValueError("XCF source was not normalized.")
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

    webp_mode, webp_quality = conversion_webp_settings(config)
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
        tiff_compression=conversion_tiff_mode(config),
        tiff_predictor=conversion_tiff_predictor(config),
        png_depth=(xcf_png_depth if coder == "PNG" and xcf_png_depth
                   and conversion_png_depth(config) == "auto" else conversion_png_depth(config)),
        png_truecolor=bool((entry.get("xcf") or entry.get("xcf_raster_depth")) and coder == "PNG"),
        webp_mode=webp_mode,
        webp_quality=webp_quality,
        heif_settings=conversion_heif_settings(config),
        jxl_settings=conversion_jxl_settings(config),
        background_flags=background,
        bmp5=config.get("bmp5") in ("true", True),
        reviewed_output_dimensions=entry.get("output_dimensions"),
    )

    if (entry.get("xcf") or entry.get("xcf_raster_depth")) and coder == "JPEG":
        _repair_xcf_jpeg_thumbnail(destination)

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
    "pdf", "ppm", "pgm", "pbm", "pnm", "gif87",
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

_JXL_ADDITIONAL_INPUT_CODERS = (
    RAW_INPUT_CODERS | {"HEIC"} | _CONVERT_PNM_CLASSES
)

_CONVERT_SPECIALIZED_STILL_OUTPUTS = (
    ORDINARY_CONVERSION_OUTPUTS
    | frozenset({
        "pdf", "j2k", "jpc",
        "bmp2", "bmp3", "gif87", "tiff64",
        "png00", "png8", "png24", "png32", "png48", "png64",
        "ppm", "pgm", "pbm", "pnm", "pam",
        "tga", "ico", "cur", "dds", "exr", "hdr",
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

    conversion_tiff_mode(config)
    conversion_png_depth(config)
    conversion_webp_settings(config)
    conversion_heif_settings(config)
    conversion_jxl_settings(config)
    return fmt, bmp5, strip_metadata


def conversion_output_geometry(
    width, height, output_format, orientation="Undefined",
):
    """Return reviewed output dimensions for format-specific changes."""
    output = format_class(output_format)

    if output in ("AVIF", "HEIC") and orientation in (
        "LeftTop", "RightTop", "RightBottom", "LeftBottom",
    ):
        width, height = height, width

    if output in ("ICO", "CUR"):
        width, height = planned_geometry(
            width, height, "256x256>"
        )

    return width, height


def planned_geometry(width, height, geometry, *, error_type=ValueError):
    """Use the same bounded ImageMagick rounding in previews and execution."""
    import math
    import re
    from kim_process import run_process

    if geometry.endswith('%'):
        ratio = int(geometry[:-1]) / 100
        return (
            max(1, math.floor(width * ratio + .5)),
            max(1, math.floor(height * ratio + .5)),
        )

    # A bare width is ImageMagick's width-only resize form.
    if re.fullmatch(r'[0-9]+', geometry):
        geometry += 'x'

    # Resize offsets do not affect output dimensions.
    # Normalize only an otherwise valid absolute geometry
    # followed by two explicit integer offsets.
    offset_geometry = re.fullmatch(
        r'([0-9]*x[0-9]*)([+-][0-9]+)([+-][0-9]+)',
        geometry,
    )

    if offset_geometry:
        geometry = offset_geometry.group(1)

    if '@' in geometry:
        bound = int(geometry.split('@')[0])
    else:
        match = re.fullmatch(r'(\d*)x(\d*)([!^]?)([<>]?)', geometry)
        w, h, method, condition = match.groups()
        ratios = ([int(w) / width] if w else []) + ([int(h) / height] if h else [])
        ratio = max(ratios) if method == '^' else min(ratios)
        if condition == '>':
            ratio = min(1, ratio)
        if condition == '<':
            ratio = max(1, ratio)
        bound = (
            int(w or width) * int(h or height)
            if method == '!'
            else math.ceil(width * ratio) * math.ceil(height * ratio)
        )
    if bound > 256_000_000:
        raise error_type(
            'Custom geometry exceeds the 256 megapixel safety limit. Choose smaller dimensions.'
        )

    # Common absolute geometries do not require allocating and
    # resizing a synthetic ImageMagick canvas during planning.
    # Keep unusual geometries and rounding boundaries on the
    # original implementation.
    absolute = re.fullmatch(
        r'([0-9]*)x([0-9]*)([!^]?)([<>]?)',
        geometry,
    )
    if (
        absolute
        and 0 < width <= 32768
        and 0 < height <= 32768
        and width * height <= 256_000_000
    ):
        raw_w, raw_h, method, condition = absolute.groups()
        tw = int(raw_w) if raw_w else None
        th = int(raw_h) if raw_h else None

        if (
            (tw is not None or th is not None)
            and (tw is None or 0 < tw <= 32768)
            and (th is None or 0 < th <= 32768)
        ):
            if method == '!':
                if tw is not None and th is not None and not condition:
                    if tw * th <= 16000000:
                        return tw, th
            elif method in ('', '^'):
                if tw is None:
                    numerator, denominator = th, height
                elif th is None:
                    numerator, denominator = tw, width
                else:
                    horizontal = tw * height
                    vertical = th * width
                    use_width = (
                        horizontal >= vertical
                        if method == '^'
                        else horizontal <= vertical
                    )
                    numerator, denominator = (
                        (tw, width)
                        if use_width
                        else (th, height)
                    )

                if condition == '>' and numerator > denominator:
                    numerator = denominator
                elif condition == '<' and numerator < denominator:
                    numerator = denominator

                def rounded_dimension(value):
                    whole, remainder = divmod(
                        value * numerator, denominator
                    )
                    # Delegate exact half-pixel ties to ImageMagick,
                    # including its floating-point rounding behavior.
                    if remainder * 2 == denominator:
                        return None
                    return max(
                        1,
                        whole + int(remainder * 2 > denominator),
                    )

                ow = rounded_dimension(width)
                oh = rounded_dimension(height)

                if (
                    ow is not None
                    and oh is not None
                    and ow <= 32768
                    and oh <= 32768
                    and ow * oh <= 16000000
                ):
                    return ow, oh

    result = run_process(
        [
            'magick',
            '-limit', 'memory', '256MiB',
            '-limit', 'map', '512MiB',
            '-limit', 'disk', '1GiB',
            '-limit', 'thread', '2',
            '-size', f'{width}x{height}',
            'xc:none',
            '-resize', geometry,
            '-format', '%w %h',
            'info:',
        ],
        timeout=30,
    )
    if result.returncode:
        detail = result.stderr.decode(errors='replace').strip()
        raise error_type(detail or 'ImageMagick geometry planning failed.')
    out_w, out_h = map(int, result.stdout.decode(errors='replace').split())
    return out_w, out_h


def conversion_geometry_flags(output_format):
    """Apply the same geometry policy promised during review."""
    output = format_class(output_format)

    if output in ("AVIF", "HEIC"):
        return ("-auto-orient",)

    if output in ("ICO", "CUR"):
        return ("-resize", "256x256>")

    if output == "PDF":
        return (
            "+repage",
            "-units", "PixelsPerInch",
            "-density", "72",
        )

    return ()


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
    is_xcf = bool(entry.get("xcf"))
    if is_xcf != (source_format == "XCF"):
        raise ValueError("Conversion entry XCF classification mismatch.")
    is_svg_ext = Path(entry["source"]).suffix.lower() == ".svg"

    if is_psd != (source_format == "PSD"):
        raise ValueError("Conversion entry PSD classification mismatch.")
    if source_format == "SVG" and (not is_svg_ext or is_psd):
        raise ValueError("Conversion entry SVG classification mismatch.")
    if is_xcf:
        source_format = "PNG"

    if strip_metadata and (fmt != "pdf" or not is_psd or is_svg_ext):
        raise ValueError(
            "Metadata stripping is available only for PSD to PDF conversion."
        )

    tiff_recompression = tiff_recompression_requested(config, source_format, frames, animated)

    if conversion_png_depth(config) != "auto" and (frames != 1 or animated):
        raise ValueError("Explicit PNG bit depth requires one still image.")

    if conversion_webp_settings(config)[0] != "auto" and (frames != 1 or animated):
        raise ValueError("Explicit WebP mode requires one still image.")

    if conversion_jxl_settings(config)[0] != "auto" and (frames != 1 or animated):
        raise ValueError("Explicit JPEG XL mode requires one still image.")

    # JPEG XL is strictly isolated to qualified still-image execution.
    if output_class == "JXL" or source_format == "JXL":
        if (
            frames == 1
            and not animated
            and not strip_metadata
            and (
                source_format in ORDINARY_CONVERSION_CODERS
                or (
                    output_class == "JXL"
                    and source_format in _JXL_ADDITIONAL_INPUT_CODERS
                )
            )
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

    if tiff_recompression:
        return "tiff_recompression"

    if conversion_heif_settings(config):
        return "ordinary_still"

    # 1. Qualified ordinary still-image conversion.
    if (
        fmt in ORDINARY_CONVERSION_OUTPUTS
        and not strip_metadata
        and frames == 1
        and not animated
        and source_format in (ORDINARY_CONVERSION_CODERS | {"SVG", "PSD", "XCF"})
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


@trace_span("output.verification", detail=False)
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
        expected_icon = expected_format.upper()

        if expected_icon in ("ICO", "CUR"):
            header = stream.read(6)
            stream.seek(0)

            expected_type = 1 if expected_icon == "ICO" else 2

            if (
                len(header) != 6
                or int.from_bytes(header[:2], "little") != 0
                or int.from_bytes(header[2:4], "little") != expected_type
                or int.from_bytes(header[4:6], "little") == 0
            ):
                raise ValueError(
                    "Encoded icon or cursor container type mismatch."
                )

        completed = inspect_image_descriptor(
            stream.fileno(),
            fields='%m|%w|%h\\n',
            full_decode=True,
            timeout=timeout,
            operand=protected_decoder_operand("image." + expected_format.lower()),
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



def exr_encoder_available():
    """Return whether the active FFmpeg build advertises the EXR video encoder."""
    from kim_process import ProcessCancelled
    from kim_video_process import ffmpeg_video_encoders

    try:
        return "exr" in ffmpeg_video_encoders()
    except ProcessCancelled:
        raise
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _qualify_sdr_srgb_source(source, identity, source_format, label, *, timeout=180):
    """Qualify RGB raster input and its profile without discarding alpha."""
    if format_class(source_format) not in ("JPEG", "PNG", "BMP", "TIFF"):
        raise ValueError(f"{label} requires a qualified ordinary raster source.")
    result = inspect_image_source(
        source, identity, fields="%z|%[channels]|%[colorspace]\n",
        timeout=timeout,
    )
    records = result.stdout.decode("ascii", errors="replace").splitlines()
    if result.returncode or len(records) != 1:
        raise ValueError(f"Cannot establish {label} source properties.")
    parts = records[0].split("|")
    channels = parts[1].partition(" ")[0].lower() if len(parts) == 3 else ""
    if len(parts) != 3 or parts[0] not in ("8", "16") or parts[2] != "sRGB" or channels not in ("srgb", "srgba"):
        raise ValueError(f"{label} requires an 8-bit or 16-bit RGB image.")
    profile = inspect_protected_icc(source, identity, timeout=timeout)
    if profile:
        target = find_srgb_profile()
        if _validate_icc_profile_header(profile) != b"RGB " or not target:
            raise ValueError(f"{label} requires a convertible RGB profile and an installed sRGB profile.")
        if _validate_icc_profile_header(Path(target).read_bytes()) != b"RGB ":
            raise ValueError("The installed sRGB profile is invalid.")
    return profile, int(parts[0]), channels == "srgba"


def qualify_exr_source(source, identity, source_format, *, timeout=180):
    return _qualify_sdr_srgb_source(source, identity, source_format, "OpenEXR", timeout=timeout)


def _prepare_srgb_raster(source, identity, directory, *, depth=8, alpha=False, timeout=180):
    """Convert the embedded RGB profile before removing it, retaining alpha and depth."""
    from kim_process import check_source, source_token
    target = find_srgb_profile()
    if not target:
        raise ValueError("An installed sRGB profile is required for color conversion.")
    profile = Path(target).read_bytes()
    if _validate_icc_profile_header(profile) != b"RGB ":
        raise ValueError("The installed sRGB profile is invalid.")
    if depth not in (8, 16):
        raise ValueError("Unsupported raster depth.")
    target_copy = Path(directory) / "target.icc"
    target_copy.write_bytes(profile)
    raster = Path(directory) / "srgb.png"
    coder = ("PNG64" if alpha else "PNG48") if depth == 16 else ("PNG32" if alpha else "PNG24")
    result = run_protected_image_encoder(
        source, identity,
        ["magick", "-regard-warnings", "-", "-profile", str(target_copy),
         "-strip", "-orient", "Undefined", "-colorspace", "sRGB", "-depth", str(depth),
         "-define", "png:exclude-chunks=all", f"{coder}:{raster}"],
        timeout=timeout,
    )
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", errors="replace").strip() or "sRGB conversion failed.")
    check_source(source, identity)
    raster_identity = source_token(raster.lstat())
    if inspect_protected_icc(raster, raster_identity, timeout=timeout):
        raise ValueError("Converted raster unexpectedly retains an ICC profile.")
    return raster, raster_identity


def _encode_linear_exr(source, identity, destination, dimensions, *, alpha, profile, timeout):
    """Encode linear half-float EXR with the existing FFmpeg dependency."""
    import tempfile
    from kim_process import run_process
    if not exr_encoder_available():
        raise ValueError("The installed FFmpeg build does not provide the OpenEXR encoder.")
    width, height = dimensions
    with tempfile.TemporaryDirectory(prefix=".kimng-exr.", dir=Path(destination).parent) as private:
        raw = Path(private) / "linear.raw"
        channels = "RGBA" if alpha else "RGB"
        profile_flags = []
        if profile:
            target = find_srgb_profile()
            if not target:
                raise ValueError("An installed sRGB profile is required for color conversion.")
            target_bytes = Path(target).read_bytes()
            if _validate_icc_profile_header(target_bytes) != b"RGB ":
                raise ValueError("The installed sRGB profile is invalid.")
            target_copy = Path(private) / "target.icc"
            target_copy.write_bytes(target_bytes)
            profile_flags = ["-profile", str(target_copy)]
        result = run_protected_image_encoder(
            source, identity,
            ["magick", "-regard-warnings", "-", *profile_flags, "-colorspace", "RGB",
             "-alpha", "on" if alpha else "off", "-depth", "16", "-endian", "LSB",
             f"{channels}:{raw}"],
            timeout=timeout,
        )
        if result.returncode:
            raise ValueError(result.stderr.decode("utf-8", errors="replace").strip() or "Linear raster conversion failed.")
        if raw.stat().st_size != width * height * len(channels) * 2:
            raise ValueError("Linear raster size differs from the reviewed dimensions.")
        return run_process(
            ["ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo",
             "-pixel_format", "rgba64le" if alpha else "rgb48le",
             "-video_size", f"{width}x{height}", "-i", str(raw),
             "-vf", "format=gbrapf32le,premultiply=inplace=1" if alpha else "format=gbrpf32le",
             "-frames:v", "1", "-c:v", "exr", "-format", "half",
             "-compression", "zip16", "-y", str(destination)],
            timeout=timeout,
        )


def hdr_encoder_available():
    """Return whether the active FFmpeg build advertises the Radiance HDR encoder."""
    from kim_process import ProcessCancelled
    from kim_video_process import ffmpeg_video_encoders

    try:
        return "hdr" in ffmpeg_video_encoders()
    except ProcessCancelled:
        raise
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def qualify_hdr_source(source, identity, source_format, *, timeout=180):
    profile, depth, alpha = _qualify_sdr_srgb_source(
        source, identity, source_format, "Radiance HDR", timeout=timeout,
    )
    if alpha:
        raise ValueError("Radiance HDR does not support an alpha channel.")
    return profile, depth, False


def _encode_linear_hdr(source, identity, destination, dimensions, *, profile, timeout):
    """Encode linear-light Radiance RGBE HDR with the existing FFmpeg dependency."""
    import tempfile
    from kim_process import run_process
    if not hdr_encoder_available():
        raise ValueError("The installed FFmpeg build does not provide the Radiance HDR encoder.")
    width, height = dimensions
    with tempfile.TemporaryDirectory(prefix=".kimng-hdr.", dir=Path(destination).parent) as private:
        raw = Path(private) / "linear.raw"
        profile_flags = []
        if profile:
            target = find_srgb_profile()
            if not target:
                raise ValueError("An installed sRGB profile is required for color conversion.")
            target_bytes = Path(target).read_bytes()
            if _validate_icc_profile_header(target_bytes) != b"RGB ":
                raise ValueError("The installed sRGB profile is invalid.")
            target_copy = Path(private) / "target.icc"
            target_copy.write_bytes(target_bytes)
            profile_flags = ["-profile", str(target_copy)]
        result = run_protected_image_encoder(
            source, identity,
            ["magick", "-regard-warnings", "-", *profile_flags, "-colorspace", "RGB",
             "-alpha", "off", "-depth", "16", "-endian", "LSB",
             f"RGB:{raw}"],
            timeout=timeout,
        )
        if result.returncode:
            raise ValueError(result.stderr.decode("utf-8", errors="replace").strip() or "Linear raster conversion failed.")
        if raw.stat().st_size != width * height * 3 * 2:
            raise ValueError("Linear raster size differs from the reviewed dimensions.")
        return run_process(
            ["ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo",
             "-pixel_format", "rgb48le",
             "-video_size", f"{width}x{height}", "-i", str(raw),
             "-vf", "setsar=1,format=gbrpf32le",
             "-frames:v", "1", "-c:v", "hdr", "-y", str(destination)],
            timeout=timeout,
        )


def verify_hdr_output(destination, dimensions):
    """Validate Radiance HDR header, dimensions, and RGBE scanline payload."""
    data = Path(destination).read_bytes()
    if not data.startswith(b"#?RADIANCE\n") and not data.startswith(b"#?RGBE\n"):
        raise ValueError("Invalid Radiance HDR signature.")
    try:
        header_end = data.index(b"\n\n")
    except ValueError as exc:
        raise ValueError("Unterminated Radiance HDR header.") from exc
    header_lines = data[:header_end].decode("ascii", errors="replace").splitlines()
    if not any(line.strip() == "FORMAT=32-bit_rle_rgbe" for line in header_lines):
        raise ValueError("Radiance HDR format differs from 32-bit_rle_rgbe.")
    pos = header_end + 2
    try:
        res_end = data.index(b"\n", pos)
    except ValueError as exc:
        raise ValueError("Missing Radiance HDR resolution line.") from exc
    res_parts = data[pos:res_end].decode("ascii", errors="replace").split()
    if len(res_parts) != 4 or res_parts[0] != "-Y" or res_parts[2] != "+X":
        raise ValueError("Unsupported Radiance HDR resolution orientation.")
    try:
        height = int(res_parts[1])
        width = int(res_parts[3])
    except ValueError as exc:
        raise ValueError("Invalid Radiance HDR dimensions.") from exc
    if (width, height) != tuple(dimensions):
        raise ValueError("Radiance HDR image geometry differs.")
    pos = res_end + 1
    end = len(data)
    for _ in range(height):
        if (
            8 <= width <= 0x7FFF
            and pos + 4 <= end
            and data[pos] == 2
            and data[pos + 1] == 2
            and ((data[pos + 2] << 8) | data[pos + 3]) == width
        ):
            pos += 4
            for _ch in range(4):
                x = 0
                while x < width:
                    if pos >= end:
                        raise ValueError("Truncated Radiance HDR RLE scanline.")
                    count = data[pos]
                    pos += 1
                    if count == 0:
                        raise ValueError("Invalid zero-length Radiance HDR RLE run.")
                    if count > 128:
                        run = count - 128
                        if pos >= end or x + run > width:
                            raise ValueError("Corrupt Radiance HDR RLE run.")
                        pos += 1
                        x += run
                    else:
                        if pos + count > end or x + count > width:
                            raise ValueError("Corrupt Radiance HDR RLE literal run.")
                        pos += count
                        x += count
        else:
            row_bytes = width * 4
            if pos + row_bytes > end:
                raise ValueError("Truncated Radiance HDR scanline.")
            pos += row_bytes


def verify_exr_output(destination, dimensions, *, alpha=False, pixel_type=1):
    """Validate half-float RGB scanline EXR and ZIP compression."""
    import struct

    def read_exact(stream, length):
        data = stream.read(length)
        if len(data) != length:
            raise ValueError("Truncated OpenEXR header.")
        return data

    def string(stream):
        value = bytearray()

        for _ in range(256):
            byte = read_exact(stream, 1)

            if byte == bytes(1):
                return bytes(value)

            value.extend(byte)

        raise ValueError("Oversized OpenEXR attribute name.")

    fields = {}

    with Path(destination).open("rb") as stream:
        magic, version = struct.unpack("<II", read_exact(stream, 8))

        if magic != 20000630 or version != 2:
            raise ValueError("Unqualified OpenEXR container version or flags.")

        for _ in range(256):
            name = string(stream)

            if not name:
                break

            kind = string(stream)
            length = struct.unpack("<I", read_exact(stream, 4))[0]

            if (
                name in fields
                or length > 1024 * 1024
                or stream.tell() + length > 4 * 1024 * 1024
            ):
                raise ValueError("Unqualified OpenEXR header attributes.")

            fields[name] = (kind, read_exact(stream, length))
        else:
            raise ValueError("Unterminated OpenEXR header.")

    for name in (b"dataWindow", b"displayWindow"):
        kind, value = fields.get(name, (None, b""))

        if kind != b"box2i" or len(value) != 16:
            raise ValueError("Invalid OpenEXR image window.")

        x0, y0, x1, y1 = struct.unpack("<4i", value)

        if (x0, y0, x1 + 1, y1 + 1) != (0, 0, *dimensions):
            raise ValueError("OpenEXR image geometry differs.")

    if fields.get(b"compression") != (b"compression", bytes([3])):
        raise ValueError("OpenEXR compression differs from ZIP.")

    kind, channels = fields.get(b"channels", (None, b""))

    if kind != b"chlist":
        raise ValueError("Missing OpenEXR channel inventory.")

    observed = {}
    pos = 0

    while pos < len(channels) and channels[pos]:
        end = channels.find(bytes(1), pos)

        if end < 0 or end + 17 > len(channels):
            raise ValueError("Malformed OpenEXR channel inventory.")

        name = channels[pos:end]
        pos = end + 1

        pixel_type, linear, xs, ys = struct.unpack_from(
            "<iB3xii", channels, pos
        )

        pos += 16

        if name in observed or xs != 1 or ys != 1:
            raise ValueError("Unqualified OpenEXR channel sampling.")

        observed[name] = pixel_type

    if channels[pos:] != bytes(1):
        raise ValueError("Malformed OpenEXR channel terminator.")

    expected_channels = {b"R": pixel_type, b"G": pixel_type, b"B": pixel_type}
    if alpha:
        expected_channels[b"A"] = pixel_type
    if observed != expected_channels:
        raise ValueError("OpenEXR output must contain the expected half-float channels.")


DDS_COMPRESSION_CHOICES = (
    ("DXT1/DXT5 (lossy)", "dxt"),
    ("Uncompressed (lossless)", "none"),
)


def conversion_dds_compression(config):
    """Canonical DDS compression mode; preserves DXT1/DXT5 default."""
    mode = str(config.get("dds_compression", "dxt") or "dxt").lower()
    if mode not in ("dxt", "none"):
        raise ValueError("Invalid DDS compression mode.")
    if mode != "dxt" and config.get("format", "").lower() != "dds":
        raise ValueError("Explicit DDS compression requires DDS output.")
    return mode


def qualify_dds_source(source, identity, source_format, *, timeout=180):
    return _qualify_sdr_srgb_source(source, identity, source_format, "DDS", timeout=timeout)


def verify_dds_output(destination, dimensions, *, alpha=False, compression="dxt"):
    """Verify a single DXT1/DXT5 or uncompressed 24/32-bit DDS surface without mipmaps."""
    import struct

    if compression not in ("dxt", "none"):
        raise ValueError("Unsupported DDS compression contract.")

    destination = Path(destination)

    with destination.open("rb") as stream:
        header = stream.read(128)

    if len(header) != 128 or header[:4] != b"DDS ":
        raise ValueError("Invalid DDS output header.")

    values = struct.unpack("<31I", header[4:])

    width = values[3]
    height = values[2]

    if (
        values[0] != 124
        or (width, height) != tuple(dimensions)
        or values[5] not in (0, 1)
        or values[6] not in (0, 1)
        or values[18] != 32
        or values[27] != 0
        or values[26] & 0x400008
    ):
        raise ValueError("DDS output differs from the qualified surface.")

    if compression == "none":
        expected_pf = 0x41 if alpha else 0x40
        expected_bits = 32 if alpha else 24
        expected_masks = (0xFF0000, 0xFF00, 0xFF, 0xFF000000 if alpha else 0)
        if (
            values[19] != expected_pf
            or header[84:88] != b"\x00\x00\x00\x00"
            or values[21] != expected_bits
            or values[22:26] != expected_masks
        ):
            raise ValueError("DDS output differs from the qualified uncompressed surface.")
        expected_size = 128 + width * height * (4 if alpha else 3)
    else:
        if not values[19] & 4 or header[84:88] != (b"DXT5" if alpha else b"DXT1"):
            raise ValueError("DDS output differs from the qualified surface.")
        expected_size = 128 + ((width + 3) // 4) * ((height + 3) // 4) * (16 if alpha else 8)

    if destination.stat().st_size != expected_size:
        raise ValueError("DDS compressed payload length differs.")


def _finalize_cursor_output(destination):
    """Repair an ICO directory emitted by the ImageMagick CUR writer."""
    import os
    import struct

    with Path(destination).open("r+b") as stream:
        size = os.fstat(stream.fileno()).st_size
        header = bytearray(stream.read(6))
        if len(header) != 6:
            raise ValueError("Truncated cursor header.")

        reserved, kind, count = struct.unpack("<HHH", header)
        if reserved or kind not in (1, 2) or not 1 <= count <= 256:
            raise ValueError("Invalid cursor directory.")

        directory = bytearray(stream.read(count * 16))
        if len(directory) != count * 16:
            raise ValueError("Truncated cursor directory.")

        for index in range(count):
            offset = index * 16
            w, h, _, reserved, x, y, length, start = struct.unpack_from(
                "<BBBBHHII", directory, offset
            )
            width, height = w or 256, h or 256

            if reserved or not length or start < 6 + count * 16 or start + length > size:
                raise ValueError("Invalid cursor image range.")

            if kind == 1:
                struct.pack_into("<HH", directory, offset + 4, 0, 0)
            elif x >= width or y >= height:
                raise ValueError("Cursor hotspot is outside the image.")

        if kind == 1:
            struct.pack_into("<H", header, 2, 2)
            stream.seek(0)
            stream.write(header)
            stream.write(directory)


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

    orientation = "Undefined"

    if is_svg:
        pixels, pixel_identity = _prepare_svg_raster(
            source, expected, expected_dims, destination.parent
        )
    elif is_psd:
        pixels, pixel_identity = _prepare_psd_composite(
            source, expected, destination.parent
        )
    else:
        need_orientation = output_class in ("AVIF", "HEIC")
        source_records = inspect_protected_image(
            source,
            expected,
            include_orientation=need_orientation,
            timeout=timeout,
        )
        if len(source_records) != 1:
            raise ValueError("Specialized still conversion requires one source frame.")
        if need_orientation:
            actual_in_fmt, width, height, orientation = source_records[0]
        else:
            actual_in_fmt, width, height = source_records[0]
        actual_format = format_class(actual_in_fmt)

        if actual_format != source_format:
            raise ValueError("Source format differs from reviewed classification.")

        if (width, height) != expected_dims:
            raise ValueError("Source dimensions differ from inspected dimensions.")

        verify_still_container(source, expected, actual_format)
        check_source(source, expected)

    if output_class in ("AVIF", "HEIC") and (is_svg or is_psd):
        records = inspect_protected_image(
            pixels,
            pixel_identity,
            include_orientation=True,
            timeout=timeout,
        )

        if len(records) != 1 or records[0][1:3] != expected_dims:
            raise ValueError("Source orientation inspection changed.")

        orientation = records[0][3]

    output_dimensions = conversion_output_geometry(
        *expected_dims,
        output_class,
        orientation,
    )

    if (
        "output_dimensions" in entry
        and tuple(entry["output_dimensions"]) != output_dimensions
    ):
        raise ValueError("Output dimensions differ from reviewed geometry.")

    pam_contract = None
    if output_class == "PAM":
        pam_contract = qualify_pam_source(
            pixels, pixel_identity, timeout=timeout,
        )
        if entry.get("pam_representation") != pam_contract:
            raise ValueError(
                "PAM representation differs from reviewed source."
            )

    sdr_alpha = False
    sdr_depth = 8
    sdr_profile = b""
    if output_class in ("EXR", "HDR", "DDS"):
        import tempfile
        qualify = {
            "EXR": qualify_exr_source,
            "HDR": qualify_hdr_source,
            "DDS": qualify_dds_source,
        }[output_class]
        profile, sdr_depth, sdr_alpha = qualify(pixels, pixel_identity, source_format, timeout=timeout)
        if output_class in ("EXR", "HDR"):
            sdr_profile = profile
        elif profile:
            with tempfile.TemporaryDirectory(prefix=".kimng-srgb.", dir=destination.parent) as private:
                raster, raster_identity = _prepare_srgb_raster(
                    pixels, pixel_identity, private, depth=8, alpha=sdr_alpha, timeout=timeout,
                )
                adapted = dict(entry, source=str(raster), identity=raster_identity,
                               xcf=False, psd=False, preview_source=dict(facts, format="PNG"))
                _encode_specialized_still(adapted, destination, config, timeout=timeout)
                check_source(source, expected)
            return

    if fmt in ("gif87", "cur"):
        import tempfile

        profile = inspect_protected_icc(pixels, pixel_identity, timeout=timeout)
        if profile:
            if _validate_icc_profile_header(profile) != b"RGB ":
                raise ValueError(f"{fmt.upper()} requires a convertible RGB profile.")

            with tempfile.TemporaryDirectory(
                prefix=".kimng-indexed-rgb.", dir=destination.parent
            ) as private:
                raster, raster_identity = _prepare_srgb_raster(
                    pixels, pixel_identity, private,
                    depth=8, alpha=True, timeout=timeout,
                )
                adapted = dict(
                    entry, source=str(raster), identity=raster_identity,
                    xcf=False, psd=False,
                    preview_source=dict(facts, format="PNG"),
                )
                _encode_specialized_still(
                    adapted, destination, config, timeout=timeout
                )
                check_source(source, expected)
            return

    source_profile = b""
    if (
        fmt in _CONVERT_ICC_BEARING_FORMATS
        and not is_svg
        and not is_psd
        and format_class(actual_in_fmt) not in _CONVERT_PNM_CLASSES
    ):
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
    if conversion_tiff_mode(config) == "jpeg":
        qualify_tiff_jpeg(pixels, pixel_identity, timeout=timeout)
    flags.extend(tiff_options(conversion_tiff_mode(config)))
    flags.extend(tiff_predictor_options(
        conversion_tiff_mode(config), conversion_tiff_predictor(config)
    ))
    flags.extend(png_depth_options(conversion_png_depth(config)))
    webp_mode, webp_quality = conversion_webp_settings(config)
    flags.extend(webp_options(webp_mode, webp_quality))

    if bmp5:
        flags.extend(("-define", "bmp:format=bmp5"))

    if fmt == "jp2":
        jp2_mode = str(config.get("jp2_mode", "")) or "lossy"
        if jp2_mode == "lossless":
            flags.extend(encoder_definition("jp2-lossless"))
        else:
            flags.extend(("-quality", str(int(config.get("jp2_quality", 75)))))

    if output_class == "DDS":
        dds_mode = conversion_dds_compression(config)
        dds_comp = "none" if dds_mode == "none" else ("dxt5" if sdr_alpha else "dxt1")
        flags.extend((
            "-depth", "8",
            "-define", f"dds:compression={dds_comp}",
            "-define", "dds:mipmaps=0",
        ))

    if pam_contract is not None:
        image_type = {
            "Grayscale": "Grayscale",
            "Grayscale+Alpha": "GrayscaleAlpha",
            "RGB": "TrueColor",
            "RGB+Alpha": "TrueColorAlpha",
        }[pam_contract["model"]]
        flags.extend((
            "-type", image_type,
            "-depth", str(pam_contract["bits"]),
        ))

    coder = _explicit_convert_coder(fmt)
    checkpoint()
    if output_class == "EXR":
        result = _encode_linear_exr(
            pixels, pixel_identity, destination, output_dimensions,
            alpha=sdr_alpha, profile=sdr_profile, timeout=timeout,
        )
    elif output_class == "HDR":
        result = _encode_linear_hdr(
            pixels, pixel_identity, destination, output_dimensions,
            profile=sdr_profile, timeout=timeout,
        )
    else:
        result = run_protected_image_encoder(
            pixels,
            pixel_identity,
            [
                "magick",
                "-",
                *conversion_geometry_flags(output_class),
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

    if fmt == "cur":
        _finalize_cursor_output(destination)

    if source_profile:
        retain_exact_icc_profile(
            destination,
            source_profile,
            allow_restore=(
                fmt == "jp2" or output_class in ("JPEG", "PNG", "JP2")
            ),
            timeout=timeout,
        )

    if output_class == "EXR":
        from kim_process import run_process
        verify_exr_output(destination, output_dimensions, alpha=sdr_alpha)
        decoded = run_process(
            ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(destination),
             "-f", "null", "-"], timeout=timeout,
        )
        if decoded.returncode:
            raise ValueError(decoded.stderr.decode("utf-8", errors="replace").strip() or "OpenEXR decode failed.")
    elif output_class == "HDR":
        from kim_process import run_process
        verify_hdr_output(destination, output_dimensions)
        decoded = run_process(
            ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(destination),
             "-f", "null", "-"], timeout=timeout,
        )
        if decoded.returncode:
            raise ValueError(decoded.stderr.decode("utf-8", errors="replace").strip() or "Radiance HDR decode failed.")
    else:
        _verify_encoded_frames(
            destination, fmt, [output_dimensions], timeout=timeout
        )

    if output_class == "DDS":
        verify_dds_output(
            destination, output_dimensions,
            alpha=sdr_alpha, compression=conversion_dds_compression(config),
        )

    if pam_contract is not None:
        verify_pam_output(
            destination, output_dimensions,
            tuple_type=pam_contract["tuple_type"],
            depth=pam_contract["depth"],
            maxval=pam_contract["maxval"],
        )

    if output_class == "PNG":
        verify_png_depth(destination, conversion_png_depth(config))
    if output_class == "TIFF":
        verify_tiff_compression(destination, conversion_tiff_mode(config), timeout=timeout)
        verify_tiff_predictor(destination, conversion_tiff_predictor(config))

    if output_class in ("PNG", "WEBP"):
        verify_still_container(
            destination,
            source_token(destination.lstat()),
            output_class,
            webp_mode=webp_mode,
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
        if loops_res.returncode:
            raise ValueError("Cannot inspect GIF playback count for APNG.")

        raw_loops = loops_res.stdout.decode("utf-8", errors="replace").strip().lower()
        if not raw_loops:
            apng_loop = 1
        elif raw_loops in ("infinite", "0"):
            apng_loop = 0
        elif raw_loops.isdigit() and 1 <= int(raw_loops) <= 65535:
            # GIF stores repetitions after the initial playback.
            # APNG stores the total number of plays.
            apng_loop = int(raw_loops) + 1
        else:
            raise ValueError("Invalid GIF playback count for APNG.")

        if apng_loop > 65535:
            raise ValueError(
                "GIF playback requires 65536 APNG plays, exceeding "
                "the supported FFmpeg muxer limit of 65535."
            )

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


def _encode_high_precision_tiff(source, identity, destination, pages,
                                config, *, timeout=180):
    """Recompress qualified 32-bit grayscale TIFF without Q16 quantization."""
    import hashlib
    import os
    import tempfile
    from kim_process import (
        check_source, checkpoint, open_inspection_fd,
        run_process, source_token,
    )

    source = Path(source)
    destination = Path(destination)
    mode = conversion_tiff_mode(config)
    compression = {"none": "none", "lzw": "lzw", "zip": "deflate"}[mode]

    def run(*args):
        checkpoint()
        result = run_process(list(map(str, args)), timeout=timeout)
        if result.returncode or result.stderr.strip():
            raise ValueError(
                result.stderr.decode(errors="replace").strip()
                or "Native 32-bit TIFF processing failed."
            )
        checkpoint()

    def digest(path):
        result = hashlib.sha256()
        length = 0
        with path.open("rb") as stream:
            while True:
                checkpoint()
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                result.update(chunk)
                length += len(chunk)
        expected_length = pages[0][0] * pages[0][1] * pages[0][4] * 4
        if length != expected_length:
            raise ValueError("Decoded 32-bit TIFF sample length differs.")
        return result.digest()

    check_source(source, identity)

    with tempfile.TemporaryDirectory(
        prefix="kimng-tiff32-", dir=destination.parent
    ) as workspace:
        root = Path(workspace)
        snapshot = root / "source.tiff"
        raw = root / "samples.raw"

        with os.fdopen(open_inspection_fd(source), "rb") as incoming:
            if source_token(os.fstat(incoming.fileno())) != identity:
                raise ValueError("Source changed before TIFF snapshot.")
            with snapshot.open("xb") as outgoing:
                while True:
                    checkpoint()
                    chunk = incoming.read(1024 * 1024)
                    if not chunk:
                        break
                    outgoing.write(chunk)
            if source_token(os.fstat(incoming.fileno())) != identity:
                raise ValueError("Source changed during TIFF snapshot.")

        check_source(source, identity)

        run("vips", "rawsave", snapshot, raw)
        expected_digest = digest(raw)
        raw.unlink()

        run(
            "vips", "tiffsave", snapshot, destination,
            "--compression", compression,
        )

        output_identity = source_token(destination.lstat())
        observed = qualify_tiff_recompression(
            destination, output_identity, 1, pages[0][:2],
            config=config,
        )
        if observed != pages:
            raise ValueError(
                "Encoded TIFF page layout, orientation, precision "
                "or ICC profile changed."
            )

        verify_tiff_compression(destination, mode, timeout=timeout)

        run("vips", "rawsave", destination, raw)
        if digest(raw) != expected_digest:
            raise ValueError(
                "Encoded TIFF page samples changed during lossless recompression."
            )

        check_source(destination, output_identity)
        check_source(source, identity)
        checkpoint()


def _encode_multiframe_document(entry, destination, config, *, timeout=180):
    """Encode non-animated documents or qualified explicit TIFF recompression."""
    from kim_process import check_source, checkpoint, source_token

    source = Path(entry["source"])
    destination = Path(destination)
    expected = tuple(entry["identity"][:5])
    fmt, _bmp5, _strip_metadata = _validate_conversion_config(config)

    check_source(source, expected)
    checkpoint()

    facts = entry["preview_source"]
    tiff_mode = conversion_tiff_mode(config)
    recompress = tiff_recompression_requested(
        config, facts["format"], facts["frames"], facts["animated"])
    source_profile = b""
    if recompress:
        pages = qualify_tiff_recompression(
            source, expected, facts["frames"],
            (facts["width"], facts["height"]), config=config,
        )
        if len(pages[0]) == 8:
            _encode_high_precision_tiff(
                source, expected, destination, pages, config,
                timeout=timeout,
            )
            return
        signatures = tiff_page_signatures(source, expected, pages, timeout=timeout)
        expected_dims = [page[:2] for page in pages]
    else:
        source_records = inspect_protected_image(source, expected, timeout=timeout)
        if len(source_records) <= 1:
            raise ValueError("Multi-frame document conversion requires multiple frames.")
        expected_dims = [(w, h) for _, w, h in source_records]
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
            *tiff_options(tiff_mode),
            *tiff_predictor_options(tiff_mode, conversion_tiff_predictor(config)),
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

    if recompress:
        output_identity = source_token(destination.lstat())
        observed = qualify_tiff_recompression(destination, output_identity, len(pages), pages[0][:2])
        if observed != pages:
            raise ValueError("Encoded TIFF page layout, orientation, precision or ICC profile changed.")
        if tiff_page_signatures(destination, output_identity, observed, mode=tiff_mode,
                                timeout=timeout) != signatures:
            raise ValueError("Encoded TIFF page samples changed during lossless recompression.")
        verify_tiff_predictor(destination, conversion_tiff_predictor(config))
    else:
        _verify_encoded_frames(destination, fmt, expected_dims, timeout=timeout)
    check_source(source, expected)
    checkpoint()


def encode_reviewed_conversion_entry(entry, destination, config, *, category=None):
    """Dispatch a single reviewed Convert entry to its explicitly admitted encoder."""
    if entry.get("xcf"):
        import tempfile
        from kim_xcf_source import inspect, normalize
        from kim_process import check_source, checkpoint, source_token

        resolved = category or classify_conversion_entry(entry, config)
        source = Path(entry["source"])
        expected = tuple(entry["identity"][:5])
        facts = entry["preview_source"]

        check_source(source, expected)
        document = inspect(source)
        if document is None or document[:2] != (facts["width"], facts["height"]):
            raise ValueError("XCF dimensions changed after review.")
        checkpoint()

        with tempfile.TemporaryDirectory(
            prefix=".kimng-xcf-convert.", dir=Path(destination).parent
        ) as private:
            from kim_xcf_source import FLOAT_PRECISIONS, encode_float_exr
            if document[3] in FLOAT_PRECISIONS and format_class(config["format"]) == "EXR":
                raster = Path(normalize(source, private, float_output=True))
                check_source(source, expected)
                encode_float_exr(raster, destination, (facts["width"], facts["height"]))
                check_source(source, expected)
                return
            raster = Path(normalize(source, private))
            check_source(source, expected)

            adapted = dict(entry)
            adapted["source"] = str(raster)
            adapted["identity"] = source_token(raster.lstat())
            adapted["xcf"] = False
            with raster.open("rb") as stream:
                adapted["xcf_raster_depth"] = stream.read(25)[24]
            adapted["input_format"] = "PNG"
            adapted["preview_source"] = dict(facts, format="PNG")

            raster_config = dict(config)
            if str(config["format"]).lower() == "png" and conversion_png_depth(config) == "auto":
                if adapted["xcf_raster_depth"] == 16:
                    raster_config["png_depth"] = "16"

            encode_reviewed_conversion_entry(
                adapted, destination, raster_config, category=resolved
            )
            check_source(raster, adapted["identity"])
            check_source(source, expected)
        return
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
    elif resolved in ("multiframe_document", "tiff_recompression"):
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



def primary_jpeg_resize_authorization(
    source, data, dimensions, geometry, resize_filter,
):
    """Authorize a still derivative of identified HDR or Motion Photo JPEGs.

    Unknown auxiliary layouts are not eligible for this fallback.
    The complete source and requested geometry remain bound to review.
    """
    from kim_jpeg_gainmap import (
        scan, payload, digest, ISO, XMP, EXTENDED_XMP,
        _is_c2pa_app11,
    )

    end, segments = scan(data)

    hdr = False
    motion = False
    signed = False

    for segment in segments:
        packet = payload(data, segment)

        if segment.marker == 0xe2 and packet.startswith(ISO):
            hdr = True

        elif segment.marker == 0xe1 and packet.startswith(
            (XMP, EXTENDED_XMP)
        ):
            hdr = hdr or any(
                marker in packet
                for marker in (
                    b"GainMap",
                    b"hdrgm:",
                    b"http://ns.adobe.com/hdr-gain-map/",
                )
            )

            motion = motion or any(
                marker in packet
                for marker in (
                    b"MotionPhoto",
                    b"MicroVideo",
                )
            )

        elif segment.marker == 0xeb:
            signed = signed or _is_c2pa_app11(packet)

    if end < len(data):
        trailing = data[end:]
        motion = motion or (
            len(trailing) >= 8
            and b"ftyp" in trailing[:64]
        )

    # Do not discard proprietary Samsung metadata under
    # an unrelated Pixel/HDR fallback policy.
    if data.endswith(b"SEFT"):
        return None

    if not (hdr or motion):
        return None

    if (
        dimensions is None
        or len(dimensions) != 2
        or any(
            type(value) is not int or value <= 0
            for value in dimensions
        )
    ):
        raise ValueError(
            "Standard JPEG Resize requires reviewed dimensions."
        )

    if resize_filter not in ("auto", "Lanczos", "Cubic", "Point"):
        raise ValueError("Unsupported Resize resampling algorithm")

    discarded = []

    if hdr:
        discarded.append("HDR gain map")

    if motion:
        discarded.append("Motion Photo video")

    return {
        "mode": "primary-jpeg",
        "source_sha256": digest(data),
        "base_dimensions": list(dimensions),
        "geometry": geometry,
        "resize_filter": resize_filter,
        "discarded": discarded,
        "c2pa_removed": signed,
    }


def primary_jpeg_resize_disclosure(authorization):
    """Describe the exact approved loss before publication."""
    discarded = list(authorization["discarded"])
    if authorization["c2pa_removed"]:
        discarded.append("C2PA Content Credentials")
    return (
        "Standard JPEG derivative: "
        + " and ".join(discarded)
        + " will not be retained. Original file is unchanged."
    )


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
            # ISO BMFF ftyp brand inspection is a bounded header observation.
            # The full preservation validator still checks the container and
            # refuses unsupported auxiliary content.
            from kim_isobmff_verify import AVIF_BRANDS, HEIF_BRANDS

            specific_heic = HEIF_BRANDS - {b"mif1", b"msf1"}
            box_size = int.from_bytes(signature[:4], "big")
            coder = None

            if 16 <= box_size <= 520 and box_size % 4 == 0:
                ftyp_box = os.pread(stream.fileno(), box_size, 0)
                if len(ftyp_box) == box_size and ftyp_box[4:8] == b"ftyp":
                    major_brand = ftyp_box[8:12]
                    compat_brands = {
                        ftyp_box[idx:idx + 4]
                        for idx in range(16, box_size, 4)
                    }
                    all_brands = {major_brand} | compat_brands
                    has_avif = bool(all_brands & AVIF_BRANDS)
                    has_heic = bool(all_brands & specific_heic)

                    if major_brand in AVIF_BRANDS and not has_heic:
                        coder = "AVIF"
                    elif major_brand in specific_heic and not has_avif:
                        coder = "HEIC"
                    elif major_brand in (b"mif1", b"msf1"):
                        if has_avif and not has_heic:
                            coder = "AVIF"
                        elif has_heic and not has_avif:
                            coder = "HEIC"

            if coder is None:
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
        from kim_jpeg_gainmap import (
            GainMapError, protected_read,
        )
        from kim_samsung_sef import SEFError

        try:
            auxiliary = inspect_jpeg_resize_auxiliary(
                source,
                geometry,
                planned_dimensions,
            )

            if auxiliary is not None and auxiliary[0] == "hdr":
                from kim_jpeg_gainmap import hdr_resize_authorization

                if planned_dimensions is not None:
                    hdr_resize_authorization(
                        auxiliary[1],
                        auxiliary[2],
                        planned_dimensions,
                        geometry,
                        resize_filter,
                    )

        except (GainMapError, SEFError, ValueError):
            # The source must still be the exact protected image
            # observed before preservation qualification.
            checkpoint()
            check_source(source, expected)

            data = protected_read(str(source))

            authorization = primary_jpeg_resize_authorization(
                source,
                data,
                planned_dimensions,
                geometry,
                resize_filter,
            )

            if authorization is None:
                raise

            if observe_hdr is None:
                raise ValueError(
                    "Standard JPEG Resize requires explicit review."
                )

            checkpoint()
            check_source(source, expected)

            observe_hdr(authorization)

            return primary_jpeg_resize_disclosure(authorization)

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

            if auxiliary[2]:
                return "Samsung capture metadata will be preserved."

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
    qualified_header_coders = ("JPEG", "PNG", "WEBP")
    deferred_full_decode = False
    originals = None

    if (
        expected_format in qualified_header_coders
        and hdr_authorization is None
    ):
        header_inspected = inspect_image_source(
            source, identity,
            fields=fmt,
            full_decode=False,
            operand=operand,
        )
        if header_inspected.returncode == 0 and not header_inspected.stderr:
            try:
                candidate = _decode_raster_frame_records(header_inspected)
            except ValueError:
                candidate = None
            if (
                candidate is not None
                and len(candidate) == 1
                and candidate[0][0] == expected_format
            ):
                originals = candidate
                deferred_full_decode = True

    if originals is None:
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

    primary_jpeg = (
        isinstance(hdr_authorization, dict)
        and hdr_authorization.get("mode") == "primary-jpeg"
    )

    if primary_jpeg:
        if source_format != "JPEG" or expected_format != "JPEG":
            raise ValueError(
                "Primary-JPEG authorization requires JPEG input and output."
            )

        from kim_jpeg_gainmap import protected_read, scan
        from kim_process import checkpoint, check_source

        checkpoint()
        check_source(source, identity)

        source_data = protected_read(str(source))
        primary_end, _ = scan(source_data)

        dimensions = tuple(
            planned_geometry(
                originals[0][1],
                originals[0][2],
                geometry,
            )
        )

        expected = primary_jpeg_resize_authorization(
            source,
            source_data,
            dimensions,
            geometry,
            resize_filter,
        )

        if expected is None or expected != hdr_authorization:
            raise ValueError(
                "Standard JPEG authorization differs from reviewed source."
            )

        check_source(source, identity)

    elif source_format == "JPEG":
        auxiliary = inspect_jpeg_resize_auxiliary(
            source,
            geometry,
        )

    if deferred_full_decode and (
        primary_jpeg
        or (auxiliary is not None and auxiliary[0] != "ordinary")
        or (auxiliary is not None and auxiliary[0] == "ordinary" and bool(auxiliary[2]))
    ):
        inspected = inspect_image_source(
            source, identity,
            fields=fmt,
            full_decode=True,
            operand=operand,
        )
        full_originals = _decode_raster_frame_records(inspected)
        if full_originals != originals:
            raise ValueError(
                "Full source decode differs from header observation"
            )
        originals = full_originals
        source_format = originals[0][0]
        deferred_full_decode = False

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

    if hdr_authorization is not None and not primary_jpeg:
        raise ValueError(
            "Unexpected HDR authorization for a non-HDR source."
        )

    if auxiliary is not None and auxiliary[0] == "dependent":
        dependent = auxiliary[1:]

    if auxiliary is not None and auxiliary[0] == "ordinary":
        sef_suffix = auxiliary[2]

    elif dependent is None and not primary_jpeg:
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
    if primary_jpeg:
        import tempfile

        from kim_jpeg_gainmap import (
            scan, payload, _is_c2pa_app11,
        )
        from kim_recipe_image import (
            _restore_extended_jpeg_metadata,
            run as run_metadata,
        )
        from kim_jpeg_webp_metadata import (
            regenerate_exif_jpeg_thumbnail,
        )

        # Use only the structurally verified primary JPEG.
        # Discard the original auxiliary trailer before decoding.
        primary = source_data[:primary_end]

        # Remove invalidated credentials from the private
        # primary input; never modify the source file.
        _, primary_segments = scan(primary)

        signed_segments = [
            segment
            for segment in primary_segments
            if segment.marker == 0xeb
            and _is_c2pa_app11(payload(primary, segment))
        ]

        for segment in reversed(signed_segments):
            primary = (
                primary[:segment.start]
                + primary[segment.end:]
            )

        with tempfile.TemporaryDirectory(
            prefix=".kimng-primary-resize-",
            dir=Path(destination).parent,
        ) as workspace:
            primary_path = Path(workspace) / "primary.jpg"
            primary_path.write_bytes(primary)

            result = run_process(
                [
                    "magick",
                    "JPEG:" + str(primary_path),
                    *options,
                    "-resize", geometry,
                    "-format", r"%w %h\n",
                    "-write", "info:",
                    output,
                ],
                timeout=180,
            )

            if result.returncode:
                raise ValueError(
                    "ImageMagick could not resize the primary JPEG"
                )

            stage("Restoring supported still-image metadata")

            # Metadata restoration must not reopen the original.
            # Reuse the complete protected source bytes already
            # bound to the reviewed SHA-256 authorization.
            metadata_source = Path(workspace) / "metadata-source.jpg"
            metadata_source.write_bytes(source_data)

            _restore_extended_jpeg_metadata(
                metadata_source,
                destination,
                ["-EXIF", "-XMP", "-IPTC"],
            )

            actual_dimensions = (
                result.stdout.decode("ascii")
                .strip().splitlines()
            )

            if len(actual_dimensions) != 1:
                raise ValueError(
                    "Expected one resized primary JPEG"
                )

            width, height = map(
                int, actual_dimensions[0].split()
            )

            if [width, height] != expected["base_dimensions"]:
                raise ValueError(
                    "Primary JPEG dimensions differ from review"
                )

            tags = [
                "-EXIF:ExifImageWidth=" + str(width),
                "-EXIF:ExifImageHeight=" + str(height),
            ]

            if config["auto_orient"]:
                tags.extend((
                    "-EXIF:Orientation#=1",
                    "-XMP-tiff:Orientation#=1",
                ))

            run_metadata([
                "exiftool", "-overwrite_original",
                *tags, str(destination),
            ])

            regenerate_exif_jpeg_thumbnail(
                primary,
                destination,
            )

            # Verify the final derivative, after all metadata
            # restoration and thumbnail reconstruction.
            final_data = protected_read(str(destination))
            final_end, final_segments = scan(final_data)

            if final_end != len(final_data):
                raise ValueError(
                    "Unexpected trailer in standard JPEG derivative"
                )

            from kim_jpeg_gainmap import (
                ISO, MPF, EXTENDED_XMP,
            )
            from kim_recipe_image import (
                _jpeg_needs_auxiliary_cleanup,
            )

            if _jpeg_needs_auxiliary_cleanup(destination):
                raise ValueError(
                    "Unexpected auxiliary references in resized JPEG"
                )

            for segment in final_segments:
                packet = payload(final_data, segment)

                if (
                    segment.marker == 0xe2
                    and packet.startswith((ISO, MPF))
                ) or (
                    segment.marker == 0xe1
                    and packet.startswith(EXTENDED_XMP)
                ) or (
                    segment.marker == 0xeb
                    and _is_c2pa_app11(packet)
                ):
                    raise ValueError(
                        "Invalidated auxiliary metadata remains"
                    )

            checkpoint()
            check_source(source, identity)

    else:
        result = run_protected_image_encoder(
            source, identity,
            ["magick", operand, *options, "-resize", geometry,
             "-format", r"%w %h\n", "-write", "info:", output],
        )
    if result.returncode or (deferred_full_decode and result.stderr.strip()):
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
            extracted_profile = _extract_container_icc_from_fd(stream.fileno())
            if extracted_profile is None:
                stream.seek(0)
                output_profile = run_process(
                    ["exiftool", "-b", "-ICC_Profile", "-"],
                    stdin=stream,
                    timeout=180,
                )
                if output_profile.returncode or output_profile.stdout != icc:
                    raise ValueError(
                        "Resize output did not retain the original color profile"
                    )
            elif extracted_profile != icc:
                raise ValueError(
                    "Resize output did not retain the original color profile"
                )
    destination_formats = {"PBM", "PGM", "PPM", "PAM"} if expected_format == "PNM" else {expected_format}
    if (
        len(actual) != (1 if primary_jpeg else len(originals))
        or any(coder not in destination_formats for coder, _, _ in actual)
        or [f"{width} {height}" for _, width, height in actual] != dimensions
    ):
        raise ValueError("The Resize output format, frame count or dimensions differ from the requested result")


def _transform_arguments(entry):
    import re

    action = entry.get("action")
    if action in ("flip", "flop"):
        return ["-" + action]
    if action == "EXIF":
        return ["-auto-orient"]
    if isinstance(action, str) and re.fullmatch(
        r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", action
    ):
        return ["-rotate", action]
    raise ValueError("Invalid reviewed transformation action")


def verify_reviewed_transform(plan, entries=None):
    """Validate the native plan and its selected sources before staging."""
    import os
    from kim_destination import physical_target_key, verify_entry
    from kim_plan_validation import verify_plan
    from kim_review_classification import classify_preservation

    operation = plan.get("operation")
    policy = plan.get("policy")
    if operation != "transform" or policy != "create":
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
        method = entry.get("method")
        if method not in ("lossless", "preserved", "reencode"):
            raise ValueError("Invalid reviewed transformation method")
        if method == "preserved":
            preservation = entry.get("preservation")
            if not isinstance(preservation, dict):
                raise ValueError("Missing reviewed preservation plan")
            if not preservation.get("source_sha256"):
                raise ValueError("Missing source digest binding in transformation preservation plan")
            disclosures = tuple(preservation.get("disclosures") or ())
            expected_class = classify_preservation(blocked=False, warnings=disclosures)
            if "preservation_class" in entry and entry.get("preservation_class") != expected_class:
                raise ValueError("Transformation preservation class does not match reviewed disclosures")
            if disclosures and tuple(entry.get("warnings") or ()) != disclosures:
                raise ValueError("Transformation warnings do not match frozen preservation disclosures")
            if not disclosures and entry.get("warnings"):
                raise ValueError("Unexpected unapproved warnings in transformation preservation entry")
        _transform_arguments(entry)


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
    arguments = _transform_arguments(entry)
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
    output_operand = "TGA:-" if coder == "TGA" else "-"
    with os.fdopen(open_inspection_fd(destination), "rb") as stream:
        actual = _decode_raster_frame_records(
            inspect_image_descriptor(
                stream.fileno(),
                fields=fmt,
                full_decode=True,
                operand=output_operand,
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
    if entry["action"] not in ("flip", "flop"):
        os.utime(destination, ns=(entry["atime_ns"], entry["identity"][3]))


def _reviewed_resize_admitted(plan):
    return plan.get("policy") == "create" and bool(plan.get("entries"))


def require_create_only_image_plan(plan, operation):
    """Reject replacement authority before reviewed image execution."""
    if (
        operation not in ("convert", "resize", "transform")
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


def _freeze_approval_value(value):
    """Recursively freeze approval containers into immutable views."""
    from collections.abc import Mapping
    from types import MappingProxyType

    if isinstance(value, Mapping):
        return MappingProxyType(
            {k: _freeze_approval_value(v) for k, v in value.items()}
        )
    if isinstance(value, list):
        return tuple(_freeze_approval_value(v) for v in value)
    if isinstance(value, tuple):
        return tuple(_freeze_approval_value(v) for v in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze_approval_value(v) for v in value)
    return value


def _thaw_approval_value(value):
    """Materialize a private mutable copy of a frozen approval structure."""
    from collections.abc import Mapping

    if isinstance(value, Mapping):
        return {k: _thaw_approval_value(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_thaw_approval_value(v) for v in value]
    return value


class ValidatedImageApproval:
    """Immutable snapshot produced by verify_image_approval_against_request."""

    __slots__ = (
        "operation",
        "plan",
        "expected_request",
        "conversion_categories",
    )

    def __init__(
        self,
        operation,
        plan,
        expected_request,
        *,
        conversion_categories=(),
    ):
        object.__setattr__(self, "operation", operation)
        object.__setattr__(self, "plan", _freeze_approval_value(plan))
        object.__setattr__(
            self, "expected_request", _freeze_approval_value(expected_request)
        )
        object.__setattr__(
            self,
            "conversion_categories",
            tuple(conversion_categories) if conversion_categories else (),
        )

    def __setattr__(self, name, value):
        raise AttributeError("ValidatedImageApproval is immutable")

    def __delattr__(self, name):
        raise AttributeError("ValidatedImageApproval is immutable")


def _make_validated_approval(
    operation, plan, expected_request, *, conversion_categories=()
):
    return ValidatedImageApproval(
        operation,
        plan,
        expected_request,
        conversion_categories=conversion_categories,
    )


@trace_span("approval.validation", detail=False)
def verify_image_approval_against_request(plan, expected_request):
    """Independently verify an approved plan against the authoritative request.

    Never reconstructs expected selection or configuration from the plan itself.
    """
    from collections import Counter
    from kim_preview import (
        classified_plan_inventory,
        logical_absolute,
        physical_target_key,
    )
    from kim_plan_validation import verify_plan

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
        active_sources = [logical_absolute(e["source"]) for e in plan["entries"]]
        if "reviewed_targets" in expected_request:
            reviewed_targets = expected_request.get("reviewed_targets")
            if (
                not isinstance(reviewed_targets, dict)
                or set(reviewed_targets) != set(active_sources)
            ):
                raise ValueError("Incomplete independent Resize target map.")
            selected_keys = {
                physical_target_key(source)
                for source in expected_norm
            }
            seen_target_keys = set()
            for entry in plan["entries"]:
                source = logical_absolute(entry["source"])
                if entry["target"] != reviewed_targets[source]:
                    raise ValueError("Reviewed Resize filename changed.")
                target_key = physical_target_key(entry["target"])
                if target_key in selected_keys:
                    raise ValueError("Resize output aliases a selected source.")
                if target_key in seen_target_keys:
                    raise ValueError("Duplicate approved Resize target.")
                seen_target_keys.add(target_key)
        verify_plan(plan)
        return _make_validated_approval("resize", plan, expected_request)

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
        if conversion_tiff_mode(plan_config) != conversion_tiff_mode(expected_config):
            raise ValueError("Approved TIFF compression differs from request.")
        if conversion_tiff_predictor(plan_config) != conversion_tiff_predictor(expected_config):
            raise ValueError("Approved TIFF predictor differs from request.")
        if conversion_png_depth(plan_config) != conversion_png_depth(expected_config):
            raise ValueError("Approved PNG bit depth differs from request.")
        if conversion_webp_settings(plan_config) != conversion_webp_settings(expected_config):
            raise ValueError("Approved WebP settings differ from request.")
        if conversion_heif_settings(plan_config) != conversion_heif_settings(expected_config):
            raise ValueError("Approved AVIF/HEIC settings differ from request.")
        if conversion_jxl_settings(plan_config) != conversion_jxl_settings(expected_config):
            raise ValueError("Approved JPEG XL settings differ from request.")
        reviewed_targets = expected_request.get("reviewed_targets")
        if (
            not isinstance(reviewed_targets, dict)
            or set(reviewed_targets) != set(active_sources)
        ):
            raise ValueError("Incomplete independent conversion target map.")
        selected_keys = {
            physical_target_key(source)
            for source in expected_norm
        }
        seen_target_keys = set()
        for entry in entries:
            source = logical_absolute(entry["source"])
            if entry["target"] != reviewed_targets[source]:
                raise ValueError("Reviewed conversion filename changed.")
            target_key = physical_target_key(entry["target"])
            if target_key in selected_keys:
                raise ValueError("Conversion output aliases a selected source.")
            if target_key in seen_target_keys:
                raise ValueError("Duplicate approved conversion target.")
            seen_target_keys.add(target_key)

        categories = admit_conversion_plan(plan)
        verify_plan(plan)
        return _make_validated_approval(
            "convert",
            plan,
            expected_request,
            conversion_categories=tuple(categories),
        )

    if operation == "transform":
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

        blocked = expected_request.get(
            "reviewed_blocked_sources", {}
        )

        if not isinstance(blocked, dict):
            raise ValueError("Invalid reviewed blocked-source inventory.")

        if (
            set(blocked) - set(expected_norm)
            or set(blocked) & expected_skips
            or set(blocked) & set(active_sources)
            or any(
                not isinstance(reason, str) or not reason.strip()
                for reason in blocked.values()
            )
        ):
            raise ValueError("Unexpected blocked-source inventory.")

        if set(excluded_sources) != expected_skips | set(blocked):
            raise ValueError(
                "Transformation exclusions differ from reviewed Skip or Blocked actions."
            )

        for entry in excluded:
            source = logical_absolute(entry["source"])

            if source in blocked:
                if (
                    entry.get("status") != "error"
                    or entry.get("reason") != blocked[source]
                    or entry.get("target")
                    or "publication" in entry
                    or "destination" in entry
                    or entry.get("collision_skip")
                ):
                    raise ValueError(
                        "Invalid reviewed blocked transformation: "
                        + source
                    )
                continue

            if entry.get("status") != "skip":
                raise ValueError("Unexpected transformation exclusion status.")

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
                entry.get("action") != settings["action"]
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
        return _make_validated_approval(operation, plan, expected_request)

    raise ValueError(f"Unsupported image operation: {operation!r}")



def transform_resource_observation(
    entry, operation, observation, loss_plan
):
    """Retain resource facts for qualified ordinary transformations.

    These observations do not authorize publication or replace
    the existing independent preservation checks.
    """
    from kim_jpeg_lossless import normalize_operation

    if (
        observation is None
        or loss_plan is None
        or entry.get("method") not in ("lossless", "reencode")
        or entry.get("preservation")
        or entry.get("warnings")
        or entry.get("preservation_class") != "Ready"
    ):
        return None

    token, records = observation

    if (
        tuple(token) != tuple(entry["identity"][:5])
        or len(records) != 1
    ):
        return None

    coder, width, height = records[0]

    if (
        coder not in {"JPEG", "PNG", "WEBP"}
        or type(width) is not int
        or type(height) is not int
        or width <= 0
        or height <= 0
    ):
        return None

    # Explicitly exclude specialized lossless JPEG summaries,
    # including descriptive Samsung SEF preservation.
    if coder == "JPEG":
        if (
            loss_plan.summary != "Lossless JPEG"
            or entry["method"] != "lossless"
            or not loss_plan.is_jpeg
        ):
            return None
    elif entry["method"] != "reencode":
        return None

    arguments = _transform_arguments(entry)

    canonical = normalize_operation(
        arguments[0],
        arguments[1] if len(arguments) == 2 else "",
    )

    if canonical is None or canonical == "auto_orient":
        return None

    # Orthogonal transformations never increase pixel count.
    # JPEG lossless plans contain authoritative raw and target
    # geometry, including composed EXIF orientation.
    if coder == "JPEG":
        if (
            (loss_plan.raw_width, loss_plan.raw_height)
            != (width, height)
        ):
            return None

        output_width = loss_plan.target_width
        output_height = loss_plan.target_height

        if (
            output_width <= 0
            or output_height <= 0
            or output_width * output_height != width * height
        ):
            return None

    elif canonical in ("rotate_90", "rotate_270"):
        output_width, output_height = height, width

    elif canonical == "auto_orient":
        # Non-JPEG orientation is not part of this observation.
        # Retain sequential execution rather than infer geometry.
        return None

    else:
        output_width, output_height = width, height

    return {
        "format": coder,
        "width": width,
        "height": height,
        "frames": 1,
        "animated": False,
        "output_width": output_width,
        "output_height": output_height,
    }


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
    validated = verify_image_approval_against_request(plan, expected_request)
    return _execute_validated_image_batch(
        validated,
        progress=progress,
        item_finished=item_finished,
        cancelled=cancelled,
    )


def _execute_validated_image_batch(
    validated,
    *,
    progress=None,
    item_finished=None,
    cancelled=None,
):
    import os

    from kim_destination import (
        PostPublicationDurabilityError,
        publish_reviewed_derivative,
        verify_entry,
    )
    from kim_process import (
        checkpoint,
        inspection_context,
    )

    if not isinstance(validated, ValidatedImageApproval):
        raise ValueError("Expected a validated image approval.")

    plan = _thaw_approval_value(validated.plan)
    operation = validated.operation
    resize = operation == "resize"
    transform = operation == "transform"
    conversion_categories = None
    if transform:
        admitted = plan.get("policy") == "create"
    elif resize:
        admitted = _reviewed_resize_admitted(plan)
    else:
        conversion_categories = list(validated.conversion_categories)
        admitted = bool(conversion_categories)
    if not admitted:
        raise ValueError("Batch is outside qualified reviewed image execution")

    config = plan["config"]
    entries = plan["entries"]


    import time
    from threading import Lock

    from kim_process import (
        cancelled as processing_cancelled,
        derivative_worker_budget,
        ordered_inspections,
        encoder_thread_context,
    )

    started = time.monotonic()
    results = []
    publication_lock = Lock()

    # JPEG-to-WebP is independently qualified for a
    # larger worker allowance. Other workflows retain the
    # established conservative resource policy.
    expanded_webp = (
        operation == "convert"
        and format_class(config["format"]) == "WEBP"
        and len(conversion_categories or ()) == len(entries)
        and all(
            category == "ordinary_still"
            and format_class(
                entry["preview_source"]["format"]
            ) == "JPEG"
            for entry, category in zip(
                entries, conversion_categories or ()
            )
        )
    )

    worker_ceiling = 8 if expanded_webp else 4
    cpus_per_worker = 2 if expanded_webp else 4

    try:
        requested = int(
            os.environ.get(
                "KIMNG_BATCH_WORKERS",
                str(worker_ceiling),
            )
        )
    except ValueError:
        requested = 1

    requested = max(1, min(worker_ceiling, requested))

    # Concurrent qualification covers ordinary still raster
    # conversion and Resize. Specialized preservation paths
    # and other derivative operations remain sequential.
    eligible = (
        operation == "convert"
        and format_class(config["format"]) in {
            "JPEG", "PNG", "WEBP"
        }
        and len(conversion_categories or ()) == len(entries)
        and all(
            category == "ordinary_still"
            and format_class(
                entry["preview_source"]["format"]
            ) in {"JPEG", "PNG", "WEBP", "JXL"}
            for entry, category in zip(
                entries, conversion_categories or ()
            )
        )
    )

    if resize:
        eligible = all(
            entry.get("preview_source", {}).get("format")
            in {"JPEG", "PNG", "WEBP"}
            and entry["preview_source"].get("frames") == 1
            and entry["preview_source"].get("animated") is False
            and "output_width" in entry["preview_source"]
            and "output_height" in entry["preview_source"]
            and not entry.get("hdr_resize_authorization")
            for entry in entries
        )

    if transform:
        eligible = (
            os.environ.get("KIMNG_TRANSFORM_CONCURRENCY", "1")
            == "1"
            and all(
                entry.get("preview_source", {}).get("format")
                in {"JPEG", "PNG", "WEBP"}
                and entry["preview_source"].get("frames") == 1
                and entry["preview_source"].get("animated") is False
                and "output_width" in entry["preview_source"]
                and "output_height" in entry["preview_source"]
                and not entry.get("preservation")
                and not entry.get("warnings")
                and entry.get("preservation_class") == "Ready"
                and (
                    (
                        entry["preview_source"]["format"] == "JPEG"
                        and entry.get("method") == "lossless"
                        and entry.get("method_summary") == "Lossless JPEG"
                    )
                    or (
                        entry["preview_source"]["format"] in {"PNG", "WEBP"}
                        and entry.get("method") == "reencode"
                    )
                )
                for entry in entries
            )
        )

    budget = derivative_worker_budget(
        entries,
        requested if eligible else 1,
        worker_ceiling=worker_ceiling,
        cpus_per_worker=cpus_per_worker,
    )

    if not eligible and requested > 1:
        budget["reason"] = "Execution path remains sequential"

    budget["requested_workers"] = requested
    workers = budget["workers"]

    try:
        encoder_threads = int(
            os.environ.get(
                "KIMNG_ENCODER_THREADS",
                "2" if workers > 1 else "0",
            )
        )
    except ValueError:
        encoder_threads = 0

    encoder_threads = (
        max(1, min(32, encoder_threads))
        if encoder_threads > 0 and eligible
        else None
    )

    tracing = os.environ.get("KIMNG_BATCH_TIMING") == "1"

    stage_totals = {}
    stage_lock = Lock()

    serial_progress = progress if workers == 1 else None

    def execute_one(item):
        index, entry = item
        source = Path(entry["source"])
        target = Path(entry["target"])
        if serial_progress is not None:
            serial_progress(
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

                if serial_progress is not None:
                    serial_progress(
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

                if serial_progress is not None:
                    serial_progress(
                        index,
                        len(entries),
                        str(source),
                        "Publishing approved output",
                    )

                if transform:
                    verify_reviewed_transform(plan, [entry])
                with publication_lock:
                    checkpoint()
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

            elif processing_cancelled():
                result["cancelled"] = True

            else:
                result["error"] = str(error)

        return result

    def task(item):
        from contextvars import copy_context

        index, entry = item
        parent_context = copy_context()

        def active_cancellation():
            return parent_context.run(processing_cancelled)

        current_stage = "Preparing reviewed image"
        stage_started = time.monotonic()

        def account_stage():
            if not tracing:
                return

            elapsed = time.monotonic() - stage_started

            with stage_lock:
                record = stage_totals.setdefault(
                    current_stage,
                    {"calls": 0, "seconds": 0.0},
                )

                record["calls"] += 1
                record["seconds"] += elapsed

        def report_stage(message):
            nonlocal current_stage, stage_started

            account_stage()

            current_stage = message
            stage_started = time.monotonic()

            if serial_progress is not None:
                serial_progress(
                    index,
                    len(entries),
                    str(entry["source"]),
                    message,
                )

        with (
            inspection_context(
                cancelled=active_cancellation,
                progress=report_stage,
            ),
            encoder_thread_context(encoder_threads),
        ):
            try:
                return index, execute_one(item)
            finally:
                account_stage()

    if workers > 1 and progress is not None:
        progress(
            0,
            len(entries),
            "",
            f"Processing images concurrently ({workers} workers)",
        )

    with inspection_context(cancelled=cancelled):
        with ordered_inspections(
            task,
            enumerate(entries, 1),
            workers=workers,
            settle_started=True,
            completion_order=workers > 1,
            span_name="execution.worker",
        ) as outcomes:

            indexed_results = []

            for index, result in outcomes:
                indexed_results.append((index, result))
                results.append(result)

                if workers > 1 and progress is not None:
                    progress(
                        len(results),
                        len(entries),
                        "",
                        f"Processing images concurrently ({workers} workers)",
                    )

                if item_finished is not None:
                    item_finished(result)

    # Progress and terminal notifications use completion
    # order. The returned execution report remains in the
    # original reviewed selection order.
    results = [
        result
        for _, result in sorted(
            indexed_results,
            key=lambda item: item[0],
        )
    ]

    if tracing:
        import json

        report = {
            "schema_version": 1,
            "measurement": "reviewed_derivative_execution",
            "operation": operation,
            "elapsed_seconds": round(
                time.monotonic() - started, 6
            ),
            "resource_admission": budget,
            "encoder_thread_limit": encoder_threads,
            "stage_measurement": (
                "Aggregate worker elapsed time; "
                "stages may overlap"
            ),
            "stages": {
                name: {
                    "calls": record["calls"],
                    "seconds": round(record["seconds"], 6),
                }
                for name, record in sorted(stage_totals.items())
            },
            "completed": len(results),
            "succeeded": sum(
                bool(result.get("ok"))
                for result in results
            ),
            "cancelled": sum(
                bool(result.get("cancelled"))
                for result in results
            ),
            "failed": sum(
                not result.get("ok")
                and not result.get("cancelled")
                for result in results
            ),
        }

        print(
            "KIMNG_BATCH_TIMING "
            + json.dumps(report, sort_keys=True),
            file=sys.stderr,
            flush=True,
        )

    return results


def run_reviewed_image_batch(
    plan, operation, *, expected_request, executor=None
):
    """Run an already-verified reviewed image plan in-process with Qt progress.

    Returns 0 on full success, 130 on cancellation, 1 on failure.
    """
    import os

    require_create_only_image_plan(plan, operation)
    validated = verify_image_approval_against_request(plan, expected_request)
    if executor is None:
        def _invoke(**kwargs):
            return _execute_validated_image_batch(validated, **kwargs)
    else:
        def _invoke(**kwargs):
            return executor(
                validated.plan,
                expected_request=validated.expected_request,
                **kwargs,
            )
    action = {
        "resize": "Resize",
        "convert": "Convert",
        "transform": "Rotate, Flip and Flop",
    }[operation]
    initial = {
        "resize": "Resizing",
        "convert": "Converting",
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
            for entry in validated.plan["entries"]
        ):
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance() or QApplication([])
            if _kimng_gui_trace_started is not None:
                from kim_trace_qt import install_gui_trace
                install_gui_trace(app, _kimng_gui_trace_started)

        results = _invoke()

    else:
        from PySide6.QtCore import QThread, Signal
        from PySide6.QtWidgets import QApplication
        from kim_job import (
            create_job_progress_dialog,
            BatchProgressController,
        )

        app = QApplication.instance() or QApplication(sys.argv[:1])
        if _kimng_gui_trace_started is not None:
            from kim_trace_qt import install_gui_trace
            install_gui_trace(app, _kimng_gui_trace_started)
        total = len(validated.plan["entries"])

        class Worker(QThread):
            progressed = Signal(int, int, str, str)
            item_done = Signal(object)

            def __init__(self, parent):
                super().__init__(parent)
                self.results = None
                self.error = None

            def run(self):
                try:
                    self.results = _invoke(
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
