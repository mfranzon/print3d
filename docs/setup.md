# Setup details

## Finding Blender and the slicers

Explicit `BLENDER_BIN`, `SOLIDCRAFT_CLI_BIN`, `PRUSA_SLICER_BIN`, `ELEGOO_SLICER_BIN` and `BAMBU_STUDIO_BIN` paths take
precedence, followed by executables on `PATH`. On macOS, Blender and the
slicers are also found in `/Applications`. On Linux, PrusaSlicer is also found
via Flatpak (`com.prusa3d.PrusaSlicer`) and `~/Applications/PrusaSlicer*.AppImage`.
On Windows, print3d checks the
Program Files directories for `Blender Foundation/Blender <version>/blender.exe`,
`Prusa3D/PrusaSlicer/prusa-slicer-console.exe`,
`ElegooSlicer/elegoo-slicer.exe` and `Bambu Studio/bambu-studio.exe`, preferring
newer Blender version folders within each directory. Custom and portable
installations can use the environment variables above. Jobs go to
`~/print3d/jobs`, or `$PRINT3D_JOBS`. You only need the slicer of the printer
you [choose](../README.md#printers): Bambu Studio for the Bambu Lab printers,
ElegooSlicer for the Centauri Carbons, PrusaSlicer for the Prusa printers.

Hermes looks for Blender 4.2+ before it installs the plugin, and refuses the
install when there is none. It checks the usual places: `/Applications` and
Steam on macOS; `PATH`, flatpak, snap, Steam, `~/blender-*/blender` and
`/opt/blender*/blender` on Linux; the uninstall registry
and Program Files on Windows. If Blender is uninstalled later, Hermes hides the
print3d tools and asks you to install it again. A Blender it cannot find there,
such as a tarball unpacked outside those locations and reached only through
`BLENDER_BIN`, needs the
[setup route](../README.md#other-agents) instead, which registers the server in Hermes's
`config.yaml` without the check.

## Registering with other agents

For Claude Code, Codex, Cursor or Gemini CLI, or to point Hermes at a print3d
you installed yourself:

```bash
uv tool install git+https://github.com/mfranzon/print3d
print3d setup
```

`setup` finds the agents on this machine, shows what it will change, and on your
yes registers the print3d MCP server with each. Claude Code and Hermes also get
the skill as a `/print3d` command, linked when supported or copied otherwise.
Rerun `setup` after upgrading to refresh a copied skill; the previous copy is
backed up beside it. Edited config files are backed up beside
themselves. `--dry-run` shows the plan without changing anything; `--agent codex`
limits it to one agent. Restart your agent afterwards.

To update, run `uv tool upgrade print3d`, then `print3d setup` again.

## Printer choice

| Printer | Key | Nozzles | Build volume |
| --- | --- | --- | --- |
| Bambu Lab X2D | `x2d-0.4` (default) | two, 0.4 mm | 256 × 256 × 261 mm |
| Bambu Lab P2S | `p2s-0.4` | one, 0.4 mm | 256 × 256 × 256 mm |
| Bambu Lab X1 Carbon | `x1c-0.4` | one, 0.4 mm | 256 × 256 × 250 mm |
| Bambu Lab A1 | `a1-0.4` | one, 0.4 mm | 256 × 256 × 256 mm |
| Elegoo Centauri Carbon | `elegoo-cc-0.4` | one, 0.4 mm | 256 × 256 × 256 mm |
| Elegoo Centauri Carbon 2 | `elegoo-cc2-0.4` | one, 0.4 mm | 256 × 256 × 256 mm |
| Prusa CORE One / One+ / One+ (Gen2) | `prusa-core-one-0.4` | one, 0.4 mm HF | 250 × 220 × 270 mm |
| Original Prusa MK4S | `prusa-mk4s-0.4` | one, 0.4 mm HF | 250 × 210 × 220 mm |
| Original Prusa MINI / MINI+ | `prusa-mini-0.4` | one, 0.4 mm | 180 × 180 × 180 mm |

`print3d printer <key>` saves your choice in `~/print3d/printer.json`.
In Hermes, ask the agent to switch; it uses the `printer` tool. `$PRINT3D_PRINTER`
overrides the saved choice for one run. The build volume check, the colour
advice and the print sheet read the chosen printer's presets, and every report
names the printer it sliced for. A choice that names a printer print3d has no
presets for is an error, never a quiet fall back to the X2D.

On the P2S, the X1 Carbon and the A1 every colour after the first is a filament
change through the AMS, with a purge each time and a prime tower beside the part,
so a multi-colour part takes more time and filament than on the X2D.

## What it runs and reaches

- **Local programs:** Blender, to run the model scripts the agent writes and to
  render, and Bambu Studio's command line, to slice. Both run as child processes
  on your machine, headless. A model script is Python: Blender runs it with your
  user's permissions, outside Hermes's terminal sandbox. The plugin marks its
  server untrusted, so Hermes asks before any tool that runs a script or writes
  files (`make`, `fit_coupon`, `handoff`, `measure_*`, `fits` with values);
  the read-only tools run without asking. Sculta, if you opt in, is one more
  child process; its scripts are not Python, and `load()` reads only the folder
  the script is in. SolidCraft, if you opt in, is another child process; its
  scripts are not Python either, but their file commands read and write with your
  user's permissions.
- **Files:** jobs are written to `~/print3d/jobs` (or `$PRINT3D_JOBS`), and
  print3d reads the photos you point it at. Your printer clearances are saved in
  `~/print3d/fits.json`, the printer you chose in `~/print3d/printer.json`.
- **Network:** print3d itself makes no network calls. Installing the plugin asks
  to add its Python dependencies (Pillow, mcp) to Hermes's environment, and on
  first start `uvx` downloads them from PyPI for the server's own environment.
  The 3D view loads three.js from cdn.jsdelivr.net when you open it. A shop
  listing's URL is recorded, never fetched.
- **The printer:** nothing is sent to it. You print from Studio.
- No telemetry, no credentials, no background processes beyond the MCP server
  Hermes starts.
