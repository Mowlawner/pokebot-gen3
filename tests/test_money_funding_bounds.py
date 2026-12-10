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
        patch.object(
            caps,
            "print_always",
            side_effect=lambda message: reports.append(message() if callable(message) else message),
        ),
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


# -- the planner's own "no route" ends an attempt at once ----------------------------------------------------------------


def test_a_planner_failure_during_the_attempt_ends_it_after_a_short_pause():
    failures = {"count": 0}

    def search_that_finds_nothing():
        failures["count"] += 1  # the planner answered "not found" as the attempt started
        yield from standing_still()

    with patch.object(caps, "_navigation_search_failure_count", side_effect=lambda: failures["count"]):
        candidates = [trainer(1)]

        def navigations():
            return search_that_finds_nothing()

        error, frames, navigate, reports, _ = run_body(candidates, [navigations()], avatar=Avatar())
    assert isinstance(error, RuntimeError)
    assert frames < 120  # not the 360-frame still limit, and nowhere near the cap
    assert any("outcome='no_route'" in r for r in reports)
    assert caps._money_unreachable_from(ORIGIN) == {((0, 25), "trainer:(0, 25):1")}


def test_without_a_planner_failure_a_short_pause_is_not_enough_to_give_up():
    def pause_then_pay():
        for _ in range(caps._MONEY_NO_ROUTE_STILL_FRAMES * 3):
            yield
        player.money = 500
        yield

    player = SimpleNamespace(money=100)
    error, _, _, reports, _ = run_body([trainer(1)], [pause_then_pay()], avatar=Avatar(), money=player)
    assert error is None and any("outcome='payout'" in r for r in reports)


# -- registered access gates ----------------------------------------------------------------------------------------------


class TestRegisteredGates:
    def gate(self, status, blockers=("needs surf_available",)):
        from modules.nuzlocke.campaign_reachability import CampaignReachability

        caps._gated_money_maps_reported.clear()
        result = CampaignReachability((0, 25), status, blockers=blockers, access_requirement_ids=("route110:surf",))
        reports = []
        with (
            patch("modules.nuzlocke.campaign_reachability.assess_campaign_reachability", return_value=result),
            patch.object(caps, "print_always", side_effect=lambda m: reports.append(m() if callable(m) else m)),
        ):
            gated = caps._money_map_is_gated(object(), (0, 25), object())
            caps._money_map_is_gated(object(), (0, 25), object())  # the same gate is reported once
        return gated, reports

    def test_closed_gates_hide_the_map_and_are_reported_once(self):
        from modules.nuzlocke.campaign_reachability import CampaignReachabilityStatus as Status

        for status in (Status.UNREACHABLE, Status.REACHABLE_AFTER_PREPARATION):
            gated, reports = self.gate(status)
            assert gated is True and len(reports) == 1 and "route110:surf" in reports[0]

    def test_open_and_unknown_maps_stay_visible_for_the_route_planner_to_judge(self):
        from modules.nuzlocke.campaign_reachability import CampaignReachabilityStatus as Status

        for status in (Status.REACHABLE_NOW, Status.UNKNOWN):
            assert self.gate(status)[0] is False

    def test_a_failing_check_gates_nothing(self):
        with patch(
            "modules.nuzlocke.campaign_reachability.assess_campaign_reachability", side_effect=RuntimeError("x")
        ):
            assert caps._money_map_is_gated(object(), (0, 25), object()) is False

    def test_the_catalog_skips_gated_maps(self):
        from unittest.mock import Mock

        current_map, target_map = (0, 99), (0, 25)
        graph = Mock()
        graph.map_costs.return_value = ((current_map, 0), (target_map, 3))
        graph.estimate_location_cost.return_value = 12
        observed = SimpleNamespace(
            trainer_id="trainer:(0, 25):7", trainer_defeated=False, location=(target_map, (8, 6)), script="x"
        )
        observation = SimpleNamespace(overworld=SimpleNamespace(map_id=current_map, player_coordinates=(3, 4)))

        def batches(gated):
            with (
                patch("modules.world_navigation.get_world_map_graph", return_value=graph),
                patch("modules.nuzlocke.campaign_controller.runtime_campaign_state", return_value=object()),
                patch.object(caps, "_money_map_is_gated", side_effect=lambda s, m, g: gated and m == target_map),
                patch.object(caps, "get_map_metadata", return_value=SimpleNamespace()),
                patch.object(
                    caps,
                    "static_trainer_observations",
                    side_effect=lambda m, _md: (observed,) if m == target_map else (),
                ),
                patch.object(caps, "_money_trainer_source_is_payout_capable", return_value=True),
            ):
                return [c for batch in caps._catalogued_money_trainer_candidate_batches(observation) for c in batch]

        assert [c.trainer_id for c in batches(False)] == ["trainer:(0, 25):7"]
        assert batches(True) == []


# -- a restock whose route to the Mart does not exist is released, not retried forever (run 23) -----------------------


class TestRestockWithoutARoute:
    def test_only_a_missing_route_releases_the_restock(self):
        with patch.object(caps, "_defer_restock_on_current_map") as defer, patch.object(caps, "print_always"):
            assert caps._release_restock_for_missing_route(
                "restock_recovery_items", RuntimeError("NavigationError: No legal route from A to B")
            )
            defer.assert_called_once()
            defer.reset_mock()
            assert not caps._release_restock_for_missing_route("restock_recovery_items", RuntimeError("something else"))
            defer.assert_not_called()

    @pytest.mark.parametrize("steps_before_failure", [0, 1])
    def test_the_mart_walk_hitting_no_route_defers_and_returns(self, steps_before_failure):
        class NavigationError(RuntimeError):
            pass

        def failing_navigation():
            for _ in range(steps_before_failure):
                yield
            raise NavigationError("No legal route from (Petalburg Woods, (15, 5)) to ReachWarp(...)")

        source = SimpleNamespace(source_id="mart")
        overworld = SimpleNamespace(map_id=(24, 11), player_coordinates=(15, 5))
        with (
            patch.object(caps, "_shop_main_menu_is_active", return_value=False),
            patch.object(caps, "_shop_task_is_active", return_value=False),
            patch.object(caps, "_scripted_interruption_is_actionable", return_value=False),
            patch.object(caps, "_rom_script_is_active", return_value=False),
            patch.object(caps, "_baseline_shopping_plan", return_value=([("Antidote", 2)], True, False)),
            patch.object(caps, "_restock_wallet", return_value=900),
            patch.object(caps, "publish_restock_request", create=True),
            patch.object(caps, "print_restock_request"),
            patch.object(caps, "_emerald_observation", return_value=SimpleNamespace(overworld=overworld)),
            patch.object(caps, "_nearest_pokeball_source", return_value=source),
            patch.object(caps, "_pokeball_source_target", return_value=SimpleNamespace()),
            patch.object(caps, "emerald_pokeball_source_entrances", return_value=()),
            patch.object(caps, "_publish_navigation_intent"),
            patch.object(caps, "_restock_location", return_value=((24, 11), (15, 5))),
            patch.object(caps, "observation_driven_overworld_progression", return_value=failing_navigation()),
            patch.object(caps, "_defer_restock_on_current_map") as defer,
            patch.object(caps, "print_always"),
        ):
            generator = caps.execute_pokeball_restock("restock_recovery_items")
            steps = 0
            try:
                while steps < 50:
                    next(generator)
                    steps += 1
            except StopIteration:
                pass
        assert steps < 50, "the generator kept retrying instead of releasing the restock"
        defer.assert_called_once()
        assert caps.context.campaign_restock_phase == "campaign_resume"


class TestRestockNavigationThatStopsMoving:
    """Live run 30: the Mart walk stood still in Petalburg Woods until the supervisor's controller stall; the restock is a preference."""

    def _run(self, navigation, positions, max_steps):
        from modules.nuzlocke import resource_runtime as rr

        source = SimpleNamespace(source_id="mart")
        overworld = SimpleNamespace(map_id=(24, 11), player_coordinates=(17, 31))
        position_iter = iter(positions)
        current = {"position": None}

        def location():
            current["position"] = next(position_iter, current["position"])
            return current["position"]

        with (
            patch.object(caps, "_shop_main_menu_is_active", return_value=False),
            patch.object(caps, "_shop_task_is_active", return_value=False),
            patch.object(caps, "_scripted_interruption_is_actionable", return_value=False),
            patch.object(caps, "_rom_script_is_active", return_value=False),
            patch.object(caps, "_baseline_shopping_plan", return_value=([("Antidote", 2)], True, False)),
            patch.object(caps, "_restock_wallet", return_value=900),
            patch.object(caps, "print_restock_request"),
            patch.object(caps, "_emerald_observation", return_value=SimpleNamespace(overworld=overworld)),
            patch.object(caps, "_nearest_pokeball_source", return_value=source),
            patch.object(caps, "_pokeball_source_target", return_value=SimpleNamespace()),
            patch.object(caps, "emerald_pokeball_source_entrances", return_value=()),
            patch.object(caps, "_publish_navigation_intent"),
            patch.object(caps, "_restock_location", return_value=((24, 11), (17, 31))),
            patch.object(caps, "observation_driven_overworld_progression", return_value=navigation),
            patch.object(caps, "_defer_restock_on_current_map") as defer,
            patch.object(caps, "print_always") as printed,
            patch.object(rr, "get_player_location", location),
            patch.object(rr, "get_game_state", return_value=GameState.OVERWORLD),
        ):
            generator = caps.execute_pokeball_restock("restock_recovery_items")
            steps = 0
            released = False
            try:
                while steps < max_steps:
                    next(generator)
                    steps += 1
            except StopIteration:
                released = True
        return released, steps, defer, printed

    def test_a_route_that_never_moves_the_player_is_given_up(self):
        def stuck():
            while True:
                yield

        released, steps, defer, printed = self._run(stuck(), [((24, 11), (17, 31))] * 100_000, 5_000)
        assert released, "the restock kept waiting on a route that does not move"
        defer.assert_called_once()
        assert "stopped moving" in defer.call_args.args[1]
        assert caps.context.campaign_restock_phase == "campaign_resume"

    def test_a_route_that_keeps_moving_is_not_given_up(self):
        def walking():
            while True:
                yield

        moving = [((24, 11), (17, 31 - index % 40)) for index in range(100_000)]
        released, steps, defer, _ = self._run(walking(), moving, 3_000)
        assert not released and steps == 3_000
        defer.assert_not_called()
