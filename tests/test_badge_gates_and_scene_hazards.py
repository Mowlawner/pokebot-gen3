"""Badge guards are derived as flag-gated closed tiles, and coordinate-event scene battles are trainer hazards on their own tiles."""

from modules.locked_doors import LockedTile, derive_locked_tiles, load_locked_tiles, locked_tile_coordinates
from modules.scene_battles import FIRERED, SceneReader
from modules.trigger_bindings import _derived_scene_bindings, read_binding_guard_values, resolve_trigger_binding

MAP_JSON = """{"id": "MAP_GATEVILLE", "name": "Gateville", "object_events": [], "bg_events": [],
 "coord_events": [{"x": 2, "y": 3, "var": "VAR_GATE_SCENE", "var_value": "1", "script": "Gate_EventScript_CheckTrigger"}]}"""
SCRIPTS = """Gate_EventScript_CheckTrigger::
	lockall
	setvar VAR_TEMP_1, 2
	goto Gate_EventScript_Pick
	end

Gate_EventScript_Pick::
	switch VAR_TEMP_1
	case 1, Gate_EventScript_CheckOne
	case 2, Gate_EventScript_CheckTwo
	end

Gate_EventScript_CheckOne::
	goto_if_set FLAG_BADGE01_GET, Gate_EventScript_Open
	goto Gate_EventScript_Missing
	end

Gate_EventScript_CheckTwo::
	goto_if_set FLAG_BADGE02_GET, Gate_EventScript_Open
	goto Gate_EventScript_Missing
	end

Gate_EventScript_Missing::
	message Gate_Text_Missing
	waitmessage
	playse SE_BOO
	waitbuttonpress
	closemessage
	waitse
	applymovement LOCALID_PLAYER, Gate_Movement_Back
	waitmovement 0
	releaseall
	end

Gate_EventScript_Open::
	msgbox Gate_Text_Go
	copyvar VAR_GATE_SCENE, VAR_TEMP_1
	releaseall
	end
"""


class Reader(SceneReader):
    def __init__(self, scene, badge2):
        self.scene, self.badge2 = scene, badge2

    def var(self, name):
        return self.scene

    def flag(self, name):
        return self.badge2


def test_a_badge_guard_is_followed_through_its_switch_to_the_flag_it_checks(tmp_path):
    (tmp_path / "data" / "maps" / "Gateville").mkdir(parents=True)
    (tmp_path / "data" / "scripts").mkdir()
    (tmp_path / "data" / "maps" / "Gateville" / "map.json").write_text(MAP_JSON)
    (tmp_path / "data" / "scripts" / "g.inc").write_text(SCRIPTS)
    (tile,) = derive_locked_tiles(tmp_path, FIRERED)
    assert (tile.x, tile.y, tile.variable, tile.value, tile.unless_flag) == (
        2,
        3,
        "VAR_GATE_SCENE",
        "1",
        "FLAG_BADGE02_GET",
    )  # the case VAR_TEMP_1 picked, not the first


def test_a_flag_gated_tile_opens_when_the_flag_is_set_and_stays_closed_when_it_is_unknown():
    tile = LockedTile(
        "pokefirered",
        "r",
        "v",
        "MAP_ROUTE23",
        "Route23",
        13,
        149,
        "s",
        "VAR_MAP_SCENE_ROUTE23",
        "==",
        "1",
        "refusal",
        "FLAG_BADGE02_GET",
    )
    assert locked_tile_coordinates(tile.map_id, Reader(1, False), (tile,)) == {(13, 149)}
    assert locked_tile_coordinates(tile.map_id, Reader(1, True), (tile,)) == frozenset()
    assert locked_tile_coordinates(tile.map_id, Reader(1, None), (tile,)) == {(13, 149)}
    assert locked_tile_coordinates(tile.map_id, Reader(2, False), (tile,)) == frozenset()  # that guard's scene is over


def test_firered_route_23_and_the_route_22_gate_are_closed_without_badges():
    tiles = load_locked_tiles(FIRERED)
    by_map = {}
    for tile in tiles:
        by_map.setdefault(tile.map_const, []).append(tile)
    assert any(t.unless_flag == "FLAG_BADGE01_GET" for t in by_map["MAP_ROUTE22_NORTH_ENTRANCE"])
    assert {t.unless_flag for t in by_map["MAP_ROUTE23"]} == {f"FLAG_BADGE0{n}_GET" for n in range(2, 9)}


def test_a_firered_coordinate_scene_is_a_trainer_hazard_on_its_own_tiles_while_its_scene_is_live():
    bindings = _derived_scene_bindings("pokefirered")
    early = next(b for b in bindings if b.script_symbol.startswith("Route22_EventScript_EarlyRival"))
    assert early.hazard_kind == "trainer"
    assert early.guard_variable == "MAP_SCENE_ROUTE22" and early.guard_value == 1
    assert early.trigger_tiles == ((33, 4), (33, 5), (33, 6))
    live = resolve_trigger_binding(early, (), (40, 40), guard_values={"MAP_SCENE_ROUTE22": 1})
    assert live.static_available and live.hazard_tiles == early.trigger_tiles
    over = resolve_trigger_binding(early, (), (40, 40), guard_values={"MAP_SCENE_ROUTE22": 2})
    assert not over.static_available and over.hazard_tiles == ()
    unknown = resolve_trigger_binding(early, (), (40, 40), guard_values={"MAP_SCENE_ROUTE22": None})
    assert not unknown.static_available


def test_a_gym_leader_scene_is_an_interaction_not_a_hazard():
    brock = next(
        b for b in _derived_scene_bindings("pokefirered") if b.script_symbol == "PewterCity_Gym_EventScript_Brock"
    )
    assert brock.hazard_kind is None and brock.trigger_tiles == ()


def test_a_walk_may_cross_the_scene_trainer_it_names_and_no_other():
    from types import SimpleNamespace

    from modules.agent_control import AgentControlLoop

    def trigger(affordance, tiles):
        return SimpleNamespace(
            hazard_kind="trainer",
            kind="semantic_object",
            affordance_id=affordance,
            hazard_locations=frozenset(((1, 1), t) for t in tiles),
            activation_locations=frozenset(),
        )

    world = SimpleNamespace(map_id=(1, 1), triggers=(trigger("scene", [(5, 8), (6, 8)]), trigger("other", [(2, 2)])))
    assert AgentControlLoop._trainer_hazard_coordinates(world) == {((1, 1), (5, 8)), ((1, 1), (6, 8)), ((1, 1), (2, 2))}
    assert AgentControlLoop._trainer_hazard_coordinates(world, frozenset({"scene"})) == {((1, 1), (2, 2))}


def test_the_lab_rival_executor_takes_its_tile_and_trigger_from_the_derived_scene(monkeypatch):
    from modules.nuzlocke import frlg_scenes
    from modules.scene_battles import FIRERED
    from modules.trigger_bindings import _derived_scene_bindings

    bindings = _derived_scene_bindings(FIRERED)
    monkeypatch.setattr("modules.trigger_bindings.active_trigger_bindings", lambda: bindings)
    tile, owned = frlg_scenes._lab_rival_walk()
    assert tile == (6, 8) and owned == {frlg_scenes.LAB_RIVAL_SCENE_SCRIPT}


class _Trigger:
    def __init__(self, affordance_id, tiles, defeated=None):
        self.affordance_id = affordance_id
        self.hazard_kind = "trainer"
        self.kind = "trainer"
        self.hazard_locations = frozenset(tiles)
        self.activation_locations = frozenset()
        self.trainer_defeated = defeated


def _world(*triggers):
    from types import SimpleNamespace

    return SimpleNamespace(map_id=(0, 19), triggers=tuple(triggers))


def test_the_final_gate_follows_the_planners_avoid_list():
    """Run 45: staging narrowed its avoid list to the trainer it would engage, so the planner crossed a bystander's sight line; the final gate still
    refused every trainer's, and the loop replanned the same route for 15,000 frames."""

    from modules.agent_control import AgentControlLoop

    target = _Trigger("trainer:(0, 19):23", {((0, 19), (28, 16))})
    bystander = _Trigger("trainer:(0, 19):28", {((0, 19), (24, 67))})
    world = _world(target, bystander)
    assert ((0, 19), (24, 67)) in AgentControlLoop._trainer_hazard_coordinates(world)
    narrowed = AgentControlLoop._trainer_hazard_coordinates(world, frozenset(), frozenset({"trainer:(0, 19):23"}))
    assert narrowed == {((0, 19), (28, 16))}


def test_a_beaten_trainer_is_no_hazard_at_the_final_gate():
    from modules.agent_control import AgentControlLoop

    beaten = _Trigger("trainer:(0, 19):28", {((0, 19), (24, 67))}, defeated=True)
    assert AgentControlLoop._trainer_hazard_coordinates(_world(beaten)) == set()
