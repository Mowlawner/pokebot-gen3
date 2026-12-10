"""Whether the game is in its new-game introduction.

Shared by the soft reset (it returns as soon as the introduction starts) and by the campaign's lifecycle classification (the introduction is a
fresh start, so the opening capability is selected). They must agree: when only the reset recognised the scene, the controller was released
into a game state the campaign called "unavailable", selected no objective and idled for good (FireRed supervised run 230443, after the lab
rival was lost: the controls guide was up and nothing answered it).
"""

from __future__ import annotations

from modules.context import context
from modules.memory import GameState, get_game_state
from modules.tasks import get_tasks

_FRLG_NEW_GAME_TASK_PREFIXES = ("Task_ControlsGuide", "Task_PikachuIntro", "Task_OakSpeech")


def new_game_has_begun() -> bool:
    """Whether the game is in its new-game introduction (the controls guide and Oak's speech, or Birch's speech, then the player-name screen)."""

    try:
        if get_game_state() is GameState.NAMING_SCREEN:
            return True
        if getattr(getattr(context, "rom", None), "is_frlg", False):
            # FireRed and LeafGreen open with the controls guide, then Oak's introduction (Pikachu intro, then the speech whose tasks the opening
            # observer knows), not Birch's speech (live FireRed run 26, after the lab rival was lost).
            from modules.nuzlocke.frlg_opening_observation import observe_frlg_opening

            return observe_frlg_opening() is not None or any(
                str(name).startswith(_FRLG_NEW_GAME_TASK_PREFIXES)
                for name in (task.symbol for task in get_tasks() or ())
            )
        return any(
            str(getattr(task, "symbol", task)).startswith("Task_NewGameBirchSpeech") for task in get_tasks() or ()
        )
    except (KeyError, RuntimeError, TypeError, ValueError):
        return False
