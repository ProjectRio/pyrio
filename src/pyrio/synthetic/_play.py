"""Playing a game plate appearance by plate appearance, from what real games did.

Every plate appearance is drawn from the real plate appearances that began in the same
base-out state (``_tables``): first how the runners moved before the final pitch (steals,
caught stealing, pickoffs), then the final pitch's result and where every runner ended
up, weighted toward what the batter and the pitcher do more or less often than average.
Pitchers tire as the game's own rule says (``stat_tracking.c``: a stamina point for each
run scored on a pitch and each star pitch) and are relieved as often as real players
relieve them at each stamina.

A game is aimed at its target, not found by chance: the runs each half inning scores
are drawn first, as real half innings score them and constrained to the score asked
for, then each half is played until it scores its runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from .._codes import AtBatResult, OutType, Position, Side, StealType
from .._errors import RioError
from ._tables import HOME, OUT, GameMode, Tables, category

if TYPE_CHECKING:
    import random
    from collections.abc import Sequence

    from .._characters import Character

MERCY_LEAD = 10
MAX_INNINGS = 18  # the game plays at most 18 innings, and HUDs hold 18 inning scores
RELIEF_STAMINA = 4  # a reliever needs this much (lbl_3_data_5EDC[3] in the decomp)
FULL_STAMINA = 10
HALF_TRIES = 4000
GAME_TRIES = 60
COMPOSE_TRIES = 20000
# Scores whose half innings real games add up to less often than this are refused at
# once: a half inning that scores 15 runs takes tens of thousands of tries to play.
MIN_SCORE_CHANCE = 1e-8

# Who is credited with an out made at each base: first, second, third, home.
_BASE_FIELDERS: dict[int, tuple[Position, ...]] = {
    1: (Position.FIRST_BASE,),
    2: (Position.SECOND_BASE, Position.SHORTSTOP),
    3: (Position.THIRD_BASE,),
    4: (Position.CATCHER,),
}


_CAUGHT_RESULTS = frozenset(
    {AtBatResult.CAUGHT, AtBatResult.CAUGHT_LINE_DRIVE, AtBatResult.FOUL_CATCH}
)


class SimulationError(RioError):
    """No simulated game reached the requested situation."""


@dataclass(slots=True)
class Lineup:
    """One side's team as the simulation plays it. Positions change when a pitcher is relieved."""

    side: Side
    roster: list[Character]
    """In batting order: slot ``i`` bats ``i``-th."""
    captain: int
    positions: list[Position]
    """By slot."""
    is_superstar: bool
    player: str
    port: int
    is_pinned: bool = False
    """The fielding positions stay as they are: no pitching changes."""

    def slot_at(self, position: Position) -> int:
        return self.positions.index(position)

    def copy(self) -> Lineup:
        return replace(self, roster=list(self.roster), positions=list(self.positions))


@dataclass(frozen=True, slots=True)
class RunnerMove:
    slot: int
    start: int
    """0 for the batter, else the base."""
    end: int
    """1-3, ``HOME`` or ``OUT``."""
    out_type: OutType = OutType.NONE
    steal: StealType = StealType.NONE

    @property
    def out_base(self) -> int:
        """Where an out was made, as the client writes ``Out Location``."""
        if self.out_type in (OutType.CAUGHT, OutType.STRIKEOUT, OutType.NONE):
            return 0
        if self.out_type is OutType.FORCE_BACK:
            return self.start
        return self.start + 1


@dataclass(frozen=True, slots=True, kw_only=True)
class Play:
    """A run of events in one at-bat: the whole plate appearance, or the part of it
    before its final pitch, or (from a real game) one event."""

    inning: int
    side: Side
    """The batting side."""
    batter: int
    pitcher: int
    fielders: tuple[Position, ...]
    """The fielding side's positions, by slot."""
    outs: int
    bases: tuple[int | None, int | None, int | None]
    """The batting slot on first, second and third as the play began."""
    result: AtBatResult
    """``NONE`` when the at-bat didn't end in this play."""
    outs_on_play: int
    rbi: int
    moves: tuple[RunnerMove, ...]
    events: int
    pitches: int
    starts_at_bat: bool
    star_pitches: int = 0
    star_hit: bool = False
    stolen: tuple[int, ...] = ()
    putouts: tuple[tuple[int, Position], ...] = ()
    """The fielding slot and position credited with each out."""
    fielder: Position | None = None
    """The first fielder to touch a batted ball."""
    big_play: int | None = None
    """The fielding slot credited with a big play."""
    drains: int = 0
    """Stamina the play took from its pitcher."""

    @property
    def scored(self) -> tuple[int, ...]:
        """Who scored a run that counts (a runner can cross the plate and not count)."""
        if not runs_count(self.outs, self.result, self.moves):
            return ()
        return tuple(m.slot for m in self.moves if m.end == HOME)

    @property
    def runs(self) -> int:
        return len(self.scored)

    @property
    def outs_after(self) -> int:
        return min(3, self.outs + self.outs_on_play)

    @property
    def bases_after(self) -> tuple[int | None, int | None, int | None]:
        after: list[int | None] = list(self.bases)
        for move in self.moves:
            if 1 <= move.start <= 3 and after[move.start - 1] == move.slot:
                after[move.start - 1] = None
        for move in self.moves:
            if 1 <= move.end <= 3:
                after[move.end - 1] = move.slot
        return after[0], after[1], after[2]


def runs_count(outs: int, result: AtBatResult, moves: Sequence[RunnerMove]) -> bool:
    """Whether runners crossing the plate on a play score (``stat_tracking.c``).

    They don't when the play's third out is a catch or a force: with two out before
    the play, a caught ball or any force out; with one out, two force outs.
    """
    forced = sum(1 for m in moves if m.out_type is OutType.FORCE)
    if outs == 2:
        return not (forced or result in _CAUGHT_RESULTS)
    return not (outs == 1 and forced >= 2)


def bases_mask(bases: Sequence[int | None]) -> int:
    return sum(1 << i for i, slot in enumerate(bases) if slot is not None)


@dataclass(slots=True)
class GameState:
    """What carries from one plate appearance to the next."""

    lineups: tuple[Lineup, Lineup]
    stamina: tuple[list[int], list[int]]
    cursor: list[int]
    score: list[int]

    def copy(self) -> GameState:
        return GameState(
            lineups=(self.lineups[0].copy(), self.lineups[1].copy()),
            stamina=(list(self.stamina[0]), list(self.stamina[1])),
            cursor=list(self.cursor),
            score=list(self.score),
        )

    def lineup(self, side: Side) -> Lineup:
        return self.lineups[0] if side is Side.AWAY else self.lineups[1]

    def index(self, side: Side) -> int:
        return 0 if side is Side.AWAY else 1


@dataclass(frozen=True, slots=True)
class Snapshot:
    """The game as a plate appearance began: what an ``a`` HUD written then shows."""

    lineups: tuple[Lineup, Lineup]
    stamina: tuple[tuple[int, ...], tuple[int, ...]]
    cursor: tuple[int, int]


@dataclass(slots=True)
class Engine:
    """Plays plate appearances for one game."""

    rng: random.Random
    tables: Tables
    mode: GameMode
    innings_selected: int
    mercy_rule: bool

    # -- one plate appearance --------------------------------------------------------
    def relieve(self, state: GameState, fielding: Side) -> None:
        """Change pitchers as often as real players do at the pitcher's stamina."""
        lineup = state.lineup(fielding)
        if lineup.is_pinned or self.mode.tireless_pitchers:
            return
        stamina = state.stamina[state.index(fielding)]
        pitcher = lineup.slot_at(Position.PITCHER)
        if self.rng.random() >= self.tables.relief[min(stamina[pitcher], FULL_STAMINA)]:
            return
        candidates = [
            slot for slot in range(9) if slot != pitcher and stamina[slot] >= RELIEF_STAMINA
        ]
        if not candidates:
            return
        weights = [
            self.tables.positions.get(lineup.roster[slot], (1.0,) * 9)[Position.PITCHER.id] + 1.0
            for slot in candidates
        ]
        new = self.rng.choices(candidates, weights=weights)[0]
        positions = lineup.positions
        positions[pitcher], positions[new] = positions[new], positions[pitcher]

    def plate_appearance(
        self,
        state: GameState,
        inning: int,
        batting: Side,
        outs: int,
        bases: tuple[int | None, int | None, int | None],
        *,
        result: AtBatResult | None = None,
    ) -> list[Play] | None:
        """Play one plate appearance from (outs, bases): one or two plays.

        Returns None when ``result`` can't follow from this situation.
        """
        rng, tables = self.rng, self.tables
        fielding = batting.other
        bat = state.lineup(batting)
        fld = state.lineup(fielding)
        batter = state.cursor[state.index(batting)]
        pitcher = fld.slot_at(Position.PITCHER)
        fielders = tuple(fld.positions)

        # Before the final pitch.
        before = rng.choices(
            tables.before[bases_mask(bases) + 8 * outs].items,
            cum_weights=tables.before[bases_mask(bases) + 8 * outs].cumulative,
        )[0]
        before_moves: list[RunnerMove] = []
        stolen: list[int] = []
        putouts: list[tuple[int, Position]] = []
        for move in before.moves:
            slot = bases[move.start - 1]
            if slot is None:
                continue
            out_type = OutType.TAG if move.end == OUT else OutType.NONE
            runner = RunnerMove(slot, move.start, move.end, out_type, StealType.NORMAL)
            before_moves.append(runner)
            stolen.extend([slot] * move.steals)
            if move.end == OUT:
                putouts.append(self._credit(fld, runner, None))
        pre = Play(
            inning=inning,
            side=batting,
            batter=batter,
            pitcher=pitcher,
            fielders=fielders,
            outs=outs,
            bases=bases,
            result=AtBatResult.NONE,
            outs_on_play=before.outs,
            rbi=0,
            moves=tuple(before_moves),
            events=0,
            pitches=0,
            starts_at_bat=True,
            stolen=tuple(stolen),
            putouts=tuple(putouts),
        )
        if pre.outs_after >= 3:
            if result is not None:
                return None
            events = rng.randint(1, 3)
            return [replace(pre, events=events, pitches=events)]

        # The final pitch.
        mid_outs, mid_bases = pre.outs_after, pre.bases_after
        plays, counts = tables.final[bases_mask(mid_bases) + 8 * mid_outs]
        batting_rates = tables.batting.get((bat.roster[batter], bat.is_superstar))
        pitching_rates = tables.pitching.get((fld.roster[pitcher], fld.is_superstar))
        weights: list[float] = []
        for play, n in zip(plays, counts, strict=True):
            if result is not None and play.result is not result:
                weights.append(0.0)
                continue
            c = category(play.result)
            w = n
            if batting_rates is not None:
                w *= batting_rates[c]
            if pitching_rates is not None:
                w *= pitching_rates[c]
            weights.append(w)
        if not any(weights):
            return None
        final = rng.choices(plays, weights=weights)[0]
        events_choices = tables.events_per_pa.get(final.result)
        events = 1
        if events_choices:
            events = max(
                1, rng.choices(events_choices.items, cum_weights=events_choices.cumulative)[0]
            )
        if pre.moves and events < 2:
            events = 2
        star_pitches, star_hit = self._stars(final.result)
        events = max(events, star_pitches)

        sample = None
        kind = str(final.result.id)
        if final.result not in (AtBatResult.STRIKEOUT, AtBatResult.WALK, AtBatResult.HIT_BY_PITCH):
            samples = tables.pitches.get(kind)
            if samples:
                sample = rng.choice(samples)
        fielder = sample.position if sample is not None else None
        moves: list[RunnerMove] = []
        final_putouts: list[tuple[int, Position]] = []
        for move in final.moves:
            slot = batter if move.start == 0 else mid_bases[move.start - 1]
            if slot is None:
                continue
            runner = RunnerMove(slot, move.start, move.end, move.out_type, move.steal)
            moves.append(runner)
            if move.end == OUT:
                final_putouts.append(self._credit(fld, runner, fielder))
        big_play = None
        if sample is not None and sample.action and fielder is not None:
            slot = fld.slot_at(fielder)
            if any(s == slot for s, _ in final_putouts):
                big_play = slot
        runs = (
            sum(1 for m in moves if m.end == HOME)
            if runs_count(mid_outs, final.result, moves)
            else 0
        )
        # The final pitch's play holds one pitch when runners moved before it, so the
        # plate appearance's other star pitches go to the play before.
        last_stars = min(star_pitches, 1) if pre.moves else star_pitches
        last = Play(
            inning=inning,
            side=batting,
            batter=batter,
            pitcher=pitcher,
            fielders=fielders,
            outs=mid_outs,
            bases=mid_bases,
            result=final.result,
            outs_on_play=final.outs,
            rbi=min(final.rbi, runs),
            moves=tuple(moves),
            events=1,
            pitches=1,
            starts_at_bat=not pre.moves,
            putouts=tuple(final_putouts),
            fielder=fielder,
            big_play=big_play,
            star_pitches=last_stars,
            star_hit=star_hit,
            drains=self._drains(runs, last_stars),
        )
        if pre.moves:
            pre_stars = star_pitches - last_stars
            pre = replace(
                pre,
                events=events - 1,
                pitches=events - 1,
                star_pitches=pre_stars,
                drains=self._drains(0, pre_stars),
            )
            return [pre, last]
        return [replace(last, events=events, pitches=events)]

    def _stars(self, result: AtBatResult) -> tuple[int, bool]:
        """Star pitches thrown in a plate appearance that ended in ``result``, and whether
        a hit was a star hit, as often as in real games with stars in use."""
        if not self.mode.star_skills:
            return 0, False
        rng, tables = self.rng, self.tables
        star_pitches = 0
        thrown = tables.star_pitches.get(result)
        if thrown:
            star_pitches = rng.choices(thrown.items, cum_weights=thrown.cumulative)[0]
        star_hit = result.is_hit and rng.random() < tables.star_hits.get(result, 0.0)
        return star_pitches, star_hit

    def _drains(self, runs: int, star_pitches: int) -> int:
        """Stamina a play takes (``stat_tracking.c``): a point for each run scored, and
        one for each star pitch unless the game mode spares it."""
        if self.mode.tireless_pitchers:
            return 0
        return runs + (star_pitches if self.mode.star_pitch_stamina else 0)

    def _credit(
        self, fld: Lineup, runner: RunnerMove, fielder: Position | None
    ) -> tuple[int, Position]:
        """Who gets the putout for a runner put out."""
        if runner.out_type is OutType.STRIKEOUT:
            position = Position.CATCHER
        elif runner.out_type is OutType.CAUGHT and fielder is not None:
            position = fielder
        elif runner.out_type is OutType.CAUGHT:
            position = Position.CENTER_FIELD
        else:
            base = runner.start if runner.out_type is OutType.FORCE_BACK else runner.start + 1
            position = self.rng.choice(_BASE_FIELDERS[min(max(base, 1), 4)])
        return fld.slot_at(position), position

    # -- half innings --------------------------------------------------------------
    def apply(self, state: GameState, play: Play) -> None:
        """Carry a play's effects forward: stamina, the score, the batting order."""
        fielding = play.side.other
        stamina = state.stamina[state.index(fielding)]
        stamina[play.pitcher] = max(0, stamina[play.pitcher] - play.drains)
        state.score[state.index(play.side)] += play.runs
        if play.result is not AtBatResult.NONE:
            i = state.index(play.side)
            state.cursor[i] = (state.cursor[i] + 1) % 9

    def half_inning(
        self, state: GameState, inning: int, batting: Side, *, record: bool = False
    ) -> tuple[list[Play], list[Snapshot]]:
        """Bat until three outs (or a walk-off). With ``record``, also the game as
        each plate appearance began."""
        plays: list[Play] = []
        snaps: list[Snapshot] = []
        outs = 0
        bases: tuple[int | None, int | None, int | None] = (None, None, None)
        while outs < 3:
            self.relieve(state, batting.other)
            if record:
                snaps.append(snapshot(state))
            pa = self.plate_appearance(state, inning, batting, outs, bases)
            if pa is None:
                raise SimulationError(f"no real plate appearance follows {outs} out")
            for play in pa:
                self.apply(state, play)
                plays.append(play)
            outs, bases = pa[-1].outs_after, pa[-1].bases_after
            if self.walked_off(state, inning, batting):
                break
        return plays, snaps

    def walked_off(self, state: GameState, inning: int, batting: Side) -> bool:
        return self.walked_off_score(state.score, inning, batting)

    def walked_off_score(self, score: Sequence[int], inning: int, batting: Side) -> bool:
        """The home side has won on the spot: ahead in the last inning or later, or ahead
        by the mercy rule's lead in any inning (``endOfGameCheck`` in ``match_flow.c``)."""
        return batting is Side.HOME and walked_off(
            inning, score[0], score[1], self.innings_selected, self.mercy_rule
        )

    def ends_game(self, play: Play, score: Sequence[int]) -> bool:
        """Whether ``play``, leaving the score at ``score``, ends the game."""
        if self.walked_off_score(score, play.inning, play.side):
            return True
        return play.outs_after >= 3 and game_over_after_half(
            play.inning, play.side, score[0], score[1], self.innings_selected, self.mercy_rule
        )


def walked_off(inning: int, away: int, home: int, innings_selected: int, mercy_rule: bool) -> bool:
    """With the home side batting, whether the score ends the game on the spot."""
    lead = home - away
    return lead > 0 and (inning >= innings_selected or (mercy_rule and lead >= MERCY_LEAD))


def snapshot(state: GameState) -> Snapshot:
    return Snapshot(
        lineups=(state.lineups[0].copy(), state.lineups[1].copy()),
        stamina=(tuple(state.stamina[0]), tuple(state.stamina[1])),
        cursor=(state.cursor[0], state.cursor[1]),
    )


# -- what's asked for ------------------------------------------------------------------
@dataclass(frozen=True, slots=True, kw_only=True)
class Target:
    """The moment a HUD captures, as the simulation must reach it."""

    inning: int
    side: Side
    outs: int | None = None
    bases: int | None = None
    """Occupied bases as a mask (1 first, 2 second, 4 third)."""
    score: tuple[int, int] | None = None
    lead: int | None = None
    first_pitch: bool = False
    play_over: bool = False
    result: AtBatResult | None = None
    excluded: frozenset[AtBatResult] = frozenset()
    """Results the play can't have (its count rules them out)."""
    batter_slot: int | None = None
    runner_slots: dict[int, int] = field(default_factory=dict[int, int])
    """Base (1-3) to the batting slot that must be on it."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Reached:
    """A simulated game up to the moment asked for."""

    plays: tuple[Play, ...]
    """Every play before the moment, and for a play-over HUD the play itself last."""
    at: Snapshot
    """The game as the plate appearance at the moment began."""
    outs: int
    bases: tuple[int | None, int | None, int | None]
    """The situation in the HUD's header."""
    batter: int


def halves_before(inning: int, side: Side) -> list[tuple[int, Side]]:
    """Every half inning played in full before (inning, side), in order."""
    halves: list[tuple[int, Side]] = []
    for inn in range(1, inning + 1):
        for s in (Side.AWAY, Side.HOME):
            if (inn, s) == (inning, side):
                return halves
            halves.append((inn, s))
    return halves


def game_over_after_half(
    inning: int, batting: Side, away: int, home: int, innings_selected: int, mercy_rule: bool
) -> bool:
    """Whether the game ends as this half inning ends (pyrio's ``is_game_over`` rule)."""
    lead = home - away
    regulation = inning >= innings_selected
    mercy = mercy_rule and abs(lead) >= MERCY_LEAD
    if batting is Side.AWAY:
        return lead > 0 and (regulation or mercy)
    return (regulation and lead != 0) or mercy


def _sum_to(rng: random.Random, probs: Sequence[float], n: int, total: int) -> list[int] | None:
    """``n`` draws from ``probs`` conditioned to add up to ``total`` (None if they can't)."""
    if total < 0:
        return None
    if n == 0:
        return [] if total == 0 else None
    # ways[k][s]: chance k draws add to s.
    ways = [[0.0] * (total + 1) for _ in range(n + 1)]
    ways[0][0] = 1.0
    for k in range(1, n + 1):
        prev, cur = ways[k - 1], ways[k]
        for s in range(total + 1):
            cur[s] = sum(prev[s - r] * p for r, p in enumerate(probs[: s + 1]))
    if ways[n][total] < MIN_SCORE_CHANCE:
        return None
    out: list[int] = []
    left = total
    for k in range(n, 0, -1):
        options = [(r, p * ways[k - 1][left - r]) for r, p in enumerate(probs[: left + 1])]
        r = rng.choices([r for r, _ in options], weights=[w for _, w in options])[0]
        out.append(r)
        left -= r
    return out


def compose_runs(
    rng: random.Random,
    probs: Sequence[float],
    target: Target,
    innings_selected: int,
    mercy_rule: bool,
) -> tuple[list[int], int]:
    """Runs for each full half before the moment, and runs so far in the current half.

    Drawn as real half innings score, so that the score at the moment is the one asked
    for and no half before it ends the game.
    """
    halves = halves_before(target.inning, target.side)
    n_away = sum(1 for _, s in halves if s is Side.AWAY) + (target.side is Side.AWAY)
    n_home = sum(1 for _, s in halves if s is Side.HOME) + (target.side is Side.HOME)
    cumulative = [0.0]
    for p in probs:
        cumulative.append(cumulative[-1] + p)
    values = list(range(len(probs)))

    def free(n: int) -> list[int]:
        return rng.choices(values, cum_weights=cumulative[1:], k=n)

    for _ in range(COMPOSE_TRIES):
        if target.first_pitch:
            away_runs, home_runs = [0] * n_away, [0] * n_home
        elif target.score is not None:
            a = _sum_to(rng, probs, n_away, target.score[0])
            h = _sum_to(rng, probs, n_home, target.score[1])
            if a is None or h is None:
                raise SimulationError(
                    f"real half innings almost never add up to "
                    f"{target.score[0]}-{target.score[1]} by inning {target.inning}"
                )
            away_runs, home_runs = a, h
        elif target.lead is not None:
            away_runs = free(n_away)
            h = _sum_to(rng, probs, n_home, sum(away_runs) + target.lead)
            if h is None:
                continue
            home_runs = h
        else:
            away_runs, home_runs = free(n_away), free(n_home)
        rng.shuffle(away_runs)
        rng.shuffle(home_runs)
        ordered: list[int] = []
        a_iter, h_iter = iter(away_runs), iter(home_runs)
        away = home = 0
        ok = True
        for inning, side in halves:
            runs = next(a_iter) if side is Side.AWAY else next(h_iter)
            ordered.append(runs)
            if side is Side.AWAY:
                away += runs
            else:
                home += runs
            if game_over_after_half(inning, side, away, home, innings_selected, mercy_rule):
                ok = False
                break
        if not ok:
            continue
        current = next(a_iter) if target.side is Side.AWAY else next(h_iter)
        if target.side is Side.AWAY:
            away += current
        else:
            home += current
        if target.side is Side.HOME and walked_off(
            target.inning, away, home, innings_selected, mercy_rule
        ):
            continue  # the home side would already have won
        return ordered, current
    raise SimulationError(
        f"no real-looking game reaches inning {target.inning} "
        f"({'top' if target.side is Side.AWAY else 'bottom'}) with that score"
    )


def reach(engine: Engine, state: GameState, target: Target) -> Reached:
    """Play a game up to the moment ``target`` describes."""
    rng = engine.rng
    halves = halves_before(target.inning, target.side)
    for _ in range(GAME_TRIES):
        runs, current = compose_runs(
            rng, engine.tables.half_runs, target, engine.innings_selected, engine.mercy_rule
        )
        game = state.copy()
        plays: list[Play] = []
        for (inning, side), wanted in zip(halves, runs, strict=True):
            for _ in range(HALF_TRIES):
                trial = game.copy()
                half, _snaps = engine.half_inning(trial, inning, side)
                if sum(p.runs for p in half) == wanted:
                    game = trial
                    plays.extend(half)
                    break
            else:
                break
        else:
            found = _cut(engine, game, target, current)
            if found is not None:
                before, reached = found
                return replace(reached, plays=(*plays, *before, *reached.plays))
    raise SimulationError(
        f"no simulated game reached inning {target.inning} "
        f"({'top' if target.side is Side.AWAY else 'bottom'}) in that situation"
    )


def _cut(
    engine: Engine, game: GameState, target: Target, current_runs: int
) -> tuple[list[Play], Reached] | None:
    """Play the current half until it passes a moment that fits."""
    rng = engine.rng
    batting = target.side
    i = game.index(batting)
    for _ in range(HALF_TRIES):
        trial = game.copy()
        half, snaps = engine.half_inning(trial, target.inning, batting, record=True)
        # Each plate appearance's plays, with the game as it began.
        appearances: list[tuple[int, list[Play]]] = []
        for k, play in enumerate(half):
            if play.starts_at_bat or not appearances:
                appearances.append((k, [play]))
            else:
                appearances[-1][1].append(play)
        fits: list[tuple[int, Play, Snapshot]] = []
        runs = 0
        score = list(game.score)
        for (k, pa), snap in zip(appearances, snaps, strict=True):
            if target.first_pitch:
                if k == 0:
                    fits.append((k, pa[0], snap))
                break
            if target.play_over:
                final = pa[-1]
                runs_before = runs + sum(p.runs for p in pa[:-1])
                if final.result is not AtBatResult.NONE and _fits(
                    target, final, final.outs, final.bases, runs_before, current_runs
                ):
                    after = list(score)
                    after[i] += runs_before + final.runs
                    if not engine.ends_game(final, after):  # no file follows the last play
                        fits.append((k + len(pa) - 1, final, snap))
            elif _fits(target, pa[0], pa[0].outs, pa[0].bases, runs, current_runs):
                fits.append((k, pa[0], snap))
            runs += sum(p.runs for p in pa)
            if runs > current_runs:
                break
            score_now = list(score)
            score_now[i] += runs
            if engine.walked_off_score(score_now, target.inning, batting):
                break
        if not fits:
            continue
        k, play, snap = rng.choice(fits)
        if target.play_over:
            return half[:k], Reached(
                plays=(half[k],), at=snap, outs=play.outs, bases=play.bases, batter=play.batter
            )
        return half[:k], Reached(
            plays=(), at=snap, outs=play.outs, bases=play.bases, batter=play.batter
        )
    return None


def _fits(
    target: Target,
    play: Play,
    outs: int,
    bases: tuple[int | None, int | None, int | None],
    runs: int,
    wanted_runs: int,
) -> bool:
    if runs != wanted_runs:
        return False
    if target.outs is not None and outs != target.outs:
        return False
    if target.bases is not None and bases_mask(bases) != target.bases:
        return False
    if target.result is not None and play.result is not target.result:
        return False
    if play.result in target.excluded:
        return False
    if target.batter_slot is not None and play.batter != target.batter_slot:
        return False
    return all(bases[base - 1] == slot for base, slot in target.runner_slots.items())
