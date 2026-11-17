from types import SimpleNamespace
from unittest.mock import patch

from modules import game_clock
from modules.nuzlocke import campaign_controller as cc


def test_game_seconds_follow_frames_not_wall_time():
    with patch("modules.context.context", SimpleNamespace(frame=600)):
        assert game_clock.game_seconds() == 10.0
    with patch("modules.context.context", SimpleNamespace(frame=0)):
        assert game_clock.game_seconds() == 0.0


def test_the_clock_never_raises():
    with patch("modules.context.context", SimpleNamespace()):
        assert game_clock.game_seconds() == 0.0


def test_the_controller_stall_detectors_run_on_game_time():
    frames = [0]
    with patch.object(cc, "game_seconds", lambda: frames[0] / 60.0):
        watchdog = cc._ProgressWatchdog(first_report_after=180.0, repeat_every=60.0, clock=cc.game_seconds)
        assert watchdog.observe("same", active=True) is None
        frames[0] = 60 * 179
        assert watchdog.observe("same", active=True) is None
        frames[0] = 60 * 181  # 181 game seconds with no change, however fast the emulator ran them
        assert watchdog.observe("same", active=True) == 181.0
