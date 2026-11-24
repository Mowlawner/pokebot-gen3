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
    sources = {"petalburg-outdoor": SimpleNamespace(interior_map=(8, 4)), "rustboro-outdoor": SimpleNamespace(interior_map=(11, 5))}

    def plan(world, start, goal):
        if goal.target.destination_map not in reachable_doors:
            raise NavigationError("no route")
        return ("plan",)

    with (
        patch.object(rr, "get_world_map_graph", return_value=Graph(table)),
        patch.object(rr, "pokemon_center_candidates", return_value=(PETALBURG, RUSTBORO)),
        patch("modules.map_data.get_map_enum", side_effect=lambda value: value),
        patch.object(rr, "emerald_healing_source_for_destination", side_effect=lambda value: sources[value]),
        patch.object(rr, "plan_with_world_navigation", side_effect=plan),
    ):
        return rr._walking_cost_to_nearest_center(object(), (MAP, (1, 1)), MAP, tiles)


TABLE = {
    ((9, 8), (8, 4)): 185, ((9, 8), (11, 5)): 119,
    ((29, 58), (8, 4)): 57, ((29, 58), (11, 5)): 235,
}


def test_each_tile_costs_the_nearest_center_that_a_safe_route_reaches():
    costs = run(TABLE, {(8, 4), (11, 5)}, [(9, 8), (29, 58)])
    assert costs == {(9, 8): 119, (29, 58): 57}


def test_a_center_the_safe_route_cannot_reach_is_not_counted():
    """Rustboro is nearer from the north pocket but unreachable under trainer avoidance, so the pocket costs its Petalburg distance."""

    costs = run(TABLE, {(8, 4)}, [(9, 8), (29, 58)])
    assert costs == {(9, 8): 185, (29, 58): 57}


def test_no_usable_center_means_no_judgement():
    assert run(TABLE, set(), [(9, 8)]) is None


def test_a_tile_with_no_walkable_road_to_any_center_sorts_last():
    costs = run({((9, 8), (8, 4)): 185}, {(8, 4)}, [(9, 8), (3, 3)])
    assert costs[(3, 3)] == rr._BEYOND_ANY_CENTER and costs[(9, 8)] == 185
