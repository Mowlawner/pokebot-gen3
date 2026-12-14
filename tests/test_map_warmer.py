import pytest

from modules.map_warmer import MapWarmer


class Harness:
    def __init__(self, maps, *, cost=0.1, fail=(), built=()):
        self.now = 0.0
        self.cost = cost
        self.maps = list(maps)
        self.fail = set(fail)
        self.built_set = set(built)
        self.build_log = []
        self.reports = []
        self.orders = []

    def clock(self):
        return self.now

    def order(self, current):
        self.orders.append(current)
        return list(self.maps)

    def is_built(self, map_id):
        return map_id in self.built_set

    def build(self, map_id):
        self.build_log.append(map_id)
        self.now += self.cost
        if map_id in self.fail:
            raise RuntimeError("unreadable map")
        self.built_set.add(map_id)

    def warmer(self, **kwargs):
        return MapWarmer(
            order=self.order,
            is_built=self.is_built,
            build=self.build,
            clock=self.clock,
            report=self.reports.append,
            **kwargs
        )


def test_it_builds_one_map_per_step_in_the_order_given():
    h = Harness(["a", "b", "c"])
    w = h.warmer(duty=1.0)
    assert [w.step("a") for _ in range(3)] == [True, True, True]
    assert h.build_log == ["a", "b", "c"]
    assert w.done


def test_it_rests_for_a_multiple_of_what_a_build_cost_so_the_game_keeps_its_time():
    h = Harness(["a", "b"], cost=0.2)
    w = h.warmer(duty=0.25)  # 25% duty: rest three times as long as it worked
    assert w.step("a") is True
    h.now += 0.5  # less than the 0.6 s rest
    assert w.step("a") is False
    h.now += 0.2
    assert w.step("a") is True
    assert h.build_log == ["a", "b"]


def test_maps_already_built_by_the_planner_are_skipped():
    h = Harness(["a", "b", "c"], built={"a", "c"})
    w = h.warmer(duty=1.0)
    assert w.step("a") is True
    assert h.build_log == ["b"]
    assert w.step("a") is False and w.done


def test_a_map_that_fails_is_never_retried_and_does_not_stop_the_rest():
    h = Harness(["a", "b", "c"], fail={"b"})
    w = h.warmer(duty=1.0)
    results = [w.step("a") for _ in range(4)]
    assert results == [True, False, True, False]
    assert h.build_log == ["a", "b", "c"]
    assert w.failed == {"b"}
    assert w.step("a") is False  # nothing is retried


def test_it_reorders_when_the_player_changes_map():
    h = Harness(["a", "b"])
    w = h.warmer(duty=1.0)
    w.step("start")
    w.step("start")
    w.step("elsewhere")
    assert h.orders == ["start", "elsewhere"]


def test_it_does_nothing_without_a_known_map():
    h = Harness(["a"])
    w = h.warmer(duty=1.0)
    assert w.step(None) is False
    assert h.build_log == []


def test_a_graph_that_cannot_be_read_is_tried_again_later():
    h = Harness(["a"])
    calls = []

    def flaky(current):
        calls.append(current)
        if len(calls) == 1:
            raise KeyError("unknown map")
        return ["a"]

    w = MapWarmer(duty=1.0, order=flaky, is_built=h.is_built, build=h.build, clock=h.clock)
    assert w.step("x") is False
    h.now += 1.1  # an unreadable graph is retried after a short pause
    assert w.step("y") is True  # the first failure did not poison it


def test_an_empty_order_is_not_done_and_is_asked_again_after_a_pause():
    """Supervised run 6: the player's map gave no order at frame 1, and the warmer declared itself done with nothing built."""

    h = Harness(["a", "b"])
    answers = iter([[], [], ["a", "b"]])
    w = MapWarmer(
        duty=1.0,
        order=lambda current: next(answers),
        is_built=h.is_built,
        build=h.build,
        clock=h.clock,
        report=h.reports.append,
    )
    assert w.step("opening") is False
    assert not w.done and h.reports == []  # not finished, not announced
    assert not w.ready()  # throttled: it does not ask again on the very next frame
    h.now += 1.1
    assert w.step("opening") is False and not w.done  # the second empty answer
    h.now += 1.1
    assert w.step("opening") is True  # the real order arrives; building starts on the same map
    assert h.build_log == ["a"]


def test_it_reports_once_when_the_work_is_done():
    h = Harness(["a", "b"])
    w = h.warmer(duty=1.0)
    for _ in range(5):
        w.step("a")
    assert len(h.reports) == 1 and "built=2" in h.reports[0]


def test_duty_must_be_a_share():
    for bad in (0.0, -1.0, 1.5):
        with pytest.raises(ValueError):
            MapWarmer(duty=bad)
