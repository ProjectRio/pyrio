"""Synthetic HUD files: the file a Rio 2.3.0 client writes mid-game, for testing.

A client that crashes mid-game can resume from the last HUD it wrote. :func:`synthetic_hud`
fakes that file for any game situation, so the resume path, and tools that read HUDs, can be
tested without playing to that point. It simulates a whole game plate appearance by plate
appearance, so the box score, pitcher lines, scores and runners agree with each other::

    >>> from pyrio.synthetic import synthetic_hud
    >>> hud = synthetic_hud(innings_selected=3, inning=3, half_inning=0, outs=2,
    ...                     runners=frozenset({1, 3}), lead=0, seed=1)
    >>> hud.errors
    []
    >>> hud.decoded["Away Score"] == hud.decoded["Home Score"]
    True

``hud.write(directory)`` writes ``hud.json`` and ``decoded.hud.json`` there; point it at a
client's ``User/HudFiles`` to resume from it. ``python -m pyrio.synthetic`` does the same
from the command line.
"""

from ._generate import SimulationError, SyntheticHUD, synthetic_hud

__all__ = ["SimulationError", "SyntheticHUD", "synthetic_hud"]
