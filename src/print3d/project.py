"""Inspect a sliced Bambu/Elegoo .gcode.3mf or PrusaSlicer .gcode file."""

from __future__ import annotations

import base64
import hashlib
import re
import zipfile
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

PLATE_GCODE_RE = re.compile(r"^Metadata/plate_(\d+)\.gcode$")
TIME_RE = re.compile(r"total estimated time:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
ORCA_TIME_RE = re.compile(
    r"estimated printing time \((?:normal|quiet) mode\)\s*=\s*(.+)$", re.IGNORECASE | re.MULTILINE
)
SILENT_TIME_RE = re.compile(
    r"estimated printing time \(silent mode\)\s*=\s*(.+)$", re.IGNORECASE | re.MULTILINE
)
TOTAL_FILAMENT_G_RE = re.compile(
    r"total filament (?:weight|used) \[g\]\s*[:=]\s*([0-9.]+)", re.IGNORECASE
)
FILAMENT_G_RE = re.compile(
    r"(?<!total )filament used \[g\]\s*[:=]\s*([0-9., ]+)", re.IGNORECASE
)
FILAMENT_M_RE = re.compile(
    r"total filament length \[mm\]\s*[:=]\s*([0-9., ]+)|filament used \[mm\]\s*[:=]\s*([0-9., ]+)",
    re.IGNORECASE,
)
LAYER_RE = re.compile(
    r"total layer number:\s*(\d+)|total layers count\s*[:=]\s*(\d+)", re.IGNORECASE
)
THUMBNAIL_BEGIN_RE = re.compile(r"^;\s*thumbnail begin\s+(\d+)x(\d+)\s+(\d+)\s*$", re.IGNORECASE)
THUMBNAIL_END_RE = re.compile(r"^;\s*thumbnail end\s*$", re.IGNORECASE)
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
BGCODE_MAGIC = b"GCDE"

CONFIG_BEGIN_MARKERS = (
    "CONFIG_BLOCK_START",
    "prusaslicer_json_config = begin",
    "prusaslicer_config = begin",
)
CONFIG_END_MARKERS = (
    "CONFIG_BLOCK_END",
    "prusaslicer_json_config = end",
    "prusaslicer_config = end",
)


class ProjectError(RuntimeError):
    """Raised when a file is not a sliced slicer project or G-code."""


@dataclass(frozen=True)
class PlateInfo:
    index: int
    gcode_path: str
    gcode_bytes: int
    md5_ok: bool | None
    png_path: str | None
    estimated_time: str | None
    filament_g: float | None
    filament_mm: str | None
    layer_count: int | None


def _md5_bytes(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def _sum_floats(raw: str) -> float | None:
    values = [float(token) for token in re.findall(r"\d+(?:\.\d+)?", raw)]
    return round(sum(values), 4) if values else None


def _parse_gcode_stats(gcode: str) -> dict[str, Any]:
    time = None
    silent_time = None
    total_filament_g = None
    filament_g = None
    filament_mm = None
    layers = None
    layer_changes = 0
    in_block = False

    for raw in gcode.splitlines():
        stripped = raw.strip()
        if not stripped or not stripped.startswith(";"):
            continue
        if any(marker in stripped for marker in CONFIG_BEGIN_MARKERS):
            in_block = True
            continue
        if any(marker in stripped for marker in CONFIG_END_MARKERS):
            in_block = False
            continue
        if in_block:
            continue
        if stripped == ";LAYER_CHANGE":
            layer_changes += 1
            continue
        if time is None:
            match = TIME_RE.search(stripped) or ORCA_TIME_RE.search(stripped)
            if match:
                time = match.group(1).strip().rstrip(";")
        if silent_time is None:
            match = SILENT_TIME_RE.search(stripped)
            if match:
                silent_time = match.group(1).strip().rstrip(";")
        if total_filament_g is None:
            match = TOTAL_FILAMENT_G_RE.search(stripped)
            if match:
                total_filament_g = float(match.group(1))
        if filament_g is None:
            match = FILAMENT_G_RE.search(stripped)
            if match:
                filament_g = _sum_floats(match.group(1))
        if filament_mm is None:
            match = FILAMENT_M_RE.search(stripped)
            if match:
                filament_mm = (match.group(1) or match.group(2) or "").strip()
        if layers is None:
            match = LAYER_RE.search(stripped)
            if match:
                layers = int(match.group(1) or match.group(2))

    return {
        "estimated_time": time or silent_time,
        "filament_g": total_filament_g if total_filament_g is not None else filament_g,
        "filament_mm": filament_mm or None,
        "layer_count": layers if layers is not None else (layer_changes or None),
    }


def _extract_gcode_thumbnail(gcode: str) -> bytes | None:
    """Decode the largest embedded PrusaSlicer PNG thumbnail, if any."""
    best_area = -1
    best_png: bytes | None = None
    current_area = 0
    chunks: list[str] | None = None
    for raw in gcode.splitlines():
        stripped = raw.strip()
        if chunks is None:
            match = THUMBNAIL_BEGIN_RE.match(stripped)
            if match:
                current_area = int(match.group(1)) * int(match.group(2))
                chunks = []
            continue
        if THUMBNAIL_END_RE.match(stripped):
            try:
                decoded = base64.b64decode("".join(chunks), validate=False)
            except ValueError:
                decoded = b""
            if decoded.startswith(PNG_MAGIC) and current_area > best_area:
                best_area = current_area
                best_png = decoded
            chunks = None
            continue
        if stripped.startswith(";"):
            chunks.append(stripped[1:].strip())
        elif stripped:
            # An unclosed thumbnail header ends at the first non-comment line.
            chunks = None
    return best_png


def _parse_slice_info(slice_info: str | None) -> dict[str, Any]:
    if not slice_info:
        return {}
    try:
        root = ET.fromstring(slice_info)
    except ET.ParseError:
        return {}
    meta: dict[str, str] = {}
    for item in root.findall(".//metadata"):
        key = item.attrib.get("key")
        value = item.attrib.get("value")
        if key and value is not None:
            meta[key] = value
    filaments = []
    for filament in root.findall(".//filament"):
        filaments.append(dict(filament.attrib))
    plates = []
    for plate in root.findall("plate"):
        plate_meta = {
            item.attrib["key"]: item.attrib.get("value")
            for item in plate.findall("metadata")
            if "key" in item.attrib
        }
        plates.append(
            {
                "index": int(plate_meta.get("index") or len(plates) + 1),
                "weight_g": float(plate_meta["weight"]) if plate_meta.get("weight") else None,
                "filaments": [dict(f.attrib) for f in plate.findall("filament")],
            }
        )
    return {"metadata": meta, "filaments": filaments, "plates": plates}


def _plate_weight_g(parsed_info: dict[str, Any], plate: int) -> float | None:
    """The weight of this plate only; missing weights remain unknown."""
    for plate_info in parsed_info.get("plates", []):
        if plate_info.get("index") == plate:
            return plate_info.get("weight_g")
    return None


def _require_project_suffix(resolved: Path) -> str:
    suffix = resolved.suffix.lower()
    if suffix == ".bgcode":
        raise ProjectError(
            f"{resolved} is binary G-code (.bgcode); export plain-text G-code (binary_gcode = 0) for print3d."
        )
    if suffix not in (".3mf", ".gcode"):
        raise ProjectError(f"Not a .3mf or .gcode file: {resolved}")
    return suffix


def inspect_project(path: Path) -> dict[str, Any]:
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise ProjectError(f"Project does not exist: {resolved}")
    suffix = _require_project_suffix(resolved)
    if suffix == ".gcode":
        gcode_bytes, gcode_text = _plate_gcode(resolved, 1)
        if not gcode_bytes.strip():
            raise ProjectError(f"{resolved} is empty.")
        stats = _parse_gcode_stats(gcode_text)
        has_thumb = _extract_gcode_thumbnail(gcode_text) is not None
        plate = PlateInfo(
            index=1,
            gcode_path=resolved.name,
            gcode_bytes=len(gcode_bytes),
            md5_ok=None,
            png_path="embedded:thumbnail" if has_thumb else None,
            estimated_time=stats["estimated_time"],
            filament_g=stats["filament_g"],
            filament_mm=stats["filament_mm"],
            layer_count=stats["layer_count"],
        )
        return {
            "path": str(resolved),
            "size_bytes": resolved.stat().st_size,
            "entries": [resolved.name],
            "plates": [asdict(plate)],
            "slice_info": None,
            "slice_info_parsed": {},
            "sliced": True,
        }
    if suffix != ".3mf":
        raise ProjectError(f"Not a .3mf or .gcode file: {resolved}")
    plates: list[PlateInfo] = []
    names: list[str] = []
    slice_info = None
    with zipfile.ZipFile(resolved) as archive:
        names = archive.namelist()
        gcodes = sorted(
            (int(match.group(1)), member)
            for member in names
            if (match := PLATE_GCODE_RE.match(member))
        )
        if not gcodes:
            raise ProjectError(
                f"{resolved} has no Metadata/plate_N.gcode. Re-slice; this is not a print job."
            )
        if "Metadata/slice_info.config" in names:
            slice_info = archive.read("Metadata/slice_info.config").decode("utf-8", "replace")
        parsed_info = _parse_slice_info(slice_info)
        for index, member in gcodes:
            gcode_bytes, gcode_text = _plate_gcode(resolved, index)
            md5_name = f"Metadata/plate_{index}.gcode.md5"
            md5_ok: bool | None = None
            if md5_name in names:
                expected = archive.read(md5_name).decode("ascii", "replace").strip()
                md5_ok = expected.lower() == _md5_bytes(gcode_bytes).lower()
            png_name = f"Metadata/plate_{index}.png"
            stats = _parse_gcode_stats(gcode_text)
            if stats["filament_g"] is None:
                stats["filament_g"] = _plate_weight_g(parsed_info, index)
            plates.append(
                PlateInfo(
                    index=index,
                    gcode_path=member,
                    gcode_bytes=len(gcode_bytes),
                    md5_ok=md5_ok,
                    png_path=png_name if png_name in names else None,
                    estimated_time=stats["estimated_time"],
                    filament_g=stats["filament_g"],
                    filament_mm=stats["filament_mm"],
                    layer_count=stats["layer_count"],
                )
            )
    return {
        "path": str(resolved),
        "size_bytes": resolved.stat().st_size,
        "entries": names,
        "plates": [asdict(plate) for plate in plates],
        "slice_info": slice_info,
        "slice_info_parsed": parsed_info,
        "sliced": True,
    }


def extract_plate_png(path: Path, dest: Path, plate: int = 1) -> Path | None:
    resolved = path.expanduser().resolve()
    suffix = _require_project_suffix(resolved)
    if suffix == ".gcode":
        if plate != 1:
            return None
        _, gcode_text = _plate_gcode(resolved, 1)
        png = _extract_gcode_thumbnail(gcode_text)
        if png is None:
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(png)
        return dest
    member = f"Metadata/plate_{plate}.png"
    with zipfile.ZipFile(resolved) as archive:
        if member not in archive.namelist():
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(archive.read(member))
        return dest


def read_plate_gcode(path: Path, plate: int = 1) -> str:
    """The raw gcode for one plate of a sliced project."""
    return _plate_gcode(path, plate)[1]


def _plate_gcode(path: Path, plate: int) -> tuple[bytes, str]:
    """The plate's gcode as (bytes, text), re-read whenever the file changes."""
    resolved = path.expanduser().resolve()
    _require_project_suffix(resolved)
    st = resolved.stat()
    return _cached_plate_gcode(str(resolved), plate, st.st_mtime_ns, st.st_size)


@lru_cache(maxsize=2)
def _cached_plate_gcode(path_str: str, plate: int, _mtime_ns: int, _size: int) -> tuple[bytes, str]:
    """The plate's gcode as (bytes, text), memoized per file state.

    The pipeline inspects the same sliced project several times (inspection,
    per-plate analysis, hand-off); decompressing multi-megabyte gcode per call
    dominated small-job runtimes. The file's mtime and size are part of the
    key, so a re-sliced or repaired project is re-read.
    """
    resolved = Path(path_str)
    suffix = _require_project_suffix(resolved)
    if suffix == ".gcode":
        if plate != 1:
            raise ProjectError(f"{resolved} only contains plate 1 (requested plate {plate}).")
        data = resolved.read_bytes()
        if data.startswith(BGCODE_MAGIC):
            raise ProjectError(
                f"{resolved} is binary G-code (bgcode); export plain-text G-code (binary_gcode = 0) for print3d."
            )
        return data, data.decode("utf-8", "replace")
    with zipfile.ZipFile(resolved) as archive:
        member = f"Metadata/plate_{plate}.gcode"
        if member not in archive.namelist():
            raise ProjectError(f"{resolved} has no {member}.")
        data = archive.read(member)
    return data, data.decode("utf-8", "replace")


def slice_info_weight_g(path: Path, plate: int = 1) -> float | None:
    """The plate's filament weight from slice_info, for gcode headers that omit it."""
    resolved = path.expanduser().resolve()
    if resolved.suffix.lower() != ".3mf":
        return None
    try:
        with zipfile.ZipFile(resolved) as archive:
            if "Metadata/slice_info.config" not in archive.namelist():
                return None
            parsed = _parse_slice_info(archive.read("Metadata/slice_info.config").decode("utf-8", "replace"))
    except (OSError, zipfile.BadZipFile):
        return None
    return _plate_weight_g(parsed, plate)
