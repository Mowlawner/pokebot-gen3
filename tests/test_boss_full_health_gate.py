"""A boss fight is entered at full health, and that heal is not advisory (run 63 went in at 34/38 and 40/43 because the route to the Center was pending)."""

from types import SimpleNamespace

from modules.nuzlocke.readiness_diagnostics import (
    Availability,
    CampaignReadinessPolicy,
    ReadinessDecision,
    ReadinessReason,
    build_progression_readiness_diagnostic,
)
from modules.nuzlocke.resource_policy import RouteRecovery
from tests.test_readiness_diagnostics import mon, snapshot


def evaluate(objective_id, party, recovery, availability, **extra):
    value = build_progression_readiness_diagnostic(
        snapshot(party),
        objective_id=objective_id,
        overworld=SimpleNamespace(map_id=(1, 2), player_coordinates=(3, 4), objects=()),
        recovery=recovery,
        recovery_availability=availability,
        overworld_availability=Availability.KNOWN,
        **extra,
    )
    return CampaignReadinessPolicy().evaluate(value)


ONE_POINT_SHORT = (mon(0, 42, 43), mon(1, 38, 38))
FULL = (mon(0, 43, 43), mon(1, 38, 38))
ROUTE = RouteRecovery(
    center_available=True, distance_to_center=400, safe_to_reach_center=True, route=SimpleNamespace(actions=())
)


def test_a_completed_safe_route_heals_a_boss_party_at_any_distance():
    result = evaluate("defeat_roxanne", ONE_POINT_SHORT, ROUTE, Availability.KNOWN)
    assert result.decision is ReadinessDecision.RECOVER
    assert result.reason is ReadinessReason.OPPORTUNISTIC_RECOVERY


def test_a_pending_route_makes_the_boss_wait_instead_of_walking_in_hurt():
    pending = RouteRecovery(
        observation_available=False, observation_error="route_calculation_pending", calculation_pending=True
    )
    result = evaluate("defeat_roxanne", ONE_POINT_SHORT, pending, Availability.UNKNOWN)
    assert result.decision is ReadinessDecision.UNKNOWN
    assert result.reason is ReadinessReason.RECOVERY_CAPABILITY_UNKNOWN


def test_a_center_known_to_be_unavailable_does_not_hold_the_boss_forever():
    gone = RouteRecovery(center_available=False)
    result = evaluate("defeat_roxanne", ONE_POINT_SHORT, gone, Availability.UNAVAILABLE)
    assert result.decision is not ReadinessDecision.UNKNOWN


def test_a_full_party_is_not_sent_to_a_center():
    result = evaluate("defeat_roxanne", FULL, ROUTE, Availability.KNOWN)
    assert result.decision is not ReadinessDecision.RECOVER


def test_an_ordinary_objective_keeps_the_advisory_behaviour():
    pending = RouteRecovery(
        observation_available=False, observation_error="route_calculation_pending", calculation_pending=True
    )
    result = evaluate("prepare_roxanne", ONE_POINT_SHORT, pending, Availability.UNKNOWN)
    assert result.reason is not ReadinessReason.RECOVERY_CAPABILITY_UNKNOWN
    assert (
        evaluate("prepare_roxanne", ONE_POINT_SHORT, ROUTE, Availability.KNOWN).decision
        is not ReadinessDecision.RECOVER
    )
