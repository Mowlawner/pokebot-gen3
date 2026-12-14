"""PROTOTYPE: rank whole battle plans by Monte Carlo rollouts. Not imported by the bot; run it on recorded planner contexts.

Usage: PYTHONPATH=. python tools/rollout_planner.py DIR FRAME [--rollouts N] [--foe-policy ai|worst|random] [--speed first|last|real]
                                                       [--foe-potions N] [--my-potions] [--planner]

Where the expectiminimax search gives exact odds for a few turns, this plays a *plan* to the end of the fight thousands of times and reports what it cost in
faints. A plan is: which party member opens, an optional setup move used k times (Sand-Attack, Growl, Harden...), then a finishing move, with the bench
following in damage order once the opener faints. Plans are generated from the party and the foe's moves; nothing is written for one foe or starter.

What it knows (same facts the planner context carries): damage ranges, accuracy, speed, stages, PP-free. What it assumes, and says so in the output:
  * the foe model is the Gen 3 trainer AI as read from pret (scores 100; +4 when a move can kill; -1 when a damaging move is not the strongest;
    Mean Look -10 once the target is trapped; stat-up moves discouraged once at +3). ``--foe-policy worst`` always picks its highest-damage move and
    ``random`` picks uniformly; the three bracket the answer.
  * damage rolls are uniform in [min, max]; critical hits double damage at the context's chance; multi-hit moves use the ROM hit-count distribution.
  * only the current foe is simulated ("win" = this foe faints); foe PP and unmodelled secondary effects are ignored (listed when present).
  * ``--speed``: ``real`` uses context speeds with stage changes (ties are a coin flip), ``last`` makes the foe always act first, ``first`` makes me.
"""

from __future__ import annotations

import argparse
import math
import pickle
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.battle_rollout import (  # noqa: E402,F401  (the core lives in the module; re-exported here for the tests and the CLI)
    ACCURACY_RATIOS,
    MULTI_HIT_COUNTS,
    STAT_EFFECTS,
    MODELLED_EFFECTS,
    SETUP_COUNTS,
    ASSUMPTIONS,
    stage_multiplier,
    SimMove,
    SimMon,
    Foe,
    Plan,
    Scenario,
    Outcome,
    _move_from_context,
    rom_pp,
    scenario_from_context,
    unmodelled_effects,
    generate_plans,
    Rollout,
    PlanStats,
    evaluate,
    recommend,
    frontier,
    robust_table,
    lead_table,
    Team,
    TeamOutcome,
    canonical_names,
    rename_by_party_index,
    with_status_moves_from,
    run_team,
    TeamStats,
    stage_library,
    evaluate_team,
    parse_plan,
    assess_plan,
)


def format_table(stats: list[PlanStats], limit: int = 10) -> str:
    rows = [f"{'plan':58s} {'faints':>7s} {'±':>5s} {'clean':>6s} {'win':>5s} {'turns':>6s} {'pots':>5s}  who faints"]
    for item in stats[:limit]:
        who = ", ".join(
            f"{name} {count / item.n:.0%}"
            for name, count in sorted(item.faint_by.items(), key=lambda pair: -pair[1])[:4]
        )
        rows.append(
            f"{item.plan.label():58s} {item.mean_faints:7.2f} {item.stderr:5.2f} {item.clean / item.n:6.0%} {item.wins / item.n:5.0%} {item.turns / item.n:6.1f} {item.potions / item.n:5.1f}  {who}"
        )
    return "\n".join(rows)


def format_robust(rows: list[dict], limit: int = 8) -> str:
    header = (
        f"{'plan':58s} "
        + " ".join(f"{policy[:2]}/{speed[:2]}" for policy, speed in ASSUMPTIONS)
        + "   mean  worst regret"
    )
    lines = [header]
    for row in rows[:limit]:
        cells = " ".join(f"{row['faints'][key]:5.2f}" for key in ASSUMPTIONS)
        lines.append(f"{row['plan'].label():58s} {cells}  {row['mean']:5.2f} {row['worst']:5.2f} {row['regret']:5.2f}")
    return "\n".join(lines)


def critique(item: PlanStats, scenario: Scenario, rows: list[dict] | None = None) -> str:
    """A plain reading of one plan: how it fails, not just its average."""

    lines = [f"critique of: {item.plan.label()}"]
    lines.append(
        f"  mean {item.mean_faints:.2f} faints; fights won {item.wins / item.n:.0%}; no faint at all {item.clean / item.n:.0%}; avg {item.turns / item.n:.1f} turns"
    )
    if item.wins < item.n:
        lines.append(
            f"  {1 - item.wins / item.n:.0%} of fights never finish: the foe is left on a few HP while my member is out of PP and trapped (Block/Mean Look)"
        )
    opener = item.faint_by.get(item.plan.opener, 0) / item.n
    if item.plan.setup and opener > 0.5:
        lines.append(
            f"  the opener ({item.plan.opener}) faints {opener:.0%} of the time: this plan spends it deliberately as the cost of the setup"
        )
    elif opener > 0.5:
        lines.append(
            f"  the opener ({item.plan.opener}) faints {opener:.0%} of the time even without a setup: nothing here protects it"
        )
    others = {name: count / item.n for name, count in item.faint_by.items() if name != item.plan.opener}
    if others:
        worst = max(others, key=others.get)
        lines.append(
            f"  collateral: {worst} faints {others[worst]:.0%} of the time (next-most at risk after the opener)"
        )
    if rows:
        mine = next((row for row in rows if row["plan"] == item.plan), None)
        if mine:
            losing = [f"{p[:2]}/{s[:2]}" for (p, s), value in mine["faints"].items() if value > mine["mean"] + 0.3]
            lines.append(
                f"  across the foe/speed assumptions: mean {mine['mean']:.2f}, worst {mine['worst']:.2f}, max regret {mine['regret']:.2f}"
                + (f"; weakest under {', '.join(losing)}" if losing else "")
            )
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------------------------------------------------------
# Several foes in a row (a gym leader's team). HP, PP, Potions and who is on the field carry from one fight to the next; each foe starts fresh.
# ---------------------------------------------------------------------------------------------------------------------------------------------------


def format_team_table(stats: list[TeamStats], limit: int = 8) -> str:
    rows = []
    for item in stats[:limit]:
        who = ", ".join(
            f"{name} {count / item.n:.0%}"
            for name, count in sorted(item.faint_by.items(), key=lambda pair: -pair[1])[:3]
        )
        rows.append(
            f"faints {item.mean_faints:5.2f}  clean {item.clean / item.n:4.0%}  win {item.wins / item.n:4.0%}  turns {item.turns / item.n:5.1f}  pots {item.potions / item.n:3.1f}  {who}\n    {item.label()}"
        )
    return "\n".join(rows)


SYMBOL_FILES = {
    "BPEE": "pokeemerald.sym"
}  # other games: add the matching modules/data/symbols file once its trainer layout is verified


def load_rom_trainer(trainer_id: int, rom_path: str):
    """One trainer record read offline from a ROM file: items, AI flags and party with held items (``modules.trainer_catalog`` does the parsing)."""

    import re

    from modules.game_profile import profile_for_game_code
    from modules.trainer_catalog import parse_trainer_catalog

    rom = Path(rom_path).read_bytes()
    code = rom[0xAC:0xB0].decode("ascii", "replace")
    symbols = Path(__file__).resolve().parents[1] / "modules" / "data" / "symbols" / SYMBOL_FILES[code]
    match = re.search(r"^([0-9a-f]{8}) g ([0-9a-f]{8}) gTrainers$", symbols.read_text(), re.M)
    start, size = int(match.group(1), 16) - 0x08000000, int(match.group(2), 16)
    profile = profile_for_game_code(code)
    catalog = parse_trainer_catalog(
        rom[start : start + size],
        party_reader=lambda address, length: rom[address - 0x08000000 : address - 0x08000000 + length],
        entry_sizes=profile.trainer_party_entry_sizes,
    )
    return catalog[trainer_id]


def apply_rom_trainer(scenario: Scenario, trainer, *, first_stage: bool = True) -> Scenario:
    """Give the foe its ROM items: Potions the AI will use (shared by the whole team, so only the first stage sets the count) and a held healing berry."""

    import json
    from dataclasses import replace as dc_replace

    from modules.pokemon import get_species_by_index

    items = {
        entry["index"]: entry
        for entry in json.loads((Path(__file__).resolve().parents[1] / "modules" / "data" / "items.json").read_text())
    }
    heals = [
        items[index]["parameter"]
        for index in trainer.items
        if items.get(index, {}).get("battle_use") == "healing" and items[index].get("parameter")
    ]
    changes: dict = {}
    if heals:
        changes["foe_potion_heal"] = heals[0]
        if first_stage:
            changes["foe_potions"] = len(heals)
    for entry in trainer.party:
        if get_species_by_index(entry.species_index).name == scenario.foe.name and entry.held_item_index:
            name = items.get(entry.held_item_index, {}).get("name", "")
            changes["foe_berry"] = {"Oran Berry": 10, "Sitrus Berry": 30}.get(name, 0)
            break
    return dc_replace(scenario, **changes)


def run_team_cli(args, first_context) -> int:
    from dataclasses import replace as dc_replace

    directory = Path(args.directory)
    contexts = [first_context] + [
        pickle.loads((directory / f"plan_{int(frame):09d}.pkl").read_bytes()) for frame in args.team.split(",")
    ]
    stages = [
        scenario_from_context(
            item, foe_policy=args.foe_policy, speed=args.speed, foe_potions=args.foe_potions, my_potions=args.my_potions
        )
        for item in contexts
    ]
    names = canonical_names(stages[0])
    stages = [rename_by_party_index(stage, names) for stage in stages]
    if args.rom_trainer is not None:
        trainer = load_rom_trainer(args.rom_trainer, args.rom)
        stages = [apply_rom_trainer(stage, trainer, first_stage=(index == 0)) for index, stage in enumerate(stages)]
        print(
            f"  ROM trainer {trainer.name}: items {trainer.items} (Potions are shared across the team and carry between fights)"
        )
    if args.borrow:
        later = rename_by_party_index(
            scenario_from_context(pickle.loads((directory / f"plan_{args.borrow:09d}.pkl").read_bytes())), names
        )
        stages = [with_status_moves_from(stage, later) for stage in stages]
    stages[0] = dc_replace(stages[0], free_opener=True)
    team = Team(tuple(stages))
    started = time.monotonic()
    stats = evaluate_team(team, rollouts=args.rollouts)
    print(
        f"team of {len(stages)} foes: "
        + ", ".join(f"{item.opponent_name} {item.opponent_hp}" for item in contexts)
        + f"   foe={args.foe_policy} speed={args.speed} foe potions={args.foe_potions} my potions={args.my_potions}"
    )
    print(
        f"  {len(stats)} plan combinations, {args.rollouts} rollouts each, {time.monotonic() - started:.1f}s; stage 1 lists the lead (free opener), later stages the best few plans or plain stay-in"
    )
    print(format_team_table(stats, args.limit))
    leads = {}
    for item in stats:
        leads.setdefault(item.plans[0].opener if item.plans[0] else "(current)", item)
    print("\nbest whole-team result per lead:")
    print(format_team_table(sorted(leads.values(), key=TeamStats.key), 6))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory")
    parser.add_argument("frame", type=int)
    parser.add_argument("--rollouts", type=int, default=1500)
    parser.add_argument("--foe-policy", choices=("ai", "worst", "random"), default="ai")
    parser.add_argument("--speed", choices=("real", "first", "last"), default="real")
    parser.add_argument(
        "--foe-potions",
        type=int,
        default=0,
        help="how many Potions the foe trainer holds (not visible to the bot; from the ROM trainer data)",
    )
    parser.add_argument(
        "--my-potions",
        action="store_true",
        help="my side may spend a turn on its best healing item when one hit could kill",
    )
    parser.add_argument(
        "--borrow",
        type=int,
        help="frame of a later context: members that are active there contribute their FULL move list (the bench list drops status moves)",
    )
    parser.add_argument(
        "--planner", action="store_true", help="also run the expectiminimax planner on this state and print its choice"
    )
    parser.add_argument(
        "--robust",
        action="store_true",
        help="score the best plans under every foe-policy/speed assumption and critique the leader",
    )
    parser.add_argument(
        "--lead",
        action="store_true",
        help="rank which member should open (each with its own best plan, no switch cost)",
    )
    parser.add_argument(
        "--rom-trainer",
        type=int,
        help="ROM trainer id (e.g. 265 = Roxanne in Emerald): the foe's Potions and held berry come from the ROM record",
    )
    parser.add_argument(
        "--rom", default="roms/Pokemon - Emerald Version (USA, Europe).gba", help="ROM file for --rom-trainer"
    )
    parser.add_argument(
        "--current-plan", help="OPENER/SETUP/COUNT/FINISHER[/HANDOFF]: is this plan still right from this state?"
    )
    parser.add_argument(
        "--team",
        help="comma-separated later frames, one per remaining foe: rank whole-team plans with HP, PP and Potions carried between fights",
    )
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args(argv)
    context = pickle.loads((Path(args.directory) / f"plan_{args.frame:09d}.pkl").read_bytes())
    scenario = scenario_from_context(
        context, foe_policy=args.foe_policy, speed=args.speed, foe_potions=args.foe_potions, my_potions=args.my_potions
    )
    if args.team:
        return run_team_cli(args, context)
    if args.rom_trainer is not None:
        trainer = load_rom_trainer(args.rom_trainer, args.rom)
        scenario = apply_rom_trainer(scenario, trainer)
        print(
            f"  ROM trainer {trainer.name}: items {trainer.items}, foe Potions {scenario.foe_potions} (+{scenario.foe_potion_heal}), held berry heals {scenario.foe_berry}"
        )
    if args.borrow:
        later = pickle.loads((Path(args.directory) / f"plan_{args.borrow:09d}.pkl").read_bytes())
        full = {later.active_party_index: tuple(_move_from_context(move) for move in later.moves)}
        scenario = Scenario(
            **{
                **scenario.__dict__,
                "mons": tuple(
                    SimMon(**{**mon.__dict__, "moves": full.get(mon.party_index, mon.moves)}) for mon in scenario.mons
                ),
            }
        )
        print(
            "  borrowed full move list for: " + ", ".join(mon.name for mon in scenario.mons if mon.party_index in full)
        )
    if args.current_plan:
        verdict = assess_plan(scenario, parse_plan(args.current_plan), rollouts=args.rollouts)
        mine, best, safest = verdict["mine"], verdict["best"], verdict["safest"]
        print(
            f"{context.active_name} {context.active_hp}/{context.active_max_hp} vs {context.opponent_name} {context.opponent_hp}/{context.opponent_max_hp}"
        )
        print(format_table([mine], 1))
        print(
            f"  safest plan from here: {safest.plan.label()}  {safest.mean_faints:.2f} faints; safety-then-speed pick: {best.plan.label()}  {best.mean_faints:.2f} faints, {best.turns / best.n:.1f} turns"
        )
        print(
            f"  current plan costs {verdict['regret']:+.2f} faints against the safest from this state: {verdict['advice'].upper()}"
        )
        return 0
    started = time.monotonic()
    plans = generate_plans(scenario)
    stats = evaluate(scenario, rollouts=args.rollouts, plans=plans)
    elapsed = time.monotonic() - started
    print(
        f"{context.active_name} {context.active_hp}/{context.active_max_hp} vs {context.opponent_name} {context.opponent_hp}/{context.opponent_max_hp}   "
        f"foe={args.foe_policy} speed={args.speed} foe potions={scenario.foe_potions} berry={scenario.foe_berry} my potions={args.my_potions}"
    )
    unmodelled = unmodelled_effects(scenario)
    if unmodelled:
        print("  unmodelled effects (ignored): " + ", ".join(unmodelled))
    print(f"  {len(plans)} plans, {args.rollouts} rollouts each for the best, {elapsed:.1f}s")
    print(format_table(stats, args.limit))
    if len(stats) > 1:
        print("\nsafety/speed frontier (no other plan is both safer and quicker):")
        print(format_table(frontier(stats), 8))
        pick = recommend(stats)
        print(
            f"  safety first, then speed: {pick.plan.label()}  ({pick.mean_faints:.2f} faints, {pick.turns / pick.n:.1f} turns, {pick.potions / pick.n:.1f} Potions)"
        )
    stay = [item for item in stats if item.plan.opener == scenario.active and not item.plan.setup]
    if stay:
        print(f"  best 'stay in' plan: {stay[0].plan.label()}  faints {stay[0].mean_faints:.2f}")
    if args.lead:
        print("\nlead choice (best plan per opener, no free foe action):")
        print(format_table(lead_table(scenario, rollouts=args.rollouts), 8))
    if args.robust:
        rows = robust_table(scenario, [item.plan for item in stats[:12]])
        print(
            "\nrobustness: mean faints under each assumption (foe policy / speed), regret vs the best plan under that assumption"
        )
        print(format_robust(rows))
        print()
        print(critique(stats[0], scenario, rows))
        if rows[0]["plan"] != stats[0].plan:
            print(f"  most robust plan instead: {rows[0]['plan'].label()} (max regret {rows[0]['regret']:.2f})")
    if args.planner:
        from tools.battle_quiz import reveal

        print(reveal(context, 3000))
    return 0


if __name__ == "__main__":
    sys.exit(main())
