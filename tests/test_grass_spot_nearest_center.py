"""A grass training spot should be as close to a usable Center as the safety rules allow (owner, 2026-11-24)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import resource_runtime as rr
from modules.navigation import NavigationError

MAP = (0, 19)
PETALBURG = SimpleNamespace(value="petalburg-outdoor")
RUSTBORO = SimpleNamespace(value="rustboro-outdoor")


@pytest.fixture(autouse=True)
def clean():
    rr._center_cost_cache.clear()
    yield
    rr._center_cost_cache.clear()


class Graph:
    """Cost to a Center door is a fixed table; ``None`` means unreachable."""

    def __init__(self, table):
        self.table = table

    def walking_cost(self, source, target):
        value = self.table.get((source[1], target[0]))
        if value is None:
            return SimpleNamespace(status="unreachable", cost=None)
        return SimpleNamespace(status="reachable", cost=value)


def run(table, reachable_doors, tiles):
    sources = {
        "petalburg-outdoor": SimpleNamespace(interior_map=(8, 4)),
        "rustboro-outdoor": SimpleNamespace(interior_map=(11, 5)),
    }

    def plan(world, start, goal):
        if goal.target.destination_map not in reachable_doors:
            raise NavigationError("no route")
        return ("plan",)

    with (
        patch.object(rr, "get_world_map_graph", return_value=Graph(table)),
        patch.object(rr, "pokemon_center_candidates", return_value=(PETALBURG, RUSTBORO)),
        patch("modules.map_data.get_map_enum", side_effect=lambda value: value),
        patch.object(rr, "healing_source_for_destination", side_effect=lambda value: sources[value]),
        patch.object(rr, "plan_with_world_navigation", side_effect=plan),
    ):
        return rr._walking_cost_to_nearest_center(object(), (MAP, (1, 1)), MAP, tiles)


TABLE = {
    ((9, 8), (8, 4)): 185,
    ((9, 8), (11, 5)): 119,
    ((29, 58), (8, 4)): 57,
    ((29, 58), (11, 5)): 235,
}


def test_each_tile_costs_the_nearest_center_that_a_safe_route_reaches():
    costs = run(TABLE, {(8, 4), (11, 5)}, [(9, 8), (29, 58)])
    assert costs == {(9, 8): 119, (29, 58): 57}


def test_a_center_the_safe_route_cannot_reach_is_not_counted():
    """Rustboro is nearer from the north pocket but unreachable under trainer avoidance, so the pocket costs its Petalburg distance."""

    costs = run(TABLE, {(8, 4)}, [(9, 8), (29, 58)])
    assert costs == {(9, 8): 185, (29, 58): 57}


def test_every_center_searched_and_unreachable_is_a_definite_no_way_out():
    assert run(TABLE, set(), [(9, 8)]) is rr._NO_WAY_OUT


def test_a_search_that_could_not_run_is_not_a_judgement():
    sources = {
        "petalburg-outdoor": SimpleNamespace(interior_map=(8, 4)),
        "rustboro-outdoor": SimpleNamespace(interior_map=(11, 5)),
    }

    def broken(world, start, goal):
        raise RuntimeError("the world is not built yet")

    with (
        patch.object(rr, "get_world_map_graph", return_value=Graph(TABLE)),
        patch.object(rr, "pokemon_center_candidates", return_value=(PETALBURG, RUSTBORO)),
        patch("modules.map_data.get_map_enum", side_effect=lambda value: value),
        patch.object(rr, "healing_source_for_destination", side_effect=lambda value: sources[value]),
        patch.object(rr, "plan_with_world_navigation", side_effect=broken),
    ):
        assert rr._walking_cost_to_nearest_center(object(), (MAP, (1, 1)), MAP, [(9, 8)]) is None


def test_a_map_with_no_way_out_is_refused_for_training():
    with pytest.raises(rr.TrainingMapUnsafe, match="no trainer-safe route to a Center"):
        rr.require_a_way_out(rr._NO_WAY_OUT, MAP)
    rr.require_a_way_out(None, MAP)  # not judged: never refuses
    rr.require_a_way_out({(1, 1): 5}, MAP)


def test_pockets_with_no_road_to_a_center_are_dropped_when_other_spots_have_one():
    costs = {(1, 1): 40, (2, 2): rr._BEYOND_ANY_CENTER, (3, 3): 90}
    assert rr.spots_with_a_way_out(costs, [(2, 2), (1, 1), (3, 3)]) == [(1, 1), (3, 3)]


def test_when_no_spot_has_a_road_or_nothing_was_judged_the_candidates_stand():
    candidates = [(1, 1), (2, 2)]
    assert (
        rr.spots_with_a_way_out({(1, 1): rr._BEYOND_ANY_CENTER, (2, 2): rr._BEYOND_ANY_CENTER}, candidates)
        == candidates
    )
    assert rr.spots_with_a_way_out(None, candidates) == candidates
    assert rr.spots_with_a_way_out(rr._NO_WAY_OUT, candidates) == candidates


def test_a_tile_with_no_walkable_road_to_any_center_sorts_last():
    costs = run({((9, 8), (8, 4)): 185}, {(8, 4)}, [(9, 8), (3, 3)])
    assert costs[(3, 3)] == rr._BEYOND_ANY_CENTER and costs[(9, 8)] == 185
