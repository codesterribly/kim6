"""Regression tests for GPS invalid-fix rejection during location Reduce."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "src" / "bin"
if str(BIN) not in sys.path:
    sys.path.insert(0, str(BIN))

import kim_location as loc


class DjiGpsValidityTests(unittest.TestCase):
    def test_invalid_gps_fix_reasons_distinguishes_invalid_absent_and_valid(self):
        self.assertEqual(loc.invalid_gps_fix_reasons({}), [])
        self.assertEqual(loc.invalid_gps_fix_reasons({"GPS:GPSStatus": "A", "XMP-drone-dji:GpsStatus": "Normal"}), [])

        reasons_v = loc.invalid_gps_fix_reasons({"GPS:Location:Main:GPSStatus": "V"})
        self.assertEqual(len(reasons_v), 1)
        self.assertIn("void/invalid", reasons_v[0])

        reasons_dji = loc.invalid_gps_fix_reasons({"XMP-drone-dji:Copy1:GpsStatus": "Invalid"})
        self.assertEqual(len(reasons_dji), 1)
        self.assertIn("DJI GPS fix as invalid", reasons_dji[0])

        both = loc.invalid_gps_fix_reasons({
            "GPS:GPSStatus": "V",
            "XMP-drone-dji:GpsStatus": "Invalid",
        })
        self.assertEqual(len(both), 2)

    def test_reduce_blocks_invalid_fix_and_allows_valid_zero_coordinates(self):
        if not shutil.which("magick") or not shutil.which("exiftool"):
            self.skipTest("magick and exiftool required")

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bad = root / "invalid_fix.jpg"
            good = root / "valid_zero.jpg"
            for p, status in ((bad, "V"), (good, "A")):
                subprocess.run(["magick", "-size", "64x48", "xc:#446688", str(p)], check=True)
                subprocess.run([
                    "exiftool", "-overwrite_original", "-q", "-n",
                    "-GPSLatitude=0", "-GPSLatitudeRef=N",
                    "-GPSLongitude=0", "-GPSLongitudeRef=E",
                    f"-GPSStatus={status}",
                    str(p),
                ], check=True)

            bad_plan = loc.build_plan("reduce", "create", [str(bad)], {"grid": 1000})
            self.assertEqual(bad_plan["entries"][0]["status"], "error")
            self.assertEqual(bad_plan["entries"][0]["preservation_class"], "Blocked")
            self.assertIn("void/invalid", bad_plan["entries"][0]["error"])

            good_plan = loc.build_plan("reduce", "create", [str(good)], {"grid": 1000})
            self.assertEqual(good_plan["entries"][0]["status"], "change")

    def test_reduce_absent_gps_remains_blocked(self):
        if not shutil.which("magick"):
            self.skipTest("magick required")

        with tempfile.TemporaryDirectory() as raw:
            absent = Path(raw) / "no_gps.jpg"
            subprocess.run(["magick", "-size", "64x48", "xc:#446688", str(absent)], check=True)
            plan = loc.build_plan("reduce", "create", [str(absent)], {"grid": 1000})
            self.assertEqual(plan["entries"][0]["status"], "error")
            self.assertIn("no camera coordinate pair", plan["entries"][0]["error"])


if __name__ == "__main__":
    unittest.main()
