"""Why a wild battle was run from, as a short code the chronicle can count.

Every flee used to be logged as ``safety`` (supervised run 181116: 60 flees, one word), which hid that 53 of them were fights the party would have won
with no risk, run from because the lead had nothing to gain. The code distinguishes what the search saw:

* ``no_balls``: a capture target and nothing to catch it with;
* ``transit``: the bot is travelling, not training, so no fight was wanted;
* ``avoid``: the objective asked to stay out of fights;
* ``unsafe_matchup``: no attack line was safe, so leaving was right;
* ``no_exp_value``: a safe fight existed, but the member that would fight is at its planned target, so it earns nothing;
* ``low_value``: a safe fight existed and the search ranked running higher (HP and items kept);
* ``safety``: the search gave no root detail to tell.

Pure; ``battle_planner`` passes in what it already holds.
"""

from __future__ import annotations

_FIGHT_MAX_LOSS = 0.05
_FIGHT_MAX_FAINT = 0.05


def _is_safe_fight(root) -> bool:
    category = getattr(getattr(root, "category", None), "value", getattr(root, "category", None))
    return (
        getattr(root, "action_kind", None) == "move"
        and category == "terminal_complete"
        and float(getattr(root, "loss_probability", 1.0) or 0.0) <= _FIGHT_MAX_LOSS
        and float(getattr(root, "active_faint_probability", 1.0) or 0.0) <= _FIGHT_MAX_FAINT
        and float(getattr(root, "win_probability", 0.0) or 0.0) > 0.0
    )


def classify_flee(*, objective, no_balls: bool = False, active_blocked: bool = False, roots=()) -> str:
    """The code for a run chosen by the search. ``roots`` are the search's root evaluations."""

    if no_balls:
        return "no_balls"
    objective = str(objective or "")
    if objective in ("transit", "avoid"):
        return objective
    roots = tuple(roots or ())
    if not roots:
        return "safety"
    if not any(_is_safe_fight(root) for root in roots):
        return "unsafe_matchup"
    if objective == "training" and active_blocked:
        return "no_exp_value"
    return "low_value"


__all__ = ["classify_flee"]
