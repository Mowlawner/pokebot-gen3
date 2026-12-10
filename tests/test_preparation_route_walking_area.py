"""A preparation corridor starts from the walking area the player is in (live run supervised_1201_110558, Route 104's north half)."""

from types import SimpleNamespace

from modules.nuzlocke import resource_runtime as rr
from modules.world_navigation import WorldEdge, WorldMapGraph, WorldRoute

ROAD, WOODS, TOWN, FAR = (1, 0), (1, 1), (1, 2), (1, 3)


def edge(source, destination):
    return WorldEdge(source, destination, "warp", ((0, 0),), ((0, 0),))


class NorthHalf:
    """From ``ROAD``'s north half the town door cannot be reached; the Woods door can."""

    def exit_reachable(self, map_id, arrivals, edge, capabilities=frozenset()):
        return not (map_id == ROAD and edge.destination_map == TOWN)

    def exit_distance(self, map_id, arrivals, edge, capabilities=frozenset()):
        return 1 if self.exit_reachable(map_id, arrivals, edge) else None

    def arrival_reaches(self, map_id, arrivals, coordinate, capabilities=frozenset()):
        return True

    def arrival_distance(self, map_id, arrivals, coordinate, capabilities=frozenset()):
        return 1


def graph():
    edges = (
        WorldEdge(
            ROAD, TOWN, "warp", ((0, 0),), ((0, 0),), estimated_cost=1
        ),  # the map-level shortest, unreachable from the north half
        WorldEdge(ROAD, WOODS, "warp", ((1, 0),), ((0, 0),), estimated_cost=5),
        WorldEdge(WOODS, TOWN, "warp", ((0, 0),), ((0, 0),), estimated_cost=5),
        WorldEdge(TOWN, FAR, "warp", ((0, 0),), ((0, 0),), estimated_cost=1),
    )
    return WorldMapGraph(edges, reachability=NorthHalf())


import pytest


@pytest.fixture(autouse=True)
def no_rom_catalog(monkeypatch):
    """Synthetic maps have no ROM transitions: the lightweight-adapter fallback (every edge executable) applies."""

    def missing(map_id):
        raise AttributeError("no ROM metadata")

    monkeypatch.setattr(rr, "static_map_transitions", missing)


def test_the_map_level_route_is_used_when_no_position_is_given():
    assert rr._rom_backed_encounter_route(graph(), ROAD, FAR).maps == (ROAD, TOWN, FAR)


def test_a_position_makes_the_route_start_from_its_walking_area():
    route = rr._rom_backed_encounter_route(graph(), ROAD, FAR, (3, 3))
    assert route.maps == (ROAD, WOODS, TOWN, FAR)
