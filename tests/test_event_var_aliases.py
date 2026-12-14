"""Emerald's story variable names resolve to the Ruby/Sapphire variable they stand for, from scene evidence and never by guess."""

import json
from pathlib import Path

import pytest

import modules.game as game
from tools import derive_event_var_aliases as tool

DATA = Path(game.__file__).parent / "data" / "rs_event_var_aliases.json"


@pytest.fixture
def ruby_vars():
    saved = (dict(game._event_vars), dict(game._reverse_event_vars))
    game._load_event_flags_and_vars("rs.txt")
    yield game._event_vars
    game._event_vars.clear()
    game._event_vars.update(saved[0])
    game._reverse_event_vars.clear()
    game._reverse_event_vars.update(saved[1])


def test_the_petalburg_variable_is_ruby_petalburg_state(ruby_vars):
    assert "PETALBURG_CITY_STATE" not in ruby_vars
    game._apply_event_var_aliases()
    assert ruby_vars["PETALBURG_CITY_STATE"] == ruby_vars["PETALBURG_STATE"]
    assert ruby_vars["OLDALE_RIVAL_STATE"] == ruby_vars["OLDALE_STATE"]


def test_a_native_name_is_never_replaced_and_conflicts_are_not_applied(ruby_vars):
    before = {name: ruby_vars[name] for name in ("PETALBURG_GYM_STATE", "BIRCH_LAB_STATE", "LITTLEROOT_INTRO_STATE")}
    game._apply_event_var_aliases()
    assert {name: ruby_vars[name] for name in before} == before
    # the same scene is gated on different values in the two games: no alias, the name stays unknown
    assert "RUSTBORO_CITY_STATE" not in ruby_vars
    assert "LITTLEROOT_TOWN_STATE" not in ruby_vars


def test_the_file_records_evidence_and_the_rules():
    data = json.loads(DATA.read_text())
    assert data["aliases"]["PETALBURG_CITY_STATE"] == "PETALBURG_STATE"
    rows = data["evidence"]["PETALBURG_CITY_STATE"]
    assert len({(row["map"], row["emerald_script"]) for row in rows}) >= tool.MIN_SCENES
    assert all(row["map"] == "PetalburgCity" for row in rows)
    assert "RUSTBORO_CITY_STATE" in data["conflicts"] and "RUSTBORO_CITY_STATE" not in data["aliases"]


def test_the_derivation_requires_agreeing_values_and_two_scenes(tmp_path):
    def tree(root, var, scenes):
        folder = root / "data" / "maps" / "Town"
        folder.mkdir(parents=True)
        events = [
            {"type": "trigger", "x": x, "y": 0, "var": var, "var_value": value, "script": f"Town_Script{x}"}
            for x, value in scenes
        ]
        (folder / "map.json").write_text(json.dumps({"name": "Town", "coord_events": events}))

    emerald, ruby = tmp_path / "e", tmp_path / "r"
    tree(emerald, "VAR_TOWN_CITY_STATE", [(1, "0"), (2, "0")])
    tree(ruby, "VAR_TOWN_STATE", [(1, "0"), (2, "0")])
    assert tool.derive(emerald, ruby)["aliases"]["TOWN_CITY_STATE"]["native"] == "TOWN_STATE"
    tree(emerald2 := tmp_path / "e2", "VAR_TOWN_CITY_STATE", [(1, "0"), (2, "0")])
    tree(ruby2 := tmp_path / "r2", "VAR_TOWN_STATE", [(1, "0"), (2, "3")])
    result = tool.derive(emerald2, ruby2)
    assert "TOWN_CITY_STATE" not in result["aliases"] and "TOWN_CITY_STATE" in result["conflicts"]
    tree(emerald3 := tmp_path / "e3", "VAR_TOWN_CITY_STATE", [(1, "0")])
    tree(ruby3 := tmp_path / "r3", "VAR_TOWN_STATE", [(1, "0")])
    result = tool.derive(emerald3, ruby3)
    assert "TOWN_CITY_STATE" not in result["aliases"] and "TOWN_CITY_STATE" in result["weak"]
