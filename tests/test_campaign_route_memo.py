"""The campaign's ROM-backed map-route measure is memoised per graph (audit 2026-12-09: the uncached search was 55% of slow-frame time)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

import modules.nuzlocke.campaign_objectives as co
from modules.world_navigation import WorldEdge, WorldMapGraph, WorldNavigationError

A, B, C, D = (4, 0), (4, 1), (4, 2), (4, 3)


def _edge(source, destination, kind="warp", cost=10):
    return WorldEdge(source, destination, kind, ((1, 1),), ((2, 2),), estimated_cost=cost)


def _transition(destination, kind="warp"):
    return SimpleNamespace(destination=(destination, (0, 0)), kind=kind)


def _graph():
    # A -> B -> C is executable; A -> D exists in the graph but the ROM catalog has no such transition.
    return WorldMapGraph((_edge(A, B), _edge(B, C), _edge(A, D, cost=1), _edge(D, C, cost=1)))


def _catalog(calls):
    table = {A: (_transition(B), _transition(C)), B: (_transition(C),), D: (_transition(C),)}

    def static(map_id):
        calls.append(map_id)
        return table.get(map_id, ())

    return static


def test_repeated_route_requests_scan_each_map_once():
    calls = []
    graph = _graph()
    with patch.object(co, "static_map_transitions", _catalog(calls)):
        first = co._rom_backed_campaign_route(graph, A, C)
        for _ in range(50):
            assert co._rom_backed_campaign_route(graph, A, C) is first
        co._rom_backed_campaign_route(graph, B, C)
    assert calls.count(A) == 1 and calls.count(B) == 1


def test_the_filter_still_rejects_an_edge_the_rom_does_not_provide():
    graph = _graph()
    with patch.object(co, "static_map_transitions", _catalog([])):
        route = co._rom_backed_campaign_route(graph, A, C)
    # the cheaper A -> D -> C is not an executable ROM transition (A has none to D), so the route goes through B
    assert route.maps == (A, B, C)


def test_an_unreachable_pair_is_remembered_and_still_raises():
    calls = []
    graph = WorldMapGraph((_edge(A, B),))
    with patch.object(co, "static_map_transitions", _catalog(calls)):
        for _ in range(3):
            with pytest.raises(WorldNavigationError):
                co._rom_backed_campaign_route(graph, A, C)
    assert calls.count(A) == 1


def test_a_different_catalog_is_not_served_a_stale_route():
    graph = _graph()
    with patch.object(co, "static_map_transitions", _catalog([])):
        assert co._rom_backed_campaign_route(graph, A, C).maps == (A, B, C)
    with patch.object(
        co,
        "static_map_transitions",
        lambda map_id: (_transition(C),) if map_id == D else ((_transition(D),) if map_id == A else ()),
    ):
        assert co._rom_backed_campaign_route(graph, A, C).maps == (A, D, C)


def test_a_new_graph_starts_with_an_empty_memo():
    calls = []
    with patch.object(co, "static_map_transitions", _catalog(calls)):
        co._rom_backed_campaign_route(_graph(), A, C)
        co._rom_backed_campaign_route(_graph(), A, C)
    assert calls.count(A) == 2
