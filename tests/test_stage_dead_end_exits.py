"""An exit that lands in a half of the next map with no road onward is not progress (run 154658: Route 104 <-> Petalburg Woods ping-pong)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules import exit_continuation as ec
from modules.nuzlocke import resource_runtime as rr

WOODS, ROUTE, RUSTBORO, GYM = (24, 11), (0, 19), (0, 3), (11, 3)
NORTH_LANDING = (ROUTE, (10, 30))
SOUTH_LANDING = (ROUTE, (10, 38))
TOWARD_RUSTBORO = SimpleNamespace(entry=(ROUTE, (10, 0)), destination=(RUSTBORO, (10, 40)), activation_locations=())


def exit_to_route(entry, landing):
    return SimpleNamespace(entry=(WOODS, entry), destination=landing, activation_locations=())


NORTH = exit_to_route((14, 5), NORTH_LANDING)
SOUTH = exit_to_route((16, 38), SOUTH_LANDING)


def components(map_id, start):
    # The north half reaches the Rustboro exit; the south half is a separate component.
    north = {(ROUTE, (10, y)) for y in range(0, 31)}
    south = {(ROUTE, (10, y)) for y in range(38, 45)}
    return frozenset(north if (map_id, start) in north else south)


def keep(transitions, final_map=GYM):
    route = SimpleNamespace(maps=(ROUTE, RUSTBORO, GYM))
    with patch.object(rr, "_rom_backed_encounter_route", return_value=route), patch.object(
        ec, "static_map_transitions", return_value=(TOWARD_RUSTBORO,)
    ), patch.object(ec, "static_walkable_component", side_effect=components), patch.object(
        ec, "transition_approach_position", side_effect=lambda t: t.entry
    ):
        return rr._stage_candidates_that_continue(transitions, ROUTE, final_map, graph=object())


def test_an_exit_into_a_dead_end_half_is_dropped():
    assert keep((SOUTH, NORTH)) == (NORTH,)


def test_every_exit_is_kept_when_none_continues():
    assert keep((SOUTH,)) == (SOUTH,)


def test_the_final_stage_keeps_every_exit():
    assert keep((SOUTH, NORTH), final_map=ROUTE) == (SOUTH, NORTH)
