"""How a fielder's throw flies, and how long it takes to get there.

A port of the game's throw setup (mssb-dtk ``fielder_ai.c``):
``makeThrowVariables`` sets the throw's speed from the thrower's arm, and
``initializeThrowAngle_Speed_Length`` searches for the angle that brings the
ball to the receiver's glove and counts the frames it takes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .._characters import Ability
from .._float32 import f32

if TYPE_CHECKING:
    from .._characters import Character
    from ._point import Point

__all__ = ["ThrowFlight", "throw_flight"]

# The ball's gravity and air resistance while thrown (lbl_3_data_45FC and
# lbl_3_data_4600, the same as a batted ball's): each frame the speed keeps
# 1 - 40 / 10000 of itself.
_GRAVITY = 0.00274999999
_AIR_RESISTANCE = 40
# initializeThrowAngle_Speed_Length's speed for each throwSpeedType from 0 to
# 6. A normal throw is type 3; a chemistry throw and a flicked throw each take
# it one step faster.
_SPEED_STEPS = (1.3, 1.2, 1.1, 1.0, 0.9, 0.8, 0.7)
_NORMAL_STEP = 3
_LASER = 1.29999995  # lbl_3_data_4760[2]
_MAX_FRAMES = 900
_SEARCHES = 12
_MAX_SLOWDOWNS = 5
_SHORT_FRAMES = 600


@dataclass(frozen=True, slots=True, kw_only=True)
class ThrowFlight:
    """A throw as the game sets it up: its speed and angle, and how long it takes."""

    speed: float
    """How far the ball travels per frame as it leaves the hand."""
    angle: float
    """Radians above level."""
    distance: float
    """Along the ground from release to the target."""
    frames: int | None
    """Frames from release until the ball reaches the target, or ``None`` if the
    game's search found no angle that carries it there in the air (the game
    then counts it as 600)."""


def throw_flight(
    thrower: Character,
    receiver: Character,
    start: Point,
    target: Point,
    *,
    is_superstar: bool = False,
    is_flicked: bool = False,
    is_chemistry: bool = False,
    is_laser: bool = False,
    receiver_frames: int = 0,
) -> ThrowFlight:
    """The game's throw from ``start`` to ``target``, caught by ``receiver``.

    The speed is the thrower's :attr:`~pyrio.CharacterAttributes.throw_speed`
    (with ``is_superstar``, their starred arm), one step faster (1.1 times) for
    a chemistry throw and one more for a flicked one, where the stick swings to
    the base within six frames of pressing A; with both, 1.2 times. A Laser
    Beam throw home is a further 1.3 times. The game then tries up to twelve
    angles, with air resistance and gravity, for one that arrives below the
    top of the receiver's catch zone and above half of it. If the ball would
    arrive before the receiver can get there in ``receiver_frames``, it slows
    the throw by a tenth and lofts it, up to five times.

    ``start`` is where the ball leaves the hand (its height matters);
    ``target`` is where it's thrown to, along the ground. This is the full-speed
    throw a play at a base gets: the softer throws the game picks when no
    runner is in danger, or for a short toss, aren't modelled.
    """
    attributes = thrower.attributes.with_superstar() if is_superstar else thrower.attributes
    if is_laser and Ability.LASER_BEAM not in attributes.abilities:
        raise ValueError(f"{thrower} has no Laser Beam")
    if receiver_frames < 0:
        raise ValueError(f"receiver_frames must be 0 or more, not {receiver_frames}")

    step = _NORMAL_STEP - is_chemistry - is_flicked
    speed = attributes.throw_speed
    if step != _NORMAL_STEP:
        speed = f32(speed * f32(_SPEED_STEPS[step]))
    if is_laser:
        speed = f32(speed * f32(_LASER))

    air = f32(1.0 - _AIR_RESISTANCE / 10000.0)
    gravity = f32(_GRAVITY)
    receiver_top = f32(receiver.attributes.catch_height - f32(0.2))
    low = 0.2
    if f32(0.2) < f32(0.5 * receiver_top):
        low = f32(0.5 * receiver_top)
    distance = f32(
        math.sqrt(f32(f32((target[0] - start[0]) ** 2) + f32((target[2] - start[2]) ** 2)))
    )

    angle = 0.0
    best = 0.0
    last = 0.0
    delta = 0.025
    past = -9999.9
    arrival = 0
    previous = 0
    slowdowns = 0
    frames = 0
    height = 0.0
    for search in range(_SEARCHES):
        along = f32(speed * f32(math.cos(angle)))
        rise = f32(speed * f32(math.sin(angle)))
        height = f32(start[1])
        travelled = 0.0
        frames = 0
        while frames < _MAX_FRAMES:
            frames += 1
            along = f32(along * air)
            travelled = f32(travelled + along)
            rise = f32(rise - gravity)
            rise = f32(rise * air)
            height = f32(height + rise)
            if travelled > distance:
                arrival = 2 if height < low else 3 if height < receiver_top else 4
                break
            if height < 0.0:
                arrival = 1
                break
        if frames < receiver_frames and slowdowns < _MAX_SLOWDOWNS and arrival != 1:
            slowdowns += 1
            speed = f32(speed * f32(0.9))
            angle = f32(angle + delta)
            continue
        if arrival == 1:  # hit the ground first
            if previous >= 2:
                break
            if f32(travelled - distance) > past:
                best = angle
                past = f32(travelled - distance)
                angle = f32(angle + delta)
            else:
                angle = f32(0.5 * (best + angle))
        elif arrival == 2:  # arrived too low
            if previous <= 1:
                best = angle
                angle = f32(angle + delta)
                delta = f32(delta * f32(0.95))
            elif previous == 4:
                best = angle
                angle = f32(0.5 * (last + angle))
                delta = f32(delta * f32(0.95))
            else:
                if not height > past:
                    break
                best = angle
                angle = f32(angle + delta)
            past = height
        elif arrival == 3:  # in the receiver's glove
            best = angle
            break
        else:  # too high
            if previous <= 2:
                best = angle
                angle = f32(angle - delta) if search == 0 else f32(0.5 * (last + angle))
            else:
                if not height < past:
                    break
                best = angle
                angle = f32(angle - delta)
                delta = f32(delta * f32(0.95))
            past = height
        last = best
        previous = arrival

    return ThrowFlight(
        speed=speed,
        angle=best,
        distance=distance,
        frames=None if arrival == 1 else frames,
    )
