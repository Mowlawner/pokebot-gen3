"""Executing a free-item pickup: reach the map, stand where the game accepts the A press, face the item, press A, and advance its text.

Where to stand comes from the derived pickup (its tile, and for a hidden item whether it is picked up underfoot) and the live tile grid; nothing
here knows any map or item. Completion is the pickup's own flag; the loop ends when the flag is set and the script has finished, and raises
(so the controller can give the objective up, as it does for an encounter it cannot reach) when the item is not confirmed taken.
"""

from __future__ import annotations

from collections.abc import Iterator

from modules.console import diagnostic_print, print_always
from modules.goals import EncounterMode, GoalConstraints, NavigationGoal, SemanticTarget, TrainerMode
from modules.map_items import Pickup
from modules.map_path import Direction

_STEPS = {Direction.North: (0, -1), Direction.East: (1, 0), Direction.South: (0, 1), Direction.West: (-1, 0)}
_MAX_FRAMES = 2400


def stand_options(
    tiles, target: tuple[int, int], *, underfoot: bool, start: tuple[int, int] | None = None, map_id=None
):
    """``[(stand tile, direction to face), ...]``, nearest to ``start`` first.

    Underfoot: the item's own tile. Otherwise each walkable neighbour, facing the item. ``tiles`` maps a tile to an object with ``blocked``: the
    navigation world keys by ``(map, (x, y))``, a plain grid by ``(x, y)``.
    """

    def walkable(tile):
        found = tiles.get((map_id, tile)) if map_id is not None else tiles.get(tile)
        return found is not None and not getattr(found, "blocked", True)

    if underfoot:
        return [(target, None)] if walkable(target) else []
    options = []
    for direction, (dx, dy) in _STEPS.items():
        stand = (target[0] - dx, target[1] - dy)
        if walkable(stand):
            options.append((stand, direction))
    if start is not None:
        options.sort(key=lambda option: (abs(option[0][0] - start[0]) + abs(option[0][1] - start[1]), int(option[1])))
    return options


def facing_inputs(facing, wanted, target_is_walkable: bool) -> list[Direction]:
    """The presses that leave the avatar facing ``wanted`` on its tile.

    Pressing toward a blocked tile (an NPC, a ball) only turns. Toward a walkable one it would step onto it, so the avatar steps away and back.
    """

    if wanted is None or facing is wanted:
        return []
    if not target_is_walkable:
        return [wanted]
    return [wanted.opposite(), wanted]


def execute_item_pickup(pickup: Pickup, *, reader=None) -> Iterator[object]:
    """Collect one derived pickup; raises ``RuntimeError`` when it is not confirmed taken."""

    from modules.agent_control import AgentAction, AgentActionExecutor, AgentActionType, observe_agent, select_action
    from modules.navigation import NavigationWorld, canonical_map_id
    from modules.nuzlocke.campaign_walk import walk_to_tile
    from modules.nuzlocke.resource_runtime import execute_existing_tactical_goal
    from modules.scene_battles import LiveSceneReader

    live = reader or LiveSceneReader()
    executor = AgentActionExecutor()
    target = (pickup.x, pickup.y)
    map_id = pickup.map_id
    if map_id is None:
        raise RuntimeError(f"PICKUP_MAP_UNKNOWN: {pickup.map_const}")

    def taken() -> bool:
        return pickup.flag is not None and live.flag(pickup.flag) is True

    observation = observe_agent()
    waited = 0
    while observation.overworld is None:
        waited += 1
        if waited > 600:
            raise RuntimeError(f"PICKUP_NO_OVERWORLD: {pickup.pickup_id}")
        yield
        observation = observe_agent()
    if tuple(observation.overworld.map_id) != tuple(map_id):
        diagnostic_print(lambda: f"PICKUP_TRAVEL: {pickup.pickup_id} to {pickup.map_name}", trace=True)
        yield from execute_existing_tactical_goal(
            NavigationGoal(
                SemanticTarget.map(map_id),
                constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID),
                encounter_mode=EncounterMode.MOSTLY_AVOID,
            )
        )
        observation = observe_agent()
        while observation.overworld is None:
            yield
            observation = observe_agent()
    world = NavigationWorld.from_overworld(observation.overworld)
    target_walkable = pickup.kind == "hidden"
    options = stand_options(
        world.tiles,
        target,
        underfoot=pickup.underfoot,
        start=tuple(observation.overworld.player_coordinates),
        map_id=canonical_map_id(observation.overworld.map_id),
    )
    if not options:
        raise RuntimeError(f"PICKUP_NO_STANDING_TILE: {pickup.pickup_id} at {target}")
    reached = None
    last_error: Exception | None = None
    for stand, face in options:
        try:
            yield from walk_to_tile(map_id, stand, encounter_mode=EncounterMode.MOSTLY_AVOID)
        except Exception as error:  # the navigator names why a tile is unreachable; try the next standing tile
            last_error = error
            continue
        reached = (stand, face)
        break
    if reached is None:
        raise RuntimeError(f"PICKUP_UNREACHABLE: {pickup.pickup_id}: {type(last_error).__name__}: {last_error}")
    stand, face = reached
    frames = 0
    pressed_a = False
    interaction_seen = False
    away = False
    attempts = 0
    settled = 0
    while frames < _MAX_FRAMES:
        frames += 1
        observation = observe_agent()
        interaction = observation.interaction
        busy = interaction.script_active or interaction.interaction_phase.name != "NONE" or not interaction.controllable
        if busy:
            interaction_seen = True
            settled = 0
            decision = select_action(observation)
            executor.execute(decision.action, observation)
            yield
            continue
        if interaction_seen or pressed_a:
            if taken():
                print_always(lambda: f"PICKUP_COLLECTED: {pickup.pickup_id} ({pickup.item} x{pickup.quantity})")
                return
            settled += 1
            if settled > 40:
                if interaction_seen or attempts >= 2:
                    break
                pressed_a = False  # the press was lost (the script never started): press again
                settled = 0
            yield
            continue
        overworld = observation.overworld
        if overworld is None:
            yield
            continue
        settled += 1
        at = tuple(overworld.player_coordinates)
        if at != stand:
            if away and settled >= 3:
                # Stepped off the tile to turn toward a walkable item tile: step back, which leaves the avatar facing it.
                executor.execute(
                    AgentAction(AgentActionType.MOVE, direction=face, reason="step back to face the item"), observation
                )
                away = False
                settled = 0
            elif settled > 30:
                raise RuntimeError(f"PICKUP_NOT_AT_TILE: {pickup.pickup_id} stand={stand} at={at}")
            yield
            continue
        if away:
            if settled > 30:
                raise RuntimeError(f"PICKUP_TURN_FAILED: {pickup.pickup_id} stand={stand}")
            yield
            continue
        if settled < 3:
            # Two standing observations first: an A pressed mid-step is lost or lands on the next object.
            yield
            continue
        presses = facing_inputs(overworld.facing, face, target_walkable)
        if presses:
            executor.execute(
                AgentAction(AgentActionType.MOVE, direction=presses[0], reason="face the item"), observation
            )
            away = len(presses) == 2
            settled = 0
            yield
            continue
        executor.execute(
            AgentAction(AgentActionType.INTERACT, option=pickup.pickup_id, reason="take the free item"), observation
        )
        pressed_a = True
        attempts += 1
        settled = 0
        yield
    raise RuntimeError(f"PICKUP_NOT_CONFIRMED: {pickup.pickup_id} flag={pickup.flag} after {frames} frames")


__all__ = ["execute_item_pickup", "facing_inputs", "stand_options"]
