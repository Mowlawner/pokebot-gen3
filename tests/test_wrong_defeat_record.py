"""Validation round 13c (Emerald, Route 116): the campaign recorded trainer 28 defeated, the ROM never did, and every loop mounted to engage him
ended on its first evaluation ("campaign trainer clearance recorded"), so the controller failed and a fresh mode did the same every 4 frames.

The state is the capture the stall watcher took in that loop (Clark 13 and Johnson 27 defeated, Devan 28 not). The record itself was not captured
(the companion cut it off), so the test puts it back: the replay with it in place reproduced the live pattern. Emulator tier.
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.emulator

STATE = Path(__file__).parent / "states" / "emerald" / "at_route116_trainer_28_wrongly_recorded_defeated.ss1"
TRAINER = "trainer:(0, 31):28"


@pytest.fixture()
def capture():
    try:
        from tests.utility import _load_test_state

        _load_test_state(STATE)
        from modules.context import context
        from modules.overworld import perceive_overworld

        observation = perceive_overworld()
    except Exception as error:  # no ROM on this machine
        pytest.skip(f"emulator state unavailable: {error}")
    from modules import agent_control

    agent_control._defeat_contradictions.clear()
    context.campaign_defeated_trainer_ids = {("trainer_affordance_id", TRAINER), ("rom_trainer_id", 99)}
    yield observation
    agent_control._defeat_contradictions.clear()
    context.campaign_defeated_trainer_ids = set()


def _evaluate():
    from modules.agent_control import evaluate_goal, observe_agent
    from modules.goals import EngageTrainer, NavigationGoal

    return evaluate_goal(observe_agent(goal=NavigationGoal(target=EngageTrainer(trainer_id=TRAINER))))


def test_the_rom_shows_the_trainer_undefeated(capture):
    triggers = [t for t in capture.triggers if t.affordance_id == TRAINER]
    assert triggers and all(t.trainer_defeated is False for t in triggers)


def test_a_defeat_the_rom_contradicts_is_dropped_and_the_trainer_is_engaged(capture):
    from modules import agent_control
    from modules.context import context
    from modules.agent_control import GoalStatus

    for _ in range(agent_control._DEFEAT_CONTRADICTION_FRAMES - 1):
        assert _evaluate().status is GoalStatus.COMPLETE  # a few frames of disagreement are not yet a contradiction
    assert _evaluate().status is not GoalStatus.COMPLETE
    assert ("trainer_affordance_id", TRAINER) not in context.campaign_defeated_trainer_ids
    assert ("rom_trainer_id", 99) in context.campaign_defeated_trainer_ids  # only this trainer's record goes
    assert _evaluate().status is not GoalStatus.COMPLETE  # and it stays dropped


def test_a_defeat_the_rom_agrees_with_still_completes(capture):
    from modules.context import context
    from modules.agent_control import GoalStatus

    other = "trainer:(0, 31):27"  # Johnson: the ROM has him defeated
    context.campaign_defeated_trainer_ids = {("trainer_affordance_id", other)}
    from modules.agent_control import evaluate_goal, observe_agent
    from modules.goals import EngageTrainer, NavigationGoal

    for _ in range(200):
        status = evaluate_goal(observe_agent(goal=NavigationGoal(target=EngageTrainer(trainer_id=other)))).status
        assert status is GoalStatus.COMPLETE
