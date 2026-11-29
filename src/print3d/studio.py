"""Slicer CLI wrapper. Isolated --datadir, dry-run first.

The command line of ElegooSlicer (an OrcaSlicer fork) is flag-compatible with
Bambu Studio's, so one wrapper drives both. The request names which one, from
the printer's presets: each slicer only reads its own vendor's profiles, so
there is no falling back from one to the other.
"""
# bearbeitet mit Hilfe von coding-bot-public mit nous/tencent/hy4-flash:free — 2026-11-29

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import uuid
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable

from print3d.printers import SLICERS
from print3d.project import ProjectError, inspect_project
from print3d.repair_3mf import RepairError, repair_bambu_3mf
from print3d.windows import elegoo_locations, studio_locations


class StudioError(RuntimeError):
    """Raised for slicer discovery or slice failures."""


@dataclass(frozen=True)
class SliceRequest:
    input_mesh: Path
    output_3mf: Path
    machine: Path
    process: Path
    filaments: tuple[Path, ...]
    datadir: Path
    output_dir: Path
    output_project_3mf: Path | None = None
    slice_plate: int = 0
    orient: bool = True
    arrange: bool = True
    ensure_on_bed: bool = True
    bed_type: str = "Textured PEI Plate"
    debug_level: int = 2
    # Several parts: the slicer reads the meshes, filaments and plates from this
    # file instead of from input_mesh.
    assemble_list: Path | None = None
    # Which slicer reads the presets: a key of printers.SLICERS.
    slicer: str = "bambu"


def _first_file(candidates: Iterable[str | Path]) -> Path | None:
    for candidate in candidates:
        path = Path(candidate).expanduser()
        if path.is_file():
            return path.resolve()
    return None


def _windows_slicer(binary: Path, slicer: str = "bambu") -> bool:
    """A Windows OrcaSlicer launched from WSL (its paths are not Linux paths).

    Bambu Studio and ElegooSlicer use the normal Linux path wrapper; only the
    Orca WSL bridge stages a Windows-visible datadir and rewrites argv.
    """
    return (
        slicer == "orca"
        and str(binary).lower().endswith(".exe")
        and str(binary).startswith("/mnt/")
    )


def _arg_path(value: str | Path, binary: Path, slicer: str = "bambu") -> str:
    """A path as the slicer process sees it: WSL mounts become Windows drives."""
    text = str(value)
    if _windows_slicer(binary, slicer) and text.startswith("/mnt/"):
        drive, _, rest = text[5:].partition("/")
        return f"{drive.upper()}:/{rest}"
    return text


def _windows_temp_root() -> Path | None:
    """The current Windows user's Temp, not Default/Public or the first glob hit."""
    names = [os.environ.get("USERNAME", "").strip(), Path.home().name]
    for name in names:
        if not name:
            continue
        candidate = Path("/mnt/c/Users") / name / "AppData" / "Local" / "Temp"
        if candidate.is_dir():
            return candidate
    for root in sorted(Path("/mnt/c/Users").glob("*")):
        if root.name.lower() in {"default", "public", "all users"}:
            continue
        candidate = root / "AppData" / "Local" / "Temp"
        if candidate.is_dir():
            return candidate
    return None


def _stage_windows_request(
    request: SliceRequest, binary: Path
) -> tuple[SliceRequest, Path | None]:
    """Make the presets and datadir readable by a Windows slicer launched from WSL.

    The package profiles live under the WSL home, which the Windows binary
    cannot open. Copy them into a Windows-visible datadir and give OrcaSlicer
    the `system` bundle directory it expects there. Returns the datadir to
    clean up when print3d created one (None for a user-supplied datadir).
    """
    # Validate before mkdtemp: an error path must not leave a print3d-* dir.
    for path in (request.input_mesh, request.output_dir, request.output_3mf):
        if not str(path).startswith("/mnt/"):
            raise StudioError(
                f"A Windows slicer cannot use {path}; put the job under /mnt/<drive> "
                "(set PRINT3D_JOBS to a Windows path)."
            )
    if request.assemble_list is not None and not str(request.assemble_list).startswith("/mnt/"):
        raise StudioError("A Windows slicer needs the assemble list under /mnt/<drive>.")
    datadir = request.datadir
    cleanup: Path | None = None
    if not str(datadir).startswith("/mnt/"):
        temp_root = _windows_temp_root()
        if temp_root is None:
            raise StudioError(
                "A Windows slicer needs its job under /mnt/<drive> (set PRINT3D_JOBS to a Windows path)."
            )
        datadir = Path(tempfile.mkdtemp(prefix="print3d-", dir=temp_root))
        cleanup = datadir
    return _copy_presets_to(request, datadir), cleanup


def _copy_presets_to(request: SliceRequest, datadir: Path) -> SliceRequest:
    presets = datadir / "presets"
    presets.mkdir(parents=True, exist_ok=True)

    def copy(path: Path, name: str) -> Path:
        target = presets / name
        shutil.copy2(path, target)
        return target

    return replace(
        request,
        datadir=datadir,
        machine=copy(request.machine, "machine.json"),
        process=copy(request.process, "process.json"),
        filaments=tuple(copy(path, f"filament-{index}.json") for index, path in enumerate(request.filaments)),
    )


def find_studio(search_path: str | None = None) -> Path:
    env = os.environ.get("BAMBU_STUDIO_BIN", "").strip()
    candidates: list[str | Path] = []
    if env:
        candidates.append(env)
    which = shutil.which("bambu-studio", path=search_path)
    if which:
        candidates.append(which)
    candidates.extend(
        [
            "/opt/homebrew/bin/bambu-studio",
            "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio",
        ]
    )
    found = _first_file(candidates) or _first_file(studio_locations())
    if found:
        return found
    raise StudioError("Bambu Studio CLI not found. Install Bambu Studio or set BAMBU_STUDIO_BIN.")


def find_elegoo(search_path: str | None = None) -> Path:
    env = os.environ.get("ELEGOO_SLICER_BIN", "").strip()
    candidates: list[str | Path] = []
    if env:
        candidates.append(env)
    for name in ("elegoo-slicer", "elegoo-slicer.exe"):
        if which := shutil.which(name, path=search_path):
            candidates.append(which)
            break
    candidates.extend(
        [
            "/Applications/ElegooSlicer.app/Contents/MacOS/ElegooSlicer",
            "/opt/ElegooSlicer/elegoo-slicer",
        ]
    )
    found = _first_file(candidates) or _first_file(elegoo_locations())
    if found:
        return found
    raise StudioError(
        "ElegooSlicer CLI not found. Install ElegooSlicer or set ELEGOO_SLICER_BIN."
    )


def find_orca(search_path: str | None = None) -> Path:
    """OrcaSlicer's CLI. Its command line is flag-compatible with Bambu Studio's."""
    env = os.environ.get("ORCA_SLICER_PATH", "").strip()
    candidates: list[str | Path] = [env] if env else []
    for name in ("orca-slicer", "OrcaSlicer", "orca-slicer.exe"):
        if which := shutil.which(name, path=search_path):
            candidates.append(which)
            break
    candidates.extend(
        [
            "/usr/bin/orca-slicer",
            "/usr/local/bin/orca-slicer",
            str(Path.home() / ".local/bin/orca-slicer"),
            "/snap/bin/orca-slicer",
            "/Applications/OrcaSlicer.app/Contents/MacOS/orca-slicer",
            "/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer",
        ]
    )
    # WSL: OrcaSlicer installed on the Windows side is reachable through /mnt/c.
    candidates.extend(
        [
            "/mnt/c/Program Files/OrcaSlicer/orca-slicer.exe",
            "/mnt/c/Program Files/OrcaSlicer/OrcaSlicer.exe",
        ]
    )
    found = _first_file(candidates)
    if found:
        return found
    raise StudioError(
        "OrcaSlicer CLI not found. Install OrcaSlicer or set ORCA_SLICER_PATH."
    )


def find_slicer(slicer: str = "bambu", search_path: str | None = None) -> Path:
    """The CLI of `slicer` (a key of printers.SLICERS)."""
    if slicer == "elegoo":
        return find_elegoo(search_path)
    if slicer == "orca":
        return find_orca(search_path)
    if slicer == "bambu":
        return find_studio(search_path)
    raise StudioError(f"Unknown slicer {slicer!r}; print3d drives {', '.join(SLICERS)}.")


def _common_prefix(studio: Path, request: SliceRequest) -> list[str]:
    filaments = ";".join(_arg_path(path.resolve(), studio, request.slicer) for path in request.filaments)
    settings = ";".join(
        _arg_path(path.resolve(), studio, request.slicer)
        for path in (request.machine, request.process)
    )
    command = [
        str(studio),
        "--datadir",
        _arg_path(request.datadir.resolve(), studio, request.slicer),
        "--debug",
        str(request.debug_level),
    ]
    # Studio refuses an assemble list combined with transforms; each plate in
    # the list says whether to arrange it.
    if request.assemble_list is None:
        if request.orient:
            command.extend(["--orient", "1"])
        if request.arrange:
            command.extend(["--arrange", "1"])
        if request.ensure_on_bed:
            command.append("--ensure-on-bed")
    command.extend(
        [
            "--load-settings",
            settings,
            "--load-filaments",
            filaments,
            "--curr-bed-type",
            request.bed_type,
            "--outputdir",
            _arg_path(request.output_dir.resolve(), studio, request.slicer),
        ]
    )
    return command


def _models(request: SliceRequest, studio: Path, input_path: Path | None = None) -> list[str]:
    if request.assemble_list is not None:
        return ["--load-assemble-list", _arg_path(request.assemble_list.resolve(), studio, request.slicer)]
    return [_arg_path((input_path or request.input_mesh).resolve(), studio, request.slicer)]


def assemble_list(objects: list[dict[str, Any]]) -> dict[str, Any]:
    """Studio's assemble list: one entry per part, fused by group, placed on numbered plates.

    Each object is {"plate": n, "parts": [{"stl", "filament", "settings"}]}; a
    part's filament is 1-based. Parts of one object share an assemble_index, so
    Studio prints them as one object with a filament per part.
    """
    plates: dict[int, list[dict[str, Any]]] = {}
    for index, obj in enumerate(objects, start=1):
        fused = len(obj["parts"]) > 1
        for part in obj["parts"]:
            entry = {
                "path": str(Path(part["stl"]).resolve()),
                "count": 1,
                "filaments": [part["filament"]],
                "assemble_index": [index if fused else 0],
            }
            if part.get("settings"):
                entry["print_params"] = part["settings"]
            plates.setdefault(obj["plate"], []).append(entry)
    return {
        "plates": [
            {"plate_name": f"plate {n}", "need_arrange": True, "objects": plates[n]}
            for n in sorted(plates)
        ]
    }


def project_3mf_path(request: SliceRequest) -> Path:
    if request.output_project_3mf is not None:
        return request.output_project_3mf
    return request.output_dir / (request.output_3mf.name.replace(".gcode.3mf", ".3mf"))


def build_project_command(studio: Path, request: SliceRequest) -> list[str]:
    """Export an unsliced Studio project. File > Open this in the Prepare tab."""
    command = _common_prefix(studio, request)
    command.extend(["--export-3mf", project_3mf_path(request).name])
    command.extend(_models(request, studio))
    return command


def build_slice_command(studio: Path, request: SliceRequest, *, input_path: Path | None = None) -> list[str]:
    command = _common_prefix(studio, request)
    command.extend(
        [
            "--slice",
            str(request.slice_plate),
            "--export-3mf",
            request.output_3mf.name,
        ]
    )
    command.extend(_models(request, studio, input_path))
    return command


def _request_dict(request: SliceRequest) -> dict[str, Any]:
    return {
        "input_mesh": str(request.input_mesh),
        "output_3mf": str(request.output_3mf),
        "output_project_3mf": str(project_3mf_path(request)),
        "machine": str(request.machine),
        "process": str(request.process),
        "filaments": [str(path) for path in request.filaments],
        "datadir": str(request.datadir),
        "output_dir": str(request.output_dir),
        "slice_plate": request.slice_plate,
        "bed_type": request.bed_type,
        "assemble_list": str(request.assemble_list) if request.assemble_list else None,
    }


def slice_plan(request: SliceRequest, *, studio: Path | None = None) -> dict[str, Any]:
    if project_3mf_path(request).resolve() == request.output_3mf.resolve():
        raise StudioError("Editable and sliced projects must have different output paths.")
    binary = studio
    if binary is None:
        # A plan is only a preview; name the binary even when it is not installed.
        try:
            binary = find_slicer(request.slicer)
        except StudioError:
            binary = Path("elegoo-slicer" if request.slicer == "elegoo" else "bambu-studio")
    name = SLICERS[request.slicer]
    return {
        "dry_run": True,
        "studio": str(binary),
        "slicer": name,
        "project_command": build_project_command(binary, request),
        "command": build_slice_command(binary, request),
        "request": _request_dict(request),
        "open_in_studio": str(project_3mf_path(request)),
        "note": f"Open the .3mf (not .gcode.3mf) in {name} File > Open. "
        ".gcode.3mf is a sliced print job and the Prepare tab reports no geometry.",
    }


def _run(command: list[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=False, capture_output=True, text=True, timeout=timeout_s)


def _require_file(path: Path, result: subprocess.CompletedProcess[str], label: str) -> None:
    if result.returncode != 0:
        raise StudioError(
            f"Slicer {label} failed with exit {result.returncode}.\n"
            f"stderr tail:\n{(result.stderr or result.stdout)[-4000:]}"
        )
    if not path.is_file():
        raise StudioError(f"Slicer {label} exited 0 but did not write {path}")


def _publish(source: Path, destination: Path) -> None:
    """Replace one final file without exposing a partially copied archive."""
    pending = destination.parent / f".print3d-{uuid.uuid4().hex}"
    # Let the kernel apply the current umask, just as for a normal new output.
    # O_EXCL prevents following/replacing a pre-existing pending path. Opening
    # happens before the try so a collision never removes someone else's file.
    descriptor = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666)
    try:
        with os.fdopen(descriptor, "wb") as stream, source.open("rb") as original:
            shutil.copyfileobj(original, stream)
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)


def _validate_archive(path: Path, label: str, *, sliced: bool = False) -> None:
    try:
        repair_bambu_3mf(path)
        if sliced:
            inspection = inspect_project(path)
            if any(plate["md5_ok"] is False for plate in inspection["plates"]):
                raise StudioError("Slicer output has an invalid G-code checksum.")
    except (zipfile.BadZipFile, RepairError, ProjectError) as exc:
        raise StudioError(f"Slicer {label} produced an invalid archive: {exc}") from exc


def run_slice(
    request: SliceRequest,
    *,
    studio: Path | None = None,
    timeout_s: float = 180,
) -> dict[str, Any]:
    binary = studio or find_slicer(request.slicer)
    plan = slice_plan(request, studio=binary)
    plan["dry_run"] = False
    cleanup: Path | None = None
    if request.slicer == "orca" and _windows_slicer(binary, request.slicer):
        request, cleanup = _stage_windows_request(request, binary)
        plan["request"] = _request_dict(request)
    try:
        if request.slicer == "orca":
            # OrcaSlicer's CLI resolves presets against a bundle under the datadir.
            (request.datadir / "system").mkdir(parents=True, exist_ok=True)
        request.datadir.mkdir(parents=True, exist_ok=True)
        request.output_dir.mkdir(parents=True, exist_ok=True)
        request.output_3mf.parent.mkdir(parents=True, exist_ok=True)
        project = project_3mf_path(request)
        project.parent.mkdir(parents=True, exist_ok=True)

        # Existing exports are never evidence of this invocation's success. Keep
        # both stages private until both new archives have passed validation.
        with tempfile.TemporaryDirectory(dir=request.output_dir, prefix=".print3d-") as temporary:
            staging = Path(temporary)
            project_dir, slice_dir = staging / "project", staging / "slice"
            project_dir.mkdir()
            slice_dir.mkdir()
            exported_project = project_dir / project.name
            exported = slice_dir / request.output_3mf.name
            project_request = replace(request, output_dir=project_dir, output_project_3mf=exported_project)
            slice_request = replace(request, output_dir=slice_dir, output_3mf=exported)

            project_cmd = build_project_command(binary, project_request)
            plan["executed_project_command"] = project_cmd
            project_result = _run(project_cmd, timeout_s)
            _require_file(exported_project, project_result, "project export")
            _validate_archive(exported_project, "project export")

            # Slice the STL, not the project 3mf. --load-settings on 3mf input has
            # segfaulted Studio CLI (bambulab/BambuStudio#10402).
            slice_cmd = build_slice_command(binary, slice_request, input_path=request.input_mesh)
            plan["executed_command"] = slice_cmd
            slice_result = _run(slice_cmd, timeout_s)
            _require_file(exported, slice_result, "slice")
            _validate_archive(exported, "slice", sliced=True)

            # Each file is replaced atomically. The pair is not a filesystem
            # transaction; the pipeline marks publication failures as failed runs.
            _publish(exported_project, project)
            _publish(exported, request.output_3mf)

        plan["returncode"] = slice_result.returncode
        plan["stdout"] = slice_result.stdout
        plan["stderr"] = slice_result.stderr
        plan["output_3mf"] = str(request.output_3mf)
        plan["output_project_3mf"] = str(project)
        plan["output_size_bytes"] = request.output_3mf.stat().st_size
        plan["project_size_bytes"] = project.stat().st_size
        return plan
    finally:
        if cleanup is not None:
            shutil.rmtree(cleanup, ignore_errors=True)
