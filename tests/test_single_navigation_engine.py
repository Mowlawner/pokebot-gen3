"""Campaign code walks with the goal-aware navigator only (``AgentControlLoop`` / ``plan_with_world_navigation``).

The legacy single-map A* (``map_path.calculate_path`` behind ``navigate_to`` / ``follow_path`` / ``walk_one_tile``) belongs to the farming and
hunting modes (and ``pokecenter_loop``, the shared Center loop of ``level_grind`` and ``item_steal``). It does not follow warps, does not avoid
unbattled trainers' sight lines and has no ``TrainerMode``, so the contract that ``TrainerMode.AVOID`` is never silently downgraded cannot hold
on it. The campaign has none left; this fails if any campaign file calls it again.
"""

import ast
from pathlib import Path

LEGACY = {"navigate_to", "calculate_path", "follow_path", "walk_one_tile", "follow_waypoints"}


def campaign_files():
    return sorted(Path("modules/nuzlocke").rglob("*.py")) + [Path("modules/modes/campaign.py")]


def legacy_calls(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            if name in LEGACY:
                yield node.lineno


def test_campaign_code_makes_no_legacy_walker_calls():
    offenders = [f"{path.as_posix()}:{line}" for path in campaign_files() for line in legacy_calls(path)]
    assert (
        not offenders
    ), f"campaign code must walk with the goal-aware navigator (campaign_walk.walk_to_tile / AgentControlLoop): {offenders}"


def test_the_campaign_preparation_loop_is_not_the_shared_legacy_center_loop():
    """The shared loop (``PokecenterLoopController``) walks with the legacy engine; the campaign's loop must stay a separate class."""

    from modules.modes.util.pokecenter_loop import PokecenterLoopController
    from modules.nuzlocke.campaign_preparation_loop import CampaignPreparationLoopController

    assert not issubclass(CampaignPreparationLoopController, PokecenterLoopController)


def test_the_campaign_walk_helper_builds_a_trainer_safe_goal(monkeypatch):
    from modules import agent_control
    from modules.goals import EncounterMode, TrainerMode
    from modules.nuzlocke.campaign_walk import walk_to_tile

    seen = {}

    class Loop:
        def __init__(self, observe, goal):
            seen["goal"] = goal

        def run(self):
            return iter(())

    monkeypatch.setattr(agent_control, "AgentControlLoop", Loop)
    list(walk_to_tile((0, 19), [4, 5]))
    goal = seen["goal"]
    assert goal.target.location == ((0, 19), (4, 5))
    assert goal.constraints.trainer_mode is TrainerMode.AVOID and goal.encounter_mode is EncounterMode.AVOID
