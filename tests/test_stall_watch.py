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
