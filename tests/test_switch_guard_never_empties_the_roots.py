"""The anti-oscillation switch guard must never be the reason the search has no legal action (run 32).

A trainee with only Harden was sent in for Ned. Once Harden reached +6 it did nothing, the only other action was the switch back to Ned, and
the guard that hides the member just left removed it: no root, ``abort_for_safety``, manual mode, a stopped run.
"""

from modules.battle_planner import (
    BattlePlanner,
    PlannerAction,
    PlannerContext,
    PlannerMove,
    PlannerOpponentMove,
    PlannerSwitch,
)

HARDEN = PlannerMove(0, "Harden", 0, 0, effect="DEFENSE_UP", stat_target="self", stat_delta=1)
TACKLE = PlannerMove(0, "Tackle", 3, 4)
VINE_WHIP = PlannerMove(1, "Vine Whip", 4, 6)


def roots(decision):
    return [root.action_name for root in decision.stochastic_result.root_evaluations]


def context(*, switch_history, defense=6):
    stages = (("defense", defense),)
    return PlannerContext(
        active_name="Kakuna",
        active_hp=23,
        active_max_hp=23,
        opponent_name="Kakuna",
        opponent_hp=23,
        opponent_max_hp=23,
        moves=(HARDEN,),
        switches=(PlannerSwitch(0, "Ned", 31, 31, 0, moves=(TACKLE, VINE_WHIP), speed=12, level=10),),
        opponent_moves=(PlannerOpponentMove("Harden", 0, 0, effect="DEFENSE_UP"),),
        active_speed=5,
        opponent_speed=5,
        is_trainer=True,
        is_wild=False,
        can_switch=True,
        campaign_owned=True,
        opponent_response_facts_complete=True,
        battle_objective="defeat",
        active_party_index=1,
        experience_reward=20,
        active_stat_stages=stages,
        opponent_stat_stages=stages,
        switch_history=switch_history,
    )


def test_a_member_that_cannot_damage_goes_back_at_once_not_after_six_hardens():
    # Boosts do not survive a switch, so Hardening first accomplishes nothing: the switch is taken on the first turn, not the last.
    for defense in (0, 3, 6):
        decision = BattlePlanner().plan(context(switch_history=(0, 1), defense=defense))
        assert "Ned" in roots(
            decision
        ), defense  # offline on the captured live context the search scores this switch 95642 against 14217


def test_without_history_the_same_position_switches():
    assert BattlePlanner().plan(context(switch_history=())).action is PlannerAction.SwitchPokemon


def test_the_guard_still_hides_the_member_while_the_active_can_damage():
    from dataclasses import replace

    attacker = replace(context(switch_history=(0, 1), defense=0), moves=(HARDEN, PlannerMove(2, "Tackle", 3, 4)))
    decision = BattlePlanner().plan(attacker)
    assert decision.action is PlannerAction.UseMove and "Ned" not in roots(decision)


def test_the_guard_can_be_switched_off_for_the_audit_replay():
    from dataclasses import replace

    from modules import battle_planner

    attacker = replace(context(switch_history=(0, 1), defense=0), moves=(HARDEN, PlannerMove(2, "Tackle", 3, 4)))
    base = battle_planner._CAMPAIGN_SEARCH_CONFIG
    assert base.switch_history_guard is True
    battle_planner._CAMPAIGN_SEARCH_CONFIG = replace(base, switch_history_guard=False)
    try:
        assert "Ned" in roots(BattlePlanner().plan(attacker))
    finally:
        battle_planner._CAMPAIGN_SEARCH_CONFIG = base
