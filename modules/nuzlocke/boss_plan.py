"""A boss fight plan: who leads, who answers each of the boss's Pokémon, and who steps in if that answer goes down.

Two sources, kept apart:

* ``build_boss_plan`` reads the pre-battle readiness assessment (an expectiminimax line per party member per boss slot). It is evidence about
  what the live party can do now, and it is what the log and the fight use.
* ``counter_weights`` is a cheap, type-based estimate (the ROM's type chart against the ROM roster) of which members the fight will lean on. It
  needs no search, so it can steer experience while the party is still training: within the level band, the members that counter the boss reach
  the top of the band first. It never replaces the assessment.

Everything here is pure; callers pass in what they read.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

# A line only counts as an answer when the search finished and the member is not likely to faint doing it.
ANSWER_MIN_WIN = 0.5
ANSWER_MAX_FAINT = 0.5


@dataclass(frozen=True, slots=True)
class SlotAnswer:
    opponent_index: int
    opponent_species: str
    opponent_level: int
    primary: int | None  # party index
    primary_name: str | None
    primary_win: float | None
    fallback: int | None
    fallback_name: str | None
    fallback_win: float | None


@dataclass(frozen=True, slots=True)
class BossPlan:
    boss: str
    lead: int | None
    lead_name: str | None
    answers: tuple[SlotAnswer, ...]

    @property
    def uncovered(self) -> tuple[int, ...]:
        return tuple(answer.opponent_index for answer in self.answers if answer.primary is None)

    @property
    def single_points_of_failure(self) -> tuple[int, ...]:
        """Slots with a primary answer and no fallback: if that member is down, nothing in the party answers the slot."""

        return tuple(a.opponent_index for a in self.answers if a.primary is not None and a.fallback is None)

    def describe(self) -> str:
        parts = []
        for a in self.answers:
            primary = f"{a.primary_name}({a.primary_win:.0%})" if a.primary is not None else "NOBODY"
            fallback = (
                f", fallback {a.fallback_name}({a.fallback_win:.0%})" if a.fallback is not None else ", no fallback"
            )
            parts.append(f"{a.opponent_species} L{a.opponent_level}: {primary}{fallback}")
        return "; ".join(parts)


def _finished(result) -> tuple[float, float] | None:
    category = getattr(getattr(result, "category", None), "value", getattr(result, "category", None))
    if category != "terminal_complete":
        return None
    win = getattr(result, "win_probability", None)
    faint = getattr(result, "active_faint_probability", None)
    if win is None:
        return None
    return float(win), 1.0 if faint is None else float(faint)


def build_boss_plan(boss: str, readiness, roster: Sequence) -> BossPlan | None:
    """The plan from a readiness assessment, or ``None`` when it carries no per-member evidence.

    ``roster`` is the boss's party in order (anything with ``species`` and ``level``). Members whose lines are unfinished are not answers:
    unknown stays unknown rather than being read as safe.
    """

    leads = tuple(getattr(readiness, "lead_assessments", ()) or ())
    if not leads or not roster:
        return None
    names = {lead.party_index: lead.name for lead in leads}
    answers = []
    for slot, foe in enumerate(roster):
        options = []
        for lead in leads:
            for line in lead.lines:
                if line.opponent_species != foe.species or line.opponent_level != foe.level:
                    continue
                outcome = _finished(line.result)
                if outcome is None:
                    continue
                win, faint = outcome
                if win >= ANSWER_MIN_WIN and faint <= ANSWER_MAX_FAINT:
                    options.append((win, -faint, -lead.party_index, lead.party_index))
        options.sort(reverse=True)
        first = options[0] if options else None
        second = options[1] if len(options) > 1 else None
        answers.append(
            SlotAnswer(
                slot,
                str(foe.species),
                int(foe.level),
                first[3] if first else None,
                names.get(first[3]) if first else None,
                first[0] if first else None,
                second[3] if second else None,
                names.get(second[3]) if second else None,
                second[0] if second else None,
            )
        )
    return BossPlan(
        boss, getattr(readiness, "lead_party_index", None), getattr(readiness, "lead_name", None), tuple(answers)
    )


@dataclass(frozen=True, slots=True)
class CrossingOption:
    """A member that enters the fight within the level cap and would pass it on the fight's first experience (owner, 2026-12-10)."""

    party_index: int
    name: str
    level: int
    room: int  # experience it can still take without reaching cap + 1
    first_reward: int  # the experience the first boss Pokémon's defeat awards one participant


def cap_crossing_options(
    members: Iterable[tuple[int, str, int, int | None]], cap: int, first_reward: int
) -> tuple[CrossingOption, ...]:
    """Members positioned to cross the cap on the boss fight's first experience: a valid option, never a requirement.

    ``members`` are ``(party_index, name, level, room)`` for living members, ``room`` from ``experience_remaining_in_cap`` (``None`` when
    unknown). Crossing during the fight is allowed and intended; entering already above the cap is not (those members are benched), so only
    members at or below the cap whose room is smaller than the first reward count. Unknown room is never read as a crossing.
    """

    if first_reward <= 0:
        return ()
    options = [
        CrossingOption(int(index), str(name), int(level), int(room), int(first_reward))
        for index, name, level, room in members
        if room is not None and int(level) <= cap and int(room) < first_reward
    ]
    return tuple(sorted(options, key=lambda option: (option.room, option.party_index)))


def counter_weights(slot_scores: Iterable[dict[int, float]]) -> dict[int, float]:
    """Experience priority per party index from per-boss-slot matchup scores (each ``{party_index: 0..1}``).

    Each slot's best-matched member earns 1.0 and the runner-up 0.25 (the member the plan would fall back on), so one member countering
    several slots outranks a member that is merely decent at one. Ties go to nobody twice: the lower party index keeps the point.
    """

    weights: dict[int, float] = {}
    for scores in slot_scores:
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        for place, (index, _) in enumerate(ranked[:2]):
            weights[index] = weights.get(index, 0.0) + (1.0 if place == 0 else 0.25)
    return weights
