"""Preparation trains on the boss gym's trainers before grass (owner, 2026-11-22).

Live run 48 ground an hour of Route 116 grass at L10-11 while Rustboro Gym held Josh (Geodude L10), Tommy and Marc (two Geodudes L8 each): ordinary
trainers a Mudkip beats with certainty. The leader is a talk-to script and never a candidate.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import preparation_acceptance as acceptance
from modules.nuzlocke import resource_runtime as runtime

GYM = (11, 3)


@pytest.fixture(autouse=True)
def clean():
    acceptance.reset()
    runtime._extra_trainer_pass_party.clear()
    yield
    acceptance.reset()
    runtime._extra_trainer_pass_party.clear()


def member(name, level):
    return SimpleNamespace(
        identity=name, nickname=name, level=level, current_hp=20, total_hp=20, is_egg=False, egg=False
    )


def run_pass(party, *, remaining=3, inner=None, **overrides):
    calls = []

    def fake_inner(extra_map, **kwargs):
        calls.append((extra_map, kwargs))
        if inner is not None:
            raise inner
        return
        yield

    with (
        patch.object(runtime, "get_party", return_value=party),
        patch.object(runtime, "_undefeated_trainers_on_map", return_value=remaining),
        patch.object(runtime, "_execute_campaign_preparation", fake_inner),
        patch.object(runtime, "print_always", lambda message: None),
    ):
        for _ in runtime._extra_trainer_map_pass(
            GYM,
            objective_id="prepare_roxanne",
            target_level=15,
            ready_check=None,
            minimum_level=12,
            guaranteed_check=None,
            **overrides
        ):
            pass
    return calls


class TestPass:
    def test_it_trains_on_the_gyms_trainers_only(self):
        calls = run_pass([member("Mudkip", 14)])
        assert len(calls) == 1
        extra_map, kwargs = calls[0]
        assert extra_map == GYM and kwargs["trainers_only"] is True and kwargs["target_level"] == 15

    def test_nothing_is_attempted_when_the_rom_says_no_trainer_is_left(self):
        assert run_pass([member("Mudkip", 14)], remaining=0) == []

    def test_one_attempt_per_party_and_another_after_a_level_gain(self):
        party = [member("Mudkip", 14)]
        assert len(run_pass(party)) == 1
        assert run_pass(party) == []
        assert len(run_pass([member("Mudkip", 15)])) == 1

    def test_a_pass_that_finds_no_acceptable_trainer_ends_quietly(self):
        calls = run_pass(
            [member("Mudkip", 14)], inner=runtime.BotModeError("no reachable encounter tile or clearing trainer")
        )
        assert len(calls) == 1  # the error is swallowed; preparation carries on with its own map


class TestWiring:
    def test_the_extra_pass_runs_before_the_training_map_and_only_for_a_boss_preparation(self):
        order = []

        def fake_extra(extra_map, **kwargs):
            order.append(("extra", extra_map))
            return
            yield

        def fake_main(training_map, **kwargs):
            order.append(("main", training_map))
            return
            yield

        with (
            patch.object(runtime, "_extra_trainer_map_pass", fake_extra),
            patch.object(runtime, "_execute_campaign_preparation", fake_main),
            patch.object(
                runtime, "_trainer_corridor_for", return_value=()
            ),  # the corridor has its own test (test_trainer_corridor)
            patch.object(runtime, "get_party", return_value=[member("Mudkip", 14)]),
            patch.object(
                runtime, "_reach_gym_town_first", lambda *a, **k: iter(())
            ),  # its own tests: test_gym_town_first
        ):
            for _ in runtime.execute_campaign_preparation(
                (0, 31), target_level=15, objective_id="prepare_roxanne", minimum_level=12, extra_trainer_maps=(GYM,)
            ):
                pass
            assert order == [("extra", GYM), ("main", (0, 31))]
            order.clear()
            for _ in runtime.execute_campaign_preparation((0, 31), target_level=15, extra_trainer_maps=(GYM,)):
                pass
            assert order == [("main", (0, 31))]  # a capture preparation (no objective) never walks into a gym

    def test_a_trainers_only_goal_never_falls_back_to_grass(self):
        seen = []

        def fake_goal(overworld, training_map, candidates, *, allow_wild, **kwargs):
            seen.append(allow_wild)
            return None, "no acceptable trainer"

        with patch.object(runtime, "_preparation_navigation_goal", fake_goal):
            goal, error = runtime._preparation_goal_for_area(
                SimpleNamespace(), GYM, (), encounter_resolved=False, target_level=15, trainers_only=True
            )
        assert goal is None and seen == [False]

    def test_the_boss_gym_is_the_extra_map_for_roxanne(self):
        from modules.map_data import MapRSE
        from modules.nuzlocke.emerald_campaign_registry import emerald_capability_definition

        boss = emerald_capability_definition("defeat_roxanne")
        assert boss.semantic_target.target_map == MapRSE.RUSTBORO_CITY_GYM.value


class TestRomTemplates:
    def test_it_counts_undefeated_trainer_templates_and_treats_unknown_as_undefeated(self):
        observations = (
            SimpleNamespace(trainer_defeated=False),
            SimpleNamespace(trainer_defeated=None),
            SimpleNamespace(trainer_defeated=True),
        )
        with (
            patch("modules.overworld.static_trainer_observations", return_value=observations),
            patch("modules.map.get_map_metadata", return_value=object()),
        ):
            assert runtime._undefeated_trainers_on_map(GYM) == 2

    def test_an_unreadable_map_attempts_nothing(self):
        with patch("modules.map.get_map_metadata", side_effect=KeyError("no map")):
            assert runtime._undefeated_trainers_on_map(GYM) == 0


class TestTrainersOnlyLocation:
    """Live run 49: the gym pass ended 23 times, instantly, on "no land encounter tile is available on training map (11, 3)"."""

    def _patched(self, tiles):
        return (
            patch.object(runtime, "get_map_data", return_value=object()),
            patch.object(runtime, "get_map_all_tiles", return_value=tiles),
        )

    def test_a_map_without_encounter_tiles_is_fine_for_trainers_only_and_an_error_otherwise(self):
        first, second = self._patched([SimpleNamespace(has_encounters=False, local_position=(1, 1))])
        with first, second:
            assert runtime._preparation_training_location(GYM, trainers_only=True) == (GYM, ())
            with pytest.raises(runtime.BotModeError):
                runtime._preparation_training_location(GYM)

    def test_encounter_tiles_are_still_listed_in_order(self):
        tiles = [
            SimpleNamespace(has_encounters=True, local_position=(5, 2)),
            SimpleNamespace(has_encounters=True, local_position=(1, 9)),
        ]
        first, second = self._patched(tiles)
        with first, second:
            assert runtime._preparation_training_location(GYM, trainers_only=True) == (GYM, ((1, 9), (5, 2)))
