"""Check the Emerald Center and Mart catalogs, and Roxanne's level cap, against a loaded Ruby or Sapphire ROM (read only).

Usage: python tools/verify_ruby_catalogs.py [--profile _probe_ruby]

For every healing source (a Pokémon Center interior and its nurse script) and every Poké Ball source (a town, its Mart interior and its clerk scripts) the Emerald
catalogs list, it reports whether, in the loaded ROM:

* the map exists in the shared map table for this game;
* an object event on the interior map carries the catalog's script name (as the bot sees it, that is after the Ruby script aliases);
* a warp joins the outdoor map and the interior (Marts), or the Center's outdoor map reaches the interior.

It also prints Roxanne's party from the ROM trainer catalog and the level cap the Emerald boss table gives for her. It changes nothing and boots the ROM in its own
process; it never starts a bot run.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", default="_probe_ruby")
    args = parser.parse_args(argv)

    from tools.profile_map_build import boot

    boot(args.profile)
    from modules.context import context
    from modules.map import get_map_metadata
    from modules.nuzlocke.emerald_healing_catalog import HealingSourceRSE
    from modules.nuzlocke.emerald_pokeball_catalog import PokeballSourceRSE

    print(f"ROM: {context.rom.game_name} ({context.rom.game_code} revision {context.rom.revision})")

    def scripts_on(map_member) -> set[str]:
        if not map_member.exists_on_rs and context.rom.is_rs:
            return set()
        metadata = get_map_metadata(map_member.value)
        return {t.script_symbol for t in metadata.objects if t.script_symbol} | {
            e.script_symbol for e in metadata.bg_events if getattr(e, "kind", "") == "Script"
        }

    problems = 0
    print("\nPokémon Centers (interior map, nurse script):")
    for source in HealingSourceRSE:
        interior = source.interior_map
        exists = interior.exists_on_rs or not context.rom.is_rs
        names = scripts_on(interior) if exists else set()
        ok = exists and source.script_symbol in names
        problems += not ok
        print(
            f"  {'ok ' if ok else '-- '}{source.name:34} {'' if exists else 'map not on this game; '}{'' if ok or not exists else 'nurse script %r not found among ' % source.script_symbol + str(sorted(names))[:90]}"
        )

    print("\nPoké Marts (town, interior, clerk scripts, warp between):")
    for source in PokeballSourceRSE:
        town, interior = source.outdoor_map, source.interior_map
        if not (town.exists_on_rs and interior.exists_on_rs) and context.rom.is_rs:
            print(f"  -- {source.name:30} map not on this game")
            problems += 1
            continue
        names = scripts_on(interior)
        clerks_ok = all(clerk in names for clerk in source.clerk_symbols)
        warp_ok = any(
            warp.destination_location.map_group_and_number == interior.value
            for warp in get_map_metadata(town.value).warps
        )
        ok = clerks_ok and warp_ok
        problems += not ok
        detail = (
            ""
            if ok
            else f"clerks {'ok' if clerks_ok else 'MISSING'}, warp {'ok' if warp_ok else 'MISSING'} (scripts there: {sorted(names)[:4]})"
        )
        print(f"  {'ok ' if ok else '-- '}{source.name:30} {detail}")

    print("\nRoxanne:")
    from modules.nuzlocke.emerald_campaign_registry import EMERALD_BOSSES
    from modules.trainer_catalog import active_trainer_catalog

    boss = EMERALD_BOSSES[0]
    print(
        f"  boss table: {boss.display_name}, level cap {boss.level_cap}, preparation level {boss.preparation_level}, minimum level {boss.minimum_level}"
    )
    gym_leader_class = {"AXV": 25, "AXP": 25, "BPE": 32}.get(context.rom.game_code)
    for trainer in active_trainer_catalog():
        if trainer is not None and trainer.name.upper() == "ROXANNE":
            party = [(entry.species_index, entry.level) for entry in trainer.party]
            highest = max(level for _species, level in party)
            print(
                f"  ROM catalog: trainer {trainer.trainer_id} class {trainer.trainer_class} (gym leader class {gym_leader_class}), party {party}, highest level {highest}"
            )
            if highest != boss.level_cap:
                problems += 1
                print(f"  -- the highest level in her party is {highest}, the boss table says {boss.level_cap}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
