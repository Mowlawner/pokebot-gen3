"""The level the next milestone fight asks of the party: the soft ceiling on wild training.

A milestone is a gym leader or Elite Four member (the boss registry's active boss, per game). Its ceiling is the top level of its ROM roster,
read from the trainer catalog by the boss's display name. Ordinary mandatory trainers (a rival on the road, a grunt) are not ceiling sources:
they are experience and nodes of their own (``docs/campaign-dependency-graph-design.md`` sections 2 and 7).

It is a soft hint. It never blocks a battle and never limits the level cap (a hard rule that only bosses set), and an unknown roster or an
unknown boss progression yields ``None`` rather than a guess.
"""

from __future__ import annotations

from typing import Callable

from modules.nuzlocke.campaign_state import FactStatus

_resolved_levels: dict[tuple, int | None] = {}


def clear_trainer_ceiling_cache() -> None:
    _resolved_levels.clear()


def _is_cleared(campaign_facts, checkpoint) -> bool:
    """Whether a checkpoint's clearance fact is known true (used by the move-learning preview of upcoming opponents, which is not a ceiling)."""

    fact_name = getattr(checkpoint, "clearance_fact", None)
    if campaign_facts is None or not isinstance(fact_name, str):
        return False
    fact = getattr(campaign_facts, fact_name, None)
    return fact is not None and fact.status is FactStatus.KNOWN and fact.value is True


def boss_roster_max_level(display_name: str) -> int | None:
    """Top level of the active ROM's trainer whose name matches ``display_name``; ``None`` when it is not in the catalog."""

    from modules.context import context
    from modules.trainer_catalog import active_trainer_catalog

    key = (str(getattr(getattr(context, "rom", None), "id", None)), str(display_name).strip().casefold())
    if key in _resolved_levels:
        return _resolved_levels[key]
    result = None
    for trainer in active_trainer_catalog():
        if str(trainer.name).strip().casefold() == key[1]:
            levels = [int(member.level) for member in trainer.party if getattr(member, "level", None) is not None]
            result = max(levels) if levels else None
            break
    if result is not None:
        # Only cache a resolved roster; an unresolved one may resolve later.
        _resolved_levels[key] = result
    return result


def next_milestone_ceiling(
    campaign_facts,
    active_boss_fn: Callable | None = None,
    roster_level_fn: Callable = boss_roster_max_level,
) -> int | None:
    """Return the top roster level of the next uncleared milestone fight, or ``None`` when it is unknown or none is left."""

    if active_boss_fn is None:
        from modules.nuzlocke.game_data import active_boss as active_boss_fn
    try:
        definition = active_boss_fn(campaign_facts).active_boss
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return None
    if definition is None:
        return None
    return roster_level_fn(definition.display_name)
