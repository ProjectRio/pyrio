"""Laying a moment of a game out as the HUD the 2.3.0 client writes (``getHUDJSON``)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast

from .._codes import (
    AtBatResult,
    DeadBallReason,
    InputDirection,
    OutType,
    Position,
    Side,
    Stadium,
    StealType,
)
from .._team_names import TeamName, team_name
from ._checks import CLIENT_VERSION
from ._play import MAX_INNINGS

if TYPE_CHECKING:
    from .._characters import Character
    from .._game import Contact, Pitch
    from ._box import BoxScore, Spot
    from ._pitches import FirstFielder
    from ._play import Lineup

JsonDict = dict[str, Any]
"""A HUD, or a block of one, as JSON."""


@dataclass(frozen=True, slots=True, kw_only=True)
class HudRunner:
    label: str
    """``Batter``, ``1B``, ``2B`` or ``3B``: the base the runner started on."""
    slot: int
    character: Character
    initial_base: int
    result_base: int
    out_type: OutType = OutType.NONE
    out_location: int = 0
    steal: StealType = StealType.NONE


@dataclass(frozen=True, slots=True, kw_only=True)
class Previous:
    """The event before the HUD's moment (an ``a`` file) or the play itself (``b``)."""

    rbi: int
    dead_ball: DeadBallReason
    result: AtBatResult
    pitcher_side: Side
    pitcher: Character
    pitch: Pitch | None
    contact: Contact | None
    fielder: tuple[int, Character, FirstFielder] | None


@dataclass(frozen=True, slots=True, kw_only=True)
class Moment:
    """Everything a HUD file says."""

    game_id: int
    tag_set_id: int
    stadium: Stadium
    innings_selected: int
    star_skills: bool
    mercy_rule: bool
    event_number: int
    play_over: bool
    lineups: tuple[Lineup, Lineup]
    inning: int
    side: Side
    balls: int
    strikes: int
    outs: int
    star_chance: bool
    stars: tuple[int, int]
    pitcher_stamina: int
    chemistry_links: int
    outs_during_play: int
    pitcher: int
    batter: int
    cursors: tuple[int, int]
    header: BoxScore
    """The box score the header's scores and hits come from: before the play, on a ``b`` file."""
    box: BoxScore
    """The box score in the rosters: after the play, on a ``b`` file."""
    runners: tuple[HudRunner, ...]
    previous: Previous | None


def logo(lineup: Lineup) -> TeamName:
    name = team_name(lineup.roster, lineup.roster[lineup.captain])
    if name is None:
        raise ValueError(f"{lineup.roster[lineup.captain].label} can't captain a team")
    return name


def _position_counts(counts: dict[Position, int]) -> list[dict[Position, int]]:
    """The client writes ``[]`` for no counts and ``[{"<pos>": n, ...}]`` otherwise."""
    present = {p: n for p, n in sorted(counts.items(), key=lambda kv: kv[0].id) if n > 0}
    return [present] if present else []


def assemble(moment: Moment) -> JsonDict:
    """The HUD, with coded values still as pyrio enums; ``render`` writes it out."""
    m = moment
    hud: JsonDict = {
        "Version": CLIENT_VERSION,
        "GameID": f"{m.game_id:x}",
        "TagSetID": m.tag_set_id,
        "Loaded from HUD": 0,
        "StadiumID": m.stadium,
        "Innings Selected": m.innings_selected,
        "First Batting Team": 0,
        "Star Skills On": int(m.star_skills),
        "Mercy On": int(m.mercy_rule),
        "Away Logo": logo(m.lineups[0]),
        "Home Logo": logo(m.lineups[1]),
        "Event Num": f"{m.event_number}{'b' if m.play_over else 'a'}",
        "Away Player": m.lineups[0].player,
        "Home Player": m.lineups[1].player,
        "Away Port": m.lineups[0].port,
        "Home Port": m.lineups[1].port,
        "Inning": m.inning,
        "Half Inning": 0 if m.side is Side.AWAY else 1,
        "Away Score": m.header.score(Side.AWAY),
        "Home Score": m.header.score(Side.HOME),
        "Away Hits": m.header.hits(Side.AWAY),
        "Home Hits": m.header.hits(Side.HOME),
        "Away Inning Scores": m.header.away_innings[:MAX_INNINGS],
        "Home Inning Scores": m.header.home_innings[:MAX_INNINGS],
        "Balls": m.balls,
        "Strikes": m.strikes,
        "Outs": m.outs,
        "Star Chance": int(m.star_chance),
        "Away Stars": m.stars[0],
        "Home Stars": m.stars[1],
        "Pitcher Stamina": m.pitcher_stamina,
        "Chemistry Links on Base": m.chemistry_links,
        "Num Outs During Play": m.outs_during_play,
        "Pitcher Roster Loc": m.pitcher,
        "Batter Roster Loc": m.batter,
        "Away Batter Roster Loc": m.cursors[0],
        "Home Batter Roster Loc": m.cursors[1],
    }
    for lineup, spots, team in ((m.lineups[0], m.box.away, 0), (m.lineups[1], m.box.home, 1)):
        label = "Away" if team == 0 else "Home"
        for slot in range(9):
            hud[f"{label} Roster {slot}"] = _roster_entry(lineup, spots[slot], team, slot)
    for runner in m.runners:
        hud[f"Runner {runner.label}"] = {
            "Runner Roster Loc": runner.slot,
            "Runner Char Id": runner.character,
            "Runner Initial Base": runner.initial_base,
            "Out Type": runner.out_type,
            "Out Location": runner.out_location,
            "Steal": runner.steal,
            "Runner Result Base": runner.result_base,
        }
    if m.previous is not None:
        hud["Previous Event"] = _previous(m.previous)
    return hud


def _roster_entry(lineup: Lineup, spot: Spot, team: int, slot: int) -> JsonDict:
    character = lineup.roster[slot]
    attributes = character.attributes
    return {
        "Team": str(team),
        "RosterID": slot,
        "CharID": character,
        "Superstar": int(lineup.is_superstar),
        "Captain": int(slot == lineup.captain),
        "Fielding Hand": attributes.fielding_arm,
        "Batting Hand": attributes.batting_stance,
        "Fielding Position": lineup.positions[slot],
        "Defensive Stats": {
            "Batters Faced": spot.batters_faced,
            "Runs Allowed": spot.runs_allowed,
            "Earned Runs": spot.runs_allowed,
            "Batters Walked": spot.walks_allowed,
            "Batters Hit": spot.hit_batters,
            "Hits Allowed": spot.hits_allowed,
            "HRs Allowed": spot.home_runs_allowed,
            "Pitches Thrown": spot.pitches_thrown,
            "Stamina": spot.stamina,
            "Was Pitcher": int(spot.was_pitcher),
            "Strikeouts": spot.strikeouts_pitched,
            "Star Pitches Thrown": spot.star_pitches,
            "Big Plays": spot.big_plays,
            "Outs Pitched": spot.outs_pitched,
            "Batters Per Position": _position_counts(spot.batters_per_position),
            "Batter Outs Per Position": _position_counts(spot.batter_outs_per_position),
            "Outs Per Position": _position_counts(spot.outs_per_position),
        },
        "Offensive Stats": {
            "At Bats": spot.at_bats,
            "Hits": spot.hits,
            "Singles": spot.singles,
            "Doubles": spot.doubles,
            "Triples": spot.triples,
            "Homeruns": spot.home_runs,
            "Successful Bunts": spot.bunts,
            "Sac Flys": spot.sac_flies,
            "Strikeouts": spot.strikeouts,
            "Walks (4 Balls)": spot.walks,
            "Walks (Hit)": spot.hit_by_pitch,
            "RBI": spot.rbi,
            "Bases Stolen": spot.stolen_bases,
            "Star Hits": spot.star_hits,
        },
    }


def _previous(prev: Previous) -> JsonDict:
    block: JsonDict = {
        "RBI": prev.rbi,
        "Dead Ball Reason": prev.dead_ball,
        "Result of AB": prev.result,
    }
    if prev.pitch is None:
        return block
    pitch = prev.pitch
    out: JsonDict = {
        "Pitcher Team Id": 0 if prev.pitcher_side is Side.AWAY else 1,
        "Pitcher Char Id": prev.pitcher,
        "Pitch Type": pitch.type,
        "Charge Type": pitch.charge_type,
        "Star Pitch": int(pitch.is_star),
        "Pitch Speed": pitch.speed,
        "Ball Position - Strikezone": pitch.strike_zone_location or 0.0,
        "In Strikezone": int(bool(pitch.is_in_strike_zone)),
        "Bat Contact Pos - X": pitch.bat_location[0] if pitch.bat_location else 0.0,
        "Bat Contact Pos - Z": pitch.bat_location[1] if pitch.bat_location else 0.0,
        "DB": int(pitch.is_meatball),
        "Type of Swing": pitch.swing,
    }
    contact = prev.contact
    if contact is not None:
        rng = contact.rng or (0, 0, 0)
        location = contact.location or (0.0, 0.0)
        c: JsonDict = {
            "Type of Contact": contact.type,
            "Charge Power Up": contact.charge_power_up,
            "Charge Power Down": contact.charge_power_down,
            "Star Swing Five-Star": contact.moonshot,
            "Input Direction - Push/Pull": contact.push_pull,
            "Input Direction - Stick": contact.input_direction,
            "Frame of Swing Upon Contact": str(contact.swing_frame),
            "Ball Power": str(contact.power or 0),
            "Vert Angle": str(contact.vertical_angle or 0),
            "Horiz Angle": str(contact.horizontal_angle or 0),
            "Contact Absolute": contact.absolute or 0.0,
            "Contact Quality": contact.quality or 0.0,
            "RNG1": str(rng[0]),
            "RNG2": str(rng[1]),
            "RNG3": str(rng[2]),
            "Ball Velocity - X": contact.velocity[0],
            "Ball Velocity - Y": contact.velocity[1],
            "Ball Velocity - Z": contact.velocity[2],
            "Ball Contact Pos - X": location[0],
            "Ball Contact Pos - Z": location[1],
            "Ball Landing Position - X": contact.landing_location[0],
            "Ball Landing Position - Y": contact.landing_location[1],
            "Ball Landing Position - Z": contact.landing_location[2],
            "Ball Hang Time": contact.hang_frames or 0,
            "Ball Max Height": contact.max_height,
            "Contact Result - Primary": contact.primary_result,
            "Contact Result - Secondary": contact.secondary_result,
        }
        if prev.fielder is not None:
            slot, character, fielder = prev.fielder
            c["First Fielder"] = {
                "Fielder Roster Location": slot,
                "Fielder Position": fielder.position,
                "Fielder Character": character,
                "Fielder Action": fielder.action,
                "Fielder Jump": int(fielder.jumped),
                "Fielder Swap": 0,
                "Fielder Manual Selected": fielder.manual_select,
                "Fielder Position - X": fielder.location[0],
                "Fielder Position - Y": fielder.location[1],
                "Fielder Position - Z": fielder.location[2],
                "Fielder Bobble": fielder.bobble,
            }
        out["Contact"] = c
    block["Pitch"] = out
    return block


def render(value: Any, decoded: bool) -> Any:
    """Coded values as ids (``hud.json``) or labels (``decoded.hud.json``)."""
    if isinstance(value, dict):
        items = cast("dict[Any, Any]", value).items()
        return {_key(k): render(v, decoded) for k, v in items}
    if isinstance(value, list):
        return [render(v, decoded) for v in cast("list[Any]", value)]
    if isinstance(value, InputDirection):
        return value.label if decoded else value.value
    if isinstance(value, bool):
        return int(value)
    if hasattr(value, "id") and hasattr(value, "label"):
        return value.label if decoded else value.id
    return value


def _key(key: Any) -> str:
    # The per-position arrays are keyed by position label in both files.
    return key.label if isinstance(key, Position) else str(key)


def freeze(value: Any) -> Any:
    """A read-only copy of a JSON value: objects become mappings, arrays tuples."""
    if isinstance(value, Mapping):
        items = cast("Mapping[str, Any]", value).items()
        return MappingProxyType({k: freeze(v) for k, v in items})
    if isinstance(value, list | tuple):
        return tuple(freeze(v) for v in cast("Sequence[Any]", value))
    return value


def thaw(value: Any) -> Any:
    """A plain JSON copy of a value ``freeze`` made: mappings become dicts, tuples lists."""
    if isinstance(value, Mapping):
        return {k: thaw(v) for k, v in cast("Mapping[str, Any]", value).items()}
    if isinstance(value, tuple):
        return [thaw(v) for v in cast("tuple[Any, ...]", value)]
    return value


def describe(hud: Mapping[str, Any]) -> str:
    """One line for a decoded HUD."""
    half = "Top" if hud["Half Inning"] == 0 else "Bot"
    bases = "".join(b[0] if f"Runner {b}" in hud else "-" for b in ("1B", "2B", "3B"))
    return (
        f"{half} {hud['Inning']} | {hud['Away Player']} {hud['Away Score']} - "
        f"{hud['Home Score']} {hud['Home Player']} | {hud['Outs']} out, "
        f"{hud['Balls']}-{hud['Strikes']} | bases {bases} | event {hud['Event Num']} | "
        f"{hud['Away Logo']} @ {hud['Home Logo']}, {hud['StadiumID']}"
    )
