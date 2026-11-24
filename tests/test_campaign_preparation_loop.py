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
            "modules.nuzlocke.campaign_preparation_loop.navigate_to",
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
    return [SimpleNamespace(species=SimpleNamespace(base_experience_yield=yield_), max_level=max_level, min_level=max_level)]


def test_lead_that_the_next_fight_would_push_past_the_cap_is_blocked():
    """Run 55: the capped starter kept leading on Route 116 and levelled past Roxanne's cap."""

    from modules.nuzlocke.campaign_preparation_loop import CampaignPreparationLoopController as Controller

    lead = SimpleNamespace(level=15)
    with (
        patch("modules.nuzlocke.resource_runtime._active_preparation_level_cap_for_runtime", return_value=15),
        patch("modules.nuzlocke.level_cap.can_receive_experience_without_exceeding_cap", return_value=False),
        patch("modules.nuzlocke.level_cap.experience_remaining_in_cap", return_value=20),
    ):
        reason = Controller._lead_would_pass_level_cap(lead, _table(60, 6))
    assert reason is not None and "20 experience left" in reason and "level cap of 15" in reason


def test_lead_with_room_under_the_cap_may_keep_fighting_even_past_its_plan_target():
    from modules.nuzlocke.campaign_preparation_loop import CampaignPreparationLoopController as Controller

    with (
        patch("modules.nuzlocke.resource_runtime._active_preparation_level_cap_for_runtime", return_value=15),
        patch("modules.nuzlocke.level_cap.can_receive_experience_without_exceeding_cap", return_value=True),
    ):
        assert Controller._lead_would_pass_level_cap(SimpleNamespace(level=12), _table(60, 6)) is None


def test_no_known_cap_never_blocks():
    from modules.nuzlocke.campaign_preparation_loop import CampaignPreparationLoopController as Controller

    with patch("modules.nuzlocke.resource_runtime._active_preparation_level_cap_for_runtime", return_value=None):
        assert Controller._lead_would_pass_level_cap(SimpleNamespace(level=15), _table(60, 6)) is None


def test_largest_wild_exp_is_the_worst_fight_not_the_average():
    from modules.nuzlocke.training_maps import largest_wild_exp

    table = _table(50, 4) + _table(70, 9)
    assert largest_wild_exp(table) == int(70 * 9 / 7) + 1
