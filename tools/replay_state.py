"""Load a captured emulator state offline and re-run the campaign's planners against it.

Usage: PYTHONPATH=. python tools/replay_state.py PROFILE [STATE.ss1] [--frames N] [--recovery] [--widen N]

PROFILE is a profile directory name under ``profiles/`` (a supervised run's copy is fine). Without STATE the newest ``*_at_stall_*.ss1`` in
the profile's ``states`` folder is used (the bot saves one when ``CAMPAIGN_NO_PROGRESS`` first fires; ``POKEBOT_CAPTURE_STALL=0`` turns that off),
else the newest state of any kind. The emulator runs in test mode and nothing is saved.

It prints where the player is and the party, and with ``--recovery`` runs the real recovery planner (``prepare_route_recovery`` then
``plan_route_recovery``) at widening levels 0..``--widen`` and prints each Center candidate's outcome, which is what the Route 104 stall
needed: the failing state, then one command.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def newest_state(profile_dir: Path) -> Path | None:
    states = profile_dir / "states"
    stall = sorted(states.glob("*_at_stall_*.ss1"), key=lambda path: path.stat().st_mtime)
    if stall:
        return stall[-1]
    any_state = sorted(states.glob("*.ss1"), key=lambda path: path.stat().st_mtime)
    return any_state[-1] if any_state else None


def describe_party() -> list[str]:
    from modules.pokemon_party import get_party

    return [
        f"{pokemon.species.name} Lv{pokemon.level} {pokemon.current_hp}/{pokemon.total_hp}"
        for pokemon in get_party()
        if not pokemon.is_empty
    ]


def run_recovery(widen_levels: int) -> None:
    import modules.nuzlocke.resource_runtime as rr

    for widen in range(widen_levels + 1):
        request = rr.prepare_route_recovery(critical=True, widen=widen)
        if not hasattr(request, "ordered_sources"):
            print(f"widen={widen}: no request ({getattr(request, 'observation_error', None)})")
            continue
        maps = sorted(map_id for map_id, _ in request.static_tile_catalog)
        try:
            result = rr.plan_route_recovery(request)
        except Exception as error:  # the planner reports "no route" by raising; print it
            print(f"widen={widen}: catalog maps={maps}\n  FAILED {type(error).__name__}: {str(error)[:300]}")
            continue
        print(
            f"widen={widen}: catalog maps={maps}\n  OK available={result.observation_available} center={getattr(result, 'center_available', None)}"
        )
        for diagnostic in result.candidate_diagnostics:
            print(f"  {getattr(diagnostic, 'outcome', None)}: {str(getattr(diagnostic, 'reason', ''))[:160]}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("profile")
    parser.add_argument("state", nargs="?")
    parser.add_argument("--frames", type=int, default=60)
    parser.add_argument("--recovery", action="store_true")
    parser.add_argument("--widen", type=int, default=2)
    args = parser.parse_args(argv)

    profile_dir = Path("profiles") / args.profile
    state_path = Path(args.state) if args.state else newest_state(profile_dir)
    if state_path is None or not state_path.exists():
        print(f"no state found under {profile_dir / 'states'}", file=sys.stderr)
        return 2

    from tools.profile_map_build import boot
    from modules.context import context

    boot(args.profile)
    context.emulator.load_save_state(state_path.read_bytes())
    for _ in range(args.frames):
        context.emulator.run_single_frame()
    from modules.overworld import perceive_overworld

    observation = perceive_overworld()
    print(f"state: {state_path}")
    print(f"player: map={getattr(observation, 'map_id', None)} at={getattr(observation, 'player_coordinates', None)}")
    print("party: " + "; ".join(describe_party()))
    if args.recovery:
        run_recovery(args.widen)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
