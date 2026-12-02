"""Qualified HDR fixtures and production Recipe preservation."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/bin"))

import kim_jpeg_gainmap as hdr
import kim_recipe_core as core

from test_recipes import recipe

FIXTURES = ROOT / "tests/fixtures/hdr"

OPERATIONS = (
    "identity",
    "rotate_90",
    "rotate_180",
    "rotate_270",
    "flip_h",
    "flip_v",
    "transpose",
    "transverse",
)


def source_signature(path):
    data = hdr.protected_read(path)
    st = path.stat()

    return (
        hashlib.sha256(data).hexdigest(),
        st.st_size,
        st.st_atime_ns,
        st.st_mtime_ns,
        st.st_ctime_ns,
    )


class GainMapContainerTests(unittest.TestCase):
    def test_noninteger_gainmap_scale(self):
        from types import SimpleNamespace

        primary = SimpleNamespace(width=4032, height=3024)
        gain = SimpleNamespace(width=512, height=384)

        hdr.validate_gainmap_geometry(primary, gain)

    def test_gainmap_aspect_mismatch_blocked(self):
        from types import SimpleNamespace

        primary = SimpleNamespace(width=4032, height=3024)
        gain = SimpleNamespace(width=512, height=256)

        with self.assertRaises(hdr.GainMapError):
            hdr.validate_gainmap_geometry(primary, gain)

    def test_gainmap_enlargement_blocked(self):
        from types import SimpleNamespace

        primary = SimpleNamespace(width=640, height=384)
        gain = SimpleNamespace(width=1280, height=768)

        with self.assertRaises(hdr.GainMapError):
            hdr.validate_gainmap_geometry(primary, gain)

    def test_reference_containers(self):
        for path in sorted(FIXTURES.glob("*.jpg")):
            with self.subTest(path=path.name):
                data = hdr.protected_read(path)
                base, gain, *_ = hdr.inspect_container(data)

                self.assertEqual(
                    hdr.rebuild(base, gain, len(gain)),
                    data,
                )

    def test_extended_xmp_identifier_attribute(self):
        guid = "A" * 32
        packet = (
            '<x:xmpmeta xmlns:x="adobe:ns:meta/" '
            'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
            'xmlns:xmpNote="http://ns.adobe.com/xmp/note/">'
            '<rdf:RDF><rdf:Description '
            f'xmpNote:HasExtendedXMP="{guid}"/>'
            '</rdf:RDF></x:xmpmeta>'
        ).encode()

        self.assertEqual(
            hdr.extended_xmp_guid(packet),
            guid.encode(),
        )

    def test_extended_xmp_identifier_element(self):
        guid = "B" * 32
        packet = (
            '<x:xmpmeta xmlns:x="adobe:ns:meta/" '
            'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
            'xmlns:xmpNote="http://ns.adobe.com/xmp/note/">'
            '<rdf:RDF><rdf:Description>'
            '<xmpNote:HasExtendedXMP>'
            f'{guid}'
            '</xmpNote:HasExtendedXMP>'
            '</rdf:Description></rdf:RDF></x:xmpmeta>'
        ).encode()

        self.assertEqual(
            hdr.extended_xmp_guid(packet),
            guid.encode(),
        )

    def test_optional_gainmap_xmp_defaults(self):
        packet = (
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/" '
            b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
            b'xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/">'
            b'<rdf:RDF><rdf:Description '
            b'hdrgm:Version="1.0" '
            b'hdrgm:GainMapMax="3" '
            b'hdrgm:HDRCapacityMax="3"/>'
            b'</rdf:RDF></x:xmpmeta>'
        )

        self.assertEqual(
            hdr.xmp_parameters(packet),
            (0.0, 3.0, 1.0, 0.015625, 0.015625, 0.0, 3.0),
        )

    def test_required_gainmap_xmp_parameters(self):
        packet = (
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/" '
            b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
            b'xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/">'
            b'<rdf:RDF><rdf:Description '
            b'hdrgm:Version="1.0"/>'
            b'</rdf:RDF></x:xmpmeta>'
        )

        with self.assertRaises(hdr.GainMapError):
            hdr.xmp_parameters(packet)

    def test_truncation_and_trailers(self):
        data = hdr.protected_read(FIXTURES / "dual.jpg")

        for damaged in (
            data[:-1],
            data[:-100],
            data[:2],
            data+b"unexpected trailer",
            data+b"\xff\xd8\xff\xd9",
        ):
            with self.assertRaises(hdr.GainMapError):
                hdr.inspect_container(damaged)

    def test_invalid_mpf_reference(self):
        data = bytearray(
            hdr.protected_read(FIXTURES / "dual.jpg")
        )

        base, _ = hdr.split(bytes(data))
        _, segments = hdr.scan(base)
        _, offset, _, _, _ = hdr.mp_index(base, segments)

        data[offset+74:offset+78] = b"\0\0\0\1"

        with self.assertRaises(hdr.GainMapError):
            hdr.inspect_container(bytes(data))


@unittest.skipUnless(
    shutil.which("jpegtran") and shutil.which("exiftool"),
    "JPEG tools required",
)
class GainMapFallbackTests(unittest.TestCase):
    def test_non_mcu_gainmap_reencode(self):
        if not shutil.which("magick"):
            self.skipTest("ImageMagick unavailable")

        result = subprocess.run(
            [
                "magick", "-size", "63x65",
                "gradient:",
                "-colorspace", "Gray",
                "-quality", "95",
                "jpeg:-",
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )

        original = result.stdout
        original_header = hdr.header(original)

        self.assertEqual(
            (original_header.width, original_header.height),
            (63, 65),
        )

        with tempfile.TemporaryDirectory(
            prefix="kimng-gain-fallback-test-"
        ) as workspace:
            for operation, expected in (
                ("rotate_90", (65, 63)),
                ("rotate_270", (65, 63)),
                ("flip_h", (63, 65)),
            ):
                transformed = hdr.reencode_gainmap(
                    original, operation, workspace
                )

                result_header = hdr.header(transformed)

                self.assertEqual(
                    (result_header.width, result_header.height),
                    expected,
                )

                self.assertLessEqual(
                    hdr.gain_fallback_mae(
                        original,
                        transformed,
                        operation,
                        workspace,
                    ),
                    hdr.GAIN_REENCODE_MAX_MAE,
                )

                source_apps = [
                    original[s.start:s.end]
                    for s in hdr.scan(original)[1]
                    if 0xe0 <= s.marker <= 0xef
                ]

                result_apps = [
                    transformed[s.start:s.end]
                    for s in hdr.scan(transformed)[1]
                    if 0xe0 <= s.marker <= 0xef
                ]

                self.assertEqual(source_apps, result_apps)


class GainMapExecutionTests(unittest.TestCase):
    def test_all_qualified_transforms(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            for path in sorted(FIXTURES.glob("*.jpg")):
                source = root / path.name
                shutil.copyfile(path, source)

                before = source_signature(source)

                for operation in OPERATIONS:
                    with self.subTest(
                        fixture=path.name,
                        operation=operation,
                    ):
                        approved = hdr.plan(source, operation, True)

                        self.assertIsNotNone(approved)

                        output = root / "output.jpg"

                        hdr.execute(
                            source, output, approved, 1
                        )

                        hdr.verify(
                            output.read_bytes(), approved
                        )

                        self.assertEqual(
                            source_signature(source),
                            before,
                        )

                        output.unlink()

    def test_source_change_after_review(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.jpg"
            output = Path(folder) / "output.jpg"

            shutil.copyfile(FIXTURES / "dual.jpg", source)

            approved = hdr.plan(source, "rotate_90", True)

            with source.open("ab") as stream:
                stream.write(b"changed")

            with self.assertRaises(hdr.GainMapError):
                hdr.execute(source, output, approved, 1)

            self.assertFalse(output.exists())


@unittest.skipUnless(
    all(shutil.which(tool) for tool in (
        "jpegtran", "exiftool", "magick"
    )),
    "Image processing tools required",
)
class GainMapRecipeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def steps(self):
        return [
            {
                "op": "image.jpeg_lossless",
                "transform": "Rotate 90° clockwise",
                "preserve_auxiliary": True,
            },
            {
                "op": "file.rename_output",
                "pattern": "{stem}_preserved",
            },
        ]

    def test_hdr_recipe(self):
        for path in sorted(FIXTURES.glob("*.jpg")):
            with self.subTest(fixture=path.name):
                source = self.root / path.name
                shutil.copyfile(path, source)

                before = source_signature(source)

                results = core.execute(
                    recipe(self.steps()), [source]
                )

                self.assertTrue(results[0]["ok"], results)

                output = Path(results[0]["output"])
                data = output.read_bytes()

                _, _, _, primary, gain = (
                    hdr.inspect_container(data)
                )

                self.assertEqual(
                    (primary.width, primary.height),
                    (384, 640),
                )

                self.assertEqual(
                    (gain.width, gain.height),
                    (96, 160),
                )

                self.assertEqual(
                    source_signature(source),
                    before,
                )

    def test_incompatible_following_steps_blocked(self):
        source = self.root / "source.jpg"

        shutil.copyfile(FIXTURES / "dual.jpg", source)

        incompatible = (
            {"op": "image.compress", "preset": "recommended"},
            {"op": "metadata.strip_all"},
            {"op": "metadata.strip_gps"},
            {"op": "image.resize_percent", "percent": 50},
        )

        for step in incompatible:
            with self.subTest(step=step):
                steps = self.steps()
                steps.insert(1, step)

                rows = core.preview(
                    recipe(steps), [source]
                )

                self.assertTrue(rows[0].problems, rows)

        self.assertEqual(
            list(self.root.glob("*.jpg")), [source]
        )

    def test_motion_photo_or_unknown_trailer_blocks(self):
        source = self.root / "source.jpg"

        shutil.copyfile(FIXTURES / "dual.jpg", source)

        with source.open("ab") as stream:
            stream.write(b"unqualified appended content")

        rows = core.preview(
            recipe(self.steps()), [source]
        )

        self.assertTrue(rows[0].problems, rows)


if __name__ == "__main__":
    unittest.main()
