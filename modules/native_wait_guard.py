"""Release a script that waits for A or B when nothing else is answering it.

A sign's message, a trainer's last text box and similar scripts end in the ``WaitForAorBPress`` native. The interaction classifier reports that phase
(``SCRIPT_NATIVE_WAIT``) as ``UNKNOWN`` because it has no input action of its own, so any capability that is not itself a dialogue handler never presses
A: the game waits for ever. Audit 2026-12-09, run ``e1``: a training walk bumped the Viridian Forest exit sign at (6,12), the message printed, and
the campaign sat on it for 340,000 frames (the stall detector soft-reset eight times without touching the game, because nothing was wrong with the
planner). The Emerald capability loop already had this release for itself; this is the same rule for the campaign mode as a whole.

The guard counts consecutive frames of the wait and presses A every ``press_every`` frames once it has lasted ``release_after`` frames, which leaves
any dialogue handler that does act time to do so first.
"""

from __future__ import annotations

from typing import Callable

RELEASE_AFTER_FRAMES = 90
PRESS_EVERY_FRAMES = 30


class NativeWaitGuard:
    def __init__(
        self,
        is_waiting: Callable[[], bool],
        press_a: Callable[[], None],
        *,
        release_after: int = RELEASE_AFTER_FRAMES,
        press_every: int = PRESS_EVERY_FRAMES,
        report: Callable[[int, int], None] = lambda frames, presses: None,
    ) -> None:
        self._is_waiting = is_waiting
        self._press_a = press_a
        self._release_after = release_after
        self._press_every = press_every
        self._report = report
        self.frames = 0
        self.presses = 0

    def step(self) -> bool:
        """Call once per frame. Returns whether A was pressed this frame."""

        try:
            waiting = bool(self._is_waiting())
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            waiting = False
        if not waiting:
            self.frames = 0
            return False
        self.frames += 1
        if self.frames < self._release_after or (self.frames - self._release_after) % self._press_every:
            return False
        self._press_a()
        self.presses += 1
        if self.presses == 1 or self.presses % 10 == 0:
            self._report(self.frames, self.presses)
        return True


def live_native_wait() -> bool:
    """Whether the ROM is standing in a ``WaitForAorBPress`` script wait on the overworld, read from the live game."""

    from modules.interaction_state import GameState, InteractionPhase, observe_interaction
    from modules.tasks import get_global_script_context

    script_context = get_global_script_context()
    if script_context is None or script_context.native_function_name != "WaitForAorBPress":
        return False  # the cheap check first: this runs every frame
    interaction = observe_interaction()
    return interaction.game_state is GameState.OVERWORLD and interaction.interaction_phase in (
        InteractionPhase.SCRIPT_NATIVE_WAIT,
        InteractionPhase.FIELD_MESSAGE_INPUT_WAIT,
    )


def live_guard() -> NativeWaitGuard:
    from modules.console import print_always
    from modules.context import context

    def press() -> None:
        (getattr(context.emulator, "press_button_fresh", None) or context.emulator.press_button)("A")

    def report(frames: int, presses: int) -> None:
        print_always(
            lambda: f"CAMPAIGN_NATIVE_WAIT_RELEASE: the ROM has waited for A or B for {frames} frames with nothing acting on it; pressed A {presses} time(s)"
        )

    return NativeWaitGuard(live_native_wait, press, report=report)


ORPHANED_START_MENU_RELEASE_AFTER_FRAMES = 600
ORPHANED_START_MENU_PRESS_EVERY_FRAMES = 60


def live_start_menu_open() -> bool:
    """Whether the overworld start menu is open, read from the live game (the cheap check first: this runs every frame)."""

    from modules.memory import GameState, get_game_state
    from modules.menu_parsers import parse_start_menu

    return get_game_state() is GameState.OVERWORLD and bool(parse_start_menu()["open"])


def live_start_menu_guard() -> NativeWaitGuard:
    """Close a start menu that stays open with nothing acting on it, with B.

    Validation round 12a (Emerald, Petalburg Woods): a poison cure from the bag failed (``Bag menu did not become input-ready``) and dropped the
    recovery that had opened the start menu. The menu stayed open on the BAG entry for 33,000 frames: the avatar cannot move under it, the script
    wait guard above sees no script, and the stall detector soft-reset without touching the game. A menu the navigators use is never open for
    ``ORPHANED_START_MENU_RELEASE_AFTER_FRAMES`` (ten seconds) without a press; one that is, is orphaned.
    """

    from modules.console import print_always
    from modules.context import context

    def press() -> None:
        (getattr(context.emulator, "press_button_fresh", None) or context.emulator.press_button)("B")

    def report(frames: int, presses: int) -> None:
        print_always(
            lambda: f"CAMPAIGN_START_MENU_RELEASE: the start menu has been open for {frames} frames with nothing acting on it; pressed B {presses} time(s)"
        )

    return NativeWaitGuard(
        live_start_menu_open,
        press,
        release_after=ORPHANED_START_MENU_RELEASE_AFTER_FRAMES,
        press_every=ORPHANED_START_MENU_PRESS_EVERY_FRAMES,
        report=report,
    )
