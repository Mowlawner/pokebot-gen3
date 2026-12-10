"""How a boss fight went against its plan: per boss Pokémon, who was planned and who actually fought it.

``boss_plan`` says who should answer each boss Pokémon. This module notes, turn by turn, which of our members was on the field against each
one, and at the end of the battle reports each boss Pokémon as ``as_planned`` (its planned answer fought it), ``fallback`` (only the planned
fallback did), ``deviated`` (neither did) or ``not_fought``. A trainee that only opens and hands over does not make a fight deviate: the
planned answer must be among the members that fought. Pure bookkeeping; it never changes a decision.
"""

from __future__ import annotations

_fought: dict[int, list[tuple[int, str]]] = {}  # boss slot -> [(party_index, label)] in order of appearance


def clear() -> None:
    _fought.clear()


def _slot_for(plan, species: str, level: int) -> int | None:
    for answer in plan.answers:
        if answer.opponent_species == species and answer.opponent_level == level:
            return answer.opponent_index
    return None


def note_turn(plan, foe_species: str, foe_level: int, party_index: int, label: str) -> None:
    """Record that ``party_index`` was on the field against this boss Pokémon this turn."""

    if plan is None:
        return
    slot = _slot_for(plan, str(foe_species), int(foe_level))
    if slot is None:
        return
    members = _fought.setdefault(slot, [])
    if all(index != party_index for index, _ in members):
        members.append((int(party_index), str(label)))


def outcomes(plan, fought: dict[int, list[tuple[int, str]]]) -> list[dict]:
    """One record per boss Pokémon: planned answers, who fought, and whether the fight followed the plan."""

    records = []
    for answer in plan.answers:
        members = fought.get(answer.opponent_index, [])
        indices = [index for index, _ in members]
        if not members:
            verdict = "not_fought"
        elif answer.primary is not None and answer.primary in indices:
            verdict = "as_planned"
        elif answer.fallback is not None and answer.fallback in indices:
            verdict = "fallback"
        else:
            verdict = "deviated"
        records.append(
            {
                "slot": answer.opponent_index,
                "foe": f"{answer.opponent_species} L{answer.opponent_level}",
                "planned": answer.primary_name,
                "planned_species": answer.primary_species,
                "fallback": answer.fallback_name,
                "fought": [label for _, label in members],
                "verdict": verdict,
            }
        )
    return records


def describe(record: dict) -> str:
    planned = (
        f"{record['planned']} ({record['planned_species']})" if record["planned_species"] else str(record["planned"])
    )
    return (
        f"slot={record['slot']} foe={record['foe']} planned={planned} fallback={record['fallback']} "
        f"fought={record['fought']!r} verdict={record['verdict']}"
    )


def finish(plan) -> list[dict] | None:
    """The report for the battle that just ended (and forget it); ``None`` when there was no boss plan or nothing was noted."""

    fought = {slot: list(members) for slot, members in _fought.items()}
    clear()
    if plan is None or not fought:
        return None
    return outcomes(plan, fought)
