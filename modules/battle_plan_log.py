"""What the bot intends in the current battle: the plan for each opposing Pokémon, when it changed, and the numbers it was expected to cost.

The planner builds a ``battle_rollout.PlanSummary`` each turn (in a worker process). The campaign strategy publishes it here in the main process;
the GUI reads ``current()`` and the chronicle drains ``take_pending()`` to record the intent as it forms and ``finish()`` to compare it with how the
fight went. A trainer sends out several Pokémon and each one is planned for on its own: a new opposing Pokémon starts a new plan record, and only a
change of plan against the *same* foe counts as a revision. Pure bookkeeping: nothing here reads the emulator or changes a decision.
"""

from __future__ import annotations

_current = None  # the latest PlanSummary
_frame: int | None = None
_record: dict | None = None  # the plan record of the foe now on the field
_done: list[dict] = []  # records of foes already finished
_pending: list[dict] = []
_flee: dict | None = None  # why the player's latest Run was chosen (the planner's reason and its rationale)


def note_flee(reason: str | None, rationale: str | None, frame: int | None = None) -> None:
    """Record why the planner chose to run this turn; the chronicle reads it if the battle ends with the player fleeing."""

    global _flee
    _flee = {"reason": reason or "unspecified", "rationale": (rationale or "")[:400], "frame": frame}


def take_flee() -> dict | None:
    """The reason for the player's flight (and forget it); ``None`` when no flee decision was recorded."""

    global _flee
    note, _flee = _flee, None
    return note


def clear() -> None:
    global _current, _frame, _record, _flee
    _flee = None
    _current = None
    _frame = None
    _record = None
    _done.clear()
    _pending.clear()


def _brief(summary) -> dict:
    return {
        "foe": summary.foe,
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


def _close_record() -> None:
    global _record
    if _record is not None:
        _done.append(_record)
        _record = None


def publish(summary, *, frame: int | None = None) -> None:
    """Record this turn's plan. The first plan against a foe is its intent; a later plan against the same foe is recorded only when it differs."""

    global _current, _frame, _record
    if summary is None:
        return
    previous = _current
    _current = summary
    _frame = frame
    if _record is None or _record["foe"] != summary.foe:
        _close_record()
        _record = {
            "foe": summary.foe,
            "intent": summary.intent,
            "plan": summary.label,
            "expected_faints": round(summary.expected_faints, 2),
            "expected_turns": round(summary.turns),
            "likely_loss": summary.sacrifice,
            "final_plan": summary.label,
            "revisions": 0,
            "turns_planned": 1,
        }
        _pending.append({"kind": "battle_plan", "frame": frame, **_brief(summary)})
        return
    _record["turns_planned"] += 1
    _record["final_plan"] = summary.label
    if previous is not None and previous.label != summary.label:
        _record["revisions"] += 1
        _pending.append({"kind": "battle_plan_revised", "frame": frame, "was": previous.label, **_brief(summary)})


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
    """The battle's plan record for its closing chronicle entry (and forget it): per opposing Pokémon what was intended first, what it ended as, and how often it changed."""

    _close_record()
    if not _done:
        return None
    foes = list(_done)
    record = {
        "foes": foes,
        "expected_faints": round(sum(item["expected_faints"] for item in foes), 2),
        "revisions": sum(item["revisions"] for item in foes),
        "likely_losses": [item["likely_loss"] for item in foes if item["likely_loss"]],
    }
    clear()
    return record
