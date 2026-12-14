"""Scene battles are derived from the game's scripts, and match what used to be listed by hand (registry, trigger bindings, tables)."""

import json
import os
from pathlib import Path

import pytest

from modules.local_settings import pret_source_tree
from modules.scene_battles import (
    derive_scene_battles,
    load_scene_battles,
    scene_battles_from_json,
    scene_battles_to_json,
)

PRET = Path(str(pret_source_tree("emerald")))


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def tiny_tree(tmp_path):
    write(
        tmp_path / "include/constants/opponents.h",
        "#define TRAINER_NONE 0\n#define TRAINER_A_MALE 11\n#define TRAINER_A_FEMALE 12\n#define TRAINER_GRUNT 20\n",
    )
    write(
        tmp_path / "data/maps/Town/map.json",
        json.dumps(
            {
                "id": "MAP_TOWN",
                "name": "Town",
                "object_events": [
                    {
                        "local_id": "LOCALID_RIVAL",
                        "x": 4,
                        "y": 5,
                        "script": "Town_EventScript_Rival",
                        "flag": "FLAG_HIDE_RIVAL",
                        "trainer_type": "TRAINER_TYPE_NONE",
                    },
                    {
                        "local_id": "LOCALID_SEES",
                        "x": 1,
                        "y": 1,
                        "script": "Town_EventScript_Sees",
                        "flag": "0",
                        "trainer_type": "TRAINER_TYPE_NORMAL",
                    },
                ],
                "coord_events": [
                    {
                        "type": "trigger",
                        "x": 7,
                        "y": 8,
                        "var": "VAR_TOWN_STATE",
                        "var_value": "0",
                        "script": "Town_EventScript_Left",
                    },
                    {
                        "type": "trigger",
                        "x": 8,
                        "y": 8,
                        "var": "VAR_TOWN_STATE",
                        "var_value": "0",
                        "script": "Town_EventScript_Right",
                    },
                ],
                "bg_events": [],
            }
        ),
    )
    write(
        tmp_path / "data/maps/Town/scripts.inc",
        """Town_EventScript_Rival::
	lockall
	checkplayergender
	goto_if_eq VAR_RESULT, MALE, Town_EventScript_RivalA
	goto_if_eq VAR_RESULT, FEMALE, Town_EventScript_RivalB
	end

Town_EventScript_RivalA::
	msgbox Text, MSGBOX_DEFAULT
	switch VAR_STARTER_MON
	case 0, Town_EventScript_BattleA
	end

Town_EventScript_RivalB::
	goto Town_EventScript_RivalA

Town_EventScript_BattleA::
	trainerbattle_no_intro TRAINER_A_MALE, Town_Text_Defeated
	setflag FLAG_DEFEATED_RIVAL
	goto Town_EventScript_Rival

Town_EventScript_Sees::
	trainerbattle_single TRAINER_A_FEMALE, Text, Text

Town_EventScript_Left::
	goto Town_EventScript_Grunt

Town_EventScript_Right::
	goto Town_EventScript_Grunt

Town_EventScript_Grunt::
	msgbox Text, MSGBOX_DEFAULT
	trainerbattle_no_intro TRAINER_GRUNT, Town_Text_GruntDefeated
	setvar VAR_TOWN_STATE, 1
	end
""",
    )
    return tmp_path


def test_events_reaching_the_same_trainers_are_one_scene_and_branches_keep_their_conditions(tiny_tree):
    scenes = {scene.events[0].script: scene for scene in derive_scene_battles(tiny_tree)}
    assert set(scenes) == {
        "Town_EventScript_Rival",
        "Town_EventScript_Left",
    }  # the sight-line trainer is derived elsewhere
    rival = scenes["Town_EventScript_Rival"]
    assert rival.events[0].hide_flag == "FLAG_HIDE_RIVAL" and rival.events[0].local_number == 1
    assert {(v.trainer, v.trainer_id) for v in rival.variants} == {("TRAINER_A_MALE", 11)}
    assert all(
        ("player_gender", "==", "MALE") in v.conditions or ("player_gender", "==", "FEMALE") in v.conditions
        for v in rival.variants
    )
    assert any(("VAR_STARTER_MON", "==", "0") in v.conditions for v in rival.variants)
    assert "setflag FLAG_DEFEATED_RIVAL" in rival.sets_after_battle
    woods = scenes["Town_EventScript_Left"]
    assert [(e.x, e.y, e.guard_variable, e.guard_value) for e in woods.events] == [
        (7, 8, "VAR_TOWN_STATE", "0"),
        (8, 8, "VAR_TOWN_STATE", "0"),
    ]
    assert woods.variants[0].defeat_flag == 0x500 + 20
    assert woods.sets_after_battle == ("setvar VAR_TOWN_STATE",)


def test_a_script_that_loops_back_does_not_loop_forever_and_the_result_is_deterministic(tiny_tree):
    first = derive_scene_battles(tiny_tree)
    assert scene_battles_to_json(first) == scene_battles_to_json(derive_scene_battles(tiny_tree))
    assert scene_battles_from_json(scene_battles_to_json(first)) == first


# --- the checked-in artifact (no source tree needed) ---------------------------------------------------------------------------


def scene(script):
    return next(item for item in load_scene_battles("pokeemerald") if script in item.scripts)


def test_the_artifact_names_where_it_came_from():
    scenes = load_scene_battles("pokeemerald")
    assert scenes and {s.game for s in scenes} == {"pokeemerald"} and all(len(s.source_revision) >= 12 for s in scenes)


def test_the_rival_scene_has_one_variant_per_gender_and_starter():
    rival = scene("Route103_EventScript_Rival")
    assert (
        rival.map_id == (0, 18)
        and rival.events[0].hide_flag == "FLAG_HIDE_ROUTE_103_RIVAL"
        and rival.events[0].local_number == 2
    )
    chosen = {
        (
            dict((c[0], c[2]) for c in v.conditions)["player_gender"],
            dict((c[0], c[2]) for c in v.conditions)["VAR_STARTER_MON"],
        ): v.trainer
        for v in rival.variants
    }
    assert (
        len(chosen) == 6
        and chosen[("MALE", "0")] == "TRAINER_MAY_ROUTE_103_TREECKO"
        and chosen[("FEMALE", "2")] == "TRAINER_BRENDAN_ROUTE_103_MUDKIP"
    )
    assert {v.defeat_flag for v in rival.variants} == {0x500 + v.trainer_id for v in rival.variants}


def test_the_woods_scene_is_two_coordinate_tiles_guarded_by_the_scene_variable():
    woods = scene("PetalburgWoods_EventScript_DevonResearcherLeft")
    assert woods.map_id == (24, 11)
    assert [(e.x, e.y) for e in woods.events] == [(26, 23), (27, 23)]
    assert {(e.guard_variable, e.guard_value) for e in woods.events} == {("VAR_PETALBURG_WOODS_STATE", "0")}
    assert [v.trainer for v in woods.variants] == ["TRAINER_GRUNT_PETALBURG_WOODS"]


def test_the_rusturf_scene_is_an_object_hidden_by_its_flag():
    rusturf = scene("RusturfTunnel_EventScript_Grunt")
    assert rusturf.map_id == (24, 4) and rusturf.events[0].hide_flag == "FLAG_HIDE_RUSTURF_TUNNEL_AQUA_GRUNT"
    assert [v.trainer for v in rusturf.variants] == ["TRAINER_GRUNT_RUSTURF_TUNNEL"]


def test_the_scenes_the_registry_never_listed_are_found_too():
    """The hand-written list had three; the source has the Route 104 rival, Roxanne, Maxie, Steven and the rest."""

    scripts = {script for item in load_scene_battles("pokeemerald") for script in item.scripts}
    assert {
        "Route104_EventScript_Rival",
        "RustboroCity_Gym_EventScript_Roxanne",
        "MeteorFalls_StevensCave_EventScript_Steven",
    } <= scripts


# --- parity with what was listed by hand ------------------------------------------------------------------------------------


def test_every_registered_story_battle_is_derived_with_the_same_map_and_scripts():
    from modules.trainer_checkpoints import KNOWN_TRAINER_CHECKPOINTS

    for checkpoint in KNOWN_TRAINER_CHECKPOINTS:
        if checkpoint.source != "rom_script":
            continue
        symbols = {
            checkpoint.script_symbol,
            *checkpoint.alternate_script_symbols,
            *(s for _, s in checkpoint.battle_script_symbols_by_context),
        }
        derived = [s for s in load_scene_battles("pokeemerald") if s.map_id == checkpoint.map_id]
        assert derived, f"{checkpoint.checkpoint_id}: no derived scene on its map"
        reachable = {script for s in derived for script in s.scripts}
        assert reachable & symbols or any(
            symbol.startswith(tuple(script.rsplit("_", 1)[0] for script in reachable)) for symbol in symbols
        ), checkpoint.checkpoint_id


def test_the_starter_and_gender_table_is_what_the_conditions_say():
    """``battle_script_symbols_by_context`` (hand-written) keyed ``male:Treecko`` must agree with the derived conditions."""

    from modules.trainer_checkpoints import ROUTE103_INTRO_RIVAL

    starters = {"Treecko": "0", "Torchic": "1", "Mudkip": "2"}
    derived = {
        (
            dict((c[0], c[2]) for c in v.conditions)["player_gender"].lower(),
            dict((c[0], c[2]) for c in v.conditions)["VAR_STARTER_MON"],
        ): v.trainer
        for v in scene("Route103_EventScript_Rival").variants
    }
    for context_key, symbol in ROUTE103_INTRO_RIVAL.battle_script_symbols_by_context:
        gender, starter = context_key.split(":")
        trainer = derived[(gender, starters[starter])]
        assert trainer.removeprefix("TRAINER_").split("_ROUTE_103_")[0].lower() in symbol.lower()
        assert trainer.rsplit("_", 1)[1].lower() in symbol.lower()


def test_the_rival_binding_matches_the_derived_object():
    from modules.trigger_bindings import TRIGGER_BINDINGS

    binding = next(b for b in TRIGGER_BINDINGS if b.trigger_id == "introductory_rival")
    rival = scene("Route103_EventScript_Rival")
    assert (
        binding.map_id == rival.map_id
        and binding.local_id == rival.events[0].local_number
        and binding.script_symbol == rival.events[0].script
    )


# --- freshness ---------------------------------------------------------------------------------------------------------------


@pytest.mark.skipif(not (PRET / "data" / "maps").exists(), reason="no pokeemerald source tree (set POKEEMERALD_SOURCE)")
def test_the_artifact_is_what_the_source_derives():
    """Regenerate with ``python tools/derive_scene_battles.py <tree> --write`` when the source or the scanner changes."""

    fresh = derive_scene_battles(PRET)
    stored = load_scene_battles("pokeemerald")
    # Compare the derived content; the revision is provenance and is allowed to differ when the tree has been updated without a change.
    strip = lambda scenes: tuple(scene_battles_to_json((s,)) for s in scenes)  # noqa: E731
    if {s.source_revision for s in fresh} == {s.source_revision for s in stored}:
        assert strip(fresh) == strip(stored)
    else:
        assert [(s.scene_id, s.variants, s.events) for s in fresh] == [
            (s.scene_id, s.variants, s.events) for s in stored
        ]


# --- stage B: live state -------------------------------------------------------------------------------------------------------

from modules.scene_battles import (
    SceneReader,
    condition_holds,
    event_startable,
    resolve_variants,
    scene_status,
)  # noqa: E402


class FakeReader(SceneReader):
    def __init__(self, *, gender=None, variables=None, flags=None, numbers=None):
        self._gender, self._vars, self._flags, self._numbers = gender, variables or {}, flags or {}, numbers or {}

    def gender(self):
        return self._gender

    def var(self, name):
        return self._vars.get(name.removeprefix("VAR_"))

    def flag(self, name):
        return self._flags.get(name.removeprefix("FLAG_"))

    def flag_number(self, number):
        return self._numbers.get(number)


def test_the_rival_variant_is_chosen_from_gender_and_starter():
    rival = scene("Route103_EventScript_Rival")
    chosen = resolve_variants(rival, FakeReader(gender="MALE", variables={"STARTER_MON": 0}))
    assert [v.trainer for v in chosen] == ["TRAINER_MAY_ROUTE_103_TREECKO"]
    chosen = resolve_variants(rival, FakeReader(gender="FEMALE", variables={"STARTER_MON": 2}))
    assert [v.trainer for v in chosen] == ["TRAINER_BRENDAN_ROUTE_103_MUDKIP"]


def test_an_unreadable_condition_keeps_every_variant_it_could_select():
    rival = scene("Route103_EventScript_Rival")
    assert len(resolve_variants(rival, FakeReader())) == 6  # nothing readable: nothing ruled out
    assert len(resolve_variants(rival, FakeReader(gender="MALE"))) == 3  # the starter is unknown: three remain


def test_script_scratch_conditions_are_unknown_not_false():
    assert condition_holds(("VAR_RESULT", "==", "YES"), FakeReader(variables={"RESULT": 0})) is None
    assert condition_holds(("VAR_0x8004", "==", "1"), FakeReader()) is None


def test_a_coordinate_event_fires_only_while_its_variable_has_the_value():
    woods = scene("PetalburgWoods_EventScript_DevonResearcherLeft")
    event = woods.events[0]
    assert event_startable(event, FakeReader(variables={"PETALBURG_WOODS_STATE": 0})) is True
    assert event_startable(event, FakeReader(variables={"PETALBURG_WOODS_STATE": 1})) is False
    assert event_startable(event, FakeReader()) is None


def test_an_object_scene_can_start_only_while_its_hide_flag_is_clear():
    rusturf = scene("RusturfTunnel_EventScript_Grunt")
    assert event_startable(rusturf.events[0], FakeReader(flags={"HIDE_RUSTURF_TUNNEL_AQUA_GRUNT": False})) is True
    assert event_startable(rusturf.events[0], FakeReader(flags={"HIDE_RUSTURF_TUNNEL_AQUA_GRUNT": True})) is False


def test_a_scene_is_cleared_when_the_battles_defeat_flag_is_set():
    rusturf = scene("RusturfTunnel_EventScript_Grunt")
    flag = rusturf.variants[0].defeat_flag
    assert scene_status(rusturf, FakeReader(numbers={flag: True})).cleared is True
    assert scene_status(rusturf, FakeReader(numbers={flag: False})).cleared is False
    assert scene_status(rusturf, FakeReader()).cleared is None  # unreadable is unknown, not open


def test_the_rival_is_cleared_by_the_flag_of_the_variant_that_ran():
    rival = scene("Route103_EventScript_Rival")
    may_treecko = next(v for v in rival.variants if v.trainer == "TRAINER_MAY_ROUTE_103_TREECKO")
    reader = FakeReader(gender="MALE", variables={"STARTER_MON": 0}, numbers={may_treecko.defeat_flag: True})
    assert scene_status(rival, reader).cleared is True
    # a different variant's flag (another save) must not clear this one
    other = next(v for v in rival.variants if v.trainer == "TRAINER_BRENDAN_ROUTE_103_MUDKIP")
    assert (
        scene_status(
            rival,
            FakeReader(
                gender="MALE",
                variables={"STARTER_MON": 0},
                numbers={other.defeat_flag: True, may_treecko.defeat_flag: False},
            ),
        ).cleared
        is False
    )


# --- stage C: the registry entries are generated, and keep the values the hand-written ones had ----------------------------------

HAND_WRITTEN_BEFORE = {
    # checkpoint id: (map, affordance id, display name, clearance fact, kind, mandatory, source)
    "route103:intro_rival": (
        (0, 18),
        "trainer:(0, 18):2",
        "Introductory Rival",
        "intro_rival_battle_complete",
        "story",
        True,
        "rom_script",
    ),
    "petalburg_woods:aqua_grunt": (
        (24, 11),
        "devon_goods_researcher",
        "Petalburg Woods Aqua Grunt",
        "petalburg_woods_scene_complete",
        "story",
        True,
        "rom_script",
    ),
    "rusturf_tunnel:aqua_grunt": (
        (24, 4),
        "rusturf_tunnel_goods",
        "Rusturf Tunnel Aqua Grunt",
        "devon_goods_recovered",
        "story",
        True,
        "rom_script",
    ),
}


def test_the_generated_story_checkpoints_keep_the_values_the_hand_written_ones_had():
    from modules.trainer_checkpoints import KNOWN_TRAINER_CHECKPOINTS

    got = {
        c.checkpoint_id: (
            c.map_id,
            c.trainer_affordance_id,
            c.display_name,
            c.clearance_fact,
            c.checkpoint_kind,
            c.mandatory,
            c.source,
        )
        for c in KNOWN_TRAINER_CHECKPOINTS
    }
    assert got == HAND_WRITTEN_BEFORE


def test_the_generated_checkpoints_name_the_scripts_the_scene_is_started_by():
    from modules.trainer_checkpoints import PETALBURG_WOODS_AQUA_GRUNT, ROUTE103_INTRO_RIVAL, RUSTURF_TUNNEL_AQUA_GRUNT

    woods = {PETALBURG_WOODS_AQUA_GRUNT.script_symbol, *PETALBURG_WOODS_AQUA_GRUNT.alternate_script_symbols}
    assert woods == {
        "PetalburgWoods_EventScript_DevonResearcherLeft",
        "PetalburgWoods_EventScript_DevonResearcherRight",
    }
    assert (
        ROUTE103_INTRO_RIVAL.script_symbol == "Route103_EventScript_Rival"
        and RUSTURF_TUNNEL_AQUA_GRUNT.script_symbol == "RusturfTunnel_EventScript_Grunt"
    )
    for checkpoint in (ROUTE103_INTRO_RIVAL, PETALBURG_WOODS_AQUA_GRUNT, RUSTURF_TUNNEL_AQUA_GRUNT):
        assert (
            checkpoint.candidate_id
            and dict(checkpoint.provenance)["game"] == "pokeemerald"
            and checkpoint.confidence == "derived_from_source"
        )


def test_every_name_in_the_story_vocabulary_matches_a_derived_scene():
    """The only typed-in part is the campaign's own naming; it must keep pointing at scenes the source still derives."""

    from modules.trainer_checkpoints import STORY_SCENE_NAMES

    scripts = {script for item in load_scene_battles("pokeemerald") for script in item.scripts}
    assert all(entry in scripts for entry, *_ in STORY_SCENE_NAMES)


HAND_WRITTEN_BINDINGS_BEFORE = {
    # trigger id: (map, script, alternate scripts, local id, alternate local ids, affordance, hazard, scriptless match, guard)
    "introductory_rival": (
        (0, 18),
        "Route103_EventScript_Rival",
        (),
        2,
        (),
        "trainer:(0, 18):2",
        "trainer",
        False,
        ("BIRCH_LAB_STATE", "eq", 3),
    ),
    "devon_goods_researcher": (
        (24, 11),
        "PetalburgWoods_EventScript_DevonResearcherLeft",
        ("PetalburgWoods_EventScript_DevonResearcherRight", "PetalburgWoods_EventScript_DevonResearcherIntro"),
        4,
        (3,),
        "devon_goods_researcher",
        "trainer",
        True,
        (None, "eq", None),
    ),
    "rusturf_tunnel_goods": (
        (24, 4),
        "RusturfTunnel_EventScript_Grunt",
        (),
        None,
        (),
        "rusturf_tunnel_goods",
        "trainer",
        False,
        (None, "eq", None),
    ),
    "roxanne": ((11, 3), "RustboroCity_Gym_EventScript_Roxanne", (), None, (), None, None, False, (None, "eq", None)),
}


def test_the_generated_bindings_keep_the_values_the_hand_written_ones_had():
    from modules.trigger_bindings import TRIGGER_BINDINGS

    got = {
        b.trigger_id: (
            b.map_id,
            b.script_symbol,
            b.alternate_script_symbols,
            b.local_id,
            b.alternate_local_ids,
            b.affordance_id,
            b.hazard_kind,
            b.allow_scriptless_local_match,
            (b.guard_variable, b.guard_operator, b.guard_value),
        )
        for b in TRIGGER_BINDINGS
        if b.trigger_id in HAND_WRITTEN_BINDINGS_BEFORE
    }
    assert got == HAND_WRITTEN_BINDINGS_BEFORE
