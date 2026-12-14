"""Native fingerprint qualification through the public metadata verifier."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from kim_image_encoding import magick_native_quantum_supported
from kim_metadata_execution import image_fingerprint


@unittest.skipUnless(shutil.which("magick"), "ImageMagick required")
class MetadataFingerprintTests(unittest.TestCase):
    def setUp(self):
        if not magick_native_quantum_supported():
            self.skipTest("native Q16 export required")
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_rgb_jpeg_matches_full_qualification_with_one_pixel_decode(self):
        source = self.root / "source.jpg"
        subprocess.run(
            ["magick", "-size", "32x19", "gradient:red-blue", str(source)],
            capture_output=True, check=True, timeout=15,
        )
        reference = self.root / "reference.bin"
        reference.write_bytes(source.read_bytes())
        expected = image_fingerprint(reference)
        self.assertTrue(expected.startswith(b"JPEG native-sha256:"))
        with patch.object(subprocess, "Popen", wraps=subprocess.Popen) as launches:
            self.assertEqual(image_fingerprint(source), expected)
        decodes = [
            args[0] for args, _ in launches.call_args_list
            if Path(args[0][0]).name == "magick" and "-ping" not in args[0]
            and "-version" not in args[0]
        ]
        self.assertEqual(len(decodes), 1, decodes)

    def test_tiff_alpha_survives_header_that_omits_the_alpha_channel(self):
        source = self.root / "source.tif"
        fingerprints = []
        for alpha in ("25%", "75%"):
            subprocess.run(
                ["magick", "-size", "13x7", "gradient:red-blue", "-alpha", "set",
                 "-channel", "A", "-evaluate", "set", alpha, "+channel",
                 "-depth", "16", str(source)],
                capture_output=True, check=True, timeout=15,
            )
            reference = self.root / "reference.bin"
            reference.write_bytes(source.read_bytes())
            fingerprint = image_fingerprint(source)
            self.assertEqual(fingerprint, image_fingerprint(reference))
            fingerprints.append(fingerprint)
        self.assertNotEqual(*fingerprints)
