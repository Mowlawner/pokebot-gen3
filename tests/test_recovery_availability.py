"""A failed recovery search with medicine in the bag is a way to recover, not an idle (runs 31, 66, 67)."""

from types import SimpleNamespace

from modules.modes.campaign import _recovery_availability
from modules.nuzlocke.readiness_diagnostics import Availability


def recovery(**kw):
    return SimpleNamespace(
        observation_available=kw.get("observation_available", True), search_failed=kw.get("search_failed", False)
    )


def test_a_failed_search_with_bag_medicine_is_known_so_the_planner_can_mount_a_bag_stop():
    assert _recovery_availability(recovery(search_failed=True), True, recovery_available=True) is Availability.KNOWN


def test_a_failed_search_with_nothing_in_the_bag_is_definitely_unavailable():
    assert (
        _recovery_availability(recovery(search_failed=True), True, recovery_available=False) is Availability.UNAVAILABLE
    )


def test_an_unobserved_search_stays_unknown():
    assert (
        _recovery_availability(recovery(observation_available=False), True, recovery_available=True)
        is Availability.UNKNOWN
    )


def test_an_unreadable_resource_snapshot_stays_unknown():
    assert _recovery_availability(recovery(), False, recovery_available=True) is Availability.UNKNOWN
