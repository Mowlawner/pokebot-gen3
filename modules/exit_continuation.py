"""Which exits of a map are real progress toward the map after the next one.

The world graph models a map such as Route 104 as ONE node, but its halves are not connected: the Petalburg Woods' south exits land in
a half with no road to Rustboro. An exit selector that only asks "does this exit lead to the next map?" can therefore pick an exit that
leads nowhere and ping-pong between two maps (supervised run 154658: 253k frames between Route 104 and the Woods). Every selector that
picks one of several exits to the same next map asks this module instead. It reads the next map's own geometry, so nothing is special
cased by map, and it keeps every exit whenever the topology cannot decide.
"""

from __future__ import annotations

from typing import Callable, Sequence

from modules.navigation import NavigationWorld, transition_approach_position
from modules.overworld import prewarm_static_map_observation, static_map_transitions


def static_walkable_component(map_id, start) -> frozenset:
    """The tiles of ``map_id`` walkable from ``start`` on the map's own geometry (no warps, no trainers), or empty when unknown."""

    try:
        from modules.map_path import Direction
        from modules.overworld import OverworldObservation, _static_map_observations

        prewarm_static_map_observation(map_id)
        static = _static_map_observations[map_id]
        world = NavigationWorld.from_overworld(
            OverworldObservation(
                map_id=map_id,
                player_coordinates=start,
                facing=Direction.South,
                controllable=True,
                tiles=static.tiles,
                warps=static.warps,
                objects=(),
                triggers=(),
                transitions=(),
                dynamic_blocked_coordinates=frozenset(),
                player_elevation=3,
                player_current_elevation=3,
            )
        )
        seen = {(map_id, start)}
        frontier = [(map_id, start)]
        while frontier:
            current = frontier.pop()
            for _direction, neighbour, is_warp in world.neighbors(current):
                if not is_warp and neighbour not in seen:
                    seen.add(neighbour)
                    frontier.append(neighbour)
        return frozenset(seen)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return frozenset()


def continuing_exits(
    transitions: Sequence,
    next_map,
    after_map,
    *,
    onward_transitions: Callable[[object], Sequence] | None = None,
    component: Callable[[object, object], frozenset] | None = None,
    approach: Callable[[object], object] | None = None,
):
    """Return ``transitions`` without the exits whose landing tile cannot walk on to an exit toward ``after_map``.

    Exits that do not land on ``next_map`` are untouched. When no exit continues, or the geometry cannot be read, every exit is kept:
    parser uncertainty is never read as a closed (or an open) route.
    """

    onward_transitions = onward_transitions or static_map_transitions
    component = component or static_walkable_component
    approach = approach or transition_approach_position
    transitions = tuple(transitions)
    if next_map is None or after_map is None or next_map == after_map:
        return transitions
    try:
        onward = tuple(
            transition
            for transition in onward_transitions(next_map)
            if transition.destination is not None and transition.destination[0] == after_map
        )
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return transitions
    if not onward:
        return transitions

    def continues(transition) -> bool:
        destination = transition.destination
        if destination is None or destination[0] != next_map:
            return True
        reachable = component(next_map, destination[1])
        if not reachable:
            return True
        for exit_ in onward:
            places = {exit_.entry, approach(exit_), *getattr(exit_, "activation_locations", ())}
            if any(place in reachable for place in places if place is not None):
                return True
        return False

    kept = tuple(transition for transition in transitions if continues(transition))
    return kept or transitions
