"""Throws, from the game's throw setup."""

from __future__ import annotations

import pytest

from pyrio import Character, Position
from pyrio.geometry import BASE_LOCATIONS, FIELDER_START_LOCATIONS, throw_flight

_SS = FIELDER_START_LOCATIONS[Position.SHORTSTOP]
_FROM_SHORT = (_SS[0], 1.0, _SS[2])
_FIRST = BASE_LOCATIONS[1]


def test_throw_speed_follows_the_arm():
    # throwSpeedArray, interpolated by tens, over 200.
    assert Character.MARIO.attributes.throwing_power == 60
    assert Character.MARIO.attributes.throw_speed == 0.625  # 125 / 200
    assert Character.DK.attributes.throw_speed == pytest.approx(0.65)  # 130 / 200
    assert Character.MARIO.attributes.with_superstar().throw_speed == pytest.approx(0.8)


def test_a_throw_across_the_diamond():
    throw = throw_flight(Character.MARIO, Character.LUIGI, _FROM_SHORT, _FIRST)
    assert throw.speed == 0.625
    assert throw.distance == pytest.approx(34.24, abs=0.01)
    assert throw.frames is not None
    assert 50 < throw.frames < 70
    assert 0.0 < throw.angle < 0.3


def test_a_flick_and_chemistry_each_speed_it_up():
    normal = throw_flight(Character.MARIO, Character.LUIGI, _FROM_SHORT, _FIRST)
    flicked = throw_flight(Character.MARIO, Character.LUIGI, _FROM_SHORT, _FIRST, is_flicked=True)
    both = throw_flight(
        Character.MARIO, Character.LUIGI, _FROM_SHORT, _FIRST, is_flicked=True, is_chemistry=True
    )
    assert flicked.speed == pytest.approx(normal.speed * 1.1)
    assert both.speed == pytest.approx(normal.speed * 1.2)
    assert normal.frames is not None
    assert flicked.frames is not None
    assert both.frames is not None
    assert normal.frames > flicked.frames > both.frames


def test_a_slow_receiver_gets_a_slower_loftier_throw():
    quick = throw_flight(Character.MARIO, Character.LUIGI, _FROM_SHORT, _FIRST)
    waited = throw_flight(Character.MARIO, Character.LUIGI, _FROM_SHORT, _FIRST, receiver_frames=70)
    assert waited.speed < quick.speed
    assert waited.frames is not None
    assert quick.frames is not None
    assert waited.frames > quick.frames


def test_laser_beam():
    home = BASE_LOCATIONS[0]
    plain = throw_flight(Character.DK, Character.MARIO, _FROM_SHORT, home)
    laser = throw_flight(Character.DK, Character.MARIO, _FROM_SHORT, home, is_laser=True)
    assert laser.speed == pytest.approx(plain.speed * 1.3)
    with pytest.raises(ValueError, match="Laser Beam"):
        throw_flight(Character.MARIO, Character.LUIGI, _FROM_SHORT, home, is_laser=True)


def test_a_throw_that_cannot_carry_lands_short():
    cf = FIELDER_START_LOCATIONS[Position.CENTER_FIELD]
    throw = throw_flight(Character.MARIO, Character.MARIO, (cf[0], 1.0, cf[2]), BASE_LOCATIONS[0])
    assert throw.frames is None
    with pytest.raises(ValueError, match="receiver_frames"):
        throw_flight(Character.MARIO, Character.MARIO, _FROM_SHORT, _FIRST, receiver_frames=-1)
