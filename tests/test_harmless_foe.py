from types import SimpleNamespace

from modules.nuzlocke.harmless_foe import foe_is_harmless, species_is_harmless
from modules.nuzlocke.resource_policy import WildBattleIntent, WildBattlePolicyInput, choose_wild_battle_intent


def move(base_power=0, effect="DEFENSE_UP"):
    return SimpleNamespace(base_power=base_power, effect=effect)


def species(*entries):
    return SimpleNamespace(
        learnset=SimpleNamespace(level_up=tuple(SimpleNamespace(level=level, move=m) for level, m in entries))
    )


def test_a_species_that_only_changes_stats_is_harmless_at_any_level():
    cocoon = species((7, move()))  # the data keeps one Harden entry, at 7, though the species has it from level 1
    assert species_is_harmless(cocoon, 5) and species_is_harmless(cocoon, 30)


def test_a_species_with_a_damaging_move_at_the_foe_level_is_not():
    magikarp = species((1, move(0, "SPLASH")), (15, move(35, "HIT")))
    assert species_is_harmless(magikarp, 14)
    assert not species_is_harmless(magikarp, 15)


def test_damage_over_time_and_status_infliction_are_not_inert():
    for effect in ("POISON", "TOXIC", "LEECH_SEED", "BURN", "BIDE", "SLEEP"):
        assert not species_is_harmless(species((1, move(0, effect))), 10)


def test_an_unknown_or_empty_learnset_is_not_harmless():
    assert not species_is_harmless(species(), 10)
    assert not species_is_harmless(SimpleNamespace(), 10)
    assert not foe_is_harmless("NoSuchSpecies", 10)


def test_the_real_rom_data_agrees_for_the_cocoons_and_not_for_their_larvae():
    assert foe_is_harmless("Silcoon", 5) and foe_is_harmless("Cascoon", 6)
    assert not foe_is_harmless("Wurmple", 5) and not foe_is_harmless("Zigzagoon", 5)


def test_a_harmless_foe_with_experience_to_give_is_trained_not_fled():
    transit = WildBattlePolicyInput(transit_requested=True)
    assert choose_wild_battle_intent(transit) is WildBattleIntent.TRANSIT
    assert (
        choose_wild_battle_intent(WildBattlePolicyInput(transit_requested=True, harmless_foe_exp=True))
        is WildBattleIntent.TRAIN
    )


def test_a_harmless_foe_never_overrides_a_capture_or_an_explicit_objective_intent():
    assert (
        choose_wild_battle_intent(WildBattlePolicyInput(legal_capture_target=True, harmless_foe_exp=True))
        is WildBattleIntent.CAPTURE
    )
    explicit = WildBattlePolicyInput(policy_intent=WildBattleIntent.AVOID, harmless_foe_exp=True)
    assert choose_wild_battle_intent(explicit) is WildBattleIntent.AVOID


def _encounter(name="Silcoon", level=6):
    return SimpleNamespace(pokemon=SimpleNamespace(species=SimpleNamespace(name=name), level=level))


def test_the_campaign_fights_a_harmless_foe_unless_everyone_is_at_the_level_cap():
    from unittest.mock import patch

    from modules.modes import campaign

    below = SimpleNamespace(level=10, current_hp=20)
    capped = SimpleNamespace(level=15, current_hp=20)
    with (
        patch("modules.battle_strategies.nuzlocke_level_balancing._active_level_cap", return_value=15),
        patch("modules.battle_strategies.nuzlocke_level_balancing._is_eligible_pokemon", return_value=True),
    ):
        with patch.object(campaign, "get_party", return_value=[capped, below]):
            assert campaign._harmless_foe_exp_worth(_encounter())
        with patch.object(campaign, "get_party", return_value=[capped, SimpleNamespace(level=15, current_hp=9)]):
            assert not campaign._harmless_foe_exp_worth(_encounter())  # nobody can use the experience
        with patch.object(campaign, "get_party", return_value=[below]):
            assert not campaign._harmless_foe_exp_worth(
                _encounter("Wurmple", 5)
            )  # a foe that can hurt is not this rule's business
