"""Read-only campaign progression readiness observations.

This module deliberately reports facts only.  It does not decide whether a
route should be continued, abandoned, or healed before.
"""

from dataclasses import dataclass, asdict, replace
from enum import Enum
from typing import Any

from .healing_benefit import HealBenefit, MemberSupplies, heal_benefit
from .resource_policy import (
    PartyResource,
    ResourceObservationStatus,
    ResourceSnapshot,
    RouteRecovery,
    retreat_reserve_shortfall,
)
from .snapshots import NuzlockeSnapshot
from modules.console import diagnostic_print, print_always
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from modules.navigation import RouteAnalysis


class Availability(Enum):
    """Availability state for one readiness observation component."""

    KNOWN = "known"
    UNAVAILABLE = "unavailable"
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"


class ReadinessDecision(Enum):
    """Pure first-stage decision for continuing, preparing, or recovering."""

    CONTINUE = "CONTINUE"
    PREPARE = "PREPARE"
    RECOVER = "RECOVER"
    UNKNOWN = "UNKNOWN"


class ReadinessReason(Enum):
    """Diagnostic reason associated with a readiness decision."""

    PARTY_INFORMATION_UNKNOWN = "PARTY_INFORMATION_UNKNOWN"
    NO_USABLE_POKEMON = "NO_USABLE_POKEMON"
    CRITICAL_PARTY_HP = "CRITICAL_PARTY_HP"
    OPPORTUNISTIC_RECOVERY = "OPPORTUNISTIC_RECOVERY"
    TRAINER_HAZARD_UNKNOWN = "TRAINER_HAZARD_UNKNOWN"
    RECOVERY_UNAVAILABLE = "RECOVERY_UNAVAILABLE"
    RECOVERY_CAPABILITY_UNKNOWN = "RECOVERY_CAPABILITY_UNKNOWN"
    FAINTED_PARTY_MEMBER = "FAINTED_PARTY_MEMBER"
    POISONED_PARTY = "POISONED_PARTY"
    STATUS_CONDITION = "STATUS_CONDITION"
    NO_IMMINENT_TRAINER = "NO_IMMINENT_TRAINER"
    PARTY_HEALTHY = "PARTY_HEALTHY"
    OVERWORLD_UNAVAILABLE = "OVERWORLD_UNAVAILABLE"
    RESOURCE_INFORMATION_UNKNOWN = "RESOURCE_INFORMATION_UNKNOWN"
    OPPORTUNISTIC_ROUTE_UNAVAILABLE = "OPPORTUNISTIC_ROUTE_UNAVAILABLE"
    OPPORTUNISTIC_ROUTE_NOT_WITHIN_THRESHOLD = "OPPORTUNISTIC_ROUTE_NOT_WITHIN_THRESHOLD"
    TRAINER_BATTLE_UNREADY = "TRAINER_BATTLE_UNREADY"
    TRAINER_BATTLE_UNKNOWN = "TRAINER_BATTLE_UNKNOWN"
    TRAINER_ROSTER_CHANGE = "TRAINER_ROSTER_CHANGE"
    TRAINER_PREPARATION_CEILING = "TRAINER_PREPARATION_CEILING"
    # The next battle may be lost without ending anything that matters (the introductory rival): nothing to wait for.
    BATTLE_MAY_BE_LOST = "BATTLE_MAY_BE_LOST"
    CAPTURE_PARTY_UNSAFE = "CAPTURE_PARTY_UNSAFE"
    CAPTURE_PARTY_UNPREPARED = "CAPTURE_PARTY_UNPREPARED"
    # Optional work far from a healing source, with too few members fit for the walk back and no field medicine to fix the rest.
    RETREAT_RESERVE = "RETREAT_RESERVE"


# One line per change of the broken reserve, not one per evaluation (the policy is asked every few frames).
_last_retreat_reserve_signature = None


@dataclass(frozen=True, slots=True)
class PartyReadinessMember:
    """Observed health and usability facts for one party member."""

    party_index: int
    species: str
    current_hp: int
    max_hp: int
    hp_ratio: float
    fainted: bool
    usable: bool
    status: str


@dataclass(frozen=True, slots=True)
class TrainerHazardObservation:
    """Observed trainer threat and route relationship for readiness analysis."""

    object_id: int
    trainer_type: str | None
    trainer_range: int | None
    defeated: bool | None
    distance: int | None
    relationship: str
    path_relevant: bool | None
    approach_started: bool | None = None


@dataclass(frozen=True, slots=True)
class ProgressionReadinessDiagnostic:
    """Immutable evidence bundle used by the progression readiness policy."""

    objective_id: str | None
    objective_status: str | None
    destination: Any
    navigation_goal: Any
    current_map: Any
    current_coordinates: tuple[int, int] | None
    game_state: str | None
    campaign_mode: str | None
    party: tuple[PartyReadinessMember, ...]
    has_usable_pokemon: bool | None
    healing_available: bool | None
    recovery: RouteRecovery | None
    trainers: tuple[TrainerHazardObservation, ...]
    readiness: str = "NOT_EVALUATED"
    party_availability: Availability = Availability.UNAVAILABLE
    trainer_availability: Availability = Availability.UNAVAILABLE
    recovery_availability: Availability = Availability.UNAVAILABLE
    navigation_availability: Availability = Availability.UNAVAILABLE
    runtime_availability: Availability = Availability.UNAVAILABLE
    overworld_availability: Availability = Availability.UNKNOWN
    overworld_reason: str | None = None
    resource_availability: Availability = Availability.KNOWN
    resource_reason: str | None = None
    readiness_decision: ReadinessDecision | None = None
    readiness_reason: ReadinessReason | None = None
    route_analysis: "RouteAnalysis | None" = None
    # The execution adapter may project a declared destination into
    # ``navigation_goal`` for diagnostics even when the active capability has
    # no tactical route of its own. Preserve that distinction for the pure
    # readiness policy without keying behavior to an objective ID.
    targetless: bool = False
    # Expensive route work is still in flight. The scheduler must poll rather
    # than cache this diagnostic as a final UNKNOWN decision.
    route_analysis_pending: bool = False
    # A bounded route-analysis worker can time out after the recovery route is
    # already known. This is transient and must not permanently strand the
    # campaign in UNKNOWN / OPPORTUNISTIC_ROUTE_UNAVAILABLE.
    route_analysis_timed_out: bool = False
    resource_snapshot: ResourceSnapshot | None = None
    trainer_checkpoint: Any = None
    trainer_readiness: Any = None
    # True when the selected route or explicit tactical goal is expected to
    # expose an undefeated trainer before the next readiness boundary. This
    # is separate from ``navigation_goal`` because a normal map traversal can
    # encounter a trainer without being represented as EngageTrainer.
    trainer_engagement_required: bool = False
    # Per-trainer route risk evidence. This remains available even when the
    # selected route successfully avoids every trainer.
    trainer_risks: tuple = ()
    # Encounter-stage AVOID/IGNORE evidence is retained separately from the
    # generic route analyzer because the stage owner may discover the choke
    # point only after its first tactical probe returns.
    encounter_stage: Any = None
    # When preparation stops at the intentional trainer ceiling, retain the
    # levels that justified the handoff so console and trace diagnostics can
    # distinguish it from an unexplained end to training.
    preparation_current_level: int | None = None
    preparation_ceiling_level: int | None = None
    # True when a first-encounter capture is next and no party member can
    # survive two worst-case wild hits on that map now, but one could once
    # healed. A flee burns the area, so the party must heal first.
    capture_party_unsafe: bool | None = None
    # True when the party cannot carry captures for enough of the map's wild
    # table and a preparation has not yet been tried for this objective.
    capture_party_unprepared: bool | None = None
    capture_coverage: Any = None
    # How hard the road ahead is (0 trivial .. 1 long and dangerous); ``None`` is a middle road. Scales how much healing benefit is enough.
    route_difficulty: float | None = None
    # The restock capability's phase (``context.campaign_restock_phase``): which part of a restock is running, if one is.
    restock_phase: str | None = None
    # ``ResourceObjective.losing_is_acceptable`` of the selected objective: a trainer battle that is not worth delaying for.
    losing_is_acceptable: bool = False

    @property
    def party_count(self) -> int | None:
        """Return the observed party size when party data is available."""

        return len(self.party) if self.party_availability is Availability.KNOWN else None

    @property
    def usable_count(self) -> int | None:
        """Return the number of observed usable party members."""

        return sum(member.usable for member in self.party) if self.party_availability is Availability.KNOWN else None

    @property
    def fainted_count(self) -> int | None:
        """Return the number of observed fainted party members."""

        return sum(member.fainted for member in self.party) if self.party_availability is Availability.KNOWN else None

    @property
    def lowest_hp_ratio(self) -> float | None:
        """Return the lowest HP ratio among usable observed members."""

        # Fainted party members are already represented by ``fainted_count``
        # and must not make the usable party appear critically injured.  A
        # fainted member has an HP ratio of zero, but cannot be healed or used
        # as the active readiness constraint until recovery is selected.
        usable = tuple(member for member in self.party if member.usable)
        return (
            min((member.hp_ratio for member in usable), default=None)
            if self.party_availability is Availability.KNOWN
            else None
        )

    @property
    def needs_status_recovery(self) -> bool:
        """Return whether a living observed member has a curable status."""

        party_needs_recovery = any(_status_is_curable(member.status) for member in self.party if member.usable)
        resource_needs_recovery = bool(self.resource_snapshot and self.resource_snapshot.needs_status_recovery)
        return party_needs_recovery or resource_needs_recovery

    def as_dict(self) -> dict[str, Any]:
        """Return deterministic, emulator-independent trace data."""
        value = asdict(self)
        value["availability"] = {
            "party": self.party_availability.value,
            "trainer": self.trainer_availability.value,
            "recovery": self.recovery_availability.value,
            "navigation": self.navigation_availability.value,
            "runtime": self.runtime_availability.value,
            "overworld": self.overworld_availability.value,
        }
        for key in (
            "party_availability",
            "trainer_availability",
            "recovery_availability",
            "navigation_availability",
            "runtime_availability",
            "overworld_availability",
        ):
            value.pop(key)
        value["navigation_goal"] = repr(self.navigation_goal)
        value["recovery"] = repr(self.recovery)
        value["readiness_decision"] = self.readiness_decision.value if self.readiness_decision else None
        value["readiness_reason"] = self.readiness_reason.value if self.readiness_reason else None
        value["trainer_checkpoint"] = repr(self.trainer_checkpoint)
        value["trainer_readiness"] = repr(self.trainer_readiness)
        return value


@dataclass(frozen=True, slots=True)
class ReadinessResult:
    """Pure readiness decision paired with its diagnostic reason."""

    decision: ReadinessDecision
    reason: ReadinessReason


@dataclass(frozen=True, slots=True)
class ReadinessScheduleState:
    """Observable counters and cache state for readiness scheduling."""

    status: str
    age_ticks: int | None
    refresh_count: int
    tick_count: int
    invalidation_reason: str | None


class ReadinessObservationScheduler:
    """Small bounded scheduler for expensive readiness observations."""

    def __init__(
        self,
        provider,
        cheap_context,
        *,
        max_age_ticks: int = 15,
        unknown_max_age_ticks: int = 90,
        transient_context=None,
    ):
        """Create a bounded scheduler around expensive readiness observations."""

        self._provider = provider
        self._cheap_context = cheap_context
        # Stable readiness is deliberately coordinate-free so walking does
        # not repeatedly run the expensive recovery analysis.  Transient
        # unavailable observations need a narrower boundary: a result read
        # during a map warp must not survive until the avatar is standing on
        # a valid overworld tile.  The optional callback supplies that cheap,
        # live boundary without changing the stable cache key.
        self._transient_context = transient_context
        self._max_age_ticks = max_age_ticks
        self._unknown_max_age_ticks = max(max_age_ticks, unknown_max_age_ticks)
        self._cached: ProgressionReadinessDiagnostic | None = None
        self._cached_key = None
        self._cached_transient_context = None
        self._age = None
        self._tick_count = 0
        self._refresh_count = 0
        self._invalidation_reason = "initial"
        self._last_observation_was_cache_hit = False
        self._transient_result = None
        self._retry_after_tick = 0

    def invalidate(self, reason: str) -> None:
        """Discard cached readiness and record why it became invalid."""

        self._cached = None
        self._cached_key = None
        self._cached_transient_context = None
        self._age = None
        self._invalidation_reason = reason
        self._transient_result = None
        self._retry_after_tick = 0

    def observe(self, objective, goal):
        """Reuse readiness until an objective or semantic context changes.

        Party/resource transitions are represented by the cheap context key
        supplied by Campaign Progression, while battle and recovery
        boundaries call :meth:`invalidate` explicitly. A frame-age timeout is
        intentionally not a correctness boundary for stable observations:
        walking does not change readiness, and periodic synchronous
        re-evaluation was the source of avoidable post-battle stalls.
        Transient unavailable observations use the live boundary callback
        above so a map warp cannot strand the controller on stale data.
        """

        self._tick_count += 1
        cheap = self._cheap_context()
        key = (getattr(objective, "objective_id", None), repr(goal), cheap)
        transient_context = None
        if self._cached is not None and _readiness_observation_is_transient(self._cached):
            try:
                transient_context = self._transient_context() if self._transient_context is not None else None
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
                transient_context = None
        if self._cached is None and self._transient_result is not None and self._tick_count < self._retry_after_tick:
            self._last_observation_was_cache_hit = True
            return self._transient_result
        can_reuse = self._cached is not None and self._cached_key == key
        cache_miss_reason = None
        if can_reuse and _readiness_observation_is_transient(self._cached):
            if self._transient_context is not None:
                can_reuse = self._cached_transient_context == transient_context
                if not can_reuse:
                    cache_miss_reason = "transient_context_changed"
                elif self._age >= self._unknown_max_age_ticks:
                    # The avatar has not moved, and while this reading stands it will not: the controller idles waiting for it. A reading taken on the
                    # arrival tile itself (the Pokémon Center door mat) would otherwise be reused forever; retake it after a bounded time.
                    can_reuse = False
                    cache_miss_reason = "transient_cache_expired_in_place"
            else:
                # Lightweight embedders may not have a live coordinate
                # callback. Keep their historical behavior bounded rather
                # than allowing an unavailable result to live forever.
                can_reuse = self._age < self._unknown_max_age_ticks
                if not can_reuse:
                    cache_miss_reason = "transient_cache_expired"
        self._last_observation_was_cache_hit = can_reuse
        if can_reuse:
            self._age += 1
            self._invalidation_reason = None
            # Cache hits are intentionally silent. They occur during ordinary
            # movement and are not useful boundary diagnostics.
            return self._cached
        diagnostic_print(
            lambda: (
                "READINESS_SCHEDULER_REFRESH: "
                f"cache=miss tick={self._tick_count} objective={getattr(objective, 'objective_id', None)!r} "
                f"reason={cache_miss_reason!r}"
            ),
            trace=True,
            prefix="READINESS_SCHEDULER_REFRESH",
        )
        result = self._provider(objective, goal)
        if _readiness_calculation_pending(result):
            # A pending route is a valid in-flight state, not a stable
            # observation. Keep polling the provider so it can harvest the
            # single worker result on a later frame; caching this value would
            # otherwise strand readiness in UNKNOWN forever.
            self._cached = None
            self._cached_key = None
            self._cached_transient_context = None
            self._age = None
            self._invalidation_reason = "calculation_pending"
            self._refresh_count += 1
            return result
        if _readiness_calculation_timed_out(result):
            # Do not let one pathological search pin the campaign forever.
            # Hold the explicit timeout diagnostic briefly, then ask the
            # provider to prepare a fresh request. The retry is event-driven
            # with a bounded cooldown rather than a per-frame busy loop.
            self._cached = None
            self._cached_key = None
            self._cached_transient_context = None
            self._age = None
            self._transient_result = result
            self._retry_after_tick = self._tick_count + 60
            self._invalidation_reason = "route_calculation_timed_out"
            self._refresh_count += 1
            return result
        self._cached = result
        self._cached_key = key
        if _readiness_observation_is_transient(result) and self._transient_context is not None:
            try:
                self._cached_transient_context = self._transient_context()
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
                self._cached_transient_context = None
        else:
            self._cached_transient_context = None
        self._age = 0
        self._refresh_count += 1
        self._invalidation_reason = None
        self._transient_result = None
        self._retry_after_tick = 0
        # An unavailable observation is still a useful synchronization result
        # while a battle, script, or warp settles. It is cached briefly, but
        # the live transient context above prevents a warp-time coordinate
        # from being reused after the avatar reaches the next map tile.
        return result

    @property
    def last_observation_was_cache_hit(self) -> bool:
        """Return whether the most recent observation reused the cache."""

        return self._last_observation_was_cache_hit

    @property
    def state(self) -> ReadinessScheduleState:
        """Return immutable scheduler counters and freshness state."""

        return ReadinessScheduleState(
            # Cache age is retained as telemetry, but it is not a validity
            # boundary. Walking does not change party/resource readiness;
            # explicit invalidation and semantic context changes do.
            "fresh" if self._cached is not None else "stale",
            self._age,
            self._refresh_count,
            self._tick_count,
            self._invalidation_reason,
        )


def _readiness_observation_is_transient(value) -> bool:
    """Return whether a cached observation lacks a stable decision input."""
    for field in ("overworld_availability", "resource_availability", "party_availability"):
        availability = getattr(value, field, None)
        if availability is None:
            continue
        if getattr(availability, "value", availability) != Availability.KNOWN.value:
            return True
    return False


_last_heal_benefit_signature: dict | None = None


def _is_boss_objective(objective_id) -> bool:
    """Whether ``objective_id`` is a registered boss fight (a story battle entered at full health)."""

    try:
        from .game_data import bosses

        return any(boss.objective_id == objective_id for boss in bosses())
    except (ImportError, AttributeError):
        return False


@dataclass(frozen=True, slots=True)
class CampaignReadinessPolicy:
    """Pure first-stage progression policy; it performs no recovery action."""

    critical_hp_ratio: float = 0.25
    # Training for a boss exposes the party to repeated trainer battles. Keep
    # a larger health margin for that objective so one damaged member cannot
    # enter the next fight at a survivability boundary.
    boss_preparation_hp_ratio: float = 0.5
    # Status conditions other than poison impair battle reliability. Use a
    # higher floor for them, while allowing a healthy paralyzed/burned/frozen
    # member to continue toward the current objective.
    status_hp_ratio: float = 0.5
    # Opportunistic recovery is decided by ``healing_benefit`` (material HP and PP benefit, scaled by the road ahead) when a Center
    # is within this many steps; there is no fixed HP ratio any more.
    opportunistic_detour_threshold: int = 50
    # Some exposed routes deserve a deliberate recovery margin before the
    # ordinary global critical threshold. Petalburg Woods is the first such
    # area: its route and wild encounters make a half-health party member a
    # recovery concern even when the next battle is not yet visible.
    high_risk_area_hp_ratios: tuple[tuple[object, float], ...] = (((24, 11), 0.51),)
    # A route may be able to avoid a trainer while the detour is still so
    # large that treating the battle as optional creates worse campaign
    # behavior.  Cheap and moderate detours remain preferred avoidance; this
    # threshold promotes only the high-cost route cases to deliberate
    # preparation and engagement.
    trainer_risk_prepare_at: str = "practically_unavoidable"
    # Config ``trainer_policy: engage``: every known trainer risk is a fight to take (when the planner rates it safe), not only those that are costly to avoid.
    engage_all_trainers: bool = False
    _RESTOCK_OBJECTIVE_IDS = frozenset(
        {
            "restock_pokeballs",
            "restock_recovery_items",
        }
    )

    _MART_TRANSACTION_PHASES = frozenset({"shop_interaction", "purchase_complete", "mart_exit_complete"})

    _TRAINER_RISK_ORDER = {
        "avoidable": 0,
        "costly": 1,
        "practically_unavoidable": 2,
        "unavoidable": 3,
        "imminent": 4,
    }

    def trainer_risk_is_optional(self, risk) -> bool:
        """Whether engaging ``risk`` is the engage-all policy's choice rather than something the route requires (so it is deferred, not prepared for)."""

        if not self.engage_all_trainers:
            return False
        avoidability = getattr(getattr(risk, "avoidability", None), "value", None)
        threshold = self._TRAINER_RISK_ORDER.get(
            getattr(self.trainer_risk_prepare_at, "value", self.trainer_risk_prepare_at)
        )
        value = self._TRAINER_RISK_ORDER.get(avoidability)
        return value is not None and (threshold is None or value < threshold)

    def trainer_risk_requires_engagement(self, risk) -> bool:
        """Return whether route risk justifies mounting trainer preparation."""

        if (
            self.engage_all_trainers
            and getattr(getattr(risk, "avoidability", None), "value", None) in self._TRAINER_RISK_ORDER
        ):
            return True
        avoidability = getattr(getattr(risk, "avoidability", None), "value", None)
        threshold_name = getattr(self.trainer_risk_prepare_at, "value", self.trainer_risk_prepare_at)
        threshold = self._TRAINER_RISK_ORDER.get(threshold_name)
        value = self._TRAINER_RISK_ORDER.get(avoidability)
        return threshold is not None and value is not None and value >= threshold

    def critical_hp_ratio_for(self, objective_id: str | None, current_map=None) -> float:
        """Return the critical HP threshold for the active campaign objective."""

        base_threshold = self.critical_hp_ratio
        if isinstance(objective_id, str) and objective_id.startswith("prepare_"):
            base_threshold = self.boss_preparation_hp_ratio
        normalized_map = getattr(current_map, "value", current_map)
        for configured_map, threshold in self.high_risk_area_hp_ratios:
            if normalized_map == getattr(configured_map, "value", configured_map):
                return max(base_threshold, threshold)
        return base_threshold

    def status_hp_ratio_for(self, objective_id: str | None) -> float:
        """Return the HP floor at which non-poison status becomes urgent."""

        if isinstance(objective_id, str) and objective_id.startswith("prepare_"):
            return max(self.status_hp_ratio, self.boss_preparation_hp_ratio)
        return self.status_hp_ratio

    def evaluate(self, readiness: ProgressionReadinessDiagnostic) -> ReadinessResult:
        """Choose continue, recover, or unknown from observed readiness facts."""

        evaluation_id = id(readiness)
        recovery = getattr(readiness, "recovery", None)
        lowest_hp_ratio = getattr(readiness, "lowest_hp_ratio", None)
        critical_threshold = self.critical_hp_ratio_for(
            getattr(readiness, "objective_id", None), getattr(readiness, "current_map", None)
        )
        status_threshold = self.status_hp_ratio_for(getattr(readiness, "objective_id", None))
        critical = lowest_hp_ratio is not None and lowest_hp_ratio < critical_threshold
        # Restocking owns the route through the Mart, including purchase
        # confirmations and the clerk's exit dialogue. Do not turn ordinary
        # damage into an opportunistic Center detour before that transaction
        # has completed. Critical HP, poison, fainted members, and urgent
        # status recovery are handled above and remain authoritative.
        # Only the Mart purchase itself is a transaction that a Center detour would break. Walking to the Mart and, above all, earning
        # the money for it (fighting trainers) are not: free healing is wanted there (live run 18 fought money trainers with a
        # hurt party because every restock phase suppressed it). ``restock_phase`` unknown keeps the old, conservative behavior.
        restock_phase = getattr(readiness, "restock_phase", None)
        restock_transaction_active = getattr(readiness, "objective_id", None) in self._RESTOCK_OBJECTIVE_IDS and (
            restock_phase is None or restock_phase in self._MART_TRANSACTION_PHASES
        )
        # Whether a heal would materially benefit the party for the road ahead (HP fraction and absolute damaging-move PP, scaled by
        # route difficulty). It replaces the old single-member HP-ratio trigger.
        benefit = self.heal_benefit(readiness)
        opportunistic_threshold = benefit.should_heal
        recovery_known = getattr(readiness, "recovery_availability", Availability.UNKNOWN) is Availability.KNOWN
        center_available = bool(recovery and recovery.center_available)
        center_safe = bool(recovery and recovery.safe_to_reach_center)
        imminent = _has_imminent_trainer(readiness)
        if (
            opportunistic_threshold
            and not restock_transaction_active
            and _is_boss_objective(getattr(readiness, "objective_id", None))
        ):
            # A boss fight is entered at full health, so this heal is not advisory (run 63: the verdict said "boss fight: enter at full
            # HP and PP", the route to the Center was still being calculated, the policy read that as "keep moving", and the party went in at
            # 34/38 and 40/43). A completed safe route heals at any distance; a pending or unknown one waits; only a Center known to be
            # unavailable lets the party go in as it is.
            if self._completed_recovery_route_available(readiness):
                return self._recovery_result(readiness, ReadinessReason.OPPORTUNISTIC_RECOVERY)
            if (
                getattr(recovery, "calculation_pending", False)
                or getattr(readiness, "route_analysis_pending", False)
                or getattr(readiness, "recovery_availability", Availability.UNKNOWN) is Availability.UNKNOWN
            ):
                return ReadinessResult(ReadinessDecision.UNKNOWN, ReadinessReason.RECOVERY_CAPABILITY_UNKNOWN)
        diagnostic_print(
            lambda: (
                "READINESS_POLICY_BEFORE: "
                f"evaluation_id={evaluation_id} frame={getattr(readiness, 'frame', None)!r} "
                f"map={getattr(readiness, 'current_map', None)!r} location={getattr(readiness, 'current_coordinates', None)!r} "
                f"lowest_hp_ratio={lowest_hp_ratio!r} critical_threshold={critical_threshold!r} "
                f"status_threshold={status_threshold!r} "
                f"heal_benefit=({benefit.describe()}) critical={critical} "
                f"imminent_trainer={imminent} recovery_availability_known={recovery_known} "
                f"center_available={center_available} center_safe={center_safe} "
                f"route_analysis_available={getattr(readiness, 'route_analysis', None) is not None} "
                f"opportunistic_detour_threshold={self.opportunistic_detour_threshold!r}"
            ),
            trace=True,
        )
        if getattr(readiness, "overworld_availability", Availability.UNKNOWN) is not Availability.KNOWN:
            return ReadinessResult(ReadinessDecision.UNKNOWN, ReadinessReason.OVERWORLD_UNAVAILABLE)
        # Coordinates can remain readable briefly while the emulator crosses
        # a battle or script boundary. Recovery requires authoritative stable
        # overworld state before it may take ownership.
        if getattr(readiness, "game_state", None) != "OVERWORLD":
            return ReadinessResult(ReadinessDecision.UNKNOWN, ReadinessReason.OVERWORLD_UNAVAILABLE)
        if getattr(readiness, "resource_availability", Availability.UNKNOWN) is not Availability.KNOWN:
            return ReadinessResult(ReadinessDecision.UNKNOWN, ReadinessReason.RESOURCE_INFORMATION_UNKNOWN)
        if getattr(readiness, "party_availability", Availability.UNKNOWN) is not Availability.KNOWN:
            return ReadinessResult(ReadinessDecision.UNKNOWN, ReadinessReason.PARTY_INFORMATION_UNKNOWN)
        if getattr(readiness, "usable_count", None) == 0:
            return self._recovery_result(readiness, ReadinessReason.NO_USABLE_POKEMON)
        # A living party member cannot compensate for a fainted member. The
        # Center must restore the fainted slot before the campaign exposes
        # the party to another trainer or wild battle.
        if getattr(readiness, "fainted_count", None) > 0:
            return self._recovery_result(readiness, ReadinessReason.FAINTED_PARTY_MEMBER)
        if any(
            _status_is_poison(getattr(member, "status", None))
            for member in getattr(readiness, "party", ())
            if not getattr(member, "fainted", False)
        ):
            # Poison damage is applied by the overworld on movement. Treat a
            # known poisoned party as a recovery need even when its current
            # HP is still high; waiting for the ordinary HP threshold can
            # consume the last safe steps before the Center.
            return self._recovery_result(readiness, ReadinessReason.POISONED_PARTY)
        if (
            getattr(readiness, "needs_status_recovery", False)
            and readiness.lowest_hp_ratio is not None
            and readiness.lowest_hp_ratio < status_threshold
        ):
            return self._recovery_result(readiness, ReadinessReason.STATUS_CONDITION)
        if getattr(readiness, "lowest_hp_ratio", None) is None:
            return ReadinessResult(ReadinessDecision.UNKNOWN, ReadinessReason.PARTY_INFORMATION_UNKNOWN)

        critical = readiness.lowest_hp_ratio < critical_threshold
        if critical:
            return self._recovery_result(readiness, ReadinessReason.CRITICAL_PARTY_HP)
        if not restock_transaction_active and self._retreat_reserve_is_broken(readiness):
            return self._recovery_result(readiness, ReadinessReason.RETREAT_RESERVE)
        trainer_readiness = getattr(readiness, "trainer_readiness", None)
        trainer_targeted = _is_trainer_engagement_goal(getattr(readiness, "navigation_goal", None)) or getattr(
            readiness, "trainer_engagement_required", False
        )
        # A known trainer supplies a modeled health floor. The generic 25%
        # emergency threshold is intentionally too late for a party member
        # that may need to absorb a switch response or serve as a reserve
        # after the first member has taken damage. Use the checkpoint's
        # readiness requirement when the route exposes one, while still
        # requiring the recovery route to be safe and within the configured
        # detour budget.
        modeled_trainer_floor = getattr(trainer_readiness, "required_hp_ratio", None)
        trainer_margin_needed = (
            trainer_targeted
            and getattr(readiness, "trainer_checkpoint", None) is not None
            and isinstance(modeled_trainer_floor, (int, float))
            and not isinstance(modeled_trainer_floor, bool)
            and lowest_hp_ratio is not None
            and lowest_hp_ratio < max(critical_threshold, float(modeled_trainer_floor))
        )
        if trainer_margin_needed and not restock_transaction_active:
            # A known trainer health floor is a safety requirement, not an
            # opportunistic preference.  Route composition may still be
            # pending at the exact frame where a trainer objective is
            # remounted.  Waiting for that optional comparison used to let
            # the controller fall through to CONTINUE and walk into the
            # battle at 9 HP.  _recovery_result deliberately converts an
            # incomplete recovery capability into UNKNOWN, which keeps the
            # trainer objective mounted until a safe recovery route is known.
            return self._recovery_result(readiness, ReadinessReason.OPPORTUNISTIC_RECOVERY)
        if (
            getattr(readiness, "capture_party_unsafe", None) is True
            and not trainer_targeted
            and not restock_transaction_active
        ):
            # The next fight is a first-encounter capture. A flee burns the
            # area, so a party that cannot carry the capture must heal first;
            # this is a requirement, not an optional detour.
            return self._recovery_result(readiness, ReadinessReason.CAPTURE_PARTY_UNSAFE)
        if (
            getattr(readiness, "capture_party_unprepared", None) is True
            and not trainer_targeted
            and not restock_transaction_active
        ):
            # Healthy, but no member can carry captures for enough of this map's
            # wild table. Train first (once per objective, bounded by the next
            # mandatory trainer's level) instead of spending the area's one
            # encounter on a matchup the party cannot win.
            return ReadinessResult(ReadinessDecision.PREPARE, ReadinessReason.CAPTURE_PARTY_UNPREPARED)
        # The recovery worker has already produced an executable, trainer-safe
        # route.  That route is a valid safety decision in its own right; do
        # not hold the campaign owner in UNKNOWN while an advisory parent
        # route comparison searches for a cheaper continuation.  The parent
        # objective is deliberately replanned after healing.
        if (
            opportunistic_threshold
            and not restock_transaction_active
            and getattr(readiness, "targetless", False)
            and self._completed_recovery_route_available(readiness)
        ):
            diagnostic_print(
                lambda: (
                    "OPPORTUNISTIC_HEAL_ROUTE_ACCEPTED: "
                    f"targetless={getattr(readiness, 'targetless', False)!r} "
                    f"destination={getattr(recovery, 'center_location', None)!r} "
                    f"distance={getattr(recovery, 'distance_to_center', None)!r} "
                    "reason='completed_safe_route_authoritative'"
                ),
                trace=True,
                prefix="OPPORTUNISTIC_HEAL_ROUTE_ACCEPTED",
            )
            return self._recovery_result(readiness, ReadinessReason.OPPORTUNISTIC_RECOVERY)
        trainer_checkpoint_known = (
            getattr(readiness, "trainer_checkpoint", None) is not None
            or getattr(trainer_readiness, "checkpoint_id", None) is not None
        )
        if trainer_targeted and (not trainer_checkpoint_known or trainer_readiness is None):
            # A route that is known to expose a trainer cannot continue on
            # generic party-health evidence alone.  The checkpoint is the
            # input that makes preparation, EXP budgeting, and lead selection
            # possible; without it, readiness must wait for a complete fact
            # boundary instead of walking into the battle.
            return ReadinessResult(ReadinessDecision.UNKNOWN, ReadinessReason.TRAINER_BATTLE_UNKNOWN)
        # Route analysis is a campaign-level safety supplement.  The live
        # tactical navigator continues to validate its route against the
        # current trainer envelope, so a healthy party can keep walking while
        # the background comparison is being prepared.  Recovery and explicit
        # trainer preparation remain blocking decisions above; allowing those
        # to continue would turn unfinished evidence into unsafe execution.
        if (
            getattr(readiness, "route_analysis_pending", False)
            and not trainer_targeted
            and not critical
            and readiness.lowest_hp_ratio is not None
            and not opportunistic_threshold
        ):
            return ReadinessResult(ReadinessDecision.CONTINUE, ReadinessReason.PARTY_HEALTHY)
        # Optional recovery and parent-route comparison are advisory while a
        # tactical owner is already moving.  A pending result must not turn
        # ordinary damage into a controller-wide wait; critical recovery and
        # mandatory trainer floors have already returned above.
        if (
            (
                getattr(getattr(readiness, "recovery", None), "calculation_pending", False)
                or getattr(readiness, "route_analysis_pending", False)
            )
            and not trainer_targeted
            and not imminent
            and not critical
        ):
            return ReadinessResult(ReadinessDecision.CONTINUE, ReadinessReason.OPPORTUNISTIC_ROUTE_UNAVAILABLE)
        unknown_route_hazard = any(
            getattr(risk, "confidence", "known") == "unknown" and getattr(risk, "exposed_on_normal_route", False)
            for risk in getattr(readiness, "trainer_risks", ())
        )
        if unknown_route_hazard:
            # The route analyzer has identified a trainer trigger but cannot
            # prove its sight-line or defeat state.  This is a route-safety
            # unknown, distinct from an identified trainer whose battle roster
            # is unavailable.  Wait for a better observation and let the
            # controller retry autonomously.
            return ReadinessResult(ReadinessDecision.UNKNOWN, ReadinessReason.TRAINER_HAZARD_UNKNOWN)
        if trainer_targeted and trainer_readiness is not None:
            if getattr(trainer_readiness, "roster_action", None) == "withdraw_pc_candidate":
                return ReadinessResult(ReadinessDecision.PREPARE, ReadinessReason.TRAINER_ROSTER_CHANGE)
            status = getattr(getattr(trainer_readiness, "status", None), "value", None)
            if status == "unknown":
                return ReadinessResult(ReadinessDecision.UNKNOWN, ReadinessReason.TRAINER_BATTLE_UNKNOWN)
            if status == "prepare" and getattr(readiness, "losing_is_acceptable", False) and not critical:
                # The introductory rival is a formality: it is entered at full HP and PP (a Center that is near is used for
                # that), but never trained for. Losing it only ends a run that has barely begun (runs 27-29).
                if (
                    not restock_transaction_active
                    and (benefit.hp_missing_fraction > 0 or benefit.pp_shortfall_uses > 0)
                    and self._completed_nearby_recovery_available(readiness)
                ):
                    return self._recovery_result(readiness, ReadinessReason.OPPORTUNISTIC_RECOVERY)
                return ReadinessResult(ReadinessDecision.CONTINUE, ReadinessReason.BATTLE_MAY_BE_LOST)
            if status == "prepare":
                # Healing is useful when the party is genuinely hurt, but it
                # cannot change a healthy party's matchup. Send healthy,
                # underprepared parties to the bounded training capability so
                # the same readiness result cannot repeat forever.
                if not restock_transaction_active and opportunistic_threshold:
                    if self._opportunistic_recovery_available(readiness):
                        return self._recovery_result(readiness, ReadinessReason.OPPORTUNISTIC_RECOVERY)
                return ReadinessResult(ReadinessDecision.PREPARE, ReadinessReason.TRAINER_BATTLE_UNREADY)
        # An imminent trainer interaction is part of the active campaign
        # objective.  Do not divert for optional healing immediately before
        # it; critical HP recovery above remains authoritative.
        if readiness.route_analysis is None or readiness.route_analysis.normal_cost is None:
            if getattr(getattr(readiness, "recovery", None), "calculation_timed_out", False):
                # The recovery worker can time out while already holding a
                # valid bounded route to a nearby Center. That route is an
                # executable fallback and must win over the timeout marker;
                # otherwise the parent capability is left waiting even though
                # the safety action has been fully determined.
                if (
                    getattr(readiness, "targetless", False)
                    and opportunistic_threshold
                    and self._completed_nearby_recovery_available(readiness)
                ):
                    return self._recovery_result(readiness, ReadinessReason.OPPORTUNISTIC_RECOVERY)
                # A failed opportunistic search must never clear the tactical
                # owner and leave the bot motionless. Critical recovery was
                # handled above; for this lower-priority case, keep moving and
                # allow the bounded scheduler to retry at its next boundary.
                return ReadinessResult(ReadinessDecision.CONTINUE, ReadinessReason.OPPORTUNISTIC_ROUTE_UNAVAILABLE)
            if getattr(readiness, "route_analysis_timed_out", False):
                if (
                    getattr(readiness, "targetless", False)
                    and opportunistic_threshold
                    and center_available
                    and center_safe
                    and readiness.recovery.distance_to_center is not None
                    and readiness.recovery.distance_to_center <= self.opportunistic_detour_threshold
                ):
                    return self._recovery_result(readiness, ReadinessReason.OPPORTUNISTIC_RECOVERY)
                # Route analysis is a preference check, not a safety
                # prerequisite. Keep the existing tactical owner moving while
                # the scheduler retries the bounded worker request.
                return ReadinessResult(ReadinessDecision.CONTINUE, ReadinessReason.OPPORTUNISTIC_ROUTE_UNAVAILABLE)
            if opportunistic_threshold and not restock_transaction_active:
                # The party would materially benefit and the route analysis is not available (pending, timed out or not
                # comparable). The recovery observation alone answers "is a Center near": a completed safe route, or a known
                # Center within the detour threshold, is enough for a capability with or without a tactical goal of its own.
                # The parent objective is replanned after healing.
                if self._completed_nearby_recovery_available(readiness):
                    return self._recovery_result(readiness, ReadinessReason.OPPORTUNISTIC_RECOVERY)
                if (
                    center_available
                    and center_safe
                    and readiness.recovery.distance_to_center is not None
                    and readiness.recovery.distance_to_center <= self.opportunistic_detour_threshold
                ):
                    return self._recovery_result(readiness, ReadinessReason.OPPORTUNISTIC_RECOVERY)
                # No Center is near, or nothing is known yet. Healing here is advisory, so this must never be an unresolved
                # UNKNOWN: run 16 idled for 11,400 controller steps on exactly that (a trainer ahead, one hurt member, no route
                # analysis) until the no-progress guard stopped it. Keep moving; the scheduler asks again at its next boundary.
                # (A trainer's modeled health floor and critical HP are enforced above and still block.)
                return ReadinessResult(ReadinessDecision.CONTINUE, ReadinessReason.OPPORTUNISTIC_ROUTE_UNAVAILABLE)
        elif not restock_transaction_active and self._opportunistic_recovery_available(readiness):
            return self._recovery_result(readiness, ReadinessReason.OPPORTUNISTIC_RECOVERY)
        if not critical:
            return ReadinessResult(ReadinessDecision.CONTINUE, ReadinessReason.PARTY_HEALTHY)

    def heal_benefit(self, readiness: ProgressionReadinessDiagnostic, difficulty: float | None = None) -> HealBenefit:
        """Whether a full heal would materially benefit this party for the road ahead (see ``healing_benefit``)."""

        members: list[MemberSupplies] = []
        try:
            snapshot = getattr(readiness, "resource_snapshot", None)
            members = [
                MemberSupplies(
                    member.current_hp,
                    member.max_hp,
                    getattr(member, "damaging_pp", None),
                    getattr(member, "damaging_pp_max", None),
                )
                for member in (getattr(snapshot, "usable_party", ()) if snapshot is not None else ())
            ]
        except (AttributeError, TypeError, ValueError):
            members = []
        if not members:
            members = []
            for member in getattr(readiness, "party", ()):
                if not getattr(member, "usable", False):
                    continue
                if hasattr(member, "current_hp") and hasattr(member, "max_hp"):
                    members.append(MemberSupplies(member.current_hp, member.max_hp))
                elif hasattr(member, "hp_ratio"):
                    # Only a ratio was observed: a hundred-point scale keeps the fraction exact.
                    members.append(MemberSupplies(max(1, round(member.hp_ratio * 100)), 100))
        benefit = heal_benefit(
            members,
            difficulty if difficulty is not None else getattr(readiness, "route_difficulty", None),
            full_health=_is_boss_objective(getattr(readiness, "objective_id", None)),
        )
        # One line per change of verdict, so an idle or an unexpected heal shows its inputs without a trace-enabled run.
        global _last_heal_benefit_signature
        # One line per change of verdict PER DIFFICULTY BUCKET. The policy asks at several difficulties (the real road ahead and the
        # permissive end used by explicit requests), and a single shared key flipped between them on every call: 589 lines in run 19.
        global _last_heal_benefit_signature
        bucket = round(benefit.difficulty * 4) / 4
        signature = (benefit.should_heal, benefit.reason)
        last = _last_heal_benefit_signature if isinstance(_last_heal_benefit_signature, dict) else {}
        if last.get(bucket) != signature:
            last[bucket] = signature
            _last_heal_benefit_signature = last
            print_always(lambda: f"OPPORTUNISTIC_HEAL_BENEFIT: {benefit.describe()}")
        return benefit

    def _opportunistic_recovery_available(self, readiness: ProgressionReadinessDiagnostic) -> bool:
        """Return whether a safe nearby healing route meets policy thresholds."""

        if not self.heal_benefit(readiness).should_heal:
            return False
        analysis = readiness.route_analysis
        if analysis is None or analysis.normal_cost is None:
            diagnostic_print(
                lambda: (
                    "OPPORTUNISTIC_HEAL_ANALYSIS: "
                    f"route_analysis_unavailable targetless={getattr(readiness, 'targetless', False)!r} "
                    f"completed_recovery_route={self._completed_nearby_recovery_available(readiness) if getattr(readiness, 'targetless', False) else False}"
                ),
                trace=True,
            )
            # Without a route comparison the recovery observation alone says whether a Center is near: a completed, safe,
            # bounded route is sufficient, with or without a tactical goal (the parent objective is replanned after healing).
            return self._completed_nearby_recovery_available(readiness)
        candidates = tuple(
            candidate for candidate in analysis.candidates if candidate.reachable and candidate.detour is not None
        )
        if not candidates:
            # Route composition can fail even when recovery observation has
            # already produced a safe executable route. Do not discard that
            # route merely because the parent objective has no comparable
            # continuation (a common boundary near a map entrance).
            return bool(
                getattr(readiness, "targetless", False) and self._completed_nearby_recovery_available(readiness)
            )
        selected = (
            min(candidates, key=lambda candidate: (candidate.detour, candidate.total_cost)) if candidates else None
        )
        decision = selected is not None and selected.detour <= self.opportunistic_detour_threshold
        diagnostic_print(
            lambda: (
                "OPPORTUNISTIC_HEAL_ANALYSIS: "
                f"hp_ratio={readiness.lowest_hp_ratio!r} goal={analysis.goal!r} "
                f"normal_route_cost={analysis.normal_cost!r} "
                f"candidates={[{'source': repr(c.destination), 'route_cost': c.total_cost, 'detour': c.detour, 'reachable': c.reachable} for c in analysis.candidates]!r} "
                f"selected_source={repr(selected.destination) if selected else None!r} "
                f"opportunistic_detour_threshold={self.opportunistic_detour_threshold!r} "
                f"decision={'HEAL' if decision else 'CONTINUE'}"
            ),
            trace=True,
        )
        return decision

    def _completed_nearby_recovery_available(self, readiness: ProgressionReadinessDiagnostic) -> bool:
        """Return whether recovery has a bounded, executable nearby route."""

        if not self._completed_recovery_route_available(readiness):
            return False
        distance = getattr(getattr(readiness, "recovery", None), "distance_to_center", None)
        return bool(distance is not None and distance <= self.opportunistic_detour_threshold)

    # Optional work: training, free-item detours and encounter hunts. Required progression is never held back by the reserve.
    _OPTIONAL_WORK_PREFIXES = ("prepare_", "collect_item:", "obtain_encounter:")

    def _retreat_reserve_is_broken(self, readiness: ProgressionReadinessDiagnostic) -> bool:
        """Whether optional work should stop for a retreat while a safe route back still exists.

        Only when the healing source is FAR (beyond the opportunistic detour, which the ordinary benefit rule does not cover from there) and the
        recovery worker holds a completed safe route to it. With no safe route there is nothing to retreat along; with a near Center the ordinary
        rule heals. The reserve itself is ``resource_policy.retreat_reserve_shortfall``.
        """

        objective_id = getattr(readiness, "objective_id", None)
        if not (isinstance(objective_id, str) and objective_id.startswith(self._OPTIONAL_WORK_PREFIXES)):
            return False
        snapshot = getattr(readiness, "resource_snapshot", None)
        if snapshot is None or not self._completed_recovery_route_available(readiness):
            return False
        distance = getattr(getattr(readiness, "recovery", None), "distance_to_center", None)
        if distance is None or distance <= self.opportunistic_detour_threshold:
            return False
        shortfall = retreat_reserve_shortfall(snapshot)
        if shortfall is None:
            return False
        global _last_retreat_reserve_signature
        signature = (objective_id, getattr(readiness, "current_map", None), shortfall)
        if signature == _last_retreat_reserve_signature:
            return True
        _last_retreat_reserve_signature = signature
        print_always(
            lambda: (
                "RETREAT_RESERVE_BROKEN: "
                f"objective={objective_id!r} distance={distance!r} shortfall={shortfall!r} "
                f"destination={getattr(getattr(readiness, 'recovery', None), 'center_location', None)!r}"
            ),
        )
        return True

    @staticmethod
    def _completed_recovery_route_available(readiness: ProgressionReadinessDiagnostic) -> bool:
        """Return whether the recovery worker supplied an executable safe route."""

        recovery = getattr(readiness, "recovery", None)
        available = bool(recovery and recovery.center_available)
        safe = bool(recovery and recovery.safe_to_reach_center)
        return bool(available and safe and getattr(recovery, "route", None) is not None)

    @staticmethod
    def _recovery_result(readiness: ProgressionReadinessDiagnostic, reason: ReadinessReason) -> ReadinessResult:
        """Convert recovery capability availability into a policy result."""

        if getattr(readiness, "recovery_availability", Availability.UNKNOWN) is Availability.KNOWN:
            return ReadinessResult(ReadinessDecision.RECOVER, reason)
        if getattr(readiness, "recovery_availability", Availability.UNKNOWN) is Availability.UNAVAILABLE:
            return ReadinessResult(ReadinessDecision.UNKNOWN, ReadinessReason.RECOVERY_UNAVAILABLE)
        return ReadinessResult(ReadinessDecision.UNKNOWN, ReadinessReason.RECOVERY_CAPABILITY_UNKNOWN)


def _has_imminent_trainer(readiness: ProgressionReadinessDiagnostic) -> bool:
    """Require direct same-map range evidence; never infer from map presence."""
    for trainer in getattr(readiness, "trainers", ()):
        if trainer.defeated is True or trainer.defeated is None:
            continue
        if trainer.trainer_range is None or trainer.distance is None:
            continue
        if trainer.distance <= trainer.trainer_range and trainer.relationship == "nearby":
            return True
    return False


def _is_trainer_engagement_goal(goal: Any) -> bool:
    """Return whether a navigation goal intentionally approaches a trainer."""

    target = goal if getattr(goal, "trainer_id", None) is not None else getattr(goal, "target", None)
    return getattr(target, "trainer_id", None) is not None


def _status_is_curable(status: str | None) -> bool:
    """Return whether a status value represents an active living condition."""

    normalized = getattr(status, "value", status)
    normalized = str(normalized or "none").strip().casefold().replace(" ", "_")
    return normalized not in {"", "none", "normal", "healthy"}


def _status_is_poison(status: str | None) -> bool:
    """Return whether a status drains HP during overworld movement."""

    normalized = getattr(status, "value", status)
    normalized = str(normalized or "none").strip().casefold().replace(" ", "_")
    return normalized in {"poison", "poisoned", "bad_poison", "badly_poisoned"}


def _party(snapshot: NuzlockeSnapshot) -> tuple[PartyReadinessMember, ...]:
    """Normalize party observations for readiness reporting."""

    if not snapshot.party_available:
        return ()
    return tuple(
        PartyReadinessMember(
            p.party_index,
            p.species,
            p.current_hp,
            p.max_hp,
            p.current_hp / p.max_hp if p.max_hp > 0 else 0.0,
            p.fainted,
            not p.fainted and p.current_hp > 0,
            p.status,
        )
        for p in snapshot.party
    )


def _party_from_resource_snapshot(resource_snapshot: ResourceSnapshot) -> tuple[PartyReadinessMember, ...]:
    """Build readiness members from a valid resource-party fallback."""

    return tuple(
        PartyReadinessMember(
            index,
            "UNKNOWN",
            member.current_hp,
            member.max_hp,
            member.hp_ratio,
            member.fainted,
            not member.fainted and member.current_hp > 0,
            member.status or "none",
        )
        for index, member in enumerate(resource_snapshot.party)
    )


def build_progression_readiness_diagnostic(
    snapshot: NuzlockeSnapshot,
    *,
    objective_id: str | None = None,
    objective_status: str | None = None,
    destination: Any = None,
    navigation_goal: Any = None,
    campaign_mode: str | None = None,
    overworld: Any = None,
    resource_snapshot: ResourceSnapshot | None = None,
    recovery: RouteRecovery | None = None,
    recovery_availability: Availability | None = None,
    overworld_availability: Availability = Availability.UNKNOWN,
    overworld_reason: str | None = None,
    resource_availability: Availability | None = None,
    resource_reason: str | None = None,
    route_analysis: "RouteAnalysis | None" = None,
    targetless: bool = False,
    route_analysis_pending: bool = False,
    route_analysis_timed_out: bool = False,
    trainer_checkpoint: Any = None,
    trainer_readiness: Any = None,
    trainer_engagement_required: bool = False,
    trainer_risks: tuple = (),
    encounter_stage: Any = None,
    capture_party_unsafe: bool | None = None,
    capture_party_unprepared: bool | None = None,
    capture_coverage: Any = None,
    route_difficulty: float | None = None,
    restock_phase: str | None = None,
    losing_is_acceptable: bool = False,
) -> ProgressionReadinessDiagnostic:
    """Build a point-in-time diagnostic without applying a survival policy."""
    members = _party(snapshot)
    party_availability = Availability.KNOWN if snapshot.party_available else Availability.UNAVAILABLE
    # The normalized campaign snapshot and the resource reader use separate
    # ROM access paths. At a battle/script boundary the former can be
    # temporarily unavailable while the latter still has a complete party.
    # Preserve that known party rather than converting it into a false
    # no-usable-Pokémon signal.
    if (
        (not snapshot.party_available or not snapshot.party)
        and resource_snapshot is not None
        and resource_snapshot.observation_status is ResourceObservationStatus.VALID
        and resource_snapshot.party
    ):
        members = _party_from_resource_snapshot(resource_snapshot)
        party_availability = Availability.KNOWN
    usable = None if party_availability is not Availability.KNOWN else any(p.usable for p in members)
    healing = (
        None
        if resource_snapshot is None
        else bool(resource_snapshot.bag_healing_items or resource_snapshot.pc_healing_items)
    )
    trainers: list[TrainerHazardObservation] = []
    if overworld is not None:
        player = overworld.player_coordinates
        for obj in overworld.objects:
            if obj.trainer_type in (None, "None"):
                continue
            distance = None
            relationship = "map_present"
            if obj.location[0] == overworld.map_id:
                distance = abs(player[0] - obj.location[1][0]) + abs(player[1] - obj.location[1][1])
                relationship = "nearby" if distance <= (obj.trainer_range or 0) else "same_map"
            trainers.append(
                TrainerHazardObservation(
                    obj.local_id,
                    obj.trainer_type,
                    obj.trainer_range,
                    obj.trainer_defeated,
                    distance,
                    relationship,
                    None,
                    None,
                )
            )
    trainer_availability = Availability.KNOWN if overworld is not None else Availability.UNAVAILABLE
    navigation_availability = (
        Availability.KNOWN
        if overworld is not None and navigation_goal is not None
        else (Availability.NOT_APPLICABLE if navigation_goal is None else Availability.UNAVAILABLE)
    )
    return ProgressionReadinessDiagnostic(
        objective_id,
        objective_status,
        destination,
        navigation_goal,
        (overworld.map_id if overworld is not None else (snapshot.player.map_group, snapshot.player.map_number)),
        (overworld.player_coordinates if overworld is not None else snapshot.player.coordinates),
        getattr(snapshot.game_state, "name", None),
        campaign_mode,
        members,
        usable,
        healing,
        recovery,
        tuple(trainers),
        "NOT_EVALUATED",
        party_availability,
        trainer_availability,
        recovery_availability or (Availability.KNOWN if recovery is not None else Availability.UNAVAILABLE),
        navigation_availability,
        Availability.KNOWN if snapshot.player_available else Availability.UNAVAILABLE,
        overworld_availability,
        overworld_reason,
        (
            resource_availability
            if resource_availability is not None
            else (
                Availability.UNKNOWN
                if resource_snapshot is not None and resource_snapshot.observation_status.value != "valid"
                else Availability.KNOWN
            )
        ),
        resource_reason,
        None,
        None,
        route_analysis,
        targetless,
        route_analysis_pending,
        route_analysis_timed_out,
        resource_snapshot,
        trainer_checkpoint,
        trainer_readiness,
        trainer_engagement_required,
        trainer_risks,
        encounter_stage,
        capture_party_unsafe=capture_party_unsafe,
        capture_party_unprepared=capture_party_unprepared,
        capture_coverage=capture_coverage,
        route_difficulty=route_difficulty,
        losing_is_acceptable=losing_is_acceptable,
        restock_phase=restock_phase,
    )


def _readiness_calculation_pending(value) -> bool:
    """Return whether a readiness value contains unfinished route or battle-assessment work.

    A trainer assessment running on the background worker reports ``PENDING_REASON``; like a pending route it
    must be polled again, never cached as an answer (run 35: the scheduler cached the pending UNKNOWN, nothing
    re-asked, and the bot idled for minutes in ``TRAINER_BATTLE_UNKNOWN``).
    """

    from modules.trainer_readiness import PENDING_REASON

    return bool(
        getattr(value, "route_analysis_pending", False)
        or getattr(getattr(value, "recovery", None), "calculation_pending", False)
        or getattr(getattr(value, "trainer_readiness", None), "reason", None) == PENDING_REASON
    )


def _readiness_calculation_timed_out(value) -> bool:
    """Return whether a bounded recovery or analysis job timed out."""

    return bool(
        getattr(value, "route_analysis_timed_out", False)
        or getattr(getattr(value, "recovery", None), "calculation_timed_out", False)
    )


def evaluate_progression_readiness(
    readiness: ProgressionReadinessDiagnostic,
    policy: CampaignReadinessPolicy | None = None,
) -> ProgressionReadinessDiagnostic:
    """Evaluate and return a diagnostic enriched with the pure policy result."""
    result = (policy or CampaignReadinessPolicy()).evaluate(readiness)
    active_policy = policy or CampaignReadinessPolicy()
    recovery = readiness.recovery
    diagnostic_print(
        lambda: (
            "READINESS_POLICY_AFTER: "
            f"evaluation_id={id(readiness)} map={readiness.current_map!r} "
            f"location={readiness.current_coordinates!r} lowest_hp_ratio={readiness.lowest_hp_ratio!r} "
            f"critical_threshold={active_policy.critical_hp_ratio_for(readiness.objective_id)!r} "
            f"status_threshold={active_policy.status_hp_ratio_for(readiness.objective_id)!r} "
            f"critical={readiness.lowest_hp_ratio is not None and readiness.lowest_hp_ratio < active_policy.critical_hp_ratio_for(readiness.objective_id)} "
            f"heal_benefit=({active_policy.heal_benefit(readiness).describe()}) "
            f"imminent_trainer={_has_imminent_trainer(readiness)} "
            f"recovery_availability_known={readiness.recovery_availability is Availability.KNOWN} "
            f"center_available={bool(recovery and recovery.center_available)} "
            f"center_safe={bool(recovery and recovery.safe_to_reach_center)} "
            f"distance_known={bool(recovery and recovery.distance_to_center is not None)} "
            f"distance={getattr(recovery, 'distance_to_center', None)!r} "
            f"opportunistic_detour_threshold={active_policy.opportunistic_detour_threshold!r} "
            f"decision={result.decision.value} reason={result.reason.value}"
        ),
        trace=True,
    )
    return replace(readiness, readiness_decision=result.decision, readiness_reason=result.reason)
