import pytest

from modules.nuzlocke.oscillation_guard import OscillationGuard, priority

pytestmark = pytest.mark.unit

PREPARE = "prepare_brock"
PICKUP = "collect_item:MAP_VIRIDIAN_FOREST:ground:5,41:ITEM_POKE_BALL"


def feed(guard, ids, key=("same",)):
    result = None
    for objective in ids:
        result = guard.observe(objective, key) or result
    return result


def test_two_objectives_swapping_with_no_progress_commit_to_the_higher_priority_one():
    """Run 181116: prepare_brock and a Poke Ball pickup alternated for 140k frames at one tile."""

    found = feed(OscillationGuard(), [PREPARE, PICKUP] * 6)
    assert found is not None
    assert (found.commit_to, found.give_up) == (PREPARE, PICKUP)
    assert found.swaps >= 6 and PICKUP in found.describe()


def test_a_mandatory_objective_beats_preparation_and_a_pickup_is_always_last():
    assert priority("defeat_brock") > priority(PREPARE) > priority("obtain_encounter:3:20") > priority(PICKUP)
    found = feed(OscillationGuard(), ["defeat_brock", PICKUP] * 6)
    assert found.commit_to == "defeat_brock"


def test_progress_between_swaps_is_not_an_oscillation():
    guard = OscillationGuard()
    found = None
    for index in range(12):
        found = guard.observe(PREPARE if index % 2 else PICKUP, ("exp", index)) or found
    assert found is None


def test_one_objective_repeated_or_three_taking_turns_is_not_an_oscillation():
    assert feed(OscillationGuard(), [PREPARE] * 12) is None
    assert feed(OscillationGuard(), [PREPARE, PICKUP, "obtain_encounter:1:0"] * 4) is None


def test_empty_refreshes_are_ignored_and_the_guard_resets_after_it_fires():
    guard = OscillationGuard()
    assert feed(guard, [PREPARE, None, PICKUP, None] * 6) is not None
    assert feed(guard, [PREPARE, PICKUP]) is None


def test_the_controller_blocks_the_pickup_and_keeps_preparation_when_they_swap(monkeypatch):
    """The wiring: twelve alternating selections with nothing changing set the pickup aside and capture a state."""

    from types import SimpleNamespace
    from unittest.mock import patch

    from modules.context import context
    from modules.nuzlocke import campaign_controller as controller_module
    from modules.nuzlocke.campaign_controller import CampaignController

    monkeypatch.setattr(context, "campaign_blocked_objectives", {}, raising=False)
    monkeypatch.setattr(context, "campaign_blocked_reasons", {}, raising=False)
    fake = SimpleNamespace(_progress_signature=("badges", ()), _refresh_required=False, _tactical_loop=object())
    with patch.object(controller_module, "_party_experience_total", lambda: 1234), patch(
        "modules.state_capture.capture_stall_state"
    ) as capture, patch.object(controller_module, "print_always") as log:
        for index in range(12):
            objective = SimpleNamespace(objective_id=PICKUP if index % 2 else PREPARE)
            CampaignController._observe_objective_oscillation(fake, SimpleNamespace(objective=objective))
    assert list(context.campaign_blocked_objectives) == [PICKUP]
    assert fake._refresh_required is True and fake._tactical_loop is None
    capture.assert_called_once_with("objective_oscillation")
    assert log.call_count == 1
