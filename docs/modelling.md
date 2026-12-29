# Models, parts and fits

## Writing a model script

Plain bpy that builds geometry. `examples/nameplate.py` is the reference.

- 1 Blender unit = 1 mm.
- `params` holds the brief: `prompt`, `slug`, `text`, `intent`, `size_mm`,
  `color`, `material`, the photo's `dims`, and `fit`: this printer's clearance
  for a press, snug, slide or free fit.
- More than one part? Model them assembled and name each with `part()`; see
  [Parts, colours and fits](#parts-colours-and-fits).
- Leave the part as mesh objects. print3d joins them, cleans the mesh, centres it
  and puts it on the bed.
- Orientation is up to you. Studio's auto-orient is off, so the part prints the
  way you model it.

More recipes and gotchas: [`skills/print3d/references/modelling.md`](../skills/print3d/references/modelling.md).

## Parts, colours and fits

Most things worth designing are more than one solid. Model every part where it
sits when assembled, name it, and say how it turns to print. The run checks each
printed object on its own, measures the gaps between parts, gives each colour its
own filament (on the X2D's two nozzles, or through the AMS of the P2S, X1 Carbon or A1), and slices all
of it into one project.

```python
c = params["fit"]["slide"]                       # this printer's slide clearance
plug = box(36 - 2 * c, 26 - 2 * c, 4)            # sized from it, not guessed
...
part(body, "body", color="white")
part(lid, "lid", color="white", rotate=(180, 0, 0))                 # prints upside down
part(name, "name", color="black", group="lid", rotate=(180, 0, 0))  # inlaid, fused with the lid
part(spare, "spare", plate=2, settings={"wall_loops": 4})           # its own plate, stronger
fit("lid", "body", "slide")
```

The run fails when parts **interfere** (they would not go together) or when a
colour part is **buried** inside its partner and would never show, and warns when
a declared fit is tighter or looser than intended. Every note names its part. In
the 3D view, each part can be hidden and the groups pulled apart.

Fits default to the usual 0.4 mm-nozzle numbers (press 0.05, snug 0.10, slide
0.20, free 0.35 mm per side). To use your printer's own, print the coupon (a pin
and eight holes from 0.00 to 0.40 mm) and record what you feel:

```bash
print3d coupon
print3d fit set --press 0.05 --snug 0.10 --slide 0.15 --free 0.30
```

From then on every script gets them in `params["fit"]` and every run measures
against them. The full guide is in [`skills/print3d/references/parts-and-fits.md`](../skills/print3d/references/parts-and-fits.md).

## The 3D view and the project file

Every run also writes `jobs/<slug>/view.html`, the part in 3D: drag to rotate,
scroll to zoom, hide parts, pull them apart with the Explode slider, and
**Measure** between two points on the surface (a click near a corner snaps to it). In the
**Hermes desktop app** the agent opens it in the preview pane beside the chat,
so you can turn the part around while you ask for changes. In the TUI or a
messaging app, you get the images and the path to open in a browser. The page is
one self-contained file; three.js loads from a CDN, so it needs a connection the
first time.

![The 3D view of a box with a lid and an inlaid mark, pulled apart](viewer.png)

**Simulate print** replays the sliced g-code on a simulated printer: every bead at
the width and height the slicer gave it, the travels between them, and each
filament in its own colour. The machine is generic, but it moves like yours: on the
A1 and the MK4S the bed slides, on the MINI the arm stands on one post, and on the
others the bed drops. Drag the bar to any point, and choose 1×, 10×, 60× or a
time lapse. The time shown is the slicer's estimate, spread over the moves, so
heating and acceleration are not simulated. Several plates get a plate menu. Very
long g-code is simplified to keep the page light. A job that was not sliced has no button;
for an older job, `print3d view <slug>` rebuilds the page.

Open `jobs/<slug>/slice/<slug>.3mf` in your slicer. Beside it sits the sliced output (`.gcode.3mf` for Bambu Studio / ElegooSlicer,
which won't open in the Prepare tab, or `.gcode` for PrusaSlicer; multi-plate
PrusaSlicer jobs write one `.3mf` and `.gcode` per plate, each in one colour).

## Hand it off

```bash
print3d handoff <slug> --currency EUR
```

`jobs/<slug>/handoff/` gets a one-page print sheet for a client, a teammate or a
print shop: renders of the part assembled and exploded, time, grams and material
cost (beside the listing's price when it replaces something you would buy), the
parts and colours, how each fit measured, every dimension with its evidence, what
is still unknown, and the open notes. The Studio `.3mf`, the 3D view and an STL
per part, in print pose, sit next to it. The sheet is one self-contained HTML
file that prints to A4.

## What gets checked

`print3d check` and the MCP `check` tool include the same structural DFM checks
used before slicing: manifold edges, minimum volume, bed size and triangle count.
Their JSON includes `dfm`, combined `advice` and an overall `severity`. The CLI
exits 1 for errors and 0 for warnings or notes. `--project` also includes slice
analysis, as does the MCP tool's `project` argument.

- **The mesh:** overhangs steeper than 45°, bed contact, tall-and-narrow parts,
  parts too thin to print. Supports are off in the pinned preset, so an overhang
  is a real defect.
- **The slice:** print time, filament, and how much material each layer adds.
- **The likeness**, when you worked from a photo: outline overlap and size
  against each photographed view.
- **The fits**, when there are several parts: interference, declared fits
  against your printer's clearances, and colour parts that would not show.

Every problem comes with a `fix` telling the agent what to change in the script.
`jobs/<slug>/history.jsonl` keeps a record of each run.
