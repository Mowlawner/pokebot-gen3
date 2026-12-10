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
        score=score,
        win=win,
        loss=loss,
        party_wipe=wipe,
        run_loss=run_loss,
        active_faint=faint,
        encounter_loss=0.0,
        objective_failed=failed,
    )


def candidate(kind, index, name, category, budget=None, **fields):
    return (value(**fields), kind, index, name, category, budget)


def state(hint=("stay", None), hp=22, foe_damage=6, **changes):
    scratch = SearchMove(0, "Scratch", 5, 7, 1.0)
    absorb = SearchMove(0, "Absorb", 3, foe_damage, 1.0, critical_damage_max=foe_damage)
    base = SearchState(
        hp, 31, 21, 29, (scratch,), (absorb,), campaign_owned=True, response_facts_complete=True, plan_hint=hint
    )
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
    return SimpleNamespace(
        checkpoint_id="rom:BPEE0:754", party=tuple(SimpleNamespace(species=s, level=l) for s, l in foes)
    )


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


# --- the plan's roots are searched first, with a larger share of the budget ----------------------------------------------------------------


def _searched_roots(hint):
    """Run a real search and record, per root, the order it was searched in and the node limit it was given."""

    from dataclasses import replace

    from modules.battle_expectiminimax import SearchSwitch

    scratch = SearchMove(0, "Scratch", 5, 7, 1.0)
    bite = SearchMove(1, "Bite", 6, 8, 0.9)
    swap = SearchSwitch(2, "Henry", 20, 31, (SearchMove(0, "Tackle", 4, 5, 1.0),), speed=10)
    absorb = SearchMove(0, "Absorb", 3, 6, 1.0, critical_damage_max=6)
    base = SearchState(
        22,
        31,
        21,
        29,
        (scratch, bite),
        (absorb,),
        player_switches=(swap,),
        campaign_owned=True,
        response_facts_complete=True,
        plan_hint=hint,
    )
    seen = []
    search = Expectiminimax(SearchConfig(max_turns=3, max_nodes=3000, max_duration_seconds=None))
    real_move, real_switch = search._player_move_value, search._player_switch_value

    def record(kind, real):
        def wrapper(state, action, depth):
            if depth == 0:
                seen.append(
                    (kind, getattr(action, "index", getattr(action, "party_index", None)), search._root_node_limit)
                )
            return real(state, action, depth)

        return wrapper

    search._player_move_value = record("move", real_move)
    search._player_switch_value = record("switch", real_switch)
    search.evaluate(replace(base))
    return seen


def test_a_stay_plan_searches_the_damaging_moves_first_with_a_triple_share_of_the_nodes():
    seen = _searched_roots(("stay", None))
    first_round = seen[:3]
    assert [kind for kind, _index, _limit in first_round] == ["move", "move", "switch"]
    limits = {(kind, index): limit for kind, index, limit in first_round}
    assert limits[("move", 0)] == limits[("move", 1)]
    assert abs(limits[("move", 0)] - 3 * limits[("switch", 2)]) <= 3  # whole-node rounding
    assert sum(limits.values()) <= 3000


def test_a_hand_over_plan_searches_the_planned_switch_first():
    seen = _searched_roots(("switch", 2))
    assert seen[0][:2] == ("switch", 2)
    limits = {(kind, index): limit for kind, index, limit in seen[:3]}
    assert abs(limits[("switch", 2)] - 3 * limits[("move", 0)]) <= 3


def test_without_a_plan_every_root_gets_the_same_share_in_the_original_order():
    seen = _searched_roots(None)
    limits = [limit for _kind, _index, limit in seen[:3]]
    assert [kind for kind, _i, _l in seen[:3]] == ["move", "move", "switch"]
    assert len(set(limits)) == 1


# --- the readiness plan must not carry a member past the level cap in an optional fight (run 214859, Cory at the cap) ----------------------


def cap_state(rooms, values=((0, 500.0), (5, 0.0)), reward=150, **changes):
    return state(
        hint=("switch", 5),
        experience_values=values,
        experience_reward=reward,
        experience_cap_rooms=rooms,
        player_party_index=0,
        **changes
    )


def test_the_plan_does_not_hand_an_optional_fight_to_a_member_it_would_push_past_the_cap():
    attack = candidate("move", 0, "Water Gun", TERMINAL, score=100422.0, win=1.0)
    plan_switch = candidate("switch", 5, "Cory", TERMINAL, score=99261.0, win=1.0)
    rooms = ((0, 4000.0), (5, 20.0))  # Cory has 20 experience left before Lv 16; his share would be 75
    assert SEARCH._prefer_the_readiness_plan(cap_state(rooms), [attack, plan_switch], attack) is attack


def test_the_plan_stands_when_the_planned_member_has_room_or_no_experience_facts_exist():
    attack = candidate("move", 0, "Water Gun", TERMINAL, score=100422.0, win=1.0)
    plan_switch = candidate("switch", 5, "Cory", TERMINAL, score=99261.0, win=1.0)
    assert (
        SEARCH._prefer_the_readiness_plan(cap_state(((0, 4000.0), (5, 500.0))), [attack, plan_switch], attack)
        is plan_switch
    )
    # A mandatory fight without a ready line publishes no experience values: the boss fight keeps following the plan.
    assert (
        SEARCH._prefer_the_readiness_plan(cap_state(((5, 20.0),), values=()), [attack, plan_switch], attack)
        is plan_switch
    )


# --- supervised run 112455, the Brock fight: Pidgey opened, the plan named Butterfree (Brian), the search chose Mankey (Nina) -------------


BROCK_SWITCHES = tuple(SimpleNamespace(party_index=index) for index in (1, 2, 3, 4))
GEODUDE = SimpleNamespace(species=SimpleNamespace(name="Geodude"), level=12)


def test_a_boss_plan_survives_the_campaign_clearing_the_trainer_readiness():
    """The boss is no route trainer: the next refresh sets ``campaign_trainer_readiness`` to None. The boss's own assessment is kept apart."""

    checkpoint = SimpleNamespace(checkpoint_id="rom:BPRE1:414", party=party(("Geodude", 12), ("Onix", 14)).party)
    boss = SimpleNamespace(
        roster_plan=((0, 3), (1, 4)), checkpoint_id="rom:BPRE1:414", status=SimpleNamespace(value="ready")
    )
    fight = SimpleNamespace(campaign_trainer_readiness=None, campaign_boss_readiness=boss)
    with (
        patch.object(battle_planner, "context", fight),
        patch("modules.trainer_checkpoints.trainer_checkpoint_for_battle", return_value=checkpoint),
    ):
        assert battle_planner._readiness_plan_hint(BATTLE, GEODUDE, 0, BROCK_SWITCHES) == ("switch", 3)
    fight = SimpleNamespace(campaign_trainer_readiness=None)
    with (
        patch.object(battle_planner, "context", fight),
        patch("modules.trainer_checkpoints.trainer_checkpoint_for_battle", return_value=checkpoint),
    ):
        assert battle_planner._readiness_plan_hint(BATTLE, GEODUDE, 0, BROCK_SWITCHES) is None


def test_with_the_hint_the_logged_brock_roots_hand_the_geodude_to_the_planned_finisher():
    """BATTLE_ROOTS at frame 912942: Brian (Butterfree) 32.5 horizon_projection safe, Nina (Mankey) 49.0 unfinished and chosen."""

    tackle = candidate("move", 0, "Tackle", HORIZON, score=-5931.0, faint=0.059)
    brian = candidate("switch", 3, "Brian", HORIZON, score=32.5)
    nina = candidate("switch", 4, "Nina", INCOMPLETE, "time", score=49.0)
    assert SEARCH._prefer_the_readiness_plan(state(hint=("switch", 3)), [tackle, brian, nina], nina) is brian
    assert SEARCH._prefer_the_readiness_plan(state(hint=None), [tackle, brian, nina], nina) is nina
