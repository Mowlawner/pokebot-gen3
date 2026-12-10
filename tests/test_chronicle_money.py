"""The chronicle's money ledger: every held wallet change is an entry with a cause, and milestones carry the balance."""

from types import SimpleNamespace

import pytest

from modules.nuzlocke import chronicle as ch
from modules.nuzlocke.chronicle import ChronicleRecorder, ChronicleStore
from tests.test_chronicle import BattleEnded, BattleStarted, ended, of, snapshot, started

pytestmark = pytest.mark.unit


class Wallet:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


@pytest.fixture
def store(tmp_path):
    return ChronicleStore(tmp_path / "chronicle.jsonl")


def run(rec, wallet, start, frames, **snap):
    """Observe ``frames`` frames from ``start`` and return the next free frame."""

    for frame in range(start, start + frames):
        rec.observe(snapshot(frame, **snap))
    return start + frames


HOLD = ch.WALLET_READ_INTERVAL * (ch.WALLET_STABLE_READS + 1)


def test_the_first_read_is_a_baseline_and_a_held_change_is_an_entry_with_a_cause(store):
    wallet = Wallet(3000)
    rec = ChronicleRecorder(store, wallet_probe=wallet)
    frame = run(rec, wallet, 1, 40)
    assert of(store, "money_changed") == []
    wallet.value = 3200
    run(rec, wallet, frame, HOLD)
    (entry,) = of(store, "money_changed")
    assert entry["details"] == {"balance": 3200, "previous": 3000, "delta": 200, "cause": "other"}


def test_a_gain_after_a_won_trainer_battle_is_that_trainers_payout(store):
    wallet = Wallet(3000)
    rec = ChronicleRecorder(store, wallet_probe=wallet)
    frame = run(rec, wallet, 1, 20)
    rec.observe(snapshot(frame), events=[started(frame, trainer=True)])
    rec.observe(snapshot(frame + 1), events=[ended(frame + 1, trainer=True)])
    wallet.value = 3480
    run(rec, wallet, frame + 2, HOLD)
    (entry,) = of(store, "money_changed")
    assert entry["details"]["cause"] == "trainer_payout" and entry["details"]["delta"] == 480


def test_changes_inside_a_mart_are_purchases_and_sales(store):
    wallet = Wallet(1000)
    rec = ChronicleRecorder(store, wallet_probe=wallet)
    frame = run(rec, wallet, 1, 20, map_name="VIRIDIAN_CITY_MART")
    wallet.value = 700
    frame = run(rec, wallet, frame, HOLD, map_name="VIRIDIAN_CITY_MART")
    wallet.value = 800
    run(rec, wallet, frame, HOLD, map_name="VIRIDIAN_CITY_MART")
    assert [e["details"]["cause"] for e in of(store, "money_changed")] == ["purchase", "sale"]


def test_a_garbled_or_implausible_read_is_not_recorded(store):
    wallet = Wallet(3000)
    rec = ChronicleRecorder(store, wallet_probe=wallet)
    frame = run(rec, wallet, 1, 20)
    for bad in (1_997_871_846, -5, None, 3000 + ch.MAX_PLAUSIBLE_PAYOUT + 1):
        wallet.value = bad
        frame = run(rec, wallet, frame, HOLD)
    assert of(store, "money_changed") == []


def test_a_flickering_read_does_not_count_until_it_holds(store):
    wallet = Wallet(3000)
    rec = ChronicleRecorder(store, wallet_probe=wallet)
    frame = run(rec, wallet, 1, 20)
    wallet.value = 3100
    frame = run(rec, wallet, frame, ch.WALLET_READ_INTERVAL)  # one read only
    wallet.value = 3000
    run(rec, wallet, frame, HOLD)
    assert of(store, "money_changed") == []


def test_milestones_carry_the_balance(store):
    wallet = Wallet(4470)
    rec = ChronicleRecorder(store, wallet_probe=wallet)
    rec.observe(snapshot(1, badges=[("Stone", False)]))
    for frame in range(2, 2 + ch.STABLE_FRAMES + 2):
        rec.observe(snapshot(frame, badges=[("Stone", True)]))
    (badge,) = of(store, "badge_earned")
    assert badge["details"]["balance"] == 4470


def test_without_a_wallet_probe_nothing_changes(store):
    rec = ChronicleRecorder(store)
    run(rec, None, 1, 100)
    assert store.pending == ()


def test_the_ledger_summary_splits_income_and_spending_by_cause():
    from tools.money_ledger import summarise

    entries = [
        {"kind": "money_changed", "details": {"delta": 480, "cause": "trainer_payout"}},
        {"kind": "money_changed", "details": {"delta": -300, "cause": "purchase"}},
        {"kind": "badge_earned", "game_seconds": 9.0, "details": {"badge": "BADGE01_GET", "balance": 4470}},
    ]
    summary = summarise(entries)
    assert summary["income"] == {"trainer_payout": 480} and summary["spending"] == {"purchase": 300}
    assert summary["milestones"] == [("badge_earned", "BADGE01_GET", 4470, 9.0)]
