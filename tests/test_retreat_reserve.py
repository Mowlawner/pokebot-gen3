"""Retreat reserve: optional work far from a healing source stops while a safe walk back still exists.

Round 19 (FireRed, Mt. Moon B2F, prepare_misty): the lead trainee was at 17/39 and paralysed, a second member was paralysed, and the bag held only
Antidotes (no paralysis cure, no HP item). Nothing in the bag could fix the party, and the Center was ~170 steps away.
"""

from dataclasses import replace
from types import SimpleNamespace

from modules.nuzlocke.readiness_diagnostics import (
    Availability,
    CampaignReadinessPolicy,
    ReadinessDecision,
    ReadinessReason,
    build_progression_readiness_diagnostic,
)
from modules.nuzlocke.resource_policy import (
    HealingResource,
    PartyResource,
    ResourceSnapshot,
    RouteRecovery,
    retreat_reserve_shortfall,
)

ANTIDOTE = HealingResource("Antidote", 4, 0)
POTION = HealingResource("Potion", 3, 20)
PARALYZE_HEAL = HealingResource("Paralyze Heal", 2, 0)


def snapshot(members, items=()):
    return ResourceSnapshot(
        party=tuple(PartyResource(hp, mx, status) for hp, mx, status in members), bag_healing_items=tuple(items)
    )


R19_PARTY = [
    (17, 39, "paralysed"),
    (34, 34, "none"),
    (48, 49, "paralysed"),
    (29, 42, "none"),
    (39, 39, "none"),
    (38, 38, "none"),
]


def test_the_reserve_holds_while_two_members_are_fit():
    assert retreat_reserve_shortfall(snapshot(R19_PARTY)) is None


def test_the_reserve_breaks_when_fewer_than_two_are_fit_and_the_bag_cannot_fix_the_rest():
    party = [(17, 39, "paralysed"), (34, 34, "none"), (20, 49, "paralysed")]
    shortfall = retreat_reserve_shortfall(snapshot(party, [ANTIDOTE]))
    assert shortfall is not None and "1 of 3 members fit" in shortfall


def test_a_matching_cure_and_an_hp_item_keep_the_reserve():
    party = [(17, 39, "paralysed"), (34, 34, "none"), (20, 49, "none")]
    assert (
        retreat_reserve_shortfall(snapshot(party, [ANTIDOTE])) is not None
    )  # a Potion is missing for the HP, an Antidote cures nothing here
    assert retreat_reserve_shortfall(snapshot(party, [PARALYZE_HEAL, POTION])) is None


def test_one_potion_does_not_stand_in_for_another_members_status():
    party = [(10, 40, "none"), (34, 34, "none"), (40, 40, "paralysed")]
    assert retreat_reserve_shortfall(snapshot(party, [POTION])) is not None
    assert retreat_reserve_shortfall(snapshot(party, [POTION, PARALYZE_HEAL])) is None


def test_a_party_of_one_is_judged_against_itself():
    assert retreat_reserve_shortfall(snapshot([(30, 30, "none")])) is None
    assert retreat_reserve_shortfall(snapshot([(10, 30, "none")])) is not None


def _diagnostic(resources, *, objective_id, distance, route=object(), safe=True):
    snap = SimpleNamespace(
        party=tuple(
            SimpleNamespace(
                party_index=i, species="M", current_hp=m.current_hp, max_hp=m.max_hp, fainted=False, status="none"
            )
            for i, m in enumerate(resources.party)
        ),
        party_available=True,
        player_available=True,
        player=SimpleNamespace(map_group=1, map_number=3, coordinates=(24, 20)),
        game_state=SimpleNamespace(name="OVERWORLD"),
    )
    recovery = RouteRecovery(center_available=True, distance_to_center=distance, safe_to_reach_center=safe, route=route)
    diagnostic = build_progression_readiness_diagnostic(
        snap,
        overworld=SimpleNamespace(map_id=(1, 3), player_coordinates=(24, 20), objects=()),
        overworld_availability=Availability.KNOWN,
        recovery=recovery,
        recovery_availability=Availability.KNOWN,
        route_difficulty=0.0,
    )
    return replace(diagnostic, objective_id=objective_id, resource_snapshot=resources)


# Everyone above the 0.5 critical floor of a prepare objective, so only the reserve can speak: one member at 0.55 and paralysed, one at 0.58, a third fine.
RESERVE_PARTY = [(22, 40, "paralysed"), (29, 50, "none"), (40, 40, "none")]


def test_optional_work_far_from_a_center_retreats_when_the_reserve_breaks():
    result = CampaignReadinessPolicy().evaluate(
        _diagnostic(snapshot(RESERVE_PARTY, [ANTIDOTE]), objective_id="prepare_misty", distance=169)
    )
    assert (result.decision, result.reason) == (ReadinessDecision.RECOVER, ReadinessReason.RETREAT_RESERVE)


def test_a_cure_in_the_bag_keeps_the_work_going():
    result = CampaignReadinessPolicy().evaluate(
        _diagnostic(snapshot(RESERVE_PARTY, [PARALYZE_HEAL, POTION]), objective_id="prepare_misty", distance=169)
    )
    assert result.reason is not ReadinessReason.RETREAT_RESERVE


def test_required_progression_and_near_centers_and_missing_routes_are_not_held_back():
    resources = snapshot(RESERVE_PARTY, [ANTIDOTE])
    policy = CampaignReadinessPolicy()
    assert (
        policy.evaluate(_diagnostic(resources, objective_id="reach_cerulean", distance=169)).reason
        is not ReadinessReason.RETREAT_RESERVE
    )
    assert (
        policy.evaluate(_diagnostic(resources, objective_id="prepare_misty", distance=20)).reason
        is not ReadinessReason.RETREAT_RESERVE
    )
    assert (
        policy.evaluate(_diagnostic(resources, objective_id="prepare_misty", distance=169, route=None)).reason
        is not ReadinessReason.RETREAT_RESERVE
    )
    assert (
        policy.evaluate(_diagnostic(resources, objective_id="prepare_misty", distance=169, safe=False)).reason
        is not ReadinessReason.RETREAT_RESERVE
    )
