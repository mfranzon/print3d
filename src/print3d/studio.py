"""Slicer CLI wrapper. Isolated --datadir, dry-run first.

The command line of ElegooSlicer (an OrcaSlicer fork) is flag-compatible with
Bambu Studio's, so one wrapper drives both. PrusaSlicer uses its own CLI flags
(--load, --export-3mf, --export-gcode, --merge) and produces an editable .3mf
plus plain-text .gcode. The request names which slicer to run from the
printer's presets: each slicer only reads its own vendor's profiles, so there
is no falling back from one to the other.
"""

from __future__ import annotations

import glob
import os
import platform
import re
import shutil
import subprocess
import tempfile
import uuid
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable

from print3d.app_version import macos_bundle_version, windows_file_version
from print3d.printers import SLICERS
from print3d.project import ProjectError, inspect_project
from print3d.repair_3mf import RepairError, repair_bambu_3mf
from print3d.windows import elegoo_locations, prusa_locations, studio_locations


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
    # PrusaSlicer options: multiple input STLs on one plate, --merge / --dont-arrange,
    # and a single flattened config (.json for 3.x, .ini for 2.x).
    input_meshes: tuple[Path, ...] = ()
    merge: bool = False
    dont_arrange: bool = False
    prusa_config: Path | None = None


_SEMVER_RE = re.compile(
    r"(\d+)\.(\d+)(?:\.(\d+))?(?:-([A-Za-z0-9]+(?:\.[A-Za-z0-9]+)*))?"
)


def _glob_version_key(path: Path) -> tuple[Any, ...]:
    """Sort versioned binaries/AppImages highest first, with releases above prereleases."""
    name = path.name
    match = _SEMVER_RE.search(name)
    natural = [(1, int(p)) if p.isdigit() else (0, p) for p in re.split(r"(\d+)", str(path))]
    if not match:
        return (0, (0, 0, 0), 0, (), natural)
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)
    prerelease = match.group(4)
    is_release = 0 if prerelease else 1
    pre_key = (
        tuple((1, int(p)) if p.isdigit() else (0, p.lower()) for p in re.split(r"(\d+)", prerelease))
        if prerelease
        else ()
    )
    return (1, (major, minor, patch), is_release, pre_key, natural)


def _first_file(candidates: Iterable[str | Path]) -> Path | None:
    for candidate in candidates:
        path = Path(candidate).expanduser()
        if "*" in str(path):
            pattern = "*".join(glob.escape(part) for part in str(path).split("*"))
            matches = sorted(
                (Path(match) for match in glob.glob(pattern)),
                key=_glob_version_key,
                reverse=True,
            )
            for match in matches:
                if match.is_file():
                    return match.resolve()
            continue
        if path.is_file():
            return path.resolve()
    return None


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


def find_prusa(search_path: str | None = None) -> Path:
    env = os.environ.get("PRUSA_SLICER_BIN", "").strip()
    candidates: list[str | Path] = []
    if env:
        candidates.append(env)
    # Prefer the console wrapper on Windows before the GUI executable.
    for name in (
        "prusa-slicer-console",
        "prusa-slicer-console.exe",
        "prusa-slicer",
        "prusaslicer",
        "prusa-slicer.exe",
    ):
        if which := shutil.which(name, path=search_path):
            candidates.append(which)
            break
    candidates.extend(
        [
            "/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
            "~/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
            "/Applications/Original Prusa Drivers/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
            "/var/lib/flatpak/exports/bin/com.prusa3d.PrusaSlicer",
            "~/.local/share/flatpak/exports/bin/com.prusa3d.PrusaSlicer",
            "/opt/homebrew/bin/prusa-slicer",
            "/usr/local/bin/prusa-slicer",
            "/usr/bin/prusa-slicer",
            "~/Applications/PrusaSlicer*.AppImage",
            "/opt/PrusaSlicer*/prusa-slicer",
        ]
    )
    found = _first_file(candidates) or _first_file(prusa_locations())
    if found:
        return found
    raise StudioError(
        "PrusaSlicer CLI not found. Install PrusaSlicer or set PRUSA_SLICER_BIN."
    )


def find_slicer(slicer: str = "bambu", search_path: str | None = None) -> Path:
    """The CLI of `slicer` (a key of printers.SLICERS)."""
    if slicer == "elegoo":
        return find_elegoo(search_path)
    if slicer == "prusa":
        return find_prusa(search_path)
    if slicer == "bambu":
        return find_studio(search_path)
    raise StudioError(f"Unknown slicer {slicer!r}; print3d drives {', '.join(SLICERS)}.")


_PRUSA_MAJOR_CACHE: dict[tuple[str, int], int | None] = {}
_PRUSA_VERSION_RE = re.compile(
    r"Prusa\s*Slicer[ \t-]+(?:version[ \t]+)?v?(\d+)\.\d+", re.IGNORECASE
)


def clear_prusa_version_cache() -> None:
    """Reset the cached PrusaSlicer major-version lookups (primarily for tests)."""
    _PRUSA_MAJOR_CACHE.clear()


def _probe_prusa_help(binary_str: str) -> str:
    # PrusaSlicer 2.x rejects `--version` while both 2.x and 3.x print the
    # `PrusaSlicer-<ver>` banner on `--help`. Use temp files so helper children
    # inheriting stdout/stderr cannot hold pipes open past exit.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        subprocess.run(
            [binary_str, "--help"],
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            timeout=5,
            check=False,
        )
        stdout.seek(0)
        stderr.seek(0)
        return (
            stdout.read(65536).decode("utf-8", errors="replace")
            + "\n"
            + stderr.read(65536).decode("utf-8", errors="replace")
        )


def prusa_major_version(binary: Path) -> int | None:
    """Best-effort major version (2 or 3) for a PrusaSlicer binary, without failing."""
    try:
        st = binary.stat()
    except OSError:
        return None
    key = (str(binary), st.st_mtime_ns)
    if key in _PRUSA_MAJOR_CACHE:
        return _PRUSA_MAJOR_CACHE[key]

    system = platform.system()
    if system in ("Windows", "Darwin"):
        reader = windows_file_version if system == "Windows" else macos_bundle_version
        try:
            meta = reader(str(binary))
        except (OSError, ValueError):
            meta = None
        if meta and (match := re.match(r"(\d+)\.", meta)):
            major = int(match.group(1))
            _PRUSA_MAJOR_CACHE[key] = major
            return major

    try:
        output = _probe_prusa_help(str(binary))
    except subprocess.TimeoutExpired:
        # Do not cache transient timeouts permanently.
        return None
    except OSError:
        _PRUSA_MAJOR_CACHE[key] = None
        return None

    match = _PRUSA_VERSION_RE.search(output)
    major = int(match.group(1)) if match else None
    _PRUSA_MAJOR_CACHE[key] = major
    return major


def select_prusa_config(config_or_dir: Path, binary: Path | None = None) -> Path:
    """Pick the PrusaSlicer config format matching `binary` (.json for 3.x, .ini for 2.x)."""
    if config_or_dir.is_dir():
        json_path = config_or_dir / "config.json"
        ini_path = config_or_dir / "config.ini"
    elif config_or_dir.suffix.lower() in (".json", ".ini"):
        json_path = config_or_dir.with_suffix(".json")
        ini_path = config_or_dir.with_suffix(".ini")
    else:
        return config_or_dir
    major = prusa_major_version(binary) if binary is not None else None
    if major is not None and major < 3 and ini_path.is_file():
        return ini_path
    if json_path.is_file():
        return json_path
    if ini_path.is_file():
        return ini_path
    return config_or_dir


def _common_prefix(studio: Path, request: SliceRequest) -> list[str]:
    filaments = ";".join(str(path.resolve()) for path in request.filaments)
    settings = f"{request.machine.resolve()};{request.process.resolve()}"
    command = [
        str(studio),
        "--datadir",
        str(request.datadir.resolve()),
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
            str(request.output_dir.resolve()),
        ]
    )
    return command


def _models(request: SliceRequest, input_path: Path | None = None) -> list[str]:
    if request.assemble_list is not None:
        return ["--load-assemble-list", str(request.assemble_list.resolve())]
    return [str((input_path or request.input_mesh).resolve())]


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
    name = request.output_3mf.name
    if name.endswith(".gcode.3mf"):
        return request.output_dir / name.replace(".gcode.3mf", ".3mf")
    if name.endswith(".gcode"):
        return request.output_dir / (name[: -len(".gcode")] + ".3mf")
    return request.output_dir / name


def _prusa_models(request: SliceRequest, input_path: Path | None = None) -> list[str]:
    if request.input_meshes:
        return [str(path.resolve()) for path in request.input_meshes]
    return [str((input_path or request.input_mesh).resolve())]


def _prusa_prefix(studio: Path, request: SliceRequest, models: list[str]) -> list[str]:
    config = select_prusa_config(request.prusa_config or request.machine, studio)
    command = [
        str(studio),
        "--datadir",
        str(request.datadir.resolve()),
        "--load",
        str(config.resolve()),
    ]
    # Without --merge, PrusaSlicer CLI slices each STL as a separate project
    # and overwrites --output with the last file. With --merge (and without
    # --dont-arrange), PrusaSlicer arranges all models side-by-side on one bed.
    if request.merge or len(models) > 1:
        command.append("--merge")
    if request.dont_arrange or not request.arrange:
        command.append("--dont-arrange")
    if request.ensure_on_bed:
        command.append("--ensure-on-bed")
    return command


def build_project_command(studio: Path, request: SliceRequest) -> list[str]:
    """Export an unsliced slicer project. File > Open this in the GUI."""
    if request.slicer == "prusa":
        models = _prusa_models(request)
        command = _prusa_prefix(studio, request, models)
        command.extend(["--export-3mf", "--output", str(project_3mf_path(request).resolve())])
        command.extend(models)
        return command
    command = _common_prefix(studio, request)
    command.extend(["--export-3mf", project_3mf_path(request).name])
    command.extend(_models(request))
    return command


def build_slice_command(studio: Path, request: SliceRequest, *, input_path: Path | None = None) -> list[str]:
    if request.slicer == "prusa":
        models = _prusa_models(request, input_path)
        command = _prusa_prefix(studio, request, models)
        command.extend(["--export-gcode", "--output", str(request.output_3mf.resolve())])
        command.extend(models)
        return command
    command = _common_prefix(studio, request)
    command.extend(
        [
            "--slice",
            str(request.slice_plate),
            "--export-3mf",
            request.output_3mf.name,
        ]
    )
    command.extend(_models(request, input_path))
    return command


def _request_dict(request: SliceRequest, *, studio: Path | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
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
    if request.slicer == "prusa":
        selected = select_prusa_config(request.prusa_config or request.machine, studio)
        payload["prusa_config"] = str(selected)
        if request.input_meshes:
            payload["input_meshes"] = [str(path) for path in request.input_meshes]
    return payload


def slice_plan(request: SliceRequest, *, studio: Path | None = None) -> dict[str, Any]:
    if project_3mf_path(request).resolve() == request.output_3mf.resolve():
        raise StudioError("Editable and sliced projects must have different output paths.")
    binary = studio
    if binary is None:
        # A plan is only a preview; name the binary even when it is not installed.
        try:
            binary = find_slicer(request.slicer)
        except StudioError:
            placeholders = {"elegoo": "elegoo-slicer", "prusa": "prusa-slicer", "bambu": "bambu-studio"}
            binary = Path(placeholders.get(request.slicer, "bambu-studio"))
    name = SLICERS[request.slicer]
    note = (
        f"Open the .3mf in {name} File > Open to inspect or adjust settings, or print the .gcode directly."
        if request.slicer == "prusa"
        else f"Open the .3mf (not .gcode.3mf) in {name} File > Open. "
        ".gcode.3mf is a sliced print job and the Prepare tab reports no geometry."
    )
    return {
        "dry_run": True,
        "studio": str(binary),
        "slicer": name,
        "project_command": build_project_command(binary, request),
        "command": build_slice_command(binary, request),
        "request": _request_dict(request, studio=binary),
        "open_in_studio": str(project_3mf_path(request)),
        "note": note,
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


def _validate_prusa_3mf(path: Path) -> None:
    with zipfile.ZipFile(path) as archive:
        bad = archive.testzip()
        if bad is not None:
            raise ProjectError(f"{path} has a corrupt zip member: {bad}")
        names = archive.namelist()
        model_members = [
            name for name in names if name == "3D/3dmodel.model" or name.startswith("3D/Objects/")
        ]
        if not model_members or not any(archive.getinfo(m).file_size > 0 for m in model_members):
            raise ProjectError(f"{path} has no 3D model members")
        config_members = [
            name
            for name in names
            if name
            in (
                "Metadata/PrusaSlicer3_project.json",
                "Metadata/Slic3r_PE.config",
                "Metadata/Slic3r_PE_model.config",
            )
        ]
        if not config_members or not any(archive.getinfo(m).file_size > 0 for m in config_members):
            raise ProjectError(f"{path} has no PrusaSlicer project configuration metadata")


def _validate_archive(
    path: Path, label: str, *, sliced: bool = False, slicer: str = "bambu"
) -> None:
    try:
        if slicer == "prusa":
            if sliced:
                inspect_project(path)
            else:
                _validate_prusa_3mf(path)
            return
        repair_bambu_3mf(path)
        if sliced:
            inspection = inspect_project(path)
            if any(plate["md5_ok"] is False for plate in inspection["plates"]):
                raise StudioError("Slicer output has an invalid G-code checksum.")
    except (zipfile.BadZipFile, RepairError, ProjectError) as exc:
        kind = "output" if slicer == "prusa" and sliced else "archive"
        raise StudioError(f"Slicer {label} produced an invalid {kind}: {exc}") from exc


def run_slice(
    request: SliceRequest,
    *,
    studio: Path | None = None,
    timeout_s: float = 180,
) -> dict[str, Any]:
    binary = studio or find_slicer(request.slicer)
    plan = slice_plan(request, studio=binary)
    plan["dry_run"] = False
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
        _validate_archive(exported_project, "project export", slicer=request.slicer)

        # Slice the STL, not the project 3mf. --load-settings on 3mf input has
        # segfaulted Studio CLI (bambulab/BambuStudio#10402).
        slice_cmd = build_slice_command(binary, slice_request, input_path=request.input_mesh)
        plan["executed_command"] = slice_cmd
        slice_result = _run(slice_cmd, timeout_s)
        _require_file(exported, slice_result, "slice")
        _validate_archive(exported, "slice", sliced=True, slicer=request.slicer)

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
