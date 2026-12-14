"""A trainer is an obstacle, defeated or not, not just a sight line (live run 31: Gina and Mia on Route 104).

The static world treated a ROM trainer template as a hazard only, so offline and future-map routes walked through a trainer standing in a
one-tile corridor. Synthetic tests cover the helper; the Route 104 scenario needs the ROM and runs in the emulator tier.
"""

from types import SimpleNamespace

import pytest

from modules.overworld import ObjectObservation, static_trainer_blocked_coordinates

MAP = (9, 9)


def template(local_id, xy, *, movement="FACE_DOWN", defeated=False, flag_id=0, trainer_type="Normal"):
    return SimpleNamespace(
        kind="normal",
        local_id=local_id,
        trainer_type=trainer_type,
        flag_id=flag_id,
        is_trainer_defeated=defeated,
        movement_type=movement,
        local_coordinates=xy,
        script_symbol=f"Script_{local_id}",
        movement_range=(0, 0),
        trainer_range=2,
        elevation=3,
    )


def metadata(*templates):
    return SimpleNamespace(objects=tuple(templates))


def test_a_stationary_trainer_occupies_its_tile():
    assert static_trainer_blocked_coordinates(MAP, metadata(template(1, (27, 15)))) == {(27, 15)}


def test_a_defeated_trainer_still_occupies_its_tile():
    """Gina and Mia stay where they stand after the battle; only their sight line stops mattering."""

    both = metadata(template(1, (27, 15), defeated=True), template(2, (28, 15), defeated=False))
    assert static_trainer_blocked_coordinates(MAP, both) == {(27, 15), (28, 15)}


def test_a_trainer_that_wanders_is_only_a_starting_point_and_does_not_block():
    walking = metadata(
        template(1, (3, 3), movement="WANDER_AROUND"), template(2, (4, 4), movement="WALK_SEQUENCE_UP_RIGHT_LEFT_DOWN")
    )
    assert static_trainer_blocked_coordinates(MAP, walking) == frozenset()


def test_a_trainer_whose_runtime_object_exists_is_left_to_the_runtime_object():
    runtime = ObjectObservation(local_id=1, location=(MAP, (27, 15)), script="Script_1")
    assert static_trainer_blocked_coordinates(
        MAP, metadata(template(1, (27, 15)), template(2, (28, 15))), (runtime,)
    ) == {(28, 15)}


def test_an_object_that_is_not_a_trainer_is_not_a_trainer_obstacle():
    assert static_trainer_blocked_coordinates(MAP, metadata(template(1, (5, 5), trainer_type="None"))) == frozenset()


def test_the_lazy_future_map_world_blocks_trainer_tiles(monkeypatch):
    """Destination maps are built from static data in the global search: the tile under a trainer must be blocked there too."""

    from modules import navigation
    from modules.navigation import NavigableTile, _LazyStaticTileMapping

    free = {(MAP, (x, 0)): NavigableTile((MAP, (x, 0)), False, frozenset()) for x in range(4)}
    monkeypatch.setattr(navigation, "prewarm_static_map_observation", lambda map_id: ())
    monkeypatch.setattr(
        navigation,
        "prewarm_navigation_tiles",
        lambda map_id, tiles: navigation._static_navigation_tiles.__setitem__(map_id, (tiles, free)),
    )
    monkeypatch.setattr("modules.map.get_map_metadata", lambda map_id: metadata(template(1, (2, 0))))
    world = _LazyStaticTileMapping({}, {MAP}, static_maps=set())
    assert world.get((MAP, (2, 0))).blocked is True
    assert world.get((MAP, (1, 0))).blocked is False


# --- the Route 104 scenario of live run 31 (emulator tier: ROM and static map build) ---------------------------------------------------

ROUTE_104 = (0, 19)
RUSTBORO_CENTER = "RUSTBORO_CITY_POKEMON_CENTER_1F"
PETALBURG_CENTER = "PETALBURG_CITY_POKEMON_CENTER_1F"
GINA_MIA = {(27, 15), (28, 15)}
START = (30, 22)  # where run 31 stood when its recovery search failed


@pytest.fixture(scope="module")
def route_104_north():
    try:
        from tools.profile_map_build import boot

        boot("diag_prep1_20261105")
    except Exception as error:
        pytest.skip(f"emulator boot unavailable: {error}")
    from dataclasses import replace

    from modules.map import get_map_metadata
    from modules.map_path import Direction
    from modules.overworld import OverworldObservation, _static_map_observations, prewarm_static_map_observation
    from tests.test_woods_exit_selection import _with_trainer_triggers

    prewarm_static_map_observation(ROUTE_104)
    static = _static_map_observations[ROUTE_104]
    observation = OverworldObservation(
        map_id=ROUTE_104,
        player_coordinates=START,
        facing=Direction.South,
        controllable=True,
        tiles=static.tiles,
        warps=static.warps,
        objects=(),
        triggers=static.triggers,
        transitions=static.transitions,
        player_elevation=3,
        player_current_elevation=3,
    )
    observation = _with_trainer_triggers(observation)
    # Run 31's hazards: only Gina, Mia and Billy were undefeated (Haley, Winston and Ivan had been fought), but every trainer
    # still stands on its tile.
    live_hazards = {"trainer:(0, 19):23", "trainer:(0, 19):24", "trainer:(0, 19):28"}
    triggers = tuple(
        trigger
        for trigger in observation.triggers
        if not str(trigger.affordance_id or "").startswith("trainer:(0, 19)") or trigger.affordance_id in live_hazards
    )
    blocked = static_trainer_blocked_coordinates(ROUTE_104, get_map_metadata(ROUTE_104))
    return replace(observation, triggers=triggers, dynamic_blocked_coordinates=blocked)


def _plan(observation, center, mode):
    from modules.goals import EncounterMode, GoalConstraints, NavigationGoal, SemanticTarget
    from modules.map_data import MapRSE
    from modules.navigation import NavigationWorld, plan_with_world_navigation

    goal = NavigationGoal(
        SemanticTarget.map(getattr(MapRSE, center).value),
        constraints=GoalConstraints(trainer_mode=mode),
        encounter_mode=EncounterMode.AVOID,
    )
    return plan_with_world_navigation(
        NavigationWorld.from_overworld(observation), (ROUTE_104, START), goal, caller="test"
    )


def _steps(plan):
    return [action.source[1] for action in plan.actions if action.source and action.source[0] == ROUTE_104]


@pytest.mark.emulator
def test_the_helper_finds_gina_and_mia_on_route_104(route_104_north):
    from modules.map import get_map_metadata

    assert GINA_MIA <= static_trainer_blocked_coordinates(ROUTE_104, get_map_metadata(ROUTE_104))


@pytest.mark.emulator
def test_there_is_no_trainer_safe_route_to_rustboro_through_gina_and_mia(route_104_north):
    from modules.goals import TrainerMode
    from modules.navigation import NavigationError

    with pytest.raises(NavigationError):
        _plan(route_104_north, RUSTBORO_CENTER, TrainerMode.AVOID)


@pytest.mark.emulator
def test_a_route_that_may_cross_their_sight_line_still_never_steps_on_them(route_104_north):
    from modules.goals import TrainerMode

    plan, _ = _plan(route_104_north, RUSTBORO_CENTER, TrainerMode.IGNORE)
    assert plan.actions and not (GINA_MIA & set(_steps(plan)))
    assert {(27, 16), (28, 16)} & set(_steps(plan)), "the only way past is along the row they watch"


@pytest.mark.emulator
def test_neither_center_has_a_trainer_safe_route_from_the_north_half(route_104_north):
    """The second gate: Petalburg lies back through the Woods and past Billy and Cindy (the unresolved Route 104 approach in AGENTS.md).

    From the north half the bot is between two trainer gates, so a heal needs a fight or an item. Run 31 trained here and its recovery
    search found no route, correctly.
    """

    from modules.goals import TrainerMode
    from modules.navigation import NavigationError

    with pytest.raises(NavigationError):
        _plan(route_104_north, PETALBURG_CENTER, TrainerMode.AVOID)


@pytest.mark.emulator
def test_the_port_graph_still_calls_rustboro_walkable_by_fighting_past_them(route_104_north):
    """Reachability is geography: crossing a sight line is a fight, not a wall. Trainer tiles are obstacles, sight lines are not."""

    from modules.world_navigation import get_world_map_graph

    route = get_world_map_graph().route(ROUTE_104, (0, 3), check_ports=True, from_coordinate=START)
    assert route.maps[-1] == (0, 3)


def test_a_failed_navigation_search_names_its_goal_in_the_normal_log():
    """Run 31's failure record had hazards and a start tile but not what the search was for. Structural: the planning goal and error are in it."""

    import inspect

    from modules import agent_control

    source = inspect.getsource(agent_control)
    record = source[source.index('"NAVIGATION_SEARCH_FAILURE: "') :][:700]
    assert "goal=" in record and "error=" in record and "blocked_tiles=" in record
