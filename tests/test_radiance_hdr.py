"""Focused regression tests for Radiance HDR (.hdr) RGBE qualification."""

import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "bin"))

from kim_image_encoding import (
    _encode_linear_hdr,
    hdr_encoder_available,
    qualify_hdr_source,
    verify_hdr_output,
)
from kim_process import source_token


def _write_pfm(path: Path, width: int, height: int, pixels: list[tuple[float, float, float]]) -> None:
    rows = []
    for y in range(height - 1, -1, -1):
        for x in range(width):
            rows.append(struct.pack("<3f", *pixels[y * width + x]))
    header = f"PF\n{width} {height}\n-1.0\n".encode("ascii")
    path.write_bytes(header + b"".join(rows))


def _read_pfm(path: Path) -> tuple[int, int, list[tuple[float, float, float]]]:
    data = path.read_bytes()
    idx1 = data.index(b"\n")
    idx2 = data.index(b"\n", idx1 + 1)
    width, height = map(int, data[idx1 + 1 : idx2].decode("ascii").split())
    idx3 = data.index(b"\n", idx2 + 1)
    scale = float(data[idx2 + 1 : idx3].decode("ascii").strip())
    fmt = "<" if scale < 0 else ">"
    vals = struct.unpack(f"{fmt}{width * height * 3}f", data[idx3 + 1 :])
    pixels = []
    for y in range(height - 1, -1, -1):
        for x in range(width):
            i = (y * width + x) * 3
            pixels.append(vals[i : i + 3])
    return width, height, pixels


def _decode_rgbe(path: Path) -> tuple[list[str], int, int, list[tuple[float, float, float]]]:
    data = path.read_bytes()
    header_end = data.index(b"\n\n")
    header_lines = data[:header_end].decode("ascii").splitlines()
    pos = header_end + 2
    res_end = data.index(b"\n", pos)
    parts = data[pos:res_end].decode("ascii").split()
    height, width = int(parts[1]), int(parts[3])
    pos = res_end + 1
    rgbe = []
    for _ in range(height):
        if (
            8 <= width <= 0x7FFF
            and pos + 4 <= len(data)
            and data[pos] == 2
            and data[pos + 1] == 2
            and ((data[pos + 2] << 8) | data[pos + 3]) == width
        ):
            pos += 4
            scan = [[0, 0, 0, 0] for _ in range(width)]
            for ch in range(4):
                x = 0
                while x < width:
                    count = data[pos]
                    pos += 1
                    if count > 128:
                        run = count - 128
                        val = data[pos]
                        pos += 1
                        for _ in range(run):
                            scan[x][ch] = val
                            x += 1
                    else:
                        for _ in range(count):
                            scan[x][ch] = data[pos]
                            pos += 1
                            x += 1
            rgbe.extend(tuple(px) for px in scan)
        else:
            for _ in range(width):
                rgbe.append(tuple(data[pos : pos + 4]))
                pos += 4
    decoded = []
    for r, g, b, e in rgbe:
        if e == 0:
            decoded.append((0.0, 0.0, 0.0))
        else:
            scale = math.ldexp(1.0, e - 128 - 8)
            decoded.append((r * scale, g * scale, b * scale))
    return header_lines, width, height, decoded


def _ulp_error(orig: tuple[float, float, float], dec: tuple[float, float, float]) -> float:
    peak = max(orig)
    if peak == 0.0:
        return max(abs(d) for d in dec)
    exp = math.floor(math.log2(peak)) + 1
    step = math.ldexp(1.0, exp - 8)
    return max(abs(d - o) for o, d in zip(orig, dec)) / step


class TestRadianceHDR(unittest.TestCase):
    def test_ffmpeg_hdr_encoder_available(self):
        self.assertTrue(hdr_encoder_available())

    def test_ffmpeg_rgbe_preserves_linear_hdr_range(self):
        pixels = [
            (0.0, 0.0, 0.0),
            (0.001, 0.002, 0.004),
            (0.05, 0.1, 0.2),
            (0.18, 0.18, 0.18),
            (0.5, 0.25, 0.75),
            (1.0, 1.0, 1.0),
            (2.5, 1.25, 0.625),
            (8.0, 16.0, 4.0),
            (100.0, 50.0, 25.0),
            (1000.0, 10.0, 0.1),
            (0.123456, 0.654321, 3.14159),
            (10.5, 20.25, 40.75),
        ]
        width, height = 4, 3
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            src = td / "linear.pfm"
            out = td / "out.hdr"
            dec_pfm = td / "dec.pfm"
            _write_pfm(src, width, height, pixels)

            enc = subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-i", str(src), "-vf", "setsar=1",
                    "-frames:v", "1", "-c:v", "hdr", str(out),
                ],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(enc.returncode, 0, enc.stderr)

            verify_hdr_output(out, (width, height))
            header_lines, dw, dh, decoded = _decode_rgbe(out)
            self.assertEqual((dw, dh), (width, height))
            self.assertIn("FORMAT=32-bit_rle_rgbe", header_lines)
            self.assertIn("PIXASPECT=1.000000", header_lines)

            for orig, dec in zip(pixels, decoded):
                self.assertLessEqual(_ulp_error(orig, dec), 1.0)

            # Dyadic values above and below 1.0 round-trip identically.
            self.assertEqual(decoded[0], (0.0, 0.0, 0.0))
            self.assertEqual(decoded[4], (0.5, 0.25, 0.75))
            self.assertEqual(decoded[5], (1.0, 1.0, 1.0))
            self.assertEqual(decoded[6], (2.5, 1.25, 0.625))
            self.assertEqual(decoded[7], (8.0, 16.0, 4.0))
            self.assertEqual(decoded[8], (100.0, 50.0, 25.0))
            self.assertEqual(decoded[11], (10.5, 20.25, 40.75))

            dec = subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-i", str(out), "-frames:v", "1", "-c:v", "pfm", str(dec_pfm),
                ],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(dec.returncode, 0, dec.stderr)
            pw, ph, p_pix = _read_pfm(dec_pfm)
            self.assertEqual((pw, ph), (width, height))
            self.assertEqual(p_pix, decoded)

    def test_verify_hdr_output_rejects_malformed_files(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            bad_sig = td / "bad_sig.hdr"
            bad_sig.write_bytes(b"NOT_RADIANCE\n\n-Y 1 +X 1\n\x00\x00\x00\x00")
            with self.assertRaises(ValueError):
                verify_hdr_output(bad_sig, (1, 1))

            bad_fmt = td / "bad_fmt.hdr"
            bad_fmt.write_bytes(b"#?RADIANCE\nFORMAT=32-bit_rle_xyze\n\n-Y 1 +X 1\n\x00\x00\x00\x00")
            with self.assertRaises(ValueError):
                verify_hdr_output(bad_fmt, (1, 1))

            bad_dims = td / "bad_dims.hdr"
            bad_dims.write_bytes(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 2 +X 2\n" + b"\x00" * 16)
            with self.assertRaises(ValueError):
                verify_hdr_output(bad_dims, (4, 4))

            truncated = td / "truncated.hdr"
            truncated.write_bytes(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 2 +X 2\n" + b"\x00" * 8)
            with self.assertRaises(ValueError):
                verify_hdr_output(truncated, (2, 2))

    def test_qualify_and_encode_srgb_sources(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            rgb = td / "opaque.png"
            rgba = td / "alpha.png"
            out = td / "opaque.hdr"
            subprocess.run(
                ["magick", "-size", "8x4", "gradient:#204080-#e0a060", "PNG24:" + str(rgb)],
                check=True, timeout=30,
            )
            subprocess.run(
                ["magick", "-size", "8x4", "xc:rgba(128,64,32,0.5)", "PNG32:" + str(rgba)],
                check=True, timeout=30,
            )
            rgb_id = source_token(rgb.lstat())
            profile, depth, alpha = qualify_hdr_source(rgb, rgb_id, "PNG", timeout=30)
            self.assertFalse(alpha)
            self.assertEqual(depth, 8)

            rgba_id = source_token(rgba.lstat())
            with self.assertRaises(ValueError):
                qualify_hdr_source(rgba, rgba_id, "PNG", timeout=30)

            res = _encode_linear_hdr(
                rgb, rgb_id, out, (8, 4), profile=profile, timeout=30,
            )
            self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", errors="replace"))
            verify_hdr_output(out, (8, 4))


if __name__ == "__main__":
    unittest.main()
