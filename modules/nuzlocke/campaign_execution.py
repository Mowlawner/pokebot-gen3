"""Pure translation from campaign objectives to tactical execution requests.

This adapter deliberately stops at existing immutable ``Goal`` objects.  A
future controller may hand a READY result to the tactical execution layer;
translation itself performs no emulator or filesystem work.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable, Iterator

from modules.goals import (
    ActivateTrigger,
    EngageTrainer,
    Goal,
    NavigationGoal,
    EARLY_POKEBALL_TRIGGER_ID,
    FRLG_LAB_RIVAL_TRIGGER_ID,
    INTRODUCTORY_RIVAL_TRIGGER_ID,
)

from .campaign_objectives import CampaignObjective, ObjectiveSelection, ObjectiveStatus
from .game_data import campaign_capability, capability_definition as game_capability_definition
from .capture_policy import EncounterMethod


@dataclass(frozen=True)
class _EmeraldCampaignDelegate:
    """Lazy delegate that mounts the ROM-specific Emerald capability."""

    objective_id: str

    def __call__(self, _objective: Goal) -> Iterator[object]:
        """Run the active game's observation owner for this campaign milestone."""

        yield from campaign_capability(self.objective_id)


class CampaignExecutionStatus(Enum):
    """Translation status returned before any tactical execution begins."""

    READY = "ready"
    BLOCKED = "blocked"
    UNKNOWN = "unknown"
    COMPLETE = "complete"
    FAILED = "failed"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, slots=True)
class CampaignExecutionResult:
    """The safe-to-consume result of adapting one objective selection."""

    objective: CampaignObjective | None
    status: CampaignExecutionStatus
    reason: str
    execution_id: str | None = None
    tactical_goal: Goal | None = None
    capability: Callable[[], Iterator[object]] | None = None


class CampaignExecutionAdapter:
    """Translate known campaign objectives without executing them."""

    @staticmethod
    def translate(selection: ObjectiveSelection) -> CampaignExecutionResult:
        """Return a deterministic tactical request or a structured refusal."""

        if not isinstance(selection, ObjectiveSelection):
            return CampaignExecutionResult(None, CampaignExecutionStatus.UNSUPPORTED, "malformed objective selection")

        status_map = {
            ObjectiveStatus.BLOCKED: CampaignExecutionStatus.BLOCKED,
            ObjectiveStatus.UNKNOWN: CampaignExecutionStatus.UNKNOWN,
            ObjectiveStatus.COMPLETE: CampaignExecutionStatus.COMPLETE,
            ObjectiveStatus.FAILED: CampaignExecutionStatus.FAILED,
        }
        if selection.status in status_map:
            objective = selection.objective
            return CampaignExecutionResult(
                objective,
                status_map[selection.status],
                selection.reason,
                objective.execution_id if objective is not None else None,
            )

        objective = selection.objective
        if selection.status is not ObjectiveStatus.READY:
            return CampaignExecutionResult(
                objective,
                CampaignExecutionStatus.UNSUPPORTED,
                f"unsupported objective-selection status: {selection.status!r}",
                objective.execution_id if isinstance(objective, CampaignObjective) else None,
            )
        if not isinstance(objective, CampaignObjective):
            return CampaignExecutionResult(None, CampaignExecutionStatus.UNSUPPORTED, "malformed ready objective")

        if objective.objective_id == "HEAL_PARTY":
            from .resource_runtime import execute_heal_party

            return CampaignExecutionResult(
                objective,
                CampaignExecutionStatus.READY,
                "mounted observation-driven party healing capability",
                objective.execution_id,
                capability=execute_heal_party,
            )

        if objective.objective_id == "complete_intro_rival":
            goal = objective.tactical_target
            if not isinstance(goal, ActivateTrigger) or goal.trigger_id not in (
                INTRODUCTORY_RIVAL_TRIGGER_ID,
                FRLG_LAB_RIVAL_TRIGGER_ID,
            ):
                return CampaignExecutionResult(
                    objective,
                    CampaignExecutionStatus.UNSUPPORTED,
                    "complete_intro_rival has no valid introductory rival goal",
                    objective.execution_id,
                )
            # The introductory-rival script includes Emerald-owned dialogue,
            # yes/no confirmation, and the starter nickname screen.
            from .resource_runtime import CampaignCapability

            return CampaignExecutionResult(
                objective,
                CampaignExecutionStatus.READY,
                "translated to the existing introductory rival tactical goal",
                objective.execution_id,
                goal,
                capability=CampaignCapability(
                    objective.objective_id,
                    objective.resource_policy,
                    goal,
                    delegate=_EmeraldCampaignDelegate(objective.objective_id),
                ),
            )

        if objective.objective_id.startswith("obtain_encounter:"):
            goal = objective.tactical_target
            if not isinstance(goal, NavigationGoal):
                return CampaignExecutionResult(
                    objective,
                    CampaignExecutionStatus.UNSUPPORTED,
                    "encounter objective has no valid navigation goal",
                    objective.execution_id,
                )
            method = objective.encounter_method or EncounterMethod.LAND
            if not isinstance(method, EncounterMethod):
                return CampaignExecutionResult(
                    objective,
                    CampaignExecutionStatus.UNSUPPORTED,
                    f"encounter objective has malformed encounter method {method!r}",
                    objective.execution_id,
                    goal,
                )
            if method is not EncounterMethod.LAND:
                return CampaignExecutionResult(
                    objective,
                    CampaignExecutionStatus.UNSUPPORTED,
                    f"encounter method {method.value!r} is not supported by the campaign executor",
                    objective.execution_id,
                    goal,
                )
            return CampaignExecutionResult(
                objective,
                CampaignExecutionStatus.READY,
                f"translated {method.value} encounter objective to SEEK navigation",
                objective.execution_id,
                goal,
                capability=lambda: __import__(
                    "modules.nuzlocke.resource_runtime", fromlist=["execute_campaign_encounter"]
                ).execute_campaign_encounter(goal.target.target_map, encounter_method=method),
            )

        if objective.objective_id.startswith("collect_item:"):
            from .pickup_tasks import pickup_of

            pickup = getattr(objective, "pickup", None) or pickup_of(objective.objective_id)
            if pickup is None:
                return CampaignExecutionResult(
                    objective,
                    CampaignExecutionStatus.UNSUPPORTED,
                    "collect_item objective names no derived pickup",
                    objective.execution_id,
                )
            from .item_pickup_runtime import execute_item_pickup

            return CampaignExecutionResult(
                objective,
                CampaignExecutionStatus.READY,
                f"mounted free-item pickup of {pickup.item} on {pickup.map_name}",
                objective.execution_id,
                capability=lambda: execute_item_pickup(pickup),
            )

        from .game_data import bosses as game_bosses

        # A boss's preparation objective is ``prepare_<boss id>`` (``prepare_roxanne``, ``prepare_brock``): found from the active game's boss table, not from one id.
        preparing_for = next(
            (boss for boss in game_bosses() if objective.objective_id == f"prepare_{boss.boss_id}"), None
        )
        if preparing_for is not None:
            capability_definition = game_capability_definition(objective.objective_id)
            if (
                capability_definition is None
                or capability_definition.semantic_target is None
                or capability_definition.preparation_level is None
            ):
                return CampaignExecutionResult(
                    objective,
                    CampaignExecutionStatus.UNSUPPORTED,
                    f"{objective.objective_id} has no registered preparation capability",
                    objective.execution_id,
                )
            from .resource_runtime import boss_guaranteed_check, boss_ready_check, execute_campaign_preparation

            boss_objective_id = preparing_for.objective_id

            def _boss_gym_maps() -> tuple:
                """The map holding the boss (her gym): its other trainers are preparation's first choice for EXP."""

                boss = game_capability_definition(boss_objective_id)
                target = getattr(getattr(boss, "semantic_target", None), "target_map", None)
                return (target,) if target is not None else ()

            return CampaignExecutionResult(
                objective,
                CampaignExecutionStatus.READY,
                f"mounted bounded preparation capability for {preparing_for.boss_id}",
                objective.execution_id,
                capability=lambda: execute_campaign_preparation(
                    capability_definition.semantic_target.target_map,
                    # The boss table is per game (Ruby's Brawly is not Emerald's), so its level, not the registry capability's, is the target.
                    target_level=preparing_for.preparation_level or capability_definition.preparation_level,
                    ready_check=boss_ready_check(boss_objective_id),
                    guaranteed_check=boss_guaranteed_check(boss_objective_id),
                    extra_trainer_maps=_boss_gym_maps(),
                    objective_id=objective.objective_id,
                    minimum_level=preparing_for.minimum_level,
                ),
            )

        # Preparation decisions supply an explicit trainer target and policy;
        # keep the adapter generic so the live controller can mount the normal
        # navigation loop without ROM-specific battle code here.
        if isinstance(objective.tactical_target, NavigationGoal) and isinstance(
            objective.tactical_target.target, EngageTrainer
        ):
            return CampaignExecutionResult(
                objective,
                CampaignExecutionStatus.READY,
                "translated trainer preparation objective to targeted navigation",
                objective.execution_id,
                objective.tactical_target,
            )

        capability_definition = game_capability_definition(objective.objective_id)
        if capability_definition is not None:
            # Keep the selector ROM-neutral and import emulator code only when
            # a live Emerald objective is actually mounted.
            return CampaignExecutionResult(
                objective,
                CampaignExecutionStatus.READY,
                f"mounted {capability_definition.capability_id} for {objective.objective_id}",
                objective.execution_id,
                capability=lambda: campaign_capability(capability_definition.objective_id),
                tactical_goal=capability_definition.readiness_goal,
            )

        if objective.objective_id == "confirm_early_pokeballs":
            goal = objective.tactical_target
            if isinstance(goal, ActivateTrigger) and goal.trigger_id == EARLY_POKEBALL_TRIGGER_ID:
                return CampaignExecutionResult(
                    objective,
                    CampaignExecutionStatus.READY,
                    "translated to the existing Professor Birch interaction goal",
                    objective.execution_id,
                    goal,
                )
            return CampaignExecutionResult(
                objective,
                CampaignExecutionStatus.UNSUPPORTED,
                "Poké Ball objective has no valid Professor Birch interaction goal",
                objective.execution_id,
            )

        return CampaignExecutionResult(
            objective,
            CampaignExecutionStatus.UNSUPPORTED,
            f"unknown campaign objective ID: {objective.objective_id!r}",
            objective.execution_id,
        )


def adapt_campaign_execution(selection: ObjectiveSelection) -> CampaignExecutionResult:
    """Functional convenience API for :meth:`CampaignExecutionAdapter.translate`."""

    return CampaignExecutionAdapter.translate(selection)
