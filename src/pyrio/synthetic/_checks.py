"""Checking a HUD three ways: its own consistency, the 2.3.0 loader's rules, and pyrio.

1. :func:`check_consistency`: the box score, the score and the bases agree, and the
   game isn't already over.
2. :func:`check_client_load`: a port of the 2.3.0 loader's checks
   (``MSB_HUDStateLoader.cpp``, ``allowLoadFromHUDJson``). Keep it in step with that file.
3. :func:`check_with_pyrio`: both files read with :func:`pyrio.read_hud` and agree.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, cast

from .._characters import Character
from .._codes import AtBatResult, Position, Side
from .._decode import read_hud
from .._errors import RioError
from .._serialize import to_jsonable
from ._play import MAX_INNINGS, game_over_after_half

if TYPE_CHECKING:
    from .._game import HUDSnapshot
    from ._hud import JsonDict

CLIENT_VERSION = "2.3.0"
MAX_CHAR_ID = 0x35  # the 2.3.0 loader rejects higher CharIDs
CPU_PLAYER = "CPU"  # how the client names a CPU opponent


def read(encoded: JsonDict) -> HUDSnapshot:
    return read_hud(encoded, version=CLIENT_VERSION)


def check_consistency(encoded: JsonDict, snap: HUDSnapshot) -> list[str]:
    """Whether the HUD's numbers agree with each other. Returns what doesn't."""
    errors: list[str] = []
    state = snap.state
    play = snap.play
    for side in (Side.AWAY, Side.HOME):
        team, other = snap.team(side), snap.team(side.other)
        positions = sorted(p.id for s, p in snap.fielding_positions.items() if s.side is side)
        if positions != list(range(9)):
            errors.append(f"{side}: positions {positions} aren't one of each")
        captain = team.captain.character
        if not captain.is_captain:
            errors.append(f"{side}: captain {captain.label} can't captain")
        for spot in team.roster:
            b = spot.batting
            if b.hits != b.singles + b.doubles + b.triples + b.home_runs:
                errors.append(f"{side} spot {spot.index}: hits aren't 1B+2B+3B+HR")
        runs = snap.inning_runs(side) or ()
        if team.score != sum(runs):
            errors.append(f"{side}: score {team.score} isn't the sum of its innings")
        if len(runs) != min(state.inning, MAX_INNINGS):
            errors.append(f"{side}: {len(runs)} inning scores in inning {state.inning}")
        line = team.batting
        if team.score < line.rbi:
            errors.append(f"{side}: {line.rbi} RBI but {team.score} runs")
        faced = sum(s.pitching.batters_faced for s in other.roster)
        appearances = line.at_bats + line.walks + line.hit_by_pitch + line.sac_flies + line.bunts
        if faced != appearances:
            errors.append(
                f"{side.other} pitchers faced {faced}, {side} came up {appearances} times"
            )
        allowed = sum(s.pitching.runs_allowed for s in other.roster)
        if allowed != team.score:
            errors.append(f"{side.other} pitchers allowed {allowed}, {side} scored {team.score}")
        for spot in other.roster:
            if not spot.was_pitcher and spot.stamina != 10:
                errors.append(
                    f"{side.other} spot {spot.index} never pitched but has stamina {spot.stamina}"
                )
    if state.batting_side is Side.AWAY and (snap.inning_runs(Side.HOME) or (0,))[-1]:
        errors.append("home has runs in an inning it hasn't batted in")
    if snap.fielder(Position.PITCHER) != snap.pitcher_spot:
        errors.append("Pitcher Roster Loc isn't the fielding side's pitcher")
    if not snap.pitcher_spot.was_pitcher:
        errors.append("the pitcher on the mound isn't marked as having pitched")
    if not snap.is_play_over and state.pitcher_stamina != snap.pitcher_spot.stamina:
        errors.append("Pitcher Stamina isn't the pitcher's stamina")
    cursor = encoded[f"{'Away' if state.batting_side is Side.AWAY else 'Home'} Batter Roster Loc"]
    if snap.batter_spot.index != cursor:
        errors.append("Batter Roster Loc isn't the batting side's batter")
    batting = snap.team(state.batting_side)
    seen: set[int] = set()
    for runner in snap.runners:
        if runner.spot.side is not batting.side:
            errors.append(f"runner {runner.spot.character.label} isn't on the batting side")
        if runner.spot.index in seen:
            errors.append(f"spot {runner.spot.index} is on the field twice")
        seen.add(runner.spot.index)
    bases = {r.initial_base for r in snap.runners if r.initial_base}
    if bases != {b for b in (1, 2, 3) if (1 << (b - 1)) & state.bases.value}:
        errors.append("the runners don't match the bases")
    if not (0 <= state.balls <= 3 and 0 <= state.strikes <= 2 and 0 <= state.outs <= 2):
        errors.append(f"impossible count or outs: {state.balls}-{state.strikes}, {state.outs} out")
    if play is not None and play.result is AtBatResult.NONE and not snap.runners:
        errors.append("a play with nobody on the field")
    errors += _game_over_before(snap)
    if snap.is_game_over:
        errors.append("the play in this file ends the game")
    return errors


def _game_over_before(snap: HUDSnapshot) -> list[str]:
    innings, mercy = snap.innings_selected, snap.mercy_rule is not False
    if innings is None:
        return []
    away_runs = snap.away_inning_runs or ()
    home_runs = snap.home_inning_runs or ()
    state = snap.state
    away = home = 0
    for inning in range(1, state.inning + 1):
        if (inning, Side.AWAY) == (state.inning, state.batting_side):
            break
        away += away_runs[inning - 1]
        if game_over_after_half(inning, Side.AWAY, away, home, innings, mercy):
            return [f"the game would have ended after the top of inning {inning}"]
        if inning == state.inning:
            break
        home += home_runs[inning - 1]
        if game_over_after_half(inning, Side.HOME, away, home, innings, mercy):
            return [f"the game would have ended after the bottom of inning {inning}"]
    lead = state.home_score - state.away_score
    if state.batting_side is Side.HOME and state.inning >= innings and lead > 0:
        return ["home leads in the bottom of the last inning: the game would be over"]
    return []


def _is_int(value: Any, low: int, high: int) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and low <= math.trunc(value) <= high
    )


def check_client_load(hud: JsonDict, p1: str, p2: str = "") -> tuple[int, list[str]]:
    """The 2.3.0 client's ``allowLoadFromHUDJson`` checks, in Python.

    ``p1`` is the local player's Rio username, ``p2`` the opponent's (``""`` for a CPU).
    Returns the loader's code (0 loads, 2 bad file, 4 player mismatch) and why. The
    TagSetID check (code 3) depends on the lobby, so it's not made here: the HUD's
    TagSetID must equal the active game mode's id, or be -1 with none.
    """
    problems: list[str] = []
    if not p1:
        return 4, ["no player 1"]

    def need(obj: JsonDict, key: str, low: int, high: int, where: str = "") -> None:
        if key not in obj or not _is_int(obj[key], low, high):
            problems.append(f"{where}{key!r} missing, not a number or out of range")

    if not isinstance(hud.get("Event Num"), str) or not hud["Event Num"][:1].isdigit():
        problems.append("'Event Num' must be a string starting with digits")
    if "TagSetID" in hud and not _is_int(hud["TagSetID"], -(2**31), 2**31 - 1):
        problems.append("'TagSetID' isn't an int")
    for key in ("Away Player", "Home Player"):
        if key in hud and not isinstance(hud[key], str):
            problems.append(f"{key!r} isn't a string")
    if problems:
        return 2, problems

    away, home = hud.get("Away Player", "").strip(), hud.get("Home Player", "").strip()
    if p1 not in (away, home):
        return 4, [f"player 1 {p1!r} is neither away ({away!r}) nor home ({home!r})"]
    opponent = home if p1 == away else away
    hud_cpu = opponent in (CPU_PLAYER, "No Player Selected")
    if hud_cpu != (not p2) or (not hud_cpu and opponent != p2):
        return 4, [f"opponent {opponent!r} in the HUD doesn't match {p2 or 'a CPU'!r}"]

    for side in ("Away", "Home"):
        for i in range(9):
            key = f"{side} Roster {i}"
            entry = hud.get(key)
            if entry is None:
                continue
            if not isinstance(entry, dict):
                problems.append(f"{key} isn't an object")
                continue
            entry = cast("JsonDict", entry)
            for f in ("CharID", "Fielding Position"):
                need(entry, f, 0, 255, f"{key} ")
            if _is_int(entry.get("Fielding Position"), 0, 8):
                if _is_int(entry.get("CharID"), 0, 255) and entry["CharID"] > MAX_CHAR_ID:
                    problems.append(f"{key} CharID {entry['CharID']} > {MAX_CHAR_ID:#x}")
                for f in ("Batting Hand", "Fielding Hand", "Superstar"):
                    need(entry, f, 0, 255, f"{key} ")
            if "Captain" in entry and not _is_int(entry["Captain"], -(2**53), 2**53):
                problems.append(f"{key} Captain isn't a number")
            ds: Any = entry.get("Defensive Stats")
            if ds is not None and "Stamina" in ds:
                need(ds, "Stamina", 0, 65535, f"{key} Defensive Stats ")
    for key, low, high in (
        ("Away Logo", 0, 2**32 - 1),
        ("Home Logo", 0, 2**32 - 1),
        ("StadiumID", 0, 255),
        ("Star Skills On", 0, 255),
        ("Innings Selected", 0, 255),
        ("Mercy On", 0, 255),
        ("Inning", 0, 255),
        ("Half Inning", 0, 255),
        ("Away Score", 0, 65535),
        ("Home Score", 0, 65535),
        ("Strikes", 0, 255),
        ("Balls", 0, 255),
        ("Outs", 0, 255),
        ("Away Stars", 0, 255),
        ("Home Stars", 0, 255),
        ("Star Chance", 0, 255),
        ("Away Batter Roster Loc", -32768, 32767),
        ("Home Batter Roster Loc", -32768, 32767),
        ("Pitcher Roster Loc", -(2**31), 2**31 - 1),
        ("Pitcher Stamina", 0, 65535),
        ("Away Hits", 0, 65535),
        ("Home Hits", 0, 65535),
    ):
        if key in hud:
            need(hud, key, low, high)
    for key in ("Away Inning Scores", "Home Inning Scores"):
        if key in hud and not (
            isinstance(hud[key], list) and all(_is_int(v, 0, 65535) for v in hud[key][:18])
        ):
            problems.append(f"{key!r} isn't a list of scores")
    for key in ("Runner 1B", "Runner 2B", "Runner 3B"):
        if key in hud:
            for f in ("Runner Roster Loc", "Runner Char Id"):
                if f in hud[key]:
                    need(hud[key], f, 0, 255, f"{key} ")
    return (2, problems) if problems else (0, [])


def check_with_pyrio(encoded: JsonDict, decoded: JsonDict) -> tuple[HUDSnapshot | None, list[str]]:
    """Both files must read as Rio 2.3.0 HUDs and decode the same. Returns the snapshot."""
    errors: list[str] = []
    snaps: list[HUDSnapshot] = []
    for name, hud in (("hud.json", encoded), ("decoded.hud.json", decoded)):
        try:
            snaps.append(read(hud))
        except RioError as err:
            errors.append(f"pyrio can't read {name}: {err}")
    if len(snaps) != 2:
        return None, errors
    enc, dec = (to_jsonable(s) for s in snaps)
    if enc != dec:
        diff = [k for k in enc if enc.get(k) != dec.get(k)]
        errors.append(f"hud.json and decoded.hud.json decode differently: {diff}")
    return snaps[0], errors


def check_all(encoded: JsonDict, decoded: JsonDict) -> tuple[HUDSnapshot | None, list[str]]:
    """Every check, in order. The loader's player check is made for whoever is player 1."""
    snap, errors = check_with_pyrio(encoded, decoded)
    if snap is not None:
        errors = check_consistency(encoded, snap) + errors
    away, home = encoded["Away Player"], encoded["Home Player"]
    p1, p2 = (away, home) if away != CPU_PLAYER else (home, away)
    code, problems = check_client_load(encoded, p1, "" if p2 == CPU_PLAYER else p2)
    if code != 0:
        errors.append(f"the 2.3.0 loader would refuse it (code {code}): {'; '.join(problems)}")
    return snap, errors


def roster_character(encoded: JsonDict, side: Side, slot: int) -> Character:
    return Character(encoded[f"{side} Roster {slot}"]["CharID"])
