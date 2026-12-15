"""Stadium geometry: walls, the boundary, collision meshes, hazards, the bases and fielders.

Built from the game's own data: the stadium collision meshes, the park sheets
that place each hazard, the boundary outlines and the outfield-wall table
derived from the meshes. Every per-stadium function takes a
:class:`~pyrio.Stadium`; the bases and the fielders are the same at every
park. The data loads on first use, never at import::

    >>> from pyrio import Stadium
    >>> from pyrio.geometry import wall_at
    >>> wall_at(Stadium.MARIO_STADIUM, 0.0).height
    4.0

Coordinates are field units with home plate at the origin (see :data:`Point`).
"""

from __future__ import annotations

from ._boundary import area, boundary, boundary_crossing
from ._catching import Catch, CatchKind, bobble_chance, catches_at, find_catch
from ._fielders import (
    BASE_LOCATIONS,
    FIELDER_LOCKOUT_FRAMES,
    FIELDER_START_LOCATIONS,
    MOUND_LOCATION,
    FielderReach,
    fielder_reach,
)
from ._mesh import Surface, Triangle, mesh, triangles
from ._park import Hazard, HazardKind, StadiumPhysics, hazards, park_sheet, physics
from ._point import Point
from ._throwing import ThrowFlight, throw_flight
from ._walls import WallSegment, clears_wall, wall_at, wall_crossing, walls

__all__ = [
    "BASE_LOCATIONS",
    "FIELDER_LOCKOUT_FRAMES",
    "FIELDER_START_LOCATIONS",
    "MOUND_LOCATION",
    "Catch",
    "CatchKind",
    "FielderReach",
    "Hazard",
    "HazardKind",
    "Point",
    "StadiumPhysics",
    "Surface",
    "ThrowFlight",
    "Triangle",
    "WallSegment",
    "area",
    "bobble_chance",
    "boundary",
    "boundary_crossing",
    "catches_at",
    "clears_wall",
    "fielder_reach",
    "find_catch",
    "hazards",
    "mesh",
    "park_sheet",
    "physics",
    "throw_flight",
    "triangles",
    "wall_at",
    "wall_crossing",
    "walls",
]
