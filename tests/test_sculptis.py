"""Optional engine tests; opt into the real released engine with SCULPTIS_BIN."""
import json
import os
from pathlib import Path

import pytest

from print3d import cli, doctor, mcp_server, pipeline, sculptis
from print3d.dfm import inspect_mesh
from print3d.handoff import _renders

LIVE_BIN = os.environ.get("SCULPTIS_BIN")
live = pytest.mark.skipif(not LIVE_BIN, reason="Set SCULPTIS_BIN to test Sculptis 0.1.14")


def test_scaffold_and_selection(tmp_path, monkeypatch):
    monkeypatch.setenv(pipeline.CAD_ENV, "sculptis")
    with pytest.raises(pipeline.PipelineError, match="model.pipe"):
        pipeline.run_job("20mm spacer", execute=False, jobs_dir=tmp_path)
    script = next(tmp_path.rglob("model.pipe"))
    assert pipeline.script_engine(script) == "sculptis"
    assert "box(" in script.read_text()
    assert "SCULPTIS_BIN" in mcp_server.guide("sculptis")
    assert "fit_slide = 0.2" in sculptis.preamble({"fit": {"slide": .2}})
    with pytest.raises(sculptis.SculptisError, match="Duplicate"):
        sculptis.preamble({"dims": {"x-y": 1, "x_y": 2}})


def test_doctor_optional_and_dispatch(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(doctor, "find_sculptis", lambda: tmp_path / "sculptis.mjs")
    monkeypatch.setattr(doctor, "sculptis_version", lambda _: "0.1.14")
    check = doctor.dependency_status()["dependencies"]["sculptis"]
    assert check["ready"] and check["optional"]
    assert check["version"] == "0.1.14"
    called = {}
    def fake_model(script, mesh, **kw):
        called["script"] = script
        return {"mesh": str(mesh)}
    monkeypatch.setattr(cli, "run_sculptis_script", fake_model)
    assert cli.main(["model", "model.pipe", "out.stl"]) == 0
    assert called["script"] == Path("model.pipe")
    monkeypatch.setattr(mcp_server, "run_job", lambda prompt, **kw: {"engine": kw["engine"]})
    assert json.loads(mcp_server.make("sample", engine="sculptis", dry_run=True)[0])["engine"] == "sculptis"


@live
def test_real_single_and_handoff(tmp_path, monkeypatch):
    monkeypatch.setenv("SCULPTIS_BIN", LIVE_BIN)
    script = tmp_path / "model.pipe"
    script.write_text('plate=box(20,10,4,z0=0)\nassert size_x(plate)==20\n')
    mesh = tmp_path / "mesh" / "test.stl"
    result = sculptis.run_sculptis_script(script, mesh)
    stats = inspect_mesh(mesh)
    assert stats.manifold and stats.size_mm == (20.,10.,4.)
    assert result["volume_mm3"] == pytest.approx(800)
    out = tmp_path / "handoff"
    out.mkdir()
    renders, note = _renders([], tmp_path, out, {"model": {"source": "sculptis", **result}})
    assert not note and renders["assembled"].read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    previous = mesh.read_bytes()
    script.write_text('units("m")\na=box(1)\n')
    with pytest.raises(sculptis.SculptisError, match="millimetres"):
        sculptis.run_sculptis_script(script, mesh)
    script.write_text('assert false\n')
    with pytest.raises(sculptis.SculptisError, match="evaluation failed"):
        sculptis.run_sculptis_script(script, mesh)
    assert mesh.read_bytes() == previous


@live
def test_real_multipart_dry_run_and_collision(tmp_path, monkeypatch):
    monkeypatch.setenv("SCULPTIS_BIN", LIVE_BIN)
    script = tmp_path / "model.pipe"
    script.write_text('base=box(10,10,4,z0=0)\nlid=box(10,10,4,at=(10+fit_slide,0,2))\n')
    script.with_suffix(".print3d.json").write_text(json.dumps({
        "parts":{"base":{"color":"white"},"lid":{"color":"black","plate":2}},
        "fits":[{"a":"base","b":"lid","kind":"slide"}]}))
    result = pipeline.run_job("two blocks", script=script, jobs_dir=tmp_path/"jobs", execute=False)
    assert result["status"] == "dry_run" and result["model"]["source"] == "sculptis"
    assert {p["color"] for p in result["parts"]} == {"white","black"}
    assert result["fits"][0]["verdict"] == "ok"
    assert result["fits"][0]["clearance_mm"] == pytest.approx(.2)
    script.write_text('base=box(10,10,4,z0=0)\nlid=box(10,10,4,at=(9,0,2))\n')
    colliding = pipeline.run_job("two blocks", script=script, jobs_dir=tmp_path/"jobs", execute=False)
    assert colliding["severity"] == "error"
    assert colliding["fits"][0]["verdict"] == "interference"
    assert "overlap as assembled" in next(a["message"] for a in colliding["advice"] if a["code"] == "interference")


def test_rejects_missing_export_without_replacing_existing(tmp_path, monkeypatch):
    script = tmp_path / "model.pipe"
    script.write_text("a=box(10)")
    mesh = tmp_path / "existing.stl"
    mesh.write_bytes(b"keep old bytes")
    monkeypatch.setattr(sculptis, "find_sculptis", lambda: tmp_path / "sculptis")
    monkeypatch.setattr(sculptis, "require_version", lambda _: "0.1.14")
    monkeypatch.setattr(sculptis, "_eval", lambda *_: {
        "ok": True, "parts": {"a": {"watertight": True, "tris": 12}}})
    with pytest.raises(sculptis.SculptisError, match="did not write"):
        sculptis.run_sculptis_script(script, mesh)
    assert mesh.read_bytes() == b"keep old bytes"
