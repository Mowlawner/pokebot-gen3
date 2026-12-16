"""A party under the boss's level floor may go in only on a GUARANTEED win (owner, 2026-11-22); ready alone never lowers the floor."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.battle_readiness import BattleReadiness, BattleReadinessStatus
from modules.nuzlocke import preparation_acceptance as acceptance
from modules.nuzlocke import resource_runtime as runtime
from modules.trainer_readiness import TrainerLeadAssessment, TrainerLineAssessment, guaranteed_win


@pytest.fixture(autouse=True)
def clean():
    acceptance.reset()
    yield
    acceptance.reset()


def result(win=1.0, category="terminal_complete", complete=True, wipe=0.0, run_loss=0.0, catastrophic=0.0):
    return SimpleNamespace(
        category=SimpleNamespace(value=category),
        complete=complete,
        win_probability=win,
        catastrophic_probability=catastrophic,
        party_wipe_probability=wipe,
        run_loss_probability=run_loss,
        active_faint_probability=0.0,
    )


def lead(party_index, *lines):
    return TrainerLeadAssessment(party_index, f"m{party_index}", "party", tuple(lines), True, True, 1.0, 0.0, "Tackle")


def line(party_index, species, level, **changes):
    return TrainerLineAssessment(party_index, species, level, result(**changes))


ROSTER = (
    SimpleNamespace(species="Geodude", level=12, moves=("Tackle", "Defense Curl", "Rock Throw")),
    SimpleNamespace(species="Geodude", level=12, moves=("Tackle", "Defense Curl", "Rock Throw")),
    SimpleNamespace(species="Nosepass", level=15, moves=("Block", "Harden", "Tackle", "Rock Tomb")),
)
CHECKPOINT = SimpleNamespace(checkpoint_id="rom:roxanne", party=ROSTER)


def ready(plan=((0, 0), (1, 1), (2, 2)), leads=None, **changes):
    leads = leads or (
        lead(0, line(0, "Geodude", 12), line(0, "Nosepass", 15)),
        lead(1, line(1, "Geodude", 12)),
        lead(2, line(2, "Nosepass", 15)),
    )
    base = BattleReadiness(
        "rom:roxanne",
        BattleReadinessStatus.READY,
        1.0,
        0.0,
        "Tackle",
        0.5,
        None,
        "roster plan",
        None,
        0,
        "m0",
        "party",
        leads,
        "use_party_roster_plan",
        roster_plan=plan,
        roster_covered_opponents=3,
        roster_opponent_count=3,
    )
    return replace(base, **changes)


class TestGuaranteedWin:
    def test_every_slot_with_its_own_member_and_a_certain_line_is_guaranteed(self):
        ok, why = guaranteed_win(ready(), CHECKPOINT)
        assert ok, why

    def test_one_line_short_of_certain_is_not(self):
        leads = (
            lead(0, line(0, "Geodude", 12)),
            lead(1, line(1, "Geodude", 12, win=0.9999)),
            lead(2, line(2, "Nosepass", 15)),
        )
        ok, why = guaranteed_win(ready(leads=leads), CHECKPOINT)
        assert not ok and "Geodude" in why

    def test_an_unfinished_search_is_not(self):
        leads = (
            lead(0, line(0, "Geodude", 12)),
            lead(1, line(1, "Geodude", 12)),
            lead(2, line(2, "Nosepass", 15, category="horizon_projection", complete=False)),
        )
        assert not guaranteed_win(ready(leads=leads), CHECKPOINT)[0]

    def test_any_run_loss_or_wipe_is_not(self):
        for field in ("wipe", "run_loss", "catastrophic"):
            leads = (
                lead(0, line(0, "Geodude", 12)),
                lead(1, line(1, "Geodude", 12)),
                lead(2, line(2, "Nosepass", 15, **{field: 0.001})),
            )
            assert not guaranteed_win(ready(leads=leads), CHECKPOINT)[0], field

    def test_a_member_spent_on_two_slots_is_not(self):
        leads = (lead(0, line(0, "Geodude", 12), line(0, "Nosepass", 15)), lead(1, line(1, "Geodude", 12)))
        ok, why = guaranteed_win(ready(plan=((0, 0), (1, 1), (2, 0)), leads=leads), CHECKPOINT)
        assert not ok and "own party member" in why

    def test_a_plan_that_misses_a_slot_or_is_absent_is_not(self):
        assert not guaranteed_win(ready(plan=((0, 0), (1, 1))), CHECKPOINT)[0]
        assert not guaranteed_win(ready(plan=()), CHECKPOINT)[0]

    def test_only_ready_counts_and_not_a_double_battle(self):
        assert not guaranteed_win(ready(status=BattleReadinessStatus.PREPARE), CHECKPOINT)[0]
        assert not guaranteed_win(ready(double_battle=True), CHECKPOINT)[0]

    def test_a_roster_move_the_search_does_not_simulate_is_not(self):
        roster = (SimpleNamespace(species="Roselia", level=14, moves=("Leech Seed", "Absorb")),)
        checkpoint = SimpleNamespace(checkpoint_id="x", party=roster)
        leads = (lead(0, line(0, "Roselia", 14)),)
        ok, why = guaranteed_win(ready(plan=((0, 0),), leads=leads), checkpoint)
        assert not ok and "Leech Seed" in why

    def test_no_known_roster_is_not(self):
        assert not guaranteed_win(ready(), SimpleNamespace(checkpoint_id="x", party=()))[0]


def member(name, level, hp=20):
    return SimpleNamespace(
        identity=name, nickname=name, level=level, current_hp=hp, total_hp=20, is_egg=False, egg=False
    )


FLOOR = 12


def reason(party, *, ready_ok, guaranteed_ok):
    return runtime._preparation_readiness(
        party, minimum_level=FLOOR, ready_check=lambda: ready_ok, guaranteed_check=lambda: guaranteed_ok
    )


class TestTheFloor:
    def test_ready_alone_never_lowers_the_floor(self):
        assert reason([member("Mudkip", 14), member("Wurmple", 10)], ready_ok=True, guaranteed_ok=False) is None

    def test_a_guaranteed_win_waives_it(self):
        assert (
            reason([member("Mudkip", 14), member("Wurmple", 10)], ready_ok=True, guaranteed_ok=True) == "guaranteed_win"
        )

    def test_at_the_floor_ready_is_enough(self):
        assert reason([member("Mudkip", 14), member("Wurmple", 12)], ready_ok=True, guaranteed_ok=False) == "ready_line"

    def test_nothing_is_accepted_without_either(self):
        # Round 24: at the floor, the cap is a ceiling, not a target: nobody is under the minimum, so the training stops.
        assert (
            reason([member("Mudkip", 14), member("Wurmple", 12)], ready_ok=False, guaranteed_ok=True)
            == "minimum_reached"
        )
        assert reason([member("Mudkip", 14), member("Wurmple", 10)], ready_ok=True, guaranteed_ok=None) is None

    def test_acceptance_records_why(self):
        party = [member("Mudkip", 14), member("Wurmple", 10)]
        with patch.object(runtime, "get_party", return_value=party):
            assert runtime._accept_preparation_if_ready(
                "prepare_roxanne",
                target_level=15,
                minimum_level=FLOOR,
                ready_check=lambda: True,
                guaranteed_check=lambda: True,
            )
        assert acceptance.accepted_reason("prepare_roxanne") == "guaranteed_win"

    def test_without_a_guarantee_the_party_under_the_floor_is_not_accepted(self):
        party = [member("Mudkip", 14), member("Wurmple", 10)]
        with patch.object(runtime, "get_party", return_value=party):
            assert not runtime._accept_preparation_if_ready(
                "prepare_roxanne",
                target_level=15,
                minimum_level=FLOOR,
                ready_check=lambda: True,
                guaranteed_check=lambda: False,
            )
        assert acceptance.accepted_reason("prepare_roxanne") is None


class TestThreading:
    def test_the_guarantee_reaches_the_preparation_loop_only_when_given(self):
        seen = []

        def fake(training_map, **kwargs):
            seen.append(kwargs)
            return
            yield

        guarantee = lambda: True  # noqa: E731
        with patch.object(runtime, "_execute_campaign_preparation", fake), patch.object(
            runtime, "get_party", return_value=[]
        ):
            for generator in (
                runtime.execute_campaign_preparation((0, 31), target_level=15, guaranteed_check=guarantee),
                runtime.execute_campaign_preparation((0, 31), target_level=15),
            ):
                for _ in generator:
                    pass
        assert seen[0]["guaranteed_check"] is guarantee
        assert "guaranteed_check" not in seen[1]
