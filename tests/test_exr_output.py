"""OpenEXR native publication and linear sample verification."""

import copy
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib

import kim_image_encoding as enc
import kim_preview as preview

from test_tiff_encoder_controls import snapshot


def stored_pixel(path):
    """Read the first ZIP scanline block of a qualified constant RGB fixture."""
    data = path.read_bytes()
    pos = 8
    fields = {}

    while data[pos]:
        end = data.index(0, pos)
        name = data[pos:end]
        pos = end + 1
        end = data.index(0, pos)
        pos = end + 1
        length = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        fields[name] = data[pos:pos + length]
        pos += length

    pos += 1

    x0, y0, x1, y1 = struct.unpack("<4i", fields[b"dataWindow"])
    width = x1 - x0 + 1
    height = y1 - y0 + 1

    channels = []
    block = fields[b"channels"]
    index = 0

    while block[index]:
        end = block.index(0, index)
        channels.append(block[index:end])
        index = end + 17

    offset = struct.unpack_from("<Q", data, pos)[0]
    row, length = struct.unpack_from("<iI", data, offset)

    assert row == y0
    raw_size = width * min(16, height) * len(channels) * 2
    payload = data[offset + 8:offset + 8 + length]

    if length < raw_size:
        predicted = bytearray(zlib.decompress(payload))

        assert len(predicted) == raw_size

        for i in range(1, len(predicted)):
            predicted[i] = (
                predicted[i - 1] + predicted[i] - 128
            ) & 255

        midpoint = (len(predicted) + 1) // 2
        raw = bytearray(len(predicted))
        raw[::2] = predicted[:midpoint]
        raw[1::2] = predicted[midpoint:]
    else:
        raw = payload

    assert len(raw) == raw_size

    return {
        name: struct.unpack_from("<e", raw, i * width * 2)[0]
        for i, name in enumerate(channels)
    }


def linear(value):
    value /= 255
    return (
        value / 12.92
        if value <= 0.04045
        else ((value + 0.055) / 1.055) ** 2.4
    )


class EXROutputTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="kimng-exr-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def source(self, name, depth=8, alpha=False):
        path = self.root / name

        coder = (
            "PNG32" if alpha
            else ("PNG24" if depth == 8 else "PNG48")
        )

        subprocess.run([
            "magick", "-size", "67x49",
            "xc:#8040c0",
            *(
                ["-alpha", "set", "-channel", "A",
                 "-evaluate", "set", "50%", "+channel"]
                if alpha else ["-alpha", "off"]
            ),
            "-depth", str(depth),
            f"{coder}:{path}",
        ], check=True, capture_output=True)

        return path

    def plan(self, source):
        config = {"format": "exr"}

        plan = preview.build_plan(
            "convert", "create", [str(source)], config,
            [str(source.with_suffix(".exr"))]
        )

        return plan, config

    def test_native_half_float_publication(self):
        source = self.source("opaque.png")
        before = snapshot(source)

        plan, config = self.plan(source)

        self.assertEqual(plan["entries"][0]["status"], "change", plan)

        self.assertIn(
            "half-precision floating-point",
            str(plan["entries"][0]["warnings"])
        )

        approved = preview.convert_approval_plan(plan)

        request = dict(
            operation="convert", policy="create",
            sources=[str(source)],
            config=copy.deepcopy(config),
            destination="",
            reviewed_targets={
                str(source): str(source.with_suffix(".exr")),
            },
        )

        result = enc.execute_reviewed_image_batch(
            approved, expected_request=request
        )

        self.assertTrue(result[0]["ok"], result)

        target = Path(approved["entries"][0]["target"])

        enc.verify_exr_output(target, (67, 49))

        actual = stored_pixel(target)

        for name, value in (
            (b"R", 128), (b"G", 64), (b"B", 192)
        ):
            self.assertAlmostEqual(
                actual[name], linear(value), delta=0.0006
            )

        self.assertEqual(snapshot(source), before)

        with self.assertRaisesRegex(ValueError, "geometry differs"):
            enc.verify_exr_output(target, (68, 49))

    def test_alpha_and_high_bit_depth_publication(self):
        for source, expected_channels in (
            (self.source("alpha.png", alpha=True), "srgba"),
            (self.source("high.png", depth=16), "srgb"),
        ):
            with self.subTest(source=source.name):
                before = snapshot(source)
                plan, config = self.plan(source)
                entry = plan["entries"][0]

                self.assertEqual(entry["status"], "change", plan)
                self.assertIn("half-precision floating-point", str(entry["warnings"]))
                self.assertIn("lossless ZIP", str(entry["warnings"]))

                approved = preview.convert_approval_plan(plan)
                request = dict(
                    operation="convert", policy="create",
                    sources=[str(source)],
                    config=copy.deepcopy(config), destination="",
                    reviewed_targets={
                        str(source): str(source.with_suffix(".exr")),
                    },
                )
                result = enc.execute_reviewed_image_batch(approved, expected_request=request)
                self.assertTrue(result[0]["ok"], result)

                target = Path(approved["entries"][0]["target"])
                enc.verify_exr_output(target, (67, 49), alpha=source.name == "alpha.png")
                info = subprocess.check_output(
                    ["magick", "identify", "-format", "%m|%w|%h|%z|%[channels]|%[compression]", str(target)],
                    text=True, timeout=10,
                ).strip()
                self.assertTrue(info.startswith("EXR|67|49|16|"), info)
                self.assertIn(expected_channels, info)
                self.assertTrue(info.endswith("|Zip"), info)
                self.assertEqual(snapshot(source), before)

    def test_multiframe_excluded(self):
        with self.assertRaisesRegex(ValueError, "qualified ordinary"):
            preview.conversion_rules(
                "TIFF", 2, False, False,
                {"format": "exr"}, "tiff"
            )


if __name__ == "__main__":
    unittest.main()
