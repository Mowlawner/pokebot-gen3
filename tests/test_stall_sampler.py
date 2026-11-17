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


def test_a_sustained_frame_rate_drop_is_reported_with_every_thread_s_work():
    from modules.stall_sampler import RateSampler

    reports = []
    sampler = RateSampler(0.7, reports.append, window_seconds=0.3, interval_seconds=0.005, minimum_best_fps=20.0)
    background_stop = threading.Event()

    def background_search():
        while not background_stop.is_set():
            sum(range(2000))

    worker = threading.Thread(target=background_search, name="nuzbot-route", daemon=True)
    worker.start()
    sampler.start()
    # Healthy: about 200 frames per second for a while, then about 40 per second.
    end = time.monotonic() + 0.8
    while time.monotonic() < end:
        sampler.beat()
        time.sleep(0.005)
    end = time.monotonic() + 0.9
    while time.monotonic() < end:
        sampler.beat()
        blocked_for(0.025)
    sampler.stop()
    background_stop.set()
    assert reports, "the drop was not reported"
    text = reports[0]
    assert text.startswith("SLOW_RATE:") and "best_recent=" in text
    assert "[main]" in text and "blocked_for" in text
    assert "nuzbot-route" in text  # the competing background thread is named


def test_the_rate_sampler_stays_off_unless_asked(monkeypatch):
    from modules import stall_sampler

    monkeypatch.setattr(stall_sampler, "_rate_sampler", None)
    monkeypatch.delenv("POKEBOT_SLOW_RATE_RATIO", raising=False)
    assert stall_sampler.start_rate_from_environment(lambda message: None) is None
    monkeypatch.setenv("POKEBOT_SLOW_RATE_RATIO", "1.5")
    assert stall_sampler.start_rate_from_environment(lambda message: None) is None


def test_the_gil_switch_interval_is_shortened_and_configurable(monkeypatch):
    import sys

    from modules import stall_sampler

    original = sys.getswitchinterval()
    try:
        monkeypatch.delenv("POKEBOT_SWITCH_INTERVAL_MS", raising=False)
        assert abs(stall_sampler.configure_switch_interval() - 0.0002) < 1e-6
        monkeypatch.setenv("POKEBOT_SWITCH_INTERVAL_MS", "1")
        assert abs(stall_sampler.configure_switch_interval() - 0.001) < 1e-6
        monkeypatch.setenv("POKEBOT_SWITCH_INTERVAL_MS", "garbage")
        assert abs(stall_sampler.configure_switch_interval() - 0.0002) < 1e-6
        monkeypatch.setenv("POKEBOT_SWITCH_INTERVAL_MS", "-3")
        assert abs(stall_sampler.configure_switch_interval() - 0.0002) < 1e-6
    finally:
        sys.setswitchinterval(original)
