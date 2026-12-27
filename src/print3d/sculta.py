"""Sculta, an opt-in modelling engine for single parts.

Blender stays the default. Sculta (https://github.com/wrong-nebula/sculta) is
one small binary that evaluates a declarative script, `model.sculta`, in
milliseconds. It runs as a separate program and is never bundled.

Contract for a script:
  - Units are mm; print3d declares them, and the brief's values, ahead of it.
  - It leaves exactly one part. Helpers start with `_` so they stay local.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from print3d.dfm import inspect_mesh, read_stl
from print3d.printability import Advice

SCULTA_ENV = "SCULTA_BIN"
# Its geometry changes between releases, so only the version print3d was checked against runs.
SCULTA_VERSION = "0.5.1"
SUFFIX = ".sculta"
DEFAULT_TIMEOUT = 120
RELEASE = f"https://github.com/wrong-nebula/sculta/releases/tag/v{SCULTA_VERSION}"


class ScultaError(RuntimeError):
    """Raised when Sculta is missing, is another version, or rejects a script."""


def find_sculta() -> Path:
    env = os.environ.get(SCULTA_ENV, "").strip()
    if env:
        path = Path(env).expanduser()
        if not path.is_file():
            raise ScultaError(f"{SCULTA_ENV} is {env!r}, which is not a file.")
        return path.resolve()
    # Where Sculta's own installers put it, which is not always on an agent's PATH.
    candidates = [shutil.which("sculta"), Path.home() / ".local" / "bin" / "sculta"]
    if local := os.environ.get("LOCALAPPDATA", "").strip():
        candidates.append(Path(local) / "sculta" / "bin" / "sculta.exe")
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate).resolve()
    raise ScultaError(f"Sculta not found. Install {SCULTA_VERSION} from {RELEASE} or set {SCULTA_ENV} to the executable.")


def sculta_version(binary: Path) -> str | None:
    try:
        done = subprocess.run([str(binary), "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ScultaError(f"Could not run {binary}: {exc}") from exc
    match = re.search(r"sculta\s+v?(\d+(?:\.\d+)+\S*)", done.stdout)
    return match.group(1) if match else None


def require_version(binary: Path) -> str:
    version = sculta_version(binary)
    if version != SCULTA_VERSION:
        raise ScultaError(
            f"{binary} is Sculta {version or 'of an unknown version'}; print3d needs exactly {SCULTA_VERSION}. "
            f"Get it from {RELEASE}, and point {SCULTA_ENV} at it to keep both."
        )
    return version


def preamble(params: dict[str, Any]) -> str:
    """The brief, the measured dimensions and the fits, as Sculta variables."""
    values: dict[str, Any] = {}
    if params.get("text"):
        values["text_value"] = str(params["text"])
    if params.get("size_mm"):
        values.update(zip(("size_w", "size_d", "size_h"), params["size_mm"]))
    sources: dict[str, str] = {}
    for key, prefix in (("dims", "dim"), ("fit", "fit")):
        for name, mm in (params.get(key) or {}).items():
            variable = re.sub(r"[^A-Za-z0-9_]", "_", f"{prefix}_{name}")
            if variable in sources:
                raise ScultaError(f"Dimensions {sources[variable]!r} and {name!r} are both {variable} in Sculta: rename one.")
            sources[variable] = name
            values[variable] = float(mm)
    lines = ['units("mm")']
    lines += [f"{name} = {_quoted(value) if isinstance(value, str) else value}" for name, value in values.items()]
    return "\n".join(lines) + "\n"


def _quoted(text: str) -> str:
    """Sculta strings are raw, in either quote: there is no escape for one that holds both."""
    text = " ".join(text.split())
    for quote in ('"', "'"):
        if quote not in text:
            return f"{quote}{text}{quote}"
    raise ScultaError(f"The text {text!r} has both kinds of quote, which a Sculta script cannot hold.")


def run_sculta_script(
    script: Path, out_mesh: Path, *, params: dict[str, Any] | None = None, timeout: int = DEFAULT_TIMEOUT
) -> dict[str, Any]:
    """Evaluate a Sculta script and export its one part, centred on the bed, as an STL."""
    script = script.expanduser().resolve()
    if not script.is_file():
        raise ScultaError(f"Model script does not exist: {script}")
    binary = find_sculta()
    version = require_version(binary)
    out_mesh = out_mesh.expanduser().resolve()
    out_mesh.parent.mkdir(parents=True, exist_ok=True)
    head = preamble(params or {})

    with tempfile.TemporaryDirectory(prefix=".sculta-", dir=out_mesh.parent) as tmp:
        raw, placed = Path(tmp) / "raw.stl", Path(tmp) / "placed.stl"
        # load() resolves against the working directory, and may read nothing outside it.
        command = [str(binary), "eval", "--strict", "--json", "--fs-root", str(script.parent), "--out", str(raw), "-"]
        try:
            done = subprocess.run(
                command, input=head + script.read_text(encoding="utf-8"), cwd=script.parent, capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ScultaError(f"Sculta timed out after {timeout}s on {script.name}") from exc
        except OSError as exc:
            raise ScultaError(f"Could not run {binary}: {exc}") from exc
        result = _result(done.stdout)
        if done.returncode != 0 or not result.get("ok") or not raw.is_file():
            detail = result.get("error") or done.stderr.strip()[-2000:] or f"exit {done.returncode}"
            raise ScultaError(f"{script.name} failed in Sculta: {_script_lines(detail, head)}")
        name, part = _single_part(result, script)
        offset = _place_on_bed(raw, placed)
        stats = inspect_mesh(placed)
        placed.replace(out_mesh)

    return {
        "sculta": str(binary),
        "sculta_version": version,
        "script": str(script),
        "mesh": str(out_mesh),
        "params": params or {},
        "mesh_bytes": out_mesh.stat().st_size,
        "part": name,
        "vertices": part["verts"],
        "polygons": stats.triangles,
        "size_mm": list(stats.size_mm),
        "volume_mm3": stats.volume_mm3,
        "non_manifold_edges": part["non_manifold_edges"] + part["boundary_edges"],
        "recentre_offset_mm": offset,
        "warnings": [_script_lines(text, head) for text in result.get("warnings", [])],
    }


def size_advice(size_mm: list[float]) -> Advice:
    """On every run: the brief's size is too loose a guess to tell a wrong part from a right one."""
    size = " x ".join(f"{v:.2f}" for v in size_mm)
    return Advice(
        "sculta_size", "warn",
        f"Sculta made a part of {size} mm. Sculta {SCULTA_VERSION} can return a wrong size without an error, "
        "and print3d cannot detect it.",
        "Compare that size with the one you meant. If it is off and the script is right, model the part in Blender. "
        "This note stays on every Sculta run.",
    )


def _result(stdout: str) -> dict[str, Any]:
    # Notes can precede the JSON, which is the last line.
    for line in reversed(stdout.strip().splitlines()):
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return {}


def _script_lines(message: str, head: str) -> str:
    """Sculta counts the lines print3d put ahead of the script; the author does not see them."""
    extra = head.count("\n")
    return re.sub(r"\bline (\d+)", lambda m: f"line {max(1, int(m.group(1)) - extra)}", message)


def _single_part(result: dict[str, Any], script: Path) -> tuple[str, dict[str, Any]]:
    parts = result.get("parts") or {}
    # Sculta exports only the last object; inst() copies show up in this warning, not in `parts`.
    omitted = any(re.match(r"scene has \d+ objects", text) for text in result.get("warnings", []))
    if len(parts) != 1 or omitted:
        raise ScultaError(
            f"{script.name} leaves several objects ({', '.join(parts)}), and the Sculta engine makes one part. "
            "Start helper names with _, join pieces with add(), use at=[...] instead of inst(), "
            "or model in Blender for several parts."
        )
    return next(iter(parts.items()))


def _place_on_bed(source: Path, target: Path) -> list[float]:
    """Centre on x/y and sit on z=0, as the Blender harness does."""
    triangles = read_stl(source)
    axes = [[vertex[i] for triangle in triangles for vertex in triangle] for i in range(3)]
    offset = [-(min(axes[0]) + max(axes[0])) / 2, -(min(axes[1]) + max(axes[1])) / 2, -min(axes[2])]
    with target.open("wb") as handle:
        handle.write(b"print3d sculta".ljust(80, b"\0") + struct.pack("<I", len(triangles)))
        for triangle in triangles:
            # A zero normal: readers derive it from the winding.
            corners = [vertex[i] + offset[i] for vertex in triangle for i in range(3)]
            handle.write(struct.pack("<12fH", 0.0, 0.0, 0.0, *corners, 0))
    return offset


SCAFFOLD = """# Sculta model for: {prompt}
# Units are mm. print3d declares, when the job has them: size_w, size_d, size_h,
# text_value, dim_<name> and fit_<kind>. Leave one part; start helpers with _.

# TODO: replace this with the real part.
part = box({width}, {depth}, {height})
"""


def scaffold_sculta(path: Path, *, prompt: str, size: tuple[float, float, float]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    width, depth, height = (round(v, 3) for v in size)
    path.write_text(
        SCAFFOLD.format(prompt=" ".join(prompt.split()), width=width, depth=depth, height=height), encoding="utf-8"
    )
    return path
