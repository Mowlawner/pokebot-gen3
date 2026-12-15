"""Contains default schemas for configuration files."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from confz import BaseConfig
from pydantic import ConfigDict, Field, field_validator, model_validator
from pydantic.types import Annotated, ClassVar, NonNegativeInt, PositiveInt


class Battle(BaseConfig):
    """Schema for the catch_block configuration."""

    filename: ClassVar = "battle.yml"
    auto_catch: bool = True
    save_after_catching: bool = False
    pickup: bool = True
    pickup_threshold: Annotated[int, Field(gt=0, lt=7)] = 1
    pickup_check_frequency: Annotated[int, Field(gt=0)] = 5
    hp_threshold: Annotated[float, Field(ge=0, le=100)] = 20
    lead_cannot_battle_action: Literal["stop", "flee", "rotate"] = "flee"
    faint_action: Literal["stop", "flee", "rotate"] = "flee"
    new_move: Literal["stop", "cancel", "learn_best"] = "learn_best"
    stop_evolution: bool = True
    # Keep the game's battle animations on (the default, for streaming). ``false`` turns the in-game Battle Scene option off, which makes battles about
    # 30% shorter; the POKEBOT_BATTLE_ANIMATIONS=0 environment variable does the same without editing this file.
    battle_scene_animations: bool = True
    switch_strategy: Literal["first_available", "lowest_level"] = "first_available"
    banned_moves: list[str] = [
        "None",
        # Unsupported two-turn moves remain banned. Semi-invulnerable moves
        # (Bounce, Dig, Dive, and Fly) are evaluated as charge/strike lines by
        # the battle planner and are intentionally not listed here.
        "Sky Attack",
        "Razor Wind",
        "Doom Desire",
        "Solarbeam",  # the move table spells it this way; "Solar Beam" never matched, so the ban did nothing
        # Inconsistent
        "Fake Out",
        "False Swipe",
        "Nature Power",
        "Present",
        "Destiny Bond",
        "Wrap",
        "Snore",
        "Spit Up",
        "Bide",
        "Bind",
        "Counter",
        "Future Sight",
        "Mirror Coat",
        "Grudge",
        "Snatch",
        "Spite",
        "Curse",
        "Endeavor",
        "Revenge",
        "Assist",
        "Focus Punch",
        "Eruption",
        "Flail",
        # Ends battle
        "Roar",
        "Whirlwind",
        "Selfdestruct",
        "Perish Song",
        "Explosion",
        "Memento",
    ]
    avoided_pokemon: list[str] = []
    targeted_pokemon: list[str] = []


class CatchBlock(BaseConfig):
    """Schema for the catch_block configuration."""

    filename: ClassVar = "catch_block.yml"
    block_list: list[str] = ["MissingNo"]


class NuzlockeRules(BaseConfig):
    """Enabled campaign rules for a profile or global run configuration."""

    filename: ClassVar = "nuzlocke_rules.yml"
    enabled_rules: list[
        Literal[
            "one_encounter_per_area",
            "fainting",
            "species_clause",
            "level_cap",
            "set_battle_style",
            "whiteout_failure",
        ]
    ] = [
        "one_encounter_per_area",
        "fainting",
        "species_clause",
        "level_cap",
        "whiteout_failure",
    ]
    # Restock uses hysteresis: do not leave the current route until the bag is
    # below the lower threshold, then buy back up to the upper target.
    pokeball_lower_threshold: Annotated[int, Field(ge=0)] = 5
    pokeball_upper_target: Annotated[int, Field(gt=0)] = 10
    antidote_lower_threshold: Annotated[int, Field(ge=0)] = 2
    antidote_target: Annotated[int, Field(gt=0)] = 4
    potion_lower_threshold: Annotated[int, Field(ge=0)] = 2
    potion_target: Annotated[int, Field(gt=0)] = 5
    recovery_cash_floor: Annotated[int, Field(ge=0)] = 200
    # ``None`` (null) means unlimited Species Clause re-rolls per area.
    species_clause_max_duplicates_per_area: Annotated[int | None, Field(ge=1)] = None
    # "exempt": a starter or other gift never uses up an area. "met_location": a Pokémon that was not a recorded
    # wild catch claims the area its game met location names (so Route 101's wild encounter is not legal when the
    # starter's met location is Route 101).
    gift_encounter_policy: Literal["exempt", "met_location"] = "exempt"
    # House rule: the whole Safari Zone is one area (the game's own region-map section). false: each zone is its own area.
    safari_zone_single_area: bool = True
    # Share of an area's wild table the party must be able to carry (within the faint bound) before a first-encounter
    # capture; below it the campaign trains first. A burned first encounter is permanent, so this is high by default.
    capture_coverage_required_fraction: Annotated[float, Field(ge=0.0, le=1.0)] = 0.9
    # How good a capture the lead must be able to make (inside the faint bound) for a species to count as carried: a number from 0.5 to 0.99, "run"
    # (one random draw when the run starts, kept for the run) or "encounter" (a random draw for each capture encounter).
    capture_min_odds: float | Literal["run", "encounter"] = 0.5
    # "branch": Wurmple's personality-chosen branch is its own line (Silcoon-line and Cascoon-line may both be owned,
    # never two Wurmple, never two of one branch). "family": the standard clause, one slot for the whole family.
    wurmple_clause: Literal["branch", "family"] = "branch"
    # Optional fights the campaign may skip (see ``modules.nuzlocke.optional_fight_policy``). FireRed and LeafGreen: the rival's second battle on Route 22, before Brock.
    # "always" fights it, "never" skips it, "random" (the default) lets the bot draw once when the run starts and keep the answer (``optional_fights.json`` in the profile).
    rival_route22_fight: Literal["always", "never", "random"] = "random"
    # A faint against the first rival (Route 103 in Ruby/Sapphire/Emerald, Oak's Lab in FireRed/LeafGreen) is a death like any other, so losing that fight ends the
    # run and the game is reset. Set false to ignore faints in that one battle (and the whiteout after it).
    intro_rival_loss_counts_as_death: bool = True
    # "engage": fight every reachable trainer the battle planner rates safe for the party (trainers are finite, pay money and give experience);
    # one that is not safe yet is deferred and revisited once the party is ready. "avoid": the older behaviour, trainers are fought only when the
    # route or a checkpoint requires it.
    trainer_policy: Literal["engage", "avoid"] = "engage"
    # How far apart (in levels) the active team's members may be before the weakest is brought up and the strongest stops taking every fight.
    party_level_band: Annotated[int, Field(ge=1, le=20)] = 4

    @field_validator("capture_min_odds")
    @classmethod
    def validate_capture_min_odds(cls, value):
        from modules.capture_odds_policy import validate_setting

        return validate_setting(value)

    @model_validator(mode="after")
    def validate_pokeball_thresholds(self):
        """Ensure the configured pair expresses a valid restock range."""

        if self.pokeball_upper_target <= self.pokeball_lower_threshold:
            raise ValueError("pokeball_upper_target must be greater than pokeball_lower_threshold")
        if self.antidote_target <= self.antidote_lower_threshold:
            raise ValueError("antidote_target must be greater than antidote_lower_threshold")
        if self.potion_target <= self.potion_lower_threshold:
            raise ValueError("potion_target must be greater than potion_lower_threshold")
        return self


class WallClockTimeMode(str, Enum):
    """Policy used for the Emerald opening wall-clock setting."""

    SYSTEM_TIME = "system_time"
    RANDOM = "random"


class StartGame(BaseConfig):
    """Settings used when starting a fresh game."""

    filename: ClassVar = "start_game.yml"
    player_gender: Literal["random", "male", "female"] = "random"
    # ``random`` selects a human first name; ``gibberish`` preserves the
    # character-string generator for deliberate novelty runs.
    player_name: str = "random"
    # FireRed and LeafGreen only: ``random`` draws a male human first name (the rival is always male); anything else is typed as given (7 characters at most).
    rival_name: str = "random"
    clock_time_mode: WallClockTimeMode = WallClockTimeMode.SYSTEM_TIME
    # Hoenn: Treecko, Torchic, Mudkip. Kanto (FireRed, LeafGreen): Bulbasaur, Charmander, Squirtle. "Random" is a draw among the loaded game's three.
    starter: Literal["Treecko", "Torchic", "Mudkip", "Bulbasaur", "Charmander", "Squirtle", "Random"] | None = None


class Cheats(BaseConfig):
    """Schema for the cheat configuration."""

    filename: ClassVar = "cheats.yml"
    random_soft_reset_rng: bool = False
    faster_pickup: bool = False


class Discord(BaseConfig):
    """Schema for the discord configuration."""

    filename: ClassVar = "discord.yml"
    rich_presence: bool = False
    iv_format: Literal["basic", "formatted"] = "formatted"
    delay: int = 0
    bot_id: str = "PokéBot Gen3"
    global_webhook_url: str = ""
    shiny_pokemon_encounter: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook())
    blocked_shiny_encounter: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook())
    pokemon_encounter_milestones: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook(interval=10000))
    shiny_pokemon_encounter_milestones: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook(interval=5))
    total_encounter_milestones: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook(interval=25000))
    phase_summary: DiscordWebhook = Field(
        default_factory=lambda: DiscordWebhook(first_interval=8192, consequent_interval=5000)
    )
    anti_shiny_pokemon_encounter: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook())
    custom_filter_pokemon_encounter: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook())
    pickup: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook(interval=10))
    tcg_cards: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook())

    def is_anything_enabled(self) -> bool:
        return (
            self.rich_presence
            or self.shiny_pokemon_encounter.enable
            or self.blocked_shiny_encounter.enable
            or self.pokemon_encounter_milestones.enable
            or self.shiny_pokemon_encounter_milestones.enable
            or self.total_encounter_milestones.enable
            or self.phase_summary.enable
            or self.anti_shiny_pokemon_encounter.enable
            or self.custom_filter_pokemon_encounter.enable
        )


class DiscordWebhook(BaseConfig):
    """Schema for the different webhooks sections contained in the Discord config."""

    # This allows `ping_id` to just be an integer, even though it is treated like a string later on.
    model_config = ConfigDict(coerce_numbers_to_str=True)

    enable: bool = False
    first_interval: PositiveInt | None = 0
    consequent_interval: PositiveInt | None = 0
    interval: PositiveInt = 0
    ping_mode: Literal["user", "role", None] = None
    ping_id: str | None = None
    webhook_url: str | None = None


class Keys(BaseConfig):
    """Schema for GBA key configuration."""

    filename: ClassVar = "keys.yml"
    gba: KeysGBA = Field(default_factory=lambda: KeysGBA())
    emulator: KeysEmulator = Field(default_factory=lambda: KeysEmulator())


class KeysEmulator(BaseConfig):
    """Schema for the emulator keys section in the Keys config."""

    zoom_in: str = "plus"
    zoom_out: str = "minus"
    toggle_manual: str = "Tab"
    toggle_video: str = "v"
    toggle_audio: str = "b"
    set_speed_1x: str = "1"
    set_speed_2x: str = "2"
    set_speed_3x: str = "3"
    set_speed_4x: str = "4"
    set_speed_8x: str = "5"
    set_speed_16x: str = "6"
    set_speed_32x: str = "7"
    set_speed_unthrottled: str = "0"
    reset: str = "Ctrl+R"
    reload_config: str = "Ctrl+C"
    exit: str = "Ctrl+Q"
    save_state: str = "Ctrl+S"
    load_state: str = "Ctrl+L"
    toggle_stepping_mode: str = "Ctrl+P"
    screenshot: str = "F12"


class KeysGBA(BaseConfig):
    """Schema for the GBA keys section in the Keys config."""

    Up: str = "Up"
    Down: str = "Down"
    Left: str = "Left"
    Right: str = "Right"
    A: str = "x"
    B: str = "z"
    L: str = "a"
    R: str = "s"
    Start: str = "Return"
    Select: str = "BackSpace"


class Logging(BaseConfig):
    """Schema for the logging configuration."""

    filename: ClassVar = "logging.yml"
    save_pk3: LoggingSavePK3 = Field(default_factory=lambda: LoggingSavePK3())
    create_save_state_for_shiny: bool = True
    log_encounters: bool = False
    log_encounters_to_console: bool = True
    desktop_notifications: bool = True
    shiny_gifs: bool = True
    tcg_cards: bool = True


class LoggingSavePK3(BaseConfig):
    """Schema for the save_pk3 section in the Logging config."""

    shiny: bool = True
    custom: bool = True
    roamer: bool = True


class HTTP(BaseConfig):
    """Schema for the HTTP configuration."""

    filename: ClassVar = "http.yml"
    http_server: HTTPServer = Field(default_factory=lambda: HTTPServer())


class OBS(BaseConfig):
    """Schema for the OBS configuration."""

    filename: ClassVar = "obs.yml"
    discord_delay: NonNegativeInt = 0
    discord_webhook_url: str | None = None
    replay_buffer: bool = False
    replay_buffer_delay: NonNegativeInt = 0
    screenshot: bool = False
    shiny_delay: NonNegativeInt = 0
    obs_websocket: OBSWebsocket = Field(default_factory=lambda: OBSWebsocket())


class OBSWebsocket(BaseConfig):
    """Schema for the obs_websocket section in the OBS config."""

    host: str = "127.0.0.1"
    password: str = "password"
    port: Annotated[int, Field(gt=0, lt=65536)] = 4455


class HTTPServer(BaseConfig):
    """Schema for the http_server section in the HTTP config."""

    enable: bool = False
    ip: str = "127.0.0.1"
    port: Annotated[int, Field(gt=0, lt=65536)] = 8888


class ProfileMetadata(BaseConfig):
    """Schema for the metadata configuration file part of profiles."""

    filename: ClassVar = "metadata.yml"
    version: PositiveInt = 1
    rom: ProfileMetadataROM = Field(default_factory=lambda: ProfileMetadataROM())


class ProfileMetadataROM(BaseConfig):
    """Schema for the rom section of the metadata config."""

    file_name: str = ""
    game_code: str = ""
    revision: NonNegativeInt = 0
    language: Literal["E", "F", "D", "I", "J", "S"] = ""
