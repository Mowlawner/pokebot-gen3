"""What to do when the campaign stalls again at the same place.

A soft reset (drop the mounted capability and the remembered failures, re-select) repairs a stall whose cause was the controller's memory. It cannot repair
a logic deadlock, where the planner returns the same no-action decision however often it is asked: run ``e1`` soft-reset eight times in 340,000 frames while
a sign's message sat unanswered. So the same stall, identified by where the player stands, the game state and the objective, gets ``MAX_SOFT_RESETS``
soft resets and then a ``CAMPAIGN_NO_VALID_ACTION`` alert with the rule trace and a stop, instead of another reset.
"""

from __future__ import annotations

MAX_SOFT_RESETS = 2


def stall_signature(sample) -> tuple | None:
    """Where the stall is: ``(location, game state name, objective)`` from a progress sample ``(location, exp, state, objective)``; the experience counter is left out
    because it drifts while nothing useful happens."""

    if sample is None or len(sample) < 4:
        return None
    location, _exp, state, objective = sample[:4]
    return (location, str(getattr(state, "name", state)), objective)


def next_stall_action(
    previous_signature, streak: int, signature, max_soft_resets: int = MAX_SOFT_RESETS
) -> tuple[str, int]:
    """``("soft_reset" | "no_valid_action", new streak)`` for a stall with ``signature`` that follows ``streak`` soft resets of ``previous_signature``."""

    if signature is None or signature != previous_signature:
        return "soft_reset", 1
    if streak >= max_soft_resets:
        return "no_valid_action", streak
    return "soft_reset", streak + 1
