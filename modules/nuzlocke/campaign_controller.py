"""Small orchestration layer for the ordered campaign."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from typing import Callable, Generator, Iterator, Any
import json
import traceback

from modules import recent_activity
from time import monotonic
from modules.trainer_readiness import BACKGROUND_ASSESSMENT_SECONDS, background_assessment_age
from functools import lru_cache

from modules.agent_control import AgentControlLoop, observe_agent
from modules.goals import (
    ActivateTrigger,
    EncounterMode,
    EngageTrainer,
    Goal,
    GoalConstraints,
    NavigationGoal,
    ReachLocation,
    ReachWarp,
    SemanticTarget,
    TrainerEngagementMode,
    TrainerMode,
)
from modules.context import context
from modules.interaction_state import InteractionPhase, InteractionType, classify_interaction, observe_interaction
from modules.memory import GameState, get_game_state
from modules.tasks import get_tasks
from modules.navigation import (
    GoalAwareNavigator,
    NavigationError,
    NavigationSearchLimitExceeded,
    NavigationWorld,
    resolve_trainer_engagement_plan,
)
from modules.game_clock import active_game_seconds, battle_wall_seconds, game_seconds
from modules.trainer_checkpoints import objective_owned_checkpoints, trainer_checkpoint_for_id
from modules.trainer_identity import TrainerKeyedDict, parse_trainer_affordance, trainer_ids_match
from modules.nuzlocke.healing_benefit import PERMISSIVE_DIFFICULTY
from modules.modes.util.lead_rotation import (
    CampaignTrainerLeadFailure,
    ensure_campaign_double_partner,
    ensure_campaign_trainer_lead,
)

from .campaign_execution import CampaignExecutionResult, CampaignExecutionStatus, adapt_campaign_execution
from .campaign_objectives import (
    ObjectiveSelection,
    ObjectiveStatus,
    campaign_progress_signature,
    campaign_restock_item_summary,
    campaign_frontier_summary,
    campaign_task_diagnostics,
    select_campaign_objective,
    select_available_campaign_task,
    heal_party_objective,
)
from modules.console import (
    diagnostic_print,
    print_always,
    format_campaign_objective_id,
    print_campaign_frontier,
    print_campaign_snapshot,
    print_recovery_handoff,
    print_recovery_plan,
    print_recovery_failure,
)
from .campaign_status import CampaignStatus, recovery_status
from .campaign_state import CampaignState, Fact, FactStatus
from .snapshots import CampaignObservationLifecycle
from modules.world_navigation import PlanningRoutePending
from .readiness_diagnostics import (
    CampaignReadinessPolicy,
    ProgressionReadinessDiagnostic,
    ReadinessDecision,
    ReadinessReason,
    evaluate_progression_readiness,
    _readiness_calculation_pending,
)
from .campaign_planner import CampaignPlan, build_campaign_plan, RecoveryStop
from .rule_config import CampaignRuleId


def _preparation_party_signature() -> tuple:
    """What preparation can change about the party: species, level and max HP of each member."""

    try:
        from .resource_runtime import _party_growth_signature
        from modules.pokemon_party import get_party

        return _party_growth_signature(get_party())
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError, IndexError):
        return ()


# Trainers the campaign chose not to engage, keyed to the party they were declined with (owner, 2026-11-24: "if there isn't a
# better line then don't engage"). A hazard that is not a story or mandatory battle is fought only on a line preparation
# actually established; when preparation stalls or runs out of room the trainer stays an avoided hazard until the party changes.
_declined_trainer_engagements: TrainerKeyedDict = TrainerKeyedDict()


def checkpoint_may_be_declined(checkpoint) -> bool:
    """Whether the campaign may refuse this trainer: it is not verified as a mandatory battle.

    ``mandatory`` decides (owner rule: only verified mandatory checkpoints own a route). ``checkpoint_kind`` is deliberately not consulted for
    "mandatory_battle": route-derived facts carry that as a default while ``mandatory`` is False (Karen, Gina & Mia in run 60).
    """

    if checkpoint is None or getattr(checkpoint, "mandatory", False):
        return False
    return str(getattr(checkpoint, "checkpoint_kind", "hazard")) != "story"


def decline_trainer_engagement(trainer_id, party_signature) -> None:
    if trainer_id is not None:
        _declined_trainer_engagements[trainer_id] = tuple(party_signature)


def _party_level_band() -> int:
    try:
        return int(context.config.nuzlocke_rules.party_level_band)
    except (AttributeError, TypeError, ValueError):
        return 4


def _clamp_to_level_band(party, targets: dict) -> dict:
    """Targets clamped so no member runs more than ``party_level_band`` levels ahead of the weakest living, unbenched member (``level_band``)."""

    from modules.nuzlocke import level_band
    from modules.nuzlocke.benching import is_benched
    from modules.nuzlocke.identity import PokemonIdentity

    levels = {}
    for pokemon in party:
        identity = PokemonIdentity.from_pokemon(pokemon)
        if (
            identity is not None
            and identity in targets
            and getattr(pokemon, "current_hp", 0) > 0
            and not is_benched(pokemon)
        ):
            levels[identity] = int(pokemon.level)
    if not levels:
        return targets
    ceiling = max(int(target) for target in targets.values())
    clamped = level_band.clamp_targets(levels, ceiling, _party_level_band())
    return {identity: min(int(target), clamped.get(identity, int(target))) for identity, target in targets.items()}


# Trainers the campaign could not reach: no staging tile exists for them on their map. That is a fact about the map, not about readiness, so it is
# remembered against the map's state (its trainers' defeat flags) and the field moves the party can use, and a level gained does not lift it.
# Emerald round 6 retried the unreachable Route 116 trainers 20 times, ~1800 frames each, because every level-up lifted a party-keyed refusal.
_unreachable_trainer_engagements: TrainerKeyedDict = TrainerKeyedDict()

_FIELD_MOVES = ("Cut", "Surf", "Strength", "Rock Smash", "Flash", "Dive", "Waterfall", "Fly")


def _field_move_signature() -> tuple:
    """The field moves the party can use now: which it knows, and which badges are held. A change here can open a route that was closed."""

    try:
        from modules.pokemon_party import get_party

        party = get_party()
        known = tuple(move for move in _FIELD_MOVES if party.has_pokemon_with_move(move))
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError, IndexError):
        known = ()
    badges = []
    try:
        from modules.memory import get_event_flag

        badges = [index for index in range(1, 9) if get_event_flag(f"BADGE0{index}_GET")]
    except Exception:  # an aid: unreadable flags leave the signature to the moves alone
        badges = []
    return known, tuple(badges)


def _trainer_map_state_signature(map_id) -> tuple | None:
    """The defeat flags of every trainer on the current map, or ``None`` when the player is not on ``map_id`` (the map cannot be observed from elsewhere)."""

    current = _sample_player_map()
    if current is None or current != tuple(getattr(map_id, "value", map_id) or ()):
        return None
    flags = CampaignController._trainer_flags_on_map()
    return tuple(sorted(flags.items()))


def decline_unreachable_trainer(trainer_id, map_id) -> None:
    """Remember that ``trainer_id`` has no staging tile on ``map_id`` given the map's trainer flags and the party's field moves."""

    if trainer_id is None:
        return
    _unreachable_trainer_engagements[trainer_id] = (
        getattr(map_id, "value", map_id),
        _trainer_map_state_signature(map_id),
        _field_move_signature(),
    )


def _unreachable_still_holds(trainer_id) -> bool:
    record = _unreachable_trainer_engagements.get(trainer_id)
    if record is None:
        return False
    map_id, map_state, field_moves = record
    if field_moves != _field_move_signature():
        return False  # a new field move or badge can open the way
    if map_state is None:
        return True  # declined from off the map: nothing observed about the map can have changed yet
    current_state = _trainer_map_state_signature(map_id)
    return current_state is None or current_state == map_state  # off the map again: still the state it was declined in


def trainer_engagement_declined(trainer_id) -> bool:
    """Whether ``trainer_id`` is refused now: declined with the party as it is (a level gained since lifts that), or unreachable on a map whose
    state and the party's field moves are unchanged (a level gained does not lift that).

    The stores are ``TrainerKeyedDict``s, so either spelling of the id finds the same record.
    """

    if trainer_id is None:
        return False
    declined = _declined_trainer_engagements.get(trainer_id)
    if declined is not None and declined == tuple(_preparation_party_signature()):
        return True
    return _unreachable_still_holds(trainer_id)


def _escalated_preparation_target(last_target: int) -> int:
    """``training_ceiling.next_preparation_target`` over the members that can still train (alive, not benched). A member with no attack is one of
    them: it is trained by being tagged, and the ceiling waits for it like any other."""

    try:
        from modules.nuzlocke import training_ceiling
        from modules.nuzlocke.benching import is_benched
        from modules.pokemon_party import get_party

        levels = [
            int(pokemon.level)
            for pokemon in get_party()
            if not getattr(pokemon, "is_egg", False)
            and getattr(pokemon, "current_hp", 0) > 0
            and not is_benched(pokemon)
        ]
        return training_ceiling.next_preparation_target(last_target, levels)
    except Exception:  # an aid: unreadable party facts keep the old rule
        return int(last_target) + 1


def _preparation_stall_decision(
    same_checkpoint: bool, previous_signature, signature, stalled_rounds: int, limit: int = 2
) -> tuple[int, bool]:
    """Return ``(stalled_rounds, hand_off)`` for one more request to prepare.

    A round that left the party exactly as it was (training ended at once, for example because the
    preparation's own ready check disagreed with the gate) must not escalate the level target again.
    After ``limit`` such rounds (two; one when losing the fight is acceptable) the controller hands the fight to the battle plan.
    """

    if same_checkpoint and signature == previous_signature:
        stalled_rounds += 1
    else:
        stalled_rounds = 0
    return stalled_rounds, stalled_rounds >= limit


# Refresh reasons a refresh() sets itself while returning READY with nothing mounted. The caller must
# keep them pending: clearing them strands the controller (run 30 idled for 36,600 steps in a Mart after
# a skipped capture preparation, because nothing re-selected an objective).
_REFRESH_REASONS_KEPT_WHEN_READY = frozenset(
    {
        "encounter_stage_recovery_pending",
        "encounter_stage_blocked_retry",
        "capture_preparation_skipped",
        # A preparation hand-off returns READY with nothing mounted; the next refresh is what mounts the objective itself.
        "trainer_preparation_stalled",
        "trainer_preparation_cap_reached",
        # Declining a trainer returns READY with nothing mounted (run 57 idled 614 s on it): the next refresh re-selects the objective.
        "trainer_engagement_declined",
        # The fallback ladder changed what the next selection should see (released work, a refused area).
        "fallback_ladder",
    }
)

# A parked controller whose unknown has not changed for this long stops waiting and climbs the fallback ladder.
_PARKED_UNCERTAINTY_SECONDS = 45.0
_REFUSED_AREA_SECONDS = 600.0
_LADDER_REASONS = frozenset({ReadinessReason.RECOVERY_CAPABILITY_UNKNOWN, ReadinessReason.RECOVERY_UNAVAILABLE})
# A capability that keeps raising the same navigation/tactical error is parked on a backoff timer (``tactical execution failed N times with
# the same error; retrying in 30s``); retrying the same plan from the same place is the other way a controller idles forever (live run 69).
_TACTICAL_EXCEPTION_TEXT = "tactical execution failed"


def _ladder_reason(transition_reason) -> str | None:
    """Which parked situation the fallback ladder handles, from the controller's own transition reason, or ``None``."""

    text = str(transition_reason)
    for candidate in _LADDER_REASONS:
        if candidate.value in text:
            return candidate.value
    if _TACTICAL_EXCEPTION_TEXT in text:
        return "TACTICAL_EXCEPTION"
    return None


def _objective_is_optional_work(objective_id) -> bool:
    """Preparation, training and encounter hunts can be released or redirected; required story work cannot."""

    return isinstance(objective_id, str) and (
        objective_id.startswith("prepare_")
        or objective_id.startswith("obtain_encounter")
        or objective_id.startswith("collect_item:")
    )


def _block_failing_optional_objective(controller, error: BaseException, count: int) -> bool:
    """Give up an optional objective whose capability keeps failing the same way, until the campaign makes progress.

    Required and safety objectives are never blocked here: the path to the goal has to be fixed, not skipped. Returns whether it blocked.
    """

    objective = getattr(getattr(controller, "last_selection", None), "objective", None)
    objective_id = getattr(objective, "objective_id", None)
    if objective is None or objective_id is None or getattr(objective, "task_kind", None) != "optional":
        return False
    signature = getattr(controller, "_progress_signature", None)
    if signature is None:
        return False
    blocked = getattr(context, "campaign_blocked_objectives", None)
    if not isinstance(blocked, dict):
        blocked = context.campaign_blocked_objectives = {}
    blocked[objective_id] = signature
    reasons = getattr(context, "campaign_blocked_reasons", None)
    if not isinstance(reasons, dict):
        reasons = context.campaign_blocked_reasons = {}
    reasons[objective_id] = f"{type(error).__name__}: {str(error)[:160]}"
    controller._tactical_loop = None
    controller._refresh_required = True
    controller._refresh_required_reason = "optional_objective_blocked"
    controller._deferred_refresh_at = None
    controller.transition_reason = (
        f"optional objective {objective_id} blocked after {count} identical failures "
        f"({type(error).__name__}: {str(error)[:100]}); returning to the frontier"
    )
    print_always(
        lambda: (
            "CAMPAIGN_OBJECTIVE_BLOCKED: "
            f"objective={objective_id!r} failures={count} error={type(error).__name__}: {str(error)[:200]} "
            "action='return to the frontier until a badge or story objective completes'"
        )
    )
    return True


def _block_optional_objective_id(controller, objective_id: str, reason: str) -> bool:
    """Set one optional objective aside until the campaign next makes progress (the same block the failure path uses)."""

    signature = getattr(controller, "_progress_signature", None)
    if signature is None or not _objective_is_optional_work(objective_id):
        return False
    blocked = getattr(context, "campaign_blocked_objectives", None)
    if not isinstance(blocked, dict):
        blocked = context.campaign_blocked_objectives = {}
    blocked[objective_id] = signature
    reasons = getattr(context, "campaign_blocked_reasons", None)
    if not isinstance(reasons, dict):
        reasons = context.campaign_blocked_reasons = {}
    reasons[objective_id] = reason[:160]
    controller._tactical_loop = None
    controller._refresh_required = True
    controller._refresh_required_reason = "optional_objective_blocked"
    controller._deferred_refresh_at = None
    return True


_TRAVEL_FAILURES = frozenset({"NavigationError", "NavigationSearchCancelled"})


def _pickup_map_const(objective_id) -> str | None:
    """The map a ``collect_item:`` objective is on, or ``None`` for any other objective."""

    if not isinstance(objective_id, str) or not objective_id.startswith("collect_item:"):
        return None
    return objective_id.removeprefix("collect_item:").split(":", 1)[0] or None


def _note_pickup_travel_failure(controller, error: BaseException) -> bool:
    """Give up every pickup on a map the walk there keeps failing for, whichever pickup of it was selected.

    Supervised round 23 replay: the avatar stood at Route 3's west end and the planner alternated between the Mt. Moon Rare Candy and TM09
    for 244 s. Every attempt failed to route (``No legal route`` under trainer avoidance, or the 10 s search budget), but the failures differed
    in message and in objective id, so no streak of identical failures reached the give-up threshold. Failures to travel are counted per
    destination map, and the whole map's pickups are set aside together until the campaign makes progress. Returns whether it blocked.
    """

    map_const = _pickup_map_const(getattr(controller, "current_objective_id", None))
    if map_const is None or type(error).__name__ not in _TRAVEL_FAILURES:
        return False
    signature = getattr(controller, "_progress_signature", None)
    counts = getattr(controller, "_pickup_travel_failures", None)
    if counts is None or counts[0] != signature:
        counts = controller._pickup_travel_failures = (signature, {})
    tally = counts[1]
    tally[map_const] = tally.get(map_const, 0) + 1
    if tally[map_const] < _OPTIONAL_OBJECTIVE_ABANDON_AFTER:
        return False
    from modules.map_items import load_map_items
    from modules.nuzlocke.pickup_tasks import collect_item_objective_id

    reason = f"{type(error).__name__} travelling to {map_const}: {str(error)[:100]}"
    ids = {collect_item_objective_id(p) for p in load_map_items() if p.map_const == map_const}
    ids.add(controller.current_objective_id)
    blocked = [name for name in sorted(ids) if _block_optional_objective_id(controller, name, reason)]
    if not blocked:
        return False
    tally[map_const] = 0
    print_always(
        lambda: (
            f"CAMPAIGN_PICKUP_TRAVEL_BLOCKED: map={map_const!r} pickups={len(blocked)} "
            f"failures={_OPTIONAL_OBJECTIVE_ABANDON_AFTER} error={type(error).__name__}: {str(error)[:160]} "
            "action='set the map's pickups aside until the campaign makes progress'"
        )
    )
    return True


def _set_aside_objective(controller, objective_id: str, reason: str) -> str | None:
    """Set one objective aside so the frontier moves on; returns how (``blocked`` or ``deferred``) or ``None`` when it is mandatory.

    An optional objective is blocked until the campaign next makes progress. A restock is deferred on the current map (a map change reopens
    it), which is how a restock that cannot be funded already gives itself up. Mandatory work is never set aside.
    """

    if _block_optional_objective_id(controller, objective_id, reason):
        return "blocked"
    if objective_id in _RESTOCK_OBJECTIVE_IDS:
        position = _player_position_key()
        if position is None:
            return None
        # The marker ``campaign_objectives._restock_is_deferred_on_current_map`` reads; a map change clears it.
        from .campaign_objectives import record_restock_deferral

        record_restock_deferral(objective_id, position[0], context)
        print_always(
            lambda: f"CAMPAIGN_RESTOCK_DEFERRED: objective={objective_id!r} map={position[0]!r} reason={reason!r} marker_set=True"
        )
        context.campaign_restock_phase = "campaign_resume"
        context.campaign_restock_owner = None
        controller._tactical_loop = None
        controller._refresh_required = True
        controller._refresh_required_reason = "restock_deferred_by_no_progress_guard"
        return "deferred"
    return None


def _player_position_key():
    try:
        from modules.player import get_player_avatar

        avatar = get_player_avatar()
        return (avatar.map_group_and_number, avatar.local_coordinates)
    except Exception:  # a progress key is only an aid
        return None


def _party_experience_total() -> int | None:
    try:
        from modules.pokemon_party import get_party

        return sum(int(pokemon.total_exp) for pokemon in get_party() if not getattr(pokemon, "is_egg", False))
    except Exception:  # a progress key is only an aid
        return None


def _resource_progress_key():
    """What a Center visit, a purchase or a bag change alters: each party member's HP and move PP, the wallet, and the bag contents.

    Healing or shopping changes none of experience, position or story progress, so without this the no-progress detector read a Center visit as a dead end.
    """

    try:
        from modules.items import get_item_bag
        from modules.player import get_player_avatar
        from modules.pokemon_party import get_party

        party = tuple(
            (int(pokemon.current_hp), tuple(int(move.pp) for move in pokemon.moves if move is not None))
            for pokemon in get_party()
            if not getattr(pokemon, "is_egg", False)
        )
        return (party, get_player_avatar().money, hash(bytes(get_item_bag()._data)))
    except Exception:  # a progress key is only an aid
        return None


def _battle_in_progress() -> bool:
    try:
        from modules.battle_state import battle_is_active

        return bool(battle_is_active())
    except Exception:
        return False


def _recent_loop_completion_note(window_frames: int = 5) -> str:
    """Name the goal whose control loop finished just before a controller reports its tactical loop as stopped early, or ''."""

    recorded = getattr(context, "last_agent_loop_completion", None)
    frame = getattr(context, "frame", None)
    if not recorded or not isinstance(frame, int) or not isinstance(recorded[0], int):
        return ""
    if frame - recorded[0] > window_frames:
        return ""
    return f" (a control loop finished its goal {recorded[1]} at frame {recorded[0]}: {recorded[2]})"


class CampaignControllerStatus(Enum):
    """Lifecycle status exposed by the campaign controller."""

    READY = "ready"
    BLOCKED = "blocked"
    UNKNOWN = "unknown"
    COMPLETE = "complete"
    FAILED = "failed"
    RUN_LOST = "run_lost"


@dataclass(frozen=True, slots=True)
class CampaignControllerState:
    """Immutable controller state snapshot for GUI and integration consumers."""

    status: CampaignControllerStatus
    objective_id: str | None
    tactical_goal: Goal | None
    selection: ObjectiveSelection | None
    execution: CampaignExecutionResult | None
    reason: str
    execution_phase: str = "CAMPAIGN"
    recovery_status: str | None = None
    plan: CampaignPlan | None = None


TacticalLoopFactory = Callable[[Goal], Iterator[object]]
CampaignBoundaryHandler = Callable[[str], bool]
ReadinessProvider = Callable[[Any, Goal | None], ProgressionReadinessDiagnostic]
RecoveryFactory = Callable[[RecoveryStop], Iterator[object]]


# These are completed ROM milestones, not mutable resources. Keeping their
# high-water values prevents a transient battle/script read from rewinding the
# dependency planner to an earlier story objective.
_MONOTONIC_CAMPAIGN_FACTS = (
    "text_speed_fast",
    "new_game_setup_complete",
    "wall_clock_set",
    "rival_met",
    "birch_rescued",
    "starter_obtained",
    "intro_rival_battle_complete",
    "pokedex_received",
    "pokeballs_received",
    "visited_petalburg",
    "petalburg_wally_scene_complete",
    "petalburg_woods_scene_complete",
    "devon_goods_stolen",
    "devon_goods_reported",
    "devon_goods_recovered",
    "devon_goods_returned",
    "devon_goods_delivered",
    "devon_corp_3f_scene_complete",
    "visited_rustboro",
    "first_badge_obtained",
    "visited_dewford",
    "second_badge_obtained",
)

# A ROM observation can briefly expose a later map variable or flag while a
# script is being torn down.  A later milestone is not coherent evidence on
# its own: these are the causal boundaries that must already be observed (or
# have been durably confirmed) before a high-water value can be promoted.
_CAMPAIGN_FACT_PREREQUISITES = {
    "wall_clock_set": ("new_game_setup_complete",),
    "rival_met": ("new_game_setup_complete",),
    "birch_rescued": ("rival_met",),
    "starter_obtained": ("birch_rescued",),
    "intro_rival_battle_complete": ("starter_obtained",),
    "pokedex_received": ("intro_rival_battle_complete",),
    "pokeballs_received": ("pokedex_received",),
    "visited_petalburg": ("pokedex_received",),
    "petalburg_wally_scene_complete": ("visited_petalburg",),
    "petalburg_woods_scene_complete": ("petalburg_wally_scene_complete",),
    "visited_rustboro": ("petalburg_woods_scene_complete",),
    "devon_goods_stolen": ("first_badge_obtained",),
    "devon_goods_reported": ("devon_goods_stolen",),
    "devon_goods_recovered": ("devon_goods_stolen",),
    "devon_goods_returned": ("devon_goods_recovered",),
    "devon_goods_delivered": ("devon_goods_returned",),
    "devon_corp_3f_scene_complete": ("devon_goods_returned",),
    "first_badge_obtained": ("visited_rustboro",),
    "visited_dewford": ("first_badge_obtained",),
    "second_badge_obtained": ("visited_dewford",),
}

# FireRed and LeafGreen's story has its own causal chain (see ``frlg_campaign_facts``): the Emerald table above names Hoenn scenes that do not exist there, so applying
# it would leave ``first_badge_obtained`` waiting for ``visited_rustboro`` forever.
_FRLG_MONOTONIC_CAMPAIGN_FACTS = (
    "text_speed_fast",
    "new_game_setup_complete",
    "wall_clock_set",
    "starter_obtained",
    "intro_rival_battle_complete",
    "oak_parcel_obtained",
    "pokedex_received",
    "pokeballs_received",
    "viridian_old_man_tutorial_complete",
    "first_badge_obtained",
    "second_badge_obtained",
)
_FRLG_CAMPAIGN_FACT_PREREQUISITES = {
    "starter_obtained": ("new_game_setup_complete",),
    "intro_rival_battle_complete": ("starter_obtained",),
    "oak_parcel_obtained": ("intro_rival_battle_complete",),
    "pokedex_received": ("oak_parcel_obtained",),
    "pokeballs_received": ("pokedex_received",),
    "viridian_old_man_tutorial_complete": ("pokedex_received",),
    "first_badge_obtained": ("viridian_old_man_tutorial_complete",),
    "second_badge_obtained": ("first_badge_obtained",),
}
_FRLG_CAMPAIGN_FACTS_REQUIRING_CONFIRMATION = frozenset(
    {
        "intro_rival_battle_complete",
        "oak_parcel_obtained",
        "pokedex_received",
        "pokeballs_received",
        "viridian_old_man_tutorial_complete",
        "first_badge_obtained",
        "second_badge_obtained",
    }
)


def _campaign_fact_tables() -> tuple[tuple[str, ...], frozenset, dict]:
    """``(monotonic facts, facts needing two observations, causal prerequisites)`` of the game being played; Emerald's when the game cannot be told."""

    try:
        from .game_data import active_profile

        if active_profile().family == "frlg":
            return (
                _FRLG_MONOTONIC_CAMPAIGN_FACTS,
                _FRLG_CAMPAIGN_FACTS_REQUIRING_CONFIRMATION,
                _FRLG_CAMPAIGN_FACT_PREREQUISITES,
            )
    except Exception:
        pass
    return _MONOTONIC_CAMPAIGN_FACTS, _CAMPAIGN_FACTS_REQUIRING_CONFIRMATION, _CAMPAIGN_FACT_PREREQUISITES


# Require two controller observations. This is intentionally small: the
# controller is refreshed at event boundaries, not as a second emulator
# simulation, and a genuine save-backed milestone remains cheap to confirm.
_CAMPAIGN_FACT_CONFIRMATION_OBSERVATIONS = 2
_CAMPAIGN_FACTS_REQUIRING_CONFIRMATION = frozenset(
    {
        "birch_rescued",
        "intro_rival_battle_complete",
        "pokedex_received",
        "pokeballs_received",
        "visited_petalburg",
        "petalburg_wally_scene_complete",
        "petalburg_woods_scene_complete",
        "visited_rustboro",
        "devon_goods_stolen",
        "devon_goods_reported",
        "devon_goods_recovered",
        "devon_goods_returned",
        "devon_goods_delivered",
        "devon_corp_3f_scene_complete",
        "first_badge_obtained",
        "visited_dewford",
        "second_badge_obtained",
    }
)

_RESTOCK_OBJECTIVE_IDS = frozenset(
    {
        "restock_pokeballs",
        "restock_recovery_items",
    }
)

_RESTOCK_TRANSACTION_PHASES = frozenset(
    {
        "planned",
        "traveling",
        "shop_interaction",
        "purchase_complete",
        "mart_exit_complete",
        "recovery_pending",
        "recovery_active",
    }
)

# Preparation is a bounded resource decision.  Once the party is one level
# above the strongest known member of an unavoidable trainer, another pass
# through wild grass is no longer a justified default response to an
# unproven horizon.  The battle planner still owns the actual fight and may
# report the remaining risk at the engagement boundary.
_TRAINER_PREPARATION_OVERLEVEL_MARGIN = 1

# Encounter-stage route discovery is allowed to fail closed, but a blocked
# stage must still get a chance to observe a changed map/trainer boundary.
# Bound the retry cadence so the same expensive AVOID/IGNORE probes do not
# monopolize the frame loop while the route remains unchanged.
_ENCOUNTER_STAGE_RETRY_DELAY_MAX = 64

# Emerald installs these tasks before the battle callback changes the coarse
# game-state value.  During that window the avatar is already owned by the
# battle listener, but an overworld readiness read only reports that the
# avatar is not controllable.  Treat the ROM transition as authoritative so
# campaign planning does not tear down its loop and rebuild the frontier once
# per emulator frame.
_BATTLE_TRANSITION_TASKS = frozenset(
    {
        "Task_BattleStart",
        "Task_BattleTransition",
        "Task_BattleTransition_Intro",
        "Task_BattleTransitionMain",
    }
)


def _campaign_battle_transition_active() -> tuple[bool, str | None]:
    """Return whether battle ROM state currently owns the emulator frame.

    ``GameState`` is the normal signal.  The transition tasks are also needed
    because Emerald can leave the coarse state as ``OVERWORLD`` while its
    battle-start callback and transition animation are already active.  This
    probe is intentionally limited to cheap cached memory/task reads; a full
    overworld or interaction observation here would recreate the stutter it
    is meant to prevent.
    """

    try:
        game_state = get_game_state()
    except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
        game_state = None
    if game_state in {
        GameState.BATTLE,
        GameState.BATTLE_STARTING,
        GameState.BATTLE_ENDING,
    }:
        return True, f"game_state:{getattr(game_state, 'name', game_state)}"

    try:
        active_tasks = {getattr(task, "symbol", task) for task in (get_tasks() or ())}
    except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
        active_tasks = set()
    transition_tasks = active_tasks.intersection(_BATTLE_TRANSITION_TASKS)
    if transition_tasks:
        return True, f"tasks:{','.join(sorted(transition_tasks))}"
    return False, None


def _is_restock_interior_map(map_id: Any) -> bool:
    """Return whether ``map_id`` is a cataloged ordinary purchase interior."""

    try:
        from .game_data import pokeball_sources

        normalized_map_id = getattr(map_id, "value", map_id)
        return any(
            source.source_type == "pokemart" and source.interior_map.value == normalized_map_id
            for source in pokeball_sources()
        )
    except (AttributeError, ImportError, TypeError, ValueError):
        return False


def _restock_owns_mart_transaction(
    execution: CampaignExecutionResult,
    readiness: ProgressionReadinessDiagnostic,
) -> bool:
    """Return whether the mounted restock capability has reached a Mart and is in the middle of buying.

    Earning money is not buying: the readiness policy lets that phase heal (``earning_money`` is the one restock phase it releases), and the
    funding code asks for a Center before a funding fight. Holding the Mart for it cancelled that heal, so the funding wait expired, the
    capability failed and remounted, and asked again, 68 times in live run 52 (Petalburg Mart, five minutes, then NO_PROGRESS).
    """

    if getattr(context, "campaign_restock_phase", None) == "earning_money":
        return False
    return (
        execution.objective is not None
        and execution.objective.objective_id in _RESTOCK_OBJECTIVE_IDS
        and execution.capability is not None
        and _is_restock_interior_map(getattr(readiness, "current_map", None))
    )


def _restock_transaction_is_active() -> bool:
    """Return whether the restock capability still owns its transaction."""

    return getattr(context, "campaign_restock_phase", None) in _RESTOCK_TRANSACTION_PHASES


# Live run 47: the restock reached the Petalburg Mart clerk, the controller moved on to ``prepare_roxanne``, and the clerk's
# script stayed open (``SCRIPT_NATIVE_WAIT``) for 180 game seconds with nothing driving it, so the avatar never became
# controllable. With no restock owner left, B closes a shop menu or message and is harmless otherwise.
_ORPHANED_MART_SCRIPT_AFTER_FRAMES = 600
_ORPHANED_MART_SCRIPT_PRESS_EVERY_FRAMES = 30


# Run 46: the engage walk crossed a scripted scene's coordinate trigger (Petalburg Woods, the Devon researcher), the scene started, and this loop only
# yielded while the avatar was uncontrollable. Nobody pressed A, so the scene sat on its first message for 838 s. A battle or a scene capability owns
# its own input; this is only for the overworld script nobody owns.
_UNOWNED_SCENE_AFTER_FRAMES = 120
_UNOWNED_SCENE_PRESS_EVERY_FRAMES = 20


def _advance_unowned_scene_script(frames_blocked: int) -> bool:
    """Press A when an overworld script holds the avatar and this loop is the only thing that could advance it. Returns whether A was pressed."""

    if frames_blocked < _UNOWNED_SCENE_AFTER_FRAMES or frames_blocked % _UNOWNED_SCENE_PRESS_EVERY_FRAMES:
        return False
    if getattr(context, "campaign_restock_owner", None) is not None:
        return False
    try:
        from modules.tasks import get_global_script_context

        if get_game_state() is not GameState.OVERWORLD or not get_global_script_context().is_active:
            return False
        press = getattr(context.emulator, "press_button_fresh", None) or context.emulator.press_button
        press("A")
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return False
    return True


def _release_orphaned_mart_script(map_id: Any, frames_blocked: int) -> bool:
    """Press B when a Mart script holds the frame and no restock capability owns it. Returns whether B was pressed."""

    if frames_blocked < _ORPHANED_MART_SCRIPT_AFTER_FRAMES or frames_blocked % _ORPHANED_MART_SCRIPT_PRESS_EVERY_FRAMES:
        return False
    if getattr(context, "campaign_restock_owner", None) is not None or not _is_restock_interior_map(map_id):
        return False
    try:
        interaction = observe_interaction()
        phase = getattr(interaction, "interaction_phase", None)
        script_held = bool(
            getattr(interaction, "script_active", False)
            or phase is InteractionPhase.SCRIPT_NATIVE_WAIT
            # Run 59: a clerk message waited on input for 723 s with script_active momentarily false at the first check.
            or phase is InteractionPhase.FIELD_MESSAGE_INPUT_WAIT
        )
        if not script_held:
            return False
        press = getattr(context.emulator, "press_button_fresh", None) or context.emulator.press_button
        press("B")
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return False
    if (
        frames_blocked % (_ORPHANED_MART_SCRIPT_AFTER_FRAMES * 5) == 0
        and frames_blocked != _ORPHANED_MART_SCRIPT_AFTER_FRAMES
    ):
        # Still held after several presses: say so (run 59 logged nothing for 12 minutes, so it was unknown whether B was ever pressed).
        print_always(
            lambda: (
                "CAMPAIGN_MART_SCRIPT_STILL_HELD: B pressed repeatedly and the Mart script still holds the frame "
                f"frames={frames_blocked} map={map_id!r} phase={getattr(interaction, 'interaction_phase', None)!r} "
                f"native_function={getattr(interaction, 'native_function', None)!r}"
            )
        )
    if frames_blocked == _ORPHANED_MART_SCRIPT_AFTER_FRAMES:
        print_always(
            lambda: (
                "CAMPAIGN_MART_SCRIPT_RELEASE: a Mart script has held the frame "
                f"{frames_blocked} frames with no restock owner; pressing B "
                f"map={map_id!r} phase={getattr(context, 'campaign_restock_phase', None)!r} "
                f"native_function={getattr(interaction, 'native_function', None)!r}"
            )
        )
    return True


@lru_cache(maxsize=1)
def _canonical_campaign_objective_ranks() -> dict[str, int]:
    """Return the declarative order used to arbitrate transient ownership.

    The planner is allowed to report an earlier objective briefly while a
    battle or field script is being torn down.  Ownership may move forward
    across that boundary, but an earlier objective must never take ownership
    away from a later one.  Keep this lookup local to the controller so
    custom objective lists used by embedders/tests retain the historical
    fallback behavior below.
    """
    from .campaign_objectives import initial_campaign

    return {objective.objective_id: index for index, objective in enumerate(initial_campaign())}


def _retention_order_allows(active_id: str, selected_id: str) -> bool:
    """Return whether the active objective may remain during a handoff."""

    # These two resource objectives share one Emerald Mart baseline
    # transaction. A medicine purchase can make the Poké Ball objective
    # visible (and vice versa) before the live multi-item shop generator has
    # finished. Keep ownership with that generator until it returns; replacing
    # it leaves the ROM in its purchase-confirmation task and strands the next
    # item in the plan.
    if {active_id, selected_id} == _RESTOCK_OBJECTIVE_IDS:
        return True
    # A resource shortfall is a genuine interruption, not a transient story
    # regression. Do not retain an already-mounted route objective over the
    # dynamically-created restock task.
    if selected_id in _RESTOCK_OBJECTIVE_IDS:
        return False
    # Encounter objectives are spatial and their executor owns a concrete
    # destination. Once the planner selects a different encounter after a
    # map transition, retaining the old one can leave its nested stage route
    # active while the campaign frontier names the new map. Let the new
    # encounter mount with a fresh ROM-backed route instead.
    if active_id.startswith("obtain_encounter:") and selected_id.startswith("obtain_encounter:"):
        return False
    ranks = _canonical_campaign_objective_ranks()
    active_rank = ranks.get(active_id)
    selected_rank = ranks.get(selected_id)
    if active_rank is None or selected_rank is None:
        # Preserve support for custom objective sequences, which have no
        # canonical campaign order to compare.
        return True
    return active_rank > selected_rank


def _spatial_observation_is_coherent(state: CampaignState) -> bool:
    """Return whether the current save exposes a usable field position.

    Battle start/return and scripted map transitions temporarily remove the
    player projection even though save-backed campaign facts are still being
    read.  Those frames are not evidence that a later active objective has
    regressed; they are an observation boundary at which its generator must
    remain mounted.  A coherent map and coordinate pair, on the other hand,
    is required before allowing this exception to retain ownership across a
    real save regression.
    """
    return state.raw_map.is_known and state.coordinates.is_known


_TRANSIENT_READINESS_REASONS = frozenset(
    {
        ReadinessReason.OVERWORLD_UNAVAILABLE,
        ReadinessReason.RESOURCE_INFORMATION_UNKNOWN,
        ReadinessReason.PARTY_INFORMATION_UNKNOWN,
        ReadinessReason.RECOVERY_CAPABILITY_UNKNOWN,
    }
)

# Recovery reads several ROM-owned structures immediately after a battle or
# map transition.  A partially replaced table can raise KeyError for a frame,
# but blindly retrying forever would recreate the original stuck safety loop.
_RECOVERY_KEYERROR_RETRY_LIMIT = 3
_RECOVERY_FAILURE_ESCALATION_LIMIT = 3

# ``None`` means that the level-cap rule is disabled or that no leader cap is
# currently active.  A distinct sentinel is needed for the live case where
# the rule is enabled but the ROM facts needed to resolve its cap are not
# available yet; preparation must defer in that case rather than guessing.
_PREPARATION_LEVEL_CAP_UNAVAILABLE = object()
_PREPARATION_LEVEL_CAP_UNSET = object()


def _readiness_requires_recheck(readiness: ProgressionReadinessDiagnostic) -> bool:
    """Return whether an UNKNOWN result is expected to change next frame."""

    return getattr(readiness, "readiness_reason", None) in _TRANSIENT_READINESS_REASONS


def _campaign_trainer_lead_rotation_active() -> bool:
    """Return whether a campaign trainer lead owns the party menu."""

    return getattr(context, "campaign_trainer_lead_rotation", None) is not None


def _actionable_scripted_interaction_is_active() -> bool:
    """Return whether a ROM-owned field interaction currently owns the frame.

    The controller may observe the first native wait of a trainer scene before
    the field-message printer has reached its A/B boundary.  That wait is not
    itself actionable, but it still owns the emulator frame.  Treating only
    actionable dialogue as an ownership boundary lets readiness invalidate the
    tactical loop one frame too early, so the later dialogue input never gets
    delegated to the agent controller.
    """

    # The campaign controller can remain resident while another mode or a
    # test harness owns the shared emulator.  In Manual mode a stale emulator
    # script must not be allowed to make a campaign tactical loop look like a
    # script-owned capability boundary.
    if getattr(context, "bot_mode", "Manual") == "Manual":
        return False
    try:
        # This probe is used while readiness is already handling an incomplete
        # overworld observation.  Calling observe_agent() here performs a
        # second full overworld read and can block on a transient map-boundary
        # coordinate (for example Route 103's (9, -1)).  The decision only
        # needs the interaction classifier, so keep it on the cheap ROM task
        # read and leave map perception to the tactical owner on the next
        # frame.
        interaction = observe_interaction()
        if classify_interaction(interaction) in {
            InteractionType.DIALOGUE,
            InteractionType.CHOICE,
            InteractionType.MENU,
            InteractionType.SPECIAL_INTERACTION,
        }:
            return True
        # Preserve the mounted campaign loop through the non-actionable part
        # of a ROM script handoff as well.  Battle ownership is handled by the
        # dedicated battle transition guard and must never be claimed here.
        return (
            bool(getattr(interaction, "script_active", False))
            and getattr(interaction, "game_state", None)
            not in {GameState.BATTLE, GameState.BATTLE_STARTING, GameState.BATTLE_ENDING}
            and getattr(interaction, "interaction_phase", InteractionPhase.NONE) is not InteractionPhase.NONE
        )
    except (AttributeError, RuntimeError, TypeError, ValueError, IndexError, KeyError):
        return False


def _navigation_transition_probe(loop: Any) -> bool:
    """Safely query transition ownership from a mounted loop or test double."""

    try:
        probe = getattr(loop, "navigation_transition_active", None)
        if callable(probe):
            return bool(probe())
        if probe is not None:
            return bool(probe)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass
    return False


def _campaign_target_for_execution(objective, tactical_goal: Goal | None) -> SemanticTarget | None:
    """Resolve the GUI target for a newly mounted campaign execution.

    Tactical executors are allowed to publish more specific status as they
    observe the ROM.  This initial projection is nevertheless important at a
    handoff: encounter executors do not otherwise publish a status, and a
    completed recovery status must not remain attached to their next route.
    """

    if isinstance(tactical_goal, NavigationGoal) and isinstance(tactical_goal.target, SemanticTarget):
        return tactical_goal.target
    if isinstance(tactical_goal, NavigationGoal) and isinstance(tactical_goal.target, EngageTrainer):
        destination = getattr(objective, "destination", None)
        if isinstance(destination, tuple) and len(destination) == 2:
            return SemanticTarget.interaction(destination[0], tactical_goal.target.trainer_id)
    if isinstance(tactical_goal, ReachLocation):
        return SemanticTarget.at(tactical_goal.location)
    if isinstance(tactical_goal, ReachWarp):
        target_map = tactical_goal.destination_map
        if target_map is None and tactical_goal.destination is not None:
            target_map = tactical_goal.destination[0]
        return SemanticTarget.map(target_map) if target_map is not None else None
    if isinstance(tactical_goal, ActivateTrigger):
        target_map = None
        destination = getattr(objective, "destination", None)
        if isinstance(destination, tuple) and len(destination) == 2:
            target_map = destination[0]
        return SemanticTarget.interaction(target_map, tactical_goal.trigger_id)
    if isinstance(tactical_goal, EngageTrainer):
        destination = getattr(objective, "destination", None)
        if isinstance(destination, tuple) and len(destination) == 2:
            return SemanticTarget.interaction(destination[0], tactical_goal.trainer_id)
    destination = getattr(objective, "destination", None)
    if isinstance(destination, tuple) and len(destination) == 2:
        return SemanticTarget.map(destination)
    return None


_ENCOUNTER_STAGE_ESCAPE_AFTER_FAILURES = 3
# A controller step slower than this, or a gap between steps longer than this, is reported with its context.
_SLOW_STEP_REPORT_SECONDS = 2.0
_STEP_GAP_REPORT_SECONDS = 20.0


def _encounter_stage_escape_goal(encounter_stage, failures: int) -> Goal | None:
    """Return an ordinary travel goal when a stage probe fails with no trainer involved.

    A stage that is blocked because every exit probe was unreachable under both trainer modes, with
    no known or unresolved trainer hazard, is a probe failure and not a trainer decision: the world
    never changes while the bot stands still, so the blocked-retry waits forever (run 23 idled in
    the Petalburg Pokémon Center). After a few identical failures, travel toward the stage's next map
    by the ordinary route under the same AVOID safety boundary; the stage is re-evaluated from there.
    A stage that involves any trainer evidence, or has no known next map, is never escaped this way.
    """

    if failures < _ENCOUNTER_STAGE_ESCAPE_AFTER_FAILURES or encounter_stage is None:
        return None
    reason = str(getattr(encounter_stage, "reason", "") or "")
    next_map = getattr(encounter_stage, "next_map", None)
    if (
        not reason.startswith("stage_unavailable:avoid_and_ignore_unreachable")
        or next_map is None
        or tuple(getattr(encounter_stage, "known_hazard_ids", ()) or ())
        or tuple(getattr(encounter_stage, "unresolved_hazard_ids", ()) or ())
        or tuple(getattr(encounter_stage, "mandatory_hazard_ids", ()) or ())
    ):
        return None
    return NavigationGoal(
        SemanticTarget.map(next_map),
        constraints=GoalConstraints(trainer_mode=TrainerMode.AVOID),
        encounter_mode=EncounterMode.AVOID,
    )


def _is_trainer_goal(goal: Goal | None) -> bool:
    """Return whether a tactical goal deliberately owns a trainer checkpoint."""

    return isinstance(goal, EngageTrainer) or (
        isinstance(goal, NavigationGoal) and isinstance(getattr(goal, "target", None), EngageTrainer)
    )


def _objective_requires_trainer_battle(objective) -> bool:
    """Return whether an objective owns a mandatory trainer encounter.

    Some story encounters are represented by a generic ``ActivateTrigger``
    until route-aware readiness promotes them to ``EngageTrainer``. The
    recovery gate must still protect those objectives during that earlier
    representation.
    """

    return bool(
        getattr(getattr(objective, "resource_policy", None), "mandatory_battle", False)
        or getattr(objective, "objective_id", None) == "complete_intro_rival"
    )


def _story_progression_owns_restock_boundary(
    objective,
    *,
    refresh_reason: str | None,
) -> bool:
    """Return whether an active required scene must retain controller ownership."""

    objective_id = getattr(objective, "objective_id", None)
    if (
        objective is None
        or getattr(objective, "task_kind", None) != "required"
        or objective_id in _RESTOCK_OBJECTIVE_IDS
        or (isinstance(objective_id, str) and objective_id.startswith("obtain_encounter:"))
    ):
        return False
    # Battle completion is an explicit boundary from the battle listener. The
    # story capability remains the owner until its ROM completion fact is
    # visible, even if the field script is quiet for that one frame.
    if refresh_reason == "battle_ended":
        return True
    battle_active, _ = _campaign_battle_transition_active()
    return battle_active or _actionable_scripted_interaction_is_active()


def _trainer_preparation_ceiling_reached(readiness) -> tuple[bool, int | None, int | None]:
    """Return whether every living member has reached the trainer-level ceiling."""

    checkpoint = getattr(readiness, "trainer_checkpoint", None)
    trainer_levels = tuple(
        int(getattr(member, "level"))
        for member in getattr(checkpoint, "party", ())
        if getattr(member, "level", None) is not None
    )
    if not trainer_levels:
        return False, None, None
    try:
        from modules.pokemon_party import get_party

        party_levels = tuple(
            int(getattr(pokemon, "level"))
            for pokemon in get_party()
            if not getattr(pokemon, "is_egg", False)
            and getattr(pokemon, "current_hp", 0) > 0
            and getattr(pokemon, "level", None) is not None
        )
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
        return False, None, max(trainer_levels) + _TRAINER_PREPARATION_OVERLEVEL_MARGIN
    if not party_levels:
        return False, None, max(trainer_levels) + _TRAINER_PREPARATION_OVERLEVEL_MARGIN
    ceiling = max(trainer_levels) + _TRAINER_PREPARATION_OVERLEVEL_MARGIN
    # Preparation is finished only when no living member is still below the
    # ceiling. One overleveled member must not end training for the rest: the
    # weak members are exactly the ones preparation exists to lift. (A safe
    # line against the trainer ends preparation earlier, through the readiness
    # check, regardless of levels.) ``current_level`` is the lowest level, the
    # member that still decides whether the ceiling is reached.
    current_level = min(party_levels)
    return current_level >= ceiling, current_level, ceiling


def _readiness_requires_hard_recovery(readiness, policy: CampaignReadinessPolicy) -> bool:
    """Return whether unfinished recovery work is a safety boundary."""

    reason = getattr(getattr(readiness, "readiness_reason", None), "value", None)
    if reason in {
        ReadinessReason.CRITICAL_PARTY_HP.value,
        ReadinessReason.NO_USABLE_POKEMON.value,
        ReadinessReason.FAINTED_PARTY_MEMBER.value,
        ReadinessReason.POISONED_PARTY.value,
        ReadinessReason.STATUS_CONDITION.value,
        ReadinessReason.RETREAT_RESERVE.value,
    }:
        return True
    if getattr(readiness, "usable_count", None) == 0 or getattr(readiness, "fainted_count", None):
        return True
    for member in getattr(readiness, "party", ()) or ():
        if getattr(member, "fainted", False):
            return True
        status = str(getattr(getattr(member, "status", None), "value", getattr(member, "status", "none")))
        if status.casefold().replace(" ", "_") in {"poison", "poisoned", "bad_poison", "badly_poisoned"}:
            return True
    lowest_hp_ratio = getattr(readiness, "lowest_hp_ratio", None)
    if isinstance(lowest_hp_ratio, (int, float)) and not isinstance(lowest_hp_ratio, bool):
        if lowest_hp_ratio < policy.critical_hp_ratio_for(
            getattr(readiness, "objective_id", None), getattr(readiness, "current_map", None)
        ):
            return True
        if getattr(readiness, "needs_status_recovery", False) and lowest_hp_ratio < policy.status_hp_ratio_for(
            getattr(readiness, "objective_id", None)
        ):
            return True
    return False


def _normalized_campaign_location(location):
    """Normalize map enums and coordinates for recovery-origin checks."""

    if not isinstance(location, tuple) or len(location) != 2:
        return location
    map_id = getattr(location[0], "value", location[0])
    coordinates = location[1]
    if isinstance(coordinates, list):
        coordinates = tuple(coordinates)
    return map_id, coordinates


def _campaign_locations_match(left, right) -> bool:
    """Return whether two map/coordinate pairs identify the same tile."""

    return _normalized_campaign_location(left) == _normalized_campaign_location(right)


def _post_pokedex_campaign_boundary(state: CampaignState) -> bool:
    """Return whether the current save is past the overworld safety boundary.

    Opening capabilities such as title-screen setup and starter selection are
    intentionally targetless and cannot supply meaningful overworld readiness
    input.  Once the Pokédex has been received, however, targetless Emerald
    capabilities include ordinary route traversal (for example
    ``complete_petalburg_wally``).  Those capabilities
    still need the event-driven post-battle/map readiness check.
    """

    facts = getattr(state, "campaign_facts", None)
    pokedex = getattr(facts, "pokedex_received", None)
    return getattr(pokedex, "status", None) is FactStatus.KNOWN and getattr(pokedex, "value", None) is True


class _ControllerExceptionReporter:
    """Report swallowed controller exceptions in the normal log, rate limited.

    The controller deliberately turns capability exceptions into a retry.  The
    decisive error used to be written only with ``--debug-trace``, so an
    ordinary run showed "failed; retrying" with no cause.  Identical errors are
    reported on their 1st, 2nd, 3rd, 10th, 100th, and every 500th occurrence.
    """

    _REPORT_AT = frozenset({1, 2, 3, 10, 100})

    def __init__(self) -> None:
        self._counts: dict[tuple, int] = {}

    def should_report(self, kind: str, error: BaseException) -> tuple[bool, int]:
        key = (kind, type(error).__name__, str(error)[:200])
        count = self._counts.get(key, 0) + 1
        self._counts[key] = count
        return (count in self._REPORT_AT or count % 500 == 0), count


class _ControllerIdleWatchdog:
    """Detect a controller that sits in one state without a mounted capability."""

    def __init__(self, *, first_report_after: int = 600, repeat_every: int = 3600) -> None:
        self._first = first_report_after
        self._repeat = repeat_every
        self._signature: object = None
        self._count = 0

    def observe(self, signature: object, *, idle: bool) -> int | None:
        """Return the idle frame count when it should be reported, else None."""

        if not idle:
            self._signature = None
            self._count = 0
            return None
        if signature != self._signature:
            self._signature = signature
            self._count = 0
        self._count += 1
        if self._count == self._first or (
            self._count > self._first and (self._count - self._first) % self._repeat == 0
        ):
            return self._count
        return None


# A mounted capability that issues no input leaves the idle watchdog silent (it
# only counts steps with nothing mounted).  This one watches real elapsed time
# while a capability is mounted but the phase, objective, goal, status, and the
# player's map position are all unchanged.  It is wall-clock time, not frames: an
# unthrottled emulator runs thousands of frames per second, and a long intro,
# menu, or cutscene legitimately leaves the position unchanged for a while.
def _suspended_generator_chain(loop, limit: int = 12) -> str:
    """Where a mounted generator is suspended, innermost last (``function:line`` joined by ``->``).

    A capability that "waits" is a stack of ``yield from`` generators; the innermost frame says what it is
    waiting on. Run 32 stalled for seven minutes with ``goal=None`` and nothing in the log to say where.
    """

    parts = []
    node = loop
    while node is not None and len(parts) < limit:
        frame = getattr(node, "gi_frame", None) or getattr(node, "cr_frame", None)
        if frame is None:
            parts.append(f"{type(node).__name__}(finished)")
            break
        code = frame.f_code
        parts.append(f"{getattr(code, 'co_qualname', code.co_name)}:{frame.f_lineno}")
        node = getattr(node, "gi_yieldfrom", None) or getattr(node, "cr_await", None)
    return " -> ".join(parts) if parts else "none"


def _live_game_state() -> str:
    try:
        from modules.memory import get_game_state

        return get_game_state().name
    except Exception as error:  # diagnostics must never break the controller
        return f"unavailable:{type(error).__name__}"


def _stall_context(controller) -> str:
    """Facts that explain a stall: live game state, last readiness overworld status, generator position."""

    diagnostic = getattr(context, "campaign_readiness_diagnostic", None)
    overworld = (
        f"{getattr(getattr(diagnostic, 'overworld_availability', None), 'value', None)!r}/"
        f"{getattr(diagnostic, 'overworld_reason', None)!r}"
        if diagnostic is not None
        else "none"
    )
    try:
        interaction = observe_interaction()
        interaction_facts = (
            f"interaction_phase={getattr(getattr(interaction, 'interaction_phase', None), 'name', None)!r} "
            f"script_active={getattr(interaction, 'script_active', None)!r} "
            f"native_function={getattr(interaction, 'native_function', None)!r}"
        )
    except Exception as error:  # diagnostics must never break the controller
        interaction_facts = f"interaction=unavailable:{type(error).__name__}"
    try:
        from modules.player import player_avatar_uncontrollable_reason

        avatar_blocker = player_avatar_uncontrollable_reason()
    except Exception as error:  # diagnostics must never break the controller
        avatar_blocker = f"unavailable:{type(error).__name__}"
    return (
        f"avatar_blocker={avatar_blocker!r} "
        f"restock_phase={getattr(context, 'campaign_restock_phase', None)!r} "
        f"restock_owner={getattr(context, 'campaign_restock_owner', None)!r} "
        f"restock_deferral={getattr(context, 'campaign_restock_deferral', None)!r} {interaction_facts} "
        f"game_state={_live_game_state()!r} last_overworld={overworld} "
        f"readiness={getattr(getattr(diagnostic, 'readiness_decision', None), 'value', None)!r} "
        f"suspended_at=[{_suspended_generator_chain(controller._tactical_loop)}]"
    )


# The stall, recovery-stall and no-progress thresholds below are GAME seconds (frames / 60, modules/game_clock.py): the
# same amount of game at 1x, unthrottled or under load. Slow-step and step-gap records stay on the wall clock.
_STALL_FIRST_REPORT_AFTER_SECONDS = 180.0
# Real seconds a game-time watchdog also needs before it reports (see ``_ProgressWatchdog``). At 1x the game-time threshold is already longer.
_WATCHDOG_MIN_WALL_SECONDS = 60.0
_STALL_REPEAT_EVERY_SECONDS = 120.0
_RECOVERY_STALL_HANDOFF_SECONDS = 180.0
# The same tactical error this many times in a row backs the retry off, up to this many seconds.
_TACTICAL_FAILURE_BACKOFF_AFTER = 3
# An OPTIONAL objective (a new route's first encounter) that fails the same way this many times in a row is given up until the campaign
# makes progress, so the frontier returns to the required path (live run 50 retried Route 115 until the no-progress watchdog ended the run).
_OPTIONAL_OBJECTIVE_ABANDON_AFTER = 4
# The same ``No legal route`` this many times in a row is a planning dead end (see ``_note_planning_dead_end``), and how long one may stand before the run stops.
_PLANNING_DEAD_END_AFTER = 4
_PLANNING_DEAD_END_SECONDS = 120.0
_TACTICAL_FAILURE_BACKOFF_MAX_SECONDS = 30.0
# No physical progress (avatar, party EXP, objective, game state) for this long is reported whatever the controller says.
_NO_PROGRESS_REPORT_SECONDS = 240.0
# While the readiness-selected lead is unavailable (a fresh assessment is pending, or the last one is stale), the trainer
# exposure loop asks for a fresh readiness at once and then at most this often, in frames.
_LEAD_UNAVAILABLE_RECHECK_FRAMES = 120
# A trainer assessment still on the background worker this long past its wall budget is hung, not working.
_PENDING_ASSESSMENT_GRACE_SECONDS = 30.0
# A stall whose longest controller step is at least this share of the stalled time is one blocked step.
_BLOCKED_STEP_SHARE = 0.8
_RECOVERY_STALL_MAX_HANDOFFS = 3
_PLAYER_SAMPLE_EVERY = 60


class _ProgressWatchdog:
    """Report when a signature has not changed for a long stretch of real time."""

    def __init__(
        self,
        *,
        first_report_after: float,
        repeat_every: float,
        clock=monotonic,
        min_wall_seconds: float = 0.0,
        wall_clock=monotonic,
    ) -> None:
        self._first = first_report_after
        self._repeat = repeat_every
        self._clock = clock
        # A report also needs this much REAL time without a change. The thresholds are game seconds so they mean the same at 1x and unthrottled,
        # but a controller waiting on a worker (a 15 s trainer assessment, a route calculation) burns game time at hundreds of frames per second:
        # live runs 51 and 54 were stopped after 21 and 45 seconds of wall time by a 180/240-game-second watchdog while a worker computed.
        self._min_wall = min_wall_seconds
        self._wall_clock = wall_clock
        self._signature: object = None
        self._since: float | None = None
        self._since_wall: float | None = None
        self._next_report = 0.0

    def observe(self, signature: object, *, active: bool) -> float | None:
        """Return the seconds without change when it should be reported, else None."""

        if not active:
            self._signature = None
            self._since = None
            return None
        now = self._clock()
        if self._since is None or signature != self._signature:
            self._signature = signature
            self._since = now
            self._since_wall = self._wall_clock()
            self._next_report = now + self._first
            return None
        if now < self._next_report:
            return None
        if self._since_wall is not None and self._wall_clock() - self._since_wall < self._min_wall:
            return None  # the game-time threshold passed but too little real time has: keep watching, do not report yet
        self._next_report = now + self._repeat
        return now - self._since


# A confined stretch: at most this many distinct tiles visited for the whole window, with no experience gained and the same objective.
_CONFINED_WINDOW_SECONDS = 300.0
_CONFINED_MAX_TILES = 12


class _ConfinementWatchdog:
    """Report when the avatar keeps moving but never leaves a few tiles (a livelock the stillness watchdog cannot see).

    ``_ProgressWatchdog`` keys on the exact sample, so a bot that bounces between (11, 29), the door at (11, 30) and the Woods arrival tile
    changes its sample every few seconds and never trips it. Live run supervised_1201_092427 walked that loop on Route 104 for 25 minutes.
    The window is game seconds (like the other thresholds) plus a minimum of real time, so a worker wait at an unthrottled frame rate is
    not mistaken for it. Experience or the objective changing restarts the window.
    """

    def __init__(
        self, *, window: float, max_tiles: int, clock=monotonic, min_wall_seconds: float = 0.0, wall_clock=monotonic
    ) -> None:
        self._window = window
        self._max_tiles = max_tiles
        self._clock = clock
        self._min_wall = min_wall_seconds
        self._wall_clock = wall_clock
        self._tiles: set = set()
        self._context: object = None
        self._since: float | None = None
        self._since_wall: float | None = None
        self._next_report = 0.0

    def observe(self, location: object, context_signature: object) -> float | None:
        """Return the seconds spent inside the few tiles when it should be reported, else None."""

        now = self._clock()
        if location is None:
            return None
        if self._since is None or context_signature != self._context:
            self._restart(now, location, context_signature)
            return None
        self._tiles.add(location)
        if len(self._tiles) > self._max_tiles:
            self._restart(now, location, context_signature)  # it got out of the small area: measure from here
            return None
        if now < self._next_report:
            return None
        if self._since_wall is not None and self._wall_clock() - self._since_wall < self._min_wall:
            return None
        self._next_report = now + self._window
        return now - self._since

    def _restart(self, now: float, location: object, context_signature: object) -> None:
        self._tiles = {location}
        self._context = context_signature
        self._since = now
        self._since_wall = self._wall_clock()
        self._next_report = now + self._window


# A loop that walks the same short path over and over (supervised run 101833: Petalburg City's row 12 to the Gym Boy's trigger and back to the gym door,
# 1.3 million frames) covers more than ``_CONFINED_MAX_TILES`` distinct tiles, so the confinement watchdog restarts at every lap. What marks it is the
# ratio: far more samples than distinct tiles over a long window, with the same experience and objective.
_REVISIT_MAX_TILES = 80
_REVISIT_MIN_RATIO = 6.0
# Re-walking needs walking: at least this share of the samples must differ from the one before. Standing in a Center or waiting on an assessment
# repeats one tile and is the progress watchdog's business, not a loop (run 113248 was ended by a revisit report over a window that was mostly a Center stay).
_REVISIT_MIN_MOVE_SHARE = 0.5
# A heal-and-train cycle (Route 116, a Center, back) re-walks the same tiles and gains experience only when the one member that can still train wins a
# fight, which can be minutes apart: run 101632 was stopped by a 301-second window while Seedot was levelling. A true loop repeats for hours
# (run 101833: 1.3 million frames), so the revisit window is three times the confinement window.
_REVISIT_WINDOW_SECONDS = 900.0


class _RevisitWatchdog:
    """Report when the avatar keeps re-walking a bounded set of tiles: many samples, few distinct tiles, no experience, one objective.

    Straight travel has about one sample per tile and never reaches the ratio; a loop reaches it after a handful of laps whatever its length, up to
    ``max_tiles``. The window and the minimum wall time are those of ``_ConfinementWatchdog``.
    """

    def __init__(
        self,
        *,
        window: float,
        max_tiles: int = _REVISIT_MAX_TILES,
        min_ratio: float = _REVISIT_MIN_RATIO,
        clock=monotonic,
        min_wall_seconds: float = 0.0,
        wall_clock=monotonic,
    ) -> None:
        self._window = window
        self._max_tiles = max_tiles
        self._min_ratio = min_ratio
        self._clock = clock
        self._min_wall = min_wall_seconds
        self._wall_clock = wall_clock
        self._tiles: set = set()
        self._samples = 0
        self._moves = 0
        self._last: object = None
        self._maps: dict = {}
        self._context: object = None
        self._since: float | None = None
        self._since_wall: float | None = None
        self._next_report = 0.0

    def describe(self) -> str:
        """What the window held: the maps, how many samples moved and how many stood still (so a report says what the avatar was doing)."""

        maps = ", ".join(f"{name}={count}" for name, count in sorted(self._maps.items(), key=lambda item: -item[1])[:6])
        return f"moved={self._moves}/{self._samples} still={self._samples - self._moves} maps=[{maps}]"

    def observe(self, location: object, context_signature: object) -> float | None:
        now = self._clock()
        if location is None:
            return None
        if self._since is None or context_signature != self._context:
            self._restart(now, location, context_signature)
            return None
        self._tiles.add(location)
        self._samples += 1
        if location != self._last:
            self._moves += 1
        self._last = location
        map_name = location[0] if isinstance(location, tuple) and location else None
        self._maps[map_name] = self._maps.get(map_name, 0) + 1
        if len(self._tiles) > self._max_tiles:
            self._restart(now, location, context_signature)
            return None
        if now < self._next_report or self._samples < self._min_ratio * len(self._tiles):
            return None
        if self._moves < _REVISIT_MIN_MOVE_SHARE * self._samples:
            return None
        if self._since_wall is not None and self._wall_clock() - self._since_wall < self._min_wall:
            return None
        self._next_report = now + self._window
        return now - self._since

    def _restart(self, now: float, location: object, context_signature: object) -> None:
        self._tiles = {location}
        self._samples = 1
        self._moves = 0
        self._last = location
        self._maps = {location[0] if isinstance(location, tuple) and location else None: 1}
        self._context = context_signature
        self._since = now
        self._since_wall = self._wall_clock()
        self._next_report = now + self._window


# Training that gains nothing, however much walking and fighting it does: run 123032 fled 233 wild battles in a row (270,000 frames) and no
# watchdog fired, because the loop watchdogs need the avatar to move and this one stood in battle. Experience is the one thing a preparation
# exists to produce, so the window watches it alone (the objective restarts it).
_NO_EXPERIENCE_WINDOW_SECONDS = 1800.0


class _NoExperienceWatchdog:
    """Report when a preparation has gained no party experience for a long window, wherever the avatar is."""

    def __init__(self, *, window: float, clock=monotonic, min_wall_seconds: float = 0.0, wall_clock=monotonic) -> None:
        self._window = window
        self._clock = clock
        self._min_wall = min_wall_seconds
        self._wall_clock = wall_clock
        self._context: object = None
        self._since: float | None = None
        self._since_wall: float | None = None
        self._next_report = 0.0

    def observe(self, experience: object, objective: object, *, preparing: bool) -> float | None:
        now = self._clock()
        if not preparing or experience is None:
            self._since = None
            return None
        context_signature = (experience, objective)
        if self._since is None or context_signature != self._context:
            self._context = context_signature
            self._since = now
            self._since_wall = self._wall_clock()
            self._next_report = now + self._window
            return None
        if now < self._next_report:
            return None
        if self._since_wall is not None and self._wall_clock() - self._since_wall < self._min_wall:
            return None
        self._next_report = now + self._window
        return now - self._since


def _sample_party_exp():
    """Total experience of the party, or ``None`` when unreadable: training progress for the stall watchdog."""

    try:
        from modules.pokemon_party import get_party

        return sum(int(getattr(pokemon, "total_exp", 0) or 0) for pokemon in get_party())
    except Exception:  # unreadable party is "unknown", never a controller failure
        return None


# A mounted preparation that has neither moved nor gained any experience for this long is stuck, not training.
_PREPARATION_STALL_HANDOFF_SECONDS = 180.0


def _sample_player_location():
    """Return ``(map, coordinates)`` or ``None`` when the avatar is not readable."""

    try:
        from modules.player import get_player_location

        location = get_player_location()
        return (str(location[0]), tuple(location[1]))
    except Exception:  # an unreadable avatar is "unknown", never a controller failure
        return None


def _sample_player_map():
    """The current ``(group, number)`` map id, or ``None`` when unreadable."""

    try:
        from modules.player import get_player_avatar

        # The avatar carries the map; ``get_player()`` (the trainer card) has no such attribute, so the earlier spelling always raised
        # here and the orphaned-Mart release never saw a Mart (runs 59 and 70).
        return tuple(get_player_avatar().map_group_and_number)
    except Exception:  # an unreadable avatar is "unknown", never a controller failure
        return None


_CONTROLLER_EXCEPTIONS = _ControllerExceptionReporter()


def _report_controller_exception(kind: str, error: BaseException, **fields) -> None:
    """Write a compact, rate-limited exception record to the normal log."""

    should, count = _CONTROLLER_EXCEPTIONS.should_report(kind, error)
    if not should:
        return
    frames = traceback.extract_tb(error.__traceback__)[-3:] if error.__traceback__ else []
    where = " <- ".join(f"{frame.name}:{frame.lineno}" for frame in reversed(frames)) or "unknown"
    extra = " ".join(f"{name}={value!r}" for name, value in fields.items())
    print_always(
        lambda: (
            f"CAMPAIGN_CONTROLLER_EXCEPTION: kind={kind!r} occurrence={count} "
            f"error_type={type(error).__name__!r} error={str(error)[:300]!r} where={where!r} {extra}"
        ),
    )


class _ExposureDeferralLog:
    """Counts the frames the trainer-exposure loop has deferred (no staging tile found) so a long deferral is in the normal log.

    The ``state='deferred'`` diagnostic is trace-only, so a loop that stood still for 180 s (live run 33) was visible only as the
    supervisor's controller stall. One record after ``NOTE_FRAMES`` and a second, louder one after ``STUCK_FRAMES`` say that it is
    waiting, where, and for whom; nothing here changes what the loop does.
    """

    NOTE_FRAMES = 120
    STUCK_FRAMES = 1800

    def __init__(self) -> None:
        self.frames = 0

    def deferred(self) -> str | None:
        self.frames += 1
        if self.frames == self.NOTE_FRAMES:
            return "deferred"
        if self.frames == self.STUCK_FRAMES:
            return "stuck"
        return None

    def reset(self) -> None:
        self.frames = 0


class _HandoffLog:
    """Reports each change of who owns the controller: objective, phase, mounted loop, promoted trainer, readiness decision.

    Live run 34 spent 23 minutes alternating between a training loop and a trainer approach, and the normal log named neither: the
    hand-offs were trace-only. One line per change, at most one per ``MIN_FRAMES``; flips inside that window are counted on the next
    line (``suppressed``) so a flapping decision is visible without flooding the log.
    """

    MIN_FRAMES = 30

    def __init__(self) -> None:
        self.signature = None
        self.suppressed = 0
        self._last_report_frame = None

    def changed(self, signature, frame) -> tuple[bool, int, object]:
        """``(report?, flips suppressed since the last report, previous signature)``."""

        if signature == self.signature:
            return False, 0, self.signature
        previous = self.signature
        self.signature = signature
        if (
            self._last_report_frame is not None
            and isinstance(frame, int)
            and frame - self._last_report_frame < self.MIN_FRAMES
        ):
            self.suppressed += 1
            return False, 0, previous
        suppressed, self.suppressed = self.suppressed, 0
        self._last_report_frame = frame if isinstance(frame, int) else self._last_report_frame
        return True, suppressed, previous


def _goal_description(goal) -> str:
    target = getattr(goal, "target", goal)
    if target is None:
        return "none"
    trainer = getattr(target, "trainer_id", None)
    name = type(target).__name__
    return f"{name}({trainer})" if trainer else name


_CLEARANCE_REASONS = ("campaign trainer clearance recorded", "engaged trainer is defeated")


def _decline_engagement_the_loop_found_cleared(*objective_ids, window_frames: int = 5):
    """Decline the trainer whose engagement a control loop has just finished because they were already cleared; the trainer's id, or ``None``.

    Round 15 (FireRed, Route 3): an optional ``obtain_encounter`` engagement of trainer 9, whom the ROM and the campaign's own record both showed
    defeated, was mounted, ended on its first evaluation ("campaign trainer clearance recorded"), failed the controller, and was selected again by
    the next mode, 2,257 times in 18,000 frames. Declining the trainer for the current party is the same way out an unstageable trainer takes: the
    selection skips them, and the fight, if it is needed, is never one the campaign has to walk to again. Mandatory objectives are left alone.
    """

    objective_id = next(
        (
            str(item)
            for item in objective_ids
            if str(item or "").startswith(("prepare_", "obtain_encounter:", "collect_item:"))
        ),
        None,
    )
    if objective_id is None:
        return None
    recorded = getattr(context, "last_agent_loop_completion", None)
    frame = getattr(context, "frame", None)
    if not recorded or len(recorded) < 4 or not isinstance(frame, int) or not isinstance(recorded[0], int):
        return None
    if frame - recorded[0] > window_frames or recorded[3] is None or str(recorded[2]) not in _CLEARANCE_REASONS:
        return None
    decline_trainer_engagement(recorded[3], _preparation_party_signature())
    print_always(
        lambda: (
            f"CAMPAIGN_CLEARED_ENGAGEMENT_DECLINED: trainer={recorded[3]!r} objective={objective_id!r} reason={recorded[2]!r} "
            "action='decline this trainer for the current party and re-select'"
        )
    )
    return recorded[3]


class CampaignController:
    """Select and mount one tactical goal, reevaluating at event boundaries."""

    @property
    def _tactical_loop(self):
        return self.__dict__.get("_tactical_loop_value")

    @_tactical_loop.setter
    def _tactical_loop(self, value) -> None:
        # Run 163259 ended in "recovery has no executable capability" and nothing recorded which of the ~25 places had dropped the loop.
        # Remember the caller that cleared a mounted loop, with the phase it was in, so that message can name it.
        if value is None and self.__dict__.get("_tactical_loop_value") is not None:
            frame = traceback.extract_stack(limit=2)[0]
            self.__dict__["_loop_cleared_by"] = (
                f"{frame.name}:{frame.lineno} frame={getattr(context, 'frame', None)!r} phase={getattr(self, '_execution_phase', None)!r} "
                f"recovery_status={getattr(self, '_recovery_status', None)!r}"
            )
        self.__dict__["_tactical_loop_value"] = value

    def __init__(
        self,
        state_provider: Callable[[], CampaignState],
        *,
        tactical_loop_factory: TacticalLoopFactory | None = None,
        # Campaign Progression must use the dependency frontier: optional
        # encounter objectives can be strategic prerequisites for required
        # story progression. The legacy ordered selector cannot discover them.
        selector: Callable[[CampaignState], ObjectiveSelection] = select_available_campaign_task,
        adapter: Callable[[ObjectiveSelection], CampaignExecutionResult] = adapt_campaign_execution,
        campaign_boundary_handler: CampaignBoundaryHandler | None = None,
        readiness_provider: ReadinessProvider | None = None,
        recovery_factory: RecoveryFactory | None = None,
        readiness_policy: CampaignReadinessPolicy | None = None,
    ) -> None:
        """Create a controller around state, selection, and execution adapters."""

        self._state_provider = state_provider
        self._selector = selector
        # Set by ``refresh`` when its planning pass waits for a route table (``PlanningRoutePending``): ``step`` then idles.
        self.planning_held = False
        self._adapter = adapter
        self._campaign_boundary_handler = campaign_boundary_handler
        self._tactical_loop_factory = tactical_loop_factory or self._default_tactical_loop
        self.current_objective_id: str | None = None
        self.current_tactical_goal: Goal | None = None
        self.last_selection: ObjectiveSelection | None = None
        self.last_execution: CampaignExecutionResult | None = None
        self.status = CampaignControllerStatus.UNKNOWN
        self.transition_reason = "not started"
        self._tactical_loop: Iterator[object] | None = None
        self._tactical_loop_objective_id: str | None = None
        self._readiness_provider = readiness_provider
        self._recovery_factory = recovery_factory
        self._readiness_policy = readiness_policy or CampaignReadinessPolicy()
        self._execution_phase = "CAMPAIGN"
        self._recovery_status: str | None = None
        # Once readiness accepts recovery for an objective, keep that
        # decision authoritative across the mount boundary. A planner refresh
        # must not replace it with the parent trainer/encounter route while
        # the recovery worker or generator is still being installed.
        self._accepted_recovery_objective_id: str | None = None
        self._recovery_keyerror_retries = 0
        self._recovery_failure_signature = None
        self._recovery_failure_repeats = 0
        self._trainer_preparation_checkpoint_key = None
        self._trainer_preparation_last_target = None
        # Roster preparation (a PC swap) that keeps failing must not repeat every
        # frame: after a few consecutive failures it is set aside for a cool-down
        # and the ordinary preparation (training) path runs instead.
        self._roster_prep_active = False
        # Trainer preparation that stops making progress must hand off to the battle plan rather
        # than escalate its level target until it hits the level cap and blocks the run.
        self._trainer_preparation_party_signature = None
        self._trainer_preparation_stalled_rounds = 0
        self._trainer_preparation_force_handoff = False
        # (objective, party signature) of a hand-off to the battle plan. The force flag above lasts one refresh; readiness is
        # re-evaluated every tick and reads PREPARE again, so without this the objective was mounted for one tick and preparation
        # remounted at once (run 29: 3,600 hand-offs in 236 s). It holds for the same objective and party and lapses when the
        # party's species, levels or max HP change.
        self._trainer_preparation_handoff_key: tuple | None = None
        # The staging tile chosen for a trainer survives the exposure loop that chose it: a warp or a wild flee makes readiness briefly
        # unknown, the controller drops the loop, and the next one starts in another map with nothing to walk toward (live run 38: Gina).
        self._trainer_staging_memory: TrainerKeyedDict = TrainerKeyedDict()
        # The same setup failure repeating (run 21: a training loop whose start check failed 100 times
        # in Petalburg Woods) says the mounted preparation cannot run here, so hand off like a stall.
        self._trainer_preparation_failure_signature: tuple | None = None
        self._trainer_preparation_failure_count = 0
        # Sticky: once setup keeps failing for an objective, preparation stays handed off for that
        # objective. The one-cycle stall flag is cleared as soon as readiness reads CONTINUE, which let
        # run 22 re-mount the failing loop on the next refresh (16 repeats).
        self._trainer_preparation_setup_failed_objective: str | None = None
        # A refresh that asks to be refreshed again but leaves nothing mounted would
        # otherwise be erased by the post-refresh bookkeeping and strand the controller
        # (run 13: recovery found no route and the controller idled for the rest of the
        # run). Re-request it after a short real-time cool-down instead.
        self._deferred_refresh_at: float | None = None
        self._roster_prep_failures = 0
        self._roster_prep_suppressed_until = 0.0
        from modules.nuzlocke.readiness_prefetch import ReadinessPrefetcher

        self._readiness_prefetcher = ReadinessPrefetcher()
        # Battles that have ended (any outcome, a flee included) and the count the latest COMPLETED readiness evaluation had seen. A trainer is
        # only exposed once these agree: readiness exists to decide whether the party is ready NOW, and a battle changes that.
        self._battle_epoch = 0
        self._readiness_epoch = 0
        # A capability may have been selected before route analysis resolved a
        # mandatory trainer. Retain the promoted trainer goal across that
        # calculation boundary so the capability cannot remount and walk into
        # the checkpoint while its roster is still unknown.
        self._pending_trainer_handoff: tuple[str, Goal] | None = None
        self.interrupted_objective_id: str | None = None
        # A readiness check can land on the same frame as battle/script
        # teardown.  Keep the recheck obligation separate from the scheduler
        # cache so a deferred recovery decision cannot be lost at that
        # boundary.
        self._readiness_recheck_pending = False
        self._pending_readiness_objective_id: str | None = None
        self._deferred_handoff_requires_refresh = False
        # Advisory route work may be polled while the current tactical loop
        # continues to own the emulator. Hard recovery and trainer gates use
        # the existing recovery-wait phase instead.
        self._advisory_route_polling = False
        # A wild battle can prove that the mounted preparation route is no
        # longer executable: the battle policy may choose Run Away because
        # the party is below its training margin.  Retain that recovery
        # handoff across the battle-return boundary so pending route analysis
        # cannot remount the same encounter search.
        self._wild_battle_recovery_pending = False
        # A blocked encounter stage has no executable tactical loop. Keep its
        # refresh obligation explicit: pending recovery work must be polled,
        # while an unchanged blocked route is retried with bounded backoff.
        self._encounter_stage_retry_signature = None
        self._encounter_stage_retry_failures = 0
        self._encounter_stage_retry_delay = 0
        # A capability can observe its completion from the live rules
        # projection just before the next controller refresh can see that
        # projection. Keep the completed objective as a one-boundary fence so
        # the old tactical capability cannot be remounted from a stale
        # selection cache during that handoff.
        self._completed_capability_objective = None
        # Campaign selection and adaptation are boundary work.  Keep the
        # mounted tactical generator on the hot path and only rebuild the
        # campaign envelope when an event invalidates it.
        self._refresh_required = True
        self._refresh_required_reason = "initial"
        self._last_readiness_boundary_key = None
        self._campaign_plan: CampaignPlan | None = None
        self._last_published_campaign_status: CampaignStatus | None = None
        self._campaign_snapshot_diagnostics_key = None
        # Task diagnostics contain route/encounter discovery and are only a
        # trace aid.  Keep them on the same semantic signature as campaign
        # planning so enabling tracing cannot turn every frame into a second
        # planner pass.
        self._campaign_task_diagnostics_key = None
        self._confirmed_campaign_facts: set[str] = set()
        self._pending_campaign_fact_confirmations: dict[str, int] = {}
        # A save-state load starts a new observed runtime session. The
        # high-water guard must not carry later story milestones backwards
        # into an earlier save state.
        self._confirmed_campaign_session_id: str | None = None
        # Suppress repeated transition diagnostics while the battle listener
        # owns a multi-frame ROM animation. The ownership probe itself remains
        # cheap and runs before any readiness or frontier work.
        self._battle_transition_signature: str | None = None

    @staticmethod
    def _trainer_id_for_goal(goal: Goal) -> str | None:
        target = goal.target if isinstance(goal, NavigationGoal) else goal
        return target.trainer_id if isinstance(target, EngageTrainer) else None

    def _trainer_map_for_goal(self, goal: Goal, trainer_id: str) -> Any | None:
        # The id names the trainer's own map. Only a registry story trainer has a checkpoint here, so a trainer promoted from route
        # analysis (James) used to fall through to the objective's DESTINATION (Rustboro): the loop then planned its "reach the trainer's
        # map" approach to Rustboro with James avoided, which has no route (supervised runs 10-13 stalled on it).
        parsed = parse_trainer_affordance(trainer_id)
        if parsed is not None:
            return parsed[0]
        checkpoint = trainer_checkpoint_for_id(trainer_id)
        if checkpoint is not None:
            return checkpoint.map_id
        objective = getattr(self.last_selection, "objective", None)
        destination = getattr(objective, "destination", None)
        if isinstance(destination, tuple) and len(destination) == 2:
            if isinstance(destination[1], tuple):
                return destination[0]
            return destination
        return None

    @staticmethod
    def _trainer_staging_location(
        world: NavigationWorld,
        trainer_id: str,
        engagement_plan,
        *,
        start=None,
        constraints=None,
    ):
        """Choose the best reachable safe tile before trainer exposure.

        Exposure geometry produces several valid adjacent tiles.  Sorting
        those coordinates is not a route decision: a live trainer can block
        one candidate or divide the map so that only another candidate is
        reachable under ``TrainerMode.AVOID``.  Resolve all candidates from
        the current world in one shared search and rank only the routes that
        actually exist.
        """

        matching = tuple(
            trigger
            for trigger in getattr(world, "triggers", ())
            if trainer_ids_match(getattr(trigger, "affordance_id", None), trainer_id)
        )
        hazards = frozenset(
            location for trigger in matching for location in getattr(trigger, "hazard_locations", ()) or ()
        )
        if engagement_plan.mode is TrainerEngagementMode.INTERACTION:
            locations = tuple(getattr(engagement_plan, "interaction_locations", ()) or ())
            return sorted(locations, key=repr)[0] if locations else None
        if engagement_plan.mode is not TrainerEngagementMode.SIGHTLINE:
            return None

        engagement_locations = frozenset(getattr(engagement_plan, "engagement_locations", ()) or ())
        if not engagement_locations:
            return None
        candidates = []
        for target in sorted(engagement_locations, key=repr):
            if target in hazards:
                # Standing on an activation tile is acceptable as the final
                # boundary, but it is not a safe staging tile for a sightline
                # that triggers on entry.
                pass
            x, y = target[1]
            for candidate in (
                (target[0], (x - 1, y)),
                (target[0], (x + 1, y)),
                (target[0], (x, y - 1)),
                (target[0], (x, y + 1)),
            ):
                if candidate in hazards or candidate not in world.tiles:
                    continue
                tile = world.tiles.get(candidate)
                if tile is None or tile.blocked:
                    continue
                if any(
                    destination == target and not is_warp
                    for _direction, destination, is_warp in world.neighbors(candidate)
                ):
                    candidates.append(candidate)
        candidates = tuple(sorted(set(candidates), key=repr))
        if not candidates:
            return None
        if not isinstance(world, NavigationWorld):
            # Compatibility fixtures and non-live callers may expose only
            # geometry.  The live campaign always supplies NavigationWorld;
            # retain the old geometry-only seam when route metrics cannot be
            # computed from the caller's lightweight object.
            return candidates[0]
        if start is None:
            # Preserve the pure geometry seam for callers that do not have a
            # live origin.  The campaign exposure loop always supplies start
            # and therefore takes the route-aware branch below.
            return candidates[0]

        try:
            diagnostic_print(
                lambda: (
                    "NAVIGATION_REQUEST: caller='campaign_controller.trainer_staging' "
                    f"start={start!r} trainer={trainer_id!r} targets={candidates!r}"
                ),
                trace=True,
                prefix="NAVIGATION_REQUEST",
            )
            plans = GoalAwareNavigator(world).plan_many_locations(
                start,
                candidates,
                encounter_mode=EncounterMode.AVOID,
                constraints=constraints or GoalConstraints(trainer_mode=TrainerMode.AVOID),
            )
        except (NavigationError, NavigationSearchLimitExceeded, RuntimeError, TypeError, ValueError) as error:
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TRAINER_STAGING: "
                    f"trainer={trainer_id!r} state='route_search_failed' "
                    f"start={start!r} candidates={candidates!r} "
                    f"exception_type={type(error).__name__!r} error={error!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_TRAINER_STAGING",
            )
            return None

        if not plans:
            # No candidate is reachable inside this map's own world. The trainer can stand in another walking area of the same map (Route
            # 104's north half from its south half): the tile-checked walking cost judges the way round through the maps that join them,
            # and the approach goal's planner follows it. Without this the exposure loop deferred forever without moving (live run 33:
            # 180 s at (39, 63) heading for Winston).
            around = CampaignController._staging_through_other_walking_area(start, candidates)
            if around is not None:
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_STAGING: "
                        f"trainer={trainer_id!r} state='other_walking_area' start={start!r} selected={around!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TRAINER_STAGING",
                )
                return around
        ranked = tuple(
            sorted(
                plans.items(),
                key=lambda item: (
                    getattr(getattr(item[1], "metrics", None), "encounter_opportunities", float("inf")),
                    getattr(getattr(item[1], "metrics", None), "total_route_cost", float("inf")),
                    getattr(getattr(item[1], "metrics", None), "movement_actions", float("inf")),
                    repr(item[0]),
                ),
            )
        )
        diagnostic_print(
            lambda: (
                "CAMPAIGN_TRAINER_STAGING: "
                f"trainer={trainer_id!r} state='route_candidates' start={start!r} "
                f"candidates={candidates!r} reachable={tuple(location for location, _plan in ranked)!r} "
                f"selected={ranked[0][0] if ranked else None!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_TRAINER_STAGING",
        )
        return ranked[0][0] if ranked else None

    @staticmethod
    def _staging_through_other_walking_area(start, candidates):
        """The cheapest candidate the map graph can walk to from ``start`` through the maps that join its walking areas, else ``None``."""

        try:
            from modules.world_navigation import get_world_map_graph

            graph = get_world_map_graph()
            if getattr(graph, "reachability", None) is None:
                return None
            best = None
            for candidate in candidates:
                if candidate[0] != start[0]:
                    continue
                walk = graph.walking_cost(start, candidate)
                if walk.status != "reachable" or walk.cost is None:
                    continue
                if best is None or (walk.cost, repr(candidate)) < best[0]:
                    best = ((walk.cost, repr(candidate)), candidate)
            return None if best is None else best[1]
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            return None

    def _give_up_unstageable_trainer(self, trainer_id, map_id=None) -> bool:
        """End a trainer approach that has had no reachable staging tile for ``_ExposureDeferralLog.STUCK_FRAMES``; whether it did.

        Only an optional engagement (preparation or an encounter hunt) is given up: the trainer is declined for the current party, exactly as a
        preparation that cannot make the fight a good one declines it, and the controller re-selects, so training or the next trainer takes over. A
        mandatory battle's trainer is never declined here. Validation run 034721 (Emerald) stood on Route 116 for 440 s, ``state='stuck'`` logged at 1800
        frames and nothing done about it, until the supervisor stopped the run.
        """

        objective_id = str(self.current_objective_id or "")
        # An optional pickup is declined the same way: validation run 090623 (Emerald) mounted an exposure loop for a trainer whose sight line
        # crosses the route to a free HP Up (``collect_item:``), found no staging tile and stood still until the supervisor stopped the run.
        if not objective_id.startswith(("prepare_", "obtain_encounter:", "collect_item:")):
            return False
        decline_unreachable_trainer(trainer_id, map_id)
        self._refresh_required = True
        self._refresh_required_reason = "trainer_exposure_unstageable"
        print_always(
            lambda: (
                f"CAMPAIGN_TRAINER_EXPOSURE_GIVEN_UP: trainer={trainer_id!r} objective={objective_id!r} "
                "reason='no staging tile reachable for 1800 frames' action='decline this trainer until the map state or the party's field moves change, and re-select'"
            )
        )
        return True

    def _trainer_exposure_tactical_loop(self, goal: Goal) -> Iterator[object]:
        """Own the final approach, lead rotation, and trainer engagement."""

        trainer_id = self._trainer_id_for_goal(goal)
        if trainer_id is None:
            return

        target_map = self._trainer_map_for_goal(goal, trainer_id)
        target_map = getattr(target_map, "value", target_map)
        constraints = getattr(goal, "constraints", GoalConstraints())
        # Staging avoids EVERY trainer's sight line, not only the target's: narrowing the boundary to the target let the approach cross a
        # bystander's (supervised run 170031: JOEY, on the way to JANICE). The narrow boundary stays as the fallback for a bystander that
        # cannot be avoided; that bystander is then part of the readiness gate (``_gate_on_route_bystanders``).
        strict_staging_constraints = replace(
            constraints,
            trainer_mode=TrainerMode.AVOID,
            avoid_trainer_ids=frozenset(),
            allow_forced_trainer_exposure=False,
        )
        narrow_staging_constraints = replace(strict_staging_constraints, avoid_trainer_ids=frozenset({trainer_id}))
        staging_constraints = strict_staging_constraints

        if target_map is None:
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TRAINER_EXPOSURE: "
                    f"trainer={trainer_id!r} state='fallback_direct' "
                    "reason='trainer map unavailable from checkpoint or objective'"
                ),
                trace=True,
                prefix="CAMPAIGN_TRAINER_EXPOSURE",
            )
            yield from AgentControlLoop(lambda: observe_agent(goal=goal), goal=goal).run()
            return

        encounter_mode = getattr(goal, "encounter_mode", EncounterMode.AVOID)

        # Reach only the trainer's map first.  The final EngageTrainer route
        # is deliberately withheld until the local exposure geometry and the
        # readiness-selected lead have both been established.
        staging_search_signature = None
        staging_location = self._trainer_staging_memory.get(trainer_id)
        deferral_log = _ExposureDeferralLog()
        lead_waiting_frames = 0
        battle_hold_frames = 0
        uncontrollable_frames = 0
        while True:
            observation = observe_agent()
            world = getattr(observation, "overworld", None)
            if world is None or not getattr(world, "controllable", False):
                uncontrollable_frames += 1
                _release_orphaned_mart_script(_sample_player_map(), uncontrollable_frames)
                _advance_unowned_scene_script(uncontrollable_frames)
                yield
                continue
            uncontrollable_frames = 0
            current = (getattr(world.map_id, "value", world.map_id), world.player_coordinates)
            if current[0] != target_map:
                if staging_location is not None:
                    # A staging tile was already chosen on the trainer's own side of the map, and the way there leaves the map (Route
                    # 104's north half is reached through Petalburg Woods). Keep walking to that tile. Re-targeting "any tile of the map"
                    # from the Woods picked the nearest arrival, the south half, so the avatar turned around half way to the north exit
                    # and looped (live run 37: Gina, Route 104).
                    map_goal = NavigationGoal(
                        ReachLocation(staging_location),
                        constraints=staging_constraints,
                        encounter_mode=encounter_mode,
                    )
                else:
                    map_goal = NavigationGoal(
                        SemanticTarget.map(target_map),
                        constraints=staging_constraints,
                        encounter_mode=encounter_mode,
                    )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_EXPOSURE: "
                        f"trainer={trainer_id!r} state='approach_map' current={current!r} target_map={target_map!r} "
                        f"staging={staging_location!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TRAINER_EXPOSURE",
                )
                try:
                    yield from AgentControlLoop(
                        lambda: observe_agent(goal=map_goal),
                        goal=map_goal,
                    ).run()
                except NavigationError:
                    if staging_constraints is not strict_staging_constraints:
                        # Even the relaxed staging route is gone (validation run 065920, Ruby, Route 116: trainer 18, a retry
                        # backoff that grew until the planning dead end stopped the run). An optional engagement is declined for this
                        # party and re-selected; a mandatory one still raises.
                        if self._give_up_unstageable_trainer(trainer_id, target_map):
                            return
                        raise
                    staging_constraints = narrow_staging_constraints
                    print_always(
                        lambda: (
                            "CAMPAIGN_TRAINER_EXPOSURE: "
                            f"trainer={trainer_id!r} state='bystander_unavoidable' phase='approach_map' "
                            "action='staging may cross another trainer sight line'"
                        )
                    )
                continue

            navigation_world = NavigationWorld.from_overworld(world)
            engagement_plan = resolve_trainer_engagement_plan(navigation_world, trainer_id)
            revision_getter = getattr(navigation_world, "revision_key", None)
            world_revision = revision_getter() if callable(revision_getter) else None
            staging_signature = (
                current,
                world_revision,
                repr(engagement_plan),
            )
            # The selected tile is a handoff boundary.  Once the staging
            # route has delivered the avatar there, do not rerun candidate
            # selection from that new origin before the lead owner takes
            # control.  Re-ranking at this point can choose a second tile,
            # launch another route search, and leave the trainer exposure
            # owner waiting indefinitely at a valid staging position.
            staging_reached = staging_location is not None and current == staging_location
            if staging_reached:
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_EXPOSURE: "
                        f"trainer={trainer_id!r} state='staging_reached' "
                        f"location={staging_location!r} action='handoff_to_lead_owner'"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TRAINER_EXPOSURE",
                )
            elif staging_signature != staging_search_signature:
                staging_search_signature = staging_signature
                staging_location = self._trainer_staging_location(
                    navigation_world,
                    trainer_id,
                    engagement_plan,
                    start=current,
                    constraints=staging_constraints,
                )
                if staging_location is None and staging_constraints is strict_staging_constraints:
                    staging_location = self._trainer_staging_location(
                        navigation_world,
                        trainer_id,
                        engagement_plan,
                        start=current,
                        constraints=narrow_staging_constraints,
                    )
                    if staging_location is not None:
                        staging_constraints = narrow_staging_constraints
                        print_always(
                            lambda: (
                                "CAMPAIGN_TRAINER_EXPOSURE: "
                                f"trainer={trainer_id!r} state='bystander_unavoidable' phase='staging' "
                                f"staging={staging_location!r} action='staging may cross another trainer sight line'"
                            )
                        )
                if staging_location is not None:
                    self._trainer_staging_memory[trainer_id] = staging_location
            if staging_location is None:
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_EXPOSURE: "
                        f"trainer={trainer_id!r} state='deferred' current={current!r} "
                        f"mode={getattr(engagement_plan.mode, 'value', None)!r} "
                        f"reason={getattr(engagement_plan, 'reason', None)!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TRAINER_EXPOSURE",
                )
                note = deferral_log.deferred()
                if note is not None:
                    print_always(
                        lambda: (
                            f"CAMPAIGN_TRAINER_EXPOSURE_DEFERRED: state={note!r} trainer={trainer_id!r} current={current!r} "
                            f"frames={deferral_log.frames} mode={getattr(engagement_plan.mode, 'value', None)!r} "
                            f"reason={getattr(engagement_plan, 'reason', None)!r} "
                            "meaning='no staging tile is reachable; the loop is standing still'"
                        )
                    )
                    if note == "stuck" and self._give_up_unstageable_trainer(trainer_id, target_map):
                        return
                yield
                continue
            deferral_log.reset()

            staging_goal = NavigationGoal(
                ReachLocation(staging_location),
                constraints=staging_constraints,
                encounter_mode=encounter_mode,
            )
            if current != staging_location:
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_EXPOSURE: "
                        f"trainer={trainer_id!r} state='approach_staging' current={current!r} "
                        f"staging={staging_location!r} mode={engagement_plan.mode.value!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TRAINER_EXPOSURE",
                )
                try:
                    yield from AgentControlLoop(
                        lambda: observe_agent(goal=staging_goal),
                        goal=staging_goal,
                    ).run()
                except NavigationError:
                    if staging_constraints is not strict_staging_constraints:
                        # Even the relaxed staging route is gone (validation run 065920, Ruby, Route 116: trainer 18, a retry
                        # backoff that grew until the planning dead end stopped the run). An optional engagement is declined for this
                        # party and re-selected; a mandatory one still raises.
                        if self._give_up_unstageable_trainer(trainer_id, target_map):
                            return
                        raise
                    staging_constraints = narrow_staging_constraints
                    print_always(
                        lambda: (
                            "CAMPAIGN_TRAINER_EXPOSURE: "
                            f"trainer={trainer_id!r} state='bystander_unavoidable' phase='approach_staging' "
                            "action='staging may cross another trainer sight line'"
                        )
                    )
                continue

            # Readiness is re-examined after EVERY battle (a flee included) before a trainer is exposed: hold here until a completed
            # evaluation has seen the latest one. A fresh RECOVER or PREPARE decision unmounts this loop; only a fresh "go" lets it
            # continue. (Supervised run 12 walked a poisoned, hurt Torchic toward a trainer on a readiness that predated its last fight.)
            if self._readiness_epoch != self._battle_epoch:
                if battle_hold_frames % _LEAD_UNAVAILABLE_RECHECK_FRAMES == 0:
                    self.request_readiness_recheck("trainer_exposure_battle_boundary")
                    print_always(
                        lambda: (
                            "CAMPAIGN_TRAINER_EXPOSURE_HELD: "
                            f"trainer={trainer_id!r} battles_ended={self._battle_epoch} readiness_saw={self._readiness_epoch} "
                            "reason='a battle ended since readiness was last evaluated; not exposing the trainer until it is re-read'"
                        )
                    )
                battle_hold_frames += 1
                yield
                continue
            battle_hold_frames = 0
            readiness = getattr(context, "campaign_trainer_readiness", None)
            lead_index = getattr(readiness, "lead_party_index", None)
            if not isinstance(lead_index, int) or isinstance(lead_index, bool) or lead_index < 0:
                # No lead has been selected for this checkpoint: the readiness this loop holds is pending or stale
                # (supervised run 6 healed the party, the assessment key changed, the new assessment finished ready,
                # and nothing re-read it, so this loop spun on the old value for 180 s). Ask for a fresh readiness,
                # throttled, and wait for the lead instead of retrying the rotation against nothing.
                if lead_waiting_frames % _LEAD_UNAVAILABLE_RECHECK_FRAMES == 0:
                    self.request_readiness_recheck("trainer_lead_unavailable")
                    print_always(
                        lambda: (
                            "CAMPAIGN_TRAINER_LEAD_WAIT: "
                            f"trainer={trainer_id!r} waited_frames={lead_waiting_frames} "
                            "reason='no readiness-selected lead yet; fresh readiness requested'"
                        )
                    )
                lead_waiting_frames += 1
                yield
                continue
            lead_waiting_frames = 0
            self._publish_campaign_status(f"Rotating lead for {trainer_id}")
            rotated = yield from ensure_campaign_trainer_lead(
                lead_index,
                trainer_id=trainer_id,
                reason="final trainer exposure staging",
            )
            if not rotated:
                yield
                continue

            # A two-on-two trainer sends out two of our members: put the readiness-selected partner beside the lead.
            # A failed handoff does not block the approach; the in-battle planner bounds whichever pair is sent out.
            partner_index = getattr(readiness, "partner_party_index", None)
            if getattr(readiness, "double_battle", None) and isinstance(partner_index, int):
                self._publish_campaign_status(f"Placing the double-battle partner for {trainer_id}")
                try:
                    yield from ensure_campaign_double_partner(
                        partner_index,
                        trainer_id=trainer_id,
                        reason="final trainer exposure staging (double battle)",
                    )
                except CampaignTrainerLeadFailure as error:
                    print_always(lambda: f"CAMPAIGN_DOUBLE_PARTNER_FAILED: trainer={trainer_id!r} error={error}")

            self._publish_campaign_status(f"Trainer lead ready; exposing {trainer_id}")
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TRAINER_EXPOSURE: "
                    f"trainer={trainer_id!r} state='engage' staging={staging_location!r} "
                    f"lead_party_index={lead_index!r} engagement_mode={engagement_plan.mode.value!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_TRAINER_EXPOSURE",
            )
            yield from AgentControlLoop(lambda: observe_agent(goal=goal), goal=goal).run()
            return

    def _default_tactical_loop(self, goal: Goal) -> Iterator[object]:
        """Build the normal agent-control generator for a tactical goal.

        Recovery can finish at a Center before the parent route resumes. Keep
        the route composed before that stop available when the controller
        promotes the parent objective to a generic tactical goal, such as a
        prepared trainer encounter. Capability-backed objectives consume the
        same handoff in ``emerald_capabilities``; this is the corresponding
        path for the generic ``AgentControlLoop``.
        """

        navigation_plan = None
        handoff = getattr(context, "campaign_continuation_route", None)
        if isinstance(handoff, tuple) and len(handoff) == 2:
            handoff_objective_id, candidate = handoff
            trainer_goal_handoff = isinstance(goal, EngageTrainer) or (
                isinstance(goal, NavigationGoal) and isinstance(getattr(goal, "target", None), EngageTrainer)
            )
            if handoff_objective_id == self.current_objective_id and not trainer_goal_handoff:
                navigation_plan = candidate
                context.campaign_continuation_route = None
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RECOVERY_HANDOFF: generic_loop_adopted=True "
                        f"objective={self.current_objective_id!r} "
                        f"destination={getattr(candidate, 'destination', None)!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_RECOVERY_HANDOFF",
                )
            else:
                # A continuation route belongs to the objective that was
                # suspended. Never let a later objective consume it after a
                # transient frontier change.
                context.campaign_continuation_route = None
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RECOVERY_HANDOFF: generic_loop_discarded=True "
                        f"reason={'trainer_goal_requires_replan' if trainer_goal_handoff else 'objective_mismatch'!r} "
                        f"handoff_objective={handoff_objective_id!r} "
                        f"current_objective={self.current_objective_id!r} "
                        f"goal={goal!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_RECOVERY_HANDOFF",
                )
        if _is_trainer_goal(goal):
            return self._trainer_exposure_tactical_loop(goal)
        return AgentControlLoop(
            lambda: observe_agent(goal=goal),
            goal=goal,
            navigation_plan=navigation_plan,
        ).run()

    @property
    def state(self) -> CampaignControllerState:
        """Return the controller's immutable externally visible state."""

        return CampaignControllerState(
            self.status,
            self.current_objective_id,
            self.current_tactical_goal,
            self.last_selection,
            self.last_execution,
            self.transition_reason,
            self._execution_phase,
            self._recovery_status,
            self._campaign_plan,
        )

    def _publish_campaign_status(self, intent: str) -> None:
        """Publish a fresh status at a campaign/recovery ownership boundary."""

        objective = self.last_selection.objective if self.last_selection is not None else None
        self._publish_status_for_execution(objective, self.current_tactical_goal, intent)

    _DEFERRED_REFRESH_SECONDS = 2.0

    def _escalate_parked_uncertainty(self) -> None:
        """A parked controller whose unknown has not changed for ``_PARKED_UNCERTAINTY_SECONDS`` climbs the fallback ladder.

        The 2 s deferred refresh re-reads the same deterministic inputs, so a permanent "no route to a Center" answered the same
        every time and the controller idled until the watchdog (live runs 31, 66, 67). The tracker says when waiting stopped being a
        plan; ``fallback_ladder`` says what to try instead, one rung per deadline, ending in a logged hold.
        """

        from modules.nuzlocke.fallback_ladder import LadderFacts, Rung, next_rung
        from modules.nuzlocke.uncertainty import UncertaintyTracker

        reason = _ladder_reason(self.transition_reason)
        if reason is None:
            return
        tracker = getattr(self, "_uncertainty", None)
        if tracker is None:
            tracker = self._uncertainty = UncertaintyTracker()
            self._ladder_attempts = {}
        objective_id = self.current_objective_id
        try:
            location = _sample_player_location()
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            location = None
        signature = (objective_id, reason, location)
        verdict = tracker.observe(signature, signature, deadline_seconds=_PARKED_UNCERTAINTY_SECONDS)
        if not verdict.expired:
            return
        attempted = self._ladder_attempts.setdefault(signature, set())
        try:
            # The numeric map id the preparation checks against (the location sample carries the map's display name).
            from modules.nuzlocke import resource_runtime

            area = resource_runtime._map_id_value(resource_runtime.get_player_location()[0])
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            area = None
        rung = next_rung(
            LadderFacts(
                objective_is_optional=_objective_is_optional_work(objective_id),
                assignment_active=getattr(context, "campaign_training_assignment", None) is not None,
                area_known=area is not None,
                attempted=frozenset(attempted),
            )
        )
        attempted.add(rung)
        tracker.restart(signature)
        if rung is Rung.RELEASE_OPTIONAL_WORK:
            context.campaign_training_assignment = None
            context.campaign_training_on_deck = None
        elif rung is Rung.REJECT_AREA:
            context.campaign_rejected_training_maps[area] = monotonic() + _REFUSED_AREA_SECONDS
        else:
            # Nothing else is safe to try: say so once per situation, and ask for a fresh search from scratch (a changed world, or the
            # widening starting over, may find what the last one did not).
            context.campaign_recovery_research_requested = True
        print_always(
            lambda: (
                f"{'CAMPAIGN_FALLBACK_EXHAUSTED' if rung is Rung.HOLD_AND_REPORT else 'CAMPAIGN_FALLBACK'}: "
                f"rung={rung.value!r} reason={reason!r} objective={objective_id!r} unchanged_s={verdict.age_seconds:.0f} "
                f"location={location!r} attempted={sorted(item.value for item in attempted)!r}"
            )
        )
        if rung is not Rung.HOLD_AND_REPORT:
            self._refresh_required = True
            self._refresh_required_reason = "fallback_ladder"

    def _schedule_deferred_refresh(self, requested_again: bool, status, *, deferred_idle: bool = False) -> None:
        """Keep a refresh's own retry request when nothing is mounted to act on it.

        ``deferred_idle``: the refresh ended with readiness deferred (status READY, nothing mounted, no refresh pending). Nothing
        else would ever re-read it, so it is retried on the timer (live run 31 idled 15,000 steps on
        ``readiness deferred: RECOVERY_CAPABILITY_UNKNOWN`` after a recovery route calculation timed out).
        """

        if (
            (requested_again or deferred_idle or self._recovery_status == "RETRYABLE_UNAVAILABLE")
            and self._tactical_loop is None
            and (status is CampaignControllerStatus.UNKNOWN or deferred_idle)
            and self._deferred_refresh_at is None
        ):
            self._deferred_refresh_at = monotonic() + self._DEFERRED_REFRESH_SECONDS
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_REFRESH_DEFERRED: "
                    f"retry_in={self._DEFERRED_REFRESH_SECONDS}s reason={self.transition_reason!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_REFRESH_DEFERRED",
            )

    def _deferred_refresh_due(self) -> bool:
        if self._deferred_refresh_at is None or monotonic() < self._deferred_refresh_at:
            return False
        self._deferred_refresh_at = None
        return True

    _CAPTURE_PREPARATION_MAX_MOUNTS = 3

    def _mount_capture_preparation(self, evaluated, execution, objective_id, plan) -> bool:
        """Mount a bounded baseline preparation before a first-encounter capture.

        Returns ``False`` when no preparation should run, and then the objective is recorded
        as handled. A mounted preparation can be interrupted (a recovery trip to a Pokémon
        Center replaces it and run 29 never resumed it, so the party went to the Woods
        untrained), so it may be mounted again, at most ``_CAPTURE_PREPARATION_MAX_MOUNTS``
        times per objective; a plan that is no longer needed (every member at the ceiling, no
        safe map) records the objective as handled at once. It can never loop.
        """

        from modules.nuzlocke.capture_coverage import assess_capture_coverage
        from modules.nuzlocke.capture_preparation import objective_map_id, plan_capture_preparation
        from modules.nuzlocke.wild_threat import land_encounters_for_map

        attempts = context.campaign_capture_prep_attempts
        attempts[objective_id] = attempts.get(objective_id, 0) + 1
        if attempts[objective_id] >= self._CAPTURE_PREPARATION_MAX_MOUNTS:
            context.campaign_capture_prep_done.add(objective_id)
        # The limit is enforced, not just recorded: a preparation that fails the same way every time (no map is safe for the lead)
        # was remounted every two frames, since the scheduler's cached verdict still said "unprepared" (500 frames, 260 mounts, Route 1).
        out_of_mounts = attempts[objective_id] > self._CAPTURE_PREPARATION_MAX_MOUNTS
        if out_of_mounts:
            preparation = None
            reason = (
                f"mounted {self._CAPTURE_PREPARATION_MAX_MOUNTS} times without finishing; letting the capture go ahead"
            )
        else:
            try:
                from modules.pokemon_party import get_party

                party = get_party()
                preparation, reason = plan_capture_preparation(
                    objective_id,
                    party,
                    runtime_campaign_state().campaign_facts,
                    current_map=self._current_training_origin(),
                )
            except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
                preparation, reason = None, "preparation could not be planned"
        coverage = getattr(evaluated, "capture_coverage", None)
        if preparation is None:
            already_recorded = objective_id in context.campaign_capture_prep_done
            context.campaign_capture_prep_done.add(objective_id)
            # The readiness scheduler reuses its last diagnostic until told otherwise, and that diagnostic still says
            # CAPTURE_PARTY_UNPREPARED (computed before this objective was recorded as handled). Without this the
            # next refresh reads the stale verdict, skips again, and repeats forever: runs 30 and 36 sat in that
            # loop (200,000 controller steps, 38 MB of identical SKIPPED records).
            scheduler = getattr(self._readiness_provider, "__self__", None)
            invalidate = getattr(scheduler, "invalidate", None)
            if callable(invalidate):
                invalidate("capture_preparation_skipped")
            if already_recorded and not (
                out_of_mounts and attempts[objective_id] == self._CAPTURE_PREPARATION_MAX_MOUNTS + 1
            ):
                return False  # a repeat is a loop, not news; the first record already explained it
            print_always(
                lambda: (
                    "CAMPAIGN_CAPTURE_PREPARATION_SKIPPED: "
                    f"objective={objective_id!r} reason={reason!r} "
                    f"coverage={coverage.describe() if coverage is not None else None}"
                )
            )
            return False
        encounters = land_encounters_for_map(objective_map_id(objective_id))

        def coverage_ready() -> bool:
            result = assess_capture_coverage(get_party(), encounters)
            return result is not None and result.ready

        from .resource_runtime import execute_campaign_preparation

        self._plan_capture_training(objective_id, encounters, preparation)
        self._campaign_plan = plan
        self.interrupted_objective_id = objective_id
        self._tactical_loop = execute_campaign_preparation(
            preparation.training_map,
            target_level=preparation.target_level,
            ready_check=coverage_ready,
            carry_rule=True,
        )
        self._execution_phase = "PREPARATION"
        self._recovery_status = None
        self.current_objective_id = objective_id
        self.current_tactical_goal = execution.tactical_goal
        self._tactical_loop_objective_id = objective_id
        self.status = CampaignControllerStatus.READY
        self._publish_status_for_execution(
            execution.objective,
            execution.tactical_goal,
            "Preparing to carry captures (train the strongest member until the party can carry them)",
        )
        self.transition_reason = f"capture preparation before {objective_id}"
        print_always(
            lambda: (
                "CAMPAIGN_CAPTURE_PREPARATION_MOUNTED: "
                f"objective={objective_id!r} training_map={preparation.training_map!r} "
                f"target_level={preparation.target_level} "
                f"coverage={coverage.describe() if coverage is not None else None}"
            )
        )
        return True

    @staticmethod
    def _current_training_origin():
        """The map the bot stands on, for training-map candidates near it (``None`` when it cannot be read)."""

        try:
            from modules.player import get_player_location

            map_id = get_player_location()[0]
            return tuple(getattr(map_id, "value", map_id))
        except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
            return None

    def _plan_capture_training(self, objective_id, encounters, preparation) -> None:
        """Plan which members to train for this capture, to what level, without overleveling anyone; log it; publish targets.

        Computed once per mount (it takes well under a second). It never raises: a failure leaves no plan and the
        preparation runs as before. The targets are published by Pokémon identity for the battle strategy's ceiling guard.
        """

        context.campaign_training_plan = None
        context.campaign_training_targets = {}
        try:
            from modules.nuzlocke.capture_coverage import configured_required_fraction
            from modules.nuzlocke.capture_preparation import objective_map_id
            from modules.nuzlocke.encounter_outlook import active_boss_roster
            from modules.nuzlocke.identity import PokemonIdentity
            from modules.nuzlocke.trainer_ceiling import next_milestone_ceiling
            from modules.nuzlocke.training_maps import DEFAULT_MAX_ROUTE_COST, nearby_encounter_maps_from
            from modules.nuzlocke.training_plan_runtime import plan_capture_training
            from modules.nuzlocke.wild_threat import land_encounters_for_map
            from modules.pokemon_party import get_party

            from .resource_runtime import _active_preparation_level_cap_for_runtime, _campaign_can_train_on

            party = tuple(get_party())
            facts = runtime_campaign_state().campaign_facts
            current_origin = self._current_training_origin()
            maps = {
                map_id: table
                for map_id, _cost, table in nearby_encounter_maps_from(
                    (objective_map_id(objective_id), current_origin),
                    include_origin_of=(current_origin,) if current_origin is not None else (),
                    max_route_cost=DEFAULT_MAX_ROUTE_COST,
                    reachable_check=_campaign_can_train_on,
                )
            }
            maps.setdefault(preparation.training_map, land_encounters_for_map(preparation.training_map))
            boss_name, boss_types = active_boss_roster()
            outcome = plan_capture_training(
                party,
                encounters,
                trainer_level=next_milestone_ceiling(facts),
                level_cap=_active_preparation_level_cap_for_runtime(),
                required=configured_required_fraction(),
                boss_types=boss_types,
                train_maps=maps.items(),
            )
            if outcome is None:
                print_always(
                    lambda: f"CAMPAIGN_TRAINING_PLAN: objective={objective_id!r} no plan reaches the required coverage"
                )
                return
            by_name = {
                str(getattr(p, "nickname", None) or getattr(getattr(p, "species", None), "name", "")): p for p in party
            }
            targets = {}
            for name, level in outcome.plan.targets:
                identity = PokemonIdentity.from_pokemon(by_name[name]) if name in by_name else None
                if identity is not None:
                    targets[identity] = level
            context.campaign_training_plan = outcome
            context.campaign_training_targets = targets
            print_always(
                lambda: f"CAMPAIGN_TRAINING_PLAN: objective={objective_id!r} boss={boss_name!r} {outcome.describe()}"
            )
        except Exception as error:  # planning is an aid; the preparation must run without it
            print_always(
                lambda: f"CAMPAIGN_TRAINING_PLAN_FAILED: objective={objective_id!r} {type(error).__name__}: {error}"
            )

    def _prefetch_next_trainer_readiness(self) -> None:
        """Request the next mandatory trainer's assessment in the background before its objective is mounted.

        See ``readiness_prefetch``: the same call the gate makes later, answered from the caches. Only when background
        assessment is on (otherwise the call would run on the frame thread). Never raises.
        """

        try:
            from modules import trainer_readiness
            from modules.nuzlocke.readiness_prefetch import ReadinessPrefetcher  # noqa: F401
            from modules.nuzlocke.trainer_preparation import projected_trainer_experience
            from modules.pokemon_party import get_party
            from modules.trainer_checkpoints import KNOWN_TRAINER_CHECKPOINTS, trainer_checkpoint_for_source

            self._readiness_prefetcher.poll(
                enabled=bool(trainer_readiness.BACKGROUND_ASSESSMENT),
                campaign_facts=runtime_campaign_state().campaign_facts,
                party_provider=lambda: tuple(get_party()),
                assess=trainer_readiness.assess_live_trainer_checkpoint,
                checkpoints=KNOWN_TRAINER_CHECKPOINTS,
                resolver=lambda checkpoint: trainer_checkpoint_for_source(
                    checkpoint.trainer_affordance_id, script_symbol=checkpoint.script_symbol
                ),
                expected_exp=projected_trainer_experience,
            )
        except Exception:  # an aid: the controller must not depend on it
            pass

    def _publish_trainer_preparation_targets(self, objective_id, target_level) -> None:
        """Give every member the preparation ceiling as its target, so no one is trained past it (supervised run 8).

        A trainer preparation is judged by the whole party, so the only per-member fact is the ceiling itself: a member at or
        above it must not gain experience (no experience value in the search, never a partner or the planned lead), and the
        members below it are the trainees. Without targets the sturdy member kept leading and went from Lv8 to Lv13 while the
        weak members stayed at Lv3-6. Never raises; no targets means the preparation runs as before.
        """

        context.campaign_training_plan = None
        context.campaign_training_targets = {}
        try:
            from modules.nuzlocke.identity import PokemonIdentity
            from modules.pokemon_party import get_party

            from modules.nuzlocke import training_ceiling

            party = tuple(pokemon for pokemon in get_party() if not getattr(pokemon, "is_egg", False))
            targets = {}
            for pokemon in party:
                identity = PokemonIdentity.from_pokemon(pokemon)
                if identity is not None:
                    targets[identity] = int(target_level)
            # The relaxations made earlier for this objective survive the remount that republishes the targets (they belong to the objective).
            training_ceiling.begin_objective(objective_id)
            targets = _clamp_to_level_band(party, targets)
            training_ceiling.apply_relaxations(targets)
            context.campaign_training_targets = targets
            print_always(
                lambda: (
                    "CAMPAIGN_TRAINER_PREPARATION_TARGETS: "
                    f"objective={objective_id!r} ceiling={target_level} members="
                    + repr(
                        [
                            (
                                str(
                                    getattr(pokemon, "nickname", None)
                                    or getattr(getattr(pokemon, "species", None), "name", "")
                                ),
                                int(getattr(pokemon, "level", 0)),
                                (
                                    "blocked"
                                    if int(getattr(pokemon, "level", 0))
                                    >= int(targets.get(PokemonIdentity.from_pokemon(pokemon), target_level))
                                    else "trainee"
                                ),
                            )
                            for pokemon in party
                        ]
                    )
                )
            )
        except Exception as error:  # an aid: the preparation must run without it
            print_always(lambda: f"CAMPAIGN_TRAINER_PREPARATION_TARGETS_FAILED: {type(error).__name__}: {error}")

    _ROSTER_PREPARATION_MAX_FAILURES = 3
    _ROSTER_PREPARATION_COOLDOWN_SECONDS = 300.0

    def _note_roster_preparation_failure(self, error: BaseException) -> None:
        """Count consecutive roster-preparation failures and back off.

        Without this a failure that recurs every frame (run 11 logged more than
        1,000 identical ones while standing in a Pokémon Center) pins the bot
        for the rest of the run. After a few in a row, roster preparation is
        suppressed for a cool-down so the ordinary preparation path can run.
        """

        if not self._roster_prep_active:
            return
        self._roster_prep_active = False
        self._roster_prep_failures += 1
        if self._roster_prep_failures < self._ROSTER_PREPARATION_MAX_FAILURES:
            return
        self._roster_prep_failures = 0
        self._roster_prep_suppressed_until = monotonic() + self._ROSTER_PREPARATION_COOLDOWN_SECONDS
        print_always(
            lambda: (
                "CAMPAIGN_ROSTER_PREPARATION_SUPPRESSED: "
                f"{self._ROSTER_PREPARATION_MAX_FAILURES} consecutive failures; "
                f"falling back to ordinary preparation for "
                f"{self._ROSTER_PREPARATION_COOLDOWN_SECONDS:.0f}s; "
                f"last error: {type(error).__name__}: {error}"
            )
        )

    # Rotate the lead when the avatar is this close (Manhattan tiles) to the scene trigger's sight
    # line but not inside it. Entering the sight line starts the scripted battle, so a rotation
    # attempted after that is too late; the margin also covers the step already in flight when the
    # capability is paused.
    _SCENE_LEAD_ROTATE_WITHIN_TILES = 4
    # Retries from the holding position before giving up (a livelock guard: the scene must still run).
    _SCENE_LEAD_MAX_ATTEMPTS = 3

    @staticmethod
    def _scene_hazard_distance(world, trainer_id: str) -> int | None:
        """Manhattan distance from the avatar to the nearest sight-line tile of the scene trigger.

        ``0`` means the avatar is already inside it; ``None`` means the geometry is unknown
        (other map, no such trigger, or no sight-line tiles).
        """

        try:
            map_id = getattr(world.map_id, "value", world.map_id)
            x, y = world.player_coordinates
            nearest = None
            for trigger in getattr(world, "triggers", ()):
                if trainer_id not in (getattr(trigger, "affordance_id", None), getattr(trigger, "trigger_id", None)):
                    continue
                for location in getattr(trigger, "hazard_locations", ()):
                    tile_map, (tile_x, tile_y) = location
                    if getattr(tile_map, "value", tile_map) != map_id:
                        continue
                    distance = abs(tile_x - x) + abs(tile_y - y)
                    nearest = distance if nearest is None else min(nearest, distance)
            return nearest
        except (AttributeError, TypeError, ValueError):
            return None

    def _capability_with_scene_lead(self, execution) -> Iterator[object]:
        """Mount a capability, rotating to the readiness-selected lead just before its trainer scene.

        A capability that owns a story battle (the Petalburg Woods Aqua Grunt) walks into the scene
        itself, so the lead rotation the trainer-exposure loop performs never ran for it. This steps
        the capability and, the first time the avatar comes within a few tiles of the scene trigger's
        sight line without being inside it, pauses it and rotates the lead. Being inside the sight
        line already means the scene has started, so no rotation is attempted then. Rotation is best
        effort: a failure is logged and the scene proceeds with the current lead.
        """

        capability_loop = execution.capability()
        readiness = getattr(context, "campaign_trainer_readiness", None)
        lead_index = getattr(readiness, "lead_party_index", None)
        checkpoint = getattr(self._last_readiness_for_scene(), "trainer_checkpoint", None)
        trainer_id = getattr(checkpoint, "trainer_affordance_id", None)
        if (
            not _objective_requires_trainer_battle(execution.objective)
            or trainer_id is None
            or not isinstance(lead_index, int)
            or isinstance(lead_index, bool)
            or lead_index < 0
        ):
            return capability_loop

        within = self._SCENE_LEAD_ROTATE_WITHIN_TILES
        max_attempts = self._SCENE_LEAD_MAX_ATTEMPTS

        def run() -> Iterator[object]:
            decided = False
            attempts = 0
            last_distance = None
            try:
                while True:
                    if not decided:
                        world = getattr(observe_agent(), "overworld", None)
                        distance = self._scene_hazard_distance(world, trainer_id) if world is not None else None
                        if distance == 0:
                            decided = True
                            # The previous reading shows whether the avatar jumped past the rotation window
                            # (a capability step that moves several tiles) or simply started inside.
                            print_always(
                                lambda: (
                                    f"CAMPAIGN_SCENE_LEAD: skipped trainer={trainer_id!r}; the avatar is already "
                                    f"inside the trigger's sight line (previous distance={last_distance!r}), "
                                    "so the scene has started"
                                )
                            )
                        elif distance is not None and distance <= within:
                            # The capability is not stepped again until the lead is right, so the avatar
                            # stops outside the sight line. A failed attempt retries from this same
                            # holding position (re-checking that it is still outside) instead of walking in.
                            attempts += 1
                            print_always(
                                lambda: (
                                    f"CAMPAIGN_SCENE_LEAD: holding trainer={trainer_id!r} distance={distance!r} "
                                    f"previous_distance={last_distance!r} attempt={attempts} target={lead_index!r}"
                                )
                            )
                            try:
                                rotated = yield from ensure_campaign_trainer_lead(
                                    lead_index, trainer_id=trainer_id, reason="scripted trainer scene"
                                )
                            except CampaignTrainerLeadFailure as error:
                                rotated = False
                                print_always(
                                    lambda: f"CAMPAIGN_SCENE_LEAD_FAILED: trainer={trainer_id!r} error={error}"
                                )
                            if rotated:
                                decided = True
                                print_always(
                                    lambda: f"CAMPAIGN_SCENE_LEAD: rotated trainer={trainer_id!r} target={lead_index!r}"
                                )
                            elif attempts >= max_attempts:
                                decided = True
                                print_always(
                                    lambda: (
                                        f"CAMPAIGN_SCENE_LEAD: rotated=False trainer={trainer_id!r} "
                                        f"target={lead_index!r} after {attempts} attempts; "
                                        "continuing with the current lead"
                                    )
                                )
                            else:
                                yield None
                                continue
                        last_distance = distance
                    try:
                        step = next(capability_loop)
                    except StopIteration:
                        return
                    yield step
            finally:
                capability_loop.close()

        return run()

    @staticmethod
    def _last_readiness_for_scene():
        return getattr(context, "campaign_readiness_diagnostic", None)

    _TRAINER_PREPARATION_REPEATED_FAILURES = 3

    def _note_trainer_preparation_failure(self, error: BaseException) -> None:
        """Hand off to the battle plan when the same preparation setup failure keeps repeating.

        A failure that is identical (type and message) on consecutive attempts is
        not transient: retrying mounts the same loop and fails the same way.
        """

        signature = (type(error).__name__, str(error)[:120])
        if signature == self._trainer_preparation_failure_signature:
            self._trainer_preparation_failure_count += 1
        else:
            self._trainer_preparation_failure_signature = signature
            self._trainer_preparation_failure_count = 1
        # An objective whose battle may be lost (the intro rival) does not wait for the failure to repeat.
        limit = self._TRAINER_PREPARATION_REPEATED_FAILURES
        # An unknown objective is recorded under a placeholder: ``None == None`` once read as "already handed off" and silently
        # suppressed the hand-off for good.
        objective = self.current_objective_id or "<unknown objective>"
        if (
            self._trainer_preparation_failure_count < limit
            or self._trainer_preparation_setup_failed_objective == objective
        ):
            return
        self._trainer_preparation_force_handoff = True
        self._trainer_preparation_setup_failed_objective = objective
        print_always(
            lambda: (
                "CAMPAIGN_TRAINER_PREPARATION_SETUP_FAILING: "
                f"objective={self.current_objective_id!r} repeats={self._trainer_preparation_failure_count} "
                f"handoff='battle_plan' error={signature[0]}: {signature[1]}"
            )
        )

    def _publish_status_for_execution(self, objective, tactical_goal: Goal | None, intent: str) -> None:
        """Publish status for an execution before its tactical loop is mounted.

        Readiness is evaluated between objective selection and tactical-loop
        mounting. When that observation is deferred, the controller has no
        loop from which to publish status, while the previous capability may
        have left an obsolete GUI projection behind. Keep the projection tied
        to the selected execution so a deferred handoff is truthful without
        granting the execution permission to run.
        """

        # The preparation loop publishes its own concrete target (and clears it at its start). A status boundary
        # while that loop is mounted (every battle end refreshes readiness) must not erase it: with no target, the
        # wild-battle policy reads the next encounters as transit and flees every one, so the loop makes no progress
        # (live run 27: three of four Route 102 encounters fled, with stalls of 3 to 7 minutes).
        if not (self._execution_phase == "PREPARATION" and self._tactical_loop is not None):
            context.campaign_preparation_target = None
        context.campaign_mandatory_battle_objective = (
            getattr(objective, "objective_id", None) if _objective_requires_trainer_battle(objective) else None
        )
        context.campaign_objective_trainer_ids = (
            frozenset(checkpoint.trainer_affordance_id for checkpoint in objective_owned_checkpoints(objective))
            if _objective_requires_trainer_battle(objective)
            else frozenset()
        )

        if objective is None:
            status = CampaignStatus(None, None, intent)
            if self._last_published_campaign_status == status:
                return
            self._last_published_campaign_status = status
            context.campaign_status = status
            self._emit_campaign_snapshot(status)
            diagnostic_print(
                lambda: f"CAMPAIGN_STATUS_BOUNDARY: objective=None target=None intent={intent!r}",
                trace=True,
                prefix="CAMPAIGN_STATUS_BOUNDARY",
            )
            return
        status = CampaignStatus(
            getattr(objective, "description", None) or objective.objective_id,
            _campaign_target_for_execution(objective, tactical_goal),
            intent,
            tactical_goal,
        )
        if self._last_published_campaign_status == status:
            return
        self._last_published_campaign_status = status
        context.campaign_status = status
        self._emit_campaign_snapshot(status)
        diagnostic_print(
            lambda: (
                "CAMPAIGN_STATUS_BOUNDARY: "
                f"objective={status.objective!r} target={status.target!r} intent={status.intent!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_STATUS_BOUNDARY",
        )

    def _emit_campaign_snapshot(self, status: CampaignStatus) -> None:
        """Publish a deduplicated Rich campaign report at a status boundary."""

        runtime = getattr(context, "nuzlocke_runtime", None)
        snapshot = getattr(runtime, "latest_snapshot", None) if runtime is not None else None
        if snapshot is None:
            return
        level_cap = None
        boss = None
        try:
            from modules.nuzlocke.level_cap import assess_level_cap

            assessment = assess_level_cap(runtime_campaign_state().campaign_facts, snapshot.party)
            level_cap = assessment.level_cap
            boss = assessment.active_boss
        except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
            pass
        checkpoint = getattr(context, "campaign_trainer_checkpoint", None)
        trainer_readiness = getattr(context, "campaign_trainer_readiness", None)
        readiness = getattr(context, "campaign_readiness_diagnostic", None)
        trainer_facts = tuple(getattr(context, "campaign_trainer_facts", ()) or ())
        budget = getattr(context, "campaign_preparation_exp_budget", None)
        if budget is None and level_cap is not None:
            try:
                from modules.nuzlocke.trainer_preparation import build_exp_budget
                from modules.pokemon_party import get_party

                # Preparation stores the richer ledger, but ordinary campaign
                # boundaries should still show current cap headroom when the
                # party exposes the required EXP facts. Include a detected
                # unavoidable trainer so the boundary shows the reward that
                # must fit under the active cap even before preparation mounts.
                budget = build_exp_budget(
                    get_party(),
                    target_level=None,
                    level_cap=level_cap,
                    unavoidable_checkpoints=(checkpoint,) if checkpoint is not None else (),
                )
            except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
                budget = None
        key = (
            status,
            level_cap,
            getattr(boss, "boss_id", None),
            repr(budget),
            getattr(checkpoint, "checkpoint_id", None),
            repr(trainer_readiness),
            repr(readiness),
            tuple(getattr(fact, "checkpoint_id", None) for fact in trainer_facts),
            (
                getattr(getattr(snapshot, "player", None), "map_group", None),
                getattr(getattr(snapshot, "player", None), "map_number", None),
                getattr(getattr(snapshot, "player", None), "map_name", None),
            ),
            tuple(
                (
                    getattr(pokemon, "species", None),
                    getattr(pokemon, "level", None),
                    getattr(pokemon, "current_hp", None),
                    getattr(pokemon, "max_hp", None),
                    getattr(pokemon, "status", None),
                )
                for pokemon in getattr(snapshot, "party", ())
            ),
        )
        if key == self._campaign_snapshot_diagnostics_key:
            return
        self._campaign_snapshot_diagnostics_key = key
        print_campaign_snapshot(
            snapshot=snapshot,
            status=status,
            level_cap=level_cap,
            boss=boss,
            exp_budget=budget,
            trainer_checkpoint=checkpoint,
            trainer_facts=trainer_facts,
            trainer_readiness=trainer_readiness,
            readiness=readiness,
        )

    def _active_preparation_level_cap(self):
        """Resolve the hard cap that bounds trainer preparation targets.

        Preparation runs in the campaign controller, so it cannot safely
        infer a cap from the trainer checkpoint or from the party's current
        levels.  The runtime's materialized campaign facts are the authority
        for the active Emerald leader cap.  If that authority is incomplete,
        defer preparation until the next readiness boundary.
        """

        runtime = getattr(context, "nuzlocke_runtime", None)
        if runtime is None:
            return _PREPARATION_LEVEL_CAP_UNAVAILABLE
        try:
            from modules.nuzlocke.level_cap import assess_level_cap
            from modules.pokemon_party import get_party

            rule_config = getattr(runtime, "rule_config", None)
            if rule_config is None:
                return _PREPARATION_LEVEL_CAP_UNAVAILABLE
            if not rule_config.is_enabled(CampaignRuleId.LEVEL_CAP):
                return None

            assessment = assess_level_cap(runtime_campaign_state().campaign_facts, get_party())
            if assessment.status is not FactStatus.KNOWN:
                return _PREPARATION_LEVEL_CAP_UNAVAILABLE
            return assessment.level_cap
        except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
            return _PREPARATION_LEVEL_CAP_UNAVAILABLE

    def _trainer_preparation_parameters(
        self,
        readiness,
        *,
        level_cap=_PREPARATION_LEVEL_CAP_UNSET,
    ) -> tuple[Any, int] | None:
        """Return the ROM map and bounded target for a known trainer.

        A preparation request is only valid when the checkpoint is explicit.
        Unknown trainers must continue through the existing conservative
        battle policy instead of inventing an opponent roster or a training
        destination.
        """

        checkpoint = getattr(readiness, "trainer_checkpoint", None)
        party = tuple(getattr(checkpoint, "party", ()) or ()) if checkpoint is not None else ()
        training_map = getattr(checkpoint, "map_id", None) if checkpoint is not None else None
        levels = tuple(int(getattr(member, "level")) for member in party if getattr(member, "level", None) is not None)
        if training_map is None or not levels:
            return None
        if level_cap is _PREPARATION_LEVEL_CAP_UNSET:
            level_cap = self._active_preparation_level_cap()
        if level_cap is _PREPARATION_LEVEL_CAP_UNAVAILABLE:
            return None
        target_level = max(levels)
        if level_cap is not None:
            target_level = min(target_level, level_cap)
        return training_map, target_level

    def _terminal(self, execution: CampaignExecutionResult, status: CampaignControllerStatus) -> None:
        """Clear active execution and publish a terminal controller status."""

        diagnostic_print(
            lambda: (
                "CAMPAIGN_TACTICAL_LOOP_INVALIDATED: "
                f"controller_id={id(self)!r} loop_id={id(self._tactical_loop) if self._tactical_loop else None!r} "
                f"old_objective={self._tactical_loop_objective_id!r} new_objective=None reason='terminal'"
            ),
            trace=True,
        )
        self.current_objective_id = None
        self.current_tactical_goal = None
        self._tactical_loop = None
        self._execution_phase = "TERMINAL"
        if status is CampaignControllerStatus.RUN_LOST:
            self._recovery_status = "RUN_LOST"
        self._pending_readiness_objective_id = None
        self._readiness_recheck_pending = False
        self.last_execution = execution
        self.status = status
        self.transition_reason = execution.reason
        # Normal log, not trace: a controller that ends here every few frames (Emerald round 13a, Route 116: a fresh mode every 4 frames, no
        # reason in the log) is otherwise invisible. The console's repeat collapsing keeps a loop of these to one line and a count.
        print_always(
            lambda: (
                "CAMPAIGN_CONTROLLER_TERMINAL: "
                f"status={status.value!r} reason={execution.reason!r} objective={getattr(execution.objective, 'objective_id', None)!r}"
            )
        )
        diagnostic_print(
            lambda: (
                "CAMPAIGN_STATUS_TRANSITION: "
                f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                f"status={status.value!r} reason={execution.reason!r} terminal=True"
            ),
            trace=True,
        )

    def _emit_campaign_task_diagnostics(self, observed_state: CampaignState, selection: ObjectiveSelection) -> None:
        """Emit one panel for each semantic frontier, not each state change."""

        try:
            completed, available = campaign_frontier_summary(
                observed_state,
                executable_objective_ids=getattr(selection, "frontier_objective_ids", None) or None,
            )
        except (AttributeError, RuntimeError, TypeError, ValueError):
            # Custom controller embeddings may intentionally expose only the
            # facts needed by their selector. Diagnostics must not turn that
            # compatibility seam into a campaign refresh failure.
            return
        key = (
            completed,
            available,
            getattr(selection.objective, "objective_id", None),
            selection.status.value,
            selection.reason,
            repr(getattr(selection, "selection_diagnostics", ())),
            repr(getattr(selection, "encounter_portfolio", ())),
        )
        selected_id = selection.objective.objective_id if selection.objective else None
        restock_detail = campaign_restock_item_summary(observed_state, selected_id)
        key += (restock_detail,)
        if key == self._campaign_task_diagnostics_key:
            return
        # A tactical controller can be remounted during a readiness handoff.
        # Keep the human-facing frontier panel session-scoped so remounting
        # the same campaign does not redraw an identical frontier. When no
        # runtime is installed (as in lightweight embeddings), retain the
        # controller-local behavior so separate test/custom sessions remain
        # independent.
        runtime = getattr(context, "nuzlocke_runtime", None)
        session_key = id(runtime) if runtime is not None else id(self)
        session_frontier_key = (session_key, key)
        if session_frontier_key == getattr(context, "campaign_frontier_diagnostics_key", None):
            self._campaign_task_diagnostics_key = key
            return
        self._campaign_task_diagnostics_key = key
        context.campaign_frontier_diagnostics_key = session_frontier_key
        print_campaign_frontier(
            completed,
            available,
            selected=selected_id,
            status=selection.status.value,
            reason=selection.reason,
            selected_detail=restock_detail,
            decision_details=getattr(selection, "selection_diagnostics", ()),
            encounter_portfolio=getattr(selection, "encounter_portfolio", ()),
        )

        # Keep the machine-readable diagnostic stream opt-in. The Rich
        # frontier above is the normal human-facing campaign report; detailed
        # task discovery remains debug-only because it can perform route and
        # encounter analysis.
        if not context.debug:
            return
        diagnostic_print(
            lambda: (
                "CAMPAIGN_OBJECTIVE_FRONTIER: "
                f"completed={tuple(format_campaign_objective_id(item) for item in completed)!r} "
                f"available={tuple(format_campaign_objective_id(item) for item in available)!r} "
                f"selected={format_campaign_objective_id(selection.objective.objective_id) if selection.objective else None!r} "
                f"status={selection.status.value!r} reason={selection.reason!r}"
            ),
            trace=False,
        )
        # Detailed rows perform route and encounter analysis. Keep those
        # expensive diagnostics opt-in while leaving the concise frontier
        # visible in ordinary debug console output.
        if not getattr(context, "debug_trace", False):
            return
        diagnostic_print(
            lambda: "CAMPAIGN_TASK_DISCOVERY: "
            + json.dumps(
                {
                    "tasks": campaign_task_diagnostics(observed_state),
                    "selected": selection.objective.objective_id if selection.objective else None,
                    "selection_status": selection.status.value,
                    "selection_reason": selection.reason,
                    "decision_details": getattr(selection, "selection_diagnostics", ()),
                },
                sort_keys=True,
                default=str,
            ),
            trace=True,
            prefix="CAMPAIGN_TASK_DISCOVERY",
        )

    def _stabilize_campaign_facts(self, state: CampaignState) -> CampaignState:
        """Retain confirmed story milestones across transient ROM reads."""

        if not hasattr(state, "campaign_lifecycle") or not hasattr(state, "campaign_facts"):
            # Lightweight controller embeddings may provide only the facts
            # needed by a custom selector. Preserve that compatibility seam.
            return state
        if state.campaign_lifecycle is CampaignObservationLifecycle.FRESH_START:
            self._confirmed_campaign_facts.clear()
            self._pending_campaign_fact_confirmations.clear()
            self._confirmed_campaign_session_id = None

        session_id = getattr(state, "session_id", None)
        if session_id is not None:
            if self._confirmed_campaign_session_id is not None and session_id != self._confirmed_campaign_session_id:
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_FACT_HIGH_WATER_RESET: "
                        f"old_session={self._confirmed_campaign_session_id!r} "
                        f"new_session={session_id!r} reason='observed session changed'"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_FACT_HIGH_WATER_RESET",
                )
                self._confirmed_campaign_facts.clear()
                self._pending_campaign_fact_confirmations.clear()
            self._confirmed_campaign_session_id = session_id

        facts = state.campaign_facts
        newly_confirmed = set()
        monotonic_facts, confirmation_facts, _prerequisites = _campaign_fact_tables()
        for name in monotonic_facts:
            fact = getattr(facts, name, Fact.unavailable())
            if fact.status is not FactStatus.KNOWN or fact.value is not True:
                self._pending_campaign_fact_confirmations.pop(name, None)
                continue
            if not self._campaign_fact_observation_is_coherent(name, facts):
                self._pending_campaign_fact_confirmations.pop(name, None)
                diagnostic_print(
                    lambda name=name: (
                        "CAMPAIGN_FACT_CONFIRMATION_DEFERRED: "
                        f"fact={name!r} reason='causal prerequisite not confirmed'"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_FACT_CONFIRMATION_DEFERRED",
                )
                continue
            if name in self._confirmed_campaign_facts:
                continue
            observations = self._pending_campaign_fact_confirmations.get(name, 0) + 1
            required_observations = _CAMPAIGN_FACT_CONFIRMATION_OBSERVATIONS if name in confirmation_facts else 1
            if observations >= required_observations:
                newly_confirmed.add(name)
                self._pending_campaign_fact_confirmations.pop(name, None)
            else:
                self._pending_campaign_fact_confirmations[name] = observations
                diagnostic_print(
                    lambda name=name, observations=observations, required_observations=required_observations: (
                        "CAMPAIGN_FACT_CONFIRMATION_PENDING: "
                        f"fact={name!r} observations={observations!r}/{required_observations!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_FACT_CONFIRMATION_PENDING",
                )
        self._confirmed_campaign_facts.update(newly_confirmed)
        retained = {
            name
            for name in self._confirmed_campaign_facts
            if getattr(facts, name, Fact.unavailable()).value is not True
        }
        suppressed = {
            name
            for name in monotonic_facts
            if (
                (fact := getattr(facts, name, Fact.unavailable())).status is FactStatus.KNOWN
                and fact.value is True
                and name not in self._confirmed_campaign_facts
                and name in confirmation_facts
            )
        }
        if not retained and not suppressed:
            return state

        diagnostic_print(
            lambda: (
                "CAMPAIGN_FACT_STABILIZED: "
                f"retained={tuple(sorted(retained))!r} "
                f"suppressed={tuple(sorted(suppressed))!r} "
                f"lifecycle={getattr(state.campaign_lifecycle, 'value', state.campaign_lifecycle)!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_FACT_STABILIZED",
        )
        return replace(
            state,
            campaign_facts=replace(
                facts,
                **{
                    **{name: Fact.known(True) for name in retained},
                    **{name: Fact.unknown() for name in suppressed},
                },
            ),
        )

    def _campaign_fact_observation_is_coherent(self, name: str, facts) -> bool:
        """Reject a later true fact until its causal story is also present."""

        return all(
            (
                prerequisite in self._confirmed_campaign_facts
                or (
                    (fact := getattr(facts, prerequisite, Fact.unavailable())).status is FactStatus.KNOWN
                    and fact.value is True
                )
            )
            for prerequisite in _campaign_fact_tables()[2].get(name, ())
        )

    def _note_readiness_evaluated(self, evaluated) -> None:
        """A readiness evaluation that finished (not pending) has now seen every battle that ended before it."""

        try:
            pending = _readiness_calculation_pending(evaluated)
        except (AttributeError, TypeError, ValueError):
            pending = True
        if not pending:
            self._readiness_epoch = self._battle_epoch

    def request_readiness_recheck(self, reason: str) -> None:
        """Require the next campaign refresh to observe readiness afresh.

        Battle completion can change HP and encounter legality without
        changing the cheap scheduler context. Keep that explicit event
        boundary separate from ordinary movement so a stale readiness result
        cannot authorize the next tactical step.
        """

        if reason == "battle_ended":
            self._battle_epoch += 1
        self._refresh_required = True
        self._refresh_required_reason = reason
        self._reset_encounter_stage_retry(reason)
        scheduler = getattr(self._readiness_provider, "__self__", None)
        invalidate = getattr(scheduler, "invalidate", None)
        if callable(invalidate):
            invalidate(reason)
        if (
            self._execution_phase == "CAMPAIGN"
            and self.current_objective_id is not None
            and self.last_selection is not None
            and self.last_selection.status is ObjectiveStatus.READY
            and self.last_selection.objective is not None
            and self.last_selection.objective.objective_id == self.current_objective_id
        ):
            self._readiness_recheck_pending = True
            self._pending_readiness_objective_id = self.current_objective_id
        diagnostic_print(
            lambda: (
                "CAMPAIGN_READINESS_RECHECK: "
                f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                f"reason={reason!r} objective={self.current_objective_id!r} "
                f"pending={self._readiness_recheck_pending!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_READINESS_RECHECK:",
        )

    def request_recovery_after_wild_battle(self, reason: str = "wild_battle_resource_boundary") -> None:
        """Retain recovery ownership after a low-health wild battle.

        The battle planner owns the active battle, but it cannot mount an
        overworld recovery route until the battle has returned control to the
        campaign controller.  This marker bridges that boundary and turns a
        pending recovery calculation into a hard handoff for the current
        preparation/encounter route.
        """

        self._wild_battle_recovery_pending = True
        self.request_readiness_recheck(reason)
        diagnostic_print(
            lambda: (
                "CAMPAIGN_WILD_BATTLE_RECOVERY_HANDOFF: "
                f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                f"reason={reason!r} objective={self.current_objective_id!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_WILD_BATTLE_RECOVERY_HANDOFF",
        )

    def request_refresh(self, reason: str) -> None:
        """Require the campaign envelope to be rebuilt at the next step.

        This is for cheap lifecycle boundaries that do not necessarily alter
        readiness data (for example, a map transition or a capability
        finishing).  Readiness-changing events should use
        :meth:`request_readiness_recheck` so the scheduler is invalidated as
        well.
        """

        self._refresh_required = True
        self._refresh_required_reason = reason
        self._reset_encounter_stage_retry(reason)
        diagnostic_print(
            lambda: (
                "CAMPAIGN_REFRESH_REQUEST: "
                f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                f"reason={reason!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_REFRESH_REQUEST",
        )

    def _reset_encounter_stage_retry(self, reason: str | None = None) -> None:
        """Clear blocked-stage backoff after an explicit lifecycle boundary."""

        if self._encounter_stage_retry_delay or self._encounter_stage_retry_failures:
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_ENCOUNTER_STAGE_RETRY_RESET: "
                    f"controller_id={id(self)!r} reason={reason!r} "
                    f"previous_failures={self._encounter_stage_retry_failures!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_ENCOUNTER_STAGE_RETRY_RESET",
            )
        self._encounter_stage_retry_signature = None
        self._encounter_stage_retry_failures = 0
        self._encounter_stage_retry_delay = 0

    def _close_tactical_loop(self, reason: str) -> None:
        """Close a discarded tactical owner before clearing its reference.

        AgentControlLoop owns a single-flight navigation request. Dropping the
        generator is usually enough under CPython, but it does not make the
        ownership boundary explicit and can leave a background search running
        while Campaign Progression is waiting at a blocked stage. Close the
        loop before publishing the idle boundary so its ``finally`` block can
        release held input and cancel that worker deterministically.
        """

        loop = self._tactical_loop
        loop_id = id(loop) if loop is not None else None
        self._tactical_loop = None
        self._tactical_loop_objective_id = None
        if loop is None:
            return
        close = getattr(loop, "close", None)
        if callable(close):
            try:
                close()
            except Exception as error:
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TACTICAL_LOOP_CLOSE_FAILURE: "
                        f"controller_id={id(self)!r} loop_id={loop_id!r} reason={reason!r} "
                        f"exception_type={type(error).__name__!r} exception={error!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TACTICAL_LOOP_CLOSE_FAILURE",
                )
        # Closing a tactical owner is an input ownership boundary: whatever it was holding (a movement batch's direction, the run button)
        # must not carry into the next owner. The loop's own teardown releases a batch; this covers an owner that has no such teardown.
        reset_held_buttons = getattr(getattr(context, "emulator", None), "reset_held_buttons", None)
        if callable(reset_held_buttons):
            try:
                reset_held_buttons()
            except Exception:
                pass
        diagnostic_print(
            lambda: (
                "CAMPAIGN_TACTICAL_LOOP_CLOSED: " f"controller_id={id(self)!r} loop_id={loop_id!r} reason={reason!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_TACTICAL_LOOP_CLOSED",
        )

    def _encounter_stage_retry_waiting(self) -> bool:
        """Consume one blocked-stage backoff tick without refreshing."""

        if (
            self._encounter_stage_retry_delay <= 0
            or self._execution_phase == "RECOVERY_WAIT"
            or self._refresh_required_reason != "encounter_stage_blocked_retry"
        ):
            return False
        self._encounter_stage_retry_delay -= 1
        diagnostic_print(
            lambda: (
                "CAMPAIGN_ENCOUNTER_STAGE_RETRY_WAIT: "
                f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                f"remaining={self._encounter_stage_retry_delay!r} "
                f"failures={self._encounter_stage_retry_failures!r} input_emitted=False"
            ),
            trace=True,
            prefix="CAMPAIGN_ENCOUNTER_STAGE_RETRY_WAIT",
        )
        return True

    def _navigation_transition_owned(self) -> bool:
        """Return whether the mounted tactical owner still owns a warp.

        Most campaign capabilities expose an outer generator, while the
        actual navigation loop is suspended inside that generator. Check a
        directly mounted test/adapter loop first, then use the active loop
        marker maintained by ``AgentControlLoop.run`` for the nested case.
        Missing probes are treated as false so custom tactical iterators keep
        their existing behavior.
        """

        if self._tactical_loop is None:
            return False
        if _navigation_transition_probe(self._tactical_loop):
            return True
        active_loop = getattr(context, "active_agent_control_loop", None)
        return _navigation_transition_probe(active_loop) if active_loop is not None else False

    def refresh(self) -> CampaignControllerState:
        """Rebuild state, select, adapt, and mount work if needed.

        A planning pass that needs a route table still being built (``PlanningRoutePending``) is abandoned whole: the refresh stays required
        with the reason it was serving and ``planning_held`` is set, so ``step`` idles (no input, no tactical step) and the same refresh runs
        again on a later frame. The bot does nothing in between, so the pass then reads the state the game settled into on its own (a step
        already in progress finishing, facts read after a load or a battle), never one the bot moved.
        """

        self.planning_held = False
        try:
            return self._refresh_impl()
        except PlanningRoutePending as pending:
            self.planning_held = True
            self._refresh_required = True
            if getattr(self, "_planning_hold_reported", None) is None:
                self._planning_hold_reported = getattr(context, "frame", None)
                # Idle means idle: a walking loop holds its direction button across frames, and while nothing steps the loop the game
                # would keep walking it. The buttons come back when the hold ends, if the same loop is still mounted.
                emulator = getattr(context, "emulator", None)
                held = emulator.reset_held_buttons() if emulator is not None else 0
                self._planning_hold_buttons = (self._tactical_loop, held)
                print_always(
                    lambda: (
                        "CAMPAIGN_PLANNING_HELD: "
                        f"frame={getattr(context, 'frame', None)!r} objective={self.current_objective_id!r} "
                        f"refresh_reason={self._refresh_required_reason!r} reason={str(pending)!r}"
                    )
                )
            return self.state

    def _refresh_impl(self) -> CampaignControllerState:
        if self._navigation_transition_owned():
            # A map/door transition is already owned by the mounted tactical
            # loop. Do not ask campaign readiness to inspect the transient
            # map-loading frame: it can report OVERWORLD_UNAVAILABLE and
            # otherwise tear down the very loop that must settle the warp.
            self._refresh_required = True
            self._refresh_required_reason = "navigation_transition_settling"
            self.status = CampaignControllerStatus.READY
            self.transition_reason = "navigation transition settling; preserving tactical loop"
            self._publish_campaign_status("Settling navigation transition")
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_NAVIGATION_TRANSITION_OWNERSHIP: "
                    f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                    f"objective={self.current_objective_id!r} "
                    f"execution_phase={self._execution_phase!r} "
                    "action='preserve_tactical_loop'"
                ),
                trace=True,
                prefix="CAMPAIGN_NAVIGATION_TRANSITION_OWNERSHIP",
            )
            return self.state
        observed_state = self._stabilize_campaign_facts(self._state_provider())
        try:
            self._progress_signature = campaign_progress_signature(observed_state)
        except Exception:  # a signature is only for unblocking; a partial or fake state must not stop planning
            self._progress_signature = None
        pending_completed_objective = self._completed_capability_objective
        if pending_completed_objective is not None:
            completion = pending_completed_objective.completion.evaluate(observed_state)
            if completion.status is not FactStatus.KNOWN or completion.value is not True:
                # The capability already returned on an authoritative
                # completion observation. Wait for the campaign state facade
                # to publish the same fact before asking the selector to mount
                # another generator; otherwise a one-frame stale projection
                # replays the completed encounter route indefinitely.
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_COMPLETION_WAIT: "
                        f"controller_id={id(self)!r} "
                        f"objective={pending_completed_objective.objective_id!r} "
                        f"completion_status={completion.status.value!r} "
                        f"completion_value={completion.value!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_COMPLETION_WAIT",
                )
                self._close_tactical_loop("completion_projection_pending")
                self._refresh_required = True
                self._refresh_required_reason = "completion_projection_pending"
                self.status = CampaignControllerStatus.READY
                self.transition_reason = "capability completed; awaiting authoritative campaign projection"
                return self.state
            if (
                getattr(context, "campaign_capability_completion_latch", None)
                == pending_completed_objective.objective_id
            ):
                context.campaign_capability_completion_latch = None
            self._completed_capability_objective = None
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_COMPLETED_OWNERSHIP_RELEASE: "
                    f"controller_id={id(self)!r} "
                    f"objective={pending_completed_objective.objective_id!r} "
                    f"completion_status={completion.status.value!r} "
                    f"completion_value={completion.value!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_COMPLETED_OWNERSHIP_RELEASE",
            )
            # Release directly from the completion fence. The ordinary
            # ownership probe below assumes the last execution still has the
            # exact objective identity that was mounted; after a battle/script
            # boundary that assumption can be false even though the fence's
            # own completion predicate is authoritative.
            self.last_selection = None
            self.last_execution = None
            self.current_objective_id = None
            self.current_tactical_goal = None
            self._readiness_recheck_pending = False
            self._pending_readiness_objective_id = None
        completed_capability = (
            self.last_selection
            if self._tactical_loop is None
            and self._execution_phase == "CAMPAIGN"
            and self.last_selection is not None
            and self.last_selection.objective is not None
            and self.last_selection.objective.task_kind != "safety"
            and self.last_execution is not None
            and self.last_execution.capability is not None
            and self.current_objective_id == self.last_selection.objective.objective_id
            else None
        )
        if completed_capability is not None:
            completion = completed_capability.objective.completion.evaluate(observed_state)
            if completion.status is FactStatus.KNOWN and completion.value is True:
                # A capability can finish between controller calls. Release
                # the completed selection before asking the planner for the
                # next frontier; otherwise readiness ownership and the mode's
                # planning cache can both hand the completed objective back to
                # the execution adapter for one more remount.
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_COMPLETED_OWNERSHIP_RELEASE: "
                        f"controller_id={id(self)!r} "
                        f"objective={completed_capability.objective.objective_id!r} "
                        f"completion_status={completion.status.value!r} "
                        f"completion_value={completion.value!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_COMPLETED_OWNERSHIP_RELEASE",
                )
                self.last_selection = None
                self.last_execution = None
                self.current_objective_id = None
                self.current_tactical_goal = None
                self._readiness_recheck_pending = False
                self._pending_readiness_objective_id = None
        active_safety = (
            self.last_selection
            if self.last_selection is not None
            and self.last_selection.objective is not None
            and self.last_selection.objective.task_kind == "safety"
            and self.current_objective_id == self.last_selection.objective.objective_id
            else None
        )
        if active_safety is not None:
            completion = active_safety.objective.completion.evaluate(observed_state)
            # A safety capability can restore its resource before the ROM has
            # released the interaction that performed that work.  For
            # example, Emerald restores the party during the nurse's healing
            # script and displays the closing messages afterward.  Keep the
            # mounted generator authoritative until it returns; otherwise a
            # parent campaign objective can replace it while its final input
            # prompt is still active.
            safety_loop_active = self._tactical_loop is not None
            if completion.is_known and completion.value is True and not safety_loop_active:
                # A terminal safety objective releases ownership.  The saved
                # parent is deliberately left for the normal selector so it
                # is resumed using the current campaign facts.
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_SAFETY_TERMINAL: "
                        f"controller_id={id(self)!r} objective={active_safety.objective.objective_id!r} "
                        f"status='complete' interrupted_objective={self.interrupted_objective_id!r}"
                    ),
                    trace=True,
                )
                self.current_objective_id = None
                self.current_tactical_goal = None
                self._tactical_loop = None
                self._tactical_loop_objective_id = None
                self.last_selection = None
                self.interrupted_objective_id = None
                selection = self._selector(observed_state)
            else:
                # Safety ownership is an execution invariant, not a planner
                # preference: an incomplete interrupting objective, or a
                # completed objective with a still-running capability, cannot
                # be replaced merely because its parent remains incomplete.
                selection = active_safety
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_SAFETY_OWNERSHIP: "
                        f"controller_id={id(self)!r} objective={selection.objective.objective_id!r} "
                        f"completion_status={completion.status!r} "
                        f"completion_value={completion.value!r} "
                        f"loop_active={safety_loop_active!r} "
                        f"interrupted_objective={self.interrupted_objective_id!r}"
                    ),
                    trace=True,
                )
        else:
            selection = self._selector(observed_state)

        # A recovery route calculation owns the campaign boundary while its
        # worker is in flight. Keep polling the same objective instead of
        # allowing encounter selection to mount a new navigation loop while
        # the party may still require healing.
        if (
            self._execution_phase == "RECOVERY_WAIT"
            and self.last_selection is not None
            and self.last_selection.objective is not None
            and self.current_objective_id == self.last_selection.objective.objective_id
            and self.last_execution is not None
        ):
            if selection.objective is None or selection.objective.objective_id != self.current_objective_id:
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RECOVERY_WAIT_OWNERSHIP: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        f"retained={self.current_objective_id!r} "
                        f"planner_selected={getattr(getattr(selection, 'objective', None), 'objective_id', None)!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_RECOVERY_WAIT_OWNERSHIP",
                )
                selection = self.last_selection

        # A live restock capability owns the entire Mart transaction, including
        # purchase confirmations and the clerk's exit dialogue.  Inventory
        # facts can become sufficient as soon as the first items are written,
        # so the planner may select an encounter while the generator still has
        # to close the menu.  Retaining the selection here protects the
        # generator before any readiness or tactical handoff can replace it.
        mounted_restock = (
            self.last_selection
            if self._execution_phase == "CAMPAIGN"
            and self._tactical_loop is not None
            and self._tactical_loop_objective_id in _RESTOCK_OBJECTIVE_IDS
            and self.current_objective_id == self._tactical_loop_objective_id
            and self.last_selection is not None
            and self.last_selection.status is ObjectiveStatus.READY
            and self.last_selection.objective is not None
            and self.last_selection.objective.objective_id == self._tactical_loop_objective_id
            and self.last_execution is not None
            and self.last_execution.capability is not None
            else None
        )
        transactional_restock = (
            self.last_selection
            if _restock_transaction_is_active()
            and getattr(context, "campaign_restock_phase", None) not in {"recovery_active"}
            and self.last_selection is not None
            and self.last_selection.status is ObjectiveStatus.READY
            and self.last_selection.objective is not None
            and self.last_selection.objective.objective_id in _RESTOCK_OBJECTIVE_IDS
            and self.last_execution is not None
            and self.last_execution.capability is not None
            else None
        )
        if transactional_restock is not None and (
            selection.objective is None
            or selection.objective.objective_id != transactional_restock.objective.objective_id
        ):
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_RESTOCK_TRANSACTION_OWNERSHIP: "
                    f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                    f"phase={getattr(context, 'campaign_restock_phase', None)!r} "
                    f"retained={transactional_restock.objective.objective_id!r} "
                    f"planner_selected={getattr(getattr(selection, 'objective', None), 'objective_id', None)!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_RESTOCK_TRANSACTION_OWNERSHIP",
            )
            selection = transactional_restock
        selected_objective = getattr(selection, "objective", None)
        if (
            mounted_restock is not None
            and (
                selected_objective is None or selected_objective.objective_id != mounted_restock.objective.objective_id
            )
            and (selected_objective is None or selected_objective.task_kind != "safety")
        ):
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_RESTOCK_OWNERSHIP: "
                    f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                    f"retained={mounted_restock.objective.objective_id!r} "
                    f"planner_selected={getattr(selected_objective, 'objective_id', None)!r} "
                    "reason='mounted_restock_transaction_incomplete'"
                ),
                trace=True,
                prefix="CAMPAIGN_RESTOCK_OWNERSHIP",
            )
            selection = mounted_restock

        # A deferred readiness observation has not mounted a tactical loop,
        # so the normal active-loop ownership guard below cannot protect its
        # objective. A battle/script transition can nevertheless make the
        # planner report an earlier task for one frame. Keep the objective
        # that owns the pending recheck while it is still incomplete and
        # safe; otherwise a cached RECOVER result could be applied to the
        # transiently selected task instead of to the task that produced the
        # observation.
        pending_readiness_objective = (
            self.last_selection.objective
            if self._readiness_recheck_pending
            and self._pending_readiness_objective_id is not None
            and self.last_selection is not None
            and self.last_selection.status is ObjectiveStatus.READY
            and self.last_selection.objective is not None
            and self.last_selection.objective.objective_id == self._pending_readiness_objective_id
            and self.last_execution is not None
            and self.last_execution.objective is not None
            and self.last_execution.objective.objective_id == self._pending_readiness_objective_id
            else None
        )
        if pending_readiness_objective is not None:
            pending_completion = pending_readiness_objective.completion.evaluate(observed_state)
            pending_failure = (
                pending_readiness_objective.failure.evaluate(observed_state)
                if pending_readiness_objective.failure is not None
                else None
            )
            pending_prerequisites_safe = all(
                prerequisite.evaluate(observed_state).value is not False
                for prerequisite in pending_readiness_objective.prerequisites
            )
            pending_completion_value = getattr(pending_completion, "value", None)
            pending_safe = (
                pending_completion_value is not True
                and (pending_failure is None or pending_failure.value is not True)
                and pending_prerequisites_safe
            )
            if (
                selection.objective is None
                or selection.objective.objective_id != pending_readiness_objective.objective_id
            ):
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_READINESS_OWNERSHIP_CHECK: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        f"pending={pending_readiness_objective.objective_id!r} "
                        f"planner_selected={getattr(selection.objective, 'objective_id', None)!r} "
                        f"completion_status={getattr(getattr(pending_completion, 'status', None), 'value', None)!r} "
                        f"completion_value={pending_completion_value!r} "
                        f"prerequisites_safe={pending_prerequisites_safe!r} "
                        f"failure_safe={pending_failure is None or pending_failure.value is not True!r} "
                        f"pending_safe={pending_safe!r}"
                    ),
                    trace=True,
                )
                if pending_safe:
                    selection = self.last_selection
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_READINESS_OWNERSHIP: "
                            f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                            f"retained={pending_readiness_objective.objective_id!r} "
                            f"planner_selected={getattr(selection.objective, 'objective_id', None)!r} "
                            "reason='deferred_readiness_recheck'"
                        ),
                        trace=True,
                    )
                else:
                    self._readiness_recheck_pending = False
                    self._pending_readiness_objective_id = None

        # Keep ownership of an already-mounted objective across transient
        # battle/script observations.  The planner is intentionally rebuilt
        # from ROM-backed facts on every frame, but a battle-start/return
        # boundary can briefly expose an older or incomplete campaign view.
        # Replacing a live capability at that point discards its generator
        # position; preparation then starts over at its map-level handoff.
        #
        # This is deliberately narrower than making the planner sticky: an
        # active objective may be retained only while it is still incomplete,
        # has no known failure, and none of its prerequisites is known false.
        # A genuine save reset or story regression therefore still releases
        # the old objective for normal ROM-fact selection.
        active_objective = (
            self.last_selection.objective
            if (
                self._tactical_loop is not None
                or (
                    # Observation-driven capabilities can return at a ROM
                    # script boundary before their authoritative completion
                    # fact is visible to the controller.  Keep that
                    # capability's objective as the owner for the remount;
                    # otherwise optional encounter selection can replace a
                    # live story scene while its dialogue or tutorial battle
                    # is still queued (the Petalburg Norman/Wally boundary).
                    self._refresh_required_reason in {"capability_boundary", "battle_ended"}
                    and self.last_execution is not None
                    and self.last_execution.capability is not None
                )
            )
            and self.current_objective_id is not None
            and self.last_selection is not None
            and self.last_selection.status is ObjectiveStatus.READY
            and self.last_selection.objective is not None
            and self.last_selection.objective.objective_id == self.current_objective_id
            else None
        )
        if active_objective is not None and selection.objective is not None:
            active_completion = active_objective.completion.evaluate(observed_state)
            active_failure = (
                active_objective.failure.evaluate(observed_state) if active_objective.failure is not None else None
            )
            prerequisites_safe = all(
                prerequisite.evaluate(observed_state).value is not False
                for prerequisite in active_objective.prerequisites
            )
            failure_safe = active_failure is None or active_failure.value is not True
            spatial_observation_coherent = _spatial_observation_is_coherent(observed_state)
            if selection.objective.objective_id != active_objective.objective_id:
                retention_order_allows = _retention_order_allows(
                    active_objective.objective_id,
                    selection.objective.objective_id,
                )
                if (
                    selection.objective.objective_id in _RESTOCK_OBJECTIVE_IDS
                    and _story_progression_owns_restock_boundary(
                        active_objective,
                        refresh_reason=self._refresh_required_reason,
                    )
                ):
                    retention_order_allows = True
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_STORY_OWNERSHIP: "
                            f"active={active_objective.objective_id!r} "
                            f"planner_selected={selection.objective.objective_id!r} "
                            f"refresh_reason={self._refresh_required_reason!r} "
                            "reason='active story boundary retains ownership over restock'"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_STORY_OWNERSHIP",
                    )
                if retention_order_allows and active_objective.objective_id in _RESTOCK_OBJECTIVE_IDS:
                    from .campaign_objectives import _restock_is_deferred_on_current_map

                    if _restock_is_deferred_on_current_map(observed_state, active_objective.objective_id):
                        # The restock gave itself up on this map (no fundable trainer, no payout), and the planner dropped it. An unaffordable
                        # restock is never complete, so retaining it as the active objective would remount it at every capability boundary:
                        # supervised run 143050 did that 7,608 times in 15,000 frames until the no-progress watchdog stopped the run.
                        retention_order_allows = False
                        diagnostic_print(
                            lambda: (
                                "CAMPAIGN_OBJECTIVE_OWNERSHIP: "
                                f"released={active_objective.objective_id!r} planner_selected={selection.objective.objective_id!r} "
                                "reason='restock deferred on this map'"
                            ),
                            trace=True,
                            prefix="CAMPAIGN_OBJECTIVE_OWNERSHIP",
                        )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_OBJECTIVE_OWNERSHIP_CHECK: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        f"active={active_objective.objective_id!r} "
                        f"planner_selected={selection.objective.objective_id!r} "
                        f"completion_status={active_completion.status.value!r} "
                        f"completion_value={active_completion.value!r} "
                        f"prerequisites_safe={prerequisites_safe!r} "
                        f"failure_safe={failure_safe!r} "
                        f"spatial_observation_coherent={spatial_observation_coherent!r} "
                        f"retention_order_allows={retention_order_allows!r}"
                    ),
                    trace=True,
                )
            else:
                retention_order_allows = False
            if (
                selection.objective.objective_id != active_objective.objective_id
                and retention_order_allows
                and (
                    active_completion.status is not FactStatus.KNOWN
                    or (
                        active_completion.status is FactStatus.KNOWN
                        and active_completion.value is False
                        and (prerequisites_safe or not spatial_observation_coherent)
                        and failure_safe
                    )
                    or (
                        # Emerald can publish an objective's completion fact
                        # while its capability is still consuming the final
                        # script/dialogue sequence. Keep that capability's
                        # ownership until its generator returns; otherwise a
                        # downstream objective can be selected and readiness
                        # can defer before the old loop is replaced, leaving
                        # the controller with mismatched selected/mounted
                        # objectives. Explicit restocking remains an
                        # interrupt and may pre-empt a completed capability.
                        active_completion.status is FactStatus.KNOWN
                        and active_completion.value is True
                        and self.last_execution is not None
                        and self.last_execution.capability is not None
                        and (
                            selection.objective.objective_id != "restock_pokeballs"
                            or active_objective.objective_id == "restock_recovery_items"
                        )
                    )
                )
            ):
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_OBJECTIVE_OWNERSHIP: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        f"retained={active_objective.objective_id!r} "
                        f"planner_selected={selection.objective.objective_id!r} "
                        f"completion_status={active_completion.status.value!r} "
                        f"completion_value={active_completion.value!r} "
                        f"prerequisites_safe={prerequisites_safe!r} "
                        f"spatial_observation_coherent={spatial_observation_coherent!r} "
                        f"failure_safe={failure_safe!r} reason='transient_observation_boundary'"
                    ),
                    trace=True,
                )
                selection = self.last_selection
        previous_id = (
            self.last_selection.objective.objective_id
            if self.last_selection and self.last_selection.objective
            else None
        )
        selected_id = selection.objective.objective_id if selection.objective else None
        if selected_id in _RESTOCK_OBJECTIVE_IDS and previous_id not in _RESTOCK_OBJECTIVE_IDS:
            context.campaign_restock_parent_objective_id = previous_id
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_RESTOCK_TRANSACTION: "
                    f"phase='planned' owner={selected_id!r} parent_objective={previous_id!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_RESTOCK_TRANSACTION",
            )
        diagnostic_print(
            lambda: (
                "CAMPAIGN_SELECTION_HANDOFF: "
                f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                f"selected_objective={selected_id!r} status={selection.status.value!r} "
                f"previous_objective={previous_id!r} changed={selected_id != previous_id!r} "
                f"map={getattr(getattr(observed_state, 'raw_map', None), 'value', None)!r} "
                f"facts={getattr(observed_state, 'campaign_facts', None)!r}"
            ),
            trace=True,
        )
        self._emit_campaign_task_diagnostics(observed_state, selection)
        trace = getattr(context, "stutter_trace", None)
        if trace is not None and callable(getattr(trace, "mark", None)):
            intro_completion = getattr(observed_state.campaign_facts, "intro_rival_battle_complete", None)
            trace.mark("campaign_selected_objective", selected_id)
            trace.mark("campaign_mounted_objective", self._tactical_loop_objective_id)
            trace.mark(
                "campaign_intro_rival_completion",
                (
                    None
                    if intro_completion is None
                    else {
                        "status": getattr(getattr(intro_completion, "status", None), "value", None),
                        "value": getattr(intro_completion, "value", None),
                    }
                ),
            )
            trace.mark("campaign_execution_phase", self._execution_phase)
        self._observe_objective_oscillation(selection)
        self.last_selection = selection
        execution = self._adapter(selection)
        pending_trainer_handoff = self._pending_trainer_handoff
        if (
            pending_trainer_handoff is None
            and self._execution_phase == "RECOVERY_WAIT"
            and self.last_execution is not None
            and getattr(self.last_execution.objective, "objective_id", None)
            == getattr(execution.objective, "objective_id", None)
            and _is_trainer_goal(getattr(self.last_execution, "tactical_goal", None))
        ):
            pending_trainer_handoff = (
                getattr(execution.objective, "objective_id", None),
                self.last_execution.tactical_goal,
            )
            self._pending_trainer_handoff = pending_trainer_handoff
        if (
            pending_trainer_handoff is not None
            and getattr(execution.objective, "objective_id", None) == pending_trainer_handoff[0]
        ):
            execution = replace(
                execution,
                tactical_goal=pending_trainer_handoff[1],
                capability=None,
                reason="waiting for unresolved mandatory trainer checkpoint",
            )
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TRAINER_HANDOFF_RETAINED: "
                    f"controller_id={id(self)!r} objective={pending_trainer_handoff[0]!r} "
                    f"goal={pending_trainer_handoff[1]!r} reason='trainer_roster_pending'"
                ),
                trace=True,
                prefix="CAMPAIGN_TRAINER_HANDOFF_RETAINED",
            )
        elif pending_trainer_handoff is not None:
            self._pending_trainer_handoff = None
        diagnostic_print(
            lambda: (
                "CAMPAIGN_EXECUTION_HANDOFF: "
                f"controller_id={id(self)!r} objective_passed={getattr(execution.objective, 'objective_id', None)!r} "
                f"existing_loop_id={id(self._tactical_loop) if self._tactical_loop else None!r} "
                f"existing_loop_objective={self._tactical_loop_objective_id!r} "
                f"action={'REPLACE_OR_CREATE' if self._tactical_loop is None or self.current_objective_id != getattr(execution.objective, 'objective_id', None) or self.current_tactical_goal != execution.tactical_goal else 'REUSE'} "
                f"tactical_goal={execution.tactical_goal!r} capability={getattr(execution.capability, '__name__', None)!r}"
            ),
            trace=True,
        )
        self.last_execution = execution
        terminal_status = {
            CampaignExecutionStatus.BLOCKED: CampaignControllerStatus.BLOCKED,
            CampaignExecutionStatus.UNKNOWN: CampaignControllerStatus.UNKNOWN,
            CampaignExecutionStatus.COMPLETE: CampaignControllerStatus.COMPLETE,
            CampaignExecutionStatus.FAILED: CampaignControllerStatus.FAILED,
            CampaignExecutionStatus.UNSUPPORTED: CampaignControllerStatus.FAILED,
        }
        if execution.status in terminal_status:
            # Objective selection can legitimately be unavailable for one
            # observation immediately after a battle or script boundary.  In
            # that case the selection's objective is still useful diagnostic
            # context, but it must not strand the controller in TERMINAL:
            # ``CampaignProgressionMode`` remains mounted so the next frame
            # can observe the ROM again and resolve the frontier.
            if selection.status in {ObjectiveStatus.UNKNOWN, ObjectiveStatus.BLOCKED}:
                self.current_objective_id = (
                    selection.objective.objective_id if selection.objective is not None else None
                )
                self.current_tactical_goal = None
                self._tactical_loop = None
                self._tactical_loop_objective_id = None
                self._execution_phase = "CAMPAIGN"
                self.status = terminal_status[execution.status]
                self.transition_reason = execution.reason
                self._refresh_required = True
                self._refresh_required_reason = "campaign_selection_retry"
                self._deferred_handoff_requires_refresh = False
                self._publish_status_for_execution(
                    selection.objective,
                    None,
                    (
                        "Campaign observation unavailable; retrying autonomously"
                        if selection.status is ObjectiveStatus.UNKNOWN
                        else "Campaign prerequisite unavailable; retrying autonomously"
                    ),
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_SELECTION_RETRY: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        f"objective={getattr(selection.objective, 'objective_id', None)!r} "
                        f"status={selection.status.value!r} reason={selection.reason!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_SELECTION_RETRY",
                )
                return self.state
            self._terminal(execution, terminal_status[execution.status])
            diagnostic_print(
                lambda: f"CAMPAIGN_REFRESH_RETURN: frame={getattr(context, 'frame', None)!r} branch='terminal_execution' status={self.status.value!r} reason={self.transition_reason!r}",
                trace=True,
            )
            return self.state
        if execution.status is not CampaignExecutionStatus.READY or execution.objective is None:
            self._terminal(
                CampaignExecutionResult(
                    execution.objective,
                    CampaignExecutionStatus.UNSUPPORTED,
                    "malformed ready execution result",
                    execution.execution_id,
                ),
                CampaignControllerStatus.FAILED,
            )
            diagnostic_print(
                lambda: f"CAMPAIGN_REFRESH_RETURN: frame={getattr(context, 'frame', None)!r} branch='malformed_ready' status={self.status.value!r} reason={self.transition_reason!r}",
                trace=True,
            )
            return self.state
        if execution.tactical_goal is None and execution.capability is None:
            self._terminal(
                CampaignExecutionResult(
                    execution.objective,
                    CampaignExecutionStatus.UNSUPPORTED,
                    "ready execution result has no tactical goal",
                    execution.execution_id,
                ),
                CampaignControllerStatus.FAILED,
            )
            diagnostic_print(
                lambda: f"CAMPAIGN_REFRESH_RETURN: frame={getattr(context, 'frame', None)!r} branch='missing_execution_target' status={self.status.value!r} reason={self.transition_reason!r}",
                trace=True,
            )
            return self.state
        objective_id = execution.objective.objective_id
        # A readiness report belongs to the current execution boundary. Clear
        # the previous one before asking the provider for a fresh observation
        # so an opening or non-overworld capability cannot inherit a stale
        # trainer decision in the next Rich snapshot.
        context.campaign_readiness_diagnostic = None
        if self._campaign_plan is None or self._campaign_plan.parent_objective_id != objective_id:
            self._campaign_plan = CampaignPlan(objective_id)
        readiness_map = None
        readiness_coordinates = None
        # Readiness is tactical/resource gating. Startup Emerald capabilities
        # intentionally have no tactical Goal: they must be allowed to observe
        # title/menu/naming/clock state before overworld readiness exists.
        # Most capability-backed opening objectives must be allowed to observe
        # title/menu/script state before an overworld exists. A capability
        # with a declared campaign destination, or any targetless capability
        # after the Pokédex boundary, can own ordinary overworld traversal and
        # therefore must pass through the same recovery readiness gate. This
        # is deliberately derived from execution shape and campaign state,
        # rather than from one objective ID.
        readiness_capability_boundary = execution.capability is not None and (
            getattr(execution.objective, "destination", None) is not None
            or _post_pokedex_campaign_boundary(observed_state)
        )
        readiness_applies = execution.tactical_goal is not None or readiness_capability_boundary
        if (
            self._readiness_provider is not None
            and self._execution_phase in {"CAMPAIGN", "RECOVERY_WAIT"}
            and readiness_applies
        ):
            # RECOVERY_WAIT is the ownership state used while the same
            # readiness worker is still calculating. Polling the provider is
            # required here; skipping it lets the original capability fall
            # through to the generic mount path on the next refresh.
            if self._execution_phase == "RECOVERY_WAIT":
                self._execution_phase = "CAMPAIGN"
            forced_readiness_recheck = False
            if self._readiness_recheck_pending:
                scheduler = getattr(self._readiness_provider, "__self__", None)
                invalidate = getattr(scheduler, "invalidate", None)
                if callable(invalidate):
                    invalidate("deferred_readiness_recheck")
                forced_readiness_recheck = True
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_READINESS_RECHECK_FORCED: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        "reason='deferred_readiness_recheck'"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_READINESS_RECHECK_FORCED:",
                )
                # A recheck request is a one-observation invalidation.  A
                # transient result below may schedule another one; stable
                # policy results must not create a per-frame invalidation loop.
                self._readiness_recheck_pending = False
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_READINESS_PROVIDER: "
                    f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                    f"objective={objective_id!r} tactical_goal={execution.tactical_goal!r} "
                    f"provider_id={id(self._readiness_provider)!r} "
                    f"provider_type={type(self._readiness_provider).__name__!r}"
                ),
                trace=True,
            )
            readiness_input = self._readiness_provider(execution.objective, execution.tactical_goal)
            # The provider supplies observations. Evaluate those observations
            # before applying controller-owned handoff overrides so the final
            # campaign plan can be composed exactly once from the effective
            # decision. Previously the plan was built here, then a trainer
            # precondition could promote ``evaluated`` to RECOVER below while
            # the old plan still had no RecoveryStop.
            if isinstance(readiness_input, ProgressionReadinessDiagnostic):
                evaluated = readiness_input
                if evaluated.readiness_decision is None or evaluated.readiness_reason is None:
                    evaluated = evaluate_progression_readiness(
                        readiness_input,
                        policy=self._readiness_policy,
                    )
            else:
                evaluated = readiness_input
            if evaluated.readiness_decision is None:
                evaluated = replace(
                    evaluated,
                    readiness_decision=getattr(readiness_input, "readiness_decision", None),
                    readiness_reason=getattr(readiness_input, "readiness_reason", None),
                )
            # Keep the final policy evidence available to the next campaign
            # status boundary. The Rich snapshot is the ordinary operator
            # view; the structured readiness object remains useful to GUI and
            # integration consumers as well.
            wild_battle_recovery_active = False
            if self._wild_battle_recovery_pending and isinstance(evaluated, ProgressionReadinessDiagnostic):
                lowest_hp_ratio = getattr(evaluated, "lowest_hp_ratio", None)
                # The battle policy has already asked for healing; this only checks that something material can be healed.
                requested_heal_has_benefit = self._readiness_policy.heal_benefit(
                    evaluated, difficulty=PERMISSIVE_DIFFICULTY
                ).should_heal
                if (
                    isinstance(lowest_hp_ratio, (int, float))
                    and not isinstance(lowest_hp_ratio, bool)
                    and requested_heal_has_benefit
                ):
                    wild_battle_recovery_active = True
                    recovery_pending = _readiness_calculation_pending(evaluated)
                    recovery_available = getattr(evaluated.recovery_availability, "value", None) == "known"
                    stable_overworld = getattr(evaluated, "game_state", None) == "OVERWORLD"
                    if recovery_pending and evaluated.readiness_decision is not ReadinessDecision.RECOVER:
                        # Do not let an advisory route worker keep the
                        # encounter capability moving after the battle policy
                        # has already demonstrated that training is unsafe.
                        # The existing UNKNOWN boundary will stop the tactical
                        # loop and poll the same recovery observation.
                        evaluated = replace(
                            evaluated,
                            readiness_decision=ReadinessDecision.UNKNOWN,
                            readiness_reason=ReadinessReason.RECOVERY_CAPABILITY_UNKNOWN,
                        )
                    elif (
                        stable_overworld
                        and recovery_available
                        and evaluated.readiness_decision is not ReadinessDecision.RECOVER
                    ):
                        # Once the recovery observation is complete, healing
                        # owns the next action even if the normal-vs-recovery
                        # comparison would otherwise keep this optional
                        # encounter route alive.
                        evaluated = replace(
                            evaluated,
                            readiness_decision=ReadinessDecision.RECOVER,
                            readiness_reason=ReadinessReason.OPPORTUNISTIC_RECOVERY,
                        )
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_WILD_BATTLE_RECOVERY_DECISION: "
                            f"objective={objective_id!r} hp_ratio={lowest_hp_ratio!r} "
                            f"calculation_pending={recovery_pending!r} "
                            f"recovery_available={recovery_available!r} "
                            f"decision={evaluated.readiness_decision.value!r} "
                            f"reason={evaluated.readiness_reason.value!r}"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_WILD_BATTLE_RECOVERY_DECISION",
                    )
                elif (
                    isinstance(lowest_hp_ratio, (int, float))
                    and not isinstance(lowest_hp_ratio, bool)
                    and not requested_heal_has_benefit
                ):
                    # A later authoritative observation may show that the
                    # party has already recovered by another route. Do not
                    # carry the old battle marker into a healthy encounter.
                    self._wild_battle_recovery_pending = False
            context.campaign_readiness_diagnostic = evaluated
            self._note_readiness_evaluated(evaluated)
            # A route-risk promotion turns a map/capability objective into a
            # deliberate trainer checkpoint.  Use the enriched readiness goal
            # as the tactical owner for this boundary; otherwise an encounter
            # capability would immediately remount its original grass route
            # and walk into the same sight line without the preparation gate.
            promoted_goal = getattr(evaluated, "navigation_goal", None)
            promoted_trainer_handoff = False
            if isinstance(promoted_goal, EngageTrainer) or (
                isinstance(promoted_goal, NavigationGoal)
                and isinstance(getattr(promoted_goal, "target", None), EngageTrainer)
            ):
                if execution.tactical_goal != promoted_goal or execution.capability is not None:
                    promoted_trainer_handoff = execution.capability is not None
                    execution = replace(
                        execution,
                        tactical_goal=promoted_goal,
                        capability=None,
                        reason="route trainer risk promoted to a prepared checkpoint",
                    )
                    # The adapter result was recorded before readiness could
                    # enrich an encounter route with its known trainer
                    # checkpoint. Keep the authoritative execution aligned
                    # with the goal that will actually be mounted. In
                    # particular, a later StopIteration must not mistake the
                    # generic trainer route for the old encounter capability.
                    self.last_execution = execution
            encounter_stage = getattr(context, "campaign_encounter_stage", None)
            recovery = getattr(evaluated, "recovery", None)
            completed_recovery_route = (
                bool(getattr(recovery, "center_available", False))
                and bool(getattr(recovery, "safe_to_reach_center", False))
                and getattr(recovery, "route", None) is not None
            )
            encounter_stage_blocks_owner = (
                execution.capability is not None
                and isinstance(objective_id, str)
                and objective_id.startswith("obtain_encounter:")
                and getattr(encounter_stage, "blocked", False)
                and getattr(encounter_stage, "owner", None) in (None, objective_id)
                and getattr(encounter_stage, "current_map", None) == getattr(evaluated, "current_map", None)
                and not isinstance(promoted_goal, EngageTrainer)
                and not (
                    isinstance(promoted_goal, NavigationGoal)
                    and isinstance(getattr(promoted_goal, "target", None), EngageTrainer)
                )
                and evaluated.readiness_decision
                not in {
                    ReadinessDecision.RECOVER,
                    ReadinessDecision.PREPARE,
                }
            )
            foreign_stage_owner = getattr(encounter_stage, "owner", None)
            if (
                getattr(encounter_stage, "blocked", False)
                and foreign_stage_owner not in (None, objective_id)
                and getattr(encounter_stage, "current_map", None) == getattr(evaluated, "current_map", None)
                and (foreign_stage_owner, objective_id) != getattr(self, "_foreign_stage_reported", None)
            ):
                self._foreign_stage_reported = (foreign_stage_owner, objective_id)
                print_always(
                    lambda: (
                        "CAMPAIGN_ENCOUNTER_STAGE_FOREIGN_EVIDENCE_IGNORED: "
                        f"objective={objective_id!r} stage_owner={foreign_stage_owner!r} "
                        f"current_map={getattr(encounter_stage, 'current_map', None)!r} "
                        f"next_map={getattr(encounter_stage, 'next_map', None)!r} "
                        f"reason={getattr(encounter_stage, 'reason', None)!r}"
                    )
                )
            if encounter_stage_blocks_owner and completed_recovery_route:
                # A blocked optional encounter has no safe executable owner,
                # but a completed Center route is an executable safety handoff.
                # Promote it before the blocked-stage return below so the
                # generic recovery mount can consume the route. Without this
                # promotion the controller closes the encounter loop, leaves
                # readiness at CONTINUE/UNKNOWN, and spins with no owner.
                evaluated = replace(
                    evaluated,
                    readiness_decision=ReadinessDecision.RECOVER,
                    readiness_reason=ReadinessReason.OPPORTUNISTIC_RECOVERY,
                )
                context.campaign_readiness_diagnostic = evaluated
                encounter_stage_blocks_owner = False
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RECOVERY_DECISION: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        f"objective={objective_id!r} decision='RECOVER' "
                        "reason='blocked_encounter_stage' action='mount_safe_center_route'"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_RECOVERY_DECISION",
                )
            if encounter_stage_blocks_owner:
                # The encounter stage already proved that the current
                # capability cannot safely cross its next boundary. Preserve
                # that handoff as an explicit unknown/block rather than
                # remounting the same generator and replaying the same
                # AVOID/IGNORE searches. A recovery calculation may still be
                # in flight, however. In that case the controller must keep
                # the refresh obligation and poll the worker; clearing it
                # strands the campaign with no loop and no future observer.
                self._close_tactical_loop("encounter_stage_blocked")
                self.current_objective_id = objective_id
                self.current_tactical_goal = execution.tactical_goal
                calculation_pending = any(
                    _readiness_calculation_pending(value) for value in (readiness_input, evaluated)
                )
                recovery_pending = any(
                    getattr(getattr(value, "recovery", None), "calculation_pending", False)
                    for value in (readiness_input, evaluated)
                )
                if calculation_pending:
                    self._encounter_stage_retry_signature = None
                    self._encounter_stage_retry_failures = 0
                    self._encounter_stage_retry_delay = 0
                    self._execution_phase = "RECOVERY_WAIT"
                    self._recovery_status = "CALCULATING"
                    self._refresh_required = True
                    self._refresh_required_reason = "encounter_stage_recovery_pending"
                    self.status = CampaignControllerStatus.READY
                    self.transition_reason = "encounter stage blocked; waiting for recovery route analysis"
                    status_message = "Calculating recovery route before encounter-stage retry"
                else:
                    retry_signature = (
                        objective_id,
                        getattr(encounter_stage, "current_map", None),
                        getattr(encounter_stage, "next_map", None),
                        getattr(encounter_stage, "world_signature", None),
                        tuple(getattr(encounter_stage, "known_hazard_ids", ()) or ()),
                        tuple(getattr(encounter_stage, "unresolved_hazard_ids", ()) or ()),
                    )
                    if retry_signature != self._encounter_stage_retry_signature:
                        self._encounter_stage_retry_signature = retry_signature
                        self._encounter_stage_retry_failures = 0
                        self._encounter_stage_retry_delay = 0
                    self._encounter_stage_retry_failures += 1
                    self._encounter_stage_retry_delay = min(
                        _ENCOUNTER_STAGE_RETRY_DELAY_MAX,
                        2 ** min(self._encounter_stage_retry_failures, 6),
                    )
                    escape_goal = _encounter_stage_escape_goal(encounter_stage, self._encounter_stage_retry_failures)
                    if escape_goal is not None:
                        print_always(
                            lambda: (
                                "CAMPAIGN_ENCOUNTER_STAGE_ESCAPE: "
                                f"objective={objective_id!r} current_map={getattr(encounter_stage, 'current_map', None)!r} "
                                f"next_map={getattr(encounter_stage, 'next_map', None)!r} "
                                f"failures={self._encounter_stage_retry_failures!r} "
                                "action='travel_to_next_map' reason='every exit probe unreachable with no trainer evidence'"
                            )
                        )
                        self._encounter_stage_retry_signature = None
                        self._encounter_stage_retry_failures = 0
                        self._encounter_stage_retry_delay = 0
                        self.current_objective_id = objective_id
                        self.current_tactical_goal = escape_goal
                        self._tactical_loop = self._tactical_loop_factory(escape_goal)
                        self._tactical_loop_objective_id = objective_id
                        self._execution_phase = "CAMPAIGN"
                        self._refresh_required = False
                        self._refresh_required_reason = None
                        self.status = CampaignControllerStatus.READY
                        self.transition_reason = "encounter stage probe failure; travelling to the next map"
                        status_message = "Encounter stage probes failed; travelling to the next map"
                    elif (
                        self._encounter_stage_retry_failures >= _OPTIONAL_OBJECTIVE_ABANDON_AFTER
                        and _block_failing_optional_objective(
                            self,
                            RuntimeError(f"encounter stage blocked: {getattr(encounter_stage, 'reason', None)}"),
                            self._encounter_stage_retry_failures,
                        )
                    ):
                        # An optional encounter hunt whose stage stays blocked must not park the whole campaign (supervised run 170031:
                        # 240 s idle with a hurt party while recovery and preparation were available). The frontier picks other work.
                        self._encounter_stage_retry_signature = None
                        self._encounter_stage_retry_failures = 0
                        self._encounter_stage_retry_delay = 0
                        self._execution_phase = "CAMPAIGN"
                        self.status = CampaignControllerStatus.READY
                        status_message = "Encounter stage stayed blocked; returning to the frontier"
                    else:
                        self._execution_phase = "CAMPAIGN"
                        self._refresh_required = True
                        self._refresh_required_reason = "encounter_stage_blocked_retry"
                        self.status = CampaignControllerStatus.UNKNOWN
                        self.transition_reason = (
                            "encounter stage blocked; awaiting trainer promotion or a changed world boundary"
                        )
                        status_message = "Encounter stage blocked; awaiting a changed route or trainer evidence"
                self._publish_status_for_execution(
                    execution.objective,
                    execution.tactical_goal,
                    status_message,
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_ENCOUNTER_STAGE_BLOCKED: "
                        f"objective={objective_id!r} current_map={getattr(encounter_stage, 'current_map', None)!r} "
                        f"next_map={getattr(encounter_stage, 'next_map', None)!r} "
                        f"world_signature={getattr(encounter_stage, 'world_signature', None)!r} "
                        f"known_hazards={getattr(encounter_stage, 'known_hazard_ids', ())!r} "
                        f"unresolved_hazards={getattr(encounter_stage, 'unresolved_hazard_ids', ())!r} "
                        f"reason={getattr(encounter_stage, 'reason', None)!r} "
                        f"calculation_pending={calculation_pending!r} "
                        f"recovery_pending={recovery_pending!r} "
                        f"retry_failures={self._encounter_stage_retry_failures!r} "
                        f"retry_delay={self._encounter_stage_retry_delay!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_ENCOUNTER_STAGE_BLOCKED",
                )
                return self.state
            recovery_route_pending = any(
                getattr(getattr(value, "recovery", None), "calculation_pending", False)
                for value in (readiness_input, evaluated)
            )
            trainer_battle_owner = (
                _objective_requires_trainer_battle(execution.objective)
                or _is_trainer_goal(execution.tactical_goal)
                or getattr(evaluated, "trainer_engagement_required", False)
            )
            if (
                recovery_route_pending
                and trainer_battle_owner
                and evaluated.readiness_decision is not ReadinessDecision.RECOVER
            ):
                # A story trainer is sometimes represented by ActivateTrigger
                # until route-aware readiness resolves its checkpoint. The
                # recovery worker can therefore become pending before the
                # tactical goal is rewritten to EngageTrainer. Keep the
                # trainer objective blocked across that representation change;
                # otherwise the old trigger loop can dispatch the battle
                # before the selected Center route has returned.
                evaluated = replace(
                    evaluated,
                    readiness_decision=ReadinessDecision.UNKNOWN,
                    readiness_reason=ReadinessReason.RECOVERY_CAPABILITY_UNKNOWN,
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_RECOVERY_GATE: "
                        f"objective={objective_id!r} tactical_goal={execution.tactical_goal!r} "
                        "recovery_route_pending=True action='block_trainer_handoff'"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TRAINER_RECOVERY_GATE",
                )
            if (
                self._accepted_recovery_objective_id == objective_id
                and self._execution_phase in {"RECOVERY_WAIT", "RECOVERY"}
                and evaluated.readiness_decision is not ReadinessDecision.RECOVER
            ):
                # A completed readiness calculation may briefly be replaced by
                # a stale campaign snapshot while the selected recovery stop
                # is crossing into the controller. Preserve ownership until
                # the recovery generator reports completion or failure.
                evaluated = replace(
                    evaluated,
                    readiness_decision=ReadinessDecision.RECOVER,
                    readiness_reason=ReadinessReason.OPPORTUNISTIC_RECOVERY,
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RECOVERY_DECISION: "
                        f"objective={objective_id!r} decision='RECOVER' "
                        "reason='accepted_recovery_owner' action='retain_until_mounted_or_completed'"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_RECOVERY_DECISION",
                )
            # Trainer preparation is evaluated before the generic recovery
            # mount below. If both policies are true, healing owns the next
            # action: entering the trainer route while a safe recovery stop is
            # already available is exactly the ordering failure this boundary
            # is meant to prevent.
            recovery = getattr(evaluated, "recovery", None)
            lowest_hp_ratio = getattr(evaluated, "lowest_hp_ratio", None)
            trainer_readiness = getattr(evaluated, "trainer_readiness", None)
            trainer_floor = getattr(trainer_readiness, "required_hp_ratio", None)
            below_trainer_floor = (
                isinstance(lowest_hp_ratio, (int, float))
                and isinstance(trainer_floor, (int, float))
                and lowest_hp_ratio < trainer_floor
            )
            recovery_route_ready = (
                getattr(getattr(evaluated, "recovery_availability", None), "value", None) == "known"
                and bool(getattr(recovery, "center_available", False))
                and bool(getattr(recovery, "safe_to_reach_center", False))
                and getattr(recovery, "route", None) is not None
            )
            recovery_distance = getattr(recovery, "distance_to_center", None)
            short_recovery = (
                isinstance(recovery_distance, (int, float))
                and recovery_distance <= self._readiness_policy.opportunistic_detour_threshold
            )
            trainer_recovery_required = (
                trainer_battle_owner
                and recovery_route_ready
                and (
                    below_trainer_floor
                    or (
                        isinstance(lowest_hp_ratio, (int, float))
                        and self._readiness_policy.heal_benefit(evaluated, difficulty=PERMISSIVE_DIFFICULTY).should_heal
                        and (
                            short_recovery
                            # A mandatory trainer is a deliberate safety
                            # boundary. If its readiness assessment still
                            # says PREPARE, spend the known safe Center route
                            # even when the route is just beyond the generic
                            # opportunistic detour budget. Otherwise the
                            # preparation ceiling can convert a damaged,
                            # single-member party into direct exposure.
                            or getattr(getattr(trainer_readiness, "status", None), "value", None) == "prepare"
                        )
                    )
                )
            )
            if trainer_recovery_required and evaluated.readiness_decision is not ReadinessDecision.RECOVER:
                previous_decision = evaluated.readiness_decision
                evaluated = replace(
                    evaluated,
                    readiness_decision=ReadinessDecision.RECOVER,
                    readiness_reason=ReadinessReason.OPPORTUNISTIC_RECOVERY,
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RECOVERY_DECISION: "
                        f"objective={objective_id!r} decision='RECOVER' "
                        f"reason='trainer_precondition' previous_decision={getattr(previous_decision, 'value', None)!r} "
                        f"hp_ratio={lowest_hp_ratio!r} trainer_floor={trainer_floor!r} "
                        f"distance={recovery_distance!r} action='mount_before_trainer'"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_RECOVERY_DECISION",
                )
            # Compose the executable plan only after all readiness ownership
            # decisions above are final. In particular, a trainer
            # precondition may promote a healthy-looking parent route to
            # opportunistic recovery once a verified Center route is known.
            # The plan must be rebuilt from that promoted diagnostic so its
            # RecoveryStop is available to the handoff below.
            plan = build_campaign_plan(
                execution.objective,
                evaluated,
                policy=self._readiness_policy,
            )
            self._emit_campaign_task_diagnostics(observed_state, selection)
            # The selected-objective snapshot is emitted before readiness has
            # inspected the normal route. If that inspection discovers an
            # unavoidable trainer, publish the enriched facts at this same
            # campaign boundary so the operator sees the checkpoint and EXP
            # budget before the tactical loop can enter the battle.
            if (
                getattr(context, "campaign_trainer_checkpoint", None) is not None
                and getattr(context, "campaign_status", None) is not None
            ):
                self._emit_campaign_snapshot(context.campaign_status)
            readiness_map = evaluated.current_map
            readiness_coordinates = evaluated.current_coordinates
            encounter_stage = getattr(context, "campaign_encounter_stage", None)
            encounter_stage_fingerprint = (
                (
                    getattr(encounter_stage, "current_map", None),
                    getattr(encounter_stage, "next_map", None),
                    getattr(encounter_stage, "world_signature", None),
                    getattr(encounter_stage, "readiness", None),
                    bool(getattr(encounter_stage, "blocked", False)),
                    tuple(getattr(encounter_stage, "known_hazard_ids", ()) or ()),
                    tuple(getattr(encounter_stage, "unresolved_hazard_ids", ()) or ()),
                    tuple(
                        getattr(checkpoint, "checkpoint_id", None)
                        for checkpoint in tuple(getattr(encounter_stage, "known_hazard_checkpoints", ()) or ())
                    ),
                )
                if encounter_stage is not None
                else None
            )
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_READINESS_RESULT: "
                    f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                    f"evaluation_id={id(evaluated)!r} objective={objective_id!r} "
                    f"tactical_goal={execution.tactical_goal!r} "
                    f"decision={evaluated.readiness_decision.value!r} "
                    f"reason={evaluated.readiness_reason.value!r} "
                    f"overworld_availability={evaluated.overworld_availability.value!r} "
                    f"overworld_reason={getattr(evaluated, 'overworld_reason', None)!r} "
                    f"navigation_availability={evaluated.navigation_availability.value!r} "
                    f"provider_result_type={type(readiness_input).__name__!r} "
                    f"provider_state_type={type(getattr(self._readiness_provider, '__self__', None)).__name__!r} "
                    f"scheduler_cache_hit={getattr(getattr(self._readiness_provider, '__self__', None), 'last_observation_was_cache_hit', None)!r} "
                    f"encounter_stage_fingerprint={encounter_stage_fingerprint!r} "
                    f"map={evaluated.current_map!r} coordinates={evaluated.current_coordinates!r}"
                ),
                trace=True,
            )
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_READINESS_DECISION: "
                    f"frame={getattr(getattr(evaluated, 'snapshot', None), 'frame', None)!r} "
                    f"evaluation_id={id(evaluated)} objective={objective_id!r} "
                    f"decision={evaluated.readiness_decision.value if evaluated.readiness_decision else None} "
                    f"reason={evaluated.readiness_reason.value if evaluated.readiness_reason else None} "
                    f"recover_accepted={evaluated.readiness_decision is ReadinessDecision.RECOVER} "
                    f"recovery_factory_available={self._recovery_factory is not None} "
                    f"recovery_calculation_pending={getattr(getattr(evaluated, 'recovery', None), 'calculation_pending', False)!r} "
                    f"recovery_route_available={getattr(getattr(evaluated, 'recovery', None), 'route', None) is not None!r} "
                    f"recovery_center={getattr(getattr(evaluated, 'recovery', None), 'center_location', None)!r} "
                    f"recovery_owner={self._accepted_recovery_objective_id!r} "
                    f"recovery_not_invoked_reason={None if evaluated.readiness_decision is ReadinessDecision.RECOVER else 'decision_not_recover'} "
                    f"controller_phase_before={self._execution_phase}"
                ),
                trace=True,
            )
            schedule = getattr(getattr(self._readiness_provider, "__self__", None), "state", None)
            readiness_boundary_key = (
                objective_id,
                getattr(schedule, "refresh_count", None),
                getattr(evaluated, "current_map", None),
                getattr(getattr(evaluated, "readiness_decision", None), "value", None),
                getattr(getattr(evaluated, "readiness_reason", None), "value", None),
                getattr(getattr(evaluated, "overworld_availability", None), "value", None),
                getattr(getattr(evaluated, "resource_availability", None), "value", None),
            )
            if readiness_boundary_key != self._last_readiness_boundary_key:
                self._last_readiness_boundary_key = readiness_boundary_key
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_READINESS_BOUNDARY: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        f"objective={objective_id!r} refresh_count={getattr(schedule, 'refresh_count', None)!r} "
                        f"tick_count={getattr(schedule, 'tick_count', None)!r} "
                        f"current_map={evaluated.current_map!r} "
                        f"decision={getattr(getattr(evaluated, 'readiness_decision', None), 'value', None)!r} "
                        f"reason={getattr(getattr(evaluated, 'readiness_reason', None), 'value', None)!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_READINESS_BOUNDARY",
                )
            diagnostic_print(
                lambda: "CAMPAIGN_READINESS_LIFECYCLE: "
                + json.dumps(
                    {
                        "controller_tick": schedule.tick_count if schedule is not None else None,
                        "objective_id": objective_id,
                        "current_map": evaluated.current_map,
                        "coordinates": evaluated.current_coordinates,
                        "lowest_hp_ratio": evaluated.lowest_hp_ratio,
                        "usable_pokemon_count": evaluated.usable_count,
                        "trainer_hazard_state": evaluated.trainers,
                        "overworld_reason": getattr(evaluated, "overworld_reason", None),
                        "navigation_availability": evaluated.navigation_availability.value,
                        "recovery_availability": evaluated.recovery_availability.value,
                        "readiness_decision": evaluated.readiness_decision.value,
                        "readiness_reason": evaluated.readiness_reason.value,
                        "execution_phase": self._execution_phase,
                        "recovery_status": self._recovery_status,
                        "schedule": (
                            {
                                "status": schedule.status,
                                "age_ticks": schedule.age_ticks,
                                "refresh_count": schedule.refresh_count,
                                "tick_count": schedule.tick_count,
                                "invalidation_reason": schedule.invalidation_reason,
                            }
                            if schedule is not None
                            else None
                        ),
                    },
                    sort_keys=True,
                    default=str,
                ),
                trace=True,
            )
            from modules.route102_diagnostics import emit as route102_emit

            route102_emit(
                "readiness",
                controller_tick=schedule.tick_count if schedule is not None else None,
                execution_phase=self._execution_phase,
                objective_id=objective_id,
                objective_status=getattr(execution.objective, "status", None),
                tactical_goal=repr(execution.tactical_goal),
                readiness_decision=evaluated.readiness_decision.value,
                readiness_reason=evaluated.readiness_reason.value,
                scheduler=(
                    schedule.__dict__ if schedule is not None and hasattr(schedule, "__dict__") else repr(schedule)
                ),
                current_map=evaluated.current_map,
                coordinates=evaluated.current_coordinates,
                lowest_hp_ratio=evaluated.lowest_hp_ratio,
                usable_pokemon_count=evaluated.usable_count,
                trainer_availability=evaluated.trainer_availability.value,
                trainers=evaluated.trainers,
                recovery_availability=evaluated.recovery_availability.value,
                recovery_status=self._recovery_status,
            )
            pending_evidence = any(_readiness_calculation_pending(value) for value in (readiness_input, evaluated))
            timed_out_evidence = any(
                getattr(value, "route_analysis_timed_out", False)
                or getattr(getattr(value, "recovery", None), "calculation_timed_out", False)
                for value in (readiness_input, evaluated)
            )
            hard_evidence = any(
                _readiness_requires_hard_recovery(value, self._readiness_policy)
                for value in (readiness_input, evaluated)
            )
            hard_evidence = hard_evidence or (trainer_battle_owner and pending_evidence)
            advisory_evidence = (
                (pending_evidence or timed_out_evidence) and not hard_evidence and not trainer_battle_owner
            )
            if advisory_evidence and evaluated.readiness_decision is not ReadinessDecision.UNKNOWN:
                self._advisory_route_polling = True
                self._refresh_required = True
                self._refresh_required_reason = "advisory_route_polling"
            elif not advisory_evidence:
                self._advisory_route_polling = False
            trainer_battle_unknown = (
                evaluated.readiness_reason is ReadinessReason.TRAINER_BATTLE_UNKNOWN
                and _is_trainer_goal(execution.tactical_goal)
            )
            if trainer_battle_unknown:
                self._pending_trainer_handoff = (objective_id, execution.tactical_goal)
            if evaluated.readiness_decision is ReadinessDecision.UNKNOWN:
                # An incomplete observation is a defer/reobserve boundary, not
                # permission to transfer ownership to recovery.  In
                # particular, battle and script transitions can temporarily
                # hide the overworld while the campaign context remains the
                # rightful owner. A targetless observation capability still
                # needs to be mounted at this boundary, however: it is the
                # capability that can observe the script handoff and wait for
                # the overworld to become actionable. Leaving it unmounted
                # strands the controller with the completed capability's GUI
                # status and no loop to advance on the next frame.
                if self._execution_phase == "RECOVERY_WAIT":
                    # The worker has completed with an unavailable/invalid
                    # result rather than remaining pending. Release the
                    # polling ownership so the normal bounded retry policy
                    # can decide whether to replan or resume campaign work.
                    self._execution_phase = "CAMPAIGN"
                    self._recovery_status = "RETRYABLE_UNAVAILABLE"
                diagnostic_print(
                    lambda: f"CAMPAIGN_READINESS_DEFERRED: controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} objective={objective_id!r} reason={evaluated.readiness_reason.value!r}",
                    trace=True,
                )
                input_pending = _readiness_calculation_pending(readiness_input)
                evaluated_pending = _readiness_calculation_pending(evaluated)
                recovery_pending = any(
                    getattr(getattr(value, "recovery", None), "calculation_pending", False)
                    for value in (readiness_input, evaluated)
                )
                route_pending = any(
                    getattr(value, "route_analysis_pending", False) for value in (readiness_input, evaluated)
                )
                calculation_timed_out = any(
                    getattr(value, "route_analysis_timed_out", False)
                    or getattr(getattr(value, "recovery", None), "calculation_timed_out", False)
                    for value in (readiness_input, evaluated)
                )
                # Healthy ordinary navigation may continue while the
                # campaign-level route envelope is being computed.  Agent
                # Control still validates the executable movement plan from
                # the live world each frame. Recovery and explicit trainer
                # preparation keep their existing hard wait until their
                # evidence is complete.
                # A low-health snapshot is safety evidence, but it is not by
                # itself evidence that a recovery calculation is in flight.
                # In particular, an OVERWORLD_UNAVAILABLE observation can
                # still carry the last party HP values from before a script
                # or map transition. Treating those stale values as a
                # pending recovery route strands the controller in
                # RECOVERY_WAIT and bypasses the bounded UNKNOWN recheck.
                hard_recovery_pending = any(
                    _readiness_requires_hard_recovery(value, self._readiness_policy)
                    and _readiness_calculation_pending(value)
                    for value in (readiness_input, evaluated)
                )
                hard_recovery_pending = hard_recovery_pending or (wild_battle_recovery_active and pending_evidence)
                hard_trainer_pending = trainer_battle_owner and (recovery_pending or route_pending)
                calculation_pending = hard_recovery_pending or hard_trainer_pending
                advisory_pending = (
                    (recovery_pending or route_pending or calculation_timed_out)
                    and not calculation_pending
                    and not trainer_battle_owner
                )
                if advisory_pending:
                    # Keep the scheduler polling the same semantic request,
                    # but leave tactical ownership intact. The step loop will
                    # still advance the mounted capability after refresh().
                    self._advisory_route_polling = True
                    self._refresh_required = True
                    self._refresh_required_reason = "advisory_route_polling"
                else:
                    self._advisory_route_polling = False
                scripted_interaction_boundary = (
                    execution.tactical_goal is not None
                    and evaluated.game_state not in {"BATTLE", "BATTLE_STARTING", "BATTLE_ENDING"}
                    and _actionable_scripted_interaction_is_active()
                )
                targetless_capability_boundary = execution.capability is not None and execution.tactical_goal is None
                targetless_story_capability = (
                    targetless_capability_boundary
                    and getattr(execution.objective, "task_kind", None) == "required"
                    and getattr(execution.objective, "objective_id", None) not in _RESTOCK_OBJECTIVE_IDS
                    and not (
                        isinstance(getattr(execution.objective, "objective_id", None), str)
                        and getattr(execution.objective, "objective_id", "").startswith("obtain_encounter:")
                    )
                )
                targetless_recovery_uncertain = (
                    targetless_capability_boundary
                    and not targetless_story_capability
                    and evaluated.lowest_hp_ratio is not None
                    and self._readiness_policy.heal_benefit(evaluated).should_heal
                    and evaluated.readiness_reason
                    in {
                        ReadinessReason.OPPORTUNISTIC_ROUTE_UNAVAILABLE,
                        ReadinessReason.RECOVERY_CAPABILITY_UNKNOWN,
                        ReadinessReason.RESOURCE_INFORMATION_UNKNOWN,
                    }
                    and (
                        evaluated.route_analysis is None
                        or getattr(evaluated.recovery_availability, "value", None) != "known"
                        or getattr(getattr(evaluated, "recovery", None), "calculation_pending", False)
                    )
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_READINESS_UNKNOWN_DIAGNOSTIC: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        f"objective={objective_id!r} reason={evaluated.readiness_reason.value!r} "
                        f"input_pending={input_pending!r} evaluated_pending={evaluated_pending!r} "
                        f"input_route_analysis_pending={getattr(readiness_input, 'route_analysis_pending', None)!r} "
                        f"evaluated_route_analysis_pending={getattr(evaluated, 'route_analysis_pending', None)!r} "
                        f"input_recovery_pending={getattr(getattr(readiness_input, 'recovery', None), 'calculation_pending', None)!r} "
                        f"evaluated_recovery_pending={getattr(getattr(evaluated, 'recovery', None), 'calculation_pending', None)!r} "
                        f"recovery_timed_out={getattr(getattr(evaluated, 'recovery', None), 'calculation_timed_out', None)!r} "
                        f"recovery_error={getattr(getattr(evaluated, 'recovery', None), 'observation_error', None)!r} "
                        f"route_analysis_present={getattr(evaluated, 'route_analysis', None) is not None!r} "
                        f"scripted_interaction_boundary={scripted_interaction_boundary!r} "
                        f"scheduler_cache_hit={getattr(getattr(self._readiness_provider, '__self__', None), 'last_observation_was_cache_hit', None)!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_READINESS_UNKNOWN_DIAGNOSTIC",
                )
                lead_rotation_marker = getattr(context, "campaign_trainer_lead_rotation", None)
                lead_rotation_owned = self._tactical_loop is not None and _campaign_trainer_lead_rotation_active()
                if lead_rotation_owned:
                    trainer_id = (
                        lead_rotation_marker.get("trainer_id")
                        if isinstance(lead_rotation_marker, dict)
                        else getattr(lead_rotation_marker, "trainer_id", None)
                    )
                    # Opening the party menu intentionally makes the
                    # overworld unavailable. The suspended exposure loop is
                    # still the owner of the emulator and must resume so it
                    # can finish the swap and close both menus.
                    self._readiness_recheck_pending = False
                    self._pending_readiness_objective_id = None
                    self._deferred_handoff_requires_refresh = False
                    self.current_objective_id = objective_id
                    self.current_tactical_goal = execution.tactical_goal
                    self.status = CampaignControllerStatus.READY
                    self._execution_phase = "CAMPAIGN"
                    self.transition_reason = "trainer lead rotation owns party menu"
                    self._publish_status_for_execution(
                        execution.objective,
                        execution.tactical_goal,
                        f"Rotating lead for {trainer_id}" if trainer_id is not None else "Rotating trainer lead",
                    )
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_LEAD_ROTATION_OWNERSHIP: "
                            f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                            f"objective={objective_id!r} trainer={trainer_id!r} "
                            "readiness_reason='OVERWORLD_UNAVAILABLE' action='preserve_tactical_loop'"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_LEAD_ROTATION_OWNERSHIP",
                    )
                    return self.state
                if (
                    advisory_pending
                    and not scripted_interaction_boundary
                    and self._tactical_loop is not None
                    and self.current_objective_id == objective_id
                    and self._tactical_loop_objective_id == objective_id
                    and self.current_tactical_goal == execution.tactical_goal
                ):
                    self._readiness_recheck_pending = False
                    self._pending_readiness_objective_id = None
                    self._deferred_handoff_requires_refresh = False
                    self.current_objective_id = objective_id
                    self.current_tactical_goal = execution.tactical_goal
                    self.status = CampaignControllerStatus.READY
                    self._execution_phase = "CAMPAIGN"
                    self.transition_reason = "advisory readiness pending; preserving tactical loop"
                    self._publish_status_for_execution(
                        execution.objective,
                        execution.tactical_goal,
                        "Continuing route while advisory readiness analysis runs",
                    )
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_READINESS_ADVISORY_POLL: "
                            f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                            f"objective={objective_id!r} recovery_pending={recovery_pending!r} "
                            f"route_pending={route_pending!r} timed_out={calculation_timed_out!r} "
                            "action='preserve_tactical_loop'"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_READINESS_ADVISORY_POLL",
                    )
                    return self.state
                if (calculation_pending or targetless_recovery_uncertain) and not scripted_interaction_boundary:
                    # A worker owns a valid snapshot, but its route result is
                    # not ready. Do not let the old tactical generator keep
                    # advancing while the party may require recovery; the
                    # next controller frame must poll the same request.
                    self._readiness_recheck_pending = False
                    self._pending_readiness_objective_id = None
                    readiness_status = (
                        "Calculating recovery route"
                        if calculation_pending
                        else "Waiting / recovery readiness temporarily unavailable"
                    )
                    self._publish_status_for_execution(
                        execution.objective,
                        execution.tactical_goal,
                        readiness_status,
                    )
                    old_loop_id = id(self._tactical_loop) if self._tactical_loop is not None else None
                    self._tactical_loop = None
                    self._tactical_loop_objective_id = None
                    self.current_objective_id = objective_id
                    self.current_tactical_goal = execution.tactical_goal
                    if trainer_battle_unknown:
                        self.last_execution = replace(execution, capability=None)
                    self._deferred_handoff_requires_refresh = True
                    self.status = CampaignControllerStatus.READY
                    self._execution_phase = "RECOVERY_WAIT" if calculation_pending else "CAMPAIGN"
                    self._recovery_status = "CALCULATING" if calculation_pending else "RETRYABLE_UNAVAILABLE"
                    self._advisory_route_polling = False
                    self._refresh_required = True
                    self._refresh_required_reason = (
                        "recovery_calculation_pending" if calculation_pending else "recovery_readiness_unresolved"
                    )
                    self.transition_reason = (
                        "readiness deferred: recovery route calculation pending"
                        if calculation_pending
                        else "readiness deferred: targetless recovery route is unresolved"
                    )
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_READINESS_CALCULATION_PENDING: "
                            f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                            f"objective={objective_id!r} old_loop_id={old_loop_id!r}"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_READINESS_CALCULATION_PENDING",
                    )
                    return self.state
                if trainer_battle_unknown:
                    # A mandatory trainer with no resolved roster is a hard
                    # safety boundary. Keep the promoted trainer goal as the
                    # owner, but do not mount either the original capability
                    # or a generic trainer route. Retry on a lifecycle event
                    # (or the one scheduler recheck) after the ROM facts can
                    # be observed again.
                    self._tactical_loop = None
                    self._tactical_loop_objective_id = None
                    self.current_objective_id = objective_id
                    self.current_tactical_goal = execution.tactical_goal
                    self._deferred_handoff_requires_refresh = False
                    # A background trainer assessment that has not finished is not an answer: poll it every frame
                    # until it lands. Parking here without a refresh left the controller idle for 14,000 frames after
                    # the worker had already reported ``ready`` (supervised run 2).
                    assessment_pending = input_pending or evaluated_pending
                    self._refresh_required = assessment_pending
                    self._refresh_required_reason = "trainer_assessment_pending" if assessment_pending else None
                    self.status = CampaignControllerStatus.UNKNOWN
                    self._publish_status_for_execution(
                        execution.objective,
                        execution.tactical_goal,
                        "Waiting for mandatory trainer roster",
                    )
                    self.transition_reason = (
                        "mandatory trainer assessment running; polling for its result"
                        if assessment_pending
                        else "mandatory trainer roster unresolved; waiting for re-observation"
                    )
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_TRAINER_HANDOFF_BLOCKED: "
                            f"controller_id={id(self)!r} objective={objective_id!r} "
                            f"goal={execution.tactical_goal!r} reason='TRAINER_BATTLE_UNKNOWN'"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_TRAINER_HANDOFF_BLOCKED",
                    )
                    return self.state
                # A targetful campaign objective with no executable loop has
                # no safe work to perform while ordinary readiness is
                # UNKNOWN. Keep the campaign owner, but do not fall through
                # to the generic mount path: that path would either create a
                # route from incomplete map facts or leave the refresh flag
                # active and call readiness again on every frame.
                #
                # Preserve the one compatibility retry for a transient
                # overworld observation. Stable policy results such as
                # RECOVERY_UNAVAILABLE are deliberately left cached until an
                # explicit lifecycle event invalidates them.
                if not scripted_interaction_boundary and not advisory_pending and not targetless_capability_boundary:
                    scheduler = getattr(self._readiness_provider, "__self__", None)
                    cached_observation = bool(getattr(scheduler, "last_observation_was_cache_hit", False))
                    self._readiness_recheck_pending = (
                        not forced_readiness_recheck
                        and not cached_observation
                        and _readiness_requires_recheck(evaluated)
                    )
                    self._pending_readiness_objective_id = objective_id if self._readiness_recheck_pending else None
                    stale_loop = self._tactical_loop is not None and (
                        self.current_objective_id != objective_id or self._tactical_loop_objective_id != objective_id
                    )
                    if stale_loop:
                        # The planner has already selected a new objective,
                        # so the old capability cannot remain executable while
                        # readiness for the new one is unresolved.
                        self._tactical_loop = None
                        self._tactical_loop_objective_id = None
                    capability_handoff_pending = execution.capability is not None or promoted_trainer_handoff
                    self._deferred_handoff_requires_refresh = capability_handoff_pending
                    self._refresh_required = capability_handoff_pending
                    self._refresh_required_reason = "readiness_deferred_handoff" if capability_handoff_pending else None
                    self.current_objective_id = objective_id
                    self.current_tactical_goal = execution.tactical_goal
                    self.status = CampaignControllerStatus.READY
                    self._execution_phase = "CAMPAIGN"
                    self.transition_reason = f"readiness deferred: {evaluated.readiness_reason.value}"
                    self._publish_status_for_execution(
                        execution.objective,
                        execution.tactical_goal,
                        "Waiting / readiness temporarily unavailable",
                    )
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_READINESS_DEFERRED_IDLE: "
                            f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                            f"objective={objective_id!r} "
                            f"recheck_pending={self._readiness_recheck_pending!r} "
                            f"forced={forced_readiness_recheck!r} "
                            f"reason={evaluated.readiness_reason.value!r}"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_READINESS_DEFERRED_IDLE",
                    )
                    return self.state
                # The scheduler retains this bounded UNKNOWN observation, so
                # do not turn it into a per-frame invalidation loop.  An
                # explicit battle-end request has already forced the next
                # observation; if that observation is still transient, let
                # its bounded cache/age policy handle the retry.  Retain the
                # one retry for custom providers that do not expose a cache,
                # preserving the controller's historical startup behavior.
                scheduler = getattr(self._readiness_provider, "__self__", None)
                cached_observation = bool(getattr(scheduler, "last_observation_was_cache_hit", False))
                self._readiness_recheck_pending = (
                    not forced_readiness_recheck and not cached_observation and _readiness_requires_recheck(evaluated)
                )
                self._pending_readiness_objective_id = objective_id if self._readiness_recheck_pending else None
                self._publish_status_for_execution(
                    execution.objective,
                    execution.tactical_goal,
                    "Waiting / readiness temporarily unavailable",
                )
                targetless_capability_boundary = execution.capability is not None and execution.tactical_goal is None
                capability_remount_pending = (
                    execution.tactical_goal is not None
                    and self._tactical_loop is None
                    and (execution.capability is not None or promoted_trainer_handoff)
                )
                # A targetful navigation loop must not keep issuing movement
                # while readiness is UNKNOWN.  The route may still be the
                # pre-promotion map goal even though the next observation is
                # about to promote a known trainer checkpoint (Calvin is the
                # early example).  Advancing that stale loop makes the bot
                # walk around the current map while the GUI says it is
                # waiting, and can carry it into an avoidable oscillation at
                # a Center or town boundary.  Script-owned tactical loops
                # are the exception: they need to advance in order to release
                # the ROM's dialogue/native-script owner.
                targetful_loop_boundary = (
                    self._tactical_loop is not None
                    and not targetless_capability_boundary
                    and not scripted_interaction_boundary
                )
                stale_interaction_handoff = (
                    scripted_interaction_boundary
                    and self._tactical_loop is not None
                    and (self.current_objective_id != objective_id or self._tactical_loop_objective_id != objective_id)
                )
                # A capability can finish one local route exactly as the ROM
                # enters a battle/script transition.  The next readiness
                # observation is then UNKNOWN and there is no loop left to
                # advance.  Keep the refresh request alive until readiness is
                # actionable so the capability can be mounted again; without
                # this, step() clears the request and returns READY/loop_absent
                # forever.
                self._deferred_handoff_requires_refresh = capability_remount_pending
                if targetful_loop_boundary:
                    old_loop_id = id(self._tactical_loop)
                    old_loop_objective = self._tactical_loop_objective_id
                    self._tactical_loop = None
                    self._tactical_loop_objective_id = None
                    self.current_objective_id = objective_id
                    self.current_tactical_goal = execution.tactical_goal
                    self._deferred_handoff_requires_refresh = True
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_TACTICAL_LOOP_INVALIDATED: "
                            f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                            f"loop_id={old_loop_id!r} old_objective={old_loop_objective!r} "
                            f"new_objective={objective_id!r} "
                            "reason='readiness_deferred_targetful_navigation'"
                        ),
                        trace=True,
                    )
                    self.status = CampaignControllerStatus.READY
                    self._execution_phase = "CAMPAIGN"
                    self.transition_reason = f"readiness deferred: {evaluated.readiness_reason.value}"
                    diagnostic_print(
                        lambda: f"CAMPAIGN_REFRESH_RETURN: frame={getattr(context, 'frame', None)!r} branch='readiness_deferred' status={self.status.value!r} reason={self.transition_reason!r}",
                        trace=True,
                    )
                    return self.state
                elif stale_interaction_handoff:
                    old_loop_id = id(self._tactical_loop)
                    old_loop_objective = self._tactical_loop_objective_id
                    self._tactical_loop = None
                    self._tactical_loop_objective_id = None
                    self.current_objective_id = objective_id
                    self.current_tactical_goal = execution.tactical_goal
                    self._deferred_handoff_requires_refresh = True
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_TACTICAL_LOOP_INVALIDATED: "
                            f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                            f"loop_id={old_loop_id!r} old_objective={old_loop_objective!r} "
                            f"new_objective={objective_id!r} "
                            "reason='readiness_deferred_interaction_handoff'"
                        ),
                        trace=True,
                    )
                    self.status = CampaignControllerStatus.READY
                    self._execution_phase = "CAMPAIGN"
                    self.transition_reason = f"readiness deferred: {evaluated.readiness_reason.value}"
                    diagnostic_print(
                        lambda: f"CAMPAIGN_REFRESH_RETURN: frame={getattr(context, 'frame', None)!r} branch='readiness_deferred' status={self.status.value!r} reason={self.transition_reason!r}",
                        trace=True,
                    )
                    return self.state
                elif not targetless_capability_boundary and not scripted_interaction_boundary and not advisory_pending:
                    # The planner may advance to a new tactical objective at
                    # the same frame that the ROM still hides the overworld
                    # behind a script transition.  Do not leave the prior
                    # generator executable in that state: ``step()`` would
                    # otherwise advance the old capability while
                    # ``last_selection`` and the GUI already describe the
                    # new one.  This is especially visible at Birch's lab,
                    # where the Pokédex capability can still be mounted while
                    # the Poké Ball objective becomes authoritative.
                    stale_loop = self._tactical_loop is not None and (
                        self.current_objective_id != objective_id or self._tactical_loop_objective_id != objective_id
                    )
                    if stale_loop:
                        self._deferred_handoff_requires_refresh = True
                        old_loop_id = id(self._tactical_loop)
                        old_loop_objective = self._tactical_loop_objective_id
                        self._tactical_loop = None
                        self._tactical_loop_objective_id = None
                        self.current_objective_id = objective_id
                        self.current_tactical_goal = execution.tactical_goal
                        diagnostic_print(
                            lambda: (
                                "CAMPAIGN_TACTICAL_LOOP_INVALIDATED: "
                                f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                                f"loop_id={old_loop_id!r} old_objective={old_loop_objective!r} "
                                f"new_objective={objective_id!r} reason='readiness_deferred_handoff'"
                            ),
                            trace=True,
                        )
                    elif capability_remount_pending:
                        diagnostic_print(
                            lambda: (
                                "CAMPAIGN_TACTICAL_LOOP_REMOUNT_DEFERRED: "
                                f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                                f"objective={objective_id!r} reason='readiness_deferred_without_loop'"
                            ),
                            trace=True,
                        )
                    self.status = CampaignControllerStatus.READY
                    self._execution_phase = "CAMPAIGN"
                    self.transition_reason = f"readiness deferred: {evaluated.readiness_reason.value}"
                    diagnostic_print(
                        lambda: f"CAMPAIGN_REFRESH_RETURN: frame={getattr(context, 'frame', None)!r} branch='readiness_deferred' status={self.status.value!r} reason={self.transition_reason!r}",
                        trace=True,
                    )
                    return self.state
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_READINESS_CAPABILITY_MOUNT: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        f"objective={objective_id!r} reason={evaluated.readiness_reason.value!r} "
                        f"action={'preserve_scripted_interaction' if scripted_interaction_boundary else 'mount_targetless_capability'}"
                    ),
                    trace=True,
                )
            self._readiness_recheck_pending = False
            self._pending_readiness_objective_id = None
            if not trainer_battle_unknown:
                self._pending_trainer_handoff = None
            trainer_preparation_owner = _is_trainer_goal(execution.tactical_goal) or getattr(
                evaluated, "trainer_engagement_required", False
            )
            if evaluated.readiness_decision is ReadinessDecision.PREPARE and trainer_preparation_owner:
                ceiling_reached, current_level, ceiling = _trainer_preparation_ceiling_reached(evaluated)
                trainer_readiness = getattr(evaluated, "trainer_readiness", None)
                trainer_floor = getattr(trainer_readiness, "required_hp_ratio", None)
                lowest_hp_ratio = getattr(evaluated, "lowest_hp_ratio", None)
                below_trainer_floor = (
                    isinstance(trainer_floor, (int, float))
                    and not isinstance(trainer_floor, bool)
                    and isinstance(lowest_hp_ratio, (int, float))
                    and not isinstance(lowest_hp_ratio, bool)
                    and lowest_hp_ratio < float(trainer_floor)
                )
                setup_failed = (
                    self._trainer_preparation_setup_failed_objective is not None
                    and self._trainer_preparation_setup_failed_objective == objective_id
                )
                handed_off = self._trainer_preparation_handoff_key == (objective_id, _preparation_party_signature())
                forced_handoff = self._trainer_preparation_force_handoff or setup_failed or handed_off
                declined_checkpoint = getattr(evaluated, "trainer_checkpoint", None)
                if (
                    forced_handoff
                    and not ceiling_reached
                    and str(objective_id).startswith("prepare_")
                    and checkpoint_may_be_declined(declined_checkpoint)
                ):
                    # Preparation could not make this fight a good one (stalled, out of cap room, or setup failing). A hazard is
                    # not a story battle: do not expose it on "the best available line"; avoid it until the party changes.
                    decline_trainer_engagement(
                        getattr(declined_checkpoint, "trainer_affordance_id", None), _preparation_party_signature()
                    )
                    self._trainer_preparation_force_handoff = False
                    self._trainer_preparation_handoff_key = None
                    self._trainer_preparation_checkpoint_key = None
                    self._trainer_preparation_last_target = None
                    self._trainer_preparation_stalled_rounds = 0
                    # The decline consumes the failed-setup state that forced it. Left set, the next refresh declined the same trainer again,
                    # every frame, for 10,569 frames (live run supervised_1201_110558), and re-selection never moved on.
                    self._trainer_preparation_setup_failed_objective = None
                    self._trainer_preparation_failure_signature = None
                    self._trainer_preparation_failure_count = 0
                    invalidate = getattr(getattr(self._readiness_provider, "__self__", None), "invalidate", None)
                    if callable(invalidate):
                        invalidate("trainer_engagement_declined")
                    self._refresh_required = True
                    self._refresh_required_reason = "trainer_engagement_declined"
                    self.transition_reason = "trainer engagement declined; re-selecting the objective"
                    self.status = CampaignControllerStatus.READY
                    self._execution_phase = "CAMPAIGN"
                    print_always(
                        lambda: (
                            "CAMPAIGN_TRAINER_ENGAGEMENT_DECLINED: "
                            f"objective={objective_id!r} checkpoint={getattr(declined_checkpoint, 'checkpoint_id', None)!r} "
                            f"trainer={getattr(declined_checkpoint, 'trainer_affordance_id', None)!r} "
                            "action='avoid the trainer until the party changes' "
                            "reason='preparation did not establish a good line and this trainer is not a mandatory battle'"
                        )
                    )
                    return self.state
                if (
                    ceiling_reached or self._trainer_preparation_force_handoff or setup_failed or handed_off
                ) and not below_trainer_floor:
                    # The party has reached the small, general overlevel
                    # allowance for this known trainer.  Do not mount another
                    # grass-training loop merely because a bounded projection
                    # did not produce a terminal proof; the engagement
                    # planner now owns the remaining modeled risk.
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_TRAINER_PREPARATION_CEILING: "
                            f"objective={objective_id!r} current_level={current_level!r} "
                            f"ceiling={ceiling!r} preparation='complete' action='stop_training' "
                            f"handoff='battle_plan' forced={self._trainer_preparation_force_handoff!r} "
                            "reason='continue_with_battle_plan'"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_TRAINER_PREPARATION_CEILING",
                    )
                    evaluated = replace(
                        evaluated,
                        readiness_decision=ReadinessDecision.CONTINUE,
                        readiness_reason=ReadinessReason.TRAINER_PREPARATION_CEILING,
                        preparation_current_level=current_level,
                        preparation_ceiling_level=ceiling,
                    )
                    # The readiness object is also the source rendered in the
                    # campaign snapshot. Republish it after the handoff so
                    # the UI/log cannot retain PREPARE while the controller
                    # has already transferred ownership to battle exposure.
                    context.campaign_readiness_diagnostic = evaluated
                    self._publish_status_for_execution(
                        execution.objective,
                        execution.tactical_goal,
                        f"Trainer preparation ceiling reached ({current_level}/{ceiling}); exposing trainer",
                    )
            if evaluated.readiness_decision is not ReadinessDecision.PREPARE:
                self._trainer_preparation_checkpoint_key = None
                self._trainer_preparation_last_target = None
                self._trainer_preparation_party_signature = None
                self._trainer_preparation_stalled_rounds = 0
                self._trainer_preparation_force_handoff = False
            if evaluated.readiness_decision is ReadinessDecision.PREPARE:
                if evaluated.readiness_reason is ReadinessReason.CAPTURE_PARTY_UNPREPARED:
                    mounted = self._mount_capture_preparation(evaluated, execution, objective_id, plan)
                    if mounted:
                        return self.state
                    # Preparation was ruled out (no safe map, already at the trainer's
                    # level, or no known trainer): let the capture go ahead and the
                    # planner do its best. Ask for a fresh evaluation, which no longer
                    # reports this objective as unprepared.
                    self._refresh_required = True
                    self._refresh_required_reason = "capture_preparation_skipped"
                    self.status = CampaignControllerStatus.READY
                    self._execution_phase = "CAMPAIGN"
                    return self.state
                if (
                    evaluated.readiness_reason is ReadinessReason.TRAINER_ROSTER_CHANGE
                    and monotonic() >= self._roster_prep_suppressed_until
                ):
                    pc_index = getattr(getattr(evaluated, "trainer_readiness", None), "lead_party_index", None)
                    if not isinstance(pc_index, int) or pc_index >= 0:
                        self.status = CampaignControllerStatus.UNKNOWN
                        self._execution_phase = "CAMPAIGN"
                        self._refresh_required = True
                        self._refresh_required_reason = "trainer_roster_plan_unavailable"
                        self.transition_reason = "trainer roster plan is incomplete; retrying"
                        return self.state
                    from .resource_runtime import execute_trainer_roster_preparation

                    self._tactical_loop = execute_trainer_roster_preparation(pc_index)
                    self._roster_prep_active = True
                    self._execution_phase = "PREPARATION"
                    self._recovery_status = None
                    self.current_objective_id = objective_id
                    self.current_tactical_goal = execution.tactical_goal
                    self._tactical_loop_objective_id = objective_id
                    self.status = CampaignControllerStatus.READY
                    self._publish_status_for_execution(
                        execution.objective,
                        execution.tactical_goal,
                        f"Changing roster for known trainer lead (PC slot {pc_index})",
                    )
                    self.transition_reason = f"withdraw trainer lead before {objective_id}"
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_TRAINER_ROSTER_PREPARATION_MOUNTED: "
                            f"objective={objective_id!r} pc_index={pc_index!r}"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_TRAINER_ROSTER_PREPARATION_MOUNTED",
                    )
                    return self.state
                level_cap = self._active_preparation_level_cap()
                preparation = self._trainer_preparation_parameters(evaluated, level_cap=level_cap)
                if preparation is None:
                    # This should only be reachable if a custom readiness
                    # provider reports PREPARE without the checkpoint facts
                    # that make preparation safe. Keep campaign ownership and
                    # wait for a complete observation rather than engaging an
                    # unknown trainer or mounting a blind training route.
                    self.status = CampaignControllerStatus.UNKNOWN
                    self._execution_phase = "CAMPAIGN"
                    self._refresh_required = True
                    self._refresh_required_reason = "trainer_preparation_facts_unavailable"
                    context.campaign_status = CampaignStatus(
                        getattr(execution.objective, "description", None) or objective_id,
                        _campaign_target_for_execution(execution.objective, execution.tactical_goal),
                        "Trainer preparation facts unavailable; retrying autonomously",
                        execution.tactical_goal,
                    )
                    self.transition_reason = "known trainer or level-cap facts unavailable; retrying"
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_TRAINER_PREPARATION_DEFERRED: "
                            f"objective={objective_id!r} reason='checkpoint or active level-cap facts unavailable'"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_TRAINER_PREPARATION_DEFERRED",
                    )
                    return self.state
                training_map, target_level = preparation
                checkpoint_key = (
                    objective_id,
                    getattr(getattr(evaluated, "trainer_checkpoint", None), "checkpoint_id", None),
                    training_map,
                )
                escalating = checkpoint_key == self._trainer_preparation_checkpoint_key
                party_signature = _preparation_party_signature()
                self._trainer_preparation_stalled_rounds, hand_off = _preparation_stall_decision(
                    escalating,
                    self._trainer_preparation_party_signature,
                    party_signature,
                    self._trainer_preparation_stalled_rounds,
                )
                if hand_off:
                    self._trainer_preparation_force_handoff = True
                    self._trainer_preparation_handoff_key = (objective_id, party_signature)
                    self._refresh_required = True
                    self._refresh_required_reason = "trainer_preparation_stalled"
                    self.status = CampaignControllerStatus.READY
                    print_always(
                        lambda: (
                            "CAMPAIGN_TRAINER_PREPARATION_STALLED: "
                            f"objective={objective_id!r} rounds={self._trainer_preparation_stalled_rounds} "
                            f"last_target={self._trainer_preparation_last_target!r} "
                            "action='hand off to the battle plan' reason='two preparation rounds in a row "
                            "changed nothing about the party while the gate still asks for preparation'"
                        )
                    )
                    return self.state
                self._trainer_preparation_party_signature = party_signature
                if escalating:
                    target_level = _escalated_preparation_target(self._trainer_preparation_last_target)
                if level_cap is not None and target_level > level_cap:
                    # The target would pass the active level cap, so more training cannot be
                    # legal. A mandatory trainer with no explicitly safe line is fought on the
                    # best available line (the owner's rule: do its best, do not stop the run);
                    # it used to set BLOCKED ("manual review required") here.
                    self._trainer_preparation_force_handoff = True
                    self._trainer_preparation_handoff_key = (objective_id, party_signature)
                    self._refresh_required = True
                    self._refresh_required_reason = "trainer_preparation_cap_reached"
                    self.status = CampaignControllerStatus.READY
                    print_always(
                        lambda: (
                            "CAMPAIGN_TRAINER_PREPARATION_CAP: "
                            f"objective={objective_id!r} checkpoint={checkpoint_key[1]!r} "
                            f"last_target={self._trainer_preparation_last_target!r} cap={level_cap!r} "
                            "action='hand off to the battle plan' reason='no safe line within the level cap'"
                        )
                    )
                    return self.state
                self._trainer_preparation_checkpoint_key = checkpoint_key
                self._trainer_preparation_last_target = target_level
                self._roster_prep_active = False
                from .resource_runtime import (
                    execute_campaign_preparation,
                    trainer_checkpoint_ready_check,
                )

                self._campaign_plan = plan
                self.interrupted_objective_id = objective_id
                trainer_checkpoint = getattr(evaluated, "trainer_checkpoint", None)
                self._publish_trainer_preparation_targets(objective_id, target_level)
                self._tactical_loop = execute_campaign_preparation(
                    training_map,
                    target_level=target_level,
                    ready_check=(
                        trainer_checkpoint_ready_check(trainer_checkpoint) if trainer_checkpoint is not None else None
                    ),
                )
                self._execution_phase = "PREPARATION"
                self._recovery_status = None
                self.current_objective_id = objective_id
                self.current_tactical_goal = execution.tactical_goal
                self._tactical_loop_objective_id = objective_id
                self.status = CampaignControllerStatus.READY
                self._publish_status_for_execution(
                    execution.objective,
                    execution.tactical_goal,
                    f"Preparing for known trainer battle (target level {target_level})",
                )
                self.transition_reason = f"prepare before {objective_id}"
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_PREPARATION_MOUNTED: "
                        f"objective={objective_id!r} checkpoint={getattr(getattr(evaluated, 'trainer_checkpoint', None), 'checkpoint_id', None)!r} "
                        f"training_map={training_map!r} target_level={target_level!r} cap={level_cap!r} "
                        f"escalated={escalating!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TRAINER_PREPARATION_MOUNTED",
                )
                return self.state
            if (
                evaluated.readiness_decision is ReadinessDecision.RECOVER
                and evaluated.readiness_reason is ReadinessReason.OPPORTUNISTIC_RECOVERY
                and _restock_owns_mart_transaction(execution, evaluated)
            ):
                # Once a restock capability has entered a Mart, its purchase
                # and exit dialogue are one transaction.  Opportunistic
                # recovery may wait for that transaction to finish; otherwise
                # the controller can send the capability back out of the Mart
                # and immediately route back in for the same purchase.
                self._campaign_plan = CampaignPlan(
                    objective_id,
                    readiness_decision=ReadinessDecision.CONTINUE,
                    readiness_reason=ReadinessReason.OPPORTUNISTIC_ROUTE_UNAVAILABLE,
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RESTOCK_RECOVERY_DEFERRED: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        f"objective={objective_id!r} map={evaluated.current_map!r} "
                        "reason='complete_mart_transaction_before_opportunistic_recovery'"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_RESTOCK_RECOVERY_DEFERRED",
                )
            elif evaluated.readiness_decision is ReadinessDecision.RECOVER:
                stop = plan.recovery_stop
                route_analysis = getattr(readiness_input, "route_analysis", None)
                analysis_candidates = tuple(getattr(route_analysis, "candidates", ()) or ())
                critical_recovery = getattr(getattr(evaluated, "readiness_reason", None), "value", None) in {
                    ReadinessReason.CRITICAL_PARTY_HP.value,
                    ReadinessReason.NO_USABLE_POKEMON.value,
                    ReadinessReason.FAINTED_PARTY_MEMBER.value,
                    ReadinessReason.POISONED_PARTY.value,
                    ReadinessReason.STATUS_CONDITION.value,
                    ReadinessReason.RETREAT_RESERVE.value,
                    ReadinessReason.RETREAT_RESERVE.value,
                }
                eligible_candidates = tuple(
                    candidate
                    for candidate in analysis_candidates
                    if getattr(candidate, "reachable", False)
                    and getattr(candidate, "first_route", None) is not None
                    and (
                        critical_recovery
                        or (
                            getattr(candidate, "total_cost", None) is not None
                            and getattr(candidate, "detour", None) is not None
                        )
                    )
                )
                observed_recovery = getattr(readiness_input, "recovery", None)
                observed_route = getattr(observed_recovery, "route", None)
                selected_route = getattr(stop, "route", None) if stop is not None else None
                selected_metrics = getattr(selected_route, "metrics", None)
                fallback_selected = stop is not None and observed_route is not None and selected_route is observed_route
                print_recovery_plan(
                    objective_id=objective_id,
                    decision=getattr(evaluated.readiness_decision, "value", str(evaluated.readiness_decision)),
                    reason=getattr(getattr(evaluated, "readiness_reason", None), "value", None),
                    route_analysis_candidates=len(analysis_candidates),
                    route_analysis_eligible=len(eligible_candidates),
                    observed_route_available=observed_route is not None,
                    observed_center_available=getattr(observed_recovery, "center_available", None),
                    observed_healing_source_available=getattr(observed_recovery, "healing_source_available", None),
                    observed_safe_to_reach=getattr(observed_recovery, "safe_to_reach_center", None),
                    observed_destination=getattr(observed_recovery, "center_location", None),
                    stop_present=stop is not None,
                    stop_destination=getattr(stop, "destination", None) if stop is not None else None,
                    stop_route_actions=(
                        len(getattr(selected_route, "actions", ())) if selected_route is not None else None
                    ),
                    stop_route_cost=getattr(selected_metrics, "total_route_cost", None),
                    stop_execution_kind=(getattr(stop, "execution_kind", None) if stop is not None else None),
                    detail=(
                        "using completed recovery route fallback; parent route will be replanned after healing"
                        if fallback_selected
                        else (
                            "using route-analysis recovery candidate"
                            if stop is not None and getattr(stop, "execution_kind", "center_route") == "center_route"
                            else (
                                "using explicitly selected field recovery item"
                                if stop is not None
                                else "no executable RecoveryStop was composed"
                            )
                        )
                    ),
                )
                self._campaign_plan = plan
                self.interrupted_objective_id = objective_id
                self._accepted_recovery_objective_id = objective_id
                if _restock_transaction_is_active():
                    context.campaign_restock_phase = "recovery_active"
                if stop is None:
                    print_recovery_handoff(
                        phase="mount_blocked",
                        objective_id=objective_id,
                        execution_phase=self._execution_phase,
                        detail="readiness accepted recovery but supplied no executable RecoveryStop",
                    )
                    if (
                        evaluated.game_state != "OVERWORLD"
                        or evaluated.overworld_availability is not None
                        and evaluated.overworld_availability.value != "known"
                    ):
                        # A contradictory recovery result can still be
                        # supplied by a stale/custom readiness provider at a
                        # battle or script boundary.  Preserve campaign
                        # ownership and ask for a stable re-observation; do
                        # not turn the absence of a route into a fallback
                        # Center selection.
                        # A forced retry has already consumed the one
                        # compatibility re-observation. If the second
                        # observation is still contradictory, wait for a new
                        # lifecycle event instead of refreshing every frame.
                        self._readiness_recheck_pending = not forced_readiness_recheck
                        self._pending_readiness_objective_id = objective_id if self._readiness_recheck_pending else None
                        self.status = CampaignControllerStatus.READY
                        self._execution_phase = "CAMPAIGN"
                        self._publish_campaign_status("Recovery deferred; re-evaluating campaign readiness")
                        self.transition_reason = (
                            "recovery deferred: "
                            f"{evaluated.readiness_reason.value if evaluated.readiness_reason else 'recovery requested'}; "
                            "OVERWORLD_UNAVAILABLE (overworld observation unavailable)"
                        )
                        return self.state
                    # A missing stop is a retryable autonomous safety
                    # boundary. The controller must keep ownership while a
                    # fresh resource/route observation is obtained.
                    self.status = CampaignControllerStatus.UNKNOWN
                    self._execution_phase = "CAMPAIGN"
                    self._recovery_status = "RETRYABLE_UNAVAILABLE"
                    self._refresh_required = True
                    self._refresh_required_reason = "recovery_stop_unavailable"
                    context.campaign_status = recovery_status(None, "Recovery route unavailable; retrying autonomously")
                    self.transition_reason = "campaign planner produced no executable recovery stop; retrying"
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_RECOVERY_PLAN_UNAVAILABLE: "
                            f"controller_id={id(self)!r} objective={objective_id!r} "
                            "fallback='disabled'"
                        ),
                        trace=True,
                    )
                    return self.state
                diagnostic_print(
                    lambda: "recovery_start: "
                    + json.dumps(
                        {
                            "objective_id": objective_id,
                            "execution_phase": "RECOVERY",
                            "readiness_decision": evaluated.readiness_decision.value,
                            "readiness_reason": evaluated.readiness_reason.value,
                        },
                        sort_keys=True,
                        default=str,
                    ),
                    trace=True,
                )
                try:
                    route_origin = getattr(stop, "route_origin", None)
                    current_location = (evaluated.current_map, evaluated.current_coordinates)
                    if route_origin is not None and not _campaign_locations_match(route_origin, current_location):
                        # The worker planned this route from a different tile.
                        # Reusing it would make the first movement action point
                        # at stale local geometry, so invalidate readiness and
                        # obtain a fresh route from the live origin.
                        self._tactical_loop = None
                        self._tactical_loop_objective_id = None
                        self._campaign_plan = CampaignPlan(objective_id)
                        self._accepted_recovery_objective_id = None
                        self.interrupted_objective_id = None
                        self._execution_phase = "CAMPAIGN"
                        self._recovery_status = "RETRYABLE_UNAVAILABLE"
                        self._advisory_route_polling = False
                        self._refresh_required = True
                        self._refresh_required_reason = "stale_recovery_route_origin"
                        scheduler = getattr(self._readiness_provider, "__self__", None)
                        invalidate = getattr(scheduler, "invalidate", None)
                        if callable(invalidate):
                            invalidate("stale_recovery_route_origin")
                        self.status = CampaignControllerStatus.UNKNOWN
                        context.campaign_status = recovery_status(
                            None,
                            "Recovery route became stale; recalculating from current location",
                        )
                        self.transition_reason = (
                            "discarded stale recovery route: " f"origin={route_origin!r} current={current_location!r}"
                        )
                        diagnostic_print(
                            lambda: (
                                "CAMPAIGN_RECOVERY_ROUTE_STALE: "
                                f"objective={objective_id!r} origin={route_origin!r} "
                                f"current={current_location!r} action='recalculate'"
                            ),
                            trace=True,
                            prefix="CAMPAIGN_RECOVERY_ROUTE_STALE",
                        )
                        return self.state
                    selected_route = getattr(stop, "route", None)
                    selected_metrics = getattr(selected_route, "metrics", None)
                    print_recovery_handoff(
                        phase="mount_requested",
                        objective_id=objective_id,
                        execution_phase=self._execution_phase,
                        destination=getattr(stop, "destination", None),
                        source_id=getattr(getattr(stop, "healing_source", None), "source_id", None),
                        route_actions=(
                            len(getattr(selected_route, "actions", ())) if selected_route is not None else None
                        ),
                        route_cost=getattr(selected_metrics, "total_route_cost", None),
                        detail="controller accepted completed recovery route",
                    )
                    if self._recovery_factory is None:
                        raise RuntimeError("recovery factory is unavailable")
                    self._tactical_loop = self._recovery_factory(stop)
                    diagnostic_print(
                        lambda: f"CAMPAIGN_RECOVERY_GENERATOR: event=created controller_id={id(self)!r} loop_id={id(self._tactical_loop)!r} frame={getattr(context, 'frame', None)!r}",
                        trace=True,
                    )
                    diagnostic_print(
                        lambda: f"CAMPAIGN_RECOVERY_FACTORY: evaluation_id={id(evaluated)} invoked=True method={getattr(self._recovery_factory, '__name__', type(self._recovery_factory).__name__)}",
                        trace=True,
                    )
                except Exception as error:
                    self._tactical_loop = None
                    print_recovery_handoff(
                        phase="mount_failed",
                        objective_id=objective_id,
                        execution_phase=self._execution_phase,
                        destination=getattr(stop, "destination", None),
                        detail=f"recovery factory failed: {type(error).__name__}: {error}",
                    )
                    if getattr(error, "run_lost", False):
                        self._terminal(
                            CampaignExecutionResult(
                                execution.objective,
                                CampaignExecutionStatus.FAILED,
                                f"run lost during recovery: {error}",
                                execution.execution_id,
                            ),
                            CampaignControllerStatus.RUN_LOST,
                        )
                        return self.state
                    self.status = CampaignControllerStatus.UNKNOWN
                    self._execution_phase = "CAMPAIGN"
                    self._recovery_status = "RETRYABLE_UNAVAILABLE"
                    self._refresh_required = True
                    self._refresh_required_reason = "recovery_factory_exception"
                    context.campaign_status = recovery_status(None, "Recovery unavailable; retrying autonomously")
                    self.transition_reason = f"recovery unavailable; retrying: {error}"
                    diagnostic_print(
                        lambda: f"CAMPAIGN_REFRESH_RETURN: frame={getattr(context, 'frame', None)!r} branch='recovery_unavailable' status={self.status.value!r} reason={self.transition_reason!r}",
                        trace=True,
                    )
                    return self.state
                self._execution_phase = "RECOVERY"
                self._recovery_status = "ACTIVE"
                self._wild_battle_recovery_pending = False
                self._advisory_route_polling = False
                self._recovery_keyerror_retries = 0
                self.current_objective_id = objective_id
                self.current_tactical_goal = execution.tactical_goal
                self._tactical_loop_objective_id = objective_id
                self.status = CampaignControllerStatus.READY
                context.campaign_status = recovery_status(None, "Recovery planned")
                self.transition_reason = f"recover before {objective_id}"
                print_recovery_handoff(
                    phase="route_mounted",
                    objective_id=objective_id,
                    execution_phase=self._execution_phase,
                    destination=getattr(stop, "destination", None),
                    source_id=getattr(getattr(stop, "healing_source", None), "source_id", None),
                    loop_id=id(self._tactical_loop),
                    detail="recovery generator mounted; awaiting first executable action",
                )
                diagnostic_print(
                    lambda: f"CAMPAIGN_REFRESH_RETURN: frame={getattr(context, 'frame', None)!r} branch='recovery_mounted' status={self.status.value!r} reason={self.transition_reason!r}",
                    trace=True,
                )
                return self.state
        elif self._readiness_recheck_pending:
            # A lifecycle event can arrive while an opening targetless
            # capability owns the controller.  That capability has no
            # meaningful overworld readiness input, so retaining the pending
            # flag would force ``step()`` to refresh every frame forever.
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_READINESS_RECHECK_DISCARDED: "
                    f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                    f"objective={objective_id!r} reason='readiness_not_applicable'"
                ),
                trace=True,
                prefix="CAMPAIGN_READINESS_RECHECK_DISCARDED",
            )
            self._readiness_recheck_pending = False
            self._pending_readiness_objective_id = None
        if (
            self.current_objective_id != objective_id
            or self.current_tactical_goal != execution.tactical_goal
            or self._tactical_loop is None
        ):
            self.current_objective_id = objective_id
            self.current_tactical_goal = execution.tactical_goal
            old_loop_id = id(self._tactical_loop) if self._tactical_loop else None
            old_loop_objective = self._tactical_loop_objective_id
            self._tactical_loop = (
                self._capability_with_scene_lead(execution)
                if execution.capability is not None
                else self._tactical_loop_factory(execution.tactical_goal)
            )
            self._tactical_loop_objective_id = objective_id
            self._deferred_handoff_requires_refresh = False
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TACTICAL_LOOP_BOUNDARY: "
                    f"controller_id={id(self)!r} old_loop_id={old_loop_id!r} old_objective={old_loop_objective!r} "
                    f"new_loop_id={id(self._tactical_loop)!r} new_objective={objective_id!r} reason='mount_or_replace'"
                ),
                trace=True,
            )
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TACTICAL_LOOP_CREATED: "
                    f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                    f"loop_id={id(self._tactical_loop)!r} objective={objective_id!r} "
                    f"tactical_goal={execution.tactical_goal!r} phase={self._execution_phase!r} "
                    f"status={self.status.value!r} map={readiness_map!r} coordinates={readiness_coordinates!r}"
                ),
                trace=True,
            )
            self._publish_campaign_status("Campaign objective selected")
            self.transition_reason = f"selected {objective_id}"
        self.status = CampaignControllerStatus.READY
        return self.state

    def _retry_recovery_after_keyerror(self, error: KeyError) -> bool:
        """Remount the planner-owned recovery stop after a transient read.

        Recovery generators are deliberately discarded after an exception:
        resuming one could replay an input after the ROM has moved to a new
        interaction state.  The immutable CampaignPlan supplies the exact
        destination again, so this retry does not reopen recovery selection or
        choose a different healing source.
        """
        if (
            self._recovery_keyerror_retries >= _RECOVERY_KEYERROR_RETRY_LIMIT
            or self._campaign_plan is None
            or self._campaign_plan.recovery_stop is None
            or self._recovery_factory is None
        ):
            return False

        failed_loop = self._tactical_loop
        failed_loop_id = id(failed_loop) if failed_loop is not None else None
        stop = self._campaign_plan.recovery_stop
        self._recovery_keyerror_retries += 1
        if failed_loop is not None:
            close = getattr(failed_loop, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as close_error:
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_RECOVERY_RETRY_CLOSE_FAILURE: "
                            f"controller_id={id(self)!r} loop_id={failed_loop_id!r} "
                            f"exception_type={type(close_error).__name__!r} exception={close_error!r}"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_RECOVERY_RETRY_CLOSE_FAILURE",
                    )
        try:
            self._tactical_loop = self._recovery_factory(stop)
        except Exception as remount_error:
            self._tactical_loop = None
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_RECOVERY_RETRY_MOUNT_FAILURE: "
                    f"controller_id={id(self)!r} attempt={self._recovery_keyerror_retries!r} "
                    f"exception_type={type(remount_error).__name__!r} exception={remount_error!r} "
                    f"traceback={traceback.format_exc()!r}"
                ),
                trace=True,
                prefix="CAMPAIGN_RECOVERY_RETRY_MOUNT_FAILURE",
            )
            return False

        self._execution_phase = "RECOVERY"
        self._recovery_status = "ACTIVE"
        self.status = CampaignControllerStatus.READY
        self._tactical_loop_objective_id = self.current_objective_id
        retry_intent = (
            "Recovery retrying after transient KeyError "
            f"({self._recovery_keyerror_retries}/{_RECOVERY_KEYERROR_RETRY_LIMIT})"
        )
        context.campaign_status = recovery_status(None, retry_intent)
        self.transition_reason = (
            "recovery observation raised transient KeyError; "
            f"remounted attempt {self._recovery_keyerror_retries}/{_RECOVERY_KEYERROR_RETRY_LIMIT}"
        )
        diagnostic_print(
            lambda: (
                "CAMPAIGN_RECOVERY_RETRY: "
                f"frame={getattr(context, 'frame', None)!r} "
                f"controller_id={id(self)!r} failed_loop_id={failed_loop_id!r} "
                f"new_loop_id={id(self._tactical_loop)!r} "
                f"attempt={self._recovery_keyerror_retries!r} "
                f"limit={_RECOVERY_KEYERROR_RETRY_LIMIT!r} "
                f"key={error.args!r} traceback={traceback.format_exc()!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_RECOVERY_RETRY",
        )
        return True

    def _record_recovery_failure(self, error: Exception) -> bool:
        """Suppress an identical recovery loop after bounded retries.

        A transient ROM boundary should get a fresh observation and retry. If
        the same objective, exception type, and normalized message recur,
        continuing to remount the same recovery generator only repeats the
        same inputs. Escalate after a small bound so the run remains visible
        and actionable instead of appearing stuck forever.
        """

        if getattr(error, "run_lost", False):
            return False
        normalized = " ".join(str(error).split())
        signature = (
            self.current_objective_id,
            type(error).__name__,
            normalized,
            (
                getattr(self._campaign_plan.recovery_stop, "destination", None)
                if self._campaign_plan is not None and self._campaign_plan.recovery_stop is not None
                else None
            ),
        )
        if signature == self._recovery_failure_signature:
            self._recovery_failure_repeats += 1
        else:
            self._recovery_failure_signature = signature
            self._recovery_failure_repeats = 1
        diagnostic_print(
            lambda: (
                "CAMPAIGN_RECOVERY_FAILURE: "
                f"objective={self.current_objective_id!r} exception_type={type(error).__name__!r} "
                f"exception={normalized!r} repeated={self._recovery_failure_repeats!r} "
                f"limit={_RECOVERY_FAILURE_ESCALATION_LIMIT!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_RECOVERY_FAILURE:",
        )
        if self._recovery_failure_repeats == 1:
            # Always logged (not only under --trace): run 163259 reached BLOCKED and nothing outside the trace said what recovery had been doing.
            print_always(
                lambda: (
                    "CAMPAIGN_RECOVERY_FAILURE_FIRST: "
                    f"objective={self.current_objective_id!r} error={type(error).__name__}: {normalized} "
                    f"phase={self._execution_phase!r} recovery_status={self._recovery_status!r} "
                    f"loop_mounted={self._tactical_loop is not None} "
                    f"loop_cleared_by={self.__dict__.get('_loop_cleared_by', 'never mounted')!r}"
                )
            )
        if self._recovery_failure_repeats < _RECOVERY_FAILURE_ESCALATION_LIMIT:
            return False
        print_always(
            lambda: (
                "CAMPAIGN_RECOVERY_ESCALATED_STATE: "
                f"objective={self.current_objective_id!r} repeated={self._recovery_failure_repeats!r} "
                f"loop_cleared_by={self.__dict__.get('_loop_cleared_by', 'never mounted')!r} signature={signature!r}"
            )
        )
        from modules.state_capture import capture_stall_state

        capture_stall_state("recovery_escalated")  # the state the blocked controller is standing in, replayable offline
        self._tactical_loop = None
        self._execution_phase = "BLOCKED"
        self._recovery_status = "ESCALATED"
        self._accepted_recovery_objective_id = None
        self.status = CampaignControllerStatus.BLOCKED
        self._refresh_required = False
        self.transition_reason = (
            "recovery failed repeatedly with the same signature; autonomous retries paused: "
            f"{type(error).__name__}: {normalized}"
        )
        context.campaign_status = recovery_status(None, "Recovery failed repeatedly; autonomous retry paused")
        print_recovery_failure(
            method="campaign recovery",
            error=f"{type(error).__name__}: {normalized}",
            repeated=self._recovery_failure_repeats,
            escalated=True,
        )
        diagnostic_print(
            lambda: (
                "CAMPAIGN_RECOVERY_ESCALATED: "
                f"objective={self.current_objective_id!r} repeated={self._recovery_failure_repeats!r} "
                f"signature={signature!r} reason={self.transition_reason!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_RECOVERY_ESCALATED:",
        )
        return True

    def _observe_mounted_stall(self, result) -> None:
        """Report a mounted capability that makes no visible progress for a long time.

        The idle watchdog only fires with nothing mounted.  A mounted capability
        can also wait forever, for example on a goal whose search failed, and
        until now that was completely silent.  This is a log record only; it
        changes no behavior.
        """

        watchdog = getattr(self, "_stall_watchdog", None)
        if watchdog is None:
            watchdog = self._stall_watchdog = _ProgressWatchdog(
                first_report_after=_STALL_FIRST_REPORT_AFTER_SECONDS,
                repeat_every=_STALL_REPEAT_EVERY_SECONDS,
                clock=active_game_seconds,
                min_wall_seconds=_WATCHDOG_MIN_WALL_SECONDS,
            )
            self._player_sample = None
            self._exp_sample = None
            self._player_sample_age = _PLAYER_SAMPLE_EVERY
        if not hasattr(self, "_exp_sample"):
            self._exp_sample = None
        # Time between controller steps: a step that blocks (a long search on the frame thread) delays the watchdog
        # itself, which is how run 28's 180 s threshold reported at 438 s. The records carry the largest gap.
        now = monotonic()
        battle_now = battle_wall_seconds()
        previous_call = getattr(self, "_stall_last_call", None)
        if previous_call is not None:
            # Time spent inside a battle is not controller idleness: the controller is not stepped during one.
            gap = now - previous_call - max(0.0, battle_now - getattr(self, "_stall_battle_wall", battle_now))
            self._stall_max_gap = max(getattr(self, "_stall_max_gap", 0.0), gap)
        self._stall_last_call = now
        self._stall_battle_wall = battle_now
        mounted = self._tactical_loop is not None
        if mounted:
            self._player_sample_age += 1
            if self._player_sample_age >= _PLAYER_SAMPLE_EVERY:
                self._player_sample_age = 0
                self._player_sample = _sample_player_location()
                self._exp_sample = _sample_party_exp()
        stalled_seconds = watchdog.observe(
            (
                self._execution_phase,
                result.status.value,
                self.transition_reason,
                self.current_objective_id,
                repr(self.current_tactical_goal),
                self._player_sample,
                self._exp_sample,
            ),
            active=mounted,
        )
        if stalled_seconds is None:
            return
        max_gap_for_report = getattr(self, "_stall_max_gap", 0.0)
        self._stall_max_gap = 0.0
        self._stall_max_gap_reported = max_gap_for_report
        blocked_step = stalled_seconds > 0 and max_gap_for_report >= _BLOCKED_STEP_SHARE * stalled_seconds
        if blocked_step and self._execution_phase in {"PREPARATION", "RECOVERY"}:
            # The "no change" time is one step that did not return (run 33: a 229 s synchronous trainer evaluation
            # inside one controller step), not a capability that stopped making progress. Handing off would abandon
            # a preparation or recovery that was working, so report it and start the clock again.
            print_always(
                lambda: (
                    "CAMPAIGN_CONTROLLER_BLOCKED_STEP: "
                    f"phase={self._execution_phase!r} objective={self.current_objective_id!r} "
                    f"seconds={stalled_seconds:.0f} max_step_gap={max_gap_for_report:.0f}s "
                    "action='no_handoff: one blocked step, not a stalled capability'"
                )
            )
            self._stall_watchdog = None
            return
        if self._execution_phase == "PREPARATION" and stalled_seconds >= _PREPARATION_STALL_HANDOFF_SECONDS:
            # Training that is neither moving nor earning experience is not progressing. Hand off to the battle plan
            # (the same handoff the unchanged-party stall uses) instead of waiting, and say so.
            print_always(
                lambda: (
                    "CAMPAIGN_TRAINER_PREPARATION_STALLED: "
                    f"objective={self.current_objective_id!r} seconds={stalled_seconds:.0f} "
                    f"player={self._player_sample!r} exp={self._exp_sample!r} "
                    f"max_step_gap={max_gap_for_report:.0f}s handoff='battle_plan' source='watchdog'"
                )
            )
            self._close_tactical_loop("preparation_stalled_watchdog")
            self._trainer_preparation_force_handoff = True
            self._execution_phase = "CAMPAIGN"
            self._refresh_required = True
            self._refresh_required_reason = "trainer_preparation_stalled"
            self.status = CampaignControllerStatus.READY
            self._stall_watchdog = None
            return
        if self._execution_phase == "RECOVERY" and stalled_seconds >= _RECOVERY_STALL_HANDOFF_SECONDS:
            handoffs = getattr(self, "_recovery_stall_handoffs", None)
            if handoffs is None:
                handoffs = self._recovery_stall_handoffs = {}
            used = handoffs.get(self.current_objective_id, 0)
            if used < _RECOVERY_STALL_MAX_HANDOFFS:
                # A recovery route that is neither moving the avatar nor changing anything is not recovering
                # (run 32 sat 7 minutes after "route_mounted" with goal=None). Drop it and plan again, a bounded
                # number of times per objective, and say where it was waiting.
                handoffs[self.current_objective_id] = used + 1
                print_always(
                    lambda: (
                        "CAMPAIGN_RECOVERY_STALLED: "
                        f"objective={self.current_objective_id!r} seconds={stalled_seconds:.0f} "
                        f"player={self._player_sample!r} max_step_gap={max_gap_for_report:.0f}s "
                        f"handoff={used + 1}/{_RECOVERY_STALL_MAX_HANDOFFS} action='drop_route_and_replan' "
                        f"{_stall_context(self)}"
                    )
                )
                self._close_tactical_loop("recovery_stalled_watchdog")
                self._execution_phase = "CAMPAIGN"
                self._recovery_status = None
                self._refresh_required = True
                self._refresh_required_reason = "recovery_stalled"
                self.status = CampaignControllerStatus.READY
                self._stall_watchdog = None
                return
        print_always(
            lambda: (
                "CAMPAIGN_CONTROLLER_STALLED: a capability is mounted but nothing has changed "
                f"for {stalled_seconds:.0f} seconds phase={self._execution_phase!r} "
                f"status={result.status.value!r} objective={self.current_objective_id!r} "
                f"goal={self.current_tactical_goal!r} player={self._player_sample!r} "
                f"max_step_gap={max_gap_for_report:.0f}s reason={self.transition_reason!r} "
                f"{_stall_context(self)}"
            ),
        )
        # Save the failing state for offline replay, as the no-progress, loop and battle stalls do (run 221604 stalled in Petalburg Woods with
        # nothing on disk to replay, so its cause could not be separated from the earlier crossing of the same Woods).
        from modules.state_capture import capture_stall_state

        capture_stall_state("controller_stalled")

    def _current_tactical_failure(self):
        """The last tactical failure, only while it belongs to the objective being run.

        ``_tactical_failure_last`` is a diagnostic record and was never cleared: run 113248's stall report still carried an earlier objective's
        ``No legal route`` failure from before the Woods were completed. It drives no decision; it must not mislead the report either.
        """

        last = getattr(self, "_tactical_failure_last", None)
        if last is None or last[0] != self.current_objective_id:
            return None
        return last

    def _note_tactical_failure(self, error: BaseException) -> None:
        """Make a repeated tactical failure visible and stop it from spinning every frame.

        A capability that raises (for example a navigation target that no legal route reaches under trainer
        avoidance) is remounted by the next refresh and fails again. Run 33 sat in Petalburg Woods for 5.5 minutes
        that way with nothing logged, because the failure was a trace-only record and the state flipped between
        "failed" and "selected" so neither watchdog saw an unchanged state. The failure is now reported on its first
        occurrence and each doubling, and repeats back off before the retry. Behavior is otherwise unchanged.
        """

        signature = (self.current_objective_id, type(error).__name__, str(error)[:160])
        streaks = getattr(self, "_tactical_failure_streaks", None)
        if streaks is None or getattr(self, "_tactical_failure_last", None) != signature:
            streaks = self._tactical_failure_streaks = {}
        self._tactical_failure_last = signature
        count = streaks[signature] = streaks.get(signature, 0) + 1
        if count & (count - 1) == 0:  # 1, 2, 4, 8, ...
            # The calls that raised it, innermost first: supervised run 11 failed the same plan six times and the record could not say which call.
            frames = traceback.extract_tb(error.__traceback__)[-6:] if error.__traceback__ else []
            where = " <- ".join(f"{frame.name}:{frame.lineno}" for frame in reversed(frames)) or "unknown"
            print_always(
                lambda: (
                    "CAMPAIGN_TACTICAL_EXCEPTION: "
                    f"objective={self.current_objective_id!r} repeats={count} "
                    f"error={type(error).__name__}: {str(error)[:300]} "
                    f"where={where!r} "
                    f"goal={self.current_tactical_goal!r} "
                    f"{_stall_context(self)}"
                )
            )
        if count >= _PLANNING_DEAD_END_AFTER and self._note_planning_dead_end(signature, error, count):
            pass
        if count >= _OPTIONAL_OBJECTIVE_ABANDON_AFTER and _block_failing_optional_objective(self, error, count):
            return
        if _note_pickup_travel_failure(self, error):
            return
        if count >= _TACTICAL_FAILURE_BACKOFF_AFTER:
            delay = min(_TACTICAL_FAILURE_BACKOFF_MAX_SECONDS, 2.0 ** (count - _TACTICAL_FAILURE_BACKOFF_AFTER + 1))
            self._refresh_required = False
            self._deferred_refresh_at = monotonic() + delay
            self.transition_reason = (
                f"tactical execution failed {count} times with the same error; retrying in {delay:.0f}s: "
                f"{type(error).__name__}: {str(error)[:120]}"
            )

    def _observe_objective_oscillation(self, selection) -> None:
        """Log and break two objectives that keep replacing each other with no progress (``oscillation_guard``); never raises."""

        try:
            guard = getattr(self, "_oscillation_guard", None)
            if guard is None:
                from modules.nuzlocke.oscillation_guard import OscillationGuard

                guard = self._oscillation_guard = OscillationGuard()
            objective_id = getattr(getattr(selection, "objective", None), "objective_id", None)
            if _battle_in_progress():
                return  # a battle is the work being done: experience only changes when it ends, so selections during it say nothing
            found = guard.observe(
                objective_id,
                (self._progress_signature, _party_experience_total(), _player_position_key(), _resource_progress_key()),
                getattr(context, "frame", None),
            )
            if found is None:
                return
            resolved = {
                name: _set_aside_objective(self, name, f"{found.kind} with {found.commit_to}")
                for name in found.give_ups
            }
            print_always(
                lambda: (
                    f"CAMPAIGN_OBJECTIVE_OSCILLATION: kind={found.kind!r} {found.describe()} resolved={resolved!r} "
                    + (
                        "action='planning problem: the frontier was alternating, not failing'"
                        if found.kind == "swap"
                        else "action='planning dead end: handoffs repeated with no progress'"
                    )
                    + (
                        ""
                        if any(resolved.values())
                        else " unresolved='nothing optional to set aside; the dead end is on record'"
                    )
                )
            )
            from modules.state_capture import capture_stall_state

            capture_stall_state("objective_oscillation")
        except Exception:  # a guard must never stop planning
            return

    def _note_planning_dead_end(self, signature, error: BaseException, count: int) -> bool:
        """Record, once per failure, that the planner has no legal route and nothing else is changing: a planning dead end, not a stall.

        ``NavigationError: No legal route`` repeating for one objective is a fact about the plan (a route cut the planner has not turned into a
        decision), not about the emulator, so a soft reset cannot change it. Supervised run 160054 sat 650 s and soft-reset twice on exactly that.
        The record names the route-cut evidence the planner holds, so a missing promotion is visible; ``_observe_planning_dead_end`` ends the wait.
        """

        if not (isinstance(error, NavigationError) and str(error).startswith("No legal route")):
            return False
        existing = getattr(self, "_planning_dead_end", None)
        if existing is not None and existing["signature"] == signature:
            return True
        evidence = getattr(context, "campaign_scripted_route", None)
        self._planning_dead_end = {
            "signature": signature,
            "since": active_game_seconds(),
            "sample": getattr(self, "_progress_sample", None),
            "reported": False,
        }
        print_always(
            lambda: (
                "CAMPAIGN_PLANNING_DEAD_END: "
                f"objective={self.current_objective_id!r} repeats={count} error={str(error)[:200]!r} "
                f"route_cut_evidence={getattr(evidence, 'forced_trainer_ids', None)!r} "
                f"evidence_travel={getattr(evidence, 'travel', None)!r} "
                "action='no soft reset (it cannot change a plan); stopping if nothing changes within "
                f"{_PLANNING_DEAD_END_SECONDS:.0f} game seconds'"
            )
        )
        return True

    def _observe_planning_dead_end(self) -> bool:
        """End a planning dead end that nothing has changed for ``_PLANNING_DEAD_END_SECONDS``; ``True`` when it stopped the run.

        The dead end is dropped as soon as the failure changes, the objective changes or the player/party/state sample moves, so a promoted
        trainer engagement (the route-cut evidence) that starts work clears it.
        """

        dead_end = getattr(self, "_planning_dead_end", None)
        if dead_end is None:
            return False
        last = self._current_tactical_failure()
        sample = getattr(self, "_progress_sample", None)
        if last != dead_end["signature"] or sample != dead_end["sample"]:
            self._planning_dead_end = None
            return False
        # New information is not a stall (round 25): a route-cut probe still running, or evidence it has just published, restarts the wait, and
        # the evidence is acted on at once instead of after the failure back-off, so the blocking trainers can be promoted and prepared for.
        from modules.agent_control import route_probe_in_flight

        evidence = getattr(context, "campaign_scripted_route", None)
        if evidence is not None and dead_end.get("evidence") is not evidence:
            dead_end["evidence"] = evidence
            dead_end["since"] = active_game_seconds()
            self._deferred_refresh_at = None
            self._refresh_required = True
            self._refresh_required_reason = "route_cut_evidence"
            # The readiness the controller would reuse was computed without the evidence; ask for a fresh one.
            invalidate = getattr(getattr(self._readiness_provider, "__self__", None), "invalidate", None)
            if callable(invalidate):
                invalidate("route_cut_evidence")
            self._readiness_recheck_pending = True
            print_always(
                lambda: (
                    "CAMPAIGN_PLANNING_DEAD_END_EVIDENCE: "
                    f"objective={self.current_objective_id!r} forced={getattr(evidence, 'forced_trainer_ids', None)!r} "
                    "action='re-plan now with the blocking trainers known'"
                )
            )
            return False
        if route_probe_in_flight() and active_game_seconds() - dead_end["since"] < 4 * _PLANNING_DEAD_END_SECONDS:
            return False
        if dead_end["reported"] or active_game_seconds() - dead_end["since"] < _PLANNING_DEAD_END_SECONDS:
            return False
        dead_end["reported"] = True
        self._report_no_valid_action("planning_dead_end", active_game_seconds() - dead_end["since"], 0)
        return True

    def _observe_no_progress(self) -> None:
        """Report when the avatar, party experience, objective and game state have not changed for minutes.

        The idle and stall watchdogs key on controller state, which a remount loop keeps changing. This one keys only
        on what the game shows, so a silent livelock (run 32 and run 33) is reported with where the controller is.
        """

        watchdog = getattr(self, "_progress_watchdog", None)
        if watchdog is None:
            watchdog = self._progress_watchdog = _ProgressWatchdog(
                first_report_after=_NO_PROGRESS_REPORT_SECONDS,
                repeat_every=_NO_PROGRESS_REPORT_SECONDS,
                clock=active_game_seconds,
                min_wall_seconds=_WATCHDOG_MIN_WALL_SECONDS,
            )
            self._progress_sample_age = _PLAYER_SAMPLE_EVERY
            self._progress_sample = None
        self._progress_sample_age += 1
        if self._progress_sample_age >= _PLAYER_SAMPLE_EVERY:
            self._progress_sample_age = 0
            self._progress_sample = (
                _sample_player_location(),
                _sample_party_exp(),
                _live_game_state(),
                self.current_objective_id,
            )
        if self._observe_planning_dead_end():
            return
        seconds = watchdog.observe(self._progress_sample, active=True)
        confined = False
        revisiting = False
        fruitless = False
        if seconds is None:
            seconds = self._observe_confinement()
            if seconds is None:
                seconds = self._observe_revisit()
                if seconds is None:
                    seconds = self._observe_no_experience()
                    if seconds is None:
                        return
                    fruitless = True
                else:
                    revisiting = True
            else:
                confined = True
        pending_age = background_assessment_age()
        if pending_age is not None and pending_age < BACKGROUND_ASSESSMENT_SECONDS + _PENDING_ASSESSMENT_GRACE_SECONDS:
            # Waiting on wall-clock-bound work that is still inside its budget is not a stall, however many frames
            # an unthrottled emulator ran meanwhile. Past the budget the report fires as usual.
            diagnostic_print(
                lambda: f"CAMPAIGN_NO_PROGRESS_DEFERRED: assessment_age_s={pending_age:.1f} game_seconds={seconds:.0f}",
                trace=True,
            )
            return
        from modules.state_capture import capture_stall_state

        kind = (
            "confined_loop"
            if confined
            else "revisit_loop" if revisiting else "training_without_experience" if fruitless else "no_progress"
        )
        if self._try_soft_reset_for_stall(kind, seconds):
            return
        capture_stall_state(kind)
        print_always(
            lambda: (
                "CAMPAIGN_NO_PROGRESS: "
                + (
                    f"the player kept moving but never left {_CONFINED_MAX_TILES} tiles, gained no experience and kept one objective "
                    if confined
                    else (
                        f"the player kept re-walking the same {len(self._revisit_watchdog._tiles)} tiles ({self._revisit_watchdog._samples} samples; {self._revisit_watchdog.describe()}), gained no experience and kept one objective "
                        if revisiting
                        else (
                            "the preparation gained no party experience, whatever the avatar did, and kept one objective "
                            if fruitless
                            else "nothing the game shows has changed "
                        )
                    )
                )
                + f"for {seconds:.0f} seconds sample={self._progress_sample!r} phase={self._execution_phase!r} "
                f"status={self.status.value!r} refresh_required={self._refresh_required!r} "
                f"refresh_reason={self._refresh_required_reason!r} reason={self.transition_reason!r} "
                f"tactical_failure={self._current_tactical_failure()!r} "
                f"{_stall_context(self)} "
                f"recent_activity=[{recent_activity.summary()}]"
            )
        )

    # A stall's memory, not its position, was the loop: runs 131851, 194517 and 202707 each stalled, and each resume from the captured state (same tile, same
    # party, a fresh process) carried on at once. So the first report of a stall drops the capability and the campaign's remembered failures and re-selects from
    # the live game; the same stall twice within two windows is a real one and is reported (and stops a supervised run) as before.
    _SOFT_RESET_WINDOWS = 2.0

    def _try_soft_reset_for_stall(self, kind: str, seconds: float) -> bool:
        """Drop the mounted capability and the remembered failures once per stall; ``False`` when the stall must be reported instead."""

        sample = getattr(self, "_progress_sample", None)
        game_state = sample[2] if sample is not None and len(sample) > 2 else None
        if str(getattr(game_state, "name", game_state)) != "OVERWORLD":
            return False
        dead_end = getattr(self, "_planning_dead_end", None)
        if dead_end is not None and dead_end["signature"] == self._current_tactical_failure():
            # A planning dead end is reported by ``_observe_planning_dead_end``; a reset forgets the failure and the plan comes back the same.
            return False
        now = active_game_seconds()
        last = getattr(self, "_last_soft_reset_at", None)
        if last is not None and now - last < self._SOFT_RESET_WINDOWS * _CONFINED_WINDOW_SECONDS:
            return False
        from modules.nuzlocke.stall_policy import next_stall_action, stall_signature

        signature = stall_signature(sample)
        action, streak = next_stall_action(
            getattr(self, "_soft_reset_signature", None), getattr(self, "_soft_reset_streak", 0), signature
        )
        if action == "no_valid_action":
            self._last_soft_reset_at = now
            self._report_no_valid_action(kind, seconds, streak)
            return True
        self._soft_reset_signature, self._soft_reset_streak = signature, streak
        self._last_soft_reset_at = now
        from modules.state_capture import capture_stall_state

        capture_stall_state(f"soft_reset_{kind}")
        print_always(
            lambda: (
                "CAMPAIGN_STALL_SOFT_RESET: "
                f"kind={kind!r} seconds={seconds:.0f} objective={self.current_objective_id!r} phase={self._execution_phase!r} "
                f"sample={self._progress_sample!r} action='drop the capability and the remembered failures, then re-select' "
                f"recent_activity=[{recent_activity.summary()}]"
            )
        )
        self._close_tactical_loop("stall_soft_reset")
        # A pickup that is stalling the campaign is given up until the campaign makes progress: the reset below forgets the failures, so the same
        # pickup would be selected again (round 24: 403 selections bouncing between the Mt. Moon B1F and B2F ladder for a Star Piece, then a
        # second stall report that ended the game). Only free pickups: preparation and encounters are what a badge attempt depends on.
        stalled = self.current_objective_id
        if isinstance(stalled, str) and stalled.startswith("collect_item:"):
            _set_aside_objective(self, stalled, f"{kind} stall")
        try:
            from modules.modes.campaign import clear_sticky_engagements
            from modules.nuzlocke import resource_runtime, training_ceiling

            clear_sticky_engagements()
            resource_runtime._engagement_route_failures.clear()
            training_ceiling.reset()
        except (ImportError, AttributeError):
            pass
        context.campaign_scripted_route = None
        self._execution_phase = "CAMPAIGN"
        self.status = CampaignControllerStatus.READY
        self.transition_reason = f"stall soft reset ({kind})"
        for name in ("_confinement_watchdog", "_revisit_watchdog", "_no_experience_watchdog", "_progress_watchdog"):
            setattr(self, name, None)
        self.request_readiness_recheck("stall_soft_reset")
        return True

    def _report_no_valid_action(self, kind: str, seconds: float, soft_resets: int) -> None:
        """The same stall survived ``soft_resets`` soft resets: say so with the rule trace, capture the state and stop (manual mode) instead of resetting again."""

        from modules.state_capture import capture_stall_state

        capture_stall_state(f"no_valid_action_{kind}")
        trace = self._no_valid_action_trace()
        print_always(
            lambda: (
                "CAMPAIGN_NO_VALID_ACTION: "
                f"the campaign has made no progress for {seconds:.0f} seconds ({kind}) and {soft_resets} soft resets did not change it, so the planner keeps "
                "returning no action; a reset cannot fix a logic deadlock. Stopping instead of resetting again. "
                f"objective={self.current_objective_id!r} phase={self._execution_phase!r} sample={self._progress_sample!r} "
                f"rule_trace={trace!r} recent_activity=[{recent_activity.summary()}]"
            )
        )
        context.message = "Campaign stopped: no valid action (CAMPAIGN_NO_VALID_ACTION); see the log."
        try:
            context.set_manual_mode()
        except (AttributeError, RuntimeError, TypeError):
            pass

    def _no_valid_action_trace(self) -> dict:
        """What the rules saw at a no-action stall: the game's interaction phase and script (a message waiting for A looks like a planner stall), the tactical
        failure, the level spread against the band and the last trainer-hunt choice. Never raises."""

        trace: dict = {"tactical_failure": None}
        try:
            trace["tactical_failure"] = self._current_tactical_failure()
        except Exception:
            pass
        try:
            from modules.interaction_state import observe_interaction

            interaction = observe_interaction()
            trace["interaction"] = {
                "phase": getattr(getattr(interaction, "interaction_phase", None), "name", None),
                "script": getattr(interaction, "script_function", None),
                "native": getattr(interaction, "native_function", None),
                "controllable": getattr(interaction, "controllable", None),
            }
        except Exception:
            trace["interaction"] = "unreadable"
        try:
            from modules.nuzlocke.level_band import level_spread
            from modules.pokemon_party import get_party

            levels = {
                str(getattr(p, "nickname", None) or p.species.name): int(p.level)
                for p in get_party()
                if not getattr(p, "is_egg", False)
            }
            trace["level_spread"] = (level_spread(levels), _party_level_band())
            trace["training_targets"] = len(getattr(context, "campaign_training_targets", None) or {})
        except Exception:
            pass
        try:
            from modules.modes.campaign import _hunt_state

            trace["last_hunt_engagement"] = _hunt_state.get("engaged")
        except Exception:
            pass
        trace["trainers_on_map"] = CampaignController._trainer_flags_on_map()
        return trace

    @staticmethod
    def _trainer_flags_on_map() -> dict:
        """Every trainer on the current map with the game's own defeat flag (``True`` defeated, ``False`` not, ``None`` unreadable).

        Read from the ROM's map templates and the live flags, not from the chronicle, so a stall report says which trainers were skipped even when
        no ``trainer_defeated`` entry exists for them (supervised run 160054: Sammy was never fought and cut the only way out of the Forest).
        """

        try:
            from modules.map_data import get_map_data_for_current_position

            found = {}
            for template in getattr(get_map_data_for_current_position(), "objects", ()):
                if getattr(template, "trainer_type", None) in (None, "None", "???"):
                    continue
                try:
                    defeated = bool(template.is_trainer_defeated)
                except Exception:
                    defeated = None
                found[f"{template.local_id}:{getattr(template, 'script_symbol', '')}"] = defeated
            return found
        except Exception:
            return {}

    def _sticky_objective(self, objective):
        """The objective for the loop watchdogs: a moment with no objective (a fight, a handoff) is not a different objective.

        Run 231152 alternated ``complete_petalburg_woods`` and ``None`` 161 times in 26 minutes between two Woods tiles; every flip restarted both loop
        windows, so neither ever reported. Only a different, real objective restarts them.
        """

        if objective is not None:
            self._last_real_objective = objective
        return getattr(self, "_last_real_objective", None)

    def _observe_no_experience(self) -> float | None:
        """Feed the experience-only watchdog from the same sample (once per sample); it applies only while preparing."""

        watchdog = getattr(self, "_no_experience_watchdog", None)
        if watchdog is None:
            watchdog = self._no_experience_watchdog = _NoExperienceWatchdog(
                window=_NO_EXPERIENCE_WINDOW_SECONDS,
                clock=active_game_seconds,
                min_wall_seconds=_WATCHDOG_MIN_WALL_SECONDS,
            )
            self._no_experience_sample_at = None
        sample = self._progress_sample
        if sample is None or self._no_experience_sample_at is sample:
            return None
        self._no_experience_sample_at = sample
        _location, exp, _state, objective = sample
        preparing = self._execution_phase == "PREPARATION" or str(self.current_objective_id or "").startswith(
            "prepare_"
        )
        return watchdog.observe(exp, self._sticky_objective(objective), preparing=preparing)

    def _observe_revisit(self) -> float | None:
        """Feed the revisit watchdog from the same sample as the confinement watchdog (once per sample)."""

        watchdog = getattr(self, "_revisit_watchdog", None)
        if watchdog is None:
            watchdog = self._revisit_watchdog = _RevisitWatchdog(
                window=_REVISIT_WINDOW_SECONDS,
                clock=active_game_seconds,
                min_wall_seconds=_WATCHDOG_MIN_WALL_SECONDS,
            )
            self._revisit_sample_at = None
        sample = self._progress_sample
        if sample is None or self._revisit_sample_at is sample:
            return None
        self._revisit_sample_at = sample
        location, exp, _state, objective = sample
        return watchdog.observe(location, (exp, self._sticky_objective(objective)))

    def _observe_confinement(self) -> float | None:
        """Feed the confinement watchdog from the sample ``_observe_no_progress`` just took (once per sample, not per frame)."""

        watchdog = getattr(self, "_confinement_watchdog", None)
        if watchdog is None:
            watchdog = self._confinement_watchdog = _ConfinementWatchdog(
                window=_CONFINED_WINDOW_SECONDS,
                max_tiles=_CONFINED_MAX_TILES,
                clock=active_game_seconds,
                min_wall_seconds=_WATCHDOG_MIN_WALL_SECONDS,
            )
            self._confinement_sample_at = None
        sample = self._progress_sample
        if sample is None or self._confinement_sample_at is sample:
            return None
        self._confinement_sample_at = sample
        location, exp, _state, objective = sample
        return watchdog.observe(location, (exp, self._sticky_objective(objective)))

    def step(self) -> CampaignControllerState:
        """Advance one mounted capability and return its current status."""

        diagnostic_print(
            lambda: (
                "CAMPAIGN_CONTROLLER_STEP_ENTRY: "
                f"controller_id={id(self)!r} phase={self._execution_phase!r} "
                f"status={self.status.value!r} tactical_loop_id={id(self._tactical_loop) if self._tactical_loop else None!r}"
            ),
            trace=True,
        )
        step_started = monotonic()
        previous_exit = getattr(self, "_last_step_exit_at", None)
        step_gap = (
            step_started
            - previous_exit
            - max(0.0, battle_wall_seconds() - getattr(self, "_battle_wall_at_exit", battle_wall_seconds()))
            if previous_exit is not None
            else 0.0
        )
        if previous_exit is not None and step_gap >= _STEP_GAP_REPORT_SECONDS:
            # Time spent outside the controller between two steps (the frame loop, a battle, a menu, another
            # mode). Run 28 lost 438 s without a record of where it went.
            print_always(
                lambda: (
                    "CAMPAIGN_CONTROLLER_STEP_GAP: "
                    f"gap_s={step_gap:.1f} phase={self._execution_phase!r} "
                    f"status={self.status.value!r} objective={self.current_objective_id!r} "
                    f"loop_mounted={self._tactical_loop is not None!r} "
                    f"game_state={_live_game_state()!r} "
                    f"bot_mode={getattr(context, 'bot_mode', None)!r}"
                )
            )
        result = self._step_impl()
        step_elapsed = monotonic() - step_started
        self._last_step_exit_at = monotonic()
        self._battle_wall_at_exit = battle_wall_seconds()
        if step_elapsed >= _SLOW_STEP_REPORT_SECONDS:
            print_always(
                lambda: (
                    "CAMPAIGN_CONTROLLER_SLOW_STEP: "
                    f"elapsed_s={step_elapsed:.1f} phase={self._execution_phase!r} status={result.status.value!r} "
                    f"objective={self.current_objective_id!r} loop_mounted={self._tactical_loop is not None!r} "
                    f"refresh_reason={self._refresh_required_reason!r} reason={self.transition_reason!r} "
                    f"suspended_at=[{_suspended_generator_chain(self._tactical_loop)}]"
                )
            )
        self._observe_no_progress()
        self._report_handoff(result)
        watchdog = getattr(self, "_idle_watchdog", None)
        if watchdog is None:
            watchdog = self._idle_watchdog = _ControllerIdleWatchdog()
        idle_frames = watchdog.observe(
            (
                self._execution_phase,
                result.status.value,
                self.transition_reason,
                self.current_objective_id,
            ),
            idle=self._tactical_loop is None,
        )
        self._observe_mounted_stall(result)
        if idle_frames is not None:
            print_always(
                lambda: (
                    "CAMPAIGN_CONTROLLER_IDLE: no capability mounted and state unchanged "
                    f"for {idle_frames} controller steps phase={self._execution_phase!r} "
                    f"status={result.status.value!r} objective={self.current_objective_id!r} "
                    f"refresh_required={self._refresh_required!r} "
                    f"refresh_reason={self._refresh_required_reason!r} "
                    f"reason={self.transition_reason!r}"
                ),
            )
        diagnostic_print(
            lambda: (
                "CAMPAIGN_CONTROLLER_STEP_EXIT: "
                f"controller_id={id(self)!r} phase={self._execution_phase!r} "
                f"status={result.status.value!r} tactical_loop_id={id(self._tactical_loop) if self._tactical_loop else None!r}"
            ),
            trace=True,
        )
        return result

    def _report_handoff(self, result) -> None:
        """Print ``CAMPAIGN_HANDOFF`` when the controller's owner changes (see ``_HandoffLog``). Never raises."""

        try:
            from modules.state_capture import capture_state_for

            capture_state_for(self.current_objective_id)  # a no-op unless POKEBOT_CAPTURE_STATE_AT names this objective
        except Exception:
            pass
        try:
            readiness = getattr(context, "campaign_readiness_diagnostic", None)
            decision = getattr(getattr(readiness, "readiness_decision", None), "value", None)
            reason = getattr(getattr(readiness, "readiness_reason", None), "value", None)
            goal = _goal_description(self.current_tactical_goal)
            signature = (
                self.current_objective_id,
                self._execution_phase,
                self._tactical_loop is not None,
                goal,
                decision,
                reason,
            )
            log = getattr(self, "_handoff_log", None)
            if log is None:
                log = self._handoff_log = _HandoffLog()
            frame = getattr(context, "frame", None)
            report, suppressed, previous = log.changed(signature, frame)
            if not report:
                return
            try:
                from modules.player import get_player_location

                where = get_player_location()
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
                where = None
            print_always(
                lambda: (
                    "CAMPAIGN_HANDOFF: "
                    f"frame={frame!r} at={where!r} objective={signature[0]!r} phase={signature[1]!r} "
                    f"loop={'mounted' if signature[2] else 'none'} goal={signature[3]} "
                    f"readiness={signature[4]}/{signature[5]} status={result.status.value!r} "
                    f"previous={previous!r} suppressed={suppressed}"
                )
            )
        except Exception:  # a log line must never stop the controller
            return

    _POISON_WATCH_EVERY_STEPS = 30

    def _watch_for_new_poison(self) -> None:
        """A member that becomes poisoned while a capability is mounted forces a readiness check (``POISONED_PARTY``) at once.

        Poison drains HP every few steps, and readiness only re-runs at lifecycle boundaries. About 35 capabilities mount their own walker
        (``AgentControlLoop``) and none of them looks at the party, so a member poisoned in a wild fight on the way somewhere kept walking
        (live run 68: Treecko went from 10 to 2 HP with Antidotes in the bag). The controller steps under every one of them, so this is the
        single place that notices. It fires once per NEW poisoning (a member that stays poisoned does not re-trigger); the decision between a
        bag cure and a Center walk stays where it was, in the readiness policy and the campaign planner.
        """

        if self._execution_phase in {"RECOVERY", "RECOVERY_WAIT", "BLOCKED"}:
            self._poison_seen = frozenset()
            return
        self._poison_watch_age = getattr(self, "_poison_watch_age", 0) + 1
        if self._poison_watch_age < self._POISON_WATCH_EVERY_STEPS:
            return
        self._poison_watch_age = 0
        try:
            from modules.battle_strategies._util import BattleStrategyUtil
            from modules.pokemon_party import get_party

            poisoned = frozenset(
                getattr(pokemon, "personality_value", index)
                for index, pokemon in enumerate(get_party())
                if not getattr(pokemon, "is_egg", False)
                and getattr(pokemon, "current_hp", 0) > 0
                and BattleStrategyUtil.is_poisoned(pokemon)
            )
        except (AttributeError, ImportError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
            return
        previously = getattr(self, "_poison_seen", frozenset())
        self._poison_seen = poisoned
        if not (poisoned - previously) or self._tactical_loop is None:
            return
        if self._execution_phase == "PREPARATION":
            # As for a low-health wild battle: preparation owns a nested loop, so drop it and let the refresh decide (cure, Center, or go on).
            self._tactical_loop = None
            self._tactical_loop_objective_id = None
            self._execution_phase = "CAMPAIGN"
            self.status = CampaignControllerStatus.READY
            self.transition_reason = "a member was poisoned; reevaluating recovery"
        self._refresh_required = True
        self._refresh_required_reason = "poison_noticed"
        print_always(
            lambda: (
                "CAMPAIGN_POISON_NOTICED: "
                f"phase={self._execution_phase!r} objective={self.current_objective_id!r} members={len(poisoned)} "
                "action='refresh_for_recovery'"
            )
        )

    def _step_impl(self) -> CampaignControllerState:
        """Perform one controller step across campaign or recovery phases."""

        if self._execution_phase == "BLOCKED" or self.status in {
            CampaignControllerStatus.COMPLETE,
            CampaignControllerStatus.FAILED,
            CampaignControllerStatus.RUN_LOST,
        }:
            return self.state
        battle_transition_active, transition_signature = _campaign_battle_transition_active()
        if battle_transition_active:
            if transition_signature != self._battle_transition_signature:
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_BATTLE_TRANSITION_WAIT: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        f"phase={self._execution_phase!r} status={self.status.value!r} "
                        f"objective={self.current_objective_id!r} reason={transition_signature!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_BATTLE_TRANSITION_WAIT",
                )
                self._battle_transition_signature = transition_signature
            # Keep refresh/recheck requests pending. BattleListener owns the
            # ROM transition and will return control at the first stable field
            # boundary; only then may campaign planning inspect party, map, or
            # route state again. In particular, do not advance recovery or a
            # navigation generator while the battle transition tasks are live.
            return self.state
        self._battle_transition_signature = None
        self._watch_for_new_poison()
        self._prefetch_next_trainer_readiness()
        if self._encounter_stage_retry_waiting():
            return self.state
        if self._execution_phase == "PREPARATION" and self._wild_battle_recovery_pending:
            # Preparation owns a nested encounter loop. A low-health wild
            # battle can return control while that loop is still mounted, so
            # let its next step become the recovery handoff instead of
            # issuing another grass search first.
            old_loop_id = id(self._tactical_loop) if self._tactical_loop is not None else None
            self._tactical_loop = None
            self._tactical_loop_objective_id = None
            self._execution_phase = "CAMPAIGN"
            self._refresh_required = True
            self._refresh_required_reason = "wild_battle_resource_boundary"
            self.status = CampaignControllerStatus.READY
            self.transition_reason = "low-health wild battle returned; reevaluating recovery"
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_PREPARATION_RECOVERY_HANDOFF: "
                    f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                    f"old_loop_id={old_loop_id!r} action='refresh_for_recovery'"
                ),
                trace=True,
                prefix="CAMPAIGN_PREPARATION_RECOVERY_HANDOFF",
            )
        if self._execution_phase == "PREPARATION":
            try:
                if self._tactical_loop is None:
                    raise RuntimeError("trainer preparation has no executable capability")
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_PREPARATION_GENERATOR: event=advance "
                        f"controller_id={id(self)!r} loop_id={id(self._tactical_loop)!r} "
                        f"frame={getattr(context, 'frame', None)!r}"
                    ),
                    trace=True,
                )
                context.campaign_tactical_owner = self._tactical_loop_objective_id or self.current_objective_id
                next(self._tactical_loop)
            except StopIteration:
                completed_loop_id = id(self._tactical_loop) if self._tactical_loop is not None else None
                if self._roster_prep_active:
                    self._roster_prep_active = False
                    self._roster_prep_failures = 0
                self._tactical_loop = None
                self._tactical_loop_objective_id = None
                self._execution_phase = "CAMPAIGN"
                self._refresh_required = True
                self._refresh_required_reason = "trainer_preparation_completed"
                self._trainer_preparation_failure_signature = None
                self._trainer_preparation_failure_count = 0
                self._trainer_preparation_setup_failed_objective = None
                self.status = CampaignControllerStatus.READY
                scheduler = getattr(self._readiness_provider, "__self__", None)
                invalidate = getattr(scheduler, "invalidate", None)
                if callable(invalidate):
                    invalidate("trainer_preparation_completed")
                self._publish_campaign_status("Trainer preparation complete; re-evaluating readiness")
                self.transition_reason = "trainer preparation complete; reevaluating campaign readiness"
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_PREPARATION_COMPLETE: "
                        f"controller_id={id(self)!r} loop_id={completed_loop_id!r} "
                        f"objective={self.current_objective_id!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TRAINER_PREPARATION_COMPLETE",
                )
            except Exception as error:
                self._tactical_loop = None
                self._note_roster_preparation_failure(error)
                self._note_trainer_preparation_failure(error)
                self._tactical_loop_objective_id = None
                # A preparation setup failure (for example a stale route or
                # an unavailable ROM observation) says nothing about the
                # trainer's battle safety. Do not turn repeated setup errors
                # into artificial level escalation on the next refresh.
                self._trainer_preparation_checkpoint_key = None
                self._trainer_preparation_last_target = None
                self._execution_phase = "CAMPAIGN"
                self._refresh_required = True
                self._refresh_required_reason = "trainer_preparation_exception"
                self.status = CampaignControllerStatus.UNKNOWN
                context.campaign_status = CampaignStatus(
                    self.current_objective_id,
                    _campaign_target_for_execution(
                        self.last_selection.objective if self.last_selection is not None else None,
                        self.current_tactical_goal,
                    ),
                    "Trainer preparation failed; retrying autonomously",
                    self.current_tactical_goal,
                )
                self.transition_reason = f"trainer preparation failed; retrying: {error}"
                _report_controller_exception(
                    "trainer_preparation",
                    error,
                    objective=self.current_objective_id,
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_PREPARATION_EXCEPTION: "
                        f"objective={self.current_objective_id!r} error_type={type(error).__name__!r} "
                        f"error={error!r} traceback={traceback.format_exc()!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TRAINER_PREPARATION_EXCEPTION",
                )
            return self.state
        if self._execution_phase == "RECOVERY":
            try:
                if self._tactical_loop is None:
                    raise RuntimeError(
                        "recovery has no executable capability "
                        f"(loop last cleared by {self.__dict__.get('_loop_cleared_by', 'nothing recorded: it was never mounted')})"
                    )
                diagnostic_print(
                    lambda: f"CAMPAIGN_RECOVERY_GENERATOR: event=advance controller_id={id(self)!r} loop_id={id(self._tactical_loop)!r} frame={getattr(context, 'frame', None)!r}",
                    trace=True,
                )
                context.campaign_tactical_owner = self._tactical_loop_objective_id or self.current_objective_id
                next(self._tactical_loop)
            except StopIteration:
                completed_recovery_loop_id = id(self._tactical_loop) if self._tactical_loop is not None else None
                completed_stop = self._campaign_plan.recovery_stop if self._campaign_plan is not None else None
                continuation_route = getattr(completed_stop, "continuation_route", None)
                if continuation_route is not None:
                    # The recovery stop is temporary, but its parent route is
                    # still authoritative until a fresh observation either
                    # adopts its first action or proves that the world changed.
                    context.campaign_continuation_route = (
                        self.current_objective_id,
                        continuation_route,
                    )
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_RECOVERY_HANDOFF: "
                            f"objective={self.current_objective_id!r} "
                            f"continuation_destination={getattr(continuation_route, 'destination', None)!r}"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_RECOVERY_HANDOFF",
                    )
                self._tactical_loop = None
                self._refresh_required = True
                self._refresh_required_reason = "recovery_completed"
                self._execution_phase = "CAMPAIGN"
                self._recovery_status = "COMPLETED"
                self._wild_battle_recovery_pending = False
                self._accepted_recovery_objective_id = None
                self._recovery_keyerror_retries = 0
                self._recovery_failure_signature = None
                self._recovery_failure_repeats = 0
                if _restock_transaction_is_active():
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_RESTOCK_TRANSACTION: "
                            f"phase='campaign_resume' parent_objective="
                            f"{getattr(context, 'campaign_restock_parent_objective_id', None)!r}"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_RESTOCK_TRANSACTION",
                    )
                    context.campaign_restock_phase = "campaign_resume"
                    context.campaign_restock_owner = None
                    context.campaign_restock_parent_objective_id = None
                if self._campaign_plan is not None:
                    self._campaign_plan = self._campaign_plan.complete_active_stop()
                scheduler = getattr(self._readiness_provider, "__self__", None)
                invalidate = getattr(scheduler, "invalidate", None)
                if callable(invalidate):
                    invalidate("recovery_completed")
                self.status = CampaignControllerStatus.READY
                self._publish_campaign_status("Recovery complete; resuming campaign")
                self.transition_reason = "recovery verified; reevaluating campaign readiness"
                diagnostic_print(
                    lambda: f"CAMPAIGN_RECOVERY_COMPLETE: frame={getattr(context, 'frame', None)!r} controller_id={id(self)!r} recovery_loop_id={completed_recovery_loop_id!r} objective={self.current_objective_id!r} invalidation='recovery_completed' resumed_phase={self._execution_phase}",
                    trace=True,
                )
            except Exception as error:
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RECOVERY_EXCEPTION: "
                        f"frame={getattr(context, 'frame', None)!r} "
                        f"emulator_frame={context.emulator.get_frame_count()!r} "
                        f"controller_id={id(self)!r} "
                        f"recovery_loop_id={id(self._tactical_loop) if self._tactical_loop else None!r} "
                        f"exception_type={type(error).__name__!r} exception={str(error)!r} "
                        f"exception_repr={error!r} phase={self._execution_phase!r} "
                        f"status={self.status.value!r} recovery_status={self._recovery_status!r} "
                        f"objective={self.current_objective_id!r} transition_reason={self.transition_reason!r}"
                        f" traceback={traceback.format_exc()!r}"
                    ),
                    trace=True,
                )
                if self._record_recovery_failure(error):
                    return self.state
                if isinstance(error, KeyError) and self._retry_recovery_after_keyerror(error):
                    return self.state
                self._tactical_loop = None
                if getattr(error, "run_lost", False):
                    self._terminal(
                        CampaignExecutionResult(
                            self.last_selection.objective if self.last_selection else None,
                            CampaignExecutionStatus.FAILED,
                            f"run lost during recovery: {error}",
                            self.last_execution.execution_id if self.last_execution else None,
                        ),
                        CampaignControllerStatus.RUN_LOST,
                    )
                else:
                    self._execution_phase = "CAMPAIGN"
                    self._recovery_status = "RETRYABLE_FAILED"
                    self._refresh_required = True
                    self._refresh_required_reason = "recovery_exception"
                    self.status = CampaignControllerStatus.UNKNOWN
                    context.campaign_status = recovery_status(None, "Recovery failed; retrying autonomously")
                    self.transition_reason = f"recovery failed; retrying: {error}"
            return self.state
        if self._deferred_refresh_due():
            self._refresh_required = True
            self._refresh_required_reason = "deferred_retry"
        try:
            if self._refresh_required or self._readiness_recheck_pending:
                refresh_reason = self._refresh_required_reason
                current = self.refresh()
                if getattr(self, "planning_held", False):
                    # Idle until the route table is built: nothing is advanced, so the refresh that runs next reads the same state.
                    return current
                held_since = getattr(self, "_planning_hold_reported", None)
                if held_since is not None:
                    self._planning_hold_reported = None
                    held_loop, held = getattr(self, "_planning_hold_buttons", None) or (None, 0)
                    self._planning_hold_buttons = None
                    emulator = getattr(context, "emulator", None)
                    if held and emulator is not None and held_loop is not None and self._tactical_loop is held_loop:
                        emulator.restore_held_buttons(held)
                    print_always(
                        lambda: (
                            "CAMPAIGN_PLANNING_RELEASED: "
                            f"held_from_frame={held_since!r} frame={getattr(context, 'frame', None)!r} "
                            f"objective={self.current_objective_id!r}"
                        )
                    )
                # refresh() reads the reason it is serving, so it cannot be masked
                # while it runs. A different reason afterwards means refresh()
                # itself asked to be refreshed again.
                refresh_requested_again = self._refresh_required and self._refresh_required_reason != refresh_reason
                # A refresh may deliberately leave no tactical loop mounted
                # while readiness is deferred (for example, while a battle
                # listener owns the emulator).  That is still a handled
                # boundary; at most the one compatibility retry represented
                # by _readiness_recheck_pending may follow it. Further
                # refreshes must come from an explicit event rather than from
                # the absence of a loop alone.
                if current.status in {
                    CampaignControllerStatus.READY,
                    CampaignControllerStatus.UNKNOWN,
                    CampaignControllerStatus.BLOCKED,
                    CampaignControllerStatus.COMPLETE,
                    CampaignControllerStatus.FAILED,
                }:
                    # A readiness-deferred handoff can intentionally leave no
                    # loop mounted after invalidating the previous objective.
                    # Keep refreshing until the new objective can be mounted;
                    # otherwise the controller would settle with a READY
                    # state and no executable loop after one transient ROM
                    # transition.
                    deferred_handoff_without_loop = (
                        current.status is CampaignControllerStatus.READY
                        and self._tactical_loop is None
                        and self.transition_reason.startswith("readiness deferred:")
                        and self._deferred_handoff_requires_refresh
                    )
                    selection_retry_pending = self.last_selection is not None and self.last_selection.status in {
                        ObjectiveStatus.UNKNOWN,
                        ObjectiveStatus.BLOCKED,
                    }
                    completion_projection_pending = self._refresh_required_reason == "completion_projection_pending"
                    navigation_transition_pending = self._navigation_transition_owned()
                    encounter_stage_refresh_pending = self._refresh_required_reason in _REFRESH_REASONS_KEPT_WHEN_READY
                    # A background trainer assessment still running keeps polling; once its answer lands the status
                    # leaves UNKNOWN and the flag clears like any other consumed refresh (supervised run 2).
                    trainer_assessment_polling = (
                        self._refresh_required_reason == "trainer_assessment_pending"
                        and self.status is CampaignControllerStatus.UNKNOWN
                    )
                    if (
                        not self._advisory_route_polling
                        and not deferred_handoff_without_loop
                        and not selection_retry_pending
                        and not completion_projection_pending
                        and not navigation_transition_pending
                        and not encounter_stage_refresh_pending
                        and not trainer_assessment_polling
                    ):
                        self._refresh_required = False
                        self._refresh_required_reason = None
                        parked = (
                            self._tactical_loop is None
                            and not self._refresh_required
                            and (
                                (
                                    current.status is CampaignControllerStatus.READY
                                    and self.transition_reason.startswith("readiness deferred:")
                                )
                                # An UNKNOWN controller with nothing mounted and no refresh pending is parked: nothing would
                                # ever re-read it (live run 32: "mandatory trainer roster unresolved" idled to NO_PROGRESS).
                                or current.status is CampaignControllerStatus.UNKNOWN
                            )
                        )
                        if parked:
                            self._escalate_parked_uncertainty()
                        self._schedule_deferred_refresh(
                            refresh_requested_again,
                            current.status,
                            deferred_idle=parked,
                        )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_REFRESH_BOUNDARY: "
                        f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                        f"reason={refresh_reason!r} status={current.status.value!r} "
                        f"loop_id={id(self._tactical_loop) if self._tactical_loop else None!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_REFRESH_BOUNDARY",
                )
            else:
                current = self.state
        except Exception as error:
            # Readiness and planner inputs are assembled from several ROM
            # structures that do not become visible on the same frame after a
            # battle. A transient refresh failure must not unwind the mode
            # generator and silently return the bot to manual mode; discard
            # only the frame-local tactical loop and retry from fresh facts.
            failed_loop_id = id(self._tactical_loop) if self._tactical_loop is not None else None
            self._tactical_loop = None
            self._tactical_loop_objective_id = None
            self._refresh_required = True
            self._refresh_required_reason = "refresh_exception"
            self.status = CampaignControllerStatus.UNKNOWN
            self.transition_reason = f"campaign refresh failed; will re-evaluate: {type(error).__name__}: {error!r}"
            _report_controller_exception("refresh", error, objective=self.current_objective_id)
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_REFRESH_EXCEPTION: "
                    f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                    f"failed_loop_id={failed_loop_id!r} status={self.status.value!r} "
                    f"reason={self.transition_reason!r} traceback={traceback.format_exc()!r}"
                ),
                trace=True,
            )
            return self.state
        # Preparation is a separate ownership phase. Do not advance its
        # generator in the same controller call that mounted it; this keeps a
        # zero-frame test/capability boundary from being misclassified as a
        # completed campaign objective by the generic campaign StopIteration
        # handler below.
        if self._execution_phase == "PREPARATION":
            return current
        # Recovery has its own advance branch at the top of this method, whose StopIteration handler completes the recovery stop. A recovery
        # loop that refresh just mounted must be advanced there, not by the capability handler below: that handler read a recovery that
        # finished on its first advance as a capability boundary, discarded the loop without completing the stop, and the next step failed
        # with no loop mounted while refresh remounted it, every two frames, until the no-progress guard fired (Ruby run 61, Petalburg Mart).
        # The branch returns before reaching this point, so the re-dispatch cannot recurse more than once.
        if self._execution_phase == "RECOVERY" and self._tactical_loop is not None:
            return self._step_impl()
        if current.status is not CampaignControllerStatus.READY or self._tactical_loop is None:
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_STEP_RETURN: "
                    f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                    f"branch={'loop_absent' if self._tactical_loop is None else 'not_ready'} "
                    f"status={current.status.value!r} reason={current.reason!r} input_emitted=False"
                ),
                trace=True,
            )
            return current
        try:
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_TACTICAL_STEP_HANDOFF: "
                    f"controller_id={id(self)!r} loop_id={id(self._tactical_loop)!r} "
                    f"mounted_objective={self._tactical_loop_objective_id!r} "
                    f"planner_objective={getattr(getattr(self.last_selection, 'objective', None), 'objective_id', None)!r} "
                    f"tactical_goal={self.current_tactical_goal!r}"
                ),
                trace=True,
            )
            context.campaign_tactical_owner = self._tactical_loop_objective_id or self.current_objective_id
            next(self._tactical_loop)
        except StopIteration:
            if self.last_execution is not None and self.last_execution.capability is not None:
                completed_objective = False
                completion = None
                completed_objective_id = self.current_objective_id
                completion_latched = (
                    getattr(context, "campaign_capability_completion_latch", None) == completed_objective_id
                )
                if self.last_execution.objective is not None:
                    try:
                        completion = self.last_execution.objective.completion.evaluate(self._state_provider())
                        completed_objective = completion.status is FactStatus.KNOWN and completion.value is True
                    except (AttributeError, RuntimeError, TypeError, ValueError):
                        # A capability can return while the ROM is still
                        # between battle/script snapshots. Preserve the
                        # existing remount boundary for an incomplete or
                        # unavailable completion fact.
                        completion = None
                if completion_latched:
                    completed_objective = True
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_CAPABILITY_COMPLETION_LATCH: "
                            f"objective={completed_objective_id!r} "
                            "reason='live_capability_observed_authoritative_fact'"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_CAPABILITY_COMPLETION_LATCH",
                    )
                if completed_objective:
                    completed_loop_id = id(self._tactical_loop)
                    self._tactical_loop = None
                    self._tactical_loop_objective_id = None
                    self._completed_capability_objective = self.last_execution.objective
                    self._refresh_required = True
                    self._refresh_required_reason = "capability_completed"
                    self.status = CampaignControllerStatus.READY
                    self.transition_reason = "capability completed; reevaluating campaign frontier"
                    diagnostic_print(
                        lambda: (
                            "CAMPAIGN_CAPABILITY_COMPLETE: "
                            f"controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} "
                            f"loop_id={completed_loop_id!r} objective={completed_objective_id!r} "
                            f"completion_status={getattr(completion, 'status', None)!r} "
                            f"completion_value={getattr(completion, 'value', None)!r}"
                        ),
                        trace=True,
                        prefix="CAMPAIGN_CAPABILITY_COMPLETE",
                    )
                    return self.state
                # A capability may yield control at a ROM boundary while its
                # authoritative completion fact is still false. Re-observe
                # and remount it on the next frame instead of declaring a
                # tactical failure.
                self._tactical_loop = None
                self._refresh_required = True
                self._refresh_required_reason = "capability_boundary"
                self.transition_reason = "capability boundary; awaiting authoritative completion"
                diagnostic_print(
                    lambda: f"CAMPAIGN_STEP_RETURN: controller_id={id(self)!r} frame={getattr(context, 'frame', None)!r} branch='capability_boundary' status={self.status.value!r} reason={self.transition_reason!r} input_emitted=unknown",
                    trace=True,
                )
                return self.state
            _decline_engagement_the_loop_found_cleared(
                self.current_objective_id,
                getattr(self.last_selection.objective, "objective_id", None) if self.last_selection else None,
            )
            self._terminal(
                CampaignExecutionResult(
                    self.last_selection.objective if self.last_selection else None,
                    CampaignExecutionStatus.FAILED,
                    "tactical execution stopped before objective completion" + _recent_loop_completion_note(),
                    self.last_execution.execution_id if self.last_execution else None,
                ),
                CampaignControllerStatus.FAILED,
            )
        except Exception as error:
            if self._execution_phase == "RECOVERY":
                if self._record_recovery_failure(error):
                    return self.state
                if isinstance(error, KeyError) and self._retry_recovery_after_keyerror(error):
                    return self.state
                self._tactical_loop = None
                if getattr(error, "run_lost", False):
                    self._terminal(
                        CampaignExecutionResult(
                            self.last_selection.objective if self.last_selection else None,
                            CampaignExecutionStatus.FAILED,
                            f"run lost during recovery: {error}",
                            self.last_execution.execution_id if self.last_execution else None,
                        ),
                        CampaignControllerStatus.RUN_LOST,
                    )
                else:
                    self._execution_phase = "CAMPAIGN"
                    self._recovery_status = "RETRYABLE_FAILED"
                    self._refresh_required = True
                    self._refresh_required_reason = "recovery_exception"
                    self.status = CampaignControllerStatus.UNKNOWN
                    context.campaign_status = recovery_status(None, "Recovery failed; retrying autonomously")
                    self.transition_reason = f"recovery failed; retrying: {error}"
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_RECOVERY_EXCEPTION: "
                        f"frame={getattr(context, 'frame', None)!r} "
                        f"exception_type={type(error).__name__!r} exception={error!r} "
                        f"traceback={traceback.format_exc()!r} phase={self._execution_phase!r}"
                    ),
                    trace=True,
                )
                return self.state
            if isinstance(error, CampaignTrainerLeadFailure):
                self._tactical_loop = None
                self._tactical_loop_objective_id = None
                self._execution_phase = "BLOCKED"
                self.status = CampaignControllerStatus.BLOCKED
                self._refresh_required = False
                self.transition_reason = str(error)
                context.campaign_status = CampaignStatus(
                    self.current_objective_id,
                    _campaign_target_for_execution(
                        self.last_selection.objective if self.last_selection is not None else None,
                        self.current_tactical_goal,
                    ),
                    "Trainer lead rotation failed; manual review required",
                    self.current_tactical_goal,
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_TRAINER_LEAD_FAILURE: "
                        f"controller_id={id(self)!r} objective={self.current_objective_id!r} "
                        f"trainer={error.trainer_id!r} phase={error.phase!r} reason={error.reason!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_TRAINER_LEAD_FAILURE",
                )
                return self.state
            if getattr(error, "navigation_loop", False):
                # A repeated transition cycle is a real ownership boundary,
                # not a transient tactical exception. Stop the mounted
                # campaign capability so it cannot remount the same route
                # and replay the loop forever.
                self._tactical_loop = None
                self._execution_phase = "BLOCKED"
                self.status = CampaignControllerStatus.BLOCKED
                self._refresh_required = False
                self.transition_reason = f"navigation loop detected; autonomous route stopped: {error}"
                context.campaign_status = CampaignStatus(
                    self.current_objective_id,
                    _campaign_target_for_execution(
                        self.last_selection.objective if self.last_selection is not None else None,
                        self.current_tactical_goal,
                    ),
                    "Navigation loop detected; manual review required",
                    self.current_tactical_goal,
                )
                diagnostic_print(
                    lambda: (
                        "CAMPAIGN_NAVIGATION_LOOP_STOPPED: "
                        f"controller_id={id(self)!r} objective={self.current_objective_id!r} "
                        f"exception={error!r}"
                    ),
                    trace=True,
                    prefix="CAMPAIGN_NAVIGATION_LOOP_STOPPED",
                )
                return self.state
            # A failed generator cannot be resumed safely. Clear it and leave
            # the controller recoverable so a later Campaign-mode entry can
            # select the current objective and rebuild fresh execution state.
            self._tactical_loop = None
            self._refresh_required = True
            self._refresh_required_reason = "tactical_exception"
            self.status = CampaignControllerStatus.UNKNOWN
            self.transition_reason = f"tactical execution failed; will re-evaluate: {type(error).__name__}: {error!r}"
            self._note_tactical_failure(error)
            diagnostic_print(
                lambda: (
                    f"CAMPAIGN_STEP_RETURN: controller_id={id(self)!r} "
                    f"frame={getattr(context, 'frame', None)!r} branch='tactical_exception' "
                    f"status={self.status.value!r} reason={self.transition_reason!r} "
                    f"input_emitted=False traceback={traceback.format_exc()!r}"
                ),
                trace=True,
            )
        return self.state

    def run(self) -> Generator:
        """Yield frame boundaries until the campaign reaches a terminal status."""

        while True:
            state = self.step()
            if state.status is CampaignControllerStatus.UNKNOWN:
                # UNKNOWN is a transient observation boundary.  In
                # particular, UI capabilities can be mounted while the ROM
                # has not yet exposed overworld readiness; do not terminate
                # the controller before the mounted capability gets a chance
                # to execute on the next frame.
                yield
                continue
            if state.status is not CampaignControllerStatus.READY:
                return
            yield


def runtime_campaign_state() -> CampaignState:
    """Build a facade from the already-materialized runtime state."""
    from modules.context import context
    from modules.map_data import get_map_enum
    from .snapshots import get_nuzlocke_snapshot

    runtime = context.nuzlocke_runtime
    # ``NuzlockeRuntime.update`` already materializes the authoritative
    # snapshot for this application frame.  Reusing it avoids a second set of
    # save-block reads between observation and campaign selection, which can
    # otherwise stall the frame loop on loaded mGBA states.
    snapshot = getattr(runtime, "latest_snapshot", None) if runtime is not None else None
    if snapshot is None:
        snapshot = get_nuzlocke_snapshot()
    canonical_area = None
    if snapshot.player_available and snapshot.player.map_group is not None and snapshot.player.map_number is not None:
        try:
            canonical_area = get_map_enum((snapshot.player.map_group, snapshot.player.map_number)).name
        except (KeyError, RuntimeError, TypeError, ValueError):
            pass
    history_ready = runtime is None or runtime.campaign_history_ready
    return CampaignState.from_runtime_state(
        snapshot=snapshot,
        observed_projection=runtime.observed_projection if history_ready and runtime is not None else None,
        rules_projection=runtime.rules_projection if history_ready and runtime is not None else None,
        canonical_area=canonical_area,
        pokeball_policy=(runtime.rule_config.pokeball_policy if runtime is not None else None),
        require_set_battle_style=(
            runtime is not None and runtime.rule_config.is_enabled(CampaignRuleId.SET_BATTLE_STYLE)
        ),
    )


def runtime_campaign_boundary(objective_id: str) -> bool:
    """Execute a Nuzbot-owned campaign boundary through the live runtime."""
    if objective_id != "start_nuzlocke":
        return False
    from modules.context import context

    runtime = context.nuzlocke_runtime
    if runtime is None:
        return False
    runtime.mark_nuzlocke_started()
    return True
