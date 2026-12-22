import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kim_image_encoding import classify_conversion_entry, encode_reviewed_conversion_entry
from kim_preview import conversion_rules
from kim_process import source_token


class XcfRoutingTests(unittest.TestCase):
    def test_raster_formats_use_shared_rules(self):
        for fmt in ("png", "jpeg", "tiff", "webp", "heic", "heif", "avif",
                    "jxl", "jp2", "bmp", "exr", "dds", "pdf", "ico"):
            with self.subTest(format=fmt):
                config = {"format": fmt}
                self.assertEqual(
                    conversion_rules("XCF", 1, False, False, config, "xcf"),
                    "change",
                )
                if fmt != "png":
                    self.assertEqual(
                        conversion_rules("XCF", 1, False, False, config, "xcf"),
                        conversion_rules("PNG", 1, False, False, config, "png"),
                    )

    def test_heic_controls_use_raster_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "document.xcf"
            source.write_bytes(b"gimp xcf v011\0" + struct.pack(">IIII", 4, 2, 0, 150))
            entry = {
                "source": str(source), "target": str(root / "output.heic"),
                "identity": source_token(source.lstat()), "publication": "create",
                "status": "change", "destination": {}, "xcf": True, "psd": False,
                "preview_source": {"format": "XCF", "width": 4, "height": 2,
                                   "frames": 1, "animated": False},
            }
            config = {"format": "heic", "heif_quality": "90",
                      "heif_speed": "medium", "heif_depth": "8"}
            category = classify_conversion_entry(entry, config)
            self.assertEqual(category, "ordinary_still")
            seen = []

            def normalize(_source, directory):
                raster = Path(directory) / "raster.png"
                raster.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(16) + b"\x08")
                return str(raster)

            def encode(adapted, destination, settings):
                self.assertFalse(adapted["xcf"])
                self.assertEqual(adapted["preview_source"]["format"], "PNG")
                self.assertEqual(settings["format"], "heic")
                self.assertTrue(Path(adapted["source"]).is_file())
                seen.append(Path(adapted["source"]))

            with patch("kim_xcf_source.normalize", side_effect=normalize), \
                 patch("kim_image_encoding.encode_reviewed_still_entry", side_effect=encode):
                encode_reviewed_conversion_entry(
                    entry, root / "output.heic", config, category=category
                )
            self.assertEqual(len(seen), 1)
            self.assertFalse(seen[0].exists())
            self.assertTrue(source.exists())
