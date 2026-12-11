"""Free healing during the earn-money phase of a restock, and a health check before every funding fight."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import emerald_capabilities as capabilities
from modules.nuzlocke.readiness_diagnostics import (
    Availability,
    CampaignReadinessPolicy,
    ReadinessDecision,
    ReadinessReason,
    build_progression_readiness_diagnostic,
)
from modules.nuzlocke.resource_policy import RouteRecovery


def _snapshot(party):
    return SimpleNamespace(
        party=tuple(
            SimpleNamespace(party_index=i, species="M", current_hp=hp, max_hp=mx, fainted=False, status="none")
            for i, (hp, mx) in enumerate(party)
        ),
        party_available=True,
        player_available=True,
        player=SimpleNamespace(map_group=1, map_number=2, coordinates=(3, 4)),
        game_state=SimpleNamespace(name="OVERWORLD"),
    )


def _diagnostic(phase, objective="restock_recovery_items"):
    world = SimpleNamespace(map_id=(1, 2), player_coordinates=(3, 4), objects=())
    return build_progression_readiness_diagnostic(
        _snapshot([(30, 30), (6, 17), (17, 17)]),  # one member under half HP: a material benefit
        objective_id=objective,
        overworld=world,
        overworld_availability=Availability.KNOWN,
        recovery=RouteRecovery(center_available=True, distance_to_center=12, safe_to_reach_center=True, route=object()),
        recovery_availability=Availability.KNOWN,
        targetless=True,
        restock_phase=phase,
    )


def test_the_money_phase_may_heal_but_the_mart_purchase_may_not():
    policy = CampaignReadinessPolicy()
    earning = policy.evaluate(_diagnostic("earning_money"))
    assert (earning.decision, earning.reason) == (ReadinessDecision.RECOVER, ReadinessReason.OPPORTUNISTIC_RECOVERY)
    for phase in ("shop_interaction", "purchase_complete", "mart_exit_complete"):
        assert policy.evaluate(_diagnostic(phase)).decision is ReadinessDecision.CONTINUE
    # An unknown phase keeps the old, conservative behavior.
    assert policy.evaluate(_diagnostic(None)).decision is ReadinessDecision.CONTINUE


def test_walking_to_the_mart_may_also_heal_and_other_objectives_are_unchanged():
    policy = CampaignReadinessPolicy()
    assert policy.evaluate(_diagnostic("traveling")).decision is ReadinessDecision.RECOVER
    assert (
        policy.evaluate(_diagnostic(None, objective="complete_petalburg_woods")).decision is ReadinessDecision.RECOVER
    )


# -- the funding health gate -------------------------------------------------------------------------------------------


class _Controller:
    def __init__(self):
        self.requests = []

    def request_recovery_after_wild_battle(self, reason):
        self.requests.append(reason)


def _drive(generator, limit=400):
    steps = 0
    try:
        while steps < limit:
            next(generator)
            steps += 1
    except StopIteration:
        return steps, None
    except RuntimeError as error:
        return steps, error
    raise AssertionError("the generator did not finish")


@pytest.fixture(autouse=True)
def _fresh_funding_request_count():
    capabilities._funding_heal_requests = 0
    yield
    capabilities._funding_heal_requests = 0


def _gate(needs_sequence):
    controller = _Controller()
    answers = iter(needs_sequence)
    last = [needs_sequence[-1]]

    def needs():
        try:
            last[0] = next(answers)
        except StopIteration:
            pass
        return last[0]

    with (
        patch.object(capabilities, "_party_needs_healing_before_funding", needs),
        patch.object(capabilities.context, "bot_mode_instance", SimpleNamespace(controller=controller), create=True),
    ):
        outcome = _drive(capabilities._await_healing_before_funding())
    return controller, outcome


def test_a_healthy_party_goes_straight_to_the_funding_fight():
    controller, (steps, error) = _gate([False])
    assert (steps, error) == (0, None)
    assert controller.requests == []


def test_a_hurt_party_requests_recovery_and_continues_once_it_is_healed():
    controller, (steps, error) = _gate([True, True, True, False])
    assert error is None and steps >= 1
    assert controller.requests == ["money_trainer_health"]


def test_a_party_that_cannot_be_healed_releases_the_funding_attempt_instead_of_fighting():
    controller, (steps, error) = _gate([True])
    assert isinstance(error, RuntimeError) and "needs healing" in str(error)
    assert steps == capabilities._FUNDING_HEAL_WAIT_FRAMES
    assert controller.requests == ["money_trainer_health"]


def test_the_earning_phase_is_marked_and_restored():
    seen = []

    def body():
        seen.append(capabilities.context.campaign_restock_phase)
        yield None
        seen.append(capabilities.context.campaign_restock_phase)

    capabilities.context.campaign_restock_phase = "traveling"
    with patch.object(capabilities, "_earn_money_from_safe_trainer_body", body):
        _drive(capabilities._earn_money_from_safe_trainer())
    assert seen == ["earning_money", "earning_money"]
    assert capabilities.context.campaign_restock_phase == "traveling"
