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


def test_one_objective_repeating_with_nothing_changing_is_a_dead_end():
    """Supervised run 190802: restock_recovery_items alone, 438 handoffs at one Viridian Forest tile; the two-objective swap never saw it."""

    from modules.nuzlocke.oscillation_guard import DEFAULT_STALL_WINDOW

    guard = OscillationGuard()
    found = feed(guard, ["restock_recovery_items"] * (DEFAULT_STALL_WINDOW - 1))
    assert found is None
    found = guard.observe("restock_recovery_items", ("same",))
    assert found is not None and found.kind == "no_progress"
    assert found.give_ups == (
        "restock_recovery_items",
    )  # a resource objective alone with nothing changing is the thing to set aside


def test_a_lone_mandatory_objective_is_kept_not_set_aside():
    from modules.nuzlocke.oscillation_guard import DEFAULT_STALL_WINDOW

    found = feed(OscillationGuard(), ["defeat_brock"] * DEFAULT_STALL_WINDOW)
    assert found is not None and found.commit_to == "defeat_brock" and found.give_ups == ()


def test_three_objectives_cycling_with_nothing_changing_keep_the_highest_priority_and_set_the_rest_aside():
    from modules.nuzlocke.oscillation_guard import DEFAULT_STALL_WINDOW

    cycle = [PREPARE, PICKUP, "restock_recovery_items"] * (DEFAULT_STALL_WINDOW // 3)
    found = feed(OscillationGuard(), cycle)
    assert found is not None and found.kind == "no_progress"
    assert found.commit_to in {PREPARE, "restock_recovery_items"} and PICKUP in found.give_ups


def test_movement_or_experience_between_selections_is_not_a_dead_end():
    from modules.nuzlocke.oscillation_guard import DEFAULT_STALL_WINDOW

    guard = OscillationGuard()
    found = None
    for index in range(DEFAULT_STALL_WINDOW * 2):
        found = guard.observe("restock_recovery_items", ("tile", index // 10)) or found
    assert found is None


def test_the_controller_defers_a_lone_restock_that_makes_no_progress(monkeypatch):
    """The wiring: sixty identical selections defer the restock on this map and ask for a refresh, so the frontier moves on."""

    from types import SimpleNamespace
    from unittest.mock import patch

    from modules.context import context
    from modules.nuzlocke import campaign_controller as controller_module
    from modules.nuzlocke.campaign_controller import CampaignController
    from modules.nuzlocke.oscillation_guard import DEFAULT_STALL_WINDOW

    monkeypatch.setattr(context, "campaign_restock_deferral", None, raising=False)
    fake = SimpleNamespace(_progress_signature=("badges", ()), _refresh_required=False, _tactical_loop=object())
    with patch.object(controller_module, "_party_experience_total", lambda: 1234), patch.object(
        controller_module, "_player_position_key", lambda: ((1, 0), (7, 13))
    ), patch("modules.state_capture.capture_stall_state") as capture, patch.object(controller_module, "print_always"):
        selection = SimpleNamespace(objective=SimpleNamespace(objective_id="restock_recovery_items"))
        for index in range(DEFAULT_STALL_WINDOW):
            monkeypatch.setattr(context, "frame", index * 60, raising=False)  # sixty selections over an hour of frames
            CampaignController._observe_objective_oscillation(fake, selection)
    assert context.campaign_restock_deferral == ("restock_recovery_items", (1, 0))
    assert fake._refresh_required is True and fake._tactical_loop is None
    capture.assert_called_once_with("objective_oscillation")


def test_sixty_selections_in_a_second_are_waiting_not_a_dead_end():
    """The offline replay selected every frame while a route calculation was pending; sixty of those fired the guard at frame 61."""

    guard = OscillationGuard()
    found = None
    for frame in range(100):
        found = guard.observe("restock_recovery_items", ("same",), frame) or found
    assert found is None


def test_the_same_selections_spread_over_half_a_minute_are_a_dead_end():
    from modules.nuzlocke.oscillation_guard import DEFAULT_STALL_FRAMES, DEFAULT_STALL_WINDOW

    guard = OscillationGuard()
    found = None
    for index in range(DEFAULT_STALL_WINDOW):
        found = guard.observe("restock_recovery_items", ("same",), index * (DEFAULT_STALL_FRAMES // 30)) or found
    assert found is not None and found.kind == "no_progress"
