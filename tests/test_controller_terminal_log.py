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


def test_early_stop_names_the_goal_a_loop_just_finished(monkeypatch):
    monkeypatch.setattr(cc.context, "frame", 178113, raising=False)
    monkeypatch.setattr(
        cc.context,
        "last_agent_loop_completion",
        (178112, "EngageTrainer(trainer_id='trainer:(0, 31):13')", "campaign trainer clearance recorded"),
        raising=False,
    )
    note = cc._recent_loop_completion_note()
    assert "trainer:(0, 31):13" in note and "campaign trainer clearance recorded" in note
    monkeypatch.setattr(cc.context, "frame", 178500, raising=False)
    assert cc._recent_loop_completion_note() == ""
