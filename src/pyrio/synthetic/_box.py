"""The box score a HUD reports, counted from plays the way the game counts it.

The rules were checked against Rio Web's database (every complete game from 2.0.0 on):
an at-bat is any result but a walk, a hit by pitch, a bunt or a sacrifice fly; a
pitcher faces every batter whose at-bat ended while pitching; earned runs are the runs
allowed. Stamina follows the decomp (``stat_tracking.c``): ten to start, a point lost
for each run scored on a pitch and for each star pitch.

A run drains the pitcher who threw the pitch it scored on, but is charged to the pitcher
who let that runner on (``pitcherWhoLetRunnerOnBase``, set as the batter steps in and
carried from base to base): a reliever's stamina pays for inherited runners that his
line doesn't show.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .._codes import AtBatResult, Position, Side
from ._play import FULL_STAMINA
from ._tables import HOME, OUT

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ._play import Play

NOT_AT_BATS = frozenset(
    {
        AtBatResult.NONE,
        AtBatResult.WALK,
        AtBatResult.HIT_BY_PITCH,
        AtBatResult.BUNT,
        AtBatResult.SACRIFICE_FLY,
    }
)


@dataclass(slots=True)
class Spot:
    """One roster spot's lines so far, under the HUD's own names."""

    at_bats: int = 0
    hits: int = 0
    singles: int = 0
    doubles: int = 0
    triples: int = 0
    home_runs: int = 0
    bunts: int = 0
    sac_flies: int = 0
    strikeouts: int = 0
    walks: int = 0
    hit_by_pitch: int = 0
    rbi: int = 0
    stolen_bases: int = 0
    star_hits: int = 0
    batters_faced: int = 0
    runs_allowed: int = 0
    walks_allowed: int = 0
    hit_batters: int = 0
    hits_allowed: int = 0
    home_runs_allowed: int = 0
    pitches_thrown: int = 0
    stamina: int = FULL_STAMINA
    was_pitcher: bool = False
    strikeouts_pitched: int = 0
    star_pitches: int = 0
    big_plays: int = 0
    outs_pitched: int = 0
    batters_per_position: Counter[Position] = field(default_factory=Counter[Position])
    batter_outs_per_position: Counter[Position] = field(default_factory=Counter[Position])
    outs_per_position: Counter[Position] = field(default_factory=Counter[Position])


@dataclass(slots=True)
class BoxScore:
    """Both teams' spots, and the runs per inning."""

    away: list[Spot] = field(default_factory=lambda: [Spot() for _ in range(9)])
    home: list[Spot] = field(default_factory=lambda: [Spot() for _ in range(9)])
    away_innings: list[int] = field(default_factory=list[int])
    home_innings: list[int] = field(default_factory=list[int])
    responsible: dict[int, int] = field(default_factory=dict[int, int])
    """Batting slot to the pitcher who let that runner on, this half inning."""
    half: tuple[int, Side] | None = None

    def spots(self, side: Side) -> list[Spot]:
        return self.away if side is Side.AWAY else self.home

    def innings(self, side: Side) -> list[int]:
        return self.away_innings if side is Side.AWAY else self.home_innings

    def score(self, side: Side) -> int:
        return sum(self.innings(side))

    def hits(self, side: Side) -> int:
        return sum(s.hits for s in self.spots(side))

    def add(self, play: Play) -> None:
        batting = self.spots(play.side)
        fielding = self.spots(play.side.other)
        pitcher = fielding[play.pitcher]
        pitcher.was_pitcher = True
        pitcher.pitches_thrown += play.pitches
        pitcher.star_pitches += play.star_pitches
        pitcher.stamina = max(0, pitcher.stamina - play.drains)
        innings = self.innings(play.side)
        while len(innings) < play.inning:
            innings.append(0)
        innings[play.inning - 1] += play.runs
        if self.half != (play.inning, play.side):
            self.half = (play.inning, play.side)
            self.responsible.clear()
        scored = play.scored
        for move in play.moves:
            if move.start == 0 and move.end != OUT:
                self.responsible[move.slot] = play.pitcher
            if move.end == HOME and move.slot in scored:
                fielding[self.responsible.pop(move.slot, play.pitcher)].runs_allowed += 1
            elif move.end == OUT:
                self.responsible.pop(move.slot, None)
        pitcher.outs_pitched += play.outs_on_play
        for slot in play.stolen:
            batting[slot].stolen_bases += 1
        for slot, position in play.putouts:
            fielding[slot].outs_per_position[position] += 1
        if play.big_play is not None:
            fielding[play.big_play].big_plays += 1
        for slot, position in enumerate(play.fielders):
            fielding[slot].batter_outs_per_position[position] += play.outs_on_play
        result = play.result
        if result is AtBatResult.NONE:
            return
        for slot, position in enumerate(play.fielders):
            fielding[slot].batters_per_position[position] += 1
        batter = batting[play.batter]
        batter.rbi += play.rbi
        pitcher.batters_faced += 1
        if result not in NOT_AT_BATS:
            batter.at_bats += 1
        if result.is_hit:
            batter.hits += 1
            pitcher.hits_allowed += 1
            if play.star_hit:
                batter.star_hits += 1
            if result is AtBatResult.SINGLE:
                batter.singles += 1
            elif result is AtBatResult.DOUBLE:
                batter.doubles += 1
            elif result is AtBatResult.TRIPLE:
                batter.triples += 1
            else:
                batter.home_runs += 1
                pitcher.home_runs_allowed += 1
        elif result is AtBatResult.STRIKEOUT:
            batter.strikeouts += 1
            pitcher.strikeouts_pitched += 1
        elif result is AtBatResult.WALK:
            batter.walks += 1
            pitcher.walks_allowed += 1
        elif result is AtBatResult.HIT_BY_PITCH:
            batter.hit_by_pitch += 1
            pitcher.hit_batters += 1
        elif result is AtBatResult.BUNT:
            batter.bunts += 1
        elif result is AtBatResult.SACRIFICE_FLY:
            batter.sac_flies += 1


def box_score(plays: Iterable[Play], inning: int) -> BoxScore:
    """The box score after ``plays``, with an inning entry for every inning up to ``inning``."""
    box = BoxScore()
    for play in plays:
        box.add(play)
    for side in (Side.AWAY, Side.HOME):
        innings = box.innings(side)
        while len(innings) < inning:
            innings.append(0)
    return box
