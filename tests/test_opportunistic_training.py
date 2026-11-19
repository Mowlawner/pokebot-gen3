"""Incidental wild encounters are training material while the bench is under its reserve floor."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.modes import campaign as campaign_mode
from modules.nuzlocke.resource_policy import (
    DuplicateEncounterPolicy,
    WildBattleIntent,
    WildBattlePolicyInput,
    choose_wild_battle_intent,
)
from modules.nuzlocke.training_reserve import members_below_floor


def test_members_below_the_floor_are_found_weakest_first():
    # carry 10, area top 5, gap 5 -> floor 5; the Lv2 and Lv4 members sit below it.
    assert members_below_floor([10, 2, 4, 6], 5, None) == (2, 4)
    assert members_below_floor([10, 8, 7], 5, None) == ()
    assert members_below_floor([], 5, None) == ()
    # never above the cap
    assert members_below_floor([10, 6], 9, 5) == ()


def test_incidental_encounter_trains_when_the_bench_is_under_its_floor():
    transit = WildBattlePolicyInput(transit_requested=True, opportunistic_training=True)
    assert choose_wild_battle_intent(transit) is WildBattleIntent.TRAIN
    # without the signal the encounter is still transit, as before
    assert (
        choose_wild_battle_intent(WildBattlePolicyInput(transit_requested=True)) is WildBattleIntent.TRANSIT
    )
    assert choose_wild_battle_intent(WildBattlePolicyInput()) is WildBattleIntent.AVOID


def test_capture_and_explicit_objective_intent_outrank_opportunistic_training():
    assert (
        choose_wild_battle_intent(WildBattlePolicyInput(legal_capture_target=True, opportunistic_training=True))
        is WildBattleIntent.CAPTURE
    )
    assert (
        choose_wild_battle_intent(
            WildBattlePolicyInput(policy_intent=WildBattleIntent.AVOID, opportunistic_training=True)
        )
        is WildBattleIntent.AVOID
    )


def test_duplicate_encounters_train_unless_the_policy_says_defeat():
    duplicate = dict(duplicate_encounter=True, opportunistic_training=True)
    assert choose_wild_battle_intent(WildBattlePolicyInput(**duplicate)) is WildBattleIntent.TRAIN
    assert (
        choose_wild_battle_intent(
            WildBattlePolicyInput(duplicate_policy=DuplicateEncounterPolicy.DEFEAT, **duplicate)
        )
        is WildBattleIntent.DEFEAT
    )


def _member(level, hp=20, total=20, status="Healthy"):
    return SimpleNamespace(
        level=level,
        current_hp=hp,
        total_hp=total,
        status_condition=SimpleNamespace(name=status),
        is_egg=False,
    )


def _wanted(party, area_top=5, cap=None):
    with (
        patch.object(campaign_mode, "get_party", return_value=party),
        patch("modules.battle_strategies.nuzlocke_level_balancing._field_encounter_level_ceiling", return_value=area_top),
        patch("modules.battle_strategies.nuzlocke_level_balancing._active_level_cap", return_value=cap),
        patch("modules.battle_strategies.nuzlocke_level_balancing._is_eligible_pokemon", return_value=True),
    ):
        return campaign_mode._opportunistic_training_wanted()


def test_wanted_only_for_a_healthy_party_with_a_member_under_the_floor():
    assert _wanted([_member(10), _member(2)])
    # nobody under the floor
    assert not _wanted([_member(10), _member(8)])
    # a hurt member: recover first, do not fight for experience
    assert not _wanted([_member(10), _member(2, hp=10)])
    # a statused member
    assert not _wanted([_member(10), _member(2, status="Poison")])
    # a lone member has no bench to train
    assert not _wanted([_member(10)])
