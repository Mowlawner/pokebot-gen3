import threading
import time

from modules import stall_sampler
from modules.stall_sampler import StallSampler, capture_stack


def blocked_for(seconds):
    time.sleep(seconds)


def test_capture_stack_names_the_calling_function_innermost_first():
    stack = capture_stack(threading.get_ident())
    # The innermost frame is capture_stack itself; its caller comes next.
    assert "capture_stack" in stack[0] and "test_capture_stack" in stack[1]


def test_a_blocked_main_thread_is_reported_with_the_function_that_held_it():
    reports = []
    sampler = StallSampler(0.05, reports.append, interval_seconds=0.01, context_fn=lambda: "frame=7")
    sampler.start()
    sampler.beat()
    blocked_for(0.3)  # the "frame" does not complete for 300 ms
    sampler.beat()
    time.sleep(0.1)  # let the watcher see the heartbeat resume
    sampler.stop()
    assert len(reports) == 1
    assert "FRAME_STALL" in reports[0] and "frame=7" in reports[0]
    assert "blocked_for" in reports[0]
    assert "duration_s=0." in reports[0] or "duration_s=1." in reports[0]


def test_a_healthy_heartbeat_reports_nothing():
    reports = []
    sampler = StallSampler(0.2, reports.append, interval_seconds=0.01)
    sampler.start()
    end = time.monotonic() + 0.3
    while time.monotonic() < end:
        sampler.beat()
        time.sleep(0.01)
    sampler.stop()
    assert reports == []


def test_it_stays_off_unless_the_environment_asks(monkeypatch):
    monkeypatch.delenv("POKEBOT_STALL_SAMPLER_MS", raising=False)
    assert stall_sampler.configured_threshold_seconds() is None
    monkeypatch.setenv("POKEBOT_STALL_SAMPLER_MS", "500")
    assert stall_sampler.configured_threshold_seconds() == 0.5
    monkeypatch.setenv("POKEBOT_STALL_SAMPLER_MS", "nonsense")
    assert stall_sampler.configured_threshold_seconds() is None
