#!/usr/bin/env python3
"""Lossless JPEG/WebP full-metadata reconstruction.

Compressed image data is never decoded or re-encoded.
Unsupported or ambiguous structures are rejected.
"""

import argparse
import struct
import sys
from pathlib import Path


class UnsafeImage(ValueError):
    pass


def orientation_from_exif(data):
    if not data.startswith(b'Exif\x00\x00'):
        raise UnsafeImage('unrecognized EXIF')

    data = data[6:]

    if len(data) < 8 or data[:2] not in (b'II', b'MM'):
        raise UnsafeImage('invalid TIFF header')

    endian = '<' if data[:2] == b'II' else '>'

    if struct.unpack_from(endian + 'H', data, 2)[0] != 42:
        raise UnsafeImage('invalid TIFF marker')

    offset = struct.unpack_from(endian + 'I', data, 4)[0]

    if offset < 8 or offset + 2 > len(data):
        raise UnsafeImage('invalid EXIF IFD offset')

    count = struct.unpack_from(endian + 'H', data, offset)[0]

    if offset + 2 + count * 12 + 4 > len(data):
        raise UnsafeImage('truncated EXIF directory')

    orientation = None

    for index in range(count):
        pos = offset + 2 + index * 12
        tag, kind, number = struct.unpack_from(
            endian + 'HHI', data, pos
        )

        if tag != 274:
            continue

        if orientation is not None or kind != 3 or number != 1:
            raise UnsafeImage('ambiguous orientation')

        orientation = struct.unpack_from(
            endian + 'H', data, pos + 8
        )[0]

        if not 1 <= orientation <= 8:
            raise UnsafeImage('invalid orientation')

    return orientation


def orientation_only_exif(value):
    return (
        b'Exif\x00\x00'
        b'II*\x00\x08\x00\x00\x00\x01\x00'
        + struct.pack('<HHIH', 274, 3, 1, value)
        + b'\x00\x00\x00\x00\x00\x00'
    )


def validate_jpeg_scan(data, start):
    """Validate baseline entropy-coded scan boundaries.

    JPEG byte stuffing and restart markers are permitted. Files
    containing multiple scans or ambiguous trailing structures are
    refused rather than incompletely filtered.
    """
    pos = start

    while pos < len(data):
        pos = data.find(b'\xff', pos)

        if pos < 0:
            break

        marker_start = pos

        while pos < len(data) and data[pos] == 0xff:
            pos += 1

        if pos >= len(data):
            raise UnsafeImage('truncated JPEG scan marker')

        marker = data[pos]
        pos += 1

        if marker == 0x00:
            continue

        if 0xd0 <= marker <= 0xd7:
            continue

        if marker == 0xd9:
            if pos != len(data):
                raise UnsafeImage('trailing bytes after JPEG EOI')
            return

        # A further SOS, DHT, APP, COM or other marker could be
        # valid in a multi-scan JPEG, but that structure needs a
        # complete segment-aware parser before metadata removal.
        raise UnsafeImage(
            'unsupported marker in JPEG scan at byte '
            + str(marker_start)
        )

    raise UnsafeImage('JPEG EOI missing')


def jpeg(data):
    if not data.startswith(b'\xff\xd8'):
        raise UnsafeImage('not JPEG')

    position = 2
    output = bytearray(data[:2])
    removed = 0
    found_scan = False
    seen_exif = False
    icc_segments = []

    while position < len(data):
        start = position

        if data[position] != 0xff:
            raise UnsafeImage('invalid JPEG marker')

        while (
            position < len(data)
            and data[position] == 0xff
        ):
            position += 1

        if position >= len(data):
            raise UnsafeImage('truncated JPEG marker')

        marker = data[position]
        position += 1

        if (
            marker in (0, 1, 0xd8, 0xd9)
            or 0xd0 <= marker <= 0xd7
        ):
            raise UnsafeImage('unsupported marker ordering')

        if position + 2 > len(data):
            raise UnsafeImage('truncated JPEG segment')

        length = struct.unpack_from(
            '>H', data, position
        )[0]

        end = position + length

        if length < 2 or end > len(data):
            raise UnsafeImage('invalid JPEG segment length')

        payload = data[position + 2:end]

        if marker == 0xda:
            # Preserve entropy-coded image data verbatim.
            # Require an EOI marker at the end of the stream.
            validate_jpeg_scan(data, end)

            output.extend(data[start:])
            found_scan = True
            break

        keep = True
        replacement = None

        if (
            marker == 0xe1
            and payload.startswith(b'Exif\x00\x00')
        ):
            if seen_exif:
                raise UnsafeImage('duplicate EXIF')

            seen_exif = True
            orientation = orientation_from_exif(payload)

            if orientation is None:
                keep = False
            else:
                replacement = orientation_only_exif(
                    orientation
                )

        elif (
            marker == 0xe2
            and payload.startswith(b'ICC_PROFILE\x00')
        ):
            if len(payload) < 14:
                raise UnsafeImage('invalid JPEG ICC segment')

            icc_segments.append(
                (payload[12], payload[13])
            )

        elif (
            marker == 0xe0
            and payload.startswith(
                (b'JFIF\x00', b'JFXX\x00')
            )
        ):
            pass

        elif (
            marker == 0xee
            and payload.startswith(b'Adobe')
        ):
            pass

        elif 0xe0 <= marker <= 0xef or marker == 0xfe:
            keep = False

        if keep:
            if replacement is None:
                output.extend(data[start:end])
            else:
                output.extend(data[start:position])
                output.extend(
                    struct.pack(
                        '>H', len(replacement) + 2
                    )
                )
                output.extend(replacement)

                if replacement != payload:
                    removed += 1
        else:
            removed += 1

        position = end

    if not found_scan:
        raise UnsafeImage('JPEG scan missing')

    if icc_segments:
        count = icc_segments[0][1]

        if (
            count == 0
            or len(icc_segments) != count
            or sorted(icc_segments) != [
                (i, count)
                for i in range(1, count + 1)
            ]
        ):
            raise UnsafeImage(
                'incomplete or duplicate JPEG ICC profile'
            )

    return bytes(output), removed


def validate_webp_features(chunks, flags):
    """Reject inconsistent VP8X metadata, ICC and animation flags."""

    kinds = [kind for kind, _, _ in chunks]

    if flags is None:
        if any(
            kind in kinds
            for kind in (b'ICCP', b'EXIF', b'XMP ', b'ANIM', b'ANMF')
        ):
            raise UnsafeImage('extended WebP features need VP8X')
        return

    features = (
        (b'ICCP', 0x20),
        (b'EXIF', 0x08),
        (b'XMP ', 0x04),
    )

    for kind, bit in features:
        present = kind in kinds
        advertised = bool(flags & bit)

        if present != advertised:
            raise UnsafeImage(
                'WebP VP8X feature flag disagrees with '
                + kind.decode('ascii')
            )

    animated = b'ANIM' in kinds or b'ANMF' in kinds

    if bool(flags & 0x02) != animated:
        raise UnsafeImage('WebP animation flag mismatch')

    if animated:
        if b'ANIM' not in kinds or b'ANMF' not in kinds:
            raise UnsafeImage('incomplete WebP animation')

        if kinds.index(b'ANIM') > kinds.index(b'ANMF'):
            raise UnsafeImage('WebP frame precedes animation header')


def webp(data):
    if (
        len(data) < 20
        or data[:4] != b'RIFF'
        or data[8:12] != b'WEBP'
    ):
        raise UnsafeImage('not WebP')

    declared = struct.unpack_from('<I', data, 4)[0]

    if declared + 8 != len(data) or declared % 2:
        raise UnsafeImage('invalid RIFF length')

    position = 12
    chunks = []
    seen = set()
    flags = None
    removed = 0

    while position < len(data):
        if position + 8 > len(data):
            raise UnsafeImage('truncated WebP chunk')

        kind = data[position:position + 4]
        length = struct.unpack_from(
            '<I', data, position + 4
        )[0]

        end = (
            position + 8 + length
            + (length & 1)
        )

        if end > len(data):
            raise UnsafeImage('invalid WebP chunk size')

        payload = data[
            position + 8:position + 8 + length
        ]

        if (
            kind in (
                b'VP8X', b'ICCP', b'EXIF',
                b'XMP ', b'ANIM',
            )
            and kind in seen
        ):
            raise UnsafeImage('duplicate WebP chunk')

        seen.add(kind)

        if kind == b'VP8X':
            if (
                position != 12
                or length != 10
                or flags is not None
            ):
                raise UnsafeImage('invalid VP8X')

            flags = payload[0]

        chunks.append(
            (kind, payload, data[position:end])
        )

        position = end

    if not (
        b'VP8 ' in seen
        or b'VP8L' in seen
        or b'ANMF' in seen
    ):
        raise UnsafeImage('WebP image payload missing')

    if (
        seen & {
            b'EXIF', b'XMP ',
            b'ICCP', b'ANMF',
        }
        and flags is None
    ):
        raise UnsafeImage('VP8X header required')

    validate_webp_features(chunks, flags)

    for kind, payload, _ in chunks:
        if kind == b'EXIF':
            orientation = orientation_from_exif(
                payload
            )

            if orientation not in (None, 1):
                raise UnsafeImage(
                    'WebP EXIF orientation cannot '
                    'be removed safely'
                )

    output = []

    for kind, payload, original in chunks:
        if kind in (b'EXIF', b'XMP '):
            removed += 1
            continue

        if kind == b'VP8X':
            # Clear only XMP and EXIF feature bits.
            updated = (
                bytes([payload[0] & ~0x0c])
                + payload[1:]
            )

            original = (
                kind
                + struct.pack('<I', len(updated))
                + updated
            )

            if updated != payload:
                removed += 1

        if kind in (
            b'VP8 ', b'VP8L', b'VP8X',
            b'ALPH', b'ICCP', b'ANIM',
            b'ANMF',
        ):
            output.append(original)
        else:
            removed += 1

    body = b'WEBP' + b''.join(output)

    return (
        b'RIFF'
        + struct.pack('<I', len(body))
        + body,
        removed,
    )



def selective_jpeg_core(data):
    """Extract byte-identical JPEG picture and color structures."""
    if not data.startswith(b'\xff\xd8'):
        raise UnsafeImage('not JPEG')

    pos = 2
    kept = []

    while pos < len(data):
        start = pos

        if data[pos] != 255:
            raise UnsafeImage('bad JPEG segment boundary')

        while pos < len(data) and data[pos] == 255:
            pos += 1

        if pos >= len(data):
            raise UnsafeImage('truncated JPEG marker')

        marker = data[pos]
        pos += 1

        if (
            marker in (0, 1, 0xd8, 0xd9)
            or 0xd0 <= marker <= 0xd7
        ):
            raise UnsafeImage('unsupported JPEG marker ordering')

        if pos + 2 > len(data):
            raise UnsafeImage('truncated JPEG length')

        length = struct.unpack_from('>H', data, pos)[0]
        end = pos + length

        if length < 2 or end > len(data):
            raise UnsafeImage('invalid JPEG length')

        if marker == 0xda:
            validate_jpeg_scan(data, end)
            kept.append(data[start:])
            return tuple(kept)

        payload = data[pos + 2:end]

        if (
            marker == 0xe2
            and payload.startswith(b'ICC_PROFILE\x00')
        ):
            kept.append(data[start:end])

        elif (
            marker == 0xe0
            and payload.startswith((b'JFIF\x00', b'JFXX\x00'))
        ):
            kept.append(data[start:end])

        elif marker == 0xee and payload.startswith(b'Adobe'):
            kept.append(data[start:end])

        elif not (0xe0 <= marker <= 0xef or marker == 0xfe):
            kept.append(data[start:end])

        pos = end

    raise UnsafeImage('JPEG scan missing')



_TIFF_TYPE_SIZES = {
    1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1,
    7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8,
}

_AUXILIARY_PADDING_SIGNATURES = (
    b"\xff\xd8",
    b"Exif\x00\x00",
    b"MPF\x00",
    b"http://ns.adobe.com/xap/1.0/",
)


def _parse_exif_thumbnail_region(data):
    """Parse and validate EXIF IFD1 thumbnail pointers without relaxing boundaries."""
    from kim_jpeg_gainmap import locate, payload, scan

    _, segments = scan(data)

    segment = locate(
        data, segments, 0xe1, b'Exif\x00\x00'
    )

    if segment is None:
        return None

    tiff = payload(data, segment, b'Exif\x00\x00')

    if len(tiff) < 8:
        raise UnsafeImage("Truncated EXIF header")

    endian = {b"II": "<", b"MM": ">"}.get(tiff[:2])

    if endian is None:
        raise UnsafeImage("Invalid EXIF byte order")

    def unpack(fmt, offset):
        size = struct.calcsize(endian + fmt)

        if offset < 0 or offset + size > len(tiff):
            raise UnsafeImage("Invalid EXIF offset")

        return struct.unpack_from(endian + fmt, tiff, offset)

    magic, ifd0 = unpack("HI", 2)

    if magic != 42 or ifd0 < 8:
        raise UnsafeImage("Invalid EXIF TIFF header")

    def directory(offset):
        if offset < 8:
            raise UnsafeImage("Invalid EXIF directory pointer")

        count, = unpack("H", offset)
        end = offset + 2 + count * 12 + 4
        following, = unpack("I", end - 4)

        return count, end, following

    _, ifd0_end, ifd1 = directory(ifd0)

    if not ifd1:
        return None

    count, ifd1_end, following = directory(ifd1)

    if following or (ifd1 < ifd0_end and ifd1_end > ifd0):
        raise UnsafeImage("Ambiguous EXIF thumbnail directories")

    values = {}

    for index in range(count):
        pos = ifd1 + 2 + index * 12
        tag, kind, number = unpack("HHI", pos)

        if tag not in (0x0201, 0x0202):
            continue

        if tag in values or kind != 4 or number != 1:
            raise UnsafeImage("Ambiguous EXIF thumbnail pointer")

        values[tag], = unpack("I", pos + 8)

    if not values:
        return None

    if set(values) != {0x0201, 0x0202}:
        raise UnsafeImage("Incomplete EXIF thumbnail pointers")

    offset = values[0x0201]
    length = values[0x0202]
    end = offset + length

    if length < 4 or offset < 8 or end > len(tiff):
        raise UnsafeImage("Invalid EXIF thumbnail bounds")

    for start, stop in (
        (ifd0, ifd0_end),
        (ifd1, ifd1_end),
    ):
        if offset < stop and end > start:
            raise UnsafeImage("Thumbnail overlaps EXIF directory")

    thumbnail = tiff[offset:end]
    jpeg_end = scan(thumbnail)[0]

    return (
        tiff,
        endian,
        offset,
        length,
        ifd0,
        ifd0_end,
        ifd1,
        ifd1_end,
        jpeg_end,
    )


def _padding_is_unreferenced(tiff, endian, ifd0, ifd1, pad_start, pad_end):
    """Ensure no IFD0/IFD1/ExifIFD/GPSIFD entry references [pad_start, pad_end)."""
    def unpack(fmt, offset):
        size = struct.calcsize(endian + fmt)
        if offset < 0 or offset + size > len(tiff):
            return None
        return struct.unpack_from(endian + fmt, tiff, offset)

    queue = [ifd0, ifd1]
    visited = set()
    while queue:
        ifd_off = queue.pop(0)
        if not ifd_off or ifd_off in visited:
            continue
        visited.add(ifd_off)
        header = unpack("H", ifd_off)
        if header is None:
            return False
        count, = header
        dir_end = ifd_off + 2 + count * 12 + 4
        if dir_end > len(tiff):
            return False
        if ifd_off < pad_end and dir_end > pad_start:
            return False
        for index in range(count):
            pos = ifd_off + 2 + index * 12
            entry = unpack("HHI", pos)
            if entry is None:
                return False
            tag, kind, number = entry
            if tag in (0x0201, 0x0202) and ifd_off == ifd1:
                continue
            unit = _TIFF_TYPE_SIZES.get(kind)
            if unit is None:
                return False
            size = unit * number
            if tag in (0x8769, 0x8825) and kind == 4 and number == 1:
                sub = unpack("I", pos + 8)
                if sub is not None and sub[0]:
                    queue.append(sub[0])
                continue
            if size > 4:
                val = unpack("I", pos + 8)
                if val is None:
                    return False
                ref_start = val[0]
                ref_end = ref_start + size
                if ref_start < pad_end and ref_end > pad_start:
                    return False
    return True


def exif_jpeg_thumbnail(data):
    """Extract the JPEG addressed by a qualified EXIF IFD1."""
    parsed = _parse_exif_thumbnail_region(data)

    if parsed is None:
        return None

    tiff, _, offset, length, _, _, _, _, jpeg_end = parsed

    if jpeg_end != length:
        raise UnsafeImage("Invalid EXIF thumbnail JPEG boundary")

    return tiff[offset:offset + length]


def _exif_thumbnail_for_regeneration(data):
    """Locate an existing EXIF thumbnail for safe replacement on derivatives.

    Allows replacement of a camera-padded IFD1 thumbnail buffer (such as DJI
    AC006 fixed 12 KB buffers) only when a complete standalone JPEG precedes
    unreferenced trailing padding ending at the TIFF boundary.
    """
    parsed = _parse_exif_thumbnail_region(data)

    if parsed is None:
        return None

    tiff, endian, offset, length, ifd0, _, ifd1, _, jpeg_end = parsed
    thumbnail = tiff[offset:offset + length]

    if jpeg_end == length:
        return thumbnail

    pad_start = offset + jpeg_end
    pad_end = offset + length
    padding = tiff[pad_start:pad_end]

    if (
        jpeg_end < 4
        or pad_end != len(tiff)
        or thumbnail[:2] != b"\xff\xd8"
        or thumbnail[jpeg_end - 2:jpeg_end] != b"\xff\xd9"
        or any(sig in padding for sig in _AUXILIARY_PADDING_SIGNATURES)
        or not _padding_is_unreferenced(
            tiff, endian, ifd0, ifd1, pad_start, pad_end
        )
    ):
        raise UnsafeImage("Invalid EXIF thumbnail JPEG boundary")

    from kim_process import add_warning

    add_warning(
        "Replaced padded EXIF IFD1 thumbnail "
        f"({length - jpeg_end} trailing bytes after JPEG EOI)."
    )
    return thumbnail[:jpeg_end]


def regenerate_exif_jpeg_thumbnail(source_data, destination):
    """Regenerate an existing EXIF thumbnail from a private derivative."""

    import tempfile
    from pathlib import Path

    from kim_process import checkpoint, run_process
    from kim_jpeg_gainmap import protected_read

    original = _exif_thumbnail_for_regeneration(source_data)

    if original is None:
        return

    destination = Path(destination)

    checkpoint()

    with tempfile.TemporaryDirectory(
        prefix=".kimng-jpeg-thumbnail-",
        dir=destination.parent,
    ) as workspace:

        thumbnail = Path(workspace) / "thumbnail.jpg"

        result = run_process(
            [
                "magick",
                str(destination),
                "-thumbnail", "160x160",
                "-strip",
                "JPEG:" + str(thumbnail),
            ],
            timeout=60,
        )

        if result.returncode or not thumbnail.is_file():
            raise UnsafeImage(
                "Could not regenerate embedded JPEG thumbnail."
            )

        expected = thumbnail.read_bytes()

        from kim_jpeg_gainmap import scan

        if scan(expected)[0] != len(expected):
            raise UnsafeImage(
                "Regenerated JPEG thumbnail has invalid boundaries."
            )

        checkpoint()

        result = run_process(
            [
                "exiftool",
                "-overwrite_original",
                "-ThumbnailImage<=" + str(thumbnail),
                "-IFD1:Orientation#=1",
                str(destination),
            ],
            timeout=60,
        )

        diagnostic = result.stderr.decode(
            errors="replace"
        ).strip()

        if result.returncode or diagnostic:
            raise UnsafeImage(
                "Could not embed regenerated JPEG thumbnail: "
                + diagnostic
            )

        actual = exif_jpeg_thumbnail(
            protected_read(str(destination))
        )

        if actual != expected:
            raise UnsafeImage(
                "Embedded JPEG thumbnail differs from regenerated data."
            )

    checkpoint()


def verify_exif_jpeg_thumbnail(before, after, *, allow_dji_padded=False):
    if allow_dji_padded:
        orig_parsed = _parse_exif_thumbnail_region(before)
        upd_parsed = _parse_exif_thumbnail_region(after)
        if orig_parsed is None or upd_parsed is None:
            raise UnsafeImage("Cannot qualify EXIF thumbnail relocation")
        otiff, _, ooff, olen, _, _, _, _, _ = orig_parsed
        utiff, _, uoff, ulen, _, _, _, _, _ = upd_parsed
        if otiff[ooff:ooff + olen] != utiff[uoff:uoff + ulen]:
            raise UnsafeImage("Embedded EXIF JPEG thumbnail changed")
        return

    original = exif_jpeg_thumbnail(before)
    updated = exif_jpeg_thumbnail(after)

    if original is None or updated is None:
        raise UnsafeImage("Cannot qualify EXIF thumbnail relocation")

    if original != updated:
        raise UnsafeImage("Embedded EXIF JPEG thumbnail changed")


def verify_gopro_metadata_edit(before, after):
    """Compare both JPEG resources and proprietary container data."""
    from kim_jpeg_gainmap import inspect_gopro_thumbnail_mpf

    original = inspect_gopro_thumbnail_mpf(before)

    updated = inspect_gopro_thumbnail_mpf(
        after, require_exact_primary=True
    )

    for key in ("secondary", "app6", "index"):
        if original[key] != updated[key]:
            raise UnsafeImage(
                "GoPro container preservation failed: " + key
            )

    if selective_jpeg_core(
        before[:original["primary_end"]]
    ) != selective_jpeg_core(
        after[:updated["primary_end"]]
    ):
        raise UnsafeImage("Primary encoded JPEG content changed")

    verify_exif_jpeg_thumbnail(before, after)


def selective_webp_core(data):
    """Extract image, color and animation chunks without metadata."""
    if (
        len(data) < 20
        or data[:4] != b'RIFF'
        or data[8:12] != b'WEBP'
    ):
        raise UnsafeImage('not WebP')

    if struct.unpack_from('<I', data, 4)[0] + 8 != len(data):
        raise UnsafeImage('invalid RIFF length')

    pos = 12
    result = []
    chunks = []
    flags = None

    while pos < len(data):
        if pos + 8 > len(data):
            raise UnsafeImage('truncated WebP chunk')

        kind = data[pos:pos + 4]
        length = struct.unpack_from('<I', data, pos + 4)[0]
        end = pos + 8 + length + (length & 1)

        if end > len(data):
            raise UnsafeImage('invalid WebP chunk boundary')

        payload = data[pos + 8:pos + 8 + length]
        chunks.append((kind, payload, data[pos:end]))

        if kind == b'VP8X':
            if pos != 12 or length != 10 or flags is not None:
                raise UnsafeImage('invalid VP8X')

            flags = payload[0]
            result.append((
                kind,
                bytes([payload[0] & ~0x0c]) + payload[1:],
            ))

        elif kind not in (b'EXIF', b'XMP '):
            result.append((kind, data[pos:end]))

        pos = end

    validate_webp_features(chunks, flags)

    if not any(
        kind in (b'VP8 ', b'VP8L', b'ANMF')
        for kind, _, _ in chunks
    ):
        raise UnsafeImage('missing image payload')

    return tuple(result)


def verify_selective(before, after, format_name):
    """Refuse metadata edits that modify encoded presentation data."""
    if format_name == 'jpeg':
        original = selective_jpeg_core(before)
        updated = selective_jpeg_core(after)

    elif format_name == 'webp':
        original = selective_webp_core(before)
        updated = selective_webp_core(after)

    else:
        raise UnsafeImage('unsupported selective integrity format')

    if original != updated:
        raise UnsafeImage(
            'encoded image, color or animation data changed'
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        '--format',
        choices=('jpeg', 'webp'),
        required=True,
    )
    parser.add_argument(
        '--input', type=Path, required=True
    )
    parser.add_argument(
        '--output', type=Path
    )
    parser.add_argument('--verify-before', type=Path)

    args = parser.parse_args()
    created = False

    try:
        source = args.input.read_bytes()

        if args.verify_before is not None:
            verify_selective(
                args.verify_before.read_bytes(),
                source,
                args.format,
            )
            return 0

        if args.output is None:
            raise UnsafeImage('output path required')

        operation = (
            jpeg if args.format == 'jpeg'
            else webp
        )

        output, count = operation(source)

        verified, remaining = operation(output)

        if verified != output or remaining:
            raise UnsafeImage(
                'reconstructed output failed validation'
            )

        with args.output.open('xb') as stream:
            created = True
            stream.write(output)

        print(
            f'removed={count} '
            f'bytes={len(source)}->{len(output)}'
        )

        return 0

    except (OSError, UnsafeImage) as exc:
        if created:
            args.output.unlink(missing_ok=True)

        print(
            f'KIMng reconstruction refused: {exc}',
            file=sys.stderr,
        )
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
