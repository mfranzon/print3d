"""Optional Sculptis modelling backend. Runs a locally installed engine, never Blender."""

from __future__ import annotations

from itertools import combinations
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any

from print3d.dfm import DfmError, inspect_mesh
from print3d.solidcraft import (
    SolidCraftError, _parse_part_meta,
    _place_on_bed_stl, _validate_declared_fits,
)

SCULPTIS_ENV = "SCULPTIS_BIN"
SCULPTIS_VERSION = "0.1.14"
SUFFIX = ".pipe"
DEFAULT_SCRIPT = "model.pipe"
DEFAULT_TIMEOUT = 120


class SculptisError(RuntimeError):
    """Missing engine, invalid script, or failed export."""


def find_sculptis() -> Path:
    explicit = os.environ.get(SCULPTIS_ENV, "").strip()
    path = Path(explicit).expanduser() if explicit else shutil.which("sculptis")
    if path and Path(path).is_file():
        resolved = Path(path).resolve()
        # npm's Windows shell shim is not a direct executable. Use its JS entry.
        if resolved.suffix.lower() == ".cmd":
            resolved = resolved.parent / "node_modules" / "sculptis" / "bin" / "sculptis.mjs"
        if resolved.is_file():
            return resolved
    raise SculptisError(f"Sculptis not found. Install sculptis {SCULPTIS_VERSION} or set {SCULPTIS_ENV} to sculptis.exe or bin/sculptis.mjs.")


def _command(binary: Path) -> list[str]:
    if binary.suffix.lower() == ".mjs":
        node = shutil.which("node")
        if not node:
            raise SculptisError("Node.js 18+ is required for the portable Sculptis CLI.")
        return [node, str(binary), "--wasm"]
    if binary.suffix.lower() in (".cmd", ".bat"):
        raise SculptisError("Set SCULPTIS_BIN to sculptis.exe or bin/sculptis.mjs, not a shell script.")
    return [str(binary)]


def _run(binary: Path, args: list[str], *, cwd: Path, code: str | None = None,
         timeout: int = DEFAULT_TIMEOUT) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run([*_command(binary), *args], cwd=cwd, input=code,
                              stdin=subprocess.DEVNULL if code is None else None,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SculptisError(f"Sculptis failed: {exc}") from exc


def require_version(binary: Path) -> str:
    result = _run(binary, ["--version"], cwd=binary.parent, timeout=5)
    match = re.search(r"^sculptis\s+v?(\d+(?:\.\d+)+)\s*$", result.stdout, re.M)
    if result.returncode or not match or match.group(1) != SCULPTIS_VERSION:
        raise SculptisError(f"print3d needs Sculptis {SCULPTIS_VERSION}; got {match.group(1) if match else 'unknown version'}.")
    return match.group(1)


def preamble(params: dict[str, Any]) -> str:
    vals: dict[str, Any] = {}
    if params.get("text"):
        text = " ".join(str(params["text"]).split())
        # Pipe strings do not have general escape sequences.
        quote = next((q for q in ('"', "'") if q not in text), None)
        if quote is None:
            raise SculptisError("Model text cannot contain both kinds of quote.")
        vals["text_value"] = quote + text + quote
    if params.get("size_mm"):
        vals.update(zip(("size_w", "size_d", "size_h"), params["size_mm"]))
    for key, prefix in (("dims", "dim"), ("fit", "fit")):
        for name, value in (params.get(key) or {}).items():
            name = re.sub(r"[^a-zA-Z0-9_]", "_", f"{prefix}_{name}")
            if name in vals:
                raise SculptisError(f"Duplicate model variable {name!r}")
            vals[name] = value
    lines = ['units("mm")']
    for name, value in vals.items():
        if name != "text_value":
            value = float(value)
            if not math.isfinite(value):
                raise SculptisError(f"Non-finite value for {name}")
        lines.append(f"{name} = {value}")
    return "\n".join(lines) + "\n"


def _eval(binary: Path, code: str, cwd: Path, args: list[str], timeout: int) -> dict[str, Any]:
    result = _run(binary, ["eval", "--strict", "--full", "--no-fs", *args, "-"],
                  cwd=cwd, code=code, timeout=timeout)
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError:
        report = {}
    if result.returncode or not isinstance(report, dict) or not report.get("ok"):
        raise SculptisError(f"Sculptis evaluation failed: {report.get('error') if isinstance(report, dict) and report.get('error') else result.stderr.strip()[-2000:] or result.returncode}")
    return report


def _metadata(script: Path) -> dict[str, Any]:
    sidecar = script.with_suffix(".print3d.json")
    if not sidecar.exists():
        return {}
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SculptisError(f"{sidecar.name}: {exc}") from exc
    if not isinstance(data, dict) or set(data) - {"parts", "fits"} or not isinstance(data.get("parts", {}), dict):
        raise SculptisError(f"{sidecar.name}: expected parts and/or fits metadata")
    return data


def run_sculptis_script(script: Path, out_mesh: Path, *, params: dict[str, Any] | None = None,
                        timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    script = script.expanduser().resolve()
    binary = find_sculptis()
    version = require_version(binary)
    source = script.read_text(encoding="utf-8")
    # STL has no unit metadata; prevent silently emitting metre-sized coordinates.
    for unit in re.finditer(r"\bunits?\s*\(", source):
        if not re.match(r"""\s*["']mm["']\s*\)""", source[unit.end():]):
            raise SculptisError("Print3d Sculptis scripts must use millimetres (units(\"mm\")).")
    code = preamble(params or {}) + source
    meta = _metadata(script)
    out_mesh = out_mesh.expanduser().resolve()
    out_mesh.parent.mkdir(parents=True, exist_ok=True)
    preview = out_mesh.with_suffix(".png")

    try:
        with tempfile.TemporaryDirectory(prefix=".sculptis-", dir=out_mesh.parent) as tmp:
            stage = Path(tmp)
            assembly, image = stage / "assembly.stl", stage / "preview.png"
            report = _eval(binary, code, script.parent,
                           ["--scene", "--out", str(assembly), "--draft", "--size", "512", "--render", str(image)], timeout)
            parts = report.get("parts")
            if not isinstance(parts, dict) or not parts or any(
                not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", name) or not p.get("watertight")
                for name, p in parts.items()
            ):
                raise SculptisError("Expected named, closed parts with safe identifiers (max 64 characters).")
            if len({name.lower() for name in parts}) != len(parts):
                raise SculptisError("Part names must be unique ignoring case.")
            if not assembly.is_file() or not image.is_file() or image.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
                raise SculptisError("Sculptis did not write its mesh and PNG preview.")
            stats = inspect_mesh(assembly)
            if stats.triangles != sum(p["tris"] for p in parts.values()):
                raise SculptisError("Scene contains unsupported instances or hidden geometry; use explicit named parts.")
            unknown = set(meta.get("parts", {})) - set(parts)
            if unknown:
                raise SculptisError(f"Metadata names unknown parts: {', '.join(sorted(unknown))}")
            result = {"sculptis": str(binary), "sculptis_version": version, "script": str(script),
                      "mesh": str(out_mesh), "preview": str(preview), "params": params or {},
                      "warnings": report.get("warnings", []), "size_mm": list(stats.size_mm),
                      "polygons": stats.triangles}
            if len(parts) == 1 and not meta:
                placed = stage / "placed.stl"
                offset, size = _place_on_bed_stl(assembly, placed)
                if not inspect_mesh(placed).manifold:
                    raise SculptisError("Exported mesh is not manifold.")
                result.update(part=next(iter(parts)), size_mm=size, recentre_offset_mm=offset,
                              volume_mm3=stats.volume_mm3, non_manifold_edges=0)
                placed.replace(out_mesh)
            else:
                declared = _validate_declared_fits(meta.get("fits"), set(parts))
                records, objects, moves = [], [], []
                for name, part in parts.items():
                    color, rotate, plate, settings = _parse_part_meta(name, meta.get("parts", {}).get(name, {}))
                    raw, placed = stage / f"{name}-raw.stl", stage / f"{name}-placed.stl"
                    _eval(binary, code, script.parent, ["--part", name, "--out", str(raw)], timeout)
                    if inspect_mesh(raw).triangles != part["tris"]:
                        raise SculptisError(f"{name}: exported triangle count disagrees with report.")
                    _, size = _place_on_bed_stl(raw, placed, rotate_deg=rotate)
                    checked = inspect_mesh(placed)
                    if not checked.manifold:
                        raise SculptisError(f"{name}: exported mesh is not manifold.")
                    final_raw = out_mesh.parent / "assembly" / f"{name}.stl"
                    final_placed = out_mesh.parent / "parts" / f"{name}.stl"
                    final_object = out_mesh.parent / "objects" / f"{name}.stl"
                    moves.append((raw, placed, final_raw, final_placed, final_object))
                    records.append(dict(name=name, body_name=name, color=color, rotate=list(rotate), plate=plate,
                                        settings=settings, group=name, non_manifold_edges=0,
                                        assembly_stl=str(final_raw), print_stl=str(final_placed),
                                        print_size_mm=size, volume_mm3=checked.volume_mm3))
                    objects.append(dict(name=name, parts=[name], plate=plate, stl=str(final_object),
                                        size_mm=size, fused="single"))
                # Only pairs with a bounding-box gap <= 2 mm need an actual mesh query.
                pairs = []
                for a, b in combinations(parts, 2):
                    alo, ahi = parts[a]["bbox_min"], parts[a]["bbox_max"]
                    blo, bhi = parts[b]["bbox_min"], parts[b]["bbox_max"]
                    if math.hypot(*(max(alo[i]-bhi[i], blo[i]-ahi[i], 0) for i in range(3))) <= 2:
                        pairs.append((a, b))
                fits = []
                if pairs:
                    checks = [f'print("print3d-fit-{i}", clearance({a},{b}))' for i,(a,b) in enumerate(pairs)]
                    checked = _eval(binary, code + "\n" + "\n".join(checks), script.parent, [], timeout)
                    values = {}
                    for line in checked.get("log", []):
                        match = re.fullmatch(r"print3d-fit-(\d+)\s+([^ ]+)\s*", line)
                        if match:
                            values[int(match.group(1))] = float(match.group(2))
                    for i, (a, b) in enumerate(pairs):
                        gap = values.get(i)
                        if gap is None or not math.isfinite(gap):
                            raise SculptisError(f"No valid clearance for {a} and {b}.")
                        # Negative clearance is a collision flag, not a measured penetration depth.
                        fits.append(dict(a=a, b=b, contact=gap == 0, clearance_mm=gap if gap >= 0 else None,
                                         interference_mm=0.0, interference_detected=gap < 0))
                result.update(parts=records, objects=objects, fits=fits, declared_fits=declared,
                              buried=[], non_manifold_edges=0)
                for raw, placed, dst_raw, dst_placed, dst_object in moves:
                    for dst in (dst_raw, dst_placed, dst_object):
                        dst.parent.mkdir(parents=True, exist_ok=True)
                    raw.replace(dst_raw)
                    placed.replace(dst_placed)
                    shutil.copy2(dst_placed, dst_object)
                assembly.replace(out_mesh)
            image.replace(preview)
            result["mesh_bytes"] = out_mesh.stat().st_size
            return result
    except (DfmError, SolidCraftError, OSError, ValueError, KeyError) as exc:
        raise SculptisError(str(exc)) from exc


def scaffold_sculptis(path: Path, *, prompt: str, size: tuple[float, float, float]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    w, d, h = (round(v, 3) for v in size)
    path.write_text(f"# Sculptis model for: {' '.join(prompt.split())}\n# Millimetres. Replace with the intended part.\npart = box({w}, {d}, {h}, z0=0)\n", encoding="utf-8")
    return path
