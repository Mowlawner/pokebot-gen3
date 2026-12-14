"""One definition of which item cures which status (supervised run 12: the planner chose Antidote, the executor rejected it four times)."""

from types import SimpleNamespace

import pytest

from modules.battle_action_selection import _battle_item_target_has_effect
from modules.battle_item_effects import (
    FULL_STATUS_ITEMS,
    STATUS_CURE_ITEMS,
    item_cures_status,
    normalize_status,
    status_cures_for,
)
from modules.battle_planner import _recovery_item
from modules.pokemon import StatusCondition, get_item_by_name


def target(status, hp=24, total=29):
    return SimpleNamespace(current_hp=hp, total_hp=total, status_condition=status)


def test_the_antidote_cures_the_poison_the_executor_rejected_in_run_12():
    """Torchic at 24/29, poisoned: the planner's Antidote must be accepted by the executor."""

    antidote = get_item_by_name("Antidote")
    poisoned = target(StatusCondition.Poison)
    battle_state = SimpleNamespace(
        own_side=SimpleNamespace(active_battler=SimpleNamespace(party_index=0, **vars(poisoned)))
    )
    assert _battle_item_target_has_effect(antidote, 0, battle_state) is True


@pytest.mark.parametrize(
    "item, status, cures",
    [
        ("Antidote", StatusCondition.Poison, True),
        ("Antidote", StatusCondition.BadPoison, True),
        ("Antidote", StatusCondition.Burn, False),
        ("Burn Heal", StatusCondition.Burn, True),
        ("Ice Heal", StatusCondition.Freeze, True),
        ("Awakening", StatusCondition.Sleep, True),
        ("Parlyz Heal", StatusCondition.Paralysis, True),  # the real item name; "Paralyze Heal" is not this game's
        ("Parlyz Heal", StatusCondition.Poison, False),
        ("Full Heal", StatusCondition.Poison, True),
        ("Full Restore", StatusCondition.Freeze, True),
        ("Potion", StatusCondition.Poison, False),
        ("Antidote", StatusCondition.Healthy, False),
    ],
)
def test_every_real_status_value_is_matched_by_the_right_real_item(item, status, cures):
    assert item_cures_status(item, status) is cures
    assert item_cures_status(item.upper(), status.value) is cures  # case and the raw value spelling do not matter


def test_the_executor_and_the_planner_use_the_same_table():
    for name, statuses in STATUS_CURE_ITEMS.items():
        item = SimpleNamespace(name=name.title(), parameter=0)
        assert _recovery_item(item, 1).status_healed == statuses


@pytest.mark.parametrize("status", [s for s in StatusCondition if s is not StatusCondition.Healthy])
def test_anything_the_planner_can_select_the_executor_accepts(status):
    """For every status and every medicine in the game: if the planner credits the item with curing the status, the executor must not reject it."""

    for name in list(STATUS_CURE_ITEMS) + sorted(FULL_STATUS_ITEMS):
        try:
            item = get_item_by_name(name.title())
        except Exception:
            continue  # an alias that is not an item in this game (e.g. "paralyze heal")
        planner_cures = "ALL" in _recovery_item(item, 1).status_healed or normalize_status(status) in {
            normalize_status(v) for v in _recovery_item(item, 1).status_healed
        }
        executor_accepts = _battle_item_target_has_effect(
            item,
            0,
            SimpleNamespace(
                own_side=SimpleNamespace(active_battler=SimpleNamespace(party_index=0, **vars(target(status, 29, 29))))
            ),
        )
        assert executor_accepts == planner_cures, (name, status)


def test_status_spellings_normalize_to_one_form():
    assert (
        normalize_status(StatusCondition.Poison)
        == normalize_status("poison")
        == normalize_status("Poisoned")
        == "poison"
    )
    assert normalize_status(StatusCondition.Paralysis) == normalize_status("paralyzed") == "paralysed"
    assert normalize_status(StatusCondition.BadPoison) == "badly poisoned"
    assert normalize_status(None) == "" and status_cures_for("nonsense") == frozenset()


def test_a_repeatedly_rejected_item_is_reported_without_any_debug_flag(monkeypatch):
    """The second rejection and each doubling name the item and what the executor saw (run 12's Antidote)."""

    from modules import battle_action_selection as bas

    bas._item_rejection_counts.clear()
    messages = []
    monkeypatch.setattr(bas, "print_always", lambda producer: messages.append(producer()))
    antidote = SimpleNamespace(name="Antidote")
    state = SimpleNamespace(
        own_side=SimpleNamespace(
            active_battler=SimpleNamespace(
                party_index=0, current_hp=24, total_hp=29, status_condition=StatusCondition.Poison
            )
        )
    )
    for _ in range(5):
        bas._report_repeated_item_rejection(antidote, 0, state)
    assert len(messages) == 2  # the 2nd and the 4th rejection
    assert "BATTLE_ITEM_REJECTED_REPEATEDLY" in messages[0] and "'Antidote'" in messages[0]
    assert "hp=24/29" in messages[0] and "status='poisoned'" in messages[0] and "rejections=4" in messages[1]
    bas._item_rejection_counts.clear()


def test_the_executor_reads_the_status_the_active_battler_calls_status_permanent():
    """FireRed run 57: the snapshot's battler has ``status_permanent`` and no ``status_condition``, so a poisoned Squirtle read as healthy."""

    antidote = get_item_by_name("Antidote")
    battler = SimpleNamespace(party_index=0, current_hp=11, total_hp=21, status_permanent=StatusCondition.Poison)
    battle_state = SimpleNamespace(own_side=SimpleNamespace(active_battler=battler))
    assert _battle_item_target_has_effect(antidote, 0, battle_state) is True
    battler.status_permanent = StatusCondition.Healthy
    assert _battle_item_target_has_effect(antidote, 0, battle_state) is False
