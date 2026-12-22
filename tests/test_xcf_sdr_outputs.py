import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from kim_image_encoding import _encode_specialized_still, exr_encoder_available
from kim_process import source_token


@unittest.skipUnless(shutil.which("magick"), "ImageMagick unavailable")
class SDRRasterOutputTests(unittest.TestCase):
    def test_alpha_and_16_bit_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.png"
            subprocess.run([
                "magick", "-size", "16x16", "xc:none", "-fill", "#80402080",
                "-draw", "rectangle 4,4 11,11", "-depth", "16", f"PNG64:{source}",
            ], check=True, capture_output=True)
            identity = source_token(source.lstat())
            entry = dict(source=str(source), identity=identity,
                         preview_source=dict(format="PNG", width=16, height=16, frames=1))
            dds = root / "output.dds"
            _encode_specialized_still(entry, dds, dict(format="dds"))
            self.assertEqual(dds.read_bytes()[84:88], b"DXT5")
            if exr_encoder_available():
                exr = root / "output.exr"
                _encode_specialized_still(entry, exr, dict(format="exr"))
                raw = subprocess.run([
                    "ffmpeg", "-v", "error", "-i", str(exr), "-f", "rawvideo",
                    "-pix_fmt", "gbrapf32le", "-",
                ], check=True, capture_output=True).stdout
                values = struct.unpack("<" + "f" * (len(raw) // 4), raw)
                alpha = values[3 * 256:]
                self.assertAlmostEqual(min(alpha), 0.0, places=3)
                self.assertAlmostEqual(max(alpha), 128 / 255, places=2)
                red = values[2 * 256 + 8 * 16 + 8]
                self.assertAlmostEqual(
                    red, (((128 / 255 + 0.055) / 1.055) ** 2.4) * (128 / 255),
                    places=2,
                )
            self.assertEqual(source_token(source.lstat()), identity)
