"""Ask the real cross-map planner for a route from the Petalburg Woods south exit to Rustboro, offline, in each trainer and encounter mode.

Usage: PYTHONPATH=. python tools/repro_woods_route.py   (uses the pokeemerald tree from modules/local_settings.py for the Woods tile data)

Supervised run 7 completed the Woods scene and then cycled between the Woods south exit and Route 104. This reproduces the planner side: trainers
IGNORED gives a sensible route (Woods, Route 104, Rustboro); trainers AVOIDED gives "No legal route" even with no live trainer present, because
the static ROM trainer templates (James, at least) cut the only path to the north exit. The bot's fallback then explores exits and cycles.
"""

import sys
import time
from tools.profile_map_build import boot

boot("diag_prep1_20261105")
from modules.goals import GoalConstraints, NavigationGoal, SemanticTarget, TrainerMode, EncounterMode
from modules.navigation import NavigationWorld, plan_with_world_navigation
from modules.overworld import TriggerObservation
from modules.nuzlocke.tile_geometry import load_world
from modules.map_path import Direction
from modules.local_settings import pret_source_tree

WOODS = (24, 11)
R104 = (0, 19)
RUSTBORO = (0, 3)
tg = load_world(str(pret_source_tree("emerald")), ["PetalburgWoods"])
g = tg.grids["MAP_PETALBURG_WOODS"]
ALL = [(0, 1), (0, -1), (1, 0), (-1, 0)]


def sight(x, y, rng):
    out = set()
    for dx, dy in ALL:
        for k in range(0, rng + 1):
            t = (x + dx * k, y + dy * k)
            if t in g.blocked or not (0 <= t[0] < g.width and 0 <= t[1] < g.height):
                break
            out.add(t)
    return frozenset((WOODS, t) for t in out)


def trainer(oid, x, y):
    tiles = sight(x, y, 3)
    return TriggerObservation(
        trigger_id=f"trainer:(24, 11):{oid}",
        locations=frozenset({(WOODS, (x, y))}),
        kind="trainer",
        affordance_id=f"trainer:(24, 11):{oid}",
        hazard_locations=tiles,
        hazard_kind="trainer",
        engagement_locations=tiles,
    )


def run(label, trainer_mode, encounter_mode, triggers, start):
    world = NavigationWorld(tiles={}, triggers=tuple(triggers), facing=Direction.South)
    goal = NavigationGoal(
        SemanticTarget.map(RUSTBORO),
        constraints=GoalConstraints(trainer_mode=trainer_mode),
        encounter_mode=encounter_mode,
    )
    t = time.perf_counter()
    try:
        result = plan_with_world_navigation(world, start, goal, caller="offline")
        plan = result[0] if isinstance(result, tuple) else result
        seq = []
        for a in plan.actions:
            loc = getattr(a, "destination", None) or getattr(a, "end", None) or getattr(a, "target", None)
            m = loc[0] if loc else None
            if m is not None and (not seq or seq[-1] != m):
                seq.append(m)
        kinds = sorted(
            {
                getattr(a, "transition_kind", None) or getattr(getattr(a, "action_type", None), "name", None)
                for a in plan.actions
            },
            key=str,
        )
        print(f"{label}: PLAN {len(plan.actions)} actions, maps {seq[:8]} ({time.perf_counter()-t:.2f}s)")
    except Exception as error:
        print(f"{label}: {type(error).__name__}: {str(error)[:110]}")


start = (WOODS, (17, 37))
james = [trainer(10, 4, 14)]
for tm in (TrainerMode.IGNORE, TrainerMode.AVOID):
    for em in (EncounterMode.IGNORE, EncounterMode.AVOID):
        run(f"trainers={tm.name:6} encounters={em.name:6} no trainer present ", tm, em, [], start)
        run(f"trainers={tm.name:6} encounters={em.name:6} James present      ", tm, em, james, start)
