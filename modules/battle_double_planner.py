"""Conservative joint planner for Generation III double battles.

A double battle asks for one action per player slot, but the two actions are
not independent: both foes can attack the same slot, one slot's knockout can
remove a foe's attack before it lands, and a spread move changes both foes at
once.  The singles planner models one battler against one foe, so this module
plans the *pair* of actions together.

The policy is deliberately conservative:

* Only plain damaging moves that the shared damage calculator models are
  considered.  Moves that hit our own partner (Earthquake, Explosion, ...),
  rampage moves, random-target moves and charge/recharge moves are never
  chosen.
* Both foes are assumed to focus the same slot.  Every live foe contributes its
  strongest known hit (and its strongest critical hit) to each slot, unless a
  guaranteed knockout from our side provably lands before that foe acts.
* Focus fire counts: two slots that both strike the same foe before it acts
  remove it when their guaranteed minimum damage adds up to its HP.
* A foe locked into Bide releases twice the damage it has stored plus whatever
  we add to it this turn, so the planner prefers to leave it alone or finish it
  before it acts.
* A slot that cannot survive the modeled response is replaced by a bench
  member that can; if no joint action keeps every slot alive, the plan still
  carries the best-rated assignment and a ``stop_reason`` naming the risk. The
  campaign plays that assignment (a fight in progress cannot be left, and a
  stop ends an autonomous run in Manual mode) and logs the risk; it stops only
  when no assignment exists.

The module is pure: the damage calculation and the bench are injected, so the
policy can be tested with fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import Callable, Iterable, Sequence

# Only moves with an ordinary, fully modeled damage formula are chosen.  An
# effect missing from this set is skipped rather than guessed.
PLAIN_DAMAGE_EFFECTS = frozenset(
    {
        "HIT",
        "ABSORB",
        "ACCURACY_DOWN_HIT",
        "ALL_STATS_UP_HIT",
        "ALWAYS_HIT",
        "ATTACK_DOWN_HIT",
        "ATTACK_UP_HIT",
        "BLAZE_KICK",
        "BRICK_BREAK",
        "BURN_HIT",
        "CONFUSE_HIT",
        "DEFENSE_DOWN_HIT",
        "DEFENSE_UP_HIT",
        "DOUBLE_HIT",
        "FALSE_SWIPE",
        "FLINCH_HIT",
        "FLINCH_MINIMIZE_HIT",
        "FREEZE_HIT",
        "FRUSTRATION",
        "GUST",
        "HIGH_CRITICAL",
        "KNOCK_OFF",
        "MULTI_HIT",
        "PARALYZE_HIT",
        "POISON_FANG",
        "POISON_HIT",
        "POISON_TAIL",
        "QUICK_ATTACK",
        "RETURN",
        "SKY_UPPERCUT",
        "SPECIAL_ATTACK_DOWN_HIT",
        "SPECIAL_DEFENSE_DOWN_HIT",
        "SPEED_DOWN_HIT",
        "THIEF",
        "TWISTER",
    }
)
# A foe move that returns twice the damage it took.  The plain formula reports almost nothing for these, so the
# planner treats the foe as able to return twice whatever we deal to it this turn.
REFLECTING_EFFECTS = frozenset({"COUNTER", "MIRROR_COAT"})
# ``BOTH`` hits both foes and never our partner; ``SELECTED`` hits the chosen foe.
ALLOWED_TARGETS = frozenset({"SELECTED", "BOTH"})
# A move is "guaranteed" only at full accuracy.
_GUARANTEED_ACCURACY = 1.0

DamageFunction = Callable[..., object]
"""``(move, attacker, defender, is_critical_hit=False) -> object with .min and .max``."""


@dataclass(frozen=True, slots=True)
class DoubleAttack:
    slot: int
    move_index: int
    move_name: str
    # ``"left"`` / ``"right"`` for a single target, ``"spread"`` for a move that hits both foes.
    target: str
    damage: tuple[tuple[str, int, int], ...]  # (foe label, min, max)
    accuracy: float
    priority: int
    surely_acts: bool

    def damage_to(self, foe_label: str) -> tuple[int, int] | None:
        for label, minimum, maximum in self.damage:
            if label == foe_label:
                return minimum, maximum
        return None

    @property
    def description(self) -> str:
        hits = ", ".join(f"{label} {minimum}-{maximum}" for label, minimum, maximum in self.damage)
        return f"{self.move_name} ({self.target}; {hits}; {self.accuracy:.0%} accuracy)"


@dataclass(frozen=True, slots=True)
class DoubleSwitch:
    slot: int
    party_index: int
    label: str
    defender: object

    @property
    def description(self) -> str:
        return f"switch to {self.label} (party slot {self.party_index})"


@dataclass(frozen=True, slots=True)
class DoubleRating:
    """The joint outcome used to rank assignments."""

    normal_lethal: int
    critical_lethal: int
    removed_foes: int
    incoming: int
    minimum_margin: int
    effective_damage: int
    accuracy: float
    # Switch-ins whose share of the foes' experience would pass the level cap (they would be benched): a preference below survival and above
    # progress, never a veto (owner, 2026-11-30).
    overshoot: int = 0

    def key(self) -> tuple:
        return (
            -self.normal_lethal,
            -self.critical_lethal,
            -self.overshoot,
            # Progress comes before damage taken: ranking by incoming damage first would let a type
            # resistance alone send a healthy slot out and back every turn without ever attacking.
            self.removed_foes,
            self.effective_damage,
            -self.incoming,
            self.minimum_margin,
            self.accuracy,
        )


@dataclass(frozen=True, slots=True)
class DoublePlan:
    """The chosen joint assignment, or the reason none is safe enough."""

    actions: dict[int, DoubleAttack | DoubleSwitch]
    rating: DoubleRating | None
    stop_reason: str | None = None
    notes: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.stop_reason is None and bool(self.actions)


@dataclass(frozen=True, slots=True)
class _Foe:
    label: str
    battler: object
    hp: int
    speed: int
    priority: int
    bide_active: bool
    bide_stored: int
    # Counter / Mirror Coat return twice the damage taken, which the plain damage formula cannot see.
    reflects_damage: bool = False


def effective_speed(battler) -> int | None:
    """Return the speed that decides turn order, or ``None`` when it is unknown."""

    speed = getattr(getattr(battler, "stats", None), "speed", None)
    if speed is None:
        return None
    stage = int(getattr(getattr(battler, "stats_modifiers", None), "speed", 0) or 0)
    speed = int(speed) * (10 + max(0, stage) * 5) // (10 + abs(min(0, stage)) * 5)
    status = getattr(getattr(battler, "status_permanent", None), "name", None)
    if status == "Paralysis":
        speed //= 4
    return speed


def _can_act_surely(battler) -> bool:
    """Whether the battler is certain to carry out the chosen move this turn."""

    status = getattr(getattr(battler, "status_permanent", None), "name", None)
    if status in ("Sleep", "Freeze", "Paralysis"):
        return False
    for temporary in getattr(battler, "status_temporary", ()) or ():
        if getattr(temporary, "name", None) in ("Confused", "Flinched", "Infatuated", "Recharging", "MultipleTurns"):
            return False
    return True


def _is_usable(learned) -> bool:
    return learned is not None and getattr(learned, "pp", 0) > 0 and getattr(learned, "move", None) is not None


def _hp(battler) -> int:
    return int(getattr(battler, "current_hp", 0) or 0)


def _bide_state(battler) -> tuple[bool, int]:
    turns = int(getattr(battler, "bide_turns_remaining", 0) or 0)
    if turns <= 0:
        return False, 0
    if getattr(battler, "bide_damage_known", True):
        return True, int(getattr(battler, "bide_damage", 0) or 0)
    # Unreadable stored damage is unknown, so assume the largest possible store.
    return True, int(getattr(battler, "total_hp", getattr(battler, "current_hp", 0)) or 0)


class _PlanBuilder:
    def __init__(
        self,
        own: dict[int, object],
        foes: dict[str, object],
        bench: Sequence[tuple[int, object]],
        damage: DamageFunction,
        banned_moves: Iterable[str] = (),
        risky: Callable[[object], bool] | None = None,
    ):
        self.own = own
        self.damage = damage
        self.risky = risky or (lambda pokemon: False)
        self.banned = frozenset(banned_moves)
        self.bench = tuple(bench)
        self.foes: list[_Foe] = []
        self._foe_moves: dict[str, tuple] = {}
        for label, battler in foes.items():
            moves = tuple(
                learned.move
                for learned in (getattr(battler, "moves", None) or ())
                if _is_usable(learned) and getattr(learned.move, "base_power", 0) > 0
            )
            self._foe_moves[label] = moves
            speed = effective_speed(battler)
            bide_active, stored = _bide_state(battler)
            self.foes.append(
                _Foe(
                    label=label,
                    battler=battler,
                    hp=_hp(battler),
                    speed=speed if speed is not None else 10**9,
                    priority=max((int(getattr(move, "priority", 0) or 0) for move in moves), default=0),
                    bide_active=bide_active,
                    bide_stored=stored,
                    reflects_damage=any(getattr(move, "effect", None) in REFLECTING_EFFECTS for move in moves),
                )
            )
        self._threat_cache: dict[tuple, tuple[int, int] | None] = {}
        self._foes_with_unknown_moves = tuple(
            label for label, battler in foes.items() if not (getattr(battler, "moves", None) or ())
        )

    # -- foe threat -----------------------------------------------------

    def threat(self, foe: _Foe, defender) -> tuple[int, int] | None:
        """Largest known normal and critical hit of ``foe`` against ``defender``, or ``None`` if unknown."""

        key = (foe.label, id(defender))
        if key in self._threat_cache:
            return self._threat_cache[key]
        result: tuple[int, int] | None
        normal = critical = 0
        try:
            for move in self._foe_moves[foe.label]:
                normal = max(normal, int(self.damage(move, foe.battler, defender).max))
                critical = max(critical, int(self.damage(move, foe.battler, defender, is_critical_hit=True).max))
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            result = None
        else:
            result = (normal, max(normal, critical))
        self._threat_cache[key] = result
        return result

    # -- own candidates -------------------------------------------------

    def attacks_for(self, slot: int) -> list[DoubleAttack]:
        battler = self.own[slot]
        surely_acts = _can_act_surely(battler)
        attacks: list[DoubleAttack] = []
        for move_index, learned in enumerate(getattr(battler, "moves", None) or ()):
            if not _is_usable(learned):
                continue
            move = learned.move
            if getattr(move, "base_power", 0) <= 0 or getattr(move, "name", None) in self.banned:
                continue
            if getattr(move, "target", "SELECTED") not in ALLOWED_TARGETS:
                continue
            if getattr(move, "effect", "HIT") not in PLAIN_DAMAGE_EFFECTS:
                continue
            if getattr(battler, "disabled_move", None) is move and getattr(battler, "disabled_turns_remaining", 1) > 0:
                continue
            per_foe: dict[str, tuple[int, int]] = {}
            try:
                for foe in self.foes:
                    ranged = self.damage(move, battler, foe.battler)
                    minimum = max(0, int(ranged.min))
                    per_foe[foe.label] = (minimum, max(minimum, int(ranged.max)))
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
                continue
            accuracy = float(getattr(move, "accuracy", 1.0) or 1.0)
            priority = int(getattr(move, "priority", 0) or 0)
            name = getattr(move, "name", "move")
            if getattr(move, "target", "SELECTED") == "BOTH" and len(self.foes) > 1:
                attacks.append(
                    DoubleAttack(
                        slot,
                        move_index,
                        name,
                        "spread",
                        tuple((label, lo, hi) for label, (lo, hi) in per_foe.items()),
                        accuracy,
                        priority,
                        surely_acts,
                    )
                )
                continue
            for foe in self.foes:
                lo, hi = per_foe[foe.label]
                attacks.append(
                    DoubleAttack(
                        slot, move_index, name, foe.label, ((foe.label, lo, hi),), accuracy, priority, surely_acts
                    )
                )
        return attacks

    def switches_for(self, slot: int) -> list[DoubleSwitch]:
        return [
            DoubleSwitch(slot, index, str(getattr(getattr(pokemon, "species", None), "name", f"slot {index}")), pokemon)
            for index, pokemon in self.bench
        ]

    # -- joint evaluation -----------------------------------------------

    def _precedes(self, attack: DoubleAttack, foe: _Foe) -> bool:
        if attack.priority != foe.priority:
            return attack.priority > foe.priority
        own_speed = effective_speed(self.own[attack.slot])
        return own_speed is not None and own_speed > foe.speed

    def evaluate(self, assignment: dict[int, DoubleAttack | DoubleSwitch]) -> DoubleRating | None:
        attacks = [action for action in assignment.values() if isinstance(action, DoubleAttack)]
        removed: set[str] = set()
        dealt: dict[str, int] = {}
        for foe in self.foes:
            guaranteed = 0
            potential = 0
            for attack in attacks:
                damage = attack.damage_to(foe.label)
                if damage is None:
                    continue
                potential += damage[1]
                if attack.surely_acts and attack.accuracy >= _GUARANTEED_ACCURACY and self._precedes(attack, foe):
                    guaranteed += damage[0]
            dealt[foe.label] = min(potential, foe.hp)
            if foe.hp > 0 and guaranteed >= foe.hp:
                removed.add(foe.label)

        normal_lethal = critical_lethal = incoming_total = 0
        margins: list[int] = []
        for slot, action in assignment.items():
            defender = action.defender if isinstance(action, DoubleSwitch) else self.own[slot]
            hp = _hp(defender)
            normal = critical = 0
            for foe in self.foes:
                if foe.label in removed:
                    continue
                if foe.bide_active:
                    released = 2 * (foe.bide_stored + dealt.get(foe.label, 0))
                    normal += released
                    critical += released
                    continue
                threat = self.threat(foe, defender)
                if threat is None:
                    return None
                reflected = 2 * dealt.get(foe.label, 0) if foe.reflects_damage else 0
                normal += threat[0] + reflected
                critical += threat[1] + reflected
            normal_lethal += normal >= hp
            critical_lethal += critical >= hp
            incoming_total += normal
            margins.append(hp - normal)
        return DoubleRating(
            normal_lethal,
            critical_lethal,
            len(removed),
            incoming_total,
            min(margins, default=0),
            sum(dealt.values()),
            sum(attack.accuracy for attack in attacks),
            sum(
                1 for action in assignment.values() if isinstance(action, DoubleSwitch) and self.risky(action.defender)
            ),
        )

    def choose(self) -> DoublePlan:
        slots = sorted(self.own)
        if not slots:
            return DoublePlan({}, None, "no live player battler is available")
        if not self.foes:
            return DoublePlan({}, None, "no live opponent battler is available")
        if self._foes_with_unknown_moves:
            return DoublePlan({}, None, "an opponent's moves are unknown, so its response cannot be bounded")

        options = {slot: [*self.attacks_for(slot), *self.switches_for(slot)] for slot in slots}
        empty = [slot for slot in slots if not options[slot]]
        if empty:
            return DoublePlan({}, None, f"slot {empty[0]} has no modeled damaging move or healthy replacement")

        best: tuple[tuple, dict[int, DoubleAttack | DoubleSwitch], DoubleRating] | None = None
        for combination in product(*(options[slot] for slot in slots)):
            switches = [action.party_index for action in combination if isinstance(action, DoubleSwitch)]
            if len(switches) != len(set(switches)):
                continue
            assignment = dict(zip(slots, combination))
            rating = self.evaluate(assignment)
            if rating is None:
                continue
            tiebreak = tuple(
                (-action.move_index, 0) if isinstance(action, DoubleAttack) else (-1000, -action.party_index)
                for action in combination
            )
            key = (rating.key(), tiebreak)
            if best is None or key > best[0]:
                best = (key, assignment, rating)
        if best is None:
            return DoublePlan({}, None, "no joint assignment could be evaluated against the known opponent moves")
        _key, assignment, rating = best
        if rating.normal_lethal:
            return DoublePlan(
                assignment,
                rating,
                "no joint action keeps every slot alive against the strongest known response "
                f"({rating.normal_lethal} slot(s) would faint even in the best line)",
            )
        notes = []
        if rating.critical_lethal:
            notes.append(f"{rating.critical_lethal} slot(s) could faint to a critical hit; no safer line exists")
        return DoublePlan(assignment, rating, None, tuple(notes))


def plan_double_battle(
    own: dict[int, object],
    foes: dict[str, object],
    *,
    bench: Sequence[tuple[int, object]],
    damage: DamageFunction,
    banned_moves: Iterable[str] = (),
    risky: Callable[[object], bool] | None = None,
) -> DoublePlan:
    """Choose a joint action for every live player slot.

    ``own`` maps a logical slot (0 left, 1 right) to a live battler, ``foes``
    maps ``"left"``/``"right"`` to a live opponent, and ``bench`` lists
    ``(party_index, pokemon)`` for each healthy member that may be switched in. ``risky(pokemon)`` says a switch-in's share of the foes'
    experience would pass the level cap: such a switch ranks below an equally safe one that does not (it is a preference, not a veto).
    """

    return _PlanBuilder(own, foes, bench, damage, banned_moves, risky).choose()
