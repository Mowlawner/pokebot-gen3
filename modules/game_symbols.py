"""Which native symbol means what in each game family (Ruby/Sapphire port, step 3).

The observation code identifies game states by the name of a ROM task or function (``Task_ShowStartMenu``, ``Task_BagMenu_HandleInput``). Those names are
pret's for Emerald, but Ruby and Sapphire have no name for the same function (the start menu task is ``sub_80712B4`` there) and FireRed names it
``Task_StartMenuHandleInput``. The same ``is_rs`` / ``is_emerald`` / else chain was repeated at every call site.

This module is the single place that says it. The LOGICAL name is the Emerald symbol (what the code has always called the thing); each table maps it to
the name in that family, or to ``None`` when that is not known. ``native_symbol`` returns a name only for a verified entry and raises
``UnverifiedSymbolError`` otherwise: an unknown alias is never replaced by another game's name (the fail-closed rule of ``game_profile``).

Entries here are only ones with evidence. Each carries its source, so a reviewer can tell upstream-tested knowledge from a guess. Sapphire shares Ruby's
table (the names are the same; only addresses differ). ``tools/symbol_inventory.py`` reports, for every logical name the observation code quotes, whether
each game's symbol table even contains a function of that name.

Pure data and one lookup: no emulator import at module level.
"""

from __future__ import annotations

from dataclasses import dataclass

from modules.game_profile import profile_for_rom


class UnverifiedSymbolError(RuntimeError):
    """No verified native symbol is known for this logical name in this game family."""


@dataclass(frozen=True, slots=True)
class SymbolAlias:
    name: str | None  # the symbol in this family's table; ``None``: not known
    evidence: str


_UPSTREAM = (
    "used by the upstream bot's tested is_rs / is_frlg branch (modules/modes/util/items.py, higher_level_actions.py)"
)
_SAME = "same name in pret's decompilation of this game"


def _same(name: str) -> SymbolAlias:
    return SymbolAlias(name, _SAME)


def _ruby(name: str, role: str) -> SymbolAlias:
    return SymbolAlias(name, f"pokeruby source and the Ruby Rev 2 ROM: {role}")


# family -> logical (Emerald) name -> alias
TABLES: dict[str, dict[str, SymbolAlias]] = {
    "emerald": {
        # the Start menu's input task, the Bag menu's input task, and the item context menu's input task (not used by the Emerald flow)
        "Task_ShowStartMenu": _same("Task_ShowStartMenu"),
        "Task_BagMenu_HandleInput": _same("Task_BagMenu_HandleInput"),
        "Task_FieldItemContextMenuHandleInput": SymbolAlias(
            None, "the Emerald item-use flow does not wait on this task"
        ),
    },
    "rs": {
        "Task_ShowStartMenu": SymbolAlias("sub_80712B4", _UPSTREAM),
        "Task_BagMenu_HandleInput": SymbolAlias("sub_80A50C8", _UPSTREAM),
        "Task_FieldItemContextMenuHandleInput": SymbolAlias("sub_80A5414", _UPSTREAM),
        # Main menu (pokeruby src/main_menu.c; each name observed as an active task on the Ruby Rev 2 ROM, title screen to the truck).
        "Task_MainMenuCheckSaveFile": _ruby("Task_MainMenuCheckSave", "checks the save file before drawing the menu"),
        "Task_MainMenuCheckBattery": _ruby("Task_MainMenuCheckRtc", "checks the battery/clock before drawing the menu"),
        "Task_DisplayMainMenu": _ruby("Task_MainMenuDraw", "draws the menu windows"),
        "Task_HighlightSelectedMainMenuItem": _ruby("Task_MainMenuHighlight", "highlights tMenuSelection"),
        "Task_HandleMainMenuInput": _ruby("Task_MainMenuProcessKeyInput", "takes the D-pad/A/B input"),
        "Task_HandleMainMenuAPressed": _ruby("Task_MainMenuPressedA", "acts on the chosen item after A"),
        # The new-game speech is one numbered chain in Ruby (src/main_menu.c): gender menu 15/16, trainer sprite slide 17/18, "What's your name?" 19,
        # the name menu 20/21 (Ruby has preset names; Emerald does not), the naming screen 22, "So it's (name)?" 23, its yes/no 24/25.
        "Task_NewGameBirchSpeech_WaitToShowGenderMenu": _ruby(
            "Task_NewGameSpeech15", "prints the gender prompt, then creates the gender menu"
        ),
        "Task_NewGameBirchSpeech_ChooseGender": _ruby(
            "Task_NewGameSpeech16", "processes the gender menu (cursor: gMenu.cursorPos)"
        ),
        "Task_NewGameBirchSpeech_SlideOutOldGenderSprite": _ruby(
            "Task_NewGameSpeech17", "slides the old trainer sprite off"
        ),
        "Task_NewGameBirchSpeech_SlideInNewGenderSprite": _ruby(
            "Task_NewGameSpeech18", "slides the new trainer sprite in"
        ),
        "Task_NewGameBirchSpeech_WhatsYourName": _ruby("Task_NewGameSpeech19", 'prints "What\'s your name?"'),
        "Task_NewGameBirchSpeech_WaitForWhatsYourNameToPrint": _ruby(
            "Task_NewGameSpeech20", "waits for the text, then creates the name menu"
        ),
        # Emerald waits for an A press here and then opens the keyboard. Ruby instead shows a menu (NEW NAME and four preset names, cursor starting on NEW NAME):
        # pressing A on NEW NAME opens the keyboard, so for the policy it is the same step as long as the cursor is on row 0.
        "Task_NewGameBirchSpeech_WaitPressBeforeNameChoice": _ruby(
            "Task_NewGameSpeech21", "the name menu: A on NEW NAME (row 0) opens the naming screen"
        ),
        "Task_NewGameBirchSpeech_StartNamingScreen": _ruby(
            "Task_NewGameSpeech22", "opens the naming screen (DoNamingScreen template 0)"
        ),
        "Task_NewGameBirchSpeech_CreateNameYesNo": _ruby("Task_NewGameSpeech24", "draws the name confirmation yes/no"),
        "Task_NewGameBirchSpeech_ProcessNameYesNoMenu": _ruby(
            "Task_NewGameSpeech25", "handles the name confirmation yes/no"
        ),
        # The wall clock (src/wallclock.c): numbered tasks with the same task data layout as Emerald's (angle, hour angle, hours, minutes, direction, ...).
        "Task_SetClock_WaitFadeIn": _ruby("Task_SetClock1", "waits for the fade-in"),
        "Task_SetClock_HandleInput": _ruby("Task_SetClock2", "handles the D-pad and A while setting the time"),
        "Task_SetClock_AskConfirm": _ruby("Task_SetClock3", 'asks "Is this the correct time?"'),
        "Task_SetClock_HandleConfirmInput": _ruby("Task_SetClock4", "handles the YES/NO menu"),
        "Task_SetClock_Confirmed": _ruby("Task_SetClock5", "stores the time offset and fades out"),
        "Task_SetClock_Exit": _ruby("Task_SetClock6", "returns to the saved callback"),
        # The starter chooser (src/starter_choose.c): numbered tasks, ``tStarterSelection = data[0]`` as in Emerald; the cursor moves inside the input task.
        "Task_StarterChoose": _ruby(
            "Task_StarterChoose1", "draws the label and the Birch text, then hands over to the input task"
        ),
        "Task_HandleStarterChooseInput": _ruby("Task_StarterChoose2", "takes Left, Right and A while choosing"),
        "Task_WaitForStarterSprite": _ruby("Task_StarterChoose3", "waits for the chosen Pokémon's sprite"),
        "Task_AskConfirmStarter": _ruby(
            "Task_StarterChoose4", 'asks "Do you choose this POKEMON?" and draws the yes/no'
        ),
        "Task_HandleConfirmStarterInput": _ruby("Task_StarterChoose5", "handles the YES/NO menu"),
        "Task_DeclineStarter": _ruby("Task_StarterChoose6", "returns to choosing after NO"),
        "Task_MoveStarterChooseCursor": SymbolAlias(
            None, "Ruby has no such task: the cursor moves inside Task_StarterChoose2"
        ),
        "Task_CreateStarterLabel": SymbolAlias(
            None, "Ruby has no such task: the label is made by CreateStarterPokemonLabel from the input task"
        ),
        # The Poké Mart (src/shop.c). The names are the ones the upstream bot's tested ``buy_in_shop`` uses on Ruby and Sapphire; the Ruby buy list is a screen run by
        # a callback with ``Shop_DoCursorAction`` as its task, so some Emerald tasks have no counterpart.
        "Task_ShopMenu": SymbolAlias("Task_DoBuySellMenu", _UPSTREAM),
        "Task_BuyMenu": SymbolAlias("Shop_DoCursorAction", _UPSTREAM),
        "Task_BuyHowManyDialogueHandleInput": SymbolAlias("Shop_PrintPrice", _UPSTREAM),
        "Task_ReturnToShopMenu": SymbolAlias("Task_ReturnToMartMenu", _UPSTREAM),
        "Task_ExitBuyMenu": _ruby("Task_ExitBuyMenu", "leaves the buy list (the same name in both games)"),
        "Task_GoToBuyOrSellMenu": SymbolAlias(
            None, "Ruby has no such task: Task_HandleShopMenuBuy/Sell hand over through Shop_FadeAndRunBuySellCallback"
        ),
        "Task_ReturnToItemListAfterItemPurchase": SymbolAlias(
            None, "Ruby has no such task: Task_UpdatePurchaseHistory and Task_ReturnToBuyMenu do this"
        ),
        # The player's battle controller callbacks (src/battle_controller_player.c). The Ruby names are the sym table's undecompiled ones, identified by the source order and the
        # symbol sizes (sub_802DF18 .. sub_802E03C are CompleteOnInactiveTextPrinter2 .. CompleteWhenChoseItem) and, for the party menu, by probing the ROM: choosing POKEMON in a
        # battle shows controller sub_802DF30 for one frame, then sub_802DF88 while the party menu is up. ``PlayerHandleYesNoBox`` is an EMPTY function in Ruby: its
        # battle yes/no boxes are the battle script command ``yesnobox`` (atk67), read from ``gBattleCommunication[1]`` (0 YES, 1 NO; B is NO), with no controller callback.
        "OpenPartyMenuToChooseMon": _ruby("sub_802DF30", "opens the party menu to choose a Pokémon (one frame)"),
        "WaitForMonSelection": _ruby("sub_802DF88", "waits in the party menu for the choice"),
        "CompleteOnInactiveTextPrinter": _ruby("sub_802D90C", "completes when the battle text printer is idle"),
        "CompleteOnInactiveTextPrinter2": _ruby("sub_802DF18", "completes when the second text window is idle"),
        "HandleInputChooseTarget": _ruby("sub_802C2EC", "takes the target choice in a double battle"),
        "HandleInputChooseAction": SymbolAlias("sub_802C098", _UPSTREAM),
        "HandleInputChooseMove": SymbolAlias("HandleAction_ChooseMove", _UPSTREAM),
        "PlayerHandleYesNoBox": SymbolAlias(
            None,
            "empty function in Ruby: its battle yes/no is the script command yesnobox, with no controller callback",
        ),
        "PlayerHandleYesNoInput": SymbolAlias(
            None, "no such callback in Ruby: the answer is read by the battle script command yesnobox"
        ),
        # The field message box task: same role and priority (0x50) in both games.
        "Task_DrawFieldMessage": _ruby("Task_FieldMessageBox", "prints the field message box (field_message_box.c)"),
    },
    "frlg": {
        "Task_ShowStartMenu": SymbolAlias("Task_StartMenuHandleInput", _UPSTREAM),
        "Task_BagMenu_HandleInput": _same("Task_BagMenu_HandleInput"),
        "Task_FieldItemContextMenuHandleInput": _same("Task_FieldItemContextMenuHandleInput"),
        # The player's battle controller (``battle_controller_player.c`` in pret/pokefirered carries the same functions under Emerald's names).
        "HandleInputChooseTarget": _same("HandleInputChooseTarget"),
        "OpenPartyMenuToChooseMon": _same("OpenPartyMenuToChooseMon"),
        # The battle text controllers (present, unchanged, in all four symbol tables). The optional-switch prompt ("... is about to use X. Will you change POKéMON?") is first
        # owned by these; unverified, ``native_symbols`` returned nothing for them on Kanto, so the prompt's text was never advanced and a trainer fight in Viridian Forest
        # stood for 1,800 frames.
        "CompleteOnInactiveTextPrinter": _same("CompleteOnInactiveTextPrinter"),
        "CompleteOnInactiveTextPrinter2": _same("CompleteOnInactiveTextPrinter2"),
        # The Poké Mart (src/shop.c in pret/pokefirered keeps Emerald's task names; all seven exist in the symbol tables of FireRed and LeafGreen, both revisions).
        # Without them ``_shop_main_menu_is_active`` read "no shop" on FireRed and the restock gave up at the clerk with the shop open.
        # The field message box task (field_message_box.c): ``Task_DrawFieldMessageBox`` in pret/pokefirered, present in all four symbol tables. Unverified, it made
        # ``field_message_task_name`` raise and every field-message reader answer "no message".
        "Task_DrawFieldMessage": SymbolAlias(
            "Task_DrawFieldMessageBox", "FireRed and LeafGreen's name for Emerald's Task_DrawFieldMessage"
        ),
        "Task_ShopMenu": _same("Task_ShopMenu"),
        "Task_BuyMenu": _same("Task_BuyMenu"),
        "Task_GoToBuyOrSellMenu": _same("Task_GoToBuyOrSellMenu"),
        "Task_ReturnToShopMenu": _same("Task_ReturnToShopMenu"),
        "Task_ExitBuyMenu": _same("Task_ExitBuyMenu"),
        "Task_BuyHowManyDialogueHandleInput": _same("Task_BuyHowManyDialogueHandleInput"),
        "Task_ReturnToItemListAfterItemPurchase": _same("Task_ReturnToItemListAfterItemPurchase"),
    },
}

# Emerald's names ARE the logical names: every logical name another family maps has the identity entry here (a test checks each exists in pokeemerald.sym).
for _logical in {name for _family in ("rs", "frlg") for name in TABLES[_family]}:
    TABLES["emerald"].setdefault(_logical, _same(_logical))

_FAMILY_OF_PROFILE = {"emerald": "emerald", "ruby": "rs", "sapphire": "rs", "firered": "frlg", "leafgreen": "frlg"}


def family_of(rom) -> str:
    """``"emerald"``, ``"rs"`` or ``"frlg"`` for a ROM: by its game code, and for a ROM object that has none by the legacy ``is_*`` flags."""

    profile = profile_for_rom(rom)
    if profile is not None:
        return _FAMILY_OF_PROFILE[profile.profile_id]
    if getattr(rom, "is_emerald", False):
        return "emerald"
    if getattr(rom, "is_rs", False):
        return "rs"
    if getattr(rom, "is_frlg", False):
        return "frlg"
    raise UnverifiedSymbolError(
        f"cannot tell which game family ROM code {getattr(rom, 'game_code', None)!r} belongs to"
    )


def native_symbol(logical: str, rom=None) -> str:
    """The symbol that means ``logical`` in ``rom``'s game family (default: the loaded ROM); raises ``UnverifiedSymbolError`` when unknown."""

    if rom is None:
        from modules.context import context

        rom = context.rom
    # No ROM loaded at all (offline analysis, fixtures): the Emerald names, as the campaign layer has always assumed. A ROM that is loaded must be known.
    family = "emerald" if rom is None else family_of(rom)
    alias = TABLES.get(family, {}).get(logical)
    if alias is None or alias.name is None:
        raise UnverifiedSymbolError(f"{logical!r} has no verified symbol for game family {family!r}")
    return alias.name


def native_symbols(logical_names, rom=None) -> tuple[str, ...]:
    """The native names of every logical name that has one in this game (those without are skipped): for a set of tasks that mean "this screen is up"."""

    names = []
    for logical in logical_names:
        try:
            names.append(native_symbol(logical, rom))
        except UnverifiedSymbolError:
            continue
    return tuple(names)


__all__ = ["SymbolAlias", "TABLES", "UnverifiedSymbolError", "family_of", "native_symbol", "native_symbols"]
