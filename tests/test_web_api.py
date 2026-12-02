#!/usr/bin/env python3
"""End-to-end HTTP API tests for app.py (SolidCraft Airfoil & 3B Spline Studio)."""

import json
import sys
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app  # noqa: E402


class TestStudioWebAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = app.create_server(host="127.0.0.1", port=0)
        cls.port = cls.httpd.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=15) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()

    def _post_json(self, path: str, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()

    def test_static_pages_and_status(self):
        st, ct, body = self._get("/")
        self.assertEqual(st, 200)
        self.assertIn("text/html", ct)
        self.assertIn(b"SolidCraft CAD Studio", body)

        st, ct, body = self._get("/api/status")
        self.assertEqual(st, 200)
        info = json.loads(body)
        self.assertTrue(info["ok"])
        self.assertTrue(info["cli"]["found"])
        self.assertTrue(info["samples"]["airfoil"])

    def test_airfoil_analyze_and_exports(self):
        _, _, sample_raw = self._get("/api/sample/airfoil")
        sample = json.loads(sample_raw)
        dat_text = sample["dat_text"]

        for method in ("midpoint", "medial"):
            st, _, body = self._post_json(
                "/api/airfoil/analyze",
                {
                    "dat_text": dat_text,
                    "filename": "naca3515.dat",
                    "chord": 100,
                    "pivot": 0.25,
                    "angle": 5,
                    "method": method,
                    "stations": 31,
                    "spacing": "cosine",
                },
            )
            self.assertEqual(st, 200)
            res = json.loads(body)
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["camber"]), 31)
            self.assertAlmostEqual(res["summary"]["max_camber_pct"], 3.0, delta=0.2)

        # Export .csv
        st, ct, csv_bytes = self._post_json(
            "/api/airfoil/export",
            {"dat_text": dat_text, "filename": "naca3515.dat", "export_format": "csv"},
        )
        self.assertEqual(st, 200)
        self.assertIn("text/csv", ct)
        self.assertIn(b"x_sketch_mm", csv_bytes)

        # Export .sc
        st, _, sc_bytes = self._post_json(
            "/api/airfoil/export",
            {"dat_text": dat_text, "filename": "naca3515.dat", "export_format": "sc"},
        )
        self.assertEqual(st, 200)
        self.assertGreater(len(sc_bytes), 2000)

        # Export .png
        st, ct, png_bytes = self._post_json(
            "/api/airfoil/export",
            {"dat_text": dat_text, "filename": "naca3515.dat", "export_format": "png"},
        )
        self.assertEqual(st, 200)
        self.assertIn("image/png", ct)
        self.assertTrue(png_bytes.startswith(b"\x89PNG"))

    def test_spline_parse_and_exports(self):
        pts_text = "1 3 5\n2 4 6\n4 3 8\n5 2 9\n6 3 10\n9 5 6\n"
        st, _, body = self._post_json("/api/spline/parse", {"points_text": pts_text})
        self.assertEqual(st, 200)
        res = json.loads(body)
        self.assertEqual(res["count"], 6)
        self.assertEqual(res["points_mm"][0], [1.0, 3.0, 5.0])
        self.assertEqual(res["points_mm"][-1], [9.0, 5.0, 6.0])

        st, _, sc_bytes = self._post_json(
            "/api/spline/export",
            {"points_text": pts_text, "export_format": "sc", "name": "WebSpline"},
        )
        self.assertEqual(st, 200)
        self.assertGreater(len(sc_bytes), 2000)

        st, ct, png_bytes = self._post_json(
            "/api/spline/export",
            {"points_text": pts_text, "export_format": "png", "name": "WebSpline"},
        )
        self.assertEqual(st, 200)
        self.assertIn("image/png", ct)
        self.assertTrue(png_bytes.startswith(b"\x89PNG"))


if __name__ == "__main__":
    unittest.main()
