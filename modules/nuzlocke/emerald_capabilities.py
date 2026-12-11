"""Emerald-specific campaign execution capabilities.

This module is the bridge between declarative campaign milestones and the
proven Emerald interaction machinery.  It is deliberately not a BotMode:
the campaign controller mounts its generator and re-observes facts every
frame.  The old selectable opening name remains only as a compatibility
alias for existing users/tests.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum, auto
import random
import time
from typing import Callable, Iterator

from modules.context import context
from modules.console import (
    diagnostic_print,
    print_always,
    print_money_trainer_attempt,
    print_money_trainer_destinations,
    print_money_trainer_failure,
    print_money_trainer_request,
    print_money_trainer_success,
    print_restock_attempt,
    print_restock_failure,
    print_restock_request,
    print_restock_success,
)
from modules.agent_control import (
    AgentActionExecutor,
    AgentActionType,
    AgentControlLoop,
    ActionResultType,
    observe_agent,
    select_action,
)
from modules.goals import (
    ActivateTrigger,
    EncounterMode,
    EngageTrainer,
    GoalConstraints,
    NavigationGoal,
    ReachLocation,
    ReachInteractionPosition,
    ReachWarp,
    SemanticTarget,
    SemanticTargetKind,
    TrainerMode,
)
from modules.navigation import (
    GoalAwareNavigator,
    NavigationError,
    NavigationWorld,
    TransitionRelevance,
    classify_transition_relevance,
    transition_approach_position,
    transition_world_route,
)
from modules.map_path import Direction
from modules.keyboard import type_in_naming_screen
from modules.map import get_map_metadata
from modules.map_data import MapRSE
from modules.memory import GameState, get_event_flag, get_event_var, get_game_state, get_save_block, unpack_uint16
from modules.overworld import (
    ObjectObservation,
    OverworldObservationResult,
    OverworldObservationStatus,
    perceive_overworld,
    shared_overworld_observation_for_current_frame,
    static_trainer_observations,
    WorldTransition,
)
from modules.interaction_state import InteractionPhase, InteractionType, classify_interaction, observe_interaction
from modules.player import player_avatar_is_controllable, player_avatar_is_rom_owned_movement
from modules.player import get_player, observed_payout
from modules.pokemon_party import get_party
from modules.trainer_checkpoints import trainer_checkpoint_for_source
from modules.trainer_readiness import assess_live_trainer_checkpoint
from modules.start_game import resolve_start_game_initialization
from .emerald_clock import (
    _current_map_id,
    active_clock_task as _active_clock_task,
    native_clock_task as _native_clock_task,
    clock_input_direction as _clock_input_direction,
    clock_time_mode as _clock_time_mode,
    emerald_clock_time as _emerald_clock_time,
    player_house_map as _player_house_map,
    rival_house_map as _rival_house_map,
    wall_clock_interaction as _wall_clock_interaction,
)
from .emerald_opening_state import OpeningSequenceState
from .emerald_pokeball_catalog import (
    PokeballSourceRSE,
    emerald_pokeball_sources,
    emerald_pokeball_source_entrances,
)
from .emerald_healing_catalog import emerald_healing_sources
from modules.tasks import (
    get_global_script_context,
    get_task,
    get_tasks,
    task_is_active,
    is_emerald_field_dialogue_advanceable,
    is_field_message_waiting_for_input,
)
from .emerald_menu_observation import (
    EmeraldMainMenuItem,
    EmeraldMenuKind,
    EmeraldMenuObservation,
    EmeraldOptionsItem,
    observe_emerald_menu,
)
from .emerald_naming import EmeraldNamingObservation, EmeraldNamingTarget, observe_emerald_naming
from . import game_data
from modules.game_symbols import native_symbol, native_symbols
from .emerald_confirmation import (
    EmeraldConfirmationChoice,
    EmeraldConfirmationContext,
    EmeraldConfirmationObservation,
    observe_emerald_confirmation,
)
from .emerald_campaign_registry import emerald_capability_definition
from .campaign_state import intro_rival_battle_completion_value
from .emerald_dialogue import advance_dialogue, dialogue_state_snapshot, observe_dialogue
from .resource_policy import PokeballRestockPolicy, RecoverySupplyPolicy

# Compatibility hooks for existing campaign tests and diagnostics.  These
# names now resolve to the extracted, phase-free dialogue implementation; they
# are not imports from the legacy opening mode.
_advance_scripted_input = advance_dialogue


class NavigationLoopDetected(NavigationError):
    """A mounted campaign route repeated the same transition cycle."""

    navigation_loop = True


def _transition_history_token(transition) -> tuple:
    """Return a stable token for one observed executable transition."""

    return (
        getattr(transition, "kind", None),
        getattr(transition, "entry", None),
        _canonical_location(getattr(transition, "destination", None)),
    )


def _canonical_map_id(map_id):
    return getattr(map_id, "value", map_id)


def _canonical_location(location):
    if not isinstance(location, tuple) or len(location) != 2:
        return location
    return _canonical_map_id(location[0]), location[1]


def _record_completed_navigation_transition(progress: dict, transition, semantic_target) -> None:
    """Detect an ABAB map-transition cycle before selecting another exit."""

    token = _transition_history_token(transition)
    history = progress.setdefault("transition_history", [])
    if history and history[-1] == token:
        return
    history.append(token)
    del history[:-12]
    if len(history) < 4:
        return
    cycle = tuple(history[-4:])
    if cycle[0] != cycle[1] and cycle[0] == cycle[2] and cycle[1] == cycle[3]:
        target_map = getattr(semantic_target, "target_map", None)
        current_map = _canonical_map_id(getattr(transition, "destination", (None,))[0])
        target_map = _canonical_map_id(target_map)
        if target_map is not None and current_map == target_map:
            return
        diagnostic_print(
            lambda: ("CAMPAIGN_NAVIGATION_LOOP: " f"target={target_map!r} cycle={cycle!r} current_map={current_map!r}"),
            trace=True,
            prefix="CAMPAIGN_NAVIGATION_LOOP",
        )
        raise NavigationLoopDetected(f"navigation repeated transition cycle {cycle!r} before reaching {target_map!r}")


class EmeraldOpeningCapability:
    """Compatibility container exposing the shared dialogue observer hook."""

    _dialogue_state_snapshot = staticmethod(dialogue_state_snapshot)


def _uses_shared_runtime_context() -> bool:
    """Avoid leaking live sibling-module perception into synthetic frames."""
    from modules.context import context as shared_context

    return context is shared_context


def _normalize_overworld_observation(value):
    """Return a usable overworld observation from the perception boundary.

    ``perceive_overworld`` can return a diagnostic result while the avatar or
    map is being installed.  That result is not an overworld world object and
    must never reach navigation, where accessing ``controllable`` would tear
    down the mounted campaign capability.  Keep accepting lightweight test
    doubles and older direct observations for compatibility.
    """

    if not isinstance(value, OverworldObservationResult):
        return value
    if value.status is not OverworldObservationStatus.VALID:
        return None
    return value.observation


def _compatibility_opening_state(player_gender: object | None = None) -> OpeningSequenceState:
    """Compatibility classifier for the legacy campaign observation adapter.

    The observation-driven campaign executor does not call this function. It
    remains here only for callers and tests that still consume the old
    ``EmeraldCampaignObservation`` shape while the legacy opening mode is
    being retired from the campaign path.
    """
    try:
        game_state = get_game_state()
    except (AttributeError, RuntimeError, ValueError, TypeError):
        return OpeningSequenceState.UNKNOWN
    state_map = {
        GameState.TITLE_SCREEN: OpeningSequenceState.TITLE,
        GameState.MAIN_MENU: OpeningSequenceState.MAIN_MENU,
        GameState.OPTIONS_MENU: OpeningSequenceState.OPTIONS_MENU,
        GameState.NAMING_SCREEN: OpeningSequenceState.PLAYER_NAMING,
        GameState.CHOOSE_STARTER: OpeningSequenceState.STARTER_SELECTION,
    }
    if game_state in state_map:
        return state_map[game_state]
    if _active_clock_task() is not None:
        return OpeningSequenceState.CLOCK_SETTING
    map_id = _current_map_id()
    if map_id == MapRSE.INSIDE_OF_TRUCK.value:
        return OpeningSequenceState.TRUCK
    if map_id == MapRSE.LITTLEROOT_TOWN.value:
        return OpeningSequenceState.LITTLEROOT_TOWN
    if map_id == _player_house_map(2, player_gender).value:
        return OpeningSequenceState.PLAYER_HOUSE_2F
    if map_id == _player_house_map(1, player_gender).value:
        return OpeningSequenceState.PLAYER_HOUSE_1F
    if map_id == _rival_house_map(1, player_gender).value:
        return OpeningSequenceState.BIRCH_HOUSE_1F
    if map_id == _rival_house_map(2, player_gender).value:
        return OpeningSequenceState.BIRCH_HOUSE_2F
    if map_id == MapRSE.ROUTE101.value:
        return OpeningSequenceState.ROUTE_101
    return OpeningSequenceState.SCRIPTED_INTRO


# Kept as a patchable compatibility name for older callers. The campaign
# executor does not call this phase classifier.
get_opening_sequence_state = _compatibility_opening_state
from .emerald_observation import EmeraldObservation
from .emerald_starter_selection import (
    EmeraldStarterSelectionPhase,
    configured_emerald_starter,
    observe_emerald_starter_selection,
    resolve_emerald_starter,
)
from .pokemon_naming import POKEMON_NICKNAME_MAX_LENGTH, generate_pokemon_nickname
from .campaign_status import CampaignStatus
from modules.semantic_choices import choose_choice_for_outcome

_POST_PLAYER_NAME_TASKS = {
    "Task_NewGameBirchSpeech_SlidePlatformAway2",
    "Task_NewGameBirchSpeech_ReshowBirchLotad",
    "Task_NewGameBirchSpeech_WaitForSpriteFadeInAndTextPrinter",
    "Task_NewGameBirchSpeech_AreYouReady",
}
_BIRCH_BAG_INTERACTION_ID = "Route101_EventScript_BirchsBag"
_GO_SEE_RIVAL_SCRIPT = "LittlerootTown_ProfessorBirchsLab_EventScript_GoSeeRival"


class EmeraldCampaignAction(Enum):
    """Bounded actions available to the observation-driven Emerald executor."""

    WAIT = auto()
    ADVANCE_TITLE = auto()
    ENTER_OPTIONS = auto()
    ADVANCE_TEXT_SPEED = auto()
    ADVANCE_BATTLE_STYLE = auto()
    EXIT_OPTIONS = auto()
    START_NEW_GAME = auto()
    ADVANCE_DIALOGUE = auto()
    ENTER_NAME = auto()
    MOVE_CONFIRMATION_TO_YES = auto()
    CONFIRM_PLAYER_NAME = auto()
    CHOOSE_GENDER = auto()
    ADVANCE_NAME_PROMPT = auto()
    INTERACT_CLOCK = auto()
    ADVANCE_CLOCK = auto()
    CONFIRM_CLOCK = auto()
    NAVIGATE_TO_CLOCK = auto()
    FACE_CLOCK = auto()
    ADVANCE_OBSERVED_OVERWORLD = auto()
    MOVE_STARTER_LEFT = auto()
    MOVE_STARTER_RIGHT = auto()
    CHOOSE_STARTER = auto()
    CONFIRM_STARTER = auto()
    CHOOSE_POKEMON_NICKNAME = auto()
    ENTER_POKEMON_NICKNAME = auto()
    CONFIRM_GO_SEE_RIVAL = auto()


@dataclass(frozen=True, slots=True)
class EmeraldCampaignObservation:
    """Small, current-frame view used by the deterministic campaign policy."""

    state: OpeningSequenceState
    text_speed_fast: bool
    new_game_setup_complete: bool
    dialogue_waiting: bool = False
    gender_task: str | None = None
    main_menu_cursor: int | None = None
    dialogue_lifecycle_active: bool = False
    menu_observation: EmeraldMenuObservation | None = None
    naming_observation: EmeraldNamingObservation | None = None
    confirmation_observation: EmeraldConfirmationObservation | None = None
    rom_owned_movement: bool = False


def choose_emerald_campaign_action(observation: EmeraldCampaignObservation) -> EmeraldCampaignAction:
    """Choose one conservative action from the current observation only."""
    if observation.dialogue_waiting:
        return EmeraldCampaignAction.ADVANCE_DIALOGUE
    # Overworld avatar controllability is not a universal actionability test:
    # menus, naming, confirmations, and dialogue can all legitimately accept
    # input while the overworld avatar is not controllable.  Scripted waits
    # fall through to WAIT below because they expose no actionable observation.
    if observation.state is OpeningSequenceState.TITLE:
        return EmeraldCampaignAction.ADVANCE_TITLE
    if observation.state is OpeningSequenceState.OPTIONS_MENU:
        return (
            EmeraldCampaignAction.EXIT_OPTIONS
            if observation.text_speed_fast
            else EmeraldCampaignAction.ADVANCE_TEXT_SPEED
        )
    if observation.gender_task == "Task_NewGameBirchSpeech_ChooseGender":
        return EmeraldCampaignAction.CHOOSE_GENDER
    if observation.gender_task == "Task_NewGameBirchSpeech_WaitPressBeforeNameChoice":
        return EmeraldCampaignAction.ADVANCE_NAME_PROMPT
    confirmation = observation.confirmation_observation
    if confirmation is not None and confirmation.context is EmeraldConfirmationContext.PLAYER_NAME:
        if not confirmation.input_ready or confirmation.selected is None:
            return EmeraldCampaignAction.WAIT
        return (
            EmeraldCampaignAction.CONFIRM_PLAYER_NAME
            if confirmation.selected is EmeraldConfirmationChoice.YES
            else EmeraldCampaignAction.MOVE_CONFIRMATION_TO_YES
        )
    if observation.state is OpeningSequenceState.PLAYER_NAMING:
        if (
            observation.naming_observation is not None
            and observation.naming_observation.target is EmeraldNamingTarget.PLAYER_NAME
            and observation.naming_observation.keyboard_ready
        ):
            return EmeraldCampaignAction.ENTER_NAME
        return EmeraldCampaignAction.WAIT
    if observation.state is OpeningSequenceState.MAIN_MENU:
        if not observation.text_speed_fast:
            return EmeraldCampaignAction.ENTER_OPTIONS
        if not observation.new_game_setup_complete:
            return EmeraldCampaignAction.START_NEW_GAME
    if observation.rom_owned_movement:
        return EmeraldCampaignAction.WAIT
    try:
        if get_game_state() is GameState.OVERWORLD and player_avatar_is_controllable():
            return EmeraldCampaignAction.ADVANCE_OBSERVED_OVERWORLD
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass
    return EmeraldCampaignAction.WAIT


def choose_emerald_observation_action(observation: EmeraldObservation) -> EmeraldCampaignAction:
    """Pure global priority dispatcher for one current ROM observation.

    This function intentionally has no campaign phase, previous action, or
    generator input.  Every call is a new ownership decision.
    """
    starter = observation.starter_selection
    if starter is not None:
        if not starter.input_ready:
            return EmeraldCampaignAction.WAIT
        if starter.phase is EmeraldStarterSelectionPhase.CONFIRMING:
            return EmeraldCampaignAction.CONFIRM_STARTER
        if starter.phase is EmeraldStarterSelectionPhase.CHOOSING:
            target = configured_emerald_starter()
            if target == "Random":
                # The executor resolves Random once per mounted capability.
                return EmeraldCampaignAction.WAIT
            target_index = starter.choices.index(target)
            if starter.selected_index < target_index:
                return EmeraldCampaignAction.MOVE_STARTER_RIGHT
            if starter.selected_index > target_index:
                return EmeraldCampaignAction.MOVE_STARTER_LEFT
            return EmeraldCampaignAction.CHOOSE_STARTER
    confirmation = observation.confirmation
    if confirmation is not None and confirmation.context is EmeraldConfirmationContext.POKEMON_NICKNAME:
        if not confirmation.input_ready or confirmation.selected is None:
            return EmeraldCampaignAction.WAIT
        return (
            EmeraldCampaignAction.CHOOSE_POKEMON_NICKNAME
            if confirmation.selected is EmeraldConfirmationChoice.YES
            else EmeraldCampaignAction.MOVE_CONFIRMATION_TO_YES
        )
    if confirmation is not None and confirmation.context is EmeraldConfirmationContext.GO_SEE_RIVAL:
        if not confirmation.input_ready or confirmation.selected is None:
            return EmeraldCampaignAction.WAIT
        return (
            EmeraldCampaignAction.CONFIRM_GO_SEE_RIVAL
            if confirmation.selected is EmeraldConfirmationChoice.YES
            else EmeraldCampaignAction.MOVE_CONFIRMATION_TO_YES
        )
    if observation.naming is not None and observation.naming.target in {
        EmeraldNamingTarget.POKEMON_NICKNAME,
        EmeraldNamingTarget.CAUGHT_POKEMON_NICKNAME,
    }:
        return (
            EmeraldCampaignAction.ENTER_POKEMON_NICKNAME
            if observation.naming.keyboard_ready
            else EmeraldCampaignAction.WAIT
        )
    # The field-message lifecycle can remain actionable for a frame while
    # GiveStarterEvent has already transferred ownership to DoNamingScreen.
    # Never consume that stale dialogue edge on the naming UI.
    if observation.game_state is GameState.NAMING_SCREEN:
        if observation.naming is not None and observation.naming.target is EmeraldNamingTarget.PLAYER_NAME:
            return EmeraldCampaignAction.ENTER_NAME if observation.naming.keyboard_ready else EmeraldCampaignAction.WAIT
        return EmeraldCampaignAction.WAIT
    if observation.actionable_dialogue:
        return EmeraldCampaignAction.ADVANCE_DIALOGUE
    if _GO_SEE_RIVAL_SCRIPT in observation.script_stack:
        # The ROM script retains ownership between its confirmation, messages,
        # and movement waits. Only actionable dialogue above may advance it.
        return EmeraldCampaignAction.WAIT
    if observation.game_state is GameState.TITLE_SCREEN and observation.title_actionable:
        return EmeraldCampaignAction.ADVANCE_TITLE
    if observation.gender_task == "Task_NewGameBirchSpeech_ChooseGender":
        return EmeraldCampaignAction.CHOOSE_GENDER
    if observation.gender_task == "Task_NewGameBirchSpeech_WaitPressBeforeNameChoice":
        return EmeraldCampaignAction.ADVANCE_NAME_PROMPT
    if observation.naming is not None and observation.naming.target is EmeraldNamingTarget.PLAYER_NAME:
        return EmeraldCampaignAction.ENTER_NAME if observation.naming.keyboard_ready else EmeraldCampaignAction.WAIT
    confirmation = observation.confirmation
    if confirmation is not None and confirmation.active:
        if not confirmation.input_ready or confirmation.selected is None:
            return EmeraldCampaignAction.WAIT
        if confirmation.consequences:
            desired = choose_choice_for_outcome(
                confirmation.dialogue_choice,
                current_facts=dict(observation.campaign_facts),
                desired_facts={"wall_clock_set": True},
            )
            if desired is None:
                return EmeraldCampaignAction.WAIT
            if confirmation.selected.name == desired:
                return EmeraldCampaignAction.CONFIRM_CLOCK
            # The current Emerald two-row executor can move from NO to YES;
            # it remains a tactical operation, while the choice above came
            # from the predicted campaign consequence.
            return EmeraldCampaignAction.MOVE_CONFIRMATION_TO_YES
        if confirmation.context is EmeraldConfirmationContext.PLAYER_NAME:
            return (
                EmeraldCampaignAction.CONFIRM_PLAYER_NAME
                if confirmation.selected is EmeraldConfirmationChoice.YES
                else EmeraldCampaignAction.MOVE_CONFIRMATION_TO_YES
            )
        return EmeraldCampaignAction.WAIT
    menu = observation.menu
    if menu is not None:
        if not menu.input_ready:
            return EmeraldCampaignAction.WAIT
        if menu.menu_kind is EmeraldMenuKind.OPTIONS_MENU:
            menu_values = menu.raw_option_values or ()
            observed_text_speed = bool(menu_values and menu_values[0] == 2)
            observed_battle_style_set = bool(len(menu_values) > 2 and menu_values[2] == 1)
            facts = dict(observation.campaign_facts)
            set_battle_style_required = facts.get("set_battle_style_required") is True
            if not set_battle_style_required:
                # Campaign facts remain authoritative for the ordinary
                # startup objective. Raw menu values can be stale during a
                # menu transition and must not make the dispatcher exit
                # before the fact reducer has observed Fast text.
                return (
                    EmeraldCampaignAction.EXIT_OPTIONS
                    if observation.game_state is GameState.OPTIONS_MENU and facts.get("text_speed_fast") is True
                    else EmeraldCampaignAction.ADVANCE_TEXT_SPEED
                )

            text_speed_fast = observed_text_speed if menu_values else facts.get("text_speed_fast") is True
            battle_style_set = (
                observed_battle_style_set if len(menu_values) > 2 else facts.get("battle_style_set") is True
            )
            if not text_speed_fast:
                return EmeraldCampaignAction.ADVANCE_TEXT_SPEED
            if not battle_style_set:
                return EmeraldCampaignAction.ADVANCE_BATTLE_STYLE
            return EmeraldCampaignAction.EXIT_OPTIONS
        if menu.menu_kind is EmeraldMenuKind.MAIN_MENU:
            setup_complete = dict(observation.campaign_facts).get("new_game_setup_complete") is True
            text_speed_fast = dict(observation.campaign_facts).get("text_speed_fast") is True
            if setup_complete:
                return EmeraldCampaignAction.WAIT
            target = EmeraldMainMenuItem.NEW_GAME if text_speed_fast else EmeraldMainMenuItem.OPTIONS
            if target is EmeraldMainMenuItem.OPTIONS:
                return EmeraldCampaignAction.ENTER_OPTIONS
            return EmeraldCampaignAction.START_NEW_GAME
    facts = dict(observation.campaign_facts)
    wall_clock_fact = facts.get("wall_clock_set")

    # SET_WALL_CLOCK is authoritative even if a stale/native clock task is
    # still visible for one frame.  A completed save must never be driven back
    # into the wall-clock interaction by an objective label or task residue.
    if observation.clock_interaction is not None:
        if wall_clock_fact is None:
            return EmeraldCampaignAction.WAIT
        if wall_clock_fact is False:
            task_name = observation.clock_interaction[0]
            if task_name == "Task_SetClock_HandleConfirmInput":
                return EmeraldCampaignAction.CONFIRM_CLOCK
            if task_name == "Task_SetClock_HandleInput":
                return EmeraldCampaignAction.ADVANCE_CLOCK
            return EmeraldCampaignAction.WAIT
    # A controllable avatar does not prove that the frame belongs to the
    # campaign navigator.  Emerald can restore avatar control while a native
    # script wait is still active (the Birch lab handoff is one example), and
    # the overworld projection is still useful for diagnostics in that state.
    # Semantic UI actions above, including the wall-clock task, retain
    # ownership; only navigation must yield at this boundary.
    native_task_state = getattr(observation, "native_task_state", ()) or ()
    if len(native_task_state) >= 3 and native_task_state[2] is True:
        return EmeraldCampaignAction.WAIT
    if observation.rom_owned_movement:
        return EmeraldCampaignAction.WAIT
    if (
        observation.semantic_target is not None
        and observation.overworld is not None
        and observation.semantic_target.target_map == getattr(observation.overworld, "map_id", None)
        and _observed_interaction_goal(observation.overworld, observation.semantic_target) is not None
    ):
        # Once the ROM affordance is observed, let the generic interaction
        # navigator activate it.  This is important for the wall clock: the
        # physical approach tile alone does not guarantee that the observed
        # BG event will accept a direct A press.
        return EmeraldCampaignAction.ADVANCE_OBSERVED_OVERWORLD
    if (
        observation.objective_id == "set_wall_clock"
        and wall_clock_fact is False
        and observation.clock_target is not None
        and observation.controllable
        and observation.overworld is not None
    ):
        target, facing = observation.clock_target
        if observation.coordinates == target:
            if observation.overworld.facing == facing:
                return EmeraldCampaignAction.INTERACT_CLOCK
            return EmeraldCampaignAction.FACE_CLOCK
        return EmeraldCampaignAction.NAVIGATE_TO_CLOCK
    if observation.semantic_target is not None and observation.overworld is not None:
        # Other interaction targets are resolved from the current affordance
        # observation.  The campaign does not own coordinates, facing, or
        # the interaction button.
        return EmeraldCampaignAction.ADVANCE_OBSERVED_OVERWORLD
    if observation.controllable and observation.overworld is not None:
        return EmeraldCampaignAction.ADVANCE_OBSERVED_OVERWORLD
    return EmeraldCampaignAction.WAIT


def _observed_exit_goal(
    world: OverworldObservation,
    navigator: GoalAwareNavigator,
    semantic_target: SemanticTarget | None = None,
    navigation_progress: dict | None = None,
    navigation_policy: NavigationGoal | None = None,
    *,
    _probe_route_evidence: bool = True,
) -> ReachWarp | None:
    """Choose a tactical exit from the currently observed map.

    This is deliberately map-transition driven.  It does not identify the truck,
    house, stairs, or any other opening phase; the next observation decides
    again after the map changes.
    """
    if world is None or not world.controllable:
        return None
    # Cross-map affordances have two sources in live perception: ordinary ROM
    # warps and boundary MapConnections.  The latter intentionally live in
    # ``transitions`` rather than ``warps``; dropping them here means the
    # world graph can know a route that tactical policy never considers.
    exits = tuple(
        transition
        for transition in (getattr(world, "transitions", ()) or world.warps)
        if transition.destination is not None
        and transition.destination[0] != world.map_id
        and not (
            transition.kind == "map_connection"
            and transition_approach_position(transition)
            in {
                (world.map_id, coordinate)
                for coordinate in (
                    set(getattr(world, "dynamic_blocked_coordinates", ()))
                    | set(getattr(world, "static_blocked_coordinates", ()))
                )
            }
        )
    )
    if not exits:
        return None

    failure_signature = _observed_exit_failure_signature(
        world,
        semantic_target,
        navigation_policy,
    )
    if navigation_progress is not None:
        previous_failure = navigation_progress.get("failed_exit_search")
        if previous_failure == failure_signature:
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_NAVIGATION_TRACE: exit_search_suppressed "
                    f"frame={getattr(context, 'frame', None)!r} "
                    f"current={(world.map_id, world.player_coordinates)!r} "
                    "reason='identical failed exit search'"
                ),
                trace=True,
                prefix="CAMPAIGN_NAVIGATION_TRACE",
            )
            return None
        navigation_progress.pop("failed_exit_search", None)

    # Sort by Manhattan distance to minimize the number of expensive pathfinding
    # calls.  A warp already under the player or very close is likely the
    # intended one.
    def distance(warp):
        """Rank a cross-map exit by local Manhattan distance to the player."""

        return abs(warp.entry[1][0] - world.player_coordinates[0]) + abs(warp.entry[1][1] - world.player_coordinates[1])

    graph = None
    route_graph = None
    planned_next_maps: frozenset | None = None
    planned_next_edges: tuple = ()
    planned_route_maps: tuple = ()
    route_aligned: frozenset = frozenset()
    if semantic_target is not None and semantic_target.target_map is not None:
        # Use the world route as a direction-of-travel constraint, not merely
        # as a score for each observed exit.  Without this, a reverse edge can
        # remain cheaper than the next edge after a map transition and the
        # frame-local tactical planner can bounce between the two maps.
        try:
            from modules.world_navigation import get_world_map_graph

            route_graph = get_world_map_graph()
            world_route = route_graph.route(
                world.map_id,
                semantic_target.target_map,
                check_ports=True,
                from_coordinate=world.player_coordinates,
            )
            planned_route_maps = tuple(getattr(world_route, "maps", ()) or ())
            if world_route.edges:
                planned_next_edges = tuple(edge for edge in world_route.edges if edge.source_map == world.map_id)
                planned_next_maps = frozenset(edge.destination_map for edge in planned_next_edges)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            route_graph = None
    relevance = {
        transition: (
            classify_transition_relevance(transition, semantic_target, graph)
            if graph is not None
            else classify_transition_relevance(transition, semantic_target)
        )
        for transition in exits
    }
    trace = getattr(context, "stutter_trace", None)
    if trace is not None:
        route = None
        if semantic_target is not None and semantic_target.target_map is not None:
            try:
                from modules.world_navigation import get_world_map_graph

                route = (graph or get_world_map_graph()).route(world.map_id, semantic_target.target_map)
            except (AttributeError, RuntimeError, TypeError, ValueError):
                route = None
        trace.mark("navigation_boundary", True)
        trace.mark("navigation_current_map", world.map_id)
        trace.mark("navigation_player_position", world.player_coordinates)
        trace.mark("navigation_controllable", world.controllable)
        trace.mark("navigation_target", repr(semantic_target))
        trace.mark(
            "navigation_world_route",
            (
                None
                if route is None
                else {
                    "maps": route.maps,
                    "edges": tuple(
                        {
                            "type": edge.kind,
                            "source": edge.source_map,
                            "source_positions": edge.source_coordinates,
                            "destination": edge.destination_map,
                            "destination_positions": edge.destination_coordinates,
                            "estimated_cost": edge.estimated_cost,
                        }
                        for edge in route.edges
                    ),
                    "estimated_cost": route.estimated_cost,
                }
            ),
        )
        trace.mark(
            "navigation_observed_transitions",
            tuple(
                {
                    "type": transition.kind.upper(),
                    "source_position": transition.entry,
                    "destination": transition.destination,
                    "local_reachability": "not_evaluated",
                    "relevance": relevance[transition].name,
                    "survives_filtering": semantic_target is None
                    or relevance[transition] is TransitionRelevance.RELEVANT,
                }
                for transition in exits
            ),
        )
    if semantic_target is not None:
        relevant = tuple(transition for transition in exits if relevance[transition] is TransitionRelevance.RELEVANT)
        # A semantic map destination normally advances through a boundary
        # connection.  Interior ROM warps can also be globally relevant (for
        # example, a house can return to its town and then reach the target),
        # but must not outrank an available progression connection merely
        # because their local activation tile is closer.  Retain warp
        # candidates as a fallback when no connection can advance the route;
        # this preserves necessary backtracking and maps whose only observed
        # exit is an interior transition.  Remote interaction targets follow
        # the same progression rule; only a warp directly entering the target
        # map is allowed to outrank a boundary connection.
        # A direct boundary connection to the semantic target map is the
        # correct progression edge even when the target is an interaction.
        # Otherwise interior warps can win on local cost and send the player
        # through the house cycle while still being graph-reachable.
        progression = tuple(
            transition
            for transition in relevant
            if transition.kind == "map_connection"
            and transition.destination is not None
            and semantic_target.target_map == transition.destination[0]
        )
        # A map can expose a direct progression connection whose boundary is
        # not reachable from the current connected component.  Emerald's
        # Route 104 is one such map: the Rustboro boundary is north of the
        # Petalburg Woods detour, while the player can be standing at the
        # Woods' south exit.  Keep the direct connection as the first pass,
        # but retain relevant indirect transitions for a second pass if every
        # direct candidate is locally unreachable.
        indirect_relevant = tuple(transition for transition in relevant if transition not in progression)
        if progression:
            relevant = progression
        if relevant:
            exits = relevant
        else:
            # A target exists, but no known relevant route exists. Do not
            # silently turn an unrelated exit into a semantic route.
            return None

    candidates = sorted(exits, key=distance)

    def tactical_goal(target):
        """Apply objective-owned navigation policy to a live tactical target."""
        if navigation_policy is None:
            return target
        return replace(navigation_policy, target=target)

    if planned_next_maps:
        progressing = tuple(
            transition
            for transition in candidates
            if transition.destination is not None and transition.destination[0] in planned_next_maps
        )
        if progressing:
            candidates = progressing
        if len(planned_route_maps) >= 3:
            # An exit into a half of the next map with no road onward is not progress, however cheap it is (run 154658).
            from modules.exit_continuation import continuing_exits

            candidates = list(continuing_exits(candidates, planned_route_maps[1], planned_route_maps[2]))
    if planned_next_edges:
        # A map can have multiple transitions to the same next map. Prefer
        # the concrete edge chosen by the world route, especially after a
        # restart when the in-memory previous-transition guard is absent.
        # Petalburg Woods has south and north exits that both return to Route
        # 104, but only the north exit advances toward Rustboro.
        route_aligned = frozenset(
            transition
            for transition in candidates
            if any(
                transition.destination is not None
                and transition.destination[0] == edge.destination_map
                and transition.entry[1] in edge.source_coordinates
                for edge in planned_next_edges
            )
        )

    def connection_key(transition):
        """Identify the ROM connection strip represented by aligned entries."""
        if transition.kind != "map_connection" or transition.destination is None:
            return None
        # Every row generated from one ROM MapConnection is one executable
        # transition family.  The previous offset-based key treated rows on
        # Route 102's west boundary as separate problems when the live
        # destination coordinates were normalized differently, producing one
        # full Dijkstra search per row. Group by the stable ROM edge identity;
        # the final action source/destination reconciliation below still picks
        # the exact row that the returned plan can execute.
        return (
            transition.entry[0],
            transition.destination[0],
            transition.required_facing,
            transition.kind,
        )

    downstream_routes: dict[object, object] = {}
    if semantic_target is not None:
        goal_candidates: list[tuple[int, object, object]] = []
        for warp in candidates:
            try:
                downstream = transition_world_route(warp, semantic_target, graph)
            except (AttributeError, RuntimeError, TypeError, ValueError):
                downstream = False
            if downstream is None:
                continue
            downstream_routes[warp] = downstream
            goal_candidates.append((downstream.estimated_cost if downstream is not False else 0, warp, downstream))
        if not goal_candidates:
            return None
        # Prefer a locally observed boundary connection whenever it has a
        # viable downstream route.  Interior warps are often physically
        # closer, but selecting one solely on that distance can strand the
        # campaign in a house loop instead of advancing toward its semantic
        # map target.
        progressing_connections = tuple(
            warp
            for warp in candidates
            if warp.kind == "map_connection" and downstream_routes.get(warp) not in (None, False)
        )
        if semantic_target.kind is SemanticTargetKind.MAP:
            direct_target_warps = tuple()
        else:
            direct_target_warps = tuple(
                warp
                for warp in candidates
                if warp.kind != "map_connection"
                and warp.destination is not None
                and (
                    warp.destination[0] == semantic_target.target_map
                    or (
                        downstream_routes.get(warp) not in (None, False)
                        and all(edge.kind == "warp" for edge in downstream_routes[warp].edges)
                    )
                )
            )
        if progressing_connections and not direct_target_warps:
            candidates = progressing_connections
            goal_candidates = [candidate for candidate in goal_candidates if candidate[1] in progressing_connections]
        # Do not discard a transition solely because its static downstream
        # estimate is higher.  That estimate says nothing about whether the
        # transition's activation tile is locally reachable from the current
        # observation.  Local feasibility must be established before the
        # combined route score is compared.
    planning_groups: list[tuple[object, ...]] = []
    connection_groups: dict[tuple, list[object]] = {}
    # Ordinary door/stair warps can expose several source tiles for one ROM
    # destination.  They must be one navigation problem: evaluating them as
    # separate ReachWarp goals lets the anti-reversal filter discard the
    # cheapest exit before the final comparison, even though both exits land
    # at the same outdoor location.  Map connections retain their existing
    # strip grouping because their alignment offsets are meaningful.
    for transition in candidates:
        key = connection_key(transition)
        if key is None and transition.kind != "map_connection" and transition.destination is not None:
            key = ("same_destination_warp", transition.kind, transition.destination)
        if key is None:
            planning_groups.append((transition,))
        elif key not in connection_groups:
            group: list[object] = []
            connection_groups[key] = group
            planning_groups.append(group)
            group.append(transition)
        else:
            connection_groups[key].append(transition)
    ranked: list[tuple[tuple, object]] = []
    previous_transition = None if navigation_progress is None else navigation_progress.get("previous_transition")

    def is_immediate_reverse(warp) -> bool:
        """Return whether an exit exactly reverses the previous transition."""

        if previous_transition is None or warp.destination is None:
            return False
        # New execution state retains the complete observed transition. This
        # matters when two exits return to the same map (Petalburg Woods has
        # both a south and a north Route 104 exit): only the exact inverse of
        # the entry transition is an immediate reversal.
        previous_entry = getattr(previous_transition, "entry", None)
        previous_destination = getattr(previous_transition, "destination", None)
        if previous_entry is not None and previous_destination is not None:
            return (
                warp.entry == previous_destination
                and warp.destination == previous_entry
                and not (semantic_target is not None and semantic_target.target_map == previous_entry[0])
            )
        # Preserve compatibility with older callers/tests that provide only
        # the source and destination map IDs.
        return (
            len(previous_transition) >= 2
            and warp.entry[0] == previous_transition[1]
            and warp.destination[0] == previous_transition[0]
            and not (semantic_target is not None and semantic_target.target_map == previous_transition[0])
        )

    # Evaluate every observed candidate that could advance the semantic goal.
    # The world route is a quality discriminator; local path cost remains the
    # tie-breaker among equally good downstream routes.
    skipped_candidates: dict[str, int] = {}
    skipped_errors: list[str] = []

    def group_target(group):
        representative = group[0]
        return (
            ReachWarp(destination_map=representative.destination[0], warps=tuple(group))
            if len(group) > 1
            else ReachWarp(
                destination_map=representative.destination[0],
                destination=representative.destination,
                warp=representative,
            )
        )

    for group in planning_groups:
        representative = group[0]
        target = group_target(group)
        try:
            diagnostic_print(
                lambda: (
                    "NAVIGATION_REQUEST: caller='emerald_capabilities.exit_candidate' "
                    f"start={(world.map_id, world.player_coordinates)!r} "
                    f"goal={target!r} "
                    f"trainer_mode={getattr(getattr(getattr(tactical_goal(target), 'constraints', None), 'trainer_mode', None), 'name', None)!r}"
                ),
                trace=True,
                prefix="NAVIGATION_REQUEST",
            )
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_PLAN_TRACE: phase=exit_candidate_begin "
                    f"frame={getattr(context, 'frame', None)!r} current={world.map_id, world.player_coordinates!r} "
                    f"goal={target!r}"
                ),
                trace=True,
            )
            # Use the production Dijkstra cost model so exit candidates are
            # comparable with the rest of campaign navigation.
            plan = navigator.plan(
                (world.map_id, world.player_coordinates),
                tactical_goal(target),
                algorithm="dijkstra",
            )
            diagnostic_print(lambda: ("CAMPAIGN_PLAN_TRACE: phase=exit_candidate_end " f"plan={plan!r}"), trace=True)
        except NavigationError as error:
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_PLAN_TRACE: phase=exit_candidate_error "
                    f"frame={getattr(context, 'frame', None)!r} error={str(error)!r} "
                    f"tiles={len(navigator.world.tiles)} "
                    f"start_neighbors={navigator.world.neighbors((world.map_id, world.player_coordinates))!r} "
                    f"transitions={len(navigator.world.transitions or navigator.world.warps)}"
                ),
                trace=True,
            )
            skipped_candidates["navigation_error"] = skipped_candidates.get("navigation_error", 0) + 1
            if len(skipped_errors) < 3:
                skipped_errors.append(str(error)[:100])
            continue
        # Navigation providers are allowed to decline a candidate without a
        # plan.  Treat that the same as an unreachable local exit rather than
        # dereferencing a diagnostic-only None result.
        if plan is None:
            skipped_candidates["no_plan"] = skipped_candidates.get("no_plan", 0) + 1
            continue
        warp = representative
        if len(group) > 1:
            final_action = plan.actions[-1] if plan.actions else None
            final_source = getattr(final_action, "source", None)

            def action_source_matches(transition) -> bool:
                approach = transition_approach_position(transition)
                approach_source = approach[1] if isinstance(approach, tuple) and len(approach) == 2 else None
                return (
                    final_source == transition.entry
                    or final_source in tuple(getattr(transition, "activation_locations", ()) or ())
                    or final_source == approach_source
                )

            matching = tuple(
                transition
                for transition in group
                if plan.actions
                and plan.actions[-1].action_type.name == "WARP"
                and plan.actions[-1].destination == transition.destination
                and action_source_matches(transition)
            )
            # A few legacy transition records do not expose their activation
            # side in the action source.  Destination equality is still a
            # valid fallback when the group has a single equal-cost identity;
            # preserve deterministic source ordering rather than discarding
            # an otherwise executable plan.
            if not matching and plan.actions and plan.actions[-1].action_type.name == "WARP":
                matching = tuple(
                    transition for transition in group if plan.actions[-1].destination == transition.destination
                )[:1]
            if not matching:
                # The group plan reached some exit but its final action cannot be tied to one transition (live run 29:
                # the Petalburg Pokémon Center, two doors to one destination, left the bot with no exit and a search
                # storm). Plan each door as its own goal, which names the transition by construction.
                _report_exit_group_unmatched(world, group, plan)
                individual: list[tuple[object, object]] = []
                for transition in group:
                    try:
                        single_plan = navigator.plan(
                            (world.map_id, world.player_coordinates),
                            tactical_goal(
                                ReachWarp(
                                    destination_map=transition.destination[0],
                                    destination=transition.destination,
                                    warp=transition,
                                )
                            ),
                            algorithm="dijkstra",
                        )
                    except NavigationError:
                        continue
                    if single_plan is not None:
                        individual.append((single_plan, transition))
                if not individual:
                    # Live run 17 stood in the Petalburg Pokémon Center for 180 s: the group plan ended in a WARP at door (7, 8) whose
                    # recorded destination differed from both doors' ((0, 0), (7, 8) against (20, 16)), and neither single-door goal
                    # could be planned. The plan itself is executable and names its door by source tile, so use it. A group plan that
                    # does not end in a warp (the case above) is still rejected.
                    by_source = tuple(
                        transition
                        for transition in group
                        if plan.actions
                        and plan.actions[-1].action_type.name == "WARP"
                        and action_source_matches(transition)
                    )
                    if not by_source:
                        skipped_candidates["no_matching_transition"] = (
                            skipped_candidates.get("no_matching_transition", 0) + 1
                        )
                        continue
                    warp = by_source[0]
                    print_always(
                        lambda: (
                            "CAMPAIGN_EXIT_SOURCE_MATCH: "
                            f"map={getattr(world, 'map_id', None)!r} door={getattr(warp, 'entry', None)!r} "
                            "reason='group plan ends in a warp whose source names the door; its destination record differs'"
                        )
                    )
                    individual = [(plan, warp)]
                plan, warp = min(
                    individual,
                    key=lambda item: (
                        (
                            getattr(getattr(item[0], "metrics", None), "total_route_cost", None)
                            if getattr(getattr(item[0], "metrics", None), "total_route_cost", None) is not None
                            else float("inf")
                        ),
                        repr(item[1].entry),
                    ),
                )
            else:
                warp = matching[0]
        metrics = plan.metrics
        downstream = downstream_routes.get(warp, False)
        downstream_cost = downstream.estimated_cost if downstream not in (None, False) else 0
        local_cost = metrics.total_route_cost if metrics else float("inf")
        total_route_cost = downstream_cost + local_cost
        immediate_reverse = is_immediate_reverse(warp)
        ranked.append(
            (
                (
                    0 if warp in route_aligned else 1,
                    total_route_cost,
                    downstream_cost,
                    metrics.encounter_opportunities if metrics else float("inf"),
                    local_cost,
                    metrics.movement_actions if metrics else float("inf"),
                    warp.entry[1],
                ),
                warp,
                immediate_reverse,
            )
        )
    if trace is not None:
        trace.mark(
            "navigation_candidate_evaluations",
            tuple(
                {
                    "type": transition.kind.upper(),
                    "source_position": transition.entry,
                    "destination": transition.destination,
                    "local_reachability": any(candidate[1] is transition for candidate in ranked),
                    "local_movement_cost": next(
                        (candidate[0][4] for candidate in ranked if candidate[1] is transition), None
                    ),
                    "downstream_world_route_cost": (
                        downstream_routes[transition].estimated_cost if transition in downstream_routes else None
                    ),
                    "total_cost": next((candidate[0][1] for candidate in ranked if candidate[1] is transition), None),
                    "relevance": relevance[transition].name,
                    "survives_filtering": transition in candidates,
                    "selected": False,
                }
                for transition in exits
            ),
        )
    # The exits the world route actually uses (``route_aligned``) decide whether the target is reachable. Another exit that plans
    # (Petalburg Woods' south door, which only returns to Route 104) is not progress: supervised run 8 cycled through it while
    # James cut the aligned north exit, and the probe never ran because some candidate still planned.
    aligned_reachable = (not route_aligned) or any(item[1] in route_aligned for item in ranked)
    if ranked and aligned_reachable and _probe_route_evidence:
        _clear_travel_route_evidence(world.map_id, semantic_target)
    cut_by_trainers: tuple[str, ...] = ()
    if (not ranked or not aligned_reachable) and _probe_route_evidence and semantic_target is not None:
        probe_groups = (
            tuple(group for group in planning_groups if any(transition in route_aligned for transition in group))
            if route_aligned
            else tuple(planning_groups)
        )
        cut_by_trainers = _publish_travel_route_evidence(
            world,
            navigator,
            semantic_target,
            navigation_policy,
            tuple(group_target(group) for group in probe_groups),
            navigation_progress,
        )
        if cut_by_trainers:
            # A proven cut means no other exit is progress: wait for the controller to promote the trainer.
            ranked = []
    if not ranked:
        if semantic_target is not None and indirect_relevant and not cut_by_trainers:
            observed_transitions = tuple(getattr(world, "transitions", ()) or world.warps)
            fallback_transitions = tuple(
                transition for transition in observed_transitions if transition in indirect_relevant
            )
            # If the direct target boundary is stranded in the current local
            # component, an interior warp is the intended way to reach the
            # next component.  Keep other boundary connections as a fallback
            # only when no relevant interior warp was observed; otherwise a
            # cheap but wrong town connection can win before the detour (for
            # example, Route 104's Petalburg Woods south entrance versus its
            # reachable Petalburg boundary).
            indirect_warps = tuple(
                transition for transition in fallback_transitions if transition.kind != "map_connection"
            )
            if indirect_warps:
                fallback_transitions = indirect_warps
            # The fallback re-plans with only the indirect transitions. When they are every transition already
            # observed there is nothing narrower to try, and recursing re-ran the identical search until the
            # interpreter's limit (live run 28: ~960 searches per money trainer from the Petalburg Pokémon Center,
            # 19 trainers). Say why the candidates were rejected instead.
            if fallback_transitions and set(fallback_transitions) == set(observed_transitions):
                _report_exit_search_exhausted(world, skipped_candidates, skipped_errors)
                fallback_transitions = ()
            if fallback_transitions:
                fallback_world = replace(
                    world,
                    transitions=fallback_transitions,
                    warps=tuple(transition for transition in world.warps if transition in fallback_transitions),
                )
                fallback = _observed_exit_goal(
                    fallback_world,
                    navigator,
                    semantic_target,
                    navigation_progress,
                    navigation_policy,
                    _probe_route_evidence=False,
                )
                if fallback is not None:
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_NAVIGATION_TRACE: indirect_progression_fallback "
                            f"frame={getattr(context, 'frame', None)!r} "
                            f"map={world.map_id!r} target={semantic_target.target_map!r} "
                            f"transitions={len(fallback_transitions)}"
                        ),
                        trace=True,
                    )
                    return fallback
        # Preserve targetless escape behavior. With a semantic target, a
        # locally blocked relevant transition is explicit rather than an
        # excuse to choose an unrelated exit.
        if semantic_target is not None:
            if navigation_progress is not None:
                navigation_progress["failed_exit_search"] = failure_signature
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_NAVIGATION_TRACE: exit_search_failed "
                    f"frame={getattr(context, 'frame', None)!r} "
                    f"current={(world.map_id, world.player_coordinates)!r} "
                    "reason='no locally reachable candidate under current constraints'"
                ),
                trace=True,
                prefix="CAMPAIGN_NAVIGATION_TRACE",
            )
            return None
        if navigation_progress is not None:
            navigation_progress["failed_exit_search"] = failure_signature
        selected = candidates[0]
    else:
        # Prefer continuing through a relevant, locally reachable exit over
        # immediately reversing the transition just completed.  If every
        # viable exit is a reversal, retain the ordinary cost ordering so
        # legitimate backtracking remains possible.
        forward = tuple(item for item in ranked if not item[2])
        pool = forward or tuple(ranked)
        selected = min(pool, key=lambda item: item[0])[1]
    if trace is not None:
        trace.mark(
            "navigation_selected_transition",
            {
                "type": selected.kind.upper(),
                "source_position": selected.entry,
                "destination": selected.destination,
                "relevance": relevance[selected].name,
            },
        )
    diagnostic_print(
        lambda: (
            "CAMPAIGN_NAVIGATION_TRACE: phase=exit_selection "
            f"frame={getattr(context, 'frame', None)!r} "
            f"current={(world.map_id, world.player_coordinates)!r} "
            f"target={getattr(semantic_target, 'target_map', None)!r} "
            f"candidates={tuple({
                'entry': item[1].entry,
                'destination': item[1].destination,
                'cost': item[0][1],
                'local_cost': item[0][4],
                'reverse': item[2],
                'selected': item[1] is selected,
            } for item in ranked)!r}"
        ),
        trace=True,
        prefix="CAMPAIGN_NAVIGATION_TRACE",
    )
    return ReachWarp(destination_map=selected.destination[0], destination=selected.destination, warp=selected)


TRAVEL_EVIDENCE_BUDGET_SECONDS = 4.0
TRAVEL_EVIDENCE_REPROBE_SECONDS = 5.0


def _clear_travel_route_evidence(map_id, semantic_target) -> None:
    """A trainer-safe exit toward the target exists again: an earlier cut claim on this map no longer applies."""

    try:
        evidence = getattr(context, "campaign_scripted_route", None)
        if (
            evidence is not None
            and getattr(evidence, "travel", False)
            and evidence.map_id == map_id
            and evidence.goal == repr(semantic_target)
        ):
            context.campaign_scripted_route = None
    except (AttributeError, TypeError):
        pass


def _publish_travel_route_evidence(
    world,
    navigator,
    semantic_target,
    navigation_policy,
    targets: tuple,
    navigation_progress: dict | None,
) -> tuple[str, ...]:
    """Every observed exit toward a map target failed under AVOID: ask which hazard trainers, if any, are the cut.

    The probe re-plans the same exit goals with the same navigator, differing only in an allowance for one hazard trainer
    (or all of them jointly), so the answer is evidence from the live world and not a model. A proven cut is published as
    ``context.campaign_scripted_route`` (``travel=True``) for the controller's route-risk promotion; nothing is claimed
    when no allowance restores a route. Returns the proven trainer ids, empty when nothing was proven.

    Runs once per failed search and at most every ``TRAVEL_EVIDENCE_REPROBE_SECONDS`` of wall time (a wandering object
    changes the failure signature every frame); the budget bounds the frame cost, and a probe that runs out of time proves
    nothing. Never raises.
    """

    constraints = getattr(navigation_policy, "constraints", None)
    if (
        navigation_policy is None
        or not targets
        or getattr(getattr(constraints, "trainer_mode", None), "name", None) != "AVOID"
        or getattr(constraints, "allow_forced_trainer_exposure", False)
    ):
        return ()
    try:
        from modules.nuzlocke.scripted_route_evidence import ScriptedRouteEvidence, find_forced_trainers

        now = time.monotonic()
        previous = None if navigation_progress is None else navigation_progress.get("travel_evidence")
        if previous is not None and now - previous[0] < TRAVEL_EVIDENCE_REPROBE_SECONDS:
            return previous[1]
        deadline = now + TRAVEL_EVIDENCE_BUDGET_SECONDS
        start = (world.map_id, world.player_coordinates)

        def plan(_world, probe_start, probe_goal):
            for target in targets:
                if time.monotonic() >= deadline:
                    raise TimeoutError("travel route evidence budget exhausted")
                try:
                    result = navigator.plan(
                        probe_start,
                        replace(navigation_policy, target=target, constraints=probe_goal.constraints),
                        algorithm="dijkstra",
                    )
                except NavigationError:
                    continue
                if result is not None:
                    return result
            raise NavigationError("no exit reachable with this allowance")

        probe_world = getattr(navigator, "world", None) or world
        forced, probed, jointly = find_forced_trainers(probe_world, start, navigation_policy, plan)
        timed_out = time.monotonic() >= deadline
        if navigation_progress is not None:
            navigation_progress["travel_evidence"] = (time.monotonic(), forced)
        if forced:
            context.campaign_scripted_route = ScriptedRouteEvidence(
                map_id=world.map_id,
                goal=repr(semantic_target),
                forced_trainer_ids=forced,
                probed_trainer_ids=probed,
                jointly=jointly,
                frame=getattr(context, "frame", None),
                reason="every exit toward the target failed under AVOID; allowing the listed trainers restored one",
                travel=True,
            )
        else:
            _clear_travel_route_evidence(world.map_id, semantic_target)
        if not forced and not probed:
            return forced  # no hazard trainer exists to blame: nothing was probed, so there is nothing to report (houses, empty maps)
        print_always(
            lambda: (
                "CAMPAIGN_TRAVEL_ROUTE_EVIDENCE: "
                f"target={getattr(semantic_target, 'target_map', None)!r} map={world.map_id!r} forced={forced!r} "
                f"probed={probed!r} jointly={jointly!r} timed_out={timed_out!r} "
                + (
                    "action='trainer promotion will be considered'"
                    if forced
                    else "action='no trainer proven as the cut; nothing promoted'"
                )
            )
        )
        return forced
    except Exception as error:  # evidence is a diagnostic aid and must never break navigation
        print_always(lambda: f"CAMPAIGN_TRAVEL_ROUTE_EVIDENCE_FAILED: {type(error).__name__}: {error}")
        return ()


_last_exit_exhausted_signature: tuple | None = None
_last_exit_unmatched_signature: tuple | None = None


def _report_exit_group_unmatched(world, group, plan) -> None:
    """Once per situation, record the final action of a group plan and the doors it failed to match.

    Live run 29 rejected the Petalburg Pokémon Center's two-door group this way and only the count was logged; the
    final action's type, source and destination against each door's entry and destination name the mismatch.
    """

    global _last_exit_unmatched_signature
    actions = tuple(getattr(plan, "actions", ()) or ())
    final = actions[-1] if actions else None
    final_text = (
        f"{getattr(getattr(final, 'action_type', None), 'name', None)} "
        f"source={getattr(final, 'source', None)!r} destination={getattr(final, 'destination', None)!r}"
        if final is not None
        else "no actions"
    )
    doors = tuple(
        (
            getattr(transition, "entry", None),
            getattr(transition, "destination", None),
            getattr(transition, "kind", None),
        )
        for transition in group
    )
    signature = (getattr(world, "map_id", None), final_text, doors)
    if signature == _last_exit_unmatched_signature:
        return
    _last_exit_unmatched_signature = signature
    print_always(
        lambda: (
            "CAMPAIGN_EXIT_GROUP_UNMATCHED: "
            f"map={getattr(world, 'map_id', None)!r} actions={len(actions)} final=[{final_text}] "
            f"doors={doors!r} action='planning each door separately'"
        )
    )


def _report_exit_search_exhausted(world, skipped: dict[str, int], errors: list[str]) -> None:
    """Record, once per distinct situation, why every exit candidate on this map was rejected."""

    global _last_exit_exhausted_signature
    signature = (
        getattr(world, "map_id", None),
        getattr(world, "player_coordinates", None),
        tuple(sorted(skipped.items())),
    )
    if signature == _last_exit_exhausted_signature:
        return
    _last_exit_exhausted_signature = signature
    print_always(
        lambda: (
            "CAMPAIGN_EXIT_SEARCH_EXHAUSTED: "
            f"map={getattr(world, 'map_id', None)!r} player={getattr(world, 'player_coordinates', None)!r} "
            f"rejected={dict(skipped)!r} errors={errors!r} action='no narrower fallback; returning no exit'"
        )
    )


def _observed_exit_failure_signature(world, semantic_target, navigation_policy):
    """Identify one failed local-exit search without hiding live changes.

    Exit selection is re-entered on every capability frame.  A blocked trainer
    boundary used to make that loop rerun the same expensive search for every
    observed connection row and then repeat the whole batch on the next frame.
    Keep the suppression key tied to the movement-relevant observation: a new
    tile, transition topology, dynamic blocker, trainer geometry, or policy
    must permit a fresh attempt.
    """

    revision_getter = getattr(world, "revision_key", None)
    try:
        revisions = revision_getter() if callable(revision_getter) else None
    except (AttributeError, RuntimeError, TypeError, ValueError):
        revisions = None

    def transition_signature(transition):
        return (
            getattr(transition, "kind", None),
            getattr(transition, "entry", None),
            getattr(transition, "destination", None),
            getattr(transition, "required_facing", None),
            getattr(transition, "activation", None),
            tuple(sorted(getattr(transition, "activation_locations", ()) or (), key=repr)),
            getattr(transition, "activation_direction", None),
        )

    def trigger_signature(trigger):
        return (
            getattr(trigger, "trigger_id", None),
            getattr(trigger, "affordance_id", None),
            getattr(trigger, "condition_active", None),
            getattr(trigger, "trainer_defeated", None),
            tuple(sorted(getattr(trigger, "hazard_locations", ()) or (), key=repr)),
            tuple(sorted(getattr(trigger, "activation_locations", ()) or (), key=repr)),
            tuple(sorted(getattr(trigger, "engagement_locations", ()) or (), key=repr)),
        )

    return (
        (getattr(world, "map_id", None), getattr(world, "player_coordinates", None)),
        repr(semantic_target),
        repr(navigation_policy),
        revisions,
        tuple(sorted(getattr(world, "dynamic_blocked_coordinates", ()) or (), key=repr)),
        tuple(sorted(getattr(world, "static_blocked_coordinates", ()) or (), key=repr)),
        tuple(
            sorted(
                (
                    transition_signature(item)
                    for item in (getattr(world, "transitions", ()) or getattr(world, "warps", ()))
                ),
                key=repr,
            )
        ),
        tuple(sorted((trigger_signature(item) for item in getattr(world, "triggers", ()) or ()), key=repr)),
        tuple(
            sorted(
                (
                    (
                        getattr(obj, "local_id", None),
                        getattr(obj, "location", None),
                        getattr(obj, "trainer_defeated", None),
                    )
                    for obj in getattr(world, "objects", ()) or ()
                ),
                key=repr,
            )
        ),
    )


def _scripted_interruption_is_actionable() -> bool:
    """Return whether a ROM-owned interaction currently owns the frame."""

    try:
        return classify_interaction(observe_interaction()) in {
            InteractionType.DIALOGUE,
            InteractionType.CHOICE,
            InteractionType.MENU,
            InteractionType.BATTLE,
            InteractionType.SPECIAL_INTERACTION,
        }
    except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
        return False


def _traceback_hint(error: BaseException, *, limit: int = 8) -> str:
    """The innermost distinct frames of an exception, so a bare ``RecursionError`` names its cycle.

    A RecursionError carries a thousand repeating frames and the log only had the class name (live run 28 looped
    on one while funding a restock), so keep the last few *distinct* ``function:line`` pairs, innermost first.
    """

    try:
        import traceback

        seen: list[str] = []
        for frame in reversed(traceback.extract_tb(error.__traceback__)):
            label = f"{frame.name}:{frame.lineno}"
            if label not in seen:
                seen.append(label)
            if len(seen) >= limit:
                break
        return f" [frames: {' <- '.join(seen)}]" if seen else ""
    except Exception:  # a diagnostic must never raise
        return ""


def observation_driven_overworld_progression(
    interrupt: Callable[[], bool] | None = None,
    semantic_target: SemanticTarget | None = None,
    execution_cache: dict | None = None,
    objective_id: str | None = None,
    navigation_policy: NavigationGoal | None = None,
    completion_observed: bool | None = None,
    initial_observation=None,
    interruption_handler: Callable[[], Iterator[object]] | None = None,
) -> Iterator[object]:
    """Advance through observed overworld affordances one input at a time.

    A non-controllable scripted transition naturally produces no goal and no
    input.  Once control is returned, the current map's observed exit becomes
    a tactical ``ReachWarp`` goal.  The loop is recreated after a map change,
    so it never carries an opening route across an asynchronous transition.
    """
    # The campaign loop is recreated only at semantic/map boundaries.  Keep
    # the tactical loop in the short-lived capability generator so its
    # bounded AgentControlLoop route cache survives the next observation.
    # This is execution state, not campaign history: dropping the capability
    # drops the cache as well.
    execution_cache = execution_cache if execution_cache is not None else {}
    initial_observation = _normalize_overworld_observation(initial_observation)
    use_initial_observation = initial_observation is not None

    def navigation_observation(goal):
        """Observe interaction state while reusing this frame's world read."""

        nonlocal use_initial_observation
        if use_initial_observation:
            use_initial_observation = False
            return observe_agent(
                goal=goal,
                overworld_observation=initial_observation,
            )
        return observe_agent(
            goal=goal,
            overworld_observation=execution_cache.get("current_overworld"),
        )

    while True:
        # Navigation is subordinate to all semantic UI actions.  The caller
        # supplies the current-frame interrupt predicate so a route generator
        # cannot consume an input after dialogue/menu/naming/confirmation has
        # become actionable.
        if interrupt is not None and interrupt():
            if interruption_handler is not None:
                yield from interruption_handler()
            else:
                yield
            continue
        # ``player_avatar_is_controllable`` can become true before the ROM
        # releases its native script context.  In that handoff window the
        # overworld snapshot is diagnostic only: planning from it produces
        # repeated zero-action or full-route searches while the interaction
        # executor correctly refuses to issue movement input.  Close any
        # cached tactical loop and preserve this capability until the script
        # is settled.
        if _rom_script_is_active():
            cached = execution_cache.pop("overworld", None)
            close = getattr(cached[1], "close", None) if cached is not None else None
            if callable(close):
                close()
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_NAVIGATION_WAIT: "
                    f"frame={getattr(context, 'frame', None)!r} "
                    "reason='rom_script_owns_frame' action='preserve_capability'"
                ),
                trace=True,
                prefix="CAMPAIGN_NAVIGATION_WAIT",
            )
            yield
            continue
        if use_initial_observation:
            current = initial_observation
            use_initial_observation = False
        else:
            try:
                current = _normalize_overworld_observation(perceive_overworld())
            except (AttributeError, RuntimeError, TypeError, ValueError):
                current = None

        diagnostic_print(
            lambda: (
                "CAMPAIGN_NAVIGATION_OBSERVATION: "
                f"frame={getattr(context, 'frame', None)!r} "
                f"type={type(current).__name__!r} "
                f"map={getattr(current, 'map_id', None)!r} "
                f"position={getattr(current, 'player_coordinates', None)!r} "
                f"controllable={getattr(current, 'controllable', None)!r} "
                f"transition={getattr(current, 'transition_in_progress', None)!r}"
            ),
            trace=True,
        )

        execution_cache["current_overworld"] = current
        progress = execution_cache.setdefault("navigation_progress", {})
        pending_transition = progress.get("pending_transition")
        if pending_transition is not None and current is not None:
            pending_entry = getattr(pending_transition, "entry", None)
            pending_destination = getattr(pending_transition, "destination", None)
            if pending_entry is not None and pending_destination is not None:
                destination = pending_destination
                if destination is not None and current.map_id == destination[0] and current.map_id != pending_entry[0]:
                    # mGBA can expose the destination map header before the
                    # avatar has a valid coordinate in that map. Boundary
                    # coordinates such as (19, -1) are a transition settling
                    # observation, not evidence that the selected connection
                    # was wrong. Preserve capability-level transition
                    # ownership until a static destination tile is visible;
                    # otherwise cache eviction below drops the tactical loop
                    # before it can confirm the destination.
                    tile_at = getattr(current, "tile_at", None)
                    if callable(tile_at) and tile_at(current.player_coordinates) is None:
                        settling_observations = progress.get("settling_observations", 0) + 1
                        progress["settling_observations"] = settling_observations
                        diagnostic_print(
                            lambda: (
                                "CAMPAIGN_NAVIGATION_WAIT: destination_coordinate_settling "
                                f"frame={getattr(context, 'frame', None)!r} "
                                f"observed={(current.map_id, current.player_coordinates)!r} "
                                f"expected={destination!r} observation={settling_observations}"
                            ),
                            trace=True,
                        )
                        yield
                        continue
                    _record_completed_navigation_transition(
                        progress,
                        pending_transition,
                        semantic_target,
                    )
                    progress["previous_transition"] = pending_transition
                    progress.pop("pending_transition", None)
                    progress.pop("settling_observations", None)
            elif _canonical_map_id(current.map_id) == _canonical_map_id(pending_transition[1]) and _canonical_map_id(
                current.map_id
            ) != _canonical_map_id(pending_transition[0]):
                _record_completed_navigation_transition(progress, pending_transition, semantic_target)
                progress["previous_transition"] = pending_transition
                progress.pop("pending_transition", None)
        # A tactical plan is deliberately local to this observation.  The
        # next frame gets a new navigator and cannot inherit route ownership.
        if current is None or not getattr(current, "controllable", False):
            yield
            continue
        navigator = GoalAwareNavigator(NavigationWorld.from_overworld(current))
        cache_key = (semantic_target, current.map_id)
        continuation_route = execution_cache.get("continuation_route")
        if continuation_route is not None:
            actions = tuple(getattr(continuation_route, "actions", ()) or ())
            origin = actions[0].source if actions else getattr(continuation_route, "destination", None)
            current_location = (_canonical_map_id(current.map_id), current.player_coordinates)
            normalized_origin = (
                (_canonical_map_id(origin[0]), origin[1]) if isinstance(origin, tuple) and len(origin) == 2 else None
            )
            if normalized_origin == current_location:
                continuation_goal = navigation_policy or NavigationGoal(semantic_target)
                loop = AgentControlLoop(
                    lambda: navigation_observation(continuation_goal),
                    goal=continuation_goal,
                    navigation_plan=continuation_route,
                ).run()
                execution_cache["overworld"] = (cache_key, loop)
                execution_cache.pop("continuation_route", None)
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RECOVERY_HANDOFF: continuation_route_adopted=True "
                        f"origin={normalized_origin!r} destination={getattr(continuation_route, 'destination', None)!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_RECOVERY_HANDOFF",
                )
                try:
                    next(loop)
                except StopIteration:
                    execution_cache.pop("overworld", None)
                    yield
                    continue
                yield
                continue
            if normalized_origin != current_location:
                # The parent route was composed from a stale coordinate,
                # different map, or different Center exit. Drop it only after
                # the fresh observation proves that its first action cannot
                # apply.
                execution_cache.pop("continuation_route", None)
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RECOVERY_HANDOFF: continuation_route_discarded=True "
                        f"reason='origin_mismatch' origin={normalized_origin!r} current={current_location!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_RECOVERY_HANDOFF",
                )
        cached = execution_cache.get("overworld")
        if cached is not None and cached[0] != cache_key:
            evicted = execution_cache.pop("overworld", None)
            close = getattr(evicted[1], "close", None) if evicted is not None else None
            if callable(close):
                close()
                cached = None
        # A current-map interaction owns this capability only while its ROM
        # affordance is positively observed.  A static object can disappear
        # for a frame while its hide flag/object table is settling.  If an
        # older tactical loop remains mounted, it will keep planning the raw
        # semantic trigger and turn that observation gap into repeated
        # ``not found`` searches.  Release that loop at the boundary so the
        # controller can obtain a fresh, conservative observation.
        if (
            not getattr(current, "transition_in_progress", False)
            and semantic_target is not None
            and semantic_target.kind is SemanticTargetKind.INTERACTION
            and semantic_target.target_map == current.map_id
            and _observed_interaction_goal(
                current,
                semantic_target,
                completion_observed=completion_observed,
            )
            is None
        ):
            evicted = execution_cache.pop("overworld", None)
            close = getattr(evicted[1], "close", None) if evicted is not None else None
            if callable(close):
                close()
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_NAVIGATION_BOUNDARY: "
                    f"frame={getattr(context, 'frame', None)!r} "
                    f"map={current.map_id!r} "
                    f"interaction={semantic_target.interaction_id!r} "
                    "reason='semantic_affordance_not_observed' "
                    "action='discard_cached_tactical_loop'"
                ),
                trace=True,
            )
            return
        if cached is not None:
            loop = cached[1]
            try:
                result = next(loop)
            except StopIteration:
                execution_cache.pop("overworld", None)
            else:
                # A tactical loop owns a concrete observed transition.  If
                # that transition becomes unreachable (dynamic NPCs and
                # scripts can change the local affordance), discard the loop
                # so this observation-driven layer can resolve a fresh exit
                # rather than replaying a stale ReachWarp forever.
                if (
                    isinstance(result, tuple)
                    and len(result) >= 3
                    and getattr(result[2], "result_type", None) is ActionResultType.UNREACHABLE
                ):
                    close = getattr(loop, "close", None)
                    if callable(close):
                        close()
                    execution_cache.pop("overworld", None)
            yield
            continue
        # A destination map can expose a valid avatar and map header before
        # the ROM has finished its map-entry handoff.  In particular,
        # Task_MapNamePopUpWindow is installed on entry and can coexist with a
        # stale pre-transition observation.  Wait for that boundary to clear
        # before selecting a fresh exit; an existing tactical loop above still
        # owns and settles its transition.
        if getattr(current, "transition_in_progress", False):
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_NAVIGATION_WAIT: "
                    f"frame={getattr(context, 'frame', None)!r} "
                    f"map={current.map_id!r} position={current.player_coordinates!r} "
                    f"signals={getattr(current, 'transition_signals', ())!r}"
                ),
                trace=True,
            )
            yield
            continue
        interaction_goal = _observed_interaction_goal(
            current,
            semantic_target,
            completion_observed=completion_observed,
        )
        if interaction_goal is not None:
            _publish_navigation_intent(semantic_target, "INTERACT")
            interaction_tactical_goal = (
                replace(navigation_policy, target=interaction_goal)
                if navigation_policy is not None
                else interaction_goal
            )
            loop = AgentControlLoop(
                lambda: navigation_observation(interaction_tactical_goal),
                goal=interaction_tactical_goal,
            ).run()
            execution_cache["overworld"] = (cache_key, loop)
            try:
                next(loop)
            except StopIteration:
                execution_cache.pop("overworld", None)
                yield
                continue
            yield
            continue
        petalburg_wally_gate_goal = _observed_petalburg_wally_gate_goal(current, semantic_target)
        if petalburg_wally_gate_goal is not None:
            _publish_navigation_intent(semantic_target, "INTERACT ROM GYM GATE")
            gate_tactical_goal = (
                replace(navigation_policy, target=petalburg_wally_gate_goal)
                if navigation_policy is not None
                else petalburg_wally_gate_goal
            )
            loop = AgentControlLoop(
                lambda: navigation_observation(gate_tactical_goal),
                goal=gate_tactical_goal,
            ).run()
            execution_cache["overworld"] = (cache_key, loop)
            try:
                next(loop)
            except StopIteration:
                execution_cache.pop("overworld", None)
                yield
                continue
            yield
            continue
        blocking_boundary_gate_goal = _observed_blocking_boundary_gate_goal(current, semantic_target)
        if blocking_boundary_gate_goal is not None:
            _publish_navigation_intent(semantic_target, "INTERACT BLOCKING BOUNDARY GATE")
            gate_tactical_goal = (
                replace(navigation_policy, target=blocking_boundary_gate_goal)
                if navigation_policy is not None
                else blocking_boundary_gate_goal
            )
            loop = AgentControlLoop(
                lambda: navigation_observation(gate_tactical_goal),
                goal=gate_tactical_goal,
            ).run()
            execution_cache["overworld"] = (cache_key, loop)
            try:
                next(loop)
            except StopIteration:
                execution_cache.pop("overworld", None)
                yield
                continue
            yield
            continue
        if objective_id == "receive_pokedex" and current.map_id == MapRSE.LITTLEROOT_TOWN.value:
            # Emerald starts the Pokédex sequence from the lab map's ROM
            # on-frame script after the player enters. Select only the
            # observed Littleroot -> Birch's Lab warp here; do not ask the
            # global transition scorer whether Route 101 can return to lab.
            goal = _observed_local_destination_goal(
                current,
                navigator,
                MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value,
            )
            if goal is not None:
                _publish_navigation_intent(semantic_target, "LOCAL LAB WARP")
                loop = AgentControlLoop(lambda: navigation_observation(goal), goal=goal).run()
                execution_cache["overworld"] = (cache_key, loop)
                try:
                    next(loop)
                except StopIteration:
                    execution_cache.pop("overworld", None)
                    yield
                    continue
                yield
                continue
        if (
            semantic_target is not None
            and semantic_target.kind is SemanticTargetKind.INTERACTION
            and semantic_target.target_map == current.map_id
        ):
            # A current-map interaction target is meaningful only when its
            # affordance is currently observed. Do not fall back to a generic
            # map escape route or retain a no-op generator forever. Returning
            # hands control back to CampaignController, which can re-read the
            # ROM completion flags and either advance or mount a fresh
            # observation boundary when the object is merely still spawning.
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_NAVIGATION_BOUNDARY: "
                    f"frame={getattr(context, 'frame', None)!r} map={current.map_id!r} "
                    f"interaction={semantic_target.interaction_id!r} "
                    "reason='semantic_affordance_not_observed'"
                ),
                trace=True,
            )
            return
        goal = _observed_exit_goal(current, navigator, semantic_target, progress, navigation_policy)
        if goal is None:
            _publish_navigation_intent(semantic_target, "no viable local transition")
            yield
            continue
        _publish_navigation_intent(
            semantic_target,
            f"{getattr(goal.warp, 'kind', 'warp').upper()} → "
            f"{goal.destination[0] if goal.destination is not None else 'UNKNOWN'}",
        )
        progress = execution_cache.setdefault("navigation_progress", {})
        if goal.warp is not None and goal.destination is not None:
            progress["pending_transition"] = goal.warp
        tactical_goal = replace(navigation_policy, target=goal) if navigation_policy is not None else goal
        loop = AgentControlLoop(lambda: navigation_observation(tactical_goal), goal=tactical_goal).run()
        execution_cache["overworld"] = (cache_key, loop)
        try:
            next(loop)
        except StopIteration:
            execution_cache.pop("overworld", None)
            yield
            continue
        yield


def _observed_local_destination_goal(
    world: OverworldObservation,
    navigator: GoalAwareNavigator,
    destination_map: tuple[int, int],
) -> ReachWarp | None:
    """Choose an observed exit to one campaign-specific local destination."""
    exits = tuple(
        transition
        for transition in (getattr(world, "transitions", ()) or world.warps)
        if transition.destination is not None and transition.destination[0] == destination_map
    )
    candidates: list[tuple[tuple, object]] = []
    for transition in exits:
        goal = ReachWarp(
            destination_map=destination_map,
            destination=transition.destination,
            warp=transition,
        )
        try:
            plan = navigator.plan((world.map_id, world.player_coordinates), goal, algorithm="dijkstra")
        except NavigationError:
            continue
        if plan is None:
            continue
        metrics = plan.metrics
        candidates.append(
            (
                (
                    metrics.encounter_opportunities if metrics else float("inf"),
                    metrics.total_route_cost if metrics else float("inf"),
                    metrics.movement_actions if metrics else float("inf"),
                    transition.entry[1],
                ),
                transition,
            )
        )
    if not candidates:
        return None
    selected = min(candidates, key=lambda item: item[0])[1]
    return ReachWarp(destination_map=destination_map, destination=selected.destination, warp=selected)


def _observed_interaction_goal(
    world: OverworldObservation,
    semantic_target: SemanticTarget | None,
    completion_observed: bool | None = None,
) -> ActivateTrigger | ReachInteractionPosition | None:
    """Resolve a current-map semantic interaction to its observed affordance.

    Static activation geometry is valid before a runtime object has spawned;
    ``locations`` only reports the object's current runtime position and may
    therefore be empty for a legitimate pre-battle interaction.  Callers that
    own a ROM-backed completion fact can explicitly close the affordance when
    that fact is true, which prevents stale static geometry from reopening a
    completed objective.
    """
    if semantic_target is None or semantic_target.target_map != world.map_id:
        return None
    interaction_id = semantic_target.interaction_id
    if interaction_id is None:
        return None
    if completion_observed is True:
        diagnostic_print(
            lambda: (
                "CAMPAIGN_NAVIGATION_BOUNDARY: "
                f"frame={getattr(context, 'frame', None)!r} "
                f"interaction={interaction_id!r} reason='authoritative_completion_observed'"
            ),
            trace=True,
        )
        return None
    matching_triggers = []
    for trigger in world.triggers:
        identities = (trigger.trigger_id, trigger.affordance_id, trigger.script_symbol)
        matches = interaction_id in identities
        if interaction_id == "devon_goods_researcher":
            # Petalburg Woods exposes this scene as one of two coordinate
            # scripts (left/right) rather than as a stable object binding.
            # The alias is campaign-owned; the concrete trigger remains the
            # currently observed coordinate event.
            matches = matches or any(
                isinstance(identity, str)
                and identity
                in {
                    "PetalburgWoods_EventScript_DevonResearcherLeft",
                    "PetalburgWoods_EventScript_DevonResearcherRight",
                }
                for identity in identities
            )
        if interaction_id == "rustboro_goods_stolen":
            matches = matches or any(
                isinstance(identity, str)
                and identity
                in {
                    "RustboroCity_EventScript_StolenGoodsTrigger0",
                    "RustboroCity_EventScript_StolenGoodsTrigger1",
                    "RustboroCity_EventScript_StolenGoodsTrigger2",
                    "RustboroCity_EventScript_StolenGoodsTrigger3",
                    "RustboroCity_EventScript_StolenGoodsTrigger4",
                }
                for identity in identities
            )
        if interaction_id == "rustboro_goods_report":
            matches = matches or any(
                isinstance(identity, str)
                and identity
                in {
                    "RustboroCity_EventScript_HelpGetGoodsTrigger0",
                    "RustboroCity_EventScript_HelpGetGoodsTrigger1",
                    "RustboroCity_EventScript_HelpGetGoodsTrigger2",
                    "RustboroCity_EventScript_HelpGetGoodsTrigger3",
                }
                for identity in identities
            )
        if interaction_id == "wall_clock":
            # Keep the campaign target stable while accepting each gender/map
            # specific ROM script at the observation boundary.
            matches = matches or any(
                isinstance(identity, str) and identity.endswith("_EventScript_WallClock") for identity in identities
            )
        if interaction_id == "pokemart_clerk":
            # Standard marts use one stable clerk script per map.  Lilycove's
            # Department Store has two equivalent clerks on its Poké Ball
            # floor, so accept those ROM-owned symbols through the same
            # semantic purchase affordance.
            matches = matches or any(
                isinstance(identity, str)
                and (
                    identity.endswith("_Mart_EventScript_Clerk")
                    or (
                        "DepartmentStore_2F_EventScript_Clerk" in identity
                        and identity.endswith(("ClerkLeft", "ClerkRight"))
                    )
                )
                for identity in identities
            )
        if matches and trigger.condition_active is not False and trigger.activation_locations:
            matching_triggers.append(trigger)
    if not matching_triggers:
        return None

    # A runtime object often publishes both a generic object affordance and a
    # campaign-owned semantic binding for the same ROM script.  Preserve the
    # semantic identity when both are available; otherwise the tactical goal
    # can change from ``introductory_rival`` to an ephemeral object ID between
    # observations and lose its campaign handoff.
    trigger = next(
        (candidate for candidate in matching_triggers if str(getattr(candidate, "kind", "")).startswith("semantic_")),
        matching_triggers[0],
    )
    # Coordinate scripts fire on tile entry; object interactions need an
    # A-button edge.  Preserve that ROM distinction all the way to the
    # tactical goal so an automatic story scene is never started by repeated
    # interaction input.
    return (
        ActivateTrigger(trigger.trigger_id)
        if getattr(trigger, "requires_input", True)
        else ReachInteractionPosition(trigger.trigger_id)
    )


_PETALBURG_WALLY_GATE_SCRIPT_SUFFIXES = (
    "_EventScript_ShowGymToPlayer",
    "_EventScript_ShowGymToPlayer0",
    "_EventScript_ShowGymToPlayer1",
    "_EventScript_ShowGymToPlayer2",
    "_EventScript_ShowGymToPlayer3",
)


def _observed_petalburg_wally_gate_goal(
    world: OverworldObservation,
    semantic_target: SemanticTarget | None,
) -> ActivateTrigger | None:
    """Keep Petalburg's ROM-owned gym gate ahead of generic exits.

    Emerald dispatches the Petalburg gym introduction from four coordinate
    scripts, rather than from the Gym Boy object as a normal interaction. If
    the player is standing on one of those active trigger tiles, selecting a
    map connection (especially Route 102 to the east) is incorrect: the ROM
    scene owns the next step and will move the player into the gym.
    """
    if (
        semantic_target is None
        or semantic_target.target_map != MapRSE.PETALBURG_CITY_GYM.value
        or semantic_target.interaction_id != "PetalburgCity_Gym_EventScript_Norman"
        or world.map_id != MapRSE.PETALBURG_CITY.value
    ):
        return None
    player_location = (world.map_id, world.player_coordinates)
    for trigger in world.triggers:
        script_symbol = getattr(trigger, "script_symbol", None) or getattr(trigger, "affordance_id", None)
        if not isinstance(script_symbol, str) or not script_symbol.endswith(_PETALBURG_WALLY_GATE_SCRIPT_SUFFIXES):
            continue
        # A coordinate script is executable only when its ROM condition was
        # positively observed.  ``None`` means the event variable could not
        # be read this frame; treating that as active can steal ownership from
        # a valid map exit during a partial observation.
        if trigger.condition_active is not True or player_location not in trigger.activation_locations:
            continue
        if getattr(trigger, "currently_actionable", None) is False:
            continue
        diagnostic_print(
            lambda: (
                "CAMPAIGN_NAVIGATION_TRACE: petalburg_wally_gate_trigger_required "
                f"frame={getattr(context, 'frame', None)!r} map={world.map_id!r} "
                f"player={world.player_coordinates!r} trigger={trigger.trigger_id!r} "
                f"script={script_symbol!r}"
            ),
            trace=True,
        )
        return ActivateTrigger(trigger.trigger_id)
    return None


def _observed_blocking_boundary_gate_goal(
    world: OverworldObservation,
    semantic_target: SemanticTarget | None,
) -> ActivateTrigger | ReachInteractionPosition | None:
    """Resolve an actionable ROM gate that owns a blocked target boundary.

    A map connection can be locally blocked by a coordinate event whose
    activation tile is the player's current tile.  Asking the generic route
    scorer to solve that boundary first either produces an avoidable failed
    search or mounts a route that cannot cross the event.  Claim the frame
    only when the target boundary is directly relevant, its approach tile is
    positively blocked, and the ROM trigger is positively active at the
    player's location. Unknown trigger conditions remain unresolved.
    """
    if (
        world is None
        or not getattr(world, "controllable", False)
        or semantic_target is None
        or semantic_target.target_map is None
    ):
        return None
    current_location = (world.map_id, world.player_coordinates)
    blocked = set(getattr(world, "dynamic_blocked_coordinates", ()) or ())
    blocked.update(getattr(world, "static_blocked_coordinates", ()) or ())
    target_transitions = tuple(
        transition
        for transition in (getattr(world, "transitions", ()) or getattr(world, "warps", ()))
        if getattr(transition, "kind", None) == "map_connection"
        and getattr(transition, "destination", None) is not None
        and transition.destination[0] == semantic_target.target_map
        and transition_approach_position(transition) in {(world.map_id, coordinate) for coordinate in blocked}
    )
    if not target_transitions:
        return None
    candidates = tuple(
        trigger
        for trigger in getattr(world, "triggers", ()) or ()
        if getattr(trigger, "condition_active", None) is True
        and getattr(trigger, "currently_actionable", None) is not False
        and current_location in (getattr(trigger, "activation_locations", ()) or ())
    )
    if not candidates:
        return None
    trigger = next(
        (
            candidate
            for candidate in candidates
            if str(getattr(candidate, "kind", "")).startswith(("semantic_", "coordinate"))
        ),
        candidates[0],
    )
    diagnostic_print(
        lambda: (
            "CAMPAIGN_NAVIGATION_TRACE: blocking_boundary_gate_required "
            f"frame={getattr(context, 'frame', None)!r} "
            f"map={world.map_id!r} player={world.player_coordinates!r} "
            f"trigger={trigger.trigger_id!r} "
            f"boundary_destinations={tuple(item.destination for item in target_transitions)!r}"
        ),
        trace=True,
        prefix="CAMPAIGN_NAVIGATION_TRACE",
    )
    return (
        ActivateTrigger(trigger.trigger_id)
        if getattr(trigger, "requires_input", True)
        else ReachInteractionPosition(trigger.trigger_id)
    )


def _start_game_values() -> tuple[str, str]:
    """Read configured player name and gender values with safe defaults."""

    config = getattr(context, "config", None)
    start_game = getattr(config, "start_game", None)
    return (
        getattr(start_game, "player_name", "gibberish"),
        getattr(start_game, "player_gender", "random"),
    )


def _configured_name(target: EmeraldNamingTarget) -> str | None:
    """Select a policy only for its authoritative naming target."""
    config = getattr(context, "config", None)
    if target is EmeraldNamingTarget.PLAYER_NAME:
        return getattr(getattr(config, "start_game", None), "player_name", None)
    if target in (EmeraldNamingTarget.POKEMON_NICKNAME, EmeraldNamingTarget.CAUGHT_POKEMON_NICKNAME):
        return getattr(getattr(config, "naming", None), "pokemon_nickname", None)
    return None


def _resolve_player_campaign_initialization(rng: RandomSource | None = None) -> StartGameInitialization:
    """Resolve one session-stable player initialization choice."""

    name_config, gender_config = _start_game_values()
    if rng is None:
        # Use a session-stable RNG so that re-mounting the capability for
        # different objectives (e.g. set_wall_clock, meet_rival) produces
        # the same choice.
        session_id = getattr(getattr(context, "nuzlocke_runtime", None), "session_id", None)
        rng = random.Random(session_id)
    return resolve_start_game_initialization(name_config, gender_config, rng)


def _resolve_player_campaign_name(rng: RandomSource | None = None) -> str | None:
    """Resolve the configured player name using the observed protagonist gender."""

    configured, configured_gender = _start_game_values()
    if not isinstance(configured, str):
        return None
    try:
        # SaveBlock2 is populated by Birch before the naming UI opens, so its
        # gender is the authoritative result of configured/random selection.
        gender = get_player().gender
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        gender = configured_gender if configured_gender in ("male", "female") else None
    if gender is None:
        return None
    try:
        if rng is None:
            session_id = getattr(getattr(context, "nuzlocke_runtime", None), "session_id", None)
            rng = random.Random(session_id)
        return resolve_start_game_initialization(configured, gender, rng).name
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        return None


def _naming_input(name: str) -> None:
    """Use the existing keyboard helper for exactly one input transaction."""
    keyboard = type_in_naming_screen(name)
    try:
        next(keyboard)
    except StopIteration:
        pass


def _active_gender_task() -> str | None:
    """Return the active task from Emerald's gender/name setup sequence."""

    try:
        names = {task.symbol for task in (get_tasks() or [])}
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        return None
    for name in (
        "Task_NewGameBirchSpeech_ChooseGender",
        "Task_NewGameBirchSpeech_WaitToShowGenderMenu",
        "Task_NewGameBirchSpeech_SlideOutOldGenderSprite",
        "Task_NewGameBirchSpeech_SlideInNewGenderSprite",
        "Task_NewGameBirchSpeech_WhatsYourName",
        "Task_NewGameBirchSpeech_WaitForWhatsYourNameToPrint",
        "Task_NewGameBirchSpeech_WaitPressBeforeNameChoice",
        "Task_NewGameBirchSpeech_StartNamingScreen",
        *_POST_PLAYER_NAME_TASKS,
    ):
        if name in names:
            return name
    return None


def _main_menu_cursor() -> int | None:
    """Compatibility accessor for callers that still need the old scalar."""
    observation = observe_emerald_menu()
    return observation.cursor_index if observation is not None else None


def _emerald_gender_cursor() -> int | None:
    """The gender menu's row (``data[6]`` of the choose-gender task), or ``None`` when that task is not active."""

    task = get_task("Task_NewGameBirchSpeech_ChooseGender")
    return None if task is None else task.data_value(6)


def _gender_input(target_gender: str) -> Iterator[object]:
    """Choose the target gender from the Observed gender-selection task."""
    cursor = game_data.observers().gender_cursor()
    if cursor is None:
        yield
        return
    target = 1 if target_gender == "female" else 0
    if cursor == target:
        context.emulator.press_button("A")
    else:
        context.emulator.press_button("Down" if target > cursor else "Up")
    yield


def _advance_name_prompt() -> Iterator[object]:
    """Cross Emerald's observed post-gender handoff into naming."""
    if get_task(native_symbol("Task_NewGameBirchSpeech_WaitPressBeforeNameChoice")) is None:
        yield
        return
    context.emulator.press_button("A")
    yield


def _campaign_observation(field_message_lifecycle_active: bool = False) -> EmeraldCampaignObservation:
    """Assemble the compatibility observation from current ROM affordances."""

    from .campaign_controller import runtime_campaign_state

    state = runtime_campaign_state()
    _, configured_gender = _start_game_values()
    screens = game_data.observers()
    gender_task = screens.gender_task()
    try:
        # Keep one authority for field-message lifecycle classification.  The
        # old opening adapter used to duplicate this predicate here, which
        # allowed a stale native callback or printer snapshot to disagree
        # with the interaction observer used by execution.
        dialogue_state = EmeraldOpeningCapability._dialogue_state_snapshot()
        dialogue_waiting, field_message_lifecycle_active = observe_dialogue(
            field_message_lifecycle_active,
            state=dialogue_state,
            advanceable_predicate=is_emerald_field_dialogue_advanceable,
        )
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        dialogue_waiting = False
    try:
        menu_observation = screens.menu()
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        menu_observation = None
    try:
        naming_observation = screens.naming()
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        naming_observation = None
    try:
        confirmation_observation = screens.confirmation()
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        confirmation_observation = None
    try:
        rom_owned_movement = player_avatar_is_rom_owned_movement()
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        rom_owned_movement = False
    observed_text_speed_fast = (
        menu_observation is not None
        and menu_observation.menu_kind is EmeraldMenuKind.OPTIONS_MENU
        and menu_observation.raw_option_values is not None
        and len(menu_observation.raw_option_values) > 0
        and menu_observation.raw_option_values[0] == 2
    )
    return EmeraldCampaignObservation(
        _compatibility_opening_state(configured_gender),
        observed_text_speed_fast or state.campaign_facts.text_speed_fast.value is True,
        state.campaign_facts.new_game_setup_complete.value is True,
        dialogue_waiting,
        gender_task,
        menu_observation.cursor_index if menu_observation is not None else None,
        field_message_lifecycle_active,
        menu_observation,
        naming_observation,
        confirmation_observation,
        rom_owned_movement,
    )


def _opening_gender() -> object | None:
    """Resolve gender policy from ROM state/configuration, never opening phase."""
    try:
        return get_player().gender
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        return _start_game_values()[1]


def _emerald_observation(
    field_message_lifecycle_active: bool = False,
    objective_id: str | None = None,
) -> EmeraldObservation:
    """Build the new frame-local observation used by semantic execution.

    ``_campaign_observation`` remains as a legacy diagnostic/classification
    adapter for existing callers.  Its opening state is intentionally not
    copied into this structure and cannot influence the new dispatcher.
    """
    legacy = _campaign_observation(field_message_lifecycle_active)
    live_context = _uses_shared_runtime_context()
    trace = getattr(context, "stutter_trace", None)
    if live_context:
        try:
            starter_selection = observe_emerald_starter_selection()
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
            starter_selection = None
    else:
        # Sibling observers retain the canonical context object even when a
        # caller replaces this module's action context with a test double.
        starter_selection = None
    # These observations own the frame; constructing a navigation world would
    # be both unnecessary work and an architectural leak of lower-priority
    # navigation into UI/script ownership.
    if not live_context or legacy.dialogue_waiting or legacy.rom_owned_movement:
        overworld = None
    else:
        try:
            raw_overworld = shared_overworld_observation_for_current_frame()
            if raw_overworld is None:
                raw_overworld = perceive_overworld()
            elif trace is not None:
                trace.mark("campaign_overworld_observation_cache_hit", True)
            if isinstance(raw_overworld, OverworldObservationResult) and trace is not None:
                trace.mark("campaign_overworld_observation_status", raw_overworld.status.value)
                trace.mark("campaign_overworld_observation_reason", raw_overworld.reason)
            overworld = _normalize_overworld_observation(raw_overworld)
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError) as error:
            if trace is not None:
                trace.mark("campaign_overworld_observation_error_type", type(error).__name__)
                trace.mark("campaign_overworld_observation_error", repr(error))
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_OVERWORLD_OBSERVATION_EXCEPTION: "
                    f"frame={getattr(context, 'frame', None)!r} "
                    f"objective={objective_id!r} "
                    f"exception_type={type(error).__name__!r} exception={error!r}"
                ),
                trace=True,
            )
            overworld = None
    if live_context:
        try:
            game_state = get_game_state()
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
            game_state = None
    else:
        game_state = {
            OpeningSequenceState.TITLE: GameState.TITLE_SCREEN,
            OpeningSequenceState.MAIN_MENU: GameState.MAIN_MENU,
            OpeningSequenceState.OPTIONS_MENU: GameState.OPTIONS_MENU,
            OpeningSequenceState.PLAYER_NAMING: GameState.NAMING_SCREEN,
            OpeningSequenceState.STARTER_SELECTION: GameState.CHOOSE_STARTER,
        }.get(legacy.state)
    if legacy.naming_observation is not None:
        naming = legacy.naming_observation
        diagnostic_print(
            lambda: (
                "EMERALD_NAMING_OBSERVATION: "
                f"frame={getattr(context, 'frame', None)!r} game_state={game_state!r} "
                f"target={naming.target.name!r} template={naming.template_number!r} "
                f"pointer={naming.screen_pointer!r} keyboard_ready={naming.keyboard_ready!r} "
                f"species={naming.species_name!r} species_id={naming.species_id!r} "
                f"gender={naming.pokemon_gender!r} personality={naming.personality_value!r}"
            ),
            trace=True,
        )
    # Menu/naming observations remain authoritative if the cheap game-state
    # read is temporarily unavailable during a transition.
    if game_state not in {
        GameState.TITLE_SCREEN,
        GameState.MAIN_MENU,
        GameState.OPTIONS_MENU,
        GameState.NAMING_SCREEN,
    }:
        if legacy.menu_observation is not None:
            game_state = (
                GameState.OPTIONS_MENU
                if legacy.menu_observation.menu_kind is EmeraldMenuKind.OPTIONS_MENU
                else GameState.MAIN_MENU
            )
        elif legacy.naming_observation is not None and legacy.naming_observation.screen_pointer is not None:
            game_state = GameState.NAMING_SCREEN
    if not live_context:
        script_stack = ()
        native_task_state = (None, None, None)
        startup_tasks = ()
    else:
        try:
            startup_tasks = tuple(task.symbol for task in (get_tasks() or ()))
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
            startup_tasks = ()
        try:
            script = get_global_script_context()
            script_stack = (
                tuple(symbol for symbol in (getattr(script, "stack", ()) or ()) if isinstance(symbol, str))
                if script is not None
                else ()
            )
            native_task_state = (
                (
                    getattr(script, "native_function_name", None),
                    getattr(script, "script_function_name", None),
                    getattr(script, "is_active", None),
                )
                if script is not None
                else (None, None, None)
            )
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
            script_stack = ()
            native_task_state = (None, None, None)
    if overworld is not None:
        map_id = overworld.map_id
        coordinates = overworld.player_coordinates
        controllable = overworld.controllable
    else:
        map_id = None
        coordinates = None
        if live_context:
            try:
                controllable = player_avatar_is_controllable()
            except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
                controllable = False
        else:
            controllable = False
    observed_text_speed_fast = _observed_text_speed_fast() if live_context else None
    observed_battle_style_set = _observed_battle_style_set() if live_context else None
    runtime = getattr(context, "nuzlocke_runtime", None)
    try:
        from .rule_config import CampaignRuleId

        set_battle_style_required = bool(
            runtime is not None and runtime.rule_config.is_enabled(CampaignRuleId.SET_BATTLE_STYLE)
        )
    except (AttributeError, TypeError, ValueError):
        set_battle_style_required = False
    # Wally's tutorial is not complete when the city state first reaches 3:
    # the ROM still has a return-to-gym script and dialogue to run.  Read both
    # save-backed variables so the mounted capability can release only at the
    # same conservative boundary used by derive_campaign_facts().
    if live_context and objective_id == "complete_petalburg_wally":
        petalburg_city_state = _safe_event_var("PETALBURG_CITY_STATE")
        petalburg_gym_state = _safe_event_var("PETALBURG_GYM_STATE")
        petalburg_wally_complete = (
            None
            if petalburg_city_state is None or petalburg_gym_state is None
            else petalburg_city_state >= 3 and petalburg_gym_state >= 2
        )
    else:
        petalburg_city_state = None
        petalburg_gym_state = None
        petalburg_wally_complete = None
    if objective_id == "complete_petalburg_wally":
        wally_state_signature = (
            petalburg_city_state,
            petalburg_gym_state,
            petalburg_wally_complete,
        )
        previous_wally_state_signature = getattr(context, "_campaign_wally_state_signature", None)
        if previous_wally_state_signature != wally_state_signature:
            setattr(context, "_campaign_wally_state_signature", wally_state_signature)
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_WALLY_STATE: "
                    f"frame={getattr(context, 'frame', None)!r} "
                    f"city_state={petalburg_city_state!r} "
                    f"gym_state={petalburg_gym_state!r} "
                    f"complete={petalburg_wally_complete!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_WALLY_STATE",
            )
    facts = (
        ("text_speed_fast", legacy.text_speed_fast if observed_text_speed_fast is None else observed_text_speed_fast),
        ("battle_style_set", observed_battle_style_set),
        ("set_battle_style_required", set_battle_style_required),
        ("new_game_setup_complete", legacy.new_game_setup_complete),
        # Emerald's SET_WALL_CLOCK event flag is the ROM-owned completion
        # fact.  Keep the semantic name identical to CampaignFacts so the
        # dispatcher cannot accidentally ignore the live observation.
        ("wall_clock_set", _safe_event_flag("SET_WALL_CLOCK")),
    )
    if objective_id == "complete_intro_rival":
        defeated_rival = _safe_event_flag("DEFEATED_RIVAL_ROUTE103")
        birch_lab_state = _safe_event_var("BIRCH_LAB_STATE")
        rival_complete = intro_rival_battle_completion_value(
            defeated_rival,
            birch_lab_state,
        )
        facts += (("intro_rival_battle_complete", rival_complete),)
    if live_context and objective_id == "receive_pokedex":
        pokedex_received = _safe_event_flag("RECEIVED_POKEDEX_FROM_BIRCH")
        system_pokedex_received = _safe_event_flag("SYS_POKEDEX_GET")
        birch_lab_state = _safe_event_var("BIRCH_LAB_STATE")
        pokedex_received = (
            True
            if pokedex_received is True or system_pokedex_received is True
            else False if pokedex_received is False and system_pokedex_received is False else None
        )
        pokeballs_ready = None if birch_lab_state is None else birch_lab_state >= 5
        facts += (
            ("pokedex_received", pokedex_received),
            ("pokeballs_received", pokeballs_ready),
            ("pokeballs_ready", pokeballs_ready),
        )
    if objective_id == "complete_petalburg_wally":
        facts += (
            ("petalburg_city_state", petalburg_city_state),
            ("petalburg_gym_state", petalburg_gym_state),
            ("petalburg_wally_scene_complete", petalburg_wally_complete),
        )
    clock_interaction = None
    if live_context:
        try:
            task_name = _active_clock_task()
            task = get_task(_native_clock_task(task_name)) if task_name is not None else None
            if task is not None:
                clock_interaction = (
                    task_name,
                    task.data_value(0),
                    task.data_value(2),
                    task.data_value(3),
                    task.data_value(1),
                )
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
            pass
    clock_target = None
    if objective_id == "set_wall_clock" and map_id is not None:
        try:
            clock_target = _wall_clock_interaction(map_id, _opening_gender())
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError, KeyError):
            clock_target = None
    semantic_target = _semantic_target_for_objective(objective_id)
    diagnostic_print(
        lambda: (
            "CAMPAIGN_CAPABILITY_HANDOFF: "
            f"capability_id={id(legacy)!r} objective_id={objective_id!r} "
            f"semantic_target={semantic_target!r}"
        ),
        trace=True,
    )
    _publish_campaign_status(objective_id, semantic_target, legacy, overworld)
    if trace is not None and callable(getattr(trace, "mark", None)):
        # These are targeted replay fields, not per-frame console output.
        # They make scripted-interaction stalls diagnosable without turning
        # the normal observation path into a verbose logger.
        trace.mark("campaign_objective_id", objective_id)
        trace.mark("semantic_target", repr(semantic_target))
        trace.mark("dialogue_actionable", legacy.dialogue_waiting)
        trace.mark("dialogue_lifecycle_active", legacy.dialogue_lifecycle_active)
        trace.mark("rom_owned_movement", legacy.rom_owned_movement)
        trace.mark("controllable", controllable)
        trace.mark("native_task_state", repr(native_task_state))
        trace.mark("script_stack", script_stack)
        trace.mark("startup_tasks", startup_tasks)
        trace.mark("confirmation", repr(legacy.confirmation_observation))
        try:
            defeated_rival = _safe_event_flag("DEFEATED_RIVAL_ROUTE103")
            hidden_rival = _safe_event_flag("HIDE_ROUTE_103_RIVAL")
            birch_lab_state = _safe_event_var("BIRCH_LAB_STATE")
            trace.mark("defeated_rival_route103", defeated_rival)
            trace.mark("hide_route_103_rival", hidden_rival)
            trace.mark("birch_lab_state", birch_lab_state)
            trace.mark(
                "intro_rival_battle_complete",
                intro_rival_battle_completion_value(defeated_rival, birch_lab_state),
            )
            trace.mark("littleroot_intro_state", get_event_var("LITTLEROOT_INTRO_STATE"))
            trace.mark("littleroot_rival_state", get_event_var("LITTLEROOT_RIVAL_STATE"))
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError, KeyError):
            pass
        trace.mark("petalburg_city_state", petalburg_city_state)
        trace.mark("petalburg_gym_state", petalburg_gym_state)
        trace.mark("petalburg_wally_scene_complete", petalburg_wally_complete)
        if overworld is not None:
            trace.mark("observed_objects", repr(overworld.objects))
            trace.mark("observed_triggers", repr(overworld.triggers))
    return EmeraldObservation(
        game_state=game_state,
        ui_mode=game_state.name if game_state is not None else "UNKNOWN",
        title_actionable=game_state is GameState.TITLE_SCREEN,
        startup_tasks=startup_tasks,
        native_task_state=native_task_state,
        script_stack=script_stack,
        map_id=map_id,
        coordinates=coordinates,
        controllable=controllable,
        dialogue_actionable=legacy.dialogue_waiting,
        dialogue_lifecycle_active=legacy.dialogue_lifecycle_active,
        menu=legacy.menu_observation,
        naming=legacy.naming_observation,
        confirmation=legacy.confirmation_observation,
        starter_selection=starter_selection,
        gender_task=legacy.gender_task,
        rom_owned_movement=legacy.rom_owned_movement,
        clock_interaction=clock_interaction,
        clock_target=clock_target,
        campaign_facts=facts,
        overworld=overworld,
        objective_id=objective_id,
        semantic_target=semantic_target,
    )


def _semantic_target_for_objective(objective_id: str | None) -> SemanticTarget | None:
    """Translate the current campaign objective into a ROM affordance."""
    diagnostic_print(
        lambda: ("CAMPAIGN_SEMANTIC_TARGET_CALL: " f"capability_id={id(objective_id)!r} objective_id={objective_id!r}"),
        trace=True,
    )
    registered = emerald_capability_definition(objective_id) if objective_id is not None else None
    if registered is not None and registered.semantic_target is not None:
        result = registered.semantic_target
        diagnostic_print(
            lambda: f"CAMPAIGN_SEMANTIC_TARGET_RESULT: objective_id={objective_id!r} target={result!r}", trace=True
        )
        return result
    if objective_id == "rescue_birch":
        result = SemanticTarget.interaction(MapRSE.ROUTE101.value, interaction_id=_BIRCH_BAG_INTERACTION_ID)
        diagnostic_print(
            lambda: f"CAMPAIGN_SEMANTIC_TARGET_RESULT: objective_id={objective_id!r} target={result!r}", trace=True
        )
        return result
    if objective_id == "receive_pokedex":
        # Returning to Birch's lab activates Emerald's ROM-owned Pokédex
        # sequence.  The campaign supplies only the destination map and keeps
        # completion authoritative through the existing Pokédex flags.
        result = SemanticTarget.map(MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value)
        diagnostic_print(
            lambda: f"CAMPAIGN_SEMANTIC_TARGET_RESULT: objective_id={objective_id!r} target={result!r}", trace=True
        )
        return result
    if objective_id == "complete_intro_rival":
        # This is a Route 103 overworld trigger. The earlier ``meet_rival``
        # objective intentionally targets the rival's house, but it must not
        # be reused for the subsequent introductory battle.
        result = SemanticTarget.interaction(
            MapRSE.ROUTE103.value,
            interaction_id="Route103_EventScript_Rival",
        )
        diagnostic_print(
            lambda: f"CAMPAIGN_SEMANTIC_TARGET_RESULT: objective_id={objective_id!r} target={result!r}", trace=True
        )
        return result
    if objective_id not in {"set_wall_clock", "meet_rival"}:
        return None

    try:
        gender = _opening_gender()
        target_map = (
            _player_house_map(2, gender) if objective_id == "set_wall_clock" else _rival_house_map(2, gender)
        ).value
        interaction_id = "wall_clock" if objective_id == "set_wall_clock" else None
        try:
            if objective_id == "meet_rival":
                # Meeting the rival is the ROM's rival Poké Ball interaction,
                # not an instruction to visit an arbitrary upstairs map.
                # Resolve the script from the current house metadata so the
                # target remains gender/layout-aware and stateless.
                intro_state = get_event_var("LITTLEROOT_INTRO_STATE")
                rules = game_data.story_rules()
                if intro_state == 6 and rules.post_clock_script_suffix is not None:
                    # The post-clock 1F arrival has an active coordinate
                    # script before the rival-room interaction becomes the
                    # next affordance. Resolve it from ROM map metadata.
                    arrival_map = _player_house_map(1, gender).value
                    arrival_metadata = get_map_metadata(arrival_map)
                    arrival_script = next(
                        (
                            event.script_symbol
                            for event in arrival_metadata.coord_events
                            if event.script_symbol is not None
                            and event.script_symbol.endswith(rules.post_clock_script_suffix)
                        ),
                        None,
                    )
                    if arrival_script is not None:
                        result = SemanticTarget.interaction(arrival_map, interaction_id=arrival_script)
                        diagnostic_print(
                            lambda: f"CAMPAIGN_SEMANTIC_TARGET_RESULT: objective_id={objective_id!r} target={result!r}",
                            trace=True,
                        )
                        return result
                interaction_id = next(
                    (
                        obj.script_symbol
                        for obj in get_map_metadata(target_map).objects
                        if obj.script_symbol is not None
                        and obj.script_symbol.endswith(rules.rival_meeting_script_suffix)
                    ),
                    None,
                )
        except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
            pass
        if interaction_id is None:
            return None
        result = SemanticTarget.interaction(target_map, interaction_id=interaction_id)
        diagnostic_print(
            lambda: f"CAMPAIGN_SEMANTIC_TARGET_RESULT: objective_id={objective_id!r} target={result!r}", trace=True
        )
        return result
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        return None


def _publish_campaign_status(
    objective_id: str | None,
    target: SemanticTarget | None,
    observation: EmeraldCampaignObservation,
    overworld,
) -> None:
    """Publish the policy's current semantic state without affecting policy."""
    descriptions = {
        "set_text_speed": "Set Text Speed",
        "complete_new_game_setup": "Complete New Game Setup",
        "set_wall_clock": "Set Wall Clock",
        "meet_rival": "Meet Rival",
        "rescue_birch": "Rescue Professor Birch",
        "obtain_starter": "Obtain Starter Pokémon",
        "complete_intro_rival": "Complete Introductory Rival Battle",
        "receive_pokedex": "Receive Pokédex and initial Poké Balls",
        "complete_petalburg_wally": "Complete Wally's Tutorial",
        "complete_petalburg_woods": "Complete Petalburg Woods Scene",
        "complete_rustboro_goods_stolen": "Complete Rustboro Goods Theft Scene",
        "report_devon_goods": "Report the Stolen Devon Goods",
        "recover_devon_goods": "Recover the Devon Goods",
        "return_devon_goods": "Return the Devon Goods",
        "meet_mr_stone": "Meet Mr. Stone",
    }
    label = descriptions.get(objective_id, objective_id) if objective_id is not None else None
    if label is None:
        status = CampaignStatus(None, None, "No semantic objective")
    elif objective_id == "obtain_starter":
        status = CampaignStatus(label, None, "Observe ROM starter-selection UI")
    elif target is None:
        status = CampaignStatus(label, None, "Targetless fallback")
    elif observation.dialogue_waiting or observation.rom_owned_movement:
        status = CampaignStatus(label, target, "Waiting / target temporarily unavailable")
    elif target.kind.name == "INTERACTION" and overworld is not None and target.target_map == overworld.map_id:
        status = CampaignStatus(label, target, "Interact")
    else:
        status = CampaignStatus(label, target, "Navigate")
    context.campaign_status = status


def _publish_navigation_intent(target: SemanticTarget | None, intent: str) -> None:
    """Update the GUI only when the selected semantic navigation changes."""
    status = getattr(context, "campaign_status", None)
    if status is None or target is None:
        return
    context.campaign_status = CampaignStatus(status.objective, target, intent)


def _safe_event_flag(name: str) -> bool | None:
    """Read a ROM event flag without turning a transient read error into false."""

    try:
        return bool(get_event_flag(name))
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        return None


def _safe_event_var(name: str) -> int | None:
    """Read a ROM event variable without turning a transient error into zero."""

    try:
        return get_event_var(name)
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        return None


def _observed_text_speed_fast() -> bool | None:
    """Read the ROM-owned text-speed value without consulting opening phase."""
    try:
        for task_name in (
            "Task_OptionMenuProcessInput",
            "Task_OptionMenuFadeIn",
            "Task_OptionMenuSave",
            "Task_OptionMenuFadeOut",
        ):
            task = get_task(task_name)
            if task is not None:
                return task.data_value(1) == 2
        return (unpack_uint16(get_save_block(2, offset=0x14, size=2)) & 0x07) == 2
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError, KeyError):
        return None


def _observed_battle_style_set() -> bool | None:
    """Read Emerald's live Set/Shift option from the current menu/save."""
    try:
        for task_name in (
            "Task_OptionMenuProcessInput",
            "Task_OptionMenuFadeIn",
            "Task_OptionMenuSave",
            "Task_OptionMenuFadeOut",
        ):
            task = get_task(task_name)
            if task is not None:
                return task.data_value(3) == 1
        return bool(
            unpack_uint16(get_save_block(2, offset=0x14, size=2)) & 0x0200
        )  # optionsBattleStyle: bit 9 (0x10 is inside the window frame field)
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError, KeyError):
        return None


def _main_menu_target_index(menu: EmeraldMenuObservation, target: EmeraldMainMenuItem) -> int | None:
    """Return the target's index for the observed save-dependent menu."""
    if menu.raw_menu_type is None:
        return None
    if target is EmeraldMainMenuItem.OPTIONS:
        return menu.raw_menu_type + 1
    if target is EmeraldMainMenuItem.NEW_GAME:
        return 0 if menu.raw_menu_type == 0 else 1
    return None


def _menu_button(
    observation: EmeraldCampaignObservation | EmeraldObservation, action: EmeraldCampaignAction
) -> str | None:
    """Choose one input from the current normalized menu observation."""
    menu = getattr(observation, "menu", None) or getattr(observation, "menu_observation", None)
    if menu is None or not menu.input_ready or menu.cursor_index is None:
        return None
    if menu.menu_kind is EmeraldMenuKind.MAIN_MENU:
        if not isinstance(menu.selected_item, EmeraldMainMenuItem):
            return None
        text_speed_fast = getattr(observation, "text_speed_fast", None)
        if text_speed_fast is None:
            text_speed_fast = dict(getattr(observation, "campaign_facts", ())).get("text_speed_fast", False)
        target = EmeraldMainMenuItem.OPTIONS if not text_speed_fast else EmeraldMainMenuItem.NEW_GAME
        target_index = _main_menu_target_index(menu, target)
        if target_index is None or menu.cursor_index == target_index:
            return "A" if menu.cursor_index == target_index else None
        return "Down" if menu.cursor_index < target_index else "Up"
    if menu.menu_kind is EmeraldMenuKind.OPTIONS_MENU:
        if not isinstance(menu.selected_item, EmeraldOptionsItem):
            return None
        target_index = tuple(EmeraldOptionsItem).index(EmeraldOptionsItem.TEXT_SPEED)
        if action is EmeraldCampaignAction.ADVANCE_TEXT_SPEED:
            if menu.cursor_index != target_index:
                return "Down" if menu.cursor_index < target_index else "Up"
            return "Right"
        if action is EmeraldCampaignAction.ADVANCE_BATTLE_STYLE:
            target_index = tuple(EmeraldOptionsItem).index(EmeraldOptionsItem.BATTLE_STYLE)
            if menu.cursor_index != target_index:
                return "Down" if menu.cursor_index < target_index else "Up"
            if menu.raw_option_values is None or len(menu.raw_option_values) <= 2:
                return None
            return "Right" if menu.raw_option_values[2] != 1 else None
        if action is EmeraldCampaignAction.EXIT_OPTIONS:
            return "B"
    return None


def _press_confirmation_button(button: str) -> None:
    """Emit a new input edge for a ROM-owned Yes/No handler.

    A confirmation task can be installed immediately after a dialogue A.
    ``press_button`` intentionally suppresses a repeated held input, whereas
    the new task needs its own JOY_NEW edge.  Keep this scoped to confirmed
    Yes/No observations; ordinary dialogue retains its normal lifecycle.
    """
    press_fresh = getattr(context.emulator, "press_button_fresh", None)
    if callable(press_fresh):
        press_fresh(button)
    else:
        context.emulator.press_button(button)


_DEFAULT_POKEBALL_RESTOCK_POLICY = PokeballRestockPolicy()
_DEFAULT_RECOVERY_SUPPLY_POLICY = RecoverySupplyPolicy()
_POKEMART_LOGICAL_TASK_NAMES = (
    "Task_ShopMenu",
    "Task_GoToBuyOrSellMenu",
    "Task_BuyMenu",
    "Task_BuyHowManyDialogueHandleInput",
    "Task_ReturnToItemListAfterItemPurchase",
    "Task_ExitBuyMenu",
    "Task_ReturnToShopMenu",
    "Task_ReturnToMartMenu",
)


def _pokeball_restock_policy() -> PokeballRestockPolicy:
    """Read the immutable run policy, with a safe compatibility fallback."""

    runtime = getattr(context, "nuzlocke_runtime", None)
    configured = getattr(getattr(runtime, "rule_config", None), "pokeball_policy", None)
    if isinstance(configured, PokeballRestockPolicy):
        return configured

    # Direct capability users and older embedders may not construct a
    # NuzlockeRuntime.  Honor the loaded config in that case, while retaining
    # the policy defaults for lightweight tests and integrations.
    settings = getattr(getattr(context, "config", None), "nuzlocke_rules", None)
    try:
        return PokeballRestockPolicy(
            getattr(settings, "pokeball_lower_threshold", _DEFAULT_POKEBALL_RESTOCK_POLICY.lower_threshold),
            getattr(settings, "pokeball_upper_target", _DEFAULT_POKEBALL_RESTOCK_POLICY.upper_target),
        )
    except (TypeError, ValueError):
        return _DEFAULT_POKEBALL_RESTOCK_POLICY


def _recovery_supply_policy() -> RecoverySupplyPolicy:
    """Read the immutable run medicine policy with a compatibility fallback."""

    runtime = getattr(context, "nuzlocke_runtime", None)
    configured = getattr(getattr(runtime, "rule_config", None), "recovery_supply_policy", None)
    return configured if isinstance(configured, RecoverySupplyPolicy) else _DEFAULT_RECOVERY_SUPPLY_POLICY


def _nearest_pokeball_source(current_map) -> PokeballSourceRSE | None:
    """Select the cheapest static source from the current map."""

    current_map = getattr(
        current_map, "value", current_map
    )  # a MapRSE or MapFRLG member, or already a (group, number) pair
    # The active game's shops, not Emerald's: Hoenn's Fallarbor Mart is map (5, 0), which is Kanto's Viridian City house (a live FireRed run walked into that house
    # for 300 seconds looking for a clerk).
    sources = game_data.pokeball_sources()
    local = tuple(source for source in sources if source.interior_map.value == current_map)
    if local:
        return local[0]
    try:
        from modules.world_navigation import get_world_map_graph

        graph = get_world_map_graph()
        costs = dict(graph.map_costs(current_map))
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        costs = {}
    ranked = sorted(
        enumerate(sources),
        key=lambda item: (costs.get(item[1].interior_map.value, float("inf")), item[0]),
    )
    return ranked[0][1] if ranked else None


def _pokeball_source_target(source: PokeballSourceRSE) -> SemanticTarget:
    """Build the executable interaction target for one catalog source."""

    return SemanticTarget.interaction(source.interior_map.value, source.interaction_id)


def _shop_main_menu_is_active() -> bool:
    """Return whether Emerald is waiting on the Mart Buy/Sell/Leave menu."""

    try:
        return task_is_active(native_symbol("Task_ShopMenu"))
    except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
        return False


def _shop_transition_script_is_active() -> bool:
    """Return whether Emerald is between Mart tasks while its shop script owns control."""

    try:
        script_context = get_global_script_context()
        if script_context is None or not getattr(script_context, "is_active", False):
            return False
        names = (
            getattr(script_context, "script_function_name", None),
            *getattr(script_context, "stack", ()),
        )
        # The clerk's field-message script must remain available to the shared
        # dialogue executor. ExpandedItems is the ROM script that owns the
        # short no-task windows around Task_ShopMenu and the buy-menu tasks.
        return any(isinstance(name, str) and name.endswith("_Mart_ExpandedItems") for name in names)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return False


def _shop_task_is_active() -> bool:
    """Return whether any Emerald Poké Mart task owns the current frame."""

    try:
        return _shop_transition_script_is_active() or any(
            task_is_active(task_name) for task_name in native_symbols(_POKEMART_LOGICAL_TASK_NAMES)
        )
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return False


def _leave_shop_menu() -> Iterator[object]:
    """Close the Mart menu after purchases and wait for overworld control."""

    press_fresh = getattr(context.emulator, "press_button_fresh", None)
    for _ in range(120):
        if not _shop_main_menu_is_active():
            return
        if callable(press_fresh):
            press_fresh("B")
        else:
            context.emulator.press_button("B")
        yield
    raise RuntimeError("Poké Ball restock could not close the Mart menu")


def _finish_scripted_interruption(*, accept_shop_menu_boundary: bool = True) -> Iterator[object]:
    """Consume a scripted field interaction before resuming navigation."""

    executor = AgentActionExecutor()
    dialogue_input_in_flight: tuple[object, ...] | None = None
    stable_overworld_observations = 0
    dialogue_input_issued = False

    def interaction_signature(observation) -> tuple[object, ...]:
        interaction = observation.interaction
        return (
            getattr(interaction, "script_active", False),
            getattr(interaction, "script_function", None),
            getattr(interaction, "native_function", None),
            getattr(interaction, "interaction_phase", None),
            getattr(interaction, "dialogue_waiting", False),
        )

    def is_stable_overworld(observation) -> bool:
        interaction = observation.interaction
        return (
            observation.interaction_type is InteractionType.OVERWORLD
            and getattr(interaction, "controllable", False)
            and not getattr(interaction, "script_active", False)
            and not getattr(interaction, "dialogue_waiting", False)
            and getattr(interaction, "interaction_phase", None) in (None, InteractionPhase.NONE)
        )

    for _ in range(120):
        # The clerk can hand control directly to ``Task_ShopMenu`` while the
        # navigation capability is still finishing its interruption handler.
        # An open Mart menu is the successful boundary for the restock
        # capability; waiting for an overworld observation here only creates a
        # false timeout before the purchase loop gets control.
        if accept_shop_menu_boundary and _shop_main_menu_is_active():
            return
        observation = observe_agent()
        input_signature = interaction_signature(observation)
        if dialogue_input_in_flight is not None:
            # ``press_button_fresh`` may need a neutral emulator frame before
            # it can deliver the pulse. Repeatedly selecting A while the ROM
            # still reports the same message schedules a second pulse, which
            # can be consumed as a fresh clerk interaction after the script
            # returns control to the player.
            if input_signature == dialogue_input_in_flight:
                yield
                continue
            dialogue_input_in_flight = None
            stable_overworld_observations = 0

        if is_stable_overworld(observation):
            if not dialogue_input_issued:
                return
            stable_overworld_observations += 1
            if stable_overworld_observations >= 2:
                return
            # Keep the capability mounted for one additional clean frame so a
            # queued input cannot become a new clerk interaction immediately
            # after the final farewell is dismissed.
            yield
            continue
        stable_overworld_observations = 0
        decision = select_action(observation)
        executor.execute(decision.action, observation)
        action_type = getattr(decision.action, "action_type", None)
        is_advance_dialogue = (
            action_type is AgentActionType.ADVANCE_DIALOGUE
            or getattr(action_type, "name", action_type) == "ADVANCE_DIALOGUE"
        )
        if is_advance_dialogue:
            dialogue_input_in_flight = input_signature
            dialogue_input_issued = True
        yield
    # ROM-owned scenes can legitimately outlive this local input budget. This
    # is common for the automatic Running Shoes sequence that starts while a
    # restock route is leaving Littleroot. Keep the mounted capability as the
    # owner and let its next observation resume the interaction. Raising here
    # makes CampaignController tear down and remount the same objective,
    # which repeats the dialogue rescue and creates avoidable stutter.
    diagnostic_print(
        lambda: (
            "CAMPAIGN_SCRIPTED_INTERRUPTION_DEFERRED: "
            "ROM-owned interaction did not settle within the local input budget; "
            "retaining capability ownership"
        ),
        trace=True,
        prefix="CAMPAIGN_SCRIPTED_INTERRUPTION_DEFERRED",
    )
    return


def _finish_shop_exit_dialogue() -> Iterator[object]:
    """Consume the clerk's post-menu farewell before releasing the capability."""

    yield from _finish_scripted_interruption(accept_shop_menu_boundary=False)


def _poison_exposed_ahead_now() -> bool:
    """Whether the road ahead holds wild species that can poison; unobservable state answers ``False``."""

    try:
        from .campaign_controller import runtime_campaign_state
        from .campaign_objectives import poison_exposed_ahead

        return poison_exposed_ahead(runtime_campaign_state())
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError):
        return False


def _baseline_shopping_plan(
    *,
    include_pokeballs: bool = True,
    buyable_items=None,
) -> tuple[list[tuple[object, int]], bool, bool]:
    """Build one Mart transaction for the configured item baseline.

    The recovery policy owns its cash floor, and every purchase keeps it: the
    Poké Ball portion spends only the money left after the medicine purchase and
    above the floor. A Poké Ball-only purchase used to spend the full wallet
    (run 143050 turned $644 into $44 on 3 balls and then could not afford a
    single Potion, so the next restock went hunting for trainer money).
    """

    from modules.items import get_item_bag, get_item_by_name
    from modules.player import get_player

    antidote = get_item_by_name("Antidote")
    potion = get_item_by_name("Potion")
    bag = get_item_bag()
    antidote_count = bag.quantity_of(antidote)
    potion_count = bag.quantity_of(potion)
    recovery_policy = _recovery_supply_policy()
    recovery_required = recovery_policy.needs_restock(
        antidote_count, potion_count, poison_exposed=_poison_exposed_ahead_now()
    )

    ball = None
    pokeball_required = False
    pokeball_policy = _pokeball_restock_policy()
    if include_pokeballs:
        ball = get_item_by_name("Poké Ball")
        pokeball_required = pokeball_policy.needs_restock(bag.quantity_of(ball))

    if not recovery_required and not pokeball_required:
        return [], recovery_required, pokeball_required

    # The route planner calls this before the player reaches a Mart. The ROM's
    # current-shop catalog is only meaningful while a shop menu is open;
    # reading it in the overworld can report an empty or stale list and abort
    # the capability before it creates a navigation route. Use the known
    # baseline items while planning the route, then pass the live catalog from
    # the open Mart menu for the final transaction check.
    buyable = (
        tuple(item for item in (antidote, potion, ball) if item is not None)
        if buyable_items is None
        else tuple(buyable_items)
    )
    if recovery_required and antidote not in buyable and potion not in buyable:
        raise RuntimeError("The current Poké Mart sells neither Antidote nor Potion")
    if pokeball_required and ball not in buyable:
        raise RuntimeError("The current Poké Mart does not sell Poké Balls")

    money = getattr(get_player(), "money", 0)
    shopping: list[tuple[object, int]] = []
    recovery_spend = 0
    if recovery_required:
        quantities = recovery_policy.affordable_quantities(
            antidote_count,
            potion_count,
            money,
            {name: item.price for name, item in (("Antidote", antidote), ("Potion", potion)) if item in buyable},
        )
        for name, quantity in quantities.items():
            item = get_item_by_name(name)
            shopping.append((item, quantity))
            recovery_spend += item.price * quantity

    if pokeball_required:
        desired = pokeball_policy.quantity_to_buy(bag.quantity_of(ball))
        ball_budget = max(0, money - recovery_policy.cash_floor - recovery_spend)
        ball_quantity = desired if ball.price == 0 else min(desired, ball_budget // ball.price)
        if ball_quantity:
            shopping.append((ball, ball_quantity))

    return shopping, recovery_required, pokeball_required


def _restock_location():
    """Return the live map/coordinate pair for a restock panel when available."""

    from modules.player import get_player_avatar

    try:
        avatar = get_player_avatar()
        return avatar.map_group_and_number, avatar.local_coordinates
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return None


def _purchase_shopping_plan(
    plan: tuple[list[tuple[object, int]], bool, bool],
    *,
    objective_id: str | None = None,
) -> Iterator[object]:
    """Execute one planned multi-item Mart transaction."""

    from modules.modes.util.higher_level_actions import buy_in_shop
    from modules.player import get_player as get_current_player

    shopping, recovery_required, pokeball_required = plan
    try:
        wallet = getattr(get_current_player(), "money", 0)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        # The purchase plan is already authoritative for execution. Keep a
        # partial diagnostic usable in lightweight callers and during an
        # emulator lifecycle boundary where the wallet read is unavailable.
        wallet = None
    cash_floor = _recovery_supply_policy().cash_floor
    required_categories = tuple(
        category
        for required, category in (
            (recovery_required, "recovery items"),
            (pokeball_required, "Poké Balls"),
        )
        if required
    )
    item_details = tuple(f"{quantity}x {getattr(item, 'name', str(item))}" for item, quantity in shopping)
    total_cost = sum(getattr(item, "price", 0) * quantity for item, quantity in shopping)
    plan_text = ", ".join(item_details) or "none affordable"
    required_text = ", ".join(required_categories) or "none"
    wallet_text = "unknown" if wallet is None else f"${wallet:,}"
    diagnostic_print(
        lambda: (
            "CAMPAIGN_SHOPPING_PLAN: "
            f"objective={objective_id!r} "
            f"required={required_text!r} items={plan_text!r} "
            f"total_cost=${total_cost:,} wallet={wallet_text} cash_floor=${cash_floor:,}"
        ),
        trace=True,
        prefix="CAMPAIGN_SHOPPING_PLAN",
    )
    if not shopping:
        if recovery_required and pokeball_required:
            reason = "Cannot restock Poké Balls and recovery items without violating the cash floor."
        elif recovery_required:
            reason = "Cannot restock recovery items without violating the cash floor."
        elif pokeball_required:
            reason = "Cannot restock Poké Balls: insufficient money."
        else:
            reason = "No item restock is required."
        context.message = f"{reason}\n" f"Plan: {plan_text}; wallet {wallet_text}; cash floor ${cash_floor:,}"
        if recovery_required or pokeball_required:
            print_restock_failure(
                method="Poké Mart purchase",
                error=reason,
                action="seek trainer funding",
            )
        else:
            print_restock_success(
                method="Poké Mart purchase",
                destination=_restock_location(),
                detail="no purchase required; inventory is already at policy targets",
            )
        return False

    context.message = (
        f"Restocking: {plan_text}\n" f"Total: ${total_cost:,}; wallet: {wallet_text}; cash floor: ${cash_floor:,}"
    )
    destination = _restock_location()
    print_restock_attempt(
        method="Poké Mart purchase",
        destination=destination,
        items=item_details,
        total_cost=total_cost,
    )
    try:
        yield from buy_in_shop(shopping)
    except Exception as error:
        print_restock_failure(
            method="Poké Mart purchase",
            error=f"{type(error).__name__}: {error}",
            action="release purchase and replan",
        )
        raise
    wallet_after = _restock_wallet()
    print_restock_success(
        method="Poké Mart purchase",
        destination=destination,
        detail=(
            f"purchased {plan_text}; wallet after {wallet_after:,}"
            if wallet_after is not None
            else f"purchased {plan_text}"
        ),
    )
    return True


def _purchase_recovery_items_in_shop() -> Iterator[object]:
    """Purchase medicine deficits while preserving the configured cash floor."""

    from modules.mart import get_mart_buyable_items

    plan = _baseline_shopping_plan(
        include_pokeballs=False,
        buyable_items=get_mart_buyable_items(),
    )
    purchased = yield from _purchase_shopping_plan(plan, objective_id="restock_recovery_items")
    return purchased


@dataclass(frozen=True, slots=True)
class _MoneyTrainerTarget:
    """A reachable trainer that can fund a deferred restock."""

    map_id: tuple[int, int]
    trainer_id: str
    estimated_route_cost: int
    source: str
    script_symbol: str | None = None
    readiness_status: str | None = None
    readiness_reason: str | None = None


_NON_PAYOUT_TRAINER_SCRIPT_SYMBOLS = frozenset(
    {
        # This object uses a trainer-shaped event and a real roster, but the
        # battle is owned by Norman's story tutorial.  It is marked as a
        # Wally tutorial battle at runtime and awards no ordinary trainer
        # payout.
        "petalburgcity_eventscript_wallytutorial",
    }
)


def _is_non_payout_trainer_script(script_symbol: str | None) -> bool:
    """Return whether a source script names a scripted non-payout battle."""

    if not script_symbol:
        return False
    normalized = str(script_symbol).casefold().replace("-", "_")
    if normalized in _NON_PAYOUT_TRAINER_SCRIPT_SYMBOLS:
        return True
    # Source symbols are stable semantic identities.  Preserve the explicit
    # Wally entry above, while also covering source revisions that prepend a
    # map/module qualifier to the same tutorial name.
    return normalized.endswith("_wallytutorial") or normalized.endswith("_tutorial")


def _money_trainer_source_is_payout_capable(
    trainer_id: str,
    *,
    script_symbol: str | None,
) -> bool | None:
    """Classify whether a trainer source can produce an ordinary payout.

    A trainer-shaped object is not sufficient evidence for funding.  Emerald
    also uses trainer object fields for scripted scenes such as Wally's
    tutorial, whose battle has no ordinary trainer payout.  A source script
    is positive evidence only when the bounded trainer-checkpoint resolver
    finds a real roster through an ordinary ``trainerbattle`` command.  The
    ``None`` result is retained for lightweight adapters that do not expose a
    source script at all; those callers predate source-backed discovery and
    are covered by their own injected target contract.
    """

    if _is_non_payout_trainer_script(script_symbol):
        return False
    if not script_symbol:
        return None
    try:
        checkpoint = trainer_checkpoint_for_source(
            trainer_id,
            script_symbol=script_symbol,
        )
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return False
    if getattr(checkpoint, "checkpoint_kind", None) == "story":
        return False
    return bool(checkpoint is not None and getattr(checkpoint, "party", ()))


def _money_trainer_source_symbol(trigger, trainer) -> str | None:
    """Return the ROM script identity associated with a live trainer."""

    return (
        getattr(trigger, "script_symbol", None) or getattr(trigger, "script", None) or getattr(trainer, "script", None)
    )


def _observed_money_trainer_candidates(observation) -> tuple[_MoneyTrainerTarget, ...]:
    """Return undefeated trainers that are live and actionable on this map."""

    overworld = getattr(observation, "overworld", None)
    if overworld is None:
        return ()
    # TriggerObservation carries the stable affordance ID and sight-line
    # geometry, while ObjectObservation carries the live save-backed defeat
    # flag. Join them by trainer ID instead of reading a field that does not
    # exist on triggers. Static trainer hazards are intentionally excluded:
    # they are route constraints, not proof that a trainer is available to
    # fight or that its payout is still collectible.
    trainers = {
        getattr(obj, "trainer_id", None): obj
        for obj in getattr(overworld, "objects", ())
        if getattr(obj, "trainer_id", None) is not None
    }
    current = getattr(overworld, "player_coordinates", None)
    candidates: list[_MoneyTrainerTarget] = []
    for trigger in getattr(overworld, "triggers", ()):
        trainer_id = getattr(trigger, "affordance_id", None)
        if not trainer_id or not getattr(trigger, "hazard_locations", ()):
            continue
        trainer = trainers.get(trainer_id)
        if trainer is None or getattr(trainer, "trainer_defeated", None) is not False:
            continue
        if getattr(trigger, "currently_actionable", True) is False:
            continue
        script_symbol = _money_trainer_source_symbol(trigger, trainer)
        payout_capable = _money_trainer_source_is_payout_capable(
            str(trainer_id),
            script_symbol=script_symbol,
        )
        source_is_explicit = isinstance(trainer, ObjectObservation) or bool(script_symbol)
        if payout_capable is False or (payout_capable is None and source_is_explicit):
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_MONEY_TRAINER_FILTER: "
                    f"trainer={trainer_id!r} script={script_symbol!r} "
                    "result='not_ordinary_payout_source'"
                ),
                trace=True,
                prefix="CAMPAIGN_MONEY_TRAINER_FILTER",
            )
            continue
        distances = []
        for location in getattr(trigger, "activation_locations", ()):
            if isinstance(location, tuple) and len(location) == 2 and location[0] == overworld.map_id:
                coordinate = location[1]
                if current is not None:
                    distances.append(abs(current[0] - coordinate[0]) + abs(current[1] - coordinate[1]))
        candidates.append(
            _MoneyTrainerTarget(
                overworld.map_id,
                str(trainer_id),
                min(distances, default=10**9),
                "current map observation",
                script_symbol,
            )
        )
    return tuple(sorted(candidates, key=lambda item: (item.estimated_route_cost, item.trainer_id)))


_gated_money_maps_reported: set = set()
_unwalkable_money_trainers_reported: set = set()


def _money_walk_capabilities(campaign_state) -> frozenset:
    """Field moves the campaign currently holds, as the port check names them (``"surf"``)."""

    from .walking_capabilities import walking_capabilities

    return walking_capabilities(campaign_state)


def _money_walking_cost(graph, source, target, capabilities):
    """The graph's tile-checked ``WalkingCost``, or ``None`` when the graph cannot give one (no provider, test doubles)."""

    from modules.world_navigation import WalkingCost

    try:
        if getattr(graph, "reachability", None) is None:
            return None
        walk = graph.walking_cost(source, target, capabilities)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return None
    return walk if isinstance(walk, WalkingCost) else None


def _report_money_trainer_not_walkable(trainer_id: str, map_id, walk) -> None:
    """One record per trainer the tiles say cannot be walked to now: ``gated`` (needs Surf), ``unreachable`` or ``unknown``.

    ``unknown`` is dropped too: parser uncertainty is not an open route, and funding is optional, so a trainer whose route the
    static tiles cannot confirm is not worth a walk that may go nowhere.
    """

    key = (trainer_id, walk.status, tuple(sorted(walk.requires)))
    if key in _unwalkable_money_trainers_reported:
        return
    _unwalkable_money_trainers_reported.add(key)
    print_always(
        lambda: (
            "CAMPAIGN_MONEY_TRAINER_NOT_WALKABLE: "
            f"trainer={trainer_id!r} map={map_id!r} status={walk.status!r} requires={tuple(sorted(walk.requires))!r}"
        )
    )


def _money_map_is_gated(state, map_id, graph) -> bool:
    """Whether the campaign's registered access requirements keep ``map_id`` closed for funding trainers right now.

    The first of two layers: registered gates (badges, story facts, field moves such as Surf, mandatory trainer checkpoints) are
    cheap and carry provenance. ``UNKNOWN`` stays open here on purpose, because the second layer (the route planner's own
    "no route" during an attempt) catches whatever the registry does not list. Nothing is gated when the check itself fails.
    """

    try:
        from .campaign_reachability import CampaignReachabilityStatus, assess_campaign_reachability

        result = assess_campaign_reachability(state, tuple(map_id), graph=graph)
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return False
    if result.status not in (
        CampaignReachabilityStatus.UNREACHABLE,
        CampaignReachabilityStatus.REACHABLE_AFTER_PREPARATION,
    ):
        return False
    key = (tuple(map_id), result.status, tuple(result.blockers))
    if key not in _gated_money_maps_reported:
        _gated_money_maps_reported.add(key)
        print_always(
            lambda: (
                "CAMPAIGN_MONEY_MAP_GATED: "
                f"map={tuple(map_id)!r} status={result.status.value!r} blockers={tuple(result.blockers)!r} "
                f"requirements={tuple(result.access_requirement_ids)!r} checkpoints={tuple(result.checkpoint_ids)!r}"
            )
        )
    return True


def _catalogued_money_trainer_candidate_batches(observation) -> Iterator[tuple[_MoneyTrainerTarget, ...]]:
    """Yield reachable undefeated trainers one map batch at a time.

    Runtime object events are lazy and only describe the map around the
    player.  Static trainer templates are ROM-owned, include the persistent
    defeat flag, and give the world navigator enough identity to travel to a
    different route before resolving the live interaction there.  The batch
    boundary is deliberately cooperative: a full ROM catalog must not block
    the emulator frame loop while funding candidates are being discovered.
    """

    overworld = getattr(observation, "overworld", None)
    current_map = getattr(overworld, "map_id", None)
    current_coordinates = getattr(overworld, "player_coordinates", None)
    if current_map is None:
        return

    try:
        from modules.world_navigation import get_world_map_graph

        graph = get_world_map_graph()
        map_costs = dict(graph.map_costs(current_map))
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return

    try:
        from .campaign_controller import runtime_campaign_state

        campaign_state = runtime_campaign_state()
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
        campaign_state = None

    walk_capabilities = _money_walk_capabilities(campaign_state)

    for map_address in MapRSE:
        map_id = map_address.value
        if map_id not in map_costs:
            continue
        if campaign_state is not None and _money_map_is_gated(campaign_state, map_id, graph):
            yield ()
            continue
        try:
            if getattr(getattr(context, "rom", None), "is_rs", False) and not map_address.exists_on_rs:
                continue
            metadata = get_map_metadata(map_id)
            trainers = static_trainer_observations(map_id, metadata)
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            # Map metadata is allowed to be incomplete during ROM/map
            # transitions. One unresolved map must not hide other candidates.
            yield ()
            continue

        map_candidates: list[_MoneyTrainerTarget] = []
        for trainer in trainers:
            trainer_id = getattr(trainer, "trainer_id", None)
            if not trainer_id or getattr(trainer, "trainer_defeated", None) is not False:
                continue
            trainer_location = getattr(trainer, "location", None)
            if (
                not isinstance(trainer_location, tuple)
                or len(trainer_location) != 2
                or not isinstance(trainer_location[1], tuple)
                or len(trainer_location[1]) != 2
            ):
                continue
            script_symbol = getattr(trainer, "script", None)
            payout_capable = _money_trainer_source_is_payout_capable(
                str(trainer_id),
                script_symbol=script_symbol,
            )
            # Keep source-less synthetic adapters usable in capability tests
            # and embedders. A real static ObjectObservation always carries a
            # ROM script field, so an unknown explicit source remains
            # excluded conservatively.
            source_is_explicit = isinstance(trainer, ObjectObservation) or bool(script_symbol)
            if payout_capable is False or (payout_capable is None and source_is_explicit):
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_MONEY_TRAINER_FILTER: "
                        f"trainer={trainer_id!r} map={map_id!r} script={script_symbol!r} "
                        "result='not_ordinary_payout_source'"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_MONEY_TRAINER_FILTER",
                )
                continue
            estimated_cost = None
            if isinstance(current_coordinates, tuple) and len(current_coordinates) == 2:
                walk = _money_walking_cost(
                    graph, (current_map, current_coordinates), (map_id, trainer_location[1]), walk_capabilities
                )
                if walk is not None:
                    if walk.status != "reachable":
                        _report_money_trainer_not_walkable(str(trainer_id), map_id, walk)
                        continue
                    estimated_cost = walk.cost
                else:
                    try:
                        estimated_cost = graph.estimate_location_cost(
                            (current_map, current_coordinates),
                            (map_id, trainer_location[1]),
                        )
                    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
                        estimated_cost = None
            if estimated_cost is None:
                estimated_cost = map_costs[map_id]
            map_candidates.append(
                _MoneyTrainerTarget(
                    map_id,
                    str(trainer_id),
                    int(estimated_cost),
                    "static reachable map catalog",
                    script_symbol,
                )
            )

        # Yield even an empty batch. Most reachable maps do not contain an
        # undefeated trainer, and skipping those boundaries would recreate a
        # long synchronous scan before the next campaign frame.
        yield tuple(map_candidates)


def _catalogued_money_trainer_candidates(observation) -> tuple[_MoneyTrainerTarget, ...]:
    """Find reachable undefeated trainers from the ROM map catalog."""

    candidates = tuple(
        candidate for batch in _catalogued_money_trainer_candidate_batches(observation) for candidate in batch
    )
    return tuple(sorted(candidates, key=lambda item: (item.estimated_route_cost, item.map_id, item.trainer_id)))


# Funding readiness is a screen over many candidates, not the campaign gate for
# a mandatory trainer. Bound what one funding pass may spend on it.
_MONEY_READINESS_BUDGET_SECONDS = 20.0
_MONEY_ASSESSMENTS_PER_PASS = 4
_MONEY_NOT_ASSESSED = "not_assessed"
# Frames an unaffordable restock waits for the wallet to change before it is deferred on this map (about 10 s at normal speed).
_RESTOCK_PAYOUT_WAIT_FRAMES = 600
# Frames to wait for a possible wallet reading before a funding pass gives up (a bad decode lasts a few frames at a map change).
_MONEY_WALLET_READ_RETRY_FRAMES = 120
_money_reads_rejected: set = set()


def _report_money_read_rejected(starting_wallet, raw_wallet) -> None:
    """One always-on record per distinct bad wallet read: the read was thrown out, not counted as a payout."""

    key = (starting_wallet, raw_wallet)
    if key in _money_reads_rejected:
        return
    _money_reads_rejected.add(key)
    print_always(
        lambda: (
            "CAMPAIGN_MONEY_READ_REJECTED: "
            f"wallet_before={starting_wallet!r} read={raw_wallet!r} "
            "reason='not a possible wallet or payout (maximum wallet $999,999, a payout above $30,000 is not credible)'"
        )
    )


# Readiness depends on the party's composition and on exact HP (win and faint
# probabilities move with it), so the key records each living member's species,
# level, max HP, current HP and moves. Any change invalidates it.
_money_readiness_cache: dict[tuple, tuple[str, str | None]] = {}


def clear_money_readiness_cache() -> None:
    _money_readiness_cache.clear()


# One funding pass is bounded (run 22: 26 trainer attempts over ~8 minutes, none paid out, 17 frame stalls). The restock is
# optional-but-preferred, so a pass that cannot find money quickly is released and travel resumes (``_defer_restock_on_current_map``).
_MONEY_MAX_ATTEMPTS_PER_PASS = 6
_MONEY_PASS_WALL_SECONDS = 240.0
# An attempt that has not moved for this many frames (controllable overworld, no battle or script) is not going anywhere.
_MONEY_STILL_FRAMES_LIMIT = 360
# ...and when the route planner has already said "no route" during the attempt, a short pause is enough to be sure (run 22: Route 110
# trainers behind Surf waited out the whole cap although the planner answered "not found" at once).
_MONEY_NO_ROUTE_STILL_FRAMES = 30
_MONEY_MIN_ATTEMPT_FRAMES = 1200
_MONEY_FRAMES_PER_ROUTE_COST = 24
_MONEY_PENDING = "pending"
# How long a background readiness search may run before the candidate is treated as unknown (frames keep advancing meanwhile).
_MONEY_BACKGROUND_WAIT_SECONDS = 90.0

# A trainer the catalog calls reachable but a local route search could not reach (or whose attempt went nowhere), remembered with
# the map the player stood on: the verdict only holds from there, so another origin may try again.
_money_unreachable: dict[tuple, tuple[tuple[int, int], str]] = {}


def _navigation_search_failure_count() -> int:
    try:
        from modules.agent_control import navigation_search_failure_count

        return navigation_search_failure_count()
    except (AttributeError, ImportError):
        return 0


def clear_money_unreachable() -> None:
    _money_unreachable.clear()


def _remember_money_unreachable(trainer, origin_map, reason: str) -> None:
    if origin_map is not None:
        _money_unreachable[(trainer.map_id, trainer.trainer_id)] = (origin_map, reason)


def _money_unreachable_from(origin_map) -> frozenset:
    """Funding trainers already found unreachable from ``origin_map``."""

    if origin_map is None:
        return frozenset()
    return frozenset(identity for identity, (origin, _) in _money_unreachable.items() if origin == origin_map)


def _money_attempt_budget_frames(trainer) -> int:
    return max(_MONEY_MIN_ATTEMPT_FRAMES, int(trainer.estimated_route_cost) * _MONEY_FRAMES_PER_ROUTE_COST)


class _MoneyAttemptTrace:
    """What one trainer-funding attempt actually did, frame by frame (``CAMPAIGN_MONEY_ATTEMPT``).

    Run 22's attempts "completed without a payout" after the full frame cap and the normal log could not say whether the player moved
    at all. This records the start and end position, distinct tiles, the longest still stretch and the game states seen, and detects
    an attempt that has stopped moving so it can be abandoned instead of waiting out the cap.
    """

    SAMPLE_EVERY = 6

    def __init__(self, trainer, origin_map, origin_position) -> None:
        self.trainer = trainer
        self.origin_map = origin_map
        self.origin_position = origin_position
        self.frames = 0
        self.tiles: set = set()
        self.states: dict[str, int] = {}
        self.still_frames = 0
        self.longest_still = 0
        self.last_position = None
        self.last_map = None
        self._failures_at_start = _navigation_search_failure_count()

    def observe(self) -> None:
        self.frames += 1
        if self.frames % self.SAMPLE_EVERY:
            return
        try:
            from modules.player import get_player_avatar

            state = get_game_state()
            self.states[state.name] = self.states.get(state.name, 0) + self.SAMPLE_EVERY
            avatar = get_player_avatar()
            position = (avatar.map_group_and_number, avatar.local_coordinates)
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            return
        self.last_map, self.last_position = position[0], position[1]
        self.tiles.add(position)
        if position == getattr(self, "_previous", None) and state is GameState.OVERWORLD:
            self.still_frames += self.SAMPLE_EVERY
        else:
            self.still_frames = 0
        self._previous = position
        self.longest_still = max(self.longest_still, self.still_frames)

    @property
    def planner_found_no_route(self) -> bool:
        return _navigation_search_failure_count() > self._failures_at_start

    @property
    def stuck(self) -> bool:
        if self.planner_found_no_route and self.still_frames >= _MONEY_NO_ROUTE_STILL_FRAMES:
            return True
        return self.still_frames >= _MONEY_STILL_FRAMES_LIMIT

    def report(self, outcome: str, detail: str = "") -> None:
        print_always(
            lambda: (
                "CAMPAIGN_MONEY_ATTEMPT: "
                f"trainer={self.trainer.trainer_id!r} trainer_map={self.trainer.map_id!r} outcome={outcome!r} "
                f"origin={(self.origin_map, self.origin_position)!r} end={(self.last_map, self.last_position)!r} "
                f"frames={self.frames} distinct_tiles={len(self.tiles)} longest_still_frames={self.longest_still} "
                f"states={self.states!r} route_cost={self.trainer.estimated_route_cost!r} detail={detail!r}"
            )
        )


def _money_party_signature(party) -> tuple | None:
    members = []
    try:
        for pokemon in party or ():
            if getattr(pokemon, "is_egg", False) or getattr(pokemon, "current_hp", 0) <= 0:
                continue
            max_hp = int(getattr(pokemon, "total_hp", 0) or getattr(pokemon, "max_hp", 0))
            moves = tuple(
                sorted(
                    str(getattr(getattr(learned, "move", None), "name", ""))
                    for learned in (getattr(pokemon, "moves", ()) or ())
                    if getattr(learned, "move", None) is not None
                )
            )
            members.append(
                (
                    str(getattr(getattr(pokemon, "species", None), "name", "")),
                    int(getattr(pokemon, "level", 0)),
                    max_hp,
                    moves,
                    int(getattr(pokemon, "current_hp", 0)),
                )
            )
    except (AttributeError, TypeError, ValueError):
        return None
    return tuple(sorted(members))


def _assess_money_trainer(
    candidate: _MoneyTrainerTarget, *, background: bool = False
) -> tuple[_MoneyTrainerTarget, bool]:
    """Annotate one funding candidate; the flag says whether a search ran.

    With ``background`` (and the live background worker enabled) the search runs off the emulator thread and a candidate whose
    search is still running comes back with status ``pending``; the caller polls it across frames.
    """

    from modules import trainer_readiness

    background = background and trainer_readiness.BACKGROUND_ASSESSMENT

    try:
        checkpoint = trainer_checkpoint_for_source(
            candidate.trainer_id,
            script_symbol=candidate.script_symbol,
        )
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        checkpoint = None
    fresh = False
    cached = False
    elapsed = 0.0
    if checkpoint is None or not getattr(checkpoint, "party", ()):
        annotated = replace(
            candidate,
            readiness_status="unknown",
            readiness_reason="trainer roster/checkpoint is unavailable",
        )
    else:
        party = get_party()
        signature = _money_party_signature(party)
        key = (candidate.trainer_id, candidate.script_symbol, signature) if signature is not None else None
        if key is not None and key in _money_readiness_cache:
            status, reason = _money_readiness_cache[key]
            cached = True
        else:
            fresh = True
            started = time.monotonic()
            try:
                from .trainer_preparation import projected_trainer_experience

                readiness = assess_live_trainer_checkpoint(
                    checkpoint,
                    party,
                    expected_exp=projected_trainer_experience(checkpoint),
                    time_budget_seconds=None if background else _MONEY_READINESS_BUDGET_SECONDS,
                )
                status = getattr(getattr(readiness, "status", None), "value", None) or "unknown"
                reason = getattr(readiness, "reason", None)
                if background and reason == trainer_readiness.PENDING_REASON:
                    # Still searching off-thread: nothing to cache, nothing to report yet.
                    return replace(candidate, readiness_status=_MONEY_PENDING, readiness_reason=reason), False
                if key is not None:
                    _money_readiness_cache[key] = (status, reason)
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError) as error:
                status = "unknown"
                reason = f"readiness assessment failed: {type(error).__name__}: {error}"
            elapsed = time.monotonic() - started
        annotated = replace(candidate, readiness_status=status, readiness_reason=reason)
    if fresh or cached:
        print_always(
            lambda: (
                "CAMPAIGN_MONEY_TRAINER_ASSESSED: "
                f"trainer={candidate.trainer_id!r} map={candidate.map_id!r} "
                f"status={annotated.readiness_status!r} "
                f"{'cached' if cached else f'elapsed={elapsed:.1f}s'} "
                f"reason={annotated.readiness_reason!r}"
            )
        )
    diagnostic_print(
        lambda: (
            "CAMPAIGN_MONEY_TRAINER_READINESS: "
            f"trainer={candidate.trainer_id!r} map={candidate.map_id!r} "
            f"status={annotated.readiness_status!r} reason={annotated.readiness_reason!r}"
        ),
        trace=True,
        prefix="CAMPAIGN_MONEY_TRAINER_READINESS",
    )
    return annotated, fresh


def _assess_money_trainer_in_background(candidate: _MoneyTrainerTarget) -> Iterator[object]:
    """Assess one funding candidate while the emulator keeps advancing frames; returns ``(candidate, fresh)``.

    Run 22 spent 9 to 20 s per candidate on the emulator thread. The search runs on the assessment worker; this generator polls it
    one frame at a time, and gives up (status ``unknown``) after ``_MONEY_BACKGROUND_WAIT_SECONDS``.
    """

    from modules import game_clock

    started = time.monotonic()
    waited = False
    try:
        while True:
            result, fresh = _assess_money_trainer(candidate, background=True)
            if result.readiness_status != _MONEY_PENDING:
                return result, fresh or waited
            if not waited:
                # Waiting on the worker is not stalled game time (see ``game_clock.worker_wait_started``); closed again whatever ends the wait.
                game_clock.worker_wait_started()
            waited = True
            if time.monotonic() - started > _MONEY_BACKGROUND_WAIT_SECONDS:
                return (
                    replace(
                        candidate,
                        readiness_status="unknown",
                        readiness_reason="background readiness assessment did not finish in time",
                    ),
                    True,
                )
            yield None
    finally:
        game_clock.worker_wait_ended()


def _annotate_money_trainer_readiness(candidate: _MoneyTrainerTarget) -> _MoneyTrainerTarget:
    """Attach the shared live trainer-checkpoint readiness result."""

    return _assess_money_trainer(candidate)[0]


def _cooperative_money_trainer_candidates(
    observation,
    *,
    skip: frozenset = frozenset(),
    max_assessed: int = _MONEY_ASSESSMENTS_PER_PASS,
) -> Iterator[object]:
    """Discover money trainers and assess them lazily across campaign frames.

    Candidates are taken in route-cost order. Assessment stops at the first
    ready trainer or after ``max_assessed`` fresh searches, whichever comes
    first; cached results are free. Candidates left unassessed are returned as
    ``not_assessed`` and are never selectable. ``skip`` holds identities that
    were already attempted, so a refresh after a failed route does not pay for
    them again.
    """

    observed = _observed_money_trainer_candidates(observation)
    if observed:
        candidates = observed
    else:
        discovered: list[_MoneyTrainerTarget] = []
        for batch in _catalogued_money_trainer_candidate_batches(observation):
            discovered.extend(batch)
            diagnostic_print(
                lambda batch=batch, count=len(discovered): (
                    "CAMPAIGN_MONEY_TRAINER_SEARCH: " f"phase='catalog' batch={len(batch)!r} discovered={count!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_MONEY_TRAINER_SEARCH",
            )
            yield None
        candidates = tuple(
            sorted(
                discovered,
                key=lambda item: (item.estimated_route_cost, item.map_id, item.trainer_id),
            )
        )

    annotated = []
    fresh_count = 0
    found_ready = False
    for candidate in candidates:
        if (candidate.map_id, candidate.trainer_id) in skip:
            continue
        if found_ready or fresh_count >= max_assessed:
            annotated.append(
                replace(
                    candidate,
                    readiness_status=_MONEY_NOT_ASSESSED,
                    readiness_reason=(
                        "a cheaper ready trainer was already found"
                        if found_ready
                        else f"assessment cap of {max_assessed} reached"
                    ),
                )
            )
            continue
        result, fresh = yield from _assess_money_trainer_in_background(candidate)
        annotated.append(result)
        found_ready = result.readiness_status == "ready"
        if fresh:
            fresh_count += 1
            # A fresh search is the slow part. Keep it outside the frame that
            # discovered the target so the emulator keeps advancing.
            yield None
    return tuple(annotated)


def _money_trainer_candidates(
    observation,
    *,
    cooperative: bool = False,
    skip: frozenset = frozenset(),
) -> tuple[_MoneyTrainerTarget, ...] | Iterator[object]:
    """Return reachable funding targets with trainer readiness attached.

    Funding is a real trainer engagement. Every ROM-resolved candidate goes
    through the same live checkpoint readiness assessment used by campaign
    routing; an unknown roster or a ``prepare`` result is retained for
    diagnostics but cannot be selected. The default adapter remains
    synchronous for pure callers; live campaign execution opts into the
    cooperative generator.
    """

    if cooperative:
        return _cooperative_money_trainer_candidates(observation, skip=skip)
    observed = _observed_money_trainer_candidates(observation)
    candidates = observed or _catalogued_money_trainer_candidates(observation)
    return tuple(_annotate_money_trainer_readiness(candidate) for candidate in candidates)


def _money_trainer_is_ready(candidate) -> bool:
    """Return whether a funding candidate passed the checkpoint gate."""

    status = getattr(candidate, "readiness_status", None)
    # Compatibility callers that inject already-selected targets predate the
    # readiness annotation. Live discovery always sets the field, including
    # ``unknown`` for unresolved source facts.
    if status in {None, "ready"}:
        return True
    # Lightweight capability tests inject synthetic trainer IDs without a
    # campaign runtime or ROM roster. Preserve that adapter compatibility;
    # live Campaign Progression always has a runtime and therefore rejects an
    # unknown checkpoint conservatively.
    return status == "unknown" and getattr(context, "nuzlocke_runtime", None) is None


# How long a freshly seen ROM script is given to become an actionable dialogue before the restock calls it a story boundary (3 s of frames).
_ROM_SCRIPT_SETTLE_FRAMES = 180


def _rom_script_is_active() -> bool:
    """Return whether a ROM-owned script currently owns the emulator frame."""

    try:
        interaction = observe_interaction()
        return bool(
            getattr(interaction, "script_active", False)
            or getattr(interaction, "interaction_phase", None) is InteractionPhase.SCRIPT_NATIVE_WAIT
        )
    except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
        return False


def _undefeated_money_trainer(observation):
    """Select the nearest observed undefeated trainer on the current map."""

    candidates = _observed_money_trainer_candidates(observation)
    return candidates[0].trainer_id if candidates else None


_FUNDING_HEAL_WAIT_FRAMES = 240
# A funding fight waits on a heal it asked for. When the heal has been requested this many times in a row and the party still would benefit,
# the prerequisite is not being satisfied (it ran and changed nothing, or it never runs): release the funding attempt rather than ask again.
# Supervised run 190802 asked 438 times; each recovery returned at once because the party was at full HP with short PP.
_FUNDING_HEAL_MAX_REQUESTS = 3
_funding_heal_requests = 0


def _party_needs_healing_before_funding() -> bool:
    """Whether a Center visit would materially help the party, judged at the hardest end (a trainer fight is next).

    The same benefit test as opportunistic healing, with the most permissive threshold: a funding fight is a trainer battle, and
    the money is for recovery items, so free healing comes first (live run 18 fought money trainers with a hurt, drained party).
    """

    try:
        from modules.nuzlocke.healing_benefit import PERMISSIVE_DIFFICULTY, heal_benefit, supplies_from_pokemon
        from modules.pokemon_party import get_party

        return heal_benefit(supplies_from_pokemon(get_party()), PERMISSIVE_DIFFICULTY).should_heal
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError, IndexError):
        return False


def _await_healing_before_funding() -> Iterator[object]:
    """Ask the controller to heal a party that would benefit before a funding fight, and wait for it.

    The controller turns the request into a recovery route when a healing source is known and reachable (the readiness policy
    allows healing during the earn-money phase). If the party is still hurt after the wait, no heal was possible and fighting
    for money anyway is the run-18 failure, so the funding attempt is released instead.
    """

    global _funding_heal_requests
    if not _party_needs_healing_before_funding():
        _funding_heal_requests = 0
        return
    if _funding_heal_requests >= _FUNDING_HEAL_MAX_REQUESTS:
        _funding_heal_requests = 0
        raise RuntimeError(
            f"The party still needs healing after {_FUNDING_HEAL_MAX_REQUESTS} requests for a Center before a funding fight; "
            "the heal is not being satisfied, so funding is released"
        )
    _funding_heal_requests += 1
    controller = getattr(getattr(context, "bot_mode_instance", None), "controller", None)
    request = getattr(controller, "request_recovery_after_wild_battle", None)
    if callable(request):
        request("money_trainer_health")
    print_always(
        lambda: (
            "CAMPAIGN_MONEY_TRAINER_HEALTH: the party would benefit from a Center before a funding fight; "
            "requested recovery and waiting for it"
        )
    )
    for _ in range(_FUNDING_HEAL_WAIT_FRAMES):
        yield None
        if not _party_needs_healing_before_funding():
            return
    raise RuntimeError("The party needs healing before a funding fight and no recovery was possible")


def _earn_money_from_safe_trainer() -> Iterator[object]:
    """Fight one nearby undefeated trainer and verify that money increased.

    Marks the restock phase ``earning_money`` for its duration: unlike the Mart purchase, earning is not a transaction a Center
    detour could break, so the readiness policy may heal here.
    """

    previous_phase = getattr(context, "campaign_restock_phase", None)
    context.campaign_restock_phase = "earning_money"
    try:
        yield from _earn_money_from_safe_trainer_body()
    finally:
        if getattr(context, "campaign_restock_phase", None) == "earning_money":
            context.campaign_restock_phase = previous_phase if previous_phase != "earning_money" else "traveling"


def _earn_money_from_safe_trainer_body() -> Iterator[object]:
    from modules.player import get_player

    observation = _emerald_observation(False, "earn_money")
    overworld = observation.overworld
    # A wallet read that is not a possible amount (a bad decode at a map change) is no starting point: wait a few frames for a real one.
    starting_money = _restock_wallet()
    for _ in range(_MONEY_WALLET_READ_RETRY_FRAMES):
        if starting_money is not None:
            break
        yield None
        starting_money = _restock_wallet()
    if starting_money is None:
        raise RuntimeError("The wallet cannot be read; funding is not attempted")
    current_location = (
        (overworld.map_id, overworld.player_coordinates)
        if getattr(overworld, "map_id", None) is not None and getattr(overworld, "player_coordinates", None) is not None
        else _restock_location()
    )
    yield from _await_healing_before_funding()
    print_money_trainer_request(
        location=current_location,
        wallet=starting_money,
        reason="restock plan is unaffordable; searching reachable undefeated trainers",
    )
    # Publish the request before entering catalog discovery. The cooperative
    # stream then yields between map scans and readiness projections so the
    # emulator continues advancing frames while funding targets are resolved.
    yield None
    origin_map = getattr(overworld, "map_id", None)
    candidate_stream = _money_trainer_candidates(
        observation, cooperative=True, skip=_money_unreachable_from(origin_map)
    )
    if isinstance(candidate_stream, tuple):
        # Preserve the injected synchronous adapter used by lightweight
        # capability callers and tests.
        candidates = candidate_stream
    else:
        candidates = yield from candidate_stream
    ready_candidates = tuple(candidate for candidate in candidates if _money_trainer_is_ready(candidate))
    selected_id = ready_candidates[0].trainer_id if ready_candidates else None
    print_money_trainer_destinations(candidates, selected=selected_id)
    diagnostic_print(
        lambda: (
            "CAMPAIGN_MONEY_TRAINER_SEARCH: "
            f"readiness={ {item.trainer_id: item.readiness_status for item in candidates}!r} "
            f"selected={selected_id!r}"
        ),
        trace=True,
        prefix="CAMPAIGN_MONEY_TRAINER_SEARCH",
    )
    if not ready_candidates:
        diagnostic_print(
            lambda: (
                "CAMPAIGN_MONEY_TRAINER_SEARCH: "
                f"current_map={getattr(getattr(observation, 'overworld', None), 'map_id', None)!r} "
                "candidates=() result='none reachable'"
            ),
            trace=True,
            prefix="CAMPAIGN_MONEY_TRAINER_SEARCH",
        )
        print_money_trainer_failure(
            trainer=None,
            error="No readiness-approved undefeated trainer is available to fund recovery supplies",
            action="release restock and resume campaign travel",
        )
        raise RuntimeError("No readiness-approved undefeated trainer is available to fund recovery supplies")

    attempted: set[tuple[object, str]] = set()
    route_failures: list[str] = []
    candidates = ready_candidates
    pass_started = time.monotonic()
    while candidates:
        if len(attempted) >= _MONEY_MAX_ATTEMPTS_PER_PASS or time.monotonic() - pass_started > _MONEY_PASS_WALL_SECONDS:
            route_failures.append(
                f"funding pass bound reached after {len(attempted)} attempts "
                f"and {time.monotonic() - pass_started:.0f}s without a payout"
            )
            break
        trainer = next(
            (candidate for candidate in candidates if (candidate.map_id, candidate.trainer_id) not in attempted),
            None,
        )
        if trainer is None:
            break
        # A failed route to one trainer must not walk the party into the next one hurt.
        yield from _await_healing_before_funding()
        attempted.add((trainer.map_id, trainer.trainer_id))
        diagnostic_print(
            lambda: (
                "CAMPAIGN_MONEY_TRAINER_SEARCH: "
                f"current_map={getattr(getattr(observation, 'overworld', None), 'map_id', None)!r} "
                f"candidates={tuple((item.map_id, item.trainer_id, item.estimated_route_cost, item.source) for item in candidates)!r} "
                f"selected={(trainer.map_id, trainer.trainer_id)!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_MONEY_TRAINER_SEARCH",
        )
        semantic_target = SemanticTarget.interaction(trainer.map_id, trainer.trainer_id)
        navigation_policy = NavigationGoal(
            EngageTrainer(trainer.trainer_id),
            constraints=GoalConstraints(trainer_mode=TrainerMode.ENGAGE),
            encounter_mode=EncounterMode.AVOID,
        )
        print_money_trainer_attempt(
            trainer=trainer.trainer_id,
            destination=trainer.map_id,
            wallet=starting_money,
            reason=f"selected lowest estimated route cost ({trainer.estimated_route_cost})",
        )
        context.campaign_status = CampaignStatus(
            "earn_money",
            semantic_target,
            f"Navigate to undefeated trainer ({trainer.source})",
            navigation_policy,
        )
        context.message = (
            f"Restock deferred until trainer payout.\n"
            f"Target: {trainer.trainer_id} on {trainer.map_id}; estimated route cost {trainer.estimated_route_cost}."
        )
        navigation = observation_driven_overworld_progression(
            interrupt=_scripted_interruption_is_actionable,
            semantic_target=semantic_target,
            navigation_policy=navigation_policy,
            execution_cache={},
            objective_id="earn_money",
            initial_observation=overworld,
            interruption_handler=_finish_scripted_interruption,
        )
        route_completed_without_payout = True
        systemic_failure = False
        attempt_origin_map = getattr(overworld, "map_id", None)
        attempt = _MoneyAttemptTrace(trainer, attempt_origin_map, getattr(overworld, "player_coordinates", None))
        for _ in range(_money_attempt_budget_frames(trainer)):
            raw_money = getattr(get_player(), "money", 0)
            gained, rejected = observed_payout(starting_money, raw_money)
            if rejected:
                _report_money_read_rejected(starting_money, raw_money)
            current_money = raw_money
            if gained is not None:
                attempt.report("payout", f"wallet {starting_money}->{current_money}")
                print_money_trainer_success(
                    trainer=trainer.trainer_id,
                    wallet_before=starting_money,
                    wallet_after=current_money,
                    detail="trainer payout observed; returning to restock planning",
                )
                return
            try:
                next(navigation)
            except Exception as error:
                detail = f"{type(error).__name__}: {error}{_traceback_hint(error)}"
                route_failures.append(f"{trainer.trainer_id}: {detail}")
                route_completed_without_payout = False
                attempt.report("route_failed", detail[:300])
                if "No legal route" in detail:
                    _remember_money_unreachable(trainer, attempt_origin_map, "no legal local route")
                # A recursion failure is in the navigation machinery, not in this trainer: every other candidate
                # would repeat it (live run 28 tried 19 trainers, about 1,000 searches each, for minutes).
                systemic_failure = isinstance(error, RecursionError)
                print_money_trainer_failure(
                    trainer=trainer.trainer_id,
                    error=detail,
                    action="try next reachable trainer candidate",
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_MONEY_TRAINER_SEARCH: "
                        f"trainer={(trainer.map_id, trainer.trainer_id)!r} result='route_failed' error={detail!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_MONEY_TRAINER_SEARCH",
                )
                break
            attempt.observe()
            if attempt.stuck:
                no_route = attempt.planner_found_no_route
                detail = f"the player stopped moving for {attempt.still_frames} frames" + (
                    " after the route planner found no route" if no_route else ""
                )
                route_failures.append(f"{trainer.trainer_id}: {detail}")
                route_completed_without_payout = False
                attempt.report("no_route" if no_route else "no_movement", detail)
                _remember_money_unreachable(trainer, attempt_origin_map, "attempt stopped moving")
                print_money_trainer_failure(
                    trainer=trainer.trainer_id,
                    error=detail,
                    action="try next reachable trainer candidate",
                )
                break
            yield
        if route_completed_without_payout:
            attempt.report("frame_cap", "route did not finish within its frame budget")
            _remember_money_unreachable(trainer, attempt_origin_map, "attempt exhausted its frame budget")
            route_failures.append(f"{trainer.trainer_id}: trainer route completed without an observed payout")
            print_money_trainer_failure(
                trainer=trainer.trainer_id,
                error="trainer route completed without an observed payout",
                action="try next reachable trainer candidate",
            )

        if systemic_failure:
            break

        # Refresh the catalog after every failed route.  A failed interaction
        # can have changed the current map or the defeated-trainer projection,
        # and the original static ordering is not proof that the next target is
        # executable.
        try:
            observation = _emerald_observation(False, "earn_money")
            overworld = observation.overworld
            yield None
            refresh_stream = _money_trainer_candidates(
                observation,
                cooperative=True,
                skip=frozenset(attempted) | _money_unreachable_from(getattr(overworld, "map_id", None)),
            )
            if isinstance(refresh_stream, tuple):
                refreshed = refresh_stream
            else:
                refreshed = yield from refresh_stream
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            refreshed = ()
        remaining_original = tuple(
            candidate for candidate in candidates if (candidate.map_id, candidate.trainer_id) not in attempted
        )
        refreshed_by_identity = {(candidate.map_id, candidate.trainer_id): candidate for candidate in refreshed}
        candidates = tuple(
            refreshed_by_identity.get((candidate.map_id, candidate.trainer_id), candidate)
            for candidate in remaining_original
        ) + tuple(
            candidate
            for identity, candidate in refreshed_by_identity.items()
            if identity not in {(item.map_id, item.trainer_id) for item in remaining_original}
            and identity not in attempted
        )

    detail = "; ".join(route_failures) or "no candidate remained after route validation"
    print_money_trainer_failure(
        trainer=None,
        error=detail,
        action="release restock and resume campaign travel",
    )
    raise RuntimeError("Trainer money objective did not produce an observed payout")


def _restock_wallet() -> int | None:
    """Return the live wallet when it can be read during restock planning."""

    from modules.player import get_player, plausible_wallet

    try:
        return plausible_wallet(getattr(get_player(), "money", None))
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return None


def _release_restock_for_missing_route(objective_id: str, error: BaseException) -> bool:
    """Release the restock when the planner found no safe route to the Mart; ``False`` leaves other errors to the caller.

    The Mart route keeps ``TrainerMode.AVOID``, so "no legal route" can mean an unresolved trainer's sight line blocks the only road
    (AGENTS.md: a safe search that returns ``not_found`` never authorizes a permissive route). Retrying forever is not safe either:
    run 23 stood 240 s in Petalburg Woods repeating the same failed search until the supervisor stopped it. The restock is a
    preference, so it is deferred on this map and campaign travel resumes; a map change reopens it.
    """

    if "No legal route" not in str(error):
        return False
    _defer_restock_on_current_map(objective_id, "no legal route to the Poké Mart under trainer avoidance")
    context.campaign_restock_phase = "campaign_resume"
    context.campaign_restock_owner = None
    context.message = "Restock deferred: no safe route to the Poké Mart from here; resuming campaign travel."
    print_always(
        lambda: (
            "CAMPAIGN_RESTOCK_DEFERRED: "
            f"objective={objective_id!r} reason='no legal route to the Poké Mart' action='release_capability' "
            f"error={str(error)[:200]!r}"
        )
    )
    return True


def _release_restock_for_stuck_navigation(objective_id: str, watch) -> None:
    """Release the restock when its mounted route has stopped moving the player; campaign travel resumes."""

    _defer_restock_on_current_map(objective_id, "the Poké Mart route stopped moving the player")
    context.campaign_restock_phase = "campaign_resume"
    context.campaign_restock_owner = None
    context.message = "Restock deferred: the route to the Poké Mart stopped making progress; resuming campaign travel."
    print_always(
        lambda: (
            "CAMPAIGN_RESTOCK_DEFERRED: "
            f"objective={objective_id!r} reason='navigation stopped moving' action='release_capability' "
            f"position={watch.position!r} still_frames={watch.still_frames}"
        )
    )


def _defer_restock_on_current_map(objective_id: str, reason: str) -> None:
    """Release an unfundable restock so campaign travel can resume."""

    try:
        from modules.player import get_player_avatar

        map_id = get_player_avatar().map_group_and_number
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        map_id = None
    if not isinstance(map_id, tuple) or len(map_id) != 2:
        return
    from .campaign_objectives import record_restock_deferral

    record_restock_deferral(objective_id, map_id, context)
    # Always on: live run 42 repeated an unaffordable restock 49 times in a Poké Mart and the log could not say whether the deferral had
    # been set, cleared or ignored.
    print_always(
        lambda: (
            "CAMPAIGN_RESTOCK_DEFERRED: "
            f"objective={objective_id!r} map={map_id!r} reason={reason!r} "
            "resume='campaign progression' marker_set=True"
        )
    )


def execute_pokeball_restock(objective_id: str = "restock_pokeballs") -> Iterator[object]:
    """Navigate to a reachable Emerald shop and restore the capture reserve."""

    # This marker is deliberately independent of campaign objective selection.
    # Inventory facts can become sufficient before the Mart menu is closed,
    # and a refresh during route travel must not hand the controller to an
    # encounter capability in the middle of this transaction.
    context.campaign_restock_phase = "planned"
    context.campaign_restock_owner = objective_id
    execution_cache: dict = {}
    navigation = None
    still_watch = None
    source = None
    deferred_signature = None
    waiting_for_payout_frames = 0
    restock_request_panel_key = None

    def publish_restock_request(plan, *, reason: str) -> None:
        """Publish one Rich request panel per distinct live restock plan."""

        nonlocal restock_request_panel_key
        shopping, recovery_required, pokeball_required = plan
        wallet = _restock_wallet()
        item_details = tuple(f"{quantity}x {getattr(item, 'name', str(item))}" for item, quantity in shopping)
        key = (
            objective_id,
            wallet,
            recovery_required,
            pokeball_required,
            item_details,
            _restock_location(),
        )
        if key == restock_request_panel_key:
            return
        restock_request_panel_key = key
        required = tuple(
            category
            for enabled, category in (
                (recovery_required, "recovery items"),
                (pokeball_required, "Poké Balls"),
            )
            if enabled
        )
        cash_floor = _recovery_supply_policy().cash_floor
        print_restock_request(
            objective=objective_id,
            location=key[-1],
            wallet=wallet,
            cash_floor=cash_floor,
            required=required,
            items=item_details,
            reason=reason,
        )

    rom_script_wait_frames = 0
    while True:
        if not _rom_script_is_active():
            rom_script_wait_frames = 0
        # The clerk interaction hands control to the ROM's shop task. Check
        # this before rebuilding the broader Emerald observation so the
        # generic overworld navigator cannot press into an open menu.
        if _shop_main_menu_is_active():
            context.campaign_restock_phase = "shop_interaction"
            from modules.mart import get_mart_buyable_items

            try:
                buyable_items = get_mart_buyable_items()
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError, KeyError):
                # A single ROM handoff frame may not expose the catalog even
                # though the shop task is active. Wait for a coherent menu
                # observation instead of sending purchase inputs against an
                # unknown item list.
                yield
                continue
            plan = _baseline_shopping_plan(buyable_items=buyable_items)
            publish_restock_request(plan, reason="shop menu is open; validating the live purchase plan")
            purchased = yield from _purchase_shopping_plan(plan, objective_id=objective_id)
            context.campaign_restock_phase = "purchase_complete"
            yield from _leave_shop_menu()
            yield from _finish_shop_exit_dialogue()
            context.campaign_restock_phase = "mart_exit_complete"
            # Let the controller evaluate the post-restock readiness boundary
            # before another campaign task can claim the frame. It will mount
            # recovery when needed, then clear this transaction marker.
            context.campaign_restock_phase = "recovery_pending"
            if not purchased and any(plan[1:]):
                execution_cache.clear()
                source = None
                navigation = None
                # Re-enter the frame-local preflight below. It will either
                # fund the purchase once or keep the capability deferred;
                # returning here would make CampaignController remount the
                # same low-ball objective and reopen the Mart.
                continue
            return

        # The clerk installs a short-lived transition task before the main
        # Buy/Sell/Leave task appears.  Keep the navigation capability paused
        # across that handoff; invoking the overworld observer here can either
        # report an UNKNOWN state indefinitely or send a route input into the
        # newly opened shop UI.  The exact main-menu check above remains the
        # only branch that starts purchasing.
        if _shop_task_is_active():
            context.campaign_restock_phase = "shop_interaction"
            yield
            continue

        # A story scene can begin while the restock route is in flight. Let
        # the shared interaction executor finish it before the navigator sees
        # the next overworld observation; otherwise a mother/Running Shoes
        # dialogue leaves the route yielding forever with no dialogue input.
        if _scripted_interruption_is_actionable():
            yield from _finish_scripted_interruption()
            continue

        # ``SCRIPT_NATIVE_WAIT`` is intentionally classified as UNKNOWN by
        # the interaction classifier because it has no direct input action.
        # It is still ROM-owned, however.  Rebuilding a funding search here
        # can make recovery restock reclaim an active story boundary and can
        # expose a scripted trainer as a money target.  Release the temporary
        # restock owner and let the campaign story capability settle first.
        if _rom_script_is_active():
            # A script that has only just appeared may be the clerk's own greeting: for a few frames it is a message being drawn
            # (``SCRIPT_NATIVE_WAIT``, which has no input and is not "actionable") before it waits for A. Run 70 read that window as a
            # story script, released the restock at the clerk and left the greeting open for 662 s. Give it a bounded time to become
            # an actionable dialogue before calling it a story boundary.
            rom_script_wait_frames += 1
            if rom_script_wait_frames <= _ROM_SCRIPT_SETTLE_FRAMES:
                yield
                continue
            _defer_restock_on_current_map(
                objective_id,
                "ROM-owned story script is active; resume campaign interaction",
            )
            context.campaign_restock_phase = "campaign_resume"
            context.campaign_restock_owner = None
            context.message = "Restock deferred while the active story script settles; resuming campaign travel."
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_RESTOCK_DEFERRED: "
                    f"objective={objective_id!r} reason='active_rom_script' action='release_capability'"
                ),
                trace=True,
                prefix="CAMPAIGN_RESTOCK_DEFERRED",
            )
            return

        # Inventory can reach its targets while this capability is still
        # mounted (for example after another objective buys the same supplies
        # or after a recovery boundary refreshes the bag).  Do not start a new
        # route to the Mart for an empty transaction.  A required but wholly
        # unaffordable plan is also handled here, before navigation can reach
        # the clerk.  Otherwise the capability would open and close the same
        # menu on every controller refresh while the reserve stayed below its
        # threshold.
        if navigation is None:
            context.campaign_restock_phase = "traveling"
            try:
                plan = _baseline_shopping_plan()
            except AttributeError:
                # Lightweight capability callers can mount this generator
                # before an emulator-backed inventory cache exists. Defer the
                # preflight until the next observed frame in that case.
                plan = None
            if plan is not None and not plan[0]:
                publish_restock_request(plan, reason="reserve is below policy target; planning restock funding")
                if not any(plan[1:]):
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_SHOPPING_PLAN_SKIPPED: "
                            f"objective={objective_id!r} reason='inventory_at_policy_targets'"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_SHOPPING_PLAN_SKIPPED",
                    )
                    context.message = "No item restock is required; skipping the Poké Mart."
                    context.campaign_restock_phase = "campaign_resume"
                    return

                wallet = _restock_wallet()
                signature = (objective_id, wallet, plan[1], plan[2])
                if signature != deferred_signature:
                    waiting_for_payout_frames = 0
                    deferred_signature = signature
                    # Reuse the transaction diagnostic so the GUI and rich
                    # trace explain the exact unaffordable requirement.
                    yield from _purchase_shopping_plan(plan, objective_id=objective_id)
                    try:
                        yield from _earn_money_from_safe_trainer()
                    except RuntimeError as error:
                        # No safe payout is available, or the attempted
                        # trainer route did not complete. Release this
                        # capability so the campaign can continue toward the
                        # next route instead of standing forever in an
                        # ``earn_money`` subtask. The selector suppresses the
                        # same restock only on this map; a map transition can
                        # expose another fundable trainer and retry it.
                        _defer_restock_on_current_map(
                            objective_id,
                            (
                                "no reachable fundable undefeated trainer available"
                                if "No observed safe undefeated trainer" in str(error)
                                else "trainer funding route did not complete"
                            ),
                        )
                        diagnostic_print(
                            lambda: (
                                "CAMPAIGN_RESTOCK_DEFERRED: "
                                f"objective={objective_id!r} wallet={wallet!r} "
                                f"reason={str(error)!r} action='release_capability'"
                            ),
                            trace=True,
                            prefix="CAMPAIGN_RESTOCK_DEFERRED",
                        )
                        context.message = (
                            f"{context.message}\n"
                            "No reachable fundable trainer is available; resuming campaign travel."
                        )
                        context.campaign_status = CampaignStatus(
                            None,
                            None,
                            "Restock deferred; resuming campaign travel",
                        )
                        context.campaign_restock_phase = "campaign_resume"
                        return
                    context.campaign_restock_deferral = None
                    yield
                else:
                    # Do not repeatedly rescan the map or remount a funding
                    # route while the wallet and required categories are
                    # unchanged. The generator remains the objective owner,
                    # so an external payout is observed on the next frame.
                    waiting_for_payout_frames += 1
                    if waiting_for_payout_frames > _RESTOCK_PAYOUT_WAIT_FRAMES:
                        # Nothing is coming: a funding attempt that "succeeded" without moving the wallet (run 44 counted a garbage
                        # wallet read as a payout, then waited here until the controller's 180 s stall watchdog stopped the run).
                        # The restock is a preference: give it up on this map and let campaign travel resume.
                        _defer_restock_on_current_map(
                            objective_id, "no payout arrived while the restock waited for funds"
                        )
                        context.campaign_restock_phase = "campaign_resume"
                        context.campaign_restock_owner = None
                        context.message = "Restock deferred: no payout arrived; resuming campaign travel."
                        context.campaign_status = CampaignStatus(
                            None, None, "Restock deferred; resuming campaign travel"
                        )
                        return
                    yield
                continue

        # Once the clerk interaction has mounted tactical navigation, let it
        # advance before rebuilding the higher-level Emerald observation.
        if navigation is not None:
            context.campaign_restock_phase = "traveling"
            if still_watch is None:
                from .resource_runtime import _StillnessWatch

                still_watch = _StillnessWatch()
            try:
                next(navigation)
            except StopIteration:
                # Re-observe after a completed or invalidated local route so
                # the target can be reacquired from the current affordances.
                navigation = None
                still_watch = None
            except Exception as error:
                if not _release_restock_for_missing_route(objective_id, error):
                    raise
                return
            else:
                # A mounted route that no longer moves the player neither finishes nor raises (live run 30: the Mart walk stood
                # still in Petalburg Woods until the supervisor's controller stall). The restock is a preference: give it up on
                # this map and let campaign travel resume.
                still_watch.observe()
                if still_watch.stuck:
                    _release_restock_for_stuck_navigation(objective_id, still_watch)
                    return
            yield
            continue

        observation = _emerald_observation(False, objective_id)
        if observation.overworld is None:
            yield
            continue
        if source is None:
            source = _nearest_pokeball_source(observation.overworld.map_id)
            if source is None:
                raise RuntimeError("No Emerald Poké Ball purchase source is registered")
            semantic_target = _pokeball_source_target(source)
            execution_cache["pokeball_source"] = source.source_id
            execution_cache["pokeball_source_entrances"] = emerald_pokeball_source_entrances(source)
            _publish_navigation_intent(semantic_target, "Navigate to Poké Mart")
        else:
            semantic_target = _pokeball_source_target(source)
        if navigation is None:
            # Restocking is a temporary resource objective, but its travel
            # still crosses the campaign world. Keep undefeated trainer sight
            # lines out of that route unless a separate, explicit trainer
            # objective owns the exposure. Without this policy the
            # observation-driven navigator receives a bare ReachWarp and its
            # default TrainerMode.IGNORE lets a Mart route cross Billy before
            # a later Center-recovery path has a chance to enforce safety.
            navigation_policy = NavigationGoal(
                semantic_target,
                constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID),
                encounter_mode=EncounterMode.AVOID,
            )
            navigation = observation_driven_overworld_progression(
                interrupt=_scripted_interruption_is_actionable,
                semantic_target=semantic_target,
                execution_cache=execution_cache,
                objective_id=objective_id,
                navigation_policy=navigation_policy,
                initial_observation=observation.overworld,
                interruption_handler=_finish_scripted_interruption,
            )
        try:
            next(navigation)
        except StopIteration:
            # The semantic affordance may be absent for a transient frame;
            # reacquire it from the next observation instead of stranding the
            # capability or falling back to an unrelated exit.
            navigation = None
        except Exception as error:
            if not _release_restock_for_missing_route(objective_id, error):
                raise
            return
        yield


def _campaign_can_check_pc_supply(observation) -> bool:
    """Return whether the current frame can expose an item PC.

    Opportunistic medicine withdrawal is subordinate to campaign navigation.
    It may run on a controllable Pokémon Center map, or on a map that
    positively exposes an Emerald PC trigger.  Scripted transition frames and
    ordinary outdoor maps must pass through the campaign dispatcher instead of
    entering the recovery-only PC helper.
    """

    overworld = getattr(observation, "overworld", None)
    if overworld is None:
        return False
    if not getattr(observation, "controllable", False) or not getattr(overworld, "controllable", False):
        return False

    for trigger in getattr(overworld, "triggers", ()) or ():
        # A Center's PC is an object event; the PC in a player's room is a background event (a sign with a script).
        if getattr(trigger, "kind", None) not in ("object_interaction", "bg_script"):
            continue
        identity = getattr(trigger, "affordance_id", None) or getattr(trigger, "script_symbol", None) or ""
        if identity == "EventScript_PC" or identity.endswith("_EventScript_PC"):
            return True

    map_id = _canonical_map_id(getattr(overworld, "map_id", None))
    for source in emerald_healing_sources():
        approach = getattr(source, "center_pc_approach", None)
        if approach is not None and _canonical_map_id(approach[0][0]) == map_id:
            return True
    return False


# A script waiting for A or B that no dialogue state accounts for (the interaction classifier calls ``SCRIPT_NATIVE_WAIT`` UNKNOWN because it "has no
# direct input action") would otherwise hold the frame forever: the resume of run 61 stood at Roxanne's tile for 300 s on the trainer intro's last box
# (``WaitForAorBPress``, nothing printing, no draw task observed) and never pressed A, so the battle never began.
_NATIVE_AB_WAIT_RELEASE_AFTER_FRAMES = 90
# The same screen reads as SCRIPT_NATIVE_WAIT in the live run and FIELD_MESSAGE_INPUT_WAIT when replayed from the captured state.
_NATIVE_AB_WAIT_PHASES = frozenset({InteractionPhase.SCRIPT_NATIVE_WAIT, InteractionPhase.FIELD_MESSAGE_INPUT_WAIT})
_NATIVE_AB_WAIT_PRESS_EVERY_FRAMES = 30


def _native_ab_wait_unacted(observation) -> bool:
    """Whether the ROM is in a ``WaitForAorBPress`` script wait that the dialogue path is not already answering this frame."""

    if getattr(observation, "dialogue_actionable", False):
        return False
    try:
        interaction = observe_interaction()
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return False
    return (
        getattr(interaction, "game_state", None) is GameState.OVERWORLD
        and getattr(interaction, "interaction_phase", None) in _NATIVE_AB_WAIT_PHASES
        and getattr(interaction, "native_function", None) == "WaitForAorBPress"
    )


def _release_stuck_native_ab_wait(frames_waiting: int) -> bool:
    """Press A when the ROM has waited for A/B for ``_NATIVE_AB_WAIT_RELEASE_AFTER_FRAMES`` with nothing else acting on it. Returns whether A was pressed."""

    if frames_waiting < _NATIVE_AB_WAIT_RELEASE_AFTER_FRAMES or frames_waiting % _NATIVE_AB_WAIT_PRESS_EVERY_FRAMES:
        return False
    try:
        interaction = observe_interaction()
        if (
            getattr(interaction, "game_state", None) is not GameState.OVERWORLD
            or getattr(interaction, "interaction_phase", None) not in _NATIVE_AB_WAIT_PHASES
            or getattr(interaction, "native_function", None) != "WaitForAorBPress"
        ):
            return False
        press = getattr(context.emulator, "press_button_fresh", None) or context.emulator.press_button
        press("A")
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return False
    if (
        frames_waiting == _NATIVE_AB_WAIT_RELEASE_AFTER_FRAMES
        or frames_waiting % (_NATIVE_AB_WAIT_RELEASE_AFTER_FRAMES * 10) == 0
    ):
        print_always(
            lambda: (
                "CAMPAIGN_NATIVE_WAIT_RELEASE: the ROM has waited for A or B "
                f"{frames_waiting} frames with no dialogue state acting on it; pressing A "
                f"map={getattr(getattr(context, 'last_map', None), 'value', None)!r} "
                f"script_function={getattr(interaction, 'script_function', None)!r}"
            )
        )
    return True


def observation_driven_emerald_campaign(objective_id: str | None = None) -> Iterator[object]:
    """Execute at most one bounded action, then yield for fresh perception."""
    field_message_lifecycle_active = False
    last_stable_map_id = None
    pc_supply_checked_map = None

    def higher_priority_actionable() -> bool:
        """Check whether a non-movement action currently owns the frame."""

        # Navigation only needs the interaction classifier here. Rebuilding
        # the full Emerald observation would repeat map metadata, runtime
        # object, and trigger perception twice around every navigation step.
        return _scripted_interruption_is_actionable()

    resolved_player_initialization: StartGameInitialization | None = None
    session_id = getattr(getattr(context, "nuzlocke_runtime", None), "session_id", None)
    rng = random.Random(session_id)
    clock_target_time = None
    tactical_execution_cache: dict = {}
    handoff = getattr(context, "campaign_continuation_route", None)
    if isinstance(handoff, tuple) and len(handoff) == 2 and handoff[0] == objective_id:
        tactical_execution_cache["continuation_route"] = handoff[1]
        context.campaign_continuation_route = None
    resolved_starter = None
    pending_starter_signature = None
    pending_starter_quiet_frames = 0
    pending_nickname_confirmation = None
    pending_nickname_quiet_frames = 0
    pending_go_see_rival_confirmation = None
    pending_go_see_rival_quiet_frames = 0
    pending_dialogue = False
    pending_dialogue_quiet_frames = 0
    post_clock_dialogue_reset_done = False
    pending_menu_signature = None
    pending_menu_action = None
    awaiting_nickname_screen = False
    nickname = None
    nickname_input = None
    player_name_input = None
    if objective_id == "obtain_starter":
        configured = configured_emerald_starter()
        resolved_starter = resolve_emerald_starter(configured, rng)
    if objective_id == "set_wall_clock":
        clock_target_time = _emerald_clock_time(_clock_time_mode(), rng=rng)
    registered_capability = emerald_capability_definition(objective_id) if objective_id is not None else None
    navigation_policy = getattr(registered_capability, "readiness_goal", None)
    native_ab_wait_frames = 0
    while True:
        observation = _emerald_observation(field_message_lifecycle_active, objective_id)
        if _native_ab_wait_unacted(observation):
            native_ab_wait_frames += 1
            _release_stuck_native_ab_wait(native_ab_wait_frames)
        else:
            native_ab_wait_frames = 0
        # A field-message lifecycle belongs to the map/script that created
        # it. Do not carry the pre-warp printer state into the first stable
        # frame on the destination map; doing so makes the destination's
        # first dialogue intermittently look like a stale transition.
        if (
            observation.map_id is not None
            and last_stable_map_id is not None
            and observation.map_id != last_stable_map_id
        ):
            field_message_lifecycle_active = False
            observation = _emerald_observation(False, objective_id)
        if observation.map_id is not None:
            last_stable_map_id = observation.map_id
        field_message_lifecycle_active = observation.dialogue_lifecycle_active
        observed_semantic_target = getattr(observation, "semantic_target", None)
        if navigation_policy is None and observed_semantic_target is not None:
            # Campaign travel should prefer trainer-free paths, but it must be
            # able to proceed when the map topology leaves no such path. The
            # recovery planner supplies its own strict policy and therefore
            # keeps the default hard safety boundary. The introductory rival
            # is different: the ROM-owned scene is itself a mandatory trainer
            # checkpoint. Readiness has already prepared that checkpoint
            # before this capability is mounted, so allow the navigator to
            # use its explicit forced-exposure fallback if the only route to
            # the guarded scene ends on the rival's activation tile.
            navigation_policy = NavigationGoal(
                observed_semantic_target,
                constraints=GoalConstraints(
                    trainer_mode=TrainerMode.AVOID,
                    allow_forced_trainer_exposure=objective_id == "complete_intro_rival",
                    # The objective's own battle is the one trainer this route may reach; every other trainer stays
                    # a hard hazard until readiness has prepared for it and it is engaged deliberately.
                    allow_trainer_ids=(
                        frozenset(getattr(context, "campaign_objective_trainer_ids", ()) or ())
                        if getattr(context, "campaign_mandatory_battle_objective", None) == objective_id
                        else frozenset()
                    ),
                ),
            )
        if (
            objective_id == "complete_intro_rival"
            and dict(observation.campaign_facts).get("intro_rival_battle_complete") is True
        ):
            # The ROM has closed the objective. Release this capability
            # immediately so CampaignController can select the next frontier
            # even if the final object-removal frame still carries the old
            # Route 103 semantic target.
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_CAPABILITY_BOUNDARY: "
                    f"frame={getattr(context, 'frame', None)!r} "
                    "objective='complete_intro_rival' "
                    "reason='authoritative_completion_observed'"
                ),
                trace=True,
            )
            return
        if (
            objective_id == "receive_pokedex"
            and dict(observation.campaign_facts).get("pokedex_received") is True
            and dict(observation.campaign_facts).get("pokeballs_ready") is True
            and not (
                len(getattr(observation, "native_task_state", ()) or ()) >= 3
                and getattr(observation, "native_task_state", (None, None, None))[2] is True
            )
        ):
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_CAPABILITY_BOUNDARY: "
                    f"frame={getattr(context, 'frame', None)!r} "
                    "objective='receive_pokedex' "
                    "reason='birch_lab_handoff_complete'"
                ),
                trace=True,
            )
            return
        if (
            objective_id == "complete_petalburg_wally"
            and dict(observation.campaign_facts).get("petalburg_wally_scene_complete") is True
        ):
            # The ROM has closed Wally's tutorial. Release the capability
            # before another generic interaction/navigation pass can select
            # Norman's already-completed interaction again.
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_CAPABILITY_BOUNDARY: "
                    f"frame={getattr(context, 'frame', None)!r} "
                    "objective='complete_petalburg_wally' "
                    "reason='authoritative_completion_observed'"
                ),
                trace=True,
            )
            # This capability reads the ROM-owned completion fact directly.
            # The runtime campaign projection can publish it one frame later;
            # CampaignController uses this latch to fence the old script owner
            # until that projection catches up.
            context.campaign_capability_completion_latch = objective_id
            return
        # A stored Potion is useful before the first battle. Reuse the same
        # observation-driven PC helper used by recovery when campaign travel
        # reaches a usable item PC, without creating a medicine-only detour.
        if (
            observation.overworld is not None
            and getattr(observation.overworld, "map_id", None) is not None
            and getattr(observation.overworld, "player_coordinates", None) is not None
            and observation.game_state is GameState.OVERWORLD
            and not observation.dialogue_actionable
            and _campaign_can_check_pc_supply(observation)
            and observation.map_id != pc_supply_checked_map
        ):
            from .resource_runtime import (
                _is_bedroom_pc_trigger,
                _withdraw_pc_healing_item_at_current_location,
                withdraw_bedroom_pc_medicine,
            )

            diagnostic_print(
                lambda: (
                    "CAMPAIGN_HEALING_SUPPLY: action='check' " f"objective={objective_id!r} map={observation.map_id!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_HEALING_SUPPLY",
            )
            if any(_is_bedroom_pc_trigger(trigger) for trigger in getattr(observation.overworld, "triggers", ()) or ()):
                yield from withdraw_bedroom_pc_medicine()  # the starting Potion; a failure there is logged, never fatal
            else:
                yield from _withdraw_pc_healing_item_at_current_location()
            pc_supply_checked_map = observation.map_id
            continue
        action = choose_emerald_observation_action(observation)
        diagnostic_print(
            lambda: (
                "EMERALD_CAMPAIGN_DECISION: "
                f"frame={getattr(context, 'frame', None)!r} objective={objective_id!r} "
                f"action={action.name!r} game_state={observation.game_state!r} "
                f"dialogue_actionable={observation.dialogue_actionable!r} "
                f"dialogue_lifecycle={observation.dialogue_lifecycle_active!r} "
                f"script={observation.native_task_state!r} tasks={observation.startup_tasks!r}"
            ),
            trace=True,
        )
        # The pure dispatcher cannot own session RNG. Resolve Random once per
        # mounted capability, then apply that stable choice to the observed
        # starter menu instead of waiting forever on the literal setting.
        starter = observation.starter_selection
        if (
            objective_id == "obtain_starter"
            and starter is not None
            and starter.phase is EmeraldStarterSelectionPhase.CHOOSING
            and starter.input_ready
            and resolved_starter is not None
        ):
            target_index = starter.choices.index(resolved_starter)
            if starter.selected_index < target_index:
                action = EmeraldCampaignAction.MOVE_STARTER_RIGHT
            elif starter.selected_index > target_index:
                action = EmeraldCampaignAction.MOVE_STARTER_LEFT
            else:
                action = EmeraldCampaignAction.CHOOSE_STARTER
        # A clock interaction starts a new ROM-owned dialogue lifecycle.  Do
        # not carry the previous field-message debounce state across that
        # boundary or the first clock prompt will be suppressed forever.
        if action is EmeraldCampaignAction.INTERACT_CLOCK or observation.clock_interaction is not None:
            pending_dialogue = False
            pending_dialogue_quiet_frames = 0
            post_clock_dialogue_reset_done = False
        elif (
            objective_id == "set_wall_clock"
            and observation.semantic_target is not None
            and observation.overworld is not None
            and observation.semantic_target.target_map == getattr(observation.overworld, "map_id", None)
            and _observed_interaction_goal(observation.overworld, observation.semantic_target) is not None
        ):
            # The generic observed-overworld interaction can activate the
            # clock affordance. Treat that as the start of a new dialogue
            # lifecycle too.
            pending_dialogue = False
            pending_dialogue_quiet_frames = 0
            post_clock_dialogue_reset_done = False
        elif (
            objective_id == "set_wall_clock"
            and action is EmeraldCampaignAction.ADVANCE_DIALOGUE
            and pending_dialogue
            and observation.map_id is None
            and not post_clock_dialogue_reset_done
        ):
            # The clock's ROM script temporarily removes the map projection
            # before exposing its first field prompt. This is a new dialogue
            # lifecycle even though the previous field message debounce flag
            # is still set.
            pending_dialogue = False
            pending_dialogue_quiet_frames = 0
            post_clock_dialogue_reset_done = True
        if objective_id == "set_wall_clock":
            diagnostic_print(
                lambda: (
                    "EMERALD_CLOCK_DECISION: "
                    f"frame={getattr(context, 'frame', None)!r} action={action.name!r} "
                    f"map={observation.map_id!r} coordinates={observation.coordinates!r} "
                    f"clock_target={observation.clock_target!r} facing="
                    f"{getattr(observation.overworld, 'facing', None)!r} "
                    f"clock_interaction={observation.clock_interaction!r} "
                    f"dialogue_actionable={observation.dialogue_actionable!r} "
                    f"dialogue_lifecycle={observation.dialogue_lifecycle_active!r} "
                    f"wall_clock_fact={dict(observation.campaign_facts).get('wall_clock_set')!r}"
                ),
                trace=True,
            )
        if not observation.dialogue_actionable:
            pending_dialogue = False
            pending_dialogue_quiet_frames = 0
        elif action is EmeraldCampaignAction.ADVANCE_DIALOGUE and pending_dialogue:
            # Normally the ROM changes the printer/task state after the fresh
            # edge.  Some Birch messages keep the same actionable observation
            # for several frames, however; permanently suppressing input here
            # strands the script.  Give the handoff two neutral frames, then
            # retry from the current observation if the ROM still wants A.
            if pending_dialogue_quiet_frames < 2:
                pending_dialogue_quiet_frames += 1
                action = EmeraldCampaignAction.WAIT
            else:
                pending_dialogue = False
                pending_dialogue_quiet_frames = 0
        if objective_id == "set_wall_clock":
            diagnostic_print(
                lambda: (
                    "EMERALD_CLOCK_DISPATCH: "
                    f"frame={getattr(context, 'frame', None)!r} action={action.name!r} "
                    f"pending_dialogue={pending_dialogue!r} "
                    f"dialogue_actionable={observation.dialogue_actionable!r}"
                ),
                trace=True,
            )

        menu_actions = {
            EmeraldCampaignAction.ENTER_OPTIONS,
            EmeraldCampaignAction.ADVANCE_TEXT_SPEED,
            EmeraldCampaignAction.ADVANCE_BATTLE_STYLE,
            EmeraldCampaignAction.EXIT_OPTIONS,
            EmeraldCampaignAction.START_NEW_GAME,
        }
        menu_signature = (
            observation.ui_mode,
            tuple(observation.campaign_facts),
            getattr(observation.menu, "cursor", None),
            repr(observation.menu),
        )
        if action in menu_actions:
            if pending_menu_signature == menu_signature and pending_menu_action is action:
                action = EmeraldCampaignAction.WAIT
            else:
                pending_menu_signature = None
                pending_menu_action = None
        else:
            pending_menu_signature = None
            pending_menu_action = None
        if observation.naming is not None:
            awaiting_nickname_screen = False
        elif awaiting_nickname_screen and observation.confirmation is None:
            # The accepted prompt transfers ownership to DoNamingScreen
            # asynchronously. Do not let an empty transition frame fall back
            # to overworld campaign navigation.
            action = EmeraldCampaignAction.WAIT
        starter = observation.starter_selection
        if (
            starter is not None
            and resolved_starter is not None
            and starter.phase is EmeraldStarterSelectionPhase.CHOOSING
        ):
            target_index = starter.choices.index(resolved_starter)
            if starter.selected_index < target_index:
                action = EmeraldCampaignAction.MOVE_STARTER_RIGHT
            elif starter.selected_index > target_index:
                action = EmeraldCampaignAction.MOVE_STARTER_LEFT
            else:
                action = EmeraldCampaignAction.CHOOSE_STARTER
        starter_signature = None if starter is None else (starter.phase, starter.selected_index, starter.input_ready)
        if starter_signature != pending_starter_signature:
            pending_starter_signature = None
            pending_starter_quiet_frames = 0
        if (
            action
            in {
                EmeraldCampaignAction.MOVE_STARTER_LEFT,
                EmeraldCampaignAction.MOVE_STARTER_RIGHT,
                EmeraldCampaignAction.CHOOSE_STARTER,
                EmeraldCampaignAction.CONFIRM_STARTER,
            }
            and pending_starter_signature == starter_signature
        ):
            if pending_starter_quiet_frames < 2:
                pending_starter_quiet_frames += 1
                action = EmeraldCampaignAction.WAIT
            else:
                # A fresh pulse can be dropped while Emerald hands the task
                # from animation to input. Retry only after two quiet frames.
                pending_starter_signature = None
                pending_starter_quiet_frames = 0

        nickname_confirmation_signature = None
        if (
            observation.confirmation is not None
            and observation.confirmation.context is EmeraldConfirmationContext.POKEMON_NICKNAME
        ):
            nickname_confirmation_signature = (
                observation.confirmation.task_name,
                observation.confirmation.selected,
                observation.confirmation.input_ready,
            )
        if nickname_confirmation_signature != pending_nickname_confirmation:
            pending_nickname_confirmation = None
            pending_nickname_quiet_frames = 0
        if (
            nickname_confirmation_signature is not None
            and action
            in {
                EmeraldCampaignAction.MOVE_CONFIRMATION_TO_YES,
                EmeraldCampaignAction.CHOOSE_POKEMON_NICKNAME,
            }
            and pending_nickname_confirmation == nickname_confirmation_signature
        ):
            if pending_nickname_quiet_frames < 2:
                pending_nickname_quiet_frames += 1
                action = EmeraldCampaignAction.WAIT
            else:
                # The first pulse can be dropped during the yes/no task's
                # input handoff. Retry only after two unchanged observations.
                pending_nickname_confirmation = None
                pending_nickname_quiet_frames = 0

        go_see_rival_signature = None
        if (
            observation.confirmation is not None
            and observation.confirmation.context is EmeraldConfirmationContext.GO_SEE_RIVAL
        ):
            go_see_rival_signature = (
                observation.confirmation.task_name,
                observation.confirmation.selected,
                observation.confirmation.input_ready,
                observation.confirmation.script_identity,
            )
        if go_see_rival_signature != pending_go_see_rival_confirmation:
            pending_go_see_rival_confirmation = None
            pending_go_see_rival_quiet_frames = 0
        if (
            go_see_rival_signature is not None
            and action
            in {
                EmeraldCampaignAction.MOVE_CONFIRMATION_TO_YES,
                EmeraldCampaignAction.CONFIRM_GO_SEE_RIVAL,
            }
            and pending_go_see_rival_confirmation == go_see_rival_signature
        ):
            if pending_go_see_rival_quiet_frames < 2:
                pending_go_see_rival_quiet_frames += 1
                action = EmeraldCampaignAction.WAIT
            else:
                pending_go_see_rival_confirmation = None
                pending_go_see_rival_quiet_frames = 0

        issued = False
        if action is EmeraldCampaignAction.ADVANCE_TITLE:
            context.emulator.press_button("A")
            issued = True
        elif action is EmeraldCampaignAction.ENTER_OPTIONS:
            button = _menu_button(observation, action)
            if button is not None:
                context.emulator.press_button(button)
                issued = True
        elif action is EmeraldCampaignAction.ADVANCE_TEXT_SPEED:
            button = _menu_button(observation, action)
            if button is not None:
                context.emulator.press_button(button)
                issued = True
        elif action is EmeraldCampaignAction.ADVANCE_BATTLE_STYLE:
            button = _menu_button(observation, action)
            if button is not None:
                context.emulator.press_button(button)
                issued = True
        elif action is EmeraldCampaignAction.EXIT_OPTIONS:
            button = _menu_button(observation, action)
            if button is not None:
                context.emulator.press_button(button)
                issued = True
        elif action is EmeraldCampaignAction.START_NEW_GAME:
            button = _menu_button(observation, action)
            if button is not None:
                context.emulator.press_button(button)
                issued = True
        elif action is EmeraldCampaignAction.ADVANCE_DIALOGUE:
            # The executor owns the same-frame dialogue observation.  Passing
            # only the lifecycle keeps this boundary compatible with the
            # legacy helper contract and avoids making a stale dispatcher
            # decision authoritative at execution time.
            yield from _advance_scripted_input(field_message_lifecycle_active)
            pending_dialogue = True
            pending_dialogue_quiet_frames = 0
            issued = True
        elif action is EmeraldCampaignAction.ENTER_NAME:
            if observation.naming is None or observation.naming.target is not EmeraldNamingTarget.PLAYER_NAME:
                yield
                continue
            if resolved_player_initialization is None:
                resolved_player_initialization = _resolve_player_campaign_initialization(rng)
            if player_name_input is None:
                player_name_input = type_in_naming_screen(resolved_player_initialization.name)
            try:
                next(player_name_input)
            except StopIteration:
                player_name_input = None
            yield
            continue
        elif action is EmeraldCampaignAction.CHOOSE_GENDER:
            if resolved_player_initialization is None:
                resolved_player_initialization = _resolve_player_campaign_initialization(rng)
            yield from _gender_input(resolved_player_initialization.gender.value)
            issued = True
        elif action is EmeraldCampaignAction.ADVANCE_NAME_PROMPT:
            yield from _advance_name_prompt()
            issued = True
        elif action is EmeraldCampaignAction.MOVE_CONFIRMATION_TO_YES:
            confirmation = observation.confirmation
            if (
                confirmation is None
                or not confirmation.input_ready
                or confirmation.selected is not EmeraldConfirmationChoice.NO
            ):
                yield
                continue
            _press_confirmation_button("Up")
            if confirmation.context is EmeraldConfirmationContext.POKEMON_NICKNAME:
                pending_nickname_confirmation = nickname_confirmation_signature
            elif confirmation.context is EmeraldConfirmationContext.GO_SEE_RIVAL:
                pending_go_see_rival_confirmation = go_see_rival_signature
                pending_go_see_rival_quiet_frames = 0
            issued = True
        elif action is EmeraldCampaignAction.CONFIRM_PLAYER_NAME:
            confirmation = observation.confirmation
            if (
                confirmation is None
                or not confirmation.input_ready
                or confirmation.selected is not EmeraldConfirmationChoice.YES
            ):
                yield
                continue
            _press_confirmation_button("A")
            issued = True
        elif action is EmeraldCampaignAction.CHOOSE_POKEMON_NICKNAME:
            confirmation = observation.confirmation
            if (
                confirmation is None
                or confirmation.context is not EmeraldConfirmationContext.POKEMON_NICKNAME
                or not confirmation.input_ready
                or confirmation.selected is not EmeraldConfirmationChoice.YES
            ):
                yield
                continue
            _press_confirmation_button("A")
            pending_nickname_confirmation = nickname_confirmation_signature
            pending_nickname_quiet_frames = 0
            awaiting_nickname_screen = True
            issued = True
        elif action is EmeraldCampaignAction.CONFIRM_GO_SEE_RIVAL:
            confirmation = observation.confirmation
            if (
                confirmation is None
                or confirmation.context is not EmeraldConfirmationContext.GO_SEE_RIVAL
                or not confirmation.input_ready
                or confirmation.selected is not EmeraldConfirmationChoice.YES
            ):
                yield
                continue
            _press_confirmation_button("A")
            pending_go_see_rival_confirmation = go_see_rival_signature
            pending_go_see_rival_quiet_frames = 0
            issued = True
        elif action is EmeraldCampaignAction.ENTER_POKEMON_NICKNAME:
            naming = observation.naming
            if naming is None or not naming.keyboard_ready or naming.species_name is None:
                diagnostic_print(
                    lambda: (
                        "EMERALD_NAMING_ACTION: action='ENTER_POKEMON_NICKNAME' " f"result='WAIT' naming={naming!r}"
                    ),
                    trace=True,
                )
                yield
                continue
            if nickname is None:
                nickname = generate_pokemon_nickname(naming.species_name, naming.pokemon_gender)
                diagnostic_print(
                    lambda: (
                        "EMERALD_NAMING_ACTION: action='ENTER_POKEMON_NICKNAME' "
                        f"result='GENERATED' nickname={nickname!r} species={naming.species_name!r} "
                        f"gender={naming.pokemon_gender!r}"
                    ),
                    trace=True,
                )
            if nickname_input is None:
                nickname_input = type_in_naming_screen(nickname, max_length=POKEMON_NICKNAME_MAX_LENGTH)
                diagnostic_print(
                    lambda: "EMERALD_NAMING_ACTION: action='ENTER_POKEMON_NICKNAME' result='KEYBOARD_STARTED'",
                    trace=True,
                )
            try:
                next(nickname_input)
            except StopIteration:
                nickname_input = None
            yield
            continue
        elif action is EmeraldCampaignAction.FACE_CLOCK:
            context.emulator.press_button(observation.clock_target[1])
            issued = True
        elif action is EmeraldCampaignAction.INTERACT_CLOCK:
            # The clock script immediately opens a field message.  Use a
            # fresh edge here so the interaction A cannot be carried across
            # the script handoff and consume the first dialogue advance.
            press_button_fresh = getattr(context.emulator, "press_button_fresh", None)
            if callable(press_button_fresh):
                context.emulator.press_button_fresh("A")
            else:
                context.emulator.press_button("A")
            diagnostic_print(
                lambda: (
                    "EMERALD_CLOCK_INPUT: "
                    f"frame={getattr(context, 'frame', None)!r} action='INTERACT_CLOCK' "
                    "button='A' fresh=True emitted=True"
                ),
                trace=True,
            )
            issued = True
        elif action is EmeraldCampaignAction.NAVIGATE_TO_CLOCK:
            target = observation.clock_target
            if target is None or observation.map_id is None:
                yield
                continue
            loop = AgentControlLoop(
                lambda: observe_agent(goal=ReachLocation((observation.map_id, target[0]))),
                goal=ReachLocation((observation.map_id, target[0])),
            ).run()
            try:
                next(loop)
            except StopIteration:
                pass
            yield
            continue
        elif action is EmeraldCampaignAction.ADVANCE_CLOCK:
            interaction = observation.clock_interaction
            if interaction is None or clock_target_time is None:
                yield
                continue
            if len(interaction) >= 5:
                _, hand_angle, current_hour, current_minute, _ = interaction
            else:
                _, current_hour, current_minute = interaction
                hand_angle = 0
            if hand_angle is None or hand_angle % 6:
                yield
                continue
            if (current_hour, current_minute) == clock_target_time:
                context.emulator.press_button("A")
                clock_button = "A"
            else:
                clock_button = _clock_input_direction(
                    current_hour,
                    current_minute,
                    clock_target_time[0],
                    clock_target_time[1],
                )
                context.emulator.press_button(clock_button)
            diagnostic_print(
                lambda: (
                    "EMERALD_CLOCK_INPUT: "
                    f"frame={getattr(context, 'frame', None)!r} action='ADVANCE_CLOCK' "
                    f"button={clock_button!r} interaction={interaction!r} emitted=True"
                ),
                trace=True,
            )
            issued = True
        elif action is EmeraldCampaignAction.CONFIRM_CLOCK:
            interaction = observation.clock_interaction
            cursor = interaction[4] if interaction is not None and len(interaction) > 4 else None
            # Emerald opens this confirmation on NO (cursor 1). The cursor is
            # observed from the current task; no "prepared" flag is retained.
            context.emulator.press_button("Up" if cursor == 1 else "A")
            issued = True
        elif action in {
            EmeraldCampaignAction.MOVE_STARTER_LEFT,
            EmeraldCampaignAction.MOVE_STARTER_RIGHT,
            EmeraldCampaignAction.CHOOSE_STARTER,
            EmeraldCampaignAction.CONFIRM_STARTER,
        }:
            starter = observation.starter_selection
            if starter is None or not starter.input_ready:
                yield
                continue
            button = {
                EmeraldCampaignAction.MOVE_STARTER_LEFT: "Left",
                EmeraldCampaignAction.MOVE_STARTER_RIGHT: "Right",
                EmeraldCampaignAction.CHOOSE_STARTER: "A",
                EmeraldCampaignAction.CONFIRM_STARTER: "A",
            }[action]
            context.emulator.press_button(button)
            pending_starter_signature = starter_signature
            pending_starter_quiet_frames = 0
            issued = True
        elif action is EmeraldCampaignAction.ADVANCE_OBSERVED_OVERWORLD:
            # Tactical navigation owns the single-input/re-observation
            # transaction.  Campaign facts remain outside this loop and are
            # re-evaluated by CampaignController on the next frame.
            # The target is read again from the same current observation that
            # selected this action; no route is retained across frames.
            try:
                next(
                    observation_driven_overworld_progression(
                        higher_priority_actionable,
                        observation.semantic_target,
                        tactical_execution_cache,
                        objective_id,
                        navigation_policy,
                        (
                            dict(observation.campaign_facts).get("intro_rival_battle_complete")
                            if objective_id == "complete_intro_rival"
                            else (
                                (
                                    dict(observation.campaign_facts).get("pokedex_received") is True
                                    and dict(observation.campaign_facts).get("pokeballs_ready") is True
                                )
                                if objective_id == "receive_pokedex"
                                else (
                                    dict(observation.campaign_facts).get("petalburg_wally_scene_complete") is True
                                    if objective_id == "complete_petalburg_wally"
                                    else None
                                )
                            )
                        ),
                        observation.overworld,
                    )
                )
            except StopIteration:
                # A current-map semantic target with no observed affordance
                # is a capability boundary, not a successful input step.
                # Let the controller re-observe ROM facts before deciding
                # whether the objective advanced or needs a fresh mount.
                return
            yield
            continue
        else:
            yield
            continue

        if issued and action in menu_actions:
            pending_menu_signature = menu_signature
            pending_menu_action = action
        yield


def emerald_campaign_capability(objective_id: str) -> Iterator[object]:
    """Mount the observation-driven capability for an Emerald objective.

    Every objective intentionally shares a re-observing loop: a new generator
    can begin at any currently observable title/menu/dialogue/overworld state.
    """

    if objective_id == "restock_pokeballs":
        yield from execute_pokeball_restock()
        return
    if objective_id == "restock_recovery_items":
        yield from execute_pokeball_restock(objective_id="restock_recovery_items")
        return

    # Campaign objectives are executed by a current-observation loop. The
    # legacy opening state machine remains available for its direct callers,
    # but is no longer mounted by CampaignProgression.
    # Every Emerald campaign objective uses the same frame-local executor.
    # The objective identifies the incomplete fact and supplies only policy
    # context; it never selects an opening phase or route.
    yield from observation_driven_emerald_campaign(objective_id)


__all__ = [
    "EmeraldCampaignAction",
    "EmeraldCampaignObservation",
    "EmeraldObservation",
    "choose_emerald_campaign_action",
    "choose_emerald_observation_action",
    "emerald_campaign_capability",
]
