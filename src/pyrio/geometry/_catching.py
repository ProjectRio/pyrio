"""Whether a fielder can catch a batted ball, and how likely they are to bobble it.

From the game's fielding code (mssb-dtk ``fielder.c``): the catch checks
``checkIfCatchOccurs``, ``divingCatch`` and ``attemptJumpingCatch``, the jump in
``startFielderJump`` and ``jumpSetPosAndVelo``, and ``calculateBobble``. The
character's side of each, the fielder hitbox, is on
:class:`~pyrio.CharacterAttributes`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from functools import cache
from typing import TYPE_CHECKING

from .._characters import Ability
from .._float32 import f32
from ._fielders import FIELDER_LOCKOUT_FRAMES, FielderReach, fielder_reach

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .._characters import Character
    from .._codes import Position
    from ._point import Point

__all__ = ["Catch", "CatchKind", "bobble_chance", "catches_at", "find_catch"]


class CatchKind(Enum):
    """How a fielder catches the ball, as the game's catch animations tell them apart."""

    STANDARD = "standard"
    """Standing or running into it (``checkIfCatchOccurs``)."""
    RUNNING = "running"
    """A catch on the run, without stopping (``checkIfRunningCatchOccurs``)."""
    JUMP = "jump"
    """A jumping catch (``attemptJumpingCatch``), higher with Super Jump."""
    DIVE = "dive"
    """A diving catch (``divingCatch``), further with Sliding Catch."""
    WALL_JUMP = "wall jump"
    """Off the outfield wall, with Wall Jump."""
    CLAMBER = "clamber"
    """Up the outfield wall, with Clamber."""


# A ball whose apex is at least this high is a fly ball to divingCatch: a dive
# for it is timed to its landing, with no limit on how high it is.
_FLY_BALL_APEX = 5.0
# divingCatch dives for a low ball below line_drive_catch_height while it moves
# faster than this along the ground per frame, below catch_height once slower.
_FAST_BALL_SPEED = 0.25
# jumpArray: initial rise, gravity, horizontal speed (times 0.1 and the
# direction the fielder runs) and extra frames at the top, without and with
# Super Jump.
_JUMP = ((0.3, 0.02, 0.75, 6), (0.4, 0.02, 0.75, 12))
_JUMP_HORIZONTAL_SCALE = 0.1
# modWeightBasedFactors[weight].maxCatchDistance: how far along the ground a
# jumping fielder reaches for the ball; row 5 is for Magical Catch.
_JUMP_CATCH_DISTANCE = (1.0, 1.1, 1.2, 1.3, 1.4, 2.0)
_MAGICAL_CATCH_ROW = 5
# BobbleArray[toy field][character class]: per cent chance of a bobble, for an
# ordinary ball then a hard hit's, each centred / off-centre or running / action.
_BOBBLES = (
    ((2, 2, 10, 3, 7, 10), (3, 6, 10, 4, 11, 10), (3, 4, 10, 4, 15, 10), (1, 1, 10, 1, 5, 10)),
    (
        (20, 40, 50, 30, 40, 50),
        (30, 50, 60, 50, 70, 70),
        (40, 60, 70, 60, 80, 80),
        (10, 20, 30, 10, 30, 40),
    ),
)


@dataclass(frozen=True, slots=True, kw_only=True)
class Catch:
    """How a fielder could catch a batted ball, and the first frame they could.

    Distances are along the ground from the fielder's starting spot.
    """

    kind: CatchKind
    """``STANDARD``, ``DIVE`` or ``JUMP``."""
    frame: int
    """Frames after contact: the index into the trajectory."""
    point: Point
    """Where the ball is when it's caught."""
    distance: float
    """How far ``point`` is from the fielder's starting spot."""
    reach: float
    """How far the fielder can get for this kind of catch by ``frame``; at least ``distance``."""
    fielder: FielderReach
    """The fielder's movement at ``frame``."""

    @property
    def margin(self) -> float:
        """How much further the fielder could have reached: ``reach - distance``."""
        return self.reach - self.distance


@cache
def _jump_heights(super_jump: bool) -> tuple[float, ...]:
    """How high a jump has lifted the fielder each frame after it starts (``jumpSetPosAndVelo``)."""
    rise, gravity, _, top_frames = _JUMP[super_jump]
    velocity = f32(rise)
    apex_frame = int(f32(velocity / f32(gravity))) + 1
    countdown = 2 * apex_frame + top_frames
    height = 0.0
    heights: list[float] = []
    while countdown > 0:
        velocity = f32(velocity - f32(gravity))
        if countdown >= apex_frame and velocity < 0.0:
            velocity = 0.0
        height = f32(height + velocity)
        countdown -= 1
        heights.append(max(height, 0.0))
    return tuple(heights)


def catches_at(
    trajectory: Sequence[Point],
    frame: int,
    character: Character,
    position: Position,
    *,
    is_superstar: bool = False,
    sprint: bool = True,
) -> tuple[Catch, ...]:
    """Every way a human-controlled fielder could catch the ball at one frame of its flight.

    ``trajectory`` is the ball's flight, one point per frame from contact, as
    :attr:`pyrio.sim.HitResult.trajectory` gives it, and ``frame`` an index
    into it: frames after contact. The fielder is frozen at their starting spot
    for the position's lockout (:data:`FIELDER_LOCKOUT_FRAMES`), then moves as
    :func:`fielder_reach` has them, straight at the ball. With ``running`` and
    ``diving`` from :func:`fielder_reach` at ``frame`` and the character's
    fielder hitbox:

    - ``STANDARD``: the ball is below ``catch_height`` and within
      ``running + catch_radius``.
    - ``DIVE``: within ``diving``. A fly ball, one whose apex is 5 or higher,
      is dived for on its last frame in the air; a lower ball on any frame it's
      below ``line_drive_catch_height`` (``catch_height`` once it slows to 0.25
      a frame along the ground).
    - ``JUMP``: the ball is above ``catch_height`` but within it of the top of
      a jump (higher with Super Jump). The jump starts after the lockout: the
      fielder runs until then, moves ``0.075`` a frame during it and reaches
      ``1.0`` to ``1.4`` further by ``weight`` (``2.0`` with Magical Catch).

    In that order; empty when the ball is on the ground or out of reach. This
    is how far the game lets a fielder reach, not a replay of its
    frame-by-frame catch animations: like :func:`fielder_reach` it's the most a
    fielder at ``position`` can do. Wall jumps, clambers and fielders' special
    catches (Suction, Tongue Catch) aren't modelled.
    """
    if not 0 <= frame < len(trajectory):
        raise ValueError(f"frame must be 0 to {len(trajectory) - 1}, not {frame}")
    point = trajectory[frame]
    height = point[1]
    if frame == 0 or height <= 0.0:
        return ()
    attributes = character.attributes.with_superstar() if is_superstar else character.attributes
    fielder = fielder_reach(character, position, frame, is_superstar=is_superstar, sprint=sprint)
    distance = fielder.distance_to(point)
    catches: list[Catch] = []

    def add(kind: CatchKind, reach: float) -> None:
        catches.append(
            Catch(
                kind=kind,
                frame=frame,
                point=point,
                distance=distance,
                reach=reach,
                fielder=fielder,
            )
        )

    if height < attributes.catch_height:
        reach = fielder.running + attributes.catch_radius
        if distance <= reach:
            add(CatchKind.STANDARD, reach)

    if max(p[1] for p in trajectory) >= _FLY_BALL_APEX:
        can_dive = frame + 1 >= len(trajectory) or trajectory[frame + 1][1] <= 0.0
    else:
        previous = trajectory[frame - 1]
        fast = math.hypot(point[0] - previous[0], point[2] - previous[2]) > _FAST_BALL_SPEED
        can_dive = height <= (
            attributes.line_drive_catch_height if fast else attributes.catch_height
        )
    if can_dive and fielder.diving > fielder.running and distance <= fielder.diving:
        add(CatchKind.DIVE, fielder.diving)

    if height >= attributes.catch_height:
        jumps = _jump_heights(Ability.SUPER_JUMP in attributes.abilities)
        jump_speed = _JUMP[0][2] * _JUMP_HORIZONTAL_SCALE
        magical = Ability.MAGICAL_CATCH in attributes.abilities
        jump_reach = _JUMP_CATCH_DISTANCE[_MAGICAL_CATCH_ROW if magical else attributes.weight]
        lockout = FIELDER_LOCKOUT_FRAMES[position]
        for k, lift in enumerate(jumps, start=1):
            if frame - k < lockout:
                break
            if lift <= height <= lift + attributes.catch_height:
                before = fielder_reach(
                    character, position, frame - k, is_superstar=is_superstar, sprint=sprint
                )
                reach = before.running + k * jump_speed + jump_reach
                if distance <= reach:
                    add(CatchKind.JUMP, reach)
                    break
    return tuple(catches)


def find_catch(
    trajectory: Sequence[Point],
    character: Character,
    position: Position,
    *,
    is_superstar: bool = False,
    sprint: bool = True,
) -> Catch | None:
    """How a human-controlled fielder could catch the ball before it lands, and when.

    A standing catch if there is one, else a dive, else a jump, each at the
    first frame :func:`catches_at` finds it: a player gets under a ball rather
    than leap for it early. ``None`` when no frame of the flight is in reach.
    """
    first: dict[CatchKind, Catch] = {}
    for frame in range(1, len(trajectory)):
        for catch in catches_at(
            trajectory, frame, character, position, is_superstar=is_superstar, sprint=sprint
        ):
            if catch.kind is CatchKind.STANDARD:
                return catch
            first.setdefault(catch.kind, catch)
    return first.get(CatchKind.DIVE) or first.get(CatchKind.JUMP)


def bobble_chance(
    character: Character,
    kind: CatchKind,
    *,
    is_centred: bool = True,
    is_hard_hit: bool = False,
    is_pitcher: bool = False,
    is_toy_field: bool = False,
) -> float:
    """The chance, 0 to 1, that the fielder bobbles a catch (``calculateBobble``).

    By the character's class and the kind of catch: one in front of the body
    (``is_centred``), one to the side or on the run, or a dive or wall jump.
    A jump or clamber counts as centred. The odds are higher while the ball
    still carries a hard hit's energy (``is_hard_hit``): a fully charged nice
    contact or Bowser's star swing, until the energy fades (every frame, and
    faster once it bounces). The pitcher's odds double for a hard hit. Super
    Catch never bobbles.

    The game rolls only for the first fielder to touch the ball, and not once
    it's come off a wall or been on the ground five frames or more.
    """
    attributes = character.attributes
    if Ability.SUPER_CATCH in attributes.abilities:
        return 0.0
    if kind in (CatchKind.DIVE, CatchKind.WALL_JUMP):
        column = 2
    elif kind is CatchKind.RUNNING or (kind is CatchKind.STANDARD and not is_centred):
        column = 1
    else:
        column = 0
    odds = _BOBBLES[is_toy_field][attributes.character_class.id][column + 3 * is_hard_hit]
    if is_hard_hit and is_pitcher:
        odds *= 2
    return odds * 10 / 1000
