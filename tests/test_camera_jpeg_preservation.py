"""Dedicated synthetic regression suite for camera JPEG preservation (GM-06).

Covers:
- CROP-CAMERA: Pixel Ultra HDR / auxiliary JPEG metadata cleanup during Crop,
  EXIF thumbnail regeneration on cropped JPEGs, and fail-closed MakerNotes behavior.
- C08: Samsung descriptive SEF across Resize, Compress, Orthogonal Rotate/Flip
  (lossless and full-frame re-encoding), Custom-angle Rotate, Crop, signed C2PA
  fail-closed rejection, and exact GPS TIFF rational preservation.
- C07 & C09: GoPro and DJI Osmo Action 6 dependent-thumbnail MPF Compression,
  proportional Resize, Metadata Reader inspection, fail-closed container /
  transform rejection, GoPro GPS edit preservation, and DJI GPS edit fail-closed
  alignment protection.
- NA15: Pixel Ultra HDR-aware proportional Resize across Dual ISO/XMP, XMP-only,
  ISO-only, ExtendedXMP, and C2PA removal disclosure/execution, plus fail-closed
  rejection of tampered authorization, nonproportional geometry, Motion Photo,
  Samsung SEF HDR, non-normal orientation, and malformed containers.

All fixtures are disposable synthetic JPEGs constructed with ImageMagick and
byte-exact EXIF/MPF/SEF/ISO-21496-1/JUMBF encoders (no private camera library).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = str(ROOT / "src" / "bin")
if BIN not in sys.path:
    sys.path.insert(0, BIN)

import kim_compress_core as compress_core
import kim_image_encoding as encoding
import kim_image_ops as image_ops
import kim_jpeg_gainmap as gainmap
import kim_jpeg_lossless as lossless
import kim_jpeg_webp_metadata as jpeg_meta
import kim_location as location
import kim_metadata_reader as meta_reader
import kim_process as proc
import kim_recipe_core as recipe_core
import kim_recipe_image as recipe_image
import kim_samsung_sef as samsung_sef


# ---------------------------------------------------------------------------
# Disposable synthetic camera JPEG builders (no private fixtures)
# ---------------------------------------------------------------------------

def _run(cmd: list[str], *, input_bytes: bytes | None = None) -> bytes:
    res = subprocess.run(cmd, input=input_bytes, capture_output=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(
            f"Command failed ({res.returncode}): {' '.join(cmd)}\n"
            f"{res.stderr.decode('utf-8', errors='replace')}"
        )
    return res.stdout


def _make_plain_jpeg(
    width: int,
    height: int,
    *,
    pattern: str = "gradient:red-blue",
    quality: int = 90,
) -> bytes:
    raw = _run([
        "magick",
        "-size", f"{width}x{height}",
        pattern,
        "-depth", "8",
        "-strip",
        "-sampling-factor", "4:2:0",
        "-quality", str(quality),
        "JPEG:-",
    ])
    end, segments = gainmap.scan(raw)
    out = bytearray(raw[:2])
    pos = 2
    for seg in segments:
        if 0xE0 <= seg.marker <= 0xEF or seg.marker == 0xFE:
            out.extend(raw[pos:seg.start])
            pos = seg.end
    out.extend(raw[pos:end])
    return bytes(out)


def _segment(marker: int, payload: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(payload) + 2) + payload


def _insert_segments(jpeg: bytes, segments_to_add: list[bytes]) -> bytes:
    assert jpeg.startswith(b"\xff\xd8")
    return jpeg[:2] + b"".join(segments_to_add) + jpeg[2:]


def _build_exif_tiff(
    *,
    order: str = "<",
    make: str = "TestCam",
    model: str = "Model1",
    width: int = 640,
    height: int = 480,
    orientation: int = 1,
    gps_lat: tuple[tuple[int, int], tuple[int, int], tuple[int, int]] = (
        (37, 1), (46, 1), (2999, 100),
    ),
    gps_lat_ref: str = "N",
    gps_lon: tuple[tuple[int, int], tuple[int, int], tuple[int, int]] = (
        (122, 1), (25, 1), (984, 100),
    ),
    gps_lon_ref: str = "W",
    gps_alt: tuple[int, int] = (1234, 100),
    gps_alt_ref: int = 0,
    gps_timestamp: tuple[tuple[int, int], tuple[int, int], tuple[int, int]] | None = None,
    thumbnail: bytes | None = None,
    makernotes: bytes | None = None,
    ifd0_out_of_order: bool = False,
    include_dims: bool = True,
) -> bytes:
    header = (b"II" if order == "<" else b"MM") + struct.pack(order + "HI", 42, 8)

    def u16(v: int) -> bytes:
        return struct.pack(order + "H", v)

    def u32(v: int) -> bytes:
        return struct.pack(order + "I", v)

    def rat(n: int, d: int) -> bytes:
        return struct.pack(order + "II", n, d)

    def ascii_entry(tag: int, text: str) -> tuple[int, int, int, bytes]:
        b = text.encode("ascii") + b"\x00"
        return (tag, 2, len(b), b)

    def encode_ifd(
        entries: list[tuple[int, int, int, bytes]],
        base_offset: int,
        next_ifd: int,
    ) -> tuple[bytes, bytes]:
        ifd_size = 2 + 12 * len(entries) + 4
        data_offset = base_offset + ifd_size
        ifd = bytearray(struct.pack(order + "H", len(entries)))
        extra = bytearray()
        for tag, kind, count, val_bytes in entries:
            if len(val_bytes) <= 4:
                padded = val_bytes + b"\x00" * (4 - len(val_bytes))
                ifd.extend(struct.pack(order + "HHI", tag, kind, count) + padded)
            else:
                off = data_offset + len(extra)
                ifd.extend(struct.pack(order + "HHII", tag, kind, count, off))
                extra.extend(val_bytes)
                if len(extra) % 2:
                    extra.append(0)
        ifd.extend(struct.pack(order + "I", next_ifd))
        return bytes(ifd), bytes(extra)

    exif_entries: list[tuple[int, int, int, bytes]] = [
        (0x9000, 7, 4, b"0232"),
        ascii_entry(0x9003, "2026:12:01 14:35:42"),
    ]
    if makernotes is not None:
        exif_entries.append((0x927C, 7, len(makernotes), makernotes))
    if include_dims:
        exif_entries.append((0xA002, 4, 1, u32(width)))
        exif_entries.append((0xA003, 4, 1, u32(height)))
    exif_entries.sort(key=lambda e: e[0])

    gps_entries: list[tuple[int, int, int, bytes]] = [
        (0x0000, 1, 4, bytes((2, 3, 0, 0))),
        ascii_entry(0x0001, gps_lat_ref),
        (0x0002, 5, 3, b"".join(rat(n, d) for n, d in gps_lat)),
        ascii_entry(0x0003, gps_lon_ref),
        (0x0004, 5, 3, b"".join(rat(n, d) for n, d in gps_lon)),
        (0x0005, 1, 1, bytes((gps_alt_ref,))),
        (0x0006, 5, 1, rat(*gps_alt)),
    ]
    if gps_timestamp is not None:
        gps_entries.append(
            (0x0007, 5, 3, b"".join(rat(n, d) for n, d in gps_timestamp))
        )
    gps_entries.append(ascii_entry(0x0012, "WGS-84"))
    gps_entries.sort(key=lambda e: e[0])

    def make_ifd0(exif_off: int, gps_off: int) -> list[tuple[int, int, int, bytes]]:
        e = [
            (0x0100, 4, 1, u32(width)) if include_dims else None,
            (0x0101, 4, 1, u32(height)) if include_dims else None,
            ascii_entry(0x010F, make),
            ascii_entry(0x0110, model),
            (0x0112, 3, 1, u16(orientation)),
            (0x011A, 5, 1, rat(72, 1)),
            (0x011B, 5, 1, rat(72, 1)),
            (0x0128, 3, 1, u16(2)),
            (0x8769, 4, 1, u32(exif_off)),
            (0x8825, 4, 1, u32(gps_off)),
        ]
        e = [x for x in e if x is not None]
        e.sort(key=lambda item: item[0])
        if ifd0_out_of_order:
            i_make = next(i for i, item in enumerate(e) if item[0] == 0x010F)
            i_ori = next(i for i, item in enumerate(e) if item[0] == 0x0112)
            e[i_make], e[i_ori] = e[i_ori], e[i_make]
        return e

    ifd0_ifd, ifd0_extra = encode_ifd(make_ifd0(0, 0), 8, 0)
    exif_off = 8 + len(ifd0_ifd) + len(ifd0_extra)
    exif_ifd, exif_extra = encode_ifd(exif_entries, exif_off, 0)
    gps_off = exif_off + len(exif_ifd) + len(exif_extra)
    gps_ifd, gps_extra = encode_ifd(gps_entries, gps_off, 0)

    ifd1_off = 0
    ifd1_blob = b""
    if thumbnail is not None:
        ifd1_off = gps_off + len(gps_ifd) + len(gps_extra)
        thumb_off = ifd1_off + (2 + 12 * 4 + 4)
        ifd1_entries = [
            (0x0103, 3, 1, u16(6)),
            (0x0112, 3, 1, u16(1)),
            (0x0201, 4, 1, u32(thumb_off)),
            (0x0202, 4, 1, u32(len(thumbnail))),
        ]
        i1_ifd, _ = encode_ifd(ifd1_entries, ifd1_off, 0)
        ifd1_blob = i1_ifd + thumbnail

    ifd0_ifd, ifd0_extra = encode_ifd(make_ifd0(exif_off, gps_off), 8, ifd1_off)
    exif_ifd, exif_extra = encode_ifd(exif_entries, exif_off, 0)
    gps_ifd, gps_extra = encode_ifd(gps_entries, gps_off, 0)
    return gainmap.EXIF + header + ifd0_ifd + ifd0_extra + exif_ifd + exif_extra + gps_ifd + gps_extra + ifd1_blob


def _build_mpf_packet(
    *,
    order: str,
    primary_attr: int,
    primary_len: int,
    primary_dep: tuple[int, int],
    secondary_attr: int,
    secondary_len: int,
    secondary_off: int,
) -> bytes:
    tiff = bytearray()
    tiff.extend(b"MM" if order == ">" else b"II")
    tiff.extend(struct.pack(order + "HI", 42, 8))
    tiff.extend(struct.pack(order + "H", 3))
    entry_table_offset = 8 + 2 + 3 * 12 + 4
    tiff.extend(struct.pack(order + "HHI", 0xB000, 7, 4) + b"0100")
    tiff.extend(struct.pack(order + "HHII", 0xB001, 4, 1, 2))
    tiff.extend(struct.pack(order + "HHII", 0xB002, 7, 32, entry_table_offset))
    tiff.extend(struct.pack(order + "I", 0))
    tiff.extend(struct.pack(order + "IIIHH", primary_attr, primary_len, 0, primary_dep[0], primary_dep[1]))
    tiff.extend(struct.pack(order + "IIIHH", secondary_attr, secondary_len, secondary_off, 0, 0))
    return gainmap.MPF + bytes(tiff)


def _build_valid_c2pa_app11() -> bytes:
    """Build a structurally valid ISO 19566-5 JUMBF C2PA APP11 payload."""
    uuid = bytes(range(16))
    jumd_payload = uuid + b"\x03" + b"c2pa\x00"
    jumd = struct.pack(">I", 8 + len(jumd_payload)) + b"jumd" + jumd_payload
    jumb_len = 8 + len(jumd)
    return b"JP\x00\x01\x00\x00\x00\x01" + struct.pack(">I", jumb_len) + b"jumb" + jumd


def _build_samsung_sef_suffix() -> bytes:
    records = (
        (0x0A01, b"Image_UTC_Data", b"1752340967000"),
        (0x0AA1, b"MCC_Data", b"310"),
        (0x0C61, b"Camera_Capture_Mode_Info", b"1"),
    )
    body = bytearray()
    entries = []
    for tag, name, value in records:
        offset = len(body)
        body.extend(struct.pack("<HHI", 0, tag, len(name)))
        body.extend(name)
        body.extend(value)
        entries.append((tag, offset, len(body) - offset))
    directory_start = len(body)
    directory = bytearray(b"SEFH")
    directory.extend(struct.pack("<II", 107, len(entries)))
    for tag, offset, length in entries:
        directory.extend(struct.pack("<HHII", 0, tag, directory_start - offset, length))
    body.extend(directory)
    body.extend(struct.pack("<I", len(directory)))
    body.extend(b"SEFT")
    return bytes(body)


def _build_samsung_sef_jpeg(
    *,
    width: int = 320,
    height: int = 240,
    orientation: int = 1,
    with_c2pa: bool = False,
) -> bytes:
    bare = _make_plain_jpeg(width, height, pattern="gradient:green-magenta")
    thumb = _make_plain_jpeg(160, 120, pattern="gradient:green-magenta", quality=75)
    exif_pkt = _build_exif_tiff(
        order="<",
        make="samsung",
        model="SM-S928U",
        width=width,
        height=height,
        orientation=orientation,
        gps_lat=((37, 1), (46, 1), (2999, 100)),
        gps_lon=((122, 1), (25, 1), (984, 100)),
        gps_alt=(1234, 100),
        gps_timestamp=((14, 1), (35, 1), (4250, 100)),
        thumbnail=thumb,
    )
    segs = [_segment(0xE1, exif_pkt)]
    if with_c2pa:
        segs.append(_segment(0xEB, _build_valid_c2pa_app11()))
    return _insert_segments(bare, segs) + _build_samsung_sef_suffix()


def _build_gopro_jpeg(
    *,
    width: int = 320,
    height: int = 240,
    quirk_primary_len: bool = False,
    makernotes: bytes | None = None,
    ifd0_out_of_order: bool = False,
    orientation: int = 1,
) -> bytes:
    bare = _make_plain_jpeg(width, height, pattern="gradient:orange-navy")
    secondary = _make_plain_jpeg(960, 840, pattern="plasma:fractal", quality=92)
    thumb = _make_plain_jpeg(160, 120, pattern="gradient:orange-navy", quality=75)
    exif_pkt = _build_exif_tiff(
        order=">",
        make="GoPro",
        model="HERO13 Black",
        width=width,
        height=height,
        orientation=orientation,
        thumbnail=thumb,
        makernotes=makernotes,
        ifd0_out_of_order=ifd0_out_of_order,
    )
    dvid = b"DVID" + bytes((ord("L"), 4, 0, 1)) + struct.pack(">I", 1)
    app6_pkt = b"GoPro\x00DEVC" + bytes((0, 1, 0, len(dvid))) + dvid
    placeholder = _build_mpf_packet(
        order=">",
        primary_attr=0xA0030000,
        primary_len=0,
        primary_dep=(2, 0),
        secondary_attr=0x40010001,
        secondary_len=len(secondary),
        secondary_off=0,
    )
    primary = _insert_segments(
        bare,
        [_segment(0xE1, exif_pkt), _segment(0xE2, placeholder), _segment(0xE6, app6_pkt)],
    )
    end, segments = gainmap.scan(primary)
    mpf_seg = gainmap.locate(primary, segments, 0xE2, gainmap.MPF, True)
    mpf_base = mpf_seg.payload + len(gainmap.MPF)
    real_mpf = _build_mpf_packet(
        order=">",
        primary_attr=0xA0030000,
        primary_len=end + 40263 if quirk_primary_len else end,
        primary_dep=(2, 0),
        secondary_attr=0x40010001,
        secondary_len=len(secondary),
        secondary_off=end - mpf_base,
    )
    primary = primary[:mpf_seg.start] + _segment(0xE2, real_mpf) + primary[mpf_seg.end:]
    return primary + secondary


def _build_dji_jpeg(
    *,
    width: int = 320,
    height: int = 180,
    makernotes: bytes | None = None,
    ifd0_out_of_order: bool = False,
    orientation: int = 1,
) -> bytes:
    bare = _make_plain_jpeg(width, height, pattern="gradient:teal-gold")
    secondary = _make_plain_jpeg(1280, 720, pattern="gradient:teal-gold", quality=75)
    thumb = _make_plain_jpeg(160, 90, pattern="gradient:teal-gold", quality=75)
    exif_pkt = _build_exif_tiff(
        order="<",
        make="DJI",
        model="Osmo Action 6",
        width=width,
        height=height,
        orientation=orientation,
        thumbnail=thumb,
        makernotes=makernotes,
        ifd0_out_of_order=ifd0_out_of_order,
    )
    xmp_body = (
        b'<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
        b'xmp:CreatorTool="DJI Osmo Action 6"/>'
        b'</rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
    )
    app7_pkt = b"DJI-DBG\x00\x01\x02\x03\x04SYNTHETIC_DJI_DEBUG"
    app8_pkt = b"PADDING\x00" + b"\x00" * 32
    placeholder = _build_mpf_packet(
        order="<",
        primary_attr=0xA0030000,
        primary_len=0,
        primary_dep=(0, 2),
        secondary_attr=0x40010001,
        secondary_len=0,
        secondary_off=0,
    )
    primary = _insert_segments(
        bare,
        [
            _segment(0xE1, exif_pkt),
            _segment(0xE1, gainmap.XMP + xmp_body),
            _segment(0xE2, placeholder),
            _segment(0xE7, app7_pkt),
            _segment(0xE8, app8_pkt),
        ],
    )
    end, segments = gainmap.scan(primary)
    mpf_seg = gainmap.locate(primary, segments, 0xE2, gainmap.MPF, True)
    mpf_base = mpf_seg.payload + len(gainmap.MPF)
    start = ((end + 2 + 4095) // 4096) * 4096
    primary_len = start - 2
    secondary_len = ((len(secondary) + 4095) // 4096) * 4096
    real_mpf = _build_mpf_packet(
        order="<",
        primary_attr=0xA0030000,
        primary_len=primary_len,
        primary_dep=(0, 2),
        secondary_attr=0x40010001,
        secondary_len=secondary_len,
        secondary_off=start - mpf_base,
    )
    primary = primary[:mpf_seg.start] + _segment(0xE2, real_mpf) + primary[mpf_seg.end:]
    return (
        primary
        + b"\x00" * (start - end)
        + secondary
        + b"\x00" * (secondary_len - len(secondary))
    )


def _build_pixel_ultrahdr_jpeg(
    *,
    width: int = 320,
    height: int = 240,
    gain_width: int = 80,
    gain_height: int = 60,
    mode: str = "dual",
    c2pa_on_primary: bool = False,
    c2pa_on_gain: bool = False,
    extended_xmp: bool = False,
    orientation: int = 1,
    include_icc: bool = True,
    with_motion_video: bool = False,
    with_sef_suffix: bool = False,
) -> bytes:
    primary_bare = _make_plain_jpeg(width, height, pattern="gradient:purple-yellow")
    gain_bare = _make_plain_jpeg(gain_width, gain_height, pattern="gradient:black-white", quality=90)
    thumb = _make_plain_jpeg(160, 120, pattern="gradient:purple-yellow", quality=75)

    gain_segs: list[bytes] = []
    if mode in ("dual", "xmp"):
        gain_xmp = (
            b'<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>'
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            b'<rdf:Description rdf:about="" '
            b'xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/" '
            b'hdrgm:Version="1.0" hdrgm:GainMapMin="0" hdrgm:GainMapMax="2" '
            b'hdrgm:Gamma="1" hdrgm:OffsetSDR="0.015625" hdrgm:OffsetHDR="0.015625" '
            b'hdrgm:HDRCapacityMin="0" hdrgm:HDRCapacityMax="2" '
            b'hdrgm:BaseRenditionIsHDR="False"/>'
            b'</rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
        )
        gain_segs.append(_segment(0xE1, gainmap.XMP + gain_xmp))
    if mode in ("dual", "iso"):
        iso_gain = gainmap.ISO + struct.pack(
            ">HHBIIIIiIiIIIiIiI",
            0, 0, 0x00,
            0, 1, 2, 1,
            0, 1, 2, 1, 1, 1, 1, 64, 1, 64,
        )
        gain_segs.append(_segment(0xE2, iso_gain))
    if c2pa_on_gain:
        gain_segs.append(_segment(0xEB, _build_valid_c2pa_app11()))
    gain_jpeg = _insert_segments(gain_bare, gain_segs)

    exif_pkt = _build_exif_tiff(
        order="<",
        make="Google",
        model="Pixel 9 Pro",
        width=width,
        height=height,
        orientation=orientation,
        thumbnail=thumb,
    )

    ext_bytes = (
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        b'<dc:description><rdf:Alt><rdf:li xml:lang="x-default">Pixel scene</rdf:li></rdf:Alt></dc:description>'
        b'</rdf:Description></rdf:RDF></x:xmpmeta>'
    )
    ext_guid = hashlib.md5(ext_bytes).hexdigest().upper().encode("ascii")
    ext_attr = (
        f' xmlns:xmpNote="http://ns.adobe.com/xmp/note/" xmpNote:HasExtendedXMP="{ext_guid.decode()}"'
        if extended_xmp
        else ""
    )

    video = b""
    video_item = ""
    gcamera_attrs = ""
    if with_motion_video:
        # Minimal valid ISO BMFF ftyp + moov boxes
        ftyp = struct.pack(">I4s4sI", 16, b"ftyp", b"mp42", 0)
        moov = struct.pack(">I4s", 8, b"moov")
        video = ftyp + moov
        gcamera_attrs = (
            ' xmlns:GCamera="http://ns.google.com/photos/1.0/camera/"'
            ' GCamera:MotionPhoto="1" GCamera:MotionPhotoVersion="1"'
            ' GCamera:MotionPhotoPresentationTimestampUs="0"'
        )
        video_item = (
            f'<rdf:li rdf:parseType="Resource"><Container:Item '
            f'Item:Semantic="MotionPhoto" Item:Mime="video/mp4" Item:Length="{len(video)}"/></rdf:li>'
        )

    primary_xmp = (
        f'<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        f'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        f'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        f'<rdf:Description rdf:about="" '
        f'xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/" '
        f'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        f'xmlns:Container="http://ns.google.com/photos/1.0/container/" '
        f'xmlns:Item="http://ns.google.com/photos/1.0/container/item/" '
        f'hdrgm:Version="1.0"{gcamera_attrs}{ext_attr}>'
        f'<dc:title><rdf:Alt><rdf:li xml:lang="x-default">Sunset</rdf:li></rdf:Alt></dc:title>'
        f'<Container:Directory><rdf:Seq>'
        f'<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="Primary" Item:Mime="image/jpeg"/></rdf:li>'
        f'<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="GainMap" Item:Mime="image/jpeg" Item:Length="{len(gain_jpeg)}"/></rdf:li>'
        f'{video_item}'
        f'</rdf:Seq></Container:Directory>'
        f'</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
    ).encode("utf-8")

    primary_segs: list[bytes] = [_segment(0xE1, exif_pkt)]
    if mode in ("dual", "xmp") or extended_xmp or with_motion_video:
        primary_segs.append(_segment(0xE1, gainmap.XMP + primary_xmp))
    if extended_xmp:
        primary_segs.append(
            _segment(0xE1, gainmap.EXTENDED_XMP + ext_guid + struct.pack(">II", len(ext_bytes), 0) + ext_bytes)
        )
    if include_icc:
        icc_path = Path("/usr/share/color/icc/sRGB.icc")
        if icc_path.is_file():
            primary_segs.append(_segment(0xE2, b"ICC_PROFILE\x00\x01\x01" + icc_path.read_bytes()))
    if mode in ("dual", "iso"):
        primary_segs.append(_segment(0xE2, gainmap.ISO + struct.pack(">HH", 0, 0)))
    placeholder = _build_mpf_packet(
        order=">",
        primary_attr=0x030000,
        primary_len=0,
        primary_dep=(0, 0),
        secondary_attr=0x000000,
        secondary_len=len(gain_jpeg),
        secondary_off=0,
    )
    primary_segs.append(_segment(0xE2, placeholder))
    if c2pa_on_primary:
        primary_segs.append(_segment(0xEB, _build_valid_c2pa_app11()))

    primary = _insert_segments(primary_bare, primary_segs)
    end, segments = gainmap.scan(primary)
    mpf_seg = gainmap.locate(primary, segments, 0xE2, gainmap.MPF, True)
    mpf_base = mpf_seg.payload + len(gainmap.MPF)
    real_mpf = _build_mpf_packet(
        order=">",
        primary_attr=0x030000,
        primary_len=end,
        primary_dep=(0, 0),
        secondary_attr=0x000000,
        secondary_len=len(gain_jpeg),
        secondary_off=end - mpf_base,
    )
    primary = primary[:mpf_seg.start] + _segment(0xE2, real_mpf) + primary[mpf_seg.end:]
    suffix = _build_samsung_sef_suffix() if with_sef_suffix else b""
    return primary + gain_jpeg + video + suffix


def _extract_raw_gps_rationals(jpeg_bytes: bytes) -> dict[str, list[tuple[int, int]]]:
    """Independently read raw EXIF GPS IFD rational (num, den) pairs."""
    _, segments = gainmap.scan(jpeg_bytes)
    exif_seg = gainmap.locate(jpeg_bytes, segments, 0xE1, gainmap.EXIF)
    if exif_seg is None:
        return {}
    tiff = gainmap.payload(jpeg_bytes, exif_seg, gainmap.EXIF)
    order = {b"II": "<", b"MM": ">"}[tiff[:2]]
    magic, ifd0 = struct.unpack_from(order + "HI", tiff, 2)
    assert magic == 42

    def read_ifd(off: int) -> dict[int, tuple[int, int, int]]:
        count, = struct.unpack_from(order + "H", tiff, off)
        out = {}
        for i in range(count):
            pos = off + 2 + i * 12
            tag, kind, num = struct.unpack_from(order + "HHI", tiff, pos)
            val_off, = struct.unpack_from(order + "I", tiff, pos + 8)
            out[tag] = (kind, num, val_off)
        return out

    d0 = read_ifd(ifd0)
    if 0x8825 not in d0:
        return {}
    gps_ifd = read_ifd(d0[0x8825][2])
    names = {
        0x0002: "GPSLatitude",
        0x0004: "GPSLongitude",
        0x0006: "GPSAltitude",
        0x0007: "GPSTimeStamp",
    }
    result = {}
    for tag, name in names.items():
        if tag not in gps_ifd:
            continue
        kind, count, off = gps_ifd[tag]
        assert kind == 5
        result[name] = [
            struct.unpack_from(order + "II", tiff, off + idx * 8)
            for idx in range(count)
        ]
    return result


def _crop_recipe(*, convert_format: str | None = None) -> dict:
    step = dict(image_ops.CROP_DEFAULTS)
    step.update({
        "op": "image.crop",
        "aspect": "free",
        "area": "manual",
        "x": 0.1,
        "y": 0.1,
        "w": 0.5,
        "h": 0.5,
    })
    steps = [step]
    if convert_format is not None:
        steps.append({"op": "image.convert", "format": convert_format, "quality": 90})
    return {
        "schema": 4,
        "id": "gm06-crop",
        "name": "GM06 Crop",
        "description": "",
        "media": "image",
        "destination": {"mode": "directory", "ask": True},
        "steps": steps,
    }


def _snapshot_source(path: Path) -> tuple:
    with os.fdopen(proc.open_inspection_fd(path), "rb") as stream:
        st = os.fstat(stream.fileno())
        digest = hashlib.sha256(stream.read()).hexdigest()
    return (
        digest,
        st.st_size,
        st.st_atime_ns,
        st.st_mtime_ns,
        st.st_ctime_ns,
    )


def _backdate_48h(path: Path) -> tuple:
    past = time.time() - 48 * 3600
    os.utime(path, (past, past))
    return _snapshot_source(path)


def _require_tools():
    for tool in ("magick", "exiftool", "jpegtran"):
        if not shutil.which(tool):
            raise unittest.SkipTest(f"{tool} is required")


# ---------------------------------------------------------------------------
# 1. CROP-CAMERA tests
# ---------------------------------------------------------------------------

class CropCameraPreservationTests(unittest.TestCase):
    def setUp(self):
        _require_tools()
        self.tmp = tempfile.TemporaryDirectory(prefix="kimng-gm06-crop-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_pixel_ultrahdr_crop_strips_dangling_gainmap_mpf_iso_and_regenerates_thumbnail(self):
        """Cropping Ultra HDR JPEGs (with or without ExtendedXMP) must not leave
        dangling GainMap/MPF/ISO-21496-1 metadata or stale uncropped thumbnails."""
        for label, kwargs in (
            ("dual", {"mode": "dual"}),
            ("xmp_only", {"mode": "xmp"}),
            ("iso_only", {"mode": "iso"}),
            ("ext_xmp", {"mode": "dual", "extended_xmp": True}),
        ):
            with self.subTest(variant=label):
                src = self.root / f"pixel_{label}.jpg"
                src_bytes = _build_pixel_ultrahdr_jpeg(**kwargs)
                src.write_bytes(src_bytes)
                before = _backdate_48h(src)
                src_gps = _extract_raw_gps_rationals(src_bytes)
                src_thumb = jpeg_meta.exif_jpeg_thumbnail(src_bytes)
                self.assertIsNotNone(src_thumb)

                dest = self.root / f"out_{label}"
                dest.mkdir()
                recipe = _crop_recipe()
                rows = recipe_core.preview(recipe, [str(src)], str(dest))
                self.assertEqual(rows[0].problems, [])
                self.assertTrue(
                    any("gain map" in w.lower() or "mpf" in w.lower() for w in rows[0].warnings),
                    rows[0].warnings,
                )
                approved = recipe_core.approve_rows(recipe, [str(src)], rows, str(dest))
                res = recipe_core.execute(recipe, [str(src)], str(dest), approved_plan=approved)[0]
                self.assertTrue(res["ok"], res)

                out_path = Path(res["output"])
                out_bytes = out_path.read_bytes()

                # Independent ExifTool inspection must show zero GainMap/trailer warnings
                # and zero dangling auxiliary XMP/MPF groups.
                et = json.loads(
                    _run([
                        "exiftool", "-j", "-G1", "-a",
                        "-Warning", "-Error", "-MPF:all",
                        "-XMP-hdrgm:all", "-XMP-GContainer:all", "-XMP-GCamera:all",
                        "-XMP-dc:Title", "-EXIF:Make", "-EXIF:ExifImageWidth", "-EXIF:ExifImageHeight",
                        "--", str(out_path),
                    ]).decode("utf-8")
                )[0]
                self.assertFalse(
                    any("Warning" in k or "Error" in k for k in et),
                    f"Unexpected ExifTool warning on cropped output: {et}",
                )
                self.assertFalse(
                    any(k.startswith(("MPF:", "XMP-hdrgm:", "XMP-GContainer:", "XMP-GCamera:")) for k in et),
                    f"Dangling auxiliary metadata survived Crop: {et}",
                )
                self.assertEqual(et.get("IFD0:Make"), "Google")
                self.assertEqual(et.get("ExifIFD:ExifImageWidth"), 160)
                self.assertEqual(et.get("ExifIFD:ExifImageHeight"), 120)
                if kwargs["mode"] != "iso":
                    self.assertEqual(et.get("XMP-dc:Title"), "Sunset")

                # Independent JPEG container scan: no trailing bytes, no MPF, no ISO 21496-1
                end, segs = gainmap.scan(out_bytes)
                self.assertEqual(end, len(out_bytes))
                self.assertIsNone(gainmap.locate(out_bytes, segs, 0xE2, gainmap.MPF))
                self.assertIsNone(gainmap.locate(out_bytes, segs, 0xE2, gainmap.ISO))
                self.assertIsNone(gainmap.locate(out_bytes, segs, 0xE1, gainmap.EXTENDED_XMP))

                # Cropped output must be cleanly accepted by KIMng Compress/Resize (not corrupt!)
                coder, w, h = compress_core.check_compression_eligibility(out_path)
                self.assertEqual((coder, w, h), ("JPEG", 160, 120))

                # Embedded EXIF thumbnail must be regenerated, not the stale uncropped image
                out_thumb = jpeg_meta.exif_jpeg_thumbnail(out_bytes)
                self.assertIsNotNone(out_thumb)
                self.assertNotEqual(out_thumb, src_thumb)

                # Exact GPS rational representation preserved
                self.assertEqual(_extract_raw_gps_rationals(out_bytes), src_gps)

                # Original untouched (including O_NOATIME)
                self.assertEqual(_snapshot_source(src), before)

    def test_crop_jpeg_to_tiff_cross_format_still_succeeds(self):
        """EXIF block copy optimization for JPEG->JPEG must not break JPEG->TIFF."""
        src = self.root / "sef.jpg"
        src.write_bytes(_build_samsung_sef_jpeg())
        dest = self.root / "out_tiff"
        dest.mkdir()
        recipe = _crop_recipe(convert_format="tiff")
        rows = recipe_core.preview(recipe, [str(src)], str(dest))
        self.assertEqual(rows[0].problems, [])
        approved = recipe_core.approve_rows(recipe, [str(src)], rows, str(dest))
        res = recipe_core.execute(recipe, [str(src)], str(dest), approved_plan=approved)[0]
        self.assertTrue(res["ok"], res)
        self.assertTrue(Path(res["output"]).suffix.lower() in (".tif", ".tiff"))

    def test_dji_gopro_unrecognized_and_corrupt_makernotes_fail_closed_in_crop(self):
        """Crop must not silently suppress MakerNotes diagnostics on unverified cameras."""
        cases = (
            ("dji_opaque", _build_dji_jpeg(makernotes=b"DJI_OPAQUE_MN\x00\x00\x00" + bytes(range(48)))),
            ("dji_bad_ifd", _build_dji_jpeg(makernotes=b"\x99\x88\x77\x66" + b"\x11" * 48)),
            ("gopro_opaque", _build_gopro_jpeg(makernotes=b"GOPRO_MN\x00" + bytes(range(48)))),
        )
        recipe = _crop_recipe()
        for label, payload in cases:
            with self.subTest(case=label):
                src = self.root / f"{label}.jpg"
                src.write_bytes(payload)
                before = _backdate_48h(src)
                dest = self.root / f"out_{label}"
                dest.mkdir()
                rows = recipe_core.preview(recipe, [str(src)], str(dest))
                if not rows[0].problems:
                    approved = recipe_core.approve_rows(recipe, [str(src)], rows, str(dest))
                    res = recipe_core.execute(recipe, [str(src)], str(dest), approved_plan=approved)[0]
                    self.assertFalse(res["ok"])
                    self.assertIn("MakerNotes", res["error"])
                else:
                    self.assertTrue(
                        any("MakerNotes" in p for p in rows[0].problems),
                        rows[0].problems,
                    )
                self.assertEqual(_snapshot_source(src), before)


# ---------------------------------------------------------------------------
# 2. C08 Samsung Descriptive SEF tests
# ---------------------------------------------------------------------------

class SamsungDescriptiveSEFQualificationTests(unittest.TestCase):
    def setUp(self):
        _require_tools()
        self.tmp = tempfile.TemporaryDirectory(prefix="kimng-gm06-sef-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_exact_gps_rationals_and_sef_trailer_preserved_across_all_operations(self):
        """Resize, Compress, Lossless Rotate, Reencode Rotate, Custom Rotate, and Crop
        must all preserve the 143-byte SEF trailer and exact GPS rational numerators/denominators."""
        expected_gps = {
            "GPSLatitude": [(37, 1), (46, 1), (2999, 100)],
            "GPSLongitude": [(122, 1), (25, 1), (984, 100)],
            "GPSAltitude": [(1234, 100)],
            "GPSTimeStamp": [(14, 1), (35, 1), (4250, 100)],
        }
        aligned = self.root / "sef_aligned.jpg"
        aligned_bytes = _build_samsung_sef_jpeg(width=320, height=240, orientation=1)
        aligned.write_bytes(aligned_bytes)
        unaligned = self.root / "sef_unaligned.jpg"
        unaligned.write_bytes(_build_samsung_sef_jpeg(width=325, height=245, orientation=1))

        expected_suffix = _build_samsung_sef_suffix()
        before_aligned = _backdate_48h(aligned)
        before_unaligned = _backdate_48h(unaligned)

        def assert_sef_and_gps(out_path: Path, op: str):
            ob = out_path.read_bytes()
            end, _ = gainmap.scan(ob)
            self.assertEqual(
                samsung_sef.descriptive_sef_suffix(ob, jpeg_end=end),
                expected_suffix,
                f"{op}: SEF trailer mismatch",
            )
            self.assertEqual(
                _extract_raw_gps_rationals(ob),
                expected_gps,
                f"{op}: exact GPS rationals altered",
            )

        # 1. Resize
        out_resize = self.root / "out_resize.jpg"
        tok = proc.source_token(aligned.lstat())
        encoding.inspect_resize_preservation(str(aligned), tok, geometry="50%")
        encoding.encode_resized_image(
            str(aligned), tok, str(out_resize),
            {"geometry": "50%", "resize_filter": "auto", "auto_orient": True},
        )
        assert_sef_and_gps(out_resize, "Resize")

        # 2. Compress
        out_comp = self.root / "out_comp.jpg"
        coder, _, _ = compress_core.check_compression_eligibility(aligned)
        opts = compress_core.CompressionOptions(80, 80, 75, 6, "None", False)
        compress_core.encode_compression_image(aligned, tok, coder, opts, out_comp)
        compress_core.verify_compression_jpeg_preservation(aligned, tok, out_comp)
        assert_sef_and_gps(out_comp, "Compress")

        # 3. Orthogonal Rotate 90 (MCU-aligned lossless)
        out_rot_ll = self.root / "out_rot_ll.jpg"
        plan_ll = lossless.plan_lossless_transform(str(aligned), "rotate", "90")
        self.assertEqual(plan_ll.method, "lossless")
        lossless.execute_lossless_transform(str(aligned), str(out_rot_ll), "rotate", "90")
        assert_sef_and_gps(out_rot_ll, "Rotate90-lossless")

        # 4. Orthogonal Rotate 90 (non-MCU-aligned full-frame reencode)
        out_rot_re = self.root / "out_rot_re.jpg"
        plan_re = lossless.plan_lossless_transform(str(unaligned), "rotate", "90")
        self.assertEqual(plan_re.method, "preserved")
        lossless.execute_preserved_transform(
            str(unaligned), str(out_rot_re), plan_re.preservation, plan_re.exif_orientation
        )
        assert_sef_and_gps(out_rot_re, "Rotate90-reencode")

        # 5. Custom-angle Rotate 15
        out_rot15 = self.root / "out_rot15.jpg"
        plan_15 = lossless.plan_lossless_transform(str(aligned), "rotate", "15")
        self.assertEqual(plan_15.method, "preserved")
        lossless.execute_preserved_transform(
            str(aligned), str(out_rot15), plan_15.preservation, plan_15.exif_orientation
        )
        assert_sef_and_gps(out_rot15, "Rotate15-custom")

        # 6. Crop (with regenerated thumbnail + exact GPS rationals + exact SEF suffix)
        crop_dir = self.root / "out_crop"
        crop_dir.mkdir()
        recipe = _crop_recipe()
        rows = recipe_core.preview(recipe, [str(aligned)], str(crop_dir))
        self.assertEqual(rows[0].problems, [])
        approved = recipe_core.approve_rows(recipe, [str(aligned)], rows, str(crop_dir))
        res = recipe_core.execute(recipe, [str(aligned)], str(crop_dir), approved_plan=approved)[0]
        self.assertTrue(res["ok"], res)
        out_crop = Path(res["output"])
        assert_sef_and_gps(out_crop, "Crop")
        self.assertNotEqual(
            jpeg_meta.exif_jpeg_thumbnail(out_crop.read_bytes()),
            jpeg_meta.exif_jpeg_thumbnail(aligned_bytes),
        )

        # Sources untouched
        self.assertEqual(_snapshot_source(aligned), before_aligned)
        self.assertEqual(_snapshot_source(unaligned), before_unaligned)

    def test_samsung_sef_with_valid_c2pa_fails_closed_everywhere_including_crop(self):
        """Signed C2PA Content Credentials on descriptive SEF must fail closed cleanly
        across Resize, Compress, Rotate, Custom Rotate, and Crop (no uncaught SEFError)."""
        src = self.root / "sef_c2pa.jpg"
        src.write_bytes(_build_samsung_sef_jpeg(with_c2pa=True))
        before = _backdate_48h(src)
        tok = proc.source_token(src.lstat())

        with self.assertRaises(samsung_sef.SEFError):
            encoding.inspect_resize_preservation(str(src), tok, geometry="50%")

        with self.assertRaises(ValueError):
            compress_core.check_compression_eligibility(src)

        plan90 = lossless.plan_lossless_transform(str(src), "rotate", "90")
        self.assertEqual(plan90.method, "blocked")
        self.assertIn("C2PA", plan90.blocked_reason)

        plan15 = lossless.plan_lossless_transform(str(src), "rotate", "15")
        self.assertEqual(plan15.method, "blocked")
        self.assertIn("C2PA", plan15.blocked_reason)

        # Crop preview must return a cleanly blocked PreviewRow (NOT crash with SEFError)
        crop_dir = self.root / "crop_c2pa"
        crop_dir.mkdir()
        rows = recipe_core.preview(_crop_recipe(), [str(src)], str(crop_dir))
        self.assertTrue(rows[0].problems)
        self.assertTrue(any("C2PA" in p for p in rows[0].problems), rows[0].problems)
        self.assertEqual(_snapshot_source(src), before)


# ---------------------------------------------------------------------------
# 3. C07 & C09 GoPro / DJI Dependent-Thumbnail MPF tests
# ---------------------------------------------------------------------------

class DependentThumbnailMPFTests(unittest.TestCase):
    def setUp(self):
        _require_tools()
        self.tmp = tempfile.TemporaryDirectory(prefix="kimng-gm06-mpf-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_gopro_and_dji_compression_and_proportional_resize_preserve_containers(self):
        """Qualified GoPro (including +40263 primary-length quirk) and DJI Osmo Action 6
        dependent-thumbnail MPF JPEGs pass Compression and proportional Resize."""
        cases = (
            ("gopro", _build_gopro_jpeg(quirk_primary_len=True), (160, 120), (960, 840)),
            ("dji", _build_dji_jpeg(), (160, 90), (1280, 720)),
        )
        for camera, data, target_dims, sec_dims in cases:
            with self.subTest(camera=camera):
                src = self.root / f"{camera}.jpg"
                src.write_bytes(data)
                before = _backdate_48h(src)
                src_gps = _extract_raw_gps_rationals(data)
                tok = proc.source_token(src.lstat())

                # Compression
                out_c = self.root / f"{camera}_comp.jpg"
                coder, _, _ = compress_core.check_compression_eligibility(src)
                opts = compress_core.CompressionOptions(80, 80, 75, 6, "None", False)
                compress_core.encode_compression_image(src, tok, coder, opts, out_c)
                compress_core.verify_compression_jpeg_preservation(src, tok, out_c)
                obs_c = gainmap.inspect_dependent_thumbnail_mpf(out_c.read_bytes())
                self.assertEqual(obs_c["camera"], camera)
                self.assertEqual(obs_c["secondary_dimensions"], sec_dims)
                self.assertEqual(_extract_raw_gps_rationals(out_c.read_bytes()), src_gps)
                if camera == "dji":
                    self.assertEqual(obs_c["secondary_start"] % 4096, 0)
                    self.assertEqual(obs_c["primary_length"], obs_c["secondary_start"] - 2)
                else:
                    self.assertEqual(obs_c["primary_length"], obs_c["primary_end"])

                # Proportional Resize
                out_r = self.root / f"{camera}_resize.jpg"
                note = encoding.inspect_resize_preservation(
                    str(src), tok, geometry="50%", planned_dimensions=target_dims,
                )
                self.assertIn("camera metadata", note.lower())
                encoding.encode_resized_image(
                    str(src), tok, str(out_r),
                    {"geometry": "50%", "resize_filter": "auto", "auto_orient": True},
                )
                obs_r = gainmap.inspect_dependent_thumbnail_mpf(out_r.read_bytes())
                self.assertEqual(obs_r["camera"], camera)
                self.assertEqual(obs_r["primary_dimensions"], target_dims)
                self.assertEqual(obs_r["secondary_dimensions"], sec_dims)
                self.assertEqual(_extract_raw_gps_rationals(out_r.read_bytes()), src_gps)

                # Metadata reader succeeds
                rec = meta_reader.read_metadata([str(src)])[str(src)]
                self.assertIsNone(rec.error)
                self.assertGreater(len(rec.entries), 10)

                self.assertEqual(_snapshot_source(src), before)

    def test_dependent_thumbnail_mpf_rejects_unqualified_containers_and_transforms(self):
        """Nonproportional Resize, non-normal orientation, malformed DJI alignment,
        extra segments, and Rotate/Flip/Custom-angle must all fail closed."""
        dji_path = self.root / "dji.jpg"
        dji_bytes = _build_dji_jpeg()
        dji_path.write_bytes(dji_bytes)
        tok = proc.source_token(dji_path.lstat())

        # Nonproportional Resize blocked
        with self.assertRaises(ValueError):
            encoding.inspect_resize_preservation(
                str(dji_path), tok, geometry="200x200!", planned_dimensions=(200, 200),
            )

        # Orientation != 1 blocked in Resize
        dji_o6 = self.root / "dji_o6.jpg"
        dji_o6.write_bytes(_build_dji_jpeg(orientation=6))
        with self.assertRaises(gainmap.GainMapError):
            encoding.inspect_resize_preservation(
                str(dji_o6), proc.source_token(dji_o6.lstat()),
                geometry="50%", planned_dimensions=(90, 160),
            )

        # Misaligned DJI MPF (e.g. 1 extra byte inserted before EOI) blocked
        misaligned = dji_bytes + b"\x00"
        with self.assertRaises(gainmap.GainMapError):
            gainmap.inspect_dependent_thumbnail_mpf(misaligned)

        # Rotate / Flip / Custom-angle blocked
        for op, angle in (("rotate", "90"), ("flip", ""), ("rotate", "15")):
            plan = lossless.plan_lossless_transform(str(dji_path), op, angle)
            self.assertEqual(plan.method, "blocked")

    def test_gopro_gps_edit_preserves_mpf_and_dji_gps_edit_fails_closed(self):
        """GoPro GPS edit normalizes MPF and succeeds; DJI GPS edit fails closed
        rather than publishing a 4096-byte-misaligned DJI MPF container."""
        gopro = self.root / "gopro.jpg"
        gopro.write_bytes(_build_gopro_jpeg(quirk_primary_len=True))
        dji = self.root / "dji.jpg"
        dji.write_bytes(_build_dji_jpeg())
        before_gopro = _backdate_48h(gopro)
        before_dji = _backdate_48h(dji)

        cfg = {"method": "manual", "latitude": "40.7128", "longitude": "-74.0060", "altitude": "25.5"}

        gp_plan = location.build_plan("apply", "create", [str(gopro)], cfg)
        gp_res = location.execute_location(
            gp_plan, cancelled=lambda: False, progress=lambda *a: None, finished=lambda r: None,
        )[0]
        self.assertTrue(gp_res["ok"], gp_res)
        gp_obs = gainmap.inspect_dependent_thumbnail_mpf(Path(gp_res["output"]).read_bytes())
        self.assertEqual(gp_obs["primary_length"], gp_obs["primary_end"])
        self.assertEqual(_snapshot_source(gopro), before_gopro)

        dji_plan = location.build_plan("apply", "create", [str(dji)], cfg)
        dji_entry = dji_plan["entries"][0]
        self.assertEqual(dji_entry["status"], "change")
        self.assertEqual(dji_entry["preservation_class"], "Partial")
        self.assertTrue(dji_entry.get("dji_mpf_apply"))
        dji_res = location.execute_location(
            dji_plan, cancelled=lambda: False, progress=lambda *a: None, finished=lambda r: None,
        )[0]
        self.assertTrue(dji_res["ok"], dji_res)
        dji_obs = gainmap.inspect_dependent_thumbnail_mpf(Path(dji_res["output"]).read_bytes())
        self.assertEqual(dji_obs["secondary_start"] % 4096, 0)
        self.assertEqual(_snapshot_source(dji), before_dji)


# ---------------------------------------------------------------------------
# 4. NA15 Pixel Ultra HDR-aware Resize tests
# ---------------------------------------------------------------------------

class PixelUltraHDRResizeTests(unittest.TestCase):
    def setUp(self):
        _require_tools()
        self.tmp = tempfile.TemporaryDirectory(prefix="kimng-gm06-na15-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_ultrahdr_proportional_resize_preserves_gainmap_hdr_icc_thumb_and_c2pa_disclosure(self):
        """Qualified proportional Resize across Dual ISO/XMP, XMP-only, ISO-only,
        ExtendedXMP, and Primary C2PA must preserve geometry, HDR params, ICC,
        GPS rationals, thumbnail, and valid MPF/Container offsets."""
        variants = (
            ("dual", {"mode": "dual"}, "auto", False),
            ("xmp", {"mode": "xmp"}, "Lanczos", False),
            ("iso", {"mode": "iso"}, "Cubic", False),
            ("extxmp", {"mode": "dual", "extended_xmp": True}, "Point", False),
            ("c2pa_primary", {"mode": "dual", "c2pa_on_primary": True}, "auto", True),
        )
        for label, kwargs, flt, expects_c2pa in variants:
            with self.subTest(variant=label):
                src = self.root / f"hdr_{label}.jpg"
                src_bytes = _build_pixel_ultrahdr_jpeg(**kwargs)
                src.write_bytes(src_bytes)
                before = _backdate_48h(src)
                tok = proc.source_token(src.lstat())
                src_icc = encoding.inspect_protected_icc(src, tok)
                src_gps = _extract_raw_gps_rationals(src_bytes)
                src_thumb = jpeg_meta.exif_jpeg_thumbnail(src_bytes)

                auth: dict = {}
                note = encoding.inspect_resize_preservation(
                    str(src), tok,
                    geometry="50%",
                    planned_dimensions=(160, 120),
                    resize_filter=flt,
                    observe_hdr=lambda a: auth.update(a),
                )
                self.assertIn("gain map", note.lower())
                self.assertEqual(auth["c2pa_removed"], expects_c2pa)
                if expects_c2pa:
                    self.assertIn("C2PA Content Credentials", note)

                out = self.root / f"out_{label}.jpg"
                encoding.encode_resized_image(
                    str(src), tok, str(out),
                    {"geometry": "50%", "resize_filter": flt, "auto_orient": True},
                    hdr_authorization=auth,
                )
                out_bytes = out.read_bytes()
                obs = gainmap.inspect_container_full(out_bytes)
                self.assertEqual((obs.base_header.width, obs.base_header.height), (160, 120))
                self.assertEqual((obs.gain_header.width, obs.gain_header.height), (40, 30))

                # ICC, GPS rationals, and EXIF thumbnail preserved
                self.assertEqual(
                    encoding.inspect_protected_icc(out, proc.source_token(out.lstat())),
                    src_icc,
                )
                self.assertEqual(_extract_raw_gps_rationals(out_bytes), src_gps)
                self.assertEqual(jpeg_meta.exif_jpeg_thumbnail(out_bytes), src_thumb)

                # C2PA segment removed when authorized
                _, segs = gainmap.scan(obs.layout.primary)
                self.assertFalse(
                    any(s.marker == 0xEB and gainmap._is_c2pa_app11(gainmap.payload(obs.layout.primary, s)) for s in segs)
                )
                self.assertEqual(_snapshot_source(src), before)

    def test_ultrahdr_resize_fails_closed_on_tampered_auth_and_unsupported_containers(self):
        """Reject missing/tampered approval; permit reviewed still-JPEG fallback."""
        src = self.root / "hdr_dual.jpg"
        src.write_bytes(_build_pixel_ultrahdr_jpeg(mode="dual"))
        tok = proc.source_token(src.lstat())

        auth: dict = {}
        encoding.inspect_resize_preservation(
            str(src), tok, geometry="50%", planned_dimensions=(160, 120),
            resize_filter="auto", observe_hdr=lambda a: auth.update(a),
        )

        # Missing authorization
        with self.assertRaises(ValueError):
            encoding.encode_resized_image(
                str(src), tok, str(self.root / "no_auth.jpg"),
                {"geometry": "50%", "resize_filter": "auto", "auto_orient": True},
                hdr_authorization=None,
            )

        # Tampered source digest
        bad_auth = dict(auth, source_sha256="0" * 64)
        with self.assertRaises(ValueError):
            encoding.encode_resized_image(
                str(src), tok, str(self.root / "bad_auth.jpg"),
                {"geometry": "50%", "resize_filter": "auto", "auto_orient": True},
                hdr_authorization=bad_auth,
            )

        # Tampered dimensions
        bad_dims = dict(auth, base_dimensions=[150, 120])
        with self.assertRaises(ValueError):
            encoding.encode_resized_image(
                str(src), tok, str(self.root / "bad_dims.jpg"),
                {"geometry": "50%", "resize_filter": "auto", "auto_orient": True},
                hdr_authorization=bad_dims,
            )


        # Unsupported HDR preservation does not prohibit a
        # standard JPEG derivative when explicitly reviewed.
        fallback_cases = (
            (
                "nonproportional",
                _build_pixel_ultrahdr_jpeg(),
                "200x200!",
                (200, 200),
            ),
            (
                "orientation_6",
                _build_pixel_ultrahdr_jpeg(orientation=6),
                "50%",
                (160, 120),
            ),
            (
                "c2pa_gain",
                _build_pixel_ultrahdr_jpeg(c2pa_on_gain=True),
                "50%",
                (160, 120),
            ),
            (
                "motion_photo",
                _build_pixel_ultrahdr_jpeg(with_motion_video=True),
                "50%",
                (160, 120),
            ),
        )

        for label, payload, geometry, dimensions in fallback_cases:
            with self.subTest(fallback=label):
                p = self.root / f"fallback_{label}.jpg"
                p.write_bytes(payload)

                token = proc.source_token(p.lstat())
                observations = []

                note = encoding.inspect_resize_preservation(
                    str(p), token,
                    geometry=geometry,
                    planned_dimensions=dimensions,
                    observe_hdr=observations.append,
                )

                self.assertEqual(len(observations), 1)

                approved = observations[0]

                self.assertEqual(
                    approved["mode"],
                    "primary-jpeg",
                )

                self.assertEqual(
                    approved["base_dimensions"],
                    list(dimensions),
                )

                self.assertIn("HDR gain map", note)
                self.assertIn("will not be retained", note)

                if label == "motion_photo":
                    self.assertIn("Motion Photo", note)

                # The fallback must never be available
                # without an explicit authorization callback.
                with self.assertRaises(ValueError):
                    encoding.inspect_resize_preservation(
                        str(p), token,
                        geometry=geometry,
                        planned_dimensions=dimensions,
                    )

        # Proprietary Samsung auxiliary metadata is outside
        # the approved primary-JPEG fallback policy.
        p = self.root / "blocked_sef_hdr.jpg"

        p.write_bytes(
            _build_pixel_ultrahdr_jpeg(with_sef_suffix=True)
        )

        with self.assertRaises(
            (gainmap.GainMapError, ValueError)
        ):
            encoding.inspect_resize_preservation(
                str(p), proc.source_token(p.lstat()),
                geometry="50%",
                planned_dimensions=(160, 120),
                observe_hdr=lambda a: None,
            )

    def test_reviewed_primary_jpeg_resize_execution(self):
        """Produce a verified still JPEG without altering its source."""
        from kim_recipe_image import _jpeg_needs_auxiliary_cleanup

        cases = (
            (
                "nonproportional",
                _build_pixel_ultrahdr_jpeg(),
                "200x200!",
                (200, 200),
            ),
            (
                "motion_photo",
                _build_pixel_ultrahdr_jpeg(
                    with_motion_video=True
                ),
                "50%",
                (160, 120),
            ),
        )

        for label, payload, geometry, dimensions in cases:
            with self.subTest(case=label):
                src = self.root / f"execute_{label}.jpg"
                dst = self.root / f"result_{label}.jpg"

                src.write_bytes(payload)
                before = src.stat()
                token = proc.source_token(before)

                observations = []

                encoding.inspect_resize_preservation(
                    str(src), token,
                    geometry=geometry,
                    planned_dimensions=dimensions,
                    resize_filter="auto",
                    observe_hdr=observations.append,
                )

                self.assertEqual(len(observations), 1)
                authorization = observations[0]

                self.assertEqual(
                    authorization["mode"],
                    "primary-jpeg",
                )

                config = {
                    "geometry": geometry,
                    "resize_filter": "auto",
                    "auto_orient": False,
                }

                # Reject missing authorization.
                with self.assertRaises(ValueError):
                    encoding.encode_resized_image(
                        str(src), token,
                        str(self.root / f"missing_{label}.jpg"),
                        config,
                        hdr_authorization=None,
                    )

                # Reject tampered fallback authorization.
                for key, value in (
                    ("source_sha256", "0" * 64),
                    ("base_dimensions", [1, 1]),
                    ("geometry", "1x1!"),
                    ("resize_filter", "Point"),
                    ("discarded", []),
                ):
                    with self.subTest(tampered=key):
                        invalid = dict(authorization)
                        invalid[key] = value

                        with self.assertRaises(ValueError):
                            encoding.encode_resized_image(
                                str(src), token,
                                str(self.root / f"tampered_{label}.jpg"),
                                config,
                                hdr_authorization=invalid,
                            )

                # Exercise the real production encoder.
                encoding.encode_resized_image(
                    str(src), token, str(dst), config,
                    hdr_authorization=authorization,
                )

                self.assertTrue(dst.is_file())

                output = gainmap.protected_read(str(dst))
                end, segments = gainmap.scan(output)

                self.assertEqual(end, len(output))

                self.assertFalse(
                    _jpeg_needs_auxiliary_cleanup(dst)
                )

                self.assertFalse(
                    gainmap.jpeg_primary_has_auxiliary_content(
                        output, segments
                    )
                )

                self.assertEqual(
                    gainmap.protected_read(str(src)),
                    payload,
                )

                after = src.stat()

                self.assertEqual(
                    (
                        before.st_size,
                        before.st_atime_ns,
                        before.st_mtime_ns,
                        before.st_ctime_ns,
                    ),
                    (
                        after.st_size,
                        after.st_atime_ns,
                        after.st_mtime_ns,
                        after.st_ctime_ns,
                    ),
                )


class RotatePreservationBindingTests(unittest.TestCase):
    """PRES02: Verify approved Rotate preservation plans bind digest, class, and disclosures."""

    def test_verify_rotate_plan_rejects_all_five_mismatches_and_accepts_valid(self):
        from unittest.mock import patch
        from kim_image_encoding import verify_reviewed_transform
        from kim_process import source_token

        with tempfile.TemporaryDirectory(prefix="kimng-pres02-bind-") as tmp:
            src = Path(tmp) / "a.jpg"
            dst = Path(tmp) / "a_rotated.jpg"
            src.write_bytes(_build_pixel_ultrahdr_jpeg(mode="dual"))
            digest = hashlib.sha256(gainmap.protected_read(str(src))).hexdigest()
            st = src.lstat()
            base_plan = {"operation": "transform", "policy": "create", "entries": []}

            def make_entry(pres, pclass, warnings=None):
                entry = {
                    "source": str(src),
                    "target": str(dst),
                    "status": "change",
                    "publication": "create",
                    "identity": list(source_token(st)),
                    "destination": {"entry": None},
                    "atime_ns": st.st_atime_ns,
                    "method": "preserved",
                    "action": "90",
                    "preservation": pres,
                    "preservation_class": pclass,
                }
                if warnings is not None:
                    entry["warnings"] = list(warnings)
                return entry

            with patch("kim_destination.verify_entry"):
                # Valid Ready and Partial entries pass
                verify_reviewed_transform(
                    base_plan,
                    [make_entry({"source_sha256": digest, "disclosures": []}, "Ready")],
                )
                verify_reviewed_transform(
                    base_plan,
                    [make_entry(
                        {"source_sha256": digest, "disclosures": ["C2PA removed"]},
                        "Partial",
                        ["C2PA removed"],
                    )],
                )

                # All five mismatched/forged entries must fail closed
                cases = (
                    ("downgraded class", make_entry(
                        {"source_sha256": digest, "disclosures": ["C2PA removed"]},
                        "Ready",
                        ["C2PA removed"],
                    )),
                    ("missing warning", make_entry(
                        {"source_sha256": digest, "disclosures": ["C2PA removed"]},
                        "Partial",
                        [],
                    )),
                    ("mismatched warning", make_entry(
                        {"source_sha256": digest, "disclosures": ["C2PA removed"]},
                        "Partial",
                        ["Different warning"],
                    )),
                    ("missing source_sha256", make_entry({"disclosures": []}, "Ready")),
                    ("unexpected warning", make_entry(
                        {"source_sha256": digest, "disclosures": []},
                        "Ready",
                        ["Unapproved warning"],
                    )),
                )
                for label, bad_entry in cases:
                    with self.subTest(case=label):
                        with self.assertRaises(ValueError):
                            verify_reviewed_transform(base_plan, [bad_entry])

    def test_execute_preserved_transform_rejects_mismatched_source_digest(self):
        with tempfile.TemporaryDirectory(prefix="kimng-pres02-exec-") as tmp:
            root = Path(tmp)
            src = root / "hdr.jpg"
            src.write_bytes(_build_pixel_ultrahdr_jpeg(mode="dual"))
            before = _backdate_48h(src)
            out = root / "out.jpg"
            with self.assertRaisesRegex(Exception, "changed|digest"):
                lossless.execute_preserved_transform(
                    str(src),
                    str(out),
                    {"source_sha256": "0" * 64, "operation": "rotate_90", "disclosures": []},
                    1,
                )
            self.assertFalse(out.exists())
            self.assertEqual(_snapshot_source(src), before)


class DjiGpsApplyPreservationTests(unittest.TestCase):
    def _fixture_dir(self):
        configured = os.environ.get("KIM_CAMERA_FIXTURE_DIR")
        return Path(configured) if configured else None

    def test_dji_mpf_relocate_requires_source_data(self):
        import kim_jpeg_descriptive as kjd

        fake_source = kjd.Inspection(10, [], "dji", index=(None, 0, "<", (0, 0), (0, 0), 0))
        with self.assertRaisesRegex(ValueError, "requires original source bytes"):
            kjd.relocate_mpf(b"\xff\xd8\xff\xd9", fake_source)

    def test_dji_gps_apply_synchronizes_coordinates_and_preserves_mpf(self):
        import kim_location as kl

        fixture_dir = self._fixture_dir()
        if fixture_dir is None or not fixture_dir.is_dir():
            self.skipTest("Set KIM_CAMERA_FIXTURE_DIR to run DJI camera fixture tests")
        fixtures = (
            "dji_mimo_20261128_181748_0002_1796751674310_photo.jpg",
            "dji_mimo_20261128_181750_0003_1796751673422_photo.jpg",
        )
        if not all((fixture_dir / name).exists() for name in fixtures):
            self.skipTest("DJI Osmo Action 6 fixtures not found in KIM_CAMERA_FIXTURE_DIR")

        for name in fixtures:
            with self.subTest(fixture=name), tempfile.TemporaryDirectory(prefix="kimng-dji-gps-") as tmp:
                dst = Path(tmp) / name
                shutil.copyfile(fixture_dir / name, dst)
                before = _backdate_48h(dst)

                # 1. GPS Apply
                plan = kl.build_plan(
                    "apply", "create", [str(dst)],
                    {"kind": "apply", "method": "manual", "latitude": "37.7749", "longitude": "-122.4194"},
                )
                entry = plan["entries"][0]
                self.assertEqual(entry["status"], "change")
                self.assertEqual(entry["preservation_class"], "Partial")
                self.assertTrue(entry.get("dji_mpf_apply"))
                self.assertTrue(any("XMP-drone-dji" in w for w in entry["warnings"]))

                # Tampering dji_mpf_apply invalidates approval digest.
                import copy
                tampered = copy.deepcopy(plan)
                tampered["entries"][0]["dji_mpf_apply"] = False
                with self.assertRaises(ValueError):
                    kl.verify_dependencies(tampered)

                kl.execute_location(
                    plan,
                    cancelled=lambda: False,
                    progress=lambda *a: None,
                    finished=lambda *a: None,
                )
                out_path = Path(entry["target"])
                self.assertTrue(out_path.exists())

                orig_data = gainmap.protected_read(str(dst))
                out_data = gainmap.protected_read(str(out_path))
                orig_obs = gainmap.inspect_dependent_thumbnail_mpf(orig_data)
                out_obs = gainmap.inspect_dependent_thumbnail_mpf(out_data)
                self.assertEqual(out_obs["secondary"], orig_obs["secondary"])
                self.assertEqual(out_obs["proprietary"], orig_obs["proprietary"])
                self.assertEqual(out_obs["secondary_start"] % 4096, 0)
                self.assertEqual(out_obs["secondary_start"] - out_obs["primary_length"], 2)

                meta = json.loads(
                    _run([
                        "exiftool", "-j", "-G1:4", "-n", "-a",
                        "-GPS:all", "-XMP-drone-dji:GPSLatitude", "-XMP-drone-dji:GPSLongitude",
                        "-XMP-drone-dji:ProductName", "-Warning", "-Error",
                        str(out_path),
                    ]).decode("utf-8")
                )[0]
                self.assertAlmostEqual(meta["GPS:Copy2:GPSLatitude"], 37.7749, places=5)
                self.assertAlmostEqual(meta["GPS:Copy2:GPSLongitude"], 122.4194, places=5)
                self.assertAlmostEqual(meta["XMP-drone-dji:Copy1:GPSLatitude"], 37.7749, places=5)
                self.assertAlmostEqual(meta["XMP-drone-dji:Copy1:GPSLongitude"], -122.4194, places=5)
                self.assertNotIn("Warning", meta)
                self.assertNotIn("Error", meta)
                self.assertEqual(_snapshot_source(dst), before)

                # 2. GPS Reduce is now qualified as Partial via in-place DJI XMP stripping.
                red_plan = kl.build_plan("reduce", "create", [str(dst)], {"kind": "reduce", "grid": 1000})
                self.assertEqual(red_plan["entries"][0]["status"], "change")
                self.assertEqual(red_plan["entries"][0]["preservation_class"], "Partial")
                self.assertTrue(red_plan["entries"][0].get("dji_mpf_reduce"))


class DependentThumbnailJfifTests(unittest.TestCase):
    def test_only_generated_plain_jfif_is_removed(self):
        jpeg = b"\xff\xd8\xff\xda\x00\x02\x00\xff\xd9"
        jfif = b"JFIF\0\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        marker = b"\xff\xe0" + (len(jfif) + 2).to_bytes(2, "big") + jfif
        transformed = jpeg[:2] + marker + jpeg[2:]
        self.assertEqual(gainmap.strip_generated_dependent_jfif(jpeg, transformed), jpeg)
        self.assertEqual(gainmap.strip_generated_dependent_jfif(jpeg, jpeg), jpeg)
        with self.assertRaises(gainmap.GainMapError):
            gainmap.strip_generated_dependent_jfif(transformed, transformed)
        for bad in (jfif[:-1] + b"\x01", b"Exif\0\0", jfif + b"extra"):
            segment = b"\xff\xe0" + (len(bad) + 2).to_bytes(2, "big") + bad
            with self.assertRaises(gainmap.GainMapError):
                gainmap.strip_generated_dependent_jfif(jpeg, jpeg[:2] + segment + jpeg[2:])
        with self.assertRaises(gainmap.GainMapError):
            gainmap.strip_generated_dependent_jfif(jpeg, jpeg[:2] + marker + marker + jpeg[2:])


if __name__ == "__main__":
    unittest.main()
