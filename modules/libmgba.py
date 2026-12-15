import atexit
import inspect
import queue
import sys
import time
import zlib
from collections import deque
from contextlib import contextmanager
from queue import Queue

import PIL.Image
import PIL.PngImagePlugin
import sounddevice

import mgba.audio
import mgba.core
import mgba.gba
import mgba.image
import mgba.log
import mgba.png
import mgba.vfs
from mgba import ffi, lib, libmgba_version_string
from modules.console import console, diagnostic_print
from modules.context import context
from modules.profiles import Profile
from modules.tasks import task_is_active
from modules.profiler import count, now, timing

SAMPLE_RATE_MULTIPLIER = 59.727500569606 / 60

input_map = {
    "A": 0x1,
    "B": 0x2,
    "Select": 0x4,
    "Start": 0x8,
    "Right": 0x10,
    "Left": 0x20,
    "Up": 0x40,
    "Down": 0x80,
    "R": 0x100,
    "L": 0x200,
}


def inputs_to_strings(inputs: int) -> list[str]:
    """
    :return: Converts the bitfield representing the emulator's input state to a list
             of button names that are being pressed.
    """
    return [key for key in input_map if inputs & input_map[key]]


_RECENT_A_PRESSES = 8


class PerformanceTracker:
    """
    This is a little helper utility used for measuring the FPS rate and allowing
    the emulator to calculate how long it needs to wait to hit a targeted FPS rate.
    """

    last_render_time: int = 0
    last_frame_time: int = 0

    fps_history: deque[int] = deque([0], maxlen=60)
    frame_counter: int = 0
    frame_counter_time: int = 0

    time_spent_in_bot_fraction_history: deque[float] = deque([0.0], maxlen=60)
    time_spent_emulating: int = 0
    time_spent_total: int = 0

    def track_render(self) -> None:
        self.last_render_time = time.time_ns()

    def time_since_last_render(self) -> int:
        return time.time_ns() - self.last_render_time

    def track_frame(self) -> None:
        now = time.time_ns()
        self.time_spent_total += now - self.last_frame_time
        self.last_frame_time = now
        current_second = int(time.time())
        if self.frame_counter_time != current_second:
            self.fps_history.append(self.frame_counter)
            self.frame_counter = 0
            self.frame_counter_time = current_second

            if self.time_spent_total > 0:
                time_spent_in_bot = self.time_spent_total - self.time_spent_emulating
                self.time_spent_in_bot_fraction_history.append(time_spent_in_bot / self.time_spent_total)

            self.time_spent_total = 0
            self.time_spent_emulating = 0

        self.frame_counter += 1

    def time_since_last_frame(self) -> int:
        return time.time_ns() - self.last_frame_time


# A wait is shown at real-time speed, but a frame held to exactly 1/60 s is measured at 58-59 fps over a two-second window once sleep granularity is counted (11
# of 92 slow windows in one Roxanne fight, all 58-59 fps; owner, 2026-12-04: never below 60 fps). Pacing at 61 per second measures at 60 or more.
WAIT_PACING_FRAME_SECONDS = 1 / 61


def _caller_chain(limit: int) -> str:
    """``name:line`` of the ``limit`` frames above the caller of the function that called this one, outermost first.

    ``traceback.extract_stack`` stats every source file on the stack (``linecache.checkcache``); on every A press that was a 1 s outlier in the
    2026-12-09 frame-time profile. Walking the live frames reads only code objects and line numbers.
    """

    names = []
    frame = sys._getframe(2)  # skip this helper and the method that asked for the chain
    while frame is not None and len(names) < limit:
        names.append(f"{frame.f_code.co_name}:{frame.f_lineno}")
        frame = frame.f_back
    return " <- ".join(reversed(names))


class LibmgbaEmulator:
    """
    This class wraps libmgba and handles the actual emulation of a game, and exposes some of the
    emulator's functions (such as memory access and I/O)
    """

    _video_enabled: bool = True
    _audio_enabled: bool = False
    _throttled: bool = True
    _wait_pacing: bool = False
    _pace_deadline: float | None = None
    _wait_pacing_since: float = 0.0
    _speed_factor: float = 1
    # How often a frame should be drawn to the screen (can be less frequent than the emulation rate)
    _target_seconds_per_render = 1 / 60

    _audio_stream: sounddevice.RawOutputStream | None = None
    _audio_sample_rate: int = 32768
    _last_audio_data: Queue[bytes]

    def __init__(
        self,
        profile: Profile,
        on_frame_callback: callable,
        is_test_run: bool = False,
        save_state_on_shutdown: bool = True,
    ):
        if not is_test_run:
            console.print(f"Running [cyan]{libmgba_version_string()}[/]")

        # Prevents relentless spamming to stdout by libmgba.
        mgba.log.silence()

        self._profile = profile
        self._save_state_on_shutdown = save_state_on_shutdown
        self._core = mgba.core.load_path(str(profile.rom.file))
        if not self._core:
            raise RuntimeError(f"Could not load ROM file {str(profile.rom.file)}")

        # libmgba needs a save file to be loaded, or otherwise it will not save anything
        # to disk if the player saves the game. This can be an empty file.
        self._current_save_path = profile.path / "current_save.sav"
        if not is_test_run:
            if not self._current_save_path.exists():
                # Create an empty file if a save game does not exist yet.
                with open(self._current_save_path, "wb"):
                    pass
            self._save = mgba.vfs.open_path(str(self._current_save_path), "r+")
            self._core.load_save(self._save)
        self._last_audio_data = Queue(maxsize=128)

        self._screen = mgba.image.Image(*self._core.desired_video_dimensions())
        self._core.set_video_buffer(self._screen)
        self._core.reset()
        self._frame_data = None

        # Whenever the emulator closes, it stores the current state in `current_state.ss1`.
        # Load this file if it exists, to continue exactly where we left off.
        self._current_state_path = profile.path / "current_state.ss1"
        if not is_test_run and self._current_state_path.exists():
            with open(self._current_state_path, "rb") as state_file:
                self.load_save_state(state_file.read())

        self._memory: mgba.gba.GBAMemory = self._core.memory
        self._on_frame_callback = on_frame_callback
        self._performance_tracker = PerformanceTracker()

        self._gba_audio = self._core.get_audio_channels()
        self._reset_audio()

        self._prev_pressed_inputs: int = 0
        self._pressed_inputs: int = 0
        self._fresh_input_pending: int = 0
        self._fresh_pulse_pending: int = 0
        self._held_inputs: int = 0
        # Input masks for the last two frames actually sent to mGBA.  Keep
        # these separate from _pressed_inputs, which is only a pending pulse.
        # The ROM derives JOY_NEW/JOY_HELD/JOY_RELEASE from this transition.
        self._previous_frame_inputs: int = 0
        self._current_frame_inputs: int = 0

        if not is_test_run:
            atexit.register(self.shutdown)
            self._core._callbacks.savedata_updated.append(self.backup_current_save_game)

    def _reset_audio(self) -> None:
        """
        This is called at the start of the emulation, as well as when there has been
        an error during playback. The latter can happen if the audio device suddenly
        disappears (e.g. a USB headset being unplugged.)

        In that case, we will attempt to re-start the audio stream (which should then
        use the new default device) or, if that fails, disable audio playback entirely.
        """
        if self._audio_stream is not None:
            self._audio_stream.stop(ignore_errors=True)
            self._audio_stream.close(ignore_errors=True)
            self._audio_stream = None

        try:
            default_sound_device = sounddevice.query_devices(device=sounddevice.default.device, kind="output")
            sample_rate = int(default_sound_device["default_samplerate"])

            if default_sound_device["max_output_channels"] < 2:
                raise sounddevice.PortAudioError(
                    "Your audio device does not support stereo. What on earth are you using, a yoghurt pot telephone?!"
                )

            self._gba_audio.set_rate(int(sample_rate * SAMPLE_RATE_MULTIPLIER))
            self._audio_stream = sounddevice.RawOutputStream(channels=2, samplerate=sample_rate, dtype="int16")
            if self._throttled:
                self._audio_stream.start()
            self._audio_sample_rate = sample_rate
        except sounddevice.PortAudioError as error:
            console.print(f"[red]{str(error)}[/]")
            console.print("[red bold]Failed to initialise sound![/] [red]Sound will be disabled.[/]")
            self._audio_stream = None
            self._gba_audio.set_rate(int(32768 * SAMPLE_RATE_MULTIPLIER))
            self._audio_sample_rate = 32768

    def reset(self) -> None:
        # Runtime transition observations describe one emulator session only.
        from modules.navigation import clear_runtime_transition_observations

        clear_runtime_transition_observations()
        self._core.reset()

    @staticmethod
    def _commit_nuzlocke_events(boundary: str) -> None:
        """Commit buffered Nuzlocke events after a successful save.

        ``--no-save-state`` only suppresses the automatic shutdown save.  A
        manual save state or an in-game save still reaches this boundary and
        therefore still makes the corresponding event history durable.
        """

        runtime = getattr(context, "nuzlocke_runtime", None)
        commit = getattr(runtime, "commit_pending_events", None)
        if not callable(commit):
            return
        committed = commit(boundary)
        diagnostic_print(
            lambda: f"NUZLOCKE_SAVE_BOUNDARY: boundary={boundary!r} committed={committed}",
            trace=True,
        )

    @staticmethod
    def _export_nuzlocke_companion(state_path) -> None:
        """Write the campaign's event history beside a diagnostic state (``<state>.nuzlocke_events.json``) so the state can be replayed as the
        campaign it came from; copy it over the profile's ``nuzlocke_events.json`` (and ``.provenance``) first. Never raises.
        """

        try:
            runtime = getattr(context, "nuzlocke_runtime", None)
            export = getattr(runtime, "export_events_snapshot", None)
            if callable(export):
                written = export(state_path.with_name(state_path.name + ".nuzlocke_events.json"))
                console.print(f"Nuzlocke events companion written ({written} pending events).")
        except Exception as error:  # a diagnostic aid must not stop a run
            console.print(f"Nuzlocke events companion not written: {type(error).__name__}: {error}")

    @staticmethod
    def _is_named_capture(suffix: str) -> bool:
        """The bot's own diagnostic captures carry an ``at_`` suffix; periodic and manual saves do not."""

        return str(suffix or "").startswith("at_")

    def create_save_state(self, suffix: str = "", *, diagnostic: bool = False) -> None:
        """Save a state into ``states/``. ``diagnostic`` writes only that file: ``current_state.ss1`` stays as it is and no Nuzlocke events are committed
        (a state requested from a live run must not change what the run resumes from or when its events persist)."""

        states_directory = self._profile.path / "states"
        if not states_directory.exists():
            states_directory.mkdir()

        screenshot = self.get_screenshot()
        extra_chunks = PIL.PngImagePlugin.PngInfo()
        extra_chunks.add(b"gbAs", zlib.compress(self.get_save_state()))

        # First, we store the current state as a new file inside the `states/` directory -- so that in case
        # anything goes wrong here (full disk or whatever) we catch it before overriding the current state.
        # This also serves as a backup directory -- in case the bot does something dumb, the user can just
        # restore one of the states from this directory.
        filename = time.strftime("%Y-%m-%d_%H-%M-%S")
        if suffix:
            filename += f"_{suffix}"
        filename += ".ss1"
        backup_path = states_directory / filename
        with open(backup_path, "wb") as state_file:
            screenshot.save(state_file, format="PNG", pnginfo=extra_chunks)

        console.print(f"Save state {backup_path} created!")
        if diagnostic or self._is_named_capture(suffix):
            # The bot's own captures (``at_stall_*``, ``at_<objective>``, ...) get the same companions as a requested one: round 19's
            # NO_VALID_ACTION state had none, so its replay started a fresh campaign record and could not be trusted for history.
            self._export_nuzlocke_companion(backup_path)
            from modules.replay_bookkeeping import write_companion

            write_companion(backup_path, backup_path.with_name(backup_path.name + ".nuzlocke_events.json"))
        if diagnostic:
            return

        # Once that succeeds, override `current_state.ss1` (which is what the bot loads on startup.)
        if backup_path.stat().st_size > 0:
            with open(self._current_state_path, "wb") as state_file:
                screenshot.save(state_file, format="PNG", pnginfo=extra_chunks)

        console.print("Updated `current_state.ss1`!")
        self._commit_nuzlocke_events("save_state")

    def shutdown(self) -> None:
        """
        This method is called whenever the bot shuts down, either because and error occurred or because
        the user initiated the exit (by pressing Escape or closing the window.)

        It's saving the current emulator state into a save state file so that the next time the bot starts,
        it can just continue where it has been so rudely interrupted.
        """
        console.print("[yellow]Shutting down...[/]")

        if self._save_state_on_shutdown:
            self.create_save_state()
        else:
            console.print("Save state disabled; leaving current_state.ss1 unchanged.")

    def backup_current_save_game(self) -> None:
        """
        This is called every time the emulator writes out the save game (which happens when the player
        uses the 'Save' function in-game.)

        For backup purposes, we keep a copy of every save ever created and put it inside the profile's
        `saves/` directory.
        """
        with open(self._current_save_path, "rb") as save_file:
            saves_directory = self._profile.path / "saves"
            if not saves_directory.exists():
                saves_directory.mkdir()
            with open(saves_directory / time.strftime("%Y-%m-%d_%H-%M-%S.sav"), "wb") as backup_file:
                backup_file.write(save_file.read())
        self._commit_nuzlocke_events("game_save")

    def get_frame_count(self) -> int:
        """
        :return: The number of frames since the start of this emulation session
        """
        return self._core.frame_counter

    def get_image_dimensions(self) -> tuple[int, int]:
        """
        :return: The screen resolution (width, height) of the GBA
        """
        return self._core.desired_video_dimensions()

    def get_current_fps(self) -> int:
        """
        :return: Number of frames emulated in the last second
        """
        return self._performance_tracker.fps_history[-1]

    def get_current_time_spent_in_bot_fraction(self) -> float:
        """
        This indicates what fraction of time per frame has been spent in bot processing code (i.e. outside of this
        class) compared

        Note that this only compares bot processing time to emulation time, while entirely ignoring video rendering
        and audio output. This is so the number stays consistent whether throttling is enabled and video is
        turned on or off.

        But it means that this number does not necessarily reflect how much _actual_ time is being spent in bot code,
        just how it compares to mGBA's processing time. It is meant to serve as an indicator whether bot processing
        performance improved or worsened during development, rather than the absolute number being meaningful.

        :return: Fraction of time spent in bot processing code in the last second compared to emulation
        """
        return self._performance_tracker.time_spent_in_bot_fraction_history[-1]

    def get_video_enabled(self) -> bool:
        return self._video_enabled

    def set_video_enabled(self, video_enabled: bool) -> None:
        """
        Enable or disable video.

        Apart from preventing the image from being rendered to the GUI, this will also toggle between
        the 'real' and the dummy renderer inside libmgba. The latter will just ignore any command that
        has to do with rendering, vastly speeding up the emulation.

        This also means that taking screenshots is not possible while video is disabled.

        :param video_enabled: Whether video output is enabled or not.
        """
        self._video_enabled = video_enabled

        self._core._native.video.renderer.disableBG[0] = not video_enabled
        self._core._native.video.renderer.disableBG[1] = not video_enabled
        self._core._native.video.renderer.disableBG[2] = not video_enabled
        self._core._native.video.renderer.disableBG[3] = not video_enabled
        self._core._native.video.renderer.disableOBJ = not video_enabled

        self._core._native.video.renderer.disableWIN[0] = not video_enabled
        self._core._native.video.renderer.disableWIN[1] = not video_enabled
        self._core._native.video.renderer.disableOBJWIN = not video_enabled

    def get_audio_enabled(self) -> bool:
        return self._audio_enabled

    def set_audio_enabled(self, audio_enabled) -> None:
        self._audio_enabled = audio_enabled

    def set_wait_pacing(self, enabled: bool) -> None:
        """While ``True`` and the emulator is otherwise unthrottled, hold each frame to 1/60 s.

        The campaign waits for a worker (a trainer assessment, a source evaluation) with the avatar standing still. Unthrottled, a 6 s wait is
        thousands of frames of standing; at real-time speed it is 6 s, which is what a viewer would see and what game time should count. It
        needs no audio stream, so switching it on and off is free (``set_throttle`` re-creates the audio device).
        """

        enabled = bool(enabled)
        if enabled and not self._wait_pacing:
            self._wait_pacing_since = time.monotonic()
        self._wait_pacing = enabled
        self._pace_deadline = None

    # A wait that never reports its end must not hold the game at real-time speed for good (run 74 did, for 70 minutes): pacing lapses on its own
    # after this long. Waits are seconds; the longest, a boss assessment, is bounded by its own deadline.
    WAIT_PACING_LIMIT_SECONDS = 45.0

    def _wait_pacing_active(self) -> bool:
        if not self._wait_pacing:
            return False
        if time.monotonic() - self._wait_pacing_since > self.WAIT_PACING_LIMIT_SECONDS:
            self._wait_pacing = False
            return False
        return True

    def get_throttle(self) -> bool:
        """
        :return: Whether the emulator currently runs at 1× speed (True) or unthrottled (False)
        """
        return self._throttled

    def set_throttle(self, is_throttled: bool) -> None:
        """
        :param is_throttled: True for 1× speed, False for unthrottled
        """
        was_throttled = self._throttled
        self._throttled = is_throttled

        try:
            if is_throttled and not was_throttled:
                self._reset_audio()
            elif self._audio_stream is not None and not is_throttled and was_throttled:
                self._audio_stream.stop()
                self._audio_stream.close()
                self._audio_stream = None
        except sounddevice.PortAudioError as error:
            action = "disabling" if was_throttled else "enabling"
            console.print(f"[bold red]Error while {action} audio:[/] [red]{str(error)}[/]")
            self._reset_audio()

    def get_speed_factor(self) -> float:
        return self._speed_factor

    def set_speed_factor(self, speed_factor: float) -> None:
        self._speed_factor = speed_factor

        if self._audio_stream is not None:
            self._gba_audio.set_rate(int(SAMPLE_RATE_MULTIPLIER * self._audio_stream.samplerate / speed_factor))

    def get_save_state(self) -> bytes:
        """
        Returns the current serialised emulator state (i.e. a save state in mGBA parlance)
        :return: The raw save state data
        """
        return self._core.save_state()

    def load_save_state(self, state: bytes) -> None:
        """
        Loads a serialised emulator state (i.e. a save state in mGBA parlance)
        :param state: The raw save state data
        """
        vfile = mgba.vfs.VFile.fromEmpty()
        vfile.write(state, len(state))
        vfile.seek(0, whence=0)
        self._core.load_state(vfile)

    def load_save_game(self, save_game: bytes) -> None:
        """
        Loads GBA save data from a string. This should only be used for testing
        because it means that save data will not be written out to a file after
        an in-game save.
        :param save_game: The raw save game data.
        """
        vfile = mgba.vfs.VFile.fromEmpty()
        vfile.write(save_game, len(save_game))
        vfile.seek(0, whence=0)
        self._core.load_save(vfile)

    def read_save_data(self) -> bytes:
        """
        Reads and returns the contents of the save game (SRAM/Flash)
        :return: Save data
        """
        vfile = mgba.vfs.VFile.fromEmpty()
        lib.GBASavedataClone(ffi.addressof(self._core._native.memory.savedata), vfile.handle)
        vfile.seek(0, whence=0)
        return vfile.read_all()

    def read_bytes(self, address: int, length: int = 1) -> bytes:
        """
        Reads a block of memory from an arbitrary address on the system
        bus. That means that you need to specify the full memory address
        rather than an offset relative to the start of a given memory
        area.

        This is helpful if you are working with the symbol table or
        pointers.

        :param address: Full memory address to read from
        :param length: Number of bytes to read
        :return: Data read from that memory location
        """
        bank = address >> 0x18
        result = bytearray(length)
        if bank == 0x2:
            offset = address & 0x3FFFF
            if offset + length > 0x3FFFF:
                raise RuntimeError("Illegal range: EWRAM only extends from 0x02000000 to 0x0203FFFF")
            ffi.memmove(
                result,
                ffi.cast("char*", self._core._native.memory.wram) + offset,
                length,
            )
        elif bank == 0x3:
            offset = address & 0x7FFF
            if offset + length > 0x7FFF:
                raise RuntimeError("Illegal range: IWRAM only extends from 0x03000000 to 0x03007FFF")
            ffi.memmove(
                result,
                ffi.cast("char*", self._core._native.memory.iwram) + offset,
                length,
            )
        elif bank >= 0x8:
            offset = address - 0x08000000
            ffi.memmove(
                result,
                ffi.cast("char*", self._core._native.memory.rom) + offset,
                length,
            )
        else:
            raise RuntimeError(f"Invalid memory address for reading: {hex(address)}")
        return result

    def write_bytes(self, address: int, data: bytes) -> bool:
        """
        Writes to an arbitrary address on the system bus.

        This only allows writing to the EWRAM (memory addresses starting with 0x02) and
        IWRAM (memory addresses starting with 0x03.)

        :param address: The full memory address to write to
        :param data: Data to write
        """
        bank = address >> 0x18
        length = len(data)
        if bank == 0x2:
            offset = address & 0x3FFFF
            if offset + length > 0x3FFFF:
                raise RuntimeError("Illegal range: EWRAM only extends from 0x02000000 to 0x0203FFFF")
            ffi.memmove(ffi.cast("char*", self._core._native.memory.wram) + offset, data, length)
            return True
        elif bank == 0x3:
            offset = address & 0x7FFF
            if offset + length > 0x7FFF:
                raise RuntimeError("Illegal range: IWRAM only extends from 0x03000000 to 0x03007FFF")
            ffi.memmove(
                ffi.cast("char*", self._core._native.memory.iwram) + offset,
                data,
                length,
            )
            return True
        else:
            raise RuntimeError(f"Invalid memory address for writing: {hex(address)}")

    def get_inputs(self) -> int:
        """
        :return: A bitfield with all the buttons that are currently being pressed
        """
        return self._core._core.getKeys(self._core._core)

    def get_held_inputs(self) -> int:
        """Return the inputs currently held by the bot until released."""
        return self._held_inputs

    def get_previous_frame_inputs(self) -> int:
        """Return the complete input mask sent during the preceding frame."""
        return self._previous_frame_inputs

    def get_current_frame_inputs(self) -> int:
        """Return the complete input mask sent during the current frame."""
        return self._current_frame_inputs

    def get_new_inputs(self) -> int:
        """Return inputs that transitioned from released to held this frame."""
        return self._current_frame_inputs & ~self._previous_frame_inputs

    def get_released_inputs(self) -> int:
        """Return inputs that transitioned from held to released this frame."""
        return self._previous_frame_inputs & ~self._current_frame_inputs

    def set_inputs(self, inputs: int):
        """
        :param inputs: A bitfield with all the buttons that should now be pressed
        """
        if inputs:
            self._report_birch_gender_input("set_inputs", inputs, path="set_inputs")
        self._core._core.setKeys(self._core._core, inputs)

    def _trace_input_ownership(self, button, inputs, path):
        """Diagnostic-only input boundary trace; deliberately has no control effect."""
        try:
            import traceback

            controller = getattr(getattr(context, "bot_mode_instance", None), "controller", None)
            phase = getattr(controller, "_execution_phase", None)
            loop = getattr(controller, "_tactical_loop", None)
            producer = (
                "recovery"
                if phase == "RECOVERY"
                else "campaign_tactical" if phase == "CAMPAIGN" and loop is not None else "other/unknown"
            )
            diagnostic_print(
                lambda: (
                    "EMULATOR_INPUT_OWNERSHIP: "
                    f"frame={getattr(context, 'frame', None)!r} "
                    f"emulator_frame={getattr(self, 'frame_count', None)!r} "
                    f"button={button!r} inputs={inputs:#x} path={path!r} "
                    f"producer={producer!r} controller_id={id(controller) if controller else None!r} "
                    f"loop_id={id(loop) if loop else None!r} phase={phase!r}"
                ),
                trace=True,
            )
            if button == "A":
                # Always on and bounded: which code pressed A is the one fact a stalled script (an interaction nothing meant to start)
                # cannot be diagnosed without, and it is gone by the time a stall is noticed. Printed with a captured stall state.
                recent = self.__dict__.setdefault("recent_a_presses", deque(maxlen=_RECENT_A_PRESSES))
                recent.append(
                    (
                        getattr(context, "frame", None),
                        path,
                        _caller_chain(8),
                    )
                )
            if button == "A" and getattr(context, "debug_trace", False):
                callers = _caller_chain(9)
                diagnostic_print(
                    lambda: f"EMULATOR_INPUT_CALLERS: frame={getattr(context, 'frame', None)!r} "
                    f"button='A' path={path!r} callers={callers!r}",
                    trace=True,
                )
        except Exception:
            pass

    def press_button(self, button: str = None, inputs: int = 0):
        """
        :param button: A GBA button to be pressed, if pressed on previous frame it will be released
        :param inputs: Alternate raw input bitfield
        """
        button_inputs = inputs or input_map[button]
        self._trace_input_ownership(button, button_inputs, "press_button")
        self._report_birch_gender_input(button, button_inputs, path="press_button")
        self._pressed_inputs |= (self._prev_pressed_inputs & button_inputs) ^ button_inputs

    def press_button_fresh(self, button: str = None, inputs: int = 0):
        """Queue a button pulse with a neutral frame when necessary.

        Some game actions, notably arrow warps in Emerald, require a new
        JOY_NEW event even when the same direction was applied on the
        immediately preceding frame.
        """
        button_inputs = inputs or input_map[button]
        self._trace_input_ownership(button, button_inputs, "press_button_fresh")
        self._report_fresh_input("press_button_fresh", button, button_inputs)
        if self._prev_pressed_inputs & button_inputs:
            self._fresh_input_pending |= button_inputs
            self._pressed_inputs &= ~button_inputs
            self._report_fresh_input("neutral_frame_scheduled", button, button_inputs)
            return
        self.press_button(button, inputs)
        self._report_fresh_input("pulse_queued_without_neutral", button, button_inputs)

    def press_direction(self, direction: str, *, run: bool = False, fresh: bool = False):
        """Press a movement direction, optionally holding the running-shoes button."""
        inputs = input_map[direction]
        if run:
            inputs |= input_map["B"]
        if fresh:
            self.press_button_fresh(inputs=inputs)
        else:
            self.press_button(inputs=inputs)

    def _report_fresh_input(self, event: str, button: str | None, inputs: int) -> None:
        try:
            from modules.context import context

            if not context.debug or not getattr(context, "debug_trace", False):
                return
            diagnostic_print(
                f"WARP_INPUT: event={event!r} button={button!r}"
                f" inputs={inputs_to_strings(inputs)!r}"
                f" previous={inputs_to_strings(self._prev_pressed_inputs)!r}"
                f" frame={self.get_frame_count()}",
                trace=True,
            )
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return

    def _report_birch_gender_input(self, button: str | None, button_inputs: int, *, path: str = "press_button") -> None:
        """Trace all bot-generated inputs that overlap Birch's gender UI.

        This is intentionally located at the emulator boundary so it also
        observes callers outside the opening mode. It only reads state and is
        disabled unless detailed debug tracing is enabled.
        """
        try:
            from modules.context import context

            if not context.debug or not getattr(context, "debug_trace", False):
                return
            from modules.tasks import get_task, get_tasks

            gender_names = (
                "Task_NewGameBirchSpeech_BoyOrGirl",
                "Task_NewGameBirchSpeech_WaitToShowGenderMenu",
                "Task_NewGameBirchSpeech_ChooseGender",
                "Task_NewGameBirchSpeech_SlideOutOldGenderSprite",
                "Task_NewGameBirchSpeech_SlideInNewGenderSprite",
            )
            active = [name for name in gender_names if name in get_tasks()]
            if not active:
                return
            task_data = {
                name: tuple(get_task(name).data_value(i) for i in range(len(get_task(name).data) // 2))
                for name in active
                if get_task(name) is not None
            }
            mode = getattr(context, "bot_mode_instance", None)
            target = getattr(mode, "_resolved_player_gender", None)
            try:
                from modules.player import get_player

                player_gender = get_player().gender
            except (AttributeError, RuntimeError, ValueError, TypeError, IndexError, KeyError):
                player_gender = None
            pending = (
                getattr(self, "_prev_pressed_inputs", None),
                getattr(self, "_pressed_inputs", None),
                getattr(self, "_held_inputs", None),
            )
            callers = [
                f"{frame.frame.f_globals.get('__name__', '?')}:{frame.function}" for frame in inspect.stack()[2:6]
            ]
            diagnostic_print(
                "[bold yellow]Birch gender input boundary: "
                f"path={path} button={button!r} mask={button_inputs:#x} callers={callers} "
                f"active_tasks={active} target_gender={target} player_gender={player_gender} "
                f"task_data={task_data} input_buffer={self.get_inputs():#x} "
                f"pending_inputs={pending}[/]",
                trace=True,
            )
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError, KeyError):
            # Diagnostics must never affect controller behavior.
            return

    def hold_button(self, button: str = None, inputs: int = 0):
        """
        :param button: A GBA button to be held, will be held until ReleaseInput called
        :param inputs: Alternate raw input bitfield
        """
        button_inputs = inputs or input_map[button]
        self._trace_input_ownership(button, button_inputs, "hold_button")
        self._report_birch_gender_input(button, button_inputs, path="hold_button")
        self._held_inputs |= button_inputs

    def is_button_held(self, button: str = None) -> bool:
        """
        :param button: The GBA button to be queried
        :return: Whether that button is currently being held down
        """
        return bool(input_map[button] & self._held_inputs)

    def release_button(self, button: str = None, inputs: int = 0):
        """
        :param button: A GBA button to be release if held
        :param inputs: Alternate raw input bitfield
        """
        self._held_inputs &= ~inputs if inputs else ~input_map[button]

    def reset_held_buttons(self) -> int:
        """
        Releases all held buttons and returns the bitfield of previously held ones.
        :return: Bitfield of all previously held buttons, can be used with `restore_held_buttons()`
        """
        previously_held_inputs = self._held_inputs
        self._held_inputs = 0
        return previously_held_inputs

    def restore_held_buttons(self, held_buttons: int) -> None:
        self._held_inputs = held_buttons

    def get_current_screen_image(self) -> PIL.Image.Image:
        return self._screen.to_pil()

    def get_screenshot(self) -> PIL.Image.Image:
        current_state = None
        if not self._video_enabled:
            # If video has been disabled, it's not possible to receive the current screen content
            # because mGBA never rendered it at all.
            # So as a workaround, we enable video and then emulate a single frame (this is necessary
            # for mGBA to update the screen.) In order to not mess up emulation and frame timing,
            # we take a save state before and then restore it afterwards.
            # So the screenshot will be 1 frame late, but the emulation will resume from the same
            # state.
            self.set_video_enabled(True)
            current_state = self.get_save_state()
            self._core.run_frame()

        screenshot = self.get_current_screen_image().convert("RGB")

        if current_state is not None:
            self.load_save_state(current_state)
            self.set_video_enabled(False)

        return screenshot

    def take_screenshot(self, suffix: str = "") -> None:
        """
        Saves the currently displayed image as a screenshot inside the profile's `screenshots/`
        directory.
        """
        png_directory = self._profile.path / "screenshots"
        if not png_directory.exists():
            png_directory.mkdir()
        current_timestamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        if suffix != "":
            suffix = f"_{suffix}"
        png_path = png_directory / f"{current_timestamp}_{str(self.get_frame_count())}{suffix}.png"
        with open(png_path, "wb") as file:
            self.get_screenshot().save(file, format="PNG")
            console.print(f"Screenshot saved to: {png_path}")

    def get_last_audio_data(self) -> Queue[bytes]:
        return self._last_audio_data

    def get_sample_rate(self) -> int:
        return self._audio_sample_rate

    @contextmanager
    def peek_frame(self, frames_to_advance: int = 1) -> any:
        """
        Runs the emulation for a number of frames and then runs {callback()}, after which it restores
        the original emulator state.

        This can be used to check the emulator state in a given number of frames without actually
        advancing the emulation.

        :param frames_to_advance: Optional number of frames to advance (defaults to 1)
        """
        original_emulator_state = self.get_save_state()
        for _ in range(frames_to_advance):
            self._core.run_frame()
        try:
            yield
        finally:
            self.load_save_state(original_emulator_state)

    def run_single_frame(self) -> None:
        """
        Runs the emulation for a single frame, and then waits if necessary to hit the target FPS rate.
        """
        try:
            from modules.player import player_avatar_is_controllable

            if not player_avatar_is_controllable():
                for direction in ("Up", "Down", "Left", "Right"):
                    self.release_button(direction)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            pass
        # ``_fresh_input_pending`` requests this frame's release; the pulse
        # saved in ``_fresh_pulse_pending`` must then be applied on the next
        # frame.  Previously that second half was only mentioned in tracing,
        # so a repeated A/direction was silently discarded after its neutral
        # frame.
        fresh_inputs = self._fresh_input_pending
        pulse_inputs = self._fresh_pulse_pending
        applied_inputs = (self._pressed_inputs | self._held_inputs | pulse_inputs) & ~fresh_inputs
        if fresh_inputs:
            self._report_fresh_input("neutral_frame_applied", None, applied_inputs)
        elif self._fresh_pulse_pending:
            self._report_fresh_input("directional_pulse_applied", None, applied_inputs)
        self.set_inputs(applied_inputs)
        self._previous_frame_inputs = self._current_frame_inputs
        self._current_frame_inputs = applied_inputs

        trace = getattr(context, "stutter_trace", None)
        trace_core_start = trace.now() if trace is not None else 0
        begin = time.time_ns()
        profile_begin = now()
        self._core.run_frame()
        if trace is not None:
            trace.duration("emulator_core_run_duration_ms", trace_core_start)
        timing("emulator_frame_advancement", profile_begin)
        count("emulator_frames_advanced")
        self._performance_tracker.time_spent_emulating += time.time_ns() - begin
        if fresh_inputs or self._fresh_pulse_pending:
            self._report_fresh_input("frame_advanced", None, applied_inputs)

        begin = time.time_ns()
        # Track what was actually applied, including a neutral frame.  Using
        # only _pressed_inputs here made a neutral frame leave A marked stale,
        # so the next press_button("A") was incorrectly suppressed.
        self._prev_pressed_inputs = applied_inputs
        self._pressed_inputs = 0
        # A fresh pulse has already been delivered after the neutral frame;
        # do not re-arm it for another emulator frame.
        self._pressed_inputs = 0
        self._fresh_pulse_pending = fresh_inputs
        self._fresh_input_pending = 0

        samples_available = self._gba_audio.available
        audio_data = bytearray(samples_available * 4)
        if self._throttled and self._audio_enabled:
            ffi.memmove(audio_data, self._gba_audio.read(samples_available), len(audio_data))
        else:
            self._gba_audio.clear()

        try:
            self._last_audio_data.put_nowait(audio_data)
        except queue.Full:
            self._last_audio_data.get()
            self._last_audio_data.put_nowait(audio_data)

        trace_callback_start = trace.now() if trace is not None else 0
        self._on_frame_callback()
        if trace is not None:
            trace.duration("emulator_frame_callback_duration_ms", trace_callback_start)

        # Limiting FPS is achieved by using a blocking API for audio playback -- meaning we give it
        # the audio data for one frame and the `write()` call will only return once it processed the
        # data, effectively halting the bot until it's time for a new frame.
        #
        # Using speeds other than 1× is achieved by changing the GBA's sample rate. If the GBA only
        # produces half the amount of samples per frame, then the audio system will play them in half
        # the time of a frame, effectively giving us a 2× speed.
        #
        # This all depends on audio actually _working_, though. So in case audio could, for whatever
        # reason, not be initialised, we fall back to a sleep-based throttling mechanism. This is less
        # reliable, though, as the OS does not guarantee `sleep()` to return after the specified amount
        # of time. It just will sleep for _at least_ that time.
        trace_throttle_start = trace.now() if trace is not None else 0
        pacing_started = time.perf_counter()
        if self._throttled:
            if self._audio_stream:
                try:
                    self._audio_stream.write(audio_data)
                except sounddevice.PortAudioError as error:
                    console.print(f"[bold red]Error while playing audio:[/] [red]{str(error)}[/]")
                    self._reset_audio()
            else:
                target_frame_duration = (1 / 60) / self._speed_factor
                time_since_last_frame = self._performance_tracker.time_since_last_frame() / 1_000_000_000
                if time_since_last_frame < target_frame_duration:
                    time.sleep(target_frame_duration - time_since_last_frame)
        elif self._wait_pacing_active():
            # Unthrottled, but the bot is waiting on a worker: show the wait at real-time speed (see ``set_wait_pacing``). A running deadline,
            # not "sleep the remainder of this frame", keeps the average at 60 frames per second despite coarse sleeps.
            pace_now = time.monotonic()
            if self._pace_deadline is None or self._pace_deadline < pace_now - 0.1:
                self._pace_deadline = pace_now
            self._pace_deadline += WAIT_PACING_FRAME_SECONDS
            if self._pace_deadline > pace_now:
                time.sleep(self._pace_deadline - pace_now)

        # How long this frame deliberately waited for the clock (audio-blocked throttling or the wait-pacing sleep), for the frame-time log.
        self.last_pacing_seconds = time.perf_counter() - pacing_started
        if trace is not None:
            trace.duration("emulator_throttle_duration_ms", trace_throttle_start)

        self._performance_tracker.time_spent_total -= time.time_ns() - begin
        self._performance_tracker.track_frame()

    def get_task_look_ahead(self, task: str, limit: int = 1000) -> tuple[int, int] | None:
        """
        Uses peek_frame to run the emulation ahead to get a range of when certain tasks become active, then inactive

        :param task: name of the task to check when active
        :param limit: stop searching frames after limit emulated when looking ahead
        :return: tuple of frame range while task active
        """
        task_started = None
        with self.peek_frame(0):
            for i in range(limit):
                if not task_started and task_is_active(task):
                    task_started = i
                if task_started and task_is_active(task):
                    while task_is_active(task) and i < limit:
                        i += 1
                        self._core.run_frame()
                    return task_started, i
                self._core.run_frame()
        return None
