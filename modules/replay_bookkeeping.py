"""Save and restore the campaign's in-memory bookkeeping beside a diagnostic state, so a stalled state can be replayed as the run that stalled.

A save state and the Nuzlocke sidecar describe the world and the campaign's history. They do not hold what the controller had decided and
remembered since: objectives set aside until progress (``campaign_blocked_objectives``), trainers declined or found unreachable, per-trainer route
failures, remembered staging tiles and sticky engagements, and the controller's own phase. Validation rounds 8, 9 and 11 stalled on Route 116 and the
first replay of the round-11 capture started a different objective (an HP Up pickup the live run had set aside), engaged trainers the live run had
declined, and did not stall. This file is the companion (``<state>.campaign_bookkeeping.json``): written with every diagnostic state, restored when
``POKEBOT_REPLAY_BOOKKEEPING`` names it, and checked against the replay's start (objective and sidecar) so a replay that does not match the capture
stops instead of being mistaken for one.

Nothing here changes a decision of a normal run: with no environment variable set the module only writes the companion.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ENVIRONMENT_VARIABLE = "POKEBOT_REPLAY_BOOKKEEPING"
SCHEMA = 1
COMPANION_SUFFIX = ".campaign_bookkeeping.json"

_controller = None
_applied = False
_verified = False


class RestoredProgressSignature:
    """A blocked objective's progress signature cannot be saved (it is the live controller's); a restored block holds until the replay itself makes progress.

    Equal to anything until ``release`` is called, which the controller does not know about: the block therefore holds for the whole replay, which is
    the stalled run's situation (nothing completed since the block).
    """

    def __eq__(self, other) -> bool:
        return True

    def __hash__(self) -> int:
        return 0

    def __repr__(self) -> str:
        return "RestoredProgressSignature()"


def register_controller(controller) -> None:
    global _controller
    _controller = controller


def sha256_of(path) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _literal(text):
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return None


def _stores():
    from modules.nuzlocke import campaign_controller as cc
    from modules.nuzlocke import resource_runtime as rr

    return cc, rr


def snapshot(controller=None, *, sidecar=None) -> dict:
    """The bookkeeping as plain JSON data. Never raises: an unreadable store is recorded as absent."""

    from modules.context import context

    controller = controller if controller is not None else _controller
    data: dict = {
        "schema": SCHEMA,
        "frame": getattr(context, "frame", None),
        "sidecar_sha256": sha256_of(sidecar) if sidecar else None,
    }
    try:
        data["objective_id"] = getattr(controller, "current_objective_id", None)
        data["controller"] = {
            "status": getattr(getattr(controller, "status", None), "value", None),
            "execution_phase": getattr(controller, "_execution_phase", None),
            "transition_reason": getattr(controller, "transition_reason", None),
            "refresh_required": getattr(controller, "_refresh_required", None),
            "refresh_required_reason": getattr(controller, "_refresh_required_reason", None),
        }
        data["staging_memory"] = {
            str(key): repr(value)
            for key, value in dict(getattr(controller, "_trainer_staging_memory", {}) or {}).items()
        }
    except Exception:  # a diagnostic aid never stops a run
        pass
    try:
        data["blocked_objectives"] = sorted(getattr(context, "campaign_blocked_objectives", None) or {})
        data["blocked_reasons"] = dict(getattr(context, "campaign_blocked_reasons", None) or {})
    except Exception:
        pass
    try:
        cc, rr = _stores()
        data["declined_trainers"] = {str(key): repr(value) for key, value in cc._declined_trainer_engagements.items()}
        data["unreachable_trainers"] = {
            str(key): repr(value) for key, value in cc._unreachable_trainer_engagements.items()
        }
        data["engagement_route_failures"] = {
            str(key): repr(value) for key, value in rr._engagement_route_failures.items()
        }
    except Exception:
        pass
    try:
        from modules.modes import campaign as campaign_mode

        now = time.monotonic()
        data["sticky_engagements"] = {
            str(trainer): [objective, max(0.0, now - since)]
            for trainer, (objective, since) in campaign_mode._sticky_engagements.items()
        }
    except Exception:
        pass
    try:
        # Diagnosis only (not restored): the session's non-default fields. Round 13a stalled with every store above empty, so the state that
        # kept the live controller failing lives somewhere this file did not look.
        data["campaign_session"] = context.campaign.snapshot()
    except Exception:
        pass
    try:
        # The whole set, restorable (the session view above cuts each value at 120 characters): a trainer recorded as defeated that the ROM
        # still has undefeated ends every loop mounted for it at once (round 13c, Route 116, trainer 28).
        data["defeated_trainer_ids"] = sorted(
            repr(key) for key in (getattr(context, "campaign_defeated_trainer_ids", None) or ())
        )
    except Exception:
        pass
    try:
        # The restock deferral decides which objective runs first on a map; without it a replay starts a different objective than the capture
        # did (round 20: capture on prepare_misty, replay started restock_pokeballs).
        data["restock_deferral"] = repr(getattr(context, "campaign_restock_deferral", None))
        data["restock_deferred"] = repr(getattr(context, "campaign_restock_deferred", None))
    except Exception:
        pass
    try:
        # An accepted preparation is what lets the planner move on to the boss; without it a replay re-mounts the preparation the capture had
        # finished (round 25: capture on defeat_misty, replay started prepare_misty).
        data["preparation_accepted"] = repr(dict(getattr(context, "campaign_preparation_accepted", None) or {}))
    except Exception:
        pass
    try:
        from modules.map import get_map_data_for_current_position

        here = get_map_data_for_current_position()
        data["position"] = None if here is None else repr((here.map_group_and_number, here.local_position))
    except Exception:
        data["position"] = None
    return data


def write_companion(state_path, sidecar_path=None) -> Path | None:
    """Write ``<state_path>.campaign_bookkeeping.json``; ``sidecar_path`` is the Nuzlocke companion written for the same state. Never raises."""

    try:
        destination = Path(str(state_path) + COMPANION_SUFFIX)
        destination.write_text(json.dumps(snapshot(sidecar=sidecar_path), indent=1, sort_keys=True, default=repr))
        return destination
    except Exception:
        return None


def _current_map():
    """The map the emulator is on now, as ``(group, number)``; ``None`` when it cannot be read."""

    try:
        from modules.player import get_player_avatar

        return tuple(get_player_avatar().map_group_and_number)
    except Exception:
        return None


def _rekeyed(value, current_map):
    """A restock deferral, moved onto ``current_map``.

    A deferral is keyed to the map it was made on, and the first map change clears it. A capture can be taken a map later, mid-recovery: round 23
    deferred ``restock_recovery_items`` in Viridian Forest, walked to Route 2 on a Center trip still running as ``prepare_brock``, and was captured
    there. The replay re-chooses its objective, saw the deferral on another map, cleared it and started ``restock_recovery_items``, which the
    capture never ran. The capture's objective is the fact; the deferral is restored on the map the replay starts on.
    """

    if current_map is None:
        return value
    if isinstance(value, dict):
        return {objective: current_map for objective in value}
    if isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str):
        return (value[0], current_map)
    return value


def apply(data: dict, controller=None) -> None:
    """Restore the stores from ``data`` (a loaded companion)."""

    from modules.context import context

    controller = controller if controller is not None else _controller
    blocked = {objective: RestoredProgressSignature() for objective in data.get("blocked_objectives", ())}
    if blocked:
        context.campaign_blocked_objectives = {
            **(getattr(context, "campaign_blocked_objectives", None) or {}),
            **blocked,
        }
        context.campaign_blocked_reasons = {
            **(getattr(context, "campaign_blocked_reasons", None) or {}),
            **dict(data.get("blocked_reasons", {})),
        }
    cc, rr = _stores()
    for trainer, value in dict(data.get("declined_trainers", {})).items():
        parsed = _literal(value)
        if parsed is not None:
            cc._declined_trainer_engagements[trainer] = parsed
    for trainer, value in dict(data.get("unreachable_trainers", {})).items():
        parsed = _literal(value)
        if parsed is not None:
            cc._unreachable_trainer_engagements[trainer] = parsed
    for trainer, value in dict(data.get("engagement_route_failures", {})).items():
        parsed = _literal(value)
        if parsed is not None:
            rr._engagement_route_failures[trainer] = parsed
    for trainer, value in dict(data.get("staging_memory", {})).items():
        parsed = _literal(value)
        if parsed is not None and controller is not None:
            controller._trainer_staging_memory[trainer] = parsed
    restored_defeated = [_literal(text) for text in data.get("defeated_trainer_ids", ())]
    restored_defeated = [key for key in restored_defeated if key is not None]
    if restored_defeated:
        defeated = getattr(context, "campaign_defeated_trainer_ids", None)
        if not isinstance(defeated, set):
            defeated = set(defeated or ())
            context.campaign_defeated_trainer_ids = defeated
        defeated.update(restored_defeated)
        # The campaign clears the set when the runtime's session id differs from the one it was recorded under, and a replay is always a new
        # session: adopt the replay's own id, or the restored set is wiped at the first readiness input.
        session_id = getattr(getattr(context, "nuzlocke_runtime", None), "session_id", None)
        if session_id is not None:
            context.campaign_defeated_trainer_session_id = session_id
    session_objective = dict(dict(data.get("campaign_session") or {}).get("objective") or {})
    current_map = _current_map()
    for name in ("restock_deferral", "restock_deferred"):
        parsed = _literal(data.get(name) if name in data else session_objective.get(name))
        if parsed is not None:
            setattr(context, f"campaign_{name}", _rekeyed(parsed, current_map))
    accepted = _literal(data.get("preparation_accepted"))
    if isinstance(accepted, dict) and accepted:
        store = getattr(context, "campaign_preparation_accepted", None)
        if not isinstance(store, dict):
            store = {}
            context.campaign_preparation_accepted = store
        store.update(accepted)
    from modules.modes import campaign as campaign_mode

    now = time.monotonic()
    for trainer, (objective, age) in dict(data.get("sticky_engagements", {})).items():
        campaign_mode._sticky_engagements[trainer] = (objective, now - float(age))


def mismatches(data: dict, *, objective_id, sidecar_path) -> list[str]:
    """What the replay's start differs in from the capture (empty when it matches)."""

    differences = []
    recorded_objective = data.get("objective_id")
    if objective_id is not None and recorded_objective is not None and objective_id != recorded_objective:
        differences.append(f"objective: capture {recorded_objective!r}, replay {objective_id!r}")
    recorded_sidecar = data.get("sidecar_sha256")
    if recorded_sidecar is not None and sha256_of(sidecar_path) != recorded_sidecar:
        differences.append("sidecar: the profile's nuzlocke_events.json is not the one captured with the state")
    return differences


def on_step(controller, *, sidecar_path=None) -> None:
    """Called each campaign step: register the controller, restore the companion once, and check the replay's start once an objective is chosen.

    A mismatch prints ``REPLAY_MISMATCH`` and exits with status 3: a replay that does not start where the capture did proves nothing.
    """

    global _applied, _verified
    register_controller(controller)
    path = os.environ.get(ENVIRONMENT_VARIABLE)
    if not path or _verified:
        return
    if sidecar_path is None:
        from modules.context import context

        profile_path = getattr(getattr(context, "profile", None), "path", None)
        sidecar_path = None if profile_path is None else Path(profile_path) / "nuzlocke_events.json"
    data = json.loads(Path(path).read_text())
    if not _applied:
        apply(data, controller)
        _applied = True
        print(f"REPLAY_BOOKKEEPING_APPLIED: {path}", flush=True)
        differences = [
            item
            for item in mismatches(data, objective_id=None, sidecar_path=sidecar_path)
            if item.startswith("sidecar")
        ]
        if differences:  # the sidecar can be checked before any objective is chosen
            print("REPLAY_MISMATCH: " + "; ".join(differences), flush=True)
            os._exit(3)
    objective_id = getattr(controller, "current_objective_id", None)
    if objective_id is None:
        return
    _verified = True
    differences = mismatches(data, objective_id=objective_id, sidecar_path=sidecar_path)
    if differences:
        print("REPLAY_MISMATCH: " + "; ".join(differences), flush=True)
        sys.stdout.flush()
        os._exit(3)
    print(f"REPLAY_MATCH: objective={objective_id!r}", flush=True)


def reset() -> None:
    """Forget what was applied and verified (a test)."""

    global _controller, _applied, _verified
    _controller = None
    _applied = False
    _verified = False
