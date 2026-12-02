"""An encounter objective promotes a geometry-derived gate trainer only when its blocked live stage also lists that trainer in its route cut."""

from types import SimpleNamespace

import pytest

import modules.modes.campaign as campaign
from modules.context import context
from modules.goals import NavigationGoal, SemanticTarget

CALVIN = "trainer:(0, 17):2"
RICK = "trainer:(0, 17):3"


def _gate(trainer_id):
    return SimpleNamespace(trainer_affordance_id=trainer_id, checkpoint_id=f"gate:{trainer_id}", map_id=(0, 17))


@pytest.fixture
def stage(monkeypatch):
    overworld = SimpleNamespace(map_id=(0, 17), objects=(), triggers=())
    goal = NavigationGoal(SemanticTarget.map((0, 19)))
    monkeypatch.setattr(campaign, "_mandatory_checkpoints_on_maps", lambda maps: (_gate(RICK), _gate(CALVIN)))
    monkeypatch.setattr(campaign, "_checkpoint_is_cleared", lambda facts, checkpoint: False)
    monkeypatch.setattr(campaign, "_runtime_campaign_facts_or_none", lambda: None)

    def evidence(**fields):
        base = dict(blocked=True, current_map=(0, 17), mandatory_hazard_ids=(CALVIN,))
        base.update(fields)
        monkeypatch.setattr(context, "campaign_encounter_stage", SimpleNamespace(**base), raising=False)

    return overworld, goal, evidence


def test_a_blocked_stage_that_lists_the_gate_promotes_it(stage):
    overworld, goal, evidence = stage
    evidence()
    assert campaign._stage_proven_gate_trainer(overworld, goal, None) == CALVIN


def test_only_a_trainer_in_both_signals_is_promoted(stage):
    """Rick is a derived gate here too, but the stage did not list him: the stage's own list is not a minimal cut, so it never promotes alone."""

    overworld, goal, evidence = stage
    evidence(mandatory_hazard_ids=(RICK,))
    assert campaign._stage_proven_gate_trainer(overworld, goal, None) == RICK
    evidence(mandatory_hazard_ids=("trainer:(0, 17):9",))
    assert campaign._stage_proven_gate_trainer(overworld, goal, None) is None


@pytest.mark.parametrize(
    "fields",
    [
        {"blocked": False},  # a safe route was found: the encounter route owns the movement
        {"current_map": (0, 16)},  # evidence from another map is stale for this position
        {"mandatory_hazard_ids": ()},  # nothing proven
    ],
)
def test_no_promotion_without_a_blocked_stage_on_this_map(stage, fields):
    overworld, goal, evidence = stage
    evidence(**fields)
    assert campaign._stage_proven_gate_trainer(overworld, goal, None) is None


def test_no_stage_evidence_means_no_promotion(stage, monkeypatch):
    overworld, goal, _ = stage
    monkeypatch.setattr(context, "campaign_encounter_stage", None, raising=False)
    assert campaign._stage_proven_gate_trainer(overworld, goal, None) is None
