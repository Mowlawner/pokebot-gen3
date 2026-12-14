"""Where the map-level route is walkable and where it is only a cost.

The coarse map graph (``WorldMapGraph.route`` without ``check_ports``) says Route 104 meets Petalburg City directly; the walkable road from
its north half runs through the Petalburg Woods. Anything that uses the route's MAPS to decide what is reachable must use the port-checked
route; anything that only wants a cost or an order may use the coarse one. This test fails a NEW file that calls ``.route(`` without
choosing: either pass ``check_ports=True`` or list the file below with its reason.
"""

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from modules.nuzlocke import resource_runtime as rr

# file -> why its unchecked map routes are acceptable
UNCHECKED_ROUTE_USES = {
    "modules/navigation.py": "the global search enriches the maps it loads lazily; costs/thresholds are tuned to the coarse scale",
    "modules/nuzlocke/campaign_objectives.py": "route COSTS for ordering objectives and detour thresholds (the cost scale is deliberately unchanged)",
    "modules/nuzlocke/field_lead.py": "which maps' encounters count for the lead envelope; not a reachability claim",
    "modules/nuzlocke/emerald_pokeball_catalog.py": "exterior to interior of one building",
    "modules/nuzlocke/emerald_capabilities.py": "a trace diagnostic of the route (the executed route is port-checked above it)",
    "modules/modes/campaign.py": "the map corridor used to attribute trainer ownership; adds maps only",
    "modules/nuzlocke/resource_runtime.py": "the unchecked fallback inside _walkable_route and the encounter-route helpers",
    "modules/nuzlocke/campaign_reachability.py": (
        "the plain route is deliberate for the REQUIRED path (a gap in the tile model must not close the road to the campaign goal); "
        "optional objectives already use the tile-aware port-checked route (``tile_aware``)"
    ),
    "modules/nuzlocke/gate_impact.py": "offline gate analysis of the topology: there is no start tile, so a port check has nothing to start from",
}


def unchecked_graph_route_calls(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "route"):
            continue
        receiver = ast.unparse(node.func.value).lower()
        if "graph" not in receiver:
            continue
        if any(keyword.arg == "check_ports" for keyword in node.keywords):
            continue
        yield node.lineno


def test_every_unchecked_map_route_call_is_in_a_listed_file():
    offenders = []
    for path in sorted(Path("modules").rglob("*.py")):
        key = path.as_posix()
        if key in UNCHECKED_ROUTE_USES:
            continue
        offenders.extend(f"{key}:{line}" for line in unchecked_graph_route_calls(path))
    assert (
        not offenders
    ), f"pass check_ports=True (with from_coordinate) or add the file to UNCHECKED_ROUTE_USES with a reason: {offenders}"


def test_a_listed_file_still_has_an_unchecked_call_or_leaves_the_list():
    stale = [key for key in UNCHECKED_ROUTE_USES if not list(unchecked_graph_route_calls(Path(key)))]
    assert not stale, f"these no longer make unchecked calls; remove them from UNCHECKED_ROUTE_USES: {stale}"


def test_the_recovery_catalog_uses_the_walkable_route_and_falls_back_to_the_coarse_one():
    calls = []

    class Graph:
        def route(self, source, target, **kwargs):
            calls.append(kwargs)
            if kwargs.get("check_ports"):
                raise RuntimeError("the port check cannot answer")
            return SimpleNamespace(maps=(source, target))

    route = rr._walkable_route(Graph(), ((0, 19), (21, 24)), (0, 0))
    assert route.maps == ((0, 19), (0, 0))
    assert calls[0] == {"check_ports": True, "from_coordinate": (21, 24)} and calls[1] == {}


def test_the_walkable_route_is_used_when_it_answers():
    class Graph:
        def route(self, source, target, **kwargs):
            assert kwargs == {"check_ports": True, "from_coordinate": (3, 12)}
            return SimpleNamespace(maps=((0, 19), (24, 11), (0, 19), (0, 0)))

    assert (24, 11) in rr._walkable_route(Graph(), ((0, 19), (3, 12)), (0, 0)).maps
