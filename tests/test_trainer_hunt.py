from enum import Enum
from types import SimpleNamespace

from modules.modes import campaign
from modules.nuzlocke.readiness_diagnostics import CampaignReadinessPolicy
from modules.nuzlocke.trainer_hunt import select_engagement


class Avoid(Enum):
    AVOIDABLE = "avoidable"
    COSTLY = "costly"
    UNAVOIDABLE = "unavoidable"


def risk(trainer_id, avoidability, detour=0):
    return SimpleNamespace(trainer_id=trainer_id, avoidability=avoidability, detour=detour, confidence="known")


def verdict(status, reason=None):
    return SimpleNamespace(status=SimpleNamespace(value=status), reason=reason)


def analysis(*risks):
    return SimpleNamespace(trainer_risks=risks)


def pick(policy, risks, readiness):
    campaign._hunt_state["engaged"] = None
    return campaign._trainer_risk_selected_for_engagement(analysis(*risks), policy, readiness_of=readiness.get)


def test_the_old_policy_leaves_avoidable_trainers_alone():
    policy = CampaignReadinessPolicy(engage_all_trainers=False)
    assert pick(policy, [risk("a", Avoid.AVOIDABLE)], {"a": verdict("ready")}) is None


def test_engage_all_takes_an_avoidable_trainer_the_planner_rates_ready():
    policy = CampaignReadinessPolicy(engage_all_trainers=True)
    assert pick(policy, [risk("a", Avoid.AVOIDABLE)], {"a": verdict("ready")}) == "a"
    assert campaign._hunt_state["engaged"] == "a"


def test_engage_all_defers_a_trainer_that_is_not_safe_yet_and_does_not_prepare_for_it():
    policy = CampaignReadinessPolicy(engage_all_trainers=True)
    assert pick(policy, [risk("a", Avoid.AVOIDABLE)], {"a": verdict("prepare", "lead would faint")}) is None


def test_unknown_readiness_is_deferred_never_engaged():
    policy = CampaignReadinessPolicy(engage_all_trainers=True)
    assert pick(policy, [risk("a", Avoid.AVOIDABLE)], {}) is None


def test_a_deferred_trainer_does_not_hide_a_ready_one():
    policy = CampaignReadinessPolicy(engage_all_trainers=True)
    chosen = pick(
        policy,
        [risk("far", Avoid.AVOIDABLE, 40), risk("near", Avoid.AVOIDABLE, 2)],
        {"far": verdict("prepare"), "near": verdict("ready")},
    )
    assert chosen == "near"


def test_a_trainer_the_route_requires_keeps_its_own_gate_even_when_not_ready():
    policy = CampaignReadinessPolicy(engage_all_trainers=True)
    assert pick(policy, [risk("gate", Avoid.UNAVOIDABLE)], {"gate": verdict("prepare")}) == "gate"
    assert campaign._hunt_state["engaged"] is None  # required, not a hunt choice


def test_decisions_are_logged_with_their_reason():
    logged = []
    chosen = select_engagement(
        [risk("a", Avoid.AVOIDABLE), risk("b", Avoid.AVOIDABLE)],
        is_optional=lambda _risk: True,
        readiness_of={"a": verdict("prepare", "level cap"), "b": verdict("ready")}.get,
        declined=lambda trainer_id: False,
        log=logged.append,
    )
    assert chosen.trainer_id == "b"
    assert [(item.trainer_id, item.action) for item in logged] == [("a", "defer"), ("b", "engage")]
    assert "level cap" in logged[0].reason


def test_a_declined_trainer_is_deferred():
    logged = []
    chosen = select_engagement(
        [risk("a", Avoid.AVOIDABLE)],
        is_optional=lambda _risk: True,
        readiness_of=lambda trainer_id: verdict("ready"),
        declined=lambda trainer_id: True,
        log=logged.append,
    )
    assert chosen is None and logged[0].action == "defer"


def test_the_config_flag_defaults_to_engage_and_can_restore_avoid(monkeypatch):
    from modules.config.schemas_v1 import NuzlockeRules

    assert NuzlockeRules().trainer_policy == "engage"
    assert NuzlockeRules(trainer_policy="avoid").trainer_policy == "avoid"
    monkeypatch.setattr(
        campaign.context, "config", SimpleNamespace(nuzlocke_rules=NuzlockeRules(trainer_policy="avoid")), raising=False
    )
    assert campaign._engage_all_trainers() is False
    monkeypatch.setattr(campaign.context, "config", SimpleNamespace(nuzlocke_rules=NuzlockeRules()), raising=False)
    assert campaign._engage_all_trainers() is True


def test_the_capture_lead_is_re_evaluated_once_on_arrival_at_the_hunt_map():
    objective = "obtain_encounter:0:5"
    assert campaign._arrival_lead_due(objective, (0, 5), None) is True
    assert campaign._arrival_lead_due(objective, (0, 5), (objective, (0, 5))) is False  # already done for this arrival
    assert campaign._arrival_lead_due(objective, (0, 6), None) is False  # still on the way
    assert campaign._arrival_lead_due("prepare_brock", (0, 5), None) is False
    assert campaign._arrival_lead_due(objective, None, None) is False
    assert campaign._arrival_lead_due("obtain_encounter:x", (0, 5), None) is False
