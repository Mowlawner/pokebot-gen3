"""A trainer whose sight line the route must cross is as unavoidable as the target (supervised run 154658: JOEY on the way to CLARK)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.battle_readiness import BattleReadiness, BattleReadinessStatus
from modules.goals import GoalConstraints, NavigationGoal, SemanticTarget, TrainerMode
from modules.modes.campaign import _gate_on_route_bystanders, _known_trainers_on_route
from modules.navigation import NavigationAction, NavigationActionType, NavigationPlan
from modules.overworld import TriggerObservation

MAP = (0, 31)
FAR = "trainer:(0, 31):13"  # the target, at the end of the road
NEAR = "trainer:(0, 31):3"  # met first on the way


def trigger(trainer_id, hazard):
    return TriggerObservation(
        trigger_id=f"static_object:{trainer_id}",
        locations=frozenset({(MAP, (99, 99))}),
        affordance_id=trainer_id,
        hazard_locations=frozenset({(MAP, hazard)}),
        hazard_kind="trainer",
    )


def route(*steps):
    actions = tuple(
        NavigationAction(NavigationActionType.MOVE, direction=object(), source=(MAP, a), destination=(MAP, b))
        for a, b in zip(steps, steps[1:])
    )
    return NavigationPlan(actions=actions, destination=(MAP, steps[-1]), forced_trainer_exposure=False)


def scene():
    # The trigger list is in the opposite order from the route, so only route order can put NEAR first.
    overworld = SimpleNamespace(map_id=MAP, objects=(), triggers=(trigger(FAR, (8, 1)), trigger(NEAR, (3, 1))))
    analysis = SimpleNamespace(normal_route=route((0, 1), (1, 1), (2, 1), (3, 1), (4, 1), (8, 1)))
    goal = NavigationGoal(SemanticTarget.map(MAP), constraints=GoalConstraints(trainer_mode=TrainerMode.IGNORE))
    return overworld, goal, analysis


def patched():
    return (
        patch("modules.modes.campaign._trainer_script_for_id", return_value=None),
        patch(
            "modules.modes.campaign.trainer_checkpoint_for_source",
            side_effect=lambda trainer_id, **_: SimpleNamespace(
                checkpoint_id=trainer_id, party=(object(),), trainer_affordance_id=trainer_id
            ),
        ),
    )


def test_exposed_trainers_come_back_in_the_order_the_route_reaches_them():
    overworld, goal, analysis = scene()
    first, second = patched()
    with first, second:
        assert _known_trainers_on_route(overworld, goal, analysis) == (NEAR, FAR)


def readiness(status):
    return BattleReadiness("x", status, reason=status.value)


def gate(statuses):
    overworld, goal, analysis = scene()
    selected = SimpleNamespace(checkpoint_id=FAR)
    first, second = patched()

    def assess(checkpoint, *args, **kwargs):
        return readiness(statuses[checkpoint.checkpoint_id])

    with first, second, patch("modules.modes.campaign.assess_live_trainer_checkpoint", side_effect=assess), patch(
        "modules.modes.campaign.get_party", return_value=[]
    ), patch("modules.modes.campaign.projected_trainer_experience", return_value=0), patch(
        "modules.modes.campaign._pc_trainer_readiness_candidates", return_value=()
    ), patch(
        "modules.modes.campaign._remember_campaign_trainer_fact"
    ):
        return _gate_on_route_bystanders(
            overworld, goal, analysis, FAR, selected, readiness(BattleReadinessStatus.READY)
        )


def test_a_bystander_that_is_not_ready_gates_the_route_and_is_named():
    checkpoint, result = gate({NEAR: BattleReadinessStatus.PREPARE})
    assert checkpoint.checkpoint_id == NEAR
    assert result.status is BattleReadinessStatus.PREPARE


def test_ready_bystanders_leave_the_selected_trainers_readiness_alone():
    checkpoint, result = gate({NEAR: BattleReadinessStatus.READY})
    assert checkpoint.checkpoint_id == FAR
    assert result.status is BattleReadinessStatus.READY
