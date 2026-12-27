"""SolidCraft (`solidcraft-cli`) opt-in CAD engine tests."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from print3d import cli, dfm, doctor, handoff, mcp_server, pipeline, solidcraft
from print3d.fits import DEFAULT_CLEARANCE_MM, fit_advice
from print3d.mcp_server import guide

try:
    # Read at import: conftest clears SOLIDCRAFT_CLI_BIN for each test.
    LIVE_BIN = solidcraft.find_solidcraft()
except solidcraft.SolidCraftError:
    LIVE_BIN = None
live = pytest.mark.skipif(LIVE_BIN is None, reason="solidcraft-cli is not installed")


def _make_exec(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    if sys.platform != "win32":
        path.chmod(0o755)
    return path


def _box_stl(path: Path, x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> Path:
    corners = [
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]
    quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (3, 0, 4, 7)]
    lines = ["solid box"]
    for a, b, c, d in quads:
        for tri in ((a, b, c), (a, c, d)):
            lines += ["  facet normal 0 0 0", "    outer loop"]
            lines += [f"      vertex {corners[i][0]:g} {corners[i][1]:g} {corners[i][2]:g}" for i in tri]
            lines += ["    endloop", "  endfacet"]
    lines.append("endsolid box")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


def _fake_png(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Minimal valid 1x1 PNG header/bytes.
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00"
        b"\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    return path


def test_find_solidcraft_env_path_local_bin_and_absent(tmp_path, monkeypatch):
    real_is_file = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda p: p.is_relative_to(tmp_path) and real_is_file(p))
    monkeypatch.setattr(solidcraft.shutil, "which", lambda *a, **kw: None)
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

    # 0. Absent everywhere raises a clear error.
    with pytest.raises(solidcraft.SolidCraftError, match="SolidCraft CLI not found"):
        solidcraft.find_solidcraft(search_path="")

    # 1. Invalid SOLIDCRAFT_CLI_BIN raises explicitly.
    monkeypatch.setenv(solidcraft.SOLIDCRAFT_ENV, str(tmp_path / "missing"))
    with pytest.raises(solidcraft.SolidCraftError, match="not a file"):
        solidcraft.find_solidcraft(search_path="")

    # 1b. Non-executable SOLIDCRAFT_CLI_BIN raises on POSIX.
    if sys.platform != "win32":
        non_exec = tmp_path / "custom" / "noexec"
        non_exec.parent.mkdir(parents=True)
        non_exec.write_text("", encoding="utf-8")
        non_exec.chmod(0o644)
        monkeypatch.setenv(solidcraft.SOLIDCRAFT_ENV, str(non_exec))
        with pytest.raises(solidcraft.SolidCraftError, match="not executable"):
            solidcraft.find_solidcraft(search_path="")

    # 2. Valid SOLIDCRAFT_CLI_BIN wins.
    env_bin = _make_exec(tmp_path / "custom" / "solidcraft-cli")
    monkeypatch.setenv(solidcraft.SOLIDCRAFT_ENV, str(env_bin))
    assert solidcraft.find_solidcraft(search_path="") == env_bin.resolve()
    monkeypatch.delenv(solidcraft.SOLIDCRAFT_ENV)

    # 3. ~/.local/bin/solidcraft-cli fallback (skips non-executable on POSIX).
    local_bin_name = "solidcraft-cli.exe" if sys.platform == "win32" else "solidcraft-cli"
    local_bin = home / ".local" / "bin" / local_bin_name
    local_bin.parent.mkdir(parents=True)
    local_bin.write_text("", encoding="utf-8")
    if sys.platform != "win32":
        local_bin.chmod(0o644)
        with pytest.raises(solidcraft.SolidCraftError, match="SolidCraft CLI not found"):
            solidcraft.find_solidcraft(search_path="")
        local_bin.chmod(0o755)
    assert solidcraft.find_solidcraft(search_path="") == local_bin.resolve()

    # 4. PATH wins over ~/.local/bin and receives search_path.
    on_path = _make_exec(tmp_path / "path" / "solidcraft-cli")
    seen_which_paths: list[str | None] = []

    def fake_which(name, *, path=None):
        seen_which_paths.append(path)
        return str(on_path) if name == "solidcraft-cli" else None

    monkeypatch.setattr(solidcraft.shutil, "which", fake_which)
    assert solidcraft.find_solidcraft(search_path="custom") == on_path.resolve()
    assert seen_which_paths == ["custom"]


def test_find_solidcraft_windows_candidates(tmp_path, monkeypatch):
    real_is_file = Path.is_file
    monkeypatch.setattr(solidcraft.sys, "platform", "win32")
    monkeypatch.setattr(Path, "is_file", lambda p: p.is_relative_to(tmp_path) and real_is_file(p))
    monkeypatch.setattr(solidcraft.shutil, "which", lambda *a, **kw: None)
    monkeypatch.setattr(solidcraft, "program_files_dirs", lambda: [tmp_path / "ProgramFiles"])
    monkeypatch.setenv("HOME", str(tmp_path / "empty_home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "empty_home"))

    pf_exe = tmp_path / "ProgramFiles" / "SolidCraft" / "solidcraft-cli.exe"
    pf_exe.parent.mkdir(parents=True)
    pf_exe.write_bytes(b"MZ")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert solidcraft.find_solidcraft(search_path="") == pf_exe.resolve()

    local_exe = tmp_path / "LocalAppData" / "Programs" / "SolidCraft" / "solidcraft-cli.exe"
    local_exe.parent.mkdir(parents=True)
    local_exe.write_bytes(b"MZ")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    assert solidcraft.find_solidcraft(search_path="") == local_exe.resolve()


def test_solidcraft_version_parses_and_handles_failures(tmp_path, monkeypatch):
    fake_bin = tmp_path / "solidcraft-cli"

    def make_fake_run(returncode: int, stdout_bytes: bytes, stderr_bytes: bytes = b""):
        def _run(cmd, *, stdin, stdout, stderr, timeout, check):
            stdout.write(stdout_bytes)
            stderr.write(stderr_bytes)
            return subprocess.CompletedProcess(cmd, returncode)

        return _run

    monkeypatch.setattr(solidcraft.subprocess, "run", make_fake_run(0, b"solidcraft-cli 0.65.0\n"))
    assert solidcraft.solidcraft_version(fake_bin) == "0.65.0"

    monkeypatch.setattr(solidcraft.subprocess, "run", make_fake_run(0, b"solidcraft-cli version v0.66.0-beta.1\n"))
    assert solidcraft.solidcraft_version(fake_bin) == "0.66.0-beta.1"

    monkeypatch.setattr(solidcraft.subprocess, "run", make_fake_run(0, b"unknown banner\n"))
    assert solidcraft.solidcraft_version(fake_bin) is None

    monkeypatch.setattr(solidcraft.subprocess, "run", make_fake_run(2, b"", b"boom stderr"))
    with pytest.raises(solidcraft.SolidCraftError, match="exited 2.*boom stderr"):
        solidcraft.solidcraft_version(fake_bin)

    def raise_timeout(*a, **kw):
        raise subprocess.TimeoutExpired(["solidcraft-cli", "--version"], 5)

    monkeypatch.setattr(solidcraft.subprocess, "run", raise_timeout)
    with pytest.raises(solidcraft.SolidCraftError, match="Could not run"):
        solidcraft.solidcraft_version(fake_bin)


def test_parse_param_overrides_and_build_param_args_validation():
    assert solidcraft.parse_param_overrides(
        ["wall=2.4 mm", "screw_pilot_d = 3.2 mm", "wall=3.0 mm"]
    ) == {
        "wall": "3.0 mm",
        "screw_pilot_d": "3.2 mm",
    }
    for bad in (
        ["no_equals"],
        ["=10 mm"],
        ["width="],
        ["--out=evil.stl"],
        ["-x=1 mm"],
        ["bad name=1 mm"],
        ["123bad=1 mm"],
        ["wall=1 mm\n--evil"],
    ):
        with pytest.raises(solidcraft.SolidCraftError, match="Invalid --param"):
            solidcraft.parse_param_overrides(bad)

    # _build_param_args enforces the same guard for MCP / Python callers.
    for bad_dict in ({"": "1 mm"}, {"wall": "   "}, {"--flag": "1 mm"}, {"wall": "1\n2"}):
        with pytest.raises(solidcraft.SolidCraftError, match="Invalid --param"):
            solidcraft._build_param_args(None, None, bad_dict)

    # Brief floats avoid scientific notation (e.g. 5e-05 -> 0.00005).
    script_data = {
        "commands": [
            {"command": "parameters.add", "params": {"name": "fit_press", "expression": "0.05 mm"}},
            {"command": "parameters.add", "params": {"name": "size_w", "expression": "10 mm"}},
        ]
    }
    args = solidcraft._build_param_args(
        script_data,
        {"size_mm": [1000000.0, 20.0, 10.0], "fit": {"press": 0.00005}},
        None,
    )
    assert "fit_press=0.00005 mm" in args
    assert "size_w=1000000 mm" in args


def test_binary_stl_header_and_asymmetric_rotation_and_empty_stl(tmp_path):
    src = _box_stl(tmp_path / "asym.stl", 10, 20, 5, 20, 40, 35)  # 10 x 20 x 30
    dst = tmp_path / "placed.stl"
    _, size = solidcraft._place_on_bed_stl(src, dst, rotate_deg=(90.0, 0.0, 0.0))

    raw_bytes = dst.read_bytes()
    assert not raw_bytes[:5].lower().startswith(b"solid")
    assert size == pytest.approx([10.0, 30.0, 20.0], abs=1e-4)

    tris = dfm.read_stl(dst)
    xs = [v[0] for t in tris for v in t]
    ys = [v[1] for t in tris for v in t]
    zs = [v[2] for t in tris for v in t]
    assert min(zs) == pytest.approx(0.0, abs=1e-4)
    assert (min(xs) + max(xs)) / 2.0 == pytest.approx(0.0, abs=1e-4)
    assert (min(ys) + max(ys)) / 2.0 == pytest.approx(0.0, abs=1e-4)

    # Empty ASCII STL raises SolidCraftError instead of uncaught ValueError.
    empty = tmp_path / "empty.stl"
    empty.write_text("solid empty\nendsolid empty\n", encoding="ascii")
    with pytest.raises(solidcraft.SolidCraftError):
        solidcraft._place_on_bed_stl(empty, tmp_path / "out.stl")


def test_bbox_gap_distinguishes_nested_overlap_touch_and_clearance():
    # Nested/interlocking AABBs -> unmeasured (False, None, 0.0), not false contact!
    assert solidcraft._bbox_gap(
        {"min": [-20, -20, 0], "max": [20, 20, 15]},
        {"min": [-18, -18, 10], "max": [18, 18, 25]},
    ) == (False, None, 0.0)
    # Boundary touch without nesting -> contact=True.
    assert solidcraft._bbox_gap(
        {"min": [-10, -10, 0], "max": [10, 10, 10]},
        {"min": [-10, -10, 10], "max": [10, 10, 20]},
    ) == (True, None, 0.0)
    # Small clearance -> measured clearance_mm.
    assert solidcraft._bbox_gap(
        {"min": [-10, -10, 0], "max": [10, 10, 10]},
        {"min": [-10, -10, 10.2], "max": [10, 10, 20.2]},
    ) == (False, 0.2, 0.0)
    # Malformed bbox -> safe unmeasured fallback.
    assert solidcraft._bbox_gap({"min": [0, 0]}, {"min": [0, 0, 0], "max": [1, 1, 1]}) == (False, None, 0.0)


def test_scaffold_solidcraft_writes_valid_parametric_script(tmp_path):
    script = solidcraft.scaffold_solidcraft(
        tmp_path / "model.json", prompt="a small bracket", slug="small_bracket", size=(40.0, 20.0, 10.0)
    )
    data = json.loads(script.read_text(encoding="utf-8"))
    assert isinstance(data["commands"], list)
    names = [c["params"]["name"] for c in data["commands"] if c["command"] == "parameters.add"]
    assert names == ["width", "depth", "height"]
    assert data["commands"][-1]["command"] == "solid.extrude"
    assert data["commands"][-1]["params"]["body_name"] == "small_bracket"


def test_run_solidcraft_single_body_places_on_bed_and_passes_params(tmp_path, monkeypatch):
    script = tmp_path / "knob.json"
    script.write_text(
        json.dumps(
            {
                "commands": [
                    {"command": "parameters.add", "params": {"name": "size_w", "expression": "20 mm", "unit": "mm"}},
                    {"command": "parameters.add", "params": {"name": "fit_slide", "expression": "0.2 mm", "unit": "mm"}},
                    {"command": "parameters.add", "params": {"name": "height", "expression": "10 mm", "unit": "mm"}},
                ]
            }
        ),
        encoding="utf-8",
    )
    fake_bin = _make_exec(tmp_path / "solidcraft-cli")
    monkeypatch.setattr(solidcraft, "solidcraft_version", lambda _: "0.65.0")
    seen_commands: list[list[str]] = []

    def fake_run(command, *, cwd, timeout):
        seen_commands.append(command)
        out_stl = Path(command[command.index("--out") + 1])
        save_sc = Path(command[command.index("--save") + 1])
        eval_json = Path(command[command.index("--json-out") + 1])
        _box_stl(out_stl, 10, 20, 5, 30, 40, 25)
        save_sc.write_bytes(b"SC-DESIGN")
        eval_json.write_text(
            json.dumps(
                {
                    "body_count": 1,
                    "bodies": [{"name": "knob", "volume_mm3": 8000.0, "closed": True}],
                }
            ),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, "", "assembly.stl: warning: test note\n")

    monkeypatch.setattr(solidcraft, "_run_solidcraft_cli", fake_run)
    out_mesh = tmp_path / "mesh" / "knob.stl"
    report = solidcraft.run_solidcraft_script(
        script,
        out_mesh,
        params={"size_mm": [30.0, 30.0, 12.0], "fit": {"slide": 0.15}},
        param_overrides={"height": "18 mm"},
        binary=fake_bin,
    )

    assert len(seen_commands) == 1
    cmd = seen_commands[0]
    param_pairs = [cmd[i + 1] for i, tok in enumerate(cmd) if tok == "--param"]
    assert "size_w=30 mm" in param_pairs
    assert "fit_slide=0.15 mm" in param_pairs
    assert "height=18 mm" in param_pairs
    assert report["solidcraft_version"] == "0.65.0"
    assert report["size_mm"] == [20.0, 20.0, 20.0]
    assert report["recentre_offset_mm"] == [-20.0, -30.0, -5.0]
    assert Path(report["design"]).is_file()
    assert not out_mesh.read_bytes()[:5].lower().startswith(b"solid")
    assert report["warnings"] == ["assembly.stl: warning: test note"]


def test_run_solidcraft_accepts_native_sc_input(tmp_path, monkeypatch):
    design = tmp_path / "part.sc"
    design.write_bytes(b"SC-NATIVE")
    fake_bin = _make_exec(tmp_path / "solidcraft-cli")
    monkeypatch.setattr(solidcraft, "solidcraft_version", lambda _: "0.65.0")
    seen_input: list[Path] = []

    def fake_run(command, *, cwd, timeout):
        seen_input.append(Path(command[2]))
        _box_stl(Path(command[command.index("--out") + 1]), 0, 0, 0, 10, 10, 10)
        Path(command[command.index("--save") + 1]).write_bytes(b"SC-OUT")
        Path(command[command.index("--json-out") + 1]).write_text(
            json.dumps({"bodies": [{"name": "block", "volume_mm3": 1000.0}]}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(solidcraft, "_run_solidcraft_cli", fake_run)
    report = solidcraft.run_solidcraft_script(
        design, tmp_path / "mesh" / "part.stl", param_overrides={"wall": "2 mm"}, binary=fake_bin
    )
    assert seen_input == [design.resolve()]
    assert report["part"] == "block"


def test_run_solidcraft_surfaces_structured_and_stderr_errors(tmp_path, monkeypatch):
    script = tmp_path / "broken.json"
    script.write_text(json.dumps({"commands": [{"command": "solid.extrude", "params": {}}]}), encoding="utf-8")
    fake_bin = _make_exec(tmp_path / "solidcraft-cli")
    monkeypatch.setattr(solidcraft, "solidcraft_version", lambda _: "0.65.0")

    def fail_structured(command, *, cwd, timeout):
        eval_json = Path(command[command.index("--json-out") + 1])
        eval_json.write_text(
            json.dumps({"error": {"step": 2, "command": "solid.extrude", "error": "missing sketch"}}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 1, "", "")

    monkeypatch.setattr(solidcraft, "_run_solidcraft_cli", fail_structured)
    with pytest.raises(solidcraft.SolidCraftError, match=r"step 2 \(solid\.extrude\): missing sketch"):
        solidcraft.run_solidcraft_script(script, tmp_path / "out.stl", binary=fake_bin)

    def fail_stderr(command, *, cwd, timeout):
        return subprocess.CompletedProcess(command, 1, "", "error: unknown parameter 'bogus'\n")

    monkeypatch.setattr(solidcraft, "_run_solidcraft_cli", fail_stderr)
    with pytest.raises(solidcraft.SolidCraftError, match="unknown parameter 'bogus'"):
        solidcraft.run_solidcraft_script(script, tmp_path / "out.stl", binary=fake_bin)

    # Missing --save output is also caught cleanly as SolidCraftError.
    def fail_missing_design(command, *, cwd, timeout):
        _box_stl(Path(command[command.index("--out") + 1]), 0, 0, 0, 10, 10, 10)
        Path(command[command.index("--json-out") + 1]).write_text(
            json.dumps({"bodies": [{"name": "x"}]}), encoding="utf-8"
        )
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(solidcraft, "_run_solidcraft_cli", fail_missing_design)
    with pytest.raises(solidcraft.SolidCraftError):
        solidcraft.run_solidcraft_script(script, tmp_path / "out.stl", binary=fake_bin)


def test_run_solidcraft_multibody_exports_per_body_stls_with_rotation_raw_names_and_fits(tmp_path, monkeypatch):
    script = tmp_path / "case.json"
    script.write_text(
        json.dumps(
            {
                "print3d": {
                    "parts": {
                        "Back Shell": {"color": "black", "plate": 1, "settings": {"wall_loops": 4}},
                        "Front_Shell": {"color": "red", "plate": 1, "rotate": [90, 0, 0]},
                    },
                    "fits": [{"a": "Back Shell", "b": "Front_Shell", "kind": "slide"}],
                },
                "commands": [
                    {"command": "parameters.add", "params": {"name": "wall", "expression": "2 mm", "unit": "mm"}},
                ],
            }
        ),
        encoding="utf-8",
    )
    fake_bin = _make_exec(tmp_path / "solidcraft-cli")
    monkeypatch.setattr(solidcraft, "solidcraft_version", lambda _: "0.65.0")
    calls: list[list[str]] = []

    def fake_run(command, *, cwd, timeout):
        calls.append(command)
        if "--in" not in command:
            sent = json.loads(Path(command[2]).read_text(encoding="utf-8"))
            assert "print3d" not in sent
            _box_stl(Path(command[command.index("--out") + 1]), -15, -15, 0, 15, 15, 20)
            Path(command[command.index("--save") + 1]).write_bytes(b"SC")
            Path(command[command.index("--json-out") + 1]).write_text(
                json.dumps(
                    {
                        "body_count": 2,
                        "bodies": [
                            {
                                "name": "Back Shell",
                                "volume_mm3": 4500.0,
                                "closed": True,
                                "bbox": {"min": [-15.0, -15.0, 0.0], "max": [15.0, 15.0, 10.0]},
                            },
                            {
                                "name": "Front_Shell",
                                "volume_mm3": 4500.0,
                                "closed": True,
                                "bbox": {"min": [-15.0, -15.0, 10.2], "max": [15.0, 15.0, 20.2]},
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(command, 0, "", "")

        export_doc = json.loads(Path(command[2]).read_text(encoding="utf-8"))
        assert len(export_doc["commands"]) == 2
        for step in export_doc["commands"]:
            assert step["command"] == "file.export"
            body = step["params"]["bodies"][0]
            dst = Path(step["params"]["path"])
            if body == "Back Shell":
                _box_stl(dst, -15, -15, 0, 15, 15, 10)
            else:
                # Asymmetric box: 10 x 20 x 30 -> rotated 90 deg X -> 10 x 30 x 20.
                _box_stl(dst, 0, 0, 10, 10, 20, 40)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(solidcraft, "_run_solidcraft_cli", fake_run)
    report = solidcraft.run_solidcraft_script(script, tmp_path / "mesh" / "case.stl", binary=fake_bin)
    assert len(calls) == 2
    assert [p["name"] for p in report["parts"]] == ["Back_Shell", "Front_Shell"]
    assert [p["body_name"] for p in report["parts"]] == ["Back Shell", "Front_Shell"]
    assert report["parts"][0]["settings"] == {"wall_loops": "4"}
    assert report["parts"][1]["rotate"] == [90.0, 0.0, 0.0]
    assert report["parts"][1]["print_size_mm"] == pytest.approx([10.0, 30.0, 20.0], abs=1e-4)
    tris = dfm.read_stl(Path(report["parts"][1]["print_stl"]))
    assert min(v[2] for t in tris for v in t) == pytest.approx(0.0, abs=1e-4)
    assert report["fits"] == [
        {"a": "Back_Shell", "b": "Front_Shell", "contact": False, "clearance_mm": 0.2, "interference_mm": 0.0,
         "nested": False}
    ]


def test_multibody_dedup_metadata_validation_and_step2_atomicity(tmp_path, monkeypatch):
    fake_bin = _make_exec(tmp_path / "solidcraft-cli")
    monkeypatch.setattr(solidcraft, "solidcraft_version", lambda _: "0.65.0")

    # 1. Case-insensitive and suffix-colliding body names get unique filenames.
    script = tmp_path / "dup.json"
    script.write_text(json.dumps({"commands": []}), encoding="utf-8")

    def fake_dup(command, *, cwd, timeout):
        if "--in" not in command:
            _box_stl(Path(command[command.index("--out") + 1]), 0, 0, 0, 10, 10, 10)
            Path(command[command.index("--save") + 1]).write_bytes(b"SC")
            Path(command[command.index("--json-out") + 1]).write_text(
                json.dumps({"bodies": [{"name": "Part"}, {"name": "Part_2"}, {"name": "part"}]}),
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(command, 0, "", "")
        export_doc = json.loads(Path(command[2]).read_text(encoding="utf-8"))
        for step in export_doc["commands"]:
            _box_stl(Path(step["params"]["path"]), 0, 0, 0, 10, 10, 10)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(solidcraft, "_run_solidcraft_cli", fake_dup)
    rep = solidcraft.run_solidcraft_script(script, tmp_path / "mesh" / "dup.stl", binary=fake_bin)
    names = [p["name"] for p in rep["parts"]]
    assert len({n.lower() for n in names}) == 3
    assert names == ["Part", "Part_2", "part_3"]

    # 2. Invalid metadata (unknown part key, bad rotate, bool plate, self-fit) fails loudly.
    bad_cases = [
        {"parts": {"A": {"typo": 1}}},
        {"parts": {"A": {"rotate": [1, 2]}}},
        {"parts": {"A": {"plate": True}}},
        {"parts": {"Ghost": {"color": "red"}}},
        {"fits": [{"a": "A", "b": "A", "kind": "slide"}]},
    ]

    def fake_two_bodies(command, *, cwd, timeout):
        if "--in" not in command:
            _box_stl(Path(command[command.index("--out") + 1]), 0, 0, 0, 10, 10, 10)
            Path(command[command.index("--save") + 1]).write_bytes(b"SC")
            Path(command[command.index("--json-out") + 1]).write_text(
                json.dumps({"bodies": [{"name": "A"}, {"name": "B"}]}), encoding="utf-8"
            )
            return subprocess.CompletedProcess(command, 0, "", "")
        return subprocess.CompletedProcess(command, 1, "", "export boom")

    monkeypatch.setattr(solidcraft, "_run_solidcraft_cli", fake_two_bodies)
    for idx, meta in enumerate(bad_cases):
        bad_script = tmp_path / f"bad_{idx}.json"
        bad_script.write_text(json.dumps({"print3d": meta, "commands": []}), encoding="utf-8")
        out_mesh = tmp_path / f"out_{idx}" / "bad.stl"
        with pytest.raises(solidcraft.SolidCraftError):
            solidcraft.run_solidcraft_script(bad_script, out_mesh, binary=fake_bin)
        assert not out_mesh.exists()
        assert not (out_mesh.parent / "bad.sc").exists()

    # 3. Step-2 batch export failure does not publish partial out_mesh or .sc design.
    good_script = tmp_path / "step2_fail.json"
    good_script.write_text(json.dumps({"commands": []}), encoding="utf-8")
    out_mesh = tmp_path / "step2" / "model.stl"
    with pytest.raises(solidcraft.SolidCraftError, match="export boom"):
        solidcraft.run_solidcraft_script(good_script, out_mesh, binary=fake_bin)
    assert not out_mesh.exists()
    assert not (out_mesh.parent / "model.sc").exists()


def test_pipeline_and_handoff_work_end_to_end_without_blender(tmp_path, monkeypatch):
    from print3d import blender

    monkeypatch.setattr(blender, "find_blender", lambda *a, **kw: (_ for _ in ()).throw(blender.BlenderError("no blender")))
    monkeypatch.setattr(pipeline, "run_model_script", lambda *a, **kw: pytest.fail("Blender must not run"))

    fake_sc = _make_exec(tmp_path / "solidcraft-cli")
    monkeypatch.setenv(solidcraft.SOLIDCRAFT_ENV, str(fake_sc))
    monkeypatch.setattr(solidcraft, "solidcraft_version", lambda _: "0.65.0")

    # 1. Scaffolding with --engine solidcraft creates model.json.
    jobs_dir = tmp_path / "jobs"
    with pytest.raises(pipeline.PipelineError, match="model.json"):
        pipeline.run_job("a 30mm spacer", engine="solidcraft", execute=False, jobs_dir=jobs_dir)
    job_dir = jobs_dir / "a_30mm_spacer"
    assert (job_dir / "model.json").is_file()

    # 2. Ambiguity errors: model.py + model.json, and model.json + model.sc.
    (job_dir / "model.py").write_text("# blender\n", encoding="utf-8")
    with pytest.raises(pipeline.PipelineError, match="has both model.py and model.json"):
        pipeline.run_job("a 30mm spacer", execute=False, jobs_dir=jobs_dir)
    (job_dir / "model.py").unlink()

    (job_dir / "model.sc").write_bytes(b"SC")
    with pytest.raises(pipeline.PipelineError, match="has both model.json and model.sc"):
        pipeline.run_job("a 30mm spacer", execute=False, jobs_dir=jobs_dir)
    with pytest.raises(pipeline.PipelineError, match="has both model.json and model.sc"):
        pipeline.run_job("a 30mm spacer", engine="solidcraft", execute=False, jobs_dir=jobs_dir)
    (job_dir / "model.sc").unlink()

    # 3. Subsequent run auto-detects model.json without --engine, builds, and hands off
    #    passing the actual SolidCraft body name ("spacer_body", not slug) to snapshot --body.
    snapshot_cmds: list[list[str]] = []

    def fake_sc_run(command, *, cwd, timeout):
        if command[1] == "snapshot":
            snapshot_cmds.append(command)
            _fake_png(Path(command[command.index("--out") + 1]))
            return subprocess.CompletedProcess(command, 0, "{}", "")
        _box_stl(Path(command[command.index("--out") + 1]), -15, -15, 0, 15, 15, 10)
        Path(command[command.index("--save") + 1]).write_bytes(b"SC")
        Path(command[command.index("--json-out") + 1]).write_text(
            json.dumps({"body_count": 1, "bodies": [{"name": "spacer_body", "volume_mm3": 9000.0, "closed": True}]}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(solidcraft, "_run_solidcraft_cli", fake_sc_run)
    dry = pipeline.run_job("a 30mm spacer", execute=False, jobs_dir=jobs_dir)
    assert dry["status"] == "dry_run"
    assert dry["model"]["source"] == "solidcraft"

    dry["status"] = "ready_for_review"
    dry["slice_metrics"] = {"estimated_minutes": 12.0, "filament_g": 4.5, "layer_count": 50}
    (job_dir / "report.json").write_text(json.dumps(dry), encoding="utf-8")
    ho = handoff.build_handoff(job_dir, render=True)
    assert "assembled" in ho["renders"]
    assert Path(ho["renders"]["assembled"]).is_file()
    assert Path(ho["sheet"]).is_file()
    assert any(tok.startswith("spacer_body:color=#") for tok in snapshot_cmds[-1])

    # 4. Snapshot failure sets render_note cleanly without crashing handoff.
    monkeypatch.setattr(
        solidcraft,
        "_run_solidcraft_cli",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "gpu error"),
    )
    ho_fail = handoff.build_handoff(job_dir, render=True)
    assert ho_fail["renders"] == {}
    assert "Renders skipped:" in ho_fail["render_note"]

    # 5. Missing .sc design reports clear SolidCraft skip note (does not fall through to Blender).
    Path(dry["model"]["design"]).unlink()
    ho_missing = handoff.build_handoff(job_dir, render=True)
    assert "SolidCraft design file not found" in ho_missing["render_note"]


def test_handoff_multibody_passes_body_colors_to_snapshot(tmp_path, monkeypatch):
    job_dir = tmp_path / "enclosure"
    job_dir.mkdir()
    design = job_dir / "mesh" / "enclosure.sc"
    design.parent.mkdir(parents=True)
    design.write_bytes(b"SC")
    _box_stl(job_dir / "mesh" / "parts" / "Back_Shell.stl", -10, -10, 0, 10, 10, 10)
    _box_stl(job_dir / "mesh" / "parts" / "Front_Shell.stl", -10, -10, 0, 10, 10, 10)
    report = {
        "status": "ready_for_review",
        "brief": {"prompt": "enclosure", "slug": "enclosure"},
        "model": {"source": "solidcraft", "design": str(design)},
        "parts": [
            {"name": "Back_Shell", "body_name": "Back Shell", "object": "Back_Shell", "plate": 1, "color": "black", "print_size_mm": [20, 20, 10], "settings": {}},
            {"name": "Front_Shell", "body_name": "Front Shell", "object": "Front_Shell", "plate": 1, "color": "red", "print_size_mm": [20, 20, 10], "settings": {}},
        ],
        "slice_metrics": {"estimated_minutes": 15.0, "filament_g": 8.0, "layer_count": 40},
    }
    (job_dir / "report.json").write_text(json.dumps(report), encoding="utf-8")

    fake_sc = _make_exec(tmp_path / "solidcraft-cli")
    monkeypatch.setenv(solidcraft.SOLIDCRAFT_ENV, str(fake_sc))
    seen_cmd: list[str] = []

    def fake_snapshot(command, *, cwd, timeout):
        seen_cmd.extend(command)
        _fake_png(Path(command[command.index("--out") + 1]))
        return subprocess.CompletedProcess(command, 0, "{}", "")

    monkeypatch.setattr(solidcraft, "_run_solidcraft_cli", fake_snapshot)
    ho = handoff.build_handoff(job_dir, render=True)
    assert "assembled" in ho["renders"]
    body_flags = [seen_cmd[i + 1] for i, tok in enumerate(seen_cmd) if tok == "--body"]
    assert any(b.startswith("Back Shell:color=#") for b in body_flags)
    assert any(b.startswith("Front Shell:color=#") for b in body_flags)


def test_pipeline_env_sc_and_mesh_guards(tmp_path, monkeypatch, cube_stl):
    jobs_dir = tmp_path / "jobs"

    # PRINT3D_CAD=solidcraft scaffolds model.json.
    monkeypatch.setenv(pipeline.CAD_ENV, "solidcraft")
    with pytest.raises(pipeline.PipelineError, match="model.json"):
        pipeline.run_job("env spacer", execute=False, jobs_dir=jobs_dir)
    assert (jobs_dir / "env_spacer" / "model.json").is_file()

    # Invalid PRINT3D_CAD raises cleanly.
    monkeypatch.setenv(pipeline.CAD_ENV, "bogus_cad")
    with pytest.raises(pipeline.PipelineError, match="PRINT3D_CAD"):
        pipeline.run_job("invalid env", execute=False, jobs_dir=jobs_dir)
    monkeypatch.delenv(pipeline.CAD_ENV)

    # Auto-detects model.sc in job_dir.
    sc_job = jobs_dir / "native_sc"
    sc_job.mkdir(parents=True)
    (sc_job / "model.sc").write_bytes(b"SC")
    assert pipeline._resolve_script(pipeline.parse_brief("native sc"), sc_job, None) == sc_job / "model.sc"

    # Engine/script mismatch rejected.
    py_script = tmp_path / "box.py"
    py_script.write_text("# bpy\n", encoding="utf-8")
    with pytest.raises(pipeline.PipelineError, match="is a blender script, not solidcraft"):
        pipeline.run_job("mismatch", script=py_script, engine="solidcraft", execute=False, jobs_dir=jobs_dir)

    # Blender + param_overrides fails BEFORE checking slicer availability.
    monkeypatch.setattr(pipeline, "find_slicer", lambda *a, **kw: pytest.fail("slicer must not be checked first"))
    with pytest.raises(pipeline.PipelineError, match="only supported for the solidcraft engine"):
        pipeline.run_job("blender param", script=py_script, param_overrides={"w": "10 mm"}, execute=True, jobs_dir=jobs_dir)

    # --mesh rejects --engine and --param.
    with pytest.raises(pipeline.PipelineError, match="cannot be combined with --engine"):
        pipeline.run_job("mesh engine", mesh=cube_stl, engine="solidcraft", execute=False, jobs_dir=jobs_dir)
    with pytest.raises(pipeline.PipelineError, match="cannot be combined with --param"):
        pipeline.run_job("mesh param", mesh=cube_stl, param_overrides={"w": "10 mm"}, execute=False, jobs_dir=jobs_dir)


def test_doctor_lists_solidcraft_as_optional_without_breaking_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "SYSTEM", "Linux")
    monkeypatch.setattr(doctor, "find_blender", lambda: tmp_path / "blender")
    monkeypatch.setattr(doctor, "find_slicer", lambda *_: tmp_path / "studio")
    monkeypatch.setattr(
        doctor,
        "_probe",
        lambda binary, flag: subprocess.CompletedProcess(
            [binary, flag], 0, "Blender 4.2.9\n" if flag == "--version" else "BambuStudio-02.08.02.61\n", ""
        ),
    )

    # Absent and no SOLIDCRAFT_CLI_BIN -> omitted.
    monkeypatch.setattr(doctor, "find_solidcraft", lambda: (_ for _ in ()).throw(solidcraft.SolidCraftError("none")))
    rep = doctor.dependency_status()
    assert rep["ready"] is True
    assert "solidcraft" not in rep["dependencies"]

    # Missing with SOLIDCRAFT_CLI_BIN explicitly set -> listed as optional missing, ready stays True.
    monkeypatch.setenv(solidcraft.SOLIDCRAFT_ENV, str(tmp_path / "missing"))
    rep = doctor.dependency_status()
    assert rep["ready"] is True
    assert rep["dependencies"]["solidcraft"]["optional"] is True
    assert rep["dependencies"]["solidcraft"]["status"] == "missing"

    # Present binary whose version probe fails -> status unavailable, optional, ready stays True.
    fake_sc = _make_exec(tmp_path / "solidcraft-cli")
    monkeypatch.setattr(doctor, "find_solidcraft", lambda: fake_sc)
    monkeypatch.setattr(
        doctor,
        "solidcraft_version",
        lambda _: (_ for _ in ()).throw(solidcraft.SolidCraftError("probe failed")),
    )
    rep = doctor.dependency_status()
    assert rep["ready"] is True
    assert rep["dependencies"]["solidcraft"]["optional"] is True
    assert rep["dependencies"]["solidcraft"]["status"] == "unavailable"
    assert rep["dependencies"]["solidcraft"]["ready"] is False

    # Available -> probed and version reported.
    monkeypatch.setattr(doctor, "solidcraft_version", lambda _: "0.65.0")
    rep = doctor.dependency_status()
    assert rep["ready"] is True
    assert rep["dependencies"]["solidcraft"]["version"] == "0.65.0"
    assert rep["dependencies"]["solidcraft"]["ready"] is True


def test_cli_make_model_and_mcp_solidcraft_and_guide(tmp_path, monkeypatch, capsys):
    assert "solidcraft-cli" in guide("solidcraft")

    called: dict[str, object] = {}

    def fake_run_job(prompt, **kwargs):
        called.update(prompt=prompt, **kwargs)
        return {"status": "dry_run", "severity": "note"}

    monkeypatch.setattr(cli, "run_job", fake_run_job)
    assert cli.main(["make", "test part", "--engine", "solidcraft", "--param", "wall=3 mm", "--dry-run"]) == 0
    assert called["engine"] == "solidcraft"
    assert called["param_overrides"] == {"wall": "3 mm"}
    capsys.readouterr()

    # CLI `model` dispatches .json scripts to run_solidcraft_script with --param.
    json_script = tmp_path / "part.json"
    json_script.write_text(json.dumps({"commands": []}), encoding="utf-8")
    sc_called: dict[str, object] = {}

    def fake_sc_script(script, out_mesh, *, params=None, param_overrides=None):
        sc_called.update(script=script, out_mesh=out_mesh, param_overrides=param_overrides)
        return {"mesh": str(out_mesh)}

    monkeypatch.setattr(cli, "run_solidcraft_script", fake_sc_script)
    assert cli.main(["model", str(json_script), str(tmp_path / "part.stl"), "--param", "wall=3 mm"]) == 0
    assert sc_called["script"] == json_script
    assert sc_called["param_overrides"] == {"wall": "3 mm"}
    capsys.readouterr()

    # Passing --param to a .py Blender script is rejected cleanly.
    py_script = tmp_path / "box.py"
    py_script.write_text("# bpy\n", encoding="utf-8")
    assert cli.main(["model", str(py_script), str(tmp_path / "box.stl"), "--param", "wall=3 mm"]) == 1
    assert "solidcraft" in capsys.readouterr().err.lower()

    # MCP make() forwards engine and param_overrides.
    mcp_called: dict[str, object] = {}

    def fake_mcp_run_job(prompt, **kwargs):
        mcp_called.update(prompt=prompt, **kwargs)
        return {"status": "dry_run", "severity": "note"}

    monkeypatch.setattr(mcp_server, "run_job", fake_mcp_run_job)
    mcp_server.make("mcp part", engine="solidcraft", param_overrides={"wall": "2.4 mm"}, dry_run=True)
    assert mcp_called["engine"] == "solidcraft"
    assert mcp_called["param_overrides"] == {"wall": "2.4 mm"}


def test_a_nested_fit_says_it_was_not_measured():
    pair = {"a": "box", "b": "lid", "contact": False, "clearance_mm": None, "interference_mm": 0.0, "nested": True}
    (note,) = fit_advice([pair], [{"a": "box", "b": "lid", "kind": "slide"}], DEFAULT_CLEARANCE_MM)
    assert note.severity == "warn" and "cannot measure" in note.message
    assert "0.20 mm" in note.fix


def test_three_engines_in_one_job_ask_which(tmp_path):
    job = tmp_path / "test_cube"
    job.mkdir()
    for name in ("model.sculta", "model.json"):
        (job / name).write_text("{}", encoding="utf-8")
    with pytest.raises(pipeline.PipelineError, match="both model.sculta and model.json.*sculta or solidcraft"):
        pipeline.run_job("test cube", execute=False, jobs_dir=tmp_path)


def _block(sketch: str, body: str, x: float, size: float, height: str) -> list[dict]:
    return [
        {"command": "sketch.create", "params": {"plane": "XY", "name": sketch}},
        {"command": "sketch.rectangle.two_point", "params": {"p0": [x, 0], "p1": [x + size, size]}},
        {"command": "sketch.finish", "params": {}},
        {"command": "solid.extrude",
         "params": {"sketch": sketch, "distance": height, "operation": "new", "body_name": body}},
    ]


@live
def test_live_scaffold_params_and_native_design(tmp_path):
    script = solidcraft.scaffold_solidcraft(tmp_path / "model.json", prompt="a block", slug="block", size=(40, 20, 10))
    out = tmp_path / "mesh" / "block.stl"
    result = solidcraft.run_solidcraft_script(script, out, binary=LIVE_BIN)
    assert result["size_mm"] == pytest.approx([40, 20, 10])
    assert result["volume_mm3"] == pytest.approx(8000)
    assert dfm.inspect_mesh(out).manifold and dfm.inspect_mesh(out).bbox_min[2] == 0
    taller = solidcraft.run_solidcraft_script(script, out, param_overrides={"height": "18 mm"}, binary=LIVE_BIN)
    assert taller["size_mm"] == pytest.approx([40, 20, 18])
    again = solidcraft.run_solidcraft_script(Path(taller["design"]), tmp_path / "again.stl", binary=LIVE_BIN)
    assert again["size_mm"] == pytest.approx([40, 20, 18])
    with pytest.raises(solidcraft.SolidCraftError, match="bogus"):
        solidcraft.run_solidcraft_script(script, out, param_overrides={"bogus": "1 mm"}, binary=LIVE_BIN)


@live
def test_live_bodies_become_parts_and_render(tmp_path):
    script = tmp_path / "pair.json"
    script.write_text(json.dumps({
        "print3d": {"parts": {"Left Block": {"color": "red"}, "Right": {"rotate": [90, 0, 0]}},
                    "fits": [{"a": "Left Block", "b": "Right", "kind": "slide"}]},
        "commands": _block("S1", "Left Block", 0, 10, "10") + _block("S2", "Right", 10.2, 20, "5"),
    }), encoding="utf-8")
    result = solidcraft.run_solidcraft_script(script, tmp_path / "mesh" / "pair.stl", binary=LIVE_BIN)
    sizes = {part["name"]: part["print_size_mm"] for part in result["parts"]}
    assert sizes["Left_Block"] == pytest.approx([10, 10, 10], abs=1e-4)
    assert sizes["Right"] == pytest.approx([20, 5, 20], abs=1e-4)
    assert result["fits"][0]["clearance_mm"] == pytest.approx(0.2)
    png = solidcraft.render_solidcraft_snapshot(
        Path(result["design"]), tmp_path / "a.png", body_colors={"Left Block": "#ff0000"}, binary=LIVE_BIN
    )
    assert png.read_bytes().startswith(b"\x89PNG")


@live
def test_live_the_guide_example_builds(tmp_path):
    example = next(
        json.loads(block) for block in re.findall(r"```json\n(.*?)```", guide("solidcraft"), re.S) if "outer_dia" in block
    )
    script = tmp_path / "knob.json"
    script.write_text(json.dumps(example), encoding="utf-8")
    result = solidcraft.run_solidcraft_script(script, tmp_path / "knob.stl", binary=LIVE_BIN)
    assert result["size_mm"] == pytest.approx([40, 40, 12], abs=0.05)
