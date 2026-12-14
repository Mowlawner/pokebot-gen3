"""The rollout core as the bot uses it: live trainer facts reach the foe model, and the AI's second Potion waits for a shorter foe party."""

import random
from types import SimpleNamespace

from modules.battle_rollout import Foe, Plan, Rollout, Scenario, SimMon, SimMove, scenario_from_context


def hitter(name, damage, **kwargs):
    return SimMove(name, damage, damage, 1.0, True, "HIT", crit_chance=0.0, **kwargs)


def potion_duel(party_remaining, seed):
    attacker = SimMon("A", 5000, 5000, 20, (hitter("Smash", 25),), {"Poke": (1, 1)})
    foe = Foe("F", 40, 40, 10, (SimMove("Poke", 1, 1, 1.0, True, "HIT", crit_chance=0.0),))
    scenario = Scenario(
        (attacker,), foe, "A", foe_potions=2, foe_items_total=2, foe_party_remaining=party_remaining, foe_policy="worst"
    )
    rollout = Rollout(scenario, Plan("A", None, 0, "Smash"), random.Random(seed))
    rollout.run()
    return 2 - rollout.foe_potions


def test_the_second_potion_cannot_be_used_while_three_foe_pokemon_remain():
    # item slot 1 needs validMons <= itemsNo - 1 + 1 = 2; slot 0 is always usable (pret ShouldUseItem)
    assert max(potion_duel(3, seed) for seed in range(40)) == 1
    assert max(potion_duel(2, seed) for seed in range(40)) == 2
    assert max(potion_duel(1, seed) for seed in range(40)) == 2


def fake_context(**extra):
    move = lambda name, low, high, **kw: SimpleNamespace(
        name=name,
        damage_min=low,
        damage_max=high,
        accuracy=1.0,
        priority=0,
        effect="HIT",
        damage_stat="attack",
        secondary_chance=0.0,
        critical_damage_max=high * 2,
        critical_hit_chance=0.0625,
        pp=10,
        **kw
    )
    base = dict(
        active_name="Wingull",
        active_hp=40,
        active_max_hp=40,
        active_speed=30,
        active_stat_stages=(),
        active_party_index=0,
        switches=(),
        items=(),
        moves=(
            move("Smash", 20, 20, index=0, mechanics_supported=True, stat_target=None, stat_delta=0, turns_required=1),
        ),
        opponent_name="Nosepass",
        opponent_hp=37,
        opponent_max_hp=37,
        opponent_speed=10,
        opponent_stat_stages=(),
        opponent_moves=(move("Tackle", 9, 11),),
        switch_blocked=False,
        is_wild=False,
        is_trainer=True,
    )
    base.update(extra)
    return SimpleNamespace(**base)


def test_live_trainer_facts_become_the_foes_items_and_a_trainer_runs_the_ai():
    context = fake_context(
        opponent_potions=2,
        opponent_items_total=2,
        opponent_potion_heal=20,
        opponent_berry_heal=10,
        opponent_party_remaining=1,
    )
    scenario = scenario_from_context(context)
    assert (
        scenario.foe_potions,
        scenario.foe_items_total,
        scenario.foe_potion_heal,
        scenario.foe_berry,
        scenario.foe_party_remaining,
    ) == (2, 2, 20, 10, 1)
    assert scenario.foe_policy == "ai"


def test_a_wild_foe_is_modelled_as_picking_a_random_move_and_has_no_items():
    scenario = scenario_from_context(fake_context(is_wild=True, is_trainer=False))
    assert scenario.foe_policy == "random" and scenario.foe_potions == 0 and scenario.foe_berry == 0


def test_a_context_from_before_these_fields_still_loads():
    scenario = scenario_from_context(fake_context())
    assert scenario.foe_potions == 0 and scenario.foe_party_remaining == 1
