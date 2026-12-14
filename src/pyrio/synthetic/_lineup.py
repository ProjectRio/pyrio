"""Picking teams the way real players do: rosters, captains, batting orders, positions.

Characters are picked as often as real players pick them, captains as often as they
captain, each bats where real players bat them and fields where they field them. The
game mode decides whether a character may be picked twice: ranked modes don't allow it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .._characters import Character
from .._codes import Position, Side

if TYPE_CHECKING:
    import random
    from collections.abc import Mapping, Sequence

    from ._tables import GameMode, Tables

# Positions filled first are the ones fewest characters play well.
_FILL_ORDER = (
    Position.PITCHER,
    Position.CATCHER,
    Position.SHORTSTOP,
    Position.SECOND_BASE,
    Position.THIRD_BASE,
    Position.FIRST_BASE,
    Position.CENTER_FIELD,
    Position.LEFT_FIELD,
    Position.RIGHT_FIELD,
)


def pick_rosters(
    rng: random.Random,
    tables: Tables,
    mode: GameMode,
    *,
    rosters: Mapping[Side, Sequence[Character] | None],
    captains: Mapping[Side, Character | None],
    required: Mapping[Side, Sequence[Character]],
) -> dict[Side, tuple[list[Character], int]]:
    """Each side's roster in batting order, and its captain's slot.

    A given roster is used as given; otherwise the captain and the ``required``
    characters are on it and the rest are picked as real players pick them.
    """
    taken: set[Character] = set()
    for side in (Side.AWAY, Side.HOME):
        given = rosters[side]
        if given is not None:
            taken.update(given)
    for side in (Side.AWAY, Side.HOME):
        taken.update(required[side])
        captain = captains[side]
        if captain is not None:
            taken.add(captain)

    picked: dict[Side, tuple[list[Character], int]] = {}
    for side in (Side.AWAY, Side.HOME):
        given = rosters[side]
        if given is not None:
            roster = list(given)
            captain = captains[side]
            if captain is None:
                eligible = [c for c in roster if c.is_captain]
                weights = [tables.picks.get(c, (1, 1))[1] + 1.0 for c in eligible]
                captain = rng.choices(eligible, weights=weights)[0]
            picked[side] = (roster, roster.index(captain))
            continue
        members = list(dict.fromkeys(required[side]))
        captain = captains[side]
        if captain is None:
            pool = [
                c
                for c in Character
                if c.is_captain
                and c not in mode.banned
                and (mode.duplicates or c not in taken or c in members)
            ]
            weights = [tables.picks.get(c, (1, 1))[1] + 1.0 for c in pool]
            captain = rng.choices(pool, weights=weights)[0]
            taken.add(captain)
        if captain not in members:
            members.insert(0, captain)
        while len(members) < 9:
            pool = [
                c
                for c in Character
                if c not in mode.banned
                and (mode.duplicates or (c not in taken and c not in members))
            ]
            weights = [tables.picks.get(c, (1, 1))[0] + 1.0 for c in pool]
            char = rng.choices(pool, weights=weights)[0]
            members.append(char)
            taken.add(char)
        order = batting_order(rng, tables, members)
        picked[side] = (order, order.index(captain))
    return picked


def batting_order(
    rng: random.Random, tables: Tables, members: Sequence[Character]
) -> list[Character]:
    """The nine in a batting order, each as likely in each spot as real players bat them."""
    left = list(members)
    order: list[Character] = []
    for slot in range(9):
        weights = [tables.order.get(c, (1.0,) * 9)[slot] + 1.0 for c in left]
        i = rng.choices(range(len(left)), weights=weights)[0]
        order.append(left.pop(i))
    return order


def assign_positions(
    rng: random.Random,
    tables: Tables,
    roster: Sequence[Character],
    pinned: Mapping[int, Position],
) -> list[Position]:
    """A fielding position for each slot: ``pinned`` slots as given, the rest where real
    players put those characters."""
    positions: dict[int, Position] = dict(pinned)
    open_positions = [p for p in _FILL_ORDER if p not in positions.values()]
    for position in open_positions:
        slots = [s for s in range(9) if s not in positions]
        weights = [tables.positions.get(roster[s], (1.0,) * 9)[position.id] + 1.0 for s in slots]
        positions[rng.choices(slots, weights=weights)[0]] = position
    return [positions[s] for s in range(9)]
