"""The real-game tables the simulation draws from.

``_data/tables.json.gz`` is written by ``tools/build_synthetic_tables.py`` from a copy of
Rio Web's database (the rio-data skill's pull): what plate appearances did from each
base-out state, per-character rates, positions and picks, relief, stars, real pitches and
swings, and the rules of each game mode. It loads on first use, never at import.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from .._characters import Character
from .._codes import AtBatResult, OutType, Position, Stadium, StealType

if TYPE_CHECKING:
    from collections.abc import Mapping

T = TypeVar("T")
K = TypeVar("K")
V = TypeVar("V")

HOME = 4
"""A move's end base when the runner scored."""
OUT = 255
"""A move's end base when the runner was put out."""

CATEGORIES = ("strikeout", "walk", "single", "double", "triple", "home_run", "out")
_CATEGORY_OF = {
    AtBatResult.STRIKEOUT: 0,
    AtBatResult.WALK: 1,
    AtBatResult.HIT_BY_PITCH: 1,
    AtBatResult.SINGLE: 2,
    AtBatResult.DOUBLE: 3,
    AtBatResult.TRIPLE: 4,
    AtBatResult.HOME_RUN: 5,
}


def category(result: AtBatResult) -> int:
    """The batting category a result counts toward in the per-character multipliers."""
    return _CATEGORY_OF.get(result, len(CATEGORIES) - 1)


@dataclass(frozen=True, slots=True)
class Choices(Generic[T]):
    """Things to draw from, with cumulative weights for ``Random.choices``."""

    items: tuple[T, ...]
    cumulative: tuple[float, ...]

    def __bool__(self) -> bool:
        return bool(self.items)


def choices_of(pairs: list[tuple[T, float]]) -> Choices[T]:
    total = 0.0
    items: list[T] = []
    cumulative: list[float] = []
    for item, weight in pairs:
        if weight <= 0:
            continue
        total += weight
        items.append(item)
        cumulative.append(total)
    return Choices(tuple(items), tuple(cumulative))


@dataclass(frozen=True, slots=True)
class Move:
    """Where one runner (``start`` 0 is the batter) ended up on a play."""

    start: int
    end: int
    """1-3 a base, ``HOME`` scored, ``OUT`` put out."""
    out_type: OutType
    steal: StealType
    steals: int = 0
    """Bases stolen on the way, for moves made before the final pitch."""


@dataclass(frozen=True, slots=True)
class FinalPlay:
    """What a plate appearance's final pitch did, as seen in a real game."""

    result: AtBatResult
    outs: int
    rbi: int
    moves: tuple[Move, ...]


@dataclass(frozen=True, slots=True)
class BeforePlay:
    """How the runners moved before a plate appearance's final pitch (steals, pickoffs)."""

    outs: int
    moves: tuple[Move, ...]


@dataclass(frozen=True, slots=True)
class PitchSample:
    """A real pitch, and the swing and first fielder if there were any."""

    pitch_type: int
    charge_type: int
    speed: int
    swing: int
    strike_zone_location: float | None
    in_strike_zone: bool
    bat_x: float
    bat_z: float
    contact_type: int | None
    charge_power_up: float
    charge_power_down: float
    push_pull: int
    stick: int
    swing_frame: int
    ball_x: float
    ball_z: float
    rng: tuple[int, int, int]
    primary_result: int | None
    secondary_result: int | None
    position: Position | None
    action: int
    jumped: bool
    bobble: int
    manual_select: int


@dataclass(frozen=True, slots=True)
class GameMode:
    """A Rio game mode (a Rio Web tag set): the rules its tags set, and how it's played."""

    id: int
    name: str
    duplicates: bool
    """Characters may be picked more than once."""
    superstars: bool | None
    """``False`` when the mode turns superstars off; ``None`` when players choose."""
    star_skills: bool
    innings: int | None
    unlimited_extra_innings: bool
    star_pitch_stamina: bool
    """Star pitches tire the pitcher (the game's default)."""
    tireless_pitchers: bool
    hazards: bool
    banned: frozenset[Character]
    superstar_teams: float | None
    """The share of teams in the mode's games with every character starred."""
    stadiums: Choices[Stadium] | None
    innings_selected: Choices[int] | None


BASE_GAME = GameMode(
    id=-1,
    name="no game mode",
    duplicates=False,
    superstars=None,
    star_skills=True,
    innings=None,
    unlimited_extra_innings=False,
    star_pitch_stamina=True,
    tireless_pitchers=False,
    hazards=True,
    banned=frozenset(),
    superstar_teams=None,
    stadiums=None,
    innings_selected=None,
)


@dataclass(frozen=True, slots=True)
class Tables:
    """Everything the simulation draws from. See the module docstring. Read-only: its
    mappings are ``MappingProxyType`` and its sequences tuples."""

    games: int
    before: Mapping[int, Choices[BeforePlay]]
    final: Mapping[int, tuple[tuple[FinalPlay, ...], tuple[float, ...]]]
    """Per state, the plays and their counts (weighted per batter and pitcher when drawn)."""
    events_per_pa: Mapping[AtBatResult, Choices[int]]
    counts: Choices[tuple[int, int]]
    half_runs: tuple[float, ...]
    """The chance a half inning scores 0, 1, 2, ... runs."""
    batting: Mapping[tuple[Character, bool], tuple[float, ...]]
    pitching: Mapping[tuple[Character, bool], tuple[float, ...]]
    relief: tuple[float, ...]
    """The chance a pitcher with each stamina (0-10) is relieved before a plate appearance."""
    positions: Mapping[Character, tuple[float, ...]]
    picks: Mapping[Character, tuple[int, int]]
    """How often each character is picked, and picked as captain."""
    order: Mapping[Character, tuple[float, ...]]
    """How often each character bats in each spot of the order."""
    superstar_teams: float
    stars: Choices[tuple[int, int]]
    """Stars as a plate appearance starts: (batting side's, fielding side's)."""
    star_chance: float
    star_pitches: Mapping[AtBatResult, Choices[int]]
    """Star pitches thrown in a plate appearance, by how it ended (games with stars in use)."""
    star_hits: Mapping[AtBatResult, float]
    """The chance a hit was a star hit, by result (games with stars in use)."""
    pitches: Mapping[str, tuple[PitchSample, ...]]
    """Real pitches by what they led to: an ``AtBatResult`` id, ``"ball"``, ``"strike"``
    or ``"foul"``."""
    modes: Mapping[int, GameMode]

    def state_key(self, outs: int, bases: int) -> int:
        return outs * 8 + bases


_DATA = files("pyrio.synthetic").joinpath("_data")


@cache
def tables() -> Tables:
    """The tables, read once, read-only."""
    raw: dict[str, Any] = json.loads(gzip.decompress(_DATA.joinpath("tables.json.gz").read_bytes()))
    before = {
        int(key): choices_of(
            [
                (
                    BeforePlay(
                        outs=outs,
                        moves=tuple(
                            Move(start, end, OutType.NONE, StealType.NONE, steals)
                            for start, end, steals in moves
                        ),
                    ),
                    float(n),
                )
                for n, outs, moves in rows
            ]
        )
        for key, rows in raw["before"].items()
    }
    star_hits = {AtBatResult(int(r)): no_yes for r, no_yes in raw["star_hits"].items()}
    return Tables(
        games=raw["source"]["games"],
        before=_ro(before),
        final=_ro({int(key): _finals(rows) for key, rows in raw["final"].items()}),
        events_per_pa=_ro(
            {
                AtBatResult(int(result)): choices_of(list(enumerate(map(float, hist))))
                for result, hist in raw["events_per_pa"].items()
            }
        ),
        counts=choices_of([((b, s), float(n)) for b, s, n in raw["counts"] if b <= 3 and s <= 2]),
        half_runs=_normalised(raw["half_runs"]),
        batting=_ro(_multipliers(raw["batting"])),
        pitching=_ro(_multipliers(raw["pitching"])),
        relief=tuple(float(p) for p in raw["relief"]),
        positions=_ro(
            {Character(int(c)): tuple(map(float, v)) for c, v in raw["positions"].items()}
        ),
        picks=_ro({Character(int(c)): (v[0], v[1]) for c, v in raw["picks"].items()}),
        order=_ro({Character(int(c)): tuple(map(float, v)) for c, v in raw["order"].items()}),
        superstar_teams=float(raw["superstar_teams"]),
        stars=choices_of([((b, f), float(n)) for b, f, n in raw["stars"]]),
        star_chance=float(raw["star_chance"]),
        star_pitches=_ro(
            {
                AtBatResult(int(result)): choices_of(list(enumerate(map(float, hist))))
                for result, hist in raw["star_pitches"].items()
            }
        ),
        star_hits=_ro({r: yes / (no + yes) for r, (no, yes) in star_hits.items() if no + yes}),
        pitches=_ro(
            {
                kind: tuple(
                    _pitch(dict(zip(raw["pitch_fields"], row, strict=True))) for row in rows
                )
                for kind, rows in raw["pitches"].items()
            }
        ),
        modes=_ro({int(k): _mode(int(k), v) for k, v in raw["modes"].items()}),
    )


def _ro(mapping: dict[K, V]) -> Mapping[K, V]:
    return MappingProxyType(mapping)


def _finals(rows: list[Any]) -> tuple[tuple[FinalPlay, ...], tuple[float, ...]]:
    plays: list[FinalPlay] = []
    counts: list[float] = []
    for n, result, outs, rbi, moves in rows:
        plays.append(
            FinalPlay(
                result=AtBatResult(result),
                outs=outs,
                rbi=rbi,
                moves=tuple(
                    Move(start, end, OutType(out_type), StealType(steal))
                    for start, end, out_type, steal in moves
                ),
            )
        )
        counts.append(float(n))
    return tuple(plays), tuple(counts)


def _normalised(counts: list[int]) -> tuple[float, ...]:
    total = sum(counts)
    return tuple(n / total for n in counts)


def _multipliers(raw: dict[str, list[float]]) -> dict[tuple[Character, bool], tuple[float, ...]]:
    out: dict[tuple[Character, bool], tuple[float, ...]] = {}
    for key, values in raw.items():
        char, star = key.split(",")
        out[(Character(int(char)), star == "1")] = tuple(values)
    return out


def _int(value: Any, default: int = 0) -> int:
    return default if value is None else int(value)


def _float(value: Any) -> float:
    return 0.0 if value is None else float(value)


def _pitch(row: dict[str, Any]) -> PitchSample:
    position = row["position"]
    return PitchSample(
        pitch_type=_int(row["pitch_type"]),
        charge_type=_int(row["charge_pitch_type"]),
        speed=_int(row["pitch_speed"]),
        swing=_int(row["type_of_swing"]),
        strike_zone_location=row["ball_position_strikezone"],
        in_strike_zone=bool(row["in_strikezone"]),
        bat_x=_float(row["bat_x_contact_pos"]),
        bat_z=_float(row["bat_z_contact_pos"]),
        contact_type=None if row["type_of_contact"] is None else int(row["type_of_contact"]),
        charge_power_up=_float(row["charge_power_up"]),
        charge_power_down=_float(row["charge_power_down"]),
        push_pull=_int(row["input_direction"]),
        stick=_int(row["input_direction_stick"]),
        swing_frame=_int(row["frame_of_swing_upon_contact"], 5),
        ball_x=_float(row["ball_x_contact_pos"]),
        ball_z=_float(row["ball_z_contact_pos"]),
        rng=(_int(row["rng1"]), _int(row["rng2"]), _int(row["rng3"])),
        primary_result=None if row["primary_result"] is None else int(row["primary_result"]),
        secondary_result=None if row["secondary_result"] is None else int(row["secondary_result"]),
        position=None if position is None else Position(int(position)),
        action=_int(row["action"]),
        jumped=bool(_int(row["jump"])),
        bobble=_int(row["bobble"]),
        manual_select=_int(row["manual_select"]),
    )


def _mode(tag_set_id: int, raw: dict[str, Any]) -> GameMode:
    stadiums = raw.get("stadiums")
    innings = raw.get("innings_selected")
    return GameMode(
        id=tag_set_id,
        name=raw["name"],
        duplicates=raw["duplicates"],
        superstars=raw["superstars"],
        star_skills=raw["star_skills"],
        innings=raw["innings"],
        unlimited_extra_innings=raw["unlimited_extra_innings"],
        star_pitch_stamina=raw["star_pitch_stamina"],
        tireless_pitchers=raw["tireless_pitchers"],
        hazards=raw["hazards"],
        banned=frozenset(Character(c) for c in raw["banned"]),
        superstar_teams=raw.get("superstar_teams"),
        stadiums=None
        if stadiums is None
        else choices_of([(Stadium(i), float(n)) for i, n in enumerate(stadiums)]),
        innings_selected=None
        if innings is None
        else choices_of([(int(k), float(n)) for k, n in innings.items()]),
    )
