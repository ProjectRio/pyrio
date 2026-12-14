"""pyrio.synthetic: HUD files a 2.3.0 client would write, and would load."""

import dataclasses
import json
import random
import subprocess
import sys
from pathlib import Path

import pytest

import pyrio
from pyrio import AtBatResult, Bases, Character, OutType, Position, Side
from pyrio.synthetic import SimulationError, SyntheticHUD, hud_from_game, synthetic_hud
from pyrio.synthetic.__main__ import SUITE, main
from pyrio.synthetic._box import box_score
from pyrio.synthetic._hud import thaw
from pyrio.synthetic._play import Play, RunnerMove, runs_count
from pyrio.synthetic._tables import HOME, OUT

STAT_FILES = Path(__file__).parent.parent / "fixtures" / "stat_files"
RANKED = 74  # S9 Superstars Off: no duplicate characters, superstars off
DUPLICATES_ALLOWED = 138  # GPB Spring Training
BOWSER_BANNED = 101

LOADED = Bases.FIRST | Bases.SECOND | Bases.THIRD


# -- the moment --------------------------------------------------------------------------
def test_a_requested_moment_comes_out_exactly():
    hud = synthetic_hud(
        innings_selected=3,
        inning=3,
        batting_side=Side.HOME,
        outs=2,
        bases=Bases.FIRST | Bases.THIRD,
        balls=3,
        strikes=2,
        away_score=2,
        home_score=1,
        seed=7,
    )
    assert hud.errors == ()
    d = hud.decoded
    assert (d["Inning"], d["Half Inning"], d["Outs"], d["Balls"], d["Strikes"]) == (3, 1, 2, 3, 2)
    assert (d["Away Score"], d["Home Score"]) == (2, 1)
    assert {"Runner 1B", "Runner 3B"} <= d.keys()
    assert "Runner 2B" not in d
    assert d["Event Num"].endswith("a")


@pytest.mark.parametrize("lead", [-2, 0, 3])
def test_lead_is_home_minus_away(lead):
    hud = synthetic_hud(inning=5, batting_side=Side.AWAY, lead=lead, seed=1)
    assert hud.errors == ()
    assert hud.encoded["Home Score"] - hud.encoded["Away Score"] == lead


def test_the_first_pitch_has_no_previous_event():
    hud = synthetic_hud(is_first_pitch=True, seed=2)
    assert hud.errors == ()
    assert hud.encoded["Event Num"] == "0a"
    assert "Previous Event" not in hud.encoded
    assert hud.plays == ()


def test_extra_innings_start_tied():
    hud = synthetic_hud(innings_selected=3, inning=5, batting_side=Side.AWAY, seed=4)
    assert hud.errors == ()
    assert hud.encoded["Away Score"] == hud.encoded["Home Score"]


def test_every_suite_situation_passes_its_checks():
    for i, (name, overrides) in enumerate(SUITE.items()):
        assert synthetic_hud(**overrides, seed=i).errors == (), name


def test_many_random_huds_pass_their_checks():
    for seed in range(60):
        hud = synthetic_hud(seed=seed, is_play_over=seed % 3 == 0)
        assert hud.errors == (), (seed, hud.errors)


# -- after the play ---------------------------------------------------------------------
@pytest.mark.parametrize(
    "result",
    [AtBatResult.HOME_RUN, AtBatResult.DOUBLE_PLAY, AtBatResult.SACRIFICE_FLY, AtBatResult.WALK],
)
def test_a_play_over_file_holds_the_play(result):
    hud = synthetic_hud(inning=4, is_play_over=True, result=result, seed=3)
    assert hud.errors == ()
    assert hud.encoded["Event Num"].endswith("b")
    assert hud.encoded["Previous Event"]["Result of AB"] == result.id
    snap = hud.snapshot
    assert snap.is_play_over
    assert snap.play is not None
    assert snap.play.result is result


def test_a_result_needs_a_play_over_file():
    with pytest.raises(ValueError, match="is_play_over"):
        synthetic_hud(result=AtBatResult.SINGLE)


# -- characters, positions and game modes ---------------------------------------------------
def test_batter_runners_and_pitcher_are_where_asked():
    hud = synthetic_hud(
        inning=6,
        batting_side=Side.HOME,
        batter="Mario",
        bases={Bases.SECOND: "Luigi"},
        pitcher="Bowser",
        seed=5,
    )
    assert hud.errors == ()
    snap = hud.snapshot
    assert snap.batter_spot.character is Character.MARIO
    assert snap.pitcher_spot.character is Character.BOWSER
    assert [(r.initial_base, r.spot.character) for r in snap.runners if r.initial_base] == [
        (2, Character.LUIGI)
    ]


def test_a_given_roster_is_kept_in_order_and_holds_its_positions():
    roster = ["Mario", "Luigi", "Peach", "Daisy", "Yoshi", "Birdo", "Wario", "Waluigi", "DK"]
    hud = synthetic_hud(
        inning=4,
        batting_side=Side.HOME,
        away_roster=roster,
        away_positions={"Peach": Position.PITCHER, "Luigi": Position.CATCHER},
        batter="Boo",
        home_roster=[
            "Bowser",
            "Bowser Jr",
            "Boo",
            "King Boo",
            "Dry Bones(R)",
            "Petey",
            "Toad(R)",
            "Toadsworth",
            "Diddy",
        ],
        seed=6,
    )
    assert hud.errors == ()
    snap = hud.snapshot
    assert [s.character.label for s in snap.away.roster] == roster
    assert snap.fielder(Position.PITCHER) is snap.away.roster[2]
    assert snap.fielder(Position.CATCHER) is snap.away.roster[1]
    assert snap.batter_spot.character is Character.BOO


def test_ranked_modes_put_no_character_on_the_field_twice():
    for seed in range(15):
        hud = synthetic_hud(tag_set_id=RANKED, seed=seed)
        snap = hud.snapshot
        characters = [s.character for t in (snap.away, snap.home) for s in t.roster]
        assert len(set(characters)) == 18, seed
        assert not any(s.is_superstar for t in (snap.away, snap.home) for s in t.roster)
        assert hud.encoded["TagSetID"] == RANKED


def test_a_mode_that_allows_duplicates_takes_them():
    roster = ["Mario", "Mario", "Luigi", "Peach", "Daisy", "Yoshi", "Birdo", "Wario", "Waluigi"]
    hud = synthetic_hud(tag_set_id=DUPLICATES_ALLOWED, away_roster=roster, seed=1)
    assert hud.errors == ()
    with pytest.raises(ValueError, match="twice"):
        synthetic_hud(tag_set_id=RANKED, away_roster=roster)
    assert (
        synthetic_hud(tag_set_id=RANKED, duplicates=True, away_roster=roster, seed=1).errors == ()
    )


def test_a_banned_character_is_refused():
    with pytest.raises(ValueError, match="Bowser"):
        synthetic_hud(tag_set_id=BOWSER_BANNED, pitcher="Bowser")


def test_an_unknown_game_mode_warns_and_uses_the_base_game():
    with pytest.warns(UserWarning, match="game mode"):
        hud = synthetic_hud(tag_set_id=999_999, seed=1)
    assert hud.encoded["TagSetID"] == 999_999


def test_star_meters_can_be_pinned():
    hud = synthetic_hud(away_stars=0, home_stars=0, is_star_chance=False, seed=2)
    assert (hud.encoded["Away Stars"], hud.encoded["Home Stars"], hud.encoded["Star Chance"]) == (
        0,
        0,
        0,
    )
    with pytest.raises(ValueError, match="star skills"):
        synthetic_hud(star_skills=False, away_stars=2)


# -- impossible requests fail up front ------------------------------------------------------
@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"outs": 3}, "outs"),
        ({"away_score": 3, "home_score": 1, "lead": 0}, "lead"),
        ({"away_score": 3}, "together"),
        ({"inning": 9, "batting_side": Side.HOME, "lead": 2}, "game would be over"),
        ({"inning": 10, "batting_side": Side.AWAY, "lead": 1}, "start tied"),
        (
            {"inning": 1, "batting_side": Side.AWAY, "away_score": 0, "home_score": 2},
            "hasn't batted",
        ),
        ({"inning": 1, "batting_side": Side.AWAY, "lead": 1}, "before it has batted"),
        ({"inning": 3, "batting_side": Side.HOME, "lead": 12}, "mercy rule"),
        ({"inning": 1, "batting_side": Side.HOME, "lead": 10}, "mercy rule"),
        (
            {"is_play_over": True, "result": AtBatResult.STRIKEOUT, "strikes": 0},
            "two strikes",
        ),
        ({"is_play_over": True, "result": AtBatResult.WALK, "balls": 1}, "three balls"),
        ({"is_play_over": True, "result": AtBatResult.DOUBLE_PLAY, "outs": 2}, "two out"),
        (
            {"is_play_over": True, "result": AtBatResult.DOUBLE_PLAY, "bases": Bases(0)},
            "runner on base",
        ),
        ({"away_port": 9}, "away_port 9"),
        ({"away_port": 1, "home_port": 1}, "both sides"),
        ({"home_player": "CPU", "home_port": 1}, "CPU, 4-5"),
        ({"away_player": " "}, "needs a name"),
        (
            {
                "pitcher": "Bowser",
                "batting_side": Side.AWAY,
                "home_positions": {"Mario": Position.PITCHER},
            },
            "on the mound",
        ),
        (
            {
                "batting_side": Side.AWAY,
                "batter": "Baby Mario",
                "away_positions": dict(
                    zip(
                        [
                            "Mario",
                            "Luigi",
                            "Peach",
                            "Daisy",
                            "Yoshi",
                            "Wario",
                            "Waluigi",
                            "Birdo",
                            "Toad(R)",
                        ],
                        Position,
                        strict=True,
                    )
                ),
            },
            "10 different characters",
        ),
        ({"is_first_pitch": True, "outs": 1}, "is_first_pitch"),
        ({"innings_selected": 4}, "innings_selected"),
        ({"away_roster": ["Mario"] * 3}, "nine"),
        ({"away_captain": "Toad(R)"}, "captain"),
    ],
)
def test_impossible_requests_raise_value_error(kwargs, match):
    with pytest.raises(ValueError, match=match):
        synthetic_hud(**kwargs)


def test_an_unreachable_moment_raises_a_rio_error():
    with pytest.raises(SimulationError) as err:
        synthetic_hud(
            innings_selected=1,
            inning=1,
            batting_side=Side.AWAY,
            away_score=40,
            home_score=0,
            seed=1,
        )
    assert isinstance(err.value, pyrio.RioError)


# -- the counting rules (stat_tracking.c) ---------------------------------------------------
def _play(**kwargs):
    base = {
        "inning": 1,
        "side": Side.AWAY,
        "batter": 0,
        "pitcher": 0,
        "fielders": tuple(Position),
        "outs": 0,
        "bases": (None, None, None),
        "result": AtBatResult.SINGLE,
        "outs_on_play": 0,
        "rbi": 0,
        "moves": (),
        "events": 1,
        "pitches": 1,
        "starts_at_bat": True,
    }
    return Play(**{**base, **kwargs})


def test_sac_flies_and_bunts_are_not_at_bats():
    box = box_score(
        [
            _play(result=AtBatResult.SACRIFICE_FLY, batter=0),
            _play(result=AtBatResult.BUNT, batter=1),
            _play(result=AtBatResult.SINGLE, batter=2),
        ],
        1,
    )
    assert [s.at_bats for s in box.away[:3]] == [0, 0, 1]
    assert box.home[0].batters_faced == 3


def test_runs_drain_the_thrower_and_charge_the_pitcher_who_let_the_runner_on():
    walk = _play(result=AtBatResult.WALK, batter=3, pitcher=0, moves=(RunnerMove(3, 0, 1),))
    # A reliever (spot 5) gives up a hit that scores the runner spot 0 walked.
    hit = _play(
        result=AtBatResult.SINGLE,
        batter=4,
        pitcher=5,
        bases=(3, None, None),
        moves=(RunnerMove(3, 1, HOME), RunnerMove(4, 0, 1)),
        rbi=1,
        drains=1,
    )
    box = box_score([walk, hit], 1)
    assert box.home[0].runs_allowed == 1
    assert box.home[5].runs_allowed == 0
    assert (box.home[0].stamina, box.home[5].stamina) == (10, 9)


def test_runs_on_a_caught_or_forced_third_out_dont_count():
    crossed = (RunnerMove(1, 3, HOME),)
    assert not runs_count(2, AtBatResult.CAUGHT, (*crossed, RunnerMove(0, 0, OUT, OutType.CAUGHT)))
    assert not runs_count(2, AtBatResult.OUT, (*crossed, RunnerMove(0, 0, OUT, OutType.FORCE)))
    double_play = (RunnerMove(2, 1, OUT, OutType.FORCE), RunnerMove(0, 0, OUT, OutType.FORCE))
    assert not runs_count(1, AtBatResult.DOUBLE_PLAY, (*crossed, *double_play))
    assert runs_count(1, AtBatResult.CAUGHT, crossed)
    assert runs_count(2, AtBatResult.OUT, (*crossed, RunnerMove(2, 1, OUT, OutType.TAG)))


# -- the result --------------------------------------------------------------------------
def test_a_seed_gives_the_same_files_and_leaves_global_random_alone():
    random.seed(99)
    expected = random.random()
    random.seed(99)
    first = synthetic_hud(seed=11)
    assert random.random() == expected
    second = synthetic_hud(seed=11)
    assert first.encoded == second.encoded
    assert first.plays == second.plays


def test_the_seed_drawn_makes_the_same_hud_again():
    first = synthetic_hud(inning=3)
    assert synthetic_hud(inning=3, seed=first.seed).encoded == first.encoded


def test_the_snapshot_is_the_file_read_back():
    hud = synthetic_hud(
        inning=4, batting_side=Side.AWAY, outs=1, away_score=1, home_score=3, seed=3
    )
    assert hud.snapshot == pyrio.read_hud(hud.encoded, version="2.3.0")
    assert (hud.snapshot.away.score, hud.snapshot.home.score) == (1, 3)


def test_the_play_by_play_ends_at_the_moment():
    hud = synthetic_hud(inning=2, batting_side=Side.AWAY, outs=0, seed=8)
    assert hud.plays
    assert all(line.startswith(("Top 1", "Bot 1", "Top 2")) for line in hud.plays)


def test_cpu_opponent_uses_the_cpu_port():
    hud = synthetic_hud(inning=2, away_player="Me", home_player="CPU", seed=2)
    assert hud.errors == ()
    assert hud.encoded["Home Port"] == 4


def test_write_lays_out_hud_files(tmp_path):
    hud = synthetic_hud(seed=5)
    path = hud.write(tmp_path / "HudFiles")
    assert path == tmp_path / "HudFiles" / "hud.json"
    assert json.loads(path.read_text()) == thaw(hud.encoded)
    assert json.loads((tmp_path / "HudFiles" / "decoded.hud.json").read_text()) == thaw(hud.decoded)


def test_result_is_frozen():
    hud = synthetic_hud(seed=1)
    assert isinstance(hud, SyntheticHUD)
    with pytest.raises(AttributeError):
        hud.errors = ()  # type: ignore[misc]


# -- from a real game ----------------------------------------------------------------------
@pytest.fixture(scope="module")
def real_game():
    files = sorted((STAT_FILES / "2.1.1").glob("*.json"))
    assert files
    return pyrio.read_game(files[0])


def test_a_hud_from_every_event_of_a_real_game_passes_its_checks(real_game):
    last = real_game.events[-1].number
    for event in real_game.events:
        for over in (False, True):
            if over and event.number == last:
                continue  # the game's last play ends it: the client writes no file
            hud = hud_from_game(real_game, event.number, is_play_over=over)
            assert hud.errors == (), (event.number, over, hud.errors)


def test_a_hud_from_a_real_game_matches_its_event(real_game):
    event = real_game.events[50]
    snap = hud_from_game(real_game, event.number, is_play_over=True).snapshot
    assert snap.event_number == event.number
    assert snap.state.inning == event.state.inning
    assert snap.batter_spot.character is event.batter
    assert snap.play is not None
    assert snap.play.result is event.result


def test_a_hud_from_a_real_game_takes_new_players(real_game):
    hud = hud_from_game(real_game, 10, away_player="Me", home_player="CPU")
    assert (hud.encoded["Away Player"], hud.encoded["Home Player"]) == ("Me", "CPU")
    assert hud.encoded["Home Port"] == 4


def test_an_event_the_game_lacks_raises(real_game):
    with pytest.raises(ValueError, match="no event"):
        hud_from_game(real_game, 10_000)


# -- the command line ------------------------------------------------------------------------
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
            "--half",
            "top",
            "--score",
            "2-2",
            "--bases",
            "1=Toad(R),3=Mario",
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
    decoded = json.loads((out / "decoded.hud.json").read_text())
    assert decoded["Home Score"] == 2
    assert decoded["Runner 3B"]["Runner Char Id"] == "Mario"


def test_command_line_writes_from_a_stat_file(tmp_path, real_game):
    files = sorted((STAT_FILES / "2.1.1").glob("*.json"))
    code = main(
        ["--from-game", str(files[0]), "--event", "20", "--play-over", "--out-dir", str(tmp_path)]
    )
    assert code == 0
    assert json.loads((tmp_path / "hud.json").read_text())["Event Num"] == "20b"


def test_command_line_rejects_contradictions(capsys):
    assert main(["--score", "3-1", "--lead", "0"]) == 2
    assert "lead" in capsys.readouterr().err


def test_command_line_rejects_a_bad_score():
    run = subprocess.run(
        [sys.executable, "-m", "pyrio.synthetic", "--score", "two-one"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 2
    assert "AWAY-HOME" in run.stderr


# -- game endings ----------------------------------------------------------------------------
@pytest.mark.parametrize("seed", [10020, 10024, 10027])
def test_a_play_over_hud_is_never_the_play_that_ends_the_game(seed):
    # The third out of the bottom of the last inning, with the away side ahead, ends the game:
    # the client writes no file after it. Only a tied game fits, going to extra innings.
    hud = synthetic_hud(
        innings_selected=5,
        inning=5,
        batting_side=Side.HOME,
        outs=1,
        is_play_over=True,
        result=AtBatResult.DOUBLE_PLAY,
        seed=seed,
    )
    assert hud.errors == ()
    assert not hud.snapshot.is_game_over


def test_a_home_side_ten_ahead_ends_the_game_mid_inning():
    # Simulated games stop where the mercy rule stops a real one.
    for seed in range(40):
        hud = synthetic_hud(innings_selected=9, inning=4, batting_side=Side.HOME, seed=seed)
        assert hud.snapshot.home.score - hud.snapshot.away.score < 10, seed


@pytest.mark.parametrize("seed", range(5))
def test_a_play_over_count_rules_out_results(seed):
    hud = synthetic_hud(is_play_over=True, inning=4, balls=1, strikes=0, seed=seed)
    play = hud.snapshot.play
    assert play is not None
    assert play.result not in (AtBatResult.STRIKEOUT, AtBatResult.WALK)


def test_a_score_real_games_almost_never_reach_fails_fast():
    with pytest.raises(SimulationError, match="almost never"):
        synthetic_hud(inning=5, batting_side=Side.AWAY, away_score=100, home_score=100, seed=1)


# -- the result ------------------------------------------------------------------------------
def test_a_hud_is_read_only_and_prints_short():
    hud = synthetic_hud(inning=3, seed=4)
    with pytest.raises(TypeError):
        hud.encoded["Away Score"] = 99  # type: ignore[index]
    with pytest.raises(TypeError):
        hud.decoded["Away Roster 0"]["CharID"] = "Mario"
    assert len(repr(hud)) < 200
    assert str(hud).startswith(("Top 3", "Bot 3"))
    assert pyrio.read_hud(hud.encoded, version="2.3.0") == hud.snapshot


def test_star_meters_can_be_pinned_one_side_at_a_time():
    hud = synthetic_hud(home_stars=5, star_skills=True, seed=6)
    assert hud.encoded["Home Stars"] == 5


def test_two_cpu_sides_get_different_ports():
    hud = synthetic_hud(away_player="CPU", home_player="CPU", seed=2)
    assert (hud.encoded["Away Port"], hud.encoded["Home Port"]) == (4, 5)


# -- from a real game: endings and bad data ------------------------------------------------------
def test_a_hud_from_a_real_game_has_no_seed(real_game):
    assert hud_from_game(real_game, 10).seed is None


def test_the_play_that_ended_a_real_game_raises(real_game):
    last = real_game.events[-1].number
    with pytest.raises(ValueError, match="ended game"):
        hud_from_game(real_game, last, is_play_over=True)
    assert hud_from_game(real_game, last).errors == ()


def test_a_real_game_ended_by_the_mercy_rule_mid_inning_raises():
    # 2.0.2 wrote no runner movement on this game's last play, a triple that put the home side
    # ten ahead in the bottom of the 1st: the game's own end decides it.
    (path,) = (STAT_FILES / "2.0.2").glob("*Clutch1908*.json")
    game = pyrio.read_game(path)
    assert game.result.is_mercy
    with pytest.raises(ValueError, match="ended game"):
        hud_from_game(game, game.events[-1].number, is_play_over=True)


def test_a_stat_file_with_an_impossible_captain_raises_a_stat_file_error():
    game = pyrio.read_game(STAT_FILES / "1.9.5" / "game_785756763.json")
    with pytest.raises(pyrio.StatFileError, match="can't captain"):
        hud_from_game(game, game.events[0].number)


def test_a_real_game_in_a_mode_pyrio_lacks_warns(real_game):
    game = dataclasses.replace(real_game, tag_set_id=999_999)
    with pytest.warns(UserWarning, match="999999"):
        hud_from_game(game, 10)


# -- the command line: bad input -------------------------------------------------------------
@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--event", "3"], "--event needs --from-game"),
        (["--from-game", "x.json", "--event", "3", "--inning", "2"], "--inning"),
        (["--from-game", "x.json", "--event", "3", "--seed", "2"], "--seed"),
        (["--suite", "--outs", "1"], "--outs"),
        (["--count", "0"], "1 or more"),
        (["--away-positions", "Mario=P,Mario=C"], "two positions"),
    ],
)
def test_command_line_refuses_flags_that_would_be_ignored(argv, message, capsys):
    with pytest.raises(SystemExit) as exit_:
        main(argv)
    assert exit_.value.code == 2
    assert message in capsys.readouterr().err


def test_command_line_reports_a_missing_stat_file(tmp_path, capsys):
    code = main(["--from-game", str(tmp_path / "nope.json"), "--event", "1"])
    assert code == 2
    err = capsys.readouterr().err
    assert "nope.json" in err
    assert "Traceback" not in err


def test_command_line_wont_replace_a_hud_without_force(tmp_path, capsys):
    assert main(["--seed", "1", "--out-dir", str(tmp_path)]) == 0
    assert main(["--seed", "2", "--out-dir", str(tmp_path)]) == 2
    assert "--force" in capsys.readouterr().err
    assert main(["--seed", "2", "--out-dir", str(tmp_path), "--force"]) == 0
