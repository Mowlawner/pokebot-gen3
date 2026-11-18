"""A training fight the planner abandons mid-fight is evidence the lead needs healing (supervised run 6)."""

from types import SimpleNamespace

import pytest

from modules.battle_state import BattleOutcome
from modules.modes.campaign import _training_declined_needs_recovery
from modules.nuzlocke.resource_policy import WildBattleIntent

TRAIN = WildBattleIntent.TRAIN.value


def mon(hp, total=21, egg=False):
    return SimpleNamespace(current_hp=hp, total_hp=total, is_egg=egg)


def test_a_hurt_lead_that_fled_from_a_training_fight_should_recover():
    assert _training_declined_needs_recovery(BattleOutcome.RanAway, TRAIN, True, [mon(11), mon(15, 15)]) is True


def test_a_lead_that_fled_at_full_hp_was_refused_at_its_best_so_healing_cannot_help():
    assert _training_declined_needs_recovery(BattleOutcome.RanAway, TRAIN, True, [mon(21), mon(15, 15)]) is False


@pytest.mark.parametrize(
    "outcome, intent, wild",
    [
        (BattleOutcome.Won, TRAIN, True),  # a win is not a refusal
        (BattleOutcome.RanAway, WildBattleIntent.AVOID.value, True),  # fleeing was the plan
        (BattleOutcome.RanAway, WildBattleIntent.TRANSIT.value, True),
        (BattleOutcome.RanAway, TRAIN, False),  # not a wild battle
        (BattleOutcome.RanAway, None, True),
    ],
)
def test_only_an_escape_from_a_training_intent_wild_fight_counts(outcome, intent, wild):
    assert _training_declined_needs_recovery(outcome, intent, wild, [mon(5)]) is False


def test_the_lead_is_the_first_living_member():
    party = [mon(0), mon(7), mon(21)]  # the fainted slot is skipped; the next living member is the lead
    assert _training_declined_needs_recovery(BattleOutcome.RanAway, TRAIN, True, party) is True
    assert _training_declined_needs_recovery(BattleOutcome.RanAway, TRAIN, True, [mon(0), mon(21), mon(3)]) is False


def test_an_empty_or_fainted_party_never_requests_recovery():
    assert _training_declined_needs_recovery(BattleOutcome.RanAway, TRAIN, True, []) is False
    assert _training_declined_needs_recovery(BattleOutcome.RanAway, TRAIN, True, [mon(0)]) is False
    assert _training_declined_needs_recovery(BattleOutcome.RanAway, TRAIN, True, [mon(10, egg=True)]) is False
