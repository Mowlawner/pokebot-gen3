"""FireRed and LeafGreen's ordered first-badge objective list (the counterpart of ``initial_emerald_campaign``).

Every objective's completion is a registered campaign fact read from the ROM's flags and variables (``frlg_campaign_facts``); the prerequisites are the facts
that open the scene (``docs/frlg-port-audit.md``, section 2). The executor of each ``execution_id`` is ``frlg_scenes.frlg_campaign_capability``, and an
objective whose executor is not written raises ``UnsupportedGameError`` when mounted.

Restocking is not in this list: ``restock_pokeballs_objective`` and the recovery restock are dynamic tasks the controller adds when the reserve is low,
exactly as in Hoenn.
"""

from __future__ import annotations

from modules.goals import FRLG_LAB_RIVAL_TRIGGER_ID, ActivateTrigger
from modules.map_data import MapFRLG

from .campaign_objectives import (
    CampaignObjective,
    EncounterPolicy,
    ReadinessImportance,
    ResourceObjective,
    campaign_fact,
    game_bosses,
    party_has_usable_pokemon,
    party_meets_level_target,
)


def initial_frlg_campaign() -> tuple[CampaignObjective, ...]:
    """The ordered FireRed/LeafGreen slice: new game, starter, lab rival, parcel, Pokédex, the old man's tutorial, preparation and Brock."""

    brock, misty = game_bosses()[:2]
    return (
        CampaignObjective(
            objective_id="complete_new_game_setup",
            description="Complete the introductory name and gender setup",
            prerequisites=(),
            completion=campaign_fact("new_game_setup_complete"),
            execution_id="new_game_setup",
        ),
        CampaignObjective(
            objective_id="obtain_starter",
            description="Obtain the starter Pokémon from Professor Oak",
            prerequisites=(campaign_fact("new_game_setup_complete"),),
            completion=campaign_fact("starter_obtained"),
            execution_id="obtain_starter",
        ),
        CampaignObjective(
            objective_id="complete_intro_rival",
            description="Complete the rival battle in Oak's Lab",
            prerequisites=(campaign_fact("starter_obtained"), party_has_usable_pokemon()),
            completion=campaign_fact("intro_rival_battle_complete"),
            execution_id="intro_rival",
            tactical_target=ActivateTrigger(
                FRLG_LAB_RIVAL_TRIGGER_ID
            ),  # Kanto's own goal id: Hoenn's ``introductory_rival`` is bound to Route 103's checkpoint
            resource_policy=ResourceObjective(
                "complete_intro_rival",
                readiness=ReadinessImportance.IMPORTANT,
                encounters=EncounterPolicy.PRESERVE,
                mandatory_battle=True,
                losing_is_acceptable=True,
            ),
            destination=MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB.value,
        ),
        CampaignObjective(
            objective_id="obtain_oaks_parcel",
            description="Collect Oak's Parcel from the Viridian Mart",
            prerequisites=(campaign_fact("intro_rival_battle_complete"),),
            completion=campaign_fact("oak_parcel_obtained"),
            execution_id="obtain_oaks_parcel",
            destination=MapFRLG.VIRIDIAN_CITY_MART.value,
        ),
        CampaignObjective(
            objective_id="receive_pokedex",
            description="Deliver the parcel and receive the Pokédex and Poké Balls",
            prerequisites=(campaign_fact("oak_parcel_obtained"),),
            completion=campaign_fact("pokedex_received"),
            execution_id="receive_pokedex",
            destination=MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB.value,
        ),
        CampaignObjective(
            objective_id="complete_viridian_old_man",
            description="Watch the old man's catching tutorial in Viridian City",
            prerequisites=(campaign_fact("pokedex_received"),),
            completion=campaign_fact("viridian_old_man_tutorial_complete"),
            execution_id="complete_viridian_old_man",
            destination=MapFRLG.VIRIDIAN_CITY.value,
        ),
        CampaignObjective(
            objective_id="prepare_brock",
            description="Prepare the living party for Brock",
            prerequisites=(campaign_fact("viridian_old_man_tutorial_complete"),),
            completion=party_meets_level_target(
                brock.preparation_level,
                satisfied_by_fact="first_badge_obtained",
                accepted_objective="prepare_brock",
            ),
            execution_id="prepare_brock",
            destination=MapFRLG.VIRIDIAN_FOREST.value,
        ),
        CampaignObjective(
            objective_id="defeat_brock",
            description="Defeat Brock and earn the Boulder Badge",
            prerequisites=(
                party_meets_level_target(brock.preparation_level, accepted_objective="prepare_brock"),
                campaign_fact("viridian_old_man_tutorial_complete"),
            ),
            completion=campaign_fact("first_badge_obtained"),
            execution_id="defeat_brock",
            destination=MapFRLG.PEWTER_CITY_GYM.value,
            resource_policy=ResourceObjective(
                "defeat_brock",
                readiness=ReadinessImportance.IMPORTANT,
                encounters=EncounterPolicy.PRESERVE,
                mandatory_battle=True,
                minimum_hp_ratio=0.75,
            ),
        ),
        CampaignObjective(
            objective_id="prepare_misty",
            description="Prepare the living party for Misty",
            prerequisites=(campaign_fact("first_badge_obtained"),),
            completion=party_meets_level_target(
                misty.preparation_level,
                satisfied_by_fact="second_badge_obtained",
                accepted_objective="prepare_misty",
            ),
            execution_id="prepare_misty",
            destination=MapFRLG.ROUTE3.value,
        ),
        CampaignObjective(
            objective_id="defeat_misty",
            description="Defeat Misty and earn the Cascade Badge",
            prerequisites=(
                party_meets_level_target(misty.preparation_level, accepted_objective="prepare_misty"),
                campaign_fact("first_badge_obtained"),
            ),
            completion=campaign_fact("second_badge_obtained"),
            execution_id="defeat_misty",
            destination=MapFRLG.CERULEAN_CITY_GYM.value,
            resource_policy=ResourceObjective(
                "defeat_misty",
                readiness=ReadinessImportance.IMPORTANT,
                encounters=EncounterPolicy.PRESERVE,
                mandatory_battle=True,
                minimum_hp_ratio=0.75,
            ),
        ),
    )
