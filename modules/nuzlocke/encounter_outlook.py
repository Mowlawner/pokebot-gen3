"""What an area's one wild encounter can be, how likely each outcome is, and which species the bot would want.

A read-only diagnostic. With the species clause on, a duplicate is skipped and does not use up the area's encounter, so the
first eligible encounter is the area's wild table renormalized over the species the bot does not already own. That makes the
odds exact, and it makes an outcome certain when only one species is left. What the bot controls is where (and how) it takes
the encounter, not which species appears: a non-duplicate cannot be rejected. So this reports, per area:

* every species with its slot share, its chance of being the encounter, and a utility score;
* the target: the most useful species that can still be the encounter, and its chance;
* the expected utility, and the species it is guaranteed to be when only one is left.

Utility is derived from observable facts, never from a species list: how the species' types fare against the next boss's
actual roster (offence with its own types, defence against the boss's types), its base stats (its own and its family's best,
as growth potential), and whether it adds type coverage the party lacks. The weights are tunable constants below. If the boss
roster is unknown the matchup term is left out and the others are rescaled; nothing is guessed.

Nothing here predicts or influences the game's random numbers (owner's rule: no RNG manipulation or lookahead).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Iterable

MATCHUP_WEIGHT = 0.5
POTENTIAL_WEIGHT = 0.3
NOVELTY_WEIGHT = 0.2
BASE_STAT_TOTAL_REFERENCE = 600.0  # a strong final-stage Pokémon, for scaling stats into 0..1
OFFENCE_SHARE = 0.6  # of the matchup: how hard it hits the boss's team; the rest is how well it takes their hits


@dataclass(frozen=True, slots=True)
class SpeciesOutlook:
    species: str
    slot_percent: int
    min_level: int
    max_level: int
    availability: float
    probability: float
    utility: float
    matchup: float | None
    potential: float
    novelty: float


@dataclass(frozen=True, slots=True)
class EncounterOutlook:
    map_id: object
    rows: tuple[SpeciesOutlook, ...]  # every species in the table, most useful first
    eligible_share: float  # share of the table that can still be the encounter (1.0 when nothing is owned)
    target: SpeciesOutlook | None
    expected_utility: float | None
    guaranteed: str | None  # the one species the encounter must be, when only one can be
    most_likely: SpeciesOutlook | None
    boss: str | None
    notes: tuple[str, ...] = ()

    def describe(self) -> str:
        if self.target is None:
            return f"map={self.map_id!r} no eligible species: every species in the table is already owned"
        ranking = ", ".join(
            f"{row.species} u={row.utility:.2f} p={row.probability:.0%}" + ("" if row.availability else " (owned)")
            for row in self.rows
        )
        guarantee = f" guaranteed={self.guaranteed!r}" if self.guaranteed else ""
        likely = (
            f" most_likely={self.most_likely.species!r}({self.most_likely.probability:.0%})" if self.most_likely else ""
        )
        notes = f" notes={list(self.notes)!r}" if self.notes else ""
        return (
            f"map={self.map_id!r} boss={self.boss!r} target={self.target.species!r} "
            f"p_target={self.target.probability:.0%}{likely} expected_utility={self.expected_utility:.2f}"
            f"{guarantee} ranking=[{ranking}]{notes}"
        )


def _score(multiplier: float) -> float:
    """A type multiplier on a -1..1 scale: 0 and below is -1, x1 is 0, x2 is +0.5, x4 is +1."""

    if multiplier <= 0:
        return -1.0
    return max(-1.0, min(1.0, math.log2(multiplier) / 2.0))


def _multiplier(attacker_type, defender_types) -> float:
    result = 1.0
    for defender in defender_types:
        result *= float(attacker_type.get_effectiveness_against(defender))
    return result


def matchup_score(species_types, boss_member_types: Iterable) -> float | None:
    """How the species' types fare against a boss team, 0 (bad) to 1 (good); ``None`` without a roster.

    Offence: against each boss member, the best multiplier any of the species' own types has. Defence: against each boss
    member, the best multiplier any of that member's types has against the species (lower is better for us).
    """

    members = [tuple(types) for types in boss_member_types if types]
    own = tuple(species_types)
    if not members or not own:
        return None
    offence = sum(max(_score(_multiplier(mine, theirs)) for mine in own) for theirs in members) / len(members)
    defence = sum(-max(_score(_multiplier(theirs_type, own)) for theirs_type in theirs) for theirs in members) / len(
        members
    )
    combined = OFFENCE_SHARE * offence + (1.0 - OFFENCE_SHARE) * defence
    return (combined + 1.0) / 2.0


def _base_stat_total(species) -> float:
    stats = getattr(species, "base_stats", None)
    return float(
        sum(
            int(getattr(stats, name, 0) or 0)
            for name in ("hp", "attack", "defence", "speed", "special_attack", "special_defence")
        )
    )


def _default_family_best(species) -> float:
    from modules.pokemon import get_species_by_index

    best = _base_stat_total(species)
    for index in getattr(species, "family", ()) or ():
        try:
            best = max(best, _base_stat_total(get_species_by_index(index)))
        except (IndexError, KeyError, AttributeError, TypeError, ValueError):
            continue
    return best


def build_outlook(
    map_id,
    encounters: Iterable,
    *,
    availability: Callable[[str], float],
    party_type_names: Iterable[str] = (),
    boss: str | None = None,
    boss_member_types: Iterable = (),
    family_best: Callable = _default_family_best,
) -> EncounterOutlook | None:
    """Odds, utility and target for one area's wild table; ``None`` when the table is empty.

    ``availability(species_name)`` is the chance an encounter of that species is eligible (see
    ``rules.species_clause_availability``). ``boss_member_types`` is one tuple of types per boss Pokémon.
    """

    merged: dict[str, dict] = {}
    for encounter in encounters or ():
        name = getattr(encounter.species, "name", None)
        if not name:
            continue
        entry = merged.setdefault(
            name, {"species": encounter.species, "percent": 0, "min": encounter.min_level, "max": encounter.max_level}
        )
        entry["percent"] += int(encounter.encounter_rate)
        entry["min"] = min(entry["min"], encounter.min_level)
        entry["max"] = max(entry["max"], encounter.max_level)
    if not merged:
        return None

    owned_types = {str(name) for name in party_type_names}
    boss_members = tuple(tuple(types) for types in boss_member_types if types)
    weights = {name: entry["percent"] * max(0.0, min(1.0, float(availability(name)))) for name, entry in merged.items()}
    total_weight = sum(weights.values())
    notes = []
    if not boss_members:
        notes.append("boss roster unknown; matchup left out of utility")

    rows = []
    for name, entry in merged.items():
        species = entry["species"]
        types = tuple(getattr(species, "types", ()) or ())
        match = matchup_score(types, boss_members) if boss_members else None
        potential = max(
            0.0, min(1.0, (0.5 * _base_stat_total(species) + 0.5 * family_best(species)) / BASE_STAT_TOTAL_REFERENCE)
        )
        type_names = {getattr(t, "name", str(t)) for t in types}
        novelty = (len(type_names - owned_types) / len(type_names)) if type_names else 0.0
        parts = [(POTENTIAL_WEIGHT, potential), (NOVELTY_WEIGHT, novelty)]
        if match is not None:
            parts.append((MATCHUP_WEIGHT, match))
        utility = sum(weight * value for weight, value in parts) / sum(weight for weight, _ in parts)
        rows.append(
            SpeciesOutlook(
                species=name,
                slot_percent=entry["percent"],
                min_level=entry["min"],
                max_level=entry["max"],
                availability=float(availability(name)),
                probability=(weights[name] / total_weight) if total_weight > 0 else 0.0,
                utility=utility,
                matchup=match,
                potential=potential,
                novelty=novelty,
            )
        )
    rows.sort(key=lambda row: (-row.utility, row.species))
    possible = [row for row in rows if row.probability > 0]
    target = max(possible, key=lambda row: (row.utility, row.probability)) if possible else None
    expected = sum(row.probability * row.utility for row in possible) if possible else None
    guaranteed = possible[0].species if len(possible) == 1 else None
    most_likely = max(possible, key=lambda row: (row.probability, row.utility)) if possible else None
    return EncounterOutlook(
        map_id=map_id,
        rows=tuple(rows),
        eligible_share=total_weight / 100.0,
        target=target,
        expected_utility=expected,
        guaranteed=guaranteed,
        most_likely=most_likely,
        boss=boss,
        notes=tuple(notes),
    )


def live_outlook(map_id) -> EncounterOutlook | None:
    """The outlook for ``map_id`` from the live run: its ROM wild table, the rules state, the party and the next boss."""

    from modules.context import context
    from modules.nuzlocke.campaign_controller import runtime_campaign_state
    from modules.nuzlocke.game_data import active_boss
    from modules.nuzlocke.rules import species_clause_availability
    from modules.nuzlocke.rule_config import CampaignRuleId
    from modules.nuzlocke.wild_threat import land_encounters_for_map
    from modules.pokemon_party import get_party

    encounters = land_encounters_for_map(map_id)
    if not encounters:
        return None
    runtime = getattr(context, "nuzlocke_runtime", None)
    state = getattr(getattr(runtime, "rules_projection", None), "state", None)
    rule_config = getattr(runtime, "rule_config", None)
    clause_on = rule_config is not None and rule_config.is_enabled(CampaignRuleId.SPECIES_CLAUSE) and state is not None
    wurmple_clause = getattr(rule_config, "wurmple_clause", None)

    def availability(name: str) -> float:
        if not clause_on:
            return 1.0
        return species_clause_availability(state, name, wurmple_clause) if wurmple_clause else 1.0

    party_types = {
        getattr(t, "name", str(t))
        for pokemon in get_party()
        if not getattr(pokemon, "is_egg", False)
        for t in getattr(getattr(pokemon, "species", None), "types", ()) or ()
    }
    boss_name, boss_types = active_boss_roster()
    return build_outlook(
        map_id,
        encounters,
        availability=availability,
        party_type_names=party_types,
        boss=boss_name,
        boss_member_types=boss_types,
    )


def active_boss_roster() -> tuple[str | None, tuple]:
    """The next boss's display name and one tuple of types per roster member; ``(None, ())`` when unknown."""

    from modules.nuzlocke.campaign_controller import runtime_campaign_state
    from modules.nuzlocke.game_data import active_boss

    try:
        definition = active_boss(runtime_campaign_state().campaign_facts).active_boss
        if definition is not None:
            return definition.display_name, _boss_roster_types(definition.display_name)
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        pass
    return None, ()


def _boss_roster_types(boss_name: str) -> tuple:
    """One tuple of types per member of the ROM trainer whose name matches the boss; empty when it is not found."""

    from modules.pokemon import get_species_by_index
    from modules.trainer_catalog import active_trainer_catalog

    wanted = str(boss_name).strip().casefold()
    for trainer in active_trainer_catalog():
        if str(trainer.name).strip().casefold() == wanted:
            return tuple(tuple(get_species_by_index(member.species_index).types) for member in trainer.party)
    return ()


__all__ = ["EncounterOutlook", "SpeciesOutlook", "active_boss_roster", "build_outlook", "live_outlook", "matchup_score"]
