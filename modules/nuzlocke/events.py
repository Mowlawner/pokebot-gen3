"""Observable transitions derived from :mod:`modules.nuzlocke.snapshots`.

This module deliberately contains no Nuzlocke rules or persistence.  The
observer only compares its most recent snapshot with the current one.

Battle boundaries use the snapshot's battle presence, which corresponds to
the existing BattleListener's battle-state lifecycle.  Whiteout uses the
stable ``GameState.WHITEOUT`` boundary.  The existing PoisonListener has a
more precise script hook, but it is not part of a snapshot; consequently the
``poison`` cause is only reported for a party HP transition to zero while the
snapshot is in the overworld and still reports a poison status.  Other faint
causes remain ``battle`` or ``unknown``.  This observer is therefore not a
replacement for those listeners when exact callback timing is required.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .snapshots import NuzlockeSnapshot, PartyPokemonSnapshot
from .identity import PokemonIdentity


def _wurmple_evolution_branch(species: str | None, identity: PokemonIdentity | None) -> str | None:
    """Derive Wurmple's personality-selected branch for capture facts."""

    if not isinstance(species, str) or species.strip().casefold() != "wurmple" or identity is None:
        return None
    return "silcoon" if ((identity.personality_value >> 16) & 0xFFFF) % 10 <= 4 else "cascoon"


@dataclass(frozen=True, slots=True)
class BattleStarted:
    """Observation of a battle becoming fully identifiable in the ROM."""

    frame: int
    battle_type: tuple[str, ...]
    is_trainer: bool
    is_wild: bool
    is_double: bool
    own_pokemon_identities: tuple[PokemonIdentity, ...] = ()
    opponent_pokemon_identities: tuple[PokemonIdentity, ...] = ()
    location: tuple[int, int] | None = None
    # ``None`` preserves compatibility with events written before the
    # runtime began recording the campaign eligibility boundary.  New live
    # events carry the decision made from the same frame's campaign facts so
    # rules replay does not have to reconstruct emulator state.
    encounter_eligible: bool | None = None
    # Species is kept separately from stable Pokémon identity because a wild
    # battler's identity is not necessarily the identity of the Pokémon that
    # is eventually added to the party.
    opponent_species: tuple[str, ...] = ()
    # True when this wild battle was skipped as the area's encounter only
    # because its species was already captured (Species Clause).  Recorded on
    # the event so the per-area duplicate count survives replay and restart.
    species_clause_duplicate: bool = False


@dataclass(frozen=True, slots=True)
class BattleEnded:
    """Observation of a battle leaving the active battle lifecycle."""

    frame: int
    outcome: str
    battle_type: tuple[str, ...]
    is_trainer: bool
    is_wild: bool
    is_double: bool
    own_pokemon_identities: tuple[PokemonIdentity, ...] = ()
    opponent_pokemon_identities: tuple[PokemonIdentity, ...] = ()
    location: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class PokemonCaptured:
    """Generic observation that a Pokémon was captured.

    Capture detection is game/application specific.  Producers must emit this
    only when they have a reliable capture signal; the rules layer never
    guesses from party or PC movement.
    """

    frame: int
    identity: PokemonIdentity
    location: tuple[int, int] | None = None
    species: str | None = None
    # Wurmple's evolutionary branch is selected by personality value at
    # capture. Keep it on the fact so replay can distinguish Cascoon and
    # Silcoon lines without retaining emulator-facing Pokémon data.
    evolution_branch: str | None = None


@dataclass(frozen=True, slots=True)
class MapChanged:
    """Observation of a player map transition."""

    frame: int
    old_map: tuple[int, int] | None
    new_map: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class PartyChanged:
    """Observation of party membership, order, or relevant member changes."""

    frame: int
    entered_party_indices: tuple[int, ...]
    left_party_indices: tuple[int, ...]
    reordered: bool
    changed_party_indices: tuple[int, ...]
    entered_identities: tuple[PokemonIdentity, ...] = ()
    left_identities: tuple[PokemonIdentity, ...] = ()
    changed_identities: tuple[PokemonIdentity, ...] = ()


@dataclass(frozen=True, slots=True)
class PokemonFainted:
    """Observation of a party Pokémon transitioning to zero HP."""

    frame: int
    party_index: int
    species: str
    nickname: str
    personality_value: int
    cause: str
    identity: PokemonIdentity | None = None


@dataclass(frozen=True, slots=True)
class PokemonStorageLocation:
    """Observed box and slot for a stable Pokémon identity."""

    identity: PokemonIdentity
    box: int
    slot: int


@dataclass(frozen=True, slots=True)
class StorageChanged:
    """Observation of Pokémon entering, leaving, or moving within storage."""

    frame: int
    entered: tuple[PokemonStorageLocation, ...]
    left: tuple[PokemonStorageLocation, ...]
    moved: tuple[tuple[PokemonStorageLocation, PokemonStorageLocation], ...] = ()


@dataclass(frozen=True, slots=True)
class WhiteoutOccurred:
    """Observation that the ROM entered its whiteout game state."""

    frame: int
    # The observer can resolve this from the same snapshot boundary. ``None``
    # preserves the historical event meaning for older callers and persisted
    # records: a whiteout is terminal unless continuation was explicitly
    # observed.
    run_ending: bool | None = None


@dataclass(frozen=True, slots=True)
class RunFailed:
    """Durable semantic boundary recording that the current run ended."""

    frame: int
    reason: str


@dataclass(frozen=True, slots=True)
class GameStateChanged:
    """Observation of a change in the emulator's game-state enum."""

    frame: int
    old_state: Any
    new_state: Any


@dataclass(frozen=True, slots=True)
class NuzlockeStarted:
    """Nuzbot-owned campaign boundary; this is not an emulator observation."""

    frame: int


Event = (
    BattleStarted
    | BattleEnded
    | PokemonCaptured
    | MapChanged
    | PartyChanged
    | PokemonFainted
    | StorageChanged
    | WhiteoutOccurred
    | RunFailed
    | GameStateChanged
    | NuzlockeStarted
)


def _identity(pokemon: PartyPokemonSnapshot) -> tuple[Any, ...]:
    """Use stable identity, retaining a legacy fallback for old snapshots."""
    if pokemon.identity is not None:
        return pokemon.identity
    return (
        pokemon.personality_value,
        pokemon.original_trainer_id,
        pokemon.original_trainer_secret_id,
        pokemon.species,
        pokemon.nickname,
        pokemon.egg,
    )


def _party_state(pokemon: PartyPokemonSnapshot) -> tuple[Any, ...]:
    """Return party fields whose changes warrant a PartyChanged event."""

    # HP and fainted are intentionally excluded: battle damage is not a party
    # composition change and must not produce an event every frame.
    return (
        _identity(pokemon),
        pokemon.party_index,
        pokemon.level,
        pokemon.max_hp,
        pokemon.status,
        pokemon.moves,
        pokemon.held_item,
    )


def _map(snapshot: NuzlockeSnapshot) -> tuple[int, int] | None:
    """Return a snapshot's map identity when both map components are known."""

    if snapshot.player.map_group is None or snapshot.player.map_number is None:
        return None
    return snapshot.player.map_group, snapshot.player.map_number


class NuzlockeEventObserver:
    """Convert a sequence of normalized snapshots into one-shot transitions."""

    _BATTLE_LIFECYCLE_NAMES = frozenset({"BATTLE", "BATTLE_STARTING", "BATTLE_ENDING"})
    _BATTLE_TERMINAL_NAMES = frozenset(
        {
            "OVERWORLD",
            "CHANGE_MAP",
            "WHITEOUT",
            "TITLE_SCREEN",
            "MAIN_MENU",
        }
    )

    def __init__(self) -> None:
        """Create an observer with no prior snapshot baseline."""

        self._previous: NuzlockeSnapshot | None = None
        self._previous_battle: NuzlockeSnapshot | None = None
        self._previous_ready_battle: NuzlockeSnapshot | None = None
        # Keep the most recent accepted battle signature after the active
        # battle baseline is cleared. Emerald reuses its battler buffers while
        # starting the next battle, so a ready-looking snapshot can still be
        # the previous opponent.
        self._last_ready_battle_signature: tuple[tuple[PokemonIdentity | None, str], ...] | None = None
        self._battle_start_candidate_signature: tuple[tuple[PokemonIdentity | None, str], ...] | None = None
        self._previous_map: NuzlockeSnapshot | None = None
        self._previous_game_state: NuzlockeSnapshot | None = None
        self._previous_party: NuzlockeSnapshot | None = None
        self._fainted: set[tuple[Any, ...]] = set()
        self._storage_location_cache: dict[int, tuple[object, dict[PokemonIdentity, PokemonStorageLocation]]] = {}

    @staticmethod
    def _battle_is_ready(snapshot: NuzlockeSnapshot) -> bool:
        """Return whether the battle boundary has usable ROM identity data.

        During Emerald's ``BATTLE_STARTING`` transition, battler buffers can
        already contain enough data for ``BattleSnapshot.ready`` to be true
        while the battle type is still zeroed.  Such a frame is a baseline,
        not a legal encounter boundary; accepting it would claim a location
        with stale opponent identity data.
        """
        battle = snapshot.battle
        if not bool(snapshot.battle_available and battle is not None and battle.ready and battle.battle_type):
            return False
        # Wild encounter ownership is a Species Clause decision. Do not
        # publish a consumable BattleStarted boundary until the ROM has
        # supplied the opponent's species; the early battle transition can
        # otherwise create an eligible pending encounter and only reveal the
        # duplicate species one frame later.
        if battle.is_wild and not battle.is_trainer and battle.opponent_active:
            return all(pokemon.species for pokemon in battle.opponent_active)
        return True

    @classmethod
    def _battle_lifecycle_is_active(cls, snapshot: NuzlockeSnapshot) -> bool:
        """Return whether the ROM still reports an active battle lifecycle.

        ``battle_available`` only says that the game-state reader succeeded.
        The battle reader can temporarily return ``None`` while Emerald is
        switching party members, so lifecycle state is the authoritative
        distinction between an indeterminate battle read and a real teardown.
        """

        return bool(
            snapshot.game_state_available and getattr(snapshot.game_state, "name", None) in cls._BATTLE_LIFECYCLE_NAMES
        )

    @staticmethod
    def _battle_signature(snapshot: NuzlockeSnapshot) -> tuple[tuple[PokemonIdentity | None, str], ...]:
        """Return the observed opponent identity/species signature."""

        battle = snapshot.battle
        if battle is None:
            return ()
        return tuple((pokemon.identity, pokemon.species) for pokemon in battle.opponent_active)

    @classmethod
    def _battle_signature_is_complete(cls, snapshot: NuzlockeSnapshot) -> bool:
        """Return whether every active opponent has usable identity data."""

        battle = snapshot.battle
        return bool(
            battle is not None
            and battle.opponent_active
            and all(pokemon.identity is not None and pokemon.species for pokemon in battle.opponent_active)
        )

    @staticmethod
    def _battle_signature_is_comparable(
        signature: tuple[tuple[PokemonIdentity | None, str], ...] | None,
    ) -> bool:
        """Return whether a prior signature supports stale-buffer detection."""

        return bool(signature) and all(identity is not None and species for identity, species in signature)

    def _battle_start_is_confirmed(self, snapshot: NuzlockeSnapshot) -> bool:
        """Require a fresh, stable opponent before accepting a battle start.

        The first ready frame after a battle teardown may contain the prior
        battle's opponent. Compare both stable identity and species, and
        require the changed signature to survive one additional observation.
        The species component also protects the boundary if the ROM refreshes
        species before the identity fields (or vice versa).
        """

        previous_signature = self._last_ready_battle_signature
        # Older/partial snapshot producers may not expose opponent identity.
        # There is no safe freshness comparison in that case, so preserve the
        # historical boundary behavior; live ROM snapshots normally provide
        # the identity fields and take the strict path below.
        if not self._battle_signature_is_comparable(previous_signature):
            self._battle_start_candidate_signature = None
            return True
        if not self._battle_signature_is_complete(snapshot):
            self._battle_start_candidate_signature = None
            return False

        signature = self._battle_signature(snapshot)
        if signature == previous_signature:
            self._battle_start_candidate_signature = None
            return False
        if signature != self._battle_start_candidate_signature:
            self._battle_start_candidate_signature = signature
            return False

        self._battle_start_candidate_signature = None
        return True

    def observe(self, snapshot: NuzlockeSnapshot) -> tuple[Event, ...]:
        """Compare one snapshot with the prior baseline and emit transitions."""

        previous = self._previous
        self._previous = snapshot
        if previous is None:
            initial_battle_start = self._battle_is_ready(snapshot)
            self._remember_available(snapshot, battle_boundary_accepted=initial_battle_start)
            # A process can be restored from a save-state while the ROM is
            # already in a fully materialized battle.  Treat that first
            # complete battle observation as the start boundary; otherwise
            # the observer can only emit BattleEnded and the campaign rules
            # never get a chance to claim a legal encounter.  An incomplete
            # BATTLE_STARTING snapshot still remains a baseline and will be
            # promoted by the normal ready transition below.
            if initial_battle_start:
                battle = snapshot.battle
                return (
                    BattleStarted(
                        snapshot.frame,
                        battle.battle_type,
                        battle.is_trainer,
                        battle.is_wild,
                        battle.is_double,
                        tuple(p.identity for p in battle.own_active if p.identity is not None),
                        tuple(p.identity for p in battle.opponent_active if p.identity is not None),
                        _map(snapshot),
                        opponent_species=tuple(p.species for p in battle.opponent_active),
                    ),
                )
            return ()

        events: list[Event] = []
        battle_boundary_accepted = False
        if (
            self._battle_is_ready(snapshot)
            and self._previous_ready_battle is None
            and self._battle_start_is_confirmed(snapshot)
        ):
            battle = snapshot.battle
            battle_boundary_accepted = True
            events.append(
                BattleStarted(
                    snapshot.frame,
                    battle.battle_type,
                    battle.is_trainer,
                    battle.is_wild,
                    battle.is_double,
                    tuple(p.identity for p in battle.own_active if p.identity is not None),
                    tuple(p.identity for p in battle.opponent_active if p.identity is not None),
                    _map(snapshot),
                    opponent_species=tuple(p.species for p in battle.opponent_active),
                )
            )
        elif (
            snapshot.battle is None
            and snapshot.game_state_available
            and not self._battle_lifecycle_is_active(snapshot)
            and getattr(snapshot.game_state, "name", None) in self._BATTLE_TERMINAL_NAMES
            and self._previous_ready_battle is not None
        ):
            battle = self._previous_ready_battle.battle
            if (
                battle is not None
                and battle.is_wild
                and not battle.is_trainer
                and battle.outcome.lower() in {"caught", "captured"}
                # The Viridian old man's (and Wally's) tutorial catches a Pokémon in a scripted battle that is not the player's capture.
                and "WallyTutorial" not in tuple(battle.battle_type or ())
                and len(battle.opponent_active) == 1
                and battle.opponent_active[0].identity is not None
            ):
                events.append(
                    PokemonCaptured(
                        snapshot.frame,
                        battle.opponent_active[0].identity,
                        _map(self._previous_ready_battle),
                        battle.opponent_active[0].species,
                        _wurmple_evolution_branch(
                            battle.opponent_active[0].species,
                            battle.opponent_active[0].identity,
                        ),
                    )
                )
            events.append(
                BattleEnded(
                    snapshot.frame,
                    battle.outcome,
                    battle.battle_type,
                    battle.is_trainer,
                    battle.is_wild,
                    battle.is_double,
                    tuple(p.identity for p in battle.own_active if p.identity is not None),
                    tuple(p.identity for p in battle.opponent_active if p.identity is not None),
                    _map(self._previous_ready_battle),
                )
            )

        previous_map = self._previous_map
        old_map, new_map = (
            (_map(previous_map) if previous_map else None),
            _map(snapshot),
        )
        if snapshot.player_available and previous_map is not None and old_map != new_map:
            events.append(MapChanged(snapshot.frame, old_map, new_map))

        previous_state = self._previous_game_state
        if (
            snapshot.game_state_available
            and previous_state is not None
            and previous_state.game_state != snapshot.game_state
        ):
            events.append(GameStateChanged(snapshot.frame, previous_state.game_state, snapshot.game_state))
        if (
            snapshot.game_state_available
            and previous_state is not None
            and previous_state.game_state != snapshot.game_state
            and getattr(snapshot.game_state, "name", None) == "WHITEOUT"
        ):
            living_party = tuple(
                pokemon
                for pokemon in getattr(snapshot, "party", ())
                if not getattr(pokemon, "egg", False)
                and not getattr(pokemon, "fainted", False)
                and getattr(pokemon, "current_hp", 0) > 0
            )
            living_pc = tuple(
                pokemon
                for stored in getattr(getattr(snapshot, "pc", None), "pokemon", ())
                for pokemon in (getattr(stored, "pokemon", None),)
                if pokemon is not None
                and not getattr(pokemon, "egg", False)
                and not getattr(pokemon, "fainted", False)
                and getattr(pokemon, "current_hp", 0) > 0
            )
            run_ending = not (living_party or living_pc)
            events.append(WhiteoutOccurred(snapshot.frame, run_ending=run_ending))

        if snapshot.party_available and self._previous_party is not None:
            events.extend(self._party_events(self._previous_party, snapshot))
        if snapshot.pc_available and previous is not None and previous.pc_available:
            events.extend(self._storage_events(previous, snapshot))
        self._remember_available(snapshot, battle_boundary_accepted=battle_boundary_accepted)
        return tuple(events)

    def _remember_available(self, snapshot: NuzlockeSnapshot, *, battle_boundary_accepted: bool = False) -> None:
        """Update only the observation baselines available in this snapshot."""

        if snapshot.battle_available:
            self._previous_battle = snapshot
            if self._battle_is_ready(snapshot) and (
                battle_boundary_accepted or self._previous_ready_battle is not None
            ):
                self._previous_ready_battle = snapshot
                self._last_ready_battle_signature = self._battle_signature(snapshot)
            elif (
                snapshot.battle is None
                and not self._battle_lifecycle_is_active(snapshot)
                and getattr(snapshot.game_state, "name", None) in self._BATTLE_TERMINAL_NAMES
            ):
                self._previous_ready_battle = None
                self._battle_start_candidate_signature = None
        if snapshot.player_available:
            self._previous_map = snapshot
        if snapshot.game_state_available:
            self._previous_game_state = snapshot
        if snapshot.party_available:
            self._previous_party = snapshot

    def _party_events(self, previous: NuzlockeSnapshot, snapshot: NuzlockeSnapshot) -> list[Event]:
        """Derive party composition and faint transitions between snapshots."""

        old = previous.party
        new = snapshot.party
        old_keys = tuple(_identity(p) for p in old)
        new_keys = tuple(_identity(p) for p in new)
        old_by_key = {key: p for key, p in zip(old_keys, old)}
        new_by_key = {key: p for key, p in zip(new_keys, new)}
        entered = tuple(p.party_index for key, p in zip(new_keys, new) if key not in old_by_key)
        left = tuple(p.party_index for key, p in zip(old_keys, old) if key not in new_by_key)
        changed = tuple(
            new_by_key[key].party_index
            for key in new_keys
            if key in old_by_key and _party_state(old_by_key[key]) != _party_state(new_by_key[key])
        )
        reordered = len(old_keys) == len(new_keys) and set(old_keys) == set(new_keys) and old_keys != new_keys

        if entered or left or changed or reordered:
            entered_identities = tuple(
                p.identity for key, p in zip(new_keys, new) if key not in old_by_key and p.identity is not None
            )
            left_identities = tuple(
                p.identity for key, p in zip(old_keys, old) if key not in new_by_key and p.identity is not None
            )
            changed_identities = tuple(
                new_by_key[key].identity
                for key in new_keys
                if key in old_by_key
                and new_by_key[key].identity is not None
                and _party_state(old_by_key[key]) != _party_state(new_by_key[key])
            )
            event = PartyChanged(
                snapshot.frame,
                entered,
                left,
                reordered,
                changed,
                entered_identities,
                left_identities,
                changed_identities,
            )
        else:
            event = None

        faint_events: list[Event] = []
        self._fainted.intersection_update(new_keys)
        for pokemon in new:
            key = _identity(pokemon)
            old_pokemon = old_by_key.get(key)
            # A newly observed party member may already have 0 HP (for
            # example, while party data is being populated).  Without a
            # prior member snapshot that is not enough evidence of a faint.
            if pokemon.fainted and old_pokemon is not None and not old_pokemon.fainted and key not in self._fainted:
                cause = "battle" if snapshot.battle is not None or previous.battle is not None else "unknown"
                if (
                    snapshot.battle is None
                    and getattr(snapshot.game_state, "name", None) == "OVERWORLD"
                    and pokemon.status in {"poison", "bad_poison"}
                ):
                    cause = "poison"
                faint_events.append(
                    PokemonFainted(
                        snapshot.frame,
                        pokemon.party_index,
                        pokemon.species,
                        pokemon.nickname,
                        pokemon.personality_value,
                        cause,
                        pokemon.identity,
                    )
                )
                self._fainted.add(key)
            elif not pokemon.fainted:
                self._fainted.discard(key)

        return ([event] if event is not None else []) + faint_events

    def _storage_locations(self, value: NuzlockeSnapshot) -> dict[PokemonIdentity, PokemonStorageLocation]:
        """Index readable storage identities, reusing the snapshot-local cache."""

        source = value.pc
        key = id(source)
        cached = self._storage_location_cache.get(key)
        if cached is not None and cached[0] is source:
            return cached[1]
        from modules.context import context

        trace = getattr(context, "stutter_trace", None)
        started = trace.now() if trace is not None else 0
        locations = {
            item.pokemon.identity: PokemonStorageLocation(item.pokemon.identity, item.box, item.slot)
            for item in source.pokemon
            if item.pokemon.identity is not None
        }
        if trace is not None:
            trace.duration("nuzlocke_storage_event_index_duration_ms", started)
        self._storage_location_cache[key] = (source, locations)
        return locations

    def _storage_events(self, previous: NuzlockeSnapshot, snapshot: NuzlockeSnapshot) -> list[Event]:
        """Derive storage entry, exit, and movement transitions."""

        old, new = self._storage_locations(previous), self._storage_locations(snapshot)
        entered = tuple(new[identity] for identity in new.keys() - old.keys())
        left = tuple(old[identity] for identity in old.keys() - new.keys())
        moved = tuple(
            (old[identity], new[identity]) for identity in old.keys() & new.keys() if old[identity] != new[identity]
        )
        return [StorageChanged(snapshot.frame, entered, left, moved)] if entered or left or moved else []
