import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from kim_image_encoding import (
    _prepare_srgb_raster,
    _encode_specialized_still,
    find_srgb_profile,
    qualify_dds_source,
)
from kim_process import source_token


@unittest.skipUnless(shutil.which("magick"), "ImageMagick unavailable")
class SDRProfileTests(unittest.TestCase):
    def test_profile_is_converted_before_dds(self):
        target = find_srgb_profile()
        alternate = Path("/usr/share/color/icc/compatibleWithAdobeRGB1998.icc")
        if not target or not alternate.is_file():
            self.skipTest("sRGB and Adobe RGB profiles required")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.png"
            subprocess.run([
                "magick", "-size", "16x16", "xc:#a05628",
                "-profile", str(alternate), f"PNG24:{source}",
            ], check=True, capture_output=True)

            original = source.read_bytes()
            identity = source_token(source.lstat())
            qualify_dds_source(source, identity, "PNG")
            raster, _ = _prepare_srgb_raster(source, identity, root)

            def pixels(args):
                return subprocess.run(
                    ["magick", *args, "-depth", "8", "RGB:-"],
                    check=True, capture_output=True,
                ).stdout

            actual = pixels([str(raster)])
            reference = pixels([str(source), "-profile", str(target)])
            unconverted = pixels([str(source)])
            self.assertEqual(actual, reference)
            self.assertNotEqual(actual, unconverted)

            entry = dict(
                source=str(source), identity=identity,
                preview_source=dict(format="PNG", width=16, height=16, frames=1),
            )
            _encode_specialized_still(entry, root / "output.dds", dict(format="dds"))
            self.assertTrue((root / "output.dds").is_file())
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(source_token(source.lstat()), identity)
