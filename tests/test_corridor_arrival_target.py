"""The approach corridor's arrival tile must be one the journey can walk to: a connection lands along a whole border row (Route 2 north, FireRed)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.nuzlocke import resource_runtime as rr

PEWTER = (3, 2)
ROUTE2 = (3, 20)
FOREST = (1, 0)


def _graph(reachable_tiles):
    def walking_cost(start, goal):
        tile = goal[1]
        if tile in reachable_tiles:
            return SimpleNamespace(status="reachable", cost=abs(tile[0] - 12) + 1)
        return SimpleNamespace(status="unreachable", cost=None)

    reachability = SimpleNamespace(region_representative=lambda map_id, tile: tuple(tile))
    return SimpleNamespace(reachability=reachability, walking_cost=walking_cost)


def _route(coordinates):
    edge = SimpleNamespace(destination_map=ROUTE2, destination_coordinates=frozenset(coordinates))
    return SimpleNamespace(edges=(edge,), maps=(PEWTER, ROUTE2, FOREST))


def test_the_arrival_tile_is_a_walkable_one_not_the_first_of_the_border_row():
    row = [(x, 0) for x in range(24)]
    with patch.object(rr, "_rom_backed_encounter_route", lambda *args, **kwargs: _route(row)):
        target = rr._corridor_arrival_target(_graph({(11, 0), (12, 0), (13, 0)}), FOREST, ROUTE2, (PEWTER, (21, 28)))

    assert target == (ROUTE2, (12, 0))  # the nearest walkable tile; (0, 0) is a corner nothing can stand on


def test_with_no_priceable_tile_the_first_tile_is_kept_as_before():
    row = [(x, 0) for x in range(24)]
    with patch.object(rr, "_rom_backed_encounter_route", lambda *args, **kwargs: _route(row)):
        target = rr._corridor_arrival_target(_graph(set()), FOREST, ROUTE2, (PEWTER, (21, 28)))

    assert target == (ROUTE2, (0, 0))
