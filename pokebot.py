"""Main program entrypoint."""

import argparse
import atexit
import os
import pathlib
import platform
from dataclasses import dataclass

from modules.runtime import is_bundled_app, get_base_path
from modules.version import pokebot_name, pokebot_version

OS_NAME = platform.system()
gui = None


# On Windows, the bot can be started by clicking this Python file. In that case, the terminal
# window is only open for as long as the bot runs, which would make it impossible to see error
# messages during a crash.
# For those cases, we register an `atexit` handler that will wait for user input before closing
# the terminal window.
def on_exit() -> None:
    try:
        from modules.context import context

        observer = getattr(context, "gate_live_observer", None)
        flush = getattr(observer, "flush", None)
        if callable(flush):
            flush()
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        pass
    if OS_NAME == "Windows":
        import psutil
        import os

        parent_process_name = psutil.Process(os.getppid()).name()
        if parent_process_name == "py.exe" or is_bundled_app():
            if gui is not None and gui.window is not None:
                gui.window.withdraw()

            input("\nPress Enter to close...")


atexit.register(on_exit)


@dataclass
class StartupSettings:
    profile: "Profile | None"
    debug: bool
    bot_mode: str
    headless: bool
    no_video: bool
    no_audio: bool
    no_theme: bool
    use_opengl: bool
    emulation_speed: int
    always_on_top: bool
    config_path: str
    debug_trace: bool = False
    debug_profile: bool = False
    stutter_trace: bool = False
    stutter_threshold_ms: float = 50.0
    frame_time_log: bool = False
    verbose_console: bool = False
    frame_time_threshold_ms: float = 16.7
    debug_log_path: pathlib.Path | None = None
    no_save_state: bool = False
    gate_live_config: pathlib.Path | None = None
    profile_source: str = "unknown"


def directory_arg(value: str) -> pathlib.Path:
    """Determine if the value is a valid readable directory.

    :param value: Directory to verify.
    """
    path_obj = pathlib.Path(value)
    if not path_obj.is_dir() or not path_obj.exists():
        from modules import exceptions

        raise exceptions.CriticalDirectoryMissing(value)
    return path_obj


def parse_arguments(bot_mode_names: list[str]) -> StartupSettings:
    """Parses command-line arguments."""
    parser = argparse.ArgumentParser(description=f"{pokebot_name} {pokebot_version}")
    parser.add_argument(
        "profile",
        nargs="?",
        help="Profile to initialize. Otherwise, the profile selection menu will appear.",
    )
    parser.add_argument(
        "-m",
        "--bot-mode",
        choices=bot_mode_names,
        help="Initial bot mode (default: Manual).",
    )
    parser.add_argument(
        "-s",
        "--emulation-speed",
        choices=["0", "1", "2", "3", "4", "8", "16", "32"],
        help="Initial emulation speed (0 for unthrottled; default: 1)",
    )
    parser.add_argument(
        "-hl",
        "--headless",
        action="store_true",
        help="Run without a GUI, only using the console.",
    )
    parser.add_argument(
        "-nv",
        "--no-video",
        action="store_true",
        help="Turn off video output by default.",
    )
    parser.add_argument(
        "-na",
        "--no-audio",
        action="store_true",
        help="Turn off audio output by default.",
    )
    parser.add_argument("-nt", "--no-theme", action="store_true", help="Turn off the fancy GUI theme.")
    parser.add_argument(
        "-gl",
        "--use-opengl",
        action="store_true",
        help="Use OpenGL to render the video output (potentially faster)",
    )
    parser.add_argument(
        "-t",
        "--always-on-top",
        action="store_true",
        help="Keep the bot window always on top of other windows.",
    )
    parser.add_argument(
        "-d",
        "--debug",
        action="store_true",
        help="Enable extra debug options and a debug menu.",
    )
    parser.add_argument(
        "--debug-trace",
        "--trace",
        dest="debug_trace",
        action="store_true",
        help="Enable high-volume diagnostic tracing (implies --debug).",
    )
    parser.add_argument(
        "--debug-profile",
        dest="debug_profile",
        action="store_true",
        help="Enable performance profiling without enabling trace diagnostics.",
    )
    parser.add_argument(
        "--stutter-trace",
        action="store_true",
        help="Capture rolling frame traces around stalls and cached-route events.",
    )
    parser.add_argument(
        "--stutter-threshold-ms",
        type=float,
        default=50.0,
        help="Stutter trace total-frame threshold in milliseconds (default: 50).",
    )
    parser.add_argument(
        "--verbose-console",
        action="store_true",
        help="Also print the Rich diagnostic panels and KIND: lines. By default the console shows short plain-language lines about what the bot is doing.",
    )
    parser.add_argument(
        "--frame-time-log",
        action="store_true",
        help="Write every frame whose work exceeds the threshold, with what the bot was doing, to frame_times.jsonl in the profile directory.",
    )
    parser.add_argument(
        "--frame-time-threshold-ms",
        type=float,
        default=16.7,
        help="Frame-time log threshold in milliseconds (default: 16.7, one frame at 60 FPS).",
    )
    parser.add_argument(
        "--debug-log",
        "--log-file",
        dest="debug_log_path",
        type=pathlib.Path,
        metavar="PATH",
        help="Also write console output to PATH; combine with --debug-trace for diagnostic logs.",
    )
    parser.add_argument(
        "--no-save-state",
        action="store_true",
        help="Do not write a save state when the bot shuts down.",
    )
    parser.add_argument(
        "--gate-live-config",
        type=pathlib.Path,
        metavar="PATH",
        help="Arm explicit source-gate edge evidence from a JSON configuration.",
    )
    parser.add_argument("-c", "--config", type=directory_arg, dest="config_path", help=argparse.SUPPRESS)
    args = parser.parse_args()

    preselected_profile: Profile | None = None
    profile_source = "unknown"
    if args.profile and profile_directory_exists(args.profile):
        preselected_profile = load_profile_by_name(args.profile)
        profile_source = "CLI"

    return StartupSettings(
        profile=preselected_profile,
        debug=bool(args.debug or args.debug_trace),
        bot_mode=args.bot_mode or "Manual",
        headless=bool(args.headless),
        no_video=bool(args.no_video),
        no_audio=bool(args.no_audio),
        no_theme=bool(args.no_theme),
        use_opengl=bool(args.use_opengl),
        emulation_speed=int(args.emulation_speed or "1"),
        always_on_top=bool(args.always_on_top),
        config_path=args.config_path,
        debug_trace=bool(args.debug_trace),
        debug_profile=bool(args.debug_profile),
        stutter_trace=bool(args.stutter_trace),
        stutter_threshold_ms=float(args.stutter_threshold_ms),
        frame_time_log=bool(args.frame_time_log),
        verbose_console=bool(args.verbose_console),
        frame_time_threshold_ms=float(args.frame_time_threshold_ms),
        debug_log_path=args.debug_log_path,
        no_save_state=bool(args.no_save_state),
        gate_live_config=args.gate_live_config,
        profile_source=profile_source,
    )


if __name__ == "__main__":
    if not is_bundled_app():
        from requirements import check_requirements

        check_requirements()
    from modules.context import context
    from modules.console import configure_console_log, console
    from modules.exceptions_hook import register_exception_hook
    from modules.main import main_loop
    from modules.modes import get_bot_mode_names
    from modules.plugins import load_plugins
    from modules.profiles import Profile, profile_directory_exists, load_profile_by_name
    from updater import run_updater

    register_exception_hook()
    load_plugins()

    # This catches the signal Windows emits when the underlying console window is closed
    # by the user. We still want to save the emulator state in that case, which would not
    # happen by default!
    if OS_NAME == "Windows":
        import win32api

        def win32_signal_handler(signal_type):
            if signal_type == 2 and context.emulator is not None:
                context.emulator.shutdown()

        win32api.SetConsoleCtrlHandler(win32_signal_handler, True)

    startup_settings = parse_arguments(get_bot_mode_names())
    if startup_settings.gate_live_config is not None:
        from modules.nuzlocke.gate_live_observation import load_gate_live_observer

        context.gate_live_observer = load_gate_live_observer(startup_settings.gate_live_config)
    configure_console_log(startup_settings.debug_log_path)
    console.print(f"Starting [bold cyan]{pokebot_name} {pokebot_version}![/]")

    from modules.stall_dump import enable_from_environment as enable_stall_dump

    stall_dump_path = enable_stall_dump()
    if stall_dump_path is not None:
        console.print(f"Periodic stack dumps enabled: {stall_dump_path}")

    if not is_bundled_app() and not (get_base_path() / ".git").is_dir():
        run_updater()

    if startup_settings.headless:
        from modules.gui.headless import PokebotHeadless

        gui = PokebotHeadless(main_loop, on_exit)
    else:
        from modules.gui import PokebotGui

        # Previously, theming could _only_ be disabled through an environment flag. Now, it can
        # be disabled using a command-line argument but for backward-compatibility reasons we
        # accept either.
        no_theme = os.getenv("POKEBOT_UNTHEMED") == "1" or startup_settings.no_theme
        gui = PokebotGui(
            main_loop,
            on_exit,
            no_theme=no_theme,
            use_opengl=startup_settings.use_opengl,
        )
    context.gui = gui

    gui.run(startup_settings)
