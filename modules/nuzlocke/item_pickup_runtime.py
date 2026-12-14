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


def feeder_tile(tiles, stand: tuple[int, int], face, *, map_id=None) -> tuple[int, int] | None:
    """The tile to walk in from so the last step lands on ``stand`` already facing the item, or ``None`` when it is not walkable.

    Walking onto ``stand`` in the direction of the item leaves the avatar facing it, so no turning is needed. Turning toward a walkable item
    tile by pressing it would step onto the item instead (the old way stepped away and back, and that fails when the step away does not
    happen: supervised run 130025 failed the Pewter pickup three times that way).
    """

    if face is None:
        return None
    dx, dy = _STEPS[face]
    feeder = (stand[0] - dx, stand[1] - dy)
    found = tiles.get((map_id, feeder)) if map_id is not None else tiles.get(feeder)
    return feeder if found is not None and not getattr(found, "blocked", True) else None


class _StanceFailed(RuntimeError):
    """The avatar could not be put facing the item from one standing tile; another tile may still work."""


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
    canonical = canonical_map_id(observation.overworld.map_id)

    def step_onto(stand, face) -> Iterator[object]:
        """One step from the feeder tile onto ``stand`` in the direction of the item, so the avatar arrives facing it."""

        waited = 0
        pressed = 0
        while True:
            seen = observe_agent()
            if seen.overworld is not None and tuple(seen.overworld.player_coordinates) == stand:
                return
            waited += 1
            if waited > 90:
                raise _StanceFailed("could not step onto the standing tile")
            if seen.overworld is not None and (waited - 1) % 30 == 0 and pressed < 3:
                executor.execute(AgentAction(AgentActionType.MOVE, direction=face, reason="face the item"), seen)
                pressed += 1
            yield

    def press(stand, face) -> Iterator[object]:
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
            busy = (
                interaction.script_active
                or interaction.interaction_phase.name != "NONE"
                or not interaction.controllable
            )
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
                        AgentAction(AgentActionType.MOVE, direction=face, reason="step back to face the item"),
                        observation,
                    )
                    away = False
                    settled = 0
                elif settled > 30:
                    raise _StanceFailed(f"not at the standing tile (at {at})")
                yield
                continue
            if away:
                if settled > 30:
                    raise _StanceFailed("the turn toward the item did not happen")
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
                AgentAction(AgentActionType.INTERACT, option=pickup.pickup_id, reason="take the free item"),
                observation,
            )
            pressed_a = True
            attempts += 1
            settled = 0
            yield
        raise RuntimeError(f"PICKUP_NOT_CONFIRMED: {pickup.pickup_id} flag={pickup.flag} after {frames} frames")

    last_error: Exception | None = None
    for stand, face in options:
        try:
            feeder = feeder_tile(world.tiles, stand, face, map_id=canonical) if target_walkable else None
            if feeder is not None:
                yield from walk_to_tile(map_id, feeder, encounter_mode=EncounterMode.MOSTLY_AVOID)
                yield from step_onto(stand, face)
            else:
                yield from walk_to_tile(map_id, stand, encounter_mode=EncounterMode.MOSTLY_AVOID)
            yield from press(stand, face)
            return
        except _StanceFailed as error:
            diagnostic_print(lambda: f"PICKUP_STANCE_RETRY: {pickup.pickup_id} stand={stand} {error}", trace=True)
            last_error = error
        except RuntimeError as error:
            if str(error).startswith("PICKUP_NOT_CONFIRMED"):
                raise
            last_error = error
        except Exception as error:  # the navigator names why a tile is unreachable; try the next standing tile
            last_error = error
    if isinstance(last_error, _StanceFailed):
        # One stable message, so the controller's repeat counter sees the same failure each time and can give an optional pickup up.
        raise RuntimeError(f"PICKUP_STANCE_FAILED: {pickup.pickup_id}") from last_error
    raise RuntimeError(f"PICKUP_UNREACHABLE: {pickup.pickup_id}: {type(last_error).__name__}: {last_error}")


__all__ = ["execute_item_pickup", "facing_inputs", "feeder_tile", "stand_options"]
