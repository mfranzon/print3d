# Modelling in SolidCraft (`solidcraft-cli`)

An opt-in parametric B-rep CAD engine alongside Blender. Use it when the user
asks for SolidCraft, passes a `.json` command script or `.sc` design, or sets
`PRINT3D_CAD=solidcraft`. Blender remains the default.

```bash
print3d make "a 40mm drawer knob" --engine solidcraft          # writes model.json
print3d make "a 40mm drawer knob" --param "height=18 mm"       # tweak without editing
```

MCP: call `make` with `engine="solidcraft"` and optional `param_overrides={"height": "18 mm"}`.
Later runs auto-detect `jobs/<slug>/model.json` or `jobs/<slug>/model.sc`.
Everything after mesh export (DFM, overhangs, likeness, slicing, `view.html`,
and `handoff` with a headless `solidcraft-cli snapshot` `assembled.png` render)
runs without requiring Blender.

## Setup

Install `solidcraft-cli` from <https://github.com/tangency-labs/solidcraft/releases>
(tested with 0.65.0 and 0.75.0) on `PATH` (for example `~/.local/bin/solidcraft-cli`)
or point `SOLIDCRAFT_CLI_BIN` at it. `print3d doctor` lists `solidcraft` when
found (or when `SOLIDCRAFT_CLI_BIN` is set), without changing `ready` for
Blender-only users. On Blender-less setups, top-level `ready` still requires
Blender and a slicer—check `dependencies.solidcraft.ready` for SolidCraft.

## Script contract

- Units are **mm** (`parameters.add` with `"unit": "mm"`).
- A script is a JSON object with a `"commands"` array:
  ```json
  {
    "commands": [
      { "command": "parameters.add", "params": { "name": "outer_dia", "expression": "40 mm", "unit": "mm" } },
      { "command": "parameters.add", "params": { "name": "height", "expression": "12 mm", "unit": "mm" } },
      { "command": "sketch.create", "params": { "plane": "XY", "name": "Base_Sketch" } },
      { "command": "sketch.circle.center", "params": { "center": [0, 0], "radius": "outer_dia/2" } },
      { "command": "sketch.finish", "params": {} },
      { "command": "solid.extrude", "params": { "sketch": "Base_Sketch", "distance": "height", "operation": "new", "body_name": "knob" } }
    ]
  }
  ```
- **Brief & fit parameters**: if your script declares `parameters.add` entries
  named `size_w`, `size_d`, `size_h`, `dim_<name>`, or `fit_press` / `fit_snug`
  / `fit_slide` / `fit_free`, print3d automatically supplies the job's measured
  dimensions and calibrated clearances via `--param` unless overridden.
- **Parameter iteration**: pass `--param NAME=EXPR` (repeatable) to test design
  variants (for example `--param "screw_pilot_d=3.2 mm"`) without editing the
  script file. Unknown parameter names fail loudly.
- **Single vs multi-body designs**:
  - One solid body: print3d centres it on X/Y, drops it onto `z = 0`, and runs
    the standard single-part pipeline.
  - Multiple solid bodies: print3d saves the native `.sc` design, exports each
    body to its own STL in a single batched SolidCraft call, places each body on
    `z = 0`, and feeds them into the multi-part pipeline.
- **Optional `"print3d"` metadata** (stripped before commands are sent to
  `solidcraft-cli`):
  ```json
  {
    "print3d": {
      "parts": {
        "Back_Shell":  { "color": "black", "plate": 1, "settings": { "wall_loops": 4 } },
        "Front_Shell": { "color": "red",   "plate": 1, "rotate": [180, 0, 0] }
      },
      "fits": [
        { "a": "Back_Shell", "b": "Front_Shell", "kind": "slide" }
      ]
    },
    "commands": [ ... ]
  }
  ```
  Use `"rotate": [rx, ry, rz]` (degrees, XYZ) when a body is modelled assembled
  but should print flipped flat on the bed. `print3d.fits` checks bounding-box
  proximity between bodies; nested enclosures with overlapping bounding boxes
  carry a warning that the gap was not measured: a collision between them is not
  detected either, so check the clearance in the model.

## Discovering SolidCraft commands

SolidCraft ships its own built-in agent reference and command schemas:

```bash
solidcraft-cli skill                                  # list bundled SolidCraft guides
solidcraft-cli skill solidcraft-modeling              # core parametric modelling guide
solidcraft-cli commands --schemas                     # full JSON command catalog
solidcraft-cli commands --id solid.extrude            # schema for one command
```

SolidCraft also includes a standalone MCP server (`solidcraft-cli mcp`) if you
want interactive B-rep inspection alongside print3d.
