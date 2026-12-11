"""Save the emulator state the first time the campaign selects a named objective, for a diagnostic profile to resume from.

A run that fails at Roxanne's door has spent an hour of preparation getting there (live runs 53 and 54). ``POKEBOT_CAPTURE_STATE_AT`` (a comma-separated list
of objective ids, set by ``tools/supervised_run.py --capture-state-at``) makes the bot call ``LibmgbaEmulator.create_save_state`` once per objective, at the
controller boundary where it first becomes current. The state and the Nuzlocke events are committed together, so the profile copy that holds them describes one
campaign boundary. Copy that profile to a new name and a later run resumes from that moment in seconds. It only ever writes to the profile the process was
started on, and a failure here never reaches the run.

What it does not capture: the campaign's in-memory session (defeated-trainer ids, preparation acceptance). A resumed run rebuilds those from the ROM's flags.
"""

from __future__ import annotations

import os

ENVIRONMENT_VARIABLE = "POKEBOT_CAPTURE_STATE_AT"

_captured: set[str] = set()
_parsed: tuple[str, frozenset[str]] = ("", frozenset())


def wanted_objectives() -> frozenset[str]:
    """The objective ids to capture at, from the environment (parsed once per distinct value)."""

    global _parsed
    raw = os.environ.get(ENVIRONMENT_VARIABLE, "")
    if raw != _parsed[0]:
        _parsed = (raw, frozenset(part.strip() for part in raw.split(",") if part.strip()))
    return _parsed[1]


def capture_state_for(objective_id) -> bool:
    """Save a state if ``objective_id`` is wanted and not captured yet. Returns whether it saved. Never raises."""

    if not isinstance(objective_id, str) or objective_id in _captured:
        return False
    if objective_id not in wanted_objectives():
        return False
    _captured.add(objective_id)  # once, even if the save fails: a retry every step would only repeat the failure
    try:
        from modules.console import print_always
        from modules.context import context

        context.emulator.create_save_state(suffix=f"at_{objective_id}")
        print_always(
            lambda: f"CAMPAIGN_STATE_CAPTURED: objective={objective_id!r} frame={getattr(context, 'frame', None)!r}"
        )
        return True
    except Exception:
        try:
            from modules.console import print_always

            print_always(lambda: f"CAMPAIGN_STATE_CAPTURE_FAILED: objective={objective_id!r}")
        except Exception:
            pass
        return False


STALL_ENVIRONMENT_VARIABLE = "POKEBOT_CAPTURE_STALL"
_MAX_STALL_CAPTURES = 2
_stall_captures = 0
# The no-progress guard's own captures (``objective_oscillation``) are a diagnostic of planning noise, not a stall. They have their own budget so
# they cannot use up the one meant for a real stall (validation run 000912 stalled for good with two guard captures already on disk and nothing
# saved of the stall itself).
_GUARD_CAPTURE_REASONS = frozenset({"objective_oscillation"})
_guard_captures = 0


def capture_stall_state(reason: str) -> bool:
    """Save the state at a reported stall so it can be replayed offline (``tools/replay_state.py``). Never raises.

    On by default (``POKEBOT_CAPTURE_STALL=0`` turns it off); at most ``_MAX_STALL_CAPTURES`` per process, so a long stall is saved once
    or twice, not on every repeat of its report. Every stall so far took several sessions to diagnose because the failing state
    existed only for the minutes the run was alive; with the state on disk the planners can be re-run against it from a prompt.
    """

    global _stall_captures, _guard_captures
    if os.environ.get(STALL_ENVIRONMENT_VARIABLE, "1") == "0":
        return False
    if reason in _GUARD_CAPTURE_REASONS:
        if _guard_captures >= _MAX_STALL_CAPTURES:
            return False
        _guard_captures += 1
    else:
        if _stall_captures >= _MAX_STALL_CAPTURES:
            return False
        _stall_captures += 1
    try:
        from modules.console import print_always
        from modules.context import context

        slug = "".join(ch if ch.isalnum() else "_" for ch in str(reason))[:40] or "stall"
        context.emulator.create_save_state(suffix=f"at_stall_{slug}")
        print_always(
            lambda: f"CAMPAIGN_STALL_STATE_CAPTURED: reason={reason!r} frame={getattr(context, 'frame', None)!r}"
        )
        recent = getattr(context.emulator, "recent_a_presses", ())
        for frame, path, callers in recent:
            print_always(
                lambda frame=frame, path=path, callers=callers: f"RECENT_A_PRESS: frame={frame!r} path={path!r} callers={callers!r}"
            )
        return True
    except Exception:
        return False


BATTLE_ENVIRONMENT_VARIABLE = "POKEBOT_CAPTURE_BATTLES"
_battle_captures = 0


def capture_battle_state(kind: str) -> bool:
    """Save the state at the first action menu of a battle, for the first ``POKEBOT_CAPTURE_BATTLES`` battles of the process (off when unset). Never raises.

    Stall captures only exist for failures. A battle state from a game still being ported (Ruby) lets the faint, replacement and item-target paths be
    forced offline, with no RNG manipulation: load the state, edit HP, replay the handler.
    """

    global _battle_captures
    try:
        limit = int(os.environ.get(BATTLE_ENVIRONMENT_VARIABLE, "0") or 0)
    except ValueError:
        return False
    if _battle_captures >= limit:
        return False
    _battle_captures += 1
    try:
        from modules.console import print_always
        from modules.context import context

        slug = "".join(ch if ch.isalnum() else "_" for ch in str(kind))[:20] or "battle"
        context.emulator.create_save_state(suffix=f"at_battle_{_battle_captures}_{slug}")
        print_always(
            lambda: f"CAMPAIGN_BATTLE_STATE_CAPTURED: kind={kind!r} number={_battle_captures} frame={getattr(context, 'frame', None)!r}"
        )
        return True
    except Exception:
        return False


BOSS_PLAN_ENVIRONMENT_VARIABLE = "POKEBOT_CAPTURE_BOSS_PLAN"
_MAX_BOSS_PLAN_CAPTURES = 6
_boss_plan_captures = 0
_boss_plan_signatures: dict[str, str] = {}


def capture_boss_plan_state(objective_id, signature: str) -> bool:
    """Save the state at a boss-plan decision, so a plan test can start from the real party instead of a synthetic one. Never raises.

    On by default (``POKEBOT_CAPTURE_BOSS_PLAN=0`` turns it off). A plan is logged on every refresh, so this saves only when the plan's text
    (``signature``) differs from the last one saved for that objective, and at most ``_MAX_BOSS_PLAN_CAPTURES`` per process. The suffix names the
    objective and the capture number; the saved state holds the party, bag and map the decision was made on.
    """

    global _boss_plan_captures
    if os.environ.get(BOSS_PLAN_ENVIRONMENT_VARIABLE, "1") == "0" or _boss_plan_captures >= _MAX_BOSS_PLAN_CAPTURES:
        return False
    key = str(objective_id)
    if _boss_plan_signatures.get(key) == signature:
        return False
    _boss_plan_signatures[key] = signature
    _boss_plan_captures += 1
    try:
        from modules.console import print_always
        from modules.context import context

        slug = "".join(ch if ch.isalnum() else "_" for ch in key)[:30] or "boss"
        context.emulator.create_save_state(suffix=f"at_boss_plan_{slug}_{_boss_plan_captures}")
        print_always(
            lambda: f"CAMPAIGN_BOSS_PLAN_STATE_CAPTURED: objective={key!r} number={_boss_plan_captures} frame={getattr(context, 'frame', None)!r}"
        )
        return True
    except Exception:
        return False


REQUEST_ENVIRONMENT_VARIABLE = "POKEBOT_CAPTURE_REQUESTS"
REQUEST_FILE_NAME = "capture_state.request"
_REQUEST_POLL_FRAMES = 60
_requested = False
_poll_frames = 0
_handler_installed = False


def request_capture() -> None:
    """Ask for a state at the next frame boundary (the signal handler's whole job: it must not touch the emulator itself)."""

    global _requested
    _requested = True


def install_request_handler() -> bool:
    """Make SIGUSR1 request a state, and keep running. On by default, also under ``--no-save-state`` (``POKEBOT_CAPTURE_REQUESTS=0`` turns it off).

    A second way needs no signal: create an empty ``capture_state.request`` file in the profile directory; the run polls for it about once a second
    of emulated time and deletes it. Never raises (a platform without SIGUSR1 keeps the file way).
    """

    global _handler_installed
    if _handler_installed or os.environ.get(REQUEST_ENVIRONMENT_VARIABLE, "1") == "0":
        return False
    try:
        import signal

        signal.signal(signal.SIGUSR1, lambda signum, frame: request_capture())
        _handler_installed = True
        return True
    except (AttributeError, ValueError, OSError):
        return False


def poll_capture_request() -> bool:
    """Called once per frame before the emulator advances: save a diagnostic state if one was requested. Never raises; returns whether it saved."""

    global _requested, _poll_frames
    if os.environ.get(REQUEST_ENVIRONMENT_VARIABLE, "1") == "0":
        return False
    _poll_frames += 1
    try:
        if not _requested and _poll_frames % _REQUEST_POLL_FRAMES:
            return False
        from modules.context import context

        profile = getattr(context, "profile", None)
        flag = None if profile is None else profile.path / REQUEST_FILE_NAME
        if flag is not None and flag.exists():
            flag.unlink()
            _requested = True
        if not _requested:
            return False
        _requested = False
        from modules.console import print_always

        context.emulator.create_save_state(suffix="requested", diagnostic=True)
        print_always(lambda: f"CAMPAIGN_REQUESTED_STATE_CAPTURED: frame={getattr(context, 'frame', None)!r}")
        return True
    except Exception:
        _requested = False
        return False


def reset() -> None:
    """Forget what was captured (a test)."""

    global _stall_captures, _guard_captures, _battle_captures, _boss_plan_captures, _requested, _poll_frames
    _requested = False
    _poll_frames = 0
    _boss_plan_captures = 0
    _boss_plan_signatures.clear()
    _captured.clear()
    _stall_captures = 0
    _guard_captures = 0
    _battle_captures = 0
