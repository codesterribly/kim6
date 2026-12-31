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

    def test_reduce_matches_approved_coordinates_across_hemispheres_and_grids(self):
        if not shutil.which("magick") or not shutil.which("exiftool"):
            self.skipTest("magick and exiftool required")

        import json
        import kim_jpeg_gainmap as jpeg

        cases = (
            (40.36884297, -3.64403454, "N", "W", 100),
            (43.653226, 79.383184, "N", "E", 1000),
            (-33.868820, 151.209296, "S", "E", 5000),
            (-22.906847, -43.172896, "S", "W", 10000),
        )
        with tempfile.TemporaryDirectory(prefix="kimng-gps-reduce-") as raw:
            root = Path(raw)
            for idx, (lat, lon, exp_lat_ref, exp_lon_ref, grid) in enumerate(cases):
                with self.subTest(lat=lat, lon=lon, grid=grid):
                    src = root / f"img_{idx}.jpg"
                    subprocess.run(
                        ["magick", "-size", "64x48", "xc:#446688", str(src)],
                        check=True,
                    )
                    subprocess.run(
                        [
                            "exiftool", "-overwrite_original", "-q", "-n",
                            f"-GPSLatitude={abs(lat)}", f"-GPSLatitudeRef={exp_lat_ref}",
                            f"-GPSLongitude={abs(lon)}", f"-GPSLongitudeRef={exp_lon_ref}",
                            "-GPSStatus=A",
                            str(src),
                        ],
                        check=True,
                    )
                    before = jpeg.protected_read(src)
                    plan = loc.build_plan("reduce", "create", [str(src)], {"grid": grid})
                    entry = plan["entries"][0]
                    self.assertEqual(entry["status"], "change", entry.get("error"))
                    approved = entry["approved_location"]["position"]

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
                    out = json.loads(
                        subprocess.check_output(
                            [
                                "exiftool", "-j", "-G1", "-n",
                                "-GPS:GPSLatitude", "-GPS:GPSLatitudeRef",
                                "-GPS:GPSLongitude", "-GPS:GPSLongitudeRef",
                                str(target),
                            ],
                            text=True,
                        )
                    )[0]
                    lat_ref = out["GPS:GPSLatitudeRef"]
                    lon_ref = out["GPS:GPSLongitudeRef"]
                    signed_lat = -abs(float(out["GPS:GPSLatitude"])) if lat_ref == "S" else abs(float(out["GPS:GPSLatitude"]))
                    signed_lon = -abs(float(out["GPS:GPSLongitude"])) if lon_ref == "W" else abs(float(out["GPS:GPSLongitude"]))
                    self.assertEqual(lat_ref, exp_lat_ref)
                    self.assertEqual(lon_ref, exp_lon_ref)
                    self.assertAlmostEqual(signed_lat, approved[0], places=6)
                    self.assertAlmostEqual(signed_lon, approved[1], places=6)
                    self.assertEqual(jpeg.protected_read(src), before)


if __name__ == "__main__":
    unittest.main()
