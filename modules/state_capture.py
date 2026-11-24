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
        print_always(lambda: f"CAMPAIGN_STATE_CAPTURED: objective={objective_id!r} frame={getattr(context, 'frame', None)!r}")
        return True
    except Exception:
        try:
            from modules.console import print_always

            print_always(lambda: f"CAMPAIGN_STATE_CAPTURE_FAILED: objective={objective_id!r}")
        except Exception:
            pass
        return False


def reset() -> None:
    """Forget what was captured (a test)."""

    _captured.clear()
