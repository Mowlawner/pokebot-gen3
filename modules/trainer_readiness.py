"""Conservative pre-battle readiness evaluation for known trainer checkpoints.

The live battle planner gets exact battler stats from the ROM.  Before a
trainer battle starts, only the player's party and the published trainer
roster are available, so this adapter builds a deliberately conservative
single-battle model from those facts.  It never predicts the next RNG result:
accuracy, ordinary damage variation, and critical hits remain branches in the
expectiminimax search.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Iterable

from modules.battle_expectiminimax import (
    Expectiminimax,
    OpponentPolicy,
    SearchConfig,
    SearchMove,
    SearchResult,
    SearchResultCategory,
    SearchState,
)
from modules import variable_damage
from modules.cache_contract import ContractCache
from modules.battle_readiness import (
    BattleReadiness,
    BattleReadinessStatus,
    established_search_probability,
)
from modules.pokemon import get_move_by_name, get_species_by_name

# Pre-battle readiness is a gate that runs during campaign navigation. It
# needs to establish safe progress into the known trainer, rather than solve
# the complete battle at live-action depth. Keeping this projection shallow
# prevents a stochastic tree from exhausting its budget and being mistaken
# for evidence that another level of grinding is required.
# A two-turn projection ends before the opening starter matchup has enough
# information to establish a safe line, which makes the controller interpret
# ordinary horizon uncertainty as a request to grind another level. Five turns
# is still a bounded pre-battle calculation, but is long enough for the
# low-level rival exchange to show measurable progress and survive the next
# modeled response without using the live battle deadline.
_PRE_BATTLE_SEARCH_TURNS = 5
# Root-action slicing gives each candidate its own share of the node budget.
# Two common starter moves therefore need roughly twice the single-line
# budget to finish the five-turn readiness projection.
_PRE_BATTLE_SEARCH_NODES = 16_000
# A line the short search could not finish is searched again, once, deeper. A Lv7 Mudkip against a
# Lv5 Poochyena needs about nine turns; at five the result was an unresolved horizon projection
# ("prepare"), so the bot trained for a fight it would win 99.8% of the time (live runs 19 and 20).
# Only unresolved lines pay for the deeper search.
_PRE_BATTLE_DEEP_TURNS = 9
_PRE_BATTLE_DEEP_NODES = 60_000
# The deeper search costs several seconds per line on the frame thread, so one assessment may run
# it for at most this many lines (the rest keep their short-horizon result).
_PRE_BATTLE_DEEP_SEARCHES_PER_ASSESSMENT = 2
_PRE_BATTLE_DEEP_SECONDS = 6.0
# A pre-battle gate has to decide whether preparation is useful, not demand a
# terminal proof of a complete battle before allowing an unavoidable trainer.
# A bounded line must nevertheless include explicit immediate progress and
# survival evidence; unresolved terminal counters are not treated as zero.
_PRE_BATTLE_MAX_ACTIVE_FAINT_PROBABILITY = 0.05
# A line whose moves can miss can never reach a terminal-complete result: some
# branch always lets the exchange continue past any finite horizon, even for a
# lead that wins 100% of the time.  Such a line is still sufficient evidence
# when the probability mass that has not reached a terminal outcome by the
# horizon is itself measured, small, and the finished branches meet the same
# win, loss, and faint thresholds.  The unresolved mass is bounded explicitly,
# never treated as zero.
_PRE_BATTLE_MAX_UNRESOLVED_PROBABILITY = 0.02


@dataclass(frozen=True, slots=True)
class TrainerReadinessMember:
    """Facts needed to evaluate one living party member."""

    party_index: int
    name: str
    species: str
    level: int
    current_hp: int
    max_hp: int
    speed: int
    moves: tuple[object, ...]
    stats: object | None = None


@dataclass(frozen=True, slots=True)
class TrainerLineAssessment:
    """One party member's result against one member of a checkpoint."""

    party_index: int
    opponent_species: str
    opponent_level: int
    result: SearchResult
    # A damage-race win estimate for a line the search left unfinished (``damage_race_estimate``); ``None`` when not computed.
    race_estimate: float | None = None


@dataclass(frozen=True, slots=True)
class TrainerLeadAssessment:
    """Aggregate expectiminimax evidence for one possible initial lead."""

    party_index: int
    name: str
    source: str
    lines: tuple[TrainerLineAssessment, ...]
    complete: bool
    safe: bool
    minimum_win_probability: float
    maximum_faint_probability: float
    recommended_action: str | None

    @property
    def opening_line(self) -> tuple[float, float]:
        """``(win probability, faint probability)`` against the FIRST opposing Pokémon, the one this lead actually faces.

        Only a finished line counts: an unfinished search proves nothing, so it scores ``(0.0, 1.0)``.
        """

        try:
            first = self.lines[0].result
            category = getattr(getattr(first, "category", None), "value", getattr(first, "category", None))
            if category != "terminal_complete":
                return 0.0, 1.0
            win = getattr(first, "win_probability", None)
            faint = getattr(first, "active_faint_probability", None)
            return (0.0 if win is None else float(win)), (1.0 if faint is None else float(faint))
        except (AttributeError, IndexError, TypeError, ValueError):
            return 0.0, 1.0

    @property
    def rank(self) -> tuple:
        """Prefer a lead that wins its opening matchup, then robust full-roster lines before tactical utility.

        The roster-wide worst case used to come first, which picked the member whose WORST matchup was least bad: against Roxanne that was
        Poochyena (65% against the Geodudes) over Lotad (100% against them, unfinished against Nosepass), and the run's actual lead, Torchic
        (22%), was the highest-level fallback. A lead meets the first foe first and can be swapped after it; the bench answers the rest.
        """

        opening_win, opening_faint = self.opening_line
        return (
            self.safe,
            opening_win,
            -opening_faint,
            self.complete,
            self.minimum_win_probability,
            -self.maximum_faint_probability,
            -self.party_index,
        )


def _lead_assessment(
    member: TrainerReadinessMember,
    lines: tuple[TrainerLineAssessment, ...],
    trainer_count: int,
    required_hp_ratio: float,
) -> TrainerLeadAssessment:
    results = tuple(line.result for line in lines)
    complete = trainer_count > 0 and len(results) == trainer_count
    minimum_win = min((result.win_probability for result in results), default=0.0)
    maximum_faint = max(
        (getattr(result, "active_faint_probability", result.catastrophic_probability) for result in results),
        default=1.0,
    )
    hp_ratio = member.current_hp / max(1, member.max_hp)
    safe = (
        complete
        and hp_ratio >= required_hp_ratio
        and all(
            _preparation_line_is_sufficient(result)
            and getattr(result, "active_faint_probability", 1.0) <= _PRE_BATTLE_MAX_ACTIVE_FAINT_PROBABILITY
            for result in results
        )
    )
    first_action = lines[0].result.action_name if lines else None
    return TrainerLeadAssessment(
        member.party_index,
        member.name,
        "party",
        lines,
        complete,
        safe,
        minimum_win,
        maximum_faint,
        first_action,
    )


def _preparation_line_is_sufficient(result: SearchResult) -> bool:
    """Return whether a bounded trainer line is sufficient to stop grinding.

    A terminal-complete line must satisfy the battle engine's safety contract.
    A horizon projection is accepted only on explicit numbers (see
    :func:`_horizon_line_is_sufficient`); its category is not relabeled, and its
    unresolved terminal mass is never treated as zero.
    """

    category = getattr(result, "category", None)
    # A few compatibility adapters expose the older SearchResult shape.  The
    # live evaluator always supplies ``category``; preserve the older test and
    # integration boundary without weakening the terminal-complete gate.
    if category is None or category is SearchResultCategory.TERMINAL_COMPLETE:
        return bool(result.is_safe)
    if category is SearchResultCategory.HORIZON_PROJECTION:
        return _horizon_line_is_sufficient(result)
    return False


def _horizon_line_is_sufficient(result: SearchResult) -> bool:
    """Accept a horizon projection whose unresolved probability mass is small.

    Requires a result that was not cut off by a budget, an unresolved terminal
    probability (``1 - win - loss``) within
    ``_PRE_BATTLE_MAX_UNRESOLVED_PROBABILITY``, and the result's own win, loss,
    and catastrophic thresholds on the branches that did finish.
    """

    if not getattr(result, "complete", True) or getattr(result, "budget_exhaustion", None):
        return False
    fields = tuple(
        getattr(result, name, None)
        for name in (
            "win_probability",
            "loss_probability",
            "catastrophic_probability",
            "minimum_safe_win_probability",
            "maximum_safe_loss_probability",
            "maximum_safe_catastrophic_probability",
        )
    )
    # A projection with no probability evidence can never claim readiness.
    if any(value is None for value in fields):
        return False
    win, loss, catastrophic, min_win, max_loss, max_catastrophic = (float(value) for value in fields)
    unresolved = 1.0 - win - loss
    return bool(
        unresolved <= _PRE_BATTLE_MAX_UNRESOLVED_PROBABILITY
        and win >= min_win
        and loss <= max_loss
        and catastrophic <= max_catastrophic
    )


def _roster_battle_plan(
    checkpoint,
    members: tuple[TrainerReadinessMember, ...],
    per_party: dict[int, list[TrainerLineAssessment]],
    required_hp_ratio: float,
) -> tuple[tuple[tuple[int, int], ...], int, int, int | None]:
    """Assemble a role-based roster plan from independent bounded lines.

    The pre-battle adapter does not yet model the entire live party inside one
    search state. It can still establish the important campaign fact that
    each known opponent has at least one viable living answer. The returned
    plan preserves that evidence and leaves sequencing to the live battle
    planner.
    """

    trainer_party = tuple(getattr(checkpoint, "party", ()) or ())
    member_by_index = {member.party_index: member for member in members}
    plan: list[tuple[int, int]] = []
    for opponent_index, trainer_member in enumerate(trainer_party):
        options = []
        for party_index, lines in per_party.items():
            member = member_by_index.get(party_index)
            if member is None or member.current_hp / max(1, member.max_hp) < required_hp_ratio:
                continue
            matching = tuple(
                line
                for line in lines
                if line.opponent_species == trainer_member.species
                and line.opponent_level == trainer_member.level
                and _preparation_line_is_sufficient(line.result)
                and getattr(line.result, "active_faint_probability", 1.0) <= _PRE_BATTLE_MAX_ACTIVE_FAINT_PROBABILITY
            )
            if matching:
                best = max(
                    matching,
                    key=lambda line: (
                        line.result.win_probability,
                        -getattr(line.result, "active_faint_probability", 1.0),
                        -party_index,
                    ),
                )
                options.append((party_index, best))
        if options:
            party_index, _ = max(
                options,
                key=lambda item: (
                    item[1].result.win_probability,
                    -getattr(item[1].result, "active_faint_probability", 1.0),
                    -item[0],
                ),
            )
            plan.append((opponent_index, party_index))
    opening_party_index = next(
        (party_index for opponent_index, party_index in plan if opponent_index == 0),
        None,
    )
    return tuple(plan), len(plan), len(trainer_party), opening_party_index


def _stat_value(stats, name: str, default: int = 1) -> int:
    try:
        return max(1, int(getattr(stats, name)))
    except (AttributeError, TypeError, ValueError):
        return default


def _neutral_stats(species, level: int):
    """Return the low-end trainer stats used for a known level-only roster."""

    level = max(1, int(level))
    base = species.base_stats
    return SimpleNamespace(
        hp=max(1, ((2 * base.hp) * level) // 100 + 10 + level),
        attack=max(1, ((2 * base.attack) * level) // 100 + 5),
        defence=max(1, ((2 * base.defence) * level) // 100 + 5),
        speed=max(1, ((2 * base.speed) * level) // 100 + 5),
        special_attack=max(1, ((2 * base.special_attack) * level) // 100 + 5),
        special_defence=max(1, ((2 * base.special_defence) * level) // 100 + 5),
    )


def _damage_range(move, attacker, defender) -> tuple[int, int, int]:
    """Approximate Gen III damage while preserving type immunities."""

    power = int(getattr(move, "base_power", 0) or 0)
    if power <= 0:
        return 0, 0, 0
    power_low = power
    bounds = variable_damage.power_range(move, defender)
    if bounds is not None:
        power_low, power = bounds
    move_type = move.type
    ability_name = getattr(getattr(defender, "ability", None), "name", None)
    if (
        (ability_name == "Levitate" and getattr(move_type, "name", None) == "Ground")
        or (ability_name == "Volt Absorb" and getattr(move_type, "name", None) == "Electric")
        or (ability_name == "Water Absorb" and getattr(move_type, "name", None) == "Water")
        or (ability_name == "Flash Fire" and getattr(move_type, "name", None) == "Fire")
        or (ability_name == "Soundproof" and getattr(move, "is_sound_move", False))
    ):
        return 0, 0, 0
    effectiveness = 1.0
    for defender_type in defender.types:
        effectiveness *= move_type.get_effectiveness_against(defender_type)
    if effectiveness <= 0:
        return 0, 0, 0
    physical = bool(getattr(move_type, "is_physical", False))
    attack_stat = _stat_value(attacker.stats, "attack" if physical else "special_attack")
    defense_stat = _stat_value(defender.stats, "defence" if physical else "special_defence")
    level = max(1, int(getattr(attacker, "level", 1)))
    base = (((2 * level // 5 + 2) * power * attack_stat // defense_stat) // 50) + 2
    if move_type in attacker.types:
        base = (base * 3) // 2
    base = int(base * effectiveness)
    if base <= 0:
        return 0, 0, 0
    fixed = variable_damage.fixed_damage(move, attacker, defender)
    if fixed is not None:
        return fixed[0], fixed[1], fixed[1]
    minimum = max(1, (base * 85) // 100)
    if power_low != power:
        minimum = max(1, (base * power_low // power * 85) // 100)
    return minimum, max(minimum, base), max(minimum, base * 2)


def _search_move(move, attacker, defender, index: int) -> SearchMove:
    minimum, maximum, critical = _damage_range(move, attacker, defender)
    accuracy = max(0.0, min(1.0, float(getattr(move, "accuracy", 1.0))))
    return SearchMove(
        index=index,
        name=move.name,
        damage_min=minimum,
        damage_max=maximum,
        accuracy=accuracy,
        priority=int(getattr(move, "priority", 0) or 0),
        critical_damage_max=critical,
        critical_hit_chance=1 / 16,
        secondary_chance=max(0.0, min(1.0, float(getattr(move, "secondary_accuracy", 0.0) or 0.0))),
        secondary_effect=getattr(move, "effect", None),
        damage_stat=("special_attack" if getattr(getattr(move, "type", None), "kind", None) == "Special" else "attack"),
    )


def _trainer_battler(species_name: str, level: int):
    species = get_species_by_name(species_name)
    stats = _neutral_stats(species, level)
    return SimpleNamespace(
        species=species,
        level=max(1, int(level)),
        stats=stats,
        types=species.types,
        current_hp=stats.hp,
        total_hp=stats.hp,
        ability=species.abilities[0] if species.abilities else None,
    )


def _party_member_from_live(pokemon, party_index: int) -> TrainerReadinessMember:
    return TrainerReadinessMember(
        party_index=party_index,
        name=str(getattr(pokemon, "name", getattr(pokemon, "species", "party member"))),
        species=getattr(getattr(pokemon, "species", None), "name", "Unknown"),
        level=max(1, int(getattr(pokemon, "level", 1))),
        current_hp=max(0, int(getattr(pokemon, "current_hp", 0))),
        max_hp=max(1, int(getattr(pokemon, "total_hp", 1))),
        speed=_stat_value(getattr(pokemon, "stats", None), "speed"),
        moves=tuple(move for move in getattr(pokemon, "moves", ()) if move is not None and getattr(move, "pp", 0) > 0),
        stats=getattr(pokemon, "stats", None),
    )


def live_party_readiness_members(party: Iterable[object]) -> tuple[TrainerReadinessMember, ...]:
    """Normalize live party objects without exposing emulator objects to search."""

    result = []
    for index, pokemon in enumerate(party or ()):
        if getattr(pokemon, "is_egg", False) or getattr(pokemon, "current_hp", 0) <= 0:
            continue
        result.append(_party_member_from_live(pokemon, index))
    return tuple(result)


def live_storage_readiness_members(storage, *, excluded_box_numbers=frozenset()) -> tuple[TrainerReadinessMember, ...]:
    """Normalize readable PC Pokémon for hypothetical roster evaluation.

    Negative indexes keep PC candidates distinct from current party slots and
    make the resulting readiness record directly actionable by a PC planner.
    Storage reads are supplied by the caller so this evaluator never performs
    emulator I/O on its own.
    """

    from modules.nuzlocke.benching import active_level_cap

    cap = (
        active_level_cap()
    )  # a boxed member above the level cap is benched (owner, 2026-11-30): not a candidate until the cap allows it
    result = []
    for box in getattr(storage, "boxes", ()) or ():
        # A boxed Pokémon has no battle HP: it reads back at full health, so a dead Pokémon in the record box looks like a healthy
        # candidate (run 21 kept trying to withdraw its dead starter). ``excluded_box_numbers`` removes such boxes outright.
        if getattr(box, "number", None) in excluded_box_numbers:
            continue
        for slot in getattr(box, "slots", ()) or ():
            pokemon = getattr(slot, "pokemon", None)
            if pokemon is None or getattr(pokemon, "is_egg", False):
                continue
            try:
                member = _party_member_from_live(
                    pokemon,
                    -(int(box.number) * 30 + int(slot.slot_index) + 1),
                )
            except (AttributeError, RuntimeError, TypeError, ValueError):
                continue
            if cap is not None and member.level > cap:
                continue
            if member.current_hp > 0 and member.moves:
                result.append(member)
    return tuple(result)


def _run_search(state: SearchState, turns: int, nodes: int, seconds: float | None) -> SearchResult:
    """One bounded search of a matchup. Module level so a worker process can run it (it is also the in-process path)."""

    return Expectiminimax(
        SearchConfig(
            opponent_policy=OpponentPolicy.CONSERVATIVE,
            max_turns=turns,
            max_nodes=nodes,
            max_duration_seconds=seconds,
        )
    ).evaluate(state)


def _deeper_is_accepted(deeper: SearchResult) -> bool:
    """A deeper search replaces the short one only when it settled the line (or projected a sufficient one)."""

    category = getattr(deeper, "category", None)
    return category is SearchResultCategory.TERMINAL_COMPLETE or (
        category is SearchResultCategory.HORIZON_PROJECTION and _horizon_line_is_sufficient(deeper)
    )


def _needs_deepening(result: SearchResult) -> bool:
    return getattr(
        result, "category", None
    ) is SearchResultCategory.HORIZON_PROJECTION and not _horizon_line_is_sufficient(result)


def _search_pre_battle_line(
    state: SearchState, search_seconds: float | None, deep_budget: list | None = None, outcome: dict | None = None
) -> SearchResult:
    """Search one matchup, deepening once when the short horizon leaves it unresolved.

    ``outcome``, when given, receives ``cacheable=False`` when the assessment's remaining wall time cut the short search
    short or left no time to deepen, so a caller never remembers an answer a fresh search would not reproduce. A deeper
    search that ran out of its own slice IS remembered (as the short answer), and so is a denied deepening: repeating the
    deep search costs its whole slice again for the same result (an offline repeat of Lyle's assessment paid 6 s each time).
    """

    def not_cacheable() -> None:
        if outcome is not None:
            outcome["cacheable"] = False

    def run(turns: int, nodes: int, seconds: float | None) -> SearchResult:
        return _run_search(state, turns, nodes, seconds)

    started = time.monotonic()
    result = run(_PRE_BATTLE_SEARCH_TURNS, _PRE_BATTLE_SEARCH_NODES, search_seconds)
    if getattr(result, "budget_exhaustion", None) == "time":
        not_cacheable()
    category = getattr(result, "category", None)
    if category is not SearchResultCategory.HORIZON_PROJECTION or _horizon_line_is_sufficient(result):
        return result
    remaining = None if search_seconds is None else search_seconds - (time.monotonic() - started)
    if remaining is not None and remaining <= 0:
        not_cacheable()
        return result
    if deep_budget is not None:
        if deep_budget[0] <= 0:
            return result
        deep_budget[0] -= 1
    # A matchup the short search left entirely unresolved can burn the whole node budget for nothing (a Lv6 Marill
    # against a Lv5 starter: 20 s of deep search, still no terminal mass). The deep search is only worth a bounded
    # slice; a result it cannot finish in time is not accepted below anyway.
    deep_seconds = _PRE_BATTLE_DEEP_SECONDS if remaining is None else min(remaining, _PRE_BATTLE_DEEP_SECONDS)
    deeper = run(_PRE_BATTLE_DEEP_TURNS, _PRE_BATTLE_DEEP_NODES, deep_seconds)
    if _deeper_is_accepted(deeper):
        return deeper
    return result


# One matchup's search result depends only on the member's exact state, the foe and the experience reward, and it is the
# expensive part of an assessment (about 0.5-1.4 s each). Four identical Wurmples against six members cost 24 searches
# for 6 distinct answers, and any member's HP change used to repeat all of them (supervised run 8: the Aqua Grunt
# checkpoint assessed about 12 times at 2.4-5.6 s, Lyle at 25 s, while the bot stood still). A result cut short by the
# assessment's remaining wall time is never kept (see ``_search_pre_battle_line``).
_LINE_CACHE_LIMIT = 4096
_line_cache: dict = {}
line_cache_hits = 0


def _line_key(member: "TrainerReadinessMember", trainer_member, expected_exp) -> tuple | None:
    try:
        stats = (
            None if member.stats is None else tuple(int(getattr(member.stats, name, 0) or 0) for name in _STAT_NAMES)
        )
        return (
            member.party_index,
            member.species,
            member.level,
            member.current_hp,
            member.max_hp,
            member.speed,
            stats,
            tuple(str(getattr(getattr(learned, "move", None), "name", "")) for learned in member.moves),
            trainer_member.species,
            trainer_member.level,
            tuple(trainer_member.moves or ()),
            int(expected_exp or 0),
        )
    except (AttributeError, TypeError, ValueError):
        return None


def _cached_line_search(
    key, state: SearchState, search_seconds: float | None, deep_budget: list | None, memo: dict | None = None
) -> SearchResult:
    """One matchup's result, from this assessment's memo, the persistent cache, or a search.

    ``memo`` holds every result of the running assessment, including ones shaped by wall time or the deep-search
    allowance: identical foes get identical treatment within one assessment (Lyle's four Wurmples searched Shroomish four
    times at 2.3 s each). Only results independent of both enter the persistent cache.
    """

    global line_cache_hits
    if key is not None and memo is not None and key in memo:
        return memo[key]
    if key is not None and key in _line_cache:
        line_cache_hits += 1
        return _line_cache[key]
    outcome: dict = {}
    result = _search_pre_battle_line(state, search_seconds, deep_budget, outcome)
    if key is not None:
        if memo is not None:
            memo[key] = result
        if outcome.get("cacheable", True):
            if len(_line_cache) >= _LINE_CACHE_LIMIT:
                _line_cache.clear()
            _line_cache[key] = result
    return result


def _line_state(member: "TrainerReadinessMember", trainer_member, defender, expected_exp) -> SearchState | None:
    """The search root for one member against one foe slot, or ``None`` when either side has no usable move."""

    attacker_species = get_species_by_name(member.species)
    # The live object is not retained here, so calculate stats from its public values and conservative species
    # fallbacks. The adapter supplies exact stats through ``stats`` when it constructs this normalized member.
    attacker = SimpleNamespace(
        species=attacker_species,
        level=member.level,
        stats=member.stats or _neutral_stats(attacker_species, member.level),
        types=attacker_species.types,
        current_hp=member.current_hp,
        total_hp=member.max_hp,
    )
    player_moves = tuple(
        _search_move(learned.move, attacker, defender, index)
        for index, learned in enumerate(member.moves)
        if getattr(learned, "move", None) is not None
    )
    opponent_moves = tuple(
        _search_move(get_move_by_name(move_name), defender, attacker, index)
        for index, move_name in enumerate(trainer_member.moves)
    )
    if not player_moves or not opponent_moves:
        return None
    return SearchState(
        member.current_hp,
        member.max_hp,
        defender.current_hp,
        defender.total_hp,
        player_moves,
        opponent_moves,
        member.speed,
        defender.stats.speed,
        player_party_index=member.party_index,
        experience_reward=int(expected_exp or 0),
        battle_objective="defeat",
        campaign_owned=True,
    )


# The race ratio at which a one-on-one is even, and how sharply the win probability moves around it. Fitted on 12 matchups (five Kanto early-game
# species at several levels against Brock's Geodude and Onix, neutral stats) whose searches finished. In that sample the estimate misses the
# finished win probability by 0.025 on average and 0.09 at most (the fit is in-sample, one boss, so treat it as a ranking aid).
_RACE_EVEN_RATIO = 0.95
_RACE_SHARPNESS = 8.5


def damage_race_estimate(state: SearchState) -> float | None:
    """A win-probability estimate from a damage race, for a matchup whose search did not finish (no items, no switching, no status).

    Each side's best attack (mean roll times accuracy) gives the turns it needs to knock the other out; the ratio of the foe's turns to ours,
    through a logistic centred where the race is even. It is an estimate for ranking and reporting, never a safety proof: the search's own
    result is authoritative when it finished, and a lead that leans on Potions is judged here without them.
    """

    def best(moves) -> float:
        return max(((m.damage_min + m.damage_max) / 2 * m.accuracy for m in moves), default=0.0)

    mine, theirs = best(state.player_moves), best(state.opponent_moves)
    if mine <= 0:
        return 0.0
    if theirs <= 0:
        return 1.0
    ratio = (state.player_hp / theirs) / (state.opponent_hp / mine) if state.opponent_hp > 0 else math.inf
    if ratio == math.inf:
        return 1.0
    return 1.0 / (1.0 + math.exp(-_RACE_SHARPNESS * (ratio - _RACE_EVEN_RATIO)))


def warm_worker() -> bool:
    """Do nothing in a worker process; unpickling this reference imports the module there, so the first real job is not slow."""

    return True


def _prefetch_lines_parallel(executor, checkpoint, members, expected_exp, deadline, memo: dict) -> None:
    """Search every distinct, not yet known matchup of an assessment on worker processes, and fill ``memo`` with the results.

    It reproduces the sequential path's answers: every line's short search runs at once, and the deeper search is granted
    in the same order and with the same allowance (``_PRE_BATTLE_DEEP_SEARCHES_PER_ASSESSMENT``) as ``_search_pre_battle_line``
    would, but each deep search starts as soon as its own short search is known instead of after every earlier line has
    finished. The wall time is that of the longest chain (one short plus at most one deep search), not the sum.

    The sequential loop that follows then finds each line in the memo. Anything that cannot be prefetched (a pool that fails,
    a job that does not finish before the deadline, a line without a key) is left for that loop, which keeps its own budget
    handling, so this never changes what an assessment reports, only how long it takes.
    """

    def remaining() -> float | None:
        return None if deadline is None else deadline - time.monotonic()

    entries: list = []  # (key, state, short future)
    for trainer_member in getattr(checkpoint, "party", ()):
        try:
            defender = _trainer_battler(trainer_member.species, trainer_member.level)
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            continue
        for member in members:
            key = _line_key(member, trainer_member, expected_exp)
            if key is None or key in memo or key in _line_cache or any(entry[0] == key for entry in entries):
                continue
            seconds = remaining()
            if seconds is not None and seconds <= 0:
                break
            try:
                state = _line_state(member, trainer_member, defender, expected_exp)
                if state is None:
                    continue
                future = executor.submit(
                    _run_search, state, _PRE_BATTLE_SEARCH_TURNS, _PRE_BATTLE_SEARCH_NODES, seconds
                )
            except Exception:  # a broken pool must not fail the assessment: the sequential loop searches the rest
                break
            entries.append((key, state, future))

    def wait_for(future):
        left = remaining()
        return future.result(timeout=None if left is None else max(0.0, left))

    deep_left = _PRE_BATTLE_DEEP_SEARCHES_PER_ASSESSMENT
    staged: list = []  # (key, short result, deep future or None, cacheable)
    for key, state, future in entries:
        try:
            short = wait_for(future)
        except Exception:  # unfinished or failed: left to the sequential loop
            future.cancel()
            continue
        cacheable = getattr(short, "budget_exhaustion", None) != "time"
        deep_future = None
        if _needs_deepening(short):
            left = remaining()
            if left is not None and left <= 0:
                cacheable = False
            elif deep_left > 0:
                deep_left -= 1
                deep_seconds = _PRE_BATTLE_DEEP_SECONDS if left is None else min(left, _PRE_BATTLE_DEEP_SECONDS)
                try:
                    deep_future = executor.submit(
                        _run_search, state, _PRE_BATTLE_DEEP_TURNS, _PRE_BATTLE_DEEP_NODES, deep_seconds
                    )
                except Exception:
                    deep_future = None
        staged.append((key, short, deep_future, cacheable))
    for key, short, deep_future, cacheable in staged:
        result = short
        if deep_future is not None:
            try:
                deeper = wait_for(deep_future)
            except Exception:
                deep_future.cancel()
                cacheable = False  # the deep search did not report in time: do not remember a short-only answer
            else:
                if _deeper_is_accepted(deeper):
                    result = deeper
        memo[key] = result
        if cacheable:
            if len(_line_cache) >= _LINE_CACHE_LIMIT:
                _line_cache.clear()
            _line_cache[key] = result


def assess_trainer_checkpoint(
    checkpoint,
    party: Iterable[object] | Iterable[TrainerReadinessMember],
    *,
    expected_exp: int | None = None,
    pc_candidates: Iterable[TrainerReadinessMember] = (),
    required_hp_ratio: float = 0.5,
    time_budget_seconds: float | None = None,
    line_executor=None,
) -> BattleReadiness:
    """The assessment of the party, and, when it is not ready and the PC holds usable members, whether a roster change would make it ready.

    The party alone is judged first (``_assess_trainer_checkpoint_party``). A boxed Pokémon used to count only as a single replacement lead, and
    only when no party member was safe by itself; a party that was not ready but would be with one or two boxed members in the plan was
    never offered the swap. The whole roster (party plus the boxed members that are allowed to fight) is assessed the same way, and when its
    plan is ready and names boxed members, the answer is ``prepare`` with a roster change for the first of them: the controller withdraws it at
    the Center PC (``execute_trainer_roster_preparation``), the assessment is asked again, and the next swap follows if one is still needed.
    """

    result = _assess_trainer_checkpoint_party(
        checkpoint,
        party,
        expected_exp=expected_exp,
        pc_candidates=pc_candidates,
        required_hp_ratio=required_hp_ratio,
        time_budget_seconds=time_budget_seconds,
        line_executor=line_executor,
    )
    pc_members = tuple(pc_candidates or ())
    if (
        result.status is BattleReadinessStatus.READY
        or not pc_members
        or result.roster_action == "withdraw_pc_candidate"
    ):
        return result
    members = tuple(party or ())
    if members and not isinstance(members[0], TrainerReadinessMember):
        members = live_party_readiness_members(members)
    try:
        whole = _assess_trainer_checkpoint_party(
            checkpoint,
            members + pc_members,
            expected_exp=expected_exp,
            pc_candidates=(),
            required_hp_ratio=required_hp_ratio,
            time_budget_seconds=time_budget_seconds,
            line_executor=line_executor,
        )
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return result
    if whole.status is not BattleReadinessStatus.READY:
        return result
    boxed = [index for _opponent, index in (whole.roster_plan or ()) if isinstance(index, int) and index < 0]
    if not boxed:
        return result
    first = max(set(boxed), key=lambda index: (boxed.count(index), index))  # the boxed member the plan leans on most
    names = {member.party_index: member.name for member in pc_members}
    return replace(
        result,
        status=BattleReadinessStatus.PREPARE,
        lead_source="pc",
        roster_action="withdraw_pc_candidate",
        lead_party_index=first,
        lead_name=names.get(first),
        reason=(
            f"the party alone has no ready line, but with {', '.join(str(names.get(i)) for i in sorted(set(boxed), reverse=True))} from the PC the "
            f"roster plan covers {whole.roster_covered_opponents}/{whole.roster_opponent_count} known opposing slots; withdrawing {names.get(first)} first"
        ),
    )


def _assess_trainer_checkpoint_party(
    checkpoint,
    party: Iterable[object] | Iterable[TrainerReadinessMember],
    *,
    expected_exp: int | None = None,
    pc_candidates: Iterable[TrainerReadinessMember] = (),
    required_hp_ratio: float = 0.5,
    time_budget_seconds: float | None = None,
    line_executor=None,
) -> BattleReadiness:
    """Assess whether the living roster has a safe checkpoint plan.

    ``line_executor`` (a process pool) searches the distinct matchups in parallel before the sequential assembly below, so
    the wall time is that of the longest matchup and the emulator thread is not competed with.

    ``time_budget_seconds`` bounds the wall-clock cost of the whole party
    assessment. When it is spent, the result is ``UNKNOWN`` and says so; a
    partially assessed roster is never reported as ready. The default
    (``None``) is unbounded, which preserves the behavior of the campaign gate.

    A single robust carry remains a valid plan, but it is no longer required.
    When different living party members cover different opposing slots, the
    result records that roster plan and lets the live expectiminimax battle
    planner resolve the actual switch sequence.
    """

    checkpoint_id = getattr(checkpoint, "checkpoint_id", None)
    if expected_exp is None:
        try:
            expected_exp = sum(
                int(get_species_by_name(member.species).base_experience_yield) * int(member.level) // 7
                for member in getattr(checkpoint, "party", ())
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            expected_exp = None
    members = tuple(party or ())
    if members and not isinstance(members[0], TrainerReadinessMember):
        members = live_party_readiness_members(members)
    pc_members = tuple(pc_candidates or ())
    if not members and not pc_members:
        return BattleReadiness(
            checkpoint_id,
            BattleReadinessStatus.UNKNOWN,
            expected_exp=expected_exp,
            reason="no living party member is available for the trainer checkpoint",
        )

    lines: list[TrainerLineAssessment] = []
    per_party: dict[int, list[TrainerLineAssessment]] = {member.party_index: [] for member in members}
    deadline = None if time_budget_seconds is None else time.monotonic() + float(time_budget_seconds)
    deep_budget = [_PRE_BATTLE_DEEP_SEARCHES_PER_ASSESSMENT]
    line_memo: dict = {}
    if line_executor is not None:
        _prefetch_lines_parallel(line_executor, checkpoint, members, expected_exp, deadline, line_memo)
    budget_spent = False
    for trainer_member in getattr(checkpoint, "party", ()):
        if budget_spent:
            break
        try:
            defender = _trainer_battler(trainer_member.species, trainer_member.level)
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            continue
        for member in members:
            search_seconds = None
            if deadline is not None:
                search_seconds = deadline - time.monotonic()
                if search_seconds <= 0:
                    budget_spent = True
                    break
            try:
                state = _line_state(member, trainer_member, defender, expected_exp)
                if state is None:
                    continue
                result = _cached_line_search(
                    _line_key(member, trainer_member, expected_exp),
                    state,
                    search_seconds,
                    deep_budget,
                    line_memo,
                )
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                continue
            unfinished = getattr(getattr(result, "category", None), "value", None) != "terminal_complete"
            assessment = TrainerLineAssessment(
                member.party_index,
                trainer_member.species,
                trainer_member.level,
                result,
                damage_race_estimate(state) if unfinished else None,
            )
            per_party[member.party_index].append(assessment)
            lines.append(assessment)

    if budget_spent:
        return BattleReadiness(
            checkpoint_id,
            BattleReadinessStatus.UNKNOWN,
            expected_exp=expected_exp,
            reason=(
                f"readiness assessment exceeded its {float(time_budget_seconds):.1f}s time budget; "
                "no ready line was established"
            ),
        )

    trainer_count = len(getattr(checkpoint, "party", ()))
    lead_assessments = tuple(
        _lead_assessment(
            next(member for member in members if member.party_index == party_index),
            tuple(member_lines),
            trainer_count,
            required_hp_ratio,
        )
        for party_index, member_lines in per_party.items()
    )
    safe_leads = tuple(assessment for assessment in lead_assessments if assessment.safe)
    best_lead = max(lead_assessments, key=lambda assessment: assessment.rank, default=None)
    roster_plan, roster_covered, roster_opponent_count, roster_opening = _roster_battle_plan(
        checkpoint,
        members,
        per_party,
        required_hp_ratio,
    )
    roster_ready = roster_opponent_count > 0 and roster_covered == roster_opponent_count and roster_opening is not None

    # When no party member is safe, evaluate explicitly supplied PC candidates
    # as a second roster tier.  The caller decides whether a PC transaction is
    # executable; this function only identifies the best candidate and keeps
    # that recommendation separate from current-party readiness.
    pc_leads: tuple[TrainerLeadAssessment, ...] = ()
    if not safe_leads and pc_members:
        pc_per_party: dict[int, list[TrainerLineAssessment]] = {member.party_index: [] for member in pc_members}
        for trainer_member in getattr(checkpoint, "party", ()):
            try:
                defender = _trainer_battler(trainer_member.species, trainer_member.level)
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                continue
            for member in pc_members:
                try:
                    attacker_species = get_species_by_name(member.species)
                    attacker = SimpleNamespace(
                        species=attacker_species,
                        level=member.level,
                        stats=member.stats or _neutral_stats(attacker_species, member.level),
                        types=attacker_species.types,
                        current_hp=member.current_hp,
                        total_hp=member.max_hp,
                    )
                    player_moves = tuple(
                        _search_move(learned.move, attacker, defender, index)
                        for index, learned in enumerate(member.moves)
                        if getattr(learned, "move", None) is not None
                    )
                    opponent_moves = tuple(
                        _search_move(get_move_by_name(move_name), defender, attacker, index)
                        for index, move_name in enumerate(trainer_member.moves)
                    )
                    if not player_moves or not opponent_moves:
                        continue
                    result = Expectiminimax(
                        SearchConfig(
                            opponent_policy=OpponentPolicy.CONSERVATIVE,
                            max_turns=_PRE_BATTLE_SEARCH_TURNS,
                            max_nodes=_PRE_BATTLE_SEARCH_NODES,
                            max_duration_seconds=None,
                        )
                    ).evaluate(
                        SearchState(
                            member.current_hp,
                            member.max_hp,
                            defender.current_hp,
                            defender.total_hp,
                            player_moves,
                            opponent_moves,
                            member.speed,
                            defender.stats.speed,
                            player_party_index=member.party_index,
                            experience_reward=int(expected_exp or 0),
                        )
                    )
                except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                    continue
                pc_per_party[member.party_index].append(
                    TrainerLineAssessment(member.party_index, trainer_member.species, trainer_member.level, result)
                )
        pc_leads = tuple(
            TrainerLeadAssessment(
                member.party_index,
                member.name,
                "pc",
                tuple(pc_per_party[member.party_index]),
                trainer_count > 0 and len(pc_per_party[member.party_index]) == trainer_count,
                trainer_count > 0
                and len(pc_per_party[member.party_index]) == trainer_count
                and member.current_hp / max(1, member.max_hp) >= required_hp_ratio
                and all(
                    _preparation_line_is_sufficient(line.result)
                    and getattr(line.result, "active_faint_probability", 1.0)
                    <= _PRE_BATTLE_MAX_ACTIVE_FAINT_PROBABILITY
                    for line in pc_per_party[member.party_index]
                ),
                min((line.result.win_probability for line in pc_per_party[member.party_index]), default=0.0),
                max(
                    (
                        getattr(line.result, "active_faint_probability", line.result.catastrophic_probability)
                        for line in pc_per_party[member.party_index]
                    ),
                    default=1.0,
                ),
                pc_per_party[member.party_index][0].result.action_name if pc_per_party[member.party_index] else None,
            )
            for member in pc_members
        )
        safe_pc = tuple(assessment for assessment in pc_leads if assessment.safe)
        if safe_pc:
            best_lead = max(safe_pc, key=lambda assessment: assessment.rank)

    if roster_ready:
        opening_member = next(
            (member for member in members if member.party_index == roster_opening),
            None,
        )
        opening_lines = tuple(per_party.get(roster_opening, ()))
        opening_result = next(
            (
                line.result
                for line in opening_lines
                if line.opponent_species == getattr(getattr(checkpoint, "party", ())[0], "species", None)
                and line.opponent_level == getattr(getattr(checkpoint, "party", ())[0], "level", None)
            ),
            None,
        )
        planned_results = tuple(
            line.result
            for opponent_index, party_index in roster_plan
            for line in per_party.get(party_index, ())
            if opponent_index < roster_opponent_count
            and line.opponent_species == getattr(getattr(checkpoint, "party", ())[opponent_index], "species", None)
            and line.opponent_level == getattr(getattr(checkpoint, "party", ())[opponent_index], "level", None)
        )
        status = BattleReadinessStatus.READY
        lead_source = "party"
        roster_action = "use_party_roster_plan"
        reason = (
            f"roster plan covers {roster_covered}/{roster_opponent_count} known opposing slots "
            "without requiring one Pokémon to solo the checkpoint"
        )
        best_result = opening_result or (planned_results[0] if planned_results else None)
        selected_party_index = roster_opening
        selected_name = opening_member.name if opening_member is not None else None
        selected_win = established_search_probability(best_result, "win_probability")
        selected_faint = established_search_probability(best_result, "active_faint_probability")
        selected_action = getattr(best_result, "action_name", None)
    elif best_lead is None:
        status = BattleReadinessStatus.UNKNOWN
        reason = "trainer or party move facts were incomplete"
        best_result = None
        lead_source = "party"
        roster_action = None
        selected_party_index = None
        selected_name = None
        selected_win = None
        selected_faint = None
        selected_action = None
    else:
        # A PC lead may be tactically safe, but it is not available until the
        # roster change is executed. Keep the campaign out of the trainer
        # sight line until that transaction is complete.
        status = (
            BattleReadinessStatus.PREPARE
            if best_lead.source == "pc" or not best_lead.safe
            else BattleReadinessStatus.READY
        )
        lead_source = best_lead.source
        roster_action = "use_party_lead" if lead_source == "party" else "withdraw_pc_candidate"
        if best_lead.safe and best_lead.source == "party":
            reason = f"{best_lead.source} lead {best_lead.name} has a robust line through the known trainer roster"
        elif best_lead.safe and best_lead.source == "pc":
            reason = f"PC lead {best_lead.name} is safe but requires a roster change before engagement"
        else:
            reason = "no available lead has a robust line through the known trainer roster"
        best_result = best_lead.lines[0].result if best_lead.lines else None
        selected_party_index = best_lead.party_index
        selected_name = best_lead.name
        selected_win = established_search_probability(best_result, "win_probability")
        selected_faint = established_search_probability(best_result, "active_faint_probability")
        selected_action = best_lead.recommended_action
    return BattleReadiness(
        checkpoint_id,
        status,
        selected_win,
        selected_faint,
        selected_action,
        required_hp_ratio,
        expected_exp,
        reason,
        best_result,
        selected_party_index,
        selected_name,
        lead_source,
        lead_assessments + pc_leads,
        roster_action,
        active_faint_probability=(
            established_search_probability(best_result, "active_faint_probability") if best_result is not None else None
        ),
        party_wipe_probability=(
            established_search_probability(best_result, "party_wipe_probability") if best_result is not None else None
        ),
        run_loss_probability=(
            established_search_probability(best_result, "run_loss_probability") if best_result is not None else None
        ),
        roster_plan=roster_plan,
        roster_covered_opponents=roster_covered,
        roster_opponent_count=roster_opponent_count,
        double_battle=getattr(checkpoint, "double_battle", None),
        partner_party_index=(
            choose_double_battle_partner(lead_assessments, selected_party_index)
            if getattr(checkpoint, "double_battle", None)
            else None
        ),
    )


def choose_double_battle_partner(assessments, lead_party_index) -> int | None:
    """The party member that should stand beside the lead in a two-on-two battle, or ``None``.

    A double battle sends out two members at once and both face the foes' joint response, so the partner is the
    best-ranked *other* party member (safe lines first, then full coverage, win probability and the lowest
    faint risk, as for the lead itself).  A member whose own assessment is unsafe is still allowed only when
    nothing safe exists, because the in-battle planner re-checks every turn and replaces a slot that cannot
    survive.  PC candidates are never partners.
    """

    candidates = [
        assessment
        for assessment in assessments
        if getattr(assessment, "source", "party") == "party"
        and isinstance(getattr(assessment, "party_index", None), int)
        and assessment.party_index >= 0
        and assessment.party_index != lead_party_index
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda assessment: assessment.rank).party_index


_LIVE_ASSESSMENT_CACHE_LIMIT = 256


def _assessment_is_final(result) -> bool:
    """A pending or superseded assessment is not an answer and must never be cached."""

    return str(getattr(result, "reason", "") or "") not in (PENDING_REASON, SUPERSEDED_REASON)


_live_assessment_cache = ContractCache(
    "live_trainer_assessment", limit=_LIVE_ASSESSMENT_CACHE_LIMIT, is_final=_assessment_is_final
)

# A search cut short by its time budget is not a settled answer, so it never enters the cache above. It is still a fact:
# "no ready line within B seconds for exactly this party and trainer". Asking again with the same or a smaller budget
# cannot do better, so repeating it only repeated the stall (supervised run 3 paid the same 24 s evaluation five times
# for two unchanged parties). A larger budget misses and searches again.
_BUDGET_LIMITED_CACHE_LIMIT = 256
_budget_limited_cache: dict = {}  # key -> (budget_seconds, result)
budget_limited_hits = 0


def _is_budget_limited(result) -> bool:
    return "time budget" in str(getattr(result, "reason", "") or "")


def cached_assessment(key, budget_seconds: float | None):
    """A settled answer, or a budget-limited one that a search with ``budget_seconds`` could not improve on."""

    global budget_limited_hits
    if key is None:
        return None
    if key in _live_assessment_cache:
        return _live_assessment_cache[key]
    entry = _budget_limited_cache.get(key)
    if entry is not None and budget_seconds is not None and budget_seconds <= entry[0]:
        budget_limited_hits += 1
        return entry[1]
    return None


def remember_assessment(key, result, budget_seconds: float | None) -> None:
    """Keep a settled answer, or a budget-limited one together with the budget that produced it."""

    if key is None:
        return
    if _is_budget_limited(result):
        if budget_seconds is None:
            return
        if len(_budget_limited_cache) >= _BUDGET_LIMITED_CACHE_LIMIT:
            _budget_limited_cache.clear()
        previous = _budget_limited_cache.get(key)
        if previous is None or budget_seconds > previous[0]:
            _budget_limited_cache[key] = (float(budget_seconds), result)
        return
    if len(_live_assessment_cache) >= _LIVE_ASSESSMENT_CACHE_LIMIT:
        _live_assessment_cache.clear()
    _live_assessment_cache[key] = result


def clear_live_assessment_cache() -> None:
    _live_assessment_cache.clear()
    _line_cache.clear()


def _live_assessment_key(checkpoint, members, expected_exp, required_hp_ratio, pc_members=()):
    """Identify a live assessment by everything the search reads from the party.

    The readiness search is expensive (seconds to minutes with several
    candidates) and callers re-ask it for the same trainer and the same party
    every round. The key includes each member's exact current HP: the win and
    faint probabilities depend on it, and an earlier version that keyed on a
    half-HP band returned a stale "prepare" computed while the party was hurt
    after it had healed (live run 19, which then escalated preparation until the
    level cap blocked the run). Repeat asks within one unchanged party state
    still hit the cache.
    """

    try:
        party_key = tuple(
            (
                member.species,
                member.level,
                member.max_hp,
                member.speed,
                tuple(sorted(str(getattr(getattr(move, "move", None), "name", "")) for move in member.moves)),
                member.current_hp,
                tuple(
                    int(getattr(member.stats, name, 0) or 0)
                    for name in ("hp", "attack", "defence", "speed", "special_attack", "special_defence")
                ),
            )
            for member in members
        )
        checkpoint_key = (
            getattr(checkpoint, "checkpoint_id", None),
            tuple(
                (getattr(p, "species", None), getattr(p, "level", None), tuple(getattr(p, "moves", ()) or ()))
                for p in getattr(checkpoint, "party", ()) or ()
            ),
        )
        # PC candidates are search inputs too: an assessment that offers a boxed Pokémon as a lead is a different question.
        pc_key = tuple(
            (
                member.party_index,
                member.species,
                member.level,
                member.max_hp,
                member.current_hp,
                tuple(sorted(str(getattr(getattr(move, "move", None), "name", "")) for move in member.moves)),
            )
            for member in pc_members
        )
        return (checkpoint_key, party_key, expected_exp, round(float(required_hp_ratio), 4), pc_key)
    except (AttributeError, TypeError, ValueError):
        return None


_last_assessment_key: dict = {}


def describe_key_change(previous, current) -> list[str]:
    """What differs between two live assessment keys (``_live_assessment_key``), in words; ``[]`` when they are equal.

    Live run 54 assessed one trainer three times in 45 s at 13-16 s each and the log could not say why the cache missed. The key is
    ``(checkpoint, party, expected_exp, required_hp_ratio, pc)``; the party is an ordered tuple of
    ``(species, level, max_hp, speed, moves, current_hp, stats)`` per member.
    """

    if previous is None or current is None or previous == current:
        return []
    changes: list[str] = []
    prev_checkpoint, prev_party, prev_exp, prev_ratio, prev_pc = previous
    checkpoint, party, expected_exp, ratio, pc = current
    if prev_checkpoint != checkpoint:
        changes.append("checkpoint roster")
    if len(prev_party) != len(party):
        changes.append(f"party size {len(prev_party)}->{len(party)}")
    else:
        names = ("species", "level", "max_hp", "speed", "moves", "current_hp", "stats")
        for index, (before, after) in enumerate(zip(prev_party, party)):
            if before == after:
                continue
            for name, old, new in zip(names, before, after):
                if old != new:
                    changes.append(f"slot{index} {after[0]} {name} {old}->{new}")
    if prev_exp != expected_exp:
        changes.append(f"expected_exp {prev_exp}->{expected_exp}")
    if prev_ratio != ratio:
        changes.append(f"required_hp_ratio {prev_ratio}->{ratio}")
    if prev_pc != pc:
        changes.append("pc candidates")
    return changes


def _report_recompute(checkpoint, key) -> None:
    """Say, always, why a live assessment is about to be recomputed for a checkpoint that was assessed before."""

    checkpoint_id = getattr(checkpoint, "checkpoint_id", None)
    previous = _last_assessment_key.get(checkpoint_id)
    _last_assessment_key[checkpoint_id] = key
    changes = describe_key_change(previous, key)
    if not changes:
        return
    try:
        from modules.console import print_always

        print_always(lambda: f"CAMPAIGN_ASSESSMENT_RECOMPUTE: checkpoint={checkpoint_id!r} changed={changes[:8]!r}")
    except Exception:  # a diagnostic must never fail an assessment
        pass


# The readiness search is pure Python and takes seconds to minutes (run 33: a 229 s controller step; run 34: 24 s
# steps repeated for six trainers). With ``BACKGROUND_ASSESSMENT`` on (the live campaign turns it on at startup) a live
# assessment runs on one worker thread and the caller gets an explicit UNKNOWN "calculation pending" result until it
# is done, so the frame loop keeps running instead of freezing. Settled results enter the same cache as before.
BACKGROUND_ASSESSMENT = False
BACKGROUND_ASSESSMENT_SECONDS = 150.0
PENDING_REASON = "readiness assessment calculation pending"
SUPERSEDED_REASON = "readiness assessment superseded by a newer party state"
_assessment_executor = None
# Where the background assessment sends its matchup searches. ``None`` (or a provider that returns ``None``) means the
# searches run on the assessment thread, as before. The campaign wires the source-evaluation pool here at startup.
_line_executor_provider = None


def set_line_executor_provider(provider) -> None:
    global _line_executor_provider
    _line_executor_provider = provider


def _line_executor():
    provider = _line_executor_provider
    if provider is None:
        return None
    try:
        return provider()
    except Exception:  # a pool that cannot start must never fail an assessment
        return None


_assessment_futures: dict = {}
_assessment_started: dict = {}  # key -> monotonic submit time, for the age of work still on the worker
# The newest requested key per checkpoint. Party HP is part of the key and changes every battle, so a queued
# assessment for an older party state is skipped instead of spending worker time on an answer nobody will read.
_assessment_latest: dict = {}


def _assessment_worker(key, checkpoint, members, expected_exp, required_hp_ratio, pc_members=()):
    from modules import search_telemetry
    from modules.stutter_trace import suppress_background_instrumentation

    if _assessment_latest.get(getattr(checkpoint, "checkpoint_id", None)) != key:
        return BattleReadiness(
            getattr(checkpoint, "checkpoint_id", None),
            BattleReadinessStatus.UNKNOWN,
            expected_exp=expected_exp,
            reason=SUPERSEDED_REASON,
        )
    wall_started, cpu_started = time.monotonic(), time.thread_time()
    with suppress_background_instrumentation():
        search_telemetry.begin()
        result = assess_trainer_checkpoint(
            checkpoint,
            members,
            expected_exp=expected_exp,
            pc_candidates=pc_members,
            required_hp_ratio=required_hp_ratio,
            time_budget_seconds=BACKGROUND_ASSESSMENT_SECONDS,
            line_executor=_line_executor(),
        )
    _report_assessment_timing(checkpoint, result, time.monotonic() - wall_started, time.thread_time() - cpu_started)
    return result


def _report_assessment_timing(checkpoint, result, wall_seconds: float, cpu_seconds: float) -> None:
    """Say how long an assessment took in wall time and in CPU time on its own thread.

    A wall time far above the CPU time means the worker was starved (the emulator thread holding the interpreter), not
    that the search was expensive. Supervised run 1 showed a pending assessment of 20 s that takes 0.6 s offline.
    """

    try:
        from modules.console import print_always

        print_always(
            lambda: (
                "BACKGROUND_ASSESSMENT_DONE: "
                f"checkpoint={getattr(checkpoint, 'checkpoint_id', None)!r} wall_s={wall_seconds:.2f} "
                f"cpu_s={cpu_seconds:.2f} status={getattr(getattr(result, 'status', None), 'value', None)!r}"
            )
        )
    except Exception:  # a timing record must never fail an assessment
        pass


_age_providers: list = []


def register_age_provider(provider) -> None:
    """Let another worker pool report how long its unfinished work has been running (for the watchdogs)."""

    if provider not in _age_providers:
        _age_providers.append(provider)


def background_assessment_age() -> float | None:
    """Wall seconds the oldest unfinished background assessment has been running, or ``None`` when none is.

    The assessment budget is wall time while the progress watchdogs run on game time, so an unthrottled run can burn the
    whole watchdog threshold in seconds of wall time while the worker is still inside its budget (supervised run 1).
    """

    now = time.monotonic()
    ages = [
        now - _assessment_started[key]
        for key, future in list(_assessment_futures.items())
        if key in _assessment_started and not future.done()
    ]
    for provider in list(_age_providers):
        try:
            extra = provider()
        except Exception:  # an age report must never raise
            extra = None
        if extra is not None:
            ages.append(extra)
    return max(ages) if ages else None


def _assess_in_background(key, checkpoint, members, expected_exp, required_hp_ratio, pc_members=()) -> BattleReadiness:
    global _assessment_executor
    from concurrent.futures import ThreadPoolExecutor

    future = _assessment_futures.get(key)
    if future is not None and future.done():
        _assessment_futures.pop(key, None)
        _assessment_started.pop(key, None)
        try:
            result = future.result()
        except Exception as error:  # a failed search is UNKNOWN, never a frame-loop exception
            return BattleReadiness(
                getattr(checkpoint, "checkpoint_id", None),
                BattleReadinessStatus.UNKNOWN,
                expected_exp=expected_exp,
                reason=f"readiness assessment failed: {type(error).__name__}: {error}",
            )
        reason = str(getattr(result, "reason", "") or "")
        # A budget-limited answer is cached too in background mode: an uncached one would be recomputed from scratch
        # on every refresh, an endless loop of full-length searches. It stays until the party key changes.
        if reason != SUPERSEDED_REASON:
            if len(_live_assessment_cache) >= _LIVE_ASSESSMENT_CACHE_LIMIT:
                _live_assessment_cache.clear()
            _live_assessment_cache[key] = result
        return result
    if future is None:
        if _assessment_executor is None:
            _assessment_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nuzbot-assessment")
        _assessment_latest[getattr(checkpoint, "checkpoint_id", None)] = key
        _assessment_started[key] = time.monotonic()
        _assessment_futures[key] = _assessment_executor.submit(
            _assessment_worker, key, checkpoint, members, expected_exp, required_hp_ratio, pc_members
        )
    return BattleReadiness(
        getattr(checkpoint, "checkpoint_id", None),
        BattleReadinessStatus.UNKNOWN,
        expected_exp=expected_exp,
        reason=PENDING_REASON,
    )


def live_members_with_exact_stats(party) -> list[TrainerReadinessMember]:
    """Living party members as search inputs, carrying each Pokémon's exact stats.

    Members above the level cap are benched (owner, 2026-11-30) and are not search inputs, so every readiness answer, source evaluation and boss
    assessment describes only the members that may actually fight.
    """

    from modules.nuzlocke.benching import active_level_cap, is_over_cap

    cap = active_level_cap()
    members = []
    for index, pokemon in enumerate(party or ()):
        if getattr(pokemon, "is_egg", False) or getattr(pokemon, "current_hp", 0) <= 0:
            continue
        if is_over_cap(pokemon, cap):
            continue
        member = _party_member_from_live(pokemon, index)
        members.append(
            TrainerReadinessMember(
                member.party_index,
                member.name,
                member.species,
                member.level,
                member.current_hp,
                member.max_hp,
                member.speed,
                member.moves,
                pokemon.stats,
            )
        )
    return members


_STAT_NAMES = ("hp", "attack", "defence", "speed", "special_attack", "special_defence")


def to_plain_member(member: TrainerReadinessMember) -> TrainerReadinessMember:
    """The same member with only picklable plain values: exact stats as a namespace, moves as (move, pp).

    The live objects reference emulator memory, so they cannot be sent to another process as they are.
    """

    stats = SimpleNamespace(**{name: _stat_value(member.stats, name) for name in _STAT_NAMES})
    moves = tuple(
        SimpleNamespace(move=learned.move, pp=getattr(learned, "pp", 1))
        for learned in member.moves
        if getattr(learned, "move", None) is not None
    )
    return TrainerReadinessMember(
        member.party_index,
        member.name,
        member.species,
        member.level,
        member.current_hp,
        member.max_hp,
        member.speed,
        moves,
        stats,
    )


def assess_plain_job(checkpoint, plain_members, expected_exp, required_hp_ratio, budget_seconds):
    """Process-pool entry point: one trainer-checkpoint assessment from plain inputs."""

    return assess_trainer_checkpoint(
        checkpoint,
        tuple(plain_members),
        expected_exp=expected_exp,
        required_hp_ratio=required_hp_ratio,
        time_budget_seconds=budget_seconds,
    )


def trainee_opening_indices(members, area_top_level, level_cap) -> frozenset[int]:
    """Party slots that sit under the reserve floor, i.e. members the bench should be raising (see ``training_reserve``)."""

    from modules.nuzlocke.training_reserve import reserve_floor

    levels = [int(member.level) for member in members]
    if not levels:
        return frozenset()
    floor = reserve_floor(max(levels), area_top_level, level_cap)
    if floor is None:
        return frozenset()
    return frozenset(member.party_index for member in members if int(member.level) < floor)


GUARANTEE_EPSILON = 1e-9


def _line_is_guaranteed(result) -> bool:
    """A completed search whose every branch (misses, critical hits, damage rolls) ends in a win and no run loss."""

    category = getattr(getattr(result, "category", None), "value", getattr(result, "category", None))
    if category != "terminal_complete" or not getattr(result, "complete", False):
        return False
    win = getattr(result, "win_probability", None)
    if win is None or win < 1.0 - GUARANTEE_EPSILON:
        return False
    for attribute in ("catastrophic_probability", "party_wipe_probability", "run_loss_probability"):
        value = getattr(result, attribute, None)
        if value is None or value > GUARANTEE_EPSILON:
            return False
    return True


# Block and Mean Look only stop the player's Pokémon from leaving. Each line is one member against one foe with no bench, so no line
# ever switches and the trap cannot change its outcome (Roxanne's Nosepass knows Block).
_SWITCH_ONLY_EFFECTS = frozenset({"MEAN_LOOK"})


def _only_restricts_switching(move_name: str) -> bool:
    try:
        effect = str(getattr(get_move_by_name(move_name), "effect", "") or "").upper().replace(" ", "_")
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return False
    return effect in _SWITCH_ONLY_EFFECTS


def guaranteed_win(readiness: BattleReadiness, checkpoint) -> tuple[bool, str]:
    """Whether the whole known roster is beaten on every searched branch, and why or why not (owner, 2026-11-22).

    A ready status is a tolerance, not a guarantee, and the headline win figure is one opening line, not the roster. This asks for more, and
    treats anything not established as "no": the plan gives every opposing slot its own party member (so no member's HP is spent twice),
    each of those lines is a complete search that wins on every branch with no party wipe or run loss, the fight is a single battle, and
    every move the roster knows is one the search simulates. A party that is only ready, not guaranteed, still needs the level floor.
    """

    if readiness.status is not BattleReadinessStatus.READY:
        return False, f"readiness is {readiness.status.value}"
    roster = tuple(getattr(checkpoint, "party", ()) or ())
    if not roster:
        return False, "no known opposing roster"
    if readiness.double_battle:
        return False, "a double battle is not covered by single-battle lines"
    from modules.nuzlocke.trainer_preparation import unmodelled_roster_moves

    unmodelled = tuple(name for name in unmodelled_roster_moves(checkpoint) if not _only_restricts_switching(name))
    if unmodelled:
        return False, f"the roster uses moves the search does not simulate: {', '.join(unmodelled)}"
    plan = tuple(readiness.roster_plan or ())
    opponents = [opponent for opponent, _member in plan]
    members = [member for _opponent, member in plan]
    if sorted(opponents) != list(range(len(roster))) or len(set(members)) != len(members):
        return False, "the roster plan does not give every opposing slot its own party member"
    by_member = {
        assessment.party_index: assessment for assessment in readiness.lead_assessments if assessment.source == "party"
    }
    for opponent_index, party_index in plan:
        foe = roster[opponent_index]
        assessment = by_member.get(party_index)
        lines = [
            line
            for line in (assessment.lines if assessment is not None else ())
            if line.opponent_species == getattr(foe, "species", None)
            and line.opponent_level == getattr(foe, "level", None)
        ]
        if not lines or not all(_line_is_guaranteed(line.result) for line in lines):
            return (
                False,
                f"the line for {getattr(foe, 'species', '?')} L{getattr(foe, 'level', '?')} is not a completed win on every branch",
            )
    return (
        True,
        f"every one of {len(roster)} opposing slots has its own member with a completed, win-on-every-branch line",
    )


def with_trainee_opening(readiness: BattleReadiness, checkpoint, members, trainee_slots) -> BattleReadiness:
    """Let a trainee open a mandatory fight when a stronger member is the plan's finisher (owner, 2026-11-22).

    Any mandatory fight may lead with a member that needs levels, whether Calvin or a gym leader, as long as the roster plan already has a
    finisher for the first opposing slot. The trainee takes part (its share of the experience) and the live battle hands the fight to the
    finisher before the foe acts. The plan's win and faint figures stay the finisher's, since those are the lines that were searched. Nothing
    changes for a double battle, for a result that is not a ready roster plan, or when no member below the floor qualifies.
    """

    if (
        readiness.status is not BattleReadinessStatus.READY
        or readiness.roster_action != "use_party_roster_plan"
        or readiness.double_battle
        or readiness.lead_party_index is None
        or readiness.lead_party_index < 0
    ):
        return readiness
    by_index = {member.party_index: member for member in members}
    finisher = by_index.get(readiness.lead_party_index)
    if finisher is None:
        return readiness
    required = readiness.required_hp_ratio or 0.0
    candidates = [
        member
        for member in members
        if member.party_index in trainee_slots
        and member.party_index != finisher.party_index
        and int(member.level) < int(finisher.level)
        and member.current_hp / max(1, member.max_hp) >= required
    ]
    if not candidates:
        return readiness
    trainee = min(candidates, key=lambda member: (int(member.level), member.party_index))
    if not _trainee_may_open(readiness, checkpoint, trainee):
        return readiness
    return replace(
        readiness,
        lead_party_index=trainee.party_index,
        lead_name=trainee.name,
        reason=(
            f"{readiness.reason}; trainee {trainee.name} (level {trainee.level}) opens and hands the fight to "
            f"{finisher.name} (level {finisher.level}), the plan's finisher"
        ),
    )


def _trainee_may_open(readiness: BattleReadiness, checkpoint, trainee: TrainerReadinessMember) -> bool:
    """The finisher's searched line must be a clean one and the first foe must not punish the trainee's swap-out.

    The same two gates the in-battle trainee lead applies (``NuzlockeLevelBalancing._trainee_first_lead``): the finisher's established
    faint risk is within its bar, and no Pursuit or trapping ability keeps the trainee in front. Anything unknown keeps the old lead.
    """

    try:
        from modules.battle_rotation_hazards import species_swap_out_hazards
        from modules.battle_strategies.nuzlocke_level_balancing import _EXP_TAG_FINISHER_MAX_FAINT
        from modules.pokemon import get_species_by_name

        faint = readiness.active_faint_probability
        if faint is None or faint > _EXP_TAG_FINISHER_MAX_FAINT:
            return False
        first = tuple(getattr(checkpoint, "party", ()) or ())[0]
        trainee_species = get_species_by_name(trainee.species)
        hazards = species_swap_out_hazards(
            get_species_by_name(first.species),
            int(first.level),
            leaving_types=trainee_species.types,
            leaving_ability=None,
        )
        return not hazards.blocks_swap_out
    except (AttributeError, ImportError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
        return False


def _live_trainee_slots(members) -> frozenset[int]:
    """The live party's under-floor slots, or none when the area or the level cap cannot be established (the old lead stands)."""

    try:
        from modules.battle_strategies.nuzlocke_level_balancing import _active_level_cap, _field_encounter_level_ceiling

        area_top = _field_encounter_level_ceiling()
        if area_top is None:
            return frozenset()
        return trainee_opening_indices(members, area_top, _active_level_cap())
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return frozenset()


# -- double battles: the opening pair is judged by the same joint planner the battle will use ---------------------------------------------

_double_check_cache: dict = {}
DOUBLE_BATTLE_MIN_HP_RATIO = 0.9
_DOUBLE_CHECK_CACHE_LIMIT = 256


def _double_battler(member: "TrainerReadinessMember"):
    """A party member in the shape the joint double-battle planner and the damage formula read."""

    species = get_species_by_name(member.species)
    return SimpleNamespace(
        name=member.name,
        species=species,
        level=member.level,
        stats=member.stats or _neutral_stats(species, member.level),
        types=species.types,
        ability=species.abilities[0] if species.abilities else None,
        party_index=member.party_index,
        current_hp=member.current_hp,
        total_hp=member.max_hp,
        moves=tuple(SimpleNamespace(move=learned.move, pp=getattr(learned, "pp", 1)) for learned in member.moves),
        disabled_move=None,
        disabled_turns_remaining=0,
        bide_turns_remaining=0,
        bide_damage=0,
        bide_damage_known=True,
    )


def _double_foe(trainer_member):
    """A roster Pokémon as the joint planner sees a live opponent: full HP, its known moves, level-and-species stats."""

    battler = _trainer_battler(trainer_member.species, trainer_member.level)
    battler.name = trainer_member.species
    battler.party_index = None
    battler.moves = tuple(
        SimpleNamespace(move=get_move_by_name(name), pp=10) for name in (getattr(trainer_member, "moves", ()) or ())
    )
    battler.disabled_move = None
    battler.disabled_turns_remaining = 0
    battler.bide_turns_remaining = 0
    battler.bide_damage = 0
    battler.bide_damage_known = True
    return battler


def _double_damage(move, attacker, defender, is_critical_hit=False):
    low, high, critical = _damage_range(move, attacker, defender)
    return SimpleNamespace(min=critical, max=critical) if is_critical_hit else SimpleNamespace(min=low, max=high)


def best_opening_pair(checkpoint, members, required_hp_ratio: float):
    """``(lead_index, partner_index, plan)`` for the pair of healthy members the joint planner likes best against the opening foes.

    ``plan`` is the planner's own ``DoublePlan`` (``plan.ok`` means no slot is lost to the foes' strongest focused response, bench
    switches included). Returns ``None`` when no pair can be evaluated at all (unknown moves, fewer than two healthy members).
    """

    from itertools import combinations

    from modules.battle_double_planner import plan_double_battle

    foes = tuple(getattr(checkpoint, "party", ()) or ())[:2]
    healthy = [m for m in members if m.current_hp / max(1, m.max_hp) >= required_hp_ratio and m.moves]
    if not foes or len(healthy) < 2:
        return None
    labels = ("left", "right")
    opponents = {labels[index]: _double_foe(foe) for index, foe in enumerate(foes)}
    best = None
    for first, second in combinations(healthy, 2):
        bench = [(m.party_index, _double_battler(m)) for m in healthy if m is not first and m is not second]
        plan = plan_double_battle(
            {0: _double_battler(first), 1: _double_battler(second)},
            opponents,
            bench=bench,
            damage=_double_damage,
        )
        if plan.rating is None:
            continue
        key = (plan.ok, plan.rating.key())
        if best is None or key > best[0]:
            best = (key, first.party_index, second.party_index, plan)
    return None if best is None else (best[1], best[2], best[3])


def with_double_battle_check(
    readiness: BattleReadiness, checkpoint, members, *, required_hp_ratio: float | None = None
) -> BattleReadiness:
    """A double battle is ready only when the opening pair survives the joint planner's worst case (owner, 2026-11-22: do not enter a
    battle the bot expects to lose).

    Live run 45 entered the Gina and Mia double battle with solo-line readiness, and the joint planner then found a slot it could not keep
    alive; the run ended in Manual mode. The same planner now judges every pair of healthy members before the fight: the best pair
    becomes the lead and partner, and when none keeps every slot alive the result is PREPARE, so the bot trains (or heals) instead of
    engaging. A pair that cannot be evaluated is UNKNOWN, never READY.
    """

    if readiness.status is not BattleReadinessStatus.READY or not readiness.double_battle:
        return readiness
    ratio = readiness.required_hp_ratio if required_hp_ratio is None else required_hp_ratio
    # The joint planner assumes both foes focus one slot with their strongest hits, so a double battle needs a party near full HP whatever
    # a single battle asks (run 45 entered with Torchic at 16/27 and lost the margin to Seedot's Bide).
    ratio = max(DOUBLE_BATTLE_MIN_HP_RATIO, 0.5 if ratio is None else ratio)
    if sum(1 for m in members if m.current_hp / max(1, m.max_hp) >= ratio and m.moves) < 2:
        # Healing fixes this: it is a preparation need, not an unknown.
        return replace(
            readiness,
            status=BattleReadinessStatus.PREPARE,
            reason=f"{readiness.reason}; fewer than two members are healthy enough to field a double-battle pair",
        )
    key = (
        getattr(checkpoint, "checkpoint_id", None),
        round(ratio, 3),
        tuple(
            (
                m.party_index,
                m.species,
                m.level,
                m.current_hp,
                m.max_hp,
                tuple(str(getattr(l.move, "name", "")) for l in m.moves),
            )
            for m in members
        ),
    )
    try:
        if key in _double_check_cache:
            found = _double_check_cache[key]
        else:
            found = best_opening_pair(checkpoint, members, ratio)
            if len(_double_check_cache) >= _DOUBLE_CHECK_CACHE_LIMIT:
                _double_check_cache.clear()
            _double_check_cache[key] = found
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        found = None
    if found is None:
        return replace(
            readiness,
            status=BattleReadinessStatus.UNKNOWN,
            reason=f"{readiness.reason}; the double battle's opening pair could not be evaluated by the joint planner",
        )
    lead, partner, plan = found
    foes = ", ".join(f"{m.species} L{m.level}" for m in tuple(getattr(checkpoint, "party", ()) or ())[:2])
    if plan.ok:
        names = {m.party_index: m.name for m in members}
        return replace(
            readiness,
            lead_party_index=lead,
            lead_name=names.get(lead, readiness.lead_name),
            partner_party_index=partner,
            reason=(
                f"{readiness.reason}; the joint double-battle planner keeps both slots alive against {foes} with "
                f"{names.get(lead)} and {names.get(partner)}"
            ),
        )
    return replace(
        readiness,
        status=BattleReadinessStatus.PREPARE,
        reason=(
            f"{readiness.reason}; but no opening pair keeps every slot alive against {foes} in the joint planner's worst case "
            f"({plan.stop_reason})"
        ),
    )


def assess_live_trainer_checkpoint(
    checkpoint,
    party,
    *,
    expected_exp: int | None = None,
    pc_candidates: Iterable[TrainerReadinessMember] = (),
    required_hp_ratio: float = 0.5,
    time_budget_seconds: float | None = None,
    assume_healed: bool = False,
) -> BattleReadiness:
    """The live assessment, with a trainee opening applied on top (the cached search itself is unchanged).

    ``assume_healed`` answers for the party as it stands after a Center (every living member at full HP): the question a preparation asks, and
    one whose cache key does not change with each fight's damage.
    """

    result = _assess_live_trainer_checkpoint(
        checkpoint,
        party,
        expected_exp=expected_exp,
        pc_candidates=pc_candidates,
        required_hp_ratio=required_hp_ratio,
        time_budget_seconds=time_budget_seconds,
        assume_healed=assume_healed,
    )
    if result.status is not BattleReadinessStatus.READY:
        return result
    members = live_party_readiness_members(party)
    if result.double_battle:
        return with_double_battle_check(result, checkpoint, members)
    return with_trainee_opening(result, checkpoint, members, _live_trainee_slots(members))


def _assess_live_trainer_checkpoint(
    checkpoint,
    party,
    *,
    expected_exp: int | None = None,
    pc_candidates: Iterable[TrainerReadinessMember] = (),
    required_hp_ratio: float = 0.5,
    time_budget_seconds: float | None = None,
    assume_healed: bool = False,
) -> BattleReadiness:
    """Build readiness facts from live party objects with their exact stats."""

    members = live_members_with_exact_stats(party)
    if assume_healed:
        members = [replace(member, current_hp=member.max_hp) for member in members]
    pc_members = tuple(pc_candidates or ())
    # PC candidates used to switch caching and the background worker OFF (``key = None``): with any Pokémon in a box, every readiness
    # refresh re-ran the whole search on the emulator thread (run 21: 20 frame stalls of 2.3-7.9 s). They are part of the key now.
    key = _live_assessment_key(checkpoint, members, expected_exp, required_hp_ratio, pc_members)
    if key is not None and key in _live_assessment_cache:
        return _live_assessment_cache[key]
    cached = cached_assessment(key, time_budget_seconds)
    if cached is not None:
        return cached
    if key is not None and key not in _assessment_futures:
        _report_recompute(checkpoint, key)
    if BACKGROUND_ASSESSMENT and key is not None and time_budget_seconds is None:
        return _assess_in_background(key, checkpoint, tuple(members), expected_exp, required_hp_ratio, pc_members)
    result = assess_trainer_checkpoint(
        checkpoint,
        tuple(members),
        expected_exp=expected_exp,
        pc_candidates=pc_members,
        required_hp_ratio=required_hp_ratio,
        time_budget_seconds=time_budget_seconds,
    )
    remember_assessment(key, result, time_budget_seconds)
    return result
