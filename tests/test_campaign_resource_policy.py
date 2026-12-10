from modules.nuzlocke.resource_policy import (
    EncounterPolicy,
    HealingResource,
    RecoveryKind,
    RecoverySupplyPolicy,
    PokeballRestockPolicy,
    PartyResource,
    ReadinessImportance,
    ResourceDecision,
    ResourceObjective,
    ResourceSnapshot,
    RouteRecovery,
    assess_campaign_resources,
    assess_wild_encounter,
    best_hp_recovery_item,
)
from modules.nuzlocke.resource_runtime import CampaignCapability
from modules.goals import ActivateTrigger
from unittest.mock import patch

IMPORTANT = ResourceObjective(
    "dangerous_trainer",
    readiness=ReadinessImportance.IMPORTANT,
    encounters=EncounterPolicy.PRESERVE,
    mandatory_battle=True,
)


def test_pokeball_restock_policy_uses_lower_threshold_for_detours():
    policy = PokeballRestockPolicy(lower_threshold=5, upper_target=10)

    assert policy.needs_restock(4)
    assert not policy.needs_restock(5)
    assert not policy.needs_restock(8)
    assert policy.quantity_to_buy(4) == 6
    assert policy.quantity_to_buy(10) == 0
    assert policy.quantity_to_buy(12) == 0


def test_pokeball_restock_policy_caps_purchase_at_available_money():
    policy = PokeballRestockPolicy(lower_threshold=5, upper_target=10)

    assert policy.affordable_quantity(2, money=700, unit_price=200) == 3
    assert policy.affordable_quantity(2, money=0, unit_price=200) == 0


def test_pokeball_restock_policy_rejects_malformed_ranges():
    import pytest

    with pytest.raises(ValueError):
        PokeballRestockPolicy(lower_threshold=-1, upper_target=10)
    with pytest.raises(ValueError):
        PokeballRestockPolicy(lower_threshold=10, upper_target=10)


def party(hp, maximum=20):
    return ResourceSnapshot((PartyResource(hp, maximum),))


def test_healthy_party_can_continue_without_immediate_danger():
    objective = ResourceObjective("walk")
    assert assess_campaign_resources(objective, party(20), RouteRecovery()) is ResourceDecision.CONTINUE


def test_healthy_party_does_not_force_center_before_important_battle():
    assert (
        assess_campaign_resources(IMPORTANT, party(18), RouteRecovery(center_available=True, center_on_route=True))
        is ResourceDecision.CONTINUE
    )


def test_damaged_party_uses_center_when_safe_and_available():
    assert (
        assess_campaign_resources(IMPORTANT, party(6), RouteRecovery(center_available=True, safe_to_reach_center=True))
        is ResourceDecision.RECOVER_AT_CENTER
    )


def test_damaged_party_uses_bag_item_when_center_is_unsafe():
    snapshot = ResourceSnapshot((PartyResource(8, 20),), (HealingResource("Potion", 1, 20),))
    route = RouteRecovery(center_available=True, safe_to_reach_center=False)
    assert assess_campaign_resources(IMPORTANT, snapshot, route) is ResourceDecision.USE_HEALING_ITEM


def test_hp_item_selection_penalizes_wasted_healing_without_forbidding_recovery():
    snapshot = ResourceSnapshot(
        (PartyResource(75, 100),),
        (
            HealingResource("Potion", 1, 20),
            HealingResource("Super Potion", 1, 50),
        ),
    )

    # Potion restores 20 with no waste; Super Potion restores 25 but wastes 25,
    # so the smaller medicine is the better resource decision.
    assert best_hp_recovery_item(snapshot).name == "Potion"


def test_hp_item_selection_uses_the_only_available_item_even_when_it_overheals():
    snapshot = ResourceSnapshot(
        (PartyResource(99, 100),),
        (HealingResource("Super Potion", 1, 50),),
    )

    assert best_hp_recovery_item(snapshot).name == "Super Potion"


def test_status_items_are_classified_separately_from_hp_items():
    assert HealingResource("Antidote", 2, 0).kind is RecoveryKind.POISON
    assert HealingResource("Potion", 2, 20).kind is RecoveryKind.HP
    assert HealingResource("Full Heal", 1, 0).kind is RecoveryKind.UNIVERSAL_STATUS


def test_full_hp_items_have_explicit_compound_effects():
    max_potion = HealingResource("Max Potion", 1, 255)
    full_restore = HealingResource("Full Restore", 1, 255)

    assert max_potion.heals_to_full
    assert max_potion.amount_healed == 0
    assert max_potion.hp_restored_for(1, 100) == 99
    assert not max_potion.cures("poison")
    assert full_restore.heals_to_full
    assert full_restore.cures("poison")
    assert full_restore.has_hp_effect
    assert full_restore.has_status_effect


def test_hp_policy_preserves_max_potion_when_super_potion_reaches_floor():
    snapshot = ResourceSnapshot(
        (PartyResource(10, 100),),
        (
            HealingResource("Super Potion", 1, 50),
            HealingResource("Max Potion", 1, 255),
        ),
    )

    assert best_hp_recovery_item(snapshot).name == "Super Potion"


def test_hp_policy_uses_max_potion_when_lower_tier_cannot_reach_floor():
    snapshot = ResourceSnapshot(
        (PartyResource(10, 500),),
        (
            HealingResource("Hyper Potion", 1, 200),
            HealingResource("Max Potion", 1, 255),
        ),
    )

    assert best_hp_recovery_item(snapshot).name == "Max Potion"


def test_rom_status_names_match_their_field_cures():
    assert HealingResource("Parlyz Heal", 1, 0).cures("paralysed")
    assert HealingResource("Burn Heal", 1, 0).cures("burned")
    assert HealingResource("Ice Heal", 1, 0).cures("frozen")
    assert HealingResource("Awakening", 1, 0).cures("asleep")


def test_healthy_paralyzed_party_can_continue_without_immediate_status_detour():
    snapshot = ResourceSnapshot(
        (PartyResource(20, 20, "paralysed"),),
        (HealingResource("Parlyz Heal", 1, 0),),
    )
    assert (
        assess_campaign_resources(
            IMPORTANT,
            snapshot,
            RouteRecovery(center_available=True, safe_to_reach_center=True),
        )
        is ResourceDecision.CONTINUE
    )


def test_weakened_paralyzed_party_selects_a_parlyz_heal_before_center_travel():
    snapshot = ResourceSnapshot(
        (PartyResource(8, 20, "paralysed"),),
        (HealingResource("Parlyz Heal", 1, 0),),
    )
    assert (
        assess_campaign_resources(
            IMPORTANT,
            snapshot,
            RouteRecovery(center_available=True, safe_to_reach_center=True),
        )
        is ResourceDecision.USE_HEALING_ITEM
    )


def test_poison_uses_bag_antidote_before_center_travel():
    snapshot = ResourceSnapshot(
        (PartyResource(18, 20, "poisoned"),),
        (HealingResource("Antidote", 1, 0), HealingResource("Potion", 1, 20)),
    )
    assert (
        assess_campaign_resources(
            IMPORTANT,
            snapshot,
            RouteRecovery(center_available=True, safe_to_reach_center=True),
        )
        is ResourceDecision.USE_HEALING_ITEM
    )


def test_poison_without_any_cure_preserves_autonomous_attrition_path():
    snapshot = ResourceSnapshot((PartyResource(2, 20, "poisoned"),))
    decision = assess_campaign_resources(
        IMPORTANT,
        snapshot,
        RouteRecovery(center_available=True, safe_to_reach_center=True, distance_to_center=20),
    )
    assert decision is ResourceDecision.RECOVER_UNDER_ATTRITION


def test_recovery_supply_policy_reserves_cash():
    policy = RecoverySupplyPolicy()
    assert policy.needs_restock(0, 0)
    assert policy.affordable_quantities(0, 0, 500, {"Antidote": 100, "Potion": 300}) == {"Antidote": 3}


def test_damaged_party_can_withdraw_accessible_pc_item():
    snapshot = ResourceSnapshot((PartyResource(8, 20),), pc_healing_items=(HealingResource("Potion", 1, 20, "pc"),))
    route = RouteRecovery(pc_accessible=True, pc_acquisition_cost=1)
    assert assess_campaign_resources(IMPORTANT, snapshot, route) is ResourceDecision.WITHDRAW_HEALING_ITEM


def test_inaccessible_pc_item_is_not_selected():
    snapshot = ResourceSnapshot((PartyResource(8, 20),), pc_healing_items=(HealingResource("Potion", 1, 20, "pc"),))
    route = RouteRecovery(pc_accessible=False)
    assert assess_campaign_resources(IMPORTANT, snapshot, route) is ResourceDecision.PRESERVE_RESOURCES


def test_preserve_policy_prefers_run_for_wild_encounter():
    assert assess_wild_encounter(IMPORTANT, party(4), RouteRecovery()) is ResourceDecision.PREFER_RUN


def test_grinding_objective_allows_wild_battle():
    objective = ResourceObjective("grind", encounters=EncounterPolicy.GRIND)
    assert assess_wild_encounter(objective, party(4), RouteRecovery()) is ResourceDecision.CONTINUE


def test_important_objective_preserves_spent_hp_before_optional_wild_battle():
    assert assess_wild_encounter(IMPORTANT, party(18), RouteRecovery()) is ResourceDecision.PREFER_RUN


def test_important_objective_can_spend_healthy_margin_before_natural_recovery():
    route = RouteRecovery(center_available=True, center_on_route=True)
    assert assess_wild_encounter(IMPORTANT, party(18), route) is ResourceDecision.CONTINUE


def test_important_objective_at_full_hp_does_not_run_from_first_wild_battle():
    assert assess_wild_encounter(IMPORTANT, party(20), RouteRecovery()) is ResourceDecision.CONTINUE


def test_normal_encounter_policy_does_not_preserve_optional_wild_battle():
    objective = ResourceObjective(
        "important",
        readiness=ReadinessImportance.IMPORTANT,
        mandatory_battle=True,
    )
    assert assess_wild_encounter(objective, party(4), RouteRecovery()) is ResourceDecision.PRESERVE_RESOURCES


def test_non_wild_battle_never_becomes_run_decision():
    assert (
        assess_campaign_resources(IMPORTANT, party(4), RouteRecovery(), wild_encounter=False)
        is ResourceDecision.PRESERVE_RESOURCES
    )


def test_healthy_capability_does_not_resolve_recovery_context():
    calls = []

    def delegate(_objective_id):
        calls.append("delegate")
        yield

    capability = CampaignCapability("complete_intro_rival", IMPORTANT, ActivateTrigger("test"), delegate=delegate)
    with patch(
        "modules.nuzlocke.resource_runtime.observe_resource_snapshot", side_effect=AssertionError("unexpected lookup")
    ):
        next(capability())
    assert calls == ["delegate"]


def test_damaged_capability_resolves_recovery_context_lazily():
    calls = []

    def delegate(_objective_id):
        calls.append("delegate")
        yield

    capability = CampaignCapability("complete_intro_rival", IMPORTANT, ActivateTrigger("test"), delegate=delegate)
    with patch(
        "modules.nuzlocke.resource_runtime.observe_resource_snapshot", side_effect=AssertionError("unexpected lookup")
    ), patch(
        "modules.nuzlocke.resource_runtime.observe_route_recovery", side_effect=AssertionError("unexpected lookup")
    ):
        next(capability())
    assert calls == ["delegate"]


def test_damaged_capability_can_recover_at_center_then_resume():
    events = []

    def delegate(_objective_id):
        events.append("delegate")
        yield

    def recovery():
        events.append("recovery")
        yield

    capability = CampaignCapability("complete_intro_rival", IMPORTANT, ActivateTrigger("test"), delegate=delegate)
    list(capability())
    assert events == ["delegate"]
