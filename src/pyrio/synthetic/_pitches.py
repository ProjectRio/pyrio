"""The pitch, contact and first fielder of a HUD's previous event.

A real pitch that led to the same result is taken from the tables, and its swing (the
pitch, the swing, where bat and ball met, the charge and the game's three RNG values) is
played again with :mod:`pyrio.sim` for this batter and pitcher at this stadium. So the
contact's angles, power, velocity and landing are the ones the game would compute, and
a home run clears this park's wall. A few real swings are tried until one plays out the
way the result says (over the wall, foul, or fair and in the park).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .._codes import (
    AtBatResult,
    ChargeType,
    ContactType,
    FielderAction,
    FielderBobble,
    Hand,
    InputDirection,
    ManualSelect,
    PitchType,
    Position,
    PrimaryContactResult,
    PushPull,
    SecondaryContactResult,
    Stadium,
    SwingType,
)
from .._game import Contact, Pitch
from ..geometry import FIELDER_START_LOCATIONS
from ..sim import HitInputs, HitResult, LiveBallOutcome, play_out, simulate_hit

if TYPE_CHECKING:
    import random

    from .._characters import Character
    from ._tables import PitchSample, Tables

SWING_TRIES = 10
_SIMULATED = frozenset({SwingType.SLAP, SwingType.CHARGE, SwingType.BUNT})
_CAUGHT = frozenset(
    {
        AtBatResult.CAUGHT,
        AtBatResult.CAUGHT_LINE_DRIVE,
        AtBatResult.SACRIFICE_FLY,
        AtBatResult.FOUL_CATCH,
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class FirstFielder:
    position: Position
    action: FielderAction
    jumped: bool
    manual_select: ManualSelect
    location: tuple[float, float, float]
    bobble: FielderBobble


@dataclass(frozen=True, slots=True, kw_only=True)
class PitchOutcome:
    pitch: Pitch
    contact: Contact | None
    fielder: FirstFielder | None


def kind_of(result: AtBatResult) -> str:
    return str(result.id)


def make_pitch(
    rng: random.Random,
    tables: Tables,
    kind: str,
    *,
    batter: Character,
    batting_hand: Hand,
    pitcher: Character,
    stadium: Stadium,
    hazards: bool,
    batter_is_superstar: bool,
    pitcher_is_superstar: bool,
    fielder: Position | None = None,
) -> PitchOutcome:
    """A pitch of ``kind`` (an ``AtBatResult`` id, ``"ball"``, ``"strike"`` or ``"foul"``).

    ``fielder`` is the first fielder the play already credits, if any.
    """
    samples = tables.pitches[kind]
    sample = rng.choice(samples)
    if sample.contact_type is None or SwingType(sample.swing) not in _SIMULATED:
        return PitchOutcome(pitch=_pitch(sample), contact=None, fielder=None)

    want = _want(kind)
    best: tuple[PitchSample, HitResult] | None = None
    for attempt in range(SWING_TRIES):
        if attempt:
            sample = rng.choice(samples)
            if sample.contact_type is None or SwingType(sample.swing) not in _SIMULATED:
                continue
        hit = _simulate(
            sample,
            batter,
            batting_hand,
            pitcher,
            stadium,
            batter_is_superstar,
            pitcher_is_superstar,
        )
        if hit is None:
            continue
        best = (sample, hit)
        if want is None or play_out(hit, hazards=hazards).outcome in want:
            break
    if best is None:  # no real swing reached this batter's bat: meet it in the middle
        sample = rng.choice([s for s in samples if s.contact_type is not None] or list(samples))
        centred = _centred(sample)
        hit = _simulate(
            centred,
            batter,
            batting_hand,
            pitcher,
            stadium,
            batter_is_superstar,
            pitcher_is_superstar,
        )
        if hit is None:
            return PitchOutcome(pitch=_pitch(sample), contact=None, fielder=None)
        best = (centred, hit)
    sample, hit = best
    contact = _contact(sample, hit, kind)
    first = None
    position = fielder or sample.position
    if position is not None and kind not in ("foul",):
        caught = kind.isdigit() and AtBatResult(int(kind)) in _CAUGHT
        if caught:
            x, y, z = contact.landing_location
        else:
            x, y, z = FIELDER_START_LOCATIONS[position]
            x += rng.uniform(-3, 3)
            z += rng.uniform(-3, 3)
        first = FirstFielder(
            position=position,
            action=FielderAction(sample.action)
            if sample.action in (0, 2, 3)
            else FielderAction.NONE,
            jumped=sample.jumped,
            manual_select=ManualSelect(sample.manual_select),
            location=(round(x, 4), round(y, 4), round(z, 4)),
            bobble=FielderBobble(sample.bobble),
        )
    return PitchOutcome(pitch=_pitch(sample), contact=contact, fielder=first)


def _want(kind: str) -> frozenset[LiveBallOutcome] | None:
    """How the ball must play out for this kind of pitch, or None if it doesn't matter."""
    if kind == "foul" or kind == str(AtBatResult.FOUL_CATCH.id):
        return frozenset({LiveBallOutcome.FOUL})
    if kind == str(AtBatResult.HOME_RUN.id):
        return frozenset({LiveBallOutcome.HOME_RUN})
    if kind.isdigit() and AtBatResult(int(kind)) is AtBatResult.STRIKEOUT:
        return None
    fair = set(LiveBallOutcome) - {LiveBallOutcome.FOUL, LiveBallOutcome.HOME_RUN}
    if kind != str(AtBatResult.DOUBLE.id):
        fair.discard(LiveBallOutcome.GROUND_RULE_DOUBLE)
    return frozenset(fair)


def _simulate(
    sample: PitchSample,
    batter: Character,
    batting_hand: Hand,
    pitcher: Character,
    stadium: Stadium,
    batter_is_superstar: bool,
    pitcher_is_superstar: bool,
) -> HitResult | None:
    pitch_type = PitchType(sample.pitch_type)
    try:
        return simulate_hit(
            HitInputs(
                batter=batter,
                pitcher=pitcher,
                pitch_type=pitch_type,
                charge_type=ChargeType(sample.charge_type)
                if pitch_type is PitchType.CHARGE
                else None,
                swing=SwingType(sample.swing),
                batting_hand=batting_hand,
                input_direction=InputDirection(sample.stick),
                batter_x=sample.bat_x,
                ball_x=sample.ball_x,
                ball_z=sample.ball_z,
                charge_power_up=sample.charge_power_up,
                charge_power_down=sample.charge_power_down,
                swing_frame=sample.swing_frame,
                batter_is_superstar=batter_is_superstar,
                pitcher_is_superstar=pitcher_is_superstar,
                stadium=stadium,
                rng=sample.rng,
            )
        )
    except ValueError:  # out of this batter's reach, or an impossible combination
        return None


def _centred(sample: PitchSample) -> PitchSample:
    from dataclasses import replace

    return replace(sample, bat_x=0.0, ball_x=0.0)


def _pitch(sample: PitchSample) -> Pitch:
    pitch_type = PitchType(sample.pitch_type)
    return Pitch(
        type=pitch_type,
        charge_type=ChargeType(sample.charge_type)
        if pitch_type is PitchType.CHARGE
        else ChargeType.NONE,
        is_star=False,
        is_meatball=False,
        speed=sample.speed,
        swing=SwingType(sample.swing),
        strike_zone_location=sample.strike_zone_location,
        is_in_strike_zone=sample.in_strike_zone,
        bat_location=(sample.bat_x, sample.bat_z),
    )


def _contact(sample: PitchSample, hit: HitResult, kind: str) -> Contact:
    primary = (
        PrimaryContactResult(sample.primary_result)
        if sample.primary_result is not None
        else PrimaryContactResult.FAIR
    )
    secondary = (
        SecondaryContactResult(sample.secondary_result)
        if sample.secondary_result is not None
        else SecondaryContactResult.NONE
    )
    if kind == "foul":
        primary, secondary = PrimaryContactResult.FOUL, SecondaryContactResult.FOUL
    lx, ly, lz = hit.landing_location
    vx, vy, vz = hit.velocity
    return Contact(
        type=hit.contact_type
        if hit.contact_type is not ContactType.MISS
        else ContactType.SOUR_LEFT,
        swing_frame=sample.swing_frame,
        charge_power_up=round(sample.charge_power_up, 6),
        charge_power_down=round(sample.charge_power_down, 6),
        moonshot=hit.moonshot,
        push_pull=PushPull(sample.push_pull),
        input_direction=InputDirection(sample.stick),
        power=hit.power,
        vertical_angle=hit.vertical_angle,
        horizontal_angle=hit.horizontal_angle,
        absolute=round(hit.contact_absolute, 6),
        quality=round(hit.contact_quality, 6),
        rng=sample.rng,
        velocity=(round(vx, 6), round(vy, 6), round(vz, 6)),
        location=(round(sample.ball_x, 6), round(sample.ball_z, 6)),
        landing_location=(round(lx, 4), round(ly, 4), round(lz, 4)),
        max_height=round(hit.max_height, 4),
        hang_frames=hit.hang_frames,
        primary_result=primary,
        secondary_result=secondary,
    )
