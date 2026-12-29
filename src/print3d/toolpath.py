"""A plate's g-code as the nozzle's path, small enough to travel inside view.html.

`pack_plate` keeps every move from the first layer on, travels included, with
the bead's width and height, the filament and how long the move takes. The
viewer replays it on a simulated printer. Bambu Studio, ElegooSlicer (Orca) and
PrusaSlicer name layers, features and widths differently; all three are read.
"""

from __future__ import annotations

import base64
import math
import re
import sys
import zlib
from array import array
from pathlib import Path
from typing import Any

from print3d.printability import _minutes
from print3d.project import ORCA_TIME_RE, SILENT_TIME_RE, TIME_RE, read_plate_gcode

MAX_MOVES = 400_000
MM = 100  # positions and beads are stored in hundredths of a millimetre
ARC_STEP_MM = 0.6
AXIS_RE = re.compile(r"([XYZEFIJ])(-?\d*\.?\d+)")
LAYER_MARKS = ("; CHANGE_LAYER", ";LAYER_CHANGE")
COMMENT_RE = re.compile(r";\s*(LINE_WIDTH|WIDTH|LAYER_HEIGHT|HEIGHT|FEATURE|TYPE):\s*(.+)")
COLOUR_RE = re.compile(r"^; filament_colour = (.+)$", re.MULTILINE)
# Purging into the chute or priming beside the part: the head moves, the part does not grow.
NOT_THE_PART = {"Custom", "Flush"}

# One move: x, y, z, width (0 for a travel), height, filament, seconds.
Move = tuple[float, float, float, float, float, int, float]


def read_moves(gcode: str) -> tuple[list[Move], list[int]]:
    """The moves from the first layer change on, and the index each layer starts at."""
    moves: list[Move] = []
    layers: list[int] = []
    x = y = z = last_e = 0.0
    feed = 1800.0  # mm/min
    width, height, tool = 0.45, 0.2, 0
    relative, on_part = True, True
    for line in gcode.splitlines():
        if line[:1] == ";":
            if line.startswith(LAYER_MARKS):
                if not layers:
                    moves.append((x, y, z, 0.0, 0.0, tool, 0.0))
                layers.append(len(moves))
            elif match := COMMENT_RE.match(line):
                name, value = match[1], match[2].strip()
                if name in ("FEATURE", "TYPE"):
                    on_part = value not in NOT_THE_PART
                elif name.endswith("WIDTH"):
                    width = float(value)
                else:
                    height = float(value)
        elif line[:1] == "G" and line[1:2] in "0123" and line[2:3] == " ":
            axes = {axis: float(value) for axis, value in AXIS_RE.findall(line.split(";", 1)[0])}
            feed = axes.get("F", feed) or feed
            extruded = 0.0
            if "E" in axes:
                extruded = axes["E"] if relative else axes["E"] - last_e
                last_e = axes["E"]
            nx, ny, nz = axes.get("X", x), axes.get("Y", y), axes.get("Z", z)
            if layers and (nx, ny, nz) != (x, y, z):
                bead = width if extruded > 0 and on_part and (nx, ny) != (x, y) else 0.0
                if line[1] in "23" and ("I" in axes or "J" in axes):
                    points = _arc(x, y, nx, ny, axes.get("I", 0.0), axes.get("J", 0.0), line[1] == "2")
                else:
                    points = [(nx, ny)]
                px, py = x, y
                for i, (qx, qy) in enumerate(points, 1):
                    qz = z + (nz - z) * i / len(points)
                    seconds = math.hypot(qx - px, qy - py, (nz - z) / len(points)) * 60 / feed
                    moves.append((qx, qy, qz, bead, height, tool, seconds))
                    px, py = qx, qy
            x, y, z = nx, ny, nz
        elif line.startswith("M83"):
            relative = True
        elif line.startswith("M82"):
            relative = False
        elif line.startswith("G92"):
            last_e = float(dict(AXIS_RE.findall(line.split(";", 1)[0])).get("E", last_e))
        elif line[:1] == "T" and (match := re.match(r"T(\d{1,2})\b", line)):
            tool = int(match[1])
    # The end g-code parks the head; the simulation stops at the last bead.
    while moves and not moves[-1][3]:
        moves.pop()
    return moves, [i for i in layers if i < len(moves)]


def _arc(x: float, y: float, nx: float, ny: float, i: float, j: float, clockwise: bool) -> list[tuple[float, float]]:
    cx, cy, radius = x + i, y + j, math.hypot(i, j)
    start = math.atan2(y - cy, x - cx)
    sweep = (math.atan2(ny - cy, nx - cx) - start) % (2 * math.pi) or 2 * math.pi
    if clockwise:
        sweep = sweep - 2 * math.pi or -2 * math.pi
    steps = max(1, math.ceil(abs(sweep) * radius / ARC_STEP_MM), math.ceil(abs(sweep) / 0.5))
    return [
        (cx + radius * math.cos(start + sweep * k / steps), cy + radius * math.sin(start + sweep * k / steps))
        for k in range(1, steps)
    ] + [(nx, ny)]


def thin(moves: list[Move], layers: list[int], shortest: float) -> tuple[list[Move], list[int]]:
    """Join runs of moves shorter than `shortest` mm. The time they take is kept."""
    out: list[Move] = []
    starts = []
    marks = set(layers)
    ends = marks | {len(moves)}
    held = 0.0
    x = y = math.inf
    for i, move in enumerate(moves):
        if i in marks:
            starts.append(len(out))
        held += move[6]
        same = i + 1 not in ends and move[2:6] == moves[i + 1][2:6]
        if same and math.hypot(move[0] - x, move[1] - y) < shortest:
            continue
        out.append((*move[:6], held))
        x, y, held = move[0], move[1], 0.0
    return out, starts


def pack_plate(project: Path, plate: int = 1) -> dict[str, Any] | None:
    """The plate's path for the viewer: base64 deflated columns, or None without layers."""
    gcode = read_plate_gcode(project, plate)
    moves, layers = read_moves(gcode)
    if len(moves) < 2:
        return None
    shortest = 0.1
    packed, starts = thin(moves, layers, shortest)
    while len(packed) > MAX_MOVES and shortest < 5:
        shortest *= 1.6
        packed, starts = thin(moves, layers, shortest)
    columns = list(zip(*packed))

    def ints(code: str, values: Any, scale: float) -> bytes:
        top = 2 ** (8 * array(code).itemsize - (code == "h")) - 1
        low = -top if code == "h" else 0
        column = array(code, (min(max(round(v * scale), low), top) for v in values))
        if sys.byteorder == "big":
            column.byteswap()
        return column.tobytes()

    data = b"".join(
        [
            *(ints("h", axis, MM) for axis in columns[:3]),
            ints("H", columns[6], 1000),
            ints("B", columns[3], MM),
            ints("B", columns[4], MM),
            ints("B", columns[5], 1),
        ]
    )
    estimate = next((m[1] for r in (TIME_RE, ORCA_TIME_RE, SILENT_TIME_RE) if (m := r.search(gcode))), None)
    colours = COLOUR_RE.search(gcode)
    return {
        "plate": plate,
        "count": len(packed),
        "layers": starts,
        "minutes": _minutes(estimate),
        "colors": [c.strip() for c in colours[1].strip(' "').split(";")] if colours else [],
        "data": base64.b64encode(zlib.compress(data, 9)).decode("ascii"),
    }
