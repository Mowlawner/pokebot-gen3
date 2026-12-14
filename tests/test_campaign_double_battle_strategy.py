"""The campaign strategy answers double-battle turns from the joint planner."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.battle_strategies import TurnAction
from modules.battle_strategies.campaign import CampaignExpectiminimaxStrategy
from modules.context import context


def _move(name, power=40, **kwargs):
    values = dict(name=name, base_power=power, target="SELECTED", effect="HIT", accuracy=1.0, priority=0)
    values.update(kwargs)
    return SimpleNamespace(**values)


def _mon(name, hp, speed, moves, party_index=0):
    return SimpleNamespace(
        name=name,
        species=SimpleNamespace(name=name),
        party_index=party_index,
        current_hp=hp,
        total_hp=hp,
        stats=SimpleNamespace(speed=speed),
        moves=tuple(SimpleNamespace(move=move, pp=10) for move in moves),
        disabled_move=None,
        disabled_turns_remaining=0,
        bide_turns_remaining=0,
        bide_damage=0,
        bide_damage_known=True,
    )


def _state(left, right, foe_left, foe_right):
    return SimpleNamespace(
        is_double_battle=True,
        own_side=SimpleNamespace(left_battler=left, right_battler=right),
        opponent=SimpleNamespace(left_battler=foe_left, right_battler=foe_right),
    )


def _damage(table):
    def lookup(move, attacker, defender, critical):
        low, high = table.get((attacker.name, move.name, defender.name), (0, 0))
        return (low * 2, high * 2) if critical else (low, high)

    return lookup


def _ranged(*pair):
    return SimpleNamespace(min=pair[0], max=pair[1])


def _run(strategy, patches, state, slot):
    with patches[0], patch(
        "modules.battle_strategies._util.BattleStrategyUtil.calculate_move_damage_range",
        side_effect=lambda move, attacker, defender, is_critical_hit=False: _ranged(
            *patches[1](move, attacker, defender, is_critical_hit)
        ),
    ):
        return strategy.decide_turn_in_double_battle(state, slot)


def test_targets_the_right_side_foe_with_the_right_side_action():
    tackle = _move("Tackle")
    left = _mon("Left", 30, 50, [tackle], 0)
    right = _mon("Right", 30, 45, [tackle], 1)
    first = _mon("First", 40, 10, [tackle])
    second = _mon("Second", 7, 10, [tackle])
    table = {
        ("Left", "Tackle", "First"): (3, 4),
        ("Left", "Tackle", "Second"): (8, 9),
        ("Right", "Tackle", "First"): (3, 4),
        ("Right", "Tackle", "Second"): (8, 9),
        ("First", "Tackle", "Left"): (2, 3),
        ("First", "Tackle", "Right"): (2, 3),
        ("Second", "Tackle", "Left"): (2, 3),
        ("Second", "Tackle", "Right"): (2, 3),
    }
    strategy = CampaignExpectiminimaxStrategy.__new__(CampaignExpectiminimaxStrategy)
    state = _state(left, right, first, second)
    party = patch("modules.battle_strategies.campaign.get_party", return_value=[left, right])
    left_action, _ = _run(strategy, (party, _damage(table)), state, 0)
    right_action, right_index = _run(strategy, (party, _damage(table)), state, 1)
    # One slot finishes the weak right-side foe; the other spreads onto the left-side foe.
    assert {left_action, right_action} == {TurnAction.UseMove, TurnAction.UseMoveAgainstRightSideOpponent}
    assert right_action is TurnAction.UseMoveAgainstRightSideOpponent
    assert right_index == 0
    assert context.battle_decision_source == "CAMPAIGN DOUBLE PLANNER"


def test_plays_the_best_rated_assignment_and_logs_the_risk_when_no_joint_action_is_fully_safe():
    """Live run 45 (Gina and Mia): the planner's best line still lost a slot to the worst focused response, and the bot stopped in Manual mode."""

    tackle = _move("Tackle")
    left = _mon("Left", 4, 50, [tackle], 0)
    right = _mon("Right", 4, 45, [tackle], 1)
    foe_a = _mon("A", 40, 10, [tackle])
    foe_b = _mon("B", 40, 10, [tackle])
    table = {(foe, "Tackle", own): (5, 6) for foe in ("A", "B") for own in ("Left", "Right")}
    strategy = CampaignExpectiminimaxStrategy.__new__(CampaignExpectiminimaxStrategy)
    state = _state(left, right, foe_a, foe_b)
    lines = []
    with patch(
        "modules.battle_strategies.campaign.print_always",
        lambda message: lines.append(message() if callable(message) else message),
    ):
        action, _ = _run(
            strategy,
            (patch("modules.battle_strategies.campaign.get_party", return_value=[left, right]), _damage(table)),
            state,
            1,
        )
    assert action is not TurnAction.SwitchToManual
    assert context.battle_decision_source == "CAMPAIGN DOUBLE PLANNER"
    assert (
        "RISK ACCEPTED" in context.battle_decision_detail and "keeps every slot alive" in context.battle_decision_detail
    )
    assert len(lines) == 1 and lines[0].startswith("CAMPAIGN_DOUBLE_PLANNER_RISK:")


def test_still_stops_for_review_when_no_assignment_can_be_built_at_all():
    """An opponent whose moves are unknown cannot be bounded: there is nothing to play, so the turn is handed over."""

    tackle = _move("Tackle")
    left = _mon("Left", 30, 50, [tackle], 0)
    right = _mon("Right", 30, 45, [tackle], 1)
    foe_a = _mon("A", 40, 10, [])
    foe_b = _mon("B", 40, 10, [tackle])
    strategy = CampaignExpectiminimaxStrategy.__new__(CampaignExpectiminimaxStrategy)
    state = _state(left, right, foe_a, foe_b)
    action, _ = _run(
        strategy,
        (patch("modules.battle_strategies.campaign.get_party", return_value=[left, right]), _damage({})),
        state,
        1,
    )
    assert action is TurnAction.SwitchToManual
    assert context.battle_decision_source == "CAMPAIGN DOUBLE PLANNER STOP"
