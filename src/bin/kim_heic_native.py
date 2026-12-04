"""Headless inspection and temporary-output HEIC orthogonal transforms.

Only the explicitly qualified item graph may be rewritten. The caller owns
the approval, private staging directory, destination and publication.
"""

from __future__ import annotations

import hashlib
import os
import re
import struct
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from kim_isobmff_verify import UnsafeBMFF, read_box_header
from kim_preview import identity, inspection_path
from kim_process import run_process

LIMIT = 32 * 1024 * 1024
PIXELS = 8 * 1024 * 1024
ALPHA = b"urn:mpeg:hevc:2015:auxid:1"
OPERATIONS = {
    "rotate_90": ("-rotate", "90"),
    "rotate_180": ("-rotate", "180"),
    "rotate_270": ("-rotate", "270"),
    "flip_v": ("-flip",),
    "flip_h": ("-flop",),
}
CHECKS = (
    "Encoded extents and properties",
    "Ordered item relationships",
    "Decoded display dimensions and RGBA pixels",
    "Protected source identity",
)


class Unsupported(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Unsupported(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Item:
    item_id: int
    kind: bytes
    name_and_fields: bytes
    protection: int
    extents: tuple
    properties: tuple


@dataclass(frozen=True)
class Inventory:
    brands: tuple
    primary: int
    items: tuple
    references: tuple
    properties: tuple


@dataclass(frozen=True)
class Plan:
    path: str
    operation: str
    source_identity: tuple
    sha256: str
    inventory: Inventory | None
    geometry: tuple
    output_geometry: tuple
    status: str
    reason: str
    method: str = ""
    validation: tuple = CHECKS


class Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def take(self, count):
        end = self.pos + count
        require(end <= len(self.data), "Truncated container field")
        result = self.data[self.pos : end]
        self.pos = end
        return result

    def uint(self, width):
        return int.from_bytes(self.take(width), "big")

    def finish(self):
        require(self.pos == len(self.data), "Trailing or unrecognized container fields")


def box_ranges(data, limit=256):
    """Consume one explicitly selected level. Never recurse into opaque boxes."""
    result = []
    pos = 0
    while pos < len(data):
        require(len(result) < limit, "Box count exceeds inspection limit")
        try:
            kind, body, end = read_box_header(data, pos, len(data))
        except UnsafeBMFF as exc:
            raise Unsupported(str(exc)) from exc
        result.append((kind, body, end))
        pos = end
    return result


def boxes(data, limit=256):
    return [(kind, data[body:end]) for kind, body, end in box_ranges(data, limit)]


def unique(entries):
    result = dict(entries)
    require(len(result) == len(entries), "Duplicate structural box")
    return result


def full(data, allowed):
    reader = Reader(data)
    version = reader.uint(1)
    flags = reader.uint(3)
    require(version in allowed and not flags, "Unsupported FullBox version or flags")
    return version, reader


def packed(kind, body):
    return struct.pack(">I4s", len(body) + 8, kind) + body


def item_info(body):
    version, r = full(body, (0, 1))
    count = r.uint(2 if version == 0 else 4)
    entries = boxes(r.data[r.pos :], 128)
    require(count == len(entries), "Item count disagrees with definitions")
    result = {}
    for kind, data in entries:
        f = Reader(data)
        ver, flags = f.uint(1), f.uint(3)
        require(
            kind == b"infe" and ver in (2, 3) and flags in (0, 1),
            "Unsupported item definition",
        )
        number = f.uint(2 if ver == 2 else 4)
        protection, typ = f.uint(2), f.take(4)
        fields = data[f.pos :]
        require(
            number and number not in result and b"\0" in fields,
            "Invalid item definition",
        )
        result[number] = (typ, fields, protection)
    return result


def locations(body, mdat, idat):
    version, r = full(body, (0, 1, 2))
    sizes, sizes2 = r.uint(1), r.uint(1)
    offset, length, base, index = sizes >> 4, sizes & 15, sizes2 >> 4, sizes2 & 15
    require(
        all(n in (0, 4, 8) for n in (offset, length, base, index))
        and (version or index == 0),
        "Unsupported extent field widths",
    )
    count = r.uint(4 if version == 2 else 2)
    require(0 < count <= 128, "Unsupported location count")
    extents, adjustments = {}, []
    for _ in range(count):
        number = r.uint(4 if version == 2 else 2)
        method = r.uint(2) if version else 0
        require(
            method in (0, 1) and r.uint(2) == 0,
            "External or unsupported item construction",
        )
        medium = idat if method else mdat
        require(medium is not None, "Missing item data container")
        basepos, baseval = r.pos, r.uint(base)
        n = r.uint(2)
        require(
            number not in extents and 0 < n <= 64, "Invalid or excessive item extents"
        )
        if not method and base:
            adjustments.append((basepos, base, baseval))
        parts = []
        for _ in range(n):
            require(r.uint(index) == 0, "Indexed item construction unavailable")
            pos, off = r.pos, r.uint(offset)
            size = r.uint(length)
            start = baseval + off + (medium[0] if method else 0)
            require(
                size > 0 and medium[0] <= start < start + size <= medium[1],
                "Extent outside media",
            )
            if not method and not base:
                require(offset > 0, "No adjustable file offset")
                adjustments.append((pos, offset, off))
            parts.append((start, size))
        extents[number] = tuple(parts)
    r.finish()
    return extents, adjustments


def property_links(body, prop_count):
    r = Reader(body)
    ver, flags = r.uint(1), r.uint(3)
    require(
        ver in (0, 1) and flags in (0, 1), "Unsupported property association layout"
    )
    count = r.uint(4)
    require(count <= 128, "Excessive property associations")
    result = {}
    for _ in range(count):
        num = r.uint(2 if ver == 0 else 4)
        require(num not in result, "Duplicate item property list")
        indices = []
        width = 2 if flags else 1
        high = 1 << (8 * width - 1)
        for _ in range(r.uint(1)):
            val = r.uint(width)
            idx = val & (high - 1)
            require(
                0 < idx <= prop_count and idx not in [p for p, _ in indices],
                "Invalid or repeated property association",
            )
            indices.append((idx, bool(val & high)))
        result[num] = tuple(indices)
    r.finish()
    return result


def references(body, ids):
    version, r = full(body, (0, 1))
    width = 2 if version == 0 else 4
    result = []
    for kind, record in boxes(body[r.pos :]):
        f = Reader(record)
        source, count = f.uint(width), f.uint(2)
        require(source in ids and 0 < count <= 128, "Invalid item reference")
        targets = tuple(f.uint(width) for _ in range(count))
        f.finish()
        require(
            all(t in ids and t != source for t in targets)
            and len(set(targets)) == count,
            "Invalid item reference target",
        )
        result.append((kind, source, targets))
    return tuple(result)


class Container:
    def __init__(self, data):
        require(0 < len(data) <= LIMIT, "HEIC exceeds bounded inspection size")
        top = unique(boxes(data))
        require(
            all(k in top for k in (b"ftyp", b"meta", b"mdat")),
            "Missing HEIF image boxes",
        )
        self.top = top
        offsets = {kind: (body, end) for kind, body, end in box_ranges(data)}
        self.short_headers = sum(len(body) + 8 for body in top.values()) == len(data)
        self.short_headers &= all(
            data[end - len(top[kind]) - 8 : end - len(top[kind]) - 4] != bytes(4)
            for kind, (_, end) in offsets.items()
        )
        self.media_range = offsets[b"mdat"]
        ftyp = top[b"ftyp"]
        require(8 <= len(ftyp) <= 520 and len(ftyp) % 4 == 0, "Invalid brands")
        brands = (ftyp[:4],) + tuple(ftyp[i : i + 4] for i in range(8, len(ftyp), 4))
        require(set(brands) & {b"heic", b"heix", b"mif1"}, "Unrecognized HEIF brands")
        _, r = full(top[b"meta"], (0,))
        self.meta = unique(boxes(r.data[r.pos :]))
        self.short_headers &= sum(len(v) + 8 for v in self.meta.values()) + 4 == len(
            top[b"meta"]
        )
        for key in (b"iloc", b"pitm", b"iprp", b"iinf", b"hdlr"):
            require(key in self.meta, "Missing " + key.decode())
        idat = None
        meta_start = offsets[b"meta"][0] + 4
        for kind, body, end in box_ranges(top[b"meta"][4:]):
            if kind == b"idat":
                idat = (meta_start + body, meta_start + end)
        info = item_info(self.meta[b"iinf"])
        ranges, self.adjustments = locations(self.meta[b"iloc"], offsets[b"mdat"], idat)
        require(set(info) == set(ranges), "Item definitions disagree with locations")
        pv, pr = full(self.meta[b"pitm"], (0, 1))
        primary = pr.uint(2 if pv == 0 else 4)
        pr.finish()
        require(primary in info, "Invalid primary item")
        props = unique(boxes(self.meta[b"iprp"]))
        require(set(props) == {b"ipco", b"ipma"}, "Unsupported property container")
        self.properties = boxes(props[b"ipco"], 120)
        associations = property_links(props[b"ipma"], len(self.properties))
        require(set(associations) <= set(info), "Properties reference unknown item")
        items = tuple(
            Item(i, *definition, ranges[i], associations.get(i, ()))
            for i, definition in info.items()
        )
        refs = references(self.meta[b"iref"], info) if b"iref" in self.meta else ()
        self.inventory = Inventory(brands, primary, items, refs, tuple(self.properties))

    def display_geometry(self):
        inv = self.inventory
        primary = next(i for i in inv.items if i.item_id == inv.primary)
        props = dict(self.properties[idx - 1] for idx, _ in primary.properties)
        ispe = props.get(b"ispe", b"")
        if len(ispe) != 12 or ispe[:4] != bytes(4) or b"clap" in props:
            return ()
        dims = struct.unpack(">II", ispe[4:])
        angle = props.get(b"irot", b"\0")
        if len(angle) != 1 or angle[0] > 3:
            return ()
        return dims[::-1] if angle[0] % 2 else dims

    def qualified_geometry(self):
        inv = self.inventory
        types = {item.kind for item in inv.items}
        require(
            b"tmap" not in types,
            "Derived tone-map item and input images require HDR validation",
        )
        require(
            b"grid" not in types,
            "Derived grid and linked resources require coordinated geometry validation",
        )
        if any(item.kind in (b"mime", b"Exif") for item in inv.items):
            raise Unsupported(
                "Exif or XMP orientation and associations require reconciliation"
            )
        if any(kind == b"thmb" for kind, _, _ in inv.references):
            raise Unsupported(
                "Thumbnail geometry requires coordinated transform validation"
            )
        ordered_extents = sorted(part for item in inv.items for part in item.extents)
        position, media_end = self.media_range
        for start, size in ordered_extents:
            require(start == position, "Overlapping extents or unaccounted media bytes")
            position += size
        require(position == media_end, "Unaccounted media payload")

        require(
            self.short_headers
            and list(self.top) == [b"ftyp", b"meta", b"mdat"]
            and inv.brands[0] == b"heic"
            and set(inv.brands) <= {b"heic", b"mif1", b"miaf"},
            "Unqualified file layout or brands",
        )
        require(
            set(self.meta) <= {b"hdlr", b"iloc", b"iinf", b"pitm", b"iprp", b"iref"},
            "Additional metadata or derived-item storage requires qualification",
        )
        require(
            self.meta[b"hdlr"] == bytes(8) + b"pict" + bytes(13),
            "Unsupported metadata handler",
        )
        require(
            all(
                i.kind == b"hvc1" and i.protection == 0 and i.name_and_fields == b"\0"
                for i in inv.items
            ),
            "Metadata, protected, derived or non-HEVC item requires qualification",
        )
        require(len(inv.items) in (1, 2), "Additional items require qualification")
        auxiliary = [i.item_id for i in inv.items if i.item_id != inv.primary]
        expected = ((b"auxl", auxiliary[0], (inv.primary,)),) if auxiliary else ()
        require(
            inv.references == expected,
            "Thumbnail, derived or additional relationships require qualification",
        )
        require(
            all(
                k in {b"hvcC", b"colr", b"pixi", b"ispe", b"auxC", b"irot", b"imir"}
                for k, _ in self.properties
            ),
            "Crop or additional property requires qualification",
        )
        shapes = []
        for item in inv.items:
            ordered = [self.properties[i - 1] for i, _ in item.properties]
            require(
                all(
                    essential
                    for idx, essential in item.properties
                    if self.properties[idx - 1][0]
                    in (b"hvcC", b"irot", b"imir", b"auxC")
                ),
                "Missing essential property flag",
            )
            props = unique(ordered)
            required = {
                b"ispe",
                b"hvcC",
                b"pixi",
                b"colr" if item.item_id == inv.primary else b"auxC",
            }
            require(
                set(props) - {b"irot", b"imir"} == required,
                "Unqualified image property set",
            )
            if item.item_id != inv.primary:
                require(
                    props[b"auxC"] == bytes(4) + ALPHA + b"\0",
                    "Depth, gain map or unknown auxiliary type",
                )
            else:
                require(
                    props[b"colr"][:4] == b"nclx"
                    and len(props[b"colr"]) == 11
                    and props[b"colr"][4:10] == bytes.fromhex("0001000d0006"),
                    "Unqualified color profile or HDR transfer",
                )
            channels = 3 if item.item_id == inv.primary else 1
            require(
                props[b"pixi"] == bytes(4) + bytes([channels]) + bytes([8]) * channels,
                "Unqualified pixel representation",
            )
            ispe = props[b"ispe"]
            require(len(ispe) == 12 and ispe[:4] == bytes(4), "Invalid spatial extents")
            w, h = struct.unpack(">II", ispe[4:])
            require(
                0 < w <= 8192 and 0 < h <= 8192 and w * h <= PIXELS,
                "Image exceeds decode limits",
            )
            transforms = [kind for kind, _ in ordered if kind in (b"irot", b"imir")]
            require(transforms != [b"imir", b"irot"], "Unqualified property ordering")
            rot = props.get(b"irot", bytes(1))
            mirror = props.get(b"imir")
            require(
                rot in (b"\0", b"\1", b"\2", b"\3") and mirror in (None, b"\0", b"\1"),
                "Invalid orientation property",
            )
            shapes.append((w, h, rot[0], mirror))
        require(
            len(set(shapes)) == 1,
            "Primary and auxiliary geometries or transforms disagree",
        )
        used = {idx for item in inv.items for idx, _ in item.properties}
        require(
            all(
                idx in used or kind in (b"irot", b"imir")
                for idx, (kind, _) in enumerate(self.properties, 1)
            ),
            "Unassociated image property",
        )
        return shapes[0]

    def transform(self, operation):
        _, _, r, mirror = self.qualified_geometry()
        # Canonical representation is CCW rotation followed by horizontal reflection.
        if mirror == b"\0":
            r = (r + 2) % 4
        reflected = mirror is not None
        if operation.startswith("rotate_"):
            steps = int(operation.split("_")[1]) // 90
            r = (r + (steps if reflected else -steps)) % 4
        else:
            if operation == "flip_v":
                r = (r + 2) % 4
            reflected = not reflected
        props = list(self.properties)
        indices = []
        transforms = []
        if r:
            transforms.append((b"irot", bytes([r])))
        if reflected:
            transforms.append((b"imir", b"\1"))
        for pair in transforms:
            if pair not in props:
                props.append(pair)
            indices.append(128 + props.index(pair) + 1)
        require(len(props) <= 120, "Property limit reached")
        items = self.inventory.items
        ipma = bytearray(bytes(4) + len(items).to_bytes(4, "big"))
        for item in items:
            require(item.item_id < 65536, "Wide item identifiers require qualification")
            keep = [
                idx + (128 if essential else 0)
                for idx, essential in item.properties
                if self.properties[idx - 1][0] not in (b"irot", b"imir")
            ]
            ipma += struct.pack(">HB", item.item_id, len(keep) + len(indices)) + bytes(
                keep + indices
            )
        iprp = packed(b"ipco", b"".join(packed(*pair) for pair in props)) + packed(
            b"ipma", ipma
        )
        delta = len(iprp) - len(self.meta[b"iprp"])
        iloc = bytearray(self.meta[b"iloc"])
        for pos, width, val in self.adjustments:
            require(
                0 <= val + delta < 1 << (8 * width),
                "Adjusted extent offset exceeds field width",
            )
            iloc[pos : pos + width] = (val + delta).to_bytes(width, "big")
        meta = dict(self.meta)
        meta.update({b"iloc": iloc, b"iprp": iprp})
        top = dict(self.top)
        top[b"meta"] = bytes(4) + b"".join(packed(k, v) for k, v in meta.items())
        return b"".join(packed(k, v) for k, v in top.items())


def _read(path):
    stamp = tuple(identity(path))
    with inspection_path(path) as (_, fd):
        st = os.fstat(fd)
        require(
            (st.st_dev, st.st_ino) == stamp[:2] and st.st_size <= LIMIT,
            "Changed source or inspection size exceeded",
        )
        with os.fdopen(os.dup(fd), "rb") as src:
            data = src.read(st.st_size + 1)
        require(
            len(data) == st.st_size
            and tuple(identity(path)) == stamp
            and os.fstat(fd).st_atime_ns == st.st_atime_ns,
            "Source changed during protected read",
        )
    return data, stamp


def inspect(path: Path) -> Inventory:
    """Inventory HEIF items, validated extent ranges, properties and references."""
    data, _ = _read(path)
    return Container(data).inventory


def _geometry(shape):
    w, h, r, _ = shape
    return (h, w) if r % 2 else (w, h)


def plan(path: Path, operation: str) -> Plan:
    source = str(Path(path).absolute())
    stamp, sha, inventory, size = (), "", None, ()
    try:
        data, stamp = _read(source)
        sha = digest(data)
        container = Container(data)
        inventory = container.inventory
        size = container.display_geometry()
        require(operation in OPERATIONS, "Unqualified operation")
        out = size[::-1] if operation in ("rotate_90", "rotate_270") else size
        _validated_transform(container, data, operation, out)
        require(tuple(identity(source)) == stamp, "Source changed during planning")
        return Plan(
            source,
            operation,
            stamp,
            sha,
            inventory,
            size,
            out,
            "Ready",
            "",
            "HEIF item orientation with unchanged HEVC extents",
        )
    except (OSError, ValueError) as exc:
        return Plan(
            source, operation, stamp, sha, inventory, size, (), "Blocked", str(exc)
        )


def _decoded(data, operations, size):
    # ImageMagick computes its pixel signature in process. Only a fixed-size
    # summary crosses stdout, including dimensions and the active alpha channel.
    with tempfile.TemporaryFile() as stream:
        stream.write(data)
        stream.seek(0)
        result = run_process(
            [
                "magick",
                "-limit",
                "width",
                "8192",
                "-limit",
                "height",
                "8192",
                "-limit",
                "memory",
                "128MiB",
                "-limit",
                "disk",
                "128MiB",
                "HEIC:-[0]",
                *operations,
                "-alpha",
                "on",
                "-depth",
                "16",
                "-format",
                "%w %h %[channels] %#",
                "info:",
            ],
            stdin=stream,
            timeout=30,
        )
    require(
        result.returncode == 0 and not result.stderr, "ImageMagick HEIC decode failed"
    )
    w, h = size
    require(
        re.fullmatch(
            rf"{w} {h} srgba 4\.0 [0-9a-f]{{64}}",
            result.stdout.decode("ascii", "replace"),
        ),
        "Unexpected decoded geometry, pixel signature or channels",
    )
    return result.stdout


def _validated_transform(original, data, operation, expected_size):
    candidate_bytes = original.transform(operation)
    candidate = Container(candidate_bytes)
    size = _geometry(candidate.qualified_geometry())
    require(
        size == expected_size,
        "Item inventory or derivative geometry disagrees with plan",
    )
    require(
        original.inventory.references == candidate.inventory.references
        and original.top[b"mdat"] == candidate.top[b"mdat"],
        "Payload or reference change",
    )
    for a, b in zip(original.inventory.items, candidate.inventory.items, strict=True):

        def descriptive_properties(container, item):
            return [
                (container.properties[idx - 1], essential)
                for idx, essential in item.properties
                if container.properties[idx - 1][0] not in (b"irot", b"imir")
            ]

        require(
            descriptive_properties(original, a) == descriptive_properties(candidate, b),
            "Associated color, pixel, auxiliary or decoder properties changed",
        )
        require(
            a.item_id == b.item_id and len(a.extents) == len(b.extents),
            "Item topology changed",
        )
        for (p, n), (q, m) in zip(a.extents, b.extents):
            require(
                n == m and data[p : p + n] == candidate_bytes[q : q + m],
                "Item payload changed",
            )
    try:
        expected = _decoded(data, OPERATIONS[operation], size)
        require(
            expected == _decoded(candidate_bytes, (), size),
            "Display or alpha geometry mismatch",
        )
    except subprocess.TimeoutExpired as exc:
        raise Unsupported("Decoder exceeded time limit") from exc
    return candidate_bytes


def execute(approved: Plan, temporary_output: Path) -> None:
    """Write a new path inside the caller's private staging area.

    The caller owns cleanup of the staging area, including a partial temporary
    file on I/O failure. A successful return is required before publication.
    """
    require(
        approved.status == "Ready" and approved.operation in OPERATIONS, "Blocked plan"
    )
    data, stamp = _read(approved.path)
    require(
        stamp == approved.source_identity and digest(data) == approved.sha256,
        "Stale source",
    )
    original = Container(data)
    require(
        original.inventory == approved.inventory, "Source inventory differs from plan"
    )
    candidate_bytes = _validated_transform(
        original, data, approved.operation, approved.output_geometry
    )
    require(tuple(identity(approved.path)) == stamp, "Source changed during validation")
    with Path(temporary_output).open("xb+") as out:
        out.write(candidate_bytes)
        out.seek(0)
        require(
            out.read(len(candidate_bytes) + 1) == candidate_bytes,
            "Temporary file validation failed",
        )
        require(
            tuple(identity(approved.path)) == stamp,
            "Source changed during temporary output",
        )
