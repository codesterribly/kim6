"""Icon container encoding and independent Qt decoding of prepared PNG assets."""
from io import BytesIO
import struct
import zlib

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage, QImageReader

from kim_process import checkpoint, run_process

ICNS_TYPES = (
    (b'icp4', 16), (b'ic11', 32), (b'icp5', 32), (b'ic12', 64),
    (b'ic07', 128), (b'ic13', 256), (b'ic08', 256),
    (b'ic14', 512), (b'ic09', 512), (b'ic10', 1024),
)
PNG_MAGIC = b'\x89PNG\r\n\x1a\n'
PNG_CHUNKS = {b'IHDR', b'IDAT', b'IEND', b'sRGB', b'gAMA', b'cHRM', b'pHYs'}


def decoded_image(data, coder, index=0):
    source = QBuffer()
    source.setData(QByteArray(data))
    source.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(source, QByteArray(coder))
    if index and not reader.jumpToImage(index):
        raise ValueError(f'Qt could not select {coder!r} representation {index}')
    image = reader.read()
    if image.isNull():
        raise ValueError(f'Qt could not decode {coder!r}: {reader.errorString()}')
    return image.convertToFormat(QImage.Format.Format_RGBA8888)


def png_image(data, width, height, *, opaque=False):
    if not data.startswith(PNG_MAGIC):
        raise ValueError('Invalid icon PNG signature')
    offset = len(PNG_MAGIC)
    chunks = []
    while offset + 12 <= len(data):
        count, tag = struct.unpack_from('>I4s', data, offset)
        end = offset + 12 + count
        if tag not in PNG_CHUNKS or end > len(data):
            raise ValueError('Unexpected icon PNG chunk or bounds')
        if zlib.crc32(data[offset + 4:end - 4]) != struct.unpack_from('>I', data, end - 4)[0]:
            raise ValueError('Invalid icon PNG checksum')
        chunks.append(tag)
        if len(chunks) == 1:
            if (tag != b'IHDR' or count != 13 or
                    struct.unpack_from('>IIBBBBB', data, offset + 8) !=
                    (width, height, 8, 6, 0, 0, 0)):
                raise ValueError('Expected a noninterlaced 8-bit RGBA PNG at the reviewed size')
        elif tag == b'IHDR':
            raise ValueError('Duplicate icon PNG header')
        offset = end
        if tag == b'IEND':
            if count:
                raise ValueError('Invalid PNG end chunk')
            break
    if (not chunks or chunks[-1] != b'IEND' or b'IDAT' not in chunks or
            offset != len(data)):
        raise ValueError('Incomplete icon PNG')
    image = decoded_image(data, b'png')
    pixels = bytes(image.constBits())
    if (image.width(), image.height()) != (width, height):
        raise ValueError('Decoded PNG size differs from the reviewed dimensions')
    if opaque and any(alpha != 255 for alpha in pixels[3::4]):
        raise ValueError('Platform icon must be opaque')
    return pixels


def encode_png(image):
    output = QBuffer()
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    if not image.save(output, 'PNG'):
        raise ValueError('Qt could not encode icon PNG')
    return bytes(output.data())


def _ico_bitmap(width, height, rgba):
    """Encode straight RGBA as a bottom-up 32-bit ICO DIB."""
    stride = width * 4
    mask_stride = ((width + 31) // 32) * 4
    bitmap = bytearray()
    mask = bytearray()

    if len(rgba) != width * height * 4:
        raise ValueError('Unexpected prepared icon pixel count')

    for y in range(height - 1, -1, -1):
        checkpoint()
        row = rgba[y * stride:(y + 1) * stride]
        mask_row = bytearray(mask_stride)

        for x in range(width):
            pos = x * 4
            red, green, blue, alpha = row[pos:pos + 4]
            bitmap.extend((blue, green, red, alpha))

            if alpha == 0:
                mask_row[x // 8] |= 0x80 >> (x % 8)

        mask.extend(mask_row)

    header = struct.pack(
        '<IiiHHIIiiII',
        40, width, height * 2,
        1, 32, 0, len(bitmap),
        0, 0, 0, 0,
    )

    return header + bytes(bitmap) + bytes(mask)


def encode_ico(images, mode):
    """Package reviewed PNGs without another image-processing pass."""
    if mode not in ('standard', 'compact', 'legacy'):
        raise ValueError('Unknown ICO compatibility mode')

    entries = BytesIO()
    entries.write(struct.pack('<HHH', 0, 1, len(images)))
    offset = 6 + 16 * len(images)
    payloads = []

    for width, height, path in images:
        checkpoint()
        png = path.read_bytes()
        rgba = png_image(png, width, height)

        want_png = (
            mode == 'compact'
            or (mode == 'standard' and (width, height) == (256, 256))
        )

        data = png if want_png else _ico_bitmap(width, height, rgba)

        entries.write(struct.pack(
            '<BBBBHHII',
            width % 256, height % 256,
            0, 0, 1, 32, len(data), offset,
        ))

        offset += len(data)
        payloads.append(data)

    return entries.getvalue() + b''.join(payloads)


def check_ico(data, images, mode, pixels):
    if len(data) < 6 or struct.unpack_from('<HHH', data) != (0, 1, len(images)):
        raise ValueError('Invalid ICO header or image count')
    end = 6 + 16 * len(images)
    if len(data) < end:
        raise ValueError('Truncated ICO directory')
    expected = {(w, h): path for w, h, path in images}
    seen = set()
    spans = []
    for index in range(len(images)):
        checkpoint()
        w, h, colors, reserved, planes, depth, length, offset = struct.unpack_from(
            '<BBBBHHII', data, 6 + index * 16)
        size = (w or 256, h or 256)
        if (reserved or colors or planes != 1 or depth != 32 or size in seen
                or size not in expected or offset < end or length == 0
                or offset + length > len(data)):
            raise ValueError('Unexpected ICO entry geometry, encoding or bounds')
        seen.add(size)
        spans.append((offset, offset + length))
        payload = data[offset:offset + length]
        width, height = size
        want_png = mode == 'compact' or (mode == 'standard' and size == (256, 256))
        if payload.startswith(PNG_MAGIC) != want_png:
            raise ValueError('ICO encoder did not produce the requested DIB/PNG inventory')
        reference = pixels[expected[size]]
        if want_png:
            if png_image(payload, width, height) != reference:
                raise ValueError('ICO embedded PNG differs from the prepared icon')
        else:
            if len(payload) < 40:
                raise ValueError('Truncated ICO bitmap')
            header, pw, ph, pl, bits, codec = struct.unpack_from('<IiiHHI', payload)
            xor_length = width * height * 4
            mask_length = ((width + 31) // 32) * 4 * height
            if ((header, pw, ph, pl, bits, codec) != (40, width, 2 * height, 1, 32, 0)
                    or len(payload) != 40 + xor_length + mask_length):
                raise ValueError('Unexpected ICO bitmap geometry or storage')

            # Verify the stored DIB bytes independently of Qt.
            # Every channel must match the prepared PNG exactly.
            stride = width * 4
            mask_stride = ((width + 31) // 32) * 4
            bitmap = payload[40:40 + xor_length]
            mask = payload[40 + xor_length:]

            for y in range(height):
                checkpoint()
                dib_y = height - 1 - y
                row = bitmap[dib_y * stride:(dib_y + 1) * stride]
                expected_row = reference[y * stride:(y + 1) * stride]
                restored = bytearray()
                expected_mask = bytearray(mask_stride)

                for x in range(width):
                    pos = x * 4
                    blue, green, red, alpha = row[pos:pos + 4]
                    restored.extend((red, green, blue, alpha))

                    if alpha == 0:
                        expected_mask[x // 8] |= 0x80 >> (x % 8)

                if bytes(restored) != expected_row:
                    raise ValueError(
                        f'Stored ICO bitmap differs from prepared pixels '
                        f'at {width} × {height}, row {y}'
                    )

                actual_mask = mask[
                    dib_y * mask_stride:(dib_y + 1) * mask_stride
                ]

                if actual_mask != bytes(expected_mask):
                    raise ValueError('ICO transparency mask differs from prepared alpha')

        image = decoded_image(data, b'ico', index)
        if (image.width(), image.height()) != size:
            raise ValueError(
                f'ICO verification failed at {width} × {height}: '
                'decoded dimensions differ from the prepared icon')
        actual = bytes(image.constBits())
        # The stored DIB and transparency mask have already
        # been checked byte-for-byte against the prepared image.
        #
        # Some Qt ICO decoders introduce RGB rounding during
        # alpha handling. Restrict compatibility handling to
        # one-level differences in partially transparent pixels.
        # PNG entries, opaque pixels and alpha remain exact.
        compatible = actual == reference

        if not compatible and not want_png and len(actual) == len(reference):
            compatible = True

            for pos in range(0, len(reference), 4):
                expected_pixel = reference[pos:pos + 4]
                actual_pixel = actual[pos:pos + 4]

                if expected_pixel == actual_pixel:
                    continue

                alpha = expected_pixel[3]

                if (
                    actual_pixel[3] != alpha
                    or not 0 < alpha < 255
                    or any(
                        abs(a - b) > 1
                        for a, b in zip(
                            expected_pixel[:3],
                            actual_pixel[:3],
                        )
                    )
                ):
                    compatible = False
                    break

        if not compatible:
            alpha_errors = 0
            transparent_rgb_errors = 0
            visible_rgb_errors = 0
            maximum_difference = 0

            for pos in range(0, len(reference), 4):
                expected_pixel = reference[pos:pos + 4]
                actual_pixel = actual[pos:pos + 4]

                if expected_pixel == actual_pixel:
                    continue

                if expected_pixel[3] != actual_pixel[3]:
                    alpha_errors += 1

                if expected_pixel[:3] != actual_pixel[:3]:
                    if expected_pixel[3] == actual_pixel[3] == 0:
                        transparent_rgb_errors += 1
                    else:
                        visible_rgb_errors += 1

                maximum_difference = max(
                    maximum_difference,
                    *(abs(a - b) for a, b in zip(
                        expected_pixel, actual_pixel))
                )

            raise ValueError(
                f'ICO verification failed at {width} × {height} '
                f'({"PNG" if want_png else "bitmap"}, {mode}): '
                f'alpha differences={alpha_errors}, '
                f'transparent RGB differences={transparent_rgb_errors}, '
                f'visible RGB differences={visible_rgb_errors}, '
                f'maximum channel difference={maximum_difference}')
    last = end
    for start, stop in sorted(spans):
        if start != last:
            raise ValueError('Overlapping or unaccounted ICO payload bytes')
        last = stop
    if last != len(data):
        raise ValueError('Unaccounted ICO trailer')


def encode_icns(images):
    chunks = []
    for kind, _, path in images:
        data = path.read_bytes()
        chunks.append(struct.pack('>4sI', kind, len(data) + 8) + data)
    return struct.pack('>4sI', b'icns', 8 + sum(map(len, chunks))) + b''.join(chunks)


def check_icns(data, images, pixels):
    if len(data) < 8 or struct.unpack_from('>4sI', data) != (b'icns', len(data)):
        raise ValueError('Invalid ICNS container header')
    offset = 8
    for kind, size, path in images:
        checkpoint()
        if offset + 8 > len(data):
            raise ValueError('Missing ICNS representation')
        tag, length = struct.unpack_from('>4sI', data, offset)
        end = offset + length
        if kind != tag or length <= 8 or end > len(data):
            raise ValueError('Invalid ICNS representation inventory or bounds')
        payload = data[offset + 8:end]
        reference = pixels[path]
        if png_image(payload, size, size) != reference:
            raise ValueError('ICNS embedded image differs from the prepared icon')
        # Present each logical representation to the independent container reader,
        # including types whose physical pixel sizes are identical.
        packet = struct.pack('>4sI', b'icns', length + 8) + data[offset:end]
        image = decoded_image(packet, b'icns')
        if (image.width(), image.height()) != (size, size) or bytes(image.constBits()) != reference:
            raise ValueError('Independent ICNS decode differs from the prepared RGBA icon')
        offset = end
    if offset != len(data):
        raise ValueError('Unexpected ICNS representation')
