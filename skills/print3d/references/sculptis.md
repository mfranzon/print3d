# Modelling in Sculptis

[Sculptis](https://github.com/QromaDigital/sculptis) is an opt-in script-driven
modelling and rendering engine written in Blood. Blender remains the default.

Install Sculptis 0.1.14 separately (the Windows executable, or
`npm install -g sculptis@0.1.14` with Node.js 18+). Set `SCULPTIS_BIN` to
`sculptis.exe` or to the installed package's `bin/sculptis.mjs` if it is not
on PATH. The JS entry uses the portable WASM engine on every platform.
`print3d doctor` reports it as an optional dependency; the top-level readiness
still describes the default Blender workflow, so inspect the Sculptis and slicer
entries for this engine. The Hermes plugin install still checks for Blender;
use the standalone setup route described in the README for a Blender-less install.

```bash
print3d make "a 40mm spacer" --engine sculptis
# edit model.pipe, then
print3d make "a 40mm spacer" --dry-run
print3d make "a 40mm spacer"
```

MCP: use `make(engine="sculptis", ...)` and `guide("sculptis")`. Subsequent
runs discover `model.pipe`; set `PRINT3D_CAD=sculptis` to use it for new jobs.
The model-only command also accepts `print3d model model.pipe out.stl`.

## Script contract

- All dimensions are millimetres. print3d prepends `units("mm")` and exposes
  `size_w`, `size_d`, `size_h`, `text_value`, `dim_<name>` and
  `fit_press`, `fit_snug`, `fit_slide`, `fit_free` when available.
- Leave closed, explicitly named meshes; prefix temporary helper names with
  `_`. Do not use animation, external file loading, or implicit instances.
  Scripts run with `--no-fs` and cannot read/write files through the engine.
- State dimensional requirements with `assert`. Orientation is yours:
  each STL is centred in X/Y and put onto the bed; the assembly preserves
  the original relative positions for likeness and fit measurements.
- `sculptis spec` documents the language. Inspect actual dimensions and
  warnings, then run the ordinary print3d DFM and slicing loop.

```pipe
plate = box(40, 20, 3, z0=0) | cut(cyl(2,10),at=[(-12,0,0),(12,0,0)])
assert size_x(plate) == 40, "width"
```

## Several parts, colours and fits

Model separately named parts where they sit assembled. A neighbouring
`model.print3d.json` (same stem as the script) can specify printing metadata:

```json
{
  "parts": {
    "base": {"color": "white"},
    "lid": {"color": "black", "plate": 2, "rotate": [180, 0, 0]}
  },
  "fits": [{"a": "base", "b": "lid", "kind": "slide"}]
}
```

Each named part is a separate printable object; fused multicolour groups are
not supported by this adapter. The `clearance(a,b)` mesh query measures
nearby parts in their assembly positions. Negative clearance marks an
interference, not its penetration depth. For moving parts check additional
poses explicitly. Reuse printer-specific fit measurements from print3d.

Print3d checks and slices the exported meshes with the chosen printer's
existing profiles. The assembled handoff preview is made by Sculptis;
an exploded handoff render is not implemented, but the ordinary HTML
viewer remains available. It never sends anything to the printer.
