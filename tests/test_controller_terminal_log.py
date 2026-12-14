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


def test_a_cleared_optional_engagement_is_declined_so_selection_moves_on(monkeypatch):
    """Round 15 (FireRed, Route 3): trainer 9 was defeated in the ROM and the record, yet the engagement was mounted and ended 'cleared' 2,257 times."""

    monkeypatch.setattr(cc.context, "frame", 684534, raising=False)
    monkeypatch.setattr(cc, "print_always", lambda *a, **k: None)
    monkeypatch.setattr(cc, "_preparation_party_signature", lambda: (("Rattata", 13),))
    cc._declined_trainer_engagements.clear()
    monkeypatch.setattr(
        cc.context,
        "last_agent_loop_completion",
        (
            684534,
            "EngageTrainer(trainer_id='trainer:(3, 21):9')",
            "campaign trainer clearance recorded",
            "trainer:(3, 21):9",
        ),
        raising=False,
    )
    assert cc._decline_engagement_the_loop_found_cleared("prepare_misty", "obtain_encounter:1:1") == "trainer:(3, 21):9"
    assert cc.trainer_engagement_declined("trainer:(3, 21):9")
    cc._declined_trainer_engagements.clear()


def test_a_mandatory_objective_or_another_reason_is_never_declined(monkeypatch):
    monkeypatch.setattr(cc.context, "frame", 100, raising=False)
    monkeypatch.setattr(cc, "print_always", lambda *a, **k: None)
    cc._declined_trainer_engagements.clear()
    recorded = (
        100,
        "EngageTrainer(trainer_id='trainer:(3, 21):9')",
        "campaign trainer clearance recorded",
        "trainer:(3, 21):9",
    )
    monkeypatch.setattr(cc.context, "last_agent_loop_completion", recorded, raising=False)
    assert cc._decline_engagement_the_loop_found_cleared("defeat_misty", None) is None
    monkeypatch.setattr(
        cc.context,
        "last_agent_loop_completion",
        (100, "x", "goal position reached", "trainer:(3, 21):9"),
        raising=False,
    )
    assert cc._decline_engagement_the_loop_found_cleared("obtain_encounter:1:1") is None
    monkeypatch.setattr(cc.context, "frame", 500, raising=False)  # a stale completion
    monkeypatch.setattr(cc.context, "last_agent_loop_completion", recorded, raising=False)
    assert cc._decline_engagement_the_loop_found_cleared("obtain_encounter:1:1") is None
    assert not cc.trainer_engagement_declined("trainer:(3, 21):9")
