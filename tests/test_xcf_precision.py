"""Qualify 16-bit integer XCF composites and PNG preservation."""

import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

from kim_image_encoding import encode_verified_conversion, magick_native_quantum_supported
from kim_process import source_token
from kim_xcf_source import XCFError, normalize, parse_header
from test_xcf_color_models import chunk
from test_xcf_source import header, signature

CREATE = r'''
import os
import gi
gi.require_version("Gimp", "3.0")
from gi.repository import Gimp, Gio

root = os.environ["KIMNG_PRECISION_FIXTURES"]
for model in ("rgb", "gray"):
    for name, precision in (
        ("linear", Gimp.Precision.U16_LINEAR),
        ("nonlinear", Gimp.Precision.U16_NON_LINEAR),
        ("perceptual", Gimp.Precision.U16_PERCEPTUAL),
    ):
        image = Gimp.file_load(
            Gimp.RunMode.NONINTERACTIVE,
            Gio.File.new_for_path(root + "/" + model + ".png"),
        )
        if image is None:
            raise RuntimeError("Could not load fixture")
        try:
            if image.get_precision() != precision and not image.convert_precision(precision):
                raise RuntimeError("Could not convert fixture precision")
            if not Gimp.file_save(
                Gimp.RunMode.NONINTERACTIVE, image,
                Gio.File.new_for_path(root + "/" + model + "-" + name + ".xcf"), None,
            ):
                raise RuntimeError("Could not save fixture")
        finally:
            image.delete()
print("KIMNG_PRECISION_FIXTURES_READY", flush=True)
'''


class PrecisionHeaderTests(unittest.TestCase):
    def test_integer_precisions(self):
        for model in (0, 1):
            for precision in (200, 250, 275):
                with self.subTest(model=model, precision=precision):
                    self.assertEqual(
                        parse_header(header(base_type=model, precision=precision))[3],
                        precision,
                    )

    def test_unqualified_precisions_and_indexed(self):
        for model, precision in ((2, 250), (0, 999), (0, 998), (1, 997)):
            with self.subTest(model=model, precision=precision):
                with self.assertRaises(XCFError):
                    parse_header(header(base_type=model, precision=precision))


class NativePrecisionTests(unittest.TestCase):
    def test_native_samples_and_png(self):
        gimp = shutil.which("gimp-console") or shutil.which("gimp")
        magick = shutil.which("magick")
        if not gimp or not magick or not magick_native_quantum_supported():
            self.skipTest("GIMP 3 and ImageMagick Q16 without HDRI are required")

        version = subprocess.run(
            [gimp, "--version"], capture_output=True, text=True, timeout=15, check=True,
        )
        if "version 3." not in version.stdout:
            self.skipTest("GIMP 3 is required")

        with tempfile.TemporaryDirectory(prefix="kimng-xcf-precision-") as tmp:
            root = Path(tmp)
            samples = {
                "rgb": (6, (0x1234, 0x5678, 0xabcd, 0x8001, 0x4321, 0x9876, 0x2345, 0xffff,
                            0x0101, 0x1112, 0x2223, 0x3334, 0xffff, 0x8000, 0x0001, 0xffff)),
                "gray": (4, (0x1234, 0x8001, 0x5678, 0xffff, 0xabcd, 0x3334, 0xffff, 0xffff)),
            }
            for model, (kind, values) in samples.items():
                row = struct.pack(">" + str(len(values)) + "H", *values)
                (root / (model + ".png")).write_bytes(
                    b"\x89PNG\r\n\x1a\n"
                    + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 2, 16, kind, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress((b"\0" + row) * 2))
                    + chunk(b"IEND", b"")
                )

            env = os.environ.copy()
            env["KIMNG_PRECISION_FIXTURES"] = str(root)
            for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
                directory = root / key
                directory.mkdir(mode=0o700)
                env[key] = str(directory)

            result = subprocess.run(
                [gimp, "--new-instance", "--no-interface", "--batch-interpreter=python-fu-eval",
                 "--batch=" + CREATE, "--quit"],
                env=env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            self.assertIn("KIMNG_PRECISION_FIXTURES_READY", result.stdout, result.stderr[-2000:])

            def read_pixels(path):
                data = subprocess.run(
                    [magick, str(path), "-endian", "MSB", "-depth", "16", "rgba:-"],
                    capture_output=True, check=True, timeout=30,
                ).stdout
                return struct.unpack(">" + str(len(data) // 2) + "H", data)

            def profile(path):
                return subprocess.run(
                    [magick, str(path), "icc:-"], capture_output=True, check=True, timeout=30,
                ).stdout

            for model in samples:
                original = read_pixels(root / (model + ".png"))
                for mode in ("linear", "nonlinear", "perceptual"):
                    with self.subTest(model=model, mode=mode):
                        source = root / (model + "-" + mode + ".xcf")
                        os.utime(source, ns=(10**18, 15 * 10**17))
                        before = signature(source)
                        raster = Path(normalize(source, root))
                        self.assertEqual(raster.read_bytes()[24], 16)

                        expected = original
                        if mode == "linear":
                            expected = tuple(
                                v if i % 4 == 3 else round(
                                    (v / 65535 / 12.92 if v / 65535 <= 0.04045
                                     else ((v / 65535 + 0.055) / 1.055) ** 2.4) * 65535
                                )
                                for i, v in enumerate(original)
                            )

                        actual = read_pixels(raster)
                        self.assertEqual(len(actual), len(expected))
                        self.assertLessEqual(max(abs(a - b) for a, b in zip(actual, expected)), 8)

                        destination = root / (model + "-" + mode + "-converted.png")
                        encode_verified_conversion(
                            raster, destination, coder="PNG",
                            expected_identity=source_token(raster.lstat()),
                            expected_dimensions=(4, 2), png_depth="16", png_truecolor=True,
                        )
                        self.assertEqual(read_pixels(destination), actual)
                        self.assertTrue(profile(raster))
                        self.assertEqual(profile(destination), profile(raster))
                        self.assertEqual(signature(source), before)


if __name__ == "__main__":
    unittest.main()
