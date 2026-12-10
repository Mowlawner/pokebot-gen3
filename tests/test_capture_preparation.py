from types import SimpleNamespace

from modules.nuzlocke.capture_preparation import objective_map_id, plan_capture_preparation
from modules.nuzlocke.training_maps import TrainingMapOption


def member(level, hp=20, egg=False):
    return SimpleNamespace(level=level, current_hp=hp, total_hp=20, is_egg=egg, total_exp=level * 100)


OPTION = TrainingMapOption((0, 17), 30, 25.0, 8, "ok")


def plan(party, *, ceiling=9, options=(OPTION,), objective="obtain_encounter:0:19", level_cap=15, wild_levels=None):
    return plan_capture_preparation(
        objective,
        party,
        object(),
        options_fn=lambda trainee, origin, *, exclude=(), partners=(), reachable_check=None: tuple(options),
        ceiling_fn=lambda facts: ceiling,
        level_cap_fn=lambda: level_cap,
        encounters_fn=lambda map_id: tuple(SimpleNamespace(max_level=level) for level in (wild_levels or ())),
    )


def test_objective_parsing():
    assert objective_map_id("obtain_encounter:0:19") == (0, 19)
    assert objective_map_id("complete_intro_rival") is None
    assert objective_map_id("obtain_encounter:garbage") is None


def test_a_party_below_the_next_trainer_gets_a_plan_aimed_at_that_trainer():
    result, reason = plan([member(3), member(7)])
    assert result is not None and reason == "ok"
    assert (result.training_map, result.target_level) == ((0, 17), 9)


def test_no_preparation_only_when_the_carry_is_at_the_level_cap():
    result, reason = plan([member(9), member(15)])
    assert result is None and "level cap" in reason


def test_a_carry_above_the_trainers_level_is_still_prepared_when_a_cap_leaves_room():
    """Capture preparation is judged by the carry and by coverage, not by weaker members or the trainer's level."""

    result, reason = plan([member(2), member(13)])
    assert result is not None and reason == "ok"


def test_with_no_known_cap_the_carry_is_never_considered_finished():
    result, _reason = plan([member(2), member(13)], level_cap=None)
    assert result is not None


def test_no_known_trainer_ceiling_leaves_the_area_level_as_the_aim():
    """The trainer ceiling only ever lowers the aim; without one the area's own level (top + 2) is the target."""

    result, reason = plan([member(3)], ceiling=None, wild_levels=(5, 6))
    assert result is not None and reason == "ok" and result.target_level == 8


def test_neither_a_ceiling_nor_a_wild_table_leaves_nothing_to_aim_at():
    result, reason = plan([member(3)], ceiling=None, wild_levels=())
    assert result is None and "neither a known mandatory trainer level nor" in reason


def test_the_level_cap_is_a_hard_stop_the_aim_never_passes():
    result, _reason = plan([member(3)], ceiling=None, wild_levels=(12, 13), level_cap=10)
    assert result.target_level == 10


def test_no_preparation_without_a_safe_training_map():
    result, reason = plan([member(3)], options=())
    assert result is None and "no safe training map" in reason


def test_fainted_and_non_capture_inputs_are_not_prepared():
    assert plan([member(3, hp=0)])[0] is None
    assert plan([member(3)], objective="complete_intro_rival")[0] is None


def test_the_capture_plan_only_offers_maps_the_campaign_can_reach_now():
    seen = {}

    def options(trainee, origin, *, exclude=(), partners=(), reachable_check=None):
        seen["check"] = reachable_check
        return ()

    reachable = lambda map_id: False  # noqa: E731
    plan_capture_preparation(
        "obtain_encounter:24:11",
        [SimpleNamespace(level=3, current_hp=10, total_exp=1, is_egg=False)],
        None,
        options_fn=options,
        ceiling_fn=lambda facts: 9,
        reachable_check=reachable,
    )
    assert seen["check"] is reachable


def test_preparation_stops_two_levels_above_the_strongest_wild_pokemon_of_the_capture_map():
    """Owner, 2026-11-22: Route 101 (levels 2-3) needs nothing beyond level 5, whatever the next trainer's level."""

    result, reason = plan([member(3)], ceiling=9, wild_levels=(2, 3))
    assert result is not None and reason == "ok"
    assert result.target_level == 5
    woods, _ = plan([member(3)], ceiling=9, wild_levels=(5, 6))
    assert woods.target_level == 8


def test_the_area_cap_never_raises_a_lower_trainer_level():
    result, _reason = plan([member(3)], ceiling=4, wild_levels=(5, 6))
    assert result.target_level == 4


def test_an_unknown_encounter_table_leaves_the_trainer_level_in_force():
    result, _reason = plan([member(3)], ceiling=9, wild_levels=())
    assert result.target_level == 9


def test_a_carry_that_already_meets_the_area_level_needs_no_preparation():
    result, reason = plan([member(3), member(8)], ceiling=9, wild_levels=(5, 6))
    assert result is None and "already meets" in reason
