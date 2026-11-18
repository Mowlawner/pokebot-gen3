"""Live proof that a trainer cuts the only route toward a map target (supervised run 7, Petalburg Woods -> Rustboro)."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from modules.context import context
from modules.goals import GoalConstraints, NavigationGoal, SemanticTarget, TrainerMode
from modules.map_path import Direction
from modules.navigation import NavigationError
from modules.nuzlocke import emerald_capabilities
from modules.nuzlocke.emerald_capabilities import _observed_exit_goal
from modules.nuzlocke.scripted_route_evidence import trainer_route_risks
from modules.overworld import MapConnectionObservation

WOODS, ROUTE_104 = (24, 11), (0, 19)
JAMES = "trainer:(24, 11):10"
POLICY = NavigationGoal(SemanticTarget.map((0, 3)), constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID))
EXIT = MapConnectionObservation((WOODS, (14, 5)), (ROUTE_104, (14, 40)), required_facing=Direction.North)
TARGET = SemanticTarget.map(ROUTE_104)


def world():
    return SimpleNamespace(
        map_id=WOODS,
        player_coordinates=(17, 37),
        controllable=True,
        transitions=(EXIT,),
        warps=(),
        dynamic_blocked_coordinates=frozenset(),
        static_blocked_coordinates=frozenset(),
        triggers=(),
        objects=(),
    )


def navigator_needing(*needed):
    navigator = Mock()
    navigator.world = SimpleNamespace(
        triggers=(
            SimpleNamespace(
                affordance_id=JAMES,
                trigger_id=JAMES,
                hazard_kind="trainer",
                hazard_locations=frozenset({(WOODS, (7, 14))}),
            ),
        )
    )

    def plan(_start, goal, algorithm):
        if set(needed) <= set(goal.constraints.allow_trainer_ids):
            return SimpleNamespace(
                actions=(),
                metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=3, movement_actions=3),
            )
        raise NavigationError("No legal route")

    navigator.plan.side_effect = plan
    return navigator


@pytest.fixture(autouse=True)
def clean_context():
    context.campaign_scripted_route = None
    with patch.object(emerald_capabilities, "print_always", lambda message: None), patch.object(
        emerald_capabilities, "transition_world_route", return_value=SimpleNamespace(estimated_cost=1)
    ):
        yield
    context.campaign_scripted_route = None


def test_a_failed_safe_search_publishes_the_trainer_that_cuts_the_route_and_stops_wandering():
    progress = {}
    assert _observed_exit_goal(world(), navigator_needing(JAMES), TARGET, progress, POLICY) is None
    evidence = context.campaign_scripted_route
    assert evidence.travel and evidence.forced_trainer_ids == (JAMES,) and evidence.map_id == WOODS
    assert [risk.trainer_id for risk in trainer_route_risks(evidence, WOODS)] == [JAMES]


def test_nothing_is_claimed_when_no_allowance_restores_a_route():
    assert _observed_exit_goal(world(), navigator_needing("nobody"), TARGET, {}, POLICY) is None
    assert context.campaign_scripted_route is None


def test_no_probe_without_an_avoid_policy():
    navigator = navigator_needing(JAMES)
    ignore = NavigationGoal(TARGET, constraints=GoalConstraints(trainer_mode=TrainerMode.IGNORE))
    assert _observed_exit_goal(world(), navigator, TARGET, {}, ignore) is None
    assert context.campaign_scripted_route is None
    assert all(not call.args[1].constraints.allow_trainer_ids for call in navigator.plan.call_args_list)


def test_a_route_found_later_clears_the_claim():
    _observed_exit_goal(world(), navigator_needing(JAMES), TARGET, {}, POLICY)
    assert context.campaign_scripted_route is not None
    assert _observed_exit_goal(world(), navigator_needing(), TARGET, {}, POLICY) is not None
    assert context.campaign_scripted_route is None


def test_the_probe_is_throttled_while_the_world_keeps_changing():
    navigator = navigator_needing(JAMES)
    progress = {}
    _observed_exit_goal(world(), navigator, TARGET, progress, POLICY)
    calls = navigator.plan.call_count
    changed = world()
    changed.dynamic_blocked_coordinates = frozenset({(3, 3)})
    _observed_exit_goal(changed, navigator, TARGET, progress, POLICY)
    assert navigator.plan.call_count == calls + 1  # the ordinary candidate search reran; no new probes


def test_an_exhausted_budget_proves_nothing():
    with patch.object(emerald_capabilities, "TRAVEL_EVIDENCE_BUDGET_SECONDS", -1.0):
        _observed_exit_goal(world(), navigator_needing(JAMES), TARGET, {}, POLICY)
    assert context.campaign_scripted_route is None


def test_travel_evidence_reaches_any_objective_but_scripted_evidence_only_a_battle_objective():
    from modules.modes.campaign import _scripted_route_evidence_risks
    from modules.nuzlocke.scripted_route_evidence import ScriptedRouteEvidence

    overworld = SimpleNamespace(map_id=WOODS)
    plain = SimpleNamespace(resource_policy=SimpleNamespace(mandatory_battle=False))
    context.campaign_scripted_route = ScriptedRouteEvidence(WOODS, "g", (JAMES,), (JAMES,), travel=True)
    assert [risk.trainer_id for risk in _scripted_route_evidence_risks(overworld, plain)] == [JAMES]
    context.campaign_scripted_route = ScriptedRouteEvidence(WOODS, "g", (JAMES,), (JAMES,))
    assert _scripted_route_evidence_risks(overworld, plain) == ()
