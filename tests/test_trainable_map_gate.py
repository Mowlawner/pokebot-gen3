"""The training map must be one the member being trained can train on, checked before travelling (run 55: Route 116)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import resource_runtime as rr
from modules.nuzlocke.campaign_preparation_loop import TrainingMapUnsafe

PLANNED = (0, 31)


def option(map_id, finish_limited=False):
    return SimpleNamespace(map_id=map_id, finish_limited=finish_limited)


def run_gate(here, others):
    trainee = SimpleNamespace(nickname="Janina", level=4, species=SimpleNamespace(name="Zigzagoon"))
    living = SimpleNamespace(is_egg=False, current_hp=10)
    with (
        patch.object(rr, "get_party", return_value=[living]),
        patch.object(rr, "_training_trainee_and_partners", return_value=(trainee, [])),
        patch("modules.nuzlocke.wild_threat.land_encounters_for_map", return_value=(object(),)),
        patch("modules.nuzlocke.training_maps.rank_training_maps", return_value=tuple(here)),
        patch("modules.nuzlocke.training_maps.choose_training_map_options", return_value=tuple(others)),
    ):
        rr._require_map_the_trainee_can_train(PLANNED)


def test_a_map_the_trainee_can_finish_fights_on_passes():
    run_gate([option(PLANNED)], [])


def test_a_map_with_no_line_for_the_trainee_is_refused_so_the_switch_loop_picks_another():
    with pytest.raises(TrainingMapUnsafe, match="Janina.*no safe line"):
        run_gate([], [option((0, 17))])


def test_a_slow_map_is_refused_only_when_a_better_one_is_nearby():
    with pytest.raises(TrainingMapUnsafe, match="cannot finish"):
        run_gate([option(PLANNED, finish_limited=True)], [option((0, 17))])
    run_gate([option(PLANNED, finish_limited=True)], [option((0, 17), finish_limited=True)])  # nowhere does better: stay
    run_gate([option(PLANNED, finish_limited=True)], [])
