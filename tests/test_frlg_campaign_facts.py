"""FireRed and LeafGreen campaign facts: the names read are real, each boundary follows the script that sets it, and the controller's causal chain is the game's own."""

import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.game_profile import EMERALD, FIRERED, LEAFGREEN
from modules.nuzlocke import campaign_controller
from modules.nuzlocke.campaign_observation_names import (
    FRLG_FLAGS,
    FRLG_VARIABLES,
    RSE_FLAGS,
    RSE_VARIABLES,
    game_family,
    names_for,
)
from modules.nuzlocke.campaign_state import CampaignFacts, Fact, FactStatus, derive_campaign_facts
from modules.nuzlocke.snapshots import (
    CampaignObservationLifecycle,
    CampaignObservationSnapshot,
    NamedFlag,
    NamedVariable,
)

DATA = Path(__file__).resolve().parent.parent / "modules" / "data"


def compiled_names(path: Path) -> set[str]:
    return set(re.findall(r"^\d+ (\w+)$", path.read_text(), re.MULTILINE))


def test_every_frlg_name_the_observation_reads_exists_in_the_compiled_lists():
    """An unknown name reads as False (flags) or -1 (variables) with no error, so a typo would mean 'never set' for the whole run."""

    assert set(FRLG_FLAGS) <= compiled_names(DATA / "event_flags" / "frlg.txt")
    assert set(FRLG_VARIABLES) <= compiled_names(DATA / "event_vars" / "frlg.txt")


def test_the_rse_names_are_unchanged_and_the_families_resolve():
    assert (
        RSE_FLAGS[0] == "SET_WALL_CLOCK" and "DEFEATED_RUSTBORO_GYM" in RSE_FLAGS and "BIRCH_LAB_STATE" in RSE_VARIABLES
    )
    assert names_for("frlg") == (FRLG_FLAGS, FRLG_VARIABLES) and names_for("rse") == (RSE_FLAGS, RSE_VARIABLES)
    assert (
        game_family(SimpleNamespace(is_frlg=True)) == "frlg"
        and game_family(SimpleNamespace(is_frlg=False)) == "rse"
        and game_family(None) == "rse"
    )


def snapshot(flags=(), variables=(), *, available=True, text_speed=2, balls=5):
    """What the live observation holds: every name in the game's lists, with the value it has (flags default to clear and variables to 0)."""

    set_flags = set(flags)
    given = dict(variables)
    observation = CampaignObservationSnapshot(
        tuple(NamedFlag(name, name in set_flags) for name in FRLG_FLAGS),
        tuple(NamedVariable(name, given.get(name, 0)) for name in FRLG_VARIABLES),
        text_speed,
        available,
        CampaignObservationLifecycle.ACTIVE if available else CampaignObservationLifecycle.UNAVAILABLE,
        None,
        "frlg",
    )
    inventory = SimpleNamespace(poke_balls=(SimpleNamespace(name="Poké Ball", quantity=balls),) if balls else ())
    return SimpleNamespace(
        campaign_observation=observation,
        progression=SimpleNamespace(badges=()),
        game_state_available=True,
        party_available=True,
        party=(),
    ), Fact.known(inventory)


def facts(flags=(), variables=(), **kwargs) -> CampaignFacts:
    snap, inventory = snapshot(flags, variables, **kwargs)
    return derive_campaign_facts(snap, inventory, Fact.unknown())


LAB = "MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB"


def known(fact):
    assert fact.status is FactStatus.KNOWN, fact
    return fact.value


def test_the_starter_is_not_obtained_until_the_rival_has_taken_his():
    """FLAG_SYS_POKEMON_GET is set before the nickname prompt; the lab variable reaches 3 only after the rival picks."""

    assert known(facts((), {LAB: 0}).starter_obtained) is False
    assert known(facts(("SYS_POKEMON_GET",), {LAB: 2}).starter_obtained) is False  # the prompt is still up
    assert known(facts(("SYS_POKEMON_GET",), {LAB: 3}).starter_obtained) is True


def test_each_story_boundary_follows_its_script():
    assert known(facts(("SYS_POKEMON_GET",), {LAB: 3}).intro_rival_battle_complete) is False
    assert known(facts(("SYS_POKEMON_GET", "BEAT_RIVAL_IN_OAKS_LAB"), {LAB: 3}).intro_rival_battle_complete) is True
    assert known(facts((), {LAB: 4}).intro_rival_battle_complete) is True
    assert known(facts((), {LAB: 4}).oak_parcel_obtained) is False
    assert known(facts((), {LAB: 5, "MAP_SCENE_VIRIDIAN_CITY_MART": 1}).oak_parcel_obtained) is True
    done = facts(("SYS_POKEDEX_GET",), {LAB: 6, "MAP_SCENE_VIRIDIAN_CITY_OLD_MAN": 1})
    assert (
        known(done.pokedex_received) is True
        and known(done.pokeballs_received) is True
        and known(done.nuzlocke_started) is True
    )
    assert (
        known(done.viridian_old_man_tutorial_complete) is False
    )  # the old man is standing by the road, the tutorial still to come
    assert known(facts((), {"MAP_SCENE_VIRIDIAN_CITY_OLD_MAN": 2}).viridian_old_man_tutorial_complete) is True
    assert (
        known(facts(("BADGE01_GET",), {}).first_badge_obtained) is True
        and known(facts((), {}).first_badge_obtained) is False
    )
    assert (
        known(facts(("BADGE02_GET",), {}).second_badge_obtained) is True
        and known(facts(("BADGE01_GET",), {}).second_badge_obtained) is False
    )


def test_the_pokedex_scene_alone_sets_the_flag_before_the_lab_variable_finishes():
    mid_scene = facts(("SYS_POKEDEX_GET",), {LAB: 5})
    assert known(mid_scene.pokedex_received) is True and known(mid_scene.pokeballs_received) is False


def test_facts_of_the_hoenn_story_stay_unavailable_and_there_is_no_clock_to_set():
    result = facts((), {LAB: 3})
    for name in (
        "rival_met",
        "birch_rescued",
        "visited_petalburg",
        "visited_rustboro",
        "petalburg_wally_scene_complete",
        "devon_goods_stolen",
        "surf_available",
    ):
        assert result[name].status is FactStatus.UNAVAILABLE, name
    assert known(result.wall_clock_set) is True and known(result.new_game_setup_complete) is True
    assert result.battle_style_set.status is FactStatus.UNKNOWN  # nothing in this observation says whether Set is on


def test_a_run_that_has_not_started_reads_as_unavailable_not_false():
    result = facts((), {}, available=False)
    for name in (
        "starter_obtained",
        "oak_parcel_obtained",
        "pokedex_received",
        "first_badge_obtained",
        "new_game_setup_complete",
    ):
        assert result[name].status is FactStatus.UNAVAILABLE, name


def test_pokeballs_are_counted_from_the_bag():
    assert known(facts((), {LAB: 6}, balls=5).pokeballs_available) is True
    assert known(facts((), {LAB: 6}, balls=0).pokeballs_available) is False


def test_an_observation_without_a_family_keeps_the_default_every_older_fixture_has():
    assert (
        CampaignObservationSnapshot().game_family is None
    )  # and ``derive_campaign_facts`` then takes the Emerald path


@pytest.mark.parametrize("profile", [FIRERED, LEAFGREEN])
def test_the_controller_uses_the_games_own_causal_chain(profile):
    with patch("modules.nuzlocke.game_data.active_profile", lambda: profile):
        monotonic, confirmation, prerequisites = campaign_controller._campaign_fact_tables()
    assert "first_badge_obtained" in monotonic and "oak_parcel_obtained" in monotonic
    assert prerequisites["first_badge_obtained"] == ("viridian_old_man_tutorial_complete",)
    assert prerequisites["second_badge_obtained"] == ("first_badge_obtained",) and "second_badge_obtained" in monotonic
    assert "visited_rustboro" not in monotonic and "birch_rescued" not in str(prerequisites)
    assert confirmation <= set(monotonic)
    for name, needs in prerequisites.items():
        assert name in monotonic and all(need in monotonic for need in needs)


def test_emerald_keeps_its_chain():
    with patch("modules.nuzlocke.game_data.active_profile", lambda: EMERALD):
        monotonic, _confirmation, prerequisites = campaign_controller._campaign_fact_tables()
    assert monotonic is campaign_controller._MONOTONIC_CAMPAIGN_FACTS and prerequisites["first_badge_obtained"] == (
        "visited_rustboro",
    )


def test_history_authorization_waits_for_facts_the_game_has():
    from modules.nuzlocke.runtime import NuzlockeRuntime

    result = facts(("SYS_POKEMON_GET", "SYS_POKEDEX_GET"), {LAB: 6})
    assert (
        NuzlockeRuntime._campaign_observation_is_complete(result) is True
    )  # rival_met and birch_rescued do not exist in this game
    assert NuzlockeRuntime._campaign_observation_is_complete(facts((), {}, available=False)) is False


def test_the_set_battle_style_and_fast_text_are_read_from_the_observation():
    snap, inventory = snapshot((), {LAB: 6})
    for style, speed, expect in ((True, 2, True), (False, 2, False), (True, 1, False)):
        observation = CampaignObservationSnapshot(
            snap.campaign_observation.flags,
            snap.campaign_observation.variables,
            speed,
            True,
            CampaignObservationLifecycle.ACTIVE,
            style,
            "frlg",
        )
        snap2 = SimpleNamespace(**{**snap.__dict__, "campaign_observation": observation})
        result = derive_campaign_facts(snap2, inventory, Fact.unknown(), require_set_battle_style=True)
        assert result.battle_style_set.value is style and result.text_speed_fast.value is expect
        assert derive_campaign_facts(snap2, inventory, Fact.unknown()).text_speed_fast.value is (
            speed == 2
        )  # without the rule: the speed alone
