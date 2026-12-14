"""Campaign-owned wild-battle preparation loop.

The legacy ``PokecenterLoopController`` deliberately heals once when it is
mounted.  That is useful for the standalone level-grind mode, where the
requested run should start from a known Center, but it is the wrong contract
for campaign preparation: campaign readiness has already decided whether
recovery is needed.  Keep the campaign loop separate so mounting preparation
does not create a new healing decision.
"""

from collections.abc import Callable, Iterator
from typing import Literal, Optional

from modules.battle_strategies import BattleStrategy, DefaultBattleStrategy
from modules.context import context
from modules.debug import debug
from modules.slow_call import slow_call
from modules.encounter import EncounterInfo, handle_encounter
from modules.map import (
    get_effective_encounter_rates_for_current_map,
    get_map_data_for_current_position,
)
from modules.map_data import PokemonCenter, get_map_enum
from modules.modes import BattleAction, BotModeError
from modules.modes.util import (
    apply_white_flute_if_available,
    find_closest_pokemon_center,
    fish,
    heal_in_pokemon_center,
    spin,
)
from modules.nuzlocke.campaign_walk import walk_to_tile
from modules.player import get_player_location
from modules.pokemon_party import get_party
from modules.nuzlocke.training_stall import FruitlessEncounterTracker
from modules.nuzlocke.wild_threat import assess_training_health, land_encounters_for_map
from modules.console import print_always


def _describe_empty_encounters(current_location, effective_encounters) -> str:
    """Name the facts behind an empty effective-encounter list so the failure explains itself.

    The generic message names two causes; the numbers here say which one it was
    (a live run looped on this error in Petalburg Woods without recording them).
    """

    try:
        party = get_party()
        lead = party[0] if len(party) else None
        regular = getattr(effective_encounters, "regular_encounters", None)
        return (
            f"map=({getattr(effective_encounters, 'map_group', None)}, {getattr(effective_encounters, 'map_number', None)}) "
            f"surfable={getattr(current_location, 'is_surfable', None)} "
            f"repel_level={getattr(effective_encounters, 'repel_level', None)} "
            f"lead={getattr(getattr(lead, 'species', None), 'name', None)} Lv{getattr(lead, 'level', None)} "
            f"ability={getattr(getattr(lead, 'ability', None), 'name', None)} "
            f"party_size={len(party)} "
            f"table_land={len(getattr(regular, 'land_encounters', ()) or ())} "
            f"table_surf={len(getattr(regular, 'surf_encounters', ()) or ())} "
            f"effective_land={len(getattr(effective_encounters, 'land_encounters', ()) or ())} "
            f"effective_surf={len(getattr(effective_encounters, 'surf_encounters', ()) or ())}"
        )
    except (AttributeError, IndexError, TypeError, ValueError):
        return "diagnostics unavailable"


class TrainingMapUnsafe(BotModeError):
    """A full-HP lead cannot safely train on this map, so healing cannot help."""


class TrainingMapUnreachable(BotModeError):
    """No trainer-safe route reaches the selected training map; another map should be tried."""


class CampaignPreparationLoopController:
    """Run preparation encounters under campaign recovery ownership.

    This intentionally mirrors the useful battle and activity lifecycle of
    the legacy loop while leaving startup healing to the campaign readiness
    decision.  Legacy modes continue to use ``PokecenterLoopController``.
    """

    def __init__(
        self,
        focus_on_lead_pokemon: bool = False,
        recovery_handler: Callable[[PokemonCenter], Iterator[object]] | None = None,
        center_finder: Callable[[object], PokemonCenter] | None = None,
        activity_handler: Callable[[], None] | None = None,
        lead_provider: Callable[[], int | None] | None = None,
        poison_handler: Callable[[], Iterator[object]] | None = None,
        travel_handler: Callable[[object, tuple[int, int]], Iterator[object]] | None = None,
    ):
        self.battle_strategy = DefaultBattleStrategy
        # How to get back to the encounter spot after a Center visit. The default is the legacy ``navigate_to``, which only walks
        # between connected maps (warps do not count): the Woods are entered by a warp, so a campaign trip back to them failed with
        # "not on connected maps" (run 26). The campaign passes the observation-driven navigator, which uses warps.
        self._travel_handler = travel_handler
        self._focus_on_lead_pokemon = focus_on_lead_pokemon
        self._recovery_handler = recovery_handler
        # The no-overleveling plan names the member that should lead: ``lead_provider`` returns its party slot, or ``None``.
        self._lead_provider = lead_provider
        self._lead_check_frames = 0
        self._lead_stale = False
        # The activity found the avatar off encounter terrain with no roll to undo: it asks the loop to walk back to the spot (run 131851
        # stood on a no-encounter tile for 11,000 frames, because the activity issued no input there and nothing ended it).
        self._off_encounter_terrain = False
        self._off_terrain_strikes = 0
        self._off_terrain_position = None
        self._cap_relead: int | None = None
        self._center_finder = center_finder or find_closest_pokemon_center
        self._activity_handler = activity_handler
        self._needs_healing = False
        self._leave_pokemon_center = False
        self._unsafe_reason: str | None = None
        self._last_health_reason: str | None = None
        # Shared across loop instances: the controller remounts this loop, and a count held on the instance never reached its limit (run 174845).
        from modules.nuzlocke import training_ceiling

        self._fruitless = training_ceiling.shared_tracker
        # Poison drains HP on every step, so a poisoned party is answered before the loop walks anywhere: ``poison_handler`` either
        # cures it from the bag (the walk to a Center is not survivable) or reports ``"center"`` (it is: heal there and keep the consumable).
        self._poison_handler = poison_handler
        self._poison_pending = False

    _LEAD_CHECK_EVERY_FRAMES = 30

    @staticmethod
    def _party_total_experience() -> int | None:
        try:
            return sum(int(pokemon.total_exp) for pokemon in get_party() if not getattr(pokemon, "is_egg", False))
        except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
            return None

    def _note_poison_after_battle(self) -> None:
        """Remember that a living member is poisoned, so the loop answers it before walking on."""

        if self._poison_handler is None:
            return
        try:
            from modules.battle_strategies._util import BattleStrategyUtil

            if any(
                BattleStrategyUtil.is_poisoned(pokemon)
                for pokemon in get_party()
                if not getattr(pokemon, "is_egg", False) and getattr(pokemon, "current_hp", 0) > 0
            ):
                self._poison_pending = True
        except (AttributeError, ImportError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
            return

    def _travel_to_spot(self, map_enum, position):
        """Walk to the training tile; returns ``True`` when poison turned the walk back to the loop's own checks.

        The walk back from a Center can be a few hundred steps through grass, and nothing else looks at the party until it ends: in
        run 56 a lead poisoned in the Woods walked on to a spot far from any Center and lost 12 HP on the way. Poison is checked every
        ``_LEAD_CHECK_EVERY_FRAMES`` frames; when found, the walk stops and the loop's poison response decides (cure from the bag, or
        heal at the Center).
        """

        walk = (
            self._travel_handler(map_enum, position)
            if self._travel_handler is not None
            else walk_to_tile(map_enum, position)
        )
        frames = 0
        for step in walk:
            yield step
            frames += 1
            if frames % self._LEAD_CHECK_EVERY_FRAMES:
                continue
            self._note_poison_after_battle()
            if self._poison_pending:
                close = getattr(walk, "close", None)
                if callable(close):
                    close()
                return True
        return False

    def request_return_to_spot(self) -> None:
        """Ask the loop to leave its activity and walk back to the encounter spot (called by an activity that cannot act where the avatar stands)."""

        self._off_encounter_terrain = True

    def _return_after_off_terrain(self):
        """After an activity asked to return to the spot: give the walk one frame, and fail loudly when the same tile keeps asking."""

        self._off_encounter_terrain = False
        position = tuple(get_map_data_for_current_position().local_position)
        if position == self._off_terrain_position:
            self._off_terrain_strikes += 1
        else:
            self._off_terrain_position, self._off_terrain_strikes = position, 1
        if self._off_terrain_strikes >= 3:
            self._off_terrain_strikes = 0
            raise BotModeError(
                f"the training spot cannot be reached as an encounter tile: the avatar stays at {position} off encounter terrain"
            )
        yield None

    def _respond_to_poison(self):
        """Run the poison handler once when poison was noted; ``"center"`` means heal there (the walk is survivable)."""

        if not self._poison_pending or self._poison_handler is None:
            return
        self._poison_pending = False
        outcome = yield from self._poison_handler()
        if outcome == "center":
            self._needs_healing = True

    def _relax_one_member(self) -> bool:
        """Give the weakest blocked member one level of room (``training_ceiling``); ``False`` when no one can be given room, so the old release applies."""

        try:
            from modules.nuzlocke import training_ceiling
            from modules.nuzlocke.benching import active_level_cap
            from modules.nuzlocke.identity import PokemonIdentity

            targets = getattr(context, "campaign_training_targets", None)
            if not targets:
                return False
            levels, names = {}, {}
            for pokemon in get_party():
                if getattr(pokemon, "is_egg", False) or getattr(pokemon, "is_empty", False):
                    continue
                identity = PokemonIdentity.from_pokemon(pokemon)
                if identity is not None:
                    levels[identity] = int(pokemon.level)
                    names[identity] = str(
                        getattr(pokemon, "nickname", None) or getattr(getattr(pokemon, "species", None), "name", "")
                    )
            step = training_ceiling.relax_weakest_blocked(levels, targets, active_level_cap(), names)
            if step is None:
                return False
            targets[step.identity] = step.new_target
            training_ceiling.record(step)
            self._fruitless.reset()
            self._lead_stale = False
            from modules.nuzlocke.campaign_controller import _party_level_band
            from modules.nuzlocke.level_band import level_spread

            spread, band = level_spread(levels), _party_level_band()
            print_always(
                lambda: (
                    "CAMPAIGN_TRAINING_CEILING_RELAXED: "
                    f"member={step.name!r} level={step.level} target {step.old_target}->{step.new_target} "
                    f"level_spread={spread} band={band} "
                    f"reason='{self._fruitless.limit} encounters in a row without experience: the level band is a preference, so the weakest blocked "
                    "member may take part again, one level at a time'"
                )
            )
            return True
        except (AttributeError, ImportError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
            return False

    def _log_flee_loop(self, consecutive: int) -> None:
        """Name the loop as a planning problem: where, with whom in front, and how little experience the window held (``CAMPAIGN_TRAINING_FLEE_LOOP``)."""

        def read(producer):
            try:
                return producer()
            except Exception:  # each fact is optional: a log line never changes the decision
                return None

        tracker = self._fruitless
        location = read(get_player_location)
        lead = read(lambda: get_party().first_non_fainted)
        where = None if location is None else (getattr(location[0], "name", location[0]), tuple(location[1]))
        print_always(
            lambda: (
                "CAMPAIGN_TRAINING_FLEE_LOOP: "
                f"where={where!r} lead={getattr(lead, 'nickname', None)!r} consecutive_fruitless={consecutive} "
                f"fruitless_in_last_{tracker.window}={tracker.windowed_fruitless} "
                "action='planning problem: training here is not producing experience; releasing the plan'"
            )
        )

    def _release_stalled_plan(self) -> None:
        """After encounter after encounter with no experience, stop holding members back (a flagged exception)."""

        if not getattr(context, "campaign_training_targets", None):
            self._fruitless.reset()  # no plan is holding anyone back: nothing to release
            return
        # The standalone loop counts its own battles (begin/end here); in the campaign the mode counts them at its battle boundaries, because the
        # nested loop is never told a battle started and ``end`` without ``begin`` records nothing (run 181116: 46 flees in a row, no release).
        if self._fruitless.end(self._party_total_experience()) | self._fruitless.consume_trigger():
            count = self._fruitless.fruitless
            self._log_flee_loop(count)
            if self._relax_one_member():
                return
            context.campaign_training_targets = {}
            context.campaign_training_plan = None
            self._fruitless.reset()
            self._lead_stale = False
            print_always(
                lambda: (
                    "CAMPAIGN_TRAINING_TARGETS_RELEASED: "
                    f"reason='{count} encounters in a row without any experience gained under the plan' "
                    "action='members at their targets may fight again (flagged exception)'"
                )
            )

    def _planned_lead_index(self) -> int | None:
        planned = None
        if self._lead_provider is not None:
            try:
                planned = self._lead_provider()
            except Exception:  # a planning aid must never stop the preparation
                planned = None
        # No planned trainee: a lead at the level cap hands over to a member with room (``_lead_cap_check``).
        return planned if planned is not None else self._cap_relead

    def _current_lead_index(self) -> int | None:
        try:
            return get_party().first_non_fainted.index
        except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
            return None

    def _lead_is_stale(self) -> bool:
        """Whether the planned trainee is not the lead any more (it reached its target, or another can train here now)."""

        if self._lead_provider is None and self._cap_relead is None:
            return False
        self._lead_check_frames += 1
        if self._lead_check_frames % self._LEAD_CHECK_EVERY_FRAMES:
            return self._lead_stale
        planned = self._planned_lead_index()
        current = self._current_lead_index()
        self._lead_stale = planned is not None and current is not None and planned != current
        return self._lead_stale

    def _settle_lead(self):
        """Judge the lead against the level cap, then put the planned member in front.

        The assessment comes first: it is what names the cap re-lead, so assessing after ``_ensure_planned_lead`` left the swap a
        step behind the party (the previous order re-led from a stale answer).
        """

        self._assess_lead_health()
        if self._unsafe_reason is not None:
            reason, self._unsafe_reason = self._unsafe_reason, None
            raise TrainingMapUnsafe(f"training on this map is unsafe for the current lead: {reason}")
        yield from self._ensure_planned_lead()
        self._lead_check_frames = 0
        self._lead_stale = False

    def _ensure_planned_lead(self):
        """Put the planned trainee in front before training, so experience goes to it and not to the sturdy member."""

        planned = self._planned_lead_index()
        current = self._current_lead_index()
        if planned is None or current is None or planned == current:
            return
        from modules.modes.util.lead_rotation import ensure_campaign_trainer_lead

        yield from ensure_campaign_trainer_lead(planned, trainer_id="preparation", reason="the planned trainee leads")

    @staticmethod
    def _cap_fit_members(party, encounters, cap) -> list:
        """Living members that can still take the worst wild fight this table offers without passing ``cap``, lowest level first."""

        from modules.nuzlocke.level_cap import can_receive_experience_without_exceeding_cap
        from modules.nuzlocke.training_maps import largest_wild_exp

        gain = largest_wild_exp(encounters)
        fit = [
            (index, pokemon)
            for index, pokemon in enumerate(party)
            if not getattr(pokemon, "is_egg", False)
            and getattr(pokemon, "current_hp", 0) > 0
            and can_receive_experience_without_exceeding_cap(pokemon, gain, cap)
        ]
        fit.sort(key=lambda item: (int(item[1].level), int(getattr(item[1], "total_exp", 0)), item[0]))
        return fit

    def _lead_cap_check(self, lead, encounters) -> str | None:
        """Keep the lead under the level cap: re-lead with a member that has room, and only report a reason when nobody does.

        Run 58: the lead (Mudkip L15, 50 experience left) made Route 116 "unsafe" and sent the bot to another map while Beautifly and Shroomish
        (L14, below the preparation level) had plenty of room. The fix is to put one of them in front; a map is unsafe for the party only when
        every living member would pass the cap on its worst fight.
        """

        try:
            from modules.nuzlocke.resource_runtime import _active_preparation_level_cap_for_runtime

            cap = _active_preparation_level_cap_for_runtime()
            if cap is None:
                self._cap_relead = None
                return None
            party = list(get_party())
            fit = self._cap_fit_members(party, encounters, cap)
            lead_index = getattr(lead, "index", 0)
            if any(index == lead_index for index, _ in fit):
                self._cap_relead = None
                return None
            if fit:
                self._cap_relead = fit[0][0]
                return None
            self._cap_relead = None
            return f"every living member would pass the level cap of {cap} on the largest fight on this map"
        except (AttributeError, ImportError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
            return None

    @slow_call("assess_lead_health")
    def _assess_lead_health(self) -> None:
        """Heal when whoever is exposed on this map cannot survive its worst wild hit.

        The inherited rule heals only when the lead cannot battle at all, and
        its HP test is a flat percentage (20 by default) that leaves a 19 HP
        starter training at 5 HP. If even full HP is not enough, healing would
        only cycle through the Center, so the loop stops and says why.

        The question is the same one the map ranking asked (``exposure_safety.assess_training_line``): the lead may train
        alone, or lead and swap out before the foe acts while a partner takes the entry hit and finishes. Judging the lead
        alone contradicted a ranking that had chosen the map for exactly that rotation (run 25).
        """

        try:
            from modules.nuzlocke.exposure_safety import assess_training_line
            from modules.nuzlocke.identity import PokemonIdentity
            from modules.nuzlocke.training_maps import swap_hazard_fraction
            from modules.nuzlocke.training_targets import training_partners

            party = get_party()
            lead = party.non_eggs[0]
            if lead.current_hp <= 0:
                return
            encounters = land_encounters_for_map(get_player_location()[0])
            partners = training_partners(
                lead,
                party,
                getattr(context, "campaign_training_targets", None),
                identity_of=PokemonIdentity.from_pokemon,
            )
            line = assess_training_line(
                lead, partners, encounters, swap_hazard_fraction=swap_hazard_fraction(lead, encounters)
            )
        except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
            return
        blocked = self._lead_cap_check(lead, encounters)
        if blocked is not None:
            # Nobody has room under the level cap on this map's worst fight: the party is at the cap (run 55: the L15 starter reached L16 on
            # Route 116). Unsafe ends this map's training; the caller tries another map or ends the preparation.
            self._unsafe_reason = blocked
            return
        if self._cap_relead is not None:
            return  # someone with room is about to take the lead; judge the map's safety for them once they are in front
        reason = line.reason
        if reason != self._last_health_reason and (line.needs_heal or not line.efficient):
            self._last_health_reason = reason
            print_always(lambda: f"CAMPAIGN_PREPARATION_HEALTH: mode={line.mode.value} {reason}")
        if not line.viable:
            self._unsafe_reason = reason
        elif line.needs_heal:
            self._needs_healing = True

    def on_battle_started(self, encounter: "EncounterInfo | None") -> BattleAction | BattleStrategy | None:
        if encounter is None:
            return None
        self._fruitless.begin(self._party_total_experience())
        action = handle_encounter(encounter, enable_auto_battle=True)
        return self.battle_strategy() if action is BattleAction.Fight else action

    def on_battle_ended(self) -> None:
        self._release_stalled_plan()
        self._note_poison_after_battle()
        lead_pokemon = get_party().non_eggs[0]
        if not self.battle_strategy().pokemon_can_battle(lead_pokemon):
            lead_knows_damaging_moves = any(
                learned_move.move.base_power for learned_move in lead_pokemon.moves if learned_move is not None
            )
            if (
                lead_pokemon.current_hp <= 0
                or lead_knows_damaging_moves
                or not self.battle_strategy().party_can_battle()
            ):
                self._needs_healing = True
        self._assess_lead_health()

    def on_whiteout(self) -> bool:
        self._leave_pokemon_center = True
        return True

    def verify_on_start(self):
        current_location = get_map_data_for_current_position()
        if not current_location.has_encounters:
            raise BotModeError("There are not encounters on this tile.")

        effective_encounters = get_effective_encounter_rates_for_current_map()
        if (not current_location.is_surfable and len(effective_encounters.land_encounters) == 0) or (
            current_location.is_surfable and len(effective_encounters.surf_encounters) == 0
        ):
            raise BotModeError(
                "Currently, no encounters can happen on this map. This might be due to active Repel, or because this map simply doesn't have any."
                f" [{_describe_empty_encounters(current_location, effective_encounters)}]"
            )

        self._center_finder(current_location)

    @debug.track
    def run(
        self,
        stop_condition: Optional[Callable[[], bool]] = None,
        activity: Literal["spin", "fish"] = "spin",
    ):
        encounter_spot = get_map_data_for_current_position()
        pokemon_center = self._center_finder(encounter_spot)

        # Campaign readiness owns this decision.  In particular, do not set
        # this at mount time merely to establish a respawn point; a healthy
        # party should remain on the selected training map.
        while stop_condition is None or not stop_condition():
            yield from self._respond_to_poison()
            yield from self._settle_lead()
            if self._leave_pokemon_center:
                # After a whiteout the player respawns inside the Center. There is no separate walk to the door: the travel to the training
                # spot below is the goal-aware navigator, which leaves the building through its warp like any other route (the legacy door walk
                # was the one place this loop used the engine that cannot follow warps or avoid trainers).
                pass
            elif self._needs_healing:
                if self._recovery_handler is None:
                    yield from heal_in_pokemon_center(pokemon_center)
                else:
                    yield from self._recovery_handler(pokemon_center)

            self._leave_pokemon_center = False
            self._needs_healing = False

            if (yield from self._travel_to_spot(get_map_enum(encounter_spot), encounter_spot.local_position)):
                continue  # poisoned on the way: the top of the loop answers it before walking on

            # The walk (and the Center before it) may have put a different member in front: the field-lead selector chooses a lead for the
            # trip, and run 70's last fight started with a capped Torchic after one. Settle the lead before the first encounter, not on the
            # next 30-frame staleness check.
            yield from self._settle_lead()

            def activity_stop_condition() -> bool:
                return (
                    self._needs_healing
                    or self._poison_pending
                    or self._unsafe_reason is not None
                    or self._leave_pokemon_center
                    or self._lead_is_stale()
                    or self._off_encounter_terrain
                    or (stop_condition is not None and stop_condition())
                )

            if activity == "fish":
                yield from fish(stop_condition=activity_stop_condition, loop=True)
            else:
                yield from apply_white_flute_if_available()
                if self._activity_handler is None:
                    yield from spin(stop_condition=activity_stop_condition)
                else:
                    while not activity_stop_condition():
                        self._activity_handler()
                        yield
            if self._off_encounter_terrain:
                yield from self._return_after_off_terrain()
