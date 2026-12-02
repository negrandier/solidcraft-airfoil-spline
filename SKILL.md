---
name: solidcraft-airfoil-spline
description: Draw ordered 3D splines from point lists and import .dat airfoils with parametric camberlines (midpoint or medial axis) into SolidCraft via solidcraft-cli.
---

# SolidCraft Airfoil & 3D Spline Skill

Use this skill when the user wants to:
1. Draw an exact-order 3D spline in SolidCraft from a list of 3D coordinates (`.txt`, `.csv`, or pasted text).
2. Import a `.dat` airfoil (Selig or Lednicer) into SolidCraft via `sketch.insert_airfoil` and generate a parametric camberline in a separate sketch as a normal curve, along with an aerodynamic summary table and optional CSV/PNG preview.

## Environment Check

Verify `solidcraft-cli` is installed (`which solidcraft-cli` or `~/.local/bin/solidcraft-cli --version`).
If missing on Linux `x86_64`, download the latest release binary from `tangency-labs/solidcraft` GitHub releases (`solidcraft-cli-*-linux-x86_64.tar.gz`) into `~/.local/bin/solidcraft-cli`.

## Workflows

### 1. Ordered 3D Spline
Run `solidcraft_spline.py` (never reorder user points):
```bash
python3 solidcraft_spline.py points.txt --out spline.sc --preview spline.png
```
Supports `--type fit|control|line`, `--unit mm|cm|m|in`, `--closed`, `--mark-points`, `--in existing.sc`, and `--live` (for local desktop MCP bridge).

### 2. Airfoil + Parametric Camberline
Run `solidcraft_airfoil.py`:
```bash
python3 solidcraft_airfoil.py airfoil.dat \
  --chord 100 --plane XY --pivot 0 --angle 0 \
  --method midpoint --stations 41 --spacing cosine \
  --out airfoil.sc --preview airfoil.png --csv camberline.csv
```
- Always allow the user to choose `--method` (`midpoint` or `medial`) and placement/sampling parameters after inspecting the `.dat` file.
- Airfoil is imported via `sketch.insert_airfoil`; camberline is drawn in a separate sketch on the same plane as a normal curve.

### 3. Local Web App Studio
To launch the interactive browser UI locally:
```bash
python3 app.py
```
