"""Mandatory trainers are discovered from the ROM's geometry, not listed (owner's design rule).

A trainer is a gate when forbidding only its sight line makes a map's exit unreachable from where the route enters it. The ROM tests
need the ROM and static map build (emulator tier); the reachability integration is checked with a stand-in provider.
"""

from types import SimpleNamespace

import pytest

from modules.nuzlocke.campaign_reachability import CampaignReachabilityStatus, assess_campaign_reachability
from modules.world_navigation import WorldEdge, WorldMapGraph

A, B, C = (1, 1), (2, 2), (3, 3)


class GateProvider:
    """Reports ``gates`` for the intermediate map B; says nothing about walking (every exit open)."""

    def __init__(self, gates):
        self.gates = gates

    def exit_reachable(self, map_id, arrivals, edge, capabilities=frozenset()):
        return True

    def arrival_reaches(self, map_id, arrivals, coordinate, capabilities=frozenset()):
        return True

    def exit_distance(self, *args, **kwargs):
        return 1

    def arrival_distance(self, *args, **kwargs):
        return 1

    def gate_trainers(self, map_id, arrivals, edge, capabilities=frozenset()):
        return self.gates if map_id == B else ()


def graph(gates):
    return WorldMapGraph(
        (
            WorldEdge(A, B, "warp", ((1, 1),), ((0, 0),)),
            WorldEdge(B, C, "warp", ((5, 5),), ((0, 0),)),
        ),
        reachability=GateProvider(gates),
    )


def state():
    from tests.test_nuzlocke_campaign_objectives import CampaignObjectiveTests

    fixture = CampaignObjectiveTests()
    return replace_map(fixture.state(), A)


def replace_map(campaign_state, map_id):
    from dataclasses import replace

    from modules.nuzlocke.campaign_state import Fact

    return replace(campaign_state, raw_map=Fact.known(map_id))


def test_a_route_through_a_derived_gate_needs_preparation_until_the_trainer_is_defeated():
    g = graph(("trainer:B:1",))
    blocked = assess_campaign_reachability(
        state(), C, graph=g, checkpoints=(), access_requirements=(), defeated_trainer_ids=frozenset()
    )
    assert blocked.status is CampaignReachabilityStatus.REACHABLE_AFTER_PREPARATION
    assert blocked.checkpoint_ids == ("gate:trainer:B:1",)
    cleared = assess_campaign_reachability(
        state(), C, graph=g, checkpoints=(), access_requirements=(), defeated_trainer_ids=frozenset({"trainer:B:1"})
    )
    assert cleared.status is CampaignReachabilityStatus.REACHABLE_NOW


def test_a_joint_gate_marker_is_stripped_and_still_blocks():
    result = assess_campaign_reachability(
        state(),
        C,
        graph=graph(("~trainer:B:2",)),
        checkpoints=(),
        access_requirements=(),
        defeated_trainer_ids=frozenset(),
    )
    assert (
        result.status is CampaignReachabilityStatus.REACHABLE_AFTER_PREPARATION and "trainer:B:2" in result.blockers[0]
    )


def test_no_gate_means_the_route_is_open():
    result = assess_campaign_reachability(
        state(), C, graph=graph(()), checkpoints=(), access_requirements=(), defeated_trainer_ids=frozenset()
    )
    assert result.status is CampaignReachabilityStatus.REACHABLE_NOW


def test_the_destination_and_current_maps_are_never_crossed():
    """Only intermediate maps gate: the player stands on the first and arrives at the last."""

    g = WorldMapGraph((WorldEdge(A, B, "warp", ((1, 1),), ((0, 0),)),), reachability=GateProvider(("trainer:B:1",)))
    assert (
        assess_campaign_reachability(state(), B, graph=g, checkpoints=(), access_requirements=()).status
        is CampaignReachabilityStatus.REACHABLE_NOW
    )


# --- the ROM (emulator tier) -------------------------------------------------------------------------------------------------------

ROUTE_102, ROUTE_104 = (0, 17), (0, 19)
OLDALE, PETALBURG, WOODS, RUSTBORO = (0, 10), (0, 0), (24, 11), (0, 3)


@pytest.fixture(scope="module")
def graph_rom():
    try:
        from tools.profile_map_build import boot

        boot("diag_prep1_20261105")
    except Exception as error:
        pytest.skip(f"emulator boot unavailable: {error}")
    from modules.world_navigation import get_world_map_graph

    return get_world_map_graph()


def _gates(graph, source, target):
    return {
        (map_id, trainer_id) for map_id, trainer_id in graph.route_gates(graph.route(source, target, check_ports=True))
    }


@pytest.mark.emulator
def test_calvin_is_the_only_gate_between_oldale_and_petalburg(graph_rom):
    """No trainer list: Rick, Tiana and Allen can be walked around; Calvin cannot (every way on crosses his sight line)."""

    assert _gates(graph_rom, OLDALE, PETALBURG) == {(ROUTE_102, "trainer:(0, 17):2")}


@pytest.mark.emulator
def test_gina_mia_and_winston_gate_route_104_north_of_the_woods(graph_rom):
    """Gina and Mia stand on a two-tile land strip and watch the other row; Winston sees all four ways down a five-tile corridor."""

    gates = {trainer for map_id, trainer in _gates(graph_rom, WOODS, RUSTBORO) if map_id == ROUTE_104}
    assert {"trainer:(0, 19):23", "trainer:(0, 19):24", "trainer:(0, 19):25"} <= gates
    assert "trainer:(0, 19):3" not in gates, "Haley's single row can be walked around"


@pytest.mark.emulator
def test_a_route_with_no_trainer_between_is_open(graph_rom):
    assert _gates(graph_rom, PETALBURG, WOODS) == set()


@pytest.mark.emulator
def test_the_campaign_gates_everything_beyond_calvin_until_he_is_defeated(graph_rom):
    state_at_oldale = replace_map(state(), OLDALE)
    beyond = assess_campaign_reachability(
        state_at_oldale,
        PETALBURG,
        graph=graph_rom,
        checkpoints=(),
        access_requirements=(),
        defeated_trainer_ids=frozenset(),
    )
    assert beyond.status is CampaignReachabilityStatus.REACHABLE_AFTER_PREPARATION
    assert any("trainer:(0, 17):2" in blocker for blocker in beyond.blockers)
    after = assess_campaign_reachability(
        state_at_oldale,
        PETALBURG,
        graph=graph_rom,
        checkpoints=(),
        access_requirements=(),
        defeated_trainer_ids=frozenset({"trainer:(0, 17):2"}),
    )
    assert not any("trainer:(0, 17):2" in blocker for blocker in after.blockers)


@pytest.mark.emulator
def test_route_analysis_promotes_calvin_and_no_other_route_102_trainer(graph_rom):
    """The generic promotion path, with no checkpoint registered: from Route 102's east edge only Calvin is unavoidable."""

    from dataclasses import replace

    from modules.goals import EncounterMode, GoalConstraints, NavigationGoal, SemanticTarget, TrainerMode
    from modules.map import get_map_metadata
    from modules.map_path import Direction
    from modules.navigation import NavigationWorld, RouteCostAnalyzer
    from modules.nuzlocke.readiness_diagnostics import CampaignReadinessPolicy
    from modules.overworld import (
        OverworldObservation,
        _static_map_observations,
        prewarm_static_map_observation,
        static_trainer_blocked_coordinates,
    )
    from tests.test_woods_exit_selection import _with_trainer_triggers

    prewarm_static_map_observation(ROUTE_102)
    static = _static_map_observations[ROUTE_102]
    start = (48, 10)
    observation = _with_trainer_triggers(
        OverworldObservation(
            map_id=ROUTE_102,
            player_coordinates=start,
            facing=Direction.West,
            controllable=True,
            tiles=static.tiles,
            warps=static.warps,
            objects=(),
            triggers=static.triggers,
            transitions=static.transitions,
            player_elevation=3,
            player_current_elevation=3,
        )
    )
    observation = replace(
        observation,
        dynamic_blocked_coordinates=static_trainer_blocked_coordinates(ROUTE_102, get_map_metadata(ROUTE_102)),
    )
    goal = NavigationGoal(
        SemanticTarget.map(PETALBURG),
        constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID),
        encounter_mode=EncounterMode.AVOID,
    )
    analysis = RouteCostAnalyzer(NavigationWorld.from_overworld(observation), graph=graph_rom).analyze(
        (ROUTE_102, start), goal
    )
    policy = CampaignReadinessPolicy()
    promoted = {risk.trainer_id for risk in analysis.trainer_risks if policy.trainer_risk_requires_engagement(risk)}
    assert promoted == {"trainer:(0, 17):2"}


@pytest.mark.emulator
def test_a_promoted_gate_trainer_on_another_map_resolves_its_roster_from_its_id_alone(graph_rom):
    """Live run 32: a promoted gate on a map the player was not on had no script symbol, so its roster never resolved and the campaign idled."""

    from modules.trainer_checkpoints import trainer_checkpoint_for_route_risk

    for trainer_id, expected in (
        ("trainer:(0, 19):25", {"Zigzagoon"}),  # Winston, Route 104
        ("trainer:(0, 19):23", {"Seedot", "Lotad"}),  # Gina and Mia, a double battle
        ("trainer:(0, 17):2", {"Poochyena"}),  # Calvin, Route 102
    ):
        checkpoint = trainer_checkpoint_for_route_risk(trainer_id)
        assert checkpoint is not None, trainer_id
        assert expected <= {member.species for member in checkpoint.party}, trainer_id


@pytest.mark.emulator
def test_a_route_is_judged_for_gates_once_not_on_every_campaign_evaluation(graph_rom, monkeypatch):
    """Run 32 stalled the frame thread for 2-5 s, 66 times, recomputing the same gates on every evaluation."""

    provider = graph_rom.reachability
    route = graph_rom.route((0, 9), (0, 3), check_ports=True)
    graph_rom.route_gates(route)  # warm
    calls = []
    real = provider._derive_gate_trainers
    monkeypatch.setattr(
        provider, "_derive_gate_trainers", lambda *args, **kwargs: calls.append(args) or real(*args, **kwargs)
    )
    for _ in range(5):
        graph_rom.route_gates(route)
    assert calls == []


@pytest.mark.emulator
def test_a_cold_derivation_for_the_longest_route_is_cheap(graph_rom):
    import time

    from modules.map_connectivity import StaticPortReachability
    from modules.world_navigation import WorldMapGraph

    fresh = WorldMapGraph(graph_rom.edges, reachability=StaticPortReachability())
    route = fresh.route((0, 9), (0, 3), check_ports=True)
    started = time.perf_counter()
    fresh.route_gates(route)
    assert time.perf_counter() - started < 1.0


def test_readiness_for_a_promoted_trainer_resolves_it_the_way_route_risks_do():
    """Structural (the readiness input is built deep inside the campaign mode): a promoted ``EngageTrainer`` goal may name a trainer on a map
    the player is not on, so it must use the resolver that falls back to the ROM's static template (live run 32)."""

    import inspect

    from modules.modes import campaign

    source = inspect.getsource(campaign)
    marker = "if isinstance(trainer_target, EngageTrainer):"
    block = source[source.index(marker) :][:900]
    assert "trainer_checkpoint_for_route_risk(" in block and "trainer_checkpoint_for_source(" not in block
