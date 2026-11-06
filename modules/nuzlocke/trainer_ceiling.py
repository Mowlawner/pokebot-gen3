"""The level the next unfinished mandatory trainer asks of the party.

Preparation for a mandatory trainer only starts once that trainer's objective
is mounted. Experience earned before then (captures, transit fights) is still
experience, so lead selection should already favor members below the level the
next mandatory trainer will need. This module names that level from the
ROM-resolved roster of the first uncleared checkpoint in campaign order.

It is a soft hint. It never blocks a battle, never limits the level cap, and an
unknown roster yields ``None`` rather than skipping ahead to a later trainer.
"""

from __future__ import annotations

from typing import Callable, Iterable

from modules.nuzlocke.campaign_state import FactStatus

_resolved_levels: dict[str, int | None] = {}


def clear_trainer_ceiling_cache() -> None:
    _resolved_levels.clear()


def _is_cleared(campaign_facts, checkpoint) -> bool:
    fact_name = getattr(checkpoint, "clearance_fact", None)
    if campaign_facts is None or not isinstance(fact_name, str):
        return False
    fact = getattr(campaign_facts, fact_name, None)
    return fact is not None and fact.status is FactStatus.KNOWN and fact.value is True


def _roster_max_level(checkpoint, resolver: Callable | None) -> int | None:
    key = str(getattr(checkpoint, "checkpoint_id", None))
    if key in _resolved_levels:
        return _resolved_levels[key]
    party = tuple(getattr(checkpoint, "party", ()) or ())
    if not party and resolver is not None:
        try:
            resolved = resolver(checkpoint)
            party = tuple(getattr(resolved, "party", ()) or ())
        except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            party = ()
    levels = [int(member.level) for member in party if getattr(member, "level", None) is not None]
    result = max(levels) if levels else None
    if result is not None:
        # Only cache a resolved roster; an unresolved one may resolve later.
        _resolved_levels[key] = result
    return result


def next_mandatory_trainer_ceiling(
    campaign_facts,
    checkpoints: Iterable | None = None,
    resolver: Callable | None = None,
) -> int | None:
    """Return the top roster level of the first uncleared mandatory checkpoint."""

    if checkpoints is None:
        from modules.trainer_checkpoints import KNOWN_TRAINER_CHECKPOINTS, trainer_checkpoint_for_source

        checkpoints = KNOWN_TRAINER_CHECKPOINTS
        if resolver is None:
            resolver = lambda checkpoint: trainer_checkpoint_for_source(  # noqa: E731
                checkpoint.trainer_affordance_id, script_symbol=checkpoint.script_symbol
            )
    for checkpoint in checkpoints:
        if not getattr(checkpoint, "mandatory", False) or _is_cleared(campaign_facts, checkpoint):
            continue
        return _roster_max_level(checkpoint, resolver)
    return None
