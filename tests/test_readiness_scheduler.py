import unittest
from types import SimpleNamespace

from modules.nuzlocke.readiness_diagnostics import (
    Availability,
    CampaignReadinessPolicy,
    ReadinessDecision,
    ReadinessReason,
    ReadinessObservationScheduler,
)
from modules.nuzlocke.resource_policy import RouteRecovery


class ReadinessSchedulerTests(unittest.TestCase):
    def test_initial_refresh_then_indefinite_semantic_reuse(self):
        calls = []
        scheduler = ReadinessObservationScheduler(
            lambda objective, goal: calls.append((objective, goal)) or "observation",
            lambda: ("OVERWORLD", (1, 2), (3, 4)),
            max_age_ticks=2,
        )
        self.assertEqual(scheduler.observe("objective", "goal"), "observation")
        self.assertFalse(scheduler.last_observation_was_cache_hit)
        self.assertEqual(scheduler.observe("objective", "goal"), "observation")
        self.assertTrue(scheduler.last_observation_was_cache_hit)
        for _ in range(10):
            self.assertEqual(scheduler.observe("objective", "goal"), "observation")
        self.assertEqual(len(calls), 1)
        self.assertEqual(scheduler.state.refresh_count, 1)
        self.assertEqual(scheduler.state.tick_count, 12)
        self.assertEqual(scheduler.state.status, "fresh")

    def test_coordinate_only_change_does_not_refresh(self):
        context = [("OVERWORLD", (1, 2), (3, 4))]
        calls = []
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(1) or "observation", lambda: context[0][:2], max_age_ticks=30
        )
        scheduler.observe("objective", "goal")
        context[0] = ("OVERWORLD", (1, 2), (0, 1))
        scheduler.observe("objective", "goal")
        self.assertEqual(len(calls), 1)

    def test_semantic_encounter_stage_change_refreshes(self):
        context = [("OVERWORLD", (1, 2), None)]
        calls = []
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(len(calls)) or calls[-1],
            lambda: context[0],
            max_age_ticks=30,
        )

        self.assertEqual(scheduler.observe("objective", "goal"), 0)
        context[0] = ("OVERWORLD", (1, 2), ("blocked-stage", "trainer:one"))
        self.assertEqual(scheduler.observe("objective", "goal"), 1)
        self.assertEqual(len(calls), 2)
        self.assertFalse(scheduler.last_observation_was_cache_hit)

    def test_map_or_game_state_change_refreshes_immediately(self):
        context = [("OVERWORLD", (1, 2))]
        calls = []
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(1) or "observation", lambda: context[0], max_age_ticks=30
        )
        scheduler.observe("objective", "goal")
        context[0] = ("OVERWORLD", (1, 3))
        scheduler.observe("objective", "goal")
        context[0] = ("CHANGE_MAP", (1, 3))
        scheduler.observe("objective", "goal")
        self.assertEqual(len(calls), 3)

    def test_battle_end_invalidation_refreshes_even_when_boundary_context_is_unchanged(self):
        calls = []
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(len(calls)) or calls[-1],
            lambda: ("OVERWORLD", (1, 2)),
            max_age_ticks=30,
        )
        self.assertEqual(scheduler.observe("objective", "goal"), 0)
        scheduler.invalidate("battle_ended")
        self.assertEqual(scheduler.observe("objective", "goal"), 1)
        self.assertEqual(len(calls), 2)

    def test_invalidation_refreshes_and_does_not_reuse_stale_data(self):
        calls = []
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(len(calls)) or calls[-1], lambda: "same", max_age_ticks=30
        )
        self.assertEqual(scheduler.observe("objective", "goal"), 0)
        scheduler.invalidate("battle_end")
        self.assertEqual(scheduler.observe("objective", "goal"), 1)
        self.assertEqual(scheduler.state.invalidation_reason, None)
        self.assertEqual(scheduler.state.refresh_count, 2)

    def test_unavailable_observation_is_cached_until_explicit_invalidation(self):
        calls = []
        unavailable = SimpleNamespace(overworld_availability=Availability.UNKNOWN)
        valid = SimpleNamespace(overworld_availability=Availability.KNOWN)
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(1) or (unavailable if len(calls) == 1 else valid),
            lambda: "same",
            max_age_ticks=2,
        )
        self.assertIs(scheduler.observe("objective", "goal"), unavailable)
        self.assertFalse(scheduler.last_observation_was_cache_hit)
        self.assertIs(scheduler.observe("objective", "goal"), unavailable)
        self.assertTrue(scheduler.last_observation_was_cache_hit)
        for _ in range(10):
            self.assertIs(scheduler.observe("objective", "goal"), unavailable)
        scheduler.invalidate("observation_boundary")
        self.assertIs(scheduler.observe("objective", "goal"), valid)
        self.assertEqual(len(calls), 2)
        self.assertEqual(scheduler.state.status, "fresh")

    def test_transient_observation_refreshes_when_live_position_changes(self):
        calls = []
        position = [(10, -1)]
        unavailable = SimpleNamespace(overworld_availability=Availability.UNKNOWN)
        valid = SimpleNamespace(overworld_availability=Availability.KNOWN)
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(1) or (unavailable if len(calls) == 1 else valid),
            lambda: "same",
            transient_context=lambda: position[0],
        )

        self.assertIs(scheduler.observe("objective", "goal"), unavailable)
        position[0] = (14, 10)
        self.assertIs(scheduler.observe("objective", "goal"), valid)
        self.assertFalse(scheduler.last_observation_was_cache_hit)
        self.assertEqual(len(calls), 2)

    def test_stable_observation_ignores_transient_position_changes(self):
        calls = []
        position = [(10, -1)]
        valid = SimpleNamespace(overworld_availability=Availability.KNOWN)
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(1) or valid,
            lambda: "same",
            transient_context=lambda: position[0],
        )

        scheduler.observe("objective", "goal")
        position[0] = (14, 10)
        self.assertIs(scheduler.observe("objective", "goal"), valid)
        self.assertTrue(scheduler.last_observation_was_cache_hit)
        self.assertEqual(len(calls), 1)

    def test_unknown_overworld_blocks_readiness(self):
        readiness = SimpleNamespace(
            overworld_availability=Availability.UNKNOWN,
            party_availability=Availability.KNOWN,
        )
        result = CampaignReadinessPolicy().evaluate(readiness)
        self.assertEqual(result.decision, ReadinessDecision.UNKNOWN)
        self.assertEqual(result.reason, ReadinessReason.OVERWORLD_UNAVAILABLE)

    def test_unknown_resources_block_readiness(self):
        readiness = SimpleNamespace(
            overworld_availability=Availability.KNOWN,
            resource_availability=Availability.UNKNOWN,
            party_availability=Availability.KNOWN,
            game_state="OVERWORLD",
        )
        result = CampaignReadinessPolicy().evaluate(readiness)
        self.assertEqual(result.decision, ReadinessDecision.UNKNOWN)
        self.assertEqual(result.reason, ReadinessReason.RESOURCE_INFORMATION_UNKNOWN)

    def test_pending_route_observation_is_polled_until_completion(self):
        calls = []
        pending = SimpleNamespace(route_analysis_pending=True)
        complete = SimpleNamespace(route_analysis_pending=False)
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(1) or (pending if len(calls) == 1 else complete),
            lambda: "same",
        )

        self.assertIs(scheduler.observe("objective", "goal"), pending)
        self.assertIs(scheduler.observe("objective", "goal"), complete)
        self.assertEqual(len(calls), 2)
        self.assertEqual(scheduler.state.status, "fresh")

    def test_timed_out_route_is_retried_after_cooldown(self):
        calls = []
        timed_out = SimpleNamespace(
            recovery=RouteRecovery(calculation_timed_out=True),
            route_analysis_pending=False,
        )
        complete = SimpleNamespace(
            recovery=RouteRecovery(),
            route_analysis_pending=False,
        )
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(1) or (timed_out if len(calls) == 1 else complete),
            lambda: "same",
        )

        self.assertIs(scheduler.observe("objective", "goal"), timed_out)
        for _ in range(59):
            self.assertIs(scheduler.observe("objective", "goal"), timed_out)
        self.assertIs(scheduler.observe("objective", "goal"), complete)
        self.assertEqual(len(calls), 2)

    def test_timed_out_route_analysis_is_retried_after_cooldown(self):
        calls = []
        timed_out = SimpleNamespace(
            recovery=RouteRecovery(),
            route_analysis_timed_out=True,
            route_analysis_pending=False,
        )
        complete = SimpleNamespace(
            recovery=RouteRecovery(),
            route_analysis_timed_out=False,
            route_analysis_pending=False,
        )
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(1) or (timed_out if len(calls) == 1 else complete),
            lambda: "same",
        )

        self.assertIs(scheduler.observe("objective", "goal"), timed_out)
        for _ in range(59):
            self.assertIs(scheduler.observe("objective", "goal"), timed_out)
        self.assertIs(scheduler.observe("objective", "goal"), complete)
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()


class PendingAssessmentTests(unittest.TestCase):
    def test_a_pending_trainer_assessment_is_polled_again_not_cached(self):
        # Run 35: the scheduler cached the pending UNKNOWN, nothing asked the assessment again, and the bot idled.
        from modules.trainer_readiness import PENDING_REASON

        pending = SimpleNamespace(trainer_readiness=SimpleNamespace(reason=PENDING_REASON), recovery=None)
        settled = SimpleNamespace(trainer_readiness=SimpleNamespace(reason="done"), recovery=None)
        answers = [pending, pending, settled]
        calls = []

        def provider(objective, goal):
            calls.append(1)
            return answers[len(calls) - 1]

        scheduler = ReadinessObservationScheduler(provider, lambda: ("OVERWORLD",), max_age_ticks=30)
        self.assertIs(scheduler.observe("objective", "goal"), pending)
        self.assertIs(scheduler.observe("objective", "goal"), pending)
        self.assertIs(scheduler.observe("objective", "goal"), settled)
        self.assertEqual(len(calls), 3)
        # The settled answer is then reused as usual.
        self.assertIs(scheduler.observe("objective", "goal"), settled)
        self.assertEqual(len(calls), 3)


class TransientReadinessDeadlockTests(unittest.TestCase):
    """An "overworld unavailable" reading taken while the avatar already stands on its arrival tile must not be reused forever.

    The scheduler refreshed a transient reading only when the avatar's tile changed. The controller was idle waiting for that reading, so the avatar never
    moved and the reading never expired: three live runs sat on the Petalburg Center's door mat for the rest of the run.
    """

    def observation(self, available):
        flag = Availability.KNOWN if available else Availability.UNKNOWN
        return SimpleNamespace(
            overworld_availability=flag, resource_availability=Availability.KNOWN, party_availability=Availability.KNOWN
        )

    def test_a_transient_reading_is_retaken_after_a_bounded_time_even_though_the_avatar_never_moves(self):
        results = [self.observation(False), self.observation(True)]
        calls = []
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(1) or results[min(len(calls) - 1, 1)],
            lambda: ("OVERWORLD", (8, 4)),
            max_age_ticks=15,
            unknown_max_age_ticks=90,
            transient_context=lambda: ((8, 4), (7, 8)),  # the avatar stays on the door mat
        )
        first = scheduler.observe("objective", "goal")
        self.assertIs(first.overworld_availability, Availability.UNKNOWN)
        for _ in range(60):  # still within the bound: reused, no expensive refresh
            scheduler.observe("objective", "goal")
        self.assertEqual(len(calls), 1)
        latest = first
        for _ in range(60):  # past the bound the reading is retaken and the stall clears
            latest = scheduler.observe("objective", "goal")
        self.assertEqual(len(calls), 2)
        self.assertIs(latest.overworld_availability, Availability.KNOWN)

    def test_a_stable_reading_is_still_reused_indefinitely(self):
        calls = []
        scheduler = ReadinessObservationScheduler(
            lambda *_: calls.append(1) or self.observation(True),
            lambda: ("OVERWORLD", (8, 4)),
            unknown_max_age_ticks=90,
            transient_context=lambda: ((8, 4), (7, 8)),
        )
        for _ in range(300):
            scheduler.observe("objective", "goal")
        self.assertEqual(len(calls), 1)
