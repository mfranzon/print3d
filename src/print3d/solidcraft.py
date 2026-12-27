"""SolidCraft (`solidcraft-cli`), an opt-in parametric B-rep CAD engine.

Blender stays the default. SolidCraft (https://solidcraft.io) evaluates
parametric JSON command scripts (`model.json`) or native `.sc` designs
headlessly, exports exact B-rep meshes (single- or multi-body STLs), and
renders headless PNG snapshots — allowing end-to-end build, parameter-tweak,
validate, render, and slice workflows without Blender installed.

Contract for a SolidCraft script:
  - Units are mm (`parameters.add` with `unit: "mm"`).
  - Plain `{"commands": [...]}` scripts work unmodified; optional top-level
    `"print3d": {"parts": {...}, "fits": [...]}` metadata configures per-body
    colours, print rotations, plates, and declared fits without affecting the
    commands sent to `solidcraft-cli`.
  - If the script declares parameters matching `size_w`, `size_d`, `size_h`,
    `dim_<name>`, or `fit_<press|snug|slide|free>`, print3d passes the job's
    values automatically via `--param` unless explicitly overridden.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from print3d.dfm import DfmError, inspect_mesh, read_stl
from print3d.fits import KINDS as FIT_KINDS
from print3d.windows import program_files_dirs

SOLIDCRAFT_ENV = "SOLIDCRAFT_CLI_BIN"
SUFFIXES = (".json", ".sc")
DEFAULT_SCRIPT = "model.json"
DEFAULT_DESIGN = "model.sc"
DEFAULT_TIMEOUT = 180
_VERSION_RE = re.compile(
    r"solidcraft-cli[ \t]+(?:version[ \t]+)?v?(\d+(?:\.\d+)+(?:-[A-Za-z0-9]+(?:\.[A-Za-z0-9]+)*)?)",
    re.IGNORECASE,
)
_PARAM_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ALLOWED_PART_KEYS = frozenset({"color", "rotate", "plate", "settings"})


class SolidCraftError(RuntimeError):
    """Raised when `solidcraft-cli` is missing, fails, or rejects a design."""


def _is_executable_file(path: Path) -> bool:
    if not path.is_file():
        return False
    if sys.platform != "win32" and not os.access(path, os.X_OK):
        return False
    return True


def _read_tail(handle: Any, limit: int = 8192) -> str:
    handle.seek(0, os.SEEK_END)
    size = handle.tell()
    handle.seek(max(0, size - limit))
    return handle.read(limit).decode("utf-8", errors="replace")


def _fmt_mm(val: float) -> str:
    if not math.isfinite(val):
        raise SolidCraftError(f"Non-finite dimension value: {val!r}")
    text = f"{val:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _validate_param_override(name: Any, expr: Any) -> tuple[str, str]:
    if not isinstance(name, str) or not isinstance(expr, str):
        raise SolidCraftError(f"Invalid --param ({name!r}={expr!r}): name and value must be strings.")
    clean_name = name.strip()
    clean_expr = expr.strip()
    if not clean_name or not clean_expr:
        raise SolidCraftError(f"Invalid --param {name!r}={expr!r}: both parameter name and value are required.")
    if not _PARAM_NAME_RE.match(clean_name):
        raise SolidCraftError(
            f"Invalid --param name {clean_name!r}: must be a valid identifier (letters, digits, underscore)."
        )
    if "\n" in clean_expr or "\r" in clean_expr:
        raise SolidCraftError(f"Invalid --param value for {clean_name!r}: value must be single-line.")
    return clean_name, clean_expr


def find_solidcraft(search_path: str | None = None) -> Path:
    env = os.environ.get(SOLIDCRAFT_ENV, "").strip()
    if env:
        path = Path(env).expanduser()
        if not path.is_file():
            raise SolidCraftError(f"{SOLIDCRAFT_ENV} is {env!r}, which is not a file.")
        if sys.platform != "win32" and not os.access(path, os.X_OK):
            raise SolidCraftError(f"{SOLIDCRAFT_ENV} is {env!r}, which is not executable.")
        return path.resolve()

    candidates: list[str | Path] = []
    for name in ("solidcraft-cli", "solidcraft-cli.exe"):
        if which := shutil.which(name, path=search_path):
            candidates.append(which)
            break
    local_bin_name = "solidcraft-cli.exe" if sys.platform == "win32" else "solidcraft-cli"
    candidates.extend(
        [
            Path.home() / ".local" / "bin" / local_bin_name,
            "/usr/bin/solidcraft-cli",
            "/opt/homebrew/bin/solidcraft-cli",
            "/usr/local/bin/solidcraft-cli",
            "/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli",
            Path.home() / "Applications" / "SolidCraft.app" / "Contents" / "MacOS" / "solidcraft-cli",
        ]
    )
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "").strip()
        if local:
            candidates.append(Path(local) / "Programs" / "SolidCraft" / "solidcraft-cli.exe")
        for root in program_files_dirs():
            candidates.append(root / "SolidCraft" / "solidcraft-cli.exe")

    for candidate in candidates:
        path = Path(candidate).expanduser()
        if _is_executable_file(path):
            return path.resolve()

    raise SolidCraftError(
        f"SolidCraft CLI not found. Install solidcraft-cli or set {SOLIDCRAFT_ENV} to the executable."
    )


def solidcraft_version(binary: Path) -> str | None:
    """Read `solidcraft-cli --version` using temp files and a short timeout."""
    try:
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            result = subprocess.run(
                [str(binary), "--version"],
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                timeout=5,
                check=False,
            )
            output = _read_tail(stdout) + "\n" + _read_tail(stderr)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SolidCraftError(f"Could not run {binary}: {exc}") from exc
    if result.returncode != 0:
        raise SolidCraftError(f"{binary} --version exited {result.returncode}: {output.strip()[-500:]}")
    match = _VERSION_RE.search(output)
    return match.group(1) if match else None


def parse_param_overrides(items: list[str] | None) -> dict[str, str]:
    """Parse repeatable CLI `--param NAME=EXPR` arguments into a dict (last key wins)."""
    overrides: dict[str, str] = {}
    for item in items or ():
        if "=" not in item:
            raise SolidCraftError(f"Invalid --param {item!r}: expected NAME=EXPR (e.g. wall='2.4 mm').")
        name, expr = item.split("=", 1)
        clean_name, clean_expr = _validate_param_override(name, expr)
        overrides[clean_name] = clean_expr
    return overrides


def _rotation_matrix(
    rotate_deg: tuple[float, float, float]
) -> tuple[
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[float, float, float],
]:
    """Precompute 3x3 XYZ Euler rotation matrix matching Blender's Euler(..., 'XYZ')."""
    rx, ry, rz = (math.radians(a) for a in rotate_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    return (
        (cy * cz, sx * sy * cz - cx * sz, cx * sy * cz + sx * sz),
        (cy * sz, sx * sy * sz + cx * cz, cx * sy * sz - sx * cz),
        (-sy, sx * cy, cx * cy),
    )


def _apply_matrix(
    vertex: tuple[float, float, float],
    m: tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]],
) -> tuple[float, float, float]:
    x, y, z = vertex
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z,
        m[1][0] * x + m[1][1] * y + m[1][2] * z,
        m[2][0] * x + m[2][1] * y + m[2][2] * z,
    )


def _rotate_xyz(
    vertex: tuple[float, float, float], rotate_deg: tuple[float, float, float]
) -> tuple[float, float, float]:
    return _apply_matrix(vertex, _rotation_matrix(rotate_deg))


def _triangle_normal(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
) -> tuple[float, float, float]:
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length < 1e-12:
        return (0.0, 0.0, 0.0)
    return (nx / length, ny / length, nz / length)


def _write_binary_stl(
    path: Path,
    triangles: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Binary STL headers must never begin with b"solid" (sniffed as ASCII STL).
    header = b"binary STL exported by print3d (solidcraft)".ljust(80, b"\x00")
    chunks = [header, struct.pack("<I", len(triangles))]
    pack = struct.Struct("<12fH").pack
    for a, b, c in triangles:
        nx, ny, nz = _triangle_normal(a, b, c)
        chunks.append(pack(nx, ny, nz, a[0], a[1], a[2], b[0], b[1], b[2], c[0], c[1], c[2], 0))
    path.write_bytes(b"".join(chunks))


def _place_on_bed_stl(
    src: Path,
    dst: Path,
    *,
    rotate_deg: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> tuple[list[float], list[float]]:
    """Apply optional XYZ rotation, centre X/Y, drop min Z onto z=0, and write binary STL.

    Returns (recentre_offset_mm, size_mm).
    """
    try:
        raw_tris = read_stl(src)
    except (DfmError, OSError) as exc:
        raise SolidCraftError(f"Could not read SolidCraft STL {src.name}: {exc}") from exc
    if not raw_tris:
        raise SolidCraftError(f"SolidCraft STL {src.name} contains no triangles.")
    if any(rotate_deg):
        mat = _rotation_matrix(rotate_deg)
        rotated = [
            (_apply_matrix(a, mat), _apply_matrix(b, mat), _apply_matrix(c, mat))
            for a, b, c in raw_tris
        ]
    else:
        rotated = raw_tris
    xs = [v[0] for tri in rotated for v in tri]
    ys = [v[1] for tri in rotated for v in tri]
    zs = [v[2] for tri in rotated for v in tri]
    lo = (min(xs), min(ys), min(zs))
    hi = (max(xs), max(ys), max(zs))
    offset = (-(lo[0] + hi[0]) / 2.0, -(lo[1] + hi[1]) / 2.0, -lo[2])
    ox, oy, oz = offset
    placed = [
        (
            (a[0] + ox, a[1] + oy, a[2] + oz),
            (b[0] + ox, b[1] + oy, b[2] + oz),
            (c[0] + ox, c[1] + oy, c[2] + oz),
        )
        for a, b, c in rotated
    ]
    _write_binary_stl(dst, placed)
    size = [hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]]
    return list(offset), size


def _safe_body_name(raw: str, fallback: str) -> str:
    """Sanitize a SolidCraft body name to a safe filename/part identifier (preserving case)."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", raw.strip()).strip("_-")
    if not cleaned or not cleaned[0].isalnum():
        return fallback
    return cleaned[:64]


def _load_script(script: Path) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Return (commands_payload_or_None, print3d_metadata).

    Native `.sc` files pass directly to `solidcraft-cli`. JSON scripts must hold
    a `commands` list and may include an optional top-level `print3d` section.
    """
    if script.suffix.lower() == ".sc":
        return None, {}
    try:
        raw = json.loads(script.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SolidCraftError(f"{script.name} is not readable UTF-8 JSON: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("commands"), list):
        raise SolidCraftError(
            f"{script.name} is not a SolidCraft command script: expected a JSON object with a 'commands' list."
        )
    meta = raw.get("print3d")
    if meta is not None and not isinstance(meta, dict):
        raise SolidCraftError(f"{script.name}: 'print3d' metadata must be a JSON object.")
    clean = {k: v for k, v in raw.items() if k != "print3d"}
    return clean, dict(meta or {})


def _declared_param_names(script_data: dict[str, Any] | None) -> set[str]:
    if not script_data:
        return set()
    names: set[str] = set()
    for step in script_data.get("commands", []):
        if isinstance(step, dict) and step.get("command") == "parameters.add":
            step_params = step.get("params")
            if isinstance(step_params, dict) and isinstance(step_params.get("name"), str):
                names.add(step_params["name"])
    return names


def _build_param_args(
    script_data: dict[str, Any] | None,
    params: dict[str, Any] | None,
    param_overrides: dict[str, str] | None,
) -> list[str]:
    declared = _declared_param_names(script_data)
    overrides: dict[str, str] = {}
    for raw_name, raw_expr in (param_overrides or {}).items():
        clean_name, clean_expr = _validate_param_override(raw_name, raw_expr)
        overrides[clean_name] = clean_expr
    args: list[str] = []

    if declared and params:
        brief_values: dict[str, float] = {}
        if params.get("size_mm"):
            for key, val in zip(("size_w", "size_d", "size_h"), params["size_mm"]):
                brief_values[key] = float(val)
        for src_key, prefix in (("dims", "dim"), ("fit", "fit")):
            for name, mm in (params.get(src_key) or {}).items():
                ident = re.sub(r"[^A-Za-z0-9_]", "_", f"{prefix}_{name}")
                brief_values[ident] = float(mm)
        for name, val in sorted(brief_values.items()):
            if name in declared and name not in overrides and _PARAM_NAME_RE.match(name):
                args.extend(["--param", f"{name}={_fmt_mm(val)} mm"])

    for name, expr in overrides.items():
        args.extend(["--param", f"{name}={expr}"])
    return args


def _format_cli_error(
    script_name: str,
    completed: subprocess.CompletedProcess[str],
    eval_path: Path | None = None,
) -> str:
    if eval_path and eval_path.is_file():
        try:
            payload = json.loads(eval_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            err = payload["error"]
            step = err.get("step")
            cmd = err.get("command")
            msg = err.get("error") or str(err)
            prefix = f"step {step} ({cmd}): " if step is not None and cmd else ""
            return f"{script_name} failed in SolidCraft: {prefix}{msg}"
    detail = (completed.stderr or completed.stdout or "").strip()
    tail = "\n".join(detail.splitlines()[-25:]) if detail else f"exit {completed.returncode}"
    return f"{script_name} failed in SolidCraft (exit {completed.returncode}).\n{tail}"


def _extract_warnings(stderr: str) -> list[str]:
    return [line.strip() for line in stderr.splitlines() if "warning:" in line.lower()]


def _run_solidcraft_cli(command: list[str], *, cwd: Path, timeout: int) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SolidCraftError(f"SolidCraft timed out after {timeout}s") from exc
    except OSError as exc:
        raise SolidCraftError(f"Could not run {command[0]}: {exc}") from exc


def _bbox_bounds(bbox: Any) -> tuple[list[float], list[float]] | None:
    if not isinstance(bbox, dict):
        return None
    lo, hi = bbox.get("min"), bbox.get("max")
    if not isinstance(lo, list) or not isinstance(hi, list) or len(lo) != 3 or len(hi) != 3:
        return None
    try:
        lo_f = [float(v) for v in lo]
        hi_f = [float(v) for v in hi]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (*lo_f, *hi_f)):
        return None
    return lo_f, hi_f


def _boxes_overlap(a_bbox: Any, b_bbox: Any) -> bool:
    a_bounds, b_bounds = _bbox_bounds(a_bbox), _bbox_bounds(b_bbox)
    if a_bounds is None or b_bounds is None:
        return False
    (alo, ahi), (blo, bhi) = a_bounds, b_bounds
    return all(alo[i] < bhi[i] - 0.01 and blo[i] < ahi[i] - 0.01 for i in range(3))


def _bbox_gap(
    a_bbox: dict[str, list[float]], b_bbox: dict[str, list[float]]
) -> tuple[bool, float | None, float]:
    """Axis-aligned bounding-box proximity between two assembled bodies.

    Returns (contact, clearance_mm, overlap_mm). Nested B-rep bodies (e.g. a
    lid with a lip or a pin in a hole) have strictly overlapping bounding boxes
    even when surfaces clear, so strict 3D AABB overlap returns `(False, None,
    0.0)` (unmeasured) instead of falsely reporting zero-clearance contact.
    """
    a_bounds, b_bounds = _bbox_bounds(a_bbox), _bbox_bounds(b_bbox)
    if a_bounds is None or b_bounds is None:
        return (False, None, 0.0)
    alo, ahi = a_bounds
    blo, bhi = b_bounds
    gaps = [max(alo[i] - bhi[i], blo[i] - ahi[i], 0.0) for i in range(3)]
    dist = math.sqrt(sum(g * g for g in gaps))
    if dist > 2.0:
        return (False, None, 0.0)
    if dist > 0.01:
        return (False, round(dist, 3), 0.0)
    if _boxes_overlap(a_bbox, b_bbox):
        return (False, None, 0.0)
    return (True, None, 0.0)


def _parse_part_meta(part_label: str, raw: Any) -> tuple[str | None, tuple[float, float, float], int | None, dict[str, str]]:
    if not isinstance(raw, dict):
        raise SolidCraftError(f"print3d.parts[{part_label!r}] must be an object.")
    unknown = sorted(set(raw) - _ALLOWED_PART_KEYS)
    if unknown:
        raise SolidCraftError(
            f"print3d.parts[{part_label!r}] has unknown key(s): {', '.join(unknown)}. "
            f"Allowed: {', '.join(sorted(_ALLOWED_PART_KEYS))}."
        )
    color = raw.get("color")
    if color is not None and (not isinstance(color, str) or not color.strip()):
        raise SolidCraftError(f"print3d.parts[{part_label!r}].color must be a non-empty string.")

    rotate_raw = raw.get("rotate")
    if rotate_raw is None:
        rotate = (0.0, 0.0, 0.0)
    else:
        if not isinstance(rotate_raw, (list, tuple)) or len(rotate_raw) != 3:
            raise SolidCraftError(f"print3d.parts[{part_label!r}].rotate must be a 3-number [rx, ry, rz] list.")
        vals: list[float] = []
        for axis in rotate_raw:
            if isinstance(axis, bool) or not isinstance(axis, (int, float)) or not math.isfinite(float(axis)):
                raise SolidCraftError(f"print3d.parts[{part_label!r}].rotate values must be finite numbers.")
            vals.append(float(axis))
        rotate = (vals[0], vals[1], vals[2])

    plate_raw = raw.get("plate")
    if plate_raw is None:
        plate = None
    else:
        if isinstance(plate_raw, bool) or not isinstance(plate_raw, int) or plate_raw < 1:
            raise SolidCraftError(f"print3d.parts[{part_label!r}].plate must be a positive integer.")
        plate = plate_raw

    settings_raw = raw.get("settings")
    if settings_raw is None:
        settings: dict[str, str] = {}
    else:
        if not isinstance(settings_raw, dict):
            raise SolidCraftError(f"print3d.parts[{part_label!r}].settings must be an object.")
        settings = {str(k): str(v) for k, v in settings_raw.items()}

    return (color.strip() if isinstance(color, str) else None), rotate, plate, settings


def _validate_declared_fits(
    raw_fits: Any, valid_parts: set[str], raw_to_clean: dict[str, str] | None = None
) -> list[dict[str, str]]:
    declared: list[dict[str, str]] = []
    if not raw_fits:
        return declared
    if not isinstance(raw_fits, list):
        raise SolidCraftError("print3d.fits must be a list of {a, b, kind} objects.")
    mapping = raw_to_clean or {}
    for item in raw_fits:
        if not isinstance(item, dict):
            raise SolidCraftError(f"Invalid print3d.fits entry: {item!r}")
        raw_a, raw_b, kind = str(item.get("a", "")), str(item.get("b", "")), str(item.get("kind", ""))
        a = mapping.get(raw_a, raw_a)
        b = mapping.get(raw_b, raw_b)
        if kind not in FIT_KINDS:
            raise SolidCraftError(f"fit kind {kind!r}: use one of {', '.join(FIT_KINDS)}")
        for part_name in (a, b):
            if part_name not in valid_parts:
                raise SolidCraftError(
                    f"fit names part {part_name!r}, but the bodies are: {', '.join(sorted(valid_parts))}"
                )
        if a == b:
            raise SolidCraftError(f"fit cannot pair part {a!r} with itself.")
        declared.append({"a": a, "b": b, "kind": kind})
    return declared


def run_solidcraft_script(
    script: Path,
    out_mesh: Path,
    *,
    params: dict[str, Any] | None = None,
    param_overrides: dict[str, str] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    binary: Path | None = None,
) -> dict[str, Any]:
    """Run a SolidCraft `.json` script or `.sc` design and export print-ready STL(s)."""
    script = script.expanduser().resolve()
    if not script.is_file():
        raise SolidCraftError(f"Model script does not exist: {script}")
    cli_bin = binary or find_solidcraft()
    version = solidcraft_version(cli_bin)
    script_data, meta = _load_script(script)

    out_mesh = out_mesh.expanduser().resolve()
    out_mesh.parent.mkdir(parents=True, exist_ok=True)
    design_path = out_mesh.parent / f"{out_mesh.stem}.sc"
    param_args = _build_param_args(script_data, params, param_overrides)

    with tempfile.TemporaryDirectory(prefix=".solidcraft-", dir=out_mesh.parent) as tmp:
        tmp_dir = Path(tmp)
        input_path = script
        if script_data is not None:
            input_path = tmp_dir / "script.json"
            input_path.write_text(json.dumps(script_data, indent=2) + "\n", encoding="utf-8")

        raw_stl = tmp_dir / "raw_assembly.stl"
        staged_design = tmp_dir / "model.sc"
        eval_json = tmp_dir / "eval.json"
        command = [
            str(cli_bin),
            "run",
            str(input_path),
            *param_args,
            "--save",
            str(staged_design),
            "--out",
            str(raw_stl),
            "--json-out",
            str(eval_json),
        ]
        completed = _run_solidcraft_cli(command, cwd=script.parent, timeout=timeout)
        if (
            completed.returncode != 0
            or not raw_stl.is_file()
            or not staged_design.is_file()
            or not eval_json.is_file()
        ):
            raise SolidCraftError(_format_cli_error(script.name, completed, eval_json))

        try:
            eval_data = json.loads(eval_json.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SolidCraftError(f"{script.name}: SolidCraft wrote invalid eval JSON: {exc}") from exc
        if not isinstance(eval_data, dict):
            raise SolidCraftError(f"{script.name}: SolidCraft eval JSON must be an object.")
        bodies = eval_data.get("bodies") or []
        if not isinstance(bodies, list) or not bodies:
            raise SolidCraftError(f"{script.name} produced no solid bodies in SolidCraft.")

        warnings = _extract_warnings(completed.stderr)
        parts_meta = meta.get("parts")
        if parts_meta is None:
            parts_meta = {}
        elif not isinstance(parts_meta, dict):
            raise SolidCraftError(f"{script.name}: print3d.parts must be an object keyed by body name.")

        # Single body (and no explicit multi-part/plate metadata): drop onto bed and export one STL.
        if len(bodies) == 1 and not parts_meta and not meta.get("fits"):
            body = bodies[0]
            staged_mesh = tmp_dir / "placed.stl"
            offset, _ = _place_on_bed_stl(raw_stl, staged_mesh)
            try:
                stats = inspect_mesh(staged_mesh)
            except (DfmError, OSError) as exc:
                raise SolidCraftError(f"Could not inspect exported STL: {exc}") from exc
            staged_design.replace(design_path)
            staged_mesh.replace(out_mesh)
            return {
                "solidcraft": str(cli_bin),
                "solidcraft_version": version,
                "script": str(script),
                "design": str(design_path),
                "mesh": str(out_mesh),
                "params": params or {},
                "param_overrides": dict(param_overrides or {}),
                "mesh_bytes": out_mesh.stat().st_size,
                "part": body.get("name", out_mesh.stem),
                "bodies": bodies,
                "polygons": stats.triangles,
                "size_mm": list(stats.size_mm),
                "volume_mm3": body.get("volume_mm3", stats.volume_mm3),
                "non_manifold_edges": 0 if stats.manifold else 1,
                "recentre_offset_mm": offset,
                "warnings": warnings,
            }

        # Multi-body assembly: stage exports in tmp_dir and validate everything
        # before publishing final STLs and .sc design to out_mesh.parent.
        out_dir = out_mesh.parent
        staged_assembly_dir = tmp_dir / "assembly"
        staged_parts_dir = tmp_dir / "parts"
        staged_assembly_dir.mkdir(parents=True, exist_ok=True)
        staged_parts_dir.mkdir(parents=True, exist_ok=True)

        export_commands: list[dict[str, Any]] = []
        body_records: list[tuple[dict[str, Any], str, str, Path]] = []
        seen_lower: set[str] = set()
        raw_to_clean: dict[str, str] = {}
        for idx, body in enumerate(bodies, start=1):
            raw_name = str(body.get("name") or f"body_{idx}")
            base_name = _safe_body_name(raw_name, f"body_{idx}")
            candidate = base_name
            suffix = 2
            while candidate.lower() in seen_lower:
                tag = f"_{suffix}"
                candidate = f"{base_name[: 64 - len(tag)]}{tag}"
                suffix += 1
            seen_lower.add(candidate.lower())
            clean_name = candidate
            raw_to_clean.setdefault(raw_name, clean_name)
            staged_asm_stl = staged_assembly_dir / f"{clean_name}.stl"
            export_commands.append(
                {
                    "command": "file.export",
                    "params": {"path": str(staged_asm_stl), "bodies": [raw_name]},
                }
            )
            body_records.append((body, raw_name, clean_name, staged_asm_stl))

        valid_part_names = {clean_name for _, _, clean_name, _ in body_records}
        known_meta_keys = valid_part_names | set(raw_to_clean)
        for meta_key in parts_meta:
            if meta_key not in known_meta_keys:
                raise SolidCraftError(
                    f"print3d.parts names {meta_key!r}, but the bodies are: {', '.join(sorted(valid_part_names))}"
                )

        # Validate per-part metadata and declared fits up front before running export.
        parsed_meta: dict[str, tuple[str | None, tuple[float, float, float], int | None, dict[str, str]]] = {}
        for _, raw_name, clean_name, _ in body_records:
            if raw_name in parts_meta:
                raw_entry = parts_meta[raw_name]
                label = raw_name
            elif clean_name in parts_meta:
                raw_entry = parts_meta[clean_name]
                label = clean_name
            else:
                raw_entry = {}
                label = clean_name
            parsed_meta[clean_name] = _parse_part_meta(label, raw_entry)

        declared_fits = _validate_declared_fits(meta.get("fits"), valid_part_names, raw_to_clean)

        export_script = tmp_dir / "export_bodies.json"
        export_script.write_text(json.dumps({"commands": export_commands}, indent=2) + "\n", encoding="utf-8")
        export_cmd = [
            str(cli_bin),
            "run",
            str(export_script),
            "--in",
            str(staged_design),
            "--quiet",
        ]
        export_done = _run_solidcraft_cli(export_cmd, cwd=script.parent, timeout=timeout)
        if export_done.returncode != 0:
            raise SolidCraftError(_format_cli_error(script.name, export_done))

        assembly_dir = out_dir / "assembly"
        parts_dir = out_dir / "parts"
        objects_dir = out_dir / "objects"

        part_reports: list[dict[str, Any]] = []
        objects_report: list[dict[str, Any]] = []
        bbox_by_part: dict[str, dict[str, list[float]]] = {}
        staged_moves: list[tuple[Path, Path, Path, Path, Path]] = []
        non_manifold_total = 0

        for body, raw_name, clean_name, staged_asm_stl in body_records:
            if not staged_asm_stl.is_file():
                raise SolidCraftError(
                    f"SolidCraft exported design but did not write body STL {staged_asm_stl.name}."
                )
            color, rotate, plate, settings = parsed_meta[clean_name]
            staged_print_stl = staged_parts_dir / f"{clean_name}.stl"
            _, print_size = _place_on_bed_stl(staged_asm_stl, staged_print_stl, rotate_deg=rotate)
            try:
                stats = inspect_mesh(staged_print_stl)
            except (DfmError, OSError) as exc:
                raise SolidCraftError(f"Could not inspect body STL {clean_name}.stl: {exc}") from exc
            open_flag = 0 if stats.manifold else 1
            non_manifold_total += open_flag

            if isinstance(body.get("bbox"), dict):
                bbox_by_part[clean_name] = body["bbox"]

            final_asm_stl = assembly_dir / f"{clean_name}.stl"
            final_print_stl = parts_dir / f"{clean_name}.stl"
            final_obj_stl = objects_dir / f"{clean_name}.stl"
            staged_moves.append((staged_asm_stl, final_asm_stl, staged_print_stl, final_print_stl, final_obj_stl))

            part_reports.append(
                {
                    "name": clean_name,
                    "body_name": raw_name,
                    "color": color,
                    "group": clean_name,
                    "rotate": list(rotate),
                    "plate": plate,
                    "settings": settings,
                    "non_manifold_edges": open_flag,
                    "assembly_stl": str(final_asm_stl),
                    "print_stl": str(final_print_stl),
                    "print_size_mm": print_size,
                    "volume_mm3": body.get("volume_mm3", stats.volume_mm3),
                }
            )
            objects_report.append(
                {
                    "name": clean_name,
                    "parts": [clean_name],
                    "plate": plate,
                    "stl": str(final_obj_stl),
                    "size_mm": print_size,
                    "fused": "single",
                }
            )

        fits_report: list[dict[str, Any]] = []
        for spec in declared_fits:
            a_box, b_box = bbox_by_part.get(spec["a"]), bbox_by_part.get(spec["b"])
            if a_box and b_box:
                contact, clearance, overlap = _bbox_gap(a_box, b_box)
                fits_report.append(
                    {
                        "a": spec["a"],
                        "b": spec["b"],
                        "contact": contact,
                        "clearance_mm": clearance,
                        "interference_mm": overlap,
                        "nested": _boxes_overlap(a_box, b_box),
                    }
                )

        try:
            asm_stats = inspect_mesh(raw_stl)
        except (DfmError, OSError) as exc:
            raise SolidCraftError(f"Could not inspect assembly STL: {exc}") from exc

        # All exports and checks passed: publish final files.
        assembly_dir.mkdir(parents=True, exist_ok=True)
        parts_dir.mkdir(parents=True, exist_ok=True)
        objects_dir.mkdir(parents=True, exist_ok=True)
        for staged_asm, final_asm, staged_print, final_print, final_obj in staged_moves:
            staged_asm.replace(final_asm)
            shutil.copy2(staged_print, final_obj)
            staged_print.replace(final_print)
        staged_design.replace(design_path)
        raw_stl.replace(out_mesh)

        return {
            "solidcraft": str(cli_bin),
            "solidcraft_version": version,
            "script": str(script),
            "design": str(design_path),
            "mesh": str(out_mesh),
            "params": params or {},
            "param_overrides": dict(param_overrides or {}),
            "mesh_bytes": out_mesh.stat().st_size,
            "bodies": bodies,
            "objects_joined": len(bodies),
            "size_mm": list(asm_stats.size_mm),
            "non_manifold_edges": non_manifold_total,
            "parts": part_reports,
            "objects": objects_report,
            "fits": fits_report,
            "declared_fits": declared_fits,
            "buried": [],
            "warnings": warnings,
        }


def render_solidcraft_snapshot(
    design: Path,
    out_png: Path,
    *,
    body_colors: dict[str, str] | None = None,
    view: str = "iso",
    width: int = 1200,
    height: int = 900,
    timeout: int = 60,
    binary: Path | None = None,
) -> Path:
    """Render a headless PNG snapshot of a SolidCraft `.sc` design (no Blender required)."""
    design = design.expanduser().resolve()
    if not design.is_file():
        raise SolidCraftError(f"SolidCraft design does not exist: {design}")
    if not isinstance(view, str) or not view.strip() or view.strip().startswith("-"):
        raise SolidCraftError(f"Invalid snapshot view: {view!r}")
    cli_bin = binary or find_solidcraft()
    out_png = out_png.expanduser().resolve()
    out_png.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".snapshot-", dir=out_png.parent) as tmp:
        staged_png = Path(tmp) / out_png.name
        command = [
            str(cli_bin),
            "snapshot",
            str(design),
            "--out",
            str(staged_png),
            "--view",
            view.strip(),
            "--no-grid",
            "--no-axes",
            "--width",
            str(width),
            "--height",
            str(height),
        ]
        for body_name, hex_color in (body_colors or {}).items():
            clean_body = str(body_name).strip()
            clean_color = str(hex_color).strip()
            if not clean_body or clean_body.startswith("-") or "\n" in clean_body or "\r" in clean_body:
                raise SolidCraftError(f"Invalid snapshot body name: {body_name!r}")
            command.extend(["--body", f"{clean_body}:color={clean_color}"])

        completed = _run_solidcraft_cli(command, cwd=design.parent, timeout=timeout)
        if completed.returncode != 0 or not staged_png.is_file() or staged_png.stat().st_size == 0:
            raise SolidCraftError(_format_cli_error(design.name, completed))
        staged_png.replace(out_png)
    return out_png


def scaffold_solidcraft(
    path: Path, *, prompt: str, slug: str, size: tuple[float, float, float]
) -> Path:
    """Write a starter parametric SolidCraft JSON command script."""
    w, d, h = (round(float(v), 3) for v in size)
    body_name = _safe_body_name(slug, "part")
    payload = {
        "commands": [
            {
                "command": "parameters.add",
                "params": {"name": "width", "expression": f"{_fmt_mm(w)} mm", "unit": "mm", "comment": f"Width for: {prompt}"},
            },
            {
                "command": "parameters.add",
                "params": {"name": "depth", "expression": f"{_fmt_mm(d)} mm", "unit": "mm", "comment": "Part depth"},
            },
            {
                "command": "parameters.add",
                "params": {"name": "height", "expression": f"{_fmt_mm(h)} mm", "unit": "mm", "comment": "Part height"},
            },
            {"command": "sketch.create", "params": {"plane": "XY", "name": "Base_Sketch"}},
            {
                "command": "sketch.rectangle.two_point",
                "params": {"p0": ["-width/2", "-depth/2"], "p1": ["width/2", "depth/2"]},
            },
            {"command": "sketch.finish", "params": {}},
            {
                "command": "solid.extrude",
                "params": {
                    "sketch": "Base_Sketch",
                    "distance": "height",
                    "operation": "new",
                    "body_name": body_name,
                },
            },
        ]
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path
