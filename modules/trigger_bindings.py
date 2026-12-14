"""Semantic goal bindings to authoritative runtime event identities."""

from dataclasses import dataclass
from typing import Mapping

from modules.map_data import MapRSE
from modules.memory import get_event_flag_by_number, get_event_var
from modules.profiler import count, now, timing


@dataclass(frozen=True)
class TriggerBinding:
    """Identity of a semantic trigger in the ROM/runtime domain."""

    trigger_id: str
    map_id: tuple[int, int]
    script_symbol: str
    event_type: str = "object"
    local_id: int | None = None
    alternate_script_symbols: tuple[str, ...] = ()
    alternate_local_ids: tuple[int, ...] = ()
    allow_scriptless_local_match: bool = False
    # A scripted scene can own a campaign trainer checkpoint even when the
    # ROM object is not represented as a normal trainer object.  Keep the
    # stable navigation identity separate from the script symbol so campaign
    # goals can still activate the scene by its original semantic identity.
    affordance_id: str | None = None
    hazard_kind: str | None = None
    # Some script-owned objects exist in the map template before the ROM's
    # story state makes them actionable.  Keep the guard on the semantic
    # binding so static perception cannot promote an object from the wrong
    # scene.  Callers supply the save-backed values at observation time.
    guard_variable: str | None = None
    guard_operator: str = "eq"
    guard_value: int | None = None
    # A scene started by stepping on a coordinate event has no object to stand next to: the tiles themselves are what the scene watches.
    trigger_tiles: tuple[tuple[int, int], ...] = ()

    @property
    def script_symbols(self) -> tuple[str, ...]:
        return (self.script_symbol, *self.alternate_script_symbols)

    @property
    def local_ids(self) -> tuple[int, ...]:
        return () if self.local_id is None else (self.local_id, *self.alternate_local_ids)

    def matches_object(self, local_id: int | None, script_symbol: str | None) -> bool:
        local_match = self.local_id is None or local_id in self.local_ids
        script_match = script_symbol in self.script_symbols
        scriptless_local_match = (
            self.allow_scriptless_local_match
            and self.local_id is not None
            and local_id in self.local_ids
            and not script_symbol
        )
        return local_match and (script_match or scriptless_local_match)


@dataclass(frozen=True)
class BindingResolution:
    binding: TriggerBinding
    static_match: bool = False
    static_location: tuple[tuple[int, int], tuple[int, int]] | None = None
    # A script identity can have several ROM object templates.  Keep every
    # visible template so a semantic hazard remains usable before the runtime
    # object is camera-scoped.  ``static_location`` remains the single-template
    # compatibility view; callers that need complete geometry must use this
    # collection.
    static_locations: tuple[tuple[tuple[int, int], tuple[int, int]], ...] = ()
    static_available: bool = False
    # ``None`` means that no static template was selected or that its
    # visibility flag could not be read.  Keep that distinct from ``False``
    # (the ROM positively reports the object hidden) so a transient save/map
    # read cannot publish an open interaction affordance.
    static_availability: bool | None = None
    static_ambiguous: bool = False
    runtime_match: bool = False
    object_ids: tuple[int, ...] = ()
    runtime_locations: tuple[tuple[int, int], ...] = ()
    interaction_positions: tuple[tuple[int, int], ...] = ()
    guard_current_value: int | None = None
    guard_active: bool | None = None
    # The coordinate-event tiles of a scene that is live now (its guard holds).
    hazard_tiles: tuple[tuple[int, int], ...] = ()


def _scene_binding(
    entry_script: str, trigger_id: str, *, affordance_id: str | None = None, hazard_kind: str | None = None, **residue
):
    """A binding for a scripted battle scene, with its map, scripts and object number taken from the derived scene.

    ``residue`` is what the scene's script cannot say: how the ROM's actor objects are numbered when their script pointer is empty, and the
    story state in which a static template is the live scene. Those are passed by name where the binding is declared, not hidden here.
    """

    from modules.scene_battles import load_scene_battles

    scene = next(
        (candidate for candidate in load_scene_battles("pokeemerald") if entry_script in candidate.scripts), None
    )
    if scene is None or scene.map_id is None:
        return None
    event = scene.events[0]
    alternates = tuple(script for script in scene.scripts if script != event.script) + tuple(
        residue.pop("extra_script_symbols", ())
    )
    return TriggerBinding(
        trigger_id=trigger_id,
        map_id=scene.map_id,
        script_symbol=event.script,
        alternate_script_symbols=alternates,
        local_id=residue.pop(
            "local_id",
            event.local_number if event.kind == "object" and residue.pop("use_object_number", False) else None,
        ),
        affordance_id=affordance_id,
        hazard_kind=hazard_kind,
        **residue,
    )


def _rival_affordance() -> str | None:
    from modules.trainer_checkpoints import ROUTE103_INTRO_RIVAL

    return None if ROUTE103_INTRO_RIVAL is None else ROUTE103_INTRO_RIVAL.trainer_affordance_id


# The map, scripts and object numbers of the battle scenes are derived (``modules/scene_battles.py``); the bindings below are the
# campaign's semantic goals for them.
TRIGGER_BINDINGS: tuple[TriggerBinding, ...] = tuple(
    binding
    for binding in (
        _scene_binding(
            "Route103_EventScript_Rival",
            "introductory_rival",
            affordance_id=_rival_affordance(),
            hazard_kind="trainer",
            use_object_number=True,
            # pret/pokeemerald 5eff78649e7170a877b961ef0b3da13b81a16038: Birch's lab sets this to 3 after the starter handoff, and the
            # Route 103 rival end script sets it to 4. The scene's own script does not say when its static template is the live scene
            # (the source never sets or clears FLAG_HIDE_ROUTE_103_RIVAL), so the story state stays declared here.
            guard_variable="BIRCH_LAB_STATE",
            guard_operator="eq",
            guard_value=3,
        ),
        _scene_binding(
            "PetalburgWoods_EventScript_DevonResearcherLeft",
            "devon_goods_researcher",
            affordance_id="devon_goods_researcher",
            hazard_kind="trainer",
            # The two researcher objects (local ids 4 and 3) carry an empty script pointer in this ROM, so they are matched by number;
            # the scene's own scripts are the coordinate events. The intro script is also used as the object identity by some revisions.
            extra_script_symbols=("PetalburgWoods_EventScript_DevonResearcherIntro",),
            local_id=4,
            alternate_local_ids=(3,),
            allow_scriptless_local_match=True,
        ),
        _scene_binding(
            "RusturfTunnel_EventScript_Grunt",
            "rusturf_tunnel_goods",
            affordance_id="rusturf_tunnel_goods",
            hazard_kind="trainer",
        ),
        _scene_binding("RustboroCity_Gym_EventScript_Roxanne", "roxanne"),
        _scene_binding("DewfordTown_Gym_EventScript_Brawly", "brawly"),
    )
    if binding is not None
) + (
    TriggerBinding(
        trigger_id="early_pokeballs",
        map_id=MapRSE.LITTLEROOT_TOWN_PROFESSOR_BIRCHS_LAB.value,
        # Birch is the live object that owns this interaction.  The gender
        # scripts are variants of the interaction, not the object's identity.
        script_symbol="LittlerootTown_ProfessorBirchsLab_EventScript_Birch",
        local_id=2,
        alternate_script_symbols=(
            "LittlerootTown_ProfessorBirchsLab_EventScript_BrendanGivePokeBalls",
            "LittlerootTown_ProfessorBirchsLab_EventScript_MayGivePokeBalls",
        ),
    ),
    TriggerBinding(
        trigger_id="petalburg_norman",
        map_id=MapRSE.PETALBURG_CITY_GYM.value,
        script_symbol="PetalburgCity_Gym_EventScript_Norman",
        local_id=1,
    ),
    TriggerBinding(
        trigger_id="sail_to_dewford_briney",
        map_id=MapRSE.ROUTE104_MR_BRINEYS_HOUSE.value,
        script_symbol="Route104_MrBrineysHouse_EventScript_Briney",
    ),
    TriggerBinding(
        trigger_id="rustboro_return_devon_goods",
        map_id=MapRSE.RUSTBORO_CITY.value,
        script_symbol="RustboroCity_EventScript_DevonEmployee1",
    ),
)


def _derived_scene_bindings(game: str) -> tuple[TriggerBinding, ...]:
    """One interaction binding per derived scene battle of ``game``: its id is the scene's entry script, which is how that game names it.

    The Emerald bindings above carry campaign meaning (a hazard kind, a story guard, a semantic id such as ``roxanne``). FireRed's interaction
    ids are the scripts themselves (``PewterCity_Gym_EventScript_Brock``), so a scene needs nothing but its derived map and script identity to
    be an interaction target. Run 35: with no binding for Brock the navigator found no trigger, reported "0 actions" and the executor pressed A on
    the gym's entrance tile until the stall watchdog stopped the run.
    """

    from modules.scene_battles import load_scene_battles

    bindings = []
    for scene in load_scene_battles(game):
        if scene.map_id is None or not scene.events:
            continue
        event = scene.events[0]
        coords = [
            candidate
            for candidate in scene.events
            if candidate.kind == "coord" and candidate.x is not None and candidate.guard_variable
        ]
        guard = coords[0] if coords else None
        guard_value = None
        if guard is not None:
            try:
                guard_value = int(guard.guard_value, 0)
            except (TypeError, ValueError):
                guard = (
                    None  # a guard that is not a plain number cannot be read back: leave the scene an interaction only
                )
        tiles = tuple(
            sorted(
                {
                    (candidate.x, candidate.y)
                    for candidate in coords
                    if guard is not None
                    and (candidate.guard_variable, candidate.guard_value) == (guard.guard_variable, guard.guard_value)
                }
            )
        )
        bindings.append(
            TriggerBinding(
                trigger_id=event.script,
                map_id=scene.map_id,
                script_symbol=event.script,
                alternate_script_symbols=tuple(script for script in scene.scripts if script != event.script),
                # A scene the player walks into (a coordinate event) is a trainer hazard while its scene variable says it is live;
                # a scene the player starts by talking (a gym leader) is only an interaction.
                hazard_kind="trainer" if tiles else None,
                guard_variable=guard.guard_variable.removeprefix("VAR_") if tiles else None,
                guard_operator="eq",
                guard_value=guard_value if tiles else None,
                trigger_tiles=tiles if tiles else (),
            )
        )
    return tuple(bindings)


_DERIVED_BINDINGS: dict[str, tuple[TriggerBinding, ...]] = {}


def active_trigger_bindings() -> tuple[TriggerBinding, ...]:
    """The bindings of the booted game: the Emerald registry above, plus the derived scene bindings of FireRed/LeafGreen when that is booted."""

    from modules.scene_battles import FIRERED, active_game

    if active_game() != FIRERED:
        return TRIGGER_BINDINGS
    if FIRERED not in _DERIVED_BINDINGS:
        _DERIVED_BINDINGS[FIRERED] = _derived_scene_bindings(FIRERED)
    return TRIGGER_BINDINGS + _DERIVED_BINDINGS[FIRERED]


def scene_binding_for(entry_script: str) -> TriggerBinding | None:
    """The booted game's binding of the derived scene one of whose scripts is ``entry_script``."""

    return next((binding for binding in active_trigger_bindings() if entry_script in binding.script_symbols), None)


def get_trigger_binding(trigger_id: str) -> TriggerBinding | None:
    return next((binding for binding in TRIGGER_BINDINGS if binding.trigger_id == trigger_id), None)


def read_binding_guard_values(
    bindings: tuple[TriggerBinding, ...] | None = None,
) -> dict[str, int | None]:
    """Read save-backed availability guards for semantic bindings.

    A failed read is retained as ``None``.  Callers pass the resulting mapping
    to :func:`resolve_trigger_binding`, which then withholds guarded geometry
    until the ROM state is authoritative.
    """

    values: dict[str, int | None] = {}
    for binding in active_trigger_bindings() if bindings is None else bindings:
        variable = binding.guard_variable
        if variable is None or variable in values:
            continue
        try:
            values[variable] = get_event_var(variable)
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            values[variable] = None
    return values


def resolve_trigger_binding(
    binding: TriggerBinding,
    objects,
    map_size: tuple[int, int],
    static_objects=None,
    guard_values: Mapping[str, int | None] | None = None,
) -> BindingResolution:
    total_start = now()
    count("trigger_static_resolution_calls")
    if static_objects is None:
        static_objects = ()

    guard_current_value = None
    guard_active: bool | None = True
    if binding.guard_variable is not None:
        # ``None`` means the caller is using this low-level resolver for a
        # pure geometry calculation.  Live perception and static trainer
        # catalog callers pass a mapping; those callers must fail closed when
        # the authoritative variable is unavailable.
        if guard_values is not None:
            guard_current_value = guard_values.get(binding.guard_variable)
            if guard_current_value is None or binding.guard_value is None:
                guard_active = None
            elif binding.guard_operator == "eq":
                guard_active = guard_current_value == binding.guard_value
            elif binding.guard_operator == "ne":
                guard_active = guard_current_value != binding.guard_value
            elif binding.guard_operator == "ge":
                guard_active = guard_current_value >= binding.guard_value
            elif binding.guard_operator == "gt":
                guard_active = guard_current_value > binding.guard_value
            elif binding.guard_operator == "le":
                guard_active = guard_current_value <= binding.guard_value
            elif binding.guard_operator == "lt":
                guard_active = guard_current_value < binding.guard_value
            else:
                guard_active = None

    static_start = now()
    static_matches = tuple(
        object_template
        for object_template in static_objects
        if binding.matches_object(object_template.local_id, object_template.script_symbol)
    )
    static_match = bool(static_matches)
    timing("trigger_static_template_matching", static_start)
    count("static_template_resolutions")
    hide_flag_start = now()
    static_template_availability: list[tuple[object, bool | None]] = []
    for static_template in static_matches:
        hide_flag_read_start = now()
        try:
            static_flag_id = static_template.flag_id
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            static_flag_id = None
        if static_flag_id == 0:
            template_availability = True
        elif static_flag_id is None:
            template_availability = None
        else:
            try:
                observed_hide_flag = get_event_flag_by_number(static_flag_id)
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
                observed_hide_flag = None
            if observed_hide_flag is True:
                template_availability = False
            elif observed_hide_flag is False:
                template_availability = True
            else:
                # Any other result is unavailable/unknown.  It must not
                # become an implicit ``False`` through bool(None).
                template_availability = None
            timing("trigger_hide_flag_emulator_read", hide_flag_read_start)
        static_template_availability.append((static_template, template_availability))

    availability_values = tuple(value for _, value in static_template_availability)
    if availability_values and all(value is not None for value in availability_values):
        static_availability = any(value is True for value in availability_values)
    elif availability_values:
        static_availability = None
    else:
        static_availability = None
    static_available = static_availability is True
    timing("trigger_hide_flag_evaluation", hide_flag_start)
    count("hide_flag_evaluations")
    static_locations = (
        tuple(
            (binding.map_id, static_template.local_coordinates)
            for static_template, template_availability in static_template_availability
            if template_availability is True
        )
        if static_available
        else ()
    )
    static_location = static_locations[0] if len(static_locations) == 1 else None

    if binding.guard_variable is not None and guard_values is not None and guard_active is not True:
        return BindingResolution(
            binding=binding,
            static_match=static_match,
            static_available=False,
            static_availability=static_availability,
            static_ambiguous=len(static_matches) > 1,
            guard_current_value=guard_current_value,
            guard_active=guard_active,
        )
    runtime_start = now()
    matches = (
        ()
        if static_match and static_availability is not True
        else tuple(
            object_observation
            for object_observation in objects
            if object_observation.location[0] == binding.map_id
            and binding.matches_object(object_observation.local_id, object_observation.script)
        )
    )
    timing("trigger_runtime_binding_matching", runtime_start)
    count("runtime_binding_matches")
    geometry_start = now()
    runtime_interaction_positions = tuple(
        sorted(
            {
                (candidate_x, candidate_y)
                for object_observation in matches
                for object_x, object_y in (object_observation.location[1],)
                for candidate_x, candidate_y in (
                    (object_x, object_y - 1),
                    (object_x + 1, object_y),
                    (object_x, object_y + 1),
                    (object_x - 1, object_y),
                )
                if 0 <= candidate_x < map_size[0] and 0 <= candidate_y < map_size[1]
            }
        )
    )
    # Runtime ObjectEvents are normally the authoritative position, but an
    # object can be absent briefly while a map/script finishes spawning it.
    # Keep the static template useful in that interval: the template's
    # coordinate is stable and the interaction geometry is the same adjacent
    # four-tile geometry used for a live object.  Do not use this fallback for
    # hidden or ambiguous templates, and always prefer the live position when
    # one is available.
    interaction_positions = runtime_interaction_positions
    if not interaction_positions and static_available:
        interaction_positions = tuple(
            sorted(
                {
                    (candidate_x, candidate_y)
                    for _, (object_x, object_y) in static_locations
                    for candidate_x, candidate_y in (
                        (object_x, object_y - 1),
                        (object_x + 1, object_y),
                        (object_x, object_y + 1),
                        (object_x - 1, object_y),
                    )
                    if 0 <= candidate_x < map_size[0] and 0 <= candidate_y < map_size[1]
                }
            )
        )
    timing("trigger_geometry_matching", geometry_start)
    count("trigger_geometry_matches")
    timing("trigger_static_resolution", total_start)
    tiles_live = bool(binding.trigger_tiles)
    return BindingResolution(
        binding=binding,
        static_match=static_match or tiles_live,
        static_location=static_location,
        static_locations=static_locations,
        static_available=static_available or tiles_live,
        static_availability=True if tiles_live else static_availability,
        hazard_tiles=binding.trigger_tiles,
        static_ambiguous=len(static_matches) > 1,
        runtime_match=bool(matches),
        object_ids=tuple(object_observation.local_id for object_observation in matches),
        runtime_locations=tuple(object_observation.location[1] for object_observation in matches),
        interaction_positions=interaction_positions,
        guard_current_value=guard_current_value,
        guard_active=guard_active,
    )
