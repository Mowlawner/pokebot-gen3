"""A member poisoned while a capability is mounted forces a readiness check at once (live run 68: 10 to 2 HP with Antidotes in the bag)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.nuzlocke import campaign_controller as cc
from modules.nuzlocke.campaign_controller import CampaignController, CampaignControllerStatus

MODULE = "modules.nuzlocke.campaign_controller"


def member(personality, hp=20, poisoned=False):
    return SimpleNamespace(personality_value=personality, current_hp=hp, is_egg=False, poisoned=poisoned)


def controller(phase="CAMPAIGN", loop=True):
    instance = object.__new__(CampaignController)
    instance._execution_phase = phase
    instance._tactical_loop = object() if loop else None
    instance._tactical_loop_objective_id = "obj"
    instance.status = CampaignControllerStatus.READY
    instance.transition_reason = ""
    instance._refresh_required = False
    instance._refresh_required_reason = None
    instance.current_objective_id = "obj"
    return instance


def watch(instance, party, steps=None):
    with (
        patch("modules.pokemon_party.get_party", return_value=party),
        patch(
            "modules.battle_strategies._util.BattleStrategyUtil.is_poisoned",
            side_effect=lambda pokemon: pokemon.poisoned,
        ),
        patch(f"{MODULE}.print_always"),
    ):
        for _ in range(steps or CampaignController._POISON_WATCH_EVERY_STEPS):
            instance._watch_for_new_poison()


def test_a_new_poisoning_under_a_mounted_loop_requests_a_readiness_refresh():
    instance = controller()
    watch(instance, [member(1), member(2, poisoned=True)])
    assert instance._refresh_required and instance._refresh_required_reason == "poison_noticed"
    assert instance._tactical_loop is not None  # a travel loop stays mounted; readiness decides whether to interrupt it


def test_preparation_drops_its_nested_loop_like_a_low_health_wild_battle_does():
    instance = controller(phase="PREPARATION")
    watch(instance, [member(1, poisoned=True)])
    assert instance._tactical_loop is None and instance._execution_phase == "CAMPAIGN"
    assert instance._refresh_required_reason == "poison_noticed"


def test_the_same_poisoned_member_does_not_re_trigger_every_poll():
    instance = controller()
    party = [member(1, poisoned=True)]
    watch(instance, party)
    instance._refresh_required = False
    watch(instance, party)
    assert instance._refresh_required is False


def test_a_cured_member_poisoned_again_triggers_again():
    instance = controller()
    watch(instance, [member(1, poisoned=True)])
    watch(instance, [member(1, poisoned=False)])  # cured: the watch forgets it
    instance._refresh_required = False
    watch(instance, [member(1, poisoned=True)])
    assert instance._refresh_required is True


def test_nothing_happens_before_the_poll_interval():
    instance = controller()
    watch(instance, [member(1, poisoned=True)], steps=CampaignController._POISON_WATCH_EVERY_STEPS - 1)
    assert instance._refresh_required is False


def test_recovery_phases_and_an_unmounted_controller_are_left_alone():
    for instance in (controller(phase="RECOVERY"), controller(phase="RECOVERY_WAIT"), controller(loop=False)):
        watch(instance, [member(1, poisoned=True)])
        assert instance._refresh_required is False


def test_a_fainted_poisoned_member_is_not_a_reason():
    instance = controller()
    watch(instance, [member(1, hp=0, poisoned=True)])
    assert instance._refresh_required is False
