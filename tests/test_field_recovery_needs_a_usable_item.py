"""Round 19 (FireRed Mt. Moon B2F): the bag held only Antidotes while two members were paralysed and one was at 17/39. The planner chose a field-item stop because the
bag held *a* healing item; the executor found nothing it could use and raised 'planned field recovery item is no longer available' until the run stopped.
"""

from types import SimpleNamespace

from modules.goals import Goal
from modules.navigation import RouteAnalysis
from modules.nuzlocke.campaign_objectives import CampaignObjective
from modules.nuzlocke.campaign_planner import _field_recovery_item_usable, build_campaign_plan
from modules.nuzlocke.readiness_diagnostics import ReadinessDecision, ReadinessReason
from modules.nuzlocke.resource_policy import (
    HealingResource,
    PartyResource,
    ResourceSnapshot,
    select_field_recovery_item,
)

PARENT = CampaignObjective("prepare_misty", "prepare", (), SimpleNamespace())
ANTIDOTE = HealingResource("Antidote", 4, 0)
POTION = HealingResource("Potion", 3, 20)


def party():
    return (
        PartyResource(current_hp=17, max_hp=39, status="paralysed"),
        PartyResource(current_hp=34, max_hp=34, status="none"),
        PartyResource(current_hp=48, max_hp=49, status="paralysed"),
    )


def plan(resources):
    readiness = SimpleNamespace(
        readiness_decision=ReadinessDecision.RECOVER,
        readiness_reason=ReadinessReason.CRITICAL_PARTY_HP,
        route_analysis=RouteAnalysis(Goal(), None, None, ()),
        recovery=SimpleNamespace(
            center_available=False,
            safe_to_reach_center=False,
            route=None,
            calculation_pending=False,
            calculation_timed_out=False,
            candidate_diagnostics=(),
        ),
        resource_snapshot=resources,
        current_map=(1, 3),
        current_coordinates=(24, 20),
    )
    return build_campaign_plan(PARENT, readiness)


def test_an_antidote_does_not_cure_paralysis_or_heal_so_it_is_not_a_field_recovery():
    resources = ResourceSnapshot(party=party(), bag_healing_items=(ANTIDOTE,))
    assert select_field_recovery_item(resources) is None
    assert not _field_recovery_item_usable(resources)


def test_the_planner_does_not_choose_a_field_item_stop_the_executor_cannot_use():
    stop = plan(ResourceSnapshot(party=party(), bag_healing_items=(ANTIDOTE,))).recovery_stop
    assert stop is None or stop.execution_kind != "field_item"


def test_a_potion_still_makes_a_field_item_stop():
    resources = ResourceSnapshot(party=party(), bag_healing_items=(ANTIDOTE, POTION))
    assert select_field_recovery_item(resources).name == "Potion"
    stop = plan(resources).recovery_stop
    assert stop is not None and stop.execution_kind == "field_item"
