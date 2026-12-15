"""The collision meshes: loading, the manifest check, and the triangles."""

from __future__ import annotations

import subprocess
import sys
from collections import Counter

import pytest

from pyrio import Stadium
from pyrio.geometry import Surface, _files, hazards, mesh, park_sheet, triangles


def test_every_stadium_has_a_mesh():
    for stadium in Stadium:
        tris = triangles(stadium)
        assert len(tris) > 500, stadium
        surfaces = Counter(t.surface for t in tris)
        assert surfaces[Surface.GRASS], stadium
        assert surfaces[Surface.OUT_OF_PLAY], stadium


def test_triangles_are_in_field_coordinates():
    # The mesh stores height inverted; the ground is near y = 0 and walls stand above it.
    walls = [t for t in triangles(Stadium.MARIO_STADIUM) if t.surface is Surface.WALL]
    assert max(max(t.a[1], t.b[1], t.c[1]) for t in walls) == pytest.approx(4.0, abs=0.01)


def test_foul_territory_is_flagged():
    tris = triangles(Stadium.MARIO_STADIUM)
    assert any(t.is_foul for t in tris)
    assert any(not t.is_foul for t in tris)


def test_a_damaged_mesh_is_refused(monkeypatch: pytest.MonkeyPatch):
    manifest = {k: dict(v) for k, v in _files._manifest().items()}
    manifest["Toy Field.json"]["sha256"] = "0" * 64
    monkeypatch.setattr(_files, "_manifest", lambda: manifest)
    _files.mesh_text.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="damaged"):
            mesh(Stadium.TOY_FIELD)
    finally:
        _files.mesh_text.cache_clear()


def test_every_manifest_entry_matches():
    for stadium in Stadium:
        mesh(stadium)  # raises if the sha256 differs
    assert len(_files._manifest()) == len(Stadium)


def test_importing_reads_no_data():
    code = (
        "import pyrio.geometry, pyrio.sim\n"
        "from pyrio.geometry import _files\n"
        "f = _files\n"
        "fns = (f.mesh_text, f.park_sheet_text, f.shared_mesh, f.shared_park_sheet,"
        " f.outline, f.wall_table, f._manifest)\n"
        "print(sum(f.cache_info().currsize for f in fns))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout.strip()
    assert out == "0"


def test_the_raw_mesh_is_what_triangles_reads():
    data = mesh(Stadium.MARIO_STADIUM)
    assert data == _files.shared_mesh(Stadium.MARIO_STADIUM)
    assert data["Triangle Collections"]


def test_the_raw_data_is_a_fresh_copy_each_call():
    first = mesh(Stadium.YOSHI_PARK)
    first["Triangle Collections"].clear()
    first["extra"] = 1
    assert mesh(Stadium.YOSHI_PARK)["Triangle Collections"]
    assert "extra" not in mesh(Stadium.YOSHI_PARK)
    sheet = park_sheet(Stadium.YOSHI_PARK)
    sheet["hazards"].clear()
    assert park_sheet(Stadium.YOSHI_PARK)["hazards"]
    assert hazards(Stadium.YOSHI_PARK)


def test_every_stadium_has_a_park_sheet():
    for stadium in Stadium:
        sheet = park_sheet(stadium)
        assert {"physics", "hazards"} <= set(sheet)
