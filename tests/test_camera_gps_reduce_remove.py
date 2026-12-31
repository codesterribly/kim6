"""Regression tests for DJI GPS Reduce and Samsung GPS Remove qualification."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SRC_BIN = str(Path(__file__).resolve().parent.parent / "src" / "bin")
if SRC_BIN not in sys.path:
    sys.path.insert(0, SRC_BIN)

import kim_jpeg_descriptive as jd
import kim_jpeg_gainmap as jpeg
import kim_location as loc
import kim_metadata_workflow as mw

FIXTURES = Path("/home/coolian/tmp/picexamples")
SAMSUNG = (
    FIXTURES / "20250712_162247.jpg",
    FIXTURES / "20250822_110600.jpg",
)
DJI = (
    FIXTURES / "dji_mimo_20261128_181748_0002_1796751674310_photo.jpg",
    FIXTURES / "dji_mimo_20261128_181750_0003_1796751673422_photo.jpg",
)
DJI_VALID_DERIVATIVE = (
    FIXTURES / "dji_mimo_20261128_181748_0002_1796751674310_photo_location_location.jpg"
)


def _copy_protected(src: Path, dst: Path) -> None:
    """Create a disposable copy using protected O_NOATIME reads."""
    dst.write_bytes(jpeg.protected_read(src))


def _stat_snapshot(path: Path):
    st = os.lstat(path)
    digest = hashlib.sha256(jpeg.protected_read(path)).hexdigest()
    return (digest, st.st_ino, st.st_size, st.st_atime_ns, st.st_mtime_ns, st.st_ctime_ns)


class CameraGpsReduceRemoveTests(unittest.TestCase):
    @unittest.skipUnless(all(p.is_file() for p in DJI), "DJI fixtures unavailable")
    def test_dji_gps_reduce_blocks_capture_native_invalid_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            for src in DJI:
                with self.subTest(fixture=src.name):
                    copy = Path(tmp) / src.name
                    _copy_protected(src, copy)
                    before = _stat_snapshot(copy)

                    plan = loc.build_plan("reduce", "create", [str(copy)], {"grid": 1000})
                    entry = plan["entries"][0]
                    self.assertEqual(entry["status"], "error")
                    self.assertEqual(entry["preservation_class"], "Blocked")
                    self.assertIn("void/invalid", entry["error"])
                    self.assertIn("DJI GPS fix as invalid", entry["error"])
                    self.assertEqual(_stat_snapshot(copy), before)

    @unittest.skipUnless(DJI_VALID_DERIVATIVE.is_file(), "DJI valid-nonzero derivative unavailable")
    def test_dji_gps_reduce_strips_xmp_location_and_preserves_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / DJI_VALID_DERIVATIVE.name
            _copy_protected(DJI_VALID_DERIVATIVE, copy)
            before = _stat_snapshot(copy)

            plan = loc.build_plan("reduce", "create", [str(copy)], {"grid": 100})
            entry = plan["entries"][0]
            self.assertEqual(entry["status"], "change", entry.get("error"))
            self.assertEqual(entry["preservation_class"], "Partial")
            self.assertTrue(entry.get("dji_mpf_reduce"))

            # Approval digest must reject tampering with dji_mpf_reduce.
            tampered = dict(plan)
            tampered_entry = dict(entry)
            tampered_entry["dji_mpf_reduce"] = False
            tampered["entries"] = [tampered_entry]
            self.assertNotEqual(loc.approval_digest(tampered), plan["approval_digest"])

            results = []
            loc.execute_location(
                plan,
                cancelled=lambda: False,
                progress=lambda *_a: None,
                finished=results.append,
            )
            self.assertEqual(len(results), 1)
            self.assertTrue(results[0]["ok"], results[0].get("error"))

            target = Path(entry["target"])
            self.assertTrue(target.is_file())
            out = subprocess.run(
                ["exiftool", "-G1", "-a", "-u", "-s", "-GPS:All", "-XMP-drone-dji:All", str(target)],
                capture_output=True, text=True, check=True,
            ).stdout
            dji_loc_left = [
                line for line in out.splitlines()
                if "XMP-drone-dji" in line
                and any(tag in line for tag in ("GPSLatitude", "GPSLongitude", "GpsStatus", "Altitude"))
            ]
            self.assertEqual(dji_loc_left, [])
            self.assertIn("OsmoAction6", out)
            self.assertEqual(_stat_snapshot(copy), before)

    @unittest.skipUnless(all(p.is_file() for p in SAMSUNG), "Samsung fixtures unavailable")
    def test_samsung_gps_remove_strips_gps_and_mcc_preserving_other_sef_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            for src in SAMSUNG:
                with self.subTest(fixture=src.name):
                    copy = Path(tmp) / src.name
                    out_path = Path(tmp) / ("rm_" + src.name)
                    _copy_protected(src, copy)
                    before = _stat_snapshot(copy)

                    plan = {"config": {"mode": "gps", "remove_ai": "false"}, "operation": "stripmeta"}
                    entry = {
                        "source": str(copy),
                        "target": str(out_path),
                        "metadata_format": "jpeg",
                        "coder": "JPEG",
                        "args": ["-GPS:all="],
                    }
                    mw._prepare_strip(plan, entry, copy, out_path)
                    self.assertTrue(out_path.is_file())

                    out = subprocess.run(
                        ["exiftool", "-G1", "-a", "-u", "-s", "-GPS:All", "-Samsung:All", str(out_path)],
                        capture_output=True, text=True, check=True,
                    ).stdout
                    self.assertNotIn("[GPS]", out)
                    self.assertNotIn("MCC_Data", out)
                    self.assertNotIn("MCCData", out)
                    self.assertIn("Image_UTC_Data", out)
                    self.assertIn("Camera_Capture_Mode_Info", out)
                    self.assertEqual(_stat_snapshot(copy), before)

    def test_strip_dji_xmp_location_inplace_rejects_malformed_packets(self):
        # Missing APP1 XMP segment
        minimal_jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x00\xff\xd9"
        with self.assertRaises(ValueError):
            jd.strip_dji_xmp_location_inplace(minimal_jpeg)

        def wrap_xmp(xml_bytes: bytes) -> bytes:
            payload = jpeg.XMP + xml_bytes
            seg = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload
            return b"\xff\xd8" + seg + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x00\xff\xd9"

        # Missing xpacket trailer
        no_trailer = (
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            b'<rdf:Description xmlns:drone-dji="http://www.dji.com/drone-dji/1.0/" '
            b'drone-dji:GpsStatus="Invalid"/></rdf:RDF></x:xmpmeta>'
        )
        with self.assertRaises(ValueError):
            jd.strip_dji_xmp_location_inplace(wrap_xmp(no_trailer))

        # Nested child-element form (must fail closed)
        nested = (
            b'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            b'<rdf:Description xmlns:drone-dji="http://www.dji.com/drone-dji/1.0/">'
            b'<drone-dji:GpsStatus><rdf:Seq/></drone-dji:GpsStatus>'
            b'</rdf:Description></rdf:RDF></x:xmpmeta>'
            b'                    <?xpacket end="w"?>'
        )
        with self.assertRaises(ValueError):
            jd.strip_dji_xmp_location_inplace(wrap_xmp(nested))

        # Multiple APP1 XMP packets (must fail closed)
        seg = b"\xff\xe1" + (len(jpeg.XMP + nested) + 2).to_bytes(2, "big") + jpeg.XMP + nested
        double_xmp = b"\xff\xd8" + seg + seg + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x00\xff\xd9"
        with self.assertRaises(ValueError):
            jd.strip_dji_xmp_location_inplace(double_xmp)

        # Malformed XML (must fail closed)
        with self.assertRaises(ValueError):
            jd.strip_dji_xmp_location_inplace(wrap_xmp(b"<broken"))

        # Alternate XML prefix bound to the DJI namespace URI
        alt_prefix = (
            b'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            b'<rdf:Description xmlns:d="http://www.dji.com/drone-dji/1.0/" '
            b'd:Version="1.6" d:GpsLatitude="+42.75" d:GpsStatus="Invalid">'
            b'<d:AbsoluteAltitude>+12.0</d:AbsoluteAltitude>'
            b'</rdf:Description></rdf:RDF></x:xmpmeta>'
            b'                    <?xpacket end="w"?>'
        )
        wrapped = wrap_xmp(alt_prefix)
        rebuilt, removed = jd.strip_dji_xmp_location_inplace(wrapped)
        self.assertEqual(len(rebuilt), len(wrapped))
        self.assertEqual(set(removed), {"d:GpsLatitude", "d:GpsStatus", "d:AbsoluteAltitude"})
        self.assertIn(b'd:Version="1.6"', rebuilt)
        self.assertNotIn(b'd:GpsLatitude', rebuilt)
        self.assertNotIn(b'd:AbsoluteAltitude', rebuilt)


if __name__ == "__main__":
    unittest.main()
