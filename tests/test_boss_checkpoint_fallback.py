"""A boss with no Hoenn trigger binding (every FireRed/LeafGreen boss) still resolves its roster from the capability's own interaction."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.nuzlocke.resource_runtime import _boss_checkpoint


def _definition(interaction, target_map):
    return SimpleNamespace(semantic_target=SimpleNamespace(interaction_id=interaction, target_map=target_map))


def test_boss_without_a_binding_resolves_from_the_interaction_symbol():
    sentinel = object()
    with (
        patch(
            "modules.nuzlocke.game_data.capability_definition",
            return_value=_definition("PewterCity_Gym_EventScript_Brock", (6, 2)),
        ),
        patch("modules.trigger_bindings.get_trigger_binding", return_value=None),
        patch("modules.trainer_checkpoints.trainer_checkpoint_for_source", return_value=sentinel) as resolve,
    ):
        assert _boss_checkpoint("defeat_brock") is sentinel
    resolve.assert_called_once_with("trainer:(6, 2):0", script_symbol="PewterCity_Gym_EventScript_Brock")


def test_boss_without_an_interaction_or_map_stays_unresolved():
    with (
        patch("modules.nuzlocke.game_data.capability_definition", return_value=_definition(None, (6, 2))),
        patch("modules.trigger_bindings.get_trigger_binding", return_value=None),
    ):
        assert _boss_checkpoint("defeat_brock") is None
