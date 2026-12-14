"""Training from trainers: a fight the model can predict, that needs no healing item, from a party that went to the Center first.

Live run 44: the bot engaged an optional Route 116 trainer at 99.2% predicted odds, then spent four Potions and an Antidote in a four-minute
stalemate. The owner's rule: prefer trainers over wild Pokémon for EXP, plan the engagement, prefer fights that cost no Potion, and heal at a
Center rather than with items.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.battle_expectiminimax import SearchMove, SearchState, _MoveOutcome, _apply_move_damage
from modules.battle_readiness import BattleReadiness, BattleReadinessStatus
from modules.nuzlocke import trainer_preparation as prep
from modules.nuzlocke.trainer_preparation import TrainerSource, evaluate_trainer_source, unmodelled_roster_moves


def move(name, effect, damage):
    return SearchMove(index=0, name=name, damage_min=damage, damage_max=damage, accuracy=1.0, secondary_effect=effect)


def state(player_hp=20, opponent_hp=25):
    return SearchState(player_hp, 31, opponent_hp, 29, (), ())


def test_a_drain_move_heals_its_user_by_half_the_damage_it_dealt():
    drained = _apply_move_damage(state(), move("Absorb", "ABSORB", 6), _MoveOutcome(1.0, 6), attacker_is_player=False)
    assert (drained.player_hp, drained.opponent_hp) == (14, 28)  # Shroomish takes 6 from us and heals 3
    ours = _apply_move_damage(state(), move("Mega Drain", "ABSORB", 8), _MoveOutcome(1.0, 8), attacker_is_player=True)
    assert (ours.opponent_hp, ours.player_hp) == (17, 24)


def test_drain_never_heals_past_max_hp_and_plain_damage_heals_nothing():
    capped = _apply_move_damage(
        state(opponent_hp=28), move("Absorb", "ABSORB", 6), _MoveOutcome(1.0, 6), attacker_is_player=False
    )
    assert capped.opponent_hp == 29
    plain = _apply_move_damage(state(), move("Tackle", "HIT", 6), _MoveOutcome(1.0, 6), attacker_is_player=False)
    assert plain.opponent_hp == 25


def checkpoint(*roster):
    """``roster``: tuples of (species, level, (move names...))."""

    return SimpleNamespace(
        checkpoint_id="rom:test",
        party=tuple(SimpleNamespace(species=species, level=level, moves=moves) for species, level, moves in roster),
    )


def test_healing_shielding_and_locking_moves_defeat_the_model_but_buffs_do_not():
    assert unmodelled_roster_moves(checkpoint(("Roselia", 14, ("Leech Seed", "Absorb")))) == ("Leech Seed",)
    assert unmodelled_roster_moves(checkpoint(("Skitty", 15, ("Attract", "Tackle")))) == ("Attract",)
    assert unmodelled_roster_moves(checkpoint(("Geodude", 8, ("Defense Curl", "Mud Sport", "Rock Throw")))) == ()
    assert (
        unmodelled_roster_moves(checkpoint(("Shroomish", 8, ("Absorb", "Tackle", "Stun Spore")))) == ()
    )  # drain is modelled
    assert unmodelled_roster_moves(checkpoint(("Magikarp", 5, ("Splash",)))) == ()
    assert unmodelled_roster_moves(checkpoint(("Ralts", 9, ("Not A Move",)))) == ("Not A Move",)


def readiness(win=0.99, faint=0.005, status=BattleReadinessStatus.READY):
    return BattleReadiness(
        "rom:test", status, win_probability=win, catastrophic_probability=faint, active_faint_probability=faint
    )


PARTY = ()
SAFE = checkpoint(("Zigzagoon", 8, ("Tackle",)))
HEALER = checkpoint(("Roselia", 14, ("Leech Seed", "Absorb")))


def source(cp, trainer_id="trainer:x", mandatory=False, distance=10):
    return TrainerSource(trainer_id, cp, distance=distance, mandatory=mandatory)


def evaluation(src, ready):
    with patch.object(prep, "projected_trainer_experience", return_value=300), patch.object(
        prep, "_cap_assignment", return_value=(0, 50, True)
    ):
        return evaluate_trainer_source(src, PARTY, readiness=ready)


def test_an_optional_trainer_with_a_model_breaking_move_is_rejected_without_a_search():
    result = evaluation(source(HEALER), prep._COMPUTE)
    assert not result.safe and "Leech Seed" in (result.rejection_reason or "") and result.readiness is None


def test_a_mandatory_trainer_with_the_same_move_is_still_assessed():
    with patch.object(prep, "assess_live_trainer_checkpoint", return_value=readiness()) as assess:
        result = evaluation(source(HEALER, mandatory=True), prep._COMPUTE)
    assess.assert_called_once()
    assert result.safe


def test_an_optional_trainer_asks_for_a_healthier_party_than_a_mandatory_one():
    ratios = {}
    for mandatory in (False, True):
        with patch.object(prep, "assess_live_trainer_checkpoint", return_value=readiness()) as assess:
            evaluation(source(SAFE, mandatory=mandatory), prep._COMPUTE)
        ratios[mandatory] = assess.call_args.kwargs["required_hp_ratio"]
    assert ratios == {False: 0.9, True: 0.5}


def test_a_fight_that_needs_no_item_ranks_above_a_riskier_one_whatever_the_distance():
    clean = evaluation(source(SAFE, "trainer:far", distance=500), readiness(win=0.98, faint=0.01))
    shaky = evaluation(
        source(SAFE, "trainer:near", distance=1), readiness(win=0.995, faint=0.05)
    )  # wins more often, may ask for a Potion
    assert clean.item_free and not shaky.item_free
    assert clean.rank > shaky.rank
    chosen, _ = prep._choose((shaky, clean))
    assert chosen.source.trainer_id == "trainer:far"


def test_an_unready_line_is_never_item_free():
    assert not evaluation(source(SAFE), readiness(status=BattleReadinessStatus.PREPARE)).item_free
