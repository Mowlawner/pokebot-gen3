"""Keep the active team within a level band, so one Pokémon does not become the carry while the rest fall behind.

Pure functions over ``{identity: level}``. The band is configuration (``nuzlocke_rules.party_level_band``). A member's training target is the preparation
ceiling, clamped to ``lowest level + band``: a member already that far ahead of the weakest takes no more experience (the existing ceiling machinery
keeps it out of the fight and out of the lead), so the weakest are brought up first, by leading or switching in so they share (Gen 3 splits experience
among the participants). Safety is not touched here: whether an under-levelled member may fight is still the planner's call, and when none can the
existing fruitless-encounter relaxation raises the weakest blocked member's target one level at a time, so the clamp can slow the strong members but
cannot stall the run.
"""

from __future__ import annotations

from typing import Hashable, Mapping


def level_spread(levels: Mapping[Hashable, int]) -> int:
    """Highest minus lowest level (0 for an empty or single-member team)."""

    values = [int(level) for level in levels.values()]
    return (max(values) - min(values)) if values else 0


def clamp_targets(levels: Mapping[Hashable, int], ceiling: int, band: int) -> dict[Hashable, int]:
    """Each member's target: ``ceiling``, but never more than ``lowest level + band`` (and never below the member's own level plus nothing: a
    member already past its clamp simply has no room, it is not lowered)."""

    if not levels:
        return {}
    limit = min(int(level) for level in levels.values()) + max(1, int(band))
    return {identity: min(int(ceiling), limit) for identity in levels}


def describe_spread(levels_by_name: Mapping[str, int], band: int) -> str:
    """The log line body for a milestone: the spread, the band and who is outside it."""

    if not levels_by_name:
        return "spread=0 band=%d members=[]" % band
    low = min(levels_by_name.values())
    outside = sorted(name for name, level in levels_by_name.items() if level - low > band)
    ordered = sorted(levels_by_name.items(), key=lambda item: (-item[1], item[0]))
    return f"spread={max(levels_by_name.values()) - low} band={band} members={ordered!r} outside_band={outside!r}"
