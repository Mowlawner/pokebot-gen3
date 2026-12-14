"""HeldItemListener asks again whenever the avatar is idle, so a Pickup result never stays on a Zigzagoon (owner, 2026-11-22)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.memory import GameState
from modules.modes import _listeners as listeners
from modules.modes._listeners import HeldItemListener

POTION = SimpleNamespace(name="Potion", hold_effect=SimpleNamespace(name="NoEffect"))


def zigzagoon(item=POTION, personality_value=7, ability="Pickup", valid=True):
    return SimpleNamespace(
        name="Zigzagoon",
        held_item=item,
        ability=SimpleNamespace(name=ability),
        is_egg=False,
        is_valid=valid,
        personality_value=personality_value,
    )


class Bag:
    def __init__(self, room=True):
        self.room = room

    def has_space_for(self, item, quantity=1):
        return self.room


def frame(*, state=GameState.OVERWORLD, count=60, stack=(), controller_stack=()):
    return SimpleNamespace(game_state=state, frame_count=count, script_stack=stack, controller_stack=controller_stack)


def mode(enabled=True):
    return SimpleNamespace(held_item_maintenance_enabled=enabled)


@pytest.fixture
def stack():
    context = SimpleNamespace(
        controller_stack=[],
        campaign_restock_phase=None,
        emulator=SimpleNamespace(reset_held_buttons=lambda: {}, restore_held_buttons=lambda *a, **k: None),
    )
    with (
        patch.object(listeners, "context", context),
        patch("modules.modes.util._util_helper.context", context),
        patch.object(listeners, "player_avatar_is_standing_still", return_value=True),
        patch("modules.items.get_item_bag", return_value=Bag()),
    ):
        yield context


def run(party, current_frame=None, current_mode=None, listener=None, primed=True):
    """One check of the listener. ``primed`` stands for the earlier quiet check an errand needs (``test_it_waits_for_a_second_quiet_check``)."""

    listener = listener or HeldItemListener()
    if primed:
        listener._idle_checks = max(listener._idle_checks, HeldItemListener._IDLE_CHECKS_REQUIRED - 1)
    with patch.object(listeners, "get_party", return_value=party):
        listener.handle_frame(current_mode or mode(), current_frame or frame())
    return listener


def test_it_queues_a_collection_for_an_idle_pokemon_holding_a_pickup_result(stack):
    run([zigzagoon()])
    assert len(stack.controller_stack) == 1


def test_it_does_nothing_for_a_mode_that_did_not_opt_in(stack):
    run([zigzagoon()], current_mode=mode(False))
    assert stack.controller_stack == []


@pytest.mark.parametrize(
    "current_frame",
    [
        frame(state=GameState.BATTLE),
        frame(count=61),
        frame(stack=("EventScript_Something",)),
    ],
)
def test_it_waits_for_a_quiet_overworld_frame(stack, current_frame):
    run([zigzagoon()], current_frame=current_frame)
    assert stack.controller_stack == []


def test_it_stays_out_of_a_restock_transaction_and_a_moving_avatar(stack):
    stack.campaign_restock_phase = "traveling"
    run([zigzagoon()])
    assert stack.controller_stack == []
    stack.campaign_restock_phase = None
    with patch.object(listeners, "player_avatar_is_standing_still", return_value=False):
        run([zigzagoon()])
    assert stack.controller_stack == []


def test_it_does_not_open_a_menu_with_nothing_to_take_or_no_room_for_it(stack):
    run([zigzagoon(item=None)])
    assert stack.controller_stack == []
    with patch("modules.items.get_item_bag", return_value=Bag(room=False)):
        run([zigzagoon()])
    assert stack.controller_stack == []


def test_a_deliberately_held_item_is_left_alone(stack):
    from modules.nuzlocke import held_item_policy as policy

    policy.reset_deliberate_holds()
    mon = zigzagoon(ability="Run Away", personality_value=99)
    policy.record_deliberate_hold(mon, "Potion")
    try:
        run([mon])
        assert stack.controller_stack == []
    finally:
        policy.reset_deliberate_holds()


def _collect(listener, party, retrieved):
    def take(indices, force_checking=False, manual_on_failure=True):
        assert manual_on_failure is False  # an errand never ends the run
        return retrieved
        yield

    with (
        patch.object(listeners, "get_party", return_value=party),
        patch.object(listeners, "take_held_items_from_multiple_party_pokemon", side_effect=take),
        patch.object(listeners, "plugin_picked_up_items", side_effect=lambda items: iter(())),
        patch.object(listeners, "print_always") as printed,
    ):
        for _ in listener.collect([0]):
            pass
    return printed


def test_collection_is_bounded_per_pokemon_and_item(stack):
    listener, party = HeldItemListener(), [zigzagoon()]
    for _ in range(HeldItemListener._MAX_ATTEMPTS):
        _collect(listener, party, [])  # the menu took nothing
    run(party, listener=listener)
    assert stack.controller_stack == []  # three failures: stop asking for this item on this Pokémon
    run([zigzagoon(personality_value=8)], listener=listener)
    assert len(stack.controller_stack) == 1  # another Pokémon is still asked


def test_a_successful_collection_forgets_the_attempts_and_reports_it(stack):
    listener, party = HeldItemListener(), [zigzagoon()]
    listener._attempts[(7, "Potion")] = 2
    printed = _collect(listener, party, [POTION])
    assert (7, "Potion") not in listener._attempts
    printed.assert_called_once()


def test_after_the_attempts_run_out_the_listener_asks_again_once_the_rest_has_passed(stack):
    listener, party = HeldItemListener(), [zigzagoon()]
    for _ in range(HeldItemListener._MAX_ATTEMPTS):
        _collect(listener, party, [])
    run(party, current_frame=frame(count=600), listener=listener)
    assert stack.controller_stack == []  # resting
    later = 600 + HeldItemListener._RETRY_AFTER_FRAMES
    later -= later % HeldItemListener._CHECK_INTERVAL_FRAMES
    run(party, current_frame=frame(count=later), listener=listener)
    assert len(stack.controller_stack) == 1  # a Pickup result no longer stays for the rest of the run


def test_a_blocked_collection_says_what_blocked_it(stack):
    from unittest.mock import patch as _patch

    with _patch("modules.nuzlocke.log_once.log_once") as logged:
        run([zigzagoon()], current_frame=frame(stack=["SomeScript"]))
    assert stack.controller_stack == []
    key = logged.call_args.args[0]
    assert key[0] == "held_item_blocked" and key[1] == "script_running"


def test_a_finished_restock_does_not_keep_the_listener_out_for_the_rest_of_the_run(stack):
    """``campaign_restock_phase`` is never cleared; it rests at ``campaign_resume`` after a restock (a Rare Candy stayed held all of run 145423)."""

    stack.campaign_restock_phase = "campaign_resume"
    run([zigzagoon()])
    assert len(stack.controller_stack) == 1


def test_every_active_restock_phase_still_blocks_it(stack):
    from modules.nuzlocke.campaign_controller import _RESTOCK_TRANSACTION_PHASES

    for phase in sorted(_RESTOCK_TRANSACTION_PHASES):
        stack.controller_stack.clear()
        stack.campaign_restock_phase = phase
        run([zigzagoon()])
        assert stack.controller_stack == [], phase


def test_it_waits_for_a_second_quiet_check_before_starting_an_errand(stack):
    """The first quiet frame can be the last before a warp or a script (run 161429: the start menu never opened and the run ended in manual mode)."""

    listener = HeldItemListener()
    run([zigzagoon()], listener=listener, primed=False)
    assert stack.controller_stack == []
    run([zigzagoon()], current_frame=frame(count=120), listener=listener, primed=False)
    assert len(stack.controller_stack) == 1


def test_a_blocked_check_restarts_the_idle_count(stack):
    listener = HeldItemListener()
    run([zigzagoon()], listener=listener, primed=False)  # one quiet check
    run(
        [zigzagoon()], current_frame=frame(count=120, stack=("EventScript_Something",)), listener=listener, primed=False
    )  # a script: starts over
    run(
        [zigzagoon()], current_frame=frame(count=180), listener=listener, primed=False
    )  # quiet again, but only the first
    assert stack.controller_stack == []


def test_a_menu_that_will_not_open_abandons_the_errand_without_switching_modes():
    """``manual_on_failure=False``: the start menu navigator reports failure and leaves the mode alone."""

    from modules import menuing

    context = SimpleNamespace(
        message=None, set_manual_mode=lambda **_: (_ for _ in ()).throw(AssertionError("must not switch modes"))
    )
    with (
        patch.object(menuing, "context", context),
        patch.object(
            menuing, "parse_start_menu", return_value={"open": False, "actions": ["POKEMON"], "cursor_pos": 0}
        ),
    ):
        navigator = menuing.StartMenuNavigator("POKEMON", manual_on_failure=False)
        navigator._hand_over("Error opening start menu (test)")
    assert navigator.failed and "Error opening start menu" in context.message


def test_by_default_a_start_menu_failure_still_switches_to_manual_mode():
    from modules import menuing

    calls = []
    context = SimpleNamespace(message=None, set_manual_mode=lambda **kwargs: calls.append(kwargs))
    with (
        patch.object(menuing, "context", context),
        patch.object(
            menuing, "parse_start_menu", return_value={"open": False, "actions": ["POKEMON"], "cursor_pos": 0}
        ),
    ):
        navigator = menuing.StartMenuNavigator("POKEMON")
        navigator._hand_over("Error opening start menu (test)")
    assert calls and navigator.failed
