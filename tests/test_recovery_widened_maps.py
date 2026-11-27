"""A recovery search that fails everywhere is retried over the neighbouring maps, nearest the start first.

Live runs 66-67: Route 104 is two halves joined only through the Petalburg Woods warps, so from the north half no Center was reachable
over the coarse route's maps (Route 104, Petalburg City, Rustboro) and the bot sat idle for 11 minutes.
"""

from types import SimpleNamespace
from unittest.mock import patch

from modules.nuzlocke import resource_runtime as rr


def transitions(table):
    def lookup(map_id):
        return tuple(SimpleNamespace(destination=(destination, (1, 1))) for destination in table.get(map_id, ()))

    return lookup


def widen(route_maps, rings, start, table, limit=None):
    with patch.object(rr, "static_map_transitions", side_effect=transitions(table)):
        if limit is not None:
            with patch.object(rr, "_RECOVERY_WIDEN_MAP_LIMIT", limit):
                return rr._widen_recovery_maps(set(route_maps), rings, start)
        return rr._widen_recovery_maps(set(route_maps), rings, start)


ROUTE_104, PETALBURG, RUSTBORO, WOODS = (0, 19), (0, 0), (0, 3), (24, 11)
TABLE = {ROUTE_104: [WOODS, (17, 0)], RUSTBORO: [(11, 5), (11, 10), (11, 11)], PETALBURG: [(8, 4)]}


def test_no_rings_leaves_the_route_maps_alone():
    assert widen({ROUTE_104, PETALBURG, RUSTBORO}, 0, ROUTE_104, TABLE) == {ROUTE_104, PETALBURG, RUSTBORO}


def test_one_ring_adds_the_start_maps_neighbours_including_the_woods():
    maps = widen({ROUTE_104, PETALBURG, RUSTBORO}, 1, ROUTE_104, TABLE)
    assert WOODS in maps and (17, 0) in maps and (8, 4) in maps


def test_the_bound_is_spent_on_the_start_maps_neighbours_before_far_interiors():
    # room for only two more maps: the Woods and the shop next to the start, not the Rustboro interiors
    maps = widen({ROUTE_104, PETALBURG, RUSTBORO}, 1, ROUTE_104, TABLE, limit=5)
    assert maps == {ROUTE_104, PETALBURG, RUSTBORO, WOODS, (17, 0)}


def test_an_unreadable_map_is_skipped_and_the_rest_still_widen():
    def lookup(map_id):
        if map_id == RUSTBORO:
            raise KeyError(map_id)
        return transitions(TABLE)(map_id)

    with patch.object(rr, "static_map_transitions", side_effect=lookup):
        maps = rr._widen_recovery_maps({ROUTE_104, RUSTBORO}, 1, ROUTE_104)
    assert WOODS in maps
