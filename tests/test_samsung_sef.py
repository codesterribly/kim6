import sys
import unittest
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "src" / "bin")
)

from kim_samsung_sef import inspect_sef, SEFError


def fixture():
    primary = b"\xff\xd8test\xff\xd9"
    name = b"Gain_Map"
    payload = b"synthetic-gain-map"

    record = (
        b"\x00\x00\x00\x00"
        + len(name).to_bytes(4, "little")
        + name
        + payload
    )

    header_start = len(primary) + len(record)
    distance = header_start - len(primary)

    entry = (
        b"\x00\x00"
        + (0x0c21).to_bytes(2, "little")
        + distance.to_bytes(4, "little")
        + len(record).to_bytes(4, "little")
    )

    directory = (
        b"SEFH"
        + (101).to_bytes(4, "little")
        + (1).to_bytes(4, "little")
        + entry
    )

    footer = len(directory).to_bytes(4, "little") + b"SEFT"
    return primary + record + directory + footer, len(primary)


class SamsungSEFTests(unittest.TestCase):
    def test_component_inventory(self):
        data, jpeg_end = fixture()
        result = inspect_sef(data, jpeg_end=jpeg_end)

        self.assertEqual(result.version, 101)
        self.assertEqual(len(result.components), 1)

        component = result.components[0]
        self.assertEqual(component.tag, 0x0c21)
        self.assertEqual(component.name, "Gain_Map")

        self.assertEqual(
            data[
                component.value_offset:
                component.value_offset + component.value_length
            ],
            b"synthetic-gain-map",
        )

    def test_invalid_footer_blocked(self):
        data, jpeg_end = fixture()
        with self.assertRaises(SEFError):
            inspect_sef(data[:-1] + b"X", jpeg_end=jpeg_end)

    def test_invalid_offset_blocked(self):
        data, jpeg_end = fixture()
        broken = bytearray(data)
        directory_offset = (
            len(data) - 8
            - int.from_bytes(data[-8:-4], "little")
        )
        broken[
            directory_offset + 16:
            directory_offset + 20
        ] = (2).to_bytes(4, "little")

        with self.assertRaises(SEFError):
            inspect_sef(bytes(broken), jpeg_end=jpeg_end)

    def test_truncated_directory_blocked(self):
        data, jpeg_end = fixture()
        broken = bytearray(data)
        directory_offset = (
            len(data) - 8
            - int.from_bytes(data[-8:-4], "little")
        )
        broken[
            directory_offset + 8:
            directory_offset + 12
        ] = (100).to_bytes(4, "little")

        with self.assertRaises(SEFError):
            inspect_sef(bytes(broken), jpeg_end=jpeg_end)


if __name__ == "__main__":
    unittest.main()


class SamsungHDRReconstructionTests(unittest.TestCase):

    @staticmethod
    def scan_fixture(data):
        """Find the first synthetic JPEG within a larger container."""
        if not data.startswith(bytes.fromhex("ffd8")):
            raise SEFError("Invalid synthetic JPEG start.")

        end = data.find(bytes.fromhex("ffd9"), 2)

        if end < 0:
            raise SEFError("Missing synthetic JPEG end.")

        return end + 2, []

    @staticmethod
    def sample():
        primary, boundary = fixture()
        gain = b"\xff\xd8gain-map\xff\xd9"

        # Insert the gain map ahead of the SEF records.
        # Relative SEF directory offsets remain valid.
        combined = (
            primary[:boundary]
            + gain
            + primary[boundary:]
        )

        return combined, boundary, gain

    def test_split_preserves_components(self):
        from kim_samsung_sef import split_samsung_hdr

        source, boundary, gain = self.sample()

        parts = split_samsung_hdr(
            source,
            primary_end=boundary,
            scan_jpeg=self.scan_fixture,
        )

        self.assertEqual(
            parts.primary, source[:boundary]
        )
        self.assertEqual(parts.gain_map, gain)
        self.assertEqual(
            parts.primary + parts.gain_map + parts.sef_suffix,
            source,
        )

    def test_identity_roundtrip(self):
        from kim_samsung_sef import (
            split_samsung_hdr,
            assemble_samsung_hdr,
        )

        source, boundary, _ = self.sample()

        parts = split_samsung_hdr(
            source,
            primary_end=boundary,
            scan_jpeg=self.scan_fixture,
        )

        result = assemble_samsung_hdr(
            source,
            parts.primary,
            parts.gain_map,
            scan_jpeg=self.scan_fixture,
        )

        self.assertEqual(result, source)

    def test_changed_component_lengths_preserve_sef(self):
        from kim_samsung_sef import (
            split_samsung_hdr,
            assemble_samsung_hdr,
        )

        source, boundary, _ = self.sample()

        before = split_samsung_hdr(
            source,
            primary_end=boundary,
            scan_jpeg=self.scan_fixture,
        )

        primary = b"\xff\xd8ROTATED-PRIMARY\xff\xd9"
        gain = b"\xff\xd8NEW-GAIN-MAP\xff\xd9"

        result = assemble_samsung_hdr(
            source,
            primary,
            gain,
            scan_jpeg=self.scan_fixture,
        )

        after = split_samsung_hdr(
            result,
            primary_end=len(primary),
            scan_jpeg=self.scan_fixture,
        )

        self.assertEqual(after.primary, primary)
        self.assertEqual(after.gain_map, gain)
        self.assertEqual(
            after.sef_suffix,
            before.sef_suffix,
        )
        self.assertEqual(
            after.inventory.components[0].sha256,
            before.inventory.components[0].sha256,
        )

    def test_unrecognized_gain_map_rejected(self):
        from kim_samsung_sef import assemble_samsung_hdr

        source, boundary, gain = self.sample()

        with self.assertRaises(SEFError):
            assemble_samsung_hdr(
                source,
                source[:boundary],
                b"invalid",
                scan_jpeg=self.scan_fixture,
            )


class SamsungMPFSignatureTests(unittest.TestCase):
    def test_adapter_uses_binary_mpf_identifier(self):
        import ast
        from pathlib import Path
        import kim_samsung_sef

        source = Path(kim_samsung_sef.__file__).read_text()
        tree = ast.parse(source)

        functions = [
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "rebuild_samsung_rotated_hdr"
        ]

        self.assertEqual(len(functions), 1)

        constants = [
            node.value
            for node in ast.walk(functions[0])
            if isinstance(node, ast.Constant)
            and isinstance(node.value, bytes)
        ]

        self.assertEqual(
            constants.count(bytes.fromhex("4d504600")),
            2,
        )

        self.assertNotIn(
            bytes.fromhex("4d50465c783030"),
            constants,
        )
