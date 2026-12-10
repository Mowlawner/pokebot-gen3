"""FireRed and LeafGreen: readers for the title menu and Oak's new-game speech (pret/pokefirered ``ce6406d8``, observed on the FireRed Rev 1 and LeafGreen Rev 0 ROMs).

The FRLG opening is not Emerald's with other names, so these readers return their own small observation types instead of the Emerald-typed ones:

* **Main menu** (``main_menu.c``). One task, ``Task_ExecuteMainMenuSelection``, owns the input. ``data[0]`` is the menu type (0 NEW GAME only, 1 CONTINUE and NEW
  GAME, 2 CONTINUE, NEW GAME and MYSTERY GIFT) and ``data[1]`` the cursor. There is no OPTION entry; options live in the Start menu once the game runs.
* **Oak's speech** (``oak_speech.c``). One task per step (``Task_OakSpeech_*``). The gender menu, the "is this name right" yes/no and the rival's name menu are plain menus whose
  cursor is ``sMenu.cursorPos``. The PLAYER's name goes straight to the naming screen; only the RIVAL's name offers a menu (NEW NAME and four presets,
  ``Task_OakSpeech_HandleRivalNameInput``, whose name is misleading: it serves both names but the player's never reaches it).
* **Naming screen**. ``sNamingScreen`` points at a heap struct whose ``templateNum`` is at 0x1E2C: 0 player, 1 box, 2 caught Pokémon, 3 nickname, 4 rival.

Pure reading: nothing here presses a button.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from modules.memory import read_symbol, unpack_uint32
from modules.tasks import get_tasks


class FrlgMainMenuItem(Enum):
    CONTINUE = "continue"
    NEW_GAME = "new_game"
    MYSTERY_GIFT = "mystery_gift"


_MAIN_MENU_ITEMS = {
    0: (FrlgMainMenuItem.NEW_GAME,),
    1: (FrlgMainMenuItem.CONTINUE, FrlgMainMenuItem.NEW_GAME),
    2: (FrlgMainMenuItem.CONTINUE, FrlgMainMenuItem.NEW_GAME, FrlgMainMenuItem.MYSTERY_GIFT),
}

MAIN_MENU_INPUT_TASK = "Task_ExecuteMainMenuSelection"


@dataclass(frozen=True, slots=True)
class FrlgMainMenuObservation:
    menu_type: int
    cursor: int
    selected: FrlgMainMenuItem | None
    input_ready: bool = True


def main_menu_item(menu_type: int | None, cursor: int | None) -> FrlgMainMenuItem | None:
    if menu_type is None or cursor is None:
        return None
    items = _MAIN_MENU_ITEMS.get(menu_type)
    return items[cursor] if items is not None and 0 <= cursor < len(items) else None


def observe_frlg_main_menu() -> FrlgMainMenuObservation | None:
    """The title screen's main menu, while its input task is the active one."""

    for task in get_tasks() or ():
        if task.symbol == MAIN_MENU_INPUT_TASK:
            menu_type, cursor = task.data_value(0), task.data_value(1)
            return FrlgMainMenuObservation(menu_type, cursor, main_menu_item(menu_type, cursor))
    return None


class FrlgOpeningStep(Enum):
    SPEECH = "speech"  # Oak's introduction text and its sprites: A advances the text
    ASK_GENDER = "ask_gender"  # the question is printing; the menu is not up yet
    GENDER_MENU = "gender_menu"  # input: cursor 0 boy, 1 girl
    NAMING = "naming"  # "your name?", the fade into the naming screen and the screen itself (the player's and the rival's share these tasks; ``observe_frlg_naming`` says whose)
    CONFIRM_NAME = "confirm_name"  # "so your name is ...?" printing
    CONFIRM_NAME_MENU = "confirm_name_menu"  # input: cursor 0 yes, 1 no
    RIVAL_NAME_QUESTION = "rival_name_question"  # the rival's name question printing and the menu being drawn
    RIVAL_NAME_MENU = "rival_name_menu"  # input: cursor 0 NEW NAME, 1 to 4 presets
    FINISHING = "finishing"  # "let's go" and the exit animation


# Task -> (step, takes input). Every ``Task_OakSpeech_*`` of the ROM is listed (39): a task not here is not part of the speech and reads as no step.
_OAK_SPEECH_TASKS: dict[str, tuple[FrlgOpeningStep, bool]] = {
    "Task_OakSpeech_Init": (FrlgOpeningStep.SPEECH, False),
    "Task_OakSpeech_WelcomeToTheWorld": (FrlgOpeningStep.SPEECH, False),
    "Task_OakSpeech_ThisWorld": (FrlgOpeningStep.SPEECH, False),
    "Task_OakSpeech_ReleaseNidoranFFromPokeBall": (FrlgOpeningStep.SPEECH, False),
    "Task_OakSpeech_IsInhabitedFarAndWide": (FrlgOpeningStep.SPEECH, False),
    "Task_OakSpeech_IStudyPokemon": (FrlgOpeningStep.SPEECH, False),
    "Task_OakSpeech_ReturnNidoranFToPokeBall": (FrlgOpeningStep.SPEECH, False),
    "Task_OakSpeech_TellMeALittleAboutYourself": (FrlgOpeningStep.SPEECH, False),
    "Task_OakSpeech_FadeOutOak": (FrlgOpeningStep.SPEECH, False),
    "Task_OakSpeech_AskPlayerGender": (FrlgOpeningStep.ASK_GENDER, False),
    "Task_OakSpeech_ShowGenderOptions": (FrlgOpeningStep.ASK_GENDER, False),
    "Task_OakSpeech_HandleGenderInput": (FrlgOpeningStep.GENDER_MENU, True),
    "Task_OakSpeech_ClearGenderWindows": (FrlgOpeningStep.NAMING, False),
    "Task_OakSpeech_LoadPlayerPic": (FrlgOpeningStep.NAMING, False),
    "Task_OakSpeech_YourNameWhatIsIt": (FrlgOpeningStep.NAMING, False),
    "Task_OakSpeech_FadeOutForPlayerNamingScreen": (FrlgOpeningStep.NAMING, False),
    "Task_OakSpeech_DoNamingScreen": (FrlgOpeningStep.NAMING, False),
    "Task_OakSpeech_ConfirmName": (FrlgOpeningStep.CONFIRM_NAME, False),
    "Task_OakSpeech_HandleConfirmNameInput": (FrlgOpeningStep.CONFIRM_NAME_MENU, True),
    "Task_OakSpeech_FadeOutPlayerPic": (FrlgOpeningStep.RIVAL_NAME_QUESTION, False),
    "Task_OakSpeech_FadeOutRivalPic": (FrlgOpeningStep.RIVAL_NAME_QUESTION, False),
    "Task_OakSpeech_FadeInRivalPic": (FrlgOpeningStep.RIVAL_NAME_QUESTION, False),
    "Task_OakSpeech_AskRivalsName": (FrlgOpeningStep.RIVAL_NAME_QUESTION, False),
    "Task_OakSpeech_MoveRivalDisplayNameOptions": (FrlgOpeningStep.RIVAL_NAME_QUESTION, False),
    "Task_OakSpeech_RepeatNameQuestion": (FrlgOpeningStep.RIVAL_NAME_QUESTION, False),
    "Task_OakSpeech_HandleRivalNameInput": (FrlgOpeningStep.RIVAL_NAME_MENU, True),
    "Task_OakSpeech_ReshowPlayersPic": (FrlgOpeningStep.FINISHING, False),
    "Task_OakSpeech_LetsGo": (FrlgOpeningStep.FINISHING, False),
    "Task_OakSpeech_FadeOutBGM": (FrlgOpeningStep.FINISHING, False),
    "Task_OakSpeech_SetUpExitAnimation": (FrlgOpeningStep.FINISHING, False),
    "Task_OakSpeech_SetUpShrinkPlayerPic": (FrlgOpeningStep.FINISHING, False),
    "Task_OakSpeech_ShrinkPlayerPic": (FrlgOpeningStep.FINISHING, False),
    "Task_OakSpeech_SetUpDestroyPlatformSprites": (FrlgOpeningStep.FINISHING, False),
    "Task_OakSpeech_DestroyPlatformSprites": (FrlgOpeningStep.FINISHING, False),
    "Task_OakSpeech_SetUpFadePlayerPicWhite": (FrlgOpeningStep.FINISHING, False),
    "Task_OakSpeech_FadePlayerPicWhite": (FrlgOpeningStep.FINISHING, False),
    "Task_OakSpeech_FadePlayerPicToBlack": (FrlgOpeningStep.FINISHING, False),
    "Task_OakSpeech_WaitForFade": (FrlgOpeningStep.FINISHING, False),
    "Task_OakSpeech_FreeResources": (FrlgOpeningStep.FINISHING, False),
}


@dataclass(frozen=True, slots=True)
class FrlgOpeningObservation:
    step: FrlgOpeningStep
    task: str
    input_ready: bool
    # ``sMenu.cursorPos`` while a menu takes input (gender, name confirmation, rival name), else ``None``.
    cursor: int | None = None


def menu_cursor() -> int:
    """``sMenu.cursorPos``: the cursor of the plain menu on screen (``struct Menu`` in ``menu.c``; ``cursorPos`` is an ``s8`` at offset 2)."""

    value = read_symbol("sMenu", offset=2, size=1)[0]
    return value - 256 if value > 127 else value


def observe_frlg_opening() -> FrlgOpeningObservation | None:
    """Oak's speech: the current step, whether it takes input, and the menu cursor when one does. ``None`` when no speech task is active."""

    for task in get_tasks() or ():
        entry = _OAK_SPEECH_TASKS.get(task.symbol)
        if entry is not None:
            step, takes_input = entry
            return FrlgOpeningObservation(step, task.symbol, takes_input, menu_cursor() if takes_input else None)
    return None


class FrlgNamingTarget(Enum):
    PLAYER = 0
    BOX = 1
    CAUGHT_POKEMON = 2
    NICKNAME = 3
    RIVAL = 4
    UNKNOWN = -1


_NAMING_TEMPLATE_OFFSET = 0x1E2C


_NAMING_SPECIES_OFFSET = (
    0x1E34  # ``monSpecies`` (u16) and ``monGender`` (u16: 0 male, 254 female, 255 none) follow the destination pointer
)


@dataclass(frozen=True, slots=True)
class FrlgNamingObservation:
    target: FrlgNamingTarget
    template: int
    keyboard_ready: bool
    species_id: int | None = None
    species_name: str | None = None
    pokemon_gender: str | None = None  # "male", "female" or ``None`` (genderless or not a Pokémon screen)


def observe_frlg_naming() -> FrlgNamingObservation | None:
    """The naming screen's target and whether its keyboard takes input, or ``None`` when no naming screen is up."""

    from modules.context import context
    from modules.keyboard import NamingScreenState, get_naming_screen_data
    from modules.memory import GameState, get_game_state

    if get_game_state() is not GameState.NAMING_SCREEN:
        return None
    pointer = unpack_uint32(read_symbol("sNamingScreen", size=4))
    if pointer == 0:
        return None
    template = bytes(context.emulator.read_bytes(pointer + _NAMING_TEMPLATE_OFFSET, 1))[0]
    try:
        target = FrlgNamingTarget(template)
    except ValueError:
        target = FrlgNamingTarget.UNKNOWN
    screen = get_naming_screen_data()
    ready = bool(
        screen is not None
        and getattr(screen, "enabled", False)
        and getattr(screen, "state", None) is NamingScreenState.HandleInput
    )
    species_id = species_name = pokemon_gender = None
    if target in (FrlgNamingTarget.NICKNAME, FrlgNamingTarget.CAUGHT_POKEMON):
        from modules.memory import unpack_uint16
        from modules.pokemon import get_species_by_index

        data = bytes(context.emulator.read_bytes(pointer + _NAMING_SPECIES_OFFSET, 4))
        species_id = unpack_uint16(data[0:2])
        species_name = get_species_by_index(species_id).name
        pokemon_gender = {0: "male", 254: "female"}.get(unpack_uint16(data[2:4]))
    return FrlgNamingObservation(target, template, ready, species_id, species_name, pokemon_gender)


__all__ = [
    "FrlgMainMenuItem",
    "FrlgMainMenuObservation",
    "FrlgNamingObservation",
    "FrlgNamingTarget",
    "FrlgOpeningObservation",
    "FrlgOpeningStep",
    "main_menu_item",
    "menu_cursor",
    "observe_frlg_main_menu",
    "observe_frlg_naming",
    "observe_frlg_opening",
]
