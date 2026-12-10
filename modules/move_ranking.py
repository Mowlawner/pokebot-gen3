"""Rank a Pokémon's known moves, and decide which one gives way for a new move, from what each move does against the opponents ahead.

The campaign's earlier decision asked a bounded battle search whether each candidate move set "resolved" against the next fights. A set
that was slow to search (a 95%-accurate Tackle doubles the tree) failed to resolve and was dropped, so the best attack was forgotten instead of
a status move that does nothing for that Pokémon (supervised run 221604, Henry the Beautifly). Search speed is not move quality.

This module judges moves by their effect, with nothing to tune but a handful of documented weights, and is pure: the caller supplies the
damage model, the party and the opponent pool.

How a set is valued against ONE opponent. A deterministic expected-value fight is played out for a few simple plans (just attack with the best
move, or spend one to three turns first on a status move, or heal once when low) and the best plan wins. The result is the Pokémon's remaining
HP fraction when it wins, and the negative of the opponent's remaining HP fraction when it loses. So a move is worth exactly what it changes in the
fight, with accuracy, stats, STAB, type effectiveness, drain and turn order all inside it:

* an attack is worth its expected damage (accuracy included) and any drain or poison it adds;
* Harden is worth the damage it saves over the rest of the fight minus the free hit taken on the setup turn, so it pays for a sturdy Pokémon in a
  long fight and never for a frail one in a short one;
* String Shot is worth the turn order it flips (the foe's speed at -1 is two thirds), which is nothing when we already move first and
  little when the flip only saves the hit the setup turn cost;
* sleep, paralysis, poison, confusion, Leech Seed and healing are valued the same way, by what they change in the fight.

A set's value is the weighted mean over the pool. The team matters as well: the value of the team's best Pokémon against each opponent is added,
so a move that is the party's only answer to something is worth what the party loses without it, and the last move that is the party's only
super-effective coverage of an opponent that matters is never forgotten.

Moves the model cannot value (Protect, Substitute, weather, ...) are never the first to go. HM moves, False Swipe, capture-helping status
(sleep, paralysis) and a Pokémon's only attack are protected.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

# Weights. The team's best-of value counts as much as the member's own; the weights are the only constants besides the game's own stage ratios.
TEAM_WEIGHT = 1.0
# A replacement must beat keeping the current set by at least this much (a fight outcome is in -1..1), else the new move is declined.
MIN_GAIN = 0.02
# Two sets within this are tied and the tie is broken by the move's own merits.
TIE = 0.005
# An opponent counts for the "only super-effective coverage" guard when it holds at least this much of the pool's weight.
GUARD_MIN_WEIGHT = 0.15
PP_SHORTFALL_WEIGHT = 0.5
MAX_TURNS = 24

# Stage multipliers (Gen III): +1 = x1.5, +2 = x2, -1 = x2/3, -2 = x1/2.
UP = {1: 1.5, 2: 2.0}
DOWN = {1: 2.0 / 3.0, 2: 0.5}

SELF_UP = {  # effect -> (stat, stages)
    "ATTACK_UP": ("attack", 1),
    "ATTACK_UP_2": ("attack", 2),
    "DEFENSE_UP": ("defence", 1),
    "DEFENSE_UP_2": ("defence", 2),
    "DEFENSE_CURL": ("defence", 1),
    "SPEED_UP_2": ("speed", 2),
    "SPECIAL_ATTACK_UP": ("special_attack", 1),
    "SPECIAL_DEFENSE_UP_2": ("special_defence", 2),
}
FOE_DOWN = {  # effect -> (stat, stages)
    "ATTACK_DOWN": ("attack", 1),
    "ATTACK_DOWN_2": ("attack", 2),
    "DEFENSE_DOWN": ("defence", 1),
    "DEFENSE_DOWN_2": ("defence", 2),
    "SPEED_DOWN": ("speed", 1),
    "SPEED_DOWN_2": ("speed", 2),
    "SPECIAL_DEFENSE_DOWN_2": ("special_defence", 2),
    "ACCURACY_DOWN": ("accuracy", 1),
}
STATUS_INFLICT = {"SLEEP", "PARALYZE", "POISON", "TOXIC", "CONFUSE", "LEECH_SEED"}
HEAL = {"RESTORE_HP", "SOFTBOILED"}
DRAIN = {"ABSORB", "DREAM_EATER"}
POISON_HIT = {"POISON_HIT"}
# Their effect is not modelled: never the first move to give way.
UNMODELLED = {
    "PROTECT",
    "SUBSTITUTE",
    "REFLECT",
    "LIGHT_SCREEN",
    "MIST",
    "HAZE",
    "SPLASH",
    "TRANSFORM",
    "MIMIC",
    "METRONOME",
    "MIRROR_MOVE",
    "LOCK_ON",
    "FORESIGHT",
    "DISABLE",
    "HEAL_BELL",
    "TELEPORT",
    "ROAR",
    "MEAN_LOOK",
    "MINIMIZE",
    "EVASION_UP",
    "FOCUS_ENERGY",
    "BIDE",
    "COUNTER",
    "MIRROR_COAT",
    "ENDEAVOR",
    "SPITE",
    "ENCORE",
    "SNATCH",
    "CURSE",
}
CAPTURE_HELPERS = {"SLEEP", "PARALYZE"}


@dataclass(frozen=True, slots=True)
class Fighter:
    """What the fight model needs of a Pokémon: types, level, HP and stats (``attack`` ... ``speed``) as the damage model reads them."""

    name: str
    types: tuple
    level: int
    total_hp: int
    stats: object
    species: object = None
    ability: object = None

    @property
    def current_hp(self) -> int:
        return self.total_hp


@dataclass(frozen=True, slots=True)
class Opponent:
    label: str
    fighter: Fighter
    moves: tuple  # the moves it is known or likely to use
    weight: float = 1.0
    heavy: bool = False  # a boss member: counts for the coverage guard whatever its weight


@dataclass(frozen=True, slots=True)
class SetEvaluation:
    label: str
    moves: tuple[str, ...]
    member_value: float
    team_value: float
    score: float
    per_opponent: tuple[tuple[str, float], ...]
    replaced_index: int | None = None

    def summary(self) -> str:
        return f"{self.label}: score={self.score:.3f} (own {self.member_value:.3f} + team {self.team_value:.3f}) moves={list(self.moves)}"


@dataclass(frozen=True, slots=True)
class MoveRanking:
    replacement_index: int  # 0-3: the move to forget; 4: decline the new move
    reason: str
    evaluations: tuple[SetEvaluation, ...]
    protected: tuple[int, ...]


def _name(move) -> str:
    return str(getattr(move, "name", "") or "")


def _effect(move) -> str:
    return str(getattr(move, "effect", "") or "").upper()


def _power(move) -> int:
    return int(getattr(move, "base_power", 0) or 0)


def _accuracy(move) -> float:
    try:
        return max(0.0, min(1.0, float(getattr(move, "accuracy", 1.0))))
    except (TypeError, ValueError):
        return 1.0


def _stat(fighter, name: str) -> float:
    return float(max(1, int(getattr(getattr(fighter, "stats", None), name, 1) or 1)))


def _is_physical(move) -> bool:
    return bool(getattr(getattr(move, "type", None), "is_physical", True))


def is_modelled(move) -> bool:
    """Whether the fight model knows what this move does (an attack, or a status effect it plays out)."""

    effect = _effect(move)
    if _power(move) > 0:
        return True
    if effect in UNMODELLED:
        return False
    return effect in SELF_UP or effect in FOE_DOWN or effect in STATUS_INFLICT or effect in HEAL


def _effectiveness(move, defender) -> float:
    kind = getattr(move, "type", None)
    value = 1.0
    for defender_type in getattr(defender, "types", ()) or ():
        try:
            value *= kind.get_effectiveness_against(defender_type)
        except (AttributeError, TypeError, ValueError):
            return 1.0
    return value


def expected_hit(move, attacker: Fighter, defender: Fighter, damage_range: Callable) -> float:
    """Expected damage of one use, accuracy included, in HP."""

    if _power(move) <= 0:
        return 0.0
    low, high, _critical = damage_range(move, attacker, defender)
    return (low + high) / 2.0 * _accuracy(move)


def _best_attack(moves: Sequence, attacker: Fighter, defender: Fighter, damage_range: Callable):
    best = None
    for move in moves:
        if move is None:
            continue
        damage = expected_hit(move, attacker, defender, damage_range)
        if damage > 0 and (best is None or damage > best[0]):
            best = (damage, move)
    return best


def _faster(my_speed: float, foe_speed: float) -> bool:
    return my_speed > foe_speed  # a tie goes to the foe: the cautious reading


def play_fight(
    plan: tuple,
    me: Fighter,
    foe: Fighter,
    my_moves: Sequence,
    foe_moves: Sequence,
    damage_range: Callable,
) -> float:
    """Play one deterministic expected-value fight. ``plan`` is ``(status_move_or_None, setup_uses, attack_move_or_None)``; returns -1..1."""

    attack = None
    if len(plan) > 2 and plan[2] is not None:
        damage = expected_hit(plan[2], me, foe, damage_range)
        attack = (damage, plan[2]) if damage > 0 else None
    elif len(plan) <= 2:
        attack = _best_attack(my_moves, me, foe, damage_range)
    foe_attack = _best_attack(foe_moves, foe, me, damage_range)
    foe_hit = 0.0 if foe_attack is None else foe_attack[0] / me.total_hp
    foe_physical = True if foe_attack is None else _is_physical(foe_attack[1])
    if attack is None and plan[0] is None:
        return -1.0
    my_hit = 0.0 if attack is None else attack[0] / foe.total_hp
    drain = 0.5 if attack is not None and _effect(attack[1]) in DRAIN else 0.0
    poison_chance = (
        float(getattr(attack[1], "secondary_accuracy", 0.0) or 0.0)
        if attack is not None and _effect(attack[1]) in POISON_HIT
        else 0.0
    )
    attack_physical = True if attack is None else _is_physical(attack[1])

    mine = {"attack": 1.0, "defence": 1.0, "speed": 1.0, "special_attack": 1.0, "special_defence": 1.0}
    theirs = {"attack": 1.0, "defence": 1.0, "speed": 1.0, "special_defence": 1.0, "accuracy": 1.0}
    h, f = 1.0, 1.0
    foe_skip = 0.0
    foe_dot = 0.0  # fraction of the foe's HP lost each turn to poison
    foe_damage_mult = 1.0
    status, uses = plan[0], plan[1]
    remaining_setup = uses if status is not None else 0
    healed = False
    poisoned = 0.0

    def our_speed():
        return _stat(me, "speed") * mine["speed"]

    def foe_speed():
        return _stat(foe, "speed") * theirs["speed"]

    for _turn in range(MAX_TURNS):
        order_first = _faster(our_speed(), foe_speed())

        def our_action() -> None:
            nonlocal h, f, remaining_setup, healed, foe_skip, foe_dot, foe_damage_mult, poisoned
            if remaining_setup > 0 and status is not None:
                remaining_setup -= 1
                effect = _effect(status)
                accuracy = _accuracy(status)
                if effect in SELF_UP:
                    stat, stages = SELF_UP[effect]
                    mine[stat] *= UP[stages]
                elif effect in FOE_DOWN:
                    stat, stages = FOE_DOWN[effect]
                    theirs[stat] *= (DOWN[stages] - 1.0) * accuracy + 1.0
                elif effect == "SLEEP":
                    foe_skip += 2.0 * accuracy
                elif effect == "PARALYZE":
                    theirs["speed"] *= 1.0 - 0.75 * accuracy
                    foe_damage_mult *= 1.0 - 0.25 * accuracy
                elif effect in ("POISON", "TOXIC"):
                    foe_dot = max(foe_dot, (1.0 / 8.0) * accuracy)
                elif effect == "CONFUSE":
                    foe_damage_mult *= 1.0 - 0.25 * accuracy
                elif effect == "LEECH_SEED":
                    foe_dot = max(foe_dot, (1.0 / 8.0) * accuracy)
                elif effect in HEAL:
                    h = min(1.0, h + 0.5)
                return
            if h < 0.5 and not healed and status is not None and _effect(status) in HEAL and uses == 0:
                healed = True
                h = min(1.0, h + 0.5)
                return
            if attack is None:
                return
            stat_name = "attack" if attack_physical else "special_attack"
            foe_def = "defence" if attack_physical else "special_defence"
            scale = mine[stat_name] / theirs.get(foe_def, 1.0)
            dealt = my_hit * scale
            f -= dealt
            if drain:
                h = min(1.0, h + drain * dealt * foe.total_hp / me.total_hp)
            if poison_chance:
                poisoned = 1.0 - (1.0 - poisoned) * (1.0 - poison_chance)
                foe_dot = max(foe_dot, poisoned * (1.0 / 8.0))

        def foe_action() -> None:
            nonlocal h, foe_skip, f
            if foe_skip >= 1.0:
                foe_skip -= 1.0
            else:
                share = 1.0 - foe_skip
                foe_skip = 0.0
                defend = mine["defence" if foe_physical else "special_defence"]
                attack_mult = theirs["attack"] if foe_physical else 1.0
                h -= foe_hit * share * foe_damage_mult * attack_mult * theirs["accuracy"] / defend
            f -= foe_dot

        if order_first:
            our_action()
            if f <= 0:
                return max(0.0, h)
            foe_action()
            if h <= 0:
                return -max(0.0, f)
            if f <= 0:
                return max(0.0, h)
        else:
            foe_action()
            if h <= 0:
                return -max(0.0, f)
            our_action()
            if f <= 0:
                return max(0.0, h)
    return -max(0.0, f)  # the fight did not end: no win


def _plans(
    moves: Sequence, me: Fighter | None = None, foe: Fighter | None = None, damage_range: Callable | None = None
) -> list[tuple]:
    """Every plan worth playing: which attack to repeat (each damaging move in turn: drain and poison can beat raw damage) and which status
    move, if any, to spend turns on first."""

    attacks = [move for move in moves if move is not None and _power(move) > 0]
    if me is not None and foe is not None and damage_range is not None:
        attacks = [move for move in attacks if expected_hit(move, me, foe, damage_range) > 0]
    attacks = attacks or [None]
    statuses: list[tuple] = [(None, 0)]
    for move in moves:
        if move is None or _power(move) > 0 or not is_modelled(move):
            continue
        effect = _effect(move)
        if effect in HEAL:
            statuses.append((move, 0))
        elif effect in SELF_UP or effect in FOE_DOWN:
            statuses.extend((move, uses) for uses in (1, 2, 3))
        else:
            statuses.append((move, 1))
    return [(status, uses, attack) for status, uses in statuses for attack in attacks]


def fight_value(moves: Sequence, me: Fighter, opponent: Opponent, damage_range: Callable) -> float:
    """The best plan's outcome of ``me`` with ``moves`` against one opponent."""

    return max(
        play_fight(plan, me, opponent.fighter, moves, opponent.moves, damage_range)
        for plan in _plans(moves, me, opponent.fighter, damage_range)
    )


def set_value(
    moves: Sequence, me: Fighter, pool: Sequence[Opponent], damage_range: Callable
) -> tuple[float, tuple[tuple[str, float], ...]]:
    total = sum(max(0.0, opponent.weight) for opponent in pool) or 1.0
    per = tuple((opponent.label, fight_value(moves, me, opponent, damage_range)) for opponent in pool)
    mean = sum(value * max(0.0, opponent.weight) for (_, value), opponent in zip(per, pool)) / total
    return mean, per


def team_value(team: Sequence[tuple[Fighter, Sequence]], pool: Sequence[Opponent], damage_range: Callable) -> float:
    """Mean over the pool of the best fight value any team member reaches (each with its own stats and moves)."""

    total = sum(max(0.0, opponent.weight) for opponent in pool) or 1.0
    value = 0.0
    for opponent in pool:
        best = max((fight_value(moves, member, opponent, damage_range) for member, moves in team), default=-1.0)
        value += best * max(0.0, opponent.weight)
    return value / total


def _is_hm(move) -> bool:
    item = getattr(move, "tm_hm", None)
    return str(getattr(item, "name", "")).upper().startswith("HM")


def protected_slots(
    existing: Sequence, new_move, others: Sequence[Sequence], pool: Sequence[Opponent], me: Fighter
) -> frozenset[int]:
    """Slots that must keep their move: HM, False Swipe, capture-helping status, the only attack, and unique super-effective coverage."""

    keep: set[int] = set()
    damaging = [i for i, move in enumerate(existing) if move is not None and _power(move) > 0]
    total = sum(max(0.0, opponent.weight) for opponent in pool) or 1.0
    for index, move in enumerate(existing):
        if move is None:
            continue
        effect = _effect(move)
        if _is_hm(move) or effect == "FALSE_SWIPE" or effect in CAPTURE_HELPERS:
            keep.add(index)
    if len(damaging) == 1:
        keep.add(damaging[0])
    for index in damaging:
        move = existing[index]
        for opponent in pool:
            if not (opponent.heavy or opponent.weight / total >= GUARD_MIN_WEIGHT):
                continue
            if _effectiveness(move, opponent.fighter) <= 1.0:
                continue
            others_cover = any(
                other is not None
                and other is not move
                and _power(other) > 0
                and _effectiveness(other, opponent.fighter) > 1.0
                for group in (existing, *others)
                for other in group
            )
            new_covers = (
                new_move is not None and _power(new_move) > 0 and _effectiveness(new_move, opponent.fighter) > 1.0
            )
            if not others_cover and not new_covers:
                keep.add(index)
                break
    return frozenset(keep)


def pp_shortfall(moves: Sequence, me: Fighter, pool: Sequence[Opponent], damage_range: Callable) -> float:
    """How much of the pool the damaging moves' PP cannot finish, in opponents (0.0 when it all fits); greedy and deliberately simple."""

    pp = {i: float(getattr(m, "pp", 1) or 1) for i, m in enumerate(moves) if m is not None and _power(m) > 0}
    short = 0.0
    for opponent in pool:
        remaining = float(opponent.fighter.total_hp)
        while remaining > 0:
            options = [
                (expected_hit(moves[i], me, opponent.fighter, damage_range), i) for i, left in pp.items() if left > 0
            ]
            options = [item for item in options if item[0] > 0]
            if not options:
                short += remaining / max(1.0, float(opponent.fighter.total_hp)) * max(0.0, opponent.weight)
                break
            damage, index = max(options)
            pp[index] -= 1
            remaining -= damage
    return short / (sum(max(0.0, o.weight) for o in pool) or 1.0)


def rank_known_moves(
    existing: Sequence, me: Fighter, pool: Sequence[Opponent], damage_range: Callable
) -> list[tuple[str, float, bool]]:
    """Each known move with what the set loses without it (``own value`` drop) and whether the model values it: the retention ranking."""

    base, _ = set_value(existing, me, pool, damage_range)
    ranked = []
    for index, move in enumerate(existing):
        if move is None:
            continue
        without = tuple(item for i, item in enumerate(existing) if i != index)
        value, _ = set_value(without, me, pool, damage_range)
        ranked.append((_name(move), base - value, is_modelled(move)))
    return sorted(ranked, key=lambda item: -item[1])


def choose_replacement(
    existing: Sequence,
    new_move,
    me: Fighter,
    pool: Sequence[Opponent],
    damage_range: Callable,
    *,
    others: Sequence[tuple[Fighter, Sequence]] = (),
    banned: Iterable[str] = (),
) -> MoveRanking:
    """Which move to forget for ``new_move`` (0-3), or 4 to decline, judged by effect against ``pool`` and by what the team keeps covering."""

    banned = frozenset(banned)
    existing = tuple(existing)[:4]
    name = _name(new_move)
    if new_move is None or name in banned:
        return MoveRanking(4, f"declined {name or 'unknown move'}: it is banned", (), ())
    if any(_name(move) == name for move in existing if move is not None):
        return MoveRanking(4, f"declined duplicate move {name}", (), ())
    if len(existing) < 4 or any(move is None for move in existing):
        index = next((i for i in range(4) if i >= len(existing) or existing[i] is None), 4)
        return MoveRanking(index, f"filled an empty slot with {name}", (), ())
    if not pool:
        return MoveRanking(4, f"declined {name}: no opponents are known to judge it against", (), ())

    other_sets = tuple(moves for _member, moves in others)
    protected = protected_slots(existing, new_move, other_sets, pool, me)
    team_others = tuple(others)
    candidates = [i for i in range(4) if i not in protected]
    modelled = [i for i in candidates if is_modelled(existing[i])]
    pool_candidates = modelled or candidates  # an unmodelled move goes only when nothing else can

    def evaluate(label: str, moves: tuple, replaced: int | None) -> SetEvaluation:
        member, per = set_value(moves, me, pool, damage_range)
        team = team_value(((me, moves), *team_others), pool, damage_range) if team_others else member
        shortfall = pp_shortfall(moves, me, pool, damage_range)
        score = member + TEAM_WEIGHT * team - PP_SHORTFALL_WEIGHT * shortfall
        return SetEvaluation(label, tuple(_name(m) for m in moves if m is not None), member, team, score, per, replaced)

    keep = evaluate("keep current set", existing, None)
    options = [
        evaluate(f"forget {_name(existing[i])} for {name}", existing[:i] + (new_move,) + existing[i + 1 :], i)
        for i in pool_candidates
    ]
    evaluations = (keep, *options)
    if not options:
        return MoveRanking(4, f"declined {name}: every known move is protected", evaluations, tuple(sorted(protected)))
    top = max(item.score for item in options)
    tied = [item for item in options if top - item.score <= TIE]
    # Tied sets are told apart by what each forgotten move was worth to the set: the one the set misses least goes first.
    base_own, _ = set_value(existing, me, pool, damage_range)

    def retention(item: SetEvaluation) -> float:
        without = tuple(move for i, move in enumerate(existing) if i != item.replaced_index)
        return base_own - set_value(without, me, pool, damage_range)[0]

    # Equal retention (a backup attack and a move that does nothing both "lose" nothing): the move that is not an attack goes first, since a
    # redundant attack is insurance against a foe that resists the other one.
    best = min(
        tied,
        key=lambda item: (round(retention(item), 6), _power(existing[item.replaced_index]) > 0, item.replaced_index),
    )
    gain = best.score - keep.score
    if gain < MIN_GAIN:
        return MoveRanking(
            4,
            f"declined {name}: no set with it beats the current one by {MIN_GAIN:.2f} (best gain {gain:+.3f})",
            evaluations,
            tuple(sorted(protected)),
        )
    forgotten = _name(existing[best.replaced_index])
    return MoveRanking(
        best.replaced_index,
        f"forgot {forgotten} for {name}: the set scores {gain:+.3f} higher against {len(pool)} opponent(s) and the team",
        evaluations,
        tuple(sorted(protected)),
    )


__all__ = [
    "Fighter",
    "MoveRanking",
    "Opponent",
    "SetEvaluation",
    "choose_replacement",
    "fight_value",
    "is_modelled",
    "play_fight",
    "pp_shortfall",
    "protected_slots",
    "rank_known_moves",
    "set_value",
    "team_value",
]
