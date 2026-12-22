"""Qualify native grayscale and indexed XCF rendering."""

import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

from kim_xcf_source import inspect, normalize, parse_header
from test_xcf_source import header, signature


def chunk(kind, data):
    return (
        struct.pack(">I", len(data)) + kind + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    )


def seed(path, color_type, row, extra=b""):
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 2, 8, color_type, 0, 0, 0))
        + extra
        + chunk(b"IDAT", zlib.compress((b"\0" + row) * 2))
        + chunk(b"IEND", b"")
    )


CREATE = r'''
import os
import gi
gi.require_version("Gimp", "3.0")
from gi.repository import Gimp, Gio

root = os.environ["KIMNG_COLOR_FIXTURES"]
for name, expected in (("gray", 1), ("graya", 1), ("indexed", 2)):
    image = Gimp.file_load(
        Gimp.RunMode.NONINTERACTIVE,
        Gio.File.new_for_path(root + "/" + name + ".png"),
    )
    if image is None:
        raise RuntimeError("Fixture load failed: " + name)
    try:
        if int(image.get_base_type()) != expected:
            raise RuntimeError("Unexpected fixture color model: " + name)
        if not Gimp.file_save(
            Gimp.RunMode.NONINTERACTIVE, image,
            Gio.File.new_for_path(root + "/" + name + ".xcf"), None,
        ):
            raise RuntimeError("Fixture save failed: " + name)
    finally:
        image.delete()
print("KIMNG_COLOR_FIXTURES_READY", flush=True)
'''


class ColorHeaderTests(unittest.TestCase):
    def test_qualified_models(self):
        for model in (0, 1, 2):
            with self.subTest(model=model):
                self.assertEqual(parse_header(header(base_type=model))[3], 150)


class NativeColorTests(unittest.TestCase):
    def test_native_pixels_and_source_preservation(self):
        gimp = shutil.which("gimp-console") or shutil.which("gimp")
        magick = shutil.which("magick")
        if not gimp or not magick:
            self.skipTest("GIMP 3 and ImageMagick are required")
        version = subprocess.run(
            [gimp, "--version"], capture_output=True, text=True,
            timeout=15, check=True,
        )
        if "version 3." not in version.stdout:
            self.skipTest("GIMP 3 is required")

        with tempfile.TemporaryDirectory(prefix="kimng-xcf-colors-") as tmp:
            root = Path(tmp)
            seed(root / "gray.png", 0, bytes([0, 64, 128, 255]))
            seed(root / "graya.png", 4, bytes([0, 255, 64, 128, 128, 0, 255, 255]))
            palette = (
                chunk(b"PLTE", bytes([0, 0, 0, 255, 0, 0, 0, 255, 0, 255, 255, 255]))
                + chunk(b"tRNS", bytes([255, 128, 0, 255]))
            )
            seed(root / "indexed.png", 3, bytes([0, 1, 2, 3]), palette)

            env = os.environ.copy()
            env["KIMNG_COLOR_FIXTURES"] = str(root)
            for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
                directory = root / key
                directory.mkdir(mode=0o700)
                env[key] = str(directory)

            result = subprocess.run(
                [
                    gimp, "--new-instance", "--no-interface",
                    "--batch-interpreter=python-fu-eval",
                    "--batch=" + CREATE, "--quit",
                ],
                env=env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            self.assertIn("KIMNG_COLOR_FIXTURES_READY", result.stdout, result.stderr[-2000:])

            rows = {
                "gray": bytes([
                    0, 0, 0, 255, 64, 64, 64, 255,
                    128, 128, 128, 255, 255, 255, 255, 255,
                ]),
                "graya": bytes([
                    0, 0, 0, 255, 64, 64, 64, 128,
                    0, 0, 0, 0, 255, 255, 255, 255,
                ]),
                "indexed": bytes([
                    0, 0, 0, 255, 255, 0, 0, 128,
                    0, 0, 0, 0, 255, 255, 255, 255,
                ]),
            }

            for name, row in rows.items():
                with self.subTest(document=name):
                    source = root / (name + ".xcf")
                    os.utime(source, ns=(10**18, 15 * 10**17))
                    before = signature(source)
                    self.assertEqual(inspect(source)[:2], (4, 2))
                    output = normalize(source, root)
                    decoded = subprocess.run(
                        [magick, output, "-depth", "8", "rgba:-"],
                        capture_output=True, check=True, timeout=30,
                    )
                    self.assertEqual(decoded.stdout, row * 2)
                    self.assertEqual(signature(source), before)
                    print("PASS native pixels and alpha:", name, flush=True)


if __name__ == "__main__":
    unittest.main()
