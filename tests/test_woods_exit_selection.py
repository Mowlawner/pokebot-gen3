"""Petalburg Woods, tile (15, 5): why the Mart walk found "No legal route" (run 23, supervised_1120_143950).

Findings reproduced here with the real planners and the ROM's static map data (no live perception):

* From (15, 5) a legal route exists. The full cross-map planner, given the Petalburg Mart as the goal, walks south through the
  Woods and leaves by its south exit (y = 38).
* The world graph models Route 104 as ONE map. Its north half (the Woods' north exits land there) cannot reach the south part
  (where the road to Petalburg leaves) except back through the Woods, but the graph's cheapest Woods -> Route 104 edge is the
  north exit (14, 5) -> (10, 30).
* ``_observed_exit_goal`` aligns the tactical exit with that graph edge, so from ANY tile in the Woods, even beside the south
  exit, it asks for ReachWarp (14, 5). The executor then walks to Route 104's north half, finds no road to Petalburg there, and
  re-enters the Woods through (11, 30): a transition cycle until the loop detector or a blocked-tile memory ends it
  ("No legal route ... ReachWarp(14, 5)" once (14, 5) is remembered as blocked; the sibling warp (15, 5) leads to the same half).

These tests need the ROM and the static map build, so they run in the emulator tier (``--run-emulator``).
"""

from dataclasses import replace

import pytest

pytestmark = pytest.mark.emulator

WOODS = (24, 11)
ROUTE_104 = (0, 19)
PETALBURG_MART = (8, 6)


@pytest.fixture(scope="module")
def woods():
    try:
        from tools.profile_map_build import boot

        boot("diag_prep1_20261105")
    except Exception as error:  # no ROM or profile on this machine
        pytest.skip(f"emulator boot unavailable: {error}")
    from modules.map_path import Direction
    from modules.overworld import OverworldObservation, _static_map_observations, prewarm_static_map_observation

    for map_id in (WOODS, ROUTE_104):
        prewarm_static_map_observation(map_id)

    class Fixture:
        def observation(self, map_id, start, blocked=frozenset()):
            static = _static_map_observations[map_id]
            return OverworldObservation(
                map_id=map_id,
                player_coordinates=start,
                facing=Direction.South,
                controllable=True,
                tiles=static.tiles,
                warps=static.warps,
                objects=(),
                triggers=static.triggers,
                transitions=static.transitions,
                dynamic_blocked_coordinates=blocked,
                player_elevation=3,
                player_current_elevation=3,
            )

        def transition(self, map_id, entry):
            return next(t for t in _static_map_observations[map_id].transitions if t.entry == (map_id, entry))

    return Fixture()


def _policy(target):
    from modules.goals import EncounterMode, GoalConstraints, NavigationGoal, TrainerMode

    return NavigationGoal(
        target, constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID), encounter_mode=EncounterMode.AVOID
    )


def _plan(world_observation, start, goal):
    from modules.navigation import NavigationWorld, plan_with_world_navigation

    result = plan_with_world_navigation(NavigationWorld.from_overworld(world_observation), start, goal, caller="test")
    return result[0] if isinstance(result, tuple) else result


def _mart_target():
    from modules.goals import SemanticTarget

    return SemanticTarget.interaction(PETALBURG_MART, "pokemart_clerk")


def _exit_goal(fixture, start, blocked=frozenset()):
    from modules.navigation import GoalAwareNavigator, NavigationWorld
    from modules.nuzlocke import emerald_capabilities as caps

    observation = fixture.observation(WOODS, start, blocked)
    navigator = GoalAwareNavigator(NavigationWorld.from_overworld(observation))
    goal = caps._observed_exit_goal(observation, navigator, _mart_target(), {}, _policy(_mart_target()))
    return getattr(goal, "target", goal)


def test_a_legal_route_leaves_the_woods_from_the_north_exit_tile(woods):
    """The first fact: (15, 5) is not a trap. The full planner reaches the Petalburg Mart by the Woods' south exit."""

    from modules.navigation import NavigationActionType

    plan = _plan(woods.observation(WOODS, (15, 5)), (WOODS, (15, 5)), _policy(_mart_target()))
    leaves_by = [
        action.source
        for action in plan.actions
        if action.action_type is NavigationActionType.WARP and action.source[0] == WOODS
    ]
    assert leaves_by and leaves_by[0][1][1] == 38, f"expected the south exit (y=38), got {leaves_by}"


def test_the_north_exit_pair_is_a_legal_local_route_too(woods):
    """Both north warps are one step from (15, 5); nothing about the tile geometry blocks them."""

    from modules.goals import ReachWarp

    for entry in ((14, 5), (15, 5)):
        warp = woods.transition(WOODS, entry)
        goal = _policy(ReachWarp(destination_map=warp.destination[0], destination=warp.destination, warp=warp))
        assert _plan(woods.observation(WOODS, (15, 5)), (WOODS, (15, 5)), goal).actions


def test_route_104s_north_half_reaches_a_south_tile_only_through_the_woods(woods):
    """The north exits land in a half of Route 104 that has no road to its south part: a south tile is planned through the Woods."""

    from modules.goals import EncounterMode, GoalConstraints, NavigationGoal, ReachLocation, TrainerMode
    from modules.navigation import NavigationActionType

    def goal(xy):
        return NavigationGoal(
            ReachLocation((ROUTE_104, xy)),
            constraints=GoalConstraints(trainer_mode=TrainerMode.IGNORE),
            encounter_mode=EncounterMode.IGNORE,
        )

    from modules.navigation import NavigationWorld, plan_with_world_navigation

    start = (ROUTE_104, (10, 29))
    plan, route = plan_with_world_navigation(
        NavigationWorld.from_overworld(woods.observation(ROUTE_104, (10, 29))), start, goal((14, 45)), caller="test"
    )
    assert route.maps == (ROUTE_104, WOODS, ROUTE_104)
    assert plan.destination == (ROUTE_104, (14, 45))
    assert any(action.action_type is NavigationActionType.WARP for action in plan.actions)
    # Control: from the south part the same destination is a plain local walk.
    assert _plan(woods.observation(ROUTE_104, (11, 39)), (ROUTE_104, (11, 39)), goal((14, 45))).actions


def test_the_world_graph_routes_the_woods_through_the_north_exit(woods):  # the graph is built from the booted ROM
    """Characterization of the root: one graph node for Route 104, so its cheapest Woods edge is the north exit."""

    from modules.world_navigation import get_world_map_graph

    route = get_world_map_graph().route(WOODS, PETALBURG_MART)
    first = route.edges[0]
    assert (first.source_map, first.destination_map) == (WOODS, ROUTE_104)
    assert first.source_coordinates == ((14, 5),) and first.destination_coordinates == ((10, 30),)


@pytest.mark.parametrize("start", [(15, 5), (15, 6), (16, 30), (17, 37)])
def test_exit_selection_toward_petalburg_uses_a_south_exit(woods, start):
    """Exit selection is port-checked: from every Woods tile it leaves by the south exit (y = 38), never the north pair."""

    target = _exit_goal(woods, start)
    assert target.warp.entry[1][1] == 38


def test_with_the_north_exit_blocked_the_selector_still_leaves_by_the_south_exit(woods):
    """Before the port check, a blocked (14, 5) left only its sibling (15, 5): the same dead-end half. Now it never offers it."""

    from modules.goals import ReachWarp
    from modules.navigation import NavigationError

    blocked = frozenset({(14, 5)})
    # A goal that names only (14, 5) still has no route once that tile is blocked (the live error message)...
    warp = woods.transition(WOODS, (14, 5))
    goal = _policy(ReachWarp(destination_map=warp.destination[0], destination=warp.destination, warp=warp))
    with pytest.raises(NavigationError, match="No legal route"):
        _plan(woods.observation(WOODS, (15, 5), blocked), (WOODS, (15, 5)), goal)
    # ...but the selector no longer asks for it, and does not fall back to the sibling north warp either.
    assert _exit_goal(woods, (15, 5), blocked).warp.entry[1][1] == 38


def test_the_port_checked_graph_route_leaves_the_woods_by_the_south_exit(
    woods,
):  # the graph is built from the booted ROM
    """The root, fixed: with ports checked the cheapest Woods -> Route 104 edge toward Petalburg is a south exit."""

    from modules.world_navigation import get_world_map_graph

    graph = get_world_map_graph()
    plain = graph.route(WOODS, PETALBURG_MART)
    checked = graph.route(WOODS, PETALBURG_MART, check_ports=True, from_coordinate=(15, 5))
    assert plain.edges[0].source_coordinates == ((14, 5),)  # the unchecked route is unchanged (opt-in per call)
    assert checked.edges[0].source_coordinates[0][1] == 38
    assert checked.maps[:2] == (WOODS, ROUTE_104)


# --- A trainer in the other half of Route 104 (live run 26: Winston, from the south half, sat 180 s on "No legal route") ------------


def _trainer_goal(local_id):
    from modules.goals import EncounterMode, EngageTrainer, GoalConstraints, NavigationGoal, TrainerMode

    return NavigationGoal(
        EngageTrainer(f"trainer:{ROUTE_104}:{local_id}"),
        constraints=GoalConstraints(trainer_mode=TrainerMode.ENGAGE),
        encounter_mode=EncounterMode.IGNORE,
    )


def _with_trainer_triggers(observation):
    """Add the ROM trainer templates' triggers, as perception does (the static observation fixture carries none)."""

    from modules.map import get_map_metadata
    from modules.overworld import (
        TriggerObservation,
        resolve_object_activation_positions,
        static_trainer_observations,
        trainer_engagement_locations,
        trainer_hazard_locations,
    )

    trainers = static_trainer_observations(observation.map_id, get_map_metadata(observation.map_id))
    tiles = observation.tiles
    size = get_map_metadata(observation.map_id).map_size
    triggers = list(observation.triggers)
    for trainer in trainers:
        activation = resolve_object_activation_positions(trainer, trainers, tiles, size)
        triggers.append(
            TriggerObservation(
                trigger_id=f"static_object:{trainer.local_id}:{trainer.script}",
                locations=frozenset({trainer.location}),
                activation_locations=frozenset(location for location, _ in activation),
                kind="trainer_hazard",
                affordance_id=trainer.trainer_id,
                hazard_locations=trainer_hazard_locations(trainer, tiles, trainers),
                hazard_kind="trainer",
                engagement_locations=trainer_engagement_locations(trainer, tiles, trainers),
                trainer_defeated=trainer.trainer_defeated,
                requires_input=False,
            )
        )
    return replace(observation, triggers=tuple(triggers))


def _plan_with_route(world_observation, start, goal):
    from modules.navigation import NavigationWorld, plan_with_world_navigation

    return plan_with_world_navigation(NavigationWorld.from_overworld(world_observation), start, goal, caller="test")


def test_a_trainer_in_the_north_half_is_planned_from_the_south_half_through_the_woods(woods):
    """Winston (local id 25) stands in the north half; from the south half the only way is out through the Woods and back in."""

    from modules.navigation import NavigationActionType

    start = (ROUTE_104, (11, 39))
    plan, route = _plan_with_route(
        _with_trainer_triggers(woods.observation(ROUTE_104, (11, 39))), start, _trainer_goal(25)
    )
    assert route.maps == (ROUTE_104, WOODS, ROUTE_104)
    warps = [action for action in plan.actions if action.action_type is NavigationActionType.WARP]
    assert [action.source[0] for action in warps] == [ROUTE_104, WOODS]


def test_a_trainer_in_the_south_half_is_planned_from_the_north_half_through_the_woods(woods):
    """Billy (local id 28) is in the south half; from the north half the same way round."""

    start = (ROUTE_104, (10, 29))
    plan, route = _plan_with_route(
        _with_trainer_triggers(woods.observation(ROUTE_104, (10, 29))), start, _trainer_goal(28)
    )
    assert route.maps == (ROUTE_104, WOODS, ROUTE_104)
    assert plan.actions
