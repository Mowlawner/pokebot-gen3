"""The opt-in frame-time log: what counts as a slow frame, what it records, and the budget check built on it."""

import json
import threading
from pathlib import Path

import pytest

from modules.frame_time_log import FrameTimeLog, percentile
from tools.check_frame_log import judge, load


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def make(tmp_path, clock, **kw):
    return FrameTimeLog(
        tmp_path / "frames.jsonl",
        16.7,
        describe=lambda: {"bot_mode": "Test", "map": "M"},
        clock=clock,
        sample=False,
        **kw
    )


def rows(tmp_path):
    return [json.loads(line) for line in (tmp_path / "frames.jsonl").read_text().splitlines() if line]


def test_only_frames_over_the_threshold_are_logged_with_their_context(tmp_path):
    clock = FakeClock()
    log = make(tmp_path, clock)
    for number, duration in ((1, 0.002), (2, 0.050), (3, 0.010)):
        log.start_frame(number)
        log.before_emulator()
        clock.now += 0.001
        log.after_emulator()
        clock.now += duration
    log.start_frame(4)
    log.close()
    slow = [r for r in rows(tmp_path) if r["kind"] == "SLOW_FRAME"]
    assert [r["app_frame"] for r in slow] == [2]
    assert slow[0]["total_ms"] == pytest.approx(51.0, abs=0.5)
    assert slow[0]["emu_ms"] == pytest.approx(1.0, abs=0.5)
    assert slow[0]["bot_mode"] == "Test"


def test_a_frame_that_only_waited_for_the_clock_is_not_slow(tmp_path):
    clock = FakeClock()
    log = make(tmp_path, clock)
    log.start_frame(1)
    log.before_emulator()
    clock.now += 0.030  # a long emulator call...
    log.after_emulator(pacing_seconds=0.029)  # ...of which 29 ms was deliberate pacing
    log.start_frame(2)
    log.close()
    assert [r for r in rows(tmp_path) if r["kind"] == "SLOW_FRAME"] == []


def test_the_logs_own_reporting_is_not_billed_to_the_next_frame(tmp_path):
    clock = FakeClock()
    log = make(tmp_path, clock)
    original = log._write

    def slow_write(row):
        clock.now += 0.200  # reporting a slow frame takes 200 ms of wall time
        original(row)

    log._write = slow_write
    log.start_frame(1)
    clock.now += 0.050
    log.start_frame(2)  # frame 1 is slow and is reported (costing 200 ms)
    clock.now += 0.005
    log.start_frame(3)  # frame 2 really took 5 ms
    log.close()
    slow = [r for r in rows(tmp_path) if r["kind"] == "SLOW_FRAME"]
    assert [r["app_frame"] for r in slow] == [1]


def test_a_summary_reports_the_distribution(tmp_path):
    clock = FakeClock()
    log = make(tmp_path, clock)
    for number in range(1, 101):
        log.start_frame(number)
        clock.now += 0.001 if number != 50 else 0.040
    log.start_frame(101)
    log.close()
    (summary,) = [r for r in rows(tmp_path) if r["kind"] == "SUMMARY"]
    assert summary["frames"] == 100
    assert summary["max_ms"] == pytest.approx(40.0, abs=0.1)
    assert summary["p50_ms"] == pytest.approx(1.0, abs=0.1)
    assert summary["over_threshold"] == 1


def test_close_restores_rich_console_print(tmp_path):
    from rich.console import Console

    before = Console.print
    log = make(tmp_path, FakeClock())
    assert Console.print is not before
    log.close()
    assert Console.print is before


def test_percentile_of_nothing_is_zero():
    assert percentile([], 0.99) == 0.0


def test_the_budget_check_names_each_limit_that_is_broken():
    slow = [{"total_ms": 2500.0, "app_frame": 5}] + [{"total_ms": 150.0, "app_frame": n} for n in range(10, 20)]
    summaries = [{"frames": 1000, "app_frame": 100}]
    assert judge(slow, summaries, max_ms=3000, max_over_100=50, max_over_budget_share=5.0) == []
    problems = judge(slow, summaries, max_ms=1500, max_over_100=5, max_over_budget_share=0.5)
    assert len(problems) == 3 and "2500" in problems[0]


def test_the_budget_check_reads_a_log_file(tmp_path):
    path = tmp_path / "log.jsonl"
    path.write_text(
        json.dumps({"kind": "SLOW_FRAME", "total_ms": 40.0, "app_frame": 1})
        + "\n"
        + json.dumps({"kind": "SUMMARY", "frames": 10, "app_frame": 9})
        + "\n"
    )
    slow, summaries = load(path)
    assert len(slow) == 1 and summaries[0]["frames"] == 10
