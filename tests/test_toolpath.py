"""The nozzle's path from each slicer's g-code, as the viewer's print simulation gets it."""

import base64
import json
import struct
import zlib

import pytest

from conftest import write_cube_stl
from print3d.printers import PRESETS, available
from print3d.toolpath import pack_plate, read_moves, thin
from print3d.viewer import build_viewer

BAMBU = """; total estimated time: 2m 0s
; filament_colour = #FF0000;#FFFFFF
M83
G1 X200 Y200 E9 ; prime line, before the first layer
; CHANGE_LAYER
; LAYER_HEIGHT: 0.2
G1 X10 Y10 Z0.2 F6000
; FEATURE: Outer wall
; LINE_WIDTH: 0.42
G1 X20 Y10 E.5 F1200
G2 X20 Y20 I0 J5 E.5
G1 X25 Y25 E-.4
T1
; FEATURE: Flush
G1 X30 Y25 E5
; CHANGE_LAYER
; LAYER_HEIGHT: 0.2
G1 X10 Y10 Z0.4
; FEATURE: Inner wall
G1 X20 Y10 E.5
G1 X0 Y250
"""

PRUSA = """G90
M82
;LAYER_CHANGE
;HEIGHT:0.25
;TYPE:Perimeter
;WIDTH:0.45
G1 X10 Y10 Z.25 F6000
G1 X20 Y10 E1.0
G1 X30 Y10 E1.0
G92 E0
G1 X40 Y10 E0.5
"""


def test_beads_travels_and_filaments():
    moves, layers = read_moves(BAMBU)
    beads = [m for m in moves if m[3]]
    assert len(layers) == 2
    assert all(m[:2] != (200, 200) for m in beads)  # the prime line is not the part
    assert beads[0] == (20, 10, 0.2, 0.42, 0.2, 0, 0.5)  # 10 mm at 20 mm/s
    assert beads[-1][:3] == (20, 10, 0.4) and beads[-1][5] == 1
    assert not any(m[3] for m in moves if m[:2] in [(25, 25), (30, 25)])  # a wipe, and a flush
    assert moves[-1] == beads[-1]  # the parking move after the last bead is dropped


def test_arcs_follow_the_circle():
    moves, _ = read_moves(BAMBU)
    arc = [m for m in moves if m[3] and m[2] == 0.2][1:]
    assert len(arc) > 10 and arc[-1][:2] == (20, 20)
    assert all((x - 20) ** 2 + (y - 15) ** 2 == pytest.approx(25) for x, y, *_ in arc)
    assert min(m[0] for m in arc) == pytest.approx(15, abs=0.1)  # clockwise from the bottom: the left side


def test_prusa_comments_and_absolute_extrusion():
    moves, layers = read_moves(PRUSA)
    assert len(layers) == 1
    assert [(m[0], m[3], m[4]) for m in moves if m[2] == 0.25] == [
        (10, 0, 0.25), (20, 0.45, 0.25), (30, 0, 0.25), (40, 0.45, 0.25)]  # E stood still to X30


def test_thinning_keeps_the_ends_and_the_time():
    moves = [(0.0, 0.0, 0.2, 0.0, 0.2, 0, 0.0)] + [(i / 100, 0.0, 0.2, 0.4, 0.2, 0, 0.01) for i in range(1, 501)]
    out, layers = thin(moves, [0], 0.5)
    assert len(out) < 20 and layers == [0]
    assert out[-1][0] == 5.0
    assert sum(m[6] for m in out) == pytest.approx(5.0)


def test_packed_columns_unpack(tmp_path):
    path = tmp_path / "a.gcode"
    path.write_text(BAMBU, encoding="utf-8")
    plate = pack_plate(path)
    n = plate["count"]
    raw = zlib.decompress(base64.b64decode(plate["data"]))
    assert len(raw) == 11 * n
    assert plate["minutes"] == 2.0 and plate["colors"] == ["#FF0000", "#FFFFFF"]
    assert struct.unpack_from("<h", raw, 2 * (n - 1))[0] == 2000  # x of the last bead, in 0.01 mm
    assert raw[8 * n + n - 1] == 42  # and its width


def test_no_layers_no_path(tmp_path):
    path = tmp_path / "a.gcode"
    path.write_text("G1 X1 Y1 E1\n", encoding="utf-8")
    assert pack_plate(path) is None


def _page_data(job, report):
    page = build_viewer(job, report).read_text(encoding="utf-8")
    start = page.index('id="data">') + len('id="data">')
    return json.loads(page[start:page.index("</script>", start)])


def test_viewer_carries_the_print_and_the_machine(tmp_path):
    job = tmp_path / "plate"
    write_cube_stl(job / "mesh" / "plate.stl")
    sliced = job / "plate.gcode"
    sliced.write_text(BAMBU, encoding="utf-8")
    report = {"brief": {"prompt": "plate"}, "mesh_metrics": {"size_mm": [20, 20, 20]},
              "printer": {"key": "a1-0.4", "name": "Bambu Lab A1", "bed_mm": [256, 256, 256]},
              "inspection": {"path": str(sliced)}}
    data = _page_data(job, report)
    assert data["printer"]["motion"] == "bedslinger"
    assert [p["plate"] for p in data["plates"]] == [1]
    # Two PrusaSlicer plates are two files, each of them its own plate 1.
    report["plates"] = [{"plate": 1, "gcode": str(sliced)}, {"plate": 2, "gcode": str(sliced)}]
    assert [p["plate"] for p in _page_data(job, report)["plates"]] == [1, 2]
    # Without the g-code the page is still the model.
    sliced.unlink()
    assert _page_data(job, report)["plates"] == []


def test_every_printer_has_a_known_motion():
    assert {PRESETS[key].motion for key in available()} == {"corexy", "bedslinger", "cantilever"}
