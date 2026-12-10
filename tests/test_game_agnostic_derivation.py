"""Every supported game has a derived scene-battle artifact, and the loader serves the booted game's own (run 31: a boss roster came from a Hoenn-only table)."""

import os
from pathlib import Path

import pytest

from modules.local_settings import pret_source_tree
from modules.scene_battles import (
    EMERALD,
    FIRERED,
    GAMES,
    artifact_path,
    derive_scene_battles,
    detect_game,
    load_scene_battles,
    scene_battles_to_json,
)


@pytest.mark.parametrize("game", sorted(GAMES))
def test_every_game_has_an_artifact_whose_maps_all_resolve(game):
    scenes = load_scene_battles(game)
    assert scenes, f"no scene-battle artifact for {game}"
    assert {scene.game for scene in scenes} == {game}
    assert [scene.map_const for scene in scenes if scene.map_id is None] == []


def test_the_loader_serves_the_requested_games_own_map_ids():
    emerald = {scene.scene_id: scene.map_id for scene in load_scene_battles(EMERALD)}
    firered = {scene.scene_id: scene.map_id for scene in load_scene_battles(FIRERED)}
    assert not set(emerald) & set(firered)
    brock = next(scene for scene in load_scene_battles(FIRERED) if "PewterCity_Gym_EventScript_Brock" in scene.scripts)
    assert brock.map_id == (6, 2)
    assert [variant.trainer for variant in brock.variants] == ["TRAINER_LEADER_BROCK"]


def test_the_default_game_follows_the_booted_rom(monkeypatch):
    import modules.scene_battles as module

    monkeypatch.setattr(module, "active_game", lambda: FIRERED)
    assert load_scene_battles() is load_scene_battles(FIRERED)


@pytest.mark.parametrize(
    "game,variable,default",
    [
        (FIRERED, "POKEFIRERED_SOURCE", str(pret_source_tree("firered"))),
        (EMERALD, "POKEEMERALD_SOURCE", str(pret_source_tree("emerald"))),
    ],
)
def test_the_artifact_is_what_its_source_derives(game, variable, default):
    root = Path(os.environ.get(variable, default))
    if not (root / "data" / "maps").exists():
        pytest.skip(f"no {game} source tree (set {variable})")
    assert detect_game(root) == game
    assert artifact_path(game).read_text() == scene_battles_to_json(derive_scene_battles(root))


def test_firered_scenes_are_interaction_bindings_and_emerald_keeps_its_registry(monkeypatch):
    """Run 35: no trigger binding existed for Brock on FireRed, so the navigator had nothing to walk to."""

    from modules import scene_battles, trigger_bindings

    monkeypatch.setattr(scene_battles, "active_game", lambda: FIRERED)
    bindings = {binding.trigger_id: binding for binding in trigger_bindings.active_trigger_bindings()}
    brock = bindings["PewterCity_Gym_EventScript_Brock"]
    assert brock.map_id == (6, 2) and brock.script_symbol == "PewterCity_Gym_EventScript_Brock"
    monkeypatch.setattr(scene_battles, "active_game", lambda: EMERALD)
    assert trigger_bindings.active_trigger_bindings() is trigger_bindings.TRIGGER_BINDINGS
