#!/usr/bin/env python3
"""Unit and live solidcraft-cli integration tests for solidcraft_spline.py."""

import json
import tempfile
import unittest
from pathlib import Path

import solidcraft_spline as sc


class TestPointParser(unittest.TestCase):
    def test_preserves_exact_order_and_formats(self):
        sample = [
            "# Baslik yorumu",
            "Point, X, Y, Z",
            "P1, 0, 0, 0",
            "10.5 20.25 -5.0",
            "(30, -10, 15.5)",
            "X=40 Y=0 Z=25",
            "50,5; 10,25; 30,0  // Turkce ondalik virgul",
            "[60, 15, 35]",
        ]
        pts, warnings = sc.parse_points(sample)
        self.assertEqual(warnings, [])
        self.assertEqual(
            [p.as_list() for p in pts],
            [
                [0.0, 0.0, 0.0],
                [10.5, 20.25, -5.0],
                [30.0, -10.0, 15.5],
                [40.0, 0.0, 25.0],
                [50.5, 10.25, 30.0],
                [60.0, 15.0, 35.0],
            ],
        )

    def test_consecutive_duplicates_skipped_with_warning(self):
        sample = [
            "0, 0, 0",
            "10, 10, 10",
            "10, 10, 10",
            "20, 0, 5",
        ]
        pts, warnings = sc.parse_points(sample)
        self.assertEqual(len(pts), 3)
        self.assertEqual(len(warnings), 1)
        self.assertEqual([p.as_list() for p in pts], [[0.0, 0.0, 0.0], [10.0, 10.0, 10.0], [20.0, 0.0, 5.0]])

    def test_unit_conversion_and_closed(self):
        pts, _ = sc.parse_points(["0 0 0", "1 2 3", "4 0 2"])
        cmds = sc.build_commands(pts, unit="cm", closed=True, mark_points=True)
        self.assertEqual(cmds[0]["command"], "sketch.create3d")
        self.assertEqual(cmds[1]["command"], "sketch.spline3d")
        self.assertEqual(
            cmds[1]["params"]["points"],
            [[0.0, 0.0, 0.0], [10.0, 20.0, 30.0], [40.0, 0.0, 20.0], [0.0, 0.0, 0.0]],
        )
        point_cmds = [c for c in cmds if c["command"] == "sketch.point3d"]
        self.assertEqual(len(point_cmds), 3)
        self.assertEqual(cmds[-1]["command"], "sketch.finish")


class TestSolidCraftIntegration(unittest.TestCase):
    def setUp(self):
        self.cli = sc.find_solidcraft_cli()

    def test_headless_fit_spline_and_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pts_file = tmp_dir / "pts.txt"
            pts_file.write_text("0,0,0\n15,5,10\n30,-8,22\n45,12,18\n", encoding="utf-8")
            out_sc = tmp_dir / "out.sc"
            out_png = tmp_dir / "out.png"
            dump_json = tmp_dir / "cmds.json"

            code = sc.main(
                [
                    str(pts_file),
                    "--out",
                    str(out_sc),
                    "--preview",
                    str(out_png),
                    "--dump-json",
                    str(dump_json),
                    "--name",
                    "TestSpline",
                ]
            )
            self.assertEqual(code, 0)
            self.assertTrue(out_sc.is_file() and out_sc.stat().st_size > 1000)
            self.assertTrue(out_png.is_file() and out_png.stat().st_size > 1000)
            cmds = json.loads(dump_json.read_text(encoding="utf-8"))
            self.assertEqual(cmds[1]["params"]["points"][0], [0.0, 0.0, 0.0])
            self.assertEqual(cmds[1]["params"]["points"][-1], [45.0, 12.0, 18.0])

    def test_control_point_and_append_to_existing_sc(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            first_sc = tmp_dir / "first.sc"
            second_sc = tmp_dir / "second.sc"
            p1, _ = sc.parse_points(["0 0 0", "10 10 10", "20 0 20"])
            p2, _ = sc.parse_points(["0 5 0", "10 -5 15", "20 5 25"])

            sc.run_headless(self.cli, sc.build_commands(p1, sketch_name="First"), str(first_sc))
            res = sc.run_headless(
                self.cli,
                sc.build_commands(p2, spline_type="control", sketch_name="Second", mark_points=True),
                out_path=str(second_sc),
                in_path=str(first_sc),
            )
            self.assertTrue(second_sc.is_file())
            self.assertEqual(res["results"][0]["name"], "Second")

    def test_mcp_headless_batch_protocol(self):
        pts, _ = sc.parse_points(["0,0,0", "12,4,8", "25,-6,18", "40,0,30"])
        cmds = sc.build_commands(pts, sketch_name="McpSpline")
        res = sc.run_live_mcp(self.cli, cmds, headless_mcp=True)
        self.assertTrue(res["reply"]["ok"])
        self.assertEqual(res["reply"]["completed"], 3)


if __name__ == "__main__":
    unittest.main()
