"""A grass tile whose walk fails twice is skipped by the next selection (live run 69: the bot alternated between the training tile and one it could plan to
from there but not reach once the live trainers came into view, forever)."""

from modules.goals import EncounterMode, EngageTrainer, GoalConstraints, NavigationGoal, ReachLocation, TrainerMode
from modules.nuzlocke import resource_runtime as rr

MAP = (0, 31)


def grass_goal(tile):
    return NavigationGoal(
        ReachLocation((MAP, tile)),
        constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID),
        encounter_mode=EncounterMode.AVOID,
    )


def test_one_failed_walk_is_not_an_exclusion_a_battle_may_have_moved_the_avatar():
    failures = {}
    rr._remember_unreachable_tile(grass_goal((13, 17)), failures, explain=None)
    assert rr._unreachable_tiles(failures) == frozenset()


def test_the_second_failed_walk_to_the_same_tile_excludes_it():
    failures = {}
    for _ in range(2):
        rr._remember_unreachable_tile(grass_goal((13, 17)), failures, explain=None)
    assert rr._unreachable_tiles(failures) == frozenset({(13, 17)})


def test_tiles_are_counted_separately():
    failures = {}
    rr._remember_unreachable_tile(grass_goal((13, 17)), failures, explain=None)
    rr._remember_unreachable_tile(grass_goal((4, 13)), failures, explain=None)
    assert rr._unreachable_tiles(failures) == frozenset()


def test_a_trainer_goal_is_never_remembered_as_an_unreachable_tile():
    failures = {}
    goal = NavigationGoal(
        EngageTrainer("trainer:(0, 31):13"),
        constraints=GoalConstraints(trainer_mode=TrainerMode.ENGAGE),
        encounter_mode=EncounterMode.IGNORE,
    )
    for _ in range(3):
        rr._remember_unreachable_tile(goal, failures, explain=None)
    assert failures == {}


def test_the_selection_skips_excluded_tiles():
    import inspect

    source = inspect.getsource(rr._preparation_navigation_goal)
    assert "excluded_tiles" in source and "position not in excluded_tiles" in source
    assert "excluded_tiles=excluded_tiles" in inspect.getsource(rr._preparation_goal_for_area)


def test_a_gated_tile_is_excluded_at_once_with_the_trainers_it_needs():
    from modules.nuzlocke.trainer_crossings import TrainerCrossings

    failures = {}
    gated = TrainerCrossings((frozenset({"trainer:X"}), frozenset({"trainer:Y"})), frozenset(), complete=True)
    rr._remember_unreachable_tile(grass_goal((13, 17)), failures, explain=lambda goal: gated)
    assert rr._unreachable_tiles(failures) == frozenset({(13, 17)})


def test_an_incomplete_or_unexplained_failure_still_needs_the_second_failure():
    from modules.nuzlocke.trainer_crossings import TrainerCrossings

    failures = {}
    incomplete = TrainerCrossings((frozenset({"trainer:X"}),), frozenset({"trainer:X"}), complete=False)
    rr._remember_unreachable_tile(grass_goal((13, 17)), failures, explain=lambda goal: incomplete)
    rr._remember_unreachable_tile(grass_goal((4, 13)), failures, explain=lambda goal: None)
    assert rr._unreachable_tiles(failures) == frozenset()


def test_a_tile_that_needs_no_crossing_is_not_excluded_on_the_first_failure():
    from modules.nuzlocke.trainer_crossings import TrainerCrossings

    failures = {}
    free = TrainerCrossings((frozenset(),), frozenset(), complete=True)
    rr._remember_unreachable_tile(grass_goal((13, 17)), failures, explain=lambda goal: free)
    assert rr._unreachable_tiles(failures) == frozenset()


def test_the_crossings_search_avoids_exactly_the_chosen_trainers_and_ignores_the_rest(monkeypatch):
    """The glue asks the navigator for 'avoid only these trainers' (empty set: ignore all) and reads the route's locations."""

    from types import SimpleNamespace

    world = SimpleNamespace(
        triggers=(
            SimpleNamespace(
                affordance_id="trainer:X", hazard_locations=frozenset({((0, 31), (5, 5))}), hazard_kind="trainer"
            ),
            SimpleNamespace(
                affordance_id="trainer:Y", hazard_locations=frozenset({((0, 31), (7, 7))}), hazard_kind="trainer"
            ),
            SimpleNamespace(affordance_id=None, hazard_locations=frozenset({((0, 31), (9, 9))}), hazard_kind="trainer"),
        )
    )
    seen = []

    def plan(world_arg, start, goal, **_kwargs):
        constraints = goal.constraints
        seen.append((constraints.trainer_mode.name, constraints.avoid_trainer_ids))
        crossing = (0, 31), (5, 5) if "trainer:X" not in constraints.avoid_trainer_ids else (7, 7)
        action = SimpleNamespace(source=((0, 31), (4, 4)), destination=crossing)
        return SimpleNamespace(actions=(action,)), None

    monkeypatch.setattr(rr, "plan_with_world_navigation", plan)
    result = rr.trainer_crossings_to_tile(world, ((0, 31), (3, 6)), (0, 31), (13, 17))
    assert set(result.options) == {frozenset({"trainer:X"}), frozenset({"trainer:Y"})}
    assert seen[0] == ("IGNORE", frozenset())
    assert ("AVOID", frozenset({"trainer:X"})) in seen
    assert result.needs_crossing and result.complete


def test_without_any_trainer_hazard_nothing_is_judged():
    from types import SimpleNamespace

    assert rr.trainer_crossings_to_tile(SimpleNamespace(triggers=()), ((0, 31), (1, 1)), (0, 31), (2, 2)) is None
