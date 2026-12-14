"""Aligned large-thumbnail MPF descriptive preservation."""

from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

import kim_jpeg_gainmap as jpeg
from kim_jpeg_descriptive import inspect, relocate_mpf, verify


class CanonMPFDescriptiveTests(unittest.TestCase):

    def setUp(self):
        magick = shutil.which("magick")

        if not magick:
            self.skipTest("ImageMagick required")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.jpg"

            for color, size in (
                ("red", "32x24"),
                ("blue", "16x12"),
            ):
                subprocess.run(
                    [magick, "-size", size, "xc:" + color, str(path)],
                    check=True, capture_output=True, timeout=15,
                )

                if color == "red":
                    self.primary = path.read_bytes()
                else:
                    self.secondary = path.read_bytes()

        self.data = self.build()

    def build(self):
        index = (
            b"II" + struct.pack("<HIH", 42, 8, 3)
            + struct.pack("<HHI", 0xb000, 7, 4) + b"0100"
            + struct.pack("<HHII", 0xb001, 4, 1, 2)
            + struct.pack("<HHII", 0xb002, 7, 32, 50)
            + struct.pack("<I", 0)
        )

        self.assertEqual(len(index), 50)

        segment_length = 2 + len(jpeg.MPF) + len(index) + 32
        primary_length = len(self.primary) + segment_length + 2
        gap = (-primary_length) % 512

        self.padding = bytes(
            (i * 37 + 17) % 256 for i in range(gap)
        )

        base = 2 + 4 + len(jpeg.MPF)

        index += struct.pack(
            "<IIIHH",
            0x80030000, primary_length, 0, 2, 0,
        )

        index += struct.pack(
            "<IIIHH",
            0x40010002,
            len(self.secondary),
            primary_length + gap - base,
            0, 0,
        )

        app2 = (
            b"\xff\xe2"
            + struct.pack(">H", segment_length)
            + jpeg.MPF
            + index
        )

        primary = self.primary[:2] + app2 + self.primary[2:]

        self.assertEqual(len(primary), primary_length)

        return primary + self.padding + self.secondary

    def test_opaque_inter_image_data_qualifies(self):
        info = inspect(self.data)

        self.assertEqual(info.kind, "descriptive-thumbnail")
        self.assertEqual(
            self.data[info.end:],
            self.padding + self.secondary,
        )

    def test_hdr_parser_does_not_accept_thumbnail(self):
        _, segments = jpeg.scan(self.data)

        with self.assertRaises(jpeg.GainMapError):
            jpeg._mp_index_with_offset(self.data, segments)

    def test_opaque_gap_mutation_is_rejected(self):
        info = inspect(self.data)
        self.assertTrue(self.padding)

        changed = bytearray(self.data)
        changed[info.end] ^= 1

        with self.assertRaisesRegex(ValueError, "auxiliary"):
            verify(self.data, bytes(changed), {})

    def test_secondary_substitution_is_rejected(self):
        info = inspect(self.data)
        changed = bytearray(self.data)

        changed[info.end + len(self.padding) + 10] ^= 1

        with self.assertRaises(ValueError):
            verify(self.data, bytes(changed), {})

    def test_aligned_xmp_insertion_relocates_index(self):
        original = inspect(self.data)

        packet = (
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            b'<rdf:Description rdf:about=""/>'
            b'</rdf:RDF></x:xmpmeta>'
        )

        packet += b" " * (
            -(4 + len(jpeg.XMP) + len(packet)) % 512
        )

        app1 = (
            b"\xff\xe1"
            + struct.pack(">H", 2 + len(jpeg.XMP) + len(packet))
            + jpeg.XMP + packet
        )

        self.assertEqual(len(app1) % 512, 0)

        candidate = self.data[:2] + app1 + self.data[2:]
        updated = relocate_mpf(candidate, original)
        after = inspect(updated)

        self.assertEqual(
            updated[after.end:],
            self.data[original.end:],
        )

        verify(
            self.data,
            updated,
            {"XMP-dc:Title": "Reviewed title"},
        )


if __name__ == "__main__":
    unittest.main()
