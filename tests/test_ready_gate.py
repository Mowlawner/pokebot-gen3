"""A guaranteed win must not stay unseen because the first answer for a party state was "unknown" (supervised run 112455, frames 843k-903k)."""

import pytest

from modules.nuzlocke.ready_gate import REASK_FRAMES, ReadyGate


class Check:
    """A background assessment: unknown (and unsettled) for the first ``pending_asks`` calls, then a settled answer."""

    def __init__(self, pending_asks, answer=True):
        self.asks = 0
        self.pending_asks = pending_asks
        self.answer = answer

    def __call__(self):
        self.asks += 1
        return self.answer and self.asks > self.pending_asks

    def settled(self):
        return self.asks > self.pending_asks


SIGNATURE = (True, (("Butterfree", 13, 42, True), ("Pidgey", 6, 21, True)))


@pytest.mark.unit
def test_an_unknown_first_answer_is_asked_again_without_the_party_changing():
    gate, check = ReadyGate(), Check(pending_asks=1)
    assert gate.ask(SIGNATURE, check, frame=843_886) is False
    assert gate.ask(SIGNATURE, check, frame=843_886 + REASK_FRAMES - 1) is False and check.asks == 1  # not yet
    assert gate.ask(SIGNATURE, check, frame=843_886 + REASK_FRAMES) is True and check.asks == 2


@pytest.mark.unit
def test_a_settled_no_is_kept_until_the_party_changes():
    gate, check = ReadyGate(), Check(pending_asks=0, answer=False)
    assert gate.ask(SIGNATURE, check, frame=1) is False
    assert gate.ask(SIGNATURE, check, frame=10_000) is False and check.asks == 1
    assert gate.ask((True, (("Butterfree", 14, 45, True),)), check, frame=10_001) is False and check.asks == 2


@pytest.mark.unit
def test_a_settled_yes_is_kept_and_a_failing_check_is_not_ready():
    gate, check = ReadyGate(), Check(pending_asks=0)
    assert gate.ask(SIGNATURE, check, frame=1) is True
    assert gate.ask(SIGNATURE, check, frame=5_000) is True and check.asks == 1

    def broken():
        raise RuntimeError("no assessment")

    assert ReadyGate().ask(SIGNATURE, broken, frame=1) is False


@pytest.mark.unit
def test_the_guaranteed_win_check_reports_whether_its_answer_is_settled(monkeypatch):
    from types import SimpleNamespace

    from modules.nuzlocke import resource_runtime

    status = {"value": "unknown"}
    monkeypatch.setattr(
        resource_runtime,
        "assess_live_trainer_checkpoint",
        lambda *a, **k: SimpleNamespace(status=SimpleNamespace(value=status["value"])),
    )
    monkeypatch.setattr(resource_runtime, "get_party", lambda: [])
    monkeypatch.setattr("modules.trainer_readiness.guaranteed_win", lambda readiness, checkpoint: (False, "x"))
    check = resource_runtime.trainer_checkpoint_guaranteed_check(SimpleNamespace(checkpoint_id="rom:BPRE1:414"))
    assert check() is False and check.settled() is False  # "unknown": ask again later
    status["value"] = "prepare"
    check()
    assert check.settled() is True  # a proven "not ready" is final for this party state
