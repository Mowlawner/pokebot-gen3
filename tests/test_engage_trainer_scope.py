"""Engaging one trainer must not expose the player to another trainer's sight line (supervised run 154658, Route 116)."""

from modules.goals import EncounterMode, EngageTrainer, GoalConstraints, NavigationGoal, TrainerMode
from modules.map_path import Direction
from modules.navigation import NavigationWorld, plan_with_world_navigation
from modules.overworld import OverworldObservation, TileObservation, TriggerObservation

MAP = (9, 9)
BYSTANDER = "trainer:(9, 9):3"
TARGET = "trainer:(9, 9):7"


def tile(x, y):
    return TileObservation((MAP, (x, y)), False, None, metatile_behavior=0, elevation=3, has_encounters=False)


def trainer(affordance, hazards, engagement):
    return TriggerObservation(
        trigger_id=f"static_object:{affordance}",
        locations=frozenset({(MAP, (99, 99))}),
        activation_locations=frozenset(),
        kind="trainer_hazard",
        affordance_id=affordance,
        hazard_locations=frozenset((MAP, xy) for xy in hazards),
        hazard_kind="trainer",
        engagement_locations=frozenset((MAP, xy) for xy in engagement),
        trainer_defeated=False,
        requires_input=False,
    )


def world(ys):
    # Row 1 is the short road; the bystander watches its middle. Rows 0 and 2 are longer-looking but identical in length here.
    tiles = tuple(tile(x, y) for x in range(9) for y in ys)
    triggers = (
        trainer(BYSTANDER, [(3, 1), (4, 1), (5, 1)], []),
        trainer(TARGET, [(8, 1)], [(8, 1)]),
    )
    observation = OverworldObservation(
        map_id=MAP,
        player_coordinates=(0, 1),
        facing=Direction.East,
        controllable=True,
        tiles=tiles,
        warps=(),
        objects=(),
        triggers=triggers,
        transitions=(),
        dynamic_blocked_coordinates=frozenset(),
        player_elevation=3,
        player_current_elevation=3,
    )
    return NavigationWorld.from_overworld(observation)


def exposed(plan, nav_world):
    locations = {a.destination for a in plan.actions if a.destination} | {a.source for a in plan.actions if a.source}
    return {
        t.affordance_id
        for t in nav_world.triggers
        if any(loc in locations for loc in t.hazard_locations)
    }


def plan(nav_world, mode):
    goal = NavigationGoal(
        EngageTrainer(TARGET), constraints=GoalConstraints(trainer_mode=mode), encounter_mode=EncounterMode.IGNORE
    )
    result = plan_with_world_navigation(nav_world, (MAP, (0, 1)), goal, caller="test")
    return result[0] if isinstance(result, tuple) else result


def test_engaging_a_trainer_routes_around_a_bystander_sight_line():
    nav_world = world((0, 1, 2))
    assert exposed(plan(nav_world, TrainerMode.ENGAGE), nav_world) == {TARGET}


def test_a_bystander_that_cannot_be_avoided_does_not_make_the_target_unreachable():
    nav_world = world((1,))  # only the watched road exists
    assert exposed(plan(nav_world, TrainerMode.ENGAGE), nav_world) == {BYSTANDER, TARGET}
