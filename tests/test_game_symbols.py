"""Native symbol aliases per game family: only verified entries resolve, and the seeded ones are the names the upstream bot has always used."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from modules.game_symbols import TABLES, UnverifiedSymbolError, family_of, native_symbol

SYMBOLS = Path(__file__).resolve().parent.parent / "modules" / "data" / "symbols"


def rom(code=None, **flags):
    return SimpleNamespace(game_code=code, **flags)


def test_the_start_menu_task_has_one_name_per_family():
    assert native_symbol("Task_ShowStartMenu", rom("BPE")) == "Task_ShowStartMenu"
    assert native_symbol("Task_ShowStartMenu", rom("AXV")) == "sub_80712B4"
    assert native_symbol("Task_ShowStartMenu", rom("AXP")) == "sub_80712B4"  # Sapphire shares Ruby's names
    assert native_symbol("Task_ShowStartMenu", rom("BPR")) == "Task_StartMenuHandleInput"
    assert native_symbol("Task_BagMenu_HandleInput", rom("AXV")) == "sub_80A50C8"


def test_a_rom_with_no_game_code_falls_back_on_the_legacy_flags():
    assert family_of(rom(None, is_emerald=True)) == "emerald"
    assert family_of(rom("", is_rs=True)) == "rs"
    assert family_of(rom(None, is_frlg=True)) == "frlg"
    with pytest.raises(UnverifiedSymbolError):
        family_of(rom(None))


def test_an_unknown_alias_raises_instead_of_borrowing_another_games_name():
    with pytest.raises(UnverifiedSymbolError):
        native_symbol("Task_FieldItemContextMenuHandleInput", rom("BPE"))  # Emerald's flow does not use it
    with pytest.raises(UnverifiedSymbolError):
        native_symbol("Task_SlideSelectedSlotsOnscreen", rom("AXV"))  # not researched for Ruby yet


def test_the_default_rom_is_the_loaded_one():
    from unittest.mock import patch

    with patch("modules.context.context", SimpleNamespace(rom=rom("AXV"))):
        assert native_symbol("Task_ShowStartMenu") == "sub_80712B4"


def _names(symbol_file):
    names = set()
    for line in (SYMBOLS / symbol_file).read_text(errors="replace").splitlines():
        parts = line.split()
        if len(parts) >= 4:
            names.add(parts[3])
    return names


@pytest.mark.parametrize(
    "table, symbol_file",
    [("emerald", "pokeemerald.sym"), ("rs", "pokeruby_rev1.sym"), ("frlg", "pokefirered_rev1.sym")],
)
def test_every_seeded_name_exists_in_that_games_symbol_table(table, symbol_file):
    path = SYMBOLS / symbol_file
    if not path.exists():
        pytest.skip(f"{symbol_file} is not in the repository")
    names = _names(symbol_file)
    missing = [
        (logical, alias.name)
        for logical, alias in TABLES[table].items()
        if alias.name is not None and alias.name not in names
    ]
    assert missing == []


def test_the_seeded_aliases_are_written_only_in_the_alias_table():
    """The start-menu, bag and item-context task names used to be repeated at every call site; they now live in ``modules/game_symbols.py`` only."""

    root = Path(__file__).resolve().parent.parent / "modules"
    literals = ('"sub_80712B4"', '"sub_80A50C8"', '"sub_80A5414"')
    offenders = [
        f"{path.relative_to(root)}: {literal}"
        for path in sorted(root.rglob("*.py"))
        if path.name != "game_symbols.py"
        for literal in literals
        if literal in path.read_text()
    ]
    assert offenders == []


def test_the_inventory_tool_finds_the_symbols_the_observation_code_quotes():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from tools.symbol_inventory import kind_of, quoted_symbols

    names = quoted_symbols()
    assert len(names) > 50
    assert kind_of("Task_ShowStartMenu") == "task" and kind_of("Route101_EventScript_BirchsBag") == "event_script"
    assert kind_of("gSaveBlock2Ptr") == "variable" and kind_of("IsFieldMessageBoxHidden") == "function"
    assert "Task_ShowStartMenu" in names or any(name.startswith("Task_") for name in names)


def test_with_no_rom_loaded_the_emerald_names_apply():
    from unittest.mock import patch

    with patch("modules.context.context", SimpleNamespace(rom=None)):
        assert native_symbol("Task_ShowStartMenu") == "Task_ShowStartMenu"


def test_the_ruby_new_game_speech_aliases_follow_the_decompilations_chain():
    ruby = rom("AXV")
    assert native_symbol("Task_NewGameBirchSpeech_ChooseGender", ruby) == "Task_NewGameSpeech16"
    assert native_symbol("Task_NewGameBirchSpeech_StartNamingScreen", ruby) == "Task_NewGameSpeech22"
    assert native_symbol("Task_HandleMainMenuInput", ruby) == "Task_MainMenuProcessKeyInput"
    assert native_symbol("Task_DrawFieldMessage", ruby) == "Task_FieldMessageBox"
    assert (
        native_symbol("Task_NewGameBirchSpeech_WaitPressBeforeNameChoice", ruby) == "Task_NewGameSpeech21"
    )  # Ruby's name menu


def test_every_logical_name_resolves_in_emerald_unless_deliberately_unused():
    for logical in {name for table in TABLES.values() for name in table}:
        alias = TABLES["emerald"][logical]
        assert alias.name == logical or (alias.name is None and logical == "Task_FieldItemContextMenuHandleInput")


def test_the_ruby_starter_chooser_tasks_follow_starter_choose_c():
    ruby = rom("AXV")
    assert native_symbol("Task_HandleStarterChooseInput", ruby) == "Task_StarterChoose2"
    assert native_symbol("Task_HandleConfirmStarterInput", ruby) == "Task_StarterChoose5"
    assert native_symbol("Task_AskConfirmStarter", ruby) == "Task_StarterChoose4"
    for logical in ("Task_MoveStarterChooseCursor", "Task_CreateStarterLabel"):
        with pytest.raises(UnverifiedSymbolError):
            native_symbol(logical, ruby)  # Ruby has no such task


def test_the_ruby_mart_tasks_are_the_ones_the_upstream_buy_flow_uses():
    ruby = rom("AXV")
    assert native_symbol("Task_ShopMenu", ruby) == "Task_DoBuySellMenu"
    assert native_symbol("Task_ReturnToShopMenu", ruby) == "Task_ReturnToMartMenu"
    from modules.game_symbols import native_symbols

    # The names that mean "the shop owns the screen": a logical name Ruby has no task for is skipped, not borrowed.
    names = native_symbols(["Task_ShopMenu", "Task_GoToBuyOrSellMenu", "Task_BuyMenu", "Task_ExitBuyMenu"], ruby)
    assert names == ("Task_DoBuySellMenu", "Shop_DoCursorAction", "Task_ExitBuyMenu")


def test_the_ruby_battle_controller_callbacks_are_the_ones_found_by_source_order_and_probing():
    ruby = rom("AXV")
    assert (
        native_symbol("OpenPartyMenuToChooseMon", ruby) == "sub_802DF30"
    )  # also seen on the ROM: choosing POKEMON shows it for one frame
    assert native_symbol("WaitForMonSelection", ruby) == "sub_802DF88"
    assert native_symbol("HandleInputChooseAction", ruby) == "sub_802C098"
    assert native_symbol("HandleInputChooseMove", ruby) == "HandleAction_ChooseMove"
    from modules.game_symbols import native_symbols

    # Ruby's battle yes/no is a script command, not a controller callback: there is none to wait for.
    assert native_symbols(("PlayerHandleYesNoBox", "PlayerHandleYesNoInput"), ruby) == ()
    assert native_symbols(("PlayerHandleYesNoBox", "PlayerHandleYesNoInput"), rom("BPE")) == (
        "PlayerHandleYesNoBox",
        "PlayerHandleYesNoInput",
    )
