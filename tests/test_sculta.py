"""The opt-in Sculta engine. Tests marked `live` run only where the pinned Sculta is installed."""

import json
import re
import subprocess
from pathlib import Path

import pytest

from conftest import write_cube_stl
from print3d import cli, doctor, pipeline, sculta
from print3d.dfm import inspect_mesh
from print3d.sculta import SCULTA_VERSION, ScultaError, preamble, run_sculta_script
from print3d.spec import model_dims

ROOT = Path(__file__).resolve().parents[1]


def _installed() -> bool:
    try:
        sculta.require_version(sculta.find_sculta())
    except ScultaError:
        return False
    return True


live = pytest.mark.skipif(not _installed(), reason=f"Sculta {SCULTA_VERSION} is not installed")
PART = {"verts": 8, "non_manifold_edges": 0, "boundary_edges": 0}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """A Sculta that answers `answer` and exports a 20 mm cube standing on a corner of the origin."""
    binary = tmp_path / "bin" / "sculta"
    binary.parent.mkdir()
    binary.write_text("")
    monkeypatch.setenv("SCULTA_BIN", str(binary))
    state = {"version": f"sculta {SCULTA_VERSION}\n", "code": 0, "mesh": True, "calls": [],
             "answer": {"ok": True, "parts": {"part": PART}, "warnings": []}}

    def run(command, **kwargs):
        if command[-1] == "--version":
            return subprocess.CompletedProcess(command, 0, state["version"], "")
        state["calls"].append((command, kwargs))
        if state["mesh"]:
            write_cube_stl(Path(command[command.index("--out") + 1]))
        return subprocess.CompletedProcess(command, state["code"], "NOTE: x\n" + json.dumps(state["answer"]), "")

    monkeypatch.setattr(sculta.subprocess, "run", run)
    return state


@pytest.fixture
def script(tmp_path) -> Path:
    path = tmp_path / "job" / "model.sculta"
    path.parent.mkdir()
    path.write_text("part = box(20, 20, 20)\n")
    return path


def test_the_part_is_centred_on_the_bed(fake, script, tmp_path):
    result = run_sculta_script(script, tmp_path / "mesh" / "part.stl", params={"dims": {"width": 20}})
    stats = inspect_mesh(tmp_path / "mesh" / "part.stl")
    assert stats.bbox_min == (-10, -10, 0) and stats.bbox_max == (10, 10, 20)
    assert stats.manifold
    assert result["size_mm"] == [20, 20, 20]
    assert result["volume_mm3"] == pytest.approx(8000)
    assert result["sculta_version"] == SCULTA_VERSION
    assert [p.name for p in (tmp_path / "mesh").iterdir()] == ["part.stl"]


def test_it_is_strict_and_reads_only_the_script_folder(fake, script, tmp_path):
    run_sculta_script(script, tmp_path / "part.stl", params={"dims": {"width": 20}})
    command, options = fake["calls"][0]
    assert "--strict" in command
    assert Path(command[command.index("--fs-root") + 1]) == script.parent.resolve() == options["cwd"]
    assert options["input"] == 'units("mm")\ndim_width = 20.0\n' + script.read_text()


@pytest.mark.parametrize("version", ["sculta 0.5.0\n", "sculta 0.5.2\n", "something else\n"])
def test_any_other_version_is_refused(fake, script, tmp_path, version):
    fake["version"] = version
    with pytest.raises(ScultaError, match=f"exactly {re.escape(SCULTA_VERSION)}"):
        run_sculta_script(script, tmp_path / "part.stl")
    assert not fake["calls"]


def test_a_failure_names_the_authors_line_and_keeps_the_last_mesh(fake, script, tmp_path):
    out = tmp_path / "part.stl"
    out.write_text("previous")
    fake.update(code=1, mesh=False, answer={"ok": False, "error": "line 4: unknown identifier 'x'"})
    with pytest.raises(ScultaError, match=r"line 2: unknown identifier 'x'"):
        run_sculta_script(script, out, params={"dims": {"width": 20}})
    assert out.read_text() == "previous"


@pytest.mark.parametrize("answer", [
    {"ok": True, "parts": {"a": PART, "b": PART}, "warnings": []},
    {"ok": True, "parts": {"a": PART}, "warnings": ["scene has 3 objects, but exported/rendered only the last part"]},
])
def test_more_than_one_object_is_refused_not_dropped(fake, script, tmp_path, answer):
    fake["answer"] = answer
    with pytest.raises(ScultaError, match="several objects"):
        run_sculta_script(script, tmp_path / "part.stl")


def test_preamble_carries_the_brief():
    text = preamble({"text": 'Perché "1"\n', "size_mm": [40, 16, 3], "dims": {"slot-width": 1.7}, "fit": {"snug": 0.1}})
    assert text.splitlines() == [
        'units("mm")', 'text_value = \'Perché "1"\'', "size_w = 40", "size_d = 16", "size_h = 3",
        "dim_slot_width = 1.7", "fit_snug = 0.1",
    ]


def test_text_with_both_quotes_is_refused():
    with pytest.raises(ScultaError, match="both kinds of quote"):
        preamble({"text": """5' 3\" """})


def test_dimensions_that_would_share_a_name_are_refused():
    with pytest.raises(ScultaError, match="rename one"):
        preamble({"dims": {"slot-width": 1, "slot_width": 2}})


def test_a_wrong_sculta_bin_is_an_error_not_a_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("SCULTA_BIN", str(tmp_path / "absent"))
    with pytest.raises(ScultaError, match="SCULTA_BIN"):
        sculta.find_sculta()


def test_blender_stays_the_default_and_sculta_scaffolds_on_request(tmp_path):
    with pytest.raises(pipeline.PipelineError, match="model.py"):
        pipeline.run_job("test cube", jobs_dir=tmp_path / "a")
    with pytest.raises(pipeline.PipelineError, match="model.sculta"):
        pipeline.run_job("test cube", engine="sculta", jobs_dir=tmp_path / "b")
    assert [p.name for p in (tmp_path / "a/test_cube").glob("model.*")] == ["model.py"]
    assert [p.name for p in (tmp_path / "b/test_cube").glob("model.*")] == ["model.sculta"]


def test_a_job_with_both_scripts_asks_which(tmp_path):
    job = tmp_path / "test_cube"
    job.mkdir()
    (job / "model.py").write_text("")
    (job / "model.sculta").write_text("")
    with pytest.raises(pipeline.PipelineError, match="engine option"):
        pipeline.run_job("test cube", jobs_dir=tmp_path)


def test_a_script_of_the_other_engine_is_refused(script, tmp_path):
    with pytest.raises(pipeline.PipelineError, match="is a sculta script"):
        pipeline.run_job("test cube", script=script, engine="blender", jobs_dir=tmp_path / "jobs")


def test_an_engine_with_a_mesh_is_refused(tmp_path):
    mesh = write_cube_stl(tmp_path / "cube.stl") or tmp_path / "cube.stl"
    with pytest.raises(pipeline.PipelineError, match="--engine"):
        pipeline.run_job("test cube", mesh=mesh, engine="sculta", execute=False, jobs_dir=tmp_path / "jobs")


def test_make_runs_the_jobs_sculta_script(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "run_model_script", lambda *a, **k: pytest.fail("Blender was started"))
    job = tmp_path / "jobs" / "test_cube"
    job.mkdir(parents=True)
    (job / "model.sculta").write_text("part = box(20, 20, 20)\n")
    report = pipeline.run_job("test cube", execute=False, jobs_dir=tmp_path / "jobs")
    assert report["status"] == "dry_run"
    assert report["model"]["source"] == "sculta"
    note = next(n for n in report["advice"] if n["code"] == "sculta_size")
    assert note["severity"] == "warn" and "20.00 x 20.00 x 20.00 mm" in note["message"]
    assert "fit_snug" in fake["calls"][0][1]["input"]


def test_a_sculta_failure_fails_the_job(fake, tmp_path):
    fake.update(code=3, mesh=False, answer={"ok": False, "error": "line 9: too small"})
    job = tmp_path / "test_cube"
    job.mkdir()
    (job / "model.sculta").write_text("part = box(20, 20, 20)\n")
    with pytest.raises(pipeline.PipelineError, match="too small"):
        pipeline.run_job("test cube", execute=False, jobs_dir=tmp_path)
    assert json.loads((job / "report.json").read_text())["status"] == "failed"


def test_model_command_picks_the_engine_by_suffix(fake, script, tmp_path, capsys):
    assert cli.main(["model", str(script), str(tmp_path / "out.stl")]) == 0
    assert json.loads(capsys.readouterr().out)["part"] == "part"


@pytest.mark.parametrize("version,status", [(SCULTA_VERSION, "available"), ("0.4.7", "unavailable")])
def test_doctor_lists_sculta_without_gating_on_it(fake, monkeypatch, version, status):
    fake["version"] = f"sculta {version}\n"
    entry = doctor.discover_dependencies()["sculta"]
    monkeypatch.setattr(doctor, "discover_dependencies", lambda: {"sculta": entry})
    report = doctor.dependency_status()
    assert report["ready"]
    assert report["dependencies"]["sculta"]["status"] == status


def test_the_pinned_version_is_the_documented_one():
    for path in ("README.md", "skills/print3d/references/sculta.md"):
        assert f"Sculta {SCULTA_VERSION}" in (ROOT / path).read_text(encoding="utf-8")


RECIPES = re.findall(r"```sculta\n(.*?)```", (ROOT / "skills/print3d/references/sculta.md").read_text(encoding="utf-8"), re.S)


@live
@pytest.mark.parametrize("recipe", RECIPES)
def test_live_every_recipe_in_the_guide_builds(recipe, tmp_path):
    (tmp_path / "model.sculta").write_text(recipe, encoding="utf-8")
    result = run_sculta_script(tmp_path / "model.sculta", tmp_path / "out.stl")
    assert inspect_mesh(tmp_path / "out.stl").manifold
    assert result["non_manifold_edges"] == 0
    assert result["warnings"] == []
    if recipe.startswith("# An octagon"):
        assert result["size_mm"] == pytest.approx([40, 40, 10])


@live
def test_live_the_peg_matches_the_blender_example(tmp_path):
    from test_peg_benchmark import build_spec

    params = {"dims": model_dims(build_spec(tmp_path / "job"))}
    result = run_sculta_script(ROOT / "examples/dolly_peg.sculta", tmp_path / "peg.stl", params=params)
    # Blender 5.1.2 on examples/dolly_peg.py.
    assert result["size_mm"] == pytest.approx([14.54, 14.54, 114.94], abs=1e-3)
    assert result["volume_mm3"] == pytest.approx(13936.9, abs=0.5)


@live
def test_live_text_and_the_scaffold_run(tmp_path):
    path = sculta.scaffold_sculta(tmp_path / "model.sculta", prompt="a\ncube", size=(10, 20, 30))
    assert run_sculta_script(path, tmp_path / "o.stl")["size_mm"] == [10, 20, 30]
    path.write_text("part = text3d(text_value, height=8, depth=1)\n")
    run_sculta_script(path, tmp_path / "o.stl", params={"text": 'A "\\" B'})
    run_sculta_script(path, tmp_path / "o.stl", params={"text": "it's # 1"})


@live
def test_live_load_stays_in_the_script_folder(tmp_path):
    write_cube_stl(tmp_path / "outside.stl")
    write_cube_stl(tmp_path / "job" / "inside.stl")
    script = tmp_path / "job" / "model.sculta"
    script.write_text('part = load("inside.stl")\n')
    run_sculta_script(script, tmp_path / "o.stl")
    for path in ("../outside.stl", (tmp_path / "outside.stl").as_posix()):
        script.write_text(f'part = load("{path}")\n')
        with pytest.raises(ScultaError, match="line 1: load"):
            run_sculta_script(script, tmp_path / "o.stl")
