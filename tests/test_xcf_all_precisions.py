"""Check XCF precision admission and native raster output."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from kim_xcf_source import (
    FLOAT_PRECISIONS, PRECISION_BITS, XCFError, inspect, normalize,
    parse_header, precision_warning, raster_depth,
)
from test_xcf_source import header, signature

NAMES = (
    "U8_LINEAR U8_NON_LINEAR U8_PERCEPTUAL "
    "U16_LINEAR U16_NON_LINEAR U16_PERCEPTUAL "
    "U32_LINEAR U32_NON_LINEAR U32_PERCEPTUAL "
    "HALF_LINEAR HALF_NON_LINEAR HALF_PERCEPTUAL "
    "FLOAT_LINEAR FLOAT_NON_LINEAR FLOAT_PERCEPTUAL "
    "DOUBLE_LINEAR DOUBLE_NON_LINEAR DOUBLE_PERCEPTUAL"
).split()

CREATE = r'''
import os
from gi.repository import Gimp, Gio
root = os.environ["KIMNG_PRECISION_TEST_ROOT"]
for name in os.environ["KIMNG_PRECISION_TEST_NAMES"].split():
    image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(root + "/seed.png"))
    if image is None:
        raise RuntimeError("Fixture load failed")
    try:
        precision = getattr(Gimp.Precision, name)
        if image.get_precision() != precision and not image.convert_precision(precision):
            raise RuntimeError("Precision conversion failed: " + name)
        if not Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, image, Gio.File.new_for_path(root + "/" + name + ".xcf"), None):
            raise RuntimeError("Fixture save failed: " + name)
    finally:
        image.delete()
    image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(root + "/" + name + ".xcf"))
    if image is None:
        raise RuntimeError("Fixture reload failed: " + name)
    try:
        proc = Gimp.get_pdb().lookup_procedure("file-png-export")
        config = proc.create_config()
        config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
        config.set_property("image", image)
        config.set_property("file", Gio.File.new_for_path(root + "/" + name + ".png"))
        for key in ("include-color-profile", "include-exif", "include-iptc"):
            config.set_property(key, True)
        config.set_property("include-xmp", False)
        config.set_property("compression", 0)
        if proc.run(config).index(0) != Gimp.PDBStatusType.SUCCESS:
            raise RuntimeError("Reference export failed: " + name)
    finally:
        image.delete()
print("KIMNG_PRECISION_READY", flush=True)
'''


class PrecisionTests(unittest.TestCase):
    def test_headers_and_warnings(self):
        for precision, bits in PRECISION_BITS.items():
            with self.subTest(precision=precision):
                for model in (0, 1):
                    self.assertEqual(parse_header(header(base_type=model, precision=precision))[3], precision)
                self.assertEqual(raster_depth(precision), 8 if bits == 8 else 16)
                self.assertEqual(bool(precision_warning(precision)), precision in FLOAT_PRECISIONS or bits > 16)
                if precision != 150:
                    with self.assertRaises(XCFError):
                        parse_header(header(base_type=2, precision=precision))
        with self.assertRaises(XCFError):
            parse_header(header(precision=999))

    def test_native_render(self):
        gimp = shutil.which("gimp-console") or shutil.which("gimp")
        magick = shutil.which("magick")
        if not gimp or not magick:
            self.skipTest("GIMP 3 and ImageMagick are required")
        version = subprocess.run([gimp, "--version"], capture_output=True, text=True, timeout=15, check=True)
        if "version 3." not in version.stdout:
            self.skipTest("GIMP 3 is required")

        from test_xcf_color_models import chunk
        import struct
        import zlib

        names = NAMES if os.environ.get("KIMNG_XCF_EXHAUSTIVE") else [
            "U8_LINEAR", "U32_NON_LINEAR", "FLOAT_LINEAR",
        ]
        with tempfile.TemporaryDirectory(prefix="kimng-xcf-precisions-") as tmp:
            root = Path(tmp)
            row = struct.pack(">8H", 0x1234, 0x5678, 0xabcd, 0x8001, 0x4321, 0x9876, 0x2345, 0xffff)
            (root / "seed.png").write_bytes(
                b"\x89PNG\r\n\x1a\n"
                + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 16, 6, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress((b"\0" + row) * 2))
                + chunk(b"IEND", b"")
            )
            env = os.environ.copy()
            env["KIMNG_PRECISION_TEST_ROOT"] = str(root)
            env["KIMNG_PRECISION_TEST_NAMES"] = " ".join(names)
            for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
                directory = root / key
                directory.mkdir(mode=0o700)
                env[key] = str(directory)

            result = subprocess.run(
                [gimp, "--new-instance", "--no-interface", "--batch-interpreter=python-fu-eval",
                 "--batch=" + CREATE, "--quit"],
                env=env, capture_output=True, text=True, timeout=180,
            )
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            self.assertIn("KIMNG_PRECISION_READY", result.stdout, result.stderr[-2000:])

            def read(*args):
                return subprocess.run(
                    [magick, *map(str, args)], capture_output=True, check=True, timeout=30,
                ).stdout

            def pixels(path):
                return read(path, "-endian", "MSB", "-depth", "16", "rgba:-")

            def profile(path):
                data = read(path, "icc:-")
                self.assertGreaterEqual(len(data), 128)
                return data[:24] + data[36:]

            for name in names:
                with self.subTest(precision=name):
                    source = root / (name + ".xcf")
                    os.utime(source, ns=(10**18, 15 * 10**17))
                    before = signature(source)
                    raster = Path(normalize(source, root))
                    with raster.open("rb") as stream:
                        png = stream.read(29)
                    self.assertEqual(struct.unpack(">II", png[16:24]), (2, 2))
                    self.assertEqual(png[24], raster_depth(inspect(source)[3]))
                    self.assertIn(png[25], (2, 6))
                    reference = root / (name + ".png")
                    self.assertEqual(pixels(raster), pixels(reference))
                    self.assertEqual(profile(raster), profile(reference))
                    self.assertEqual(signature(source), before)


if __name__ == "__main__":
    unittest.main()
