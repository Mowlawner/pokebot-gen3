"""What the bot intends in the current battle: the plan, when it changed, and the numbers it was expected to cost.

The planner builds a ``battle_rollout.PlanSummary`` each turn (in a worker process). The campaign strategy publishes it here in the main process;
the GUI reads ``current()`` and the chronicle drains ``take_pending()`` to record the intent as it forms and ``finish()`` to compare it with how the
fight went. Pure bookkeeping: nothing here reads the emulator or changes a decision.
"""

from __future__ import annotations

_current = None  # the latest PlanSummary
_initial = None  # the first plan of this battle
_revisions: list[dict] = []
_pending: list[dict] = []
_turns = 0
_frame: int | None = None


def clear() -> None:
    global _current, _initial, _turns, _frame
    _current = None
    _initial = None
    _turns = 0
    _frame = None
    _revisions.clear()
    _pending.clear()


def _brief(summary) -> dict:
    return {
        "plan": summary.label,
        "intent": summary.intent,
        "expected_faints": round(summary.expected_faints, 2),
        "expected_turns": round(summary.turns),
        "expected_potions": round(summary.potions, 1),
        "chance_of_no_faint": round(summary.clean_chance, 2),
        "likely_loss": summary.sacrifice,
        "faint_chances": {name: round(chance, 2) for name, chance in summary.faint_chances[:4]},
        "staying_in_would_cost": {"plan": summary.stay_in_label, "expected_faints": round(summary.stay_in_faints, 2)},
        "assumptions": summary.assumptions,
    }


def publish(summary, *, frame: int | None = None) -> None:
    """Record this turn's plan. The first plan of a battle is its intent; a later plan is recorded only when it differs from the one before."""

    global _current, _initial, _turns, _frame
    if summary is None:
        return
    _turns += 1
    _frame = frame
    previous = _current
    _current = summary
    if _initial is None:
        _initial = summary
        _pending.append({"kind": "battle_plan", "frame": frame, **_brief(summary)})
    elif previous is not None and previous.label != summary.label:
        entry = {"kind": "battle_plan_revised", "frame": frame, "was": previous.label, **_brief(summary)}
        _revisions.append(entry)
        _pending.append(entry)


def current(now_frame: int | None = None, max_age_frames: int = 3600):
    """The latest plan; with ``now_frame`` it is hidden once it is older than ``max_age_frames`` (a plan from an earlier fight must not label a new one)."""

    if _current is None:
        return None
    if now_frame is not None and _frame is not None and now_frame - _frame > max_age_frames:
        return None
    return _current


def take_pending() -> list[dict]:
    """Entries not yet recorded, oldest first; each is returned once."""

    entries = list(_pending)
    _pending.clear()
    return entries


def finish() -> dict | None:
    """The battle's plan record for its closing chronicle entry (and forget it): what was intended first, what it ended as, and how often it changed."""

    if _initial is None:
        return None
    record = {
        "intent": _initial.intent,
        "plan": _initial.label,
        "expected_faints": round(_initial.expected_faints, 2),
        "expected_turns": round(_initial.turns),
        "likely_loss": _initial.sacrifice,
        "final_plan": _current.label if _current is not None else _initial.label,
        "revisions": len(_revisions),
        "planned_turns_seen": _turns,
    }
    clear()
    return record
