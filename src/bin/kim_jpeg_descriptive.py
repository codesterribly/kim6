"""JPEG container proofs for create-only descriptive metadata edits."""
from dataclasses import dataclass, replace
from pathlib import Path
import re
import struct
import tempfile

import kim_jpeg_gainmap as jpeg
from kim_samsung_sef import qualify_descriptive_sef_data


DJI_XMP_NAMESPACE = 'http://www.dji.com/drone-dji/1.0/'

DJI_LOCATION_XMP_LOCAL_NAMES = (
    'GpsLatitude',
    'GpsLongitude',
    'GPSLatitude',
    'GPSLongitude',
    'GpsStatus',
    'AltitudeType',
    'AbsoluteAltitude',
    'RelativeAltitude',
)

DJI_LOCATION_XMP_ATTRIBUTES = tuple(
    'drone-dji:' + name for name in DJI_LOCATION_XMP_LOCAL_NAMES
)


def strip_dji_xmp_location_inplace(data):
    """Remove recognized DJI location attributes/elements from APP1 XMP in-place.

    Returns (updated_bytes, removed_attribute_names). Fails closed on multiple
    XMP packets, malformed XML, missing xpacket padding, nested elements, or
    any remaining recognized DJI location node after editing.
    """
    _, segments = jpeg.scan(data)
    xmp_segments = [
        seg for seg in segments
        if seg.marker == 0xe1
        and jpeg.payload(data, seg).startswith(jpeg.XMP)
    ]
    if not xmp_segments:
        raise ValueError('DJI JPEG is missing its APP1 XMP packet.')
    if len(xmp_segments) > 1:
        raise ValueError(
            'Multiple APP1 XMP packets are unsupported for DJI location removal.'
        )
    segment = xmp_segments[0]
    payload = jpeg.payload(data, segment, jpeg.XMP)
    try:
        text = payload.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ValueError('DJI APP1 XMP packet is not valid UTF-8.') from exc

    # Fail closed on malformed XML before making any edit.
    jpeg.xml_root(payload)

    # Discover every namespace prefix bound to the DJI XMP namespace URI.
    prefixes = list(dict.fromkeys(re.findall(
        r'xmlns:([A-Za-z_][A-Za-z0-9._-]*)\s*=\s*["\']'
        + re.escape(DJI_XMP_NAMESPACE)
        + r'["\']',
        text,
    )))
    if not prefixes:
        return data, []

    removed = []
    removed_bytes = 0
    updated_text = text
    for prefix in prefixes:
        for local in DJI_LOCATION_XMP_LOCAL_NAMES:
            qname = f'{prefix}:{local}'
            attr_pattern = re.compile(
                r'([ \t\r\n]+' + re.escape(qname) + r'\s*=\s*(?:"[^"]*"|\'[^\']*\'))'
            )
            for match in attr_pattern.finditer(updated_text):
                removed.append(qname)
                removed_bytes += len(match.group(1).encode('utf-8'))
            updated_text = attr_pattern.sub('', updated_text)
            # Also remove simple text child-element forms (e.g., after ExifTool re-serialization).
            elem_pattern = re.compile(
                r'([ \t\r\n]*<' + re.escape(qname) + r'(?:[ \t\r\n][^>]*)?>[^<]*</'
                + re.escape(qname) + r'>)'
            )
            for match in elem_pattern.finditer(updated_text):
                removed.append(qname)
                removed_bytes += len(match.group(1).encode('utf-8'))
            updated_text = elem_pattern.sub('', updated_text)
            # Reject any remaining nested/self-closing element forms instead of leaving them behind.
            if re.search(r'<' + re.escape(qname) + r'(?:[\s>/])', updated_text):
                raise ValueError(
                    'Unsupported DJI XMP element representation: ' + qname
                )

    if not removed:
        return data, []

    trailer = re.search(r'(<\?xpacket end=)', updated_text)
    if trailer is None:
        raise ValueError(
            'DJI APP1 XMP packet lacks xpacket padding trailer.'
        )
    insert_at = trailer.start()
    updated_text = (
        updated_text[:insert_at]
        + (' ' * removed_bytes)
        + updated_text[insert_at:]
    )
    updated_payload = updated_text.encode('utf-8')
    if len(updated_payload) != len(payload):
        raise ValueError('DJI XMP in-place removal changed packet length.')
    root = jpeg.xml_root(updated_payload)

    # Independently verify zero recognized DJI location attributes/elements remain.
    prohibited = {f'{{{DJI_XMP_NAMESPACE}}}{name}' for name in DJI_LOCATION_XMP_LOCAL_NAMES}
    for node in root.iter():
        if node.tag in prohibited or any(key in prohibited for key in node.attrib):
            raise ValueError('DJI XMP location field remained after in-place removal.')

    offset = segment.start + 4 + len(jpeg.XMP)
    rebuilt = data[:offset] + updated_payload + data[offset + len(payload):]
    if len(rebuilt) != len(data):
        raise ValueError('DJI XMP in-place removal changed JPEG length.')
    return rebuilt, removed


@dataclass(frozen=True)
class Inspection:
    end: int
    segments: list[jpeg.Segment]
    kind: str
    layout: jpeg.ContainerLayout | None = None
    index: tuple | None = None


def validate_image(data, segments):
    jpeg.header(data)
    for s in segments:
        if s.marker == 0xda:
            header = jpeg.payload(data, s)
            if not header or not 1 <= header[0] <= 4 or len(header) != 4 + 2 * header[0]:
                raise ValueError('Malformed JPEG scan header.')
        if s.marker == 0xeb:
            app = jpeg.payload(data, s)
            if jpeg._is_c2pa_app11(app):
                raise ValueError('C2PA Content Credentials bind image content and offsets. '
                                 'This edit cannot preserve the signed manifest.')
            if not jpeg._is_benign_empty_app11(app):
                raise ValueError('Unsupported JPEG APP11/JUMBF structure.')


def validate_extension(data, segments, packet, *, gps=False):
    extension = jpeg._validate_extended_xmp(data, segments)
    if packet and b'HasExtendedXMP' in packet and extension is None:
        raise ValueError('Missing referenced Extended XMP packet.')
    if extension is not None and not gps:
        # The writer edits the main packet only. Do not introduce a second
        # representation of a descriptive field held in the extension.
        editable = ('{http://purl.org/dc/elements/1.1/}',
                    '{http://ns.adobe.com/xap/1.0/rights/}')
        if any(name.startswith(editable) for node in jpeg.xml_root(extension).iter()
               for name in (node.tag, *node.attrib)):
            raise ValueError('Descriptive properties in Extended XMP are unsupported.')
    return extension is not None


def inspect_descriptive_thumbnail(data, end, segments, index):
    """Qualify an aligned, opaque large-thumbnail MPF representation."""
    _, base, _, primary, secondary, _ = index

    start = base + secondary[2]
    stop = start + secondary[1]

    if (
        primary[1] != end
        or start < end
        or secondary[1] <= 0
        or stop != len(data)
        or start % 512
        or start - end >= 512
    ):
        raise ValueError(
            "Descriptive MPF references disagree with JPEG boundaries."
        )

    # The alignment gap is opaque camera data, not disposable padding.
    # The complete suffix is compared byte-for-byte during verification.
    secondary_data = data[start:stop]
    secondary_end, secondary_segments = jpeg.scan(secondary_data)

    if secondary_end != len(secondary_data):
        raise ValueError("Descriptive MPF secondary JPEG length is invalid.")

    validate_image(secondary_data, secondary_segments)

    if (
        jpeg.locate(secondary_data, secondary_segments, 0xe2, jpeg.MPF)
        or jpeg.locate(secondary_data, secondary_segments, 0xe2, jpeg.ISO)
    ):
        raise ValueError("Nested auxiliary JPEG representation is unsupported.")

    return Inspection(end, segments, "descriptive-thumbnail", index=index)


def inspect(data, *, gps=False, allow_mcc_removed=False):
    end, segments = jpeg.scan(data)
    validate_image(data, segments)
    packet = jpeg.payload(data, jpeg.locate(data, segments, 0xe1, jpeg.XMP), jpeg.XMP)
    directory = jpeg.parse_container_directory(packet) if packet else None
    legacy = jpeg.parse_microvideo_xmp(packet) if packet else None
    mpf = jpeg.locate(data, segments, 0xe2, jpeg.MPF)
    iso = jpeg.locate(data, segments, 0xe2, jpeg.ISO)
    if end < len(data) and data.endswith(b'SEFT'):
        qualify_descriptive_sef_data(
            data, end=end, segments=segments,
            allow_mcc_removed=allow_mcc_removed or gps,
        )
        return Inspection(end, segments, 'sef')
    if mpf and jpeg.locate(data, segments, 0xe6, b'GoPro\0DEVC'):
        jpeg.inspect_gopro_thumbnail_mpf(data)
        index = jpeg._mp_index_with_offset(data, segments, gopro_thumbnail=True)
        return Inspection(end, segments, 'gopro', index=index)
    if gps and mpf and jpeg.locate(data, segments, 0xe7, b'DJI-DBG\0'):
        jpeg.inspect_dependent_thumbnail_mpf(data)
        index = jpeg._mp_index_with_offset(data, segments, dji_thumbnail=True)
        return Inspection(end, segments, 'dji', index=index)
    if packet and not (directory or legacy or mpf):
        root = jpeg.xml_root(packet)
        names = {name for node in root.iter() for name in (node.tag, *node.attrib)}
        if names & {jpeg.GCAMERA + 'MotionPhoto', jpeg.HDR + 'Version'}:
            raise ValueError('JPEG auxiliary metadata has no component directory or MPF reference.')
    extended = validate_extension(data, segments, packet, gps=gps)

    if mpf and not (iso or directory or legacy):
        try:
            index = jpeg._mp_index_with_offset(
                data, segments, descriptive_thumbnail=True,
            )
        except jpeg.GainMapError:
            pass
        else:
            if packet:
                root = jpeg.xml_root(packet)
                names = {
                    name for node in root.iter()
                    for name in (node.tag, *node.attrib)
                }
                if names & {
                    jpeg.GCAMERA + 'MotionPhoto',
                    jpeg.HDR + 'Version',
                }:
                    raise ValueError(
                        "Conflicting auxiliary JPEG declarations."
                    )

            return inspect_descriptive_thumbnail(
                data, end, segments, index,
            )

    if end == len(data) and not (mpf or iso or directory or legacy):
        return Inspection(end, segments, 'extended' if extended else 'plain')

    layout = jpeg.split_components_full(data)
    if layout.video and not (directory or legacy):
        raise ValueError('Motion Photo video has no XMP length reference.')
    if legacy and (not layout.video or data[-legacy:] != layout.video):
        raise ValueError('Legacy MicroVideo offset disagrees with video boundaries.')
    if layout.container_type == 'microvideo' and layout.primary_padding:
        raise ValueError('Unreferenced bytes before legacy Motion Photo video.')
    if layout.gain:
        gain_segments = jpeg.scan(layout.gain)[1]
        validate_image(layout.gain, gain_segments)
        jpeg.check_app_segments(layout.gain, gain_segments, False)
        jpeg.gainmap_parameters(layout.primary, segments, layout.gain, gain_segments, len(layout.video))
    elif iso:
        raise ValueError('Primary ISO gain-map metadata has no gain image.')
    index = jpeg._mp_index_with_offset(data, segments) if mpf else None
    if index and index[3][1] != end:
        raise ValueError('MPF primary image length disagrees with JPEG boundary.')
    return Inspection(end, segments, layout.container_type, layout, index)


CREDENTIAL_DISCLOSURE = (
    "C2PA Content Credentials will be removed from the new image. "
    "The original remains unchanged."
)


CREDENTIAL_COMPLETION_NOTICE = (
    "C2PA Content Credentials were removed from the new image. "
    "The original remains unchanged."
)


def descriptive_reference(data, *, gps=False):
    """Return a qualified reference and the required credential loss.

    The only permitted preparatory changes are removal of recognized
    primary credentials and relocation of established MPF boundaries.
    """
    end, segments = jpeg.scan(data)
    unsigned, removed = jpeg.remove_primary_c2pa(data, segments)

    if not removed:
        return data, False, inspect(data, gps=gps)

    mpf = jpeg.locate(data, segments, 0xe2, jpeg.MPF)

    if mpf or end < len(data):
        layout = jpeg.split_components_full(data)
        index = (
            jpeg._mp_index_with_offset(data, segments)
            if mpf else None
        )
        original = Inspection(
            end, segments, layout.container_type, layout, index,
        )
    else:
        original = Inspection(end, segments, "plain")

    unsigned = relocate_mpf(unsigned, original)
    qualified = inspect(unsigned, gps=gps)

    if data[end:] != unsigned[qualified.end:]:
        raise ValueError("Credential removal changed JPEG auxiliary bytes.")

    return unsigned, True, qualified


def review_preservation(path, expected_digest):
    data = jpeg.protected_read(path)

    if jpeg.digest(data) != expected_digest:
        raise ValueError("JPEG content changed during review preparation.")

    _, removed, _ = descriptive_reference(data)
    return removed


def inspect_path(path, expected_digest=None):
    data = jpeg.protected_read(path)
    if expected_digest is not None and jpeg.digest(data) != expected_digest:
        raise ValueError('JPEG content changed during review preparation.')
    return inspect(data)


def primary_core(data, info, editable):
    """Remove only editable pre-scan packets; compare all other bytes in order."""
    pieces = []
    cursor = 0
    for s in info.segments:
        if s.marker == 0xda:
            break
        if info.index and s == info.index[0]:
            _, base, _, _, _, entry = info.index
            # These two words are checked against the component boundaries.
            for pos in (base + entry + 4, base + entry + 24):
                pieces.append(data[cursor:pos])
                cursor = pos + 4
        elif any(s.marker == marker and data.startswith(prefix, s.payload, s.end)
                 for marker, prefix in editable):
            pieces.append(data[cursor:s.start])
            cursor = s.end
    pieces.append(data[cursor:info.end])
    return b''.join(pieces)


def _exif_gps_rationals(data, info):
    """Return exact raw GPS IFD RATIONAL/SRATIONAL entries from APP1 Exif.

    Fails closed on ambiguous Exif segments, malformed TIFF/IFD structures,
    or out-of-bounds rational offsets.
    """
    exif_segments = [
        jpeg.payload(data, seg)
        for seg in info.segments
        if seg.marker == 0xe1 and jpeg.payload(data, seg).startswith(b"Exif\x00\x00")
    ]
    if not exif_segments:
        return None
    if len(exif_segments) != 1:
        raise ValueError("Multiple APP1 Exif segments prevent GPS rational verification.")

    tiff = exif_segments[0][6:]
    if len(tiff) < 8:
        raise ValueError("Truncated APP1 Exif TIFF header.")

    order = tiff[:2]
    if order == b"II":
        endian = "<"
    elif order == b"MM":
        endian = ">"
    else:
        raise ValueError("Invalid APP1 Exif TIFF byte order.")

    magic, ifd0_offset = struct.unpack_from(endian + "HI", tiff, 2)
    if magic != 42:
        raise ValueError("Invalid APP1 Exif TIFF magic number.")

    def _read_ifd(offset):
        if offset < 8 or offset + 2 > len(tiff):
            raise ValueError("APP1 Exif IFD offset out of bounds.")
        (entry_count,) = struct.unpack_from(endian + "H", tiff, offset)
        table_end = offset + 2 + entry_count * 12
        if table_end > len(tiff):
            raise ValueError("Truncated APP1 Exif IFD directory.")
        entries = []
        for index in range(entry_count):
            pos = offset + 2 + index * 12
            tag, field_type, count, raw_val = struct.unpack_from(
                endian + "HHI4s", tiff, pos
            )
            entries.append((tag, field_type, count, raw_val))
        return entries

    gps_pointers = [
        (field_type, count, raw_val)
        for tag, field_type, count, raw_val in _read_ifd(ifd0_offset)
        if tag == 0x8825
    ]
    if not gps_pointers:
        return (order, ())
    if len(gps_pointers) != 1:
        raise ValueError("Multiple GPS IFD pointers prevent rational verification.")

    field_type, count, raw_val = gps_pointers[0]
    if field_type not in (4, 13) or count != 1:
        raise ValueError("Invalid GPS IFD pointer representation.")

    (gps_offset,) = struct.unpack(endian + "I", raw_val)
    rationals = []
    for tag, rtype, rcount, rraw in _read_ifd(gps_offset):
        if rtype not in (5, 10):
            continue
        size = rcount * 8
        if rcount == 0:
            payload = b""
        else:
            (data_offset,) = struct.unpack(endian + "I", rraw)
            if data_offset < 8 or data_offset + size > len(tiff):
                raise ValueError("GPS rational data offset out of bounds.")
            payload = tiff[data_offset:data_offset + size]
        rationals.append((tag, rtype, rcount, payload))

    rationals.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return (order, tuple(rationals))


def verify(before, after, edits):
    editable = []
    if any(key.startswith("XMP-") for key in edits):
        editable.append((0xe1, jpeg.XMP))
    if any(key.startswith("IPTC:") for key in edits):
        editable.append((0xed, b"Photoshop 3.0\0"))
    # Semantic scope verification independently checks every EXIF
    # observation, including untargeted fields and binary MakerNotes.
    from kim_metadata_execution_plan import QUALIFIED_EXACT_EXIF_TAGS
    if any(tag in edits for tag in QUALIFIED_EXACT_EXIF_TAGS):
        editable.append((0xe1, b"Exif\x00\x00"))
    original, updated = inspect(before), inspect(after)
    if original.kind != updated.kind or before[original.end:] != after[updated.end:]:
        raise ValueError('JPEG auxiliary representation or payload changed.')
    if original.layout and replace(original.layout, primary=updated.layout.primary) != updated.layout:
        raise ValueError('JPEG auxiliary component boundaries changed.')
    if primary_core(before, original, editable) != primary_core(after, updated, editable):
        raise ValueError('JPEG encoded image or protected metadata changed.')
    if original.kind == 'sef' and (0xe1, b"Exif\x00\x00") in editable:
        if _exif_gps_rationals(before, original) != _exif_gps_rationals(after, updated):
            raise ValueError(
                'Samsung descriptive SEF GPS rational representation changed.'
            )
    if original.kind == 'gopro':
        jpeg.inspect_gopro_thumbnail_mpf(after, require_exact_primary=True)
    relocations = {}
    if original.index:
        relocations['MPF:MPImage2:MPImageStart'] = (
            original.index[1] + original.index[4][2],
            updated.index[1] + updated.index[4][2],
        )
        relocations['MPF:MPImage1:Copy1:MPImageLength'] = (original.index[3][1], updated.end)
    return original.kind == 'sef', relocations


def verify_gps(before, after, *, allow_mcc_removed=False):
    """Verify GPS-only JPEG container preservation independently."""
    original = inspect(before, gps=True)
    updated = inspect(after, gps=True, allow_mcc_removed=allow_mcc_removed)

    if original.kind != updated.kind:
        raise ValueError("GPS staging changed JPEG auxiliary payloads.")

    if allow_mcc_removed and original.kind == 'sef':
        from kim_samsung_sef import descriptive_sef_without_mcc

        expected_suffix = descriptive_sef_without_mcc(
            before, jpeg_end=original.end
        )
        if after[updated.end:] != expected_suffix:
            raise ValueError(
                "GPS staging changed Samsung descriptive SEF payload unexpectedly."
            )
    elif original.kind == 'dji':
        orig_obs = jpeg.inspect_dependent_thumbnail_mpf(before)
        upd_obs = jpeg.inspect_dependent_thumbnail_mpf(after)
        if (
            orig_obs["secondary"] != upd_obs["secondary"]
            or orig_obs["proprietary"] != upd_obs["proprietary"]
        ):
            raise ValueError(
                "GPS staging changed DJI dependent thumbnail or proprietary metadata."
            )
    elif before[original.end:] != after[updated.end:]:
        raise ValueError("GPS staging changed JPEG auxiliary payloads.")

    if original.layout and replace(
        original.layout, primary=updated.layout.primary
    ) != updated.layout:
        raise ValueError("GPS staging changed JPEG auxiliary boundaries.")

    editable = (
        (0xe1, b"Exif\x00\x00"),
        (0xe1, jpeg.XMP),
        (0xe1, jpeg.EXTENDED_XMP),
    )

    if primary_core(
        before, original, editable
    ) != primary_core(after, updated, editable):
        raise ValueError(
            "GPS staging changed encoded JPEG or protected metadata."
        )

    relocations = {}
    if original.index:
        relocations["MPF:MPImage2:MPImageStart"] = (
            original.index[1] + original.index[4][2],
            updated.index[1] + updated.index[4][2],
        )
        relocations["MPF:MPImage1:Copy1:MPImageLength"] = (
            original.index[3][1],
            updated.index[3][1] if original.kind == 'dji' else updated.end,
        )

    return relocations


def relocate_mpf(data, source, *, source_data=None):
    """Bind the two mutable MPF words to the preserved auxiliary layout."""
    if not source.index:
        return data
    if source.kind == 'dji' and source_data is None:
        raise ValueError("DJI MPF relocation requires original source bytes.")
    end, segments = jpeg.scan(data)
    _, base, order, _, _, entry = jpeg._mp_index_with_offset(
        data, segments,
        gopro_thumbnail=source.kind == 'gopro',
        dji_thumbnail=source.kind == 'dji',
        descriptive_thumbnail=source.kind == 'descriptive-thumbnail',
    )
    if source.kind == 'dji':
        orig_obs = jpeg.inspect_dependent_thumbnail_mpf(source_data)
        orig_sec_start = orig_obs["secondary_start"]
        orig_sec_len = orig_obs["secondary_length"]
        orig_gap = orig_sec_start - orig_obs["primary_length"]
        secondary = source_data[orig_sec_start:orig_sec_start + orig_sec_len]
        new_sec_start = ((end + orig_gap + 4095) // 4096) * 4096
        new_primary_len = new_sec_start - orig_gap
        pad = b"\x00" * (new_sec_start - end)
        result = bytearray(data[:end])
        struct.pack_into(order + 'I', result, base + entry + 4, new_primary_len)
        struct.pack_into(order + 'I', result, base + entry + 24, new_sec_start - base)
        return bytes(result) + pad + secondary

    original_start = source.index[1] + source.index[4][2]
    result = bytearray(data)
    struct.pack_into(order + 'I', result, base + entry + 4, end)
    struct.pack_into(order + 'I', result, base + entry + 24,
                     end + original_start - source.end - base)
    return bytes(result)


def write_primary_xmp(data, info, arguments, directory, run):
    """Edit only the standard packet. Keep every original extension chunk."""
    segment = jpeg.locate(data, info.segments, 0xe1, jpeg.XMP, required=True)
    packet = jpeg.payload(data, segment, jpeg.XMP)
    with tempfile.TemporaryDirectory(dir=directory) as temporary:
        path = Path(temporary) / 'primary.xmp'
        path.write_bytes(packet)
        toolkit = jpeg.xml_root(packet).get(jpeg.XMPMETA + 'xmptk', '')
        run(['exiftool', '-overwrite_original', *arguments,
             '-XMP-x:XMPToolkit=' + toolkit, '--', str(path)], reject_diagnostics=True)
        written = path.read_bytes()
    if b'HasExtendedXMP' in packet:
        # ExifTool drops this JPEG-only pointer when writing standalone XMP.
        guid = jpeg.extended_xmp_guid(packet)
        close = b'</rdf:RDF>'
        if written.count(close) != 1:
            raise ValueError('Cannot restore the Extended XMP packet reference.')
        reference = (b'<rdf:Description rdf:about="" xmlns:n="http://ns.adobe.com/xmp/note/"'
                     b' n:HasExtendedXMP="' + guid + b'"/>')
        written = written.replace(close, reference + close)
    if info.kind == "descriptive-thumbnail":
        # Preserve the observed secondary-image alignment without
        # adding, deleting or interpreting opaque inter-image bytes.
        padding = (len(packet) - len(written)) % 512

        if padding:
            marker = b'<?xpacket end='
            position = written.rfind(marker)

            if position < 0:
                position = len(written)

            written = (
                written[:position]
                + b' ' * padding
                + written[position:]
            )

    size = len(jpeg.XMP) + len(written) + 2
    if size > 65535:
        raise ValueError('Edited primary XMP exceeds JPEG segment capacity.')
    return (data[:segment.start] + b'\xff\xe1' + struct.pack('>H', size)
            + jpeg.XMP + written + data[segment.end:])
