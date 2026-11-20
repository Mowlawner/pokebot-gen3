"""Every scored root, with its safety flag, is logged for each planner decision."""

from unittest.mock import patch

from modules.battle_planner import (
    BattlePlanner,
    PlannerContext,
    PlannerMove,
    PlannerOpponentMove,
    PlannerSwitch,
    finish_planner_decision,
    format_battle_roots,
)


def _context():
    return PlannerContext(
        active_name="Mudkip",
        active_hp=27,
        active_max_hp=27,
        opponent_name="Taillow",
        opponent_hp=15,
        opponent_max_hp=15,
        moves=(PlannerMove(0, "Tackle", 5, 6),),
        switches=(PlannerSwitch(1, "Zigzagoon", 17, 17, 5, moves=(PlannerMove(0, "Tackle", 3, 4),), speed=10),),
        opponent_moves=(PlannerOpponentMove("Peck", 3, 4, accuracy=1.0, critical_damage_max=8),),
        active_speed=12,
        opponent_speed=14,
        is_trainer=True,
        can_switch=True,
        campaign_owned=True,
        opponent_response_facts_complete=True,
        battle_objective="defeat",
        active_party_index=0,
    )


def test_the_line_names_every_root_with_its_score_and_safety_flag():
    context = _context()
    decision = BattlePlanner().plan(context)
    line = format_battle_roots(decision, context)
    assert line.startswith("BATTLE_ROOTS: chosen=")
    assert "move:Tackle[0] score=" in line and "switch:Zigzagoon[1] score=" in line
    for field in ("cat=", "safe=", "progress=", "faint=", "wipe=", "budget="):
        assert line.count(field) >= 2
    for fact in ("facts_complete=True", "unsupported_foe_moves=()", "switch_streak=0", "nodes="):
        assert fact in line


def test_it_is_printed_unconditionally_not_only_in_trace_mode():
    context = _context()
    decision = BattlePlanner().plan(context)
    calls = []
    with patch("modules.battle_planner.diagnostic_print", lambda message, **kwargs: calls.append((message(), kwargs))):
        finish_planner_decision(decision, context)
    roots_calls = [(text, kwargs) for text, kwargs in calls if text.startswith("BATTLE_ROOTS:")]
    assert len(roots_calls) == 1
    assert roots_calls[0][1]["trace"] is False
