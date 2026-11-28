"""A grass tile whose walk fails twice is skipped by the next selection (live run 69: the bot alternated between the training tile and one it could plan to
from there but not reach once the live trainers came into view, forever)."""

from modules.goals import EncounterMode, EngageTrainer, GoalConstraints, NavigationGoal, ReachLocation, TrainerMode
from modules.nuzlocke import resource_runtime as rr

MAP = (0, 31)


def grass_goal(tile):
    return NavigationGoal(ReachLocation((MAP, tile)), constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID), encounter_mode=EncounterMode.AVOID)


def test_one_failed_walk_is_not_an_exclusion_a_battle_may_have_moved_the_avatar():
    failures = {}
    rr._remember_unreachable_tile(grass_goal((13, 17)), failures)
    assert rr._unreachable_tiles(failures) == frozenset()


def test_the_second_failed_walk_to_the_same_tile_excludes_it():
    failures = {}
    for _ in range(2):
        rr._remember_unreachable_tile(grass_goal((13, 17)), failures)
    assert rr._unreachable_tiles(failures) == frozenset({(13, 17)})


def test_tiles_are_counted_separately():
    failures = {}
    rr._remember_unreachable_tile(grass_goal((13, 17)), failures)
    rr._remember_unreachable_tile(grass_goal((4, 13)), failures)
    assert rr._unreachable_tiles(failures) == frozenset()


def test_a_trainer_goal_is_never_remembered_as_an_unreachable_tile():
    failures = {}
    goal = NavigationGoal(EngageTrainer("trainer:(0, 31):13"), constraints=GoalConstraints(trainer_mode=TrainerMode.ENGAGE), encounter_mode=EncounterMode.IGNORE)
    for _ in range(3):
        rr._remember_unreachable_tile(goal, failures)
    assert failures == {}


def test_the_selection_skips_excluded_tiles():
    import inspect

    source = inspect.getsource(rr._preparation_navigation_goal)
    assert "excluded_tiles" in source and "position not in excluded_tiles" in source
    assert "excluded_tiles=excluded_tiles" in inspect.getsource(rr._preparation_goal_for_area)
