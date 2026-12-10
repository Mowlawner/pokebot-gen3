from types import SimpleNamespace
from unittest.mock import patch

from modules.map_data import MapRSE
from modules.trainer_checkpoints import (
    PETALBURG_WOODS_AQUA_GRUNT,
    ROUTE103_INTRO_RIVAL,
    RUSTURF_TUNNEL_AQUA_GRUNT,
    known_moves_for_battle,
    trainer_checkpoint_for_battle,
    trainer_checkpoint_for_id,
    trainer_checkpoint_for_source,
)
from modules.trainer_catalog import CatalogPokemon, CatalogTrainer
from tests.checkpoint_fixtures import ROUTE102_FIRST_POOCHYENA


def registry_with_calvin():
    """The registry no longer lists Calvin (his gate is derived); these tests exercise the registry fallback with a hand-built entry."""

    import modules.trainer_checkpoints as module

    return patch.object(
        module, "KNOWN_TRAINER_CHECKPOINTS", (*module.KNOWN_TRAINER_CHECKPOINTS, ROUTE102_FIRST_POOCHYENA)
    )


def test_route102_first_poochyena_checkpoint_is_version_specific_and_known():
    with registry_with_calvin():
        assert trainer_checkpoint_for_id(ROUTE102_FIRST_POOCHYENA.trainer_affordance_id) is ROUTE102_FIRST_POOCHYENA
    assert ROUTE102_FIRST_POOCHYENA.map_id == MapRSE.ROUTE102.value
    assert ROUTE102_FIRST_POOCHYENA.trainer_affordance_id == f"trainer:{MapRSE.ROUTE102.value}:2"
    assert ROUTE102_FIRST_POOCHYENA.party[0].species == "Poochyena"
    assert ROUTE102_FIRST_POOCHYENA.party[0].level == 5
    assert ROUTE102_FIRST_POOCHYENA.party[0].moves == ("Tackle", "Howl")


def test_route102_checkpoint_can_match_a_battle_by_map_species_and_level():
    opponent = SimpleNamespace(species=SimpleNamespace(name="Poochyena"), level=5)
    with registry_with_calvin(), patch(
        "modules.player.get_player_avatar",
        return_value=SimpleNamespace(map_group_and_number=MapRSE.ROUTE102.value),
    ):
        checkpoint = trainer_checkpoint_for_battle(SimpleNamespace(is_trainer_battle=True), opponent)
        moves = known_moves_for_battle(SimpleNamespace(is_trainer_battle=True), opponent)

    assert checkpoint is ROUTE102_FIRST_POOCHYENA
    assert moves == ("Tackle", "Howl")


class _Reader:
    """The live save values the rival's script branches on (see ``modules/scene_battles.py``)."""

    def __init__(self, gender=None, starter=None):
        self._gender, self._starter = gender, starter

    def gender(self):
        return self._gender

    def var(self, name):
        return self._starter if name.removeprefix("VAR_") == "STARTER_MON" else None

    def flag(self, name):
        return None

    def flag_number(self, number):
        return None


def _rival_catalog(**by_trainer_const):
    """A trainer catalog with one record at each derived trainer id (the ids come from the derived artifact, not from here)."""

    from modules.scene_battles import load_scene_battles

    rival = next(scene for scene in load_scene_battles("pokeemerald") if "Route103_EventScript_Rival" in scene.scripts)
    ids = {variant.trainer: variant.trainer_id for variant in rival.variants}
    catalog = [None] * (max(ids.values()) + 1)
    for trainer_const, (name, species_index) in by_trainer_const.items():
        catalog[ids[trainer_const]] = CatalogTrainer(
            trainer_id=ids[trainer_const],
            name=name,
            trainer_class=1,
            encounter_music=0,
            gender=1,
            party_flags=2,
            ai_flags=0,
            party=(CatalogPokemon(species_index, 5, moves=(33, 45, 0, 0)),),
        )
    return tuple(catalog)


def _resolve_rival(reader, catalog):
    with (
        patch("modules.trainer_catalog.active_trainer_catalog", return_value=catalog),
        patch("modules.scene_battles.LiveSceneReader", lambda: reader),
        patch(
            "modules.pokemon.get_species_by_index", side_effect=lambda index: SimpleNamespace(name=f"Species{index}")
        ),
        patch(
            "modules.pokemon.get_move_by_index",
            side_effect=lambda index: SimpleNamespace(name={33: "Tackle", 45: "Growl"}[index]),
        ),
    ):
        return trainer_checkpoint_for_source(ROUTE103_INTRO_RIVAL.trainer_affordance_id)


def test_intro_rival_checkpoint_resolves_the_roster_of_the_branch_the_save_selects():
    catalog = _rival_catalog(TRAINER_MAY_ROUTE_103_TREECKO=("May", 1), TRAINER_BRENDAN_ROUTE_103_MUDKIP=("Brendan", 2))
    may = _resolve_rival(_Reader("MALE", 0), catalog)
    assert may is not None and may.source == "active_rom" and may.party[0].species == "Species1"
    assert (
        may.checkpoint_id == "route103:intro_rival"
        and may.mandatory
        and may.clearance_fact == "intro_rival_battle_complete"
    )
    brendan = _resolve_rival(_Reader("FEMALE", 2), catalog)
    assert brendan is not None and brendan.party[0].species == "Species2"


def test_intro_rival_roster_is_not_guessed_when_the_starter_cannot_be_read():
    """Three branches remain for a known gender; the resolver must not pick one."""

    catalog = _rival_catalog(TRAINER_MAY_ROUTE_103_TREECKO=("May", 1))
    with patch("modules.memory.read_symbol", return_value=b""):
        assert _resolve_rival(_Reader("MALE", None), catalog) is None


def test_source_resolution_reads_long_ordinary_trainer_wrappers():
    trainer = CatalogTrainer(
        trainer_id=21,
        name="Lady Cindy",
        trainer_class=1,
        encounter_music=0,
        gender=1,
        party_flags=2,
        ai_flags=0,
        party=(CatalogPokemon(1, 7, moves=(33, 45, 0, 0)),),
    )
    catalog = (None,) * 21 + (trainer,)
    calls = []

    def read_script(_name, **kwargs):
        calls.append(kwargs)
        return b"\x01" * 80 + b"\x5c\x15\x00"

    with (
        patch("modules.trainer_catalog.active_trainer_catalog", return_value=catalog),
        patch("modules.memory.read_symbol", side_effect=read_script),
        patch("modules.pokemon.get_species_by_index", return_value=SimpleNamespace(name="Poochyena")),
        patch(
            "modules.pokemon.get_move_by_index",
            side_effect=lambda index: SimpleNamespace(name={33: "Tackle", 45: "Growl"}[index]),
        ),
    ):
        checkpoint = trainer_checkpoint_for_source(
            "trainer:(0, 17):7",
            script_symbol="Route102_EventScript_LadyCindy",
        )

    assert checkpoint is not None
    assert checkpoint.display_name == "Lady Cindy"
    assert calls and calls[0]["size"] >= 128


def test_script_owned_story_checkpoints_resolve_the_active_rom_roster():
    trainer = CatalogTrainer(
        trainer_id=21,
        name="Aqua Grunt",
        trainer_class=1,
        encounter_music=0,
        gender=0,
        party_flags=2,
        ai_flags=0,
        party=(CatalogPokemon(1, 9, moves=(33, 45, 0, 0)),),
    )
    catalog = (None,) * 21 + (trainer,)

    with (
        patch("modules.trainer_catalog.active_trainer_catalog", return_value=catalog),
        patch("modules.memory.read_symbol", return_value=b"\x5c\x15\x00"),
        patch("modules.pokemon.get_species_by_index", return_value=SimpleNamespace(name="Poochyena")),
        patch(
            "modules.pokemon.get_move_by_index",
            side_effect=lambda index: SimpleNamespace(name={33: "Tackle", 45: "Growl"}[index]),
        ),
    ):
        woods = trainer_checkpoint_for_source(
            PETALBURG_WOODS_AQUA_GRUNT.trainer_affordance_id,
            script_symbol="PetalburgWoods_EventScript_DevonResearcherLeft",
        )
        tunnel = trainer_checkpoint_for_source(
            RUSTURF_TUNNEL_AQUA_GRUNT.trainer_affordance_id,
            script_symbol="RusturfTunnel_EventScript_Grunt",
        )

    for checkpoint, expected_id in (
        (woods, PETALBURG_WOODS_AQUA_GRUNT.checkpoint_id),
        (tunnel, RUSTURF_TUNNEL_AQUA_GRUNT.checkpoint_id),
    ):
        assert checkpoint is not None
        assert checkpoint.checkpoint_id == expected_id
        assert checkpoint.source == "active_rom"
        assert checkpoint.rom_trainer_id == 21
        assert checkpoint.party[0].species == "Poochyena"
        assert checkpoint.party[0].moves == ("Tackle", "Growl")


def test_live_battle_uses_rom_trainer_catalog_before_static_registry():
    record = CatalogTrainer(
        trainer_id=12,
        name="Leader Roxanne",
        trainer_class=1,
        encounter_music=0,
        gender=0,
        party_flags=2,
        ai_flags=0,
        party=(CatalogPokemon(1, 10, moves=(33, 45, 0, 0)),),
    )
    opponent = SimpleNamespace(
        species=SimpleNamespace(name="Geodude"),
        level=10,
        party_index=0,
    )
    with (
        patch("modules.trainer_catalog.active_trainer_catalog", return_value=(None,) * 12 + (record,)),
        patch("modules.memory.read_symbol", return_value=b"\x0c\x00"),
        patch("modules.pokemon.get_species_by_index", return_value=SimpleNamespace(name="Geodude")),
        patch(
            "modules.pokemon.get_move_by_index",
            side_effect=lambda index: SimpleNamespace(name={33: "Tackle", 45: "Rock Tomb"}[index]),
        ),
        patch(
            "modules.player.get_player_avatar",
            return_value=SimpleNamespace(map_group_and_number=MapRSE.ROUTE116.value),
        ),
    ):
        checkpoint = trainer_checkpoint_for_battle(SimpleNamespace(is_trainer_battle=True), opponent)
        moves = known_moves_for_battle(SimpleNamespace(is_trainer_battle=True), opponent)

    assert checkpoint is not None
    assert checkpoint.source == "active_rom"
    assert checkpoint.rom_trainer_id == 12
    assert checkpoint.party[0].moves == ("Tackle", "Rock Tomb")
    assert moves == ("Tackle", "Rock Tomb")
