"""FireRed and LeafGreen's objective list: its order, its facts, the per-game dispatch, and the fresh-start opening."""

from types import SimpleNamespace

import pytest

from modules.nuzlocke import campaign_objectives as objectives
from modules.nuzlocke.campaign_state import CampaignFacts, Fact
from modules.nuzlocke.frlg_campaign_objectives import initial_frlg_campaign
from modules.nuzlocke.snapshots import CampaignObservationLifecycle

ORDER = [
    "complete_new_game_setup",
    "obtain_starter",
    "complete_intro_rival",
    "obtain_oaks_parcel",
    "receive_pokedex",
    "complete_viridian_old_man",
    "prepare_brock",
    "defeat_brock",
    "prepare_misty",
    "defeat_misty",
]


def test_the_slice_runs_in_the_story_order_and_names_a_scene_executor_for_each():
    from modules.nuzlocke import frlg_campaign_registry as registry

    listed = initial_frlg_campaign()
    assert [item.objective_id for item in listed] == ORDER
    assert {item.objective_id for item in listed} <= {
        definition.objective_id for definition in registry.FRLG_CAPABILITY_DEFINITIONS
    }
    # every completion is a registered FireRed/LeafGreen fact or a derived predicate, never an unregistered name
    facts = set(CampaignFacts.__dataclass_fields__)
    for item in listed:
        predicate = item.completion.predicate_id
        if predicate.startswith("campaign_fact:"):
            assert predicate.split(":", 1)[1] in facts


def test_each_objective_waits_for_the_one_before_it():
    listed = {item.objective_id: item for item in initial_frlg_campaign()}
    assert listed[
        "complete_intro_rival"
    ].resource_policy.losing_is_acceptable  # the lab fight may be lost: the run restarts
    assert [p.predicate_id for p in listed["obtain_oaks_parcel"].prerequisites] == [
        "campaign_fact:intro_rival_battle_complete"
    ]
    assert [p.predicate_id for p in listed["receive_pokedex"].prerequisites] == ["campaign_fact:oak_parcel_obtained"]
    assert [p.predicate_id for p in listed["complete_viridian_old_man"].prerequisites] == [
        "campaign_fact:pokedex_received"
    ]


def test_the_active_games_list_is_used(monkeypatch):
    from modules.nuzlocke import game_data
    from modules.game_profile import EMERALD, FIRERED, LEAFGREEN, RUBY

    for profile, expected_first in (
        (FIRERED, "complete_new_game_setup"),
        (LEAFGREEN, "complete_new_game_setup"),
        (EMERALD, "set_text_speed"),
        (RUBY, "set_text_speed"),
    ):
        monkeypatch.setattr(game_data, "active_profile", lambda profile=profile: profile)
        assert objectives.initial_campaign()[0].objective_id == expected_first


def test_a_fresh_start_opens_with_the_first_objective_when_the_game_has_no_text_speed_objective(monkeypatch):
    listed = initial_frlg_campaign()
    state = SimpleNamespace(campaign_lifecycle=CampaignObservationLifecycle.FRESH_START)
    selection = objectives.plan_campaign(state, listed)
    assert selection.objective.objective_id == "complete_new_game_setup"


def test_the_center_map_list_is_the_running_games_not_hoennes(monkeypatch):
    """(3, 1) is Hoenn's Dewford Pokémon Center and Kanto's Viridian City: on a Kanto ROM it must not read as a Center (it filtered every route into Viridian)."""

    from types import SimpleNamespace

    from modules import navigation
    from modules.context import context
    from modules.map_data import MapFRLG

    from unittest.mock import PropertyMock, patch

    with patch.object(type(context), "rom", new_callable=PropertyMock, return_value=SimpleNamespace(is_frlg=True)):
        kanto = navigation._pokemon_center_map_ids()
    assert MapFRLG.VIRIDIAN_CITY.value not in kanto and MapFRLG.VIRIDIAN_CITY_POKEMON_CENTER_1F.value in kanto
    with patch.object(type(context), "rom", new_callable=PropertyMock, return_value=SimpleNamespace(is_frlg=False)):
        hoenn = navigation._pokemon_center_map_ids()
    assert (3, 1) in hoenn  # Dewford's Center, Emerald's own list as before


def test_the_nearest_shop_is_the_running_games_not_emeralds(monkeypatch):
    """Hoenn's Fallarbor Mart is map (5, 0): Kanto's Viridian City house. A FireRed run searched that house for a clerk."""

    from modules.game_profile import EMERALD, FIRERED
    from modules.map_data import MapFRLG
    from modules.nuzlocke import emerald_capabilities, game_data

    monkeypatch.setattr(game_data, "active_profile", lambda: FIRERED)
    source = emerald_capabilities._nearest_pokeball_source(MapFRLG.ROUTE1.value)
    assert source is not None and source.interior_map is MapFRLG.VIRIDIAN_CITY_MART
    assert source.interior_map.value != (5, 0)
    monkeypatch.setattr(game_data, "active_profile", lambda: EMERALD)
    hoenn = emerald_capabilities._nearest_pokeball_source((0, 0))
    assert hoenn is not None and type(hoenn).__name__ == "PokeballSourceRSE"


def test_every_poke_mart_task_the_restock_checks_resolves_on_kanto():
    """An unverified FRLG name raises, and the shop checks swallowed that as "no shop": the restock gave up at an open clerk screen."""

    from modules.game_symbols import TABLES
    from modules.nuzlocke.emerald_capabilities import _POKEMART_LOGICAL_TASK_NAMES

    resolvable = {name for name, alias in TABLES["frlg"].items() if alias.name is not None}
    missing = [name for name in _POKEMART_LOGICAL_TASK_NAMES if name not in TABLES["frlg"]]
    assert missing == [
        "Task_ReturnToMartMenu"
    ]  # Ruby's name for Task_ReturnToShopMenu: not a logical name, and never read through ``native_symbol`` on Kanto
    assert {"Task_ShopMenu", "Task_BuyMenu", "Task_ReturnToShopMenu"} <= resolvable


def test_kantos_mom_is_a_healing_source_and_the_field_message_task_resolves():
    """Both gaps stalled a FireRed recovery in Mom's house: her script was not a known healer, and the unverified field-message task name made every message reader say "no message"."""

    from modules.game_symbols import TABLES
    from modules.nuzlocke.resource_runtime import HealingSourceType, _healing_source_type

    assert _healing_source_type("PalletTown_PlayersHouse_1F_EventScript_Mom") is HealingSourceType.FULL_PARTY_PROVIDER
    assert (
        _healing_source_type("ViridianCity_PokemonCenter_1F_EventScript_Nurse")
        is HealingSourceType.POKEMON_CENTER_NURSE
    )
    assert TABLES["frlg"]["Task_DrawFieldMessage"].name == "Task_DrawFieldMessageBox"


def test_a_two_row_kanto_multichoice_is_a_confirmation_and_a_bigger_menu_is_not():
    """The Center nurse's "Shall I heal your POKéMON?" is a YES/NO ``multichoice``: unrecognised, it stood unanswered for 12 minutes. The PC's main menu is the same task with four rows."""

    from types import SimpleNamespace
    from unittest.mock import PropertyMock, patch

    from modules.context import context
    from modules.nuzlocke import emerald_confirmation as confirmation

    def observe(rows, *, frlg=True, task="Task_MultichoiceMenu_HandleInput"):
        menu = bytes([0, 2, 0, 0, rows - 1])
        with (
            patch.object(type(context), "rom", new_callable=PropertyMock, return_value=SimpleNamespace(is_frlg=frlg)),
            patch.object(confirmation, "get_tasks", lambda: [SimpleNamespace(symbol=task)]),
            patch.object(confirmation, "read_symbol", lambda name, offset=0, size=1: menu[offset : offset + size]),
        ):
            return confirmation.observe_emerald_confirmation()

    yes_no = observe(2)
    assert (
        yes_no is not None
        and yes_no.active
        and yes_no.input_ready
        and yes_no.selected is confirmation.EmeraldConfirmationChoice.YES
    )
    assert observe(4) is None  # the PC main menu
    assert observe(2, frlg=False) is None  # other games read their own yes/no task


def test_each_games_boss_preparation_objective_mounts_the_preparation_capability(monkeypatch):
    """``prepare_brock`` fell through to the scene dispatcher ("executor not written") because the translator only knew the id ``prepare_roxanne``."""

    from modules.game_profile import EMERALD, FIRERED
    from modules.nuzlocke import game_data
    from modules.nuzlocke.campaign_execution import CampaignExecutionAdapter, CampaignExecutionStatus
    from modules.nuzlocke.campaign_objectives import ObjectiveSelection, ObjectiveStatus, initial_emerald_campaign

    for profile, objectives, objective_id in (
        (FIRERED, initial_frlg_campaign(), "prepare_brock"),
        (EMERALD, initial_emerald_campaign(), "prepare_roxanne"),
    ):
        monkeypatch.setattr(game_data, "active_profile", lambda profile=profile: profile)
        objective = next(item for item in objectives if item.objective_id == objective_id)
        result = CampaignExecutionAdapter.translate(ObjectiveSelection(objective, ObjectiveStatus.READY, "test"))
        assert result.status is CampaignExecutionStatus.READY, (objective_id, result.reason)
        assert callable(result.capability) and "preparation capability" in result.reason


def test_viridian_forest_has_recovery_centers_so_preparation_there_can_heal():
    """Preparation in the forest raised "no registered recovery Center is available" on every attempt until the forest was registered."""

    from modules.map_data import MapFRLG, PokemonCenter
    from modules.modes.util.map import pokemon_center_candidates

    assert pokemon_center_candidates(MapFRLG.VIRIDIAN_FOREST) == (PokemonCenter.ViridianCity, PokemonCenter.PewterCity)
    # every map the first-badge slice trains on has a Center candidate
    for map_id in (MapFRLG.ROUTE1, MapFRLG.ROUTE2, MapFRLG.VIRIDIAN_FOREST, MapFRLG.VIRIDIAN_CITY, MapFRLG.PEWTER_CITY):
        assert pokemon_center_candidates(map_id)


def test_the_battle_text_controllers_of_the_optional_switch_prompt_resolve_on_kanto():
    """On Kanto ``native_symbols`` silently returned nothing for them, so a trainer's "is about to use X. Will you change POKéMON?" was never advanced (1,800 frames in Viridian Forest)."""

    from unittest.mock import PropertyMock, patch

    from modules.battle_action_selection import _TRAINER_REPLACEMENT_TEXT_CALLBACKS
    from modules.context import context
    from modules.game_symbols import native_symbols

    class Rom:
        game_code = "BPR"
        revision = 1
        is_frlg = True

    with patch.object(type(context), "rom", new_callable=PropertyMock, return_value=Rom()):
        assert set(native_symbols(_TRAINER_REPLACEMENT_TEXT_CALLBACKS)) == {
            "CompleteOnInactiveTextPrinter",
            "CompleteOnInactiveTextPrinter2",
        }


def test_finish_share_weighs_each_level_slot_not_the_species_top_level(monkeypatch):
    """Pidgey at levels 2 to 5 was judged as if every Pidgey were level 5, so a member that wins the low slots (most of Route 1) read "finishes 0% alone"."""

    from types import SimpleNamespace

    from modules.nuzlocke import training_independence as independence

    pidgey = SimpleNamespace(name="Pidgey")
    slots = [
        SimpleNamespace(species=pidgey, max_level=2, encounter_rate=30),
        SimpleNamespace(species=pidgey, max_level=3, encounter_rate=30),
        SimpleNamespace(species=pidgey, max_level=5, encounter_rate=40),
    ]
    monkeypatch.setattr(independence, "can_finish_wild_fight", lambda member, species, level, **kw: level <= 3)
    assert (
        independence.finish_share(object(), slots) == 0.6
    )  # the level-2 and level-3 slots, not 0% from the level-5 top
    monkeypatch.setattr(independence, "can_finish_wild_fight", lambda member, species, level, **kw: None)
    assert independence.finish_share(object(), slots) is None  # unknown stays unknown
    monkeypatch.setattr(independence, "can_finish_wild_fight", lambda member, species, level, **kw: True)
    assert independence.finish_share(object(), []) is None


def test_a_party_member_that_cannot_be_read_makes_the_party_unavailable_instead_of_ending_the_process(monkeypatch):
    """At BATTLE_STARTING a party member's species id can be invalid for a frame: the IndexError ended a live FireRed run from NuzlockeRuntime.update."""

    from types import SimpleNamespace

    from modules.nuzlocke import snapshots

    def unreadable(pokemon):
        raise IndexError("list index out of range")

    monkeypatch.setattr(snapshots, "_pokemon", unreadable)
    assert snapshots._party_snapshots([SimpleNamespace(index=0)]) is None
    assert snapshots._party_snapshots(None) == ()  # no party object: nothing to read, as before
    assert snapshots._party_snapshots([]) == ()


def test_only_a_hurt_or_afflicted_party_is_a_reason_to_heal_before_a_known_trainer():
    """A healthy party facing a not-yet-ready trainer needs experience, which a Center cannot give: that case excludes the trainer instead of raising."""

    from types import SimpleNamespace

    from modules.nuzlocke.resource_runtime import _party_health_or_status_risk

    def member(hp, total=20, status="none", egg=False):
        return SimpleNamespace(
            is_egg=egg, current_hp=hp, total_hp=total, status_condition=SimpleNamespace(value=status)
        )

    assert _party_health_or_status_risk([member(20), member(15)]) is False
    assert _party_health_or_status_risk([member(20), member(9)]) is True  # under half
    assert _party_health_or_status_risk([member(0)]) is True  # fainted
    assert _party_health_or_status_risk([member(20, status="poison")]) is True
    assert _party_health_or_status_risk([member(0, egg=True)]) is False  # an egg is not a member


def test_a_failed_runs_reset_sees_kantos_new_game_begin():
    """After a lost lab rival the reset waited for Birch's speech, never saw Oak's controls guide and held the bot on the new game for good."""

    from types import SimpleNamespace
    from unittest.mock import PropertyMock, patch

    from modules.context import context
    from modules.memory import GameState
    import importlib

    reset = importlib.import_module(
        "modules.modes.util.soft_reset"
    )  # the package re-exports the function under the same name
    scene = importlib.import_module("modules.new_game_scene")  # where the new-game test now lives

    class FakeTask:
        def __init__(self, symbol):
            self.symbol = symbol

        def __str__(self):  # the real ``Task`` prints as its function name, which the Hoenn branch compares
            return self.symbol

    def begun(tasks, *, frlg, state=GameState.UNKNOWN):
        rom = SimpleNamespace(is_frlg=frlg)
        with (
            patch.object(type(context), "rom", new_callable=PropertyMock, return_value=rom),
            patch.object(scene, "get_game_state", lambda: state),
            patch.object(scene, "get_tasks", lambda: [FakeTask(name) for name in tasks]),
            patch("modules.nuzlocke.frlg_opening_observation.get_tasks", lambda: [FakeTask(name) for name in tasks]),
        ):
            return reset._new_game_has_begun()

    assert begun(["Task_ControlsGuide_HandleInput"], frlg=True)
    assert begun(["Task_PikachuIntro_LoadPage1"], frlg=True)
    assert begun(["Task_OakSpeech_Init"], frlg=True)
    assert begun([], frlg=True, state=GameState.NAMING_SCREEN)
    assert not begun(["Task_WeatherMain"], frlg=True)
    assert begun(["Task_NewGameBirchSpeech_Init"], frlg=False)  # Hoenn unchanged
    assert not begun(["Task_ControlsGuide_HandleInput"], frlg=False)


def test_closing_the_field_recovery_menus_answers_the_item_use_message_and_waits_for_the_slower_game(monkeypatch):
    """FireRed stands in an unknown state after a medicine until a button answers its result message, and rebuilds the Start menu later than Emerald does."""

    from types import SimpleNamespace

    from modules.memory import GameState
    from modules.nuzlocke import resource_runtime as rr

    script = {"frame": 0}
    presses = []

    def state():
        # the Bag never appears; after the message is answered the field returns and the Start menu is rebuilt 100 frames later
        if not presses:
            return GameState.UNKNOWN
        return GameState.OVERWORLD

    # the Start menu appears at frame 230 and closes on the first B pressed after that
    start_menu_open = (
        lambda: bool(presses) and script["frame"] > 230 and not any(frame > 230 for frame, _button in presses)
    )

    monkeypatch.setattr(rr, "get_game_state", state)
    monkeypatch.setattr(rr, "task_is_active", lambda name: start_menu_open() and name == "Task_StartMenuHandleInput")
    monkeypatch.setattr(
        rr, "_press_field_recovery_button_fresh", lambda button: presses.append((script["frame"], button))
    )
    monkeypatch.setattr(rr, "parse_start_menu", lambda: {"open": False}, raising=False)
    import modules.game_symbols as symbols

    monkeypatch.setattr(
        symbols,
        "native_symbol",
        lambda name: {
            "Task_BagMenu_HandleInput": "Task_BagMenu_HandleInput",
            "Task_ShowStartMenu": "Task_StartMenuHandleInput",
        }[name],
    )

    generator = rr._close_field_recovery_menus("Antidote")
    frames = 0
    try:
        while True:
            next(generator)
            script["frame"] += 1
            frames += 1
            if frames > 1000:
                break
    except StopIteration:
        pass
    except RuntimeError:
        raise AssertionError("the menus were not closed")
    assert presses and presses[0][1] == "B" and presses[0][0] < 12  # the message is answered at once
    assert 230 < frames <= 360  # it waited past Emerald's 180-frame budget for the Start menu and closed it


def test_every_map_on_the_second_badge_slice_has_a_recovery_center_candidate():
    """Round 16 (FireRed): preparation in Mt. Moon B2F raised "no registered recovery Center" 1,105 times until the no-progress detector stopped the run."""

    from modules.map_data import MapFRLG, MapRSE
    from modules.modes.util.map import pokemon_center_candidates

    kanto = (
        MapFRLG.ROUTE3,
        MapFRLG.MT_MOON_1F,
        MapFRLG.MT_MOON_B1F,
        MapFRLG.MT_MOON_B2F,
        MapFRLG.ROUTE4,
        MapFRLG.CERULEAN_CITY,
        MapFRLG.CERULEAN_CITY_GYM,
        MapFRLG.ROUTE24,
        MapFRLG.ROUTE25,
        MapFRLG.ROUTE5,
    )
    hoenn = (
        MapRSE.ROUTE104,
        MapRSE.ROUTE105,
        MapRSE.ROUTE106,
        MapRSE.DEWFORD_TOWN,
        MapRSE.DEWFORD_TOWN_GYM,
        MapRSE.ROUTE109,
    )
    for map_id in kanto + hoenn:
        assert pokemon_center_candidates(map_id), map_id
