"""The in-battle search follows the pre-battle readiness plan and pivots only on something established (live run 44, Shroomish).

Readiness proved Slakoth could finish; in battle the search ran out of time, and a switch into a worse matchup (Marill, Tackle only) won the
root ordering because it alone was labeled ``projection_safe``, while Slakoth's Scratch led 91.2 to 17.1. Potions and a four-minute
stalemate followed.
"""

from types import SimpleNamespace
from unittest.mock import patch

from modules import battle_planner
from modules.battle_expectiminimax import Expectiminimax, SearchConfig, SearchMove, SearchResultCategory, SearchState

TERMINAL, HORIZON, INCOMPLETE = (
    SearchResultCategory.TERMINAL_COMPLETE,
    SearchResultCategory.HORIZON_PROJECTION,
    SearchResultCategory.INCOMPLETE,
)


def value(score=0.0, win=0.0, loss=0.0, wipe=0.0, run_loss=0.0, faint=0.0, failed=False):
    return SimpleNamespace(
        score=score, win=win, loss=loss, party_wipe=wipe, run_loss=run_loss, active_faint=faint, encounter_loss=0.0, objective_failed=failed
    )


def candidate(kind, index, name, category, budget=None, **fields):
    return (value(**fields), kind, index, name, category, budget)


def state(hint=("stay", None), hp=22, foe_damage=6, **changes):
    scratch = SearchMove(0, "Scratch", 5, 7, 1.0)
    absorb = SearchMove(0, "Absorb", 3, foe_damage, 1.0, critical_damage_max=foe_damage)
    base = SearchState(hp, 31, 21, 29, (scratch,), (absorb,), campaign_owned=True, response_facts_complete=True, plan_hint=hint)
    from dataclasses import replace

    return replace(base, **changes)


SEARCH = Expectiminimax(SearchConfig())


def run_44_roots():
    stay = candidate("move", 0, "Scratch", INCOMPLETE, "time", score=91.2)
    switch = candidate("switch", 2, "Henry", INCOMPLETE, "time", score=17.1)
    return stay, switch


def test_the_planned_member_keeps_attacking_instead_of_an_unfinished_safe_looking_switch():
    stay, switch = run_44_roots()
    assert SEARCH._prefer_the_readiness_plan(state(), [stay, switch], switch) is stay


def test_without_a_plan_hint_the_selection_stands():
    stay, switch = run_44_roots()
    assert SEARCH._prefer_the_readiness_plan(state(hint=None), [stay, switch], switch) is switch


def test_it_pivots_when_the_foes_worst_response_could_knock_the_active_out():
    stay, switch = run_44_roots()
    assert SEARCH._prefer_the_readiness_plan(state(hp=6, foe_damage=6), [stay, switch], switch) is switch


def test_it_pivots_when_the_plan_root_is_itself_outside_the_safety_bounds_or_failed():
    _stay, switch = run_44_roots()
    doomed = candidate("move", 0, "Scratch", HORIZON, score=91.2, faint=0.6)
    failed = candidate("move", 0, "Scratch", HORIZON, score=91.2, failed=True)
    assert SEARCH._prefer_the_readiness_plan(state(), [doomed, switch], switch) is switch
    assert SEARCH._prefer_the_readiness_plan(state(), [failed, switch], switch) is switch


def test_it_pivots_only_for_a_completed_search_that_clearly_wins_more_often():
    stay = candidate("move", 0, "Scratch", HORIZON, score=50.0, win=0.60)
    proven = candidate("switch", 2, "Henry", TERMINAL, score=40.0, win=0.95)
    close = candidate("switch", 2, "Henry", TERMINAL, score=40.0, win=0.65)
    cut_short = candidate("switch", 2, "Henry", TERMINAL, "time", score=40.0, win=0.95)
    assert SEARCH._prefer_the_readiness_plan(state(), [stay, proven], proven) is proven
    assert SEARCH._prefer_the_readiness_plan(state(), [stay, close], close) is stay
    assert SEARCH._prefer_the_readiness_plan(state(), [stay, cut_short], cut_short) is stay  # a cutoff is never proof


def test_a_hand_over_plan_keeps_the_switch_to_the_planned_finisher():
    attack = candidate("move", 0, "Scratch", HORIZON, score=60.0)
    hand_over = candidate("switch", 1, "Jackie", HORIZON, score=30.0)
    assert SEARCH._prefer_the_readiness_plan(state(hint=("switch", 1)), [attack, hand_over], attack) is hand_over
    other = candidate("switch", 3, "Kelly", HORIZON, score=99.0)
    assert SEARCH._prefer_the_readiness_plan(state(hint=("switch", 1)), [attack, hand_over, other], other) is hand_over


def test_it_does_not_apply_outside_a_campaign_defeat_fight_or_with_an_incomplete_response_envelope():
    stay, switch = run_44_roots()
    assert SEARCH._prefer_the_readiness_plan(state(campaign_owned=False), [stay, switch], switch) is switch
    assert SEARCH._prefer_the_readiness_plan(state(battle_objective="capture"), [stay, switch], switch) is switch
    assert SEARCH._prefer_the_readiness_plan(state(response_facts_complete=False), [stay, switch], switch) is switch


# --- the hint comes from the readiness plan for THIS trainer's current foe ---------------------------------------------------------------

def readiness(plan=((0, 4),), checkpoint_id="rom:BPEE0:754", status="ready"):
    return SimpleNamespace(roster_plan=plan, checkpoint_id=checkpoint_id, status=SimpleNamespace(value=status))


def party(*foes):
    return SimpleNamespace(checkpoint_id="rom:BPEE0:754", party=tuple(SimpleNamespace(species=s, level=l) for s, l in foes))


BATTLE = SimpleNamespace(is_trainer_battle=True, is_double_battle=False)
FOE = SimpleNamespace(species=SimpleNamespace(name="Shroomish"), level=8)
SWITCHES = (SimpleNamespace(party_index=1), SimpleNamespace(party_index=4))


def hint(ready, checkpoint, active=4, switches=SWITCHES, foe=FOE):
    with (
        patch.object(battle_planner, "context", SimpleNamespace(campaign_trainer_readiness=ready)),
        patch("modules.trainer_checkpoints.trainer_checkpoint_for_battle", return_value=checkpoint),
    ):
        return battle_planner._readiness_plan_hint(BATTLE, foe, active, switches)


def test_the_planned_member_being_active_means_stay_and_a_bench_finisher_means_switch():
    checkpoint = party(("Shroomish", 8), ("Lotad", 8))
    assert hint(readiness(plan=((0, 4), (1, 1))), checkpoint, active=4) == ("stay", None)
    assert hint(readiness(plan=((0, 1), (1, 4))), checkpoint, active=4) == ("switch", 1)


def test_no_hint_for_another_trainer_an_unready_plan_a_double_battle_or_an_unknown_foe():
    checkpoint = party(("Shroomish", 8))
    assert hint(readiness(checkpoint_id="rom:other"), checkpoint) is None
    assert hint(readiness(status="prepare"), checkpoint) is None
    assert hint(readiness(plan=()), checkpoint) is None
    assert hint(readiness(), party(("Zigzagoon", 8))) is None  # the foe is not in the roster
    assert hint(readiness(plan=((0, 3),)), checkpoint, active=4) is None  # the planned member is not a legal switch
    with patch.object(battle_planner, "context", SimpleNamespace(campaign_trainer_readiness=readiness())):
        double = SimpleNamespace(is_trainer_battle=True, is_double_battle=True)
        assert battle_planner._readiness_plan_hint(double, FOE, 4, SWITCHES) is None


def test_identical_foes_answered_by_different_members_give_no_single_instruction():
    checkpoint = party(("Wurmple", 4), ("Wurmple", 4))
    foe = SimpleNamespace(species=SimpleNamespace(name="Wurmple"), level=4)
    assert hint(readiness(plan=((0, 4), (1, 1))), checkpoint, foe=foe) is None
    assert hint(readiness(plan=((0, 4), (1, 4))), checkpoint, foe=foe) == ("stay", None)
