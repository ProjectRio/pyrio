"""Catches and bobbles, from the game's fielding code."""

from __future__ import annotations

from pathlib import Path

import pytest

from pyrio import Character, Position, read_game
from pyrio.geometry import (
    FIELDER_LOCKOUT_FRAMES,
    FIELDER_START_LOCATIONS,
    CatchKind,
    bobble_chance,
    catches_at,
    find_catch,
)
from pyrio.geometry._catching import _jump_heights
from pyrio.sim import HitInputs, simulate_hit

STAT_FILES = Path(__file__).parent.parent / "fixtures" / "stat_files"


def test_a_jump_rises_holds_and_comes_down():
    # jumpArray: 0.3 up, 0.02 gravity, 6 frames at the top; Super Jump 0.4 and 12.
    plain, high = _jump_heights(False), _jump_heights(True)
    assert max(plain) == pytest.approx(2.1, abs=1e-5)
    assert max(high) == pytest.approx(3.8, abs=1e-5)
    assert plain.index(max(plain)) < len(plain) // 2
    assert len(high) > len(plain)


def _line(height: float, start: tuple[float, float], end: tuple[float, float], frames: int):
    """A flat ball at ``height`` from ``start`` to ``end`` (x, z), then on the ground."""
    points = [
        (
            start[0] + (end[0] - start[0]) * i / frames,
            height,
            start[1] + (end[1] - start[1]) * i / frames,
        )
        for i in range(frames + 1)
    ]
    return (*points, (end[0], 0.0, end[1]))


def test_a_liner_is_dived_for_only_below_the_line_drive_height():
    # A liner past the shortstop, over Mario's standing catch height (2.18) and
    # out of a jump's reach: below his line-drive height of 2.5 he dives for
    # it, above it he can't. DK's hitbox reaches 2.775 either way.
    x, _, z = FIELDER_START_LOCATIONS[Position.SHORTSTOP]
    low = _line(2.4, (0.0, 0.0), (x - 3.0, z + 40.0), 80)
    high = _line(2.6, (0.0, 0.0), (x - 3.0, z + 40.0), 80)
    dive = find_catch(low, Character.MARIO, Position.SHORTSTOP)
    assert dive is not None
    assert dive.kind is CatchKind.DIVE
    assert dive.point[1] == 2.4
    assert find_catch(high, Character.MARIO, Position.SHORTSTOP) is None
    assert find_catch(high, Character.DK, Position.SHORTSTOP) is not None


def test_a_ball_at_the_fielder_is_a_standing_catch():
    x, _, z = FIELDER_START_LOCATIONS[Position.CENTER_FIELD]
    ball = _line(1.0, (x, z - 20.0), (x, z), 200)
    catch = find_catch(ball, Character.MARIO, Position.CENTER_FIELD)
    assert catch is not None
    assert catch.kind is CatchKind.STANDARD
    assert catch.margin >= 0.0
    assert catch.fielder.frames == catch.frame


def test_the_fielder_is_frozen_for_the_lockout():
    # The shortstop can't move for 17 frames: a ball 3 away is out of reach until then.
    x, _, z = FIELDER_START_LOCATIONS[Position.SHORTSTOP]
    lockout = FIELDER_LOCKOUT_FRAMES[Position.SHORTSTOP]
    ball = tuple((x + 3.0, 1.0, z) for _ in range(lockout + 40))
    assert catches_at(ball, lockout, Character.MARIO, Position.SHORTSTOP) == ()
    later = catches_at(ball, lockout + 30, Character.MARIO, Position.SHORTSTOP)
    assert [c.kind for c in later][:1] == [CatchKind.STANDARD]
    # A ball right at them is caught standing, lockout or not.
    at_them = tuple((x, 1.0, z) for _ in range(10))
    assert catches_at(at_them, 5, Character.MARIO, Position.SHORTSTOP)[0].kind is CatchKind.STANDARD


def test_no_jump_starts_during_the_lockout():
    x, _, z = FIELDER_START_LOCATIONS[Position.SHORTSTOP]
    lockout = FIELDER_LOCKOUT_FRAMES[Position.SHORTSTOP]
    high = tuple((x, 3.5, z) for _ in range(lockout + 40))
    assert catches_at(high, lockout + 5, Character.MARIO, Position.SHORTSTOP) == ()
    jumps = catches_at(high, lockout + 30, Character.MARIO, Position.SHORTSTOP)
    assert [c.kind for c in jumps] == [CatchKind.JUMP]


def test_catches_at_any_frame_of_the_flight():
    x, _, z = FIELDER_START_LOCATIONS[Position.SHORTSTOP]
    liner = _line(2.4, (0.0, 0.0), (x - 3.0, z + 40.0), 80)
    first = find_catch(liner, Character.MARIO, Position.SHORTSTOP)
    assert first is not None
    assert catches_at(liner, first.frame, Character.MARIO, Position.SHORTSTOP)[0] == first
    assert catches_at(liner, len(liner) - 1, Character.MARIO, Position.SHORTSTOP) == ()  # landed
    with pytest.raises(ValueError, match="frame"):
        catches_at(liner, len(liner), Character.MARIO, Position.SHORTSTOP)


def test_a_ball_far_out_of_reach_is_not_caught():
    ball = _line(1.0, (0.0, 0.0), (0.0, 300.0), 120)
    assert find_catch(ball, Character.MARIO, Position.LEFT_FIELD) is None
    assert find_catch(((0.0, 0.0, 0.0),), Character.MARIO, Position.PITCHER) is None


def test_every_recorded_catch_is_in_reach():
    seen = 0
    for path in sorted(STAT_FILES.rglob("*.json")):
        game = read_game(path)
        for event in game.events:
            fielding = event.fielding
            if not event.result.is_caught or fielding is None or fielding.position is None:
                continue
            if event.result.name == "FOUL_CATCH":
                continue
            try:
                hit = simulate_hit(HitInputs.from_event(event, stadium=game.stadium))
            except ValueError:
                continue
            catch = find_catch(hit.trajectory, fielding.spot.character, fielding.position)
            assert catch is not None, (path.name, event.number)
            seen += 1
    assert seen > 30


def test_bobble_odds_by_class_and_catch():
    mario, yoshi = Character.MARIO, Character.YOSHI  # Balance, Speed
    assert bobble_chance(mario, CatchKind.STANDARD) == 0.02
    assert bobble_chance(mario, CatchKind.RUNNING) == 0.02
    assert bobble_chance(mario, CatchKind.DIVE) == 0.10
    assert bobble_chance(mario, CatchKind.STANDARD, is_hard_hit=True) == 0.03
    assert bobble_chance(mario, CatchKind.STANDARD, is_centred=False, is_hard_hit=True) == 0.07
    assert bobble_chance(yoshi, CatchKind.RUNNING, is_hard_hit=True) == 0.15
    # A jump is taken in front of the body; a wall jump is an action.
    assert bobble_chance(mario, CatchKind.JUMP) == bobble_chance(mario, CatchKind.STANDARD)
    assert bobble_chance(mario, CatchKind.WALL_JUMP) == bobble_chance(mario, CatchKind.DIVE)


def test_bobble_odds_for_the_pitcher_toy_field_and_super_catch():
    mario = Character.MARIO
    assert bobble_chance(mario, CatchKind.STANDARD, is_hard_hit=True, is_pitcher=True) == 0.06
    assert bobble_chance(mario, CatchKind.STANDARD, is_pitcher=True) == 0.02
    assert bobble_chance(mario, CatchKind.STANDARD, is_toy_field=True) == 0.2
    assert bobble_chance(Character.DIDDY, CatchKind.DIVE, is_hard_hit=True) == 0.0
