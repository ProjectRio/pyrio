"""``synthetic_hud``: a HUD file for any moment of a game, simulated up to it."""

from __future__ import annotations

import json
import random
import warnings
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .._characters import Character
from .._codes import AtBatResult, Bases, DeadBallReason, OutType, Position, Side, Stadium, StealType
from ._box import box_score
from ._checks import CPU_PLAYER, check_all, read
from ._hud import HudRunner, Moment, Previous, assemble, describe, freeze, render, thaw
from ._lineup import assign_positions, pick_rosters
from ._pitches import make_pitch
from ._play import (
    FULL_STAMINA,
    MAX_INNINGS,
    MERCY_LEAD,
    Engine,
    GameState,
    Lineup,
    Play,
    Target,
    reach,
)
from ._tables import BASE_GAME, HOME, OUT, GameMode, tables

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from .._game import HUDSnapshot

INNINGS_CHOICES = (1, 3, 5, 7, 9)
NO_TAG_SET = -1  # TagSetID when no game mode is active
CONTROLLER_PORTS = range(4)  # ports 0-3 are controllers
CPU_PORTS = (4, 5)  # and 4 and 5 are CPUs
MAX_STARS = 5
_BASES = (Bases.FIRST, Bases.SECOND, Bases.THIRD)

CharacterLike = Character | str


@dataclass(frozen=True, slots=True, kw_only=True)
class SyntheticHUD:
    """A simulated HUD in both forms the client writes, and what its checks found.

    ``str(hud)`` is one line: half, inning, score, count, bases, event, teams and stadium.
    """

    encoded: Mapping[str, Any] = field(repr=False)
    """``hud.json``: coded values as ids. This is the file the 2.3.0 client loads.
    Read-only: its objects are mappings and its arrays tuples."""
    decoded: Mapping[str, Any] = field(repr=False)
    """``decoded.hud.json``: the same HUD with labels, for people to read. Read-only."""
    errors: tuple[str, ...]
    """Every check's complaints; empty when all passed."""
    plays: tuple[str, ...] = field(repr=False)
    """The game so far, a line per plate appearance."""
    seed: int | None
    """The seed that makes this HUD again with the same arguments and pyrio version, or
    ``None`` for a HUD made from a real game."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "encoded", freeze(self.encoded))
        object.__setattr__(self, "decoded", freeze(self.decoded))

    def __str__(self) -> str:
        return describe(self.decoded)

    @property
    def snapshot(self) -> HUDSnapshot:
        """The HUD as :func:`pyrio.read_hud` reads it."""
        return read(thaw(self.encoded))

    def write(self, directory: str | Path) -> Path:
        """Write ``hud.json`` and ``decoded.hud.json`` into ``directory``, the layout of a
        client's ``User/HudFiles``, and return the ``hud.json`` path.

        Makes ``directory`` if it's missing and replaces any HUD already there.
        """
        out = Path(directory)
        out.mkdir(parents=True, exist_ok=True)
        for name, hud in (("hud.json", self.encoded), ("decoded.hud.json", self.decoded)):
            (out / name).write_text(json.dumps(thaw(hud), indent=2) + "\n", encoding="utf-8")
        return out / "hud.json"


def synthetic_hud(
    *,
    tag_set_id: int | None = None,
    innings_selected: int | None = None,
    inning: int | None = None,
    batting_side: Side | None = None,
    outs: int | None = None,
    bases: Bases | Mapping[Bases, CharacterLike] | None = None,
    balls: int | None = None,
    strikes: int | None = None,
    away_score: int | None = None,
    home_score: int | None = None,
    lead: int | None = None,
    is_first_pitch: bool = False,
    is_play_over: bool = False,
    result: AtBatResult | None = None,
    batter: CharacterLike | None = None,
    pitcher: CharacterLike | None = None,
    away_roster: Sequence[CharacterLike] | None = None,
    home_roster: Sequence[CharacterLike] | None = None,
    away_captain: CharacterLike | None = None,
    home_captain: CharacterLike | None = None,
    away_positions: Mapping[CharacterLike, Position] | None = None,
    home_positions: Mapping[CharacterLike, Position] | None = None,
    duplicates: bool | None = None,
    superstars: bool | None = None,
    star_skills: bool | None = None,
    away_stars: int | None = None,
    home_stars: int | None = None,
    is_star_chance: bool | None = None,
    mercy_rule: bool = True,
    stadium: Stadium | str | None = None,
    away_player: str | None = None,
    home_player: str | None = None,
    away_port: int | None = None,
    home_port: int | None = None,
    seed: int | None = None,
) -> SyntheticHUD:
    """Simulate a game up to a moment and write the HUD a 2.3.0 client would have.

    The moment and the teams not given are drawn the way real games go. The moment:
    ``inning`` (1-based) and ``batting_side``; ``outs``; ``bases``, the occupied
    bases (``Bases.FIRST | Bases.THIRD``) or who is on them
    (``{Bases.FIRST: "Toad"}``); the count; ``away_score`` and ``home_score``
    together, or ``lead`` (the home side's lead, negative when away leads) when only
    the margin matters. ``is_first_pitch`` gives the game's very first pitch, which
    has no previous event. With ``is_play_over`` the file is the one written after a
    play (``Event Num`` ending ``b``), and ``result`` picks how the at-bat ended; the
    play can't be one that ends the game, because the client writes no file then. Its
    count is the count the final pitch was thrown on.

    Teams: ``batter`` and ``pitcher`` are at the plate and on the mound; rosters
    are in batting order; ``*_positions`` pins characters to fielding positions.
    Characters, and ``stadium``, are enum members or names as their ``parse()``
    reads them (``"Toad(R)"``, ``"bowser castle"``). Unpinned teams change pitchers
    as real players do.

    ``tag_set_id`` is the game mode, whose rules decide whether a character may be
    on the field twice (ranked modes don't allow it), whether superstars and star
    skills are on, the innings and banned characters; ``duplicates``,
    ``superstars`` and ``star_skills`` override them. The client loads the file
    only when the lobby's game mode is ``tag_set_id`` (or none, for ``None``) and
    its players are ``away_player`` and ``home_player`` (``"Player 1"`` and
    ``"Player 2"`` by default); name a side ``"CPU"`` for a CPU opponent. Ports
    0-3 are controllers and 4-5 CPUs. ``away_stars``, ``home_stars`` and
    ``is_star_chance`` set the star meters.

    A seed makes the same HUD again with the same arguments and pyrio version.

    Raises:
        ValueError: if the arguments contradict each other or the game's rules.
        SimulationError: if no simulated game reached the moment.
    """
    if seed is None:
        seed = random.SystemRandom().getrandbits(32)
    rng = random.Random(seed)
    data = tables()

    mode = BASE_GAME
    if tag_set_id is not None and tag_set_id != NO_TAG_SET:
        found = data.modes.get(tag_set_id)
        if found is None:
            warnings.warn(
                f"game mode {tag_set_id} isn't one pyrio knows: using the base game's rules",
                stacklevel=2,
            )
        else:
            mode = found
    if duplicates is not None:
        mode = replace(mode, duplicates=duplicates)
    if superstars is not None:
        mode = replace(mode, superstars=superstars)
    if star_skills is not None:
        mode = replace(mode, star_skills=star_skills)

    if innings_selected is None:
        if mode.innings is not None:
            innings_selected = mode.innings
        elif mode.innings_selected:
            innings_selected = rng.choices(
                mode.innings_selected.items, cum_weights=mode.innings_selected.cumulative
            )[0]
        else:
            innings_selected = 9
    elif innings_selected not in INNINGS_CHOICES:
        raise ValueError(f"innings_selected must be one of {INNINGS_CHOICES}")

    # -- the moment ----------------------------------------------------------------
    base_runners: dict[int, Character] = {}
    runner_mask: int | None
    if isinstance(bases, Bases):
        runner_mask = bases.value
    elif bases is None:
        runner_mask = None
    else:
        runner_mask = 0
        for key, who in bases.items():
            if key not in _BASES:
                raise ValueError(f"bases: {key!r} isn't a single base")
            base = _BASES.index(key) + 1
            runner_mask |= key.value
            base_runners[base] = _character(who)
    if (away_score is None) != (home_score is None):
        raise ValueError("give away_score and home_score together, or lead for the margin")
    score = None if away_score is None or home_score is None else (away_score, home_score)
    situation = (inning, batting_side, outs, bases, balls, strikes, score, lead, result)
    if is_first_pitch:
        if any(v is not None for v in situation) or is_play_over:
            raise ValueError("is_first_pitch can't be combined with any other part of the moment")
        inning, batting_side, outs, runner_mask, balls, strikes, score = (
            1,
            Side.AWAY,
            0,
            0,
            0,
            0,
            (0, 0),
        )
    if result is not None and not is_play_over:
        raise ValueError(
            "result needs is_play_over: an at-bat's result is only known after the play"
        )
    if result is AtBatResult.NONE:
        raise ValueError("result must be how an at-bat ended, not NONE")
    _check_range("inning", inning, 1, MAX_INNINGS)
    _check_range("outs", outs, 0, 2)
    _check_range("balls", balls, 0, 3)
    _check_range("strikes", strikes, 0, 2)
    _check_range("away_stars", away_stars, 0, MAX_STARS)
    _check_range("home_stars", home_stars, 0, MAX_STARS)
    if result is not None:
        _check_result(result, outs, runner_mask, balls, strikes)
    if score is not None:
        if min(score) < 0:
            raise ValueError("a score can't be negative")
        if lead is not None and score[1] - score[0] != lead:
            raise ValueError(f"score {score[0]}-{score[1]} isn't a home lead of {lead}")
        lead = score[1] - score[0]
    players = {
        Side.AWAY: "Player 1" if away_player is None else away_player,
        Side.HOME: "Player 2" if home_player is None else home_player,
    }
    ports = _ports(players, {Side.AWAY: away_port, Side.HOME: home_port})
    if inning is None:
        inning = rng.randint(1, innings_selected)
    if batting_side is None:
        batting_side = rng.choice((Side.AWAY, Side.HOME))
    _check_moment(inning, batting_side, innings_selected, score, lead, mercy_rule)
    if batting_side is Side.AWAY and inning > innings_selected and lead is None:
        lead = 0  # extra innings start tied
    if not mode.star_skills and (bool(away_stars) or bool(home_stars) or is_star_chance):
        raise ValueError("stars and star chances need star skills on")

    # -- the teams -----------------------------------------------------------------
    fielding_side = batting_side.other
    given_rosters = {
        Side.AWAY: _roster(away_roster),
        Side.HOME: _roster(home_roster),
    }
    captains = {Side.AWAY: _maybe(away_captain), Side.HOME: _maybe(home_captain)}
    positions_given = {
        Side.AWAY: {_character(c): p for c, p in (away_positions or {}).items()},
        Side.HOME: {_character(c): p for c, p in (home_positions or {}).items()},
    }
    batter_char = _maybe(batter)
    pitcher_char = _maybe(pitcher)
    required: dict[Side, list[Character]] = {Side.AWAY: [], Side.HOME: []}
    if batter_char is not None:
        required[batting_side].append(batter_char)
    required[batting_side].extend(base_runners.values())
    if pitcher_char is not None:
        required[fielding_side].append(pitcher_char)
    for side in (Side.AWAY, Side.HOME):
        required[side].extend(positions_given[side])
    _check_teams(
        mode,
        given_rosters,
        captains,
        positions_given,
        required,
        batter_char,
        base_runners,
        pitcher=(fielding_side, pitcher_char),
    )

    rosters = pick_rosters(
        rng, data, mode, rosters=given_rosters, captains=captains, required=required
    )
    fixed = {
        s: given_rosters[s] is not None or bool(positions_given[s]) for s in (Side.AWAY, Side.HOME)
    }
    lineups: list[Lineup] = []
    for side in (Side.AWAY, Side.HOME):
        roster, captain = rosters[side]
        pinned: dict[int, Position] = {}
        for char, position in positions_given[side].items():
            pinned[_free_slot(roster, char, pinned)] = position
        if side is fielding_side and pitcher_char is not None and fixed[side]:
            slot = _free_slot(roster, pitcher_char, pinned, position=Position.PITCHER)
            pinned[slot] = Position.PITCHER
        if mode.superstars is None:
            share = (
                mode.superstar_teams if mode.superstar_teams is not None else data.superstar_teams
            )
            is_superstar = rng.random() < share
        else:
            is_superstar = mode.superstars
        lineups.append(
            Lineup(
                side=side,
                roster=roster,
                captain=captain,
                positions=assign_positions(rng, data, roster, pinned),
                is_superstar=is_superstar,
                player=players[side],
                port=ports[side],
                is_pinned=bool(pinned),
            )
        )

    if stadium is None:
        stadium = (
            rng.choices(mode.stadiums.items, cum_weights=mode.stadiums.cumulative)[0]
            if mode.stadiums
            else rng.choice(list(Stadium))
        )
    elif isinstance(stadium, str):
        stadium = Stadium.parse(stadium)

    # -- play the game up to the moment ----------------------------------------------
    batting_lineup = lineups[0] if batting_side is Side.AWAY else lineups[1]
    target = Target(
        inning=inning,
        side=batting_side,
        outs=outs,
        bases=runner_mask,
        score=score,
        lead=lead,
        first_pitch=is_first_pitch,
        play_over=is_play_over,
        result=result,
        excluded=_excluded_results(is_play_over, balls, strikes),
        batter_slot=(
            _slot_of(rng, batting_lineup.roster, batter_char)
            if batter_char is not None and fixed[batting_side]
            else None
        ),
        runner_slots=(
            {b: _slot_of(rng, batting_lineup.roster, c) for b, c in base_runners.items()}
            if fixed[batting_side]
            else {}
        ),
    )
    engine = Engine(
        rng=rng, tables=data, mode=mode, innings_selected=innings_selected, mercy_rule=mercy_rule
    )
    state = GameState(
        lineups=(lineups[0], lineups[1]),
        stamina=([FULL_STAMINA] * 9, [FULL_STAMINA] * 9),
        cursor=[0, 0],
        score=[0, 0],
    )
    reached = reach(engine, state, target)
    at = reached.at
    plays = list(reached.plays)
    moment_play = plays[-1] if is_play_over else None

    # Put the characters asked for where the moment needs them.
    at_lineups = (at.lineups[0].copy(), at.lineups[1].copy())
    bat_at = at_lineups[0] if batting_side is Side.AWAY else at_lineups[1]
    fld_at = at_lineups[1] if batting_side is Side.AWAY else at_lineups[0]
    if not fixed[batting_side]:
        locked: set[int] = set()
        if batter_char is not None:
            _relabel(bat_at, reached.batter, batter_char, locked)
        for base, char in base_runners.items():
            slot = reached.bases[base - 1]
            assert slot is not None
            _relabel(bat_at, slot, char, locked)
    if pitcher_char is not None and not fixed[fielding_side]:
        _relabel(fld_at, fld_at.slot_at(Position.PITCHER), pitcher_char, set())

    # -- the count, the stars ------------------------------------------------------
    if is_play_over:
        assert moment_play is not None
        if balls is None:
            balls = 3 if moment_play.result is AtBatResult.WALK else rng.randint(0, 3)
        if strikes is None:
            strikes = 2 if moment_play.result is AtBatResult.STRIKEOUT else rng.randint(0, 2)
        count_pitches = 0
        earlier = sum(
            p.events for p in plays[:-1] if p is not moment_play and _same_at_bat(p, moment_play)
        )
        events = max(1, balls + strikes + 1 - earlier)
        plays[-1] = replace(moment_play, events=events, pitches=events)
        moment_play = plays[-1]
    else:
        if balls is None or strikes is None:
            b, s = rng.choices(data.counts.items, cum_weights=data.counts.cumulative)[0]
            balls = b if balls is None else balls
            strikes = s if strikes is None else strikes
        count_pitches = balls + strikes
    if not mode.star_skills:
        stars = (0, 0)
    else:
        drawn = rng.choices(data.stars.items, cum_weights=data.stars.cumulative)[0]
        stars = (
            drawn[0] if away_stars is None else away_stars,
            drawn[1] if home_stars is None else home_stars,
        )
    if is_star_chance is None:
        is_star_chance = mode.star_skills and rng.random() < data.star_chance

    # -- the box score and the HUD -----------------------------------------------------
    header_plays = plays[:-1] if is_play_over else plays
    header = box_score(header_plays, inning)
    box = box_score(plays, inning)
    pitcher_slot = moment_play.pitcher if moment_play else fld_at.slot_at(Position.PITCHER)
    batter_slot = moment_play.batter if moment_play else reached.batter
    for b in (header, box):
        spot = b.spots(fielding_side)[pitcher_slot]
        spot.was_pitcher = True
        spot.pitches_thrown += count_pitches
    previous = _previous(
        rng,
        plays[-1] if plays else None,
        at_lineups,
        count_pitches=(balls, strikes) if count_pitches else None,
        batting_side=batting_side,
        pitcher_slot=pitcher_slot,
        batter_slot=batter_slot,
        stadium=stadium,
        hazards=mode.hazards,
    )
    events_before = sum(p.events for p in plays)
    moment = Moment(
        game_id=rng.getrandbits(63),
        tag_set_id=NO_TAG_SET if tag_set_id is None else tag_set_id,
        stadium=stadium,
        innings_selected=innings_selected,
        star_skills=mode.star_skills,
        mercy_rule=mercy_rule,
        event_number=events_before - 1 if is_play_over else events_before + count_pitches,
        play_over=is_play_over,
        lineups=at_lineups,
        inning=inning,
        side=batting_side,
        balls=balls,
        strikes=strikes,
        outs=reached.outs,
        star_chance=bool(is_star_chance),
        stars=stars,
        pitcher_stamina=header.spots(fielding_side)[pitcher_slot].stamina,
        chemistry_links=0,
        outs_during_play=moment_play.outs_on_play if moment_play else 0,
        pitcher=pitcher_slot,
        batter=batter_slot,
        cursors=_cursors(at.cursor, batting_side, batter_slot),
        header=header,
        box=box,
        runners=_runners(bat_at, batter_slot, reached.bases, moment_play),
        previous=previous,
    )
    hud = assemble(moment)
    encoded = render(hud, decoded=False)
    decoded = render(hud, decoded=True)
    _snap, errors = check_all(encoded, decoded)
    return SyntheticHUD(
        encoded=encoded,
        decoded=decoded,
        errors=tuple(errors),
        plays=tuple(play_by_play(plays, at_lineups)),
        seed=seed,
    )


# -- arguments -------------------------------------------------------------------------
def _character(value: CharacterLike) -> Character:
    return value if isinstance(value, Character) else Character.parse(value)


def _maybe(value: CharacterLike | None) -> Character | None:
    return None if value is None else _character(value)


def _roster(values: Sequence[CharacterLike] | None) -> list[Character] | None:
    if values is None:
        return None
    roster = [_character(v) for v in values]
    if len(roster) != 9:
        raise ValueError(f"a roster has nine characters, not {len(roster)}")
    return roster


def _check_range(name: str, value: int | None, low: int, high: int) -> None:
    if value is not None and not low <= value <= high:
        raise ValueError(f"{name} must be {low}-{high}, not {value}")


def _check_result(
    result: AtBatResult,
    outs: int | None,
    runner_mask: int | None,
    balls: int | None,
    strikes: int | None,
) -> None:
    """Refuse a result the given count, outs or bases can't end in."""
    if result is AtBatResult.STRIKEOUT and strikes is not None and strikes != 2:
        raise ValueError(f"a strikeout comes on two strikes, not {strikes}")
    if result is AtBatResult.WALK and balls is not None and balls != 3:
        raise ValueError(f"a walk comes on three balls, not {balls}")
    needs_two_outs_left = (AtBatResult.DOUBLE_PLAY, AtBatResult.SACRIFICE_FLY)
    if result in needs_two_outs_left and outs == 2:
        raise ValueError(f"{result.label} can't happen with two out")
    needs_runner = (*needs_two_outs_left, AtBatResult.BATTER_SAFE_THROW_ELSEWHERE)
    if result in needs_runner and runner_mask == 0:
        raise ValueError(f"{result.label} needs a runner on base")


def _excluded_results(
    is_play_over: bool, balls: int | None, strikes: int | None
) -> frozenset[AtBatResult]:
    """Results the count asked for rules out for a play-over HUD's at-bat."""
    if not is_play_over:
        return frozenset()
    excluded: set[AtBatResult] = set()
    if strikes is not None and strikes != 2:
        excluded.add(AtBatResult.STRIKEOUT)
    if balls is not None and balls != 3:
        excluded.add(AtBatResult.WALK)
    return frozenset(excluded)


def _ports(players: Mapping[Side, str], given: Mapping[Side, int | None]) -> dict[Side, int]:
    """Each side's port: as given, or a controller for a player and a CPU port for a CPU."""
    for side, name in players.items():
        if not name.strip():
            raise ValueError(f"the {side.value.lower()} player needs a name")
    ports: dict[Side, int] = {}
    free_controllers = [p for p in CONTROLLER_PORTS if p not in given.values()]
    free_cpus = [p for p in CPU_PORTS if p not in given.values()]
    for side in (Side.AWAY, Side.HOME):
        is_cpu = players[side] == CPU_PLAYER
        port = given[side]
        if port is None:
            port = (free_cpus if is_cpu else free_controllers).pop(0)
        elif port not in (CPU_PORTS if is_cpu else CONTROLLER_PORTS):
            kind = "a CPU, 4-5" if is_cpu else "a controller, 0-3"
            raise ValueError(f"{side.value.lower()}_port {port} isn't {kind}")
        ports[side] = port
    if ports[Side.AWAY] == ports[Side.HOME]:
        raise ValueError(f"both sides are on port {ports[Side.AWAY]}")
    return ports


def _check_moment(
    inning: int,
    side: Side,
    innings_selected: int,
    score: tuple[int, int] | None,
    lead: int | None,
    mercy_rule: bool,
) -> None:
    """Refuse a moment the game can't reach, before simulating anything."""
    where = f"{'top' if side is Side.AWAY else 'bottom'} of inning {inning}"
    if inning == 1 and side is Side.AWAY and score is not None and score[1]:
        raise ValueError("the home side hasn't batted in the top of the 1st")
    if lead is None:
        return
    if inning == 1 and side is Side.AWAY and lead > 0:
        raise ValueError("the home side can't lead before it has batted, in the top of the 1st")
    if side is Side.HOME and inning >= innings_selected and lead > 0:
        raise ValueError(f"home leads in the {where}: the game would be over")
    if side is Side.AWAY and inning > innings_selected and lead != 0:
        raise ValueError(f"the {where} is extra innings, which start tied")
    if mercy_rule and lead >= MERCY_LEAD and (side is Side.HOME or inning > 1):
        # The home side wins the moment it leads by the mercy rule's margin
        # (endOfGameCheck in the decomp's match_flow.c).
        raise ValueError(f"home leads by {lead} in the {where}: the mercy rule would have ended it")


def _check_teams(
    mode: GameMode,
    rosters: Mapping[Side, list[Character] | None],
    captains: Mapping[Side, Character | None],
    positions: Mapping[Side, Mapping[Character, Position]],
    required: Mapping[Side, list[Character]],
    batter: Character | None,
    base_runners: Mapping[int, Character],
    *,
    pitcher: tuple[Side, Character | None],
) -> None:
    on_field: list[Character] = []
    allowed = "" if mode is BASE_GAME else f" in {mode.name}"
    for side in (Side.AWAY, Side.HOME):
        roster, captain = rosters[side], captains[side]
        if captain is not None and not captain.is_captain:
            raise ValueError(f"{captain.label} can't captain a team")
        wanted: list[Character] = [*required[side], *([captain] if captain else [])]
        team = list(dict.fromkeys(wanted))
        if len(team) > 9:
            raise ValueError(
                f"the {side.value.lower()} side is asked for {len(team)} different characters, "
                "but a team has nine"
            )
        if roster is not None:
            if captain is not None and captain not in roster:
                raise ValueError(f"{side} captain {captain.label} isn't on its roster")
            if not any(c.is_captain for c in roster):
                raise ValueError(f"the {side} roster has nobody who can captain")
            missing = [c.label for c in required[side] if c not in roster]
            if missing:
                raise ValueError(f"{', '.join(missing)} must be on the {side} roster")
            on_field.extend(roster)
        else:
            on_field.extend(team)
        if len(set(positions[side].values())) != len(positions[side]):
            raise ValueError(f"{side} positions give a position twice")
    side, pitcher_char = pitcher
    pinned_pitcher = next((c for c, at in positions[side].items() if at is Position.PITCHER), None)
    if (
        pitcher_char is not None
        and pinned_pitcher is not None
        and pinned_pitcher is not pitcher_char
    ):
        raise ValueError(
            f"pitcher is {pitcher_char.label}, but {side.value.lower()}_positions puts "
            f"{pinned_pitcher.label} on the mound"
        )
    banned = sorted(c.label for c in set(on_field) & mode.banned)
    if banned:
        raise ValueError(f"{', '.join(banned)} can't play{allowed}")
    if not mode.duplicates:
        seen: set[Character] = set()
        for char in on_field:
            if char in seen:
                raise ValueError(
                    f"{char.label} is on the field twice, but duplicate characters "
                    f"aren't allowed{allowed}"
                )
            seen.add(char)
        people: list[Character] = []
        for char in [*base_runners.values(), *([batter] if batter else [])]:
            if char in people:
                raise ValueError(
                    f"{char.label} can't be in two places at the plate and on base, "
                    f"since duplicate characters aren't allowed{allowed}"
                )
            people.append(char)


def _free_slot(
    roster: Sequence[Character],
    char: Character,
    taken: Mapping[int, Position],
    *,
    position: Position | None = None,
) -> int:
    for slot, c in enumerate(roster):
        if c is char and (slot not in taken or taken[slot] is position):
            return slot
    raise ValueError(f"{char.label} can't be given two positions")


def _slot_of(rng: random.Random, roster: Sequence[Character], char: Character) -> int:
    return rng.choice([s for s, c in enumerate(roster) if c is char])


def _relabel(lineup: Lineup, slot: int, char: Character, locked: set[int]) -> None:
    """Swap ``char`` into ``slot`` (its stats stay with the slot)."""
    roster = lineup.roster
    if roster[slot] is not char:
        sources = [j for j, c in enumerate(roster) if c is char and j not in locked]
        if not sources:
            roster[slot] = char
        else:
            j = sources[0]
            roster[slot], roster[j] = roster[j], roster[slot]
            if lineup.captain == j:
                lineup.captain = slot
            elif lineup.captain == slot:
                lineup.captain = j
    locked.add(slot)


# -- parts of the HUD -------------------------------------------------------------------
def _same_at_bat(earlier: Play, play: Play) -> bool:
    return (
        not play.starts_at_bat
        and earlier.inning == play.inning
        and earlier.side is play.side
        and earlier.batter == play.batter
        and earlier.result is AtBatResult.NONE
    )


def _cursors(cursor: tuple[int, int], side: Side, batter: int) -> tuple[int, int]:
    return (batter, cursor[1]) if side is Side.AWAY else (cursor[0], batter)


def _runners(
    lineup: Lineup,
    batter: int,
    bases: tuple[int | None, int | None, int | None],
    play: Play | None,
) -> tuple[HudRunner, ...]:
    """The batter and every runner on base as the play began, and where they ended up."""
    moves = {(m.slot, m.start): m for m in play.moves} if play else {}
    out: list[HudRunner] = []
    for start, label, slot in (
        (0, "Batter", batter),
        *((b + 1, f"{b + 1}B", bases[b]) for b in range(3)),
    ):
        if slot is None:
            continue
        move = moves.get((slot, start))
        if play is None or move is None:
            end, out_type, out_base, steal = start, OutType.NONE, 0, StealType.NONE
        else:
            end, out_type, out_base, steal = move.end, move.out_type, move.out_base, move.steal
        out.append(
            HudRunner(
                label=label,
                slot=slot,
                character=lineup.roster[slot],
                initial_base=start,
                result_base=end,
                out_type=out_type,
                out_location=out_base,
                steal=steal,
            )
        )
    return tuple(out)


def _previous(
    rng: random.Random,
    last: Play | None,
    lineups: tuple[Lineup, Lineup],
    *,
    count_pitches: tuple[int, int] | None,
    batting_side: Side,
    pitcher_slot: int,
    batter_slot: int,
    stadium: Stadium,
    hazards: bool,
) -> Previous | None:
    """The event before the moment: the last pitch of this at-bat, or the last play."""
    data = tables()

    def lineup(side: Side) -> Lineup:
        return lineups[0] if side is Side.AWAY else lineups[1]

    if count_pitches is not None:
        balls, strikes = count_pitches
        kind = (
            "ball" if rng.random() < balls / (balls + strikes) else rng.choice(("strike", "foul"))
        )
        side, pitcher, batter = batting_side.other, pitcher_slot, batter_slot
        result, rbi = AtBatResult.NONE, 0
        dead = DeadBallReason.FOUL_BALL if kind == "foul" else DeadBallReason.NONE
        fielder_position = None
    elif last is None:
        return None
    else:
        side, pitcher, batter = last.side.other, last.pitcher, last.batter
        result, rbi = last.result, last.rbi
        if result is AtBatResult.NONE:
            kind = rng.choice(("ball", "strike"))
        else:
            kind = str(result.id)
            if kind not in data.pitches:
                kind = (
                    "ball" if result in (AtBatResult.WALK, AtBatResult.HIT_BY_PITCH) else "strike"
                )
        dead = DeadBallReason.HOME_RUN if result is AtBatResult.HOME_RUN else DeadBallReason.NONE
        fielder_position = last.fielder
    fld, bat = lineup(side), lineup(side.other)
    batter_char = bat.roster[batter]
    outcome = make_pitch(
        rng,
        data,
        kind,
        batter=batter_char,
        batting_hand=batter_char.attributes.batting_stance,
        pitcher=fld.roster[pitcher],
        stadium=stadium,
        hazards=hazards,
        batter_is_superstar=bat.is_superstar,
        pitcher_is_superstar=fld.is_superstar,
        fielder=fielder_position,
    )
    fielder = None
    if outcome.fielder is not None and last is not None and count_pitches is None:
        slot = last.fielders.index(outcome.fielder.position)
        fielder = (slot, fld.roster[slot], outcome.fielder)
    return Previous(
        rbi=rbi,
        dead_ball=dead,
        result=result,
        pitcher_side=side,
        pitcher=fld.roster[pitcher],
        pitch=outcome.pitch,
        contact=outcome.contact if count_pitches is None or kind == "foul" else None,
        fielder=fielder,
    )


def play_by_play(plays: Sequence[Play], lineups: tuple[Lineup, Lineup]) -> list[str]:
    """A line per play: who batted, what happened and what it scored."""
    lines: list[str] = []
    for play in plays:
        roster = (lineups[0] if play.side is Side.AWAY else lineups[1]).roster
        half = "Top" if play.side is Side.AWAY else "Bot"
        bases = "".join(str(b + 1) if play.bases[b] is not None else "-" for b in range(3))
        moved: list[str] = []
        for m in play.moves:
            who = roster[m.slot].label
            if m.end == HOME:
                moved.append(f"{who} scored")
            elif m.end == OUT and m.start:
                moved.append(f"{who} out at {'home' if m.out_base == HOME else f'{m.out_base}B'}")
            elif play.result is AtBatResult.NONE and m.end > m.start:
                moved.append(f"{who} to {m.end}B")
        if play.result is AtBatResult.NONE:
            what = "; ".join(moved) or "pitches"
        else:
            what = f"{roster[play.batter].label}: {play.result.label}"
            if moved:
                what += f" ({', '.join(moved)})"
        lines.append(f"{half} {play.inning}, {play.outs} out, {bases}: {what}")
    return lines
