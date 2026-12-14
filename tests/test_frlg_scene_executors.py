"""The FireRed/LeafGreen scene executors after the lab rival: each ends when the game's own state says the scene is over, walks while it is not, and presses A only in scripts."""

from types import SimpleNamespace

import pytest

from modules.nuzlocke import frlg_scenes as scenes


@pytest.fixture
def game(monkeypatch):
    """A controllable overworld, no script, no battle; tests flip these."""

    from modules import memory, player, tasks

    state = SimpleNamespace(
        game_state=memory.GameState.OVERWORLD, script_active=False, controllable=True, presses=[], walks=[], map=(3, 0)
    )
    monkeypatch.setattr(memory, "get_game_state", lambda: state.game_state)
    monkeypatch.setattr(
        tasks, "get_global_script_context", lambda: SimpleNamespace(is_active=state.script_active, stack=[])
    )
    monkeypatch.setattr(player, "player_avatar_is_controllable", lambda: state.controllable)
    monkeypatch.setattr(scenes, "_press", lambda button: state.presses.append(button))
    monkeypatch.setattr(scenes, "_current_map", lambda: state.map)

    def fake_walk(map_id, tile, **options):
        state.walks.append((getattr(map_id, "value", map_id), tuple(tile), tuple(sorted(options))))
        yield

    monkeypatch.setattr(scenes, "_walk", fake_walk)
    return state


def run(executor, frames):
    steps = 0
    try:
        for _ in range(frames):
            next(executor)
            steps += 1
    except StopIteration:
        return steps, True
    return steps, False


@pytest.mark.parametrize(
    "executor,done_name",
    [
        (scenes.execute_obtain_oaks_parcel, "_parcel_obtained"),
        (scenes.execute_receive_pokedex, "_pokedex_received"),
        (scenes.execute_complete_viridian_old_man, "_old_man_tutorial_done"),
    ],
)
def test_each_executor_ends_once_its_scene_is_over_and_the_player_is_quiet(game, monkeypatch, executor, done_name):
    monkeypatch.setattr(scenes, done_name, lambda: True)
    steps, finished = run(executor(), scenes.QUIET_FRAMES_BEFORE_ACTING + 5)
    assert finished and game.walks == []
    assert steps + 1 >= scenes.QUIET_FRAMES_BEFORE_ACTING  # not before the scene has gone quiet


@pytest.mark.parametrize(
    "executor",
    [scenes.execute_obtain_oaks_parcel, scenes.execute_receive_pokedex, scenes.execute_complete_viridian_old_man],
)
def test_a_script_is_answered_with_a_and_never_walked_through(game, executor):
    game.script_active = True
    run(executor(), 40)
    assert game.presses and set(game.presses) == {"A"} and game.walks == []


@pytest.mark.parametrize(
    "executor",
    [scenes.execute_obtain_oaks_parcel, scenes.execute_receive_pokedex, scenes.execute_complete_viridian_old_man],
)
def test_a_battle_is_left_to_the_battle_layer(game, executor):
    from modules.memory import GameState

    game.game_state = GameState.BATTLE
    run(executor(), 40)
    assert game.presses == [] and game.walks == []


def test_the_parcel_walk_is_one_plan_to_the_mart_and_may_cross_grass(game, monkeypatch):
    from modules.map_data import MapFRLG

    monkeypatch.setattr(scenes, "_parcel_obtained", lambda: False)
    for start in (MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB.value, MapFRLG.VIRIDIAN_CITY.value):
        game.walks.clear()
        game.map = start
        run(scenes.execute_obtain_oaks_parcel(), scenes.QUIET_FRAMES_BEFORE_ACTING + 3)
        assert game.walks[0][:2] == (
            MapFRLG.VIRIDIAN_CITY_MART.value,
            scenes.VIRIDIAN_MART_ENTRY_TILE,
        )  # one plan, from wherever the player is
        assert "encounter_mode" in game.walks[0][2]


def test_the_pokedex_walk_is_one_plan_to_oak_from_the_mart(game, monkeypatch):
    from modules.map_data import MapFRLG

    monkeypatch.setattr(scenes, "_pokedex_received", lambda: False)
    monkeypatch.setattr(
        scenes, "_oak_standing_tile", lambda: (6, 4)
    )  # read from the ROM's object templates in the game; the position is not the point here
    game.map = MapFRLG.VIRIDIAN_CITY_MART.value
    run(scenes.execute_receive_pokedex(), scenes.QUIET_FRAMES_BEFORE_ACTING + 3)
    assert game.walks[0][:2] == (MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB.value, (6, 4))


def test_the_capability_dispatcher_mounts_the_new_objectives(monkeypatch):
    mounted = []
    monkeypatch.setattr(scenes, "execute_obtain_oaks_parcel", lambda: iter(mounted.append("parcel") or ()))
    monkeypatch.setattr(scenes, "execute_receive_pokedex", lambda: iter(mounted.append("dex") or ()))
    monkeypatch.setattr(scenes, "execute_complete_viridian_old_man", lambda: iter(mounted.append("old_man") or ()))
    monkeypatch.setattr(scenes, "execute_defeat_brock", lambda: iter(mounted.append("brock") or ()))
    for objective in ("obtain_oaks_parcel", "receive_pokedex", "complete_viridian_old_man", "defeat_brock"):
        list(scenes.frlg_campaign_capability(objective))
    assert mounted == ["parcel", "dex", "old_man", "brock"]


def test_the_brock_executor_ends_on_the_badge_answers_scripts_and_leaves_battles(game, monkeypatch):
    from modules.memory import GameState

    monkeypatch.setattr(scenes, "_badge_earned", lambda *_: True)
    steps, finished = run(scenes.execute_defeat_brock(), scenes.QUIET_FRAMES_BEFORE_ACTING + 5)
    assert finished and steps + 1 >= scenes.QUIET_FRAMES_BEFORE_ACTING  # only once the scene has gone quiet

    monkeypatch.setattr(scenes, "_badge_earned", lambda *_: False)
    game.script_active = True
    run(scenes.execute_defeat_brock(), 40)
    assert game.presses and set(game.presses) == {"A"}

    game.presses.clear()
    game.script_active = False
    game.game_state = GameState.BATTLE
    run(scenes.execute_defeat_brock(), 40)
    assert game.presses == []


def test_the_brock_executor_walks_to_brock_with_the_capability_goal_and_then_talks(game, monkeypatch):
    from modules.nuzlocke.frlg_campaign_registry import frlg_capability_definition

    monkeypatch.setattr(scenes, "_badge_earned", lambda *_: False)
    goals = []

    def fake_run_goal(goal):
        goals.append(goal)
        yield

    monkeypatch.setattr(scenes, "_run_goal", fake_run_goal)
    run(scenes.execute_defeat_brock(), scenes.QUIET_FRAMES_BEFORE_ACTING + 4)
    assert (
        goals and goals[0] is frlg_capability_definition("defeat_brock").readiness_goal
    )  # the definition's own goal, trainers avoided
    assert "A" in game.presses  # at the end of the navigation the executor starts the conversation
