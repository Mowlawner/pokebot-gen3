"""Plan a no-overleveling training path for a party and simulate carrying it out, offline, on real map data.

Usage: PYTHONPATH=. python tools/simulate_training_plan.py [--profile NAME] [--area G,N] [--train-maps G,N G,N ...]
                                                           [--trainer-level 9] [--cap 15] [--required 0.9] [--boss Roxanne]
                                                           Species:Level [Species:Level ...]

Boots the ROM on an idle emulator (nothing is written). For the area whose encounter the party must be able to carry:
1. per member and level, which species it can carry (``best_capture_faint``, the capture planner's own bound);
2. a coverage plan (``training_plan.plan_coverage``) that does not exceed the mandatory trainer's level when any plan avoids
   it, weighting overleveling by each member's matchup against the boss's real ROM roster;
3. a simulation of the schedule (``training_schedule.simulate``) on the real training maps: a trainee trains alone where it
   can survive the map's worst wild hit at full HP, otherwise with a partner that still has headroom.
It prints the plan, the schedule and whether every target was reached without anyone exceeding theirs. For comparison it also
shows the single-carry plan the bot used before.
"""

from __future__ import annotations

import sys

from tools.profile_map_build import boot
from tools.plan_combined_coverage import SEARCH_SPAN, coverage_by_level, member_at

DEFAULT_TRAIN_MAPS = ((0, 16), (0, 17), (0, 18), (0, 19))


def _option(args, flag, default):
    return args[args.index(flag) + 1] if flag in args else default


def _pairs(args, flag):
    if flag not in args:
        return None
    out = []
    for token in args[args.index(flag) + 1 :]:
        if token.startswith("--") or ":" in token:
            break
        out.append(tuple(int(part) for part in token.split(",")))
    return tuple(out)


def main() -> None:
    args = sys.argv[1:]
    profile = _option(args, "--profile", "diag_prep1_20261105")
    area = tuple(int(p) for p in _option(args, "--area", "24,11").split(","))
    trainer_level = int(_option(args, "--trainer-level", "9"))
    cap = int(_option(args, "--cap", "15"))
    required = float(_option(args, "--required", "0.9"))
    boss = _option(args, "--boss", "Roxanne")
    train_maps = _pairs(args, "--train-maps") or DEFAULT_TRAIN_MAPS
    flag_values = {
        profile,
        _option(args, "--area", ""),
        _option(args, "--trainer-level", ""),
        _option(args, "--cap", ""),
        _option(args, "--required", ""),
        boss,
    }
    members = [a for a in args if ":" in a and not a.startswith("--") and a not in flag_values]
    party = [(a.split(":")[0], int(a.split(":")[1])) for a in members] or [
        ("Mudkip", 9),
        ("Poochyena", 2),
        ("Wurmple", 4),
        ("Wingull", 4),
    ]
    boot(profile)

    from modules.nuzlocke.capture_coverage import DEFAULT_FAINT_BOUND
    from modules.nuzlocke.encounter_outlook import _boss_roster_types, matchup_score
    from modules.nuzlocke.training_maps import expected_wild_exp
    from modules.nuzlocke.training_plan import MemberCoverage, plan_coverage
    from modules.nuzlocke.training_schedule import TrainRoute, simulate
    from modules.nuzlocke.wild_threat import assess_training_health, land_encounters_for_map
    from modules.pokemon import get_species_by_name

    weights, levels, species_by_name = {}, {}, {}
    for encounter in land_encounters_for_map(area):
        name = encounter.species.name
        weights[name] = weights.get(name, 0) + int(encounter.encounter_rate)
        levels[name] = max(levels.get(name, 0), int(encounter.max_level))
        species_by_name[name] = encounter.species
    table = coverage_by_level(party, weights, levels, species_by_name, DEFAULT_FAINT_BOUND)
    roster = _boss_roster_types(boss)
    importance = {}
    for name, _ in party:
        score = matchup_score(get_species_by_name(name).types, roster)
        importance[name] = 0.5 if score is None else score
    options = [MemberCoverage(name, lv, tuple(table[name]), importance[name]) for name, lv in party]
    start = {name: lv for name, lv in party}

    tables = {m: land_encounters_for_map(m) for m in train_maps}

    def routes_at(member, current):
        found = []
        for map_id, encounters in tables.items():
            if not encounters:
                continue
            solo = assess_training_health(member_at(member, current[member]), encounters).viable_when_healed
            partners = tuple(
                other
                for other in current
                if other != member
                and assess_training_health(member_at(other, current[other]), encounters).viable_when_healed
            )
            if solo or partners:  # alone where it survives the worst wild hit at full HP, else with a partner who does
                found.append(TrainRoute(map_id, solo, partners, expected_wild_exp(encounters)))
        return found

    def exp_to_reach(member, level):
        return int(get_species_by_name(member).level_up_type.get_experience_needed_for_level(level))

    def is_trainable(plan):
        targets = dict(plan.targets)
        return simulate(start, targets, routes_at, exp_to_reach).reached

    print(f"area {area}: " + ", ".join(f"{n} {w}% Lv{levels[n]}" for n, w in weights.items()))
    print(
        f"party: {party}; trainer level {trainer_level}, cap {cap}, required {required:.0%}; boss {boss}: "
        f"importance {{" + ", ".join(f"{n}: {v:.2f}" for n, v in importance.items()) + "}"
    )
    plan = plan_coverage(
        options, weights, required=required, trainer_top_level=trainer_level, level_cap=cap, trainable=is_trainable
    )
    if plan is None:
        print("\nno plan reaches the required coverage within the search span")
        return
    print("\nPLAN:", plan.describe())
    result = simulate(start, dict(plan.targets), routes_at, exp_to_reach)
    print(
        f"\nSIMULATION: reached={result.reached} fights={result.fights} final={result.levels} "
        f"exceeded_targets={result.exceeded or 'none'}"
    )
    for fights, trainee, map_id, partner in result.steps:
        print(f"  from fight {fights}: train {trainee} on {map_id}" + (f" with {partner}" if partner else " alone"))
    if result.no_route is not None:
        print("  NO ROUTE:", result.no_route.reason)

    # What the bot did before: raise the single strongest member until coverage is ready.
    carry = max(party, key=lambda item: item[1])[0]
    carry_only = [MemberCoverage(n, lv, tuple(table[n]), importance[n]) for n, lv in party if n == carry]
    others = [MemberCoverage(n, lv, tuple(table[n][:1]), importance[n]) for n, lv in party if n != carry]
    old = plan_coverage(carry_only + others, weights, required=required)
    print("\nBEFORE (single carry):", old.describe() if old else "no plan")


if __name__ == "__main__":
    main()
