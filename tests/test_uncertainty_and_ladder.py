from modules.nuzlocke.fallback_ladder import LadderFacts, Rung, next_rung
from modules.nuzlocke.uncertainty import UncertaintyTracker


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_the_same_unknown_with_the_same_inputs_expires_at_the_deadline():
    clock = Clock()
    tracker = UncertaintyTracker(clock)
    assert not tracker.observe("k", ("map", (1, 1)), deadline_seconds=30).expired
    clock.now = 29
    assert not tracker.observe("k", ("map", (1, 1)), deadline_seconds=30).expired
    clock.now = 30
    verdict = tracker.observe("k", ("map", (1, 1)), deadline_seconds=30)
    assert verdict.expired and verdict.age_seconds == 30


def test_a_changed_signature_restarts_the_clock():
    clock = Clock()
    tracker = UncertaintyTracker(clock)
    tracker.observe("k", "a", deadline_seconds=10)
    clock.now = 9
    assert not tracker.observe("k", "b", deadline_seconds=10).expired
    clock.now = 18
    assert not tracker.observe("k", "b", deadline_seconds=10).expired
    clock.now = 19
    assert tracker.observe("k", "b", deadline_seconds=10).expired


def test_restart_gives_the_next_escalation_its_own_full_deadline():
    clock = Clock()
    tracker = UncertaintyTracker(clock)
    tracker.observe("k", "a", deadline_seconds=10)
    clock.now = 10
    assert tracker.observe("k", "a", deadline_seconds=10).expired
    tracker.restart("k")
    clock.now = 15
    assert not tracker.observe("k", "a", deadline_seconds=10).expired
    clock.now = 20
    assert tracker.observe("k", "a", deadline_seconds=10).expired


def test_keys_are_independent():
    clock = Clock()
    tracker = UncertaintyTracker(clock)
    tracker.observe("a", 1, deadline_seconds=5)
    clock.now = 6
    tracker.observe("b", 1, deadline_seconds=5)
    assert tracker.observe("a", 1, deadline_seconds=5).expired
    assert not tracker.observe("b", 1, deadline_seconds=5).expired


def test_the_ladder_tries_each_rung_once_in_order_then_holds():
    facts = LadderFacts(objective_is_optional=True, assignment_active=True, area_known=True)
    assert next_rung(facts) is Rung.RELEASE_OPTIONAL_WORK
    assert next_rung(LadderFacts(True, True, True, frozenset({Rung.RELEASE_OPTIONAL_WORK}))) is Rung.REJECT_AREA
    assert (
        next_rung(LadderFacts(True, True, True, frozenset({Rung.RELEASE_OPTIONAL_WORK, Rung.REJECT_AREA})))
        is Rung.HOLD_AND_REPORT
    )


def test_the_ladder_skips_a_rung_that_does_not_apply():
    assert next_rung(LadderFacts(True, False, True)) is Rung.REJECT_AREA
    assert next_rung(LadderFacts(True, True, False, frozenset({Rung.RELEASE_OPTIONAL_WORK}))) is Rung.HOLD_AND_REPORT


def test_required_work_is_never_released_or_rejected():
    assert next_rung(LadderFacts(False, True, True)) is Rung.HOLD_AND_REPORT
