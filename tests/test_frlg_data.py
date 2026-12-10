"""FireRed and LeafGreen's data layer (registry, Center and Mart catalogs) behind ``game_data``; the scene executors do not exist yet and must fail closed."""

from unittest.mock import patch

import pytest

from modules.game_profile import FIRERED, LEAFGREEN, UnsupportedGameError
from modules.map_data import MapFRLG, PokemonCenter
from modules.nuzlocke import frlg_campaign_registry as registry
from modules.nuzlocke import frlg_healing_catalog, frlg_pokeball_catalog, game_data


@pytest.mark.parametrize("profile", [FIRERED, LEAFGREEN])
def test_the_seam_serves_each_kanto_game_its_own_data(profile):
    with patch.object(game_data, "active_profile", lambda: profile):
        boss = game_data.bosses()[0]
        assert (boss.boss_id, boss.objective_id, boss.level_cap, boss.preparation_level, boss.minimum_level) == (
            "brock",
            "defeat_brock",
            14,
            14,
            12,
        )
        assert len(game_data.healing_sources()) == 12 and len(game_data.pokeball_sources()) == 8
        assert (
            game_data.capability_definition("defeat_brock").semantic_target.interaction_id
            == "PewterCity_Gym_EventScript_Brock"
        )
        assert {requirement.requirement_id for requirement in game_data.map_access_requirements()} == {
            "route2:pokedex",
            "route3:first_badge",
        }


@pytest.mark.parametrize("profile", [FIRERED, LEAFGREEN])
def test_an_executor_that_is_not_written_fails_closed_and_the_screen_readers_report_no_screen(profile):
    with patch.object(game_data, "active_profile", lambda: profile):
        with pytest.raises(UnsupportedGameError, match="prepare_brock"):
            next(game_data.campaign_capability("prepare_brock"))  # a generator: the refusal comes when it is mounted
        # the Emerald-typed compatibility readers have no FireRed/LeafGreen counterpart: they report "no such screen is up" (the scene executors read their own)
        screens = game_data.observers(profile)
        assert [
            reader()
            for reader in (
                screens.menu,
                screens.naming,
                screens.confirmation,
                screens.gender_task,
                screens.gender_cursor,
            )
        ] == [None] * 5
        with pytest.raises(UnsupportedGameError):
            game_data.story_rules(profile)


def test_an_unregistered_fact_is_refused_not_guessed():
    with pytest.raises(KeyError):
        registry.evaluate_frlg_fact(object(), "petalburg_wally_scene_complete")  # an Emerald fact has no meaning here


def test_the_shared_pokeball_facts_the_encounter_machinery_reads_are_served_not_refused():
    """An encounter task waits on Poké Balls; refusing those facts crashed the planner the moment the catalog stopped being empty."""

    from types import SimpleNamespace

    facts = {name: object() for name in ("pokeballs_received", "pokeballs_ready", "pokeballs_sufficient")}
    state = SimpleNamespace(campaign_facts=facts)
    for name, value in facts.items():
        assert registry.evaluate_frlg_fact(state, name) is value


def test_the_wild_encounter_catalog_enumerates_the_active_games_own_maps():
    """(group, number) ids collide between Hoenn and Kanto, so the catalog walks MapFRLG on a FireRed ROM (it was empty off Hoenn)."""

    from types import SimpleNamespace

    from modules import map as map_module

    asked = []

    def tables(group, number):
        asked.append((group, number))
        land = [object()] if (group, number) == MapFRLG.ROUTE1.value else []
        return SimpleNamespace(
            land_encounters=land,
            surf_encounters=[],
            rock_smash_encounters=[],
            old_rod_encounters=[],
            good_rod_encounters=[],
            super_rod_encounters=[],
        )

    rom = SimpleNamespace(is_frlg=True, is_rse=False, is_rs=False)
    with patch.object(map_module, "context", SimpleNamespace(rom=rom)), patch.object(
        map_module, "get_wild_encounters_for_map", tables
    ):
        assert map_module.get_maps_with_wild_encounters() == (MapFRLG.ROUTE1.value,)
    assert set(asked) == {member.value for member in MapFRLG}


def test_every_objective_has_a_capability_and_the_boss_objective_is_registered():
    ids = {definition.objective_id for definition in registry.FRLG_CAPABILITY_DEFINITIONS}
    assert registry.FRLG_BOSSES[0].objective_id in ids and "prepare_brock" in ids
    assert {item.completion_fact for item in registry.FRLG_OBJECTIVES}.issuperset(
        {"first_badge_obtained", "pokedex_received", "starter_obtained"}
    )


def test_each_center_matches_the_games_own_outdoor_door_and_the_mothers_house_is_the_players():
    centers = {source.outdoor_location for source in frlg_healing_catalog.healing_sources()}
    expected = {
        member.value
        for member in PokemonCenter
        if isinstance(member.value[0], MapFRLG) and member is not PokemonCenter.SaffronCity
    }
    expected.add((MapFRLG.SAFFRON_CITY, (24, 38)))  # the enum has (24, 39); the ROM's warp tile is (24, 38)
    assert expected == centers
    mother = frlg_healing_catalog.HealingSourceFRLG.PALLET_PLAYERS_MOTHER
    assert mother.interior_map is MapFRLG.PALLET_TOWN_PLAYERS_HOUSE_1F and mother.outdoor_location == (
        MapFRLG.PALLET_TOWN,
        (6, 7),
    )
    assert all(
        source.center_pc_approach is None for source in frlg_healing_catalog.healing_sources()
    )  # Emerald's tile is not reused


def test_destination_and_map_lookups_agree():
    viridian = frlg_healing_catalog.HealingSourceFRLG.VIRIDIAN_POKEMON_CENTER
    assert frlg_healing_catalog.healing_source_for_destination(viridian.outdoor_location) is viridian
    assert frlg_healing_catalog.healing_sources_for_map(MapFRLG.VIRIDIAN_CITY) == (viridian,)
    assert frlg_healing_catalog.healing_sources_for_map(MapFRLG.ROUTE2) == ()


def test_mart_clerks_follow_the_source_naming_and_each_mart_has_its_own_map():
    sources = frlg_pokeball_catalog.pokeball_sources()
    assert len({source.interior_map for source in sources}) == len(sources)
    assert all(
        len(source.clerk_symbols) == 1 and source.clerk_symbols[0].endswith("_Mart_EventScript_Clerk")
        for source in sources
    )
