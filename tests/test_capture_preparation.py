from types import SimpleNamespace

from modules.nuzlocke.capture_preparation import objective_map_id, plan_capture_preparation
from modules.nuzlocke.training_maps import TrainingMapOption


def member(level, hp=20, egg=False):
    return SimpleNamespace(level=level, current_hp=hp, total_hp=20, is_egg=egg, total_exp=level * 100)


OPTION = TrainingMapOption((0, 17), 30, 25.0, 8, "ok")


def plan(party, *, ceiling=9, options=(OPTION,), objective="obtain_encounter:0:19"):
    return plan_capture_preparation(
        objective,
        party,
        object(),
        options_fn=lambda trainee, origin, *, exclude=(), partners=(), reachable_check=None: tuple(options),
        ceiling_fn=lambda facts: ceiling,
    )


def test_objective_parsing():
    assert objective_map_id("obtain_encounter:0:19") == (0, 19)
    assert objective_map_id("complete_intro_rival") is None
    assert objective_map_id("obtain_encounter:garbage") is None


def test_a_party_below_the_next_trainer_gets_a_plan_aimed_at_that_trainer():
    result, reason = plan([member(3), member(7)])
    assert result is not None and reason == "ok"
    assert (result.training_map, result.target_level) == ((0, 17), 9)


def test_no_preparation_when_everyone_is_already_at_the_trainers_level():
    result, reason = plan([member(9), member(10)])
    assert result is None and "already at" in reason


def test_no_preparation_without_a_known_trainer_level():
    result, reason = plan([member(3)], ceiling=None)
    assert result is None and "no known mandatory trainer level" in reason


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
        "obtain_encounter:24:11", [SimpleNamespace(level=3, current_hp=10, total_exp=1, is_egg=False)], None,
        options_fn=options, ceiling_fn=lambda facts: 9, reachable_check=reachable,
    )
    assert seen["check"] is reachable
