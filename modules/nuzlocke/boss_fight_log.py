"""How a boss fight went against its plan: per boss Pokémon, who was planned and who actually fought it.

``boss_plan`` says who should answer each boss Pokémon. This module notes, turn by turn, which of our members was on the field against each
one, and at the end of the battle reports each boss Pokémon as ``as_planned`` (its planned answer fought it), ``fallback`` (only the planned
fallback did), ``deviated`` (neither did), ``unplanned`` (the slot had no answer to deviate from) or ``not_fought``. A trainee that only opens and hands over does not make a fight deviate: the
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


def _label_species(label: str) -> str | None:
    """The species in a ``"nickname (Species)"`` label."""

    text = str(label)
    return text[text.rfind("(") + 1 : -1] if text.endswith(")") and "(" in text else None


def _is_member(expected_index, expected_species, members: list[tuple[int, str]]) -> bool:
    """Whether the planned member is among ``members``: by party index, or by species when the party was reordered between the plan and the fight.

    The plan names members by the party order it was made in, and the lead rule may then reorder the party (``party reordered before the fight``), so an
    index can name a different member by the time of the fight. FireRed smoke run 181100 opened with the decided Rattata, moved from slot 3 to slot 0, and the
    outcome line read ``deviated``.
    """

    if expected_index is not None and any(index == expected_index for index, _ in members):
        return True
    return bool(expected_species) and any(_label_species(label) == expected_species for _, label in members)


def outcomes(plan, fought: dict[int, list[tuple[int, str]]]) -> list[dict]:
    """One record per boss Pokémon: planned answers, who fought, and whether the fight followed the plan."""

    records = []
    for answer in plan.answers:
        members = fought.get(answer.opponent_index, [])
        if not members:
            verdict = "not_fought"
        elif answer.primary is not None and _is_member(answer.primary, answer.primary_species, members):
            verdict = "as_planned"
        elif answer.fallback is not None and _is_member(
            answer.fallback, getattr(answer, "fallback_species", None), members
        ):
            verdict = "fallback"
        elif answer.primary is None:
            verdict = "unplanned"  # nobody was planned for this slot, so nothing was departed from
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
    text = (
        f"slot={record['slot']} foe={record['foe']} planned={planned} fallback={record['fallback']} "
        f"fought={record['fought']!r} verdict={record['verdict']}"
    )
    return f"{text} lead=[{record['lead']}]" if record.get("lead") else text


def lead_outcome(plan, fought: dict[int, list[tuple[int, str]]]) -> str:
    """Whether the member that opened the fight is the lead the decision made (``followed``/``deviated``/``unknown``)."""

    decision = getattr(plan, "lead_decision", None)
    first = (fought.get(0) or [(None, "")])[0]
    opener = first[0]
    if decision is None or opener is None or decision.lead is None:
        return "unknown"
    return "followed" if _is_member(decision.lead, getattr(decision, "lead_species", None), [first]) else "deviated"


def finish(plan) -> list[dict] | None:
    """The report for the battle that just ended (and forget it); ``None`` when there was no boss plan or nothing was noted."""

    fought = {slot: list(members) for slot, members in _fought.items()}
    clear()
    if plan is None or not fought:
        return None
    records = outcomes(plan, fought)
    decision = getattr(plan, "lead_decision", None)
    if decision is not None and records:
        opener = (fought.get(0) or [(None, "")])[0][1]
        records[0]["lead"] = (
            f"decided={decision.lead_name} trainee={decision.trainee_name} safe_trainee_line={decision.safe_trainee_line} "
            f"method={decision.method} opened={opener} verdict={lead_outcome(plan, fought)}"
        )
    return records
