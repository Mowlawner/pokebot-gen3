"""Ruby script aliases: the derivation helpers, the stored table's shape, and how the symbol table is renamed with it."""

import json
from pathlib import Path

import pytest

from modules import game
from tools.derive_script_aliases import _enum_name

DATA = Path(__file__).resolve().parent.parent / "modules" / "data" / "rs_script_aliases.json"


def test_map_names_become_the_shared_enum_spelling():
    assert _enum_name("LittlerootTown_MaysHouse_2F") == "LITTLEROOT_TOWN_MAYS_HOUSE_2F"
    assert _enum_name("Route101") == "ROUTE101"
    assert _enum_name("Route119_WeatherInstitute_1F") == "ROUTE119_WEATHER_INSTITUTE_1F"
    assert _enum_name("PetalburgWoods") == "PETALBURG_WOODS"


def test_the_stored_table_is_a_list_of_ruby_symbols_per_emerald_label_with_provenance():
    table = json.loads(DATA.read_text())
    assert (
        table["schema"] == 1
        and table["rom"].startswith("AXV")
        and table["ruby_source_revision"]
        and table["emerald_source_revision"]
    )
    assert len(table["aliases"]) > 1000
    assert all(
        isinstance(symbols, list) and symbols and all(isinstance(name, str) for name in symbols)
        for symbols in table["aliases"].values()
    )
    # The clock the opening needs, the Birch bag, Roxanne's gym:
    for label in (
        "LittlerootTown_MaysHouse_2F_EventScript_WallClock",
        "LittlerootTown_BrendansHouse_2F_EventScript_WallClock",
        "Route101_EventScript_BirchsBag",
        "PetalburgCity_Gym_EventScript_Norman",
    ):
        assert label in table["aliases"], label
    assert (
        table["quoted"]["PlayersHouse_2F_EventScript_SetWallClock"] != "resolved"
    )  # called by script, not an event: honest about it


@pytest.fixture
def symbols(monkeypatch, tmp_path):
    (tmp_path / "rs_script_aliases.json").write_text(
        json.dumps(
            {
                "aliases": {
                    "Emerald_Label": ["Ruby_One"],
                    "Shared_A": ["Ruby_Shared"],
                    "Shared_B": ["Ruby_Shared"],
                    "Missing": ["Ruby_Not_Loaded"],
                }
            }
        )
    )
    monkeypatch.setattr(game, "get_data_path", lambda: tmp_path)
    monkeypatch.setattr(game, "_symbols", {"RUBY_ONE": (0x100, 8), "RUBY_SHARED": (0x200, 8)})
    monkeypatch.setattr(
        game, "_reverse_symbols", {0x100: ("RUBY_ONE", "Ruby_One", 8), 0x200: ("RUBY_SHARED", "Ruby_Shared", 8)}
    )


def test_a_ruby_script_takes_the_emerald_name_in_both_directions(symbols):
    game._apply_script_aliases()
    assert game.get_symbol_name(0x100, pretty_name=True) == "Emerald_Label"
    assert game.get_symbol("Emerald_Label") == (0x100, 8)
    assert game.get_symbol("Ruby_One") == (0x100, 8)  # the Ruby name still resolves forward


def test_a_ruby_symbol_claimed_by_two_emerald_names_is_left_alone(symbols):
    game._apply_script_aliases()
    assert game.get_symbol_name(0x200, pretty_name=True) == "Ruby_Shared"
    assert "SHARED_A" not in game._symbols


def test_an_alias_for_a_symbol_the_table_lacks_is_skipped(symbols):
    game._apply_script_aliases()
    assert "MISSING" not in game._symbols


def test_the_derivation_can_read_the_symbol_tables_own_names(symbols, monkeypatch):
    """With the aliases on, a second derivation would record Emerald's names as Ruby's (it did once: the Birch bag became its own alias)."""

    monkeypatch.setattr(game, "_script_aliases_enabled", True)
    game.set_script_aliases_enabled(False)
    try:
        game._apply_script_aliases()
        assert game.get_symbol_name(0x100, pretty_name=True) == "Ruby_One"
    finally:
        game.set_script_aliases_enabled(True)
    game._apply_script_aliases()
    assert game.get_symbol_name(0x100, pretty_name=True) == "Emerald_Label"


def test_scripts_other_scripts_call_are_aliased_by_the_same_label_in_both_sources():
    """``GiveStarterEvent`` and ``GoSeeRival`` are not events but scripts the lab's frame script calls; pokeruby has labels of the same names, commented with their addresses."""

    table = json.loads(DATA.read_text())
    for label in (
        "LittlerootTown_ProfessorBirchsLab_EventScript_GiveStarterEvent",
        "LittlerootTown_ProfessorBirchsLab_EventScript_GoSeeRival",
        "PetalburgCity_Gym_EventScript_ReturnFromWallyTutorial",
    ):
        assert label in table["aliases"], label
    assert table["aliases"]["LittlerootTown_ProfessorBirchsLab_EventScript_GiveStarterEvent"] == [
        "LittlerootTown_ProfessorBirchsLab_EventScript_152CBE"
    ]
