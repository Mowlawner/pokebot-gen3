from types import GeneratorType
from typing import Iterable

from modules.context import context
from modules.console import diagnostic_print, print_always


def clear_transient_battle_message() -> None:
    """Clear only the single current-battle GUI status slot."""
    context.message = ""


from modules.debug import debug
from modules.encounter import handle_encounter, EncounterInfo, log_encounter
from modules.map_data import MapFRLG, MapRSE, is_safari_map
from modules.memory import (
    GameState,
    get_game_state,
    get_game_state_symbol,
    read_symbol,
    unpack_uint32,
    unpack_uint16,
)
from modules.menuing import (
    MenuWrapper,
    should_check_for_pickup,
    RotatePokemon,
    take_held_items_from_multiple_party_pokemon,
    get_items_available_for_pickup,
)
from modules.nuzlocke.held_item_policy import evaluate_held_item, party_held_items_needing_removal
from modules.player import (
    TileTransitionState,
    get_player_avatar,
    player_avatar_is_standing_still,
)
from modules.pokemon import StatusCondition, clear_opponent, get_opponent
from modules.pokemon_party import get_party
from modules.tasks import (
    get_global_script_context,
    is_field_message_task_waiting_for_input,
    task_is_active,
    get_task,
    get_tasks,
)
from ._interface import BattleAction, BotListener, BotMode, BotModeError, FrameInfo
from .util import isolate_inputs, save_the_game, leave_safari_zone
from ..battle_handler import handle_battle
from ..battle_state import (
    battle_is_active,
    get_last_battle_outcome,
    BattleOutcome,
    get_encounter_type,
    EncounterType,
    get_battle_state,
    BattleType,
    get_main_battle_callback,
    HandledBattleResult,
)
from ..battle_strategies import DefaultBattleStrategy, BattleStrategy
from ..battle_strategies.catch import CatchStrategy
from ..battle_strategies.nuzlocke_level_balancing import (
    NuzlockeCaptureStrategy,
    NuzlockeLevelBalancingBattleStrategy,
)
from ..battle_strategies.run_away import RunAwayStrategy
from ..fishing import FishingAttempt, FishingRod, FishingResult
from ..keyboard import handle_naming_screen
from ..plugins import (
    plugin_battle_started,
    plugin_battle_ended,
    plugin_whiteout,
    plugin_egg_hatched,
    plugin_wild_encounter_visible,
    plugin_egg_starting_to_hatch,
    plugin_should_nickname_pokemon,
    plugin_picked_up_items,
)
from ..state_cache import state_cache
from ..text_printer import get_text_printer, TextPrinterState


def _ensure_plugin_hook_will_run(generator: Iterable) -> None:
    """
    Executes a plugin hook.

    This will either add the generator to the controller stack (which means it will be
    run for each frame -- which could be used to add delays etc.)

    Or, if the bot is in Manual mode and thus the controller stack would not be executed
    it will unroll the generator loop right here and now.

    :param generator: The generator to be executed.
    """
    if context.bot_mode == "Manual":
        for _ in generator:
            pass
    else:
        context.controller_stack.append(generator)


def _battle_return_to_field_complete(frame: FrameInfo) -> bool:
    """Whether the ROM has finished its battle-to-field transition.

    Avatar motion is deliberately not part of this boundary.  The return
    callback/tasks are the synchronization points owned by the battle engine.
    A script may still be active after those signals clear: Emerald commonly
    starts a post-battle movement or dialogue script on the same handoff. That
    script belongs to the overworld/campaign controller, so it must not keep
    the battle controller parked until the whole scene finishes.
    """
    callback_ok = get_game_state_symbol() not in ("CB2_RETURNTOFIELD", "CB2_RETURNTOFIELDLOCAL")
    battle_start_absent = "Task_BattleStart" not in frame.active_tasks
    no_script_absent = "Task_ReturnToFieldNoScript" not in frame.active_tasks
    continue_music_absent = "Task_ReturnToFieldContinueScriptPlayMapMusic" not in frame.active_tasks
    mpl_absent = "task_mpl_807E3C8" not in frame.active_tasks
    script_context = get_global_script_context()
    script_active = bool(script_context is not None and script_context.is_active)
    complete = callback_ok and no_script_absent and continue_music_absent and mpl_absent
    diagnostic_print(
        lambda: (
            "BATTLE_RETURN_GATE: "
            f"frame={getattr(context, 'frame', None)!r} complete={complete!r} "
            f"game_state={get_game_state().name!r} game_state_symbol={get_game_state_symbol()!r} "
            f"task_battle_start={not battle_start_absent!r} return_no_script={not no_script_absent!r} "
            f"return_continue_music={not continue_music_absent!r} task_mpl={not mpl_absent!r} "
            f"script_active={script_active!r}"
        ),
        trace=True,
    )
    return complete


class BattleListener(BotListener):
    # A normal Emerald party rotation completes well within this window. A
    # watchdog is still necessary because menu navigators depend on ROM task
    # transitions and must not be allowed to retain the campaign controller
    # forever after a malformed/stale battle handoff.
    # Opening the party menu, switching the two slots, closing it, and
    # waiting through Emerald's fade before the reopened Start menu becomes
    # input-ready can take a little over 180 application frames. Keep this
    # bounded, but leave room for the ROM-owned callback/fade sequence.
    _POST_BATTLE_ROTATION_TIMEOUT_FRAMES = 300

    battle_states = (
        GameState.BATTLE,
        GameState.BATTLE_STARTING,
        GameState.BATTLE_ENDING,
    )

    def __init__(self):
        self._in_battle = False
        self._unowned_battle_frames = 0
        self._unowned_battle_reported = False
        self._stale_party_menu_cleanup_frames = 0
        self._reported_start_of_battle = False
        self._active_wild_encounter: EncounterInfo | None = None
        self._reported_wild_encounter_visible = False
        self._was_starting_to_become_visible = False
        self._reported_end_of_battle = False
        self._current_action: BattleAction | None = None
        self._post_battle_wait_frames = 0
        self._post_battle_message_input_issued = False
        # ``rotate_lead_pokemon`` owns the party menu after a battle.  The
        # stale-menu recovery below must not interpret its intentional
        # ``Task_HandleChooseMonInput`` as a leftover replacement prompt.
        self._post_battle_rotation_active = False
        # 0 = no stale-menu cleanup, 1 = party menu closed, waiting for the
        # owning start menu to appear, 2 = start menu appeared and needs one
        # task tick before input, 3 = start-menu close requested.
        self._stale_party_menu_cleanup_stage = 0

    @staticmethod
    def _is_restored_battle_party_selection(frame: FrameInfo) -> bool:
        """Recognize a battle resumed from a save-state at party selection.

        Emerald uses ``GameState.PARTY_MENU`` while asking the player to send
        out a replacement Pokémon.  That state is also used by ordinary field
        party-menu interactions, so the listener must require battle-owned ROM
        evidence before taking control.  The choose-mon task is the strongest
        signal; the trainer-battle scripts cover the short transition where
        the task has not been installed yet.
        """
        if frame.game_state is not GameState.PARTY_MENU:
            return False
        if not (
            frame.task_is_active("Task_HandleChooseMonInput")
            or any(
                frame.script_is_active(script_name)
                for script_name in (
                    "EventScript_DoTrainerBattle",
                    "EventScript_DoTrainerBattleFromApproach",
                )
            )
        ):
            return False
        # A stale choose-mon task can survive a completed trainer battle in a
        # save-state.  It is not a restored battle selection unless the ROM's
        # battle callback is still active and the outcome is unresolved.
        try:
            if not battle_is_active() or get_last_battle_outcome() is not BattleOutcome.InProgress:
                return False
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            return False
        return True

    @staticmethod
    def _controller_boundary_snapshot() -> str:
        try:
            avatar = get_player_avatar()
            location = (avatar.map_group_and_number, avatar.local_coordinates)
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
            location = None
        try:
            script = get_global_script_context()
            script_stack = script.stack if script is not None and script.is_active else []
            native_callback = script.native_function_name if script is not None else None
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
            script_stack = None
            native_callback = None
        try:
            active_tasks = [task.symbol for task in (get_tasks() or [])]
        except Exception:
            active_tasks = None
        try:
            printer = get_text_printer()
            printer_state = (printer.active, getattr(printer.state, "name", printer.state))
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
            printer_state = None
        return (
            f"location={location!r} game_state={get_game_state()!r} "
            f"script_stack={script_stack!r} active_tasks={active_tasks!r} "
            f"native_callback={native_callback!r} printer={printer_state!r} "
            f"controllers={[controller.__qualname__ for controller in context.controller_stack]!r} "
            f"mode={context.bot_mode!r}"
        )

    _UNOWNED_BATTLE_REPORT_FRAMES = 600
    _STALE_PARTY_MENU_CLEANUP_MAX_FRAMES = (
        600  # the whole cleanup (B, the Start menu's fade, a second B) takes well under this
    )

    def _report_unowned_battle(self, frame: FrameInfo) -> None:
        """Say so when the ROM has been in a battle for a long time and no battle controller is on the stack (whatever this listener believes it reported).

        A live FireRed run stood in a wild battle's intro text for 14 minutes with the campaign's restock walker observing the overworld every frame and no
        ``BATTLE_START`` logged; nothing recorded this listener's flags, so the cause could not be read from the log. Printed once per battle.
        """

        owned = any(
            any(name in controller.__qualname__ for name in ("fight", "catch", "run_away", "handle_battle"))
            for controller in context.controller_stack
        )
        if frame.game_state in self.battle_states and not owned:
            self._unowned_battle_frames += 1
        else:
            self._unowned_battle_frames = 0
            self._unowned_battle_reported = False
            return
        if self._unowned_battle_frames == self._UNOWNED_BATTLE_REPORT_FRAMES and not self._unowned_battle_reported:
            self._unowned_battle_reported = True
            print_always(
                lambda: (
                    "BATTLE_UNOWNED: "
                    f"frames={self._unowned_battle_frames!r} in_battle={self._in_battle!r} reported_start={self._reported_start_of_battle!r} "
                    f"reported_end={self._reported_end_of_battle!r} game_state={frame.game_state.name!r} "
                    f"stale_menu_stage={self._stale_party_menu_cleanup_stage!r} "
                    f"post_battle_rotation_active={getattr(self, '_post_battle_rotation_active', None)!r} "
                    + self._controller_boundary_snapshot()
                )
            )

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        self._report_unowned_battle(frame)
        if self._dismiss_stale_completed_battle_party_menu(frame):
            return
        restored_battle_party_selection = self._is_restored_battle_party_selection(frame)
        if (not self._in_battle or self._reported_end_of_battle) and (
            frame.game_state in self.battle_states
            or frame.task_is_active("Task_BattleStart")
            or restored_battle_party_selection
        ):
            self._in_battle = True
            diagnostic_print(
                lambda: f"BATTLE_OWNERSHIP_CHANGE: frame={getattr(context, 'frame', None)!r} old=False new=True game_state={frame.game_state.name!r}",
                trace=True,
            )
            self._reported_start_of_battle = False
            self._active_wild_encounter = None
            self._reported_wild_encounter_visible = False
            self._was_starting_to_become_visible = False
            self._reported_end_of_battle = False
            self._current_action = None
            self._post_battle_wait_frames = 0
            self._post_battle_message_input_issued = False
            self._stale_party_menu_cleanup_stage = 0

            if restored_battle_party_selection:
                # The battle-start frame occurred before this process was
                # restored.  Replaying on_battle_started would duplicate
                # encounter/battle history and could choose a new strategy;
                # the ROM is already waiting for the next party member, so
                # resume with the normal battle controller directly.
                restored_strategy_factory = getattr(bot_mode, "battle_strategy_for_restored_battle", None)
                restored_strategy = restored_strategy_factory() if callable(restored_strategy_factory) else None
                if restored_strategy is None:
                    if context.bot_mode == "Campaign Progression":
                        restored_strategy = NuzlockeLevelBalancingBattleStrategy()
                    else:
                        requires_explicit_policy = getattr(bot_mode, "requires_explicit_battle_policy", None)
                        if callable(requires_explicit_policy) and requires_explicit_policy():
                            raise BotModeError(
                                "Campaign Progression resumed a battle without an explicit battle strategy."
                            )
                        restored_strategy = DefaultBattleStrategy()
                self._reported_start_of_battle = True
                self._current_action = BattleAction.Fight
                context.controller_stack.append(self.fight(restored_strategy))

        elif self._in_battle and not self._reported_start_of_battle and get_game_state() == GameState.BATTLE:
            self._reported_start_of_battle = True
            encounter_type = get_encounter_type()
            opponent = get_opponent()

            if encounter_type not in (EncounterType.Trainer, EncounterType.Tutorial):
                if BattleType.FirstBattle in get_battle_state().type:
                    self._active_wild_encounter = EncounterInfo.create(get_party()[0], EncounterType.Gift)
                else:
                    self._active_wild_encounter = EncounterInfo.create(opponent)
            else:
                self._active_wild_encounter = None

            action = bot_mode.on_battle_started(self._active_wild_encounter)
            requires_explicit_policy = getattr(bot_mode, "requires_explicit_battle_policy", None)
            explicit_policy_required = callable(requires_explicit_policy) and requires_explicit_policy()

            # Check this before the trainer/tutorial compatibility coercions
            # below. Otherwise a missing Campaign callback would be converted
            # to BattleAction.Fight and would silently construct the legacy
            # DefaultBattleStrategy.
            if action is None and explicit_policy_required:
                raise BotModeError("Campaign Progression returned no explicit battle strategy or action.")
            if action is BattleAction.Fight and explicit_policy_required:
                raise BotModeError(
                    "Campaign Progression returned the legacy Fight action instead of an explicit battle strategy."
                )

            if encounter_type is EncounterType.Trainer and not isinstance(action, BattleStrategy):
                action = BattleAction.Fight
            elif encounter_type is EncounterType.Tutorial:
                # Modes that own the tutorial can still return CustomAction,
                # while an explicit strategy is also valid for Campaign
                # Progression. Both requests let the ROM's Wally battle script
                # advance through the normal controller.
                # Previously this branch overwrote that request and left the
                # campaign loop waiting forever in GameState.BATTLE.
                action = (
                    action
                    if action is BattleAction.Fight or isinstance(action, BattleStrategy)
                    else BattleAction.CustomAction
                )
            elif action is None:
                action = handle_encounter(self._active_wild_encounter)

            diagnostic_print(
                lambda: (
                    "BATTLE_HANDOFF: "
                    f"mode={context.bot_mode} game_state={get_game_state().name} "
                    f"main_callback={get_main_battle_callback()} "
                    f"battle_type={get_battle_state().type} "
                    f"action={getattr(action, 'name', action)} active_tasks={frame.active_tasks}"
                ),
                trace=True,
            )

            if context.bot_mode == "Manual":
                _ensure_plugin_hook_will_run(plugin_battle_started(self._active_wild_encounter))
            elif isinstance(action, BattleStrategy):
                diagnostic_print("STARTER_FLOW: BattleListener appending fight(strategy)", trace=True)
                context.controller_stack.append(self.fight(action))
                diagnostic_print("STARTER_FLOW: BattleListener appended fight(strategy)", trace=True)
            elif action == BattleAction.Fight:
                if context.bot_mode == "Campaign Progression":
                    campaign_factory = getattr(bot_mode, "battle_strategy_for_restored_battle", None)
                    campaign_strategy = (
                        campaign_factory() if callable(campaign_factory) else NuzlockeLevelBalancingBattleStrategy()
                    )
                    diagnostic_print(
                        lambda: (
                            "STARTER_FLOW: BattleListener appending strict campaign battle strategy "
                            f"{type(campaign_strategy).__name__}"
                        ),
                        trace=True,
                    )
                    context.controller_stack.append(self.fight(campaign_strategy))
                else:
                    diagnostic_print("STARTER_FLOW: BattleListener appending fight(DefaultBattleStrategy)", trace=True)
                    context.controller_stack.append(self.fight(DefaultBattleStrategy()))
                    diagnostic_print("STARTER_FLOW: BattleListener appended fight(DefaultBattleStrategy)", trace=True)
            elif action == BattleAction.RunAway:
                run_away_factory = getattr(bot_mode, "battle_strategy_for_run_away", None)
                run_away_strategy = run_away_factory() if callable(run_away_factory) else None
                context.controller_stack.append(self.run_away_from_battle(run_away_strategy))
            elif action == BattleAction.Catch:
                context.controller_stack.append(self.catch())
            else:
                _ensure_plugin_hook_will_run(plugin_battle_started(self._active_wild_encounter))

            self._current_action = action

        elif (
            self._in_battle
            and self._reported_start_of_battle
            and get_game_state() not in self.battle_states
            and not frame.task_is_active("Task_BattleStart")
            and get_last_battle_outcome() != BattleOutcome.InProgress
        ):
            outcome = get_last_battle_outcome()
            if not self._reported_end_of_battle:
                self._reported_end_of_battle = True
                clear_opponent()
                bot_mode.on_battle_ended(outcome)
                # context.message is the transient current-battle status slot.
                # Clear it only after the mode callback so existing battle-end
                # behavior and legitimate non-battle messages remain intact.
                clear_transient_battle_message()
                _ensure_plugin_hook_will_run(plugin_battle_ended(outcome))
                if self._active_wild_encounter is not None:
                    context.stats.log_end_of_battle(outcome, self._active_wild_encounter)

            if _battle_return_to_field_complete(frame):
                diagnostic_print(
                    lambda: f"BATTLE_OWNERSHIP_CHANGE: frame={getattr(context, 'frame', None)!r} old=True new=False game_state={get_game_state().name!r} outcome={outcome!r}",
                    trace=True,
                )
                self._in_battle = False
                diagnostic_print(
                    lambda: "BATTLE_CONTROLLER_FINISHED: " + self._controller_boundary_snapshot(),
                    trace=True,
                )
                if outcome == BattleOutcome.NoSafariBallsLeft:
                    context.controller_stack.append(
                        SafariZoneListener.handle_safari_zone_timeout_global(bot_mode, "Safari balls")
                    )

        elif self._active_wild_encounter is not None and not self._reported_wild_encounter_visible:
            if BattleType.FirstBattle not in get_battle_state().type:
                # For regular battle encounter, we want to wait until the 'Wild {SPECIES} appeared!'
                # message and then trigger the `on_wild_encounter_visible()` callbacks as well as do
                # the logging.
                text_printer = get_text_printer()
                is_finally_visible = not text_printer.active or text_printer.state == TextPrinterState.WaitForButton
                is_starting_to_become_visible = text_printer.active
            else:
                # For the first battle on R/S/E we are actually interested in the player's starter
                # Pokémon and not in the opponent. So we need to wait a bit longer until the starter
                # becomes visible, hence the different trigger conditions.
                first_turn_callback = "TryDoEventsBeforeFirstTurn" if context.rom.is_emerald else "BattleBeginFirstTurn"
                main_battle_callback = get_main_battle_callback()
                is_finally_visible = main_battle_callback != first_turn_callback
                is_starting_to_become_visible = get_main_battle_callback() == first_turn_callback

            if self._was_starting_to_become_visible:
                if is_finally_visible:

                    def report_visible():
                        # First, run the `on_wild_encounter_visible()` callbacks -- which might
                        # introduce some delay, so we want to wait for that.
                        yield from plugin_wild_encounter_visible(self._active_wild_encounter)

                        # Then log the encounter.
                        log_encounter(self._active_wild_encounter)

                    _ensure_plugin_hook_will_run(report_visible())
                    self._reported_wild_encounter_visible = True

            elif is_starting_to_become_visible:
                self._was_starting_to_become_visible = True

    def _dismiss_stale_completed_battle_party_menu(self, frame: FrameInfo) -> bool:
        """Release a completed battle's stale party-menu task after restart.

        A save-state can be captured between the battle callback returning and
        the ROM clearing ``Task_HandleChooseMonInput``.  The task is no longer
        a battle-owned replacement prompt when the callback is inactive and
        the outcome is terminal.  Dismiss it once so campaign execution can
        resume from the overworld boundary.
        """
        # A normal battle rotation uses exactly the same ROM task as the
        # stale-menu case.  Rotation owns this boundary, so let its menu
        # controller consume the task rather than injecting a recovery B.
        if self._post_battle_rotation_active:
            return False
        if self._stale_party_menu_cleanup_stage != 0:
            # A cleanup latches this listener (every stage but 0 returns True, which skips the battle-start check). Two things must always release it: a new
            # battle, and time. A live FireRed run latched at stage 1 after the campaign's own lead rotation (stage 1 waits for Emerald's ``Task_ShowStartMenu``,
            # which FireRed's Start menu never shows) and the next wild battle sat in its intro text for 14 minutes with nobody pressing anything.
            self._stale_party_menu_cleanup_frames += 1
            if (
                frame.game_state in self.battle_states
                or self._stale_party_menu_cleanup_frames > self._STALE_PARTY_MENU_CLEANUP_MAX_FRAMES
            ):
                diagnostic_print(
                    lambda: (
                        "BATTLE_STALE_PARTY_MENU_RELEASED: "
                        f"stage={self._stale_party_menu_cleanup_stage!r} frames={self._stale_party_menu_cleanup_frames!r} game_state={frame.game_state.name!r}"
                    ),
                    trace=False,
                )
                self._stale_party_menu_cleanup_stage = 0
                self._stale_party_menu_cleanup_frames = 0
                return False
        else:
            self._stale_party_menu_cleanup_frames = 0
        stale_task = frame.game_state is GameState.PARTY_MENU and frame.task_is_active("Task_HandleChooseMonInput")
        if not stale_task:
            if self._stale_party_menu_cleanup_stage == 1:
                if frame.task_is_active("Task_ShowStartMenu"):
                    diagnostic_print(
                        lambda: ("BATTLE_STALE_START_MENU_READY: " f"frame={getattr(context, 'frame', None)!r}"),
                        trace=True,
                    )
                    # The task is first observed on the frame where its
                    # initialization callback is still running.  A B pulse
                    # on that frame is consumed before HandleStartMenuInput
                    # is installed, so defer the actual dismissal one frame.
                    self._stale_party_menu_cleanup_stage = 2
                    return True
                # ``Task_ClosePartyMenuAndSetCB2`` briefly returns the ROM to
                # an overworld callback before the owning start menu's fade
                # task is installed. Keep cleanup ownership across that
                # transient boundary; otherwise the campaign listener can
                # resume and the stale start menu remains open.
                return self._stale_party_menu_cleanup_stage == 1
            if self._stale_party_menu_cleanup_stage == 2:
                if frame.task_is_active("Task_ShowStartMenu"):
                    diagnostic_print(
                        lambda: (
                            "BATTLE_STALE_START_MENU_DISMISS: " f"frame={getattr(context, 'frame', None)!r} input='B'"
                        ),
                        trace=True,
                    )
                    press_button_fresh = getattr(type(context.emulator), "press_button_fresh", None)
                    if callable(press_button_fresh):
                        context.emulator.press_button_fresh("B")
                    else:
                        context.emulator.press_button("B")
                    self._stale_party_menu_cleanup_stage = 3
                    return True
                # The task disappeared before it was ready for input. Let
                # the normal campaign listeners re-observe the resulting
                # boundary instead of manufacturing another button press.
                self._stale_party_menu_cleanup_stage = 0
                return False
            if self._stale_party_menu_cleanup_stage == 3:
                if frame.game_state is GameState.OVERWORLD and not frame.task_is_active("Task_ShowStartMenu"):
                    self._stale_party_menu_cleanup_stage = 0
                    return False
                return True
            return False
        try:
            completed = not battle_is_active() and get_last_battle_outcome() is not BattleOutcome.InProgress
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            self._stale_party_menu_cleanup_stage = 0
            return False
        if not completed:
            self._stale_party_menu_cleanup_stage = 0
            return False
        if self._stale_party_menu_cleanup_stage == 0:
            diagnostic_print(
                lambda: (
                    "BATTLE_STALE_PARTY_MENU_DISMISS: "
                    f"frame={getattr(context, 'frame', None)!r} input='B' "
                    f"outcome={get_last_battle_outcome()!r}"
                ),
                trace=True,
            )
            press_button_fresh = getattr(type(context.emulator), "press_button_fresh", None)
            if callable(press_button_fresh):
                context.emulator.press_button_fresh("B")
            else:
                context.emulator.press_button("B")
            self._stale_party_menu_cleanup_stage = 1
        return True

    @debug.track
    def _wait_until_battle_is_over(self):
        diagnostic_print(
            lambda: f"BATTLE_FIGHT_BOUNDARY: frame={getattr(context, 'frame', None)!r} event=POSTWAIT_START in_battle={self._in_battle!r}",
            trace=True,
        )
        while self._in_battle:
            self._post_battle_wait_frames += 1
            if self._post_battle_wait_frames == 1 or self._post_battle_wait_frames % 30 == 0:
                diagnostic_print(
                    lambda: (
                        "BATTLE_CONTROLLER_WAIT: "
                        f"frame={self._post_battle_wait_frames} input='B' " + self._controller_boundary_snapshot()
                    ),
                    trace=True,
                )
            # ``handle_battle`` returns as soon as the battle main callback
            # stops being active, but the ROM may still need a few B presses
            # while it is in a battle transition state.  Once it has returned
            # to OVERWORLD, field scripts own input (for example the Devon
            # researcher scene), so this controller must only yield and let
            # that script finish.
            if get_game_state() in self.battle_states:
                diagnostic_print(
                    lambda: f"BATTLE_POSTWAIT_INPUT: frame={getattr(context, 'frame', None)!r} input='B' in_battle={self._in_battle!r} battle_active={__import__('modules.battle_state', fromlist=['battle_is_active']).battle_is_active()!r} game_state={get_game_state().name!r}",
                    trace=True,
                )
                context.emulator.press_button("B")
                self._post_battle_message_input_issued = False
            elif self._post_battle_field_message_ready():
                # A trainer/tutorial can hand a field-message script back to
                # the overworld before the battle listener has released its
                # stack frame. Advance one ready message with a fresh A edge,
                # then wait for the ROM to leave the message boundary. This
                # preserves script ownership without the old every-frame B
                # spam that could be consumed by the next script command.
                if not self._post_battle_message_input_issued:
                    diagnostic_print(
                        lambda: (
                            "BATTLE_POSTWAIT_FIELD_MESSAGE_INPUT: "
                            f"frame={getattr(context, 'frame', None)!r} input='A'"
                        ),
                        trace=True,
                    )
                    press_button_fresh = getattr(type(context.emulator), "press_button_fresh", None)
                    if callable(press_button_fresh):
                        context.emulator.press_button_fresh("A")
                    else:
                        context.emulator.press_button("A")
                    self._post_battle_message_input_issued = True
            else:
                self._post_battle_message_input_issued = False
            yield

        diagnostic_print(
            lambda: "BATTLE_CONTROLLER_RETURN: " + self._controller_boundary_snapshot(),
            trace=True,
        )

    @staticmethod
    def _post_battle_field_message_ready() -> bool:
        """Return whether a post-battle ordinary field message accepts A."""
        try:
            if is_field_message_task_waiting_for_input():
                return True
            script_context = get_global_script_context()
            return bool(
                script_context is not None
                and script_context.is_active
                and script_context.native_function_name == "WaitForAorBPress"
                and script_context.script_function_name == "Std_MsgboxDefault"
            )
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            return False

    @isolate_inputs
    @debug.track
    def fight(self, strategy: BattleStrategy):
        diagnostic_print(
            lambda: f"BATTLE_FIGHT_BOUNDARY: frame={getattr(context, 'frame', None)!r} event=FIGHT_START in_battle={self._in_battle!r}",
            trace=True,
        )
        first_non_fainted_lead_before_battle = get_party().first_non_fainted.index
        diagnostic_print(
            lambda: f"BATTLE_FIGHT_BOUNDARY: frame={getattr(context, 'frame', None)!r} event=HANDLE_BATTLE_START in_battle={self._in_battle!r}",
            trace=True,
        )
        yield from plugin_battle_started(self._active_wild_encounter)
        result = yield from handle_battle(strategy)
        diagnostic_print(
            lambda: f"BATTLE_FIGHT_BOUNDARY: frame={getattr(context, 'frame', None)!r} event=HANDLE_BATTLE_RETURNED in_battle={self._in_battle!r}",
            trace=True,
        )
        diagnostic_print(
            lambda: "BATTLE_FIGHT_GENERATOR: before wait_until_battle_is_over " + self._controller_boundary_snapshot(),
            trace=True,
        )
        yield from self._wait_until_battle_is_over()
        diagnostic_print(
            lambda: f"BATTLE_FIGHT_BOUNDARY: frame={getattr(context, 'frame', None)!r} event=POSTWAIT_RETURNED in_battle={self._in_battle!r}",
            trace=True,
        )
        diagnostic_print(
            lambda: "BATTLE_FIGHT_GENERATOR: wait_until_battle_is_over returned "
            + self._controller_boundary_snapshot(),
            trace=True,
        )

        yield from self._maintain_held_items_after_battle(result)
        if isinstance(strategy, NuzlockeLevelBalancingBattleStrategy) and context.bot_mode != "Campaign Progression":
            yield from self._post_battle_rotation(strategy, first_non_fainted_lead_before_battle)
        elif (
            get_game_state() != GameState.BATTLE
            and not battle_is_active()
            and not get_global_script_context().is_active
            and player_avatar_is_standing_still()
            and context.bot_mode != "Manual"
        ):
            # Preserve the existing one-shot behavior for non-campaign
            # strategies; only the campaign level-balancing policy needs the
            # deferred handoff window.
            new_lead_index = strategy.choose_new_lead_after_battle()
            if new_lead_index is not None:
                yield from self.rotate_lead_pokemon(
                    new_lead_index,
                    first_non_fainted_lead_before_battle,
                )

        diagnostic_print(
            lambda: "BATTLE_FIGHT_GENERATOR: fight returning " + self._controller_boundary_snapshot(),
            trace=True,
        )
        diagnostic_print(
            lambda: f"BATTLE_FIGHT_BOUNDARY: frame={getattr(context, 'frame', None)!r} event=FIGHT_RETURN in_battle={self._in_battle!r}",
            trace=True,
        )

    @debug.track
    def retrieve_held_items(self, result: HandledBattleResult):
        pickup_item_names = get_items_available_for_pickup()
        pokemon_with_picked_up_item = []
        for pokemon in get_party():
            if (
                not pokemon.is_egg
                and pokemon.ability.name == "Pickup"
                and (held_item := pokemon.held_item) is not None
                and any(
                    held_item.name.casefold().replace("’", "'") == pickup_name.casefold().replace("’", "'")
                    for pickup_name in pickup_item_names
                )
            ):
                pokemon_with_picked_up_item.append(pokemon.index)

        policy_indices = party_held_items_needing_removal(get_party())
        for party_index in policy_indices:
            pokemon = get_party()[party_index]
            decision = evaluate_held_item(pokemon)
            diagnostic_print(
                lambda pokemon=pokemon, party_index=party_index, decision=decision: (
                    "HELD_ITEM_POLICY: "
                    f"pokemon={getattr(pokemon, 'name', None)!r} party_index={party_index!r} "
                    f"item={getattr(getattr(pokemon, 'held_item', None), 'name', None)!r} "
                    f"ability={getattr(getattr(pokemon, 'ability', None), 'name', None)!r} "
                    f"action='take' reason={decision.reason!r}"
                ),
                trace=True,
                prefix="HELD_ITEM_POLICY:",
            )

        retrieved_items = yield from take_held_items_from_multiple_party_pokemon(
            [
                *result.party_indices_with_stolen_items,
                *pokemon_with_picked_up_item,
                *policy_indices,
            ],
            force_checking=len(result.party_indices_with_stolen_items) == 0,
        )
        yield from plugin_picked_up_items(retrieved_items)

    def _maintain_held_items_after_battle(self, result: HandledBattleResult):
        """Record and collect held items after every stable battle exit."""

        if len(result.party_indices_with_picked_up_items) > 0:
            context.stats.log_pickup_items(
                [get_party()[index].held_item for index in result.party_indices_with_picked_up_items]
            )

        policy_indices_present = bool(party_held_items_needing_removal(get_party()))
        if (
            get_game_state() != GameState.BATTLE
            and not get_global_script_context().is_active
            and player_avatar_is_standing_still()
            and context.bot_mode_instance is not None
            and (
                len(result.party_indices_with_stolen_items) > 0
                or policy_indices_present
                or (should_check_for_pickup() and context.bot_mode_instance.on_pickup_threshold_reached())
            )
        ):
            yield from self.retrieve_held_items(result)

    @debug.track
    def rotate_lead_pokemon(self, new_lead_index: int, old_lead_index: int):
        # This navigator opens the field party menu.  A battle callback can
        # release GameState.BATTLE one frame before the battle main callback
        # releases ownership; entering the menu in that gap makes Emerald
        # answer every SHIFT with "already in battle". Treat the rotation as
        # stale and let campaign selection re-evaluate instead of opening a
        # menu that cannot succeed.
        try:
            if (
                battle_is_active()
                or get_game_state() in self.battle_states
                or get_last_battle_outcome() is BattleOutcome.InProgress
                or new_lead_index == old_lead_index
                or new_lead_index < 0
                or old_lead_index < 0
                or new_lead_index >= len(get_party())
                or old_lead_index >= len(get_party())
            ):
                diagnostic_print(
                    lambda: (
                        "BATTLE_POST_ROTATION_SKIP: "
                        f"new_lead={new_lead_index!r} old_lead={old_lead_index!r} "
                        f"battle_active={battle_is_active()!r} game_state={get_game_state()!r} "
                        f"outcome={get_last_battle_outcome()!r}"
                    ),
                    trace=True,
                )
                return
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            diagnostic_print(
                lambda: (
                    "BATTLE_POST_ROTATION_SKIP: "
                    f"new_lead={new_lead_index!r} old_lead={old_lead_index!r} reason='state unavailable'"
                ),
                trace=True,
            )
            return
        self._post_battle_rotation_active = True
        try:
            rotation = RotatePokemon(new_lead_index, old_lead_index)
            menu_controller = MenuWrapper(rotation).step()
            for elapsed_frames in range(self._POST_BATTLE_ROTATION_TIMEOUT_FRAMES):
                try:
                    next(menu_controller)
                except StopIteration:
                    if rotation.failure is not None or not rotation.completed:
                        failure = rotation.failure
                        diagnostic_print(
                            lambda: (
                                "BATTLE_POST_ROTATION_MENU: "
                                f"completed=False elapsed_frames={elapsed_frames!r} "
                                f"new_lead={new_lead_index!r} old_lead={old_lead_index!r} "
                                f"phase={getattr(failure, 'phase', None)!r} "
                                f"reason={getattr(failure, 'reason', 'rotation stopped without completion')!r}"
                            ),
                            trace=True,
                        )
                        if context.bot_mode != "Manual":
                            context.message = "Post-battle party rotation stalled; switching to manual mode."
                            context.set_manual_mode(enable_video_and_slow_down=False)
                        return
                    diagnostic_print(
                        lambda: (
                            "BATTLE_POST_ROTATION_MENU: "
                            f"completed=True elapsed_frames={elapsed_frames!r} "
                            f"new_lead={new_lead_index!r} old_lead={old_lead_index!r}"
                        ),
                        trace=True,
                    )
                    return
                yield

            diagnostic_print(
                lambda: (
                    "BATTLE_POST_ROTATION_MENU: "
                    f"completed=False elapsed_frames={self._POST_BATTLE_ROTATION_TIMEOUT_FRAMES!r} "
                    f"new_lead={new_lead_index!r} old_lead={old_lead_index!r}"
                ),
                trace=True,
            )
            if context.bot_mode != "Manual":
                context.message = "Post-battle party rotation stalled; switching to manual mode."
                context.set_manual_mode(enable_video_and_slow_down=False)
        finally:
            self._post_battle_rotation_active = False

    def _post_battle_rotation(self, strategy: BattleStrategy, old_lead_index: int):
        """Rotate the lead after the field handoff becomes actionable.

        Battle completion and avatar control are not published on the same
        frame in Emerald. A one-shot check can therefore observe a valid
        terminal battle but miss the rotation window forever. Wait only for a
        short, bounded handoff window; the campaign controller resumes
        normally if the ROM is still busy after that window.
        """

        for wait_frame in range(30):
            try:
                script_context = get_global_script_context()
                ready = (
                    get_game_state() != GameState.BATTLE
                    and not (script_context is not None and script_context.is_active)
                    and player_avatar_is_standing_still()
                    and context.bot_mode != "Manual"
                )
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
                ready = False
            if ready:
                try:
                    new_lead_index = strategy.choose_new_lead_after_battle()
                except (AttributeError, RuntimeError, TypeError, ValueError, IndexError, NotImplementedError) as error:
                    diagnostic_print(
                        lambda: (
                            "BATTLE_POST_ROTATION: "
                            f"candidate_error={type(error).__name__!r} wait_frame={wait_frame!r}"
                        ),
                        trace=True,
                    )
                    return
                diagnostic_print(
                    lambda: (
                        "BATTLE_POST_ROTATION: "
                        f"candidate={new_lead_index!r} old_lead={old_lead_index!r} "
                        f"wait_frame={wait_frame!r} ready=True"
                    ),
                    trace=True,
                )
                if new_lead_index is not None:
                    yield from self.rotate_lead_pokemon(new_lead_index, old_lead_index)
                    diagnostic_print(
                        lambda: (
                            "BATTLE_POST_ROTATION: "
                            f"rotated=True new_lead={new_lead_index!r} old_lead={old_lead_index!r}"
                        ),
                        trace=True,
                    )
                return
            yield
        diagnostic_print(
            lambda: (
                "BATTLE_POST_ROTATION: " f"candidate=None old_lead={old_lead_index!r} ready=False timeout_frames=30"
            ),
            trace=True,
        )

    @isolate_inputs
    @debug.track
    def catch(self):
        # The selected capture strategy owns the turns, but a completed
        # capture can add a new low-level party member. Keep the post-battle
        # leveling policy the same as ordinary campaign battles.
        first_non_fainted_lead_before_battle = get_party().first_non_fainted.index
        try:
            party_size_before_battle = len(get_party())
        except (AttributeError, RuntimeError, TypeError, ValueError):
            party_size_before_battle = None
        yield from plugin_battle_started(self._active_wild_encounter)
        capture_factory = getattr(getattr(context, "bot_mode_instance", None), "capture_battle_strategy", None)
        if callable(capture_factory):
            capture_strategy = capture_factory()
        elif context.bot_mode == "Campaign Progression":
            # Campaign capture ownership must remain on the strict
            # expectiminimax strategy even if the mode factory is temporarily
            # unavailable during a transition.
            capture_strategy = NuzlockeCaptureStrategy()
        else:
            capture_strategy = CatchStrategy()
        result = yield from handle_battle(capture_strategy)
        yield from self._wait_until_battle_is_over()
        # The battle engine mutates both structures while returning control
        # to the field. Do not let a same-frame cache hide a newly caught
        # party member or the ball consumed by the attempt.
        state_cache.party.invalidate()
        state_cache.item_bag.invalidate()
        # Emerald can finish the battle-return callback before the newly
        # caught Pokémon has been committed to gPlayerParty.  Do not let the
        # balancing policy inspect that transient one-Pokémon view and decide
        # that no rotation is needed.  This wait is bounded and only applies
        # to captures while the party still has room; failed captures and
        # zero-ball fallback battles retain their normal return latency.
        try:
            capture_succeeded = get_last_battle_outcome() is BattleOutcome.Caught
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            capture_succeeded = False
        if capture_succeeded and party_size_before_battle is not None and party_size_before_battle < 6:
            for _ in range(30):
                try:
                    party_size_after_battle = len(get_party())
                except (AttributeError, RuntimeError, TypeError, ValueError):
                    party_size_after_battle = None
                if party_size_after_battle is not None and party_size_after_battle > party_size_before_battle:
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_CAPTURE_PARTY_SYNC: "
                            f"before={party_size_before_battle} after={party_size_after_battle} synchronized=True"
                        ),
                        trace=True,
                    )
                    break
                yield
        yield from self._maintain_held_items_after_battle(result)
        if context.bot_mode != "Campaign Progression":
            yield from self._post_battle_rotation(
                NuzlockeLevelBalancingBattleStrategy(),
                first_non_fainted_lead_before_battle,
            )
        if context.config.battle.save_after_catching and get_last_battle_outcome() is BattleOutcome.Caught:
            if is_safari_map():
                # Saving is not possible inside the Safari Zone, so we need to leave it first.
                yield from leave_safari_zone()
                yield from save_the_game()
                if not context.bot_mode_instance.on_safari_zone_timeout():
                    context.message = (
                        f"We had to leave the Safari Zone in order to save the game. Switched back to manual mode."
                    )
                    context.set_manual_mode()
            else:
                yield from save_the_game()

    @isolate_inputs
    @debug.track
    def run_away_from_battle(self, strategy: BattleStrategy | None = None):
        first_non_fainted_lead_before_battle = get_party().first_non_fainted.index
        while get_game_state() != GameState.BATTLE:
            yield
        yield from plugin_battle_started(self._active_wild_encounter)
        result = yield from handle_battle(strategy or RunAwayStrategy())
        yield from self._wait_until_battle_is_over()
        yield from self._maintain_held_items_after_battle(result)
        # Running is also a normal campaign battle exit. If the encounter
        # was skipped because of resource pressure, give the weakest living
        # member the next opportunity to receive experience.
        if context.bot_mode != "Campaign Progression":
            yield from self._post_battle_rotation(
                NuzlockeLevelBalancingBattleStrategy(),
                first_non_fainted_lead_before_battle,
            )


class TrainerApproachListener(BotListener):
    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        if frame.game_state == GameState.OVERWORLD and (
            self.handle_trainer_approach.__qualname__ not in frame.controller_stack
            and (
                frame.script_is_active("EventScript_TrainerApproach")
                or frame.script_is_active("EventScript_DoTrainerBattleFromApproach")
                or frame.script_is_active("EventScript_StartTrainerBattle")
                or frame.script_is_active("EventScript_DoTrainerBattle")
            )
        ):
            bot_mode.on_spotted_by_trainer()
            context.controller_stack.append(self.handle_trainer_approach())

    @isolate_inputs
    @debug.track
    def handle_trainer_approach(self):
        while get_global_script_context().is_active:
            context.emulator.press_button("B")
            yield


class FishingListener(BotListener):
    def __init__(self):
        self._is_fishing_task_active = False
        self._last_fishing_rod = None
        self._pokemon_on_hook = False
        self._last_step = None

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        if not self._is_fishing_task_active and frame.task_is_active("Task_Fishing"):
            fishing_task = get_task("Task_Fishing")
            self._is_fishing_task_active = True
            self._last_fishing_rod = fishing_task.data_value(15)
            self._pokemon_on_hook = False
            self._last_step = fishing_task.data_value(0)
        elif self._is_fishing_task_active:
            if not frame.task_is_active("Task_Fishing"):
                rod = FishingRod(self._last_fishing_rod)
                if self._last_step == 10:
                    attempt = FishingAttempt(rod, FishingResult.Encounter, get_opponent())
                elif self._pokemon_on_hook:
                    attempt = FishingAttempt(rod, FishingResult.GotAway)
                else:
                    attempt = FishingAttempt(rod, FishingResult.Unsuccessful)
                context.stats.log_fishing_attempt(attempt)

                self._last_step = 0
                self._is_fishing_task_active = False
            else:
                step = get_task("Task_Fishing").data_value(0)
                if step != self._last_step:
                    if step == 7:
                        self._pokemon_on_hook = True
                    self._last_step = step


class PokenavListener(BotListener):
    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        if (
            frame.game_state == GameState.OVERWORLD
            and frame.task_is_active("ExecuteMatchCall")
            and self.ignore_call.__qualname__ not in frame.controller_stack
        ):
            context.stats.log_pokenav_call()
            bot_mode.on_pokenav_call()
            context.controller_stack.append(self.ignore_call())

    @isolate_inputs
    @debug.track
    def ignore_call(self):
        while task_is_active("ExecuteMatchCall") or (
            get_global_script_context().is_active
            and "Route104_EventScript_SailToDewfordDadCalls" not in get_global_script_context().stack
        ):
            context.emulator.press_button("B")
            yield
        self._in_call = False


class EggHatchListener(BotListener):
    def __init__(self):
        self._is_hatching = False
        self._hatching_party_index: int = 0
        self._encounter_info: EncounterInfo | None = None
        self._reported_hatched_egg = False
        if context.rom.is_rs:
            self._script_name = "S_EggHatch"
            self._symbol_name = "gEggHatchData"
        else:
            self._script_name = "EventScript_EggHatch"
            self._symbol_name = "sEggHatchData"

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        is_handling_hatch = self.handle_hatching_egg.__qualname__ in frame.controller_stack

        if frame.game_state in [GameState.OVERWORLD, GameState.EGG_HATCH] and (
            not is_handling_hatch and frame.script_is_active(self._script_name)
        ):
            self._reported_hatched_egg = False
            self._hatching_party_index = unpack_uint16(read_symbol("gSpecialVar_0x8004"))
            self._encounter_info = EncounterInfo.create(get_party()[self._hatching_party_index], EncounterType.Hatched)
            if context.bot_mode != "Manual":
                context.controller_stack.append(self.handle_hatching_egg())
            else:
                _ensure_plugin_hook_will_run(plugin_egg_starting_to_hatch(self._encounter_info))
        elif is_handling_hatch and not frame.script_is_active(self._script_name):
            if not self._reported_hatched_egg and self._encounter_info is not None:
                log_encounter(self._encounter_info)
            self._reported_hatched_egg = False
            self._encounter_info = None
        elif is_handling_hatch and not self._reported_hatched_egg and frame.script_is_active(self._script_name):
            egg_data_pointer = unpack_uint32(read_symbol(self._symbol_name))
            if egg_data_pointer & 0x0200_0000:
                egg_data = context.emulator.read_bytes(egg_data_pointer, length=16)
                if 4 <= egg_data[2] <= 12:
                    self._encounter_info.pokemon = get_party()[self._hatching_party_index]
                    do_not_switch_to_manual = False
                    if bot_mode.on_egg_hatched(self._encounter_info, self._hatching_party_index) is True:
                        do_not_switch_to_manual = True

                    def report_hatched():
                        nonlocal do_not_switch_to_manual
                        result = yield from plugin_egg_hatched(self._encounter_info)
                        if result is True:
                            do_not_switch_to_manual = True
                        handle_encounter(
                            self._encounter_info,
                            do_not_switch_to_manual=do_not_switch_to_manual,
                        )

                    _ensure_plugin_hook_will_run(report_hatched())
                    self._reported_hatched_egg = True

    @isolate_inputs
    @debug.track
    def handle_hatching_egg(self):
        yield from plugin_egg_starting_to_hatch(self._encounter_info)
        nickname_choice = plugin_should_nickname_pokemon(self._encounter_info)
        while self._script_name in get_global_script_context().stack:
            if nickname_choice is not None:
                egg_data_pointer = unpack_uint32(read_symbol(self._symbol_name))
                if egg_data_pointer & 0x0200_0000:
                    hatch_state = context.emulator.read_bytes(egg_data_pointer, length=16)[2]
                    if hatch_state == 10:
                        yield from handle_naming_screen(nickname_choice)
                        nickname_choice = None

            context.emulator.press_button("B")
            yield


class RepelListener(BotListener):
    def __init__(self):
        if context.rom.is_rs:
            self._script_name = "S_RepelWoreOff"
        else:
            self._script_name = "EventScript_RepelWoreOff"

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        if (
            frame.game_state == GameState.OVERWORLD
            and frame.script_is_active(self._script_name)
            and self.handle_repel_expiration_message.__qualname__ not in frame.controller_stack
        ):
            context.controller_stack.append(self.handle_repel_expiration_message(bot_mode))

    @isolate_inputs
    @debug.track
    def handle_repel_expiration_message(self, bot_mode: BotMode):
        previous_inputs = context.emulator.reset_held_buttons()
        while self._script_name in get_global_script_context().stack:
            context.emulator.press_button("B")
            yield
        context.emulator.restore_held_buttons(previous_inputs)

        mode_callback_result = bot_mode.on_repel_effect_ended()
        if isinstance(mode_callback_result, GeneratorType):
            yield from mode_callback_result


class PoisonListener(BotListener):
    def __init__(self):
        if context.rom.is_rs:
            self._script_name = "gUnknown_081A14B8"
        else:
            self._script_name = "EventScript_FieldPoison"

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        if (
            frame.game_state == GameState.OVERWORLD
            and frame.script_is_active(self._script_name)
            and self.handle_fainting_message.__qualname__ not in frame.controller_stack
        ):
            party = get_party()
            for index in range(len(party)):
                pokemon = party[index]
                if (
                    pokemon.is_valid
                    and pokemon.current_hp == 0
                    and pokemon.status_condition in (StatusCondition.Poison, StatusCondition.BadPoison)
                ):
                    bot_mode.on_pokemon_fainted_due_to_poison(pokemon, index)
            context.controller_stack.append(self.handle_fainting_message())

    @isolate_inputs
    @debug.track
    def handle_fainting_message(self):
        while self._script_name in get_global_script_context().stack:
            context.emulator.press_button("B")
            yield


class PoisonBridgeListener(BotListener):
    """Spend a Potion on a poisoned member at the last-resort moment (about to faint, or maximal benefit) when no cure is held.

    Only modes that opt in (``poison_bridge_enabled``) get this; the decision itself is ``resource_policy.poison_bridge``.
    """

    _CHECK_INTERVAL_FRAMES = 20

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        if (
            not getattr(bot_mode, "poison_bridge_enabled", False)
            or frame.game_state != GameState.OVERWORLD
            or frame.frame_count % self._CHECK_INTERVAL_FRAMES != 0
            or frame.script_stack
            or self.bridge.__qualname__ in frame.controller_stack
            or not player_avatar_is_standing_still()
        ):
            return
        party = get_party()
        if not any(
            pokemon.is_valid and pokemon.current_hp > 0 and pokemon.status_condition == StatusCondition.Poison
            for pokemon in party
        ):
            return
        from modules.nuzlocke.resource_runtime import poison_bridge_step

        context.controller_stack.append(self.bridge(poison_bridge_step))

    @isolate_inputs
    def bridge(self, step):
        yield from step()


def _restock_transaction_is_active() -> bool:
    """Whether a restock currently owns the game (the controller's own definition of its transaction phases).

    ``context.campaign_restock_phase`` is never cleared: after the first restock it stays at ``campaign_resume`` (finished, back to travel) for the rest of
    the process. Treating any value as "a restock is running" kept a Pickup result on its holder for whole runs (a Full Heal, a Full Restore and a Rare
    Candy in three runs, 2026-12-03).
    """

    phase = getattr(context, "campaign_restock_phase", None)
    if phase is None:
        return False
    try:
        from modules.nuzlocke.campaign_controller import _RESTOCK_TRANSACTION_PHASES

        return phase in _RESTOCK_TRANSACTION_PHASES
    except (AttributeError, ImportError):
        return True  # unknown vocabulary: stay out of the way, as before


class HeldItemListener(BotListener):
    """Take back an item nobody put on a party member on purpose (owner, 2026-11-22).

    The after-battle collector runs once, behind several gates (no script, standing still, no bot-mode veto), and misses when any of them
    fails at that instant: a trainer's closing dialogue, a map fade. Pickup then leaves a Zigzagoon holding its result for hours. This asks
    again whenever the avatar is idle in the overworld, for modes that opt in (``held_item_maintenance_enabled``). Each (Pokémon, item) is
    tried a bounded number of times, and an item the bot gave deliberately (``held_item_policy.record_deliberate_hold``) is never taken.
    """

    _CHECK_INTERVAL_FRAMES = 60
    _MAX_ATTEMPTS = 3
    # After ``_MAX_ATTEMPTS`` unsuccessful collections of one (Pokémon, item) the listener rests this long before trying again, instead of giving up
    # for the rest of the run: an interrupted attempt (a battle, a dialogue, a map change) counts as an attempt, and a Pickup result then stayed
    # on a Zigzagoon for hours (owner, 2026-12-03, Ruby run 085045).
    _RETRY_AFTER_FRAMES = 3600

    # The avatar must be idle on this many consecutive checks (60 frames apart) before an errand starts: the first quiet frame can be the last one before a
    # warp or a script takes the avatar, and the start menu then never opens (run 161429 on Emerald).
    _IDLE_CHECKS_REQUIRED = 2

    def __init__(self):
        self._attempts: dict = {}
        self._exhausted_at: dict = {}
        self._idle_checks = 0

    def _collectable_indices(self, frame_count: int | None = None) -> list[int]:
        from modules.items import get_item_bag

        party = get_party()
        indices = []
        for index in party_held_items_needing_removal(party):
            pokemon = party[index]
            item = pokemon.held_item
            if item is None or not pokemon.is_valid or not get_item_bag().has_space_for(item):
                continue
            key = (pokemon.personality_value, item.name)
            if self._attempts.get(key, 0) >= self._MAX_ATTEMPTS:
                since = self._exhausted_at.setdefault(key, frame_count if frame_count is not None else 0)
                if frame_count is None or frame_count - since < self._RETRY_AFTER_FRAMES:
                    continue
                self._attempts.pop(key, None)
                self._exhausted_at.pop(key, None)
            indices.append(index)
        return indices

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        if (
            not getattr(bot_mode, "held_item_maintenance_enabled", False)
            or frame.frame_count % self._CHECK_INTERVAL_FRAMES != 0
        ):
            return
        if frame.game_state != GameState.OVERWORLD:
            return
        try:
            indices = self._collectable_indices(frame.frame_count)
        except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
            return
        if not indices:
            return
        blocker = (
            "script_running"
            if frame.script_stack
            else (
                "collecting"
                if self.collect.__qualname__ in frame.controller_stack
                else (
                    "restock"
                    if _restock_transaction_is_active()
                    else "avatar_moving" if not player_avatar_is_standing_still() else None
                )
            )
        )
        if blocker is not None:
            self._idle_checks = 0
            from modules.nuzlocke.log_once import log_once

            party = get_party()
            held = tuple(str(party[index].held_item.name) for index in indices)
            holders = tuple(
                f"{getattr(getattr(party[index], 'species', None), 'name', None)} {getattr(party[index], 'nickname', None)!r}"
                for index in indices
            )
            log_once(
                ("held_item_blocked", blocker, held),
                lambda: f"CAMPAIGN_HELD_ITEM_WAITING: items={list(held)!r} held_by={list(holders)!r} blocked_by={blocker!r}",
            )
            return
        self._idle_checks += 1
        if self._idle_checks < self._IDLE_CHECKS_REQUIRED:
            return
        self._idle_checks = 0
        context.controller_stack.append(self.collect(indices))

    @isolate_inputs
    @debug.track
    def collect(self, indices: list[int]):
        party = get_party()
        taking = [(party[index].personality_value, party[index].held_item.name) for index in indices]
        for key in taking:
            self._attempts[key] = self._attempts.get(key, 0) + 1
        # An optional errand: a menu that will not open must never end the run by switching the bot to manual mode (run 161429 on Emerald).
        retrieved = yield from take_held_items_from_multiple_party_pokemon(indices, manual_on_failure=False)
        if retrieved:
            for key in taking:
                self._attempts.pop(key, None)
            print_always(
                lambda: "CAMPAIGN_HELD_ITEMS_TAKEN: "
                + ", ".join(str(getattr(item, "name", item)) for item in retrieved)
            )
        yield from plugin_picked_up_items(retrieved)


class WhiteoutListener(BotListener):
    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        if (
            frame.game_state == GameState.WHITEOUT
            or (frame.game_state == GameState.OVERWORLD and frame.task_is_active("Task_RushInjuredPokemonToCenter"))
            or frame.script_is_active("EventScript_FieldWhiteOut")
            or frame.script_is_active("EventScript_FieldWhiteOutNoMoney")
            or frame.script_is_active("EventScript_FieldWhiteOutHasMoney")
            or frame.script_is_active("EventScript_FieldWhiteOutFade")
            or frame.script_is_active("EventScript_1A14CA")
        ) and self.handle_whiteout_dialogue.__qualname__ not in frame.controller_stack:
            context.controller_stack.append(self.handle_whiteout_dialogue(bot_mode))

    @debug.track
    def handle_whiteout_dialogue(self, bot_mode: BotMode):
        context.emulator.reset_held_buttons()
        while (
            "EventScript_FieldWhiteOut" in get_global_script_context().stack
            or "EventScript_FieldWhiteOutNoMoney" in get_global_script_context().stack
            or "EventScript_FieldWhiteOutHasMoney" in get_global_script_context().stack
            or "EventScript_FieldWhiteOutFade" in get_global_script_context().stack
            or "EventScript_1A14CA" in get_global_script_context().stack
        ):
            context.emulator.press_button("B")
            yield
        while get_game_state() == GameState.WHITEOUT:
            context.emulator.press_button("B")
            yield
        while task_is_active("Task_RushInjuredPokemonToCenter"):
            context.emulator.press_button("B")
            yield
        while "EventScript_AfterWhiteOutHeal" in get_global_script_context().stack:
            context.emulator.press_button("B")
            yield
        while not player_avatar_is_standing_still():
            yield

        custom_handling = bot_mode.on_whiteout()
        plugin_whiteout()
        if not custom_handling:
            context.message = "Player whited out. Switched back to manual mode."
            context.set_manual_mode()


class SafariZoneListener(BotListener):
    def __init__(self):
        if context.rom.is_rse:
            self._safari_zone_maps = (
                MapRSE.SAFARI_ZONE_NORTHWEST,
                MapRSE.SAFARI_ZONE_NORTH,
                MapRSE.SAFARI_ZONE_SOUTHWEST,
                MapRSE.SAFARI_ZONE_SOUTH,
                MapRSE.SAFARI_ZONE_NORTHEAST,
                MapRSE.SAFARI_ZONE_SOUTHEAST,
                MapRSE.SAFARI_ZONE_REST_HOUSE,
            )
        else:
            self._safari_zone_maps = (
                MapFRLG.SAFARI_ZONE_CENTER,
                MapFRLG.SAFARI_ZONE_EAST,
                MapFRLG.SAFARI_ZONE_NORTH,
                MapFRLG.SAFARI_ZONE_WEST,
                MapFRLG.SAFARI_ZONE_CENTER_REST_HOUSE,
                MapFRLG.SAFARI_ZONE_EAST_REST_HOUSE,
                MapFRLG.SAFARI_ZONE_NORTH_REST_HOUSE,
                MapFRLG.SAFARI_ZONE_WEST_REST_HOUSE,
                MapFRLG.SAFARI_ZONE_SECRET_HOUSE,
            )

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        if (
            frame.game_state == GameState.OVERWORLD
            and get_player_avatar().map_group_and_number in self._safari_zone_maps
            and self.handle_safari_zone_timeout.__qualname__ not in frame.controller_stack
        ):
            if frame.script_is_active("SafariZone_EventScript_TimesUp") or frame.script_is_active("gUnknown_081C3448"):
                context.controller_stack.append(self.handle_safari_zone_timeout(bot_mode, "steps"))
            if frame.script_is_active("SafariZone_EventScript_OutOfBalls") or frame.script_is_active(
                "gUnknown_081C3459"
            ):
                context.controller_stack.append(self.handle_safari_zone_timeout(bot_mode, "Safari balls"))

    @debug.track
    def handle_safari_zone_timeout(self, bot_mode: BotMode, limited_by: str):
        yield from SafariZoneListener.handle_safari_zone_timeout_global(bot_mode, limited_by)

    @staticmethod
    @debug.track
    def handle_safari_zone_timeout_global(bot_mode: BotMode, limited_by: str):
        context.emulator.reset_held_buttons()

        local_coordinates_after_leaving = (9, 4) if context.rom.is_rse else (4, 4)
        while (
            get_player_avatar().local_coordinates != local_coordinates_after_leaving
            or get_player_avatar().tile_transition_state != TileTransitionState.NOT_MOVING
        ):
            context.emulator.press_button("B")
            yield
        while not player_avatar_is_standing_still():
            yield

        custom_handling = bot_mode.on_safari_zone_timeout()
        if not custom_handling:
            context.message = (
                f"The player used up all their {limited_by} in the Safari Zone. Switched back to manual mode."
            )
            context.set_manual_mode()
