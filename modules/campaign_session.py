"""The campaign's mutable session state, in one place and in small records.

Campaign state used to be 28 loose ``context.campaign_*`` attributes that anything could read or write, with no
statement of who owns what or what resets it. Several live stalls came from that (stale encounter-stage evidence with
no owner, a cached verdict outliving the fact it described). This module groups the same fields into five small
records, each with one owner-shaped purpose, inside one ``CampaignSession``. The session holds data only: no policy,
no behavior beyond ``reset`` and ``snapshot``. ``BotContext`` still exposes every legacy name (``context.campaign_*``)
as a delegating property, so call sites do not change while ownership is made explicit.
"""

from __future__ import annotations

from dataclasses import MISSING, dataclass, field, fields
from typing import Any


@dataclass(slots=True)
class TrainerState:
    """The trainer checkpoint the campaign is preparing for or fighting, and what it knows about the others."""

    checkpoint: Any = None
    readiness: Any = None
    # Lead rotation owns the party menu while a trainer-exposure generator is suspended.
    lead_rotation: Any = None
    boss_plan: Any = None
    boss_readiness: Any = None
    # ROM-backed facts for every undefeated trainer hazard visible at the current readiness boundary.
    facts: tuple = ()
    defeated_ids: set = field(default_factory=set)
    defeated_session_id: Any = None
    active_checkpoint: Any = None
    # (trainee index, partner index, objective id): the trainee shares the first foe's EXP and swaps out first.
    trainee_first_rotation: tuple | None = None


@dataclass(slots=True)
class PreparationState:
    """Training and capture preparation bookkeeping."""

    target: str | None = None
    # The level a known mandatory trainer's preparation aims for.
    ceiling: int | None = None
    exp_budget: Any = None
    # Encounter objectives whose baseline capture preparation was tried (or ruled out), and mounts per objective.
    capture_prep_done: set = field(default_factory=set)
    capture_prep_attempts: dict = field(default_factory=dict)
    # The no-overleveling plan for the mounted capture preparation (``training_plan_runtime.TrainingPlanOutcome``), and
    # each planned member's target level by Pokémon identity. A member at its target must not take part in the fights.
    training_plan: Any = None
    training_targets: dict = field(default_factory=dict)
    # The standing decision "train member X" (``nuzlocke.training_assignment``) and the member on deck after it.
    training_assignment: Any = None
    training_on_deck: Any = None
    # Training maps the fallback ladder refused for a while: map id -> time.monotonic() deadline.
    rejected_training_maps: dict = field(default_factory=dict)


@dataclass(slots=True)
class ObjectiveState:
    """What the mounted objective owns."""

    # Set while a mounted objective owns a mandatory trainer battle.
    mandatory_battle_objective: str | None = None
    # The trainer affordances that objective itself owns; the only trainers its navigation may reach.
    objective_trainer_ids: frozenset = frozenset()
    # Objective id of the tactical loop being stepped; stamps encounter-stage evidence with its owner.
    tactical_owner: str | None = None
    capability_completion_latch: str | None = None
    restock_deferral: tuple | None = None
    restock_deferred: dict | None = None
    continuation_route: Any = None
    # The funding/restock capability's phase, its owner, and the objective it interrupted (carried across a recovery or a hand-off).
    restock_phase: str | None = None
    restock_owner: str | None = None
    restock_parent_objective_id: str | None = None


@dataclass(slots=True)
class RecoveryState:
    """The live recovery attempt (cleared at the start of each new attempt)."""

    phase: Any = None
    observed_triggers: Any = None
    pc_target: Any = None
    pc_status: Any = None
    retry_count: int = 0
    # Set by the controller's fallback ladder: forget a failed search and run it again from scratch (consumed by the campaign mode).
    research_requested: bool = False


@dataclass(slots=True)
class EvidenceState:
    """Observations that other owners consume at the next boundary."""

    # Immutable AVOID-versus-IGNORE evidence from the encounter-stage owner (stamped with its objective).
    encounter_stage: Any = None
    # Live proof, from a failed trainer-safe search to a scripted goal, of which trainers cut the only route to it.
    scripted_route: Any = None
    readiness_diagnostic: Any = None
    # The last frontier diagnostics key printed, so the same frontier is not printed twice (per run).
    frontier_diagnostics_key: Any = None
    wild_battle_intent: str | None = None
    allow_exp_tag: bool = True


@dataclass(slots=True)
class BandState:
    """Members below the level band brought up first (``NUZLOCKE_BAND_CATCHUP``): the current catch-up, and how often it was assigned / tagged."""

    catchup: Any = None
    catchup_count: int = 0
    catchup_tags: int = 0


@dataclass(slots=True)
class CampaignSession:
    trainer: TrainerState = field(default_factory=TrainerState)
    preparation: PreparationState = field(default_factory=PreparationState)
    objective: ObjectiveState = field(default_factory=ObjectiveState)
    recovery: RecoveryState = field(default_factory=RecoveryState)
    evidence: EvidenceState = field(default_factory=EvidenceState)
    band: BandState = field(default_factory=BandState)

    def reset(self) -> None:
        """Return every record to its defaults (a fresh run or a fresh controller)."""

        for record_field in fields(self):
            setattr(self, record_field.name, record_field.default_factory())

    def snapshot(self) -> dict[str, dict[str, str]]:
        """A compact, loggable view: record -> field -> short repr (only fields that differ from their default)."""

        view: dict[str, dict[str, str]] = {}
        for record_field in fields(self):
            record = getattr(self, record_field.name)
            changed = {}
            for item in fields(record):
                value = getattr(record, item.name)
                if value != _default_of(item):
                    text = repr(value)
                    changed[item.name] = text if len(text) <= 120 else text[:117] + "..."
            if changed:
                view[record_field.name] = changed
        return view


def _default_of(item) -> Any:
    if item.default is not MISSING:
        return item.default
    if item.default_factory is not MISSING:
        return item.default_factory()
    return None


def reset_field(record: Any, name: str) -> None:
    """Set one field back to its default."""

    for item in fields(record):
        if item.name == name:
            setattr(record, name, _default_of(item))
            return
    raise AttributeError(name)


# Legacy ``context.campaign_*`` attribute -> (session record, field). The only place the old names are listed.
LEGACY_FIELDS: dict[str, tuple[str, str]] = {
    "campaign_trainer_checkpoint": ("trainer", "checkpoint"),
    "campaign_trainer_readiness": ("trainer", "readiness"),
    "campaign_trainer_lead_rotation": ("trainer", "lead_rotation"),
    "campaign_boss_plan": ("trainer", "boss_plan"),
    "campaign_boss_readiness": ("trainer", "boss_readiness"),
    "campaign_trainer_facts": ("trainer", "facts"),
    "campaign_defeated_trainer_ids": ("trainer", "defeated_ids"),
    "campaign_defeated_trainer_session_id": ("trainer", "defeated_session_id"),
    "campaign_active_trainer_checkpoint": ("trainer", "active_checkpoint"),
    "campaign_trainee_first_rotation": ("trainer", "trainee_first_rotation"),
    "campaign_preparation_target": ("preparation", "target"),
    "campaign_preparation_ceiling": ("preparation", "ceiling"),
    "campaign_training_plan": ("preparation", "training_plan"),
    "campaign_training_targets": ("preparation", "training_targets"),
    "campaign_preparation_exp_budget": ("preparation", "exp_budget"),
    "campaign_capture_prep_done": ("preparation", "capture_prep_done"),
    "campaign_capture_prep_attempts": ("preparation", "capture_prep_attempts"),
    "campaign_mandatory_battle_objective": ("objective", "mandatory_battle_objective"),
    "campaign_objective_trainer_ids": ("objective", "objective_trainer_ids"),
    "campaign_tactical_owner": ("objective", "tactical_owner"),
    "campaign_capability_completion_latch": ("objective", "capability_completion_latch"),
    "campaign_restock_deferral": ("objective", "restock_deferral"),
    "campaign_restock_deferred": ("objective", "restock_deferred"),
    "campaign_continuation_route": ("objective", "continuation_route"),
    "campaign_recovery_phase": ("recovery", "phase"),
    "campaign_recovery_observed_triggers": ("recovery", "observed_triggers"),
    "campaign_recovery_pc_target": ("recovery", "pc_target"),
    "campaign_recovery_pc_status": ("recovery", "pc_status"),
    "campaign_recovery_retry_count": ("recovery", "retry_count"),
    "campaign_recovery_research_requested": ("recovery", "research_requested"),
    "campaign_encounter_stage": ("evidence", "encounter_stage"),
    "campaign_scripted_route": ("evidence", "scripted_route"),
    "campaign_readiness_diagnostic": ("evidence", "readiness_diagnostic"),
    "campaign_wild_battle_intent": ("evidence", "wild_battle_intent"),
    "campaign_allow_exp_tag": ("evidence", "allow_exp_tag"),
    "campaign_frontier_diagnostics_key": ("evidence", "frontier_diagnostics_key"),
    "campaign_restock_phase": ("objective", "restock_phase"),
    "campaign_restock_owner": ("objective", "restock_owner"),
    "campaign_restock_parent_objective_id": ("objective", "restock_parent_objective_id"),
    "campaign_training_assignment": ("preparation", "training_assignment"),
    "campaign_band_catchup": ("band", "catchup"),
    "campaign_band_catchup_count": ("band", "catchup_count"),
    "campaign_band_catchup_tags": ("band", "catchup_tags"),
    "campaign_training_on_deck": ("preparation", "training_on_deck"),
    "campaign_rejected_training_maps": ("preparation", "rejected_training_maps"),
}

# ``context.campaign_*`` names that are deliberately NOT per-run session state, each with its reason. A new ``context.campaign_*``
# attribute must be added to ``LEGACY_FIELDS`` (so a fresh run resets it) or here (``tests/test_campaign_session_registry.py``).
NOT_SESSION_STATE: dict[str, str] = {
    "campaign_status": "the controller's published status; owned by its setter, rebuilt every step",
    "campaign_owned": "a per-battle flag the campaign sets for the battle planner",
    "campaign_blocked_objectives": "an operator opt-in read with getattr (never written by the bot)",
    "campaign_blocked_reasons": "the error text of each given-up objective, written beside campaign_blocked_objectives for the blocked-encounter log",
    "campaign_allow_exp_chain": "an operator opt-out read with getattr (never written by the bot)",
    "campaign_background_planner": "an operator opt-out read with getattr (never written by the bot)",
    "campaign_search_process": "an operator opt-out read with getattr (never written by the bot)",
    "campaign_wild_foe_model": "an operator opt-out read with getattr (never written by the bot)",
    "campaign_rollout_planning": "an operator opt-out read with getattr (never written by the bot)",
    "campaign_objective": "a diagnostic read of a name nothing sets (it prints None); not state",
    "campaign_preparation_accepted": "the acceptance store (``preparation_acceptance``) keeps it by name, tied to the party it was made for; the replay bookkeeping reads and restores it",
}


def install_legacy_properties(cls) -> None:
    """Expose each legacy name on ``cls`` as a property that reads and writes the session record."""

    def make(record_name: str, field_name: str):
        def getter(self):
            return getattr(getattr(self.campaign, record_name), field_name)

        def setter(self, value):
            setattr(getattr(self.campaign, record_name), field_name, value)

        def deleter(self):
            # ``unittest.mock.patch.object`` deletes before it restores; a reset is the closest honest meaning.
            reset_field(getattr(self.campaign, record_name), field_name)

        return property(getter, setter, deleter, doc=f"Legacy alias of ``campaign.{record_name}.{field_name}``.")

    for legacy, (record_name, field_name) in LEGACY_FIELDS.items():
        setattr(cls, legacy, make(record_name, field_name))


__all__ = [
    "CampaignSession",
    "NOT_SESSION_STATE",
    "EvidenceState",
    "LEGACY_FIELDS",
    "ObjectiveState",
    "PreparationState",
    "RecoveryState",
    "TrainerState",
    "install_legacy_properties",
    "reset_field",
]
