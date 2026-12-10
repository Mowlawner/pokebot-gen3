from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import training_ceiling as tc


@pytest.fixture(autouse=True)
def clean():
    tc.reset()
    yield
    tc.reset()


def test_the_weakest_blocked_member_is_relaxed_first_by_one_level():
    levels = {"strong": 11, "mid": 10, "weak": 4}
    targets = {"strong": 10, "mid": 10, "weak": 10}  # weak is a trainee; mid and strong are at or over the ceiling
    step = tc.relax_weakest_blocked(levels, targets, cap=15)
    assert (step.identity, step.old_target, step.new_target) == ("mid", 10, 11)  # not the strongest, and only one level


def test_a_member_below_its_target_is_never_a_relaxation_candidate():
    assert tc.relax_weakest_blocked({"a": 4, "b": 5}, {"a": 10, "b": 10}, cap=15) is None


def test_nothing_is_raised_past_the_level_cap_and_a_weaker_member_at_the_cap_is_skipped():
    levels = {"capped": 15, "next": 14}
    targets = {"capped": 15, "next": 14}
    step = tc.relax_weakest_blocked(levels, targets, cap=15)
    assert step.identity == "next" and step.new_target == 15
    assert tc.relax_weakest_blocked({"capped": 15}, {"capped": 15}, cap=15) is None


def test_ties_go_to_the_lower_target_so_the_order_is_stable():
    levels = {"x": 10, "y": 10}
    first = tc.relax_weakest_blocked(levels, {"x": 11, "y": 10}, cap=15)
    assert first.identity == "y"


def test_relaxations_survive_the_republish_of_the_targets_and_only_raise_them():
    tc.begin_objective("prepare_roxanne")
    tc.record(tc.Relaxation("mid", "mid", 10, 10, 11))
    republished = {"mid": 10, "weak": 10}
    assert tc.apply_relaxations(republished) == {"mid": 11, "weak": 10}
    tc.record(tc.Relaxation("weak", "weak", 4, 12, 9))
    assert tc.apply_relaxations({"weak": 12})["weak"] == 12  # a relaxation never lowers a target


def test_a_new_objective_starts_clean_and_the_same_objective_keeps_what_it_learned():
    tc.begin_objective("prepare_roxanne")
    tc.record(tc.Relaxation("mid", "mid", 10, 10, 11))
    tc.shared_tracker.fruitless = 3
    tc.begin_objective("prepare_roxanne")
    assert tc.apply_relaxations({"mid": 10}) == {"mid": 11} and tc.shared_tracker.fruitless == 3
    tc.begin_objective("prepare_something_else")
    assert tc.apply_relaxations({"mid": 10}) == {"mid": 10} and tc.shared_tracker.fruitless == 0


def test_the_fruitless_count_is_shared_so_a_remounted_loop_keeps_counting():
    first_loop_view, second_loop_view = tc.shared_tracker, tc.shared_tracker
    first_loop_view.begin(100)
    first_loop_view.end(100)
    second_loop_view.begin(100)
    assert second_loop_view.end(100) is False and second_loop_view.fruitless == 2


def _loop_with(party, targets):
    from modules.nuzlocke import campaign_preparation_loop as loop_module

    stub = SimpleNamespace(_fruitless=tc.shared_tracker, _lead_stale=True)
    context = SimpleNamespace(campaign_training_targets=targets)
    return loop_module, stub, context, party


def test_the_loop_relaxes_the_weakest_blocked_member_and_restarts_the_count():
    from modules.nuzlocke.identity import PokemonIdentity

    def pokemon(name, level):
        return SimpleNamespace(
            nickname=name, species=SimpleNamespace(name=name), level=level, is_egg=False, is_empty=False
        )

    members = [pokemon("Lanny", 11), pokemon("James", 10), pokemon("Rickey", 4)]
    identities = {m.nickname: object() for m in members}
    targets = {identities["Lanny"]: 10, identities["James"]: 10, identities["Rickey"]: 10}
    loop_module, stub, context, _ = _loop_with(members, targets)
    tc.shared_tracker.fruitless = 6
    with (
        patch.object(loop_module, "context", context),
        patch.object(loop_module, "get_party", return_value=members),
        patch.object(PokemonIdentity, "from_pokemon", side_effect=lambda p: identities[p.nickname]),
        patch("modules.nuzlocke.benching.active_level_cap", return_value=15),
        patch.object(loop_module, "print_always") as printed,
    ):
        relaxed = loop_module.CampaignPreparationLoopController._relax_one_member(stub)
    assert relaxed is True
    assert (
        targets[identities["James"]] == 11 and targets[identities["Lanny"]] == 10
    )  # the weaker blocked member, one level
    assert tc.shared_tracker.fruitless == 0 and stub._lead_stale is False
    printed.assert_called_once()


def test_the_ceiling_waits_for_the_weakest_trainee_before_rising():
    from modules.nuzlocke.training_ceiling import next_preparation_target

    assert next_preparation_target(10, [8, 15, 15]) == 10  # a trainee is still below the ceiling: hold
    assert next_preparation_target(10, [10, 12, 15]) == 11  # everyone has reached it: one level up
    assert next_preparation_target(10, []) == 11  # nobody left to wait for
