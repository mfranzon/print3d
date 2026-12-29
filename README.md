# print3d

**Describe a part. Get a checked, sliced project, ready to print.**

![A typed prompt becomes a pair of herringbone gears: the model is scanned and checked, its g-code is laid down layer by layer, and the finished gears mesh and turn](docs/hero.webp)

*A real run of [`examples/herringbone_gears.py`](examples/herringbone_gears.py): every bead
comes from the sliced g-code. [Watch in full quality](docs/hero.mp4).*

print3d gives your AI agent the tools to design for 3D printing. It works as a
[Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin, and with
Claude Code, Codex, Cursor and Gemini CLI.

- **Start from anything:** a sentence, a photo, or the shop listing of something
  you would otherwise buy.
- **Checked before you print:** overhangs, bed contact, thin parts, fits between
  parts, and likeness to your photo. The agent fixes what fails and runs again.
- **More than one part:** colours, assemblies, and clearances measured on your
  own printer.
- **You stay in charge:** you get a `.3mf` to open in your slicer. Nothing is
  ever sent to the printer.

```
idea -> model script -> mesh -> checks -> slice -> .3mf -> you print it
             ^                    |
             +--- fix the script -+
```

## Install

You need [Blender](https://www.blender.org/download/) 4.2+,
[uv](https://docs.astral.sh/uv/) and the slicer for [your printer](#printers).

### Hermes

```bash
hermes plugins install mfranzon/print3d --enable
```

Or open `hermes://plugin/install?repo=mfranzon/print3d&enable=1` in the desktop
app. Then start a new session. Update with `hermes plugins update print3d`.

### Other agents

```bash
uv tool install git+https://github.com/mfranzon/print3d
print3d setup      # finds your agents, shows the changes, asks first
```

Restart your agent afterwards. To update, run `uv tool upgrade print3d`, then
`print3d setup` again.

Something not found? Run `print3d doctor`, or see [setup details](docs/setup.md).

## Use it

Ask your agent for a part:

```text
a 40mm nameplate that says MARCO
recreate the knob in ~/Desktop/knob.jpg, it sits on a 6 mm D-shaft
a box for business cards with a sliding lid, ACME inlaid in black
replace this instead of buying it: https://shop.example/wall-hook
```

You get the print time, the filament weight, and these files in
`~/print3d/jobs/<slug>/`:

| File | What it is |
| --- | --- |
| `slice/<slug>.3mf` | The project to open in your slicer |
| `view.html` | The part in 3D: rotate it, pull it apart, measure it, watch it print |
| `handoff/` | On request: a print sheet, renders, and an STL per part |

### Watch it print first

![A twisted vase printed on a simulated printer: the toolhead follows the g-code, fresh plastic glows, and the bed drops layer by layer](docs/print.webp)

*The page every job writes. [Watch in full quality](docs/print.mp4).*

Open `view.html` and press **Simulate print**. A 3D printer replays your sliced
g-code, bead by bead, and moves like the kind of printer you chose. Drag to look
around, scrub to any layer, or slow it down to 1×.

**From a photo:** shoot the object square-on next to something of known size, like
a bank card or a ruler. In our test, a museum photo of a 115 mm clothes peg
measured 114.9 ± 1.2 mm. [See how it works](docs/photos-and-listings.md).

## Printers

| Printer | Key | Slicer |
| --- | --- | --- |
| Bambu Lab X2D | `x2d-0.4` (default) | [Bambu Studio](https://bambulab.com/en/download/studio) |
| Bambu Lab P2S | `p2s-0.4` | Bambu Studio |
| Bambu Lab X1 Carbon | `x1c-0.4` | Bambu Studio |
| Bambu Lab A1 | `a1-0.4` | Bambu Studio |
| Elegoo Centauri Carbon | `elegoo-cc-0.4` | [ElegooSlicer](https://www.elegoo.com/pages/elegoo-slicer) |
| Elegoo Centauri Carbon 2 | `elegoo-cc2-0.4` | ElegooSlicer |
| Prusa CORE One / One+ / One+ (Gen2) | `prusa-core-one-0.4` | [PrusaSlicer 3.0+](https://github.com/prusa3d/PrusaSlicer/releases) (beta) |
| Original Prusa MK4S | `prusa-mk4s-0.4` | PrusaSlicer 3.0+ (beta) |
| Original Prusa MINI / MINI+ | `prusa-mini-0.4` | PrusaSlicer 3.0+ (beta) |

All presets are for a 0.4 mm nozzle. Choose yours once, or ask your agent to:

```bash
print3d printer p2s-0.4
```

## Without an agent

```bash
print3d make "a 40mm nameplate that says MARCO" --script examples/nameplate.py
```

This models, checks and slices, then prints a JSON report. Without `--script` it
writes a starter script for you to fill in. See [all commands](docs/cli.md).

## Good to know

- **Model scripts are code.** The agent writes Python that Blender runs with your
  user's permissions. In Hermes, tools that run scripts or write files ask first.
- **It runs locally.** print3d makes no network calls and has no telemetry. The 3D
  view loads three.js from a CDN. [Full list of what it touches](docs/setup.md#what-it-runs-and-reaches).
- **Other engines are optional.** [SolidCraft](docs/engines.md#solidcraft) handles
  parametric parts and assemblies. [Sculta](docs/engines.md#sculta) makes quick
  single parts; it is experimental, and Sculta 0.5.1 can get a size wrong without
  an error.

## Docs

- [Setup details](docs/setup.md): finding programs, printer choice, permissions
- [Photos and shop listings](docs/photos-and-listings.md): measuring, and two benchmarks
- [Models, parts and fits](docs/modelling.md): scripts, colours, clearances, checks, hand-off
- [Command line](docs/cli.md): every command, `doctor`, output files
- [Optional engines](docs/engines.md): Sculta and SolidCraft

## Develop

```bash
git clone https://github.com/mfranzon/print3d.git && cd print3d
uv venv && uv pip install -e '.[dev]'
.venv/bin/print3d setup --agent hermes              # point Hermes at this checkout
.venv/bin/python -m pytest -q                       # unit tests
PRINT3D_STUDIO_IT=1 .venv/bin/python -m pytest -q   # also runs Blender and Studio
hermes plugins validate .                           # check the plugin package
```

In a checkout, jobs go to `jobs/` in the repo. The repo root is the Hermes plugin:
`plugin.json`, `mcp.json` and `skills/print3d`. Keep the version in `plugin.json` in
step with `pyproject.toml`. `scripts/hero_media.py` and
`scripts/print_media.mjs` rebuild the animations above.
