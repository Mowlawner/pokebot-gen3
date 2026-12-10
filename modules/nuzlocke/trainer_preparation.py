"""Pure trainer-source selection for campaign preparation.

This layer answers whether a trainer is useful preparation.  It does not send
inputs or predict a particular miss, critical hit, or secondary effect; those
remain the battle-readiness engine's stochastic branches.
"""

from __future__ import annotations

import time
import dataclasses
from dataclasses import dataclass

from modules.nuzlocke.experience import gen3_battle_experience_reward
from modules.nuzlocke.level_cap import experience_remaining_in_cap
from modules.trainer_readiness import assess_live_trainer_checkpoint
from modules.pokemon import get_species_by_name

# An optional trainer is a choice, so the party goes in healthy: below this HP ratio the readiness check says PREPARE and the bot heals at a
# Center first, instead of spending Potions mid-fight (owner, 2026-11-22: prefer Center healing). A mandatory trainer keeps the old 0.5.
OPTIONAL_SOURCE_HP_RATIO = 0.9
MANDATORY_SOURCE_HP_RATIO = 0.5
# A fight that needs no healing item: the pre-battle lines carry no items, so a READY line that wins this reliably never asks for one.
ITEM_FREE_MIN_WIN = 0.97
ITEM_FREE_MAX_FAINT = 0.02


@dataclass(frozen=True, slots=True)
class TrainerSource:
    trainer_id: str
    checkpoint: object
    distance: int = 0
    route_simplification: int = 0
    gym_trainer: bool = False
    mandatory: bool = False


@dataclass(frozen=True, slots=True)
class PreparationExpBudget:
    """EXP ledger used before a boss or an unavoidable trainer sequence."""

    target_level: int | None
    level_cap: int | None
    required_exp: int | None
    unavoidable_exp: int | None
    cap_headroom: int | None

    @property
    def remaining_deficit(self) -> int | None:
        if self.required_exp is None:
            return None
        return max(0, self.required_exp - self.unavoidable_exp)

    @property
    def mandatory_exp_is_legal(self) -> bool | None:
        if self.cap_headroom is None or self.unavoidable_exp is None:
            return None
        return self.cap_headroom >= self.unavoidable_exp


@dataclass(frozen=True, slots=True)
class TrainerSourceEvaluation:
    source: TrainerSource
    readiness: object | None
    projected_exp: int | None
    best_recipient: int | None
    recipient_headroom: int | None
    cap_safe: bool | None
    useful_exp: int
    selected: bool = False
    rejection_reason: str | None = None
    heal_first: bool = (
        False  # the line is proven for the healed party, but the party is not at the HP the fight demands yet
    )

    @property
    def win_probability(self) -> float:
        return float(getattr(self.readiness, "win_probability", 0.0) or 0.0)

    @property
    def catastrophic_probability(self) -> float:
        return float(getattr(self.readiness, "catastrophic_probability", 1.0) or 0.0)

    @property
    def safe(self) -> bool:
        return (
            getattr(getattr(self.readiness, "status", None), "value", None) == "ready"
            and self.cap_safe is not False
            and not self.heal_first
        )

    @property
    def item_free(self) -> bool:
        """The line is proven safe and wins reliably without a healing item (so the fight costs the party no Potion)."""

        return (
            self.safe
            and self.win_probability >= ITEM_FREE_MIN_WIN
            and float(getattr(self.readiness, "active_faint_probability", None) or 0.0) <= ITEM_FREE_MAX_FAINT
        )

    @property
    def rank(self) -> tuple:
        """Rank survivability, then a fight that costs no healing item, then utility before travel cost."""

        return (
            self.safe,
            self.item_free,
            self.win_probability,
            -self.catastrophic_probability,
            self.source.mandatory,
            self.source.route_simplification,
            self.source.gym_trainer,
            self.useful_exp,
            -self.source.distance,
            self.source.trainer_id,
        )


def projected_trainer_experience(checkpoint) -> int | None:
    """Return the total Gen III trainer reward for a verified roster."""

    total = 0
    try:
        for member in getattr(checkpoint, "party", ()):
            species = get_species_by_name(member.species)
            total += gen3_battle_experience_reward(
                species.base_experience_yield,
                int(member.level),
                trainer_battle=True,
            )
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return total


def _can_attack(pokemon) -> bool:
    """Whether the member knows a damaging move; a member whose moves cannot be read is given the benefit of the doubt (the old behaviour)."""

    moves = getattr(pokemon, "moves", None)
    if not moves:  # a real member always knows a move: none listed means the moves were not read
        return True
    try:
        known = [item.move for item in moves if item is not None and getattr(item, "move", None) is not None]
        # Bide (base power 1) and Nature Power (resolved from the terrain in battle) are attacks the planner models.
        return any(
            int(getattr(move, "base_power", 0) or 0) > 0
            or str(getattr(move, "effect", "") or "").upper() == "NATURE_POWER"
            for move in known
        )
    except (AttributeError, TypeError, ValueError):
        return True


def _cap_assignment(party, projected_exp: int, level_cap: int | None):
    """Who can absorb a trainer's experience below the cap.

    Only members that can attack count: a member with no damaging move can never win the fight, so the experience of the win goes to the members
    that do (run 101632: Seedot, Lv11 with Bide, Growth and Harden, held most of the party's headroom while five attackers stood at Lv15; the
    gym trainer was approved as cap-safe and Taillow and Mudkip both ended at Lv16 before the Roxanne fight).
    """

    if level_cap is None:
        return None, None, None
    candidates = []
    for index, pokemon in enumerate(party or ()):
        if getattr(pokemon, "is_egg", False) or getattr(pokemon, "current_hp", 0) <= 0:
            continue
        if not _can_attack(pokemon):
            continue
        headroom = experience_remaining_in_cap(pokemon, level_cap)
        if headroom is None:
            return None, None, None
        candidates.append((headroom, index))
    if not candidates:
        return None, None, False
    candidates.sort(reverse=True)
    headroom, index = candidates[0]
    # EXP recipients can be deliberately rotated by the battle strategy.  A
    # trainer reward is therefore absorbable when the party's combined known
    # headroom is sufficient, while the largest single headroom identifies the
    # best initial recipient.
    return index, headroom, sum(item[0] for item in candidates) >= projected_exp


def build_exp_budget(
    party,
    *,
    target_level: int | None,
    level_cap: int | None,
    unavoidable_checkpoints=(),
) -> PreparationExpBudget:
    """Build the EXP ledger without selecting a battle or mutating state."""

    required = 0
    headroom = 0
    for pokemon in party or ():
        if getattr(pokemon, "is_egg", False) or getattr(pokemon, "current_hp", 0) <= 0:
            continue
        try:
            if target_level is not None and pokemon.level < target_level:
                required += max(
                    0, pokemon.species.level_up_type.get_experience_needed_for_level(target_level) - pokemon.total_exp
                )
            if level_cap is not None:
                available = experience_remaining_in_cap(pokemon, level_cap)
                if available is None:
                    headroom = None
                elif headroom is not None:
                    headroom += available
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            required = None
            headroom = None
    unavoidable = 0
    for checkpoint in unavoidable_checkpoints:
        reward = projected_trainer_experience(checkpoint)
        if reward is None:
            unavoidable = None
            break
        unavoidable += reward
    return PreparationExpBudget(target_level, level_cap, required, unavoidable, headroom)


# Evaluating a trainer source runs the battle-readiness search over the whole party against the trainer's roster,
# synchronously on the frame thread. Unbounded, six Route 104 trainers held one controller step for 229 s (run 33).
# A source whose evaluation does not finish in its budget is reported as not proven safe, which keeps it unselected.
PER_SOURCE_BUDGET_SECONDS = 6.0
TOTAL_BUDGET_SECONDS = 24.0

_COMPUTE = object()  # "assess it yourself", as distinct from an assessment that failed (None)

# The live campaign installs a worker pool here at startup. With one, ``select_trainer_source`` evaluates the sources in
# parallel off the frame thread and raises ``SourceEvaluationPending`` until they are done; without one (tests, tools)
# it evaluates them in sequence as before.
_source_pool = None


def set_source_pool(pool) -> None:
    global _source_pool
    _source_pool = pool


def get_source_pool():
    return _source_pool


# Moves whose effect the battle model does not follow AND that change how a fight goes: they heal, shield, lock the opponent or turn damage
# back. Plain self-buffs and debuffs the model ignores (Defense Curl, Harden, Focus Energy, Sand-attack, Splash) shift the odds a little and
# are allowed; these make a predicted win meaningless. Drain moves (Absorb, Mega Drain), self-heals (Recover, Softboiled, Synthesis,
# Moonlight, Morning Sun, Rest) and pure status moves (Stun Spore, Sleep Powder, Toxic...) are modelled and are not in this list.
PREDICTION_BREAKING_EFFECTS = frozenset(
    {
        "WISH",
        "INGRAIN",
        "LEECH_SEED",
        "PROTECT",
        "SUBSTITUTE",
        "ENCORE",
        "DISABLE",
        "TORMENT",
        "TAUNT",
        "ATTRACT",
        "MEAN_LOOK",
        "SPITE",
        "GRUDGE",
        "PERISH_SONG",
        "DESTINY_BOND",
        "ROAR",
        "BATON_PASS",
        "LIGHT_SCREEN",
        "REFLECT",
        "SAFEGUARD",
        "MIST",
        "HAZE",
        "PAIN_SPLIT",
        "BELLY_DRUM",
        "CURSE",
        "SWAGGER",
        "FLATTER",
        "TRICK",
        "SLEEP_TALK",
        "COUNTER",
        "MIRROR_COAT",
        "ENDEAVOR",
    }
)


def unmodelled_roster_moves(checkpoint) -> tuple[str, ...]:
    """Roster moves that make a pre-battle prediction meaningless (sorted, without repeats); a move whose data cannot be read counts too.

    Pre-battle readiness is only as good as the model behind it. A trainer the bot chooses to fight (an optional one) must be one the
    model can follow; a mandatory trainer is fought either way and is prepared for instead.
    """

    from modules.pokemon import get_move_by_name

    names: set[str] = set()
    for member in getattr(checkpoint, "party", ()) or ():
        for name in getattr(member, "moves", ()) or ():
            try:
                effect = str(getattr(get_move_by_name(name), "effect", "") or "").upper().replace(" ", "_")
                breaking = effect in PREDICTION_BREAKING_EFFECTS
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                breaking = True
            if breaking:
                names.add(str(name))
    return tuple(sorted(names))


def evaluate_trainer_source(
    source: TrainerSource,
    party,
    *,
    target_level: int | None = None,
    level_cap: int | None = None,
    time_budget_seconds: float | None = None,
    readiness=_COMPUTE,
) -> TrainerSourceEvaluation:
    """Evaluate one source. ``readiness`` carries an answer already computed elsewhere (the worker pool)."""

    projected_exp = projected_trainer_experience(source.checkpoint)
    if projected_exp is None:
        return TrainerSourceEvaluation(
            source, None, None, None, None, False, 0, rejection_reason="trainer EXP is unknown"
        )
    if not source.mandatory:
        unmodelled = unmodelled_roster_moves(source.checkpoint)
        if unmodelled:
            # A trainer the bot chooses to fight must be one it can predict. A mandatory one is fought either way (and prepared for).
            return TrainerSourceEvaluation(
                source,
                None,
                projected_exp,
                None,
                None,
                False,
                0,
                rejection_reason=f"roster moves that defeat the battle model (heal, shield, lock or reflect): {', '.join(unmodelled)}",
            )
    if readiness is _COMPUTE:
        try:
            readiness = assess_live_trainer_checkpoint(
                source.checkpoint,
                party,
                expected_exp=projected_exp,
                required_hp_ratio=source_hp_ratio(source),
                time_budget_seconds=time_budget_seconds,
            )
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            readiness = None
    recipient, headroom, cap_safe = _cap_assignment(party, projected_exp, level_cap)
    if target_level is None:
        useful_exp = projected_exp
    else:
        deficits = []
        for pokemon in party or ():
            if getattr(pokemon, "is_egg", False) or getattr(pokemon, "current_hp", 0) <= 0:
                continue
            try:
                if pokemon.level < target_level:
                    deficits.append(
                        max(
                            0,
                            pokemon.species.level_up_type.get_experience_needed_for_level(target_level)
                            - pokemon.total_exp,
                        )
                    )
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                deficits = []
                break
        useful_exp = min(projected_exp, max(deficits, default=0))
    rejection = None
    if readiness is None or getattr(getattr(readiness, "status", None), "value", None) != "ready":
        rejection = "battle line is not proven safe"
    elif cap_safe is False:
        rejection = "no living party member can absorb the projected EXP below the cap"
    return TrainerSourceEvaluation(
        source,
        readiness,
        projected_exp,
        recipient,
        headroom,
        cap_safe,
        useful_exp,
        rejection_reason=rejection,
    )


def source_hp_ratio(source: TrainerSource) -> float:
    """The party HP ratio a source's readiness line demands: higher for a trainer the bot chooses to fight."""

    return MANDATORY_SOURCE_HP_RATIO if source.mandatory else OPTIONAL_SOURCE_HP_RATIO


def select_trainer_source(
    sources,
    party,
    *,
    target_level: int | None = None,
    level_cap: int | None = None,
    per_source_seconds: float = PER_SOURCE_BUDGET_SECONDS,
    total_seconds: float = TOTAL_BUDGET_SECONDS,
) -> tuple[TrainerSourceEvaluation | None, tuple[TrainerSourceEvaluation, ...]]:
    """Evaluate and select the safest useful trainer source.

    Unknown or unsafe candidates remain in the returned diagnostics but cannot
    be selected.  If cap facts are unavailable, a source is retained for
    diagnostics and rejected by the hard cap policy.
    """

    pool = _source_pool
    if pool is not None:
        pooled = _select_with_pool(pool, sources, party, target_level, level_cap, per_source_seconds, total_seconds)
        if pooled is not None:
            return pooled
    started = time.monotonic()
    results = []
    for source in sources:
        remaining = total_seconds - (time.monotonic() - started)
        if remaining <= 0:
            results.append(
                TrainerSourceEvaluation(
                    source,
                    None,
                    None,
                    None,
                    None,
                    False,
                    0,
                    rejection_reason="evaluation skipped: preparation time budget exhausted",
                )
            )
            continue
        results.append(
            evaluate_trainer_source(
                source,
                party,
                target_level=target_level,
                level_cap=level_cap,
                time_budget_seconds=min(per_source_seconds, remaining),
            )
        )
    return _choose(tuple(results))


def pooled_requests(sources, party):
    """``(wanted source indices, [(required HP ratio, [source index, ...])], members, expected EXP per source)`` for what the workers can evaluate.

    Shared by the selection and the prefetch so both ask exactly the same questions (the cache key is built from them). ``None`` when the party
    cannot be read.
    """

    from modules.trainer_readiness import live_members_with_exact_stats

    sources = tuple(sources)
    try:
        members = live_members_with_exact_stats(party)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return None
    # The question is asked for the party as it stands after a Center: the cache key holds every member's exact HP, and a party whose HP changes
    # between asks almost never hit it (run 000557: HP changed in 492 of 509 assessment recomputes, in 305 of them nothing else did; a three-member roster costs 20-30 s to assess, against
    # a 6 s budget). Whether the party is at the HP the fight needs is a separate, immediate check (``party_needs_healing``).
    members = [dataclasses.replace(member, current_hp=member.max_hp) for member in members]
    expected = [projected_trainer_experience(source.checkpoint) for source in sources]
    # A source the model cannot predict is rejected without a search; the rest go to the workers, one batch per HP ratio.
    wanted = [
        index
        for index, exp in enumerate(expected)
        if exp is not None and (sources[index].mandatory or not unmodelled_roster_moves(sources[index].checkpoint))
    ]
    batches = [
        (ratio, [index for index in wanted if source_hp_ratio(sources[index]) == ratio])
        for ratio in sorted({source_hp_ratio(sources[index]) for index in wanted})
    ]
    return wanted, batches, members, expected


def prefetch_trainer_sources(sources, party) -> int:
    """Start the workers on ``sources`` for ``party`` without waiting; returns how many evaluations were started (0 without a pool)."""

    pool = _source_pool
    if pool is None:
        return 0
    prepared = pooled_requests(sources, party)
    if prepared is None:
        return 0
    _wanted, batches, members, expected = prepared
    sources = tuple(sources)
    started = 0
    for ratio, indices in batches:
        started += pool.prefetch_many(
            [(sources[index].checkpoint, members, expected[index]) for index in indices],
            required_hp_ratio=ratio,
            per_source_seconds=PER_SOURCE_BUDGET_SECONDS,
        )
    return started


def _select_with_pool(pool, sources, party, target_level, level_cap, per_source_seconds, total_seconds):
    """Selection from parallel evaluations, or ``None`` when the pool cannot be used (sequential fallback).

    Raises ``SourceEvaluationPending`` while the workers are still running.
    """

    sources = tuple(sources)
    prepared = pooled_requests(sources, party)
    if prepared is None:
        return None
    _wanted, batches, members, expected = prepared
    answers_by_index: dict = {}
    for ratio, batch in batches:
        batch_answers = pool.evaluate_many(
            [(sources[index].checkpoint, members, expected[index]) for index in batch],
            required_hp_ratio=ratio,
            per_source_seconds=per_source_seconds,
            total_seconds=total_seconds,
        )
        if batch_answers is None:
            return None
        answers_by_index.update(zip(batch, batch_answers))
    by_index = answers_by_index
    evaluations = tuple(
        _gate_on_party_hp(
            evaluate_trainer_source(
                source, party, target_level=target_level, level_cap=level_cap, readiness=by_index.get(index)
            ),
            party,
        )
        for index, source in enumerate(sources)
    )
    return _choose(evaluations)


def party_needs_healing(party, required_hp_ratio: float) -> str | None:
    """Why the living party is below the HP a fight demands, or ``None`` when every member that may fight is at it (or the party cannot be read).

    Conservative on purpose: one member below the ratio is enough, because the healed-party answer may have chosen it.
    """

    from modules.trainer_readiness import live_members_with_exact_stats

    try:
        members = live_members_with_exact_stats(party)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return None
    hurt = [member for member in members if member.current_hp / max(1, member.max_hp) < required_hp_ratio]
    if not hurt:
        return None
    return ", ".join(f"{member.name} {member.current_hp}/{member.max_hp}" for member in hurt)


def _gate_on_party_hp(evaluation: TrainerSourceEvaluation, party) -> TrainerSourceEvaluation:
    """A source proven for the healed party is not selectable while the real party is below the HP its fight demands."""

    if not evaluation.safe:
        return evaluation
    hurt = party_needs_healing(party, source_hp_ratio(evaluation.source))
    if hurt is None:
        return evaluation
    return dataclasses.replace(
        evaluation,
        heal_first=True,
        rejection_reason=f"the line holds for the healed party; heal first ({hurt} below {source_hp_ratio(evaluation.source):.0%} HP)",
    )


def _choose(evaluations):
    eligible = tuple(item for item in evaluations if item.safe and item.cap_safe is not None)
    selected = max(eligible, key=lambda item: item.rank, default=None)
    if selected is None:
        return None, evaluations
    return (
        TrainerSourceEvaluation(
            selected.source,
            selected.readiness,
            selected.projected_exp,
            selected.best_recipient,
            selected.recipient_headroom,
            selected.cap_safe,
            selected.useful_exp,
            selected=True,
        ),
        evaluations,
    )


__all__ = [
    "get_source_pool",
    "set_source_pool",
    "PreparationExpBudget",
    "TrainerSource",
    "TrainerSourceEvaluation",
    "evaluate_trainer_source",
    "projected_trainer_experience",
    "build_exp_budget",
    "select_trainer_source",
]
