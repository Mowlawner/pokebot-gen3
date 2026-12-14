"""How many Pokémon should share one opposing Pokémon's experience: the participant count for one foe, from safety.

Each opposing Pokémon is its own experience event. Everyone sent out against it shares its reward equally, and the total handed out does not
change with the number of sharers. So more participants never make a fight pay more; they only decide who is paid. A second member (the
finisher, who takes the hits for a trainee that cannot finish alone) is the minimum for assisted training. More members help in exactly one
way: the finisher's share is wasted when it is at or near its own target, and that waste falls as 1 / participants (half the reward at two
participants, a quarter at four). What more members cost is safety: each one that is switched in takes a free hit from the foe, and that hit
can hurt, poison or put a member to sleep.

Owner, 2026-12-02: the cost of a switch is dominated by safety (not by the turn it takes), and spreading is only as good as what it costs.
So the cost of a plan is the expected harm to the members that take hits, measured in fractions of their own HP, and the choice is the
participant count with the lowest harm per unit of experience that actually reaches the members who need it.

    harm(n) = base_fight_harm + entry hit of the finisher + the entry hits of the (n - 2) cheapest chain members
    delivered(n) = 1 - leak / n            (leak: how much of the finisher's share is wasted, 0..1)
    choose the n in 2..max with the least harm(n) / delivered(n)

With nothing wasted (leak 0) that is always 2. The chain grows only when the finisher is at its target AND the foe's hit is small for the
members that would take it. Unknown facts never enlarge the chain.

Pure: the caller supplies the foe's damage and the candidates' HP and entry faint risk (the battle planner already has all of them).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

# One faint is worth this many losses of a member's whole HP; one lasting status (poison, sleep, paralysis) this many. Safety dominates the cost
# of a switch (owner, 2026-12-02), so a faint is priced far above any amount of plain damage; these two are the only weights.
FAINT_HARM = 10.0
STATUS_HARM = 1.0
DEFAULT_MAX_PARTICIPANTS = 4
# The absolute bound on a joiner's entry: above this chance of fainting it never joins, whatever the chain would save
# (``battle_capture_planner.CHAIN_MAX_SWITCH_IN_FAINT``). The harm score above prices risk; this refuses it.
MAX_ENTRY_FAINT = 0.05


@dataclass(frozen=True, slots=True)
class FoeFacts:
    """What the foe does to whoever it hits."""

    damage_expected: float  # mean damage of one of its attacks, accuracy included
    damage_max: int  # its worst hit
    status_chance: float = 0.0  # chance one of its attacks leaves a lasting status
    turns_to_ko: float = 2.0  # how many of its attacks the finisher takes before the foe falls (>= 1)


@dataclass(frozen=True, slots=True)
class MemberFacts:
    name: str
    hp: int
    faint_probability: float = 0.0  # chance the entry hit (and what follows) knocks it out
    # What the foe's attack does to THIS member (its own types and defences); ``None`` uses the foe's figures.
    damage_expected: float | None = None
    damage_max: int | None = None


@dataclass(frozen=True, slots=True)
class ParticipantPlan:
    participants: int  # everyone sent out against this foe, lead and finisher included
    chain: tuple[str, ...]  # the chain members, cheapest entry first
    harm: float
    reason: str


def entry_harm(foe: FoeFacts, member: MemberFacts) -> float | None:
    """Expected harm of being switched in against ``foe``, in fractions of the member's HP; ``None`` when its worst case is a faint."""

    worst = foe.damage_max if member.damage_max is None else member.damage_max
    expected = foe.damage_expected if member.damage_expected is None else member.damage_expected
    if member.hp <= 0 or member.hp <= worst:
        return None
    return (
        float(expected) / member.hp
        + float(foe.status_chance) * STATUS_HARM
        + float(member.faint_probability) * FAINT_HARM
    )


def plan_participants(
    foe: FoeFacts,
    finisher: MemberFacts,
    joiners: Sequence[MemberFacts],
    *,
    leak: float,
    max_participants: int = DEFAULT_MAX_PARTICIPANTS,
    max_entry_faint: float = MAX_ENTRY_FAINT,
    already_in: int = 0,
) -> ParticipantPlan:
    """The participant count (and chain) with the least harm per experience that reaches the members who need it.

    ``already_in`` is the number of chain members already switched in against this foe (the lead and the finisher excluded): they share the
    reward and their hits are taken, so they count toward the participants but not toward the harm still to come. ``chain`` lists only the
    members still to be added.
    """

    leak = min(1.0, max(0.0, float(leak)))
    finisher_entry = entry_harm(foe, finisher)
    if finisher_entry is None:
        # The finisher itself cannot take the entry hit: nothing here is safe to plan, so keep to the minimum.
        return ParticipantPlan(2, (), float("inf"), "the finisher cannot take the entry hit")
    fight_hit = foe.damage_expected if finisher.damage_expected is None else finisher.damage_expected
    fight = max(1.0, float(foe.turns_to_ko)) * (
        float(fight_hit) / max(1, finisher.hp) + float(foe.status_chance) * STATUS_HARM
    )
    ranked = sorted(
        (
            (harm, member)
            for member in joiners
            if member.faint_probability <= max_entry_faint and (harm := entry_harm(foe, member)) is not None
        ),
        key=lambda item: (item[0], item[1].name),
    )
    best: ParticipantPlan | None = None
    already_in = max(0, int(already_in))
    for participants in range(2 + already_in, max(2 + already_in, int(max_participants)) + 1):
        chain = participants - 2 - already_in
        if chain > len(ranked):
            break
        harm = fight + finisher_entry + sum(item[0] for item in ranked[:chain])
        delivered = 1.0 - leak / participants
        score = harm / delivered
        if best is None or score < best.harm / (1.0 - leak / best.participants) - 1e-12:
            best = ParticipantPlan(
                participants,
                tuple(item[1].name for item in ranked[:chain]),
                harm,
                f"{participants} participants: harm {harm:.2f} for {delivered:.0%} of the experience reaching those who need it",
            )
    assert best is not None
    return best


__all__ = [
    "DEFAULT_MAX_PARTICIPANTS",
    "FAINT_HARM",
    "MAX_ENTRY_FAINT",
    "FoeFacts",
    "MemberFacts",
    "ParticipantPlan",
    "STATUS_HARM",
    "entry_harm",
    "plan_participants",
]
