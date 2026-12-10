"""Check the FireRed/LeafGreen Center and Mart catalogs and Brock's boss entry against a loaded FRLG ROM (read only).

Usage: POKEBOT_EXPERIMENTAL_GAME_PROFILES=firered python tools/verify_frlg_catalogs.py [--profile _probe_firered]

For each healing source and each Poké Mart it reports whether, in the loaded ROM: the interior map exists, an object or sign on it carries the cataloged script name,
and a warp joins the outdoor map and the interior. It then compares Brock's ROM party with the boss table (level cap = his highest level, minimum = his lowest).
It changes nothing and boots the ROM in its own process; it never starts a bot run.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", default="_probe_firered")
    args = parser.parse_args(argv)

    from tools.profile_map_build import boot

    boot(args.profile)
    from modules.context import context
    from modules.map import get_map_metadata
    from modules.nuzlocke.frlg_campaign_registry import FRLG_BOSSES
    from modules.nuzlocke.frlg_healing_catalog import HealingSourceFRLG
    from modules.nuzlocke.frlg_pokeball_catalog import PokeballSourceFRLG
    from modules.trainer_catalog import active_trainer_catalog

    print(f"ROM: {context.rom.game_name} ({context.rom.game_code} revision {context.rom.revision})")

    def scripts_on(map_member) -> set[str]:
        metadata = get_map_metadata(map_member.value)
        return {t.script_symbol for t in metadata.objects if t.script_symbol} | {
            e.script_symbol for e in metadata.bg_events if getattr(e, "kind", "") == "Script"
        }

    problems = 0
    print("\nHealing sources (interior map, nurse or mother script, warp from the outdoor map):")
    for source in HealingSourceFRLG:
        names = scripts_on(source.interior_map)
        outdoor = source.outdoor_location[0]
        warp_ok = any(
            warp.destination_location.map_group_and_number == source.interior_map.value
            and warp.local_coordinates == source.outdoor_location[1]
            for warp in get_map_metadata(outdoor.value).warps
        )
        ok = source.script_symbol in names and warp_ok
        problems += not ok
        print(
            f"  {'ok ' if ok else '-- '}{source.name:28} script {'ok' if source.script_symbol in names else 'MISSING'}, warp {'ok' if warp_ok else 'MISSING'}"
        )

    print("\nPoké Marts (clerk script on the interior, warp from the town):")
    for source in PokeballSourceFRLG:
        names = scripts_on(source.interior_map)
        clerks_ok = all(clerk in names for clerk in source.clerk_symbols)
        warp_ok = any(
            warp.destination_location.map_group_and_number == source.interior_map.value
            for warp in get_map_metadata(source.outdoor_map.value).warps
        )
        problems += not (clerks_ok and warp_ok)
        print(
            f"  {'ok ' if clerks_ok and warp_ok else '-- '}{source.name:28} clerk {'ok' if clerks_ok else 'MISSING'}, warp {'ok' if warp_ok else 'MISSING'}"
        )

    print("\nBrock:")
    boss = FRLG_BOSSES[0]
    print(
        f"  boss table: {boss.display_name}, level cap {boss.level_cap}, preparation level {boss.preparation_level}, minimum level {boss.minimum_level}"
    )
    for trainer in active_trainer_catalog():
        if trainer is not None and trainer.name.upper() == "BROCK" and trainer.trainer_class == 84:
            party = [(entry.species_index, entry.level) for entry in trainer.party]
            highest, lowest = max(level for _s, level in party), min(level for _s, level in party)
            print(
                f"  ROM catalog: trainer {trainer.trainer_id} class {trainer.trainer_class}, party {party}, items {trainer.items}"
            )
            if highest != boss.level_cap or lowest != boss.minimum_level:
                problems += 1
                print(
                    f"  -- the ROM party spans {lowest}..{highest}, the boss table says {boss.minimum_level}..{boss.level_cap}"
                )
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
