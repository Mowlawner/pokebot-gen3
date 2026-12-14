"""Whether the party can carry captures on a map, species by species.

A fled first encounter is burned, and the capture planner only accepts a lead
whose chance of fainting over the whole capture sequence stays within a small
bound (3%). That is a matchup question, not just an HP question: a Lv7 Mudkip
cannot carry a Shroomish capture (Absorb is super effective on it) while a
Lv7 Zigzagoon can. Before an encounter objective, this module asks, for each
species in the map's wild table, whether some party member at full HP has a
capture plan within the planner's own bound, using the planner's own math.

The wild Pokémon's moves are not known in advance. It is modeled with its
standard moveset at the table's maximum level, maximum IVs and a helpful
nature (``wild_threat``), and always using its strongest move, as the planner
does. This is an estimate, not a promise about the live encounter.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from modules.battle_capture_planner import CaptureConfig, evaluate_capture_plans
from modules.battle_planner import (
    PlannerConfidence,
    PlannerContext,
    PlannerMove,
    PlannerOpponentMove,
    RecoveryItem,
)
from modules.nuzlocke.wild_threat import _conservative_wild_stats, wild_moveset
from modules.trainer_readiness import _damage_range

DEFAULT_FAINT_BOUND = 0.03
# A species is carried only when the lead can also capture it with at least these odds inside the faint bound. With certain escape the planner can
# show a tiny faint risk by throwing one ball and running (26% for a Taillow at full HP), which says nothing about a first encounter that is burned
# three times in four; with the open-loop model a plan inside the bound was always a real capture plan, so this changes nothing there.
MIN_CARRIED_CAPTURE = 0.5
DEFAULT_REQUIRED_FRACTION = 0.75
_BALLS = 5


def _catch_probability(hp: int, max_hp: int, rate: int) -> float:
    """The Gen III catch formula for a Poké Ball."""

    a = (3 * max_hp - 2 * hp) * rate / (3 * max_hp)
    if a >= 255:
        return 1.0
    b = 1048560 / math.sqrt(math.sqrt(16711680 / a))
    return (b / 65536) ** 4


_odds_stores: dict = {}


def _odds_store():
    """The persisted capture-odds draws of this run (in the profile folder; in memory only when no profile is loaded)."""

    from modules.capture_odds_policy import FILE_NAME, OddsStore

    try:
        from modules.context import context

        profile = getattr(context, "profile", None)
        path = None if profile is None else Path(profile.path) / FILE_NAME
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError):
        path = None
    key = str(path)
    if key not in _odds_stores:
        _odds_stores[key] = OddsStore(path)
    return _odds_stores[key]


def _announce_draw(scope: str, value: float) -> None:
    try:
        from modules.console import print_always

        print_always(lambda: f"CAPTURE_ODDS_DRAWN: scope={scope!r} min_capture={value:.2f}")
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError):
        pass


def configured_min_capture(encounters=None, *, rng=None) -> float:
    """The capture odds a species needs to count as carried in the area whose wild table is ``encounters``.

    Comes from the run's rule configuration (``capture_min_odds``: a number, ``run`` or ``encounter``, see ``capture_odds_policy``); a pure call with no
    runtime keeps ``MIN_CARRIED_CAPTURE``.
    """

    from modules.capture_odds_policy import resolve

    try:
        from modules.context import context

        config = getattr(getattr(context, "nuzlocke_runtime", None), "_rule_config", None)
        setting = getattr(config, "capture_min_odds", None)
        if setting is None:
            return MIN_CARRIED_CAPTURE
        return resolve(setting, encounters, _odds_store(), rng, _announce_draw)
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError):
        return MIN_CARRIED_CAPTURE


def configured_required_fraction() -> float:
    """The share of an area's wild table the party must be able to carry before a first-encounter capture.

    Comes from the run's rule configuration (``capture_coverage_required_fraction``); a pure call with no runtime
    keeps ``DEFAULT_REQUIRED_FRACTION``. A burned first encounter is permanent, so the configured bar is higher
    than the original 75%: a Woods table at 80% coverage lost its encounter to the uncovered Shroomish slice in run 28.
    """

    try:
        from modules.context import context

        config = getattr(getattr(context, "nuzlocke_runtime", None), "_rule_config", None)
        value = getattr(config, "capture_coverage_required_fraction", None)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0.0 <= float(value) <= 1.0:
            return float(value)
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError):
        pass
    return DEFAULT_REQUIRED_FRACTION


@dataclass(frozen=True, slots=True)
class SpeciesCoverage:
    species: str
    level: int
    weight: int
    best_member: str | None
    faint_probability: float | None
    capture_probability: float | None
    covered: bool


@dataclass(frozen=True, slots=True)
class CaptureCoverage:
    species: tuple[SpeciesCoverage, ...]
    covered_fraction: float
    required_fraction: float
    # The capture odds a species needed to count as carried in this assessment.
    min_capture: float = MIN_CARRIED_CAPTURE

    @property
    def ready(self) -> bool:
        return self.covered_fraction >= self.required_fraction

    def describe(self) -> str:
        parts = []
        for item in self.species:
            if item.covered:
                parts.append(f"{item.species} Lv{item.level}: {item.best_member} ({item.faint_probability:.1%} faint)")
            elif item.best_member is None:
                parts.append(f"{item.species} Lv{item.level}: no estimate")
            elif item.faint_probability is not None and item.faint_probability <= DEFAULT_FAINT_BOUND:
                # Safe, but not a capture worth a first encounter (see MIN_CARRIED_CAPTURE).
                parts.append(
                    f"{item.species} Lv{item.level}: best {item.best_member} is safe ({item.faint_probability:.1%} faint) "
                    f"but captures only {item.capture_probability or 0.0:.0%} of the time"
                )
            else:
                parts.append(
                    f"{item.species} Lv{item.level}: best {item.best_member} still {item.faint_probability:.1%} faint"
                )
        return (
            f"{self.covered_fraction:.0%} of encounters coverable (need {self.required_fraction:.0%}, capture odds {self.min_capture:.0%}+); "
            + "; ".join(parts)
        )


def _only_ability_is_truant(species) -> bool:
    abilities = [getattr(a, "name", a) for a in (getattr(species, "abilities", ()) or ())]
    return bool(abilities) and all(name == "Truant" for name in abilities)


# Wild abilities that stop a run (Arena Trap and Magnet Pull have exceptions for Flying/Levitate and Steel; the estimate does not rely on them).
_TRAPPING_ABILITIES = frozenset({"Shadow Tag", "Arena Trap", "Magnet Pull"})
# A helpful nature raises the wild's speed by 10%; the estimate assumes it.
_WILD_SPEED_NATURE_MARGIN = 1.1


def _escape_is_certain(member, wild_species, wild_speed: int) -> bool:
    """Whether running from this wild species always works for the member (Gen III: the runner is strictly faster and nothing traps it).

    The capture planner judges a capture turn by turn, with the option to run, only when escape is certain; the live battle reads the same fact from the
    battle state (``BattleStrategyUtil.get_escape_chance`` is exactly 1). This is its estimate for a battle that has not started, against the conservative
    wild speed, and it is deliberately stricter: ties and trapping abilities do not count.
    """

    abilities = {getattr(ability, "name", ability) for ability in (getattr(wild_species, "abilities", ()) or ())}
    if abilities & _TRAPPING_ABILITIES:
        return False
    try:
        return int(member.stats.speed) > int(wild_speed * _WILD_SPEED_NATURE_MARGIN)
    except (AttributeError, TypeError, ValueError):
        return False


def is_carried(faint, capture, bound: float = DEFAULT_FAINT_BOUND, min_capture: float = MIN_CARRIED_CAPTURE) -> bool:
    """Whether a (faint, capture) estimate counts as carrying the capture: inside the faint bound with at least ``min_capture`` odds."""

    return faint is not None and faint <= bound and (capture or 0.0) >= min_capture


def _member_name(member) -> str:
    return str(getattr(member, "nickname", None) or getattr(getattr(member, "species", None), "name", "member"))


def best_capture_faint(
    member, wild_species, wild_level: int, *, config: CaptureConfig | None = None, at_current_hp: bool = False
):
    """Return ``(faint, capture)`` of the member's safest plan against one wild species.

    Judged at full HP unless ``at_current_hp`` asks for its HP right now.
    """

    config = config or CaptureConfig()
    level = max(1, int(wild_level))
    wild_stats = _conservative_wild_stats(wild_species, level)
    wild = SimpleNamespace(
        species=wild_species,
        level=level,
        stats=wild_stats,
        types=wild_species.types,
        ability=None,
        current_hp=wild_stats.hp,
        total_hp=wild_stats.hp,
    )
    ours = SimpleNamespace(
        species=member.species,
        level=member.level,
        stats=member.stats,
        types=member.species.types,
        ability=getattr(member, "ability", None),
        current_hp=member.total_hp,
        total_hp=member.total_hp,
    )
    active_hp = int(member.current_hp) if at_current_hp else int(member.total_hp)
    best_hit = None
    for move in wild_moveset(wild_species, level):
        low, high, critical = _damage_range(move, wild, ours)
        if high <= 0:
            continue
        if best_hit is None or (critical, high) > (best_hit.critical_damage_max, best_hit.damage_max):
            best_hit = PlannerOpponentMove(
                move.name,
                int(low),
                int(high),
                accuracy=float(getattr(move, "accuracy", 1.0) or 1.0),
                critical_damage_max=int(critical),
            )
    if best_hit is None:
        # A wild Pokémon with no damaging move cannot make the lead faint.
        return 0.0, 1.0
    moves = []
    for index, learned in enumerate(getattr(member, "moves", ()) or ()):
        move = getattr(learned, "move", None)
        if move is None or not getattr(move, "base_power", 0):
            continue
        low, high, _ = _damage_range(move, ours, wild)
        if high > 0:
            moves.append(
                PlannerMove(
                    index, move.name, int(low), int(high), accuracy=float(getattr(move, "accuracy", 1.0) or 1.0)
                )
            )
    rate = int(getattr(wild_species, "catch_rate", 45))
    context = PlannerContext(
        active_name=_member_name(member),
        active_hp=active_hp,
        active_max_hp=int(member.total_hp),
        opponent_name=wild_species.name,
        opponent_hp=wild.total_hp,
        opponent_max_hp=wild.total_hp,
        moves=tuple(moves),
        items=(RecoveryItem(SimpleNamespace(name="Poke Ball"), _BALLS, 0, True),),
        opponent_moves=(best_hit,),
        active_speed=int(getattr(member.stats, "speed", 10)),
        opponent_speed=int(wild_stats.speed),
        is_wild=True,
        capture_target=True,
        capture_available=True,
        capture_ball_count=_BALLS,
        battle_objective="capture",
        campaign_owned=True,
        opponent_response_facts_complete=True,
        capture_probability_for_state=lambda state, item: _catch_probability(state.opponent_hp, wild.total_hp, rate),
        # A species whose only ability is Truant (Slakoth) acts every other turn.
        opponent_truant=_only_ability_is_truant(wild_species),
        # With certain escape the planner judges the capture turn by turn instead of charging every ball to the first action.
        can_run=_escape_is_certain(member, wild_species, int(wild_stats.speed)),
        escape_confidence=(
            PlannerConfidence.HIGH
            if _escape_is_certain(member, wild_species, int(wild_stats.speed))
            else PlannerConfidence.INSUFFICIENT
        ),
    )
    evaluated = evaluate_capture_plans(context, config)
    if evaluated is None:
        return None
    plans, _ = evaluated
    if not plans:
        return None
    # The plan the planner would act on: the best capture inside the faint bound, else the least risky one.
    within = [plan for plan in plans if plan.active_faint_probability <= config.max_active_faint_probability]
    if within:
        best = max(within, key=lambda plan: (plan.capture_probability, -plan.active_faint_probability))
    else:
        best = min(plans, key=lambda plan: (plan.active_faint_probability, -plan.capture_probability))
    return best.active_faint_probability, best.capture_probability


@dataclass(frozen=True, slots=True)
class MemberCarry:
    """How much of an area's wild table one member carries on its own, by the same test readiness applies (``is_carried``)."""

    carried_weight: int  # summed encounter rate of the species carried
    carried_capture_weight: float  # the same, each species weighted by the capture odds of its best plan
    total_weight: int

    @property
    def fraction(self) -> float:
        return self.carried_weight / self.total_weight if self.total_weight else 0.0


def member_carry(
    member, encounters, *, bound: float = DEFAULT_FAINT_BOUND, at_current_hp: bool = True
) -> MemberCarry | None:
    """Score one member against an area's wild table: which species it carries, by encounter rate, at its current HP (or at full HP).

    The per-member form of ``assess_capture_coverage`` (same species weights and levels, same ``best_capture_faint``, same ``is_carried`` bar, drawn
    once per table from ``capture_min_odds``), so a lead chosen with it is one readiness would credit. ``None`` when there is no table to judge.
    """

    if not encounters:
        return None
    weights: dict[str, int] = {}
    levels: dict[str, int] = {}
    species_by_name: dict[str, object] = {}
    for encounter in encounters:
        name = encounter.species.name
        rate = getattr(encounter, "encounter_rate", None)
        if rate is None:
            rate = getattr(encounter, "weight", 1)
        weights[name] = weights.get(name, 0) + int(rate or 1)
        levels[name] = max(levels.get(name, 0), int(encounter.max_level))
        species_by_name[name] = encounter.species
    min_capture = configured_min_capture(encounters)
    carried = 0
    capture_weight = 0.0
    for name, species in species_by_name.items():
        try:
            outcome = best_capture_faint(member, species, levels[name], at_current_hp=at_current_hp)
        except (AttributeError, KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
        if outcome is None:
            continue
        faint, capture = outcome
        if is_carried(faint, capture, bound, min_capture):
            carried += weights[name]
            capture_weight += weights[name] * (capture or 0.0)
    return MemberCarry(carried, capture_weight, sum(weights.values()))


def _member_rank(faint: float, capture: float | None, bound: float, min_capture: float = MIN_CARRIED_CAPTURE) -> tuple:
    """Order members: one that carries the capture first (the better capture, then the lower risk), then by how little risk the rest take."""

    if is_carried(faint, capture, bound, min_capture):
        return (0, -(capture or 0.0), faint)
    return (1, faint, -(capture or 0.0))


def assess_capture_coverage(
    party,
    encounters,
    *,
    bound: float = DEFAULT_FAINT_BOUND,
    required_fraction: float | None = None,
    at_current_hp: bool = False,
) -> CaptureCoverage | None:
    """Rate each wild species in ``encounters`` by whether some member can carry its capture.

    ``None`` means there was nothing to assess (no table or no usable member),
    which callers must treat as unknown rather than ready.
    """

    members = [
        member
        for member in (party or ())
        if not getattr(member, "is_egg", False) and int(getattr(member, "current_hp", 0)) > 0
    ]
    if not members or not encounters:
        return None
    min_capture = configured_min_capture(encounters)
    weights: dict[str, int] = {}
    levels: dict[str, int] = {}
    species_by_name: dict[str, object] = {}
    for encounter in encounters:
        name = encounter.species.name
        weights[name] = weights.get(name, 0) + int(getattr(encounter, "encounter_rate", 1) or 1)
        levels[name] = max(levels.get(name, 0), int(encounter.max_level))
        species_by_name[name] = encounter.species
    results: list[SpeciesCoverage] = []
    covered_weight = 0
    total_weight = sum(weights.values()) or 1
    for name in sorted(weights):
        best_member = None
        best_faint = None
        best_capture = None
        for member in members:
            try:
                outcome = best_capture_faint(member, species_by_name[name], levels[name], at_current_hp=at_current_hp)
            except (AttributeError, KeyError, TypeError, ValueError, ZeroDivisionError):
                outcome = None
            if outcome is None:
                continue
            faint, capture = outcome
            if best_faint is None or _member_rank(faint, capture, bound, min_capture) < _member_rank(
                best_faint, best_capture, bound, min_capture
            ):
                best_member, best_faint, best_capture = _member_name(member), faint, capture
        covered = is_carried(best_faint, best_capture, bound, min_capture)
        if covered:
            covered_weight += weights[name]
        results.append(
            SpeciesCoverage(name, levels[name], weights[name], best_member, best_faint, best_capture, covered)
        )
    if required_fraction is None:
        required_fraction = configured_required_fraction()
    return CaptureCoverage(tuple(results), covered_weight / total_weight, required_fraction, min_capture)


_COVERING_LEVEL_SEARCH_SPAN = 15


def _member_at_level(member, level: int):
    """The member as it would be at ``level`` (same moves, IVs, EVs and nature), at full HP."""

    from modules.pokemon import StatsValues

    stats = StatsValues.calculate(member.species, member.ivs, member.evs, member.nature, level)
    return SimpleNamespace(
        species=member.species,
        level=level,
        stats=stats,
        nickname=getattr(member, "nickname", None),
        total_hp=stats.hp,
        current_hp=stats.hp,
        ability=getattr(member, "ability", None),
        moves=getattr(member, "moves", ()),
    )


def covering_levels(party, coverage: CaptureCoverage | None, encounters, *, bound: float = DEFAULT_FAINT_BOUND):
    """For each uncovered species, the level each living member would need to cover it.

    Returns ``{species: {member: level | None}}``. A member's entry is the lowest
    level above its current one at which it passes the faint bound alone;
    ``None`` means it would not within ``_COVERING_LEVEL_SEARCH_SPAN`` levels.
    This is a projection only: a member keeps its current moves (moves learned
    on the way are not modeled) and its current species (evolution is not
    modeled), so a level is an upper bound for a member that would learn a better move.
    """

    if coverage is None:
        return {}
    species_by_name = {encounter.species.name: encounter.species for encounter in encounters}
    min_capture = getattr(coverage, "min_capture", MIN_CARRIED_CAPTURE)
    members = [
        member
        for member in (party or ())
        if not getattr(member, "is_egg", False) and int(getattr(member, "current_hp", 0)) > 0
    ]
    found: dict[str, dict[str, int | None]] = {}
    for item in coverage.species:
        if item.covered or item.species not in species_by_name:
            continue
        per_member: dict[str, int | None] = {}
        for member in members:
            needed = None
            for level in range(int(member.level) + 1, int(member.level) + _COVERING_LEVEL_SEARCH_SPAN + 1):
                try:
                    outcome = best_capture_faint(
                        _member_at_level(member, level), species_by_name[item.species], item.level
                    )
                except (AttributeError, KeyError, TypeError, ValueError, ZeroDivisionError):
                    break
                if outcome is not None and is_carried(outcome[0], outcome[1], bound, min_capture):
                    needed = level
                    break
            per_member[_member_name(member)] = needed
        found[item.species] = per_member
    return found


def coverage_steps(member, encounters, *, bound: float = DEFAULT_FAINT_BOUND, span: int = _COVERING_LEVEL_SEARCH_SPAN):
    """The species ``member`` can carry as it levels: ``((level, frozenset(species)), ...)`` where the set changes.

    The first entry is the member's current level. Judged at full HP with the member's current moves, IVs, EVs and nature,
    like ``covering_levels`` (so a member that would learn a better move on the way is under-estimated, never over-estimated).
    Used by the training planner to combine coverage across members.
    """

    species_by_name: dict = {}
    wild_levels: dict = {}
    min_capture = configured_min_capture(encounters)
    for encounter in encounters or ():
        name = encounter.species.name
        species_by_name[name] = encounter.species
        wild_levels[name] = max(wild_levels.get(name, 0), int(encounter.max_level))
    steps = []
    previous = None
    for level in range(int(member.level), int(member.level) + span + 1):
        try:
            projected = _member_at_level(member, level)
        except (AttributeError, KeyError, TypeError, ValueError):
            break
        covered = set()
        for name, species in species_by_name.items():
            try:
                outcome = best_capture_faint(projected, species, wild_levels[name])
            except (AttributeError, KeyError, TypeError, ValueError, ZeroDivisionError):
                continue
            if outcome is not None and is_carried(outcome[0], outcome[1], bound, min_capture):
                covered.add(name)
        frozen = frozenset(covered)
        if frozen != previous:
            steps.append((level, frozen))
            previous = frozen
    return tuple(steps)


def describe_covering_levels(levels) -> str:
    """Name, for each uncovered species, the level every member would need."""

    if not levels:
        return "none uncovered"
    parts = []
    for species, per_member in sorted(levels.items()):
        detail = ", ".join(
            f"{name} Lv{level}" if level is not None else f"{name} none within {_COVERING_LEVEL_SEARCH_SPAN}"
            for name, level in per_member.items()
        )
        parts.append(f"{species}: {detail}")
    return "; ".join(parts)


HEAL_GAIN_THRESHOLD = 0.10


def healing_would_help(now: CaptureCoverage | None, healed: CaptureCoverage | None) -> bool | None:
    """Whether healing raises the coverable share of the table by a meaningful amount.

    This is the exact-probability version of "the party is too hurt for this
    capture": it is True only when the same plan math says healing buys
    coverage, so a heal is never triggered for a member that is already as
    capable as it will get, nor skipped for one that is a single HP short of an
    arbitrary bar.
    """

    if now is None or healed is None:
        return None
    return healed.covered_fraction - now.covered_fraction >= HEAL_GAIN_THRESHOLD


HEAL_MIN_MISSING_FRACTION = 0.25


def heal_is_worthwhile(
    now: CaptureCoverage | None,
    healed: CaptureCoverage | None,
    party,
    *,
    min_missing_fraction: float = HEAL_MIN_MISSING_FRACTION,
) -> bool | None:
    """Whether a heal *before* the encounter is worth a trip or an item.

    ``healing_would_help`` alone fires on a knife edge: losing 2 of 25 HP can push the table's
    largest species past the faint bound and trigger a Pokémon Center round trip or a Potion
    (live run 23). A pre-heal is worthwhile only when all of these hold:

    - healing raises coverage by a meaningful amount (``healing_would_help``);
    - coverage at the current HP is below the required share, so the capture would otherwise be
      judged unprepared, not merely a few points lower; and
    - some living member is missing at least ``min_missing_fraction`` of its HP.

    Anything smaller is left to the battle, where the capture planner uses exact HP, the bench,
    and a healing item if one is needed (``battle_capture_planner.evaluate_heal_plans``).
    ``None`` means there is no estimate.
    """

    helps = healing_would_help(now, healed)
    if helps is None:
        return None
    if not helps or now is None or now.ready:
        return False
    for member in party or ():
        if getattr(member, "is_egg", False) or int(getattr(member, "current_hp", 0) or 0) <= 0:
            continue
        total = int(getattr(member, "total_hp", 0) or 0)
        if total > 0 and (total - int(member.current_hp)) / total >= min_missing_fraction:
            return True
    return False


__all__ = [
    "CaptureCoverage",
    "SpeciesCoverage",
    "assess_capture_coverage",
    "best_capture_faint",
    "member_carry",
    "MemberCarry",
    "configured_required_fraction",
    "covering_levels",
    "describe_covering_levels",
    "heal_is_worthwhile",
    "healing_would_help",
]
