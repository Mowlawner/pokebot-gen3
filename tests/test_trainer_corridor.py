from types import SimpleNamespace

from modules.nuzlocke.trainer_corridor import trainer_corridor_maps


def graph(*pairs):
    edges = {}
    for source, destination in pairs:
        edges.setdefault(source, []).append(SimpleNamespace(destination_map=destination))
    return SimpleNamespace(outgoing=lambda map_id: tuple(edges.get(map_id, ())))


# Cerulean's shape: the gym (7,5) opens on the city (3,3); Route 24 (3,43) and Route 25 (3,44) lie beyond it, Route 4 (3,22) behind.
GYM, CITY, ROUTE24, ROUTE25, ROUTE4, MT_MOON = (7, 5), (3, 3), (3, 43), (3, 44), (3, 22), (1, 1)
WORLD = graph(
    (GYM, CITY),
    (CITY, GYM),
    (CITY, ROUTE24),
    (CITY, ROUTE4),
    (ROUTE24, ROUTE25),
    (ROUTE4, MT_MOON),
)


def test_the_city_and_the_routes_beyond_it_come_nearest_first_and_the_gym_is_left_to_its_own_pass():
    maps = trainer_corridor_maps(WORLD, (GYM,), has_undefeated_trainers=lambda m: True)
    assert maps == (CITY, ROUTE24, ROUTE4, ROUTE25, MT_MOON)
    assert GYM not in maps


def test_only_maps_with_an_undefeated_trainer_are_listed():
    defeated = {ROUTE24}
    maps = trainer_corridor_maps(WORLD, (GYM,), has_undefeated_trainers=lambda m: m not in defeated)
    assert ROUTE24 not in maps and ROUTE25 in maps  # a cleared map does not hide the ones past it


def test_the_walk_stops_at_the_hop_limit():
    assert trainer_corridor_maps(WORLD, (GYM,), has_undefeated_trainers=lambda m: True, hops=2) == (
        CITY,
        ROUTE24,
        ROUTE4,
    )
    assert trainer_corridor_maps(WORLD, (GYM,), has_undefeated_trainers=lambda m: True, hops=0) == ()


def test_no_gym_means_no_corridor():
    assert trainer_corridor_maps(WORLD, (), has_undefeated_trainers=lambda m: True) == ()


def test_preparation_passes_the_gym_first_then_the_corridor_and_never_forces_the_corridor():
    from unittest.mock import patch

    from modules.nuzlocke import resource_runtime as rr

    calls = []

    def fake_pass(extra_map, **kwargs):
        calls.append((extra_map, kwargs["force"]))
        return
        yield

    def nothing(*args, **kwargs):
        return
        yield

    with patch.object(rr, "_extra_trainer_map_pass", fake_pass), patch.object(
        rr, "_execute_campaign_preparation", nothing
    ), patch.object(rr, "_accept_preparation_if_ready"), patch.object(
        rr, "_trainer_corridor_for", return_value=(CITY, ROUTE24)
    ), patch.object(
        rr, "_active_preparation_level_cap_for_runtime", return_value=100
    ):
        for _ in rr.execute_campaign_preparation(
            (3, 21), target_level=20, objective_id="prepare_misty", extra_trainer_maps=(GYM,)
        ):
            pass
    assert calls == [(GYM, False), (CITY, False), (ROUTE24, False)]
