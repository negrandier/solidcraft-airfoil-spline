#!/usr/bin/env python3
"""
SolidCraft Airfoil & 3B Spline Studio (Yerel Web Uygulamasi)
------------------------------------------------------------
Sifir dis bagimlilikli Python 3 yerel web sunucusu.
Kullanim:
    python3 app.py
"""

from __future__ import annotations

import argparse
import base64
import csv
import io
import json
import mimetypes
import subprocess
import sys
import tempfile
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

import solidcraft_airfoil as af
import solidcraft_spline as sc

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
SAMPLES_DIR = BASE_DIR / "samples"
MAX_BODY_BYTES = 25 * 1024 * 1024  # 25 MB


def _detect_cli_status(explicit_cli: Optional[str] = None) -> Dict[str, Any]:
    try:
        cli_path = sc.find_solidcraft_cli(explicit_cli)
        proc = subprocess.run(
            [cli_path, "--version"],
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )
        version = (proc.stdout.strip() or proc.stderr.strip()) if proc.returncode == 0 else "bilinmiyor"
        return {"found": True, "path": cli_path, "version": version}
    except Exception as exc:
        return {"found": False, "path": explicit_cli or "", "version": "", "error": str(exc)}


def _parse_airfoil_request(payload: Dict[str, Any]):
    raw_text = str(payload.get("dat_text") or "")
    if not raw_text.strip():
        raise ValueError("Lutfen once bir .dat airfoil dosyasi yukleyin.")

    filename = str(payload.get("filename") or "airfoil.dat")
    stem = Path(filename).stem or "Airfoil"
    fmt_override = payload.get("format") or None
    if fmt_override not in (None, "selig", "lednicer"):
        fmt_override = None

    airfoil = af.parse_airfoil_dat(raw_text, default_name=stem, fmt_override=fmt_override)

    chord = float(payload.get("chord", 100.0))
    pivot = float(payload.get("pivot", 0.0))
    at_x = float(payload.get("at_x", 0.0))
    at_y = float(payload.get("at_y", 0.0))
    angle = float(payload.get("angle", 0.0))
    flip = bool(payload.get("flip", False))
    plane = str(payload.get("plane", "XY")).upper()
    if plane not in ("XY", "XZ", "YZ"):
        plane = "XY"

    method = str(payload.get("method", "midpoint")).lower()
    stations = int(payload.get("stations", 41))
    if not (5 <= stations <= 200):
        raise ValueError("Istasyon sayisi 5 ile 200 arasinda olmalidir.")
    spacing = str(payload.get("spacing", "cosine")).lower()
    x_start = float(payload.get("x_start", 0.0))
    x_end = float(payload.get("x_end", 100.0))
    curve_type = str(payload.get("curve_type", "fit")).lower()
    chord_line = bool(payload.get("chord_line", False))
    mark_max_camber = bool(payload.get("mark_max_camber", False))
    airfoil_name = (payload.get("airfoil_name") or "").strip() or None
    camber_name = (payload.get("camber_name") or "").strip() or None

    samples, summary = af.compute_camberline(
        airfoil,
        chord=chord,
        pivot=pivot,
        at=(at_x, at_y),
        angle_deg=angle,
        flip=flip,
        plane=plane,
        method=method,
        stations=stations,
        spacing=spacing,
        x_start_pct=x_start,
        x_end_pct=x_end,
    )

    commands = af.build_airfoil_and_camberline_commands(
        airfoil,
        samples,
        summary,
        airfoil_sketch_name=airfoil_name,
        camber_sketch_name=camber_name,
        curve_type=curve_type,
        add_chord_line=chord_line,
        mark_max_camber=mark_max_camber,
    )

    return airfoil, samples, summary, commands, stem


def _airfoil_analyze_response(payload: Dict[str, Any]) -> Dict[str, Any]:
    airfoil, samples, summary, _commands, _stem = _parse_airfoil_request(payload)

    def _xf(pt: Tuple[float, float]) -> Tuple[float, float]:
        x, y = af.transform_airfoil_point(
            pt[0],
            pt[1],
            chord=summary.chord_mm,
            pivot=summary.pivot,
            at=summary.at_mm,
            angle_deg=summary.angle_deg,
            flip=summary.flip,
        )
        return (round(x, 6), round(y, 6))

    upper_xy = [_xf(p) for p in airfoil.upper]
    lower_xy = [_xf(p) for p in airfoil.lower]
    camber_xy = [[round(s.x_sketch, 6), round(s.y_sketch, 6)] for s in samples]

    le_xy = _xf(airfoil.le_point)
    te_mid = (
        0.5 * (airfoil.te_upper[0] + airfoil.te_lower[0]),
        0.5 * (airfoil.te_upper[1] + airfoil.te_lower[1]),
    )
    te_xy = _xf(te_mid)

    max_c_sample = max(samples, key=lambda s: abs(s.y_norm))
    max_t_sample = max(samples, key=lambda s: s.t_norm)

    return {
        "ok": True,
        "summary": summary.__dict__,
        "upper": upper_xy,
        "lower": lower_xy,
        "camber": camber_xy,
        "chord_line": [le_xy, te_xy],
        "max_camber_point": [round(max_c_sample.x_sketch, 6), round(max_c_sample.y_sketch, 6)],
        "max_thickness_point": [round(max_t_sample.x_sketch, 6), round(max_t_sample.y_sketch, 6)],
        "samples": [
            {
                "index": idx,
                "x_norm": round(s.x_norm, 6),
                "y_norm": round(s.y_norm, 6),
                "t_norm": round(s.t_norm, 6),
                "x_mm": round(s.x_sketch, 4),
                "y_mm": round(s.y_sketch, 4),
                "t_mm": round(s.t_mm, 4),
            }
            for idx, s in enumerate(samples, start=1)
        ],
    }


def _parse_spline_request(payload: Dict[str, Any]):
    raw_text = str(payload.get("points_text") or "")
    if not raw_text.strip():
        raise ValueError("Lutfen en az 2 adet 3B nokta girin (her satira bir nokta).")

    skip_first_col = bool(payload.get("skip_first_col", False))
    strict = bool(payload.get("strict", False))
    spline_type = str(payload.get("type", "fit")).lower()
    sketch_name = (payload.get("name") or "Spline3D").strip() or "Spline3D"
    unit = str(payload.get("unit", "mm")).lower()
    closed = bool(payload.get("closed", False))
    mark_points = bool(payload.get("mark_points", False))
    keep_open = bool(payload.get("keep_open", False))

    points, warnings = sc.parse_points(
        raw_text.splitlines(),
        skip_first_col=skip_first_col,
        deduplicate_consecutive=not strict,
    )
    commands = sc.build_commands(
        points,
        spline_type=spline_type,
        sketch_name=sketch_name,
        unit=unit,
        closed=closed,
        mark_points=mark_points,
        keep_open=keep_open,
    )
    scale = sc.UNIT_TO_MM[unit]
    coords_mm = [p.as_list(scale) for p in points]
    if closed and coords_mm and coords_mm[0] != coords_mm[-1]:
        coords_mm.append(list(coords_mm[0]))

    xs = [p[0] for p in coords_mm]
    ys = [p[1] for p in coords_mm]
    zs = [p[2] for p in coords_mm]
    bbox = {
        "min": [min(xs), min(ys), min(zs)],
        "max": [max(xs), max(ys), max(zs)],
    }

    return points, coords_mm, warnings, commands, bbox, sketch_name


def _write_optional_base_sc(tmp_dir: Path, base_sc_b64: Optional[str]) -> Optional[str]:
    if not base_sc_b64:
        return None
    raw = base64.b64decode(base_sc_b64)
    in_file = tmp_dir / "base_input.sc"
    in_file.write_bytes(raw)
    return str(in_file)


class StudioHandler(BaseHTTPRequestHandler):
    server_version = "SolidCraftStudio/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if getattr(self.server, "verbose", False):
            super().log_message(format, *args)

    def _send_json(self, data: Dict[str, Any], status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(
        self,
        content: bytes,
        content_type: str,
        filename: Optional[str] = None,
        status: int = HTTPStatus.OK,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        if filename:
            safe_name = filename.replace('"', "").replace("\n", "").replace("\r", "")
            self.send_header("Content-Disposition", f'attachment; filename="{safe_name}"')
        self.end_headers()
        self.wfile.write(content)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length > MAX_BODY_BYTES:
            raise ValueError("Istek boyutu cok buyuk (maks. 25 MB).")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/status":
            cli_override = getattr(self.server, "cli_path", None)
            self._send_json(
                {
                    "ok": True,
                    "cli": _detect_cli_status(cli_override),
                    "samples": {
                        "airfoil": (SAMPLES_DIR / "naca3515.dat").is_file(),
                        "points": (SAMPLES_DIR / "example_points.txt").is_file(),
                    },
                }
            )
            return

        if path == "/api/sample/airfoil":
            sample_file = SAMPLES_DIR / "naca3515.dat"
            if not sample_file.is_file():
                self._send_json({"ok": False, "error": "Ornek .dat dosyasi bulunamadi."}, HTTPStatus.NOT_FOUND)
                return
            self._send_json(
                {
                    "ok": True,
                    "filename": sample_file.name,
                    "dat_text": sample_file.read_text(encoding="utf-8-sig"),
                }
            )
            return

        if path == "/api/sample/points":
            sample_file = SAMPLES_DIR / "example_points.txt"
            if not sample_file.is_file():
                self._send_json({"ok": False, "error": "Ornek nokta dosyasi bulunamadi."}, HTTPStatus.NOT_FOUND)
                return
            self._send_json(
                {
                    "ok": True,
                    "filename": sample_file.name,
                    "points_text": sample_file.read_text(encoding="utf-8-sig"),
                }
            )
            return

        # Static web assets
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        target = (WEB_DIR / rel).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
            self._send_json({"ok": False, "error": "Sayfa bulunamadi."}, HTTPStatus.NOT_FOUND)
            return

        ctype, _ = mimetypes.guess_type(str(target))
        if target.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        else:
            ctype = ctype or "application/octet-stream"

        self._send_bytes(target.read_bytes(), ctype)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            payload = self._read_json_body()
            cli_override = (payload.get("cli_path") or "").strip() or getattr(self.server, "cli_path", None)

            if path == "/api/check-cli":
                self._send_json({"ok": True, "cli": _detect_cli_status(cli_override)})
                return

            if path == "/api/airfoil/analyze":
                self._send_json(_airfoil_analyze_response(payload))
                return

            if path == "/api/airfoil/export":
                export_fmt = str(payload.get("export_format", "sc")).lower()
                _airfoil, samples, summary, commands, stem = _parse_airfoil_request(payload)

                if export_fmt == "csv":
                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    writer.writerow(
                        ["index", "x_norm", "y_norm", "thickness_norm", "x_sketch_mm", "y_sketch_mm", "thickness_mm"]
                    )
                    for idx, s in enumerate(samples, start=1):
                        writer.writerow(
                            [
                                idx,
                                f"{s.x_norm:.8f}",
                                f"{s.y_norm:.8f}",
                                f"{s.t_norm:.8f}",
                                f"{s.x_sketch:.6f}",
                                f"{s.y_sketch:.6f}",
                                f"{s.t_mm:.6f}",
                            ]
                        )
                    self._send_bytes(
                        buf.getvalue().encode("utf-8"),
                        "text/csv; charset=utf-8",
                        filename=f"{stem}_{summary.method}_camberline.csv",
                    )
                    return

                if export_fmt == "json":
                    self._send_bytes(
                        json.dumps(commands, indent=2).encode("utf-8"),
                        "application/json; charset=utf-8",
                        filename=f"{stem}_{summary.method}_commands.json",
                    )
                    return

                cli_path = sc.find_solidcraft_cli(cli_override)
                plane_views = {"XY": "top", "XZ": "front", "YZ": "right"}
                view_name = plane_views.get(summary.plane.upper(), "iso")

                with tempfile.TemporaryDirectory() as tmp:
                    tmp_dir = Path(tmp)
                    in_file = _write_optional_base_sc(tmp_dir, payload.get("base_sc_b64"))
                    out_sc = tmp_dir / f"{stem}_{summary.method}.sc"
                    out_png = tmp_dir / f"{stem}_{summary.method}.png" if export_fmt == "png" else None
                    sc.run_headless(
                        cli_path,
                        commands,
                        out_path=str(out_sc),
                        in_path=in_file,
                        preview_path=str(out_png) if out_png else None,
                        preview_view=view_name,
                    )
                    if export_fmt == "png" and out_png:
                        self._send_bytes(out_png.read_bytes(), "image/png")
                        return
                    self._send_bytes(
                        out_sc.read_bytes(),
                        "application/octet-stream",
                        filename=f"{stem}_{summary.method}.sc",
                    )
                    return

            if path == "/api/airfoil/live":
                _airfoil, _samples, summary, commands, _stem = _parse_airfoil_request(payload)
                cli_path = sc.find_solidcraft_cli(cli_override)
                connect_addr = (payload.get("connect_addr") or "").strip() or None
                sc.run_live_mcp(cli_path, commands, connect_addr=connect_addr)
                self._send_json(
                    {
                        "ok": True,
                        "message": (
                            f"{summary.airfoil_name} airfoil ve camberline ({summary.method}, "
                            f"{summary.stations} nokta) acik SolidCraft penceresine cizildi."
                        ),
                    }
                )
                return

            if path == "/api/spline/parse":
                points, coords_mm, warnings, _commands, bbox, sketch_name = _parse_spline_request(payload)
                self._send_json(
                    {
                        "ok": True,
                        "count": len(coords_mm),
                        "source_count": len(points),
                        "sketch_name": sketch_name,
                        "points_mm": coords_mm,
                        "warnings": warnings,
                        "bbox": bbox,
                    }
                )
                return

            if path == "/api/spline/export":
                export_fmt = str(payload.get("export_format", "sc")).lower()
                _points, _coords, _warnings, commands, _bbox, sketch_name = _parse_spline_request(payload)
                safe_name = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in sketch_name) or "spline_3d"

                if export_fmt == "json":
                    self._send_bytes(
                        json.dumps(commands, indent=2).encode("utf-8"),
                        "application/json; charset=utf-8",
                        filename=f"{safe_name}_commands.json",
                    )
                    return

                cli_path = sc.find_solidcraft_cli(cli_override)
                with tempfile.TemporaryDirectory() as tmp:
                    tmp_dir = Path(tmp)
                    in_file = _write_optional_base_sc(tmp_dir, payload.get("base_sc_b64"))
                    out_sc = tmp_dir / f"{safe_name}.sc"
                    out_png = tmp_dir / f"{safe_name}.png" if export_fmt == "png" else None
                    sc.run_headless(
                        cli_path,
                        commands,
                        out_path=str(out_sc),
                        in_path=in_file,
                        preview_path=str(out_png) if out_png else None,
                    )
                    if export_fmt == "png" and out_png:
                        self._send_bytes(out_png.read_bytes(), "image/png")
                        return
                    self._send_bytes(
                        out_sc.read_bytes(),
                        "application/octet-stream",
                        filename=f"{safe_name}.sc",
                    )
                    return

            if path == "/api/spline/live":
                points, _coords, warnings, commands, _bbox, sketch_name = _parse_spline_request(payload)
                cli_path = sc.find_solidcraft_cli(cli_override)
                connect_addr = (payload.get("connect_addr") or "").strip() or None
                sc.run_live_mcp(cli_path, commands, connect_addr=connect_addr)
                self._send_json(
                    {
                        "ok": True,
                        "warnings": warnings,
                        "message": f"{len(points)} nokta tam sirasiyla acik SolidCraft penceresine cizildi (Sketch: {sketch_name}).",
                    }
                )
                return

            self._send_json({"ok": False, "error": f"Bilinmeyen endpoint: {path}"}, HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)


def create_server(host: str = "127.0.0.1", port: int = 8765, cli_path: Optional[str] = None, verbose: bool = False) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), StudioHandler)
    httpd.cli_path = cli_path  # type: ignore[attr-defined]
    httpd.verbose = verbose  # type: ignore[attr-defined]
    return httpd


def main() -> int:
    parser = argparse.ArgumentParser(description="SolidCraft Airfoil & 3B Spline Yerel Web Uygulamasi")
    parser.add_argument("--host", default="127.0.0.1", help="Dinlenecek adres (varsayilan: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Port numarasi (varsayilan: 8765)")
    parser.add_argument("--cli", default=None, help="solidcraft-cli tam yolu (opsiyonel)")
    parser.add_argument("--no-browser", action="store_true", help="Tarayiciyi otomatik acma")
    parser.add_argument("--verbose", action="store_true", help="HTTP istek loglarini yazdir")
    args = parser.parse_args()

    httpd = create_server(host=args.host, port=args.port, cli_path=args.cli, verbose=args.verbose)
    actual_port = httpd.server_address[1]
    url = f"http://{args.host}:{actual_port}"

    cli_info = _detect_cli_status(args.cli)
    print("============================================================")
    print("  SolidCraft Airfoil & 3B Spline Studio")
    print(f"  Adres : {url}")
    if cli_info["found"]:
        print(f"  CLI   : {cli_info['version']} ({cli_info['path']})")
    else:
        print("  CLI   : Bulunamadi (canli cizim / .sc uretimi icin solidcraft-cli gerekir)")
    print("  Kapatmak icin Ctrl+C tuslayin.")
    print("============================================================")

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nKapatiliyor...")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
