from dataclasses import dataclass
from enum import Enum, auto
from typing import Generator

from modules.context import context
from modules.game_symbols import native_symbol
from modules.debug import debug
from modules.game import decode_string
from modules.items import Item, get_item_storage, get_item_bag
from modules.memory import (
    get_game_state,
    get_game_state_symbol,
    read_symbol,
    GameState,
    unpack_uint32,
    unpack_uint16,
)
from modules.menuing import get_scroll_direction, is_fade_active, scroll_to_item_slot
from modules.modes import BotModeError
from modules.modes.util import (
    wait_until_task_is_active,
    wait_until_task_is_not_active,
    wait_for_n_frames,
    wait_for_no_script_to_run,
    wait_for_player_avatar_to_be_controllable,
    wait_until_script_is_active,
    wait_for_fade_to_finish,
)
from modules.player import get_player_avatar, player_avatar_is_controllable
from modules.pokemon import Pokemon
from modules.pokemon_party import get_party, get_party_size
from modules.pokemon_storage import get_pokemon_storage
from modules.tasks import get_task, get_global_script_context, task_is_active


class PCStorageSection(Enum):
    WithdrawPokemon = auto()
    DepositPokemon = auto()
    MovePokemon = auto()
    SelectBox = auto()
    MoveItems = auto()
    WithdrawItem = auto()
    DepositItem = auto()
    TossItem = auto()


class PCStorageActionType(Enum):
    Withdraw = auto()
    Deposit = auto()
    Select = auto()
    Toss = auto()
    ReleaseFromParty = auto()
    ReleaseFromBox = auto()


class PCAction:
    def __init__(
        self,
        section: PCStorageSection,
        action: PCStorageActionType,
        pokemon: Pokemon | None = None,
        target_box: int | None = None,
        item: Item | None = None,
        quantity: int | None = None,
    ):
        self.section = section
        self.action = action
        self.pokemon = pokemon
        self.target_box = target_box
        self.item = item
        self.quantity = quantity

    @classmethod
    def withdraw_pokemon_from_box(cls, pokemon: Pokemon) -> "PCAction":
        return cls(PCStorageSection.WithdrawPokemon, PCStorageActionType.Withdraw, pokemon)

    @classmethod
    def deposit_pokemon_to_box(cls, pokemon: Pokemon, target_box: int | None = None) -> "PCAction":
        return cls(
            PCStorageSection.DepositPokemon,
            PCStorageActionType.Deposit,
            pokemon,
            target_box,
        )

    @classmethod
    def select_active_box(cls, box_index: int) -> "PCAction":
        return cls(
            PCStorageSection.SelectBox,
            PCStorageActionType.Select,
            target_box=box_index,
        )

    @classmethod
    def release_pokemon_from_party(cls, pokemon: Pokemon) -> "PCAction":
        return cls(
            PCStorageSection.DepositPokemon,
            PCStorageActionType.ReleaseFromParty,
            pokemon,
        )

    @classmethod
    def release_pokemon_from_box(cls, pokemon: Pokemon) -> "PCAction":
        return cls(PCStorageSection.MovePokemon, PCStorageActionType.ReleaseFromBox, pokemon)

    @classmethod
    def withdraw_item(cls, item: Item, quantity: int) -> "PCAction":
        return cls(
            PCStorageSection.WithdrawItem,
            PCStorageActionType.Withdraw,
            item=item,
            quantity=quantity,
        )

    @classmethod
    def deposit_item(cls, item: Item, quantity: int) -> "PCAction":
        return cls(
            PCStorageSection.DepositItem,
            PCStorageActionType.Deposit,
            item=item,
            quantity=quantity,
        )

    @classmethod
    def toss_item(cls, item: Item, quantity: int) -> "PCAction":
        return cls(
            PCStorageSection.TossItem,
            PCStorageActionType.Toss,
            item=item,
            quantity=quantity,
        )


@dataclass
class MenuCursor:
    cursor_position: int
    cursor_range: tuple[int, int]


def _get_menu_cursor() -> MenuCursor:
    symbol_name = "gMenu" if context.rom.is_rs else "sMenu"
    data = read_symbol(symbol_name)
    return MenuCursor(data[2], (data[3], data[4]))


def _get_item_storage_menu_cursor_position() -> int:
    if context.rom.is_emerald:
        data = read_symbol("gPlayerPCItemPageInfo")
        return unpack_uint16(data[0:2]) + unpack_uint16(data[2:4])
    elif context.rom.is_rs:
        task = get_task("ItemStorage_ProcessInput")
        return task.data_value(0) + task.data_value(1)
    else:
        data = read_symbol("sListMenuState")
        return unpack_uint16(data[4:6]) + unpack_uint16(data[6:8])


def _get_item_withdraw_quantity_cursor_position() -> int:
    task = get_task(_get_select_item_withdraw_quantity_task_name())
    if context.rom.is_emerald:
        return task.data_value(2)
    elif context.rom.is_rs:
        return task.data_value(3)
    else:
        return task.data_value(8)


def _get_storage_menu() -> list[tuple[int, str]]:
    if context.rom.is_rs:
        storage_symbol = "gPokemonStorageSystemPtr"
        offset = 0x1180
    elif context.rom.is_frlg:
        storage_symbol = "gStorage"
        offset = 0xC70
    else:
        storage_symbol = "sStorage"
        offset = 0xC74
    ptr = unpack_uint32(read_symbol(storage_symbol))
    if ptr == 0:
        return []
    data = context.emulator.read_bytes(ptr + offset, length=0x39)
    menu_length = min(7, data[0x38])
    result = []
    for index in range(menu_length):
        text_ptr = unpack_uint32(data[index * 8 : index * 8 + 4])
        if text_ptr >> 24 != 0x08:
            return []
        text_id = unpack_uint32(data[index * 8 + 4 : index * 8 + 8])
        result.append((text_id, decode_string(context.emulator.read_bytes(text_ptr, length=16))))
    return result


@dataclass
class StorageState:
    # 0 = ready for input
    state: int
    active_box: int
    selected_target_box: int
    # 0 = within the box slots area; 2 = box selection widget, 3 = party/close button
    cursor_area: int
    cursor_position: int


def _get_storage_state() -> StorageState:
    if context.rom.is_rs:
        storage_symbol = "gPokemonStorageSystemPtr"
    elif context.rom.is_frlg:
        storage_symbol = "gStorage"
    else:
        storage_symbol = "sStorage"
    ptr = unpack_uint32(read_symbol(storage_symbol))
    if ptr == 0:
        return StorageState(0, 0, 0, 0, 0)
    else:
        if context.rom.is_rs:
            state = context.emulator.read_bytes(ptr + 4, length=1)[0]
            active_box = read_symbol("gPokemonStorage", size=1)[0]
            # The box the "deposit to which box" chooser highlights: it goes 0, 1, 2 on successive Right presses (found by diffing the storage
            # struct on a Ruby ROM). It was a constant 0 here, so depositing into any other box looped forever.
            selected_target_box = context.emulator.read_bytes(ptr + 0x25AC, length=1)[0]
        else:
            state = context.emulator.read_bytes(ptr, length=1)[0]
            active_box = context.emulator.read_bytes(ptr + 0x6FA, length=1)[0]
            if context.rom.is_rs:
                selected_target_box = context.emulator.read_bytes(ptr + 0x25AC, length=1)[0]
            elif context.rom.is_emerald:
                selected_target_box = context.emulator.read_bytes(ptr + 0x20A0, length=1)[0]
            else:
                selected_target_box = context.emulator.read_bytes(ptr + 0x209C, length=1)[0]

        return StorageState(
            state=state,
            active_box=active_box,
            selected_target_box=selected_target_box,
            cursor_area=read_symbol("sCursorArea" if not context.rom.is_rs else "sBoxCursorArea")[0],
            cursor_position=read_symbol("sCursorPosition" if not context.rom.is_rs else "sBoxCursorPosition")[0],
        )


_POKEMON_STORAGE_TRANSITION_TIMEOUT = 180


def _get_storage_task_name() -> str:
    return "Task_PokemonStorageSystem" if context.rom.is_rs else "Task_PCMainMenu"


def _get_pc_main_menu_script_name() -> str:
    return "EventScript_PCMainMenu"


def _get_multi_choice_input_task_name() -> str:
    return "Task_MultichoiceMenu_HandleInput" if context.rom.is_frlg else "Task_HandleMultichoiceInput"


def _get_item_storage_menu_task_name() -> str:
    return "Task_TopMenu_ItemStorageSubmenu_HandleInput" if context.rom.is_frlg else "ItemStorageMenuProcessInput"


def _get_choose_item_quantity_task_name() -> str:
    if context.rom.is_frlg:
        return "Task_SelectQuantityToDeposit"
    elif context.rom.is_rs:
        return "sub_80A6BE0"
    else:
        return "Task_ChooseHowManyToDeposit"


def _get_item_withdraw_menu_task_name() -> str:
    return "Task_ItemPcMain" if context.rom.is_frlg else "ItemStorage_ProcessInput"


def _get_select_item_withdraw_quantity_task_name() -> str:
    return "Task_ItemPcHandleWithdrawMultiple" if context.rom.is_frlg else "ItemStorage_HandleQuantityRolling"


def _get_bag_menu_task_name() -> str:
    return native_symbol("Task_BagMenu_HandleInput")


@debug.track
def _open_pc_menu(button_to_press: str = "A") -> Generator:
    yield from wait_until_script_is_active(_get_pc_main_menu_script_name(), button_to_press)
    yield from wait_until_task_is_active(_get_multi_choice_input_task_name())
    yield


@debug.track
def _open_pokemon_storage_menu(menu_index: int) -> Generator:
    storage_task_name = _get_storage_task_name()

    # If we're in the item menu -> close until we're back at the main menu
    if get_global_script_context().is_active and "EventScript_AccessPlayersPC" in get_global_script_context().stack:
        yield from _open_pc_menu("B")

    # If we're in the main menu: open storage menu
    if get_global_script_context().is_active and _get_pc_main_menu_script_name() in get_global_script_context().stack:
        while _get_menu_cursor().cursor_position > 0:
            context.emulator.press_button("Up")
            yield
            yield
        yield from wait_until_task_is_active(storage_task_name, "A")
    # The event script may have finished by the time the PC task is observed.
    # Task_PCMainMenu is the usable boundary for the Pokémon section menu, so
    # continue from it even when the script stack is inactive.
    for elapsed in range(_POKEMON_STORAGE_TRANSITION_TIMEOUT):
        storage_task = get_task(storage_task_name)
        task_ready = storage_task is not None and storage_task.data_value(0) == 2
        if task_ready:
            break
        yield
    else:
        raise BotModeError(
            "Pokémon storage main menu was not ready before PC actions "
            f"(waited {_POKEMON_STORAGE_TRANSITION_TIMEOUT} frames; "
            f"game_state={get_game_state()!r}; callback={get_game_state_symbol()!r}; "
            f"task={storage_task_name!r})."
        )

    # Select the correct section
    while get_task(storage_task_name).data_value(1) != menu_index:
        context.emulator.press_button("Down" if get_task(storage_task_name).data_value(1) < menu_index else "Up")
        yield
    if context.rom.is_rs:
        while get_game_state_symbol() != "SUB_8096B38":
            context.emulator.press_button("A")
            yield
        yield from wait_for_n_frames(15)
    else:
        yield from wait_until_task_is_active("Task_PokeStorageMain", "A")

        # Task_PokeStorageMain can become active one or more frames before
        # callback2 publishes POKE_STORAGE. Require either that callback or a
        # decoded storage menu before performing PC actions. This check must
        # happen after selecting the requested Pokémon section: Task_PCMainMenu
        # is the section menu, not the storage grid itself.
        storage_input_task_name = "Task_PokeStorageMain"
        for elapsed in range(_POKEMON_STORAGE_TRANSITION_TIMEOUT):
            game_state = get_game_state()
            storage_task = get_task(storage_input_task_name)
            task_ready = storage_task is not None
            try:
                storage_menu_visible = bool(_get_storage_menu())
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
                storage_menu_visible = False
            if task_ready and (game_state is GameState.POKE_STORAGE or storage_menu_visible):
                break
            yield
        else:
            raise BotModeError(
                "Pokémon storage menu was not observed before PC actions "
                f"(waited {_POKEMON_STORAGE_TRANSITION_TIMEOUT} frames; "
                f"game_state={get_game_state()!r}; callback={get_game_state_symbol()!r}; "
                f"task={storage_input_task_name!r}; storage_menu_visible={storage_menu_visible!r})."
            )


@debug.track
def _open_item_storage_menu(menu_index: int) -> Generator:
    # If we're in the Pokémon storage menu -> close until we're back at the main menu
    if (
        get_global_script_context().is_active
        and "EventScript_AccessPokemonStorage" in get_global_script_context().stack
    ):
        yield from _open_pc_menu("B")

    # If we're in the main menu: open item menu
    if get_global_script_context().is_active and _get_pc_main_menu_script_name() in get_global_script_context().stack:
        while _get_menu_cursor().cursor_position != 1:
            context.emulator.press_button("Down" if _get_menu_cursor().cursor_position < 1 else "Up")
            yield
            yield
        yield from wait_until_task_is_active(_get_item_storage_menu_task_name(), "A")
        yield

    # Select the correct section
    while _get_menu_cursor().cursor_position != menu_index:
        context.emulator.press_button("Down" if _get_menu_cursor().cursor_position < menu_index else "Up")
        yield

    while True:
        if task_is_active(_get_item_withdraw_menu_task_name()):
            yield
            break

        if task_is_active(_get_bag_menu_task_name()):
            while not is_fade_active():
                yield
            yield from wait_for_fade_to_finish()
            break

        context.emulator.press_button("A")
        yield


@debug.track
def _back_to_pokemon_storage_menu() -> Generator:
    yield from wait_until_task_is_active(_get_storage_task_name(), "B")
    while get_task(_get_storage_task_name()).data_value(0) != 2:
        yield


@debug.track
def _back_to_item_storage_menu() -> Generator:
    yield from wait_until_task_is_active(_get_item_storage_menu_task_name(), "B")
    yield


@debug.track
def _close_pc_menu() -> Generator:
    while get_game_state() is not GameState.OVERWORLD:
        context.emulator.press_button("B")
        yield


@debug.track
def _select_box(box_index: int) -> Generator:
    state = _get_storage_state()
    if state.active_box != box_index:
        # Navigate to the box slider
        direction = "Up" if state.cursor_area != 0 or state.cursor_position < 18 else "Down"
        while _get_storage_state().cursor_area != 2:
            context.emulator.press_button(direction)
            yield

        # Select the correct box
        direction = get_scroll_direction(_get_storage_state().active_box, box_index, total_items=14, horizontal=True)
        while _get_storage_state().active_box != box_index:
            context.emulator.press_button(direction)
            yield

        # Wait for state to be 0 (ready)
        while _get_storage_state().state != 0:
            yield


@debug.track
def _select_box_slot(slot_index: int) -> Generator:
    state = _get_storage_state()
    if state.cursor_area != 0 or state.cursor_position != slot_index:
        row = 2 + slot_index // 6
        column = slot_index % 6

        # Navigate to the correct row
        if state.cursor_area == 0:
            current_row = 2 + state.cursor_position // 6
        elif state.cursor_area == 2:
            current_row = 1
        else:
            current_row = 0

        direction = get_scroll_direction(current_row, row, total_items=7)
        while (state := _get_storage_state()).cursor_area != 0 or 2 + state.cursor_position // 6 != row:
            context.emulator.press_button(direction)
            yield

        # Navigate to the correct column
        current_column = _get_storage_state().cursor_position % 6
        direction = get_scroll_direction(current_column, column, total_items=6, horizontal=True)
        while (state := _get_storage_state()).cursor_area != 0 or state.cursor_position % 6 != column:
            context.emulator.press_button(direction)
            yield

        # Wait for state to be 0 (ready)
        while _get_storage_state().state != 0:
            yield


def _wait_for_storage_ready() -> Generator:
    """Wait until the storage screen is idle (state 0) after the cursor moved.

    The box navigation helpers already do this. On Ruby/Sapphire the state byte is 1 while the cursor is still animating to its new slot, and 1 is also the
    value that later means "the slot menu is open", so a loop that presses A until the state is 1 skips the press when the cursor has just arrived, reads an
    empty menu, and fails with ``Option `STORE` is not available`` (supervised run 121421: the shroomish's deposit, the PC left open). Idle first, then A.
    """

    for _ in range(_POKEMON_STORAGE_TRANSITION_TIMEOUT):
        if _get_storage_state().state == 0:
            return
        yield
    raise BotModeError("The PC storage screen did not become ready after the cursor moved.")


# On Ruby/Sapphire the box chooser's highlighted box is the byte at storage struct + 0x25AC: a box index (0 to 13) while the chooser is up and 34 while it is not
# (found by pressing DEPOSIT on a Ruby ROM and diffing). Anything above 13 means the chooser is not open.
_RS_BOX_CHOOSER_MAX_INDEX = 13


def _confirm_deposit_option_rs() -> Generator:
    """Press A on the highlighted DEPOSIT option and wait until the box chooser is up (Ruby/Sapphire).

    The slot menu ignores input for its first frames (an A one or two frames after it opened did nothing, and the loop then pressed the chooser's direction
    keys at the menu), so settle first, press, give the screen time, and check the chooser's box index instead of assuming the press landed.
    """

    for _ in range(8):
        yield from wait_for_n_frames(12)
        context.emulator.press_button("A")
        yield from wait_for_n_frames(12)
        if _get_storage_state().selected_target_box <= _RS_BOX_CHOOSER_MAX_INDEX:
            return
    raise BotModeError("The PC box chooser did not open after confirming the deposit option.")


_PC_ABANDON_FRAMES = 1200


def _abandon_pc_screens() -> Generator:
    """After a failed PC action, press B until the PC screens are closed and the player can walk again (bounded; never raises).

    The caller's failure handling replans from the overworld; a box screen left open leaves the avatar uncontrollable and the campaign waits behind it.
    """

    for _ in range(_PC_ABANDON_FRAMES):
        try:
            done = player_avatar_is_controllable() and not get_global_script_context().is_active
        except Exception:  # an unreadable state is not "done"; keep closing
            done = False
        if done:
            return
        context.emulator.press_button("B")
        yield
        yield


@debug.track
def _select_menu_option(option_to_select: str) -> Generator:
    menu_option_map = [
        "CANCEL",
        "STORE",
        "WITHDRAW",
        "MOVE",
        "SHIFT",
        "PLACE",
        "SUMMARY",
        "RELEASE",
        "MARK",
        # more in `pokemon_storage_system.c`
    ]
    if option_to_select not in menu_option_map:
        raise BotModeError(f"Value `{option_to_select}` is not a known option.")

    available_options = _get_storage_menu()
    target_index = None
    for option_index, option in enumerate(available_options):
        if option[0] == menu_option_map.index(option_to_select):
            target_index = option_index
    if target_index is None:
        raise BotModeError(f"Option `{option_to_select}` is not available in this menu.")

    current_index = _get_menu_cursor().cursor_position
    if current_index != target_index:
        direction = get_scroll_direction(current_index, target_index, len(available_options))
        while _get_menu_cursor().cursor_position != target_index:
            context.emulator.press_button(direction)
            yield
            yield


@debug.track
def _do_withdraw_actions(actions: list[PCAction]) -> Generator:
    yield from _open_pokemon_storage_menu(0)
    for action in actions:
        if action.action is PCStorageActionType.Withdraw:
            if get_party_size() == 6:
                raise BotModeError("Cannot withdraw any Pokémon because the party already contains 6 Pokémon.")
            box, slot = get_pokemon_storage().get_slot_for_pokemon(action.pokemon)

            yield from _select_box(box)
            yield from _select_box_slot(slot)
            while _get_storage_state().state != (2 if not context.rom.is_rs else 1):
                context.emulator.press_button("A")
                yield
            yield from _select_menu_option("WITHDRAW")
            while _get_storage_state().state != 4:
                context.emulator.press_button("A")
                yield
            while _get_storage_state().state != 0 or _get_storage_state().cursor_area != 0:
                yield
            yield

    yield from _back_to_pokemon_storage_menu()


def _validate_party_deposit(party, pokemon: Pokemon) -> None:
    """Reject party deposits that would leave no usable party member."""
    if len(party) == 1:
        raise BotModeError("Cannot deposit that Pokémon because it's the only one in the party.")
    if len(party.non_eggs) == 1:
        raise BotModeError("Cannot deposit that Pokémon because only eggs would remain in the party.")
    living = party.non_fainted_pokemon
    if len(living) == 1 and any(member is pokemon for member in living):
        raise BotModeError("Cannot deposit that Pokémon because it is the only living Pokémon in the party.")


@debug.track
def _do_deposit_actions(actions: list[PCAction]) -> Generator:
    yield from _open_pokemon_storage_menu(1)
    for action in actions:
        if action.action is PCStorageActionType.Deposit:
            party = get_party()
            _validate_party_deposit(party, action.pokemon)
            target_box = action.target_box
            if target_box is None:
                index = 0
                for box in get_pokemon_storage().boxes:
                    if box.first_empty_slot_index is not None:
                        target_box = index
                        break
                    else:
                        index += 1
            if target_box is None:
                raise BotModeError("Cannot deposit that Pokémon because all boxes are full.")

            target_index = party.get_index_for_pokemon(action.pokemon)
            direction = get_scroll_direction(_get_storage_state().cursor_position, target_index, total_items=7)
            while _get_storage_state().cursor_position != target_index:
                context.emulator.press_button(direction)
                yield
            yield from _wait_for_storage_ready()
            while _get_storage_state().state != (2 if not context.rom.is_rs else 1):
                context.emulator.press_button("A")
                yield
            yield from _select_menu_option("STORE")
            if context.rom.is_rs:
                yield from _confirm_deposit_option_rs()
            while _get_storage_state().state != 1:
                context.emulator.press_button("A")
                yield
            direction = get_scroll_direction(
                _get_storage_state().selected_target_box,
                target_box,
                total_items=14,
                horizontal=True,
            )
            while _get_storage_state().selected_target_box != target_box:
                context.emulator.press_button(direction)
                yield
                yield
                if context.rom.is_rs:
                    yield
            while _get_storage_state().state != 3:
                context.emulator.press_button("A")
                yield
            while _get_storage_state().state != 0:
                yield
            yield

        if action.action is PCStorageActionType.ReleaseFromParty:
            party = get_party()
            if len(party) == 1:
                raise BotModeError("Cannot release that Pokémon because it's the only one in the party.")
            if len(party.non_eggs) == 1:
                raise BotModeError("Cannot release that Pokémon because only eggs would remain in the party.")
            if len(party.non_fainted_pokemon) == 1:
                raise BotModeError(
                    "Cannot release that Pokémon because only fainted Pokémon would remain in the party."
                )
            target_index = party.get_index_for_pokemon(action.pokemon)

            if context.rom.is_rs:
                yield from _release_from_party_rs(context, party, target_index)
            else:
                direction = get_scroll_direction(_get_storage_state().cursor_position, target_index, total_items=7)
                while _get_storage_state().cursor_position != target_index:
                    context.emulator.press_button(direction)
                    yield
                while _get_storage_state().state != 2:
                    context.emulator.press_button("A")
                    yield
                yield from _select_menu_option("RELEASE")
                context.emulator.press_button("A")
                yield
                yield
                yield
                if context.rom.is_frlg:
                    yield
                context.emulator.press_button("Up")
                yield
                if context.rom.is_frlg:
                    yield
                while _get_storage_state().state != 7:
                    context.emulator.press_button("A")
                    yield
                while _get_storage_state().state != 0:
                    yield
                yield
    yield from _back_to_pokemon_storage_menu()


@debug.track
def _do_move_pokemon_actions(actions: list[PCAction]) -> Generator:
    yield from _open_pokemon_storage_menu(2)
    for action in actions:
        if action.action is PCStorageActionType.ReleaseFromBox:
            box, slot = get_pokemon_storage().get_slot_for_pokemon(action.pokemon)

            yield from _select_box(box)
            yield from _select_box_slot(slot)
            while _get_storage_state().state != (2 if not context.rom.is_rs else 1):
                context.emulator.press_button("A")
                yield
            yield from _select_menu_option("RELEASE")
            context.emulator.press_button("A")
            yield
            yield
            yield
            if context.rom.is_frlg:
                yield
            context.emulator.press_button("Up")
            yield
            if context.rom.is_frlg:
                yield
            while _get_storage_state().state != 7:
                context.emulator.press_button("A")
                yield
            while _get_storage_state().state != 0:
                yield
            yield
    yield from _back_to_pokemon_storage_menu()


@debug.track
def _do_select_box_actions(actions: list[PCAction]) -> Generator:
    """Set the active capture box while the PC is already open."""
    yield from _open_pokemon_storage_menu(0)
    for action in actions:
        if action.action is not PCStorageActionType.Select:
            continue
        target_box = action.target_box
        if target_box is None or not 0 <= target_box < 14:
            raise BotModeError(f"Cannot select invalid PC box {target_box!r}.")
        yield from _select_box(target_box)
        if _get_storage_state().active_box != target_box:
            raise BotModeError(f"Could not select PC box {target_box + 1}.")
    yield from _back_to_pokemon_storage_menu()


_ITEM_WITHDRAW_CONFIRM_FRAMES = 180
_BEDROOM_PC_MENU_FRAMES = 900


@debug.track
def _do_withdraw_items_actions(actions: list[PCAction]) -> Generator:
    yield from _open_item_storage_menu(0)
    for action in actions:
        if get_item_storage().quantity_of(action.item) < action.quantity:
            raise BotModeError(
                f"Cannot withdraw {action.quantity}× {action.item.name} because there are not enough in the PC ({get_item_storage().quantity_of(action.item)})."
            )
        if not get_item_bag().has_space_for(action.item, action.quantity):
            raise BotModeError(
                f"Cannot withdraw {action.quantity}× {action.item.name} because is no space for it in the bag."
            )

        quantity_left = action.quantity
        while quantity_left > 0:
            target_slot = get_item_storage().lowest_quantity_slot_index_for(action.item)
            while (current_slot := _get_item_storage_menu_cursor_position()) != target_slot:
                context.emulator.press_button("Down" if current_slot < target_slot else "Up")
                yield
                yield
                yield
            max_quantity = get_item_storage().items[target_slot].quantity
            # FireRed/LeafGreen ignore input while the item screen's turn-on effect runs; a press (or the B that closes the list) before it ends is lost.
            yield from wait_until_task_is_not_active("Task_PCScreenEffect_TurnOn")
            if max_quantity == 1:
                bag_before = get_item_bag().quantity_of(action.item)
                yield
                # A selects the item (FireRed/LeafGreen then ask Withdraw / Give / Cancel, with Withdraw first), so it is pressed again every few frames until the bag
                # shows the item: a press that arrives while the screen is still fading in is lost, and closing the list before the bag changes would cancel the withdrawal.
                for frame in range(_ITEM_WITHDRAW_CONFIRM_FRAMES):
                    if get_item_bag().quantity_of(action.item) > bag_before:
                        break
                    if frame % 10 == 0:
                        context.emulator.press_button("A")
                    yield
                else:
                    raise BotModeError(f"Withdrawing {action.item.name} from the PC was not observed in the bag.")
                yield from wait_until_task_is_active(_get_item_withdraw_menu_task_name(), "A")
                quantity_left -= 1
            else:
                quantity_to_select = min(max_quantity, quantity_left)
                yield from wait_until_task_is_active(_get_select_item_withdraw_quantity_task_name(), "A")
                reverse_scroll = quantity_to_select > max_quantity // 2
                if reverse_scroll:
                    context.emulator.press_button("Down")
                    yield
                    yield
                while (current_quantity := _get_item_withdraw_quantity_cursor_position()) != quantity_to_select:
                    if current_quantity <= quantity_to_select - 7:
                        context.emulator.press_button("Right")
                    elif current_quantity >= quantity_to_select + 7:
                        context.emulator.press_button("Left")
                    elif current_quantity < quantity_to_select:
                        context.emulator.press_button("Up")
                    elif current_quantity > quantity_to_select:
                        context.emulator.press_button("Down")
                    yield
                    yield
                yield from wait_until_task_is_active(_get_item_withdraw_menu_task_name(), "A")
                quantity_left -= quantity_to_select

    yield from _back_to_item_storage_menu()


@debug.track
def _do_deposit_items_actions(actions: list[PCAction]) -> Generator:
    yield from _open_item_storage_menu(1)
    for action in actions:
        if get_item_bag().quantity_of(action.item) < action.quantity:
            raise BotModeError(
                f"Cannot deposit {action.quantity}× {action.item.name} because there are not enough in the bag ({get_item_bag().quantity_of(action.item)})."
            )
        if not get_item_storage().has_space_for(action.item):
            raise BotModeError(
                f"Cannot deposit {action.quantity}× {action.item.name} because is no space for it in the PC."
            )

        quantity_left = action.quantity
        while quantity_left > 0:
            # Deposit the stack with the smallest quantity first. That will not be the fastest
            # way to do it, but it will optimise inventory slot usage.
            smallest_stack_slot_index = get_item_bag().lowest_quantity_slot_index_for(action.item)
            yield from scroll_to_item_slot(action.item.pocket, smallest_stack_slot_index)
            max_quantity = get_item_bag().pocket_for(action.item)[smallest_stack_slot_index].quantity
            if max_quantity == 1:
                yield
                context.emulator.press_button("A")
                yield
                yield from wait_until_task_is_active(_get_bag_menu_task_name(), "A")
                quantity_left -= 1
            else:
                quantity_to_select = min(max_quantity, quantity_left)
                yield from wait_until_task_is_active(_get_choose_item_quantity_task_name(), "A")
                reverse_scroll = quantity_to_select > max_quantity // 2
                if reverse_scroll:
                    context.emulator.press_button("Down")
                    yield
                    yield
                while (
                    current_quantity := get_task(_get_choose_item_quantity_task_name()).data_value(
                        1 if context.rom.is_rs else 8
                    )
                ) != quantity_to_select:
                    if current_quantity <= quantity_to_select - 7:
                        context.emulator.press_button("Right")
                    elif current_quantity >= quantity_to_select + 7:
                        context.emulator.press_button("Left")
                    elif current_quantity < quantity_to_select:
                        context.emulator.press_button("Up")
                    elif current_quantity > quantity_to_select:
                        context.emulator.press_button("Down")
                    yield
                    yield
                yield from wait_until_task_is_active(_get_bag_menu_task_name(), "A")
                quantity_left -= quantity_to_select

    yield from _back_to_item_storage_menu()


def _do_toss_items_actions(actions: list[PCAction]) -> Generator:
    yield from _open_item_storage_menu(2)
    for action in actions:
        if get_item_storage().quantity_of(action.item) < action.quantity:
            raise BotModeError(
                f"Cannot toss {action.quantity}× {action.item.name} because there are not enough in the PC ({get_item_storage().quantity_of(action.item)})."
            )

        quantity_left = action.quantity
        while quantity_left > 0:
            # Toss the stack with the smallest quantity first. That will not be the fastest
            # way to do it, but it will optimise inventory slot usage.
            target_slot = get_item_storage().lowest_quantity_slot_index_for(action.item)
            while (current_slot := _get_item_storage_menu_cursor_position()) != target_slot:
                context.emulator.press_button("Down" if current_slot < target_slot else "Up")
                yield
                yield
                yield
            max_quantity = get_item_storage().items[target_slot].quantity

            if max_quantity == 1:
                yield
                context.emulator.press_button("A")
                yield
                yield
                yield from wait_until_task_is_active(_get_item_withdraw_menu_task_name(), "A")
                quantity_left -= 1
            else:
                quantity_to_select = min(max_quantity, quantity_left)
                yield from wait_until_task_is_active(_get_select_item_withdraw_quantity_task_name(), "A")
                reverse_scroll = quantity_to_select > max_quantity // 2
                if reverse_scroll:
                    context.emulator.press_button("Down")
                    yield
                    yield
                while (current_quantity := _get_item_withdraw_quantity_cursor_position()) != quantity_to_select:
                    if current_quantity <= quantity_to_select - 7:
                        context.emulator.press_button("Right")
                    elif current_quantity >= quantity_to_select + 7:
                        context.emulator.press_button("Left")
                    elif current_quantity < quantity_to_select:
                        context.emulator.press_button("Up")
                    elif current_quantity > quantity_to_select:
                        context.emulator.press_button("Down")
                    yield
                    yield
                yield from wait_until_task_is_active(_get_item_withdraw_menu_task_name(), "A")
                quantity_left -= quantity_to_select

    yield from _back_to_item_storage_menu()


@debug.track
def interact_with_pc(actions: list[PCAction]) -> Generator:
    targeted_tile = get_player_avatar().map_location_in_front
    if targeted_tile.tile_type != "PC":
        raise BotModeError("Player is not facing a PC.")

    if not player_avatar_is_controllable():
        raise BotModeError("Player is not controllable. Cannot interact with PC.")

    if context.rom.is_frlg and any([action.section is PCStorageSection.TossItem for action in actions]):
        raise BotModeError("Tossing items from the PC is not supported in FR/LG.")

    try:
        yield from _open_pc_menu()

        # Run the actions
        actions_for_deposit_menu = [action for action in actions if action.section is PCStorageSection.DepositPokemon]
        if len(actions_for_deposit_menu) > 0:
            yield from _do_deposit_actions(actions_for_deposit_menu)

        actions_for_move_pokemon_menu = [action for action in actions if action.section is PCStorageSection.MovePokemon]
        if len(actions_for_move_pokemon_menu) > 0:
            yield from _do_move_pokemon_actions(actions_for_move_pokemon_menu)

        actions_for_select_box_menu = [action for action in actions if action.section is PCStorageSection.SelectBox]
        if len(actions_for_select_box_menu) > 0:
            yield from _do_select_box_actions(actions_for_select_box_menu)

        actions_for_withdraw_menu = [action for action in actions if action.section is PCStorageSection.WithdrawPokemon]
        if len(actions_for_withdraw_menu) > 0:
            yield from _do_withdraw_actions(actions_for_withdraw_menu)

        actions_for_toss_items_menu = [action for action in actions if action.section is PCStorageSection.TossItem]
        if len(actions_for_toss_items_menu) > 0:
            yield from _do_toss_items_actions(actions_for_toss_items_menu)

        actions_for_deposit_items_menu = [
            action for action in actions if action.section is PCStorageSection.DepositItem
        ]
        if len(actions_for_deposit_items_menu) > 0:
            yield from _do_deposit_items_actions(actions_for_deposit_items_menu)

        actions_for_withdraw_items_menu = [
            action for action in actions if action.section is PCStorageSection.WithdrawItem
        ]
        if len(actions_for_withdraw_items_menu) > 0:
            yield from _do_withdraw_items_actions(actions_for_withdraw_items_menu)
    except Exception:
        yield from _abandon_pc_screens()
        raise

    yield from _close_pc_menu()
    yield from wait_for_no_script_to_run("B")
    yield from wait_for_player_avatar_to_be_controllable("B")


def _bedroom_pc_top_menu_task_name() -> str:
    """The task that reads the player-PC top menu (Item Storage, Mailbox, ...) a bedroom PC opens directly."""

    return "Task_TopMenuHandleInput" if context.rom.is_frlg else "PlayerPCProcessMenuInput"


@debug.track
def interact_with_bedroom_pc(actions: list[PCAction]) -> Generator:
    """Item actions at the PC in the player's own bedroom, which skips the Center PC's "Someone's PC" menu.

    ``BedroomPC`` opens the player-PC top menu straight after its boot message (Item Storage is the first entry in all five games), so none of
    ``EventScript_PCMainMenu`` is on the stack and ``interact_with_pc`` cannot be used. Only item withdrawals are supported: that is what the
    campaign needs from the bedroom (the Potion every new game starts with in the PC).
    """

    # The caller faces the PC from its bg-event tile; the bedroom's PC metatile does not read as "PC" in every game (FireRed's is "Normal"), so unlike
    # ``interact_with_pc`` the tile type is not checked, only that the player can act.
    if not player_avatar_is_controllable():
        raise BotModeError("Player is not controllable. Cannot interact with PC.")
    if any(action.section is not PCStorageSection.WithdrawItem for action in actions):
        raise BotModeError("The bedroom PC helper only withdraws items.")

    try:
        # A advances the boot message; the top menu's task marks its end. Bounded: A pressed at a wall (not facing the PC) opens nothing, and an
        # unbounded wait there held a whole run in the bedroom.
        for _ in range(_BEDROOM_PC_MENU_FRAMES):
            if task_is_active(_bedroom_pc_top_menu_task_name()):
                break
            context.emulator.press_button("A")
            yield
        else:
            raise BotModeError("The bedroom PC's menu did not open (the player may not be facing the PC).")
        yield from wait_for_n_frames(5)
        for _ in range(_BEDROOM_PC_MENU_FRAMES):
            if task_is_active(_get_item_storage_menu_task_name()):
                break
            context.emulator.press_button("A")
            yield
        else:
            raise BotModeError("The bedroom PC's Item Storage menu did not open.")
        yield
        yield from _do_withdraw_items_actions(actions)
    except Exception:
        yield from _abandon_pc_screens()
        raise

    yield from _close_pc_menu()
    yield from wait_for_no_script_to_run("B")
    yield from wait_for_player_avatar_to_be_controllable("B")


def _release_from_party_rs(context, party, target_index):
    """
    Handles the special release sequence for Ruby/Sapphire,
    since their storage behavior differs from other gens.
    """

    def press_and_wait(button: str, frames: int = 10):
        context.emulator.press_button(button)
        return wait_for_n_frames(frames)

    direction = get_scroll_direction(_get_storage_state().cursor_position, target_index, total_items=7)

    while _get_storage_state().cursor_position != target_index:
        context.emulator.press_button(direction)
        yield

    yield from wait_for_n_frames(10)

    yield from press_and_wait("A", 10)
    yield from press_and_wait("Up", 10)
    yield from press_and_wait("Up", 10)
    yield from press_and_wait("A", 10)
    yield from press_and_wait("Up", 10)
    yield from press_and_wait("A", 20)

    old_party_len = len(party)
    while len(get_party()) >= old_party_len:
        yield

    yield from press_and_wait("A", 10)
    yield from press_and_wait("A", 10)
    yield
