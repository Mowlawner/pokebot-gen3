"""Boss preparation (round 24): reach the gym town first; the cap is a ceiling, not a target."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import resource_runtime as rr

TOWN = (3, 2)
GYM = (6, 2)
ROUTE = (3, 20)
FOREST = (1, 0)


class _Graph:
    def __init__(self, routes):
        self.routes = routes

    def route(self, source, target):
        return SimpleNamespace(maps=self.routes[(source, target)])


_CONTEXT_FIELDS = ("campaign_preparation_target", "campaign_preparation_exp_budget", "campaign_preparation_ceiling")


@pytest.fixture(autouse=True)
def clean():
    saved = {name: getattr(rr.context, name, None) for name in _CONTEXT_FIELDS}
    rr._gym_town_reached.clear()
    yield
    rr._gym_town_reached.clear()
    for name, value in saved.items():  # the preparation loop publishes these; they must not leak into other tests
        setattr(rr.context, name, value)


def _run(generator):
    for _ in generator:
        pass


def _setup(here, *, unsafe=None, travel_error=None):
    graph = _Graph({(here, GYM): (here, ROUTE, TOWN, GYM), (here, TOWN): (here, ROUTE, TOWN), (TOWN, GYM): (TOWN, GYM)})
    travelled = []

    def travel(target, *args):
        travelled.append(target)
        if travel_error:
            raise travel_error
        yield

    def require(map_id):
        if unsafe is not None and map_id == unsafe:
            raise rr.TrainingMapUnsafe("too strong")

    return graph, travelled, travel, require


def _patches(here, graph, travel, require):
    return (
        patch.object(rr, "get_world_map_graph", return_value=graph),
        patch.object(rr, "get_player_location", return_value=(here, (1, 1))),
        patch.object(rr, "_travel_to_training_map", travel),
        patch.object(rr, "_require_map_the_trainee_can_train", require),
    )


def test_the_town_is_the_map_before_the_gym():
    graph, _, travel, require = _setup(FOREST)
    p = _patches(FOREST, graph, travel, require)
    with p[0], p[1]:
        assert rr._gym_town_for((GYM,)) == TOWN


def test_preparation_walks_to_the_town_first_and_only_once():
    graph, travelled, travel, require = _setup(FOREST)
    p = _patches(FOREST, graph, travel, require)
    with p[0], p[1], p[2], p[3]:
        _run(rr._reach_gym_town_first("prepare_brock", (GYM,)))
        _run(rr._reach_gym_town_first("prepare_brock", (GYM,)))
    assert travelled == [TOWN]


def test_a_party_already_in_town_does_not_travel():
    graph, travelled, travel, require = _setup(TOWN)
    graph.routes[(TOWN, GYM)] = (TOWN, GYM)
    p = _patches(TOWN, graph, travel, require)
    with p[0], p[1], p[2], p[3]:
        _run(rr._reach_gym_town_first("prepare_brock", (GYM,)))
    assert travelled == []


def test_a_party_that_cannot_safely_cross_the_route_prepares_where_planned():
    graph, travelled, travel, require = _setup(FOREST, unsafe=ROUTE)
    p = _patches(FOREST, graph, travel, require)
    with p[0], p[1], p[2], p[3]:
        _run(rr._reach_gym_town_first("prepare_brock", (GYM,)))
    assert travelled == []
    assert "prepare_brock" not in rr._gym_town_reached  # asked again once the party is stronger


def test_a_failed_trip_falls_back_to_preparing_where_planned():
    graph, travelled, travel, require = _setup(FOREST, travel_error=rr.NavigationError("blocked"))
    p = _patches(FOREST, graph, travel, require)
    with p[0], p[1], p[2], p[3]:
        _run(rr._reach_gym_town_first("prepare_brock", (GYM,)))
    assert travelled == [TOWN]
    assert "prepare_brock" not in rr._gym_town_reached


def test_training_stops_at_the_boss_minimum_not_the_cap():
    living = [SimpleNamespace(level=18), SimpleNamespace(level=20)]
    assert (
        rr._preparation_readiness(living, minimum_level=18, ready_check=None, guaranteed_check=None)
        == "minimum_reached"
    )
    below = [SimpleNamespace(level=17), SimpleNamespace(level=20)]
    assert rr._preparation_readiness(below, minimum_level=18, ready_check=None, guaranteed_check=None) is None


def test_the_preparation_loop_ends_at_the_minimum_without_travelling():
    party = [
        SimpleNamespace(level=18, is_egg=False, current_hp=20, total_hp=20),
        SimpleNamespace(level=19, is_egg=False, current_hp=20, total_hp=20),
    ]
    with (
        patch.object(rr, "get_party", return_value=party),
        patch.object(rr, "_travel_to_training_map", side_effect=AssertionError("must not travel")),
        patch.object(rr.PokemonIdentity, "from_pokemon", return_value=None),
        patch.object(rr.context, "nuzlocke_runtime", None, create=True),
    ):
        _run(rr._execute_campaign_preparation((3, 22), target_level=21, minimum_level=18))
