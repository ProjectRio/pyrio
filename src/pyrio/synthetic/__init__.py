"""Synthetic HUD files: the file a Rio 2.3.0 client writes mid-game, for testing.

A client that crashes mid-game can resume from the last HUD it wrote. :func:`synthetic_hud`
fakes that file for any moment of a game, so the resume path, and tools that read HUDs, can
be tested without playing to that point. It plays a game up to the moment plate appearance
by plate appearance, drawing each from what real plate appearances in the same base-out
state did (Rio Web's games from 2.0.0 on), and counts the box score and stamina the way the
game does, so the files agree with themselves and look like a real game's::

    >>> from pyrio import Bases, Side
    >>> from pyrio.synthetic import synthetic_hud
    >>> hud = synthetic_hud(innings_selected=3, inning=3, batting_side=Side.AWAY, outs=2,
    ...                     bases=Bases.FIRST | Bases.THIRD, lead=0, seed=1)
    >>> hud.errors
    ()
    >>> hud.decoded["Away Score"] == hud.decoded["Home Score"]
    True

:func:`hud_from_game` writes the HUD for an event of a real game instead.
``hud.write(directory)`` writes ``hud.json`` and ``decoded.hud.json`` there; point it at a
client's ``User/HudFiles`` to resume from it. ``python -m pyrio.synthetic`` does the same
from the command line.
"""

from ._api import SyntheticHUD, synthetic_hud
from ._from_game import hud_from_game
from ._play import SimulationError

__all__ = ["SimulationError", "SyntheticHUD", "hud_from_game", "synthetic_hud"]
