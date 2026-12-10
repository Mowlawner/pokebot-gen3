"""A wallet read the game cannot produce is thrown out, never counted as a payout (live run 44: $220 -> $1,997,871,846 at a map change)."""

import pytest

from modules.player import MAX_PLAUSIBLE_PAYOUT, MAX_WALLET, observed_payout, plausible_wallet


def test_the_wallet_is_a_whole_amount_between_zero_and_the_games_maximum():
    assert plausible_wallet(0) == 0
    assert plausible_wallet(220) == 220
    assert plausible_wallet(MAX_WALLET) == 999_999
    for bad in (-1, MAX_WALLET + 1, 1_997_871_846, 2**32 - 1, None, "220", 220.5, True):
        assert plausible_wallet(bad) is None


def test_an_ordinary_payout_is_the_gain():
    assert observed_payout(220, 520) == (300, False)
    assert observed_payout(220, 220 + MAX_PLAUSIBLE_PAYOUT) == (MAX_PLAUSIBLE_PAYOUT, False)


def test_run_44s_read_is_rejected_not_counted():
    assert observed_payout(220, 1_997_871_846) == (None, True)


def test_a_gain_no_battle_can_pay_is_rejected_even_inside_the_wallet_limit():
    assert observed_payout(220, 220 + MAX_PLAUSIBLE_PAYOUT + 1) == (None, True)
    assert observed_payout(1000, 900_000) == (None, True)


def test_no_gain_and_a_lower_wallet_are_neither_a_payout_nor_a_rejected_read():
    assert observed_payout(500, 500) == (None, False)
    assert observed_payout(500, 300) == (None, False)  # spent something: not a payout, not garbage


def test_without_a_possible_starting_wallet_nothing_is_a_payout():
    assert observed_payout(None, 700) == (None, False)


def test_a_funding_pass_waits_for_a_real_starting_wallet_and_counts_no_garbage_payout(monkeypatch):
    from types import SimpleNamespace

    from modules.nuzlocke import emerald_capabilities as capabilities

    reads = iter([1_997_871_846, 1_997_871_846, 220])  # two bad decodes, then the real wallet
    monkeypatch.setattr("modules.player.get_player", lambda: SimpleNamespace(money=next(reads)))
    wallet = capabilities._restock_wallet()
    assert wallet is None and capabilities._restock_wallet() is None
    assert capabilities._restock_wallet() == 220


def test_an_unaffordable_restock_gives_up_waiting_for_a_payout_that_never_comes(monkeypatch):
    """Live run 44 stood 180 s in this wait after a garbage wallet read was counted as a payout; the wait is now bounded."""

    from types import SimpleNamespace
    from unittest.mock import patch

    from modules.nuzlocke import emerald_capabilities as capabilities

    monkeypatch.setattr(capabilities, "_RESTOCK_PAYOUT_WAIT_FRAMES", 5)
    player = SimpleNamespace(money=220, map_group_and_number=(8, 6))
    with (
        patch.object(capabilities.context, "campaign_restock_deferral", None),
        patch.object(capabilities.context, "campaign_restock_phase", None, create=True),
        patch.object(capabilities.context, "campaign_restock_owner", None, create=True),
        patch.object(capabilities, "_shop_main_menu_is_active", return_value=False),
        patch.object(capabilities, "_shop_task_is_active", return_value=False),
        patch.object(capabilities, "_scripted_interruption_is_actionable", return_value=False),
        patch.object(capabilities, "_rom_script_is_active", return_value=False),
        patch.object(capabilities, "_baseline_shopping_plan", return_value=([], True, False)),
        patch.object(capabilities, "_restock_wallet", return_value=220),
        patch("modules.player.get_player_avatar", return_value=player),
        patch.object(capabilities, "_purchase_shopping_plan", return_value=iter(())),
        patch.object(
            capabilities, "_earn_money_from_safe_trainer", return_value=iter(())
        ),  # "succeeds" without moving the wallet
        patch.object(capabilities, "print_always"),
    ):
        restock = capabilities.execute_pokeball_restock("restock_recovery_items")
        frames = 0
        for frames in range(1, 60):
            try:
                next(restock)
            except StopIteration:
                break
        else:
            raise AssertionError("the restock waited for a payout forever")
        assert capabilities.context.campaign_restock_deferral == ("restock_recovery_items", (8, 6))
    assert frames < 30
