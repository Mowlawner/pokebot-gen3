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


# --- supervised run 8: the aligned exit is cut by a trainer while another exit (the south door) still plans -------

from modules.overworld import WarpObservation  # noqa: E402

NORTH = WarpObservation((WOODS, (14, 5)), (ROUTE_104, (11, 12)), required_facing=Direction.North)
SOUTH = WarpObservation((WOODS, (17, 38)), (ROUTE_104, (11, 38)), required_facing=Direction.South)


def two_exit_world():
    result = world()
    result.transitions = (NORTH, SOUTH)
    return result


def two_exit_navigator(*needed):
    base = navigator_needing(*needed)
    real_plan = base.plan.side_effect

    def plan(start, goal, algorithm):
        warp = getattr(goal.target, "warp", None)
        if warp is NORTH:
            return real_plan(start, goal, algorithm)  # needs the allowance
        return SimpleNamespace(
            actions=(
                SimpleNamespace(
                    action_type=SimpleNamespace(name="WARP"), source=SOUTH.entry, destination=SOUTH.destination
                ),
            ),
            metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=2, movement_actions=2),
        )

    base.plan.side_effect = plan
    return base


@pytest.fixture
def aligned_north():
    edge = SimpleNamespace(
        source_map=WOODS, destination_map=ROUTE_104, source_coordinates=((14, 5),), kind="warp", estimated_cost=1
    )
    graph = SimpleNamespace(
        route=lambda *_, **__: SimpleNamespace(edges=(edge,), maps=(WOODS, ROUTE_104), estimated_cost=1)
    )
    with patch("modules.world_navigation.get_world_map_graph", return_value=graph):
        yield


def test_a_cut_aligned_exit_is_probed_even_though_another_exit_still_plans(aligned_north):
    selected = _observed_exit_goal(two_exit_world(), two_exit_navigator(JAMES), TARGET, {}, POLICY)
    assert selected is None  # the south door is not progress while a proven cut stands
    evidence = context.campaign_scripted_route
    assert evidence.travel and evidence.forced_trainer_ids == (JAMES,)


def test_without_a_proven_cut_the_other_exit_is_still_taken(aligned_north):
    selected = _observed_exit_goal(two_exit_world(), two_exit_navigator("nobody"), TARGET, {}, POLICY)
    assert selected is not None and selected.warp is SOUTH
    assert context.campaign_scripted_route is None


def test_a_reachable_aligned_exit_claims_nothing(aligned_north):
    selected = _observed_exit_goal(two_exit_world(), two_exit_navigator(), TARGET, {}, POLICY)
    assert selected is not None and selected.warp is NORTH
    assert context.campaign_scripted_route is None


def test_nothing_is_logged_when_there_was_no_hazard_trainer_to_probe(monkeypatch):
    printed = []
    monkeypatch.setattr(emerald_capabilities, "print_always", lambda producer: printed.append(producer()))
    navigator = Mock()
    navigator.world = SimpleNamespace(triggers=())
    navigator.plan.side_effect = NavigationError("No legal route")
    assert _observed_exit_goal(world(), navigator, TARGET, {}, POLICY) is None
    assert printed == [] and context.campaign_scripted_route is None


def test_a_probe_that_found_trainers_is_still_logged(monkeypatch):
    printed = []
    monkeypatch.setattr(emerald_capabilities, "print_always", lambda producer: printed.append(producer()))
    _observed_exit_goal(world(), navigator_needing("nobody"), TARGET, {}, POLICY)  # James was probed and is not the cut
    assert len(printed) == 1 and "CAMPAIGN_TRAVEL_ROUTE_EVIDENCE" in printed[0] and "forced=()" in printed[0]
