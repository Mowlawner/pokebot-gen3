"""Whole-plan evaluation by Monte Carlo rollouts: play a battle plan to the end of the fight thousands of times and count what it costs.

The expectiminimax search gives exact odds for a few turns; this answers "which whole plan is best" (set up with Sand-Attack six times, lead with a
member that baits the foe's Potions, ...) by playing each candidate plan against a model of the foe many times with shared random seeds. Pure and
deterministic for a given seed. ``tools/rollout_planner.py`` is the command-line front end and prints the tables.

Foe model (all from the ROM, none written for one trainer): the Gen 3 trainer AI scores each move (100 base, +4 when it can knock out the target,
-1 when a damaging move is not the strongest, Mean Look -10 once the target is trapped, stat-ups discouraged at +3) and picks among the best;
its Potions are used when it is missing more than they heal, and only while few enough of its Pokémon remain (pret ``ShouldUseItem``: item slot
``i`` needs ``validMons <= itemsNo - i + 1``); a held Oran or Sitrus berry heals once at half HP; a wild foe picks a random move slot. PP, accuracy and
evasion stages, multi-hit counts, Struggle and Block trapping are modelled; only the current foe is simulated unless a ``Team`` is given.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

ACCURACY_RATIOS = {
    -6: 33,
    -5: 36,
    -4: 43,
    -3: 50,
    -2: 60,
    -1: 75,
    0: 100,
    1: 133,
    2: 166,
    3: 200,
    4: 233,
    5: 266,
    6: 300,
}


MULTI_HIT_COUNTS = (2, 2, 2, 3, 3, 3, 4, 5)  # 3/8, 3/8, 1/8, 1/8


STAT_EFFECTS = {
    "ATTACK_UP": ("self", "attack", 1),
    "ATTACK_UP_2": ("self", "attack", 2),
    "ATTACK_DOWN": ("opponent", "attack", -1),
    "ATTACK_DOWN_2": ("opponent", "attack", -2),
    "DEFENSE_UP": ("self", "defense", 1),
    "DEFENSE_UP_2": ("self", "defense", 2),
    "DEFENSE_DOWN": ("opponent", "defense", -1),
    "DEFENSE_DOWN_2": ("opponent", "defense", -2),
    "SPEED_UP": ("self", "speed", 1),
    "SPEED_UP_2": ("self", "speed", 2),
    "SPEED_DOWN": ("opponent", "speed", -1),
    "SPEED_DOWN_2": ("opponent", "speed", -2),
    "SPECIAL_ATTACK_UP": ("self", "special_attack", 1),
    "SPECIAL_ATTACK_UP_2": ("self", "special_attack", 2),
    "SPECIAL_ATTACK_DOWN": ("opponent", "special_attack", -1),
    "SPECIAL_ATTACK_DOWN_2": ("opponent", "special_attack", -2),
    "SPECIAL_DEFENSE_UP": ("self", "special_defense", 1),
    "SPECIAL_DEFENSE_UP_2": ("self", "special_defense", 2),
    "SPECIAL_DEFENSE_DOWN": ("opponent", "special_defense", -1),
    "SPECIAL_DEFENSE_DOWN_2": ("opponent", "special_defense", -2),
    "ACCURACY_DOWN": ("opponent", "accuracy", -1),
    "ACCURACY_DOWN_2": ("opponent", "accuracy", -2),
    "EVASION_UP": ("self", "evasion", 1),
    "EVASION_UP_2": ("self", "evasion", 2),
}


MODELLED_EFFECTS = set(STAT_EFFECTS) | {"HIT", "MULTI_HIT", "ABSORB", "MEAN_LOOK", "SPEED_DOWN_HIT", "ALWAYS_HIT"}


SETUP_COUNTS = {"opponent": (2, 4, 6), "self": (1, 2, 3)}


def stage_multiplier(stage: int) -> float:
    return (2 + stage) / 2 if stage >= 0 else 2 / (2 - stage)


@dataclass(frozen=True)
class SimMove:
    name: str
    low: int
    high: int
    accuracy: float
    physical: bool
    effect: str
    priority: int = 0
    secondary_chance: float = 0.0
    crit_chance: float = 1 / 16
    crit_scale: float = 2.0
    pp: int = 0  # 0 = unknown, treated as unlimited

    @property
    def damaging(self) -> bool:
        return self.high > 0

    @property
    def mean(self) -> float:
        hits = sum(MULTI_HIT_COUNTS) / len(MULTI_HIT_COUNTS) if self.effect == "MULTI_HIT" else 1
        return (self.low + self.high) / 2 * hits * self.accuracy

    @property
    def stat_effect(self):
        return STAT_EFFECTS.get(self.effect)


@dataclass(frozen=True)
class SimMon:
    name: str
    hp: int
    max_hp: int
    speed: int
    moves: tuple[SimMove, ...]
    incoming: dict  # foe move name -> (low, high)
    stages: tuple = ()  # initial stages as ((stat, value), ...)
    party_index: int = -1

    def best_move(self) -> SimMove | None:
        damaging = [move for move in self.moves if move.damaging]
        return max(damaging, key=lambda move: move.mean) if damaging else None


@dataclass(frozen=True)
class Foe:
    name: str
    hp: int
    max_hp: int
    speed: int
    moves: tuple[SimMove, ...]
    stages: tuple = ()


@dataclass(frozen=True)
class Plan:
    opener: str
    setup: str | None
    count: int
    finisher: str
    handoff: str | None = (
        None  # after the setup, switch to this member (if the foe has not trapped mine) and let it finish
    )

    def label(self) -> str:
        head = f"{self.opener}"
        if self.setup and self.handoff:
            head += f": {self.setup} x{self.count}, then hand off to {self.handoff}"
        elif self.setup:
            head += f": {self.setup} x{self.count}, then {self.finisher}"
        else:
            head += f": {self.finisher}"
        return head


@dataclass(frozen=True)
class Scenario:
    mons: tuple[SimMon, ...]
    foe: Foe
    active: str
    potion_heal: int = 0
    potions: int = 0
    foe_potions: int = 0
    foe_potion_heal: int = 20
    foe_items_total: int = 0  # the trainer's item count at battle start (pret itemsNo); 0 = same as foe_potions
    foe_party_remaining: int = (
        1  # foe Pokémon left including this one: the AI's second Potion needs this to be small enough
    )
    foe_berry: int = 0  # HP a held Oran/Sitrus berry restores once when the foe is at or below half HP (0 = none)
    can_switch: bool = True
    foe_policy: str = "ai"
    speed: str = "real"
    free_opener: bool = (
        False  # lead selection: whoever opens is simply the first one out, so no free foe action on a switch
    )


@dataclass
class Outcome:
    won: bool
    faints: tuple
    turns: int
    hp_lost: int
    potions_used: int = 0


def _move_from_context(move, *, physical: bool | None = None) -> SimMove:
    stat = getattr(move, "damage_stat", "attack")
    return SimMove(
        name=move.name,
        low=int(move.damage_min),
        high=int(move.damage_max),
        accuracy=float(move.accuracy),
        physical=(stat == "attack") if physical is None else physical,
        effect=str(move.effect or "HIT").upper(),
        priority=int(getattr(move, "priority", 0)),
        secondary_chance=float(getattr(move, "secondary_chance", 0.0) or 0.0),
        crit_chance=float(getattr(move, "critical_hit_chance", 0.0625) or 0.0625),
        pp=int(getattr(move, "pp", 0) or 0),
    )


def rom_pp(name: str) -> int:
    """Base PP of a move from the ROM data (a foe's PP is not shown, but a fresh trainer mon starts at the base value). 0 when unavailable."""

    try:
        from modules.pokemon import get_move_by_name

        return int(get_move_by_name(name).pp)
    except Exception:
        return 0


def scenario_from_context(context, *, foe_policy=None, speed="real", foe_potions=0, my_potions=False) -> Scenario:
    foe_moves = []
    for move in context.opponent_moves:
        sim = _move_from_context(move)
        crit_hi = int(getattr(move, "critical_damage_max", 0) or 0)
        if sim.high and crit_hi:
            sim = SimMove(**{**sim.__dict__, "crit_scale": max(1.0, crit_hi / sim.high)})
        sim = SimMove(**{**sim.__dict__, "pp": rom_pp(sim.name)})
        foe_moves.append(sim)
    foe_by_name = {move.name: move for move in foe_moves}

    def incoming(pairs):
        return {name: (int(low), int(high)) for name, low, high, *_ in pairs}

    mons = [
        SimMon(
            name=context.active_name,
            hp=context.active_hp,
            max_hp=context.active_max_hp,
            speed=int(context.active_speed or 0),
            moves=tuple(_move_from_context(move) for move in context.moves),
            incoming={move.name: (move.damage_min, move.damage_max) for move in context.opponent_moves},
            stages=tuple(getattr(context, "active_stat_stages", ()) or ()),
            party_index=int(getattr(context, "active_party_index", -1)),
        )
    ]
    for switch in context.switches:
        if switch.hp > 0:
            mons.append(
                SimMon(
                    name=switch.name,
                    hp=switch.hp,
                    max_hp=switch.max_hp,
                    speed=int(switch.speed or 0),
                    moves=tuple(_move_from_context(move) for move in switch.moves),
                    incoming=incoming(switch.incoming_moves),
                    party_index=int(switch.party_index),
                )
            )
    potion = max(
        (item for item in context.items if item.quantity and item.heal_amount and not item.is_capture_ball),
        key=lambda item: item.heal_amount,
        default=None,
    )
    foe = Foe(
        name=context.opponent_name,
        hp=context.opponent_hp,
        max_hp=context.opponent_max_hp,
        speed=int(context.opponent_speed or 0),
        moves=tuple(foe_moves),
        stages=tuple(getattr(context, "opponent_stat_stages", ()) or ()),
    )
    live_potions = int(getattr(context, "opponent_potions", 0) or 0)
    foe_potions = foe_potions or live_potions
    # A wild foe picks a random move slot; a trainer runs the scoring AI.
    policy = foe_policy or (
        "random" if getattr(context, "is_wild", False) and not getattr(context, "is_trainer", False) else "ai"
    )
    return Scenario(
        mons=tuple(mons),
        foe=foe,
        active=context.active_name,
        potion_heal=potion.heal_amount if (my_potions and potion) else 0,
        potions=potion.quantity if (my_potions and potion) else 0,
        foe_potions=foe_potions,
        can_switch=not getattr(context, "switch_blocked", False),
        foe_policy=policy,
        speed=speed,
        foe_potion_heal=int(getattr(context, "opponent_potion_heal", 0) or 0) or 20,
        foe_berry=int(getattr(context, "opponent_berry_heal", 0) or 0),
        foe_items_total=int(getattr(context, "opponent_items_total", 0) or 0) or foe_potions,
        foe_party_remaining=max(1, int(getattr(context, "opponent_party_remaining", 1) or 1)),
    )


def unmodelled_effects(scenario: Scenario) -> list[str]:
    names = set()
    for mon in scenario.mons:
        names.update(f"{move.name}({move.effect})" for move in mon.moves if move.effect not in MODELLED_EFFECTS)
    names.update(f"{move.name}({move.effect})" for move in scenario.foe.moves if move.effect not in MODELLED_EFFECTS)
    return sorted(names)


def generate_plans(scenario: Scenario) -> list[Plan]:
    """Every member opens; each may use one setup move k times (from the move data, not a list of names) before a finishing damaging move."""

    plans = []
    for mon in scenario.mons:
        if mon.name != scenario.active and not scenario.can_switch:
            continue
        damaging = sorted((move for move in mon.moves if move.damaging), key=lambda move: -move.mean)[:3]
        setups = [
            move
            for move in mon.moves
            if move.stat_effect
            and move.stat_effect[1]
            in {"accuracy", "attack", "special_attack", "defense", "special_defense", "speed", "evasion"}
        ]
        for finisher in damaging or [None]:
            finisher_name = finisher.name if finisher else "(no damaging move)"
            plans.append(Plan(mon.name, None, 0, finisher_name))
            for setup in setups:
                for count in SETUP_COUNTS[setup.stat_effect[0]]:
                    plans.append(Plan(mon.name, setup.name, count, finisher_name))
        if setups and damaging and scenario.can_switch:
            # A stat stage stays on the foe when I switch, but my own raised stage is lost the moment I leave the field (only Baton Pass
            # carries it, and this model has no Baton Pass), so a self-raising setup followed by a hand-off is wasted turns.
            for setup in (move for move in setups if move.stat_effect[0] == "opponent"):
                for count in SETUP_COUNTS[setup.stat_effect[0]]:
                    for other in scenario.mons:
                        if other.name != mon.name:
                            plans.append(Plan(mon.name, setup.name, count, damaging[0].name, handoff=other.name))
    return plans


class Rollout:
    """One fight, one random stream. Plans share seeds across plans so differences between them are less noisy."""

    def __init__(self, scenario: Scenario, plan: Plan, rng: random.Random):
        self.s, self.plan, self.rng = scenario, plan, rng
        self.mons = {mon.name: mon for mon in scenario.mons}
        self.hp = {mon.name: mon.hp for mon in scenario.mons}
        self.alive = [mon.name for mon in scenario.mons]
        self.foe_hp = scenario.foe.hp
        self.foe_stage = dict(scenario.foe.stages)
        self.foe_base_stage = dict(scenario.foe.stages)
        self.my_stage: dict[str, dict] = {}
        self.my_base_stage = {mon.name: dict(mon.stages) for mon in scenario.mons}
        self.pp = {(mon.name, move.name): move.pp for mon in scenario.mons for move in mon.moves}
        self.foe_pp = {move.name: move.pp for move in scenario.foe.moves}
        self.foe_potions = scenario.foe_potions
        self.berry = scenario.foe_berry
        self.potions = scenario.potions
        self.trapped = False
        self.faints: list[str] = []
        self.order = [
            mon.name for mon in sorted(scenario.mons, key=lambda mon: -(mon.best_move().mean if mon.best_move() else 0))
        ]

    # -- helpers
    def stage(self, table, base, stat):
        return table.get(stat, 0)

    def my(self, name):
        return self.my_stage.setdefault(name, dict(self.my_base_stage.get(name, {})))

    def damage_ratio(self, new, old):
        return stage_multiplier(new) / stage_multiplier(old)

    def my_hit(self, mon, move):
        rng = self.rng
        accuracy = move.accuracy
        stage = max(-6, min(6, self.my(mon.name).get("accuracy", 0) - self.foe_stage.get("evasion", 0)))
        if move.effect not in ("ALWAYS_HIT", "STRUGGLE") and (accuracy < 1.0 or stage):
            if rng.random() * 100 >= accuracy * 100 * ACCURACY_RATIOS[stage] // 100:
                return 0
        hits = rng.choice(MULTI_HIT_COUNTS) if move.effect == "MULTI_HIT" else 1
        total = 0
        attack_stat, defence_stat = ("attack", "defense") if move.physical else ("special_attack", "special_defense")
        ratio = self.damage_ratio(
            self.my(mon.name).get(attack_stat, 0), self.my_base_stage.get(mon.name, {}).get(attack_stat, 0)
        )
        ratio /= self.damage_ratio(self.foe_stage.get(defence_stat, 0), self.foe_base_stage.get(defence_stat, 0))
        for _ in range(hits):
            damage = rng.randint(move.low, move.high)
            if rng.random() < 1 / 16:
                damage *= 2
            total += max(1, int(damage * ratio))
        return total

    def foe_hit(self, mon, move):
        rng = self.rng
        stage = max(-6, min(6, self.foe_stage.get("accuracy", 0) - self.my(mon.name).get("evasion", 0)))
        if rng.random() * 100 >= move.accuracy * 100 * ACCURACY_RATIOS[stage] // 100:
            return None
        low, high = mon.incoming.get(move.name, (move.low, move.high))
        damage = rng.randint(low, high)
        if rng.random() < move.crit_chance:
            damage = int(damage * move.crit_scale)
        attack_stat, defence_stat = ("attack", "defense") if move.physical else ("special_attack", "special_defense")
        ratio = self.damage_ratio(self.foe_stage.get(attack_stat, 0), self.foe_base_stage.get(attack_stat, 0))
        ratio /= self.damage_ratio(
            self.my(mon.name).get(defence_stat, 0), self.my_base_stage.get(mon.name, {}).get(defence_stat, 0)
        )
        return max(1, int(damage * ratio)), rng.random() < move.secondary_chance

    def speeds(self, mon):
        mine = mon.speed * stage_multiplier(self.my(mon.name).get("speed", 0))
        theirs = self.s.foe.speed * stage_multiplier(self.foe_stage.get("speed", 0))
        return mine, theirs

    def i_go_first(self, mon, my_priority, foe_priority):
        if self.s.speed == "first":
            return True
        if self.s.speed == "last":
            return False
        if my_priority != foe_priority:
            return my_priority > foe_priority
        mine, theirs = self.speeds(mon)
        return self.rng.random() < 0.5 if mine == theirs else mine > theirs

    def foe_potion_allowed(self) -> bool:
        """pret ShouldUseItem: slot ``i`` (how many it has used already) is usable only while ``validMons <= itemsNo - i + 1``, and slot 0 always is."""

        if not self.foe_potions:
            return False
        total = self.s.foe_items_total or self.foe_potions
        used = max(0, total - self.foe_potions)
        return used == 0 or self.s.foe_party_remaining <= total - used + 1

    def foe_choice(self, mon):
        foe, rng = self.s.foe, self.rng
        if self.foe_potion_allowed() and (
            self.foe_hp < foe.max_hp // 4 or foe.max_hp - self.foe_hp > self.s.foe_potion_heal
        ):
            self.foe_potions -= 1
            self.foe_hp = min(foe.max_hp, self.foe_hp + self.s.foe_potion_heal)
            return "potion"
        moves = tuple(move for move in foe.moves if not move.pp or self.foe_pp[move.name] > 0)
        if not moves:
            return None
        if self.s.foe_policy == "random":
            return rng.choice(moves)
        damaging = [move for move in moves if move.damaging]
        if self.s.foe_policy == "worst":
            return (
                max(damaging, key=lambda move: mon.incoming.get(move.name, (0, move.high))[1]) if damaging else moves[0]
            )
        strongest = max((mon.incoming.get(move.name, (0, move.high))[1] for move in damaging), default=0)
        scores = {}
        for move in moves:
            score = 100
            if move.damaging:
                high = mon.incoming.get(move.name, (0, move.high))[1]
                if high >= self.hp[mon.name]:
                    score += 4
                elif high < strongest:
                    score -= 1
            elif move.effect == "MEAN_LOOK":
                score = 90 if self.trapped else 100
            elif move.stat_effect and move.stat_effect[0] == "self" and move.stat_effect[2] > 0:
                if self.foe_stage.get(move.stat_effect[1], 0) < 3:
                    if self.foe_hp == foe.max_hp and rng.random() >= 0.5:
                        score += 2
                elif rng.random() >= 100 / 256:
                    score -= 1
            scores[move.name] = score
        best = max(scores.values())
        return rng.choice([move for move in moves if scores[move.name] == best])

    def foe_act(self, mon, choice) -> bool:
        """Returns True if the foe's action ended up hurting my mon (so the caller can check a faint)."""
        if choice in (None, "potion"):
            return False
        if choice.pp:
            self.foe_pp[choice.name] -= 1
        if choice.effect == "MEAN_LOOK":
            self.trapped = True
            return False
        if choice.stat_effect and choice.stat_effect[0] == "self":
            _, stat, delta = choice.stat_effect
            self.foe_stage[stat] = max(-6, min(6, self.foe_stage.get(stat, 0) + delta))
            return False
        if not choice.damaging:
            return False
        result = self.foe_hit(mon, choice)
        if result is None:
            return False
        damage, secondary = result
        self.hp[mon.name] = max(0, self.hp[mon.name] - damage)
        if secondary and choice.effect == "SPEED_DOWN_HIT":
            stages = self.my(mon.name)
            stages["speed"] = max(-6, stages.get("speed", 0) - 1)
        return True

    def my_act(self, mon, move) -> None:
        if move == "potion":
            self.potions -= 1
            self.hp[mon.name] = min(mon.max_hp, self.hp[mon.name] + self.s.potion_heal)
            return
        if move.pp:
            self.pp[(mon.name, move.name)] -= 1
        effect = move.stat_effect
        if effect and not move.damaging:
            target, stat, delta = effect
            table = self.my(mon.name) if target == "self" else self.foe_stage
            table[stat] = max(-6, min(6, table.get(stat, 0) + delta))
            return
        damage = self.my_hit(mon, move)
        self.foe_hp = max(0, self.foe_hp - damage)
        if (
            self.berry and 0 < self.foe_hp <= self.s.foe.max_hp // 2
        ):  # the held berry is eaten at the end of the hit that took it to half
            self.foe_hp = min(self.s.foe.max_hp, self.foe_hp + self.berry)
            self.berry = 0
        if move.effect == "STRUGGLE":
            self.hp[mon.name] = max(0, self.hp[mon.name] - max(1, damage // 4))
        if move.effect == "ABSORB" and damage:
            self.hp[mon.name] = min(mon.max_hp, self.hp[mon.name] + max(1, damage // 2))

    # -- decisions
    def next_member(self, current):
        for name in self.order:
            if name in self.alive and name != current:
                return name
        return None

    def usable(self, mon, move):
        return not move.pp or self.pp[(mon.name, move.name)] > 0

    def choose_move(self, mon, scripted):
        if scripted is not None:
            move = next((move for move in mon.moves if move.name == scripted), None)
            if move and self.usable(mon, move):
                return move
        damaging = [move for move in mon.moves if move.damaging and self.usable(mon, move)]
        if damaging:
            return max(damaging, key=lambda move: move.mean)
        spare = [move for move in mon.moves if (not move.pp or self.pp[(mon.name, move.name)] > 0)]
        if spare:
            if self.trapped or self.next_member(mon.name) is None:
                return spare[
                    0
                ]  # cannot leave: it burns a turn on a move that does nothing until the PP is gone, then Struggles
            return None  # nothing left that damages: the caller brings someone else in
        return self.struggle(mon)

    def struggle(self, mon):
        """Out of PP everywhere: Struggle is typeless, always hits and recoils for a quarter of the damage (pret: RECOIL_25). Power 50 against Scratch-like
        40, so scale the member's strongest listed physical move by 50/40 as a stand-in for the figure the context does not carry.
        """

        physical = [move for move in mon.moves if move.damaging and move.physical] or [
            move for move in mon.moves if move.damaging
        ]
        if not physical:
            return None
        base = max(physical, key=lambda move: move.high)
        return SimMove(
            "Struggle",
            max(1, int(base.low * 1.25)),
            max(1, int(base.high * 1.25)),
            1.0,
            True,
            "STRUGGLE",
            crit_chance=1 / 16,
        )

    def want_potion(self, mon):
        if not self.potions or not self.s.potion_heal:
            return False
        worst = max(
            (mon.incoming.get(move.name, (0, move.high))[1] for move in self.s.foe.moves if move.damaging), default=0
        )
        return (
            self.hp[mon.name] <= worst
            and self.hp[mon.name] + self.s.potion_heal > self.hp[mon.name]
            and mon.max_hp - self.hp[mon.name] >= self.s.potion_heal // 2
        )

    def run(self) -> Outcome:
        s, plan = self.s, self.plan
        active = plan.opener
        scripted_member = plan.opener
        setup_left = plan.count if plan.setup else 0
        turns, start_hp = 0, sum(self.hp.values())
        if (
            active != s.active and not s.free_opener
        ):  # voluntary switch: the foe gets a free action on the incoming member
            turns += 1
            mon = self.mons[active]
            self.foe_act(mon, self.foe_choice(mon))
            if self.hp[active] <= 0:
                self.alive.remove(active)
                self.faints.append(active)
                active = self.next_member(active)
        else:
            self.alive = list(self.alive)
        guard = 0
        while self.foe_hp > 0 and active is not None and guard < 400:
            guard += 1
            turns += 1
            mon = self.mons[active]
            scripted = None
            if active == scripted_member:
                scripted = plan.setup if setup_left > 0 else plan.finisher
            if (
                plan.handoff
                and active == scripted_member
                and setup_left <= 0
                and not self.trapped
                and plan.handoff in self.alive
            ):
                self.my_stage[active] = {}  # stages do not survive a switch
                active = plan.handoff  # setup done: the fresh attacker comes in and takes the foe's free action
                scripted_member = None
                incoming = self.mons[active]
                self.foe_act(incoming, self.foe_choice(incoming))
                if self.hp[active] <= 0:
                    self.alive.remove(active)
                    self.faints.append(active)
                    self.trapped = False
                    active = self.next_member(active)
                continue
            if self.want_potion(mon):
                move = "potion"
            else:
                move = self.choose_move(mon, scripted)
            if (
                move is None
            ):  # out of damaging PP: this member is spent, bring in the next one (a free foe action) unless trapped
                replacement = None if self.trapped else self.next_member(active)
                if replacement is None:
                    break
                self.my_stage[active] = {}
                active = replacement
                scripted_member = None
                self.foe_act(self.mons[active], self.foe_choice(self.mons[active]))
                if self.hp[active] <= 0:
                    self.alive.remove(active)
                    self.faints.append(active)
                    active = self.next_member(active)
                continue
            my_priority = 6 if move == "potion" else move.priority
            foe_choice = self.foe_choice(mon)
            foe_priority = 0 if foe_choice in (None, "potion") else foe_choice.priority
            if foe_choice == "potion":
                foe_first = False
            else:
                foe_first = not self.i_go_first(mon, my_priority, foe_priority)
            if move == "potion":
                foe_first = False
            if foe_first:
                self.foe_act(mon, foe_choice)
                if self.hp[active] > 0:
                    self.my_act(mon, move)
            else:
                self.my_act(mon, move)
                if self.foe_hp > 0:
                    self.foe_act(mon, foe_choice)
            if active == scripted_member and setup_left > 0 and move != "potion" and move.name == plan.setup:
                setup_left -= 1
            if self.hp[active] <= 0:
                self.alive.remove(active)
                self.faints.append(active)
                self.trapped = False
                self.my_stage.pop(active, None)
                active = self.next_member(active)
        self.final_active = active
        return Outcome(
            self.foe_hp <= 0, tuple(self.faints), turns, start_hp - sum(self.hp.values()), s.potions - self.potions
        )


@dataclass
class PlanStats:
    plan: Plan
    n: int = 0
    wins: int = 0
    faint_total: int = 0
    faint_sq: int = 0
    clean: int = 0
    turns: int = 0
    hp_lost: int = 0
    potions: int = 0
    faint_by: dict = field(default_factory=dict)

    def add(self, outcome: Outcome) -> None:
        self.n += 1
        self.wins += outcome.won
        count = len(outcome.faints)
        self.faint_total += count
        self.faint_sq += count * count
        self.clean += outcome.won and not outcome.faints
        self.turns += outcome.turns
        self.hp_lost += outcome.hp_lost
        self.potions += outcome.potions_used
        for name in outcome.faints:
            self.faint_by[name] = self.faint_by.get(name, 0) + 1

    @property
    def mean_faints(self) -> float:
        return self.faint_total / self.n

    @property
    def stderr(self) -> float:
        mean = self.mean_faints
        return math.sqrt(max(0.0, self.faint_sq / self.n - mean * mean) / self.n)

    def key(self):
        return (self.mean_faints + (1 - self.wins / self.n) * 6, -self.clean / self.n, self.hp_lost / self.n)


def evaluate(
    scenario: Scenario,
    rollouts: int = 1500,
    screen: int = 150,
    keep: int = 24,
    seed: int = 1,
    plans: list[Plan] | None = None,
    deadline_seconds: float | None = None,
) -> list[PlanStats]:
    """Successive halving: every plan gets ``screen`` rollouts, the best ``keep`` get the rest. Seeds are shared across plans.

    ``deadline_seconds`` bounds the refinement stage (the screening always completes, so every plan has a comparable score).
    """

    import time

    started = time.monotonic()
    plans = plans if plans is not None else generate_plans(scenario)
    stats = [PlanStats(plan) for plan in plans]
    for index in range(screen):
        for item in stats:
            item.add(Rollout(scenario, item.plan, random.Random(seed * 1_000_003 + index)).run())
    stats.sort(key=PlanStats.key)
    finalists = stats[:keep]
    for index in range(screen, rollouts):
        if deadline_seconds is not None and time.monotonic() - started > deadline_seconds:
            break
        for item in finalists:
            item.add(Rollout(scenario, item.plan, random.Random(seed * 1_000_003 + index)).run())
    finalists.sort(key=PlanStats.key)
    return finalists


def recommend(stats: list[PlanStats], tolerance: float = 0.05) -> PlanStats:
    """Safety first, then speed: among plans within ``tolerance`` mean faints (and two standard errors) of the safest, take the one with the fewest turns."""

    safest = min(stats, key=lambda item: item.mean_faints)
    near = [
        item
        for item in stats
        if item.mean_faints <= safest.mean_faints + max(tolerance, 2 * safest.stderr, 2 * item.stderr)
    ]
    return min(near, key=lambda item: (item.turns / item.n, item.mean_faints))


def frontier(stats: list[PlanStats]) -> list[PlanStats]:
    """Plans no other plan beats on both mean faints and turns, safest first."""

    ordered = sorted(stats, key=lambda item: (item.mean_faints, item.turns / item.n))
    result, best_turns = [], float("inf")
    for item in ordered:
        turns = item.turns / item.n
        if turns < best_turns:
            result.append(item)
            best_turns = turns
    return result


ASSUMPTIONS = tuple((policy, speed) for policy in ("ai", "worst", "random") for speed in ("real", "last"))


def robust_table(scenario: Scenario, plans: list[Plan], rollouts: int = 600, seed: int = 1) -> list[dict]:
    """Every plan under every foe-policy/speed assumption, same seeds. Regret = faints above the best plan under that assumption."""

    from dataclasses import replace as dc_replace

    table = {plan: {} for plan in plans}
    for policy, speed in ASSUMPTIONS:
        variant = dc_replace(scenario, foe_policy=policy, speed=speed)
        for plan in plans:
            stats = PlanStats(plan)
            for index in range(rollouts):
                stats.add(Rollout(variant, plan, random.Random(seed * 1_000_003 + index)).run())
            table[plan][(policy, speed)] = stats.mean_faints
    best = {key: min(values[key] for values in table.values()) for key in ASSUMPTIONS}
    rows = [
        {
            "plan": plan,
            "faints": values,
            "mean": sum(values.values()) / len(values),
            "worst": max(values.values()),
            "regret": max(values[key] - best[key] for key in ASSUMPTIONS),
        }
        for plan, values in table.items()
    ]
    rows.sort(key=lambda row: (row["regret"], row["mean"]))
    return rows


def lead_table(scenario: Scenario, rollouts: int = 800, seed: int = 1) -> list[PlanStats]:
    """Who should open? Each member starts on the field (no free foe action), with its own best plan; one row per opener."""

    from dataclasses import replace as dc_replace

    free = dc_replace(scenario, free_opener=True, can_switch=True)
    best = {}
    for item in evaluate(free, rollouts=rollouts, screen=100, keep=60, seed=seed):
        best.setdefault(item.plan.opener, item)
    return sorted(best.values(), key=PlanStats.key)


@dataclass(frozen=True)
class Team:
    stages: tuple[Scenario, ...]  # one per foe, in order; members share names (matched by party index) across stages


@dataclass
class TeamOutcome:
    won: bool
    faints: tuple
    turns: int
    potions_used: int
    stage_turns: tuple
    foe_potions_left: int = 0


def canonical_names(first: Scenario) -> dict[int, str]:
    return {mon.party_index: mon.name for mon in first.mons}


def rename_by_party_index(scenario: Scenario, names: dict[int, str]) -> Scenario:
    """Contexts name the active member by species and the bench by nickname; party index is the stable identity."""

    from dataclasses import replace as dc_replace

    active_index = next((mon.party_index for mon in scenario.mons if mon.name == scenario.active), -1)
    mons = tuple(dc_replace(mon, name=names.get(mon.party_index, mon.name)) for mon in scenario.mons)
    return dc_replace(scenario, mons=mons, active=names.get(active_index, scenario.active))


def with_status_moves_from(scenario: Scenario, later: Scenario) -> Scenario:
    """Add the zero-damage moves a later recording shows for a member (old recordings dropped bench status moves; their effect does not depend on the foe)."""

    from dataclasses import replace as dc_replace

    extra = {mon.party_index: [move for move in mon.moves if not move.damaging] for mon in later.mons}
    mons = []
    for mon in scenario.mons:
        have = {move.name for move in mon.moves}
        added = tuple(move for move in extra.get(mon.party_index, []) if move.name not in have)
        mons.append(dc_replace(mon, moves=mon.moves + added))
    return dc_replace(scenario, mons=tuple(mons))


def run_team(team: Team, plans: tuple, rng: random.Random) -> TeamOutcome:
    from dataclasses import replace as dc_replace

    first = team.stages[0]
    hp = {mon.name: mon.hp for mon in first.mons}
    pp = {(mon.name, move.name): move.pp for mon in first.mons for move in mon.moves if move.pp}
    alive = set(hp)
    active, potions, foe_potions = first.active, first.potions, first.foe_potions
    faints, turns, stage_turns, potions_used = [], 0, [], 0
    for index, base in enumerate(team.stages):
        mons = []
        for mon in base.mons:
            if mon.name not in alive:
                continue
            moves = tuple(
                dc_replace(move, pp=(pp.get((mon.name, move.name), move.pp) or -1) if move.pp else 0)
                for move in mon.moves
            )
            mons.append(dc_replace(mon, hp=hp[mon.name], moves=moves))
        if not mons:
            return TeamOutcome(False, tuple(faints), turns, potions_used, tuple(stage_turns))
        if active not in alive:
            active = mons[0].name
        scenario = dc_replace(
            base,
            mons=tuple(mons),
            active=active,
            potions=potions,
            foe_potions=foe_potions,
            free_opener=base.free_opener,
            foe_items_total=first.foe_items_total or first.foe_potions,
            foe_party_remaining=len(team.stages) - index,
        )
        plan = plans[index]
        if plan is None or plan.opener not in alive:
            plan = Plan(active, None, 0, "")
        rollout = Rollout(scenario, plan, rng)
        outcome = rollout.run()
        turns += outcome.turns
        stage_turns.append(outcome.turns)
        faints.extend(outcome.faints)
        potions_used += outcome.potions_used
        potions, foe_potions = rollout.potions, rollout.foe_potions
        for name in outcome.faints:
            alive.discard(name)
        for name, value in rollout.hp.items():
            if name in hp:
                hp[name] = value
        for key, value in rollout.pp.items():
            pp[key] = value
        if not outcome.won:
            return TeamOutcome(False, tuple(faints), turns, potions_used, tuple(stage_turns))
        active = rollout.final_active if rollout.final_active in alive else None
        if active is None:
            active = next(iter(sorted(alive)), None)
    return TeamOutcome(True, tuple(faints), turns, potions_used, tuple(stage_turns), foe_potions)


@dataclass
class TeamStats:
    plans: tuple
    n: int = 0
    wins: int = 0
    faint_total: int = 0
    clean: int = 0
    turns: int = 0
    potions: int = 0
    faint_by: dict = field(default_factory=dict)

    def add(self, outcome: TeamOutcome) -> None:
        self.n += 1
        self.wins += outcome.won
        self.faint_total += len(outcome.faints)
        self.clean += outcome.won and not outcome.faints
        self.turns += outcome.turns
        self.potions += outcome.potions_used
        for name in outcome.faints:
            self.faint_by[name] = self.faint_by.get(name, 0) + 1

    @property
    def mean_faints(self) -> float:
        return self.faint_total / self.n

    def key(self):
        return (self.mean_faints + (1 - self.wins / self.n) * 6, -self.clean / self.n, self.turns / self.n)

    def label(self) -> str:
        return "  |  ".join(plan.label() if plan else "(stay in)" for plan in self.plans)


def stage_library(stage: Scenario, first: bool, per_stage: int = 3, rollouts: int = 300) -> list:
    """Candidate plans for one foe: for the opening foe the best plan per opener (that is the lead choice), later the best few plus plain 'stay in'."""

    if first:
        return [item.plan for item in lead_table(stage, rollouts=rollouts)]
    ranked = evaluate(stage, rollouts=rollouts, screen=60, keep=12)
    plans = [item.plan for item in ranked[:per_stage]]
    return plans + [None]


def evaluate_team(
    team: Team, rollouts: int = 600, per_stage: int = 3, seed: int = 1, libraries: list | None = None
) -> list[TeamStats]:
    import itertools

    libraries = libraries or [stage_library(stage, index == 0, per_stage) for index, stage in enumerate(team.stages)]
    stats = [TeamStats(combo) for combo in itertools.product(*libraries)]
    for item in stats:
        for index in range(rollouts):
            item.add(run_team(team, item.plans, random.Random(seed * 1_000_003 + index)))
    stats.sort(key=TeamStats.key)
    return stats


def parse_plan(text: str) -> Plan:
    """``OPENER/SETUP/COUNT/FINISHER[/HANDOFF]``; leave SETUP and COUNT empty for a plan with no setup, e.g. ``Wingull///Water Gun``."""

    parts = (text.split("/") + ["", "", "", "", ""])[:5]
    opener, setup, count, finisher, handoff = parts
    return Plan(opener, setup or None, int(count) if count else 0, finisher, handoff or None)


def assess_plan(scenario: Scenario, plan: Plan, rollouts: int = 800, seed: int = 1, tolerance: float = 0.05) -> dict:
    """Is the plan I am executing still right from THIS state? It is scored against every plan generated from the current state (same seeds).

    Rerunning the whole ranking from the live state after each foe is just ``evaluate`` on the new scenario; this answers the narrower question of
    whether the plan in hand needs to change, and by how much.
    """

    plans = generate_plans(scenario)
    if plan not in plans:
        plans.append(plan)
    ranked = evaluate(scenario, rollouts=rollouts, screen=rollouts, keep=len(plans), seed=seed, plans=plans)
    mine = next(item for item in ranked if item.plan == plan)
    best = recommend(ranked, tolerance)
    regret = mine.mean_faints - min(item.mean_faints for item in ranked)
    slack = max(tolerance, 2 * mine.stderr)
    return {
        "mine": mine,
        "best": best,
        "safest": min(ranked, key=lambda item: item.mean_faints),
        "regret": regret,
        "advice": "keep" if regret <= slack else "change",
        "ranked": ranked,
    }


# ---------------------------------------------------------------------------------------------------------------------------------------------------
# Live use: pick a plan from the current state, say what it intends, and name the action it implies right now.
# ---------------------------------------------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PlanSummary:
    """What the bot intends in this battle, in terms a person can read, plus the numbers behind it. Re-derived from the live state every turn."""

    label: str
    intent: str
    opener: str
    opener_party_index: int
    setup: str | None
    setup_count: int
    finisher: str
    handoff: str | None
    handoff_party_index: int | None
    expected_faints: float
    faint_chances: tuple  # ((display name, chance), ...) most likely first
    turns: float
    potions: float
    clean_chance: float
    sacrifice: str | None  # a member the plan expects to lose (about even odds or worse)
    stay_in_label: str
    stay_in_faints: float
    next_kind: str  # "switch", "move" or "potion"
    next_target: object  # party index for a switch, move name for a move, None for a potion
    assumptions: str
    next_label: str = ""  # the next step in words: "use Sand-attack", "switch to Shelly (Nincada)", "use a Potion"
    foe: str = ""  # the opposing Pokémon this plan is for (a trainer has several; each gets its own plan)

    def headline(self) -> str:
        """One short line: the idea and what it is expected to cost."""

        cost = f"~{self.expected_faints:.1f} faints" + (f", {self.sacrifice} likely lost" if self.sacrifice else "")
        return f"{self.intent} ({cost}, ~{self.turns:.0f} turns)"


_STAT_WORDS = {
    "accuracy": "accuracy",
    "evasion": "evasiveness",
    "attack": "Attack",
    "defense": "Defense",
    "speed": "Speed",
    "special_attack": "Sp. Atk",
    "special_defense": "Sp. Def",
}


def _setup_phrase(scenario: Scenario, plan: Plan) -> str:
    mon = next((item for item in scenario.mons if item.name == plan.opener), None)
    move = next((item for item in (mon.moves if mon else ()) if item.name == plan.setup), None)
    effect = move.stat_effect if move else None
    if not effect:
        return f"uses {plan.setup} {plan.count} times"
    target, stat, delta = effect
    word = _STAT_WORDS.get(stat, stat)
    verb = "lowers" if delta < 0 else "raises"
    who = "the foe's" if target == "opponent" else "its own"
    return f"uses {plan.setup} {plan.count} times ({verb} {who} {word})"


def next_step(scenario: Scenario, plan: Plan) -> tuple[str, object]:
    """The action this plan asks for right now: ``("switch", member name)``, ``("potion", None)`` or ``("move", move name)``."""

    if plan.opener != scenario.active:
        return "switch", plan.opener
    mon = next(item for item in scenario.mons if item.name == scenario.active)
    rollout = Rollout(scenario, plan, random.Random(0))
    if rollout.want_potion(mon):
        return "potion", None
    if plan.setup and plan.count > 0:
        return "move", plan.setup
    if plan.handoff and plan.handoff != scenario.active and any(item.name == plan.handoff for item in scenario.mons):
        return "switch", plan.handoff
    return "move", plan.finisher


def choose_live_plan(
    scenario: Scenario,
    labels: dict[int, str] | None = None,
    *,
    rollouts: int = 480,
    screen: int = 40,
    budget_seconds: float = 2.0,
    seed: int = 1,
    tolerance: float = 0.05,
    stay_rollouts: int = 200,
) -> PlanSummary | None:
    """Rank whole plans from this state, take the safest (then quickest within ``tolerance`` faints), and summarise it. ``None`` when no plan exists."""

    labels = labels or {}
    if labels:
        # Contexts name the active member by species and the bench by nickname; one stable name per member keeps a plan's identity the same from turn to turn.
        scenario = rename_by_party_index(scenario, labels)
    plans = generate_plans(scenario)
    if not plans:
        return None
    ranked = evaluate(
        scenario, rollouts=rollouts, screen=screen, keep=12, seed=seed, plans=plans, deadline_seconds=budget_seconds
    )
    best = recommend(ranked, tolerance)
    stay_plans = [plan for plan in plans if plan.opener == scenario.active and not plan.setup]
    stay = (
        min(
            evaluate(
                scenario,
                rollouts=stay_rollouts,
                screen=stay_rollouts,
                keep=len(stay_plans),
                seed=seed,
                plans=stay_plans,
            ),
            key=lambda item: item.mean_faints,
        )
        if stay_plans
        else None
    )
    plan = best.plan
    by_name = {item.name: item for item in scenario.mons}

    def show(name):
        member = by_name.get(name)
        return labels.get(member.party_index, name) if member else name

    chances = tuple(
        (show(name), count / best.n) for name, count in sorted(best.faint_by.items(), key=lambda pair: -pair[1])
    )
    sacrifice = next((who for who, chance in chances if chance >= 0.5), None)
    if plan.setup and plan.handoff:
        idea = f"{show(plan.opener)} {_setup_phrase(scenario, plan)}, then hands off to {show(plan.handoff)}"
    elif plan.setup:
        idea = f"{show(plan.opener)} {_setup_phrase(scenario, plan)}, then fights on with {plan.finisher}"
    elif plan.opener != scenario.active:
        idea = f"switch to {show(plan.opener)} and attack with {plan.finisher}"
    else:
        idea = f"{show(plan.opener)} attacks with {plan.finisher}"
    kind, target = next_step(scenario, plan)
    next_label = {"potion": "use a Potion", "move": f"use {target}", "switch": f"switch to {show(target)}"}[kind]
    if kind == "switch":
        member = by_name.get(target)
        target = member.party_index if member else None
    foe_note = {
        "ai": "foe follows its ROM trainer AI",
        "random": "foe picks a random move",
        "worst": "foe always hits hardest",
    }.get(scenario.foe_policy, scenario.foe_policy)
    items = []
    if scenario.foe_potions:
        items.append(f"{scenario.foe_potions} foe Potion(s)")
    if scenario.foe_berry:
        items.append("a held berry")
    assumptions = f"{foe_note}; real speeds; {', '.join(items) if items else 'no foe items'}; rolls uniform"
    return PlanSummary(
        label=plan.label(),
        intent=idea,
        opener=plan.opener,
        opener_party_index=by_name[plan.opener].party_index,
        setup=plan.setup,
        setup_count=plan.count,
        finisher=plan.finisher,
        handoff=plan.handoff,
        handoff_party_index=by_name[plan.handoff].party_index if plan.handoff in by_name else None,
        expected_faints=best.mean_faints,
        faint_chances=chances,
        turns=best.turns / best.n,
        potions=best.potions / best.n,
        clean_chance=best.clean / best.n,
        sacrifice=sacrifice,
        stay_in_label=stay.plan.label() if stay else "",
        stay_in_faints=stay.mean_faints if stay else 0.0,
        next_kind=kind,
        next_target=target,
        assumptions=assumptions,
        next_label=next_label,
        foe=scenario.foe.name,
    )
