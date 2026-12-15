import os
import queue
import sys
import time
from collections import deque
from pathlib import Path

from rich.markup import escape
from typing import Generator

from modules.console import console, diagnostic_print, profile_print
from modules.context import context
from modules.memory import get_game_state, read_symbol, unpack_uint32
from modules.game import decode_string, get_symbol_name_before
from modules.modes import (
    BotMode,
    BotModeError,
    FrameInfo,
    get_bot_listeners,
    get_bot_mode_by_name,
)
from modules.plugins import plugin_profile_loaded, load_built_in_plugins
from modules.state_cache import state_cache
from modules.state_capture import install_request_handler, poll_capture_request
from modules.stats import StatsDatabase
from modules.tasks import get_global_script_context, get_tasks
from modules.nuzlocke.runtime import NuzlockeRuntime
from modules.nuzlocke.chronicle_live import attach_chronicle
from modules.nuzlocke.rule_config import CampaignRulesConfig
from modules.nuzlocke.events import RunFailed
from modules.nuzlocke.persistence import JsonEventStore
from modules.modes.util.soft_reset import soft_reset
from modules.profiler import count as profile_count
from modules.profiler import (
    enabled as profiling_enabled,
    format_snapshot,
    now as profile_now,
    timing as profile_timing,
)
from modules.stutter_trace import StutterTrace

# Contains a queue of tasks that should be run the next time a frame completes.
# This is currently used by the HTTP server component (which runs in a separate thread) to trigger things
# such as extracting the current party, which need to be done from the main thread.
# Each entry here will be executed exactly once and then removed from the queue.
work_queue: queue.Queue[callable] = queue.Queue()


# Keeps a list of inputs that have been pressed for each frame so that the HTTP server
# can fetch and accumulate them for its `Inputs` stream event.
inputs_each_frame: deque[int] = deque(maxlen=128)


class ManualBotMode(BotMode):
    @staticmethod
    def name() -> str:
        return "Manual"

    def run(self) -> Generator:
        yield


def main_loop() -> None:
    """
    This function is run after the user has selected a profile and the emulator has been started.
    """
    install_request_handler()
    try:
        if context.rom.game_name.startswith("Unsupported "):
            console.print("\n[red bold]You are running an unsupported game![/]")
            console.print(
                "\n[red]This ROM does not appear to be an exact copy of an original Gen3 game.\nIt's possible that is has been modified, or that it got corrupted while dumping the cartridge.\nWhile this might still work, chances are that some or all bot functions will not.[/]"
            )
            console.print("\n[red bold]Please do not ask for support if there are any problem with this game.[/]\n")

        # Built-in plugins are only loaded if some bot configuration actually requires them.
        # Since profile configuration can override global configuration, they can only be
        # loaded at this point where the profile has been loaded and so the full config is
        # available.
        #
        # Regular (user-provided) plugins need to be loaded in `pokebot.py` as early as possible
        # because they might add bot modes.
        load_built_in_plugins()
        plugin_profile_loaded(context.profile)

        context.stats = StatsDatabase(context.profile)
        nuzlocke_event_store = JsonEventStore(
            context.profile.path / "nuzlocke_events.json",
            # Do not touch a profile merely because the bot was launched.
            # The first event-log write belongs to a successful save boundary.
            create_on_open=False,
        )

        if context.config.http.http_server.enable:
            from modules.web.http import start_http_server

            start_http_server(
                host=context.config.http.http_server.ip,
                port=context.config.http.http_server.port,
            )

        context.bot_listeners = get_bot_listeners(context.rom)
        campaign_rules = CampaignRulesConfig.from_names(
            context.config.nuzlocke_rules.enabled_rules,
            pokeball_lower_threshold=context.config.nuzlocke_rules.pokeball_lower_threshold,
            pokeball_upper_target=context.config.nuzlocke_rules.pokeball_upper_target,
            antidote_lower_threshold=context.config.nuzlocke_rules.antidote_lower_threshold,
            antidote_target=context.config.nuzlocke_rules.antidote_target,
            potion_lower_threshold=context.config.nuzlocke_rules.potion_lower_threshold,
            potion_target=context.config.nuzlocke_rules.potion_target,
            recovery_cash_floor=context.config.nuzlocke_rules.recovery_cash_floor,
            species_clause_max_duplicates_per_area=(
                context.config.nuzlocke_rules.species_clause_max_duplicates_per_area
            ),
            gift_encounter_policy=context.config.nuzlocke_rules.gift_encounter_policy,
            safari_zone_single_area=context.config.nuzlocke_rules.safari_zone_single_area,
            capture_coverage_required_fraction=context.config.nuzlocke_rules.capture_coverage_required_fraction,
            wurmple_clause=context.config.nuzlocke_rules.wurmple_clause,
            capture_min_odds=context.config.nuzlocke_rules.capture_min_odds,
            rival_route22_fight=context.config.nuzlocke_rules.rival_route22_fight,
            intro_rival_loss_counts_as_death=context.config.nuzlocke_rules.intro_rival_loss_counts_as_death,
        )
        context.nuzlocke_runtime = NuzlockeRuntime(
            event_sink=nuzlocke_event_store,
            rule_config=campaign_rules,
            event_store=nuzlocke_event_store,
            # Durable campaign history advances with an explicit successful
            # save boundary, not with every observed battle transition.
            defer_event_persistence=True,
        )
        attach_chronicle(context.nuzlocke_runtime, context.profile.path)
        trace_output = context.profile.path / "stutter_trace.jsonl" if context.debug_stutter_trace else None
        context.stutter_trace = StutterTrace(
            enabled=context.debug_stutter_trace,
            threshold_ms=context.stutter_trace_threshold_ms,
            output=trace_output,
        )
        frame_log = None
        if context.debug_frame_time_log:
            from modules.frame_time_log import FrameTimeLog, describe_bot_state

            frame_log = context.frame_time_log = FrameTimeLog(
                # POKEBOT_FRAME_TIME_LOG_FILE redirects the log (tools/frame_profile_run.py uses it to keep the file outside the profile).
                Path(os.environ.get("POKEBOT_FRAME_TIME_LOG_FILE") or context.profile.path / "frame_times.jsonl"),
                context.frame_time_threshold_ms,
                describe=describe_bot_state,
            )
        if not context.verbose_console:
            from modules import event_log
            from modules.narrator import Narrator, game_map_label

            narrator = Narrator(
                lambda sentence: console.print(escape(sentence), style="bold cyan"), map_label=game_map_label
            )
            event_log.add_listener(narrator.observe)
        previous_frame_info: FrameInfo | None = None
        last_controller_boundary: tuple | None = None
        last_nurse_script_state = None
        nurse_entry_count = 0
        last_rom_execution_state = None
        last_message_pointer = None
        last_field_message_key = None

        from modules import stall_sampler
        from modules import trainer_readiness as _trainer_readiness
        from modules.console import print_always

        # Live runs compute trainer readiness off the frame thread (set POKEBOT_SYNC_ASSESSMENT=1 to restore the
        # old synchronous behavior for a comparison run).
        _trainer_readiness.BACKGROUND_ASSESSMENT = os.environ.get("POKEBOT_SYNC_ASSESSMENT") != "1"
        # Campaign planning waits for its route tables instead of searching routes on the frame thread (set POKEBOT_SYNC_PLANNING_ROUTES=1
        # to build them in the planning call instead, the path tests and replays use; both read the same tables).
        from modules.world_navigation import set_planning_route_mode

        set_planning_route_mode("sync" if os.environ.get("POKEBOT_SYNC_PLANNING_ROUTES") == "1" else "async")

        if os.environ.get("POKEBOT_SOURCE_POOL") != "0":
            # Trainer-source evaluation runs on worker processes so a preparation choice never freezes the frame loop.
            import atexit

            from modules.nuzlocke import trainer_preparation as _trainer_preparation
            from modules.nuzlocke.source_evaluation_pool import SourceEvaluationPool

            _source_pool = SourceEvaluationPool()
            _trainer_preparation.set_source_pool(_source_pool)
            # The live trainer-readiness gate searches its matchups on the same workers (in parallel, and away from the
            # emulator thread's interpreter lock), and the workers are started now rather than at the first assessment.
            _trainer_readiness.set_line_executor_provider(_source_pool.executor)
            _source_pool.warm()
            atexit.register(_source_pool.shutdown)

        if os.environ.get("POKEBOT_MAP_WARMER") != "0":
            # Static map data is built a little at a time during play instead of all at once when the planner first
            # needs a distant map (a 6 s freeze) or on the route worker thread (11-12 fps stretches).
            from modules.map_warmer import MapWarmer
            from modules.player import get_player_location

            map_warmer = MapWarmer(report=lambda text: print_always(lambda: text))
        else:
            map_warmer = None
        from modules import background_warmer
        from modules.player import get_player_location

        # Cold static caches (map models, port-check worlds, walks from encounter tiles) are built on a worker when a state loads and
        # on each map entry, so the planner finds them built instead of building them on the frame thread (``modules/background_warmer``).
        map_warm_worker = (
            background_warmer.BackgroundWarmer(report=lambda text: print_always(lambda: text))
            if background_warmer.enabled()
            else None
        )

        from modules import event_log

        event_log.configure_from_environment(context.profile.path if context.profile is not None else None)
        print_always(lambda: f"GIL_SWITCH_INTERVAL: {stall_sampler.configure_switch_interval() * 1000:.2f} ms")
        _sampler_context = lambda: (  # noqa: E731
            f"frame={context.frame} bot_mode={context.bot_mode!r} "
            f"objective={getattr(getattr(context, 'campaign_status', None), 'objective', None)!r} "
            f"map={getattr(getattr(context, 'campaign_status', None), 'target', None)!r}"[:260]
        )
        stall_sampler.start_from_environment(lambda message: print_always(lambda: message), _sampler_context)
        stall_sampler.start_rate_from_environment(lambda message: print_always(lambda: message), _sampler_context)

        while True:
            stall_sampler.beat()
            loop_start = profile_now()
            profile_count("main_loop_iterations")
            # Process work queue, which can be used to get the main thread to access the emulator
            # at a 'safe' time (i.e. not in the middle of emulating a frame.)
            while not work_queue.empty():
                callback = work_queue.get_nowait()
                callback()
                work_queue.task_done()

            context.frame += 1
            if frame_log is not None:
                frame_log.start_frame(context.frame)
            trace = context.stutter_trace
            if trace is not None and trace.enabled:
                trace.begin(context.frame, context.emulator.get_frame_count())
                trace_loop_start = trace.now()

            stage_start = profile_now()
            game_state = get_game_state()
            script_context = get_global_script_context()
            message_pointer = None
            message_raw = b""
            message_text = None
            try:
                if context.rom.is_emerald:
                    printer = read_symbol("sTextPrinters", size=0x24)
                    message_pointer = unpack_uint32(printer[:4])
                    # Emerald's printer stores several pointer-sized fields;
                    # inspect all of them because the first pointer is the
                    # moving cursor, not necessarily the message origin.
                    candidates = []
                    for offset in range(0, len(printer) - 3, 4):
                        pointer = unpack_uint32(printer[offset : offset + 4])
                        if 0x02000000 <= pointer < 0x02400000 or 0x08000000 <= pointer < 0x09000000:
                            try:
                                raw = context.emulator.read_bytes(pointer, 160)
                                text_value = decode_string(raw)
                                if text_value and "{" not in text_value[:1]:
                                    candidates.append((offset, pointer, text_value, raw[:32].hex()))
                            except (RuntimeError, ValueError, TypeError, IndexError):
                                pass
                    if candidates:
                        # Prefer the longest decoded candidate; cursor-derived
                        # suffixes become shorter as the printer advances.
                        base_offset, base_pointer, message_text, raw_hex = max(
                            candidates, key=lambda item: len(item[2])
                        )
                        message_key = (base_pointer, message_text)
                        if message_key != last_field_message_key:
                            diagnostic_print(
                                lambda: (
                                    "FIELD_MESSAGE_CHANGE: "
                                    f"frame={context.frame!r} printer_id=0 "
                                    f"base_pointer={base_pointer:#x} base_offset={base_offset:#x} "
                                    f"cursor_pointer={message_pointer:#x} text={message_text!r} "
                                    f"raw={raw_hex!r}"
                                ),
                                trace=True,
                            )
                        last_field_message_key = message_key
                        last_message_pointer = message_pointer
            except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
                message_pointer = None
            nurse_script_name = (
                script_context.script_function_name if script_context is not None and script_context.is_active else None
            )
            nurse_state = (
                nurse_script_name == "OldaleTown_PokemonCenter_1F_EventScript_Nurse",
                nurse_script_name,
                script_context.bytecode_pointer if script_context is not None else None,
                script_context.native_pointer if script_context is not None else None,
                tuple(script_context.stack) if script_context is not None and script_context.is_active else (),
            )
            rom_execution_state = (
                bool(script_context is not None and script_context.is_active),
                nurse_script_name,
                script_context.bytecode_pointer if script_context is not None else None,
                script_context.native_pointer if script_context is not None else None,
                tuple(script_context.stack) if script_context is not None and script_context.is_active else (),
                tuple(task.symbol for task in get_tasks()) if get_tasks() is not None else (),
            )
            if rom_execution_state != last_rom_execution_state:
                diagnostic_print(
                    lambda: (
                        "ROM_EXECUTION_TRANSITION: "
                        f"frame={context.frame!r} active={rom_execution_state[0]!r} "
                        f"script={rom_execution_state[1]!r} pc={rom_execution_state[2]!r} "
                        f"native_ptr={rom_execution_state[3]!r} stack={rom_execution_state[4]!r} "
                        f"tasks={rom_execution_state[5]!r} previous={last_rom_execution_state!r}"
                    ),
                    trace=True,
                )
            last_rom_execution_state = rom_execution_state
            nurse_active = nurse_state[0]
            if nurse_active and not (last_nurse_script_state and last_nurse_script_state[0]):
                nurse_entry_count += 1
                diagnostic_print(
                    lambda: (
                        "NURSE_INTERACTION_ENTRY: "
                        f"count={nurse_entry_count} frame={context.frame!r} "
                        f"pc={nurse_state[2]!r} native_ptr={nurse_state[3]!r} "
                        f"script={nurse_state[1]!r} stack={nurse_state[4]!r} "
                        f"previous_script={last_nurse_script_state[1] if last_nurse_script_state else None!r}"
                    ),
                    trace=True,
                )
            if last_nurse_script_state and last_nurse_script_state[0] and not nurse_active:
                diagnostic_print(
                    lambda: (
                        "NURSE_INTERACTION_EXIT: "
                        f"frame={context.frame!r} previous_pc={last_nurse_script_state[2]!r} "
                        f"previous_script={last_nurse_script_state[1]!r} "
                        f"script={nurse_state[1]!r} pc={nurse_state[2]!r} stack={nurse_state[4]!r}"
                    ),
                    trace=True,
                )
            last_nurse_script_state = nurse_state
            script_stack = script_context.stack if script_context is not None and script_context.is_active else []
            task_list = get_tasks()
            if task_list is not None:
                active_tasks = [task.symbol.lower() for task in task_list]
            else:
                active_tasks = []
            if profiling_enabled():
                profile_timing("main_frame_state_reads", stage_start)
            state_reads_elapsed = profile_now() - stage_start if profiling_enabled() else 0

            frame_setup_start = profile_now()
            frame_info = FrameInfo(
                frame_count=context.emulator.get_frame_count(),
                game_state=game_state,
                active_tasks=active_tasks,
                script_stack=script_stack,
                controller_stack=[controller.__qualname__ for controller in context.controller_stack],
                previous_frame=previous_frame_info,
            )

            controller_boundary = (
                context.bot_mode,
                type(context.bot_mode_instance).__name__ if context.bot_mode_instance is not None else None,
                tuple(frame_info.controller_stack),
            )
            if controller_boundary != last_controller_boundary:
                diagnostic_print(
                    lambda: (
                        "CONTROLLER_BOUNDARY: "
                        f"mode={context.bot_mode!r} "
                        f"mode_instance={type(context.bot_mode_instance).__name__ if context.bot_mode_instance is not None else None!r} "
                        f"stack={frame_info.controller_stack!r} "
                        f"game_state={frame_info.game_state!r} "
                        f"active_tasks={frame_info.active_tasks!r} "
                        f"script_stack={frame_info.script_stack!r}"
                    ),
                    trace=True,
                )
                last_controller_boundary = controller_boundary

            # Reset all bot listeners if the emulator has been reset.
            if previous_frame_info is not None and previous_frame_info.frame_count > frame_info.frame_count:
                state_cache.reset()
                context.bot_listeners = get_bot_listeners(context.rom)
                context.nuzlocke_runtime = NuzlockeRuntime(
                    event_sink=nuzlocke_event_store,
                    rule_config=campaign_rules,
                    event_store=nuzlocke_event_store,
                    defer_event_persistence=True,
                )
                attach_chronicle(context.nuzlocke_runtime, context.profile.path)
            if profiling_enabled():
                profile_timing("main_frame_setup", frame_setup_start)
            frame_setup_elapsed = profile_now() - frame_setup_start if profiling_enabled() else 0

            # Capture normalized state at the application frame boundary,
            # before the emulator advances. This is passive and independent of
            # bot modes, listeners, GUI rendering, and HTTP consumers.
            stage_start = profile_now()
            trace_nuzlocke_start = trace.now() if trace is not None else 0
            nuzlocke_events = context.nuzlocke_runtime.update()
            run_failure = next((event for event in nuzlocke_events if isinstance(event, RunFailed)), None)
            if trace is not None and trace.enabled:
                trace.duration("nuzlocke_duration_ms", trace_nuzlocke_start)
            if profiling_enabled():
                profile_timing("main_frame_nuzlocke", stage_start)
            nuzlocke_elapsed = profile_now() - stage_start if profiling_enabled() else 0

            new_starters_mode_created = False
            if context.bot_mode == "Manual":
                if not isinstance(context.bot_mode_instance, ManualBotMode):
                    context.emulator.reset_held_buttons()
                context.bot_mode_instance = ManualBotMode()
            elif len(context.controller_stack) == 0:
                is_new_starters_mode = context.bot_mode == "Starters"
                if is_new_starters_mode:
                    diagnostic_print(
                        "[bold yellow]CONTROLLER STARTERS HANDOFF: " "OpeningMode returned; creating StartersMode[/]",
                        trace=True,
                    )
                context.bot_mode_instance = get_bot_mode_by_name(context.bot_mode)()
                context.controller_stack.append(context.bot_mode_instance.run())
                new_starters_mode_created = is_new_starters_mode
                if is_new_starters_mode:
                    diagnostic_print(
                        "[bold yellow]CONTROLLER STARTERS HANDOFF: "
                        f"StartersMode created instance={context.bot_mode_instance!r}; "
                        "iterator appended[/]",
                        trace=True,
                    )

            controller_elapsed = 0
            try:
                stage_start = profile_now()
                trace_controller_start = trace.now() if trace is not None else 0
                # A configured campaign failure is terminal for the current
                # controller. Do not let a battle or whiteout listener emit
                # one more input before the reset handoff below.
                if run_failure is None or context.bot_mode != "Campaign Progression":
                    for listener in context.bot_listeners.copy():
                        listener.handle_frame(context.bot_mode_instance, frame_info)
                if context.bot_mode == "Manual":
                    context.controller_stack = []
                if run_failure is not None and context.bot_mode == "Campaign Progression":
                    committed = context.nuzlocke_runtime.commit_pending_events("run_failure")
                    archived = nuzlocke_event_store.quarantine(label="failed")
                    diagnostic_print(
                        lambda: (
                            "NUZLOCKE_RUN_ARCHIVED: "
                            f"frame={run_failure.frame!r} reason={run_failure.reason!r} "
                            f"committed={committed!r} archived={str(archived)!r}"
                        ),
                        trace=True,
                    )
                    console.print(
                        "[bold red]Nuzlocke run failed[/] "
                        f"({run_failure.reason}); archived history at {archived or nuzlocke_event_store.path}. "
                        "Soft resetting."
                    )
                    # The whiteout listener may have placed its normal
                    # dialogue handler on this stack. A terminal campaign
                    # failure owns the handoff, so discard all old tactical
                    # and listener generators before resetting the emulator.
                    context.controller_stack.clear()
                    context.emulator.reset_held_buttons()
                    # A new run starts with every piece of campaign session state at its default (the standing training decision, the
                    # recovery attempt, trainer facts, preparation plan): the registry knows them all, a hand-kept list does not.
                    context.campaign.reset()
                    from modules.console import reset_completed_objective_announcements

                    reset_completed_objective_announcements()  # the new run's objectives are announced again
                    context.controller_stack.append(soft_reset(release_on_new_game=True))
                if len(context.controller_stack) > 0:
                    profile_count("controller_next_calls")
                    if new_starters_mode_created:
                        diagnostic_print(
                            "[bold yellow]CONTROLLER STARTERS HANDOFF: " "advancing newly-created StartersMode[/]",
                            trace=True,
                        )
                    active_controller_qualname = context.controller_stack[-1].__qualname__
                    is_starter_flow_controller = active_controller_qualname in (
                        "StartersMode.run",
                        "BattleListener.fight",
                        "isolate_inputs.<locals>.wrapper_function",
                        "DebugUtil.track.<locals>.wrapper_function",
                    )
                    if is_starter_flow_controller:
                        diagnostic_print(
                            lambda: (
                                "STARTER_FLOW: main_loop before next(controller) "
                                f"controller={active_controller_qualname!r} "
                                f"stack={[controller.__qualname__ for controller in context.controller_stack]!r}"
                            ),
                            trace=True,
                        )
                    try:
                        if (
                            "recovery" in active_controller_qualname.lower()
                            or "CampaignController" in active_controller_qualname
                        ):
                            diagnostic_print(
                                lambda: (
                                    "CONTROLLER_LIFECYCLE: phase=before_next "
                                    f"frame={context.frame!r} stack_depth={len(context.controller_stack)} "
                                    f"top={active_controller_qualname!r} stack={frame_info.controller_stack!r}"
                                ),
                                trace=True,
                            )
                        next(context.controller_stack[-1])
                    finally:
                        if (
                            "recovery" in active_controller_qualname.lower()
                            or "CampaignController" in active_controller_qualname
                        ):
                            diagnostic_print(
                                lambda: (
                                    "CONTROLLER_LIFECYCLE: phase=after_next "
                                    f"frame={context.frame!r} stack_depth={len(context.controller_stack)} "
                                    f"top={active_controller_qualname!r} stack={[controller.__qualname__ for controller in context.controller_stack]!r}"
                                ),
                                trace=True,
                            )
                        if is_starter_flow_controller:
                            diagnostic_print(
                                lambda: (
                                    "STARTER_FLOW: main_loop after next(controller) "
                                    f"controller={active_controller_qualname!r} "
                                    f"stack={[controller.__qualname__ for controller in context.controller_stack]!r}"
                                ),
                                trace=True,
                            )
                    if new_starters_mode_created:
                        diagnostic_print(
                            "[bold yellow]CONTROLLER STARTERS HANDOFF: "
                            "newly-created StartersMode advance returned or raised[/]",
                            trace=True,
                        )
                if profiling_enabled():
                    profile_timing("main_frame_controller", stage_start)
                controller_elapsed = profile_now() - stage_start if profiling_enabled() else 0
                if trace is not None and trace.enabled:
                    trace.duration("controller_duration_ms", trace_controller_start)
            except (StopIteration, GeneratorExit):
                completed_controller = context.controller_stack.pop()
                if completed_controller.__qualname__ in (
                    "StartersMode.run",
                    "BattleListener.fight",
                    "isolate_inputs.<locals>.wrapper_function",
                    "DebugUtil.track.<locals>.wrapper_function",
                ):
                    diagnostic_print(
                        lambda: (
                            "STARTER_FLOW: main_loop popped completed controller "
                            f"controller={completed_controller.__qualname__!r} "
                            f"stack={[controller.__qualname__ for controller in context.controller_stack]!r}"
                        ),
                        trace=True,
                    )
            except BotModeError as e:
                context.emulator.reset_held_buttons()
                context.message = str(e)
                context.set_manual_mode()
            except TimeoutError:
                console.print_exception()
                sys.exit(1)
            except Exception as e:
                console.print_exception()
                context.emulator.reset_held_buttons()
                context.message = f"Internal Bot Error: {str(e)}"
                if context.debug:
                    context.debug_stepping_mode()
                    if hasattr(sys, "gettrace") and sys.gettrace() is not None:
                        breakpoint()
                else:
                    context.set_manual_mode()

            stage_start = profile_now()
            trace_emulator_start = trace.now() if trace is not None else 0
            if trace is not None and trace.enabled:
                trace.mark("emulator_advance_start_wall_ns", time.time_ns())
            if map_warm_worker is not None and context.frame % 30 == 0 and context.bot_mode == "Campaign Progression":
                try:
                    current_map = get_player_location()[0]
                    map_warm_worker.note_map(getattr(current_map, "value", current_map))
                except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
                    pass  # mid-transition or unreadable: noted on a later frame
            if map_warmer is not None and map_warmer.ready() and context.bot_mode == "Campaign Progression":
                try:
                    current_map = get_player_location()[0]
                    map_warmer.step(getattr(current_map, "value", current_map))
                except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
                    pass  # mid-transition or unreadable: try again on a later frame
            inputs_each_frame.append(context.emulator.get_inputs())
            if frame_log is not None:
                frame_log.before_emulator()
            poll_capture_request()
            context.emulator.run_single_frame()
            if frame_log is not None:
                frame_log.after_emulator(getattr(context.emulator, "last_pacing_seconds", 0.0))
            if trace is not None and trace.enabled:
                advance_end_wall_ns = time.time_ns()
                trace.mark("emulator_advance_end_wall_ns", advance_end_wall_ns)
                previous_end_wall_ns = getattr(trace, "_last_advance_end_wall_ns", None)
                advance_start_wall_ns = trace.current.get("emulator_advance_start_wall_ns")
                if previous_end_wall_ns is not None and advance_start_wall_ns is not None:
                    trace.mark(
                        "inter_frame_interval_ms",
                        round((advance_start_wall_ns - previous_end_wall_ns) / 1_000_000, 3),
                    )
                trace._last_advance_end_wall_ns = advance_end_wall_ns
                trace.duration("emulator_advancement_duration_ms", trace_emulator_start)
                trace.duration("total_frame_duration_ms", trace_loop_start)
                trace.mark("application_frame", context.frame)
                trace.mark("emulator_frame", context.emulator.get_frame_count())
                trace.finish()
            if profiling_enabled():
                profile_timing("main_frame_emulator", stage_start)
                profile_timing("main_frame_total", loop_start)
                emulator_elapsed = profile_now() - stage_start
                total_elapsed = profile_now() - loop_start
                if total_elapsed >= 20_000_000:
                    profile_print(
                        lambda: (
                            f"FRAME_STALL frame={context.frame} emulator_frame={context.emulator.get_frame_count()} "
                            f"total_ms={total_elapsed / 1_000_000:.3f} "
                            f"state_reads_ms={state_reads_elapsed / 1_000_000:.3f} "
                            f"setup_ms={frame_setup_elapsed / 1_000_000:.3f} "
                            f"nuzlocke_ms={nuzlocke_elapsed / 1_000_000:.3f} "
                            f"controller_ms={controller_elapsed / 1_000_000:.3f} "
                            f"emulator_ms={emulator_elapsed / 1_000_000:.3f} "
                            f"stack_depth={len(context.controller_stack)} "
                            f"profile={format_snapshot()}"
                        )
                    )
            previous_frame_info = frame_info
            previous_frame_info.previous_frame = None

    except SystemExit:
        raise
    except Exception:
        console.print_exception(show_locals=True)
        sys.exit(1)
