# Optional modelling engines

Blender is the default. Sculta and SolidCraft are opt-in, and you install them yourself.

## Sculta

Blender does the modelling. For a single part you can ask for
[Sculta](https://github.com/wrong-nebula/sculta) instead, a small standalone
program that builds a part in milliseconds from a script of its own:

```bash
print3d make "a 40mm drawer knob" --engine sculta   # writes model.sculta
```

or ask the agent to use Sculta. A job that has a `model.sculta` keeps using it;
everything after modelling is the same. Install
[Sculta 0.5.1](https://github.com/wrong-nebula/sculta/releases/tag/v0.5.1)
yourself, on `PATH` or named by `SCULTA_BIN`. print3d accepts only that version.

It is experimental. Sculta 0.5.1 can return a part that is the wrong size and
report no error, on octagons and other regular outlines
([#917](https://github.com/wrong-nebula/sculta/issues/917)) and on some unions
([#928](https://github.com/wrong-nebula/sculta/issues/928)). The mesh checks do
not catch that, so every Sculta run warns you to compare the size it made with
what you asked for.
Several parts, colours and fits need Blender or SolidCraft. The hand-off renders
of a Sculta part, and the Hermes install, need Blender.

## SolidCraft

Blender stays the default modelling engine. For parametric B-rep parts and
multi-body assemblies you can opt in to [SolidCraft](https://solidcraft.io)
(`solidcraft-cli`) instead:

```bash
print3d make "a 40mm drawer knob" --engine solidcraft       # writes model.json
print3d make "a 40mm drawer knob" --param "height=18 mm"    # override a parameter
```

A job with `model.json` or `model.sc` picks SolidCraft up automatically on
later runs (or set `PRINT3D_CAD=solidcraft` as the default for new jobs).
Install
[`solidcraft-cli`](https://github.com/tangency-labs/solidcraft/releases) on `PATH` (`~/.local/bin/solidcraft-cli` is checked
automatically) or set `SOLIDCRAFT_CLI_BIN`. SolidCraft models export per-body
STLs, render headless PNG snapshots for `handoff`, and run the full downstream
DFM, printability, viewer, and slicing pipeline without Blender installed.
`doctor` reports `solidcraft` as an optional dependency when found (or when
`SOLIDCRAFT_CLI_BIN` is set). See [`skills/print3d/references/solidcraft.md`](../skills/print3d/references/solidcraft.md).
