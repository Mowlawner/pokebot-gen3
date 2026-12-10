import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from modules.context import context
from modules.goals import Goal, ReachLocation, SemanticTarget
from modules.navigation import IntermediateRouteAnalysis, RouteAnalysis
from modules.nuzlocke.campaign_controller import CampaignController, CampaignControllerStatus
from modules.nuzlocke.campaign_execution import CampaignExecutionResult, CampaignExecutionStatus
from modules.nuzlocke.campaign_objectives import CampaignObjective, ObjectiveSelection, ObjectiveStatus
from modules.nuzlocke.campaign_state import Fact, FactStatus
from modules.nuzlocke.campaign_status import recovery_status
from modules.nuzlocke.readiness_diagnostics import (
    Availability,
    ProgressionReadinessDiagnostic,
    ReadinessDecision,
    ReadinessReason,
    TrainerHazardObservation,
)
from modules.nuzlocke.resource_runtime import RunLostError


def readiness(decision=ReadinessDecision.RECOVER, game_state="OVERWORLD"):
    trainer_availability = Availability.UNAVAILABLE if decision is ReadinessDecision.UNKNOWN else Availability.KNOWN
    route_analysis = None
    if decision is ReadinessDecision.RECOVER and game_state == "OVERWORLD":
        route_analysis = RouteAnalysis(
            Goal(),
            "normal-route",
            40,
            (
                IntermediateRouteAnalysis(
                    ReachLocation(("OLDale", (5, 6))),
                    48,
                    8,
                    True,
                    first_route=SimpleNamespace(metrics=SimpleNamespace(total_route_cost=8)),
                ),
            ),
        )
    return ProgressionReadinessDiagnostic(
        "reach_generic",
        "ready",
        None,
        Goal(),
        (1, 2),
        (3, 4),
        game_state,
        "test",
        (SimpleNamespace(usable=True, hp_ratio=1.0 if decision is ReadinessDecision.CONTINUE else 0.1, fainted=False),),
        True,
        None,
        None,
        (TrainerHazardObservation(1, "Normal", 4, False, 3, "nearby", None),),
        "NOT_EVALUATED",
        Availability.KNOWN,
        trainer_availability,
        Availability.KNOWN,
        Availability.KNOWN,
        overworld_availability=(Availability.UNKNOWN if decision is ReadinessDecision.UNKNOWN else Availability.KNOWN),
        readiness_decision=decision,
        readiness_reason=(
            ReadinessReason.OVERWORLD_UNAVAILABLE
            if decision is ReadinessDecision.UNKNOWN
            else ReadinessReason.CRITICAL_PARTY_HP
        ),
        route_analysis=route_analysis,
    )


class CampaignRecoveryIntegrationTests(unittest.TestCase):
    def _safety_fixture(self, restored=False):
        state = SimpleNamespace(party=Fact.known(SimpleNamespace(restored=restored)))
        parent = CampaignObjective(
            "complete_intro_rival", "parent", (), SimpleNamespace(evaluate=lambda _: Fact.known(False))
        )
        safety = CampaignObjective(
            "SAFETY",
            "safety",
            (),
            SimpleNamespace(evaluate=lambda value: Fact.known(value.party.value.restored)),
            task_kind="safety",
        )
        parent_selection = ObjectiveSelection(parent, ObjectiveStatus.READY, "parent")
        safety_selection = ObjectiveSelection(safety, ObjectiveStatus.READY, "safety")
        steps = []

        def adapter(selection):
            if selection.objective is safety:
                return CampaignExecutionResult(
                    safety, CampaignExecutionStatus.READY, "safety", capability=lambda: iter((steps.append("safety"),))
                )
            return CampaignExecutionResult(parent, CampaignExecutionStatus.READY, "parent", tactical_goal=Goal())

        controller = CampaignController(
            lambda: state,
            selector=lambda _: parent_selection,
            adapter=adapter,
            tactical_loop_factory=lambda _: iter((steps.append("parent"),)),
        )
        controller.last_selection = safety_selection
        controller.current_objective_id = safety.objective_id
        controller._tactical_loop = None
        controller._tactical_loop_objective_id = safety.objective_id
        controller.interrupted_objective_id = parent.objective_id
        return controller, state, steps

    def test_active_safety_objective_cannot_be_replaced(self):
        controller, state, steps = self._safety_fixture()
        controller.step()
        self.assertEqual(controller.current_objective_id, "SAFETY")
        self.assertEqual(controller.interrupted_objective_id, "complete_intro_rival")
        self.assertEqual(steps, ["safety"])

    def test_completed_safety_objective_releases_parent(self):
        controller, state, steps = self._safety_fixture(restored=True)
        controller.step()
        self.assertEqual(controller.current_objective_id, "complete_intro_rival")
        self.assertIsNone(controller.interrupted_objective_id)
        self.assertEqual(steps, ["parent"])

    def test_recovery_suspends_and_resumes_same_objective_once(self):
        objective = CampaignObjective("reach_generic", "generic", (), SimpleNamespace(evaluate=lambda _: None))
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        goal = Goal()
        execution = CampaignExecutionResult(objective, CampaignExecutionStatus.READY, "ready", tactical_goal=goal)
        recovery_starts = []
        tactical_starts = []

        def recovery(_):
            recovery_starts.append(1)
            yield "recovery"

        def tactical(_):
            tactical_starts.append(1)
            yield "campaign"

        controller = CampaignController(
            lambda: object(),
            selector=lambda _: selection,
            adapter=lambda _: execution,
            tactical_loop_factory=tactical,
            readiness_provider=lambda *_: readiness(),
            recovery_factory=recovery,
        )
        self.assertEqual(controller.step().execution_phase, "RECOVERY")
        self.assertEqual(len(recovery_starts), 1)
        self.assertEqual(controller.current_objective_id, "reach_generic")
        controller._readiness_provider = lambda *_: readiness(ReadinessDecision.CONTINUE)
        controller.step()  # recovery completes
        self.assertEqual(len(recovery_starts), 1)
        self.assertEqual(controller.state.recovery_status, "COMPLETED")
        controller.step()  # remounts the original campaign objective
        self.assertEqual(len(tactical_starts), 1)
        self.assertEqual(controller.current_objective_id, "reach_generic")

    def test_low_health_wild_boundary_stops_encounter_route_until_recovery_is_ready(self):
        objective = CampaignObjective(
            "reach_generic", "generic", (), SimpleNamespace(evaluate=lambda _: Fact.known(False))
        )
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        execution = CampaignExecutionResult(
            objective,
            CampaignExecutionStatus.READY,
            "encounter capability",
            tactical_goal=Goal(),
            capability=lambda: iter(()),
        )
        pending = replace(
            readiness(ReadinessDecision.CONTINUE),
            party=(SimpleNamespace(usable=True, hp_ratio=0.3, fainted=False),),
            recovery=SimpleNamespace(calculation_pending=True),
            recovery_availability=Availability.UNKNOWN,
            readiness_reason=ReadinessReason.PARTY_HEALTHY,
            route_analysis=None,
        )
        recovery_ready = readiness(ReadinessDecision.RECOVER)
        recovery_starts = []
        readiness_observations = iter((pending, recovery_ready))

        controller = CampaignController(
            lambda: object(),
            selector=lambda _: selection,
            adapter=lambda _: execution,
            readiness_provider=lambda *_: next(readiness_observations),
            recovery_factory=lambda _: iter((recovery_starts.append("recovery"),)),
        )
        controller.last_selection = selection
        controller.last_execution = execution
        controller.current_objective_id = objective.objective_id
        controller.current_tactical_goal = execution.tactical_goal
        controller._execution_phase = "PREPARATION"
        controller._tactical_loop = iter((None,))
        controller._tactical_loop_objective_id = objective.objective_id

        controller.request_recovery_after_wild_battle()
        first = controller.step()
        self.assertEqual(first.execution_phase, "RECOVERY_WAIT")
        self.assertEqual(recovery_starts, [])
        self.assertIsNone(controller._tactical_loop)

        second = controller.step()
        self.assertEqual(second.execution_phase, "RECOVERY")
        self.assertEqual(recovery_starts, ["recovery"])

    def test_recovery_completion_replaces_stale_healing_status(self):
        objective = CampaignObjective(
            "reach_generic",
            "Reach the next campaign destination",
            (),
            SimpleNamespace(evaluate=lambda _: None),
            destination=(9, 8),
        )
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        execution = CampaignExecutionResult(objective, CampaignExecutionStatus.READY, "ready", tactical_goal=Goal())

        def recovery(_):
            yield "recovery"

        previous_status = context.campaign_status
        try:
            context.campaign_status = recovery_status(SemanticTarget.map((1, 2)), "Healing confirmed")
            controller = CampaignController(
                lambda: object(),
                selector=lambda _: selection,
                adapter=lambda _: execution,
                tactical_loop_factory=lambda _: iter(()),
                readiness_provider=lambda *_: readiness(),
                recovery_factory=recovery,
            )

            mounted = controller.step()
            self.assertEqual(mounted.execution_phase, "RECOVERY")
            self.assertEqual(context.campaign_status.objective, "Recover Party")

            controller._readiness_provider = lambda *_: readiness(ReadinessDecision.CONTINUE)
            resumed = controller.step()

            self.assertEqual(resumed.execution_phase, "CAMPAIGN")
            self.assertEqual(context.campaign_status.objective, objective.description)
            self.assertEqual(context.campaign_status.target, SemanticTarget.map((9, 8)))
            self.assertEqual(context.campaign_status.intent, "Recovery complete; resuming campaign")
            self.assertNotEqual(context.campaign_status.intent, "Healing confirmed")
        finally:
            context.campaign_status = previous_status

    def test_recovery_keyerror_retry_escalates_after_bounded_retries(self):
        objective = CampaignObjective("reach_generic", "generic", (), SimpleNamespace(evaluate=lambda _: None))
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        execution = CampaignExecutionResult(objective, CampaignExecutionStatus.READY, "ready", tactical_goal=Goal())
        attempts = []

        def recovery(_stop):
            attempts.append(1)

            def failed_recovery():
                raise KeyError("persistent map table")
                yield

            return failed_recovery()

        controller = CampaignController(
            lambda: object(),
            selector=lambda _: selection,
            adapter=lambda _: execution,
            readiness_provider=lambda *_: readiness(),
            recovery_factory=recovery,
        )

        states = [controller.step() for _ in range(5)]

        self.assertEqual(states[-1].status, CampaignControllerStatus.BLOCKED)
        self.assertEqual(states[-1].execution_phase, "BLOCKED")
        self.assertEqual(len(attempts), 3)
        self.assertEqual(controller.step().status, CampaignControllerStatus.BLOCKED)

    def test_recovery_that_finishes_on_its_first_advance_completes_instead_of_being_discarded(self):
        """Ruby run 61: refresh mounted recovery and the capability handler advanced it in the same call. A recovery that ended at once was read
        as a capability boundary and discarded, the next step failed with no loop mounted, and refresh remounted it every two frames.
        """

        objective = CampaignObjective("reach_generic", "generic", (), SimpleNamespace(evaluate=lambda _: None))
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        execution = CampaignExecutionResult(
            objective, CampaignExecutionStatus.READY, "ready", tactical_goal=Goal(), capability=lambda *_, **__: None
        )

        def recovery(_stop):
            def finished():
                return
                yield

            return finished()

        controller = CampaignController(
            lambda: object(),
            selector=lambda _: selection,
            adapter=lambda _: execution,
            tactical_loop_factory=lambda _: iter(()),
            readiness_provider=lambda *_: readiness(),
            recovery_factory=recovery,
        )

        for _ in range(3):
            state = controller.step()
            self.assertEqual(state.recovery_status, "COMPLETED")
            self.assertEqual(state.execution_phase, "CAMPAIGN")
            self.assertNotIn("no executable capability", controller.transition_reason)

    def test_run_lost_recovery_is_terminal_and_keeps_control_in_campaign_mode(self):
        objective = CampaignObjective("reach_generic", "generic", (), SimpleNamespace(evaluate=lambda _: None))
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        execution = CampaignExecutionResult(objective, CampaignExecutionStatus.READY, "ready", tactical_goal=Goal())

        def recovery(_stop):
            def failed_recovery():
                raise RunLostError("poisoned party cannot reach a legal cure")
                yield

            return failed_recovery()

        controller = CampaignController(
            lambda: object(),
            selector=lambda _: selection,
            adapter=lambda _: execution,
            readiness_provider=lambda *_: readiness(),
            recovery_factory=recovery,
        )

        controller.step()
        result = controller.step()

        self.assertEqual(result.status, CampaignControllerStatus.RUN_LOST)
        self.assertEqual(result.execution_phase, "TERMINAL")
        self.assertEqual(result.recovery_status, "RUN_LOST")
        self.assertEqual(controller.step().status, CampaignControllerStatus.RUN_LOST)

    def test_unknown_defers_without_recovery_or_losing_campaign_ownership(self):
        objective = CampaignObjective("reach_generic", "generic", (), SimpleNamespace(evaluate=lambda _: None))
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        execution = CampaignExecutionResult(objective, CampaignExecutionStatus.READY, "ready", tactical_goal=Goal())
        starts = []
        controller = CampaignController(
            lambda: object(),
            selector=lambda _: selection,
            adapter=lambda _: execution,
            tactical_loop_factory=lambda _: iter((starts.append("campaign"),)),
            readiness_provider=lambda *_: readiness(ReadinessDecision.UNKNOWN),
            recovery_factory=lambda _: iter((starts.append("recovery"),)),
        )
        result = controller.step()
        self.assertEqual(result.status, CampaignControllerStatus.READY)
        self.assertEqual(result.execution_phase, "CAMPAIGN")
        self.assertIn("OVERWORLD_UNAVAILABLE", result.reason)
        self.assertEqual(starts, [])
        controller._readiness_provider = lambda *_: readiness(ReadinessDecision.CONTINUE)
        controller.step()
        self.assertEqual(starts, ["campaign"])

    def test_unknown_readiness_preserves_active_campaign_lead_rotation(self):
        """The party menu owns the loop while a trainer lead is rotating."""

        objective = CampaignObjective("reach_generic", "generic", (), SimpleNamespace(evaluate=lambda _: None))
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        execution = CampaignExecutionResult(objective, CampaignExecutionStatus.READY, "ready", tactical_goal=Goal())
        advanced = []

        def tactical_loop():
            advanced.append("campaign")
            yield

        controller = CampaignController(
            lambda: SimpleNamespace(
                raw_map=SimpleNamespace(is_known=False),
                coordinates=SimpleNamespace(is_known=False),
            ),
            selector=lambda _: selection,
            adapter=lambda _: execution,
            tactical_loop_factory=lambda _: tactical_loop(),
            readiness_provider=lambda *_: readiness(ReadinessDecision.UNKNOWN),
        )
        controller.current_objective_id = objective.objective_id
        controller.current_tactical_goal = execution.tactical_goal
        controller.last_selection = selection
        controller.last_execution = execution
        controller._tactical_loop = tactical_loop()
        controller._tactical_loop_objective_id = objective.objective_id
        controller.status = CampaignControllerStatus.READY

        with patch.object(context, "campaign_trainer_lead_rotation", {"trainer_id": "calvin"}):
            result = controller.step()

        self.assertEqual(result.status, CampaignControllerStatus.READY, repr(result))
        self.assertEqual(result.reason, "trainer lead rotation owns party menu")
        self.assertEqual(advanced, ["campaign"])
        self.assertIsNotNone(controller._tactical_loop)

    def test_stable_recovery_unavailable_does_not_force_recheck_loop(self):
        objective = CampaignObjective("reach_generic", "generic", (), SimpleNamespace(evaluate=lambda _: None))
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        execution = CampaignExecutionResult(objective, CampaignExecutionStatus.READY, "ready", tactical_goal=Goal())
        observed = replace(
            readiness(ReadinessDecision.UNKNOWN),
            overworld_availability=Availability.KNOWN,
            recovery_availability=Availability.UNAVAILABLE,
            readiness_reason=ReadinessReason.RECOVERY_UNAVAILABLE,
        )

        class Provider:
            def __init__(self):
                self.calls = 0
                self.invalidations = []

            def observe(self, *_):
                self.calls += 1
                return observed

            def invalidate(self, reason):
                self.invalidations.append(reason)

        provider = Provider()
        controller = CampaignController(
            lambda: object(),
            selector=lambda _: selection,
            adapter=lambda _: execution,
            readiness_provider=provider.observe,
        )

        first = controller.step()
        second = controller.step()

        self.assertEqual(first.status, CampaignControllerStatus.READY)
        self.assertEqual(second.status, CampaignControllerStatus.READY)
        self.assertFalse(controller._readiness_recheck_pending)
        self.assertEqual(provider.calls, 1)
        self.assertEqual(provider.invalidations, [])

    def test_deferred_readiness_is_forced_again_before_tactical_resume(self):
        objective = CampaignObjective("reach_generic", "generic", (), SimpleNamespace(evaluate=lambda _: None))
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        execution = CampaignExecutionResult(objective, CampaignExecutionStatus.READY, "ready", tactical_goal=Goal())
        starts = []

        class Provider:
            def __init__(self):
                self.calls = 0
                self.invalidations = []

            def observe(self, *_):
                self.calls += 1
                return readiness(ReadinessDecision.UNKNOWN if self.calls == 1 else ReadinessDecision.RECOVER)

            def invalidate(self, reason):
                self.invalidations.append(reason)

        provider = Provider()
        controller = CampaignController(
            lambda: object(),
            selector=lambda _: selection,
            adapter=lambda _: execution,
            tactical_loop_factory=lambda _: iter((starts.append("campaign"),)),
            readiness_provider=provider.observe,
            recovery_factory=lambda _: iter((starts.append("recovery"),)),
        )
        controller.step()
        self.assertEqual(starts, [])
        controller.step()
        self.assertEqual(starts, ["recovery"])
        self.assertIn("deferred_readiness_recheck", provider.invalidations)

    def test_transient_unknown_does_not_force_recheck_every_frame(self):
        objective = CampaignObjective("reach_generic", "generic", (), SimpleNamespace(evaluate=lambda _: None))
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        execution = CampaignExecutionResult(objective, CampaignExecutionStatus.READY, "ready", tactical_goal=Goal())
        starts = []

        class Provider:
            def __init__(self):
                self.calls = 0
                self.invalidations = []

            def observe(self, *_):
                self.calls += 1
                return readiness(ReadinessDecision.UNKNOWN)

            def invalidate(self, reason):
                self.invalidations.append(reason)

        provider = Provider()
        controller = CampaignController(
            lambda: object(),
            selector=lambda _: selection,
            adapter=lambda _: execution,
            tactical_loop_factory=lambda _: iter((starts.append("campaign"),)),
            readiness_provider=provider.observe,
            recovery_factory=lambda _: iter((starts.append("recovery"),)),
        )

        controller.step()
        controller.step()
        controller.step()

        # The controller gets the compatibility retry once, but must not
        # invalidate a stable transient result on every subsequent frame.
        self.assertEqual(provider.calls, 2)
        self.assertEqual(provider.invalidations, ["deferred_readiness_recheck"])
        self.assertEqual(starts, [])

    def test_critical_unknown_game_state_does_not_mount_recovery(self):
        objective = CampaignObjective("reach_generic", "generic", (), SimpleNamespace(evaluate=lambda _: None))
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        execution = CampaignExecutionResult(objective, CampaignExecutionStatus.READY, "ready", tactical_goal=Goal())
        starts = []
        controller = CampaignController(
            lambda: object(),
            selector=lambda _: selection,
            adapter=lambda _: execution,
            tactical_loop_factory=lambda _: iter((starts.append("campaign"),)),
            readiness_provider=lambda *_: readiness(ReadinessDecision.RECOVER, game_state="UNKNOWN"),
            recovery_factory=lambda _: iter((starts.append("recovery"),)),
        )
        result = controller.step()
        self.assertEqual(result.execution_phase, "CAMPAIGN")
        self.assertIn("OVERWORLD_UNAVAILABLE", result.reason)
        self.assertEqual(starts, [])

    def test_controller_lets_campaign_plan_evaluate_raw_readiness(self):
        objective = CampaignObjective("reach_generic", "generic", (), SimpleNamespace(evaluate=lambda _: None))
        selection = ObjectiveSelection(objective, ObjectiveStatus.READY, "ready")
        execution = CampaignExecutionResult(objective, CampaignExecutionStatus.READY, "ready", tactical_goal=Goal())
        recovery_starts = []
        observed = replace(readiness(), readiness_decision=None, readiness_reason=None)

        controller = CampaignController(
            lambda: object(),
            selector=lambda _: selection,
            adapter=lambda _: execution,
            readiness_provider=lambda *_: observed,
            recovery_factory=lambda _: iter((recovery_starts.append("planned"),)),
        )

        result = controller.step()

        self.assertEqual(result.execution_phase, "RECOVERY")
        self.assertEqual(recovery_starts, ["planned"])
        self.assertEqual(controller.state.plan.readiness_decision, ReadinessDecision.RECOVER)


if __name__ == "__main__":
    unittest.main()
