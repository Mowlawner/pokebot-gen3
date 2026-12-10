import json

from modules.nuzlocke.requirement_graph import (
    cut_maps,
    detour_maps,
    explain,
    load,
    producers_of,
    script_effects,
    shortest_path,
)


def write_map(root, name, map_id, *, connections=(), warps=(), coords=(), objects=(), scripts=""):
    folder = root / "data" / "maps" / name
    folder.mkdir(parents=True)
    (folder / "map.json").write_text(
        json.dumps(
            {
                "id": map_id,
                "name": name,
                "connections": [{"map": target, "direction": "up"} for target in connections] or None,
                "warp_events": [{"dest_map": target, "dest_warp_id": str(index)} for target, index in warps],
                "coord_events": coords,
                "bg_events": [],
                "object_events": objects,
            }
        )
    )
    (folder / "scripts.inc").write_text(scripts)


def build(root):
    (root / "data" / "scripts").mkdir(parents=True)
    write_map(root, "Start", "MAP_START", connections=["MAP_ROUTE"], scripts="")
    write_map(
        root,
        "Route",
        "MAP_ROUTE",
        connections=["MAP_START", "MAP_TOWN"],
        warps=[("MAP_PASS", 0), ("MAP_PASS", 1)],
        coords=[
            {
                "type": "trigger",
                "x": 1,
                "y": 1,
                "var": "VAR_ROUTE_STATE",
                "var_value": "0",
                "script": "Route_EventScript_Blocked",
            }
        ],
        scripts=(
            "Route_EventScript_Blocked::\n\tlockall\n\tapplymovement LOCALID_PLAYER, Route_Movement_Back\n\twaitmovement 0\n\treleaseall\n\tend\n"
        ),
    )
    write_map(
        root,
        "Pass",
        "MAP_PASS",
        warps=[("MAP_ROUTE", 0), ("MAP_ROUTE", 1)],
        coords=[
            {
                "type": "trigger",
                "x": 2,
                "y": 2,
                "var": "VAR_PASS_STATE",
                "var_value": "0",
                "script": "Pass_EventScript_Scene",
            }
        ],
        scripts="Pass_EventScript_Scene::\n\ttrainerbattle_no_intro TRAINER_GRUNT, Pass_Text\n\tsetvar VAR_PASS_STATE, 1\n\tend\n",
    )
    write_map(
        root,
        "Town",
        "MAP_TOWN",
        connections=["MAP_ROUTE"],
        warps=[("MAP_LAB", 0), ("MAP_GYM", 0)],
        scripts="",
    )
    write_map(
        root,
        "Lab",
        "MAP_LAB",
        warps=[("MAP_TOWN", 0)],
        objects=[{"trainer_type": "TRAINER_TYPE_NONE", "script": "Lab_EventScript_Aide"}],
        scripts=(
            "Lab_EventScript_Aide::\n\tgoto_if_eq VAR_LAB_STATE, 4, Lab_EventScript_Give\n\tend\n\n"
            "Lab_EventScript_Give::\n\tsetvar VAR_ROUTE_STATE, 1\n\tend\n"
        ),
    )
    write_map(
        root,
        "Gym",
        "MAP_GYM",
        warps=[("MAP_TOWN", 1)],
        objects=[{"trainer_type": "TRAINER_TYPE_NONE", "script": "Gym_EventScript_Leader"}],
        scripts="Gym_EventScript_Leader::\n\ttrainerbattle_single TRAINER_LEADER, A, B, Gym_EventScript_Won\n\tend\n\nGym_EventScript_Won::\n\tsetflag FLAG_DEFEATED_GYM\n\tend\n",
    )
    write_map(
        root,
        "Rival",
        "MAP_RIVAL_ROUTE",
        connections=["MAP_START"],
        objects=[{"trainer_type": "TRAINER_TYPE_NONE", "script": "Rival_EventScript_Fight"}],
        scripts="Rival_EventScript_Fight::\n\ttrainerbattle_no_intro TRAINER_RIVAL, Rival_Text\n\tsetvar VAR_LAB_STATE, 4\n\tend\n",
    )


def test_script_effects_follow_calls_and_find_battles_and_state(tmp_path):
    build(tmp_path)
    model = load(tmp_path)
    by_script = {entry.script: entry for entry in model.entries}
    assert by_script["Pass_EventScript_Scene"].effects.battles == ("TRAINER_GRUNT",)
    assert by_script["Gym_EventScript_Leader"].effects.sets == (("setflag", "FLAG_DEFEATED_GYM", None),)
    assert by_script["Route_EventScript_Blocked"].effects.pushes_player_back
    assert not by_script["Pass_EventScript_Scene"].effects.pushes_player_back


def test_route_cut_maps_and_pass_through_detours(tmp_path):
    build(tmp_path)
    model = load(tmp_path)
    assert shortest_path(model, "MAP_START", "MAP_GYM") == ["MAP_START", "MAP_ROUTE", "MAP_TOWN", "MAP_GYM"]
    assert cut_maps(model, "MAP_START", "MAP_GYM") == ["MAP_ROUTE", "MAP_TOWN"]
    # The pass-through map has two warps back onto the route; a building's single door would not count.
    assert detour_maps(model, shortest_path(model, "MAP_START", "MAP_GYM")) == [("MAP_ROUTE", "MAP_PASS")]


def test_the_report_chains_a_blocker_to_its_producer_and_the_battle_that_gates_it(tmp_path):
    build(tmp_path)
    model = load(tmp_path)
    assert [entry.script for entry in producers_of(model, "VAR_ROUTE_STATE", not_value="0")] == ["Lab_EventScript_Aide"]
    text = "\n".join(explain(model, "MAP_START", "MAP_GYM", "Gym_EventScript_Leader"))
    assert "BLOCKER on ROUTE: Blocked while VAR_ROUTE_STATE == 0" in text
    assert "VAR_ROUTE_STATE leaves 0 via LAB:Lab_EventScript_Aide" in text
    assert "DETOUR" in text and "TRAINER_GRUNT" in text  # the pass-through scene is reported, not called mandatory
    assert "TARGET GYM:Gym_EventScript_Leader: battles TRAINER_LEADER; sets FLAG_DEFEATED_GYM" in text


def test_the_report_is_deterministic(tmp_path):
    build(tmp_path)
    assert explain(load(tmp_path), "MAP_START", "MAP_GYM") == explain(load(tmp_path), "MAP_START", "MAP_GYM")
