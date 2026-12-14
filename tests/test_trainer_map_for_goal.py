"""A promoted route trainer's map comes from its id, not from the objective's destination (supervised runs 10-13: James, Woods vs Rustboro)."""

from types import SimpleNamespace

import pytest

from modules.goals import EngageTrainer, GoalConstraints, NavigationGoal, TrainerMode
from modules.nuzlocke.campaign_controller import CampaignController

RUSTBORO = (0, 3)
WOODS = (24, 11)


@pytest.fixture(autouse=True)
def _calvin_registered(monkeypatch):
    """These tests exercise the registry mechanisms with a hand-built Calvin; production derives him from geometry."""

    from tests.checkpoint_fixtures import register_calvin

    register_calvin(monkeypatch)


def controller_for(destination):
    controller = CampaignController.__new__(CampaignController)
    controller.last_selection = SimpleNamespace(objective=SimpleNamespace(destination=destination))
    return controller


@pytest.mark.parametrize("trainer_id", ["trainer:(24, 11):10", "trainer:Petalburg Woods (24, 11):10"])
def test_a_route_trainers_map_is_the_one_its_id_names_not_the_objectives_destination(trainer_id):
    controller = controller_for((RUSTBORO, (10, 10)))
    goal = NavigationGoal(EngageTrainer(trainer_id), constraints=GoalConstraints(trainer_mode=TrainerMode.ENGAGE))
    assert controller._trainer_map_for_goal(goal, trainer_id) == WOODS  # the Woods, where James stands


def test_a_registry_story_trainer_still_resolves_and_an_unparseable_id_falls_back_to_the_objective():
    from modules.trainer_checkpoints import KNOWN_TRAINER_CHECKPOINTS

    registry = next(cp for cp in KNOWN_TRAINER_CHECKPOINTS if cp.trainer_affordance_id == "trainer:(0, 17):2")
    assert (
        controller_for((RUSTBORO, (1, 1)))._trainer_map_for_goal(None, registry.trainer_affordance_id)
        == registry.map_id
    )
    # a script-owned id has no map in its text and is not a registry trainer: the objective's destination is the only hint left
    assert controller_for((WOODS, (4, 14)))._trainer_map_for_goal(None, "devon_goods_researcher") == WOODS
    assert controller_for(RUSTBORO)._trainer_map_for_goal(None, "no_such_trainer") == RUSTBORO
