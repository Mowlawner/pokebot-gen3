import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules.modes.opening import OpeningSequenceState
from modules.memory import GameState
from modules.nuzlocke.emerald_capabilities import (
    EmeraldCampaignAction,
    EmeraldCampaignObservation,
    choose_emerald_campaign_action,
    choose_emerald_observation_action,
    observation_driven_emerald_campaign,
    _observed_exit_goal,
    _observed_interaction_goal,
    _observed_local_destination_goal,
    _semantic_target_for_objective,
)
from modules.goals import (
    ActivateTrigger,
    GoalConstraints,
    NavigationGoal,
    SemanticTarget,
    SemanticTargetKind,
    TrainerMode,
)
from modules.map_path import Direction
from modules.map_data import MapRSE
from modules.interaction_state import InteractionPhase, InteractionType
from modules.overworld import (
    MapConnectionObservation,
    OverworldObservation,
    OverworldObservationResult,
    OverworldObservationStatus,
    TileObservation,
    TriggerObservation,
    WarpObservation,
)
from modules.navigation import NavigationError, TransitionRelevance, classify_transition_relevance
from modules.world_navigation import WorldEdge, WorldMapGraph
from modules.nuzlocke.emerald_confirmation import (
    EmeraldConfirmationChoice,
    EmeraldConfirmationContext,
    EmeraldConfirmationObservation,
)
from modules.nuzlocke.emerald_observation import EmeraldObservation
from modules.nuzlocke.emerald_menu_observation import (
    EmeraldMainMenuItem,
    EmeraldMenuKind,
    EmeraldMenuObservation,
    EmeraldOptionsItem,
)


class EmeraldCampaignCapabilityTests(unittest.TestCase):
    def observation(
        self, state, *, fast=False, setup=False, dialogue=False, gender_task=None, rom_owned_movement=False
    ):
        return EmeraldCampaignObservation(
            state,
            text_speed_fast=fast,
            new_game_setup_complete=setup,
            dialogue_waiting=dialogue,
            gender_task=gender_task,
            rom_owned_movement=rom_owned_movement,
        )

    def test_options_with_fast_text_speed_exits_without_opening_flow_state(self):
        action = choose_emerald_campaign_action(self.observation(OpeningSequenceState.OPTIONS_MENU, fast=True))
        self.assertIs(action, EmeraldCampaignAction.EXIT_OPTIONS)

    def test_main_menu_with_fast_text_speed_starts_new_game(self):
        action = choose_emerald_campaign_action(self.observation(OpeningSequenceState.MAIN_MENU, fast=True))
        self.assertIs(action, EmeraldCampaignAction.START_NEW_GAME)

    def test_main_menu_without_fast_text_speed_enters_options(self):
        action = choose_emerald_campaign_action(self.observation(OpeningSequenceState.MAIN_MENU))
        self.assertIs(action, EmeraldCampaignAction.ENTER_OPTIONS)

    def test_actionable_menu_precedes_rom_owned_movement_yield(self):
        action = choose_emerald_campaign_action(
            self.observation(
                OpeningSequenceState.MAIN_MENU,
                rom_owned_movement=True,
            )
        )
        self.assertIs(action, EmeraldCampaignAction.ENTER_OPTIONS)

    def test_main_menu_input_remains_actionable_when_avatar_is_uncontrollable(self):
        with (
            patch("modules.nuzlocke.emerald_capabilities.player_avatar_is_controllable", return_value=False),
            patch("modules.nuzlocke.emerald_capabilities.get_tasks", return_value=(SimpleNamespace(),)),
        ):
            action = choose_emerald_campaign_action(self.observation(OpeningSequenceState.MAIN_MENU, fast=False))
        self.assertIs(action, EmeraldCampaignAction.ENTER_OPTIONS)

    def test_immediate_states_take_priority_over_campaign_menu_action(self):
        dialogue = choose_emerald_campaign_action(
            self.observation(OpeningSequenceState.MAIN_MENU, fast=True, dialogue=True)
        )
        gender = choose_emerald_campaign_action(
            self.observation(
                OpeningSequenceState.MAIN_MENU,
                fast=True,
                gender_task="Task_NewGameBirchSpeech_ChooseGender",
            )
        )
        self.assertIs(dialogue, EmeraldCampaignAction.ADVANCE_DIALOGUE)
        self.assertIs(gender, EmeraldCampaignAction.CHOOSE_GENDER)

    def test_rom_owned_movement_yields_before_navigation(self):
        action = choose_emerald_campaign_action(
            self.observation(OpeningSequenceState.SCRIPTED_INTRO, rom_owned_movement=True)
        )
        self.assertIs(action, EmeraldCampaignAction.WAIT)

    def test_rom_owned_movement_still_advances_actionable_dialogue(self):
        action = choose_emerald_campaign_action(
            self.observation(
                OpeningSequenceState.SCRIPTED_INTRO,
                dialogue=True,
                rom_owned_movement=True,
            )
        )
        self.assertIs(action, EmeraldCampaignAction.ADVANCE_DIALOGUE)

    def test_inactive_rom_movement_preserves_overworld_navigation(self):
        with (
            patch("modules.nuzlocke.emerald_capabilities.get_game_state", return_value=GameState.OVERWORLD),
            patch("modules.nuzlocke.emerald_capabilities.player_avatar_is_controllable", return_value=True),
        ):
            action = choose_emerald_campaign_action(self.observation(OpeningSequenceState.SCRIPTED_INTRO))
        self.assertIs(action, EmeraldCampaignAction.ADVANCE_OBSERVED_OVERWORLD)

    def test_rom_owned_movement_does_not_plan_or_issue_input(self):
        emulator = SimpleNamespace(press_button=Mock())
        fake_context = SimpleNamespace(emulator=emulator, config=SimpleNamespace())
        observation = self.observation(OpeningSequenceState.SCRIPTED_INTRO, rom_owned_movement=True)
        with (
            patch("modules.nuzlocke.emerald_capabilities.context", fake_context),
            patch("modules.nuzlocke.emerald_capabilities._campaign_observation", return_value=observation),
            patch("modules.nuzlocke.emerald_capabilities.perceive_overworld") as perceive_overworld,
            patch("modules.nuzlocke.emerald_capabilities._observed_exit_goal") as observed_exit_goal,
        ):
            campaign = observation_driven_emerald_campaign()
            next(campaign)

        perceive_overworld.assert_not_called()
        observed_exit_goal.assert_not_called()
        emulator.press_button.assert_not_called()

    def test_observed_ui_interrupt_abandons_overworld_transaction(self):
        from modules.nuzlocke.emerald_capabilities import observation_driven_overworld_progression

        with patch("modules.nuzlocke.emerald_capabilities.perceive_overworld") as perceive_overworld:
            progression = observation_driven_overworld_progression(lambda: True)
            next(progression)

        perceive_overworld.assert_not_called()

    def test_unavailable_overworld_result_yields_without_unwinding_navigation(self):
        from modules.nuzlocke.emerald_capabilities import observation_driven_overworld_progression

        unavailable = OverworldObservationResult(
            OverworldObservationStatus.UNAVAILABLE,
            reason="player_avatar_unavailable",
        )
        with patch(
            "modules.nuzlocke.emerald_capabilities.perceive_overworld",
            return_value=unavailable,
        ) as perceive_overworld:
            progression = observation_driven_overworld_progression()
            next(progression)
            next(progression)

        self.assertEqual(perceive_overworld.call_count, 2)

    def test_initial_overworld_observation_is_reused_for_first_navigation_step(self):
        from modules.nuzlocke.emerald_capabilities import observation_driven_overworld_progression

        world = OverworldObservation(
            (2, 0),
            (1, 1),
            Direction.East,
            True,
            (),
            (),
            (),
            (),
        )
        wrapped = OverworldObservationResult(OverworldObservationStatus.VALID, observation=world)
        with patch(
            "modules.nuzlocke.emerald_capabilities.perceive_overworld",
            side_effect=AssertionError("the initial frame observation should be reused"),
        ):
            progression = observation_driven_overworld_progression(initial_observation=wrapped)
            next(progression)

    def test_map_change_eviction_closes_cached_tactical_loop(self):
        from modules.nuzlocke.emerald_capabilities import observation_driven_overworld_progression

        cached_loop = Mock()
        current = OverworldObservation((2, 0), (1, 1), Direction.East, True, (), (), (), ())
        cache = {"overworld": ((None, (1, 0)), cached_loop)}
        with (
            patch("modules.nuzlocke.emerald_capabilities.perceive_overworld", return_value=current),
            patch("modules.nuzlocke.emerald_capabilities._observed_exit_goal", return_value=None),
        ):
            next(observation_driven_overworld_progression(execution_cache=cache))

        cached_loop.close.assert_called_once_with()
        self.assertNotIn("overworld", cache)

    def test_transient_destination_coordinate_preserves_transition_ownership(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        source_map = (1, 1)
        destination_map = (1, 0)
        transition = MapConnectionObservation(
            (source_map, (19, 0)),
            (destination_map, (19, 59)),
            required_facing=capabilities.Direction.North,
        )
        transient = OverworldObservation(destination_map, (19, -1), capabilities.Direction.North, True, (), (), (), ())
        arrived = OverworldObservation(
            destination_map,
            (19, 59),
            capabilities.Direction.North,
            True,
            (TileObservation((destination_map, (19, 59)), False, frozenset(capabilities.Direction)),),
            (),
            (),
            (),
        )
        cache = {"navigation_progress": {"pending_transition": transition}}
        with (
            patch.object(capabilities, "perceive_overworld", side_effect=(transient, arrived)),
            patch.object(capabilities, "GoalAwareNavigator"),
        ):
            progression = capabilities.observation_driven_overworld_progression(
                semantic_target=SemanticTarget.map(destination_map), execution_cache=cache
            )
            next(progression)
            self.assertIs(cache["navigation_progress"]["pending_transition"], transition)
            next(progression)

        self.assertNotIn("pending_transition", cache["navigation_progress"])
        self.assertIs(cache["navigation_progress"]["previous_transition"], transition)
        self.assertNotIn("settling_observations", cache["navigation_progress"])

    def test_transition_settling_does_not_plan_a_fresh_exit(self):
        from modules.nuzlocke.emerald_capabilities import observation_driven_overworld_progression

        current = OverworldObservation(
            (2, 0),
            (1, 1),
            Direction.East,
            True,
            (),
            (),
            (),
            (),
            transition_in_progress=True,
            transition_signals=frozenset({"task:Task_MapNamePopUpWindow"}),
        )
        with (
            patch("modules.nuzlocke.emerald_capabilities.perceive_overworld", return_value=current),
            patch("modules.nuzlocke.emerald_capabilities._observed_exit_goal") as observed_exit_goal,
        ):
            next(observation_driven_overworld_progression())

        observed_exit_goal.assert_not_called()

    def test_completed_intro_rival_capability_releases_on_rom_flag(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        observation = SimpleNamespace(
            map_id=None,
            dialogue_lifecycle_active=False,
            campaign_facts=(
                ("text_speed_fast", True),
                ("new_game_setup_complete", True),
                ("wall_clock_set", True),
                ("intro_rival_battle_complete", True),
            ),
        )
        with patch.object(capabilities, "_emerald_observation", return_value=observation):
            campaign = capabilities.observation_driven_emerald_campaign("complete_intro_rival")
            with self.assertRaises(StopIteration):
                next(campaign)

    def test_birch_handoff_capability_releases_after_both_rom_facts(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        observation = SimpleNamespace(
            map_id=None,
            dialogue_lifecycle_active=False,
            campaign_facts=(
                ("pokedex_received", True),
                ("pokeballs_received", True),
                ("pokeballs_ready", True),
            ),
        )
        with patch.object(capabilities, "_emerald_observation", return_value=observation):
            campaign = capabilities.observation_driven_emerald_campaign("receive_pokedex")
            with self.assertRaises(StopIteration):
                next(campaign)

    def test_completed_petalburg_wally_capability_releases_on_rom_state(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        observation = SimpleNamespace(
            map_id=MapRSE.PETALBURG_CITY_GYM.value,
            dialogue_lifecycle_active=False,
            campaign_facts=(
                ("petalburg_city_state", 3),
                ("petalburg_gym_state", 2),
                ("petalburg_wally_scene_complete", True),
            ),
        )
        with (
            patch.object(capabilities, "_emerald_observation", return_value=observation),
            patch.object(capabilities.context, "campaign_capability_completion_latch", None),
        ):
            campaign = capabilities.observation_driven_emerald_campaign("complete_petalburg_wally")
            with self.assertRaises(StopIteration):
                next(campaign)

    def test_missing_current_map_affordance_releases_navigation_capability(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        current = OverworldObservation(
            (0, 18),
            (9, 14),
            Direction.North,
            True,
            (),
            (),
            (),
            (),
        )
        target = SemanticTarget.interaction((0, 18), "Route103_EventScript_Rival")
        with patch.object(capabilities, "perceive_overworld", return_value=current):
            progression = capabilities.observation_driven_overworld_progression(semantic_target=target)
            with self.assertRaises(StopIteration):
                next(progression)

    def test_missing_current_map_affordance_discards_cached_tactical_loop(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        map_id = MapRSE.ROUTE103.value
        semantic_trigger = TriggerObservation(
            "introductory_rival",
            frozenset({(map_id, (10, 3))}),
            frozenset({(map_id, (10, 2))}),
            kind="semantic_object",
            affordance_id="Route103_EventScript_Rival",
        )
        observed = OverworldObservation(
            map_id,
            (10, 2),
            Direction.South,
            True,
            (),
            (),
            (),
            (semantic_trigger,),
        )
        binding_gap = replace(observed, triggers=())
        created = []

        class FakeLoop:
            def __init__(self):
                self.closed = False

            def run(self):
                try:
                    while True:
                        yield None
                finally:
                    self.closed = True

            def close(self):
                self.closed = True

        def fake_constructor(*_args, **_kwargs):
            loop = FakeLoop()
            created.append(loop)
            return loop

        with (
            patch.object(capabilities, "perceive_overworld", side_effect=(observed, binding_gap)),
            patch.object(capabilities, "AgentControlLoop", side_effect=fake_constructor),
        ):
            cache = {}
            progression = capabilities.observation_driven_overworld_progression(
                semantic_target=SemanticTarget.interaction(map_id, "Route103_EventScript_Rival"),
                execution_cache=cache,
            )
            next(progression)
            with self.assertRaises(StopIteration):
                next(progression)

        self.assertEqual(len(created), 1)
        self.assertTrue(created[0].closed)
        self.assertNotIn("overworld", cache)

    def test_pokeball_restock_buys_to_the_upper_target(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        ball = SimpleNamespace(name="Poké Ball", price=200)
        antidote = SimpleNamespace(name="Antidote", price=100)
        potion = SimpleNamespace(name="Potion", price=300)
        items = {item.name: item for item in (ball, antidote, potion)}
        bag = SimpleNamespace(quantity_of=lambda item: 1 if item is ball else 2)
        player = SimpleNamespace(money=2000)
        buy = Mock(return_value=iter((None,)))
        with (
            patch.object(capabilities, "task_is_active", side_effect=(True, False)),
            patch("modules.items.get_item_by_name", side_effect=lambda name: items[name]),
            patch("modules.items.get_item_bag", return_value=bag),
            patch("modules.player.get_player", return_value=player),
            patch("modules.mart.get_mart_buyable_items", return_value=[ball]),
            patch("modules.modes.util.higher_level_actions.buy_in_shop", buy),
            patch.object(capabilities, "_finish_shop_exit_dialogue", return_value=iter(())),
        ):
            restock = capabilities.execute_pokeball_restock()
            next(restock)
            with self.assertRaises(StopIteration):
                next(restock)

        buy.assert_called_once_with([(ball, 9)])

    def test_restock_travel_avoids_undefeated_trainers(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        source = SimpleNamespace(source_id="pokemart:petalburg")
        overworld = SimpleNamespace(map_id=MapRSE.ROUTE104.value)
        captured = {}

        def fake_progression(**kwargs):
            captured.update(kwargs)
            yield

        with (
            patch.object(capabilities, "_shop_main_menu_is_active", return_value=False),
            patch.object(capabilities, "_shop_task_is_active", return_value=False),
            patch.object(capabilities, "_scripted_interruption_is_actionable", return_value=False),
            patch.object(capabilities, "_rom_script_is_active", return_value=False),
            patch.object(capabilities, "_baseline_shopping_plan", return_value=([("Potion", 1)], True, False)),
            patch.object(capabilities, "_emerald_observation", return_value=SimpleNamespace(overworld=overworld)),
            patch.object(capabilities, "_nearest_pokeball_source", return_value=source),
            patch.object(
                capabilities,
                "_pokeball_source_target",
                return_value=SemanticTarget.map(MapRSE.PETALBURG_CITY.value),
            ),
            patch.object(capabilities, "emerald_pokeball_source_entrances", return_value=()),
            patch.object(capabilities, "_publish_navigation_intent"),
            patch.object(
                capabilities,
                "observation_driven_overworld_progression",
                side_effect=fake_progression,
            ),
        ):
            restock = capabilities.execute_pokeball_restock(objective_id="restock_recovery_items")
            next(restock)

        policy = captured["navigation_policy"]
        self.assertIsInstance(policy, NavigationGoal)
        self.assertIs(policy.constraints.trainer_mode, TrainerMode.AVOID)
        self.assertIs(policy.encounter_mode, capabilities.EncounterMode.AVOID)

    def test_baseline_restock_combines_recovery_items_and_pokeballs(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        antidote = SimpleNamespace(name="Antidote", price=100)
        potion = SimpleNamespace(name="Potion", price=300)
        ball = SimpleNamespace(name="Poké Ball", price=200)
        items = {item.name: item for item in (antidote, potion, ball)}
        bag = SimpleNamespace(quantity_of=lambda item: 0 if item is not ball else 1)
        player = SimpleNamespace(money=3000)
        buy = Mock(return_value=iter((None,)))

        with (
            patch.object(capabilities, "task_is_active", side_effect=(True, False)),
            patch("modules.items.get_item_by_name", side_effect=lambda name: items[name]),
            patch("modules.items.get_item_bag", return_value=bag),
            patch("modules.player.get_player", return_value=player),
            patch("modules.mart.get_mart_buyable_items", return_value=[antidote, potion, ball]),
            patch("modules.modes.util.higher_level_actions.buy_in_shop", buy),
            patch.object(capabilities, "_finish_shop_exit_dialogue", return_value=iter(())),
        ):
            restock = capabilities.execute_pokeball_restock()
            next(restock)
            with self.assertRaises(StopIteration):
                next(restock)

        buy.assert_called_once_with([(antidote, 4), (potion, 5), (ball, 4)])

    def test_combined_baseline_restock_preserves_recovery_cash_floor(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        antidote = SimpleNamespace(name="Antidote", price=100)
        potion = SimpleNamespace(name="Potion", price=300)
        ball = SimpleNamespace(name="Poké Ball", price=200)
        items = {item.name: item for item in (antidote, potion, ball)}
        bag = SimpleNamespace(quantity_of=lambda item: 0 if item is not ball else 1)
        player = SimpleNamespace(money=2000)

        with (
            patch("modules.items.get_item_by_name", side_effect=lambda name: items[name]),
            patch("modules.items.get_item_bag", return_value=bag),
            patch("modules.player.get_player", return_value=player),
            patch("modules.mart.get_mart_buyable_items", return_value=[antidote, potion, ball]),
        ):
            shopping, recovery_required, pokeball_required = capabilities._baseline_shopping_plan()

        self.assertTrue(recovery_required)
        self.assertTrue(pokeball_required)
        self.assertEqual(shopping, [(antidote, 4), (potion, 4), (ball, 1)])

    def test_combined_baseline_restock_reports_required_but_unaffordable_at_cash_floor(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        antidote = SimpleNamespace(name="Antidote", price=100)
        potion = SimpleNamespace(name="Potion", price=300)
        ball = SimpleNamespace(name="Poké Ball", price=200)
        items = {item.name: item for item in (antidote, potion, ball)}
        bag = SimpleNamespace(quantity_of=lambda _item: 0)
        player = SimpleNamespace(money=200)

        with (
            patch("modules.items.get_item_by_name", side_effect=lambda name: items[name]),
            patch("modules.items.get_item_bag", return_value=bag),
            patch("modules.player.get_player", return_value=player),
            patch("modules.mart.get_mart_buyable_items", return_value=[antidote, potion, ball]),
        ):
            shopping, recovery_required, pokeball_required = capabilities._baseline_shopping_plan()

        self.assertEqual(shopping, [])
        self.assertTrue(recovery_required)
        self.assertTrue(pokeball_required)

    def test_restock_route_planning_does_not_read_shop_catalog_in_overworld(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        antidote = SimpleNamespace(name="Antidote", price=100)
        potion = SimpleNamespace(name="Potion", price=300)
        ball = SimpleNamespace(name="Poké Ball", price=200)
        items = {item.name: item for item in (antidote, potion, ball)}
        bag = SimpleNamespace(quantity_of=lambda _item: 0)
        player = SimpleNamespace(money=2000)
        overworld = SimpleNamespace(map_id=MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value)
        navigation = iter((None,))

        with (
            patch("modules.items.get_item_by_name", side_effect=lambda name: items[name]),
            patch("modules.items.get_item_bag", return_value=bag),
            patch("modules.player.get_player", return_value=player),
            patch("modules.mart.get_mart_buyable_items", side_effect=AssertionError("shop catalog read in overworld")),
            patch.object(capabilities, "_shop_main_menu_is_active", return_value=False),
            patch.object(capabilities, "_shop_task_is_active", return_value=False),
            patch.object(capabilities, "_scripted_interruption_is_actionable", return_value=False),
            patch.object(capabilities, "_emerald_observation", return_value=SimpleNamespace(overworld=overworld)),
            patch.object(
                capabilities,
                "_nearest_pokeball_source",
                return_value=SimpleNamespace(source_id="oldale_mart"),
            ),
            patch.object(capabilities, "_pokeball_source_target", return_value=SemanticTarget.map((1, 0))),
            patch.object(capabilities, "emerald_pokeball_source_entrances", return_value=()),
            patch.object(capabilities, "_publish_navigation_intent") as publish_intent,
            patch.object(capabilities, "observation_driven_overworld_progression", return_value=navigation) as navigate,
        ):
            restock = capabilities.execute_pokeball_restock(objective_id="restock_recovery_items")
            next(restock)

        navigate.assert_called_once()
        publish_intent.assert_called_once_with(SemanticTarget.map((1, 0)), "Navigate to Poké Mart")

    def test_money_trainer_joins_trigger_to_live_object_defeat_state(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        map_id = (1, 2)
        available_id = f"trainer:{map_id}:7"
        defeated_id = f"trainer:{map_id}:8"
        overworld = SimpleNamespace(
            map_id=map_id,
            player_coordinates=(1, 1),
            objects=(
                SimpleNamespace(trainer_id=available_id, trainer_defeated=False),
                SimpleNamespace(trainer_id=defeated_id, trainer_defeated=True),
            ),
            triggers=(
                TriggerObservation(
                    "available",
                    frozenset(),
                    activation_locations=frozenset({(map_id, (3, 1))}),
                    affordance_id=available_id,
                    hazard_locations=frozenset({(map_id, (2, 1))}),
                ),
                TriggerObservation(
                    "defeated",
                    frozenset(),
                    activation_locations=frozenset({(map_id, (2, 1))}),
                    affordance_id=defeated_id,
                    hazard_locations=frozenset({(map_id, (2, 1))}),
                ),
            ),
        )

        self.assertEqual(
            capabilities._undefeated_money_trainer(SimpleNamespace(overworld=overworld)),
            available_id,
        )

    def test_money_funding_excludes_scripted_tutorial_trainer_objects(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        trainer_id = "trainer:(0, 17):4"
        tutorial_script = "PetalburgCity_EventScript_WallyTutorial"
        overworld = SimpleNamespace(
            map_id=(0, 17),
            player_coordinates=(5, 5),
            objects=(
                SimpleNamespace(
                    trainer_id=trainer_id,
                    trainer_defeated=False,
                    script=tutorial_script,
                ),
            ),
            triggers=(
                TriggerObservation(
                    "wally_tutorial",
                    frozenset(),
                    activation_locations={((0, 17), (5, 4))},
                    affordance_id=trainer_id,
                    script_symbol=tutorial_script,
                    hazard_locations={((0, 17), (5, 4))},
                ),
            ),
        )

        with patch.object(
            capabilities,
            "trainer_checkpoint_for_source",
            return_value=SimpleNamespace(
                checkpoint_kind="hazard",
                party=(SimpleNamespace(level=5),),
            ),
        ):
            self.assertEqual(
                capabilities._observed_money_trainer_candidates(SimpleNamespace(overworld=overworld)),
                (),
            )

    def test_money_funding_waits_for_observed_trainer_payout(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        player = SimpleNamespace(money=100)
        trainer_id = "trainer:(1, 2):7"
        overworld = SimpleNamespace(
            map_id=(1, 2),
            player_coordinates=(1, 1),
            objects=(SimpleNamespace(trainer_id=trainer_id, trainer_defeated=False),),
            triggers=(
                TriggerObservation(
                    "trainer",
                    frozenset(),
                    activation_locations=frozenset({((1, 2), (2, 1))}),
                    affordance_id=trainer_id,
                    hazard_locations=frozenset({((1, 2), (2, 1))}),
                ),
            ),
        )

        def navigation():
            player.money = 500
            yield

        with (
            patch.object(capabilities, "_emerald_observation", return_value=SimpleNamespace(overworld=overworld)),
            patch("modules.player.get_player", return_value=player),
            patch.object(capabilities, "observation_driven_overworld_progression", return_value=navigation()),
        ):
            emitted = list(capabilities._earn_money_from_safe_trainer())
            self.assertTrue(emitted)
            self.assertTrue(all(item is None for item in emitted))

    def test_money_funding_tries_next_candidate_after_route_failure(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        player = SimpleNamespace(money=100)
        first = SimpleNamespace(map_id=(1, 2), trainer_id="trainer:(1, 2):1", estimated_route_cost=1, source="observed")
        second = SimpleNamespace(
            map_id=(1, 2), trainer_id="trainer:(1, 2):2", estimated_route_cost=2, source="observed"
        )
        overworld = SimpleNamespace(map_id=(1, 2), player_coordinates=(1, 1))

        def failed_navigation():
            raise RuntimeError("first interaction is inaccessible")
            yield

        def successful_navigation():
            player.money = 500
            yield

        with (
            patch.object(capabilities, "_emerald_observation", return_value=SimpleNamespace(overworld=overworld)),
            patch("modules.player.get_player", return_value=player),
            patch.object(capabilities, "_money_trainer_candidates", return_value=(first, second)),
            patch.object(
                capabilities,
                "observation_driven_overworld_progression",
                side_effect=[failed_navigation(), successful_navigation()],
            ) as navigate,
        ):
            emitted = list(capabilities._earn_money_from_safe_trainer())
            self.assertTrue(emitted)
            self.assertTrue(all(item is None for item in emitted))

        assert navigate.call_count == 2
        assert navigate.call_args_list[1].kwargs["semantic_target"] == SemanticTarget.interaction(
            second.map_id, second.trainer_id
        )

    def test_money_funding_can_target_a_reachable_trainer_on_another_map(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        current_map = (0, 99)
        target_map = MapRSE.ROUTE104.value
        trainer_id = f"trainer:{target_map}:7"
        player = SimpleNamespace(money=100)
        overworld = SimpleNamespace(
            map_id=current_map,
            player_coordinates=(3, 4),
            objects=(),
            triggers=(),
        )
        trainer = SimpleNamespace(
            trainer_id=trainer_id,
            trainer_defeated=False,
            location=(target_map, (8, 6)),
        )
        graph = Mock()
        graph.map_costs.return_value = ((current_map, 0), (target_map, 3))
        graph.estimate_location_cost.return_value = 12

        def navigation():
            player.money = 500
            yield

        with (
            patch.object(capabilities, "_emerald_observation", return_value=SimpleNamespace(overworld=overworld)),
            patch("modules.player.get_player", return_value=player),
            patch("modules.world_navigation.get_world_map_graph", return_value=graph),
            patch.object(
                capabilities,
                "get_map_metadata",
                return_value=SimpleNamespace(),
            ),
            patch.object(
                capabilities,
                "static_trainer_observations",
                side_effect=lambda map_id, _metadata: (trainer,) if map_id == target_map else (),
            ),
            patch.object(
                capabilities, "observation_driven_overworld_progression", return_value=navigation()
            ) as navigate,
        ):
            emitted = list(capabilities._earn_money_from_safe_trainer())
            self.assertTrue(emitted)
            self.assertTrue(all(item is None for item in emitted))

        self.assertEqual(
            navigate.call_args.kwargs["semantic_target"],
            SemanticTarget.interaction(target_map, trainer_id),
        )
        self.assertEqual(navigate.call_args.kwargs["navigation_policy"].target, capabilities.EngageTrainer(trainer_id))

    def test_recovery_shop_purchase_respects_cash_floor(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        antidote = SimpleNamespace(name="Antidote", price=100)
        potion = SimpleNamespace(name="Potion", price=300)
        items = {item.name: item for item in (antidote, potion)}
        bag = SimpleNamespace(quantity_of=lambda _item: 0)
        player = SimpleNamespace(money=1000)
        buy = Mock(return_value=iter(()))

        with (
            patch("modules.items.get_item_by_name", side_effect=lambda name: items[name]),
            patch("modules.items.get_item_bag", return_value=bag),
            patch("modules.player.get_player", return_value=player),
            patch("modules.mart.get_mart_buyable_items", return_value=[antidote, potion]),
            patch("modules.modes.util.higher_level_actions.buy_in_shop", buy),
        ):
            list(capabilities._purchase_recovery_items_in_shop())

        buy.assert_called_once_with([(antidote, 4), (potion, 1)])

    def test_shopping_plan_message_lists_items_cost_and_cash_floor(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        antidote = SimpleNamespace(name="Antidote", price=100)
        ball = SimpleNamespace(name="Poké Ball", price=200)
        player = SimpleNamespace(money=1000)
        ui_context = SimpleNamespace(message="")

        with (
            patch.object(capabilities, "context", ui_context),
            patch("modules.player.get_player", return_value=player),
            patch("modules.modes.util.higher_level_actions.buy_in_shop", return_value=iter(())),
            patch.object(capabilities, "diagnostic_print") as diagnostic,
        ):
            list(
                capabilities._purchase_shopping_plan(
                    ([(antidote, 4), (ball, 2)], True, True),
                    objective_id="restock_recovery_items",
                )
            )

        self.assertIn("4x Antidote", ui_context.message)
        self.assertIn("2x Poké Ball", ui_context.message)
        self.assertIn("Total: $800", ui_context.message)
        self.assertIn("wallet: $1,000", ui_context.message)
        self.assertIn("cash floor: $200", ui_context.message)
        diagnostic.assert_called_once()
        diagnostic_message = diagnostic.call_args.args[0]
        self.assertIn("4x Antidote", diagnostic_message())
        self.assertIn("2x Poké Ball", diagnostic_message())

    def test_pokeball_restock_recognizes_shop_transition_tasks(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        with patch.object(
            capabilities,
            "task_is_active",
            side_effect=lambda task_name: task_name == "Task_GoToBuyOrSellMenu",
        ):
            self.assertTrue(capabilities._shop_task_is_active())

    def test_pokeball_restock_recognizes_taskless_shop_script_handoff(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        script_context = SimpleNamespace(
            is_active=True,
            script_function_name="OldaleTown_Mart_ExpandedItems",
            stack=("OldaleTown_Mart_ExpandedItems",),
        )
        with (
            patch.object(capabilities, "task_is_active", return_value=False),
            patch.object(capabilities, "get_global_script_context", return_value=script_context),
        ):
            self.assertTrue(capabilities._shop_task_is_active())

    def test_empty_restock_plan_closes_the_open_mart_menu(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        emulator = SimpleNamespace(press_button_fresh=Mock())
        with (
            patch.object(capabilities, "context", SimpleNamespace(emulator=emulator)),
            patch.object(capabilities, "_shop_main_menu_is_active", side_effect=(True, True, False, False)),
            patch("modules.mart.get_mart_buyable_items", return_value=[]),
            patch.object(capabilities, "_baseline_shopping_plan", return_value=([], False, True)),
            patch.object(capabilities, "_finish_shop_exit_dialogue", return_value=iter(())),
            patch.object(capabilities, "_scripted_interruption_is_actionable", return_value=False),
            patch.object(capabilities, "_restock_wallet", return_value=100),
            patch.object(capabilities, "_earn_money_from_safe_trainer", return_value=iter(())),
        ):
            restock = capabilities.execute_pokeball_restock()
            next(restock)
            next(restock)

        self.assertEqual(emulator.press_button_fresh.call_count, 1)

    def test_empty_restock_plan_skips_mart_navigation(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        ui_context = SimpleNamespace(message="")
        with (
            patch.object(capabilities, "context", ui_context),
            patch.object(capabilities, "_shop_main_menu_is_active", return_value=False),
            patch.object(capabilities, "_shop_task_is_active", return_value=False),
            patch.object(capabilities, "_scripted_interruption_is_actionable", return_value=False),
            patch.object(capabilities, "_baseline_shopping_plan", return_value=([], False, False)),
            patch.object(capabilities, "_emerald_observation") as observe,
        ):
            restock = capabilities.execute_pokeball_restock()
            with self.assertRaises(StopIteration):
                next(restock)

        observe.assert_not_called()
        self.assertIn("No item restock is required", ui_context.message)

    def test_unaffordable_restock_plan_does_not_reopen_the_mart(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        earn_money = Mock(return_value=iter(()))
        with (
            patch.object(capabilities, "_shop_main_menu_is_active", return_value=False),
            patch.object(capabilities, "_shop_task_is_active", return_value=False),
            patch.object(capabilities, "_scripted_interruption_is_actionable", return_value=False),
            patch.object(capabilities, "_baseline_shopping_plan", return_value=([], False, True)),
            patch.object(capabilities, "_restock_wallet", return_value=100),
            patch.object(capabilities, "_earn_money_from_safe_trainer", earn_money),
            patch.object(capabilities, "_emerald_observation") as observe,
            patch.object(capabilities, "observation_driven_overworld_progression") as navigate,
        ):
            restock = capabilities.execute_pokeball_restock()
            next(restock)
            next(restock)

        observe.assert_not_called()
        navigate.assert_not_called()
        earn_money.assert_called_once_with()

    def test_unaffordable_restock_releases_when_no_trainer_can_fund_it(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        ui_context = SimpleNamespace(message="")
        player = SimpleNamespace(money=100, map_group_and_number=(1, 2))
        with (
            patch.object(capabilities, "context", ui_context),
            patch.object(capabilities, "_shop_main_menu_is_active", return_value=False),
            patch.object(capabilities, "_shop_task_is_active", return_value=False),
            patch.object(capabilities, "_scripted_interruption_is_actionable", return_value=False),
            patch.object(capabilities, "_baseline_shopping_plan", return_value=([], True, False)),
            patch.object(capabilities, "_restock_wallet", return_value=100),
            patch("modules.player.get_player_avatar", return_value=player),
            patch.object(
                capabilities,
                "_earn_money_from_safe_trainer",
                side_effect=RuntimeError("No observed safe undefeated trainer is available to fund recovery supplies"),
            ),
        ):
            restock = capabilities.execute_pokeball_restock("restock_recovery_items")
            with self.assertRaises(StopIteration):
                next(restock)

        self.assertEqual(
            ui_context.campaign_restock_deferral,
            ("restock_recovery_items", (1, 2)),
        )
        self.assertIn("resuming campaign travel", ui_context.message)

    def test_restock_releases_while_a_rom_script_owns_the_frame(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        player = SimpleNamespace(money=100, map_group_and_number=(1, 2))
        with (
            patch.object(capabilities.context, "campaign_restock_deferral", None),
            patch.object(capabilities.context, "campaign_restock_phase", None),
            patch.object(capabilities.context, "campaign_restock_owner", None),
            patch.object(capabilities, "_shop_main_menu_is_active", return_value=False),
            patch.object(capabilities, "_shop_task_is_active", return_value=False),
            patch.object(capabilities, "_scripted_interruption_is_actionable", return_value=False),
            patch.object(capabilities, "_rom_script_is_active", return_value=True),
            patch("modules.player.get_player_avatar", return_value=player),
            patch.object(capabilities, "_baseline_shopping_plan") as plan,
        ):
            restock = capabilities.execute_pokeball_restock("restock_recovery_items")
            # A fresh script gets a bounded window to become an actionable dialogue (the clerk's greeting is one) before it is a story boundary.
            for _ in range(capabilities._ROM_SCRIPT_SETTLE_FRAMES):
                next(restock)
            self.assertIsNone(capabilities.context.campaign_restock_deferral)
            with self.assertRaises(StopIteration):
                next(restock)
            plan.assert_not_called()
            self.assertEqual(
                capabilities.context.campaign_restock_deferral,
                ("restock_recovery_items", (1, 2)),
            )

    def test_unaffordable_restock_retries_after_wallet_increases(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        purchase = SimpleNamespace(name="Poké Ball", price=200)
        observation = SimpleNamespace(overworld=SimpleNamespace(map_id=(0, 0)))
        navigation = iter((None,))
        with (
            patch.object(capabilities, "_shop_main_menu_is_active", return_value=False),
            patch.object(capabilities, "_shop_task_is_active", return_value=False),
            patch.object(capabilities, "_scripted_interruption_is_actionable", return_value=False),
            patch.object(
                capabilities,
                "_baseline_shopping_plan",
                side_effect=(([], False, True), ([(purchase, 1)], False, True)),
            ),
            patch.object(capabilities, "_restock_wallet", return_value=100),
            patch.object(capabilities, "_earn_money_from_safe_trainer", return_value=iter(())) as earn_money,
            patch.object(capabilities, "_emerald_observation", return_value=observation),
            patch.object(capabilities, "_nearest_pokeball_source", return_value=SimpleNamespace(source_id="mart")),
            patch.object(capabilities, "_pokeball_source_target", return_value=object()),
            patch.object(capabilities, "emerald_pokeball_source_entrances", return_value=()),
            patch.object(capabilities, "observation_driven_overworld_progression", return_value=navigation) as navigate,
        ):
            restock = capabilities.execute_pokeball_restock()
            next(restock)
            # The wallet read is deliberately changed after the deferred
            # frame; the second observed plan is now affordable.
            capabilities._restock_wallet.return_value = 400
            next(restock)

        earn_money.assert_called_once_with()
        navigate.assert_called_once()

    def test_pokeball_restock_waits_for_shop_transition_before_observing_overworld(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        with (
            patch.object(capabilities, "_shop_main_menu_is_active", return_value=False),
            patch.object(capabilities, "_shop_task_is_active", return_value=True),
            patch.object(capabilities, "_emerald_observation") as observe,
        ):
            restock = capabilities.execute_pokeball_restock()
            next(restock)

        observe.assert_not_called()

    def test_shop_exit_dialogue_is_finished_before_restock_returns(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        ball = SimpleNamespace(name="Poké Ball", price=200)
        player = SimpleNamespace(money=2000)
        finish_dialogue = Mock(return_value=iter(()))
        with (
            patch.object(capabilities, "task_is_active", side_effect=(True, False)),
            patch("modules.items.get_item_by_name", return_value=ball),
            patch("modules.items.get_item_bag", return_value=SimpleNamespace(quantity_of=Mock(return_value=1))),
            patch("modules.player.get_player", return_value=player),
            patch("modules.mart.get_mart_buyable_items", return_value=[ball]),
            patch("modules.modes.util.higher_level_actions.buy_in_shop", return_value=iter((None,))),
            patch.object(capabilities, "_finish_shop_exit_dialogue", finish_dialogue),
        ):
            restock = capabilities.execute_pokeball_restock()
            next(restock)
            with self.assertRaises(StopIteration):
                next(restock)

        finish_dialogue.assert_called_once_with()

    def test_shop_exit_dialogue_uses_shared_dialogue_executor(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        dialogue = SimpleNamespace(
            interaction_type=InteractionType.DIALOGUE,
            interaction=SimpleNamespace(script_active=True, controllable=False),
        )
        overworld = SimpleNamespace(
            interaction_type=InteractionType.OVERWORLD,
            interaction=SimpleNamespace(script_active=False, controllable=True),
        )
        overworld_after_settle = SimpleNamespace(
            interaction_type=InteractionType.OVERWORLD,
            interaction=SimpleNamespace(script_active=False, controllable=True),
        )
        decision = SimpleNamespace(action=SimpleNamespace(action_type="ADVANCE_DIALOGUE"))
        executor = Mock()
        with (
            patch.object(
                capabilities,
                "observe_agent",
                side_effect=(dialogue, overworld, overworld_after_settle),
            ) as observe,
            patch.object(capabilities, "select_action", return_value=decision) as select,
            patch.object(capabilities, "AgentActionExecutor", return_value=executor),
        ):
            list(capabilities._finish_shop_exit_dialogue())

        select.assert_called_once_with(dialogue)
        executor.execute.assert_called_once_with(decision.action, dialogue)
        self.assertEqual(observe.call_count, 3)

    def test_shop_exit_dialogue_does_not_repeat_a_for_unchanged_message(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        dialogue = SimpleNamespace(
            interaction_type=InteractionType.DIALOGUE,
            interaction=SimpleNamespace(
                script_active=True,
                script_function="Std_MsgboxDefault",
                native_function="WaitForAorBPress",
                interaction_phase=InteractionPhase.FIELD_MESSAGE_INPUT_WAIT,
                dialogue_waiting=True,
                controllable=False,
            ),
        )
        overworld = SimpleNamespace(
            interaction_type=InteractionType.OVERWORLD,
            interaction=SimpleNamespace(
                script_active=False,
                interaction_phase=InteractionPhase.NONE,
                dialogue_waiting=False,
                controllable=True,
            ),
        )
        decision = SimpleNamespace(action=SimpleNamespace(action_type="ADVANCE_DIALOGUE"))
        executor = Mock()
        with (
            patch.object(
                capabilities,
                "observe_agent",
                side_effect=(dialogue, dialogue, dialogue, overworld, overworld),
            ) as observe,
            patch.object(capabilities, "select_action", return_value=decision) as select,
            patch.object(capabilities, "AgentActionExecutor", return_value=executor),
        ):
            list(capabilities._finish_shop_exit_dialogue())

        select.assert_called_once_with(dialogue)
        executor.execute.assert_called_once_with(decision.action, dialogue)
        self.assertEqual(observe.call_count, 5)

    def test_pokeball_restock_advances_existing_navigation_during_dialogue(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        class CountingNavigation:
            def __init__(self):
                self.steps = 0

            def __next__(self):
                self.steps += 1
                return None

        navigation = CountingNavigation()
        source = SimpleNamespace(source_id="petalburg_mart", interior_map=MapRSE.PETALBURG_CITY)
        overworld = SimpleNamespace(map_id=MapRSE.PETALBURG_CITY.value)
        first_observation = SimpleNamespace(overworld=overworld)
        actionable_dialogue_observation = SimpleNamespace(overworld=None)

        with (
            patch.object(capabilities, "_shop_main_menu_is_active", return_value=False),
            patch.object(capabilities, "_scripted_interruption_is_actionable", return_value=False),
            patch.object(
                capabilities,
                "_baseline_shopping_plan",
                return_value=([(SimpleNamespace(name="Poké Ball", price=200), 1)], False, True),
            ),
            patch.object(
                capabilities,
                "_emerald_observation",
                side_effect=(first_observation, actionable_dialogue_observation),
            ) as observe,
            patch.object(capabilities, "_nearest_pokeball_source", return_value=source),
            patch.object(capabilities, "_pokeball_source_target", return_value=SemanticTarget.map((1, 0))),
            patch.object(capabilities, "emerald_pokeball_source_entrances", return_value=()),
            patch.object(capabilities, "observation_driven_overworld_progression", return_value=navigation),
        ):
            restock = capabilities.execute_pokeball_restock()
            next(restock)
            next(restock)

        self.assertEqual(navigation.steps, 2)
        observe.assert_called_once_with(False, "restock_pokeballs")

    def test_pokeball_restock_finishes_story_dialogue_before_resuming_navigation(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        class CountingNavigation:
            def __init__(self):
                self.steps = 0

            def __next__(self):
                self.steps += 1
                return None

        navigation = CountingNavigation()
        source = SimpleNamespace(source_id="petalburg_mart", interior_map=MapRSE.PETALBURG_CITY)
        overworld = SimpleNamespace(map_id=MapRSE.PETALBURG_CITY.value)
        observation = SimpleNamespace(overworld=overworld)
        finish_interruption = Mock(return_value=iter((None,)))

        with (
            patch.object(capabilities, "_shop_main_menu_is_active", return_value=False),
            patch.object(capabilities, "_shop_task_is_active", return_value=False),
            patch.object(capabilities, "_scripted_interruption_is_actionable", side_effect=(False, True)),
            patch.object(
                capabilities,
                "_baseline_shopping_plan",
                return_value=([(SimpleNamespace(name="Poké Ball", price=200), 1)], False, True),
            ),
            patch.object(capabilities, "_finish_scripted_interruption", finish_interruption),
            patch.object(capabilities, "_emerald_observation", return_value=observation),
            patch.object(capabilities, "_nearest_pokeball_source", return_value=source),
            patch.object(capabilities, "_pokeball_source_target", return_value=SemanticTarget.map((1, 0))),
            patch.object(capabilities, "emerald_pokeball_source_entrances", return_value=()),
            patch.object(capabilities, "observation_driven_overworld_progression", return_value=navigation),
        ):
            restock = capabilities.execute_pokeball_restock()
            next(restock)
            next(restock)

        self.assertEqual(navigation.steps, 1)
        finish_interruption.assert_called_once_with()

    def test_scripted_interruption_yields_shop_menu_to_restock_capability(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        with (
            patch.object(capabilities, "_shop_main_menu_is_active", return_value=True),
            patch.object(capabilities, "observe_agent") as observe,
        ):
            interruption = capabilities._finish_scripted_interruption()
            with self.assertRaises(StopIteration):
                next(interruption)

        observe.assert_not_called()

    def test_scripted_interruption_timeout_defers_without_throwing(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        interaction = SimpleNamespace(
            script_active=True,
            script_function="LittlerootTown_EventScript_GiveRunningShoes",
            native_function="WaitForMovementFinish",
            interaction_phase=InteractionPhase.SCRIPT_NATIVE_WAIT,
            dialogue_waiting=False,
            controllable=False,
        )
        observation = SimpleNamespace(
            interaction=interaction,
            interaction_type=InteractionType.UNKNOWN,
        )
        action = SimpleNamespace(action_type=None)

        with (
            patch.object(capabilities, "_shop_main_menu_is_active", return_value=False),
            patch.object(capabilities, "observe_agent", return_value=observation),
            patch.object(capabilities, "select_action", return_value=SimpleNamespace(action=action)),
            patch.object(capabilities.AgentActionExecutor, "execute"),
        ):
            interruption = capabilities._finish_scripted_interruption()
            for _ in range(120):
                next(interruption)

            with self.assertRaises(StopIteration):
                next(interruption)

    def test_post_gender_name_prompt_is_a_single_transition_input(self):
        action = choose_emerald_campaign_action(
            self.observation(
                OpeningSequenceState.SCRIPTED_INTRO,
                gender_task="Task_NewGameBirchSpeech_WaitPressBeforeNameChoice",
            )
        )
        self.assertIs(action, EmeraldCampaignAction.ADVANCE_NAME_PROMPT)

    def test_configured_gender_selection_issues_one_input(self):
        from modules.nuzlocke.emerald_capabilities import _gender_input

        emulator = SimpleNamespace(press_button=Mock())
        fake_context = SimpleNamespace(
            emulator=emulator,
            config=SimpleNamespace(start_game=SimpleNamespace(player_gender="male")),
        )
        task = SimpleNamespace(data_value=lambda index: 0)
        with (
            patch("modules.nuzlocke.emerald_capabilities.context", fake_context),
            patch("modules.nuzlocke.emerald_capabilities.get_task", return_value=task),
        ):
            list(_gender_input("male"))
        emulator.press_button.assert_called_once_with("A")

    def test_completed_setup_does_not_start_new_game_again(self):
        action = choose_emerald_campaign_action(self.observation(OpeningSequenceState.MAIN_MENU, fast=True, setup=True))
        self.assertIs(action, EmeraldCampaignAction.WAIT)

    def test_observed_exit_preserves_one_specific_warp_with_equal_destination(self):
        from modules.map_path import Direction
        from modules.overworld import OverworldObservation, TileObservation, WarpObservation
        from modules.navigation import GoalAwareNavigator, NavigationWorld

        source = ((25, 40), (4, 1))
        destination = ((0, 0), (10, 19))
        first = WarpObservation(((25, 40), (4, 1)), destination, required_facing=Direction.East)
        second = WarpObservation(((25, 40), (4, 2)), destination, required_facing=Direction.East)
        third = WarpObservation(((25, 40), (4, 3)), destination, required_facing=Direction.East)
        world = OverworldObservation(
            source[0],
            source[1],
            Direction.East,
            True,
            tuple(
                TileObservation(((25, 40), (x, y)), False, frozenset(Direction)) for x, y in ((4, 1), (4, 2), (4, 3))
            ),
            (first, second, third),
            (),
            (),
        )
        navigator = GoalAwareNavigator(NavigationWorld.from_overworld(world))
        goal = _observed_exit_goal(world, navigator)
        self.assertIsNotNone(goal)
        self.assertIs(goal.warp, first)
        self.assertEqual(goal.destination, destination)

    def test_observed_exit_groups_same_destination_warps_and_keeps_cheapest_route(self):
        """A cheaper ordinary exit must survive anti-reversal filtering."""

        source_map = (25, 40)
        destination = ((0, 0), (14, 8))
        short = WarpObservation((source_map, (2, 8)), destination, required_facing=Direction.South)
        long = WarpObservation((source_map, (1, 8)), destination, required_facing=Direction.South)
        world = SimpleNamespace(
            map_id=source_map,
            player_coordinates=(2, 3),
            controllable=True,
            transitions=(short, long),
            warps=(),
        )
        navigator = Mock()

        def plan(_start, goal, algorithm):
            self.assertEqual(algorithm, "dijkstra")
            self.assertEqual(goal.warps, (short, long))
            chosen = short
            return SimpleNamespace(
                actions=(
                    SimpleNamespace(
                        action_type=SimpleNamespace(name="WARP"),
                        source=chosen.entry,
                        destination=chosen.destination,
                    ),
                ),
                metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=6, movement_actions=5),
            )

        navigator.plan.side_effect = plan

        selected = _observed_exit_goal(world, navigator)

        self.assertIs(selected.warp, short)
        self.assertEqual(navigator.plan.call_count, 1)

    def test_observed_exit_groups_rows_from_one_map_connection(self):
        source_map = (25, 40)
        destination = ((0, 0), (14, 8))
        first = MapConnectionObservation(
            (source_map, (2, 8)),
            destination,
            required_facing=Direction.South,
        )
        second = MapConnectionObservation(
            (source_map, (3, 8)),
            destination,
            required_facing=Direction.South,
        )
        world = SimpleNamespace(
            map_id=source_map,
            player_coordinates=(2, 3),
            controllable=True,
            transitions=(first, second),
            warps=(),
        )
        navigator = Mock()
        navigator.plan.return_value = SimpleNamespace(
            actions=(
                SimpleNamespace(
                    action_type=SimpleNamespace(name="WARP"),
                    source=first.entry,
                    destination=first.destination,
                ),
            ),
            metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=6, movement_actions=5),
        )

        selected = _observed_exit_goal(world, navigator)

        self.assertIs(selected.warp, first)
        navigator.plan.assert_called_once()
        self.assertEqual(navigator.plan.call_args.args[1].warps, (first, second))

    def test_observed_exit_suppresses_identical_failed_search_until_world_changes(self):
        source_map = (25, 40)
        destination = ((0, 0), (14, 8))
        exit_transition = MapConnectionObservation((source_map, (0, 8)), destination, required_facing=Direction.West)
        world = SimpleNamespace(
            map_id=source_map,
            player_coordinates=(2, 3),
            controllable=True,
            transitions=(exit_transition,),
            warps=(),
            dynamic_blocked_coordinates=frozenset(),
            static_blocked_coordinates=frozenset(),
            triggers=(),
            objects=(),
        )
        navigator = Mock()
        navigator.plan.side_effect = NavigationError("blocked by trainer sight line")
        progress = {}
        target = SemanticTarget.map(destination[0])

        with patch(
            "modules.nuzlocke.emerald_capabilities.transition_world_route",
            return_value=SimpleNamespace(estimated_cost=1),
        ):
            self.assertIsNone(_observed_exit_goal(world, navigator, target, progress))
            self.assertIsNone(_observed_exit_goal(world, navigator, target, progress))
        self.assertEqual(navigator.plan.call_count, 1)

        changed_values = vars(world).copy()
        changed_values["dynamic_blocked_coordinates"] = frozenset({(3, 3)})
        changed = SimpleNamespace(**changed_values)
        with patch(
            "modules.nuzlocke.emerald_capabilities.transition_world_route",
            return_value=SimpleNamespace(estimated_cost=1),
        ):
            self.assertIsNone(_observed_exit_goal(changed, navigator, target, progress))
        self.assertEqual(navigator.plan.call_count, 2)

    def test_observed_exit_requires_controllability(self):
        from modules.overworld import OverworldObservation
        from modules.navigation import GoalAwareNavigator, NavigationWorld

        world = OverworldObservation((25, 40), (4, 1), None, False, (), (), (), ())
        navigator = GoalAwareNavigator(NavigationWorld.from_overworld(world))
        self.assertIsNone(_observed_exit_goal(world, navigator))

    def test_observed_exit_applies_objective_navigation_policy(self):
        source_map = (25, 40)
        destination = ((1, 1), (0, 0))
        warp = WarpObservation((source_map, (2, 8)), destination)
        world = SimpleNamespace(
            map_id=source_map,
            player_coordinates=(2, 7),
            controllable=True,
            transitions=(warp,),
            warps=(),
        )
        navigator = Mock()
        navigator.plan.return_value = SimpleNamespace(
            metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=1, movement_actions=1)
        )
        policy = NavigationGoal(
            SemanticTarget.interaction((1, 2), interaction_id="roxanne"),
            constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID),
        )

        selected = _observed_exit_goal(world, navigator, navigation_policy=policy)

        self.assertIs(selected.warp, warp)
        planned_goal = navigator.plan.call_args.args[1]
        self.assertIsInstance(planned_goal, NavigationGoal)
        self.assertIs(planned_goal.target.warp, warp)
        self.assertEqual(planned_goal.constraints.trainer_mode, TrainerMode.AVOID)

    def test_transition_relevance_precedes_local_cost(self):
        from modules.map_path import Direction
        from modules.overworld import OverworldObservation, TileObservation, WarpObservation

        source_map = (25, 40)
        cheap_unrelated = WarpObservation((source_map, (2, 8)), ((1, 1), (0, 0)))
        expensive_relevant = WarpObservation((source_map, (8, 1)), ((9, 9), (0, 0)))
        world = OverworldObservation(
            source_map,
            (2, 7),
            Direction.South,
            True,
            tuple(
                TileObservation((source_map, coordinate), False, frozenset(Direction))
                for coordinate in ((2, 7), (2, 8), (8, 1))
            ),
            (cheap_unrelated, expensive_relevant),
            (),
            (),
        )
        navigator = Mock()
        navigator.plan.side_effect = lambda start, goal, algorithm: SimpleNamespace(
            metrics=SimpleNamespace(
                encounter_opportunities=0,
                total_route_cost=1 if goal.warp is cheap_unrelated else 100,
                movement_actions=1,
            )
        )
        target = SemanticTarget.map((9, 9))
        with patch(
            "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
            side_effect=lambda warp, semantic_target: (
                TransitionRelevance.IRRELEVANT if warp is cheap_unrelated else TransitionRelevance.RELEVANT
            ),
        ):
            selected = _observed_exit_goal(world, navigator, target)

        self.assertIs(selected.warp, expensive_relevant)

    def test_semantic_map_target_prefers_progression_connection_over_interior_warp(self):
        """A globally relevant house warp must not beat the next boundary edge."""
        from modules.world_navigation import WorldEdge, WorldRoute

        oldale, route102, house, petalburg = (1, 1), (1, 2), (2, 0), (1, 3)
        progression = MapConnectionObservation((oldale, (8, 0)), (route102, (0, 20)), required_facing=Direction.North)
        interior = WarpObservation((oldale, (1, 1)), (house, (3, 3)))
        world = SimpleNamespace(
            map_id=oldale,
            player_coordinates=(1, 0),
            controllable=True,
            transitions=(progression, interior),
            warps=(),
        )
        navigator = Mock()
        navigator.plan.side_effect = lambda start, goal, algorithm: SimpleNamespace(
            destination=goal.warp.entry,
            metrics=SimpleNamespace(
                encounter_opportunities=0,
                total_route_cost=20 if goal.warp is progression else 1,
                movement_actions=20 if goal.warp is progression else 1,
            ),
        )

        def downstream(transition, target, graph=None):
            destination = transition.destination[0]
            return WorldRoute((destination, petalburg), (), 100 if destination == route102 else 1)

        with (
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch("modules.nuzlocke.emerald_capabilities.transition_world_route", side_effect=downstream),
        ):
            selected = _observed_exit_goal(world, navigator, SemanticTarget.map(petalburg))

        self.assertIs(selected.warp, progression)
        self.assertEqual(selected.destination_map, route102)

    def test_semantic_map_target_allows_interior_warp_when_no_connection_exists(self):
        house, petalburg = (2, 0), (1, 3)
        interior = WarpObservation(((1, 1), (1, 1)), (house, (3, 3)))
        world = SimpleNamespace(
            map_id=(1, 1),
            player_coordinates=(1, 0),
            controllable=True,
            transitions=(interior,),
            warps=(),
        )
        navigator = Mock()
        navigator.plan.return_value = SimpleNamespace(
            destination=interior.entry,
            metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=1, movement_actions=1),
        )
        with (
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.transition_world_route",
                return_value=SimpleNamespace(estimated_cost=1),
            ),
        ):
            selected = _observed_exit_goal(world, navigator, SemanticTarget.map(petalburg))
        self.assertIs(selected.warp, interior)

    def test_explicit_interaction_target_allows_interior_warp_with_connection(self):
        from modules.world_navigation import WorldRoute

        oldale, route102, house, target_map = (1, 1), (1, 2), (2, 0), (1, 3)
        progression = MapConnectionObservation((oldale, (8, 0)), (route102, (0, 20)), required_facing=Direction.North)
        interior = WarpObservation((oldale, (1, 1)), (house, (3, 3)))
        world = SimpleNamespace(
            map_id=oldale,
            player_coordinates=(1, 0),
            controllable=True,
            transitions=(progression, interior),
            warps=(),
        )
        navigator = Mock()
        navigator.plan.side_effect = lambda start, goal, algorithm: SimpleNamespace(
            destination=goal.warp.entry,
            metrics=SimpleNamespace(
                encounter_opportunities=0, total_route_cost=1 if goal.warp is interior else 20, movement_actions=1
            ),
        )
        with (
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.transition_world_route",
                return_value=WorldRoute((house, target_map), (), 1),
            ),
        ):
            selected = _observed_exit_goal(world, navigator, SemanticTarget.interaction(house, "enter_house"))
        self.assertIs(selected.warp, interior)

    def test_interaction_target_allows_intermediate_interior_warp_chain(self):
        """A second-floor interaction may require entering its first floor."""
        from modules.world_navigation import WorldEdge, WorldRoute

        town, house_1f, house_2f, route101 = (0, 9), (1, 2), (1, 3), (0, 16)
        house_entry = WarpObservation((town, (5, 8)), (house_1f, (2, 8)))
        route_exit = MapConnectionObservation((town, (10, 0)), (route101, (10, 28)), required_facing=Direction.North)
        world = SimpleNamespace(
            map_id=town,
            player_coordinates=(8, 4),
            controllable=True,
            transitions=(house_entry, route_exit),
            warps=(),
        )
        navigator = Mock()
        navigator.plan.side_effect = lambda start, goal, algorithm: SimpleNamespace(
            destination=goal.warp.entry,
            metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=1, movement_actions=1),
        )

        def downstream(transition, target, graph=None):
            if transition is house_entry:
                return WorldRoute((house_1f, house_2f), (), 1)
            return WorldRoute(
                (route101, house_2f),
                (WorldEdge(route101, house_2f, "connection", (), ()),),
                20,
            )

        with (
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch("modules.nuzlocke.emerald_capabilities.transition_world_route", side_effect=downstream),
        ):
            selected = _observed_exit_goal(
                world,
                navigator,
                SemanticTarget.interaction(house_2f, "rival_interaction"),
            )

        self.assertIs(selected.warp, house_entry)

    def test_recent_transition_prevents_immediate_cheap_reversal(self):
        from modules.world_navigation import WorldRoute

        current_map, previous_map, forward_map = (50, 1), (50, 0), (50, 2)
        reverse = MapConnectionObservation(
            (current_map, (1, 0)), (previous_map, (1, 4)), required_facing=Direction.North
        )
        forward = MapConnectionObservation(
            (current_map, (3, 0)), (forward_map, (3, 4)), required_facing=Direction.North
        )
        world = SimpleNamespace(
            map_id=current_map,
            player_coordinates=(2, 2),
            controllable=True,
            transitions=(reverse, forward),
            warps=(),
        )
        navigator = Mock()
        navigator.plan.side_effect = lambda start, goal, algorithm: SimpleNamespace(
            metrics=SimpleNamespace(
                encounter_opportunities=0,
                total_route_cost=1 if goal.warp is reverse else 44,
                movement_actions=1,
            )
        )

        def downstream(transition, target, graph=None):
            return WorldRoute((transition.destination[0], (0, 99)), (), 40 if transition is reverse else 20)

        with (
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch("modules.nuzlocke.emerald_capabilities.transition_world_route", side_effect=downstream),
        ):
            selected = _observed_exit_goal(
                world,
                navigator,
                SemanticTarget.map(forward_map),
                {"previous_transition": (previous_map, current_map)},
            )

        self.assertIs(selected.warp, forward)

    def test_recent_transition_does_not_permanently_forbid_required_backtracking(self):
        from modules.world_navigation import WorldRoute

        current_map, previous_map = (51, 1), (51, 0)
        reverse = MapConnectionObservation(
            (current_map, (1, 0)), (previous_map, (1, 4)), required_facing=Direction.North
        )
        world = SimpleNamespace(
            map_id=current_map,
            player_coordinates=(1, 2),
            controllable=True,
            transitions=(reverse,),
            warps=(),
        )
        navigator = Mock()
        navigator.plan.return_value = SimpleNamespace(
            metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=1, movement_actions=1)
        )
        with (
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.transition_world_route",
                return_value=WorldRoute((previous_map,), (), 0),
            ),
        ):
            selected = _observed_exit_goal(
                world,
                navigator,
                SemanticTarget.map(previous_map),
                {"previous_transition": (previous_map, current_map)},
            )

        self.assertIs(selected.warp, reverse)

    def test_recent_transition_only_reverses_exact_same_destination_exit(self):
        """Two exits to one map must not collapse into one anti-reversal edge."""
        from modules.world_navigation import WorldRoute

        route104, woods, rustboro = (0, 19), (24, 11), (0, 3)
        previous = WarpObservation((route104, (11, 38)), (woods, (17, 38)), required_facing=Direction.South)
        reverse = WarpObservation((woods, (17, 38)), (route104, (11, 38)), required_facing=Direction.North)
        forward = WarpObservation((woods, (15, 5)), (route104, (11, 30)), required_facing=Direction.North)
        world = SimpleNamespace(
            map_id=woods,
            player_coordinates=(17, 38),
            controllable=True,
            transitions=(reverse, forward),
            warps=(),
        )
        navigator = Mock()
        navigator.plan.side_effect = lambda start, goal, algorithm: SimpleNamespace(
            metrics=SimpleNamespace(
                encounter_opportunities=0,
                total_route_cost=1 if goal.warp is reverse else 40,
                movement_actions=1 if goal.warp is reverse else 40,
            )
        )

        with (
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.transition_world_route",
                return_value=WorldRoute((route104, rustboro), (), 10),
            ),
        ):
            selected = _observed_exit_goal(
                world,
                navigator,
                SemanticTarget.map(rustboro),
                {"previous_transition": previous},
            )

        self.assertIs(selected.warp, forward)

    def test_world_route_selects_correct_exit_when_restart_loses_transition_memory(self):
        """The static route should break same-map exit ties after restart."""
        from modules.world_navigation import WorldRoute

        route104, woods, rustboro = (0, 19), (24, 11), (0, 3)
        reverse = WarpObservation((woods, (17, 38)), (route104, (11, 38)), required_facing=Direction.North)
        forward = WarpObservation((woods, (14, 5)), (route104, (10, 30)), required_facing=Direction.North)
        world = SimpleNamespace(
            map_id=woods,
            player_coordinates=(17, 38),
            controllable=True,
            transitions=(reverse, forward),
            warps=(),
        )
        graph = WorldMapGraph(
            (
                WorldEdge(woods, route104, "warp", ((14, 5),), ((10, 30),)),
                WorldEdge(route104, rustboro, "connection", ((0, 0),), ((0, 59),)),
            )
        )
        navigator = Mock()
        navigator.plan.side_effect = lambda start, goal, algorithm: SimpleNamespace(
            metrics=SimpleNamespace(
                encounter_opportunities=0,
                total_route_cost=1 if goal.warp is reverse else 40,
                movement_actions=1 if goal.warp is reverse else 40,
            )
        )

        with (
            patch("modules.world_navigation.get_world_map_graph", return_value=graph),
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.transition_world_route",
                return_value=WorldRoute((route104, rustboro), (), 10),
            ),
        ):
            selected = _observed_exit_goal(world, navigator, SemanticTarget.map(rustboro))

        self.assertIs(selected.warp, forward)

    def test_goal_route_quality_prefers_staircase_over_cheap_cyclic_exit(self):
        """The autonomous 1F boundary must choose forward world progress."""
        from modules.map_path import Direction
        from modules.overworld import OverworldObservation, TileObservation, WarpObservation
        from modules.world_navigation import WorldEdge, WorldMapGraph

        house_1f, outside, house_2f = (1, 2), (1, 1), (1, 3)
        staircase = WarpObservation((house_1f, (2, 2)), (house_2f, (2, 7)))
        door = WarpObservation((house_1f, (2, 8)), (outside, (10, 5)))
        world = OverworldObservation(
            house_1f,
            (2, 7),
            Direction.South,
            True,
            tuple(
                TileObservation((house_1f, coordinate), False, frozenset(Direction))
                for coordinate in ((2, 7), (2, 8), (2, 2))
            ),
            (staircase, door),
            (),
            (),
        )
        graph = WorldMapGraph(
            (
                WorldEdge(house_1f, house_2f, "warp", ((2, 2),), ((2, 7),)),
                WorldEdge(house_1f, outside, "warp", ((2, 8),), ((10, 5),)),
                WorldEdge(outside, house_1f, "warp", ((10, 5),), ((2, 8),)),
            )
        )
        navigator = Mock()
        navigator.plan.side_effect = lambda start, goal, algorithm: SimpleNamespace(
            metrics=SimpleNamespace(
                encounter_opportunities=0,
                total_route_cost=5 if goal.warp is staircase else 2,
                movement_actions=5 if goal.warp is staircase else 2,
            )
        )

        with patch("modules.navigation.get_world_map_graph", return_value=graph):
            selected = _observed_exit_goal(world, navigator, SemanticTarget.interaction(house_2f, "wall-clock"))

        self.assertIs(selected.warp, staircase)

    def test_semantic_exit_selection_checks_local_reachability_before_downstream_cost(self):
        from modules.map_path import Direction
        from modules.navigation import NavigationError
        from modules.overworld import OverworldObservation, TileObservation, WarpObservation
        from modules.world_navigation import WorldRoute

        source = (25, 40)
        locally_blocked = WarpObservation((source, (2, 8)), ((1, 1), (0, 0)))
        locally_reachable = WarpObservation((source, (8, 1)), ((9, 9), (0, 0)))
        world = OverworldObservation(
            source,
            (2, 7),
            Direction.South,
            True,
            tuple(
                TileObservation((source, coordinate), False, frozenset(Direction))
                for coordinate in ((2, 7), (2, 8), (8, 1))
            ),
            (locally_blocked, locally_reachable),
            (),
            (),
        )
        navigator = Mock()

        def plan(_start, goal, algorithm):
            if goal.warp is locally_blocked:
                raise NavigationError("local route unavailable")
            return SimpleNamespace(
                metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=5, movement_actions=5)
            )

        navigator.plan.side_effect = plan
        target = SemanticTarget.map((9, 9))
        with (
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.transition_world_route",
                side_effect=lambda warp, _target, _graph: WorldRoute(
                    (source,), (), 1 if warp is locally_blocked else 20
                ),
            ),
        ):
            selected = _observed_exit_goal(world, navigator, target)
        self.assertIs(selected.warp, locally_reachable)

    def test_unreachable_progression_connection_can_use_indirect_warp(self):
        """A disconnected map section may require an interior warp first."""
        from modules.navigation import NavigationError
        from modules.world_navigation import WorldEdge, WorldMapGraph, WorldRoute

        source = (25, 40)
        target_map = (25, 41)
        detour_map = (25, 42)
        wrong_boundary_map = (25, 43)
        direct = MapConnectionObservation((source, (3, 0)), (target_map, (3, 9)), required_facing=Direction.North)
        detour = WarpObservation((source, (2, 1)), (detour_map, (1, 1)))
        wrong_boundary = MapConnectionObservation(
            (source, (4, 1)), (wrong_boundary_map, (4, 9)), required_facing=Direction.East
        )
        world = OverworldObservation(
            source,
            (2, 2),
            Direction.South,
            True,
            tuple(
                TileObservation((source, coordinate), False, frozenset(Direction))
                for coordinate in ((2, 2), direct.entry[1], detour.entry[1], wrong_boundary.entry[1])
            ),
            (detour,),
            (),
            (),
            transitions=(direct, detour, wrong_boundary),
        )
        graph = WorldMapGraph(
            (
                WorldEdge(source, target_map, "connection", ((3, 0),), ((3, 9),)),
                WorldEdge(detour_map, target_map, "connection", ((1, 1),), ((1, 9),)),
                WorldEdge(source, wrong_boundary_map, "connection", ((4, 1),), ((4, 9),)),
                WorldEdge(wrong_boundary_map, target_map, "connection", ((4, 9),), ((4, 0),)),
            )
        )
        navigator = Mock()

        def plan(_start, goal, algorithm):
            if goal.warp is direct or goal.warps:
                raise NavigationError("direct section is unreachable")
            return SimpleNamespace(
                metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=1, movement_actions=1)
            )

        navigator.plan.side_effect = plan
        with (
            patch("modules.world_navigation.get_world_map_graph", return_value=graph),
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.transition_world_route",
                side_effect=lambda warp, _target, _graph: (
                    WorldRoute((target_map,), (), 0) if warp is direct else WorldRoute((detour_map, target_map), (), 10)
                ),
            ),
        ):
            selected = _observed_exit_goal(world, navigator, SemanticTarget.map(target_map))

        self.assertIsNotNone(selected)
        self.assertIs(selected.warp, detour)

    def test_semantic_target_with_no_known_relevant_exit_does_not_escape_unrelated(self):
        from modules.map_path import Direction
        from modules.overworld import OverworldObservation, TileObservation, WarpObservation

        source_map = (25, 40)
        warp = WarpObservation((source_map, (2, 8)), ((1, 1), (0, 0)))
        world = OverworldObservation(
            source_map,
            (2, 7),
            Direction.South,
            True,
            (
                TileObservation((source_map, (2, 7)), False, frozenset(Direction)),
                TileObservation((source_map, (2, 8)), False, frozenset(Direction)),
            ),
            (warp,),
            (),
            (),
        )
        navigator = Mock()
        with patch(
            "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
            return_value=TransitionRelevance.IRRELEVANT,
        ):
            self.assertIsNone(_observed_exit_goal(world, navigator, SemanticTarget.map((9, 9))))

    def test_semantic_exit_selection_includes_observed_map_connection(self):
        """Live campaign selection must pass a boundary transition to tactics."""
        from modules.navigation import GoalAwareNavigator
        from modules.world_navigation import WorldEdge, WorldMapGraph

        source_map, route101 = (0, 9), (0, 16)
        connection = MapConnectionObservation((source_map, (3, 3)), (route101, (3, 0)), required_facing=Direction.South)
        world = OverworldObservation(
            source_map,
            (3, 2),
            Direction.South,
            True,
            tuple(
                TileObservation((source_map, coordinate), False, frozenset(Direction))
                for coordinate in ((3, 2), (3, 3))
            ),
            (),
            (),
            (),
            transitions=(connection,),
        )
        graph = WorldMapGraph((WorldEdge(source_map, route101, "connection", ((3, 3),), ((3, 0),)),))
        navigator = Mock()
        navigator.plan.return_value = SimpleNamespace(
            metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=1, movement_actions=1)
        )

        with patch("modules.navigation.get_world_map_graph", return_value=graph):
            selected = _observed_exit_goal(world, navigator, SemanticTarget.map(route101))

        self.assertIsNotNone(selected)
        self.assertIs(selected.warp, connection)
        self.assertEqual(selected.warp.kind, "map_connection")

    def test_semantic_exit_selection_follows_world_route_after_map_transition(self):
        """A return objective must not select the just-completed edge back."""
        from modules.world_navigation import WorldEdge, WorldMapGraph, WorldRoute

        oldale, route103, route101, lab = (0, 9), (0, 18), (0, 16), (0, 10)
        reverse = MapConnectionObservation((oldale, (1, 0)), (route103, (1, 20)), required_facing=Direction.North)
        forward = MapConnectionObservation((oldale, (3, 0)), (route101, (3, 20)), required_facing=Direction.North)
        world = OverworldObservation(
            oldale,
            (2, 1),
            Direction.North,
            True,
            tuple(
                TileObservation((oldale, coordinate), False, frozenset(Direction))
                for coordinate in ((1, 0), (2, 1), (3, 0))
            ),
            (),
            (),
            (),
            transitions=(reverse, forward),
        )
        graph = WorldMapGraph(
            (
                WorldEdge(oldale, route103, "connection", ((1, 0),), ((1, 20),), estimated_cost=1),
                WorldEdge(oldale, route101, "connection", ((3, 0),), ((3, 20),), estimated_cost=1),
                WorldEdge(route101, lab, "connection", ((3, 0),), ((3, 20),), estimated_cost=1),
            )
        )
        navigator = Mock()
        navigator.plan.return_value = SimpleNamespace(
            metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=1, movement_actions=1)
        )

        with (
            patch("modules.world_navigation.get_world_map_graph", return_value=graph),
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.transition_world_route",
                return_value=WorldRoute((route101, lab), (), 1),
            ),
        ):
            selected = _observed_exit_goal(
                world,
                navigator,
                SemanticTarget.map(lab),
                {"previous_transition": (route103, oldale)},
            )

        self.assertIs(selected.warp, forward)

    def test_aligned_map_connection_is_one_search_and_selects_cheapest_member(self):
        from modules.navigation import GoalAwareNavigator, NavigationWorld
        from modules.overworld import WarpObservation
        from modules.world_navigation import WorldEdge, WorldMapGraph

        source_map, target_map, detour_map = (50, 0), (50, 1), (50, 2)
        connections = tuple(
            MapConnectionObservation(
                (source_map, (x, 0)),
                (target_map, (x + 2, 9)),
                required_facing=Direction.North,
            )
            for x in range(10)
        )
        ordinary_warp = WarpObservation((source_map, (0, 3)), (detour_map, (0, 0)))
        world = OverworldObservation(
            source_map,
            (7, 2),
            Direction.North,
            True,
            tuple(TileObservation((source_map, (x, y)), False, frozenset(Direction)) for x, y in ((7, 1), (7, 2))),
            (ordinary_warp,),
            (),
            (),
            transitions=(ordinary_warp,) + connections,
        )
        navigator = GoalAwareNavigator(NavigationWorld.from_overworld(world))
        original_plan = navigator.plan
        calls = []

        def counted_plan(start, goal, *, algorithm):
            calls.append(goal)
            return original_plan(start, goal, algorithm=algorithm)

        navigator.plan = counted_plan
        graph = WorldMapGraph(
            (
                WorldEdge(
                    source_map,
                    target_map,
                    "connection",
                    tuple(connection.entry[1] for connection in connections),
                    tuple(connection.destination[1] for connection in connections),
                    estimated_cost=1,
                ),
                WorldEdge(source_map, detour_map, "warp", ((0, 3),), ((0, 0),), estimated_cost=50),
                WorldEdge(detour_map, target_map, "warp", ((0, 0),), ((0, 0),), estimated_cost=50),
            )
        )
        with patch("modules.navigation.get_world_map_graph", return_value=graph):
            selected = _observed_exit_goal(world, navigator, SemanticTarget.map(target_map))

        grouped_calls = [goal for goal in calls if goal.warps]
        ordinary_calls = [goal for goal in calls if not goal.warps]
        self.assertEqual(len(grouped_calls), 1)
        self.assertEqual(len(grouped_calls[0].warps), 10)
        self.assertEqual(len(ordinary_calls), 0)
        self.assertIs(selected.warp, connections[7])

    def test_meet_rival_print_tiles(self):
        from modules.navigation import NavigationWorld

        # This test is just for debugging
        # In a real environment, we would use the emulator context
        # But here we can mock the world or inspect the environment
        print("DEBUG: Inspecting tiles around (5,9)")
        # We need to get the world. The test has access to world if I pass it?
        # Actually I can just construct the world from the map data
        # But this is hard.
        pass

        metadata = SimpleNamespace(
            objects=(SimpleNamespace(script_symbol="LittlerootTown_MaysHouse_2F_EventScript_RivalsPokeBall"),),
            bg_events=(),
        )
        with (
            patch(
                "modules.nuzlocke.emerald_capabilities._player_house_map",
                return_value=MapRSE.LITTLEROOT_TOWN_MAYS_HOUSE_2F,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities._rival_house_map",
                return_value=MapRSE.LITTLEROOT_TOWN_BRENDANS_HOUSE_2F,
            ),
            patch("modules.nuzlocke.emerald_capabilities._opening_gender", return_value="female"),
            patch("modules.nuzlocke.emerald_capabilities.get_map_metadata", return_value=metadata),
        ):
            target = _semantic_target_for_objective("meet_rival")
        self.assertEqual(target.kind, SemanticTargetKind.INTERACTION)
        self.assertEqual(target.target_map, MapRSE.LITTLEROOT_TOWN_BRENDANS_HOUSE_2F.value)
        self.assertEqual(target.interaction_id, "LittlerootTown_MaysHouse_2F_EventScript_RivalsPokeBall")

    def test_rescue_birch_targets_route_101_birch_bag_interaction(self):
        target = _semantic_target_for_objective("rescue_birch")
        self.assertEqual(target.kind, SemanticTargetKind.INTERACTION)
        self.assertEqual(target.target_map, MapRSE.ROUTE101.value)
        self.assertEqual(target.interaction_id, "Route101_EventScript_BirchsBag")

    def test_introductory_rival_targets_route_103_rival_trigger(self):
        target = _semantic_target_for_objective("complete_intro_rival")
        self.assertEqual(target.kind, SemanticTargetKind.INTERACTION)
        self.assertEqual(target.target_map, MapRSE.ROUTE103.value)
        self.assertEqual(target.interaction_id, "Route103_EventScript_Rival")

    def test_receive_pokedex_targets_birch_lab_map(self):
        target = _semantic_target_for_objective("receive_pokedex")
        self.assertEqual(target.kind, SemanticTargetKind.MAP)
        self.assertEqual(
            target.target_map,
            MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value,
        )
        self.assertIsNone(target.interaction_id)

    def test_receive_pokedex_world_route_returns_through_littleroot(self):
        from modules.world_navigation import WorldEdge, WorldMapGraph

        route103 = MapRSE.ROUTE103.value
        oldale = MapRSE.OLDALE_TOWN.value
        route101 = MapRSE.ROUTE101.value
        littleroot = MapRSE.LITTLEROOT_TOWN.value
        lab = MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value
        graph = WorldMapGraph(
            (
                WorldEdge(route103, oldale, "connection", ((9, 21),), ((9, 0),), estimated_cost=22),
                WorldEdge(oldale, route101, "connection", ((9, 19),), ((9, 0),), estimated_cost=20),
                WorldEdge(route101, littleroot, "connection", ((9, 28),), ((9, 0),), estimated_cost=30),
                WorldEdge(littleroot, lab, "warp", ((10, 8),), ((6, 7),), estimated_cost=10),
            )
        )

        self.assertEqual(
            graph.route(route103, lab).maps,
            (route103, oldale, route101, littleroot, lab),
        )

    def test_receive_pokedex_littleroot_local_target_selects_lab_warp_only(self):
        littleroot = MapRSE.LITTLEROOT_TOWN.value
        route101 = MapRSE.ROUTE101.value
        lab = MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value
        route101_exit = MapConnectionObservation(
            (littleroot, (10, 1)), (route101, (10, 28)), required_facing=Direction.North
        )
        lab_entry = WarpObservation((littleroot, (10, 8)), (lab, (6, 7)))
        world = OverworldObservation(
            littleroot,
            (10, 4),
            Direction.South,
            True,
            tuple(
                TileObservation((littleroot, coordinate), False, frozenset(Direction))
                for coordinate in ((10, 1), (10, 4), (10, 8))
            ),
            (lab_entry,),
            (),
            (),
            transitions=(route101_exit, lab_entry),
        )
        navigator = Mock()
        navigator.plan.return_value = SimpleNamespace(
            metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=4, movement_actions=4)
        )

        selected = _observed_local_destination_goal(world, navigator, lab)

        self.assertIsNotNone(selected)
        self.assertIs(selected.warp, lab_entry)
        self.assertEqual(selected.destination_map, lab)
        self.assertEqual(navigator.plan.call_count, 1)

    def test_receive_pokedex_littleroot_local_target_does_not_use_route101_fallback(self):
        littleroot = MapRSE.LITTLEROOT_TOWN.value
        route101 = MapRSE.ROUTE101.value
        route101_exit = MapConnectionObservation(
            (littleroot, (10, 1)), (route101, (10, 28)), required_facing=Direction.North
        )
        world = OverworldObservation(
            littleroot,
            (10, 4),
            Direction.South,
            True,
            (TileObservation((littleroot, (10, 4)), False, frozenset(Direction)),),
            (),
            (),
            (),
            transitions=(route101_exit,),
        )

        self.assertIsNone(
            _observed_local_destination_goal(world, Mock(), MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value)
        )

    def test_petalburg_wally_target_selects_gym_warp_over_east_route(self):
        city = MapRSE.PETALBURG_CITY.value
        route104 = MapRSE.ROUTE104.value
        route102 = MapRSE.ROUTE102.value
        gym = MapRSE.PETALBURG_CITY_GYM.value
        west = MapConnectionObservation((city, (0, 10)), (route104, (99, 10)))
        east = MapConnectionObservation((city, (29, 10)), (route102, (0, 10)))
        gym_warp = WarpObservation((city, (15, 8)), (gym, (4, 108)))
        world = OverworldObservation(
            city,
            (10, 10),
            Direction.East,
            True,
            tuple(
                TileObservation((city, coordinate), False, frozenset(Direction))
                for coordinate in ((10, 10), west.entry[1], east.entry[1], gym_warp.entry[1])
            ),
            (gym_warp,),
            (),
            (),
            transitions=(west, east, gym_warp),
        )
        graph = WorldMapGraph(
            (
                WorldEdge(city, route104, "connection", (), (), estimated_cost=10),
                WorldEdge(city, route102, "connection", (), (), estimated_cost=10),
                WorldEdge(city, gym, "warp", (), (), estimated_cost=10),
                WorldEdge(route104, city, "connection", (), (), estimated_cost=10),
                WorldEdge(route102, city, "connection", (), (), estimated_cost=10),
            )
        )
        navigator = Mock()
        navigator.plan.return_value = SimpleNamespace(
            destination=gym_warp.entry,
            metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=7, movement_actions=7),
        )

        with (
            patch("modules.world_navigation.get_world_map_graph", return_value=graph),
            patch("modules.navigation.get_world_map_graph", return_value=graph),
        ):
            selected = _observed_exit_goal(
                world,
                navigator,
                _semantic_target_for_objective("complete_petalburg_wally"),
            )

        self.assertIsNotNone(selected)
        self.assertIs(selected.warp, gym_warp)
        self.assertEqual(selected.destination_map, gym)

    def test_receive_pokedex_waits_for_rom_owned_lab_event_after_entry(self):
        action = choose_emerald_observation_action(
            EmeraldObservation(
                game_state=GameState.OVERWORLD,
                ui_mode="OVERWORLD",
                title_actionable=False,
                startup_tasks=(),
                native_task_state=(None, None, None),
                script_stack=(),
                map_id=MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value,
                coordinates=(6, 7),
                controllable=False,
                dialogue_actionable=False,
                dialogue_lifecycle_active=False,
                menu=None,
                naming=None,
                confirmation=None,
                starter_selection=None,
                gender_task=None,
                rom_owned_movement=True,
                clock_interaction=None,
                clock_target=None,
                campaign_facts=(),
                overworld=None,
                objective_id="receive_pokedex",
                semantic_target=_semantic_target_for_objective("receive_pokedex"),
            )
        )
        self.assertIs(action, EmeraldCampaignAction.WAIT)

    def test_native_script_wait_owns_controllable_lab_frame(self):
        action = choose_emerald_observation_action(
            EmeraldObservation(
                game_state=GameState.OVERWORLD,
                ui_mode="OVERWORLD",
                title_actionable=False,
                startup_tasks=(),
                native_task_state=("WaitForMovementFinish", "GiveStarterEvent", True),
                script_stack=("GiveStarterEvent",),
                map_id=MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value,
                coordinates=(6, 5),
                controllable=True,
                dialogue_actionable=False,
                dialogue_lifecycle_active=False,
                menu=None,
                naming=None,
                confirmation=None,
                starter_selection=None,
                gender_task=None,
                rom_owned_movement=False,
                clock_interaction=None,
                clock_target=None,
                campaign_facts=(),
                overworld=SimpleNamespace(controllable=True),
                objective_id="receive_pokedex",
                semantic_target=_semantic_target_for_objective("receive_pokedex"),
            )
        )
        self.assertIs(action, EmeraldCampaignAction.WAIT)

    def test_native_clock_task_remains_actionable_during_script_wait(self):
        action = choose_emerald_observation_action(
            EmeraldObservation(
                game_state=GameState.OVERWORLD,
                ui_mode="OVERWORLD",
                title_actionable=False,
                startup_tasks=("Task_SetClock_HandleInput",),
                native_task_state=("SetClock", "PlayersHouse_2F_EventScript_SetWallClock", True),
                script_stack=("PlayersHouse_2F_EventScript_SetWallClock",),
                map_id=MapRSE.LITTLEROOT_TOWN_MAYS_HOUSE_2F.value,
                coordinates=(3, 2),
                controllable=True,
                dialogue_actionable=False,
                dialogue_lifecycle_active=False,
                menu=None,
                naming=None,
                confirmation=None,
                starter_selection=None,
                gender_task=None,
                rom_owned_movement=False,
                clock_interaction=("Task_SetClock_HandleInput", 0, 12, 0, 0),
                clock_target=None,
                campaign_facts=(("wall_clock_set", False),),
                overworld=SimpleNamespace(controllable=True),
                objective_id="set_wall_clock",
                semantic_target=_semantic_target_for_objective("set_wall_clock"),
            )
        )
        self.assertIs(action, EmeraldCampaignAction.ADVANCE_CLOCK)

    def test_navigation_does_not_plan_while_native_script_owns_frame(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        cached_loop = Mock()
        cache = {"overworld": ((None, (6, 5)), cached_loop)}
        with (
            patch.object(capabilities, "_rom_script_is_active", return_value=True),
            patch.object(capabilities, "perceive_overworld") as perceive_overworld,
            patch.object(capabilities, "_observed_exit_goal") as observed_exit_goal,
        ):
            progression = capabilities.observation_driven_overworld_progression(execution_cache=cache)
            next(progression)

        perceive_overworld.assert_not_called()
        observed_exit_goal.assert_not_called()
        cached_loop.close.assert_called_once_with()
        self.assertNotIn("overworld", cache)

    def test_navigation_resumes_after_native_script_releases_frame(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        current = OverworldObservation(
            MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value,
            (6, 5),
            Direction.North,
            True,
            (),
            (),
            (),
            (),
        )
        with (
            patch.object(capabilities, "_rom_script_is_active", side_effect=(True, False)),
            patch.object(capabilities, "perceive_overworld", return_value=current),
            patch.object(capabilities, "_observed_exit_goal", return_value=None) as observed_exit_goal,
        ):
            progression = capabilities.observation_driven_overworld_progression()
            next(progression)
            next(progression)

        observed_exit_goal.assert_called_once()

    def test_pokedex_completion_waits_for_native_script_to_settle(self):
        from modules.nuzlocke import emerald_capabilities as capabilities

        def observation(native_active):
            return SimpleNamespace(
                map_id=None,
                dialogue_lifecycle_active=False,
                native_task_state=("WaitForMovementFinish", "GiveStarterEvent", native_active),
                campaign_facts=(
                    ("pokedex_received", True),
                    ("pokeballs_received", True),
                    ("pokeballs_ready", True),
                ),
                overworld=None,
                controllable=False,
                dialogue_actionable=False,
                game_state=GameState.UNKNOWN,
                starter_selection=None,
                confirmation=None,
                naming=None,
                menu=None,
                ui_mode="UNKNOWN",
                title_actionable=False,
                gender_task=None,
                semantic_target=None,
                clock_interaction=None,
                clock_target=None,
            )

        with (
            patch.object(capabilities, "_emerald_observation", side_effect=(observation(True), observation(False))),
            patch.object(capabilities, "choose_emerald_observation_action", return_value=EmeraldCampaignAction.WAIT),
        ):
            campaign = capabilities.observation_driven_emerald_campaign("receive_pokedex")
            next(campaign)
            with self.assertRaises(StopIteration):
                next(campaign)

    def test_lab_target_prevents_oldale_return_to_route103(self):
        from modules.world_navigation import WorldEdge, WorldMapGraph

        route103 = MapRSE.ROUTE103.value
        oldale = MapRSE.OLDALE_TOWN.value
        route101 = MapRSE.ROUTE101.value
        littleroot = MapRSE.LITTLEROOT_TOWN.value
        lab = MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value
        north = MapConnectionObservation((oldale, (9, 0)), (route103, (9, 21)), required_facing=Direction.North)
        south = MapConnectionObservation((oldale, (9, 19)), (route101, (9, 0)), required_facing=Direction.South)
        world = OverworldObservation(
            oldale,
            (9, 0),
            Direction.South,
            True,
            (TileObservation((oldale, (9, 0)), False, frozenset(Direction)),),
            (),
            (),
            (),
            transitions=(north, south),
        )
        graph = WorldMapGraph(
            (
                WorldEdge(oldale, route103, "connection", ((9, 0),), ((9, 21),), estimated_cost=22),
                WorldEdge(route103, oldale, "connection", ((9, 21),), ((9, 0),), estimated_cost=22),
                WorldEdge(oldale, route101, "connection", ((9, 19),), ((9, 0),), estimated_cost=20),
                WorldEdge(route101, littleroot, "connection", ((9, 28),), ((9, 0),), estimated_cost=30),
                WorldEdge(littleroot, lab, "warp", ((10, 8),), ((6, 7),), estimated_cost=10),
            )
        )
        navigator = Mock()
        navigator.plan.side_effect = lambda _start, goal, algorithm: SimpleNamespace(
            destination=goal.warp.entry,
            metrics=SimpleNamespace(
                encounter_opportunities=0,
                total_route_cost=0 if goal.warp is north else 19,
                movement_actions=0 if goal.warp is north else 19,
            ),
        )

        with patch("modules.navigation.get_world_map_graph", return_value=graph):
            selected = _observed_exit_goal(world, navigator, _semantic_target_for_objective("receive_pokedex"))

        self.assertIs(selected.warp, south)

    def test_lab_target_selects_oldale_from_route103(self):
        route103 = MapRSE.ROUTE103.value
        oldale = MapRSE.OLDALE_TOWN.value
        connection = MapConnectionObservation((route103, (9, 21)), (oldale, (9, 0)), required_facing=Direction.South)
        world = OverworldObservation(
            route103,
            (9, 20),
            Direction.South,
            True,
            (TileObservation((route103, (9, 20)), False, frozenset(Direction)),),
            (),
            (),
            (),
            transitions=(connection,),
        )
        navigator = Mock()
        navigator.plan.return_value = SimpleNamespace(
            destination=connection.entry,
            metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=0, movement_actions=0),
        )
        with (
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.transition_world_route",
                return_value=SimpleNamespace(estimated_cost=80),
            ),
        ):
            selected = _observed_exit_goal(world, navigator, _semantic_target_for_objective("receive_pokedex"))

        self.assertIs(selected.warp, connection)

    def test_unrelated_targetless_objective_remains_targetless(self):
        self.assertIsNone(_semantic_target_for_objective("obtain_starter"))

    def test_rescue_birch_bag_target_uses_existing_affordance_and_interaction_planning(self):
        from modules.navigation import GoalAwareNavigator, NavigationWorld

        map_id = MapRSE.ROUTE101.value
        bag_location = (map_id, (7, 14))
        activation_location = (map_id, (7, 15))
        trigger = TriggerObservation(
            "object:3:Route101_EventScript_BirchsBag",
            frozenset({bag_location}),
            frozenset({activation_location}),
            kind="object_interaction",
            script_symbol="Route101_EventScript_BirchsBag",
            affordance_id="Route101_EventScript_BirchsBag",
            activation_requirements=((activation_location, Direction.North),),
        )
        world = OverworldObservation(
            map_id,
            (7, 16),
            Direction.North,
            True,
            tuple(
                TileObservation((map_id, coordinate), False, frozenset(Direction))
                for coordinate in ((7, 14), (7, 15), (7, 16))
            ),
            (),
            (),
            (trigger,),
        )

        target = _semantic_target_for_objective("rescue_birch")
        goal = _observed_interaction_goal(world, target)
        plan = GoalAwareNavigator(NavigationWorld.from_overworld(world)).plan(
            (map_id, (7, 16)),
            goal,
        )

        self.assertEqual(goal, ActivateTrigger(trigger.trigger_id))
        self.assertEqual(plan.destination, activation_location)
        self.assertTrue(
            GoalAwareNavigator(NavigationWorld.from_overworld(world)).satisfies(
                plan.destination,
                Direction.North,
                goal,
            )
        )
        self.assertFalse(
            GoalAwareNavigator(NavigationWorld.from_overworld(world)).satisfies(
                plan.destination,
                Direction.South,
                goal,
            )
        )

    def test_wall_clock_campaign_target_is_a_world_interaction_target(self):
        house = SimpleNamespace(value=(1, 3))
        with patch("modules.nuzlocke.emerald_capabilities._player_house_map", return_value=house):
            target = _semantic_target_for_objective("set_wall_clock")

        self.assertEqual(target.target_map, (1, 3))
        self.assertEqual(target.interaction_id, "wall_clock")

    def test_current_map_semantic_interaction_resolves_to_observed_affordance(self):
        map_id = (1, 3)
        trigger = TriggerObservation(
            "bg:clock",
            frozenset({(map_id, (2, 2))}),
            frozenset({(map_id, (2, 3))}),
            kind="bg_script",
            script_symbol="MaysHouse_EventScript_WallClock",
            affordance_id="MaysHouse_EventScript_WallClock",
            activation_requirements=(((map_id, (2, 3)), Direction.North),),
        )
        world = OverworldObservation(
            map_id,
            (2, 3),
            Direction.North,
            True,
            tuple(
                TileObservation((map_id, coordinate), False, frozenset(Direction)) for coordinate in ((2, 2), (2, 3))
            ),
            (),
            (),
            (trigger,),
        )

        goal = _observed_interaction_goal(
            world,
            SemanticTarget.interaction(map_id, "MaysHouse_EventScript_WallClock"),
        )

        self.assertEqual(goal, ActivateTrigger("bg:clock"))

        hidden = replace(trigger, condition_active=False)
        self.assertIsNone(
            _observed_interaction_goal(
                replace(world, triggers=(hidden,)),
                SemanticTarget.interaction(map_id, "MaysHouse_EventScript_WallClock"),
            )
        )

    def test_pokemart_clerk_alias_resolves_concrete_emerald_clerk_script(self):
        map_id = MapRSE.OLDALE_TOWN_MART.value
        trigger = TriggerObservation(
            "object:clerk",
            frozenset({(map_id, (4, 3))}),
            frozenset({(map_id, (4, 4))}),
            kind="object_interaction",
            script_symbol="OldaleTown_Mart_EventScript_Clerk",
            affordance_id="OldaleTown_Mart_EventScript_Clerk",
        )
        world = OverworldObservation(
            map_id,
            (4, 4),
            Direction.North,
            True,
            (TileObservation((map_id, (4, 4)), False, frozenset(Direction)),),
            (),
            (),
            (trigger,),
        )

        self.assertEqual(
            _observed_interaction_goal(
                world,
                SemanticTarget.interaction(map_id, "pokemart_clerk"),
            ),
            ActivateTrigger("object:clerk"),
        )

    def test_current_map_semantic_interaction_uses_static_affordance_during_spawn_gap(self):
        map_id = MapRSE.ROUTE103.value
        trigger = TriggerObservation(
            "introductory_rival",
            frozenset({(map_id, (10, 3))}),
            frozenset(
                {
                    (map_id, (10, 2)),
                    (map_id, (11, 3)),
                    (map_id, (10, 4)),
                    (map_id, (9, 3)),
                }
            ),
            kind="semantic_object",
            affordance_id="Route103_EventScript_Rival",
        )
        world = OverworldObservation(
            map_id,
            (10, 2),
            Direction.South,
            True,
            (TileObservation((map_id, (10, 2)), False, frozenset(Direction)),),
            (),
            (),
            (trigger,),
        )

        self.assertEqual(
            _observed_interaction_goal(
                world,
                SemanticTarget.interaction(map_id, "Route103_EventScript_Rival"),
            ),
            ActivateTrigger("introductory_rival"),
        )

        # The live object scan and semantic binding can both describe the
        # same ROM interaction.  Campaign identity must win over the
        # ephemeral object trigger.
        generic_runtime = replace(
            trigger,
            trigger_id="object:2:Route103_EventScript_Rival",
            kind="object_interaction",
        )
        with_both = replace(world, triggers=(generic_runtime, trigger))
        self.assertEqual(
            _observed_interaction_goal(
                with_both,
                SemanticTarget.interaction(map_id, "Route103_EventScript_Rival"),
            ),
            ActivateTrigger("introductory_rival"),
        )

        # Static activation geometry is also the valid pre-battle fallback
        # while the runtime object has not spawned yet.
        static_only = replace(world, triggers=(replace(trigger, locations=frozenset()),))
        self.assertEqual(
            _observed_interaction_goal(
                static_only,
                SemanticTarget.interaction(map_id, "Route103_EventScript_Rival"),
            ),
            ActivateTrigger("introductory_rival"),
        )

        # Once the ROM has reported completion, that same static geometry is
        # stale and must not reclaim the campaign objective.
        self.assertIsNone(
            _observed_interaction_goal(
                static_only,
                SemanticTarget.interaction(map_id, "Route103_EventScript_Rival"),
                completion_observed=True,
            )
        )

    def test_pokeball_interaction_does_not_reopen_after_receipt(self):
        map_id = MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value
        trigger = TriggerObservation(
            "early_pokeballs",
            frozenset({(map_id, (6, 4))}),
            frozenset({(map_id, (6, 5))}),
            kind="semantic_object",
            affordance_id="LittlerootTown_ProfessorBirchsLab_EventScript_Birch",
        )
        world = OverworldObservation(
            map_id,
            (6, 5),
            Direction.North,
            True,
            (TileObservation((map_id, (6, 5)), False, frozenset(Direction)),),
            (),
            (),
            (trigger,),
        )

        self.assertIsNone(
            _observed_interaction_goal(
                world,
                SemanticTarget.interaction(map_id, "early_pokeballs"),
                completion_observed=True,
            )
        )

    def test_transition_classifier_exposes_relevance_and_blocking(self):
        from modules.overworld import WarpObservation
        from modules.world_navigation import WorldMapGraph, WorldEdge

        graph = WorldMapGraph((WorldEdge((1, 1), (9, 9), "warp", ((0, 0),), ((0, 0),)),))
        target = SemanticTarget.map((9, 9))
        relevant = WarpObservation(((0, 0), (0, 0)), ((1, 1), (0, 0)))
        unrelated = WarpObservation(((0, 0), (1, 0)), ((4, 4), (0, 0)))
        self.assertIs(
            classify_transition_relevance(relevant, target, graph),
            TransitionRelevance.RELEVANT,
        )
        self.assertIs(
            classify_transition_relevance(unrelated, target, graph),
            TransitionRelevance.IRRELEVANT,
        )
        self.assertIs(
            classify_transition_relevance(relevant, target, graph, currently_reachable=False),
            TransitionRelevance.BLOCKED,
        )
        self.assertIs(
            classify_transition_relevance(relevant, None, graph),
            TransitionRelevance.UNKNOWN,
        )


class EmeraldCampaignLifecycleTests(unittest.TestCase):
    def observation(
        self,
        state,
        *,
        fast=False,
        setup=False,
        dialogue=False,
        cursor=None,
        menu=None,
        option_value=None,
        gender_task=None,
    ):
        if menu is None and state is OpeningSequenceState.MAIN_MENU and cursor is not None:
            items = (EmeraldMainMenuItem.NEW_GAME, EmeraldMainMenuItem.OPTIONS)
            menu = EmeraldMenuObservation(
                EmeraldMenuKind.MAIN_MENU,
                cursor,
                items[cursor] if 0 <= cursor < len(items) else None,
                True,
                "Task_HandleMainMenuInput",
                cursor,
                0,
            )
        if menu is None and state is OpeningSequenceState.OPTIONS_MENU:
            row = 0 if cursor is None else cursor
            value = 2 if fast else (1 if option_value is None else option_value)
            menu = EmeraldMenuObservation(
                EmeraldMenuKind.OPTIONS_MENU,
                row,
                tuple(EmeraldOptionsItem)[row] if 0 <= row < len(EmeraldOptionsItem) else None,
                True,
                "Task_OptionMenuProcessInput",
                row,
                None,
                (value, 0, 0, 0, 0, 0),
            )
        return EmeraldCampaignObservation(
            state,
            fast,
            setup,
            dialogue,
            gender_task,
            cursor,
            False,
            menu,
        )

    def run_generator(self, observations, *, task_active=True, dialogue_step=None):
        emulator = SimpleNamespace(press_button=Mock())
        fake_context = SimpleNamespace(emulator=emulator, config=SimpleNamespace())
        generator = None
        with (
            patch("modules.nuzlocke.emerald_capabilities.context", fake_context),
            patch("modules.nuzlocke.emerald_capabilities._campaign_observation", side_effect=observations),
            patch("modules.nuzlocke.emerald_capabilities._advance_scripted_input", side_effect=dialogue_step),
        ):
            generator = observation_driven_emerald_campaign()
            for _ in observations:
                next(generator)
        return emulator.press_button

    def test_main_menu_options_is_two_observed_transactions(self):
        presses = self.run_generator(
            [
                self.observation(OpeningSequenceState.MAIN_MENU, cursor=0),
                self.observation(OpeningSequenceState.MAIN_MENU, cursor=1),
                self.observation(OpeningSequenceState.OPTIONS_MENU),
            ]
        )
        self.assertEqual([call.args[0] for call in presses.call_args_list], ["Down", "A", "Right"])

    def test_options_changes_speed_reobserves_fact_then_exits(self):
        presses = self.run_generator(
            [
                self.observation(OpeningSequenceState.OPTIONS_MENU),
                self.observation(OpeningSequenceState.OPTIONS_MENU),
                self.observation(OpeningSequenceState.OPTIONS_MENU, fast=True),
                self.observation(OpeningSequenceState.MAIN_MENU, fast=True, setup=True, cursor=1),
            ]
        )
        self.assertEqual([call.args[0] for call in presses.call_args_list], ["Right", "B"])

    def test_options_moves_toward_text_speed_one_row_per_observation(self):
        presses = self.run_generator(
            [
                self.observation(OpeningSequenceState.OPTIONS_MENU, cursor=3),
                self.observation(OpeningSequenceState.OPTIONS_MENU, cursor=2),
                self.observation(OpeningSequenceState.OPTIONS_MENU, cursor=1),
                self.observation(OpeningSequenceState.OPTIONS_MENU, cursor=0),
                self.observation(OpeningSequenceState.OPTIONS_MENU, cursor=0, fast=True),
            ]
        )
        self.assertEqual(
            [call.args[0] for call in presses.call_args_list],
            ["Up", "Up", "Up", "Right", "B"],
        )

    def test_options_exit_is_not_followed_by_reopening_options(self):
        presses = self.run_generator(
            [
                self.observation(OpeningSequenceState.OPTIONS_MENU, fast=True),
                self.observation(OpeningSequenceState.MAIN_MENU, fast=True, cursor=1),
            ]
        )
        self.assertEqual([call.args[0] for call in presses.call_args_list], ["B", "Up"])
        self.assertNotIn("Down", [call.args[0] for call in presses.call_args_list])

    def test_dialogue_input_is_one_transaction_even_when_uncontrollable(self):
        # The executor only relies on the observation's dialogue predicate;
        # the legacy helper remains responsible for the native wait details.
        with patch(
            "modules.nuzlocke.emerald_capabilities._advance_scripted_input",
            return_value=iter([None]),
        ) as advance_input:
            emulator = SimpleNamespace(press_button=Mock())
            fake_context = SimpleNamespace(emulator=emulator, config=SimpleNamespace())
            with (
                patch("modules.nuzlocke.emerald_capabilities.context", fake_context),
                patch(
                    "modules.nuzlocke.emerald_capabilities._campaign_observation",
                    side_effect=[
                        self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=True),
                        self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=False),
                    ],
                ),
            ):
                generator = observation_driven_emerald_campaign()
                next(generator)
                next(generator)
        advance_input.assert_called_once()

    def test_overworld_dialogue_wait_precedes_controllable_navigation(self):
        """A Mom-style native message wait owns the frame, despite control being returned."""
        emulator = SimpleNamespace(press_button=Mock())
        fake_context = SimpleNamespace(emulator=emulator, config=SimpleNamespace())
        observations = [
            self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=True),
            self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=False),
        ]

        def advance_dialogue():
            fake_context.emulator.press_button("A")
            yield

        with (
            patch("modules.nuzlocke.emerald_capabilities.context", fake_context),
            patch(
                "modules.nuzlocke.emerald_capabilities._campaign_observation",
                side_effect=observations,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.get_game_state",
                return_value=GameState.OVERWORLD,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.player_avatar_is_controllable",
                return_value=True,
            ),
            patch("modules.nuzlocke.emerald_capabilities.perceive_overworld") as perceive_overworld,
            patch(
                "modules.nuzlocke.emerald_capabilities._advance_scripted_input",
                side_effect=lambda *_, **__: advance_dialogue(),
            ) as advance_input,
        ):
            campaign = observation_driven_emerald_campaign()
            next(campaign)
            next(campaign)

        self.assertEqual([call.args[0] for call in emulator.press_button.call_args_list], ["A"])
        advance_input.assert_called_once()
        perceive_overworld.assert_not_called()

    def test_dialogue_transition_does_not_repeat_input(self):
        presses = self.run_generator(
            [
                self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=True),
                self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=True),
                self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=False),
            ],
            dialogue_step=iter([iter([None])]),
        )
        self.assertEqual(presses.call_count, 0)

    def test_next_dialogue_message_is_reobserved_and_advanced_once(self):
        advance = Mock(return_value=iter([None]))
        emulator = SimpleNamespace(press_button=Mock())
        fake_context = SimpleNamespace(emulator=emulator, config=SimpleNamespace())
        with (
            patch("modules.nuzlocke.emerald_capabilities.context", fake_context),
            patch(
                "modules.nuzlocke.emerald_capabilities._campaign_observation",
                side_effect=[
                    self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=True),
                    self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=False),
                    self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=True),
                    self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=True),
                ],
            ),
            patch("modules.nuzlocke.emerald_capabilities._advance_scripted_input", advance),
        ):
            generator = observation_driven_emerald_campaign()
            next(generator)
            next(generator)
            next(generator)
            next(generator)
        self.assertEqual(advance.call_count, 2)

    def test_dialogue_end_is_not_treated_as_dialogue(self):
        presses = self.run_generator(
            [
                self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=True),
                self.observation(OpeningSequenceState.SCRIPTED_INTRO, dialogue=False),
            ],
            dialogue_step=iter([iter([None])]),
        )
        self.assertEqual(presses.call_count, 0)

    def test_failed_menu_transition_does_not_continue_to_a_without_cursor_observation(self):
        presses = self.run_generator(
            [
                self.observation(OpeningSequenceState.MAIN_MENU, cursor=0),
                self.observation(OpeningSequenceState.MAIN_MENU, cursor=0),
            ]
        )
        self.assertEqual([call.args[0] for call in presses.call_args_list], ["Down"])

    def test_unexpected_menu_transition_recalculates_from_new_observation(self):
        presses = self.run_generator(
            [
                self.observation(OpeningSequenceState.MAIN_MENU, cursor=0),
                self.observation(
                    OpeningSequenceState.MAIN_MENU,
                    cursor=2,
                    menu=EmeraldMenuObservation(
                        EmeraldMenuKind.MAIN_MENU,
                        2,
                        EmeraldMainMenuItem.OPTIONS,
                        True,
                        "Task_HandleMainMenuInput",
                        2,
                        1,
                    ),
                ),
                self.observation(
                    OpeningSequenceState.MAIN_MENU,
                    cursor=1,
                    menu=EmeraldMenuObservation(
                        EmeraldMenuKind.MAIN_MENU,
                        1,
                        EmeraldMainMenuItem.NEW_GAME,
                        True,
                        "Task_HandleMainMenuInput",
                        1,
                        1,
                    ),
                ),
            ]
        )
        self.assertEqual([call.args[0] for call in presses.call_args_list], ["Down", "A", "Down"])

    def test_native_standard_message_wait_is_observed_without_controllability(self):
        from modules.nuzlocke.emerald_capabilities import _campaign_observation

        facts = SimpleNamespace(
            text_speed_fast=SimpleNamespace(value=False),
            new_game_setup_complete=SimpleNamespace(value=False),
        )
        campaign_state = SimpleNamespace(campaign_facts=facts)
        native_message_wait = (False, None, True, "WaitForAorBPress", "Std_MsgboxDefault", True, False, False)
        with (
            patch("modules.nuzlocke.campaign_controller.runtime_campaign_state", return_value=campaign_state),
            patch(
                "modules.nuzlocke.emerald_capabilities.EmeraldOpeningCapability._dialogue_state_snapshot",
                return_value=native_message_wait,
            ),
            patch("modules.nuzlocke.emerald_capabilities.get_game_state", return_value=GameState.OVERWORLD),
            patch(
                "modules.nuzlocke.emerald_capabilities.get_opening_sequence_state",
                return_value=OpeningSequenceState.SCRIPTED_INTRO,
            ),
            patch("modules.nuzlocke.emerald_capabilities._active_gender_task", return_value=None),
            patch("modules.nuzlocke.emerald_capabilities._main_menu_cursor", return_value=None),
            patch("modules.nuzlocke.emerald_capabilities.is_field_message_waiting_for_input", return_value=False),
        ):
            observation = _campaign_observation()
        self.assertTrue(observation.dialogue_waiting)

    def test_birch_speech_printer_pause_is_observed_outside_overworld(self):
        from modules.nuzlocke.emerald_capabilities import _campaign_observation

        facts = SimpleNamespace(
            text_speed_fast=SimpleNamespace(value=False),
            new_game_setup_complete=SimpleNamespace(value=False),
        )
        campaign_state = SimpleNamespace(campaign_facts=facts)
        birch_message = (
            True,
            0,
            False,
            None,
            None,
            True,
            False,
            True,
            "Pause",
            ("Task_NewGameBirchSpeech_ThisIsAPokemon",),
            None,
            None,
            None,
            None,
        )
        with (
            patch("modules.nuzlocke.campaign_controller.runtime_campaign_state", return_value=campaign_state),
            patch(
                "modules.nuzlocke.emerald_capabilities.EmeraldOpeningCapability._dialogue_state_snapshot",
                return_value=birch_message,
            ),
            patch("modules.nuzlocke.emerald_capabilities.get_game_state", return_value=GameState.UNKNOWN),
            patch(
                "modules.nuzlocke.emerald_capabilities.get_opening_sequence_state",
                return_value=OpeningSequenceState.SCRIPTED_INTRO,
            ),
            patch("modules.nuzlocke.emerald_capabilities._active_gender_task", return_value=None),
            patch("modules.nuzlocke.emerald_capabilities.observe_emerald_menu", return_value=None),
            patch("modules.nuzlocke.emerald_capabilities.is_emerald_field_dialogue_advanceable", return_value=True),
        ):
            observation = _campaign_observation()
        self.assertTrue(observation.dialogue_waiting)
        self.assertIs(choose_emerald_campaign_action(observation), EmeraldCampaignAction.ADVANCE_DIALOGUE)

    def test_birch_speech_runtime_shape_issues_one_input_then_yields(self):
        from modules.modes.opening import _advance_scripted_input, EmeraldOpeningCapability

        emulator = SimpleNamespace(press_button=Mock())
        opening_context = SimpleNamespace(
            rom=SimpleNamespace(is_emerald=True),
            emulator=emulator,
            debug=False,
        )
        birch_message = (
            True,
            0,
            False,
            None,
            None,
            True,
            False,
            True,
            "Pause",
            ("Task_NewGameBirchSpeech_ThisIsAPokemon",),
            None,
            None,
            None,
            None,
        )
        with (
            patch("modules.modes.opening.context", opening_context),
            patch.object(EmeraldOpeningCapability, "_dialogue_state_snapshot", return_value=birch_message),
            patch("modules.modes.opening.is_emerald_field_dialogue_advanceable", return_value=True),
        ):
            list(_advance_scripted_input())
        emulator.press_button.assert_called_once_with("A")

    def test_name_prompt_transition_issues_one_input_and_reobserves(self):
        emulator = SimpleNamespace(press_button=Mock())
        fake_context = SimpleNamespace(emulator=emulator, config=SimpleNamespace())
        prompt = self.observation(
            OpeningSequenceState.SCRIPTED_INTRO,
            gender_task="Task_NewGameBirchSpeech_WaitPressBeforeNameChoice",
        )
        naming = self.observation(OpeningSequenceState.PLAYER_NAMING)
        with (
            patch("modules.nuzlocke.emerald_capabilities.context", fake_context),
            patch("modules.nuzlocke.emerald_capabilities._campaign_observation", side_effect=[prompt, naming]),
            patch("modules.nuzlocke.emerald_capabilities._advance_name_prompt", return_value=iter([None])) as advance,
        ):
            generator = observation_driven_emerald_campaign()
            next(generator)
            next(generator)
        advance.assert_called_once()

    def test_naming_screen_is_recognized_without_entering_name(self):
        action = choose_emerald_campaign_action(self.observation(OpeningSequenceState.PLAYER_NAMING))
        self.assertIs(action, EmeraldCampaignAction.WAIT)

    def test_player_naming_target_selects_reusable_name_capability(self):
        from modules.nuzlocke.emerald_naming import EmeraldNamingObservation, EmeraldNamingTarget

        observation = self.observation(OpeningSequenceState.PLAYER_NAMING)
        observation = replace(
            observation,
            naming_observation=EmeraldNamingObservation(EmeraldNamingTarget.PLAYER_NAME, 0, 0x2010000, True),
        )
        self.assertIs(choose_emerald_campaign_action(observation), EmeraldCampaignAction.ENTER_NAME)

    def test_observed_starter_naming_target_selects_gender_aware_nickname_action(self):
        from modules.nuzlocke.emerald_naming import EmeraldNamingObservation, EmeraldNamingTarget

        observation = SimpleNamespace(
            starter_selection=None,
            confirmation=None,
            naming=EmeraldNamingObservation(
                EmeraldNamingTarget.POKEMON_NICKNAME,
                3,
                0x2010000,
                True,
                species_id=277,
                species_name="Treecko",
                pokemon_gender="female",
                personality_value=1234,
            ),
            actionable_dialogue=False,
            game_state=GameState.NAMING_SCREEN,
            title_actionable=False,
            gender_task=None,
            script_stack=(),
            rom_owned_movement=False,
        )
        self.assertIs(choose_emerald_observation_action(observation), EmeraldCampaignAction.ENTER_POKEMON_NICKNAME)

    def test_naming_capability_waits_until_keyboard_is_ready(self):
        from modules.nuzlocke.emerald_naming import EmeraldNamingObservation, EmeraldNamingTarget

        observation = self.observation(OpeningSequenceState.PLAYER_NAMING)
        observation = replace(
            observation,
            naming_observation=EmeraldNamingObservation(EmeraldNamingTarget.PLAYER_NAME, 0, 0x2010000, False),
        )
        self.assertIs(choose_emerald_campaign_action(observation), EmeraldCampaignAction.WAIT)

    def test_player_confirmation_yes_and_no_are_observed_actions(self):
        for choice, expected in (
            (EmeraldConfirmationChoice.YES, EmeraldCampaignAction.CONFIRM_PLAYER_NAME),
            (EmeraldConfirmationChoice.NO, EmeraldCampaignAction.MOVE_CONFIRMATION_TO_YES),
        ):
            confirmation = EmeraldConfirmationObservation(
                True,
                choice,
                True,
                EmeraldConfirmationContext.PLAYER_NAME,
            )
            observation = replace(
                self.observation(OpeningSequenceState.SCRIPTED_INTRO),
                confirmation_observation=confirmation,
            )
            self.assertIs(choose_emerald_campaign_action(observation), expected)

    def test_unready_or_unknown_selected_confirmation_waits(self):
        for confirmation in (
            EmeraldConfirmationObservation(
                True,
                EmeraldConfirmationChoice.NO,
                False,
                EmeraldConfirmationContext.PLAYER_NAME,
            ),
            EmeraldConfirmationObservation(
                True,
                None,
                True,
                EmeraldConfirmationContext.PLAYER_NAME,
            ),
        ):
            observation = replace(
                self.observation(OpeningSequenceState.SCRIPTED_INTRO),
                confirmation_observation=confirmation,
            )
            self.assertIs(choose_emerald_campaign_action(observation), EmeraldCampaignAction.WAIT)

    def test_naming_capability_reobserves_from_transition_to_ready_keyboard(self):
        from modules.nuzlocke.emerald_naming import EmeraldNamingObservation, EmeraldNamingTarget

        not_ready = replace(
            self.observation(OpeningSequenceState.PLAYER_NAMING),
            naming_observation=EmeraldNamingObservation(EmeraldNamingTarget.PLAYER_NAME, 0, 0x2010000, False),
        )
        ready = replace(
            not_ready,
            naming_observation=EmeraldNamingObservation(EmeraldNamingTarget.PLAYER_NAME, 0, 0x2010000, True),
        )
        emulator = SimpleNamespace(press_button=Mock())
        fake_context = SimpleNamespace(
            emulator=emulator,
            config=SimpleNamespace(start_game=SimpleNamespace(player_name="ASH", player_gender="male")),
        )
        with (
            patch("modules.nuzlocke.emerald_capabilities.context", fake_context),
            patch("modules.nuzlocke.emerald_capabilities._campaign_observation", side_effect=[not_ready, ready]),
            patch(
                "modules.nuzlocke.emerald_capabilities.type_in_naming_screen",
                return_value=iter((None,)),
            ) as type_name,
        ):
            generator = observation_driven_emerald_campaign()
            next(generator)
            next(generator)
        type_name.assert_called_once_with("ASH")

    def test_naming_input_reobserves_before_repeating(self):
        from modules.nuzlocke.emerald_naming import EmeraldNamingObservation, EmeraldNamingTarget

        emulator = SimpleNamespace(press_button=Mock())
        fake_context = SimpleNamespace(
            emulator=emulator,
            config=SimpleNamespace(start_game=SimpleNamespace(player_name="ASH", player_gender="male")),
        )
        naming = EmeraldNamingObservation(EmeraldNamingTarget.PLAYER_NAME, 0, 1, True)
        first = self.observation(OpeningSequenceState.PLAYER_NAMING)
        first = replace(first, naming_observation=naming)
        same = replace(first, naming_observation=naming)
        ended = self.observation(OpeningSequenceState.SCRIPTED_INTRO)
        with (
            patch("modules.nuzlocke.emerald_capabilities.context", fake_context),
            patch("modules.nuzlocke.emerald_capabilities._campaign_observation", side_effect=[first, same, ended]),
            patch(
                "modules.nuzlocke.emerald_capabilities.type_in_naming_screen",
                return_value=iter((None, None)),
            ) as type_name,
        ):
            generator = observation_driven_emerald_campaign()
            next(generator)
            next(generator)
            next(generator)
        type_name.assert_called_once_with("ASH")

    def test_no_to_yes_then_confirm_uses_one_input_per_observation(self):
        emulator = SimpleNamespace(press_button=Mock())
        fake_context = SimpleNamespace(
            emulator=emulator,
            config=SimpleNamespace(start_game=SimpleNamespace(player_name="ASH", player_gender="male")),
        )
        no = EmeraldConfirmationObservation(
            True,
            EmeraldConfirmationChoice.NO,
            True,
            EmeraldConfirmationContext.PLAYER_NAME,
        )
        yes = replace(no, selected=EmeraldConfirmationChoice.YES)
        first = replace(self.observation(OpeningSequenceState.SCRIPTED_INTRO), confirmation_observation=no)
        second = replace(first, confirmation_observation=yes)
        exited = self.observation(OpeningSequenceState.SCRIPTED_INTRO)
        with (
            patch("modules.nuzlocke.emerald_capabilities.context", fake_context),
            patch(
                "modules.nuzlocke.emerald_capabilities._campaign_observation",
                side_effect=[first, second, exited],
            ),
        ):
            generator = observation_driven_emerald_campaign()
            next(generator)
            self.assertEqual(emulator.press_button.call_args_list, [unittest.mock.call("Up")])
            next(generator)
            self.assertEqual(
                emulator.press_button.call_args_list,
                [unittest.mock.call("Up"), unittest.mock.call("A")],
            )
            next(generator)
        self.assertEqual(emulator.press_button.call_count, 2)

    def test_confirmation_exit_accepts_real_birch_post_name_task(self):
        emulator = SimpleNamespace(press_button=Mock())
        fake_context = SimpleNamespace(
            emulator=emulator,
            config=SimpleNamespace(start_game=SimpleNamespace(player_name="ASH", player_gender="male")),
        )
        confirmation = EmeraldConfirmationObservation(
            True,
            EmeraldConfirmationChoice.YES,
            True,
            EmeraldConfirmationContext.PLAYER_NAME,
        )
        before = replace(
            self.observation(OpeningSequenceState.MAIN_MENU),
            confirmation_observation=confirmation,
        )
        after = self.observation(
            OpeningSequenceState.MAIN_MENU,
            gender_task="Task_NewGameBirchSpeech_SlidePlatformAway2",
        )
        with (
            patch("modules.nuzlocke.emerald_capabilities.context", fake_context),
            patch(
                "modules.nuzlocke.emerald_capabilities._campaign_observation",
                side_effect=[before, after],
            ),
        ):
            generator = observation_driven_emerald_campaign()
            next(generator)
            next(generator)
        emulator.press_button.assert_called_once_with("A")

    def test_unexpected_post_gender_state_waits_for_reobservation(self):
        action = choose_emerald_campaign_action(
            self.observation(OpeningSequenceState.SCRIPTED_INTRO, gender_task=None, dialogue=False)
        )
        self.assertIs(action, EmeraldCampaignAction.WAIT)

    def test_campaign_checks_for_pc_medicine_at_each_new_pokemon_center_map(self):
        map_id = MapRSE.OLDALE_TOWN_POKEMON_CENTER_1F.value
        observation = SimpleNamespace(
            map_id=map_id,
            campaign_facts=(),
            controllable=True,
            overworld=SimpleNamespace(map_id=map_id, player_coordinates=(5, 5), controllable=True, triggers=()),
            game_state=GameState.OVERWORLD,
            dialogue_actionable=False,
            dialogue_lifecycle_active=False,
        )
        with (
            patch(
                "modules.nuzlocke.emerald_capabilities._emerald_observation",
                side_effect=(observation, observation),
            ),
            patch(
                "modules.nuzlocke.resource_runtime._withdraw_pc_healing_item_at_current_location",
                return_value=iter(("withdraw",)),
            ) as withdraw,
            patch(
                "modules.nuzlocke.emerald_capabilities.choose_emerald_observation_action",
                return_value=EmeraldCampaignAction.WAIT,
            ),
        ):
            campaign = observation_driven_emerald_campaign()
            self.assertEqual(next(campaign), "withdraw")

        withdraw.assert_called_once_with()

    def test_campaign_does_not_check_pc_medicine_during_truck_transition(self):
        map_id = MapRSE.INSIDE_OF_TRUCK.value
        observation = EmeraldObservation(
            game_state=GameState.OVERWORLD,
            ui_mode="overworld",
            map_id=map_id,
            coordinates=(2, 2),
            controllable=False,
            dialogue_actionable=False,
            dialogue_lifecycle_active=False,
            menu=None,
            naming=None,
            confirmation=None,
            gender_task=None,
            rom_owned_movement=False,
            campaign_facts=(),
            overworld=SimpleNamespace(
                map_id=map_id,
                player_coordinates=(2, 2),
                controllable=False,
                triggers=(),
            ),
        )
        with (
            patch(
                "modules.nuzlocke.emerald_capabilities._emerald_observation",
                return_value=observation,
            ),
            patch(
                "modules.nuzlocke.resource_runtime._withdraw_pc_healing_item_at_current_location",
                side_effect=AssertionError("truck transition must not enter PC withdrawal"),
            ) as withdraw,
            patch(
                "modules.nuzlocke.emerald_capabilities.choose_emerald_observation_action",
                return_value=EmeraldCampaignAction.WAIT,
            ),
        ):
            campaign = observation_driven_emerald_campaign("complete_new_game_setup")
            next(campaign)

        withdraw.assert_not_called()

    def test_ordinary_campaign_navigation_avoids_trainers_without_forced_route_opt_in(self):
        semantic_target = SemanticTarget.map(MapRSE.PETALBURG_CITY.value)
        observation = EmeraldObservation(
            GameState.UNKNOWN,
            "overworld",
            None,
            None,
            True,
            False,
            False,
            None,
            None,
            None,
            None,
            False,
            semantic_target=semantic_target,
        )
        with (
            patch(
                "modules.nuzlocke.emerald_capabilities._emerald_observation",
                return_value=observation,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.choose_emerald_observation_action",
                return_value=EmeraldCampaignAction.ADVANCE_OBSERVED_OVERWORLD,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.observation_driven_overworld_progression",
                return_value=iter(("advanced",)),
            ) as progression,
        ):
            campaign = observation_driven_emerald_campaign("complete_petalburg_wally")
            next(campaign)

        policy = progression.call_args.args[4]
        self.assertIs(policy.constraints.trainer_mode, TrainerMode.AVOID)
        self.assertFalse(policy.constraints.allow_forced_trainer_exposure)

    def test_introductory_rival_allows_forced_exposure_after_readiness_boundary(self):
        semantic_target = SemanticTarget.interaction(
            MapRSE.ROUTE103.value,
            interaction_id="Route103_EventScript_Rival",
        )
        observation = EmeraldObservation(
            GameState.UNKNOWN,
            "overworld",
            None,
            None,
            True,
            False,
            False,
            None,
            None,
            None,
            None,
            False,
            semantic_target=semantic_target,
        )
        with (
            patch(
                "modules.nuzlocke.emerald_capabilities._emerald_observation",
                return_value=observation,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.choose_emerald_observation_action",
                return_value=EmeraldCampaignAction.ADVANCE_OBSERVED_OVERWORLD,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.observation_driven_overworld_progression",
                return_value=iter(("advanced",)),
            ) as progression,
        ):
            campaign = observation_driven_emerald_campaign("complete_intro_rival")
            next(campaign)

        policy = progression.call_args.args[4]
        self.assertIs(policy.constraints.trainer_mode, TrainerMode.AVOID)
        self.assertTrue(policy.constraints.allow_forced_trainer_exposure)


if __name__ == "__main__":
    unittest.main()


class ExitSearchRecursionTests(unittest.TestCase):
    """Live run 28: every exit candidate was rejected, and the indirect fallback re-planned the identical set forever."""

    def test_a_map_whose_every_exit_is_rejected_returns_no_exit_instead_of_recursing(self):
        from modules.overworld import OverworldObservation, TileObservation, WarpObservation
        from modules.world_navigation import WorldRoute

        source = (8, 4)  # a building with two exits to the same outdoor map
        outdoors = (0, 0)
        far_target = (0, 19)
        exits = (
            WarpObservation((source, (7, 8)), (outdoors, (15, 9))),
            WarpObservation((source, (8, 8)), (outdoors, (15, 9))),
        )
        world = OverworldObservation(
            source,
            (7, 4),
            Direction.South,
            True,
            tuple(
                TileObservation((source, coordinate), False, frozenset(Direction))
                for coordinate in ((7, 4), exits[0].entry[1], exits[1].entry[1])
            ),
            exits,
            (),
            (),
            transitions=exits,
        )
        graph = WorldMapGraph((WorldEdge(outdoors, far_target, "connection", ((10, 0),), ((10, 9),)),))
        navigator = Mock()
        navigator.plan.side_effect = NavigationError("rejected")
        printed = []
        with (
            patch("modules.world_navigation.get_world_map_graph", return_value=graph),
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.transition_world_route",
                side_effect=lambda warp, _target, _graph: WorldRoute((outdoors, far_target), (), 10),
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.print_always",
                lambda m: printed.append(m() if callable(m) else m),
            ),
        ):
            selected = _observed_exit_goal(world, navigator, SemanticTarget.map(far_target))

        self.assertIsNone(selected)
        # Bounded work: one planning pass over the single warp group, not a thousand.
        self.assertLessEqual(navigator.plan.call_count, 4)
        self.assertTrue(
            any("CAMPAIGN_EXIT_SEARCH_EXHAUSTED" in line and "navigation_error" in line for line in printed)
        )

    def test_two_doors_whose_group_plan_cannot_be_matched_are_planned_one_by_one(self):
        """Live run 29: the Petalburg Pokémon Center's group plan reached an exit no single transition matched."""
        from modules.overworld import OverworldObservation, TileObservation, WarpObservation
        from modules.world_navigation import WorldRoute

        source = (8, 4)
        outdoors = (0, 0)
        far_target = (0, 19)
        exits = (
            WarpObservation((source, (7, 8)), (outdoors, (20, 16)), required_facing=Direction.South),
            WarpObservation((source, (8, 8)), (outdoors, (20, 16)), required_facing=Direction.South),
        )
        world = OverworldObservation(
            source,
            (7, 4),
            Direction.South,
            True,
            tuple(
                TileObservation((source, coordinate), False, frozenset(Direction))
                for coordinate in ((7, 4), exits[0].entry[1], exits[1].entry[1])
            ),
            exits,
            (),
            (),
            transitions=exits,
        )
        graph = WorldMapGraph((WorldEdge(outdoors, far_target, "connection", ((10, 0),), ((10, 9),)),))
        navigator = Mock()

        def plan(_start, goal, algorithm):
            # The group goal returns a plan whose last action is not a warp, so no transition can be matched to it.
            if goal.warps:
                return SimpleNamespace(
                    actions=(SimpleNamespace(action_type=SimpleNamespace(name="MOVE"), destination=None, source=None),),
                    metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=2, movement_actions=1),
                )
            cost = 4 if goal.warp is exits[0] else 6
            return SimpleNamespace(
                actions=(),
                metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=cost, movement_actions=1),
            )

        navigator.plan.side_effect = plan
        with (
            patch("modules.world_navigation.get_world_map_graph", return_value=graph),
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.transition_world_route",
                side_effect=lambda warp, _target, _graph: WorldRoute((outdoors, far_target), (), 10),
            ),
        ):
            selected = _observed_exit_goal(world, navigator, SemanticTarget.map(far_target))

        self.assertIsNotNone(selected)
        self.assertIs(selected.warp, exits[0])


class ExitSourceMatchTests(unittest.TestCase):
    """Live run 17: the Petalburg Pokémon Center exit stalled when the group plan's warp destination differed from both doors'."""

    def _world(self):
        from modules.overworld import OverworldObservation, TileObservation, WarpObservation

        source, outdoors = (8, 4), (0, 0)
        exits = (
            WarpObservation((source, (7, 8)), (outdoors, (20, 16)), required_facing=Direction.South),
            WarpObservation((source, (6, 8)), (outdoors, (20, 16)), required_facing=Direction.South),
        )
        world = OverworldObservation(
            source,
            (7, 4),
            Direction.South,
            True,
            tuple(
                TileObservation((source, coordinate), False, frozenset(Direction))
                for coordinate in ((7, 4), exits[0].entry[1], exits[1].entry[1])
            ),
            exits,
            (),
            (),
            transitions=exits,
        )
        return world, exits

    def _select(self, final_action):
        from modules.world_navigation import WorldRoute

        world, exits = self._world()
        outdoors, far_target = (0, 0), (0, 19)
        graph = WorldMapGraph((WorldEdge(outdoors, far_target, "connection", ((10, 0),), ((10, 9),)),))
        navigator = Mock()

        def plan(_start, goal, algorithm):
            if goal.warps:
                return SimpleNamespace(
                    actions=(final_action,),
                    metrics=SimpleNamespace(encounter_opportunities=0, total_route_cost=4, movement_actions=4),
                )
            raise NavigationError("no single-door plan")

        navigator.plan.side_effect = plan
        with (
            patch("modules.world_navigation.get_world_map_graph", return_value=graph),
            patch(
                "modules.nuzlocke.emerald_capabilities.classify_transition_relevance",
                return_value=TransitionRelevance.RELEVANT,
            ),
            patch(
                "modules.nuzlocke.emerald_capabilities.transition_world_route",
                side_effect=lambda warp, _target, _graph: WorldRoute((outdoors, far_target), (), 10),
            ),
        ):
            return _observed_exit_goal(world, navigator, SemanticTarget.map(far_target)), exits

    def test_a_warp_plan_naming_its_door_is_used_even_when_the_destination_record_differs(self):
        warp_action = SimpleNamespace(
            action_type=SimpleNamespace(name="WARP"),
            source=((8, 4), (7, 8)),
            destination=((0, 0), (7, 8)),
        )
        selected, exits = self._select(warp_action)
        self.assertIsNotNone(selected)
        self.assertIs(selected.warp, exits[0])

    def test_a_group_plan_that_does_not_end_in_a_warp_is_still_rejected(self):
        move_action = SimpleNamespace(action_type=SimpleNamespace(name="MOVE"), source=None, destination=None)
        selected, _ = self._select(move_action)
        self.assertIsNone(selected)

    def test_a_warp_whose_source_matches_no_door_is_still_rejected(self):
        stray = SimpleNamespace(
            action_type=SimpleNamespace(name="WARP"), source=((8, 4), (1, 1)), destination=((0, 0), (1, 1))
        )
        selected, _ = self._select(stray)
        self.assertIsNone(selected)


class PokeballOnlyRestockKeepsTheCashFloorTests(unittest.TestCase):
    """Run 143050: $644 became $44 on 3 Poké Balls (a balls-only purchase used to spend the whole wallet), and the next Potion restock was unaffordable."""

    def plan(self, *, money, balls, potions=5, antidotes=4):
        from modules.nuzlocke import emerald_capabilities as capabilities

        antidote = SimpleNamespace(name="Antidote", price=100)
        potion = SimpleNamespace(name="Potion", price=300)
        ball = SimpleNamespace(name="Poké Ball", price=200)
        items = {item.name: item for item in (antidote, potion, ball)}
        counts = {"Antidote": antidotes, "Potion": potions, "Poké Ball": balls}
        bag = SimpleNamespace(quantity_of=lambda item: counts[item.name])
        player = SimpleNamespace(money=money)
        with (
            patch("modules.items.get_item_by_name", side_effect=lambda name: items[name]),
            patch("modules.items.get_item_bag", return_value=bag),
            patch("modules.player.get_player", return_value=player),
            patch.object(capabilities, "_poison_exposed_ahead_now", return_value=False),
            patch("modules.mart.get_mart_buyable_items", return_value=[antidote, potion, ball]),
        ):
            return capabilities._baseline_shopping_plan(), ball

    def test_a_balls_only_restock_leaves_the_floor_in_the_wallet(self):
        (shopping, recovery_required, pokeball_required), ball = self.plan(money=644, balls=4)

        self.assertFalse(recovery_required)
        self.assertTrue(pokeball_required)
        self.assertEqual(
            shopping, [(ball, 2)]
        )  # $400 of $644: $244 stays, above the $200 floor (it used to be 3 balls and $44)

    def test_a_balls_only_restock_buys_nothing_at_the_floor(self):
        (shopping, recovery_required, pokeball_required), _ball = self.plan(money=200, balls=1)

        self.assertEqual(shopping, [])
        self.assertFalse(recovery_required)
        self.assertTrue(pokeball_required)

    def test_a_rich_wallet_still_buys_the_whole_ball_baseline(self):
        (shopping, _recovery, _balls), ball = self.plan(money=3000, balls=2)

        self.assertEqual(shopping, [(ball, 8)])
