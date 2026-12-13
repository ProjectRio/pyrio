"""pyrio.synthetic: HUD files a 2.3.0 client would write, and would load."""

import json
import random
import subprocess
import sys

import pytest

import pyrio
from pyrio.synthetic import SimulationError, SyntheticHUD, synthetic_hud
from pyrio.synthetic.__main__ import SUITE


def test_a_requested_situation_comes_out_exactly():
    hud = synthetic_hud(
        innings_selected=3,
        inning=3,
        half_inning=1,
        outs=2,
        runners=frozenset({1, 3}),
        balls=3,
        strikes=2,
        score=(2, 2),
        seed=7,
    )
    assert hud.errors == []
    d = hud.decoded
    assert (d["Inning"], d["Half Inning"], d["Outs"], d["Balls"], d["Strikes"]) == (3, 1, 2, 3, 2)
    assert (d["Away Score"], d["Home Score"]) == (2, 2)
    assert "Runner 1B" in d
    assert "Runner 3B" in d
    assert "Runner 2B" not in d


@pytest.mark.parametrize("lead", [-2, 0, 3])
def test_lead_is_home_minus_away(lead):
    hud = synthetic_hud(innings_selected=9, inning=5, half_inning=0, lead=lead, seed=1)
    assert hud.errors == []
    assert hud.encoded["Home Score"] - hud.encoded["Away Score"] == lead


def test_the_file_reads_back_with_read_hud():
    hud = synthetic_hud(inning=4, half_inning=0, outs=1, score=(1, 3), seed=3)
    snap = pyrio.read_hud(hud.encoded, version="2.3.0")
    assert (snap.away.score, snap.home.score) == (1, 3)
    assert snap.state.inning == 4
    assert snap.state.outs == 1


def test_a_seed_gives_the_same_files_and_leaves_global_random_alone():
    random.seed(99)
    expected = random.random()
    random.seed(99)
    first = synthetic_hud(seed=11)
    assert random.random() == expected
    second = synthetic_hud(seed=11)
    assert first.encoded == second.encoded
    assert first.decoded == second.decoded


def test_every_suite_situation_passes_its_checks():
    for i, (name, overrides) in enumerate(SUITE.items()):
        hud = synthetic_hud(**{**overrides, "seed": i})
        assert hud.errors == [], name


def test_cpu_opponent_uses_the_cpu_port():
    hud = synthetic_hud(inning=2, away_player="Me", home_player="CPU", seed=2)
    assert hud.errors == []
    assert hud.encoded["Home Port"] == 4


def test_write_lays_out_hud_files(tmp_path):
    hud = synthetic_hud(seed=5)
    path = hud.write(tmp_path / "HudFiles")
    assert path == tmp_path / "HudFiles" / "hud.json"
    assert json.loads(path.read_text()) == hud.encoded
    assert json.loads((tmp_path / "HudFiles" / "decoded.hud.json").read_text()) == hud.decoded


def test_an_unreachable_situation_raises_a_rio_error():
    with pytest.raises(SimulationError) as err:
        synthetic_hud(innings_selected=1, inning=1, half_inning=0, outs=0, score=(40, 0), seed=1)
    assert isinstance(err.value, pyrio.RioError)


def test_bad_arguments_raise_value_error():
    with pytest.raises(ValueError, match="outs"):
        synthetic_hud(outs=3)


def test_result_is_frozen():
    hud = synthetic_hud(seed=1)
    assert isinstance(hud, SyntheticHUD)
    with pytest.raises(AttributeError):
        hud.errors = []  # type: ignore[misc]


def test_command_line_writes_a_hud(tmp_path):
    out = tmp_path / "hud"
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyrio.synthetic",
            "--innings-selected",
            "3",
            "--inning",
            "3",
            "--half-inning",
            "top",
            "--score",
            "2-2",
            "--seed",
            "5",
            "--out-dir",
            str(out),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert "2 - 2" in run.stdout
    assert json.loads((out / "decoded.hud.json").read_text())["Home Score"] == 2


def test_command_line_rejects_a_bad_score():
    run = subprocess.run(
        [sys.executable, "-m", "pyrio.synthetic", "--score", "two-one"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 2
    assert "AWAY-HOME" in run.stderr
