"""A failed search for ``ActivateTrigger`` says whether the trigger is in the world, where the avatar must stand, and whether walking gets there (run 53)."""

from types import SimpleNamespace

from modules.agent_control import _navigation_world_summary, _trigger_target_summary
from modules.goals import ActivateTrigger, GoalConstraints, NavigationGoal

MAP = (11, 3)


def tile(blocked=False):
    return SimpleNamespace(blocked=blocked)


def grid(width=4, height=4, blocked=()):
    return {(MAP, (x, y)): tile((x, y) in blocked) for x in range(width) for y in range(height)}


def trigger(trigger_id="roxanne", positions=(((MAP, (1, 0))),), requirements=()):
    return SimpleNamespace(
        trigger_id=trigger_id,
        affordance_id=trigger_id,
        activation_locations=frozenset(positions),
        activation_requirements=tuple(requirements),
        hazard_locations=frozenset(),
    )


def goal(trigger_id="roxanne"):
    return NavigationGoal(ActivateTrigger(trigger_id), constraints=GoalConstraints())


def world(triggers, tiles):
    return SimpleNamespace(triggers=tuple(triggers), tiles=tiles)


START = (MAP, (3, 3))


def test_a_trigger_missing_from_the_world_is_named():
    text = _trigger_target_summary(world([], grid()), START, goal())
    assert text == "trigger_target='roxanne' in_world=False"


def test_an_activation_tile_that_walking_reaches_is_reported_open_and_reachable():
    text = _trigger_target_summary(world([trigger()], grid()), START, goal())
    assert "in_world=True" in text and "(1, 0):open/walk_reaches" in text


def test_an_activation_tile_walled_off_is_reported_unreachable():
    wall = {(2, y) for y in range(4)}  # a full wall between the start and the tile
    text = _trigger_target_summary(world([trigger()], grid(blocked=wall)), START, goal())
    assert "(1, 0):open/walk_cannot_reach" in text


def test_a_blocked_activation_tile_is_reported_blocked():
    text = _trigger_target_summary(world([trigger()], grid(blocked={(1, 0)})), START, goal())
    assert "(1, 0):blocked/walk_cannot_reach" in text


def test_activation_requirements_count_as_activation_tiles():
    text = _trigger_target_summary(
        world([trigger(positions=(), requirements=(((MAP, (0, 0)), "North"),))], grid()), START, goal()
    )
    assert "(0, 0):open/walk_reaches" in text


def test_other_goals_say_so_and_the_summary_never_raises():
    other = NavigationGoal(SimpleNamespace(), constraints=GoalConstraints())
    assert _trigger_target_summary(world([], {}), START, other) == "trigger_target=none"
    full = _navigation_world_summary(world([trigger()], grid()), START, goal())
    assert "trigger_target='roxanne'" in full and "hazard_tiles=0" in full
    assert (
        _trigger_target_summary(None, START, goal()) == "trigger_target='roxanne' in_world=False"
    )  # no world at all is just "not in it"
    assert "trigger_target_unavailable" in _trigger_target_summary(SimpleNamespace(triggers=object()), START, goal())
