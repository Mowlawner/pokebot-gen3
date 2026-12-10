"""A preparation trainer goal that is mounted but not moving is abandoned and its trainer excluded (live run 26 sat 180 s on one)."""

import pytest

from modules.goals import EncounterMode, EngageTrainer, GoalConstraints, NavigationGoal, TrainerMode
from modules.memory import GameState
from modules.nuzlocke import resource_runtime as rr

TRAINER = "trainer:(0, 19):25"
GOAL = NavigationGoal(
    EngageTrainer(TRAINER),
    constraints=GoalConstraints(trainer_mode=TrainerMode.ENGAGE),
    encounter_mode=EncounterMode.IGNORE,
)


class Script:
    """Stands in for the control loop and the game: ``positions`` is read once per sampled frame."""

    def __init__(self, monkeypatch, positions, states=None, frames=None):
        self.positions = iter(positions)
        self.states = iter(states) if states is not None else None
        self.current = None
        self.closed = False
        self.frames = frames
        script = self

        class Loop:
            def __init__(self, *_args, **_kwargs):
                pass

            def run(self):
                try:
                    count = 0
                    while script.frames is None or count < script.frames:
                        count += 1
                        yield None
                finally:
                    script.closed = True

        monkeypatch.setattr(rr, "AgentControlLoop", Loop)
        monkeypatch.setattr(rr, "get_player_location", self._location)
        monkeypatch.setattr(rr, "get_game_state", self._state)
        monkeypatch.setattr(rr, "print_always", lambda message: None)

    def _location(self):
        self.current = next(self.positions, self.current)
        return self.current

    def _state(self):
        return next(self.states) if self.states is not None else GameState.OVERWORLD


def drive(generator):
    steps = 0
    try:
        while True:
            next(generator)
            steps += 1
    except StopIteration as stop:
        return stop.value, steps


def test_a_goal_that_never_moves_is_abandoned_and_the_trainer_excluded(monkeypatch):
    Script(monkeypatch, [((0, 19), (11, 39))] * 10_000, frames=5000)  # bounded: a missing detector fails, not hangs
    guard = rr._TrainerProgressGuard()
    abandoned, steps = drive(rr._run_engagement_goal(GOAL, lambda **_: None, guard))
    assert abandoned is True
    assert TRAINER in guard.excluded
    assert steps <= rr._PREPARATION_STILL_FRAMES_LIMIT + 2 * rr._PREPARATION_STILL_SAMPLE_EVERY
    assert steps >= rr._PREPARATION_STILL_FRAMES_LIMIT - 2 * rr._PREPARATION_STILL_SAMPLE_EVERY  # not hasty


def test_a_goal_that_keeps_moving_is_left_alone(monkeypatch):
    script = Script(monkeypatch, [((0, 19), (x, 39)) for x in range(10_000)], frames=3000)
    guard = rr._TrainerProgressGuard()
    abandoned, steps = drive(rr._run_engagement_goal(GOAL, lambda **_: None, guard))
    assert abandoned is False and not guard.excluded
    assert steps == 3000 and script.closed


def test_standing_through_a_battle_is_not_stillness(monkeypatch):
    """Frames in a battle or script are not the controllable overworld: the position does not move there, and that is fine."""

    Script(monkeypatch, [((0, 19), (11, 39))] * 10_000, states=[GameState.BATTLE] * 10_000, frames=3000)
    guard = rr._TrainerProgressGuard()
    abandoned, _ = drive(rr._run_engagement_goal(GOAL, lambda **_: None, guard))
    assert abandoned is False and not guard.excluded


def test_an_abandoned_goal_closes_its_control_loop(monkeypatch):
    script = Script(monkeypatch, [((0, 19), (11, 39))] * 10_000, frames=5000)
    drive(rr._run_engagement_goal(GOAL, lambda **_: None, rr._TrainerProgressGuard()))
    assert script.closed


@pytest.fixture(autouse=True)
def _forget_route_failures():
    rr._engagement_route_failures.clear()
    yield
    rr._engagement_route_failures.clear()


def test_a_navigation_error_still_propagates(monkeypatch):
    from modules.navigation import NavigationError

    Script(monkeypatch, [((0, 19), (11, 39))] * 10)

    class Failing:
        def __init__(self, *_a, **_k):
            pass

        def run(self):
            yield None
            raise NavigationError("No legal route")

    monkeypatch.setattr(rr, "AgentControlLoop", Failing)
    with pytest.raises(NavigationError):
        drive(rr._run_engagement_goal(GOAL, lambda **_: None, rr._TrainerProgressGuard()))


def test_both_preparation_loops_use_the_watched_driver():
    """Source wiring: an engagement goal must not be mounted by a bare AgentControlLoop in either preparation loop."""

    import inspect

    source = inspect.getsource(rr)
    assert source.count("_run_engagement_goal(") == 3  # the definition and two call sites


def test_poison_during_the_walk_to_a_trainer_stops_it_and_runs_the_response_once(monkeypatch):
    """Live run 68: poisoned by a wild Wurmple on the way to a trainer, the walker kept going from 10 to 2 HP with Antidotes in the bag."""

    script = Script(monkeypatch, [((0, 19), (x, 39)) for x in range(10_000)], frames=3000)
    polled = []
    monkeypatch.setattr(rr, "_party_has_poison", lambda: polled.append(1) or len(polled) >= 2)
    responses = []

    def response():
        responses.append(1)
        yield None

    abandoned, steps = drive(
        rr._run_engagement_goal(GOAL, lambda **_: None, rr._TrainerProgressGuard(), poison_response=response)
    )
    assert abandoned is True and responses == [1] and script.closed
    assert (
        steps == 2 * rr._POISON_WATCH_EVERY_FRAMES
    )  # 59 frames walked, stopped at the second poll (frame 60), plus the response's one step


def test_a_healthy_party_is_never_interrupted_and_no_response_is_needed(monkeypatch):
    script = Script(monkeypatch, [((0, 19), (x, 39)) for x in range(10_000)], frames=300)
    monkeypatch.setattr(rr, "_party_has_poison", lambda: False)

    def response():
        raise AssertionError("no poison, no response")
        yield

    abandoned, steps = drive(
        rr._run_engagement_goal(GOAL, lambda **_: None, rr._TrainerProgressGuard(), poison_response=response)
    )
    assert abandoned is False and steps == 300 and script.closed


def test_without_a_response_the_walk_does_not_look_at_poison(monkeypatch):
    Script(monkeypatch, [((0, 19), (x, 39)) for x in range(10_000)], frames=100)
    monkeypatch.setattr(rr, "_party_has_poison", lambda: (_ for _ in ()).throw(AssertionError("must not poll")))
    abandoned, steps = drive(rr._run_engagement_goal(GOAL, lambda **_: None, rr._TrainerProgressGuard()))
    assert abandoned is False and steps == 100


def _failing_loop(monkeypatch):
    from modules.navigation import NavigationError

    Script(monkeypatch, [((0, 31), (24, 13))] * 10)

    class Failing:
        def __init__(self, *_a, **_k):
            pass

        def run(self):
            yield None
            raise NavigationError("No legal route")

    monkeypatch.setattr(rr, "AgentControlLoop", Failing)


def test_the_same_trainer_failing_to_route_twice_is_excluded_across_passes(monkeypatch):
    """Run 130522: every 30 s retry was a new pass with a new guard, and the same trainer failed 93 times in 77 minutes."""

    from modules.navigation import NavigationError

    _failing_loop(monkeypatch)
    monkeypatch.setattr(rr, "_engagement_progress_key", lambda: (3, 60))
    with pytest.raises(NavigationError):  # the first failure may be transient
        drive(rr._run_engagement_goal(GOAL, lambda **_: None, rr._TrainerProgressGuard()))
    assert TRAINER not in rr.persistently_unreachable_trainers()
    guard = rr._TrainerProgressGuard()  # a new pass, a new guard
    abandoned, _ = drive(rr._run_engagement_goal(GOAL, lambda **_: None, guard))
    assert abandoned is True and TRAINER in guard.excluded
    assert TRAINER in rr.persistently_unreachable_trainers()


def test_a_trainer_excluded_for_its_route_is_forgiven_once_the_campaign_has_moved_on(monkeypatch):
    _failing_loop(monkeypatch)
    key = [(3, 60)]
    monkeypatch.setattr(rr, "_engagement_progress_key", lambda: key[0])
    assert rr.note_engagement_route_failure(TRAINER) is False
    assert rr.note_engagement_route_failure(TRAINER) is True
    assert TRAINER in rr.persistently_unreachable_trainers()
    key[0] = (3, 61)  # a level gained since: the route may be open now
    assert TRAINER not in rr.persistently_unreachable_trainers()
    assert rr.note_engagement_route_failure(TRAINER) is False  # counting starts again
