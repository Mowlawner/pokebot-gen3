"""An opportunistic recovery route is not searched again from every tile of a walk (run 221001: eleven 0.6 s searches in 440 frames, 4-18 fps)."""

from types import SimpleNamespace

import pytest

from modules.modes import campaign as campaign_module
from modules.modes.campaign import CampaignProgressionMode
from modules.nuzlocke.resource_policy import RouteRecovery


class Planner:
    def __init__(self):
        self.polls = 0

    def poll(self, key, operation, **_kwargs):
        self.polls += 1
        return "complete", RouteRecovery(center_available=True, distance_to_center=40 + self.polls), None

    def discard(self, key):
        pass

    def is_pending(self, key):
        return False


class World:
    now = 1000.0
    anchor = ("g", 5, (5, 9))
    prepares = 0


@pytest.fixture
def harness(monkeypatch):
    world = World()
    monkeypatch.setattr(campaign_module.time, "monotonic", lambda: world.now)
    monkeypatch.setattr(CampaignProgressionMode, "_recovery_anchor", staticmethod(lambda: world.anchor))

    def prepare(**kwargs):
        world.prepares += 1
        return SimpleNamespace(key=("k", world.prepares), critical=kwargs.get("critical", False), location=world.anchor)

    monkeypatch.setattr(campaign_module, "prepare_route_recovery", prepare)
    monkeypatch.setattr(campaign_module, "print_recovery_request", lambda **_kwargs: None)
    monkeypatch.setattr(campaign_module, "print_recovery_destinations", lambda *_args, **_kwargs: None)
    mode = CampaignProgressionMode.__new__(CampaignProgressionMode)
    mode._background_route_planner = Planner()
    for name in (
        "_prepared_recovery_request",
        "_prepared_recovery_anchor",
        "_last_recovery_request_panel_key",
        "_last_recovery_destination_panel_key",
        "_last_recovery_calculation_panel_key",
        "_pending_route_analysis",
        "_route_analysis_anchor",
        "_recovery_reusable",
    ):
        setattr(mode, name, None)
    return mode, world


def test_walking_a_tile_on_the_same_map_reuses_the_last_answer(harness):
    mode, world = harness
    first = mode._observe_route_recovery_async()
    world.anchor = ("g", 5, (6, 9))
    world.now += 1.0
    assert mode._observe_route_recovery_async() is first
    assert world.prepares == 1 and mode._background_route_planner.polls == 1


def test_the_answer_expires_changes_with_the_map_and_never_serves_a_critical_request(harness):
    mode, world = harness
    mode._observe_route_recovery_async()
    world.now += campaign_module._RECOVERY_REUSE_SECONDS + 0.1
    world.anchor = ("g", 5, (7, 9))
    mode._observe_route_recovery_async()
    assert mode._background_route_planner.polls == 2
    world.anchor = ("g", 6, (1, 1))
    mode._observe_route_recovery_async()
    assert mode._background_route_planner.polls == 3
    world.anchor = ("g", 6, (2, 1))
    mode._observe_route_recovery_async(critical=True)
    assert mode._background_route_planner.polls == 4
