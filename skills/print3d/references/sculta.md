# Modelling in Sculta

An opt-in engine for **one part in one colour**. Use it when the user asks for
Sculta; otherwise, and for several parts, colours or fits, model in Blender.

`print3d make "<prompt>" --engine sculta` (MCP: `make` with `engine="sculta"`)
writes a starter `jobs/<slug>/model.sculta`. Later runs find it by themselves.

## Compare the size on every run

Sculta 0.5.1 can return wrong geometry and report success. The mesh is still
closed, so no print3d check catches it. Every run therefore carries a `sculta_size`
warning with the size it made: compare that with the size you meant, and look at
the plate preview. The warning stays when the size is right. Known cases:

- **Cuts in a regular outline** of 8 or more sides (`regpoly2d(8, ...)`, or the
  same points typed in): the flat sides bulge out to the circle. For an octagon,
  intersect two boxes, as below. A circle is fine.
- **Joining solids that share side walls** when one has a hole: the result grows
  outwards. Build the outline once and extrude it to full height instead.

If the size is off and the script is right, model the part in Blender.

## The contract

- Units are mm. print3d declares `units("mm")` ahead of the script.
- Also declared, when the job has them: `size_w`, `size_d`, `size_h`,
  `text_value`, `dim_<name>` for each measured dimension and `fit_press`,
  `fit_snug`, `fit_slide`, `fit_free` (clearance per side). A character that is not
  a letter, digit or `_` becomes `_`: `slot-width` is `dim_slot_width`.
- Leave **one** part. Start helper names with `_`, join pieces with `add()`, and
  repeat with `at=[...]`, not `inst()`.
- print3d centres the part and drops it on the bed. Orientation is yours.
- `load("file.stl")` reads only from the script's own folder.
- Read `model.warnings`: a bevel too wide for its edge is narrowed, not refused.

## Recipes

`box` and `cyl` are centred on the origin; `at=` moves the centre.

```sculta
# A plate with rounded corners, a softened top edge and two screw holes.
plate = rect2d(60, 30, r=4) | extrude2d(0, 5) | bevel(top_rim, 0.6)
  | cut(cyl(2.25, 20, segs=48), at=[(-22, 0, 0), (22, 0, 0)])
```

```sculta
# Turned from a (radius, height) profile, with a slot from the top.
peg = revolve([(0, 0), (7, 0), (7, 8), (5, 8), (5, 60), (0, 60)], segs=96)
  | cut(box(1.7, 20, 31, at=(0, 0, 45.5)))
```

```sculta
# An outline drawn in x/z and pushed along y: an L bracket with its fillet.
bracket = fillet2d([(0, 0), (40, 0), (40, 4), (4, 4, 3), (4, 30), (0, 30)], segs=8)
  | extrude2d(0, 20, plane="xz")
```

```sculta
# A box open at the top, with 2 mm walls and floor.
tray = box(60, 40, 20) | shell(2, open_top=true)
```

```sculta
# Raised lettering, sunk 0.2 mm. The built-in font is blocky capitals: for
# anything else copy a .ttf beside the script and pass font="name.ttf".
tag = box(50, 16, 2, at=(0, 0, 1))
  | add(text3d("MARCO", height=8, depth=1.2) | align(x, center, 0) | align(y, center, 0) | align(z, min, 1.8))
```

```sculta
# An octagon, 40 mm across the flats, that survives being cut.
octagon = box(40, 40, 10) | intersect(box(40, 40, 10) | rot(0, 0, 45)) | cut(box(2, 10, 30, at=(20, 0, 0)))
```

`assert` states what must hold, and fails the run when it does not:

```sculta
part = box(30, 20, 10)
assert size_x(part) == 30, "width"
```

`sculta spec` prints the whole language; `sculta spec --topic curves` (also
`patterns`, `deform`, `stdlib`, `limits`) prints more on one subject.
`examples/dolly_peg.sculta` is a model driven by measured dimensions.
