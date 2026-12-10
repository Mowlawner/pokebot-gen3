"""Who leads a mandatory trainer or boss fight: one decision, made before the fight (owner, 2026-12-10).

Before this module two rules chose the lead. The readiness assessment named a lead (``lead_party_index``) that the boss plan and the log
reported, and the field-lead rule re-ranked the same assessments and then applied its own trainee gate. In supervised run 130025 the plan
said George (Butterfree) led and Rattata, the field rule's pick, opened. This module is the single decision all three read.

The question it answers: *can the trainee (the member the standing training assignment wants to level) lead this fight, with no expected
faint for any party member?* The trainee may stay in and attack, or hand the fight to the plan's answer for the first foe; the bench is free
to switch in as the line needs. Three kinds of evidence are weighed:

* **Proof.** A member that survives two maximum-roll critical hits from every foe move and knocks the foe out with its minimum roll on a
  move that cannot miss cannot faint doing it: ``worst_case_proof``. A proof overrides search uncertainty.
* **Finished searches.** A ``terminal_complete`` line's win and faint probabilities are exact, judged against the Nuzlocke safety bars.
* **Unfinished searches.** Never trusted as safe and never thrown away. The measured faint probability plus the unresolved mass is an
  upper bound on the risk; it passes only when that bound is within the bar, or when the unresolved branches are covered by a finisher whose
  own line finished safely and which the trainee can hand the fight to (no swap-out hazard). A finished line always beats an unfinished one
  for the same matchup.

When no safe trainee-led line exists, the party is reordered so the readiness assessment's best opener leads. Everything here is pure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from modules.nuzlocke.boss_plan import ANSWER_MIN_WIN, build_boss_plan

# The bars the trainee-opens design already uses (``experience_delivery.DeliveryConfig.solo_max_active_faint_probability`` for a trainee that
# fights, ``NuzlockeLevelBalancing._EXP_TAG_FINISHER_MAX_FAINT`` for the finisher it hands over to).
TRAINEE_FIGHT_MAX_FAINT = 0.02
FINISHER_MAX_FAINT = 0.01


@dataclass(frozen=True, slots=True)
class LineEvidence:
    """What one searched matchup establishes about a member against one foe."""

    finished: bool
    win: float  # the win probability measured (a lower bound when unfinished)
    faint_low: float  # the faint probability measured
    faint_high: (
        float  # an upper bound: measured plus the unresolved mass; equal to ``faint_low`` when finished or proven
    )
    proven: bool = False

    def describe(self) -> str:
        if self.proven:
            return "proven risk-free"
        kind = "finished" if self.finished else f"unfinished (faint at most {self.faint_high:.1%})"
        return f"{kind}, win {self.win:.0%}, faint {self.faint_low:.1%}"


def line_evidence(result, *, proven: bool = False) -> LineEvidence:
    """The evidence in a search result; ``proven`` (a worst-case proof) removes the faint risk outright."""

    category = getattr(getattr(result, "category", None), "value", getattr(result, "category", None))
    win = getattr(result, "win_probability", None)
    loss = getattr(result, "loss_probability", None)
    faint = getattr(result, "active_faint_probability", None)
    win_value = 0.0 if win is None else float(win)
    faint_value = 1.0 if faint is None else float(faint)
    finished = category == "terminal_complete" and win is not None
    if proven:
        # The proof is a first-hit knockout of this foe that the foe cannot survive, so the opening win is certain.
        return LineEvidence(finished, 1.0, 0.0, 0.0, True)
    if finished:
        return LineEvidence(True, win_value, faint_value, faint_value)
    unresolved = 1.0 - win_value - (0.0 if loss is None else float(loss)) if win is not None else 1.0
    high = min(1.0, faint_value + max(0.0, unresolved)) if faint is not None else 1.0
    return LineEvidence(False, win_value, faint_value, high)


def _opening_evidence(assessment, foe, proofs: frozenset[int]) -> LineEvidence | None:
    for line in getattr(assessment, "lines", ()) or ():
        if line.opponent_species == foe.species and line.opponent_level == foe.level:
            return line_evidence(line.result, proven=assessment.party_index in proofs)
    return None


@dataclass(frozen=True, slots=True)
class BossLeadDecision:
    """The lead for a mandatory fight, and why. ``lead`` is who is first in the party, ``finisher`` who it hands over to (if anyone)."""

    boss: str
    lead: int | None
    lead_name: str | None
    lead_species: str | None
    trainee: int | None
    trainee_name: str | None
    trainee_species: str | None
    safe_trainee_line: bool
    method: str  # trainee_fights | trainee_hands_over | reordered | best_opener | no_trainee
    finisher: int | None
    finisher_name: str | None
    reason: str
    reordered: bool

    def describe(self) -> str:
        trainee = (
            "none"
            if self.trainee is None
            else f"{self.trainee_name} ({self.trainee_species}) safe_trainee_line={self.safe_trainee_line}"
        )
        reordered = " party reordered before the fight;" if self.reordered else ""
        return (
            f"trainee={trainee} method={self.method} final_lead={self.lead_name} ({self.lead_species}){reordered} "
            f"why: {self.reason}"
        )


def worst_case_proof(member, foe_species: str, foe_level: int, foe_moves: Sequence[str]) -> bool:
    """Whether ``member`` cannot faint against this foe: it survives two maximum-roll critical hits and knocks the foe out first-hit.

    ``member`` is a ``trainer_readiness.TrainerReadinessMember``. The foe's every move must be a damaging one the damage model covers: a
    status move (or an unknown name) is something this arithmetic does not bound, so no proof is claimed. The member's knockout must come
    from the minimum damage roll of a move that cannot miss. The foe cannot out-heal or out-boost a one-hit knockout, and two critical
    hits cover a turn the foe acts before the knockout lands and one more for a lost turn.
    """

    from types import SimpleNamespace

    from modules.pokemon import get_move_by_name, get_species_by_name
    from modules.trainer_readiness import _neutral_stats, _search_move, _trainer_battler

    try:
        foe = _trainer_battler(foe_species, int(foe_level))
        species = get_species_by_name(member.species)
        defender = SimpleNamespace(
            species=species,
            level=member.level,
            stats=member.stats or _neutral_stats(species, member.level),
            types=species.types,
            current_hp=member.current_hp,
            total_hp=member.max_hp,
            ability=species.abilities[0] if species.abilities else None,
        )
        worst_hit = 0
        if not foe_moves:
            return False
        for index, name in enumerate(foe_moves):
            move = get_move_by_name(name)
            if int(getattr(move, "base_power", 0) or 0) <= 0:
                return False
            worst_hit = max(worst_hit, _search_move(move, foe, defender, index).critical_damage_max or 0)
        if member.current_hp <= 2 * worst_hit:
            return False
        for index, learned in enumerate(member.moves):
            move = getattr(learned, "move", None)
            if move is None:
                continue
            search = _search_move(move, defender, foe, index)
            if search.accuracy >= 1.0 and search.damage_min >= foe.total_hp:
                return True
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return False
    return False


def decide_boss_lead(
    boss: str,
    readiness,
    roster: Sequence,
    *,
    trainee: int | None,
    members: dict[int, tuple[str, int]],
    eligible: Iterable[int] | None = None,
    current_lead: int | None = None,
    swap_out_hazard: str | None = None,
    proofs: Iterable[int] = (),
    plan=None,
) -> BossLeadDecision | None:
    """Decide the lead from the readiness assessment; ``None`` when it carries no per-member evidence.

    ``trainee`` is the party index the standing training assignment wants to level (``None`` when nobody is assigned). ``members`` maps a
    party index to ``(species, level)``. ``swap_out_hazard`` is the reason the first foe punishes a member that swaps out (Pursuit, a
    trapping ability), or ``None``. ``proofs`` are the party indices for which ``worst_case_proof`` holds against the first foe.
    """

    leads = tuple(getattr(readiness, "lead_assessments", ()) or ())
    allowed = None if eligible is None else frozenset(eligible)
    leads = tuple(
        lead
        for lead in leads
        if getattr(lead, "source", "party") == "party" and (allowed is None or lead.party_index in allowed)
    )
    if not leads or not roster:
        return None
    by_index = {lead.party_index: lead for lead in leads}
    best = max(leads, key=lambda lead: lead.rank)
    plan = plan or build_boss_plan(boss, readiness, roster, members)
    proven = frozenset(proofs)
    first = roster[0]

    def species(index):
        return members.get(index, (None, None))[0] if index is not None else None

    def name(index):
        return by_index[index].name if index in by_index else None

    def build(lead, method, reason, *, safe=False, finisher=None) -> BossLeadDecision:
        return BossLeadDecision(
            boss,
            lead,
            name(lead),
            species(lead),
            trainee,
            name(trainee),
            species(trainee),
            safe,
            method,
            finisher,
            name(finisher),
            reason,
            current_lead is not None and lead != current_lead,
        )

    if trainee is None or trainee not in by_index:
        why = "no member is assigned to level" if trainee is None else "the trainee cannot battle (fainted or boxed)"
        return build(best.party_index, "no_trainee", f"{why}; the best-ranked opener {best.name} leads")
    own = by_index[trainee]
    uncovered = plan.uncovered if plan is not None else ()
    if uncovered:
        return build(
            best.party_index,
            "reordered",
            f"the roster is not covered (nobody answers slot(s) {uncovered!r}), so the best-ranked opener {best.name} leads",
        )

    opening = _opening_evidence(own, first, proven)
    if opening is None:
        return build(
            best.party_index,
            "reordered",
            f"the trainee {own.name} has no searched line against {first.species} L{first.level}; {best.name} leads",
        )
    answer = plan.answers[0].primary if plan is not None and plan.answers else None
    finisher = by_index.get(answer) if answer is not None and answer != trainee else None
    finisher_line = _opening_evidence(finisher, first, proven) if finisher is not None else None
    finisher_is_safe = (
        finisher_line is not None
        and finisher_line.finished
        and finisher_line.win >= ANSWER_MIN_WIN
        and finisher_line.faint_high <= FINISHER_MAX_FAINT
    )
    hand_over_possible = (
        finisher is not None
        and finisher_is_safe
        and swap_out_hazard is None
        and members.get(trainee, (None, 0))[1] < members.get(finisher.party_index, (None, 0))[1]
    )

    def why_no_hand_over() -> str:
        if finisher is None:
            return "no other member is the plan's answer for the first foe"
        if not finisher_is_safe:
            return f"{finisher.name}'s own line is not a finished, safe one"
        if swap_out_hazard is not None:
            return f"swapping out is punished ({swap_out_hazard})"
        return f"{finisher.name} is not above the trainee's level"

    fights = (
        opening.win >= ANSWER_MIN_WIN
        and opening.faint_high <= TRAINEE_FIGHT_MAX_FAINT
        and (opening.finished or opening.proven)
    )
    if fights:
        return build(
            trainee,
            "trainee_fights",
            f"the trainee's own line against {first.species} L{first.level} is {opening.describe()}",
            safe=True,
        )
    if (
        not opening.finished
        and opening.win >= ANSWER_MIN_WIN
        and opening.faint_low <= TRAINEE_FIGHT_MAX_FAINT
        and hand_over_possible
    ):
        # The unresolved mass is only a risk the trainee carries while it stays in: the finished finisher line covers the branches.
        return build(
            trainee,
            "trainee_fights",
            f"the trainee's line against {first.species} L{first.level} is {opening.describe()}; only the measured "
            f"risk counts because {finisher.name}'s finished line covers the rest and can take over",
            safe=True,
            finisher=finisher.party_index,
        )
    if hand_over_possible:
        return build(
            trainee,
            "trainee_hands_over",
            f"the trainee's own line is {opening.describe()}; it opens and {finisher.name} ({species(finisher.party_index)}) "
            f"takes over with a finished line ({finisher_line.describe()})",
            safe=True,
            finisher=finisher.party_index,
        )
    if trainee == best.party_index:
        return build(
            trainee,
            "best_opener",
            f"the trainee is also the best-ranked opener, but its line is {opening.describe()} and no hand-over is "
            f"possible ({why_no_hand_over()})",
        )
    return build(
        best.party_index,
        "reordered",
        f"no safe trainee-led line: the trainee's own line is {opening.describe()} and no hand-over is possible "
        f"({why_no_hand_over()}); the best-ranked opener {best.name} leads",
    )
