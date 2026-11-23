"""Live run 52 sat in the Petalburg Mart for five minutes: funding asked for a heal, the controller held the Mart for a purchase that was not happening.

The funding code (``_await_healing_before_funding``) requests a Center and waits 240 frames; the controller converted every opportunistic recovery in a Mart into
"complete the Mart transaction first". The wait expired, the capability failed, the restock remounted, and it asked again (68 times).
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import campaign_controller as cc


def execution(objective_id="restock_recovery_items", capability=object()):
    return SimpleNamespace(objective=SimpleNamespace(objective_id=objective_id), capability=capability)


MART = SimpleNamespace(current_map=(11, 5))  # any map the catalog calls a Poké Mart interior (patched below)


@pytest.fixture
def in_a_mart():
    with patch.object(cc, "_is_restock_interior_map", lambda map_id: map_id == (11, 5)):
        yield


def owns(phase, **kwargs):
    with patch.object(cc, "context", SimpleNamespace(campaign_restock_phase=phase)):
        return cc._restock_owns_mart_transaction(execution(**kwargs), kwargs.get("readiness", MART))


def test_a_restock_in_a_mart_owns_the_transaction_while_it_buys(in_a_mart):
    for phase in (None, "traveling", "shop_interaction", "purchase_complete", "mart_exit_complete"):
        assert owns(phase) is True, phase


def test_earning_money_in_a_mart_does_not_own_it_so_the_heal_it_asked_for_can_run(in_a_mart):
    assert owns("earning_money") is False


def test_nothing_changes_for_another_objective_a_missing_capability_or_a_map_that_is_not_a_mart(in_a_mart):
    with patch.object(cc, "context", SimpleNamespace(campaign_restock_phase=None)):
        assert cc._restock_owns_mart_transaction(execution("prepare_roxanne"), MART) is False
        assert cc._restock_owns_mart_transaction(execution(capability=None), MART) is False
        assert cc._restock_owns_mart_transaction(execution(), SimpleNamespace(current_map=(0, 31))) is False
