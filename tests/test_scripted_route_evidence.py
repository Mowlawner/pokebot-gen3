"""Live evidence that a bystander trainer cuts the only route to a scripted objective (supervised run 5, Petalburg Woods)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules import agent_control
from modules.context import context
from modules.goals import ActivateTrigger, EngageTrainer, GoalConstraints, NavigationGoal, TrainerMode
from modules.nuzlocke.scripted_route_evidence import (
    MAX_PROBED_TRAINERS,
    ScriptedRouteEvidence,
    find_forced_trainers,
    hazard_trainer_ids,
    trainer_route_risks,
)

WOODS = (24, 11)
LYLE, JAMES, GRUNT = "trainer:(24, 11):9", "trainer:(24, 11):10", "devon_goods_researcher"


def trigger(affordance, tiles=((1, 1),), *, trigger_id=None, kind="trainer"):
    return SimpleNamespace(
        affordance_id=affordance,
        trigger_id=trigger_id or affordance,
        hazard_kind=kind,
        hazard_locations=frozenset((WOODS, tile) for tile in tiles),
    )


def goal(allowed=(), target=None):
    return NavigationGoal(
        target or ActivateTrigger(GRUNT),
        constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID, allow_trainer_ids=frozenset(allowed)),
    )


WORLD = SimpleNamespace(triggers=(trigger(LYLE), trigger(JAMES), trigger(GRUNT, kind="trainer")))


def planner_needing(*needed):
    calls = []

    def plan(world, start, probe_goal, **_keywords):  # the real planner also takes caller= and cancel_check=
        calls.append(frozenset(probe_goal.constraints.allow_trainer_ids))
        if set(needed) <= set(probe_goal.constraints.allow_trainer_ids):
            return object()
        raise RuntimeError("No legal route")

    plan.calls = calls
    return plan


def test_the_hazard_list_excludes_the_goals_own_trigger_and_non_trainers():
    world = SimpleNamespace(triggers=(trigger(LYLE), trigger(GRUNT), trigger("sign", kind="sign"), trigger(JAMES, ())))
    assert hazard_trainer_ids(world, goal_trigger_ids=frozenset({GRUNT})) == (LYLE,)


def test_the_one_trainer_whose_allowance_restores_the_route_is_the_cut():
    forced, probed, jointly = find_forced_trainers(
        WORLD, ((24, 11), (21, 35)), goal(), planner_needing(LYLE), goal_trigger_ids=frozenset({GRUNT})
    )
    assert forced == (LYLE,) and probed == (LYLE, JAMES) and jointly is False


def test_trainers_that_only_open_a_route_together_are_reported_jointly():
    forced, _probed, jointly = find_forced_trainers(
        WORLD, ((24, 11), (21, 35)), goal(), planner_needing(LYLE, JAMES), goal_trigger_ids=frozenset({GRUNT})
    )
    assert set(forced) == {LYLE, JAMES} and jointly is True


def test_nothing_is_claimed_when_allowing_every_trainer_still_leaves_no_route():
    forced, probed, jointly = find_forced_trainers(
        WORLD, ((24, 11), (21, 35)), goal(), planner_needing("something_else"), goal_trigger_ids=frozenset({GRUNT})
    )
    assert forced == () and set(probed) == {LYLE, JAMES} and jointly is False


def test_trainers_already_allowed_are_not_probed_again():
    plan = planner_needing(JAMES)
    forced, probed, _ = find_forced_trainers(
        WORLD, ((24, 11), (1, 1)), goal(allowed=(LYLE,)), plan, goal_trigger_ids=frozenset({GRUNT})
    )
    assert probed == (JAMES,) and forced == (JAMES,)


def test_a_failing_probe_is_not_evidence_and_the_probe_count_is_bounded():
    many = SimpleNamespace(triggers=tuple(trigger(f"trainer:(24, 11):{n}") for n in range(20)))
    plan = planner_needing("never")
    forced, probed, _ = find_forced_trainers(many, ((24, 11), (1, 1)), goal(), plan)
    assert forced == () and len(probed) == MAX_PROBED_TRAINERS
    assert len(plan.calls) <= MAX_PROBED_TRAINERS + 1


def test_risks_are_unavoidable_known_and_only_apply_on_the_map_they_were_gathered_on():
    evidence = ScriptedRouteEvidence(WOODS, "goal", (LYLE,), (LYLE, JAMES))
    risks = trainer_route_risks(evidence, WOODS)
    assert [(r.trainer_id, r.avoidability.value, r.confidence) for r in risks] == [(LYLE, "unavoidable", "known")]
    assert trainer_route_risks(evidence, (0, 19)) == ()
    assert trainer_route_risks(None, WOODS) == ()


def test_a_cleared_trainer_is_never_promoted_again():
    evidence = ScriptedRouteEvidence(WOODS, "goal", (LYLE, JAMES), (LYLE, JAMES), jointly=True)
    assert [r.trainer_id for r in trainer_route_risks(evidence, WOODS, cleared=frozenset({LYLE}))] == [JAMES]


def test_the_existing_bystander_promotion_selects_the_proven_trainer():
    from modules.modes.campaign import _trainer_risk_selected_for_engagement
    from modules.navigation import RouteAnalysis
    from modules.nuzlocke.readiness_diagnostics import CampaignReadinessPolicy

    evidence = ScriptedRouteEvidence(WOODS, "goal", (LYLE,), (LYLE,))
    analysis = RouteAnalysis(goal(), None, None, (), trainer_route_risks(evidence, WOODS))
    assert _trainer_risk_selected_for_engagement(analysis, CampaignReadinessPolicy()) == LYLE
    assert (
        _trainer_risk_selected_for_engagement(
            analysis, CampaignReadinessPolicy(), exclude_trainer_ids=frozenset({LYLE})
        )
        is None
    )


# --- publishing and clearing, as the background navigation worker does it -------------------------------------


@pytest.fixture
def clean_context():
    context.campaign_scripted_route = None
    yield
    context.campaign_scripted_route = None


def test_a_failed_safe_search_to_a_scripted_trigger_publishes_the_cut(clean_context):
    with patch.object(agent_control, "plan_with_world_navigation", planner_needing(LYLE)), patch.object(
        agent_control, "print_always", lambda message: None
    ):
        agent_control._publish_scripted_route_evidence(WORLD, (WOODS, (21, 35)), goal(), None)
    evidence = context.campaign_scripted_route
    assert evidence.forced_trainer_ids == (LYLE,) and evidence.map_id == WOODS


def test_nothing_is_published_for_other_goals_or_when_forced_exposure_is_already_allowed(clean_context):
    plan = planner_needing(LYLE)
    forced_allowed = NavigationGoal(
        ActivateTrigger(GRUNT),
        constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID, allow_forced_trainer_exposure=True),
    )
    with patch.object(agent_control, "plan_with_world_navigation", plan), patch.object(
        agent_control, "print_always", lambda message: None
    ):
        agent_control._publish_scripted_route_evidence(WORLD, (WOODS, (21, 35)), goal(target=EngageTrainer(LYLE)), None)
        agent_control._publish_scripted_route_evidence(WORLD, (WOODS, (21, 35)), forced_allowed, None)
    assert context.campaign_scripted_route is None and plan.calls == []


def test_a_search_that_finds_no_cut_clears_any_stale_claim(clean_context):
    context.campaign_scripted_route = ScriptedRouteEvidence(WOODS, repr(ActivateTrigger(GRUNT)), (LYLE,), (LYLE,))
    with patch.object(agent_control, "plan_with_world_navigation", planner_needing("nobody")), patch.object(
        agent_control, "print_always", lambda message: None
    ):
        agent_control._route_probe_last.clear()
        agent_control._publish_scripted_route_evidence(WORLD, (WOODS, (21, 35)), goal(), None)
    assert context.campaign_scripted_route is None


def test_a_successful_route_to_the_same_goal_clears_the_evidence(clean_context):
    target = ActivateTrigger(GRUNT)
    context.campaign_scripted_route = ScriptedRouteEvidence(WOODS, repr(target), (LYLE,), (LYLE,))
    agent_control._clear_scripted_route_evidence((WOODS, (1, 1)), goal())
    assert context.campaign_scripted_route is None
    context.campaign_scripted_route = ScriptedRouteEvidence(WOODS, repr(target), (LYLE,), (LYLE,))
    agent_control._clear_scripted_route_evidence(((0, 19), (1, 1)), goal())  # a different map keeps it
    assert context.campaign_scripted_route is not None


def test_only_a_scripted_battle_objective_consumes_the_evidence(clean_context):
    from modules.modes.campaign import _scripted_route_evidence_risks
    from modules.nuzlocke.campaign_objectives import initial_emerald_campaign

    objectives = {item.objective_id: item for item in initial_emerald_campaign()}
    woods, other = objectives["complete_petalburg_woods"], objectives["receive_pokedex"]
    overworld = SimpleNamespace(map_id=WOODS)
    context.campaign_scripted_route = ScriptedRouteEvidence(WOODS, "goal", (LYLE,), (LYLE,))
    with patch("modules.nuzlocke.resource_runtime._cleared_trainer_ids", lambda: frozenset()):
        assert [r.trainer_id for r in _scripted_route_evidence_risks(overworld, woods)] == [LYLE]
        assert _scripted_route_evidence_risks(overworld, other) == ()
        assert _scripted_route_evidence_risks(SimpleNamespace(map_id=(0, 19)), woods) == ()
    with patch("modules.nuzlocke.resource_runtime._cleared_trainer_ids", lambda: frozenset({LYLE})):
        assert _scripted_route_evidence_risks(overworld, woods) == ()


def test_a_geometric_cut_costs_one_search_not_one_per_trainer():
    many = SimpleNamespace(triggers=tuple(trigger(f"trainer:(24, 11):{n}") for n in range(8)))
    plan = planner_needing("never")
    forced, probed, _ = find_forced_trainers(many, ((24, 11), (1, 1)), goal(), plan)
    assert forced == () and len(probed) == 8 and len(plan.calls) == 1


def test_a_joint_cut_is_reduced_to_the_trainers_the_route_needs():
    many = SimpleNamespace(triggers=tuple(trigger(f"trainer:(24, 11):{n}") for n in range(8)))
    needed = ("trainer:(24, 11):2", "trainer:(24, 11):5")
    forced, _probed, jointly = find_forced_trainers(many, ((24, 11), (1, 1)), goal(), planner_needing(*needed))
    assert set(forced) == set(needed) and jointly is True


class NavigationSearchCancelled(RuntimeError):
    pass


def test_a_cancelled_probe_is_inconclusive_not_no_trainer():
    from modules.nuzlocke.scripted_route_evidence import ProbeInconclusive

    def cancelled(world, start, probe_goal):
        raise NavigationSearchCancelled("superseded")

    with pytest.raises(ProbeInconclusive):
        find_forced_trainers(WORLD, (WOODS, (16, 38)), goal(), cancelled, goal_trigger_ids=frozenset({GRUNT}))


def test_a_cancelled_probe_leaves_the_standing_evidence_in_place():
    standing = ScriptedRouteEvidence(WOODS, repr(ActivateTrigger(GRUNT)), (LYLE,), (LYLE, JAMES))

    def cancelled(world, start, probe_goal, **_keywords):
        raise NavigationSearchCancelled("superseded")

    context.campaign_scripted_route = standing
    try:
        with patch.object(agent_control, "plan_with_world_navigation", cancelled):
            agent_control._publish_scripted_route_evidence(WORLD, (WOODS, (16, 38)), goal(), None)
        assert context.campaign_scripted_route is standing
    finally:
        context.campaign_scripted_route = None


def test_the_same_probe_is_not_repeated_inside_the_cooldown_and_runs_again_after_it():
    from modules import agent_control

    calls = []
    with patch.object(agent_control, "plan_with_world_navigation", side_effect=lambda *a, **k: calls.append(1) or None):
        agent_control._publish_scripted_route_evidence(WORLD, (WOODS, (21, 35)), goal(), None)
        first = len(calls)
        agent_control._publish_scripted_route_evidence(WORLD, (WOODS, (21, 36)), goal(), None)
        assert len(calls) == first  # a second failed search on the same map and goal asks nothing new
        agent_control._route_probe_last.clear()
        agent_control._publish_scripted_route_evidence(WORLD, (WOODS, (21, 36)), goal(), None)
        assert len(calls) > first
