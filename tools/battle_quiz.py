"""Show a recorded battle decision the way a player sees it, then (with --reveal) what the planner chooses.

Usage: PYTHONPATH=. python tools/battle_quiz.py DIR FRAME [--reveal [--nodes N]]

``DIR`` holds contexts recorded with ``NUZBOT_DUMP_PLAN_CONTEXTS``. Without ``--reveal`` only facts a player could read off the screen and the move
data are printed; the planner is never run, so a human answer can be given first and compared afterwards.
"""

from __future__ import annotations

import argparse
import pickle
import sys
from dataclasses import replace
from pathlib import Path


def render(context) -> str:
    lines = [
        f"YOUR {context.active_name}  {context.active_hp}/{context.active_max_hp} HP   vs   FOE {context.opponent_name}  {context.opponent_hp}/{context.opponent_max_hp} HP"
    ]
    speed = "you move first" if (context.active_speed or 0) > (context.opponent_speed or 0) else "foe moves first"
    lines.append(
        f"  {speed}   trainer battle: {context.is_trainer}   can switch: {not getattr(context, 'switch_blocked', False)}"
    )
    stages = {name: value for name, value in (getattr(context, "opponent_stat_stages", ()) or ()) if value}
    own = {name: value for name, value in (getattr(context, "active_stat_stages", ()) or ()) if value}
    if stages or own:
        lines.append(f"  stat stages  yours: {own or 'none'}  foe's: {stages or 'none'}")
    if context.active_status or context.opponent_status:
        lines.append(f"  status  yours: {context.active_status}  foe's: {context.opponent_status}")
    lines.append("  Your moves (damage to the foe, PP):")
    for move in context.moves:
        lines.append(
            f"    [{move.index}] {move.name:14s} dmg {move.damage_min}-{move.damage_max}  acc {move.accuracy:.0%}  PP {move.pp}  {move.effect or ''}"
        )
    lines.append("  Foe's known moves (damage to you):")
    for move in context.opponent_moves:
        crit = f" (crit up to {move.critical_damage_max})" if move.critical_damage_max else ""
        lines.append(
            f"    {move.name:14s} dmg {move.damage_min}-{move.damage_max}{crit}  acc {move.accuracy:.0%}  {move.effect or ''}"
        )
    if context.switches:
        lines.append("  Bench:")
        for switch in context.switches:
            moves = ", ".join(f"{m.name} {m.damage_min}-{m.damage_max}" for m in switch.moves if m.damage_max)
            incoming = ", ".join(f"{name} {low}-{high}" for name, low, high, *_ in switch.incoming_moves if high)
            lines.append(
                f"    [{switch.party_index}] {switch.name:10s} {switch.hp}/{switch.max_hp} HP  attacks: {moves or 'none'}  foe would deal: {incoming or 'n/a'}"
            )
    items = [
        f"{item.item.name} x{item.quantity}" + (f" (heals {item.heal_amount})" if item.heal_amount else "")
        for item in context.items
        if item.quantity
    ]
    if items:
        lines.append("  Bag: " + ", ".join(items))
    return "\n".join(lines)


def reveal(context, nodes: int) -> str:
    from modules import battle_planner
    from modules.battle_planner import BattlePlanner

    scale = max(1.0, float(getattr(context, "search_budget_scale", 1.0) or 1.0))
    base = battle_planner._CAMPAIGN_SEARCH_CONFIG
    battle_planner._CAMPAIGN_SEARCH_CONFIG = replace(
        base, max_nodes=int(nodes * scale), max_duration_seconds=None, max_wall_seconds=None, cpu_time_budget=False
    )
    try:
        decision = BattlePlanner().plan(context)
    finally:
        battle_planner._CAMPAIGN_SEARCH_CONFIG = base
    result = decision.stochastic_result
    rows = [
        f"planner: {decision.action.name} {decision.target if decision.target is not None else ''}   ({result.expanded_nodes} nodes)"
    ]
    rows.append("    option                          score   faint  progress  safe")
    for root in sorted(result.root_evaluations, key=lambda item: -item.expected_score):
        if root.action_kind == "item" and root.action_name == "Antidote":
            continue
        rows.append(
            f"    {root.action_kind + ':' + str(root.action_name):28s} {root.expected_score:9.1f}  {root.active_faint_probability:5.3f}   {root.objective_progress:5.2f}   {root.projection_safe}"
        )
    return "\n".join(rows)


def rollout_view(context, args) -> str:
    """The rollout planner's ranking under the AI foe model, with the best 'stay in' plan and the robustness spread of the leader."""

    from tools import rollout_planner as rp

    scenario = rp.scenario_from_context(context, foe_potions=args.foe_potions, my_potions=args.my_potions)
    if args.borrow:
        later = pickle.loads((Path(args.directory) / f"plan_{args.borrow:09d}.pkl").read_bytes())
        full = {later.active_party_index: tuple(rp._move_from_context(move) for move in later.moves)}
        scenario = rp.Scenario(
            **{
                **scenario.__dict__,
                "mons": tuple(
                    rp.SimMon(**{**mon.__dict__, "moves": full.get(mon.party_index, mon.moves)})
                    for mon in scenario.mons
                ),
            }
        )
    stats = rp.evaluate(scenario, rollouts=args.rollouts)
    rows = rp.robust_table(scenario, [item.plan for item in stats[:8]])
    lines = [
        "rollout planner (foe = ROM trainer AI model, real speed):",
        rp.format_table(stats, 6),
        rp.critique(stats[0], scenario, rows),
    ]
    stay = next((item for item in stats if item.plan.opener == scenario.active and not item.plan.setup), None)
    if stay:
        lines.append(f"  best 'stay in' plan: {stay.plan.label()}  {stay.mean_faints:.2f} faints")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory")
    parser.add_argument("frame", type=int)
    parser.add_argument("--reveal", action="store_true")
    parser.add_argument("--nodes", type=int, default=3000)
    parser.add_argument(
        "--rollouts",
        type=int,
        default=0,
        help="with --reveal: also rank whole plans by Monte Carlo rollouts (tools/rollout_planner.py)",
    )
    parser.add_argument(
        "--foe-potions", type=int, default=0, help="rollouts: Potions the foe trainer holds (from ROM trainer data)"
    )
    parser.add_argument("--my-potions", action="store_true", help="rollouts: my side may heal with its best item")
    parser.add_argument(
        "--borrow", type=int, help="rollouts: a later frame whose active member contributes its full move list"
    )
    args = parser.parse_args(argv)
    context = pickle.loads((Path(args.directory) / f"plan_{args.frame:09d}.pkl").read_bytes())
    print(render(context))
    if args.reveal:
        print(reveal(context, args.nodes))
        if args.rollouts:
            print(rollout_view(context, args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
