"""Funding sweeps are bounded, unreachable trainers are remembered, and readiness searches never block the emulator thread (run 22)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.memory import GameState
from modules.nuzlocke import emerald_capabilities as caps

ORIGIN = (0, 17)


@pytest.fixture(autouse=True)
def _clean():
    caps.clear_money_unreachable()
    caps.clear_money_readiness_cache()
    yield
    caps.clear_money_unreachable()
    caps.clear_money_readiness_cache()


def trainer(n, cost=10):
    return caps._MoneyTrainerTarget((0, 25), f"trainer:(0, 25):{n}", cost, "observed")


class Avatar:
    """A player avatar whose position the test controls."""

    def __init__(self):
        self.map_group_and_number = ORIGIN
        self.local_coordinates = (5, 5)


def run_body(candidates, navigations, *, avatar, state=GameState.OVERWORLD, money=None):
    """Drive the funding body to completion; returns (exception, frames, navigate mock, reports)."""

    player = money or SimpleNamespace(money=100)
    overworld = SimpleNamespace(map_id=ORIGIN, player_coordinates=(5, 5))
    reports = []
    skips = []

    def candidate_source(observation, cooperative=False, skip=frozenset()):
        skips.append(skip)
        return tuple(c for c in candidates if (c.map_id, c.trainer_id) not in skip)

    with (
        patch.object(caps, "_emerald_observation", return_value=SimpleNamespace(overworld=overworld)),
        patch("modules.player.get_player", return_value=player),
        patch("modules.player.get_player_avatar", return_value=avatar),
        patch.object(caps, "get_game_state", return_value=state),
        patch.object(caps, "_money_trainer_candidates", side_effect=candidate_source),
        patch.object(caps, "_money_trainer_is_ready", return_value=True),
        patch.object(caps, "_await_healing_before_funding", return_value=iter(())),
        patch.object(caps, "print_always", side_effect=lambda message: reports.append(message() if callable(message) else message)),
        patch.object(caps, "observation_driven_overworld_progression", side_effect=navigations) as navigate,
    ):
        frames = 0
        error = None
        generator = caps._earn_money_from_safe_trainer_body()
        try:
            while frames < 200_000:
                next(generator)
                frames += 1
        except StopIteration:
            pass
        except RuntimeError as raised:
            error = raised
    return error, frames, navigate, reports, skips


def standing_still():
    while True:
        yield


def test_an_attempt_that_stops_moving_is_abandoned_long_before_the_frame_cap():
    candidates = [trainer(1)]
    error, frames, navigate, reports, _ = run_body(candidates, [standing_still()], avatar=Avatar())
    assert isinstance(error, RuntimeError)
    assert frames < caps._MONEY_STILL_FRAMES_LIMIT + 60  # not the 1200-frame cap
    attempt = next(r for r in reports if r.startswith("CAMPAIGN_MONEY_ATTEMPT"))
    assert "outcome='no_movement'" in attempt and "trainer:(0, 25):1" in attempt


def test_a_pass_stops_after_the_attempt_bound_and_releases_the_restock():
    candidates = [trainer(n) for n in range(10)]
    error, _, navigate, reports, _ = run_body(candidates, [standing_still() for _ in range(10)], avatar=Avatar())
    assert isinstance(error, RuntimeError)
    assert navigate.call_count == caps._MONEY_MAX_ATTEMPTS_PER_PASS


def test_a_pass_stops_at_its_wall_clock_bound():
    candidates = [trainer(n) for n in range(10)]
    clock = iter(range(0, 10_000, 100))  # every read of the clock is 100 s later
    with patch.object(caps.time, "monotonic", side_effect=lambda: next(clock)):
        error, _, navigate, _, _ = run_body(candidates, [standing_still() for _ in range(10)], avatar=Avatar())
    assert isinstance(error, RuntimeError)
    assert navigate.call_count < caps._MONEY_MAX_ATTEMPTS_PER_PASS


def test_an_unreachable_trainer_is_remembered_for_that_origin_only():
    def no_route():
        raise RuntimeError("NavigationError: No legal route from X to Y")
        yield

    candidates = [trainer(1)]
    run_body(candidates, [no_route()], avatar=Avatar())
    assert caps._money_unreachable_from(ORIGIN) == {((0, 25), "trainer:(0, 25):1")}
    assert caps._money_unreachable_from((0, 18)) == frozenset()
    # The next pass from the same place is told to skip it.
    _, _, navigate, _, skips = run_body(candidates, [standing_still()], avatar=Avatar())
    assert ((0, 25), "trainer:(0, 25):1") in skips[0]
    assert navigate.call_count == 0


def test_a_route_failure_that_is_not_a_missing_route_is_not_remembered():
    def other_failure():
        raise RuntimeError("an interaction was interrupted")
        yield

    run_body([trainer(1)], [other_failure()], avatar=Avatar())
    assert caps._money_unreachable_from(ORIGIN) == frozenset()


def test_a_walking_player_is_never_stuck_and_a_payout_is_reported():
    avatar = Avatar()
    player = SimpleNamespace(money=100)

    def walking():
        for step in range(3000):  # far past the still limit, but always on a new tile
            avatar.local_coordinates = (step, 0)
            yield
        player.money = 500
        yield

    error, _, _, reports, _ = run_body([trainer(1, cost=200)], [walking()], avatar=avatar, money=player)
    assert error is None
    assert caps._money_unreachable_from(ORIGIN) == frozenset()
    assert any("outcome='payout'" in r for r in reports)


def test_standing_in_a_battle_or_script_does_not_count_as_still():
    avatar = Avatar()
    player = SimpleNamespace(money=100)

    def fight():
        for _ in range(caps._MONEY_STILL_FRAMES_LIMIT * 3):
            yield
        player.money = 500
        yield

    error, _, _, _, _ = run_body([trainer(1)], [fight()], avatar=avatar, state=GameState.BATTLE, money=player)
    assert error is None


# -- readiness searches stay off the emulator thread ---------------------------------------------------------------------


def readiness(status, reason):
    return SimpleNamespace(status=SimpleNamespace(value=status), reason=reason)


class TestBackgroundAssessment:
    def drive(self, results, *, background=True):
        from modules import trainer_readiness

        calls = []

        def assess(checkpoint, party, **kwargs):
            calls.append(kwargs)
            return results[min(len(calls) - 1, len(results) - 1)]

        generator = caps._assess_money_trainer_in_background(trainer(1))
        yields = 0
        with (
            patch.object(trainer_readiness, "BACKGROUND_ASSESSMENT", background),
            patch.object(caps, "trainer_checkpoint_for_source", return_value=SimpleNamespace(party=(1,))),
            patch.object(caps, "get_party", return_value=[]),
            patch.object(caps, "_money_party_signature", return_value=("sig",)),
            patch.object(caps, "assess_live_trainer_checkpoint", side_effect=assess),
            patch.object(caps, "print_always"),
            patch("modules.nuzlocke.trainer_preparation.projected_trainer_experience", return_value=0),
        ):
            try:
                while True:
                    next(generator)
                    yields += 1
            except StopIteration as done:
                return done.value, yields, calls

    def test_a_pending_search_yields_frames_until_it_finishes(self):
        from modules import trainer_readiness

        pending = readiness("unknown", trainer_readiness.PENDING_REASON)
        done = readiness("ready", "roster plan covers 2/2")
        (result, fresh), yields, calls = self.drive([pending, pending, done])
        assert result.readiness_status == "ready" and fresh is True
        assert yields == 2  # one frame per pending poll; the emulator keeps advancing
        assert all(call["time_budget_seconds"] is None for call in calls)  # background: no synchronous budget

    def test_without_the_background_worker_the_synchronous_budget_applies(self):
        done = readiness("ready", "ok")
        (result, _), yields, calls = self.drive([done], background=False)
        assert result.readiness_status == "ready" and yields == 0
        assert calls[0]["time_budget_seconds"] == caps._MONEY_READINESS_BUDGET_SECONDS

    def test_a_search_that_never_finishes_becomes_unknown(self):
        from modules import trainer_readiness

        pending = readiness("unknown", trainer_readiness.PENDING_REASON)
        clock = iter(range(0, 10_000, 40))
        with patch.object(caps.time, "monotonic", side_effect=lambda: next(clock)):
            (result, _), _, _ = self.drive([pending])
        assert result.readiness_status == "unknown"
        assert "did not finish" in result.readiness_reason
