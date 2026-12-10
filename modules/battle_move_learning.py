"""The campaign's own move-learning decision: rules for what must not be forgotten, the battle model for what is worth learning.

``battle_move_policy.choose_move_replacement`` compares move sets with a fixed formula. This module asks the question the campaign
actually has: against the trainers this party is about to face, does the set with the new move win more, lose fewer members, and
keep enough PP to finish the roster? The answer comes from the same bounded search that decides trainer readiness
(``trainer_readiness``), so type coverage, the physical/special split by type, accuracy and the foe's weaknesses are the model's,
not a weight table's.

Layers, in order:

1. **Safety, not value.** An HM move cannot be forgotten in the game (it would be a bot error, not a bad trade), so no HM slot is ever
   a candidate. The only damaging move and a False Swipe slot are kept: the bot cannot capture or fight without them.
2. **The model.** Each candidate set (the new move in place of one old move, or no change) is searched against the upcoming mandatory
   rosters. Moves are compared on mean win probability, then mean faint risk, then a PP supply check (a 5-PP move cannot carry a
   roster alone; a second attack of that type can).
3. **What the model cannot see.** Its search does not value PP across a roster, Protect, or most pure status. Replacing a move the
   model cannot value needs a clearer gain than replacing one it can, and the decision says so.

Unknown never counts as an improvement: when no opponent has a complete result for every set, the caller falls back to the
generic policy, and the fallback is named in the log.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Callable, Iterable

from modules.battle_move_policy import (
    MoveSetDecision,
    _is_damaging,
    _is_hm,
    _move_name,
    _set_score,
    choose_move_replacement,
)

# A difference smaller than this is noise in a bounded search, not a reason to forget a move.
WIN_TOLERANCE = 0.02
FAINT_TOLERANCE = 0.01
PP_SHORTFALL_TOLERANCE = 0.1
# A move the model cannot value (pure status, Protect, setup) is given up only for a clearly better set.
UNMODELLED_WIN_TOLERANCE = 0.05
# Opponents and time the decision may spend: the game waits at the prompt, but the frame loop does not.
MAX_OPPONENTS = 4
DEFAULT_TIME_BUDGET_SECONDS = 40.0
LINE_SECONDS = 4.0
# One deep search per unresolved line on the pool: long enough to settle a Nosepass line (3.3 s offline), short enough to bound the prompt.
DEEP_LINE_SECONDS = 4.0


@dataclass(frozen=True, slots=True)
class MoveSetEvaluation:
    """One candidate move set, judged against the upcoming opponents."""

    label: str
    moves: tuple[str, ...]
    win_probability: float | None
    faint_probability: float | None
    pp_shortfall: float | None
    generic_score: tuple[float, ...]
    replaced_index: int | None = None
    # True: every opponent's line ended in a terminal result. False: at least one stayed a horizon projection or incomplete (the fight
    # did not resolve inside the search; that is not a loss and is never reported as one). None: the model did not run.
    resolved: bool | None = None

    def summary(self) -> str:
        def fmt(value):
            return "n/a" if value is None else f"{value:.3f}"

        return (
            f"{self.label}: win={fmt(self.win_probability)} faint={fmt(self.faint_probability)} "
            f"pp_shortfall={fmt(self.pp_shortfall)} resolved={self.resolved} moves={list(self.moves)}"
        )


Evaluator = Callable[[tuple[object, ...], object], "tuple[float | None, float | None, float | None, bool | None]"]


def _learned(move) -> SimpleNamespace:
    """A move in the shape ``trainer_readiness`` reads from a party member's move list."""

    return SimpleNamespace(move=move, pp=int(getattr(move, "pp", 1) or 1))


def _moves_of(pokemon) -> tuple[object | None, ...]:
    return tuple(
        getattr(item, "move", None) if item is not None else None for item in (getattr(pokemon, "moves", ()) or ())
    )


def protected_indices(pokemon, existing: tuple[object | None, ...]) -> frozenset[int]:
    """Slots that must keep their move: safety first (an HM cannot be forgotten), then what the campaign cannot work without."""

    protected: set[int] = set()
    damaging = [index for index, move in enumerate(existing) if move is not None and _is_damaging(move)]
    for index, move in enumerate(existing):
        if move is None:
            continue
        if _is_hm(move):
            protected.add(index)  # safety: the game refuses, and the bot would error trying
        if str(getattr(move, "effect", "") or "").upper() == "FALSE_SWIPE":
            protected.add(index)  # the capture and training plans use it
    if len(damaging) == 1:
        protected.add(damaging[0])  # the only attack
    return frozenset(protected)


def _expected_damage(move, attacker, defender, damage_range) -> float:
    low, high, _critical = damage_range(move, attacker, defender)
    accuracy = max(0.0, min(1.0, float(getattr(move, "accuracy", 1.0) or 0.0)))
    return (low + high) / 2.0 * accuracy


def pp_shortfall(moves: Iterable[object], attacker, defenders: Iterable[object], damage_range) -> float:
    """How much of the roster the damaging moves' PP cannot finish, in opponents (0.0 when it all fits).

    Greedy and deliberately simple: each opponent in turn is worn down by the highest expected-damage move that still has PP. The
    leftover fraction of an opponent's HP when the PP runs out is the shortfall. It is the check behind "a 5-PP move cannot carry a
    roster alone": a second attack of that type shows up as a smaller shortfall.
    """

    pool = {
        index: float(getattr(move, "pp", 1) or 1)
        for index, move in enumerate(moves)
        if move is not None and _is_damaging(move)
    }
    attacks = {index: move for index, move in enumerate(moves) if index in pool}
    total = 0.0
    for defender in defenders:
        remaining = float(defender.total_hp)
        while remaining > 0:
            usable = [
                (index, _expected_damage(attacks[index], attacker, defender, damage_range))
                for index in pool
                if pool[index] >= 1
            ]
            usable = [(index, damage) for index, damage in usable if damage > 0]
            if not usable:
                total += remaining / max(1.0, float(defender.total_hp))
                break
            index, damage = max(usable, key=lambda item: item[1])
            pool[index] -= 1
            remaining -= damage
    return total


def _prefetch_sets_parallel(executor, member, move_sets, opponents, deadline: float | None, memo: dict) -> None:
    """Search every (set, opponent) line on worker processes and put the answers in ``memo``, so the evaluator finds them there.

    Same two stages and the same acceptance rules as ``trainer_readiness._prefetch_lines_parallel`` (a short search for every line at
    once, then a deeper one for each line left unresolved), but the deep allowance covers every line: a move decision compares up to
    five sets, so the readiness allowance of two deep searches would leave the weak sets as short, unresolved results. Wall time is the
    longest chain, a short plus a deep search, spread over the pool; anything that does not report in time is left to the evaluator's
    own sequential path, which keeps its own budget handling.
    """

    from modules import trainer_readiness as readiness

    def remaining() -> float | None:
        return None if deadline is None else deadline - time.monotonic()

    entries: list = []  # (key, state, future)
    for moves in move_sets:
        candidate = readiness.to_plain_member(
            readiness.replace(member, moves=tuple(_learned(move) for move in moves if move is not None))
        )
        for trainer_member in opponents:
            try:
                defender = readiness._trainer_battler(trainer_member.species, trainer_member.level)
                key = readiness._line_key(candidate, trainer_member, 0)
                if (
                    key is None
                    or key in memo
                    or key in readiness._line_cache
                    or any(entry[0] == key for entry in entries)
                ):
                    continue
                state = readiness._line_state(candidate, trainer_member, defender, 0)
                seconds = remaining()
                if state is None or (seconds is not None and seconds <= 0):
                    continue
                future = executor.submit(
                    readiness._run_search,
                    state,
                    readiness._PRE_BATTLE_SEARCH_TURNS,
                    readiness._PRE_BATTLE_SEARCH_NODES,
                    seconds,
                )
            except Exception:  # a broken pool must not fail the decision: the sequential path searches the rest
                return
            entries.append((key, state, future))

    def wait_for(future):
        left = remaining()
        return future.result(timeout=None if left is None else max(0.0, left))

    staged: list = []  # (key, short result, deep future or None)
    for key, state, future in entries:
        try:
            short = wait_for(future)
        except Exception:
            future.cancel()
            continue
        deep_future = None
        left = remaining()
        if readiness._needs_deepening(short) and (left is None or left > 0):
            deep_seconds = DEEP_LINE_SECONDS if left is None else min(left, DEEP_LINE_SECONDS)
            try:
                deep_future = executor.submit(
                    readiness._run_search,
                    state,
                    readiness._PRE_BATTLE_DEEP_TURNS,
                    readiness._PRE_BATTLE_DEEP_NODES,
                    deep_seconds,
                )
            except Exception:
                deep_future = None
        staged.append((key, short, deep_future))
    for key, short, deep_future in staged:
        result = short
        if deep_future is not None:
            try:
                deeper = wait_for(deep_future)
            except Exception:
                deep_future.cancel()
            else:
                if readiness._deeper_is_accepted(deeper):
                    result = deeper
        memo[key] = result


def _model_evaluator(member, opponents, *, deadline: float | None, memo: dict | None = None) -> Evaluator:
    """An evaluator that runs ``trainer_readiness``'s bounded search for one member against ``opponents``.

    Returns ``(mean win, mean faint risk, PP shortfall, resolved)``. A line that stayed a horizon projection or incomplete makes the set
    unresolved (win and faint are then ``None``, never zero); the PP shortfall is computed regardless, from the damage model alone.
    """

    from modules.battle_readiness import established_search_probability
    from modules import trainer_readiness as readiness

    memo = {} if memo is None else memo
    deep_budget = [MAX_OPPONENTS * 5]

    def evaluate(moves: tuple[object, ...], _label) -> tuple[float | None, float | None, float | None, bool | None]:
        candidate = readiness.replace(member, moves=tuple(_learned(move) for move in moves if move is not None))
        wins: list[float] = []
        faints: list[float] = []
        defenders = []
        resolved = True
        for trainer_member in opponents:
            try:
                defender = readiness._trainer_battler(trainer_member.species, trainer_member.level)
                state = readiness._line_state(candidate, trainer_member, defender, 0)
                if state is None:
                    return None, None, None, None
                seconds = LINE_SECONDS if deadline is None else min(LINE_SECONDS, deadline - time.monotonic())
                if seconds <= 0:
                    return None, None, None, None
                result = readiness._cached_line_search(
                    readiness._line_key(candidate, trainer_member, 0), state, seconds, deep_budget, memo
                )
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                return None, None, None, None
            defenders.append(defender)
            win = established_search_probability(result, "win_probability")
            faint = established_search_probability(result, "active_faint_probability")
            if win is None or faint is None:
                resolved = False
                continue
            wins.append(float(win))
            faints.append(float(faint))
        attacker_species = readiness.get_species_by_name(member.species)
        attacker = SimpleNamespace(
            species=attacker_species,
            level=member.level,
            stats=member.stats or readiness._neutral_stats(attacker_species, member.level),
            types=attacker_species.types,
            current_hp=member.max_hp,
            total_hp=member.max_hp,
        )
        shortfall = pp_shortfall(moves, attacker, defenders, readiness._damage_range)
        if not resolved or not wins:
            return None, None, shortfall, False
        return sum(wins) / len(wins), sum(faints) / len(faints), shortfall, True

    return evaluate


def _better(candidate: MoveSetEvaluation, current: MoveSetEvaluation, *, win_tolerance: float) -> str | None:
    """Why ``candidate`` beats ``current`` (win, then faint risk, then PP supply), or ``None`` when it does not clearly.

    A set whose fights all resolved is better evidence than one that did not: where the current set stays unresolved inside the search
    and the candidate wins, that is a reason to learn (a set that cannot finish the fight in the search horizon is a weak set), and the
    reason says "unresolved", not "lost".
    """

    if candidate.win_probability is None:
        return None
    if current.win_probability is None:
        if current.resolved is False and candidate.win_probability >= 0.5:
            return (
                f"resolves every upcoming fight (mean win {candidate.win_probability:.3f}) where the current set stays "
                "unresolved inside the search horizon"
            )
        return None
    win_gain = candidate.win_probability - current.win_probability
    if win_gain >= win_tolerance:
        return f"wins {win_gain:+.3f} more often"
    if win_gain <= -WIN_TOLERANCE:
        return None
    faint_gain = (current.faint_probability or 0.0) - (candidate.faint_probability or 0.0)
    if faint_gain >= FAINT_TOLERANCE and win_gain >= 0:
        return f"loses a member {faint_gain:.3f} less often"
    pp_gain = (current.pp_shortfall or 0.0) - (candidate.pp_shortfall or 0.0)
    if pp_gain >= PP_SHORTFALL_TOLERANCE and win_gain >= 0 and faint_gain >= 0:
        return f"covers the roster with {pp_gain:.2f} more opponents' worth of PP"
    return None


def choose_campaign_move_replacement(
    pokemon,
    new_move,
    *,
    opponents: Iterable[object] = (),
    banned_moves: Iterable[str] = (),
    evaluator: Evaluator | None = None,
    time_budget_seconds: float = DEFAULT_TIME_BUDGET_SECONDS,
) -> tuple[MoveSetDecision, tuple[MoveSetEvaluation, ...]]:
    """Decide which move to forget (0-3) for ``new_move``, or 4 to decline, and say why.

    ``evaluator`` maps a candidate move tuple to ``(mean win, mean faint risk, PP shortfall)`` or Nones when unknown; the default runs the
    battle model against ``opponents``. The second result lists every evaluated set for the log.
    """

    existing = _moves_of(pokemon)
    banned = frozenset(banned_moves)
    name = _move_name(new_move)
    if new_move is None or name in banned:
        return MoveSetDecision(4, f"declined {name or 'unknown move'} because it is banned", (), ()), ()
    if any(_move_name(move) == name for move in existing if move is not None):
        return MoveSetDecision(4, f"declined duplicate move {name}", (), ()), ()
    if len(existing) < 4 or any(move is None for move in existing[:4]):
        index = next((i for i in range(4) if i >= len(existing) or existing[i] is None), 4)
        return MoveSetDecision(index, f"filled empty move slot with {name}", (), ()), ()

    opponents = tuple(opponents)[:MAX_OPPONENTS]
    species_types = tuple(getattr(getattr(pokemon, "species", None), "types", ()) or ())
    protected = protected_indices(pokemon, existing)
    deadline = time.monotonic() + time_budget_seconds

    candidate_sets = [existing[:4]] + [
        existing[:i] + (new_move,) + existing[i + 1 : 4] for i in range(4) if i not in protected
    ]
    if evaluator is None and opponents:
        try:
            from modules import trainer_readiness as readiness

            member = readiness._party_member_from_live(pokemon, getattr(pokemon, "index", 0))
            memo: dict = {}
            evaluator = _model_evaluator(member, opponents, deadline=deadline, memo=memo)
            # The searches are the whole cost of a decision (seconds each, one after another). With the readiness pool available every
            # line of every set runs at once and the evaluator below only reads the answers.
            executor = readiness._line_executor()
            if executor is not None:
                _prefetch_sets_parallel(executor, member, candidate_sets, opponents, deadline, memo)
        except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
            evaluator = None

    def evaluate(label: str, moves: tuple[object, ...], replaced: int | None) -> MoveSetEvaluation:
        win = faint = shortfall = resolved = None
        if evaluator is not None:
            try:
                win, faint, shortfall, resolved = evaluator(moves, label)
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                win = faint = shortfall = resolved = None
        return MoveSetEvaluation(
            label,
            tuple(_move_name(move) for move in moves if move is not None),
            win,
            faint,
            shortfall,
            _set_score(moves, species_types),
            replaced,
            resolved,
        )

    current = evaluate("keep current set", existing[:4], None)
    candidates = [
        evaluate(f"forget {_move_name(existing[i])} for {name}", existing[:i] + (new_move,) + existing[i + 1 : 4], i)
        for i in range(4)
        if i not in protected
    ]
    evaluations = (current, *candidates)

    modelled = [item for item in candidates if item.win_probability is not None]
    if not modelled or (current.win_probability is None and current.resolved is None):
        # No complete model result for every set: the generic policy decides, and the log says the model did not.
        fallback = choose_move_replacement(pokemon, new_move, banned_moves=banned, protected_indices=protected)
        return (
            MoveSetDecision(
                fallback.replacement_index,
                f"{fallback.reason} (generic policy: the battle model had no complete result for every set)",
                fallback.current_score,
                fallback.candidate_score,
            ),
            evaluations,
        )

    qualifying: list[tuple[MoveSetEvaluation, str]] = []
    for item in modelled:
        old = existing[item.replaced_index]
        tolerance = WIN_TOLERANCE if _is_damaging(old) else UNMODELLED_WIN_TOLERANCE
        why = _better(item, current, win_tolerance=tolerance)
        if why is not None:
            qualifying.append((item, why))
    best = (
        max(
            qualifying,
            key=lambda pair: (
                pair[0].win_probability,
                -(pair[0].faint_probability or 0.0),
                -(pair[0].pp_shortfall or 0.0),
                pair[0].generic_score,
                -pair[0].replaced_index,
            ),
        )
        if qualifying
        else None
    )
    if best is None:
        return (
            MoveSetDecision(
                4,
                f"declined {name}: no set with it clearly beats the current one against {len(opponents)} upcoming opponent(s)",
                current.generic_score,
                current.generic_score,
            ),
            evaluations,
        )
    item, why = best
    forgotten = _move_name(existing[item.replaced_index])
    return (
        MoveSetDecision(
            item.replaced_index,
            f"forgot {forgotten} for {name}: the set {why}",
            current.generic_score,
            item.generic_score,
        ),
        evaluations,
    )


def describe_decision(
    pokemon,
    new_move,
    decision: MoveSetDecision,
    evaluations: tuple[MoveSetEvaluation, ...],
    opponents: Iterable[object],
) -> str:
    """The always-on log record: what was compared, against whom, and which move gave way."""

    names = (
        ", ".join(f"{getattr(o, 'species', '?')} L{getattr(o, 'level', '?')}" for o in tuple(opponents)[:MAX_OPPONENTS])
        or "none known"
    )
    table = " | ".join(item.summary() for item in evaluations) or "no sets compared"
    return (
        f"CAMPAIGN_MOVE_LEARNING: pokemon={getattr(pokemon, 'name', None)!r} new_move={_move_name(new_move)!r} "
        f"replacement_index={decision.replacement_index!r} reason={decision.reason!r} opponents=[{names}] sets=[{table}]"
    )


def upcoming_opponents(
    campaign_facts, *, checkpoints: Iterable | None = None, resolver: Callable | None = None, limit: int = 3
) -> tuple[object, ...]:
    """Roster members of the next uncleared mandatory checkpoints, in campaign order (unresolved rosters are skipped, never guessed)."""

    from modules.nuzlocke.trainer_ceiling import _is_cleared

    if checkpoints is None:
        from modules.trainer_checkpoints import KNOWN_TRAINER_CHECKPOINTS, trainer_checkpoint_for_source

        checkpoints = KNOWN_TRAINER_CHECKPOINTS
        if resolver is None:
            resolver = lambda checkpoint: trainer_checkpoint_for_source(  # noqa: E731
                checkpoint.trainer_affordance_id, script_symbol=checkpoint.script_symbol
            )
    members: list[object] = []
    taken = 0
    for checkpoint in checkpoints:
        if not getattr(checkpoint, "mandatory", False) or _is_cleared(campaign_facts, checkpoint):
            continue
        party = tuple(getattr(checkpoint, "party", ()) or ())
        if not party and resolver is not None:
            try:
                party = tuple(getattr(resolver(checkpoint), "party", ()) or ())
            except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
                party = ()
        if not party:
            continue
        members.extend(party)
        taken += 1
        if taken >= limit:
            break
    return tuple(members)


__all__ = [
    "MoveSetEvaluation",
    "choose_campaign_move_replacement",
    "describe_decision",
    "pp_shortfall",
    "protected_indices",
    "upcoming_opponents",
]
