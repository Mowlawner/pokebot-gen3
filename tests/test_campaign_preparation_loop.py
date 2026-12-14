from types import SimpleNamespace
from unittest.mock import patch

from modules.map_data import MapRSE, PokemonCenter
from modules.nuzlocke.campaign_preparation_loop import CampaignPreparationLoopController


def test_campaign_preparation_mount_does_not_recover_a_healthy_party():
    encounter_spot = SimpleNamespace(
        local_position=(3, 3),
        has_encounters=True,
        is_surfable=False,
    )
    activity_calls = []
    recovery_calls = []

    def recovery_handler(center):
        recovery_calls.append(center)
        yield "unexpected-recovery"

    def activity_handler():
        activity_calls.append(True)

    with (
        patch(
            "modules.nuzlocke.campaign_preparation_loop.get_map_data_for_current_position",
            return_value=encounter_spot,
        ),
        patch(
            "modules.nuzlocke.campaign_preparation_loop.find_closest_pokemon_center",
            return_value=PokemonCenter.OldaleTown,
        ),
        patch(
            "modules.nuzlocke.campaign_preparation_loop.get_map_enum",
            return_value=MapRSE.ROUTE101,
        ),
        patch(
            "modules.nuzlocke.campaign_preparation_loop.walk_to_tile",
            return_value=iter(()),
        ) as navigate,
        patch(
            "modules.nuzlocke.campaign_preparation_loop.apply_white_flute_if_available",
            return_value=iter(()),
        ),
        patch(
            "modules.nuzlocke.campaign_preparation_loop.heal_in_pokemon_center",
            side_effect=AssertionError("campaign preparation must not heal on mount"),
        ),
    ):
        controller = CampaignPreparationLoopController(
            recovery_handler=recovery_handler,
            activity_handler=activity_handler,
        )
        result = list(controller.run(stop_condition=lambda: bool(activity_calls)))

    assert result == [None]
    assert recovery_calls == []
    navigate.assert_called_once_with(MapRSE.ROUTE101, encounter_spot.local_position)


def _table(yield_, max_level):
    return [
        SimpleNamespace(species=SimpleNamespace(base_experience_yield=yield_), max_level=max_level, min_level=max_level)
    ]


def _member(index, level, room_ok):
    return SimpleNamespace(index=index, level=level, total_exp=level**3, current_hp=20, is_egg=False, room_ok=room_ok)


def _cap_check(party, lead, cap=15, gain_table=None):
    """Run ``_lead_cap_check`` with the room test answered by each member's ``room_ok``."""

    from modules.nuzlocke.campaign_preparation_loop import CampaignPreparationLoopController as Controller

    controller = Controller()
    with (
        patch("modules.nuzlocke.campaign_preparation_loop.get_party", return_value=party),
        patch("modules.nuzlocke.resource_runtime._active_preparation_level_cap_for_runtime", return_value=cap),
        patch(
            "modules.nuzlocke.level_cap.can_receive_experience_without_exceeding_cap",
            side_effect=lambda pokemon, gain, cap: pokemon.room_ok,
        ),
    ):
        reason = controller._lead_cap_check(lead, gain_table or _table(60, 6))
    return controller, reason


def test_a_lead_at_the_cap_hands_over_to_the_lowest_member_that_has_room():
    """Run 58: the L15 lead made Route 116 'unsafe' while two L14 members below the preparation level had room."""

    capped, a, b = _member(0, 15, False), _member(1, 14, True), _member(2, 13, True)
    controller, reason = _cap_check([capped, a, b], capped)
    assert reason is None and controller._cap_relead == 2  # the lowest level with room leads
    assert controller._planned_lead_index() == 2


def test_a_lead_with_room_keeps_the_lead():
    lead, other = _member(0, 12, True), _member(1, 5, True)
    controller, reason = _cap_check([lead, other], lead)
    assert reason is None and controller._cap_relead is None


def test_the_map_is_unsafe_only_when_nobody_has_room_under_the_cap():
    lead, other = _member(0, 15, False), _member(1, 15, False)
    controller, reason = _cap_check([lead, other], lead)
    assert reason is not None and "level cap of 15" in reason and controller._cap_relead is None


def test_no_known_cap_never_blocks():
    from modules.nuzlocke.campaign_preparation_loop import CampaignPreparationLoopController as Controller

    controller = Controller()
    with patch("modules.nuzlocke.resource_runtime._active_preparation_level_cap_for_runtime", return_value=None):
        assert controller._lead_cap_check(_member(0, 15, False), _table(60, 6)) is None


def test_largest_wild_exp_is_the_worst_fight_not_the_average():
    from modules.nuzlocke.training_maps import largest_wild_exp

    table = _table(50, 4) + _table(70, 9)
    assert largest_wild_exp(table) == int(70 * 9 / 7) + 1


def test_the_lead_is_settled_after_the_walk_and_assessed_before_it_is_swapped():
    """Run 70: a Center trip left a capped Torchic in front on the grass; the lead must be judged and swapped before the first encounter."""

    calls = []
    spot = SimpleNamespace(local_position=(3, 3), has_encounters=True, is_surfable=False)
    controller = CampaignPreparationLoopController(
        activity_handler=lambda: calls.append("activity"), center_finder=lambda spot: PokemonCenter.OldaleTown
    )
    controller._assess_lead_health = lambda: calls.append("assess")

    def ensure():
        calls.append("ensure")
        yield "swap"

    def travel(map_enum, position):
        calls.append("travel")
        return False
        yield  # pragma: no cover - makes this a generator

    controller._ensure_planned_lead = ensure
    controller._travel_to_spot = travel
    with (
        patch("modules.nuzlocke.campaign_preparation_loop.get_map_data_for_current_position", return_value=spot),
        patch(
            "modules.nuzlocke.campaign_preparation_loop.find_closest_pokemon_center",
            return_value=PokemonCenter.OldaleTown,
        ),
        patch("modules.nuzlocke.campaign_preparation_loop.get_map_enum", return_value=MapRSE.ROUTE101),
        patch("modules.nuzlocke.campaign_preparation_loop.apply_white_flute_if_available", return_value=iter(())),
    ):
        list(controller.run(stop_condition=lambda: "activity" in calls))

    assert calls[:5] == ["assess", "ensure", "travel", "assess", "ensure"]
    assert calls.index("activity") > 4


def _loop_patches(position):
    spot = SimpleNamespace(local_position=position, has_encounters=True, is_surfable=False)
    return (
        patch("modules.nuzlocke.campaign_preparation_loop.get_map_data_for_current_position", return_value=spot),
        patch(
            "modules.nuzlocke.campaign_preparation_loop.find_closest_pokemon_center",
            return_value=PokemonCenter.OldaleTown,
        ),
        patch("modules.nuzlocke.campaign_preparation_loop.get_map_enum", return_value=MapRSE.ROUTE101),
        patch("modules.nuzlocke.campaign_preparation_loop.apply_white_flute_if_available", return_value=iter(())),
    )


def test_an_activity_off_encounter_terrain_sends_the_loop_back_to_its_spot():
    """Run 131851: the activity gave no input on a no-encounter tile and nothing ended it, so the avatar stood there for 11,000 frames."""

    from contextlib import ExitStack

    walks = []
    controller = None

    def travel(map_enum, position):
        walks.append(position)
        return iter(())

    asked = []

    def activity():
        if not asked:
            asked.append(True)
            controller.request_return_to_spot()

    with ExitStack() as stack:
        for patcher in _loop_patches((4, 13)):
            stack.enter_context(patcher)
        controller = CampaignPreparationLoopController(activity_handler=activity, travel_handler=travel)
        frames = list(controller.run(stop_condition=lambda: len(asked) > 0 and len(walks) >= 2))
    assert len(walks) >= 2  # the first walk, then the walk back after the request
    assert frames  # a frame passed between them: the loop never spins without yielding


def test_a_tile_that_keeps_asking_to_go_back_ends_the_loop_with_an_error():
    from contextlib import ExitStack

    import pytest

    from modules.modes import BotModeError

    controller = None

    def activity():
        controller.request_return_to_spot()

    with ExitStack() as stack:
        for patcher in _loop_patches((4, 6)):
            stack.enter_context(patcher)
        controller = CampaignPreparationLoopController(activity_handler=activity, travel_handler=lambda m, p: iter(()))
        with pytest.raises(BotModeError):
            for _ in controller.run(stop_condition=lambda: False):
                pass
