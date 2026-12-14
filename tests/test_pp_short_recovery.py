"""A Center recovery planned for short damaging-move PP must go to the Center (supervised run 190802, Viridian Forest (7,13)).

Readiness counts a PP shortfall as a reason to heal. ``execute_planned_recovery`` then asked ``party_is_restored`` (HP and status only), found a
full-HP party, returned without moving and was logged as a success; the objective that wanted the heal asked again, 438 times in 13,000 frames.
The party below is the captured stall state's: every member at full HP, Spearow's Peck at 19/35.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import emerald_capabilities as capabilities
from modules.nuzlocke import resource_runtime as runtime

pytestmark = pytest.mark.unit


def move(power, pp, total):
    return SimpleNamespace(move=SimpleNamespace(base_power=power), pp=pp, total_pp=total)


def mon(hp, moves):
    return SimpleNamespace(
        current_hp=hp, total_hp=hp, is_egg=False, status_condition=SimpleNamespace(value="none"), moves=moves
    )


def stall_party(spearow_pp=19):
    return [
        mon(29, [move(35, spearow_pp, 35), move(0, 40, 40), move(0, 30, 30), None]),  # Spearow: Peck, Growl, Leer
        mon(34, [move(40, 35, 35), move(0, 40, 40), move(40, 25, 25), None]),  # Charmander: Scratch, Growl, Ember
        mon(29, [move(40, 35, 35), move(0, 30, 30), move(40, 30, 30), None]),  # Rattata
        mon(24, [move(35, 35, 35), move(0, 15, 15), None, None]),  # Pidgey
        mon(37, [move(15, 35, 35), move(0, 40, 40), move(0, 30, 30), move(15, 20, 20)]),  # Beedrill
    ]


def test_a_full_hp_party_with_short_pp_needs_the_center():
    with patch.object(runtime, "get_party", return_value=stall_party()):
        assert runtime.party_is_restored() is True  # the old test: HP and status only
        assert runtime.party_needs_center() is True


def test_a_full_hp_full_pp_party_does_not():
    with patch.object(runtime, "get_party", return_value=stall_party(spearow_pp=35)):
        assert runtime.party_needs_center() is False


def test_a_planned_center_recovery_for_short_pp_navigates_instead_of_returning_at_once():
    class Navigating(RuntimeError):
        pass

    def loop(*args, **kwargs):
        raise Navigating("the recovery started walking to the Center")

    snapshot = SimpleNamespace(pc_healing_items=(), usable_party=True, has_poisoned_party=False)
    with (
        patch.object(runtime, "get_party", return_value=stall_party()),
        patch.object(runtime, "observe_resource_snapshot", return_value=snapshot),
        patch.object(runtime, "_remembered_fainted_party_members", return_value=()),
        patch.object(runtime, "AgentControlLoop", loop),
    ):
        with pytest.raises(Navigating):
            list(runtime.execute_planned_recovery(runtime.PokemonCenter.OldaleTown.value))


def test_a_planned_recovery_for_a_party_with_nothing_to_restore_is_still_a_no_op():
    snapshot = SimpleNamespace(pc_healing_items=(), usable_party=True, has_poisoned_party=False)
    with (
        patch.object(runtime, "get_party", return_value=stall_party(spearow_pp=35)),
        patch.object(runtime, "observe_resource_snapshot", return_value=snapshot),
        patch.object(runtime, "_remembered_fainted_party_members", return_value=()),
    ):
        assert list(runtime.execute_planned_recovery(runtime.PokemonCenter.OldaleTown.value)) == []


class Controller:
    def __init__(self):
        self.requests = []

    def request_recovery_after_wild_battle(self, reason):
        self.requests.append(reason)


def test_a_funding_heal_that_keeps_being_requested_without_healing_releases_the_funding_attempt():
    """The prerequisite must actually be satisfied: after three requests with the party still wanting a heal, funding is released."""

    controller = Controller()
    capabilities._funding_heal_requests = 0
    with (
        patch.object(capabilities, "_party_needs_healing_before_funding", return_value=True),
        patch.object(capabilities.context, "bot_mode_instance", SimpleNamespace(controller=controller), create=True),
    ):
        for _ in range(capabilities._FUNDING_HEAL_MAX_REQUESTS):
            generator = capabilities._await_healing_before_funding()
            for _ in range(
                5
            ):  # the controller re-mounts the capability at each handoff, long before the 240-frame wait ends
                next(generator)
            generator.close()
        with pytest.raises(RuntimeError, match="not being satisfied"):
            next(capabilities._await_healing_before_funding())
    assert controller.requests == ["money_trainer_health"] * capabilities._FUNDING_HEAL_MAX_REQUESTS
    capabilities._funding_heal_requests = 0


def test_a_healed_party_clears_the_request_count():
    capabilities._funding_heal_requests = 2
    with patch.object(capabilities, "_party_needs_healing_before_funding", return_value=False):
        assert list(capabilities._await_healing_before_funding()) == []
    assert capabilities._funding_heal_requests == 0
