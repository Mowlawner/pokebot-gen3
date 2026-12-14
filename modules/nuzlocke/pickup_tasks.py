"""Free-item pickups as campaign tasks: discovery from the derived artifact, assessment against the live state, and the log of what waits.

``modules/map_items.py`` says where the free items are and ``item_pickups`` says whether one is worth going for; this joins them to the
campaign: it reads each pickup's completion flag from the save, measures its map's detour from the progression route (the same
``measure_route_context`` encounters use), reads the wild table and party for danger and capture readiness, and returns one optional task per
pickup that is worth collecting or deferring. Pickups that are taken, hidden or unreadable produce no task.

Detour is in player steps. An item on a progression-corridor map costs nothing (it is on the way), but its tile must still be reachable on foot. Any other map is priced as the round trip
between where the player stands and the item's tile, walked on the static tile data (``WorldMapGraph.walking_cost``): an upper bound on the real
detour, since the way back usually rejoins the route sooner. The map-level route measure (an edge estimate, 10 per transition) only decides
whether a map is on the corridor and whether it can be reached at all. A tile it cannot reach on foot (behind water, in another part of the map)
makes no task.
"""

from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace

from modules.console import print_always
from modules.map_items import Pickup, load_map_items, pickup_available, unresolved_conditions
from modules.world_navigation import RouteNotReady, defer_unready_routes
from modules.nuzlocke.campaign_state import CampaignState, Fact, FactStatus
from modules.nuzlocke.item_pickups import (
    PickupAssessment,
    PickupPolicy,
    PickupSituation,
    PickupVerdict,
    SupplyPosition,
    area_is_risky,
    assess_pickup,
    capture_gap,
)

_REPORTED: list = [None]
# Free items on maps the campaign has no route to (yet): no task is made for them, and the report says how many there were.
unrouted: list = [0]


def collect_item_objective_id(pickup: Pickup) -> str:
    return f"collect_item:{pickup.pickup_id}"


def pickup_of(objective_id: str | None, pickups=None) -> Pickup | None:
    """The derived pickup an ``collect_item:`` objective id names."""

    if not isinstance(objective_id, str) or not objective_id.startswith("collect_item:"):
        return None
    wanted = objective_id.removeprefix("collect_item:")
    return next((p for p in (load_map_items() if pickups is None else pickups) if p.pickup_id == wanted), None)


def _supply(state: CampaignState) -> SupplyPosition:
    from modules.nuzlocke.campaign_objectives import (
        _observed_pokeball_count,
        _observed_recovery_quantities,
        pokeball_restock_policy,
        recovery_supply_policy,
    )

    recovery = recovery_supply_policy()
    balls = pokeball_restock_policy()
    quantities = _observed_recovery_quantities(state)
    return SupplyPosition(
        _observed_pokeball_count(state),
        balls.upper_target,
        None if quantities is None else quantities[0],
        recovery.antidote_target,
        None if quantities is None else quantities[1],
        recovery.potion_target,
    )


def collect_item_task(pickup: Pickup, reader=None):
    """The optional task for one pickup. Completion is its flag; it is available while the flag and its conditions say so."""

    from modules.nuzlocke.campaign_objectives import CampaignObjective, CampaignPredicate
    from modules.scene_battles import LiveSceneReader

    live = reader or LiveSceneReader()

    def taken(state: CampaignState) -> Fact[bool]:
        flag = None if pickup.flag is None else live.flag(pickup.flag)
        return Fact(None, FactStatus.UNKNOWN) if flag is None else Fact.known(flag)

    def available(state: CampaignState) -> Fact[bool]:
        verdict = pickup_available(pickup, live)
        return Fact(None, FactStatus.UNKNOWN) if verdict is None else Fact.known(verdict)

    return CampaignObjective(
        collect_item_objective_id(pickup),
        f"Collect {pickup.quantity} {pickup.item.removeprefix('ITEM_').replace('_', ' ').title()} on {pickup.map_name}",
        (CampaignPredicate(f"pickup_available:{pickup.pickup_id}", "the item is still there", available),),
        CampaignPredicate(f"pickup_taken:{pickup.pickup_id}", "the item is taken", taken),
        task_kind="optional",
        priority=50,
        destination=pickup.map_id,
        pickup=pickup,
    )


def _party_live():
    try:
        from modules.pokemon_party import get_party

        return tuple(get_party())
    except Exception:
        return None


def _wild_table(map_id):
    from modules.nuzlocke.wild_threat import land_encounters_for_map

    try:
        return land_encounters_for_map(map_id)
    except Exception:
        return ()


def discover_pickup_tasks(
    state: CampaignState,
    progression,
    graph,
    *,
    pickups=None,
    reader=None,
    policy: PickupPolicy | None = None,
    party=None,
    wild_table=_wild_table,
    steps_fn=None,
):
    """One assessed optional task per pickup that is still collectable (or worth deferring); each carries its assessment and route context."""

    from dataclasses import replace

    from modules.nuzlocke.campaign_objectives import _objective_is_blocked, measure_route_context
    from modules.scene_battles import LiveSceneReader

    if not state.raw_map.is_known:
        return ()
    # Like encounters, free items wait for the opening story to end (Pokédex receipt): run 33 sent a bot still inside Oak's Lab scene toward a
    # Viridian Gym hidden item, and every attempt failed for want of an overworld.
    received = state.campaign_facts.pokedex_received
    if received.status is not FactStatus.KNOWN or received.value is not True:
        return ()
    pickups = load_map_items() if pickups is None else pickups
    if not pickups:
        return ()
    from modules.nuzlocke.campaign_reachability import CampaignReachabilityStatus, assess_campaign_reachability

    live = reader or LiveSceneReader()
    policy = policy or PickupPolicy()
    supply = _supply(state)
    party = _party_live() if party is None else party
    walking_graph = graph
    if walking_graph is None:
        try:
            from modules.world_navigation import get_world_map_graph

            walking_graph = get_world_map_graph()
        except Exception:
            walking_graph = None
    here = state.coordinates.value if state.coordinates.is_known else None
    start = (state.raw_map.value, tuple(here)) if here is not None else None
    by_map: dict = defaultdict(list)
    unresolved: list[tuple[str, tuple[str, ...]]] = []
    for pickup in pickups:
        if pickup.map_id is None:
            continue
        available = pickup_available(pickup, live)
        if available is None:
            # Unknown is never "available", but it must not vanish: the audit of 2026-12-09 found 48 of 59 FireRed gifts dropped with no trace.
            unresolved.append((pickup.pickup_id, unresolved_conditions(pickup, live)))
        elif available is True and not pickup.needs_battle:
            by_map[pickup.map_id].append(pickup)
    _report_unresolved(unresolved)
    tasks = []
    unrouted[0] = 0
    if start is None:
        # While the player's tile is unreadable (a map transition, which is where the frontier gets chosen) nothing can be priced or tile-checked.
        # Run 164651 lost its Pewter Poké Ball this way: at each boundary frame its three pickups read "no known route" and the frontier moved on
        # to the gym. A pickup priced a moment ago keeps that price; its flag was read just above and its give-up block is checked here.
        for members in by_map.values():
            for pickup in members:
                kept = _PRICED.get(pickup.pickup_id)
                if kept is not None and not _objective_is_blocked(state, collect_item_objective_id(pickup)):
                    tasks.append(kept)
                elif kept is None:
                    unrouted[0] += 1
        return tuple(tasks)
    for map_id, members in sorted(by_map.items()):
        route = measure_route_context(state, SimpleNamespace(destination=map_id), progression, graph=graph)
        corridor = None if route is None else route.detour_distance
        if corridor is None:
            unrouted[0] += len(members)
            continue
        # The same gate encounters use: story access, uncleared mandatory trainers, and a route the player can actually walk from this tile
        # (run 33 priced a Viridian Gym item from Pallet Town: the walking tiles say yes, the gym's locked door says no).
        try:
            with defer_unready_routes():
                access = assess_campaign_reachability(state, map_id, graph=graph, tile_aware=True)
        except RouteNotReady:
            # The route table is still being built in the background: this map's pickups are priced on a later refresh, never guessed open or closed.
            unrouted[0] += len(members)
            _report_deferred(map_id)
            continue
        if access.status is not CampaignReachabilityStatus.REACHABLE_NOW:
            unrouted[0] += len(members)
            continue
        encounters = wild_table(map_id)
        record = state.encounter_for(map_id)
        first_open = None if not record.is_known else (record.value.status == "none" and record.value.eligible)
        gap = (
            capture_gap(encounters, party, supply.pokeballs, first_encounter_open=first_open)
            if party is not None
            else ("the party could not be read" if encounters and first_open else None)
        )
        risky = area_is_risky(party, encounters) if party is not None else None
        for pickup in members:
            # The tile has to be reachable on foot whether or not its map is on the corridor: run 34 chose a Route 2 Ether (a corridor map) that
            # sits behind a Cut tree, and 40 attempts failed. An item on a corridor map costs nothing extra (it is on the way); anywhere else it
            # costs the round trip.
            try:
                with defer_unready_routes():
                    trip = (steps_fn or (lambda *a: _round_trip_steps(walking_graph, *a)))(start, map_id, pickup)
            except RouteNotReady:
                trip = None
            if trip is None:
                unrouted[0] += 1
                continue
            steps = 0 if corridor == 0 else trip
            gate = _cutting_trainers(pickup.map_id)
            situation = PickupSituation(True, steps, risky, gap, not gate, ", ".join(gate) or None)
            assessment = assess_pickup(pickup, situation, supply, policy)
            if assessment.verdict is PickupVerdict.SKIP:
                continue
            # Pickups are added after the frontier's own availability filter, so the controller's give-up block has to be applied here:
            # run 34 re-selected a Route 2 Ether 40 times, each failure "blocking" it and nothing honouring the block.
            if _objective_is_blocked(state, collect_item_objective_id(pickup)):
                continue
            priced = replace(collect_item_task(pickup, live), pickup_assessment=assessment, route_context=route)
            _PRICED[pickup.pickup_id] = priced
            tasks.append(priced)
    return tuple(tasks)


def _cutting_trainers(map_id) -> tuple[str, ...]:
    """Uncleared trainers the route-cut evidence says cut the way on ``map_id``: a pickup there would have to fight them first."""

    try:
        from modules.context import context
        from modules.nuzlocke.resource_runtime import _cleared_trainer_ids
        from modules.nuzlocke.scripted_route_evidence import trainer_route_risks

        evidence = getattr(context, "campaign_scripted_route", None)
        if evidence is None:
            return ()
        return tuple(
            str(r.trainer_id) for r in trainer_route_risks(evidence, map_id, frozenset(_cleared_trainer_ids()))
        )
    except Exception:  # evidence is an aid: without it the pickup is priced as before
        return ()


# The last price of each pickup, kept for the frames where the player's tile cannot be read.
_PRICED: dict = {}


_DEFERRED_REPORTED: set = set()


def _report_deferred(map_id) -> None:
    """Say once per map that its pickups wait for the background route table (``CAMPAIGN_PICKUPS_DEFERRED``)."""

    if map_id in _DEFERRED_REPORTED:
        return
    _DEFERRED_REPORTED.add(map_id)
    from modules.console import diagnostic_print

    diagnostic_print(
        lambda: f"CAMPAIGN_PICKUPS_DEFERRED: map={map_id!r} reason='route table still building in the background; priced on a later refresh'",
        trace=True,
        prefix="CAMPAIGN_PICKUPS_DEFERRED",
    )


def _round_trip_steps(graph, start, map_id, pickup) -> int | None:
    """Steps there and back on foot, or ``None`` when the tile cannot be reached (or the start is unknown)."""

    if graph is None or start is None:
        return None
    try:
        out = graph.walking_cost(start, (map_id, (pickup.x, pickup.y)))
        back = graph.walking_cost((map_id, (pickup.x, pickup.y)), start)
    except Exception:
        return None
    if "pending" in (out.status, back.status):
        raise RouteNotReady("the round-trip route table is still being built")
    if (
        out.status not in {"reachable", "unknown"}
        or back.status not in {"reachable", "unknown"}
        or out.cost is None
        or back.cost is None
    ):
        return None
    return int(out.cost) + int(back.cost)


def best_pickup(tasks):
    """The collectable pickup to go for next: the highest value per step of detour, nearest first, then by id."""

    collectable = [t for t in tasks if getattr(t.pickup_assessment, "verdict", None) is PickupVerdict.COLLECT]
    if not collectable:
        return None
    return min(
        collectable,
        key=lambda t: (t.pickup_assessment.detour_steps or 0, -t.pickup_assessment.value, t.objective_id),
    )


_UNRESOLVED_REPORTED: list = [None]


def _report_unresolved(unresolved) -> None:
    """Say, once per change, which free items cannot be judged and why (``CAMPAIGN_PICKUPS_UNRESOLVED``)."""

    if not unresolved:
        _UNRESOLVED_REPORTED[0] = None
        return
    signature = tuple(unresolved)
    if signature == _UNRESOLVED_REPORTED[0]:
        return
    _UNRESOLVED_REPORTED[0] = signature
    # Items that are simply without a completion flag are by design; keep them in the count but lead with the ones a fix could recover.
    ranked = sorted(unresolved, key=lambda row: (row[1] == ("no completion flag",), row[0]))
    sample = "; ".join(f"{pickup_id}: {', '.join(reasons) or 'unreadable'}" for pickup_id, reasons in ranked[:4])
    print_always(
        lambda: f"CAMPAIGN_PICKUPS_UNRESOLVED: {len(unresolved)} free item(s) cannot be judged available"
        + (f" ({sample}{' ...' if len(ranked) > 4 else ''})" if sample else "")
    )


def report_pickups(tasks) -> None:
    """Print, once per change, what is being collected and what waits and why (a diagnostic never fails discovery)."""

    try:
        ranked = sorted(tasks, key=lambda t: (-t.pickup_assessment.value, t.objective_id))
        rows = tuple((t.objective_id, t.pickup_assessment.verdict.value, t.pickup_assessment.reason) for t in ranked)
        signature = (rows, unrouted[0])
        if signature == _REPORTED[0]:
            return
        _REPORTED[0] = signature
        if unrouted[0]:
            print_always(
                lambda: f"CAMPAIGN_PICKUPS_UNROUTED: {unrouted[0]} free item(s) are on maps with no known route from here"
            )
        for verdict in (PickupVerdict.COLLECT, PickupVerdict.DEFER):
            group = [(oid, reason) for oid, v, reason in rows if v == verdict.value]
            if group:
                print_always(
                    lambda: f"CAMPAIGN_PICKUPS_{verdict.name}: {len(group)} free item(s): "
                    + "; ".join(f"{oid}: {reason}" for oid, reason in group[:6])
                    + (" ..." if len(group) > 6 else "")
                )
    except Exception as error:
        print_always(lambda: f"CAMPAIGN_PICKUPS_FAILED: {type(error).__name__}: {error}")


__all__ = [
    "best_pickup",
    "collect_item_objective_id",
    "collect_item_task",
    "discover_pickup_tasks",
    "pickup_of",
    "report_pickups",
]
