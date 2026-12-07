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


def context(*, switch_history, defense=6):
    stages = (("defense", defense),)
    return PlannerContext(
        active_name="Kakuna", active_hp=23, active_max_hp=23, opponent_name="Kakuna", opponent_hp=23, opponent_max_hp=23,
        moves=(HARDEN,),
        switches=(PlannerSwitch(0, "Ned", 31, 31, 0, moves=(TACKLE, VINE_WHIP), speed=12, level=10),),
        opponent_moves=(PlannerOpponentMove("Harden", 0, 0, effect="DEFENSE_UP"),),
        active_speed=5, opponent_speed=5, is_trainer=True, is_wild=False, can_switch=True, campaign_owned=True,
        opponent_response_facts_complete=True, battle_objective="defeat", active_party_index=1, experience_reward=20,
        active_stat_stages=stages, opponent_stat_stages=stages, switch_history=switch_history,
    )


def test_a_recently_left_member_is_the_only_way_out():
    decision = BattlePlanner().plan(context(switch_history=(0, 1)))
    assert decision.action is PlannerAction.SwitchPokemon and decision.target == 0


def test_without_history_the_same_position_switches():
    assert BattlePlanner().plan(context(switch_history=())).action is PlannerAction.SwitchPokemon


def test_the_guard_still_hides_the_member_while_a_move_remains():
    decision = BattlePlanner().plan(context(switch_history=(0, 1), defense=0))
    assert decision.action is PlannerAction.UseMove
