"""A refused step is remembered as an obstacle only briefly (run 40: a transient refusal on Route 1 walled a one-tile corridor for 180 s)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.agent_control import _LOCAL_BLOCK_LIFETIME_FRAMES, AgentControlLoop


def _loop():
    loop = AgentControlLoop.__new__(AgentControlLoop)
    loop._locally_blocked_destinations = set()
    loop._local_block_frames = {}
    return loop


def test_a_refused_step_is_forgotten_after_its_lifetime():
    loop = _loop()
    destination = ((3, 19), (13, 39))
    loop._locally_blocked_destinations.add(destination)
    loop._local_block_frames[destination] = 1000
    with patch("modules.agent_control.context", SimpleNamespace(frame=1000 + _LOCAL_BLOCK_LIFETIME_FRAMES - 1)):
        loop._expire_local_blocks()
    assert destination in loop._locally_blocked_destinations
    with patch("modules.agent_control.context", SimpleNamespace(frame=1000 + _LOCAL_BLOCK_LIFETIME_FRAMES)):
        loop._expire_local_blocks()
    assert destination not in loop._locally_blocked_destinations
    assert destination not in loop._local_block_frames


def test_a_block_with_no_recorded_frame_is_kept():
    loop = _loop()
    destination = ((3, 19), (13, 39))
    loop._locally_blocked_destinations.add(destination)
    with patch("modules.agent_control.context", SimpleNamespace(frame=10**6)):
        loop._expire_local_blocks()
    assert destination in loop._locally_blocked_destinations



def test_a_repeated_rejection_does_not_renew_the_block():
    """Every rejection of a step into a learned block re-learns it; the first refusal's stamp must stand or the block never ages out (run 44)."""

    from modules.navigation import NavigationAction, NavigationActionType
    from modules.map_path import Direction

    loop = _loop()
    loop._report = lambda *args, **kwargs: None
    action = NavigationAction(
        NavigationActionType.MOVE, Direction.West, ((0, 19), (25, 67)), ((0, 19), (24, 67)), None, False
    )
    with patch("modules.agent_control.context", SimpleNamespace(frame=1000)):
        loop._remember_blocked_destination(action, "refused")
    with patch("modules.agent_control.context", SimpleNamespace(frame=1000 + _LOCAL_BLOCK_LIFETIME_FRAMES - 10)):
        loop._remember_blocked_destination(action, "rejected again")
    with patch("modules.agent_control.context", SimpleNamespace(frame=1000 + _LOCAL_BLOCK_LIFETIME_FRAMES)):
        loop._expire_local_blocks()
    assert action.destination not in loop._locally_blocked_destinations
