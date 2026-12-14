"""Ruby/Sapphire observers for the title screen and the new-game speech (the Ruby counterpart of ``emerald_menu_observation`` and friends).

They return the SAME observation types the Emerald policy consumes (``EmeraldMenuObservation``, ``EmeraldNamingObservation``) and report the new-game
speech's active step by the Emerald LOGICAL task name, so the shared decision function does not know which game it is looking at. Where Ruby has a
screen Emerald lacks (a preset-name menu), the observer reports it separately instead of disguising it.

Every offset below comes from pokeruby (revision 5784633c) and was observed on the Ruby Rev 2 ROM:

* ``main_menu.c``: ``tMenuLayout = data[0]``, ``tMenuSelection = data[1]``; layouts: 0 NEW GAME / OPTION, 1 CONTINUE / NEW GAME / OPTION,
  2 CONTINUE / NEW GAME / MYSTERY EVENTS / OPTION.
* ``option_menu.c``: the same task family and data layout as Emerald's (shared through ``emerald_menu_observation.observe_menu``).
* ``menu.c``: the gender and name menus are plain menus; their cursor is ``gMenu.cursorPos`` (``s8`` at offset 2 of ``gMenu``).
* ``naming_screen.c``: ``namingScreenDataPtr`` points at the static ``NamingScreenData``; ``templateNum`` is the byte at 0x01, the species (or player
  gender) at 0x3E, the Pokémon's gender at 0x40 and its personality at 0x42. Templates 0 to 3 are the same as Emerald's (player, box, caught Pokémon, Pokémon).
"""

from __future__ import annotations

from modules.game_symbols import UnverifiedSymbolError, native_symbol
from modules.memory import read_symbol, unpack_uint16, unpack_uint32
from modules.tasks import get_tasks

from .emerald_confirmation import (
    EmeraldConfirmationChoice,
    EmeraldConfirmationContext,
    EmeraldConfirmationObservation,
    clock_confirmation_fields,
    observe_emerald_confirmation,
)
from .emerald_menu_observation import (
    EmeraldMainMenuItem,
    EmeraldMenuObservation,
    observe_menu,
)
from .emerald_naming import EmeraldNamingObservation, EmeraldNamingTarget

_ITEMS = {
    0: (EmeraldMainMenuItem.NEW_GAME, EmeraldMainMenuItem.OPTIONS),
    1: (EmeraldMainMenuItem.CONTINUE, EmeraldMainMenuItem.NEW_GAME, EmeraldMainMenuItem.OPTIONS),
    2: (
        EmeraldMainMenuItem.CONTINUE,
        EmeraldMainMenuItem.NEW_GAME,
        EmeraldMainMenuItem.MYSTERY_EVENTS,
        EmeraldMainMenuItem.OPTIONS,
    ),
}

_MAIN_MENU_LOGICAL = (
    "Task_MainMenuCheckSaveFile",
    "Task_MainMenuCheckBattery",
    "Task_DisplayMainMenu",
    "Task_HighlightSelectedMainMenuItem",
    "Task_HandleMainMenuInput",
    "Task_HandleMainMenuAPressed",
)

# The new-game speech steps the Emerald policy recognizes, in the order they occur (logical Emerald names).
_NAME_MENU_LOGICAL = "Task_NewGameBirchSpeech_WaitPressBeforeNameChoice"
_GENDER_SEQUENCE_LOGICAL = (
    "Task_NewGameBirchSpeech_ChooseGender",
    "Task_NewGameBirchSpeech_WaitToShowGenderMenu",
    "Task_NewGameBirchSpeech_SlideOutOldGenderSprite",
    "Task_NewGameBirchSpeech_SlideInNewGenderSprite",
    "Task_NewGameBirchSpeech_WhatsYourName",
    "Task_NewGameBirchSpeech_WaitForWhatsYourNameToPrint",
    _NAME_MENU_LOGICAL,
    "Task_NewGameBirchSpeech_StartNamingScreen",
    "Task_NewGameBirchSpeech_CreateNameYesNo",
    "Task_NewGameBirchSpeech_ProcessNameYesNoMenu",
)

_NAME_MENU_TASK = "Task_NewGameSpeech21"  # NEW NAME and four preset names (src/main_menu.c, NameMenuProcessInput); Emerald has no such menu
_NAMING_SCREEN_TEMPLATES = {
    0: EmeraldNamingTarget.PLAYER_NAME,
    1: EmeraldNamingTarget.BOX_NAME,
    2: EmeraldNamingTarget.CAUGHT_POKEMON_NICKNAME,
    3: EmeraldNamingTarget.POKEMON_NICKNAME,
}


def _main_item(menu_type: int | None, cursor: int | None) -> EmeraldMainMenuItem | None:
    if menu_type is None or cursor is None:
        return None
    items = _ITEMS.get(menu_type)
    return items[cursor] if items is not None and 0 <= cursor < len(items) else None


def observe_ruby_menu() -> EmeraldMenuObservation | None:
    """The title-screen menu (main or options) of Ruby or Sapphire, if one is active."""

    tasks = tuple(native_symbol(name) for name in _MAIN_MENU_LOGICAL)
    return observe_menu(tasks, native_symbol("Task_HandleMainMenuInput"), _main_item)


def _active_symbols() -> set[str]:
    return {task.symbol for task in (get_tasks() or [])}


def ruby_active_gender_task() -> str | None:
    """The active step of the gender and name setup as its Emerald LOGICAL task name, or ``None``.

    Ruby's name menu (``Task_NewGameSpeech21``) is reported as Emerald's ``WaitPressBeforeNameChoice`` (the step where one A press leads to the keyboard),
    but only while the cursor is on NEW NAME (row 0): on a preset name an A press would choose that name, so the step is then not offered.
    """

    active = _active_symbols()
    for logical in _GENDER_SEQUENCE_LOGICAL:
        try:
            native = native_symbol(logical)
        except UnverifiedSymbolError:
            continue
        if native in active:
            if logical == _NAME_MENU_LOGICAL and _menu_cursor() != 0:
                return None
            return logical
    return None


def ruby_name_menu_active() -> bool:
    """Whether the preset-name menu (NEW NAME, then four preset names) is the active step."""

    return _NAME_MENU_TASK in _active_symbols()


def _menu_cursor() -> int:
    """``gMenu.cursorPos``: the cursor of the plain menu on screen (the gender menu, the name menu, a yes/no)."""

    return read_symbol("gMenu", offset=2, size=1)[0]


def ruby_gender_cursor() -> int | None:
    """0 for the boy row and 1 for the girl row while the gender menu takes input, else ``None``."""

    if ruby_active_gender_task() != "Task_NewGameBirchSpeech_ChooseGender":
        return None
    return _menu_cursor()


def ruby_name_menu_cursor() -> int | None:
    """0 is NEW NAME and 1 to 4 are the preset names while the name menu takes input, else ``None``."""

    return _menu_cursor() if ruby_name_menu_active() else None


def observe_ruby_confirmation() -> EmeraldConfirmationObservation | None:
    """The yes/no prompt the new-game speech shows after the name ("So it's (name)?"), or ``None``.

    Only prompts this module recognizes are reported; the field-script yes/no boxes (starter nickname, "go see your rival") and the clock's confirmation
    are not written for Ruby yet and read as no prompt, never as another game's. ``gMenu.cursorPos`` is the row (0 YES, 1 NO), as ``sMenu`` is in Emerald.
    """

    active = _active_symbols()
    cursor = _menu_cursor()
    selected = (EmeraldConfirmationChoice.YES, EmeraldConfirmationChoice.NO)[cursor] if cursor in (0, 1) else None
    clock_confirm = native_symbol("Task_SetClock_HandleConfirmInput")
    if clock_confirm in active:
        # The wall clock's "Is this the correct time?" (wallclock.c ``Task_SetClock4``), the same menu and consequences as Emerald's.
        identity, question, consequences = clock_confirmation_fields()
        return EmeraldConfirmationObservation(
            active=True,
            selected=selected,
            input_ready=True,
            context=EmeraldConfirmationContext.UNKNOWN,
            task_name=clock_confirm,
            question_text=question,
            source_affordance=identity,
            script_identity=identity,
            consequences=consequences,
        )
    draw, process = native_symbol("Task_NewGameBirchSpeech_CreateNameYesNo"), native_symbol(
        "Task_NewGameBirchSpeech_ProcessNameYesNoMenu"
    )
    task_name = process if process in active else draw if draw in active else None
    if task_name is None:
        # A yes/no a field script raises (the starter's nickname, "go see your rival"): ``Task_HandleYesNoInput`` in both games, owned by the script on the stack.
        return observe_emerald_confirmation(menu_symbol="gMenu")
    return EmeraldConfirmationObservation(
        active=True,
        selected=selected,
        input_ready=task_name == process,
        context=EmeraldConfirmationContext.PLAYER_NAME,
        task_name=task_name,
    )


def observe_ruby_naming() -> EmeraldNamingObservation | None:
    """The naming screen's target, from ``namingScreenDataPtr`` (a pointer to a static struct), or ``None`` when no naming screen is up."""

    from modules.context import context
    from modules.keyboard import NamingScreenState, get_naming_screen_data
    from modules.memory import GameState, get_game_state

    # ``namingScreenDataPtr`` is a constant pointer to static memory, non-null even when no naming screen exists: the game state says whether one is up.
    if get_game_state() is not GameState.NAMING_SCREEN:
        return None
    pointer = unpack_uint32(read_symbol("namingScreenDataPtr", size=4))
    if pointer == 0:
        return None
    data = bytes(context.emulator.read_bytes(pointer, 0x46))
    target = _NAMING_SCREEN_TEMPLATES.get(data[0x01], EmeraldNamingTarget.UNKNOWN)
    screen = get_naming_screen_data()
    keyboard_ready = bool(
        screen is not None
        and getattr(screen, "enabled", False)
        and getattr(screen, "state", None) is NamingScreenState.HandleInput
    )
    species_id = species_name = pokemon_gender = personality = None
    if target in {EmeraldNamingTarget.POKEMON_NICKNAME, EmeraldNamingTarget.CAUGHT_POKEMON_NICKNAME}:
        from modules.pokemon import get_species_by_index

        species_id = unpack_uint16(data[0x3E:0x40])
        species_name = get_species_by_index(species_id).name
        pokemon_gender = {0: "male", 254: "female", 255: None}.get(unpack_uint16(data[0x40:0x42]))
        personality = unpack_uint32(data[0x42:0x46])
    return EmeraldNamingObservation(
        target, data[0x01], pointer, keyboard_ready, species_id, species_name, pokemon_gender, personality
    )


__all__ = [
    "observe_ruby_confirmation",
    "observe_ruby_menu",
    "observe_ruby_naming",
    "ruby_active_gender_task",
    "ruby_gender_cursor",
    "ruby_name_menu_active",
    "ruby_name_menu_cursor",
]
