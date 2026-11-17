import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import modules.map as map_module
from modules.map import MapMetadata, ObjectEvent
from modules.map_path import Direction
from modules.overworld import (
    ObjectObservation,
    TileObservation,
    _trainer_possible_locations,
    trainer_engagement_locations,
    trainer_hazard_locations,
    TriggerObservation,
    evaluate_trigger_condition,
    invalidate_shared_overworld_observation,
    prewarm_static_map_observation,
    perceive_overworld,
    OverworldObservationResult,
    OverworldObservationStatus,
    static_trainer_observations,
    static_pokemart_clerk_observations,
    static_blocked_object_coordinates,
)


def _object_event() -> ObjectEvent:
    data = bytearray(0x24)
    data[0] = 0x01  # active
    data[8] = 7  # local ID
    data[9] = 2  # map number
    data[10] = 1  # map group
    data[0x10:0x12] = (8).to_bytes(2, "little")  # x = 1
    data[0x12:0x14] = (9).to_bytes(2, "little")  # y = 2
    data[0x18:0x1A] = (1).to_bytes(2, "little")  # Down
    return ObjectEvent(bytes(data))


class TestOverworldPerception(unittest.TestCase):
    def test_live_map_header_overrides_stale_save_block_map(self):
        with (
            patch("modules.map.context", SimpleNamespace(rom=SimpleNamespace(id="test-rom"))),
            patch.dict(
                map_module._map_header_cache,
                {"test-rom": {(0, 10): b"outdoor", (2, 2): b"pokemon-center"}},
                clear=True,
            ),
            patch("modules.map.read_symbol", return_value=b"pokemon-center"),
        ):
            self.assertEqual(map_module.get_live_map_id(), (2, 2))

    def test_normal_trainer_hazards_follow_current_facing_line(self):
        map_id = (1, 2)
        tiles = tuple(
            TileObservation((map_id, (x, y)), False, frozenset(Direction), elevation=0)
            for x in range(5)
            for y in range(5)
        )
        trainer = ObjectObservation(
            1, (map_id, (1, 0)), facing="East", trainer_type="Normal", trainer_range=3, trainer_defeated=False
        )
        hazards = trainer_hazard_locations(trainer, tiles)
        self.assertEqual(
            hazards,
            frozenset({(map_id, (2, 0)), (map_id, (3, 0)), (map_id, (4, 0))}),
        )
        self.assertNotIn((map_id, (1, 1)), hazards)
        self.assertNotIn((map_id, (0, 0)), hazards)

    def test_normal_trainer_without_facing_keeps_conservative_hazards(self):
        map_id = (1, 2)
        tiles = tuple(
            TileObservation((map_id, (x, y)), False, frozenset(Direction), elevation=0)
            for x in range(5)
            for y in range(5)
        )
        trainer = ObjectObservation(
            1, (map_id, (1, 0)), facing=None, trainer_type="Normal", trainer_range=3, trainer_defeated=False
        )
        hazards = trainer_hazard_locations(trainer, tiles)
        self.assertIn((map_id, (1, 1)), hazards)
        self.assertIn((map_id, (0, 0)), hazards)
        self.assertEqual(len(hazards), 7)

    def test_unknown_runtime_facing_uses_rom_face_template_directions(self):
        map_id = (1, 2)
        tiles = tuple(
            TileObservation((map_id, (x, y)), False, frozenset(Direction), elevation=0)
            for x in range(5)
            for y in range(5)
        )
        trainer = ObjectObservation(
            1,
            (map_id, (2, 2)),
            facing="???",
            movement_type="FACE_UP_AND_RIGHT",
            trainer_type="Normal",
            trainer_range=2,
            trainer_defeated=False,
        )

        hazards = trainer_hazard_locations(trainer, tiles)

        self.assertEqual(
            hazards,
            frozenset(
                {
                    (map_id, (2, 1)),
                    (map_id, (2, 0)),
                    (map_id, (3, 2)),
                    (map_id, (4, 2)),
                }
            ),
        )
        self.assertNotIn((map_id, (2, 3)), hazards)
        self.assertNotIn((map_id, (1, 2)), hazards)

    def test_moving_trainer_hazard_covers_rom_movement_rectangle(self):
        map_id = (1, 2)
        tiles = tuple(
            TileObservation((map_id, (x, y)), False, frozenset(Direction), elevation=0)
            for x in range(7)
            for y in range(7)
        )
        trainer = ObjectObservation(
            1,
            (map_id, (3, 3)),
            trainer_type="See All Directions",
            trainer_range=1,
            trainer_defeated=False,
            movement_type="WANDER_AROUND",
            movement_range=(1, 1),
        )

        hazards = trainer_hazard_locations(trainer, tiles)

        # The current center is (3, 3), but a rectangular movement route can
        # put the trainer at (2, 2), making (1, 2) a live sight-line tile.
        self.assertIn((map_id, (1, 2)), hazards)
        # The same speculative envelope must not change the executable
        # interaction line used by an EngageTrainer goal.
        engagement = trainer_engagement_locations(trainer, tiles)
        self.assertNotIn((map_id, (1, 2)), engagement)

    def test_route_104_billy_sequence_uses_rom_perimeter_from_template_origin(self):
        map_id = (0, 19)
        tiles = tuple(
            TileObservation((map_id, (x, y)), False, frozenset(Direction), elevation=3)
            for x in range(15, 27)
            for y in range(60, 76)
        )
        billy = ObjectObservation(
            28,
            (map_id, (20, 70)),
            trainer_type="Normal",
            trainer_range=2,
            trainer_defeated=False,
            movement_type="WALK_SEQUENCE_DOWN_RIGHT_UP_LEFT",
            movement_range=(6, 5),
            movement_origin=(map_id, (18, 67)),
        )

        centers = _trainer_possible_locations(
            billy,
            {tile.location: tile for tile in tiles},
            set(),
        )

        self.assertIn((map_id, (18, 72)), centers)
        self.assertIn((map_id, (24, 72)), centers)
        self.assertIn((map_id, (24, 67)), centers)
        self.assertNotIn((map_id, (20, 70)), centers)
        self.assertNotIn((map_id, (20, 68)), centers)

    def test_moving_normal_trainer_avoidance_follows_each_rom_perimeter_segment(self):
        map_id = (0, 19)
        tiles = tuple(
            TileObservation((map_id, (x, y)), False, frozenset(Direction), elevation=3)
            for x in range(15, 27)
            for y in range(60, 76)
        )
        billy = ObjectObservation(
            28,
            (map_id, (18, 68)),
            facing="Down",
            trainer_type="Normal",
            trainer_range=2,
            trainer_defeated=False,
            movement_type="WALK_SEQUENCE_DOWN_RIGHT_UP_LEFT",
            movement_range=(6, 5),
            movement_origin=(map_id, (18, 67)),
        )

        hazards = trainer_hazard_locations(billy, tiles)

        # The west side of Billy's loop is unsafe while he walks south, and
        # the east side is unsafe while he walks north. AVOID must cover the
        # segment directions even though the current frame only faces south.
        self.assertIn((map_id, (17, 67)), hazards)
        self.assertIn((map_id, (24, 69)), hazards)
        self.assertIn((map_id, (20, 72)), hazards)
        # Billy cannot stand in the loop's interior, so his sight lines do
        # not turn that grass into a filled hazard rectangle.
        self.assertEqual(len(hazards), 30)
        self.assertFalse(
            any(
                (map_id, (x, y)) in hazards
                for x in range(19, 24)
                for y in range(68, 72)
            )
        )

    def test_defeated_trainer_has_no_hazards_and_objects_block_sight(self):
        map_id = (1, 2)
        tiles = tuple(
            TileObservation((map_id, (x, y)), False, frozenset(Direction)) for x in range(5) for y in range(5)
        )
        trainer = ObjectObservation(
            1, (map_id, (1, 0)), facing="East", trainer_type="Normal", trainer_range=3, trainer_defeated=False
        )
        blocker = ObjectObservation(2, (map_id, (3, 0)))
        hazards = trainer_hazard_locations(trainer, tiles, (blocker,))
        self.assertNotIn((map_id, (3, 0)), hazards)
        self.assertIn((map_id, (2, 0)), hazards)
        self.assertEqual(trainer_hazard_locations(replace(trainer, trainer_defeated=True), tiles), frozenset())

    def test_normal_trainer_engagement_uses_current_facing_line(self):
        map_id = (1, 2)
        tiles = tuple(
            TileObservation((map_id, (x, y)), False, frozenset(Direction))
            for x in range(5)
            for y in range(5)
        )
        trainer = ObjectObservation(
            1, (map_id, (2, 2)), facing="Down", trainer_type="Normal", trainer_range=3, trainer_defeated=False
        )

        engagement = trainer_engagement_locations(trainer, tiles)

        self.assertEqual(
            engagement,
            frozenset({(map_id, (2, 3)), (map_id, (2, 4))}),
        )
        self.assertNotIn((map_id, (0, 2)), engagement)

    def test_static_trainer_fallback_covers_unspawned_runtime_object(self):
        map_id = (11, 3)
        template = SimpleNamespace(
            kind="normal",
            local_id=3,
            local_coordinates=(2, 9),
            trainer_type="Normal",
            trainer_range=3,
            is_trainer_defeated=False,
            flag_id=0,
            movement_type="FACE_LEFT",
            script_symbol="RustboroCity_Gym_EventScript_Tommy",
            elevation=3,
        )
        fallback = static_trainer_observations(map_id, SimpleNamespace(objects=(template,)), ())
        self.assertEqual(len(fallback), 1)
        self.assertEqual(fallback[0].trainer_id, "trainer:(11, 3):3")
        tiles = tuple(
            TileObservation((map_id, (x, y)), False, frozenset(Direction), elevation=3)
            for x in range(5)
            for y in range(7, 12)
        )
        hazards = trainer_hazard_locations(fallback[0], tiles)
        self.assertIn((map_id, (1, 9)), hazards)
        self.assertNotIn((map_id, (3, 9)), hazards)
        self.assertNotIn((map_id, (2, 8)), hazards)

    def test_static_trainer_fallback_does_not_duplicate_runtime_object(self):
        map_id = (11, 3)
        template = SimpleNamespace(
            kind="normal",
            local_id=3,
            local_coordinates=(2, 9),
            trainer_type="Normal",
            trainer_range=3,
            is_trainer_defeated=False,
            flag_id=0,
            movement_type="FACE_LEFT",
            script_symbol="RustboroCity_Gym_EventScript_Tommy",
        )
        runtime = ObjectObservation(3, (map_id, (2, 9)), trainer_type="Normal")
        self.assertEqual(
            static_trainer_observations(map_id, SimpleNamespace(objects=(template,)), (runtime,)),
            (),
        )

    def test_unknown_static_defeat_state_retains_trainer_hazard(self):
        class UnknownDefeatTemplate:
            kind = "normal"
            local_id = 8
            local_coordinates = (2, 9)
            trainer_type = "Normal"
            trainer_range = 3
            flag_id = 0
            movement_type = "FACE_LEFT"
            script_symbol = "Route104_EventScript_LadyCindy"

            @property
            def is_trainer_defeated(self):
                raise RuntimeError("save block unavailable")

        map_id = (11, 3)
        fallback = static_trainer_observations(map_id, SimpleNamespace(objects=(UnknownDefeatTemplate(),)), ())
        self.assertEqual(len(fallback), 1)
        self.assertIsNone(fallback[0].trainer_defeated)
        tiles = tuple(
            TileObservation((map_id, (x, y)), False, frozenset(Direction), elevation=3)
            for x in range(5)
            for y in range(7, 12)
        )
        self.assertIn((map_id, (1, 9)), trainer_hazard_locations(fallback[0], tiles))

    def test_static_cut_tree_is_a_blocker_until_its_flag_is_set(self):
        cut_tree = SimpleNamespace(
            kind="normal",
            local_coordinates=(21, 6),
            script_symbol="EventScript_CutTree",
            flag_id=17,
        )
        already_cut = SimpleNamespace(
            kind="normal",
            local_coordinates=(24, 9),
            script_symbol="EventScript_CutTree",
            flag_id=18,
        )
        npc = SimpleNamespace(
            kind="normal",
            local_coordinates=(26, 6),
            script_symbol="Route116_EventScript_Janice",
            flag_id=0,
        )

        with patch(
            "modules.overworld.get_event_flag_by_number",
            side_effect=lambda flag_id: flag_id == already_cut.flag_id,
        ):
            blocked = static_blocked_object_coordinates(
                (0, 31), SimpleNamespace(objects=(cut_tree, already_cut, npc))
            )

        self.assertEqual(blocked, frozenset({cut_tree.local_coordinates}))

    def test_static_pokemart_clerk_fallback_preserves_counter_activation_geometry(self):
        map_id = (4, 4)
        template = SimpleNamespace(
            kind="normal",
            local_id=8,
            local_coordinates=(2, 2),
            script_symbol="OldaleTown_Mart_EventScript_Clerk",
            flag_id=0,
            movement_type="FACE_DOWN",
            elevation=3,
        )
        clerks = static_pokemart_clerk_observations(map_id, SimpleNamespace(objects=(template,)), ())
        self.assertEqual(len(clerks), 1)
        tiles = tuple(
            TileObservation(
                (map_id, (x, y)),
                False,
                frozenset(Direction),
                metatile_behavior=0x80 if (x, y) == (2, 3) else None,
            )
            for x in range(5)
            for y in range(5)
        )
        from modules.overworld import resolve_object_activation_positions

        requirements = resolve_object_activation_positions(clerks[0], clerks, tiles, (5, 5))
        self.assertEqual(dict(requirements)[(map_id, (2, 4))], Direction.North)

    def test_missing_avatar_is_explicitly_unavailable(self):
        with patch("modules.overworld.get_player_avatar", return_value=None):
            result = perceive_overworld()
        self.assertIsInstance(result, OverworldObservationResult)
        self.assertEqual(result.status, OverworldObservationStatus.UNAVAILABLE)
        self.assertEqual(result.reason, "player_avatar_unavailable")

    def test_malformed_avatar_coordinates_are_explicitly_malformed(self):
        avatar = SimpleNamespace(map_group_and_number=(1, 2), local_coordinates=None)
        with patch("modules.overworld.get_player_avatar", return_value=avatar):
            result = perceive_overworld()
        self.assertEqual(result.status, OverworldObservationStatus.MALFORMED)

    def test_unexpected_avatar_error_propagates(self):
        with patch("modules.overworld.get_player_avatar", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                perceive_overworld()

    def test_coordinate_trigger_condition_is_observable_without_script_interpretation(self):
        trigger = TriggerObservation(
            "coord:1:123:4",
            frozenset({((1, 2), (2, 8))}),
            condition_variable_number=123,
            condition_variable="LITTLEROOT_INTRO_STATE",
            condition_required_value=4,
            script_symbol="LittlerootTown_MaysHouse_1F_EventScript_GoSeeRoom",
        )
        self.assertTrue(evaluate_trigger_condition(trigger, 4))
        self.assertFalse(evaluate_trigger_condition(trigger, 3))
        self.assertIsNone(evaluate_trigger_condition(trigger, None))

    def test_object_observation_preserves_dynamic_and_interaction_metadata(self):
        object_observation = ObjectObservation(
            2,
            ((1, 2), (5, 5)),
            script="TrainerScript",
            previous_location=((1, 2), (5, 4)),
            movement_type="Walk Around",
            movement_action="Walk Normal Down",
            script_controlled=True,
            trainer_type="Normal",
            trainer_range=3,
            trainer_defeated=False,
        )
        self.assertNotEqual(object_observation.location, object_observation.previous_location)
        self.assertTrue(object_observation.script_controlled)
        self.assertEqual(object_observation.trainer_type, "Normal")
        self.assertFalse(object_observation.trainer_defeated)

    def test_any_facing_script_exposes_per_side_facing_requirements(self):
        map_id = (92, 7)
        map_data = MapMetadata(
            map_id,
            b"header",
            (3).to_bytes(4, "little") + (3).to_bytes(4, "little"),
            b"events",
            (),
            (),
            (),
            (
                SimpleNamespace(
                    local_coordinates=(1, 1),
                    kind="Script",
                    player_facing_direction="Any",
                    script_symbol="Generic_EventScript_Interact",
                ),
            ),
            (),
        )
        path_tiles = [
            SimpleNamespace(
                local_coordinates=(x, y),
                accessible_from_direction=[True] * 4,
                warps_to=None,
                traversal_cost=1,
            )
            for y in range(3)
            for x in range(3)
        ]
        with (
            patch("modules.overworld._get_map_metadata", return_value=SimpleNamespace(tiles=path_tiles)),
            patch("modules.overworld.get_map_metadata", return_value=map_data),
        ):
            prewarm_static_map_observation(map_id)

        trigger = next(
            trigger
            for trigger in __import__("modules.overworld", fromlist=["_static_map_observations"])
            ._static_map_observations[map_id]
            .triggers
            if trigger.script_symbol == "Generic_EventScript_Interact"
        )
        requirements = dict(trigger.activation_requirements)
        self.assertEqual(requirements[((map_id, (1, 2)))], Direction.North)
        self.assertEqual(requirements[((map_id, (1, 0)))], Direction.South)

    def test_map_connection_observation_uses_full_endpoint_coordinates(self):
        source_id, destination_id = (93, 1), (93, 2)
        tile = lambda coordinate: SimpleNamespace(
            local_coordinates=coordinate,
            accessible_from_direction=[True] * 4,
            warps_to=None,
            traversal_cost=1,
        )
        source = SimpleNamespace(
            map_size=(3, 2),
            warps=(),
            connections=(
                SimpleNamespace(
                    destination_map_group=destination_id[0],
                    destination_map_number=destination_id[1],
                    direction="North",
                    offset=0,
                ),
            ),
            objects=(),
            bg_events=(),
            coord_events=(),
        )
        destination = SimpleNamespace(
            map_size=(3, 2),
            warps=(),
            connections=(),
            objects=(),
            bg_events=(),
            coord_events=(),
        )
        with (
            patch(
                "modules.overworld._get_map_metadata",
                side_effect=lambda map_id: SimpleNamespace(
                    tiles=tuple(tile((x, y)) for y in range(2) for x in range(3))
                ),
            ),
            patch(
                "modules.overworld.get_map_metadata",
                side_effect=lambda map_id: source if map_id == source_id else destination,
            ),
        ):
            prewarm_static_map_observation(source_id)
        static = __import__("modules.overworld", fromlist=["_static_map_observations"])._static_map_observations[
            source_id
        ]
        self.assertTrue(any(t.kind == "map_connection" for t in static.transitions))

    def test_exterior_door_warp_exposes_adjacent_activation_tile(self):
        map_id = (94, 1)
        destination = (95, 2)
        door = (1, 1)
        activation = (1, 2)

        def tile(coordinate):
            accessible = [True] * 4 if coordinate == activation else [False] * 4
            return SimpleNamespace(
                local_coordinates=coordinate,
                accessible_from_direction=accessible,
                warps_to=(destination, (0, 0), Direction.North) if coordinate == door else None,
                traversal_cost=1,
                tile_type="Exterior Door" if coordinate == door else "",
            )

        warp_data = SimpleNamespace(
            local_coordinates=door,
            destination_location=SimpleNamespace(
                map_group=destination[0], map_number=destination[1], local_position=(0, 0)
            ),
        )
        path_map = SimpleNamespace(tiles=[tile((x, y)) for y in range(3) for x in range(3)])
        map_data = SimpleNamespace(
            map_size=(3, 3),
            warps=(warp_data,),
            connections=(),
            objects=(),
            coord_events=(),
            bg_events=(),
        )
        with (
            patch("modules.overworld._get_map_metadata", return_value=path_map),
            patch("modules.overworld.get_map_metadata", return_value=map_data),
        ):
            prewarm_static_map_observation(map_id)

        static = __import__("modules.overworld", fromlist=["_static_map_observations"])._static_map_observations[map_id]
        warp = static.warps[0]
        self.assertEqual(warp.activation_locations, frozenset({(map_id, activation)}))
        self.assertEqual(warp.activation_direction, Direction.North)
        self.assertNotIn((map_id, door), warp.activation_locations)

    def test_reuses_static_tiles_when_only_avatar_state_changes(self):
        map_id = (91, 7)
        map_data = MapMetadata(
            map_id,
            b"header",
            (2).to_bytes(4, "little") + (1).to_bytes(4, "little"),
            b"events",
            (),
            (),
            (),
            (),
            (),
        )
        path_tiles = [
            SimpleNamespace(
                local_coordinates=(x, 0),
                accessible_from_direction=[True] * 4,
                warps_to=None,
                traversal_cost=2 if x == 1 else 1,
            )
            for x in range(2)
        ]
        avatar = SimpleNamespace(
            map_group_and_number=map_id,
            local_coordinates=(0, 0),
            facing_direction="Down",
        )
        with (
            patch("modules.overworld.get_player_avatar", return_value=avatar),
            patch("modules.overworld._get_map_metadata", return_value=SimpleNamespace(tiles=path_tiles)),
            patch("modules.overworld.get_map_metadata", return_value=map_data),
            patch("modules.overworld.get_map_objects", return_value=[]),
            patch("modules.overworld.player_avatar_is_controllable", return_value=True),
        ):
            first = perceive_overworld()
            avatar.local_coordinates = (1, 0)
            # The test exercises static-tile reuse across passive reads; an
            # explicit boundary keeps that assertion independent of a live
            # emulator frame left by another test.
            invalidate_shared_overworld_observation()
            second = perceive_overworld()

        self.assertIs(first.tiles, second.tiles)
        self.assertIs(first.tiles[0], second.tiles[0])
        self.assertEqual(first.tiles[1].traversal_cost, 2)
        self.assertIs(first.tiles[1], second.tiles[1])
        self.assertEqual(first.player_coordinates, (0, 0))
        self.assertEqual(second.player_coordinates, (1, 0))

    def test_reuses_complete_passive_observation_within_emulator_frame(self):
        map_id = (123, 45)
        map_data = MapMetadata(
            map_id,
            b"header",
            (2).to_bytes(4, "little") + (1).to_bytes(4, "little"),
            b"events",
            (),
            (),
            (),
            (),
            (),
        )
        path_tiles = [
            SimpleNamespace(
                local_coordinates=(x, 0),
                accessible_from_direction=[True] * 4,
                warps_to=None,
                traversal_cost=1,
            )
            for x in range(2)
        ]
        avatar = SimpleNamespace(
            map_group_and_number=map_id,
            local_coordinates=(0, 0),
            facing_direction="Down",
        )
        frame = [10]
        emulator = SimpleNamespace(get_frame_count=lambda: frame[0])
        live_map = SimpleNamespace(map_id=map_id, source="test", candidates=(), header_fingerprint=None)
        with (
            patch("modules.overworld.context", SimpleNamespace(emulator=emulator, rom=None)),
            patch("modules.overworld.get_player_avatar", return_value=avatar),
            patch("modules.overworld.observe_live_map_identity", return_value=live_map),
            patch("modules.overworld._get_map_metadata", return_value=SimpleNamespace(tiles=path_tiles)),
            patch("modules.overworld.get_map_metadata", return_value=map_data),
            patch("modules.overworld.get_map_objects", return_value=[]) as get_map_objects,
            patch("modules.overworld.player_avatar_is_controllable", return_value=True),
            patch("modules.overworld.task_is_active", return_value=False),
            patch("modules.overworld.get_game_state_symbol", return_value="CB2_OVERWORLD"),
        ):
            invalidate_shared_overworld_observation()
            first = perceive_overworld()
            avatar.local_coordinates = (1, 0)
            second = perceive_overworld()

            self.assertIs(first, second)
            self.assertEqual(second.player_coordinates, (0, 0))
            self.assertEqual(get_map_objects.call_count, 1)

            frame[0] += 1
            third = perceive_overworld()

        self.assertIsNot(second, third)
        self.assertEqual(third.player_coordinates, (1, 0))
        self.assertEqual(get_map_objects.call_count, 2)

    def test_explicit_overworld_invalidation_forces_same_frame_reread(self):
        map_id = (124, 45)
        map_data = MapMetadata(
            map_id,
            b"header",
            (1).to_bytes(4, "little") + (1).to_bytes(4, "little"),
            b"events",
            (),
            (),
            (),
            (),
            (),
        )
        path_tile = SimpleNamespace(
            local_coordinates=(0, 0),
            accessible_from_direction=[True] * 4,
            warps_to=None,
            traversal_cost=1,
        )
        avatar = SimpleNamespace(
            map_group_and_number=map_id,
            local_coordinates=(0, 0),
            facing_direction="Down",
        )
        emulator = SimpleNamespace(get_frame_count=lambda: 11)
        live_map = SimpleNamespace(map_id=map_id, source="test", candidates=(), header_fingerprint=None)
        with (
            patch("modules.overworld.context", SimpleNamespace(emulator=emulator, rom=None)),
            patch("modules.overworld.get_player_avatar", return_value=avatar),
            patch("modules.overworld.observe_live_map_identity", return_value=live_map),
            patch("modules.overworld._get_map_metadata", return_value=SimpleNamespace(tiles=[path_tile])),
            patch("modules.overworld.get_map_metadata", return_value=map_data),
            patch("modules.overworld.get_map_objects", return_value=[]),
            patch("modules.overworld.player_avatar_is_controllable", return_value=True),
            patch("modules.overworld.task_is_active", return_value=False),
            patch("modules.overworld.get_game_state_symbol", return_value="CB2_OVERWORLD"),
        ):
            invalidate_shared_overworld_observation()
            first = perceive_overworld()
            avatar.local_coordinates = (1, 0)
            invalidate_shared_overworld_observation()
            second = perceive_overworld()

        self.assertIsNot(first, second)
        self.assertEqual(second.player_coordinates, (1, 0))

    def test_processes_real_object_event_without_kind_or_script_attributes(self):
        object_event = _object_event()
        map_id = (1, 2)
        map_data = MapMetadata(
            map_id,
            b"header",
            (3).to_bytes(4, "little") + (4).to_bytes(4, "little"),
            b"events",
            (),
            (),
            (),
            (),
            (),
        )
        template_map = SimpleNamespace(objects=[SimpleNamespace(local_id=7, script_symbol="Route101_EventScript_NPC")])
        path_tile = SimpleNamespace(
            local_coordinates=(1, 2),
            accessible_from_direction=[True, True, True, True],
            warps_to=None,
        )
        avatar = SimpleNamespace(
            map_group_and_number=map_id,
            local_coordinates=(0, 0),
            facing_direction="Down",
        )

        with (
            patch("modules.overworld.get_player_avatar", return_value=avatar),
            patch("modules.overworld._get_map_metadata", return_value=SimpleNamespace(tiles=[path_tile])),
            patch("modules.overworld.get_map_metadata", return_value=map_data),
            patch("modules.overworld.get_map_objects", return_value=[object_event]),
            patch("modules.overworld.player_avatar_is_controllable", return_value=True),
            patch(
                "modules.map.get_map_metadata",
                return_value=SimpleNamespace(
                    object_template=lambda local_id: (
                        template_map.objects[0] if local_id == template_map.objects[0].local_id else None
                    ),
                ),
            ),
        ):
            observation = perceive_overworld()

        self.assertEqual(len(observation.objects), 1)
        self.assertEqual(observation.objects[0].local_id, 7)
        self.assertEqual(observation.objects[0].script, "Route101_EventScript_NPC")
        self.assertIsNone(observation.objects[0].kind)
        self.assertEqual(observation.facing, Direction.South)


if __name__ == "__main__":
    unittest.main()


class TrainerHazardGeometryExactnessTests(unittest.TestCase):
    def test_exact_and_guessed_geometry(self):
        from modules.overworld import trainer_hazard_geometry_is_exact as exact

        self.assertTrue(exact("Normal", "FACE_UP_AND_RIGHT", None))
        self.assertTrue(exact("Normal", "WALK_SEQUENCE_DOWN_RIGHT_UP_LEFT", None))
        self.assertTrue(exact("Normal", "NONE", "Down"))
        self.assertTrue(exact("Normal", "WANDER_AROUND", None))
        self.assertTrue(exact("See All Directions", "NONE", None))
        self.assertFalse(exact("Normal", "NONE", None))
        self.assertFalse(exact("Normal", "NONE", "sideways"))
        self.assertFalse(exact("Normal", "WALK_UP_AND_DOWN", "Up"))
        self.assertFalse(exact(None, "FACE_UP", "Up"))


def test_the_tile_index_is_shared_within_a_frame_and_rebuilt_for_new_tiles():
    from modules.map_path import Direction
    from modules.overworld import ObjectObservation, TileObservation, _tile_index, trainer_hazard_locations

    map_id = (0, 18)

    def tiles_with_wall(wall):
        return tuple(
            TileObservation((map_id, (x, y)), (x, y) == wall, frozenset(Direction)) for x in range(8) for y in range(8)
        )

    trainer = ObjectObservation(
        1, (map_id, (1, 1)), script="T", facing="East", movement_type="FACE_RIGHT",
        trainer_type="Normal", trainer_range=5, trainer_defeated=False,
    )
    open_tiles = tiles_with_wall(None)
    assert _tile_index(open_tiles) is _tile_index(open_tiles)  # one index per tile collection
    open_hazard = trainer_hazard_locations(trainer, open_tiles, (trainer,))
    assert (map_id, (5, 1)) in open_hazard
    # A different tile collection (a wall at x=3) must not reuse the stale index.
    walled_hazard = trainer_hazard_locations(trainer, tiles_with_wall((3, 1)), (trainer,))
    assert (map_id, (2, 1)) in walled_hazard and (map_id, (5, 1)) not in walled_hazard
    assert trainer_hazard_locations(trainer, open_tiles, (trainer,)) == open_hazard
