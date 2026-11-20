"""The world graph's opt-in port check: a route must be walkable inside every map it crosses (Route 104 / Petalburg Woods).

Synthetic graph, no ROM. ``HUB`` has two exits into ``ROAD`` (a map that is not one walking area: the north arrival cannot reach the
road onward to ``TOWN``, the south arrival can), like Petalburg Woods and Route 104.
"""

import pytest

from modules.world_navigation import WorldEdge, WorldMapGraph, WorldNavigationError

HUB, ROAD, TOWN = (1, 1), (2, 2), (3, 3)
NORTH_ARRIVAL, SOUTH_ARRIVAL = (10, 30), (10, 38)


def edge(source, destination, source_xy, destination_xy, kind="warp"):
    return WorldEdge(source, destination, kind, (source_xy,), (destination_xy,))


# Insertion order makes the north exit the first of two equal-cost choices, as in the live graph.
HUB_NORTH = edge(HUB, ROAD, (14, 5), NORTH_ARRIVAL)
HUB_SOUTH = edge(HUB, ROAD, (16, 38), SOUTH_ARRIVAL)
ROAD_TO_HUB_NORTH = edge(ROAD, HUB, NORTH_ARRIVAL, (14, 6))
ROAD_TO_HUB_SOUTH = edge(ROAD, HUB, SOUTH_ARRIVAL, (16, 37))
ROAD_TO_TOWN = edge(ROAD, TOWN, (39, 50), (0, 50), kind="connection")
ROAD_TO_TOWN_ONLY_FROM_SOUTH = {SOUTH_ARRIVAL}


class FakeReachability:
    """Road exits to the town only from the south arrival; every other exit is open. Records what it was asked."""

    def __init__(self, answer=None):
        self.answer = answer
        self.asked = []

    def exit_reachable(self, map_id, arrivals, edge):
        self.asked.append((map_id, arrivals, edge))
        if self.answer is not None:
            return self.answer(map_id, arrivals, edge)
        if edge is not ROAD_TO_TOWN or arrivals is None:
            return True
        return bool(set(arrivals) & ROAD_TO_TOWN_ONLY_FROM_SOUTH)

    def arrival_reaches(self, map_id, arrivals, coordinate):
        return bool(arrivals) and SOUTH_ARRIVAL in arrivals


def graph(reachability):
    return WorldMapGraph(
        (HUB_NORTH, HUB_SOUTH, ROAD_TO_HUB_NORTH, ROAD_TO_HUB_SOUTH, ROAD_TO_TOWN), reachability=reachability
    )


def test_the_unchecked_route_takes_the_dead_end_north_exit():
    """The defect this check exists for: one graph node for ROAD, so the first equal-cost edge wins."""

    route = graph(FakeReachability()).route(HUB, TOWN)
    assert route.edges[0] is HUB_NORTH


def test_the_checked_route_takes_the_south_exit():
    fake = FakeReachability()
    route = graph(fake).route(HUB, TOWN, check_ports=True)
    assert route.edges == (HUB_SOUTH, ROAD_TO_TOWN)
    assert route.maps == (HUB, ROAD, TOWN)


def test_only_pairs_on_candidate_routes_are_ever_asked_about():
    fake = FakeReachability()
    graph(fake).route(HUB, TOWN, check_ports=True)
    asked_edges = {asked[2] for asked in fake.asked}
    assert asked_edges <= {HUB_NORTH, HUB_SOUTH, ROAD_TO_TOWN}  # never the way back; the world is not explored


def test_starting_in_the_dead_end_half_walks_back_out_first():
    route = graph(FakeReachability()).route(ROAD, TOWN, check_ports=True, from_coordinate=NORTH_ARRIVAL)
    assert route.edges == (ROAD_TO_HUB_NORTH, HUB_SOUTH, ROAD_TO_TOWN)  # back out the way it came, then in by the south exit


def test_starting_in_the_good_half_goes_straight_on():
    route = graph(FakeReachability()).route(ROAD, TOWN, check_ports=True, from_coordinate=SOUTH_ARRIVAL)
    assert route.edges == (ROAD_TO_TOWN,)


def test_the_destination_tile_must_be_reachable_from_the_arrival():
    route = graph(FakeReachability()).route(HUB, ROAD, check_ports=True, to_coordinate=(1, 1))
    assert route.edges == (HUB_SOUTH,)  # only the south arrival reaches the requested tile
    unchecked = graph(FakeReachability()).route(HUB, ROAD, check_ports=True)
    assert unchecked.edges == (HUB_NORTH,)  # no destination tile asked for: the cheapest edge stands


def test_unknown_answers_keep_the_edge_as_before():
    route = graph(FakeReachability(lambda *_: None)).route(HUB, TOWN, check_ports=True)
    assert route.edges[0] is HUB_NORTH


def test_without_a_provider_or_without_the_flag_nothing_changes():
    assert graph(None).route(HUB, TOWN, check_ports=True).edges[0] is HUB_NORTH
    assert graph(FakeReachability()).route(HUB, TOWN).edges[0] is HUB_NORTH


def test_a_route_with_no_walkable_way_is_not_found():
    closed = FakeReachability(lambda map_id, arrivals, edge: edge is not ROAD_TO_TOWN)
    with pytest.raises(WorldNavigationError):
        graph(closed).route(HUB, TOWN, check_ports=True)


def test_the_same_map_needs_no_check():
    fake = FakeReachability()
    assert graph(fake).route(HUB, HUB, check_ports=True).edges == ()
    assert fake.asked == []
