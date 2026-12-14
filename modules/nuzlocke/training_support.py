"""Whether experience can still be delivered to a trainee where the party is: the signal that ends a training assignment.

The question is not "can the trainee win here". A trainee that cannot win still gets experience through an opening swap, so training is
supported when SOME delivery method works for most of what it will meet:

* it finishes the fight itself (``training_independence.can_finish_wild_fight``), or
* another living member finishes it (the trainee shares the experience by opening and swapping out).

Both are measured over the area's encounters, weighted by encounter rate. Training is unsupported when neither covers at least
``MINIMUM_SHARE`` of them (the trainee would flee most encounters and learn nothing: supervised run 25 fled 34 in a row). A share that
cannot be measured is unknown, and unknown stays supported (the live checks still apply).
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

from .training_independence import SOLO_MINIMUM_SHARE, can_finish_wild_fight

MINIMUM_SHARE = SOLO_MINIMUM_SHARE


@dataclass(frozen=True, slots=True)
class TrainingSupport:
    supports: bool
    reason: str
    solo_share: float | None = None
    covered_share: float | None = None


def encounters_from_threats(threats) -> tuple:
    """The area's threats as the encounter records ``finish_share`` reads (species, encounter rate, highest level)."""

    return tuple(
        SimpleNamespace(species=threat.species, encounter_rate=int(threat.weight), max_level=int(threat.max_level))
        for threat in threats or ()
    )


def delivery_support(member, partners, encounters, *, minimum_share: float = MINIMUM_SHARE) -> TrainingSupport:
    """Whether the trainee, alone or with any of ``partners``, can finish at least ``minimum_share`` of ``encounters``."""

    weights: dict[str, int] = {}
    levels: dict[str, int] = {}
    species: dict[str, object] = {}
    for encounter in encounters or ():
        name = encounter.species.name
        weights[name] = weights.get(name, 0) + int(getattr(encounter, "encounter_rate", 1) or 1)
        levels[name] = max(levels.get(name, 0), int(encounter.max_level))
        species[name] = encounter.species
    total = sum(weights.values())
    if not total:
        return TrainingSupport(True, "no encounters to measure against")
    solo = covered = known = 0
    for name, weight in weights.items():
        own = can_finish_wild_fight(member, species[name], levels[name])
        if own is None:
            continue
        known += weight
        if own:
            solo += weight
            covered += weight
            continue
        helped = [can_finish_wild_fight(partner, species[name], levels[name]) for partner in partners or ()]
        if any(result is True for result in helped):
            covered += weight
    if not known:
        return TrainingSupport(True, "the fights could not be measured")
    solo_share, covered_share = solo / total, covered / total
    if covered_share >= minimum_share:
        how = "alone" if solo_share >= minimum_share else "with a partner finishing"
        return TrainingSupport(
            True, f"can deliver experience {how} for {covered_share:.0%} of the encounters", solo_share, covered_share
        )
    return TrainingSupport(
        False,
        f"neither it ({solo_share:.0%}) nor a partner reaches {minimum_share:.0%} of the encounters ({covered_share:.0%} covered)",
        solo_share,
        covered_share,
    )


__all__ = ["MINIMUM_SHARE", "TrainingSupport", "delivery_support", "encounters_from_threats"]
