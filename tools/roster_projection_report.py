"""Print every party and PC member as it is now and as it will be at the level cap (stage 2 of docs/boss-roster-projection-design.md).

Usage: PYTHONPATH=. python tools/roster_projection_report.py PROFILE [STATE.ss1] [--cap N] [--assess OBJECTIVE_ID] [--game ruby]

PROFILE is a directory under ``profiles/`` (a supervised run's copy is fine). Without STATE the profile's newest stall state, else newest state, is used. The cap
is the active boss cap when the campaign facts can be read, else ``--cap``. With ``--assess defeat_roxanne`` (or any boss objective id) the readiness search is run
twice for that boss on the PROJECTED members, the party alone and the party plus the PC, and its status and reason are printed. That search takes tens of seconds.

Read-only: the emulator runs in test mode and nothing is saved. Nothing in the campaign calls this yet; it exists so the projection can be read before it drives anything.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def newest_state(profile_dir: Path) -> Path | None:
    states = profile_dir / "states"
    for pattern in ("*_at_stall_*.ss1", "*.ss1"):
        found = sorted(states.glob(pattern), key=lambda path: path.stat().st_mtime)
        if found:
            return found[-1]
    current = profile_dir / "current_state.ss1"
    return current if current.exists() else None


def describe(pokemon, projected) -> str:
    now = f"{pokemon.species.name} Lv{pokemon.level} ({pokemon.total_hp} HP)"
    if not projected.projected:
        return f"{now:<36} -> not projected: {'; '.join(projected.notes) or 'unknown facts'}"
    hp = projected.stats["hp"]
    moves = ", ".join(projected.moves)
    stats = "/".join(
        str(projected.stats[name]) for name in ("attack", "defence", "speed", "special_attack", "special_defence")
    )
    evolved = f" (from {projected.evolved_from})" if projected.evolved_from else ""
    return f"{now:<36} -> {projected.species}{evolved} Lv{projected.level} {hp} HP, a/d/spe/sa/sd {stats}; {moves}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("profile")
    parser.add_argument("state", nargs="?")
    parser.add_argument(
        "--cap", type=int, default=None, help="level cap to project to when the campaign facts cannot be read"
    )
    parser.add_argument(
        "--assess",
        metavar="OBJECTIVE_ID",
        default=None,
        help="run the readiness search for this boss on the projected members",
    )
    parser.add_argument("--game", default=None, help="'ruby' sets POKEBOT_EXPERIMENTAL_GAME_PROFILES=ruby")
    args = parser.parse_args()
    if args.game == "ruby":
        os.environ["POKEBOT_EXPERIMENTAL_GAME_PROFILES"] = "ruby"

    from tools.profile_map_build import boot

    boot(args.profile)
    from modules.context import context

    context.emulation_speed = 0
    profile_dir = Path("profiles") / args.profile
    state = Path(args.state) if args.state else newest_state(profile_dir)
    if state is None:
        print(f"no state found in {profile_dir}")
        return 1
    context.emulator.load_save_state(state.read_bytes())
    for _ in range(5):
        context.emulator.run_single_frame()

    from modules.nuzlocke.benching import active_level_cap
    from modules.nuzlocke.roster_projection import project_pokemon, to_readiness_member
    from modules.pokemon import get_species_by_index
    from modules.pokemon_party import get_party
    from modules.pokemon_storage import get_pokemon_storage

    cap = active_level_cap() or args.cap
    if cap is None:
        print("the level cap could not be read from the campaign facts; pass --cap N")
        return 1
    print(f"state: {state.name}   cap: {cap}\n")

    party = [pokemon for pokemon in get_party() if not pokemon.is_empty]
    print("PARTY")
    party_members = []
    for index, pokemon in enumerate(party):
        projected = project_pokemon(pokemon, cap, get_species_by_index)
        print(f"  {index}  {describe(pokemon, projected)}")
        member = to_readiness_member(projected, index)
        if member is not None:
            party_members.append(member)

    print("\nPC (members above the cap are benched and not candidates)")
    pc_members = []
    storage = get_pokemon_storage()
    for box in getattr(storage, "boxes", ()) or ():
        for slot in getattr(box, "slots", ()) or ():
            pokemon = getattr(slot, "pokemon", None)
            if pokemon is None or getattr(pokemon, "is_egg", False) or pokemon.is_empty or not pokemon.is_valid:
                continue
            if int(pokemon.level) > cap:
                continue
            projected = project_pokemon(pokemon, cap, get_species_by_index)
            index = -(int(box.number) * 30 + int(slot.slot_index) + 1)
            print(f"  box {box.number} slot {slot.slot_index}  {describe(pokemon, projected)}")
            member = to_readiness_member(projected, index)
            if member is not None:
                pc_members.append(member)
    if not pc_members:
        print("  (none)")

    if args.assess:
        from modules.nuzlocke.resource_runtime import _boss_checkpoint
        from modules.trainer_readiness import assess_trainer_checkpoint

        checkpoint = _boss_checkpoint(args.assess)
        if checkpoint is None:
            print(f"\nthe boss checkpoint for {args.assess!r} could not be resolved")
            return 1
        print(f"\nREADINESS for {args.assess} on the PROJECTED members (the search takes a while)")
        for label, extra in (("party alone", ()), ("party plus PC", tuple(pc_members))):
            result = assess_trainer_checkpoint(checkpoint, tuple(party_members), pc_candidates=extra)
            print(
                f"  {label:<14} status={getattr(result.status, 'value', result.status)} lead={result.lead_name} action={result.roster_action}"
            )
            print(f"                 {result.reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
