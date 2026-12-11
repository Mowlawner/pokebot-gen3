from enum import Enum, IntEnum, IntFlag
from functools import cached_property
from typing import Literal

from modules.context import context
from modules.game import decode_string
from modules.map import (
    MapLocation,
    ObjectEvent,
    calculate_targeted_coords,
    get_player_map_object,
)
from modules.map_data import MapFRLG, MapRSE, get_map_enum
from modules.memory import (
    get_save_block,
    read_symbol,
    unpack_uint16,
    unpack_uint32,
    get_game_state,
    GameState,
    decrypt32,
    decrypt16,
)
from modules.pokemon import Item, get_item_by_index
from modules.state_cache import state_cache
from modules.profiler import count as profile_count, now as profile_now, timing as profile_timing
from modules.tasks import get_global_script_context, task_is_active


# https://github.com/pret/pokeemerald/blob/104e81b359d287668cee613f6604020a6e7228a3/include/global.fieldmap.h
class AvatarFlags(IntFlag):
    OnFoot = 1 << 0
    OnMachBike = 1 << 1
    OnAcroBike = 1 << 2
    Surfing = 1 << 3
    Underwater = 1 << 4
    Controllable = 1 << 5
    ForcedMove = 1 << 6
    Running = 1 << 7


class RunningState(IntEnum):
    NOT_MOVING = 0
    TURN_DIRECTION = 1
    MOVING = 2


class TileTransitionState(IntEnum):
    NOT_MOVING = 0
    TRANSITIONING = 1  # transition between tiles
    CENTERING = 2  # on the frame in which you have centered on a tile but are about to keep moving,
    # even if changing directions. Used for a ledge hop, since you are transitioning


class AcroBikeState(IntEnum):
    NORMAL = 0
    TURNING = 1
    STANDING_WHEELIE = 2
    HOPPING_WHEELIE = 3
    MOVING_WHEELIE = 4
    SIDE_JUMP = 5
    TURN_JUMP = 6


class FacingDirection(Enum):
    Down = 0x11
    Up = 0x22
    Left = 0x33
    Right = 0x44


# The game cannot hold more than this, and no single battle pays anywhere near it (the owner's figure: under about $30,000 even with every
# special condition). A read outside these bounds is a bad decode, not money: live run 44 read $1,997,871,846 at a map change and counted
# it as a trainer's payout.
MAX_WALLET = 999_999
MAX_PLAUSIBLE_PAYOUT = 30_000


def plausible_wallet(value) -> int | None:
    """``value`` as a wallet amount, or ``None`` when it is not one (not an integer, negative, or above the game's maximum)."""

    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > MAX_WALLET:
        return None
    return value


def observed_payout(starting_wallet: int | None, current_wallet) -> tuple[int | None, bool]:
    """``(payout, rejected)`` for one wallet read taken after a funding fight.

    ``payout`` is the gain when the read is a possible amount and the gain is a possible payout, else ``None``. ``rejected`` is True when
    the read looked like money going up but cannot be one (an impossible wallet, or a gain above ``MAX_PLAUSIBLE_PAYOUT``), so the caller
    can say it threw the read out rather than quietly ignoring it. A read that is simply not higher is neither.
    """

    current = plausible_wallet(current_wallet)
    if starting_wallet is None:
        return None, False
    if current is None:
        return None, not isinstance(current_wallet, int) or current_wallet != starting_wallet
    gain = current - starting_wallet
    if gain <= 0:
        return None, False
    if gain > MAX_PLAUSIBLE_PAYOUT:
        return None, True
    return gain, False


class PlayerAvatar:
    def __init__(
        self,
        object_event: ObjectEvent,
        player_avatar_data: bytes,
        map_group_and_number: bytes,
    ):
        self._object_event = object_event
        self._player_avatar_data = player_avatar_data
        self._map_group_and_number = map_group_and_number

    def __eq__(self, other):
        if isinstance(other, PlayerAvatar):
            return (
                other._object_event == self._object_event
                and other._player_avatar_data == self._player_avatar_data
                and other._map_group_and_number == self._map_group_and_number
            )
        else:
            return NotImplemented

    def __ne__(self, other):
        if isinstance(other, PlayerAvatar):
            return (
                other._object_event != self._object_event
                or other._player_avatar_data != self._player_avatar_data
                or other._map_group_and_number == self._map_group_and_number
            )
        else:
            return NotImplemented

    @property
    def map_group_and_number(self) -> tuple[int, int]:
        return self._map_group_and_number[0], self._map_group_and_number[1]

    @cached_property
    def map_location(self) -> MapLocation:
        try:
            map_group_and_number = get_save_block(1, 4, 2)
        except Exception:
            map_group_and_number = (
                self._object_event.map_group,
                self._object_event.map_num,
            )

        return MapLocation(
            read_symbol("gMapHeader"),
            map_group_and_number[0],
            map_group_and_number[1],
            self._object_event.current_coords,
        )

    @property
    def map_location_in_front(self) -> MapLocation | None:
        """
        Returns the map tile in front of the player i.e. the tile the player avatar
        is looking at.
        This only works if that tile is on the same map, otherwise `None` will be
        returned.
        """
        targeted_coordinates = calculate_targeted_coords(self.local_coordinates, self.facing_direction)
        open_map = self.map_location
        if 0 <= targeted_coordinates[0] < open_map.map_size[0] and 0 <= targeted_coordinates[1] < open_map.map_size[1]:
            return MapLocation(
                read_symbol("gMapHeader"),
                open_map.map_group,
                open_map.map_number,
                targeted_coordinates,
            )

    @property
    def local_coordinates(self) -> tuple[int, int]:
        return self._object_event.current_coords

    @property
    def previous_coordinates(self) -> tuple[int, int]:
        """Coordinates used by Emerald's destination/step event resolver."""
        return self._object_event.previous_coords

    @property
    def elevation(self) -> int:
        """Elevation used by Emerald's ``PlayerGetElevation`` helper."""
        return self._object_event.previous_elevation

    @property
    def current_elevation(self) -> int:
        """The player object event's current elevation, for diagnostics."""
        return self._object_event.current_elevation

    @property
    def flags(self) -> AvatarFlags:
        return AvatarFlags(self._player_avatar_data[0])

    @property
    def is_on_bike(self) -> bool:
        return AvatarFlags.OnAcroBike in self.flags or AvatarFlags.OnMachBike in self.flags

    @property
    def is_in_water(self) -> bool:
        return AvatarFlags.Surfing in self.flags or AvatarFlags.Underwater in self.flags

    @property
    def running_state(self) -> RunningState:
        return RunningState(self._player_avatar_data[2])

    @property
    def tile_transition_state(self) -> TileTransitionState:
        return TileTransitionState(self._player_avatar_data[3])

    @property
    def acro_bike_state(self) -> AcroBikeState:
        return AcroBikeState(self._player_avatar_data[8])

    @property
    def facing_direction(self) -> str:
        return self._object_event.facing_direction

    def to_dict(self) -> dict:
        flags = {flag.name: flag in self.flags for flag in AvatarFlags}
        return {
            "map_group_and_number": self.map_group_and_number,
            "local_coordinates": self.local_coordinates,
            "previous_coordinates": self.previous_coordinates,
            "elevation": self.elevation,
            "current_elevation": self.current_elevation,
            "running_state": self.running_state.name,
            "tile_transition_state": self.tile_transition_state.name,
            "acro_bike_state": self.acro_bike_state.name,
            "on_bike": self.is_on_bike,
            "facing": self.facing_direction,
            "flags": flags,
        }


class Player:
    def __init__(
        self,
        save_block_1: bytes,
        save_block_2: bytes,
        encryption_key: int | None = None,
    ):
        self._save_block_1 = save_block_1
        self._save_block_2 = save_block_2
        self._encryption_key = encryption_key

    def __eq__(self, other):
        if isinstance(other, Player):
            return other._save_block_1 == self._save_block_1 and other._save_block_2 == self._save_block_2
        else:
            return NotImplemented

    def __ne__(self, other):
        if isinstance(other, Player):
            return other._save_block_1 != self._save_block_1 or other._save_block_2 != self._save_block_2
        else:
            return NotImplemented

    @property
    def name(self) -> str:
        return decode_string(self._save_block_2[:8])

    @property
    def gender(self) -> Literal["male", "female"]:
        return "male" if self._save_block_2[8] == 0 else "female"

    @property
    def trainer_id(self) -> int:
        return unpack_uint16(self._save_block_2[0x0A:0x0C])

    @property
    def secret_id(self) -> int:
        return unpack_uint16(self._save_block_2[0x0C:0x0E])

    @property
    def money(self) -> int:
        return decrypt32(unpack_uint32(self._save_block_1[:4]), self._encryption_key)

    @property
    def valid_money(self) -> int | None:
        """The wallet, or ``None`` when the read is not a possible amount (a save-block word decoded with the wrong key)."""

        try:
            return plausible_wallet(self.money)
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            return None

    @property
    def coins(self) -> int:
        return decrypt16(unpack_uint16(self._save_block_1[4:6]), self._encryption_key)

    @property
    def registered_item(self) -> Item | None:
        item_index = unpack_uint16(self._save_block_1[6:8])
        if item_index == 0 or item_index > 376:
            return None
        else:
            return get_item_by_index(item_index)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "gender": self.gender,
            "trainer_id": self.trainer_id,
            "secret_id": self.secret_id,
            "money": self.money,
            "coins": self.coins,
            "registered_item": (self.registered_item.name if self.registered_item is not None else None),
        }


def get_player() -> Player:
    if state_cache.player.age_in_frames == 0:
        return state_cache.player.value

    if context.rom.is_rse:
        save_block_1_offset = 0x490
    else:
        save_block_1_offset = 0x290

    save_block_1 = get_save_block(1, offset=save_block_1_offset, size=0x08)
    save_block_2 = get_save_block(2, size=0x0E)

    player = Player(save_block_1, save_block_2)
    state_cache.player = player
    return player


def get_player_avatar() -> PlayerAvatar:
    total_start = profile_now()
    cache_age = state_cache.player_avatar.age_in_frames
    profile_count("player_avatar_calls")
    if cache_age == 0:
        profile_count("player_avatar_cached_calls")
        profile_timing("player_avatar_total", total_start)
        return state_cache.player_avatar.value

    profile_count("player_avatar_fresh_calls")
    read_start = profile_now()
    player_avatar_data = read_symbol("gPlayerAvatar")
    object_event_id = player_avatar_data[5]
    object_event = ObjectEvent(read_symbol("gObjectEvents", object_event_id * 0x24, 0x24))
    map_group_and_number = get_save_block(1, offset=4, size=2)
    profile_timing("player_avatar_emulator_reads", read_start)

    processing_start = profile_now()
    player_avatar = PlayerAvatar(object_event, player_avatar_data, map_group_and_number)
    state_cache.player_avatar = player_avatar
    profile_timing("player_avatar_python_processing", processing_start)
    profile_timing("player_avatar_total", total_start)

    return player_avatar


def player_avatar_uncontrollable_reason() -> str | None:
    """Why the avatar cannot take input right now (the first reason that applies), or ``None`` when it is controllable."""

    if get_game_state() != GameState.OVERWORLD:
        return f"game_state={get_game_state().name}"

    player_map_object = get_player_map_object()
    if player_map_object is None:
        return "no_player_map_object"

    player_map_object_flags = player_map_object.flags
    if "heldMovementActive" not in player_map_object_flags:
        return f"heldMovementActive_missing flags={sorted(map(str, player_map_object_flags))}"
    if "frozen" in player_map_object_flags:
        return "map_object_frozen"
    if AvatarFlags.ForcedMove in get_player_avatar().flags:
        return "avatar_forced_move"

    # When exiting a door, there can be a frame where the game reports the
    # player as controllable even though the exit animation has not finished.
    # RSE uses Task_ExitDoor/sub_8080B9C for animated exits, while house
    # warps use Task_ExitNonAnimDoor.  The latter still owns the post-warp
    # movement/transition and must be allowed to finish before navigation.
    # The FireRed/LeafGreen stairs tasks (Task_StairWarp, Task_ExitStairs) take the player off the tile or walk them off the arrival tile: the avatar
    # reads as controllable but input is ignored, so a navigator that steps then sees 'movement blocked' and learns a wall that is not there.
    for task_name in (
        "Task_WarpAndLoadMap",
        "Task_ExitDoor",
        "sub_8080B9C",
        "Task_ExitNonAnimDoor",
        "Task_ExitNonDoor",
        "Task_StairWarp",
        "Task_ExitStairs",
    ):
        if task_is_active(task_name):
            return f"task_active={task_name}"

    return None


def player_avatar_is_controllable() -> bool:
    return player_avatar_uncontrollable_reason() is None


def player_avatar_is_rom_owned_movement() -> bool:
    """Whether Emerald is currently driving the avatar through a script.

    ``Controllable`` is intentionally not used here.  Emerald can expose that
    bit while a script is between movement commands, even though the script's
    movement sequence still owns the frame.  The object-event held-movement
    flags identify the movement machinery, and the active script context
    distinguishes it from an ordinary player input transaction.
    """
    try:
        if get_game_state() != GameState.OVERWORLD:
            return False
        player_map_object = get_player_map_object()
        if player_map_object is None:
            return False
        flags = player_map_object.flags
        if "heldMovementActive" not in flags and "heldMovementFinished" not in flags:
            return False
        script_context = get_global_script_context()
        if script_context is None or not script_context.is_active:
            return False
        # Object-event movement bits can survive the final movement frame.
        # The script native is the authoritative ownership signal: ordinary
        # object movement waits use one of these natives, while message
        # cleanup and player-controlled frames use different natives.
        return script_context.native_function_name in {
            "WaitForObjectEvent",
            "WaitForMovementFinish",
        }
    except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
        return False


def player_avatar_is_standing_still() -> bool:
    return player_avatar_is_controllable() and "heldMovementFinished" in get_player_map_object().flags


def get_player_location() -> tuple[MapFRLG | MapRSE, tuple[int, int]]:
    def get_location_or_raise_runtime_error() -> tuple[MapFRLG | MapRSE, tuple[int, int]]:
        avatar = get_player_avatar()
        if avatar is None:
            raise RuntimeError("Could not figure out the player's location because the player avatar is not active.")

        try:
            map_enum = get_map_enum(avatar.map_group_and_number)
        except ValueError:
            raise RuntimeError(f"The game reported the player to be on an invalid map ({avatar.map_group_and_number})")

        return map_enum, avatar.local_coordinates

    try:
        location = get_location_or_raise_runtime_error()
    except RuntimeError:
        # Very occasionally, the player avatar's location data might be corrupt during a map change.
        # As far as I have been able to observe it, the data has been correct again in the next frame,
        # so in those rare circumstances we just peek ahead by one frame and try again, rather than
        # throwing the error immediately.
        #
        # If the location in the peek-ahead frame is still invalid, the error would be propagated to
        # the bot mode.
        with context.emulator.peek_frame():
            location = get_location_or_raise_runtime_error()

    return location


def player_is_at(map: tuple[int, int] | MapFRLG | MapRSE, coordinates: tuple[int, int]) -> bool:
    location = get_player_location()
    return location[0] == map and location[1] == coordinates
