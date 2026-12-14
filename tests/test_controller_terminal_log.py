"""A controller that ends in a terminal status says so in the normal log (Emerald round 13a: a fresh mode every 4 frames and no reason anywhere)."""

from modules.nuzlocke import campaign_controller as cc
from modules.nuzlocke.campaign_controller import CampaignController, CampaignControllerStatus
from modules.nuzlocke.campaign_execution import CampaignExecutionResult, CampaignExecutionStatus


def test_terminal_prints_status_and_reason(monkeypatch):
    lines = []
    monkeypatch.setattr(
        cc, "print_always", lambda message, *a, **k: lines.append(message() if callable(message) else message)
    )
    controller = CampaignController.__new__(CampaignController)
    controller.__dict__["_tactical_loop_value"] = None
    controller._tactical_loop_objective_id = None
    controller._execution_phase = "CAMPAIGN"
    controller._recovery_status = None
    result = CampaignExecutionResult(
        None, CampaignExecutionStatus.FAILED, "tactical execution stopped before objective completion", None
    )
    controller._terminal(result, CampaignControllerStatus.FAILED)
    assert any("CAMPAIGN_CONTROLLER_TERMINAL" in line and "tactical execution stopped" in line for line in lines)
