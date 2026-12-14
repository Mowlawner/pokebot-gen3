"""Free items (ground, hidden, NPC gifts) are derived from the game's scripts, per game, and read their completion from flags."""

import os
from pathlib import Path

import pytest

from modules.map_items import (
    derive_map_items,
    load_map_items,
    map_items_from_json,
    map_items_to_json,
    pickup_available,
    artifact_path,
)
from modules.scene_battles import EMERALD, FIRERED, SceneReader
from modules.local_settings import pret_source_tree

MAP_JSON = """{"id": "MAP_TESTVILLE", "name": "Testville",
 "object_events": [
  {"x": 3, "y": 4, "script": "Test_EventScript_ItemEther", "flag": "FLAG_HIDE_TEST_ETHER", "trainer_type": "TRAINER_TYPE_NONE"},
  {"x": 6, "y": 7, "script": "Test_EventScript_Clerk", "flag": "0", "trainer_type": "TRAINER_TYPE_NONE"},
  {"x": 8, "y": 9, "script": "Test_EventScript_Hider", "flag": "0", "trainer_type": "TRAINER_TYPE_NONE"},
  {"x": 1, "y": 1, "script": "Test_EventScript_Fighter", "flag": "0", "trainer_type": "TRAINER_TYPE_NORMAL"}],
 "bg_events": [{"type": "hidden_item", "x": 10, "y": 11, "item": "ITEM_POTION", "flag": "FLAG_HIDDEN_ITEM_TEST", "quantity": 2, "underfoot": false}]}"""
SCRIPTS = """Test_EventScript_ItemEther::
	finditem ITEM_ETHER
	end

Test_EventScript_Clerk::
	lock
	goto_if_set FLAG_GOT_TEST_POTION, Test_EventScript_Done
	checkitemspace ITEM_POTION
	goto_if_eq VAR_RESULT, FALSE, Test_EventScript_Full
	additem ITEM_POTION
	setflag FLAG_GOT_TEST_POTION
	release
	end

Test_EventScript_Done::
	msgbox Test_Text_Done
	release
	end

Test_EventScript_Full::
	end

Test_EventScript_Hider::
	additem ITEM_REVIVE
	end

Test_EventScript_Fighter::
	giveitem ITEM_TM01
	end
"""


@pytest.fixture()
def tree(tmp_path):
    (tmp_path / "data" / "maps" / "Testville").mkdir(parents=True)
    (tmp_path / "data" / "scripts").mkdir()
    (tmp_path / "data" / "maps" / "Testville" / "map.json").write_text(MAP_JSON)
    (tmp_path / "data" / "scripts" / "test.inc").write_text(SCRIPTS)
    return tmp_path


def test_each_kind_is_derived_with_its_completion_flag(tree):
    found = {(p.kind, p.item): p for p in derive_map_items(tree, EMERALD)}
    assert found[("ground", "ITEM_ETHER")].flag == "FLAG_HIDE_TEST_ETHER"
    assert (found[("ground", "ITEM_ETHER")].x, found[("ground", "ITEM_ETHER")].y) == (3, 4)
    hidden = found[("hidden", "ITEM_POTION")]
    assert (hidden.flag, hidden.quantity, hidden.script) == ("FLAG_HIDDEN_ITEM_TEST", 2, None)
    gift = found[("gift", "ITEM_POTION")]
    assert gift.flag == "FLAG_GOT_TEST_POTION" and ("FLAG_GOT_TEST_POTION", "unset", "") in gift.conditions


def test_a_gift_with_no_completion_evidence_is_unknown_never_available(tree):
    class Reader(SceneReader):
        def flag(self, name):
            return False

    found = {(p.kind, p.item): p for p in derive_map_items(tree, EMERALD)}
    unflagged = found[("gift", "ITEM_REVIVE")]
    assert unflagged.flag is None
    assert pickup_available(unflagged, Reader()) is None
    assert pickup_available(found[("ground", "ITEM_ETHER")], Reader()) is True


def test_availability_follows_the_flag_and_an_unreadable_flag_is_unknown(tree):
    found = {(p.kind, p.item): p for p in derive_map_items(tree, EMERALD)}
    ether = found[("ground", "ITEM_ETHER")]

    class Taken(SceneReader):
        def flag(self, name):
            return True

    assert pickup_available(ether, Taken()) is False
    assert pickup_available(ether, SceneReader()) is None


def test_a_trainer_object_is_not_a_gift_source(tree):
    assert not any(p.item == "ITEM_TM01" for p in derive_map_items(tree, EMERALD))


def test_the_artifact_round_trips(tree):
    items = derive_map_items(tree, EMERALD)
    assert map_items_from_json(map_items_to_json(items)) == items


@pytest.mark.parametrize("game", [FIRERED, EMERALD])
def test_the_checked_in_artifact_exists_and_resolves_its_maps(game):
    items = load_map_items(game)
    assert items and all(p.game == game for p in items)
    assert all(p.map_id is not None for p in items)


def test_firered_has_the_route_one_potion_and_viridian_forest_items():
    items = load_map_items(FIRERED)
    clerk = next(p for p in items if p.map_const == "MAP_ROUTE1" and p.item == "ITEM_POTION")
    assert (clerk.kind, clerk.flag) == ("gift", "FLAG_GOT_POTION_ON_ROUTE_1")
    forest = {(p.kind, p.item) for p in items if p.map_const == "MAP_VIRIDIAN_FOREST"}
    assert {("ground", "ITEM_POKE_BALL"), ("hidden", "ITEM_ANTIDOTE")} <= forest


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
    assert artifact_path(game).read_text() == map_items_to_json(derive_map_items(root, game))


# -- scratch-value provenance (audit 2026-12-09: 48 of 59 FireRed gifts were dropped because ``VAR_RESULT`` was unreadable) --------------------


class _Roomy(SceneReader):
    def __init__(self, room):
        self.room = room

    def flag(self, name):
        return False

    def bag_has_room(self, item, quantity):
        return self.room


def _clerk(tree):
    return next(p for p in derive_map_items(tree, EMERALD) if p.kind == "gift" and p.item == "ITEM_POTION")


def test_the_scanner_records_that_a_result_condition_came_from_checkitemspace(tree):
    clerk = _clerk(tree)
    assert clerk.conditions[-1][0] == "VAR_RESULT"
    assert clerk.condition_sources == ("", "bag_space:ITEM_POTION:1")


def test_a_gift_guarded_by_bag_space_is_available_when_the_bag_has_room_and_not_when_it_is_full(tree):
    clerk = _clerk(tree)
    assert pickup_available(clerk, _Roomy(True)) is True
    assert pickup_available(clerk, _Roomy(False)) is False


def test_an_unreadable_bag_leaves_the_gift_unknown_and_says_why(tree):
    from modules.map_items import unresolved_conditions

    clerk = _clerk(tree)
    assert pickup_available(clerk, _Roomy(None)) is None
    assert unresolved_conditions(clerk, _Roomy(None)) == ("bag space for ITEM_POTION could not be read",)
    assert unresolved_conditions(clerk, _Roomy(True)) == ()


def test_a_yes_no_or_unmodelled_result_is_unknown_with_a_named_reason(tree):
    from dataclasses import replace
    from modules.map_items import unresolved_conditions

    clerk = _clerk(tree)
    choice = replace(clerk, condition_sources=("", "choice"))
    other = replace(clerk, condition_sources=("", "unknown"))
    assert pickup_available(choice, _Roomy(True)) is None
    assert unresolved_conditions(choice, _Roomy(True)) == ("depends on a yes/no answer in the script",)
    assert unresolved_conditions(other, _Roomy(True)) == ("depends on a script value the scanner does not model",)


def test_an_artifact_written_before_provenance_existed_still_loads_and_stays_unknown(tree):
    import json

    clerk = _clerk(tree)
    raw = json.loads(map_items_to_json((clerk,)))
    del raw[0]["condition_sources"]
    (loaded,) = map_items_from_json(json.dumps(raw))
    assert loaded.condition_sources == ()
    assert pickup_available(loaded, _Roomy(True)) is None


def test_the_shipped_route_1_potion_is_a_resolvable_bag_space_gift():
    potion = next(
        p
        for p in load_map_items(FIRERED)
        if p.map_const == "MAP_ROUTE1" and p.item == "ITEM_POTION" and p.kind == "gift"
    )
    assert ("VAR_RESULT", "!=", "FALSE") in potion.conditions
    assert "bag_space:ITEM_POTION:1" in potion.condition_sources
    assert pickup_available(potion, _Roomy(True)) is True
