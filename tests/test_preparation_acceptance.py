"""Preparation ends by readiness or, after a bounded stall, by hand-off; the planner moves on and never remounts forever (runs 24-25)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import preparation_acceptance as acceptance
from modules.nuzlocke import resource_runtime as runtime
from modules.nuzlocke.campaign_objectives import party_meets_level_target
from modules.nuzlocke.campaign_state import Fact
from modules.nuzlocke.training_maps import (
    TrainingMapOption,
)  # noqa: F401  (imported to fail loudly if the module moves)


@pytest.fixture(autouse=True)
def clean():
    acceptance.reset()
    yield
    acceptance.reset()


def member(name, level, hp=20, egg=False):
    return SimpleNamespace(
        identity=name, nickname=name, level=level, current_hp=hp, total_hp=20, is_egg=egg, egg=egg, total_exp=level**3
    )


# -- the record ------------------------------------------------------------------------------------------------------------


class TestRecord:
    def test_it_applies_to_the_party_it_was_made_for_and_lapses_when_the_party_changes(self):
        party = [member("Mudkip", 12), member("Wurmple", 8)]
        acceptance.accept("prepare_roxanne", party, "ready_line")
        assert acceptance.accepted("prepare_roxanne", party)
        assert acceptance.accepted_reason("prepare_roxanne") == "ready_line"
        assert not acceptance.accepted("prepare_roxanne", [member("Mudkip", 13), member("Wurmple", 8)])  # a level-up
        assert not acceptance.accepted("prepare_roxanne", [member("Mudkip", 12)])  # a member lost
        assert not acceptance.accepted("someone_else", party)

    def test_hp_and_eggs_do_not_change_the_signature(self):
        assert acceptance.party_signature(
            [member("A", 5, hp=1), member("E", 1, egg=True)]
        ) == acceptance.party_signature([member("A", 5, hp=20)])

    def test_stalls_count_per_unchanged_party_and_restart_when_it_changes(self):
        party = [member("Mudkip", 12)]
        assert [acceptance.note_stall("o", party) for _ in range(3)] == [1, 2, 3]
        assert acceptance.note_stall("o", [member("Mudkip", 13)]) == 1


# -- the planner honors it ---------------------------------------------------------------------------------------------------


def state_with(*members):
    return SimpleNamespace(party=Fact.known(tuple(members)), dead_pokemon=Fact.known(frozenset()))


class TestPredicate:
    target = party_meets_level_target(15, accepted_objective="prepare_roxanne")

    def test_a_party_below_the_target_is_not_prepared(self):
        assert self.target.evaluate(state_with(member("Mudkip", 12), member("Wurmple", 5))).value is False

    def test_an_accepted_party_counts_as_prepared(self):
        party = (member("Mudkip", 12), member("Wurmple", 5))
        acceptance.accept("prepare_roxanne", party, "ready_line")
        assert self.target.evaluate(state_with(*party)).value is True

    def test_the_acceptance_lapses_when_the_party_changes(self):
        acceptance.accept("prepare_roxanne", (member("Mudkip", 12), member("Wurmple", 5)), "ready_line")
        assert self.target.evaluate(state_with(member("Mudkip", 13), member("Wurmple", 5))).value is False

    def test_the_plain_predicate_ignores_acceptance_and_keeps_the_same_id(self):
        plain = party_meets_level_target(15)
        party = (member("Mudkip", 12),)
        acceptance.accept("prepare_roxanne", party, "ready_line")
        assert plain.evaluate(state_with(*party)).value is False
        assert plain.predicate_id == self.target.predicate_id

    def test_reaching_the_target_needs_no_acceptance(self):
        assert self.target.evaluate(state_with(member("Mudkip", 15), member("Wurmple", 15))).value is True


# -- the preparation ladder ---------------------------------------------------------------------------------------------------


def run(party, *, ready, objective_id="prepare_roxanne", minimum=12, target=15, raises=True):
    """Drive ``execute_campaign_preparation`` once with every nearby map rejected; returns (finished, error)."""

    def failing(*args, **kwargs):
        if raises:
            raise runtime.TrainingMapUnsafe("even at full HP (18) the lead is not safe here")
        return
        yield

    with (
        patch.object(runtime, "_execute_campaign_preparation", failing),
        patch.object(runtime, "get_party", lambda: party),
        patch.object(runtime, "_training_trainee_and_partners", lambda living: (living[0], living[1:])),
        patch("modules.nuzlocke.training_maps.choose_training_map_options", lambda *a, **k: ()),
        patch.object(runtime.PokemonIdentity, "from_pokemon", staticmethod(lambda p: p.identity)),
        patch.object(runtime, "print_always", lambda message: None),
    ):
        generator = runtime.execute_campaign_preparation(
            (0, 19),
            target_level=target,
            ready_check=(lambda: ready),
            objective_id=objective_id,
            minimum_level=minimum,
        )
        try:
            for _ in generator:
                pass
        except runtime.TrainingMapUnsafe as error:
            return False, error
        return True, None


PARTY = [member("Wurmple", 4), member("Mudkip", 12), member("Wingull", 13)]


class TestLadder:
    def test_a_ready_party_proceeds_at_once(self):
        # Wurmple (4) is below Roxanne's lowest level (12), so readiness alone is not enough...
        finished, _ = run(PARTY, ready=True)
        assert finished is False
        # ...but a party that is all at or above it and ready goes.
        finished, _ = run([member("Mudkip", 12), member("Wingull", 13)], ready=True)
        assert finished and acceptance.accepted_reason("prepare_roxanne") == "ready_line"

    def test_a_party_that_is_not_ready_keeps_raising_until_the_stall_bound_then_hands_off(self):
        outcomes = [run(PARTY, ready=False)[0] for _ in range(acceptance.STALL_LIMIT)]
        assert outcomes == [False] * (acceptance.STALL_LIMIT - 1) + [True]
        assert acceptance.accepted_reason("prepare_roxanne") == "no_safe_training"

    def test_the_hand_off_follows_a_change_of_party_with_a_fresh_count(self):
        for _ in range(acceptance.STALL_LIMIT - 1):
            assert run(PARTY, ready=False)[0] is False
        leveled = [member("Wurmple", 5), member("Mudkip", 12), member("Wingull", 13)]
        assert run(leveled, ready=False)[0] is False  # progress restarts the count

    def test_nobody_at_the_boss_floor_never_hands_off(self):
        weak = [member("Wurmple", 4), member("Zigzagoon", 5)]
        assert [run(weak, ready=False)[0] for _ in range(acceptance.STALL_LIMIT + 2)] == [False] * (
            acceptance.STALL_LIMIT + 2
        )

    def test_without_an_objective_id_nothing_changes_and_the_error_escapes(self):
        finished, error = run(PARTY, ready=True, objective_id=None)
        assert finished is False and isinstance(error, runtime.TrainingMapUnsafe)

    def test_a_preparation_that_ends_normally_below_the_target_but_ready_is_accepted(self):
        finished, _ = run([member("Mudkip", 12), member("Wingull", 13)], ready=True, raises=False)
        assert finished and acceptance.accepted_reason("prepare_roxanne") == "ready_line"

    def test_a_preparation_that_reached_the_target_records_nothing(self):
        finished, _ = run([member("Mudkip", 15), member("Wingull", 15)], ready=True, raises=False)
        assert finished and acceptance.accepted_reason("prepare_roxanne") is None


# -- the boss readiness check ---------------------------------------------------------------------------------------------------


class TestBossReadyCheck:
    def test_unresolvable_boss_is_never_ready(self):
        with patch.object(runtime, "_boss_checkpoint", lambda objective_id: None):
            assert runtime.boss_ready_check("defeat_roxanne")() is False

    def test_a_failing_lookup_is_never_ready(self):
        def boom(objective_id):
            raise RuntimeError("no ROM")

        with patch.object(runtime, "_boss_checkpoint", boom):
            assert runtime.boss_ready_check("defeat_roxanne")() is False

    def test_it_asks_the_trainer_checkpoint_assessment_and_resolves_once(self):
        calls = []
        checkpoint = SimpleNamespace(checkpoint_id="rom:roxanne")
        with (
            patch.object(runtime, "_boss_checkpoint", lambda objective_id: calls.append(objective_id) or checkpoint),
            patch.object(runtime, "trainer_checkpoint_ready_check", lambda cp: (lambda: cp is checkpoint)),
        ):
            check = runtime.boss_ready_check("defeat_roxanne")
            assert check() is True and check() is True
        assert calls == ["defeat_roxanne"]
