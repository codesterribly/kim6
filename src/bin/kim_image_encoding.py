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


def main(argv):
    match argv:
        case ["encoding-data"]:
            for kind, values in _encoding_data().items():
                for key, value in values.items():
                    print(kind, key, value, sep="\t")
            return 0
        case ["supports", coder, operation]:
            return 0 if FormatRegistry.parse(sys.stdin.read()).supports(coder, operation) else 1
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
