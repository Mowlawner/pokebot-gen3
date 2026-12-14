import json
from types import SimpleNamespace

from modules.nuzlocke.scripted_battle_scan import format_report, scan


def build_tree(root):
    maps = root / "data" / "maps" / "TestWoods"
    maps.mkdir(parents=True)
    (root / "data" / "scripts").mkdir(parents=True)
    (maps / "map.json").write_text(
        json.dumps(
            {
                "id": "MAP_TEST_WOODS",
                "name": "TestWoods",
                "coord_events": [{"type": "trigger", "x": 1, "y": 2, "script": "TestWoods_EventScript_Scene"}],
                "bg_events": [],
                "object_events": [
                    {"trainer_type": "TRAINER_TYPE_NORMAL", "script": "TestWoods_EventScript_Sightline"},
                    {"trainer_type": "TRAINER_TYPE_NONE", "script": "TestWoods_EventScript_Leader"},
                    {"trainer_type": "TRAINER_TYPE_NONE", "script": "TestWoods_EventScript_Villager"},
                ],
            }
        )
    )
    (maps / "scripts.inc").write_text(
        "TestWoods_EventScript_Scene::\n"
        "\tlockall\n"
        "\tcall TestWoods_EventScript_Intro\n"
        "\treleaseall\n"
        "\tend\n\n"
        "TestWoods_EventScript_Intro::\n"
        "\ttrainerbattle_no_intro TRAINER_GRUNT_TEST, TestWoods_Text_Defeat\n"
        "\tsetvar VAR_TEST_WOODS_STATE, 1\n"
        "\treturn\n\n"
        "TestWoods_EventScript_Sightline::\n"
        "\ttrainerbattle_single TRAINER_SIGHT, Text_A, Text_B\n"
        "\tend\n\n"
        "TestWoods_EventScript_Leader::\n"
        "\ttrainerbattle_single TRAINER_LEADER, Text_A, Text_B, TestWoods_EventScript_After\n"
        "\tend\n\n"
        "TestWoods_EventScript_After::\n"
        "\tsetflag FLAG_BADGE01_GET\n"
        "\tend\n\n"
        "TestWoods_EventScript_Villager::\n"
        "\tmsgbox Text_Hello\n"
        "\tend\n"
    )


def test_scripted_battles_are_found_through_calls_and_continuations(tmp_path):
    build_tree(tmp_path)
    known = [
        SimpleNamespace(
            script_symbol="TestWoods_EventScript_Scene", alternate_script_symbols=(), checkpoint_id="test:grunt"
        )
    ]
    battles = scan(tmp_path, known)
    by_script = {item.entry_script: item for item in battles}
    assert set(by_script) == {"TestWoods_EventScript_Scene", "TestWoods_EventScript_Leader"}
    scene = by_script["TestWoods_EventScript_Scene"]
    assert scene.trainers == ("TRAINER_GRUNT_TEST",) and scene.sets == ("setvar VAR_TEST_WOODS_STATE",)
    assert scene.covered_by == "test:grunt" and scene.event == "coord_event"
    leader = by_script["TestWoods_EventScript_Leader"]
    assert leader.covered_by is None and leader.event == "object_event" and leader.sets == ("setflag FLAG_BADGE01_GET",)


def test_sight_line_trainers_and_plain_npcs_are_not_reported_and_the_report_is_stable(tmp_path):
    build_tree(tmp_path)
    first = format_report(scan(tmp_path))
    second = format_report(scan(tmp_path))
    assert first == second  # deterministic output regardless of filesystem order
    assert "TRAINER_SIGHT" not in first and "Villager" not in first and "NOT COVERED" in first


def test_the_done_switch_is_what_the_script_tests_before_the_fight_and_sets_after_it(tmp_path):
    maps = tmp_path / "data" / "maps" / "TestGym"
    maps.mkdir(parents=True)
    (tmp_path / "data" / "scripts").mkdir(parents=True)
    (maps / "map.json").write_text(
        json.dumps(
            {
                "id": "MAP_TEST_GYM",
                "name": "TestGym",
                "coord_events": [],
                "bg_events": [],
                "object_events": [{"trainer_type": "TRAINER_TYPE_NONE", "script": "TestGym_EventScript_Leader"}],
            }
        )
    )
    (maps / "scripts.inc").write_text(
        "TestGym_EventScript_Leader::\n"
        "\tgoto_if_set FLAG_DEFEATED_TEST_GYM, TestGym_EventScript_Done\n"
        "\tgoto_if_eq VAR_RESULT, 1, TestGym_EventScript_Done\n"
        "\ttrainerbattle_single TRAINER_LEADER, Text_A, Text_B, TestGym_EventScript_Won\n"
        "\tend\n\n"
        "TestGym_EventScript_Won::\n"
        "\tsetvar VAR_RESULT, 2\n"
        "\tsetflag FLAG_DEFEATED_TEST_GYM\n"
        "\tsetflag FLAG_BADGE99_GET\n"
        "\tend\n\n"
        "TestGym_EventScript_Done::\n"
        "\tend\n"
    )
    (battle,) = scan(tmp_path)
    assert battle.guards == ("FLAG_DEFEATED_TEST_GYM",)  # scratch VAR_RESULT is not evidence
    assert battle.sets_after_battle == ("setflag FLAG_DEFEATED_TEST_GYM", "setflag FLAG_BADGE99_GET")
    assert battle.completion_candidates == ("FLAG_DEFEATED_TEST_GYM",)
