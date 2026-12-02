#!/usr/bin/env python3
"""Unit and live solidcraft-cli integration tests for solidcraft_airfoil.py."""

import math
import tempfile
import unittest
from pathlib import Path

import solidcraft_airfoil as af


NACA3515_PATH = Path(__file__).resolve().parent.parent / "samples" / "naca3515.dat"


class TestAirfoilParserAndCamber(unittest.TestCase):
    def test_parse_selig_naca3515(self):
        self.assertTrue(NACA3515_PATH.is_file(), "naca3515.dat must exist for tests")
        raw = NACA3515_PATH.read_text(encoding="utf-8-sig")
        data = af.parse_airfoil_dat(raw, default_name="naca3515")
        self.assertEqual(data.fmt, "selig")
        self.assertEqual(data.total_points, 161)
        self.assertGreater(len(data.upper), 70)
        self.assertGreater(len(data.lower), 70)
        self.assertLess(data.te_gap, 1e-6)

    def test_parse_lednicer_format(self):
        lednicer = """NACA 0012
  5.  5.

  0.0000  0.0000
  0.2500  0.0594
  0.5000  0.0529
  0.7500  0.0314
  1.0000  0.0013

  0.0000  0.0000
  0.2500 -0.0594
  0.5000 -0.0529
  0.7500 -0.0314
  1.0000 -0.0013
"""
        data = af.parse_airfoil_dat(lednicer, default_name="naca0012")
        self.assertEqual(data.fmt, "lednicer")
        self.assertEqual(data.name, "NACA 0012")
        samples, summary = af.compute_camberline(data, chord=100.0, method="midpoint", stations=21)
        self.assertAlmostEqual(summary.max_camber_pct, 0.0, places=4)
        self.assertEqual(len(samples), 21)

    def test_naca3515_midpoint_matches_theory(self):
        raw = NACA3515_PATH.read_text(encoding="utf-8-sig")
        data = af.parse_airfoil_dat(raw, default_name="naca3515")
        samples, summary = af.compute_camberline(data, chord=100.0, method="midpoint", stations=41)
        self.assertEqual(len(samples), 41)
        # NACA 3515 theory: ~3.0% camber @ ~50% chord, ~15.0% thickness @ ~30% chord
        self.assertAlmostEqual(summary.max_camber_pct, 3.0, delta=0.15)
        self.assertAlmostEqual(summary.max_camber_x_pct, 50.0, delta=3.0)
        self.assertAlmostEqual(summary.max_thickness_pct, 15.0, delta=0.25)
        self.assertAlmostEqual(summary.max_thickness_x_pct, 30.0, delta=3.0)

    def test_naca3515_medial_matches_theory(self):
        raw = NACA3515_PATH.read_text(encoding="utf-8-sig")
        data = af.parse_airfoil_dat(raw, default_name="naca3515")
        samples, summary = af.compute_camberline(data, chord=100.0, method="medial", stations=41)
        self.assertEqual(len(samples), 41)
        self.assertAlmostEqual(summary.max_camber_pct, 3.0, delta=0.2)
        self.assertAlmostEqual(summary.max_thickness_pct, 15.0, delta=0.3)

    def test_transform_matches_solidcraft_insert_airfoil(self):
        x, y = af.transform_airfoil_point(
            0.5, 0.1, chord=100.0, pivot=0.25, at=(10.0, 20.0), angle_deg=30.0, flip=False
        )
        self.assertAlmostEqual(x, 26.65063509461097, places=10)
        self.assertAlmostEqual(y, 41.16025403784438, places=10)

        xf, yf = af.transform_airfoil_point(
            0.5, 0.1, chord=100.0, pivot=0.25, at=(10.0, 20.0), angle_deg=30.0, flip=True
        )
        self.assertAlmostEqual(xf, 36.65063509461097, places=10)
        self.assertAlmostEqual(yf, 23.83974596215561, places=10)

    def test_separate_normal_sketch_in_solidcraft(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            out_sc = tmp_dir / "naca3515.sc"
            out_csv = tmp_dir / "camber.csv"
            out_json = tmp_dir / "cmds.json"
            code = af.main(
                [
                    str(NACA3515_PATH),
                    "--chord",
                    "120",
                    "--pivot",
                    "0.25",
                    "--at-x",
                    "10",
                    "--at-y",
                    "5",
                    "--angle",
                    "8",
                    "--method",
                    "midpoint",
                    "--stations",
                    "31",
                    "--spacing",
                    "cosine",
                    "--x-start",
                    "2",
                    "--x-end",
                    "98",
                    "--out",
                    str(out_sc),
                    "--csv",
                    str(out_csv),
                    "--dump-json",
                    str(out_json),
                ]
            )
            self.assertEqual(code, 0)
            self.assertTrue(out_sc.is_file() and out_sc.stat().st_size > 1000)
            self.assertTrue(out_csv.is_file())


if __name__ == "__main__":
    unittest.main()
