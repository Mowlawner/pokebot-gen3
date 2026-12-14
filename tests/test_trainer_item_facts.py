"""The trainer foe's Potions, held berry and remaining party, read from the ROM checkpoint and the heals already seen."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.battle_observation import BattleKnowledge, HealingOccurred, KnowledgePolicy, PokemonFainted
from modules.battle_planner import trainer_item_facts
from modules.trainer_checkpoints import TrainerCheckpoint, TrainerPokemon

POTION = 13


def roxanne():
    return TrainerCheckpoint(
        "rom:test:265",
        (11, 3),
        "rom_trainer:265",
        "ROXANNE",
        (
            TrainerPokemon("Geodude", 12, ("Tackle",)),
            TrainerPokemon("Geodude", 12, ("Tackle",)),
            TrainerPokemon("Nosepass", 15, ("Tackle",), "Oran Berry"),
        ),
        ai_flags=7,
        items=(POTION, POTION),
    )


def facts(events=(), species="Nosepass", level=15):
    knowledge = BattleKnowledge("b", KnowledgePolicy.HUMAN_KNOWLEDGE, events=tuple(events))
    opponent = SimpleNamespace(species=SimpleNamespace(name=species), level=level)
    with patch("modules.trainer_checkpoints.trainer_checkpoint_for_battle", return_value=roxanne()):
        return trainer_item_facts(SimpleNamespace(), opponent, knowledge)


def heal(amount):
    return HealingOccurred(0, "opponent", 0, amount, 10, 10 + amount)


def test_a_fresh_trainer_has_all_its_items_and_the_whole_party_ahead():
    result = facts(species="Geodude", level=12)
    assert result["opponent_potions"] == 2 and result["opponent_potion_heal"] == 20
    assert (
        result["opponent_berry_heal"] == 0
        and result["opponent_ai_flags"] == 7
        and result["opponent_party_remaining"] == 3
    )


def test_nosepass_brings_its_oran_berry_and_the_party_shrinks_with_knockouts():
    result = facts((PokemonFainted(0, "opponent", 0, "Geodude"), PokemonFainted(0, "opponent", 1, "Geodude")))
    assert (
        result["opponent_berry_heal"] == 10
        and result["opponent_party_remaining"] == 1
        and result["opponent_potions"] == 2
    )


def test_heals_already_seen_are_spent_a_big_one_is_a_potion_and_a_small_one_the_berry():
    result = facts((heal(20),))
    assert result["opponent_potions"] == 1 and result["opponent_berry_heal"] == 10
    result = facts((heal(10), heal(20), heal(20)))
    assert result["opponent_potions"] == 0 and result["opponent_berry_heal"] == 0


def test_an_unrecognised_trainer_gives_nothing():
    with patch("modules.trainer_checkpoints.trainer_checkpoint_for_battle", return_value=None):
        assert trainer_item_facts(SimpleNamespace(), SimpleNamespace(), None) == {}
