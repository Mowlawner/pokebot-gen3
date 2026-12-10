"""The no-overleveling plan wired into the preparation loop and the battle strategy."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.context import context
from modules.nuzlocke import campaign_preparation_loop as cpl


def loop(provider):
    controller = cpl.CampaignPreparationLoopController(lead_provider=provider)
    return controller


def lead_at(index):
    return SimpleNamespace(first_non_fainted=SimpleNamespace(index=index))


def test_the_loop_rotates_the_planned_trainee_to_the_front_when_it_is_not_leading():
    rotations = []

    def fake_ensure(index, **kwargs):
        rotations.append((index, kwargs["reason"]))
        yield "rotating"
        return True

    controller = loop(lambda: 2)
    with patch.object(cpl, "get_party", lambda: lead_at(0)), patch(
        "modules.modes.util.lead_rotation.ensure_campaign_trainer_lead", fake_ensure
    ):
        assert list(controller._ensure_planned_lead()) == ["rotating"]
    assert rotations == [(2, "the planned trainee leads")]


def test_nothing_is_rotated_when_the_planned_trainee_already_leads_or_there_is_no_plan():
    calls = []

    def fake_ensure(index, **kwargs):
        calls.append(index)
        yield "rotating"
        return True

    with patch.object(cpl, "get_party", lambda: lead_at(2)), patch(
        "modules.modes.util.lead_rotation.ensure_campaign_trainer_lead", fake_ensure
    ):
        assert list(loop(lambda: 2)._ensure_planned_lead()) == []  # already leading
        assert list(loop(lambda: None)._ensure_planned_lead()) == []  # nobody planned can train here
        assert list(loop(None)._ensure_planned_lead()) == []  # no plan at all
    assert calls == []


def test_a_provider_that_raises_never_stops_the_preparation():
    def broken():
        raise RuntimeError("unreadable party")

    controller = loop(broken)
    with patch.object(cpl, "get_party", lambda: lead_at(0)):
        assert controller._planned_lead_index() is None
        assert list(controller._ensure_planned_lead()) == []


def test_the_lead_goes_stale_when_the_planned_trainee_changes_and_is_checked_only_every_so_often():
    answers = {"planned": 1}
    controller = loop(lambda: answers["planned"])
    with patch.object(cpl, "get_party", lambda: lead_at(1)):
        stale = [controller._lead_is_stale() for _ in range(controller._LEAD_CHECK_EVERY_FRAMES)]
        assert not any(stale)
        answers["planned"] = 3  # the trainee reached its target; another should lead
        between = [controller._lead_is_stale() for _ in range(controller._LEAD_CHECK_EVERY_FRAMES - 1)]
        assert not any(between)  # not re-evaluated between checks
        assert controller._lead_is_stale() is True  # the next check sees the change
    assert loop(None)._lead_is_stale() is False


def test_the_strategy_blocks_only_optional_participation_of_a_member_at_its_target():
    from modules.battle_strategies import nuzlocke_level_balancing as nlb

    party = [SimpleNamespace(level=9), SimpleNamespace(level=6)]
    identities = {id(party[0]): "A", id(party[1]): "B"}
    context.campaign_preparation_ceiling = 9
    context.campaign_training_targets = {"A": 9, "B": 8}
    try:
        with patch.object(nlb, "get_party", lambda: party), patch(
            "modules.nuzlocke.identity.PokemonIdentity.from_pokemon", lambda p: identities[id(p)]
        ):
            assert nlb._training_target_blocks(0) is True  # at its target
            assert nlb._training_target_blocks(1) is False  # still below it
            assert nlb._training_target_blocks(5) is False  # an unreadable slot is not blocked
        context.campaign_preparation_ceiling = None
        with patch.object(nlb, "get_party", lambda: party), patch(
            "modules.nuzlocke.identity.PokemonIdentity.from_pokemon", lambda p: identities[id(p)]
        ):
            assert nlb._training_target_blocks(0) is False  # no preparation is mounted: no restriction
    finally:
        context.campaign_preparation_ceiling = None
        context.campaign_training_targets = {}


def test_the_planner_context_lists_blocked_slots_only_during_a_planned_preparation():
    from modules import battle_planner as bp

    party = [SimpleNamespace(level=9, is_egg=False), SimpleNamespace(level=6, is_egg=False)]
    ids = {id(party[0]): "A", id(party[1]): "B"}
    context.campaign_training_targets = {"A": 9, "B": 8}
    try:
        context.campaign_preparation_ceiling = None
        assert bp._training_ceiling_blocked_indices() == ()
        context.campaign_preparation_ceiling = 9
        with patch("modules.pokemon_party.get_party", lambda: party), patch(
            "modules.nuzlocke.identity.PokemonIdentity.from_pokemon", lambda p: ids[id(p)]
        ):
            assert bp._training_ceiling_blocked_indices() == (0,)
    finally:
        context.campaign_preparation_ceiling = None
        context.campaign_training_targets = {}


def test_the_planned_trainee_reader_uses_the_live_party_map_and_targets():
    from modules.nuzlocke import resource_runtime as rr

    party = [
        SimpleNamespace(level=9, current_hp=20, is_egg=False),
        SimpleNamespace(level=3, current_hp=15, is_egg=False),
    ]
    ids = {id(party[0]): "A", id(party[1]): "B"}
    context.campaign_training_targets = {"A": 9, "B": 8}
    try:
        with (
            patch.object(rr, "get_party", lambda: party),
            patch.object(rr, "get_player_location", lambda: ((0, 17), (1, 1))),
            patch("modules.nuzlocke.wild_threat.land_encounters_for_map", lambda map_id: ["table"]),
            patch.object(rr.PokemonIdentity, "from_pokemon", staticmethod(lambda p: ids[id(p)])),
            patch(
                "modules.nuzlocke.training_independence.assess_trainee",
                lambda p, enc: SimpleNamespace(viable_when_healed=True),
            ),
        ):
            assert rr._planned_trainee_index() == 1
        context.campaign_training_targets = {}
        assert rr._planned_trainee_index() is None  # no plan, no opinion
    finally:
        context.campaign_training_targets = {}


# --- trainer preparation: the ceiling is every member's target (supervised run 8: Torchic Lv8 -> Lv13 while the rest stayed at Lv3-6) ---


def test_a_trainer_preparation_blocks_the_member_at_the_ceiling_and_leads_with_a_trainee():
    from modules.nuzlocke.campaign_controller import CampaignController
    from modules.nuzlocke.identity import PokemonIdentity
    from modules.nuzlocke.training_targets import blocked_party_indices, desired_trainee_index

    def mon(name, level, hp=20, egg=False):
        return SimpleNamespace(nickname=name, name=name, level=level, current_hp=hp, is_egg=egg)

    party = [mon("Wurmple", 3), mon("Torchic", 12), mon("Zigzagoon", 4), mon("Shroomish", 6), mon("Egg", 1, egg=True)]
    saved = (context.campaign_training_targets, context.campaign_training_plan)
    try:
        with patch("modules.pokemon_party.get_party", lambda: party), patch.object(
            PokemonIdentity, "from_pokemon", staticmethod(lambda pokemon: pokemon.name)
        ), patch("modules.nuzlocke.campaign_controller.print_always", lambda message: None), patch(
            "modules.nuzlocke.campaign_controller._party_level_band",
            lambda: 20,  # a band wide enough not to bind: this test is about the ceiling
        ):
            CampaignController._publish_trainer_preparation_targets(None, "complete_petalburg_woods", 9)
        targets = context.campaign_training_targets
        assert targets == {"Wurmple": 9, "Torchic": 9, "Zigzagoon": 9, "Shroomish": 9}  # the egg gets none
        assert blocked_party_indices(party, targets, identity_of=lambda pokemon: pokemon.name) == (1,)  # only Torchic
        viable = lambda pokemon, encounters: SimpleNamespace(viable_when_healed=pokemon.name != "Wurmple")  # noqa: E731
        lead = desired_trainee_index(party, targets, [], identity_of=lambda pokemon: pokemon.name, health=viable)
        assert (
            lead == 2
        )  # Zigzagoon (deficit 5) beats Shroomish (deficit 3); Wurmple is not viable alone; Torchic is never chosen
    finally:
        context.campaign_training_targets, context.campaign_training_plan = saved


def test_a_failure_publishing_trainer_targets_leaves_none_and_never_raises():
    from modules.nuzlocke.campaign_controller import CampaignController

    def broken():
        raise RuntimeError("unreadable party")

    saved = context.campaign_training_targets
    try:
        with patch("modules.pokemon_party.get_party", broken), patch(
            "modules.nuzlocke.campaign_controller.print_always", lambda message: None
        ):
            CampaignController._publish_trainer_preparation_targets(None, "objective", 9)
        assert not context.campaign_training_targets
    finally:
        context.campaign_training_targets = saved


def test_the_level_band_holds_every_target_to_the_weakest_member_plus_the_band():
    from modules.nuzlocke.campaign_controller import CampaignController
    from modules.nuzlocke.identity import PokemonIdentity

    def mon(name, level):
        return SimpleNamespace(nickname=name, name=name, level=level, current_hp=20, is_egg=False)

    party = [mon("Torchic", 12), mon("Wurmple", 3)]
    saved = (context.campaign_training_targets, context.campaign_training_plan)
    try:
        with patch("modules.pokemon_party.get_party", lambda: party), patch.object(
            PokemonIdentity, "from_pokemon", staticmethod(lambda pokemon: pokemon.name)
        ), patch("modules.nuzlocke.campaign_controller.print_always", lambda message: None), patch(
            "modules.nuzlocke.campaign_controller._party_level_band", lambda: 4
        ):
            CampaignController._publish_trainer_preparation_targets(None, "complete_petalburg_woods", 9)
        assert context.campaign_training_targets == {
            "Torchic": 7,
            "Wurmple": 7,
        }  # Torchic (12) is past it: blocked, Wurmple trains
    finally:
        context.campaign_training_targets, context.campaign_training_plan = saved
