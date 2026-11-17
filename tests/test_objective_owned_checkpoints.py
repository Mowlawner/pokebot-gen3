from types import SimpleNamespace

from modules.nuzlocke.campaign_objectives import initial_emerald_campaign
from modules.trainer_checkpoints import completion_fact_name, objective_owned_checkpoints


def _objective(objective_id):
    return next(item for item in initial_emerald_campaign() if item.objective_id == objective_id)


def test_each_scripted_battle_objective_resolves_its_own_checkpoint_from_the_clearance_fact():
    expected = {
        "complete_intro_rival": "route103:intro_rival",
        "complete_petalburg_woods": "petalburg_woods:aqua_grunt",
        "recover_devon_goods": "rusturf_tunnel:aqua_grunt",
    }
    for objective_id, checkpoint_id in expected.items():
        assert [c.checkpoint_id for c in objective_owned_checkpoints(_objective(objective_id))] == [checkpoint_id]


def test_objectives_without_a_registered_battle_own_no_checkpoint():
    # The gym battle has no registry checkpoint, and ordinary objectives never own one.
    for objective_id in ("defeat_roxanne", "set_text_speed", "complete_petalburg_wally", "obtain_starter"):
        assert objective_owned_checkpoints(_objective(objective_id)) == ()


def test_the_completion_fact_name_comes_from_the_predicate_id_only():
    assert completion_fact_name(SimpleNamespace(predicate_id="campaign_fact:petalburg_woods_scene_complete")) == (
        "petalburg_woods_scene_complete"
    )
    assert completion_fact_name(SimpleNamespace(predicate_id="birch_lab_handoff_complete")) is None
    assert completion_fact_name(None) is None
