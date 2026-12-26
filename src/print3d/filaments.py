"""Coloured copies of the pinned filament, one per colour a job asks for.

Colour is the only thing that changes: the material stays the pinned Bambu PLA
Basic, so every check and the slice keep meaning the same thing. On the X2D,
Studio puts the first two filaments on its two nozzles; a third or more is
swapped in on one of them, with a purge per change. The P2S and X1C have one nozzle, so
every colour after the first is such a swap, through the AMS.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from print3d.printability import Advice
from print3d.printers import Printer

# Bambu PLA Basic, as the colours are named on the spool.
COLOURS = {
    "white": "#FFFFFF",
    "black": "#000000",
    "grey": "#8E9089",
    "gray": "#8E9089",
    "silver": "#A6A9AA",
    "red": "#C12E1F",
    "orange": "#FF6A13",
    "yellow": "#F4EE2A",
    "green": "#00AE42",
    "blue": "#0A2989",
    "cyan": "#0086D6",
    "purple": "#5E43B7",
    "pink": "#F55A74",
    "magenta": "#EC008C",
    "brown": "#9D432C",
    "beige": "#F7E6DE",
    "gold": "#E4BD68",
}
DEFAULT_COLOUR = "green"
HEX_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")
NUMBERS = {1: "one", 2: "two", 3: "three", 4: "four"}


class FilamentError(ValueError):
    """Raised for a colour that is neither a known name nor #RRGGBB."""


def _count(n: int, noun: str) -> str:
    return f"{NUMBERS.get(n, str(n))} {noun}{'' if n == 1 else 's'}"


def colour_advice(colours: int, printer: Printer) -> Advice | None:
    """A note when a job has more colours than the printer has nozzles: each extra one is a purged swap."""
    if colours <= printer.nozzles:
        return None
    return Advice(
        "colours",
        "note",
        f"{_count(colours, 'colour')} on the {printer.name}'s {_count(printer.nozzles, 'nozzle')}: "
        f"{printer.slicer_name} swaps filament within a nozzle, purging at every change.",
        f"Needs {'an AMS' if printer.slicer == 'bambu' else 'a multi-material unit'} to print unattended; "
        f"without one, keep to {_count(printer.nozzles, 'colour')} per plate.",
    )


def colour_hex(colour: str | None) -> str:
    name = (colour or DEFAULT_COLOUR).strip().lower()
    if name in COLOURS:
        return COLOURS[name]
    if HEX_RE.match(name):
        return "#" + name.lstrip("#").upper()
    raise FilamentError(
        f"Unknown colour {colour!r}. Use #RRGGBB or one of: {', '.join(sorted(COLOURS))}."
    )


def colour_filament(base: Path, colour: str, out_dir: Path) -> Path:
    """The pinned filament with only its colour and name changed."""
    hex_ = colour_hex(colour)
    profile = json.loads(base.read_text(encoding="utf-8"))
    label = f"print3d {colour.strip().lower()} {profile['filament_type'][0]}"
    profile["name"] = label
    profile["filament_settings_id"] = [label]
    profile["filament_colour"] = [hex_]
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{hex_.lstrip('#').lower()}.json"
    path.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    return path


def job_filaments(base: Path, colours: list[str], out_dir: Path) -> list[Path]:
    """One filament per colour, in order. The colour list is already de-duplicated."""
    return [colour_filament(base, colour, out_dir) for colour in colours]


def prusa_coloured_config(profiles_dir: Path, colours: list[str], out_dir: Path) -> Path:
    """Copy a PrusaSlicer pinned config with filament/extruder colour updated.

    Writes both .json and .ini siblings when present so select_prusa_config()
    can still choose the right format for PrusaSlicer 2.x or 3.x.
    """
    hexes = [colour_hex(colour) for colour in colours] or [colour_hex(DEFAULT_COLOUR)]
    slug = "-".join(h.lstrip("#").lower() for h in hexes[:4])
    if len(hexes) > 4:
        digest = hashlib.sha1(",".join(hexes).encode("ascii")).hexdigest()[:8]
        slug = f"{slug}-{digest}"
    out_dir.mkdir(parents=True, exist_ok=True)
    primary: Path | None = None

    src_json = profiles_dir / "config.json"
    if src_json.is_file():
        data = json.loads(src_json.read_text(encoding="utf-8"))
        cfg = data.setdefault("configuration", {})
        fil = cfg.setdefault("filament_settings", {})
        count = max(1, len(fil.get("filament_colour") or [1]))
        fil["filament_colour"] = [hexes[i % len(hexes)] for i in range(count)]
        proj = cfg.setdefault("project_settings", {})
        ext_count = max(1, len(proj.get("extruder_colour") or [1]))
        proj["extruder_colour"] = [hexes[i % len(hexes)] for i in range(ext_count)]
        dst_json = out_dir / f"prusa-{slug}.json"
        dst_json.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        primary = dst_json

    src_ini = profiles_dir / "config.ini"
    if src_ini.is_file():
        lines = []
        seen_fil = False
        seen_ext = False
        for raw in src_ini.read_text(encoding="utf-8").splitlines():
            if "=" in raw and not raw.lstrip().startswith(("#", ";", "[")):
                key, value = raw.split("=", 1)
                name = key.strip()
                if name in ("filament_colour", "extruder_colour"):
                    existing = [part for part in value.strip().split(";") if part != ""]
                    count = max(1, len(existing))
                    rendered = ";".join(hexes[i % len(hexes)] for i in range(count))
                    lines.append(f"{name} = {rendered}")
                    if name == "filament_colour":
                        seen_fil = True
                    else:
                        seen_ext = True
                    continue
            lines.append(raw)
        if not seen_fil:
            lines.append(f"filament_colour = {hexes[0]}")
        if not seen_ext:
            lines.append(f"extruder_colour = {hexes[0]}")
        dst_ini = out_dir / f"prusa-{slug}.ini"
        dst_ini.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if primary is None:
            primary = dst_ini

    if primary is None:
        raise FilamentError(f"No PrusaSlicer config.json or config.ini in {profiles_dir}")
    return primary
