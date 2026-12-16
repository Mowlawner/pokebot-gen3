"""Autonomous execution of the small ordered Emerald campaign."""

from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
import hashlib
import inspect
import time
from typing import Generator
import traceback

from modules import search_telemetry
from modules import game_clock
from modules.context import context
from modules.agent_control import navigation_background_search_active, notify_battle_ended
from modules.map_formatting import format_location
from modules.console import (
    diagnostic_print,
    print_always,
    print_navigation_cancellation,
    print_recovery_destinations,
    print_recovery_handoff,
    print_recovery_request,
)
from modules.nuzlocke.healing_necessity import healing_necessity
from modules.nuzlocke.log_once import log_once
from modules.nuzlocke.campaign_controller import CampaignController, runtime_campaign_state, trainer_engagement_declined
from modules.nuzlocke.campaign_objectives import campaign_planning_signature, plan_campaign
from modules.nuzlocke.campaign_state import FactStatus
from modules.nuzlocke.campaign_status import CampaignStatus

from ._interface import BattleAction, BotMode
from modules.nuzlocke.resource_policy import (
    DuplicateEncounterPolicy,
    PartyResource,
    ResourceObservationStatus,
    ResourceDecision,
    ResourceSnapshot,
    RouteRecovery,
    WildBattleIntent,
    WildBattlePolicyInput,
    assess_wild_encounter,
    choose_wild_battle_intent,
)
from modules.nuzlocke.resource_runtime import (
    execute_campaign_recovery,
    execute_planned_recovery,
    execute_whiteout_continuation,
    RunLostError,
    observe_resource_snapshot,
    observe_route_recovery,
    plan_route_recovery,
    prepare_route_recovery,
)
from modules.nuzlocke.game_data import healing_sources_for_map
from modules.nuzlocke.level_cap import evaluate_battle_entry
from modules.modes._interface import BotModeError
from modules.nuzlocke.readiness_diagnostics import (
    Availability,
    CampaignReadinessPolicy,
    ReadinessObservationScheduler,
    build_progression_readiness_diagnostic,
)
from modules.battle_readiness import (
    BattleReadiness,
    BattleReadinessStatus,
    established_search_probability,
)
from modules.nuzlocke.snapshots import get_nuzlocke_snapshot
from modules.nuzlocke.identity import PokemonIdentity
from modules.overworld import (
    perceive_overworld,
    OverworldObservationResult,
    publish_shared_overworld_observation,
    prewarm_static_map_observation,
    static_trainer_observations,
    trainer_hazard_locations,
)
from modules.interaction_state import InteractionPhase, observe_interaction
from modules.player import get_player_avatar, get_player_location, player_avatar_is_controllable
from modules.memory import GameState, get_game_state
from modules.pokemon_party import get_party
from modules.pokemon import get_species_by_index
from modules.goals import (
    ActivateTrigger,
    EncounterMode,
    EngageTrainer,
    GoalConstraints,
    NavigationGoal,
    ReachLocation,
    ReachWarp,
    SemanticTarget,
    TrainerMode,
)
from modules.navigation import (
    NavigationWorld,
    RouteCostAnalyzer,
    RouteAnalysis,
    TrainerAvoidability,
    TrainerRouteRisk,
)
from modules.stutter_trace import suppress_background_instrumentation
from modules.world_navigation import (
    PlanningRoutePending,
    get_world_map_graph,
    planning_pass,
    planning_pass_mode,
    planning_tables_ready,
)
from modules.modes.util.map import pokemon_center_candidates
from modules.battle_strategies.nuzlocke_level_balancing import (
    EmeraldIntroRivalBattleStrategy,
    NuzlockeCaptureStrategy,
    NuzlockeLevelBalancingBattleStrategy,
    NuzlockeRunAwayStrategy,
    RoxanneBattleStrategy,
)
from modules.battle_strategies._interface import BattleStrategy
from modules.battle_state import BattleOutcome, BattleType, get_battle_state, get_battle_type
from modules.modes.util.lead_rotation import ensure_campaign_field_lead
from modules.nuzlocke.field_lead import build_campaign_field_lead_context
from modules.nuzlocke.healing_benefit import (
    PERMISSIVE_DIFFICULTY,
    damaging_pp,
    heal_benefit,
    supplies_from_pokemon,
    supplies_from_resources,
)
from modules.trainer_identity import canonical_trainer_id, parse_trainer_affordance, trainer_ids_match, TrainerKeyedDict
from modules.trainer_checkpoints import (
    KNOWN_TRAINER_CHECKPOINTS,
    merge_trainer_checkpoints,
    objective_owned_checkpoints,
    trainer_checkpoint_identity,
    trainer_checkpoint_for_battle,
    trainer_checkpoint_for_route_risk,
    trainer_checkpoint_for_source,
    trainer_checkpoint_for_id,
    trainer_checkpoints_for_map,
    trainer_checkpoints_for_overworld,
)
from modules.nuzlocke.trainer_preparation import build_exp_budget, projected_trainer_experience
from modules.trainer_readiness import assess_live_trainer_checkpoint, live_storage_readiness_members

_RECOVERY_ROUTE_ANALYSIS_MAX_EXPANSIONS = 4000
# Recovery is a safety action.  It may spend longer composing a known Center
# route than speculative route analysis, but it still remains cancellable and
# bounded by the background planner.
_RECOVERY_ROUTE_SEARCH_TIMEOUT_SECONDS = 15.0
# A recovery search in which EVERY destination failed is not a timeout, so it used to be kept for as long as the player stayed on the same
# tile. Run 56 searched once, 68 frames after a battle ended with the avatar not yet controllable, got "No legal route" for both Centers (the
# static planner finds Petalburg from the same tile in every mode) and then idled 16,000 frames on the cached failure. Re-prepare from a fresh
# observation a bounded number of times, waiting a little longer each time.
_RECOVERY_FAILED_RETRIES = 3
_RECOVERY_FAILED_RETRY_SECONDS = 2.0
# An opportunistic (non-critical) recovery route is advisory: how far the Center is hardly changes with one step. It is not searched again from every tile
# of a walk (run 221001: eleven 0.6 s searches in 440 frames, 4-18 fps); a result younger than this, on the same map, answers instead.
_RECOVERY_REUSE_SECONDS = 3.0
_RECOVERY_ROUTE_SEARCH_TIMEOUT_CEILING_SECONDS = 120.0
# Advisory route comparisons are preference work. After a timeout or worker
# cancellation, wait briefly before retrying the same envelope so the frame
# loop cannot submit the same expensive search repeatedly.
_ADVISORY_ROUTE_RETRY_COOLDOWN_SECONDS = 1.0
# An advisory route analysis that keeps timing out at its budget will keep timing out at it (live run 29 retried the same
# request 84 times at 8 s, about eleven minutes, while the controller waited on "calculating"). Each consecutive timeout of
# one request doubles its next budget (up to the ceiling) and its cooldown; after ``_ADVISORY_ROUTE_GIVE_UP_AFTER`` timeouts
# it is reported as timed out, not pending, so readiness proceeds with the analysis unknown instead of waiting.
_ADVISORY_ROUTE_TIMEOUT_CEILING_SECONDS = 60.0
_ADVISORY_ROUTE_COOLDOWN_CEILING_SECONDS = 30.0
_ADVISORY_ROUTE_GIVE_UP_AFTER = 3
_ADVISORY_ROUTE_GIVE_UP_COOLDOWN_SECONDS = 120.0


def _recovery_availability(recovery, resources_valid: bool, recovery_available: bool) -> Availability:
    """Whether a way to recover (a Center, a healing source, bag medicine) is known, definitely missing, or not yet observed.

    A finished, failed route search (``recovery.search_failed``) arrives as an observation with no Center: bag medicine still counts (the planner
    mounts a bag ``RecoveryStop`` at the current tile), and only with none is recovery UNAVAILABLE. Reporting that failure as an unobserved
    search used to hide the bag path and idle instead (runs 31, 66, 67).
    """

    if not recovery.observation_available:
        return Availability.UNKNOWN
    if not resources_valid:
        return Availability.UNKNOWN
    return Availability.KNOWN if recovery_available else Availability.UNAVAILABLE


def _advisory_route_budget(consecutive_timeouts: int, base: float = 8.0) -> float:
    """Wall-clock budget for the next attempt of an advisory route analysis."""

    return min(base * (2 ** max(0, int(consecutive_timeouts))), _ADVISORY_ROUTE_TIMEOUT_CEILING_SECONDS)


def _advisory_route_cooldown(consecutive_timeouts: int) -> float:
    """Seconds to wait before an advisory analysis that has timed out is retried."""

    count = max(0, int(consecutive_timeouts))
    if count >= _ADVISORY_ROUTE_GIVE_UP_AFTER:
        return _ADVISORY_ROUTE_GIVE_UP_COOLDOWN_SECONDS
    return min(
        _ADVISORY_ROUTE_RETRY_COOLDOWN_SECONDS * (2 ** max(0, count - 1)), _ADVISORY_ROUTE_COOLDOWN_CEILING_SECONDS
    )


def _campaign_goal_owns_trainer_exposure(goal) -> bool:
    """Return whether the tactical loop stages a concrete trainer battle."""

    return isinstance(goal, EngageTrainer) or (
        isinstance(goal, NavigationGoal) and isinstance(getattr(goal, "target", None), EngageTrainer)
    )


def _campaign_trainer_id(goal) -> str | None:
    target = goal.target if isinstance(goal, NavigationGoal) else goal
    return target.trainer_id if isinstance(target, EngageTrainer) else None


def _encounter_stage_readiness_key():
    """Return the semantic encounter-stage facts that invalidate readiness."""

    evidence = getattr(context, "campaign_encounter_stage", None)
    if evidence is None:
        return None
    return (
        getattr(evidence, "current_map", None),
        getattr(evidence, "next_map", None),
        getattr(evidence, "world_signature", None),
        getattr(evidence, "readiness", None),
        bool(getattr(evidence, "blocked", False)),
        tuple(getattr(evidence, "known_hazard_ids", ()) or ()),
        tuple(getattr(evidence, "unresolved_hazard_ids", ()) or ()),
        tuple(
            getattr(checkpoint, "checkpoint_id", None)
            for checkpoint in tuple(getattr(evidence, "known_hazard_checkpoints", ()) or ())
        ),
    )


def _runtime_campaign_facts_or_none():
    """Return live campaign facts when the runtime is observable.

    Route hazard analysis also runs during unit and transition boundaries where
    the emulator may not be attached yet.  Missing live facts mean that no
    checkpoint has been authoritatively cleared; they must not make route
    analysis fail before it can publish the registered hazard envelope.
    """

    try:
        return getattr(runtime_campaign_state(), "campaign_facts", None)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return None


def _print_encounter_outlook(objective_id, map_id) -> None:
    """Log the area's encounter outlook (odds, utility ranking, target) whenever what it depends on changes.

    A read-only diagnostic: it depends only on the map's wild table, the species already owned and the party's types, so
    it is printed when the owned species change, not on every HP change. Never raises.
    """

    try:
        from modules.nuzlocke.encounter_outlook import live_outlook

        owned = tuple(sorted(str(getattr(getattr(p, "species", None), "name", "")) for p in get_party()))
        signature = (objective_id, owned)
        if signature == getattr(_print_encounter_outlook, "_last", None):
            return
        _print_encounter_outlook._last = signature
        outlook = live_outlook(map_id)
        if outlook is not None:
            print_always(lambda: f"CAMPAIGN_ENCOUNTER_OUTLOOK: objective={objective_id!r} {outlook.describe()}")
    except Exception as error:  # a diagnostic must never affect the campaign
        print_always(lambda: f"CAMPAIGN_ENCOUNTER_OUTLOOK_FAILED: {type(error).__name__}: {error}")


def _capture_assessment_for_objective(objective):
    """Return ``(unsafe, unprepared, coverage)`` for a first-encounter objective.

    ``unsafe``: nobody can carry the capture now but someone could once healed.
    ``unprepared``: even healed, the party cannot cover enough of the map's wild
    table, and no preparation has been tried for this objective yet.
    Any other objective, or a missing wild table, yields ``(None, None, None)``.
    """

    objective_id = getattr(objective, "objective_id", None)
    if not isinstance(objective_id, str) or not objective_id.startswith("obtain_encounter:"):
        return None, None, None
    try:
        from modules.nuzlocke.capture_coverage import assess_capture_coverage
        from modules.nuzlocke.wild_threat import land_encounters_for_map

        _, group, number = objective_id.split(":")[:3]
        encounters = land_encounters_for_map((int(group), int(number)))
        if not encounters:
            return None, None, None
        from modules.nuzlocke.capture_coverage import heal_is_worthwhile

        party = get_party()
        _print_encounter_outlook(objective_id, (int(group), int(number)))
        coverage = assess_capture_coverage(party, encounters)
        current_coverage = assess_capture_coverage(party, encounters, at_current_hp=True)
        unsafe = heal_is_worthwhile(current_coverage, coverage, party)
        already_tried = objective_id in getattr(context, "campaign_capture_prep_done", ())
        unprepared = None if coverage is None else (not coverage.ready and not already_tried)
        signature = (objective_id, unsafe, unprepared, len(encounters), tuple(int(p.current_hp) for p in party))
        if signature != getattr(_capture_assessment_for_objective, "_last", None):
            _capture_assessment_for_objective._last = signature
            from modules.nuzlocke.capture_coverage import covering_levels, describe_covering_levels

            try:
                levels_text = describe_covering_levels(covering_levels(party, coverage, encounters))
            except (AttributeError, KeyError, TypeError, ValueError, ZeroDivisionError):
                levels_text = "unavailable"
            print_always(
                lambda: (
                    "CAMPAIGN_CAPTURE_READINESS: "
                    f"objective={objective_id!r} encounters={len(encounters)} unsafe={unsafe!r} "
                    f"unprepared={unprepared!r} party_hp={[(int(p.current_hp), int(p.total_hp)) for p in party]!r} "
                    f"coverage={coverage.describe() if coverage is not None else None} "
                    f"covering_level=[{levels_text}] "
                    # What each member can carry at its HP right now, so a heal request can be explained
                    # exactly: compare with the full-HP figures above.
                    f"at_current_hp={current_coverage.describe() if current_coverage is not None else None}"
                )
            )
        return unsafe, unprepared, coverage
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError, ZeroDivisionError):
        return None, None, None


def _preparation_requested() -> bool:
    """Whether a wild battle belongs to a running preparation (training), not to transit.

    The preparation navigator publishes ``campaign_preparation_target`` only once it has chosen a concrete grass tile
    or trainer, so the walk to it had no target and every encounter on that walk was fled (run 30 logged ``avoid`` with
    ``phase='PREPARATION'`` and the loop mounted). The loop also holds ``campaign_preparation_ceiling`` for its whole
    lifetime, so either signal means a preparation is running.
    """

    return bool(getattr(context, "campaign_preparation_target", None)) or (
        getattr(context, "campaign_preparation_ceiling", None) is not None
    )


def _route_difficulty_for_readiness(objective, route_analysis, trainer_engagement_required: bool) -> float | None:
    """How hard the road toward the mounted objective is, for scaling how much healing benefit is enough.

    Derived from observed facts only: the strongest wild level on the maps ahead against the party's median level, the trainers the
    route is known to expose, and the route's length. ``None`` (a middle road) when the facts are unavailable.

    A first-encounter capture hunt is not a road: the encounter is burned if it is fled and the lead is lost if it is lost, so it asks for the
    most demanding end of the scale (the same one an explicit recovery request uses). Run 143050 hunted Route 104 with a party at 72% HP (10/19,
    23/23, 11/17, 9/15; worst member 53%): the road's 0.25 difficulty tolerated 29% missing HP, and the Wingull that led had 10 HP when a Taillow came.
    """

    objective_id = getattr(objective, "objective_id", None)
    if isinstance(objective_id, str) and objective_id.startswith("obtain_encounter:"):
        from modules.nuzlocke.healing_benefit import PERMISSIVE_DIFFICULTY

        return PERMISSIVE_DIFFICULTY
    try:
        from modules.nuzlocke.healing_benefit import route_difficulty

        field_context = build_campaign_field_lead_context(objective, campaign_state=runtime_campaign_state())
        levels = [int(pokemon.level) for pokemon in get_party() if getattr(pokemon, "current_hp", 0) > 0]
        risks = tuple(getattr(route_analysis, "trainer_risks", ()) or ())
        trainers = sum(1 for risk in risks if getattr(risk, "exposed_on_normal_route", False))
        if trainer_engagement_required:
            trainers = max(1, trainers)
        return route_difficulty(
            area_top_level=field_context.encounter_level_ceiling,
            party_levels=levels,
            trainers_ahead=trainers,
            route_cost=field_context.route_cost,
        ).value
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError, IndexError):
        return None


def _harmless_foe_exp_worth(encounter) -> bool:
    """Whether this wild foe can hurt nobody and some living member can still use its experience (``nuzlocke.harmless_foe``). Never raises."""

    try:
        from modules.battle_strategies.nuzlocke_level_balancing import _active_level_cap, _is_eligible_pokemon
        from modules.nuzlocke.harmless_foe import foe_is_harmless

        pokemon = getattr(encounter, "pokemon", None)
        species = getattr(pokemon, "species", None)
        name = getattr(species, "name", None)
        level = getattr(pokemon, "level", None)
        if not name or not isinstance(level, int) or not foe_is_harmless(name, level):
            return False
        cap = _active_level_cap()
        return any(
            _is_eligible_pokemon(member)
            and getattr(member, "current_hp", 0) > 0
            and (cap is None or int(member.level) < cap)
            for member in get_party()
        )
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError, IndexError):
        return False


def _opportunistic_training_wanted() -> bool:
    """Whether a wild encounter met on the way should be fought as training.

    True when the party is healthy (everyone at or above the opportunistic HP ratio, nobody statused) and at least one
    living member is under the reserve floor for the area being walked: the bench is only usable if it is trained, and an
    encounter already on the route costs no extra walking. Never raises; unknown facts mean no.
    """

    try:
        from modules.battle_strategies.nuzlocke_level_balancing import (
            _active_level_cap,
            _field_encounter_level_ceiling,
            _is_eligible_pokemon,
        )
        from modules.nuzlocke.training_reserve import members_below_floor

        living = [
            pokemon
            for pokemon in get_party()
            if _is_eligible_pokemon(pokemon) and getattr(pokemon, "current_hp", 0) > 0
        ]
        if len(living) < 2:
            return False
        for pokemon in living:
            total = getattr(pokemon, "total_hp", 0)
            if total <= 0 or pokemon.current_hp / total < 0.75:
                return False
            if getattr(getattr(pokemon, "status_condition", None), "name", "Healthy") != "Healthy":
                return False
        return bool(
            members_below_floor(
                (int(pokemon.level) for pokemon in living), _field_encounter_level_ceiling(), _active_level_cap()
            )
        )
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError, IndexError, ZeroDivisionError):
        return False


def _report_wild_battle_intent(source: str, intent, controller=None, objective=None) -> None:
    """One record per wild battle naming the intent and every input that chose it.

    Whether a wild battle is fought as training or escaped as transit depends on state that other code clears
    (``campaign_preparation_target`` above all), and run 29's flees could not be told apart afterwards. The
    controller phase and mounted loop show whether a preparation was running at the time.
    """

    try:
        target = getattr(context, "campaign_preparation_target", None)
        print_always(
            lambda: (
                "CAMPAIGN_WILD_BATTLE_INTENT: "
                f"source={source!r} intent={getattr(intent, 'value', intent)!r} "
                f"objective={getattr(objective, 'objective_id', None)!r} "
                f"preparation_target={target!r} "
                f"preparation_ceiling={getattr(context, 'campaign_preparation_ceiling', None)!r} "
                f"phase={getattr(controller, '_execution_phase', None)!r} "
                f"loop_mounted={getattr(controller, '_tactical_loop', None) is not None!r}"
            )
        )
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass


def _mandatory_checkpoints_on_maps(map_ids) -> tuple:
    """Registered mandatory checkpoints, then derived gates (ROM geometry), on the given maps; registry order is kept."""

    from modules.nuzlocke.derived_gates import gates_on_map

    wanted = {getattr(map_id, "value", map_id) for map_id in map_ids}
    registered = tuple(
        checkpoint
        for checkpoint in KNOWN_TRAINER_CHECKPOINTS
        if getattr(checkpoint, "mandatory", False)
        and getattr(getattr(checkpoint, "map_id", None), "value", getattr(checkpoint, "map_id", None)) in wanted
    )
    named = {checkpoint.trainer_affordance_id for checkpoint in registered}
    derived = tuple(
        gate
        for map_id in sorted(wanted, key=repr)
        for gate in gates_on_map(map_id)
        if gate.trainer_affordance_id not in named
    )
    return registered + derived


def _checkpoint_is_cleared(campaign_facts, checkpoint) -> bool:
    """Return whether a checkpoint has an authoritative clearance fact."""

    from modules.nuzlocke.campaign_reachability import _recorded_defeated_trainer_ids

    # A derived gate has no clearance fact: it is behind the player once its defeat is recorded.
    if getattr(checkpoint, "source", None) == "derived_map_geometry":
        return getattr(checkpoint, "trainer_affordance_id", None) in _recorded_defeated_trainer_ids()
    clearance_fact = getattr(checkpoint, "clearance_fact", None)
    if campaign_facts is None or not isinstance(clearance_fact, str):
        return False
    clearance = getattr(campaign_facts, clearance_fact, None)
    return clearance is not None and clearance.status is FactStatus.KNOWN and clearance.value is True


def _pc_trainer_readiness_candidates():
    """Return normalized PC candidates without making storage mandatory."""

    try:
        from modules.pokemon_storage import get_pokemon_storage

        from modules.nuzlocke.resource_runtime import FAINTED_POKEMON_BOX

        storage = get_pokemon_storage()
        # Dead Pokémon are never used again (Nuzlocke): the record box is not a source of lead candidates.
        return (
            live_storage_readiness_members(storage, excluded_box_numbers=frozenset({FAINTED_POKEMON_BOX}))
            if storage is not None
            else ()
        )
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError, IndexError):
        return ()


def _known_trainer_checkpoint_on_route(overworld, readiness_goal, route_analysis):
    """Return the first known undefeated trainer exposed by the selected route (``None`` when there is none)."""

    exposed = _known_trainers_on_route(overworld, readiness_goal, route_analysis)
    return exposed[0] if exposed else None


def _known_trainers_on_route(overworld, readiness_goal, route_analysis) -> tuple[str, ...]:
    """Return every known undefeated trainer exposed by the selected route, in the order the route reaches them.

    The nearest trainer is the one the player meets first, so it is the one to prepare for and clear first; a trainer whose sight line the
    route must cross on the way to another trainer is as unavoidable as the target (supervised run 154658: JOEY, crossed on the way to CLARK).

    A map traversal is often represented by a ``SemanticTarget`` rather than
    an ``EngageTrainer`` goal.  In that case the navigation plan is the
    authoritative indication that the selected route exposes a trainer. Keep
    the lookup limited to route locations and registered checkpoints so an
    unrelated trainer on the same map cannot trigger preparation.
    """

    if overworld is None or route_analysis is None:
        return ()
    campaign_facts = _runtime_campaign_facts_or_none()
    route = getattr(route_analysis, "normal_route", None)
    if route is None:
        return ()
    map_id = getattr(getattr(overworld, "map_id", None), "value", getattr(overworld, "map_id", None))
    route_locations = set()
    route_order: dict = {}
    for action in getattr(route, "actions", ()):
        for location in (getattr(action, "source", None), getattr(action, "destination", None)):
            if not isinstance(location, tuple) or len(location) != 2:
                continue
            location_map = getattr(location[0], "value", location[0])
            if location_map == map_id:
                route_locations.add((location_map, location[1]))
                route_order.setdefault((location_map, location[1]), len(route_order))
    found: list[tuple[int, str]] = []
    if not route_locations and not getattr(route, "forced_trainer_exposure", False):
        return ()
    objects_by_id = TrainerKeyedDict(
        {
            getattr(obj, "trainer_id", None): obj
            for obj in getattr(overworld, "objects", ())
            if getattr(obj, "trainer_id", None) is not None
        }
    )
    constraints = getattr(readiness_goal, "constraints", None)
    trainer_mode = getattr(getattr(constraints, "trainer_mode", None), "name", None)
    triggers = tuple(getattr(overworld, "triggers", ()))
    for trigger in triggers:
        trainer_id = getattr(trigger, "affordance_id", None)
        if not trainer_id:
            continue
        hazard_locations = tuple(
            location
            for location in (
                *getattr(trigger, "hazard_locations", ()),
                *getattr(trigger, "activation_locations", ()),
                *getattr(trigger, "engagement_locations", ()),
            )
            if isinstance(location, tuple) and len(location) == 2
        )
        route_hazards = {(getattr(location[0], "value", location[0]), location[1]) for location in hazard_locations}
        hazard_intersection = route_hazards.intersection(route_locations)
        if not hazard_intersection:
            # IGNORE explicitly permits the route to approach the trainer.
            # If sight-line geometry is incomplete, the trigger's concrete
            # locations still have to intersect the selected path before it
            # can be considered a route trainer.
            trigger_locations = {
                (getattr(location[0], "value", location[0]), location[1])
                for location in getattr(trigger, "locations", ())
                if isinstance(location, tuple) and len(location) == 2
            }
            if trainer_mode != "IGNORE" or not trigger_locations.intersection(route_locations):
                continue

        # Static trainer triggers are deliberately published before their
        # runtime object event exists.  A trigger with non-empty hazard
        # geometry is evidence that the ROM template is currently active;
        # requiring a matching runtime object drops precisely the trainer
        # that a camera-scoped object table has not spawned yet.  A runtime
        # object still wins when its defeated state is authoritative.
        trainer = objects_by_id.get(trainer_id)
        if trainer is not None:
            active = getattr(trainer, "trainer_defeated", None) is False
        else:
            active = bool(route_hazards)
        if not active:
            continue

        # A route that intersects a live trainer hazard is an exposure even
        # when the navigator did not set its fallback marker. The marker is
        # still useful telemetry, but action/hazard intersection is the
        # stronger fact for campaign preparation.
        checkpoint = trainer_checkpoint_for_source(
            trainer_id,
            script_symbol=_trainer_script_for_id(overworld, trainer_id),
        )
        if checkpoint is not None and not _checkpoint_is_cleared(campaign_facts, checkpoint):
            reached = min(
                (route_order[location] for location in hazard_intersection if location in route_order),
                default=len(route_order),
            )
            found.append((reached, trainer_id))

    if found:
        return tuple(trainer_id for _, trainer_id in sorted(found, key=lambda item: item[0]))

    # ``GoalAwareNavigator`` marks a route as forced only after it has
    # exhausted every trainer-avoiding path and rerun the search with trainer
    # hazards ignored.  In that case the selected route can legitimately end
    # beside the trainer rather than on one of the exact sight-line tiles
    # captured above (for example when a map connection or an object load
    # boundary compresses the route actions). Resolve the registered
    # mandatory checkpoint by map and stable affordance identity as a final
    # sight-line-aware fallback.
    if getattr(route, "forced_trainer_exposure", False):
        for checkpoint in _mandatory_checkpoints_on_maps((map_id,)):
            if _checkpoint_is_cleared(campaign_facts, checkpoint):
                continue
            trainer_id = checkpoint.trainer_affordance_id
            trainer = objects_by_id.get(trainer_id)
            if trainer is not None and getattr(trainer, "trainer_defeated", None) is not False:
                continue
            matching_triggers = tuple(
                trigger
                for trigger in triggers
                if trainer_ids_match(getattr(trigger, "affordance_id", None), trainer_id)
            )
            if trainer is None and not matching_triggers:
                continue
            if (
                trainer_checkpoint_for_source(
                    trainer_id,
                    script_symbol=_trainer_script_for_id(overworld, trainer_id),
                )
                is not None
            ):
                return (trainer_id,)
    return ()


def _gate_on_route_bystanders(overworld, readiness_goal, route_analysis, selected_id, checkpoint, readiness):
    """Return the (checkpoint, readiness) that gates the route: the first exposed trainer that is not READY, else the selected one.

    A route that must cross another trainer's sight line on the way to its target exposes the party to that trainer too, so readiness has to
    hold against each of them, in the order the route reaches them. Each is assessed from the current party; the HP lost to an earlier fight
    is re-assessed once that fight is over. The result names the trainer that made the gate fail, so preparation targets that trainer.
    """

    for trainer_id in _known_trainers_on_route(overworld, readiness_goal, route_analysis):
        if trainer_ids_match(trainer_id, selected_id):
            continue
        other = trainer_checkpoint_for_source(trainer_id, script_symbol=_trainer_script_for_id(overworld, trainer_id))
        if other is None or not getattr(other, "party", ()):
            continue
        try:
            assessed = assess_live_trainer_checkpoint(
                other,
                get_party(),
                expected_exp=projected_trainer_experience(other),
                pc_candidates=_pc_trainer_readiness_candidates(),
            )
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            assessed = BattleReadiness(
                other.checkpoint_id,
                BattleReadinessStatus.UNKNOWN,
                reason="a trainer the route must cross could not be evaluated from current party facts",
            )
        log_once(
            ("route_bystander", selected_id, trainer_id, getattr(getattr(assessed, "status", None), "value", None)),
            lambda: (
                "CAMPAIGN_ROUTE_BYSTANDER_READINESS: "
                f"selected={selected_id!r} bystander={trainer_id!r} checkpoint={getattr(other, 'checkpoint_id', None)!r} "
                f"status={getattr(getattr(assessed, 'status', None), 'value', None)!r} reason={getattr(assessed, 'reason', None)!r}"
            ),
        )
        if getattr(assessed, "status", None) is not BattleReadinessStatus.READY:
            context.campaign_trainer_checkpoint = other
            _remember_campaign_trainer_fact(other)
            context.campaign_trainer_readiness = assessed
            return other, assessed
    return checkpoint, readiness


def _emerald_campaign_data_applies() -> bool:
    """Whether the active game reads the Emerald registry and catalogs: a game with a campaign profile (the profile decides, not ``rom.is_rse``).

    Ruby and Sapphire count: they tell the same story through the first badge and their Centers match Emerald's (``tools/verify_ruby_catalogs.py``).
    A game with no supported profile (an unknown ROM, or a port that has not reached its first badge) and no ROM do not.
    """

    from modules.game_profile import campaign_profile_for

    return campaign_profile_for(getattr(context, "rom", None)) is not None


_TRAINER_FLOOR_SECONDS = 120.0
_trainer_floor_by_objective: dict[str, tuple[float, str | None, float]] = {}


def clear_trainer_floors() -> None:
    _trainer_floor_by_objective.clear()


def _remember_trainer_floor(
    objective, trainer_checkpoint, trainer_readiness, trainer_engagement_required, *, now: float | None = None
) -> None:
    """Keep the HP ratio the trainer ahead needs, from this pass's readiness, for the next pass's recovery planning.

    Recovery is planned BEFORE the trainer's readiness is computed in the same pass, and a heal the trainer needs must be planned as critical
    recovery (``healing_necessity``) instead of as optional work that can fail its bounded search and wait. So the previous pass's verdict for the
    same objective is carried over for ``_TRAINER_FLOOR_SECONDS``; a pass with no trainer checkpoint forgets it.
    """

    objective_id = str(getattr(objective, "objective_id", "") or "")
    if not objective_id:
        return
    floor = getattr(trainer_readiness, "required_hp_ratio", None)
    if (
        trainer_checkpoint is not None
        and trainer_engagement_required
        and isinstance(floor, (int, float))
        and not isinstance(floor, bool)
    ):
        _trainer_floor_by_objective[objective_id] = (
            float(floor),
            getattr(trainer_checkpoint, "checkpoint_id", None),
            time.monotonic() if now is None else now,
        )
    else:
        _trainer_floor_by_objective.pop(objective_id, None)


def _recent_trainer_floor(objective_id, *, now: float | None = None) -> float | None:
    entry = _trainer_floor_by_objective.get(str(objective_id or ""))
    if entry is None:
        return None
    floor, _checkpoint_id, since = entry
    if (time.monotonic() if now is None else now) - since > _TRAINER_FLOOR_SECONDS:
        _trainer_floor_by_objective.pop(str(objective_id or ""), None)
        return None
    return floor


_STICKY_ENGAGEMENT_SECONDS = 900.0
_sticky_engagements: dict[str, tuple[str, float]] = {}


def clear_sticky_engagements() -> None:
    _sticky_engagements.clear()


def _trainer_reachable_from_here(overworld, trainer_id) -> bool:
    """Whether the trainer's tile can be walked to from where the player stands on this map; unknown is True (the old, map-level meaning).

    A split map (Route 104's two halves) has the player and the trainer on one map and still apart: sharing a map is not being able to get there.
    """

    try:
        from modules.nuzlocke.resource_runtime import _target_reachable_here
        from modules.world_navigation import get_world_map_graph

        map_id = getattr(overworld, "map_id", None)
        coordinates = getattr(overworld, "player_coordinates", None)
        trigger = next(
            (
                item
                for item in tuple(getattr(overworld, "triggers", ()) or ())
                if trainer_ids_match(getattr(item, "affordance_id", None), trainer_id)
            ),
            None,
        )
        tiles = tuple(getattr(trigger, "locations", ()) or ()) if trigger is not None else ()
        if map_id is None or coordinates is None or not tiles:
            return True
        tile = tiles[0]
        return bool(_target_reachable_here(get_world_map_graph(), map_id, coordinates, (tile[0], tuple(tile[1]))))
    except Exception:  # an unreadable map stays "reachable": the earlier behaviour
        return True


def _sticky_forget_reason(trainer_id, since, overworld, now) -> str | None:
    """Why a remembered engagement no longer holds, or ``None`` while it does (valid, and the player is off its map or cannot reach it from here)."""

    parsed = parse_trainer_affordance(trainer_id)
    current_map = getattr(getattr(overworld, "map_id", None), "value", getattr(overworld, "map_id", None))
    fact = next(
        (
            item
            for item in tuple(getattr(context, "campaign_trainer_facts", ()) or ())
            if trainer_ids_match(getattr(item, "trainer_affordance_id", None), trainer_id)
        ),
        None,
    )
    return (
        "expired"
        if now - since > _STICKY_ENGAGEMENT_SECONDS
        else (
            "unparsed"
            if parsed is None
            else (
                "on_the_trainers_map"
                if current_map == parsed[0] and _trainer_reachable_from_here(overworld, trainer_id)
                else (
                    "no_trainer_fact"
                    if fact is None
                    else (
                        "defeated"
                        if _trainer_checkpoint_is_defeated(fact)
                        else (
                            "declined"
                            if trainer_engagement_declined(trainer_id)
                            else "unreachable" if _trainer_is_excluded_as_unreachable(trainer_id) else None
                        )
                    )
                )
            )
        )
    )


def _trainer_is_excluded_as_unreachable(trainer_id) -> bool:
    """A trainer whose route failed repeatedly since the campaign last made progress is not held (the walk to it has already been given up on)."""

    try:
        from modules.nuzlocke.resource_runtime import persistently_unreachable_trainers

        return any(trainer_ids_match(trainer_id, other) for other in persistently_unreachable_trainers())
    except Exception:
        return False


def _without_declined_trainer(objective, selected):
    """Drop a selected trainer the campaign declined for the current party, for a preparation or an encounter objective.

    A declined trainer stays an avoided hazard. Rounds 15 and 17 (FireRed, Route 3, trainer 9): the selection honoured a decline only for ``prepare_``
    objectives, so the Mt. Moon encounter objective (``obtain_encounter:1:1``) kept promoting the trainer it had just beaten, whose ROM defeat flag
    still read undefeated, and the controller failed 2,257 times in a row with the decline in force and ignored.
    """

    objective_id = str(getattr(objective, "objective_id", ""))
    if (
        selected is not None
        and objective_id.startswith(("prepare_", "obtain_encounter:"))
        and trainer_engagement_declined(selected)
    ):
        return None
    return selected


def _apply_sticky_engagement(objective, overworld, selected, *, now: float | None = None):
    """Keep a promoted trainer engagement while the way to the trainer leaves the player's side of the map, then hand back to the normal selection.

    Route-risk promotion is recomputed from where the player stands. A trainer on the other half of a split map (Route 104's north half from
    its south half) is reached through another map (the Woods); there the trainer is not on any route, the selection came back empty, and
    preparation took over and walked the player straight back out (supervised run 174252: 130k frames between the two maps). The choice is
    remembered per objective and restored while the trainer is not defeated or declined, for ``_STICKY_ENGAGEMENT_SECONDS``, and while the
    player is off the trainer's map OR on it but cannot walk to the trainer from here. A different selection does not displace a held one
    (run 215025: the south half chose a Route 116 trainer, the Woods chose a Route 104 trainer, and the avatar walked between them for 17,000
    frames). On a side of the map that reaches the trainer, the normal selection is authoritative again.
    """

    objective_id = str(getattr(objective, "objective_id", "") or "")
    if not (objective_id.startswith("prepare_") or objective_id.startswith("obtain_encounter:")):
        return selected
    now = time.monotonic() if now is None else now
    remembered = _sticky_engagements.get(objective_id)
    if selected is not None:
        if remembered is not None and remembered[0] != canonical_trainer_id(selected):
            if _sticky_forget_reason(remembered[0], remembered[1], overworld, now) is None:
                log_once(
                    ("sticky", objective_id, remembered[0], "held", canonical_trainer_id(selected)),
                    f"CAMPAIGN_STICKY_ENGAGEMENT: event='held' objective={objective_id!r} trainer={remembered[0]!r} "
                    f"over={canonical_trainer_id(selected)!r} reason='the held trainer cannot be reached from this side yet'",
                )
                return remembered[0]
        previous = remembered
        _sticky_engagements[objective_id] = (canonical_trainer_id(selected), now)
        if previous is None or previous[0] != canonical_trainer_id(selected):
            log_once(
                ("sticky", objective_id, canonical_trainer_id(selected), "remembered", int(now // 60)),
                f"CAMPAIGN_STICKY_ENGAGEMENT: event='remembered' objective={objective_id!r} trainer={canonical_trainer_id(selected)!r}",
            )
        return selected
    if remembered is None:
        return None
    trainer_id, since = remembered
    current_map = getattr(getattr(overworld, "map_id", None), "value", getattr(overworld, "map_id", None))
    reason = _sticky_forget_reason(trainer_id, since, overworld, now)
    if reason is not None:
        _sticky_engagements.pop(objective_id, None)
        log_once(
            ("sticky", objective_id, trainer_id, "forgotten", reason, int(now // 60)),
            f"CAMPAIGN_STICKY_ENGAGEMENT: event='forgotten' objective={objective_id!r} trainer={trainer_id!r} reason={reason!r}",
        )
        return None
    log_once(
        ("sticky", objective_id, trainer_id, "restored", current_map),
        f"CAMPAIGN_STICKY_ENGAGEMENT: event='restored' objective={objective_id!r} trainer={trainer_id!r} current_map={current_map!r} "
        "reason='the way to the trainer leaves its map'",
    )
    return trainer_id


_last_reported_trainer_goal: tuple | None = None


def _trainer_clearance_state(overworld, trainer_id) -> dict:
    """The campaign record's and the ROM's view of one trainer: ``record`` (a defeat is recorded), ``rom`` (``trainer_defeated`` of each matching live trigger), ``declined``."""

    if trainer_id is None:
        return {"record": None, "rom": (), "declined": None}
    recorded = tuple(getattr(context, "campaign_defeated_trainer_ids", ()) or ())
    record = any(
        trainer_ids_match(key[1] if isinstance(key, tuple) and len(key) == 2 else key, trainer_id) for key in recorded
    )
    rom = tuple(
        getattr(trigger, "trainer_defeated", None)
        for trigger in (getattr(overworld, "triggers", ()) or ())
        if trainer_ids_match(getattr(trigger, "affordance_id", None), trainer_id)
    )
    return {"record": record, "rom": rom, "declined": trainer_engagement_declined(trainer_id)}


def _report_trainer_goal_source(
    overworld, selected, *, route_trainer_id, promoted_risk_trainer_id, static_facts, objective, unheld=None
) -> None:
    """Say, when the selected route trainer (or its clearance state) changes, which source chose it and whether it is cleared (a diagnostic only).

    Supervised run 114853 flipped between two trainers' goals at a warp for 4 minutes and the log could not say why one of them, a defeated
    trainer, was ever selected: the choice comes from the route trainer, the static future-map facts, the outbound-map fallback or the
    promoted route risk, and none of them was recorded. Round 15 (FireRed, Route 3) mounted a trainer 2,257 times that the ROM and the record
    both showed cleared, and the log could not say which source selected it. ``record`` is whether the campaign recorded a defeat, ``rom`` the
    ROM's ``trainer_defeated`` for each live trigger of that trainer (``None`` unknown), ``held`` whether a sticky engagement, not the
    selector, produced it (``unheld`` is what the selector chose before the sticky step).
    """

    global _last_reported_trainer_goal
    state = _trainer_clearance_state(overworld, selected)
    key = (
        getattr(getattr(overworld, "map_id", None), "value", getattr(overworld, "map_id", None)),
        selected,
        state["record"],
        state["rom"],
        state["declined"],
    )
    if key == _last_reported_trainer_goal:
        return
    _last_reported_trainer_goal = key
    print_always(
        lambda: (
            "CAMPAIGN_TRAINER_GOAL_SOURCE: "
            f"selected={selected!r} map={key[0]!r} position={getattr(overworld, 'player_coordinates', None)!r} "
            f"objective={getattr(objective, 'objective_id', None)!r} route_trainer={route_trainer_id!r} "
            f"promoted_risk={promoted_risk_trainer_id!r} "
            f"static_facts={tuple(getattr(fact, 'trainer_affordance_id', None) for fact in static_facts)!r} "
            f"held={selected is not None and (unheld is None or not trainer_ids_match(unheld, selected))} "
            f"unheld={unheld!r} record_defeated={state['record']!r} rom_defeated={state['rom']!r} declined={state['declined']!r}"
        )
    )


def _static_route_trainer_facts(overworld, route_analysis) -> tuple:
    """Resolve future-map trainer facts whose static sight lines meet a route."""

    route = getattr(route_analysis, "normal_route", None)
    if route is None:
        return ()
    current_map = getattr(getattr(overworld, "map_id", None), "value", getattr(overworld, "map_id", None))
    route_locations = set()
    route_maps = set()
    for action in getattr(route, "actions", ()):
        for location in (getattr(action, "source", None), getattr(action, "destination", None)):
            if not isinstance(location, tuple) or len(location) != 2:
                continue
            map_id = getattr(location[0], "value", location[0])
            route_maps.add(map_id)
            route_locations.add((map_id, location[1]))
    for map_id in getattr(route, "maps", ()) or ():
        route_maps.add(getattr(map_id, "value", map_id))
    route_maps.discard(current_map)
    if not route_maps or not route_locations:
        return ()

    facts = []
    for map_id in sorted(route_maps, key=repr):
        try:
            # Resolve the checkpoint facts from the same static object table
            # used by perception. This also keeps the ROM trainer catalog and
            # the route hazard identity on one stable map/local-object ID.
            map_facts = {fact.trainer_affordance_id: fact for fact in trainer_checkpoints_for_map(map_id)}
            from modules.map import get_map_metadata

            metadata = get_map_metadata(map_id)
            tiles = prewarm_static_map_observation(map_id)
            trainers = static_trainer_observations(map_id, metadata, ())
            for trainer in trainers:
                trainer_id = getattr(trainer, "trainer_id", None)
                checkpoint = map_facts.get(trainer_id)
                if checkpoint is None:
                    continue
                hazards = trainer_hazard_locations(trainer, tiles, trainers)
                if hazards.intersection(route_locations):
                    facts.append(checkpoint)
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            continue
    return tuple(
        sorted(
            {trainer_checkpoint_identity(fact): fact for fact in facts}.values(),
            key=lambda fact: (getattr(fact, "map_id", ()), getattr(fact, "checkpoint_id", "")),
        )
    )


def _trainer_checkpoint_keys(checkpoint) -> set[tuple]:
    """Return aliases that identify one logical trainer across data sources."""

    if checkpoint is None:
        return set()
    map_id = getattr(getattr(checkpoint, "map_id", None), "value", getattr(checkpoint, "map_id", None))
    keys = set()
    for field in ("checkpoint_id", "trainer_affordance_id"):
        value = getattr(checkpoint, field, None)
        if value:
            keys.add((field, value))
    rom_id = getattr(checkpoint, "rom_trainer_id", None)
    if rom_id is not None:
        keys.add(("rom_trainer_id", int(rom_id)))
    display_name = str(getattr(checkpoint, "display_name", "") or "").strip().casefold()
    # A name is the identity of last resort. Round 24 (FireRed, Mt. Moon B2F): four trainers are all "Grunt"; beating one recorded the name,
    # which marked the other three defeated while the ROM showed them undefeated, and the campaign bounced on a ladder for 403 rounds.
    if map_id is not None and display_name and not _checkpoint_has_distinct_identity(checkpoint):
        keys.add(("display_name", map_id, display_name))
    return keys


def _checkpoint_has_distinct_identity(checkpoint) -> bool:
    """Whether the checkpoint carries a ROM trainer id or a map-and-object affordance id, which tell same-named trainers apart."""

    if getattr(checkpoint, "rom_trainer_id", None) is not None:
        return True
    return parse_trainer_affordance(getattr(checkpoint, "trainer_affordance_id", None)) is not None


def _trainer_checkpoint_is_defeated(checkpoint) -> bool:
    defeated = set(getattr(context, "campaign_defeated_trainer_ids", ()) or ())
    return bool(defeated and _trainer_checkpoint_keys(checkpoint).intersection(defeated))


def _trainer_checkpoints_match(left, right) -> bool:
    """Return whether two checkpoint records identify the same trainer.

    The campaign route and the active battle use different identifiers.  The
    route fact is keyed by map/local object, while the battle record is keyed
    by the ROM trainer ID.  Preserve the records separately so defeating one
    logical trainer prunes every frontier alias, but only merge records when
    their map, ROM ID, or display identity proves that relationship.
    """

    if left is None or right is None:
        return False
    if left is right:
        return True
    left_checkpoint_id = getattr(left, "checkpoint_id", None)
    right_checkpoint_id = getattr(right, "checkpoint_id", None)
    if left_checkpoint_id is not None and left_checkpoint_id == right_checkpoint_id:
        return True
    left_rom_id = getattr(left, "rom_trainer_id", None)
    right_rom_id = getattr(right, "rom_trainer_id", None)
    if left_rom_id is not None and right_rom_id is not None:
        try:
            if int(left_rom_id) == int(right_rom_id):
                return True
            return False  # two different ROM trainers are never one trainer, whatever they are called
        except (TypeError, ValueError):
            pass
    left_parsed = parse_trainer_affordance(getattr(left, "trainer_affordance_id", None))
    if left_parsed is not None and left_parsed != parse_trainer_affordance(
        getattr(right, "trainer_affordance_id", None)
    ):
        if parse_trainer_affordance(getattr(right, "trainer_affordance_id", None)) is not None:
            return False
    left_map = getattr(getattr(left, "map_id", None), "value", getattr(left, "map_id", None))
    right_map = getattr(getattr(right, "map_id", None), "value", getattr(right, "map_id", None))
    left_name = str(getattr(left, "display_name", "") or "").strip().casefold()
    right_name = str(getattr(right, "display_name", "") or "").strip().casefold()
    return left_map is not None and left_map == right_map and bool(left_name) and left_name == right_name


def _deduplicate_trainer_checkpoints(checkpoints) -> tuple:
    """Retain distinct identity records in stable order."""

    result = []
    seen = set()
    for checkpoint in checkpoints:
        if checkpoint is None:
            continue
        identity = (
            getattr(checkpoint, "checkpoint_id", None),
            getattr(checkpoint, "trainer_affordance_id", None),
            getattr(checkpoint, "rom_trainer_id", None),
            getattr(getattr(checkpoint, "map_id", None), "value", getattr(checkpoint, "map_id", None)),
            str(getattr(checkpoint, "display_name", "") or "").casefold(),
        )
        if identity in seen:
            continue
        seen.add(identity)
        result.append(checkpoint)
    return tuple(result)


def _trainer_checkpoints_for_battle_start() -> tuple:
    """Resolve the route and live-ROM identities for the active trainer."""

    planned = getattr(context, "campaign_trainer_checkpoint", None)
    live = None
    try:
        battle_state = get_battle_state()
        if getattr(battle_state, "is_trainer_battle", False):
            live = trainer_checkpoint_for_battle(
                battle_state,
                getattr(getattr(battle_state, "opponent", None), "active_battler", None),
            )
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        live = None

    active = [checkpoint for checkpoint in (planned, live) if checkpoint is not None]
    if not active:
        return ()

    # The readiness frontier can contain a richer static/ROM record than the
    # singular planned checkpoint. Retain those records when they match either
    # active identity, so a later battle teardown can clear every alias.
    for fact in tuple(getattr(context, "campaign_trainer_facts", ()) or ()):
        if any(_trainer_checkpoints_match(fact, checkpoint) for checkpoint in active):
            active.append(fact)
    return _deduplicate_trainer_checkpoints(active)


def _remember_defeated_trainer(checkpoint) -> None:
    """Record a won trainer battle and immediately prune its frontier facts."""

    if checkpoint is None:
        return
    defeated = getattr(context, "campaign_defeated_trainer_ids", None)
    if not isinstance(defeated, set):
        defeated = set(defeated or ())
        context.campaign_defeated_trainer_ids = defeated
    defeated.update(_trainer_checkpoint_keys(checkpoint))
    context.campaign_trainer_facts = tuple(
        fact
        for fact in tuple(getattr(context, "campaign_trainer_facts", ()) or ())
        if not _trainer_checkpoint_is_defeated(fact)
    )
    if _trainer_checkpoint_is_defeated(getattr(context, "campaign_trainer_checkpoint", None)):
        context.campaign_trainer_checkpoint = None
    diagnostic_print(
        lambda: (
            "CAMPAIGN_TRAINER_DEFEATED: "
            f"checkpoint={getattr(checkpoint, 'checkpoint_id', None)!r} "
            f"trainer={getattr(checkpoint, 'trainer_affordance_id', None)!r} "
            "action='pruned_frontier_fact'"
        ),
        trace=True,
        prefix="CAMPAIGN_TRAINER_DEFEATED",
    )


def _stage_proven_gate_trainer(overworld, readiness_goal, route_analysis):
    """Return the ROM-derived gate trainer that a blocked encounter stage has also proven to be on its route cut, else ``None``.

    An encounter objective owns its movement only while a trainer-free route exists, so the campaign does not promote a gate trainer for it on
    geometry alone (Emerald's Route 104 has derived gates the live search walks around). When the live stage has searched every exit under AVOID, found none,
    and listed the trainer among the hazards its permissive routes cross, the encounter route cannot proceed without that fight. Two independent
    signals must agree: the stage's list is the intersection of what the cheapest permissive route happens to cross (it listed all four Route 102
    trainers), so it is not a minimal cut by itself; the derived gate is the minimal cut from the ROM geometry but says nothing about the live search.
    Supervised run 095333 idled 1,072 s on Route 102: the stage was blocked on ``trainer_exposure_readiness_unknown`` with Calvin in the cut and nothing
    promoted him, while a non-encounter objective (``complete_petalburg_wally``) promoted and fought him.
    """

    evidence = getattr(context, "campaign_encounter_stage", None)
    if evidence is None or not getattr(evidence, "blocked", False):
        return None
    if getattr(evidence, "current_map", None) != getattr(overworld, "map_id", None):
        return None
    proven = tuple(getattr(evidence, "mandatory_hazard_ids", ()) or ())
    if not proven:
        return None
    return _mandatory_trainer_on_outbound_map(overworld, readiness_goal, route_analysis, only_ids=proven)


def _mandatory_trainer_on_outbound_map(overworld, readiness_goal, route_analysis, only_ids=None):
    """Return a live mandatory checkpoint when route evidence is incomplete.

    Route analysis is the preferred source because it knows whether the
    selected path actually crosses a trainer's sight line.  A background
    analysis can still be pending, however, and static trainer geometry can
    be absent for one observation while the ROM map and registered checkpoint
    already prove that an outbound map contains a mandatory trainer.  Keep
    this fallback narrow: it applies only to a map traversal, only to
    registered mandatory checkpoints on the current or destination map, and
    only while the checkpoint is still undefeated.
    """

    if overworld is None:
        return None
    if not _is_map_traversal_readiness_goal(readiness_goal):
        return None
    target = getattr(readiness_goal, "target", readiness_goal)
    target_map = getattr(target, "target_map", None)
    if target_map is None:
        target_map = getattr(target, "map_id", None)
    if target_map is None:
        target_location = getattr(target, "location", None)
        if isinstance(target_location, tuple) and len(target_location) == 2:
            target_map = target_location[0]
    if target_map is None:
        target_map = getattr(target, "destination_map", None)
    if target_map is None:
        destination = getattr(target, "destination", None)
        if isinstance(destination, tuple) and len(destination) == 2:
            target_map = destination[0]
    current_map = getattr(overworld, "map_id", None)
    current_map = getattr(current_map, "value", current_map)
    target_map = getattr(target_map, "value", target_map)
    if target_map is None:
        return None

    objects_by_id = TrainerKeyedDict(
        {
            getattr(obj, "trainer_id", None): obj
            for obj in getattr(overworld, "objects", ())
            if getattr(obj, "trainer_id", None) is not None
        }
    )
    campaign_facts = _runtime_campaign_facts_or_none()
    # A trainer can live on an intermediate map between the current map and
    # an interaction destination.  The old fallback only compared the
    # checkpoint with the two endpoints, so Route 102/Calvin was invisible
    # while the selected destination was Petalburg Gym.  Use the ROM-backed
    # world corridor when the detailed route analysis is unavailable or has
    # no executable AVOID route.  This is a map reachability fact, not an
    # inference from the observed numeric state of the save.
    corridor_maps = {current_map, target_map}
    normal_route = getattr(route_analysis, "normal_route", None)
    for map_id in getattr(normal_route, "maps", ()) or ():
        corridor_maps.add(getattr(map_id, "value", map_id))
    if len(corridor_maps) <= 2 and current_map != target_map:
        try:
            corridor_maps.update(
                getattr(map_id, "value", map_id) for map_id in get_world_map_graph().route(current_map, target_map).maps
            )
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            # An unavailable static graph is unknown evidence. Do not turn it
            # into an open route or invent a trainer owner from map names.
            pass
    diagnostic_print(
        lambda: (
            "CAMPAIGN_TRAINER_CORRIDOR: "
            f"current_map={current_map!r} target_map={target_map!r} "
            f"maps={tuple(sorted(corridor_maps, key=repr))!r} "
            f"route_analysis_present={route_analysis is not None!r} "
            f"normal_route_present={normal_route is not None!r}"
        ),
        trace=True,
        prefix="CAMPAIGN_TRAINER_CORRIDOR",
    )
    for checkpoint in _mandatory_checkpoints_on_maps(corridor_maps):
        if _checkpoint_is_cleared(campaign_facts, checkpoint):
            continue
        trainer_id = checkpoint.trainer_affordance_id
        if only_ids is not None and not any(trainer_ids_match(trainer_id, wanted) for wanted in only_ids):
            continue
        trainer = objects_by_id.get(trainer_id)
        if trainer is not None and getattr(trainer, "trainer_defeated", None) is True:
            continue
        matching_triggers = tuple(
            trigger
            for trigger in getattr(overworld, "triggers", ())
            if trainer_ids_match(getattr(trigger, "affordance_id", None), trainer_id)
        )
        if any(getattr(trigger, "trainer_defeated", None) is True for trigger in matching_triggers):
            # Static trainer observations remain available after the runtime
            # object leaves the camera. Preserve their authoritative battle
            # flag so a completed checkpoint is not promoted again merely
            # because its clearance milestone (for example Petalburg) is
            # still ahead of the current encounter objective.
            continue
        # The registered checkpoint is the authoritative static fact for a
        # mandatory trainer. Object and trigger observations are
        # camera/runtime data and can both be absent while the player is
        # crossing the map. Treating that absence as proof that Calvin is not
        # present is exactly how the campaign entered Route 102 with
        # ``Trainer facts none (unknown)``.
        diagnostic_print(
            lambda: (
                "CAMPAIGN_MANDATORY_TRAINER_CORRIDOR: "
                f"trainer={trainer_id!r} checkpoint={getattr(checkpoint, 'checkpoint_id', None)!r} "
                f"map={getattr(checkpoint, 'map_id', None)!r} "
                "reason='verified mandatory checkpoint lies on ROM corridor'"
            ),
            trace=True,
            prefix="CAMPAIGN_MANDATORY_TRAINER_CORRIDOR",
        )
        return trainer_id
    return None


def _training_declined_needs_recovery(outcome, intent, wild, party) -> bool:
    """Whether a training fight that ended in an escape should send the party to recover.

    Under training intent the training planner takes a fight while the lead's exact faint risk for the whole fight is
    inside its bound, and re-checks that bound every turn. After a bad exchange the lead can fall below what the planner
    accepts, and the battle ends in an escape: HP spent, no experience (13 of 15 pre-rival escapes in supervised run 6).
    The fixed 75% start-of-battle recovery rule cannot see that. The planner declining a fight it started is itself the
    evidence that the lead needs healing, so recover, but only when healing can help: a lead that fled at full HP was
    refused at its best, and recovering would only loop.
    """

    if wild is not True or outcome is not BattleOutcome.RanAway or intent != WildBattleIntent.TRAIN.value:
        return False
    lead = next(
        (
            pokemon
            for pokemon in party or ()
            if not getattr(pokemon, "is_egg", False) and getattr(pokemon, "current_hp", 0) > 0
        ),
        None,
    )
    if lead is None:
        return False
    total = getattr(lead, "total_hp", 0)
    return total > 0 and lead.current_hp < total


_BOSS_ASSESSMENT_WAIT_SECONDS = 180.0


def _boss_cap_crossing_text(checkpoint) -> str:
    """Who would pass the level cap on the first experience of the boss fight (allowed, and a valid option); empty when unknown."""

    try:
        from modules.battle_strategies.nuzlocke_level_balancing import _active_level_cap
        from modules.nuzlocke.boss_plan import cap_crossing_options
        from modules.nuzlocke.experience import gen3_battle_experience_reward
        from modules.nuzlocke.level_cap import experience_remaining_in_cap

        cap = _active_level_cap()
        roster = tuple(getattr(checkpoint, "party", ()) or ())
        if cap is None or not roster:
            return ""
        first = roster[0]
        reward = gen3_battle_experience_reward(
            int(getattr(first.species, "base_experience_yield", 0) or 0), int(first.level), trainer_battle=True
        )
        members = [
            (
                index,
                str(getattr(p, "nickname", None) or p.species.name),
                int(p.level),
                experience_remaining_in_cap(p, cap),
            )
            for index, p in enumerate(get_party())
            if not getattr(p, "is_egg", False) and getattr(p, "current_hp", 0) > 0
        ]
        return "; ".join(
            f"{o.name} L{o.level} room {o.room} < first KO ~{o.first_reward}"
            for o in cap_crossing_options(members, cap, reward)
        )
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
        return ""


def _count_wild_battle_experience(*, begin: bool) -> None:
    """Feed the training stall tracker one wild battle (its experience before and after), so a flee loop can be seen and released. Never raises."""

    try:
        from modules.nuzlocke import training_ceiling

        total = sum(int(pokemon.total_exp) for pokemon in get_party() if not getattr(pokemon, "is_egg", False))
        if begin:
            training_ceiling.shared_tracker.begin(total)
        else:
            training_ceiling.shared_tracker.end(total)
    except Exception:  # an aid: a battle boundary must never fail on it
        return


def _log_boss_plan(objective_id, checkpoint, readiness) -> None:
    """Log who leads, who answers each boss Pokémon and who is the fallback (``CAMPAIGN_BOSS_PLAN``); how the fight then went is in the battle plan log."""

    try:
        from modules.nuzlocke.boss_plan import build_boss_plan

        members = {
            index: (str(getattr(getattr(p, "species", None), "name", "?")), int(getattr(p, "level", 0) or 0))
            for index, p in enumerate(get_party())
        }
        from dataclasses import replace

        from modules.battle_strategies.nuzlocke_level_balancing import boss_lead_decision

        # One lead decision (``nuzlocke.boss_lead``): the plan, the readiness and the field lead all follow it.
        decision = boss_lead_decision(objective_id, readiness, checkpoint)
        plan = build_boss_plan(
            str(objective_id), readiness, tuple(getattr(checkpoint, "party", ()) or ()), members, decision
        )
        if plan is None:
            return
        if decision is not None and decision.lead is not None:
            try:
                readiness = replace(readiness, lead_party_index=decision.lead, lead_name=decision.lead_name)
                if getattr(context, "campaign_trainer_readiness", None) is not None:
                    context.campaign_trainer_readiness = readiness
            except TypeError:
                pass
        context.campaign_boss_plan = plan
        # Kept apart from ``campaign_trainer_readiness``: the next campaign refresh clears that one (the boss is no route trainer), and the
        # fight's plan hint (``battle_planner._readiness_plan_hint``) reads this one when the other is gone.
        context.campaign_boss_readiness = readiness
        crossing = _boss_cap_crossing_text(checkpoint)
        from modules.state_capture import capture_boss_plan_state

        capture_boss_plan_state(objective_id, plan.describe() + "|" + plan.describe_lead())
        print_always(
            lambda: (
                f"CAMPAIGN_BOSS_PLAN: objective={objective_id!r} lead={plan.describe_lead()} uncovered={plan.uncovered!r} "
                f"no_fallback={plan.single_points_of_failure!r} plan=[{plan.describe()}] cap_crossing=[{crossing}] "
                f"lead_decision=[{decision.describe() if decision is not None else 'none'}]"
            )
        )
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
        return


def _await_boss_assessment_for_lead(objective):
    """Make the boss's own readiness assessment available to the lead choice, waiting for it (bounded).

    Run 62: the lead for ``defeat_roxanne`` was chosen at the objective handoff, 12 s before the boss's assessment finished, so the
    "best odds" rule fell back to the highest-level member (Torchic, 22% against Geodude, who died on turn one) while the finished
    assessment had Lotad at 100%. The boss has no registered checkpoint, so campaign readiness never assessed it; the ROM-resolved
    checkpoint is assessed here and published where the lead rule reads it. Never raises.
    """

    objective_id = getattr(objective, "objective_id", None)
    try:
        from modules.nuzlocke.readiness_diagnostics import _is_boss_objective

        if not _is_boss_objective(objective_id):
            return
        from modules.nuzlocke.benching import declare_run_lost_if_boss_unusable

        if declare_run_lost_if_boss_unusable(objective_id):
            return  # nobody under the cap can fight the boss: the run is restarted, so there is no lead to choose
        from modules.nuzlocke.resource_runtime import _boss_checkpoint

        checkpoint = _boss_checkpoint(objective_id)
        if checkpoint is None:
            return
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
        return
    deadline = time.monotonic() + _BOSS_ASSESSMENT_WAIT_SECONDS
    waited = False
    game_clock.worker_wait_started()
    try:
        while True:
            try:
                readiness = assess_live_trainer_checkpoint(
                    checkpoint,
                    get_party(),
                    expected_exp=projected_trainer_experience(checkpoint),
                    pc_candidates=_pc_trainer_readiness_candidates(),
                )
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
                return
            if tuple(getattr(readiness, "lead_assessments", ()) or ()):
                context.campaign_trainer_checkpoint = checkpoint
                context.campaign_trainer_readiness = readiness
                _log_boss_plan(objective_id, checkpoint, readiness)
                print_always(
                    lambda: (
                        "CAMPAIGN_BOSS_LEAD_ASSESSMENT: "
                        f"objective={objective_id!r} status={getattr(getattr(readiness, 'status', None), 'value', None)!r} "
                        f"recommended_lead={getattr(readiness, 'lead_name', None)!r} waited={waited}"
                    )
                )
                return
            if time.monotonic() >= deadline:
                print_always(
                    lambda: (
                        "CAMPAIGN_BOSS_LEAD_ASSESSMENT_TIMEOUT: "
                        f"objective={objective_id!r} waited_s={_BOSS_ASSESSMENT_WAIT_SECONDS:g} action='choose the lead without it'"
                    )
                )
                return
            waited = True
            yield
    finally:
        game_clock.worker_wait_ended()


_hazard_ownership_reported: set = set()


def _hazard_may_not_own_boss_preparation(trainer_id, route_analysis=None) -> bool:
    """Whether ``trainer_id`` is a checkpoint that is neither a mandatory nor a story battle, so it must not own a boss preparation.

    Unknown trainers are not judged here: with no checkpoint fact the old behaviour stands.
    """

    from modules.nuzlocke.campaign_controller import checkpoint_may_be_declined

    try:
        facts = tuple(getattr(context, "campaign_trainer_facts", ()) or ())
        fact = next(
            (item for item in facts if trainer_ids_match(getattr(item, "trainer_affordance_id", None), trainer_id)),
            None,
        )
        declinable = fact is not None and checkpoint_may_be_declined(fact)
    except (AttributeError, TypeError, ValueError):
        return False
    key = (str(trainer_id), declinable)
    if key not in _hazard_ownership_reported:
        _hazard_ownership_reported.add(key)
        print_always(
            lambda: (
                "CAMPAIGN_BOSS_PREPARATION_TRAINER: "
                f"trainer={trainer_id!r} fact_found={fact is not None} mandatory={getattr(fact, 'mandatory', None)!r} "
                f"kind={getattr(fact, 'checkpoint_kind', None)!r} action={'skip promotion (hazard)' if declinable else 'keep'}"
            )
        )
    return declinable


def _current_map_value():
    try:
        location = get_player_location()
        return tuple(getattr(location[0], "value", location[0]))
    except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
        return None


def _arrival_lead_due(objective_id, current_map, checked) -> bool:
    """Whether the player has just arrived on the map an ``obtain_encounter:<group>:<number>`` objective hunts, and the lead was not re-chosen there yet."""

    if not isinstance(objective_id, str) or not objective_id.startswith("obtain_encounter:") or current_map is None:
        return False
    try:
        _, group, number = objective_id.split(":")
        target = (int(group), int(number))
    except ValueError:
        return False
    return tuple(current_map) == target and checked != (objective_id, tuple(current_map))


def _engage_all_trainers() -> bool:
    """Config ``nuzlocke_rules.trainer_policy``: ``engage`` (the default) fights every reachable trainer the planner rates safe."""

    try:
        return getattr(context.config.nuzlocke_rules, "trainer_policy", "engage") == "engage"
    except (AttributeError, TypeError):
        return True


def _hunt_readiness_of(trainer_id):
    """The planner's readiness verdict for one reachable trainer against the party as it stands now (``None`` when it cannot be assessed)."""

    try:
        checkpoint = next(
            (
                fact
                for fact in tuple(getattr(context, "campaign_trainer_facts", ()) or ())
                if trainer_ids_match(getattr(fact, "trainer_affordance_id", None), trainer_id)
            ),
            None,
        ) or trainer_checkpoint_for_id(trainer_id)
        if checkpoint is None:
            # A trainer outside the camera has no live object or script: the ROM's static map template resolves the same roster. Without this
            # fallback Sammy (Viridian Forest, local id 5) read "no readiness assessment is available" and was deferred for the whole run,
            # then cut the only way out of the Forest (supervised run 160054).
            from modules.trainer_checkpoints import trainer_checkpoint_for_route_risk

            checkpoint = trainer_checkpoint_for_route_risk(trainer_id)
        if checkpoint is None or not getattr(checkpoint, "party", ()):
            return None
        return assess_live_trainer_checkpoint(
            checkpoint,
            get_party(),
            expected_exp=projected_trainer_experience(checkpoint),
            pc_candidates=_pc_trainer_readiness_candidates(),
        )
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return None


def _trainer_risk_selected_for_engagement(
    route_analysis, readiness_policy, exclude_trainer_ids=frozenset(), readiness_of=None
):
    """Choose the strongest route risk promoted by campaign policy.

    ``exclude_trainer_ids`` drops trainers the objective itself owns: a scripted battle's own trainer is the
    objective, not a route risk to prepare for first.

    Under ``trainer_policy: engage`` every known risk is a candidate; the ones the route does not require are taken only when ``readiness_of``
    rates them READY and are otherwise deferred (``CAMPAIGN_TRAINER_HUNT``), see ``trainer_hunt``.
    """

    if route_analysis is None:
        return None
    risks = tuple(getattr(route_analysis, "trainer_risks", ()) or ())
    candidates = tuple(
        risk
        for risk in risks
        if getattr(risk, "confidence", "known") == "known"
        and getattr(risk, "trainer_id", None) not in exclude_trainer_ids
        and getattr(readiness_policy, "trainer_risk_requires_engagement", lambda _: False)(risk)
    )
    if not candidates:
        return None
    order = {
        "avoidable": 0,
        "costly": 1,
        "practically_unavoidable": 2,
        "unavoidable": 3,
        "imminent": 4,
    }
    ranked = sorted(
        candidates,
        key=lambda risk: (
            order.get(getattr(getattr(risk, "avoidability", None), "value", None), -1),
            -(getattr(risk, "detour", None) or 0),
            str(getattr(risk, "trainer_id", "")),
        ),
        reverse=True,
    )
    from modules.nuzlocke.trainer_hunt import select_engagement

    def log(decision) -> None:
        log_once(
            ("trainer_hunt", decision.trainer_id, decision.action, decision.reason),
            f"CAMPAIGN_TRAINER_HUNT: decision={decision.action!r} trainer={decision.trainer_id!r} reason={decision.reason!r}",
        )

    selected = select_engagement(
        ranked,
        is_optional=getattr(readiness_policy, "trainer_risk_is_optional", lambda _: False),
        readiness_of=readiness_of or (lambda _trainer_id: None),
        declined=trainer_engagement_declined,
        log=log,
    )
    chosen = getattr(selected, "trainer_id", None)
    # Remembered for the boss-preparation ownership rule below: a trainer the planner has just rated safe to fight is not a mere hazard.
    _hunt_state["engaged"] = (
        chosen
        if chosen is not None and getattr(readiness_policy, "trainer_risk_is_optional", lambda _: False)(selected)
        else None
    )
    return chosen


_hunt_state: dict = {"engaged": None}


def _scripted_route_evidence_risks(overworld, objective=None) -> tuple[TrainerRouteRisk, ...]:
    """Route risks proven by a failed trainer-safe search to a scripted objective's own trigger.

    The objective's own trainer is never a risk (the route analysis already excludes it); only bystanders whose sight
    lines the live search proved to be the cut. Trainers already cleared this campaign are dropped.
    """

    evidence = getattr(context, "campaign_scripted_route", None)
    if evidence is None:
        return ()
    # Travel evidence (a map target whose every exit was cut under AVOID) applies to any MANDATORY objective (a boss, a story gate, the way out); the
    # scripted kind only to an objective that owns a story battle. An optional objective (preparation, an encounter hunt, a pickup) never turns a
    # trainer into a required fight: supervised run 181116 promoted Forest trainer 5 for a Poké Ball pickup, readiness failed, preparation took over,
    # the pickup was re-selected, and the two swapped for 140k frames.
    from modules.nuzlocke.campaign_controller import _objective_is_optional_work

    if _objective_is_optional_work(getattr(objective, "objective_id", None)):
        return ()
    if not (getattr(evidence, "travel", False) or _objective_owns_scripted_trainer_battle(objective)):
        return ()
    from modules.nuzlocke.resource_runtime import _cleared_trainer_ids
    from modules.nuzlocke.scripted_route_evidence import trainer_route_risks

    current_map = getattr(overworld, "map_id", None)
    try:
        cleared = frozenset(_cleared_trainer_ids())
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        cleared = frozenset()
    return trainer_route_risks(evidence, current_map, cleared)


def _encounter_stage_route_risks(overworld, objective=None) -> tuple[TrainerRouteRisk, ...]:
    """Translate a blocked encounter stage into route-risk evidence.

    The encounter capability is often the first owner to test a map
    connection. Its AVOID/IGNORE comparison can therefore be newer and more
    precise than the readiness worker's route envelope. Known hazards are
    promotable; unresolved hazards remain an explicit unknown safety fact.
    """

    if not getattr(objective, "objective_id", "").startswith("obtain_encounter:"):
        return ()
    evidence = getattr(context, "campaign_encounter_stage", None)
    if evidence is None:
        return ()
    evidence_reason = str(getattr(evidence, "reason", ""))
    if not getattr(evidence, "blocked", False) and not evidence_reason.startswith("forced_trainer_exposure:"):
        return ()
    current_map = getattr(getattr(overworld, "map_id", None), "value", getattr(overworld, "map_id", None))
    evidence_map = getattr(getattr(evidence, "current_map", None), "value", getattr(evidence, "current_map", None))
    if current_map != evidence_map:
        return ()
    # A blocked safe probe is not, by itself, proof that the known trainers
    # form a permanent route cut. Moving trainers can temporarily close the
    # grass corridor, and the next stable observation may expose a safe exit.
    # Only the affirmative forced-exposure result is strong enough to claim a
    # known unavoidable checkpoint. Keep transient failures diagnostic so the
    # encounter capability can retry under a changed trainer position.
    forced_exposure = evidence_reason.startswith("forced_trainer_exposure:")
    risks = []
    for trainer_id in tuple(getattr(evidence, "known_hazard_ids", ()) or ()):
        risks.append(
            TrainerRouteRisk(
                trainer_id=trainer_id,
                avoidability=(TrainerAvoidability.UNAVOIDABLE if forced_exposure else TrainerAvoidability.UNKNOWN),
                exposed_on_normal_route=True,
                confidence="known" if forced_exposure else "unknown",
                reason=(
                    "encounter-stage proved forced exposure across the selected exits"
                    if forced_exposure
                    else "encounter-stage safe search is temporarily unavailable; trainer movement may change the corridor"
                ),
            )
        )
    for trainer_id in tuple(getattr(evidence, "unresolved_hazard_ids", ()) or ()):
        risks.append(
            TrainerRouteRisk(
                trainer_id=trainer_id,
                avoidability=TrainerAvoidability.UNKNOWN,
                exposed_on_normal_route=True,
                confidence="unknown",
                reason="encounter-stage route is trainer constrained but the ROM roster is unresolved",
            )
        )
    return tuple(risks)


# Each unresolved proven route trainer is reported once per process (the readiness pass repeats every few frames).
_UNRESOLVED_RISK_REPORTED: set = set()


def _encounter_stage_checkpoint_for_id(overworld, trainer_id, evidence=None):
    """Reuse the checkpoint resolved by the encounter-stage probe.

    Encounter staging can resolve a runtime/static script just before the
    capability returns to the campaign controller. The next readiness pass
    may observe a camera-scoped world without that script, so resolving the
    same stable affordance again can incorrectly turn a known trainer into an
    unknown one. Stage evidence is the authoritative handoff for this
    boundary; source resolution remains the fallback for older evidence and
    ordinary route analysis.
    """

    evidence = evidence if evidence is not None else getattr(context, "campaign_encounter_stage", None)
    for checkpoint in tuple(getattr(evidence, "known_hazard_checkpoints", ()) or ()):
        if trainer_ids_match(getattr(checkpoint, "trainer_affordance_id", None), trainer_id):
            return checkpoint
    # A trainer outside the camera has no live script: fall back to the ROM's static map template (supervised run 10, James).
    return trainer_checkpoint_for_route_risk(
        trainer_id,
        script_symbol=_trainer_script_for_id(overworld, trainer_id),
    )


def _trainer_script_for_id(overworld, trainer_id: str | None) -> str | None:
    """Return the ROM script symbol paired with one stable trainer affordance."""

    if not trainer_id or overworld is None:
        return None
    for obj in getattr(overworld, "objects", ()):
        if trainer_ids_match(getattr(obj, "trainer_id", None), trainer_id):
            return getattr(obj, "script", None)
    for trigger in getattr(overworld, "triggers", ()):
        if not trainer_ids_match(getattr(trigger, "affordance_id", None), trainer_id):
            continue
        script = getattr(trigger, "script_symbol", None)
        if script:
            return script
        trigger_id = getattr(trigger, "trigger_id", "")
        if isinstance(trigger_id, str) and trigger_id.startswith("static_object:"):
            parts = trigger_id.split(":", 2)
            return parts[2] if len(parts) == 3 else None
    return None


def _merge_route_trainer_facts(overworld, visible_facts, route_analysis, additional_facts=()):
    """Publish ROM-backed facts for trainer hazards found by route analysis.

    Perception only exposes runtime objects and static triggers in the current
    camera scope. The route analyzer can still identify a trainer hazard at
    the same readiness boundary, so its stable affordance IDs are an
    additional source of facts. Unresolved IDs remain absent; the snapshot
    must not invent a roster merely to look complete.
    """

    route = getattr(route_analysis, "normal_route", None)
    current_map = getattr(getattr(overworld, "map_id", None), "value", getattr(overworld, "map_id", None))

    def normalized_location(location):
        if not isinstance(location, tuple) or len(location) != 2:
            return None
        return getattr(location[0], "value", location[0]), location[1]

    route_locations = set()
    route_maps = set()
    if route is not None:
        for action in getattr(route, "actions", ()):
            for location in (getattr(action, "source", None), getattr(action, "destination", None)):
                normalized = normalized_location(location)
                if normalized is not None:
                    route_locations.add(normalized)
                    route_maps.add(normalized[0])
        route_maps.update(getattr(map_id, "value", map_id) for map_id in getattr(route, "maps", ()) or ())

    # A route analysis is the authority for future trainer facts. A visible
    # trainer is useful to the frontier only when its geometry intersects the
    # selected route; otherwise a whole gym or branch can look executable.
    route_trainer_ids = {
        getattr(risk, "trainer_id", None)
        for risk in tuple(getattr(route_analysis, "trainer_risks", ()) or ())
        if getattr(risk, "trainer_id", None)
    }
    route_trainer_ids.update(
        getattr(fact, "trainer_affordance_id", None)
        for fact in tuple(additional_facts or ())
        if getattr(fact, "trainer_affordance_id", None)
    )
    if route is not None and route_locations:
        for trigger in getattr(overworld, "triggers", ()):
            trainer_id = getattr(trigger, "affordance_id", None)
            if not trainer_id:
                continue
            geometry = {
                normalized_location(location)
                for location in (
                    *getattr(trigger, "hazard_locations", ()),
                    *getattr(trigger, "engagement_locations", ()),
                    *getattr(trigger, "activation_locations", ()),
                    *getattr(trigger, "locations", ()),
                )
            }
            if geometry.intersection(route_locations):
                route_trainer_ids.add(trainer_id)

    def route_relevant(checkpoint) -> bool:
        if _trainer_checkpoint_is_defeated(checkpoint):
            return False
        if route is None:
            # No complete route exists during a map/script boundary. Keep the
            # display empty until the next route envelope is available; an
            # explicit trainer owner is republished by
            # _remember_campaign_trainer_fact().
            return current_map is None
        return getattr(checkpoint, "trainer_affordance_id", None) in route_trainer_ids

    facts_by_identity = {}
    for fact in tuple(visible_facts or ()):
        if getattr(fact, "checkpoint_id", None) is None or not route_relevant(fact):
            continue
        facts_by_identity[trainer_checkpoint_identity(fact)] = fact
    for risk in tuple(getattr(route_analysis, "trainer_risks", ()) or ()):
        trainer_id = getattr(risk, "trainer_id", None)
        if not trainer_id:
            continue
        checkpoint = trainer_checkpoint_for_source(
            trainer_id,
            script_symbol=_trainer_script_for_id(overworld, trainer_id),
        )
        if checkpoint is not None:
            if _trainer_checkpoint_is_defeated(checkpoint):
                continue
            identity = trainer_checkpoint_identity(checkpoint)
            facts_by_identity[identity] = merge_trainer_checkpoints(facts_by_identity.get(identity), checkpoint)
    for checkpoint in tuple(additional_facts or ()):
        if _trainer_checkpoint_is_defeated(checkpoint):
            continue
        identity = trainer_checkpoint_identity(checkpoint)
        facts_by_identity[identity] = merge_trainer_checkpoints(facts_by_identity.get(identity), checkpoint)
    return tuple(
        sorted(
            facts_by_identity.values(),
            key=lambda fact: (
                getattr(fact, "map_id", ()),
                getattr(fact, "checkpoint_id", ""),
            ),
        )
    )


def _remember_campaign_trainer_fact(checkpoint) -> tuple:
    """Publish one resolved trainer fact across camera/readiness boundaries."""

    if checkpoint is None:
        return tuple(getattr(context, "campaign_trainer_facts", ()) or ())
    existing = tuple(getattr(context, "campaign_trainer_facts", ()) or ())
    merged = {
        trainer_checkpoint_identity(fact): fact
        for fact in existing
        if getattr(fact, "checkpoint_id", None) is not None and not _trainer_checkpoint_is_defeated(fact)
    }
    if getattr(checkpoint, "checkpoint_id", None) is not None and not _trainer_checkpoint_is_defeated(checkpoint):
        identity = trainer_checkpoint_identity(checkpoint)
        merged[identity] = merge_trainer_checkpoints(merged.get(identity), checkpoint)
    result = tuple(
        sorted(
            merged.values(),
            key=lambda fact: (
                getattr(fact, "map_id", ()),
                getattr(fact, "checkpoint_id", ""),
            ),
        )
    )
    context.campaign_trainer_facts = result
    return result


def _is_map_traversal_readiness_goal(goal) -> bool:
    """Return whether readiness should inspect the route for trainer hazards."""

    target = getattr(goal, "target", goal)
    return getattr(getattr(target, "kind", None), "name", None) in {"MAP", "LOCATION", "INTERACTION"} or isinstance(
        target, (ReachLocation, ReachWarp)
    )


_last_scripted_trainer_readiness_signature: tuple | None = None


def _report_scripted_trainer_readiness(
    objective,
    *,
    owner_locals,
    trainer_checkpoint,
    trainer_readiness,
    trainer_engagement_required,
    route_analysis,
    visible_trainer_facts,
) -> None:
    """Say how readiness resolved the trainer checkpoint of an objective that owns a scripted battle.

    Run 33 reached the Petalburg Woods scene with readiness reporting ``CONTINUE: PARTY_HEALTHY`` and no trainer
    plan, although the mandatory Aqua Grunt (Lv9 lead) was known as a trainer fact; run 29 had a plan at the same
    point. The record shows which of the inputs was missing. Logged once per distinct answer.
    """

    global _last_scripted_trainer_readiness_signature
    normal_route = getattr(route_analysis, "normal_route", None)
    signature = (
        getattr(objective, "objective_id", None),
        owner_locals.get("route_trainer_id"),
        owner_locals.get("promoted_risk_trainer_id"),
        bool(trainer_engagement_required),
        getattr(trainer_checkpoint, "checkpoint_id", None),
        getattr(getattr(trainer_readiness, "status", None), "value", None),
        normal_route is not None,
        bool(getattr(normal_route, "forced_trainer_exposure", False)),
        len(tuple(getattr(route_analysis, "trainer_risks", ()) or ())),
        len(tuple(visible_trainer_facts or ())),
    )
    if signature == _last_scripted_trainer_readiness_signature:
        return
    _last_scripted_trainer_readiness_signature = signature
    print_always(
        lambda: (
            "CAMPAIGN_SCRIPTED_TRAINER_READINESS: "
            f"objective={signature[0]!r} route_trainer={signature[1]!r} promoted_risk_trainer={signature[2]!r} "
            f"engagement_required={signature[3]!r} checkpoint={signature[4]!r} readiness={signature[5]!r} "
            f"normal_route_found={signature[6]!r} normal_route_forced_exposure={signature[7]!r} "
            f"route_trainer_risks={signature[8]} visible_trainer_facts={signature[9]} "
            f"route_analysis={'present' if route_analysis is not None else 'absent'}"
        )
    )


def _objective_owns_scripted_trainer_battle(objective) -> bool:
    """Return whether the objective's capability owns a story battle scene."""

    return bool(getattr(getattr(objective, "resource_policy", None), "mandatory_battle", False))


class _RoutePlanningBudget:
    """Cooperative wall-clock budget shared by a background route job."""

    def __init__(self, timeout_seconds: float):
        self.timeout_seconds = timeout_seconds
        self.deadline = time.monotonic() + timeout_seconds
        self.cancelled = False
        self.cancel_reason: str | None = None

    def cancel(self, reason: str = "background route search was superseded") -> None:
        self.cancelled = True
        self.cancel_reason = reason

    def check(self) -> None:
        if self.cancelled:
            raise TimeoutError(self.cancel_reason or "background route search was superseded")
        if time.monotonic() >= self.deadline:
            reason = f"background route search exceeded {self.timeout_seconds:g} second budget"
            self.cancel(reason)
            raise TimeoutError(reason)


class _SingleFlightBackgroundPlanner:
    """Run one prioritized, cancellable route job without blocking frames.

    Route searches are Python object-graph walks.  Running two of them at once
    does not provide useful parallelism under the GIL, but it does make both
    searches compete with the emulator and frame loop.  A critical request
    still supersedes speculative work; the existing worker observes the
    cancellation token and the executor then runs the critical request.
    """

    # Route calculation runs off the frame thread. Give semantic map-by-map
    # composition enough time to finish while retaining a hard cooperative
    # deadline so a stale request cannot occupy the single worker forever.
    DEFAULT_TIMEOUT_SECONDS = 8.0

    def __init__(self):
        # Keep route analysis single-flight at the process level.  This is a
        # scheduling decision, not a correctness limit: ``poll`` cancels a
        # lower-priority job before submitting a higher-priority one.  One
        # worker prevents speculative recovery/trainer analysis from
        # monopolizing the GIL alongside the emulator callback thread.
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nuzbot-route")
        self._jobs = {}
        self._completed = {}
        # A replacement request is retained only until the canceled worker
        # releases the executor slot.  Submitting it immediately would put it
        # behind that worker in ThreadPoolExecutor's queue, which is how a
        # frame-bound analysis could accumulate stale searches behind one
        # recovery calculation.
        self._deferred = {}

    @classmethod
    def _job_label(cls, key) -> str:
        domain = cls._key_domain(key)
        digest = cls._key_digest(key)
        if domain == "recovery" and isinstance(key, tuple) and len(key) > 1:
            request_key = key[1]
            if isinstance(request_key, tuple) and request_key:
                return f"{domain} {format_location(request_key[0])} key={digest}"
        return f"{domain} key={digest}"

    def _emit_cancellation(
        self,
        *,
        key,
        phase: str,
        reason: str,
        replacement_key=None,
        changed=(),
        duration_ms: float | None = None,
    ) -> None:
        print_navigation_cancellation(
            phase=phase,
            reason=reason,
            changed=changed,
            duration_ms=duration_ms,
            request_label=self._job_label(key),
            replacement_label=(self._job_label(replacement_key) if replacement_key is not None else None),
            worker="campaign_route",
        )

    def _cancel_job(self, key, job, *, reason: str, replacement_key=None, phase: str = "requested") -> None:
        job["budget"].cancel(reason)
        if not job.get("cancellation_reported", False):
            self._emit_cancellation(
                key=key,
                phase=phase,
                reason=reason,
                replacement_key=replacement_key,
                changed=("priority",) if replacement_key is not None else (),
                duration_ms=(time.monotonic() - job["started_at"]) * 1000.0,
            )
            job["cancellation_reported"] = True

    def _run(self, operation, budget, key):
        # Navigation's trace/profiler hooks refer to the mutable frame trace
        # and process-wide timing state. Suppress those hooks only on this
        # worker; the route calculation itself remains unchanged.
        job = self._jobs.get(key)
        queued_ms = (time.monotonic() - job["started_at"]) * 1000.0 if job and "started_at" in job else None
        with suppress_background_instrumentation():
            search_telemetry.begin()
            budget.check()
            try:
                accepts_budget = bool(inspect.signature(operation).parameters)
            except (TypeError, ValueError):
                accepts_budget = False
            try:
                return operation(budget) if accepts_budget else operation()
            except TimeoutError as error:
                # The timeout is reported later on the frame thread, which cannot see this worker's tally.
                try:
                    waited = "unknown" if queued_ms is None else f"{queued_ms:.0f}"
                    error.search_stats = f"queued_ms={waited} {search_telemetry.summary()}"
                except AttributeError:
                    pass
                if budget.cancelled and not self._job_was_reported(key):
                    self._emit_cancellation(
                        key=key,
                        phase="terminal",
                        reason=str(error),
                        duration_ms=None,
                    )
                raise

    def _job_was_reported(self, key) -> bool:
        job = self._jobs.get(key)
        return bool(job and job.get("cancellation_reported", False))

    @staticmethod
    def _key_digest(key) -> str:
        """Return a compact stable identifier for route-job diagnostics."""

        return hashlib.sha1(repr(key).encode("utf-8", errors="replace")).hexdigest()[:12]

    @classmethod
    def _key_domain(cls, key) -> str:
        domain = cls._job_domain(key)
        return domain or "unknown"

    def poll(self, key, operation, *, priority: int = 1, timeout_seconds: float | None = None):
        """Return ``pending``/``complete``/``error`` for the requested job."""

        cached = self._completed.get(key)
        if cached is not None:
            value, error = cached
            return "error" if error is not None else "complete", value, error

        job = self._jobs.get(key)
        if job is not None:
            if job["future"].done():
                return self._harvest(key, job)
            if time.monotonic() >= job["budget"].deadline:
                reason = f"background route search exceeded {job['budget'].timeout_seconds:g} second budget"
                if self._key_domain(key) == "recovery":
                    # Recovery planning can already have a valid incumbent
                    # when a later Center candidate exceeds the wall-clock
                    # budget. Let the worker observe cancellation and return
                    # that partial RouteRecovery instead of discarding the
                    # whole candidate batch here.
                    if not job.get("timeout_requested", False):
                        self._cancel_job(key, job, reason=reason, phase="requested")
                        job["timeout_requested"] = True
                        diagnostic_print(
                            lambda: (
                                "BACKGROUND_ROUTE_JOB: "
                                "event='timeout' "
                                f"domain={self._key_domain(key)!r} key_digest={self._key_digest(key)!r} "
                                f"elapsed_ms={(time.monotonic() - job['started_at']) * 1000.0:.1f} "
                                "action='harvest_partial_recovery'"
                            ),
                            trace=True,
                            prefix="BACKGROUND_ROUTE_JOB",
                        )
                    if job["future"].cancel():
                        # A queued job has no incumbent to preserve. Retain
                        # the historical terminal error behavior for this
                        # case rather than resubmitting the canceled work.
                        error = TimeoutError(reason)
                        self._jobs.pop(key, None)
                        self._completed[key] = (None, error)
                        self._emit_cancellation(
                            key=key,
                            phase="terminal",
                            reason=str(error),
                            duration_ms=(time.monotonic() - job["started_at"]) * 1000.0,
                        )
                        return "error", None, error
                    return "pending", None, None

                self._cancel_job(key, job, reason=reason, phase="terminal")
                error = TimeoutError(reason)
                # A running thread cannot be force-killed safely. Retain it
                # until it observes cancellation, but make the timeout a
                # terminal result for this request immediately.
                self._completed[key] = (None, error)
                if job["future"].cancel():
                    self._jobs.pop(key, None)
                diagnostic_print(
                    lambda: (
                        "BACKGROUND_ROUTE_JOB: "
                        "event='timeout' "
                        f"domain={self._key_domain(key)!r} key_digest={self._key_digest(key)!r} "
                        f"elapsed_ms={(time.monotonic() - job['started_at']) * 1000.0:.1f} "
                        f"active_jobs={len(self._jobs)!r} completed_jobs={len(self._completed)!r}"
                    ),
                    trace=True,
                    prefix="BACKGROUND_ROUTE_JOB",
                )
                return "error", None, error
            return "pending", None, None

        # Keep one logical worker owner at a time. A completed future that has
        # not been harvested still owns the result boundary: letting another
        # domain consume the slot would make the owner lose its completion
        # event. A higher-priority request may harvest that completed result,
        # or cancel a running lower-priority request, but it never queues work
        # behind the canceled future.
        for other_key, other in tuple(self._jobs.items()):
            if other["future"].done():
                current_domain = self._key_domain(key)
                other_domain = self._key_domain(other_key)
                domain_owner_must_harvest = (
                    other_domain is not None and current_domain != other_domain and priority >= other["priority"]
                )
                if not domain_owner_must_harvest:
                    self._harvest(other_key, other)
                else:
                    return "pending", None, None

        active_jobs = tuple(self._jobs.items())
        if active_jobs:
            higher_priority_job = False
            for other_key, other in active_jobs:
                if other["priority"] <= priority:
                    # Equal or higher-priority work owns the single route
                    # worker. Do not enqueue a second request behind it.
                    return "pending", None, None
                reason = "higher-priority campaign route request superseded the active request"
                self._cancel_job(
                    other_key,
                    other,
                    reason=reason,
                    replacement_key=key,
                )
                higher_priority_job = True
                if other["future"].cancel():
                    self._jobs.pop(other_key, None)
            if higher_priority_job and self._jobs:
                self._deferred[key] = (operation, priority, timeout_seconds)
                diagnostic_print(
                    lambda: (
                        "BACKGROUND_ROUTE_JOB: "
                        "event='deferred' reason='waiting_for_superseded_worker' "
                        f"domain={self._key_domain(key)!r} key_digest={self._key_digest(key)!r} "
                        f"priority={priority!r} active_jobs={len(self._jobs)!r}"
                    ),
                    trace=True,
                    prefix="BACKGROUND_ROUTE_JOB",
                )
                return "pending", None, None

        deferred = self._deferred.pop(key, None)
        if deferred is not None:
            operation, priority, timeout_seconds = deferred
        effective_timeout = self.DEFAULT_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
        budget = _RoutePlanningBudget(effective_timeout)
        future = self._executor.submit(self._run, operation, budget, key)
        self._jobs[key] = {
            "future": future,
            "budget": budget,
            "priority": priority,
            "started_at": time.monotonic(),
            "cancellation_reported": False,
        }
        diagnostic_print(
            lambda: (
                "BACKGROUND_ROUTE_JOB: "
                "event='submitted' "
                f"domain={self._key_domain(key)!r} key_digest={self._key_digest(key)!r} "
                f"priority={priority!r} timeout_seconds={effective_timeout!r} "
                f"active_jobs={len(self._jobs)!r} completed_jobs={len(self._completed)!r}"
            ),
            trace=True,
            prefix="BACKGROUND_ROUTE_JOB",
        )
        return "pending", None, None

    def _harvest(self, key, job):
        elapsed_ms = (time.monotonic() - job["started_at"]) * 1000.0
        try:
            value = job["future"].result()
            error = None
        except Exception as caught:
            value = None
            error = caught
        self._jobs.pop(key, None)
        if (
            error is not None
            and job.get("timeout_requested", False)
            and not job.get("terminal_timeout_reported", False)
        ):
            self._emit_cancellation(
                key=key,
                phase="terminal",
                reason=str(error),
                duration_ms=elapsed_ms,
            )
            job["terminal_timeout_reported"] = True
        # A discarded running job may finish after its request has been
        # superseded. Do not make that stale result look like a valid cache
        # hit if a caller happens to poll the old key during cleanup.
        if not job.get("discarded", False):
            self._completed[key] = (value, error)
        diagnostic_print(
            lambda: (
                "BACKGROUND_ROUTE_JOB: "
                f"event={'error' if error is not None else 'complete'!r} "
                f"domain={self._key_domain(key)!r} key_digest={self._key_digest(key)!r} "
                f"elapsed_ms={elapsed_ms:.1f} exception_type={type(error).__name__ if error else None!r} "
                f"exception={error!r} traceback={traceback.format_exc() if error is not None else None!r} "
                f"partial_result={bool(getattr(value, 'calculation_timed_out', False))!r} "
                f"active_jobs={len(self._jobs)!r} completed_jobs={len(self._completed)!r}"
            ),
            trace=True,
            prefix="BACKGROUND_ROUTE_JOB",
        )
        return "error" if error is not None else "complete", value, error

    def discard(self, key) -> None:
        """Forget a completed/retired request before an explicit retry."""

        self._completed.pop(key, None)
        self._deferred.pop(key, None)
        job = self._jobs.get(key)
        if job is not None:
            self._cancel_job(
                key,
                job,
                reason="campaign route request discarded by caller",
            )
            if job["future"].done():
                self._jobs.pop(key, None)
            elif job["future"].cancel():
                # A queued job has not started and can be removed from the
                # executor immediately. Leaving it queued lets stale route
                # analyses run one after another behind the current request.
                self._jobs.pop(key, None)
            else:
                # A running thread cannot be force-killed safely. Keep its
                # logical slot until it observes cancellation so a timeout
                # retry cannot submit a duplicate search while the stale
                # worker is still consuming CPU. Remove it as soon as the
                # future finishes; otherwise repeated frame-boundary
                # invalidations accumulate completed stale jobs forever.
                job["discarded"] = True

                def cleanup(future, *, key=key):
                    current = self._jobs.get(key)
                    if current is not None and current.get("future") is future and current.get("discarded"):
                        self._jobs.pop(key, None)

                job["future"].add_done_callback(cleanup)

    def is_pending(self, key) -> bool:
        """Return whether a request still has a running worker."""

        job = self._jobs.get(key)
        return job is not None and not job["future"].done()

    def elapsed_seconds(self, key) -> float | None:
        """Return elapsed worker time for a pending diagnostic, if present."""

        job = self._jobs.get(key)
        if job is None:
            return None
        return max(0.0, time.monotonic() - job["started_at"])

    @staticmethod
    def _job_domain(key):
        if isinstance(key, tuple) and key and key[0] in {"recovery", "analysis"}:
            return key[0]
        return None

    def close(self) -> None:
        """Stop accepting route jobs when an embedding discards the mode."""

        self._executor.shutdown(wait=False, cancel_futures=True)


def _overworld_position_is_coherent(overworld) -> bool:
    """Return whether the observed avatar position belongs to the map model.

    During a map connection Emerald can publish the destination map header
    before it publishes a valid destination coordinate (for example ``y ==
    -1``).  That observation is useful to the transition executor, but it is
    not safe input for campaign readiness or recovery route selection.
    """
    tile_at = getattr(overworld, "tile_at", None)
    if not callable(tile_at):
        # Lightweight test/dry-run observations may not expose topology. Keep
        # their historical behavior and let the normal readiness checks apply.
        return True
    coordinates = getattr(overworld, "player_coordinates", None)
    if not isinstance(coordinates, tuple) or len(coordinates) != 2:
        return False
    try:
        return tile_at(coordinates) is not None
    except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
        return False


_reported_incoherent_positions: set = set()


def _report_incoherent_position(overworld) -> None:
    """Say once per (map, tile) what the bot's tile model holds when it cannot find the avatar in it.

    Stalls at the Petalburg Center door and outside it sat on "avatar coordinate is not present in current overworld topology" for the rest of the run
    while an offline load of the same state found the tile. The live tile grid is what differs, so print its map, extent and size.
    """

    try:
        coordinates = getattr(overworld, "player_coordinates", None)
        map_id = getattr(overworld, "map_id", None)
        key = (map_id, coordinates)
        if key in _reported_incoherent_positions:
            return
        _reported_incoherent_positions.add(key)
        tiles = tuple(getattr(overworld, "tiles", ()) or ())
        xs = [tile.location[1][0] for tile in tiles if getattr(tile, "location", None)]
        ys = [tile.location[1][1] for tile in tiles if getattr(tile, "location", None)]
        maps = sorted({tile.location[0] for tile in tiles if getattr(tile, "location", None)})
        print_always(
            lambda: (
                f"OVERWORLD_INCOHERENT_POSITION: map={map_id!r} player={coordinates!r} tiles={len(tiles)} tile_maps={maps!r} "
                f"x={(min(xs), max(xs)) if xs else None} y={(min(ys), max(ys)) if ys else None} "
                f"controllable={getattr(overworld, 'controllable', None)!r} transition={getattr(overworld, 'transition_in_progress', None)!r}"
            )
        )
    except Exception:  # a diagnostic never changes a decision
        pass


def _require_planning_route_tables(state) -> None:
    """Raise ``PlanningRoutePending`` (requesting the builds) when an asynchronous planning pass would need a route table from the player's tile
    that is not built yet: with and without Surf, the two sets ``_walkable_route`` asks for. Nothing to check outside an ``"async"`` pass.
    """

    if planning_pass_mode() != "async":
        return
    try:
        if not state.coordinates.is_known or not state.raw_map.is_known:
            return
        from modules.nuzlocke.walking_capabilities import walking_capabilities

        source_map = state.raw_map.value
        coordinate = tuple(state.coordinates.value)
        capabilities = frozenset(walking_capabilities(state))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return  # the planner itself decides what an unreadable position means
    if not planning_tables_ready(source_map, coordinate, (capabilities, capabilities | {"surf"})):
        raise PlanningRoutePending(f"route tables from {source_map!r} {coordinate!r} are still being built")


class CampaignProgressionMode(BotMode):
    """Bot mode that delegates each frame to observation-driven campaign planning."""

    # Opt in to the last-resort Potion bridge for poisoned members (``PoisonBridgeListener``).
    poison_bridge_enabled = True
    # Take back any item the bot did not give on purpose (``HeldItemListener``): Pickup results and items a caught Pokémon held.
    held_item_maintenance_enabled = True

    @staticmethod
    def name() -> str:
        """Return the user-facing mode name."""

        return "Campaign Progression"

    @staticmethod
    def is_selectable() -> bool:
        """Return whether the active ROM supports Emerald campaign execution."""

        from modules.game_profile import campaign_profile_for

        return campaign_profile_for(context.rom) is not None

    def owns_evolution_policy(self) -> bool:
        """Let campaign strategy decide evolution independently of the profile."""

        return True

    def on_pokemon_evolving_after_battle(self, pokemon, party_index: int) -> bool:
        """Allow useful evolutions while preserving pre-evolution-only moves.

        The ROM presents this callback after the level-up move window. If the
        pre-evolution has a later level-up move that the target species never
        learns, the campaign delays the evolution and gets another chance at
        the next level. Otherwise the stronger species is preferred.
        """

        species = getattr(pokemon, "species", None)
        level = getattr(pokemon, "level", None)
        evolutions = tuple(
            evolution
            for evolution in getattr(species, "evolutions", ())
            if str(getattr(evolution, "method", "")).startswith("level")
        )
        if not evolutions or not isinstance(level, int):
            return True

        try:
            target_species = tuple(get_species_by_index(evolution.target_species_index) for evolution in evolutions)
        except (KeyError, IndexError, TypeError, ValueError):
            return True

        target_moves = {
            entry.move.name
            for target in target_species
            for entry in getattr(getattr(target, "learnset", None), "level_up", ())
        }
        banned_moves = set(getattr(getattr(getattr(context, "config", None), "battle", None), "banned_moves", ()))
        protected_move = next(
            (
                entry.move
                for entry in getattr(getattr(species, "learnset", None), "level_up", ())
                if entry.level > level and entry.move.name not in target_moves and entry.move.name not in banned_moves
            ),
            None,
        )
        if protected_move is not None:
            context.message = (
                f"Delaying {pokemon.name}'s evolution to preserve {protected_move.name}, "
                "which its evolved form does not learn."
            )
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_EVOLUTION_DECISION: "
                    f"allowed=False party_index={party_index} pokemon={pokemon.name!r} "
                    f"species={species.name!r} move={protected_move.name!r} "
                    f"targets={[target.name for target in target_species]!r}"
                ),
                trace=True,
            )
            return False

        diagnostic_print(
            lambda: (
                "CAMPAIGN_EVOLUTION_DECISION: "
                f"allowed=True party_index={party_index} pokemon={pokemon.name!r} "
                f"species={species.name!r} targets={[target.name for target in target_species]!r}"
            ),
            trace=True,
        )
        return True

    def on_whiteout(self) -> bool:
        """Resume from a recoverable whiteout using a living PC Pokémon."""

        self._whiteout_continuation_pending = True
        context.message = "Whiteout recovered; replacing the fainted party from the PC."
        return True

    # While the campaign is complete the mode idles and re-evaluates this often (frames; about 4 s at 1x).
    COMPLETE_RECHECK_FRAMES = 240

    def __init__(self):
        """Create the campaign controller and readiness scheduler."""

        self._readiness_policy = CampaignReadinessPolicy(engage_all_trainers=_engage_all_trainers())
        self._readiness_scheduler = ReadinessObservationScheduler(
            self._readiness_input,
            self._cheap_readiness_context,
            max_age_ticks=15,
            transient_context=self._readiness_transient_context,
        )
        self.controller = CampaignController(
            runtime_campaign_state,
            selector=self._select_campaign,
            readiness_provider=self._readiness_scheduler.observe,
            # CampaignPlan owns recovery selection.  There is deliberately no
            # fallback here that can reopen the healing catalog or select a
            # different Center after the plan has been composed.
            recovery_factory=execute_campaign_recovery,
            readiness_policy=self._readiness_policy,
        )
        self._readiness_evaluated = False
        self._campaign_selection_key = None
        self._campaign_selection = None
        self._campaign_boundary_context_seen = False
        self._last_campaign_boundary_context = None
        self._active_battle_wild: bool | None = None
        # Battle teardown clears the transient opponent projection before this
        # mode receives the outcome. Keep every route/ROM alias latched at the
        # battle-start boundary so a confirmed win can prune the frontier.
        self._active_trainer_checkpoints: tuple = ()
        # Whiteout is not necessarily a failed run. When the runtime observes
        # a living PC roster, the listener leaves the player at the Center and
        # this mode replaces the fainted party before campaign planning resumes.
        self._whiteout_continuation_pending = False
        # The battle listener can hand control back before the snapshot
        # observer publishes its faint event. Retain stable identities across
        # that narrow boundary so Center recovery can place them in the death
        # record box after healing.
        self._pending_fainted_identities: set[PokemonIdentity] = set()
        self._lead_handoff_pending = False
        # Recovery and opportunistic route analysis share one worker so a
        # stale search cannot queue behind a newer one indefinitely.
        self._background_route_planner = _SingleFlightBackgroundPlanner()
        # A player coordinate changes on every walking frame. Keep one
        # in-flight analysis for the same map/objective/hazard envelope. The
        # tactical controller validates the exact start before executing the
        # resulting movement, so walking does not require rebuilding this
        # advisory comparison every frame.
        self._pending_route_analysis = None
        # Route safety analysis is an envelope observation.  The tactical
        # navigator still validates every movement plan against the live
        # position, but the expensive campaign analysis should not be
        # discarded and rebuilt just because the avatar walked one tile.
        self._route_analysis_anchor = None
        self._prepared_recovery_request = None
        self._prepared_recovery_anchor = None
        self._recovery_reusable = None
        self._last_recovery_request_panel_key = None
        self._last_recovery_destination_panel_key = None
        self._last_recovery_calculation_panel_key = None
        self._advisory_route_retry_deadlines = {}
        self._advisory_route_retry_notices = set()

    def _clear_background_route_state(self) -> None:
        """Discard frame-bound recovery inputs after a semantic boundary."""

        prepared = getattr(self, "_prepared_recovery_request", None)
        planner = getattr(self, "_background_route_planner", None)
        if planner is not None and hasattr(prepared, "key"):
            planner.discard(("recovery", prepared.key))
        pending_analysis = getattr(self, "_pending_route_analysis", None)
        if planner is not None and pending_analysis is not None:
            planner.discard(pending_analysis["key"])
        self._pending_route_analysis = None
        self._route_analysis_anchor = None
        self._prepared_recovery_request = None
        self._prepared_recovery_anchor = None
        self._recovery_reusable = None
        self._last_recovery_calculation_panel_key = None
        getattr(self, "_advisory_route_retry_deadlines", {}).clear()
        getattr(self, "_advisory_route_retry_notices", set()).clear()

    @staticmethod
    def _recovery_anchor():
        """Return the live location boundary for one recovery calculation.

        The prepared request contains the exact starting coordinate.  A
        running worker is allowed to finish when a transient snapshot moves
        within the same map, but a completed request is retired before a new
        coordinate is planned.  This preserves route correctness without
        turning each pending frame into a new search.
        """

        runtime = getattr(context, "nuzlocke_runtime", None)
        snapshot = getattr(runtime, "latest_snapshot", None)
        player = getattr(snapshot, "player", None)
        if player is None:
            return None
        return (
            getattr(player, "map_group", None),
            getattr(player, "map_number", None),
            getattr(player, "coordinates", None),
        )

    def _select_campaign(self, state):
        """Reuse map-level planning until a relevant campaign fact changes."""

        planning_key = campaign_planning_signature(state)
        restock_deferral = getattr(context, "campaign_restock_deferral", None)
        # Restock deferral is a transient execution fact. It intentionally
        # lives outside CampaignState, but it must still invalidate a cached
        # restock selection or the controller will remount the same objective
        # on the next frame.
        blocked = getattr(context, "campaign_blocked_objectives", None)
        key = (
            planning_key
            if restock_deferral is None
            else (planning_key, ("campaign_restock_deferral", restock_deferral))
        )
        if isinstance(blocked, dict) and blocked:
            # An optional objective the controller gave up on must invalidate a cached selection that still names it.
            key = (key, ("campaign_blocked_objectives", tuple(sorted(blocked))))
        if key == self._campaign_selection_key and self._campaign_selection is not None:
            cached_objective = getattr(self._campaign_selection, "objective", None)
            if cached_objective is None:
                return self._campaign_selection
            try:
                completion = cached_objective.completion.evaluate(state)
            except (AttributeError, RuntimeError, TypeError, ValueError):
                # A partially observed state or a test seam may not expose a
                # usable completion predicate. Preserve the existing cache in
                # that case; the normal planning call remains the authority
                # when the signature changes.
                return self._campaign_selection
            if completion.status is not FactStatus.KNOWN or completion.value is not True:
                return self._campaign_selection

            # A capability can publish an authoritative completion fact and
            # request a frontier refresh before the next planning signature is
            # rebuilt. Never remount the just-completed objective from that
            # stale selection. Replan immediately even when the signature is
            # unchanged because the completion predicate is the execution
            # boundary's source of truth.
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_SELECTION_CACHE_INVALIDATE: "
                    f"objective={cached_objective.objective_id!r} "
                    f"completion_status={completion.status.value!r} "
                    f"completion_value={completion.value!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_SELECTION_CACHE_INVALIDATE",
            )
            self._campaign_selection_key = None
            self._campaign_selection = None
        with planning_pass():
            # The planner's port-checked routes start from the player's tile; while their tables are still building the whole pass waits
            # (``PlanningRoutePending``, handled by the controller), instead of searching them one destination at a time on this thread.
            _require_planning_route_tables(state)
            selection = plan_campaign(state)
        self._campaign_selection_key = key
        self._campaign_selection = selection
        return selection

    def _observe_route_recovery_async(
        self, *, candidate_limit: int | None = None, critical: bool = False
    ) -> RouteRecovery:
        """Prepare recovery on the frame thread and search it in one worker."""

        # Most unit-level callers construct the mode with ``__new__`` to
        # exercise readiness in isolation. Preserve their synchronous seam;
        # the live mode always initializes the background planner.
        planner = getattr(self, "_background_route_planner", None)
        if planner is None:
            return observe_route_recovery(candidate_limit=candidate_limit)
        anchor = self._recovery_anchor()
        if getattr(context, "campaign_recovery_research_requested", False):
            # The fallback ladder is holding: forget the failed search and run it again from scratch (widening restarts at zero).
            context.campaign_recovery_research_requested = False
            self._recovery_failed_state = None
            self._recovery_retry_not_before = None
            if getattr(self, "_prepared_recovery_request", None) is not None and hasattr(
                self._prepared_recovery_request, "key"
            ):
                planner.discard(("recovery", self._prepared_recovery_request.key))
            self._prepared_recovery_request = None
        retry_gate = getattr(self, "_recovery_retry_not_before", None)
        if retry_gate is not None and time.monotonic() < retry_gate:
            return RouteRecovery(
                observation_available=False,
                observation_error="recovery_retry_waiting",
                calculation_pending=True,
            )
        reusable = getattr(self, "_recovery_reusable", None)
        if (
            not critical
            and reusable is not None
            and anchor is not None
            and reusable[0] == anchor[:2]
            and time.monotonic() - reusable[1] < _RECOVERY_REUSE_SECONDS
        ):
            return reusable[2]
        prepared = self._prepared_recovery_request
        prepared_key = ("recovery", prepared.key) if hasattr(prepared, "key") else None
        same_map = (
            prepared is not None
            and self._prepared_recovery_anchor is not None
            and anchor is not None
            and self._prepared_recovery_anchor[:2] == anchor[:2]
        )
        pending_same_map_request = same_map and planner.is_pending(prepared_key)
        if (
            prepared is None
            or self._prepared_recovery_anchor != anchor
            or getattr(prepared, "critical", False) is not critical
        ) and not pending_same_map_request:
            if prepared_key is not None:
                planner.discard(prepared_key)
            try:
                # A search that failed everywhere from this tile is retried over a wider set of maps (``_widen_recovery_maps``).
                failed = getattr(self, "_recovery_failed_state", None)
                widen = failed[1] if failed is not None and failed[0] == anchor else 0
                prepared = prepare_route_recovery(candidate_limit=candidate_limit, critical=critical, widen=widen)
            except Exception as error:
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RECOVERY_PREPARATION_FAILURE: "
                        f"exception_type={type(error).__name__!r} exception={error!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_RECOVERY_PREPARATION_FAILURE",
                )
                return RouteRecovery(observation_available=False, observation_error=str(error))
            self._prepared_recovery_request = prepared if hasattr(prepared, "key") else None
            self._prepared_recovery_anchor = anchor
            if hasattr(prepared, "ordered_sources"):
                request_panel_key = (
                    anchor,
                    critical,
                    tuple(
                        (
                            getattr(source, "source_id", None),
                            getattr(source, "outdoor_location", None),
                        )
                        for _, source in prepared.ordered_sources
                    ),
                )
                if request_panel_key != self._last_recovery_request_panel_key:
                    self._last_recovery_request_panel_key = request_panel_key
                    print_recovery_request(
                        location=getattr(prepared, "location", anchor),
                        critical=critical,
                        reason=(
                            "party HP/status reached the critical recovery threshold"
                            if critical
                            else "party reached the opportunistic recovery threshold"
                        ),
                        candidate_count=len(prepared.ordered_sources),
                        destinations=(
                            getattr(source, "source_id", None) or repr(getattr(source, "outdoor_location", None))
                            for _, source in prepared.ordered_sources
                        ),
                    )
        if isinstance(prepared, RouteRecovery):
            return prepared

        # A search that keeps timing out at one budget will keep timing out at it
        # (run 13 stalled after a recovery search exceeded 15 s). Each consecutive
        # timeout doubles the next budget, up to a ceiling; a completed search
        # resets it.
        timeouts = getattr(self, "_recovery_consecutive_timeouts", 0)
        recovery_budget = min(
            _RECOVERY_ROUTE_SEARCH_TIMEOUT_SECONDS * (2**timeouts),
            _RECOVERY_ROUTE_SEARCH_TIMEOUT_CEILING_SECONDS,
        )
        status, result, error = planner.poll(
            ("recovery", prepared.key),
            lambda budget, prepared=prepared: plan_route_recovery(prepared, cancel_check=budget.check),
            priority=0 if critical else 1,
            timeout_seconds=recovery_budget,
        )
        if status == "pending":
            elapsed_getter = getattr(planner, "elapsed_seconds", None)
            elapsed_seconds = elapsed_getter(("recovery", prepared.key)) if callable(elapsed_getter) else None
            calculation_panel_key = ("pending", prepared.key)
            if calculation_panel_key != getattr(self, "_last_recovery_calculation_panel_key", None):
                self._last_recovery_calculation_panel_key = calculation_panel_key
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RECOVERY_CALCULATION: "
                        f"state='pending' request_key={prepared.key!r} "
                        f"elapsed_ms={elapsed_seconds * 1000.0 if elapsed_seconds is not None else None!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_RECOVERY_CALCULATION",
                )
            return RouteRecovery(
                observation_available=False,
                observation_error="route_calculation_pending",
                calculation_pending=True,
            )
        if error is not None:
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_RECOVERY_CALCULATION: "
                    f"state='error' exception_type={type(error).__name__!r} exception={error!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_RECOVERY_CALCULATION",
            )
            destination_diagnostics = tuple(getattr(error, "candidate_diagnostics", ()) or ())
            destination_panel_key = (prepared.key, repr(destination_diagnostics), "error")
            if destination_diagnostics and destination_panel_key != self._last_recovery_destination_panel_key:
                self._last_recovery_destination_panel_key = destination_panel_key
                print_recovery_destinations(destination_diagnostics)
            timed_out = isinstance(error, TimeoutError)
            if timed_out:
                self._recovery_consecutive_timeouts = getattr(self, "_recovery_consecutive_timeouts", 0) + 1
                print_always(
                    lambda: (
                        "CAMPAIGN_RECOVERY_SEARCH_TIMEOUT: "
                        f"consecutive={self._recovery_consecutive_timeouts} "
                        f"next_budget_seconds="
                        f"{min(_RECOVERY_ROUTE_SEARCH_TIMEOUT_SECONDS * 2 ** self._recovery_consecutive_timeouts, _RECOVERY_ROUTE_SEARCH_TIMEOUT_CEILING_SECONDS):g}"
                    )
                )
            all_destinations_failed = (
                not timed_out
                and bool(destination_diagnostics)
                and all(getattr(item, "outcome", None) == "failed" for item in destination_diagnostics)
            )
            if all_destinations_failed:
                previous = getattr(self, "_recovery_failed_state", None)
                failures = previous[1] + 1 if previous is not None and previous[0] == anchor else 1
                self._recovery_failed_state = (anchor, failures)
                if failures <= _RECOVERY_FAILED_RETRIES:
                    wait = _RECOVERY_FAILED_RETRY_SECONDS * failures
                    self._recovery_retry_not_before = time.monotonic() + wait
                    print_always(
                        lambda: (
                            "CAMPAIGN_RECOVERY_RETRY: every destination failed from this tile; searching again from a fresh "
                            f"observation attempt={failures}/{_RECOVERY_FAILED_RETRIES} wait_s={wait:g} "
                            f"destinations={len(destination_diagnostics)}"
                        )
                    )
                    planner.discard(("recovery", prepared.key))
                    self._clear_background_route_state()
                    return RouteRecovery(
                        observation_available=False,
                        observation_error=str(error),
                        calculation_timed_out=True,
                        candidate_diagnostics=destination_diagnostics,
                    )
            if all_destinations_failed:
                # The retries over widening map sets failed as well: this is the answer for this tile, so it is reported as one
                # (``search_failed``) instead of as an observation that might still arrive. Readiness then sees the recovery capability as
                # UNAVAILABLE rather than UNKNOWN, and the controller's escalation ladder owns what happens next.
                return RouteRecovery(
                    observation_available=True,
                    observation_error=str(error),
                    search_failed=True,
                    candidate_diagnostics=destination_diagnostics,
                )
            candidate_search_incomplete = any(
                getattr(item, "outcome", None) in {"pruned", "pending", "timed_out"} for item in destination_diagnostics
            )
            if timed_out or candidate_search_incomplete:
                planner.discard(("recovery", prepared.key))
                self._clear_background_route_state()
            return RouteRecovery(
                # A non-empty catalog is not evidence that a route was
                # found. Reporting it as available makes readiness return
                # RECOVER even though CampaignPlan has no executable
                # RecoveryStop, producing a false campaign block.
                # Treat worker failures as unavailable observations so the
                # same request can be retried after a transient boundary.
                observation_available=timed_out,
                observation_error=str(error),
                calculation_timed_out=timed_out or candidate_search_incomplete,
                candidate_diagnostics=destination_diagnostics,
            )
        self._recovery_consecutive_timeouts = 0
        self._recovery_failed_state = None
        self._recovery_retry_not_before = None
        calculation_panel_key = (
            "complete",
            prepared.key,
            getattr(result, "center_location", None),
            getattr(result, "distance_to_center", None),
        )
        if calculation_panel_key != getattr(self, "_last_recovery_calculation_panel_key", None):
            self._last_recovery_calculation_panel_key = calculation_panel_key
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_RECOVERY_CALCULATION: "
                    f"state='complete' center={getattr(result, 'center_location', None)!r} "
                    f"distance={getattr(result, 'distance_to_center', None)!r} "
                    f"calculation_timed_out={getattr(result, 'calculation_timed_out', False)!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_RECOVERY_CALCULATION",
            )
            selected_route = getattr(result, "route", None)
            selected_metrics = getattr(selected_route, "metrics", None)
            print_recovery_handoff(
                phase="calculation_complete",
                start=getattr(prepared, "location", None),
                destination=getattr(result, "center_location", None),
                source_id=getattr(getattr(result, "healing_source", None), "source_id", None),
                route_actions=(len(getattr(selected_route, "actions", ())) if selected_route is not None else None),
                route_cost=getattr(selected_metrics, "total_route_cost", None),
                detail=(
                    "partial recovery route calculated after candidate timeout; " "awaiting campaign controller mount"
                    if getattr(result, "calculation_timed_out", False)
                    else "recovery route calculated; awaiting campaign controller mount"
                ),
            )
        destination_diagnostics = tuple(getattr(result, "candidate_diagnostics", ()) or ())
        destination_panel_key = (prepared.key, repr(destination_diagnostics))
        if destination_panel_key != self._last_recovery_destination_panel_key:
            self._last_recovery_destination_panel_key = destination_panel_key
            print_recovery_destinations(destination_diagnostics)
        if (
            not critical
            and anchor is not None
            and getattr(result, "center_available", False)
            and not getattr(result, "calculation_timed_out", False)
        ):
            self._recovery_reusable = (anchor[:2], time.monotonic(), result)
        else:
            self._recovery_reusable = None
        return result

    @staticmethod
    def _route_analysis_envelope_key(world, goal, candidates) -> tuple:
        """Return inputs that remain stable while walking one route envelope."""
        _blocked, transitions = world.revision_key()
        # ``NavigationWorld`` overlays live NPC occupancy on top of the ROM
        # tile catalog.  That occupancy changes as a wandering NPC moves, but
        # it is already revalidated by the tactical planner before each input.
        # Including it here turns a stable campaign analysis into a new search
        # every frame. Keep static collision topology in the envelope and let
        # the live tactical plan own transient occupancy.
        tiles = getattr(world, "tiles", {})
        static_tiles = getattr(tiles, "_static_tiles", tiles)
        static_blocked = tuple(
            sorted(
                (location[1] for location, tile in static_tiles.items() if getattr(tile, "blocked", False)),
                key=repr,
            )
        )
        # Trainer state is live perception.  It can change while the player
        # remains on the same map and without changing tile occupancy or warp
        # revisions: an object can spawn, turn, become defeated, or expose a
        # newly decoded sight line.  Reusing an analysis across that boundary
        # can route through a trainer using stale safety evidence.
        trigger_revision = tuple(
            sorted(
                [
                    (
                        getattr(trigger, "trigger_id", None),
                        getattr(trigger, "affordance_id", None),
                        getattr(trigger, "hazard_kind", None),
                        getattr(trigger, "condition_active", None),
                        getattr(trigger, "trainer_defeated", None),
                        tuple(sorted(getattr(trigger, "hazard_locations", ()) or (), key=repr)),
                    )
                    for trigger in getattr(world, "triggers", ())
                ],
                key=repr,
            )
        )
        return (
            repr(goal),
            tuple(repr(candidate) for candidate in candidates),
            getattr(world, "running_shoes", None),
            getattr(world, "player_elevation", None),
            getattr(world, "surfing", None),
            transitions,
            static_blocked,
            trigger_revision,
        )

    @classmethod
    def _route_analysis_key(cls, world, start, goal, candidates) -> str:
        """Build an envelope key for one immutable route/hazard observation."""

        # The route result is used to publish trainer hazards and compare
        # campaign-level alternatives.  Movement execution remains exact
        # start-position work owned by AgentControlLoop.  Keeping the
        # background key independent of the current tile prevents a walking
        # campaign from superseding its own analysis every frame.
        return repr(cls._route_analysis_envelope_key(world, goal, candidates))

    def _analyze_route_async(
        self,
        world,
        graph,
        start,
        goal,
        candidates,
        *,
        tactical_goal=None,
        allow_without_tactical_owner=False,
    ):
        """Run opportunistic route composition without blocking a frame.

        A completed recovery route is itself the executable owner while the
        controller is waiting for the parent-route comparison.  In that
        boundary there is intentionally no mounted tactical loop to guard,
        so continuation analysis must be allowed to start from the campaign
        readiness worker.
        """

        active_loop = getattr(context, "active_agent_control_loop", None)
        active_loop_goal = getattr(active_loop, "_goal", None)
        tactical_owner_goal = (
            active_loop_goal if _campaign_goal_owns_trainer_exposure(active_loop_goal) else tactical_goal
        )
        trainer_owner_id = _campaign_trainer_id(tactical_owner_goal)
        trainer_checkpoint = trainer_checkpoint_for_id(trainer_owner_id)
        if trainer_owner_id is not None and trainer_checkpoint is not None:
            campaign_facts = _runtime_campaign_facts_or_none()
            if not _checkpoint_is_cleared(campaign_facts, trainer_checkpoint):
                pending = getattr(self, "_pending_route_analysis", None)
                planner = getattr(self, "_background_route_planner", None)
                if pending is not None and planner is not None:
                    planner.discard(pending["key"])
                self._pending_route_analysis = None
                self._route_analysis_anchor = None
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_ROUTE_ANALYSIS: "
                        f"state='deferred' owner='trainer' trainer={trainer_owner_id!r} "
                        "reason='unresolved trainer choke point owns tactical route'"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_ROUTE_ANALYSIS",
                )
                return None, False, False

        planner = getattr(self, "_background_route_planner", None)
        if planner is None:
            return (
                RouteCostAnalyzer(
                    world,
                    graph=graph,
                    max_expansions=_RECOVERY_ROUTE_ANALYSIS_MAX_EXPANSIONS,
                ).analyze(start, goal, candidates),
                False,
                False,
            )

        # Tactical navigation has priority over campaign diagnostics. On the
        # first readiness pass the tactical generator has not been mounted
        # yet, so there is no active worker for the guard below to observe.
        # Let the controller mount that executable owner first; a later
        # readiness boundary can start this advisory analysis while the
        # tactical route is cached or after its search has completed.
        tactical_owner_mounted = active_loop is not None and (
            tactical_goal is None or active_loop_goal == tactical_goal
        )
        if tactical_goal is not None and not tactical_owner_mounted and not allow_without_tactical_owner:
            diagnostic_print(
                lambda: ("CAMPAIGN_RECOVERY_ROUTE_ANALYSIS: " "state='deferred' reason='tactical_loop_mount_pending'"),
                trace=True,
                prefix="CAMPAIGN_RECOVERY_ROUTE_ANALYSIS",
            )
            return None, False, False

        # Tactical navigation has priority over campaign diagnostics. Check
        # this before constructing any route key so a transition boundary or
        # lightweight test double cannot be dereferenced while an active
        # tactical search already owns the frame.
        if navigation_background_search_active():
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_RECOVERY_ROUTE_ANALYSIS: " "state='deferred' reason='tactical_navigation_search_active'"
                ),
                trace=True,
                prefix="CAMPAIGN_RECOVERY_ROUTE_ANALYSIS",
            )
            return None, True, False

        # Tactical navigation has priority over campaign diagnostics. Both
        # analyzers can ask the same global navigator for a multi-map route;
        # allowing them to run concurrently competes for CPU and can leave
        # the tactical controller waiting on a second search. Route analysis
        # is advisory and is safe to poll again after the executable route is
        # no longer being composed.
        key = ("analysis", self._route_analysis_key(world, start, goal, candidates))
        envelope_key = self._route_analysis_envelope_key(world, goal, candidates)
        retry_deadlines = getattr(self, "_advisory_route_retry_deadlines", None)
        if retry_deadlines is None:
            retry_deadlines = self._advisory_route_retry_deadlines = {}
        retry_notices = getattr(self, "_advisory_route_retry_notices", None)
        if retry_notices is None:
            retry_notices = self._advisory_route_retry_notices = set()
        timeout_counts = getattr(self, "_advisory_route_timeouts", None)
        if timeout_counts is None:
            timeout_counts = self._advisory_route_timeouts = {}
        retry_deadline = retry_deadlines.get(key)
        if retry_deadline is not None:
            if time.monotonic() < retry_deadline:
                if timeout_counts.get(key, 0) >= _ADVISORY_ROUTE_GIVE_UP_AFTER:
                    # Repeatedly too slow: say "timed out", not "pending", so nothing waits on it.
                    return None, False, True
                if key not in retry_notices:
                    retry_notices.add(key)
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_RECOVERY_ROUTE_ANALYSIS: "
                            f"state='cooldown' request_key={key[1]!r} "
                            f"remaining_seconds={max(0.0, retry_deadline - time.monotonic()):.3f}"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_RECOVERY_ROUTE_ANALYSIS",
                    )
                return None, True, False
            retry_deadlines.pop(key, None)
            retry_notices.discard(key)
        owner_checkpoint = getattr(trainer_checkpoint, "checkpoint_id", None)
        diagnostic_edge = (start, getattr(getattr(goal, "target", goal), "target_map", None), len(candidates))
        operation = lambda budget: RouteCostAnalyzer(
            world,
            graph=graph,
            max_expansions=_RECOVERY_ROUTE_ANALYSIS_MAX_EXPANSIONS,
        ).analyze(start, goal, candidates, cancel_check=budget.check)
        pending = getattr(self, "_pending_route_analysis", None)
        if pending is not None and pending["key"] != key:
            # A changed map, objective, or trainer hazard envelope invalidates
            # the old search.  A changed player tile does not, because the
            # key intentionally represents the stable envelope rather than a
            # frame-by-frame tactical start position.
            planner.discard(pending["key"])
            self._pending_route_analysis = None

        status, result, error = planner.poll(
            key,
            operation,
            priority=2,
            timeout_seconds=_advisory_route_budget(
                timeout_counts.get(key, 0), getattr(planner, "DEFAULT_TIMEOUT_SECONDS", 8.0)
            ),
        )
        if status == "complete":
            timeout_counts.pop(key, None)
        if status == "pending":
            self._pending_route_analysis = {
                "key": key,
                "envelope_key": envelope_key,
                "anchor": start,
                "operation": operation,
            }
        elif getattr(self, "_pending_route_analysis", None) is not None and self._pending_route_analysis["key"] == key:
            self._pending_route_analysis = None
        if status == "pending":
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_RECOVERY_ROUTE_ANALYSIS: "
                    f"state='pending' request_key={key[1]!r} owner={trainer_owner_id!r} "
                    f"checkpoint={owner_checkpoint!r} candidate_edge={diagnostic_edge!r} priority=2"
                ),
                trace=True,
                prefix="CAMPAIGN_RECOVERY_ROUTE_ANALYSIS",
            )
            return None, True, False
        if error is not None:
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_RECOVERY_ROUTE_ANALYSIS: "
                    f"state='error' exception_type={type(error).__name__!r} exception={error!r} "
                    f"owner={trainer_owner_id!r} checkpoint={owner_checkpoint!r} "
                    f"candidate_edge={diagnostic_edge!r} priority=2"
                ),
                trace=True,
                prefix="CAMPAIGN_RECOVERY_ROUTE_ANALYSIS",
            )
            timed_out = isinstance(error, TimeoutError)
            if timed_out:
                # The request key is stable, so discard the terminal worker
                # result and allow the readiness scheduler's cooldown to
                # submit a fresh bounded request later.
                planner.discard(key)
                timeout_counts[key] = timeout_counts.get(key, 0) + 1
                retry_deadlines[key] = time.monotonic() + _advisory_route_cooldown(timeout_counts[key])
                retry_notices.discard(key)
                print_always(
                    lambda: (
                        "CAMPAIGN_ROUTE_ANALYSIS_TIMEOUT: "
                        f"request_key={key[1]!r} timeouts={timeout_counts[key]} "
                        f"budget={_advisory_route_budget(timeout_counts[key] - 1, getattr(planner, 'DEFAULT_TIMEOUT_SECONDS', 8.0)):g}s "
                        f"map={getattr(world, 'map_id', None)!r} edge={diagnostic_edge!r} candidates={len(candidates)} "
                        f"owner={trainer_owner_id!r} {getattr(error, 'search_stats', 'search_stats=unavailable')}"
                    )
                )
                if timeout_counts[key] == _ADVISORY_ROUTE_GIVE_UP_AFTER:
                    print_always(
                        lambda: (
                            "CAMPAIGN_ROUTE_ANALYSIS_GAVE_UP: "
                            f"request_key={key[1]!r} timeouts={timeout_counts[key]} "
                            f"last_budget={_advisory_route_budget(timeout_counts[key] - 1, getattr(planner, 'DEFAULT_TIMEOUT_SECONDS', 8.0)):g}s "
                            f"retry_in={_ADVISORY_ROUTE_GIVE_UP_COOLDOWN_SECONDS:g}s; readiness proceeds with the analysis unknown"
                        )
                    )
            return None, False, timed_out
        diagnostic_print(
            lambda: (
                "CAMPAIGN_RECOVERY_ROUTE_ANALYSIS: "
                f"state='complete' request_key={key[1]!r} owner={trainer_owner_id!r} "
                f"checkpoint={owner_checkpoint!r} candidate_edge={diagnostic_edge!r} priority=2"
            ),
            trace=True,
            prefix="CAMPAIGN_RECOVERY_ROUTE_ANALYSIS",
        )
        retry_deadlines.pop(key, None)
        retry_notices.discard(key)
        return result, False, False

    def _campaign_controller(self):
        """Return the controller owned by this mode instance."""

        return self.controller

    @staticmethod
    def _cheap_readiness_context():
        """Read inexpensive boundary inputs used to age readiness diagnostics.

        Exact coordinates are intentionally excluded.  Walking normally changes
        them every frame, but does not change the party's readiness facts or the
        set of map-level recovery affordances.  Battle completion explicitly
        invalidates the scheduler, while the map identity below naturally
        invalidates it across a map transition. Encounter-stage evidence is
        also included because a tactical encounter probe can discover a route
        trainer after the ordinary readiness observation was cached.
        """

        runtime = getattr(context, "nuzlocke_runtime", None)
        snapshot = getattr(runtime, "latest_snapshot", None)
        encounter_stage_key = _encounter_stage_readiness_key()
        if snapshot is not None:
            player = getattr(snapshot, "player", None)
            map_id = (
                getattr(player, "map_group", None),
                getattr(player, "map_number", None),
            )
            state = getattr(getattr(snapshot, "game_state", None), "name", None)
            controllable = getattr(player, "controllable", None)
            # The runtime snapshot is intentionally immutable and can lag one
            # frame behind gMapHeader while a door/map transition settles.
            # Read the live avatar boundary for map ownership so readiness is
            # guaranteed to run once on the destination map.
            try:
                avatar = get_player_avatar()
                live_map_id = getattr(avatar, "map_group_and_number", None)
                if live_map_id is not None:
                    map_id = getattr(live_map_id, "value", live_map_id)
                controllable = player_avatar_is_controllable()
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
                pass
            return (
                state,
                map_id,
                controllable,
                getattr(snapshot, "readiness_revision", None),
                encounter_stage_key,
            )
        try:
            avatar = get_player_avatar()
            state = getattr(get_game_state(), "name", None)
            map_id = avatar.map_group_and_number
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            return None
        try:
            # A script can leave the game state and map unchanged while
            # releasing control on a later frame. Include this cheap
            # boundary so an unavailable readiness result is refreshed
            # immediately when tactical ownership returns. Keep a failed
            # control read distinct from a failed avatar/map read so test
            # doubles and transient emulator boundaries still have a useful
            # map-level cache key.
            controllable = player_avatar_is_controllable()
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            controllable = None
        # Runtime already materializes the inventory and party snapshot once
        # per emulator frame. Reuse those immutable observations so HP/status,
        # item, healing, and party-composition changes invalidate readiness
        # without rereading save blocks on the hot path.
        ball_count = None
        if snapshot is not None and getattr(snapshot, "inventory_available", False):
            try:
                ball_count = sum(
                    item.quantity for item in snapshot.inventory.poke_balls if item.name.casefold() != "master ball"
                )
            except (AttributeError, TypeError, ValueError):
                ball_count = None
        if snapshot is None:
            # Lightweight embedders may not mount the Nuzlocke runtime. Keep
            # their historical coarse key shape and behavior.
            return (state, map_id, controllable, ball_count, encounter_stage_key)

        try:
            party_signature = tuple(
                (
                    pokemon.party_index,
                    pokemon.species,
                    pokemon.level,
                    pokemon.current_hp,
                    pokemon.max_hp,
                    pokemon.status,
                    pokemon.fainted,
                    pokemon.egg,
                    pokemon.held_item,
                    tuple((move.name, move.pp, move.total_pp, move.pp_ups) for move in pokemon.moves),
                )
                for pokemon in snapshot.party
            )
        except (AttributeError, TypeError, ValueError):
            party_signature = None
        try:
            inventory_signature = tuple(
                (item.name, item.quantity)
                for item in (
                    tuple(snapshot.inventory.items)
                    + tuple(snapshot.inventory.poke_balls)
                    + tuple(snapshot.inventory.key_items)
                )
            )
        except (AttributeError, TypeError, ValueError):
            inventory_signature = None
        try:
            campaign_observation = snapshot.campaign_observation
            campaign_signature = (
                tuple((flag.name, flag.value) for flag in campaign_observation.flags),
                tuple((variable.name, variable.value) for variable in campaign_observation.variables),
                campaign_observation.text_speed,
                getattr(campaign_observation.lifecycle, "value", campaign_observation.lifecycle),
            )
        except (AttributeError, TypeError, ValueError):
            campaign_signature = None
        return (
            state,
            map_id,
            controllable,
            ball_count,
            party_signature,
            inventory_signature,
            campaign_signature,
            encounter_stage_key,
        )

    @staticmethod
    def _readiness_transient_context():
        """Return the live avatar boundary used for transient readiness.

        The stable readiness cache intentionally ignores walking coordinates.
        A transient ``OVERWORLD_UNAVAILABLE`` result is different: it can be
        produced while the avatar still has a warp-time coordinate such as
        ``(10, -1)`` and must be refreshed when the live avatar reaches its
        actual destination tile.
        """

        try:
            avatar = get_player_avatar()
            return avatar.map_group_and_number, avatar.local_coordinates
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            return None

    @staticmethod
    def _recovery_candidate_goals(current_location, recovery, *, is_rse):
        """Return a bounded set of recovery destinations for readiness analysis.

        ``observe_route_recovery`` has already selected the nearest safe
        source.  Readiness only needs to compare that route with the active
        objective, so enumerating every healing source in the region is both
        redundant and capable of blocking the tactical loop for a long time.
        Keep same-map sources when present (there can be more than one in a
        future ROM), otherwise compare the selected destination only.
        """
        selected_goal = getattr(recovery, "navigation_goal", None)
        if selected_goal is not None:
            # Recovery runtime already selected and validated one catalog
            # source. Reuse its executable interior-warp goal so the
            # readiness composition measures the same route that recovery
            # will execute.
            return (selected_goal,)
        if is_rse:
            local_sources = healing_sources_for_map(current_location[0])
            if local_sources:
                return tuple(ReachLocation(source.outdoor_location) for source in local_sources)
            selected = getattr(recovery, "center_location", None)
            if selected is not None:
                return (ReachLocation(selected),)

        centers = pokemon_center_candidates(current_location)
        return tuple(ReachLocation(center.value) for center in centers[:1])

    def _readiness_input(self, objective, goal):
        """Build the current readiness diagnostic from shared ROM observations."""

        readiness_policy = getattr(self, "_readiness_policy", None) or CampaignReadinessPolicy()
        self._readiness_evaluated = True
        runtime = getattr(context, "nuzlocke_runtime", None)
        session_id = getattr(runtime, "session_id", None)
        if session_id is not None and getattr(context, "campaign_defeated_trainer_session_id", None) != session_id:
            context.campaign_defeated_trainer_ids = set()
            context.campaign_defeated_trainer_session_id = session_id
            context.campaign_trainer_facts = ()
            context.campaign_encounter_stage = None
            context.campaign_capability_completion_latch = None
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TRAINER_FRONTIER_RESET: "
                    f"session_id={session_id!r} reason='observed campaign session changed'"
                ),
                trace=True,
                prefix="CAMPAIGN_TRAINER_FRONTIER_RESET",
            )
        # Perceive the overworld first.  The callback-based game-state reader
        # can briefly report UNKNOWN at a battle/script boundary even when
        # the authoritative overworld observation has already become stable.
        # Several Emerald capabilities intentionally have no tactical goal:
        # their observation-driven delegate owns the script interaction. They
        # still have a declared map destination, which is sufficient for
        # readiness to compare continuing with returning to a healing source.
        # Without this projection a damaged party is classified as
        # opportunistically unknown and the campaign waits in place.
        readiness_goal = goal
        # Interaction capabilities can own a destination without exposing a
        # navigation goal of their own.  Readiness still needs to inspect the
        # outbound route: this is how a mandatory story battle is claimed by
        # the trainer checkpoint envelope before the interaction capability
        # starts walking.  Preserve the original interaction goal for
        # execution; this projection is only for safety analysis.
        if isinstance(readiness_goal, ActivateTrigger) or readiness_goal is None:
            destination = getattr(objective, "destination", None)
            if isinstance(destination, tuple) and len(destination) == 2:
                target_map = (
                    destination[0]
                    if isinstance(destination[0], tuple)
                    and len(destination[0]) == 2
                    and isinstance(destination[1], tuple)
                    else destination
                )
                readiness_goal = NavigationGoal(
                    SemanticTarget.map(target_map),
                    constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID),
                    encounter_mode=EncounterMode.AVOID,
                )

        trainer_checkpoint = None
        trainer_readiness = None
        trainer_engagement_required = False
        overworld = perceive_overworld()
        publish_shared_overworld_observation(overworld)
        try:
            visible_trainer_facts = trainer_checkpoints_for_overworld(overworld)
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            visible_trainer_facts = ()
        previous_trainer_facts = tuple(getattr(context, "campaign_trainer_facts", ()) or ())
        if visible_trainer_facts:
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TRAINER_FACTS: "
                    f"facts={tuple((fact.trainer_affordance_id, fact.display_name, fact.checkpoint_id, fact.source) for fact in visible_trainer_facts)!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_TRAINER_FACTS",
            )
        trainer_target = (
            getattr(readiness_goal, "target", None) if not isinstance(readiness_goal, EngageTrainer) else readiness_goal
        )
        if isinstance(trainer_target, EngageTrainer):
            trainer_engagement_required = True
            # A promoted trainer can be on a map the player is not on (a gate ahead on the route) and then has no live script:
            # the ROM's static template for the same map and object resolves it (live run 32 idled on an unresolved roster).
            trainer_checkpoint = trainer_checkpoint_for_route_risk(
                trainer_target.trainer_id,
                script_symbol=_trainer_script_for_id(overworld, trainer_target.trainer_id),
            )
            if trainer_checkpoint is not None:
                try:
                    trainer_readiness = assess_live_trainer_checkpoint(
                        trainer_checkpoint,
                        get_party(),
                        expected_exp=projected_trainer_experience(trainer_checkpoint),
                        pc_candidates=_pc_trainer_readiness_candidates(),
                    )
                    context.campaign_trainer_checkpoint = trainer_checkpoint
                    _remember_campaign_trainer_fact(trainer_checkpoint)
                    context.campaign_trainer_readiness = trainer_readiness
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_TRAINER_READINESS: "
                            f"checkpoint={trainer_checkpoint.checkpoint_id!r} "
                            f"trainer={trainer_target.trainer_id!r} "
                            f"status={trainer_readiness.status.value!r} "
                            f"win_probability={established_search_probability(trainer_readiness.search, 'win_probability')!r} "
                            f"catastrophic_probability={established_search_probability(trainer_readiness.search, 'catastrophic_probability')!r} "
                            f"recommended_action={trainer_readiness.recommended_action!r} "
                            f"lead={trainer_readiness.lead_name!r} "
                            f"lead_source={trainer_readiness.lead_source!r} "
                            f"roster_action={trainer_readiness.roster_action!r} "
                            f"reason={trainer_readiness.reason!r}"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_TRAINER_READINESS",
                    )
                except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                    trainer_readiness = BattleReadiness(
                        trainer_checkpoint.checkpoint_id,
                        BattleReadinessStatus.UNKNOWN,
                        reason="known trainer checkpoint could not be evaluated from current party facts",
                    )
                    context.campaign_trainer_checkpoint = trainer_checkpoint
                    context.campaign_trainer_readiness = trainer_readiness
            else:
                context.campaign_trainer_checkpoint = None
                trainer_readiness = BattleReadiness(
                    None,
                    BattleReadinessStatus.UNKNOWN,
                    reason="trainer checkpoint is not registered for conservative pre-battle planning",
                )
                context.campaign_trainer_readiness = trainer_readiness
        else:
            context.campaign_trainer_checkpoint = None
            context.campaign_trainer_readiness = None

        snapshot = getattr(runtime, "latest_snapshot", None) if runtime is not None else None
        if snapshot is None:
            snapshot = get_nuzlocke_snapshot()
        diagnostic_print(
            lambda: (
                "READINESS_INPUT_LIFECYCLE: "
                f"controller_id={id(self.controller)!r} evaluation_id={id(snapshot)!r} "
                f"perceive_type={type(overworld).__name__!r} "
                f"perceive_status={getattr(getattr(overworld, 'status', None), 'value', None)!r}"
            ),
            trace=True,
        )
        overworld_availability = Availability.KNOWN
        overworld_reason = None
        stable_overworld = False
        if isinstance(overworld, OverworldObservationResult):
            diagnostic_print(
                lambda: (
                    "READINESS_OVERWORLD_OBSERVATION_FAILURE: "
                    f"status={getattr(overworld.status, 'value', overworld.status)!r} "
                    f"reason={getattr(overworld, 'reason', None)!r} "
                    f"frame={getattr(snapshot, 'frame', None)!r} "
                    f"game_state={getattr(get_game_state(), 'name', get_game_state())!r}"
                ),
                trace=True,
            )
            overworld_availability = Availability.UNKNOWN
            overworld_reason = overworld.reason
            overworld = None
        elif not getattr(overworld, "controllable", False):
            # Coordinates and party state can remain readable while a battle
            # return or scripted post-battle sequence still owns the field.
            # Do not let readiness mount recovery during that interval; doing
            # so replaces the campaign loop before its dialogue can advance.
            overworld_availability = Availability.UNKNOWN
            overworld_reason = "player avatar is not controllable"
        elif getattr(overworld, "transition_in_progress", False):
            # A controllable bit can lead the rest of a warp/script transition.
            # Do not let recovery take ownership until the transition signals
            # have cleared.
            overworld_availability = Availability.UNKNOWN
            overworld_reason = "overworld transition is in progress"
        elif not _overworld_position_is_coherent(overworld):
            # The destination header and avatar coordinates are read from
            # different ROM structures.  A map connection can therefore
            # briefly expose an out-of-bounds coordinate while the map is
            # settling.  Do not mount recovery from that half-observation;
            # doing so would replace the campaign loop before the transition
            # executor can observe its postcondition.
            overworld_availability = Availability.UNKNOWN
            overworld_reason = "avatar coordinate is not present in current overworld topology"
            _report_incoherent_position(overworld)
        else:
            # The avatar can become controllable before a post-battle native
            # script has released the field. Use the shared interaction
            # classifier so recovery cannot mount during dialogue or a native
            # script wait, while allowing it as soon as the interaction phase
            # is genuinely clear.
            try:
                interaction = observe_interaction()
                interaction_phase = getattr(interaction, "interaction_phase", InteractionPhase.NONE)
                dialogue_owned = interaction_phase in {
                    InteractionPhase.FIELD_MESSAGE_RENDER_WAIT,
                    InteractionPhase.FIELD_MESSAGE_INPUT_WAIT,
                    InteractionPhase.CHOICE_MENU_INPUT_WAIT,
                } or (
                    interaction_phase is InteractionPhase.SCRIPT_NATIVE_WAIT
                    and (
                        # A native script can own the field before it
                        # exposes a dialogue box (for example, the
                        # post-battle rival exit movement). Readiness
                        # must not mount a recovery plan across that
                        # ownership boundary.
                        getattr(interaction, "script_active", False)
                        or getattr(interaction, "dialogue_waiting", False)
                        or getattr(interaction, "field_message_lifecycle_active", False)
                        or getattr(interaction, "native_function", None)
                        in {"WaitForAorBPress", "IsFieldMessageBoxHidden"}
                    )
                )
                if dialogue_owned:
                    overworld_availability = Availability.UNKNOWN
                    overworld_reason = "interaction phase is active: " f"{getattr(interaction_phase, 'name', None)}"
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
                pass
            stable_overworld = overworld_availability is Availability.KNOWN

        overworld_availability_key = (
            overworld_availability.value,
            overworld_reason,
            getattr(overworld, "map_id", None),
            getattr(overworld, "player_coordinates", None),
        )
        if getattr(self, "_last_overworld_availability_key", None) != overworld_availability_key:
            self._last_overworld_availability_key = overworld_availability_key
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_OVERWORLD_AVAILABILITY: "
                    f"availability={overworld_availability.value!r} "
                    f"reason={overworld_reason!r} "
                    f"map={getattr(overworld, 'map_id', None)!r} "
                    f"coordinates={getattr(overworld, 'player_coordinates', None)!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_OVERWORLD_AVAILABILITY",
            )

        # ``get_nuzlocke_snapshot`` and ``perceive_overworld`` read different
        # emulator signals.  When only the callback classifier is unknown,
        # use the validated stable-overworld boundary instead of deferring
        # indefinitely.  Never normalize a known non-overworld state, and
        # never do this while dialogue or a transition owns the field.
        if stable_overworld and getattr(snapshot, "game_state", None) is GameState.UNKNOWN:
            snapshot = replace(snapshot, game_state=GameState.OVERWORLD)
            diagnostic_print(
                lambda: (
                    "READINESS_GAME_STATE_NORMALIZED: "
                    "snapshot_state='UNKNOWN' observation_state='STABLE_OVERWORLD' "
                    "normalized_state='OVERWORLD'"
                ),
                trace=True,
            )
        resources = observe_resource_snapshot()
        # The party reader can briefly return a valid empty tuple while a
        # battle-return script is handing control back. That is not evidence
        # of a wiped party: treat it as unavailable unless the campaign
        # snapshot independently confirms that an empty party is real.
        resource_party_available = bool(resources.party) or bool(getattr(snapshot, "party_available", False))
        resource_observation_valid = (
            resources.observation_status is ResourceObservationStatus.VALID and resource_party_available
        )
        resource_availability = Availability.KNOWN if resource_observation_valid else Availability.UNKNOWN
        trace = getattr(context, "stutter_trace", None)
        if trace is not None and callable(getattr(trace, "mark", None)):
            trace.mark("campaign_snapshot_party_available", getattr(snapshot, "party_available", None))
            trace.mark("campaign_snapshot_party_count", len(getattr(snapshot, "party", ()) or ()))
            trace.mark("campaign_resource_party_count", len(resources.party))
            trace.mark("campaign_resource_usable_party_count", len(resources.usable_party))
            trace.mark("campaign_resource_worst_hp_ratio", resources.worst_hp_ratio)
            trace.mark("campaign_resource_party_available", resource_party_available)
        # Route recovery is only a policy input when the party may actually
        # need recovery.  Computing it here on every readiness refresh walks
        # the map synchronously, which stalls the active tactical controller
        # even when the party is healthy and already navigating normally.
        objective_id = getattr(objective, "objective_id", None)
        critical_hp_threshold = readiness_policy.critical_hp_ratio_for(objective_id)
        status_hp_threshold = readiness_policy.status_hp_ratio_for(objective_id)
        # The capture verdict is read before recovery is planned: a heal the next first-encounter capture REQUIRES (nobody can carry it at current
        # HP, someone could healed) is planned as critical recovery, with the bounded emergency retry, not as optional work that can fail its
        # search and wait forever (supervised run 170031). See ``healing_necessity``.
        capture_unsafe, capture_unprepared, capture_coverage = _capture_assessment_for_objective(objective)
        trainer_floor = _recent_trainer_floor(objective_id)
        required_heal = healing_necessity(
            capture_unsafe=capture_unsafe,
            trainer_floor=trainer_floor,
            lowest_hp_ratio=getattr(resources, "worst_hp_ratio", None) if resource_observation_valid else None,
            trainer_ahead=trainer_floor is not None,
        )
        critical_recovery_needed = resource_observation_valid and (
            not resources.usable_party
            or any(member.fainted for member in resources.party)
            or resources.has_poisoned_party
            or resources.needs_status_recovery_at(status_hp_threshold)
            or resources.worst_hp_ratio < critical_hp_threshold
            or required_heal.necessary
        )
        if resource_observation_valid and required_heal.necessary:
            log_once(
                ("healing_necessary", objective_id, required_heal.reasons),
                lambda: (
                    f"CAMPAIGN_HEALING_NECESSARY: objective={objective_id!r} reasons={required_heal.describe()} "
                    f"worst_hp_ratio={getattr(resources, 'worst_hp_ratio', None)!r} action='recovery planned as critical'"
                ),
            )
        # The main readiness policy owns opportunistic recovery for every
        # stable-overworld objective. Objective resource metadata still
        # controls battle/encounter posture, but never whether this safety
        # check is eligible.
        # Only observe recovery when the policy could want it: the same benefit test, against the road toward this objective (its
        # trainers are not known yet, so this is the road without them; the policy re-judges with everything once recovery is known).
        opportunistic_recovery_needed = (
            resource_observation_valid
            and heal_benefit(
                supplies_from_resources(resources.party),
                _route_difficulty_for_readiness(objective, None, False),
            ).should_heal
        )
        # An explicit request (the money routine wants the party healed before a funding fight; a battle policy declined a fight) must
        # get its recovery route observed even when the real-difficulty test says the party does not need healing: the controller can only
        # force the recovery once it knows the route. Without this the funding gate waited for a recovery that was never computed
        # (run 20: 61 requests in 18 s, then the no-progress stop).
        explicit_recovery_requested = bool(
            resource_observation_valid
            and getattr(getattr(self, "controller", None), "_wild_battle_recovery_pending", False)
        )
        recovery_needed = critical_recovery_needed or opportunistic_recovery_needed or explicit_recovery_requested
        # Critical recovery is a safety decision, not a detour optimization.
        # ``observe_route_recovery`` already selected and retained the
        # executable route to the nearest safe healing source. Running the
        # full normal-vs-recovery RouteCostAnalyzer here launches additional
        # world searches immediately after every damaging battle and can make
        # the emulator appear frozen for many seconds.
        if trace is not None and callable(getattr(trace, "mark", None)):
            trace.mark("campaign_recovery_needed", recovery_needed)
            trace.mark("campaign_critical_recovery", critical_recovery_needed)
        if overworld_availability is not Availability.KNOWN:
            recovery = RouteRecovery(
                observation_available=False,
                observation_error=overworld_reason or "overworld_observation_unavailable",
            )
        elif not resource_observation_valid:
            recovery = RouteRecovery(
                observation_available=False,
                observation_error=resources.observation_error or "resource_observation_unavailable",
            )
        else:
            recovery = (
                # Critical recovery already selected the nearest safe source
                # in the recovery observer. A second candidate only repeats
                # the expensive synchronous route search at the worst
                # possible time: immediately after a battle.
                self._observe_route_recovery_async(
                    candidate_limit=None,
                    critical=critical_recovery_needed,
                )
                if recovery_needed
                else RouteRecovery()
            )
        recovery_available = (
            recovery.center_available
            or getattr(recovery, "healing_source_available", False)
            or bool(resources.bag_healing_items)
        )
        # A finished, failed search (``search_failed``) is an observation with no Center: bag medicine still counts as a way to recover
        # (the planner mounts a bag RecoveryStop at the current tile), and only with none is recovery UNAVAILABLE. Reporting the failure as an
        # unobserved search used to hide the bag path and idle instead (runs 31, 66, 67).
        recovery_availability = _recovery_availability(
            recovery, resources.observation_status is ResourceObservationStatus.VALID, recovery_available
        )
        # Diagnostics must remain strictly non-failing when a partial snapshot
        # is observed during startup or a map/battle transition.
        try:
            party_rows = []
            for pokemon in getattr(snapshot, "party", None) or ():
                current_hp = getattr(pokemon, "current_hp", None)
                max_hp = getattr(pokemon, "max_hp", None)
                fainted = getattr(pokemon, "fainted", None)
                if fainted is True or current_hp is None or current_hp <= 0:
                    continue
                ratio = current_hp / max_hp if isinstance(max_hp, (int, float)) and max_hp > 0 else None
                party_rows.append({"current_hp": current_hp, "max_hp": max_hp, "hp_ratio": ratio})
        except Exception:
            party_rows = None
        resource_status = getattr(getattr(resources, "observation_status", None), "value", None)
        recovery_center_available = getattr(recovery, "center_available", None)
        recovery_safe = getattr(recovery, "safe_to_reach_center", None)
        recovery_distance = getattr(recovery, "distance_to_center", None)
        diagnostic_print(
            lambda: (
                "READINESS_INPUT: "
                f"frame={getattr(snapshot, 'frame', None)!r} map={getattr(overworld, 'map_id', None)!r} "
                f"location={getattr(overworld, 'player_coordinates', None)!r} "
                f"party={party_rows!r} party_status={getattr(snapshot, 'party_available', None)!r} resource_status={resource_status!r} "
                f"resource_party_count={len(resources.party)!r} resource_usable_party_count={len(resources.usable_party)!r} "
                f"resource_party_available={resource_party_available!r} recovery_needed={recovery_needed!r} "
                f"recovery_availability={getattr(recovery_availability, 'value', None)!r} center_available={recovery_center_available!r} "
                f"center_safe={recovery_safe!r} distance_to_center={recovery_distance!r} "
                "distance_metric='world navigation route cost' "
                f"nearest_center={getattr(recovery, 'center_location', None)!r}"
            ),
            trace=True,
        )
        route_analysis = None
        route_analysis_pending = False
        route_analysis_timed_out = False
        # A targetless capability has no tactical route to compare against.
        # Its readiness policy uses the already-selected recovery route and
        # its bounded distance; composing a normal route plus recovery
        # outbound/continuation routes here launches redundant synchronous
        # searches in one application frame.
        targetless_route_owner = (
            objective is not None
            and goal is None
            and (
                getattr(objective, "objective_id", "").startswith("reach_")
                or getattr(objective, "objective_id", "").startswith("obtain_encounter:")
            )
        )
        direct_targetless_recovery = objective is not None and goal is None and not targetless_route_owner
        if direct_targetless_recovery and recovery_needed and not critical_recovery_needed:
            diagnostic_print(
                lambda: (
                    "READINESS_ROUTE_ANALYSIS_SKIPPED: "
                    "reason='targetless capability uses selected recovery route directly' "
                    f"distance_to_center={getattr(recovery, 'distance_to_center', None)!r}"
                ),
                trace=True,
                prefix="READINESS_ROUTE_ANALYSIS_SKIPPED",
            )
        recovery_distance_for_policy = getattr(recovery, "distance_to_center", None)
        nearby_recovery_route_ready = (
            recovery_needed
            and not critical_recovery_needed
            and getattr(recovery, "center_available", False) is True
            and getattr(recovery, "safe_to_reach_center", False) is True
            and getattr(recovery, "route", None) is not None
            and isinstance(recovery_distance_for_policy, (int, float))
            and not isinstance(recovery_distance_for_policy, bool)
            and recovery_distance_for_policy <= readiness_policy.opportunistic_detour_threshold
        )
        # A short route to the Center is only sufficient when this capability
        # has no parent destination. A targetful objective must compare the
        # complete ``start -> Center -> parent goal`` route with the direct
        # route; the Center leg alone says nothing about the outbound
        # continuation.
        if nearby_recovery_route_ready and direct_targetless_recovery:
            diagnostic_print(
                lambda: (
                    "READINESS_ROUTE_ANALYSIS_SKIPPED: "
                    "reason='targetless capability uses selected recovery route directly' "
                    f"distance_to_center={recovery_distance_for_policy!r}"
                ),
                trace=True,
                prefix="READINESS_ROUTE_ANALYSIS_SKIPPED",
            )
        completed_recovery_route = (
            recovery_needed
            and getattr(recovery, "center_available", False) is True
            and getattr(recovery, "safe_to_reach_center", False) is True
            and getattr(recovery, "route", None) is not None
        )
        if completed_recovery_route and not critical_recovery_needed and direct_targetless_recovery:
            diagnostic_print(
                lambda: (
                    "READINESS_ROUTE_ANALYSIS_SKIPPED: "
                    "reason='completed_recovery_route_is_authoritative' "
                    f"destination={getattr(recovery, 'center_location', None)!r} "
                    f"distance_to_center={getattr(recovery, 'distance_to_center', None)!r}"
                ),
                trace=True,
                prefix="READINESS_ROUTE_ANALYSIS_SKIPPED",
            )
        if overworld is None or readiness_goal is None:
            diagnostic_print(
                lambda: (
                    "ROUTE_ANALYSIS_CONSTRUCTION_FAILURE\n"
                    "exception_type=UnavailableContext\n"
                    "exception_message=route-analysis precondition unavailable\n"
                    "failing_operation=precondition\n"
                    f"active_tactical_goal={readiness_goal!r}\n"
                    f"goal_type={type(readiness_goal).__name__ if readiness_goal is not None else None}\n"
                    f"navigation_world_available={overworld is not None}\n"
                    f"world_graph_available=False\n"
                    "candidate_count=0\n"
                    "candidate_destinations=[]"
                ),
                trace=True,
            )
        if (
            recovery_needed
            and not critical_recovery_needed
            and not direct_targetless_recovery
            and not getattr(recovery, "calculation_pending", False)
            and not getattr(recovery, "calculation_timed_out", False)
            and overworld is not None
            and overworld_availability is Availability.KNOWN
            and readiness_goal is not None
        ):
            operation = "initialization"
            candidate_goals = ()
            current_location = None
            world = None
            graph = None
            try:
                operation = "current location"
                current_location = (overworld.map_id, overworld.player_coordinates)
                operation = "NavigationWorld.from_overworld"
                world = NavigationWorld.from_overworld(overworld)
                operation = "candidate enumeration"
                # ``is_rse=True`` selects the Emerald Center catalog: only for a game with an Emerald campaign profile.
                candidates = self._recovery_candidate_goals(
                    current_location,
                    recovery,
                    is_rse=_emerald_campaign_data_applies(),
                )
                candidate_goals = candidates
                operation = "WorldMapGraph acquisition"
                graph = get_world_map_graph()
                operation = "RouteCostAnalyzer.analyze"
                route_analysis, route_analysis_pending, route_analysis_timed_out = self._analyze_route_async(
                    world,
                    graph,
                    current_location,
                    readiness_goal,
                    candidates,
                    tactical_goal=goal,
                    allow_without_tactical_owner=completed_recovery_route,
                )
                if route_analysis_pending:
                    diagnostic_print(
                        lambda: (
                            "READINESS_ROUTE_ANALYSIS: "
                            f"state='pending' start={current_location!r} goal={readiness_goal!r}"
                        ),
                        trace=True,
                        prefix="READINESS_ROUTE_ANALYSIS",
                    )
                elif route_analysis is None:
                    diagnostic_print(
                        lambda: (
                            "READINESS_ROUTE_ANALYSIS: "
                            f"state='deferred' start={current_location!r} goal={readiness_goal!r}"
                        ),
                        trace=True,
                        prefix="READINESS_ROUTE_ANALYSIS",
                    )
                else:
                    diagnostic_print(
                        lambda: (
                            "READINESS_ROUTE_ANALYSIS: "
                            f"state='complete' start={current_location!r} goal={readiness_goal!r} "
                            f"normal_cost={route_analysis.normal_cost!r} "
                            f"normal_destination={getattr(route_analysis.normal_route, 'destination', None)!r} "
                            "candidates="
                            f"{[
                                {
                                    'destination': repr(candidate.destination),
                                    'reachable': candidate.reachable,
                                    'total_cost': candidate.total_cost,
                                    'detour': candidate.detour,
                                    'reason': candidate.reason,
                                    'first_destination': getattr(candidate.first_route, 'destination', None),
                                    'continuation_destination': getattr(candidate.continuation_route, 'destination', None),
                                }
                                for candidate in route_analysis.candidates
                            ]!r}"
                        ),
                        trace=True,
                        prefix="READINESS_ROUTE_ANALYSIS",
                    )
            except (RuntimeError, TypeError, ValueError) as error:
                diagnostic_print(
                    lambda: (
                        "ROUTE_ANALYSIS_CONSTRUCTION_FAILURE\n"
                        f"exception_type={type(error).__name__}\n"
                        f"exception_message={error}\n"
                        f"failing_operation={operation}\n"
                        f"active_tactical_goal={readiness_goal!r}\n"
                        f"goal_type={type(readiness_goal).__name__ if readiness_goal is not None else None}\n"
                        f"current_map_location={current_location!r}\n"
                        f"navigation_world_available={world is not None}\n"
                        f"world_graph_available={graph is not None}\n"
                        f"candidate_count={len(candidate_goals)}\n"
                        f"candidate_destinations={[repr(candidate) for candidate in candidate_goals]!r}\n"
                        f"traceback={traceback.format_exc()}"
                    ),
                    trace=True,
                )
                route_analysis = None
        elif recovery_needed and critical_recovery_needed:
            diagnostic_print(
                lambda: (
                    "READINESS_ROUTE_ANALYSIS_SKIPPED: "
                    "reason='critical recovery uses selected recovery route' "
                    f"recovery_route_available={getattr(recovery, 'route', None) is not None}"
                ),
                trace=True,
                prefix="READINESS_ROUTE_ANALYSIS_SKIPPED",
            )
        # Trainer exposure is a campaign safety fact even when no recovery
        # detour is being considered.  The older implementation only had a
        # RouteAnalysis on the opportunistic-recovery path, so a healthy party
        # could traverse directly to Petalburg without ever inspecting its
        # normal route for Calvin's sight line. Reuse the bounded background
        # analyzer with no intermediate destinations to obtain that route.
        trainer_route_goal = readiness_goal or getattr(recovery, "navigation_goal", None)
        if recovery_needed and getattr(recovery, "calculation_pending", False) and route_analysis is None:
            # Recovery owns the shared route worker until its selected healing
            # route is known. Trainer-risk analysis is advisory at this
            # boundary; launching it here only queues stale work behind the
            # recovery calculation and makes the readiness loop appear stuck.
            diagnostic_print(
                lambda: (
                    "READINESS_ROUTE_ANALYSIS_SKIPPED: "
                    "reason='recovery_calculation_pending' "
                    f"recovery_error={getattr(recovery, 'observation_error', None)!r}"
                ),
                trace=True,
                prefix="READINESS_ROUTE_ANALYSIS_SKIPPED",
            )
        if (
            route_analysis is None
            and not route_analysis_pending
            and not route_analysis_timed_out
            and not getattr(recovery, "calculation_pending", False)
            and overworld_availability is Availability.KNOWN
            and _is_map_traversal_readiness_goal(trainer_route_goal)
            and (
                goal is not None
                or getattr(objective, "objective_id", "").startswith("reach_")
                or getattr(objective, "objective_id", "").startswith("obtain_encounter:")
                or (
                    getattr(objective, "destination", None) is not None
                    and getattr(objective, "objective_id", None) != "receive_pokedex"
                )
                or (direct_targetless_recovery and getattr(objective, "objective_id", "").startswith("restock_"))
            )
        ):
            try:
                current_location = (overworld.map_id, overworld.player_coordinates)
                world = NavigationWorld.from_overworld(overworld)
                graph = get_world_map_graph()
                route_analysis, route_analysis_pending, route_analysis_timed_out = self._analyze_route_async(
                    world,
                    graph,
                    current_location,
                    trainer_route_goal,
                    (),
                    tactical_goal=goal,
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_ROUTE_ANALYSIS: "
                        f"state={'pending' if route_analysis_pending else 'timed_out' if route_analysis_timed_out else 'complete'} "
                        f"normal_destination={getattr(getattr(route_analysis, 'normal_route', None), 'destination', None)!r} "
                        f"forced_trainer_exposure={getattr(getattr(route_analysis, 'normal_route', None), 'forced_trainer_exposure', None)!r} "
                        f"trainer_risks={[(getattr(risk, 'trainer_id', None), getattr(getattr(risk, 'avoidability', None), 'value', None), getattr(risk, 'detour', None)) for risk in getattr(route_analysis, 'trainer_risks', ())]!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TRAINER_ROUTE_ANALYSIS",
                )
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                route_analysis = None

        encounter_stage_risks = _encounter_stage_route_risks(overworld, objective) + _scripted_route_evidence_risks(
            overworld, objective
        )
        if encounter_stage_risks:
            if route_analysis is None:
                route_analysis = RouteAnalysis(
                    readiness_goal,
                    None,
                    None,
                    (),
                    encounter_stage_risks,
                )
            else:
                route_analysis = replace(
                    route_analysis,
                    trainer_risks=tuple(getattr(route_analysis, "trainer_risks", ()) or ()) + encounter_stage_risks,
                )
            for risk in encounter_stage_risks:
                if getattr(risk, "confidence", "known") != "known":
                    continue
                checkpoint = _encounter_stage_checkpoint_for_id(
                    overworld,
                    risk.trainer_id,
                    getattr(context, "campaign_encounter_stage", None),
                )
                if checkpoint is not None:
                    _remember_campaign_trainer_fact(checkpoint)
                elif risk.trainer_id not in _UNRESOLVED_RISK_REPORTED:
                    _UNRESOLVED_RISK_REPORTED.add(risk.trainer_id)
                    print_always(
                        lambda: (
                            "CAMPAIGN_ROUTE_RISK_UNRESOLVED: "
                            f"trainer={risk.trainer_id!r} map={getattr(overworld, 'map_id', None)!r} "
                            "action='no roster could be resolved for a route trainer the evidence proved; "
                            "the readiness gate will wait for one'"
                        )
                    )
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_ENCOUNTER_STAGE_ROUTE_RISK: "
                    f"risks={[(risk.trainer_id, risk.avoidability.value, risk.confidence) for risk in encounter_stage_risks]!r} "
                    f"reason={getattr(getattr(context, 'campaign_encounter_stage', None), 'reason', None)!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_ENCOUNTER_STAGE_ROUTE_RISK",
            )

        static_route_trainer_facts = _static_route_trainer_facts(overworld, route_analysis)
        route_trainer_facts = _merge_route_trainer_facts(
            overworld,
            (*previous_trainer_facts, *visible_trainer_facts),
            route_analysis,
            static_route_trainer_facts,
        )
        if route_trainer_facts != previous_trainer_facts:
            context.campaign_trainer_facts = route_trainer_facts
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TRAINER_FACTS: "
                    f"source='route_analysis' facts={tuple((fact.trainer_affordance_id, fact.display_name, fact.checkpoint_id, fact.source) for fact in route_trainer_facts)!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_TRAINER_FACTS",
            )

        # Route analysis supplies two separate facts: a trainer actually
        # intersects the selected path, and a trainer-free alternative exists
        # but costs enough to be strategically unattractive.  Promote either
        # case to an explicit EngageTrainer goal only when the checkpoint is
        # known and the policy says the exposure deserves preparation. Cheap
        # avoidance therefore remains the default, while Calvin-like
        # forced/near-forced routes become deliberate, prepared battles.
        route_trainer_id = _known_trainer_checkpoint_on_route(
            overworld,
            readiness_goal,
            route_analysis,
        )
        if route_trainer_id is None and static_route_trainer_facts:
            route_trainer_id = static_route_trainer_facts[0].trainer_affordance_id
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_STATIC_ROUTE_TRAINER: "
                    f"trainer={route_trainer_id!r} "
                    f"checkpoint={static_route_trainer_facts[0].checkpoint_id!r} "
                    "reason='future-map static sight line intersects normal route'"
                ),
                trace=True,
                prefix="CAMPAIGN_STATIC_ROUTE_TRAINER",
            )
        if route_trainer_id is None:
            route_trainer_id = _mandatory_trainer_on_outbound_map(
                overworld,
                readiness_goal,
                route_analysis,
            )
            if route_trainer_id is not None:
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_MANDATORY_TRAINER_FALLBACK: "
                        f"trainer={route_trainer_id!r} "
                        f"current_map={getattr(overworld, 'map_id', None)!r} "
                        f"target={getattr(getattr(readiness_goal, 'target', readiness_goal), 'target_map', None)!r} "
                        "reason='registered mandatory trainer on outbound map'"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_MANDATORY_TRAINER_FALLBACK",
                )
        encounter_objective = getattr(objective, "objective_id", "").startswith("obtain_encounter:")
        scripted_objective = _objective_owns_scripted_trainer_battle(objective)
        # The objective's own battle is not a route risk. Any OTHER trainer whose sight line the route to it must
        # cross is: it is prepared for and engaged deliberately first, which clears it (run 34: two Petalburg Woods
        # bystanders cut the route to the grunt while route analysis listed all three as risks).
        own_trainer_ids = (
            frozenset(checkpoint.trainer_affordance_id for checkpoint in objective_owned_checkpoints(objective))
            if scripted_objective
            else frozenset()
        )
        promoted_risk_trainer_id = _trainer_risk_selected_for_engagement(
            route_analysis,
            readiness_policy,
            exclude_trainer_ids=own_trainer_ids,
            readiness_of=_hunt_readiness_of,
        )
        # An encounter route owns movement only while it can avoid the
        # trainer. A route risk that reaches the preparation threshold changes
        # ownership: the campaign must prepare for that ROM-backed trainer
        # before mounting the encounter capability. Cheaply avoidable Cindy
        # style sight lines remain encounter-owned and are routed around.
        if encounter_objective:
            selected_route_trainer_id = promoted_risk_trainer_id or _stage_proven_gate_trainer(
                overworld,
                readiness_goal,
                route_analysis,
            )
        elif scripted_objective:
            # Bystanders first; the objective's own trainer follows once they are cleared.
            selected_route_trainer_id = promoted_risk_trainer_id or route_trainer_id
        else:
            selected_route_trainer_id = route_trainer_id or promoted_risk_trainer_id
        if (
            selected_route_trainer_id is not None
            and str(getattr(objective, "objective_id", "")).startswith("prepare_")
            and not trainer_ids_match(_hunt_state["engaged"], selected_route_trainer_id)
            and _hazard_may_not_own_boss_preparation(selected_route_trainer_id, route_analysis)
        ):
            # A boss preparation is judged against the BOSS (cap, gym trainers, near-cap hand-off). A trainer that is only a hazard on the
            # training map must not take it over (run 59: Karen's L9 became the ceiling, everyone stopped at L10 with the cap at 15 and the gym
            # never visited). It stays an avoided hazard; navigation keeps routing around it.
            selected_route_trainer_id = None
        selected_route_trainer_id = _without_declined_trainer(objective, selected_route_trainer_id)
        unheld_route_trainer_id = selected_route_trainer_id
        selected_route_trainer_id = _apply_sticky_engagement(objective, overworld, selected_route_trainer_id)
        _report_trainer_goal_source(
            overworld,
            selected_route_trainer_id,
            route_trainer_id=route_trainer_id,
            promoted_risk_trainer_id=promoted_risk_trainer_id,
            static_facts=static_route_trainer_facts,
            objective=objective,
            unheld=unheld_route_trainer_id,
        )
        promote_bystander = scripted_objective and promoted_risk_trainer_id is not None
        if (
            selected_route_trainer_id is not None
            and not isinstance(readiness_goal, EngageTrainer)
            and (not scripted_objective or promote_bystander)
        ):
            readiness_goal = NavigationGoal(
                EngageTrainer(selected_route_trainer_id),
                constraints=GoalConstraints(trainer_mode=TrainerMode.ENGAGE),
                encounter_mode=EncounterMode.AVOID,
            )
            trainer_engagement_required = True
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TRAINER_RISK_PROMOTED: "
                    f"trainer={selected_route_trainer_id!r} "
                    f"route_exposure={route_trainer_id!r} "
                    f"policy_threshold={getattr(readiness_policy, 'trainer_risk_prepare_at', None)!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_TRAINER_RISK_PROMOTED",
            )

        if trainer_readiness is None:
            route_trainer_id = selected_route_trainer_id
            if route_trainer_id is not None:
                # Route promotion is already a campaign safety decision. Keep
                # the preparation owner set even if live party/PC facts are
                # transiently unavailable while resolving the checkpoint;
                # the readiness policy must wait for that evidence instead
                # of allowing a scripted capability to walk into the battle.
                trainer_engagement_required = True
                trainer_checkpoint = next(
                    (
                        fact
                        for fact in tuple(getattr(context, "campaign_trainer_facts", ()) or ())
                        if trainer_ids_match(getattr(fact, "trainer_affordance_id", None), route_trainer_id)
                    ),
                    None,
                )
                if trainer_checkpoint is None:
                    trainer_checkpoint = _encounter_stage_checkpoint_for_id(
                        overworld,
                        route_trainer_id,
                        getattr(context, "campaign_encounter_stage", None),
                    )
                if trainer_checkpoint is not None:
                    try:
                        trainer_readiness = assess_live_trainer_checkpoint(
                            trainer_checkpoint,
                            get_party(),
                            expected_exp=projected_trainer_experience(trainer_checkpoint),
                            pc_candidates=_pc_trainer_readiness_candidates(),
                        )
                        context.campaign_trainer_checkpoint = trainer_checkpoint
                        _remember_campaign_trainer_fact(trainer_checkpoint)
                        context.campaign_trainer_readiness = trainer_readiness
                        diagnostic_print(
                            lambda: (
                                "CAMPAIGN_TRAINER_ROUTE_READINESS: "
                                f"checkpoint={trainer_checkpoint.checkpoint_id!r} "
                                f"trainer={route_trainer_id!r} "
                                f"status={trainer_readiness.status.value!r} "
                                f"win_probability={established_search_probability(trainer_readiness.search, 'win_probability')!r} "
                                f"catastrophic_probability={established_search_probability(trainer_readiness.search, 'catastrophic_probability')!r} "
                                f"recommended_action={trainer_readiness.recommended_action!r} "
                                f"lead={trainer_readiness.lead_name!r} "
                                f"lead_source={trainer_readiness.lead_source!r} "
                                f"roster_action={trainer_readiness.roster_action!r} "
                                f"reason={trainer_readiness.reason!r}"
                            ),
                            trace=True,
                            prefix="CAMPAIGN_TRAINER_ROUTE_READINESS",
                        )
                    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                        trainer_readiness = BattleReadiness(
                            trainer_checkpoint.checkpoint_id,
                            BattleReadinessStatus.UNKNOWN,
                            reason="known route trainer checkpoint could not be evaluated from current party facts",
                        )
                        context.campaign_trainer_checkpoint = trainer_checkpoint
                        context.campaign_trainer_readiness = trainer_readiness

        if (
            trainer_readiness is not None
            and selected_route_trainer_id is not None
            and getattr(trainer_readiness, "status", None) is BattleReadinessStatus.READY
        ):
            # Every other trainer the route must cross is as unavoidable as the selected one: the gate is the worst of them.
            trainer_checkpoint, trainer_readiness = _gate_on_route_bystanders(
                overworld,
                readiness_goal,
                route_analysis,
                selected_route_trainer_id,
                trainer_checkpoint,
                trainer_readiness,
            )

        if trainer_readiness is None and _objective_owns_scripted_trainer_battle(objective):
            # The objective IS the battle: its checkpoint is the one whose clearance fact the objective completes,
            # so readiness assesses it whether or not route analysis found a route (run 33 skipped it entirely and
            # the gate read CONTINUE: PARTY_HEALTHY). An unresolved roster stays UNKNOWN, never an open route.
            owned_checkpoints = objective_owned_checkpoints(objective)
            if owned_checkpoints:
                registered = owned_checkpoints[0]
                trainer_engagement_required = True
                owned = trainer_checkpoint_for_source(
                    registered.trainer_affordance_id, script_symbol=registered.script_symbol
                )
                if owned is None or not getattr(owned, "party", ()):
                    trainer_checkpoint = owned or registered
                    trainer_readiness = BattleReadiness(
                        registered.checkpoint_id,
                        BattleReadinessStatus.UNKNOWN,
                        reason="the objective's own trainer checkpoint has no resolved roster yet",
                    )
                else:
                    trainer_checkpoint = owned
                    try:
                        trainer_readiness = assess_live_trainer_checkpoint(
                            owned,
                            get_party(),
                            expected_exp=projected_trainer_experience(owned),
                            pc_candidates=_pc_trainer_readiness_candidates(),
                        )
                    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                        trainer_readiness = BattleReadiness(
                            owned.checkpoint_id,
                            BattleReadinessStatus.UNKNOWN,
                            reason="the objective's own trainer checkpoint could not be evaluated from current party facts",
                        )
                context.campaign_trainer_checkpoint = trainer_checkpoint
                _remember_campaign_trainer_fact(trainer_checkpoint)
                context.campaign_trainer_readiness = trainer_readiness
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_OBJECTIVE_OWNED_TRAINER_READINESS: "
                        f"objective={getattr(objective, 'objective_id', None)!r} "
                        f"checkpoint={getattr(trainer_checkpoint, 'checkpoint_id', None)!r} "
                        f"status={getattr(getattr(trainer_readiness, 'status', None), 'value', None)!r} "
                        f"reason={getattr(trainer_readiness, 'reason', None)!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_OBJECTIVE_OWNED_TRAINER_READINESS",
                )
        if _objective_owns_scripted_trainer_battle(objective):
            _report_scripted_trainer_readiness(
                objective,
                owner_locals=locals(),
                trainer_checkpoint=trainer_checkpoint,
                trainer_readiness=trainer_readiness,
                trainer_engagement_required=trainer_engagement_required,
                route_analysis=route_analysis,
                visible_trainer_facts=visible_trainer_facts,
            )
        _remember_trainer_floor(objective, trainer_checkpoint, trainer_readiness, trainer_engagement_required)
        return build_progression_readiness_diagnostic(
            snapshot,
            objective_id=objective.objective_id if objective is not None else None,
            objective_status="ready",
            destination=getattr(objective, "destination", None),
            navigation_goal=readiness_goal,
            campaign_mode="Campaign Progression",
            overworld=overworld,
            resource_snapshot=resources,
            recovery=recovery,
            recovery_availability=recovery_availability,
            overworld_availability=overworld_availability,
            overworld_reason=overworld_reason,
            resource_availability=resource_availability,
            resource_reason=resources.observation_error,
            route_analysis=route_analysis,
            targetless=goal is None,
            route_analysis_pending=route_analysis_pending,
            route_analysis_timed_out=route_analysis_timed_out,
            trainer_checkpoint=trainer_checkpoint,
            trainer_readiness=trainer_readiness,
            trainer_engagement_required=trainer_engagement_required,
            trainer_risks=tuple(getattr(route_analysis, "trainer_risks", ()) or ()),
            encounter_stage=getattr(context, "campaign_encounter_stage", None),
            capture_party_unsafe=capture_unsafe,
            capture_party_unprepared=capture_unprepared,
            capture_coverage=capture_coverage,
            route_difficulty=_route_difficulty_for_readiness(objective, route_analysis, trainer_engagement_required),
            restock_phase=getattr(context, "campaign_restock_phase", None),
            losing_is_acceptable=bool(
                getattr(getattr(objective, "resource_policy", None), "losing_is_acceptable", False)
            ),
        )

    def requires_explicit_battle_policy(self) -> bool:
        """Keep Campaign Progression away from the global battle fallback."""

        return True

    def _campaign_battle_strategy_for_objective(self, objective):
        """Return the strict strategy used when a battle is already active."""

        objective_id = getattr(objective, "objective_id", None)
        if objective_id == "defeat_roxanne":
            return RoxanneBattleStrategy()
        if objective_id == "complete_intro_rival":
            return EmeraldIntroRivalBattleStrategy()
        return NuzlockeLevelBalancingBattleStrategy()

    def battle_strategy_for_restored_battle(self) -> BattleStrategy:
        """Resume a save-state battle without constructing the legacy strategy."""

        controller = getattr(self, "controller", None)
        selection = getattr(controller, "last_selection", None)
        objective = getattr(selection, "objective", None)
        return self._campaign_battle_strategy_for_objective(objective)

    def battle_strategy_for_run_away(self) -> BattleStrategy:
        """Use the strict escape policy for Campaign wild-battle exits."""

        return NuzlockeRunAwayStrategy()

    def on_battle_started(self, encounter) -> BattleAction | BattleStrategy:
        """Choose campaign battle policy, leaving execution to the listener."""
        game_clock.battle_started()  # watchdogs pause while a battle runs (see modules/game_clock.py)
        from modules.nuzlocke.benching import begin_battle_roster

        begin_battle_roster()  # who is over the level cap is decided as the battle begins, not by levels gained during it
        self._active_battle_wild = encounter is not None
        if encounter is not None:
            _count_wild_battle_experience(begin=True)
        self._active_trainer_checkpoints = ()
        context.campaign_wild_battle_intent = None
        try:
            first_battle = BattleType.FirstBattle in get_battle_type()
        except (AttributeError, RuntimeError, TypeError, ValueError):
            first_battle = False
        if first_battle:
            # Emerald's introductory wild battle is mandatory: it is neither
            # a legal encounter nor an escapable transit battle.
            context.campaign_wild_battle_intent = WildBattleIntent.DEFEAT.value
            diagnostic_print(
                lambda: "CAMPAIGN_WILD_BATTLE_INTENT: intent='defeat' reason='mandatory FirstBattle'",
                trace=True,
                prefix="CAMPAIGN_WILD_BATTLE_INTENT",
            )
        if encounter is None:
            self._active_trainer_checkpoints = _trainer_checkpoints_for_battle_start()
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TRAINER_BATTLE_HANDOFF: "
                    f"latched={tuple(getattr(checkpoint, 'checkpoint_id', None) for checkpoint in self._active_trainer_checkpoints)!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_TRAINER_BATTLE_HANDOFF",
            )
        scheduler = getattr(self, "_readiness_scheduler", None)
        if scheduler is not None:
            scheduler.invalidate("battle_started")

        controller = getattr(self, "controller", None)
        objective = (
            controller.last_selection.objective
            if controller is not None and controller.last_selection is not None
            else None
        )
        if objective is not None:
            legality = evaluate_battle_entry(
                runtime_campaign_state().campaign_facts,
                get_party(),
                objective_id=objective.objective_id,
                rule_config=getattr(getattr(context, "nuzlocke_runtime", None), "rule_config", None),
            )
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_LEVEL_CAP_ENTRY: "
                    f"objective={objective.objective_id!r} allowed={legality.allowed!r} "
                    f"reason={legality.reason!r} boss={getattr(legality.assessment.active_boss, 'boss_id', None)!r} "
                    f"cap={legality.assessment.level_cap!r} illegal_party_indices={legality.assessment.illegal_party_indices!r}"
                ),
                trace=True,
            )
            if not legality.allowed:
                raise BotModeError(f"Campaign battle entry rejected: {legality.reason}")
            if getattr(legality, "benched_party_indices", ()):
                # Members above the cap are benched, not a violation: they stay out of the fight (the planners honour ``benching``) and are
                # boxed at the next Center. A boss with nobody left under the cap loses the run (owner, 2026-11-30).
                from modules.nuzlocke.benching import declare_run_lost_if_boss_unusable

                declare_run_lost_if_boss_unusable(objective.objective_id)

            # A known unavoidable trainer must have a legal EXP recipient plan
            # before the battle can begin.  This is separate from the current
            # level check: a level-cap-legal party can still be close enough
            # to the next level that the trainer reward would make the run
            # illegal after the battle.
            checkpoint = getattr(context, "campaign_trainer_checkpoint", None)
            if encounter is None and checkpoint is not None and legality.assessment.level_cap is not None:
                budget = build_exp_budget(
                    get_party(),
                    target_level=None,
                    level_cap=legality.assessment.level_cap,
                    unavoidable_checkpoints=(checkpoint,),
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_EXP_ENTRY: "
                        f"trainer={getattr(checkpoint, 'checkpoint_id', None)!r} "
                        f"projected_exp={budget.unavoidable_exp!r} cap_headroom={budget.cap_headroom!r} "
                        f"legal={budget.mandatory_exp_is_legal!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TRAINER_EXP_ENTRY",
                )
                if budget.mandatory_exp_is_legal is not True:
                    raise BotModeError(
                        "Campaign trainer battle entry rejected: projected trainer EXP cannot be absorbed below the active cap"
                    )

            # A preparation area still owns the first legal wild encounter.
            # Resolve that ownership before selecting the training strategy;
            # otherwise the strategy would defeat a catchable encounter.
            if encounter is not None and controller is not None and controller.last_selection is not None:
                runtime = getattr(context, "nuzlocke_runtime", None)
                try:
                    location = get_player_avatar().map_group_and_number
                    legal_capture_target = bool(
                        runtime is not None and runtime.capture_target_for(location, is_wild=True, is_trainer=False)
                    )
                except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
                    legal_capture_target = False
                if legal_capture_target and not first_battle:
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_WILD_CAPTURE_HANDOFF: "
                            f"location={location!r} action='Catch' objective="
                            f"{controller.last_selection.objective.objective_id!r}"
                        ),
                        trace=False,
                    )
                    return BattleAction.Catch
            if encounter is not None:
                # Objective-specific preparation enters this branch before
                # the ordinary wild-boundary handler below. Assign the
                # training intent here so the battle planner receives
                # ``training`` even for registered preparation objectives.
                resource_policy = getattr(objective, "resource_policy", None)
                if not first_battle:
                    context.campaign_wild_battle_intent = choose_wild_battle_intent(
                        WildBattlePolicyInput(
                            preparation_requested=_preparation_requested(),
                            opportunistic_training=_opportunistic_training_wanted(),
                            harmless_foe_exp=_harmless_foe_exp_worth(encounter),
                            policy_intent=getattr(
                                resource_policy,
                                "wild_battle_intent",
                                WildBattleIntent.AUTO,
                            ),
                            duplicate_policy=getattr(
                                resource_policy,
                                "duplicate_encounter_policy",
                                DuplicateEncounterPolicy.RUN,
                            ),
                        )
                    ).value
                    _report_wild_battle_intent(
                        "objective_preparation", context.campaign_wild_battle_intent, controller, objective
                    )
            if objective.objective_id == "prepare_roxanne":
                return NuzlockeLevelBalancingBattleStrategy()
            if objective.objective_id == "defeat_roxanne":
                return RoxanneBattleStrategy()
            if objective.objective_id == "complete_intro_rival":
                return EmeraldIntroRivalBattleStrategy()
        if encounter is not None and controller is not None and controller.last_selection is not None:
            # The Nuzlocke rules projection is authoritative about whether
            # this wild battle owns the area's first legal encounter.  Make
            # that decision at the listener boundary so Campaign Progression
            # can use the campaign capture strategy; relying only on the later
            # battle-state property lets the opening turn fall through to a
            # defeating move when the projection has just crossed the battle
            # start boundary.
            runtime = getattr(context, "nuzlocke_runtime", None)
            try:
                location = get_player_avatar().map_group_and_number
                legal_capture_target = bool(
                    runtime is not None and runtime.capture_target_for(location, is_wild=True, is_trainer=False)
                )
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
                legal_capture_target = False
            if legal_capture_target and not first_battle:
                context.campaign_wild_battle_intent = WildBattleIntent.CAPTURE.value
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_WILD_CAPTURE_HANDOFF: "
                        f"location={location!r} action='Catch' objective="
                        f"{controller.last_selection.objective.objective_id!r}"
                    ),
                    trace=False,
                )
                return BattleAction.Catch
            objective = controller.last_selection.objective
            resource_policy = getattr(objective, "resource_policy", None)
            duplicate_encounter = False
            try:
                encounter_species = getattr(
                    getattr(encounter, "pokemon", None), "species_name_for_stats", None
                ) or getattr(getattr(getattr(encounter, "pokemon", None), "species", None), "name", None)
                if runtime is not None and encounter_species:
                    eligibility = runtime.capture_eligibility_for(
                        location,
                        is_wild=True,
                        is_trainer=False,
                        species=(encounter_species,),
                        personalities=(getattr(getattr(encounter, "pokemon", None), "personality_value", None),),
                    )
                    duplicate_encounter = bool(getattr(eligibility, "duplicate", False))
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
                duplicate_encounter = False
            policy_intent = getattr(
                resource_policy,
                "wild_battle_intent",
                WildBattleIntent.AUTO,
            )
            duplicate_policy = getattr(
                resource_policy,
                "duplicate_encounter_policy",
                DuplicateEncounterPolicy.RUN,
            )
            intent = (
                WildBattleIntent.DEFEAT
                if first_battle
                else choose_wild_battle_intent(
                    WildBattlePolicyInput(
                        preparation_requested=_preparation_requested(),
                        opportunistic_training=_opportunistic_training_wanted(),
                        harmless_foe_exp=_harmless_foe_exp_worth(encounter),
                        transit_requested=resource_policy is None,
                        duplicate_encounter=duplicate_encounter,
                        policy_intent=policy_intent,
                        duplicate_policy=duplicate_policy,
                    )
                )
            )
            context.campaign_wild_battle_intent = intent.value
            _report_wild_battle_intent("wild_boundary", intent, controller, objective)
            preparation_requested = _preparation_requested()
            party = None
            snapshot = None
            decision = None
            low_health_for_preparation = False
            if preparation_requested:
                try:
                    party = tuple(get_party())
                    low_health_for_preparation = heal_benefit(
                        supplies_from_pokemon(party), PERMISSIVE_DIFFICULTY
                    ).should_heal
                except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
                    low_health_for_preparation = False
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_WILD_BATTLE_INTENT: "
                    f"intent={intent.value!r} objective={getattr(objective, 'objective_id', None)!r} "
                    f"preparation={preparation_requested!r} "
                    f"duplicate={duplicate_encounter!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_WILD_BATTLE_INTENT",
            )
            if resource_policy is not None:
                if party is None:
                    party = tuple(get_party())
                snapshot = ResourceSnapshot(
                    tuple(
                        PartyResource(
                            pokemon.current_hp,
                            pokemon.total_hp,
                            getattr(pokemon.status_condition, "value", None),
                            pokemon.current_hp <= 0,
                            *damaging_pp(pokemon),
                        )
                        for pokemon in party
                    )
                )
                decision = assess_wild_encounter(resource_policy, snapshot, RouteRecovery())
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RESOURCE: "
                        f"objective={resource_policy.objective_id} encounter=wild "
                        f"hp_ratio={snapshot.worst_hp_ratio:.3f} "
                        f"missing_hp={snapshot.total_missing_hp} "
                        f"encounter_policy={resource_policy.encounters.value} "
                        f"decision={decision.value}"
                    ),
                    trace=True,
                )
                if decision is ResourceDecision.PREFER_RUN:
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_RESOURCE: wild intent retains planner ownership "
                            f"intent={intent.value!r} preparation={preparation_requested!r}"
                        ),
                        trace=True,
                    )
            request_recovery = getattr(controller, "request_recovery_after_wild_battle", None)
            resource_boundary_requires_recovery = low_health_for_preparation or (
                decision is ResourceDecision.PREFER_RUN
                and snapshot is not None
                and heal_benefit(supplies_from_resources(snapshot.party), PERMISSIVE_DIFFICULTY).should_heal
            )
            if encounter is not None and resource_boundary_requires_recovery and callable(request_recovery):
                request_recovery("wild_battle_resource_boundary")
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RESOURCE: wild battle completed its battle-boundary handoff "
                        f"intent={intent.value!r} preparation={preparation_requested!r} "
                        f"low_health_for_preparation={low_health_for_preparation!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_WILD_BATTLE_RECOVERY_HANDOFF",
                )
        # Ordinary campaign-owned battles should rotate the lowest-level
        # living party member into the lead.  The explicit handlers above
        # retain their specialized policies, and legal wild captures were
        # handed to the campaign capture strategy before reaching this point. This applies
        # to trainer battles too, where ``encounter`` is None.
        return self._campaign_battle_strategy_for_objective(objective)

    def capture_battle_strategy(self):
        """Return the campaign capture policy for the battle listener."""

        return NuzlockeCaptureStrategy()

    def on_spotted_by_trainer(self) -> None:
        """Recheck campaign readiness when a trainer battle becomes imminent."""

        controller = getattr(self, "controller", None)
        request_recheck = getattr(controller, "request_readiness_recheck", None)
        if callable(request_recheck):
            request_recheck("trainer_spotted")

    def on_battle_ended(self, outcome) -> None:
        """Invalidate readiness after a battle changes party or route state."""

        game_clock.battle_ended()
        from modules.nuzlocke.benching import end_battle_roster

        end_battle_roster()
        if getattr(self, "_active_battle_wild", None) is True:
            _count_wild_battle_experience(begin=False)
        if outcome is BattleOutcome.Won and getattr(self, "_active_battle_wild", None) is not True:
            checkpoints = tuple(getattr(self, "_active_trainer_checkpoints", ()) or ())
            if not checkpoints:
                # This is only a compatibility fallback for a battle that was
                # entered before the latch existed. Do not use the readiness
                # checkpoint here: it may already describe the next trainer.
                checkpoint = getattr(context, "campaign_active_trainer_checkpoint", None)
                checkpoints = (checkpoint,) if checkpoint is not None else ()
            for checkpoint in checkpoints:
                _remember_defeated_trainer(checkpoint)
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TRAINER_BATTLE_HANDOFF: "
                    f"outcome='Won' cleared={tuple(getattr(checkpoint, 'checkpoint_id', None) for checkpoint in checkpoints)!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_TRAINER_BATTLE_HANDOFF",
            )
        self._active_trainer_checkpoints = ()
        context.campaign_active_trainer_checkpoint = None

        pending_fainted = getattr(self, "_pending_fainted_identities", None)
        if pending_fainted is None:
            pending_fainted = self._pending_fainted_identities = set()
        try:
            party = get_party()
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            party = ()
        pending_fainted.update(
            identity
            for pokemon in party
            if getattr(pokemon, "current_hp", 0) <= 0
            and (identity := PokemonIdentity.from_pokemon(pokemon)) is not None
        )
        if _training_declined_needs_recovery(
            outcome,
            getattr(context, "campaign_wild_battle_intent", None),
            getattr(self, "_active_battle_wild", None),
            party,
        ):
            request_recovery = getattr(getattr(self, "controller", None), "request_recovery_after_wild_battle", None)
            if callable(request_recovery):
                request_recovery("training_planner_declined")
                print_always(
                    lambda: (
                        "CAMPAIGN_TRAINING_DECLINED_RECOVERY: "
                        "a training fight ended in an escape with the lead hurt; going to recover before training again"
                    )
                )

        # Campaign tactical loops are suspended while BattleListener owns the
        # battle. Trainer battles can move/defeat an overworld object, so the
        # cached route must be discarded. Wild battles do not alter route
        # geometry; retaining their route avoids a synchronous world search
        # after every encounter. Readiness is still refreshed below in both
        # cases so HP, party, and Poké Ball changes are observed.
        wild_battle = getattr(self, "_active_battle_wild", None)
        self._active_battle_wild = None
        context.campaign_wild_battle_intent = None
        if wild_battle is not True:
            self._clear_background_route_state()
        controller = getattr(self, "controller", None)
        selection = getattr(controller, "last_selection", None)
        objective = getattr(selection, "objective", None)
        notify_battle_ended(invalidate_navigation=wild_battle is not True)
        diagnostic_print(
            lambda: (
                "CAMPAIGN_BATTLE_ENDED: "
                f"frame={getattr(context, 'frame', None)!r} outcome={outcome!r} "
                f"objective={getattr(getattr(self.controller, 'last_selection', None), 'objective', None)!r} "
                f"facts={runtime_campaign_state().campaign_facts!r}"
            ),
            trace=True,
        )
        scheduler = getattr(self, "_readiness_scheduler", None)
        request_recheck = getattr(controller, "request_readiness_recheck", None)
        if callable(request_recheck):
            request_recheck("battle_ended")
        elif scheduler is not None:
            # Keep lightweight/test embeddings safe when they provide only a
            # scheduler and not the full campaign controller. The normal mode
            # path invalidates through the controller so the pending
            # ownership boundary and scheduler cache stay synchronized.
            scheduler.invalidate("battle_ended")
        # The battle listener owns the immediate return-to-field boundary.
        # Keep a second, mode-level event so special battle strategies and a
        # capture/recovery handoff cannot skip the overworld lead policy.
        self._lead_handoff_pending = True

    def _observe_campaign_boundary(self, controller) -> None:
        """Invalidate campaign planning when a coarse ROM boundary changes."""

        current = self._cheap_readiness_context()
        if not getattr(self, "_campaign_boundary_context_seen", False):
            self._campaign_boundary_context_seen = True
            self._last_campaign_boundary_context = current
            return

        previous = self._last_campaign_boundary_context
        self._last_campaign_boundary_context = current
        if current == previous:
            return

        reason = "campaign_boundary_changed"
        if isinstance(previous, tuple) and isinstance(current, tuple):
            if len(previous) >= 5 and len(current) >= 5 and previous[-1] != current[-1]:
                reason = "encounter_stage_changed"
            elif len(previous) > 1 and len(current) > 1 and previous[1] != current[1]:
                reason = "map_changed"
            elif len(previous) > 0 and len(current) > 0 and previous[0] != current[0]:
                reason = "game_state_changed"
            elif len(previous) > 2 and len(current) > 2 and previous[2] != current[2]:
                reason = "control_boundary_changed"
            elif len(previous) > 3 and len(current) > 3 and previous[3] != current[3]:
                reason = "pokeball_inventory_changed"
            elif len(previous) > 4 and len(current) > 4 and previous[4] != current[4]:
                reason = "party_state_changed"
            elif len(previous) > 5 and len(current) > 5 and previous[5] != current[5]:
                reason = "inventory_changed"
            elif len(previous) > 6 and len(current) > 6 and previous[6] != current[6]:
                reason = "campaign_fact_changed"

        request_recheck = getattr(controller, "request_readiness_recheck", None)
        request_refresh = getattr(controller, "request_refresh", None)
        if callable(request_recheck):
            request_recheck(reason)
        elif callable(request_refresh):
            request_refresh(reason)

    def run(self) -> Generator:
        """Yield frame boundaries while the campaign controller remains active."""

        # CampaignProgression owns campaign intent from the first observation.
        # The selected objective's executor owns frame-local emulator details.
        previous = None
        previous_phase = None
        from modules.battle_scene_option import apply_battle_scene_preference, apply_text_speed_preference
        from modules.game_profile import require_campaign_profile

        # Fail closed: no verified campaign profile for this game, no campaign (raises UnsupportedGameError).
        require_campaign_profile(context.rom)

        from modules.native_wait_guard import live_guard

        native_wait_guard = live_guard()
        from modules.native_wait_guard import live_start_menu_guard

        start_menu_guard = live_start_menu_guard()
        while True:
            native_wait_guard.step()  # a script waiting for A/B that no capability answers (a sign's message) is released after 90 frames
            start_menu_guard.step()  # a start menu left open by a dropped errand is closed after 600 frames
            apply_battle_scene_preference()  # a no-op unless battle animations are switched off for development
            apply_text_speed_preference()  # a no-op unless the game's profile says the bot writes its text speed (FireRed, LeafGreen)
            if getattr(self, "_whiteout_continuation_pending", False):
                self._whiteout_continuation_pending = False
                diagnostic_print(
                    "CAMPAIGN_WHITEOUT_CONTINUATION: starting PC roster replacement",
                    trace=True,
                    prefix="CAMPAIGN_WHITEOUT_CONTINUATION",
                )
                try:
                    yield from execute_whiteout_continuation()
                except Exception as error:
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_WHITEOUT_CONTINUATION_FAILED: "
                            f"exception_type={type(error).__name__!r} error={error!r}"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_WHITEOUT_CONTINUATION_FAILED",
                    )
                    if isinstance(error, RunLostError):
                        # A run with no living PC continuation is a normal
                        # autonomous terminal outcome. Reset the emulator and
                        # let the opening/campaign capability start the next
                        # fresh run; manual mode must never be the loss path.
                        diagnostic_print(
                            lambda: (
                                "CAMPAIGN_RUN_LOST_RESTART: " f"reason={error!r} action='emulator_reset_and_restart'"
                            ),
                            trace=True,
                            prefix="CAMPAIGN_RUN_LOST_RESTART",
                        )
                        context.message = "Run lost; restarting the campaign autonomously."
                        context.emulator.reset_held_buttons()
                        context.emulator.reset()
                        return
                    context.message = f"Whiteout continuation failed: {error}. Switched back to manual mode."
                    context.set_manual_mode()
                    return
                self.controller.request_refresh("whiteout_continuation_completed")
                self._lead_handoff_pending = True
            controller = self._campaign_controller()
            from modules.replay_bookkeeping import on_step as _replay_bookkeeping_on_step

            _replay_bookkeeping_on_step(controller)
            self._observe_campaign_boundary(controller)
            state = controller.step()
            marker = (state.status, state.objective_id, state.reason)
            if _arrival_lead_due(
                state.objective_id, _current_map_value(), getattr(self, "_lead_arrival_checked", None)
            ):
                # The capture lead is only chosen once the player stands on the hunt map (``_capture_lead_candidate``), but the handoff that picks
                # leads ran earlier, in another town (audit B1, the Route 22 Mankey). Arrival is a lead boundary too.
                self._lead_arrival_checked = (state.objective_id, _current_map_value())
                self._lead_handoff_pending = True
                diagnostic_print(
                    lambda: f"CAMPAIGN_FIELD_LEAD_ARRIVAL: objective={state.objective_id!r} map={_current_map_value()!r} reason='re-evaluate the capture lead on the hunt map'",
                    trace=True,
                    prefix="CAMPAIGN_FIELD_LEAD_ARRIVAL",
                )
            lead_handoff_pending = getattr(self, "_lead_handoff_pending", False)
            if getattr(state, "execution_phase", "CAMPAIGN") == "RECOVERY" and previous_phase != "RECOVERY":
                # A readiness pass may have started speculative trainer-route
                # analysis while the recovery route was still being resolved.
                # Once the controller owns the recovery stop, that analysis
                # cannot affect the mounted plan and only competes with the
                # emulator while the recovery generator is executing.
                self._clear_background_route_state()
            if (
                getattr(state, "execution_phase", "CAMPAIGN") == "CAMPAIGN"
                and state.status.value == "ready"
                and (
                    lead_handoff_pending
                    or previous_phase == "RECOVERY"
                    or (
                        previous is not None
                        and getattr(previous[0], "value", previous[0]) == "ready"
                        and previous[1] is not None
                        and state.objective_id is not None
                        and previous[1] != state.objective_id
                    )
                )
            ):
                if previous_phase == "RECOVERY":
                    self._clear_background_route_state()
                reason = (
                    "battle_or_capture_completed"
                    if lead_handoff_pending
                    else "recovery_completed" if previous_phase == "RECOVERY" else "campaign_objective_handoff"
                )
                self._lead_handoff_pending = False
                # Trainer exposure has its own final staging boundary. The
                # general field-lead policy must not rotate the party here,
                # between trainer readiness and the engagement route.
                trainer_exposure_owner = _campaign_goal_owns_trainer_exposure(getattr(state, "tactical_goal", None))
                if trainer_exposure_owner:
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_FIELD_LEAD_HANDOFF: "
                            f"rotated=False reason={reason!r} "
                            "deferred_to='trainer_exposure_staging'"
                        ),
                        trace=True,
                    )
                    previous = marker
                    previous_phase = getattr(state, "execution_phase", "CAMPAIGN")
                    continue
                try:
                    leveling_strategy = NuzlockeLevelBalancingBattleStrategy()
                except (AttributeError, RuntimeError, TypeError, ValueError, IndexError) as error:
                    # Opening campaign objectives can hand off before the
                    # starter has been inserted into the party. The lead
                    # policy has nothing to enforce at that boundary; defer
                    # it until the next battle/recovery event.
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_FIELD_LEAD_HANDOFF: "
                            f"rotated=False reason={reason!r} "
                            f"strategy_unavailable={type(error).__name__!r}"
                        ),
                        trace=True,
                    )
                else:
                    objective = getattr(getattr(state, "selection", None), "objective", None)
                    yield from _await_boss_assessment_for_lead(objective)
                    field_context = build_campaign_field_lead_context(
                        objective,
                        campaign_state=runtime_campaign_state(),
                    )
                    yield from ensure_campaign_field_lead(
                        leveling_strategy,
                        field_context,
                        reason=reason,
                    )
            if marker != previous:
                diagnostic_print(
                    f"CAMPAIGN: status={state.status.value} objective={state.objective_id!r} "
                    f"reason={state.reason!r}",
                    trace=True,
                )
                previous = marker
            previous_phase = getattr(state, "execution_phase", "CAMPAIGN")
            if state.status.value == "complete":
                context.campaign_status = CampaignStatus.complete_status()
            elif state.status.value != "ready" and state.objective_id is None:
                context.campaign_status = CampaignStatus(None, None, f"Campaign {state.status.value}")
            # Startup observations can be transiently unavailable while the
            # ROM is booting. Keep the campaign controller mounted so the
            # next frame can re-observe and plan; UNKNOWN/BLOCKED are not
            # emulator phases and are not ownership handoffs.
            if state.status.value in {"unknown", "blocked"}:
                yield
                continue
            if state.status.value == "complete":
                # Returning here made the main loop build a fresh mode (and controller) every other frame for as long as the campaign
                # stayed complete: ~400 console calls a second after the Brock win (audit 2026-12-09). Stay mounted and idle instead, and look
                # again after a pause in case the campaign's facts change.
                if not getattr(self, "_completion_announced", False):
                    self._completion_announced = True
                    print_always(
                        lambda: "CAMPAIGN_COMPLETE: every objective of the campaign goal is done; waiting (checking again every few seconds)"
                    )
                for _ in range(self.COMPLETE_RECHECK_FRAMES):
                    yield
                continue
            if state.status.value != "ready":
                return
            yield
