"""Native PAM conversion and shared representation validation."""
import copy
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import kim_image_encoding as enc
import kim_preview as preview
from test_tiff_encoder_controls import snapshot


def signature(path):
    return subprocess.check_output(
        ["magick", "identify", "-format", "%#", str(path)],
        text=True,
    ).strip()


def pam_header(width=2, height=2, depth=3, maxval=255,
               model="RGB"):
    return (
        f"P7\nWIDTH {width}\nHEIGHT {height}\n"
        f"DEPTH {depth}\nMAXVAL {maxval}\n"
        f"TUPLTYPE {model}\nENDHDR\n"
    ).encode("ascii")


class PamValidationTests(unittest.TestCase):

    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        self.path = Path(self.workspace.name) / "test.pam"

    def verify(self, data, **kwargs):
        self.path.write_bytes(data)
        return enc.verify_pam_output(self.path, **kwargs)

    def test_valid_raster(self):
        result = self.verify(
            pam_header() + bytes(12),
            dimensions=(2, 2),
            tuple_type="RGB",
            depth=3,
            maxval=255,
        )
        self.assertEqual(result["tuple_type"], "RGB")

    def test_invalid_headers_and_payloads(self):
        header = pam_header()
        cases = {
            "wrong magic": header.replace(b"P7\n", b"P6\n"),
            "missing field": header.replace(b"DEPTH 3\n", b""),
            "duplicate field": header.replace(
                b"DEPTH 3\n", b"DEPTH 3\nDEPTH 3\n"
            ),
            "invalid dimensions": pam_header(width=0),
            "invalid depth": pam_header(depth=4),
            "unsupported precision": pam_header(maxval=1023),
            "unsupported model": pam_header(model="CMYK"),
            "invalid number": header.replace(
                b"WIDTH 2\n", b"WIDTH -2\n"
            ),
            "missing terminator": header.replace(b"ENDHDR\n", b""),
        }

        for name, malformed in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    self.verify(malformed + bytes(12))

        for length in (0, 11, 13, 24):
            with self.subTest(payload_length=length):
                with self.assertRaises(ValueError):
                    self.verify(header + bytes(length))

    def test_independent_representation_expectations(self):
        data = pam_header() + bytes(12)

        for expected in (
            {"dimensions": (3, 2)},
            {"tuple_type": "RGB_ALPHA"},
            {"depth": 4},
            {"maxval": 65535},
        ):
            with self.subTest(expected=expected):
                with self.assertRaises(ValueError):
                    self.verify(data, **expected)

    def test_header_boundary_includes_terminator(self):
        header = pam_header()
        prefix = header.removesuffix(b"ENDHDR\n")

        def padding(length):
            result = bytearray()
            while length:
                size = min(length, 128)
                if size == 1:
                    result.extend(b"\n")
                else:
                    result.extend(b"#" + b"x" * (size - 2) + b"\n")
                length -= size
            return bytes(result)

        for length in (4095, 4096, 4097):
            data = (
                prefix
                + padding(length - len(header))
                + b"ENDHDR\n"
                + bytes(12)
            )

            with self.subTest(header_length=length):
                if length <= 4096:
                    self.verify(data)
                else:
                    with self.assertRaises(ValueError):
                        self.verify(data)

    def test_jxl_consumer_rejects_substitution(self):
        self.path.write_bytes(pam_header() + bytes(12))

        enc._verify_pam_file(self.path, 2, 2, 8, "RGB")

        for bits, model in (
            (16, "RGB"),
            (8, "RGB+Alpha"),
            (8, "Grayscale"),
        ):
            with self.subTest(bits=bits, model=model):
                with self.assertRaises(ValueError):
                    enc._verify_pam_file(
                        self.path, 2, 2, bits, model
                    )


@unittest.skipUnless(shutil.which("magick"), "ImageMagick required")
class PamNativeConversionTests(unittest.TestCase):

    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        self.root = Path(self.workspace.name)

    def make_source(self, model, bits):
        alpha = model.endswith("+Alpha")
        gray = model.startswith("Grayscale")

        if gray:
            gradient = (
                "gradient:rgba(0,0,0,0.2)-rgba(255,255,255,0.8)"
                if alpha else "gradient:black-white"
            )
            flags = [
                "-colorspace", "Gray",
                "-alpha", "on" if alpha else "off",
                "-define", "png:color-type=" + ("4" if alpha else "0"),
                "-define", f"png:bit-depth={bits}",
            ]
            coder = "PNG"
        else:
            gradient = (
                "gradient:rgba(255,0,0,0.2)-rgba(0,0,255,0.8)"
                if alpha else "gradient:red-blue"
            )
            flags = ["-alpha", "on" if alpha else "off"]
            coder = {
                (8, False): "PNG24",
                (8, True): "PNG32",
                (16, False): "PNG48",
                (16, True): "PNG64",
            }[bits, alpha]

        source = self.root / f"{model}-{bits}.png"

        subprocess.run(
            [
                "magick", "-size", "23x17", gradient,
                *flags, "-depth", str(bits),
                f"{coder}:{source}",
            ],
            check=True,
        )

        return source

    def reviewed_plan(self, source):
        config = {"format": "pam"}
        target = source.with_suffix(".pam")

        plan = preview.build_plan(
            "convert", "create",
            [str(source)], config, [str(target)],
        )

        self.assertEqual(plan["entries"][0]["status"], "change")

        return preview.convert_approval_plan(plan)

    def execute(self, plan, source):
        return enc.execute_reviewed_image_batch(
            plan,
            expected_request={
                "operation": "convert",
                "policy": "create",
                "sources": [str(source)],
                "config": {"format": "pam"},
                "destination": "",
            },
        )

    def test_all_eight_native_representations(self):
        for model, (channels, tuple_type) in (
            enc._PAM_CHANNEL_SPECS.items()
        ):
            for bits in (8, 16):
                with self.subTest(model=model, bits=bits):
                    source = self.make_source(model, bits)
                    expected_signature = signature(source)
                    before = snapshot(source)
                    plan = self.reviewed_plan(source)

                    expected = {
                        "model": model,
                        "tuple_type": tuple_type,
                        "depth": channels,
                        "bits": bits,
                        "maxval": 255 if bits == 8 else 65535,
                    }

                    self.assertEqual(
                        plan["entries"][0]["pam_representation"],
                        expected,
                    )

                    result = self.execute(plan, source)
                    self.assertTrue(result[0]["ok"], result)
                    self.assertEqual(snapshot(source), before)

                    target = Path(plan["entries"][0]["target"])

                    enc.verify_pam_output(
                        target, (23, 17),
                        tuple_type=tuple_type,
                        depth=channels,
                        maxval=expected["maxval"],
                    )

                    self.assertEqual(
                        signature(target), expected_signature
                    )

    def test_tampered_representation_never_publishes(self):
        source = self.make_source("RGB+Alpha", 16)
        before = snapshot(source)
        plan = self.reviewed_plan(source)
        target = Path(plan["entries"][0]["target"])

        for mode in ("removed", "substituted"):
            with self.subTest(mode=mode):
                changed = copy.deepcopy(plan)
                entry = changed["entries"][0]

                if mode == "removed":
                    del entry["pam_representation"]
                else:
                    entry["pam_representation"] = {
                        "model": "RGB",
                        "tuple_type": "RGB",
                        "depth": 3,
                        "bits": 8,
                        "maxval": 255,
                    }

                try:
                    result = self.execute(changed, source)
                except ValueError:
                    pass
                else:
                    self.assertFalse(result[0]["ok"], result)

                self.assertFalse(target.exists())
                self.assertEqual(snapshot(source), before)

    def test_failed_output_verification_never_publishes(self):
        source = self.make_source("RGB+Alpha", 16)
        before = snapshot(source)
        plan = self.reviewed_plan(source)
        target = Path(plan["entries"][0]["target"])

        with patch.object(
            enc, "verify_pam_output",
            side_effect=ValueError("Injected PAM verification failure"),
        ) as validator:
            try:
                result = self.execute(plan, source)
            except ValueError:
                pass
            else:
                self.assertFalse(result[0]["ok"], result)

            validator.assert_called()

        self.assertFalse(target.exists())
        self.assertEqual(snapshot(source), before)


if __name__ == "__main__":
    unittest.main()
