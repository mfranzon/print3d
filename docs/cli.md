# Command line

The same steps, without an agent:

```bash
print3d make "a 40mm nameplate that says MARCO" --script examples/nameplate.py
```

This models, checks, slices and prints a JSON report, and exits 1 if any check
fails. Without `--script`, it writes a starter `jobs/<slug>/model.py` for you to
fill in and run again.

| Command | What it does |
| --- | --- |
| `make "<prompt>"` | Model, check and slice; writes `jobs/<slug>/` |
| `view <slug>` | Rebuild `jobs/<slug>/view.html`, the part in 3D |
| `handoff <slug>` | Print sheet, renders, the `.3mf` and an STL per part, in `jobs/<slug>/handoff/` |
| `model script out.stl` | Run a Blender (`.py`), Sculta (`.sculta`) or SolidCraft (`.json`/`.sc`) script to an STL |
| `slice model.stl` | Check and slice an existing mesh |
| `check model.stl` | Structural mesh and printability checks |
| `inspect job.gcode.3mf` | Time, filament and layers of a sliced `.gcode.3mf` or `.gcode` |
| `grid photo.jpg` | Pixel coordinates over a photo, or a zoomed `--crop` |
| `measure <slug> ...` | Record scale (or `rectify` an angled face), dimensions, outlines, unknowns and the shop `listing` in `spec.json` |
| `meet edge edge` | The corner where two edges cross, when it is hidden |
| `likeness <slug>` | Compare the mesh with the photographed outlines |
| `coupon` | Slice the fit coupon that calibrates your printer's clearances |
| `fit show` / `fit set` | The clearance per fit that scripts get as `params["fit"]`, and recording yours |
| `plan model.stl out.gcode.3mf` | Show the slicer command without running it (`.gcode` for PrusaSlicer) |
| `status` | Where Blender and the printer's slicer were found, and the printer |
| `doctor` | Probe Blender and the printer's slicer before writing a model; report paths, availability and versions |
| `printer [<key>]` | Show the printer print3d slices for, or choose another (`x2d-0.4`, `p2s-0.4`, `x1c-0.4`, `a1-0.4`, `elegoo-cc-0.4`, `elegoo-cc2-0.4`, `prusa-core-one-0.4`, `prusa-mk4s-0.4`, `prusa-mini-0.4`) |
| `flatten [--printer <key>]` | Rebuild a printer's presets in `src/print3d/profiles/<key>/` from its slicer's |
| `setup` | Register print3d with your agents |
| `mcp` | Run the MCP server on stdio (agents launch this) |

## doctor

Before writing a model, run `print3d doctor` (or call the MCP `doctor` tool).
It checks Blender and Bambu Studio together, reporting their paths, diagnostics
and versions when available. Windows reads Studio's executable version resource;
macOS reads its bundle's Info.plist. Neither starts Studio. Linux uses a best-effort
`--help` probe. Each subprocess probe has a five-second timeout.
The CLI exits 1 if either dependency is missing or Blender's probe fails.
Studio is ready when its executable is found; its version detection is best effort,
so a timeout, launch error or nonzero help exit does not block modelling.
Unknown versions are reported as `version: null`. Readiness is not a guarantee
that slicing will succeed. Probes use closed stdin and temporary output files
to avoid waiting on pipes inherited by helpers. On timeout the direct child is
terminated; independently spawned helpers are not guaranteed to be terminated.
`doctor` does not create jobs or change agent settings. `status` shares its
executable lookup without launching either application.

Executable jobs also check for Bambu Studio before modelling or mesh analysis.
A missing Studio installation fails the current attempt and blocks a new handoff
from an older report. Scaffolding and `--dry-run` still work without Studio;
a dry run that models geometry still needs Blender.

## Reruns and output files

After rerunning a job, handoff requires the latest run to complete slicing.
A failed, interrupted or dry-run attempt blocks a new handoff until another
run completes without `--dry-run`. Existing handoff files are left in place.

Project export and slicing write into separate temporary directories for each
run. Both new archives must validate before either final output is replaced;
an exit code of zero with no new file is an error. Slicer errors, timeouts and
invalid archives preserve the previous outputs. Each final file is replaced
atomically, but the two replacements are not a single filesystem transaction:
a publication error still fails the run and blocks handoff. Temporary outputs
are removed when the call finishes normally or unwinds an exception; a hard kill
can leave a staging directory behind. Published files use normal creation
permissions (`0666` filtered by the current umask on POSIX). Invalid archives
raise `StudioError`. Reports retain `command` and `project_command` for the
final output directory, plus `executed_command` and `executed_project_command`
for diagnostics of the temporary staging paths. Planning and execution both
reject coincident editable and sliced output paths.
