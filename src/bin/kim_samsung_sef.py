"""Read-only Samsung SEFH/SEFT trailer component inventory.

No media decoding, modification, or publication is performed here.
Every component remains bound to verified offsets in its source.
"""

from dataclasses import dataclass
import hashlib
import re

MAX_DIRECTORY_ENTRIES = 256
MAX_DIRECTORY_SIZE = 1 << 20


class SEFError(ValueError):
    pass


@dataclass(frozen=True)
class SEFComponent:
    tag: int
    name: str
    record_offset: int
    record_length: int
    value_offset: int
    value_length: int
    sha256: str


@dataclass(frozen=True)
class SEFInventory:
    directory_offset: int
    directory_length: int
    version: int
    components: tuple[SEFComponent, ...]


def _u32(data, offset):
    return int.from_bytes(
        data[offset:offset + 4], "little"
    )


def inspect_sef(data: bytes, *, jpeg_end: int) -> SEFInventory:
    """Validate the trailer directory and inventory its components."""

    if not isinstance(data, bytes):
        raise SEFError("Expected protected source bytes.")

    if not 2 <= jpeg_end <= len(data):
        raise SEFError("Invalid primary JPEG boundary.")

    if len(data) - jpeg_end < 20:
        raise SEFError("Missing Samsung trailer.")

    if data[-4:] != b"SEFT":
        raise SEFError("Missing Samsung SEFT footer.")

    directory_length = _u32(data, len(data) - 8)

    if not 12 <= directory_length <= MAX_DIRECTORY_SIZE:
        raise SEFError("Invalid SEF directory length.")

    directory_offset = len(data) - 8 - directory_length

    if directory_offset < jpeg_end:
        raise SEFError("SEF directory overlaps the primary JPEG.")

    if data[directory_offset:directory_offset + 4] != b"SEFH":
        raise SEFError("Invalid SEFH directory signature.")

    version = _u32(data, directory_offset + 4)
    count = _u32(data, directory_offset + 8)

    if count > MAX_DIRECTORY_ENTRIES:
        raise SEFError("Too many SEF directory entries.")

    if 12 + 12 * count > directory_length:
        raise SEFError("Truncated SEF directory entries.")

    components = []
    occupied = []

    for index in range(count):
        entry = directory_offset + 12 + 12 * index

        tag = int.from_bytes(
            data[entry + 2:entry + 4], "little"
        )
        negative_offset = _u32(data, entry + 4)
        record_length = _u32(data, entry + 8)

        if record_length < 8:
            raise SEFError("Invalid SEF record length.")

        if negative_offset < record_length:
            raise SEFError("Invalid SEF relative record offset.")

        record_offset = directory_offset - negative_offset
        record_end = record_offset + record_length

        if (
            record_offset < jpeg_end
            or record_end > directory_offset
        ):
            raise SEFError("SEF record exceeds its data area.")

        for start, end in occupied:
            if record_offset < end and record_end > start:
                raise SEFError("Overlapping SEF records.")

        occupied.append((record_offset, record_end))

        name_length = _u32(data, record_offset + 4)

        if name_length > record_length - 8:
            raise SEFError("Invalid SEF record name length.")

        name_start = record_offset + 8
        value_offset = name_start + name_length
        value_length = record_end - value_offset

        name = data[
            name_start:name_start + name_length
        ].decode("utf-8", errors="replace")

        digest = hashlib.sha256(
            data[value_offset:record_end]
        ).hexdigest()

        components.append(
            SEFComponent(
                tag=tag,
                name=name,
                record_offset=record_offset,
                record_length=record_length,
                value_offset=value_offset,
                value_length=value_length,
                sha256=digest,
            )
        )

    return SEFInventory(
        directory_offset=directory_offset,
        directory_length=directory_length,
        version=version,
        components=tuple(components),
    )



def descriptive_sef_suffix(data, *, jpeg_end, allow_mcc_removed=False):
    """Return a strictly qualified descriptive-only Samsung trailer.

    This is not the Samsung HDR representation. No auxiliary
    image or video payload is permitted in the qualified layout.

    When allow_mcc_removed is True, also accept the strictly qualified
    two-record trailer produced by removing (0x0aa1, "MCC_Data").
    """

    inventory = inspect_sef(data, jpeg_end=jpeg_end)

    if inventory.version != 107:
        raise SEFError(
            "Unqualified descriptive SEF directory version."
        )

    trailer_length = len(data) - jpeg_end
    if (
        len(inventory.components) == 3
        and inventory.directory_length == 48
        and trailer_length == 143
    ):
        expected = {
            (0x0a01, "Image_UTC_Data"):
                rb"[0-9]{13}",
            (0x0aa1, "MCC_Data"):
                rb"[0-9]{3}",
            (0x0c61, "Camera_Capture_Mode_Info"):
                rb"1",
        }
    elif (
        allow_mcc_removed
        and len(inventory.components) == 2
        and inventory.directory_length == 36
        and trailer_length == 112
    ):
        expected = {
            (0x0a01, "Image_UTC_Data"):
                rb"[0-9]{13}",
            (0x0c61, "Camera_Capture_Mode_Info"):
                rb"1",
        }
    else:
        raise SEFError(
            "Unqualified descriptive SEF record inventory."
        )

    seen = set()
    cursor = jpeg_end

    ordered = sorted(
        inventory.components,
        key=lambda item: item.record_offset,
    )

    for component in ordered:
        key = (component.tag, component.name)

        if key not in expected or key in seen:
            raise SEFError(
                "Unqualified descriptive SEF component."
            )

        seen.add(key)

        if component.record_offset != cursor:
            raise SEFError(
                "Unaccounted descriptive SEF payload bytes."
            )

        expected_record_header = (
            b"\0\0"
            + component.tag.to_bytes(2, "little")
        )

        actual_record_header = data[
            component.record_offset:
            component.record_offset + 4
        ]

        if actual_record_header != expected_record_header:
            raise SEFError(
                "Descriptive SEF record identifier mismatch."
            )

        end = (
            component.record_offset
            + component.record_length
        )

        value = data[component.value_offset:end]

        if not re.fullmatch(expected[key], value):
            raise SEFError(
                "Unqualified descriptive SEF value."
            )

        cursor = end

    if (
        seen != set(expected)
        or cursor != inventory.directory_offset
    ):
        raise SEFError(
            "Incomplete descriptive SEF component coverage."
        )

    for index in range(len(inventory.components)):
        entry = (
            inventory.directory_offset
            + 12
            + 12 * index
        )

        if data[entry:entry + 2] != b"\0\0":
            raise SEFError(
                "Unqualified descriptive SEF directory flags."
            )

    return data[jpeg_end:]


def descriptive_sef_without_mcc(data, *, jpeg_end):
    """Rebuild a qualified 143-byte descriptive SEF trailer without MCC_Data.

    Preserves Image_UTC_Data and Camera_Capture_Mode_Info verbatim and
    independently verifies the resulting 112-byte, two-record trailer.
    """
    descriptive_sef_suffix(data, jpeg_end=jpeg_end)
    inventory = inspect_sef(data, jpeg_end=jpeg_end)

    kept = [
        component
        for component in sorted(
            inventory.components,
            key=lambda item: item.record_offset,
        )
        if (component.tag, component.name) != (0x0aa1, "MCC_Data")
    ]

    if len(kept) != 2:
        raise SEFError("Unexpected descriptive SEF record count after MCC removal.")

    body = bytearray()
    entries = []
    for component in kept:
        start = len(body)
        chunk = data[
            component.record_offset:
            component.record_offset + component.record_length
        ]
        body.extend(chunk)
        entries.append((component.tag, start, len(chunk)))

    directory_offset = len(body)
    directory = bytearray(b"SEFH")
    directory.extend(inventory.version.to_bytes(4, "little"))
    directory.extend(len(entries).to_bytes(4, "little"))
    for tag, start, length in entries:
        directory.extend(b"\0\0")
        directory.extend(tag.to_bytes(2, "little"))
        directory.extend((directory_offset - start).to_bytes(4, "little"))
        directory.extend(length.to_bytes(4, "little"))

    suffix = (
        bytes(body)
        + bytes(directory)
        + len(directory).to_bytes(4, "little")
        + b"SEFT"
    )
    rebuilt = data[:jpeg_end] + suffix
    if descriptive_sef_suffix(
        rebuilt, jpeg_end=jpeg_end, allow_mcc_removed=True
    ) != suffix:
        raise SEFError("Descriptive SEF MCC removal verification failed.")
    return suffix


def restore_descriptive_sef(primary, suffix, *, allow_mcc_removed=False):
    """Reassemble a private JPEG derivative and validate its trailer."""

    from kim_jpeg_gainmap import scan

    end, _ = scan(primary)

    if end != len(primary):
        raise SEFError(
            "Rebuilt primary JPEG already has trailing data."
        )

    result = primary + suffix

    if descriptive_sef_suffix(
        result,
        jpeg_end=end,
        allow_mcc_removed=allow_mcc_removed,
    ) != suffix:
        raise SEFError(
            "Descriptive SEF reconstruction verification failed."
        )

    return result


@dataclass(frozen=True)
class SamsungHDRParts:
    """Separated components from a qualified Samsung HDR JPEG."""

    primary: bytes
    gain_map: bytes
    sef_suffix: bytes
    inventory: SEFInventory


def split_samsung_hdr(
    data: bytes,
    *,
    primary_end: int | None = None,
    scan_jpeg=None,
) -> SamsungHDRParts:
    """Split a JPEG + gain-map JPEG + SEF suffix.

    The SEF directory must point to bounded, contiguous records
    immediately following the independent gain-map JPEG.

    Does not modify, decode or rewrite any component.
    """

    if scan_jpeg is None:
        from kim_jpeg_gainmap import scan as scan_jpeg

    if primary_end is None:
        primary_end, _ = scan_jpeg(data)

    if not 4 <= primary_end < len(data):
        raise SEFError("Invalid primary JPEG boundary.")

    inventory = inspect_sef(data, jpeg_end=primary_end)

    if not inventory.components:
        raise SEFError("SEF component directory is empty.")

    ordered = sorted(
        inventory.components,
        key=lambda component: component.record_offset,
    )

    gain_end = ordered[0].record_offset

    if gain_end <= primary_end:
        raise SEFError("Missing Samsung HDR gain map.")

    cursor = gain_end

    for component in ordered:
        if component.record_offset != cursor:
            raise SEFError(
                "Unaccounted bytes between SEF records."
            )
        cursor += component.record_length

    if cursor != inventory.directory_offset:
        raise SEFError(
            "Unaccounted bytes before the SEF directory."
        )

    gain = data[primary_end:gain_end]

    if not gain.startswith(b"\xff\xd8"):
        raise SEFError(
            "Samsung HDR gain map is not a JPEG."
        )

    gain_length, _ = scan_jpeg(gain)

    if gain_length != len(gain):
        raise SEFError(
            "Samsung gain-map JPEG boundary mismatch."
        )

    primary = data[:primary_end]
    suffix = data[gain_end:]

    if not suffix.endswith(b"SEFT"):
        raise SEFError("Samsung SEF footer is missing.")

    if primary + gain + suffix != data:
        raise SEFError("Samsung component split is inconsistent.")

    return SamsungHDRParts(
        primary=primary,
        gain_map=gain,
        sef_suffix=suffix,
        inventory=inventory,
    )


def assemble_samsung_hdr(
    original: bytes,
    new_primary: bytes,
    new_gain_map: bytes,
    *,
    scan_jpeg=None,
) -> bytes:
    """Reassemble previously validated JPEG components and SEF.

    Caller must rebuild and validate MPF and XMP references in
    new_primary before this function can be used for publication.
    This function alone does not authorize a derivative.
    """

    if scan_jpeg is None:
        from kim_jpeg_gainmap import scan as scan_jpeg

    original_parts = split_samsung_hdr(
        original,
        scan_jpeg=scan_jpeg,
    )

    for name, component in (
        ("primary", new_primary),
        ("gain map", new_gain_map),
    ):
        if not component.startswith(b"\xff\xd8"):
            raise SEFError(
                f"Rebuilt Samsung {name} is not a JPEG."
            )

        length, _ = scan_jpeg(component)

        if length != len(component):
            raise SEFError(
                f"Rebuilt Samsung {name} has trailing data."
            )

    result = (
        new_primary
        + new_gain_map
        + original_parts.sef_suffix
    )

    checked = split_samsung_hdr(
        result,
        primary_end=len(new_primary),
        scan_jpeg=scan_jpeg,
    )

    if (
        checked.primary != new_primary
        or checked.gain_map != new_gain_map
        or checked.sef_suffix != original_parts.sef_suffix
    ):
        raise SEFError(
            "Samsung HDR reconstruction failed verification."
        )

    original_records = {
        (item.tag, item.name, item.sha256)
        for item in original_parts.inventory.components
    }

    rebuilt_records = {
        (item.tag, item.name, item.sha256)
        for item in checked.inventory.components
    }

    if (
        original_records != rebuilt_records
        or len(original_parts.inventory.components)
        != len(checked.inventory.components)
    ):
        raise SEFError(
            "Samsung SEF records changed during reconstruction."
        )

    return result


def rebuild_samsung_rotated_hdr(
    original: bytes,
    rotated_primary: bytes,
    rotated_gain: bytes,
) -> bytes:
    """Rebuild a qualified Samsung HDR container after 90-degree rotation.

    All image re-encoding happens before this function.
    The existing Pixel HDR engine remains the sole MPF/XMP writer.

    This returns bytes only. It does not authorize publication.
    """
    from kim_jpeg_gainmap import (
        scan,
        payload,
        header,
        rebuild,
        inspect_container,
    )

    source = split_samsung_hdr(original, scan_jpeg=scan)

    def mpf_segment(jpeg):
        end, segments = scan(jpeg)

        if end != len(jpeg):
            raise SEFError("Unexpected JPEG trailer.")

        found = [
            jpeg[item.start:item.end]
            for item in segments
            if item.marker == 0xe2
            and payload(jpeg, item).startswith(b'MPF\x00')
        ]

        if len(found) != 1:
            raise SEFError(
                "Expected exactly one source MPF segment."
            )

        return found[0]

    def restore_mpf(before, after):
        original_mpf = mpf_segment(before)

        end, segments = scan(after)

        if end != len(after):
            raise SEFError("Transformed JPEG has trailing data.")

        if any(
            item.marker == 0xe2
            and payload(after, item).startswith(b'MPF\x00')
            for item in segments
        ):
            raise SEFError(
                "Transformed JPEG unexpectedly contains MPF."
            )

        exif_segments = [
            item for item in segments
            if item.marker == 0xe1
            and payload(after, item).startswith(bytes.fromhex("457869660000"))
        ]

        if exif_segments:
            position = max(item.end for item in exif_segments)
        elif before == source.gain_map:
            # Samsung gain-side MPF has no EXIF predecessor.
            if before != source.gain_map:
                raise SEFError("Unexpected EXIF-free JPEG.")

            if not segments or segments[0].start != 2:
                raise SEFError("Missing initial gain JPEG marker.")

            if segments[0].marker not in (0xdb, 0xe0, 0xe1):
                raise SEFError(
                    "Unsupported gain JPEG initial marker."
                )

            position = segments[0].end
        else:
            raise SEFError(
                "Cannot safely restore primary MPF without EXIF."
            )
        restored = (
            after[:position]
            + original_mpf
            + after[position:]
        )

        if mpf_segment(restored) != original_mpf:
            raise SEFError("MPF restoration failed.")

        return restored

    original_primary_header = header(source.primary)
    original_gain_header = header(source.gain_map)
    new_primary_header = header(rotated_primary)
    new_gain_header = header(rotated_gain)

    for label, before, after in (
        (
            "primary",
            original_primary_header,
            new_primary_header,
        ),
        (
            "gain map",
            original_gain_header,
            new_gain_header,
        ),
    ):
        if (
            after.width != before.height
            or after.height != before.width
        ):
            raise SEFError(
                f"Samsung {label} rotation dimensions are incorrect."
            )

    if (
        original_primary_header.width
        * original_gain_header.height
        != original_primary_header.height
        * original_gain_header.width
    ):
        raise SEFError(
            "Original Samsung gain-map aspect ratio differs."
        )

    # Restore the original MPF segments after ImageMagick has
    # re-encoded each JPEG. The shared HDR engine updates the
    # primary MPF index with the new component lengths.
    primary = restore_mpf(source.primary, rotated_primary)
    gain = restore_mpf(source.gain_map, rotated_gain)

    core = rebuild(
        primary,
        gain,
        len(source.gain_map),
    )

    core_primary_end, _ = scan(core)

    core_primary = core[:core_primary_end]
    core_gain = core[core_primary_end:]

    if core_gain != gain:
        raise SEFError(
            "Shared HDR rebuild modified the gain-map bytes."
        )

    # This checks the MPF index, XMP directory, metadata
    # representation and gain-map geometry in the shared engine.
    inspect_container(core)

    assembled = assemble_samsung_hdr(
        original,
        core_primary,
        core_gain,
        scan_jpeg=scan,
    )

    checked = split_samsung_hdr(
        assembled,
        scan_jpeg=scan,
    )

    if (
        checked.primary != core_primary
        or checked.gain_map != core_gain
        or checked.sef_suffix != source.sef_suffix
    ):
        raise SEFError(
            "Samsung HDR component verification failed."
        )

    if (
        checked.inventory.version != source.inventory.version
        or len(checked.inventory.components)
        != len(source.inventory.components)
    ):
        raise SEFError(
            "Samsung SEF inventory changed unexpectedly."
        )

    return assembled


def qualify_descriptive_sef_data(
    data, *, end=None, segments=None, allow_mcc_removed=False
):
    """Qualify descriptive SEF using one authoritative JPEG inspection."""

    from kim_jpeg_gainmap import (
        scan, payload, XMP, EXTENDED_XMP, ISO, MPF,
        _is_c2pa_app11, _is_benign_empty_app11,
    )

    if end is None or segments is None:
        end, segments = scan(data)

    if end == len(data):
        from kim_jpeg_gainmap import jpeg_primary_has_auxiliary_content

        if jpeg_primary_has_auxiliary_content(data, segments):
            raise SEFError(
                "Raster processing cannot safely preserve "
                "JPEG auxiliary content"
            )

        return b""

    if not data.endswith(b"SEFT"):
        raise SEFError(
            "Raster processing cannot safely preserve "
            "JPEG auxiliary content"
        )

    for segment in segments:
        packet = payload(data, segment)

        if segment.marker == 0xe2 and packet.startswith((ISO, MPF)):
            raise SEFError(
                "Descriptive SEF contains additional JPEG auxiliaries."
            )

        if segment.marker == 0xeb:
            if _is_c2pa_app11(packet):
                raise SEFError(
                    "Samsung descriptive SEF with signed C2PA "
                    "Content Credentials is not yet qualified "
                    "for pixel processing."
                )

            if not _is_benign_empty_app11(packet):
                raise SEFError(
                    "Samsung descriptive SEF contains "
                    "unqualified APP11 metadata."
                )

        if segment.marker != 0xe1:
            continue

        if packet.startswith(EXTENDED_XMP):
            raise SEFError(
                "Descriptive SEF with extended XMP is unqualified."
            )

        if packet.startswith(XMP) and any(
            marker in packet
            for marker in (
                b"GainMap", b"hdrgm:", b"MotionPhoto",
                b"MicroVideo", b"Container:Directory",
                b"DepthMap", b"GDepth:",
            )
        ):
            raise SEFError(
                "Descriptive SEF contains additional "
                "unqualified auxiliary references."
            )

    return descriptive_sef_suffix(
        data, jpeg_end=end, allow_mcc_removed=allow_mcc_removed
    )


def qualified_descriptive_sef_suffix(source):
    """Inspect a protected source using the shared qualification."""

    from kim_jpeg_gainmap import protected_read

    return qualify_descriptive_sef_data(
        protected_read(str(source))
    )


def restore_descriptive_sef_file(destination, suffix):
    """Restore a qualified trailer in a private JPEG derivative."""

    if not suffix:
        return

    from pathlib import Path
    from kim_jpeg_gainmap import protected_read, scan
    destination = Path(destination)

    data = protected_read(str(destination))
    end, _ = scan(data)

    # A backend may retain the trailer itself. Accept that
    # only if it is exactly the qualified original trailer.
    if end < len(data):
        if descriptive_sef_suffix(
            data,
            jpeg_end=end,
        ) != suffix:
            raise ValueError(
                "JPEG output contains unexpected SEF data."
            )

        return

    result = restore_descriptive_sef(data, suffix)

    # The destination is caller-owned private staging,
    # not an original or public output path.
    destination.write_bytes(result)

    verified = protected_read(str(destination))
    verified_end, _ = scan(verified)

    if descriptive_sef_suffix(
        verified,
        jpeg_end=verified_end,
    ) != suffix:
        raise ValueError(
            "JPEG output did not retain descriptive SEF data."
        )


def inspect_descriptive_sef_candidate(source, *, data=None):
    """Recognize descriptive SEF without rereading supplied source bytes."""

    from kim_jpeg_gainmap import protected_read, scan

    if data is None:
        data = protected_read(str(source))

    if not data.endswith(b"SEFT"):
        return None

    end, segments = scan(data)

    try:
        descriptive_sef_suffix(data, jpeg_end=end)
    except SEFError:
        return None

    suffix = qualify_descriptive_sef_data(
        data,
        end=end,
        segments=segments,
    )

    if not suffix:
        raise SEFError(
            "Missing qualified descriptive SEF trailer."
        )

    return suffix
