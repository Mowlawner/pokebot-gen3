"""``tools/stall_watch.py`` recognises a run whose hand-offs have stood at one position (Emerald rounds 8 and 9, Route 116 (37, 14))."""

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "stall_watch", Path(__file__).resolve().parents[1] / "tools" / "stall_watch.py"
)
stall_watch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stall_watch)


def _line(frame, at):
    return f'{{"text": "CAMPAIGN_HANDOFF: CAMPAIGN_HANDOFF: frame={frame} at=(ROUTE116, {at}) objective=\'x\'"}}\n'


def test_counts_the_trailing_run_at_one_position():
    text = _line(1, "(1, 1)") + "".join(_line(10 + i, "(37, 14)") for i in range(5))
    assert stall_watch.still_handoffs(text) == 5


def test_a_moving_player_counts_only_since_the_last_change():
    text = "".join(_line(i, "(37, 14)") for i in range(10)) + _line(99, "(38, 14)")
    assert stall_watch.still_handoffs(text) == 1


def test_no_handoffs_is_zero():
    assert stall_watch.still_handoffs("nothing here\n") == 0


def test_round_15_log_is_caught_incrementally(tmp_path):
    """FireRed Route 3 (16, 6): 2,260 hand-offs and 2,257 terminals with FRAME_STALL lines between, which a 2 MB tail never saw."""
    log = Path.home() / "nuzbot-supervised" / "supervised_1214_162112.events.jsonl"
    if not log.exists():
        import pytest

        pytest.skip("round 15 events file not on this machine")
    tracker = stall_watch.StillTracker()
    tracker.poll(str(log))
    assert tracker.position == "(ROUTE3, (16, 6))"
    assert tracker.still


def test_noisy_log_fires_where_a_tail_would_not(tmp_path):
    noise = '{"kind": "FRAME_STALL", "text": "' + "x" * 900 + '"}\n'
    log = tmp_path / "a.events.jsonl"
    with open(log, "w") as out:
        for i in range(stall_watch.STILL_HANDOFFS):
            out.write(_line(i, "(16, 6)"))
            out.write(noise * 10)
    tracker = stall_watch.StillTracker()
    tracker.poll(str(log))
    assert tracker.handoffs == stall_watch.STILL_HANDOFFS and tracker.still


def test_terminals_at_one_position_fire_and_a_move_resets(tmp_path):
    log = tmp_path / "b.events.jsonl"
    term = '{"kind": "CAMPAIGN_CONTROLLER_TERMINAL", "text": "t"}\n'
    log.write_text(_line(1, "(16, 6)") + term * stall_watch.STILL_TERMINALS)
    tracker = stall_watch.StillTracker()
    tracker.poll(str(log))
    assert tracker.still
    with open(log, "a") as out:
        out.write(_line(2, "(17, 6)"))
    tracker.poll(str(log))
    assert not tracker.still and tracker.terminals == 0


def test_partial_trailing_line_is_carried(tmp_path):
    log = tmp_path / "c.events.jsonl"
    line = _line(1, "(1, 1)")
    log.write_text(line[:20])
    tracker = stall_watch.StillTracker()
    tracker.poll(str(log))
    assert tracker.handoffs == 0
    log.write_text(line)
    tracker.poll(str(log))
    assert tracker.handoffs == 1
