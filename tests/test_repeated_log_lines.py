import pytest

from modules import console

pytestmark = pytest.mark.unit

LINE = "CAMPAIGN_MONEY_TRAINER_HEALTH: the party would benefit from a Center before a funding fight; requested recovery and waiting for it"


def test_an_identical_line_inside_the_window_is_written_once_and_counted():
    """Supervised run 190802 wrote this line 5,318 times in 12,000 frames."""

    assert console._repeat_suffix(LINE, 100.0) == ""
    assert [console._repeat_suffix(LINE, 100.0 + second) for second in (1, 2, 29)] == [None, None, None]
    suffix = console._repeat_suffix(LINE, 131.0)
    assert suffix is not None and "repeated 3 more times" in suffix
    assert console._repeat_suffix(LINE, 132.0) is None  # a new window began at the line that carried the count


def test_a_line_that_differs_is_never_dropped_and_a_quiet_line_has_no_suffix():
    assert console._repeat_suffix("CAMPAIGN_HANDOFF: frame=1", 0.0) == ""
    assert console._repeat_suffix("CAMPAIGN_HANDOFF: frame=2", 0.1) == ""
    assert console._repeat_suffix("CAMPAIGN_HANDOFF: frame=1", 60.0) == ""  # the window passed with nothing suppressed


def test_print_always_drops_the_repeat_before_the_event_log_sees_it(monkeypatch):
    from modules import event_log

    recorded = []
    monkeypatch.setattr(event_log, "record_text", lambda text: recorded.append(text))
    for _ in range(50):
        console.print_always(LINE)
    assert recorded == [LINE]
