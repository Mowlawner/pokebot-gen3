"""Asynchronous and synchronous planning routes reach the same decisions on the perf-bench states (emulator tier).

Each state is run twice by ``tools/frame_bench.py``'s child, the live bot headless at speed 0: once with planning held while route tables build
on the worker (the live default) and once with ``POKEBOT_SYNC_PLANNING_ROUTES=1`` (tables built in the planning call). Every campaign planning
decision is recorded with a digest of its whole input (``plan_campaign``'s ``CampaignState``; a preparation goal's arguments and overworld
snapshot; the per-process session id is left out). For every input both runs saw, the decision must be identical. What may differ is when
it was made, and so which inputs a run reaches: the held run makes its first decision a few hundred frames later, after the loaded state
has settled (a step in progress finished, the event history read), and a battle then starts on a different frame.

The states are local (``.ss1`` files are never committed): set ``POKEBOT_PERF_STATES`` to their directory, by default
``~/nuzbot-supervised/perf_states``; each needs its ``.nuzlocke_events.json`` companion and the ``perf_firered`` profile.
"""

import os
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.emulator

ROOT = Path(__file__).resolve().parents[1]
STATES = Path(os.environ.get("POKEBOT_PERF_STATES", Path.home() / "nuzbot-supervised" / "perf_states"))
SOURCE_PROFILE = ROOT / "profiles" / "perf_firered"
FRAMES = int(os.environ.get("POKEBOT_PERF_EQUIVALENCE_FRAMES", "7200"))


def _states():
    if not STATES.is_dir():
        return []
    return sorted(path for path in STATES.glob("*.ss1") if Path(f"{path}.nuzlocke_events.json").exists())


def _decisions(state: Path, sync: bool) -> list[dict]:
    sys.path.insert(0, str(ROOT / "tools"))
    import frame_bench

    # One hash seed for both runs: a set's repr (the captured species) follows it, and it is part of the input digest.
    env = {"PYTHONHASHSEED": "0", "POKEBOT_BENCH_DECISIONS": "1", "POKEBOT_SYNC_PLANNING_ROUTES": "1" if sync else "0"}
    result = frame_bench.run_once(state, SOURCE_PROFILE, FRAMES, False, 1200, extra_env=env)
    return result.get("decisions", [])


def _by_input(entries) -> dict:
    table: dict = {}
    for entry in entries:
        table.setdefault((entry["kind"], entry["input"]), set()).add(repr(entry["decision"]))
    return table


@pytest.mark.skipif(
    not _states() or not SOURCE_PROFILE.is_dir(), reason="perf-bench states or the perf_firered profile are not here"
)
@pytest.mark.parametrize("state", _states(), ids=lambda path: getattr(path, "stem", "no-perf-states"))
def test_async_and_sync_planning_reach_the_same_decision_for_every_shared_input(state):
    held = _decisions(state, sync=False)
    called = _decisions(state, sync=True)
    called_again = _decisions(state, sync=True)  # the noise floor: what two runs of one mode have in common
    assert {entry["mode"] for entry in held} <= {"async"}
    assert {entry["mode"] for entry in called + called_again} <= {"sync"}

    held_table, called_table, again_table = _by_input(held), _by_input(called), _by_input(called_again)
    shared = held_table.keys() & (called_table.keys() | again_table.keys())
    for key in sorted(shared):
        # Every decision the held run made for an input is one the synchronous runs made for that same input.
        reference = called_table.get(key, set()) | again_table.get(key, set())
        assert held_table[key] <= reference, (key, held_table[key], reference)

    # A state whose two synchronous runs share an input must share one with the held run too. A state that starts in a battle shares
    # none even between two synchronous runs (the battle's length, and so the party after it, varies from run to run), so it can only
    # show that nothing conflicts.
    if called_table.keys() & again_table.keys():
        assert shared, f"no input in common with the held run: async {len(held_table)} inputs, sync {len(called_table)}"
