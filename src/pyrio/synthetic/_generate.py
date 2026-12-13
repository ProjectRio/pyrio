"""The generator behind :func:`pyrio.synthetic.synthetic_hud`.

It plays a game forward plate appearance by plate appearance, stops at a random (or
requested) moment, and builds the HUD the 2.3.0 client would have written there, in both
forms the client writes: ``hud.json`` (encoded ids, the file the client loads) and
``decoded.hud.json`` (labels, for people to read). Every HUD is checked three ways:
internal consistency, the checks the 2.3.0 loader makes (``MSB_HUDStateLoader.cpp``),
and a round trip through :func:`pyrio.read_hud`.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from .._characters import Character, CharacterFamily
from .._codes import (
    AtBatResult,
    ChargeType,
    ContactType,
    DeadBallReason,
    FielderAction,
    FielderBobble,
    Hand,
    InputDirection,
    ManualSelect,
    MoonshotStatus,
    OutType,
    PitchType,
    Position,
    PrimaryContactResult,
    PushPull,
    SecondaryContactResult,
    Stadium,
    StealType,
    SwingType,
)
from .._decode import read_hud
from .._errors import RioError
from .._serialize import to_jsonable
from .._team_names import TeamName, team_name

if TYPE_CHECKING:
    from .._game import HUDSnapshot

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
CLIENT_VERSION = "2.3.0"
VALID_INNINGS_SELECTED = [1, 3, 5, 7, 9]
MAX_INNINGS = 18  # the client writes at most 18 inning scores
MERCY_LEAD = 10  # pyrio's MERCY_LEAD: a lead this size ends the game
MAX_CHAR_ID = 0x35  # the 2.3.0 loader rejects higher CharIDs
CPU_PLAYER = "CPU"  # how the client names a CPU opponent
CPU_PORT = 4  # ports 4 and 5 are CPUs; 0-3 are controllers
NO_TAG_SET = -1  # TagSetID when no game mode is active
MAX_ATTEMPTS = 20000  # rejection-sampling budget per HUD

ALL_CHARACTERS = list(Character)
CAPTAINS = [c for c in Character if c.is_captain]
INFIELD = [
    Position.PITCHER,
    Position.CATCHER,
    Position.FIRST_BASE,
    Position.SECOND_BASE,
    Position.THIRD_BASE,
    Position.SHORTSTOP,
]
OUTFIELD = [Position.LEFT_FIELD, Position.CENTER_FIELD, Position.RIGHT_FIELD]

# Rough fielder spots in world units: x is positive toward right field, z is depth.
FIELDER_SPOTS = {
    Position.PITCHER: (0.0, 18.0),
    Position.CATCHER: (0.0, -2.0),
    Position.FIRST_BASE: (15.0, 22.0),
    Position.SECOND_BASE: (8.0, 32.0),
    Position.THIRD_BASE: (-15.0, 22.0),
    Position.SHORTSTOP: (-8.0, 32.0),
    Position.LEFT_FIELD: (-28.0, 52.0),
    Position.CENTER_FIELD: (0.0, 62.0),
    Position.RIGHT_FIELD: (28.0, 52.0),
}
STRAIGHT_AWAY = 1024  # raw horizontal angle straight up the middle
ANGLE_UNITS_PER_TURN = 4096

JsonDict = dict[str, Any]
"""A HUD, or a block of one, as JSON."""
Profiles = dict[Character | str, dict[str, float]]
"""Per-character outcome weights: a character (or its label) to ``{outcome: weight}``."""

# Relative weights of each plate-appearance outcome. Per-character profiles may
# override any of them (see get_outcome_weights).
DEFAULT_OUTCOME_WEIGHTS = {
    "strikeout": 20,
    "walk": 8,
    "hbp": 2,
    "single": 18,
    "double": 6,
    "triple": 1,
    "homerun": 4,
    "groundout": 21,
    "flyout": 20,
}
HIT_BASES = {"single": 1, "double": 2, "triple": 3, "homerun": 4}


class SimulationError(RioError):
    """No simulated game reached the requested situation within the attempt budget."""


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------
@dataclass
class TeamSetup:
    """One side's roster as the game stores it: slot i is batting-order spot i."""

    side: int  # 0 = away, 1 = home
    roster: list[Character]
    captain_slot: int
    positions: list[Position]  # by slot
    fielding_hands: list[Hand]
    batting_hands: list[Hand]
    superstar: list[int]
    player: str
    port: int

    @property
    def captain(self) -> Character:
        return self.roster[self.captain_slot]

    @property
    def logo(self) -> TeamName:
        logo = team_name(self.roster, self.captain)
        if logo is None:
            raise ValueError(f"{self.captain.label} can't captain a team")
        return logo

    def slot_at(self, position: Position) -> int:
        return self.positions.index(position)


@dataclass
class PlateAppearance:
    """One completed plate appearance and the situation around it."""

    inning: int
    half: int
    batter: int  # batting team slot
    pitcher: int  # fielding team slot
    outcome: str
    outs_before: int
    bases_before: dict[int, int]  # base (1-3) -> batting team slot
    outs_after: int
    bases_after: dict[int, int]
    scorers: list[int]
    pitches: int
    putout: Position | None = None  # fielder credited with the out
    fielder: Position | None = None  # first fielder to touch a batted ball

    @property
    def runs(self) -> int:
        return len(self.scorers)


@dataclass
class Situation:
    """Constraints on the moment the HUD captures; None means any."""

    outs: int | None = None
    runners: frozenset[int] | None = None  # occupied bases
    first_pitch: bool = False  # the game's very first pitch
    score: tuple[int, int] | None = None  # (away, home) at the moment captured
    lead: int | None = None  # home score minus away score


@dataclass
class GameSnapshot:
    """The game as it stands when the HUD is written."""

    inning: int
    half: int
    completed: list[PlateAppearance]  # every finished plate appearance
    outs: int
    bases: dict[int, int]
    batter: int
    cursors: list[int]  # next batter per side
    balls: int
    strikes: int

    @property
    def batting(self) -> int:
        return self.half

    @property
    def fielding(self) -> int:
        return 1 - self.half


# ---------------------------------------------------------------------------
# Outcome profiles - extensibility point for real per-character stats
# ---------------------------------------------------------------------------
def get_outcome_weights(char: Character, profiles: Profiles | None = None) -> dict[str, float]:
    """Outcome weights for a batter.

    ``profiles`` maps a character (a ``Character`` or its label, e.g. ``"Mario"``)
    to ``{outcome: weight}``, overriding any of ``DEFAULT_OUTCOME_WEIGHTS``. This is
    where real stats (wOBA, batting averages) plug in for true player simulation.
    """
    weights: dict[str, float] = dict(DEFAULT_OUTCOME_WEIGHTS)
    if profiles:
        override = profiles.get(char) or profiles.get(char.label)
        if override:
            unknown = set(override) - set(DEFAULT_OUTCOME_WEIGHTS)
            if unknown:
                raise ValueError(f"unknown outcomes in profile for {char.label}: {sorted(unknown)}")
            weights.update(override)
    return weights


# ---------------------------------------------------------------------------
# Roster selection
# ---------------------------------------------------------------------------
def parse_character(text: str) -> Character:
    """A character from what people type ("Mario", "toad(b)", "Bowser Jr")."""
    return Character.parse(text)


def select_rosters(
    rng: random.Random,
    no_duplicates: bool = False,
    captain_away: Character | None = None,
    captain_home: Character | None = None,
    roster_away: list[Character] | None = None,
    roster_home: list[Character] | None = None,
) -> tuple[list[Character], list[Character], int, int]:
    """Pick both rosters.

    Returns ``(away_roster, home_roster, away_captain_slot, home_captain_slot)``.
    A given roster is used as is, in batting order, with its first character as
    captain. Otherwise no family appears twice on a team, and with
    ``no_duplicates`` no family appears on both teams.
    """
    if (roster_away is None) != (roster_home is None):
        raise ValueError("give both rosters or neither")
    if roster_away is not None and roster_home is not None:
        for side, roster in (("away", roster_away), ("home", roster_home)):
            if len(roster) != 9:
                raise ValueError(f"the {side} roster needs 9 characters, got {len(roster)}")
            if not roster[0].is_captain:
                raise ValueError(
                    f"the {side} roster's first character, {roster[0].label}, can't captain"
                )
        return list(roster_away), list(roster_home), 0, 0

    def pick_captain(forced: Character | None, exclude: set[Character]) -> Character:
        if forced is not None:
            if not forced.is_captain:
                raise ValueError(
                    f"{forced.label} can't captain. Captains: "
                    f"{', '.join(c.label for c in CAPTAINS)}"
                )
            return forced
        return rng.choice([c for c in CAPTAINS if c not in exclude])

    def pick_team(captain: Character, used_families: set[CharacterFamily]) -> list[Character]:
        team_families = {captain.family}
        teammates: list[Character] = []
        pool = [c for c in ALL_CHARACTERS if c is not captain]
        rng.shuffle(pool)
        for char in pool:
            if len(teammates) == 8:
                break
            if char.family in team_families or (no_duplicates and char.family in used_families):
                continue
            teammates.append(char)
            team_families.add(char.family)
        if len(teammates) < 8:
            raise ValueError(
                "couldn't fill a roster with distinct families; try without --no-duplicates"
            )
        used_families |= team_families
        roster = [captain, *teammates]
        rng.shuffle(roster)
        return roster

    away_cap = pick_captain(captain_away, set())
    home_cap = pick_captain(captain_home, {away_cap})
    if away_cap is home_cap:
        raise ValueError("both teams can't have the same captain")
    if no_duplicates and away_cap.family is home_cap.family:
        raise ValueError("--no-duplicates needs captains from different families")
    used: set[CharacterFamily] = {home_cap.family} if no_duplicates else set()
    away = pick_team(away_cap, used)
    home = pick_team(home_cap, used)
    return away, home, away.index(away_cap), home.index(home_cap)


def build_team(
    rng: random.Random,
    side: int,
    roster: list[Character],
    captain_slot: int,
    player: str,
    port: int,
    superstars: bool,
) -> TeamSetup:
    """Positions shuffled, hands from each character's own stance and arm."""
    positions = list(Position)
    rng.shuffle(positions)
    return TeamSetup(
        side=side,
        roster=roster,
        captain_slot=captain_slot,
        positions=positions,
        fielding_hands=[c.attributes.fielding_arm for c in roster],
        batting_hands=[c.attributes.batting_stance for c in roster],
        superstar=[int(superstars)] * 9,
        player=player,
        port=port,
    )


# ---------------------------------------------------------------------------
# Game simulation engine
# ---------------------------------------------------------------------------
def _resolve(
    rng: random.Random, outcome: str, outs: int, bases: dict[int, int], batter: int
) -> tuple[str, int, dict[int, int], list[int], Position | None, Position | None]:
    """Play one outcome: ``(outcome, outs_after, bases_after, scorers, putout, fielder)``.

    ``outcome`` can change: a fly out that scores a runner becomes ``'sacfly'``.
    """
    new: dict[int, int] = {}
    scorers: list[int] = []

    def place(base: int, slot: int) -> None:
        if base >= 4:
            scorers.append(slot)
        else:
            new[base] = slot

    if outcome == "strikeout":
        return outcome, outs + 1, dict(bases), [], Position.CATCHER, None

    if outcome == "groundout":
        fielder = rng.choice(
            [
                Position.FIRST_BASE,
                Position.SECOND_BASE,
                Position.SHORTSTOP,
                Position.THIRD_BASE,
                Position.PITCHER,
            ]
        )
        return outcome, outs + 1, dict(bases), [], Position.FIRST_BASE, fielder

    if outcome == "flyout":
        fielder = rng.choice(OUTFIELD * 3 + INFIELD[2:])
        if 3 in bases and outs < 2 and fielder in OUTFIELD and rng.random() < 0.4:
            after = {b: s for b, s in bases.items() if b != 3}
            return "sacfly", outs + 1, after, [bases[3]], fielder, fielder
        return outcome, outs + 1, dict(bases), [], fielder, fielder

    if outcome in ("walk", "hbp"):
        # Only forced runners move up.
        new = dict(bases)
        moving, base = batter, 1
        while moving is not None:
            displaced = new.get(base)
            place(base, moving)
            moving, base = displaced, base + 1
        return outcome, outs, new, scorers, None, None

    hit = HIT_BASES[outcome]
    for base in sorted(bases, reverse=True):
        slot = bases[base]
        if outcome == "single":
            extra = 2 if base >= 2 and rng.random() < 0.6 else 1
            if base == 1 and rng.random() < 0.3 and 3 not in new:
                extra = 2
            target = base + extra
            while target < 4 and target in new:
                target += 1
        elif outcome == "double":
            target = 4 if base >= 2 or rng.random() < 0.4 else 3
        else:
            target = 4
        place(target, slot)
    place(hit, batter)
    fielder = None if outcome == "homerun" else rng.choice(OUTFIELD)
    return outcome, outs, new, scorers, None, fielder


def _pitches_for(rng: random.Random, outcome: str) -> int:
    """How many pitches a plate appearance took."""
    if outcome == "strikeout":
        return 3 + rng.choice([0, 0, 1, 1, 2, 3])
    if outcome == "walk":
        return 4 + rng.choice([0, 1, 1, 2])
    return 1 + rng.choice([0, 0, 1, 1, 2, 3, 4])


def simulate_half_inning(
    rng: random.Random,
    inning: int,
    half: int,
    batting: TeamSetup,
    fielding: TeamSetup,
    cursor: int,
    profiles: Profiles | None = None,
) -> tuple[list[PlateAppearance], int]:
    """Bat until three outs. Returns the plate appearances and the next batter."""
    outs = 0
    bases: dict[int, int] = {}
    pas: list[PlateAppearance] = []
    pitcher = fielding.slot_at(Position.PITCHER)
    outcomes = list(DEFAULT_OUTCOME_WEIGHTS)
    while outs < 3:
        weights = get_outcome_weights(batting.roster[cursor], profiles)
        drawn = rng.choices(outcomes, weights=[weights[o] for o in outcomes])[0]
        outcome, outs_after, bases_after, scorers, putout, fielder = _resolve(
            rng, drawn, outs, bases, cursor
        )
        pas.append(
            PlateAppearance(
                inning=inning,
                half=half,
                batter=cursor,
                pitcher=pitcher,
                outcome=outcome,
                outs_before=outs,
                bases_before=dict(bases),
                outs_after=outs_after,
                bases_after=dict(bases_after),
                scorers=scorers,
                pitches=_pitches_for(rng, outcome),
                putout=putout,
                fielder=fielder,
            )
        )
        outs, bases = outs_after, bases_after
        cursor = (cursor + 1) % 9
    return pas, cursor


def game_over_after_half(
    inning: int, half: int, away: int, home: int, innings_selected: int, mercy: bool
) -> bool:
    """Whether the game ends when this half inning ends (pyrio's is_game_over rule)."""
    lead = home - away
    regulation = inning >= innings_selected
    mercy_hit = mercy and abs(lead) >= MERCY_LEAD
    if half == 0:
        return lead > 0 and (regulation or mercy_hit)
    return (regulation and lead != 0) or mercy_hit


def _try_simulate(
    rng: random.Random,
    teams: list[TeamSetup],
    innings_selected: int,
    inning: int,
    half: int,
    mercy: bool,
    situation: Situation,
    profiles: Profiles | None,
) -> GameSnapshot | None:
    """One attempt at a game reaching (inning, half) in the requested situation.

    Plays every half up to and including the current one to three outs, then cuts
    the current half just before a plate appearance that fits. Returns None when
    the game would have ended first or no cut fits.
    """
    completed: list[PlateAppearance] = []
    cursors = [0, 0]
    score = [0, 0]
    for inn in range(1, inning + 1):
        for h in (0, 1):
            batting, fielding = teams[h], teams[1 - h]
            pas, next_cursor = simulate_half_inning(
                rng, inn, h, batting, fielding, cursors[h], profiles
            )
            if (inn, h) == (inning, half):
                cuts: list[int] = []
                runs = 0
                for k, pa in enumerate(pas):
                    batting_score = score[h] + runs
                    away, home = (batting_score, score[1]) if h == 0 else (score[0], batting_score)
                    walked_off = h == 1 and inn >= innings_selected and home > away
                    if walked_off:
                        break
                    if (
                        (situation.outs is None or pa.outs_before == situation.outs)
                        and (
                            situation.runners is None
                            or frozenset(pa.bases_before) == situation.runners
                        )
                        and (situation.score is None or (away, home) == situation.score)
                        and (situation.lead is None or home - away == situation.lead)
                        and (not situation.first_pitch or k == 0)
                    ):
                        cuts.append(k)
                    runs += pa.runs
                if not cuts:
                    return None
                k = rng.choice(cuts)
                completed.extend(pas[:k])
                cursors[h] = pas[k].batter
                at = pas[k]
                return GameSnapshot(
                    inning=inning,
                    half=half,
                    completed=completed,
                    outs=at.outs_before,
                    bases=dict(at.bases_before),
                    batter=at.batter,
                    cursors=cursors,
                    balls=0,
                    strikes=0,
                )
            completed.extend(pas)
            cursors[h] = next_cursor
            score[h] += sum(pa.runs for pa in pas)
            if game_over_after_half(inn, h, score[0], score[1], innings_selected, mercy):
                return None
    raise AssertionError("unreachable")


def simulate_game(
    rng: random.Random,
    teams: list[TeamSetup],
    innings_selected: int,
    inning: int,
    half: int,
    mercy: bool,
    situation: Situation | None = None,
    profiles: Profiles | None = None,
) -> GameSnapshot:
    """Simulate until a game reaches the requested point, retrying as needed."""
    situation = situation or Situation()
    for _ in range(MAX_ATTEMPTS):
        snapshot = _try_simulate(
            rng, teams, innings_selected, inning, half, mercy, situation, profiles
        )
        if snapshot is not None:
            return snapshot
    raise SimulationError(
        f"no simulated game reached inning {inning} {'bottom' if half else 'top'} "
        f"with that situation in {MAX_ATTEMPTS} tries; loosen --outs/--runners or pick "
        f"another inning"
    )


# ---------------------------------------------------------------------------
# Stats derived from the plate appearances
# ---------------------------------------------------------------------------
@dataclass
class Offense:
    at_bats: int = 0
    hits: int = 0
    singles: int = 0
    doubles: int = 0
    triples: int = 0
    homeruns: int = 0
    successful_bunts: int = 0
    sac_flys: int = 0
    strikeouts: int = 0
    walks: int = 0
    hbp: int = 0
    rbi: int = 0
    bases_stolen: int = 0
    star_hits: int = 0

    @property
    def plate_appearances(self) -> int:
        return self.at_bats + self.walks + self.hbp


@dataclass
class Defense:
    batters_faced: int = 0
    runs_allowed: int = 0
    walks: int = 0
    hbp: int = 0
    hits_allowed: int = 0
    homeruns_allowed: int = 0
    pitches_thrown: int = 0
    strikeouts: int = 0
    outs_pitched: int = 0
    putouts: int = 0
    was_pitcher: bool = False

    @property
    def stamina(self) -> int:
        return max(0, 10 - self.runs_allowed)


@dataclass
class GameStats:
    offense: list[list[Offense]] = field(
        default_factory=lambda: [[Offense() for _ in range(9)] for _ in range(2)]
    )
    defense: list[list[Defense]] = field(
        default_factory=lambda: [[Defense() for _ in range(9)] for _ in range(2)]
    )
    inning_runs: list[list[int]] = field(default_factory=lambda: [[], []])
    team_batters_faced: list[int] = field(default_factory=lambda: [0, 0])  # by fielding side
    team_outs: list[int] = field(default_factory=lambda: [0, 0])  # by fielding side

    def score(self, side: int) -> int:
        return sum(self.inning_runs[side])

    def team_hits(self, side: int) -> int:
        return sum(o.hits for o in self.offense[side])


def tally(snapshot: GameSnapshot, teams: list[TeamSetup]) -> GameStats:
    """Every stat the HUD reports, from the completed plate appearances."""
    stats = GameStats()
    for side in (0, 1):
        stats.inning_runs[side] = [0] * snapshot.inning
        pitcher = teams[side].slot_at(Position.PITCHER)
        stats.defense[side][pitcher].was_pitcher = True

    for pa in snapshot.completed:
        bat, fld = pa.half, 1 - pa.half
        off = stats.offense[bat][pa.batter]
        pit = stats.defense[fld][pa.pitcher]
        stats.inning_runs[bat][pa.inning - 1] += pa.runs
        stats.team_batters_faced[fld] += 1
        pit.batters_faced += 1
        pit.runs_allowed += pa.runs
        pit.pitches_thrown += pa.pitches
        off.rbi += pa.runs
        outs = pa.outs_after - pa.outs_before
        pit.outs_pitched += outs
        stats.team_outs[fld] += outs
        if pa.putout is not None:
            stats.defense[fld][teams[fld].slot_at(pa.putout)].putouts += outs

        if pa.outcome == "walk":
            off.walks += 1
            pit.walks += 1
            continue
        if pa.outcome == "hbp":
            off.hbp += 1
            pit.hbp += 1
            continue
        off.at_bats += 1
        if pa.outcome == "strikeout":
            off.strikeouts += 1
            pit.strikeouts += 1
        elif pa.outcome == "sacfly":
            off.sac_flys += 1
        elif pa.outcome in HIT_BASES:
            off.hits += 1
            pit.hits_allowed += 1
            if pa.outcome == "single":
                off.singles += 1
            elif pa.outcome == "double":
                off.doubles += 1
            elif pa.outcome == "triple":
                off.triples += 1
            else:
                off.homeruns += 1
                pit.homeruns_allowed += 1

    # Pitches already thrown to the batter at the plate.
    current_pitcher = teams[snapshot.fielding].slot_at(Position.PITCHER)
    stats.defense[snapshot.fielding][current_pitcher].pitches_thrown += (
        snapshot.balls + snapshot.strikes
    )
    return stats


# ---------------------------------------------------------------------------
# Previous Event
# ---------------------------------------------------------------------------
def _landing(
    rng: random.Random, fielder: Position | None, homerun: bool
) -> tuple[int, float, float, float]:
    """A raw horizontal angle and a landing spot (x, y, z) toward a fielder."""
    if homerun:
        degrees = rng.uniform(-40, 40)
        distance = rng.uniform(95, 130)
    else:
        x, z = FIELDER_SPOTS[fielder or Position.CENTER_FIELD]
        x += rng.uniform(-6, 6)
        z = max(4.0, z + rng.uniform(-6, 6))
        degrees = math.degrees(math.atan2(-x, z))
        distance = math.hypot(x, z)
    raw = round(STRAIGHT_AWAY + degrees * ANGLE_UNITS_PER_TURN / 360)
    rad = math.radians(degrees)
    return raw, round(-distance * math.sin(rad), 4), 0.0, round(distance * math.cos(rad), 4)


def _contact(
    rng: random.Random,
    outcome: str,
    teams: list[TeamSetup],
    fielding_side: int,
    fielder: Position | None,
    foul: bool = False,
) -> tuple[JsonDict, AtBatResult, DeadBallReason]:
    """The Contact block for a ball in play (or a foul), plus the at-bat result."""
    homerun = outcome == "homerun"
    if outcome == "groundout":
        vert = rng.randint(0, 60)
    elif outcome in ("flyout", "sacfly", "homerun", "triple", "double"):
        vert = rng.randint(170, 700)
    else:
        vert = rng.randint(20, 400)
    if foul:
        horiz = STRAIGHT_AWAY + rng.choice([-1, 1]) * rng.randint(560, 900)
        x, y, z = rng.uniform(-60, 60), 0.0, rng.uniform(-10, 40)
    else:
        horiz, x, y, z = _landing(rng, fielder, homerun)

    result = DeadBallReason.NONE
    if foul:
        primary, secondary, at_bat = (
            PrimaryContactResult.FOUL,
            SecondaryContactResult.FOUL,
            AtBatResult.NONE,
        )
        result = DeadBallReason.FOUL_BALL
    elif outcome in HIT_BASES:
        primary = PrimaryContactResult.FAIR
        secondary = {
            "single": SecondaryContactResult.SINGLE,
            "double": SecondaryContactResult.DOUBLE,
            "triple": SecondaryContactResult.TRIPLE,
            "homerun": SecondaryContactResult.HOME_RUN,
        }[outcome]
        at_bat = {
            "single": AtBatResult.SINGLE,
            "double": AtBatResult.DOUBLE,
            "triple": AtBatResult.TRIPLE,
            "homerun": AtBatResult.HOME_RUN,
        }[outcome]
        if homerun:
            result = DeadBallReason.HOME_RUN
    elif outcome == "sacfly":
        primary, secondary, at_bat = (
            PrimaryContactResult.OUT,
            SecondaryContactResult.SACRIFICE_FLY,
            AtBatResult.SACRIFICE_FLY,
        )
    elif outcome == "flyout":
        primary, secondary = PrimaryContactResult.OUT, SecondaryContactResult.OUT_CAUGHT
        at_bat = AtBatResult.CAUGHT_LINE_DRIVE if vert <= 160 else AtBatResult.CAUGHT
    else:  # groundout
        primary, secondary, at_bat = (
            PrimaryContactResult.FIELDED,
            SecondaryContactResult.OUT_FORCE,
            AtBatResult.OUT,
        )

    contact: dict[str, Any] = {
        "Type of Contact": rng.choice([c for c in ContactType if c is not ContactType.MISS]),
        "Charge Power Up": round(rng.uniform(0, 1), 6),
        "Charge Power Down": round(rng.uniform(0, 1), 6),
        "Star Swing Five-Star": MoonshotStatus.NONE,
        "Input Direction - Push/Pull": rng.choice(list(PushPull)),
        "Input Direction - Stick": rng.choice(
            [
                InputDirection(0),
                InputDirection.LEFT,
                InputDirection.RIGHT,
                InputDirection.UP,
                InputDirection.DOWN,
            ]
        ),
        "Frame of Swing Upon Contact": str(rng.randint(2, 8)),
        "Ball Power": str(rng.randint(40, 160)),
        "Vert Angle": str(vert),
        "Horiz Angle": str(horiz),
        "Contact Absolute": round(rng.uniform(80, 120), 4),
        "Contact Quality": round(rng.uniform(0, 1), 6),
        "RNG1": str(rng.randint(0, 32767)),
        "RNG2": str(rng.randint(0, 32767)),
        "RNG3": str(rng.randint(0, 32767)),
        "Ball Velocity - X": round(rng.uniform(-1, 1), 6),
        "Ball Velocity - Y": round(rng.uniform(0, 1), 6),
        "Ball Velocity - Z": round(rng.uniform(0, 1.2), 6),
        "Ball Contact Pos - X": round(rng.uniform(-1.2, 1.2), 6),
        "Ball Contact Pos - Z": round(rng.uniform(0.2, 2.0), 6),
        "Ball Landing Position - X": x,
        "Ball Landing Position - Y": y,
        "Ball Landing Position - Z": z,
        "Ball Hang Time": rng.randint(20, 220),
        "Ball Max Height": round(rng.uniform(1, 40), 4),
        "Contact Result - Primary": primary,
        "Contact Result - Secondary": secondary,
    }
    if fielder is not None and not foul:
        team = teams[fielding_side]
        slot = team.slot_at(fielder)
        fx, fz = FIELDER_SPOTS[fielder]
        contact["First Fielder"] = {
            "Fielder Roster Location": slot,
            "Fielder Position": fielder,
            "Fielder Character": team.roster[slot],
            "Fielder Action": rng.choice([FielderAction.NONE] * 6 + [FielderAction.SLIDING]),
            "Fielder Jump": rng.choice([0, 0, 0, 1]),
            "Fielder Swap": 0,
            "Fielder Manual Selected": rng.choice(list(ManualSelect)),
            "Fielder Position - X": round(fx + rng.uniform(-3, 3), 4),
            "Fielder Position - Y": 0.0,
            "Fielder Position - Z": round(fz + rng.uniform(-3, 3), 4),
            "Fielder Bobble": FielderBobble.NONE,
        }
    return contact, at_bat, result


def _pitch(
    rng: random.Random,
    teams: list[TeamSetup],
    fielding_side: int,
    pitcher_slot: int,
    swing: SwingType,
    in_zone: int,
) -> JsonDict:
    pitch_type = rng.choice(list(PitchType))
    charge = (
        rng.choice([ChargeType.SLIDER, ChargeType.PERFECT])
        if pitch_type is PitchType.CHARGE
        else ChargeType.NONE
    )
    return {
        "Pitcher Team Id": fielding_side,
        "Pitcher Char Id": teams[fielding_side].roster[pitcher_slot],
        "Pitch Type": pitch_type,
        "Charge Type": charge,
        "Star Pitch": 0,
        "Pitch Speed": rng.randint(95, 170),
        "Ball Position - Strikezone": round(
            rng.uniform(-0.5, 0.5) if in_zone else rng.uniform(0.6, 1.5), 6
        ),
        "In Strikezone": in_zone,
        "Bat Contact Pos - X": round(rng.uniform(-1.0, 1.0), 2),
        "Bat Contact Pos - Z": round(rng.uniform(0.5, 2.0), 2),
        "DB": 0,
        "Type of Swing": swing,
    }


def previous_event(
    rng: random.Random, snapshot: GameSnapshot, teams: list[TeamSetup]
) -> JsonDict | None:
    """The event before the one about to start, or None on the game's first pitch.

    With a count on the batter it's the last pitch of this at-bat; on a fresh
    count it's the pitch that ended the previous plate appearance.
    """
    swings = [SwingType.SLAP, SwingType.CHARGE]
    if snapshot.balls or snapshot.strikes:
        fielding = snapshot.fielding
        pitcher = teams[fielding].slot_at(Position.PITCHER)
        kinds = (["ball"] if snapshot.balls else []) + (
            ["strike", "foul"] if snapshot.strikes else []
        )
        kind = rng.choice(kinds)
        if kind == "ball":
            pitch = _pitch(rng, teams, fielding, pitcher, SwingType.NONE, 0)
        elif kind == "strike":
            swing = rng.choice([SwingType.NONE, *swings])
            pitch = _pitch(
                rng,
                teams,
                fielding,
                pitcher,
                swing,
                1 if swing is SwingType.NONE else rng.randint(0, 1),
            )
        else:
            pitch = _pitch(rng, teams, fielding, pitcher, rng.choice(swings), 1)
            pitch["Contact"], _, _ = _contact(rng, "foul", teams, fielding, None, foul=True)
            return {
                "RBI": 0,
                "Dead Ball Reason": DeadBallReason.FOUL_BALL,
                "Result of AB": AtBatResult.NONE,
                "Pitch": pitch,
            }
        return {
            "RBI": 0,
            "Dead Ball Reason": DeadBallReason.NONE,
            "Result of AB": AtBatResult.NONE,
            "Pitch": pitch,
        }

    if not snapshot.completed:
        return None
    pa = snapshot.completed[-1]
    fielding = 1 - pa.half
    if pa.outcome == "strikeout":
        swing = rng.choice([SwingType.NONE, *swings])
        pitch = _pitch(
            rng,
            teams,
            fielding,
            pa.pitcher,
            swing,
            1 if swing is SwingType.NONE else rng.randint(0, 1),
        )
        return {
            "RBI": 0,
            "Dead Ball Reason": DeadBallReason.NONE,
            "Result of AB": AtBatResult.STRIKEOUT,
            "Pitch": pitch,
        }
    if pa.outcome in ("walk", "hbp"):
        pitch = _pitch(rng, teams, fielding, pa.pitcher, SwingType.NONE, 0)
        result = AtBatResult.WALK if pa.outcome == "walk" else AtBatResult.HIT_BY_PITCH
        return {
            "RBI": pa.runs,
            "Dead Ball Reason": DeadBallReason.NONE,
            "Result of AB": result,
            "Pitch": pitch,
        }
    pitch = _pitch(rng, teams, fielding, pa.pitcher, rng.choice(swings), rng.randint(0, 1))
    contact, at_bat, dead_ball = _contact(rng, pa.outcome, teams, fielding, pa.fielder)
    pitch["Contact"] = contact
    return {"RBI": pa.runs, "Dead Ball Reason": dead_ball, "Result of AB": at_bat, "Pitch": pitch}


# ---------------------------------------------------------------------------
# HUD assembly
# ---------------------------------------------------------------------------
def _position_counts(position: Position, count: int) -> list[dict[Position, int]]:
    """The client writes ``[]`` for no counts and ``[{"<pos>": n}]`` otherwise."""
    return [{position: count}] if count > 0 else []


def assemble_hud(
    rng: random.Random,
    teams: list[TeamSetup],
    snapshot: GameSnapshot,
    stats: GameStats,
    *,
    innings_selected: int,
    star_skills: int,
    mercy: int,
    stadium: Stadium,
    tag_set_id: int,
    game_id: int,
    star_chance: int,
    stars: tuple[int, int],
) -> JsonDict:
    """The HUD the 2.3.0 client writes before a pitch (event ``Na``), with coded values
    still as pyrio enums; ``render`` turns it into hud.json or decoded.hud.json."""
    batting, fielding = teams[snapshot.batting], teams[snapshot.fielding]
    pitcher_slot = fielding.slot_at(Position.PITCHER)
    event_num = sum(pa.pitches for pa in snapshot.completed) + snapshot.balls + snapshot.strikes
    pitcher_stamina = stats.defense[snapshot.fielding][pitcher_slot].stamina

    hud: JsonDict = {
        "GameID": f"{game_id:x}",
        "TagSetID": tag_set_id,
        "Loaded from HUD": 0,
        "StadiumID": stadium,
        "Innings Selected": innings_selected,
        "First Batting Team": 0,
        "Star Skills On": star_skills,
        "Mercy On": mercy,
        "Away Logo": teams[0].logo,
        "Home Logo": teams[1].logo,
        "Event Num": f"{event_num}a",
        "Away Player": teams[0].player,
        "Home Player": teams[1].player,
        "Away Port": teams[0].port,
        "Home Port": teams[1].port,
        "Inning": snapshot.inning,
        "Half Inning": snapshot.half,
        "Away Score": stats.score(0),
        "Home Score": stats.score(1),
        "Away Hits": stats.team_hits(0),
        "Home Hits": stats.team_hits(1),
        "Away Inning Scores": stats.inning_runs[0][:MAX_INNINGS],
        "Home Inning Scores": stats.inning_runs[1][:MAX_INNINGS],
        "Balls": snapshot.balls,
        "Strikes": snapshot.strikes,
        "Outs": snapshot.outs,
        "Star Chance": star_chance,
        "Away Stars": stars[0],
        "Home Stars": stars[1],
        "Pitcher Stamina": pitcher_stamina,
        "Chemistry Links on Base": 0,
        "Num Outs During Play": 0,
        "Pitcher Roster Loc": pitcher_slot,
        "Batter Roster Loc": snapshot.batter,
        "Away Batter Roster Loc": snapshot.cursors[0],
        "Home Batter Roster Loc": snapshot.cursors[1],
    }

    for team in teams:
        label = "Away" if team.side == 0 else "Home"
        for slot in range(9):
            d = stats.defense[team.side][slot]
            o = stats.offense[team.side][slot]
            position = team.positions[slot]
            hud[f"{label} Roster {slot}"] = {
                "Team": str(team.side),
                "RosterID": slot,
                "CharID": team.roster[slot],
                "Superstar": team.superstar[slot],
                "Captain": int(slot == team.captain_slot),
                "Fielding Hand": team.fielding_hands[slot],
                "Batting Hand": team.batting_hands[slot],
                "Fielding Position": position,
                "Defensive Stats": {
                    "Batters Faced": d.batters_faced,
                    "Runs Allowed": d.runs_allowed,
                    "Earned Runs": d.runs_allowed,
                    "Batters Walked": d.walks,
                    "Batters Hit": d.hbp,
                    "Hits Allowed": d.hits_allowed,
                    "HRs Allowed": d.homeruns_allowed,
                    "Pitches Thrown": d.pitches_thrown,
                    "Stamina": d.stamina,
                    "Was Pitcher": int(d.was_pitcher),
                    "Strikeouts": d.strikeouts,
                    "Star Pitches Thrown": 0,
                    "Big Plays": 0,
                    "Outs Pitched": d.outs_pitched,
                    "Batters Per Position": _position_counts(
                        position, stats.team_batters_faced[team.side]
                    ),
                    "Batter Outs Per Position": _position_counts(
                        position, stats.team_outs[team.side]
                    ),
                    "Outs Per Position": _position_counts(position, d.putouts),
                },
                "Offensive Stats": {
                    "At Bats": o.at_bats,
                    "Hits": o.hits,
                    "Singles": o.singles,
                    "Doubles": o.doubles,
                    "Triples": o.triples,
                    "Homeruns": o.homeruns,
                    "Successful Bunts": o.successful_bunts,
                    "Sac Flys": o.sac_flys,
                    "Strikeouts": o.strikeouts,
                    "Walks (4 Balls)": o.walks,
                    "Walks (Hit)": o.hbp,
                    "RBI": o.rbi,
                    "Bases Stolen": o.bases_stolen,
                    "Star Hits": o.star_hits,
                },
            }

    runners = [("Batter", 0, snapshot.batter)] + [
        (f"{b}B", b, snapshot.bases[b]) for b in (1, 2, 3) if b in snapshot.bases
    ]
    for name, base, slot in runners:
        hud[f"Runner {name}"] = {
            "Runner Roster Loc": slot,
            "Runner Char Id": batting.roster[slot],
            "Runner Initial Base": base,
            "Out Type": OutType.NONE,
            "Out Location": 0,
            "Steal": StealType.NONE,
            "Runner Result Base": base,
        }

    prev = previous_event(rng, snapshot, teams)
    if prev is not None:
        hud["Previous Event"] = prev
    return hud


def render(value: Any, decoded: bool) -> Any:
    """Coded values as ids (hud.json) or labels (decoded.hud.json)."""
    if isinstance(value, dict):
        items = cast("dict[Any, Any]", value).items()
        return {render(k, decoded): render(v, decoded) for k, v in items}
    if isinstance(value, list):
        return [render(v, decoded) for v in cast("list[Any]", value)]
    if isinstance(value, InputDirection):
        return value.label if decoded else value.value
    if hasattr(value, "id") and hasattr(value, "label"):
        if not decoded:
            return value.id
        # Hand/Position/etc. keys of the per-position arrays are always labels.
        return value.label
    return value


def render_hud(hud: JsonDict, decoded: bool) -> JsonDict:
    out = render(hud, decoded)
    # Position-array keys are labels in both files.
    for key, entry in out.items():
        if key.startswith(("Away Roster", "Home Roster")):
            for array in ("Batters Per Position", "Batter Outs Per Position", "Outs Per Position"):
                entry["Defensive Stats"][array] = [
                    {(Position(k).label if isinstance(k, int) else k): v for k, v in item.items()}
                    for item in entry["Defensive Stats"][array]
                ]
    return out


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def validate_hud(
    hud: JsonDict, innings_selected: int | None = None, mercy: bool = True
) -> list[str]:
    """Internal consistency of an encoded HUD. Returns error messages."""
    try:
        return _validate_hud(hud, innings_selected, mercy)
    except (KeyError, IndexError, TypeError, ValueError, RioError) as err:
        return [f"malformed HUD ({type(err).__name__}: {err})"]


def _validate_hud(hud: JsonDict, innings_selected: int | None, mercy: bool) -> list[str]:
    errors: list[str] = []
    sides = ("Away", "Home")
    half: int = hud["Half Inning"]
    batting = sides[half]
    fielding = sides[1 - half]

    for label in sides:
        entries: list[Any] = [hud.get(f"{label} Roster {i}") for i in range(9)]
        if any(e is None for e in entries):
            errors.append(f"{label}: missing roster entries")
            continue
        positions = sorted(e["Fielding Position"] for e in entries)
        if positions != list(range(9)):
            errors.append(f"{label}: positions {positions} aren't one of each")
        captains = [e for e in entries if e["Captain"] == 1]
        if len(captains) != 1:
            errors.append(f"{label}: {len(captains)} captains")
        elif not Character(captains[0]["CharID"]).is_captain:
            errors.append(
                f"{label}: captain {Character(captains[0]['CharID']).label} can't captain"
            )
        for i, e in enumerate(entries):
            off = e["Offensive Stats"]
            parts = off["Singles"] + off["Doubles"] + off["Triples"] + off["Homeruns"]
            if off["Hits"] != parts:
                errors.append(f"{label} Roster {i}: Hits {off['Hits']} != 1B+2B+3B+HR {parts}")
        hits = sum(e["Offensive Stats"]["Hits"] for e in entries)
        if hud[f"{label} Hits"] != hits:
            errors.append(f"{label} Hits {hud[f'{label} Hits']} != roster hits {hits}")
        score = hud[f"{label} Score"]
        if score != sum(hud[f"{label} Inning Scores"]):
            errors.append(f"{label} Score {score} != sum of inning scores")
        if len(hud[f"{label} Inning Scores"]) != min(hud["Inning"], MAX_INNINGS):
            errors.append(
                f"{label} Inning Scores has {len(hud[f'{label} Inning Scores'])} "
                f"entries in inning {hud['Inning']}"
            )
        rbi = sum(e["Offensive Stats"]["RBI"] for e in entries)
        if rbi != score:
            errors.append(f"{label}: RBI {rbi} != score {score}")

    if hud["Half Inning"] == 0 and hud["Home Inning Scores"][-1] != 0:
        errors.append("home has runs in an inning it hasn't batted in")

    for label, opp in (("Away", "Home"), ("Home", "Away")):
        pitchers = [
            hud[f"{label} Roster {i}"]
            for i in range(9)
            if hud[f"{label} Roster {i}"]["Defensive Stats"]["Was Pitcher"] == 1
        ]
        if len(pitchers) != 1:
            errors.append(f"{label}: {len(pitchers)} pitchers")
            continue
        ds = pitchers[0]["Defensive Stats"]
        opp_pa = sum(
            hud[f"{opp} Roster {i}"]["Offensive Stats"][k]
            for i in range(9)
            for k in ("At Bats", "Walks (4 Balls)", "Walks (Hit)")
        )
        if ds["Batters Faced"] != opp_pa:
            errors.append(f"{label} pitcher faced {ds['Batters Faced']} != {opp} PA {opp_pa}")
        if ds["Runs Allowed"] != hud[f"{opp} Score"]:
            errors.append(f"{label} pitcher runs allowed {ds['Runs Allowed']} != {opp} score")
        if ds["Stamina"] != max(0, 10 - ds["Runs Allowed"]):
            errors.append(f"{label} pitcher stamina {ds['Stamina']} != 10 - runs allowed")

    pitcher_slot = hud["Pitcher Roster Loc"]
    if hud[f"{fielding} Roster {pitcher_slot}"]["Fielding Position"] != Position.PITCHER.id:
        errors.append("Pitcher Roster Loc isn't the fielding team's pitcher")
    if (
        hud["Pitcher Stamina"]
        != hud[f"{fielding} Roster {pitcher_slot}"]["Defensive Stats"]["Stamina"]
    ):
        errors.append("Pitcher Stamina != current pitcher's stamina")
    if hud["Batter Roster Loc"] != hud[f"{batting} Batter Roster Loc"]:
        errors.append("Batter Roster Loc != batting team's batter roster loc")

    on_base: set[int] = set()
    for key in ("Runner Batter", "Runner 1B", "Runner 2B", "Runner 3B"):
        runner = hud.get(key)
        if runner is None:
            continue
        slot = runner["Runner Roster Loc"]
        if runner["Runner Char Id"] != hud[f"{batting} Roster {slot}"]["CharID"]:
            errors.append(f"{key}: character isn't the batting team's slot {slot}")
        if slot in on_base:
            errors.append(f"{key}: slot {slot} is on the field twice")
        on_base.add(slot)
    if (
        "Runner Batter" not in hud
        or hud["Runner Batter"]["Runner Roster Loc"] != hud["Batter Roster Loc"]
    ):
        errors.append("Runner Batter doesn't match Batter Roster Loc")

    if not (0 <= hud["Balls"] <= 3 and 0 <= hud["Strikes"] <= 2 and 0 <= hud["Outs"] <= 2):
        errors.append(f"impossible count/outs {hud['Balls']}-{hud['Strikes']}, {hud['Outs']} out")

    if innings_selected is not None:
        away, home = hud["Away Score"], hud["Home Score"]
        if hud["Half Inning"] == 1 and hud["Inning"] >= innings_selected and home > away:
            errors.append("home leads in the bottom of the last inning: the game would be over")
        # Every finished half must have left the game going.
        a = h = 0
        for inn in range(1, hud["Inning"] + 1):
            a += hud["Away Inning Scores"][inn - 1]
            if (inn, 0) == (hud["Inning"], hud["Half Inning"]):
                break
            if game_over_after_half(inn, 0, a, h, innings_selected, mercy):
                errors.append(f"the game would have ended after the top of inning {inn}")
                break
            h += hud["Home Inning Scores"][inn - 1]
            if inn == hud["Inning"]:
                break
            if game_over_after_half(inn, 1, a, h, innings_selected, mercy):
                errors.append(f"the game would have ended after the bottom of inning {inn}")
                break
    return errors


def _is_int(value: Any, low: int, high: int) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and low <= math.trunc(value) <= high
    )


def check_client_load(hud: JsonDict, p1: str, p2: str = "") -> tuple[int, list[str]]:
    """The 2.3.0 client's ``allowLoadFromHUDJson`` checks, in Python.

    ``p1`` is the local player's Rio username, ``p2`` the opponent's ("" for a
    CPU). Returns the loader's code (0 loads, 2 bad file, 4 player mismatch) and
    why. The TagSetID check (code 3) depends on the lobby, so it's not made here:
    the HUD's TagSetID must equal the active game mode's id, or be -1 with none.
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


def check_with_pyrio(encoded: JsonDict, decoded: JsonDict) -> list[str]:
    """Both files must read with pyrio as Rio 2.3.0 HUDs, and agree."""
    errors: list[str] = []
    snaps: list[HUDSnapshot] = []
    for name, hud in (("hud.json", encoded), ("decoded.hud.json", decoded)):
        try:
            snaps.append(read_hud(hud, version=CLIENT_VERSION))
        except RioError as err:
            errors.append(f"pyrio can't read {name}: {err}")
    if len(snaps) != 2:
        return errors
    enc, dec = (to_jsonable(s) for s in snaps)
    if enc != dec:
        diff = [k for k in enc if enc.get(k) != dec.get(k)]
        errors.append(f"hud.json and decoded.hud.json decode differently: {diff}")
    snap = snaps[0]
    if (snap.away.score, snap.home.score) != (encoded["Away Score"], encoded["Home Score"]):
        errors.append("pyrio reads a different score")
    if snap.state.inning != encoded["Inning"] or snap.state.outs != encoded["Outs"]:
        errors.append("pyrio reads a different inning or outs")
    return errors


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True, kw_only=True)
class SyntheticHUD:
    """A simulated HUD in both forms the client writes, and what its checks found."""

    encoded: JsonDict
    """``hud.json``: coded values as ids. This is the file the 2.3.0 client loads."""
    decoded: JsonDict
    """``decoded.hud.json``: the same HUD with labels, for people to read."""
    errors: list[str]
    """Every check's complaints; empty when all passed."""

    def write(self, directory: str | Path) -> Path:
        """Write ``hud.json`` and ``decoded.hud.json`` into ``directory``, the layout of a
        client's ``User/HudFiles``, and return the ``hud.json`` path."""
        out = Path(directory)
        out.mkdir(parents=True, exist_ok=True)
        (out / "hud.json").write_text(json.dumps(self.encoded, indent=2) + "\n")
        (out / "decoded.hud.json").write_text(json.dumps(self.decoded, indent=2) + "\n")
        return out / "hud.json"

    def describe(self) -> str:
        """One line: half, inning, score, count, bases, teams and stadium."""
        return describe(self.decoded)


def synthetic_hud(
    innings_selected: int = 9,
    inning: int | None = None,
    half_inning: int | None = None,
    extra_innings: bool = False,
    outs: int | None = None,
    runners: frozenset[int] | None = None,
    balls: int | None = None,
    strikes: int | None = None,
    first_pitch: bool = False,
    score: tuple[int, int] | None = None,
    lead: int | None = None,
    captain_away: Character | str | None = None,
    captain_home: Character | str | None = None,
    roster_away: list[Character | str] | None = None,
    roster_home: list[Character | str] | None = None,
    no_duplicates: bool = False,
    star_skills: int = 1,
    superstars: bool = False,
    mercy: int = 1,
    stadium: Stadium | str | None = None,
    away_player: str = "Player 1",
    home_player: str = "Player 2",
    away_port: int | None = None,
    home_port: int | None = None,
    tag_set_id: int = NO_TAG_SET,
    seed: int | None = None,
    profiles: Profiles | None = None,
) -> SyntheticHUD:
    """Simulate a game to a crash point and build its HUD files.

    Situation (any left as None is random): ``inning`` (1-based), ``half_inning``
    (0 top/away batting, 1 bottom), ``outs``, ``runners`` (occupied bases, e.g.
    ``frozenset({1, 3})``), ``balls``/``strikes``. ``first_pitch`` gives the
    game's very first pitch, which has no Previous Event. ``score`` is the exact
    ``(away, home)`` score at that moment and ``lead`` the home side's lead (negative
    when away leads); both are found by sampling, so far-fetched scores can fail.

    Players: the client only loads a HUD when the local player's Rio username is
    ``away_player`` or ``home_player`` and the other matches the opponent; name a
    side ``"CPU"`` for a CPU opponent. ``tag_set_id`` must equal the lobby's game
    mode id (``-1`` for none).
    """
    rng = random.Random(seed)
    if innings_selected not in VALID_INNINGS_SELECTED:
        raise ValueError(f"innings_selected must be one of {VALID_INNINGS_SELECTED}")

    if first_pitch:
        inning, half_inning, outs, runners, balls, strikes = 1, 0, 0, frozenset(), 0, 0
    max_inning = min(innings_selected + 3, MAX_INNINGS) if extra_innings else innings_selected
    if inning is None:
        inning = rng.randint(1, max_inning)
    elif not 1 <= inning <= MAX_INNINGS:
        raise ValueError(f"inning must be 1-{MAX_INNINGS}")
    elif inning > innings_selected and not extra_innings:
        raise ValueError(
            f"inning {inning} > innings_selected {innings_selected} needs --extra-innings"
        )
    if half_inning is None:
        half_inning = rng.randint(0, 1)
    if outs is not None and not 0 <= outs <= 2:
        raise ValueError("outs must be 0-2")
    if balls is not None and not 0 <= balls <= 3:
        raise ValueError("balls must be 0-3")
    if strikes is not None and not 0 <= strikes <= 2:
        raise ValueError("strikes must be 0-2")

    def as_char(value: Character | str | None) -> Character | None:
        return value if value is None or isinstance(value, Character) else parse_character(value)

    def as_roster(values: list[Character | str]) -> list[Character]:
        return [v if isinstance(v, Character) else parse_character(v) for v in values]

    away_roster, home_roster, away_cap, home_cap = select_rosters(
        rng,
        no_duplicates=no_duplicates,
        captain_away=as_char(captain_away),
        captain_home=as_char(captain_home),
        roster_away=as_roster(roster_away) if roster_away else None,
        roster_home=as_roster(roster_home) if roster_home else None,
    )
    if away_port is None:
        away_port = CPU_PORT if away_player == CPU_PLAYER else 0
    if home_port is None:
        home_port = CPU_PORT if home_player == CPU_PLAYER else 1
    teams = [
        build_team(rng, 0, away_roster, away_cap, away_player, away_port, superstars),
        build_team(rng, 1, home_roster, home_cap, home_player, home_port, superstars),
    ]

    snapshot = simulate_game(
        rng,
        teams,
        innings_selected,
        inning,
        half_inning,
        bool(mercy),
        Situation(outs=outs, runners=runners, first_pitch=first_pitch, score=score, lead=lead),
        profiles,
    )
    snapshot.balls = rng.randint(0, 3) if balls is None else balls
    snapshot.strikes = rng.randint(0, 2) if strikes is None else strikes
    stats = tally(snapshot, teams)

    if stadium is None:
        stadium = rng.choice(list(Stadium))
    elif isinstance(stadium, str):
        stadium = Stadium.parse(stadium)

    hud = assemble_hud(
        rng,
        teams,
        snapshot,
        stats,
        innings_selected=innings_selected,
        star_skills=star_skills,
        mercy=mercy,
        stadium=stadium,
        tag_set_id=tag_set_id,
        game_id=rng.getrandbits(64),
        star_chance=int(rng.random() < 0.1),
        stars=(rng.randint(0, 5), rng.randint(0, 5)) if star_skills else (0, 0),
    )
    encoded = render_hud(hud, decoded=False)
    decoded = render_hud(hud, decoded=True)

    errors = validate_hud(encoded, innings_selected, bool(mercy))
    p1, p2 = (away_player, home_player) if away_player != CPU_PLAYER else (home_player, away_player)
    code, problems = check_client_load(encoded, p1, "" if p2 == CPU_PLAYER else p2)
    if code != 0:
        errors.append(f"the 2.3.0 loader would refuse it (code {code}): {'; '.join(problems)}")
    errors += check_with_pyrio(encoded, decoded)
    return SyntheticHUD(encoded=encoded, decoded=decoded, errors=errors)


def describe(hud: JsonDict) -> str:
    """One line for a decoded HUD."""
    half = "Top" if hud["Half Inning"] == 0 else "Bot"
    bases = "".join(b if f"Runner {b}" in hud else "-" for b in ("1B", "2B", "3B"))
    return (
        f"{half} {hud['Inning']} | {hud['Away Player']} {hud['Away Score']} - "
        f"{hud['Home Score']} {hud['Home Player']} | {hud['Outs']} out, "
        f"{hud['Balls']}-{hud['Strikes']} | bases {bases} | "
        f"{hud['Away Logo']} @ {hud['Home Logo']}, {hud['StadiumID']}"
    )
