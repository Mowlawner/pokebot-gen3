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
    assert any("no longer supports" in call[0][0]() for call in printed.call_args_list)


# --- supervised run 112455 before Brock: Pidgey L6 with the rest at 12-14 and a floor of band 4 ---------------------------------------------


def brock_party_lead(levels, state, supports=None, priorities=None, ceiling=14):
    from modules.nuzlocke.training_support import TrainingSupport

    def support(member, partners, encounters, **_):
        ok = True if supports is None else supports.get(member.name, True)
        return TrainingSupport(ok, "fine" if ok else "cannot be trained here")

    party = tuple(SimpleNamespace(name=f"m{index}", level=level) for index, level in enumerate(levels))
    strategy = NuzlockeLevelBalancingBattleStrategy.__new__(NuzlockeLevelBalancingBattleStrategy)
    with (
        patch(f"{MODULE}.get_party", return_value=party),
        patch(f"{MODULE}.PokemonIdentity.from_pokemon", side_effect=lambda pokemon: pokemon.name),
        patch(f"{MODULE}.context", state),
        patch(f"{MODULE}.print_always") as printed,
        patch(f"{MODULE}._boss_counter_priorities", return_value=priorities or {}),
        patch(f"{MODULE}._configured_level_band", return_value=4),
        patch("modules.nuzlocke.training_support.delivery_support", side_effect=support),
    ):
        chosen = strategy._standing_training_lead(candidates(levels), ceiling, ())
    return chosen, [call[0][0]() for call in printed.call_args_list]


def fresh_state():
    return SimpleNamespace(campaign_training_assignment=None, campaign_training_on_deck=None)


def test_the_member_below_the_band_is_trained_before_the_bosss_counters():
    # Butterfree (slot 0, L12) and Charmander (slot 1, L12) are the counters; Pidgey (slot 3) is at 6 with the floor at 10.
    chosen, lines = brock_party_lead([12, 12, 14, 6, 14], fresh_state(), priorities={0: 1.0, 1: 1.0})
    assert chosen == 3
    assert any("NUZLOCKE_BAND_CATCHUP" in line and "band_limit=10" in line for line in lines)


def test_inside_the_band_the_counters_train_first():
    chosen, lines = brock_party_lead([11, 10, 14, 12, 14], fresh_state(), priorities={1: 1.0})
    assert chosen == 1  # everyone is within 4 of the weakest (10), so the counter leads
    assert not any("BAND_CATCHUP" in line for line in lines)


def test_when_nobody_below_the_band_can_be_trained_here_the_others_still_train():
    chosen, _ = brock_party_lead([12, 12, 14, 6, 14], fresh_state(), supports={"m3": False}, priorities={0: 1.0})
    assert chosen == 0  # the clamp is lifted instead of stalling the run


def test_a_switch_by_the_under_band_trainee_is_logged_and_counted_as_a_catch_up_tag():
    """Run 112455: Pidgey (slot 3, L6, limit 10) opens and a finisher takes the fight."""

    from modules.battle_planner import BattlePlanner

    run_context = SimpleNamespace(campaign_band_catchup={"trainee": 3, "limit": 10})
    planner_context = SimpleNamespace(active_party_index=3, active_name="Mary", opponent_name="Weedle")
    with (
        patch("modules.context.context", run_context),
        patch("modules.battle_planner.print_always") as printed,
    ):
        BattlePlanner._note_band_catchup_tag(planner_context, SimpleNamespace(party_index=4, name="Nina"))
        BattlePlanner._note_band_catchup_tag(
            SimpleNamespace(active_party_index=0, active_name="Nina", opponent_name="Weedle"),
            SimpleNamespace(party_index=3, name="Mary"),
        )  # another member switching is not a catch-up tag
    assert run_context.campaign_band_catchup_tags == 1
    assert printed.call_count == 1 and "'Mary' below the band (limit 10)" in printed.call_args[0][0]()
