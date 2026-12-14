"""Locked doors are derived for every supported game, by one scanner; the Viridian Gym door is a FireRed fact, found, not listed."""

import os
from pathlib import Path

import pytest

from modules.locked_doors import (
    artifact_path,
    derive_locked_tiles,
    load_locked_tiles,
    locked_tile_coordinates,
    locked_tiles_to_json,
)
from modules.scene_battles import EMERALD, FIRERED, SceneReader
from modules.local_settings import pret_source_tree

MAP_JSON = """{"id": "MAP_TESTVILLE", "name": "Testville", "object_events": [], "bg_events": [],
 "coord_events": [
  {"x": 3, "y": 4, "var": "VAR_TEST_DOOR", "var_value": "0", "script": "Test_EventScript_DoorLocked"},
  {"x": 5, "y": 6, "var": "VAR_TEST_SCENE", "var_value": "1", "script": "Test_EventScript_Scene"},
  {"x": 7, "y": 8, "var": "0", "script": "Test_EventScript_NoGuard"}]}"""
SCRIPTS = """Test_EventScript_DoorLocked::
	lockall
	textcolor NPC_TEXT_COLOR_NEUTRAL
	applymovement LOCALID_PLAYER, Common_Movement_WalkInPlaceFasterUp
	waitmovement 0
	msgbox Test_Text_Locked
	closemessage
	applymovement LOCALID_PLAYER, Test_Movement_Back
	waitmovement 0
	releaseall
	end

Test_EventScript_Scene::
	lockall
	msgbox Test_Text_Hello
	setflag FLAG_TEST_SEEN
	releaseall
	end

Test_EventScript_NoGuard::
	msgbox Test_Text_Locked
	end
"""


def test_a_guarded_coordinate_event_that_only_talks_and_pushes_back_is_a_locked_door(tmp_path):
    (tmp_path / "data" / "maps" / "Testville").mkdir(parents=True)
    (tmp_path / "data" / "scripts").mkdir()
    (tmp_path / "data" / "maps" / "Testville" / "map.json").write_text(MAP_JSON)
    (tmp_path / "data" / "scripts" / "t.inc").write_text(SCRIPTS)
    tiles = derive_locked_tiles(tmp_path, FIRERED)
    assert [(t.x, t.y, t.variable, t.operator, t.value) for t in tiles] == [
        (3, 4, "VAR_TEST_DOOR", "==", "0")
    ]  # the scene sets a flag; the unguarded one is no door


@pytest.mark.parametrize("game", [FIRERED, EMERALD])
def test_each_game_has_its_own_artifact_and_its_maps_resolve(game):
    tiles = load_locked_tiles(game)
    assert tiles and all(t.game == game and t.map_id is not None for t in tiles)


def test_the_viridian_gym_door_is_closed_until_its_scene_variable_changes():
    class Reader(SceneReader):
        def __init__(self, value):
            self.value = value

        def var(self, name):
            return self.value

    tiles = load_locked_tiles(FIRERED)
    gym = next(t for t in tiles if t.script == "ViridianCity_EventScript_GymDoorLocked")
    assert (gym.x, gym.y) == (36, 11)
    assert (gym.x, gym.y) in locked_tile_coordinates(gym.map_id, Reader(0), tiles)
    assert (gym.x, gym.y) not in locked_tile_coordinates(gym.map_id, Reader(1), tiles)
    assert (gym.x, gym.y) in locked_tile_coordinates(gym.map_id, SceneReader(), tiles)  # unknown keeps the door closed


@pytest.mark.parametrize(
    "game,variable,default",
    [
        (FIRERED, "POKEFIRERED_SOURCE", str(pret_source_tree("firered"))),
        (EMERALD, "POKEEMERALD_SOURCE", str(pret_source_tree("emerald"))),
    ],
)
def test_the_artifact_is_what_its_source_derives(game, variable, default):
    root = Path(os.environ.get(variable, default))
    if not (root / "data" / "maps").is_dir():
        pytest.skip(f"no {game} source tree (set {variable})")
    assert artifact_path(game).read_text() == locked_tiles_to_json(derive_locked_tiles(root, game))
