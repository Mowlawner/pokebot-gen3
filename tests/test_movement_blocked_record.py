"""``MOVEMENT_BLOCKED``: what the executor knows about a step that did not happen (run 24 logged four with no cause)."""

from types import SimpleNamespace

from modules.agent_control import AgentControlLoop
from modules.map_path import Direction
from modules.navigation import NavigationAction, NavigationActionType
from modules.overworld import MovementState, ObjectObservation, TileObservation

MAP = (24, 11)


def action(source=(22, 35), destination=(23, 35), direction=Direction.East, run=True):
    return NavigationAction(
        NavigationActionType.MOVE, direction, (MAP, source), (MAP, destination), transition_kind=None, run=run
    )


def tile(coordinate, blocked=False, elevation=3):
    return TileObservation(
        (MAP, coordinate), blocked, frozenset(), metatile_behavior=0, elevation=elevation, has_encounters=True
    )


class World:
    """The few observation members the record reads."""

    def __init__(self, objects=(), tiles=(), dynamic=frozenset(), static=frozenset()):
        self.map_id = MAP
        self.objects = tuple(objects)
        self._tiles = {t.location[1]: t for t in tiles}
        self.dynamic_blocked_coordinates = dynamic
        self.static_blocked_coordinates = static
        self.facing = Direction.East
        self.movement_state = MovementState.STANDING
        self.player_elevation = 3

    def tile_at(self, coordinate):
        return self._tiles.get(coordinate)


def record(world, move=None, final=True, learned=frozenset()):
    loop = SimpleNamespace(_locally_blocked_destinations=set(learned))
    return AgentControlLoop._blocked_move_evidence(loop, move or action(), world, final=final)


def npc(local_id, coordinate, movement="WANDER_AROUND", script="Boy2"):
    return ObjectObservation(
        local_id,
        (MAP, coordinate),
        script=script,
        movement_type=movement,
        movement_action="WALK_EAST",
        trainer_type=None,
    )


def test_an_npc_standing_on_the_destination_is_named():
    text = record(World(objects=[npc(7, (23, 35))], tiles=[tile((22, 35)), tile((23, 35))]))
    assert "object#7" in text.split("occupied_by=")[1].split(" in_dynamic")[0]
    assert "script='Boy2'" in text and "movement='WANDER_AROUND'" in text
    assert "in_dynamic_blocked=False" in text


def test_a_wall_is_told_apart_from_an_npc():
    text = record(World(tiles=[tile((22, 35)), tile((23, 35), blocked=True)]))
    assert "occupied_by=[]" in text and "blocked=True" in text


def test_a_runtime_blocked_tile_and_a_learned_block_are_reported_as_such():
    world = World(tiles=[tile((22, 35)), tile((23, 35))], dynamic=frozenset({(23, 35)}))
    text = record(world, learned={(MAP, (23, 35))})
    assert "in_dynamic_blocked=True" in text and "previously_learned_block=True" in text


def test_a_wandering_npc_beside_the_destination_is_listed_but_not_blamed():
    text = record(World(objects=[npc(9, (24, 35))], tiles=[tile((22, 35)), tile((23, 35))]))
    assert "occupied_by=[]" in text and "object#9@(24, 35)" in text


def test_an_elevation_difference_is_visible():
    text = record(World(tiles=[tile((22, 35), elevation=3), tile((23, 35), elevation=1)]))
    assert "source_elevation=3" in text and "elevation=1" in text


def test_the_retry_and_the_final_judgement_are_distinguished():
    world = World(tiles=[tile((22, 35)), tile((23, 35))])
    assert "final=False" in record(world, final=False) and "final=True" in record(world, final=True)


def test_an_unobserved_destination_tile_does_not_raise():
    assert "destination_tile=(unobserved)" in record(World(tiles=[tile((22, 35))]))
