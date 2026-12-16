"""Qualification of the shared opaque PNG sample optimization."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import kim_image_encoding as encoding
from kim_process import run_process, source_token


class OpaqueWebPVerificationTests(unittest.TestCase):

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

        self.root = Path(self.directory.name)

    def make(self, name, *args):
        path = self.root / name

        result = run_process(
            ["magick", *args, str(path)],
            timeout=30,
        )

        self.assertEqual(
            result.returncode, 0, result.stderr
        )

        return path

    def identity(self, path):
        return source_token(path.lstat())

    def test_opaque_png_digest_matches_decoder(self):
        for color_type in ("0", "2", "3"):
            with self.subTest(color_type=color_type):
                source = self.make(
                    f"opaque-{color_type}.png",
                    "-size", "37x29",
                    "xc:gray",
                    "-define",
                    f"png:color-type={color_type}",
                )

                identity = self.identity(source)

                actual = encoding._opaque_png_sample_digest(
                    source, identity
                )

                self.assertIsNotNone(actual)

                self.assertEqual(
                    actual,
                    encoding._sample_digest(
                        source, identity, 30
                    ),
                )

    def test_alpha_bearing_png_uses_fallback(self):
        source = self.make(
            "alpha.png",
            "-size", "32x24",
            "xc:rgba(10,20,30,0.5)",
            "-define", "png:color-type=6",
        )

        self.assertIsNone(
            encoding._opaque_png_sample_digest(
                source, self.identity(source)
            )
        )

    def test_indexed_transparency_uses_fallback(self):
        import struct
        import zlib
        import os

        from kim_process import (
            open_inspection_fd,
            png_review_features,
        )

        def chunk(tag, payload):
            return (
                struct.pack(">I", len(payload))
                + tag
                + payload
                + struct.pack(
                    ">I",
                    zlib.crc32(tag + payload) & 0xffffffff,
                )
            )

        source = self.root / "indexed.png"

        source.write_bytes(
            bytes.fromhex("89504e470d0a1a0a")
            + chunk(
                b"IHDR",
                struct.pack(
                    ">IIBBBBB",
                    2, 1, 8, 3, 0, 0, 0,
                ),
            )
            + chunk(b"PLTE", bytes([255, 0, 0, 0, 0, 0]))
            + chunk(b"tRNS", bytes([255, 0]))
            + chunk(b"IDAT", zlib.compress(bytes([0, 0, 1])))
            + chunk(b"IEND", b"")
        )

        fd = open_inspection_fd(source)

        try:
            self.assertEqual(
                png_review_features(fd),
                (False, True),
            )
        finally:
            os.close(fd)

        self.assertIsNone(
            encoding._opaque_png_sample_digest(
                source, self.identity(source)
            )
        )

    def test_opaque_lossy_skips_only_source_decode(self):
        source = self.make(
            "source.png",
            "-size", "32x24", "xc:red",
            "-define", "png:color-type=2",
        )

        output = self.make(
            "output.webp",
            str(source), "-quality", "95",
        )

        with patch.object(
            encoding,
            "_sample_digest",
            wraps=encoding._sample_digest,
        ) as digest:
            encoding.verify_webp_samples(
                source, self.identity(source),
                output, "auto", 95,
            )

            self.assertEqual(digest.call_count, 1)
            self.assertEqual(
                digest.call_args.args[0], output
            )

    def test_unexpected_output_transparency_rejected(self):
        source = self.make(
            "source.png",
            "-size", "32x24", "xc:red",
            "-define", "png:color-type=2",
        )

        output = self.make(
            "transparent.webp",
            "-size", "32x24",
            "xc:rgba(255,0,0,0.5)",
            "-define", "webp:lossless=false",
            "-quality", "95",
        )

        with self.assertRaises(ValueError):
            encoding.verify_webp_samples(
                source, self.identity(source),
                output, "auto", 95,
            )

    def test_explicit_lossless_retains_full_sample_comparison(self):
        source = self.make(
            "source.png",
            "-size", "32x24", "xc:red",
            "-define", "png:color-type=2",
        )

        output = self.make(
            "output.webp",
            str(source),
            "-define", "webp:lossless=true",
        )

        with patch.object(
            encoding,
            "_sample_digest",
            wraps=encoding._sample_digest,
        ) as digest:
            encoding.verify_webp_samples(
                source, self.identity(source),
                output, "lossless", 100,
            )

            self.assertEqual(digest.call_count, 2)

            for call in digest.call_args_list:
                self.assertTrue(call.kwargs["rgba"])

    def test_changed_source_identity_rejected(self):
        source = self.make(
            "source.png",
            "-size", "32x24", "xc:red",
            "-define", "png:color-type=2",
        )

        identity = self.identity(source)

        with source.open("ab") as stream:
            stream.write(b"changed")

        with self.assertRaises((ValueError, OSError)):
            encoding._opaque_png_sample_digest(
                source, identity
            )


    def test_direct_orientation_encoding_equivalence(self):
        from kim_recipe_image import _direct_opaque_webp_eligible

        for orientation in range(1, 9):
            with self.subTest(orientation=orientation):
                source = self.make(
                    f"direct-{orientation}.jpg",
                    "-size", "127x83",
                    "gradient:red-blue",
                    "-fill", "yellow",
                    "-draw", "rectangle 3,5 21,37",
                    "-quality", "93",
                )

                result = run_process([
                    "exiftool",
                    "-overwrite_original",
                    f"-Orientation#={orientation}",
                    str(source),
                ], timeout=30)

                self.assertEqual(
                    result.returncode, 0, result.stderr
                )

                dimensions = (
                    (83, 127) if orientation >= 5
                    else (127, 83)
                )

                state = {
                    "format": "webp",
                    "strip_all": True,
                    "lossless_plan": None,
                    "sample_depth": 8,
                    "overlays": [],
                    "webp_mode": "auto",
                    "quality": 95,
                    "properties": {
                        "source_format": "jpeg",
                        "width": dimensions[0],
                        "height": dimensions[1],
                    },
                }

                operations = ["-auto-orient", "+repage"]

                self.assertTrue(
                    _direct_opaque_webp_eligible(
                        source, operations, state
                    )
                )

                raster = self.make(
                    f"reference-{orientation}.png",
                    str(source), *operations,
                    "-depth", "8",
                    "-define", "png:compression-level=0",
                )

                reference = self.make(
                    f"reference-{orientation}.webp",
                    str(raster),
                    "-quality", "95", "-strip",
                )

                direct = self.make(
                    f"direct-{orientation}.webp",
                    str(source), *operations,
                    "-depth", "8",
                    "-quality", "95", "-strip",
                )

                self.assertEqual(
                    reference.read_bytes(),
                    direct.read_bytes(),
                )

                encoding.verify_opaque_webp_output(
                    direct, dimensions, "auto", 95
                )

                self.assertFalse(
                    _direct_opaque_webp_eligible(
                        source,
                        operations + ["-resize", "50%"],
                        state,
                    )
                )

                for changed in (
                    {"strip_all": False},
                    {"webp_mode": "lossless"},
                    {"quality": 100},
                    {"sample_depth": 16},
                    {"lossless_plan": {"operation": "identity"}},
                    {"overlays": [{"kind": "text"}]},
                ):
                    self.assertFalse(
                        _direct_opaque_webp_eligible(
                            source, operations,
                            dict(state, **changed),
                        )
                    )

    def test_direct_verification_rejects_transparency(self):
        output = self.make(
            "unexpected-alpha.webp",
            "-size", "32x24",
            "xc:rgba(255,0,0,0.5)",
            "-define", "webp:lossless=false",
            "-quality", "95",
        )

        with self.assertRaises(ValueError):
            encoding.verify_opaque_webp_output(
                output, (32, 24), "auto", 95
            )

    def test_direct_verification_rejects_wrong_sample_count(self):
        output = self.make(
            "wrong-size.webp",
            "-size", "32x24",
            "xc:red",
            "-quality", "95",
        )

        with self.assertRaises(ValueError):
            encoding.verify_opaque_webp_output(
                output, (64, 24), "auto", 95
            )


if __name__ == "__main__":
    unittest.main()
