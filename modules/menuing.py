from enum import IntEnum
from typing import Generator, Iterable

from modules.context import context
from modules.debug import debug
from modules.game_stats import get_game_stat, GameStat
from modules.items import Item, get_item_bag, ItemPocket
from modules.memory import (
    GameState,
    get_event_flag,
    get_game_state,
    read_symbol,
    unpack_uint16,
)
from modules.menu_parsers import (
    CursorOptionEmerald,
    CursorOptionFRLG,
    CursorOptionRS,
    get_cursor_options,
    get_party_menu_cursor_pos,
    parse_menu,
    parse_party_menu,
    parse_start_menu,
)
from modules.modes._asserts import assert_has_pokemon_with_any_move
from modules.modes._interface import BotModeError
from modules.nuzlocke.held_item_policy import party_held_items_needing_removal
from modules.player import player_avatar_is_controllable
from modules.pokemon import get_move_by_name
from modules.pokemon_party import get_party, get_party_size, PartyPokemon
from modules.console import diagnostic_print
from modules.tasks import get_task, get_tasks, task_is_active

_MENU_NAVIGATION_TIMEOUT = 240
_ROTATE_PHASE_TIMEOUT = 180
_ROTATE_EXIT_TIMEOUT = 180


_IDLE_TASK_SYMBOLS = frozenset({"TaskDummy", "Task_WeatherMain", "Task_RunPerStepCallback", "Task_RunTimeBasedEvents"})


class MenuRotationFailure(RuntimeError):
    """Structured failure raised only when a lead rotation cannot finish."""

    def __init__(self, phase: str, reason: str):
        self.phase = phase
        self.reason = reason
        super().__init__(f"lead rotation failed during {phase}: {reason}")


def get_scroll_direction(current_index: int, target_index: int, total_items: int, horizontal: bool = False):
    # Normalize indices
    current_index %= total_items
    target_index %= total_items

    # Steps to scroll down (forward)
    forward_steps = (target_index - current_index + total_items) % total_items

    # Steps to scroll up (backward)
    backward_steps = (current_index - target_index + total_items) % total_items

    if forward_steps <= backward_steps:
        return "Down" if not horizontal else "Right"
    else:
        return "Up" if not horizontal else "Left"


def is_fade_active() -> bool:
    return bool(read_symbol("gPaletteFade", offset=0x07, size=1)[0] & 0x80)


def party_menu_is_open() -> bool:
    """
    helper function to determine whether the Pokémon party menu is active

    :return: True if the party menu is active, false otherwise.
    """
    if not context.rom.is_rs:
        return get_game_state() == GameState.PARTY_MENU
    else:
        return (
            task_is_active("HANDLEDEFAULTPARTYMENU")
            or task_is_active("HANDLEPARTYMENUSWITCHPOKEMONINPUT")
            or task_is_active("HANDLEBATTLEPARTYMENU")
        )


def scroll_to_item_in_bag(item: Item) -> Generator:
    """
    This will select the correct bag pocket and scroll to the correct position therein.

    It will _not_ activate the item (pressing A) and it does _not_ open the bag menu.
    It is assumed that the bag menu is already open.

    :param item: Item to scroll to
    """
    slot_index = get_item_bag().first_slot_index_for(item)
    if slot_index is None:
        raise RuntimeError(f"Could not find any {item.name}")
    yield from scroll_to_item_slot(item.pocket, slot_index)


def scroll_to_item_slot(pocket: ItemPocket, slot_index: int) -> Generator:
    """
    This will scroll inside the item bag menu to reach a certain slot in a certain
    item bag pocket.

    :param pocket: The pocket to open.
    :param slot_index: The index number to scroll to in that pocket.
    """

    def open_pocket_index() -> int:
        if context.rom.is_emerald:
            return read_symbol("gBagPosition", offset=0x05, size=1)[0]
        elif context.rom.is_rs:
            return read_symbol("sCurrentBagPocket")[0]
        else:
            return read_symbol("gBagMenuState", offset=0x06, size=1)[0]

    def currently_selected_slot() -> int:
        bag_index = open_pocket_index()
        if context.rom.is_emerald:
            cursor_position = unpack_uint16(read_symbol("gBagPosition", offset=8 + (bag_index * 2), size=2))
            scroll_position = unpack_uint16(read_symbol("gBagPosition", offset=18 + (bag_index * 2), size=2))
        elif context.rom.is_rs:
            cursor_position, scroll_position = read_symbol("gBagPocketScrollStates", offset=4 * bag_index, size=2)
        else:
            cursor_position = unpack_uint16(read_symbol("gBagMenuState", offset=8 + (bag_index * 2), size=2))
            scroll_position = unpack_uint16(read_symbol("gBagMenuState", offset=14 + (bag_index * 2), size=2))
        return cursor_position + scroll_position

    if len(get_item_bag().pocket_for(pocket)) <= slot_index:
        raise RuntimeError(
            f"There is no slot index {slot_index} in the '{pocket.name}' pocket. It only has {len(get_item_bag().pocket_for(pocket))} slots."
        )

    # Wait for fade-in to finish (happens when the bag is opened, during which time inputs
    # are not yet active.)
    for _ in range(_MENU_NAVIGATION_TIMEOUT):
        if (
            get_game_state() != GameState.BAG_MENU
            or unpack_uint16(read_symbol("gPaletteFade", offset=0x07, size=0x02)) & 0x80 != 0
        ):
            yield
            continue
        break
    else:
        raise RuntimeError("Bag menu did not become input-ready before the navigation timeout")

    # Select the correct pocket
    target_pocket_index = pocket.index
    for _ in range(_MENU_NAVIGATION_TIMEOUT):
        if open_pocket_index() == target_pocket_index:
            break
        if open_pocket_index() < target_pocket_index:
            context.emulator.press_button("Right")
        else:
            context.emulator.press_button("Left")
        for _ in range(26):
            yield
    else:
        raise RuntimeError(
            f"Bag pocket did not reach target: target={target_pocket_index!r} current={open_pocket_index()!r}"
        )

    # Scroll to the item
    for _ in range(_MENU_NAVIGATION_TIMEOUT):
        if currently_selected_slot() == slot_index:
            break
        if currently_selected_slot() < slot_index:
            context.emulator.press_button("Down")
        else:
            context.emulator.press_button("Up")
        yield
        yield
        yield
        if context.rom.is_rs:
            yield
    else:
        raise RuntimeError(
            f"Bag cursor did not reach target: target={slot_index!r} current={currently_selected_slot()!r}"
        )


def scroll_to_party_menu_index(target_index: int) -> Generator:
    if get_party_size() <= target_index:
        raise RuntimeError(
            f"Cannot scroll to party index #{target_index} because the party only contains {get_party_size()} Pokémon."
        )

    # Wait for fade-in to finish (happens when the bag is opened, during which time inputs
    # are not yet active.)
    for _ in range(_MENU_NAVIGATION_TIMEOUT):
        if (
            get_game_state() != GameState.PARTY_MENU
            or unpack_uint16(read_symbol("gPaletteFade", offset=0x07, size=0x02)) & 0x80 != 0
        ):
            yield
            continue
        break
    else:
        raise RuntimeError("Party menu did not become input-ready before the navigation timeout")

    for _ in range(_MENU_NAVIGATION_TIMEOUT):
        cursor = get_current_party_menu_index()

        if cursor == target_index:
            break
        elif cursor < target_index:
            context.emulator.press_button("Down")
        else:
            context.emulator.press_button("Up")
        yield
        yield
    else:
        raise RuntimeError(
            f"Party menu cursor did not reach target: target={target_index!r} "
            f"current={get_current_party_menu_index()!r}"
        )


def get_current_party_menu_index():
    if context.rom.is_rs:
        cursor = context.emulator.read_bytes(0x0202002F + get_party_size() * 136 + 3, length=1)[0]
    else:
        party_menu = read_symbol("gPartyMenu")
        cursor = party_menu[9]

    return cursor


class BaseMenuNavigator:
    def __init__(self, step: str = "None"):
        self.navigator = None
        self.current_step = step

    @debug.track
    def step(self):
        """
        Iterates through the steps of navigating the menu for the desired outcome.
        """
        while self.current_step != "exit":
            if not self.navigator:
                self.get_next_func()
                self.update_navigator()
            else:
                yield from self.navigator
                self.navigator = None

    def get_next_func(self):
        """
        Advances through the steps of navigating the menu.
        """
        ...

    def update_navigator(self):
        """
        Sets the navigator for the object to follow the steps for the desired outcome.
        """
        ...


def _start_menu_diagnostics() -> str:
    """The game state and the active task names, so a failed menu step says what the game was doing (best effort, never raises)."""

    try:
        state = get_game_state().name
    except Exception:
        state = "?"
    try:
        tasks = ",".join(sorted(get_tasks()._dict))
    except Exception:
        tasks = "?"
    return f"game_state={state} tasks=[{tasks}]"


# Frames a Start press is given to open the menu before the next press (the menu is up by about the fifth frame).
_START_MENU_OPEN_SETTLE_FRAMES = 8


class StartMenuNavigator(BaseMenuNavigator):
    """
    Opens the start menu and moves to the option with the desired index from the menu.

    :param desired_option: The option to select from the menu.
    """

    def __init__(self, desired_option: str, *, manual_on_failure: bool = True):
        super().__init__()
        self.desired_option = desired_option
        self.start_menu = parse_start_menu()
        self.wait_counter = 0
        self.failed = False  # set once a step has handed over to manual mode, so the later steps do nothing
        # ``False`` for optional errands (collecting a held item): a start menu that will not open is then a failed errand, not a reason to end the run.
        self.manual_on_failure = manual_on_failure

    def _hand_over(self, message: str) -> None:
        context.message = message
        if self.manual_on_failure:
            context.set_manual_mode(enable_video_and_slow_down=False)
        self.failed = True

    def update_start_menu(self):
        self.start_menu = parse_start_menu()

    def get_next_func(self):
        match self.current_step:
            case "None":
                self.current_step = "open_start_menu"
            case "open_start_menu":
                self.current_step = "navigate_to_option"
            case "navigate_to_option":
                self.current_step = "confirm_option"
            case "confirm_option":
                self.current_step = "exit"

    def update_navigator(self):
        match self.current_step:
            case "open_start_menu":
                self.navigator = self.open_start_menu()
            case "navigate_to_option":
                self.navigator = self.navigate_to_option()
            case "confirm_option":
                self.navigator = self.confirm_option()

    def open_start_menu(self):
        """Press Start until the menu is observed open. Returns whether it is open.

        The decision is made from a fresh parse and no button is pressed once the menu is seen open: the earlier loop tested the previous
        iteration's parse, so a Start could still be sent on the frame the menu had opened, which closes it again.
        """

        while True:
            self.update_start_menu()
            if self.start_menu["open"]:
                return True
            if self.wait_counter >= 120:
                self._hand_over(f"Error opening start menu ({_start_menu_diagnostics()}), switching to manual mode...")
                return False
            context.emulator.press_button("Start")
            self.wait_counter += 1
            yield
            # Opening takes a few frames (task50_startmenu, then the input task). A second Start edge inside that window cancels the menu, and
            # the press-release cadence can lock onto it: supervised round 23 sent 120 presses and never saw the menu open. After a press the
            # menu is given time to appear, with no press, before another is sent.
            for _ in range(_START_MENU_OPEN_SETTLE_FRAMES):
                self.update_start_menu()
                if self.start_menu["open"]:
                    break
                yield

    # How many times a menu that closed under the navigator is opened again before it gives up.
    _MAX_REOPENS = 3

    def navigate_to_option(self):
        wait_counter = 0
        reopens = 0
        while not self.failed:
            self.update_start_menu()
            target = self.start_menu["actions"].index(self.desired_option)
            if not self.start_menu["open"]:
                # The menu closed after it was opened (run 71: 120 Down presses walked the avatar two tiles instead). Down presses on a
                # closed menu move the player, so open it again rather than steering a cursor that is not there.
                if reopens >= self._MAX_REOPENS:
                    self._hand_over(
                        f"Error navigating start menu: it closed {reopens + 1} times "
                        f"(cursor={self.start_menu['cursor_pos']}, wanted={target}; {_start_menu_diagnostics()}), switching to manual mode..."
                    )
                    return
                reopens += 1
                self.wait_counter = 0
                if not (yield from self.open_start_menu()):
                    return
                continue
            if self.start_menu["cursor_pos"] == target:
                return
            if wait_counter >= 120:
                self._hand_over(
                    "Error navigating start menu "
                    f"(cursor={self.start_menu['cursor_pos']}, wanted={target}; {_start_menu_diagnostics()}), switching to manual mode..."
                )
                return
            count = len(self.start_menu["actions"])
            down_presses = (target - self.start_menu["cursor_pos"]) % count
            up_presses = (self.start_menu["cursor_pos"] - target) % count
            # The shorter way round the menu; Down on a tie.
            context.emulator.press_button("Up" if up_presses < down_presses else "Down")
            wait_counter += 1
            yield

    def confirm_option(self):
        wait_counter = 0
        while self.start_menu["open"] and not self.failed:
            if wait_counter >= 120:
                context.message = "Error confirming start menu option, switching to manual mode..."
                context.set_manual_mode(enable_video_and_slow_down=False)
                return
            self.update_start_menu()
            context.emulator.press_button("A")
            wait_counter += 1
            if self.desired_option == "SAVE":
                break
            else:
                yield


class PokemonPartySubMenuNavigator(BaseMenuNavigator):
    def __init__(self, desired_option: str | int, item_to_give: Item | None = None):
        super().__init__()
        self.party_menu_internal = None
        self.update_party_menu()
        self.wait_counter = 0
        self.desired_option = desired_option
        self.item_to_give = item_to_give

    def update_party_menu(self):
        party_menu_internal = parse_party_menu()
        if self.party_menu_internal != party_menu_internal:
            self.party_menu_internal = party_menu_internal

    def wait_for_init(self):
        while self.party_menu_internal["numActions"] > 8:
            if self.wait_counter > 30:
                context.message = "Error navigating menu, switching to manual mode..."
                context.set_manual_mode(enable_video_and_slow_down=False)
                return
            self.update_party_menu()
            self.wait_counter += 1
            yield

    def get_index_from_option(self) -> int:
        for i in range(self.party_menu_internal["numActions"]):
            if isinstance(self.desired_option, IntEnum):
                if self.party_menu_internal["actions"][i] == self.desired_option.value:
                    return i
            elif get_cursor_options(self.party_menu_internal["actions"][i]) == self.desired_option or (
                self.desired_option in ("SHIFT", "SWITCH", "SEND_OUT")
                and get_cursor_options(self.party_menu_internal["actions"][i]) in ("SEND_OUT", "SWITCH", "SHIFT")
            ):
                return i
        context.message = f"Couldn't find option {self.desired_option}, switching to manual mode..."
        context.set_manual_mode(enable_video_and_slow_down=False)
        return None

    def select_desired_option(self):
        if isinstance(self.desired_option, (str, IntEnum)):
            self.desired_option = self.get_index_from_option()
        if self.desired_option is None:
            return
        if self.desired_option < 0 or self.desired_option > parse_menu()["maxCursorPos"]:
            context.message = f"Error selecting option {self.desired_option}, switching to manual mode..."
            context.set_manual_mode(enable_video_and_slow_down=False)
            return
        while parse_menu()["cursorPos"] != self.desired_option:
            if parse_menu()["cursorPos"] < self.desired_option:
                up_presses = parse_menu()["cursorPos"] + self.party_menu_internal["numActions"] - self.desired_option
                down_presses = self.desired_option - parse_menu()["cursorPos"]
            else:
                up_presses = parse_menu()["cursorPos"] - self.desired_option
                down_presses = self.desired_option - parse_menu()["cursorPos"] + self.party_menu_internal["numActions"]
            if down_presses > up_presses:
                context.emulator.press_button("Up")
            else:
                context.emulator.press_button("Down")
            yield

    def confirm_desired_option(self):
        while self.wait_counter < 5:
            if self.wait_counter == 1:
                context.emulator.press_button("A")
            self.wait_counter += 1
            yield

        if self.item_to_give is not None:
            while not task_is_active("Task_BagMenu_HandleInput") or get_task("Task_BagMenu_HandleInput").data[0] != 1:
                yield
            yield from scroll_to_item_in_bag(self.item_to_give)
            while not task_is_active("Task_PrintAndWaitForText"):
                context.emulator.press_button("A")
                yield
            while task_is_active("Task_PrintAndWaitForText"):
                context.emulator.press_button("A")
                yield
            for _ in range(5):
                yield

        # TAKE_ITEM
        chosen_option = self.party_menu_internal["actions"][self.desired_option]
        if chosen_option == 5:
            while not task_is_active("Task_HandleChooseMonInput"):
                context.emulator.press_button("A")
                yield

    def get_next_func(self):
        match self.current_step:
            case "None":
                self.current_step = "wait_for_init"
            case "wait_for_init":
                self.current_step = "navigate_to_option"
            case "navigate_to_option":
                self.current_step = "confirm_option"
            case "confirm_option":
                self.current_step = "exit"

    def update_navigator(self):
        match self.current_step:
            case "wait_for_init":
                self.navigator = self.wait_for_init()
            case "navigate_to_option":
                self.navigator = self.select_desired_option()
            case "confirm_option":
                self.wait_counter = 0
                self.navigator = self.confirm_desired_option()


class PokemonPartyMenuNavigator(BaseMenuNavigator):
    def __init__(
        self,
        idx: int,
        mode: str,
        cursor_option: IntEnum | None = None,
        item_to_give: Item | None = None,
    ):
        super().__init__()
        self.idx = idx
        self.game = context.rom.game_title
        self.mode = mode
        if cursor_option is None:
            self.primary_option = None
            self.get_primary_option()
        else:
            self.primary_option = cursor_option
        self.item_to_give = item_to_give
        self.subnavigator = None
        self.party = get_party()

    def get_primary_option(self):
        if self.mode in ["take_item", "give_item"]:
            self.primary_option = "ITEM"
        if self.mode == "summary":
            self.primary_option = "SUMMARY"
        elif self.mode in ["switch", "select_switch"]:
            self.primary_option = "SWITCH"

    def get_next_func(self):
        match self.current_step:
            case "None":
                self.current_step = "navigate_to_mon"
            case "navigate_to_mon":
                self.current_step = "select_mon"
            case "select_mon":
                self.current_step = "select_option"
            case "select_option":
                match self.mode:
                    case "take_item":
                        self.current_step = "select_take_item"
                    case "give_item":
                        self.current_step = "select_give_item"
                    case "switch":
                        self.current_step = "navigate_to_lead"
                    case "summary":
                        self.current_step = "select_summary"
                    case _:
                        self.current_step = "exit"
            case "navigate_to_lead":
                self.current_step = "confirm_lead"
            case "select_take_item" | "select_give_item" | "confirm_lead" | "select_summary" | "select_switch":
                self.current_step = "exit"

    def update_navigator(self):
        match self.current_step:
            case "navigate_to_mon":
                self.navigator = self.navigate_to_mon()
            case "select_mon":
                self.navigator = self.select_mon()
            case "select_option":
                self.navigator = self.select_option()
            case "select_take_item":
                self.navigator = self.select_take_item()
            case "select_give_item":
                self.navigator = self.select_give_item()
            case "navigate_to_lead":
                self.navigator = self.navigate_to_lead()
            case "confirm_lead":
                self.navigator = self.switch_mon()
            case "select_summary":
                self.navigator = self.select_summary()
            case "select_switch":
                self.navigator = self.select_switch()

    def navigate_to_mon(self):
        party_size = get_party_size()
        direction = get_scroll_direction(
            min(party_size, get_party_menu_cursor_pos(len(self.party))["slot_id"]),
            self.idx,
            total_items=party_size + 1,
        )
        while get_party_menu_cursor_pos(len(self.party))["slot_id"] != self.idx:
            context.emulator.press_button(direction)
            yield

    def navigate_to_lead(self):
        while get_party_menu_cursor_pos(len(self.party))["slot_id_2"] != 0:
            context.emulator.press_button("Left")
            yield

    def select_summary(self):
        spam_a_button = True
        while not task_is_active("Task_DuckBGMForPokemonCry"):
            if spam_a_button:
                if task_is_active("Task_HandleInput") or task_is_active("SummaryScreenHandleKeyInput"):
                    spam_a_button = False
                else:
                    context.emulator.press_button("A")
            yield

    def select_mon(self):
        if self.game in ["POKEMON EMER", "POKEMON FIRE", "POKEMON LEAF"]:
            # This is required so that selecting the first party member doesn't fail.
            if not task_is_active("Task_HandleChooseMonInput"):
                while not task_is_active("Task_HandleChooseMonInput"):
                    yield
            while task_is_active("TASK_HANDLECHOOSEMONINPUT"):
                context.emulator.press_button("A")
                yield
        else:
            while not task_is_active("SUB_8089D94"):
                context.emulator.press_button("A")
                yield

    @staticmethod
    def switch_mon():
        while task_is_active("TASK_HANDLECHOOSEMONINPUT") or task_is_active("HANDLEPARTYMENUSWITCHPOKEMONINPUT"):
            context.emulator.press_button("A")
            yield

    def select_option(self):
        if self.game in ["POKEMON EMER", "POKEMON FIRE", "POKEMON LEAF"]:
            while parse_party_menu()["numActions"] >= 3 and self.navigator is not None:
                if not self.subnavigator:
                    self.subnavigator = PokemonPartySubMenuNavigator(self.primary_option).step()
                else:
                    yield from self.subnavigator
                    self.navigator = None
                    self.subnavigator = None
        else:
            while task_is_active("SUB_8089D94") and not task_is_active("SUB_808A060"):
                if not self.subnavigator:
                    self.subnavigator = PokemonPartySubMenuNavigator(self.primary_option).step()
                else:
                    yield from self.subnavigator
                    self.navigator = None
                    self.subnavigator = None

        if self.primary_option in (
            CursorOptionEmerald.SWEET_SCENT,
            CursorOptionFRLG.SWEET_SCENT,
            CursorOptionRS.SWEET_SCENT,
        ):
            while get_game_state() is not GameState.OVERWORLD or not player_avatar_is_controllable():
                yield
            self.current_step = "exit"

    def select_switch(self):
        if self.game in ["POKEMON EMER", "POKEMON FIRE", "POKEMON LEAF"]:
            while not task_is_active("Task_HandleSelectionMenuInput"):
                if not self.subnavigator:
                    self.subnavigator = PokemonPartySubMenuNavigator("SHIFT").step()
                else:
                    yield from self.subnavigator
                    self.navigator = None
                    self.subnavigator = None
        else:
            while task_is_active("TASK_HANDLEPOPUPMENUINPUT"):
                if not self.subnavigator:
                    self.subnavigator = PokemonPartySubMenuNavigator(0).step()
                else:
                    yield from self.subnavigator
                    self.navigator = None
                    self.subnavigator = None

    def select_take_item(self):
        if self.game in ["POKEMON EMER", "POKEMON FIRE", "POKEMON LEAF"]:
            while get_party()[self.idx].held_item is not None:
                if not self.subnavigator:
                    self.subnavigator = PokemonPartySubMenuNavigator("TAKE_ITEM").step()
                else:
                    yield from self.subnavigator
                    self.navigator = None
                    self.subnavigator = None
        else:
            while task_is_active("SUB_808A060") or task_is_active("Task_PartyMenuPrintRun"):
                if not self.subnavigator:
                    self.subnavigator = PokemonPartySubMenuNavigator(1).step()
                else:
                    yield from self.subnavigator
                    self.navigator = None
                    self.subnavigator = None

    def select_give_item(self):
        if self.game in ["POKEMON EMER", "POKEMON FIRE", "POKEMON LEAF"]:
            while get_party()[self.idx].held_item is None:
                yield from PokemonPartySubMenuNavigator("GIVE_ITEM", self.item_to_give).step()
        else:
            while task_is_active("SUB_808A060"):
                yield from PokemonPartySubMenuNavigator(0).step()


class BattlePartyMenuNavigator(PokemonPartyMenuNavigator):
    def get_next_func(self):
        match self.current_step:
            case "None":
                self.current_step = "navigate_to_mon"
            case "navigate_to_mon":
                self.current_step = "select_mon"
            case "select_mon":
                self.current_step = "select_option"
            case "select_option":
                match self.mode:
                    case "take_item":
                        self.current_step = "select_take_item"
                    case "give_item":
                        self.current_step = "select_give_item"
                    case _:
                        self.current_step = "exit"
            case "navigate_to_lead":
                self.current_step = "confirm_lead"
            case "select_take_item" | "select_give_item" | "confirm_lead":
                self.current_step = "exit"

    def select_mon(self):
        while task_is_active("Task_HandleChooseMonInput") or task_is_active("HANDLEBATTLEPARTYMENU"):
            context.emulator.press_button("A")
            yield

    def select_option(self):
        if self.game in ["POKEMON EMER", "POKEMON FIRE", "POKEMON LEAF"]:
            while task_is_active("Task_HandleSelectionMenuInput"):
                yield from PokemonPartySubMenuNavigator(self.primary_option).step()
        else:
            while task_is_active("TASK_HANDLEPOPUPMENUINPUT"):
                yield from PokemonPartySubMenuNavigator(self.primary_option).step()


def get_items_available_for_pickup() -> list[str]:
    if context.rom.is_rs:
        return [
            "Super Potion",
            "Ultra Ball",
            "Full Restore",
            "Full Heal",
            "Nugget",
            "Revive",
            "Rare Candy",
            "Protein",
            "PP Up",
            "King’s Rock",
        ]
    elif context.rom.is_frlg:
        return [
            "Oran Berry",
            "Aspear Berry",
            "Cheri Berry",
            "Chesto Berry",
            "Pecha Berry",
            "Persim Berry",
            "Rawst Berry",
            "Nugget",
            "PP Up",
            "Rare Candy",
            "TM10",
            "Belue Berry",
            "Durin Berry",
            "Pamtre Berry",
            "Spelon Berry",
            "Watmel Berry",
        ]
    else:
        return [
            "Potion",
            "Antidote",
            "Super Potion",
            "Great Ball",
            "Repel",
            "Escape Rope",
            "X Attack",
            "Full Heal",
            "Ultra Ball",
            "Hyper Potion",
            "Nugget",
            "King’s Rock",
            "Rare Candy",
            "Full Restore",
            "Ether",
            "Protein",
            "Revive",
            "White Herb",
            "HP Up",
            "TM44",
            "Elixir",
            "Max Revive",
            "TM01",
            "PP Up",
            "Leftovers",
            "Max Elixir",
            "TM26",
        ]


def _item_name_matches(left: str, right: str) -> bool:
    """Compare ROM item names across the data file's punctuation variants."""

    return str(left).casefold().replace("’", "'") == str(right).casefold().replace("’", "'")


def take_held_items_from_multiple_party_pokemon(
    list_of_party_indices: Iterable[int], force_checking: bool = False, *, manual_on_failure: bool = True
) -> Generator[None, None, list[Item]]:
    # Check whether these Pokémon actually have a held item, and whether
    # there is space for it in the item bag.
    verified_list_of_party_indices = set()
    for party_index in list_of_party_indices:
        if len(get_party()) <= party_index:
            continue

        pokemon: PartyPokemon = get_party()[party_index]
        if (
            pokemon.is_valid
            and not pokemon.is_egg
            and (held_item := pokemon.held_item) is not None
            and get_item_bag().has_space_for(held_item)
        ):
            verified_list_of_party_indices.add(party_index)

    # Do nothing if none of the Pokémon qualify.
    if len(verified_list_of_party_indices) == 0 and not force_checking:
        return []

    # Open Party Menu
    start_menu = StartMenuNavigator("POKEMON", manual_on_failure=manual_on_failure)
    yield from start_menu.step()
    if start_menu.failed:
        # The menu would not open (a warp or a script took the avatar): with ``manual_on_failure=False`` this errand is simply abandoned. Close whatever
        # did open and report nothing retrieved; the caller counts the attempt and asks again later.
        for _ in range(60):
            if not parse_start_menu()["open"] and get_game_state() == GameState.OVERWORLD:
                break
            context.emulator.press_button("B")
            yield
        return []

    list_of_retrieved_items = []
    for party_index in sorted(verified_list_of_party_indices):
        # We already checked whether there was space in the item bag before, but
        # if we fetch items from multiple Pokémon it's possible that the last
        # remaining spot got used up by the Pokémon before. That's why we're
        # checking again. If there is no space left, we just skip silently.
        if not get_item_bag().has_space_for(get_party()[party_index].held_item):
            continue

        list_of_retrieved_items.append(get_party()[party_index].held_item)
        yield from PokemonPartyMenuNavigator(idx=party_index, mode="take_item").step()

    # Exit party menu
    yield from PartyMenuExit().step()
    yield

    return list_of_retrieved_items


class PartyMenuExit(BaseMenuNavigator):
    def __init__(self):
        super().__init__()
        self.counter = 0

    def get_next_func(self):
        match self.current_step:
            case "None":
                self.current_step = "exit_party_menu"
            case "exit_party_menu":
                self.current_step = "wait_for_start_menu"
            case "wait_for_start_menu":
                self.current_step = "exit_start_menu"
            case "exit_start_menu":
                self.current_step = "exit"

    def update_navigator(self):
        match self.current_step:
            case "exit_party_menu" | "exit_start_menu":
                self.navigator = self.exit_menu()
            case "wait_for_start_menu":
                self.navigator = self.wait_for_start_menu()

    def exit_menu(self):
        wait_counter = 0
        while get_game_state() != GameState.OVERWORLD or parse_start_menu()["open"]:
            if wait_counter >= 120:
                diagnostic_print(
                    lambda: (
                        "MENU_EXIT_FAILED: "
                        f"game_state={get_game_state().name!r} start_menu_open={parse_start_menu()['open']!r} "
                        f"tasks={[task.symbol for task in get_tasks() if task.symbol not in _IDLE_TASK_SYMBOLS]!r}"
                    ),
                    trace=False,
                )
                context.message = "Error closing menu, switching to manual mode..."
                context.set_manual_mode(enable_video_and_slow_down=False)
                return
            # A menu closes on a new B edge. A B that is held across frames is one edge, so a press the menu ignored (an animation, a prompt)
            # is never seen again: pulse it with a neutral frame between presses instead of holding it for the whole wait.
            if wait_counter % 6 == 0:
                context.emulator.press_button_fresh("B")
            wait_counter += 1
            yield

    def wait_for_start_menu(self):
        while get_game_state() == GameState.OVERWORLD and not parse_start_menu()["open"]:
            if self.counter > 60:
                context.message = "Error exiting to overworld, switching to manual mode..."
                context.set_manual_mode(enable_video_and_slow_down=False)
                return
            else:
                context.emulator.press_button("B")
                self.counter += 1
                yield


class MenuWrapper:
    def __init__(self, menu_handler: BaseMenuNavigator):
        self.menu_handler = menu_handler.step()

    def step(self):
        yield from self.menu_handler


def should_check_for_pickup():
    # Held-item maintenance also handles incidental items on caught wild
    # Pokémon and on ordinary party members.  It is independent of the
    # optional Pickup feature flag.
    if party_held_items_needing_removal(get_party()):
        return True
    if not context.config.battle.pickup:
        return False

    items_available_for_pickup = get_items_available_for_pickup()
    if not any(
        [
            pokemon.ability.name == "Pickup"
            and not pokemon.is_egg
            and (
                (held_item := pokemon.held_item) is None
                or any(_item_name_matches(held_item.name, name) for name in items_available_for_pickup)
            )
            for pokemon in get_party()
        ]
    ):
        return False

    if context.config.cheats.faster_pickup:
        pokemon_with_items_to_pick_up = 0
        for pokemon in get_party():
            if (
                pokemon.ability.name == "Pickup"
                and not pokemon.is_egg
                and pokemon.held_item is not None
                and any(_item_name_matches(pokemon.held_item.name, name) for name in items_available_for_pickup)
            ):
                pokemon_with_items_to_pick_up += 1
        if pokemon_with_items_to_pick_up >= context.config.battle.pickup_threshold:
            return True
    else:
        return get_game_stat(GameStat.TOTAL_BATTLES) % context.config.battle.pickup_check_frequency == 0


@debug.track
def use_field_move(move_name: str):
    assert_has_pokemon_with_any_move([move_name], f"No Pokémon with move {move_name} in party.")
    move_name_upper = move_name.upper()
    # badge checks
    if context.rom.is_rse:
        match move_name_upper:
            case "CUT":
                if not get_event_flag("BADGE01_GET"):
                    raise BotModeError("You do not have the Stone Badge to use Cut outside of battle.")
            case "FLASH":
                if not get_event_flag("BADGE02_GET"):
                    raise BotModeError("You do not have the Knuckle Badge to use Flash outside of battle.")
            case "ROCK SMASH":
                if not get_event_flag("BADGE03_GET"):
                    raise BotModeError("You do not have the Dynamo Badge to use Rock Smash outside of battle.")
            case "STRENGTH":
                if not get_event_flag("BADGE04_GET"):
                    raise BotModeError("You do not have the Heat Badge to use Strength outside of battle.")
            case "SURF":
                if not get_event_flag("BADGE05_GET"):
                    raise BotModeError("You do not have the Balance Badge to use Surf outside of battle.")
            case "FLY":
                if not get_event_flag("BADGE06_GET"):
                    raise BotModeError("You do not have the Feather Badge to use Fly outside of battle.")
            case "DIVE":
                if not get_event_flag("BADGE07_GET"):
                    raise BotModeError("You do not have the Mind Badge to use Dive outside of battle.")
            case "WATERFALL":
                if not get_event_flag("BADGE08_GET"):
                    raise BotModeError("You do not have the Rain Badge to use Waterfall outside of battle.")

    if context.rom.is_frlg:
        match move_name_upper:
            case "FLASH":
                if not get_event_flag("BADGE01_GET"):
                    raise BotModeError("You do not have the Boulder Badge to use Flash outside of battle.")
            case "CUT":
                if not get_event_flag("BADGE02_GET"):
                    raise BotModeError("You do not have the Cascade Badge to use Cut outside of battle.")
            case "FLY":
                if not get_event_flag("BADGE03_GET"):
                    raise BotModeError("You do not have the Thunder Badge to use Fly outside of battle.")
            case "STRENGTH":
                if not get_event_flag("BADGE04_GET"):
                    raise BotModeError("You do not have the Rainbow Badge to use Strength outside of battle.")
            case "SURF":
                if not get_event_flag("BADGE05_GET"):
                    raise BotModeError("You do not have the Soul Badge to use Surf outside of battle.")
            case "ROCK SMASH":
                if not get_event_flag("BADGE06_GET"):
                    raise BotModeError("You do not have the Marsh Badge to use Rock Smash outside of battle.")
            case "WATERFALL":
                if not get_event_flag("BADGE07_GET"):
                    raise BotModeError("You do not have the Volcano Badge to use Waterfall outside of battle.")

    yield from StartMenuNavigator("POKEMON").step()

    # find Pokémon with desired HM move
    move_wanted = get_move_by_name(move_name)
    move_pokemon = get_party().first_pokemon_with_move(move_wanted)

    cursor = None
    if context.rom.is_emerald:
        cursor = CursorOptionEmerald
    elif context.rom.is_rs:
        cursor = CursorOptionRS
    elif context.rom.is_frlg:
        cursor = CursorOptionFRLG

    match move_name_upper:
        case "CUT":
            yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.CUT).step()
        case "FLY":
            yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.FLY).step()
        case "SURF":
            yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.SURF).step()
        case "STRENGTH":
            yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.STRENGTH).step()
        case "FLASH":
            yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.FLASH).step()
        case "ROCK SMASH":
            yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.ROCK_SMASH).step()
        case "WATERFALL":
            yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.WATERFALL).step()
        case "DIVE":
            if context.rom.is_frlg:
                raise BotModeError("Diving is not possible on FR/LG.")
            else:
                yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.DIVE).step()
        case "TELEPORT":
            yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.TELEPORT).step()
        case "DIG":
            yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.DIG).step()
        case "SECRET POWER":
            if context.rom.is_frlg:
                raise BotModeError("There is no Secret Power on FR/LG.")
            else:
                yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.SECRET_POWER).step()
        case "MILK DRINK":
            yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.MILK_DRINK).step()
        case "SOFTBOILED":
            yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.SOFTBOILED).step()
        case "SWEET SCENT":
            yield from PokemonPartyMenuNavigator(move_pokemon.index, "", cursor.SWEET_SCENT).step()
        case _:
            raise BotModeError("Invalid HM move name.")
    return


class RotatePokemon(BaseMenuNavigator):
    def __init__(self, first_party_index: int, second_party_index: int = 0):
        super().__init__()
        self.party = get_party()
        self.completed = False
        self.failure: MenuRotationFailure | None = None
        self.last_input: str | None = None
        self._diagnostic_phase: str | None = None

        if first_party_index >= len(self.party):
            raise RuntimeError(
                f"Cannot rotate Pokémon #{first_party_index} because the party only has {len(self.party)} Pokémon."
            )

        if second_party_index >= len(self.party):
            raise RuntimeError(
                f"Cannot rotate Pokémon #{second_party_index} because the party only has {len(self.party)} Pokémon."
            )

        if first_party_index == second_party_index:
            raise RuntimeError(f"Cannot rotate Pokémon #{first_party_index} with itself.")

        self._first_party_index = first_party_index
        self._second_party_index = second_party_index

    def _record_input(self, button: str) -> None:
        self.last_input = button
        context.emulator.press_button(button)

    def _diagnostic_state(self) -> tuple[object, tuple[str, ...], object]:
        try:
            game_state = get_game_state()
        except (AttributeError, RuntimeError, TypeError, ValueError):
            game_state = None
        try:
            tasks = tuple(task.symbol for task in (get_tasks() or ()))
        except (AttributeError, RuntimeError, TypeError, ValueError, KeyError):
            tasks = ()
        if game_state is GameState.PARTY_MENU:
            try:
                cursor = get_party_menu_cursor_pos(len(self.party))
            except (AttributeError, RuntimeError, TypeError, ValueError, KeyError):
                cursor = None
        else:
            cursor = None
        return game_state, tasks, cursor

    def _trace_phase(self, phase: str, event: str = "enter", *, detail: str | None = None) -> None:
        self._diagnostic_phase = phase
        diagnostic_state = self._diagnostic_state()
        diagnostic_print(
            lambda: (
                "MENU_ROTATION_PHASE: "
                f"event={event!r} phase={phase!r} "
                f"game_state={diagnostic_state[0]!r} tasks={diagnostic_state[1]!r} "
                f"cursor={diagnostic_state[2]!r} last_input={self.last_input!r} "
                f"target={self._first_party_index!r} replacement={self._second_party_index!r} "
                f"detail={detail!r}"
            ),
            trace=True,
            prefix="MENU_ROTATION_PHASE",
        )

    def _fail(self, phase: str, reason: str) -> None:
        self.failure = MenuRotationFailure(phase, reason)
        self.current_step = "exit"
        self._trace_phase(phase, "failure", detail=reason)

    def _bounded_subnavigator(self, phase: str, navigator, timeout: int):
        """Run one nested menu navigator with a frame bound and phase telemetry."""

        self._trace_phase(phase)
        for elapsed in range(timeout):
            try:
                next(navigator)
            except StopIteration as result:
                if result.value is False:
                    self._fail(phase, "nested navigator reported failure")
                    return False
                if getattr(context, "bot_mode", None) == "Manual":
                    self._fail(phase, "nested navigator switched to manual mode")
                    return False
                self._trace_phase(phase, "complete", detail=f"elapsed_frames={elapsed!r}")
                return True
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError, KeyError) as error:
                self._fail(phase, f"{type(error).__name__}: {error}")
                return False
            if getattr(context, "bot_mode", None) == "Manual":
                self._fail(phase, "nested navigator switched to manual mode")
                return False
            yield
        self._fail(phase, f"timeout_frames={timeout!r}")
        return False

    def step(self):
        """Rotate a field lead through bounded, observable menu phases."""

        phases = (
            (
                "open_party_menu",
                StartMenuNavigator("POKEMON").step(),
                _ROTATE_PHASE_TIMEOUT,
            ),
            (
                "select_first_pokemon",
                PokemonPartyMenuNavigator(idx=self._first_party_index, mode="select_switch").step(),
                _ROTATE_PHASE_TIMEOUT,
            ),
            ("select_second_pokemon", self.select_replacement(), _ROTATE_PHASE_TIMEOUT),
            ("exit_to_overworld", self.exit_to_overworld(), _ROTATE_EXIT_TIMEOUT),
        )
        for phase, navigator, timeout in phases:
            self.current_step = phase
            succeeded = yield from self._bounded_subnavigator(phase, navigator, timeout)
            if not succeeded:
                return
        self.completed = True
        self._trace_phase("complete", "success")

    def get_next_func(self):
        match self.current_step:
            case "None":
                match self._first_party_index:
                    case None:
                        self.current_step = "exit"
                    case _:
                        self.current_step = "open_party_menu"
            case "open_party_menu":
                self.current_step = "select_first_pokemon"
            case "select_first_pokemon":
                self.current_step = "select_second_pokemon"
            case "select_second_pokemon":
                self.current_step = "exit_to_overworld"
            case "exit_to_overworld":
                self.current_step = "exit"

    def update_navigator(self):
        match self.current_step:
            case "open_party_menu":
                self.navigator = StartMenuNavigator("POKEMON").step()
            case "select_first_pokemon":
                self.navigator = PokemonPartyMenuNavigator(idx=self._first_party_index, mode="select_switch").step()
            case "select_second_pokemon":
                self.navigator = self.select_replacement()
            case "exit_to_overworld":
                self.navigator = self.exit_to_overworld()

    def select_replacement(self):
        for _ in range(_ROTATE_PHASE_TIMEOUT):
            cursor = get_party_menu_cursor_pos(len(self.party))["slot_id_2"]
            if cursor == self._second_party_index:
                break
            self._record_input("Up" if cursor > self._second_party_index else "Down")
            yield
        else:
            self._fail("select_second_pokemon", "replacement cursor did not reach target")
            return False

        for _ in range(_ROTATE_PHASE_TIMEOUT):
            if task_is_active("Task_SlideSelectedSlotsOnscreen") or task_is_active("sub_806D198"):
                break
            self._record_input("A")
            yield
        else:
            self._fail("select_second_pokemon", "replacement confirmation did not start")
            return False

        for _ in range(_ROTATE_PHASE_TIMEOUT):
            if not task_is_active("Task_SlideSelectedSlotsOnscreen") and not task_is_active("sub_806D198"):
                return True
            yield
        self._fail("select_second_pokemon", "replacement animation did not finish")
        return False

    def exit_to_overworld(self):
        """Close the party menu and the Start menu it was opened from.

        Emerald's field-party callback is ``CB2_ReturnToFieldWithOpenMenu``;
        after the party menu closes, the ROM briefly returns to the field and
        then creates ``Task_ShowStartMenu``.  Do not treat that brief gap as a
        completed rotation or the controller will resume while the Start menu
        is still opening.  Also use a fresh B pulse for each menu boundary:
        the party-close B and the Start-menu-close B are separated by the
        callback gap, but a normal ``press_button`` would otherwise be
        suppressed as a held input.
        """

        # The task names and callback timing used below are Emerald-specific.
        # Retain the established cross-game cleanup sequence for the other
        # supported Gen 3 titles.
        if not getattr(getattr(context, "rom", None), "is_emerald", True):
            yield from PartyMenuExit().step()
            return getattr(context, "bot_mode", None) != "Manual"

        party_input_task = "Task_HandleChooseMonInput"
        start_menu_task = "Task_ShowStartMenu"
        phase = "close_party"
        wait_counter = 0
        last_phase = None

        def press_fresh_b():
            press_button_fresh = getattr(context.emulator, "press_button_fresh", None)
            if callable(press_button_fresh):
                press_button_fresh("B")
            else:
                context.emulator.press_button("B")

        while phase != "done":
            if wait_counter >= 180:
                diagnostic_print(
                    lambda: (
                        "BATTLE_POST_ROTATION_MENU: " f"completed=False phase={phase!r} elapsed_frames={wait_counter!r}"
                    ),
                    trace=True,
                )
                self._fail(phase, "menu cleanup timeout")
                return False
            wait_counter += 1

            if phase != last_phase:
                diagnostic_print(
                    lambda: ("BATTLE_POST_ROTATION_MENU: " f"phase={phase!r} elapsed_frames={wait_counter!r}"),
                    trace=True,
                )
                last_phase = phase

            if phase == "close_party":
                # Emerald can leave the switch animation in the party input
                # task for a frame before accepting B. Retry only at this
                # boundary, using fresh edges so a rejected/held B cannot
                # strand the navigator.
                if task_is_active(party_input_task):
                    press_fresh_b()
                    self.last_input = "B"
                else:
                    phase = "wait_for_start_menu"
                yield
            elif phase == "wait_for_start_menu":
                # Do not press B through Emerald's party-close callback and
                # fade. A held B there can be lost before the reopened Start
                # menu installs its input task.
                if task_is_active(start_menu_task):
                    phase = "close_start_menu"
                else:
                    # Force the state read while waiting. Besides being a
                    # useful synchronization point, this keeps test and
                    # emulator-backed state caches advancing through the
                    # callback boundary.
                    get_game_state()
                yield
            elif phase == "close_start_menu":
                if task_is_active(start_menu_task):
                    press_fresh_b()
                    self.last_input = "B"
                elif get_game_state() == GameState.OVERWORLD and not parse_start_menu()["open"]:
                    return True
                yield
