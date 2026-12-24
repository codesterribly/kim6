"""Native DDS conversion and publication qualification."""

import copy
from pathlib import Path
import subprocess
import tempfile
import unittest

import kim_image_encoding as enc
import kim_preview as preview

from test_tiff_encoder_controls import snapshot


class DDSOutputTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="kimng-dds-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def fixture(self, name, options, coder="PNG24"):
        path = self.root / name
        subprocess.run([
            "magick", "-size", "67x49", "gradient:red-blue",
            *options, f"{coder}:{path}",
        ], check=True, capture_output=True)
        return path

    def plan(self, source):
        target = source.with_suffix(".dds")
        config = {"format": "dds"}

        plan = preview.build_plan(
            "convert", "create", [str(source)], config, [str(target)]
        )
        return plan, config, target

    def test_dds_native_publication(self):
        source = self.fixture(
            "opaque.png", ["-alpha", "off", "-depth", "8"]
        )

        before = snapshot(source)
        plan, config, target = self.plan(source)

        entry = plan["entries"][0]
        self.assertEqual(entry["status"], "change", entry)
        self.assertIn("lossy DXT1", str(entry["warnings"]))

        approved = preview.convert_approval_plan(plan)

        request = dict(
            operation="convert",
            policy="create",
            sources=[str(source)],
            config=copy.deepcopy(config),
            destination="",
        )

        result = enc.execute_reviewed_image_batch(
            approved, expected_request=request
        )

        self.assertTrue(result[0]["ok"], result)

        target = Path(approved["entries"][0]["target"])
        enc.verify_dds_output(target, (67, 49))

        self.assertEqual(snapshot(source), before)

        # Wrong encoded format and extra payload must be rejected.
        data = target.read_bytes()
        damaged = self.root / "damaged.dds"

        damaged.write_bytes(data[:84] + b"DXT5" + data[88:])
        with self.assertRaises(ValueError):
            enc.verify_dds_output(damaged, (67, 49))

        damaged.write_bytes(data + b"\0" * 8)
        with self.assertRaises(ValueError):
            enc.verify_dds_output(damaged, (67, 49))

    def test_unqualified_sources_excluded(self):
        sources = (
            (
                self.fixture(
                    "alpha.png",
                    ["-alpha", "set", "-channel", "A",
                     "-evaluate", "set", "50%", "+channel", "-depth", "8"],
                    "PNG32",
                ),
                "srgba",
                "DXT5",
            ),
            (
                self.fixture(
                    "high.png", ["-alpha", "off", "-depth", "16"], "PNG48"
                ),
                "srgb",
                "DXT1",
            ),
        )

        for source, expected_channels, expected_compression in sources:
            with self.subTest(source=source.name):
                before = snapshot(source)
                plan, config, target = self.plan(source)
                entry = plan["entries"][0]

                self.assertEqual(entry["status"], "change", plan)
                self.assertIn("lossy DXT1/DXT5", str(entry["warnings"]))

                approved = preview.convert_approval_plan(plan)
                request = dict(
                    operation="convert", policy="create",
                    sources=[str(source)], config=copy.deepcopy(config), destination="",
                )
                result = enc.execute_reviewed_image_batch(approved, expected_request=request)
                self.assertTrue(result[0]["ok"], result)

                enc.verify_dds_output(target, (67, 49), alpha=source.name == "alpha.png")
                info = subprocess.check_output(
                    ["magick", "identify", "-format", "%m|%w|%h|%z|%[channels]|%[compression]", str(target)],
                    text=True, timeout=10,
                ).strip()
                self.assertTrue(info.startswith("DDS|67|49|8|"), info)
                self.assertIn(expected_channels, info)
                self.assertTrue(info.endswith(f"|{expected_compression}"), info)
                self.assertEqual(snapshot(source), before)

    def test_multiframe_dds_blocked(self):
        with self.assertRaisesRegex(ValueError, "one qualified ordinary"):
            preview.conversion_rules(
                "TIFF", 2, False, False, {"format": "dds"}, "tiff"
            )


if __name__ == "__main__":
    unittest.main()
