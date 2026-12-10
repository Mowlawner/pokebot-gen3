"""Gates must be judged on the road the player can walk (owner, 2026-11-23).

Live run 50: the bot reasoned that Route 114 was one map east of Route 115, and walked into Rustboro's side of Route 115, a pocket walled off by ledges
and sea. The plain shortest map route ignores the tiles; for optional objectives the assessment now asks for the port-checked route from the player's
tile, applies the gates of THAT route, and calls a destination with no walkable route unreachable.
"""

from types import SimpleNamespace

from modules.nuzlocke.campaign_access import CampaignAccessRequirement
from modules.nuzlocke.campaign_reachability import CampaignReachabilityStatus, assess_campaign_reachability
from modules.nuzlocke.campaign_state import Fact
from modules.world_navigation import WorldNavigationError, WorldRoute

START, SHORT, LONG, GOAL = (0, 1), (0, 2), (0, 3), (0, 9)


class Graph:
    """Plain route START-SHORT-GOAL; the walkable one goes START-LONG-GOAL. ``walkable`` selects what the port check returns."""

    def __init__(self, walkable="long", provider=True):
        self.reachability = object() if provider else None
        self.walkable = walkable
        self.calls = []

    def route(self, source, target, **kwargs):
        self.calls.append(kwargs)
        if kwargs.get("check_ports"):
            if self.walkable == "long":
                return WorldRoute((source, LONG, target), ())
            if self.walkable == "surf_only" and "surf" in kwargs.get("capabilities", frozenset()):
                return WorldRoute((source, LONG, target), ())
            raise WorldNavigationError("no walkable route")
        return WorldRoute((source, SHORT, target), ())

    def route_gates(self, route):
        return ()


def state(coordinates=(4, 4), known=True):
    unavailable = Fact.unavailable()
    return SimpleNamespace(
        raw_map=Fact.known(START),
        coordinates=Fact.known(coordinates) if known else unavailable,
        campaign_facts=SimpleNamespace(capability=lambda name: unavailable),
        has_badge=lambda name: Fact.known(False),
    )


GATE_ON_LONG = CampaignAccessRequirement("long:badge", LONG, required_badges=("Stone",))
GATE_ON_SHORT = CampaignAccessRequirement("short:badge", SHORT, required_badges=("Stone",))


def assess(graph, **kwargs):
    return assess_campaign_reachability(
        state(**kwargs.pop("state_kwargs", {})),
        GOAL,
        graph=graph,
        checkpoints=(),
        access_requirements=(GATE_ON_LONG, GATE_ON_SHORT),
        defeated_trainer_ids=frozenset(),
        **kwargs,
    )


def test_the_plain_route_is_still_the_default_so_the_required_path_is_unchanged():
    result = assess(Graph())
    assert result.route.maps == (START, SHORT, GOAL)
    assert result.access_requirement_ids == ("short:badge",)


def test_a_tile_aware_assessment_applies_the_gates_of_the_route_the_player_can_walk():
    graph = Graph("long")
    result = assess(graph, tile_aware=True)
    assert result.route.maps == (START, LONG, GOAL)
    assert result.access_requirement_ids == ("long:badge",)  # not the short road's gate
    assert result.status is CampaignReachabilityStatus.REACHABLE_AFTER_PREPARATION and not result.executable_now
    walked = next(call for call in graph.calls if call.get("check_ports"))
    assert walked["from_coordinate"] == (4, 4)


def test_no_walkable_route_is_unreachable_and_names_surf_when_surf_would_open_it():
    gated = assess(Graph("surf_only"), tile_aware=True)
    assert gated.status is CampaignReachabilityStatus.UNREACHABLE
    assert "without surf" in gated.blockers[0]
    dead = assess(Graph("none"), tile_aware=True)
    assert dead.status is CampaignReachabilityStatus.UNREACHABLE and "on foot" in dead.blockers[0]


def test_without_a_tile_provider_or_a_position_it_keeps_the_plain_route():
    for graph, kwargs in ((Graph(provider=False), {}), (Graph(), {"state_kwargs": {"known": False}})):
        result = assess(graph, tile_aware=True, **kwargs)
        assert result.route.maps == (START, SHORT, GOAL)
        assert not any(call.get("check_ports") for call in graph.calls)
