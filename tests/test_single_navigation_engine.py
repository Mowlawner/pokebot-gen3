"""Campaign code walks with the goal-aware navigator only (``AgentControlLoop`` / ``plan_with_world_navigation``).

The legacy single-map A* (``map_path.calculate_path`` behind ``navigate_to`` / ``follow_path`` / ``walk_one_tile``) belongs to the farming and
hunting modes. It does not follow warps, does not avoid unbattled trainers' sight lines and has no ``TrainerMode``, so the contract that
``TrainerMode.AVOID`` is never silently downgraded cannot hold on it. Campaign code still has the touchpoints below; this fails if any file
gains one, and fails if a listed file loses one without the list shrinking (so the list only ever gets shorter).
"""

import ast
from pathlib import Path

LEGACY = {"navigate_to", "calculate_path", "follow_path", "walk_one_tile", "follow_waypoints"}

# file -> number of legacy walker calls (and why they are still there)
LEGACY_CALLS_IN_CAMPAIGN_CODE = {
    "modules/nuzlocke/resource_runtime.py": 1,  # the door tile inside a Pokemon Center (short, trainer-free)
    "modules/nuzlocke/campaign_preparation_loop.py": 2,  # default travel fallback and the Center door exit (the campaign passes its own travel handler)
    "modules/modes/util/pokecenter_loop.py": 2,  # the base loop door exit and encounter-spot walk (the campaign loop overrides the latter)
}


def campaign_files():
    files = sorted(Path("modules/nuzlocke").rglob("*.py")) + [Path("modules/modes/campaign.py"), Path("modules/modes/util/pokecenter_loop.py")]
    return [path for path in files if path.exists()]


def legacy_calls(path: Path) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            if name in LEGACY:
                count += 1
    return count


def test_campaign_code_has_no_new_legacy_walker_calls():
    counts = {path.as_posix(): legacy_calls(path) for path in campaign_files()}
    grew = {key: (counts[key], LEGACY_CALLS_IN_CAMPAIGN_CODE.get(key, 0)) for key in counts if counts[key] > LEGACY_CALLS_IN_CAMPAIGN_CODE.get(key, 0)}
    assert not grew, f"campaign code must walk with the goal-aware navigator; (now, allowed) per file: {grew}"


def test_the_allowance_shrinks_when_a_touchpoint_is_migrated():
    counts = {path.as_posix(): legacy_calls(path) for path in campaign_files()}
    stale = {key: (counts.get(key, 0), allowed) for key, allowed in LEGACY_CALLS_IN_CAMPAIGN_CODE.items() if counts.get(key, 0) < allowed}
    assert not stale, f"fewer legacy calls than allowed; lower the number in LEGACY_CALLS_IN_CAMPAIGN_CODE: {stale}"
