"""The Brock plan where the trainee opens and hands over to a finisher, built from a real captured party (FireRed run 074817, Charmander start).

``test_boss_lead.py`` covers the lead rule with invented readiness. This loads the state the bot captured when it planned the fight, runs the real
readiness search against Brock's ROM roster, and follows one lead decision through the three readers (the decision, the plan's log, the field-lead
rule that picks who is actually put in front) to the opening-swap marker the battle consumes. Emulator tier.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.emulator

STATE = Path(__file__).parent / "states" / "firered" / "at_boss_plan_defeat_brock_hand_over_party.ss1"


@pytest.fixture(scope="module")
def brock():
    try:
        from tests.utility import _load_test_state

        _load_test_state(STATE)
        from modules.nuzlocke.resource_runtime import _boss_checkpoint
        from modules.pokemon_party import get_party
        from modules.trainer_readiness import assess_trainer_checkpoint, live_party_readiness_members
    except Exception as error:  # no ROM on this machine
        pytest.skip(f"emulator state unavailable: {error}")
    checkpoint = _boss_checkpoint("defeat_brock")
    assert checkpoint is not None and checkpoint.party, "Brock's checkpoint did not resolve from the ROM"
    party = get_party()
    readiness = assess_trainer_checkpoint(checkpoint, live_party_readiness_members(party))
    return checkpoint, party, readiness


def _lead_for(brock, trainee_slot):
    """Assign ``trainee_slot`` as the standing trainee and ask the three readers; returns (decision, plan, field lead, marker)."""

    from modules.battle_strategies import nuzlocke_level_balancing as strategy_module
    from modules.context import context
    from modules.nuzlocke.boss_plan import build_boss_plan
    from modules.nuzlocke.identity import PokemonIdentity

    checkpoint, party, readiness = brock
    context.campaign_training_assignment = SimpleNamespace(identity=PokemonIdentity.from_pokemon(party[trainee_slot]))
    context.campaign_mandatory_battle_objective = "defeat_brock"
    context.campaign_preparation_ceiling = None
    context.campaign_trainer_readiness = None
    context.campaign_boss_readiness = readiness
    context.campaign_trainer_checkpoint = checkpoint
    context.campaign_trainee_first_rotation = None
    strategy_module._boss_lead_memo.clear()
    decision = strategy_module.boss_lead_decision("defeat_brock", readiness, checkpoint)
    members = {index: (pokemon.species.name, int(pokemon.level)) for index, pokemon in enumerate(party)}
    plan = build_boss_plan("defeat_brock", readiness, checkpoint.party, members, decision)
    strategy = strategy_module.NuzlockeLevelBalancingBattleStrategy.__new__(
        strategy_module.NuzlockeLevelBalancingBattleStrategy
    )
    field_lead = strategy._mandatory_battle_lead_candidate(SimpleNamespace(objective_id="defeat_brock"))
    return decision, plan, field_lead, context.campaign_trainee_first_rotation


@pytest.mark.parametrize("trainee_slot", [0, 4])  # Pidgey already in front, and Rattata who must be moved to the front
def test_a_trainee_that_opens_and_hands_over_is_one_decision_from_the_plan_to_the_field_lead(brock, trainee_slot):
    decision, plan, field_lead, marker = _lead_for(brock, trainee_slot)
    assert decision is not None and decision.method == "trainee_hands_over", decision
    assert decision.trainee == trainee_slot and decision.lead == trainee_slot  # the trainee opens
    assert decision.finisher is not None and decision.finisher != trainee_slot  # someone else takes over
    assert plan is not None and plan.opener_hands_over
    assert plan.lead == field_lead == trainee_slot  # the executed lead is the planned one
    assert marker == (trainee_slot, decision.finisher, "defeat_brock")  # the battle's first action is the swap


def test_the_finisher_the_plan_hands_over_to_is_the_answer_it_names_for_the_first_foe(brock):
    decision, plan, _, _ = _lead_for(brock, 0)
    geodude = plan.answers[0]
    assert geodude.primary == decision.finisher, plan.describe()
