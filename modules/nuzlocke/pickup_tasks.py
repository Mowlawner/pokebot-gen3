"""Free-item pickups as campaign tasks: discovery from the derived artifact, assessment against the live state, and the log of what waits.

``modules/map_items.py`` says where the free items are and ``item_pickups`` says whether one is worth going for; this joins them to the
campaign: it reads each pickup's completion flag from the save, measures its map's detour from the progression route (the same
``measure_route_context`` encounters use), reads the wild table and party for danger and capture readiness, and returns one optional task per
pickup that is worth collecting or deferring. Pickups that are taken, hidden or unreadable produce no task.

Within a map the walk to the tile is not measured (the detour is map-level, like an encounter's), so an item far across a big map on the
corridor still counts as on the route.
"""

from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace

from modules.console import print_always
from modules.map_items import Pickup, load_map_items, pickup_available
from modules.nuzlocke.campaign_state import CampaignState, Fact, FactStatus
from modules.nuzlocke.item_pickups import (
    PickupAssessment, PickupPolicy, PickupSituation, PickupVerdict, SupplyPosition, area_is_risky, assess_pickup, capture_gap,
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
    from modules.nuzlocke.campaign_objectives import _observed_pokeball_count, _observed_recovery_quantities, pokeball_restock_policy, recovery_supply_policy

    recovery = recovery_supply_policy()
    balls = pokeball_restock_policy()
    quantities = _observed_recovery_quantities(state)
    return SupplyPosition(
        _observed_pokeball_count(state), balls.upper_target,
        None if quantities is None else quantities[0], recovery.antidote_target,
        None if quantities is None else quantities[1], recovery.potion_target,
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
):
    """One assessed optional task per pickup that is still collectable (or worth deferring); each carries its assessment and route context."""

    from dataclasses import replace

    from modules.nuzlocke.campaign_objectives import measure_route_context
    from modules.scene_battles import LiveSceneReader

    if not state.raw_map.is_known:
        return ()
    pickups = load_map_items() if pickups is None else pickups
    if not pickups:
        return ()
    live = reader or LiveSceneReader()
    policy = policy or PickupPolicy()
    supply = _supply(state)
    party = _party_live() if party is None else party
    by_map: dict = defaultdict(list)
    for pickup in pickups:
        if pickup.map_id is not None and pickup_available(pickup, live) is True and not pickup.needs_battle:
            by_map[pickup.map_id].append(pickup)
    tasks = []
    unrouted[0] = 0
    for map_id, members in sorted(by_map.items()):
        route = measure_route_context(state, SimpleNamespace(destination=map_id), progression, graph=graph)
        steps = None if route is None else route.detour_distance
        if steps is None:
            unrouted[0] += len(members)
            continue
        encounters = wild_table(map_id)
        record = state.encounter_for(map_id)
        first_open = None if not record.is_known else (record.value.status == "none" and record.value.eligible)
        gap = capture_gap(encounters, party, supply.pokeballs, first_encounter_open=first_open) if party is not None else (
            "the party could not be read" if encounters and first_open else None
        )
        risky = area_is_risky(party, encounters) if party is not None else None
        situation = PickupSituation(True, steps, risky, gap)
        for pickup in members:
            assessment = assess_pickup(pickup, situation, supply, policy)
            if assessment.verdict is PickupVerdict.SKIP:
                continue
            tasks.append(replace(collect_item_task(pickup, live), pickup_assessment=assessment, route_context=route))
    return tuple(tasks)


def best_pickup(tasks):
    """The collectable pickup to go for next: the highest value per step of detour, nearest first, then by id."""

    collectable = [t for t in tasks if getattr(t.pickup_assessment, "verdict", None) is PickupVerdict.COLLECT]
    if not collectable:
        return None
    return min(
        collectable,
        key=lambda t: (t.pickup_assessment.detour_steps or 0, -t.pickup_assessment.value, t.objective_id),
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
            print_always(lambda: f"CAMPAIGN_PICKUPS_UNROUTED: {unrouted[0]} free item(s) are on maps with no known route from here")
        for verdict in (PickupVerdict.COLLECT, PickupVerdict.DEFER):
            group = [(oid, reason) for oid, v, reason in rows if v == verdict.value]
            if group:
                print_always(lambda: f"CAMPAIGN_PICKUPS_{verdict.name}: {len(group)} free item(s): " + "; ".join(f"{oid}: {reason}" for oid, reason in group[:6]) + (" ..." if len(group) > 6 else ""))
    except Exception as error:
        print_always(lambda: f"CAMPAIGN_PICKUPS_FAILED: {type(error).__name__}: {error}")


__all__ = ["best_pickup", "collect_item_objective_id", "collect_item_task", "discover_pickup_tasks", "pickup_of", "report_pickups"]
