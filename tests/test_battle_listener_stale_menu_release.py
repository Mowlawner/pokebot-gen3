"""The stale party-menu cleanup must never hold the battle listener: a new battle, or time, releases it (a FireRed run latched it and lost a battle's controller)."""

from types import SimpleNamespace

import pytest

from modules.memory import GameState
from modules.modes._listeners import BattleListener


def _frame(state):
    return SimpleNamespace(game_state=state, task_is_active=lambda name: False, active_tasks=())


@pytest.mark.parametrize("stage", [1, 2, 3])
def test_a_new_battle_releases_a_latched_cleanup_at_every_stage(stage):
    listener = BattleListener()
    listener._stale_party_menu_cleanup_stage = stage
    assert listener._dismiss_stale_completed_battle_party_menu(_frame(GameState.BATTLE)) is False
    assert listener._stale_party_menu_cleanup_stage == 0


def test_a_cleanup_that_never_finishes_is_released_by_time():
    listener = BattleListener()
    listener._stale_party_menu_cleanup_stage = 1  # waiting for a Start menu task this game never shows
    held = 0
    for _ in range(BattleListener._STALE_PARTY_MENU_CLEANUP_MAX_FRAMES + 5):
        if listener._dismiss_stale_completed_battle_party_menu(_frame(GameState.OVERWORLD)):
            held += 1
    assert held <= BattleListener._STALE_PARTY_MENU_CLEANUP_MAX_FRAMES
    assert listener._stale_party_menu_cleanup_stage == 0


def test_an_idle_listener_is_not_held():
    listener = BattleListener()
    assert listener._dismiss_stale_completed_battle_party_menu(_frame(GameState.OVERWORLD)) is False
