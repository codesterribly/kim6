#!/usr/bin/env python3
"""Lossless, fail-closed GIF full-metadata reconstruction."""

import argparse
from pathlib import Path
import sys


class UnsafeGIF(ValueError):
    pass


def subblocks(data, pos):
    while True:
        if pos >= len(data):
            raise UnsafeGIF("truncated data subblocks")
        count = data[pos]
        pos += 1
        if pos + count > len(data):
            raise UnsafeGIF("invalid data subblock")
        pos += count
        if count == 0:
            return pos


def reconstruct(data, *, observations=None):
    if len(data) < 14 or data[:6] not in (b"GIF87a", b"GIF89a"):
        raise UnsafeGIF("invalid GIF header")

    pos = 13
    packed = data[10]
    if packed & 0x80:
        pos += 3 * (1 << ((packed & 7) + 1))
    if pos >= len(data):
        raise UnsafeGIF("truncated global color table")

    out = bytearray(data[:pos])
    frames = 0
    removed = 0
    ended = False
    pending_delay = None
    frame_delays = []
    repeats = None

    while pos < len(data):
        start = pos
        kind = data[pos]
        pos += 1

        if kind == 0x3B:
            if pos != len(data):
                raise UnsafeGIF("trailing GIF data")
            out.append(kind)
            ended = True
            break

        if kind == 0x2C:
            if pos + 9 > len(data):
                raise UnsafeGIF("truncated image descriptor")
            descriptor = data[pos:pos + 9]
            pos += 9
            if descriptor[8] & 0x80:
                pos += 3 * (1 << ((descriptor[8] & 7) + 1))
            if pos >= len(data):
                raise UnsafeGIF("missing LZW code size")
            if not 2 <= data[pos] <= 8:
                raise UnsafeGIF("invalid LZW code size")
            pos = subblocks(data, pos + 1)
            out.extend(data[start:pos])
            frames += 1

            if observations is not None:
                frame_delays.append(pending_delay)
                pending_delay = None

            continue

        if kind != 0x21 or pos >= len(data):
            raise UnsafeGIF("unrecognized GIF block")

        label = data[pos]
        pos += 1

        if label == 0xF9:
            if (
                pos + 6 > len(data)
                or data[pos] != 4
                or data[pos + 5] != 0
            ):
                raise UnsafeGIF("invalid graphics control extension")

            if observations is not None:
                if pending_delay is not None:
                    raise UnsafeGIF("multiple pending graphics controls")

                pending_delay = int.from_bytes(
                    data[pos + 2:pos + 4], "little"
                )

            pos += 6
            out.extend(data[start:pos])
            continue

        if label == 0xFE:
            pos = subblocks(data, pos)
            removed += 1
            continue

        if label == 0x01:
            if pos + 13 > len(data) or data[pos] != 12:
                raise UnsafeGIF("invalid plain text extension")
            pos = subblocks(data, pos + 13)

            if observations is not None:
                raise UnsafeGIF(
                    "GIF plain-text timing is not qualified"
                )

            out.extend(data[start:pos])
            continue

        if label == 0xFF:
            if pos + 12 > len(data) or data[pos] != 11:
                raise UnsafeGIF("invalid application extension")

            identifier = data[pos + 1:pos + 12]
            payload_start = pos + 12
            pos = subblocks(data, payload_start)

            if identifier in (b"NETSCAPE2.0", b"ANIMEXTS1.0"):
                if observations is not None:
                    payload = data[payload_start:pos]

                    if (
                        len(payload) != 5
                        or payload[:2] != bytes((3, 1))
                        or payload[-1] != 0
                    ):
                        raise UnsafeGIF("unsupported GIF loop extension")

                    if repeats is not None:
                        raise UnsafeGIF("multiple GIF loop declarations")

                    repeats = int.from_bytes(
                        payload[2:4], "little"
                    )

                out.extend(data[start:pos])
            elif identifier == b"XMP DataXMP":
                removed += 1
            else:
                raise UnsafeGIF("unrecognized application extension")
            continue

        raise UnsafeGIF("unsupported GIF extension")

    if not ended or not frames:
        raise UnsafeGIF("GIF trailer or frames missing")

    if observations is not None:
        observations.update({
            "frames": frames,
            "delays": tuple(frame_delays),
            "repeats": repeats,
        })

    return bytes(out), removed



def single_frame_blocks(data):
    """Extract one full-canvas GIF frame and its effective palette."""
    import struct

    if len(data) < 14 or data[:6] not in (b"GIF87a", b"GIF89a"):
        raise UnsafeGIF("Invalid GIF header")

    width, height = struct.unpack_from("<HH", data, 6)

    if not width or not height:
        raise UnsafeGIF("Invalid GIF canvas")

    packed = data[10]
    pos = 13
    palette = b""

    if packed & 0x80:
        length = 3 * (1 << ((packed & 7) + 1))
        palette = data[pos:pos + length]

        if len(palette) != length:
            raise UnsafeGIF("Truncated GIF global palette")

        pos += length

    control = None
    frame = None
    ended = False

    while pos < len(data):
        marker = data[pos]
        pos += 1

        if marker == 0x3b:
            if pos != len(data):
                raise UnsafeGIF("Unexpected GIF trailing data")

            ended = True
            break

        if marker == 0x21:
            if pos >= len(data):
                raise UnsafeGIF("Truncated GIF extension")

            label = data[pos]
            pos += 1

            if label == 0xf9:
                if (
                    control is not None
                    or frame is not None
                    or pos + 6 > len(data)
                    or data[pos] != 4
                    or data[pos + 5] != 0
                ):
                    raise UnsafeGIF("Invalid GIF graphics control")

                control = data[pos + 1:pos + 5]
                pos += 6

            elif label == 0xfe:
                pos = subblocks(data, pos)

            elif label == 0xff:
                if (
                    pos + 12 > len(data)
                    or data[pos] != 11
                ):
                    raise UnsafeGIF("Invalid GIF application extension")

                identifier = data[pos + 1:pos + 12]

                if identifier not in (
                    b"NETSCAPE2.0", b"ANIMEXTS1.0"
                ):
                    raise UnsafeGIF("Unexpected GIF application extension")

                pos = subblocks(data, pos + 12)

            else:
                raise UnsafeGIF("Unsupported GIF extension")

            continue

        if (
            marker != 0x2c
            or frame is not None
            or pos + 9 > len(data)
        ):
            raise UnsafeGIF("Expected one GIF image descriptor")

        descriptor = bytearray(data[pos:pos + 9])
        pos += 9

        left, top, w, h = struct.unpack_from(
            "<HHHH", descriptor
        )

        if (left, top, w, h) != (0, 0, width, height):
            raise UnsafeGIF("Prepared GIF frame does not cover its canvas")

        flags = descriptor[8]

        if flags & 0x80:
            length = 3 * (1 << ((flags & 7) + 1))
            colors = data[pos:pos + length]

            if len(colors) != length:
                raise UnsafeGIF("Truncated GIF local palette")

            pos += length
        else:
            colors = palette

        entries = len(colors) // 3

        if (
            len(colors) % 3
            or not 2 <= entries <= 256
            or entries & (entries - 1)
        ):
            raise UnsafeGIF("Invalid GIF frame palette")

        if control and control[0] & 1 and control[3] >= entries:
            raise UnsafeGIF("Invalid GIF transparency index")

        descriptor[8] = (
            0x80
            | (flags & 0x40)
            | (entries.bit_length() - 2)
        )

        if pos >= len(data) or not 2 <= data[pos] <= 8:
            raise UnsafeGIF("Invalid GIF LZW code size")

        start = pos
        pos = subblocks(data, pos + 1)

        frame = (
            bytes(descriptor),
            colors,
            data[start:pos],
        )

    if not ended or frame is None:
        raise UnsafeGIF("Prepared GIF frame is incomplete")

    return width, height, control, frame


def write_animation_header(stream, width, height, loops):
    """Preserve KIMng's established total-iteration convention."""
    import struct

    if not 1 <= width <= 65535 or not 1 <= height <= 65535:
        raise UnsafeGIF("Invalid GIF canvas dimensions")

    if not 0 <= loops <= 65535:
        raise UnsafeGIF("Invalid GIF loop count")

    stream.write(
        b"GIF89a"
        + struct.pack("<HHBBB", width, height, 0x70, 0, 0)
    )

    if loops != 1:
        repeats = 0 if loops == 0 else loops - 1

        stream.write(
            b"\x21\xff\x0bNETSCAPE2.0\x03\x01"
            + struct.pack("<H", repeats)
            + b"\x00"
        )


def append_animation_frame(stream, data, canvas, delay):
    """Append one independent full-canvas frame without decoding others."""
    import struct

    width, height, control, frame = single_frame_blocks(data)

    if (width, height) != canvas:
        raise UnsafeGIF("Prepared frame differs from approved canvas")

    if not 0 <= delay <= 65535:
        raise UnsafeGIF("Invalid GIF frame delay")

    transparent = bool(control and control[0] & 1)
    index = control[3] if transparent else 0

    # Every frame covers the logical canvas. Restore background
    # between frames to retain independent transparency.
    flags = 8 | int(transparent)

    stream.write(
        b"\x21\xf9\x04"
        + struct.pack("<BHB", flags, delay, index)
        + b"\x00"
    )

    descriptor, palette, compressed = frame

    stream.write(b"\x2c")
    stream.write(descriptor)
    stream.write(palette)
    stream.write(compressed)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--format", choices=("gif",), required=True)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    created = False
    try:
        source = args.input.read_bytes()
        output, removed = reconstruct(source)
        if reconstruct(output) != (output, 0):
            raise UnsafeGIF("output failed revalidation")

        with args.output.open("xb") as stream:
            created = True
            stream.write(output)

        print(f"removed={removed} bytes={len(source)}->{len(output)}")
        return 0
    except (OSError, UnsafeGIF) as exc:
        if created:
            args.output.unlink(missing_ok=True)
        print(f"KIMng GIF refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
