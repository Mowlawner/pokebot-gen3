"""Supervised run 160054: Viridian Forest tile (25, 55), Sammy undefeated, ``defeat_brock`` idle for 650 s on "No legal route".

The state is the run's own stall capture (FireRed, Weedle-only Sammy at (7, 22), Rick/Doug/Anthony defeated, Charlie undefeated but harmless).
What was found offline from it:

* The trainer-safe search to Brock's interaction fails; allowing Sammy alone restores a route (Charlie does not).
* The failed search proved nothing because only ``ActivateTrigger`` goals were probed; a map or interaction goal is travel and is now probed too.
* The proven cut becomes a known, unavoidable route risk for the objective, which the campaign prepares for and engages first.
* The engage-all hunt could not assess Sammy (out of camera, no script symbol) and deferred him for the whole run as "no readiness assessment".

These need the ROM and the static map build, so they run in the emulator tier (``--run-emulator``).
"""

import dataclasses
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.emulator

STATE = Path(__file__).parent / "states" / "firered" / "viridian_forest_south_half_sammy_cuts_the_way_to_pewter.ss1"
SAMMY = "trainer:(1, 0):5"
CHARLIE = "trainer:(1, 0):10"


@pytest.fixture(scope="module")
def forest():
    try:
        from tools.profile_map_build import boot

        boot("_probe_firered")
    except Exception as error:  # no ROM or profile on this machine
        pytest.skip(f"emulator boot unavailable: {error}")
    from modules.agent_control import observe_agent
    from modules.context import context
    from modules.navigation import NavigationWorld, canonical_map_id
    from modules.nuzlocke.frlg_campaign_registry import frlg_capability_definition

    context.emulator.load_save_state(STATE.read_bytes())
    for _ in range(120):
        context.emulator.run_single_frame()
    goal = frlg_capability_definition("defeat_brock").readiness_goal
    overworld = observe_agent(goal=goal).overworld
    world = NavigationWorld.from_overworld(overworld)
    start = (canonical_map_id(overworld.map_id), tuple(overworld.player_coordinates))
    return SimpleNamespace(goal=goal, overworld=overworld, world=world, start=start, context=context)


def _plan(forest, goal):
    from modules.agent_control import plan_with_world_navigation

    return plan_with_world_navigation(forest.world, forest.start, goal, caller="test")


def test_the_trainer_safe_route_to_brock_is_cut_by_sammy_alone(forest):
    from modules.navigation import NavigationError

    assert forest.start == ((1, 0), (25, 55))
    with pytest.raises(NavigationError):
        _plan(forest, forest.goal)
    for allowed, restores in ((SAMMY, True), (CHARLIE, False)):
        constraints = dataclasses.replace(forest.goal.constraints, allow_trainer_ids=frozenset({allowed}))
        goal = dataclasses.replace(forest.goal, constraints=constraints)
        if restores:
            assert _plan(forest, goal) is not None
        else:
            with pytest.raises(NavigationError):
                _plan(forest, goal)


def test_a_failed_search_to_an_interaction_goal_publishes_the_cut_as_travel_evidence(forest):
    from modules import agent_control

    forest.context.campaign_scripted_route = None
    agent_control._publish_scripted_route_evidence(forest.world, forest.start, forest.goal, None)
    evidence = forest.context.campaign_scripted_route
    assert evidence is not None and evidence.travel is True
    assert evidence.forced_trainer_ids == (SAMMY,) and evidence.jointly is False


def test_the_evidence_is_a_known_unavoidable_route_risk_for_the_boss_objective(forest):
    from modules import agent_control
    from modules.modes import campaign

    forest.context.campaign_scripted_route = None
    agent_control._route_probe_last.clear()
    agent_control._publish_scripted_route_evidence(forest.world, forest.start, forest.goal, None)
    risks = campaign._scripted_route_evidence_risks(
        SimpleNamespace(map_id=forest.start[0]), SimpleNamespace(objective_id="defeat_brock")
    )
    assert [(risk.trainer_id, risk.avoidability.value, risk.confidence) for risk in risks] == [
        (SAMMY, "unavoidable", "known")
    ]


def test_the_hunt_can_assess_a_trainer_that_is_out_of_camera(forest):
    from modules.modes import campaign

    forest.context.campaign_trainer_facts = ()  # nothing in camera, as when the hunt deferred Sammy for the whole run
    readiness = campaign._hunt_readiness_of(SAMMY)
    assert readiness is not None and readiness.status is not None


@pytest.mark.parametrize(
    "objective_id",
    ["collect_item:MAP_VIRIDIAN_FOREST:ground:5,41:ITEM_POKE_BALL", "prepare_brock", "obtain_encounter:1:0"],
)
def test_route_cut_evidence_never_promotes_a_trainer_for_an_optional_objective(forest, objective_id):
    """Run 181116: the Poke Ball pickup behind Sammy promoted him, readiness failed, and prepare_brock and the pickup swapped for 140k frames."""

    from modules import agent_control
    from modules.modes import campaign

    forest.context.campaign_scripted_route = None
    agent_control._route_probe_last.clear()
    agent_control._publish_scripted_route_evidence(forest.world, forest.start, forest.goal, None)
    assert forest.context.campaign_scripted_route is not None  # the evidence stands (it is a fact about the map)
    overworld = SimpleNamespace(map_id=forest.start[0])
    assert campaign._scripted_route_evidence_risks(overworld, SimpleNamespace(objective_id=objective_id)) == ()
    assert campaign._scripted_route_evidence_risks(overworld, SimpleNamespace(objective_id="defeat_brock")) != ()
