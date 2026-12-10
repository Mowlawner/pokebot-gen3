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
    primary_species: str | None = None
    fallback_species: str | None = None
    # With no finished answer, the best unfinished line: unknown is not "nobody". ``partial_win`` is the measured lower bound,
    # ``partial_estimate`` adds the unresolved mass at the member's win rate over its finished lines (None when nothing calibrates it).
    partial: int | None = None
    partial_name: str | None = None
    partial_species: str | None = None
    partial_win: float | None = None
    partial_estimate: float | None = None
    partial_unresolved: float | None = None


@dataclass(frozen=True, slots=True)
class BossPlan:
    boss: str
    lead: int | None
    lead_name: str | None
    answers: tuple[SlotAnswer, ...]
    lead_species: str | None = None
    lead_level: int | None = None
    # The one lead decision (``boss_lead.BossLeadDecision``) the plan, readiness and the field lead all follow.
    lead_decision: object | None = None

    @property
    def uncovered(self) -> tuple[int, ...]:
        return tuple(answer.opponent_index for answer in self.answers if answer.primary is None)

    @property
    def single_points_of_failure(self) -> tuple[int, ...]:
        """Slots with a primary answer and no fallback: if that member is down, nothing in the party answers the slot."""

        return tuple(a.opponent_index for a in self.answers if a.primary is not None and a.fallback is None)

    @property
    def opener_hands_over(self) -> bool:
        """The member that opens is not one of the first slot's answers: a trainee opens and the plan's finisher takes over (owner, 2026-11-22)."""

        first = self.answers[0] if self.answers else None
        return (
            first is not None
            and first.primary is not None
            and self.lead is not None
            and self.lead not in (first.primary, first.fallback)
        )

    @staticmethod
    def _label(name, species) -> str:
        return f"{name} ({species})" if species else str(name)

    @classmethod
    def _answer(cls, name, species, win) -> str:
        return f"{cls._label(name, species)} {win:.0%}" if species else f"{name}({win:.0%})"

    def describe_lead(self) -> str:
        if self.lead is None:
            return "none"
        level = f" L{self.lead_level}" if self.lead_level else ""
        label = f"{self._label(self.lead_name, self.lead_species)}{level}"
        if self.opener_hands_over:
            first = self.answers[0]
            label += (
                f", a trainee that opens and hands over to {self._label(first.primary_name, first.primary_species)}"
            )
        return label

    def describe(self) -> str:
        parts = []
        for a in self.answers:
            if a.primary is not None:
                primary = self._answer(a.primary_name, a.primary_species, a.primary_win)
            elif a.partial is not None:
                estimate = f", about {a.partial_estimate:.0%}" if a.partial_estimate is not None else ""
                primary = (
                    f"no finished line; best partial {self._label(a.partial_name, a.partial_species)} "
                    f"(unfinished: win at least {a.partial_win:.0%}{estimate}, {a.partial_unresolved:.0%} unresolved)"
                )
            else:
                primary = "NOBODY"
            fallback = (
                f", fallback {self._answer(a.fallback_name, a.fallback_species, a.fallback_win)}"
                if a.fallback is not None
                else ", no fallback"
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


def _partial(result) -> tuple[float, float, float] | None:
    """(win lower bound, loss, unresolved mass) of an unfinished line, or ``None`` when it measured nothing."""

    win = getattr(result, "win_probability", None)
    if win is None:
        return None
    loss = getattr(result, "loss_probability", None)
    win = float(win)
    loss = 0.0 if loss is None else float(loss)
    return win, loss, max(0.0, 1.0 - win - loss)


def _finished_win_rates(leads) -> dict[int, float]:
    """Each member's mean win probability over its finished lines: what the finished searches say about how it fares."""

    rates = {}
    for lead in leads:
        wins = [o[0] for o in (_finished(line.result) for line in lead.lines) if o is not None]
        if wins:
            rates[lead.party_index] = sum(wins) / len(wins)
    return rates


def build_boss_plan(
    boss: str, readiness, roster: Sequence, members: dict[int, tuple[str, int]] | None = None, lead_decision=None
) -> BossPlan | None:
    """The plan from a readiness assessment, or ``None`` when it carries no per-member evidence.

    ``roster`` is the boss's party in order (anything with ``species`` and ``level``). Members whose lines are unfinished are not answers:
    unknown stays unknown rather than being read as safe.

    ``members`` maps a party index to ``(species, level)`` so the log can say which species each nickname is.
    """

    members = members or {}
    # With a lead decision the plan reports that lead; without one it keeps the assessment's own recommendation.

    def species_of(index):
        return members.get(index, (None, None))[0] if index is not None else None

    leads = tuple(getattr(readiness, "lead_assessments", ()) or ())
    if not leads or not roster:
        return None
    names = {lead.party_index: lead.name for lead in leads}
    answers = []
    rates = _finished_win_rates(leads)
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
        partial = None
        if not options:
            candidates = []
            for lead in leads:
                for line in lead.lines:
                    if line.opponent_species != foe.species or line.opponent_level != foe.level:
                        continue
                    measured = _partial(line.result)
                    if measured is None or _finished(line.result) is not None:
                        continue
                    win, loss, unresolved = measured
                    # The unresolved mass splits like the line's own decided outcomes, and no better than the member fares in the
                    # searches that did finish; with neither, there is no estimate beyond the measured lower bound.
                    shares = [rates[lead.party_index]] if lead.party_index in rates else []
                    if win + loss > 0:
                        shares.append(win / (win + loss))
                    rate = min(shares) if shares else None
                    estimate = None if rate is None else min(1.0 - loss, win + unresolved * rate)
                    candidates.append(
                        (
                            estimate if estimate is not None else win,
                            win,
                            -loss,
                            -lead.party_index,
                            lead,
                            estimate,
                            unresolved,
                        )
                    )
            if candidates:
                best = max(candidates, key=lambda c: c[:4])
                partial = best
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
                species_of(first[3]) if first else None,
                species_of(second[3]) if second else None,
                partial[4].party_index if partial else None,
                partial[4].name if partial else None,
                species_of(partial[4].party_index) if partial else None,
                partial[1] if partial else None,
                partial[5] if partial else None,
                partial[6] if partial else None,
            )
        )
    lead_index = getattr(readiness, "lead_party_index", None)
    if lead_decision is not None and lead_decision.lead is not None:
        lead_index = lead_decision.lead
        names = {**names, lead_index: lead_decision.lead_name or names.get(lead_index)}
    return BossPlan(
        boss,
        lead_index,
        names.get(lead_index) if lead_decision is not None else getattr(readiness, "lead_name", None),
        tuple(answers),
        species_of(lead_index),
        members.get(lead_index, (None, None))[1] if lead_index is not None else None,
        lead_decision,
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
