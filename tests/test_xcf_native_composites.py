
"""Native XCF rendering qualification using disposable generated documents."""
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

from kim_process import run_process
from kim_psd_source import srgb
from kim_xcf_source import inspect, normalize
from test_xcf_source import signature


CREATE = r"""
import json
import os
import gi
gi.require_version("Gimp", "3.0")
from gi.repository import Gimp, Gio

root = os.environ["KIMNG_XCF_FIXTURE_ROOT"]

for name in ("opaque", "transparent", "layered"):
    image = Gimp.file_load(
        Gimp.RunMode.NONINTERACTIVE,
        Gio.File.new_for_path(os.path.join(root, name + ".png")),
    )
    if image is None:
        raise RuntimeError("Could not load fixture seed: " + name)
    try:
        if name == "layered":
            patch = Gimp.file_load_layer(
                Gimp.RunMode.NONINTERACTIVE, image,
                Gio.File.new_for_path(os.path.join(root, "patch.png")),
            )
            if patch is None or not image.insert_layer(patch, None, 0):
                raise RuntimeError("Could not insert visible layer")
            if not patch.set_offsets(16, 12):
                raise RuntimeError("Could not position visible layer")

        hidden = Gimp.file_load_layer(
            Gimp.RunMode.NONINTERACTIVE, image,
            Gio.File.new_for_path(os.path.join(root, "hidden.png")),
        )
        if hidden is None or not image.insert_layer(hidden, None, 0):
            raise RuntimeError("Could not insert hidden layer")
        hidden.set_visible(False)

        target = Gio.File.new_for_path(os.path.join(root, name + ".xcf"))
        if not Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, image, target, None):
            raise RuntimeError("Could not save native XCF: " + name)

        print("KIMNG_FIXTURE=" + json.dumps({
            "name": name,
            "width": image.get_width(),
            "height": image.get_height(),
            "precision": int(image.get_precision()),
            "layers": len(image.get_layers()),
        }))
    finally:
        image.delete()
"""


def png(path, width, height, rgba, profile):
    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
        )
    rows = b"".join(
        b"\0" + rgba[y * width * 4:(y + 1) * width * 4]
        for y in range(height)
    )
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"iCCP", b"Qualification profile\0\0" + zlib.compress(profile))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def rgba_pixels(path):
    result = subprocess.run(
        ["magick", str(path), "-depth", "8", "rgba:-"],
        check=True, capture_output=True, timeout=30,
    )
    return result.stdout


def png_profile(path):
    data = path.read_bytes()
    position = 8
    profiles = []
    while position + 12 <= len(data):
        length = struct.unpack(">I", data[position:position + 4])[0]
        kind = data[position + 4:position + 8]
        payload = data[position + 8:position + 8 + length]
        if kind == b"iCCP":
            _, compressed = payload.split(b"\0", 1)
            if not compressed or compressed[0] != 0:
                raise AssertionError("Unsupported PNG ICC compression")
            profiles.append(zlib.decompress(compressed[1:]))
        position += length + 12
    return profiles


class NativeXCFCompositeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for tool in ("gimp", "magick"):
            if not shutil.which(tool):
                raise unittest.SkipTest(tool + " is required")

        cls.temporary = tempfile.TemporaryDirectory(prefix="kimng-xcf-native-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        cls.profile = Path(srgb()).read_bytes()
        width, height = 64, 48
        blue = bytes((10, 90, 200, 255))
        red = bytes((240, 30, 20, 255))
        green = bytes((0, 255, 0, 255))

        cls.expected = {
            "opaque": blue * width * height,
            "transparent": b"".join(
                red if 16 <= x < 48 and 12 <= y < 36 else bytes(4)
                for y in range(height) for x in range(width)
            ),
            "layered": b"".join(
                red if 16 <= x < 48 and 12 <= y < 36 else blue
                for y in range(height) for x in range(width)
            ),
        }

        for name in cls.expected:
            seed = blue * width * height if name == "layered" else cls.expected[name]
            png(cls.root / (name + ".png"), width, height, seed, cls.profile)
        png(cls.root / "patch.png", 32, 24, red * 32 * 24, cls.profile)
        png(cls.root / "hidden.png", width, height, green * width * height, cls.profile)

        env = os.environ.copy()
        env["KIMNG_XCF_FIXTURE_ROOT"] = str(cls.root)
        env["GEGL_THREADS"] = "2"
        for variable, name in (
            ("XDG_CONFIG_HOME", "config"),
            ("XDG_CACHE_HOME", "cache"),
            ("XDG_DATA_HOME", "data"),
            ("TMPDIR", "tmp"),
        ):
            directory = cls.root / name
            directory.mkdir(mode=0o700)
            env[variable] = str(directory)

        result = run_process(
            [
                shutil.which("gimp"), "--new-instance", "--no-interface",
                "--console-messages", "--batch-interpreter=python-fu-eval",
                "--batch=" + CREATE, "--quit",
            ],
            env=env, timeout=120,
        )
        stdout = result.stdout.decode("utf-8", errors="replace")
        stderr = result.stderr.decode("utf-8", errors="replace")
        if result.returncode:
            raise AssertionError(
                "Native fixture creation failed:\n" + stdout[-2000:] + stderr[-3000:]
            )
        records = [
            json.loads(line.split("=", 1)[1])
            for line in stdout.splitlines()
            if line.startswith("KIMNG_FIXTURE=")
        ]
        if {item["name"] for item in records} != set(cls.expected):
            raise AssertionError("Incomplete native fixture creation:\n" + stdout[-3000:])
        for item in records:
            print("Native fixture:", item, flush=True)

    def test_native_composites_preserve_pixels_profiles_and_sources(self):
        for name, expected in self.expected.items():
            with self.subTest(document=name):
                source = self.root / (name + ".xcf")
                os.utime(source, ns=(10**18, 15 * 10**17))
                before = signature(source)
                observed = inspect(source)
                self.assertEqual((64, 48), observed[:2])
                print(name, "qualified header:", observed, flush=True)

                with tempfile.TemporaryDirectory(
                    prefix="render-", dir=self.root
                ) as workspace:
                    output = Path(normalize(source, workspace))
                    self.assertEqual(expected, rgba_pixels(output))
                    self.assertEqual([self.profile], png_profile(output))
                    self.assertEqual(before, signature(source))
                    self.assertFalse(list(Path(workspace).glob(".xcf-render-*")))

    def test_content_recognition_does_not_require_xcf_extension(self):
        source = self.root / "misnamed.bin"
        shutil.copyfile(self.root / "layered.xcf", source)
        before = signature(source)
        self.assertEqual((64, 48), inspect(source)[:2])
        with tempfile.TemporaryDirectory(dir=self.root) as workspace:
            output = Path(normalize(source, workspace))
            self.assertEqual(self.expected["layered"], rgba_pixels(output))
        self.assertEqual(before, signature(source))


if __name__ == "__main__":
    unittest.main()
