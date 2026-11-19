"""Two spellings of one trainer id must match (supervised run 11: the promoted engage goal could not reach James's static trigger)."""

import pytest

from modules.goals import EngageTrainer, NavigationGoal
from modules.map_path import Direction
from modules.navigation import GoalAwareNavigator, NavigableTile, NavigationWorld
from modules.overworld import TriggerObservation
from modules.trainer_identity import parse_trainer_affordance, trainer_ids_match

MAP = (24, 11)


@pytest.mark.parametrize(
    "left, right, expected",
    [
        ("trainer:(24, 11):10", "trainer:(24, 11):10", True),
        ("trainer:(24, 11):10", "trainer:Petalburg Woods (24, 11):10", True),
        ("trainer:Petalburg Woods (24, 11):10", "trainer:(24, 11):10", True),
        ("trainer:(24, 11):10", "trainer:(24, 11):9", False),  # another trainer on the same map
        ("trainer:(24, 11):10", "trainer:Route 104 (0, 19):10", False),  # the same local id on another map
        ("devon_goods_researcher", "devon_goods_researcher", True),  # unparseable ids still match by identity
        ("devon_goods_researcher", "trainer:(24, 11):10", False),
        (None, "trainer:(24, 11):10", False),
        ("trainer:(24, 11):10", None, False),
    ],
)
def test_trainer_ids_match_by_map_and_object_not_by_text(left, right, expected):
    assert trainer_ids_match(left, right) is expected


def test_the_parser_is_shared_with_the_checkpoint_registry():
    from modules import trainer_checkpoints

    assert trainer_checkpoints.parse_trainer_affordance is parse_trainer_affordance


def _world(affordance_id):
    coordinates = {(x, y) for x in range(0, 6) for y in range(0, 3)}
    tiles = {(MAP, c): NavigableTile((MAP, c), allowed_directions=frozenset(Direction)) for c in coordinates}
    trainer = TriggerObservation(
        "static_object:10:PetalburgWoods_EventScript_James",
        locations=frozenset({(MAP, (5, 0))}),
        kind="trainer_hazard",
        affordance_id=affordance_id,
        hazard_locations=frozenset({(MAP, (4, 0)), (MAP, (4, 1))}),
        engagement_locations=frozenset({(MAP, (4, 1))}),
        hazard_kind="trainer",
    )
    return NavigationWorld(tiles=tiles, triggers=(trainer,))


@pytest.mark.parametrize("trigger_spelling", ["trainer:Petalburg Woods (24, 11):10", "trainer:(24, 11):10"])
def test_an_engage_goal_from_the_registry_id_reaches_the_static_trigger_in_either_spelling(trigger_spelling):
    navigator = GoalAwareNavigator(_world(trigger_spelling))
    goal = NavigationGoal(EngageTrainer("trainer:(24, 11):10"))
    assert navigator.satisfies((MAP, (4, 1)), Direction.South, goal.target)
    assert not navigator.satisfies((MAP, (0, 0)), Direction.South, goal.target)
    plan = navigator.plan((MAP, (0, 0)), goal)
    assert plan.actions and plan.destination == (MAP, (4, 1))


def test_an_engage_goal_for_a_different_trainer_still_finds_nothing():
    from modules.navigation import NavigationError

    navigator = GoalAwareNavigator(_world("trainer:Petalburg Woods (24, 11):10"))
    with pytest.raises(NavigationError):
        navigator.plan((MAP, (0, 0)), NavigationGoal(EngageTrainer("trainer:(24, 11):9")))
