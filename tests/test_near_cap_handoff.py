"""A party within a level of the cap, with the gym cleared, goes to the fight (owner, 2026-11-24, run 58).

Run 58 ended with Mudkip, Poochyena, Whismur and Zigzagoon at L15 and Beautifly and Shroomish at L14 (cap 15), stuck in `prepare_roxanne` because the
objective wanted every member at 15 and Roxanne's readiness never read `ready`. The walk to the leader must also cross no trainer's sight line,
so the gym's trainers are beaten first (Marc never was in that run).
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import preparation_acceptance as acceptance
from modules.nuzlocke import resource_runtime as rr
from modules.nuzlocke.level_cap import party_near_level_cap

GYM = (11, 3)


def member(level, hp=20, egg=False):
    return SimpleNamespace(level=level, current_hp=hp, is_egg=egg)


class TestPartyNearLevelCap:
    def test_everyone_within_a_level_of_the_cap_counts(self):
        assert party_near_level_cap([member(15), member(14), member(15)], 15)

    def test_one_member_further_behind_does_not(self):
        assert not party_near_level_cap([member(15), member(13)], 15)

    def test_fainted_members_and_eggs_are_ignored(self):
        assert party_near_level_cap([member(15), member(3, hp=0), member(2, egg=True)], 15)

    def test_no_cap_no_members_or_an_unreadable_level_never_counts(self):
        assert not party_near_level_cap([member(15)], None)
        assert not party_near_level_cap([], 15)
        assert not party_near_level_cap([SimpleNamespace(level=None, current_hp=5, is_egg=False)], 15)

    def test_the_margin_can_be_widened(self):
        assert party_near_level_cap([member(13), member(15)], 15, margin=2)


@pytest.fixture(autouse=True)
def clean():
    acceptance.reset()
    rr._gym_forced_passes.clear()
    yield
    acceptance.reset()
    rr._gym_forced_passes.clear()


def test_near_cap_ends_a_preparation_that_no_ready_line_ends():
    living = [member(15), member(14)]
    assert (
        rr._preparation_readiness(
            living, minimum_level=12, ready_check=lambda: False, guaranteed_check=None, near_cap=True
        )
        == "near_level_cap"
    )
    assert (
        rr._preparation_readiness(
            living, minimum_level=12, ready_check=lambda: True, guaranteed_check=None, near_cap=True
        )
        == "ready_line"
    )
    assert (
        rr._preparation_readiness(
            living, minimum_level=12, ready_check=lambda: False, guaranteed_check=None, near_cap=False
        )
        == "minimum_reached"  # round 24: the cap is a ceiling; nobody is under the minimum, so the training stops
    )
    assert (
        rr._preparation_readiness(
            living, minimum_level=0, ready_check=lambda: False, guaranteed_check=None, near_cap=False
        )
        is None  # a preparation with no boss minimum keeps training to its target
    )


def test_someone_under_the_boss_minimum_is_not_waved_through_by_the_cap_rule():
    living = [member(15), member(10)]
    assert (
        rr._preparation_readiness(
            living, minimum_level=12, ready_check=lambda: True, guaranteed_check=None, near_cap=True
        )
        is None
    )


class TestGymMustBeCleared:
    def test_an_uncleared_gym_blocks_the_hand_off(self):
        with patch.object(rr, "_undefeated_trainers_on_map", return_value=1):
            assert rr._gym_cleared("prepare_roxanne", (GYM,)) is False

    def test_a_cleared_gym_or_none_to_clear_does_not(self):
        with patch.object(rr, "_undefeated_trainers_on_map", return_value=0):
            assert rr._gym_cleared("prepare_roxanne", (GYM,)) is True
        assert rr._gym_cleared("prepare_roxanne", ()) is True

    def test_after_the_forced_passes_fail_the_party_goes_in_anyway(self):
        rr._gym_forced_passes[("prepare_roxanne", GYM)] = rr._GYM_FORCED_PASS_LIMIT
        with patch.object(rr, "_undefeated_trainers_on_map", return_value=1):
            assert rr._gym_cleared("prepare_roxanne", (GYM,)) is True

    def test_near_cap_ready_needs_both(self):
        living = [member(15), member(14)]
        with patch.object(rr, "_active_preparation_level_cap_for_runtime", return_value=15):
            with patch.object(rr, "_undefeated_trainers_on_map", return_value=0):
                assert rr._near_cap_ready(living, "prepare_roxanne", (GYM,)) is True
            with patch.object(rr, "_undefeated_trainers_on_map", return_value=2):
                assert rr._near_cap_ready(living, "prepare_roxanne", (GYM,)) is False
        with patch.object(rr, "_active_preparation_level_cap_for_runtime", return_value=15), patch.object(
            rr, "_undefeated_trainers_on_map", return_value=0
        ):
            assert rr._near_cap_ready([member(15), member(9)], "prepare_roxanne", (GYM,)) is False


def test_accepting_a_near_cap_party_records_the_acceptance_the_planner_reads():
    party = [
        SimpleNamespace(level=15, current_hp=20, is_egg=False, species=SimpleNamespace(name="A")),
        SimpleNamespace(level=14, current_hp=20, is_egg=False, species=SimpleNamespace(name="B")),
    ]
    with (
        patch.object(rr, "get_party", return_value=party),
        patch.object(rr, "_active_preparation_level_cap_for_runtime", return_value=15),
        patch.object(rr, "_undefeated_trainers_on_map", return_value=0),
        patch.object(rr, "_live_party_view", side_effect=lambda p: p),
    ):
        accepted = rr._accept_preparation_if_ready(
            "prepare_roxanne", target_level=15, minimum_level=12, ready_check=lambda: False, gym_maps=(GYM,)
        )
    assert accepted is True
    assert acceptance.accepted_reason("prepare_roxanne") == "near_level_cap"
