"""Focused regression tests for Samsung C2PA fail-closed policy and GPS rationals."""

from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "src" / "bin"
if str(BIN) not in sys.path:
    sys.path.insert(0, str(BIN))

from kim_jpeg_gainmap import scan, payload
import kim_metadata_workflow as mw
import kim_preview as kp
from kim_samsung_sef import SEFError, qualify_descriptive_sef_data


def _read_gps_rationals(path):
    data = Path(path).read_bytes()
    _, segs = scan(data)
    exif_bytes = None
    for s in segs:
        if s.marker == 0xE1:
            p = payload(data, s)
            if p.startswith(b"Exif\x00\x00"):
                exif_bytes = p[6:]
                break
    if not exif_bytes:
        return {}
    endian = "<" if exif_bytes[:2] == b"II" else ">"
    ifd0 = struct.unpack_from(endian + "I", exif_bytes, 4)[0]
    n0 = struct.unpack_from(endian + "H", exif_bytes, ifd0)[0]
    gps_off = None
    for i in range(n0):
        tag, typ, cnt, val = struct.unpack_from(endian + "HHII", exif_bytes, ifd0 + 2 + i * 12)
        if tag == 0x8825:
            gps_off = val
            break
    if gps_off is None:
        return {}
    ng = struct.unpack_from(endian + "H", exif_bytes, gps_off)[0]
    out = {}
    names = {1: "LatRef", 2: "Lat", 3: "LonRef", 4: "Lon", 5: "AltRef", 6: "Alt"}
    for i in range(ng):
        eoff = gps_off + 2 + i * 12
        tag, typ, cnt = struct.unpack_from(endian + "HHI", exif_bytes, eoff)
        val_bytes = exif_bytes[eoff + 8 : eoff + 12]
        name = names.get(tag, f"0x{tag:04x}")
        if typ == 2:
            out[name] = val_bytes[:cnt].rstrip(b"\x00").decode("ascii", "replace")
        elif typ == 5:
            off = struct.unpack(endian + "I", val_bytes)[0]
            out[name] = [struct.unpack_from(endian + "II", exif_bytes, off + j * 8) for j in range(cnt)]
    return out


def _build_minimal_samsung_sef_trailer():
    # Minimal version-107 descriptive SEF structure matching SM-S901W layout.
    r1 = b"\x00\x00\x01\n\x0e\x00\x00\x00Image_UTC_Data1752351767748"
    r2 = b"\x00\x00\xa1\n\x08\x00\x00\x00MCC_Data310"
    r3 = b"\x00\x00\x61\x0c\x18\x00\x00\x00Camera_Capture_Mode_Info1"
    body = r1 + r2 + r3
    table = (
        b"SEFH"
        + struct.pack("<II", 107, 3)
        + struct.pack("<HHI", 0, 0x0A01, 0) + struct.pack("<II", len(body), len(r1))
        + struct.pack("<HHI", 0, 0x0AA1, 0) + struct.pack("<II", len(body) - len(r1), len(r2))
        + struct.pack("<HHI", 0, 0x0C61, 0) + struct.pack("<II", len(r3), len(r3))
    )
    return body + table + struct.pack("<I", len(table)) + b"SEFT"


class SamsungC2paAndRationalsTests(unittest.TestCase):

    def test_descriptive_sef_with_c2pa_app11_fails_closed(self):
        if not shutil.which("magick"):
            self.skipTest("magick required")

        with tempfile.TemporaryDirectory(prefix="kimng-sam-c2pa-") as td:
            img = Path(td) / "base.jpg"
            subprocess.run(["magick", "-size", "32x32", "xc:#335577", str(img)], check=True)
            base = img.read_bytes()
            # Insert a minimal APP11 segment carrying JUMBF/C2PA header bytes before DQT/SOF.
            body = b"jumb\x00\x00\x00\x18jumd\x00\x00\x00\x00\x00\x00\x00\x00c2pa"
            c2pa_payload = b"JP\x00\x01\x00\x00\x00\x01" + struct.pack(">I", len(body) + 4) + body
            app11 = b"\xff\xeb" + struct.pack(">H", len(c2pa_payload) + 2) + c2pa_payload
            data = base[:2] + app11 + base[2:] + _build_minimal_samsung_sef_trailer()
            with self.assertRaises(SEFError) as ctx:
                qualify_descriptive_sef_data(data)
            self.assertIn("C2PA", str(ctx.exception))

    def test_rights_edit_preserves_exact_gps_rationals(self):
        if not shutil.which("magick") or not shutil.which("exiftool"):
            self.skipTest("magick and exiftool required")

        with tempfile.TemporaryDirectory(prefix="kimng-sam-rat-") as td:
            root = Path(td)
            src = root / "sample.jpg"
            out_dir = root / "out"
            out_dir.mkdir()
            subprocess.run(["magick", "-size", "64x48", "xc:#446688", str(src)], check=True)
            subprocess.run([
                "exiftool", "-overwrite_original", "-q", "-n",
                "-GPSLatitude=42.7549899997222", "-GPSLatitudeRef=N",
                "-GPSLongitude=-71.4966198997222", "-GPSLongitudeRef=W",
                "-GPSAltitude=24", "-GPSAltitudeRef=0",
                str(src),
            ], check=True)
            before = _read_gps_rationals(src)
            plan = kp.build_plan(
                "copyright", "create", [str(src)],
                {"creator": "Author", "notice": "", "rights": "", "year": "2025", "directory": str(out_dir)},
                seeds=[str(out_dir / "sample_copyright.jpg")],
            )
            self.assertEqual(plan["entries"][0]["status"], "change")
            res = mw.execute_metadata(plan, cancelled=lambda: False, progress=lambda *a: None, finished=lambda *a: None)
            self.assertTrue(res[0]["ok"], res)
            after = _read_gps_rationals(res[0]["output"])
            self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
