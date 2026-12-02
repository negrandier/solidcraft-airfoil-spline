#!/usr/bin/env python3
"""
SolidCraft Airfoil & Camberline Agent / CLI
-------------------------------------------
1) .dat airfoil dosyasini (Selig veya Lednicer) SolidCraft'in yerlesik
   `sketch.insert_airfoil` komutu ile kendi sketch'ine aktarir.
2) Yuklenen kesitten kullanicinin sectigi yontem ve parametrelere gore
   camberline (kamburluk egrisi) hesaplar:
     - midpoint : Standart dikey orta egri  y_c(x) = (y_ust(x) + y_alt(x)) / 2
     - medial   : Ic teget cember / kalinliga dik merkez egrisi (medial axis)
3) Camberline'i ayni duzlemde AYRI bir sketch icine NORMAL egri olarak cizer.
4) Aerodinamik ozet tablo ve istege bagli CSV / PNG onizleme uretir.

Calisma modlari:
  - Etkilesimli sihirbaz (.dat yuklendikten sonra tum secimler sorulur):
      python3 solidcraft_airfoil.py naca3515.dat --interactive
  - Dogrudan komut satiri (dosya / headless):
      python3 solidcraft_airfoil.py naca3515.dat --chord 100 --method midpoint --out naca3515.sc --preview naca3515.png
  - Canli SolidCraft masaustu penceresine cizim (--live):
      python3 solidcraft_airfoil.py naca3515.dat --chord 100 --method medial --live

Hicbir harici Python kutuphanesi gerektirmez (yalnizca Python 3 standart kutuphanesi).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from solidcraft_spline import find_solidcraft_cli, run_headless, run_live_mcp

FLOAT_PAIR_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
    r"[\s,;]+"
    r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*$"
)
SINGLE_NUM_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*$")


@dataclass(frozen=True)
class AirfoilData:
    name: str
    fmt: str  # "selig" or "lednicer"
    raw_text: str
    upper: List[Tuple[float, float]]  # LE -> TE, x ascending
    lower: List[Tuple[float, float]]  # LE -> TE, x ascending
    le_point: Tuple[float, float]
    te_upper: Tuple[float, float]
    te_lower: Tuple[float, float]
    te_gap: float
    total_points: int


@dataclass(frozen=True)
class CamberSample:
    x_norm: float       # normalized x/c
    y_norm: float       # normalized y/c
    t_norm: float       # local thickness / c (vertical for midpoint, inscribed diameter for medial)
    x_sketch: float     # transformed sketch X (mm)
    y_sketch: float     # transformed sketch Y (mm)
    t_mm: float         # local thickness (mm)


@dataclass(frozen=True)
class AirfoilSummary:
    airfoil_name: str
    dat_format: str
    source_points: int
    chord_mm: float
    pivot: float
    at_mm: Tuple[float, float]
    angle_deg: float
    flip: bool
    plane: str
    method: str
    spacing: str
    stations: int
    x_range_pct: Tuple[float, float]
    max_camber_pct: float
    max_camber_mm: float
    max_camber_x_pct: float
    max_thickness_pct: float
    max_thickness_mm: float
    max_thickness_x_pct: float
    te_gap_pct: float
    te_gap_mm: float
    camberline_length_mm: float
    le_angle_deg: float
    te_angle_deg: float


# ---------------------------------------------------------------------------
# 1. .dat Parser (Selig & Lednicer)
# ---------------------------------------------------------------------------

def _clean_monotonic_surface(pts: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """
    Yuzey noktalarini x artan (LE -> TE) sirada duzenler, ayni x'e sahip
    ardisik kopyalari temizler.
    """
    if not pts:
        raise ValueError("Airfoil yuzeyi bos.")
    ordered = list(pts)
    if ordered[0][0] > ordered[-1][0]:
        ordered.reverse()

    cleaned: List[Tuple[float, float]] = [ordered[0]]
    for x, y in ordered[1:]:
        px, py = cleaned[-1]
        if abs(x - px) < 1e-10 and abs(y - py) < 1e-10:
            continue
        if x < px - 1e-7:
            # Bazi dosyalarda LE civarinda ufak geri donusler olabilir; sirala
            cleaned.append((x, y))
        else:
            cleaned.append((x, y))

    cleaned.sort(key=lambda p: p[0])

    # Ayni x degerlerini ortala (interpolator icin strict artan x gerekli)
    dedup: List[Tuple[float, float]] = []
    i = 0
    while i < len(cleaned):
        j = i + 1
        sum_y = cleaned[i][1]
        while j < len(cleaned) and abs(cleaned[j][0] - cleaned[i][0]) <= 1e-9:
            sum_y += cleaned[j][1]
            j += 1
        avg_y = sum_y / (j - i)
        dedup.append((cleaned[i][0], avg_y))
        i = j

    if len(dedup) < 2:
        raise ValueError("Airfoil yuzeyinde yeterli farkli x noktasi yok.")
    return dedup


def parse_airfoil_dat(
    text: str,
    default_name: str = "Airfoil",
    fmt_override: Optional[str] = None,
) -> AirfoilData:
    """
    Selig ve Lednicer bicimindeki .dat dosyalarini ayristirir.
    Sayisal baslik (ornek: ilk satirda sadece '161' bulunan XFOIL/Selig ciktilari)
    dahil yaygin tum varyantlari destekler.
    """
    raw_lines = text.splitlines()
    name = default_name

    # Satirlari koordinat bloklarina bol
    blocks: List[List[Tuple[float, float]]] = []
    current_block: List[Tuple[float, float]] = []
    header_lines: List[str] = []
    seen_coords = False

    for raw in raw_lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            if current_block:
                blocks.append(current_block)
                current_block = []
            continue

        m = FLOAT_PAIR_RE.match(stripped)
        if m:
            x, y = float(m.group(1)), float(m.group(2))
            # Lednicer'da ikinci satir "65. 65." gibi iki buyuk tam sayi olabilir
            if (
                not seen_coords
                and x >= 5.0
                and y >= 5.0
                and abs(x - round(x)) < 1e-6
                and abs(y - round(y)) < 1e-6
            ):
                header_lines.append(stripped)
                continue
            seen_coords = True
            current_block.append((x, y))
        else:
            if not seen_coords:
                header_lines.append(stripped)
            else:
                # Bazi dosyalarda bloklar arasinda metin olabilir
                if current_block:
                    blocks.append(current_block)
                    current_block = []

    if current_block:
        blocks.append(current_block)

    if header_lines:
        first_hdr = header_lines[0].strip()
        if first_hdr and not SINGLE_NUM_RE.match(first_hdr):
            name = first_hdr

    total_pts = sum(len(b) for b in blocks)
    if total_pts < 4:
        raise ValueError(f".dat dosyasinda yeterli koordinat noktasi bulunamadi (bulunan: {total_pts}).")

    # Format tespiti (Selig vs Lednicer)
    detected_fmt = fmt_override
    if detected_fmt is None:
        if (
            len(blocks) >= 2
            and len(blocks[0]) >= 3
            and len(blocks[1]) >= 3
            and blocks[0][0][0] < 0.25
            and blocks[0][-1][0] > 0.75
            and blocks[1][0][0] < 0.25
            and blocks[1][-1][0] > 0.75
        ):
            detected_fmt = "lednicer"
        else:
            detected_fmt = "selig"

    if detected_fmt == "lednicer":
        if len(blocks) < 2:
            raise ValueError("Lednicer formati icin bos satirla ayrilmis iki yuzey blogu gereklidir.")
        s1 = _clean_monotonic_surface(blocks[0])
        s2 = _clean_monotonic_surface(blocks[1])
        # Hangisi ust yuzey kontrol et
        mid_x = 0.5 * (max(s1[0][0], s2[0][0]) + min(s1[-1][0], s2[-1][0]))
        y1_mid = _pchip_eval(s1, mid_x)
        y2_mid = _pchip_eval(s2, mid_x)
        upper, lower = (s1, s2) if y1_mid >= y2_mid else (s2, s1)
    else:
        all_pts = [pt for b in blocks for pt in b]
        # Minimum x noktasini hucum kenari (LE) olarak bul
        le_idx = min(range(len(all_pts)), key=lambda idx: all_pts[idx][0])
        if le_idx == 0 or le_idx == len(all_pts) - 1:
            raise ValueError(
                "Selig formatinda hucum kenari (minimum X) orta kisimda bulunamadi; "
                "Lednicer formatiysa --format lednicer deneyin."
            )
        part1 = all_pts[: le_idx + 1]
        part2 = all_pts[le_idx:]
        s1 = _clean_monotonic_surface(part1)
        s2 = _clean_monotonic_surface(part2)
        mid_x = 0.5 * (max(s1[0][0], s2[0][0]) + min(s1[-1][0], s2[-1][0]))
        y1_mid = _pchip_eval(s1, mid_x)
        y2_mid = _pchip_eval(s2, mid_x)
        upper, lower = (s1, s2) if y1_mid >= y2_mid else (s2, s1)

    le_pt = upper[0] if upper[0][0] <= lower[0][0] else lower[0]
    te_u = upper[-1]
    te_l = lower[-1]
    te_gap = math.hypot(te_u[0] - te_l[0], te_u[1] - te_l[1])

    return AirfoilData(
        name=name,
        fmt=detected_fmt,
        raw_text=text,
        upper=upper,
        lower=lower,
        le_point=le_pt,
        te_upper=te_u,
        te_lower=te_l,
        te_gap=te_gap,
        total_points=total_pts,
    )


# ---------------------------------------------------------------------------
# 2. PCHIP (Monotone Cubic Hermite) Interpolator - Pure Python
# ---------------------------------------------------------------------------

def _pchip_slopes(xs: Sequence[float], ys: Sequence[float]) -> List[float]:
    n = len(xs)
    if n == 2:
        s = (ys[1] - ys[0]) / (xs[1] - xs[0])
        return [s, s]

    h = [xs[i + 1] - xs[i] for i in range(n - 1)]
    delta = [(ys[i + 1] - ys[i]) / h[i] for i in range(n - 1)]
    d = [0.0] * n

    for i in range(1, n - 1):
        if delta[i - 1] * delta[i] > 0.0:
            w1 = 2.0 * h[i] + h[i - 1]
            w2 = h[i] + 2.0 * h[i - 1]
            d[i] = (w1 + w2) / (w1 / delta[i - 1] + w2 / delta[i])
        else:
            d[i] = 0.0

    # Uc noktalar (Fritsch-Carlson tek tarafli uc nokta formulu)
    d0 = ((2.0 * h[0] + h[1]) * delta[0] - h[0] * delta[1]) / (h[0] + h[1])
    if d0 * delta[0] <= 0.0:
        d0 = 0.0
    elif delta[0] * delta[1] < 0.0 and abs(d0) > abs(3.0 * delta[0]):
        d0 = 3.0 * delta[0]
    d[0] = d0

    dn = ((2.0 * h[-1] + h[-2]) * delta[-1] - h[-1] * delta[-2]) / (h[-1] + h[-2])
    if dn * delta[-1] <= 0.0:
        dn = 0.0
    elif delta[-1] * delta[-2] < 0.0 and abs(dn) > abs(3.0 * delta[-1]):
        dn = 3.0 * delta[-1]
    d[-1] = dn

    return d


def _pchip_eval(surface: Sequence[Tuple[float, float]], x: float, slopes: Optional[Sequence[float]] = None) -> float:
    xs = [p[0] for p in surface]
    ys = [p[1] for p in surface]
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]

    if slopes is None:
        slopes = _pchip_slopes(xs, ys)

    # Ikili arama ile araligi bul
    lo, hi = 0, len(xs) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid

    h = xs[hi] - xs[lo]
    t = (x - xs[lo]) / h
    t2 = t * t
    t3 = t2 * t
    h00 = 2.0 * t3 - 3.0 * t2 + 1.0
    h10 = t3 - 2.0 * t2 + t
    h01 = -2.0 * t3 + 3.0 * t2
    h11 = t3 - t2
    return h00 * ys[lo] + h10 * h * slopes[lo] + h01 * ys[hi] + h11 * h * slopes[hi]


# ---------------------------------------------------------------------------
# 3. Geometry Helpers for Medial Axis (Inscribed Circle) Camberline
# ---------------------------------------------------------------------------

def _point_to_segment_dist_sq(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> float:
    dx = bx - ax
    dy = by - ay
    denom = dx * dx + dy * dy
    if denom <= 1e-24:
        return (px - ax) ** 2 + (py - ay) ** 2
    t = ((px - ax) * dx + (py - ay) * dy) / denom
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    cx = ax + t * dx
    cy = ay + t * dy
    return (px - cx) ** 2 + (py - cy) ** 2


def _dist_to_polyline(px: float, py: float, poly: Sequence[Tuple[float, float]]) -> float:
    best_sq = float("inf")
    for i in range(len(poly) - 1):
        ax, ay = poly[i]
        bx, by = poly[i + 1]
        d2 = _point_to_segment_dist_sq(px, py, ax, ay, bx, by)
        if d2 < best_sq:
            best_sq = d2
    return math.sqrt(best_sq)


def _sample_polyline_dense(surface: Sequence[Tuple[float, float]], n_dense: int = 320) -> List[Tuple[float, float]]:
    """
    Yuzeyi cosine dagilimli yogun bir polyline'a ornekler (LE/TE civari yuksek hassasiyet).
    """
    x_min = surface[0][0]
    x_max = surface[-1][0]
    xs = [p[0] for p in surface]
    ys = [p[1] for p in surface]
    slopes = _pchip_slopes(xs, ys)
    pts: List[Tuple[float, float]] = []
    for k in range(n_dense):
        beta = math.pi * k / (n_dense - 1)
        u = 0.5 * (1.0 - math.cos(beta))
        x = x_min + u * (x_max - x_min)
        y = _pchip_eval(surface, x, slopes)
        pts.append((x, y))
    return pts


def _inscribed_circle_from_upper_x(
    x_u: float,
    upper_poly: Sequence[Tuple[float, float]],
    lower_poly: Sequence[Tuple[float, float]],
    upper_surface: Sequence[Tuple[float, float]],
    upper_slopes: Sequence[float],
) -> Optional[Tuple[float, float, float]]:
    """
    Ust yuzeyde x_u noktasinda teget olan ve alt yuzeye de teget kalan
    maksimum ic teget cemberin merkezini (cx, cy) ve capini (2*r) bulur.
    """
    eps = 1e-5
    x0 = max(upper_surface[0][0], x_u - eps)
    x1 = min(upper_surface[-1][0], x_u + eps)
    if x1 - x0 <= 1e-12:
        return None
    y_u = _pchip_eval(upper_surface, x_u, upper_slopes)
    dy_dx = (_pchip_eval(upper_surface, x1, upper_slopes) - _pchip_eval(upper_surface, x0, upper_slopes)) / (x1 - x0)

    # Ust yuzeyde teget vektor (1, dy_dx) -> ice bakan (asagi) birim normal: (dy_dx, -1) / norm
    norm = math.hypot(dy_dx, 1.0)
    nx = dy_dx / norm
    ny = -1.0 / norm

    d0 = _dist_to_polyline(x_u, y_u, lower_poly)
    if d0 <= 1e-9:
        return (x_u, y_u, 0.0)

    # f(r) = dist(P + r*n, lower) - r ; f(0) > 0, r buyudukce f(r) < 0
    r_lo = 0.0
    r_hi = d0
    for _ in range(16):
        cx = x_u + r_hi * nx
        cy = y_u + r_hi * ny
        if _dist_to_polyline(cx, cy, lower_poly) - r_hi <= 0.0:
            break
        r_hi *= 1.6
    else:
        return None

    for _ in range(42):
        r_mid = 0.5 * (r_lo + r_hi)
        cx = x_u + r_mid * nx
        cy = y_u + r_mid * ny
        f_mid = _dist_to_polyline(cx, cy, lower_poly) - r_mid
        if f_mid > 0.0:
            r_lo = r_mid
        else:
            r_hi = r_mid

    r_star = 0.5 * (r_lo + r_hi)
    cx = x_u + r_star * nx
    cy = y_u + r_star * ny
    return (cx, cy, 2.0 * r_star)


# ---------------------------------------------------------------------------
# 4. SolidCraft Transform (Exact 15-digit match with sketch.insert_airfoil)
# ---------------------------------------------------------------------------

def transform_airfoil_point(
    u: float,
    v: float,
    chord: float,
    pivot: float = 0.0,
    at: Tuple[float, float] = (0.0, 0.0),
    angle_deg: float = 0.0,
    flip: bool = False,
) -> Tuple[float, float]:
    """
    SolidCraft'in `sketch.insert_airfoil` donusumuyle birebir ayni 2B donusum:
      1) flip=True ise v = -v
      2) dx = (u - pivot) * chord, dy = v * chord
      3) angle_deg kadar saatin tersi yonunde (CCW) dondur + at ekle
    """
    if flip:
        v = -v
    dx = (u - pivot) * chord
    dy = v * chord
    rad = math.radians(angle_deg)
    c = math.cos(rad)
    s = math.sin(rad)
    x = at[0] + dx * c - dy * s
    y = at[1] + dx * s + dy * c
    return (x, y)


# ---------------------------------------------------------------------------
# 5. Camberline Computation & Summary Metrics
# ---------------------------------------------------------------------------

def _make_station_grid(
    n_stations: int,
    spacing: str,
    x_min: float,
    x_max: float,
) -> List[float]:
    if n_stations < 2:
        raise ValueError("Istasyon sayisi en az 2 olmalidir.")
    if x_max <= x_min:
        raise ValueError(f"Gecersiz veter araligi: x_start ({x_min}) < x_end ({x_max}) olmalidir.")

    grid: List[float] = []
    for k in range(n_stations):
        if spacing == "cosine":
            u = 0.5 * (1.0 - math.cos(math.pi * k / (n_stations - 1)))
        elif spacing == "uniform":
            u = k / (n_stations - 1)
        else:
            raise ValueError(f"Gecersiz dagilim tipi: {spacing} (beklenen: cosine | uniform)")
        grid.append(x_min + u * (x_max - x_min))
    return grid


def compute_camberline(
    airfoil: AirfoilData,
    chord: float = 100.0,
    pivot: float = 0.0,
    at: Tuple[float, float] = (0.0, 0.0),
    angle_deg: float = 0.0,
    flip: bool = False,
    plane: str = "XY",
    method: str = "midpoint",
    stations: int = 41,
    spacing: str = "cosine",
    x_start_pct: float = 0.0,
    x_end_pct: float = 100.0,
) -> Tuple[List[CamberSample], AirfoilSummary]:
    """
    Secilen yontem (`midpoint` veya `medial`) ve parametrelere gore
    camberline noktalarini ve aerodinamik ozet istatistiklerini hesaplar.
    """
    if chord <= 0:
        raise ValueError("Veter uzunlugu (chord) 0'dan buyuk olmalidir.")
    if not (0.0 <= x_start_pct < x_end_pct <= 100.0):
        raise ValueError("x_start ve x_end 0..100 araliginda ve x_start < x_end olmalidir.")

    x_dom_min = max(airfoil.upper[0][0], airfoil.lower[0][0])
    x_dom_max = min(airfoil.upper[-1][0], airfoil.lower[-1][0])
    x_span = x_dom_max - x_dom_min

    u_xs = [p[0] for p in airfoil.upper]
    u_ys = [p[1] for p in airfoil.upper]
    l_xs = [p[0] for p in airfoil.lower]
    l_ys = [p[1] for p in airfoil.lower]
    u_slopes = _pchip_slopes(u_xs, u_ys)
    l_slopes = _pchip_slopes(l_xs, l_ys)

    # Full-chord yogun tarama ile kesin maksimum kamburluk & kalinlik hesabi
    dense_x = _make_station_grid(401, "cosine", x_dom_min, x_dom_max)

    if method == "midpoint":
        dense_curve: List[Tuple[float, float, float]] = []
        for x in dense_x:
            yu = _pchip_eval(airfoil.upper, x, u_slopes)
            yl = _pchip_eval(airfoil.lower, x, l_slopes)
            dense_curve.append((x, 0.5 * (yu + yl), max(0.0, yu - yl)))

        req_x = _make_station_grid(
            stations,
            spacing,
            x_dom_min + (x_start_pct / 100.0) * x_span,
            x_dom_min + (x_end_pct / 100.0) * x_span,
        )
        raw_samples: List[Tuple[float, float, float]] = []
        for x in req_x:
            yu = _pchip_eval(airfoil.upper, x, u_slopes)
            yl = _pchip_eval(airfoil.lower, x, l_slopes)
            raw_samples.append((x, 0.5 * (yu + yl), max(0.0, yu - yl)))

    elif method == "medial":
        upper_poly = _sample_polyline_dense(airfoil.upper, n_dense=360)
        lower_poly = _sample_polyline_dense(airfoil.lower, n_dense=360)

        # Yogun ic teget cember merkezlerini hesapla
        medial_pts: List[Tuple[float, float, float]] = []
        # LE uc noktasi
        le_y = 0.5 * (_pchip_eval(airfoil.upper, x_dom_min, u_slopes) + _pchip_eval(airfoil.lower, x_dom_min, l_slopes))
        medial_pts.append((x_dom_min, le_y, 0.0))

        scan_xs = _make_station_grid(240, "cosine", x_dom_min + 0.004 * x_span, x_dom_max - 0.002 * x_span)
        for xu in scan_xs:
            res = _inscribed_circle_from_upper_x(xu, upper_poly, lower_poly, airfoil.upper, u_slopes)
            if res is None:
                continue
            cx, cy, diam = res
            if x_dom_min < cx < x_dom_max:
                medial_pts.append((cx, cy, diam))

        # TE orta noktasi
        te_x = 0.5 * (airfoil.te_upper[0] + airfoil.te_lower[0])
        te_y = 0.5 * (airfoil.te_upper[1] + airfoil.te_lower[1])
        medial_pts.append((te_x, te_y, airfoil.te_gap))

        # Monoton artan cx uzerine temizle ve PCHIP ile yeniden ornekle
        medial_pts.sort(key=lambda p: p[0])
        clean_xy: List[Tuple[float, float]] = []
        clean_xt: List[Tuple[float, float]] = []
        for cx, cy, diam in medial_pts:
            if clean_xy and abs(cx - clean_xy[-1][0]) < 1e-6:
                continue
            clean_xy.append((cx, cy))
            clean_xt.append((cx, diam))

        m_xs = [p[0] for p in clean_xy]
        m_ys = [p[1] for p in clean_xy]
        m_ts = [p[1] for p in clean_xt]
        my_slopes = _pchip_slopes(m_xs, m_ys)
        mt_slopes = _pchip_slopes(m_xs, m_ts)

        dense_curve = [
            (x, _pchip_eval(clean_xy, x, my_slopes), max(0.0, _pchip_eval(clean_xt, x, mt_slopes)))
            for x in dense_x
        ]
        req_x = _make_station_grid(
            stations,
            spacing,
            x_dom_min + (x_start_pct / 100.0) * x_span,
            x_dom_min + (x_end_pct / 100.0) * x_span,
        )
        raw_samples = [
            (x, _pchip_eval(clean_xy, x, my_slopes), max(0.0, _pchip_eval(clean_xt, x, mt_slopes)))
            for x in req_x
        ]
    else:
        raise ValueError(f"Gecersiz camberline yontemi: {method} (beklenen: midpoint | medial)")

    # Maksimum kamburluk (mutlak degerce) ve maksimum kalinlik
    max_c_pt = max(dense_curve, key=lambda p: abs(p[1]))
    max_t_pt = max(dense_curve, key=lambda p: p[2])

    # Sketch koordinatlarina donustur
    samples: List[CamberSample] = []
    for x_n, y_n, t_n in raw_samples:
        sx, sy = transform_airfoil_point(
            x_n, y_n, chord=chord, pivot=pivot, at=at, angle_deg=angle_deg, flip=flip
        )
        samples.append(
            CamberSample(
                x_norm=x_n,
                y_norm=y_n,
                t_norm=t_n,
                x_sketch=sx,
                y_sketch=sy,
                t_mm=t_n * chord,
            )
        )

    # Camberline yay uzunlugu (mm)
    arc_len = 0.0
    for i in range(len(samples) - 1):
        arc_len += math.hypot(
            samples[i + 1].x_sketch - samples[i].x_sketch,
            samples[i + 1].y_sketch - samples[i].y_sketch,
        )

    # LE ve TE egim acilari (normalize koordinatlarda, temiz aerodinamik aralikta derece)
    def _eval_dense_y(target_x: float) -> float:
        for idx in range(len(dense_curve) - 1):
            x0, y0, _ = dense_curve[idx]
            x1, y1, _ = dense_curve[idx + 1]
            if x0 <= target_x <= x1:
                if abs(x1 - x0) <= 1e-12:
                    return y0
                t = (target_x - x0) / (x1 - x0)
                return y0 + t * (y1 - y0)
        return dense_curve[0][1] if target_x <= dense_curve[0][0] else dense_curve[-1][1]

    le_x0 = x_dom_min + 0.01 * x_span
    le_x1 = x_dom_min + 0.04 * x_span
    le_angle = math.degrees(math.atan2(_eval_dense_y(le_x1) - _eval_dense_y(le_x0), le_x1 - le_x0))

    te_x0 = x_dom_min + 0.96 * x_span
    te_x1 = x_dom_max
    te_angle = math.degrees(math.atan2(_eval_dense_y(te_x1) - _eval_dense_y(te_x0), te_x1 - te_x0))

    summary = AirfoilSummary(
        airfoil_name=airfoil.name,
        dat_format=airfoil.fmt,
        source_points=airfoil.total_points,
        chord_mm=chord,
        pivot=pivot,
        at_mm=at,
        angle_deg=angle_deg,
        flip=flip,
        plane=plane,
        method=method,
        spacing=spacing,
        stations=len(samples),
        x_range_pct=(x_start_pct, x_end_pct),
        max_camber_pct=max_c_pt[1] * 100.0,
        max_camber_mm=max_c_pt[1] * chord,
        max_camber_x_pct=((max_c_pt[0] - x_dom_min) / x_span) * 100.0,
        max_thickness_pct=max_t_pt[2] * 100.0,
        max_thickness_mm=max_t_pt[2] * chord,
        max_thickness_x_pct=((max_t_pt[0] - x_dom_min) / x_span) * 100.0,
        te_gap_pct=airfoil.te_gap * 100.0,
        te_gap_mm=airfoil.te_gap * chord,
        camberline_length_mm=arc_len,
        le_angle_deg=le_angle,
        te_angle_deg=te_angle,
    )

    return samples, summary


# ---------------------------------------------------------------------------
# 6. SolidCraft Command Builder
# ---------------------------------------------------------------------------

def build_airfoil_and_camberline_commands(
    airfoil: AirfoilData,
    samples: Sequence[CamberSample],
    summary: AirfoilSummary,
    airfoil_sketch_name: Optional[str] = None,
    camber_sketch_name: Optional[str] = None,
    curve_type: str = "fit",
    add_chord_line: bool = False,
    mark_max_camber: bool = False,
    dat_path: Optional[str] = None,
) -> List[dict]:
    """
    1) Sketch 1: `sketch.insert_airfoil` ile airfoil profilini aktarir ve kapatir.
    2) Sketch 2: Ayni duzlemde AYRI bir sketch olusturur ve camberline'i
       NORMAL egri olarak (`sketch.spline.fit_point` veya `sketch.line`) cizer.
    """
    safe_base = re.sub(r"[^A-Za-z0-9_-]+", "_", airfoil.name).strip("_") or "Airfoil"
    af_name = airfoil_sketch_name or f"Airfoil_{safe_base}"
    cb_name = camber_sketch_name or f"Camberline_{safe_base}"

    insert_params: Dict[str, object] = {
        "chord": summary.chord_mm,
        "pivot": summary.pivot,
        "at": [summary.at_mm[0], summary.at_mm[1]],
        "angle": summary.angle_deg,
        "flip": summary.flip,
        "plane": summary.plane,
        "name": af_name,
    }
    # Dosya yolu yerine raw text gondermek hem headless hem canli MCP sandbox kurallarinda
    # (--allow-path gerektirmeden) her zaman sorunsuz calisir!
    insert_params["text"] = airfoil.raw_text

    camber_pts_2d = [[round(s.x_sketch, 6), round(s.y_sketch, 6)] for s in samples]

    if curve_type == "fit":
        camber_cmd = {
            "command": "sketch.spline.fit_point",
            "params": {"points": camber_pts_2d},
        }
    elif curve_type == "line":
        camber_cmd = {
            "command": "sketch.line",
            "params": {"points": camber_pts_2d, "construction": False},
        }
    else:
        raise ValueError(f"Gecersiz egri tipi: {curve_type} (beklenen: fit | line)")

    commands: List[dict] = [
        {"command": "sketch.insert_airfoil", "params": insert_params},
        {"command": "sketch.finish", "params": {}},
        {"command": "sketch.create", "params": {"plane": summary.plane, "name": cb_name}},
        camber_cmd,
    ]

    if add_chord_line:
        le_x, le_y = transform_airfoil_point(
            airfoil.le_point[0],
            airfoil.le_point[1],
            chord=summary.chord_mm,
            pivot=summary.pivot,
            at=summary.at_mm,
            angle_deg=summary.angle_deg,
            flip=summary.flip,
        )
        te_x, te_y = transform_airfoil_point(
            0.5 * (airfoil.te_upper[0] + airfoil.te_lower[0]),
            0.5 * (airfoil.te_upper[1] + airfoil.te_lower[1]),
            chord=summary.chord_mm,
            pivot=summary.pivot,
            at=summary.at_mm,
            angle_deg=summary.angle_deg,
            flip=summary.flip,
        )
        commands.append(
            {
                "command": "sketch.line",
                "params": {
                    "points": [[round(le_x, 6), round(le_y, 6)], [round(te_x, 6), round(te_y, 6)]],
                    "construction": True,
                },
            }
        )

    if mark_max_camber:
        # En yuksek kamburluk noktasini camberline sketch'inde isaretle
        max_s = max(samples, key=lambda s: abs(s.y_norm))
        commands.append(
            {
                "command": "sketch.point",
                "params": {"point": [round(max_s.x_sketch, 6), round(max_s.y_sketch, 6)]},
            }
        )

    commands.append({"command": "sketch.finish", "params": {}})
    return commands


# ---------------------------------------------------------------------------
# 7. Reporting (Summary Table + CSV)
# ---------------------------------------------------------------------------

def format_summary_table(summary: AirfoilSummary) -> str:
    method_label = (
        "Dikey Orta Egri (midpoint)"
        if summary.method == "midpoint"
        else "Ic Teget Cember / Medial Axis (medial)"
    )
    rows = [
        ("Airfoil Adi", summary.airfoil_name),
        ("DAT Formati / Nokta Sayisi", f"{summary.dat_format} ({summary.source_points} nokta)"),
        ("Veter Uzunlugu (chord)", f"{summary.chord_mm:.3f} mm"),
        ("Yerlesim (plane / pivot / at / aci)", f"{summary.plane} | pivot={summary.pivot} | at=({summary.at_mm[0]}, {summary.at_mm[1]}) mm | aci={summary.angle_deg} deg | flip={summary.flip}"),
        ("Camberline Yontemi", method_label),
        ("Ornekleme", f"{summary.stations} nokta ({summary.spacing}), %{summary.x_range_pct[0]:.1f} - %{summary.x_range_pct[1]:.1f}"),
        ("Maks. Kamburluk (Max Camber)", f"%{summary.max_camber_pct:.3f} ({summary.max_camber_mm:.3f} mm) @ %{summary.max_camber_x_pct:.2f} chord"),
        ("Maks. Kalinlik (Max Thickness)", f"%{summary.max_thickness_pct:.3f} ({summary.max_thickness_mm:.3f} mm) @ %{summary.max_thickness_x_pct:.2f} chord"),
        ("Firar Kenari Acikligi (TE Gap)", f"%{summary.te_gap_pct:.4f} ({summary.te_gap_mm:.4f} mm)"),
        ("Camberline Yay Uzunlugu", f"{summary.camberline_length_mm:.3f} mm"),
        ("Hucum / Firar Kenari Egimi", f"LE: {summary.le_angle_deg:+.2f} deg | TE: {summary.te_angle_deg:+.2f} deg"),
    ]
    w1 = max(len(r[0]) for r in rows)
    w2 = max(len(r[1]) for r in rows)
    sep = f"+-{'-' * w1}-+-{'-' * w2}-+"
    lines = [sep]
    for k, v in rows:
        lines.append(f"| {k.ljust(w1)} | {v.ljust(w2)} |")
    lines.append(sep)
    return "\n".join(lines)


def write_camberline_csv(samples: Sequence[CamberSample], csv_path: str) -> str:
    p = Path(csv_path).expanduser().resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["index", "x_norm", "y_norm", "thickness_norm", "x_sketch_mm", "y_sketch_mm", "thickness_mm"])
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
    return str(p)


# ---------------------------------------------------------------------------
# 8. Interactive Post-Load Parameter Wizard
# ---------------------------------------------------------------------------

def _prompt_choice(label: str, choices: Sequence[str], default: str) -> str:
    choice_str = "/".join(choices)
    while True:
        raw = input(f"{label} [{choice_str}] (varsayilan: {default}): ").strip().lower()
        if not raw:
            return default
        if raw in choices:
            return raw
        print(f"  Gecersiz secim. Lutfen sunlardan birini girin: {choice_str}")


def _prompt_float(label: str, default: float) -> float:
    while True:
        raw = input(f"{label} (varsayilan: {default}): ").strip().replace(",", ".")
        if not raw:
            return default
        try:
            return float(raw)
        except ValueError:
            print("  Lutfen gecerli bir sayi girin.")


def _prompt_int(label: str, default: int, min_val: int, max_val: int) -> int:
    while True:
        raw = input(f"{label} [{min_val}-{max_val}] (varsayilan: {default}): ").strip()
        if not raw:
            return default
        try:
            val = int(raw)
            if min_val <= val <= max_val:
                return val
        except ValueError:
            pass
        print(f"  Lutfen {min_val} ile {max_val} arasinda bir tam sayi girin.")


def _prompt_bool(label: str, default: bool) -> bool:
    d_str = "e" if default else "h"
    while True:
        raw = input(f"{label} [e/h] (varsayilan: {d_str}): ").strip().lower()
        if not raw:
            return default
        if raw in ("e", "evet", "y", "yes", "1", "true"):
            return True
        if raw in ("h", "hayir", "n", "no", "0", "false"):
            return False
        print("  Lutfen 'e' (evet) veya 'h' (hayir) girin.")


def run_interactive_wizard(dat_file: Optional[str], args: argparse.Namespace) -> argparse.Namespace:
    print("============================================================")
    print("  SolidCraft Airfoil + Camberline Sihirbazi")
    print("============================================================")

    while not dat_file:
        dat_file = input("Airfoil .dat dosya yolu: ").strip().strip('"').strip("'")
    p = Path(dat_file).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"DAT dosyasi bulunamadi: {p}")

    raw_text = p.read_text(encoding="utf-8-sig")
    airfoil = parse_airfoil_dat(raw_text, default_name=p.stem, fmt_override=args.format)
    print(f"\n[YUKLENDI] {p.name}")
    print(f"  Format       : {airfoil.fmt}")
    print(f"  Nokta sayisi : {airfoil.total_points} (ust: {len(airfoil.upper)}, alt: {len(airfoil.lower)})")
    print(f"  TE acikligi  : %{airfoil.te_gap * 100:.4f}\n")

    print("--- 1. Airfoil Yerlesim Parametreleri (insert_airfoil) ---")
    args.dat_file = str(p)
    args.chord = _prompt_float("Veter uzunlugu / chord (mm)", args.chord)
    args.plane = _prompt_choice("Sketch duzlemi", ("xy", "xz", "yz"), args.plane.lower()).upper()
    args.pivot = _prompt_float("Pivot orani (0=LE, 0.25=c/4, 1=TE)", args.pivot)
    args.at_x = _prompt_float("Konum X (mm)", args.at_x)
    args.at_y = _prompt_float("Konum Y (mm)", args.at_y)
    args.angle = _prompt_float("Donus acisi (derece, CCW)", args.angle)
    args.flip = _prompt_bool("Airfoil aynalansin mi (flip)", args.flip)

    print("\n--- 2. Camberline Yontemi ve Parametreleri ---")
    print("  midpoint : Standart dikey orta egri  y_c(x) = (y_ust + y_alt) / 2")
    print("  medial   : Ic teget cember / kalinliga dik merkez egrisi")
    args.method = _prompt_choice("Camberline yontemi", ("midpoint", "medial"), args.method)
    args.stations = _prompt_int("Camberline nokta sayisi", args.stations, 5, 200)
    args.spacing = _prompt_choice("Nokta dagilimi", ("cosine", "uniform"), args.spacing)
    args.x_start = _prompt_float("Baslangic veter yuzdesi (%)", args.x_start)
    args.x_end = _prompt_float("Bitis veter yuzdesi (%)", args.x_end)
    args.curve_type = _prompt_choice("Camberline egri tipi", ("fit", "line"), args.curve_type)
    args.chord_line = _prompt_bool("Veter cizgisi (yardimci) eklensin mi", args.chord_line)
    args.mark_max_camber = _prompt_bool("Maks. kamburluk noktasi isaretlensin mi", args.mark_max_camber)
    print()
    return args


# ---------------------------------------------------------------------------
# 9. CLI Entrypoint
# ---------------------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="DAT airfoil kesidini SolidCraft'a aktarir ve parametrik camberline cizer."
    )
    parser.add_argument("dat_file", nargs="?", help="Airfoil .dat dosya yolu (Selig veya Lednicer).")
    parser.add_argument("--interactive", action="store_true", help=".dat yuklendikten sonra tum parametreleri etkilesimli sec.")
    parser.add_argument("--format", choices=("selig", "lednicer"), default=None, help=".dat formatini zorla.")

    # Airfoil insert_airfoil parametreleri
    parser.add_argument("--chord", type=float, default=100.0, help="Veter uzunlugu mm (varsayilan: 100).")
    parser.add_argument("--pivot", type=float, default=0.0, help="Pivot orani 0..1 (varsayilan: 0).")
    parser.add_argument("--at-x", type=float, default=0.0, help="Yerlesim X mm (varsayilan: 0).")
    parser.add_argument("--at-y", type=float, default=0.0, help="Yerlesim Y mm (varsayilan: 0).")
    parser.add_argument("--angle", type=float, default=0.0, help="Donus acisi derece CCW (varsayilan: 0).")
    parser.add_argument("--flip", action="store_true", help="Airfoil'i veter ekseninde aynala.")
    parser.add_argument("--plane", default="XY", help="Sketch duzlemi (XY, XZ, YZ; varsayilan: XY).")
    parser.add_argument("--airfoil-name", default=None, help="Airfoil sketch adi.")
    parser.add_argument("--camber-name", default=None, help="Camberline sketch adi.")

    # Camberline parametreleri
    parser.add_argument(
        "--method",
        choices=("midpoint", "medial"),
        default="midpoint",
        help="Camberline yontemi: midpoint (dikey orta nokta) veya medial (ic teget cember).",
    )
    parser.add_argument("--stations", type=int, default=41, help="Camberline nokta sayisi (varsayilan: 41).")
    parser.add_argument(
        "--spacing",
        choices=("cosine", "uniform"),
        default="cosine",
        help="Nokta dagilimi: cosine (varsayilan) veya uniform.",
    )
    parser.add_argument("--x-start", type=float, default=0.0, help="Camberline baslangic % chord (varsayilan: 0).")
    parser.add_argument("--x-end", type=float, default=100.0, help="Camberline bitis % chord (varsayilan: 100).")
    parser.add_argument(
        "--curve-type",
        choices=("fit", "line"),
        default="fit",
        help="Camberline cizim tipi: fit (fit-point spline, varsayilan) veya line (kirik cizgi).",
    )
    parser.add_argument("--chord-line", action="store_true", help="Camberline sketch'ine yardimci veter cizgisi ekle.")
    parser.add_argument("--mark-max-camber", action="store_true", help="Maks. kamburluk noktasini isaretle.")

    # Calistirma ve cikti secenekleri
    parser.add_argument("--live", action="store_true", help="Acik SolidCraft masaustu uygulamasina canli ciz.")
    parser.add_argument("--connect", default=None, help="Canli MCP baglanti adresi (opsiyonel).")
    parser.add_argument("--in", dest="in_file", default=None, help="Mevcut .sc dosyasinin icine ekle.")
    parser.add_argument("--out", default=None, help="Cikti .sc dosya yolu.")
    parser.add_argument("--preview", default=None, help="3B/2B onizleme PNG dosya yolu.")
    parser.add_argument("--csv", dest="csv_out", default=None, help="Camberline noktalarini CSV olarak kaydet.")
    parser.add_argument("--summary-json", default=None, help="Ozet metrikleri JSON olarak kaydet.")
    parser.add_argument("--dump-json", default=None, help="SolidCraft komut JSON'unu kaydet.")
    parser.add_argument("--cli", default=None, help="solidcraft-cli tam yolu.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        if args.interactive or (args.dat_file is None and sys.stdin.isatty()):
            args = run_interactive_wizard(args.dat_file, args)

        if not args.dat_file:
            raise ValueError("Lutfen bir .dat airfoil dosyasi belirtin.")

        dat_path = Path(args.dat_file).expanduser().resolve()
        if not dat_path.is_file():
            raise FileNotFoundError(f"DAT dosyasi bulunamadi: {dat_path}")

        raw_text = dat_path.read_text(encoding="utf-8-sig")
        airfoil = parse_airfoil_dat(raw_text, default_name=dat_path.stem, fmt_override=args.format)

        samples, summary = compute_camberline(
            airfoil,
            chord=args.chord,
            pivot=args.pivot,
            at=(args.at_x, args.at_y),
            angle_deg=args.angle,
            flip=args.flip,
            plane=args.plane,
            method=args.method,
            stations=args.stations,
            spacing=args.spacing,
            x_start_pct=args.x_start,
            x_end_pct=args.x_end,
        )

        commands = build_airfoil_and_camberline_commands(
            airfoil,
            samples,
            summary,
            airfoil_sketch_name=args.airfoil_name,
            camber_sketch_name=args.camber_name,
            curve_type=args.curve_type,
            add_chord_line=args.chord_line,
            mark_max_camber=args.mark_max_camber,
            dat_path=str(dat_path),
        )

        if args.dump_json:
            dp = Path(args.dump_json).expanduser().resolve()
            dp.parent.mkdir(parents=True, exist_ok=True)
            dp.write_text(json.dumps(commands, indent=2), encoding="utf-8")
            print(f"[OK] Komut JSON kaydedildi: {dp}")

        if args.csv_out:
            saved_csv = write_camberline_csv(samples, args.csv_out)
            print(f"[OK] Camberline CSV kaydedildi: {saved_csv}")

        if args.summary_json:
            sp = Path(args.summary_json).expanduser().resolve()
            sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_text(json.dumps(summary.__dict__, indent=2), encoding="utf-8")
            print(f"[OK] Ozet JSON kaydedildi: {sp}")

        cli_path = find_solidcraft_cli(args.cli)
        if args.live:
            run_live_mcp(cli_path, commands, connect_addr=args.connect)
            print("[OK] Airfoil ve camberline (ayri sketch) canli SolidCraft penceresine cizildi.")
        else:
            out_path = args.out or f"{dat_path.stem}_{args.method}.sc"
            plane_views = {"XY": "top", "XZ": "front", "YZ": "right"}
            res = run_headless(
                cli_path,
                commands,
                out_path=out_path,
                in_path=args.in_file,
                preview_path=args.preview,
                preview_view=plane_views.get(args.plane.upper(), "iso"),
            )
            print(f"[OK] SolidCraft tasarimi kaydedildi: {res['saved']}")
            if res.get("preview"):
                print(f"[OK] Onizleme goruntusu: {res['preview']}")

        print("\n" + format_summary_table(summary))
        return 0
    except Exception as exc:
        print(f"[HATA] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
