"""FireRed and LeafGreen campaign milestones, bosses and execution contracts for the first-badge slice (pret/pokefirered ``ce6406d8``).

Data only, in the shapes ``emerald_campaign_registry`` uses so the generic campaign code reads both through ``game_data``. Nothing here observes the emulator: the facts
named below (``oak_parcel_obtained``, ``viridian_old_man_tutorial_complete``) are not computed anywhere yet, and ``game_data`` has no capability (scene executor) module
for FireRed or LeafGreen, so the campaign still stops at the first executor it needs. See ``docs/frlg-port-audit.md``, step 4 onward.

Brock (trainer 414) is read from the ROM: Geodude 12 and Onix 14, so the level cap and the preparation level are 14 and nobody should enter below 12.
"""

from __future__ import annotations

from modules.goals import EncounterMode, GoalConstraints, NavigationGoal, SemanticTarget, TrainerMode
from modules.map_data import MapFRLG

from .campaign_access import CampaignAccessRequirement
from .campaign_state import CampaignFacts, CampaignState, Fact, FactStatus
from .campaign_registry_types import (
    EmeraldBossDefinition,
    EmeraldBossProgression,
    EmeraldCapabilityDefinition,
    EmeraldObjectiveDefinition,
)

FRLG_MAP_ACCESS_REQUIREMENTS: tuple[CampaignAccessRequirement, ...] = (
    CampaignAccessRequirement(
        "route2:pokedex",
        MapFRLG.ROUTE2.value,
        required_facts=("pokedex_received",),
        description=(
            "Viridian's road north is closed until Oak's Pokédex scene moves VAR_MAP_SCENE_VIRIDIAN_CITY_OLD_MAN to 1; the old man's catching tutorial then "
            "triggers on the way (it cannot be walked around: the tiles beside him are its triggers)"
        ),
    ),
    CampaignAccessRequirement(
        "route3:first_badge",
        MapFRLG.ROUTE3.value,
        required_badges=("BADGE01_GET",),
        description="Route 3 is deferred until the first gym checkpoint is cleared",
    ),
)

FRLG_BOSSES: tuple[EmeraldBossDefinition, ...] = (
    EmeraldBossDefinition(
        "brock",
        "defeat_brock",
        "Brock",
        14,
        "first_badge_obtained",
        14,
        minimum_level=12,
    ),
    # Misty (trainer LEADER_MISTY, pret/pokefirered ``ce6406d8``): Staryu 18, Starmie 21.
    EmeraldBossDefinition(
        "misty",
        "defeat_misty",
        "Misty",
        21,
        "second_badge_obtained",
        21,
        minimum_level=18,
    ),
)

# (fact, semantic target name): the ordered story milestones of the slice.
FRLG_OBJECTIVES: tuple[EmeraldObjectiveDefinition, ...] = tuple(
    EmeraldObjectiveDefinition(name, name, target)
    for name, target in (
        ("starter_obtained", "starter"),
        ("intro_rival_battle_complete", "lab_rival"),
        ("oak_parcel_obtained", "viridian_mart_parcel"),
        ("pokedex_received", "pokedex"),
        ("viridian_old_man_tutorial_complete", "viridian_old_man"),
        ("first_badge_obtained", "pewter_gym"),
        ("second_badge_obtained", "cerulean_gym"),
    )
)

FRLG_CAPABILITY_DEFINITIONS: tuple[EmeraldCapabilityDefinition, ...] = (
    EmeraldCapabilityDefinition("complete_new_game_setup"),
    EmeraldCapabilityDefinition("obtain_starter"),
    EmeraldCapabilityDefinition(
        "complete_intro_rival",
        semantic_target=SemanticTarget.interaction(
            MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB.value,
            interaction_id="PalletTown_ProfessorOaksLab_EventScript_RivalBattle",
        ),
    ),
    EmeraldCapabilityDefinition(
        "obtain_oaks_parcel",
        semantic_target=SemanticTarget.map(MapFRLG.VIRIDIAN_CITY_MART.value),
    ),
    EmeraldCapabilityDefinition(
        "receive_pokedex",
        semantic_target=SemanticTarget.map(MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB.value),
    ),
    EmeraldCapabilityDefinition(
        "complete_viridian_old_man",
        semantic_target=SemanticTarget.interaction(
            MapFRLG.VIRIDIAN_CITY.value,
            interaction_id="ViridianCity_EventScript_TutorialOldMan",
        ),
    ),
    EmeraldCapabilityDefinition("restock_pokeballs"),
    EmeraldCapabilityDefinition("restock_recovery_items"),
    EmeraldCapabilityDefinition(
        "prepare_brock",
        capability_id="frlg_preparation",
        semantic_target=SemanticTarget.map(MapFRLG.VIRIDIAN_FOREST.value),
        preparation_level=FRLG_BOSSES[0].preparation_level,
    ),
    EmeraldCapabilityDefinition(
        "defeat_brock",
        semantic_target=SemanticTarget.interaction(
            MapFRLG.PEWTER_CITY_GYM.value,
            interaction_id="PewterCity_Gym_EventScript_Brock",
        ),
        readiness_goal=NavigationGoal(
            SemanticTarget.interaction(
                MapFRLG.PEWTER_CITY_GYM.value, interaction_id="PewterCity_Gym_EventScript_Brock"
            ),
            constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID),
            encounter_mode=EncounterMode.AVOID,
        ),
    ),
    EmeraldCapabilityDefinition(
        "prepare_misty",
        capability_id="frlg_preparation",
        semantic_target=SemanticTarget.map(MapFRLG.ROUTE3.value),
        preparation_level=FRLG_BOSSES[1].preparation_level,
    ),
    EmeraldCapabilityDefinition(
        "defeat_misty",
        semantic_target=SemanticTarget.interaction(
            MapFRLG.CERULEAN_CITY_GYM.value,
            interaction_id="CeruleanCity_Gym_EventScript_Misty",
        ),
        readiness_goal=NavigationGoal(
            SemanticTarget.interaction(
                MapFRLG.CERULEAN_CITY_GYM.value, interaction_id="CeruleanCity_Gym_EventScript_Misty"
            ),
            constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID),
            encounter_mode=EncounterMode.AVOID,
        ),
    ),
)

_BOOKKEEPING_FACTS = frozenset({"new_game_setup_complete", "nuzlocke_started"})
# Facts the game-independent encounter machinery reads (an encounter is not executable before Poké Balls are in the bag): they are the shared
# campaign state's own, not FireRed-specific rules, so they are served from it rather than refused.
_SHARED_ENCOUNTER_FACTS = frozenset({"pokeballs_received", "pokeballs_ready", "pokeballs_sufficient"})


def frlg_map_access_requirements() -> tuple[CampaignAccessRequirement, ...]:
    return FRLG_MAP_ACCESS_REQUIREMENTS


def frlg_bosses() -> tuple[EmeraldBossDefinition, ...]:
    return FRLG_BOSSES


def frlg_objectives() -> tuple[EmeraldObjectiveDefinition, ...]:
    return FRLG_OBJECTIVES


def frlg_capability_definition(objective_id: str) -> EmeraldCapabilityDefinition | None:
    return next((item for item in FRLG_CAPABILITY_DEFINITIONS if item.objective_id == objective_id), None)


def evaluate_frlg_fact(state: CampaignState, name: str) -> Fact[bool]:
    """Resolve a registered fact; an unregistered name is refused (no generic flag-name parsing)."""

    if name not in {item.completion_fact for item in FRLG_OBJECTIVES} | _BOOKKEEPING_FACTS | _SHARED_ENCOUNTER_FACTS:
        raise KeyError(f"{name!r} is not a registered FireRed/LeafGreen campaign fact")
    return state.campaign_facts[name]


def active_frlg_boss(facts: CampaignFacts) -> EmeraldBossProgression:
    """The next undefeated boss of the slice, without guessing facts."""

    for boss in FRLG_BOSSES:
        completed: Fact[bool] = facts[boss.completion_fact]
        if completed.status is not FactStatus.KNOWN:
            return EmeraldBossProgression(None, completed.status)
        if not completed.value:
            return EmeraldBossProgression(boss, FactStatus.KNOWN)
    return EmeraldBossProgression(None, FactStatus.KNOWN)
