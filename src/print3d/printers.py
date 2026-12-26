"""Which printer print3d slices for, and what its presets say about it.

Each printer is a folder of flattened slicer presets under profiles/<key>/:
  - Bambu Studio and ElegooSlicer folders hold machine.json, process.json and
    filament.json;
  - PrusaSlicer folders hold config.json (PrusaSlicer 3.x) and/or config.ini
    (PrusaSlicer 2.x).

`print3d flatten --printer <key>` rebuilds a folder from the installed slicer.
The checks read the build volume and the nozzle count from those presets instead
of pinning one printer, so adding a printer is its folder plus the PRESETS entry
`flatten` builds it from, not a change to the checks. The entry also names the
slicer that reads the folder: Bambu Studio for the Bambu Lab printers,
ElegooSlicer for the Elegoo Centauri Carbons, PrusaSlicer for the Prusa
printers.

Choose with `print3d printer <key>` (saved in ~/print3d/printer.json), or for
one run with $PRINT3D_PRINTER. Without either, print3d slices for the X2D, as
it always has. A choice that names a printer print3d has no presets for is an
error, never a silent fall back to another printer.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

PROFILES = Path(__file__).resolve().parent / "profiles"
PRINTER_ENV = "PRINT3D_PRINTER"
DEFAULT_PRINTER = "x2d-0.4"
DEFAULT_BED_TYPE = "Textured PEI Plate"
SLICERS = {"bambu": "Bambu Studio", "elegoo": "ElegooSlicer", "prusa": "PrusaSlicer"}


@dataclass(frozen=True)
class Presets:
    """The Studio system presets a printer's folder is flattened from."""

    machine: str
    process: str
    filament: str
    bed_type: str = DEFAULT_BED_TYPE
    # The slicer that reads the flattened folder (a key of SLICERS), and the
    # vendor tree in that slicer's system profiles the presets come from.
    slicer: str = "bambu"
    vendor: str = "BBL"


PRESETS: dict[str, Presets] = {
    "x2d-0.4": Presets(
        machine="Bambu Lab X2D 0.4 nozzle",
        process="0.20mm Standard @BBL X2D",
        filament="Bambu PLA Basic @BBL X2D 0.4 nozzle",
    ),
    "p2s-0.4": Presets(
        machine="Bambu Lab P2S 0.4 nozzle",
        process="0.20mm Standard @BBL P2S",
        filament="Bambu PLA Basic @BBL P2S",
    ),
    "x1c-0.4": Presets(
        machine="Bambu Lab X1 Carbon 0.4 nozzle",
        process="0.20mm Standard @BBL X1C",
        filament="Bambu PLA Basic @BBL X1C",
    ),
    "a1-0.4": Presets(
        machine="Bambu Lab A1 0.4 nozzle",
        process="0.20mm Standard @BBL A1",
        filament="Bambu PLA Basic @BBL A1",
    ),
    "elegoo-cc-0.4": Presets(
        machine="Elegoo Centauri Carbon 0.4 nozzle",
        process="0.20mm Standard @Elegoo CC 0.4 nozzle",
        filament="Elegoo PLA @ECC",
        slicer="elegoo",
        vendor="Elegoo",
    ),
    "elegoo-cc2-0.4": Presets(
        machine="Elegoo Centauri Carbon 2 0.4 nozzle",
        process="0.20mm Standard @Elegoo CC2 0.4 nozzle",
        filament="Elegoo PLA @ECC2",
        slicer="elegoo",
        vendor="Elegoo",
    ),
    "prusa-core-one-0.4": Presets(
        machine="Prusa CORE One & One+ 0.4 HF",
        process="0.20mm BALANCED @COREONE 0.4HF",
        filament="Prusament PLA @COREONE HF0.4@COREONE 0.4",
        bed_type="Satin steel sheet",
        slicer="prusa",
        vendor="PrusaResearch",
    ),
    "prusa-mk4s-0.4": Presets(
        machine="Prusa MK4S 0.4 HF",
        process="0.20mm STRUCTURAL @MK4S 0.4HF",
        filament="Prusament PLA @MK4S HF0.4@MK4S 0.4",
        bed_type="Satin steel sheet",
        slicer="prusa",
        vendor="PrusaResearch",
    ),
    "prusa-mini-0.4": Presets(
        machine="Prusa MINI & MINI+ 0.4",
        process="0.20mm STRUCTURAL @MINI 0.4",
        filament="Prusament PLA @MINI 0.4",
        bed_type="Smooth PEI sheet",
        slicer="prusa",
        vendor="PrusaResearch",
    ),
}


@dataclass(frozen=True)
class Printer:
    """What a printer's pinned presets say, as the checks and the print sheet need it."""

    key: str
    name: str
    nozzles: int
    nozzle_mm: float
    bed_mm: tuple[float, float, float]
    layer_mm: float
    supports: bool
    filament: str
    bed_type: str
    filament_cost_per_kg: float | None
    slicer: str = "bambu"

    @property
    def slicer_name(self) -> str:
        return SLICERS[self.slicer]

    def describe(self) -> str:
        """The print sheet's line: printer, nozzle, layers, filament, plate, supports."""
        filament = self.filament.split(" @", 1)[0]
        bed = self.bed_type.removesuffix(" Plate")
        bed = bed[:1].lower() + bed[1:]
        return (
            f"{self.name}, {self.nozzle_mm:g} mm nozzle, {self.layer_mm:.2f} mm layers, "
            f"{filament}, {bed}, supports {'on' if self.supports else 'off'}"
        )

    def as_dict(self) -> dict[str, Any]:
        return {
        **asdict(self),
        "bed_mm": list(self.bed_mm),
        "slicer_name": self.slicer_name,
        "summary": self.describe(),
    }


def profiles_present(folder: Path) -> bool:
    """Whether `folder` contains a complete pinned profile set for its slicer."""
    if all((folder / name).is_file() for name in ("machine.json", "process.json", "filament.json")):
        return True
    return (folder / "config.json").is_file() or (folder / "config.ini").is_file()


def available() -> list[str]:
    """The printers print3d has pinned presets for."""
    if not PROFILES.is_dir():
        return []
    return sorted(
        path.name for path in PROFILES.iterdir() if path.is_dir() and profiles_present(path)
    )


def choice_path() -> Path:
    return Path.home() / "print3d" / "printer.json"


def _known(key: str, source: str) -> str:
    printers = available()
    if key not in printers:
        raise ValueError(
            f"{source} names the printer {key!r}, and print3d has no presets for it. "
            f"Choose one of: {', '.join(printers)}."
        )
    return key


def printer_choice() -> dict[str, str]:
    """The printer to slice for, and where that came from: $PRINT3D_PRINTER, the saved choice, the default."""
    if env := os.environ.get(PRINTER_ENV, "").strip():
        return {"printer": _known(env, f"${PRINTER_ENV}"), "source": f"${PRINTER_ENV}"}
    path = choice_path()
    if path.is_file():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path} is not valid JSON ({exc}). Run `print3d printer <key>` again.") from exc
        key = saved.get("printer") if isinstance(saved, dict) else None
        if key:
            return {"printer": _known(str(key), str(path)), "source": str(path)}
    return {"printer": DEFAULT_PRINTER, "source": "default"}


def active_printer() -> str:
    return printer_choice()["printer"]


def _load(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a Studio preset.")
    return data


def _bed_mm(machine: dict[str, Any]) -> tuple[float, float, float]:
    """The build volume as Studio limits it: the printable_area polygon and printable_height."""
    corners = [[float(v) for v in str(point).strip().split("x")] for point in machine["printable_area"]]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    return (max(xs) - min(xs), max(ys) - min(ys), float(machine["printable_height"]))


def _first_float(values: Any) -> float | None:
    """A Studio array setting's first entry as a number, or None when it is unset."""
    value: Any = values[0] if isinstance(values, list) and values else values
    if value is None or value == "":
        return None
    return float(value)


def _prusa_bed_mm(bed_shape: Any, max_height: Any) -> tuple[float, float, float]:
    """Build volume from PrusaSlicer's bed_shape (JSON list of [x, y] pairs or INI 'x0xy0,...')."""
    if isinstance(bed_shape, list):
        corners = [[float(point[0]), float(point[1])] for point in bed_shape]
    else:
        corners = [[float(v) for v in point.strip().split("x")] for point in str(bed_shape).split(",") if point.strip()]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    return (max(xs) - min(xs), max(ys) - min(ys), float(max_height))


def _parse_prusa_ini(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";", "[")):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"')
    return values


def _prusa_supports_enabled(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in ("", "0", "false", "none", "enforcers_only")


def _read_prusa_json(folder: Path, data: dict[str, Any]) -> Printer:
    preset = data.get("preset") or {}
    hw = preset.get("hw_config") or {}
    printer_meta = preset.get("printer") or {}
    cfg = data.get("configuration") or {}
    cfg_printer = cfg.get("printer_settings") or {}
    cfg_print = cfg.get("print_settings") or {}
    cfg_filament = cfg.get("filament_settings") or {}

    tools = hw.get("tools") or {}
    first_tool = next(iter(tools.values()), {}) if isinstance(tools, dict) else {}
    nozzle_val = (first_tool.get("features") or {}).get("nozzle_diameter")
    if nozzle_val is None:
        nozzle_val = _first_float(cfg_printer.get("nozzle_diameter")) or 0.4
    nozzles = int(hw.get("tool_count") or len(cfg_printer.get("extruder_offset") or [1]))
    materials = preset.get("materials") or []
    first_mat = materials[0].get("name", "") if materials and isinstance(materials[0], dict) else ""
    filament = str(first_mat or (cfg_filament.get("filament_type") or ["PLA"])[0])
    sheet_name = (hw.get("sheet") or {}).get("name")
    bed_type = (
        PRESETS[folder.name].bed_type
        if folder.name in PRESETS
        else (f"{sheet_name} sheet" if sheet_name else DEFAULT_BED_TYPE)
    )
    return Printer(
        key=folder.name,
        name=str(printer_meta.get("name") or hw.get("config_name") or cfg_printer.get("printer_model") or folder.name),
        nozzles=nozzles,
        nozzle_mm=float(nozzle_val),
        bed_mm=_prusa_bed_mm(cfg_printer["bed_shape"], cfg_printer["max_print_height"]),
        layer_mm=float(cfg_print["layer_height"]),
        supports=_prusa_supports_enabled(cfg_print.get("support_material", "none")),
        filament=filament,
        bed_type=bed_type,
        filament_cost_per_kg=_first_float(cfg_filament.get("filament_cost")),
        slicer="prusa",
    )


def _read_prusa_ini(folder: Path, text: str) -> Printer:
    cfg = _parse_prusa_ini(text)
    nozzles_raw = [v.strip() for v in cfg.get("nozzle_diameter", "0.4").split(",") if v.strip()]
    filament_raw = cfg.get("filament_settings_id") or cfg.get("filament_type") or "PLA"
    filament = filament_raw.split(";")[0].strip().strip('"')
    cost_raw = cfg.get("filament_cost", "").split(",")[0].strip()
    cost = None if not cost_raw or cost_raw.lower() == "nil" else float(cost_raw)
    bed_type = PRESETS[folder.name].bed_type if folder.name in PRESETS else DEFAULT_BED_TYPE
    return Printer(
        key=folder.name,
        name=cfg.get("printer_settings_id") or cfg.get("printer_model") or folder.name,
        nozzles=len(nozzles_raw) or 1,
        nozzle_mm=float(nozzles_raw[0]) if nozzles_raw else 0.4,
        bed_mm=_prusa_bed_mm(cfg["bed_shape"], cfg["max_print_height"]),
        layer_mm=float(cfg["layer_height"]),
        supports=_prusa_supports_enabled(cfg.get("support_material", "0")),
        filament=filament,
        bed_type=bed_type,
        filament_cost_per_kg=cost,
        slicer="prusa",
    )


def read_printer(folder: Path) -> Printer:
    """The printer whose flattened presets are in `folder`."""
    if not (folder / "machine.json").is_file():
        if (folder / "config.json").is_file():
            return _read_prusa_json(folder, _load(folder / "config.json"))
        if (folder / "config.ini").is_file():
            return _read_prusa_ini(folder, (folder / "config.ini").read_text(encoding="utf-8"))
    machine = _load(folder / "machine.json")
    process = _load(folder / "process.json")
    filament = _load(folder / "filament.json")
    nozzles = machine.get("nozzle_diameter") or ["0.4"]
    filament_ids = filament.get("filament_settings_id") or [filament.get("name", "")]
    return Printer(
        key=folder.name,
        name=str(machine.get("printer_model") or machine.get("name") or folder.name),
        nozzles=len(nozzles),
        nozzle_mm=float(nozzles[0]),
        bed_mm=_bed_mm(machine),
        layer_mm=float(process["layer_height"]),
        supports=str(process.get("enable_support", "0")) == "1",
        filament=str(filament_ids[0]),
        bed_type=str(process.get("curr_bed_type") or DEFAULT_BED_TYPE),
        filament_cost_per_kg=_first_float(filament.get("filament_cost")),
        slicer=_slicer_for(folder.name, machine),
    )


def _slicer_for(key: str, machine: dict[str, Any]) -> str:
    """The slicer for a folder: its PRESETS entry, else the vendor its machine preset names."""
    if key in PRESETS:
        return PRESETS[key].slicer
    model = str(machine.get("printer_model") or machine.get("name") or "")
    if model.lower().startswith("elegoo"):
        return "elegoo"
    if model.lower().startswith("prusa"):
        return "prusa"
    return "bambu"


def printer_info(key: str | None = None) -> Printer:
    """The printer named by `key`, or the one print3d slices for."""
    return read_printer(PROFILES / _known(key or active_printer(), "printer_info"))


def status() -> dict[str, Any]:
    choice = printer_choice()
    return {**choice, "available": available(), "info": printer_info(choice["printer"]).as_dict()}


def choose_printer(key: str) -> dict[str, Any]:
    """Save `key` as the printer to slice for. $PRINT3D_PRINTER still wins for the runs it is set in."""
    _known(key, "print3d printer")
    path = choice_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"printer": key, "chosen_at": time.strftime("%Y-%m-%d")}, indent=2) + "\n",
        encoding="utf-8",
    )
    return status()
