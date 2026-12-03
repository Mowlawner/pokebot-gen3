"""Staged travel with a target tile: arrival is "the tile is walkable from here", not "I am on the map" (run 174252: Route 104 / Woods loop)."""

from types import SimpleNamespace

from modules.nuzlocke import resource_runtime as rr

ROUTE = (0, 19)
WOODS = (24, 11)


class Reachability:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def arrival_reaches(self, map_id, arrivals, coordinate, capabilities=frozenset()):
        self.calls.append((map_id, arrivals, coordinate))
        return self.answer


def graph(answer):
    return SimpleNamespace(reachability=Reachability(answer))


def test_no_target_means_arrival_is_the_map():
    assert rr._target_reachable_here(graph(False), ROUTE, (21, 51), None) is True


def test_a_target_on_another_map_does_not_make_this_map_unarrived():
    assert rr._target_reachable_here(graph(False), ROUTE, (21, 51), (WOODS, (5, 5))) is True


def test_a_target_in_the_other_half_is_not_arrival():
    g = graph(False)
    assert rr._target_reachable_here(g, ROUTE, (21, 51), (ROUTE, (22, 27))) is False
    assert g.reachability.calls == [(ROUTE, ((21, 51),), (22, 27))]


def test_unknown_reachability_keeps_the_map_level_meaning():
    assert rr._target_reachable_here(graph(None), ROUTE, (21, 51), (ROUTE, (22, 27))) is True
    assert rr._target_reachable_here(SimpleNamespace(), ROUTE, (21, 51), (ROUTE, (22, 27))) is True


def exit_at(entry):
    return SimpleNamespace(entry=(WOODS, entry))


def test_only_the_exit_the_route_was_checked_from_is_a_candidate():
    north, south = exit_at((14, 5)), exit_at((16, 38))
    route = SimpleNamespace(edges=(SimpleNamespace(source_coordinates=((14, 5), (15, 5))),))
    assert rr._exits_on_the_route(route, (south, north)) == (north,)


def test_a_route_that_names_no_exit_leaves_every_candidate():
    north, south = exit_at((14, 5)), exit_at((16, 38))
    assert rr._exits_on_the_route(SimpleNamespace(edges=()), (south, north)) == (south, north)
    route = SimpleNamespace(edges=(SimpleNamespace(source_coordinates=()),))
    assert rr._exits_on_the_route(route, (south, north)) == (south, north)


def test_when_no_candidate_matches_the_route_every_candidate_stays():
    north, south = exit_at((14, 5)), exit_at((16, 38))
    route = SimpleNamespace(edges=(SimpleNamespace(source_coordinates=((50, 50),)),))
    assert rr._exits_on_the_route(route, (south, north)) == (south, north)
