#!/usr/bin/env python3
"""Fail-closed TIFF compressed-strip/tile preservation verifier."""

import argparse
from pathlib import Path
import struct
import sys

class UnsupportedTIFF(ValueError):
    pass

def encoded_payloads(path):
    """Compare Classic TIFF/BigTIFF strips, tiles and SubIFD tree contents.

    Metadata offsets may change during edits. Encoded image payloads
    and their directory hierarchy must remain identical.
    """
    data = Path(path).read_bytes()
    return _inspect_directories(lambda pos, length: data[pos:pos + length], len(data))


def recompression_pages(path, expected_identity, *, allow_high_precision=False):
    """Inspect qualified raster-page representations through protected reads."""
    import os
    from kim_process import check_source, checkpoint, open_inspection_fd, source_token

    path = Path(path)
    check_source(path, expected_identity)
    fd = open_inspection_fd(path)
    try:
        before = os.fstat(fd)
        if source_token(before) != expected_identity:
            raise UnsupportedTIFF("TIFF source changed before directory inspection")
        result = _inspect_directories(
            lambda pos, length: os.pread(fd, length, pos), before.st_size,
            recompression=True, checkpoint=checkpoint,
            allow_high_precision=allow_high_precision,
        )
        if source_token(os.fstat(fd)) != expected_identity:
            raise UnsupportedTIFF("TIFF source changed during directory inspection")
    finally:
        os.close(fd)
    check_source(path, expected_identity)
    return result


def _inspect_directories(reader, file_size, *, recompression=False,
                         checkpoint=lambda: None, allow_high_precision=False):
    def read(pos, length):
        if pos < 0 or length < 0 or pos + length > file_size:
            raise UnsupportedTIFF("out-of-bounds TIFF field")
        result = reader(pos, length)
        if len(result) != length:
            raise UnsupportedTIFF("truncated TIFF field")
        return result

    if file_size < 8 or read(0, 2) not in (b"II", b"MM"):
        raise UnsupportedTIFF("invalid TIFF byte order or header")

    endian = "<" if read(0, 2) == b"II" else ">"

    def number(pos, width):
        return struct.unpack(
            endian + {2: "H", 4: "I", 8: "Q"}[width], read(pos, width)
        )[0]

    magic = number(2, 2)

    if magic == 42:
        offset_width = 4
        count_width = 2
        entry_width = 12
        first_offset_pos = 4
    elif magic == 43:
        if (
            file_size < 16
            or number(4, 2) != 8
            or number(6, 2) != 0
        ):
            raise UnsupportedTIFF(
                "invalid BigTIFF offset-size header"
            )
        offset_width = 8
        count_width = 8
        entry_width = 20
        first_offset_pos = 8
    else:
        raise UnsupportedTIFF("unsupported TIFF magic")

    visited = set()
    profile_bytes = 0
    MAX_DIRECTORIES = 1024
    MAX_DEPTH = 16
    MAX_ENTRIES = 100000

    def chain(offset, depth):
        if depth > MAX_DEPTH:
            raise UnsupportedTIFF(
                "SubIFD nesting limit exceeded"
            )

        results = []

        while offset:
            checkpoint()
            if offset in visited:
                raise UnsupportedTIFF(
                    "circular or shared TIFF IFD reference"
                )

            if len(visited) >= MAX_DIRECTORIES:
                raise UnsupportedTIFF(
                    "too many TIFF directories"
                )

            visited.add(offset)

            count = number(offset, count_width)

            if count > MAX_ENTRIES:
                raise UnsupportedTIFF(
                    "excessive TIFF entry count"
                )

            entries = offset + count_width
            next_pos = entries + count * entry_width

            if next_pos + offset_width > file_size:
                raise UnsupportedTIFF(
                    "truncated TIFF directory"
                )

            tags = {}

            for index in range(count):
                pos = entries + index * entry_width
                tag = number(pos, 2)

                if tag in tags:
                    raise UnsupportedTIFF(
                        "duplicate TIFF tag"
                    )

                typ = number(pos + 2, 2)
                elements = number(
                    pos + 4, offset_width
                )
                inline = pos + 4 + offset_width

                tags[tag] = (
                    typ,
                    elements,
                    number(inline, offset_width),
                    inline,
                )

            def values(tag):
                if tag not in tags:
                    raise UnsupportedTIFF(
                        "missing TIFF tag " + str(tag)
                    )

                typ, elements, address, inline = tags[tag]

                types = {
                    3: (2, "H"),
                    4: (4, "I"),
                    13: (4, "I"),
                    16: (8, "Q"),
                    18: (8, "Q"),
                }

                if typ not in types:
                    raise UnsupportedTIFF(
                        "unsupported TIFF pointer type"
                    )

                if typ in (13, 18) and tag != 330:
                    raise UnsupportedTIFF(
                        "unexpected IFD pointer type"
                    )

                if not elements or elements > MAX_ENTRIES:
                    raise UnsupportedTIFF(
                        "invalid TIFF element count"
                    )

                width, fmt = types[typ]
                size = elements * width
                position = (
                    inline if size <= offset_width
                    else address
                )

                if (
                    position < 0
                    or position + size > file_size
                ):
                    raise UnsupportedTIFF(
                        "TIFF value outside file"
                    )

                return struct.unpack_from(
                    endian + str(elements) + fmt,
                    read(position, size),
                    0,
                )

            if recompression:
                nonlocal profile_bytes

                def scalar(tag, default=None):
                    if tag not in tags and default is not None:
                        return default
                    result = values(tag)
                    if len(result) != 1:
                        raise UnsupportedTIFF("Invalid TIFF raster page field")
                    return result[0]

                width, height = scalar(256), scalar(257)
                samples = scalar(277, 1)
                photometric = scalar(262)
                orientation = scalar(274, 1)
                bits = values(258)
                extra = values(338) if 338 in tags else ()
                sample_format = values(339) if 339 in tags else (1,)
                color_samples = {1: 1, 2: 3}.get(photometric, 0)
                ordinary_precision = (
                    bits[0] in (8, 16) and set(sample_format) == {1}
                )
                high_precision = (
                    allow_high_precision
                    and bool(color_samples)
                    and len(bits) == samples
                    and set(bits) == {32}
                    and samples in (color_samples, color_samples + 1)
                    and extra == (() if samples == color_samples else (2,))
                    and orientation in range(1, 9)
                    and len(sample_format) in (1, samples)
                    and len(set(sample_format)) == 1
                    and sample_format[0] in (1, 2, 3)
                )

                if (
                    not width or not height or not color_samples
                    or samples not in (color_samples, color_samples + 1)
                    or len(bits) != samples or len(set(bits)) != 1
                    or not (ordinary_precision or high_precision)
                    or extra != (() if samples == color_samples else (2,))
                    or len(sample_format) not in (1, samples)
                    or orientation not in range(1, 9)
                    or scalar(284, 1) != 1
                    or scalar(254, 0) not in (0, 2)
                    or scalar(255, 1) not in (1, 3)
                    or 330 in tags
                ):
                    raise UnsupportedTIFF(
                        "TIFF recompression requires ordinary unsigned 8/16-bit RGB or grayscale pages "
                        "with optional unassociated alpha and no subordinate images."
                    )

                profile = b""
                if 34675 in tags:
                    typ, length, address, inline = tags[34675]
                    profile_bytes += length
                    if typ != 7 or not 128 <= length <= 16 * 1024 * 1024 or profile_bytes > 64 * 1024 * 1024:
                        raise UnsupportedTIFF("Unqualified TIFF page ICC profile storage")
                    profile = read(inline if length <= offset_width else address, length)

                page = (width, height, bits[0], photometric, samples, orientation, profile)
                if high_precision:
                    page += (sample_format[0],)

            tiled = 324 in tags or 325 in tags
            stripped = 273 in tags or 279 in tags

            if tiled and stripped:
                raise UnsupportedTIFF(
                    "mixed strips and tiles"
                )

            if tiled:
                offsets = values(324)
                lengths = values(325)
            elif stripped:
                offsets = values(273)
                lengths = values(279)
            else:
                raise UnsupportedTIFF(
                    "IFD lacks encoded strips or tiles"
                )

            if len(offsets) != len(lengths):
                raise UnsupportedTIFF(
                    "image block counts disagree"
                )

            blocks = []

            for begin, length in zip(offsets, lengths):
                if (
                    not begin
                    or not length
                    or begin + length > file_size
                ):
                    raise UnsupportedTIFF(
                        "invalid compressed image extent"
                    )

                if not recompression:
                    blocks.append(read(begin, length))

            if recompression:
                results.append(page)
            elif 330 in tags:
                if tags[330][0] not in (4, 13, 16, 18):
                    raise UnsupportedTIFF(
                        "invalid SubIFD pointer type"
                    )

                pointers = values(330)

                if not all(pointers):
                    raise UnsupportedTIFF(
                        "null TIFF SubIFD pointer"
                    )

                children = []

                for pointer in pointers:
                    nested = chain(pointer, depth + 1)

                    if len(nested) != 1:
                        raise UnsupportedTIFF(
                            "chained SubIFD siblings"
                        )

                    children.append(nested[0])

                results.append((
                    tuple(blocks),
                    ("SubIFDs", tuple(children)),
                ))
            else:
                results.append(tuple(blocks))

            offset = number(
                next_pos, offset_width
            )

        return tuple(results)

    images = chain(number(first_offset_pos, offset_width), 0)

    if not images:
        raise UnsupportedTIFF(
            "no TIFF image directories"
        )

    if recompression and allow_high_precision:
        if any(len(page) == 8 for page in images) and len(images) != 1:
            raise UnsupportedTIFF(
                "32-bit TIFF recompression requires a single page."
            )
    return images


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", required=True, type=Path)
    parser.add_argument("--after", required=True, type=Path)
    args = parser.parse_args()

    try:
        original = encoded_payloads(args.before)
        candidate = encoded_payloads(args.after)

        if original != candidate:
            raise UnsupportedTIFF(
                "compressed TIFF image data changed"
            )

        return 0

    except (OSError, ValueError, struct.error) as exc:
        print(
            f"KIMng TIFF verification refused: {exc}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
