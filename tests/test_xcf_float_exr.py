import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from kim_xcf_source import gimp_executable, normalize, encode_float_exr

FIXTURE = r"""
import gi, os, struct
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
from gi.repository import Gimp, Gegl, Gio

image = Gimp.Image.new_with_precision(4, 4, Gimp.ImageBaseType.RGB, Gimp.Precision.FLOAT_LINEAR)
try:
    layer = Gimp.Layer.new(image, "Values", 4, 4, Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, None, 0)
    buffer = layer.get_buffer()
    buffer.set(Gegl.Rectangle.new(0, 0, 4, 4), "RGBA float",
               struct.pack("=64f", *([2.0, -0.125, 0.25, 0.5] * 16)))
    buffer.flush()
    layer.update(0, 0, 4, 4)
    overlay = Gimp.Layer.new(image, "Transparent", 4, 4, Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(overlay, None, 0)
    overlay.fill(Gimp.FillType.TRANSPARENT)
    if not Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, image, Gio.File.new_for_path(os.environ["KIMNG_FIXTURE"])):
        raise RuntimeError("Could not save float XCF fixture")
    print("KIMNG_FLOAT_FIXTURE_OK")
finally:
    image.delete()
"""


@unittest.skipUnless(os.environ.get("KIMNG_TEST_XCF_FLOAT_NATIVE") == "1", "Native qualification is opt-in")
class FloatXCFTests(unittest.TestCase):
    def test_native_float_exr(self):
        gimp = gimp_executable()
        self.assertIsNotNone(gimp, "GIMP 3 is required")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = os.environ.copy()
            for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
                path = root / key
                path.mkdir()
                env[key] = str(path)
            source = root / "fixture.xcf"
            env["KIMNG_FIXTURE"] = str(source)
            result = subprocess.run([
                gimp, "--new-instance", "--no-interface", "--console-messages",
                "--batch-interpreter=python-fu-eval", "--batch=" + FIXTURE, "--quit",
            ], env=env, capture_output=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            self.assertIn(b"KIMNG_FLOAT_FIXTURE_OK", result.stdout, result.stderr.decode(errors="replace"))

            original = source.stat()
            raster = normalize(source, root, float_output=True)
            output = root / "output.exr"
            encode_float_exr(raster, output, (4, 4))
            raw = subprocess.run([
                "ffmpeg", "-v", "error", "-i", str(output), "-f", "rawvideo",
                "-pix_fmt", "gbrapf32le", "-",
            ], check=True, capture_output=True).stdout
            values = struct.unpack("<64f", raw)
            for plane, expected in enumerate((-0.0625, 0.125, 1.0, 0.5)):
                for value in values[plane * 16:(plane + 1) * 16]:
                    self.assertAlmostEqual(value, expected, delta=0.02)
            after = source.stat()
            self.assertEqual((original.st_size, original.st_mtime_ns, original.st_ctime_ns),
                             (after.st_size, after.st_mtime_ns, after.st_ctime_ns))
