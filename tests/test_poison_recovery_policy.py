"""Poison: walk to the Center when the walk is survivable, cure from the bag when it is not (owner policy, 2026-11-19; run 12's Torchic)."""

from types import SimpleNamespace

import pytest

from modules.goals import Goal, ReachLocation
from modules.navigation import IntermediateRouteAnalysis, RouteAnalysis
from modules.nuzlocke.campaign_objectives import CampaignObjective
from modules.nuzlocke.campaign_planner import RecoveryUrgency, build_campaign_plan
from modules.nuzlocke.readiness_diagnostics import ReadinessDecision, ReadinessReason
from modules.nuzlocke.resource_policy import (
    HealingResource,
    PartyResource,
    ResourceSnapshot,
    poison_cure_item,
    poison_ticks_over,
    poison_walk_survivable,
)

PARENT = CampaignObjective("reach_goal", "reach goal", (), SimpleNamespace())


def snapshot(*members, items=()):
    return ResourceSnapshot(party=tuple(members), bag_healing_items=tuple(items))


def poisoned(hp, max_hp=29, status="poisoned"):
    return PartyResource(current_hp=hp, max_hp=max_hp, status=status)


ANTIDOTE = HealingResource("Antidote", 3, 0)


def plan_for(resources, steps):
    center = ReachLocation(("Petalburg", (5, 6)))
    metrics = (
        SimpleNamespace(movement_actions=steps, total_route_cost=steps if steps is not None else 99)
        if steps is not None
        else SimpleNamespace(total_route_cost=99)
    )
    route = SimpleNamespace(metrics=metrics)
    candidate = IntermediateRouteAnalysis(center, 99, 9, True, first_route=route)
    readiness = SimpleNamespace(
        readiness_decision=ReadinessDecision.RECOVER,
        readiness_reason=ReadinessReason.POISONED_PARTY,
        route_analysis=RouteAnalysis(Goal(), "normal-route", 40, (candidate,)),
        recovery=SimpleNamespace(center_available=True, safe_to_reach_center=True),
        resource_snapshot=resources,
        current_map=(24, 11),
        current_coordinates=(21, 35),
    )
    return build_campaign_plan(PARENT, readiness)


@pytest.mark.parametrize("status", ["poisoned", "badly poisoned"])
def test_a_long_walk_for_a_weak_poisoned_member_is_replaced_by_the_bag_cure(status):
    """Run 12: Torchic 13/29 poisoned, a long way from any Center, Antidotes in the bag."""

    stop = plan_for(snapshot(poisoned(13, status=status), items=(ANTIDOTE,)), steps=120).recovery_stop
    assert stop.execution_kind == "field_item" and stop.urgency is RecoveryUrgency.CRITICAL
    assert stop.destination == ((24, 11), (21, 35))  # cured where it stands


@pytest.mark.parametrize("status", ["poisoned", "badly poisoned"])
def test_a_survivable_walk_goes_to_the_center_and_keeps_the_consumable(status):
    stop = plan_for(snapshot(poisoned(29, status=status), items=(ANTIDOTE,)), steps=20).recovery_stop
    assert stop.execution_kind == "center_route"


def test_without_a_cure_the_center_route_stands_even_when_the_walk_is_risky():
    stop = plan_for(snapshot(poisoned(13)), steps=120).recovery_stop
    assert stop.execution_kind == "center_route"


def test_an_unmeasured_walk_is_not_trusted_when_a_cure_is_available():
    assert plan_for(snapshot(poisoned(29), items=(ANTIDOTE,)), steps=None).recovery_stop.execution_kind == "field_item"


def test_the_weakest_poisoned_member_decides():
    party = snapshot(poisoned(29), poisoned(9), items=(ANTIDOTE,))
    assert (
        plan_for(party, steps=20).recovery_stop.execution_kind == "field_item"
    )  # 9/29 cannot take a 20-step walk with margin


def test_the_survivability_arithmetic_has_a_margin():
    assert poison_ticks_over(40) == 11 and poison_ticks_over(0) == 2
    assert poison_walk_survivable(snapshot(poisoned(20)), 40) is True  # 20 - 11 = 9 >= max(4, ceil(25% of 29) = 8)
    assert poison_walk_survivable(snapshot(poisoned(20)), 48) is False  # 20 - 13 = 7 < 8
    assert poison_walk_survivable(snapshot(poisoned(20)), None) is False
    assert (
        poison_walk_survivable(snapshot(PartyResource(current_hp=5, max_hp=29, status="none")), 400) is True
    )  # nobody is poisoned


def test_antidote_cures_regular_and_toxic_poison_through_the_field_policy():
    for status in ("poisoned", "poison", "bad_poison", "badly poisoned"):
        assert poison_cure_item(snapshot(poisoned(20, status=status), items=(ANTIDOTE,))).name == "Antidote", status
    assert ANTIDOTE.cures("poisoned") and ANTIDOTE.cures("badly poisoned") and not ANTIDOTE.cures("burned")
    parlyz = HealingResource("Parlyz Heal", 2, 0)
    assert poison_cure_item(snapshot(poisoned(20), items=(parlyz,))) is None  # the wrong medicine
    full_heal = HealingResource("Full Heal", 1, 0)
    assert (
        poison_cure_item(snapshot(poisoned(20), items=(full_heal, ANTIDOTE))).name == "Antidote"
    )  # the cheaper cure first
    assert poison_cure_item(snapshot(poisoned(20), items=(full_heal,))).name == "Full Heal"


# -- the live path: no route-analysis candidates, only the recovery worker's verified route (run 21) ---------------------------


def observed_plan(resources, steps=None, distance=None):
    route = (
        SimpleNamespace(metrics=SimpleNamespace(movement_actions=steps, total_route_cost=steps))
        if steps is not None
        else SimpleNamespace(metrics=None)
    )
    readiness = SimpleNamespace(
        readiness_decision=ReadinessDecision.RECOVER,
        readiness_reason=ReadinessReason.POISONED_PARTY,
        route_analysis=RouteAnalysis(Goal(), None, None, ()),  # candidates=0, as in the live run
        recovery=SimpleNamespace(
            center_available=True,
            safe_to_reach_center=True,
            route=route,
            center_location=((0, 0), (20, 16)),
            distance_to_center=distance,
            route_origin=((24, 11), (21, 35)),
            calculation_pending=False,
            calculation_timed_out=False,
            candidate_diagnostics=(),
        ),
        resource_snapshot=resources,
        current_map=(24, 11),
        current_coordinates=(21, 35),
    )
    return build_campaign_plan(PARENT, readiness)


def test_run_21_a_poisoned_starter_with_antidotes_cures_instead_of_walking_to_the_center():
    # Torchic 12/27 poisoned, ~50 steps from the Petalburg Center, 4 Antidotes in the bag: it fainted on the walk.
    resources = snapshot(poisoned(12, 27), items=(ANTIDOTE,))
    stop = observed_plan(resources, steps=50).recovery_stop
    assert stop.execution_kind == "field_item" and stop.urgency is RecoveryUrgency.CRITICAL


def test_the_observed_route_still_stands_when_the_walk_is_survivable_or_nothing_cures():
    assert (
        observed_plan(snapshot(poisoned(27, 27), items=(ANTIDOTE,)), steps=12).recovery_stop.execution_kind
        == "center_route"
    )
    assert observed_plan(snapshot(poisoned(12, 27)), steps=50).recovery_stop.execution_kind == "center_route"


def test_the_walk_is_measured_from_the_recovery_distance_when_the_route_has_no_metrics():
    resources = snapshot(poisoned(12, 27), items=(ANTIDOTE,))
    assert observed_plan(resources, steps=None, distance=50).recovery_stop.execution_kind == "field_item"
    # An unmeasurable walk is not trusted when a cure exists.
    assert observed_plan(resources, steps=None, distance=None).recovery_stop.execution_kind == "field_item"


def test_the_poison_check_is_logged_on_the_live_path(capsys):
    from unittest.mock import patch

    printed = []
    with patch(
        "modules.console.print_always", lambda message: printed.append(message() if callable(message) else message)
    ):
        observed_plan(snapshot(poisoned(12, 27), items=(ANTIDOTE,)), steps=50)
    assert any("CAMPAIGN_POISON_CHECK" in line and "choice='bag_cure'" in line for line in printed)
