"""Boss preparation (round 24): reach the gym town first; the cap is a ceiling, not a target."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import resource_runtime as rr

_CONTEXT_FIELDS = ("campaign_preparation_target", "campaign_preparation_exp_budget", "campaign_preparation_ceiling")

TOWN = (3, 2)
GYM = (6, 2)
ROUTE = (3, 20)
FOREST = (1, 0)
VIRIDIAN = (3, 1)
PEWTER = (3, 2)
ROUTE3 = (3, 21)
ROUTE4 = (3, 22)
MT_MOON_1F, MT_MOON_B1F, MT_MOON_B2F = (1, 1), (1, 2), (1, 3)
CERULEAN, CERULEAN_GYM = (3, 3), (7, 5)


class _Graph:
    def __init__(self, routes):
        self.routes = routes

    def route(self, source, target):
        return SimpleNamespace(maps=self.routes[(source, target)])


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


def _mon(name, level, nickname=None):
    from modules.pokemon import get_species_by_name  # noqa: F401  (species must exist in the active game's tables)
    from modules.trainer_readiness import _trainer_battler

    battler = _trainer_battler(name, level)
    return SimpleNamespace(
        species=battler.species,
        nickname=nickname or name,
        level=level,
        stats=battler.stats,
        ability=None,
        current_hp=battler.stats.hp,
        total_hp=battler.stats.hp,
        is_egg=False,
    )


def _table(*entries):
    from modules.pokemon import get_species_by_name

    return tuple(
        SimpleNamespace(species=get_species_by_name(name), min_level=lo, max_level=hi, encounter_rate=rate)
        for name, lo, hi, rate in entries
    )


TABLES = {
    ROUTE: _table(("Rattata", 3, 5, 50), ("Pidgey", 3, 5, 50)),
    FOREST: _table(("Caterpie", 3, 5, 30), ("Weedle", 3, 5, 30), ("Metapod", 4, 6, 20), ("Kakuna", 4, 6, 20)),
    ROUTE3: _table(("Pidgey", 6, 8, 40), ("Spearow", 6, 8, 40), ("Jigglypuff", 3, 7, 20)),
    MT_MOON_1F: _table(("Zubat", 6, 9, 50), ("Geodude", 7, 10, 30), ("Paras", 8, 10, 20)),
    MT_MOON_B1F: _table(("Zubat", 7, 10, 50), ("Geodude", 8, 10, 30), ("Paras", 8, 10, 20)),
    ROUTE4: _table(("Rattata", 8, 12, 40), ("Spearow", 8, 12, 40), ("Ekans", 6, 12, 20)),
}


def _scene(here, gym, town, between, party, tables=None):
    full = (here, *between, town)
    graph = _Graph({(here, gym): (*full, gym), (here, town): full})
    travelled = []

    def travel(target, *args):
        travelled.append(target)
        yield

    tables = TABLES if tables is None else tables
    patches = (
        patch.object(rr, "get_world_map_graph", return_value=graph),
        patch.object(rr, "get_player_location", return_value=(here, (1, 1))),
        patch.object(rr, "_travel_to_training_map", travel),
        patch.object(rr, "get_party", return_value=party),
        patch("modules.nuzlocke.wild_threat.land_encounters_for_map", lambda map_id: tables.get(map_id, ())),
        patch.object(rr, "_undefeated_trainers_on_map", return_value=0),
    )
    return travelled, patches


def _walk(here, gym, town, between, party, tables=None, objective="prepare_brock"):
    travelled, patches = _scene(here, gym, town, between, party, tables)
    printed = []
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patch.object(
        rr, "print_always", lambda m: printed.append(m() if callable(m) else m)
    ):
        _run(rr._reach_gym_town_first(objective, (gym,)))
    return travelled, printed


def test_the_town_is_the_map_before_the_gym():
    travelled, patches = _scene(VIRIDIAN, GYM, PEWTER, (ROUTE, FOREST, ROUTE), [])
    with patches[0], patches[1]:
        assert rr._gym_town_for((GYM,)) == PEWTER


def test_an_ordinary_early_firered_party_goes_to_pewter_before_brock_prep():
    # A starter at level 8 with a level-3 catch: the weakest member could never train on Route 2, but the starter clears the route.
    party = [_mon("Squirtle", 8), _mon("Rattata", 3, "Bessie")]
    travelled, printed = _walk(VIRIDIAN, GYM, PEWTER, (ROUTE, FOREST, ROUTE), party)
    assert travelled == [PEWTER]
    assert any(line.startswith("CAMPAIGN_GYM_TOWN_FIRST") for line in printed)
    assert not any("TOWN_SKIPPED" in line for line in printed)


def test_an_ordinary_firered_party_goes_to_cerulean_before_misty_prep():
    party = [_mon("Wartortle", 17), _mon("Pidgeotto", 16), _mon("Rattata", 9), _mon("Caterpie", 8, "Charles")]
    travelled, printed = _walk(
        PEWTER, CERULEAN_GYM, CERULEAN, (ROUTE3, MT_MOON_1F, MT_MOON_B1F, ROUTE4), party, objective="prepare_misty"
    )
    assert travelled == [CERULEAN]
    assert not any("TOWN_SKIPPED" in line for line in printed)


def test_the_trip_is_skipped_only_when_not_even_the_strongest_member_can_clear_the_route_and_says_why():
    party = [_mon("Rattata", 3, "Bessie"), _mon("Caterpie", 3)]
    travelled, printed = _walk(
        PEWTER, CERULEAN_GYM, CERULEAN, (ROUTE3, MT_MOON_1F, MT_MOON_B1F, ROUTE4), party, objective="prepare_misty"
    )
    assert travelled == []
    skipped = [line for line in printed if "TOWN_SKIPPED" in line]
    assert skipped and "cannot safely clear the route ahead" in skipped[0] and "level 3" in skipped[0]
    assert "prepare_misty" not in rr._gym_town_reached  # asked again once the party is stronger


def test_preparation_walks_to_the_town_only_once():
    party = [_mon("Squirtle", 8)]
    travelled, patches = _scene(VIRIDIAN, GYM, PEWTER, (ROUTE, FOREST, ROUTE), party)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        _run(rr._reach_gym_town_first("prepare_brock", (GYM,)))
        _run(rr._reach_gym_town_first("prepare_brock", (GYM,)))
    assert travelled == [PEWTER]


def test_a_party_already_in_town_does_not_travel():
    travelled, patches = _scene(PEWTER, GYM, PEWTER, (), [_mon("Squirtle", 8)])
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        _run(rr._reach_gym_town_first("prepare_brock", (GYM,)))
    assert travelled == []


def test_a_failed_trip_falls_back_to_preparing_where_planned():
    party = [_mon("Squirtle", 8)]
    travelled, patches = _scene(VIRIDIAN, GYM, PEWTER, (ROUTE, FOREST, ROUTE), party)

    def failing(target, *args):
        travelled.append(target)
        raise rr.NavigationError("blocked")
        yield

    with patches[0], patches[1], patches[3], patches[4], patches[5], patch.object(
        rr, "_travel_to_training_map", failing
    ):
        _run(rr._reach_gym_town_first("prepare_brock", (GYM,)))
    assert travelled == [PEWTER]
    assert "prepare_brock" not in rr._gym_town_reached


def test_route_trainers_are_fought_on_the_way_when_the_planner_accepts_them():
    party = [_mon("Squirtle", 8)]
    travelled, patches = _scene(VIRIDIAN, GYM, PEWTER, (ROUTE, FOREST, ROUTE), party)
    passes = []

    def fake_pass(map_id, **kwargs):
        passes.append(map_id)
        return
        yield

    with (
        patches[0],
        patches[1],
        patches[2],
        patches[3],
        patches[4],
        patch.object(rr, "_undefeated_trainers_on_map", lambda map_id: 2 if map_id == FOREST else 0),
        patch.object(rr, "_extra_trainer_map_pass", fake_pass),
    ):
        _run(rr._reach_gym_town_first("prepare_brock", (GYM,)))
    assert passes == [FOREST] and travelled == [PEWTER]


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
