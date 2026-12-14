from types import SimpleNamespace

from modules.map_path import Direction
from modules.nuzlocke.item_pickup_runtime import facing_inputs, stand_options


def grid(blocked=()):
    return {(x, y): SimpleNamespace(blocked=(x, y) in blocked) for x in range(10) for y in range(10)}


def test_a_blocked_item_tile_is_approached_from_each_walkable_neighbour_nearest_first():
    options = stand_options(grid(blocked={(5, 5), (5, 4)}), (5, 5), underfoot=False, start=(1, 5))
    assert [stand for stand, _ in options] == [(4, 5), (5, 6), (6, 5)]
    assert options[0][1] is Direction.East  # standing west of the item, facing east


def test_an_underfoot_item_is_picked_up_from_its_own_tile():
    assert stand_options(grid(), (3, 3), underfoot=True) == [((3, 3), None)]
    assert stand_options(grid(blocked={(3, 3)}), (3, 3), underfoot=True) == []


def test_turning_toward_a_blocked_tile_is_one_press_and_toward_a_walkable_tile_steps_away_and_back():
    assert facing_inputs(Direction.North, Direction.East, target_is_walkable=False) == [Direction.East]
    assert facing_inputs(Direction.North, Direction.East, target_is_walkable=True) == [Direction.West, Direction.East]
    assert facing_inputs(Direction.East, Direction.East, target_is_walkable=True) == []
    assert facing_inputs(Direction.East, None, target_is_walkable=True) == []


# --- the executor against a small simulated map (supervised run 130025: three PICKUP_TURN_FAILED / PICKUP_NOT_AT_TILE failures in Pewter) ---

import pytest

from modules.map_path import Direction as D
from modules.nuzlocke.item_pickup_runtime import execute_item_pickup, feeder_tile

_DELTAS = {D.North: (0, -1), D.East: (1, 0), D.South: (0, 1), D.West: (-1, 0)}
MAP = (3, 2)


class Sim:
    """An avatar on a grid. A press toward a different facing only turns (a tap), toward the facing it steps."""

    def __init__(self, walkable, start, item, stand_facing=D.East, step_away_works=True):
        self.walkable = set(walkable)
        self.at = start
        self.facing = D.South
        self.item = item
        self.taken = False
        self.moves = []
        self.arrive_facing = stand_facing
        self.step_away_works = step_away_works

    def tiles(self):
        return {
            (MAP, (x, y)): SimpleNamespace(blocked=(x, y) not in self.walkable) for x in range(12) for y in range(12)
        }

    def press(self, direction):
        self.moves.append(direction)
        if self.facing is not direction:
            self.facing = direction
            return
        dx, dy = _DELTAS[direction]
        target = (self.at[0] + dx, self.at[1] + dy)
        if target in self.walkable and target != self.item:
            self.at = target
        elif target == self.item and self.step_away_works:
            self.at = target


def run_pickup(sim, monkeypatch, pickup_id="MAP_PEWTER_CITY:hidden:6,3:ITEM_POKE_BALL"):
    import modules.agent_control as agent_control
    import modules.navigation as navigation
    import modules.nuzlocke.campaign_walk as campaign_walk

    pickup = SimpleNamespace(
        pickup_id=pickup_id,
        map_id=MAP,
        map_const="MAP_PEWTER_CITY",
        map_name="Pewter",
        kind="hidden",
        underfoot=False,
        x=sim.item[0],
        y=sim.item[1],
        flag="FLAG",
        item="Poké Ball",
        quantity=1,
    )

    def observe():
        return SimpleNamespace(
            overworld=SimpleNamespace(map_id=MAP, player_coordinates=sim.at, facing=sim.facing),
            interaction=SimpleNamespace(
                script_active=False, interaction_phase=SimpleNamespace(name="NONE"), controllable=True
            ),
        )

    class Executor:
        def execute(self, action, observation):
            if action.action_type is agent_control.AgentActionType.MOVE:
                sim.press(action.direction)
            elif action.action_type is agent_control.AgentActionType.INTERACT:
                dx, dy = _DELTAS[sim.facing]
                sim.taken = sim.taken or (sim.at[0] + dx, sim.at[1] + dy) == sim.item

    def walk(map_id, tile, **kwargs):
        sim.at = tile
        sim.facing = sim.arrive_facing
        yield

    monkeypatch.setattr(agent_control, "observe_agent", observe)
    monkeypatch.setattr(agent_control, "AgentActionExecutor", Executor)
    monkeypatch.setattr(
        navigation.NavigationWorld, "from_overworld", staticmethod(lambda _o: SimpleNamespace(tiles=sim.tiles()))
    )
    monkeypatch.setattr(navigation, "canonical_map_id", lambda value: tuple(value))
    monkeypatch.setattr(campaign_walk, "walk_to_tile", walk)
    for _ in execute_item_pickup(pickup, reader=SimpleNamespace(flag=lambda _f: sim.taken)):
        pass


def corridor(*extra):
    return {(6, 4), (6, 5), (5, 4), (7, 4), *extra}


def test_the_feeder_tile_is_the_one_behind_the_standing_tile_and_none_when_it_is_blocked():
    tiles = {(x, y): SimpleNamespace(blocked=False) for x in range(10) for y in range(10)}
    assert feeder_tile(tiles, (6, 4), D.North) == (6, 5)
    tiles[(6, 5)] = SimpleNamespace(blocked=True)
    assert feeder_tile(tiles, (6, 4), D.North) is None


def test_the_avatar_arrives_facing_the_item_and_never_has_to_turn_toward_a_walkable_item_tile(monkeypatch):
    # Item (6,3) is walkable; the avatar would arrive facing East if it walked to (6,4) directly, and one tap would only turn it.
    sim = Sim(corridor((6, 3)), (1, 1), (6, 3))
    run_pickup(sim, monkeypatch)
    assert sim.taken
    assert D.South not in sim.moves  # no step away from the item and back


def test_a_stand_that_cannot_be_faced_is_given_up_for_the_next_one(monkeypatch):
    # (6,4) cannot be fed (no tile behind it) and the avatar there only turns when stepping away; (5,3) can: it is faced from (4,3).
    sim = Sim({(6, 4), (5, 3), (4, 3), (6, 3)}, (1, 1), (6, 3), step_away_works=False)
    run_pickup(sim, monkeypatch)
    assert sim.taken


def test_every_stance_failure_raises_one_stable_message_so_the_repeat_counter_can_give_the_pickup_up(monkeypatch):
    messages = set()
    for facing in (D.East, D.West):
        sim = Sim({(6, 4), (6, 3)}, (1, 1), (6, 3), stand_facing=facing, step_away_works=False)
        with pytest.raises(RuntimeError) as failure:
            run_pickup(sim, monkeypatch)
        messages.add(str(failure.value))
    assert messages == {"PICKUP_STANCE_FAILED: MAP_PEWTER_CITY:hidden:6,3:ITEM_POKE_BALL"}
