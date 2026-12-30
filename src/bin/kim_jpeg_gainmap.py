"""Strict, coefficient-preserving Ultra HDR JPEG transformations.

Container layout qualified against libultrahdr reference output.
Unknown representations, auxiliary images and trailers fail closed.
"""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import hashlib
import math
import os
import re
import shutil
import struct
import tempfile
import xml.etree.ElementTree as ET

from kim_jpeg_lossless import (
    D4_JPEGTRAN_ARGS,
    SWAPS_DIMENSIONS,
    _parse_jpeg_header_bytes,
    is_perfect_mcu_alignment,
    _normalize_jpeg_metadata,
)
from kim_process import (
    checkpoint,
    open_inspection_fd,
    run_process,
)

MPF = b"MPF\0"
ISO = b"urn:iso:std:iso:ts:21496:-1\0"
XMP = b"http://ns.adobe.com/xap/1.0/\0"
ICC = b"ICC_PROFILE\0"
EXIF = b"Exif\0\0"
JFIF = b"JFIF\0"
EXTENDED_XMP = b"http://ns.adobe.com/xmp/extension/\0"

HDR = "{http://ns.adobe.com/hdr-gain-map/1.0/}"
ITEM = "{http://ns.google.com/photos/1.0/container/item/}"
CONTAINER = "{http://ns.google.com/photos/1.0/container/}"
GCAMERA = "{http://ns.google.com/photos/1.0/camera/}"
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
XMPMETA = "{adobe:ns:meta/}"

LIMIT = 128 * 1024 * 1024

INVERSE = {
    "identity": "identity",
    "rotate_90": "rotate_270",
    "rotate_180": "rotate_180",
    "rotate_270": "rotate_90",
    "flip_h": "flip_h",
    "flip_v": "flip_v",
    "transpose": "transpose",
    "transverse": "transverse",
}


class GainMapError(ValueError):
    pass


@dataclass(frozen=True)
class Segment:
    marker: int
    start: int
    payload: int
    end: int


def digest(data):
    return hashlib.sha256(data).hexdigest()


def identity(st):
    return (
        st.st_dev, st.st_ino, st.st_size,
        st.st_atime_ns, st.st_mtime_ns, st.st_ctime_ns,
    )


def protected_read(path):
    checkpoint()

    fd = open_inspection_fd(path)

    try:
        before = identity(os.fstat(fd))

        if before[2] > LIMIT:
            raise GainMapError(
                "JPEG exceeds the HDR inspection size limit."
            )

        chunks = []
        total = 0

        while True:
            checkpoint()

            chunk = os.read(fd, 1024 * 1024)

            if not chunk:
                break

            total += len(chunk)

            if total > LIMIT:
                raise GainMapError(
                    "JPEG exceeds the HDR inspection size limit."
                )

            chunks.append(chunk)

        if (
            identity(os.fstat(fd)) != before
            or identity(os.stat(path, follow_symlinks=False)) != before
            or total != before[2]
        ):
            raise GainMapError("JPEG source changed during inspection.")

        return b"".join(chunks)

    finally:
        os.close(fd)


def scan(data):
    """Walk JPEG markers, including stuffed entropy bytes and restarts."""

    if data[:2] != b"\xff\xd8":
        raise GainMapError("Missing JPEG SOI.")

    i = 2
    segments = []
    scans = 0
    entropy = False
    iterations = 0

    while i < len(data):
        iterations += 1

        if iterations % 4096 == 0:
            checkpoint()

        if entropy:
            i = data.find(b"\xff", i)

            if i < 0:
                break

        if data[i] != 255:
            raise GainMapError("Invalid JPEG marker boundary.")

        while i < len(data) and data[i] == 255:
            i += 1

        if i == len(data):
            break

        start = i - 1
        marker = data[i]
        i += 1

        if entropy and (
            marker == 0 or 0xd0 <= marker <= 0xd7
        ):
            continue

        entropy = False

        if marker == 0xd9:
            if not scans:
                raise GainMapError("JPEG has no image scan.")

            return i, segments

        if (
            marker < 0xc0
            or marker == 0xd8
            or 0xd0 <= marker <= 0xd7
        ):
            raise GainMapError("Unexpected JPEG marker.")

        if i + 2 > len(data):
            break

        size = int.from_bytes(data[i:i+2], "big")
        end = i + size

        if size < 2 or end > len(data):
            raise GainMapError("Invalid JPEG segment length.")

        segments.append(Segment(marker, start, i+2, end))

        if marker == 0xda:
            scans += 1
            entropy = True

        i = end

    raise GainMapError("Missing JPEG EOI.")


def locate(data, segments, marker, prefix, required=False):
    found = [
        s for s in segments
        if s.marker == marker
        and data.startswith(prefix, s.payload, s.end)
    ]

    if len(found) > 1 or (required and not found):
        raise GainMapError("Missing or duplicate JPEG metadata segment.")

    return found[0] if found else None


def payload(data, segment, prefix=b""):
    if segment is None:
        return None

    return data[segment.payload+len(prefix):segment.end]


def jpeg_primary_has_auxiliary_content(data, segments):
    """Inspect auxiliary references within the primary JPEG."""

    if (
        locate(data, segments, 0xe2, MPF) is not None
        or locate(data, segments, 0xe2, ISO) is not None
    ):
        return True

    xmp_seg = locate(data, segments, 0xe1, XMP)

    if xmp_seg is not None:
        pkt = payload(data, xmp_seg, XMP)

        if b"Container:Directory" in pkt or b"MicroVideo" in pkt:
            return True

    return False


def has_jpeg_auxiliary_content(source: str) -> bool:
    """Retain strict auxiliary-content policy for existing callers."""

    data = protected_read(source)
    end, segments = scan(data)

    return (
        end < len(data)
        or jpeg_primary_has_auxiliary_content(data, segments)
    )


def _is_minimal_gain_exif(segment_payload):
    """Return True iff payload is a minimal geometry-free EXIF segment (ExifVersion only)."""
    if not segment_payload.startswith(EXIF):
        return False
    b = segment_payload[len(EXIF):]
    order = {b"MM": ">", b"II": "<"}.get(b[:2])
    if order is None or len(b) < 26:
        return False
    magic, ifd0_off = struct.unpack_from(order + "HI", b, 2)
    if magic != 42 or ifd0_off < 8 or ifd0_off + 2 > len(b):
        return False
    count0 = struct.unpack_from(order + "H", b, ifd0_off)[0]
    if count0 != 1 or ifd0_off + 2 + 12 + 4 > len(b):
        return False
    tag0, kind0, val_count0, exif_ifd_off = struct.unpack_from(order + "HHII", b, ifd0_off + 2)
    next_ifd0 = struct.unpack_from(order + "I", b, ifd0_off + 14)[0]
    if tag0 != 0x8769 or kind0 != 4 or val_count0 != 1 or next_ifd0 != 0:
        return False
    if exif_ifd_off < 8 or exif_ifd_off + 2 + 12 + 4 > len(b):
        return False
    count1 = struct.unpack_from(order + "H", b, exif_ifd_off)[0]
    if count1 != 1:
        return False
    tag1, kind1, val_count1 = struct.unpack_from(order + "HHI", b, exif_ifd_off + 2)
    next_ifd1 = struct.unpack_from(order + "I", b, exif_ifd_off + 14)[0]
    return tag1 == 0x9000 and kind1 == 7 and val_count1 == 4 and next_ifd1 == 0


def _is_minimal_gain_mpf(segment_payload):
    """Return True iff payload is a 1-tag version-only MPF segment (no entries)."""
    if not segment_payload.startswith(MPF):
        return False
    b = segment_payload[len(MPF):]
    order = {b"MM": ">", b"II": "<"}.get(b[:2])
    if order is None or len(b) < 26:
        return False
    magic, ifd_offset = struct.unpack_from(order + "HI", b, 2)
    if magic != 42 or ifd_offset < 8 or ifd_offset + 2 > len(b):
        return False
    count = struct.unpack_from(order + "H", b, ifd_offset)[0]
    if count != 1 or ifd_offset + 2 + 12 + 4 > len(b):
        return False
    tag, kind, val_count = struct.unpack_from(order + "HHI", b, ifd_offset + 2)
    val_bytes = b[ifd_offset + 10:ifd_offset + 14]
    next_ifd = struct.unpack_from(order + "I", b, ifd_offset + 14)[0]
    return (
        tag == 0xb000
        and kind == 7
        and val_count == 4
        and val_bytes == b"0100"
        and next_ifd == 0
    )


def _mp_index_with_offset(
    data, segments, *, gopro_thumbnail=False,
    dji_thumbnail=False, descriptive_thumbnail=False,
):
    s = locate(data, segments, 0xe2, MPF, True)
    t = s.payload + len(MPF)
    b = data[t:s.end]

    order = {b"MM": ">", b"II": "<"}.get(b[:2])

    if order is None or len(b) < 82:
        raise GainMapError("Unsupported MPF index layout.")

    def unpack(fmt, offset):
        size = struct.calcsize(order + fmt)

        if offset < 0 or offset + size > len(b):
            raise GainMapError("Invalid MPF offset.")

        return struct.unpack_from(order + fmt, b, offset)

    magic, ifd_offset = unpack("HI", 2)
    if magic != 42 or ifd_offset < 8 or ifd_offset + 2 > len(b):
        raise GainMapError("Unsupported MPF header.")

    tag_count = unpack("H", ifd_offset)[0]
    if tag_count < 3 or tag_count > 16:
        raise GainMapError("Unsupported MPF header.")

    tags = {}

    for i in range(tag_count):
        pos = ifd_offset + 2 + 12 * i
        tag, kind, count = unpack("HHI", pos)

        if tag in tags:
            raise GainMapError("Duplicate MPF tag.")

        tags[tag] = (kind, count, pos + 8)

    next_ifd_pos = ifd_offset + 2 + 12 * tag_count
    required_tags = {0xb000, 0xb001, 0xb002}
    allowed_extra_tags = {0xb003, 0xb004}

    if (
        not required_tags.issubset(tags)
        or not set(tags).issubset(required_tags | allowed_extra_tags)
        or unpack("I", next_ifd_pos)[0] != 0
    ):
        raise GainMapError("Unsupported MPF tags.")

    kind, count, pos = tags[0xb000]

    if (kind, count, b[pos:pos+4]) != (7, 4, b"0100"):
        raise GainMapError("Unsupported MPF version.")

    kind, count, pos = tags[0xb001]

    if (kind, count, unpack("I", pos)[0]) != (4, 1, 2):
        raise GainMapError("Expected exactly two MP images.")

    kind, count, pos = tags[0xb002]
    entry_offset = unpack("I", pos)[0]

    if (kind, count) != (7, 32) or entry_offset + 32 > len(b):
        raise GainMapError("Unsupported MPF entry table.")

    a = unpack("IIIHH", entry_offset)
    g = unpack("IIIHH", entry_offset + 16)

    if descriptive_thumbnail:
        # Metadata-only qualification of a large-thumbnail MPF.
        if (
            a[0] != 0x80030000
            or a[2:] != (0, 2, 0)
            or g[0] != 0x40010002
            or g[3:] != (0, 0)
        ):
            raise GainMapError(
                "Unsupported descriptive MPF thumbnail attributes."
            )
    elif gopro_thumbnail or dji_thumbnail:
        dependencies = (
            (0, 0, 2) if dji_thumbnail else (0, 2, 0)
        )

        # This is a dependent large-thumbnail representation,
        # not an HDR gain map. Require the qualified attributes.
        if (
            a[0] != 0xa0030000
            or a[2:] != dependencies
            or g[0] != 0x40010001
            or g[3:] != (0, 0)
        ):
            raise GainMapError(
                "Unsupported dependent MPF thumbnail attributes."
            )
    elif (
        (a[0] & 0x00ffffff) != 0x030000
        or a[2] != 0 or a[3] != 0 or a[4] != 0
        or (g[0] & 0x00ffffff) not in (0x000000, 0x050000)
        or g[3] != 0 or g[4] != 0
    ):
        raise GainMapError("Unsupported auxiliary image attributes.")

    return s, t, order, a, g, entry_offset


def mp_index(data, segments):
    s, t, order, a, g, _ = _mp_index_with_offset(data, segments)
    return s, t, order, a, g



def inspect_gopro_thumbnail_mpf(data, *, require_exact_primary=False):
    """Qualify the observed GoPro dependent-thumbnail container.

    Never use this policy to qualify HDR transformations.
    """
    end, segments = scan(data)

    proprietary = [
        data[s.payload:s.end]
        for s in segments
        if s.marker == 0xe6
    ]

    if (
        len(proprietary) != 1
        or not proprietary[0].startswith(b'GoPro\x00DEVC')
    ):
        raise GainMapError(
            "Qualified GoPro APP6 payload is missing."
        )

    segment, base, order, primary, secondary, table = (
        _mp_index_with_offset(
            data, segments, gopro_thumbnail=True
        )
    )

    start = base + secondary[2]
    stop = start + secondary[1]

    if (
        start != end
        or secondary[1] <= 0
        or stop != len(data)
        or primary[1] <= 0
        or primary[1] > len(data)
    ):
        raise GainMapError(
            "GoPro MPF references disagree with JPEG boundaries."
        )

    appended = data[start:stop]

    if scan(appended)[0] != len(appended):
        raise GainMapError(
            "GoPro secondary JPEG length is invalid."
        )

    if require_exact_primary and primary[1] != end:
        raise GainMapError(
            "GoPro primary MPF length is not normalized."
        )

    # Compare the entire index, allowing only the primary size
    # and secondary relative offset to reflect validated geometry.
    normalized = bytearray(data[segment.payload:segment.end])

    entry = base + table - segment.payload

    struct.pack_into(order + "I", normalized, entry + 4, 0)
    struct.pack_into(order + "I", normalized, entry + 16 + 8, 0)

    return {
        "primary_end": end,
        "primary_length": primary[1],
        "secondary_offset": secondary[2],
        "secondary": appended,
        "index": bytes(normalized),
        "primary_length_position": base + table + 4,
        "byte_order": order,
        "app6": tuple(proprietary),
    }


def normalize_gopro_thumbnail_mpf(data):
    """Correct primary length in a private derivative only."""
    info = inspect_gopro_thumbnail_mpf(data)

    if info["primary_length"] == info["primary_end"]:
        return data

    updated = bytearray(data)

    struct.pack_into(
        info["byte_order"] + "I",
        updated,
        info["primary_length_position"],
        info["primary_end"],
    )

    result = bytes(updated)

    inspect_gopro_thumbnail_mpf(
        result, require_exact_primary=True
    )

    return result


def inspect_dependent_thumbnail_mpf(data, *, allow_rotated=False):
    """Inspect a qualified GoPro or DJI dependent-thumbnail container.

    This qualification is distinct from HDR gain-map processing.
    """
    end, segments = scan(data)

    camera_segments = [
        (s.marker, payload(data, s))
        for s in segments
        if s.marker in (0xe6, 0xe7, 0xe8)
    ]

    if (
        len(camera_segments) == 1
        and camera_segments[0][0] == 0xe6
        and camera_segments[0][1].startswith(b"GoPro\0DEVC")
    ):
        camera = "gopro"

    elif (
        len(camera_segments) == 2
        and {marker for marker, _ in camera_segments} == {0xe7, 0xe8}
        and all(
            packet.startswith(
                b"DJI-DBG\0" if marker == 0xe7 else b"PADDING\0"
            )
            for marker, packet in camera_segments
        )
    ):
        camera = "dji"

    else:
        raise GainMapError(
            "Unqualified dependent-thumbnail camera metadata."
        )

    # Only admit the application segment representations
    # observed in these camera families.
    exif_count = 0
    xmp_count = 0
    mpf_count = 0

    for segment in segments:
        marker = segment.marker

        if marker == 0xfe:
            raise GainMapError(
                "Unqualified JPEG comment in camera container."
            )

        if not 0xe0 <= marker <= 0xef:
            continue

        packet = payload(data, segment)

        if marker == 0xe1 and packet.startswith(EXIF):
            exif_count += 1

        elif (
            camera == "dji"
            and marker == 0xe1
            and packet.startswith(XMP)
        ):
            xmp_count += 1

            if any(
                value in packet
                for value in (
                    b"GainMap",
                    b"hdrgm:",
                    b"MotionPhoto",
                    b"MicroVideo",
                    b"Container:Directory",
                    b"DepthMap",
                    b"GDepth:",
                )
            ):
                raise GainMapError(
                    "Unqualified camera auxiliary XMP."
                )

        elif marker == 0xe2 and packet.startswith(MPF):
            mpf_count += 1

        elif (marker, packet) in camera_segments:
            continue

        else:
            raise GainMapError(
                "Unqualified application segment in camera container."
            )

    if (
        exif_count != 1
        or mpf_count != 1
        or xmp_count != (1 if camera == "dji" else 0)
    ):
        raise GainMapError(
            "Unexpected camera metadata segment inventory."
        )

    segment, base, order, primary, secondary, table = (
        _mp_index_with_offset(
            data,
            segments,
            gopro_thumbnail=camera == "gopro",
            dji_thumbnail=camera == "dji",
        )
    )

    if order != (">" if camera == "gopro" else "<"):
        raise GainMapError("Unexpected camera MPF byte order.")

    start = base + secondary[2]
    stop = start + secondary[1]

    if (
        not end <= start < stop
        or stop != len(data)
    ):
        raise GainMapError(
            "Dependent MPF references disagree with file boundaries."
        )

    appended = data[start:stop]
    secondary_end, secondary_segments = scan(appended)

    if any(
        0xe0 <= item.marker <= 0xef or item.marker == 0xfe
        for item in secondary_segments
    ):
        raise GainMapError(
            "Unqualified secondary JPEG metadata."
        )

    secondary_jpeg = appended[:secondary_end]

    if camera == "gopro":
        if (
            start != end
            or secondary_end != len(appended)
            or primary[1] not in (end, end + 40263)
            or primary[1] > len(data)
        ):
            raise GainMapError(
                "Unqualified GoPro JPEG boundaries."
            )

    else:
        if (
            start % 4096
            or secondary[1] % 4096
            or not 0 <= start - end <= 4097
            or not 0 <= len(appended) - secondary_end < 4096
            or primary[1] not in (end, start - 2)
            or any(data[end:start])
            or any(appended[secondary_end:])
        ):
            raise GainMapError(
                "Unqualified DJI JPEG alignment or padding."
            )

    primary_header = header(data[:end])
    secondary_header = header(secondary_jpeg)

    if not primary_header or not secondary_header:
        raise GainMapError(
            "Cannot determine dependent-thumbnail dimensions."
        )

    expected_secondary = (
        (960, 840)
        if camera == "gopro"
        else (1280, 720)
    )
    allowed_secondary = (
        {expected_secondary, (expected_secondary[1], expected_secondary[0])}
        if allow_rotated
        else {expected_secondary}
    )

    actual_secondary = (
        secondary_header.width,
        secondary_header.height,
    )

    if actual_secondary not in allowed_secondary:
        raise GainMapError(
            "Unqualified dependent-thumbnail geometry."
        )

    # Freeze the complete MPF packet apart from the three
    # fields that necessarily change during reconstruction.
    index = bytearray(payload(data, segment))
    relative = base + table - segment.payload

    for offset in (4, 20, 24):
        struct.pack_into(
            order + "I", index, relative + offset, 0
        )

    return {
        "camera": camera,
        "primary_end": end,
        "primary_dimensions": (
            primary_header.width,
            primary_header.height,
        ),
        "secondary_dimensions": actual_secondary,
        "secondary": secondary_jpeg,
        "proprietary": tuple(camera_segments),
        "index": bytes(index),
        "mpf_packet": payload(data, segment),
        "entry_table_relative": relative,
        "byte_order": order,
        "secondary_start": start,
        "primary_length": primary[1],
        "secondary_length": secondary[1],
    }


def dependent_thumbnail_resize_exif(packet, old_dimensions, new_dimensions):
    """Update qualified EXIF image geometry without relocating TIFF data."""

    if not packet.startswith(EXIF):
        raise GainMapError("Missing camera EXIF packet.")

    data = bytearray(packet[len(EXIF):])

    order = {b"II": "<", b"MM": ">"}.get(bytes(data[:2]))

    if order is None:
        raise GainMapError("Invalid camera EXIF byte order.")

    def unpack(fmt, offset):
        size = struct.calcsize(order + fmt)

        if offset < 0 or offset + size > len(data):
            raise GainMapError("Invalid camera EXIF offset.")

        return struct.unpack_from(order + fmt, data, offset)

    magic, ifd0 = unpack("HI", 2)

    if magic != 42 or ifd0 < 8:
        raise GainMapError("Invalid camera EXIF header.")

    def entries(offset):
        if offset < 8:
            raise GainMapError("Invalid camera EXIF directory.")

        count, = unpack("H", offset)

        end = offset + 2 + count * 12 + 4

        if end > len(data):
            raise GainMapError("Truncated camera EXIF directory.")

        found = {}

        for index in range(count):
            position = offset + 2 + index * 12

            tag, kind, length = unpack("HHI", position)

            if tag in found:
                raise GainMapError("Duplicate camera EXIF tag.")

            found[tag] = (kind, length, position + 8)

        return found

    primary = entries(ifd0)

    def integer(entry):
        kind, count, offset = entry

        if count != 1 or kind not in (3, 4):
            raise GainMapError("Unqualified camera EXIF integer.")

        fmt = "H" if kind == 3 else "I"

        return unpack(fmt, offset)[0], fmt, offset

    if 0x0112 not in primary:
        raise GainMapError("Camera EXIF orientation is unavailable.")

    orientation, _, _ = integer(primary[0x0112])

    if orientation != 1:
        raise GainMapError(
            "Dependent-thumbnail Resize requires normal EXIF orientation."
        )

    if 0x8769 not in primary:
        raise GainMapError("Camera ExifIFD pointer is missing.")

    exif_offset, _, _ = integer(primary[0x8769])

    exif = entries(exif_offset)

    def update(directory, tag, old, new, *, required=False):
        if tag not in directory:
            if required:
                raise GainMapError(
                    "Required camera EXIF image dimension is missing."
                )
            return

        value, fmt, position = integer(directory[tag])

        if value != old:
            raise GainMapError(
                "Camera EXIF dimension disagrees with primary JPEG."
            )

        maximum = 65535 if fmt == "H" else 4294967295

        if not 0 < new <= maximum:
            raise GainMapError("Camera EXIF dimension exceeds field capacity.")

        struct.pack_into(order + fmt, data, position, new)

    old_w, old_h = old_dimensions
    new_w, new_h = new_dimensions

    update(primary, 0x0100, old_w, new_w)
    update(primary, 0x0101, old_h, new_h)

    update(exif, 0xa002, old_w, new_w, required=True)
    update(exif, 0xa003, old_h, new_h, required=True)

    return EXIF + bytes(data)


def require_proportional_thumbnail_resize(old_dimensions, new_dimensions):
    """Allow proportional geometry with at most normal pixel rounding."""

    old_w, old_h = old_dimensions
    new_w, new_h = new_dimensions

    if min(old_w, old_h, new_w, new_h) <= 0:
        raise GainMapError("Invalid dependent-thumbnail Resize geometry.")

    # Permit ordinary integer rounding of the shorter axis.
    discrepancy = abs(new_w * old_h - new_h * old_w)

    if discrepancy > max(old_w, old_h):
        raise GainMapError(
            "Dependent-thumbnail Resize must retain the original aspect ratio."
        )


def strip_generated_dependent_jfif(original, transformed):
    """Remove only a generated plain JFIF header from a marker-free secondary."""
    def application_segments(data):
        _, segments = scan(data)
        return [s for s in segments if 0xe0 <= s.marker <= 0xef or s.marker == 0xfe]

    if application_segments(original):
        raise GainMapError("Original dependent JPEG contains unqualified metadata.")

    added = application_segments(transformed)
    if not added:
        return transformed
    if len(added) != 1 or added[0].marker != 0xe0:
        raise GainMapError("Transformed dependent JPEG contains unqualified metadata.")

    segment = added[0]
    packet = payload(transformed, segment)
    if (
        len(packet) != 14 or packet[:5] != b"JFIF\0"
        or packet[5:7] not in (b"\x01\x00", b"\x01\x01", b"\x01\x02")
        or packet[7] > 2 or packet[12:14] != b"\0\0"
    ):
        raise GainMapError("Transformed dependent JPEG has an unqualified APP0 header.")
    return transformed[:segment.start] + transformed[segment.end:]


def rebuild_dependent_thumbnail_mpf(
    source_data, encoded_primary, *, observed=None,
    proportional_resize=False, rotated_secondary=None,
    swap_dimensions=True,
):
    """Reassemble a qualified dependent-thumbnail JPEG derivative.

    Retain the original application packets and dependent JPEG (or the
    exact transformed dependent JPEG when rotated_secondary is given).
    Only the primary image encoding and MPF size/offset fields change.
    """
    if observed is None:
        observed = inspect_dependent_thumbnail_mpf(source_data)

    if proportional_resize and rotated_secondary is not None:
        raise GainMapError(
            "Cannot combine proportional Resize with transformed dependent thumbnail."
        )

    source_end, source_segments = scan(source_data)
    encoded_end, encoded_segments = scan(encoded_primary)

    if encoded_end != len(encoded_primary):
        raise GainMapError(
            "Encoded primary contains unexpected trailing data."
        )

    encoded_header = header(encoded_primary)

    dimensions = (
        encoded_header.width,
        encoded_header.height,
    )

    update_exif = proportional_resize or (rotated_secondary is not None and swap_dimensions)

    if rotated_secondary is not None:
        expected_primary = (
            (observed["primary_dimensions"][1], observed["primary_dimensions"][0])
            if swap_dimensions
            else observed["primary_dimensions"]
        )
        if dimensions != expected_primary:
            raise GainMapError(
                "Transformed dependent-thumbnail primary geometry does not match operation."
            )
        sec_header = header(rotated_secondary)
        expected_sec = (
            (observed["secondary_dimensions"][1], observed["secondary_dimensions"][0])
            if swap_dimensions
            else observed["secondary_dimensions"]
        )
        if sec_header is None or (sec_header.width, sec_header.height) != expected_sec:
            raise GainMapError(
                "Transformed dependent-thumbnail geometry does not match operation."
            )
    elif proportional_resize:
        require_proportional_thumbnail_resize(
            observed["primary_dimensions"],
            dimensions,
        )
    elif dimensions != observed["primary_dimensions"]:
        raise GainMapError(
            "Dependent-thumbnail reconstruction requires unchanged geometry."
        )

    # Remove encoder-generated application segments. Restore
    # the exact original metadata packets instead.
    clean = encoded_primary

    for segment in reversed(encoded_segments):
        if 0xe0 <= segment.marker <= 0xef or segment.marker == 0xfe:
            clean = clean[:segment.start] + clean[segment.end:]

    original_apps = []

    for segment in source_segments:
        if not 0xe0 <= segment.marker <= 0xef:
            continue

        packet = payload(source_data, segment)

        if (
            update_exif
            and segment.marker == 0xe1
            and packet.startswith(EXIF)
        ):
            packet = dependent_thumbnail_resize_exif(
                packet,
                observed["primary_dimensions"],
                dimensions,
            )

            original_apps.append(
                bytes((255, segment.marker))
                + (len(packet) + 2).to_bytes(2, "big")
                + packet
            )

        else:
            original_apps.append(
                source_data[segment.start:segment.end]
            )

    original_apps = b"".join(original_apps)

    primary = clean[:2] + original_apps + clean[2:]

    end, segments = scan(primary)

    if end != len(primary):
        raise GainMapError(
            "Reconstructed primary JPEG is invalid."
        )

    camera = observed["camera"]

    segment, base, order, _, _, table = (
        _mp_index_with_offset(
            primary,
            segments,
            gopro_thumbnail=camera == "gopro",
            dji_thumbnail=camera == "dji",
        )
    )

    secondary = (
        rotated_secondary
        if rotated_secondary is not None
        else observed["secondary"]
    )

    if camera == "dji":
        # Match the observed camera convention: align the
        # second SOI, leave two bytes outside the declared
        # primary size, and align the secondary allocation.
        start = ((end + 2 + 4095) // 4096) * 4096
        primary_length = start - 2

        secondary_length = (
            (len(secondary) + 4095) // 4096
        ) * 4096

    else:
        start = end
        primary_length = end
        secondary_length = len(secondary)

    updated = bytearray(primary)

    for offset, value in (
        (4, primary_length),
        (20, secondary_length),
        (24, start - base),
    ):
        struct.pack_into(
            order + "I",
            updated,
            base + table + offset,
            value,
        )

    result = (
        bytes(updated)
        + b"\0" * (start - end)
        + secondary
        + b"\0" * (secondary_length - len(secondary))
    )

    verify_dependent_thumbnail_mpf(
        source_data,
        result,
        original=observed,
        resized_dimensions=dimensions if proportional_resize else None,
        rotated_secondary=rotated_secondary,
        swap_dimensions=swap_dimensions,
    )

    return result


def verify_dependent_thumbnail_mpf(
    source_data, result, *, original=None,
    resized_dimensions=None, rotated_secondary=None,
    swap_dimensions=True,
):
    """Verify complete camera container preservation."""

    if original is None:
        original = inspect_dependent_thumbnail_mpf(source_data)

    swaps_rotated = rotated_secondary is not None and swap_dimensions
    actual = inspect_dependent_thumbnail_mpf(
        result, allow_rotated=(rotated_secondary is not None)
    )

    expected_dimensions = original["primary_dimensions"]
    update_exif = resized_dimensions is not None or swaps_rotated

    if rotated_secondary is not None:
        expected_dimensions = (
            (original["primary_dimensions"][1], original["primary_dimensions"][0])
            if swap_dimensions
            else original["primary_dimensions"]
        )
        expected_secondary_dims = (
            (original["secondary_dimensions"][1], original["secondary_dimensions"][0])
            if swap_dimensions
            else original["secondary_dimensions"]
        )
        if actual["secondary_dimensions"] != expected_secondary_dims:
            raise GainMapError(
                "Dependent-thumbnail transformed secondary geometry differs from review."
            )
        if actual["secondary"] != rotated_secondary:
            raise GainMapError(
                "Dependent-thumbnail transformed secondary payload differs."
            )
    elif resized_dimensions is not None:
        expected_dimensions = tuple(resized_dimensions)

        require_proportional_thumbnail_resize(
            original["primary_dimensions"],
            expected_dimensions,
        )

    if actual["primary_dimensions"] != expected_dimensions:
        raise GainMapError(
            "Dependent-thumbnail primary geometry differs from review."
        )

    checked_fields = (
        ("camera", "proprietary", "index")
        if rotated_secondary is not None
        else ("camera", "secondary_dimensions", "secondary", "proprietary", "index")
    )
    for field in checked_fields:
        if actual[field] != original[field]:
            raise GainMapError(
                "Dependent-thumbnail preservation failed: " + field
            )

    def application_packets(data):
        _, segments = scan(data)

        return [
            (segment.marker, payload(data, segment))
            for segment in segments
            if 0xe0 <= segment.marker <= 0xef
            and not (
                segment.marker == 0xe2
                and payload(data, segment).startswith(MPF)
            )
        ]

    expected_packets = application_packets(source_data)

    if update_exif:
        expected_packets = [
            (
                marker,
                dependent_thumbnail_resize_exif(
                    packet,
                    original["primary_dimensions"],
                    expected_dimensions,
                )
                if marker == 0xe1 and packet.startswith(EXIF)
                else packet,
            )
            for marker, packet in expected_packets
        ]

    if expected_packets != application_packets(result):
        raise GainMapError(
            "Complete camera application metadata was not preserved."
        )

    if actual["camera"] == "gopro":
        if actual["primary_length"] != actual["primary_end"]:
            raise GainMapError(
                "GoPro primary MPF length is not normalized."
            )

    elif actual["camera"] == "dji":
        if actual["primary_length"] != actual["secondary_start"] - 2:
            raise GainMapError(
                "DJI primary MPF allocation is invalid."
            )


def _validate_motion_video(video):
    """Validate bounded top-level ISO BMFF boxes without decoding video."""

    if not video:
        return

    if len(video) < 24:
        raise GainMapError("Motion Photo video is truncated.")

    offset = 0
    seen = []

    while offset < len(video):
        checkpoint()

        if len(video) - offset < 8:
            raise GainMapError("Truncated MP4 box header.")

        size = int.from_bytes(video[offset:offset+4], "big")
        kind = video[offset+4:offset+8]
        header_size = 8

        if size == 1:
            if len(video) - offset < 16:
                raise GainMapError("Truncated extended MP4 box.")
            size = int.from_bytes(
                video[offset+8:offset+16], "big"
            )
            header_size = 16
        elif size == 0:
            size = len(video) - offset

        if size < header_size or size > len(video) - offset:
            raise GainMapError("Invalid Motion Photo MP4 box length.")

        seen.append(kind)
        offset += size

    if (
        not seen
        or seen[0] != b"ftyp"
        or b"moov" not in seen
        or b"mdat" not in seen
    ):
        raise GainMapError(
            "Motion Photo has an incomplete MP4 container."
        )


@dataclass(frozen=True)
class ContainerItemSpec:
    semantic: str
    mime: str
    length: int | None
    padding: int


@dataclass(frozen=True)
class ContainerLayout:
    container_type: str  # ultrahdr, ultrahdr_motion, samsung_sef_hdr, motion_photo, microvideo
    primary: bytes
    gain: bytes | None
    video: bytes
    sef_suffix: bytes
    order: tuple[str, ...]
    primary_padding: bytes
    between_padding: bytes
    trailing_padding: bytes
    microvideo_offset: int | None = None


def _item_field(item, name):
    """Read a Container:Item field from either XML attribute or child element."""
    key = ITEM + name
    if key in item.attrib:
        return item.attrib[key]
    child = item.find(key)
    if child is not None and child.text is not None:
        return child.text.strip()
    return None


def _gcamera_field(root, name):
    """Read a GCamera property from either attribute or child element."""
    key = GCAMERA + name
    values = []
    for node in root.iter():
        if key in node.attrib:
            values.append(node.attrib[key].strip())
        if node.tag == key and node.text is not None:
            values.append(node.text.strip())
    if len(values) > 1:
        raise GainMapError(f"Ambiguous GCamera:{name} metadata.")
    return values[0] if values else None


def parse_container_directory(packet):
    """Parse Google Container:Directory items, or return None if absent."""
    root = xml_root(packet)
    directories = list(root.iter(CONTAINER + "Directory"))
    if not directories:
        return None
    if len(directories) > 1:
        raise GainMapError("Ambiguous HDR or Motion Photo XMP directory.")
    sequences = list(directories[0].iter(RDF + "Seq"))
    if len(sequences) != 1:
        raise GainMapError("Unsupported XMP container directory structure.")
    items = list(sequences[0].iter(CONTAINER + "Item"))
    if not items:
        raise GainMapError("Empty XMP container directory.")

    parsed = []
    for item in items:
        semantic = _item_field(item, "Semantic")
        mime = _item_field(item, "Mime")
        length_raw = _item_field(item, "Length")
        padding_raw = _item_field(item, "Padding")

        if not semantic or not mime:
            raise GainMapError("Unsupported HDR XMP item semantics.")

        if length_raw is None:
            length = None
        else:
            if not re.fullmatch(r"\d+", length_raw):
                raise GainMapError("Invalid XMP item length.")
            length = int(length_raw)

        if padding_raw is None:
            padding = 0
        else:
            if not re.fullmatch(r"\d+", padding_raw):
                raise GainMapError("Invalid XMP item padding.")
            padding = int(padding_raw)

        parsed.append(ContainerItemSpec(semantic, mime, length, padding))

    return tuple(parsed)


def parse_microvideo_xmp(packet):
    """Return legacy MicroVideo offset (int) if present and valid, else None."""
    root = xml_root(packet)
    flag = _gcamera_field(root, "MicroVideo")
    offset_raw = _gcamera_field(root, "MicroVideoOffset")
    if flag is None and offset_raw is None:
        return None
    if flag != "1" or offset_raw is None or not re.fullmatch(r"\d+", offset_raw):
        raise GainMapError("Invalid legacy MicroVideo metadata.")
    offset = int(offset_raw)
    if offset <= 0:
        raise GainMapError("Invalid legacy MicroVideo offset.")
    return offset


def split_components_full(data):
    """Parse and validate primary JPEG, optional gain map, optional video, and optional SEF."""
    end, segments = scan(data)

    # 1. Samsung SEF HDR container: primary JPEG + gain-map JPEG + SEF trailer
    if end < len(data) and data.endswith(b"SEFT"):
        from kim_samsung_sef import SEFError, split_samsung_hdr
        try:
            parts = split_samsung_hdr(data, primary_end=end, scan_jpeg=scan)
        except SEFError as exc:
            raise GainMapError(f"Unsupported Samsung SEF container: {exc}") from exc

        _, t, _, primary_entry, gain_entry, _ = _mp_index_with_offset(parts.primary, segments)
        if (
            primary_entry[1] <= 0
            or primary_entry[1] > len(parts.primary)
            or gain_entry[1] != len(parts.gain_map)
            or t + gain_entry[2] != len(parts.primary)
        ):
            raise GainMapError("Samsung SEF MPF references disagree with JPEG boundaries.")

        return ContainerLayout(
            container_type="samsung_sef_hdr",
            primary=parts.primary,
            gain=parts.gain_map,
            video=b"",
            sef_suffix=parts.sef_suffix,
            order=("Primary", "GainMap"),
            primary_padding=b"",
            between_padding=b"",
            trailing_padding=b"",
        )

    mpf_seg = locate(data, segments, 0xe2, MPF)
    xmp_seg = locate(data, segments, 0xe1, XMP)
    xmp_pkt = payload(data, xmp_seg, XMP) if xmp_seg else None
    dir_items = parse_container_directory(xmp_pkt) if xmp_pkt else None

    # 2. MPF-associated HDR gain map (with optional Motion Photo in standard or alternative order)
    if mpf_seg is not None:
        _, t, _, primary_entry, gain_entry, _ = _mp_index_with_offset(data, segments)
        gain_start = t + gain_entry[2]
        gain_length = gain_entry[1]
        gain_end = gain_start + gain_length

        if (
            primary_entry[1] <= 0
            or primary_entry[1] > end
            or gain_length <= 0
            or gain_start < end
            or gain_end > len(data)
        ):
            raise GainMapError("MPF references disagree with JPEG boundaries.")

        base = data[:end]
        gain = data[gain_start:gain_end]

        if scan(gain)[0] != len(gain):
            raise GainMapError("MPF gain-map length does not match JPEG boundaries.")

        # Standard or padded order: Primary [+ pad] + GainMap [+ pad] [+ MotionPhoto [+ pad]]
        # Alternative order: Primary [+ pad] + MotionPhoto [+ pad] + GainMap [+ pad]
        if dir_items is not None:
            semantics = tuple(item.semantic for item in dir_items)
            if semantics == ("Primary", "MotionPhoto", "GainMap"):
                p_pad = dir_items[0].padding
                m_len = dir_items[1].length or 0
                m_pad = dir_items[1].padding
                g_len = dir_items[2].length or 0
                g_pad = dir_items[2].padding

                if (
                    dir_items[0].mime != "image/jpeg"
                    or dir_items[1].mime != "video/mp4"
                    or dir_items[2].mime != "image/jpeg"
                    or dir_items[0].length not in (None, 0)
                    or m_len <= 0
                    or g_len != gain_length
                ):
                    raise GainMapError("Unsupported HDR XMP item semantics.")

                m_start = end + p_pad
                m_end = m_start + m_len
                expected_gain_start = m_end + m_pad
                if expected_gain_start != gain_start or gain_end + g_pad != len(data):
                    raise GainMapError("HDR Motion Photo component offsets disagree with container directory.")

                video = data[m_start:m_end]
                _validate_motion_video(video)
                return ContainerLayout(
                    container_type="ultrahdr_motion",
                    primary=base,
                    gain=gain,
                    video=video,
                    sef_suffix=b"",
                    order=("Primary", "MotionPhoto", "GainMap"),
                    primary_padding=data[end:m_start],
                    between_padding=data[m_end:gain_start],
                    trailing_padding=data[gain_end:],
                )

            if semantics == ("Primary", "GainMap", "MotionPhoto"):
                p_pad = dir_items[0].padding
                g_len = dir_items[1].length or 0
                g_pad = dir_items[1].padding
                m_len = dir_items[2].length or 0
                m_pad = dir_items[2].padding

                if (
                    dir_items[0].mime != "image/jpeg"
                    or dir_items[1].mime != "image/jpeg"
                    or dir_items[2].mime != "video/mp4"
                    or dir_items[0].length not in (None, 0)
                    or g_len != gain_length
                    or m_len <= 0
                ):
                    raise GainMapError("Unsupported HDR XMP item semantics.")

                if end + p_pad != gain_start:
                    raise GainMapError("Primary padding disagrees with MPF gain-map offset.")
                m_start = gain_end + g_pad
                m_end = m_start + m_len
                if m_end + m_pad != len(data):
                    raise GainMapError("Motion Photo XMP video length disagrees with file boundary.")

                video = data[m_start:m_end]
                _validate_motion_video(video)
                return ContainerLayout(
                    container_type="ultrahdr_motion",
                    primary=base,
                    gain=gain,
                    video=video,
                    sef_suffix=b"",
                    order=("Primary", "GainMap", "MotionPhoto"),
                    primary_padding=data[end:gain_start],
                    between_padding=data[gain_end:m_start],
                    trailing_padding=data[m_end:],
                )

            if semantics == ("Primary", "GainMap"):
                p_pad = dir_items[0].padding
                g_len = dir_items[1].length or 0
                g_pad = dir_items[1].padding
                if (
                    dir_items[0].mime != "image/jpeg"
                    or dir_items[1].mime != "image/jpeg"
                    or dir_items[0].length not in (None, 0)
                    or g_len != gain_length
                ):
                    raise GainMapError("Unsupported HDR XMP item semantics.")
                if end + p_pad != gain_start or gain_end + g_pad != len(data):
                    raise GainMapError("HDR XMP padding disagrees with container boundaries.")
                return ContainerLayout(
                    container_type="ultrahdr",
                    primary=base,
                    gain=gain,
                    video=b"",
                    sef_suffix=b"",
                    order=("Primary", "GainMap"),
                    primary_padding=data[end:gain_start],
                    between_padding=b"",
                    trailing_padding=data[gain_end:],
                )

            raise GainMapError("Unsupported HDR auxiliary item count or semantics.")

        # No XMP Container:Directory (e.g. ISO 21496-1-only)
        if gain_start != end:
            raise GainMapError("MPF references disagree with JPEG boundaries.")
        video = data[gain_end:]
        _validate_motion_video(video)
        return ContainerLayout(
            container_type="ultrahdr_motion" if video else "ultrahdr",
            primary=base,
            gain=gain,
            video=video,
            sef_suffix=b"",
            order=("Primary", "GainMap", "MotionPhoto") if video else ("Primary", "GainMap"),
            primary_padding=b"",
            between_padding=b"",
            trailing_padding=b"",
        )

    # 3. Motion Photo without HDR gain map: Modern Container:Directory
    if dir_items is not None:
        semantics = tuple(item.semantic for item in dir_items)
        if semantics == ("Primary", "MotionPhoto"):
            p_pad = dir_items[0].padding
            m_len = dir_items[1].length or 0
            m_pad = dir_items[1].padding
            if (
                dir_items[0].mime != "image/jpeg"
                or dir_items[1].mime != "video/mp4"
                or dir_items[0].length not in (None, 0)
                or m_len <= 0
            ):
                raise GainMapError("Unsupported Motion Photo XMP item semantics.")
            m_start = end + p_pad
            m_end = m_start + m_len
            if m_end + m_pad != len(data):
                raise GainMapError("Motion Photo video length disagrees with file boundary.")
            video = data[m_start:m_end]
            _validate_motion_video(video)
            return ContainerLayout(
                container_type="motion_photo",
                primary=data[:end],
                gain=None,
                video=video,
                sef_suffix=b"",
                order=("Primary", "MotionPhoto"),
                primary_padding=data[end:m_start],
                between_padding=b"",
                trailing_padding=data[m_end:],
            )
        raise GainMapError("Unsupported auxiliary XMP container directory.")

    # 4. Legacy MicroVideo Motion Photo (GCamera:MicroVideo=1 + GCamera:MicroVideoOffset)
    if xmp_pkt is not None:
        mv_offset = parse_microvideo_xmp(xmp_pkt)
        if mv_offset is not None:
            m_start = len(data) - mv_offset
            if m_start < end or m_start >= len(data):
                raise GainMapError("Legacy MicroVideo offset disagrees with JPEG boundary.")
            video = data[m_start:]
            _validate_motion_video(video)
            return ContainerLayout(
                container_type="microvideo",
                primary=data[:end],
                gain=None,
                video=video,
                sef_suffix=b"",
                order=("Primary", "MicroVideo"),
                primary_padding=data[end:m_start],
                between_padding=b"",
                trailing_padding=b"",
                microvideo_offset=mv_offset,
            )

    raise GainMapError("Unsupported or unrecognized auxiliary JPEG container.")


def split_components(data):
    """Return the primary JPEG, HDR gain map and optional MP4."""
    layout = split_components_full(data)
    if layout.gain is None:
        raise GainMapError("Missing HDR gain map.")
    return layout.primary, layout.gain, layout.video


def split(data):
    base, gain, _ = split_components(data)
    return base, gain


def motion_video(data):
    return split_components_full(data).video



def xml_root(packet):
    if (
        not packet
        or b"<!" in packet
        or b"\0" in packet
    ):
        raise GainMapError("Unsupported HDR XMP syntax.")

    try:
        return ET.fromstring(packet)
    except ET.ParseError as exc:
        raise GainMapError("Malformed HDR XMP.") from exc


def descriptions(root):
    if root.tag != XMPMETA + "xmpmeta":
        raise GainMapError("Unsupported XMP envelope.")

    entries = list(root.iter(RDF + "Description"))

    if len(entries) != 1:
        raise GainMapError("Ambiguous HDR XMP description.")

    return entries[0]



def extended_xmp_guid(packet):
    """Read Adobe's XMP extension ID by XML namespace."""

    note = "{http://ns.adobe.com/xmp/note/}HasExtendedXMP"
    root = xml_root(packet)
    candidates = []

    for node in root.iter():
        if note in node.attrib:
            candidates.append(node.attrib[note].strip())

        if node.tag == note:
            candidates.append((node.text or "").strip())

    if len(candidates) != 1:
        raise GainMapError(
            "Missing or ambiguous Extended XMP identifier."
        )

    value = candidates[0]

    if not re.fullmatch(r"[0-9A-Fa-f]{32}", value):
        raise GainMapError(
            "Invalid Extended XMP identifier."
        )

    return value.upper().encode("ascii")


def directory(data, segments, gain_length, motion_length=0):
    s = locate(data, segments, 0xe1, XMP)

    if s is None:
        return None

    packet = payload(data, s, XMP)
    items = parse_container_directory(packet)
    if items is None:
        return None

    if gain_length > 0 and motion_length > 0:
        valid_orders = (
            (("Primary", "image/jpeg"), ("GainMap", "image/jpeg"), ("MotionPhoto", "video/mp4")),
            (("Primary", "image/jpeg"), ("MotionPhoto", "video/mp4"), ("GainMap", "image/jpeg")),
        )
    elif gain_length > 0:
        valid_orders = (
            (("Primary", "image/jpeg"), ("GainMap", "image/jpeg")),
        )
    elif motion_length > 0:
        valid_orders = (
            (("Primary", "image/jpeg"), ("MotionPhoto", "video/mp4")),
        )
    else:
        raise GainMapError("Unsupported HDR auxiliary item count.")

    actual_pairs = tuple((it.semantic, it.mime) for it in items)
    if actual_pairs not in valid_orders:
        raise GainMapError("Unsupported HDR XMP item semantics.")

    for it in items:
        if it.semantic == "Primary":
            if it.length not in (None, 0):
                raise GainMapError("Invalid primary XMP item length.")
        elif it.semantic == "GainMap":
            if it.length != gain_length:
                raise GainMapError("Gain-map XMP length is invalid.")
        elif it.semantic == "MotionPhoto":
            if it.length != motion_length:
                raise GainMapError("Motion Photo XMP video length is invalid.")

    return s, packet


def _iso_parameters_with_denoms(data):
    """Supported ISO v0 independent-rational representation with denominators."""

    if len(data) < 21 or data[:4] != b"\0\0\0\0":
        raise GainMapError("Unsupported ISO gain-map version.")

    flags = data[4]

    if flags & ~0xc0:
        raise GainMapError("Unsupported ISO gain-map flags.")

    channels = 3 if flags & 0x80 else 1

    if len(data) != 21 + channels*40:
        raise GainMapError("Invalid ISO gain-map metadata size.")

    pos = 5

    def fraction(signed=False):
        nonlocal pos

        n, d = struct.unpack_from(
            ">iI" if signed else ">II", data, pos
        )

        pos += 8

        if not d:
            raise GainMapError("Invalid ISO rational denominator.")

        return n/d, d

    low, low_d = fraction()
    high, high_d = fraction()

    values = []
    denoms = []

    for _ in range(channels):
        minimum, min_d = fraction(True)
        maximum, max_d = fraction(True)
        gamma, gam_d = fraction()
        offset_sdr, sdr_d = fraction(True)
        offset_hdr, hdr_d = fraction(True)

        if (
            minimum > maximum
            or gamma <= 0
            or offset_sdr < 0
            or offset_hdr < 0
            or not -32 <= minimum <= maximum <= 32
        ):
            raise GainMapError("Invalid ISO gain-map parameters.")

        values.append((
            minimum, maximum, gamma,
            offset_sdr, offset_hdr, low, high,
        ))
        denoms.append((
            min_d, max_d, gam_d,
            sdr_d, hdr_d, low_d, high_d,
        ))

    if not 0 <= low <= high <= 32:
        raise GainMapError("Invalid ISO HDR capacity.")

    return values, denoms


def iso_parameters(data):
    """Supported ISO v0 independent-rational representation."""
    return _iso_parameters_with_denoms(data)[0]


def _iso_xmp_within_rational_quantization(iso_values, iso_denoms, xmp_values):
    """Return True if ISO and XMP agree within ISO rational quantization precision."""
    for channel, ch_denoms in zip(iso_values, iso_denoms):
        for iso_v, denom, xmp_v in zip(channel, ch_denoms, xmp_values):
            # Rational quantization with denominator d introduces up to 1/d drift
            # (half-ULP 0.5/d for rounding, up to 1/d for truncation).
            abs_tol = max(1e-6, (1.0 / denom) if denom >= 1000 else 1e-6)
            if not math.isclose(iso_v, xmp_v, rel_tol=1e-5, abs_tol=abs_tol):
                return False
    return True


def _iso_is_single_channel_equivalent(iso_values):
    """Return True if ISO has 1 channel or 3 identical channels representable in scalar XMP."""
    if len(iso_values) == 1:
        return True
    first = iso_values[0]
    return all(
        all(math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-7) for a, b in zip(first, ch))
        for ch in iso_values[1:]
    )


def _format_reconciled_hdrgm_xmp(channel_values):
    """Build a canonical Ultra HDR v1.1 hdrgm XMP packet from authoritative ISO parameters."""
    low, high, gamma, sdr, hdr, cap_min, cap_max = channel_values
    return (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="KIMng">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about=""\n'
        '    xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/"\n'
        '    hdrgm:Version="1.0"\n'
        f'    hdrgm:GainMapMin="{low:.6f}"\n'
        f'    hdrgm:GainMapMax="{high:.6f}"\n'
        f'    hdrgm:Gamma="{gamma:.6f}"\n'
        f'    hdrgm:OffsetSDR="{sdr:.6f}"\n'
        f'    hdrgm:OffsetHDR="{hdr:.6f}"\n'
        f'    hdrgm:HDRCapacityMin="{cap_min:.6f}"\n'
        f'    hdrgm:HDRCapacityMax="{cap_max:.6f}"\n'
        '    hdrgm:BaseRenditionIsHDR="False"/>\n'
        ' </rdf:RDF>\n'
        '</x:xmpmeta>\n'
    ).encode("utf-8")


def reconcile_gain_xmp(gain_bytes, channel_values):
    """Replace gain-side hdrgm XMP with values matching authoritative ISO 21496-1."""
    end, segments = scan(gain_bytes)
    if end != len(gain_bytes):
        raise GainMapError("Unexpected gain-map trailer during XMP reconciliation.")
    seg = locate(gain_bytes, segments, 0xe1, XMP, True)
    packet = _format_reconciled_hdrgm_xmp(channel_values)
    full = XMP + packet
    if len(full) + 2 > 65535:
        raise GainMapError("Reconciled gain-map XMP exceeds APP1 capacity.")
    return (
        gain_bytes[:seg.start]
        + b"\xff\xe1"
        + struct.pack(">H", len(full) + 2)
        + full
        + gain_bytes[seg.end:]
    )


def xmp_parameters(packet):
    desc = descriptions(xml_root(packet))

    names = (
        "GainMapMin", "GainMapMax", "Gamma",
        "OffsetSDR", "OffsetHDR",
        "HDRCapacityMin", "HDRCapacityMax",
    )

    permitted = {
        RDF+"about",
        HDR+"Version",
        HDR+"BaseRenditionIsHDR",
        *(HDR+name for name in names),
    }

    if (
        len(desc)
        or set(desc.attrib) - permitted
        or desc.attrib.get(HDR+"Version") != "1.0"
        or desc.attrib.get(
            HDR+"BaseRenditionIsHDR", "False"
        ).lower() != "false"
    ):
        raise GainMapError("Unsupported gain-map XMP fields.")

    # Android Ultra HDR v1.1 defines explicit defaults for
    # optional gain-map properties. Only GainMapMax and
    # HDRCapacityMax are required.
    defaults = {
        "GainMapMin": 0.0,
        "Gamma": 1.0,
        "OffsetSDR": 0.015625,
        "OffsetHDR": 0.015625,
        "HDRCapacityMin": 0.0,
    }

    try:
        values = tuple(
            float(
                desc.attrib.get(
                    HDR + name,
                    defaults[name] if name in defaults else None,
                )
            )
            for name in names
        )
    except (ValueError, TypeError, KeyError) as exc:
        raise GainMapError(
            "Invalid or missing required gain-map XMP parameters."
        ) from exc

    if not all(math.isfinite(v) for v in values):
        raise GainMapError("Non-finite XMP gain-map parameters.")

    low, high, gamma, sdr, hdr, cap_min, cap_max = values

    if not (
        -32 <= low <= high <= 32
        and gamma > 0
        and sdr >= 0
        and hdr >= 0
        and 0 <= cap_min <= cap_max <= 32
    ):
        raise GainMapError("Invalid XMP gain-map parameter ranges.")

    return values


def _is_c2pa_app11(p):
    return (
        len(p) >= 16
        and p[:4] == b"JP\0\x01"
        and int.from_bytes(p[8:12], "big") + 8 == len(p)
        and b"c2pa" in p.lower()
    )


def remove_primary_c2pa(data, segments=None):
    """Remove recognized primary C2PA packets, retaining other bytes."""
    if segments is None:
        _, segments = scan(data)

    manifests = [
        segment for segment in segments
        if segment.marker == 0xeb
        and _is_c2pa_app11(payload(data, segment))
    ]

    for segment in reversed(manifests):
        data = data[:segment.start] + data[segment.end:]

    return data, len(manifests)


def _is_benign_empty_app11(p):
    """Pixel 9 camera writes a 2-byte zero APP11 segment (\\xff\\xeb\\x00\\x04\\x00\\x00)."""
    return p == b"\x00\x00"


def check_app_segments(data, segments, primary, *, samsung_sef=False):
    """Refuse auxiliary metadata that this implementation cannot relocate."""

    allowed = {
        0xe0: (JFIF,),
        0xe1: (XMP, EXIF, EXTENDED_XMP),
        0xe2: (ICC, ISO, MPF),
        0xeb: (b"JP\0", b"\x00\x00") if primary else (),
    }

    for s in segments:
        if 0xe0 <= s.marker <= 0xef:
            if s.marker == 0xe4 and primary and samsung_sef:
                # Samsung Galaxy S24 primary JPEGs include an APP4 tuning block.
                continue

            if not any(
                data.startswith(prefix, s.payload, s.end)
                for prefix in allowed.get(s.marker, ())
            ):
                raise GainMapError(
                    "Unqualified JPEG application metadata."
                )

            if s.marker == 0xeb:
                p = payload(data, s)

                if not (_is_c2pa_app11(p) or _is_benign_empty_app11(p)):
                    raise GainMapError(
                        "Unsupported APP11/JUMBF metadata."
                    )

            if s.marker == 0xe0:
                p = payload(data, s)

                if len(p) != 14 or p[-2:] != b"\0\0":
                    raise GainMapError(
                        "Embedded JFIF thumbnail is unsupported."
                    )

            if not primary and s.marker == 0xe2:
                p = payload(data, s)
                if p.startswith(MPF) and not _is_minimal_gain_mpf(p):
                    raise GainMapError(
                        "Unsupported gain-side MPF index structure."
                    )


def header(data):
    result = _parse_jpeg_header_bytes(data)

    if result is None or result.arithmetic:
        raise GainMapError("Unsupported JPEG frame.")

    return result



def validate_gainmap_geometry(primary, gain):
    """Accept non-integer gain-map scaling with bounded aspect drift."""

    pw, ph = primary.width, primary.height
    gw, gh = gain.width, gain.height

    if (
        min(pw, ph, gw, gh) <= 0
        or gw > pw
        or gh > ph
    ):
        raise GainMapError(
            "Invalid gain-map image dimensions."
        )

    # Permit approximately one gain-map pixel of aspect
    # rounding, without accepting unrelated aspect ratios.
    difference = abs(pw * gh - ph * gw)

    if difference > max(pw, ph):
        raise GainMapError(
            "Gain-map aspect ratio does not match the primary image."
        )


def _validate_extended_xmp(base, bs):
    extension_segments = [
        s for s in bs
        if s.marker == 0xe1
        and base.startswith(
            EXTENDED_XMP, s.payload, s.end
        )
    ]

    if not extension_segments:
        return

    regular_xmp = payload(
        base, locate(base, bs, 0xe1, XMP), XMP
    )

    if not regular_xmp or b"HasExtendedXMP" not in regular_xmp:
        raise GainMapError(
            "Extended XMP has no primary packet reference."
        )

    guid = extended_xmp_guid(regular_xmp)
    chunks = []
    total = None

    for segment in extension_segments:
        p = payload(base, segment, EXTENDED_XMP)

        if len(p) < 40 or p[:32].upper() != guid:
            raise GainMapError(
                "Extended XMP identifier mismatch."
            )

        expected_size = int.from_bytes(p[32:36], "big")
        offset = int.from_bytes(p[36:40], "big")
        part = p[40:]

        if (
            expected_size > LIMIT
            or offset + len(part) > expected_size
        ):
            raise GainMapError(
                "Invalid Extended XMP chunk bounds."
            )

        if total is None:
            total = expected_size
        elif total != expected_size:
            raise GainMapError(
                "Inconsistent Extended XMP lengths."
            )

        chunks.append((offset, part))

    cursor = 0
    content = bytearray()

    for offset, part in sorted(chunks):
        if offset != cursor:
            raise GainMapError(
                "Incomplete or overlapping Extended XMP."
            )

        content.extend(part)
        cursor += len(part)

    if cursor != total:
        raise GainMapError(
            "Incomplete Extended XMP."
        )

    if hashlib.md5(content).hexdigest().upper().encode() != guid:
        raise GainMapError(
            "Extended XMP checksum mismatch."
        )

    return content


@dataclass(frozen=True)
class InspectedContainer:
    layout: ContainerLayout
    representation: str
    base_header: object
    gain_header: object | None
    iso_xmp_reconcile_values: tuple[float, ...] | None = None


def gainmap_parameters(base, bs, gain, gs, video_length):
    """Validate the primary and gain-image metadata without transforming either."""
    primary_iso = payload(
        base, locate(base, bs, 0xe2, ISO), ISO
    )

    gain_iso = payload(
        gain, locate(gain, gs, 0xe2, ISO), ISO
    )

    primary_xmp = directory(base, bs, len(gain), video_length)

    gain_xmp = payload(
        gain, locate(gain, gs, 0xe1, XMP), XMP
    )

    if (
        (primary_iso is None) != (gain_iso is None)
        or (gain_iso is None and gain_xmp is None)
        or (gain_xmp is not None and primary_xmp is None)
        or (primary_xmp is not None and gain_xmp is None and gain_iso is None)
    ):
        raise GainMapError("Incomplete or unknown gain-map representation.")

    iso_values = None
    iso_denoms = None
    xmp_values = None

    if gain_iso is not None:
        if primary_iso != b"\0\0\0\0":
            raise GainMapError("Unsupported primary ISO version.")

        iso_values, iso_denoms = _iso_parameters_with_denoms(gain_iso)

    if gain_xmp is not None:
        xmp_values = xmp_parameters(gain_xmp)

    return iso_values, iso_denoms, xmp_values


def inspect_container_full(data, *, allow_iso_xmp_reconcile=False):
    layout = split_components_full(data)
    base = layout.primary
    gain = layout.gain
    video = layout.video
    samsung_sef = layout.container_type == "samsung_sef_hdr"

    bs = scan(base)[1]
    check_app_segments(base, bs, True, samsung_sef=samsung_sef)
    _validate_extended_xmp(base, bs)

    bh = header(base)

    # Motion Photo only (no HDR gain map)
    if gain is None:
        if layout.container_type == "motion_photo":
            directory(base, bs, 0, len(video))
            representation = "Motion Photo"
        elif layout.container_type == "microvideo":
            representation = "Legacy MicroVideo Motion Photo"
        else:
            raise GainMapError("Incomplete or unknown auxiliary representation.")
        return InspectedContainer(
            layout=layout,
            representation=representation,
            base_header=bh,
            gain_header=None,
            iso_xmp_reconcile_values=None,
        )

    gs = scan(gain)[1]
    check_app_segments(gain, gs, False, samsung_sef=samsung_sef)

    iso_values, iso_denoms, xmp_values = gainmap_parameters(base, bs, gain, gs, len(video))
    reconcile_values = None
    if iso_values is not None and xmp_values is not None:
        if not _iso_xmp_within_rational_quantization(iso_values, iso_denoms, xmp_values):
            # Per ISO/TS 21496-1 and Android Ultra HDR v1.1, ISO 21496-1 is
            # authoritative when both representations are present. Only
            # single-channel-equivalent ISO parameters can be safely reconciled
            # into scalar hdrgm XMP; multi-channel conflicts remain blocked.
            if allow_iso_xmp_reconcile and _iso_is_single_channel_equivalent(iso_values):
                reconcile_values = iso_values[0]
            else:
                raise GainMapError("Conflicting ISO and XMP gain-map parameters.")

    if samsung_sef:
        representation = "Samsung SEF Dual ISO/XMP" if (iso_values and xmp_values) else "Samsung SEF HDR"
    elif iso_values is not None and xmp_values is not None:
        representation = "Dual ISO/XMP"
    elif iso_values is not None:
        representation = "ISO 21496-1"
    else:
        representation = "Ultra HDR XMP"

    gh = header(gain)
    validate_gainmap_geometry(bh, gh)

    return InspectedContainer(
        layout=layout,
        representation=representation,
        base_header=bh,
        gain_header=gh,
        iso_xmp_reconcile_values=reconcile_values,
    )


def inspect_container(data):
    inspected = inspect_container_full(data, allow_iso_xmp_reconcile=False)
    if inspected.layout.gain is None:
        raise GainMapError("Missing HDR gain map.")
    return (
        inspected.layout.primary,
        inspected.layout.gain,
        inspected.representation,
        inspected.base_header,
        inspected.gain_header,
    )


def _normalize_xmp_lengths_for_signature(packet):
    """Mask variable GainMap/MotionPhoto Item:Length values in attribute or element form."""
    packet = re.sub(
        rb'(\b[\w.-]+:Length\s*=\s*["\'])\d+(["\'])',
        rb'\g<1>ITEM_LENGTH\g<2>',
        packet,
    )
    packet = re.sub(
        rb'(<[\w.-]+:Length>)\s*\d+\s*(</[\w.-]+:Length>)',
        rb'\g<1>ITEM_LENGTH\g<2>',
        packet,
    )
    return packet


def metadata_signature(base, gain, motion_length=0, *, ignore_gain_xmp=False):
    """Preserved payloads, excluding the relocated MPF and EXIF geometry."""

    values = []
    streams = ((0, base),) + (((1, gain),) if gain is not None else ())

    for index, stream in streams:
        _, segments = scan(stream)

        for s in segments:
            if s.marker not in range(0xe0, 0xf0):
                continue

            p = payload(stream, s)

            if p.startswith((MPF, EXIF)):
                continue

            if s.marker == 0xeb and _is_c2pa_app11(p):
                continue

            if index == 1 and ignore_gain_xmp and p.startswith(XMP):
                continue

            if index == 0 and p.startswith(XMP):
                gain_len = len(gain) if gain is not None else 0
                info = directory(base, segments, gain_len, motion_length)

                if info:
                    _, packet = info
                    p = _normalize_xmp_lengths_for_signature(packet)

            values.append((index, s.marker, digest(p)))

    return sorted(values)


def _update_gainmap_xmp_length(packet, old_gain_length, new_gain_length):
    """Update only the GainMap item's Length in attribute or child-element syntax."""
    old_bytes = str(old_gain_length).encode("ascii")
    new_bytes = str(new_gain_length).encode("ascii")

    # Match GainMap item block first when possible so MotionPhoto with equal length is untouched.
    attr_pattern = (
        rb'(?<=\s)([A-Za-z_][\w.-]*:Length\s*=\s*)'
        rb'(["\'])'
        + old_bytes
        + rb'\2'
    )
    elem_pattern = (
        rb'(<[A-Za-z_][\w.-]*:Length>\s*)'
        + old_bytes
        + rb'(\s*</[A-Za-z_][\w.-]*:Length>)'
    )

    # Scoped replacement inside the <Container:Item ...> containing GainMap
    item_block_pattern = rb'<[A-Za-z_][\w.-]*:Item\b[^>]*?(?:/>|>.*?</[A-Za-z_][\w.-]*:Item>)'
    updated_blocks = 0

    def _replace_block(match):
        nonlocal updated_blocks
        block = match.group(0)
        if b"GainMap" not in block:
            return block
        new_block, c1 = re.subn(
            attr_pattern,
            lambda m: m[1] + m[2] + new_bytes + m[2],
            block,
        )
        if c1 == 1:
            updated_blocks += 1
            return new_block
        new_block, c2 = re.subn(
            elem_pattern,
            lambda m: m[1] + new_bytes + m[2],
            block,
        )
        if c2 == 1:
            updated_blocks += 1
            return new_block
        return block

    candidate = re.sub(item_block_pattern, _replace_block, packet, flags=re.DOTALL)
    if updated_blocks == 1:
        return candidate

    # Fallback: single unambiguous match in packet
    candidate, c1 = re.subn(
        attr_pattern,
        lambda m: m[1] + m[2] + new_bytes + m[2],
        packet,
    )
    if c1 == 1:
        return candidate

    candidate, c2 = re.subn(
        elem_pattern,
        lambda m: m[1] + new_bytes + m[2],
        packet,
    )
    if c2 == 1:
        return candidate

    raise GainMapError("Ambiguous gain-map XMP length.")


def plan(source, operation, reported_auxiliary=False, *,
         allow_primary_reencode=False, data=None):
    if data is None:
        data = protected_read(source)

    end, segments = scan(data)

    has_markers = jpeg_primary_has_auxiliary_content(
        data, segments
    )

    if end == len(data) and not has_markers:
        if reported_auxiliary:
            raise GainMapError(
                "Cannot safely preserve this auxiliary JPEG metadata."
            )

        return None

    inspected = inspect_container_full(data, allow_iso_xmp_reconcile=True)
    layout = inspected.layout
    base = layout.primary
    gain = layout.gain
    video = layout.video
    representation = inspected.representation
    bh = inspected.base_header
    gh = inspected.gain_header
    samsung_sef = layout.container_type == "samsung_sef_hdr"

    eligible, detail = is_perfect_mcu_alignment(
        operation,
        bh.width, bh.height,
        bh.mcu_width, bh.mcu_height,
    )

    if eligible:
        primary_method = "lossless"
    elif allow_primary_reencode:
        if shutil.which("magick") is None:
            raise GainMapError(
                "Primary full-frame re-encoding requires ImageMagick."
            )
        primary_method = "reencode"
    else:
        raise GainMapError(
            "Primary JPEG cannot be transformed losslessly: " + detail
        )

    gain_method = None
    if gain is not None and gh is not None:
        gain_eligible, _gain_detail = is_perfect_mcu_alignment(
            operation,
            gh.width, gh.height,
            gh.mcu_width, gh.mcu_height,
        )

        gain_method = "lossless" if gain_eligible else "reencode"

        if gain_method == "reencode":
            # Gain-side EXIF and multi-entry MPF may contain their own geometry
            # or relative references. Only minimal version-only MPF is relocatable.
            for segment in scan(gain)[1]:
                if segment.marker not in range(0xe0, 0xf0):
                    continue

                p = payload(gain, segment)

                if (p.startswith(EXIF) and not _is_minimal_gain_exif(p)) or (
                    p.startswith(MPF) and not _is_minimal_gain_mpf(p)
                ):
                    raise GainMapError(
                        "Gain-map re-encoding requires relocation of "
                        "unsupported gain-side EXIF or MPF metadata."
                    )

            if shutil.which("magick") is None:
                raise GainMapError(
                    "Gain-map re-encoding requires ImageMagick."
                )

    def target(h):
        if operation in SWAPS_DIMENSIONS:
            return [h.height, h.width]

        return [h.width, h.height]

    c2pa_segments = [
        s for s in scan(base)[1]
        if s.marker == 0xeb and _is_c2pa_app11(payload(base, s))
    ]
    c2pa_removed = bool(c2pa_segments)
    iso_xmp_reconciled = inspected.iso_xmp_reconcile_values is not None

    disclosures = []
    if primary_method == "reencode":
        disclosures.append(
            "The primary JPEG will be re-encoded at full resolution "
            "(quality 95) because lossless transformation cannot retain "
            "every pixel without cropping."
        )
    if gain_method == "reencode":
        disclosures.append(
            "The HDR gain map will be re-encoded at full resolution "
            "(quality 95) because lossless transformation cannot retain "
            "every gain-map pixel."
            + (
                " The primary JPEG remains lossless."
                if primary_method == "lossless"
                else ""
            )
        )
    if c2pa_removed:
        disclosures.append(
            "C2PA Content Credentials are invalidated by transformation "
            "and will be removed from the new image. The original file "
            "is unchanged."
        )
    if iso_xmp_reconciled:
        disclosures.append(
            "Conflicting gain-map XMP metadata will be reconciled to match "
            "the authoritative ISO 21496-1 gain-map parameters."
        )
    if video and operation != "identity":
        disclosures.append(
            "The embedded Motion Photo video will be preserved unchanged "
            "and will not be rotated or flipped, so still-image and video "
            "orientation may differ."
        )

    return {
        "container_type": layout.container_type,
        "c2pa_removed": c2pa_removed,
        "iso_xmp_reconciled": iso_xmp_reconciled,
        "samsung_sef": samsung_sef,
        "sef_sha256": digest(layout.sef_suffix) if layout.sef_suffix else None,
        "representation": representation,
        "operation": operation,
        "primary_method": primary_method,
        "primary_quality": GAIN_REENCODE_QUALITY if primary_method == "reencode" else None,
        "motion_length": len(video),
        "motion_sha256": digest(video) if video else None,
        "gain_method": gain_method,
        "gain_quality": GAIN_REENCODE_QUALITY if gain_method == "reencode" else None,
        "disclosures": disclosures,
        "source_sha256": digest(data),
        "base_dimensions": target(bh),
        "gain_dimensions": target(gh) if gh is not None else None,
        "metadata": [
            list(v) for v in metadata_signature(
                base, gain, len(video),
                ignore_gain_xmp=iso_xmp_reconciled,
            )
        ],
    }


def rebuild(base, gain, old_gain_length, video=b'', *, layout=None):
    end, segments = scan(base)

    if end != len(base):
        raise GainMapError("Incomplete transformed primary JPEG.")

    if gain is not None and scan(gain)[0] != len(gain):
        raise GainMapError("Incomplete transformed gain-map JPEG.")

    primary_padding = layout.primary_padding if layout is not None else b""
    between_padding = layout.between_padding if layout is not None else b""
    trailing_padding = layout.trailing_padding if layout is not None else b""
    order_seq = layout.order if layout is not None else (
        ("Primary", "GainMap", "MotionPhoto") if video else ("Primary", "GainMap")
    )
    container_type = layout.container_type if layout is not None else "ultrahdr"

    # Motion Photo without gain map
    if gain is None:
        if container_type == "microvideo":
            result = base + primary_padding + video
        else:
            result = base + primary_padding + video + trailing_padding
        inspect_container_full(result)
        return result

    info = directory(base, segments, old_gain_length, len(video))

    if info:
        s, packet = info
        packet = _update_gainmap_xmp_length(packet, old_gain_length, len(gain))
        p = XMP + packet

        if len(p) + 2 > 65535:
            raise GainMapError("Reconstructed XMP exceeds APP1 capacity.")

        base = (
            base[:s.start]
            + b"\xff\xe1"
            + struct.pack(">H", len(p)+2)
            + p
            + base[s.end:]
        )

    _, segments = scan(base)
    _, t, order, _, _, entry_offset = _mp_index_with_offset(base, segments)

    result = bytearray(base)

    if order_seq == ("Primary", "MotionPhoto", "GainMap"):
        gain_start = len(base) + len(primary_padding) + len(video) + len(between_padding)
    else:
        gain_start = len(base) + len(primary_padding)

    struct.pack_into(order+"I", result, t + entry_offset + 4, len(base))

    struct.pack_into(
        order+"II", result,
        t + entry_offset + 20, len(gain), gain_start - t,
    )

    if order_seq == ("Primary", "MotionPhoto", "GainMap"):
        assembled = (
            bytes(result)
            + primary_padding
            + video
            + between_padding
            + gain
            + trailing_padding
        )
    else:
        assembled = (
            bytes(result)
            + primary_padding
            + gain
            + between_padding
            + video
            + trailing_padding
        )

    if layout is not None and layout.sef_suffix:
        assembled = assembled + layout.sef_suffix

    inspect_container_full(assembled)

    return assembled



GAIN_REENCODE_QUALITY = 95
GAIN_REENCODE_MAX_MAE = 8.0

_GAIN_D4_MAGICK = {
    "identity": (),
    "rotate_90": ("-rotate", "90"),
    "rotate_180": ("-rotate", "180"),
    "rotate_270": ("-rotate", "270"),
    "flip_h": ("-flop",),
    "flip_v": ("-flip",),
    "transpose": ("-transpose",),
    "transverse": ("-transverse",),
}


def _magick_gain(data, args, workspace, basename):
    checkpoint()

    path = Path(workspace) / basename
    path.write_bytes(data)

    tool = shutil.which("magick")

    if tool is None:
        raise GainMapError("ImageMagick is unavailable.")

    with path.open("rb") as stream:
        result = run_process(
            [tool, "jpeg:-", *args],
            stdin=stream,
            timeout=120,
        )

    if result.returncode:
        raise GainMapError(
            "Gain-map processing failed: "
            + result.stderr.decode(errors="replace").strip()
        )

    checkpoint()
    return result.stdout


def gain_fallback_mae(original, transformed, operation, workspace):
    """Compare decoded pixels to the requested geometric transform."""

    if operation not in _GAIN_D4_MAGICK:
        raise GainMapError("Unsupported gain-map transformation.")

    original_rgb = _magick_gain(
        original,
        [*_GAIN_D4_MAGICK[operation], "-depth", "8", "rgb:-"],
        workspace,
        "gain-reference.jpg",
    )

    transformed_rgb = _magick_gain(
        transformed,
        ["-depth", "8", "rgb:-"],
        workspace,
        "gain-result.jpg",
    )

    if not original_rgb or len(original_rgb) != len(transformed_rgb):
        raise GainMapError(
            "Gain-map decoded geometry or channel count differs."
        )

    error = sum(
        abs(a - b)
        for a, b in zip(original_rgb, transformed_rgb)
    ) / len(original_rgb)

    if error > GAIN_REENCODE_MAX_MAE:
        raise GainMapError(
            "Re-encoded gain-map fidelity is below the "
            f"approved threshold: MAE {error:.3f}."
        )

    return error


def _reencode_jpeg_pixels(data, application, arguments, workspace, basename):
    """Encode JPEG pixels and restore qualified application segments."""

    encoded = _magick_gain(
        data,
        [
            *arguments,
            "-strip",
            "-quality",
            str(GAIN_REENCODE_QUALITY),
            "jpeg:-",
        ],
        workspace,
        basename,
    )

    end, segments = scan(encoded)

    if end != len(encoded):
        raise GainMapError(
            "Re-encoded JPEG has an unexpected trailer."
        )

    for segment in reversed(segments):
        if 0xe0 <= segment.marker <= 0xef:
            encoded = (
                encoded[:segment.start]
                + encoded[segment.end:]
            )

    encoded = (
        encoded[:2]
        + b"".join(application)
        + encoded[2:]
    )

    if scan(encoded)[0] != len(encoded):
        raise GainMapError(
            "Reconstructed JPEG is incomplete."
        )

    return encoded


def reencode_gainmap(data, operation, workspace):
    """Transform only a gain-map JPEG, preserving qualified APP metadata."""

    checkpoint()

    if operation not in _GAIN_D4_MAGICK:
        raise GainMapError("Unsupported gain-map transformation.")

    end, segments = scan(data)

    if end != len(data):
        raise GainMapError("Unexpected gain-map trailer.")

    original_header = header(data)

    application = []

    for segment in segments:
        if not 0xe0 <= segment.marker <= 0xef:
            continue

        p = payload(data, segment)

        if (p.startswith(EXIF) and not _is_minimal_gain_exif(p)) or (
            p.startswith(MPF) and not _is_minimal_gain_mpf(p)
        ):
            raise GainMapError(
                "Gain-side EXIF or MPF metadata cannot be safely "
                "relocated by the re-encoding fallback."
            )

        application.append(data[segment.start:segment.end])

    encoded = _reencode_jpeg_pixels(
        data,
        application,
        _GAIN_D4_MAGICK[operation],
        workspace,
        "gain-input.jpg",
    )

    output_header = header(encoded)

    if operation in SWAPS_DIMENSIONS:
        expected = (
            original_header.height,
            original_header.width,
        )
    else:
        expected = (
            original_header.width,
            original_header.height,
        )

    if (
        output_header.width,
        output_header.height,
    ) != expected:
        raise GainMapError(
            "Re-encoded gain-map dimensions are incorrect."
        )

    gain_fallback_mae(
        data, encoded, operation, workspace
    )

    checkpoint()
    return encoded


def reencode_primary(data, operation, workspace, *, samsung_sef=False):
    """Transform a primary JPEG via full-frame re-encoding, preserving qualified APP metadata."""

    checkpoint()

    if operation not in _GAIN_D4_MAGICK:
        raise GainMapError("Unsupported primary transformation.")

    end, segments = scan(data)

    if end != len(data):
        raise GainMapError("Unexpected primary JPEG trailer.")

    original_header = header(data)

    application = []
    for segment in segments:
        if not 0xe0 <= segment.marker <= 0xef:
            continue
        p = payload(data, segment)
        if segment.marker == 0xeb and _is_c2pa_app11(p):
            continue
        application.append(data[segment.start:segment.end])

    encoded = _reencode_jpeg_pixels(
        data,
        application,
        _GAIN_D4_MAGICK[operation],
        workspace,
        "primary-input.jpg",
    )

    output_header = header(encoded)

    if operation in SWAPS_DIMENSIONS:
        expected = (
            original_header.height,
            original_header.width,
        )
    else:
        expected = (
            original_header.width,
            original_header.height,
        )

    if (
        output_header.width,
        output_header.height,
    ) != expected:
        raise GainMapError(
            "Re-encoded primary JPEG dimensions are incorrect."
        )

    gain_fallback_mae(
        data, encoded, operation, workspace
    )

    checkpoint()
    return encoded


def inspect_hdr_resize(data, *, allow_c2pa_removal=False):
    """Qualify a still Ultra HDR JPEG for proportional Resize."""

    observed = inspect_container_full(
        data,
        allow_iso_xmp_reconcile=False,
    )

    layout = observed.layout

    if (
        layout.gain is None
        or layout.video
        or layout.sef_suffix
        or layout.container_type != "ultrahdr"
    ):
        raise GainMapError(
            "HDR Resize requires a qualified still Ultra HDR JPEG."
        )

    for stream in (layout.primary, layout.gain):
        _, segments = scan(stream)

        if not allow_c2pa_removal and any(
            segment.marker == 0xeb
            and _is_c2pa_app11(payload(stream, segment))
            for segment in segments
        ):
            raise GainMapError(
                "HDR Resize requires approval to remove invalidated C2PA Content Credentials."
            )

    _, primary_segments = scan(layout.primary)

    primary_exif = locate(
        layout.primary, primary_segments, 0xe1, EXIF
    )

    if primary_exif is not None:
        # Reuse the qualified dimension-field updater introduced
        # for dependent-thumbnail proportional Resize.
        original_dimensions = (
            observed.base_header.width,
            observed.base_header.height,
        )

        dependent_thumbnail_resize_exif(
            payload(layout.primary, primary_exif),
            original_dimensions,
            original_dimensions,
        )

    return observed


HDR_RESIZE_C2PA_DISCLOSURE = (
    "C2PA Content Credentials are invalidated by transformation "
    "and will be removed from the new image. The original file "
    "is unchanged."
)


def hdr_resize_gain_dimensions(observed, dimensions):
    """Calculate proportional gain-map sampling dimensions."""

    width, height = dimensions

    old_width = observed.base_header.width
    old_height = observed.base_header.height

    return (
        max(
            1,
            (
                observed.gain_header.width * width
                + old_width // 2
            ) // old_width,
        ),
        max(
            1,
            (
                observed.gain_header.height * height
                + old_height // 2
            ) // old_height,
        ),
    )


def hdr_resize_authorization(
    data, observed, dimensions, geometry, resize_filter,
):
    """Freeze the qualified HDR representation and reviewed geometry."""

    if resize_filter not in ("auto", "Lanczos", "Cubic", "Point"):
        raise GainMapError("Unsupported HDR Resize filter.")

    if any(flag in geometry for flag in ("!", "^", "@", "+", "-")):
        raise GainMapError(
            "HDR Resize requires proportional geometry."
        )

    dimensions = tuple(dimensions)

    original = (
        observed.base_header.width,
        observed.base_header.height,
    )

    require_proportional_thumbnail_resize(
        original, dimensions
    )

    gain_dimensions = hdr_resize_gain_dimensions(
        observed, dimensions
    )

    width, height = dimensions
    gain_width, gain_height = gain_dimensions

    if (
        gain_width > width
        or gain_height > height
        or abs(width * gain_height - height * gain_width)
        > max(width, height)
    ):
        raise GainMapError(
            "Planned HDR gain-map geometry is unsupported."
        )

    base = observed.layout.primary
    _, segments = scan(base)

    exif = locate(base, segments, 0xe1, EXIF)

    if exif is not None:
        dependent_thumbnail_resize_exif(
            payload(base, exif),
            original,
            dimensions,
        )

    c2pa_removed = any(
        segment.marker == 0xeb
        and _is_c2pa_app11(payload(base, segment))
        for segment in segments
    )

    return {
        "source_sha256": digest(data),
        "representation": observed.representation,
        "base_dimensions": list(dimensions),
        "gain_dimensions": list(gain_dimensions),
        "geometry": geometry,
        "resize_filter": resize_filter,
        "c2pa_removed": c2pa_removed,
    }


def resize_hdr_jpeg(
    data, dimensions, workspace, *,
    resize_filter="auto",
    allow_c2pa_removal=False,
):
    """Resize a qualified still HDR primary and its gain map together."""

    checkpoint()

    if resize_filter not in ("auto", "Lanczos", "Cubic", "Point"):
        raise GainMapError("Unsupported HDR Resize filter.")

    observed = inspect_hdr_resize(
        data,
        allow_c2pa_removal=allow_c2pa_removal,
    )

    layout = observed.layout

    base = layout.primary
    gain = layout.gain

    old_dimensions = (
        observed.base_header.width,
        observed.base_header.height,
    )

    dimensions = tuple(dimensions)

    require_proportional_thumbnail_resize(
        old_dimensions,
        dimensions,
    )

    width, height = dimensions

    gain_dimensions = hdr_resize_gain_dimensions(
        observed, dimensions
    )

    filters = (
        [] if resize_filter == "auto"
        else ["-filter", resize_filter]
    )

    def encode(stream, target, basename, *, primary):
        _, segments = scan(stream)

        application = []

        for segment in segments:
            if not 0xe0 <= segment.marker <= 0xef:
                continue

            packet = payload(stream, segment)

            if (
                segment.marker == 0xeb
                and _is_c2pa_app11(packet)
            ):
                if not allow_c2pa_removal:
                    raise GainMapError(
                        "C2PA removal was not approved."
                    )
                continue

            if not primary:
                if (
                    packet.startswith(EXIF)
                    and not _is_minimal_gain_exif(packet)
                ) or (
                    packet.startswith(MPF)
                    and not _is_minimal_gain_mpf(packet)
                ):
                    raise GainMapError(
                        "Unsupported gain-map metadata relocation."
                    )

            application.append(
                stream[segment.start:segment.end]
            )

        result = _reencode_jpeg_pixels(
            stream,
            application,
            [
                *filters,
                "-resize",
                f"{target[0]}x{target[1]}!",
            ],
            workspace,
            basename,
        )

        actual = header(result)

        if (actual.width, actual.height) != target:
            raise GainMapError(
                "HDR JPEG Resize produced incorrect dimensions."
            )

        return result

    new_base = encode(
        base,
        dimensions,
        "resize-primary-input.jpg",
        primary=True,
    )

    new_gain = encode(
        gain,
        gain_dimensions,
        "resize-gain-input.jpg",
        primary=False,
    )

    validate_gainmap_geometry(
        header(new_base),
        header(new_gain),
    )

    # Correct EXIF dimensions without passing stale MPF
    # references or container-directory packets to ExifTool.
    _, segments = scan(new_base)

    exif = locate(
        new_base, segments, 0xe1, EXIF
    )

    if exif is not None:
        packet = dependent_thumbnail_resize_exif(
            payload(new_base, exif),
            old_dimensions,
            dimensions,
        )

        new_base = (
            new_base[:exif.start]
            + b"\xff\xe1"
            + struct.pack(">H", len(packet) + 2)
            + packet
            + new_base[exif.end:]
        )

        # Preserve the embedded thumbnail and all remaining
        # EXIF bytes. Only qualified primary dimensions change.

    result = rebuild(
        new_base,
        new_gain,
        len(gain),
        layout=layout,
    )

    approved = {
        "representation": observed.representation,
        "base_dimensions": list(dimensions),
        "gain_dimensions": list(gain_dimensions),
        "metadata": [
            list(value)
            for value in metadata_signature(base, gain)
        ],
        "motion_length": 0,
        "motion_sha256": None,
        "samsung_sef": False,
        "iso_xmp_reconciled": False,
    }

    verify(result, approved)

    # Reuse the existing cancellable file-backed JPEG decoder.
    for label, stream in (
        ("primary", new_base),
        ("gain", new_gain),
    ):
        _magick_gain(
            stream,
            ["null:"],
            workspace,
            f"resize-verify-{label}.jpg",
        )

    checkpoint()

    return result


def transform_jpeg(data, operation, workspace, copy="all"):
    checkpoint()

    input_path = Path(workspace) / "input.jpg"
    input_path.write_bytes(data)

    tool = shutil.which("jpegtran")

    if not tool:
        raise GainMapError("jpegtran is unavailable.")

    with input_path.open("rb") as stream:
        result = run_process(
            [
                tool, "-copy", copy,
                "-perfect", "-optimize",
                *D4_JPEGTRAN_ARGS[operation],
            ],
            stdin=stream,
            timeout=120,
        )

    if result.returncode or result.stderr.strip():
        raise GainMapError(
            "Lossless JPEG transformation failed: "
            + result.stderr.decode(errors="replace").strip()
        )

    if scan(result.stdout)[0] != len(result.stdout):
        raise GainMapError("Unexpected transformed JPEG trailer.")

    return result.stdout


def normalize_primary(base, operation, width, height,
                      orientation, workspace):
    """Normalize EXIF separately, without exposing stale MPF references."""

    _, segments = scan(base)
    exif = locate(base, segments, 0xe1, EXIF)

    if exif is None:
        if orientation != 1:
            raise GainMapError("Missing primary EXIF orientation.")

        return base

    excluded = [
        s for s in segments
        if any(
            base.startswith(p, s.payload, s.end)
            for p in (MPF, ISO, XMP)
        )
        or s.marker == 0xe4
    ]

    isolated = base

    for s in reversed(excluded):
        isolated = isolated[:s.start] + isolated[s.end:]

    path = Path(workspace) / "metadata.jpg"
    path.write_bytes(isolated)

    _normalize_jpeg_metadata(
        path, operation, width, height, orientation
    )

    updated = path.read_bytes()

    _, updated_segments = scan(updated)

    new_exif = locate(
        updated, updated_segments, 0xe1, EXIF, True
    )

    return (
        base[:exif.start]
        + updated[new_exif.start:new_exif.end]
        + base[exif.end:]
    )


def verify(data, approved):
    inspected = inspect_container_full(data, allow_iso_xmp_reconcile=False)
    layout = inspected.layout
    base = layout.primary
    gain = layout.gain
    video = layout.video
    representation = inspected.representation
    bh = inspected.base_header
    gh = inspected.gain_header

    if (
        len(video) != approved.get("motion_length", 0)
        or (
            digest(video) if video else None
        ) != approved.get("motion_sha256")
    ):
        raise GainMapError(
            "Motion Photo video preservation verification failed."
        )

    if approved.get("samsung_sef"):
        if not layout.sef_suffix or digest(layout.sef_suffix) != approved.get("sef_sha256"):
            raise GainMapError(
                "Samsung SEF trailer verification failed."
            )

    streams = (base,) + ((gain,) if gain is not None else ())
    if any(
        s.marker == 0xeb and _is_c2pa_app11(payload(stream, s))
        for stream in streams
        for s in scan(stream)[1]
    ):
        raise GainMapError(
            "C2PA metadata remains in the output."
        )

    expected_gain_dims = approved.get("gain_dimensions")
    actual_gain_dims = [gh.width, gh.height] if gh is not None else None
    ignore_gain_xmp = bool(approved.get("iso_xmp_reconciled"))

    if (
        representation != approved["representation"]
        or [bh.width, bh.height] != approved["base_dimensions"]
        or actual_gain_dims != expected_gain_dims
        or [
            list(v) for v in metadata_signature(
                base, gain, len(video),
                ignore_gain_xmp=ignore_gain_xmp,
            )
        ] != approved["metadata"]
    ):
        raise GainMapError("HDR or Motion Photo preservation verification failed.")


def execute(source, output, approved, orientation):
    data = protected_read(source)

    if digest(data) != approved["source_sha256"]:
        raise GainMapError("HDR source changed since review.")

    inspected = inspect_container_full(
        data,
        allow_iso_xmp_reconcile=bool(approved.get("iso_xmp_reconciled")),
    )
    layout = inspected.layout
    base = layout.primary
    gain = layout.gain
    video = layout.video
    operation = approved["operation"]
    samsung_sef = layout.container_type == "samsung_sef_hdr"

    if (
        len(video) != approved.get("motion_length", 0)
        or (
            digest(video) if video else None
        ) != approved.get("motion_sha256")
    ):
        raise GainMapError(
            "Approved Motion Photo component changed."
        )

    if approved.get("c2pa_removed"):
        base, removed = remove_primary_c2pa(base)

        if not removed:
            raise GainMapError(
                "Approved C2PA removal no longer matches the source."
            )

    with tempfile.TemporaryDirectory(
        prefix=".kimng-hdr.", dir=Path(output).parent
    ) as workspace:

        primary_method = approved.get("primary_method", "lossless")
        if primary_method == "lossless":
            new_base = transform_jpeg(base, operation, workspace)
        elif (
            primary_method == "reencode"
            and approved.get("primary_quality") == GAIN_REENCODE_QUALITY
        ):
            new_base = reencode_primary(
                base, operation, workspace, samsung_sef=samsung_sef
            )
        else:
            raise GainMapError(
                "Unrecognized or changed approved primary transformation method."
            )

        new_gain = None
        gain_method = approved.get("gain_method", "lossless" if gain is not None else None)

        if gain is not None:
            if gain_method == "lossless":
                new_gain = transform_jpeg(gain, operation, workspace)
            elif (
                gain_method == "reencode"
                and approved.get("gain_quality") == GAIN_REENCODE_QUALITY
            ):
                new_gain = reencode_gainmap(
                    gain, operation, workspace
                )
            else:
                raise GainMapError(
                    "Unrecognized or changed approved gain-map method."
                )

            if approved.get("iso_xmp_reconciled"):
                if inspected.iso_xmp_reconcile_values is None:
                    raise GainMapError(
                        "Approved ISO/XMP reconciliation no longer matches the source."
                    )
                new_gain = reconcile_gain_xmp(
                    new_gain, inspected.iso_xmp_reconcile_values
                )

        comparisons = []
        if primary_method == "lossless":
            comparisons.append((base, new_base))

        if gain is not None and gain_method == "lossless":
            comparisons.append((gain, new_gain))

        for original, transformed in comparisons:
            restored = transform_jpeg(
                transformed, INVERSE[operation],
                workspace, "none",
            )

            expected = transform_jpeg(
                original, "identity", workspace, "none"
            )

            actual = transform_jpeg(
                restored, "identity", workspace, "none"
            )

            if actual != expected:
                raise GainMapError(
                    "JPEG coefficient equivalence verification failed."
                )

        new_base = normalize_primary(
            new_base, operation,
            *approved["base_dimensions"],
            orientation, workspace,
        )

        old_gain_len = len(gain) if gain is not None else 0
        result = rebuild(new_base, new_gain, old_gain_len, video, layout=layout)

        if samsung_sef:
            from kim_samsung_sef import SEFError, assemble_samsung_hdr
            try:
                core_end, _ = scan(result)
                core_primary = result[:core_end]
                core_gain = result[core_end:len(result) - len(layout.sef_suffix)]
                result = assemble_samsung_hdr(
                    data, core_primary, core_gain, scan_jpeg=scan
                )
            except SEFError as exc:
                raise GainMapError(f"Samsung SEF reconstruction failed: {exc}") from exc

        verify(result, approved)

        if digest(protected_read(source)) != approved["source_sha256"]:
            raise GainMapError("HDR source changed during transformation.")

        checkpoint()

        Path(output).write_bytes(result)

        verify(Path(output).read_bytes(), approved)

        checkpoint()
