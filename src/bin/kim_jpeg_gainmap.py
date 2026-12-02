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


def mp_index(data, segments):
    s = locate(data, segments, 0xe2, MPF, True)
    t = s.payload + len(MPF)
    b = data[t:s.end]

    order = {b"MM": ">", b"II": "<"}.get(b[:2])

    if order is None or len(b) != 82:
        raise GainMapError("Unsupported MPF index layout.")

    def unpack(fmt, offset):
        size = struct.calcsize(order + fmt)

        if offset < 0 or offset + size > len(b):
            raise GainMapError("Invalid MPF offset.")

        return struct.unpack_from(order + fmt, b, offset)

    if unpack("HIH", 2) != (42, 8, 3):
        raise GainMapError("Unsupported MPF header.")

    tags = {}

    for i in range(3):
        pos = 10 + 12*i
        tag, kind, count = unpack("HHI", pos)

        if tag in tags:
            raise GainMapError("Duplicate MPF tag.")

        tags[tag] = (kind, count, pos+8)

    if (
        set(tags) != {0xb000, 0xb001, 0xb002}
        or unpack("I", 46)[0] != 0
    ):
        raise GainMapError("Unsupported MPF tags.")

    kind, count, pos = tags[0xb000]

    if (kind, count, b[pos:pos+4]) != (7, 4, b"0100"):
        raise GainMapError("Unsupported MPF version.")

    kind, count, pos = tags[0xb001]

    if (kind, count, unpack("I", pos)[0]) != (4, 1, 2):
        raise GainMapError("Expected exactly two MP images.")

    kind, count, pos = tags[0xb002]

    if (kind, count, unpack("I", pos)[0]) != (7, 32, 50):
        raise GainMapError("Unsupported MPF entry table.")

    a = unpack("IIIHH", 50)
    g = unpack("IIIHH", 66)

    if (
        a[0], a[2], a[3], a[4],
        g[0], g[3], g[4],
    ) != (0x030000, 0, 0, 0, 0, 0, 0):
        raise GainMapError("Unsupported auxiliary image attributes.")

    return s, t, order, a, g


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


def split_components(data):
    """Return the primary JPEG, HDR gain map and optional MP4."""

    end, segments = scan(data)
    _, t, _, primary_entry, gain_entry = mp_index(
        data, segments
    )

    gain_length = gain_entry[1]
    gain_end = end + gain_length

    if (
        primary_entry[1] <= 0
        or primary_entry[1] > end
        or gain_length <= 0
        or t + gain_entry[2] != end
        or gain_end > len(data)
    ):
        raise GainMapError(
            "MPF references disagree with JPEG boundaries."
        )

    base = data[:end]
    gain = data[end:gain_end]
    video = data[gain_end:]

    if scan(gain)[0] != len(gain):
        raise GainMapError(
            "MPF gain-map length does not match JPEG boundaries."
        )

    _validate_motion_video(video)
    return base, gain, video


def split(data):
    base, gain, _ = split_components(data)
    return base, gain


def motion_video(data):
    return split_components(data)[2]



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
    root = xml_root(packet)

    directories = list(root.iter(CONTAINER + "Directory"))

    if len(directories) != 1:
        raise GainMapError(
            "Missing or ambiguous HDR XMP directory."
        )

    directory_node = directories[0]
    sequences = list(directory_node.iter(RDF + "Seq"))

    if len(sequences) != 1:
        raise GainMapError(
            "Unsupported HDR directory structure."
        )

    items = list(sequences[0].iter(CONTAINER + "Item"))

    if len(items) != (3 if motion_length else 2):
        raise GainMapError(
            "Unsupported HDR auxiliary item count."
        )

    expected = (
        ("Primary", "image/jpeg"),
        ("GainMap", "image/jpeg"),
    ) + (
        (("MotionPhoto", "video/mp4"),)
        if motion_length else ()
    )

    for index, item in enumerate(items):
        semantic, mime = expected[index]

        if (
            item.attrib.get(ITEM + "Semantic") != semantic
            or item.attrib.get(ITEM + "Mime") != mime
        ):
            raise GainMapError(
                "Unsupported HDR XMP item semantics."
            )

        length = item.attrib.get(ITEM + "Length")

        if index == 0:
            if length not in (None, "0"):
                raise GainMapError(
                    "Invalid primary XMP item length."
                )
        elif index == 1:
            if length != str(gain_length):
                raise GainMapError(
                    "Gain-map XMP length is invalid."
                )
        elif length != str(motion_length):
            raise GainMapError(
                "Motion Photo XMP video length is invalid."
            )

        padding = item.attrib.get(ITEM + "Padding")

        if padding not in (None, "0"):
            raise GainMapError(
                "Unsupported HDR XMP item padding."
            )

    return s, packet


def iso_parameters(data):
    """Supported ISO v0 independent-rational representation."""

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

        return n/d

    low = fraction()
    high = fraction()

    values = []

    for _ in range(channels):
        minimum = fraction(True)
        maximum = fraction(True)
        gamma = fraction()
        offset_sdr = fraction(True)
        offset_hdr = fraction(True)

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

    if not 0 <= low <= high <= 32:
        raise GainMapError("Invalid ISO HDR capacity.")

    return values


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


def check_app_segments(data, segments, primary):
    """Refuse auxiliary metadata that this implementation cannot relocate."""

    allowed = {
        0xe0: (JFIF,),
        0xe1: (XMP, EXIF, EXTENDED_XMP),
        0xe2: (ICC, ISO, MPF),
        0xeb: (b"JP\0",) if primary else (),
    }

    for s in segments:
        if 0xe0 <= s.marker <= 0xef:
            if not any(
                data.startswith(prefix, s.payload, s.end)
                for prefix in allowed.get(s.marker, ())
            ):
                raise GainMapError(
                    "Unqualified JPEG application metadata."
                )

            if s.marker == 0xeb:
                p = payload(data, s)

                if (
                    len(p) < 16
                    or p[:4] != b"JP\0\x01"
                    or int.from_bytes(p[8:12], "big") + 8 != len(p)
                    or b"c2pa" not in p.lower()
                ):
                    raise GainMapError(
                        "Unsupported APP11/JUMBF metadata."
                    )

            if s.marker == 0xe0:
                p = payload(data, s)

                if len(p) != 14 or p[-2:] != b"\0\0":
                    raise GainMapError(
                        "Embedded JFIF thumbnail is unsupported."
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


def inspect_container(data):
    base, gain, video = split_components(data)
    bs = scan(base)[1]
    gs = scan(gain)[1]

    check_app_segments(base, bs, True)
    check_app_segments(gain, gs, False)

    primary_iso = payload(
        base, locate(base, bs, 0xe2, ISO), ISO
    )

    gain_iso = payload(
        gain, locate(gain, gs, 0xe2, ISO), ISO
    )

    primary_xmp = directory(base, bs, len(gain), len(video))

    gain_xmp = payload(
        gain, locate(gain, gs, 0xe1, XMP), XMP
    )

    if (
        (primary_iso is None) != (gain_iso is None)
        or bool(primary_xmp) != bool(gain_xmp)
        or (gain_iso is None and gain_xmp is None)
    ):
        raise GainMapError("Incomplete or unknown gain-map representation.")

    iso_values = None
    xmp_values = None

    if gain_iso is not None:
        if primary_iso != b"\0\0\0\0":
            raise GainMapError("Unsupported primary ISO version.")

        iso_values = iso_parameters(gain_iso)

    if gain_xmp is not None:
        xmp_values = xmp_parameters(gain_xmp)

    if iso_values is not None and xmp_values is not None:
        if not all(
            math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-6)
            for channel in iso_values
            for a, b in zip(channel, xmp_values)
        ):
            raise GainMapError("Conflicting ISO and XMP gain-map parameters.")

    extension_segments = [
        s for s in bs
        if s.marker == 0xe1
        and base.startswith(
            EXTENDED_XMP, s.payload, s.end
        )
    ]

    if extension_segments:
        regular_xmp = payload(
            base, locate(base, bs, 0xe1, XMP), XMP
        )

        if not regular_xmp or b"HasExtendedXMP" not in regular_xmp:
            raise GainMapError(
                "Extended XMP has no primary packet reference."
            )

        # Extended XMP must be complete and linked.
        import re as _re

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

        import hashlib as _hashlib

        if _hashlib.md5(content).hexdigest().upper().encode() != guid:
            raise GainMapError(
                "Extended XMP checksum mismatch."
            )

    if gain_iso is not None and gain_xmp is not None:
        representation = "Dual ISO/XMP"
    elif gain_iso is not None:
        representation = "ISO 21496-1"
    else:
        representation = "Ultra HDR XMP"

    bh = header(base)
    gh = header(gain)

    validate_gainmap_geometry(bh, gh)

    return base, gain, representation, bh, gh


def metadata_signature(base, gain, motion_length=0):
    """Preserved payloads, excluding the relocated MPF and EXIF geometry."""

    values = []

    for index, stream in enumerate((base, gain)):
        _, segments = scan(stream)

        for s in segments:
            if s.marker not in range(0xe0, 0xf0):
                continue

            p = payload(stream, s)

            if p.startswith((MPF, EXIF)):
                continue

            if s.marker == 0xeb and p.startswith(b"JP\0"):
                continue

            if index == 0 and p.startswith(XMP):
                info = directory(base, segments, len(gain), motion_length)

                if info:
                    _, packet = info

                    p = re.sub(
                        rb'(\b[\w.-]+:Length\s*=\s*["\'])'
                        rb'\d+(["\'])',
                        rb'\g<1>GAIN_LENGTH\g<2>',
                        packet,
                    )

            values.append((index, s.marker, digest(p)))

    return sorted(values)


def plan(source, operation, reported_auxiliary=False):
    data = protected_read(source)
    end, segments = scan(data)

    has_markers = any(
        locate(data, segments, marker, prefix) is not None
        for marker, prefix in ((0xe2, MPF), (0xe2, ISO))
    )

    if end == len(data) and not has_markers:
        if reported_auxiliary:
            raise GainMapError(
                "Cannot safely preserve this auxiliary JPEG metadata."
            )

        return None

    base, gain, representation, bh, gh = inspect_container(data)
    video = motion_video(data)

    eligible, detail = is_perfect_mcu_alignment(
        operation,
        bh.width, bh.height,
        bh.mcu_width, bh.mcu_height,
    )

    if not eligible:
        raise GainMapError(
            "Primary JPEG cannot be transformed losslessly: " + detail
        )

    gain_eligible, gain_detail = is_perfect_mcu_alignment(
        operation,
        gh.width, gh.height,
        gh.mcu_width, gh.mcu_height,
    )

    gain_method = "lossless" if gain_eligible else "reencode"

    if gain_method == "reencode":
        # Gain-side EXIF and MPF may contain their own geometry or
        # relative references. Do not copy those structures unchanged
        # into a re-encoded image.
        for segment in scan(gain)[1]:
            if segment.marker not in range(0xe0, 0xf0):
                continue

            p = payload(gain, segment)

            if p.startswith((EXIF, MPF)):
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
        if s.marker == 0xeb
        and base.startswith(b"JP\0", s.payload, s.end)
    ]

    return {
        "c2pa_removed": bool(c2pa_segments),
        "representation": representation,
        "operation": operation,
        "motion_length": len(video),
        "motion_sha256": digest(video) if video else None,
        "gain_method": gain_method,
        "gain_quality": 95 if gain_method == "reencode" else None,
        "source_sha256": digest(data),
        "base_dimensions": target(bh),
        "gain_dimensions": target(gh),
        "metadata": [
            list(v) for v in metadata_signature(
            base, gain, len(video)
        )
        ],
    }


def rebuild(base, gain, old_gain_length, video=b''):
    end, segments = scan(base)

    if end != len(base) or scan(gain)[0] != len(gain):
        raise GainMapError("Incomplete transformed JPEG.")

    info = directory(base, segments, old_gain_length, len(video))

    if info:
        s, packet = info

        pattern = (
            rb'(?<=\s)([A-Za-z_][\w.-]*:Length\s*=\s*)'
            rb'(["\'])'
            + str(old_gain_length).encode()
            + rb'\2'
        )

        packet, count = re.subn(
            pattern,
            lambda m: (
                m[1] + m[2] + str(len(gain)).encode() + m[2]
            ),
            packet,
        )

        if count != 1:
            raise GainMapError("Ambiguous gain-map XMP length.")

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
    _, t, order, _, _ = mp_index(base, segments)

    result = bytearray(base)

    struct.pack_into(order+"I", result, t+54, len(base))

    struct.pack_into(
        order+"II", result,
        t+70, len(gain), len(base)-t,
    )

    result = bytes(result) + gain + video

    inspect_container(result)

    return result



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

        if p.startswith((EXIF, MPF)):
            raise GainMapError(
                "Gain-side EXIF or MPF metadata cannot be safely "
                "relocated by the re-encoding fallback."
            )

        application.append(data[segment.start:segment.end])

    encoded = _magick_gain(
        data,
        [
            *_GAIN_D4_MAGICK[operation],
            "-strip",
            "-quality",
            str(GAIN_REENCODE_QUALITY),
            "jpeg:-",
        ],
        workspace,
        "gain-input.jpg",
    )

    encoded_end, encoded_segments = scan(encoded)

    if encoded_end != len(encoded):
        raise GainMapError(
            "Re-encoded gain map has an unexpected trailer."
        )

    # Remove encoder-generated APP metadata and restore the
    # qualified source APP segments, including gain-map XMP,
    # ISO parameters, and applicable ICC information.
    for segment in reversed(encoded_segments):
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
            "Reconstructed gain-map JPEG is incomplete."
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
    base, gain, representation, bh, gh = inspect_container(data)
    video = motion_video(data)

    if (
        len(video) != approved.get("motion_length", 0)
        or (
            digest(video) if video else None
        ) != approved.get("motion_sha256")
    ):
        raise GainMapError(
            "Motion Photo video preservation verification failed."
        )

    if any(
        s.marker == 0xeb
        for stream in (base, gain)
        for s in scan(stream)[1]
    ):
        raise GainMapError(
            "C2PA or unqualified APP11 metadata remains in the output."
        )

    if (
        representation != approved["representation"]
        or [bh.width, bh.height] != approved["base_dimensions"]
        or [gh.width, gh.height] != approved["gain_dimensions"]
        or [
            list(v) for v in metadata_signature(
            base, gain, len(video)
        )
        ] != approved["metadata"]
    ):
        raise GainMapError("HDR preservation verification failed.")


def execute(source, output, approved, orientation):
    data = protected_read(source)

    if digest(data) != approved["source_sha256"]:
        raise GainMapError("HDR source changed since review.")

    base, gain, _, _, _ = inspect_container(data)
    video = motion_video(data)
    operation = approved["operation"]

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
        _, segments = scan(base)

        manifests = [
            s for s in segments
            if s.marker == 0xeb
            and base.startswith(b"JP\0", s.payload, s.end)
        ]

        if not manifests:
            raise GainMapError(
                "Approved C2PA removal no longer matches the source."
            )

        for s in reversed(manifests):
            base = base[:s.start] + base[s.end:]

    with tempfile.TemporaryDirectory(
        prefix=".kimng-hdr.", dir=Path(output).parent
    ) as workspace:

        new_base = transform_jpeg(base, operation, workspace)

        gain_method = approved.get("gain_method", "lossless")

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

        comparisons = [(base, new_base)]

        if gain_method == "lossless":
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

        result = rebuild(new_base, new_gain, len(gain), video)

        verify(result, approved)

        if digest(protected_read(source)) != approved["source_sha256"]:
            raise GainMapError("HDR source changed during transformation.")

        checkpoint()

        Path(output).write_bytes(result)

        verify(Path(output).read_bytes(), approved)

        checkpoint()
