"""Replay the supervised run 7 switching loop on the real battle planner, offline.

Usage: PYTHONPATH=. python tools/replay_switch_loop.py

The Lyle fight: a Wurmple at 3/15 HP against Wingull 7/13, Taillow 15/17 and Torchic 26/26. Each turn the planner is asked what to do; a switch
costs the incoming member one hit and adds it to the participants. Experience is split between participants, so a switch only has an experience
reason when it salvages experience from a member that cannot use it (at its cap or planned target); the value of such a member is 0, and only one
voluntary experience switch earns an incentive. Supervised run 7 (the search forgot earlier participants and valued headroom, not the real gain)
switched about 17 times in a row.
"""

from dataclasses import replace
from modules.battle_planner import (
    BattlePlanner,
    PlannerContext,
    PlannerMove,
    PlannerOpponentMove,
    PlannerSwitch,
    PlannerAction,
)

NAMES = {0: "Torchic", 1: "Wingull", 2: "Taillow"}
MAXHP = {0: 26, 1: 13, 2: 17}
SPEED = {0: 11, 1: 14, 2: 16}
MOVES = {
    0: (PlannerMove(0, "Scratch", 4, 5),),
    1: (PlannerMove(0, "Water Gun", 5, 6),),
    2: (PlannerMove(0, "Peck", 4, 5),),
}
HEADROOM = {0: 2500.0, 1: 3300.0, 2: 3200.0}  # cap headroom per member (the 'value' of letting it take part)
FOE = (PlannerOpponentMove("Tackle", 3, 4, accuracy=0.95, critical_damage_max=8),)


def context(active, hp, participants):
    bench = tuple(
        PlannerSwitch(i, NAMES[i], hp[i], MAXHP[i], 4, moves=MOVES[i], speed=SPEED[i])
        for i in NAMES
        if i != active and hp[i] > 0
    )
    return PlannerContext(
        active_name=NAMES[active],
        active_hp=hp[active],
        active_max_hp=MAXHP[active],
        opponent_name="Wurmple",
        opponent_hp=3,
        opponent_max_hp=15,
        moves=MOVES[active],
        switches=bench,
        opponent_moves=FOE,
        active_speed=SPEED[active],
        opponent_speed=8,
        is_trainer=True,
        is_wild=False,
        can_switch=True,
        campaign_owned=True,
        opponent_response_facts_complete=True,
        battle_objective="defeat",
        active_party_index=active,
        experience_reward=40,
        experience_values=tuple(HEADROOM.items()),
        experience_participants=tuple(sorted(participants)),
    )


def replay(remember, start_hp=None, turns=14):
    hp = dict(start_hp or {0: 26, 1: 7, 2: 15})
    active = 1
    participants = {1}
    seq = []
    for turn in range(turns):
        ctx = context(active, hp, participants if remember else {active})
        decision = BattlePlanner().plan(ctx)
        if decision.action is PlannerAction.SwitchPokemon:
            new = decision.target
            hp[new] = max(1, hp[new] - 3)  # the incoming member takes one Tackle
            active = new
            participants.add(new)
            seq.append(f"switch->{NAMES[new]}")
        else:
            seq.append(decision.action.name if hasattr(decision.action, "name") else str(decision.action))
            break
    return seq


def show(label, values, remember=True):
    HEADROOM.clear()
    HEADROOM.update(values)
    print(f"{label:<62}", replay(remember))


if __name__ == "__main__":
    show("everyone can use their share (headroom 2500/3300/3200)", {0: 2500.0, 1: 3300.0, 2: 3200.0})
    show("Torchic at its planned target (value 0), others roomy", {0: 0.0, 1: 3300.0, 2: 3200.0})
    show("Wingull (active) at its target (value 0), others roomy", {0: 2500.0, 1: 0.0, 2: 3200.0})
    show("Wingull and Torchic at target, only Taillow needs it", {0: 0.0, 1: 0.0, 2: 3200.0})
    show("same, but the search forgets earlier participants", {0: 0.0, 1: 0.0, 2: 3200.0}, remember=False)
