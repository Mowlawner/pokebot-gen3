"""Round 25 (FireRed, Mt. Moon B2F -> Cerulean): the route-cut probe was cancelled by the controller's remount, the failed search stayed cached,
and nothing asked again, so the blocking trainers were never promoted and the run ended in a planning dead end."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules import agent_control
from modules.goals import GoalConstraints, NavigationGoal, SemanticTarget, TrainerMode
from modules.nuzlocke import scripted_route_evidence as sre

MAP = (1, 3)


@pytest.fixture(autouse=True)
def clean():
    agent_control._route_probe_last.clear()
    saved = getattr(agent_control.context, "campaign_scripted_route", None)
    yield
    agent_control._route_probe_last.clear()
    agent_control.context.campaign_scripted_route = saved


def _goal():
    return NavigationGoal(
        SemanticTarget.interaction((7, 5), "CeruleanCity_Gym_EventScript_Misty"),
        constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID),
    )


def test_a_cancelled_probe_is_asked_again_on_a_thread_nothing_cancels():
    answers = [
        sre.ProbeInconclusive("NavigationSearchCancelled"),
        (("trainer:(1, 3):5",), ("trainer:(1, 3):5",), False),
    ]
    seen_cancel_checks = []

    def fake_find(world, start, goal, plan, **kwargs):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    with (
        patch.object(sre, "find_forced_trainers", fake_find),
        patch.object(agent_control, "print_always", lambda m: None),
        patch.object(agent_control.context, "campaign_scripted_route", None, create=True),
    ):
        agent_control._publish_scripted_route_evidence(SimpleNamespace(), (MAP, (31, 11)), _goal(), lambda: True)
        assert agent_control._reprobe_thread is not None
        agent_control._reprobe_thread.join(timeout=10)
        evidence = agent_control.context.campaign_scripted_route
    assert evidence is not None and evidence.forced_trainer_ids == ("trainer:(1, 3):5",)
    assert evidence.map_id == MAP and evidence.travel is True
    assert not agent_control.route_probe_in_flight()
