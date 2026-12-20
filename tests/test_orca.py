"""OrcaSlicer as a third slicer vendor: a configured printer, flattened before use."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from print3d import flatten as F
from print3d import printers as P
from print3d import studio as S


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _orca_tree(tmp_path: Path, *, with_strangers: bool = False) -> Path:
    """One OrcaSlicer profile tree, with file names deliberately unlike preset names."""
    root = tmp_path / "orca-profiles"
    _write_json(
        root / "OrcaSlicer" / "machine" / "machine-a.json",
        {
            "name": "Printer 0.4 nozzle",
            "printer_model": "Printer",
            "nozzle_diameter": ["0.4"],
            "printable_area": ["0x0", "220x0", "220x220", "0x220"],
            "printable_height": 250,
        },
    )
    # `inherits` names a preset, never a file: this resolves only when the
    # index is keyed by the `name` field.
    _write_json(
        root / "OrcaSlicer" / "process" / "base.json",
        {"name": "base-process", "layer_height": "0.2"},
    )
    _write_json(
        root / "OrcaSlicer" / "process" / "process-a.json",
        {
            "name": "0.20mm Standard @Printer",
            "inherits": "base-process",
            "enable_support": "0",
        },
    )
    _write_json(
        root / "OrcaSlicer" / "filament" / "filament-a.json",
        {
            "name": "Generic PLA @Printer",
            "filament_settings_id": ["Generic PLA"],
            "filament_cost": 20,
        },
    )
    if with_strangers:
        # Same preset names outside the selected vendor tree must be ignored.
        _write_json(
            root / "user" / "backup" / "process" / "process-a.json",
            {"name": "0.20mm Standard @Printer", "layer_height": "9.9"},
        )
        _write_json(
            root / "OtherVendor" / "filament" / "filament-a.json",
            {"name": "Generic PLA @Printer", "filament_cost": 999},
        )
    return root


def _real_orca_tree(tmp_path: Path) -> Path:
    """A tree shaped like a stock install: system/<Vendor>/ and user/<id>/."""
    root = tmp_path / "orca-install"
    # Selected vendor (Geeetech) is a real folder; the default "OrcaSlicer" is not.
    _write_json(
        root / "system" / "Geeetech" / "machine" / "a30.json",
        {
            "name": "Geeetech A30 0.6 nozzle",
            "printer_model": "Geeetech A30",
            "nozzle_diameter": ["0.6"],
            "printable_area": ["0x0", "300x0", "300x300", "0x300"],
            "printable_height": 400,
        },
    )
    _write_json(
        root / "system" / "Geeetech" / "process" / "p.json",
        {
            "name": "0.28mm @Geeetech A30",
            "inherits": "base-process",
            "layer_height": "0.28",
            "enable_support": "0",
        },
    )
    # Cross-vendor parent: stock filament/process presets inherit from the
    # shared library, which lives in another system/<Vendor>/ tree.
    _write_json(
        root / "system" / "OrcaFilamentLibrary" / "process" / "base.json",
        {"name": "base-process", "layer_height": "0.2", "travel_speed": "150"},
    )
    _write_json(
        root / "system" / "OrcaFilamentLibrary" / "filament" / "base.json",
        {"name": "@System PLA", "filament_cost": 20, "filament_type": "PLA"},
    )
    _write_json(
        root / "system" / "Geeetech" / "filament" / "f.json",
        {"name": "PLA @Geeetech A30", "inherits": "@System PLA", "filament_cost": 22},
    )
    # User presets live under user/<id>, not user/<vendor>.
    _write_json(
        root / "user" / "61dd0422-example" / "process" / "custom.json",
        {"name": "Custom Process", "inherits": "0.28mm @Geeetech A30"},
    )
    return root


def test_slicers_register_orca():
    assert P.SLICERS["orca"] == "OrcaSlicer"
    # Configured, not pinned: no committed folder, so it is not in PRESETS.
    assert "orca-0.4" in P.all_presets()
    assert "orca-0.4" not in P.PRESETS
    assert P.all_presets()["orca-0.4"].slicer == "orca"
    assert P.all_presets()["orca-0.4"].vendor == "OrcaSlicer"


def test_configured_orca_presets_are_read_on_demand(monkeypatch):
    for name in (P.ORCA_MACHINE_ENV, P.ORCA_PROCESS_ENV, P.ORCA_FILAMENT_ENV, P.ORCA_VENDOR_ENV):
        monkeypatch.delenv(name, raising=False)
    assert P.configured_presets()["orca-0.4"].machine == ""

    monkeypatch.setenv(P.ORCA_MACHINE_ENV, "  Printer 0.4 nozzle  ")
    monkeypatch.setenv(P.ORCA_VENDOR_ENV, "61dd0422-example")
    presets = P.configured_presets()["orca-0.4"]
    assert presets.machine == "Printer 0.4 nozzle"
    assert presets.vendor == "61dd0422-example"


def test_find_orca_env(tmp_path, monkeypatch):
    exe = tmp_path / "orca-slicer"
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("ORCA_SLICER_PATH", str(exe))
    assert S.find_orca() == exe.resolve()
    assert S.find_slicer("orca") == exe.resolve()


def test_detect_profiles_root_orca(tmp_path, monkeypatch):
    root = _orca_tree(tmp_path)
    monkeypatch.setenv("ORCA_PROFILES_DIR", str(root))
    assert F.detect_profiles_root(vendor="OrcaSlicer") == root
    assert F.detect_profiles_root(vendor="OrcaSlicer", slicer="orca") == root


def test_build_name_index_orca(tmp_path):
    root = _orca_tree(tmp_path, with_strangers=True)
    index = F.build_name_index(root, "OrcaSlicer", slicer="orca")
    assert set(index) == {
        "Printer 0.4 nozzle",
        "base-process",
        "0.20mm Standard @Printer",
        "Generic PLA @Printer",
    }
    assert "process-a" not in index  # not the file stem
    flat = F.flatten_by_name("0.20mm Standard @Printer", index)
    assert flat["layer_height"] == "0.2"  # inherited by name
    assert flat["enable_support"] == "0"


def test_build_name_index_rejects_conflicting_duplicate_in_one_tree(tmp_path):
    root = _orca_tree(tmp_path)
    _write_json(
        root / "OrcaSlicer" / "process" / "process-b.json",
        {"name": "0.20mm Standard @Printer", "layer_height": "0.4"},
    )
    with pytest.raises(F.FlattenError, match="Two process presets"):
        F.build_name_index(root, "OrcaSlicer", slicer="orca")


def test_flatten_presets_orca(tmp_path, monkeypatch):
    root = _orca_tree(tmp_path)
    monkeypatch.setenv("ORCA_PROFILES_DIR", str(root))
    result = F.flatten_presets(
        output_dir=tmp_path / "flat",
        machine_leaf="Printer 0.4 nozzle",
        process_leaf="0.20mm Standard @Printer",
        filament_leaves=["Generic PLA @Printer"],
        vendor="OrcaSlicer",
        slicer="orca",
    )
    machine = json.loads(Path(result["machine_path"]).read_text(encoding="utf-8"))
    process = json.loads(Path(result["process_path"]).read_text(encoding="utf-8"))
    assert "inherits" not in machine  # OrcaSlicer CLI cannot resolve user inherits
    assert "inherits" not in process
    assert "inherits" not in json.loads(Path(result["filament_paths"][0]).read_text())
    assert "print3d_slicer" not in machine
    provenance = json.loads((Path(result["machine_path"]).parent / "provenance.json").read_text())
    assert provenance["slicer"] == "orca"
    assert P._slicer_for("orca-flat", machine, Path(result["machine_path"]).parent) == "orca"
    assert Path(result["process_path"]).is_file()
    assert Path(result["filament_paths"][0]).is_file()


def test_flatten_printer_orca_needs_names(tmp_path, monkeypatch):
    root = _orca_tree(tmp_path)
    monkeypatch.setenv("ORCA_PROFILES_DIR", str(root))
    with pytest.raises(F.FlattenError):
        F.flatten_printer("orca-0.4", output_dir=tmp_path / "out", profiles_root=root)


def test_configured_orca_flow_flatten_choose_slice(tmp_path, monkeypatch, cube_stl):
    """End to end: no pinned folder -> flatten -> choose -> slice for OrcaSlicer."""
    from print3d import paths as Paths
    from print3d.pipeline import run_job

    root = _orca_tree(tmp_path)
    profiles = tmp_path / "profiles"
    monkeypatch.setattr(P, "PROFILES", profiles)
    monkeypatch.setattr(Paths, "PROFILES", profiles)
    monkeypatch.setattr(P, "choice_path", lambda: tmp_path / "printer.json")
    monkeypatch.delenv(P.PRINTER_ENV, raising=False)
    monkeypatch.delenv(P.ORCA_VENDOR_ENV, raising=False)
    monkeypatch.setenv("ORCA_PROFILES_DIR", str(root))
    monkeypatch.setenv(P.ORCA_MACHINE_ENV, "Printer 0.4 nozzle")
    monkeypatch.setenv(P.ORCA_PROCESS_ENV, "0.20mm Standard @Printer")
    monkeypatch.setenv(P.ORCA_FILAMENT_ENV, "Generic PLA @Printer")

    assert "orca-0.4" not in P.available()
    with pytest.raises(ValueError, match="no presets"):
        P.choose_printer("orca-0.4")

    result = F.flatten_printer("orca-0.4", output_dir=profiles / "orca-0.4")
    assert "orca-0.4" in P.available()
    folder = profiles / "orca-0.4"
    machine = json.loads((folder / "machine.json").read_text())
    process = json.loads((folder / "process.json").read_text())
    filament = json.loads((folder / "filament.json").read_text())
    provenance = json.loads((folder / "provenance.json").read_text())
    assert machine["printer_settings_id"] == "Printer 0.4 nozzle"
    assert process["print_settings_id"] == "0.20mm Standard @Printer"
    assert filament["filament_settings_id"] == ["Generic PLA @Printer"]
    assert provenance["machine"] == "Printer 0.4 nozzle"
    assert all(flat["from"] == "User" and "include" not in flat for flat in (machine, process, filament))

    info = P.printer_info("orca-0.4")
    assert (info.slicer, info.slicer_name) == ("orca", "OrcaSlicer")
    assert (info.nozzle_mm, info.layer_mm) == (0.4, 0.2)
    P.choose_printer("orca-0.4")
    assert P.active_printer() == "orca-0.4"

    report = run_job("a cube", mesh=cube_stl, execute=False, jobs_dir=tmp_path / "jobs")
    plan = report["slice_plan"]
    assert plan["slicer"] == "OrcaSlicer"
    assert Path(plan["request"]["machine"]) == folder / "machine.json"
    assert Path(plan["request"]["process"]) == folder / "process.json"


def test_real_orca_tree_resolves_cross_vendor_parents_and_user_layout(tmp_path, monkeypatch):
    root = _real_orca_tree(tmp_path)
    monkeypatch.delenv(P.ORCA_VENDOR_ENV, raising=False)
    monkeypatch.setenv("ORCA_PROFILES_DIR", str(root))
    assert F.detect_profiles_root(vendor="OrcaSlicer", slicer="orca") == root

    index = F.build_name_index(root, "OrcaSlicer", slicer="orca")
    process = F.flatten_by_name("0.28mm @Geeetech A30", index)
    assert process["layer_height"] == "0.28"  # leaf wins
    assert process["travel_speed"] == "150"  # parent from OrcaFilamentLibrary
    filament = F.flatten_by_name("PLA @Geeetech A30", index)
    assert filament["filament_cost"] == 22
    assert filament["filament_type"] == "PLA"  # @System parent
    user = F.flatten_by_name("Custom Process", index)  # user/<id>/ tree
    assert user["layer_height"] == "0.28"


def test_real_orca_tree_handles_missing_parents_and_cycles(tmp_path):
    root = _real_orca_tree(tmp_path)
    _write_json(
        root / "system" / "Geeetech" / "process" / "missing.json",
        {"name": "Orphan", "inherits": "No Such Parent"},
    )
    _write_json(root / "system" / "Geeetech" / "process" / "cyc1.json", {"name": "A", "inherits": "B"})
    _write_json(root / "system" / "Geeetech" / "process" / "cyc2.json", {"name": "B", "inherits": "A"})
    index = F.build_name_index(root, "OrcaSlicer", slicer="orca")
    with pytest.raises(F.FlattenError, match="not found"):
        F.flatten_by_name("Orphan", index)
    with pytest.raises(F.FlattenError, match="cycle"):
        F.flatten_by_name("A", index)


def test_orca_precedence_selected_vendor_wins_over_library(tmp_path):
    root = _real_orca_tree(tmp_path)
    _write_json(
        root / "OrcaSlicer" / "process" / "override.json",
        {"name": "base-process", "layer_height": "0.30"},
    )
    index = F.build_name_index(root, "OrcaSlicer", slicer="orca")
    assert F.flatten_by_name("base-process", index)["layer_height"] == "0.30"


def test_bambu_and_elegoo_index_keep_first_wins(tmp_path):
    """The strict duplicate rule is Orca-only; the other vendors are unchanged."""
    for vendor, slicer in (("BBL", "bambu"), ("Elegoo", "elegoo")):
        root = tmp_path / slicer
        _write_json(root / vendor / "process" / "a.json", {"name": "Same", "layer_height": "0.2"})
        _write_json(root / vendor / "process" / "b.json", {"name": "Same", "layer_height": "0.4"})
        index = F.build_name_index(root, vendor, slicer=slicer)
        assert index["Same"]["layer_height"] == "0.2"


def test_only_one_orca_binary_env_var(tmp_path, monkeypatch):
    from print3d.studio import StudioError

    legacy = tmp_path / "orca-slicer"
    legacy.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.delenv("ORCA_SLICER_PATH", raising=False)
    monkeypatch.setenv("ORCA_SLICER_BIN", str(legacy))
    assert S.find_orca() != legacy.resolve()  # legacy name is ignored
    monkeypatch.setenv("ORCA_SLICER_PATH", str(legacy))
    assert S.find_orca() == legacy.resolve()


def test_orca_macos_locations_are_searched(monkeypatch):
    from print3d.studio import StudioError

    seen: list[str] = []

    def fake_first(candidates):
        seen.extend(str(candidate) for candidate in candidates)
        return None

    monkeypatch.setattr(S, "_first_file", fake_first)
    monkeypatch.delenv("ORCA_SLICER_PATH", raising=False)
    with pytest.raises(StudioError):
        S.find_orca()
    assert any("/Applications/OrcaSlicer.app/Contents/MacOS" in path for path in seen)

    root = Path("/Applications/OrcaSlicer.app/Contents/Resources/profiles")
    monkeypatch.setattr(F, "_orca_root_ok", lambda path: path == root)
    monkeypatch.delenv("ORCA_PROFILES_DIR", raising=False)
    assert F.detect_profiles_root(vendor="OrcaSlicer", slicer="orca") == root
