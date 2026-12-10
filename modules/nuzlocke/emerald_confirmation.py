"""Task-backed observations of Emerald's two-row confirmation menus.

Emerald's normal yes/no menus share ``menu.c``'s ``sMenu`` state.  The
selected row is ``struct Menu.cursorPos`` (offset 2), while the active task
identifies both whether the menu is ready for input and, when available, the
semantic owner of the prompt.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

from modules.memory import read_symbol
from modules.tasks import get_global_script_context, get_tasks
from modules.semantic_choices import ChoiceConsequence, ConsequenceKnowledge, DialogueChoice


class EmeraldConfirmationChoice(Enum):
    """Rows available in Emerald's standard yes/no confirmation menu."""

    YES = auto()
    NO = auto()


class EmeraldConfirmationContext(Enum):
    """Semantic prompt owners recognized from task and script observations."""

    PLAYER_NAME = auto()
    POKEMON_NICKNAME = auto()
    GO_SEE_RIVAL = auto()
    UNKNOWN = auto()


@dataclass(frozen=True, slots=True)
class EmeraldConfirmationObservation:
    """ROM-backed yes/no prompt state and its known consequences."""

    active: bool
    selected: EmeraldConfirmationChoice | None
    input_ready: bool
    context: EmeraldConfirmationContext = EmeraldConfirmationContext.UNKNOWN
    task_name: str | None = None
    question_text: str | None = None
    options: tuple[str, ...] = ("YES", "NO")
    source_affordance: str | None = None
    script_identity: str | None = None
    consequences: tuple[ChoiceConsequence, ...] = ()

    @property
    def dialogue_choice(self) -> DialogueChoice:
        """Adapt this confirmation observation to the shared choice model."""

        return DialogueChoice(
            question_text=self.question_text,
            options=self.options,
            selected_option=self.selected.name if self.selected is not None else None,
            source_affordance=self.source_affordance,
            script_identity=self.script_identity,
            consequences=self.consequences,
        )


_PLAYER_NAME_TASKS = {
    "Task_NewGameBirchSpeech_CreateNameYesNo",
    "Task_NewGameBirchSpeech_ProcessNameYesNoMenu",
}
_CLOCK_CONFIRM_TASKS = {
    "Task_SetClock_HandleConfirmInput"
}  # Emerald's name; Ruby's task is reported by ``ruby_opening_observation``
_READY_TASKS = {
    "Task_NewGameBirchSpeech_ProcessNameYesNoMenu",
    "Task_HandleYesNoInput",
}
_STARTER_NICKNAME_SCRIPT = "LittlerootTown_ProfessorBirchsLab_EventScript_GiveStarterEvent"
_GO_SEE_RIVAL_SCRIPT = "LittlerootTown_ProfessorBirchsLab_EventScript_GoSeeRival"


_FRLG_MULTICHOICE_TASK = "Task_MultichoiceMenu_HandleInput"


def _frlg_two_row_multichoice_active() -> bool:
    """FireRed/LeafGreen's field yes/no that is a ``multichoice`` (the Pokémon Center nurse's "Shall I heal your POKéMON?").

    The same task also runs bigger menus (the PC's main menu has four rows), so it only reads as a confirmation while ``sMenu`` has exactly two rows
    (``minCursorPos`` 0, ``maxCursorPos`` 1; bytes 3 and 4 of ``struct Menu``, the layout every game shares).
    """

    try:
        from modules.context import context

        if not getattr(getattr(context, "rom", None), "is_frlg", False):
            return False
        if not any(task.symbol == _FRLG_MULTICHOICE_TASK for task in get_tasks() or ()):
            return False
        menu = read_symbol("sMenu", offset=0, size=5)
        return (menu[3], menu[4]) == (0, 1)
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        return False


def _active_confirmation_task() -> str | None:
    """Find the active ROM task that owns a recognized confirmation menu."""

    if _frlg_two_row_multichoice_active():
        return _FRLG_MULTICHOICE_TASK
    try:
        for task in get_tasks() or ():
            name = task.symbol
            # This deliberately recognizes task-owned menu handlers, not
            # text or pixels.  New prompt implementations remain observable
            # as UNKNOWN until their handler is classified here.
            if (
                name in _PLAYER_NAME_TASKS
                or name in _CLOCK_CONFIRM_TASKS
                or (
                    name.startswith("Task_")
                    and "YesNo" in name
                    and ("Process" in name or "Handle" in name or "Create" in name)
                )
            ):
                return name
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        return None
    return None


def clock_confirmation_fields() -> tuple[str, str, tuple[ChoiceConsequence, ...]]:
    """The script identity, the question and the two known consequences of the wall clock's "Is this the correct time?" menu (both games).

    This is ROM metadata, not policy: the script's two continuations have been verified against the live ROM. Policy still chooses by desired fact,
    and remains conservative for unknown scripts.
    """

    return (
        "PlayersHouse_2F_EventScript_SetWallClock",
        "Is this the correct time?",
        (
            ChoiceConsequence(
                "YES",
                ConsequenceKnowledge.KNOWN,
                {"wall_clock_set": True},
                True,
                "accept displayed time and finish clock initialization",
            ),
            ChoiceConsequence(
                "NO",
                ConsequenceKnowledge.KNOWN,
                {"wall_clock_set": False},
                False,
                "return to clock configuration",
            ),
        ),
    )


def observe_emerald_confirmation(menu_symbol: str = "sMenu") -> EmeraldConfirmationObservation | None:
    """Observe an active yes/no task, or ``None`` outside one.

    ``menu_symbol`` names the plain-menu state whose byte at offset 2 is the row: Emerald's ``sMenu``, Ruby and Sapphire's ``gMenu`` (both are ``struct Menu``).
    """
    task_name = _active_confirmation_task()
    if task_name is None:
        return None

    selected = None
    try:
        cursor = read_symbol(menu_symbol, offset=0x02, size=1)[0]
        selected = (EmeraldConfirmationChoice.YES, EmeraldConfirmationChoice.NO)[cursor]
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        pass

    context = (
        EmeraldConfirmationContext.PLAYER_NAME
        if task_name in _PLAYER_NAME_TASKS
        else EmeraldConfirmationContext.UNKNOWN
    )
    if task_name == "Task_HandleYesNoInput":
        try:
            script = get_global_script_context()
            stack = tuple(script.stack or ()) if script is not None else ()
            # At the menu boundary the active script can be represented either
            # as the current function or as an entry in the return stack.
            # Treat both forms as the same observed ROM ownership; otherwise
            # this real prompt becomes UNKNOWN and the dispatcher waits.
            script_function = getattr(script, "script_function_name", None) if script is not None else None
            if _STARTER_NICKNAME_SCRIPT in stack or script_function == _STARTER_NICKNAME_SCRIPT:
                context = EmeraldConfirmationContext.POKEMON_NICKNAME
            elif _GO_SEE_RIVAL_SCRIPT in stack or script_function == _GO_SEE_RIVAL_SCRIPT:
                context = EmeraldConfirmationContext.GO_SEE_RIVAL
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
            pass
    input_ready = task_name in _READY_TASKS or (
        ("Process" in task_name or "Handle" in task_name) and "Create" not in task_name
    )
    script_identity = None
    question_text = None
    consequences = ()
    if task_name in _CLOCK_CONFIRM_TASKS:
        script_identity, question_text, consequences = clock_confirmation_fields()
    elif context is EmeraldConfirmationContext.GO_SEE_RIVAL:
        script_identity = _GO_SEE_RIVAL_SCRIPT
        question_text = "Go see your rival?"
    return EmeraldConfirmationObservation(
        active=True,
        selected=selected,
        input_ready=input_ready,
        context=context,
        task_name=task_name,
        question_text=question_text,
        source_affordance=script_identity,
        script_identity=script_identity,
        consequences=consequences,
    )


__all__ = [
    "EmeraldConfirmationChoice",
    "EmeraldConfirmationContext",
    "EmeraldConfirmationObservation",
    "clock_confirmation_fields",
    "observe_emerald_confirmation",
]
