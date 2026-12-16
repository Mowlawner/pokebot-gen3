from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from modules.memory import GameState
from modules.menuing import RotatePokemon


def test_rotate_pokemon_exit_closes_reopened_start_menu_with_fresh_b():
    navigator = RotatePokemon.__new__(RotatePokemon)
    emulator = SimpleNamespace(press_button=Mock(), press_button_fresh=Mock())
    state = {
        "game_state": GameState.PARTY_MENU,
        "party_task": "Task_HandleChooseMonInput",
        "party_b_presses": 0,
        "start_task": None,
        "start_open": False,
    }

    def get_game_state():
        if state["party_task"] == "Task_ClosePartyMenuAndSetCB2":
            state["party_task"] = None
            state["game_state"] = GameState.OVERWORLD
            state["start_task"] = "Task_ShowStartMenu"
            state["start_open"] = True
        return state["game_state"]

    def task_is_active(task):
        return task in (state["party_task"], state["start_task"])

    def parse_start_menu():
        return {"open": state["start_open"]}

    def press_button_fresh(_button):
        if state["party_task"] == "Task_HandleChooseMonInput":
            state["party_b_presses"] += 1
            if state["party_b_presses"] >= 2:
                state["party_task"] = "Task_ClosePartyMenuAndSetCB2"
        elif state["start_task"] == "Task_ShowStartMenu":
            state["start_open"] = False
            state["start_task"] = None

    with (
        patch("modules.menuing.context", SimpleNamespace(emulator=emulator)),
        patch("modules.menuing.get_game_state", side_effect=get_game_state),
        patch("modules.menuing.task_is_active", side_effect=task_is_active),
        patch("modules.menuing.parse_start_menu", side_effect=parse_start_menu),
    ):
        emulator.press_button_fresh.side_effect = press_button_fresh
        exit_controller = navigator.exit_to_overworld()
        for _ in range(10):
            try:
                next(exit_controller)
            except StopIteration:
                break
        else:
            pytest.fail("party rotation cleanup did not finish")

    assert emulator.press_button_fresh.call_count == 3
    assert emulator.press_button_fresh.call_args_list == [(("B",),), (("B",),), (("B",),)]
    emulator.press_button.assert_not_called()


def test_rotate_pokemon_replacement_cursor_timeout_is_bounded():
    navigator = RotatePokemon.__new__(RotatePokemon)
    navigator.party = (object(), object())
    navigator._first_party_index = 1
    navigator._second_party_index = 0
    navigator.completed = False
    navigator.failure = None
    navigator.last_input = None
    navigator._diagnostic_phase = None

    emulator = SimpleNamespace(press_button=Mock())
    fake_context = SimpleNamespace(emulator=emulator, bot_mode="Campaign Progression")

    def drive(generator):
        while True:
            try:
                next(generator)
            except StopIteration as result:
                return result.value

    with (
        patch("modules.menuing.context", fake_context),
        patch(
            "modules.menuing.get_party_menu_cursor_pos",
            return_value={"slot_id_2": 1},
        ),
        patch("modules.menuing.diagnostic_print"),
    ):
        result = drive(navigator.select_replacement())

    assert result is False
    assert navigator.failure is not None
    assert navigator.failure.phase == "select_second_pokemon"
    assert "cursor" in navigator.failure.reason
    assert emulator.press_button.call_count == 180


def test_rotate_pokemon_reports_success_after_all_menu_phases():
    navigator = RotatePokemon.__new__(RotatePokemon)
    navigator.party = (object(), object())
    navigator._first_party_index = 1
    navigator._second_party_index = 0
    navigator.completed = False
    navigator.failure = None
    navigator.last_input = None
    navigator._diagnostic_phase = None
    navigator._diagnostic_state = lambda: (GameState.OVERWORLD, (), None)

    fake_context = SimpleNamespace(bot_mode="Campaign Progression")

    def frames():
        yield

    with (
        patch("modules.menuing.context", fake_context),
        patch("modules.menuing.diagnostic_print"),
        patch("modules.menuing.StartMenuNavigator") as start_menu,
        patch("modules.menuing.PokemonPartyMenuNavigator") as party_menu,
        patch.object(navigator, "select_replacement", return_value=frames()),
        patch.object(navigator, "exit_to_overworld", return_value=frames()),
    ):
        start_menu.return_value.step.return_value = frames()
        party_menu.return_value.step.return_value = frames()
        controller = navigator.step()
        for _ in range(20):
            try:
                next(controller)
            except StopIteration:
                break
        else:
            pytest.fail("successful lead rotation did not finish")

    assert navigator.completed is True
    assert navigator.failure is None


# --- StartMenuNavigator against a model of the start menu ------------------------------------------------------------------
# Run 71 entered manual mode with "Error navigating start menu": the menu was closed for the 120 frames the navigator kept pressing Down,
# and the avatar walked two tiles. The navigator never noticed the menu was gone.

_MENU_ACTIONS = ["POKEDEX", "POKEMON", "BAG", "PLAYER", "SAVE", "OPTION", "EXIT"]


class _MenuModel:
    """A start menu that opens a few frames after Start, takes input a moment later, and closes on Start; Down/Up walk the avatar when closed."""

    def __init__(self, open_delay=4, ready_lag=1, close_times=0, cursor=1, cancel_while_opening=False):
        self.state, self.timer = "closed", 0
        self.cancel_while_opening = (
            cancel_while_opening  # a Start edge inside the opening window cancels the menu (round 23)
        )
        self.open_delay, self.ready_lag, self.cursor = open_delay, ready_lag, cursor
        self.walks = 0
        self.confirmed = None
        self.starts_while_open = 0
        self.close_times = close_times  # how many times something closes the menu right after it becomes ready
        self.pressed, self.prev = set(), set()

    def press_button(self, name=None, inputs=0):
        if name not in self.prev:  # a button pressed on the previous frame is released by this call
            self.pressed.add(name)

    def frame(self):
        for button in self.pressed:
            if button == "Start":
                if self.state == "closed":
                    self.state, self.timer = "opening", self.open_delay
                elif self.state == "opening" and self.cancel_while_opening:
                    self.state = "closed"
                elif self.state in ("shown", "ready"):
                    self.starts_while_open += 1
                    if self.state == "ready":
                        self.state = "closed"
            elif button == "A":
                if self.state == "ready":
                    self.state = "closed"  # choosing an option leaves the start menu for that screen
                    self.confirmed = self.cursor
            elif button in ("Up", "Down"):
                if self.state == "ready":
                    self.cursor = (self.cursor + (1 if button == "Down" else -1)) % len(_MENU_ACTIONS)
                elif self.state == "closed":
                    self.walks += 1
        self.prev, self.pressed = self.pressed, set()
        if self.state == "opening":
            self.timer -= 1
            if self.timer <= 0:
                self.state, self.timer = "shown", self.ready_lag
        elif self.state == "shown":
            self.timer -= 1
            if self.timer <= 0:
                self.state = "ready"
                if self.close_times > 0:  # something other than the bot closes it
                    self.close_times -= 1
                    self.state = "closed"

    def parse(self):
        return {"open": self.state in ("shown", "ready"), "cursor_pos": self.cursor, "actions": list(_MENU_ACTIONS)}


def _run_navigator(model, option="BAG", frames=900):
    from modules.menuing import StartMenuNavigator

    manual = []
    with (
        patch("modules.menuing.parse_start_menu", model.parse),
        patch("modules.menuing.context") as context,
        patch("modules.menuing._start_menu_diagnostics", return_value="game_state=? tasks=[]"),
    ):
        context.emulator = model
        context.set_manual_mode.side_effect = lambda **kwargs: manual.append(context.message)
        navigator = StartMenuNavigator(option)
        generator = navigator.step()
        for _ in range(frames):
            try:
                next(generator)
            except StopIteration:
                break
            model.frame()
    return manual


@pytest.mark.parametrize("open_delay", [1, 4, 9])
@pytest.mark.parametrize("ready_lag", [0, 1, 3])
def test_the_start_menu_navigator_reaches_the_option_without_pressing_start_again_once_open(open_delay, ready_lag):
    model = _MenuModel(open_delay=open_delay, ready_lag=ready_lag)
    manual = _run_navigator(model)
    assert manual == [] and model.confirmed == _MENU_ACTIONS.index("BAG") and model.walks == 0
    assert model.starts_while_open == 0


def test_start_is_not_pressed_again_while_the_menu_is_still_opening():
    # Round 23, FireRed: 120 Start presses and the menu never opened, because every second press cancelled the opening menu.
    model = _MenuModel(open_delay=4, cancel_while_opening=True)
    manual = _run_navigator(model)
    assert manual == [] and model.confirmed == _MENU_ACTIONS.index("BAG") and model.walks == 0


def test_a_menu_that_closes_under_the_navigator_is_opened_again_and_the_avatar_never_walks():
    model = _MenuModel(close_times=2)
    manual = _run_navigator(model)
    assert manual == [] and model.confirmed == _MENU_ACTIONS.index("BAG")
    assert model.walks == 0  # Down on a closed menu is a step for the player


def test_a_menu_that_keeps_closing_hands_over_to_manual_mode_once_and_never_presses_directions():
    model = _MenuModel(close_times=99)
    manual = _run_navigator(model)
    assert len(manual) == 1 and "closed" in manual[0] and "switching to manual mode" in manual[0]
    assert model.walks == 0
