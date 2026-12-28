"""Shared mesh fixtures. The cube used to come from the package; it is only
ever a test input now that Blender owns modelling.
"""

from pathlib import Path

import pytest


def ascii_stl_cube(size_mm: float = 20.0) -> str:
    s = float(size_mm)
    corners = [
        (0, 0, 0), (s, 0, 0), (s, s, 0), (0, s, 0),
        (0, 0, s), (s, 0, s), (s, s, s), (0, s, s),
    ]
    faces = [
        (0, 3, 2, 1, (0, 0, -1)), (4, 5, 6, 7, (0, 0, 1)),
        (0, 1, 5, 4, (0, -1, 0)), (2, 3, 7, 6, (0, 1, 0)),
        (1, 2, 6, 5, (1, 0, 0)), (3, 0, 4, 7, (-1, 0, 0)),
    ]
    lines = ["solid cube"]
    for a, b, c, d, normal in faces:
        for tri in ((a, b, c), (a, c, d)):
            lines.append("  facet normal %g %g %g" % normal)
            lines.append("    outer loop")
            lines.extend("      vertex %g %g %g" % corners[i] for i in tri)
            lines.append("    endloop")
            lines.append("  endfacet")
    lines.append("endsolid cube")
    return "\n".join(lines) + "\n"


def write_cube_stl(path: Path, size_mm: float = 20.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(ascii_stl_cube(size_mm), encoding="ascii")
    return path


@pytest.fixture
def cube_stl(tmp_path: Path) -> Path:
    return write_cube_stl(tmp_path / "cube.stl", 20.0)


@pytest.fixture(autouse=True)
def own_printer_choice(tmp_path: Path, monkeypatch) -> Path:
    """Keep the user's saved printer (~/print3d/printer.json) out of every test.

    $PRINT3D_PRINTER still applies, so the live Studio tests can run against
    another printer: PRINT3D_PRINTER=p2s-0.4 PRINT3D_STUDIO_IT=1 pytest.
    """
    from print3d import printers

    path = tmp_path / "printer-choice" / "printer.json"
    monkeypatch.setattr(printers, "choice_path", lambda: path)
    return path


@pytest.fixture(autouse=True)
def isolate_cad_env(monkeypatch) -> None:
    """Keep host PRINT3D_CAD / SOLIDCRAFT_CLI_BIN settings out of unit tests."""
    monkeypatch.delenv("PRINT3D_CAD", raising=False)
    monkeypatch.delenv("SOLIDCRAFT_CLI_BIN", raising=False)
    monkeypatch.delenv("SCULPTIS_BIN", raising=False)
