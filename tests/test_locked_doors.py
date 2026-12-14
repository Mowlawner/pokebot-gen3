"""Doors the ROM refuses while a variable holds are derived from the source and closed in the static model (live run 42).

The Petalburg Gym's trainer rooms hang off two door tiles whose scripts refuse until VAR_PETALBURG_GYM_STATE >= 6; the static map showed
the tiles and their warps as walkable, so the funding search ranked the gym's trainers as reachable at the start of the game.
"""

import json
from types import SimpleNamespace

import pytest

from modules import locked_doors
from modules.locked_doors import (
    ARTIFACT,
    LockedTile,
    derive_locked_tiles,
    load_locked_tiles,
    locked_tile_coordinates,
    locked_tiles_from_json,
    locked_tiles_to_json,
)
from modules.scene_battles import SceneReader
from modules.local_settings import pret_source_tree

GYM = "MAP_PETALBURG_CITY_GYM"


class Reader(SceneReader):
    def __init__(self, **variables):
        self.variables = variables

    def var(self, name):
        return self.variables.get(name.removeprefix("VAR_"))


SCRIPTS = """\
Test_Gym_EventScript_SpeedRoomDoor::
	lockall
	goto_if_lt VAR_TEST_GYM_STATE, 6, Test_Gym_EventScript_DoorLocked
	msgbox Test_Gym_Text_Enter, MSGBOX_YESNO
	warpdoor MAP_TEST_GYM, 1, 2
	end

Test_Gym_EventScript_DoorLocked::
	msgbox Test_Gym_Text_Locked, MSGBOX_DEFAULT
	releaseall
	end

Test_Gym_EventScript_Sign::
	msgbox Test_Gym_Text_Sign, MSGBOX_SIGN
	end

Test_Gym_EventScript_Scene::
	lockall
	goto_if_lt VAR_TEST_GYM_STATE, 6, Test_Gym_EventScript_WalkAway
	end

Test_Gym_EventScript_WalkAway::
	applymovement 1, Test_Gym_Movement_Away
	waitmovement 0
	releaseall
	end

Test_Gym_EventScript_TempScratch::
	lockall
	goto_if_lt VAR_0x8005, 1, Test_Gym_EventScript_DoorLocked
	end
"""


@pytest.fixture
def source(tmp_path):
    maps = tmp_path / "data" / "maps" / "TestGym"
    maps.mkdir(parents=True)
    (tmp_path / "data" / "scripts").mkdir()
    (maps / "scripts.inc").write_text(SCRIPTS)
    events = [
        {"type": "sign", "x": 1, "y": 5, "script": "Test_Gym_EventScript_SpeedRoomDoor"},
        {"type": "sign", "x": 2, "y": 5, "script": "Test_Gym_EventScript_Sign"},
        {"type": "sign", "x": 3, "y": 5, "script": "Test_Gym_EventScript_Scene"},
        {"type": "sign", "x": 4, "y": 5, "script": "Test_Gym_EventScript_TempScratch"},
    ]
    (maps / "map.json").write_text(json.dumps({"id": GYM, "name": "TestGym", "bg_events": events}))
    return tmp_path


def test_a_bg_script_that_only_refuses_while_a_variable_holds_is_a_locked_tile(source):
    tiles = derive_locked_tiles(source)
    assert [(tile.x, tile.y, tile.variable, tile.operator, tile.value) for tile in tiles] == [
        (1, 5, "VAR_TEST_GYM_STATE", "<", "6")
    ]
    assert (
        tiles[0].game == "pokeemerald" and tiles[0].scanner_version and tiles[0].refusal_script.endswith("DoorLocked")
    )


def test_a_sign_a_walking_scene_and_a_scratch_variable_are_not_doors(source):
    positions = {(tile.x, tile.y) for tile in derive_locked_tiles(source)}
    assert positions.isdisjoint({(2, 5), (3, 5), (4, 5)})


def _tile():
    return LockedTile(
        "pokeemerald",
        "rev",
        "v",
        GYM,
        "PetalburgCity_Gym",
        7,
        105,
        "script",
        "VAR_PETALBURG_GYM_STATE",
        "<",
        "6",
        "refusal",
    )


def test_the_door_is_closed_below_the_threshold_open_at_it_and_closed_when_unreadable():
    tiles = (_tile(),)
    assert locked_tile_coordinates((8, 1), Reader(PETALBURG_GYM_STATE=2), tiles) == {(7, 105)}
    assert locked_tile_coordinates((8, 1), Reader(PETALBURG_GYM_STATE=6), tiles) == frozenset()
    assert locked_tile_coordinates((8, 1), Reader(PETALBURG_GYM_STATE=8), tiles) == frozenset()
    assert locked_tile_coordinates((8, 1), Reader(), tiles) == {(7, 105)}  # unknown is never an open door
    assert locked_tile_coordinates((0, 9), Reader(PETALBURG_GYM_STATE=2), tiles) == frozenset()  # another map


def test_the_artifact_round_trips_and_names_the_gym_doors():
    tiles = load_locked_tiles()
    assert locked_tiles_from_json(locked_tiles_to_json(tiles)) == tiles
    gym = {(tile.x, tile.y, tile.variable, tile.operator, tile.value) for tile in tiles if tile.map_const == GYM}
    assert gym == {(1, 105, "VAR_PETALBURG_GYM_STATE", "<", "6"), (7, 105, "VAR_PETALBURG_GYM_STATE", "<", "6")}
    assert all(tile.game == "pokeemerald" and tile.source_revision and tile.scanner_version for tile in tiles)


def test_the_static_obstacle_function_carries_the_locked_doors(monkeypatch):
    from modules import overworld
    from modules.scene_battles import LiveSceneReader

    metadata = SimpleNamespace(objects=())
    monkeypatch.setattr(LiveSceneReader, "var", lambda self, name: 2)
    assert {(1, 105), (7, 105)} <= overworld.static_blocked_object_coordinates((8, 1), metadata)
    monkeypatch.setattr(LiveSceneReader, "var", lambda self, name: 6)
    assert overworld.static_blocked_object_coordinates((8, 1), metadata) == frozenset()


def test_the_artifact_is_what_the_source_derives():
    import os
    from pathlib import Path

    root = Path(str(pret_source_tree("emerald")))
    if not (root / "data" / "maps" / "PetalburgCity_Gym" / "scripts.inc").exists():
        pytest.skip("the pret source tree is not available (see the pret-scan-tree note)")
    fresh = derive_locked_tiles(root)
    stored = load_locked_tiles()
    assert [(t.map_const, t.x, t.y, t.script, t.variable, t.operator, t.value) for t in fresh] == [
        (t.map_const, t.x, t.y, t.script, t.variable, t.operator, t.value) for t in stored
    ]
