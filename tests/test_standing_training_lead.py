"""The field lead keeps the training assignment instead of re-deriving the lead at every boundary."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.battle_strategies.nuzlocke_level_balancing import NuzlockeLevelBalancingBattleStrategy

MODULE = "modules.battle_strategies.nuzlocke_level_balancing"


def candidates(levels, hp=None):
    # (index, level, coverage, covered_weight, super_effective_weight, hp_ratio)
    hp = hp or [1.0] * len(levels)
    return [(index, level, 0, 0, 0, hp[index]) for index, level in enumerate(levels)]


def lead(levels, state, ceiling=9, hp=None):
    party = tuple(SimpleNamespace(name=f"m{index}", level=level) for index, level in enumerate(levels))
    strategy = NuzlockeLevelBalancingBattleStrategy.__new__(NuzlockeLevelBalancingBattleStrategy)
    with (
        patch(f"{MODULE}.get_party", return_value=party),
        patch(f"{MODULE}.PokemonIdentity.from_pokemon", side_effect=lambda pokemon: pokemon.name),
        patch(f"{MODULE}.context", state),
        patch(f"{MODULE}.print_always"),
    ):
        return strategy._standing_training_lead(candidates(levels, hp), ceiling)


def test_the_first_call_assigns_the_largest_deficit_and_later_calls_keep_it():
    state = SimpleNamespace(campaign_training_assignment=None, campaign_training_on_deck=None)
    assert lead([4, 5, 9], state) == 0
    # another member is now lower in the table, but the trainee stays until it is done
    assert lead([6, 3, 9], state) == 0
    assert state.campaign_training_on_deck == "m1"


def test_reaching_the_ceiling_hands_over_to_the_next_member():
    state = SimpleNamespace(campaign_training_assignment=None, campaign_training_on_deck=None)
    assert lead([4, 5, 9], state) == 0
    assert lead([9, 6, 9], state) == 1


def test_a_hurt_trainee_stays_assigned():
    state = SimpleNamespace(campaign_training_assignment=None, campaign_training_on_deck=None)
    assert lead([4, 5, 9], state) == 0
    assert lead([4, 5, 9], state, hp=[0.2, 1.0, 1.0]) == 0


def test_nobody_below_the_ceiling_means_no_assignment():
    state = SimpleNamespace(campaign_training_assignment=None, campaign_training_on_deck=None)
    assert lead([9, 9], state) is None
    assert state.campaign_training_assignment is None


def test_a_trainee_the_area_can_no_longer_train_is_released_to_the_next_member():
    from modules.nuzlocke.training_support import TrainingSupport

    state = SimpleNamespace(campaign_training_assignment=None, campaign_training_on_deck=None)
    assert lead([4, 5, 9], state) == 0

    def support(member, partners, encounters, **_):
        # slot 0 (m0) can no longer be trained by any method here
        if member.name == "m0":
            return TrainingSupport(False, "neither it nor a partner covers the encounters")
        return TrainingSupport(True, "fine")

    party = tuple(SimpleNamespace(name=f"m{index}", level=level) for index, level in enumerate([4, 5, 9]))
    strategy = NuzlockeLevelBalancingBattleStrategy.__new__(NuzlockeLevelBalancingBattleStrategy)
    with (
        patch(f"{MODULE}.get_party", return_value=party),
        patch(f"{MODULE}.PokemonIdentity.from_pokemon", side_effect=lambda pokemon: pokemon.name),
        patch(f"{MODULE}.context", state),
        patch(f"{MODULE}.print_always") as printed,
        patch("modules.nuzlocke.training_support.delivery_support", side_effect=support),
    ):
        assert strategy._standing_training_lead(candidates([4, 5, 9]), 9, ()) == 1
    assert "no longer supports" in printed.call_args[0][0]()
