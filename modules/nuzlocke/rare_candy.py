"""Who should get a Rare Candy, and when (design: ``docs/boss-roster-projection-design.md``, owner's guidance 2026-12-03).

A Rare Candy sets a member's experience to the next level's threshold, so what it saves is the experience still missing: a whole level just after a level-up, almost
nothing just before the next one. The rule:

* candidates are the members the preparation intends to level (under the level cap and under their own training target), optionally with a preferred target;
* the candy goes to the candidate with the most experience still missing, when at least ``USE_WHEN_MISSING_AT_LEAST`` of that member's level is missing (default: half);
* if every candidate is close to its next level the candy waits while training continues, and is asked for again after the next level-up;
* if no training is left that could level anyone, it is used on the largest gap anyway (a candy has no emergency use).

Pure functions over plain facts; nothing here reads the emulator or uses the bag. Not wired yet: the use itself must be validated offline against the level-up, move-learning and
evolution dialogue first.
"""

from __future__ import annotations

from dataclasses import dataclass

USE_WHEN_MISSING_AT_LEAST = 0.5


@dataclass(frozen=True, slots=True)
class CandyCandidate:
    """One member that could receive a candy, as plain facts."""

    key: object  # whatever identifies the member to the caller (a party index)
    level: int
    total_exp: int
    exp_at_level: int  # experience at which this member reaches its current level
    exp_at_next_level: int  # experience at which it reaches the next
    target_level: int  # the level the preparation wants it at (the cap, or its own plan's target)
    preferred: bool = False


@dataclass(frozen=True, slots=True)
class CandyChoice:
    key: object
    missing_exp: int  # what the candy saves
    level_span: int  # the experience one whole level costs this member
    reason: str

    @property
    def fraction(self) -> float:
        return self.missing_exp / self.level_span if self.level_span > 0 else 0.0


def missing_exp(candidate: CandyCandidate) -> int:
    return max(0, int(candidate.exp_at_next_level) - int(candidate.total_exp))


def level_span(candidate: CandyCandidate) -> int:
    return max(0, int(candidate.exp_at_next_level) - int(candidate.exp_at_level))


def eligible(candidate: CandyCandidate, cap: int | None) -> bool:
    """Under the cap and under its own target: a candy can never be what pushes a member over either."""

    if candidate.level >= candidate.target_level:
        return False
    return cap is None or candidate.level < int(cap)


def choose_candy_recipient(
    candidates, cap: int | None, *, training_pending: bool, use_when_missing_at_least: float = USE_WHEN_MISSING_AT_LEAST
) -> CandyChoice | None:
    """The member to give a candy to now, or ``None`` to wait (or when nobody can use one)."""

    usable = [candidate for candidate in candidates if eligible(candidate, cap) and level_span(candidate) > 0]
    if not usable:
        return None
    preferred = [candidate for candidate in usable if candidate.preferred]
    pool = preferred or usable
    best = max(pool, key=lambda candidate: (missing_exp(candidate), -int(candidate.level)))
    choice = CandyChoice(best.key, missing_exp(best), level_span(best), "")
    if choice.fraction >= use_when_missing_at_least:
        return CandyChoice(
            choice.key,
            choice.missing_exp,
            choice.level_span,
            f"{choice.fraction:.0%} of a level is still missing" + ("; the preferred target" if best.preferred else ""),
        )
    if not training_pending:
        return CandyChoice(
            choice.key, choice.missing_exp, choice.level_span, "no training left to wait for: the largest gap"
        )
    return None


def candidate_for(pokemon, key, target_level: int, *, preferred: bool = False) -> CandyCandidate | None:
    """A ``CandyCandidate`` from a live Pokémon (its species' growth table gives the thresholds); ``None`` when they cannot be read."""

    try:
        growth = pokemon.species.level_up_type
        level = int(pokemon.level)
        return CandyCandidate(
            key=key,
            level=level,
            total_exp=int(pokemon.total_exp),
            exp_at_level=int(growth.get_experience_needed_for_level(level)),
            exp_at_next_level=int(growth.get_experience_needed_for_level(level + 1)),
            target_level=int(target_level),
            preferred=preferred,
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
