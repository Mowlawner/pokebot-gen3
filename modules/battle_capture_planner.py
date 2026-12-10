"""Dedicated, bounded decision procedure for wild captures.

A wild capture is not an adversarial game.  The wild Pokémon is not trying to
stop the capture; the question is how to maximize the chance of catching it
without losing the Pokémon in play, given finitely many balls.  The generic
expectiminimax search treats it as a minimax tree and then scores leaves with an
unbounded rollout; this module answers the capture question directly and in
bounded time.

Each turn it compares a small family of plans: throw now (``k = 0``), or use one
damaging move ``k`` times (``k = 1..max_weaken_turns``) and then throw balls
until none remain.  A plan is evaluated exactly under a discrete outcome model
(accuracy, damage rolls, critical hits, the target's HP, the opponent's
strongest move, and the catch probability at each HP).  Re-planning every turn
from the live state recovers closed-loop behavior from these open-loop plans.

Decision rule, in order:

1. Only consider plans whose probability of losing the Pokémon in play is at
   most ``max_active_faint_probability``.
2. Among those, maximize the probability of capture.  This already weighs the
   risk of knocking the target out against the risk of running out of balls.
3. Among plans within ``tie_epsilon`` of the best capture probability, prefer
   the lower faint probability, then fewer expected balls, then fewer turns.

If the lead has no plan within that bound, a switch to another party member is
considered, but only to a member who can survive two worst-case opponent attacks
(a critical hit counts as an attack), only when switching is legal, and only
once per stretch of battle so it cannot ping-pong.  If still no plan is within
the bound, the least risky plan is chosen (lowest faint probability, then
highest capture probability) and is explicitly marked as risk accepted rather
than safe.  The facts needed to model the battle being unavailable still returns
``None``, and the caller falls back to the generic search.  It never invents
safety it cannot establish.

Known approximations (all documented because they affect probabilities):

- Damage rolls are three evenly spaced values between the planner's min and max.
- The opponent is modeled as always using its highest-damage known move, which
  is conservative for the faint bound.
- Status-inflicting and stat-changing moves are not used as capture aids.
- At most ``max_throws`` throws are modeled; further balls are ignored.
- In a branch that ends in a target KO, the lead can only faint during the
  opponent actions before the KO; the two outcomes are kept mutually exclusive.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any

from modules.battle_model import DamageOutcome, move_outcomes

# Moves that only deal ordinary (possibly secondary-effect) damage and are safe
# to model as a plain damage roll.
_PLAIN_DAMAGE_EFFECTS = frozenset({"HIT", "FALSE_SWIPE", "ABSORB"})


@dataclass(frozen=True, slots=True)
class CaptureConfig:
    max_weaken_turns: int = 4
    max_throws: int = 12
    max_active_faint_probability: float = 0.03
    # Training fights (optional, repeatable, healed between) accept more risk than a capture, whose burned first encounter is permanent
    # (owner, 2026-11-19: 5-10%; 5% chosen). Captures keep ``max_active_faint_probability``.
    training_max_active_faint_probability: float = 0.05
    # A lead that cannot be shown to finish the fight may still attack for as long as the NEXT foe action cannot realistically knock it
    # out; it is re-judged every turn and leaves for a partner as soon as that stops holding (owner, 2026-11-22: "let them try on their own
    # without actually risking their death"). The budget is per turn and the turns add up, so it is much tighter than the whole-fight bound.
    training_attempt_max_faint_probability: float = 0.01
    tie_epsilon: float = 0.005
    damage_points: int = 3
    # When escape is certain the bot can end an attempt before the opponent's next action, so a plan stops as soon as that action could
    # faint the lead with more than this probability (the first action of a plan is never exempt: its risk is counted in full).
    abort_step_faint_probability: float = 0.0
    # Last resort before burning a first encounter: the best bench catcher may be thrown in with a modestly higher faint bound (owner, 2026-12-09),
    # but never where a knockout is likely, so the allowance is capped.
    bench_catcher_extra_faint_probability: float = 0.03
    bench_catcher_faint_cap: float = 0.07


@dataclass(frozen=True, slots=True)
class CapturePlan:
    """One evaluated plan: ``weaken_turns`` uses of a move, then balls."""

    move_index: int | None
    move_name: str | None
    weaken_turns: int
    capture_probability: float
    active_faint_probability: float
    target_ko_probability: float
    expected_balls: float
    switch_party_index: int | None = None
    switch_name: str | None = None
    # A plan that begins by using a healing item on the active Pokémon (the opponent acts during that turn).
    heal_item: Any = None
    heal_name: str | None = None
    healed_hp: int | None = None

    @property
    def first_action(self) -> str:
        if self.heal_item is not None:
            return f"use {self.heal_name}"
        if self.switch_party_index is not None:
            return f"switch to {self.switch_name}"
        return "throw" if self.weaken_turns == 0 else f"use {self.move_name}"

    def summary(self) -> str:
        label = "throw ball now" if self.weaken_turns == 0 else f"{self.move_name} x{self.weaken_turns} then throw"
        if self.switch_party_index is not None:
            label = f"switch to {self.switch_name}, then " + (
                "throw" if self.weaken_turns == 0 else f"{self.move_name} x{self.weaken_turns} then throw"
            )
        if self.heal_item is not None:
            label = f"use {self.heal_name} (to {self.healed_hp} HP), then " + (
                "throw" if self.weaken_turns == 0 else f"{self.move_name} x{self.weaken_turns} then throw"
            )
        return (
            f"{label}: capture={self.capture_probability:.1%} "
            f"active_faint={self.active_faint_probability:.1%} "
            f"target_ko={self.target_ko_probability:.1%} "
            f"expected_balls={self.expected_balls:.1f}"
        )


@dataclass(frozen=True, slots=True)
class CaptureChoice:
    plan: CapturePlan
    ball_item: Any
    alternatives: tuple[CapturePlan, ...] = field(default_factory=tuple)
    # True when no plan met the faint bound and this is the least risky one.
    risk_accepted: bool = False
    # True when a bench catcher was chosen above the normal bound but within the last-resort allowance (fleeing was the alternative).
    relaxed_bench_bound: float | None = None


@dataclass(frozen=True, slots=True)
class CaptureSolverResult:
    """Minimal result for a risk-accepted decision.

    The campaign acceptance gate lets a decision that is not proven safe proceed
    only when its result declares itself an autonomous root.  This object is that
    declaration; it never claims the line is safe.
    """

    active_faint_probability: float
    capture_probability: float
    objective: str = "capture"
    complete: bool = True
    projection_safe: bool = False
    is_safe: bool = False
    objective_failed: bool = False
    is_autonomous_root: bool = True
    category: Any = None


def _is_plain_damaging_move(move: Any) -> bool:
    if not getattr(move, "mechanics_supported", True):
        return False
    if int(getattr(move, "damage_max", 0) or 0) <= 0:
        return False
    if int(getattr(move, "turns_required", 1) or 1) != 1:
        return False
    pp = getattr(move, "pp", None)
    if pp is not None and pp <= 0:
        return False
    effect = getattr(move, "effect", None)
    if effect in (None, ""):
        return True
    return effect in _PLAIN_DAMAGE_EFFECTS or str(effect).endswith("_HIT")


def _strongest_opponent_move(context: Any):
    """The opponent's highest-damage supported move against the Pokémon in play, or ``None``."""

    moves = [move for move in getattr(context, "opponent_moves", ()) if getattr(move, "mechanics_supported", True)]
    if not moves:
        return None
    return max(
        moves,
        key=lambda move: (
            int(getattr(move, "damage_max", 0) or 0),
            float(getattr(move, "accuracy", 1.0) or 0.0),
        ),
    )


def _candidate_turn_outcomes(context: Any, config: CaptureConfig, candidate: Any) -> tuple[DamageOutcome, ...] | None:
    """Per-turn damage distribution against one bench member.

    The opponent's move numbers describe the Pokémon in play.  A bench member
    can be far bulkier or frailer, so its own ``incoming_damage_max`` (and
    critical ceiling) replace the lead's numbers, with the lead's damage spread
    scaled to match.  A member with no incoming figure uses the lead's numbers.
    """

    strongest = _strongest_opponent_move(context)
    own_max = getattr(candidate, "incoming_damage_max", None)
    lead_max = int(getattr(strongest, "damage_max", 0) or 0) if strongest is not None else 0
    if strongest is None or own_max is None or lead_max <= 0:
        return _opponent_turn_outcomes(context, config)
    own_max = max(0, int(own_max))
    ratio = own_max / lead_max
    own_min = min(own_max, round(int(getattr(strongest, "damage_min", 0) or 0) * ratio))
    own_critical = getattr(candidate, "incoming_critical_damage_max", None)
    if own_critical is None:
        lead_critical = getattr(strongest, "critical_damage_max", None)
        own_critical = None if lead_critical is None else round(int(lead_critical) * ratio)
    return move_outcomes(
        own_min,
        own_max,
        float(getattr(strongest, "accuracy", 1.0)),
        critical_chance=float(getattr(strongest, "critical_hit_chance", 1 / 16)),
        critical_damage=own_critical,
        points=config.damage_points,
    )


def _opponent_turn_outcomes(context: Any, config: CaptureConfig) -> tuple[DamageOutcome, ...] | None:
    """Return the per-turn damage distribution of the opponent's strongest move."""

    strongest = _strongest_opponent_move(context)
    if strongest is not None:
        critical = getattr(strongest, "critical_damage_max", None)
        return move_outcomes(
            int(getattr(strongest, "damage_min", 0) or 0),
            int(getattr(strongest, "damage_max", 0) or 0),
            float(getattr(strongest, "accuracy", 1.0)),
            critical_chance=float(getattr(strongest, "critical_hit_chance", 1 / 16)),
            critical_damage=critical,
            points=config.damage_points,
        )
    ceiling = getattr(context, "opponent_damage_max", None)
    if ceiling is not None:
        return (DamageOutcome(1.0, int(ceiling)),)
    return None


def _best_own_hit(moves: Any) -> int:
    """Largest damage one of ``moves`` (a plain damaging move) can deal; the most a Bide can store from one of our attacks."""

    return max(
        (int(getattr(move, "damage_max", 0) or 0) for move in moves or () if _is_plain_damaging_move(move)), default=0
    )


def _bide_opening(
    context: Any, *, own_hit: int, pre_actions: int = 0, attacks: int | None = None
) -> tuple[tuple[DamageOutcome, ...], ...]:
    """The opponent's actions while a Bide it has already begun runs out, one outcome set per action.

    Bide stores the damage the user takes and releases double of it on the action after its last waiting turn
    (``opponent_bide_turns`` counts the turns left, the release being the action that finds 1 left). Until then it deals
    nothing, so a steady "strongest move" model reads 0 and a Pokémon with less HP than the release is sent to be knocked out
    (live runs 64-65: Seedot Bide, ``release_damage=8`` against 7 HP, the bot chose Tackle, and the only caught Pokémon fainted:
    run failed). Our own attacks feed the release, so each attack made before it adds ``own_hit`` (a ceiling; a throw adds
    nothing, which makes this conservative). ``pre_actions`` are leading actions that are not attacks (a switch or an item).
    Returns an empty tuple when no Bide is in progress.
    """

    turns = int(getattr(context, "opponent_bide_turns", 0) or 0)
    if turns <= 0:
        return ()
    stored = int(getattr(context, "opponent_bide_damage", 0) or 0)
    opening = [(DamageOutcome(1.0, 0),)] * (turns - 1)
    attacks_before_release = max(0, turns - int(pre_actions))
    if attacks is not None:
        # A plan that makes only ``attacks`` attacks before the release (a plain ball throw makes none) feeds the release only that much.
        attacks_before_release = min(attacks_before_release, max(0, int(attacks)))
    opening.append((DamageOutcome(1.0, 2 * (stored + int(own_hit) * attacks_before_release)),))
    return tuple(opening)


def _bide_release_ceiling(context: Any, *, own_hit: int, pre_actions: int = 0) -> int:
    opening = _bide_opening(context, own_hit=own_hit, pre_actions=pre_actions)
    return max((outcome.damage for outcomes in opening for outcome in outcomes), default=0)


def _faint_table(
    active_hp: int,
    damage: tuple[DamageOutcome, ...],
    turns: int,
    *,
    truant: bool = False,
    loafing: bool = False,
    opening: tuple[tuple[DamageOutcome, ...], ...] = (),
) -> list[float]:
    """``table[n]`` is the probability the active Pokémon has fainted within ``n`` opponent actions.

    A Truant opponent only attacks every other action: ``n`` actions contain ``ceil(n / 2)``
    attacks, or ``floor(n / 2)`` when its next action is the skipped one (``loafing``).
    """

    alive: dict[int, float] = {int(active_hp): 1.0}
    table = [0.0]
    for action in range(turns):
        # ``opening`` overrides the first actions (a Bide running out); the steady model takes over after it.
        action_damage = opening[action] if action < len(opening) else damage
        next_alive: dict[int, float] = {}
        for hp, probability in alive.items():
            for outcome in action_damage:
                remaining = hp - outcome.damage
                if remaining > 0:
                    next_alive[remaining] = next_alive.get(remaining, 0.0) + probability * outcome.probability
        alive = next_alive
        table.append(max(0.0, min(1.0, 1.0 - sum(alive.values()))))
    if not truant:
        return table
    return [table[min(len(table) - 1, (n + 1) // 2 if not loafing else n // 2)] for n in range(len(table))]


def _catch_probability(context: Any, ball: Any, opponent_hp: int) -> float:
    """Probability that one throw of ``ball`` captures at ``opponent_hp``."""

    callback = getattr(context, "capture_probability_for_state", None)
    state = SimpleNamespace(opponent_hp=opponent_hp, opponent_status=getattr(context, "opponent_status", None))
    item = SimpleNamespace(name=getattr(getattr(ball, "item", None), "name", ""))
    return max(0.0, min(1.0, float(callback(state, item))))


def _throw_probabilities(context: Any, balls: list[Any], opponent_hp: int, max_throws: int) -> list[float]:
    """Per-throw capture probabilities, using the best remaining ball first."""

    sequence: list[float] = []
    ranked = sorted(
        ((_catch_probability(context, ball, opponent_hp), ball) for ball in balls),
        key=lambda pair: pair[0],
        reverse=True,
    )
    for probability, ball in ranked:
        sequence.extend([probability] * max(0, int(ball.quantity)))
        if len(sequence) >= max_throws:
            break
    return sequence[:max_throws]


def _evaluate_plan(
    context: Any,
    config: CaptureConfig,
    balls: list[Any],
    faint: list[float],
    move: Any | None,
    weaken_turns: int,
    pre_actions: int = 0,
) -> CapturePlan:
    """Evaluate one plan.  ``pre_actions`` counts opponent actions taken before it
    starts (one, when the plan begins by switching: the incoming Pokémon takes a hit)."""

    opponent_hp = int(context.opponent_hp)

    # Weakening phase: a distribution over the target's HP after ``weaken_turns``.
    distribution: dict[int, float] = {opponent_hp: 1.0}
    ko_by_turn: dict[int, float] = {}
    if move is not None:
        false_swipe = getattr(move, "effect", None) == "FALSE_SWIPE"
        for turn in range(1, weaken_turns + 1):
            next_distribution: dict[int, float] = {}
            for hp, probability in distribution.items():
                for outcome in move_outcomes(
                    int(move.damage_min),
                    int(move.damage_max),
                    float(move.accuracy),
                    points=config.damage_points,
                ):
                    damage = min(outcome.damage, hp - 1) if false_swipe else outcome.damage
                    remaining = hp - damage
                    weight = probability * outcome.probability
                    if remaining <= 0:
                        ko_by_turn[turn] = ko_by_turn.get(turn, 0.0) + weight
                    else:
                        next_distribution[remaining] = next_distribution.get(remaining, 0.0) + weight
            distribution = next_distribution

    capture = 0.0
    faint_total = 0.0
    expected_balls = 0.0
    for hp, probability in distribution.items():
        throws = _throw_probabilities(context, balls, hp, config.max_throws)
        fail_before = 1.0  # probability every earlier throw failed
        for index, throw_probability in enumerate(throws, start=1):
            actions_before_throw = pre_actions + weaken_turns + index - 1
            alive = 1.0 - faint[min(actions_before_throw, len(faint) - 1)]
            reach = fail_before * alive
            expected_balls += probability * reach
            capture += probability * reach * throw_probability
            fail_before *= 1.0 - throw_probability

        # Faint risk: the opponent acts after each weakening move and after
        # each failed throw; fainting only matters while the attempt is alive.
        survive_throws = 1.0
        previous = faint[min(pre_actions + weaken_turns, len(faint) - 1)]
        faint_total += probability * previous  # during the switch and weakening turns
        for index, throw_probability in enumerate(throws, start=1):
            survive_throws *= 1.0 - throw_probability
            actions = pre_actions + weaken_turns + index
            current = faint[min(actions, len(faint) - 1)]
            faint_total += probability * survive_throws * max(0.0, current - previous)
            previous = current

    # The outcomes are mutually exclusive: a knockout only counts when the
    # lead survived the opponent actions before it, otherwise the lead fainted
    # first.  Counting both would make the probabilities sum past one.
    target_ko = 0.0
    for turn, mass in ko_by_turn.items():
        fainted_first = faint[min(pre_actions + turn - 1, len(faint) - 1)]
        target_ko += mass * (1.0 - fainted_first)
        faint_total += mass * fainted_first

    return CapturePlan(
        move_index=None if move is None else int(move.index),
        move_name=None if move is None else str(move.name),
        weaken_turns=weaken_turns,
        capture_probability=min(1.0, capture),
        active_faint_probability=min(1.0, faint_total),
        target_ko_probability=min(1.0, target_ko),
        expected_balls=expected_balls,
    )


def _escape_is_certain(context: Any) -> bool:
    """Whether the bot can end the encounter before the opponent's next action, every time (a wild battle, legal run, escape certain)."""

    return (
        bool(getattr(context, "can_run", False))
        and getattr(getattr(context, "escape_confidence", None), "name", None) == "HIGH"
        and bool(getattr(context, "is_wild", True))
        and not getattr(context, "is_trainer", False)
    )


def _evaluate_plan_with_abort(
    context: Any,
    config: CaptureConfig,
    balls: list[Any],
    damage: tuple[DamageOutcome, ...],
    move: Any | None,
    weaken_turns: int,
    *,
    truant: bool = False,
    loafing: bool = False,
) -> CapturePlan:
    """Evaluate one plan for a bot that may abort between turns (escape certain).

    ``_evaluate_plan`` charges a plan the faint risk of its whole open-loop sequence: every ball thrown and every turn spent, even though the bot re-plans
    each turn and can run. For a capture that takes several throws against a hard hitter that overstates the risk of the safe first throws enormously
    (a Lv8 Treecko, 25 HP, against a Taillow whose Peck does at most 12, 24 on a critical: throwing a ball now scored about 42% "faint" and the
    encounter was abandoned for a plan that knocks the target out). Here the plan is followed turn by turn over the exact joint distribution of the lead's
    HP and the target's HP, and it stops (the bot runs) before any action that could faint the lead with more than ``abort_step_faint_probability``.
    The first action is always taken and its risk counted in full, so a lead that is already in range gets no benefit from this model. Aborting ends the
    attempt with no further risk and no capture.
    """

    outcomes_for_move = (
        ()
        if move is None
        else move_outcomes(
            int(move.damage_min), int(move.damage_max), float(move.accuracy), points=config.damage_points
        )
    )
    false_swipe = move is not None and getattr(move, "effect", None) == "FALSE_SWIPE"

    def attacks_on(turn: int) -> bool:
        """Whether the opponent attacks on its action in ``turn``: a Truant one only every other action (first, unless it is loafing now)."""

        if not truant:
            return True
        return turn % 2 == 0 if loafing else turn % 2 == 1

    def next_action_faint_probability(hp: int, turn: int) -> float:
        if not attacks_on(turn):
            return 0.0
        return sum(outcome.probability for outcome in damage if outcome.damage >= hp)

    throw_cache: dict[int, list[float]] = {}

    def throws_at(hp: int) -> list[float]:
        if hp not in throw_cache:
            throw_cache[hp] = _throw_probabilities(context, balls, hp, config.max_throws)
        return throw_cache[hp]

    state: dict[tuple[int, int], float] = {(int(context.active_hp), int(context.opponent_hp)): 1.0}
    capture = faint = target_ko = expected_balls = 0.0

    def opponent_acts(own: int, target: int, weight: float, into: dict, turn: int) -> float:
        if not attacks_on(turn):
            into[(own, target)] = into.get((own, target), 0.0) + weight
            return 0.0
        fainted = 0.0
        for hit in damage:
            share = weight * hit.probability
            remaining = own - hit.damage
            if remaining <= 0:
                fainted += share
            else:
                into[(remaining, target)] = into.get((remaining, target), 0.0) + share
        return fainted

    for turn in range(1, weaken_turns + config.max_throws + 1):
        throwing = turn > weaken_turns
        following: dict[tuple[int, int], float] = {}
        for (own, target), probability in state.items():
            if probability < 1e-12:
                continue
            if turn > 1 and next_action_faint_probability(own, turn) > config.abort_step_faint_probability:
                continue  # the bot runs here: no further exposure, no capture
            if not throwing:
                for roll in outcomes_for_move:
                    dealt = min(roll.damage, target - 1) if false_swipe else roll.damage
                    left = target - dealt
                    weight = probability * roll.probability
                    if left <= 0:
                        target_ko += weight
                    else:
                        faint += opponent_acts(own, left, weight, following, turn)
            else:
                throws = throws_at(target)
                index = turn - weaken_turns - 1
                if index >= len(throws):
                    continue  # out of balls
                expected_balls += probability
                capture += probability * throws[index]
                failed = probability * (1.0 - throws[index])
                if failed > 0.0:
                    faint += opponent_acts(own, target, failed, following, turn)
        state = following

    return CapturePlan(
        move_index=None if move is None else int(move.index),
        move_name=None if move is None else str(move.name),
        weaken_turns=weaken_turns,
        capture_probability=min(1.0, capture),
        active_faint_probability=min(1.0, faint),
        target_ko_probability=min(1.0, target_ko),
        expected_balls=expected_balls,
    )


def _usable_balls(context: Any) -> list[Any]:
    return [
        item
        for item in getattr(context, "items", ())
        if getattr(item, "is_capture_ball", False) and int(getattr(item, "quantity", 0) or 0) > 0
    ]


def evaluate_capture_plans(
    context: Any, config: CaptureConfig = CaptureConfig()
) -> tuple[list[CapturePlan], list[Any]] | None:
    """Evaluate every plan, or ``None`` when the battle cannot be modeled soundly."""

    if getattr(context, "battle_objective", None) != "capture":
        return None
    if not (getattr(context, "capture_target", False) and getattr(context, "capture_available", False)):
        return None
    if getattr(context, "is_trainer", False):
        return None
    if not callable(getattr(context, "capture_probability_for_state", None)):
        return None
    if int(getattr(context, "active_hp", 0) or 0) <= 0 or int(getattr(context, "opponent_hp", 0) or 0) <= 0:
        return None
    # Unknown or unsupported opponent behavior cannot support a safety claim.
    if not getattr(context, "opponent_response_facts_complete", True):
        return None
    if getattr(context, "unsupported_opponent_moves", ()):
        return None
    damage = _opponent_turn_outcomes(context, config)
    if damage is None:
        return None
    balls = _usable_balls(context)
    if not balls:
        return None

    opening = _bide_opening(context, own_hit=_best_own_hit(getattr(context, "moves", ())))
    truant = bool(getattr(context, "opponent_truant", False))
    loafing = bool(getattr(context, "opponent_loafing", False))
    # A running Bide changes the opponent's damage turn by turn and keeps the open-loop model; Truant is an action pattern the abort model follows.
    abortable = _escape_is_certain(context) and not opening
    if abortable:
        kwargs = dict(truant=truant, loafing=loafing)
        plans = [_evaluate_plan_with_abort(context, config, balls, damage, None, 0, **kwargs)]
        for move in getattr(context, "moves", ()):
            if not _is_plain_damaging_move(move):
                continue
            for turns in range(1, config.max_weaken_turns + 1):
                plans.append(_evaluate_plan_with_abort(context, config, balls, damage, move, turns, **kwargs))
        return plans, balls

    own_hit = _best_own_hit(getattr(context, "moves", ()))
    tables: dict[int, Any] = {}

    def faint_for(attacks: int):
        # With a Bide running, the release grows with each attack WE make before it, so a plan that only throws balls faces a smaller release than one
        # that weakens first. Judging every plan against the release of an attack it never makes burned Route 102's Seedot (live Ruby run 134200).
        key = attacks if opening else 0
        if key not in tables:
            tables[key] = _faint_table(
                int(context.active_hp),
                damage,
                config.max_weaken_turns + config.max_throws + 1,
                truant=truant,
                loafing=loafing,
                opening=_bide_opening(context, own_hit=own_hit, attacks=attacks) if opening else opening,
            )
        return tables[key]

    plans = [_evaluate_plan(context, config, balls, faint_for(0), None, 0)]
    for move in getattr(context, "moves", ()):
        if not _is_plain_damaging_move(move):
            continue
        for turns in range(1, config.max_weaken_turns + 1):
            plans.append(_evaluate_plan(context, config, balls, faint_for(turns), move, turns))
    return plans, balls


def _worst_case_hit(context: Any, config: CaptureConfig) -> int:
    """Largest single opponent attack, counting a critical hit as an attack."""

    damage = _opponent_turn_outcomes(context, config)
    steady = max((outcome.damage for outcome in damage), default=0) if damage else 0
    return max(steady, _bide_release_ceiling(context, own_hit=_best_own_hit(getattr(context, "moves", ()))))


def _candidate_worst_case_hit(context: Any, config: CaptureConfig, candidate: Any) -> int:
    """Largest single opponent attack against one bench member (a critical counts as an attack)."""

    damage = _candidate_turn_outcomes(context, config, candidate)
    steady = max((outcome.damage for outcome in damage), default=0) if damage else 0
    # A bench member takes the release as its first action in play (the switch is the turn), so none of our attacks precede it.
    return max(steady, _bide_release_ceiling(context, own_hit=0, pre_actions=1))


def _eligible_switches(context: Any, config: CaptureConfig) -> list[Any]:
    """Party members the planner may switch to for a capture.

    A candidate must be able to survive one worst-case opponent attack (it
    takes a hit coming in), the switch must be legal, and no switch may
    already have happened in this stretch of battle (so the lead cannot
    ping-pong). Whether it is *safe enough* is not decided here: every
    eligible candidate's capture plans are scored with their exact faint
    probability, and only plans within the faint bound are chosen. (A hard
    "survive two worst-case hits" test used to decide this and excluded a
    full-HP 24 HP Treecko, whose exact faint risk was 0.0%, for needing more
    than 24.)
    """

    if not getattr(context, "can_switch", False):
        return []
    if int(getattr(context, "switch_streak", 0) or 0) > 0:
        return []
    recent = set(getattr(context, "switch_history", ()) or ())
    return [
        candidate
        for candidate in getattr(context, "switches", ())
        if int(getattr(candidate, "hp", 0) or 0) > _candidate_worst_case_hit(context, config, candidate)
        and getattr(candidate, "party_index", None) not in recent
        and getattr(candidate, "party_index", None) != getattr(context, "active_party_index", None)
    ]


def describe_switch_candidates(context: Any, config: CaptureConfig = CaptureConfig()) -> tuple[str, ...]:
    """One line per bench member saying why it can or cannot be switched to.

    The decision rationale uses this so a log shows what the switch rule saw
    (HP against the worst-case hit) and not only the plan that was chosen.
    """

    members = [
        candidate
        for candidate in getattr(context, "switches", ())
        if getattr(candidate, "party_index", None) != getattr(context, "active_party_index", None)
    ]
    if not members:
        return ("no bench members",)
    if not getattr(context, "can_switch", False):
        return ("switching is not legal now",)
    if int(getattr(context, "switch_streak", 0) or 0) > 0:
        return ("a switch already happened in this stretch of battle",)
    recent = set(getattr(context, "switch_history", ()) or ())
    lines = []
    for candidate in members:
        hp = int(getattr(candidate, "hp", 0) or 0)
        ceiling = _candidate_worst_case_hit(context, config, candidate)
        label = f"{getattr(candidate, 'name', '?')} (slot {getattr(candidate, 'party_index', '?')}) HP {hp}"
        if getattr(candidate, "party_index", None) in recent:
            lines.append(f"{label}: rejected, was just switched out")
        elif hp > ceiling:
            lines.append(
                f"{label}: eligible, survives a worst-case hit (worst hit {ceiling}); "
                "its plan's exact faint risk decides"
            )
        else:
            lines.append(f"{label}: rejected, needs HP > {ceiling} to survive one worst-case hit (worst hit {ceiling})")
    return tuple(lines)


def evaluate_switch_plans(context: Any, config: CaptureConfig, balls: list[Any]) -> list[CapturePlan]:
    """Plans that begin by switching: the incoming Pokémon takes one opponent action first."""

    damage = _opponent_turn_outcomes(context, config)
    if damage is None:
        return []
    plans: list[CapturePlan] = []
    for candidate in _eligible_switches(context, config):
        faint = _faint_table(
            int(candidate.hp),
            _candidate_turn_outcomes(context, config, candidate) or damage,
            config.max_weaken_turns + config.max_throws + 2,
            truant=bool(getattr(context, "opponent_truant", False)),
            loafing=bool(getattr(context, "opponent_loafing", False)),
            opening=_bide_opening(context, own_hit=_best_own_hit(getattr(candidate, "moves", ())), pre_actions=1),
        )
        options: list[tuple[Any | None, int]] = [(None, 0)]
        for move in getattr(candidate, "moves", ()):
            if _is_plain_damaging_move(move):
                options.extend((move, turns) for turns in range(1, config.max_weaken_turns + 1))
        for move, turns in options:
            plan = _evaluate_plan(context, config, balls, faint, move, turns, pre_actions=1)
            plans.append(
                replace(
                    plan,
                    switch_party_index=int(candidate.party_index),
                    switch_name=str(candidate.name),
                )
            )
    return plans


def evaluate_heal_plans(context: Any, config: CaptureConfig, balls: list[Any]) -> list[CapturePlan]:
    """Plans that begin by healing the active Pokémon: the opponent acts during the item turn.

    A hurt lead whose exact faint risk is over the bound can use a recovery item and then continue,
    instead of the encounter being abandoned. The item turn costs one opponent action against the
    *healed* HP, which is the same cost model as a switch. Items are tried weakest first so the
    smallest sufficient heal wins ties (a Potion before a Hyper Potion).
    """

    damage = _opponent_turn_outcomes(context, config)
    if damage is None:
        return []
    active_hp = int(getattr(context, "active_hp", 0) or 0)
    active_max = int(getattr(context, "active_max_hp", 0) or 0)
    if active_hp <= 0 or active_max <= 0 or active_hp >= active_max:
        return []
    items = sorted(
        (
            item
            for item in getattr(context, "items", ())
            if not getattr(item, "is_capture_ball", False)
            and int(getattr(item, "quantity", 0) or 0) > 0
            and (int(getattr(item, "heal_amount", 0) or 0) > 0 or getattr(item, "full_heal", False))
        ),
        key=lambda item: active_max if getattr(item, "full_heal", False) else int(item.heal_amount),
    )
    plans: list[CapturePlan] = []
    seen_hp: set[int] = set()
    for item in items:
        healed = active_max if getattr(item, "full_heal", False) else min(active_max, active_hp + int(item.heal_amount))
        if healed <= active_hp or healed in seen_hp:
            continue  # a stronger item reaching the same HP only wastes more
        seen_hp.add(healed)
        faint = _faint_table(
            healed,
            damage,
            config.max_weaken_turns + config.max_throws + 2,
            truant=bool(getattr(context, "opponent_truant", False)),
            loafing=bool(getattr(context, "opponent_loafing", False)),
            opening=_bide_opening(context, own_hit=_best_own_hit(getattr(context, "moves", ())), pre_actions=1),
        )
        options: list[tuple[Any | None, int]] = [(None, 0)]
        for move in getattr(context, "moves", ()):
            if _is_plain_damaging_move(move):
                options.extend((move, turns) for turns in range(1, config.max_weaken_turns + 1))
        name = str(getattr(getattr(item, "item", None), "name", "healing item"))
        for move, turns in options:
            plan = _evaluate_plan(context, config, balls, faint, move, turns, pre_actions=1)
            plans.append(replace(plan, heal_item=item, heal_name=name, healed_hp=healed))
    return plans


@dataclass(frozen=True, slots=True)
class TrainingFight:
    """The attack to use against a wild Pokémon fought only for experience, and why it is safe."""

    move_index: int
    move_name: str
    turns_to_ko: int
    active_faint_probability: float

    def summary(self) -> str:
        return (
            f"{self.move_name} for about {self.turns_to_ko} turn(s): lead faint risk "
            f"{self.active_faint_probability:.1%}"
        )


_MAX_TRAINING_TURNS = 10


def choose_training_fight(
    context: Any, config: CaptureConfig = CaptureConfig(), *, until_unsafe: bool = False
) -> TrainingFight | None:
    """Pick the attack for a wild training battle when the lead can win it safely, else ``None``.

    The generic search only calls a Run Away line "terminal complete", and with a bench it usually cannot finish
    the fight lines, so it prefers escaping even a Lotad whose only attack does 1 to 2 damage (live run 25: 34
    straight escapes, no experience). A training battle is an optional fight whose point is experience, so
    when the exact faint probability of finishing it with the best attack is within the bound the fight is taken.
    ``None`` defers to the generic search: unknown or unsupported opponent behavior, no attack, or a fight the
    lead cannot win safely (which may rightly flee or switch).

    ``until_unsafe`` asks the weaker question "may the lead attack THIS turn": it judges only the next foe action against the tighter
    ``training_attempt_max_faint_probability``, so a trainee that cannot be shown to finish still takes its own experience and hands the fight
    to a partner only once the next hit could realistically knock it out.
    """

    if getattr(context, "is_trainer", False) or not getattr(context, "is_wild", False):
        return None
    if getattr(context, "capture_target", False) and getattr(context, "capture_available", False):
        return None
    if not getattr(context, "opponent_response_facts_complete", True):
        return None
    if getattr(context, "unsupported_opponent_moves", ()):
        return None
    active_hp = int(getattr(context, "active_hp", 0) or 0)
    opponent_hp = int(getattr(context, "opponent_hp", 0) or 0)
    if active_hp <= 0 or opponent_hp <= 0:
        return None
    if getattr(context, "active_party_index", None) in set(getattr(context, "ceiling_blocked_indices", ()) or ()):
        return None  # at its planned target: this fight's experience would level it past the plan
    damage = _opponent_turn_outcomes(context, config)
    if damage is None:
        return None
    table = _faint_table(
        active_hp,
        damage,
        _MAX_TRAINING_TURNS + 1,
        truant=bool(getattr(context, "opponent_truant", False)),
        loafing=bool(getattr(context, "opponent_loafing", False)),
        opening=_bide_opening(context, own_hit=_best_own_hit(getattr(context, "moves", ()))),
    )
    best: TrainingFight | None = None
    for move in getattr(context, "moves", ()):
        if not _is_plain_damaging_move(move) or getattr(move, "effect", None) == "FALSE_SWIPE":
            continue
        # Conservative: the lowest damage roll, and a miss costs a turn at the move's accuracy.
        accuracy = max(0.05, float(getattr(move, "accuracy", 1.0) or 1.0))
        hits = -(-opponent_hp // max(1, int(move.damage_min)))
        turns = hits if accuracy >= 0.999 else math.ceil(hits / accuracy)
        # An attempt is re-judged every turn and ends by itself, so it may be longer than a fight that must be shown safe to the end.
        if turns > (2 * _MAX_TRAINING_TURNS if until_unsafe else _MAX_TRAINING_TURNS):
            continue
        # The opponent acts after each of our turns before the knockout (conservatively, including the last).
        if until_unsafe:
            faint = table[1]
            if faint > config.training_attempt_max_faint_probability:
                continue
        else:
            faint = table[min(turns, len(table) - 1)]
            if faint > config.training_max_active_faint_probability:
                continue
        fight = TrainingFight(int(move.index), str(move.name), turns, faint)
        if best is None or (fight.turns_to_ko, fight.active_faint_probability) < (
            best.turns_to_ko,
            best.active_faint_probability,
        ):
            best = fight
    return best


# A rotation exposes the partner, not the trainee, so the partner carries the whole safety budget: it must be
# healthy, and its exact faint risk must sit well inside the ordinary training bound (see
# docs/trainee-rotation-design.md). Without a second safe member to take over if it falls, the bound halves again,
# so a fainted partner can never force the trainee in.
ROTATION_MIN_PARTNER_HP_FRACTION = 0.75
ROTATION_MAX_PARTNER_FAINT = 0.05
ROTATION_MAX_PARTNER_FAINT_NO_BACKUP = 0.01
# A chain member only has to survive ONE switch-in hit (it leaves again before it acts): the owner's one concern about the chain.
CHAIN_MAX_SWITCH_IN_FAINT = 0.05
# Participants of one wild training fight, the lead and the finisher included: the starter's share is 1 / this.
TRAINING_MAX_PARTICIPANTS = 4


@dataclass(frozen=True, slots=True)
class TrainingRotation:
    """Switch a stronger partner in so a lead that cannot finish the fight still shares its experience."""

    party_index: int
    name: str
    move_index: int
    move_name: str
    turns_to_ko: int
    partner_faint_probability: float
    backup_available: bool
    # A chain step: this member only shares the experience (it takes the switch-in hit and leaves again); a finisher follows.
    chain: bool = False

    def summary(self) -> str:
        if self.chain:
            return (
                f"{self.name} (slot {self.party_index}) takes the switch-in hit to share the experience before the finisher "
                f"(faint risk on entry {self.partner_faint_probability:.2%})"
            )
        return (
            f"{self.name} (slot {self.party_index}) takes the switch-in hit and finishes with {self.move_name} in "
            f"about {self.turns_to_ko} turn(s): partner faint risk {self.partner_faint_probability:.2%}"
            f"{'' if self.backup_available else ' (no backup member)'}"
        )


def _room_covers_share(context: Any, candidate: Any) -> bool:
    """Whether a member's remaining experience room (below its planned target) covers its share of this fight.

    A member standing at its target level may still help while it has room left in the level, but it must not be pushed over by the fight:
    its share is the foe's reward divided by the participants it would make (everyone sent out so far plus itself). Unknown room (no
    plan, or progress unknown) imposes nothing.
    """

    room = getattr(candidate, "exp_room", None)
    if room is None:
        return True
    participants = len(set(getattr(context, "experience_participants", ()) or ())) + 1
    reward = float(getattr(context, "experience_reward", 0) or 0)
    return room >= reward / max(1, participants)


def _rotation_may_continue(context: Any) -> bool:
    """Whether a training rotation may be chosen now: no switch yet, or a chain in progress.

    The old rule was "no switch yet" (a lead that switched once never switched again: no ping-pong). A chain switches several times, so a
    switch streak is allowed when EVERY switch so far brought in a new participant (the sent-out mask grows with each) and the streak is
    within the chain's length. A ping-pong A -> B -> A adds no participant and is refused.
    """

    streak = int(getattr(context, "switch_streak", 0) or 0)
    if streak == 0:
        return True
    participants = len(set(getattr(context, "experience_participants", ()) or ()))
    return streak < TRAINING_MAX_PARTICIPANTS and participants >= streak + 1


def _chain_is_worth_extending(
    context: Any, config: CaptureConfig, finisher: "TrainingRotation", participants: set, admissible
) -> bool:
    """Whether one more bench member should share this foe's experience before the finisher, by the harm it costs (``participant_limit``).

    The planned participant count for this foe (lead, chain and finisher) comes from the foe's damage and status chance, the finisher's and each
    candidate's HP and entry faint risk, and how much of the finisher's share would be wasted. The chain extends only while it is shorter than
    that count. Unknown facts keep it at the minimum: no foe damage, no finisher record, or no reward and room to judge the waste.
    """

    from modules.nuzlocke.participant_limit import FoeFacts, MemberFacts, plan_participants

    damage = _opponent_turn_outcomes(context, config)
    strongest = _strongest_opponent_move(context)
    finisher_member = next(
        (
            item
            for item in getattr(context, "switches", ())
            if getattr(item, "party_index", None) == finisher.party_index
        ),
        None,
    )
    if not damage or strongest is None or finisher_member is None:
        return False
    expected = sum(outcome.probability * outcome.damage for outcome in damage)
    worst = max((outcome.damage for outcome in damage), default=0)
    status_effects = {"POISON_HIT", "PARALYZE_HIT", "SLEEP", "POISON", "PARALYZE", "TOXIC", "CONFUSE", "BURN_HIT"}
    status = (
        float(getattr(strongest, "secondary_accuracy", 0.0) or 0.0)
        if getattr(strongest, "effect", None) in status_effects
        else 0.0
    )
    foe = FoeFacts(expected, worst, status, float(max(1, finisher.turns_to_ko)))
    # How much of the finisher's remaining room one share would use up. A finisher is only eligible while its room covers its share
    # (``_room_covers_share``), so nothing is lost past its target; the cost is the headroom it spends, which the plan wanted for the members
    # that are behind. Room is the experience it may still gain below its own target, the share is the foe's reward over the participants.
    reward = float(getattr(context, "experience_reward", 0) or 0)
    room = getattr(finisher_member, "exp_room", None)
    if reward <= 0 or room is None or room <= 0:
        leak = 0.0  # unknown: never enlarge the chain on a guess
    else:
        leak = max(0.0, min(1.0, (reward / max(2, len(participants) + 1)) / room))
    plan = plan_participants(
        foe,
        MemberFacts(
            str(finisher.name), int(getattr(finisher_member, "hp", 0) or 0), float(finisher.partner_faint_probability)
        ),
        [
            MemberFacts(str(getattr(item, "name", "")), int(getattr(item, "hp", 0) or 0), float(faint))
            for item, faint in admissible
        ],
        leak=leak,
        max_participants=TRAINING_MAX_PARTICIPANTS,
        already_in=max(0, len(participants) - 1),
    )
    # Everyone sent out so far, plus the finisher, are already counted; the chain extends only while the planned count is larger.
    extend = plan.participants > len(participants) + 1
    from modules.nuzlocke.log_once import log_once

    log_once(
        (
            "participant_plan",
            str(getattr(context, "opponent_name", "")),
            len(participants),
            plan.participants,
            extend,
            round(leak, 1),
        ),
        lambda: (
            "CAMPAIGN_PARTICIPANT_PLAN: "
            f"foe={getattr(context, 'opponent_name', None)!r} so_far={len(participants)} planned={plan.participants} "
            f"extend={extend} finisher={finisher.name!r} leak={leak:.2f} foe_hit_expected={expected:.1f} foe_hit_max={worst} "
            f"candidates={[item.name for item, _ in admissible]!r} harm={plan.harm:.2f}"
        ),
    )
    return extend


def _choose_chain_member(
    context: Any, config: CaptureConfig, finisher: "TrainingRotation"
) -> "TrainingRotation | None":
    """The next bench member to share this fight's experience before the finisher comes in, or ``None``.

    The starter's share of a fight is 1 / participants, so every extra bench member that takes part first dilutes it and levels the bench
    faster than one partner at a time would. A member qualifies when it has not yet been sent out against this foe, is not at its planned
    target, is not the finisher, and survives the one switch-in hit within ``CHAIN_MAX_SWITCH_IN_FAINT``. The lowest level goes first.
    """

    participants = set(getattr(context, "experience_participants", ()) or ())
    if len(participants) >= TRAINING_MAX_PARTICIPANTS - 1:
        return None  # one place is kept for the finisher
    active_index = getattr(context, "active_party_index", None)
    blocked = set(getattr(context, "ceiling_blocked_indices", ()) or ())
    recent = set(getattr(context, "switch_history", ()) or ())
    best = None
    admissible: list = []
    for candidate in getattr(context, "switches", ()):
        index = getattr(candidate, "party_index", None)
        if (
            index in (active_index, finisher.party_index)
            or index in blocked
            or index in participants
            or index in recent
        ):
            continue
        if not _room_covers_share(context, candidate):
            continue
        hp = int(getattr(candidate, "hp", 0) or 0)
        if hp <= 0:
            continue
        outcomes = _candidate_turn_outcomes(context, config, candidate)
        if outcomes is None:
            continue
        if hp <= max((outcome.damage for outcome in outcomes), default=0):
            continue  # the worst entry hit would knock it out
        faint = _faint_table(
            hp,
            outcomes,
            2,
            truant=bool(getattr(context, "opponent_truant", False)),
            loafing=bool(getattr(context, "opponent_loafing", False)),
            opening=_bide_opening(context, own_hit=0, pre_actions=1),
        )[1]
        if faint > CHAIN_MAX_SWITCH_IN_FAINT:
            continue
        level = getattr(candidate, "level", None)
        key = (int(level) if isinstance(level, int) else 999, int(getattr(candidate, "max_hp", 0) or 0), int(index))
        admissible.append((candidate, faint))
        if best is None or key < best[0]:
            best = (key, candidate, faint)
    if best is None:
        return None
    if not _chain_is_worth_extending(context, config, finisher, participants, admissible):
        return None
    _key, candidate, faint = best
    return TrainingRotation(int(candidate.party_index), str(candidate.name), -1, "", 0, float(faint), True, chain=True)


def choose_training_rotation(context: Any, config: CaptureConfig = CaptureConfig()) -> TrainingRotation | None:
    """Pick a partner to rotate in for a wild training fight the lead cannot finish, else ``None``.

    The lead (the trainee) leaves before the foe acts, so it takes no damage; the partner takes one foe action
    on entry and then finishes the fight. Returns ``None`` when the lead can finish safely itself (the caller
    tries :func:`choose_training_fight` first), when the foe can punish the swap-out (Pursuit, a trapping
    ability), when its moves are not fully known, or when no healthy partner clears the stricter faint bound.
    """

    if getattr(context, "is_trainer", False) or not getattr(context, "is_wild", False):
        return None
    if getattr(context, "capture_target", False) and getattr(context, "capture_available", False):
        return None
    if getattr(context, "swap_out_hazard", None):
        return None
    if not getattr(context, "opponent_response_facts_complete", True):
        return None
    if getattr(context, "unsupported_opponent_moves", ()):
        return None
    if not getattr(context, "can_switch", False) or not _rotation_may_continue(context):
        return None
    opponent_hp = int(getattr(context, "opponent_hp", 0) or 0)
    if opponent_hp <= 0 or int(getattr(context, "active_hp", 0) or 0) <= 0:
        return None
    damage = _opponent_turn_outcomes(context, config)
    if damage is None:
        return None
    recent = set(getattr(context, "switch_history", ()) or ())
    active_index = getattr(context, "active_party_index", None)
    blocked = set(getattr(context, "ceiling_blocked_indices", ()) or ())
    bench = [
        candidate
        for candidate in getattr(context, "switches", ())
        if getattr(candidate, "party_index", None) != active_index
        and getattr(candidate, "party_index", None) not in blocked  # at its planned target: it must not be leveled
        and int(getattr(candidate, "hp", 0) or 0) > 0
        and _room_covers_share(context, candidate)
    ]
    best: TrainingRotation | None = None
    for candidate in bench:
        if getattr(candidate, "party_index", None) in recent:
            continue
        hp = int(candidate.hp)
        max_hp = int(getattr(candidate, "max_hp", 0) or 0)
        if max_hp <= 0 or hp < ROTATION_MIN_PARTNER_HP_FRACTION * max_hp:
            continue
        if hp <= _candidate_worst_case_hit(context, config, candidate):
            continue
        backup = any(
            other is not candidate
            and int(getattr(other, "hp", 0) or 0)
            >= ROTATION_MIN_PARTNER_HP_FRACTION * int(getattr(other, "max_hp", 0) or 1)
            for other in bench
        )
        bound = ROTATION_MAX_PARTNER_FAINT if backup else ROTATION_MAX_PARTNER_FAINT_NO_BACKUP
        outcomes = _candidate_turn_outcomes(context, config, candidate) or damage
        table = _faint_table(
            hp,
            outcomes,
            _MAX_TRAINING_TURNS + 2,
            truant=bool(getattr(context, "opponent_truant", False)),
            loafing=bool(getattr(context, "opponent_loafing", False)),
            opening=_bide_opening(context, own_hit=_best_own_hit(getattr(candidate, "moves", ())), pre_actions=1),
        )
        for move in getattr(candidate, "moves", ()):
            if not _is_plain_damaging_move(move) or getattr(move, "effect", None) == "FALSE_SWIPE":
                continue
            accuracy = max(0.05, float(getattr(move, "accuracy", 1.0) or 1.0))
            hits = -(-opponent_hp // max(1, int(move.damage_min)))
            turns = hits if accuracy >= 0.999 else math.ceil(hits / accuracy)
            if turns > _MAX_TRAINING_TURNS:
                continue
            # One foe action on entry, then one after each of our attacks (conservatively including the last).
            faint = table[min(1 + turns, len(table) - 1)]
            if faint > bound:
                continue
            rotation = TrainingRotation(
                int(candidate.party_index), str(candidate.name), int(move.index), str(move.name), turns, faint, backup
            )
            if best is None or (rotation.partner_faint_probability, rotation.turns_to_ko) < (
                best.partner_faint_probability,
                best.turns_to_ko,
            ):
                best = rotation
    if best is None:
        return None  # no finisher can be reached, so nothing is switched at all (a chain needs somewhere to end)
    return _choose_chain_member(context, config, best) or best


# A trainee brought in for a lead that has nothing to gain: the same bars as every other training switch, with margin on top. It must be healthy,
# survive the entry hit with half as much HP again to spare (the worst-case hit, a critical counted, times ``TRAINEE_SWITCH_HIT_MARGIN``), and
# its exact faint probability over the whole time it would need to finish the foe alone must sit inside the ordinary training bound
# (``CaptureConfig.training_max_active_faint_probability``), with the entry hit counted as a foe action.
TRAINEE_SWITCH_HIT_MARGIN = 1.5


@dataclass(frozen=True, slots=True)
class TraineeSwitchIn:
    """Switch the member that needs the experience in for a lead whose fight would earn nothing."""

    party_index: int
    name: str
    move_name: str
    turns_to_ko: int
    faint_probability: float
    finishes_alone: bool = True

    def summary(self) -> str:
        if self.finishes_alone:
            return (
                f"{self.name} comes in and finishes with {self.move_name} in {self.turns_to_ko} turn(s) "
                f"(faint risk including the entry hit {self.faint_probability:.1%})"
            )
        return (
            f"{self.name} comes in and attacks with {self.move_name} while the next foe action cannot realistically knock it out "
            f"(faint risk over the entry hit and that action {self.faint_probability:.1%}); a partner finishes, or it leaves again"
        )


def choose_trainee_switch_in(context: Any, config: CaptureConfig = CaptureConfig()) -> TraineeSwitchIn | None:
    """A bench member to take over from a lead that is at its planned target, or ``None`` when no member clears the bar.

    Supervised run 181116: Robert the Pidgey, at its target, fled 53 wild fights it would have won with no risk because winning earned it nothing,
    while Rodney the Bulbasaur, the trainee, waited in the party. Only a member below its own target may come in, and it must clear
    ``TRAINEE_SWITCH_HIT_MARGIN`` times the worst-case hit, ``ROTATION_MIN_PARTNER_HP_FRACTION`` of its HP, no swap-out hazard, and the exact faint bound
    for finishing the fight alone after the entry hit. The lowest level among those that clear it goes first (the one with most to gain).
    """

    if getattr(context, "is_trainer", False) or not getattr(context, "is_wild", False):
        return None
    if getattr(context, "capture_target", False) and getattr(context, "capture_available", False):
        return None
    if getattr(context, "swap_out_hazard", None) or not getattr(context, "can_switch", False):
        return None
    if getattr(context, "active_party_index", None) not in set(getattr(context, "ceiling_blocked_indices", ()) or ()):
        return None  # the lead can earn experience itself: nothing to hand over
    if not getattr(context, "opponent_response_facts_complete", True) or getattr(
        context, "unsupported_opponent_moves", ()
    ):
        return None
    if not _rotation_may_continue(context):
        return None
    opponent_hp = int(getattr(context, "opponent_hp", 0) or 0)
    if opponent_hp <= 0:
        return None
    blocked = set(getattr(context, "ceiling_blocked_indices", ()) or ())
    recent = set(getattr(context, "switch_history", ()) or ())
    best: tuple | None = None
    for candidate in getattr(context, "switches", ()):
        index = getattr(candidate, "party_index", None)
        if (
            index is None
            or index == getattr(context, "active_party_index", None)
            or index in blocked
            or index in recent
        ):
            continue
        hp = int(getattr(candidate, "hp", 0) or 0)
        max_hp = int(getattr(candidate, "max_hp", 0) or 0)
        if max_hp <= 0 or hp < ROTATION_MIN_PARTNER_HP_FRACTION * max_hp or not _room_covers_share(context, candidate):
            continue
        if hp <= TRAINEE_SWITCH_HIT_MARGIN * _candidate_worst_case_hit(context, config, candidate):
            continue
        outcomes = _candidate_turn_outcomes(context, config, candidate)
        if outcomes is None:
            continue
        table = _faint_table(
            hp,
            outcomes,
            _MAX_TRAINING_TURNS + 2,
            truant=bool(getattr(context, "opponent_truant", False)),
            loafing=bool(getattr(context, "opponent_loafing", False)),
            opening=_bide_opening(context, own_hit=_best_own_hit(getattr(candidate, "moves", ())), pre_actions=1),
        )
        for move in getattr(candidate, "moves", ()):
            if not _is_plain_damaging_move(move) or getattr(move, "effect", None) == "FALSE_SWIPE":
                continue
            accuracy = max(0.05, float(getattr(move, "accuracy", 1.0) or 1.0))
            hits = -(-opponent_hp // max(1, int(move.damage_min)))
            turns = hits if accuracy >= 0.999 else math.ceil(hits / accuracy)
            if turns > 2 * _MAX_TRAINING_TURNS:
                continue
            # It may come in to finish the fight alone (the whole fight inside the ordinary training bound, the entry hit counted), or, like any
            # trainee, to attack for as long as the next foe action cannot realistically knock it out (the tighter attempt bound, entry hit
            # counted); the turn-by-turn rules then hand the fight to a finisher or send it away once that stops holding.
            finishes = (
                turns <= _MAX_TRAINING_TURNS
                and table[min(1 + turns, len(table) - 1)] <= config.training_max_active_faint_probability
            )
            attempts = table[2] <= config.training_attempt_max_faint_probability
            if not (finishes or attempts):
                continue
            faint = table[min(1 + turns, len(table) - 1)] if finishes else table[2]
            key = (int(getattr(candidate, "level", 0) or 0), faint, turns)
            if best is None or key < best[0]:
                best = (key, TraineeSwitchIn(int(index), str(candidate.name), str(move.name), turns, faint, finishes))
    return None if best is None else best[1]


def _best(plans: list[CapturePlan], config: CaptureConfig) -> CapturePlan:
    best_capture = max(plan.capture_probability for plan in plans)
    contenders = [plan for plan in plans if best_capture - plan.capture_probability <= config.tie_epsilon]
    return min(
        contenders,
        key=lambda plan: (
            plan.active_faint_probability,
            plan.expected_balls,
            plan.weaken_turns,
            -plan.capture_probability,
        ),
    )


def choose_capture_plan(context: Any, config: CaptureConfig = CaptureConfig()) -> CaptureChoice | None:
    """Pick the plan to act on, or ``None`` to defer to the generic search.

    In order: the best lead plan within the faint bound; otherwise the best
    plan that starts by switching to a member who can take two hits; otherwise
    the least risky plan overall, marked as risk accepted.
    """

    evaluated = evaluate_capture_plans(context, config)
    if evaluated is None:
        return None
    lead_plans, balls = evaluated
    # The first action of a "throw" plan is the ball with the best odds now.
    ball = max(balls, key=lambda item: _catch_probability(context, item, int(context.opponent_hp)))

    def within_bound(plans: list[CapturePlan]) -> list[CapturePlan]:
        return [plan for plan in plans if plan.active_faint_probability <= config.max_active_faint_probability]

    def others_of(chosen: CapturePlan, plans: list[CapturePlan]) -> tuple[CapturePlan, ...]:
        return tuple(
            sorted(
                (plan for plan in plans if plan is not chosen),
                key=lambda plan: (-plan.capture_probability, plan.active_faint_probability),
            )[:4]
        )

    admissible = within_bound(lead_plans)
    if admissible:
        chosen = _best(admissible, config)
        return CaptureChoice(chosen, ball, others_of(chosen, lead_plans))

    switch_plans = evaluate_switch_plans(context, config, balls)
    admissible_switches = within_bound(switch_plans)
    heal_plans = evaluate_heal_plans(context, config, balls)
    everything = lead_plans + switch_plans + heal_plans
    if admissible_switches:
        chosen = _best(admissible_switches, config)
        return CaptureChoice(chosen, ball, others_of(chosen, everything))

    # A switch is free and an item is a resource, so healing comes only after switching has failed.
    admissible_heals = within_bound(heal_plans)
    if admissible_heals:
        chosen = _best(admissible_heals, config)
        return CaptureChoice(chosen, ball, others_of(chosen, everything))

    # Fleeing burns the area's only first encounter, so before it the best bench catcher gets a modestly higher bound, never past the cap.
    relaxed = min(
        config.max_active_faint_probability + config.bench_catcher_extra_faint_probability,
        config.bench_catcher_faint_cap,
    )
    relaxed_switches = [plan for plan in switch_plans if plan.active_faint_probability <= relaxed]
    if relaxed > config.max_active_faint_probability and relaxed_switches:
        chosen = _best(relaxed_switches, config)
        return CaptureChoice(chosen, ball, others_of(chosen, everything), relaxed_bench_bound=relaxed)

    # Nothing meets the bound: take the least risky plan, and say so.
    chosen = min(
        everything,
        key=lambda plan: (
            plan.active_faint_probability,
            -plan.capture_probability,
            plan.expected_balls,
        ),
    )
    return CaptureChoice(chosen, ball, others_of(chosen, everything), risk_accepted=True)


__all__ = [
    "TrainingFight",
    "TrainingRotation",
    "choose_training_fight",
    "choose_training_rotation",
    "CaptureChoice",
    "CaptureConfig",
    "CapturePlan",
    "CaptureSolverResult",
    "choose_capture_plan",
    "evaluate_capture_plans",
    "evaluate_heal_plans",
    "describe_switch_candidates",
    "evaluate_switch_plans",
]
