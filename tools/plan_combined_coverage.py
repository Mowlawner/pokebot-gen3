"""Find the cheapest way for several party members together to cover an area's wild table, offline.

Usage: PYTHONPATH=. python tools/plan_combined_coverage.py [--profile NAME] [--map GROUP,NUMBER] [--required 0.9]
                                                            Species:Level [Species:Level ...]

Boots the ROM on an idle emulator (nothing is written), reads the map's wild table, and for each member and level asks
the capture planner's own question (``best_capture_faint``): can this member carry a capture of that species within the
faint bound? Coverage is then combined across members. It prints, per member, the levels at which its coverage grows, and two plans:

* the plan with the lowest highest-level (nobody is trained past what is needed), then the fewest levels gained;
* the plan with the fewest total levels gained.

and who covers each species (more than one member is redundant coverage). Same estimate as ``capture_coverage``: the wild
Pokémon uses its standard moveset at the table's top level with maximum IVs; a member keeps the moves it would know by
learning order at that level, with low-end stats. A projection, not a promise about the live encounter.
"""

from __future__ import annotations

import itertools
import sys
from types import SimpleNamespace

from tools.profile_map_build import boot

SEARCH_SPAN = 14


def member_at(species_name: str, level: int):
    from modules.pokemon import get_move_by_name
    from modules.trainer_readiness import _trainer_battler
    from tools.profile_source_evaluation import default_moves

    battler = _trainer_battler(species_name, level)
    return SimpleNamespace(
        species=battler.species,
        level=level,
        stats=battler.stats,
        total_hp=battler.stats.hp,
        current_hp=battler.stats.hp,
        ability=None,
        nickname=species_name,
        moves=tuple(SimpleNamespace(move=get_move_by_name(name), pp=20) for name in default_moves(species_name, level)),
    )


def coverage_by_level(party, weights, levels, species_by_name, bound):
    from modules.nuzlocke.capture_coverage import best_capture_faint

    table = {}
    for name, current in party:
        steps = []
        previous = None
        for level in range(current, current + SEARCH_SPAN + 1):
            covered = set()
            member = member_at(name, level)
            for species in weights:
                outcome = best_capture_faint(member, species_by_name[species], levels[species])
                if outcome is not None and outcome[0] <= bound:
                    covered.add(species)
            if covered != previous:
                steps.append((level, frozenset(covered)))
                previous = covered
        table[name] = steps
    return table


def plan(party, table, weights, required):
    total = sum(weights.values())

    def share(chosen):
        union = set().union(*chosen) if chosen else set()
        return sum(weights[s] for s in union) / total

    best_peak = best_cost = None
    for combo in itertools.product(*[table[name] for name, _ in party]):
        if share([covered for _, covered in combo]) < required:
            continue
        levels = [level for level, _ in combo]
        cost = sum(level - current for level, (_, current) in zip(levels, party))
        peak = max(levels)
        if best_peak is None or (peak, cost) < best_peak[0]:
            best_peak = ((peak, cost), combo)
        if best_cost is None or (cost, peak) < best_cost[0]:
            best_cost = ((cost, peak), combo)
    return best_peak, best_cost


def main() -> None:
    args = sys.argv[1:]
    profile = args[args.index("--profile") + 1] if "--profile" in args else "diag_prep1_20261105"
    map_text = args[args.index("--map") + 1] if "--map" in args else "24,11"
    required = float(args[args.index("--required") + 1]) if "--required" in args else 0.9
    skip = {profile, map_text, str(required)}
    members = [a for a in args if ":" in a and not a.startswith("--") and a not in skip]
    party = [(a.split(":")[0], int(a.split(":")[1])) for a in members]
    if not party:
        party = [("Mudkip", 9), ("Poochyena", 2), ("Wurmple", 4), ("Wingull", 4)]
    boot(profile)

    from modules.nuzlocke.capture_coverage import DEFAULT_FAINT_BOUND
    from modules.nuzlocke.wild_threat import land_encounters_for_map

    map_id = tuple(int(part) for part in map_text.split(","))
    weights, levels, species_by_name = {}, {}, {}
    for encounter in land_encounters_for_map(map_id):
        name = encounter.species.name
        weights[name] = weights.get(name, 0) + int(encounter.encounter_rate)
        levels[name] = max(levels.get(name, 0), int(encounter.max_level))
        species_by_name[name] = encounter.species
    print(f"map {map_id}: " + ", ".join(f"{n} {w}% Lv{levels[n]}" for n, w in weights.items()))
    table = coverage_by_level(party, weights, levels, species_by_name, DEFAULT_FAINT_BOUND)
    print()
    for name, current in party:
        print(f"{name} (Lv{current}): " + " | ".join(f"Lv{lv}: {sorted(c)}" for lv, c in table[name]))
    total = sum(weights.values())
    now = set().union(*[table[name][0][1] for name, _ in party])
    print(
        f"\ncovered now: {sum(weights[s] for s in now) / total:.0%} (need {required:.0%}); uncovered: {sorted(set(weights) - now)}"
    )
    best_peak, best_cost = plan(party, table, weights, required)
    for label, best in (("lowest peak level", best_peak), ("fewest levels gained", best_cost)):
        if best is None:
            print(f"\n{label}: no combination reaches {required:.0%} within {SEARCH_SPAN} levels")
            continue
        (a, b), combo = best
        peak, gained = (a, b) if label == "lowest peak level" else (b, a)
        print(f"\n{label}: highest level {peak}, levels gained {gained}")
        for (name, current), (level, covered) in zip(party, combo):
            print(f"  {name} {current} -> {level}" + ("" if level != current else " (no change)"))
        covers = {s: [name for (name, _), (_, covered) in zip(party, combo) if s in covered] for s in weights}
        print("  covered by: " + "; ".join(f"{s}: {', '.join(who) or 'nobody'}" for s, who in covers.items()))


if __name__ == "__main__":
    main()
