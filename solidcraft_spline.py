#!/usr/bin/env python3
"""
SolidCraft 3D Spline Agent / CLI
--------------------------------
Verilen 3B nokta listesini satir satir, tam verildigi sirada okuyarak
SolidCraft uzerinde 3B spline (veya kontrol noktali spline / 3B polyline) cizer.

Calisma modlari:
  1) Dosya modu (headless):
       python3 solidcraft_spline.py noktalar.txt --out spline.sc --preview spline.png
     Mevcut bir .sc dosyasina eklemek icin:
       python3 solidcraft_spline.py noktalar.txt --in mevcut.sc --out guncel.sc

  2) Canli Masaustu modu (--live):
       SolidCraft masaustu uygulamasinda:
         Preferences -> Assistant -> Agents through MCP -> Let AI agents connect
       acik iken acik pencereye dogrudan cizer:
       python3 solidcraft_spline.py noktalar.txt --live

  3) Etkilesimli (interaktif) mod:
       python3 solidcraft_spline.py --interactive
     veya argumansiz:
       python3 solidcraft_spline.py

Hicbir harici Python kutuphanesi gerektirmez (yalnizca Python 3 standart kutuphanesi).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple


UNIT_TO_MM = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "in": 25.4,
    "inch": 25.4,
}

SPLINE_COMMANDS = {
    "fit": "sketch.spline3d",
    "control": "sketch.spline3d.control_point",
    "line": "sketch.line3d",
}

NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
LABELED_XYZ_RE = re.compile(
    r"""
    (?P<axis>[xyzXYZ])\s*[:=]\s*
    (?P<val>[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?)
    """,
    re.VERBOSE,
)


@dataclass(frozen=True)
class ParsedPoint:
    line_no: int
    x: float
    y: float
    z: float

    def as_list(self, scale: float = 1.0) -> List[float]:
        return [
            round(self.x * scale, 9),
            round(self.y * scale, 9),
            round(self.z * scale, 9),
        ]


def _parse_float(token: str, allow_decimal_comma: bool) -> Optional[float]:
    t = token.strip()
    if not t:
        return None
    if allow_decimal_comma and "," in t and "." not in t:
        t = t.replace(",", ".")
    if not NUMBER_RE.match(t):
        return None
    val = float(t)
    if not math.isfinite(val):
        return None
    return val


def _strip_comment(line: str) -> str:
    for marker in ("#", "//"):
        idx = line.find(marker)
        if idx != -1:
            line = line[:idx]
    return line.strip()


def _try_parse_labeled(line: str) -> Optional[Tuple[float, float, float]]:
    matches = {m.group("axis").lower(): m.group("val") for m in LABELED_XYZ_RE.finditer(line)}
    if set(matches.keys()) == {"x", "y", "z"}:
        x = _parse_float(matches["x"], allow_decimal_comma=True)
        y = _parse_float(matches["y"], allow_decimal_comma=True)
        z = _parse_float(matches["z"], allow_decimal_comma=True)
        if x is not None and y is not None and z is not None:
            return (x, y, z)
    return None


def _tokenize_line(line: str) -> Tuple[List[str], bool]:
    """
    Satiri parcalar ve virgulun ondalik ayirici olup olamayacagini dondurur.
    """
    cleaned = line.strip()
    # Bas ve sondaki parantez/koseli parantezleri kaldir
    if (cleaned.startswith("(") and cleaned.endswith(")")) or (
        cleaned.startswith("[") and cleaned.endswith("]")
    ):
        cleaned = cleaned[1:-1].strip()

    # "P1: 10, 20, 30" gibi on etiket varsa ayir
    if ":" in cleaned and not LABELED_XYZ_RE.search(cleaned):
        left, right = cleaned.split(":", 1)
        if len(left.strip().split()) <= 2 and right.strip():
            cleaned = right.strip()
            if (cleaned.startswith("(") and cleaned.endswith(")")) or (
                cleaned.startswith("[") and cleaned.endswith("]")
            ):
                cleaned = cleaned[1:-1].strip()

    if ";" in cleaned:
        parts = [p.strip() for p in cleaned.split(";") if p.strip()]
        return parts, True

    if "\t" in cleaned:
        parts = [p.strip() for p in cleaned.split("\t") if p.strip()]
        return parts, True

    if "," in cleaned:
        # "10,5 20,3 30,1" (boslukla ayrilmis ondalik virgul) vs "10, 20, 30"
        ws_parts = cleaned.split()
        if len(ws_parts) >= 3 and all(
            _parse_float(p, allow_decimal_comma=True) is not None for p in ws_parts[-3:]
        ) and not any(p.endswith(",") for p in ws_parts):
            return ws_parts, True
        parts = [p.strip() for p in cleaned.split(",") if p.strip()]
        return parts, False

    parts = cleaned.split()
    return parts, True


def _is_header_line(tokens: Sequence[str]) -> bool:
    lowered = [t.strip().strip('"').strip("'").lower() for t in tokens]
    header_words = {"x", "y", "z", "point", "pt", "id", "index", "no", "name", "nokta", "sira"}
    # Hic sayi yoksa ve baslik kelimeleri iceriyorsa baslik satiri say
    if all(_parse_float(t, allow_decimal_comma=True) is None for t in tokens):
        if any(any(w == tok or tok.startswith(w + "_") or tok.startswith(w + "(") for w in header_words) for tok in lowered):
            return True
    return False


def parse_points(
    lines: Iterable[str],
    skip_first_col: bool = False,
    deduplicate_consecutive: bool = True,
    tolerance: float = 1e-6,
) -> Tuple[List[ParsedPoint], List[str]]:
    """
    Metin satirlarini sirasiyla okuyup 3B nokta listesine cevirir.
    Siralama KESINLIKLE korunur.
    """
    points: List[ParsedPoint] = []
    warnings: List[str] = []

    for line_no, raw in enumerate(lines, start=1):
        line = _strip_comment(raw)
        if not line:
            continue

        labeled = _try_parse_labeled(line)
        if labeled is not None:
            x, y, z = labeled
        else:
            tokens, allow_decimal_comma = _tokenize_line(line)
            if not tokens:
                continue

            if not points and _is_header_line(tokens):
                continue

            if skip_first_col:
                tokens = tokens[1:]

            nums = [_parse_float(t, allow_decimal_comma) for t in tokens]

            if len(tokens) == 3 and all(v is not None for v in nums):
                x, y, z = nums[0], nums[1], nums[2]  # type: ignore[assignment]
            elif len(tokens) == 4 and all(v is not None for v in nums[1:4]):
                # Ornek: "P1, 10, 20, 30" veya "1, 10, 20, 30"
                x, y, z = nums[1], nums[2], nums[3]  # type: ignore[assignment]
            else:
                raise ValueError(
                    f"Satir {line_no} okunamadi: '{raw.strip()}' "
                    "(Beklenen bicim: 'x, y, z' veya 'x y z' veya 'X=.. Y=.. Z=..')"
                )

        pt = ParsedPoint(line_no=line_no, x=float(x), y=float(y), z=float(z))

        if deduplicate_consecutive and points:
            prev = points[-1]
            dist = math.sqrt(
                (pt.x - prev.x) ** 2 + (pt.y - prev.y) ** 2 + (pt.z - prev.z) ** 2
            )
            if dist <= tolerance:
                warnings.append(
                    f"Uyari: Satir {line_no} onceki nokta (satir {prev.line_no}) ile ayni oldugu icin atlandi: "
                    f"[{pt.x}, {pt.y}, {pt.z}]"
                )
                continue

        points.append(pt)

    return points, warnings


def build_commands(
    points: Sequence[ParsedPoint],
    spline_type: str = "fit",
    sketch_name: str = "Spline3D",
    unit: str = "mm",
    closed: bool = False,
    mark_points: bool = False,
    keep_open: bool = False,
) -> List[dict]:
    """
    SolidCraft motor komut listesini olusturur.
    """
    if spline_type not in SPLINE_COMMANDS:
        raise ValueError(f"Gecersiz spline tipi: {spline_type}")
    if unit not in UNIT_TO_MM:
        raise ValueError(f"Gecersiz birim: {unit} (desteklenenler: {', '.join(UNIT_TO_MM)})")

    min_pts = 3 if spline_type == "control" else 2
    if len(points) < min_pts:
        raise ValueError(
            f"'{spline_type}' icin en az {min_pts} farkli nokta gerekir, bulunan: {len(points)}"
        )

    scale = UNIT_TO_MM[unit]
    coords = [p.as_list(scale) for p in points]

    if closed and coords[0] != coords[-1]:
        coords.append(list(coords[0]))

    commands: List[dict] = [
        {"command": "sketch.create3d", "params": {"name": sketch_name}},
        {"command": SPLINE_COMMANDS[spline_type], "params": {"points": coords}},
    ]

    if mark_points:
        for pt in coords[:-1] if (closed and coords[0] == coords[-1]) else coords:
            commands.append({"command": "sketch.point3d", "params": {"point": pt}})

    if not keep_open:
        commands.append({"command": "sketch.finish", "params": {}})

    return commands


def find_solidcraft_cli(explicit_path: Optional[str] = None) -> str:
    """
    solidcraft-cli ikilisini otomatik bulur (Linux, macOS, Windows).
    """
    if explicit_path:
        p = Path(explicit_path).expanduser()
        if p.is_file():
            return str(p)
        raise FileNotFoundError(f"Belirtilen solidcraft-cli bulunamadi: {explicit_path}")

    env_path = os.environ.get("SOLIDCRAFT_CLI")
    if env_path and Path(env_path).expanduser().is_file():
        return str(Path(env_path).expanduser())

    found = shutil.which("solidcraft-cli") or shutil.which("solidcraft.cli")
    if found:
        return found

    candidates: List[Path] = [
        Path.home() / ".local" / "bin" / "solidcraft-cli",
        Path("/usr/local/bin/solidcraft-cli"),
        Path("/opt/homebrew/bin/solidcraft-cli"),
    ]

    system = platform.system().lower()
    if system == "darwin":
        candidates.append(Path("/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli"))
    elif system == "windows":
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        candidates.append(Path(program_files) / "SolidCraft" / "solidcraft-cli.exe")
        if local_app_data:
            candidates.append(Path(local_app_data) / "Programs" / "SolidCraft" / "solidcraft-cli.exe")

    for cand in candidates:
        if cand.is_file():
            return str(cand)

    raise FileNotFoundError(
        "solidcraft-cli bulunamadi. Lutfen SolidCraft'i kurun (https://solidcraft.io/download/) "
        "veya --cli /yol/solidcraft-cli parametresi ile yolunu belirtin."
    )


def run_headless(
    cli_path: str,
    commands: List[dict],
    out_path: str,
    in_path: Optional[str] = None,
    preview_path: Optional[str] = None,
    preview_view: Optional[str] = None,
) -> dict:
    """
    Headless modda solidcraft-cli run ile .sc dosyasi uretir (ve isterse PNG onizleme alir).
    """
    out_file = Path(out_path).expanduser().resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)

    cmd = [cli_path, "run", "-", "--save", str(out_file), "--results"]
    if in_path:
        in_file = Path(in_path).expanduser().resolve()
        if not in_file.is_file():
            raise FileNotFoundError(f"Girdi tasarim dosyasi bulunamadi: {in_file}")
        cmd.extend(["--in", str(in_file)])

    proc = subprocess.run(
        cmd,
        input=json.dumps(commands),
        text=True,
        capture_output=True,
        check=False,
    )

    if proc.returncode != 0:
        err_detail = proc.stderr.strip() or proc.stdout.strip()
        raise RuntimeError(f"solidcraft-cli hatasi (kod {proc.returncode}):\n{err_detail}")

    result_data = json.loads(proc.stdout) if proc.stdout.strip() else []
    summary: dict = {
        "mode": "headless",
        "saved": str(out_file),
        "steps": len(commands),
        "results": result_data,
    }

    if preview_path:
        prev_file = Path(preview_path).expanduser().resolve()
        prev_file.parent.mkdir(parents=True, exist_ok=True)
        snap_cmd = [cli_path, "snapshot", str(out_file), "--out", str(prev_file)]
        if preview_view:
            snap_cmd.extend(["--view", preview_view])
        snap = subprocess.run(
            snap_cmd,
            text=True,
            capture_output=True,
            check=False,
        )
        if snap.returncode != 0:
            raise RuntimeError(f"Onizleme alinamadi:\n{snap.stderr.strip() or snap.stdout.strip()}")
        summary["preview"] = str(prev_file)

    return summary


def run_live_mcp(
    cli_path: str,
    commands: List[dict],
    connect_addr: Optional[str] = None,
    headless_mcp: bool = False,
) -> dict:
    """
    MCP JSON-RPC 2.0 uzerinden SolidCraft'a baglanip atomik batch calistirir.
    Varsayilan olarak acik SolidCraft masaustu uygulamasina kopru kurar (--connect).
    """
    mcp_cmd = [cli_path, "mcp"]
    if headless_mcp:
        mcp_cmd.append("--headless")
    elif connect_addr:
        mcp_cmd.extend(["--connect", connect_addr])
    else:
        mcp_cmd.append("--connect")

    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "solidcraft-spline-agent", "version": "1.0.0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "batch",
                "arguments": {"commands": commands, "verbose": False},
            },
        },
    ]

    payload = "\n".join(json.dumps(m) for m in messages) + "\n"
    proc = subprocess.run(
        mcp_cmd,
        input=payload,
        text=True,
        capture_output=True,
        check=False,
    )

    if proc.returncode != 0 and not proc.stdout.strip():
        err = proc.stderr.strip()
        raise RuntimeError(
            f"SolidCraft MCP baglantisi basarisiz oldu (kod {proc.returncode}).\n"
            "SolidCraft masaustu uygulamasinin acik oldugundan ve\n"
            "Preferences -> Assistant -> Agents through MCP -> Let AI agents connect\n"
            f"ayarin aktif oldugundan emin olun.\nDetay: {err}"
        )

    batch_reply = None
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("id") == 2:
            batch_reply = msg
            break

    if batch_reply is None:
        raise RuntimeError(
            f"MCP sunucusundan batch yaniti alinamadi.\nstderr: {proc.stderr.strip()}\nstdout: {proc.stdout.strip()}"
        )

    if "error" in batch_reply:
        raise RuntimeError(f"MCP JSON-RPC hatasi: {batch_reply['error']}")

    result = batch_reply.get("result", {})
    if result.get("isError"):
        text_parts = [c.get("text", "") for c in result.get("content", []) if isinstance(c, dict)]
        raise RuntimeError("SolidCraft batch hatasi: " + "\n".join(text_parts))

    parsed_body = None
    for item in result.get("content", []):
        if isinstance(item, dict) and item.get("type") == "text":
            try:
                parsed_body = json.loads(item["text"])
            except json.JSONDecodeError:
                parsed_body = item["text"]
            break

    return {
        "mode": "live-mcp" if not headless_mcp else "headless-mcp",
        "steps": len(commands),
        "reply": parsed_body,
    }


def interactive_loop(args: argparse.Namespace) -> int:
    print("============================================================")
    print("  SolidCraft 3B Spline Agent (Etkilesimli Mod)")
    print("============================================================")
    print("Noktalari satir satir girin (ornek: 0, 0, 0  veya  10 20 30).")
    print("Cizmek icin bos satir birakin veya 'ciz' yazin. Cikmak icin 'cikis'.\n")

    cli_path = find_solidcraft_cli(args.cli)
    counter = 1

    while True:
        print(f"--- Spline #{counter} noktalarini girin ---")
        lines: List[str] = []
        while True:
            try:
                line = input("> ")
            except EOFError:
                line = ""
            stripped = line.strip().lower()
            if stripped in ("cikis", "exit", "quit", "q"):
                print("Cikiliyor.")
                return 0
            if stripped in ("", "ciz", "draw", "bitir", "done"):
                break
            lines.append(line)

        if not lines:
            print("Nokta girilmedi. Cikmak icin 'cikis' yazabilirsiniz.\n")
            continue

        try:
            pts, warnings = parse_points(
                lines,
                skip_first_col=args.skip_first_col,
                deduplicate_consecutive=not args.strict,
            )
            for w in warnings:
                print(w, file=sys.stderr)

            sketch_name = args.name if counter == 1 else f"{args.name}_{counter}"
            commands = build_commands(
                pts,
                spline_type=args.type,
                sketch_name=sketch_name,
                unit=args.unit,
                closed=args.closed,
                mark_points=args.mark_points,
                keep_open=args.keep_open,
            )

            if args.live:
                res = run_live_mcp(cli_path, commands, connect_addr=args.connect)
                print(
                    f"[OK] {len(pts)} nokta ile 3B spline canli SolidCraft penceresine cizildi "
                    f"(Sketch: {sketch_name}).\n"
                )
            else:
                out_file = args.out or f"spline_{counter}.sc"
                res = run_headless(
                    cli_path,
                    commands,
                    out_path=out_file,
                    in_path=args.in_file,
                    preview_path=args.preview,
                )
                print(f"[OK] {len(pts)} nokta ile 3B spline kaydedildi: {res['saved']}")
                if res.get("preview"):
                    print(f"[OK] Onizleme goruntusu: {res['preview']}")
                print()

            counter += 1
        except Exception as exc:
            print(f"[HATA] {exc}\n", file=sys.stderr)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Nokta listesini satir satir takip edip SolidCraft'ta 3B spline cizer."
    )
    parser.add_argument(
        "points_file",
        nargs="?",
        help="Nokta listesi dosyasi (.txt / .csv). '-' verilirse stdin'den okur.",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Acik SolidCraft masaustu uygulamasina MCP uzerinden canli ciz.",
    )
    parser.add_argument(
        "--connect",
        default=None,
        help="Canli baglanti adresi (opsiyonel, ornek: 127.0.0.1:27878).",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Cikti SolidCraft tasarim dosyasi (.sc). Headless modda varsayilan: spline_3d.sc",
    )
    parser.add_argument(
        "--in",
        dest="in_file",
        default=None,
        help="Spline'i mevcut bir .sc dosyasinin icine ekle.",
    )
    parser.add_argument(
        "--preview",
        default=None,
        help="Headless modda 3B onizleme PNG dosyasi yolu (ornek: preview.png).",
    )
    parser.add_argument(
        "--name",
        default="Spline3D",
        help="Olusturulacak 3B sketch adi (varsayilan: Spline3D).",
    )
    parser.add_argument(
        "--type",
        choices=("fit", "control", "line"),
        default="fit",
        help="Cizim tipi: fit (noktalardan gecen 3B spline, varsayilan), control (kontrol noktali 3B spline), line (3B kirik cizgi).",
    )
    parser.add_argument(
        "--unit",
        choices=("mm", "cm", "m", "in"),
        default="mm",
        help="Girdi koordinatlarinin birimi (varsayilan: mm).",
    )
    parser.add_argument(
        "--closed",
        action="store_true",
        help="Ilk noktayi sona ekleyerek kapali 3B spline olustur.",
    )
    parser.add_argument(
        "--mark-points",
        action="store_true",
        help="Spline ile birlikte her koordinata acik 3B nokta (sketch.point3d) da yerlestir.",
    )
    parser.add_argument(
        "--keep-open",
        action="store_true",
        help="Cizimden sonra 3B sketch'i kapatma (duzenleme modunda birak).",
    )
    parser.add_argument(
        "--skip-first-col",
        action="store_true",
        help="Ilk sutunu (ornek: sira no veya etiket) her zaman atla.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Art arda tekrar eden noktalari otomatik atlama, hata ver.",
    )
    parser.add_argument(
        "--dump-json",
        default=None,
        help="Uretilen SolidCraft JSON komut listesini dosyaya kaydet.",
    )
    parser.add_argument(
        "--cli",
        default=None,
        help="solidcraft-cli ikilisinin tam yolu (otomatik algilanir).",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Etkilesimli (interaktif) nokta giris modunu baslat.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.interactive or (args.points_file is None and sys.stdin.isatty()):
        return interactive_loop(args)

    if args.points_file is None or args.points_file == "-":
        raw_lines = sys.stdin.read().splitlines()
    else:
        p = Path(args.points_file).expanduser()
        if not p.is_file():
            print(f"[HATA] Nokta dosyasi bulunamadi: {p}", file=sys.stderr)
            return 1
        raw_lines = p.read_text(encoding="utf-8-sig").splitlines()

    try:
        points, warnings = parse_points(
            raw_lines,
            skip_first_col=args.skip_first_col,
            deduplicate_consecutive=not args.strict,
        )
        for w in warnings:
            print(w, file=sys.stderr)

        commands = build_commands(
            points,
            spline_type=args.type,
            sketch_name=args.name,
            unit=args.unit,
            closed=args.closed,
            mark_points=args.mark_points,
            keep_open=args.keep_open,
        )

        if args.dump_json:
            dump_path = Path(args.dump_json).expanduser().resolve()
            dump_path.parent.mkdir(parents=True, exist_ok=True)
            dump_path.write_text(json.dumps(commands, indent=2), encoding="utf-8")
            print(f"[OK] SolidCraft komut JSON'u yazildi: {dump_path}")

        cli_path = find_solidcraft_cli(args.cli)

        if args.live:
            run_live_mcp(cli_path, commands, connect_addr=args.connect)
            print(
                f"[OK] {len(points)} nokta tam sirasiyla canli SolidCraft penceresinde cizildi "
                f"(Tip: {args.type}, Sketch: {args.name})."
            )
        else:
            out_path = args.out or "spline_3d.sc"
            summary = run_headless(
                cli_path,
                commands,
                out_path=out_path,
                in_path=args.in_file,
                preview_path=args.preview,
            )
            print(
                f"[OK] {len(points)} nokta tam sirasiyla cizildi ve kaydedildi: {summary['saved']} "
                f"(Tip: {args.type}, Sketch: {args.name})"
            )
            if summary.get("preview"):
                print(f"[OK] 3B onizleme kaydedildi: {summary['preview']}")

        return 0
    except Exception as exc:
        print(f"[HATA] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
