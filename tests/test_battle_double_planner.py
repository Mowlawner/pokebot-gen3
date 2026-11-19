"""Fixture tests for the conservative joint double-battle planner."""

from types import SimpleNamespace

from modules.battle_double_planner import DoubleAttack, DoubleSwitch, plan_double_battle


def _move(name, power=40, *, target="SELECTED", effect="HIT", accuracy=1.0, priority=0):
    return SimpleNamespace(
        name=name, base_power=power, target=target, effect=effect, accuracy=accuracy, priority=priority
    )


def _learned(move, pp=10):
    return SimpleNamespace(move=move, pp=pp)


def _mon(name, hp, speed, moves, *, bide_turns=0, bide_damage=0, total_hp=None):
    return SimpleNamespace(
        name=name,
        species=SimpleNamespace(name=name),
        current_hp=hp,
        total_hp=total_hp or hp,
        stats=SimpleNamespace(speed=speed),
        moves=tuple(_learned(move) for move in moves),
        disabled_move=None,
        disabled_turns_remaining=0,
        bide_turns_remaining=bide_turns,
        bide_damage=bide_damage,
        bide_damage_known=True,
    )


def _table(entries, default=0):
    """Damage function keyed by (attacker name, move name, defender name) -> (min, max)."""

    def damage(move, attacker, defender, is_critical_hit=False):
        low, high = entries.get((attacker.name, move.name, defender.name), (default, default))
        if is_critical_hit:
            low, high = low * 2, high * 2
        return SimpleNamespace(min=low, max=high)

    return damage


def _plan(own, foes, entries, bench=(), banned=()):
    return plan_double_battle(
        own, foes, bench=list(bench), damage=_table(entries), banned_moves=banned
    )


TACKLE = _move("Tackle", 35)
POUND = _move("Pound", 40)
SCRATCH = _move("Scratch", 40)


def test_focus_fire_removes_the_dangerous_foe_before_it_acts():
    # Neither of our slots can KO the strong foe alone, but together they do
    # before it moves; the weak foe's hit is survivable.
    left = _mon("Left", 30, 50, [TACKLE])
    right = _mon("Right", 30, 45, [POUND])
    strong = _mon("Strong", 20, 10, [SCRATCH])
    weak = _mon("Weak", 20, 10, [TACKLE])
    entries = {
        ("Left", "Tackle", "Strong"): (10, 12),
        ("Right", "Pound", "Strong"): (10, 12),
        ("Left", "Tackle", "Weak"): (10, 12),
        ("Right", "Pound", "Weak"): (10, 12),
        ("Strong", "Scratch", "Left"): (20, 22),
        ("Strong", "Scratch", "Right"): (20, 22),
        ("Weak", "Tackle", "Left"): (3, 4),
        ("Weak", "Tackle", "Right"): (3, 4),
    }
    plan = _plan({0: left, 1: right}, {"left": strong, "right": weak}, entries)
    assert plan.ok
    assert plan.actions[0].target == "left" and plan.actions[1].target == "left"
    assert plan.rating.removed_foes == 1


def test_no_overkill_when_one_slot_already_guarantees_the_knockout():
    left = _mon("Left", 30, 50, [TACKLE])
    right = _mon("Right", 30, 45, [POUND])
    first = _mon("First", 8, 10, [SCRATCH])
    second = _mon("Second", 20, 10, [SCRATCH])
    entries = {
        ("Left", "Tackle", "First"): (9, 10),
        ("Right", "Pound", "First"): (9, 10),
        ("Left", "Tackle", "Second"): (6, 7),
        ("Right", "Pound", "Second"): (6, 7),
        ("First", "Scratch", "Left"): (5, 6),
        ("First", "Scratch", "Right"): (5, 6),
        ("Second", "Scratch", "Left"): (5, 6),
        ("Second", "Scratch", "Right"): (5, 6),
    }
    plan = _plan({0: left, 1: right}, {"left": first, "right": second}, entries)
    assert plan.ok
    assert {plan.actions[0].target, plan.actions[1].target} == {"left", "right"}


def test_never_chooses_a_move_that_hits_our_own_partner():
    earthquake = _move("Earthquake", 100, target="FOES_AND_ALLY", effect="EARTHQUAKE")
    left = _mon("Left", 30, 50, [earthquake, TACKLE])
    right = _mon("Right", 30, 45, [POUND])
    foe = _mon("Foe", 40, 10, [SCRATCH])
    entries = {
        ("Left", "Earthquake", "Foe"): (90, 99),
        ("Left", "Tackle", "Foe"): (5, 6),
        ("Right", "Pound", "Foe"): (5, 6),
    }
    plan = _plan({0: left, 1: right}, {"left": foe}, entries)
    assert plan.ok
    assert plan.actions[0].move_name == "Tackle"


def test_spread_move_counts_damage_on_both_foes():
    razor_leaf = _move("Razor Leaf", 55, target="BOTH", effect="HIGH_CRITICAL")
    left = _mon("Left", 30, 50, [razor_leaf, TACKLE])
    right = _mon("Right", 30, 45, [POUND])
    a = _mon("A", 20, 10, [SCRATCH])
    b = _mon("B", 20, 10, [SCRATCH])
    entries = {
        ("Left", "Razor Leaf", "A"): (7, 8),
        ("Left", "Razor Leaf", "B"): (7, 8),
        ("Left", "Tackle", "A"): (10, 11),
        ("Left", "Tackle", "B"): (10, 11),
        ("Right", "Pound", "A"): (4, 5),
        ("Right", "Pound", "B"): (4, 5),
    }
    plan = _plan({0: left, 1: right}, {"left": a, "right": b}, entries)
    # Spread 7+7 = 14 effective damage beats Tackle's 10 on one foe when the partner adds 4 to one foe.
    assert plan.actions[0].move_name == "Razor Leaf"
    assert plan.actions[0].target == "spread"


def test_endangered_slot_switches_to_a_bench_member_that_survives():
    left = _mon("Left", 6, 50, [TACKLE])
    right = _mon("Right", 40, 45, [POUND])
    foe_a = _mon("A", 60, 60, [SCRATCH])
    foe_b = _mon("B", 60, 60, [SCRATCH])
    reserve = _mon("Reserve", 40, 20, [TACKLE])
    entries = {
        ("A", "Scratch", "Left"): (5, 6),
        ("B", "Scratch", "Left"): (5, 6),
        ("A", "Scratch", "Right"): (5, 6),
        ("B", "Scratch", "Right"): (5, 6),
        ("A", "Scratch", "Reserve"): (5, 6),
        ("B", "Scratch", "Reserve"): (5, 6),
        ("Left", "Tackle", "A"): (3, 4),
        ("Right", "Pound", "A"): (3, 4),
        ("Left", "Tackle", "B"): (3, 4),
        ("Right", "Pound", "B"): (3, 4),
    }
    plan = _plan({0: left, 1: right}, {"left": foe_a, "right": foe_b}, entries, bench=[(2, reserve)])
    assert plan.ok
    assert isinstance(plan.actions[0], DoubleSwitch) and plan.actions[0].party_index == 2
    assert isinstance(plan.actions[1], DoubleAttack)


def test_stops_when_no_joint_action_keeps_every_slot_alive():
    left = _mon("Left", 6, 50, [TACKLE])
    right = _mon("Right", 40, 45, [POUND])
    foe_a = _mon("A", 60, 60, [SCRATCH])
    foe_b = _mon("B", 60, 60, [SCRATCH])
    entries = {
        ("A", "Scratch", "Left"): (5, 6),
        ("B", "Scratch", "Left"): (5, 6),
        ("A", "Scratch", "Right"): (5, 6),
        ("B", "Scratch", "Right"): (5, 6),
    }
    plan = _plan({0: left, 1: right}, {"left": foe_a, "right": foe_b}, entries)
    assert not plan.ok
    assert "keeps every slot alive" in plan.stop_reason


def test_slot_is_not_switched_out_just_because_a_bench_member_resists():
    # Both options are survivable; the bench member takes less damage, but the
    # healthy slot must keep attacking instead of cycling out every turn.
    left = _mon("Left", 30, 50, [TACKLE])
    right = _mon("Right", 30, 45, [POUND])
    foe = _mon("Foe", 40, 10, [SCRATCH])
    reserve = _mon("Reserve", 30, 20, [TACKLE])
    entries = {
        ("Foe", "Scratch", "Left"): (8, 9),
        ("Foe", "Scratch", "Right"): (8, 9),
        ("Foe", "Scratch", "Reserve"): (1, 1),
        ("Left", "Tackle", "Foe"): (5, 6),
        ("Right", "Pound", "Foe"): (5, 6),
    }
    plan = _plan({0: left, 1: right}, {"left": foe}, entries, bench=[(2, reserve)])
    assert plan.ok
    assert all(isinstance(action, DoubleAttack) for action in plan.actions.values())


def test_a_slower_knockout_does_not_remove_a_faster_foe():
    left = _mon("Left", 10, 5, [TACKLE])
    right = _mon("Right", 40, 4, [POUND])
    fast = _mon("Fast", 5, 99, [SCRATCH])
    entries = {
        ("Fast", "Scratch", "Left"): (12, 13),
        ("Fast", "Scratch", "Right"): (12, 13),
        ("Left", "Tackle", "Fast"): (9, 10),
        ("Right", "Pound", "Fast"): (9, 10),
    }
    plan = _plan({0: left, 1: right}, {"left": fast}, entries)
    # The foe moves first and would faint the 10 HP slot even though we could KO it afterwards.
    assert not plan.ok


def test_a_faster_priority_knockout_does_remove_the_foe():
    quick = _move("Quick Attack", 40, effect="QUICK_ATTACK", priority=1)
    left = _mon("Left", 10, 5, [quick])
    right = _mon("Right", 40, 4, [POUND])
    fast = _mon("Fast", 5, 99, [SCRATCH])
    entries = {
        ("Fast", "Scratch", "Left"): (12, 13),
        ("Fast", "Scratch", "Right"): (12, 13),
        ("Left", "Quick Attack", "Fast"): (9, 10),
        ("Right", "Pound", "Fast"): (9, 10),
    }
    plan = _plan({0: left, 1: right}, {"left": fast}, entries)
    assert plan.ok
    assert plan.actions[0].move_name == "Quick Attack"
    assert plan.rating.removed_foes == 1


def test_bide_foe_is_left_alone_when_hitting_it_would_raise_the_release():
    bide = _move("Bide", 1, target="USER", effect="BIDE")
    left = _mon("Left", 15, 50, [TACKLE])
    right = _mon("Right", 40, 45, [POUND])
    biding = _mon("Seedot", 20, 10, [bide], bide_turns=2, bide_damage=0)
    other = _mon("Lotad", 20, 10, [_move("Astonish", 30)])
    entries = {
        ("Left", "Tackle", "Seedot"): (4, 5),
        ("Right", "Pound", "Seedot"): (7, 8),
        ("Left", "Tackle", "Lotad"): (4, 5),
        ("Right", "Pound", "Lotad"): (7, 8),
        ("Lotad", "Astonish", "Left"): (3, 4),
        ("Lotad", "Astonish", "Right"): (3, 4),
    }
    plan = _plan({0: left, 1: right}, {"left": biding, "right": other}, entries)
    assert plan.ok
    # Hitting Seedot stores damage that is released doubled; both slots go after Lotad.
    assert plan.actions[0].target == "right" and plan.actions[1].target == "right"


def test_bide_release_is_modeled_from_stored_damage():
    bide = _move("Bide", 1, target="USER", effect="BIDE")
    left = _mon("Left", 15, 50, [TACKLE])
    right = _mon("Right", 15, 45, [POUND])
    biding = _mon("Seedot", 20, 10, [bide], bide_turns=1, bide_damage=9)
    entries = {
        ("Left", "Tackle", "Seedot"): (4, 5),
        ("Right", "Pound", "Seedot"): (4, 5),
    }
    plan = _plan({0: left, 1: right}, {"left": biding}, entries)
    # 9 stored, +10 more from our attacks = 38 released against 15 HP: neither slot survives it.
    assert not plan.ok


def test_unknown_opponent_moves_stop_the_plan():
    left = _mon("Left", 30, 50, [TACKLE])
    right = _mon("Right", 30, 45, [POUND])
    foe = _mon("Foe", 20, 10, [])
    plan = _plan({0: left, 1: right}, {"left": foe}, {})
    assert not plan.ok
    assert "unknown" in plan.stop_reason


def test_banned_moves_are_not_selected():
    banned = _move("Banned", 90)
    left = _mon("Left", 30, 50, [banned, TACKLE])
    right = _mon("Right", 30, 45, [POUND])
    foe = _mon("Foe", 60, 10, [SCRATCH])
    entries = {
        ("Left", "Banned", "Foe"): (40, 45),
        ("Left", "Tackle", "Foe"): (5, 6),
        ("Right", "Pound", "Foe"): (5, 6),
    }
    plan = _plan({0: left, 1: right}, {"left": foe}, entries, banned=("Banned",))
    assert plan.actions[0].move_name == "Tackle"


def test_a_paralysed_attacker_is_never_counted_as_a_guaranteed_knockout():
    left = _mon("Left", 30, 50, [TACKLE])
    left.status_permanent = SimpleNamespace(name="Paralysis")
    right = _mon("Right", 30, 45, [POUND])
    foe = _mon("Foe", 8, 1, [SCRATCH])
    entries = {
        ("Left", "Tackle", "Foe"): (9, 10),
        ("Right", "Pound", "Foe"): (3, 4),
        ("Foe", "Scratch", "Left"): (2, 3),
        ("Foe", "Scratch", "Right"): (2, 3),
    }
    plan = _plan({0: left, 1: right}, {"left": foe}, entries)
    assert plan.ok
    # The paralysed slot's KO is not guaranteed and the partner alone cannot finish it.
    assert plan.rating.removed_foes == 0


def test_counter_foe_is_treated_as_returning_twice_the_damage_dealt():
    counter = _move("Counter", 1, target="DEPENDS", effect="COUNTER", priority=-5)
    left = _mon("Left", 15, 50, [TACKLE])
    right = _mon("Right", 40, 45, [POUND])
    countering = _mon("Machop", 30, 10, [counter])
    other = _mon("Other", 30, 10, [_move("Astonish", 30)])
    entries = {
        ("Left", "Tackle", "Machop"): (8, 9),
        ("Right", "Pound", "Machop"): (8, 9),
        ("Left", "Tackle", "Other"): (8, 9),
        ("Right", "Pound", "Other"): (8, 9),
        ("Other", "Astonish", "Left"): (2, 3),
        ("Other", "Astonish", "Right"): (2, 3),
    }
    plan = _plan({0: left, 1: right}, {"left": countering, "right": other}, entries)
    # Hitting the Counter user with both slots (18 dealt) would return 36 to the 15 HP slot.
    assert plan.ok
    assert plan.actions[0].target == "right" and plan.actions[1].target == "right"
