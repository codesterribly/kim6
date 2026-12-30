"""Focused regression tests for dependent-thumbnail MPF transform round-trips."""

import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "src" / "bin"
if str(BIN) not in sys.path:
    sys.path.insert(0, str(BIN))

import kim_jpeg_lossless as jl
from kim_jpeg_gainmap import (
    header as gm_header,
    inspect_dependent_thumbnail_mpf,
)


class MpfDependentTransformRoundTripTests(unittest.TestCase):

    def _fixtures_dir(self):
        raw = os.environ.get("KIMNG_MPF_FIXTURES_DIR")
        if not raw:
            self.skipTest("Set KIMNG_MPF_FIXTURES_DIR to disposable MPF copies to run")
        path = Path(raw)
        if not path.is_dir():
            self.skipTest(f"Fixtures directory missing: {path}")
        return path

    def _assert_round_trip(self, fixture_name, orig_pri, orig_sec):
        src = self._fixtures_dir() / fixture_name
        if not src.is_file():
            self.skipTest(f"Fixture not present: {fixture_name}")

        with tempfile.TemporaryDirectory(prefix="kimng-mpf-rt-") as td:
            root = Path(td)
            p1 = jl.plan_lossless_transform(str(src), "rotate", "90")
            self.assertTrue(p1.eligible, p1.reason)
            self.assertEqual(p1.preservation["container_type"], "dependent_thumbnail_mpf")
            self.assertEqual(p1.preservation["primary_method"], "lossless")

            r90 = root / "r90.jpg"
            w1, h1 = jl.execute_preserved_transform(str(src), str(r90), p1.preservation)
            self.assertEqual((w1, h1), (orig_pri[1], orig_pri[0]))

            for op, ang, exp_pri, exp_sec in (
                ("rotate", "270", orig_pri, orig_sec),
                ("rotate", "180", (orig_pri[1], orig_pri[0]), (orig_sec[1], orig_sec[0])),
                ("flop", "", (orig_pri[1], orig_pri[0]), (orig_sec[1], orig_sec[0])),
                ("flip", "", (orig_pri[1], orig_pri[0]), (orig_sec[1], orig_sec[0])),
            ):
                with self.subTest(fixture=fixture_name, op=op, angle=ang):
                    p2 = jl.plan_lossless_transform(str(r90), op, ang)
                    self.assertTrue(p2.eligible, p2.reason)
                    out = root / f"out_{op}_{ang}.jpg"
                    w2, h2 = jl.execute_preserved_transform(str(r90), str(out), p2.preservation)
                    self.assertEqual((w2, h2), exp_pri)
                    obs = inspect_dependent_thumbnail_mpf(out.read_bytes(), allow_rotated=True)
                    sh = gm_header(obs["secondary"])
                    self.assertEqual((sh.width, sh.height), exp_sec)

            custom = jl.plan_lossless_transform(str(src), "rotate", "15")
            self.assertFalse(custom.eligible)

    def test_gopro_dependent_thumbnail_round_trip(self):
        self._assert_round_trip("GP010524_ALTA2723822737925409960.JPG", (5568, 4872), (960, 840))

    def test_dji_dependent_thumbnail_round_trip(self):
        self._assert_round_trip(
            "dji_mimo_20261128_181748_0002_1796751674310_photo.jpg",
            (7808, 4416),
            (1280, 720),
        )


if __name__ == "__main__":
    unittest.main()
